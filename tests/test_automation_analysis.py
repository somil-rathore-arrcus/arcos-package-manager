"""Security and relevance analysis of discovered commits (pure, no git)."""

from __future__ import annotations

import pytest

from apm.automation.analysis import UpdateAnalyzer
from apm.automation.enums import DuplicateStatus, Priority, UpdateStatus
from apm.automation.providers.git import Commit
from apm.automation.tracks import UpdatePolicy

A = UpdateAnalyzer()
SECURITY = UpdatePolicy(mode="security", min_priority=Priority.HIGH,
                        relevance={"ignore_paths": ["Documentation/", "drivers/gpu/"]})
CATCH_UP = UpdatePolicy(mode="catch-up",
                        relevance={"ignore_paths": ["Documentation/", "drivers/gpu/"]})


def commit(subject, body="", files=("net/ipv4/tcp.c",), sha="a" * 40):
    return Commit(sha=sha, subject=subject, body=body, files=list(files))


def test_cve_ids_are_extracted_upper_cased_and_unique():
    result = A.analyze(commit("tcp: fix uaf", "Fixes cve-2026-1234 and CVE-2026-1234.\n"
                                              "See also CVE-2025-99999."), SECURITY)
    assert result.cves == ["CVE-2026-1234", "CVE-2025-99999"]
    assert result.priority is Priority.CRITICAL
    assert result.status is UpdateStatus.CANDIDATE


def test_cc_stable_is_high_and_a_candidate_in_security_mode():
    result = A.analyze(commit("ext4: fix", "Cc: stable@vger.kernel.org # 6.1"), SECURITY)
    assert result.cc_stable and result.priority is Priority.HIGH
    assert result.status is UpdateStatus.CANDIDATE


def test_fixes_trailer_is_medium_and_below_the_security_threshold():
    result = A.analyze(commit("mm: fix", 'Fixes: 0123456789ab ("mm: x")'), SECURITY)
    assert result.fixes == ["0123456789ab"]
    assert result.priority is Priority.MEDIUM
    assert result.status is UpdateStatus.DISCOVERED
    assert "below the track's minimum" in result.status_reason


def test_catch_up_mode_proposes_every_relevant_commit():
    result = A.analyze(commit("net: tidy"), CATCH_UP)
    assert result.priority is Priority.LOW
    assert result.status is UpdateStatus.CANDIDATE


def test_alarming_words_without_evidence_are_not_critical():
    result = A.analyze(commit("net: fix crash, overflow and security hole"), SECURITY)
    assert result.priority is Priority.LOW
    assert result.cves == []


def test_ignored_paths_are_not_relevant_but_a_cve_there_needs_review():
    docs = A.analyze(commit("Documentation: typo", files=["Documentation/a.rst"]), SECURITY)
    assert docs.status is UpdateStatus.NOT_RELEVANT and docs.relevance == "NOT_RELEVANT"
    gpu_cve = A.analyze(commit("drm: fix", "CVE-2026-1111", files=["drivers/gpu/x.c"]), SECURITY)
    assert gpu_cve.status is UpdateStatus.NEEDS_REVIEW


def test_a_commit_touching_ignored_and_built_paths_stays_relevant():
    result = A.analyze(commit("net: fix", "Cc: stable@vger.kernel.org",
                              files=["Documentation/a.rst", "net/core/dev.c"]), SECURITY)
    assert result.relevance == "RELEVANT"


def test_include_paths_narrow_relevance():
    policy = UpdatePolicy(relevance={"include_paths": ["net/"]})
    assert A.analyze(commit("fs: x", "Cc: stable@vger.kernel.org", files=["fs/a.c"]),
                     policy).status is UpdateStatus.NOT_RELEVANT


def test_reverting_a_security_fix_always_needs_a_person():
    result = A.analyze(commit('Revert "ipv4: fix CVE-2026-29999"', "This reverts it."), CATCH_UP)
    assert result.priority is Priority.REVIEW
    assert result.status is UpdateStatus.NEEDS_REVIEW
    assert result.cves == []


@pytest.mark.parametrize("policy,expected", [
    (SECURITY, UpdateStatus.RELEASE_MARKER), (CATCH_UP, UpdateStatus.CANDIDATE)])
def test_stable_release_markers(policy, expected):
    result = A.analyze(commit("Linux 6.1.57", files=["Makefile"]), policy)
    assert result.kind == "release" and result.stable_version == "6.1.57"
    assert result.status is expected


def test_patch_id_equivalence_marks_the_commit_already_present():
    result = A.analyze(commit("tcp: fix", "CVE-2026-1"), SECURITY,
                       equivalent={"a" * 40: "b" * 40})
    assert result.duplicate_status is DuplicateStatus.ALREADY_PRESENT
    assert result.duplicate_of == "b" * 40
    assert result.status is UpdateStatus.DUPLICATE


def test_an_abbreviated_reference_on_the_protected_branch_matches():
    body = f"commit {'c' * 40} upstream.\n\nCc: stable@vger.kernel.org"
    result = A.analyze(commit("x", body), SECURITY, referenced={"c" * 12})
    assert result.duplicate_status is DuplicateStatus.REFERENCED


def test_a_reference_does_not_match_a_different_commit_sharing_no_prefix():
    result = A.analyze(commit("x", "Cc: stable@vger.kernel.org", sha="ab" + "0" * 38),
                       SECURITY, referenced={"ab00000", "f" * 40})
    # "ab00000" IS a prefix of this sha - the only legitimate match
    assert result.duplicate_status is DuplicateStatus.REFERENCED
    other = A.analyze(commit("y", "Cc: stable@vger.kernel.org", sha="cd" + "0" * 38),
                      SECURITY, referenced={"ab00000", "f" * 40})
    assert other.duplicate_status is DuplicateStatus.UNIQUE


def test_same_diff_twice_in_one_run_is_a_duplicate_of_the_first():
    seen = {"pid-1": "f" * 40}
    result = A.analyze(commit("x", "Cc: stable@vger.kernel.org"), SECURITY,
                       seen_patch_ids=seen, patch_id="pid-1")
    assert result.duplicate_status is DuplicateStatus.DUPLICATE_OF_UPDATE
