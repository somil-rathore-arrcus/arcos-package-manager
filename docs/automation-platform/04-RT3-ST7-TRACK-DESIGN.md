# 04 · RT3 / ST7 track design

## What RT3 and ST7 are (evidence from the read-only investigation, 2026-11-17)

| | RT3 | ST7 |
|---|---|---|
| Meaning | 3rd ARCoS **R** release train (not PREEMPT_RT) | 7th ARCoS **S** release train |
| Release label | R8.7.1A (Arrcus CI mapping `JIRA_MARKING_RT3`) | **Unconfirmed** |
| Kernel | 6.1.55 | 6.1.164 (Jenkins ST7 build #30 packages) |
| Upstream it should follow | `linux-6.1.y` stable | `linux-6.1.y` stable |
| Gap to 6.1.192 (2026-11-06) | 137 releases, 27,015 commits (71 mention a CVE) | 28 releases, 9,187 commits (17 mention a CVE) |
| Repository / branch | `Arrcus/linux`, branch `RT3` | `Arrcus/linux`, branch `ST7` — **Unconfirmed** (created after access was lost) |
| Builder | Jenkins `RT3_ARCOS_BUILDER` (~150 min) | Jenkins `ST7_ARCOS_BUILDER` (~111 min) |
| Owners | Managers seen in CI mapping; APM approvers **not named** | **Unconfirmed** |

Sources: `~/apm-analysis/findings/rt3-st7.md`, `findings/environment.md` §4; arrcus_rel commit
`8ca132cb` defines `RT[0-9]` / `ST[0-9]` release branches.

## How a track is modelled

A track is configuration, not code (`config/tracks.yaml`, model in `src/apm/automation/tracks.py`).
Adding ST8 is a YAML change.

| Field | Meaning | Example (RT3) |
|---|---|---|
| `id`, `name`, `release_label`, `description` | Identity and metadata | `rt3`, `RT3`, `R8.7.1A` |
| `components[]` | One per repository the track follows (kernel or package) | `linux` |
| `components[].repository` / `protected_branch` | The fork and the branch APM must never write | `Arrcus/linux` / `RT3` |
| `components[].upstream_repository` / `upstream_branch` | What to follow | linux-stable / `linux-6.1.y` |
| `components[].current_version` / `target_version` | Documented values; live values are read from `Makefile` (kernel) or `debian/changelog` (package) | `6.1.55` / TODO |
| `working_branch_template` | Where APM writes; must start with `apm/` | `apm/{track}/{component}/batch-{batch_number:04d}` |
| `monitoring` | `interval_minutes`, `max_commits_per_run` | 360, 2000 |
| `update_policy` | `mode` (security / catch-up), `min_priority`, `max_commits_per_batch`, `on_conflict` (park / stop), `relevance` path filters | security, HIGH, 25, park |
| `build` | Job name, **only** the parameters to send, timeout, retries, artifact path | `RT3_ARCOS_BUILDER` |
| `tests.stages[]` | Ordered stages, `required`, `runner`, `owner` | build/package/kernel validation, unit, integration, sanity, QA |
| `approvals.required` | Which actions wait for a human; MERGE cannot be turned off | all but BUILD default on |
| `owners` | `approvers`, `qa`, `operators`, `resolvers` | placeholders |
| `notifications` | Email list, Slack channel, enabled events | TODO |
| `pull_request.jira_key` | Arrcus CI needs a Jira id in the title | `TODO-JIRA` |
| `todo[]` | Free-text open questions shown on the dashboard | |

## Isolation between RT3 and ST7

| Guarantee | How | Status |
|---|---|---|
| Separate state | Every `updates`, `batches`, `runs`, `approvals` row carries `track_id`; unique key `(track_id, component, sha)` | Implemented and tested |
| Separate execution | Worker lease lock per track (`track:rt3`, `track:st7`); a failure in one track does not stop the other (`Worker.tick`) | Implemented and tested (`test_two_workers_never_work_the_same_track_at_once`) |
| No shared batches | `create_batch` refuses updates from another track ("tracks never share a batch") | Implemented and tested |
| No shared protected branch | Config validation refuses two tracks with the same (repository, protected branch) | Implemented and tested |
| Separate clones | Worker clones live at `<workspace>/automation/<track>/<component>` | Implemented and tested |
| Separate owners | Only a track's own approvers / QA may decide its approvals | Implemented and tested (`test_only_the_tracks_own_approvers_may_decide`) |
| Separate working branches | `apm/rt3/...` vs `apm/st7/...`; numbering per track | Implemented and tested |

In the sandbox the same upstream fix behaves differently per track — e.g. the tcp fix is a CRITICAL
candidate for RT3 but already present (patch-id) on ST7 (`test_discovery_classifies_each_track_independently`).

## Branch rules

```mermaid
flowchart LR
  up["linux-6.1.y (upstream, fetched only)"]
  prot["RT3 / ST7 (protected, fetched only)"]
  work["apm/rt3/linux/batch-0001 (the only branch APM writes)"]
  prot -->|"created at the tip"| work
  up -->|"cherry-pick -x"| work
  work -.->|"PR, merged by a person"| prot
```

- Branches under `apm/` are the only ones created, reset or pushed (`_require_working`).
- Push needs `integrations.git.push: true` **and** `APM_ALLOW_PUSH=1`; it is never forced
  (`GitWorkspace.push_commit`).
- A protected branch inside `apm/` is refused by config validation.

## Update policy per track: proposal only

| Track | Shipped config | Meaning | Status |
|---|---|---|---|
| RT3 | `mode: security`, `min_priority: HIGH` | Propose CVE and `Cc: stable` fixes only | **Pending approval** (decision D1) |
| ST7 | `mode: catch-up` | Propose every relevant commit, including stable release commits | **Pending approval** (decision D1) |

These are the recommendations of the design pack, written into config so the code can run. They are
not approved company decisions. Changing them is a one-line config change.

## What the shipped `config/tracks.yaml` leaves as TODO

`apm automation check-config` lists them:

| Track | Unconfirmed value | Why |
|---|---|---|
| RT3 | `components[0].target_version` | Target not decided |
| RT3 | `build.parameters.BRANCH` | Unknown whether the builder accepts an `apm/` kernel branch or needs an `arrcus_rel` manifest branch (the kernel is a submodule) |
| RT3 | `pull_request.jira_key` | Jira id rule per batch not agreed |
| ST7 | `release_label`, `components[0].protected_branch`, `target_version`, `build.parameters.BRANCH`, `pull_request.jira_key` | Branch created after access loss; owners and label unknown |

A TODO build parameter makes the build stop **before** anything is sent
(`providers/sit.py`, tested by `test_sit_mapping_renders_templates_and_refuses_todo_values`).

## Interaction with existing Arrcus CI (to agree, not built)

| Arrcus rule (from investigation) | Effect on APM | Status |
|---|---|---|
| `description.yml`: PR body needs `Problem Description :`, `Root Cause :`, `Fix Details :` | APM's PR body always has them | Implemented and tested |
| `checker_jira.yml`: Jira id in the title for RT/ST trains | Title starts with `pull_request.jira_key`; TODO until agreed | Pending approval |
| `auto_cherry_pick.yml`: a merge into RT*/ST* triggers Jenkins `CHERRY_PICK_JOB` into other branches (RT3 → aminor) | A merged APM batch would fan out; owners must agree first | Pending approval |
