# 06 · Security and patch analysis

Each discovered commit is analysed by `UpdateAnalyzer` (`src/apm/automation/analysis.py`). It reuses
v1's `CriticalityService` unchanged, so a commit is rated by **evidence in its message**, never by how
alarming its subject sounds.

## Fields recorded per update

| Field | Meaning |
|---|---|
| `sha`, `short_sha`, `subject`, `body`, `author`, `authored_at` | The upstream commit |
| `repository`, `source_branch` | Where it came from |
| `track_id`, `component` | Which track it was found for |
| `cves` | CVE ids found in the message (upper-cased, unique) |
| `fixes` | `Fixes:` trailer SHAs |
| `cc_stable` | `Cc: stable@...` present |
| `criticality`, `evidence` | v1 criticality level and the evidence lines |
| `priority` | CRITICAL / HIGH / MEDIUM / LOW / REVIEW |
| `relevance`, `relevance_reason` | RELEVANT / NOT_RELEVANT / UNCERTAIN |
| `duplicate_status`, `duplicate_of` | UNIQUE / ALREADY_PRESENT / REFERENCED / DUPLICATE_OF_UPDATE |
| `status`, `status_reason` | What the track does with it next |
| `approval_status` | NOT_REQUESTED / PENDING / APPROVED / REJECTED |
| `patch_id`, `files`, `kind`, `stable_version` | Supporting data (`kind` = commit or release) |

## Priority

| Evidence (v1 criticality) | Priority |
|---|---|
| CVE id, security advisory (DSA/DLA/USN/GHSA/RHSA) or explicit security trailer | **CRITICAL** |
| `Cc: stable` | **HIGH** |
| `Fixes:` trailer only | **MEDIUM** |
| No evidence | **LOW** |
| Reverts a commit that named a CVE/advisory | **REVIEW** (a person decides) |

Words like "fix", "crash" or "overflow" alone never raise priority
(`test_alarming_words_without_evidence_are_not_critical`).

**Limit:** only 71 of 27,015 commits in RT3's gap (17 of 9,187 for ST7) mention a CVE id. Commit
messages alone cannot find all kernel security fixes. A CVE feed (kernel CNA / OSV) is **Proposed**,
not built.

## Relevance

From the track's `update_policy.relevance` path filters, matched against the commit's changed files:

| Rule | Result |
|---|---|
| Every file under `ignore_paths` (e.g. `Documentation/`, `drivers/gpu/`) | NOT_RELEVANT |
| …but the commit names a CVE | NEEDS_REVIEW — a CVE never silently drops out |
| `include_paths` set and no file matches | NOT_RELEVANT |
| No file list available | UNCERTAIN |
| Otherwise | RELEVANT |

The shipped ignore list is a placeholder. The real list should come from the paths the ARCoS kernel
`.config` actually builds — **Proposed** (needs the config location from the Linux team).

## Duplicate and already-backported detection

```mermaid
flowchart TD
  c["Upstream commit"] --> p{"Same diff (patch-id) on the protected branch?"}
  p -->|"yes"| ap["ALREADY_PRESENT"]
  p -->|"no"| r{"Protected branch names it? (commit X upstream / cherry picked from X)"}
  r -->|"yes"| ref["REFERENCED"]
  r -->|"no"| d{"Same patch-id as an earlier update in this run?"}
  d -->|"yes"| du["DUPLICATE_OF_UPDATE"]
  d -->|"no"| u["UNIQUE"]
```

| Check | How | Code | Status |
|---|---|---|---|
| Patch-id equality | v1 `PatchIdService.compare` over `upstream ^protected` vs `protected ^upstream` | `providers/git.py` `discover` | Implemented and tested |
| Reference in protected-branch messages | Regex for `commit <sha> upstream.`, `(cherry picked from commit <sha>)`, `[ Upstream commit <sha> ]`; an abbreviated reference matches only as a prefix of a full SHA | `providers/git.py` `REFERENCE`, `analysis.py` `_duplicate` | Implemented and tested |
| Stable commit's mainline SHA | A stable commit's `commit <mainline> upstream.` line is also checked | `Commit.mainline_sha` | Implemented and tested |
| Same diff twice in one run | First one wins | `analysis.py` | Implemented and tested |
| Already known from an earlier run | Unique key `(track_id, component, sha)`; a known row is not rewritten except to become DUPLICATE if it has since landed | `discovery.py` `_refresh_duplicate` | Implemented and tested |
| Already in the branch at cherry-pick time | An empty cherry-pick is recorded EMPTY and the update becomes DUPLICATE | `providers/git.py` `cherry_pick` | Implemented and tested (`test_automation_recovery.py`) |

During this work a prefix-matching bug was found and fixed: an earlier draft could match a short
reference against unrelated commits sharing a 12-character prefix. The final rule is tested by
`test_a_reference_does_not_match_a_different_commit_sharing_no_prefix`.

## Status decision

| Condition (first match wins) | Status |
|---|---|
| Any duplicate status other than UNIQUE | DUPLICATE |
| Stable release marker ("Linux 6.1.57") | RELEASE_MARKER in security mode; CANDIDATE in catch-up mode |
| Not relevant | NOT_RELEVANT (NEEDS_REVIEW if it names a CVE) |
| Reverts a security fix | NEEDS_REVIEW |
| catch-up mode | CANDIDATE |
| Priority meets `min_priority` | CANDIDATE |
| Otherwise | DISCOVERED (visible, selectable by hand) |

Operators can move an update between CANDIDATE / NOT_RELEVANT / NEEDS_REVIEW / DISCOVERED with a
required reason (`POST /updates/{id}/review`), recorded in the audit trail.

## Sandbox outcomes (from `test_discovery_classifies_each_track_independently`)

| Upstream commit | RT3 (security) | ST7 (catch-up) |
|---|---|---|
| netfilter UAF, CVE-2026-31001, Cc stable | CRITICAL, CANDIDATE | (already in ST7's base) |
| ext4 off-by-one, Cc stable | HIGH, CANDIDATE | (already in ST7's base) |
| Documentation typo | NOT_RELEVANT | (already in ST7's base) |
| bridge FDB overflow, Cc stable + Fixes | HIGH, CANDIDATE (conflicts at pick) | HIGH, CANDIDATE |
| tcp UAF, CVE-2026-31002 | CRITICAL, CANDIDATE | DUPLICATE (ALREADY_PRESENT) |
| amdgpu flicker (drivers/gpu) | NOT_RELEVANT | NOT_RELEVANT |
| mm NULL deref, Fixes | DUPLICATE (REFERENCED) | MEDIUM, CANDIDATE |
| Revert of a CVE fix | NEEDS_REVIEW | NEEDS_REVIEW |
| Linux 6.1.57 | RELEASE_MARKER | CANDIDATE |

All analysis rules: Implemented and tested (`tests/test_automation_analysis.py`, 15 cases).
