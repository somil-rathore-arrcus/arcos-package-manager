# 01 · Current architecture (APM v1, before the automation work)

Written 2026-11-23 for the manager and the Linux team.
This describes APM as it was at commit `6a1d45d` (branch `feature/delivery-hardening`), before the
automation platform was added. The automation work keeps all of this and adds to it
([02-TARGET-ARCHITECTURE.md](02-TARGET-ARCHITECTURE.md)).

## In one paragraph

APM v1 is a **manual, person-driven tool**. A person picks a package and a Debian release on the
dashboard. APM finds the package's verified upstream, compares the ARCoS fork with it, shows the
upstream commits ARCoS does not have, marks the security-relevant ones, and can preview a
cherry-pick. A real write only ever creates a **new branch**; it never opens or merges a pull request.
There is no database, no scheduler and no background worker.

## Layers

| Layer | What it does | Where |
|---|---|---|
| Dashboard | One React page (`DashboardPage`) | `frontend/src/pages/DashboardPage.tsx` |
| API | FastAPI routes; validate input and call a service; no git in routes | `src/apm/api/main.py`, `src/apm/api/routes/*.py` |
| Services | Upstream resolution, comparison, patch-id, criticality, patch preview, upstream.md publishing | `src/apm/services/*.py` |
| Git / Debian / upstream helpers | `GitWorkspace` (subprocess git), Debian metadata, forge detection | `src/apm/gitio/`, `src/apm/debian/`, `src/apm/upstream/` |
| Transport | Run git locally or over SSH on a bridge host | `src/apm/gitio/transport.py` |
| Storage | JSON/YAML files under `out/`, git clones under the workspace dir, HTTP cache | `out/`, `APM_WORKSPACE_DIR`, `APM_CACHE_DIR` |
| CLI | `apm discover`, `resolve`, `compare`, `doctor`, `publish-upstream-md`, … (9 commands) | `src/apm/cli.py` |
| Deployment | One Docker container, read-only root FS, port 8080 | `Dockerfile`, `docker-compose.yml` |

```mermaid
flowchart TB
  user["Engineer in a browser"] --> ui["React dashboard (one page)"]
  ui -->|"/api, same origin"| api["FastAPI routes"]
  api --> svc["Services: upstream, comparison, patch-id, criticality, patches, upstream.md"]
  svc --> ws["GitWorkspace (subprocess git)"]
  ws --> tr["Transport: local git or SSH bridge"]
  tr --> gh[("GitHub Arrcus forks (private)")]
  tr --> up[("Public upstreams")]
  svc --> out[("out/: mapping, reports, approvals.yaml, ledgers")]
  cli["apm CLI"] --> svc
```

## Features that the automation reuses

| v1 feature | Code | How the automation uses it | Status |
|---|---|---|---|
| Criticality from evidence (CVE, advisory, `Cc: stable`, `Fixes:`, revert rule) | `src/apm/services/criticality_service.py` | Called unchanged by `UpdateAnalyzer` | Implemented and tested |
| patch-id equivalence (same diff, different SHA) | `src/apm/services/patch_id_service.py` | Called unchanged by `LocalGitProvider.discover` | Implemented and tested |
| `GitWorkspace` fetch / log / patch-id / cherry-pick / push-commit | `src/apm/gitio/workspace.py` | Wrapped by `LocalGitProvider` | Implemented and tested |
| Compare link without a token | `src/apm/services/github_service.py` (`pull_request_link`, `repo_slug`) | Used to build the PR compare URL | Implemented and tested |
| Push gate `APM_ALLOW_PUSH` | `src/apm/config.py` (`Environment.allow_push`) | Also required for the automation to push | Implemented, not externally verified |
| Deployment API token `APM_API_TOKEN` | `src/apm/api/deps.py` (`require_write_access`) | Also required for automation writes in dev mode | Implemented and tested |
| "Never open a PR" rule | `src/apm/api/routes/patches.py` (`POST /pull-requests` refuses) | Kept; automation PR creation is off by default | Implemented and tested |

## What v1 did not have (and why it mattered)

| Missing in v1 | Consequence for automation |
|---|---|
| Database | No transactions, no unique keys to stop double-processing, no history after a crash |
| Scheduler / worker | Nothing runs unless a person clicks; long work would sit inside HTTP requests |
| Locks | Two operations on the same clone could collide |
| Release tracks | RT3 / ST7 were not modelled; `config/settings.yaml` knows Debian releases, not trains |
| Build / test / QA / notification integration | No code at all |
| Kernel scale | Comparison caps at 500 commits and patch-id at 2,000 (`comparison_service.py:159-167`, `patch_id_service.py:40-49`); RT3 is 27,015 commits behind 6.1.192 |

## Baseline test results (before any change)

Run locally on the Mac on 2026-11-23, Python 3.9 venv, at `6a1d45d`:

| Suite | Result |
|---|---|
| Backend `pytest` | **853 passed, 1 skipped, 0 failed** (216 s) |
| Frontend `tsc --noEmit` | clean |
| Frontend `vitest run` | **60 / 60 passed** (2 files) |

The earlier VM run on 2026-11-17 (55 failures) used a different environment; on a clean local run the
code itself passes. Final results after the automation work are in
[19-IMPLEMENTATION-STATUS-AND-GAPS.md](19-IMPLEMENTATION-STATUS-AND-GAPS.md).

## Known latent v1 issue found during this work

On a host whose global git config has `fetch.prune=true`, `GitWorkspace.fetch` (v1) can delete its own
`refs/apm/<name>` ref on every second fetch into the same workspace. Cause: the refspec source is a short
branch name (`+RT3:refs/apm/origin`), which prune does not match against the remote's
`refs/heads/RT3`. This Mac has `fetch.prune=true`. The new automation provider avoids it by fetching
fully-qualified names (`_qualified()` in `src/apm/automation/providers/git.py`). **v1's own fetch was
not changed** (out of scope); it is listed as a known issue in doc 19.

## External state at the time of writing

| Item | State |
|---|---|
| GitHub access to private Arrcus repos from the VM | **Blocked by external access**: key authenticates but every private repo returns "Repository not found" since ~2026-11-12 |
| Jenkins | Anonymous read only; no service account for APM |
| Slack / SMTP | No integration, no credentials |
