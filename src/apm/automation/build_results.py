"""Read a finished build: why it failed, in words a person can act on.

Classification is from the log text only, and says how sure it is. A wrong
category costs a retry; a missing one costs an engineer's time reading 20,000
lines, so the first error lines are always kept as evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List

from .enums import BuildStatus

RULES = [
    ("COMPILE_ERROR", re.compile(r"(error:|\*\*\* \[.*\] Error \d|undefined reference to)")),
    ("CONFIG_ERROR", re.compile(r"(Kconfig|\.config).*(error|invalid)", re.IGNORECASE)),
    ("INFRASTRUCTURE", re.compile(
        r"(No space left on device|Connection (refused|reset|timed out)|agent.*offline"
        r"|Could not resolve host|ChannelClosedException|Remote call on .* failed)",
        re.IGNORECASE)),
    ("TEST_FAILURE", re.compile(r"(FAILED|tests? failed)", re.IGNORECASE)),
]
# Worth an automatic retry: the code did not cause it.
RETRYABLE = {"INFRASTRUCTURE", "TIMEOUT", "PROVIDER_ERROR"}


@dataclass
class BuildDiagnosis:
    category: str
    reason: str
    evidence: List[str] = field(default_factory=list)

    @property
    def retryable(self) -> bool:
        return self.category in RETRYABLE


def diagnose(status: BuildStatus, log: str, detail: str = "") -> BuildDiagnosis:
    if status is BuildStatus.SUCCESS:
        return BuildDiagnosis("NONE", "build succeeded")
    if status is BuildStatus.TIMEOUT:
        return BuildDiagnosis("TIMEOUT", detail or "the build exceeded the track's timeout")
    if status is BuildStatus.ABORTED:
        return BuildDiagnosis("ABORTED", detail or "the build was aborted")
    lines = log.splitlines()
    if status is BuildStatus.ERROR:
        # The build system itself failed (Jenkins NOT_BUILT, an agent lost, a
        # refused trigger): never the code's fault, so worth one more try.
        infra = [line.strip() for line in lines if RULES[2][1].search(line)]
        if infra:
            return BuildDiagnosis("INFRASTRUCTURE", f"infrastructure: {infra[0][:300]}", infra[:10])
        return BuildDiagnosis("PROVIDER_ERROR", detail or "the build system returned an error",
                              lines[-10:])
    for category, pattern in RULES:
        hits = [line.strip() for line in lines if pattern.search(line)]
        if hits:
            return BuildDiagnosis(category, f"{category.replace('_', ' ').lower()}: {hits[0][:300]}",
                                  hits[:10])
    return BuildDiagnosis("UNKNOWN", detail or "the build failed; no known error pattern in the log",
                          lines[-10:])
