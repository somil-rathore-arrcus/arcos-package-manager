"""The per-batch state machine.

A batch is one track's selection of upstream commits for one component. It
moves through the stages in enums.BATCH_STAGES; every stage has a stored row
(status, attempt, timestamps, summary, failure reason), so the dashboard and a
restarted worker see exactly where it is.

`advance()` is idempotent and resumable: each handler reads stored state, does
the next small step, writes the result, and returns whether anything changed.
Long work (cherry-picking many commits, waiting for a build) is split across
calls; nothing waits inside an HTTP request.

Human gates use ApprovalEngine and never pass without a stored APPROVED
decision. Nothing here merges, and nothing writes the protected branch.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from . import readiness
from .approvals import ApprovalEngine
from .auth import Identity
from .builds import BuildService
from .build_results import RETRYABLE
from .discovery import DiscoveryService
from .enums import (
    ApprovalState, ApprovalType, BATCH_STAGES, BatchStatus, BuildStatus, CLOSED_BATCH,
    NotificationEvent, OPEN_UPDATE, PickResult, Priority, PRIORITY_RANK, PRStatus, Role,
    Stage, StageStatus, TERMINAL_STAGE, TestStatus, UpdateStatus,
)
from .notifications import NotificationService
from .providers import IntegrationDisabled
from .providers.git import GitProvider
from .pull_requests import PullRequestManager
from .store import StateStore, now
from .testing import TestOrchestrator
from .tracks import AutomationConfig, Track

log = logging.getLogger(__name__)


class OrchestratorError(RuntimeError):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


DOWNSTREAM_APPROVALS = [ApprovalType.BUILD, ApprovalType.QA_ACCEPTANCE,
                        ApprovalType.PR_READINESS, ApprovalType.MERGE]


class Orchestrator:
    def __init__(self, store: StateStore, config: AutomationConfig, git: GitProvider,
                 approvals: ApprovalEngine, builds: BuildService, tests: TestOrchestrator,
                 prs: PullRequestManager, notifier: NotificationService,
                 discovery: DiscoveryService, push_enabled: bool = False) -> None:
        self.store = store
        self.config = config
        self.git = git
        self.approvals = approvals
        self.builds = builds
        self.tests = tests
        self.prs = prs
        self.notifier = notifier
        self.discovery = discovery
        self.push_enabled = push_enabled

    # -- stage bookkeeping -------------------------------------------------

    def stage_row(self, batch_id: int, stage: Stage) -> Optional[Dict]:
        return self.store.one(
            "SELECT * FROM stage_runs WHERE batch_id = ? AND stage = ? ORDER BY attempt DESC LIMIT 1",
            (batch_id, stage.value))

    def _set(self, batch_id: int, stage: Stage, status: StageStatus, summary: str = None,
             failure_reason: str = None, **details) -> bool:
        row = self.stage_row(batch_id, stage)
        if row is None:
            self.store.insert("stage_runs", batch_id=batch_id, stage=stage, attempt=1,
                              status=StageStatus.PENDING)
            row = self.stage_row(batch_id, stage)
        values: Dict = {"status": status, "heartbeat_at": now()}
        if status not in (StageStatus.PENDING,) and not row["started_at"]:
            values["started_at"] = now()
        if status in TERMINAL_STAGE:
            values["finished_at"] = now()
        if summary is not None:
            values["summary"] = summary[:2000]
        if failure_reason is not None or status in (StageStatus.PASSED,):
            values["failure_reason"] = failure_reason[:4000] if failure_reason else None
        if details:
            values["details_json"] = {**(row["details"] or {}), **details}
        changed = (row["status"] != status.value or (summary is not None and row["summary"] != summary)
                   or bool(details))
        self.store.update("stage_runs", row["id"], **values)
        return changed

    def _new_attempt(self, batch_id: int, stage: Stage, status: StageStatus = StageStatus.PENDING):
        row = self.stage_row(batch_id, stage)
        attempt = (row["attempt"] + 1) if row else 1
        self.store.insert("stage_runs", batch_id=batch_id, stage=stage, attempt=attempt,
                          status=status, started_at=now() if status is not StageStatus.PENDING
                          else None, heartbeat_at=now())

    def _batch(self, batch_id: int, **values) -> None:
        self.store.update("batches", batch_id, updated_at=now(), **values)

    def _move(self, batch: Dict, stage: Stage, status: BatchStatus = BatchStatus.RUNNING) -> None:
        self._batch(batch["id"], current_stage=stage, status=status)
        self.store.log("INFO", f"batch {batch['number']} -> {stage.value}",
                       track_id=batch["track_id"], batch_id=batch["id"], stage=stage.value)

    def _block_after(self, batch_id: int, stage: Stage, reason: str) -> None:
        later = BATCH_STAGES[BATCH_STAGES.index(stage) + 1:]
        for item in later:
            row = self.stage_row(batch_id, item)
            if row and row["status"] == StageStatus.PENDING.value:
                self._set(batch_id, item, StageStatus.BLOCKED, failure_reason=reason)

    def _unblock_after(self, batch_id: int, stage: Stage) -> None:
        later = BATCH_STAGES[BATCH_STAGES.index(stage) + 1:]
        for item in later:
            row = self.stage_row(batch_id, item)
            if row and row["status"] in (StageStatus.BLOCKED.value, StageStatus.CANCELLED.value,
                                         StageStatus.FAILED.value, StageStatus.PASSED.value,
                                         StageStatus.PASSED_WITH_WARNINGS.value,
                                         StageStatus.WAITING_APPROVAL.value,
                                         StageStatus.SKIPPED.value):
                self._new_attempt(batch_id, item)

    def _fail(self, track: Track, batch: Dict, stage: Stage, reason: str,
              status: BatchStatus = BatchStatus.FAILED,
              event: NotificationEvent = NotificationEvent.PIPELINE_FAILED) -> bool:
        self._set(batch["id"], stage, StageStatus.FAILED, failure_reason=reason)
        self._block_after(batch["id"], stage, f"blocked: {stage.value} failed")
        self._batch(batch["id"], status=status, error=reason[:2000])
        self.store.log("ERROR", f"{stage.value} failed: {reason}", track_id=track.id,
                       batch_id=batch["id"], stage=stage.value)
        self.notifier.emit(
            event, track, batch["id"],
            f"[{track.name}] batch {batch['number']}: {stage.value.replace('_', ' ').lower()} failed",
            f"{reason}\nWorking branch: {batch['working_branch']}",
            key=f"{stage.value}-{(self.stage_row(batch['id'], stage) or {}).get('attempt', 1)}",
        )
        return True

    # -- creation ----------------------------------------------------------

    def create_batch(self, track_id: str, component: str, update_ids: List[int], actor: str,
                     title: Optional[str] = None) -> Dict:
        track = self.config.track(track_id)
        track.component(component)
        if not update_ids:
            raise OrchestratorError("select at least one update", 400)
        if len(update_ids) > track.update_policy.max_commits_per_batch:
            raise OrchestratorError(
                f"{len(update_ids)} updates exceed the track's batch cap of "
                f"{track.update_policy.max_commits_per_batch}", 400)
        with self.store.transaction():
            rows = self.store.all(
                f"SELECT * FROM updates WHERE id IN ({','.join('?' for _ in update_ids)})",
                update_ids)
            if len(rows) != len(set(update_ids)):
                raise OrchestratorError("unknown update id in the selection", 404)
            for row in rows:
                if row["track_id"] != track.id or row["component"] != component:
                    raise OrchestratorError(
                        f"update {row['id']} belongs to {row['track_id']}/{row['component']}, "
                        f"not {track.id}/{component}; tracks never share a batch", 400)
                if row["batch_id"] is not None:
                    raise OrchestratorError(
                        f"update {row['id']} ({row['short_sha']}) is already in batch "
                        f"{row['batch_id']}; it will not be cherry-picked twice")
                if row["status"] not in {s.value for s in OPEN_UPDATE}:
                    raise OrchestratorError(
                        f"update {row['id']} is {row['status']} and cannot be selected")
            number = int(self.store.scalar(
                "SELECT COALESCE(MAX(number), 0) FROM batches WHERE track_id = ?",
                (track.id,)) or 0) + 1
            branch = track.working_branch(component, number)
            critical = sum(1 for r in rows if r["priority"] == Priority.CRITICAL.value)
            moment = now()
            batch_id = self.store.insert(
                "batches", track_id=track.id, component=component, number=number,
                title=title or (f"{track.name} {component} batch {number}: {len(rows)} commit(s)"
                                + (f", {critical} critical" if critical else "")),
                status=BatchStatus.QUEUED, current_stage=Stage.SELECTION_APPROVAL,
                working_branch=branch,
                protected_branch=track.component(component).protected_branch,
                repository=track.component(component).repository, created_by=actor,
                created_at=moment, updated_at=moment,
            )
            for row in sorted(rows, key=lambda r: r["position"]):
                self.store.insert("batch_items", batch_id=batch_id, update_id=row["id"],
                                  position=row["position"])
                self.store.update("updates", row["id"], batch_id=batch_id,
                                  status=UpdateStatus.SELECTED, updated_at=moment,
                                  approval_status=ApprovalState.PENDING)
            for stage in BATCH_STAGES:
                self.store.insert("stage_runs", batch_id=batch_id, stage=stage, attempt=1,
                                  status=StageStatus.PENDING)
        self.store.audit(actor, "batch.created", track_id=track.id, batch_id=batch_id,
                         subject_type="batch", subject_id=batch_id, updates=update_ids,
                         branch=branch)
        self.store.log("INFO", f"batch {number} created with {len(rows)} update(s)",
                       track_id=track.id, batch_id=batch_id, stage="SELECTION_APPROVAL")
        # Recorded only: the worker opens the approval request on its next tick,
        # so an HTTP request never runs pipeline work.
        return self.store.get("batches", batch_id)

    def propose(self, track: Track) -> List[Dict]:
        """Auto-proposal: a batch per component with candidates and no open batch.
        Proposing is not approving - the batch waits at SELECTION_APPROVAL."""
        if not track.update_policy.auto_propose:
            return []
        created = []
        for component in track.components:
            open_batch = self.store.one(
                f"SELECT id FROM batches WHERE track_id = ? AND component = ? AND status NOT IN "
                f"({','.join('?' for _ in CLOSED_BATCH)})",
                (track.id, component.name, *[s.value for s in CLOSED_BATCH]))
            if open_batch:
                continue
            rows = self.discovery.proposable(track, component.name)
            if rows:
                created.append(self.create_batch(track.id, component.name,
                                                 [r["id"] for r in rows], "scheduler"))
        return created

    # -- the state machine ---------------------------------------------------

    def advance(self, batch_id: int) -> bool:
        batch = self.store.get("batches", batch_id)
        if batch is None or BatchStatus(batch["status"]) in CLOSED_BATCH:
            return False
        track = self.config.track(batch["track_id"])
        if batch["cancel_requested"]:
            return self._cancel(track, batch)
        handler = {
            Stage.SELECTION_APPROVAL: self._selection, Stage.BRANCH_PREP: self._branch_prep,
            Stage.CHERRY_PICK: self._cherry_pick, Stage.BUILD: self._build,
            Stage.TESTING: self._testing, Stage.QA: self._qa,
            Stage.PR_PREPARATION: self._pr, Stage.OWNER_REVIEW: self._owner_review,
            Stage.MERGE: self._merge,
        }[Stage(batch["current_stage"])]
        if BatchStatus(batch["status"]) in (BatchStatus.FAILED, BatchStatus.BLOCKED):
            stage_row = self.stage_row(batch_id, Stage(batch["current_stage"]))
            if stage_row and stage_row["status"] in (StageStatus.FAILED.value,
                                                     StageStatus.BLOCKED.value):
                return False  # waits for a person: retry, rollback, resolve or cancel
        try:
            return handler(track, batch)
        except IntegrationDisabled as exc:
            return self._fail(track, batch, Stage(batch["current_stage"]),
                              f"integration not available: {exc}")
        except Exception as exc:  # noqa: BLE001 - isolate: one batch cannot stop the worker
            log.exception("batch %s failed in %s", batch_id, batch["current_stage"])
            return self._fail(track, batch, Stage(batch["current_stage"]),
                              f"{type(exc).__name__}: {exc}")

    def _risk(self, batch_id: int) -> str:
        rows = self.store.all(
            "SELECT u.priority FROM batch_items bi JOIN updates u ON u.id = bi.update_id "
            "WHERE bi.batch_id = ?", (batch_id,))
        if not rows:
            return Priority.LOW.value
        return min((Priority(r["priority"]) for r in rows), key=lambda p: PRIORITY_RANK[p]).value

    def _gate(self, track: Track, batch: Dict, stage: Stage, kind: ApprovalType,
              action: str, force: bool = False) -> str:
        """APPROVED, PENDING, REQUESTED or REJECTED."""
        if not force and not track.approvals.needs(kind):
            return "APPROVED"
        latest = self.approvals.latest(batch["id"], kind)
        if latest is None or latest["state"] == ApprovalState.WITHDRAWN.value:
            self.approvals.request(track, batch["id"], kind, requested_by=batch["created_by"]
                                   if kind is ApprovalType.UPDATE_SELECTION else "automation",
                                   risk=self._risk(batch["id"]), action=action)
            self._set(batch["id"], stage, StageStatus.WAITING_APPROVAL,
                      summary=f"waiting for {kind.value} approval")
            self._batch(batch["id"], status=BatchStatus.WAITING_QA
                        if kind is ApprovalType.QA_ACCEPTANCE else BatchStatus.WAITING_APPROVAL)
            return "REQUESTED"
        return latest["state"] if latest["state"] != ApprovalState.PENDING.value else "PENDING"

    def _decided(self, batch_id: int, kind: ApprovalType) -> str:
        row = self.approvals.latest(batch_id, kind)
        if not row or not row.get("decided_by"):
            return "policy: not required"
        return f"{row['state'].lower()} by {row['decided_by']}" + (
            f": {row['comment']}" if row.get("comment") else "")

    def _selection(self, track: Track, batch: Dict) -> bool:
        items = self.store.scalar("SELECT COUNT(*) FROM batch_items WHERE batch_id = ?",
                                  (batch["id"],))
        gate = self._gate(track, batch, Stage.SELECTION_APPROVAL, ApprovalType.UPDATE_SELECTION,
                          f"Select {items} upstream commit(s) for {track.name} "
                          f"{batch['component']} batch {batch['number']}")
        if gate in ("REQUESTED", "PENDING"):
            return gate == "REQUESTED"
        if gate == ApprovalState.REJECTED.value:
            return self._reject(track, batch, Stage.SELECTION_APPROVAL,
                                f"selection {self._decided(batch['id'], ApprovalType.UPDATE_SELECTION)}")
        self.store.execute(
            "UPDATE updates SET approval_status = ?, updated_at = ? WHERE batch_id = ?",
            (ApprovalState.APPROVED.value, now(), batch["id"]))
        self._set(batch["id"], Stage.SELECTION_APPROVAL, StageStatus.PASSED,
                  summary=self._decided(batch["id"], ApprovalType.UPDATE_SELECTION))
        self._move(batch, Stage.BRANCH_PREP, BatchStatus.QUEUED)
        return True

    def _reject(self, track: Track, batch: Dict, stage: Stage, reason: str) -> bool:
        self._set(batch["id"], stage, StageStatus.FAILED, failure_reason=reason)
        self._block_after(batch["id"], stage, "blocked: rejected")
        self._batch(batch["id"], status=BatchStatus.REJECTED, error=reason)
        self.approvals.withdraw_open(batch["id"], "automation", "batch rejected")
        self.store.execute(
            "UPDATE updates SET status = ?, approval_status = ?, status_reason = ?, updated_at = ? "
            "WHERE batch_id = ? AND status IN (?, ?, ?)",
            (UpdateStatus.REJECTED.value, ApprovalState.REJECTED.value, reason, now(),
             batch["id"], UpdateStatus.SELECTED.value, UpdateStatus.APPLIED.value,
             UpdateStatus.CONFLICT.value))
        self.prs.set_status(batch["id"], PRStatus.CLOSED)
        self.store.log("WARNING", f"batch rejected: {reason}", track_id=track.id,
                       batch_id=batch["id"], stage=stage.value)
        return True

    def _branch_prep(self, track: Track, batch: Dict) -> bool:
        gate = self._gate(track, batch, Stage.BRANCH_PREP, ApprovalType.CHERRY_PICK,
                          f"Create {batch['working_branch']} from {batch['protected_branch']} and "
                          "cherry-pick the approved commits onto it")
        if gate in ("REQUESTED", "PENDING"):
            return gate == "REQUESTED"
        if gate == ApprovalState.REJECTED.value:
            return self._reject(track, batch, Stage.BRANCH_PREP,
                                f"cherry-pick {self._decided(batch['id'], ApprovalType.CHERRY_PICK)}")
        self._set(batch["id"], Stage.BRANCH_PREP, StageStatus.RUNNING,
                  summary=f"creating {batch['working_branch']}")
        component = track.component(batch["component"])
        base = self.git.create_working_branch(track.id, component, batch["working_branch"])
        try:
            base_version = self.git.read_version(track.id, component, base)
        except Exception:  # noqa: BLE001 - informational
            base_version = ""
        self._batch(batch["id"], base_sha=base, checkpoint_sha=base, head_sha=base)
        self._set(batch["id"], Stage.BRANCH_PREP, StageStatus.PASSED,
                  summary=f"{batch['working_branch']} created at {base[:12]} "
                          f"({batch['protected_branch']} tip)",
                  base_sha=base, base_version=base_version,
                  cherry_pick_approval=self._decided(batch["id"], ApprovalType.CHERRY_PICK))
        self._move(batch, Stage.CHERRY_PICK)
        return True

    def _cherry_pick(self, track: Track, batch: Dict) -> bool:
        component = track.component(batch["component"])
        self._set(batch["id"], Stage.CHERRY_PICK, StageStatus.RUNNING,
                  summary="applying commits")
        pending = self.store.all(
            "SELECT bi.*, u.sha, u.short_sha, u.subject FROM batch_items bi JOIN updates u "
            "ON u.id = bi.update_id WHERE bi.batch_id = ? AND bi.pick_result IS NULL "
            "ORDER BY bi.position", (batch["id"],))
        if pending:
            # Recovery: whatever a crash left behind, start from the last
            # commit that was recorded as applied.
            self.git.checkout_at(track.id, component, batch["working_branch"],
                                 batch["checkpoint_sha"])
        for item in pending:
            if self.store.scalar("SELECT cancel_requested FROM batches WHERE id = ?",
                                 (batch["id"],)):
                return True
            outcome = self.git.cherry_pick(track.id, component, item["sha"])
            moment = now()
            self.store.execute(
                "UPDATE batch_items SET pick_result = ?, picked_sha = ?, conflict_files_json = ?, "
                "error = ?, attempted_at = ? WHERE batch_id = ? AND update_id = ?",
                (outcome.result.value, outcome.sha, _json(outcome.conflict_files),
                 outcome.message or None, moment, batch["id"], item["update_id"]))
            if outcome.result is PickResult.APPLIED:
                self._batch(batch["id"], checkpoint_sha=outcome.sha, head_sha=outcome.sha)
                self.store.update("updates", item["update_id"], status=UpdateStatus.APPLIED,
                                  updated_at=moment)
                self.store.log("INFO", f"applied {item['short_sha']} {item['subject']}",
                               track_id=track.id, batch_id=batch["id"], stage="CHERRY_PICK",
                               picked=outcome.sha)
            elif outcome.result is PickResult.EMPTY:
                self.store.update("updates", item["update_id"], status=UpdateStatus.DUPLICATE,
                                  status_reason="cherry-pick was empty: already in the branch",
                                  updated_at=moment)
                self.store.log("INFO", f"skipped {item['short_sha']}: already present",
                               track_id=track.id, batch_id=batch["id"], stage="CHERRY_PICK")
            elif outcome.result is PickResult.CONFLICT:
                self.store.update("updates", item["update_id"], status=UpdateStatus.CONFLICT,
                                  status_reason="conflicts in " + ", ".join(outcome.conflict_files),
                                  updated_at=moment)
                self.store.log("WARNING", f"conflict on {item['short_sha']} {item['subject']}",
                               track_id=track.id, batch_id=batch["id"], stage="CHERRY_PICK",
                               files=outcome.conflict_files)
                if track.update_policy.on_conflict == "stop":
                    self._batch(batch["id"], head_sha=self.store.get("batches", batch["id"])
                                ["checkpoint_sha"])
                    return self._fail(
                        track, batch, Stage.CHERRY_PICK,
                        f"conflict on {item['short_sha']} in {', '.join(outcome.conflict_files)}; "
                        "on_conflict is 'stop'. Resolve (skip the commit), roll back or cancel.",
                        status=BatchStatus.BLOCKED, event=NotificationEvent.CHERRY_PICK_CONFLICT)
            else:
                return self._fail(track, batch, Stage.CHERRY_PICK,
                                  f"cherry-pick of {item['short_sha']} failed: {outcome.message}")
            self._set(batch["id"], Stage.CHERRY_PICK, StageStatus.RUNNING)

        items = self.store.all("SELECT * FROM batch_items WHERE batch_id = ?", (batch["id"],))
        counts = {r.value: sum(1 for i in items if i["pick_result"] == r.value) for r in PickResult}
        skipped = sum(1 for i in items if i["pick_result"] == "SKIPPED")
        batch = self.store.get("batches", batch["id"])
        if counts["CONFLICT"]:
            names = ", ".join(
                self.store.get("updates", i["update_id"])["short_sha"]
                for i in items if i["pick_result"] == "CONFLICT")
            self.notifier.emit(
                NotificationEvent.CHERRY_PICK_CONFLICT, track, batch["id"],
                f"[{track.name}] batch {batch['number']}: {counts['CONFLICT']} conflict(s) parked",
                f"Commits {names} did not apply to {batch['working_branch']} and were set aside. "
                f"Resolvers: {', '.join(track.owners.resolvers) or 'not configured'}.",
                key="parked")
        if counts["APPLIED"] == 0:
            return self._fail(track, batch, Stage.CHERRY_PICK,
                              "no commit applied (all conflicted, empty or skipped)")
        if self.push_enabled:
            self.git.push(track.id, component, batch["working_branch"], batch["head_sha"])
            self.store.log("INFO", f"pushed {batch['working_branch']}", track_id=track.id,
                           batch_id=batch["id"], stage="CHERRY_PICK")
        summary = (f"{counts['APPLIED']} applied, {counts['CONFLICT']} conflict(s) parked, "
                   f"{counts['EMPTY']} already present, {skipped} skipped; head "
                   f"{batch['head_sha'][:12]}" + ("" if self.push_enabled else " (not pushed)"))
        status = StageStatus.PASSED_WITH_WARNINGS if counts["CONFLICT"] else StageStatus.PASSED
        self._set(batch["id"], Stage.CHERRY_PICK, status, summary=summary, **counts,
                  head_sha=batch["head_sha"], pushed=self.push_enabled)
        self.notifier.emit(NotificationEvent.CHERRY_PICK_COMPLETED, track, batch["id"],
                           f"[{track.name}] batch {batch['number']}: cherry-pick completed",
                           summary, key=f"done-{self.stage_row(batch['id'], Stage.CHERRY_PICK)['attempt']}")
        self._move(batch, Stage.BUILD)
        return True

    def _build(self, track: Track, batch: Dict) -> bool:
        gate = self._gate(track, batch, Stage.BUILD, ApprovalType.BUILD,
                          f"Build {batch['working_branch']} with {track.build.job or 'the builder'} "
                          f"(about {track.build.timeout_minutes} min budget)")
        if gate in ("REQUESTED", "PENDING"):
            return gate == "REQUESTED"
        if gate == ApprovalState.REJECTED.value:
            return self._reject(track, batch, Stage.BUILD,
                                f"build {self._decided(batch['id'], ApprovalType.BUILD)}")
        before = self.builds.latest(batch["id"])
        self._set(batch["id"], Stage.BUILD, StageStatus.RUNNING, summary="building")
        row = self.builds.step(track, batch)
        if row is None:
            current = self.builds.latest(batch["id"])
            changed = before is None or (current and current["status"] != before["status"])
            if current:
                self._set(batch["id"], Stage.BUILD, StageStatus.RUNNING,
                          summary=f"{current['job']} #{current['build_number'] or '?'} "
                                  f"{current['status'].lower()}", build_id=current["id"])
            return bool(changed)
        if row["status"] == BuildStatus.SUCCESS.value:
            self._set(batch["id"], Stage.BUILD, StageStatus.PASSED,
                      summary=f"{row['job']} #{row['build_number']} succeeded", build_id=row["id"])
            self._move(batch, Stage.TESTING)
            return True
        category = row["failure_category"] or "UNKNOWN"
        if category in RETRYABLE and row["attempt"] <= track.build.max_retries:
            self.store.log("WARNING", f"build attempt {row['attempt']} failed ({category}); "
                           "retrying automatically", track_id=track.id, batch_id=batch["id"],
                           stage="BUILD")
            self.builds.trigger(track, batch, row["attempt"] + 1, actor="automation-retry")
            self._set(batch["id"], Stage.BUILD, StageStatus.RUNNING,
                      summary=f"retrying after {category}", retries=row["attempt"])
            return True
        return self._fail(
            track, batch, Stage.BUILD,
            f"{row['job']} #{row['build_number'] or '?'} {row['status']}: {row['failure_reason']}",
            event=NotificationEvent.BUILD_FAILED)

    def _testing(self, track: Track, batch: Dict) -> bool:
        build = self.builds.latest(batch["id"])
        component = track.component(batch["component"])
        prep = self.stage_row(batch["id"], Stage.BRANCH_PREP) or {}
        try:
            head_version = self.git.read_version(track.id, component, batch["head_sha"])
        except Exception:  # noqa: BLE001 - the builtin check reports it
            head_version = ""
        context = {
            "working_branch": batch["working_branch"], "head_sha": batch["head_sha"],
            "component_kind": component.kind, "head_version": head_version,
            "base_version": (prep.get("details") or {}).get("base_version", ""),
            "expected_artifacts": ["*.deb"] if component.kind == "kernel" else [],
            "protected_moved_by_apm": False,
        }
        self._set(batch["id"], Stage.TESTING, StageStatus.RUNNING, summary="running test stages")
        result = self.tests.step(track, batch, build, context)
        if result is None:
            return False
        rows = self.tests.rows(batch["id"])
        summary = ", ".join(f"{r['stage']}={r['status']}" for r in rows)
        if result == "FAILED":
            failed = [r for r in rows if r["status"] == TestStatus.FAILED.value and r["required"]]
            return self._fail(track, batch, Stage.TESTING,
                              "; ".join(f"{r['stage']}: {r['failure_reason']}" for r in failed),
                              event=NotificationEvent.TESTS_FAILED)
        self._set(batch["id"], Stage.TESTING, StageStatus(result), summary=summary)
        self._move(batch, Stage.QA)
        return True

    def _qa(self, track: Track, batch: Dict) -> bool:
        policy = self.tests.qa_policy(track)
        if policy is None:
            self._set(batch["id"], Stage.QA, StageStatus.SKIPPED, summary="no QA stage configured")
            self._move(batch, Stage.PR_PREPARATION)
            return True
        build = self.builds.latest(batch["id"])
        row = self.tests.qa_row(batch["id"])
        if policy.runner == "mock":
            if not row or row["status"] in (TestStatus.PENDING.value, TestStatus.RUNNING.value):
                self.tests.open_qa(track, batch, build)
                row = self.tests.record_qa(batch["id"], policy.mock_outcome.upper() == "PASSED",
                                           "mock-qa", "simulated QA result (mock runner)")
            return self._qa_result(track, batch, row)
        # manual (and jenkins until a QA system is integrated): a person decides,
        # through a QA_ACCEPTANCE approval - whatever the approval policy says.
        if not row or row["status"] not in (TestStatus.PENDING.value, TestStatus.RUNNING.value,
                                            TestStatus.PASSED.value, TestStatus.FAILED.value):
            row = self.tests.open_qa(track, batch, build)
        if row["status"] in (TestStatus.PASSED.value, TestStatus.FAILED.value):
            return self._qa_result(track, batch, row)
        if row["status"] == TestStatus.PENDING.value or not row["started_at"]:
            row = self.tests.open_qa(track, batch, build)
        gate = self._gate(track, batch, Stage.QA, ApprovalType.QA_ACCEPTANCE,
                          f"QA validation of {batch['working_branch']} "
                          f"(build {build['job'] if build else '?'} #{build['build_number'] if build else '?'})",
                          force=True)
        if gate in ("REQUESTED", "PENDING"):
            return gate == "REQUESTED"
        approval = self.approvals.latest(batch["id"], ApprovalType.QA_ACCEPTANCE)
        row = self.tests.record_qa(batch["id"], gate == ApprovalState.APPROVED.value,
                                   approval["decided_by"], approval.get("comment") or "")
        return self._qa_result(track, batch, row)

    def _qa_result(self, track: Track, batch: Dict, row: Dict) -> bool:
        passed = row["status"] == TestStatus.PASSED.value
        self.notifier.emit(NotificationEvent.QA_COMPLETED, track, batch["id"],
                           f"[{track.name}] batch {batch['number']}: QA {'passed' if passed else 'failed'}",
                           row["summary"] or "", key=f"qa-{row['attempt']}")
        if not passed:
            return self._fail(track, batch, Stage.QA, row["failure_reason"] or "QA rejected")
        self._set(batch["id"], Stage.QA, StageStatus.PASSED, summary=row["summary"])
        self._move(batch, Stage.PR_PREPARATION)
        return True

    def _pr(self, track: Track, batch: Dict) -> bool:
        state = readiness.evaluate(self.store, track, batch, self.approvals)
        if not state.ready:
            changed = self._set(batch["id"], Stage.PR_PREPARATION, StageStatus.BLOCKED,
                                failure_reason="; ".join(state.blockers), checks=state.checks)
            self._batch(batch["id"], status=BatchStatus.BLOCKED,
                        error="not ready: " + "; ".join(state.blockers))
            return changed
        self.prs.preview(track, batch)
        gate = self._gate(track, batch, Stage.PR_PREPARATION, ApprovalType.PR_READINESS,
                          f"Mark the consolidated PR for {batch['working_branch']} -> "
                          f"{batch['protected_branch']} ready for owner review")
        if gate in ("REQUESTED", "PENDING"):
            return gate == "REQUESTED"
        if gate == ApprovalState.REJECTED.value:
            return self._fail(track, batch, Stage.PR_PREPARATION,
                              f"PR readiness {self._decided(batch['id'], ApprovalType.PR_READINESS)}")
        record = self.prs.mark_ready(track, batch)
        self._set(batch["id"], Stage.PR_PREPARATION, StageStatus.PASSED,
                  summary=f"PR {record['status']}"
                          + (f" {record['external_number']}" if record.get("external_number") else
                             " - open it from the compare link"), checks=state.checks)
        self.notifier.emit(NotificationEvent.PR_READY, track, batch["id"],
                           f"[{track.name}] PR ready for review: {record['title']}",
                           f"{record.get('url') or record.get('compare_url') or 'compare link unavailable'}",
                           key="ready")
        self._move(batch, Stage.OWNER_REVIEW, BatchStatus.READY_FOR_REVIEW)
        return True

    def _owner_review(self, track: Track, batch: Dict) -> bool:
        record = self.prs.for_batch(batch["id"])
        decision = (record or {}).get("review_status", "NOT_STARTED")
        if decision == "APPROVED":
            self._set(batch["id"], Stage.OWNER_REVIEW, StageStatus.PASSED,
                      summary="owners approved the pull request")
            self._move(batch, Stage.MERGE, BatchStatus.IN_REVIEW)
            return True
        if decision == "CHANGES_REQUESTED":
            return self._fail(track, batch, Stage.OWNER_REVIEW,
                              "owners requested changes; roll back, fix upstream selection or cancel",
                              status=BatchStatus.BLOCKED)
        changed = self._set(batch["id"], Stage.OWNER_REVIEW, StageStatus.WAITING_APPROVAL,
                            summary="waiting for the owners' review")
        if batch["status"] != BatchStatus.IN_REVIEW.value:
            self._batch(batch["id"], status=BatchStatus.IN_REVIEW)
            self.prs.set_status(batch["id"], PRStatus.IN_REVIEW)
            changed = True
        return changed

    def _merge(self, track: Track, batch: Dict) -> bool:
        gate = self._gate(track, batch, Stage.MERGE, ApprovalType.MERGE,
                          f"Approve merging {batch['working_branch']} into {batch['protected_branch']} "
                          "(a person performs the merge)", force=True)
        if gate in ("REQUESTED", "PENDING"):
            return gate == "REQUESTED"
        if gate == ApprovalState.REJECTED.value:
            return self._reject(track, batch, Stage.MERGE,
                                f"merge {self._decided(batch['id'], ApprovalType.MERGE)}")
        if batch["status"] != BatchStatus.MERGE_APPROVED.value:
            self._set(batch["id"], Stage.MERGE, StageStatus.WAITING_APPROVAL,
                      summary="merge approved; waiting for a person to merge and record it")
            self._batch(batch["id"], status=BatchStatus.MERGE_APPROVED)
            self.prs.set_status(batch["id"], PRStatus.MERGE_APPROVED)
            return True
        return False

    def _cancel(self, track: Track, batch: Dict) -> bool:
        self.builds.cancel(batch["id"])
        for stage in BATCH_STAGES:
            row = self.stage_row(batch["id"], stage)
            if row and row["status"] not in {s.value for s in TERMINAL_STAGE}:
                self._set(batch["id"], stage, StageStatus.CANCELLED, failure_reason="cancelled")
        self.approvals.withdraw_open(batch["id"], "automation", "batch cancelled")
        self.store.execute(
            "UPDATE updates SET status = ?, batch_id = NULL, approval_status = 'NOT_REQUESTED', "
            "status_reason = ?, updated_at = ? WHERE batch_id = ? AND status IN (?, ?, ?)",
            (UpdateStatus.CANDIDATE.value, f"batch {batch['number']} was cancelled", now(),
             batch["id"], UpdateStatus.SELECTED.value, UpdateStatus.APPLIED.value,
             UpdateStatus.CONFLICT.value))
        self.prs.set_status(batch["id"], PRStatus.CLOSED)
        self._batch(batch["id"], status=BatchStatus.CANCELLED)
        self.store.log("WARNING", "batch cancelled", track_id=track.id, batch_id=batch["id"])
        return True

    # -- human actions -------------------------------------------------------

    def _open_batch(self, batch_id: int) -> Dict:
        batch = self.store.get("batches", batch_id)
        if batch is None:
            raise OrchestratorError(f"no batch {batch_id}", 404)
        if BatchStatus(batch["status"]) in CLOSED_BATCH:
            raise OrchestratorError(f"batch {batch_id} is {batch['status']}")
        return batch

    def request_cancel(self, batch_id: int, identity: Identity, reason: str = "") -> Dict:
        batch = self._open_batch(batch_id)
        if batch["status"] == BatchStatus.MERGE_APPROVED.value:
            raise OrchestratorError("merge is already approved; reject or record the merge instead")
        self._batch(batch_id, cancel_requested=1)
        self.store.audit(identity.user, "batch.cancel_requested", track_id=batch["track_id"],
                         batch_id=batch_id, subject_type="batch", subject_id=batch_id,
                         reason=reason)
        return self.store.get("batches", batch_id)

    def retry(self, batch_id: int, identity: Identity) -> Dict:
        batch = self._open_batch(batch_id)
        track = self.config.track(batch["track_id"])
        stage = Stage(batch["current_stage"])
        row = self.stage_row(batch_id, stage)
        if not row or row["status"] not in (StageStatus.FAILED.value, StageStatus.BLOCKED.value):
            raise OrchestratorError(f"{stage.value} has not failed; nothing to retry")
        if stage is Stage.BUILD:
            previous = self.builds.latest(batch_id)
            self._new_attempt(batch_id, Stage.BUILD, StageStatus.RUNNING)
            self.builds.trigger(track, batch, (previous["attempt"] + 1) if previous else 1,
                                actor=identity.user)
        elif stage is Stage.TESTING:
            self._new_attempt(batch_id, Stage.TESTING, StageStatus.RUNNING)
            self.tests.start_new_attempt(track, batch, self.builds.latest(batch_id))
        elif stage is Stage.QA:
            self._new_attempt(batch_id, Stage.QA)
            self._supersede(batch_id, [ApprovalType.QA_ACCEPTANCE], identity.user, "QA retried")
            self.tests.open_qa(track, batch, self.builds.latest(batch_id))
        elif stage is Stage.PR_PREPARATION:
            self._new_attempt(batch_id, Stage.PR_PREPARATION)
            self._supersede(batch_id, [ApprovalType.PR_READINESS], identity.user,
                            "PR readiness retried")
        elif stage in (Stage.BRANCH_PREP, Stage.CHERRY_PICK):
            return self.rollback(batch_id, identity, reason="retry from a fresh branch")
        else:
            raise OrchestratorError(f"{stage.value} cannot be retried; roll back or cancel")
        self._unblock_after(batch_id, stage)
        self._batch(batch_id, status=BatchStatus.RUNNING, error=None)
        self.store.audit(identity.user, "batch.retry", track_id=track.id, batch_id=batch_id,
                         subject_type="stage", subject_id=stage.value)
        return self.store.get("batches", batch_id)

    def _supersede(self, batch_id: int, kinds: List[ApprovalType], actor: str, reason: str) -> None:
        for kind in kinds:
            for row in self.store.all(
                "SELECT * FROM approvals WHERE batch_id = ? AND type = ? AND state IN (?, ?, ?)",
                (batch_id, kind.value, ApprovalState.APPROVED.value,
                 ApprovalState.REJECTED.value, ApprovalState.PENDING.value),
            ):
                self.store.update("approvals", row["id"], state=ApprovalState.WITHDRAWN,
                                  comment=f"{row.get('comment') or ''} [superseded: {reason}]".strip())
                self.store.audit(actor, "approval.superseded", track_id=row["track_id"],
                                 batch_id=batch_id, subject_type="approval",
                                 subject_id=row["id"], reason=reason)

    def rollback(self, batch_id: int, identity: Identity, reason: str = "rollback") -> Dict:
        """Discard the working branch's commits and start again from BRANCH_PREP.
        Only the apm/ working branch is reset; the protected branch is untouched."""
        batch = self._open_batch(batch_id)
        if batch["status"] == BatchStatus.MERGE_APPROVED.value:
            raise OrchestratorError("merge is already approved; a rollback would invalidate it")
        track = self.config.track(batch["track_id"])
        if batch["base_sha"]:
            try:
                self.git.checkout_at(track.id, track.component(batch["component"]),
                                     batch["working_branch"], batch["base_sha"])
            except IntegrationDisabled:
                pass
        self.builds.cancel(batch_id)
        self.store.execute(
            "UPDATE batch_items SET pick_result = NULL, picked_sha = NULL, "
            "conflict_files_json = '[]', error = NULL, attempted_at = NULL WHERE batch_id = ?",
            (batch_id,))
        self.store.execute(
            "UPDATE updates SET status = ?, status_reason = ?, updated_at = ? WHERE batch_id = ?",
            (UpdateStatus.SELECTED.value, f"reset by {reason}", now(), batch_id))
        self._supersede(batch_id, DOWNSTREAM_APPROVALS, identity.user, reason)
        record = self.prs.for_batch(batch_id)
        if record:
            self.store.execute("DELETE FROM pull_requests WHERE id = ?", (record["id"],))
        for stage in BATCH_STAGES[BATCH_STAGES.index(Stage.BRANCH_PREP):]:
            self._new_attempt(batch_id, stage)
        self._batch(batch_id, current_stage=Stage.BRANCH_PREP, status=BatchStatus.QUEUED,
                    head_sha=batch["base_sha"], checkpoint_sha=batch["base_sha"], error=None)
        self.store.audit(identity.user, "batch.rollback", track_id=track.id, batch_id=batch_id,
                         subject_type="batch", subject_id=batch_id, reason=reason,
                         reset_to=batch["base_sha"])
        self.store.log("WARNING", f"batch rolled back to {str(batch['base_sha'])[:12]}: {reason}",
                       track_id=track.id, batch_id=batch_id, stage="BRANCH_PREP")
        return self.store.get("batches", batch_id)

    def skip_conflicts(self, batch_id: int, identity: Identity) -> Dict:
        """With on_conflict=stop: set the conflicting commit(s) aside and continue."""
        batch = self._open_batch(batch_id)
        if batch["current_stage"] != Stage.CHERRY_PICK.value:
            raise OrchestratorError("the batch is not stopped at a cherry-pick conflict")
        rows = self.store.all(
            "SELECT * FROM batch_items WHERE batch_id = ? AND pick_result = ?",
            (batch_id, PickResult.CONFLICT.value))
        if not rows:
            raise OrchestratorError("no conflict to skip")
        self.store.execute(
            "UPDATE batch_items SET pick_result = 'SKIPPED' WHERE batch_id = ? AND pick_result = ?",
            (batch_id, PickResult.CONFLICT.value))
        self._new_attempt(batch_id, Stage.CHERRY_PICK, StageStatus.RUNNING)
        self._unblock_after(batch_id, Stage.CHERRY_PICK)
        self._batch(batch_id, status=BatchStatus.RUNNING, error=None)
        self.store.audit(identity.user, "batch.skip_conflicts", track_id=batch["track_id"],
                         batch_id=batch_id, subject_type="batch", subject_id=batch_id,
                         skipped=[r["update_id"] for r in rows])
        return self.store.get("batches", batch_id)

    def record_review(self, batch_id: int, identity: Identity, decision: str,
                      comment: str = "") -> Dict:
        batch = self._open_batch(batch_id)
        track = self.config.track(batch["track_id"])
        if batch["current_stage"] != Stage.OWNER_REVIEW.value:
            raise OrchestratorError("the batch is not waiting for owner review")
        if not identity.has(Role.APPROVER) or identity.user not in track.owners.approvers:
            raise OrchestratorError(f"{identity.user} is not an owner of {track.name}", 403)
        decision = decision.upper()
        if decision not in ("APPROVED", "CHANGES_REQUESTED"):
            raise OrchestratorError("decision must be APPROVED or CHANGES_REQUESTED", 400)
        record = self.prs.for_batch(batch_id)
        self.store.update("pull_requests", record["id"], review_status=decision, updated_at=now())
        self.store.audit(identity.user, f"review.{decision.lower()}", track_id=track.id,
                         batch_id=batch_id, subject_type="pull_request",
                         subject_id=record["id"], comment=comment)
        return self.store.get("batches", batch_id)

    def record_merged(self, batch_id: int, identity: Identity, merge_sha: str = "",
                      comment: str = "") -> Dict:
        """A person merged the PR on GitHub; record it. APM itself never merges."""
        batch = self._open_batch(batch_id)
        track = self.config.track(batch["track_id"])
        if batch["status"] != BatchStatus.MERGE_APPROVED.value:
            raise OrchestratorError("merge has not been approved for this batch")
        if not identity.has(Role.APPROVER) or identity.user not in track.owners.approvers:
            raise OrchestratorError(f"{identity.user} is not an owner of {track.name}", 403)
        self._set(batch_id, Stage.MERGE, StageStatus.PASSED,
                  summary=f"merged by a person, recorded by {identity.user}"
                          + (f" ({merge_sha[:12]})" if merge_sha else ""), merge_sha=merge_sha)
        self._batch(batch_id, status=BatchStatus.MERGED)
        self.prs.set_status(batch_id, PRStatus.MERGED)
        self.store.execute(
            "UPDATE updates SET status = ?, updated_at = ? WHERE batch_id = ? AND status = ?",
            (UpdateStatus.MERGED.value, now(), batch_id, UpdateStatus.APPLIED.value))
        self.store.audit(identity.user, "batch.merged_recorded", track_id=track.id,
                         batch_id=batch_id, subject_type="batch", subject_id=batch_id,
                         merge_sha=merge_sha, comment=comment)
        return self.store.get("batches", batch_id)

    def check_pr_ready(self, approval: Dict) -> Optional[str]:
        """Veto for a PR_READINESS approval whose batch is no longer ready."""
        if approval["type"] != ApprovalType.PR_READINESS.value or not approval["batch_id"]:
            return None
        batch = self.store.get("batches", approval["batch_id"])
        track = self.config.track(batch["track_id"])
        state = readiness.evaluate(self.store, track, batch, self.approvals)
        return None if state.ready else "; ".join(state.blockers)


def _json(value) -> str:
    import json
    return json.dumps(value or [])
