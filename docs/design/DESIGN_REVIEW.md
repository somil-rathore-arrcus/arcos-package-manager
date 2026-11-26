# Design review: ARCoS Linux Update Verification Platform (APM), application side

| | |
|---|---|
| Author | Somil Rathore |
| Reviewers | Kuldeep Singh (manager), Yogendra Pal (architecture) |
| Date | 23 November 2026 |
| Code reviewed | APM repository: `feature/delivery-hardening` at `6a1d45d` (deployed application), plus the uncommitted release-track work on local branch `feature/automation-platform` |
| Scope | Application and framework side only. Jenkins, automated builds and SIT, scheduled runs, CI/CD orchestration and notifications are **out of scope** and appear only as future integrations |

## 1. Objective

Linux engineers at Arrcus must keep the ARCoS kernel and Debian packages up to date with upstream fixes for each release track (RT3, ST7). Today this is manual. An engineer must:
- find what upstream changed;
- decide which changes matter (security, stability);
- check whether each fix is already in the tree under a different commit hash;
- apply fixes without touching the release branch.

APM gives one place to do these steps with evidence, and keeps every decision with a human.

APM does **not** guarantee that a fix is correct or that a release is secure. It collects and presents evidence, prepares changes safely, and records who decided what.

## 2. What exists today (two layers)

| Layer | What it does | State | Status |
|---|---|---|---|
| **Package workflow** (v1, deployed) | For one package at a time, it finds the real upstream from Debian metadata and proves it with `git merge-base`. It then compares the ARCoS fork with upstream, marks commits already present by patch-id, rates criticality from evidence, previews a cherry-pick in a throwaway workspace, and pushes a **new** branch only when the host and token allow it. It also publishes `debian/upstream.md`. | Files in `out/` | Working. Used against real Arrcus repositories until GitHub access was lost (about 2026-11-12) |
| **Release-track layer** (new, local) | Handles RT3 and ST7 as configured tracks. It discovers upstream commits per track, analyses them (CVE, `Cc: stable`, `Fixes:`, patch-id duplicates), groups them into batches that wait for human approval, cherry-picks onto a dedicated `apm/<track>/...` working branch, and records conflicts, history and audit. | SQLite | Working on a local sandbox of real git repositories. Never run against the real RT3/ST7 branches (access is blocked). Uncommitted |

Both layers share one FastAPI backend, one React dashboard and one CLI (`apm`).

## 3. High-level architecture

```mermaid
flowchart LR
  eng["Engineer"] --> ui["React dashboard"]
  eng --> cli["apm CLI"]
  ui -->|"HTTPS JSON /api"| api["FastAPI backend"]
  cli --> svc
  api --> svc["Application services"]
  subgraph svc_group["Backend services"]
    svc --> disc["Discovery: manifest, packages, tracks"]
    svc --> res["Upstream resolution and repository manager"]
    svc --> ana["Patch, CVE and duplicate analysis"]
    svc --> trk["RT3 / ST7 track manager"]
    svc --> appr["Approval manager"]
    svc --> gitm["Git operations manager"]
  end
  gitm --> git[("Git: Arrcus forks, upstream repos")]
  res --> deb[("Debian archive, salsa, OSV")]
  svc --> files[("out/ files: mapping, comparisons, ledgers")]
  svc --> db[("SQLite: tracks, updates, batches, approvals, audit")]
  wk["Background worker"] --> trk
  wk --> gitm
```

The API validates requests and records intent. Git-heavy work for the track layer runs in a background worker, so an HTTP request never waits for a cherry-pick. Details: [ARCHITECTURE.md](ARCHITECTURE.md).

## 4. Responsibilities

| Part | Responsibility | Where |
|---|---|---|
| Frontend | Package workflow page; track sections (Overview, Tracks, Discovery, Approvals, Pipeline, Logs and Audit, Configuration); identity selection; confirmation dialogs | `frontend/src/` ([03](03-frontend-architecture.md)) |
| Backend API | 25 package-workflow operations and 41 track endpoints; validation; error codes; write protection | `src/apm/api/` ([04](04-backend-architecture.md)) |
| Core modules | Discovery, resolution, comparison, patch-id, criticality, preview and cherry-pick, upstream.md publishing, tracks, approvals, state | `src/apm/services/`, `src/apm/automation/` |
| Persistence | Files in `out/` (package workflow); SQLite (track layer) | [10](10-data-model-and-state-management.md) |

## 5. RT3 / ST7 handling

- **Tracks are configuration.** `config/tracks.yaml` defines each track's protected branch, upstream branch, working-branch pattern, owners and policy ([07](07-rt3-st7-track-management.md)).
- **Separation is enforced in code:**
  - A track's protected branch may not live under `apm/`.
  - Two tracks may not share a protected branch.
  - An update belongs to one track and is never in two open batches.
  - A batch cannot mix tracks.
- **Protected branches are never written.** Only `apm/` branches are created. Pushing is off by default.
- **Unconfirmed values are marked `TODO` in the config** and listed by `apm automation check-config`: ST7's branch name, the owners, the target versions and the Jira key.

## 6. Workflows (current behaviour)

| Step | Package workflow (v1) | Release-track layer |
|---|---|---|
| Discover | Packages from the `arrcus_rel` manifest; upstream resolution per package | Upstream commits the protected branch lacks, per track |
| Analyse | Missing / already backported (patch-id) / ARCoS-only; criticality from evidence | The same rules reused, plus relevance paths, a priority and a duplicate status per commit |
| Approve | Content-base approvals, per-commit overrides, API token for writes | Six approval types, owner lists, no self-approval, audit trail |
| Prepare | Preview in a throwaway clone, then cherry-pick to a new `upstream/<pkg>/<ts>` branch | Cherry-pick onto `apm/<track>/<component>/batch-NNNN` from the protected tip |
| Conflicts | Preview stops at the first conflict and reports it | A conflicting commit is parked (or the batch stops, if configured); files are recorded |
| Status | Comparison snapshots, publishing report | Batch stages, history, logs, audit |

## 7. Implementation status (summary)

| Area | Status |
|---|---|
| Package discovery, resolution (Bookworm, Trixie), comparison, patch-id, criticality, preview, push-only cherry-pick, upstream.md publishing | Working |
| Track configuration, discovery, analysis, duplicate detection, approvals, working-branch cherry-pick, recovery, rollback, SQLite state, dashboard | Working on the local sandbox. Not verified on real RT3/ST7 |
| Discovery against the real kernel (`linux-6.1.y` vs RT3 or ST7) | Blocked by GitHub access |
| Build, test, QA, PR and notification stages in the track layer | Present as **mock-only scaffolding**. Out of scope for this design (see §9) |
| SSO / real user identity | Planned. Today: a local "dev" mode or hashed personal tokens |

Tests executed on 2026-11-23 (Mac, Python 3.9):

| Suite | Result |
|---|---|
| Backend | 960 passed, 1 skipped (853 package-workflow tests + 107 track-layer tests) |
| Frontend | 81 passed |

Not run:
- the Docker test stage;
- Python 3.12;
- the real repositories.

Details: [14](14-testing-strategy.md) and [16](16-implementation-status-and-roadmap.md).

## 8. Remaining work (application side)

1. **Fix the known defects** found in verification ([17](17-limitations-and-open-questions.md)):
   - a rollback can reuse results recorded for the old branch head;
   - an approval request can be created for a later gate out of order;
   - two operations (retry at build, rollback) do repository or builder work inside the HTTP request;
   - an unknown track in `POST /batches` returns 500.
2. **Let the track pipeline stop after cherry-pick.** The phase-1 deliverable is "working branch prepared, reviewed". There is no configuration switch for this yet.
3. **CLI for tracks:** `apm automation discover|status|prepare --track` do not exist yet. The dashboard and API do the same work today.
4. **Real identity** (SSO or GitHub-team-backed tokens) before any shared use.
5. **Run discovery against the real kernel** once access returns; measure scale (RT3 is about 27,000 commits behind `linux-6.1.y`).

## 9. Risks and blockers

| Risk / blocker | Effect | Needs |
|---|---|---|
| GitHub access to private Arrcus repositories lost (about 2026-11-12) | Neither layer can read the real forks | A bot identity with read access (write only to `apm/*` if approved) |
| ST7 branch name, owners and target versions unconfirmed | Track config has TODOs | The Linux team |
| Commit messages rarely name CVEs (71 of about 27,000 RT3-gap commits) | Security ranking from messages alone under-reports | A kernel CVE data source (planned) |
| Comparison caps (500 commits; patch-id 2,000/5,000) were designed for packages | Kernel-scale comparisons are truncated, with a warning | A design decision ([06](06-patch-and-cve-analysis.md)) |
| Track layer includes out-of-scope build/test/PR stages (mock) | Could mislead if left on | A decision (Q1 below) |
| Dev-mode identities are claimed, not verified | Unsafe on a shared host | Real authentication before deployment |

## 10. Decisions required

| # | Decision | Recommendation |
|---|---|---|
| D1 | Phase-1 endpoint of the track workflow | Stop after working-branch preparation and human review. Keep build/test/PR stages disabled |
| D2 | RT3 policy: security fixes only, or stable catch-up; ST7 policy | RT3 security, ST7 catch-up (proposal) |
| D3 | Who approves selections and working branches per track | Named RT3/ST7 owners in config |
| D4 | Identity for repository access | A dedicated bot account, not a person's key |
| D5 | Keep both layers in one application, or split | One application, shared services (current) |

## Review Questions for Yogendra Pal

1. **Module boundaries.** The release-track layer (`src/apm/automation/`) reuses package-workflow services (criticality, patch-id, git workspace) but keeps its own SQLite state, while the package workflow keeps files in `out/`. Should the package workflow move onto the same persistence, or stay file-based?
2. **Scope boundary.** Is "selection approved → working branch prepared → conflicts reported → human review" the right phase-1 end state? Should the batch state machine expose a configurable final stage, rather than the current fixed list?
3. **Worker model.** Track work runs in a separate worker process (or a thread in development) with per-track leases in SQLite. Is a single-host SQLite design acceptable for phase 1, and what scale (users, tracks, commits) should it be designed for?
4. **RT3 / ST7 modelling.** A track is a set of components (kernel, packages), each with one protected and one upstream branch. Is one batch per track and component the right unit, or should a batch span the kernel and its packages?
5. **Approval ownership.** Who should own the approval types (selection, cherry-pick, merge) per track? Should approvals stay per batch or move to per commit?
6. **Duplicate detection.** Patch-id plus "commit X upstream" / "cherry picked from" references. Is that sufficient for the Linux team, or is subject plus `Fixes:` matching also expected?
7. **Kernel scale.** Should discovery work on stable *releases* (tags) rather than individual commits for catch-up tracks?
8. **Security model.** Personal tokens (hashed) vs SSO in front of the API. Which identity source should the application integrate with?
9. **Interfaces.** Should engineers primarily use the dashboard or the CLI? The CLI for tracks is not built yet.
10. **Out-of-scope scaffolding.** Keep the mock build/test/PR adapters in the codebase, disabled, or remove them until phase 2?

## Documents

[README](README.md) · [ARCHITECTURE](ARCHITECTURE.md) · [01 Overview](01-project-overview.md) · [02 System](02-system-architecture.md) · [03 Frontend](03-frontend-architecture.md) · [04 Backend](04-backend-architecture.md) · [05 Discovery](05-update-discovery.md) · [06 Patch and CVE](06-patch-and-cve-analysis.md) · [07 RT3/ST7](07-rt3-st7-track-management.md) · [08 Approvals](08-approval-workflow.md) · [09 Git](09-git-cherry-pick-management.md) · [10 Data](10-data-model-and-state-management.md) · [11 CLI](11-cli-and-user-workflows.md) · [12 Security](12-security-and-reliability.md) · [13 Deployment](13-deployment-architecture.md) · [14 Testing](14-testing-strategy.md) · [15 Workflows](15-end-to-end-workflows.md) · [16 Status and roadmap](16-implementation-status-and-roadmap.md) · [17 Limitations](17-limitations-and-open-questions.md)
