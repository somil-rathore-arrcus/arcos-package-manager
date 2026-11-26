"""Shared fixtures for the automation tests: a real-git sandbox, a service on
it with every integration mocked, and helpers to drive the worker.

The sandbox repositories are built once per session and only ever read
(fetched) by the tests; each test gets its own state database and its own
worker clones, so tests cannot see each other's state.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable, Optional

import pytest

from apm.automation import sandbox
from apm.automation.auth import AuthService
from apm.automation.enums import ApprovalState, ApprovalType
from apm.automation.providers.git import LocalGitProvider
from apm.automation.service import AutomationService
from apm.automation.store import StateStore
from apm.automation.tracks import AutomationConfig, load_config
from apm.automation.worker import Worker

OPERATOR = "operator@example.invalid"
QA = "qa@example.invalid"


def approver(track_id: str) -> str:
    return f"{track_id}-approver@example.invalid"


@pytest.fixture(scope="session")
def sandbox_config_path(tmp_path_factory) -> Path:
    return sandbox.build(tmp_path_factory.mktemp("sandbox"))


@pytest.fixture
def make_service(sandbox_config_path, tmp_path):
    """Build a service on the sandbox; `mutate(config)` adjusts the config first."""

    def build(mutate: Optional[Callable[[AutomationConfig], None]] = None,
              **providers) -> AutomationService:
        config = load_config(sandbox_config_path)
        for track in config.tracks:
            track.build.mock.duration_seconds = 0
        if mutate:
            mutate(config)
        store = StateStore(tmp_path / f"state-{len(list(tmp_path.glob('state-*')))}.db")
        providers.setdefault("git", LocalGitProvider(tmp_path / "ws", long_timeout=120))
        providers.setdefault("auth", AuthService(config, mode="dev"))
        return AutomationService(config, store, **providers)

    return build


def who(service: AutomationService, user: str):
    return service.auth.identify({"x-apm-user": user})


def tick(service: AutomationService, times: int = 1, worker: Optional[Worker] = None) -> Worker:
    worker = worker or Worker(service)
    for _ in range(times):
        worker.tick()
    return worker


def pending(service: AutomationService, kind: Optional[ApprovalType] = None,
            track: Optional[str] = None):
    return service.approvals.list(state=ApprovalState.PENDING.value, track_id=track,
                                  kind=kind.value if kind else None)


def approve(service: AutomationService, kinds=None, track: Optional[str] = None,
            comment: str = "approved in test") -> int:
    """Approve every pending request (of `kinds`), as the right owner."""
    done = 0
    for row in pending(service, track=track):
        if kinds and ApprovalType(row["type"]) not in kinds:
            continue
        user = QA if row["type"] == ApprovalType.QA_ACCEPTANCE.value else approver(row["track_id"])
        service.decide(row["id"], who(service, user), True, comment)
        done += 1
    return done


def drive(service: AutomationService, worker: Worker, until: Callable[[], bool],
          approve_kinds=None, limit: int = 30) -> None:
    """Tick and approve until `until()` holds; fail loudly if it never does."""
    for _ in range(limit):
        if until():
            return
        approve(service, approve_kinds)
        worker.tick()
    assert until(), "the pipeline did not reach the expected state"


def batch_of(service: AutomationService, track: str, component: str = "linux"):
    rows = [b for b in service.batches(track=track) if b["component"] == component]
    return rows[0] if rows else None


def git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()
