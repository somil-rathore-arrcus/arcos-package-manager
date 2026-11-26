# 09 · Git and cherry-pick management

All git work uses the `git` CLI through `gitio/transport.py`. It runs locally, or on an SSH
"bridge" host that holds repository access. There is no GitPython.

## Supported git operations

| Operation | Package workflow | Track layer | Status |
|---|---|---|---|
| Read a manifest file without cloning | `discovery/gitmodules.py` | - | Working |
| Fetch a branch into a cached workspace (`refs/apm/<side>`) | `GitWorkspace.fetch` (short refspec, blobless first) | `LocalGitProvider._fetch` (fully qualified `refs/heads/<b>`, full objects) | Working / not fully verified |
| merge-base, rev-list, count, log, patch-id | `GitWorkspace` | same, reused | Working |
| List remote branches, read a remote ref | `GitWorkspace.list_branches`, `remote_ref` | - | Working |
| Preview a cherry-pick (writes nothing) | `PatchService.preview` in a throwaway workspace | - | Working |
| Cherry-pick onto a new branch | `PatchService.cherry_pick` → `upstream/<package>/<timestamp>` | `LocalGitProvider.cherry_pick` on `apm/<track>/<component>/batch-NNNN` | Working / not fully verified |
| Run validation commands in the patched tree | `patches.validation_commands` (empty by default) | - | Implemented; **none configured** |
| Push a new branch (never forced) | `GitWorkspace.push` / `push_commit`, gated by `APM_ALLOW_PUSH` (+ API token) | `LocalGitProvider.push`, gated by `integrations.git.push` **and** `APM_ALLOW_PUSH` | Working (v1) / implemented, **off** (track) |
| Commit one file on a base without a checkout | `GitWorkspace.commit_file_on` (`debian/upstream.md`) | - | Working |
| Reset a working branch (recovery or rollback) | - | `LocalGitProvider.checkout_at` (`apm/` branches only) | Not fully verified |
| Merge, rebase, force-push, delete a branch | **Not supported anywhere** | **Not supported** | By design |
| Open a pull request | Refused (`POST /api/pull-requests` → 403) | Mock provider; GitHub provider off (out of scope) | By design |

## Branch safety

| Protection | Package workflow | Track layer |
|---|---|---|
| Branch name rule | Patch branches must start with `upstream/`, use safe characters, and differ from the target (`validate_patch_branch`) | Working branches must start with `apm/` (config validation and `_require_working` at every write) |
| Target untouched | Branch is created from the target's tip and the target is never checked out by name | The protected tip is only fetched into `refs/apm/origin`; never a local branch, never pushed |
| Stale selection | The cherry-pick needs the preview's `expected_base_sha`. A moved target → `BASE_MOVED` (409); a commit no longer missing → `STALE_SELECTION` | The base SHA is recorded at branch prep; each pick advances a stored checkpoint |
| Push gate | `APM_ALLOW_PUSH` on one host + `APM_API_TOKEN` | Config flag + `APM_ALLOW_PUSH`; off as shipped |
| Force | Never: a destination that is not an ancestor rejects the push | Never |

## Package workflow: preview and cherry-pick

1. **Preview** (`POST /api/patches/preview`).
   - A fresh throwaway workspace fetches the target branch and the upstream ref.
   - The selected commits are applied oldest first (`cherry-pick -x`).
   - **The series stops at the first conflict** and reports the commit and the conflicting files.
   - The outcome is `CLEAN`, `CONFLICT`, `EMPTY`, `FAILED` or `VALIDATION_FAILED`, plus `base_sha`.
   - Nothing is written.
2. **Cherry-pick** (`POST /api/patches/cherry-pick`, with `expected_base_sha` from the preview).
   - The same steps run on a new branch.
   - With `push: true` (token + `APM_ALLOW_PUSH`), the branch is pushed.
   - The result carries a PR title, a body and a GitHub compare link. A person opens the PR from that link.

## Track layer: working-branch preparation

```mermaid
sequenceDiagram
  participant O as Owner
  participant A as API
  participant DB as SQLite
  participant W as Worker (lease track:rt3)
  participant G as Worker clone (rt3/linux)
  O->>A: approve CHERRY_PICK for batch 1
  A->>DB: decision + audit
  W->>DB: batch 1 at BRANCH_PREP, approval present
  W->>G: fetch refs/heads/RT3 and the upstream branch
  W->>G: git checkout -B apm/rt3/linux/batch-0001 <RT3 tip>
  W->>DB: base_sha = checkpoint = head = RT3 tip, stage PASSED
  loop each selected commit, upstream order
    W->>G: git cherry-pick -x <sha>
    alt applied
      W->>DB: item APPLIED, picked sha, checkpoint advanced
    else conflict
      W->>G: git cherry-pick --abort
      W->>DB: item CONFLICT + files (park), or stage FAILED and batch BLOCKED (stop)
    else empty
      W->>G: abort
      W->>DB: item EMPTY, update DUPLICATE
    else error
      W->>G: abort
      W->>DB: stage FAILED with git's last lines
    end
  end
  W->>DB: stage PASSED or PASSED_WITH_WARNINGS (conflicts parked)
```

### Conflict handling

| Policy (`update_policy.on_conflict`) | Behaviour |
|---|---|
| `park` (default) | The conflicting commit is set aside with its file list and the rest continue. The stage ends `PASSED_WITH_WARNINGS`. Parked commits are listed for an engineer |
| `stop` | The batch stops (`BLOCKED`). Commits applied so far are kept. An operator chooses **Skip conflicts** (continue without them), **Roll back** or **Cancel** |

### Recovery, rollback, idempotency

| Situation | Behaviour | Test |
|---|---|---|
| Worker crashed mid-series | On resume the branch is reset to the last recorded checkpoint (`checkout_at`), and only commits without a stored result are re-picked. Nothing is applied twice | `test_automation_pipeline.py::test_a_crash_mid_cherry_pick_resumes_from_the_last_recorded_commit` |
| Rollback | Working branch reset to `base_sha`, results cleared, re-run from branch prep (`apm/` branch only) | `::test_rollback_resets_only_the_working_branch_and_reruns` |
| Cancel | Recorded in the request; the worker withdraws open approvals and returns the updates to candidates | `::test_cancel_stops_the_build_withdraws_approvals_and_frees_the_updates` |
| Extra worker ticks | No new rows while waiting | `::test_extra_ticks_while_waiting_change_nothing` |

### Cherry-pick history

`batch_items` keeps one row per commit and batch: position, result (`APPLIED`, `CONFLICT`,
`EMPTY`, `ERROR`, `SKIPPED`), picked SHA, conflict files, error text and time. Each commit is
recorded with `-x` (`(cherry picked from commit …)`), so later discovery recognises it.

## Known gaps

- **Rollback reuses old results.** After a rollback, earlier stage results tied to the old branch head can be reused (verification finding; [17](17-limitations-and-open-questions.md)).
- **Rollback runs git in the request.** `rollback` resets the working branch inside the HTTP request instead of in the worker.
- **No conflict resolution inside APM.** Parked commits must be resolved by an engineer outside APM; there is no "upload resolved commit" step. **Planned:** decide whether it is needed.
- **No validation commands.** None are configured for either layer, so "clean" means "git applied it", not "it builds".
- **Push is off for tracks.** Working branches exist only in the worker's clone until push is enabled for a bot identity (**Blocked**).
