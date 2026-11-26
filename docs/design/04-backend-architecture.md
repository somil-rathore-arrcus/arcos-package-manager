# 04 · Backend architecture

## Entry points

| Entry | What it starts | Code |
|---|---|---|
| `uvicorn apm.api.main:app` | The FastAPI app: routers under `/api`, `/health` liveness, and the built dashboard at `/` | `src/apm/api/main.py` |
| `python -m apm …` / `apm …` | The CLI (argparse) | `src/apm/__main__.py`, `src/apm/cli.py`, `src/apm/automation/cli.py` |
| `apm automation worker` | The track-layer worker loop | `src/apm/automation/worker.py` |

`create_app()` does the following:
- registers 9 routers;
- installs error handlers (`api/errors.py`, `api/routes/automation.py install()`);
- refuses `APM_CORS_ORIGINS=*`;
- adds the dashboard catch-all last, so every `/api` route matches first.

## Layers

```mermaid
flowchart TB
  r["api/routes/*.py: validate, call one service, no git here"] --> s["services/*.py and automation/*.py: business rules"]
  s --> g["gitio/*.py: git workspace, transport (local or SSH)"]
  s --> d["debian/*.py, upstream/*.py: archive metadata, forge strategies"]
  s --> st["Persistence: services/*_store.py (files), automation/store.py (SQLite)"]
  g --> git[("git CLI")]
```

Rule (stated in `api/main.py` and kept in the routes): *routes validate input and call a service;
no git command, GitHub call or resolution rule lives in the route layer.*

## Module responsibility table

| Module | Responsibility | Layer |
|---|---|---|
| `api/main.py`, `api/deps.py`, `api/errors.py`, `api/schemas.py` | App factory; dependency wiring; error → HTTP status mapping; request schemas; `require_write_access` (API token) | API |
| `api/routes/{health,catalog,upstream,comparison,patches,upstream_md,publish_status,reports}.py` | Package-workflow endpoints | API |
| `api/routes/automation.py`, `api/automation_schemas.py` | Track-layer endpoints, identity dependencies, strict request schemas | API |
| `config.py` | Settings, overrides and packages files; environment (`APM_*`); `.env` loading | Config |
| `services/container.py` | Builds the package-workflow object graph once | Services |
| `discovery/gitmodules.py`, `discovery/catalog.py` | Packages from the `arrcus_rel` manifest per Debian release | Discovery |
| `resolve.py`, `upstream/strategies.py`, `upstream/refs.py`, `upstream/kernel.py`, `upstream/forge.py`, `debian/*.py` | Upstream candidates (DEP-12, watch file, homepage, curated, kernel series) and ref selection | Resolution |
| `gitio/ancestry.py`, `gitio/verify.py`, `services/content_base_service.py` | Prove an upstream: shared history, ref existence, content matching | Resolution |
| `services/upstream_service.py`, `services/mapping_store.py`, `services/metadata_batch_service.py` | Resolution API, the stored mapping, batch metadata | Resolution |
| `services/comparison_service.py`, `services/comparison_store.py`, `services/backport_service.py` | Missing / ARCoS-only / backported commits; snapshots | Analysis |
| `services/patch_id_service.py` | Patch-id equivalence with limits | Analysis |
| `services/criticality_service.py`, `services/security_service.py` | Evidence-only criticality; Debian security and OSV evidence | Analysis |
| `services/patch_service.py` | Preview in a throwaway workspace; cherry-pick to a new branch; validation hooks | Git |
| `services/upstream_md_service.py`, `upstream_md_publisher.py`, `publish_ledger.py`, `publish_status.py`, `github_service.py` | `debian/upstream.md` render/plan/push; ledger; branch and PR status (read-only GitHub client) | Publishing |
| `report.py`, `publishing_report.py` | Mapping workbook (xlsx/csv); publishing report | Reporting |
| `automation/tracks.py` | Track config models and validation (`config/tracks.yaml`) | Track layer |
| `automation/discovery.py`, `automation/analysis.py` | Track discovery runs; per-commit analysis (reuses `CriticalityService`, `PatchIdService`) | Track layer |
| `automation/orchestrator.py`, `automation/readiness.py` | Batch state machine; human actions (retry, rollback, cancel, skip conflicts, review, merged) | Track layer |
| `automation/approvals.py`, `automation/auth.py` | Approval gates and decisions; identities and roles | Track layer |
| `automation/providers/git.py` | Working-branch git operations (only `apm/` branches) | Track layer |
| `automation/store.py`, `automation/redact.py` | SQLite repository; secret redaction for stored text | Track layer |
| `automation/worker.py`, `automation/service.py`, `automation/cli.py`, `automation/sandbox.py` | Worker loop; facade and read models; CLI; local fixture repositories | Track layer |
| `automation/builds.py`, `testing.py`, `pull_requests.py`, `notifications.py`, `providers/{builders,sit,test_runners,pr,notify}.py` | Build, test, QA, PR and notification stages | **Out of scope**: mock-only scaffolding |

## Validation, configuration and errors

- **Validation:**
  - Requests are Pydantic models (`api/schemas.py`).
  - Track-layer requests forbid unknown fields (`automation_schemas.py`, `extra="forbid"`).
  - Track configuration is validated when it loads (`tracks.py`): it rejects unknown keys, branch names under `apm/` used as protected branches, a disabled MERGE approval, and shared protected branches.
- **Configuration:**
  - `config/settings.yaml` holds releases, the manifest, archive mirrors and limits.
  - `config/overrides.yaml` holds curated upstreams.
  - `config/packages.yaml` is the generated catalogue (runtime copy in `out/`).
  - `config/tracks.yaml` holds the tracks.
  - The `APM_*` environment variables hold host-specific values and secrets, never in files.
- **Errors:** every service error carries an `ErrorCode`, and `api/errors.py` maps it to a status. Examples:
  - `BRANCH_NOT_FOUND` 404;
  - `NO_COMMON_ANCESTOR` 422;
  - `BASE_MOVED` 409;
  - `PUSH_DISABLED` 403;
  - `API_TOKEN_REQUIRED` 401.

  The track layer maps 400/401/403/404/409 to `INVALID_REQUEST`, `IDENTITY_REQUIRED`, `FORBIDDEN`, `NOT_FOUND` and `CONFLICT`. A broken track config gives 503 `AUTOMATION_UNAVAILABLE` and leaves the rest of the API working.
- **Logging:** Python `logging` in the API (no structured config). The worker logs JSON lines. Track events also go to the `logs` and `audit` tables.

## API endpoints: package workflow (25 operations, deployed)

Paths are under `/api` unless shown. "Token" means `APM_API_TOKEN` is required when it is configured.

| API | Method | Purpose | Request | Response | Status |
|---|---|---|---|---|---|
| `/health` (no prefix) | GET | Liveness for the container health check | - | `{status, version}` | Working |
| `/health` | GET | Capabilities of this deployment | - | `HealthResponse {status, version, capabilities}` | Working |
| `/health/workspace` | GET | Probe that the git host and workspace work | - | probe dict | Working |
| `/releases` | GET | Debian releases | - | `DebianRelease[]` | Working |
| `/packages` | GET | Packages, optionally per release | `?release` | `Package[]` | Working |
| `/packages/{package}` | GET | One package | path | `Package` | Working |
| `/branches` | GET | Branches of the package's fork | `?package&release` | `Branch[]` | Working |
| `/upstream/{package}` | GET | Resolved upstream (mapping, or live with refresh) | `?release&arcos_branch&refresh` | `UpstreamResolution` | Working |
| `/upstream/resolve` | POST | Resolve now | `ResolveRequest {package, release, arcos_branch?, refresh}` | `UpstreamResolution` | Working |
| `/upstream/verify` | POST | Verify a manual upstream | `ManualUpstreamRequest {package, release, repository, ref, arcos_branch?}` | `UpstreamResolution` | Working |
| `/upstream/{package}/evidence` | GET | Evidence behind a resolution | `?release` | `ResolutionEvidence[]` | Working |
| `/upstream/content-base/approve` | POST (token) | Approve a content-matched base for a fork without shared history | `ContentBaseApprovalRequest {package, release, tag?, verified_by, note?, confirm}` | dict | Working |
| `/comparison` | POST | Compare fork and upstream | `ComparisonRequest {package, release, arcos_branch?, upstream_repository?, upstream_ref?, refresh}` | `ComparisonResult` | Working |
| `/comparison/{package}` | GET | Same, as GET | `?release&arcos_branch&refresh` | `ComparisonResult` | Working |
| `/commits/{package}` | GET | Commits of one kind | `?release&arcos_branch&kind` | list | Working |
| `/patches/preview` | POST | Try a selection in a throwaway workspace; writes nothing | `PatchRequest {package, release, arcos_branch, upstream_repository, upstream_ref, shas[], comparison_*_commit?, approved_shas[]}` | `CherryPickPreview` | Working |
| `/patches/cherry-pick` | POST (token if `push`) | Apply to a **new** branch; needs the preview's `expected_base_sha` | `CherryPickRequest` = `PatchRequest` + `{branch_name?, push, expected_base_sha}` | `CherryPickResult` (+ PR title/body/link) | Working |
| `/pull-requests` | POST | Always refused: the application never opens a PR | - | 403 `PULL_REQUESTS_DISABLED` | Working (by design) |
| `/pull-requests/{number}` | GET | Read a PR on the fork | `?package&release` | `PullRequest` | Working |
| `/upstream-md/generate` | POST (token if writing locally) | Render `debian/upstream.md` | `UpstreamMdRequest {package, release, arcos_branch?, write_local}` | `UpstreamMdDocument` | Working |
| `/upstream-md/pr` | POST (token unless dry run) | Dry-run or push the reviewed plan's branch (push-only) | `UpstreamMdPrRequest {package, release, dry_run, confirm, push_only}` | `PublishResult` | Working |
| `/upstream-md/prs` | GET | Publishing ledger | `?release` | `PublishResult[]` | Working |
| `/publish-status` | GET | Branch on the fork, PR from git refs, checks | `?package&branch&base` | `PublishStatusReport` | Working |
| `/reports` | GET | Report files in `out/` | - | `ReportFile[]` | Working |
| `/reports/{name}` | GET | Download a report | path | file | Working |

## API endpoints: release-track layer (41, under `/api/automation`)

Roles: **op** = operator; **owner** = identity listed in the track's `owners` with the matching
role. Every POST needs an identity (`X-APM-User` in dev mode, `X-APM-Token` in tokens mode). All
of these are "Implemented, not fully verified": they are tested against the local sandbox only.

| API | Method | Purpose | Request | Response | Role |
|---|---|---|---|---|---|
| `/me` | GET | Caller's identity | headers | `IdentityOut {user, roles, authenticated, mode}` | - |
| `/identities` | GET | Dev-mode identities (empty in tokens mode) | - | `{mode, identities[]}` | - |
| `/config` | GET | Effective config; credential **names** only | - | dict | - |
| `/worker` | GET | Worker heartbeat | - | `{running, last_heartbeat, id, age_seconds}` | - |
| `/stages` | GET | Stage names in order | - | `string[]` | - |
| `/overview` | GET | Counters and per-track summary | - | `OverviewOut` | - |
| `/tracks` | GET | Track views | - | track view[] | - |
| `/tracks/{track_id}` | GET | One track | path | track view | - |
| `/tracks/{track_id}/pipeline` | GET | Latest batch's stages and readiness | path | pipeline | - |
| `/tracks/{track_id}/discover` | POST | Queue a discovery run (returns the queued one if one exists) | - | `RunOut` (202) | op |
| `/tracks/{track_id}/pause` | POST | Pause scheduling and proposals | - | track view | op |
| `/tracks/{track_id}/resume` | POST | Resume | - | track view | op |
| `/updates` | GET | Discovered commits | `?track&priority&cve&repository&status&q&component&limit` | `UpdateOut[]` | - |
| `/updates/{update_id}` | GET | One commit | path | `UpdateOut` | - |
| `/updates/{update_id}/review` | POST | Manual review: CANDIDATE / NOT_RELEVANT / NEEDS_REVIEW / DISCOVERED | `ReviewUpdateRequest {status, reason}` | `UpdateOut` | op |
| `/batches` | GET | Batches | `?track&status` | `BatchOut[]` | - |
| `/batches` | POST | Create a batch from selected updates (optional `Idempotency-Key` header) | `CreateBatchRequest {track, component, update_ids[], title?}` | `BatchOut` (201) | op |
| `/batches/{batch_id}` | GET | Detail: items, stages, approvals, logs | path | dict | - |
| `/batches/{batch_id}/pipeline` | GET | Stages and readiness | path | pipeline | - |
| `/batches/{batch_id}/cancel` | POST | Request cancellation (the worker completes it) | `ReasonRequest {reason}` | `BatchOut` | op |
| `/batches/{batch_id}/retry` | POST | Retry the failed stage | - | `BatchOut` | op |
| `/batches/{batch_id}/rollback` | POST | Reset the working branch to its base and re-run from branch prep | `ReasonRequest` | `BatchOut` | op |
| `/batches/{batch_id}/skip-conflicts` | POST | With `on_conflict: stop`: set conflicting commits aside and continue | - | `BatchOut` | op |
| `/batches/{batch_id}/review` | POST | Record the owners' review of the branch / PR | `OwnerReviewRequest {decision, comment}` | `BatchOut` | owner (approver) |
| `/batches/{batch_id}/merged` | POST | Record that a person merged (APM never merges) | `MergedRequest {merge_sha, comment}` | `BatchOut` | owner (approver) |
| `/batches/{batch_id}/qa` | POST | QA result (out-of-scope stage) | `QaRequest {result, comment}` | `ApprovalOut` | owner (qa) |
| `/approvals` | GET | Approval requests | `?state&track&type` | `ApprovalOut[]` | - |
| `/approvals/{approval_id}` | GET | One request | path | `ApprovalOut` | - |
| `/approvals` | POST | Request an approval for a batch gate | `CreateApprovalRequest {batch_id, type, comment}` | `ApprovalOut` (201) | op |
| `/approvals/{approval_id}/approve` | POST | Approve | `DecisionRequest {comment}` | `ApprovalOut` | owner per type |
| `/approvals/{approval_id}/reject` | POST | Reject (comment required) | `DecisionRequest` | `ApprovalOut` | owner per type |
| `/runs` | GET | Discovery runs | `?track` | `RunOut[]` | - |
| `/runs/{run_id}` | GET | One run with its summary | path | `RunOut` | - |
| `/logs` | GET | Structured logs | `?track&batch_id&level&run_id&limit` | list | - |
| `/audit` | GET | Audit trail | `?track&actor_name&limit` | list | - |
| `/notifications` | GET | Notification outbox (out-of-scope feature) | `?track` | list | - |
| `/builds`, `/builds/{id}/log`, `/tests/{id}`, `/pull-requests`, `/pull-requests/{id}` | GET | Build/test/PR records (out-of-scope stages, mock data) | | | - |

## Security in the backend (summary)

Details are in [12](12-security-and-reliability.md).

- **Pushing** happens only with `APM_ALLOW_PUSH`, only to new branches, and is never forced.
- **Pull requests** are never opened by the deployed workflow.
- **Writes** need the API token when one is set.
- **Track writes** need an identity and a role. Approvals also need track ownership, and nobody approves their own request.
