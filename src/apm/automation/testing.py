"""Test orchestration: run the track's stages in order, block on a failure.

Each configured stage gets one test_results row per attempt with status,
timestamps, logs, summary, failure reason, owner and counts. A required stage
that fails marks every later stage BLOCKED; an optional one is recorded and the
run continues. QA is not run here: it is the separate QA stage, decided by a
person (see orchestrator).
"""

from __future__ import annotations

from typing import Dict, List, Optional

from .enums import TestStage, TestStatus
from .providers.test_runners import (
    BuiltinRunner, JenkinsJobRunner, MockRunner, TestOutcome, TestRunner,
)
from .redact import redact_text
from .store import StateStore, now
from .tracks import TestStagePolicy, Track


class TestOrchestrator:
    __test__ = False

    def __init__(self, store: StateStore, runners: Dict[str, TestRunner]) -> None:
        self.store = store
        self.runners = runners

    @classmethod
    def default(cls, store: StateStore, builder, provider: str) -> "TestOrchestrator":
        runners: Dict[str, TestRunner] = {"builtin": BuiltinRunner(), "mock": MockRunner()}
        # A stage configured as jenkins falls back to the mock while the test
        # integration is not enabled; the result says it was simulated.
        runners["jenkins"] = JenkinsJobRunner(builder) if provider == "jenkins" else MockRunner()
        return cls(store, runners)

    @staticmethod
    def automated(track: Track) -> List[TestStagePolicy]:
        return [s for s in track.tests.stages if s.name is not TestStage.QA_VALIDATION]

    @staticmethod
    def qa_policy(track: Track) -> Optional[TestStagePolicy]:
        for stage in track.tests.stages:
            if stage.name is TestStage.QA_VALIDATION:
                return stage
        return None

    def rows(self, batch_id: int, attempt: Optional[int] = None) -> List[Dict]:
        if attempt is None:
            attempt = self.current_attempt(batch_id)
        return self.store.all(
            "SELECT * FROM test_results WHERE batch_id = ? AND attempt = ? ORDER BY id",
            (batch_id, attempt))

    def current_attempt(self, batch_id: int) -> int:
        return int(self.store.scalar(
            "SELECT COALESCE(MAX(attempt), 1) FROM test_results WHERE batch_id = ? "
            "AND stage != ?", (batch_id, TestStage.QA_VALIDATION.value)) or 1)

    def prepare(self, track: Track, batch: Dict, build: Dict, attempt: int) -> None:
        """Create PENDING rows for every automated stage of this attempt."""
        for stage in self.automated(track):
            self.store.insert_ignore(
                "test_results", batch_id=batch["id"], track_id=track.id, build_id=build["id"],
                stage=stage.name, attempt=attempt, required=stage.required, runner=stage.runner,
                status=TestStatus.PENDING, owner=stage.owner or None,
            )

    def step(self, track: Track, batch: Dict, build: Dict, context: Dict) -> Optional[str]:
        """Run what can run now. Returns None while running, else PASSED,
        PASSED_WITH_WARNINGS or FAILED for the whole attempt."""
        attempt = self.current_attempt(batch["id"])
        if not self.rows(batch["id"], attempt):
            self.prepare(track, batch, build, attempt)
        policies = {s.name.value: s for s in self.automated(track)}
        rows = self.rows(batch["id"], attempt)
        blocked_by = None
        for row in rows:
            policy = policies.get(row["stage"])
            if policy is None:
                continue
            if row["status"] in (TestStatus.PASSED.value, TestStatus.SKIPPED.value):
                continue
            if row["status"] == TestStatus.FAILED.value:
                if row["required"]:
                    blocked_by = blocked_by or row["stage"]
                continue
            if row["status"] == TestStatus.BLOCKED.value:
                continue
            if blocked_by:
                self.store.update("test_results", row["id"], status=TestStatus.BLOCKED,
                                  finished_at=now(),
                                  failure_reason=f"blocked: required stage {blocked_by} failed")
                continue
            outcome = self._run(policy, row, context, build)
            if outcome is None:
                return None
            if outcome.status is TestStatus.FAILED and row["required"]:
                blocked_by = row["stage"]
        rows = self.rows(batch["id"], attempt)
        if any(r["status"] == TestStatus.FAILED.value and r["required"] for r in rows):
            return "FAILED"
        if any(r["status"] == TestStatus.FAILED.value for r in rows):
            return "PASSED_WITH_WARNINGS"
        return "PASSED"

    def _run(self, policy: TestStagePolicy, row: Dict, context: Dict,
             build: Dict) -> Optional[TestOutcome]:
        runner = self.runners.get(policy.runner)
        # What a runner must remember between ticks (a Jenkins queue id) is
        # stored, so a restarted worker polls the same job.
        state = dict(row.get("state") or {})
        if row["status"] == TestStatus.PENDING.value:
            self.store.update("test_results", row["id"], status=TestStatus.RUNNING,
                              started_at=now())
        if runner is None:
            outcome = TestOutcome(TestStatus.FAILED, f"no runner {policy.runner!r}",
                                  f"runner {policy.runner} is not available")
        else:
            outcome = runner.run(policy, {**context, "build": build}, state)
        self.store.update("test_results", row["id"], state_json=state)
        if outcome is None:
            return None
        self.store.update(
            "test_results", row["id"], status=outcome.status, finished_at=now(),
            summary=outcome.summary, failure_reason=redact_text(outcome.failure_reason or "") or None,
            logs=redact_text(outcome.logs[-20000:]), passed=outcome.passed, failed=outcome.failed,
            skipped=outcome.skipped, external_url=outcome.external_url,
        )
        return outcome

    def start_new_attempt(self, track: Track, batch: Dict, build: Dict) -> int:
        attempt = self.current_attempt(batch["id"])
        if self.rows(batch["id"], attempt):
            attempt += 1
        self.prepare(track, batch, build, attempt)
        return attempt

    # -- QA ----------------------------------------------------------------

    def qa_row(self, batch_id: int) -> Optional[Dict]:
        return self.store.one(
            "SELECT * FROM test_results WHERE batch_id = ? AND stage = ? ORDER BY attempt DESC "
            "LIMIT 1", (batch_id, TestStage.QA_VALIDATION.value))

    def open_qa(self, track: Track, batch: Dict, build: Optional[Dict]) -> Dict:
        row = self.qa_row(batch["id"])
        if row and row["status"] in (TestStatus.PENDING.value, TestStatus.RUNNING.value):
            return row
        attempt = (row["attempt"] + 1) if row else 1
        policy = self.qa_policy(track)
        row_id = self.store.insert(
            "test_results", batch_id=batch["id"], track_id=track.id,
            build_id=build["id"] if build else None, stage=TestStage.QA_VALIDATION,
            attempt=attempt, required=True if policy is None else policy.required,
            runner=policy.runner if policy else "manual", status=TestStatus.RUNNING,
            started_at=now(), owner=(policy.owner if policy else "") or None,
            summary="waiting for a QA decision",
        )
        return self.store.get("test_results", row_id)

    def record_qa(self, batch_id: int, passed: bool, actor: str, comment: str) -> Dict:
        row = self.qa_row(batch_id)
        status = TestStatus.PASSED if passed else TestStatus.FAILED
        self.store.update(
            "test_results", row["id"], status=status, finished_at=now(), recorded_by=actor,
            summary=f"QA {'accepted' if passed else 'rejected'} by {actor}",
            failure_reason=None if passed else redact_text(comment or "rejected by QA"),
            logs=redact_text(comment) or None,
        )
        return self.store.get("test_results", row["id"])
