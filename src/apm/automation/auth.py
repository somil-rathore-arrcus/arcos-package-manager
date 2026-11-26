"""Who is calling, and what they may do.

Two modes, chosen by APM_AUTOMATION_AUTH:

  tokens (default)  each person has a personal token sent as `X-APM-Token`.
                    The server knows only SHA-256 hashes of the tokens, read
                    from APM_AUTOMATION_TOKENS_FILE (outside the repository).
                    Without that file nobody can perform an action.
  dev               local development only: the caller names themselves in
                    `X-APM-User`. Anyone who can reach the port can claim any
                    configured identity, so /api/health and the dashboard say
                    so loudly. Never use it on a shared host.

Roles come from `access.users` in the automation config; who may approve on a
track comes from that track's `owners`. Reads need no identity, as in v1.

This is an authorization boundary, not a full identity system: tokens are
issued and rotated by hand, and there is no SSO. The documentation says so.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from .enums import ApprovalType, Role
from .tracks import AutomationConfig, Track

AUTH_ENV = "APM_AUTOMATION_AUTH"
TOKENS_ENV = "APM_AUTOMATION_TOKENS_FILE"
USER_HEADER = "x-apm-user"
TOKEN_HEADER = "x-apm-token"


class AuthError(RuntimeError):
    def __init__(self, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Identity:
    user: str
    roles: List[Role] = field(default_factory=list)
    authenticated: bool = False
    mode: str = "tokens"

    def has(self, role: Role) -> bool:
        return Role.ADMIN in self.roles or role in self.roles


ANONYMOUS = Identity(user="anonymous", roles=[Role.VIEWER])


def hash_token(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


class AuthService:
    def __init__(self, config: AutomationConfig, mode: Optional[str] = None,
                 tokens_file: Optional[str] = None) -> None:
        self.config = config
        self.mode = (mode or os.environ.get(AUTH_ENV, "") or "tokens").strip().lower()
        if self.mode not in ("tokens", "dev"):
            raise ValueError(f"{AUTH_ENV} must be 'tokens' or 'dev', not {self.mode!r}")
        self.tokens_file = tokens_file if tokens_file is not None else os.environ.get(TOKENS_ENV, "")
        self._tokens: Optional[Dict[str, str]] = None

    def _load_tokens(self) -> Dict[str, str]:
        if self._tokens is None:
            self._tokens = {}
            if self.tokens_file and Path(self.tokens_file).is_file():
                entries = yaml.safe_load(Path(self.tokens_file).read_text()) or []
                for entry in entries:
                    digest = str(entry.get("token_sha256", "")).lower()
                    if len(digest) == 64 and entry.get("user"):
                        self._tokens[digest] = str(entry["user"])
        return self._tokens

    def roles(self, user: str) -> List[Role]:
        return list(self.config.access.users.get(user, []))

    def identify(self, headers) -> Identity:
        if self.mode == "dev":
            user = (headers.get(USER_HEADER) or "").strip()
            if not user:
                return Identity(user=ANONYMOUS.user, roles=list(ANONYMOUS.roles), mode="dev")
            if user not in self.config.access.users:
                raise AuthError(f"unknown identity {user!r} (not in access.users)")
            return Identity(user=user, roles=self.roles(user), authenticated=True, mode="dev")
        token = (headers.get(TOKEN_HEADER) or "").strip()
        if not token:
            return ANONYMOUS
        digest = hash_token(token)
        for known, user in self._load_tokens().items():
            if hmac.compare_digest(known, digest):
                return Identity(user=user, roles=self.roles(user), authenticated=True)
        raise AuthError("unknown or revoked automation token")

    def require(self, identity: Identity, role: Role) -> None:
        if not identity.authenticated:
            raise AuthError(
                "this action needs an automation identity: send X-APM-Token "
                "(or X-APM-User in dev mode)")
        if not identity.has(role):
            raise AuthError(f"{identity.user} does not have the {role.value} role", 403)

    def may_approve(self, identity: Identity, track: Track, kind: ApprovalType) -> Optional[str]:
        """None when allowed, otherwise the reason it is not."""
        if not identity.authenticated:
            return "approvals need an authenticated identity"
        if kind is ApprovalType.QA_ACCEPTANCE:
            if not identity.has(Role.QA):
                return f"{identity.user} does not have the qa role"
            if identity.user not in track.owners.qa:
                return f"{identity.user} is not a QA owner of {track.name}"
            return None
        if not identity.has(Role.APPROVER):
            return f"{identity.user} does not have the approver role"
        if identity.user not in track.owners.approvers:
            return f"{identity.user} is not an approver for {track.name}"
        return None

    def identities(self) -> List[Dict]:
        """Dev mode only: who the dashboard may act as."""
        if self.mode != "dev":
            return []
        return [{"user": user, "roles": [r.value for r in roles]}
                for user, roles in sorted(self.config.access.users.items())]

    def describe(self) -> Dict:
        return {
            "mode": self.mode,
            "production_ready": False,
            "warning": (
                "DEV MODE: identities are claimed, not verified. Local use only."
                if self.mode == "dev" else
                "Personal tokens (hashed) from APM_AUTOMATION_TOKENS_FILE; no SSO."
            ),
            "tokens_configured": self.mode == "tokens" and bool(self._load_tokens()),
        }
