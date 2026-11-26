# 16 · Security and failure recovery

## Security controls

| Control | How | Code | Status |
|---|---|---|---|
| No hard-coded secrets | Config holds env-var **names** only; `.env.example` lists names, no values | `config/tracks.yaml`, `.env.example` | Implemented and tested (`test_the_shipped_config_holds_no_secret_values`) |
| Credentials from the environment only | Jenkins (`APM_JENKINS_USER`, `APM_JENKINS_API_TOKEN`), GitHub (`APM_AUTOMATION_GITHUB_TOKEN`), Slack (`APM_SLACK_WEBHOOK_URL`), SMTP (`APM_SMTP_*`) | provider constructors | Implemented and tested |
| Secrets never served | `/config` shows names; secret values never appear | `service.config_view` | Implemented and tested (`test_the_config_view_shows_names_of_secrets_never_values`) |
| Redaction | Logs, audit details, notification text, build console logs and test logs redacted before they are stored (and again when served): values of env vars named `*TOKEN*`, `*PASSWORD*`, `*SECRET*`, `*WEBHOOK*`, `*API_KEY*`; `token=`/`password:` pairs; `Authorization` headers; GitHub and Slack token shapes; Slack webhook URLs; `user:pass@` URLs; private-key blocks | `src/apm/automation/redact.py` | Implemented and tested |
| Safe defaults | git disabled, mock builder, PR creation off, Slack/email off, push off | `config/tracks.yaml` | Implemented and tested |
| Two switches for anything real | Config flag **and** environment (`APM_ALLOW_PUSH`, `APM_AUTOMATION_ALLOW_PR_CREATE`, credentials) | `service.py`, `providers/pr.py` | Implemented and tested |
| No direct writes to protected branches | `apm/` guard on every write, config validation, push never forced | `providers/git.py`, `tracks.py` | Implemented and tested |
| No automatic merge | No merge method; MERGE approval cannot be turned off and needs a comment | `providers/pr.py`, `tracks.py`, `approvals.py` | Implemented and tested |
| Human approval for protected actions | Approval gates; self-approval refused; only track owners decide | `approvals.py`, `auth.py` | Implemented and tested |
| Role-based authorisation | `viewer`, `operator`, `approver`, `qa`, `admin`; track ownership for approvals | `auth.py` | Implemented and tested — **not production-ready** (below) |
| Audit logging | Every request, decision, batch action, build trigger and pause/resume | `store.audit` | Implemented and tested |
| Hardened containers | Worker overlay: read-only FS, `cap_drop: ALL`, `no-new-privileges`, no ports, config and SSH read-only | `docker-compose.worker.yml` | Implemented, not externally verified (not started) |
| CORS | Automation headers allowed only for configured origins; `*` still refused | `api/main.py` | Implemented and tested (existing v1 tests) |
| State DB file permissions | Created 0600 | `store.py` | Implemented, not externally verified |

## Authentication: what it is and what it is not

| Mode | Mechanism | Use |
|---|---|---|
| `tokens` (default) | Each person has a random token sent as `X-APM-Token`. The server reads only SHA-256 hashes from `APM_AUTOMATION_TOKENS_FILE` (YAML list of `{user, token_sha256}`), compared in constant time. `apm automation hash-token` prints a hash from stdin. | A small, trusted deployment |
| `dev` | The caller **claims** an identity with `X-APM-User`. If `APM_API_TOKEN` is set it is also required. The API, `/overview` and the dashboard say "DEV MODE". | Local development only |

**Not production-ready:** no SSO or LDAP, no token expiry or rotation tooling, no rate limiting, no
session management, tokens issued by hand. Real identity integration is **Proposed**. Reads (GET) are
open, as in v1; restricting reads is **Proposed**.

## Failure handling and recovery

| Failure | Behaviour | Test |
|---|---|---|
| Worker crash mid cherry-pick | Resume resets the `apm/` branch to the last recorded checkpoint, then continues; no commit is picked twice | `test_a_crash_mid_cherry_pick_resumes_from_the_last_recorded_commit` |
| Worker crash during a discovery run | On start, RUNNING runs with no lock holder are closed FAILED; the schedule runs again | `Worker.recover` (tested in `test_automation_recovery.py`) |
| Worker crash during a build | Build id stored before polling; the next worker polls the same build, never re-triggers | `BuildService.trigger` / `poll` design; mock state survives in stored metadata |
| Two workers | Lease lock per track; expired leases can be taken over | `test_two_workers_never_work_the_same_track_at_once`, `test_a_lock_is_exclusive_until_released_or_expired` |
| Exception in one batch | Caught; stage FAILED with the error; later stages BLOCKED; other batches and tracks continue | `Orchestrator.advance`, `Worker.tick` |
| Integration disabled or not configured | Stage FAILED with a clear "integration not available" reason | `test_a_disabled_git_integration_fails_clearly_and_is_not_scheduled` |
| Build timeout | Cancel (if supported), status TIMEOUT, automatic retry once | `test_a_build_past_its_timeout_is_cancelled_and_recorded` |
| Infrastructure build failure | Automatic retry up to `max_retries` | `test_infrastructure_failures_are_retried_automatically_once` |
| Compile / test / QA failure | Batch FAILED, notification; a person retries, rolls back or cancels | `test_a_failed_build_blocks_later_stages_until_a_person_retries` |
| Conflict (stop mode) | Batch BLOCKED, applied work kept; skip, rollback or cancel | `test_stop_on_conflict_blocks_and_skipping_continues` |
| Readiness regresses after the request | PR readiness approval refused | `test_pr_readiness_cannot_be_approved_once_a_result_regresses` |
| Notification channel down | Recorded FAILED; pipeline continues | `test_slack_posts_json_and_a_failure_is_recorded_not_raised` |
| Jenkins 5xx / network error | Retried with backoff; 4xx not retried | `test_jenkins_retries_a_5xx_and_gives_up_on_401` |
| Duplicate API request | `Idempotency-Key` returns the first result; unique keys stop duplicate rows | `test_creating_a_batch_is_idempotent_with_a_key` |
| Newer database schema | Refused, untouched | `test_a_newer_schema_is_refused` |
| Broken automation config | `/api/automation/*` → 503; v1 API keeps working | `test_a_broken_config_disables_automation_but_not_the_rest_of_the_api` |

## Cancellation

`POST /batches/{id}/cancel` sets `cancel_requested`. The worker then: cancels a running build,
marks open stages CANCELLED, withdraws pending approvals, returns the batch's updates to CANDIDATE,
closes the PR record and marks the batch CANCELLED. A batch whose merge is already approved cannot be
cancelled (reject or record the merge instead). Test:
`test_cancel_stops_the_build_withdraws_approvals_and_frees_the_updates`.

## Retry and rollback rules

| Stage failed | `retry` does | Notes |
|---|---|---|
| BRANCH_PREP / CHERRY_PICK | A rollback: re-cut the branch from the current protected tip | Approved CHERRY_PICK stands |
| BUILD | New build attempt | Downstream stages unblocked |
| TESTING | New test attempt (all stages) | Old attempt kept |
| QA | New QA attempt and a new QA_ACCEPTANCE request | Old decision superseded |
| PR_PREPARATION | Re-evaluate readiness; new PR_READINESS request | Old decision superseded |
| OWNER_REVIEW / MERGE | Not retryable | Roll back or cancel |

`rollback` supersedes BUILD, QA, PR_READINESS and MERGE approvals, so an old decision can never
authorise new commits.

## Known security observations outside APM (from the investigation, not fixed here)

| Observation | Status |
|---|---|
| Jenkins allows anonymous read | Pending approval (CI owners) |
| A Jenkins trigger token is hard-coded in an Arrcus GitHub workflow (value not reproduced) | Pending approval (CI owners) |
| The APM repository is public | Pending approval (visibility decision) |
| Builder containers run privileged on the shared VM | Pending approval |
