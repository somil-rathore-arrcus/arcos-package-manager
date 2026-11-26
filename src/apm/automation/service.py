"""The automation facade: wiring, read models and the human actions.

The API and the CLI both use this object, so there is one place where
providers are chosen from configuration and one place where an action checks
who is asking. Read models (overview, track, pipeline...) are assembled here
from the store; nothing in a read path touches git or a remote system.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

from ..config import ROOT, Environment
from .analysis import UpdateAnalyzer
from .approvals import ApprovalEngine, ApprovalError
from .auth import AuthService, Identity
from .builds import BuildService
from .discovery import DiscoveryService
from .enums import (
    ApprovalState, BATCH_STAGES, BatchStatus, BuildStatus, CLOSED_BATCH, OPEN_UPDATE,
    Priority, Role, Stage, StageStatus, TestStatus, UpdateStatus,
)
from .notifications import NotificationService
from .orchestrator import Orchestrator, OrchestratorError
from .providers import IntegrationDisabled
from .providers.builders import BuilderProvider, DisabledBuilder, JenkinsBuilder, MockBuilder
from .providers.git import DisabledGitProvider, GitProvider, LocalGitProvider
from .providers.pr import PullRequestProvider, build_provider
from .pull_requests import PullRequestManager
from . import readiness
from .store import StateStore, now, parse_time
from .testing import TestOrchestrator
from .tracks import AutomationConfig, Track, load_config

log = logging.getLogger(__name__)

DB_ENV = "APM_AUTOMATION_DB"
WORKSPACE_ENV = "APM_AUTOMATION_WORKSPACE"


class AutomationService:
    def __init__(self, config: AutomationConfig, store: StateStore, *,
                 git: Optional[GitProvider] = None, builder: Optional[BuilderProvider] = None,
                 pr_provider: Optional[PullRequestProvider] = None, channels=None,
                 auth: Optional[AuthService] = None,
                 environment: Optional[Environment] = None) -> None:
        self.config = config
        self.store = store
        self.environment = environment or Environment()
        integrations = config.integrations
        self.git = git or self._git()
        self.builder = builder or self._builder()
        self.notifier = NotificationService(store, integrations, channels)
        self.auth = auth or AuthService(config)
        self.approvals = ApprovalEngine(store, config, self.auth, self.notifier)
        self.analyzer = UpdateAnalyzer()
        self.discovery = DiscoveryService(store, config, self.git, self.analyzer, self.notifier)
        self.builds = BuildService(store, self.builder, self.notifier)
        self.tests = TestOrchestrator.default(store, self.builder, integrations.tests.provider)
        self.prs = PullRequestManager(store, pr_provider or build_provider(integrations.pull_requests))
        self.push_enabled = bool(integrations.git.push and self.environment.allow_push)
        self.orchestrator = Orchestrator(
            store, config, self.git, self.approvals, self.builds, self.tests, self.prs,
            self.notifier, self.discovery, push_enabled=self.push_enabled)
        self.sync_tracks()

    # -- wiring --------------------------------------------------------------

    def _git(self) -> GitProvider:
        settings = self.config.integrations.git
        if settings.mode == "disabled":
            return DisabledGitProvider()
        root = Path(os.environ.get(WORKSPACE_ENV, "") or Path(
            self.environment.workspace_dir or ROOT / "workspace") / settings.workspace_subdir)
        return LocalGitProvider(
            root, allow_push=bool(settings.push and self.environment.allow_push),
            long_timeout=max(self.environment.git_long_timeout, 900),
            committer_name=self.environment.committer_name,
            committer_email=self.environment.committer_email)

    def _builder(self) -> BuilderProvider:
        settings = self.config.integrations.builder
        if settings.provider == "mock":
            return MockBuilder()
        try:
            return JenkinsBuilder(settings.jenkins)
        except IntegrationDisabled as exc:
            return DisabledBuilder(str(exc))

    @property
    def git_enabled(self) -> bool:
        return not isinstance(self.git, DisabledGitProvider)

    def sync_tracks(self) -> None:
        fingerprint = self.config.fingerprint()
        for track in self.config.tracks:
            self.store.execute(
                "INSERT INTO tracks (id, name, config_hash, synced_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET name = excluded.name, "
                "config_hash = excluded.config_hash, synced_at = excluded.synced_at",
                (track.id, track.name, fingerprint, now()))

    # -- identity --------------------------------------------------------------

    def require(self, identity: Identity, role: Role) -> None:
        self.auth.require(identity, role)

    # -- actions ---------------------------------------------------------------

    def request_discovery(self, track_id: str, identity: Identity) -> Dict:
        self.require(identity, Role.OPERATOR)
        return self.discovery.request(track_id, identity.user)

    def create_batch(self, track_id: str, component: str, update_ids: List[int],
                     identity: Identity, title: Optional[str] = None) -> Dict:
        self.require(identity, Role.OPERATOR)
        return self.orchestrator.create_batch(track_id, component, update_ids, identity.user, title)

    def review_update(self, update_id: int, status: str, reason: str, identity: Identity) -> Dict:
        self.require(identity, Role.OPERATOR)
        row = self.store.get("updates", update_id)
        if row is None:
            raise OrchestratorError(f"no update {update_id}", 404)
        if row["batch_id"] is not None:
            raise OrchestratorError("the update is in a batch; change the batch instead")
        allowed = {UpdateStatus.CANDIDATE.value, UpdateStatus.NOT_RELEVANT.value,
                   UpdateStatus.NEEDS_REVIEW.value, UpdateStatus.DISCOVERED.value}
        if status not in allowed or row["status"] not in allowed | {UpdateStatus.REJECTED.value}:
            raise OrchestratorError(f"cannot move {row['status']} to {status}", 400)
        if not reason.strip():
            raise OrchestratorError("a reason is required", 400)
        self.store.update("updates", update_id, status=status,
                          status_reason=f"{reason.strip()} ({identity.user})", updated_at=now())
        self.store.audit(identity.user, "update.reviewed", track_id=row["track_id"],
                         subject_type="update", subject_id=update_id,
                         before=row["status"], after=status, reason=reason)
        return self.store.get("updates", update_id)

    def decide(self, approval_id: int, identity: Identity, approve: bool, comment: str) -> Dict:
        if not identity.authenticated:
            raise ApprovalError("approvals need an authenticated identity", 401)
        return self.approvals.decide(approval_id, identity, approve, comment,
                                     check=self.orchestrator.check_pr_ready)

    def create_approval(self, batch_id: int, kind, identity: Identity, comment: str = "") -> Dict:
        """Ask again for an approval of a gate (e.g. after a withdrawn request)."""
        self.require(identity, Role.OPERATOR)
        batch = self._batch(batch_id)
        track = self.config.track(batch["track_id"])
        return self.approvals.request(track, batch_id, kind, identity.user,
                                      risk=self.orchestrator._risk(batch_id),
                                      note=comment or None)

    def cancel(self, batch_id: int, identity: Identity, reason: str = "") -> Dict:
        self.require(identity, Role.OPERATOR)
        return self.orchestrator.request_cancel(batch_id, identity, reason)

    def retry(self, batch_id: int, identity: Identity) -> Dict:
        self.require(identity, Role.OPERATOR)
        return self.orchestrator.retry(batch_id, identity)

    def rollback(self, batch_id: int, identity: Identity, reason: str) -> Dict:
        self.require(identity, Role.OPERATOR)
        return self.orchestrator.rollback(batch_id, identity, reason or "rollback requested")

    def skip_conflicts(self, batch_id: int, identity: Identity) -> Dict:
        self.require(identity, Role.OPERATOR)
        return self.orchestrator.skip_conflicts(batch_id, identity)

    def record_review(self, batch_id: int, identity: Identity, decision: str, comment: str) -> Dict:
        self.require(identity, Role.APPROVER)
        return self.orchestrator.record_review(batch_id, identity, decision, comment)

    def record_merged(self, batch_id: int, identity: Identity, merge_sha: str, comment: str) -> Dict:
        self.require(identity, Role.APPROVER)
        return self.orchestrator.record_merged(batch_id, identity, merge_sha, comment)

    def set_paused(self, track_id: str, paused: bool, identity: Identity) -> Dict:
        self.require(identity, Role.OPERATOR)
        track = self.config.track(track_id)
        self.store.update("tracks", track.id, paused=paused)
        self.store.audit(identity.user, "track.paused" if paused else "track.resumed",
                         track_id=track.id, subject_type="track", subject_id=track.id)
        return self.track_view(track.id)

    # -- read models -----------------------------------------------------------

    def _batch(self, batch_id: int) -> Dict:
        batch = self.store.get("batches", batch_id)
        if batch is None:
            raise OrchestratorError(f"no batch {batch_id}", 404)
        return batch

    def worker_status(self) -> Dict:
        row = self.store.one("SELECT * FROM workers ORDER BY heartbeat_at DESC LIMIT 1")
        if not row:
            return {"running": False, "last_heartbeat": None, "id": None}
        moment = parse_time(row["heartbeat_at"])
        age = (parse_time(now()) - moment).total_seconds() if moment else None
        return {"running": row["state"] == "running" and age is not None and age < 120,
                "last_heartbeat": row["heartbeat_at"], "id": row["id"],
                "age_seconds": age}

    def track_view(self, track_id: str) -> Dict:
        track = self.config.track(track_id)
        row = self.store.get("tracks", track.id) or {}
        state = row.get("state") or {}
        components = []
        for component in track.components:
            live = (state.get("components") or {}).get(component.name, {})
            components.append({
                "name": component.name, "kind": component.kind,
                "repository": component.repository,
                "protected_branch": component.protected_branch,
                "upstream_repository": component.upstream_repository,
                "upstream_branch": component.upstream_branch,
                "current_version": live.get("current_version") or component.current_version,
                "target_version": live.get("target_version") or component.target_version,
                "version_source": "repository" if live.get("current_version") else "config",
                "missing_commits": live.get("missing_commits"),
                "last_checked": live.get("checked_at"),
                "patch_id_note": live.get("patch_id_note"),
            })
        counts = {r["status"]: r["n"] for r in self.store.all(
            "SELECT status, COUNT(*) AS n FROM updates WHERE track_id = ? GROUP BY status",
            (track.id,))}
        latest_batch = self.store.one(
            "SELECT * FROM batches WHERE track_id = ? ORDER BY id DESC LIMIT 1", (track.id,))
        latest_run = self.store.one(
            "SELECT * FROM runs WHERE track_id = ? ORDER BY id DESC LIMIT 1", (track.id,))
        stages = self.stages(latest_batch["id"]) if latest_batch else []
        build = self.builds.latest(latest_batch["id"]) if latest_batch else None
        tests = self.tests.rows(latest_batch["id"]) if latest_batch else []
        qa = self.tests.qa_row(latest_batch["id"]) if latest_batch else None
        pr = self.prs.for_batch(latest_batch["id"]) if latest_batch else None
        items = self._items(latest_batch["id"]) if latest_batch else []
        pending_security = self.store.scalar(
            f"SELECT COUNT(*) FROM updates WHERE track_id = ? AND priority = ? AND status IN "
            f"({','.join('?' for _ in OPEN_UPDATE)})",
            (track.id, Priority.CRITICAL.value, *[s.value for s in OPEN_UPDATE]))
        return {
            "id": track.id, "name": track.name, "description": track.description,
            "release_label": track.release_label, "enabled": track.enabled,
            "paused": bool(row.get("paused")), "mode": track.update_policy.mode,
            "working_branch_template": track.working_branch_template,
            "components": components,
            "last_discovery_at": row.get("last_discovery_at"),
            "next_discovery_at": row.get("next_discovery_at"),
            "monitoring_interval_minutes": track.monitoring.interval_minutes,
            "update_counts": counts, "pending_security": pending_security or 0,
            "pending_updates": sum(counts.get(s.value, 0) for s in OPEN_UPDATE),
            "applied_commits": sum(1 for i in items if i["pick_result"] == "APPLIED"),
            "conflicts": sum(1 for i in items if i["pick_result"] == "CONFLICT"),
            "latest_run": latest_run, "latest_batch": latest_batch, "stages": stages,
            "build": _build_summary(build), "tests": _test_summary(tests),
            "qa_status": qa["status"] if qa else None,
            "pr": _pr_summary(pr), "owners": track.owners.model_dump(),
            "unconfirmed": track.unconfirmed(), "todo": track.todo,
            "build_job": track.build.job,
        }

    def tracks_view(self) -> List[Dict]:
        return [self.track_view(t.id) for t in self.config.tracks]

    def overview(self) -> Dict:
        def count(sql: str, params=()) -> int:
            return int(self.store.scalar(sql, params) or 0)

        tracks = self.tracks_view()
        builds = {r["status"]: r["n"] for r in self.store.all(
            "SELECT status, COUNT(*) AS n FROM builds GROUP BY status")}
        tests = {r["status"]: r["n"] for r in self.store.all(
            "SELECT status, COUNT(*) AS n FROM test_results WHERE stage != 'qa_validation' "
            "GROUP BY status")}
        picks = {r["pick_result"]: r["n"] for r in self.store.all(
            "SELECT pick_result, COUNT(*) AS n FROM batch_items WHERE pick_result IS NOT NULL "
            "GROUP BY pick_result")}
        failing = count(
            f"SELECT COUNT(*) FROM batches WHERE status IN (?, ?)",
            (BatchStatus.FAILED.value, BatchStatus.BLOCKED.value))
        worker = self.worker_status()
        health = "HEALTHY"
        if failing:
            health = "ATTENTION"
        if not worker["running"]:
            health = "WORKER_STOPPED" if not failing else "ATTENTION"
        return {
            "generated_at": now(),
            "total_runs": count("SELECT COUNT(*) FROM runs"),
            "total_batches": count("SELECT COUNT(*) FROM batches"),
            "updates_discovered": count("SELECT COUNT(*) FROM updates"),
            "security_pending": count(
                f"SELECT COUNT(*) FROM updates WHERE priority = ? AND status IN "
                f"({','.join('?' for _ in OPEN_UPDATE)})",
                (Priority.CRITICAL.value, *[s.value for s in OPEN_UPDATE])),
            "approvals_pending": count("SELECT COUNT(*) FROM approvals WHERE state = ?",
                                       (ApprovalState.PENDING.value,)),
            "cherry_picks": {"applied": picks.get("APPLIED", 0),
                             "conflicts": picks.get("CONFLICT", 0),
                             "already_present": picks.get("EMPTY", 0),
                             "errors": picks.get("ERROR", 0)},
            "builds": {"succeeded": builds.get(BuildStatus.SUCCESS.value, 0),
                       "failed": sum(builds.get(s.value, 0) for s in (
                           BuildStatus.FAILURE, BuildStatus.TIMEOUT, BuildStatus.ERROR,
                           BuildStatus.ABORTED)),
                       "running": sum(builds.get(s.value, 0) for s in (
                           BuildStatus.QUEUED, BuildStatus.RUNNING, BuildStatus.PENDING))},
            "tests": {"passed": tests.get(TestStatus.PASSED.value, 0),
                      "failed": tests.get(TestStatus.FAILED.value, 0),
                      "blocked": tests.get(TestStatus.BLOCKED.value, 0)},
            "qa_pending": count(
                "SELECT COUNT(*) FROM test_results WHERE stage = 'qa_validation' AND status IN (?, ?)",
                (TestStatus.PENDING.value, TestStatus.RUNNING.value)),
            "prs_ready": count("SELECT COUNT(*) FROM batches WHERE status IN (?, ?, ?)",
                               (BatchStatus.READY_FOR_REVIEW.value, BatchStatus.IN_REVIEW.value,
                                BatchStatus.MERGE_APPROVED.value)),
            "batches_failing": failing,
            "pipeline_health": health,
            "worker": worker,
            "tracks": [{
                "id": t["id"], "name": t["name"], "paused": t["paused"], "mode": t["mode"],
                "pending_updates": t["pending_updates"], "pending_security": t["pending_security"],
                "latest_batch": _batch_summary(t["latest_batch"]),
                "current_version": _kernel_component(t).get("current_version"),
                "target_version": _kernel_component(t).get("target_version"),
            } for t in tracks],
            "integrations": self.integrations_view(),
            "auth": self.auth.describe(),
        }

    def stages(self, batch_id: int) -> List[Dict]:
        out = []
        for stage in BATCH_STAGES:
            row = self.orchestrator.stage_row(batch_id, stage)
            out.append({"stage": stage.value, **(row or {"status": StageStatus.PENDING.value})})
        return out

    def _items(self, batch_id: int) -> List[Dict]:
        return self.store.all(
            "SELECT bi.*, u.sha, u.short_sha, u.subject, u.priority, u.cves_json, u.status "
            "AS update_status FROM batch_items bi JOIN updates u ON u.id = bi.update_id "
            "WHERE bi.batch_id = ? ORDER BY bi.position", (batch_id,))

    def pipeline(self, track_id: Optional[str] = None, batch_id: Optional[int] = None) -> Dict:
        """Monitoring and analysis (per track) plus the batch stages."""
        if batch_id is None:
            row = self.store.one(
                "SELECT * FROM batches WHERE track_id = ? ORDER BY id DESC LIMIT 1", (track_id,))
            batch_id = row["id"] if row else None
        batch = self.store.get("batches", batch_id) if batch_id else None
        track_id = track_id or (batch["track_id"] if batch else None)
        run = self.store.one(
            "SELECT * FROM runs WHERE track_id = ? AND kind = 'DISCOVERY' ORDER BY id DESC LIMIT 1",
            (track_id,))
        monitoring = {"stage": Stage.MONITORING.value,
                      "status": _run_stage(run), "summary": _run_summary(run),
                      "started_at": run["started_at"] if run else None,
                      "finished_at": run["finished_at"] if run else None,
                      "failure_reason": run["error"] if run else None}
        analysis = dict(monitoring, stage=Stage.ANALYSIS.value)
        stages = [monitoring, analysis] + (self.stages(batch_id) if batch_id else [
            {"stage": s.value, "status": StageStatus.PENDING.value} for s in BATCH_STAGES])
        ready = None
        if batch:
            state = readiness.evaluate(self.store, self.config.track(batch["track_id"]),
                                       batch, self.approvals)
            ready = {"ready": state.ready, "blockers": state.blockers, "checks": state.checks}
        return {"track_id": track_id, "batch": batch, "stages": stages, "readiness": ready}

    def batch_detail(self, batch_id: int) -> Dict:
        batch = self._batch(batch_id)
        return {
            "batch": batch, "items": self._items(batch_id), "stages": self.stages(batch_id),
            "approvals": self.approvals.list(batch_id=batch_id),
            "builds": self.store.all(
                "SELECT id, attempt, provider, job, branch, build_number, url, status, queued_at, "
                "started_at, finished_at, duration_seconds, failure_reason, failure_category, "
                "artifacts_json, params_json FROM builds WHERE batch_id = ? ORDER BY attempt",
                (batch_id,)),
            "tests": _booleans(self.store.all(
                "SELECT id, stage, attempt, required, runner, status, started_at, finished_at, "
                "summary, failure_reason, owner, passed, failed, skipped, external_url, recorded_by "
                "FROM test_results WHERE batch_id = ? ORDER BY attempt, id", (batch_id,))),
            "pull_request": self.prs.for_batch(batch_id),
            "readiness": self.pipeline(batch_id=batch_id)["readiness"],
            "logs": self.logs(batch_id=batch_id, limit=200),
        }

    def updates(self, track: Optional[str] = None, priority: Optional[str] = None,
                cve: Optional[str] = None, repository: Optional[str] = None,
                status: Optional[str] = None, q: Optional[str] = None,
                component: Optional[str] = None, limit: int = 500) -> List[Dict]:
        clauses, params = [], []
        for column, value in (("track_id", track), ("priority", priority), ("status", status),
                              ("component", component)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        if repository:
            clauses.append("repository LIKE ?")
            params.append(f"%{repository}%")
        if cve:
            clauses.append("cves_json LIKE ?")
            params.append(f"%{cve.upper()}%")
        if q:
            clauses.append("(subject LIKE ? OR sha LIKE ?)")
            params += [f"%{q}%", f"{q}%"]
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.store.all(
            f"SELECT id, track_id, component, sha, short_sha, subject, author, authored_at, "
            f"repository, source_branch, position, kind, stable_version, patch_id, cves_json, "
            f"fixes_json, cc_stable, criticality, priority, evidence_json, relevance, "
            f"relevance_reason, duplicate_status, duplicate_of, status, status_reason, "
            f"approval_status, batch_id, discovered_at, updated_at FROM updates {where} "
            f"ORDER BY track_id, component, position LIMIT ?", [*params, limit])
        for row in rows:
            row["cc_stable"] = bool(row["cc_stable"])
        return rows

    def update(self, update_id: int) -> Dict:
        row = self.store.get("updates", update_id)
        if row is None:
            raise OrchestratorError(f"no update {update_id}", 404)
        row["cc_stable"] = bool(row["cc_stable"])
        return row

    def batches(self, track: Optional[str] = None, status: Optional[str] = None) -> List[Dict]:
        clauses, params = [], []
        if track:
            clauses.append("track_id = ?")
            params.append(track)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.store.all(f"SELECT * FROM batches {where} ORDER BY id DESC LIMIT 200", params)
        for row in rows:
            row["item_count"] = self.store.scalar(
                "SELECT COUNT(*) FROM batch_items WHERE batch_id = ?", (row["id"],))
        return rows

    def approvals_view(self, state: Optional[str] = None, track: Optional[str] = None,
                       kind: Optional[str] = None) -> List[Dict]:
        rows = self.approvals.list(state=state, track_id=track, kind=kind)
        for row in rows:
            batch = self.store.get("batches", row["batch_id"]) if row["batch_id"] else None
            row["batch"] = _batch_summary(batch)
        return rows

    def builds_view(self, track: Optional[str] = None) -> List[Dict]:
        where, params = ("WHERE b.track_id = ?", [track]) if track else ("", [])
        rows = self.store.all(
            f"SELECT b.id, b.batch_id, b.track_id, b.attempt, b.provider, b.job, b.branch, "
            f"b.build_number, b.url, b.status, b.queued_at, b.started_at, b.finished_at, "
            f"b.duration_seconds, b.failure_reason, b.failure_category, b.artifacts_json, "
            f"b.params_json, ba.number AS batch_number FROM builds b JOIN batches ba ON "
            f"ba.id = b.batch_id {where} ORDER BY b.id DESC LIMIT 200", params)
        for row in rows:
            row["tests"] = _booleans(self.store.all(
                "SELECT stage, attempt, status, required, summary FROM test_results WHERE "
                "batch_id = ? ORDER BY attempt, id", (row["batch_id"],)))
        return rows

    def build_log(self, build_id: int) -> Dict:
        row = self.store.get("builds", build_id)
        if row is None:
            raise OrchestratorError(f"no build {build_id}", 404)
        text = row["log_excerpt"] or ""
        if not text and row["status"] not in {s.value for s in (BuildStatus.PENDING,)}:
            try:
                text = self.builder.logs(self.builds.handle(row))
            except Exception as exc:  # noqa: BLE001
                text = f"(log unavailable: {exc})"
        from .redact import redact_text
        return {"build_id": build_id, "status": row["status"], "log": redact_text(text),
                "artifacts": row["artifacts"] or [],
                "diagnosis": (row["metadata"] or {}).get("diagnosis_evidence", [])}

    def test_detail(self, test_id: int) -> Dict:
        row = self.store.get("test_results", test_id)
        if row is None:
            raise OrchestratorError(f"no test result {test_id}", 404)
        row.pop("state", None)
        return row

    def pull_requests(self, track: Optional[str] = None) -> List[Dict]:
        where, params = ("WHERE p.track_id = ?", [track]) if track else ("", [])
        return self.store.all(
            f"SELECT p.id, p.batch_id, p.track_id, p.provider, p.status, p.title, p.base, p.head, "
            f"p.repository, p.external_number, p.url, p.compare_url, p.review_status, p.created_at, "
            f"p.updated_at, p.payload_json, ba.status AS batch_status, ba.number AS batch_number "
            f"FROM pull_requests p JOIN batches ba ON ba.id = p.batch_id {where} "
            f"ORDER BY p.id DESC", params)

    def pull_request(self, pr_id: int) -> Dict:
        row = self.store.get("pull_requests", pr_id)
        if row is None:
            raise OrchestratorError(f"no pull request {pr_id}", 404)
        return row

    def notifications(self, track: Optional[str] = None, limit: int = 200) -> List[Dict]:
        where, params = ("WHERE track_id = ?", [track]) if track else ("", [])
        return self.store.all(
            f"SELECT * FROM notifications {where} ORDER BY id DESC LIMIT ?", [*params, limit])

    def logs(self, track: Optional[str] = None, batch_id: Optional[int] = None,
             level: Optional[str] = None, run_id: Optional[int] = None,
             limit: int = 300) -> List[Dict]:
        clauses, params = [], []
        for column, value in (("track_id", track), ("batch_id", batch_id),
                              ("level", level.upper() if level else None), ("run_id", run_id)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self.store.all(f"SELECT * FROM logs {where} ORDER BY id DESC LIMIT ?",
                              [*params, limit])

    def audit(self, track: Optional[str] = None, actor: Optional[str] = None,
              limit: int = 300) -> List[Dict]:
        clauses, params = [], []
        for column, value in (("track_id", track), ("actor", actor)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self.store.all(f"SELECT * FROM audit {where} ORDER BY id DESC LIMIT ?",
                              [*params, limit])

    def runs(self, track: Optional[str] = None, limit: int = 100) -> List[Dict]:
        where, params = ("WHERE track_id = ?", [track]) if track else ("", [])
        return self.store.all(f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ?",
                              [*params, limit])

    def integrations_view(self) -> Dict:
        i = self.config.integrations
        return {
            "git": {"mode": i.git.mode, "push": i.git.push, "provider": self.git.name,
                    "push_effective": self.push_enabled},
            "builder": {"provider": i.builder.provider, "active": self.builder.name,
                        "jenkins_url": i.builder.jenkins.url or None,
                        "credential_env": [i.builder.jenkins.user_env, i.builder.jenkins.token_env],
                        "disabled_reason": getattr(self.builder, "reason", None)},
            "tests": {"provider": i.tests.provider},
            "pull_requests": {"provider": i.pull_requests.provider, "enabled": i.pull_requests.enabled,
                              "active": self.prs.provider.name,
                              "credential_env": i.pull_requests.github.token_env,
                              "disabled_reason": getattr(self.prs.provider, "reason", None)},
            "notifications": self.notifier.describe(),
        }

    def config_view(self) -> Dict:
        """Everything about configuration a person may see. Names of credential
        variables are shown; their values never are."""
        tracks = []
        for track in self.config.tracks:
            data = track.model_dump(mode="json")
            data["unconfirmed"] = track.unconfirmed()
            tracks.append(data)
        return {
            "source": self.config.source, "fingerprint": self.config.fingerprint(),
            "integrations": self.integrations_view(), "auth": self.auth.describe(),
            "roles": {user: [r.value for r in roles]
                      for user, roles in self.config.access.users.items()},
            "tracks": tracks,
        }


def _booleans(rows: List[Dict], keys=("required",)) -> List[Dict]:
    for row in rows:
        for key in keys:
            if key in row:
                row[key] = bool(row[key])
    return rows


def _kernel_component(track: Dict) -> Dict:
    components = track["components"] or [{}]
    return next((c for c in components if c.get("kind") == "kernel"), components[0])


def _run_stage(run: Optional[Dict]) -> str:
    if not run:
        return StageStatus.PENDING.value
    return {"QUEUED": StageStatus.PENDING.value, "RUNNING": StageStatus.RUNNING.value,
            "SUCCEEDED": StageStatus.PASSED.value, "FAILED": StageStatus.FAILED.value,
            "CANCELLED": StageStatus.CANCELLED.value}[run["status"]]


def _run_summary(run: Optional[Dict]) -> Optional[str]:
    if not run:
        return "no discovery run yet"
    totals: Dict[str, int] = {}
    for counts in (run.get("summary") or {}).get("components", {}).values():
        for key in ("read", "new", "candidates", "duplicates", "critical"):
            totals[key] = totals.get(key, 0) + int(counts.get(key, 0))
    if not totals:
        return run["status"].lower()
    return (f"{totals['read']} read, {totals['new']} new, {totals['candidates']} candidates, "
            f"{totals['duplicates']} duplicates, {totals['critical']} critical")


def _batch_summary(batch: Optional[Dict]) -> Optional[Dict]:
    if not batch:
        return None
    return {k: batch[k] for k in ("id", "number", "track_id", "component", "title", "status",
                                  "current_stage", "working_branch", "protected_branch")}


def _build_summary(build: Optional[Dict]) -> Optional[Dict]:
    if not build:
        return None
    return {k: build.get(k) for k in ("id", "job", "build_number", "status", "url", "attempt",
                                      "failure_reason", "provider")}


def _test_summary(rows: List[Dict]) -> Dict:
    return {"total": len(rows),
            "passed": sum(1 for r in rows if r["status"] == "PASSED"),
            "failed": sum(1 for r in rows if r["status"] == "FAILED"),
            "pending": sum(1 for r in rows if r["status"] in ("PENDING", "RUNNING")),
            "blocked": sum(1 for r in rows if r["status"] == "BLOCKED")}


def _pr_summary(pr: Optional[Dict]) -> Optional[Dict]:
    if not pr:
        return None
    return {k: pr.get(k) for k in ("id", "status", "title", "external_number", "url",
                                   "compare_url", "review_status")}


def default_db_path() -> Path:
    configured = os.environ.get(DB_ENV, "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else ROOT / path
    return ROOT / "out" / "automation" / "state.db"


def build_service(config: Optional[AutomationConfig] = None,
                  db_path: Optional[Path] = None) -> AutomationService:
    environment = Environment.from_env()
    config = config or load_config()
    store = StateStore(db_path or default_db_path())
    return AutomationService(config, store, environment=environment)


@lru_cache(maxsize=1)
def get_automation() -> AutomationService:
    return build_service()
