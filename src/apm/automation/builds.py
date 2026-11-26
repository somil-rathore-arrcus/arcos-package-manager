"""Build orchestration: trigger once, poll by stored id, time out, retry safely.

`step()` is called by the worker each tick and does one small thing: trigger
(if no build is running for this attempt), or poll, or finish. The build row
is written before the trigger is sent and updated with the provider's id right
after, so a restart polls the same build instead of starting another one.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Optional

from .build_results import diagnose
from .enums import BuildStatus, FINISHED_BUILD, NotificationEvent
from .notifications import NotificationService
from .providers import IntegrationDisabled, IntegrationError
from .providers.builders import BuildHandle, BuilderProvider, MockBuilder
from .providers.sit import SitBuilder
from .redact import redact_text
from .store import StateStore, now, parse_time
from .tracks import Track

log = logging.getLogger(__name__)


class BuildService:
    def __init__(self, store: StateStore, builder: BuilderProvider,
                 notifier: NotificationService) -> None:
        self.store = store
        self.builder = builder
        self.notifier = notifier

    def latest(self, batch_id: int) -> Optional[Dict]:
        return self.store.one(
            "SELECT * FROM builds WHERE batch_id = ? ORDER BY attempt DESC LIMIT 1", (batch_id,))

    def handle(self, row: Dict) -> BuildHandle:
        return BuildHandle(job=row["job"], external_id=row["external_id"] or "",
                           build_number=row["build_number"], url=row["url"],
                           metadata=dict(row["metadata"] or {}))

    def step(self, track: Track, batch: Dict) -> Optional[Dict]:
        """Advance the batch's build. Returns the finished build row, else None."""
        row = self.latest(batch["id"])
        if row is None:
            row = self.trigger(track, batch, attempt=1)
        if row["status"] in {s.value for s in FINISHED_BUILD}:
            return row
        return self.poll(track, batch, row)

    def trigger(self, track: Track, batch: Dict, attempt: int, actor: str = "worker") -> Dict:
        context = {
            "track": track.id, "component": batch["component"],
            "working_branch": batch["working_branch"], "batch_number": batch["number"],
            "head_sha": batch["head_sha"] or "", "batch_id": batch["id"],
        }
        job = track.build.job or "unconfigured"
        build_id = self.store.insert(
            "builds", batch_id=batch["id"], track_id=track.id, attempt=attempt,
            provider=self.builder.name, job=job, branch=batch["working_branch"],
            status=BuildStatus.PENDING, queued_at=now(),
        )
        try:
            request = SitBuilder(track.build).request(track, context)
            outcomes = track.build.mock.outcomes or ["SUCCESS"]
            handle = self.builder.trigger(request.job, request.parameters, {
                **context,
                "outcome": outcomes[min(attempt, len(outcomes)) - 1],
                "duration_seconds": track.build.mock.duration_seconds,
                "version": (self._track_state(track, batch).get("target_version") or ""),
                "build_number": self._next_mock_number(request.job)
                if isinstance(self.builder, MockBuilder) else None,
            })
        except (IntegrationDisabled, IntegrationError) as exc:
            category = "CONFIGURATION" if isinstance(exc, IntegrationDisabled) else "PROVIDER_ERROR"
            self.store.update("builds", build_id, status=BuildStatus.ERROR, finished_at=now(),
                              failure_reason=str(exc), failure_category=category)
            self.store.log("ERROR", f"build trigger failed: {exc}", track_id=track.id,
                           batch_id=batch["id"], stage="BUILD", attempt=attempt)
            return self.store.get("builds", build_id)
        self.store.update(
            "builds", build_id, job=request.job, params_json=request.parameters,
            external_id=handle.external_id, build_number=handle.build_number, url=handle.url,
            status=BuildStatus.QUEUED,
            metadata_json={**handle.metadata, "artifact_path": request.artifact_path},
        )
        self.store.log("INFO", f"build triggered: {request.job} for {batch['working_branch']}",
                       track_id=track.id, batch_id=batch["id"], stage="BUILD",
                       attempt=attempt, provider=self.builder.name)
        self.store.audit(actor, "build.triggered", track_id=track.id, batch_id=batch["id"],
                         subject_type="build", subject_id=build_id, job=request.job,
                         attempt=attempt)
        self.notifier.emit(
            NotificationEvent.BUILD_STARTED, track, batch["id"],
            f"[{track.name}] build started: {request.job}",
            f"Building {batch['working_branch']} (attempt {attempt}) with {self.builder.name}.",
            key=f"build-{attempt}",
        )
        return self.store.get("builds", build_id)

    def _next_mock_number(self, job: str) -> int:
        return int(self.store.scalar(
            "SELECT COALESCE(MAX(build_number), 100) FROM builds WHERE job = ?", (job,)) or 100) + 1

    def _track_state(self, track: Track, batch: Dict) -> Dict:
        row = self.store.get("tracks", track.id) or {}
        return ((row.get("state") or {}).get("components") or {}).get(batch["component"], {})

    def poll(self, track: Track, batch: Dict, row: Dict) -> Optional[Dict]:
        handle = self.handle(row)
        started = parse_time(row["queued_at"])
        elapsed = (datetime.now(timezone.utc) - started).total_seconds() if started else 0
        if elapsed > track.build.timeout_minutes * 60:
            if self.builder.supports_cancel:
                try:
                    self.builder.cancel(handle)
                except Exception:  # noqa: BLE001 - the timeout stands either way
                    pass
            return self._finish(track, batch, row, handle, BuildStatus.TIMEOUT,
                                f"no result after {track.build.timeout_minutes} minutes")
        try:
            state = self.builder.status(handle)
        except (IntegrationDisabled, IntegrationError) as exc:
            errors = row["poll_errors"] + 1
            self.store.update("builds", row["id"], poll_errors=errors)
            self.store.log("WARNING", f"build poll failed ({errors}): {exc}", track_id=track.id,
                           batch_id=batch["id"], stage="BUILD")
            if errors >= 10 or isinstance(exc, IntegrationDisabled):
                return self._finish(track, batch, row, handle, BuildStatus.ERROR, str(exc))
            return None
        updates = {"status": state.status, "build_number": state.build_number or row["build_number"],
                   "url": state.url or row["url"], "metadata_json": handle.metadata}
        if state.started_at and not row["started_at"]:
            updates["started_at"] = state.started_at
        self.store.update("builds", row["id"], **updates)
        if state.status in FINISHED_BUILD:
            return self._finish(track, batch, self.store.get("builds", row["id"]), handle,
                                state.status, state.detail, state.duration_seconds)
        return None

    def _finish(self, track: Track, batch: Dict, row: Dict, handle: BuildHandle,
                status: BuildStatus, detail: str = "",
                duration: Optional[float] = None) -> Dict:
        try:
            log_text = self.builder.logs(handle)
        except Exception as exc:  # noqa: BLE001 - logs are evidence, not a gate
            log_text = f"(log unavailable: {exc})"
        # Redacted before it is stored: a console log can echo a credential.
        log_text = redact_text(log_text)
        try:
            artifacts = [a.__dict__ for a in self.builder.artifacts(handle)] \
                if status is BuildStatus.SUCCESS else []
        except Exception:  # noqa: BLE001
            artifacts = []
        diagnosis = diagnose(status, log_text, detail)
        self.store.update(
            "builds", row["id"], status=status, finished_at=now(),
            duration_seconds=duration, log_excerpt=log_text[-20000:], artifacts_json=artifacts,
            failure_reason=None if status is BuildStatus.SUCCESS else diagnosis.reason,
            failure_category=None if status is BuildStatus.SUCCESS else diagnosis.category,
            metadata_json={**handle.metadata, "diagnosis_evidence": diagnosis.evidence},
        )
        level = "INFO" if status is BuildStatus.SUCCESS else "ERROR"
        self.store.log(level, f"build {status.value}: {diagnosis.reason}", track_id=track.id,
                       batch_id=batch["id"], stage="BUILD", build_number=row["build_number"])
        return self.store.get("builds", row["id"])

    def cancel(self, batch_id: int) -> bool:
        row = self.latest(batch_id)
        if not row or row["status"] in {s.value for s in FINISHED_BUILD}:
            return False
        handle = self.handle(row)
        cancelled = False
        if self.builder.supports_cancel:
            try:
                cancelled = self.builder.cancel(handle)
            except Exception:  # noqa: BLE001
                cancelled = False
        self.store.update("builds", row["id"], status=BuildStatus.ABORTED, finished_at=now(),
                          failure_reason="cancelled by a person", failure_category="ABORTED",
                          metadata_json=handle.metadata)
        return cancelled
