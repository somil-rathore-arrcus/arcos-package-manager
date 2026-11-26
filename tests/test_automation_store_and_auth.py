"""State store, locks, idempotency, redaction and the authorization boundary."""

from __future__ import annotations

import pytest
import yaml

from apm.automation.auth import AuthError, AuthService, hash_token
from apm.automation.enums import ApprovalType, Role
from apm.automation.redact import MASK, redact, redact_text
from apm.automation.store import StateStore, StoreError
from apm.automation.tracks import parse_config

CONFIG = parse_config({
    "access": {"users": {"alice@example.invalid": ["approver"], "qa@example.invalid": ["qa"],
                         "op@example.invalid": ["operator"], "root@example.invalid": ["admin"]}},
    "tracks": {"rt3": {"name": "RT3", "components": [{
        "name": "linux", "repository": "/r/l.git", "protected_branch": "RT3",
        "upstream_repository": "/r/s.git", "upstream_branch": "linux-6.1.y"}],
        "owners": {"approvers": ["alice@example.invalid"], "qa": ["qa@example.invalid"]}}},
})


@pytest.fixture
def store(tmp_path):
    return StateStore(tmp_path / "state.db")


def test_json_columns_round_trip_and_unique_keys_stop_duplicates(store):
    values = dict(track_id="rt3", component="linux", sha="a" * 40, short_sha="a" * 12,
                  subject="s", repository="r", source_branch="b", priority="HIGH",
                  relevance="RELEVANT", duplicate_status="UNIQUE", status="CANDIDATE",
                  cves_json=["CVE-2026-1"], discovered_at="t", updated_at="t")
    first = store.insert_ignore("updates", **values)
    again = store.insert_ignore("updates", **values)
    assert first and again is None
    row = store.get("updates", first)
    assert row["cves"] == ["CVE-2026-1"]
    assert store.scalar("SELECT COUNT(*) FROM updates") == 1


def test_a_lock_is_exclusive_until_released_or_expired(store):
    assert store.acquire_lock("track:rt3", "w1", 60)
    assert not store.acquire_lock("track:rt3", "w2", 60)
    assert store.acquire_lock("track:rt3", "w1", 60), "the holder renews its own lease"
    store.release_lock("track:rt3", "w1")
    assert store.acquire_lock("track:rt3", "w2", 60)
    store.execute("UPDATE locks SET expires_at = '2000-01-01T00:00:00+00:00'")
    assert store.acquire_lock("track:rt3", "w3", 60), "an expired lease can be taken over"


def test_idempotency_keys_remember_the_first_result(store):
    store.remember("key-1", "create_batch", {"batch_id": 7})
    store.remember("key-1", "create_batch", {"batch_id": 8})
    assert store.remembered("key-1", "create_batch") == {"batch_id": 7}
    assert store.remembered("key-1", "other") is None


def test_a_newer_schema_is_refused(tmp_path):
    path = tmp_path / "state.db"
    StateStore(path).execute("UPDATE schema_version SET version = 999")
    with pytest.raises(StoreError, match="newer than this code"):
        StateStore(path)


def test_logs_and_audit_are_redacted_before_they_are_stored(store, monkeypatch):
    monkeypatch.setenv("APM_JENKINS_API_TOKEN", "s3cr3t-value-123")
    store.log("ERROR", "trigger failed with token=abc123 and s3cr3t-value-123", password="hunter2")
    store.audit("me", "x", detail="Authorization: Bearer xyz.abc")
    log = store.one("SELECT * FROM logs")
    audit = store.one("SELECT * FROM audit")
    assert "abc123" not in log["message"] and "s3cr3t-value-123" not in log["message"]
    assert log["data"]["password"] == MASK
    assert "xyz.abc" not in audit["details"]["detail"]


@pytest.mark.parametrize("text,secret", [
    ("ghp_" + "A" * 36, "ghp_" + "A" * 36),
    ("https://hooks.slack.com/services/T000/B000/XXXX", "T000/B000/XXXX"),
    ("https://user:pa55word@jenkins.example.invalid/job", "pa55word"),
    ("api_key=0123456789", "0123456789"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----", "abc"),
])
def test_known_secret_shapes_are_masked(text, secret):
    assert secret not in redact_text(text)


def test_redaction_keeps_ordinary_text():
    assert redact_text("build #12 of RT3_ARCOS_BUILDER failed") == \
        "build #12 of RT3_ARCOS_BUILDER failed"
    assert redact({"job": "RT3", "count": 3}) == {"job": "RT3", "count": 3}


# -- authorization --------------------------------------------------------------

def test_tokens_mode_maps_a_hashed_token_to_a_user(tmp_path):
    tokens = tmp_path / "tokens.yaml"
    tokens.write_text(yaml.safe_dump([{"user": "alice@example.invalid",
                                       "token_sha256": hash_token("t-alice")}]))
    auth = AuthService(CONFIG, mode="tokens", tokens_file=str(tokens))
    who = auth.identify({"x-apm-token": "t-alice"})
    assert who.user == "alice@example.invalid" and who.authenticated
    assert who.roles == [Role.APPROVER]
    with pytest.raises(AuthError):
        auth.identify({"x-apm-token": "wrong"})
    assert not auth.identify({}).authenticated
    assert "t-alice" not in tokens.read_text()


def test_tokens_mode_ignores_the_dev_header(tmp_path):
    auth = AuthService(CONFIG, mode="tokens", tokens_file="")
    assert not auth.identify({"x-apm-user": "alice@example.invalid"}).authenticated


def test_dev_mode_accepts_only_configured_identities():
    auth = AuthService(CONFIG, mode="dev")
    assert auth.identify({"x-apm-user": "alice@example.invalid"}).authenticated
    with pytest.raises(AuthError, match="unknown identity"):
        auth.identify({"x-apm-user": "mallory@example.invalid"})
    assert auth.describe()["production_ready"] is False


def test_roles_are_enforced():
    auth = AuthService(CONFIG, mode="dev")
    operator = auth.identify({"x-apm-user": "op@example.invalid"})
    auth.require(operator, Role.OPERATOR)
    with pytest.raises(AuthError) as denied:
        auth.require(operator, Role.APPROVER)
    assert denied.value.status == 403
    with pytest.raises(AuthError) as anonymous:
        auth.require(auth.identify({}), Role.VIEWER)
    assert anonymous.value.status == 401


def test_approval_rights_come_from_role_and_track_ownership():
    auth = AuthService(CONFIG, mode="dev")
    track = CONFIG.track("rt3")
    alice = auth.identify({"x-apm-user": "alice@example.invalid"})
    qa = auth.identify({"x-apm-user": "qa@example.invalid"})
    root = auth.identify({"x-apm-user": "root@example.invalid"})
    assert auth.may_approve(alice, track, ApprovalType.MERGE) is None
    assert "qa role" in auth.may_approve(alice, track, ApprovalType.QA_ACCEPTANCE)
    assert auth.may_approve(qa, track, ApprovalType.QA_ACCEPTANCE) is None
    assert "approver role" in auth.may_approve(qa, track, ApprovalType.MERGE)
    # admin has every role but is not an owner of the track: still refused
    assert "not an approver for RT3" in auth.may_approve(root, track, ApprovalType.MERGE)
