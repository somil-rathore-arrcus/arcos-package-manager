# 02 · System architecture

## Components

```mermaid
flowchart TB
  user["Engineer / approver"]
  subgraph client["Client"]
    ui["React dashboard (Vite build, served by the backend)"]
    cli["apm CLI (python -m apm)"]
  end
  subgraph backend["FastAPI backend - one process (src/apm/api)"]
    routes["Routes: validate, record intent, map errors"]
    container["Service container (services/container.py)"]
    auto["Automation service (automation/service.py)"]
  end
  subgraph services["Application services"]
    disc["Update discovery: gitmodules, catalog, DiscoveryService"]
    repo["Upstream repository manager: resolver, strategies, ancestry, content base"]
    pa["Patch analysis: comparison_service, patch_id_service"]
    cve["CVE / criticality: criticality_service, security_service (OSV, Debian)"]
    dup["Duplicate detection: patch-id, references, unique keys"]
    track["RT3/ST7 track manager: tracks.py, orchestrator.py"]
    appr["Approval manager: approvals.py, auth.py, v1 approvals.py"]
    gitops["Git operations manager: gitio/workspace.py, providers/git.py, patch_service"]
    rep["Logging and reporting: report.py, publishing_report.py, logs/audit tables"]
  end
  worker["Background worker (automation/worker.py)"]
  files[("out/: catalogue, mapping, comparisons, approvals, ledgers, reports")]
  sqlite[("SQLite state.db: tracks, updates, batches, approvals, audit, logs")]
  gitrepos[("Git repositories: Arrcus forks, upstream projects, linux-stable")]
  ext[("Debian archive, salsa.debian.org, OSV.dev")]

  user --> ui & cli
  ui -->|"fetch /api/... JSON"| routes
  routes --> container & auto
  cli --> container & auto
  container --> disc & repo & pa & cve & gitops & rep
  auto --> disc & pa & cve & dup & track & appr & gitops & rep
  worker --> auto
  disc & repo & pa & gitops --> gitrepos
  repo & cve --> ext
  container --> files
  auto --> sqlite
```

## Component responsibilities

| Component | Responsibility | Code | Status |
|---|---|---|---|
| React dashboard | Package workflow page, plus nine track sections | `frontend/src/` | Implemented and working (track sections: not fully verified on real data) |
| CLI | Package workflow commands and `apm automation …` | `src/apm/cli.py`, `src/apm/automation/cli.py` | Implemented and working |
| API routes | Input validation, calling services, error-to-HTTP mapping | `src/apm/api/routes/*.py`, `api/errors.py` | Implemented and working |
| Service container | Builds the package-workflow object graph once (CLI, API and tests share it) | `src/apm/services/container.py` | Implemented and working |
| Automation service | Builds the track-layer object graph from `config/tracks.yaml`; read models; human actions with role checks | `src/apm/automation/service.py` | Implemented, not fully verified |
| Update discovery | Packages from `arrcus_rel` `.gitmodules`; commits per track | `discovery/gitmodules.py`, `discovery/catalog.py`, `automation/discovery.py` | Working (packages) / not fully verified (tracks) |
| Upstream repository manager | Finds and proves each package's upstream (DEP-12, watch file, homepage, curated overrides, kernel series, content match) | `resolve.py`, `upstream/strategies.py`, `gitio/ancestry.py`, `services/content_base_service.py`, `services/upstream_service.py` | Implemented and working |
| Patch analysis | Missing, ARCoS-only and already-backported commits | `services/comparison_service.py`, `services/backport_service.py` | Implemented and working |
| CVE / criticality | Evidence-only rating; Debian security patches; OSV | `services/criticality_service.py`, `services/security_service.py`, `automation/analysis.py` | Implemented and working |
| Duplicate detection | Patch-id equivalence; upstream references; unique DB keys | `services/patch_id_service.py`, `automation/analysis.py`, `automation/store.py` | Implemented and working (package) / not fully verified (tracks) |
| Track manager | Track config and validation; batch state machine | `automation/tracks.py`, `automation/orchestrator.py` | Implemented, not fully verified |
| Approval manager | Track approvals (six types); v1 content-base approvals | `automation/approvals.py`, `automation/auth.py`, `services/approvals.py` | Implemented, not fully verified (track) / working (v1) |
| Git operations manager | Fetch, compare, patch-id, preview, cherry-pick, push (gated) | `gitio/workspace.py`, `gitio/transport.py`, `services/patch_service.py`, `automation/providers/git.py` | Implemented and working (v1) / not fully verified (track) |
| Logging and reporting | Mapping workbook, publishing report, logs and audit tables | `report.py`, `publishing_report.py`, `automation/store.py` | Implemented and working |
| Background worker | Runs track discovery and advances batches, with per-track locks | `automation/worker.py` | Implemented, not fully verified |

## Frontend-to-backend communication

- **One origin.** The backend serves the built dashboard at `/` and the API at `/api`
  (`api/main.py` `_serve_frontend`), so there is no CORS in normal use. In development, Vite proxies
  `/api` to the backend (`frontend/vite.config.ts`).
- **One client.** Every call goes through `request()` in `frontend/src/services/api.ts`. It applies
  a timeout per call (30 s quick, 20 min slow), decodes the backend's `{code, message, detail}`
  errors into an `ApiError`, and adds headers:
  - `Authorization: Bearer` when the deployment's API token is set;
  - `X-APM-User` (dev mode) or `X-APM-Token` (tokens mode) for the track layer.
- **Reads are open; writes are protected:**
  - package-workflow writes need `APM_API_TOKEN` when it is configured;
  - track-layer writes need an identity with the right role.

## Internal backend interactions

### Package workflow: synchronous

A request such as `POST /api/comparison` runs the comparison inside the request:
- it fetches both sides into a cached workspace;
- the client allows up to 20 minutes.

This is how the deployed version works today.

### Track layer: asynchronous by design

- **The API records intent.** It queues a discovery run, records a decision, or creates a batch, then returns.
- **The worker does the git work** on its next tick, holding a per-track lease in SQLite. It runs either as a separate process (`apm automation worker`) or, in development only, as a thread in the API (`APM_AUTOMATION_EMBEDDED_WORKER=1`).

Known exceptions to this rule are listed in [17](17-limitations-and-open-questions.md):
- `retry` at the build stage triggers the builder in the request;
- `rollback` resets the working branch in the request.

```mermaid
sequenceDiagram
  participant U as Dashboard
  participant A as API
  participant S as SQLite
  participant W as Worker
  participant G as Git
  U->>A: POST /api/automation/approvals/{id}/approve
  A->>S: store decision + audit
  A-->>U: 200 APPROVED
  W->>S: acquire lease track:rt3
  W->>S: read batch, see approval
  W->>G: create apm/rt3/linux/batch-0001, cherry-pick
  W->>S: per-commit results, stage status, logs
  U->>A: GET /api/automation/batches/{id}
  A->>S: read
  A-->>U: stages, items, conflicts
```

## Technology summary

| Layer | Technology | Evidence |
|---|---|---|
| Frontend | React 18, TypeScript 5, Vite 5, vitest + Testing Library. No router or state library: a 50-line hash router and hooks | `frontend/package.json`, `frontend/src/automation/router.tsx` |
| Backend | Python, FastAPI, Pydantic v2, uvicorn | `requirements.txt`, `constraints.txt` |
| Git | The `git` CLI, run through subprocess, locally or over SSH (no GitPython) | `src/apm/gitio/transport.py` |
| Persistence | YAML/JSON/CSV/XLSX files (package workflow); SQLite in WAL mode (track layer) | `services/*_store.py`, `automation/store.py` |
| Runtime | Docker: `python:3.12-slim-bookworm`, read-only root filesystem, a single uvicorn process | `Dockerfile`, `docker-compose.yml` |
