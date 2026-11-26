# 02 · Target architecture (as implemented)

This is the architecture that now exists in the code on branch `feature/automation-platform`
(local, not pushed). Everything runs offline with mock integrations; real integrations are present as
adapters and are **off by default**. Statuses use the six labels defined in
[19-IMPLEMENTATION-STATUS-AND-GAPS.md](19-IMPLEMENTATION-STATUS-AND-GAPS.md).

## Main architecture diagram (section 20, updated to match the code)

```mermaid
flowchart TB
  up[("Upstream repos: linux-stable linux-6.1.y, package upstreams")]
  fork[("ARCoS forks: Arrcus/linux RT3 and ST7, package forks")]
  subgraph worker["Worker process (apm automation worker)"]
    disc["DiscoveryService + LocalGitProvider.discover"]
    ana["UpdateAnalyzer: CriticalityService + PatchIdService (v1 reuse)"]
    orch["Orchestrator: one state machine per batch"]
    subgraph rt3["RT3 track (own lock, own batches)"]
      a1["ApprovalEngine gates"]
      c1["Cherry-pick on apm/rt3/... (LocalGitProvider)"]
    end
    subgraph st7["ST7 track (own lock, own batches)"]
      a2["ApprovalEngine gates"]
      c2["Cherry-pick on apm/st7/... (LocalGitProvider)"]
    end
    build["BuildService: SitBuilder mapping + JenkinsBuilder or MockBuilder"]
    tests["TestOrchestrator: builtin, mock, jenkins runners"]
    qa["QA stage: QA_ACCEPTANCE approval by a QA owner"]
    prm["PullRequestManager: payload + Mock or GitHub provider (disabled)"]
  end
  review["Owner review (recorded by an owner)"]
  merge["MERGE approval (always required)"]
  human["A person merges on GitHub and records it"]

  up --> disc
  fork --> disc
  disc --> ana --> orch
  orch --> a1 --> c1
  orch --> a2 --> c2
  c1 --> build
  c2 --> build
  build --> tests --> qa --> prm --> review --> merge --> human

  subgraph cross["Cross-cutting"]
    store[("StateStore: SQLite WAL")]
    sched["Worker: per-track lease locks, schedule, recovery"]
    notify["NotificationService: mock, Slack, email"]
    audit["Audit trail + structured logs (redacted)"]
    apiui["FastAPI /api/automation + React dashboard"]
    claude["Claude skill apm-log-analyst (read-only)"]
  end
  orch -.-> store
  orch -.-> notify
  orch -.-> audit
  apiui -.->|"reads, records intent"| store
  claude -.->|"SQLite mode=ro or GET only"| store
```

## Components

| Component | Responsibility | Code | Status |
|---|---|---|---|
| Track config | RT3/ST7 (and later trains) as YAML; validation; TODO tracking | `src/apm/automation/tracks.py`, `config/tracks.yaml` | Implemented and tested |
| State store | SQLite (WAL), 16 tables plus `schema_version`, JSON columns, locks, idempotency | `src/apm/automation/store.py` | Implemented and tested |
| Git provider | Fetch, discovery range, patch-id, cherry-pick, `apm/` guard, push gate | `src/apm/automation/providers/git.py` | Implemented and tested (local repos); Blocked by external access for Arrcus repos |
| Discovery | Queue/schedule runs, analyse and store each commit once | `src/apm/automation/discovery.py` | Implemented and tested |
| Analysis | Priority, relevance, duplicates, status | `src/apm/automation/analysis.py` | Implemented and tested |
| Approval engine | Requests, decisions, owner checks, no self-approval, audit | `src/apm/automation/approvals.py` | Implemented and tested |
| Orchestrator | Per-batch state machine, retry, rollback, cancel, conflicts | `src/apm/automation/orchestrator.py` | Implemented and tested |
| Build service | Trigger once, poll by stored id, timeout, auto-retry infra failures | `src/apm/automation/builds.py`, `build_results.py` | Implemented and tested |
| Jenkins adapter | REST trigger/poll/log/artifacts/cancel, crumb, retries | `src/apm/automation/providers/builders.py` | Implemented, not externally verified |
| Mock builder | Wall-clock builds with scripted outcomes | same file | Mocked |
| SIT mapping | Track build policy → job + exact parameters, TODO refusal | `src/apm/automation/providers/sit.py` | Implemented and tested |
| Test orchestration | Ordered stages, required vs optional, BLOCKED propagation | `src/apm/automation/testing.py`, `providers/test_runners.py` | Implemented and tested (mock runners) |
| Readiness gate | The rule nothing bypasses | `src/apm/automation/readiness.py` | Implemented and tested |
| PR manager | Consolidated payload (Arrcus 3 sections), lifecycle | `src/apm/automation/pull_requests.py`, `providers/pr.py` | Implemented and tested (mock); GitHub adapter Implemented, not externally verified |
| Notifications | Events → mock/Slack/email, dedupe, redaction | `src/apm/automation/notifications.py`, `providers/notify.py` | Mock: Implemented and tested; Slack/email: Implemented, not externally verified |
| Auth | `dev` (claimed identity) or `tokens` (hashed personal tokens), roles, track owners | `src/apm/automation/auth.py` | Implemented and tested — **not production SSO** |
| Worker | Tick loop, lease locks, recovery, embedded dev mode | `src/apm/automation/worker.py` | Implemented and tested |
| Service facade | Wiring, read models, human actions | `src/apm/automation/service.py` | Implemented and tested |
| API | 41 routes under `/api/automation` | `src/apm/api/routes/automation.py` | Implemented and tested |
| Dashboard | Sections A–I | `frontend/src/` (see [13-DASHBOARD-DESIGN.md](13-DASHBOARD-DESIGN.md)) | See doc 13 / 19 |
| Sandbox | Offline fixture repos + mock-only config | `src/apm/automation/sandbox.py` | Implemented and tested |
| Claude skill | Read-only evidence collector + answer format | `.claude/skills/apm-log-analyst/` | Implemented and tested (collector) |

## Separation of API and worker

- The API **records intent** only: queue a discovery run, store an approval decision, set
  `cancel_requested`, create a batch row. It never runs git, Jenkins or tests inside a request.
- The worker does the work in small resumable steps (`Orchestrator.advance`), under a lease lock per
  track (`track:rt3`, `track:st7`) in the `locks` table (`store.py` `acquire_lock`).
- For local development only, `APM_AUTOMATION_EMBEDDED_WORKER=1` runs the same `Worker` in a daemon
  thread of the API process (`worker.start_embedded`). Same code, same locks.

## Deployment

```mermaid
flowchart LR
  browser["Browser"] -->|":8080"| app
  subgraph host["Docker host (docker compose)"]
    app["app: uvicorn API + dashboard (existing service)"]
    wk["worker: apm automation worker (same image, no ports)"]
    state[("volume apm-state: SQLite state.db")]
    out[("./out")]
    wsd[("workspace: git clones")]
    cfg[("./config read-only")]
  end
  app --> state
  wk --> state
  app --> out
  wk --> out
  wk --> wsd
  app --> cfg
  wk --> cfg
  wk -.->|"only if enabled"| ext[("GitHub, Jenkins, Slack, SMTP")]
```

- `docker-compose.yml` is **unchanged** (one service, `app`). The worker is an **opt-in overlay**:
  `docker compose -f docker-compose.yml -f docker-compose.worker.yml up -d`.
- The worker container is hardened like `app`: read-only root FS, `cap_drop: [ALL]`,
  `no-new-privileges`, no ports, config mounted read-only, SSH material read-only, secrets only from
  `.env` (`docker-compose.worker.yml`, checked by `tests/test_automation_deployment.py`).
- The Docker image build and the overlay were **not run** in this work (no Docker on the Mac;
  Docker changes on the VM are out of scope). Status: Implemented, not externally verified.

## Safety properties enforced in code

| Property | Where | Test |
|---|---|---|
| Only `apm/` branches are ever written | `providers/git.py` `_require_working`; `tracks.py` `_safety` validator | `test_automation_config.py`, `test_automation_pipeline.py::test_cherry_pick_applies_on_a_working_branch_and_parks_the_conflict` |
| Protected branch never written or pushed | same; push needs config flag **and** `APM_ALLOW_PUSH` | same pipeline test checks the fork's `RT3` tip is unchanged |
| No merge, ever | no merge method in any provider; MERGE approval only records intent | `test_merge_is_approved_by_a_human_and_never_performed_by_apm` |
| Not ready unless build/tests/QA passed | `readiness.py`, re-checked at approval time | `test_pr_readiness_cannot_be_approved_once_a_result_regresses` |
| Real integrations off by default | `config/tracks.yaml`, provider constructors refuse without config + env | `test_the_shipped_config_is_valid_and_reaches_nothing_real` |
