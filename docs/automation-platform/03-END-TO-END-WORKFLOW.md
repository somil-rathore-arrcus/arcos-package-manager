# 03 · End-to-end workflow

How one upstream fix travels from `linux-6.1.y` to a merged change on RT3 or ST7, as the code does it
today. Every step writes a stored status with timestamps; nothing is "ready" unless the stored results
say so.

## The lifecycle

| # | Stage (code name) | Who acts | What is recorded | Status |
|---|---|---|---|---|
| 1 | Upstream monitoring (`MONITORING`) | Worker, on schedule or on request | `runs` row: QUEUED → RUNNING → SUCCEEDED/FAILED, summary counts | Implemented and tested |
| 2 | Update discovery + analysis (`ANALYSIS`) | Worker | one `updates` row per (track, component, sha): CVEs, priority, duplicate status, relevance, status | Implemented and tested |
| 3 | Batch proposal | Worker (auto-propose) or an operator | `batches` + `batch_items`; updates move to `SELECTED` | Implemented and tested |
| 4 | Selection approval (`SELECTION_APPROVAL`) | Track approver | `approvals` UPDATE_SELECTION | Implemented and tested |
| 5 | Branch preparation (`BRANCH_PREP`) | Worker, after CHERRY_PICK approval | `apm/<track>/<component>/batch-NNNN` created at the protected tip; `base_sha` stored | Implemented and tested (local git) |
| 6 | Cherry-pick + conflict detection (`CHERRY_PICK`) | Worker | per commit: APPLIED / CONFLICT (+files) / EMPTY / ERROR; checkpoint SHA after each success | Implemented and tested (local git) |
| 7 | Jenkins / SIT build (`BUILD`) | Worker (optional BUILD approval) | `builds` row: job, params, queue id, build number, status, log excerpt, artifacts, failure category | Mocked (Jenkins adapter: Implemented, not externally verified) |
| 8 | Automated testing (`TESTING`) | Worker | `test_results` per stage and attempt | Mocked (builtin checks are real) |
| 9 | QA validation (`QA`) | QA owner | QA_ACCEPTANCE approval + QA `test_results` row | Implemented and tested |
| 10 | Consolidated PR preparation (`PR_PREPARATION`) | Worker builds the payload; approver approves PR readiness | `pull_requests` PREVIEW → READY/OPEN | Implemented and tested (mock provider) |
| 11 | Owner review (`OWNER_REVIEW`) | Track owner records APPROVED / CHANGES_REQUESTED | `pull_requests.review_status`, audit | Implemented and tested |
| 12 | Human merge approval (`MERGE`) | Track approver (comment required) | MERGE approval; batch `MERGE_APPROVED` | Implemented and tested |
| 13 | Merge | **A person**, on GitHub | `POST /batches/{id}/merged` records it; APM never merges | Implemented and tested (recording only) |

## Flow diagram

```mermaid
flowchart TD
  m["1 Monitoring: fetch upstream and protected branch"] --> a["2 Analysis: CVE, Cc stable, Fixes, relevance, duplicates"]
  a --> p["3 Propose batch (cap per track)"]
  p --> s{"4 Selection approved?"}
  s -->|"no"| rej["Batch REJECTED"]
  s -->|"yes"| cp{"CHERRY_PICK approved?"}
  cp -->|"no"| rej
  cp -->|"yes"| bp["5 Create apm/ working branch at protected tip"]
  bp --> pick["6 Cherry-pick in upstream order"]
  pick -->|"conflict, policy park"| park["Set commit aside, notify, continue"]
  park --> pick
  pick -->|"conflict, policy stop"| blocked["Batch BLOCKED until a person resolves"]
  pick -->|"done, at least one applied"| b["7 Build via SIT builder"]
  b -->|"failure"| bf["Batch FAILED, later stages BLOCKED, notify"]
  b -->|"success"| t["8 Test stages"]
  t -->|"required stage failed"| tf["Batch FAILED, notify"]
  t -->|"passed"| q{"9 QA accepted?"}
  q -->|"rejected"| qf["Batch FAILED"]
  q -->|"accepted"| r{"Readiness gate"}
  r -->|"blocker"| rb["PR_PREPARATION BLOCKED"]
  r -->|"ready"| pr{"10 PR readiness approved?"}
  pr -->|"yes"| ow["11 Owner review"]
  ow -->|"approved"| mg{"12 MERGE approved?"}
  mg -->|"yes"| hm["13 A person merges and records it: MERGED"]
```

## Sequence for one batch

```mermaid
sequenceDiagram
  participant W as Worker
  participant DB as State DB
  participant G as Git provider
  participant A as Approver
  participant J as Builder (mock or Jenkins)
  participant QA as QA owner
  W->>G: discover(track, component)
  G-->>W: commits, patch-ids, references, versions
  W->>DB: insert updates (unique per track+sha)
  W->>DB: create batch, request UPDATE_SELECTION
  A->>DB: approve (API)
  W->>DB: request CHERRY_PICK
  A->>DB: approve (API)
  W->>G: create apm/ branch, cherry-pick each commit
  W->>DB: record each result and checkpoint
  W->>J: trigger build (only configured parameters)
  W->>DB: store queue id / build number
  loop each tick
    W->>J: poll status
  end
  W->>DB: build result, log excerpt, diagnosis
  W->>DB: test stage results
  W->>DB: request QA_ACCEPTANCE
  QA->>DB: accept or reject (API)
  W->>DB: readiness check, PR payload PREVIEW, request PR_READINESS
  A->>DB: approve (re-checked for readiness)
  W->>DB: PR READY or OPEN, then owner review, then MERGE request
  A->>DB: approve merge with a comment
  Note over A: A person merges on GitHub and records it
```

## Batch states

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> WAITING_APPROVAL
  WAITING_APPROVAL --> QUEUED
  WAITING_APPROVAL --> REJECTED
  QUEUED --> RUNNING
  RUNNING --> BLOCKED
  RUNNING --> FAILED
  FAILED --> RUNNING: retry
  BLOCKED --> RUNNING: skip conflicts or retry
  RUNNING --> WAITING_QA
  WAITING_QA --> FAILED
  WAITING_QA --> READY_FOR_REVIEW
  READY_FOR_REVIEW --> IN_REVIEW
  IN_REVIEW --> MERGE_APPROVED
  MERGE_APPROVED --> MERGED: person records merge
  RUNNING --> CANCELLED
  WAITING_APPROVAL --> CANCELLED
  MERGED --> [*]
  REJECTED --> [*]
  CANCELLED --> [*]
```

(`BatchStatus` in `src/apm/automation/enums.py`. A rollback sends any open batch back to `QUEUED` at
`BRANCH_PREP`.)

## Stage statuses

Each stage row (`stage_runs`) carries one of: `PENDING`, `WAITING_APPROVAL`, `RUNNING`, `PASSED`,
`PASSED_WITH_WARNINGS` (e.g. conflicts parked, optional test failed), `FAILED`, `SKIPPED`, `BLOCKED`
(an earlier required stage failed), `CANCELLED`. Each has `attempt`, `started_at`, `finished_at`,
`heartbeat_at`, `summary`, `failure_reason`, `details`.

## The "never ready unless passed" rule

`readiness.evaluate()` (`src/apm/automation/readiness.py`) requires all of:
selection approved · cherry-pick stage passed · at least one commit applied · (optionally) no parked
conflicts · latest build `SUCCESS` and of the current head · every **required** test stage `PASSED` in
the latest attempt · QA `PASSED` when QA is required. It runs before the PR readiness request and again
when someone approves it (`Orchestrator.check_pr_ready`). Tested by
`test_a_failed_required_test_blocks_readiness`, `test_qa_is_a_human_decision_and_its_absence_blocks_readiness`
and `test_pr_readiness_cannot_be_approved_once_a_result_regresses`.

## What is real and what is simulated in the local demo

| Step | Local demo | Production path |
|---|---|---|
| Discovery, analysis, duplicates, cherry-pick | Real git on local sandbox repos | Same code; **Blocked by external access** (GitHub) |
| Build | `MockBuilder` (wall-clock, scripted outcomes) | `JenkinsBuilder` — Implemented, not externally verified |
| Unit / integration / sanity tests | `MockRunner` (labelled "simulated") | `JenkinsJobRunner` — Implemented, not externally verified; suites not named (Proposed) |
| QA | Human decision through the dashboard | Same |
| PR | `MockPullRequestProvider` (`MOCK-<id>`) | GitHub adapter off; person opens from compare link |
| Notifications | Mock channel (outbox table) | Slack/SMTP adapters off |
