# 19 - Implementation status and gaps

Written 2026-11-23. This document says exactly what exists, what was tested and how, and what
does not exist yet. Labels:

| Label | Meaning |
|---|---|
| **Implemented and tested** | Code exists and automated tests exercise it (real git, in-process fakes) |
| **Implemented, not externally verified** | Code exists; it has never talked to the real external system |
| **Mocked** | A stand-in is used locally; the real system is not involved |
| **Proposed** | Designed or recommended; not built |
| **Pending approval** | Needs a manager or team decision before it can be configured or used |
| **Blocked by external access** | Cannot proceed until an access or credential is granted |

## 1. Feature status

| Feature (brief section) | Status | Where |
|---|---|---|
| Release tracks RT3/ST7 as config, validation, TODO tracking (§4) | Implemented and tested | `automation/tracks.py`, `config/tracks.yaml` |
| Real RT3/ST7 values (owners, ST7 branch, target versions, build BRANCH) | Pending approval | `config/tracks.yaml` TODOs |
| Upstream monitoring with intervals, history, no duplicate rows (§5) | Implemented and tested (sandbox git) | `automation/discovery.py`, `worker.py` |
| Monitoring the real `linux-6.1.y` / `Arrcus/linux` | Blocked by external access | `integrations.git.mode: disabled` |
| CVE, `Cc: stable`, `Fixes:`, priority, relevance, manual review (§6) | Implemented and tested | `automation/analysis.py` (reuses v1 `CriticalityService`) |
| Duplicates: patch-id, referenced backports, same-run duplicates (§6) | Implemented and tested | `providers/git.py` (reuses v1 `PatchIdService`), `analysis.py` |
| CVE feed beyond commit messages (kernel CNA / OSV for the kernel) | Proposed | see [06](06-SECURITY-AND-PATCH-ANALYSIS.md) |
| Approval engine: 6 types, owners, no self-approval, history, audit (§7) | Implemented and tested | `automation/approvals.py`, `auth.py` |
| Cherry-pick on `apm/` branches: park/stop, recovery, rollback, idempotency (§8) | Implemented and tested | `orchestrator.py`, `providers/git.py` |
| Pushing working branches | Implemented, not externally verified (off) | `providers/git.py` `push` |
| Build orchestration: trigger once, poll, timeout, retry, diagnosis (§9) | Implemented and tested (mock builder) | `builds.py`, `build_results.py` |
| Jenkins REST adapter (crumb, auth, queue, logs, artifacts, cancel, retries) | Implemented, not externally verified | `providers/builders.py` (tested against a fake Jenkins) |
| SIT parameter mapping per track | Implemented and tested | `providers/sit.py` |
| Real `RT3_ARCOS_BUILDER` / `ST7_ARCOS_BUILDER` runs | Blocked by external access + Pending approval (BRANCH meaning) | `config/tracks.yaml` |
| Test stages, required vs optional, BLOCKED propagation (§10) | Implemented and tested (mock runners) | `testing.py`, `providers/test_runners.py` |
| Jenkins test-job runner | Implemented, not externally verified | `providers/test_runners.py` |
| QA as a separate human stage (QA_ACCEPTANCE) | Implemented and tested | `orchestrator.py` `_qa` |
| Consolidated PR payload, lifecycle, readiness gate (§11) | Implemented and tested | `pull_requests.py`, `readiness.py` |
| PR creation on GitHub | Implemented, not externally verified (off; also **Pending approval**: bot identity) | `providers/pr.py` |
| Never merging | Implemented and tested (no merge code path; human records) | `orchestrator.py` `record_merged` |
| Notifications: events, dedupe, mock channel (§12) | Implemented and tested | `notifications.py` |
| Slack webhook, SMTP email | Implemented, not externally verified (off) | `providers/notify.py` (tested against fakes) |
| SQLite state behind a repository class (§13) | Implemented and tested | `store.py` |
| Worker/scheduler separate from the API, per-track locks, recovery (§13) | Implemented and tested | `worker.py`, `docker-compose.worker.yml` |
| Worker container (opt-in overlay) | Implemented, not externally verified (not started: no Docker host here) | `docker-compose.worker.yml` |
| Claude skill `apm-log-analyst`, read-only (§14) | Implemented and tested (collector); skill text not model-evaluated | `.claude/skills/apm-log-analyst/` |
| Dashboard sections A–I (§15) | Implemented and tested | `frontend/src/automation/` |
| REST API, 41 endpoints (§16) | Implemented and tested | `api/routes/automation.py` |
| Secret redaction, env-only credentials, disabled-by-default integrations (§17) | Implemented and tested | `redact.py`, `tracks.py`, `config/tracks.yaml` |
| Role-based authorization | Implemented and tested **as a boundary**, NOT production-ready | `auth.py`: `dev` (claimed identity) or `tokens` (hashed personal tokens); no SSO, no expiry |
| Confluence / weekly report publishing | Proposed | - |

## 2. Test results (executed 2026-11-23, Mac, `.venv` Python 3.9.6, Node 26)

| Suite | Before the change (6a1d45d) | After the change |
|---|---|---|
| Backend, whole suite | 853 passed, 1 skipped, 0 failed | **960 passed, 1 skipped, 0 failed** (853 existing + 107 new; the skip is the pre-existing one) |
| Backend, new automation tests only | - | 107 passed (run on its own as well) |
| Frontend `tsc --noEmit` | clean | clean |
| Frontend vitest | 60 passed | **81 passed** (60 existing unchanged + 21 new) |
| Frontend production build (`vite build`, to a scratch folder) | - | succeeded |

No existing test was deleted, skipped or weakened. Three existing files changed only to add to
them: `Dockerfile` (the test stage also copies the worker overlay and the skill),
`.env.example` (commented variable names) and `src/apm/api/main.py` (router registration and
CORS headers). The existing contract test `test_one_service_publishes_8080_to_container_8080`
still requires exactly one service in `docker-compose.yml`. That is why the worker lives in
a separate opt-in overlay file.

### New tests (107 backend cases, 21 frontend tests)

| File | Cases | Covers |
|---|---|---|
| `tests/test_automation_analysis.py` | 15 | CVE extraction, Cc stable, Fixes, priority, relevance, revert rule, release markers, patch-id / referenced / same-run duplicates, no false prefix match |
| `tests/test_automation_config.py` | 11 | shipped config is safe and has no secrets, TODO listing, `apm/` rule, merge approval mandatory, track isolation, defaults merge |
| `tests/test_automation_store_and_auth.py` | 16 | unique keys, locks and lease takeover, idempotency keys, schema guard, redaction, tokens and dev auth, roles, track ownership |
| `tests/test_automation_integrations.py` | 17 | Jenkins REST (crumb, auth, params, queue, 5xx retry, 401 no retry, disabled), folder jobs, SIT mapping and TODO refusal, failure diagnosis, mock builder, build timeout, GitHub PR off unless all switches are on, draft and no merge, Slack, SMTP, dedupe |
| `tests/test_automation_pipeline.py` | 24 | discovery per track, idempotent rediscovery, approval gates, rejection, owners only, no self-approval, no cross-track batch, cherry-pick with a parked conflict, protected branch untouched, stop-on-conflict + skip, crash recovery mid cherry-pick, rollback, build failure + human retry, automatic infra retry, required test failure blocks, optional failure warns, QA is human, PR payload content, readiness re-checked at approval, merge approved but never performed, cancel, worker locks, idle ticks change nothing, git disabled |
| `tests/test_automation_api.py` | 14 | reads, filters, 401/403, idempotency key, validation, approval flow over HTTP, batch/pipeline/build-log/QA endpoints, queued discovery, config shows no secret values, dev identities, dev mode + API token, 503 on broken config, v1 PR refusal, OpenAPI |
| `tests/test_automation_deployment.py` | 5 | worker overlay hardening, shared state, env-only secrets, skill is read-only, collector reads a real run and cannot write |
| `tests/test_automation_recovery.py` | 5 | EMPTY and ERROR cherry-picks, dead-worker run recovery, pause/resume, credentials in a build log redacted before storage, pause/resume and test detail over HTTP |
| `frontend/src/automation/__tests__/automation.test.tsx` | 21 | see [13](13-DASHBOARD-DESIGN.md#tests-vitest--testing-library) |

### Not run, and why

| Not run | Why |
|---|---|
| Docker test stage (`docker build --target test .`) and the worker container | No Docker on this Mac; it needs the VM or another Docker host (and approval to run there) |
| The backend on Python 3.12 (the image's version) | Only Python 3.9 is installed locally. The code avoids 3.10+ syntax, but this run does not prove 3.12 |
| Anything against real GitHub, Jenkins, SIT, Slack, SMTP | Blocked by external access, and forbidden by the brief |
| Discovery at real kernel scale (RT3: ~27,000 commits behind) | No access to `Arrcus/linux`; time and memory at that size are Unconfirmed |
| Browser visual / accessibility review of the dashboard | Only jsdom tests and a live API smoke run were done |
| Model evaluation of the Claude skill's answers | Only the read-only collector is tested |

## 3. Known issues and limitations

| # | Issue | Impact | Suggested fix |
|---|---|---|---|
| 1 | Auth is `dev` (claimed identities) or `tokens` (hand-issued, hashed, no expiry) | Not production-grade identity | SSO / OIDC in front of the API, or GitHub-team-backed tokens (Proposed) |
| 2 | SQLite: one host only | Fine for one VM; not for several workers on several hosts | `StateStore` is the only DB code. Swap it for Postgres if needed |
| 3 | Working branches are not pushed by default | A real Jenkins build cannot see the branch until `integrations.git.push` and `APM_ALLOW_PUSH` are on | Enable after the bot identity exists (Pending approval) |
| 4 | What `BRANCH` means for `*_ARCOS_BUILDER` is unknown (kernel branch vs `arrcus_rel` branch) | A real build may need an `arrcus_rel` branch whose `linux` gitlink points at the batch | Confirm with CI owners. Builds refuse to start while the parameter is TODO |
| 5 | CVE evidence comes from commit messages (plus v1's OSV/Debian for packages) | Only ~71 of 27,015 RT3-gap commits name a CVE | Add a kernel CVE feed (kernel CNA `vulns` repo) (Proposed) |
| 6 | Relevance uses path filters; the real ARCoS kernel `.config` path list is not known | Some irrelevant driver fixes may be proposed | Generate `include_paths` from a real build's object list (Proposed) |
| 7 | Approval-request notifications go to the track's channels, not to each owner personally | Owners must watch the channel | Per-owner routing once Slack/email identities are known |
| 8 | A repeated event is skipped without a row (`NotificationStatus.DUPLICATE` is never written) | None functionally | Cosmetic |
| 9 | A package component's mock build reuses the track's kernel job and artifacts | Package build/test realism is low in the sandbox | Per-component build jobs (config) when SIT defines them |
| 10 | QA with runner `jenkins` is treated as manual | No QA system integration yet | Add when QA names a system (Pending approval) |
| 11 | v1's `GitWorkspace.fetch` uses short refspecs; on a host with `git config fetch.prune true` (this Mac has it) every second fetch deletes `refs/apm/<name>` | Latent v1 bug, not triggered in Docker | Use `refs/heads/<branch>` in v1 too (the automation provider already does) |
| 12 | The dashboard has no button to re-request a withdrawn approval | The API (`POST /approvals`) exists | Small UI addition |
| 13 | Overview kernel versions come from the track's kernel component only | Package versions show on the Tracks page | By design |

## 4. Needs a manager or team decision (Pending approval)

| Decision | Recommendation in the design pack | Where it is configured |
|---|---|---|
| D1 RT3 security-only vs catch-up; ST7 catch-up | RT3 security, ST7 catch-up | `tracks.<id>.update_policy.mode` |
| D2 Is `<TRACK>_ARCOS_BUILDER` the SIT builder, and what is `BRANCH` | Yes, via REST with a service account | `tracks.<id>.build` |
| D3/D4 Who opens PRs, and with which identity | APM prepares, an owner opens; bot only if approved | `integrations.pull_requests` |
| D5 What "ready" means | Build + required tests + QA (as implemented) | `tracks.<id>.tests.stages` |
| D6 Batching | ≤ 25 commits, critical fast | `update_policy.max_commits_per_batch`, `auto_propose` |
| Owners, QA leads, conflict resolvers per track | - | `tracks.<id>.owners`, `access.users` |
| Slack channel and SMTP relay | - | `integrations.notifications`, track `notifications` |

## 5. Recommended next steps

1. Review this pack with the manager. Decide D1–D6 and name the RT3/ST7 owners.
2. Restore GitHub access for a **bot identity** (not a person's key). Then set
   `integrations.git.mode: local` and run discovery against the real `linux-6.1.y` and
   `Arrcus/linux` RT3, read-only, to measure scale.
3. Get a Jenkins service account. Confirm the `BRANCH` semantics with the CI owners. Trigger one
   `RT3_ARCOS_BUILDER` build from APM with BUILD approval required.
4. Run the Docker test stage on the VM (approval needed). Then deploy the worker overlay there
   next to the existing container.
5. Turn on Slack and/or email with an approved webhook and relay.
6. Add the kernel CVE feed and `.config`-derived relevance paths. These will reduce the noise most.
7. Replace dev identities with SSO-backed tokens before any shared use.
8. Commit this work on `feature/automation-platform` (not committed yet) and have it reviewed.
