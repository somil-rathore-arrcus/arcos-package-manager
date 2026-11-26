"""Adapters: Jenkins REST, SIT parameter mapping, build diagnosis, GitHub PRs,
Slack and email - all against in-process fakes, never a real server."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from apm.automation.build_results import diagnose
from apm.automation.builds import BuildService
from apm.automation.enums import BuildStatus, NotificationEvent, NotificationStatus
from apm.automation.notifications import NotificationService
from apm.automation.providers import IntegrationDisabled, IntegrationError
from apm.automation.providers.builders import BuildHandle, JenkinsBuilder, MockBuilder
from apm.automation.providers.notify import EmailChannel, MockChannel, SlackChannel
from apm.automation.providers.pr import (
    ALLOW_ENV, DisabledPullRequestProvider, GitHubPullRequestProvider, build_provider,
)
from apm.automation.providers.sit import SitBuilder
from apm.automation.store import StateStore
from apm.automation.tracks import (
    BuildPolicy, EmailSettings, Integrations, JenkinsSettings, PullRequestIntegration,
    SlackSettings, parse_config,
)

ENV = {"APM_JENKINS_USER": "apm-bot", "APM_JENKINS_API_TOKEN": "jenkins-token-value"}
SETTINGS = JenkinsSettings(url="https://jenkins.example.invalid", retries=2,
                           retry_backoff_seconds=0)


class FakeJenkins:
    """Answers like Jenkins: crumb, queue item, build JSON, console text."""

    def __init__(self, fail_first: int = 0, result: str = "SUCCESS") -> None:
        self.requests = []
        self.fail_first = fail_first
        self.result = result
        self.polls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/crumbIssuer/api/json":
            return httpx.Response(200, json={"crumbRequestField": "Jenkins-Crumb", "crumb": "c1"})
        if path.endswith("/buildWithParameters"):
            if self.fail_first:
                self.fail_first -= 1
                return httpx.Response(503)
            return httpx.Response(201, headers={
                "Location": "https://jenkins.example.invalid/queue/item/42/"})
        if path == "/queue/item/42/api/json":
            self.polls += 1
            if self.polls == 1:
                return httpx.Response(200, json={"why": "Waiting for next available executor"})
            return httpx.Response(200, json={"executable": {
                "number": 143, "url": "https://jenkins.example.invalid/job/RT3_ARCOS_BUILDER/143/"}})
        if path == "/job/RT3_ARCOS_BUILDER/143/api/json":
            return httpx.Response(200, json={
                "building": False, "result": self.result, "duration": 9000000,
                "timestamp": 1763700000000,
                "url": "https://jenkins.example.invalid/job/RT3_ARCOS_BUILDER/143/",
                "artifacts": [{"fileName": "linux-image.deb", "relativePath": "out/linux-image.deb"}]})
        if path == "/job/RT3_ARCOS_BUILDER/143/consoleText":
            return httpx.Response(200, text="line 1\nnet/x.c:1: error: boom\nFinished: FAILURE\n")
        if path == "/job/RT3_ARCOS_BUILDER/143/stop":
            return httpx.Response(200)
        return httpx.Response(404)


def jenkins(fake, settings=SETTINGS, env=ENV):
    return JenkinsBuilder(settings, client=httpx.Client(transport=httpx.MockTransport(fake)),
                          environ=env, sleep=lambda s: None)


def test_jenkins_trigger_sends_auth_crumb_and_only_the_given_parameters():
    fake = FakeJenkins()
    handle = jenkins(fake).trigger("RT3_ARCOS_BUILDER",
                                   {"BRANCH": "apm/rt3/linux/batch-0001", "TARGETS": "sa"}, {})
    assert handle.external_id == "42"
    post = [r for r in fake.requests if r.method == "POST"][0]
    assert post.headers["Jenkins-Crumb"] == "c1"
    assert post.headers["authorization"].startswith("Basic ")
    assert dict(httpx.QueryParams(post.content.decode())) == {
        "BRANCH": "apm/rt3/linux/batch-0001", "TARGETS": "sa"}


def test_jenkins_status_follows_queue_then_build_and_reads_logs_and_artifacts():
    fake = FakeJenkins(result="FAILURE")
    client = jenkins(fake)
    handle = BuildHandle(job="RT3_ARCOS_BUILDER", external_id="42")
    assert client.status(handle).status is BuildStatus.QUEUED
    state = client.status(handle)
    assert state.status is BuildStatus.FAILURE and state.build_number == 143
    assert state.duration_seconds == 9000
    assert "error: boom" in client.logs(handle)
    assert client.artifacts(handle)[0].url.endswith("/143/artifact/out/linux-image.deb")
    assert client.cancel(handle)


def test_jenkins_retries_a_5xx_and_gives_up_on_401():
    assert jenkins(FakeJenkins(fail_first=2)).trigger("RT3_ARCOS_BUILDER", {}, {}).external_id == "42"
    with pytest.raises(IntegrationError) as exc:
        jenkins(FakeJenkins(fail_first=5)).trigger("RT3_ARCOS_BUILDER", {}, {})
    assert exc.value.retryable

    calls = []

    def unauthorized(request):
        calls.append(request)
        return httpx.Response(401)

    with pytest.raises(IntegrationError, match="refused the credentials"):
        jenkins(unauthorized).trigger("RT3_ARCOS_BUILDER", {}, {})
    assert len([c for c in calls if c.method == "POST"]) == 1


def test_jenkins_is_disabled_without_url_or_credentials():
    with pytest.raises(IntegrationDisabled, match="credentials missing"):
        JenkinsBuilder(SETTINGS, environ={})
    with pytest.raises(IntegrationDisabled, match="URL is not configured"):
        JenkinsBuilder(JenkinsSettings(url="TODO: later"), environ=ENV)


def test_folder_jobs_map_to_nested_paths():
    assert JenkinsBuilder.job_path("kernel/RT3 builder") == "/job/kernel/job/RT3%20builder"


def test_sit_mapping_renders_templates_and_refuses_todo_values():
    track = parse_config({"tracks": {"rt3": {"name": "RT3", "components": [{
        "name": "linux", "repository": "r", "protected_branch": "RT3",
        "upstream_repository": "u", "upstream_branch": "b"}]}}}).track("rt3")
    policy = BuildPolicy(job="RT3_ARCOS_BUILDER", parameters={
        "BRANCH": "{working_branch}", "TAG": "b{batch_number:04d}"},
        artifact_path_template="/nfs1/newdaily/{working_branch}/")
    request = SitBuilder(policy).request(track, {"working_branch": "apm/rt3/x", "batch_number": 3})
    assert request.parameters == {"BRANCH": "apm/rt3/x", "TAG": "b0003"}
    assert request.artifact_path == "/nfs1/newdaily/apm/rt3/x/"
    with pytest.raises(IntegrationDisabled, match="still a TODO"):
        SitBuilder(BuildPolicy(job="J", parameters={"BRANCH": "TODO: confirm"})).request(track, {})
    with pytest.raises(IntegrationDisabled, match="no confirmed build job"):
        SitBuilder(BuildPolicy(job="")).request(track, {})


@pytest.mark.parametrize("status,log,category", [
    (BuildStatus.FAILURE, "a.c:1:2: error: x", "COMPILE_ERROR"),
    (BuildStatus.FAILURE, "java.io.IOException: No space left on device", "INFRASTRUCTURE"),
    (BuildStatus.TIMEOUT, "", "TIMEOUT"),
    (BuildStatus.FAILURE, "something odd", "UNKNOWN"),
])
def test_build_failures_are_classified_from_the_log(status, log, category):
    diagnosis = diagnose(status, log)
    assert diagnosis.category == category
    assert diagnosis.retryable == (category in ("INFRASTRUCTURE", "TIMEOUT"))


def test_the_mock_builder_moves_through_queue_running_and_result():
    clock = {"now": datetime(2026, 11, 23, tzinfo=timezone.utc)}
    builder = MockBuilder(clock=lambda: clock["now"])
    handle = builder.trigger("J", {"BRANCH": "apm/x"}, {"outcome": "FAILURE", "duration_seconds": 10})
    assert builder.status(handle).status is BuildStatus.QUEUED
    clock["now"] += timedelta(seconds=5)
    assert builder.status(handle).status is BuildStatus.RUNNING
    clock["now"] += timedelta(seconds=10)
    assert builder.status(handle).status is BuildStatus.FAILURE
    assert "error:" in builder.logs(handle) and builder.artifacts(handle) == []
    assert "no real Jenkins was contacted" in builder.logs(handle)


def test_a_build_past_its_timeout_is_cancelled_and_recorded(tmp_path):
    store = StateStore(tmp_path / "s.db")
    config = parse_config({"tracks": {"rt3": {"name": "RT3", "components": [{
        "name": "linux", "repository": "r", "protected_branch": "RT3",
        "upstream_repository": "u", "upstream_branch": "b"}],
        "build": {"job": "J", "timeout_minutes": 1, "mock": {"duration_seconds": 9999}}}}})
    track = config.track("rt3")
    store.insert("tracks", id="rt3", name="RT3")
    builder = MockBuilder()
    service = BuildService(store, builder, NotificationService(store, Integrations()))
    batch = {"id": 1, "number": 1, "component": "linux", "working_branch": "apm/rt3/linux/b1",
             "head_sha": "a" * 40}
    row = service.trigger(track, batch, attempt=1)
    store.update("builds", row["id"], queued_at="2000-01-01T00:00:00+00:00")
    done = service.poll(track, batch, store.get("builds", row["id"]))
    assert done["status"] == "TIMEOUT" and done["failure_category"] == "TIMEOUT"
    assert store.get("builds", row["id"])["metadata"]["cancelled"] is True


# -- pull requests -----------------------------------------------------------------

def test_github_pull_requests_are_off_unless_every_switch_is_on(monkeypatch):
    monkeypatch.delenv(ALLOW_ENV, raising=False)
    settings = PullRequestIntegration(provider="github", enabled=False)
    assert isinstance(build_provider(settings), DisabledPullRequestProvider)
    with pytest.raises(IntegrationDisabled, match="ALLOW_PR_CREATE"):
        GitHubPullRequestProvider(PullRequestIntegration(provider="github", enabled=True), environ={})
    with pytest.raises(IntegrationDisabled, match="TOKEN"):
        GitHubPullRequestProvider(PullRequestIntegration(provider="github", enabled=True),
                                  environ={ALLOW_ENV: "1"})


def test_github_creates_a_draft_and_has_no_merge_operation():
    sent = []

    def github(request):
        sent.append(json.loads(request.content))
        assert request.url.path == "/repos/Arrcus/linux/pulls"
        return httpx.Response(201, json={"number": 77, "html_url": "https://github.com/x/77"})

    provider = GitHubPullRequestProvider(
        PullRequestIntegration(provider="github", enabled=True),
        client=httpx.Client(transport=httpx.MockTransport(github)),
        environ={ALLOW_ENV: "1", "APM_AUTOMATION_GITHUB_TOKEN": "t"})
    created = provider.create("Arrcus/linux", {"title": "T", "body": "B", "base": "RT3",
                                               "head": "apm/rt3/linux/batch-0001"})
    assert created.number == "77"
    assert sent[0]["draft"] is True and sent[0]["base"] == "RT3"
    assert not any("merge" in name for name in dir(provider))


# -- notifications -------------------------------------------------------------------

def test_slack_posts_json_and_a_failure_is_recorded_not_raised(tmp_path):
    store = StateStore(tmp_path / "s.db")
    posted = []

    def slack(request):
        posted.append(json.loads(request.content))
        return httpx.Response(500)

    channel = SlackChannel(SlackSettings(enabled=True), environ={
        "APM_SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/T/B/SECRET"},
        client=httpx.Client(transport=httpx.MockTransport(slack)))
    service = NotificationService(store, Integrations(), channels={"slack": channel})
    rows = service.emit(NotificationEvent.BUILD_FAILED, None, 1, "build failed",
                        "see https://hooks.slack.com/services/T/B/SECRET", key="a")
    assert rows[0]["status"] == NotificationStatus.FAILED.value
    assert "SECRET" not in rows[0]["message"]
    assert posted and "build failed" in posted[0]["text"]


def test_email_uses_starttls_login_and_sends_once(tmp_path):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            self.host = host

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            sent.append("starttls")

        def login(self, user, password):
            sent.append(("login", user))

        def send_message(self, message):
            sent.append(message["To"])

    channel = EmailChannel(EmailSettings(enabled=True, sender="apm@example.invalid"),
                           smtp_factory=FakeSMTP,
                           environ={"APM_SMTP_HOST": "smtp.example.invalid",
                                    "APM_SMTP_USER": "apm", "APM_SMTP_PASSWORD": "pw"})
    assert channel.send("s", "m", ["a@example.invalid"]) == "mailed 1 recipient(s)"
    assert sent == ["starttls", ("login", "apm"), "a@example.invalid"]


def test_notifications_are_deduplicated_and_disabled_channels_are_suppressed(tmp_path):
    store = StateStore(tmp_path / "s.db")
    mock = MockChannel()
    service = NotificationService(store, Integrations(), channels={
        "mock": mock, "slack": SlackChannel(SlackSettings(enabled=False), environ={})})
    first = service.emit(NotificationEvent.PR_READY, None, 3, "ready", "body", key="k")
    second = service.emit(NotificationEvent.PR_READY, None, 3, "ready", "body", key="k")
    assert {r["channel"]: r["status"] for r in first} == {"mock": "SENT", "slack": "SUPPRESSED"}
    assert second == [] and len(mock.sent) == 1
