"""Keep credentials out of logs, the audit trail, notifications and the API.

Applied on the way into storage, so a secret that slipped into an exception
message or a Jenkins console line is never persisted, served or sent.
"""

from __future__ import annotations

import os
import re
from typing import Any

MASK = "[REDACTED]"

PATTERNS = [
    # token=..., password: ..., api_key=..., secret=...
    re.compile(
        r"(?i)\b((?:api[_-]?)?(?:token|password|passwd|secret|api[_-]?key|webhook)"
        r"[\w-]*)\s*([=:])\s*([^\s&\"',;]+)"
    ),
    # Authorization: Bearer xxx / Basic xxx
    re.compile(r"(?i)\b(authorization)\s*([=:])\s*((?:bearer|basic)\s+[^\s\"',;]+)"),
]
STANDALONE = [
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),           # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"),         # Slack tokens
    re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+"),
    re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@"),        # user:pass@host
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]

# Environment variables whose values must never appear anywhere.
SECRET_ENV = re.compile(r"(?i)(TOKEN|PASSWORD|SECRET|WEBHOOK|API_KEY)")


def _secret_values():
    for name, value in os.environ.items():
        if SECRET_ENV.search(name) and value and len(value) >= 6:
            yield value


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            k: (MASK if isinstance(k, str) and SECRET_ENV.search(k) and v else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


def redact_text(text: str) -> str:
    if not text:
        return text
    for secret in _secret_values():
        text = text.replace(secret, MASK)
    for pattern in PATTERNS:
        text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
    for pattern in STANDALONE:
        if pattern.pattern.startswith("(?i)(https?://)"):
            text = pattern.sub(lambda m: f"{m.group(1)}{MASK}@", text)
        else:
            text = pattern.sub(MASK, text)
    return text
