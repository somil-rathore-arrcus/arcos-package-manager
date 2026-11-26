# 08 · Automatic cherry-pick

Code: `Orchestrator._branch_prep` / `_cherry_pick` (`src/apm/automation/orchestrator.py:330`, `:356`),
`LocalGitProvider` (`src/apm/automation/providers/git.py`). Tests: `tests/test_automation_pipeline.py`.

## What happens

1. **Gate.** `CHERRY_PICK` approval must be APPROVED (after `UPDATE_SELECTION`).
2. **Prepare.** Fetch the protected branch and upstream into the track's clone
   (`<workspace>/automation/<track>/<component>`). Create `apm/<track>/<component>/batch-NNNN` at the
   protected branch's **current tip**. Store `base_sha`, `checkpoint_sha = head_sha = base_sha` and the
   base version.
3. **Apply.** For each selected commit in **upstream order** (not priority order):
   `git cherry-pick -x <sha>`. Record the result before moving on.
4. **Finish.** Count results, notify, optionally push the working branch, move to BUILD.

## Per-commit results

| Result | Meaning | What APM does | Status |
|---|---|---|---|
| `APPLIED` | Picked cleanly | Store picked SHA; advance `checkpoint_sha` and `head_sha`; update → APPLIED | Implemented and tested |
| `CONFLICT` | Did not apply | `cherry-pick --abort`; store conflicted files; update → CONFLICT; then **park** (continue) or **stop** per `update_policy.on_conflict` | Implemented and tested |
| `EMPTY` | Change already in the branch | Abort, update → DUPLICATE ("cherry-pick was empty") | Implemented and tested |
| `ERROR` | Any other git failure | Stage FAILED with git's last lines | Implemented and tested |
| `SKIPPED` | A person chose to skip a conflicting commit (stop mode) | Excluded from the batch | Implemented and tested |

## Conflict policy

```mermaid
flowchart TD
  pick["Cherry-pick next commit"] --> ok{"Result"}
  ok -->|"APPLIED"| cp["Save checkpoint"] --> next["Next commit"]
  ok -->|"CONFLICT"| pol{"on_conflict"}
  pol -->|"park (default)"| park["Abort, record files, continue"] --> next
  pol -->|"stop"| stop["Stage FAILED, batch BLOCKED, notify, keep applied work"]
  stop --> human{"Person decides"}
  human -->|"skip-conflicts"| next
  human -->|"rollback"| rb["Reset apm/ branch to base, start again"]
  human -->|"cancel"| cx["Batch CANCELLED"]
  next -->|"no more"| done{"Any APPLIED?"}
  done -->|"no"| fail["Stage FAILED: nothing applied"]
  done -->|"yes"| fin["PASSED, or PASSED_WITH_WARNINGS if conflicts parked"]
```

- Park mode never hides a failure: the stage is `PASSED_WITH_WARNINGS`, a `cherry_pick_conflict`
  notification names the commits and the configured resolvers, and the PR body lists them under
  "Not included - cherry-pick conflict".
- `update_policy.block_ready_on_conflicts: true` makes parked conflicts block readiness.
- In the sandbox, RT3's `net: bridge: fix FDB ageing overflow` conflicts in `net/bridge/br_fdb.c`
  because an ARCoS commit changed the same line (`test_cherry_pick_applies_on_a_working_branch_and_parks_the_conflict`).

## Protected branches are never modified

| Protection | Where |
|---|---|
| The protected branch is only fetched into `refs/apm/origin`; never a local branch, never checked out by name | `providers/git.py` |
| Every write (`create_working_branch`, `checkout_at`, `cherry_pick`, `push`) calls `_require_working`: the branch must start with `apm/` and differ from the protected branch | `providers/git.py:329` |
| Config validation refuses a working-branch template outside `apm/` and a protected branch inside it | `tracks.py` `Track._safety` |
| Push needs `integrations.git.push: true` **and** `APM_ALLOW_PUSH=1`; uses v1 `push_commit`, never forced | `providers/git.py:310` |
| Test proof: after a full run, the sandbox fork's `RT3` still points at `base_sha` and has no `apm/` branch | `test_cherry_pick_applies_on_a_working_branch_and_parks_the_conflict`, `test_merge_is_approved_by_a_human_and_never_performed_by_apm` |

## Idempotency, recovery and rollback

| Concern | Mechanism | Test |
|---|---|---|
| A commit is never picked twice | Each `batch_items` row is processed only while `pick_result IS NULL`; an update can be in only one open batch | `test_an_update_cannot_join_two_batches_or_cross_tracks` |
| Worker crash in the middle | On resume, `checkout_at(working_branch, checkpoint_sha)` resets to the last **recorded** commit (aborting any half-done pick and cleaning the tree), then continues | `test_a_crash_mid_cherry_pick_resumes_from_the_last_recorded_commit` |
| Cancel during picking | Checked before each commit | `test_cancel_stops_the_build_withdraws_approvals_and_frees_the_updates` |
| Rollback | `POST /batches/{id}/rollback`: reset `apm/` branch to `base_sha`, clear results, supersede downstream approvals, delete the PR preview, restart at BRANCH_PREP | `test_rollback_resets_only_the_working_branch_and_reruns` |
| Retry of BRANCH_PREP / CHERRY_PICK | Implemented as a rollback, so the branch is re-cut from the **current** protected tip | `Orchestrator.retry` |
| Two workers | Track lease lock; only one advances a track | `test_two_workers_never_work_the_same_track_at_once` |

## Push

Off everywhere today (`config/tracks.yaml`: `push: false`; sandbox: `push: false`). The stage summary
says "(not pushed)". A real SIT build needs the branch pushed somewhere the builder can read —
**Blocked by external access** (bot identity and GitHub access) and **Pending approval** (who may push
`apm/*` to `Arrcus/linux`).

## Git provider interface

`GitProvider` (`providers/git.py:91`): `discover`, `create_working_branch`, `checkout_at`,
`cherry_pick`, `head`, `protected_tip`, `read_version`, `push`. Implementations:
`LocalGitProvider` (real git, local paths or any URL the host can reach) and `DisabledGitProvider`
(refuses everything with a clear message; used when `integrations.git.mode: disabled`, the shipped
default).
