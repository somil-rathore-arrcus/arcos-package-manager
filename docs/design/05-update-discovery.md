# 05 · Linux update discovery

APM discovers updates at two levels:

1. **Packages and their upstreams (package workflow).** Which packages ship in each Debian release, and which real upstream project each one follows.
2. **Upstream commits per release track (track layer).** Which commits on the upstream branch a track's protected branch does not have.

## 1. Package discovery from the release manifest

| Item | Value | Evidence |
|---|---|---|
| Manifest repository | `ssh://git@github.com/Arrcus/arrcus_rel.git`, file `.gitmodules` | `config/settings.yaml` `manifest` |
| Debian releases | `bookworm` (12, oldstable) on manifest branch `aminor`; `trixie` (13, stable) on `aminor-trixie` | `config/settings.yaml` `releases`, `manifest.branches` |
| Excluded | `arrcus_docs` (documentation, not a package) | `config/settings.yaml` `excluded_submodules` |
| How it is read | Shallow fetch of one file from the branch; no full clone | `discovery/gitmodules.py` `read_manifest` |
| Output | `packages.yaml`: repository URL, submodule path, releases, per-release branch | `discovery/catalog.py`; written to `APM_PACKAGES_FILE` (`out/packages.yaml` in Docker) |
| Command | `apm discover [--json] [--release R]` | `cli.py` `cmd_discover` |

Status: **Implemented and working** (tests: `tests/test_gitmodules.py`, `test_packages_file.py`).
**Blocked** today against the real manifest: GitHub access was lost around 2026-11-12.

## 2. Package-to-upstream mapping (resolution)

Each package is resolved per release into an `UpstreamResolution`:
- status `VERIFIED`, `PARTIAL`, `NEEDS_REVIEW`, `NO_UPSTREAM` or `FAILED`;
- a method;
- the upstream repository and ref;
- a verification level;
- the evidence (`domain/models.py`, `domain/enums.py`).

| Method (`ResolutionMethod`) | Source |
|---|---|
| `dep12` | Debian `debian/upstream/metadata` (`Repository:` field), from the archive/salsa (`debian/dep12.py`) |
| `watch_forge` | The forge named in `debian/watch` (`upstream/forge.py`) |
| `homepage_forge` | The forge in the package `Homepage:` |
| `curated` | A human-verified entry in `config/overrides.yaml` (highest precedence) |
| `kernel_series` | Linux: the stable series branch for the kernel version (`upstream/kernel.py`) |
| `ancestry` | Chosen because it shares history with the fork (`gitio/ancestry.py`) |
| `manual` | Entered in the dashboard (`POST /upstream/verify`) |
| `unresolved` / `not_applicable` | Nothing found / an Arrcus-native or vendor package |

Ref selection (`RefStrategy`) picks a release-appropriate ref, in this order of preference: exact
tag, maintenance branch, kernel series, packaging tag or branch, curated, manual, then a packaging
fallback or the default branch.

Verification levels:
- `REF_EXISTS`: the ref exists.
- `SHARED_HISTORY`: `git merge-base` finds common history.
- `CONTENT_MATCH_APPROVED`: a fork with no shared history whose content matches an upstream tag, approved by a named person (`approve-content-base`).

Package categories:
- `debian_upstream`, `debian_no_upstream`, `third_party`, `arrcus_native`, `vendor`.

**Precedence of configuration:** `overrides.yaml` (hand-verified) > `packages.yaml` (generated)
> `settings.yaml` (static). Regenerating never discards a human decision (`config.py` docstring).

**Where results go:**
- `out/upstream-mapping.csv` and `out/upstream-resolutions.json` (`services/mapping_store.py`), read by the API instead of resolving again;
- per-release reports from `apm resolve-release`.

```mermaid
sequenceDiagram
  participant E as Engineer (CLI or dashboard)
  participant D as Discovery (gitmodules, catalog)
  participant R as Resolver (strategies)
  participant A as Debian archive and salsa
  participant G as Git (fork and candidate upstream)
  participant M as Mapping store (out/)
  E->>D: apm discover / resolve-release --release bookworm
  D->>G: read arrcus_rel .gitmodules on aminor
  D-->>M: packages.yaml
  loop each package
    R->>A: Sources, DEP-12 metadata, watch, Homepage
    R->>R: candidates (curated first), ref selection
    R->>G: ref exists? git merge-base fork vs upstream
    alt shared history
      R-->>M: VERIFIED with evidence
    else no shared history
      R->>G: content match against upstream tags
      R-->>M: NEEDS_REVIEW until a person approves the content base
    end
  end
  E->>M: dashboard reads the mapping (GET /upstream/{package})
```

Status: **Implemented and working.** Tests: `test_release_resolution.py`, `test_upstream_service_mapping.py`, `test_ancestry_selection.py`, `test_forge.py`, `test_watch.py`, `test_series_refs.py`, `test_kernel_and_classify.py`, `test_mapping_store.py`, `test_evidence_units.py`.

## 3. Version information

| Where | How | Code |
|---|---|---|
| Debian package version | From the archive's `Sources` index for the release suites | `debian/sources_index.py`, `debian/deb822.py` |
| Track kernel version | Parsed from the `Makefile` (`VERSION`, `PATCHLEVEL`, `SUBLEVEL`) at the protected tip (current) and the upstream tip (target) | `automation/providers/git.py` `_version` |
| Track package version | First line of `debian/changelog` | same |
| Fallback | `current_version` / `target_version` from `config/tracks.yaml`, shown as "from config" | `automation/service.py` `track_view` |

The package workflow does not compare version strings. It compares **commit graphs** (see [06](06-patch-and-cve-analysis.md)).

## 4. Upstream commit discovery per track (track layer)

```mermaid
sequenceDiagram
  participant U as Engineer
  participant API as API
  participant W as Worker
  participant G as Git provider (worker clone)
  participant AN as Analyzer
  participant DB as SQLite
  U->>API: POST /automation/tracks/rt3/discover
  API->>DB: run QUEUED (or return the one already queued)
  W->>DB: lease track:rt3, run RUNNING
  loop each component (kernel, packages)
    W->>G: fetch refs/heads/RT3 -> refs/apm/origin, refs/heads/linux-6.1.y -> refs/apm/upstream
    G-->>W: commits upstream ^protected (oldest first, capped), total count, files per commit
    G-->>W: patch-id equivalence and "commit X upstream" / "cherry picked from" references
    W->>AN: analyze each commit
    W->>DB: INSERT OR IGNORE updates (track, component, sha)
  end
  W->>DB: run SUCCEEDED with counts, track state (tips, versions, missing count)
```

| Behaviour | Detail | Status |
|---|---|---|
| Range | `refs/apm/upstream ^refs/apm/origin`, no merges, oldest first | Implemented, not fully verified |
| Cap | `monitoring.max_commits_per_run` (default 2000). The total is counted and the run records `truncated` | Implemented, not fully verified |
| No duplicate rows | Unique `(track_id, component, sha)`; a rerun counts these rows as `known` | Implemented, not fully verified (test `test_rediscovery_never_duplicates_updates_or_batches`) |
| History | Each update keeps `discovered_run_id`, `discovered_at`, `position`; each run keeps its counts | Implemented, not fully verified |
| Newly backported | A known update that has since reached the protected branch becomes `DUPLICATE` on the next run | Implemented, not fully verified |
| Manual trigger | `POST /automation/tracks/{id}/discover` queues a run | Implemented, not fully verified |
| Scheduled runs | `monitoring.interval_minutes`; the worker runs a due track | Present in code; **out of scope** for this design |

"Not fully verified" means: tested only against the sandbox's local repositories
(`automation/sandbox.py`: a mini `linux-6.1.y` from 6.1.55 to 6.1.57, an Arrcus fork with RT3
and ST7, and one package), never against the real kernel.

## Unsupported or unresolved cases

| Case | What happens |
|---|---|
| No upstream candidate | `NO_UPSTREAM` / `NEEDS_REVIEW` with a `ReviewReason` (`NO_CANDIDATE`, `NO_SHARED_HISTORY`, `CURATED_CONFLICT`, `INVALID_REF`, …) |
| Fork imported without history | Content match proposed; needs `approve-content-base` by a named person |
| Arrcus-native or vendor package | `not_applicable`; not compared |
| A repository that can't be reached | `REPOSITORY_UNAVAILABLE` / `ARCOS_UNREACHABLE`; nothing is inferred |
| Track repository can't be reached (git disabled or no access) | The discovery run is `FAILED` with the reason; scheduled runs are skipped while git is disabled |

## Limitations and dependencies

- **External access.** All discovery needs read access to the private Arrcus repositories. It is **Blocked** today.
- **Kernel scale.** RT3 is about 27,000 commits behind. Discovery stores at most `max_commits_per_run` per run, oldest first. The time and memory needed at that size are **Unconfirmed**.
- **Fetch prune issue (package workflow).** `GitWorkspace.fetch` uses short refspecs. On a host with `git config fetch.prune true`, every second fetch deletes `refs/apm/<name>`. The track layer avoids this with fully-qualified refs (`providers/git.py` `_qualified`). The package workflow does not; Docker hosts are not affected.
