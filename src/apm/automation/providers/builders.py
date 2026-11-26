"""Build providers: what "build this branch" means to Jenkins, or to the mock.

The interface is the operations the orchestration needs - trigger, status,
logs, artifacts, metadata, cancel - and nothing Jenkins-specific leaks past it.
`BuildHandle` is everything needed to find a build again after a restart, so a
build is polled by its stored id and never triggered twice.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional
from urllib.parse import quote

import httpx

from ..enums import BuildStatus
from ..tracks import JenkinsSettings
from . import IntegrationDisabled, IntegrationError


@dataclass
class BuildHandle:
    job: str
    external_id: str
    build_number: Optional[int] = None
    url: Optional[str] = None
    metadata: Dict = field(default_factory=dict)


@dataclass
class BuildState:
    status: BuildStatus
    build_number: Optional[int] = None
    url: Optional[str] = None
    started_at: Optional[str] = None
    duration_seconds: Optional[float] = None
    detail: str = ""


@dataclass
class Artifact:
    name: str
    path: str
    url: Optional[str] = None


class BuilderProvider:
    name = "abstract"
    supports_cancel = False

    def trigger(self, job: str, parameters: Dict[str, str], context: Dict) -> BuildHandle:
        raise NotImplementedError

    def status(self, handle: BuildHandle) -> BuildState:
        raise NotImplementedError

    def logs(self, handle: BuildHandle, max_lines: int = 400) -> str:
        raise NotImplementedError

    def artifacts(self, handle: BuildHandle) -> List[Artifact]:
        raise NotImplementedError

    def metadata(self, handle: BuildHandle) -> Dict:
        return dict(handle.metadata)

    def cancel(self, handle: BuildHandle) -> bool:
        return False


class DisabledBuilder(BuilderProvider):
    name = "disabled"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def _refuse(self, *args, **kwargs):
        raise IntegrationDisabled(self.reason)

    trigger = status = logs = artifacts = _refuse


# -- mock ---------------------------------------------------------------------

def _utc() -> datetime:
    return datetime.now(timezone.utc)


class MockBuilder(BuilderProvider):
    """A Jenkins stand-in whose builds take `duration` seconds of wall time.

    State lives in the handle's metadata (stored by the caller), so the mock
    behaves like a remote system: restart the worker and the build is still
    "running" and finishes on schedule. Outcomes are chosen per attempt by the
    caller from the track's `build.mock.outcomes`.
    """

    name = "mock"
    supports_cancel = True

    def __init__(self, clock: Callable[[], datetime] = _utc) -> None:
        self.clock = clock
        self._numbers: Dict[str, int] = {}

    def trigger(self, job: str, parameters: Dict[str, str], context: Dict) -> BuildHandle:
        number = int(context.get("build_number") or self._numbers.get(job, 100) + 1)
        self._numbers[job] = number
        outcome = str(context.get("outcome", "SUCCESS")).upper()
        if outcome not in {s.value for s in BuildStatus}:
            outcome = "FAILURE"
        return BuildHandle(
            job=job, external_id=f"mock-queue-{job}-{number}", build_number=number,
            url=f"mock://jenkins/job/{quote(job)}/{number}/",
            metadata={
                "triggered_at": self.clock().isoformat(),
                "duration_seconds": float(context.get("duration_seconds", 6.0)),
                "outcome": outcome, "parameters": dict(parameters),
                "head_sha": context.get("head_sha", ""),
                "version": context.get("version", ""), "cancelled": False,
            },
        )

    def _elapsed(self, handle: BuildHandle) -> float:
        started = datetime.fromisoformat(handle.metadata["triggered_at"])
        return (self.clock() - started).total_seconds()

    def status(self, handle: BuildHandle) -> BuildState:
        meta = handle.metadata
        duration = meta.get("duration_seconds", 6.0)
        elapsed = self._elapsed(handle)
        if meta.get("cancelled"):
            return BuildState(BuildStatus.ABORTED, handle.build_number, handle.url,
                              meta["triggered_at"], elapsed, "cancelled")
        if elapsed < duration * 0.2:
            return BuildState(BuildStatus.QUEUED, None, None, None, None, "waiting for an executor")
        if elapsed < duration:
            return BuildState(BuildStatus.RUNNING, handle.build_number, handle.url,
                              meta["triggered_at"], elapsed, "building")
        return BuildState(BuildStatus(meta["outcome"]), handle.build_number, handle.url,
                          meta["triggered_at"], duration, "finished")

    def logs(self, handle: BuildHandle, max_lines: int = 400) -> str:
        meta = handle.metadata
        params = meta.get("parameters", {})
        lines = [
            f"[mock] Started by APM automation (mock builder; no real Jenkins was contacted)",
            f"[mock] Job {handle.job} #{handle.build_number}",
            *[f"[mock] parameter {k}={v}" for k, v in sorted(params.items())],
            f"[mock] checking out {params.get('BRANCH', '?')} at {meta.get('head_sha', '')[:12]}",
            "[mock] make olddefconfig",
            "[mock] make -j8 bindeb-pkg",
            "  CC      kernel/fork.o",
            "  CC      net/ipv4/tcp.o",
        ]
        status = self.status(handle).status
        if status is BuildStatus.FAILURE:
            lines += [
                "net/bridge/br_fdb.c:412:9: error: implicit declaration of function 'br_fdb_flush_port'",
                "make[3]: *** [scripts/Makefile.build:250: net/bridge/br_fdb.o] Error 1",
                "make: *** [Makefile:2012: .] Error 2",
                "[mock] Finished: FAILURE",
            ]
        elif status is BuildStatus.SUCCESS:
            lines += ["  LD      vmlinux", "  DEB     linux-image", "[mock] Finished: SUCCESS"]
        elif status is BuildStatus.ABORTED:
            lines += ["[mock] Aborted by APM", "[mock] Finished: ABORTED"]
        elif status is BuildStatus.ERROR:
            lines += ["[mock] hudson.remoting.ChannelClosedException: agent went offline",
                      "[mock] Finished: NOT_BUILT"]
        else:
            lines += ["[mock] ... build in progress"]
        return "\n".join(lines[-max_lines:])

    def artifacts(self, handle: BuildHandle) -> List[Artifact]:
        if self.status(handle).status is not BuildStatus.SUCCESS:
            return []
        version = handle.metadata.get("version") or "6.1.0"
        names = [f"linux-image-{version}-arcos_{version}-1_amd64.deb",
                 f"linux-headers-{version}-arcos_{version}-1_amd64.deb",
                 "build-info.json"]
        return [Artifact(name=n, path=f"mock/{handle.job}/{handle.build_number}/{n}",
                         url=f"{handle.url}artifact/{n}") for n in names]

    def cancel(self, handle: BuildHandle) -> bool:
        handle.metadata["cancelled"] = True
        return True


# -- Jenkins ------------------------------------------------------------------

JENKINS_RESULT = {
    "SUCCESS": BuildStatus.SUCCESS, "FAILURE": BuildStatus.FAILURE,
    "UNSTABLE": BuildStatus.FAILURE, "ABORTED": BuildStatus.ABORTED,
    "NOT_BUILT": BuildStatus.ERROR,
}


class JenkinsBuilder(BuilderProvider):
    """Jenkins REST: buildWithParameters, queue item, build JSON, consoleText.

    Authentication is a user and API token from the environment variables the
    config names; a CSRF crumb is fetched when the server issues them. Network
    errors and 5xx answers are retried with backoff; 4xx answers are not.
    """

    name = "jenkins"
    supports_cancel = True

    def __init__(self, settings: JenkinsSettings, client: Optional[httpx.Client] = None,
                 environ=None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings
        self.environ = os.environ if environ is None else environ
        self.sleep = sleep
        url = settings.url.strip()
        if not url or url.upper().startswith("TODO"):
            raise IntegrationDisabled("Jenkins URL is not configured (integrations.builder.jenkins.url)")
        user = self.environ.get(settings.user_env, "")
        token = self.environ.get(settings.token_env, "")
        if not user or not token:
            raise IntegrationDisabled(
                f"Jenkins credentials missing: set {settings.user_env} and {settings.token_env}")
        self.base = url.rstrip("/")
        self.client = client or httpx.Client(
            timeout=settings.request_timeout_seconds, verify=settings.verify_tls)
        self.auth = (user, token)
        self._crumb: Optional[Dict[str, str]] = None

    @staticmethod
    def job_path(job: str) -> str:
        return "".join(f"/job/{quote(part, safe='')}" for part in job.strip("/").split("/"))

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        url = path if path.startswith("http") else f"{self.base}{path}"
        attempts = max(1, self.settings.retries + 1)
        last: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                headers = dict(kwargs.pop("headers", {}) or {})
                if method != "GET":
                    headers.update(self._crumb_header())
                response = self.client.request(method, url, auth=self.auth,
                                               headers=headers, **kwargs)
            except httpx.HTTPError as exc:
                last = IntegrationError(f"Jenkins unreachable: {type(exc).__name__}", True)
            else:
                if response.status_code < 400:
                    return response
                if response.status_code in (401, 403):
                    raise IntegrationError(
                        f"Jenkins refused the credentials (HTTP {response.status_code})")
                if response.status_code == 404:
                    raise IntegrationError(f"Jenkins has no {path} (HTTP 404)")
                if response.status_code < 500:
                    raise IntegrationError(f"Jenkins answered HTTP {response.status_code}")
                last = IntegrationError(f"Jenkins answered HTTP {response.status_code}", True)
            if attempt + 1 < attempts:
                self.sleep(self.settings.retry_backoff_seconds * (2 ** attempt))
        raise last  # type: ignore[misc]

    def _crumb_header(self) -> Dict[str, str]:
        if self._crumb is None:
            try:
                response = self.client.get(f"{self.base}/crumbIssuer/api/json", auth=self.auth)
                if response.status_code == 200:
                    data = response.json()
                    self._crumb = {data["crumbRequestField"]: data["crumb"]}
                else:
                    self._crumb = {}
            except (httpx.HTTPError, ValueError, KeyError):
                self._crumb = {}
        return self._crumb

    def trigger(self, job: str, parameters: Dict[str, str], context: Dict) -> BuildHandle:
        response = self._request("POST", f"{self.job_path(job)}/buildWithParameters",
                                 data=parameters)
        location = response.headers.get("location", "")
        queue_id = location.rstrip("/").rsplit("/", 1)[-1] if "/queue/item/" in location else ""
        if not queue_id.isdigit():
            raise IntegrationError("Jenkins accepted the build but returned no queue item")
        return BuildHandle(job=job, external_id=queue_id, metadata={"queue_url": location})

    def status(self, handle: BuildHandle) -> BuildState:
        if handle.build_number is None:
            item = self._request("GET", f"/queue/item/{handle.external_id}/api/json").json()
            if item.get("cancelled"):
                return BuildState(BuildStatus.ABORTED, detail="cancelled in the queue")
            executable = item.get("executable") or {}
            if not executable.get("number"):
                return BuildState(BuildStatus.QUEUED, detail=item.get("why") or "queued")
            handle.build_number = int(executable["number"])
            handle.url = executable.get("url")
        data = self._request(
            "GET", f"{self.job_path(handle.job)}/{handle.build_number}/api/json").json()
        handle.url = data.get("url") or handle.url
        started = None
        if data.get("timestamp"):
            started = datetime.fromtimestamp(data["timestamp"] / 1000, timezone.utc).isoformat()
        if data.get("building"):
            return BuildState(BuildStatus.RUNNING, handle.build_number, handle.url, started,
                              None, "building")
        status = JENKINS_RESULT.get(data.get("result") or "", BuildStatus.ERROR)
        handle.metadata["artifacts"] = data.get("artifacts") or []
        return BuildState(status, handle.build_number, handle.url, started,
                          (data.get("duration") or 0) / 1000, data.get("result") or "")

    def logs(self, handle: BuildHandle, max_lines: int = 400) -> str:
        if handle.build_number is None:
            return ""
        text = self._request(
            "GET", f"{self.job_path(handle.job)}/{handle.build_number}/consoleText").text
        return "\n".join(text.splitlines()[-max_lines:])

    def artifacts(self, handle: BuildHandle) -> List[Artifact]:
        out = []
        for item in handle.metadata.get("artifacts", []):
            path = item.get("relativePath", "")
            out.append(Artifact(name=item.get("fileName", path), path=path,
                                url=f"{(handle.url or '').rstrip('/')}/artifact/{path}"))
        return out

    def cancel(self, handle: BuildHandle) -> bool:
        if handle.build_number is None:
            self._request("POST", f"/queue/cancelItem?id={handle.external_id}")
        else:
            self._request("POST", f"{self.job_path(handle.job)}/{handle.build_number}/stop")
        return True
