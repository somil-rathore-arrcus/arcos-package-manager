"""Security and relevance analysis of one discovered commit.

Criticality comes from v1's CriticalityService unchanged - CVE ids, advisories,
`Cc: stable`, `Fixes:` and the revert rule - so a commit is never rated by how
alarming its subject sounds. This module adds what a track needs on top:

  priority     CRITICAL (CVE/advisory) > HIGH (Cc: stable) > MEDIUM (Fixes:)
               > LOW (no evidence); REVIEW when a person must decide
  relevance    from the track's path filters; a CVE never silently drops out
  duplicates   patch-id equal, or named by a protected-branch commit
  status       what the track does with it next
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from ..domain.enums import Criticality
from ..services.criticality_service import CriticalityService
from .enums import DuplicateStatus, PRIORITY_RANK, Priority, UpdateStatus
from .providers.git import Commit
from .tracks import UpdatePolicy

RELEASE = re.compile(r"^Linux (\d+\.\d+(?:\.\d+)?)$")

LEVEL_TO_PRIORITY = {
    Criticality.CRITICAL: Priority.CRITICAL,
    Criticality.STABLE_RELEVANT: Priority.HIGH,
    Criticality.NORMAL: Priority.MEDIUM,
    Criticality.UNKNOWN: Priority.LOW,
}


@dataclass
class Analysis:
    priority: Priority
    criticality: str
    cves: List[str] = field(default_factory=list)
    fixes: List[str] = field(default_factory=list)
    cc_stable: bool = False
    evidence: List[str] = field(default_factory=list)
    relevance: str = "RELEVANT"
    relevance_reason: str = ""
    duplicate_status: DuplicateStatus = DuplicateStatus.UNIQUE
    duplicate_of: Optional[str] = None
    kind: str = "commit"
    stable_version: Optional[str] = None
    status: UpdateStatus = UpdateStatus.CANDIDATE
    status_reason: str = ""


class UpdateAnalyzer:
    def __init__(self, criticality: Optional[CriticalityService] = None) -> None:
        self.criticality = criticality or CriticalityService()

    def analyze(self, commit: Commit, policy: UpdatePolicy,
                equivalent: Optional[Dict[str, str]] = None,
                referenced: Optional[Set[str]] = None,
                seen_patch_ids: Optional[Dict[str, str]] = None,
                patch_id: Optional[str] = None) -> Analysis:
        assessment = self.criticality.assess(commit.subject, commit.body)
        out = Analysis(
            priority=LEVEL_TO_PRIORITY.get(assessment.level, Priority.LOW),
            criticality=assessment.level.value,
            cves=list(assessment.cve_ids), fixes=list(assessment.fixes),
            cc_stable=assessment.cc_stable, evidence=list(assessment.evidence),
        )
        reverts_fix = any("may undo a security fix" in e for e in assessment.evidence)
        if reverts_fix:
            out.priority = Priority.REVIEW

        release = RELEASE.match(commit.subject.strip())
        if release:
            out.kind = "release"
            out.stable_version = release.group(1)

        out.duplicate_status, out.duplicate_of = self._duplicate(
            commit, equivalent or {}, referenced or set(), seen_patch_ids or {}, patch_id,
        )
        out.relevance, out.relevance_reason = self._relevance(commit, policy, out)
        out.status, out.status_reason = self._status(out, policy, reverts_fix)
        return out

    @staticmethod
    def _duplicate(commit: Commit, equivalent: Dict[str, str], referenced: Set[str],
                   seen: Dict[str, str], patch_id: Optional[str]):
        if commit.sha in equivalent:
            return DuplicateStatus.ALREADY_PRESENT, equivalent[commit.sha]
        # A reference may be abbreviated; the commit's own names are full SHAs.
        full = {commit.sha}
        if commit.mainline_sha:
            full.add(commit.mainline_sha)
        for ref in referenced:
            if len(ref) >= 7 and any(name.startswith(ref) for name in full):
                return DuplicateStatus.REFERENCED, ref
        if patch_id and patch_id in seen and seen[patch_id] != commit.sha:
            return DuplicateStatus.DUPLICATE_OF_UPDATE, seen[patch_id]
        return DuplicateStatus.UNIQUE, None

    @staticmethod
    def _relevance(commit: Commit, policy: UpdatePolicy, out: Analysis):
        files = commit.files
        rules = policy.relevance
        if out.kind == "release":
            return "RELEVANT", "stable release marker"
        if not files:
            return "UNCERTAIN", "no file list available"

        def matches(path: str, patterns: List[str]) -> bool:
            return any(path.startswith(p) if p.endswith("/") else fnmatch.fnmatch(path, p)
                       for p in patterns)

        if rules.include_paths and not any(matches(f, rules.include_paths) for f in files):
            return "NOT_RELEVANT", "touches none of the track's include_paths"
        if rules.ignore_paths and all(matches(f, rules.ignore_paths) for f in files):
            return "NOT_RELEVANT", "touches only ignored paths (" + ", ".join(
                sorted({p for p in rules.ignore_paths if any(matches(f, [p]) for f in files)})
            ) + ")"
        return "RELEVANT", f"touches {len(files)} file(s) the track builds"

    @staticmethod
    def _status(out: Analysis, policy: UpdatePolicy, reverts_fix: bool):
        if out.duplicate_status is not DuplicateStatus.UNIQUE:
            return UpdateStatus.DUPLICATE, {
                DuplicateStatus.ALREADY_PRESENT: "same diff (patch-id) is already on the protected branch",
                DuplicateStatus.REFERENCED: "a protected-branch commit names this commit",
                DuplicateStatus.DUPLICATE_OF_UPDATE: "same diff as another discovered update",
            }[out.duplicate_status]
        if out.kind == "release":
            if policy.mode == "catch-up":
                return UpdateStatus.CANDIDATE, (
                    f"stable release {out.stable_version}: catch-up keeps the version in step")
            return UpdateStatus.RELEASE_MARKER, f"stable release {out.stable_version}"
        if out.relevance == "NOT_RELEVANT":
            if out.cves:
                return UpdateStatus.NEEDS_REVIEW, (
                    "references a CVE but touches only ignored paths; a person decides")
            return UpdateStatus.NOT_RELEVANT, out.relevance_reason
        if reverts_fix:
            return UpdateStatus.NEEDS_REVIEW, "reverts a security fix; a person decides"
        if policy.mode == "catch-up":
            return UpdateStatus.CANDIDATE, "catch-up mode proposes every relevant commit"
        if PRIORITY_RANK[out.priority] <= PRIORITY_RANK[policy.min_priority]:
            return UpdateStatus.CANDIDATE, f"{out.priority.value} meets the track's minimum ({policy.min_priority.value})"
        if out.relevance == "UNCERTAIN" and out.cves:
            return UpdateStatus.NEEDS_REVIEW, "relevance could not be established"
        return UpdateStatus.DISCOVERED, (
            f"{out.priority.value} is below the track's minimum ({policy.min_priority.value}); "
            "selectable by hand")
