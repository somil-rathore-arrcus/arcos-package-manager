# 15 · End-to-end application workflows

Each scenario names:
- what the user does;
- what the frontend shows;
- the API call;
- the backend processing;
- the state change;
- the result;
- what happens on error.

"Track layer" steps are **Implemented, not fully verified** (local sandbox only). "Package
workflow" steps are **Implemented and working**.

## Scenario A: Engineer discovers missing Linux updates

**Kernel, per track (track layer)**

| Step | Detail |
|---|---|
| User action | Tracks page → RT3 tab → **Check upstream now** |
| Frontend | `automationApi.discover('rt3')`; a "queued" notice; the view refreshes every 5 s |
| API | `POST /api/automation/tracks/rt3/discover` (operator) → 202 `RunOut {status: QUEUED}` (the already-queued run, if one exists) |
| Backend | Worker leases `track:rt3`. It fetches `RT3` and `linux-6.1.y`, lists `upstream ^RT3` (oldest first, capped), computes patch-ids and references, and analyses each commit |
| State | `runs` row RUNNING → SUCCEEDED with counts; one `updates` row per new commit (unique per track/component/SHA); `tracks.state_json` gets tips, versions and the missing count |
| Result | Discovery page lists the commits with priority, CVEs, duplicate status and reasons. The Tracks page shows current → target version and "missing N" |
| Errors | No access / git disabled → run `FAILED` with the reason (shown on Logs and Tracks). Too many commits → `truncated`; the next run continues |

**Packages (package workflow):** Packages page → choose release, package and branch → the
resolved upstream loads (`GET /api/upstream/{package}`) → **Compare** (`POST /api/comparison`)
lists the missing upstream commits. Errors are explained: `NO_COMMON_ANCESTOR`,
`UPSTREAM_NOT_RESOLVED`, `TIMEOUT`.

```mermaid
sequenceDiagram
  participant E as Engineer
  participant UI as Dashboard
  participant API as API
  participant W as Worker
  participant DB as SQLite
  E->>UI: Check upstream now (RT3)
  UI->>API: POST /automation/tracks/rt3/discover
  API->>DB: run QUEUED
  API-->>UI: 202
  W->>DB: lease, run RUNNING
  W->>W: fetch, range, patch-id, analyse
  W->>DB: updates, run SUCCEEDED
  UI->>API: GET /automation/updates?track=rt3
  API-->>UI: commits with priority and reasons
```

## Scenario B: Engineer analyses security patches and CVEs

| Step | Detail |
|---|---|
| User action | Discovery page → filter Priority = CRITICAL (or enter `CVE-2026-31001`) → **Apply filters** |
| Frontend | `GET /api/automation/updates?track=rt3&priority=CRITICAL` (or `&cve=…`) |
| Backend | A read from SQLite. Analysis already happened at discovery (reused criticality rules + track priority) |
| State | None |
| Result | Each row shows the CVE ids, the evidence lines (`Cc: stable`, `Fixes:`), relevance and status reasons. A revert of a CVE fix is `NEEDS_REVIEW`, not CRITICAL |
| Errors | None expected. An empty list means no *evidence* was found, not "no vulnerability" |

Package workflow: in the Comparison table each commit shows its criticality and evidence,
including Debian security patches and OSV records when available.

## Scenario C: The application detects an already-applied patch

| Step | Detail |
|---|---|
| User action | None: detected during discovery or comparison |
| Backend | Patch-id equal to a protected-branch commit → `ALREADY_PRESENT`. A protected-branch commit naming it (`cherry picked from`, `commit X upstream`) → `REFERENCED`. Same diff twice in the run → `DUPLICATE_OF_UPDATE`. At cherry-pick time, an empty result → `EMPTY` |
| State | `updates.status = DUPLICATE`, `duplicate_status`, `duplicate_of` = the matching SHA |
| Result | Discovery shows DUPLICATE with the matching SHA. The commit cannot be selected (checkbox disabled; the backend also refuses) |
| Errors | If patch-id cannot be computed (limits or git error), the reason is recorded in the track state (`patch_id_note`, shown on the Tracks page), but the affected commits are still reported `UNIQUE` unless a reference matches. **Known limitation**: they should be marked "duplicate status unknown" instead ([17](17-limitations-and-open-questions.md)) |

Package workflow: the comparison marks such commits `ALREADY_BACKPORTED`. The backport detector
adds `PROBABLY_PRESENT` for adapted backports.

## Scenario D: Engineer reviews and approves an update

| Step | Detail |
|---|---|
| User action | Operator selects candidates on Discovery → **Create batch**. An RT3 owner opens Approvals → **Approve** (comment) on `UPDATE_SELECTION`, then on `CHERRY_PICK` |
| API | `POST /api/automation/batches {track, component, update_ids}` → 201. The worker opens the request. `POST /api/automation/approvals/{id}/approve {comment}` |
| Backend | Checks identity, role, track ownership, not self-approval, still PENDING. Writes the decision and audit |
| State | `batches` WAITING_APPROVAL → QUEUED; updates `SELECTED` + `approval_status` APPROVED; an `approvals` row decided |
| Result | Approvals history shows who, when and the comment. Pipeline shows SELECTION_APPROVAL PASSED |
| Errors | 401 no identity; 403 not an owner, wrong role or own request; 409 already decided; 400 reject without a comment |

```mermaid
sequenceDiagram
  participant Op as Operator
  participant Ow as RT3 owner
  participant API as API
  participant W as Worker
  Op->>API: POST /automation/batches (ids)
  API-->>Op: 201 batch 1 (QUEUED)
  W->>API: (worker) open UPDATE_SELECTION request
  Ow->>API: POST /approvals/{id}/approve
  API-->>Ow: 200 APPROVED
  W->>W: SELECTION_APPROVAL PASSED, request CHERRY_PICK
  Ow->>API: POST /approvals/{id}/approve
```

## Scenario E: Engineer prepares a working branch

| Step | Detail |
|---|---|
| User action | Nothing after the `CHERRY_PICK` approval; watch the Pipeline page |
| Backend | Worker: fetch, `checkout -B apm/rt3/linux/batch-0001 <RT3 tip>`, then `cherry-pick -x` each commit in upstream order, recording each result and advancing the checkpoint |
| State | `batches.base_sha`, `head_sha`, `checkpoint_sha`; `batch_items` results; updates `APPLIED`; stages BRANCH_PREP and CHERRY_PICK PASSED |
| Result | Pipeline shows the branch name, base and head, and every commit's result |
| Errors | git failure → stage FAILED with git's message (Retry or Roll back). A worker crash resumes from the checkpoint. **Push is off**: the branch exists only in the worker's clone |

Package workflow equivalent: **Preview** (`POST /api/patches/preview`) then **Cherry-pick**
(`POST /api/patches/cherry-pick` with `expected_base_sha`) to `upstream/<package>/<timestamp>`,
pushed only if allowed.

## Scenario F: Cherry-pick preparation detects a conflict

| Step | Detail |
|---|---|
| Backend | `git cherry-pick` leaves unmerged paths → `--abort`; the result is `CONFLICT` with the file list |
| `on_conflict: park` (default) | Continue with the remaining commits; stage `PASSED_WITH_WARNINGS`; the parked commit stays `CONFLICT` |
| `on_conflict: stop` | Stage FAILED, batch BLOCKED; later stages BLOCKED. Commits already applied are kept |
| User action | Pipeline → **Skip conflicts** (continue without them), **Roll back** (reason) or **Cancel batch** (reason). The conflict itself is resolved by an engineer outside APM |
| API | `POST /api/automation/batches/{id}/skip-conflicts` / `rollback` / `cancel` |
| Result | Pipeline lists the conflicting commit and files; audit records the choice |

Package workflow: the preview stops at the first conflict and reports the commit and the
conflicting files. Nothing is written.

## Scenario G: Engineer checks the status of RT3 or ST7

| Step | Detail |
|---|---|
| User action | Overview (both tracks), or Tracks → RT3 / ST7 tab, or Pipeline (track) |
| API | `GET /api/automation/overview`, `GET /api/automation/tracks/rt3`, `GET /api/automation/tracks/rt3/pipeline`; CLI `apm automation status` (all tracks, JSON) |
| Result | Versions (live or "from config"), missing count, pending and critical updates, latest run and batch, stage statuses, conflicts, owners, unconfirmed TODO values, worker heartbeat |
| Errors | Worker not running → warning banner (actions are recorded but nothing advances). Bad config → 503 `AUTOMATION_UNAVAILABLE` with the reason |
