# APM architecture and end-to-end flow

The single reference for how the ARCoS Package Manager (APM) is built and how
work flows through it. Every statement was checked against the code and a test
run (960 backend and 87 frontend tests passing, 2026-11-27). Where something is
a mock, disabled or untested against the real system, this document says so.

## 1. What APM is

One application with two functional modules behind one dashboard:

| Module | Purpose | Driven by |
|---|---|---|
| **Package Manager** | Compare an ARCoS package fork with its proven upstream, rate the missing commits, preview and push patch branches, generate `debian/upstream.md` | A person, one package at a time |
| **Automation (RT3/ST7)** | Watch the upstream kernel branch for each release track, analyse new commits, batch them, run them through approval, cherry-pick, build, test and hand a PR link to a person | A background worker plus human approvals |

Hard rule across both: **the tool never opens, submits or merges a pull
request.** It pushes branches (only where allowed) and gives a person a
Compare link.

## 2. Runtime view

```
 Browser ──► one React app (hash routes, one shell)
               │  /api/...
               ▼
 FastAPI process (uvicorn)  ── serves frontend/dist at "/" and the API at "/api"
   ├─ Package Manager routes  ──► src/apm/services/*  ──► git over SSH, GitHub (read-only),
   │                                                       files in out/ (YAML, CSV, JSON)
   └─ Automation routes (/api/automation) ──► src/apm/automation/*
                                               │  SQLite (WAL) state.db
                                               ▼
 Worker (embedded thread, or `apm automation worker` / docker "worker")
        discovery, batch stages, build polling, notifications
```

- **One backend process** serves both the API and the built dashboard
  (`src/apm/api/main.py`: routers registered first, then the static catch-all).
- **Ports:** local dev backend 8000 (`scripts/automation-dev.sh`), Vite 5173
  (`scripts/dev-frontend.sh`, proxies `/api`), Docker 8080.
- **Docker:** a Node stage runs `npm run build` (type-check included) and the
  runtime image serves the result. `docker-compose.worker.yml` adds a separate
  worker and a named volume for the automation database.

## 3. Frontend

One React application, one hash router (`frontend/src/automation/router.tsx`),
one shell (`frontend/src/layout/AppShell.tsx`):

- **Header:** title, one identity/token control, worker status.
- **Sidebar:** Overview · Package Manager → Packages · Automation → Tracks,
  Discovery, Approvals, Pipeline, Builds & Tests, Pull Requests, Logs & Audit ·
  System → Configuration.
- **Overview** (`pages/OverviewPage.tsx`): a Package Manager summary (releases,
  mapped packages, mapping statuses from `/api/health`) above the automation
  overview (pipeline health, approvals, QA, PRs, tracks, integrations).
- Pages never recompute data; each calls its own API.
- Credentials: the automation identity (dev `X-APM-User` or personal
  `X-APM-Token`) is entered in the header; the original API token
  (`APM_API_TOKEN`) is still requested inline on a 401. Both stay in the
  browser tab's session storage only.

## 4. Package Manager flow

1. **Select** a Debian release (Bookworm/Trixie), a package and the ARCoS branch.
2. **Resolve upstream** (`services/upstream_service.py`): from the release
   manifest and a mapping, proven with git history (Auto), or typed (Manual).
3. **Compare** (`comparison_service.py`): missing, present, backported
   (matched by patch-id) and ARCoS-specific commits.
4. **Rate** (`criticality_service.py`, `security_service.py`): CVE ids,
   `Cc: stable`, `Fixes:`, Debian and OSV evidence.
5. **Preview / apply** (`patch_service.py`): safe cherry-pick preview; pushes
   only new branches, only when `APM_ALLOW_PUSH` is set on that machine.
6. **Publish `debian/upstream.md`** (`upstream_md_publisher.py`): dry run, then
   push-only from the reviewed plan; the publishing ledger prevents duplicates.

Storage is files under `out/` (`packages.yaml`, `approvals.yaml`, upstream
mapping CSV/JSON, publish ledger). No SQLite is used here.

## 5. Automation flow (RT3 / ST7)

Tracks live in `config/tracks.yaml` (per-track repository, protected branch,
upstream branch, versions, policy, owners, build job). Discovery runs
(Monitoring, Analysis) are per track and independent of batches. Each batch then
moves through fixed stages (`automation/enums.py`, `BATCH_STAGES`):

`SELECTION_APPROVAL → BRANCH_PREP → CHERRY_PICK → BUILD → TESTING → QA →
PR_PREPARATION → OWNER_REVIEW → MERGE`

| Stage | What happens | Code |
|---|---|---|
| Monitoring | Read upstream commits the protected branch cannot reach; record each (track, component, sha) once | `discovery.py` |
| Analysis | Priority, CVE, relevance filter, duplicate detection; reuses v1 `CriticalityService` | `analysis.py` |
| Selection approval | An operator groups updates into a batch; an approver approves | `approvals.py` |
| Branch prep, cherry-pick | Working branch `apm/<track>/…` from the protected tip; conflicting commits are parked | `providers/git.py`, `orchestrator.py` |
| Build | Start and poll a builder job; collect artifacts and diagnosis | `builds.py`, `providers/builders.py` |
| Testing / QA | Run test providers, then a QA approval | `testing.py`, `providers/test_runners.py` |
| PR preparation | Build the PR body and readiness checks; a person opens the PR | `pull_requests.py`, `readiness.py` |
| Owner review, merge | Recorded by people (`/review`, `/merged`) | `service.py` |

Approvals (`ApprovalType`): UPDATE_SELECTION, CHERRY_PICK, BUILD,
QA_ACCEPTANCE, PR_READINESS, MERGE. Self-approval is off by default; MERGE
approval cannot be disabled. Batch statuses include WAITING_APPROVAL, RUNNING,
WAITING_QA, BLOCKED, FAILED, READY_FOR_REVIEW, IN_REVIEW, MERGED, CANCELLED.

**State:** SQLite WAL (`automation/store.py`), default
`out/automation/state.db` (`APM_AUTOMATION_DB`). Tables: runs, updates, batches,
batch_items, stage_runs, approvals, builds, test_results, pull_requests,
notifications, logs, audit, locks, workers, idempotency, tracks. One shared
connection guarded by an RLock; a lease lock stops two workers acting at once.

**Identity (`automation/auth.py`):** `APM_AUTOMATION_AUTH=tokens` (default,
SHA-256-hashed personal tokens from `APM_AUTOMATION_TOKENS_FILE`, no SSO) or
`dev` (claimed `X-APM-User`, local only). Roles: viewer, operator, approver, qa;
per-track owners decide who may approve.

**API:** `/api/automation/*` — me, identities, config, worker, overview,
tracks, updates, batches, approvals, runs, builds, tests, pull-requests,
notifications, logs, audit. CLI: `apm automation worker | sandbox | status |
check-config | hash-token`.

## 6. What is real and what is not

| Capability | Status |
|---|---|
| Package comparison, rating, patch preview, `upstream.md` publishing | **Real**, in production use |
| Approval workflow, stage machine, audit, roles, SQLite state | **Real**, tested |
| Upstream discovery and cherry-pick | Real git code, exercised only on **sandbox fixture repos**; default config has git `disabled` |
| CVE / patch analysis | v1 heuristics on commit text and advisories; no live CVE feed verified |
| Jenkins builds | `JenkinsBuilder` written; default **mock**; URL is a `TODO`; never run against a real Jenkins |
| Tests / SIT | Builtin, Jenkins-job and mock runners; default **mock**; SIT unverified |
| PR creation | GitHub provider exists but `enabled: false`; default **mock**; policy is a person opens PRs |
| Slack / email | Written, **disabled**, never run against a real endpoint |
| Git push (automation) | Needs the config flag **and** `APM_ALLOW_PUSH`; off everywhere now |
| Track config | RT3/ST7 still contain `TODO` values (targets, owners, Jenkins branch, Jira key) |

The dashboard's Overview and Configuration pages show each integration's actual
state (mock / disabled / local).

## 7. Run and verify

```bash
# development: backend (+ embedded worker, sandbox, all mocks) and frontend
scripts/automation-dev.sh --reset
scripts/dev-frontend.sh            # http://localhost:5173/#/

# single port: build, then the backend serves the UI
(cd frontend && npm run build)     # http://127.0.0.1:8000/#/

# Docker (port 8080, with the worker)
docker compose -f docker-compose.yml -f docker-compose.worker.yml up -d --build

# tests (do not run them while the dev server is up)
PYTHONPATH=src ./.venv/bin/python -m pytest tests -q
(cd frontend && npx vitest run && npx tsc --noEmit)
```

## 8. Known gaps

- Real Jenkins/SIT, GitHub PR, Slack and email providers are untested live.
- Real-repository discovery and cherry-pick are untested on `Arrcus/linux`.
- Two credentials remain (API token and automation identity).
- The dev server on :8000 hung twice during this work; cause not proven. If it
  recurs run it with `PYTHONFAULTHANDLER=1` and `kill -ABRT <pid>`.
- The local venv is Python 3.9; the Docker image uses 3.12.
- Discovery reads the same oldest-first window each run (no cursor) — see
  `docs/project-doc/APM_Project_Document.md`.

## 9. Where to read more

`docs/README.md` indexes the operational pages (deployment, configuration,
authentication, API, CLI, testing, troubleshooting). `docs/automation-platform/`
holds the detailed release-track design, and `docs/project-doc/` the
review-ready project document.
