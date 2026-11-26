# 05 · Upstream monitoring and update discovery

## What it does

For each enabled track, on a schedule or on request, the worker:

1. fetches the track's protected branch and the upstream branch into the track's own clone;
2. lists the upstream commits the protected branch cannot reach (`refs/apm/upstream ^refs/apm/origin`,
   no merges, oldest first);
3. computes patch-ids for both sides (v1 `PatchIdService`) and reads the protected branch's messages
   for references to upstream commits;
4. analyses each commit ([06-SECURITY-AND-PATCH-ANALYSIS.md](06-SECURITY-AND-PATCH-ANALYSIS.md));
5. stores each commit **once** per (track, component, sha) and keeps the history;
6. notifies on new CRITICAL updates;
7. proposes a batch if the policy allows (proposing is not approving).

Code: `DiscoveryService` (`src/apm/automation/discovery.py`), `LocalGitProvider.discover`
(`src/apm/automation/providers/git.py:175`), `Worker._track` (`src/apm/automation/worker.py:89`).

## Triggers and interval

| Trigger | How | Status |
|---|---|---|
| Schedule | `monitoring.interval_minutes` per track (360 in `config/tracks.yaml`, 60 in the sandbox); `tracks.next_discovery_at` decides when | Implemented and tested |
| Manual | `POST /api/automation/tracks/{id}/discover` (operator) → a QUEUED run; returns the existing run if one is queued or running | Implemented and tested |
| Paused track | `POST /tracks/{id}/pause` stops scheduled runs and proposals | Implemented and tested |
| Git disabled | Scheduled runs are skipped; a manual run fails with a clear reason | Implemented and tested |

## Discovery run record

```mermaid
sequenceDiagram
  participant API
  participant DB as runs table
  participant W as Worker
  participant G as LocalGitProvider
  API->>DB: insert run QUEUED (requested_by)
  W->>DB: RUNNING, started_at
  W->>G: discover(track, component, max_commits_per_run)
  G-->>W: range, commits, patch-ids, references, versions
  W->>DB: insert_ignore updates, track state (tips, versions, missing count)
  W->>DB: SUCCEEDED with per-component counts, next_discovery_at
```

Per-component summary stored on the run: `read`, `total_missing`, `truncated`, `new`, `known`,
`candidates`, `duplicates`, `critical`.

## Scale for the real kernel

| Fact | Value | Source |
|---|---|---|
| RT3 commits behind 6.1.192 | 27,015 | investigation, `findings/rt3-st7.md` |
| ST7 commits behind 6.1.192 | 9,187 | same |
| Commits read per run | `max_commits_per_run` (2,000 shipped) — oldest first, so the next run continues | `discovery.py`, `git.py` `_commits` |
| patch-id cap in the provider | 5,000 per side, 20,000 total (`PatchIdService(limit=5000, max_total_commits=20000)`) | `git.py:140` |

When the cap is hit, the run says so (`truncated: true`, `patch_id_note`) rather than pretending to be
complete. Whether a full RT3 read fits in time on the VM is **Unconfirmed** (no real-kernel run was
possible: GitHub access is blocked).

## Fetch details and the `fetch.prune` fix

- Fetches are full (not blobless): cherry-picks need blobs.
- The provider fetches **fully-qualified** sources (`refs/heads/RT3:refs/apm/origin`). With a short
  source and a global `fetch.prune=true`, git deleted `refs/apm/origin` on every second fetch. Found on
  this Mac during the work; fixed in `_qualified()` (`providers/git.py:322`). v1's own fetch still uses
  short names (documented in [01-CURRENT-ARCHITECTURE.md](01-CURRENT-ARCHITECTURE.md)).

## Versions

The current and target versions shown on the dashboard come from the repository when git is enabled:
`Makefile` `VERSION.PATCHLEVEL.SUBLEVEL` for the kernel, the first `debian/changelog` entry for packages
(`git.py` `_version`). Otherwise the documented value from config is shown, labelled `config`.

## Package updates

A track can follow packages as extra `components` (kind `package`). The sandbox's RT3 follows
`iproute2` alongside the kernel; the same discovery, analysis and batch flow applies, one batch per
component. Status: Implemented and tested in the sandbox. Which packages RT3/ST7 should follow is
**Proposed** (not configured in `config/tracks.yaml`). v1's per-package comparison is unchanged.

## Local mock upstream

`apm automation sandbox` builds real git repositories under `out/automation/sandbox/`
(`src/apm/automation/sandbox.py`): `linux-stable.git` (6.1.55 → 6.1.57 with 11 commits after
6.1.55), `arrcus-linux.git` (RT3 on 6.1.55, ST7 on 6.1.56, each with ARCoS commits), `iproute2.git`
and `arrcus-iproute2.git`. Every analysis outcome appears at least once. Status: Mocked (fixture data),
exercising the real code path.

## Not built

| Item | Status |
|---|---|
| CVE feed (kernel CNA / OSV) mapping CVEs to fixing commits that do not mention the CVE | Proposed |
| Cron-style schedules (e.g. "Sunday 21:00") instead of an interval | Proposed |
| Reading upstream tags/releases instead of a branch | Proposed |
