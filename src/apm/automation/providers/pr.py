"""Pull request providers. None of them can merge: there is no merge method.

  mock    records a PR in the state database only; nothing is sent anywhere
  github  POST /repos/{owner}/{repo}/pulls - only when the config enables it,
          APM_AUTOMATION_ALLOW_PR_CREATE=1 is set, and a token is present.
          Until then the dashboard offers the pre-filled compare link, and a
          person opens the PR with their own access (v1's rule).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Optional

import httpx

from ..tracks import PullRequestIntegration
from . import IntegrationDisabled, IntegrationError

ALLOW_ENV = "APM_AUTOMATION_ALLOW_PR_CREATE"


@dataclass
class CreatedPullRequest:
    number: str
    url: str


class PullRequestProvider:
    name = "abstract"
    creates = False

    def create(self, slug: Optional[str], payload: Dict) -> CreatedPullRequest:
        raise NotImplementedError


class MockPullRequestProvider(PullRequestProvider):
    name = "mock"
    creates = True

    def __init__(self) -> None:
        self.created: Dict[str, Dict] = {}

    def create(self, slug, payload):
        number = f"MOCK-{payload['batch_id']}"
        self.created[number] = payload
        return CreatedPullRequest(number=number, url=f"mock://pull-requests/{number}")


class DisabledPullRequestProvider(PullRequestProvider):
    name = "disabled"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def create(self, slug, payload):
        raise IntegrationDisabled(self.reason)


class GitHubPullRequestProvider(PullRequestProvider):
    name = "github"
    creates = True

    def __init__(self, settings: PullRequestIntegration,
                 client: Optional[httpx.Client] = None, environ=None) -> None:
        self.environ = os.environ if environ is None else environ
        if not settings.enabled:
            raise IntegrationDisabled("pull request creation is disabled (pull_requests.enabled)")
        if self.environ.get(ALLOW_ENV, "") != "1":
            raise IntegrationDisabled(f"{ALLOW_ENV}=1 is not set on this machine")
        token = self.environ.get(settings.github.token_env, "")
        if not token:
            raise IntegrationDisabled(f"{settings.github.token_env} is not set")
        self.settings = settings
        self.client = client or httpx.Client(timeout=30)
        self.headers = {"Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"}

    def create(self, slug, payload):
        if not slug:
            raise IntegrationError("not a GitHub repository; cannot open a pull request")
        response = self.client.post(
            f"{self.settings.github.api_url.rstrip('/')}/repos/{slug}/pulls",
            headers=self.headers,
            json={"title": payload["title"], "body": payload["body"], "base": payload["base"],
                  "head": payload["head"], "draft": self.settings.github.draft,
                  "maintainer_can_modify": False},
        )
        if response.status_code == 201:
            data = response.json()
            return CreatedPullRequest(number=str(data["number"]), url=data["html_url"])
        raise IntegrationError(f"GitHub refused the pull request (HTTP {response.status_code})",
                               retryable=response.status_code >= 500)


def build_provider(settings: PullRequestIntegration) -> PullRequestProvider:
    if settings.provider == "mock":
        return MockPullRequestProvider()
    try:
        return GitHubPullRequestProvider(settings)
    except IntegrationDisabled as exc:
        return DisabledPullRequestProvider(str(exc))
