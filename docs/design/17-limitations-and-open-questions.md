# 17 · Known limitations and open questions

## Known defects (verified 2026-11-23, not yet fixed)

These were found by an independent review of the code against the documentation. Each was then
confirmed against the source during the review; K6 was also reproduced by running the code. None
is fixed yet: this design phase does not change code.

| # | Defect | Where | Effect | Fix |
|---|---|---|---|---|
| K1 | **A rollback can reuse results recorded for the old branch head.** After `rollback`, the build, test attempt and QA rows of the previous run are still "latest" and are reused | `orchestrator.py` `rollback`; `builds.py` `step`; `testing.py` `step`; `_qa` | A re-prepared branch can show stages passed that never ran on it (in the out-of-scope stages today) | Start new attempts for every later stage on rollback; tie results to `head_sha` |
| K2 | **Approval requests can be created for a later gate out of order** (`POST /automation/approvals` does not check the current stage) | `service.py` `create_approval`; `orchestrator.py` `_gate` | An early approval can satisfy a later gate without a fresh decision | Accept requests only for the current gate |
| K3 | `retry` at the build stage and `rollback` do work inside the HTTP request (builder call, git reset) | `orchestrator.py` `retry`, `rollback` | Breaks the "API records, worker acts" rule; a slow remote blocks the request | Queue them for the worker |
| K4 | An unknown track in `POST /automation/batches` returns 500 (unhandled `ConfigError`) | `orchestrator.py` `create_batch` | Wrong status code | Map it to 404 |
| K5 | When patch-id cannot be computed, commits are still reported `UNIQUE` | `analysis.py` `_duplicate` | A duplicate can look new (the reason is recorded only in the track state) | Use `DuplicateStatus.UNKNOWN` (exists, unused) |
| K6 | SQLite WAL side files are created 0644 (`state.db` is 0600) | `store.py` | Local users can read state | Restrictive umask |
| K7 | Builtin check "protected branch moved by APM" is hard-coded false | `orchestrator.py` `_testing` | The check can never fail (out-of-scope stage) | Implement or remove |
| K8 | Test-stage `timeout_minutes` is defined but never enforced | `tracks.py`, `testing.py` | A hung external test job would block a batch (out-of-scope stage) | Enforce or remove |

## Missing implementation (application scope)

| Item | Why it matters |
|---|---|
| A configurable end of the track pipeline (stop after cherry-pick plus review) | Phase 1's scope ends there. Today the batch continues into mock build/test/PR stages |
| Track CLI (`discover`, `updates`, `prepare`, `status --track`) | Engineers asked for a minimum-command workflow |
| Tiered backport detection for tracks | Adapted backports look new |
| Conflict-resolution step (record a resolved commit) | Parked conflicts must be handled outside APM |
| Real identity (SSO / team-backed tokens, expiry) | Needed before any shared deployment |
| Kernel CVE data source | Commit messages name CVEs rarely |

## External dependencies and repository permissions

| Dependency | State | Blocks |
|---|---|---|
| Read access to private Arrcus repositories (`arrcus_rel`, `linux`, package forks) | **Lost around 2026-11-12** (the key authenticates; repositories answer "not found") | All real discovery and verification, in both layers |
| A bot identity (read, and push to `apm/*` only if approved) | Not requested yet | Sharing the tool without a person's key |
| Debian archive, salsa, OSV (public) | Reachable | - |
| Branch protection on `RT3`/`ST7` in GitHub | **Unconfirmed** | Nothing in APM; a safety net worth confirming |

## Unverified behaviour

- **The track layer on real repositories:** never run against them; tested on local fixtures only.
- **Kernel-scale timing and memory:** about 27,000 commits for RT3. Unknown.
- **Python 3.12 and the Docker test stage:** not run in this review.
- **The dashboard in a real browser:** not reviewed; only jsdom tests ran.
- **The 55 failures on the VM (2026-11-17):** the same code passes locally. The cause is unconfirmed (likely environmental).

## Technical debt

- **Two persistence styles.** Files for the package workflow, SQLite for tracks.
- **Missing schema safeguards.** No foreign keys; no migration steps beyond a version guard.
- **Short refspecs in the package workflow.** On hosts with `fetch.prune=true`, `refs/apm/*` disappear every second fetch. The track layer is fixed; the package workflow is not.
- **Package-sized comparison limits.** 500 commits, patch-id 2,000/5,000.
- **Out-of-scope scaffolding.** Build/test/PR/notification modules increase the surface to maintain.
- **The package workflow runs long git work inside HTTP requests.** There is a 20-minute client timeout.

## Security concerns

See [12](12-security-and-reliability.md), S1–S9. The most important:
- dev-mode identities are claimed;
- package-workflow writes are open when `APM_API_TOKEN` is unset;
- reads are unauthenticated;
- approval-order enforcement (K2).

## Unclear business requirements

| Question | Why it matters |
|---|---|
| Does "prepare" end at a local working branch, or must the branch be pushed for owners to review? | Push needs a bot identity and an approval; without a push, owners can't see the branch on GitHub |
| Who reviews and merges a prepared branch, and with which Jira id? | Arrcus CI requires a Jira id and three PR-body sections |
| Should RT3 take security fixes only, while ST7 catches up to stable? | Decides the default policy, batch sizes and volume |
| Which kernel paths are relevant to ARCoS? | Relevance filtering quality |

## Decisions requiring guidance

| # | Question | For | Why it matters | Decision needed |
|---|---|---|---|---|
| Q1 | Phase-1 end state of the track workflow | Kuldeep, Yogendra | The code currently continues into out-of-scope stages | Stop after working-branch prep + review? |
| Q2 | Keep, hide or remove the mock build/test/PR/notification scaffolding | Yogendra | Maintenance surface vs future reuse | Keep disabled, hide in UI, or remove |
| Q3 | One persistence layer or two | Yogendra | Consistency vs migration effort | Move the package workflow's mapping and approvals to the store? |
| Q4 | Batch unit: track + component, or track only | Yogendra | Kernel and packages in one review or separate ones | Unit of review |
| Q5 | Approval owners per track and approval granularity (batch vs commit) | Kuldeep | Who is accountable | Named owners; batch-level OK? |
| Q6 | Identity source | Kuldeep, Yogendra | Required before shared use | SSO vs GitHub-team tokens |
| Q7 | RT3/ST7 policies and target versions | Kuldeep + Linux team | Volume and risk | Security-only vs catch-up; targets |
| Q8 | Kernel-scale strategy (per commit vs per stable release) | Yogendra | Performance and reviewability | Discovery granularity for catch-up tracks |
| Q9 | Repository access for a bot account | Kuldeep | Everything real is blocked | Request access; scope (read, `apm/*` push) |
| Q10 | Should reads require an identity? | Kuldeep | Internal data exposure on the network | Open reads vs authenticated reads |

## Corrections needed in `docs/automation-platform`

That earlier document set describes the release-track layer more broadly. An independent
verification on 2026-11-23 checked documents 09, 10, 11, 12 and 14 fully. The remaining documents
(00–08, 13, 15–19) were only partly checked: the other reviewers stopped at an account usage
limit. Corrections found:

| Doc | Claim | Correction |
|---|---|---|
| 14 | 401 code is `AUTH_REQUIRED` | It is `IDENTITY_REQUIRED` |
| 14 | "POST requests never do pipeline work" | `retry` (build) and `rollback` do (K3); `GET /builds/{id}/log` may call the builder |
| 14 | "All routes tested at least through the service layer" | 9 routes are untested ([14](14-testing-strategy.md)) |
| 14 | "Writes in BEGIN IMMEDIATE transactions"; "file mode 0600" | Only batch creation, approvals and locks use transactions; WAL files are 0644 (K6) |
| 14 | ER: `UPDATES ||--o| BATCH_ITEMS` | `||--o{` (an update can appear in several batches over time) |
| 10 | "APM never assumes QA passed" | Not after a rollback (K1); the protected-branch check is hard-coded (K7); test timeouts are not enforced (K8) |
| 09 | "A restart polls, never re-triggers" | A crash between the build-row insert and the trigger leaves no build id; a POST is retried on network errors, so a duplicate trigger is possible |
| 09 | Connection errors are classified INFRASTRUCTURE | `error:` lines match COMPILE_ERROR first; a git "Connection reset" can be misclassified |
| 09 | Jenkins URL | The evidence URL is `http://`; credentials would be sent over HTTP. Require https or an explicit opt-in |
| 11 | "Order enforced: owner review → MERGE approval" | Not enforced for requests created through `POST /approvals` (K2); the PR lifecycle diagram shows a PREVIEW→CLOSED transition that cannot happen |
| 12 | Dedupe key includes the attempt | `pr_ready` and "parked" use constant keys; a second event after a rollback is not sent |
| 09, 10, 11 | Several "Implemented and tested" rows (batch cap, test retry, queue cancel, network-error retries, disabled-Jenkins fallback, PR READY without a provider) | No exercising test. Relabel as "Implemented, not externally verified" or add tests |
