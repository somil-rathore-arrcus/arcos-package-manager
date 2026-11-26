# 10 · Data model and state management

APM keeps state in two ways:

- **The package workflow uses files.** These are human-readable, can be reviewed and diffed, and live in the writable `out/` folder.
- **The track layer uses SQLite.** It needs transactions, unique keys and crash-safe history.

## 1. Package workflow: files

| File | Content | Written by | Code |
|---|---|---|---|
| `config/settings.yaml` | Releases, manifest, archive mirrors, limits, patch validation commands | People (committed) | `config.py` |
| `config/overrides.yaml` | Curated upstreams, content bases (highest precedence) | People (committed) | `config.py` |
| `config/packages.yaml` → runtime `out/packages.yaml` (`APM_PACKAGES_FILE`) | The package catalogue from the manifest | `apm discover` | `discovery/catalog.py` |
| `out/upstream-mapping.csv`, `out/upstream-resolutions.json` | The mapping: upstream per package and release, with status and evidence | `apm resolve` / `resolve-release` | `services/mapping_store.py` |
| `out/comparisons/<release>/<package>.json` | Comparison snapshots (what was missing, at which commits) | Comparisons | `services/comparison_store.py` |
| `out/approvals.yaml` (`APM_APPROVALS_FILE`) | Content-base approvals with provenance (`verified_by`, tag, SHA, time) | `approve-content-base` | `services/approvals.py` |
| `out/upstream-md-plan-<release>.json` and the publishing ledgers (JSON + Markdown) | The reviewed plan; what each publish run did, per package | `generate-upstream-md`, `publish-upstream-md` | `generate_upstream_md.py`, `services/publish_ledger.py` |
| Reports (`.xlsx`, `.csv`, publishing report `.md`) | For people | Resolution and publishing runs | `report.py`, `publishing_report.py` |
| `APM_CACHE_DIR` (`http/`, `ancestry/`) | Downloaded archive/OSV data, ancestry results (with TTL) | Automatic | `cache.py`, `gitio/ancestry.py` |
| `APM_WORKSPACE_DIR` | Git workspaces (reused clones) | Automatic | `gitio/workspaces.py` |

Writes that matter (ledger, approvals, mapping) are written atomically: a temporary file, then a
rename. A ledger that cannot be read is never silently replaced (`publish_ledger.py`).

## 2. Track layer: SQLite

| Item | Value |
|---|---|
| File | `APM_AUTOMATION_DB`, default `out/automation/state.db` |
| Mode | WAL, `busy_timeout` 30 s, one connection per process guarded by a lock |
| Schema | `automation/store.py` `SCHEMA`; `schema_version` = 1. A newer schema is refused |
| Access | Only through `StateStore` (insert / insert-or-ignore / update / query, JSON columns `*_json`) |
| Relationships | By convention (ids). **No foreign-key constraints are declared** |
| Clones | `APM_AUTOMATION_WORKSPACE` (default `<workspace>/automation/<track>/<component>`) |

### Tables

| Table | Purpose | Key columns |
|---|---|---|
| `tracks` | Runtime state per track | `id` PK, `paused`, `last_discovery_at`, `next_discovery_at`, `state_json` (tips, versions, missing count) |
| `runs` | Discovery runs (history) | `id`, `track_id`, `kind`, `status` (QUEUED, RUNNING, SUCCEEDED, FAILED), `trigger`, `requested_by`, timestamps, `summary_json`, `error` |
| `updates` | One upstream commit for one track and component | **unique `(track_id, component, sha)`**, `subject`, `repository`, `source_branch`, `position`, `kind`, `patch_id`, `cves_json`, `fixes_json`, `cc_stable`, `priority`, `evidence_json`, `relevance`, `duplicate_status`, `duplicate_of`, `status`, `status_reason`, `approval_status`, `batch_id`, `discovered_run_id` |
| `batches` | A selection for one track and component | **unique `(track_id, number)`**, `status`, `current_stage`, `working_branch`, `protected_branch`, `base_sha`, `head_sha`, `checkpoint_sha`, `created_by`, `cancel_requested`, `error` |
| `batch_items` | Cherry-pick history per commit | PK `(batch_id, update_id)`, `position`, `pick_result`, `picked_sha`, `conflict_files_json`, `error`, `attempted_at` |
| `stage_runs` | Every stage attempt of a batch | unique `(batch_id, stage, attempt)`, `status`, timestamps, `summary`, `failure_reason`, `details_json` |
| `approvals` | Requests and decisions | `track_id`, `batch_id`, `type`, `state`, `requested_action`, `risk`, `requested_by/at`, `decided_by/at`, `comment` |
| `logs` | Structured, redacted log lines | `ts`, `level`, `track_id`, `batch_id`, `run_id`, `stage`, `message`, `data_json` |
| `audit` | Who did what | `ts`, `actor`, `action`, `track_id`, `batch_id`, `subject_type/id`, `details_json` |
| `locks` | Per-track leases | `name` PK, `holder`, `expires_at` |
| `idempotency` | `Idempotency-Key` results | `key` PK, `scope`, `result_json` |
| `workers` | Worker heartbeat | `id`, `heartbeat_at`, `state` |
| `builds`, `test_results`, `pull_requests`, `notifications` | Out-of-scope stages (mock data) | - |

```mermaid
erDiagram
  TRACKS ||--o{ RUNS : "discovery runs"
  TRACKS ||--o{ UPDATES : "discovered commits"
  RUNS ||--o{ UPDATES : "first seen in"
  TRACKS ||--o{ BATCHES : "selections"
  BATCHES ||--o{ BATCH_ITEMS : "contains"
  UPDATES ||--o{ BATCH_ITEMS : "selected in"
  BATCHES ||--o{ STAGE_RUNS : "stage attempts"
  BATCHES ||--o{ APPROVALS : "gates"
  BATCHES ||--o{ LOGS : "log lines"
  BATCHES ||--o{ AUDIT : "actions"
  TRACKS {
    string id PK
    int paused
    string state_json
  }
  UPDATES {
    int id PK
    string track_id
    string component
    string sha
    string priority
    string duplicate_status
    string status
    int batch_id
  }
  BATCHES {
    int id PK
    string track_id
    int number
    string status
    string current_stage
    string working_branch
    string base_sha
    string checkpoint_sha
  }
  BATCH_ITEMS {
    int batch_id PK
    int update_id PK
    string pick_result
    string picked_sha
  }
  APPROVALS {
    int id PK
    int batch_id
    string type
    string state
    string decided_by
  }
  STAGE_RUNS {
    int id PK
    int batch_id
    string stage
    int attempt
    string status
  }
```

An update can appear in several batches over time: a cancelled batch frees its updates but keeps
its `batch_items` rows as history. Only one *open* batch may hold an update.

### State machines

| Entity | States |
|---|---|
| Update | DISCOVERED, CANDIDATE, NEEDS_REVIEW, NOT_RELEVANT, DUPLICATE, RELEASE_MARKER, SELECTED, APPLIED, CONFLICT, REJECTED, MERGED |
| Batch | WAITING_APPROVAL, QUEUED, RUNNING, BLOCKED, FAILED, REJECTED, CANCELLED, … MERGE_APPROVED, MERGED |
| Stage | PENDING, WAITING_APPROVAL, RUNNING, PASSED, PASSED_WITH_WARNINGS, FAILED, SKIPPED, BLOCKED, CANCELLED |
| Approval | PENDING, APPROVED, REJECTED, WITHDRAWN |

Batch stages, in order: `SELECTION_APPROVAL`, `BRANCH_PREP`, `CHERRY_PICK` (in scope); then
`BUILD`, `TESTING`, `QA`, `PR_PREPARATION`, `OWNER_REVIEW` (out-of-scope scaffolding); then
`MERGE` (human approval, recorded) (`automation/enums.py`).

## Current vs recommended

| Topic | Current | Recommended (proposal) |
|---|---|---|
| Two persistence styles | Files (package workflow) and SQLite (tracks) | Keep the files for reports. Consider moving the package workflow's mapping and approvals into the same store (review question) |
| Foreign keys | Not declared | Declare them in the next schema version |
| Migrations | `schema_version` guard only | A migration step per version |
| Retention | Nothing is pruned (`logs`, `audit` grow) | A retention policy for `logs`; keep `audit` |
| File permissions | `state.db` 0600; WAL side files follow the umask (0644 observed) | Set a restrictive umask or chmod the side files |
| Multi-host | Not supported (SQLite) | Swap `StateStore` for a server database if more than one host is needed |
