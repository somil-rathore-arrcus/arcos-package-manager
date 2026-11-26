# 17 · Local setup and execution

Everything below runs on one laptop, offline: local git repositories, mock Jenkins, mock tests, mock
PRs, mock notifications. Nothing reaches GitHub, Jenkins, Slack or email.

## Prerequisites

| Need | Check |
|---|---|
| Python venv with the project requirements | `.venv/bin/python -c "import fastapi, pydantic, yaml"` (created by `scripts/setup-venv.sh`) |
| git | `git --version` |
| Node + `frontend/node_modules` for the dashboard | `scripts/dev-frontend.sh` runs `npm install` if missing |

The code runs on Python 3.9 (this Mac) and 3.12 (Docker image).

## 1. Start the API and the worker on the sandbox

```bash
scripts/automation-dev.sh            # API + embedded worker on http://127.0.0.1:8000
scripts/automation-dev.sh --reset    # rebuild the sandbox repositories first
```

What the script does (`scripts/automation-dev.sh`):

1. `python -m apm automation sandbox --dir out/automation/sandbox` — builds the fixture repositories
   and `out/automation/sandbox/tracks.sandbox.yaml` (only once unless `--reset`).
2. Exports `APM_AUTOMATION_CONFIG`, `APM_AUTOMATION_DB=out/automation/sandbox/state.db`,
   `APM_AUTOMATION_WORKSPACE=out/automation/sandbox/workspace`, `APM_AUTOMATION_AUTH=dev`,
   `APM_AUTOMATION_EMBEDDED_WORKER=1`, and unsets `APM_ALLOW_PUSH` and `APM_AUTOMATION_ALLOW_PR_CREATE`.
3. Starts uvicorn on `127.0.0.1:8000` (`APM_HOST` / `APM_PORT` override).

The embedded worker starts on the first `/api/automation` request and ticks every 2 seconds.

## 2. Start the dashboard

```bash
scripts/dev-frontend.sh              # http://localhost:5173, proxies /api to 127.0.0.1:8000
```

(Or build it once with `scripts/build-frontend.sh` and open http://127.0.0.1:8000/.)

## 3. Dev identities (sandbox only)

Pick one in the dashboard's **Act as** selector (sent as `X-APM-User`; **claimed, not verified**):

| Identity | Role | Owner of |
|---|---|---|
| `operator@example.invalid` | operator | creates batches, retries, rolls back, cancels, queues discovery |
| `rt3-approver@example.invalid` | approver | RT3 approvals, owner review, merge record |
| `st7-approver@example.invalid` | approver | ST7 approvals, owner review, merge record |
| `qa@example.invalid` | qa | QA decisions on both tracks |
| `viewer@example.invalid` | viewer | read only |

## 4. Demo script: the full RT3 / ST7 lifecycle

Mock builds take 8 seconds. Views refresh every 5 seconds. Button and page names below are the
dashboard's own labels (checked against `frontend/src/automation/`, 2026-11-23).

**Start**
1. Overview: the worker shows as running; both tracks show discovered updates. The first tick ran
   discovery for RT3 (kernel 6.1.55 and the `iproute2` package) and ST7 (kernel 6.1.56).
2. Discovery: filter by track and priority. Point out: CVE-2026-31001/31002 as CRITICAL; the
   Documentation and amdgpu commits as NOT_RELEVANT; the CVE revert as NEEDS_REVIEW; on ST7 the tcp fix
   is DUPLICATE (patch-id, already present); on RT3 the mm fix is DUPLICATE (REFERENCED).
3. Batches were auto-proposed: RT3 linux (5 commits), RT3 iproute2 (1), ST7 linux (4). They wait at
   SELECTION_APPROVAL.

**RT3 (security mode, conflict parked)**
4. As `rt3-approver`: Approval Center → approve UPDATE_SELECTION for RT3 linux (with a comment), then
   the CHERRY_PICK request that follows.
5. Pipeline (RT3): BRANCH_PREP creates `apm/rt3/linux/batch-0001`; CHERRY_PICK ends
   `PASSED_WITH_WARNINGS`: 4 applied, `net: bridge: fix FDB ageing overflow` **parked** with a conflict in
   `net/bridge/br_fdb.c`. A `cherry_pick_conflict` notification appears in Logs & Audit.
6. Build & Test: the mock `RT3_ARCOS_BUILDER` build runs then succeeds; build/package/kernel validation
   pass; unit and integration (simulated) pass.
7. The batch shows WAITING_QA. As `rt3-approver`, try to approve the QA request: refused (no qa role).
   As `qa`: **QA passed** on the Pipeline page (or approve QA_ACCEPTANCE in the Approval Center).
8. Pull Requests: the PREVIEW body has `Problem Description :`, `Root Cause :`, `Fix Details :`, the 4
   commits, both CVEs, the parked conflict, build, tests and QA. As `rt3-approver`: approve
   PR_READINESS in the Approval Center. The mock provider "opens" `MOCK-<id>`.
9. As `rt3-approver`: **Owners approve** on the Pull Requests page. Approve the MERGE request (a comment is required).
   The batch is MERGE_APPROVED — **not merged**.
10. As `rt3-approver`: **Record merged** (optionally a merge SHA). The batch is MERGED and its updates
    show MERGED. The sandbox fork's `RT3` branch was never changed.

**ST7 (catch-up mode, build failure, retry, optional test warning)**
11. As `st7-approver`: approve UPDATE_SELECTION and CHERRY_PICK for ST7. All 4 commits apply,
    including `Linux 6.1.57`.
12. The first mock `ST7_ARCOS_BUILDER` build **fails** (COMPILE_ERROR in `net/bridge/br_fdb.c`).
    TESTING, QA and PR_PREPARATION show BLOCKED; a `build_failed` notification is recorded; the log
    viewer shows the error line.
13. As `operator`: **Retry failed stage** on the Pipeline page. Attempt 2 succeeds.
14. Tests: `sanity_tests` (optional) **fails** in simulation; TESTING is `PASSED_WITH_WARNINGS`, the
    kernel validation shows 6.1.57. QA, PR readiness, review, merge approval and record as in steps
    7–10, using `st7-approver`.

**Other things to show**
- Configuration page: integration flags (all mock/off), env-var names only, TODO values.
- Logs & Audit: every approval with who and when; worker heartbeat.
- Rollback or cancel on a fresh batch (operator).

## CLI

```bash
scripts/apm automation sandbox [--dir D] [--reset]   # build fixture repos + sandbox config
scripts/apm automation worker [--once] [--interval S] # the worker (JSON logs); --once = one tick
scripts/apm automation status                         # overview as JSON
scripts/apm automation check-config                   # validate config, list TODO values
echo "<token>" | scripts/apm automation hash-token    # SHA-256 for the tokens file
```

`scripts/apm` uses the project venv; `PYTHONPATH=src .venv/bin/python -m apm automation ...` is the
same. Without `APM_AUTOMATION_CONFIG` these commands read `config/tracks.yaml` (git disabled).

## Separate worker process instead of the embedded one

```bash
export APM_AUTOMATION_CONFIG=out/automation/sandbox/tracks.sandbox.yaml
export APM_AUTOMATION_DB=out/automation/sandbox/state.db
export APM_AUTOMATION_WORKSPACE=out/automation/sandbox/workspace
export APM_AUTOMATION_AUTH=dev
scripts/dev-backend.sh &                 # API on :8000, no worker
scripts/apm automation worker --interval 3
```

## Tests

```bash
.venv/bin/python -m pytest tests/test_automation_*.py -q -p no:cacheprovider
.venv/bin/python -m pytest -q -p no:cacheprovider          # everything (several minutes)
cd frontend && npx tsc --noEmit && npx vitest run
```

Each automation test builds or reuses a sandbox in pytest's temp dir and its own state database; no
network is used. Results are in [19-IMPLEMENTATION-STATUS-AND-GAPS.md](19-IMPLEMENTATION-STATUS-AND-GAPS.md).

## Docker (not run in this work)

```bash
docker compose -f docker-compose.yml -f docker-compose.worker.yml up -d --build
docker build --target test .        # the test stage now includes the automation tests
```

Status: Implemented, not externally verified.

## Reset

```bash
rm -rf out/automation/sandbox       # repos, workspace and state.db; rebuilt on next start
```

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `AUTOMATION_UNAVAILABLE` (503) | Config could not load: run `scripts/apm automation check-config` |
| Writes return `AUTH_REQUIRED` | No identity chosen, or tokens mode without `X-APM-Token` |
| Writes return `API_TOKEN_REQUIRED` in dev mode | `APM_API_TOKEN` is set in `.env`; enter it in the dashboard |
| Nothing moves after an approval | Worker not running: check `GET /api/automation/worker` |
| Discovery FAILED "git integration is disabled" | You are on `config/tracks.yaml`; use the sandbox config |
