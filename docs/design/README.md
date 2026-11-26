# APM application design: README

Technical design of the application side of the **ARCoS Linux Update Verification Platform (APM)**,
written for an architecture review by Yogendra Pal and Kuldeep Singh. Author: Somil Rathore.
Date: 23 November 2026.

Every statement in these documents comes from the repository's code, configuration and tests,
from a test run on 23 November 2026, or from the earlier read-only investigation. Anything that
could not be verified is marked **Unconfirmed**.

## Executive summary

APM helps Linux engineers keep ARCoS kernels and Debian packages current with upstream fixes for
each release track. It has two layers that share one backend, one dashboard and one CLI:

- **Package workflow (deployed, working).** For one package at a time it:
  - discovers packages from the `arrcus_rel` manifest (Debian Bookworm and Trixie);
  - proves the real upstream with git history;
  - lists the upstream commits the ARCoS fork is missing, recognising fixes already present under another hash (patch-id);
  - rates each one from evidence (CVE, `Cc: stable`, `Fixes:`, Debian and OSV data);
  - previews a cherry-pick safely;
  - pushes only **new** branches, and only from the one permitted host.
- **Release-track layer (new, local, not yet committed).** It handles **RT3 and ST7**
  independently:
  - discovers upstream commits per track;
  - analyses them and detects duplicates;
  - groups them into batches that wait for human approval;
  - prepares a dedicated `apm/<track>/...` working branch and parks conflicting commits;
  - records every decision.

  It works end to end on a local sandbox of real git repositories. The real RT3/ST7 branches cannot be reached today: GitHub access was lost around 2026-11-12.

Out of scope for this design: Jenkins, automated builds and SIT, scheduled runs, CI/CD
orchestration and notifications. Where the code already contains mock-only scaffolding for them,
the documents say so and treat it as a future integration.

**Start with [DESIGN_REVIEW.md](DESIGN_REVIEW.md).**

## Status labels used throughout

| Label | Meaning |
|---|---|
| **Implemented and working** | Code exists, automated tests pass (run 2026-11-23). For the package workflow it was also used against the real Arrcus repositories before access was lost |
| **Implemented, not fully verified** | Code exists and is tested only against local fixtures or fakes, never against the real Arrcus systems |
| **Partially implemented** | Some of the described behaviour exists; the gap is stated |
| **Planned, not implemented** | Designed or recommended; no code |
| **Blocked** | Needs external access or a decision before it can be built or verified |

## Documents

| # | Document | What it answers |
|---|---|---|
| - | [DESIGN_REVIEW.md](DESIGN_REVIEW.md) | The short version for reviewers, with decisions and review questions |
| - | [ARCHITECTURE.md](ARCHITECTURE.md) | All architecture diagrams in one place |
| 01 | [Project overview](01-project-overview.md) | Problem, objectives, benefits, scope |
| 02 | [System architecture](02-system-architecture.md) | Components and data flow |
| 03 | [Frontend architecture](03-frontend-architecture.md) | Dashboard sections, routing, API calls, states |
| 04 | [Backend architecture](04-backend-architecture.md) | Modules and every API endpoint |
| 05 | [Update discovery](05-update-discovery.md) | Packages, upstream resolution, track discovery |
| 06 | [Patch and CVE analysis](06-patch-and-cve-analysis.md) | Comparison, patch-id, CVE, `Fixes:`, `Cc: stable`, priority |
| 07 | [RT3 / ST7 track management](07-rt3-st7-track-management.md) | Track config, isolation, protected branches |
| 08 | [Approval workflow](08-approval-workflow.md) | Approval types, owners, states, audit |
| 09 | [Git and cherry-pick management](09-git-cherry-pick-management.md) | Branches, preview, cherry-pick, conflicts, recovery |
| 10 | [Data model and state](10-data-model-and-state-management.md) | Files in `out/`, the SQLite schema |
| 11 | [CLI and user workflows](11-cli-and-user-workflows.md) | Every `apm` command; the intended engineer workflow |
| 12 | [Security and reliability](12-security-and-reliability.md) | Auth, secrets, branch safety, risks |
| 13 | [Deployment architecture](13-deployment-architecture.md) | Docker, ports, health, the VM |
| 14 | [Testing strategy](14-testing-strategy.md) | Test inventory, results, gaps |
| 15 | [End-to-end workflows](15-end-to-end-workflows.md) | Scenarios A–G step by step |
| 16 | [Implementation status and roadmap](16-implementation-status-and-roadmap.md) | Feature matrix, phases 1–4 |
| 17 | [Limitations and open questions](17-limitations-and-open-questions.md) | Known defects, dependencies, decisions |

## Relationship to other documents in the repository

| Folder | Content |
|---|---|
| `docs/*.md` | Operating guides for the package workflow (deployment, CLI, API, troubleshooting) |
| `docs/automation-platform/` | A broader document set for the release-track layer, including the out-of-scope build/test/PR stages. An independent verification of that set (2026-11-23) found corrections needed; see [17](17-limitations-and-open-questions.md#corrections-needed-in-docsautomation-platform) |
| `docs/design/` (this folder) | The application-side design for review |
