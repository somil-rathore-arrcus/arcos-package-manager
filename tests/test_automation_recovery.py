"""The less common paths: empty and failed cherry-picks, crash recovery of a
discovery run, pausing a track, and secrets in build logs never stored."""

from __future__ import annotations

from fastapi.testclient import TestClient

from automation_support import (
    OPERATOR, batch_of, drive, make_service, sandbox_config_path, tick, who,
)
from apm.api.main import create_app
from apm.api.routes import automation as routes
from apm.automation.enums import ApprovalType, PickResult, RunKind, RunStatus
from apm.automation.providers.builders import MockBuilder
from apm.automation.store import now
from apm.automation.worker import Worker

__all__ = ["make_service", "sandbox_config_path"]


def test_a_change_already_in_the_branch_is_empty_and_an_unknown_commit_is_an_error(make_service):
    service = make_service()
    tick(service)
    track = service.config.track("rt3")
    component = track.component("linux")
    update = [u for u in service.updates(track="rt3", component="linux")
              if u["subject"].startswith("netfilter:")][0]
    service.git.create_working_branch("rt3", component, "apm/rt3/linux/test-empty")
    assert service.git.cherry_pick("rt3", component, update["sha"]).result is PickResult.APPLIED
    again = service.git.cherry_pick("rt3", component, update["sha"])
    assert again.result is PickResult.EMPTY
    missing = service.git.cherry_pick("rt3", component, "0" * 40)
    assert missing.result is PickResult.ERROR and missing.message
    # The tree is clean afterwards: the next pick is not polluted by the failures.
    assert service.git.workspace("rt3", component).shell("git status --porcelain").stdout == ""


def test_a_discovery_run_left_running_by_a_dead_worker_is_closed(make_service):
    service = make_service()
    run_id = service.store.insert("runs", track_id="rt3", kind=RunKind.DISCOVERY,
                                  status=RunStatus.RUNNING, trigger="schedule",
                                  created_at=now(), started_at=now())
    Worker(service).tick()
    run = service.store.get("runs", run_id)
    assert run["status"] == RunStatus.FAILED.value
    assert "worker stopped during the run" in run["error"]
    assert any("recovered interrupted discovery run" in r["message"] for r in service.logs("rt3"))


def test_a_paused_track_is_neither_monitored_nor_proposed(make_service):
    service = make_service()
    service.set_paused("rt3", True, who(service, OPERATOR))
    report = Worker(service).tick()
    assert report["rt3"]["discovery_runs"] == 0 and report["rt3"]["proposed"] == 0
    assert report["st7"]["discovery_runs"] == 1, "the other track is unaffected"
    assert service.track_view("rt3")["paused"] is True
    service.set_paused("rt3", False, who(service, OPERATOR))
    assert Worker(service).tick()["rt3"]["discovery_runs"] == 1
    actions = [a["action"] for a in service.audit(track="rt3")]
    assert "track.paused" in actions and "track.resumed" in actions


class LeakyBuilder(MockBuilder):
    """A builder whose console echoes a credential, as real ones sometimes do."""

    def logs(self, handle, max_lines=400):
        return super().logs(handle, max_lines) + "\ncurl -u bot:hunter2 https://ci/?token=abc123def456"


def test_credentials_in_a_build_log_are_redacted_before_storage(make_service):
    service = make_service(builder=LeakyBuilder())
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["current_stage"] in ("TESTING", "QA"),
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK])
    stored = service.store.one("SELECT log_excerpt FROM builds WHERE track_id = 'rt3'")["log_excerpt"]
    assert "abc123def456" not in stored and "[REDACTED]" in stored


def test_pause_resume_and_test_detail_over_http(make_service, monkeypatch):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["current_stage"] in ("TESTING", "QA"),
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK])
    monkeypatch.delenv("APM_API_TOKEN", raising=False)
    app = create_app()
    app.dependency_overrides[routes.automation] = lambda: service
    client = TestClient(app)
    assert client.post("/api/automation/tracks/rt3/pause").status_code == 401
    assert client.post("/api/automation/tracks/rt3/pause",
                       headers={"X-APM-User": "qa@example.invalid"}).status_code == 403
    paused = client.post("/api/automation/tracks/rt3/pause", headers={"X-APM-User": OPERATOR})
    assert paused.status_code == 200 and paused.json()["paused"] is True
    assert client.post("/api/automation/tracks/rt3/resume",
                       headers={"X-APM-User": OPERATOR}).json()["paused"] is False

    test_id = service.tests.rows(batch_of(service, "rt3")["id"])[0]["id"]
    detail = client.get(f"/api/automation/tests/{test_id}")
    assert detail.status_code == 200 and detail.json()["stage"] == "build_validation"
    assert "state" not in detail.json()
    assert client.get("/api/automation/tests/999999").status_code == 404
