# 11 · Consolidated PR and merge workflow

One pull request per **batch** (one track, one component), never one per commit. APM prepares it,
people review it, a person merges it. **APM has no merge operation anywhere.**

Code: `PullRequestManager` (`src/apm/automation/pull_requests.py`), providers
(`src/apm/automation/providers/pr.py`), stages `_pr`, `_owner_review`, `_merge` and `record_merged`
in `src/apm/automation/orchestrator.py`.

## Batching

| Rule | Where | Status |
|---|---|---|
| Separate batches per track and per component | `create_batch`, `propose` | Implemented and tested |
| Cap per batch: `update_policy.max_commits_per_batch` (25 shipped, max 500) | `tracks.py`, `create_batch` | Implemented and tested |
| Auto-proposal picks the most important candidates up to the cap, then cherry-picks them in upstream order | `DiscoveryService.proposable` | Implemented and tested |
| One open batch per component at a time for auto-proposal; operators can create more by hand | `Orchestrator.propose` | Implemented and tested |
| Weekly batching and "critical CVE immediately" timing | — | Proposed (decision D6) |

## Lifecycle

```mermaid
stateDiagram-v2
  [*] --> PREVIEW: readiness passed, payload built
  PREVIEW --> READY: PR_READINESS approved, no provider creates PRs
  PREVIEW --> OPEN: PR_READINESS approved, provider created it (mock today)
  READY --> IN_REVIEW
  OPEN --> IN_REVIEW
  IN_REVIEW --> MERGE_APPROVED: owner review APPROVED, then MERGE approved
  MERGE_APPROVED --> MERGED: a person merged and recorded it
  PREVIEW --> CLOSED: batch rejected or cancelled
  IN_REVIEW --> CLOSED
  MERGED --> [*]
```

Order enforced: integration (cherry-pick) → build → tests → QA (if required) → readiness check → PR
readiness approval → PR created/ready → owner review → MERGE approval → human merge.

## Payload

Built only from stored results, so the description can only say what actually happened
(`PullRequestManager.payload`):

| Part | Content |
|---|---|
| Title | `<jira_key> [RT3] linux: N upstream fixes from linux-6.1.y (batch K) - M CVEs` |
| `Problem Description :` | Track, current version, number of missing commits, CVE list |
| `Root Cause :` | The protected branch has not taken these fixes; found by monitoring under policy X |
| `Fix Details :` | Branch and base SHA; table of applied commits (SHA, subject, priority, CVEs) |
| Conflicts | "Not included - cherry-pick conflict" with files |
| Already present | Commits skipped as empty |
| Build | Provider, job, number, status, URL |
| Tests | Stage, required, status, summary |
| QA | Status and who accepted |
| Approvals | Each approval and who decided |
| Safety | Protected branch untouched; APM never merges; Jira TODO note; auto-cherry-pick warning |
| Structured fields | `commits`, `conflicts`, `cves`, `build_status`, `tests`, `qa_status`, `compare_url` |

The three section headers match the Arrcus `description.yml` check found in the investigation. The
Jira id comes from `pull_request.jira_key` (`TODO-JIRA` until agreed — **Pending approval**).
Tested by `test_the_consolidated_pr_reports_what_actually_happened`.

## Providers

| Provider | Behaviour | Default | Status |
|---|---|---|---|
| `mock` | Records `MOCK-<batch_id>` in the database; sends nothing | **yes** (shipped and sandbox) | Mocked |
| `github` | `POST /repos/{owner}/{repo}/pulls` as a **draft**, `maintainer_can_modify: false` | off | Implemented, not externally verified |
| none enabled | PR stays `READY` with the pre-filled compare link (v1's `pull_request_link`); a person opens it | — | Implemented and tested |

The GitHub provider is built only when **all three** hold: `integrations.pull_requests.provider:
github` and `enabled: true` in config, `APM_AUTOMATION_ALLOW_PR_CREATE=1` on the host, and a token in
`APM_AUTOMATION_GITHUB_TOKEN`. Otherwise a `DisabledPullRequestProvider` explains why
(`test_github_pull_requests_are_off_unless_every_switch_is_on`). Using it is **Pending approval**:
the user's standing rule is that no PR is created, and an approved bot identity does not exist yet.

## Owner review and merge

| Step | Who | API | Rule |
|---|---|---|---|
| Owner review | A track approver | `POST /batches/{id}/review` `{decision: APPROVED or CHANGES_REQUESTED}` | Only owners of that track; CHANGES_REQUESTED blocks the batch |
| Merge approval | A track approver | `POST /approvals/{id}/approve` with a **required comment** | MERGE approval cannot be disabled in config |
| Merge | A person on GitHub | — | APM does not and cannot merge |
| Record the merge | A track approver | `POST /batches/{id}/merged` `{merge_sha, comment}` | Only after MERGE approval; batch → MERGED, updates → MERGED |

```mermaid
sequenceDiagram
  participant W as Worker
  participant O as Track owner
  participant GH as GitHub (person)
  W->>W: readiness passed, PR PREVIEW, request PR_READINESS
  O->>W: approve PR readiness (re-checked)
  W->>W: PR READY or OPEN, batch READY_FOR_REVIEW
  O->>W: record review APPROVED
  W->>W: request MERGE
  O->>W: approve merge with comment
  W->>W: batch MERGE_APPROVED (still not merged)
  O->>GH: merge the PR
  O->>W: record merged (merge SHA)
  W->>W: batch MERGED
```

`test_merge_is_approved_by_a_human_and_never_performed_by_apm` checks that after MERGE approval the
batch is `MERGE_APPROVED`, the sandbox fork's `RT3` is unchanged, and only `record_merged` makes it
`MERGED`.

## Known gaps

| Item | Status |
|---|---|
| Reading real review state / CI checks from GitHub | Proposed (v1 has read-only PR detection; not wired in) |
| Jira ticket per batch | Pending approval |
| Effect of Arrcus auto-cherry-pick after merge into RT3 | Pending approval (agree with CI owners) |
| Pushing the working branch so a PR can be opened | Blocked by external access |
