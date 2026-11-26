# 09 · Jenkins and SIT builder integration

**Nothing in this work contacted the real Jenkins.** The Jenkins adapter is complete and tested
against an in-process fake; the local demo uses the mock builder.

## Layers (kept separate on purpose)

| Layer | Knows about | Code | Status |
|---|---|---|---|
| APM orchestration | Batches, stages, approvals, when to build, retry rules | `orchestrator.py` `_build` | Implemented and tested |
| Build service | One build row per attempt; trigger once, poll by stored id, timeout, finish | `src/apm/automation/builds.py` | Implemented and tested |
| SIT builder mapping | Track → job name + **exactly** the configured parameters; artifact path; refuses TODO values | `src/apm/automation/providers/sit.py` | Implemented and tested |
| Builder provider interface | `trigger`, `status`, `logs`, `artifacts`, `metadata`, `cancel` | `providers/builders.py` `BuilderProvider` | Implemented and tested |
| Jenkins REST adapter | HTTP details | `providers/builders.py` `JenkinsBuilder` | Implemented, not externally verified |
| Mock builder | Simulated builds | `providers/builders.py` `MockBuilder` | Mocked |
| Build result processing | Failure category from the log | `src/apm/automation/build_results.py` | Implemented and tested |

## What is known about the real jobs (read-only evidence, 2026-11-17)

| Item | Value |
|---|---|
| Jenkins | `jenkins.sjc.arrcus.com:8080`, 2.528.3, anonymous read open |
| Jobs | `RT3_ARCOS_BUILDER` (~150 min, runs ~6-hourly), `ST7_ARCOS_BUILDER` (~111 min; #31 FAILED on 2026-11-17) |
| Parameters | `BRANCH`, `DEBIAN_RELEASE`, `CONFIG_FILE`, `CLEAN_BUILD`, `FORCE_BUILD`, `TARGETS` (sa), `NOTIFICATION_EMAILS`, and more |
| Output | Images on NFS `/nfs1/newdaily/<BRANCH>/<timestamp>/` |
| Pipeline code | `Arrcus/arrcus_dev_test` |

**Unconfirmed:** what `BRANCH` means for a kernel change. The kernel is a submodule of `arrcus_rel`;
the builder most likely builds an `arrcus_rel` branch, so building an `apm/` kernel branch may need an
`arrcus_rel` branch whose linux gitlink points at it. That is why `BRANCH` is a TODO in
`config/tracks.yaml`, and a TODO parameter stops the build before anything is sent.

## Configuration

```yaml
integrations:
  builder:
    provider: mock            # mock | jenkins
    jenkins:
      url: "TODO: ..."        # base URL for a service account
      user_env: APM_JENKINS_USER
      token_env: APM_JENKINS_API_TOKEN
      verify_tls: true
      retries: 3
      retry_backoff_seconds: 10
tracks:
  rt3:
    build:
      job: RT3_ARCOS_BUILDER
      parameters:             # ONLY these are sent; templates allowed
        BRANCH: "TODO: ..."
        DEBIAN_RELEASE: bookworm
        TARGETS: sa
      timeout_minutes: 240
      max_retries: 1          # automatic re-trigger after infrastructure errors only
      artifact_path_template: "/nfs1/newdaily/{working_branch}/"
```

Templates: `{working_branch}`, `{track}`, `{component}`, `{batch_number}` (format specs allowed, e.g.
`{batch_number:04d}`), `{head_sha}`, `{batch_id}`. An unknown placeholder refuses the build.
Credentials are **names** of environment variables; values never appear in config, logs or the API.

## Jenkins REST flow (as implemented)

```mermaid
sequenceDiagram
  participant B as BuildService
  participant J as Jenkins
  B->>J: GET /crumbIssuer/api/json (CSRF crumb, if issued)
  B->>J: POST /job/RT3_ARCOS_BUILDER/buildWithParameters (form params, basic auth)
  J-->>B: 201, Location /queue/item/42/
  B->>B: store queue id 42 before polling
  loop each tick
    B->>J: GET /queue/item/42/api/json
    J-->>B: waiting, or executable number 143
  end
  loop each tick
    B->>J: GET /job/RT3_ARCOS_BUILDER/143/api/json
    J-->>B: building, or result SUCCESS / FAILURE / UNSTABLE / ABORTED
  end
  B->>J: GET /job/RT3_ARCOS_BUILDER/143/consoleText (last 400 lines kept)
  B->>B: artifacts from build JSON, diagnosis, finish
```

| Behaviour | Detail | Test |
|---|---|---|
| Auth | Basic auth with user + API token from env | `test_jenkins_trigger_sends_auth_crumb_and_only_the_given_parameters` |
| Folders | `a/b` → `/job/a/job/b` | `test_folder_jobs_map_to_nested_paths` |
| Retries | Network errors and 5xx retried with exponential backoff; 401/403/404/4xx not retried | `test_jenkins_retries_a_5xx_and_gives_up_on_401` |
| Result mapping | UNSTABLE → FAILURE, NOT_BUILT → ERROR | `JENKINS_RESULT` |
| Cancel | Queue: `/queue/cancelItem?id=`; running: `/job/<job>/<n>/stop` | `test_jenkins_status_follows_queue_then_build_and_reads_logs_and_artifacts` |
| Disabled | No URL, a TODO URL, or missing credentials → `IntegrationDisabled` (the service then uses `DisabledBuilder`, and a build fails with category CONFIGURATION) | `test_jenkins_is_disabled_without_url_or_credentials` |

## Build lifecycle in APM

| Step | Behaviour |
|---|---|
| Trigger | Build row inserted (PENDING) **before** the trigger; provider id stored right after (QUEUED). A restart polls, never re-triggers. |
| Poll | Each worker tick; poll errors counted; 10 errors or a disabled provider → ERROR |
| Timeout | `timeout_minutes` from queue time → cancel (if supported) → TIMEOUT (`test_a_build_past_its_timeout_is_cancelled_and_recorded`) |
| Finish | Log excerpt (redacted), artifacts on success, failure reason and category, diagnosis evidence lines |
| Automatic retry | Only for `INFRASTRUCTURE`, `TIMEOUT`, `PROVIDER_ERROR`, up to `max_retries` (`test_infrastructure_failures_are_retried_automatically_once`) |
| Human retry | Compile errors etc. are not retried automatically; `POST /batches/{id}/retry` starts attempt n+1 (`test_a_failed_build_blocks_later_stages_until_a_person_retries`) |
| Notifications | `build_started` on trigger, `build_failed` on final failure |
| Approval | Optional `BUILD` approval before triggering (required in the shipped config) |

## Failure categories (`build_results.diagnose`)

| Category | Matched in the log | Auto-retry |
|---|---|---|
| COMPILE_ERROR | `error:`, `*** [...] Error N`, `undefined reference to` | no |
| CONFIG_ERROR | Kconfig / .config errors | no |
| INFRASTRUCTURE | no space left, connection refused/reset/timed out, agent offline, `ChannelClosedException` | yes |
| TEST_FAILURE | `FAILED`, `tests failed` | no |
| TIMEOUT | APM's own timeout | yes |
| PROVIDER_ERROR | build system error without an infrastructure line | yes |
| UNKNOWN | nothing matched (last 10 lines kept as evidence) | no |

During this work, provider `ERROR` results with a log were first classified UNKNOWN (no retry); fixed
so they are INFRASTRUCTURE or PROVIDER_ERROR.

## Mock builder

`MockBuilder` keeps its state in the stored handle metadata, so it behaves like a remote system across
worker restarts: QUEUED for the first 20% of `build.mock.duration_seconds`, RUNNING until the end, then
the scripted outcome for that attempt (`build.mock.outcomes`, e.g. `[FAILURE, SUCCESS]` for ST7 in the
sandbox). Logs say "no real Jenkins was contacted"; failure logs contain a compiler error line;
success produces `linux-image-*.deb`, `linux-headers-*.deb` and `build-info.json`.

## To switch to real Jenkins (when allowed)

See [18-FUTURE-INTEGRATION-CHECKLIST.md](18-FUTURE-INTEGRATION-CHECKLIST.md): a Jenkins service account
and API token, the confirmed `BRANCH` semantics, a pushed working branch the builder can read, then
`integrations.builder.provider: jenkins` and the URL. Status today: **Blocked by external access**.
