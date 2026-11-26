# 07 · Approval workflow

Nothing sensitive happens without a stored decision by an authorised person. APM never approves
anything itself. Code: `ApprovalEngine` (`src/apm/automation/approvals.py`), gates in
`Orchestrator._gate` (`src/apm/automation/orchestrator.py:271`), authorisation in
`AuthService.may_approve` (`src/apm/automation/auth.py:114`).

## Approval types and where they gate

| Type | Gates | Default in `config/tracks.yaml` | Who may decide | Status |
|---|---|---|---|---|
| `UPDATE_SELECTION` | The batch's set of commits | required | track `owners.approvers` with role `approver` | Implemented and tested |
| `CHERRY_PICK` | Creating the `apm/` branch and applying commits | required | approvers | Implemented and tested |
| `BUILD` | Triggering the (expensive) SIT build | required in shipped config; off in sandbox | approvers | Implemented and tested |
| `QA_ACCEPTANCE` | QA result for the batch | always for a manual QA stage | track `owners.qa` with role `qa` | Implemented and tested |
| `PR_READINESS` | Marking the consolidated PR ready (and opening it if a provider is enabled) | required, and re-checked against the readiness rule at decision time | approvers | Implemented and tested |
| `MERGE` | Approving the merge; **cannot be turned off**; needs a comment | always | approvers | Implemented and tested |

## States

`PENDING` → `APPROVED` or `REJECTED`. `WITHDRAWN` is used when a batch closes (cancel, rejection) or a
retry/rollback supersedes an earlier decision, so an old approval can never authorise new work.

```mermaid
stateDiagram-v2
  [*] --> PENDING: gate reached (worker) or POST /approvals
  PENDING --> APPROVED: authorised person approves
  PENDING --> REJECTED: authorised person rejects with a comment
  PENDING --> WITHDRAWN: batch cancelled or rejected
  APPROVED --> WITHDRAWN: superseded by retry or rollback
  REJECTED --> WITHDRAWN: superseded by a QA or PR retry
  APPROVED --> [*]
  REJECTED --> [*]
```

## Rules enforced in code

| Rule | Code | Test |
|---|---|---|
| A gate passes only with an APPROVED row for that batch and type | `_gate` | `test_nothing_is_written_until_selection_and_cherry_pick_are_approved` |
| One PENDING request per batch and type (atomic) | `request()` in a transaction | `test_extra_ticks_while_waiting_change_nothing` |
| Only the track's own approvers (or QA owners for QA) may decide | `may_approve` | `test_only_the_tracks_own_approvers_may_decide`, `test_approval_rights_come_from_role_and_track_ownership` |
| An `admin` role does **not** grant approval rights on a track it does not own | same | same |
| The requester may not approve their own request (`allow_self_approval: false`) | `decide()` | `test_the_requester_may_not_approve_their_own_selection` |
| A rejection needs a comment (API) | `routes/automation.py` `reject` | `test_the_approval_flow_over_http` |
| A merge approval needs a comment | `decide()` | `test_merge_is_approved_by_a_human_and_never_performed_by_apm` |
| A decision is final: approving twice returns 409 | `decide()` | `test_the_approval_flow_over_http` |
| PR readiness is vetoed if the batch is no longer ready | `Orchestrator.check_pr_ready` | `test_pr_readiness_cannot_be_approved_once_a_result_regresses` |
| Anonymous callers cannot decide | `service.decide` | `test_only_the_tracks_own_approvers_may_decide` |

## What is recorded

Each approval row: `track_id`, `batch_id`, `type`, `state`, `requested_action` (plain words),
`risk` (highest priority in the batch), `requested_by`, `requested_at`, `decided_by`, `decided_at`,
`comment`, `details`. Each request and decision also writes an `audit` row
(`approval.requested`, `approval.approved`, `approval.rejected`, `approval.withdrawn`,
`approval.superseded`) and an `approval_required` notification on the track's channels; the message
names the owners who may decide (it is not sent to each owner individually).

## Sequence: selection to cherry-pick

```mermaid
sequenceDiagram
  participant W as Worker
  participant DB as State DB
  participant N as Notifications
  participant A as RT3 approver (dashboard)
  W->>DB: batch at SELECTION_APPROVAL, request UPDATE_SELECTION (PENDING)
  W->>N: approval_required to RT3 approvers
  A->>DB: POST /approvals/{id}/approve with comment
  Note over DB: decided_by, decided_at, audit row
  W->>DB: stage PASSED, move to BRANCH_PREP
  W->>DB: request CHERRY_PICK (PENDING)
  A->>DB: approve
  W->>DB: BRANCH_PREP RUNNING, create apm/ branch
```

## API

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/api/automation/approvals?state=&track=&type=` | none | List, newest first, with batch summary |
| GET | `/api/automation/approvals/{id}` | none | One request |
| POST | `/api/automation/approvals` | operator | Ask again for a gate (e.g. after a withdrawn request) |
| POST | `/api/automation/approvals/{id}/approve` | track approver / QA owner | Approve, optional comment (required for MERGE) |
| POST | `/api/automation/approvals/{id}/reject` | track approver / QA owner | Reject, comment required |
| POST | `/api/automation/batches/{id}/qa` | track QA owner | Convenience: decide the open QA_ACCEPTANCE request with PASSED/FAILED |

## Identity: what "authorised" means today

| Mode | How the caller is identified | Fit for |
|---|---|---|
| `tokens` (default) | Personal token in `X-APM-Token`; server holds only SHA-256 hashes (`APM_AUTOMATION_TOKENS_FILE`) | A small shared deployment, with tokens issued by hand |
| `dev` | Caller names themselves in `X-APM-User` (claimed, not verified) | **Local development only** |

Roles (`viewer`, `operator`, `approver`, `qa`, `admin`) come from `access.users` in the config; track
ownership from `owners`. **This is not production-ready authentication**: there is no SSO, no token
expiry, no rotation tooling beyond `apm automation hash-token`. Status: Implemented and tested as an
authorisation boundary; SSO integration **Proposed**.

## Owners

The shipped config uses placeholder identities (`rt3-approver@example.invalid` …). Naming the real RT3
and ST7 approvers and QA owners is **Pending approval** (see
[18-FUTURE-INTEGRATION-CHECKLIST.md](18-FUTURE-INTEGRATION-CHECKLIST.md)).
