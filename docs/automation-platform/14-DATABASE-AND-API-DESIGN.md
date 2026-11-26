# 14 · Database and API design

## Why SQLite

v1 has no database: JSON/YAML files under `out/`. A pipeline needs transactions, unique keys that stop
double-processing, and history that survives a crash. One host and a low write rate make SQLite in WAL
mode enough. All access goes through `StateStore` (`src/apm/automation/store.py`), so a server database
(Postgres) can replace it later without touching callers. Status: Implemented and tested.

| Setting | Value |
|---|---|
| File | `APM_AUTOMATION_DB` (default `out/automation/state.db`; `/var/lib/apm-state/state.db` in the worker overlay) |
| Mode | WAL, `foreign_keys=ON`, `busy_timeout=30000`, file mode 0600 |
| Concurrency | One process-wide re-entrant lock; writes in `BEGIN IMMEDIATE` transactions |
| Migrations | `schema_version` row; a database newer than the code is refused (`test_a_newer_schema_is_refused`) |
| Conventions | UTC ISO-8601 timestamps; a column `x_json` is returned decoded as `x`; logs and audit redacted on write |

## Tables (16 plus `schema_version`)

| Table | Key columns | Purpose |
|---|---|---|
| `tracks` | `id` PK, `name`, `config_hash`, `paused`, `last_discovery_at`, `next_discovery_at`, `state_json`, `synced_at` | Runtime state per track (tips, live versions, missing count) |
| `runs` | `id`, `track_id`, `kind`, `status`, `trigger`, `requested_by`, `batch_id`, `created_at`, `started_at`, `finished_at`, `summary_json`, `error` | Discovery runs (QUEUED → RUNNING → SUCCEEDED/FAILED) |
| `updates` | `id`, `track_id`, `component`, `sha`, `short_sha`, `subject`, `body`, `author`, `authored_at`, `repository`, `source_branch`, `position`, `kind`, `stable_version`, `patch_id`, `cves_json`, `fixes_json`, `cc_stable`, `criticality`, `priority`, `evidence_json`, `relevance`, `relevance_reason`, `duplicate_status`, `duplicate_of`, `status`, `status_reason`, `approval_status`, `files_json`, `batch_id`, `discovered_run_id`, `discovered_at`, `updated_at`; **UNIQUE (track_id, component, sha)** | Every discovered commit, once per track |
| `batches` | `id`, `track_id`, `component`, `number`, `title`, `status`, `current_stage`, `working_branch`, `protected_branch`, `repository`, `base_sha`, `head_sha`, `checkpoint_sha`, `created_by`, `created_at`, `updated_at`, `cancel_requested`, `error`; **UNIQUE (track_id, number)** | One working branch and one PR |
| `batch_items` | PK (`batch_id`, `update_id`), `position`, `pick_result`, `picked_sha`, `conflict_files_json`, `error`, `attempted_at` | Per-commit cherry-pick result |
| `stage_runs` | `id`, `batch_id`, `stage`, `attempt`, `status`, `started_at`, `finished_at`, `heartbeat_at`, `summary`, `failure_reason`, `owner`, `details_json`; **UNIQUE (batch_id, stage, attempt)** | Pipeline stage history |
| `approvals` | `id`, `track_id`, `batch_id`, `type`, `state`, `requested_action`, `risk`, `requested_by`, `requested_at`, `decided_by`, `decided_at`, `comment`, `details_json` | Human gates |
| `builds` | `id`, `batch_id`, `track_id`, `attempt`, `provider`, `job`, `branch`, `params_json`, `external_id`, `build_number`, `url`, `status`, `queued_at`, `started_at`, `finished_at`, `duration_seconds`, `log_excerpt`, `artifacts_json`, `metadata_json`, `failure_reason`, `failure_category`, `poll_errors`; **UNIQUE (batch_id, attempt)** | Build executions |
| `test_results` | `id`, `batch_id`, `track_id`, `build_id`, `stage`, `attempt`, `required`, `runner`, `status`, `started_at`, `finished_at`, `summary`, `failure_reason`, `logs`, `owner`, `passed`, `failed`, `skipped`, `external_url`, `recorded_by`, `state_json`; **UNIQUE (batch_id, stage, attempt)** | Test and QA results |
| `pull_requests` | `id`, `batch_id` **UNIQUE**, `track_id`, `provider`, `status`, `title`, `body`, `base`, `head`, `repository`, `payload_json`, `external_number`, `url`, `compare_url`, `review_status`, `created_at`, `updated_at` | Consolidated PR record |
| `notifications` | `id`, `event`, `track_id`, `batch_id`, `channel`, `target`, `subject`, `message`, `status`, `error`, `dedupe_key`, `created_at`; **UNIQUE (channel, dedupe_key)** | Outbox and history |
| `logs` | `id`, `ts`, `level`, `track_id`, `batch_id`, `run_id`, `stage`, `message`, `data_json` | Structured, redacted pipeline logs |
| `audit` | `id`, `ts`, `actor`, `action`, `track_id`, `batch_id`, `subject_type`, `subject_id`, `details_json` | Who did what |
| `locks` | `name` PK, `holder`, `acquired_at`, `expires_at` | Lease locks (`track:<id>`) |
| `idempotency` | `key` PK, `scope`, `result_json`, `created_at` | `Idempotency-Key` results |
| `workers` | `id` PK, `host`, `pid`, `started_at`, `heartbeat_at`, `state` | Worker heartbeat |

```mermaid
erDiagram
  TRACKS ||--o{ RUNS : "has"
  TRACKS ||--o{ UPDATES : "discovers"
  TRACKS ||--o{ BATCHES : "owns"
  RUNS ||--o{ UPDATES : "first found"
  BATCHES ||--o{ BATCH_ITEMS : "contains"
  UPDATES ||--o| BATCH_ITEMS : "selected as"
  BATCHES ||--o{ STAGE_RUNS : "records"
  BATCHES ||--o{ APPROVALS : "gated by"
  BATCHES ||--o{ BUILDS : "built by"
  BUILDS ||--o{ TEST_RESULTS : "tested in"
  BATCHES ||--o| PULL_REQUESTS : "proposed as"
  BATCHES ||--o{ NOTIFICATIONS : "announced by"
  BATCHES ||--o{ LOGS : "logs"
  BATCHES ||--o{ AUDIT : "audited in"
```

(Relations are by id columns; SQLite foreign-key constraints are not declared.)

## API conventions

- Prefix `/api/automation`, tag `automation`, same app and port as v1 (`src/apm/api/main.py`).
- Reads (GET) need no identity, like v1. Every POST needs an automation identity (`X-APM-Token`, or
  `X-APM-User` in dev mode) with the right role; in dev mode a configured `APM_API_TOKEN` is also
  required as `Authorization: Bearer`.
- Requests are strict pydantic models (unknown fields → 422), in `src/apm/api/automation_schemas.py`.
- Errors: `{"code", "message", "detail"}` with codes `INVALID_REQUEST` (400), `AUTH_REQUIRED` (401),
  `FORBIDDEN` (403), `NOT_FOUND` (404), `CONFLICT` (409), `AUTOMATION_UNAVAILABLE` (503 when the
  automation config cannot load — v1 endpoints keep working). v1's `API_TOKEN_REQUIRED` (401) also
  applies in dev mode.
- POSTs never do pipeline work; they record intent for the worker.
- `POST /batches` honours an `Idempotency-Key` header.
- Existing v1 endpoints are unchanged; `POST /api/pull-requests` still refuses (403).

## API contract (41 routes)

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/me` | — | Caller's identity, roles, auth mode |
| GET | `/identities` | — | Dev mode only: identities the dashboard may act as |
| GET | `/config` | — | Safe configuration view; env-var **names** only, never values |
| GET | `/worker` | — | Worker heartbeat (running / last seen) |
| GET | `/overview` | — | Executive overview counters and per-track summary |
| GET | `/tracks` | — | All track views |
| GET | `/tracks/{track_id}` | — | One track: versions, branches, latest run/batch, build/test/QA/PR, TODOs |
| GET | `/tracks/{track_id}/pipeline` | — | Stage view of the latest batch plus monitoring |
| POST | `/tracks/{track_id}/discover` | operator | Queue a discovery run (202) |
| POST | `/tracks/{track_id}/pause` | operator | Pause schedule and proposals |
| POST | `/tracks/{track_id}/resume` | operator | Resume |
| GET | `/updates?track&priority&cve&repository&status&q&component&limit` | — | Discovered updates with filters |
| GET | `/updates/{update_id}` | — | One update |
| POST | `/updates/{update_id}/review` | operator | Re-classify (CANDIDATE / NOT_RELEVANT / NEEDS_REVIEW / DISCOVERED) with a reason |
| GET | `/batches?track&status` | — | Batches |
| POST | `/batches` | operator | Create a batch from update ids (201) |
| GET | `/batches/{batch_id}` | — | Batch detail: items, stages, approvals, builds, tests, PR, readiness, logs |
| GET | `/batches/{batch_id}/pipeline` | — | Stage view and readiness checks |
| POST | `/batches/{batch_id}/cancel` | operator | Request cancellation |
| POST | `/batches/{batch_id}/retry` | operator | Retry the failed stage (new attempt) |
| POST | `/batches/{batch_id}/rollback` | operator | Reset the `apm/` branch to base and restart |
| POST | `/batches/{batch_id}/skip-conflicts` | operator | Stop mode: set conflicting commits aside and continue |
| POST | `/batches/{batch_id}/review` | track approver | Record owner review (APPROVED / CHANGES_REQUESTED) |
| POST | `/batches/{batch_id}/merged` | track approver | Record that a person merged (after MERGE approval) |
| POST | `/batches/{batch_id}/qa` | track QA owner | Decide the open QA_ACCEPTANCE (PASSED / FAILED) |
| GET | `/approvals?state&track&type` | — | Approvals with batch summary |
| GET | `/approvals/{approval_id}` | — | One approval |
| POST | `/approvals` | operator | Request an approval for a batch gate |
| POST | `/approvals/{approval_id}/approve` | track approver / QA owner | Approve (comment required for MERGE) |
| POST | `/approvals/{approval_id}/reject` | track approver / QA owner | Reject (comment required) |
| GET | `/runs?track` | — | Discovery runs |
| GET | `/runs/{run_id}` | — | One run |
| GET | `/builds?track` | — | Builds with their test rows |
| GET | `/builds/{build_id}/log` | — | Redacted log, artifacts, diagnosis lines |
| GET | `/tests/{test_id}` | — | One test result |
| GET | `/pull-requests?track` | — | PR records with payload |
| GET | `/pull-requests/{pr_id}` | — | One PR record |
| GET | `/notifications?track` | — | Notification history |
| GET | `/logs?track&batch_id&level&run_id&limit` | — | Structured logs |
| GET | `/audit?track&actor_name&limit` | — | Audit trail |
| GET | `/stages` | — | Stage names in order |

All routes: Implemented and tested at least through the service layer; the HTTP-level tests in
`tests/test_automation_api.py` (14 tests) cover reads, filters, role and identity refusals,
idempotency, validation, the approval flow, the QA endpoint, queued discovery, config redaction,
dev-mode API token, the 503 path, the v1 PR refusal and OpenAPI listing; pause/resume and
`/tests/{id}` are covered over HTTP in `tests/test_automation_recovery.py`.

## Example: create a batch

```http
POST /api/automation/batches
X-APM-User: operator@example.invalid
Idempotency-Key: 2026w48-rt3-1
Content-Type: application/json

{"track": "rt3", "component": "linux", "update_ids": [3, 4, 7]}
```

Response 201: the batch (`status: QUEUED`, `current_stage: SELECTION_APPROVAL`,
`working_branch: apm/rt3/linux/batch-0001`). The worker opens the UPDATE_SELECTION request on its next
tick.
