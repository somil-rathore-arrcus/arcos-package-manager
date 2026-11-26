# 10 · Testing and QA workflow

Code: `TestOrchestrator` (`src/apm/automation/testing.py`), runners
(`src/apm/automation/providers/test_runners.py`), QA handling in `Orchestrator._qa`
(`src/apm/automation/orchestrator.py:515`).

## Stages

Configured per track in `tests.stages` (order matters). Default:

| # | Stage | Default runner | Required | What it checks | Status |
|---|---|---|---|---|---|
| 1 | `build_validation` | builtin | yes | The latest build is `SUCCESS` | Implemented and tested |
| 2 | `package_validation` | builtin | yes | Expected artifacts exist (`*.deb` for a kernel) | Implemented and tested |
| 3 | `kernel_validation` | builtin | yes | Version readable at the working-branch head and not lower than the base; protected branch not moved by APM | Implemented and tested |
| 4 | `unit_tests` | mock | yes | Simulated (labelled "simulated") | Mocked |
| 5 | `integration_tests` | mock | yes | Simulated | Mocked |
| 6 | `sanity_tests` | mock | **no** | Simulated | Mocked |
| 7 | `qa_validation` | manual | yes | A QA owner's decision | Implemented and tested |

Runners: `builtin` (APM checks what it can see), `mock` (configured outcome), `jenkins` (a Jenkins job,
via the same builder provider; falls back to mock while `integrations.tests.provider` is `mock`),
`manual` (a person). The real test suites to run (kselftest, LTP, Arrcus Stability suite, boot tests)
are **not named yet** — **Proposed**; the investigation found no kernel test runner in Arrcus CI and
`Stability_Common_Tests_Suite` last succeeded on 2025-04-30.

## Statuses and what each row stores

Statuses: `PENDING`, `RUNNING`, `PASSED`, `FAILED`, `SKIPPED`, `BLOCKED`.

Each `test_results` row: `stage`, `attempt`, `required`, `runner`, `status`, `started_at`,
`finished_at`, `summary`, `failure_reason`, `logs`, `owner`, `passed` / `failed` / `skipped` counts,
`external_url`, `recorded_by` (QA), and runner `state` (e.g. a Jenkins queue id, so a restarted worker
polls the same job).

## Blocking rules

```mermaid
flowchart LR
  bv["build_validation"] --> pv["package_validation"] --> kv["kernel_validation"] --> ut["unit_tests"] --> it["integration_tests"] --> st["sanity_tests (optional)"]
  st --> qa["QA stage"]
  ut -.->|"required stage FAILED"| bl["later stages BLOCKED, batch FAILED, tests_failed notification"]
  st -.->|"optional stage FAILED"| warn["TESTING = PASSED_WITH_WARNINGS, flagged in the PR"]
```

| Rule | Test |
|---|---|
| A failed **required** stage marks every later stage BLOCKED and fails the batch | `test_a_failed_required_test_blocks_readiness` |
| A failed **optional** stage is recorded; TESTING becomes PASSED_WITH_WARNINGS | `test_an_optional_failure_warns_without_blocking` |
| Readiness requires every required stage PASSED in the **latest** attempt | `readiness.py` |
| Retry creates a new attempt for all stages; the old attempt stays in history | `Orchestrator.retry`, `TestOrchestrator.start_new_attempt` |

## QA is a separate stage, decided by a person

- When the batch reaches QA, APM opens a QA row (`RUNNING`, "waiting for a QA decision") and a
  `QA_ACCEPTANCE` approval request for the track's `owners.qa`. The batch shows `WAITING_QA`.
- APM never assumes QA passed. Extra worker ticks change nothing
  (`test_qa_is_a_human_decision_and_its_absence_blocks_readiness`).
- A QA owner accepts or rejects in the Approval Center or with `POST /batches/{id}/qa`
  (`{"result": "PASSED" | "FAILED", "comment": "..."}`). The QA row records `recorded_by`, the summary
  and the rejection reason.
- Only someone with the `qa` role **and** listed in the track's `owners.qa` may decide; an approver
  cannot.
- A QA rejection fails the batch at QA; `retry` opens a new QA attempt and a new request (the old
  decision is superseded).
- A `mock` QA runner exists for automated demos and is labelled "simulated QA result".

```mermaid
sequenceDiagram
  participant W as Worker
  participant DB as State DB
  participant Q as QA owner
  W->>DB: QA row RUNNING, request QA_ACCEPTANCE, batch WAITING_QA
  Note over W,DB: worker waits, nothing assumed
  Q->>DB: POST /batches/{id}/qa PASSED with comment
  W->>DB: QA row PASSED (recorded_by), qa_completed notification
  W->>DB: move to PR_PREPARATION
```

## Owners per stage

`owner` on each stage (e.g. `sit-team@example.invalid` for sanity in the sandbox) is stored on the row
and shown on the dashboard. Real owners are **Pending approval**.

## What is real vs simulated

| Part | Status |
|---|---|
| Stage ordering, blocking, attempts, readiness | Implemented and tested |
| Builtin checks | Implemented and tested |
| Unit / integration / sanity results | Mocked |
| Jenkins test-job runner | Implemented, not externally verified |
| QA as a human approval | Implemented and tested |
| Real kernel test suites and a QA system integration | Proposed |
