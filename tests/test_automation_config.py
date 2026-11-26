"""Track configuration: safe defaults, validation, TODO tracking, isolation."""

from __future__ import annotations

import copy

import pytest

from apm.automation.enums import ApprovalType
from apm.automation.tracks import ConfigError, DEFAULT_CONFIG, load_config, parse_config

MINIMAL = {
    "tracks": {
        "rt3": {"name": "RT3", "components": [{
            "name": "linux", "repository": "/r/linux.git", "protected_branch": "RT3",
            "upstream_repository": "/r/stable.git", "upstream_branch": "linux-6.1.y"}]},
        "st7": {"name": "ST7", "components": [{
            "name": "linux", "repository": "/r/linux.git", "protected_branch": "ST7",
            "upstream_repository": "/r/stable.git", "upstream_branch": "linux-6.1.y"}]},
    }
}


def cfg(**changes):
    raw = copy.deepcopy(MINIMAL)
    for path, value in changes.items():
        node = raw
        keys = path.split("__")
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = value
    return raw


def test_the_shipped_config_is_valid_and_reaches_nothing_real():
    config = load_config(DEFAULT_CONFIG)
    assert {t.id for t in config.tracks} == {"rt3", "st7"}
    integrations = config.integrations
    assert integrations.git.mode == "disabled" and integrations.git.push is False
    assert integrations.builder.provider == "mock"
    assert integrations.pull_requests.enabled is False
    assert not integrations.notifications.slack.enabled
    assert not integrations.notifications.email.enabled


def test_the_shipped_config_marks_unconfirmed_values():
    config = load_config(DEFAULT_CONFIG)
    st7 = config.track("st7")
    assert "st7.components[0].protected_branch" in st7.unconfirmed()
    assert "rt3.build.parameters.BRANCH" in config.track("rt3").unconfirmed()
    assert config.track("rt3").build.job == "RT3_ARCOS_BUILDER"


def test_the_shipped_config_holds_no_secret_values():
    text = DEFAULT_CONFIG.read_text()
    for needle in ("ghp_", "xoxb-", "hooks.slack.com", "password:", "BEGIN"):
        assert needle not in text


def test_working_branches_must_live_under_apm():
    with pytest.raises(ConfigError, match="must start with 'apm/'"):
        parse_config(cfg(tracks__rt3__working_branch_template="rt3-batch-{batch_number}"))


def test_a_protected_branch_inside_apm_is_refused():
    raw = cfg()
    raw["tracks"]["rt3"]["components"][0]["protected_branch"] = "apm/rt3"
    with pytest.raises(ConfigError, match="inside the apm/ namespace"):
        parse_config(raw)


def test_merge_approval_cannot_be_turned_off():
    with pytest.raises(ConfigError, match="MERGE approval cannot be turned off"):
        parse_config(cfg(tracks__rt3__approvals={"required": {"MERGE": False}}))


def test_tracks_may_not_share_a_protected_branch():
    raw = cfg()
    raw["tracks"]["st7"]["components"][0]["protected_branch"] = "RT3"
    with pytest.raises(ConfigError, match="must stay independent"):
        parse_config(raw)


def test_defaults_apply_to_every_track_and_a_track_overrides_them():
    raw = cfg(tracks__st7__update_policy={"mode": "catch-up"})
    raw["defaults"] = {"update_policy": {"max_commits_per_batch": 10, "mode": "security"}}
    config = parse_config(raw)
    assert config.track("rt3").update_policy.mode == "security"
    assert config.track("st7").update_policy.mode == "catch-up"
    assert config.track("st7").update_policy.max_commits_per_batch == 10


def test_unknown_keys_and_bad_values_are_refused():
    with pytest.raises(ConfigError):
        parse_config(cfg(tracks__rt3__colour="blue"))
    with pytest.raises(ConfigError):
        parse_config(cfg(tracks__rt3__update_policy={"mode": "yolo"}))
    with pytest.raises(ConfigError):
        parse_config(cfg(integrations={"git": {"mode": "remote"}}))


def test_default_approval_policy_requires_a_human_for_sensitive_steps():
    track = parse_config(cfg()).track("rt3")
    for kind in (ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK,
                 ApprovalType.QA_ACCEPTANCE, ApprovalType.PR_READINESS, ApprovalType.MERGE):
        assert track.approvals.needs(kind)
    assert track.approvals.allow_self_approval is False


def test_working_branch_names_are_per_track_and_component():
    track = parse_config(cfg()).track("rt3")
    assert track.working_branch("linux", 7) == "apm/rt3/linux/batch-0007"
