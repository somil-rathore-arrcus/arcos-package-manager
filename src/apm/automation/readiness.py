"""The one rule nothing may bypass: a batch is ready for review only when every
required build, test and QA result is in and passed.

Evaluated where readiness matters - before the PR payload is offered for
approval, and again at the moment someone approves it - so a result that
changed in between cannot slip through.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

from .enums import (
    ApprovalType, BuildStatus, GOOD_STAGE, PickResult, Stage, StageStatus, TestStage,
    TestStatus,
)
from .store import StateStore
from .tracks import Track


@dataclass
class Readiness:
    ready: bool
    blockers: List[str] = field(default_factory=list)
    checks: List[Dict] = field(default_factory=list)


def evaluate(store: StateStore, track: Track, batch: Dict, approvals) -> Readiness:
    checks: List[Dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    if batch.get("cancel_requested"):
        check("not cancelled", False, "cancellation requested")

    check("selection approved",
          approvals.is_approved(track, batch["id"], ApprovalType.UPDATE_SELECTION),
          "UPDATE_SELECTION approval")

    pick = _stage(store, batch["id"], Stage.CHERRY_PICK)
    check("cherry-pick finished", bool(pick) and StageStatus(pick["status"]) in GOOD_STAGE,
          pick["status"] if pick else "not run")
    items = store.all("SELECT * FROM batch_items WHERE batch_id = ?", (batch["id"],))
    applied = sum(1 for i in items if i["pick_result"] == PickResult.APPLIED.value)
    conflicts = sum(1 for i in items if i["pick_result"] == PickResult.CONFLICT.value)
    check("at least one commit applied", applied > 0, f"{applied} applied")
    if track.update_policy.block_ready_on_conflicts:
        check("no parked conflicts", conflicts == 0, f"{conflicts} conflict(s)")

    build = store.one("SELECT * FROM builds WHERE batch_id = ? ORDER BY attempt DESC LIMIT 1",
                      (batch["id"],))
    check("build succeeded", bool(build) and build["status"] == BuildStatus.SUCCESS.value,
          f"{build['job']} #{build['build_number']}: {build['status']}" if build else "no build")
    if build and batch.get("head_sha"):
        params = build.get("params") or {}
        built_head = (build.get("metadata") or {}).get("head_sha")
        check("build is of the current head",
              not built_head or built_head == batch["head_sha"],
              f"built {str(built_head)[:12]}, head {batch['head_sha'][:12]}" if built_head
              else f"branch {params.get('BRANCH', build['branch'])}")

    attempt = store.scalar(
        "SELECT MAX(attempt) FROM test_results WHERE batch_id = ? AND stage != ?",
        (batch["id"], TestStage.QA_VALIDATION.value))
    rows = store.all(
        "SELECT * FROM test_results WHERE batch_id = ? AND attempt = ? AND stage != ?",
        (batch["id"], attempt or 0, TestStage.QA_VALIDATION.value))
    configured = [s for s in track.tests.stages if s.name is not TestStage.QA_VALIDATION]
    by_stage = {r["stage"]: r for r in rows}
    for stage in configured:
        row = by_stage.get(stage.name.value)
        if stage.required:
            check(f"test {stage.name.value}", bool(row) and row["status"] == TestStatus.PASSED.value,
                  row["status"] if row else "not run")

    qa_needed = any(s.name is TestStage.QA_VALIDATION and s.required for s in track.tests.stages)
    if qa_needed:
        qa = store.one(
            "SELECT * FROM test_results WHERE batch_id = ? AND stage = ? ORDER BY attempt DESC LIMIT 1",
            (batch["id"], TestStage.QA_VALIDATION.value))
        check("QA accepted", bool(qa) and qa["status"] == TestStatus.PASSED.value,
              (qa["summary"] or qa["status"]) if qa else "QA has not recorded a result")

    blockers = [f"{c['check']}: {c['detail']}" for c in checks if not c["ok"]]
    return Readiness(ready=not blockers, blockers=blockers, checks=checks)


def _stage(store: StateStore, batch_id: int, stage: Stage):
    return store.one(
        "SELECT * FROM stage_runs WHERE batch_id = ? AND stage = ? ORDER BY attempt DESC LIMIT 1",
        (batch_id, stage.value))
