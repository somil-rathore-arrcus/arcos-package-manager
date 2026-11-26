# 08 · Approval and review workflow

## Why approval is required

APM finds and prepares changes; it does not decide what ships. A commit can look important and
still be wrong for a release, and a cherry-pick can apply cleanly and still break the build. So
every step that **changes a repository**, or **commits the team to a selection**, waits for a
named person, and the decision is recorded.

There are two approval mechanisms, one per layer.

## 1. Package workflow (deployed)

| Approval | What it decides | How | Stored | Status |
|---|---|---|---|---|
| Content-base approval | That a content-matched upstream tag is the base of a fork with no shared history | `apm approve-content-base --package P --verified-by NAME --confirm P [--tag T] [--note]`, or `POST /api/upstream/content-base/approve` (`confirm: true`, API token) | `out/approvals.yaml` with repository, tag, SHA, method, `verified_by`, time (`services/approvals.py`) | Implemented and working |
| Explicit commit override | Apply a selected commit that is no longer in the "missing" set (it must still be on the upstream ref) | `approved_shas` in the preview/cherry-pick request | In the request; reported as a warning in the result | Implemented and working |
| Write protection | Who may push, write a file or record an approval | `APM_API_TOKEN` (Bearer); `APM_ALLOW_PUSH` on the one host allowed to push | Environment | Implemented and working |

There are no per-person identities in this layer: anyone holding the deployment token may write.

## 2. Release-track layer (new)

### Approval types

| Type | Gate before | In this design's scope? |
|---|---|---|
| `UPDATE_SELECTION` | Anything happens to a batch: confirms the selected commits | **Yes** |
| `CHERRY_PICK` | Creating the working branch and cherry-picking | **Yes** |
| `MERGE` | Recording that the change may be merged (a person merges; APM never does) | Yes (final human approval, recorded only) |
| `BUILD`, `QA_ACCEPTANCE`, `PR_READINESS` | Out-of-scope stages (build, QA, PR) | No: scaffolding |

Policy per track: `approvals.required.<TYPE>: true|false` (`tracks.py` `ApprovalPolicy`). The
shipped config requires all of them. `MERGE` cannot be turned off (validation error).

### Who can review

| Rule | Code |
|---|---|
| An identity must be authenticated: dev header or personal token | `auth.py` `identify` |
| Selection, cherry-pick and merge need the **approver** role **and** a listing in that track's `owners.approvers` | `auth.py` `may_approve` |
| QA needs the **qa** role and a listing in `owners.qa` | same |
| `admin` has every role but still needs the track listing to approve | same (tested) |
| The requester may not approve their own request (`allow_self_approval: false`) | `approvals.py` `decide` |
| A rejection needs a comment; a MERGE approval needs a comment | `routes/automation.py` `reject`; `approvals.py` |
| A decided request cannot be decided again | `approvals.py` (transaction + state check) |

### States and lifecycle

```mermaid
stateDiagram-v2
  [*] --> PENDING: worker reaches the gate (or POST /automation/approvals)
  PENDING --> APPROVED: owner approves (comment optional, required for MERGE)
  PENDING --> REJECTED: owner rejects (comment required)
  PENDING --> WITHDRAWN: batch cancelled or rejected
  APPROVED --> WITHDRAWN: superseded by rollback or retry (later gates only)
  REJECTED --> WITHDRAWN: superseded by retry
  APPROVED --> [*]
  REJECTED --> [*]
  WITHDRAWN --> [*]
```

| After | What happens |
|---|---|
| `UPDATE_SELECTION` approved | Updates' `approval_status` becomes APPROVED. The batch moves to branch prep, which waits for `CHERRY_PICK` |
| `CHERRY_PICK` approved | On the next tick the worker creates `apm/<track>/<component>/batch-NNNN` and cherry-picks. **Nothing is pushed** (push is off) |
| Any gate rejected | The batch becomes `REJECTED`. Its updates become `REJECTED` with the reason; an operator can make them candidates again (manual review) |
| `MERGE` approved | The batch becomes `MERGE_APPROVED`. A person merges in GitHub, then records it (`POST /automation/batches/{id}/merged`) |

Approval **never** pushes, merges or writes a protected branch by itself.

### Application approval vs release / merge approval

| | Application approval (APM) | Release / merge approval (outside APM) |
|---|---|---|
| Decides | Which commits to try; whether to prepare a working branch | Whether the change enters RT3/ST7 |
| Where | APM dashboard or API | The owners' normal review on GitHub (and Arrcus CI rules) |
| Effect | Lets the worker prepare a branch | A person merges |
| Recorded | `approvals`, `audit` tables | GitHub; APM records "merged" only when told |

### History and audit

Each request stores:
- type, requested action, risk (the highest priority in the batch);
- requester, time;
- decider, decision time and comment.

`audit` records every request, decision, withdrawal and supersede with the actor. Both are
visible in the dashboard (Approvals history, Logs and Audit) and through
`GET /automation/approvals` and `GET /automation/audit`.

Tests (all local fixtures): `test_automation_pipeline.py`:
- `::test_nothing_is_written_until_selection_and_cherry_pick_are_approved`
- `::test_a_rejected_selection_stops_the_batch_and_releases_nothing`
- `::test_only_the_tracks_own_approvers_may_decide`
- `::test_the_requester_may_not_approve_their_own_selection`

Plus `test_automation_store_and_auth.py::test_approval_rights_come_from_role_and_track_ownership`
and `test_automation_api.py::test_the_approval_flow_over_http`.

Status: **Implemented, not fully verified.**

## Known issues (from verification on 2026-11-23)

| Issue | Effect | Fix needed |
|---|---|---|
| `POST /automation/approvals` does not check that the batch is at that gate | An operator can open, for example, a `MERGE` request early. If an owner approves it, the later gate passes without a fresh decision | Accept a request only for the batch's current gate, or ignore decisions made before the stage started |
| After a rollback, the `CHERRY_PICK` approval stays valid | The branch is rebuilt from the newest protected tip without a new cherry-pick approval | Decide whether a rollback needs a fresh `CHERRY_PICK` approval |
| Identities are not production-grade | Dev mode identities are claimed. Tokens are hand-issued and have no expiry | Real identity source ([12](12-security-and-reliability.md)) |
