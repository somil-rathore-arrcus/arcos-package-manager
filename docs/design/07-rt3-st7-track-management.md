# 07 · RT3 and ST7 release-track management

## What RT3 and ST7 are

RT3 and ST7 are ARCoS **release trains**, not kernel flavours. "RT" is **not** PREEMPT_RT.
Evidence comes from the read-only investigation (`~/apm-analysis/findings/rt3-st7.md`):

| | RT3 | ST7 |
|---|---|---|
| Release label | R8.7.1A (confirmed) | S train; label **Unconfirmed** |
| Kernel | 6.1.55 (confirmed from the branch `Makefile` and builder output) | 6.1.164 (confirmed from builder output) |
| Follows | `linux-6.1.y` stable | `linux-6.1.y` stable |
| Branch in `Arrcus/linux` | `RT3` (confirmed) | `ST7` **Unconfirmed**: the branch was created after GitHub access was lost |
| Owners | **Unconfirmed** | **Unconfirmed** |

## Two layers, two models

| Layer | Unit of work | Track-aware? |
|---|---|---|
| Package workflow | A Debian release (`bookworm`, `trixie`) and one package branch (for example `aminor`) | **No.** It works per Debian release and branch; RT3/ST7 are not modelled. In `config/packages.yaml` the `linux` package uses `aminor` for both releases |
| Release-track layer | A track (RT3, ST7) and one component (`linux` or a package) | **Yes.** Everything in this document applies to this layer |

## Track configuration (`config/tracks.yaml`)

Validated by `automation/tracks.py` when it loads (`apm automation check-config` prints the result and
every TODO).

| Key | Meaning | RT3 (shipped) | ST7 (shipped) |
|---|---|---|---|
| `name`, `release_label` | Display | `RT3`, `R8.7.1A` | `ST7`, `TODO: S-train label` |
| `components[].repository` | The Arrcus fork | `ssh://git@github.com/Arrcus/linux.git` | same |
| `components[].protected_branch` | Release branch; **never written** | `RT3` | `TODO-confirm: ST7` |
| `components[].upstream_repository` / `upstream_branch` | What to follow | kernel.org stable / `linux-6.1.y` | same |
| `components[].current_version` / `target_version` | Documented values (the live ones are read from the repository) | `6.1.55` / TODO | `6.1.164` / TODO |
| `working_branch_template` | Where automation may write | `apm/{track}/{component}/batch-{batch_number:04d}` | same |
| `update_policy.mode` | `security` (CRITICAL/HIGH only) or `catch-up` (every relevant commit) | `security` (pending decision) | `catch-up` (pending decision) |
| `update_policy.max_commits_per_batch`, `on_conflict` | Batch cap; `park` or `stop` | 25, `park` | 25, `park` |
| `update_policy.relevance` | Paths to ignore or include | `Documentation/`, `sound/`, `drivers/gpu/`, `drivers/staging/` (placeholder) | same |
| `approvals.required` | Which gates need a human | all six on; MERGE cannot be turned off | same |
| `owners.approvers / qa / operators` | Who may decide | placeholders `@example.invalid` | placeholders |
| `pull_request.jira_key` | Arrcus CI needs a Jira id in PR titles | `TODO-JIRA` | `TODO-JIRA` |
| `build`, `tests`, `notifications` | Out-of-scope stages | `RT3_ARCOS_BUILDER` (never triggered) | `ST7_ARCOS_BUILDER` (never triggered) |
| `integrations.git.mode` | `disabled` (shipped) or `local` | `disabled`: no git command reaches any repository | |

Package components may be added per track (the sandbox has `iproute2` on RT3). The production
config lists only the kernel.

## Separation rules (enforced in code)

| Rule | Enforcement | Test |
|---|---|---|
| Working branches live under `apm/` | `Track._safety` refuses a template whose result does not start with `apm/` | `test_automation_config.py::test_working_branches_must_live_under_apm` |
| A protected branch may not be under `apm/` | `Track._safety` | `::test_a_protected_branch_inside_apm_is_refused` |
| Two tracks may not share a protected branch of the same repository | `AutomationConfig._unique` | `::test_tracks_may_not_share_a_protected_branch` |
| Working branches are per track and component | Template includes `{track}` and `{component}` | `::test_working_branch_names_are_per_track_and_component` |
| Updates belong to one track | Unique `(track_id, component, sha)`; discovery writes per track | `test_automation_pipeline.py::test_discovery_classifies_each_track_independently` |
| A batch never mixes tracks or components | `Orchestrator.create_batch` refuses with 400 "tracks never share a batch" | `::test_an_update_cannot_join_two_batches_or_cross_tracks`; API `::test_requests_are_validated` |
| An update is in at most one open batch | `batch_id` check under a transaction | same test |
| Approvers are per track | `AuthService.may_approve` requires the identity in that track's `owners` | `::test_only_the_tracks_own_approvers_may_decide` |
| Separate git clones per track | Worker clone path `<workspace>/automation/<track>/<component>` | `test_automation_pipeline.py::test_cherry_pick_applies_on_a_working_branch_and_parks_the_conflict` |
| Separate worker leases | Lease `track:<id>`; one track can run while the other is locked | `::test_two_workers_never_work_the_same_track_at_once` |
| The protected branch is never written | `_require_working()` before checkout, cherry-pick and push; only `refs/apm/origin` holds the protected tip | `::test_cherry_pick_applies_on_a_working_branch_and_parks_the_conflict` (asserts the fork's RT3 tip is unchanged), `::test_merge_is_approved_by_a_human_and_never_performed_by_apm` |
| Pause one track only | `tracks.paused`; the worker skips discovery and proposals for that track | `test_automation_recovery.py::test_a_paused_track_is_neither_monitored_nor_proposed` |

All of these are **Implemented, not fully verified**: they are tested on local fixtures, never on
the real `Arrcus/linux`.

## Independent flows

```mermaid
flowchart TB
  up[("linux-6.1.y (shared upstream)")]
  subgraph RT3["Track RT3 (security mode)"]
    r1["Discover: linux-6.1.y ^RT3"] --> r2["Analyse: CRITICAL / HIGH candidates"]
    r2 --> r3["Batch rt3 #N - selection approval (RT3 owners)"]
    r3 --> r4["Working branch apm/rt3/linux/batch-000N from the RT3 tip"]
    r4 --> r5["Cherry-pick, conflicts parked, history per batch"]
  end
  subgraph ST7["Track ST7 (catch-up mode)"]
    s1["Discover: linux-6.1.y ^ST7"] --> s2["Analyse: every relevant commit"]
    s2 --> s3["Batch st7 #M - selection approval (ST7 owners)"]
    s3 --> s4["Working branch apm/st7/linux/batch-000M from the ST7 tip"]
    s4 --> s5["Cherry-pick, conflicts parked, history per batch"]
  end
  up --> r1
  up --> s1
  r4 -.->|"never writes"| P1[("RT3 protected")]
  s4 -.->|"never writes"| P2[("ST7 protected")]
```

## Track state and status

| State | Where | Shown |
|---|---|---|
| Live tips, versions, missing count, last check | `tracks.state_json` (per component) | Tracks page, `GET /automation/tracks/{id}` |
| Paused, last/next discovery | `tracks` columns | Tracks page |
| Updates and their status | `updates` (per track) | Discovery page |
| Batches, stages, working branch, base/head SHAs | `batches`, `stage_runs` | Pipeline page |
| Approval state and history | `approvals` (per batch, with `track_id`) | Approvals page |
| Cherry-pick history | `batch_items` (result, picked SHA, conflict files, time) | Pipeline page |
| Who did what | `audit` | Logs and audit |

## Verified vs assumed

| Item | Confidence |
|---|---|
| RT3 = R8.7.1A, kernel 6.1.55, branch `RT3` | Confirmed by evidence |
| ST7 kernel 6.1.164 | Confirmed by builder output |
| ST7 branch name, base, owners, label | **Unconfirmed** (TODO in config) |
| RT3 security-only / ST7 catch-up | **Proposal, pending decision** |
| Relevance paths | **Placeholder** |
| Target versions | **Pending decision** |
| Whether the Arrcus builder accepts an `apm/` kernel branch | **Unconfirmed** (out of scope here) |
