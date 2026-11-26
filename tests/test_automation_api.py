"""/api/automation: routing, validation, identities, roles and error mapping.

The service behind the routes is a real one on the sandbox (mock integrations),
so these also check that what the dashboard reads is what the pipeline wrote.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from automation_support import (
    OPERATOR, QA, approver, make_service, pending, sandbox_config_path, tick,
)
from apm.api.main import create_app
from apm.api.routes import automation as routes
from apm.automation.enums import ApprovalType
from apm.automation.tracks import ConfigError

__all__ = ["make_service", "sandbox_config_path"]


@pytest.fixture
def service(make_service):
    def manual(config):
        for track in config.tracks:
            track.update_policy.auto_propose = False

    built = make_service(manual)
    tick(built)
    return built


@pytest.fixture
def client(service, monkeypatch):
    monkeypatch.delenv("APM_API_TOKEN", raising=False)
    app = create_app()
    app.dependency_overrides[routes.automation] = lambda: service
    return TestClient(app)


def as_user(user):
    return {"X-APM-User": user}


def candidate_ids(service, track="rt3", component="linux"):
    return [u["id"] for u in service.updates(track=track, status="CANDIDATE", component=component)]


def test_overview_tracks_and_stages_are_readable_without_an_identity(client):
    overview = client.get("/api/automation/overview").json()
    assert overview["updates_discovered"] == 20
    assert {t["id"] for t in overview["tracks"]} == {"rt3", "st7"}
    assert overview["auth"]["mode"] == "dev" and overview["auth"]["production_ready"] is False
    tracks = client.get("/api/automation/tracks").json()
    assert tracks[0]["components"][0]["protected_branch"] == "RT3"
    assert client.get("/api/automation/stages").json()[0] == "MONITORING"
    assert client.get("/api/automation/tracks/nope").status_code == 404


def test_update_filters(client):
    critical = client.get("/api/automation/updates",
                          params={"track": "rt3", "priority": "CRITICAL"}).json()
    assert {u["subject"] for u in critical} >= {
        "netfilter: nf_tables: fix use-after-free in set element removal",
        "tcp: fix race in tcp_close() leading to use-after-free"}
    by_cve = client.get("/api/automation/updates", params={"cve": "cve-2026-31002"}).json()
    assert {u["track_id"] for u in by_cve} == {"rt3", "st7"}
    by_repo = client.get("/api/automation/updates", params={"repository": "iproute2"}).json()
    assert by_repo and all(u["component"] == "iproute2" for u in by_repo)
    dupes = client.get("/api/automation/updates", params={"status": "DUPLICATE"}).json()
    assert {u["duplicate_status"] for u in dupes} == {"ALREADY_PRESENT", "REFERENCED"}


def test_writes_need_an_identity_with_the_right_role(client, service):
    body = {"track": "rt3", "component": "linux", "update_ids": candidate_ids(service)[:2]}
    assert client.post("/api/automation/batches", json=body).status_code == 401
    assert client.post("/api/automation/batches", json=body,
                       headers=as_user("viewer@example.invalid")).status_code == 403
    unknown = client.post("/api/automation/batches", json=body,
                          headers=as_user("mallory@example.invalid"))
    assert unknown.status_code == 401 and unknown.json()["code"] == "IDENTITY_REQUIRED"
    created = client.post("/api/automation/batches", json=body, headers=as_user(OPERATOR))
    assert created.status_code == 201
    assert created.json()["working_branch"] == "apm/rt3/linux/batch-0001"


def test_creating_a_batch_is_idempotent_with_a_key(client, service):
    body = {"track": "rt3", "component": "linux", "update_ids": candidate_ids(service)[:1]}
    headers = {**as_user(OPERATOR), "Idempotency-Key": "abc-1"}
    first = client.post("/api/automation/batches", json=body, headers=headers).json()
    second = client.post("/api/automation/batches", json=body, headers=headers).json()
    assert first["id"] == second["id"]
    assert len(service.batches(track="rt3")) == 1


def test_requests_are_validated(client, service):
    headers = as_user(OPERATOR)
    assert client.post("/api/automation/batches", headers=headers,
                       json={"track": "rt3", "component": "linux", "update_ids": []}).status_code == 422
    assert client.post("/api/automation/batches", headers=headers, json={
        "track": "rt3", "component": "linux", "update_ids": [1], "push": True}).status_code == 422
    st7 = candidate_ids(service, "st7")
    crossed = client.post("/api/automation/batches", headers=headers,
                          json={"track": "rt3", "component": "linux", "update_ids": st7[:1]})
    assert crossed.status_code == 400 and "never share" in crossed.json()["message"]


def test_the_approval_flow_over_http(client, service):
    ids = candidate_ids(service)[:2]
    batch = client.post("/api/automation/batches", headers=as_user(OPERATOR),
                        json={"track": "rt3", "component": "linux", "update_ids": ids}).json()
    tick(service)
    listed = client.get("/api/automation/approvals", params={"state": "PENDING"}).json()
    request = [a for a in listed if a["batch_id"] == batch["id"]][0]
    assert request["type"] == "UPDATE_SELECTION" and request["batch"]["number"] == 1

    url = f"/api/automation/approvals/{request['id']}"
    wrong = client.post(f"{url}/approve", json={"comment": ""}, headers=as_user(approver("st7")))
    assert wrong.status_code == 403 and wrong.json()["code"] == "FORBIDDEN"
    no_reason = client.post(f"{url}/reject", json={"comment": " "}, headers=as_user(approver("rt3")))
    assert no_reason.status_code == 400
    approved = client.post(f"{url}/approve", json={"comment": "go"}, headers=as_user(approver("rt3")))
    assert approved.status_code == 200 and approved.json()["state"] == "APPROVED"
    again = client.post(f"{url}/approve", json={"comment": "go"}, headers=as_user(approver("rt3")))
    assert again.status_code == 409

    audit = client.get("/api/automation/audit", params={"track": "rt3"}).json()
    assert {"batch.created", "approval.requested", "approval.approved"} <= {a["action"] for a in audit}


def test_batch_detail_pipeline_and_qa_endpoint(client, service):
    batch = client.post("/api/automation/batches", headers=as_user(OPERATOR), json={
        "track": "rt3", "component": "linux", "update_ids": candidate_ids(service)[:2]}).json()
    for _ in range(8):
        tick(service)
        for row in pending(service, track="rt3"):
            if row["type"] in ("UPDATE_SELECTION", "CHERRY_PICK"):
                client.post(f"/api/automation/approvals/{row['id']}/approve",
                            json={"comment": "ok"}, headers=as_user(approver("rt3")))
    detail = client.get(f"/api/automation/batches/{batch['id']}").json()
    assert detail["batch"]["status"] == "WAITING_QA"
    assert [s["stage"] for s in detail["stages"]][:3] == ["SELECTION_APPROVAL", "BRANCH_PREP",
                                                         "CHERRY_PICK"]
    pipeline = client.get(f"/api/automation/batches/{batch['id']}/pipeline").json()
    assert pipeline["stages"][0]["stage"] == "MONITORING"
    assert not pipeline["readiness"]["ready"]
    builds = client.get("/api/automation/builds", params={"track": "rt3"}).json()
    log = client.get(f"/api/automation/builds/{builds[0]['id']}/log").json()
    assert "mock builder" in log["log"]

    bad = client.post(f"/api/automation/batches/{batch['id']}/qa", json={"result": "MAYBE"},
                      headers=as_user(QA))
    assert bad.status_code == 400
    qa = client.post(f"/api/automation/batches/{batch['id']}/qa",
                     json={"result": "PASSED", "comment": "smoke ok"}, headers=as_user(QA))
    assert qa.status_code == 200 and qa.json()["type"] == ApprovalType.QA_ACCEPTANCE.value


def test_discovery_is_queued_not_run_in_the_request(client, service):
    response = client.post("/api/automation/tracks/rt3/discover", headers=as_user(OPERATOR))
    assert response.status_code == 202 and response.json()["status"] == "QUEUED"
    assert service.store.get("runs", response.json()["id"])["status"] == "QUEUED"


def test_the_config_view_shows_names_of_secrets_never_values(client, monkeypatch):
    monkeypatch.setenv("APM_JENKINS_API_TOKEN", "jenkins-secret-value-9")
    monkeypatch.setenv("APM_SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/zzz")
    text = client.get("/api/automation/config").text
    assert "APM_JENKINS_API_TOKEN" in text and "APM_SLACK_WEBHOOK_URL" in text
    assert "jenkins-secret-value-9" not in text and "hooks.slack.com" not in text


def test_dev_identities_and_me(client):
    identities = client.get("/api/automation/identities").json()
    assert identities["mode"] == "dev"
    assert QA in [i["user"] for i in identities["identities"]]
    assert client.get("/api/automation/me", headers=as_user(QA)).json()["roles"] == ["qa"]
    assert client.get("/api/automation/me").json()["authenticated"] is False


def test_dev_mode_still_honours_the_deployment_api_token(client, service, monkeypatch):
    service.environment.api_token = "deploy-token"
    response = client.post("/api/automation/tracks/rt3/discover", headers=as_user(OPERATOR))
    assert response.status_code == 401 and response.json()["code"] == "API_TOKEN_REQUIRED"
    ok = client.post("/api/automation/tracks/rt3/discover",
                     headers={**as_user(OPERATOR), "Authorization": "Bearer deploy-token"})
    assert ok.status_code == 202


def test_a_broken_config_disables_automation_but_not_the_rest_of_the_api(monkeypatch):
    def broken():
        raise ConfigError("invalid automation config: example")

    monkeypatch.setattr(routes, "get_automation", broken)
    client = TestClient(create_app())
    response = client.get("/api/automation/overview")
    assert response.status_code == 503 and response.json()["code"] == "AUTOMATION_UNAVAILABLE"
    assert client.get("/health").status_code == 200


def test_the_existing_pull_request_endpoint_still_refuses(client):
    assert client.post("/api/pull-requests").status_code == 403


def test_openapi_documents_the_automation_endpoints(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/api/automation/overview", "/api/automation/batches",
                 "/api/automation/approvals/{approval_id}/approve",
                 "/api/automation/batches/{batch_id}/merged"):
        assert path in paths
