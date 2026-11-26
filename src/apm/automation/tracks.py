"""Release tracks (RT3, ST7, ...) as configuration, validated before use.

A track names a protected release branch that automation must never write, the
upstream it follows, the working-branch pattern it may write instead, and the
build, test, approval and notification policy for everything in between.

Values nobody has confirmed are allowed, but they must say so: a string that
starts with "TODO" is kept as-is, listed by `unconfirmed()`, shown on the
dashboard, and refused wherever acting on it would reach a real system.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..config import CONFIG_DIR, ROOT
from .enums import ApprovalType, Priority, Role, TestStage

CONFIG_ENV = "APM_AUTOMATION_CONFIG"
DEFAULT_CONFIG = CONFIG_DIR / "tracks.yaml"

# Every branch automation writes starts here; nothing else is ever written.
WORKING_PREFIX = "apm/"

TODO = re.compile(r"^\s*TODO", re.IGNORECASE)


class ConfigError(ValueError):
    pass


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- integrations --------------------------------------------------------------

class GitIntegration(Strict):
    # disabled: no git command reaches any repository (the safe default).
    # local: run git on this host against the URLs in the track config.
    mode: str = "disabled"
    # Push apm/* working branches to the track's remote. Also needs APM_ALLOW_PUSH.
    push: bool = False
    workspace_subdir: str = "automation"

    @field_validator("mode")
    @classmethod
    def _mode(cls, value: str) -> str:
        if value not in ("disabled", "local"):
            raise ValueError("git.mode must be 'disabled' or 'local'")
        return value


class JenkinsSettings(Strict):
    url: str = ""
    # Names of environment variables, never the values.
    user_env: str = "APM_JENKINS_USER"
    token_env: str = "APM_JENKINS_API_TOKEN"
    verify_tls: bool = True
    request_timeout_seconds: int = 30
    # Retries for a trigger or poll that failed on the network or a 5xx.
    retries: int = 3
    retry_backoff_seconds: float = 5.0


class BuilderIntegration(Strict):
    provider: str = "mock"
    jenkins: JenkinsSettings = Field(default_factory=JenkinsSettings)

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        if value not in ("mock", "jenkins"):
            raise ValueError("builder.provider must be 'mock' or 'jenkins'")
        return value


class TestIntegration(Strict):
    __test__ = False
    provider: str = "mock"

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        if value not in ("mock", "jenkins"):
            raise ValueError("tests.provider must be 'mock' or 'jenkins'")
        return value


class GitHubSettings(Strict):
    api_url: str = "https://api.github.com"
    token_env: str = "APM_AUTOMATION_GITHUB_TOKEN"
    draft: bool = True


class PullRequestIntegration(Strict):
    provider: str = "mock"
    # Even with provider github nothing is opened unless this is true AND
    # APM_AUTOMATION_ALLOW_PR_CREATE=1 is set in the environment.
    enabled: bool = False
    github: GitHubSettings = Field(default_factory=GitHubSettings)

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        if value not in ("mock", "github"):
            raise ValueError("pull_requests.provider must be 'mock' or 'github'")
        return value


class SlackSettings(Strict):
    enabled: bool = False
    webhook_env: str = "APM_SLACK_WEBHOOK_URL"
    default_channel: str = ""


class EmailSettings(Strict):
    enabled: bool = False
    host_env: str = "APM_SMTP_HOST"
    port: int = 587
    user_env: str = "APM_SMTP_USER"
    password_env: str = "APM_SMTP_PASSWORD"
    sender: str = ""
    starttls: bool = True


class MockNotifySettings(Strict):
    enabled: bool = True


class NotificationIntegration(Strict):
    slack: SlackSettings = Field(default_factory=SlackSettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    mock: MockNotifySettings = Field(default_factory=MockNotifySettings)


class Integrations(Strict):
    git: GitIntegration = Field(default_factory=GitIntegration)
    builder: BuilderIntegration = Field(default_factory=BuilderIntegration)
    tests: TestIntegration = Field(default_factory=TestIntegration)
    pull_requests: PullRequestIntegration = Field(default_factory=PullRequestIntegration)
    notifications: NotificationIntegration = Field(default_factory=NotificationIntegration)


# -- per-track policy ------------------------------------------------------------

class MonitoringPolicy(Strict):
    enabled: bool = True
    interval_minutes: int = 360
    # Commits read per discovery run; the rest are reported as not yet read.
    max_commits_per_run: int = 2000

    @field_validator("interval_minutes")
    @classmethod
    def _interval(cls, value: int) -> int:
        if value < 1:
            raise ValueError("interval_minutes must be at least 1")
        return value


class RelevancePolicy(Strict):
    # A commit touching only these paths is NOT_RELEVANT (a CVE makes it NEEDS_REVIEW).
    ignore_paths: List[str] = Field(default_factory=list)
    # When set, a commit must touch one of these to be a candidate.
    include_paths: List[str] = Field(default_factory=list)


class UpdatePolicy(Strict):
    # security: propose CRITICAL/HIGH fixes only. catch-up: propose every relevant commit.
    mode: str = "security"
    auto_propose: bool = True
    min_priority: Priority = Priority.HIGH
    max_commits_per_batch: int = 25
    # park: set the conflicting commit aside and continue. stop: halt the batch.
    on_conflict: str = "park"
    # A batch with parked conflicts may not become ready for review.
    block_ready_on_conflicts: bool = False
    relevance: RelevancePolicy = Field(default_factory=RelevancePolicy)

    @field_validator("mode")
    @classmethod
    def _mode(cls, value: str) -> str:
        if value not in ("security", "catch-up"):
            raise ValueError("update_policy.mode must be 'security' or 'catch-up'")
        return value

    @field_validator("on_conflict")
    @classmethod
    def _conflict(cls, value: str) -> str:
        if value not in ("park", "stop"):
            raise ValueError("update_policy.on_conflict must be 'park' or 'stop'")
        return value

    @field_validator("max_commits_per_batch")
    @classmethod
    def _cap(cls, value: int) -> int:
        if not 1 <= value <= 500:
            raise ValueError("max_commits_per_batch must be between 1 and 500")
        return value


class MockBuildBehaviour(Strict):
    # Outcome per attempt: attempt 1 uses the first entry, and so on; the last
    # entry repeats. Only the mock builder reads this.
    outcomes: List[str] = Field(default_factory=lambda: ["SUCCESS"])
    duration_seconds: float = 6.0


class BuildPolicy(Strict):
    # The Jenkins job (or SIT builder job) for this track.
    job: str = ""
    # Parameters sent to the job. Values may use {working_branch}, {track},
    # {batch_number}, {head_sha}, {component}. Only listed parameters are sent.
    parameters: Dict[str, str] = Field(default_factory=dict)
    timeout_minutes: int = 240
    poll_seconds: int = 60
    # Automatic re-triggers after an infrastructure error (not after a FAILURE).
    max_retries: int = 1
    artifact_path_template: str = ""
    mock: MockBuildBehaviour = Field(default_factory=MockBuildBehaviour)


class TestStagePolicy(Strict):
    __test__ = False
    name: TestStage
    required: bool = True
    # builtin: checked by APM itself. mock: simulated. jenkins: a job. manual: a person.
    runner: str = "mock"
    job: str = ""
    owner: str = ""
    timeout_minutes: int = 120
    mock_outcome: str = "PASSED"

    @field_validator("runner")
    @classmethod
    def _runner(cls, value: str) -> str:
        if value not in ("builtin", "mock", "jenkins", "manual"):
            raise ValueError("test runner must be builtin, mock, jenkins or manual")
        return value


def default_test_stages() -> List[TestStagePolicy]:
    return [
        TestStagePolicy(name=TestStage.BUILD_VALIDATION, runner="builtin"),
        TestStagePolicy(name=TestStage.PACKAGE_VALIDATION, runner="builtin"),
        TestStagePolicy(name=TestStage.KERNEL_VALIDATION, runner="builtin"),
        TestStagePolicy(name=TestStage.UNIT_TESTS, runner="mock"),
        TestStagePolicy(name=TestStage.INTEGRATION_TESTS, runner="mock"),
        TestStagePolicy(name=TestStage.SANITY_TESTS, runner="mock", required=False),
        TestStagePolicy(name=TestStage.QA_VALIDATION, runner="manual"),
    ]


class TestPolicy(Strict):
    __test__ = False
    stages: List[TestStagePolicy] = Field(default_factory=default_test_stages)

    @model_validator(mode="after")
    def _qa_last(self):
        names = [s.name for s in self.stages]
        if len(names) != len(set(names)):
            raise ValueError("each test stage may appear once")
        qa = [s for s in self.stages if s.name is TestStage.QA_VALIDATION]
        if qa and qa[0].runner not in ("manual", "jenkins", "mock"):
            raise ValueError("qa_validation must be manual, jenkins or mock")
        return self


class ApprovalPolicy(Strict):
    """Which actions wait for a human. MERGE is always required."""

    required: Dict[ApprovalType, bool] = Field(default_factory=lambda: {
        ApprovalType.UPDATE_SELECTION: True,
        ApprovalType.CHERRY_PICK: True,
        ApprovalType.BUILD: False,
        ApprovalType.QA_ACCEPTANCE: True,
        ApprovalType.PR_READINESS: True,
        ApprovalType.MERGE: True,
    })
    # The person who asked for an action may not approve it.
    allow_self_approval: bool = False

    @model_validator(mode="after")
    def _merge_always(self):
        if self.required.get(ApprovalType.MERGE) is False:
            raise ValueError("MERGE approval cannot be turned off")
        self.required[ApprovalType.MERGE] = True
        for kind in ApprovalType:
            self.required.setdefault(kind, True)
        return self

    def needs(self, kind: ApprovalType) -> bool:
        return bool(self.required.get(kind, True))


class PullRequestPolicy(Strict):
    # Arrcus CI (checker_jira) requires a Jira id in the PR title.
    jira_key: str = "TODO-JIRA"


class Owners(Strict):
    # Identities allowed to decide approvals of each kind on this track.
    approvers: List[str] = Field(default_factory=list)
    qa: List[str] = Field(default_factory=list)
    operators: List[str] = Field(default_factory=list)
    # Who resolves cherry-pick conflicts (informational, for notifications).
    resolvers: List[str] = Field(default_factory=list)


class TrackNotifications(Strict):
    email: List[str] = Field(default_factory=list)
    slack_channel: str = ""
    # Events not listed here are recorded but not sent.
    events: List[str] = Field(default_factory=lambda: [
        "security_update_discovered", "approval_required", "cherry_pick_conflict",
        "build_failed", "tests_failed", "qa_completed", "pr_ready",
        "pipeline_failed", "cherry_pick_completed", "build_started",
    ])


class Component(Strict):
    """One repository a track follows: the kernel, or a package."""

    name: str
    kind: str = "kernel"
    repository: str
    protected_branch: str
    upstream_repository: str
    upstream_branch: str
    # Documented values; the live value is read from the repository when git is enabled.
    current_version: str = ""
    target_version: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,40}", value):
            raise ValueError("component name must be lower-case letters, digits, . _ -")
        return value

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value not in ("kernel", "package"):
            raise ValueError("component kind must be 'kernel' or 'package'")
        return value


class Track(Strict):
    id: str
    name: str
    description: str = ""
    release_label: str = ""
    enabled: bool = True
    components: List[Component]
    working_branch_template: str = "apm/{track}/{component}/batch-{batch_number:04d}"
    monitoring: MonitoringPolicy = Field(default_factory=MonitoringPolicy)
    update_policy: UpdatePolicy = Field(default_factory=UpdatePolicy)
    build: BuildPolicy = Field(default_factory=BuildPolicy)
    tests: TestPolicy = Field(default_factory=TestPolicy)
    approvals: ApprovalPolicy = Field(default_factory=ApprovalPolicy)
    owners: Owners = Field(default_factory=Owners)
    notifications: TrackNotifications = Field(default_factory=TrackNotifications)
    pull_request: PullRequestPolicy = Field(default_factory=PullRequestPolicy)
    # Free-text notes on what is not yet confirmed, shown on the dashboard.
    todo: List[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,20}", value):
            raise ValueError("track id must be short lower-case letters/digits")
        return value

    @model_validator(mode="after")
    def _safety(self):
        if not self.components:
            raise ValueError(f"track {self.id}: at least one component is required")
        names = [c.name for c in self.components]
        if len(names) != len(set(names)):
            raise ValueError(f"track {self.id}: component names must be unique")
        sample = self.working_branch(self.components[0].name, 1)
        if not sample.startswith(WORKING_PREFIX):
            raise ValueError(
                f"track {self.id}: working branches must start with {WORKING_PREFIX!r}"
            )
        for component in self.components:
            if is_working_branch(component.protected_branch):
                raise ValueError(
                    f"track {self.id}: protected branch {component.protected_branch!r} "
                    f"is inside the {WORKING_PREFIX} namespace automation writes"
                )
        return self

    def component(self, name: str) -> Component:
        for component in self.components:
            if component.name == name:
                return component
        raise ConfigError(f"track {self.id} has no component {name!r}")

    def working_branch(self, component: str, batch_number: int) -> str:
        return self.working_branch_template.format(
            track=self.id, component=component, batch_number=batch_number,
        )

    def unconfirmed(self) -> List[str]:
        """Every value still marked TODO, as dotted paths."""
        return [path for path, _ in _todo_values(self.model_dump(mode="json"), self.id)]


class AccessConfig(Strict):
    # identity -> global roles. Track owners narrow who may approve on a track.
    users: Dict[str, List[Role]] = Field(default_factory=dict)


class AutomationConfig(Strict):
    version: int = 1
    integrations: Integrations = Field(default_factory=Integrations)
    access: AccessConfig = Field(default_factory=AccessConfig)
    tracks: List[Track]
    source: str = ""

    @model_validator(mode="after")
    def _unique(self):
        ids = [t.id for t in self.tracks]
        if len(ids) != len(set(ids)):
            raise ValueError("track ids must be unique")
        protected = [
            (t.id, c.repository, c.protected_branch)
            for t in self.tracks for c in t.components
        ]
        seen = {}
        for track_id, repository, branch in protected:
            key = (repository, branch)
            if key in seen and seen[key] != track_id:
                raise ValueError(
                    f"tracks {seen[key]} and {track_id} share protected branch "
                    f"{branch!r} of {repository}; tracks must stay independent"
                )
            seen[key] = track_id
        return self

    def track(self, track_id: str) -> Track:
        for track in self.tracks:
            if track.id == track_id:
                return track
        raise ConfigError(f"no track {track_id!r}")

    def fingerprint(self) -> str:
        data = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(data.encode()).hexdigest()[:16]


def is_working_branch(branch: str) -> bool:
    return branch.startswith(WORKING_PREFIX)


def is_todo(value) -> bool:
    return isinstance(value, str) and bool(TODO.match(value))


def _todo_values(data, prefix: str):
    if isinstance(data, dict):
        for key, value in data.items():
            yield from _todo_values(value, f"{prefix}.{key}")
    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from _todo_values(value, f"{prefix}[{index}]")
    elif is_todo(data):
        yield prefix, data


def config_path() -> Path:
    configured = os.environ.get(CONFIG_ENV, "").strip()
    if not configured:
        return DEFAULT_CONFIG
    path = Path(configured).expanduser()
    return path if path.is_absolute() else ROOT / path


def load_config(path: Optional[Path] = None) -> AutomationConfig:
    path = path or config_path()
    if not path.is_file():
        raise ConfigError(f"automation config not found: {path}")
    with path.open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    return parse_config(raw, source=str(path))


def parse_config(raw: dict, source: str = "") -> AutomationConfig:
    raw = dict(raw or {})
    tracks = raw.get("tracks") or {}
    if isinstance(tracks, dict):
        # YAML keyed by id reads better; the model wants a list.
        raw["tracks"] = [dict(value or {}, id=key) for key, value in tracks.items()]
    defaults = raw.pop("defaults", None) or {}
    if defaults:
        raw["tracks"] = [_merge(defaults, track) for track in raw["tracks"]]
    raw["source"] = source
    try:
        return AutomationConfig.model_validate(raw)
    except Exception as exc:  # pydantic ValidationError: say which file
        raise ConfigError(f"invalid automation config {source}: {exc}") from exc


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out
