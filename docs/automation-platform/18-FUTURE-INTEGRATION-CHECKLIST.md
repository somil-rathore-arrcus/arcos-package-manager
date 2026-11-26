# 18 · Future integration checklist

What must happen, outside the code, before each real integration is switched on. The code for each
adapter exists and is off by default. Owners are **roles**, not named people; naming them is itself an
open item. Nothing here is an approved decision.

## Access and identity

| # | Dependency | Owner (role) | Config key / env var | How to verify | Status |
|---|---|---|---|---|---|
| 1 | Restore GitHub read access to private Arrcus repos (lost ~2026-11-12: the VM key authenticates but every private repo returns "Repository not found") | Repo admin for Arrcus GitHub org; APM mentor | — | `git ls-remote git@github.com:Arrcus/linux.git` succeeds from the host | Blocked by external access |
| 2 | Dedicated bot identity (machine user or GitHub App) for APM, not a person's key | Repo admin, manager | `APM_GIT_SSH_KEY_FILE` (key path), later `APM_AUTOMATION_GITHUB_TOKEN` | `ssh -T git@github.com` names the bot; `ls-remote` works | Pending approval |
| 3 | Permission to push `apm/*` branches to `Arrcus/linux` (and only those) | Repo admin, Linux team lead | `integrations.git.push: true` + `APM_ALLOW_PUSH=1` | Push a test `apm/` branch; protected branches reject the bot | Pending approval |
| 4 | Switch git on | APM operator | `integrations.git.mode: local` | `apm automation check-config`; a manual discovery run SUCCEEDED in `/runs` | Blocked by external access |
| 5 | Production identity for people (beyond hashed personal tokens) | Manager, IT | `APM_AUTOMATION_AUTH`, `APM_AUTOMATION_TOKENS_FILE` today | Tokens issued and hashed; later SSO | Proposed |

## Tracks

| # | Dependency | Owner (role) | Config key | How to verify | Status |
|---|---|---|---|---|---|
| 6 | ST7 protected branch name and base | Linux team | `tracks.st7.components[0].protected_branch` | `git ls-remote ... refs/heads/ST7` | Blocked by external access |
| 7 | ST7 release label | Release management | `tracks.st7.release_label` | Arrcus CI mapping JSON | Pending approval |
| 8 | Target kernel version per track | Linux team | `components[].target_version` | Agreed in writing | Pending approval |
| 9 | Named approvers, QA owners, operators, conflict resolvers per track | Manager, Linux team | `tracks.<id>.owners`, `access.users` | Identities appear in `/config` | Pending approval |
| 10 | Relevance path list from the ARCoS kernel `.config` | Linux team | `update_policy.relevance.include_paths` / `ignore_paths` | Compare against a build's object list | Proposed |
| 11 | Decision D1: RT3 security-only vs catch-up; ST7 catch-up (current config is the recommendation only) | Manager + Linux team | `update_policy.mode`, `min_priority` | Decision recorded | Pending approval |
| 12 | Decision D6: batching cadence and cap; critical-CVE fast path | Manager + Linux team | `max_commits_per_batch`, `monitoring.interval_minutes` | Decision recorded | Pending approval |

## Jenkins / SIT builder

| # | Dependency | Owner (role) | Config key / env var | How to verify | Status |
|---|---|---|---|---|---|
| 13 | Jenkins service account + API token for APM | CI owners | `APM_JENKINS_USER`, `APM_JENKINS_API_TOKEN` | `curl -u` to `/api/json` as the account (outside APM) | Blocked by external access |
| 14 | Jenkins base URL for the account | CI owners | `integrations.builder.jenkins.url` | `check-config` shows no TODO | Pending approval |
| 15 | **What `BRANCH` means** for `RT3_ARCOS_BUILDER` / `ST7_ARCOS_BUILDER`: an `arrcus_rel` manifest branch (likely) or a kernel branch; how to build an `apm/` kernel branch (e.g. a temporary `arrcus_rel` branch whose linux gitlink points at it) | CI owners, Linux team | `tracks.<id>.build.parameters.BRANCH` (TODO today; a TODO refuses the build) | One supervised build of a test branch | Pending approval |
| 16 | Other parameters (`CONFIG_FILE`, `CLEAN_BUILD`, `FORCE_BUILD`, `NOTIFICATION_EMAILS` — note RT3's default uses the typo domain `arrucs.com`) | CI owners | `build.parameters` | Job config review | Pending approval |
| 17 | Decision D2: is `<TRACK>_ARCOS_BUILDER` the SIT builder | CI/SIT owners | `build.job` | Decision recorded | Pending approval |
| 18 | Builder capacity for APM builds (2-3 h each, shared agents) | CI owners | `approvals.required.BUILD`, `build.timeout_minutes` | Agreed slots | Pending approval |
| 19 | Switch on | APM operator | `integrations.builder.provider: jenkins` | A build row shows a real build number and URL | Blocked by external access |

## Tests and QA

| # | Dependency | Owner (role) | Config key | How to verify | Status |
|---|---|---|---|---|---|
| 20 | Name the real test suites (boot/sanity, kselftest/LTP, Arrcus stability suite) and their Jenkins jobs | SIT / QA owners | `tracks.<id>.tests.stages[].runner: jenkins`, `.job`; `integrations.tests.provider: jenkins` | A stage row links to a real job | Proposed |
| 21 | Decision D5: the "ready" bar (build-verified now; boot + sanity later) | Manager, QA | `tests.stages[].required` | Decision recorded | Pending approval |
| 22 | QA owner and process for recording results in APM | QA lead | `owners.qa` | QA decision appears with `recorded_by` | Pending approval |

## Pull requests and merge

| # | Dependency | Owner (role) | Config key / env var | How to verify | Status |
|---|---|---|---|---|---|
| 23 | Decision D3: who opens the PR (person from the compare link — current behaviour — or an approved bot) | Manager | `integrations.pull_requests.provider`, `enabled`, `APM_AUTOMATION_ALLOW_PR_CREATE`, `APM_AUTOMATION_GITHUB_TOKEN` | Decision recorded; standing rule today: no PR is created by APM | Pending approval |
| 24 | Jira id rule per batch (Arrcus `checker_jira`: ANPN-/BR- id in the title) | Release management | `tracks.<id>.pull_request.jira_key` | A test PR passes `checker_jira` | Pending approval |
| 25 | Effect of Arrcus `auto_cherry_pick.yml` when an APM batch merges into RT3/ST7 (fans out via `CHERRY_PICK_JOB`, RT3 → aminor) | CI owners, Linux team | — | Agreement recorded | Pending approval |
| 26 | Reading real review/CI status back from GitHub | APM | — | Review status updates without manual recording | Proposed |

## Notifications and reporting

| # | Dependency | Owner (role) | Config key / env var | How to verify | Status |
|---|---|---|---|---|---|
| 27 | Slack app / incoming webhook approval and channel | Slack workspace admin | `notifications.slack.enabled`, `APM_SLACK_WEBHOOK_URL`, `tracks.<id>.notifications.slack_channel` | A test event shows SENT | Blocked by external access |
| 28 | SMTP relay (M365) for APM, sender address | IT | `notifications.email.enabled`, `.sender`, `APM_SMTP_HOST`, `APM_SMTP_USER`, `APM_SMTP_PASSWORD` | A test event shows SENT and arrives | Blocked by external access |
| 29 | Recipient lists per track | Linux team | `tracks.<id>.notifications.email` | `/config` | Pending approval |
| 30 | Confluence ("Confidence") weekly report | Manager | — | — | Proposed |
| 31 | CVE feed (kernel CNA / OSV) to find security fixes whose messages do not name a CVE (only 71 of 27,015 RT3-gap commits do) | APM, Linux team | — | — | Proposed |

## Deployment and verification

| # | Dependency | Owner (role) | How to verify | Status |
|---|---|---|---|---|
| 32 | Run the Docker test stage (`docker build --target test .`) | APM operator | All tests pass inside the image | Pending approval |
| 33 | Start the worker overlay on the VM (`docker compose -f docker-compose.yml -f docker-compose.worker.yml up -d`) | APM operator, VM owner | `/api/automation/worker` shows running | Pending approval |
| 34 | Merge this work (and `feature/delivery-hardening`) to `main` — a person opens the PR | APM mentor | Reviewed and merged | Pending approval |
| 35 | Decision D4: push identity (bot / GitHub App, `apm/*` only) | Manager, repo admin | Decision recorded | Pending approval |
| 36 | Fix v1's short-refspec fetch on hosts with `fetch.prune=true` (see doc 01) | APM | v1 tests on such a host | Proposed |

## Order that unblocks the most

1. Items 1–2 (GitHub access, bot) → real discovery and cherry-pick on RT3/ST7.
2. Items 9, 11, 21 (owners, D1, D5) → meaningful approvals.
3. Items 13–17 (Jenkins account, `BRANCH` meaning) → real builds.
4. Items 23–25 (PR policy, Jira, auto-cherry-pick) → real PRs.
5. Items 27–29 → real notifications.
