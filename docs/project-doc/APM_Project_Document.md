# ARCoS Package Manager (APM) - Project Document

## 1. Cover

| | |
|---|---|
| **Author** | Somil Rathore |
| **Prepared for** | Kuldeep Singh (manager), Yogendra Pal (architect) - design review |
| **Date** | 2026-11-25 |
| **Repository** | `~/Arrcus-2026/Arcos-patch-manager` |
| **Branch** | `feature/automation-platform` (local) |
| **Commit (HEAD)** | `6a1d45d` - "Docs: push-only publishing from the reviewed plan, COVERED, the report" (2026-11-11) |
| **Working tree** | Phase 2 (automation platform) is **uncommitted**: 8 modified files and 23 new files/directories on top of HEAD |

**Status line.** Phase 1 (APM v1: package mapping, comparison, cherry-pick preview, `debian/upstream.md` publishing, dashboard, Docker) is built, tested and was used on real Arrcus repositories up to 2026-11-10. Phase 2 (RT3/ST7 release-track automation) is built and tested **locally only**, against local git fixtures with every external integration switched off or mocked. Real GitHub, Jenkins/SIT, Slack and SMTP use is blocked by access and by open decisions.

**How this document was produced.** Every statement was checked against the code on 2026-11-25. Where a fact could not be confirmed from the code or from a command run that day, it is marked **Not verified**. Existing design documents (`docs/design/`, `docs/automation-platform/`) were used as input only; where they disagree with the code, this document follows the code and says so.

### Status label legend

Every feature in this document carries exactly one of these labels.

| Label | Meaning |
|---|---|
| **Implemented and tested** | The code exists, and automated tests exercise it (unit tests, or integration tests on real local git repositories). Tests passed on 2026-11-25. |
| **Implemented, not verified** | The code exists, but it has never been run against the real external system (tests, if any, use in-process fakes). |
| **Partially implemented** | Some of the feature exists; a stated part is missing. |
| **Mocked** | A local stand-in is used; the real system is not involved. |
| **Planned (not implemented)** | Designed or recommended; no code exists. |
| **Blocked by external access** | Cannot proceed until an access right, credential or decision outside this project is granted. |

<div class="page-break"></div>

## 2. Executive summary

**The problem.** Arrcus ships ARCoS on a Linux kernel and about 50 forked Debian packages. Each fork drifts from its upstream. Engineers find missing upstream fixes - especially security fixes - by hand, per repository, with no shared record of what is missing, what is already backported, or who approved a change. For the kernel release trains RT3 and ST7 (both on the 6.1 kernel), the gap to upstream `linux-6.1.y` is large (the design pack reports about 27,000 commits for RT3 and 9,200 for ST7 as of 2026-11-06 - **Not verified** by this review).

**The goal.** A tool that (1) proves where each ARCoS package comes from, (2) shows which upstream fixes are missing and which matter for security, and (3) carries chosen fixes through cherry-pick, build, test, QA and review - **always on a separate branch, always with human approval, never merging and never writing a protected branch**.

**What is done.**

| Phase | What exists | Evidence |
|---|---|---|
| Phase 1 - APM v1 (committed) | Package discovery from the `arrcus_rel` manifest for Bookworm and Trixie; upstream resolution proved by git ancestry; ARCoS-vs-upstream comparison with patch-id and tiered backport detection; CVE / `Cc: stable` / `Fixes:` priority; cherry-pick preview and conflict detection; push-only patch branches; `debian/upstream.md` generation and push-only publishing; React dashboard; FastAPI; Docker Compose | 853 backend tests in Phase 1 files passed today; 60 frontend tests; generated report `out/upstream-md-branches-2026-11-10.md` records 27 metadata branches pushed and verified on 2026-11-10 |
| Phase 2 - automation platform (uncommitted) | RT3/ST7 tracks as validated config; scheduled discovery; analysis and duplicate detection; approval engine (6 approval types); cherry-pick onto `apm/<track>/...` working branches only; build/test/QA orchestration; consolidated PR payload; notifications; SQLite state; background worker with per-track locks; 9-section dashboard; read-only Claude log-analyst skill; offline sandbox | 107 new backend tests and 21 new frontend tests passed today, on local git fixtures with mocks |

**What is left.** Connect the real systems (GitHub bot identity, Jenkins service account, Slack/SMTP), confirm the RT3/ST7 values that are still `TODO` in `config/tracks.yaml`, add a kernel CVE feed, replace the hand-issued token auth with SSO, run the pipeline at real kernel scale, and commit and review the Phase 2 code.

**Top blockers.**

1. **GitHub access lost (~2026-11-12).** No private Arrcus repository can be read or written from this environment, so discovery against `Arrcus/linux` cannot run.
2. **No Jenkins service account**, and the meaning of the builder's `BRANCH` parameter (kernel branch vs `arrcus_rel` branch) is not confirmed.
3. **Owners not named** for RT3/ST7 approvals, QA and conflict resolution; ST7 branch name not confirmed.
4. **Scale not proven.** Code reading found two limits that matter at kernel scale (Section 9.6): discovery always re-reads the *oldest* 2,000 missing commits, and patch-id duplicate detection is switched off above 20,000 commits and covers only the *newest* 5,000. Neither is exercised by any test.

**Decisions needed (from Kuldeep / Yogendra / owners).** RT3 policy (security-only vs catch-up) and ST7 policy (D1); whether `RT3_ARCOS_BUILDER`/`ST7_ARCOS_BUILDER` is the SIT build to use and what `BRANCH` means (D2); who opens PRs and with which identity (D3/D4); the definition of "ready for review" (D5); batch size (D6); named owners per track; approval to commit Phase 2 and to run it on the shared VM.

<div class="page-break"></div>

## 3. Problem and goals

### 3.1 Why Arrcus needs this

| Today (manual) | Consequence |
|---|---|
| Each ARCoS package is a fork; where it was forked from is not written down reliably. Some forks came from the project's own repository, others from Debian's packaging repository on salsa (for example `lttng-tools`, `liburcu`, `lldpd`, `net-snmp` per `config/settings.yaml`). | A "how far behind upstream" number computed against the wrong upstream is meaningless. |
| Finding missing upstream fixes means comparing git histories by hand. | Slow, inconsistent, and a backport with a different SHA looks "missing". |
| Security relevance is judged by reading subjects. | Noise ("fix", "crash") buries the commits that name a CVE or ask for stable backport. |
| Cherry-picks, builds and reviews for RT3/ST7 are coordinated by people with no shared record. | No audit trail of who selected or approved a change; risk of writing a release branch directly. |

### 3.2 Objectives

| # | Objective | Phase |
|---|---|---|
| O1 | Discover the real package set per Debian release from the release manifest, not a hand list | 1 |
| O2 | Resolve each package's upstream and **prove** it with shared git history | 1 |
| O3 | For one package, list missing upstream commits, already-present backports and ARCoS-only commits | 1 |
| O4 | Rank missing commits by evidence: CVE / advisory > `Cc: stable` > `Fixes:` | 1 |
| O5 | Preview a cherry-pick safely; create patch branches only under `upstream/`; never open a PR | 1 |
| O6 | Record each package's upstream in `debian/upstream.md` and publish it push-only | 1 |
| O7 | Monitor upstream on a schedule for each release track (RT3, ST7) independently | 2 |
| O8 | Carry approved fixes through cherry-pick, build, tests, QA and one consolidated PR, with a human gate at each risky step | 2 |
| O9 | Never write a protected branch and never merge; record everything for audit | 1 and 2 |

### 3.3 Expected benefits

- One evidence-based answer per package to "what upstream fixes are we missing, and which are security fixes?"
- Fewer duplicate cherry-picks: patch-id and "cherry picked from" references detect fixes already present under another SHA.
- A full audit trail (who requested, who approved, what was built and tested) for every kernel batch.
- Safety by construction: protected branches are refused in code, pushes are double-gated, merges are always human.

### 3.4 Out of scope

| Out of scope | Why |
|---|---|
| Merging pull requests | Always a person; the code has no merge method anywhere. |
| Resolving cherry-pick conflicts automatically | Choosing a side of a conflict is a product decision. Conflicts are parked or stop the batch. |
| Opening pull requests in v1 | `POST /api/pull-requests` always refuses; a person opens the PR from a Compare Link. |
| Writing protected/release branches (`RT3`, `ST7`, `aminor`, `aminor-trixie`) | Refused in code (`_require_working`, `validate_branch`, `validate_patch_branch`). |
| PREEMPT_RT kernels | RT3 is a release train name, not the real-time patch set (see Section 10). |
| SSO / enterprise identity | Not built; auth is a boundary only (Section 16). |

<div class="page-break"></div>

## 4. Project timeline

Built from `git log` (36 commits, 2026-09-23 to 2026-11-11) and the uncommitted working tree.

```mermaid
gantt
  title APM timeline (2026)
  dateFormat YYYY-MM-DD
  axisFormat %d %b
  section Phase 1
  Initial build, metadata (PR 1-2)    :done, p1a, 2026-09-23, 3d
  Release-aware resolution (PR 3)     :done, p1b, 2026-10-05, 1d
  Docker standard (PR 4-5)            :done, p1c, 2026-10-06, 1d
  upstream.md, push-only, PR status   :done, p1d, 2026-10-18, 2d
  Audit fixes, token, CORS, OSV       :done, p1e, 2026-11-03, 4d
  Trixie, reviewed-plan publishing    :done, p1f, 2026-11-10, 2d
  section Phase 2
  Automation platform (uncommitted)   :active, p2a, 2026-11-17, 7d
  Project document                    :p2b, 2026-11-25, 1d
```

| Date | Commit(s) | What was built | Where it lives |
|---|---|---|---|
| 2026-09-23 | `edaf4a5` | Initial APM: discovery, resolution, mapping report | `main` |
| 2026-09-24/25 | `d1a2271`, `6a0f11a`, `f50febd`; PR #1, #2 | `debian/upstream.md` metadata; writable packages catalogue | `main` |
| 2026-10-05 | `0ac9b2d` ... `efd66ad`; PR #3 | Release-aware upstream resolution; trustworthy comparison semantics; content match for forks with no shared history; ancestry probe fetch fixes; run without Docker; comparison snapshots | `main` |
| 2026-10-06 | `676b175`, `0ccc599`, `6781c97`, `a7d3596`; PR #4, #5 | Editable target branch; Docker Compose as the standard deployment; documentation set | `main` |
| 2026-10-18 | `70131e7`, `e861e8c` | `debian/upstream.md` = two fields only; push-only publishing; dashboard dry run | `main` (= `origin/main`, `e861e8c`) |
| 2026-10-19 | `9fbf438`, `4437030` | PR and CI status for both workflows; patch validation; conflict warnings | `feature/delivery-hardening` |
| 2026-11-03 | `2a72b36`, `0971583` | Branch `debian-upstream-tracking`; API token, CORS, env, OSV fixes; audit fixes | `feature/delivery-hardening` |
| 2026-11-06 | `d2048de` | Branch from a tag's probe; openssl, zenoh, linux-trixie overrides | `feature/delivery-hardening` |
| 2026-11-10 | `630eb2a`, `2b909db`, `0683402` | Tag-only forks; Trixie branch `debian-upstream-tracking-trixie`; publish status lookup | `feature/delivery-hardening` |
| 2026-11-11 | `6ed61b0`, `a076c04`, `6a1d45d` | Publish only from the reviewed plan; consolidated report download; docs | `feature/delivery-hardening` (HEAD) |
| 2026-11-17 to 23 | uncommitted | Phase 2 automation platform, design docs (`docs/design/`, `docs/automation-platform/`), Claude skill | local working tree only |

**Branch state.** `main` and `origin/main` are at `e861e8c` (2026-10-18). The 11 later Phase 1 commits are on `feature/delivery-hardening` (the local remote-tracking ref `origin/feature/delivery-hardening` points at `6a1d45d`; whether GitHub still shows this is **Not verified** because access was lost). They are **not merged into `main`**. Phase 2 exists only as uncommitted changes on `feature/automation-platform`.

<div class="page-break"></div>

## 5. What has been completed

Evidence column: the test file(s) that cover the feature, with pytest's collected test count in brackets (all passed on 2026-11-25, Section 18), or the command/report that shows it.

### 5.1 Phase 1 - APM v1

| Feature | Status label | Where in code | Evidence |
|---|---|---|---|
| Package discovery from `arrcus_rel` `.gitmodules`, per release (`aminor` for Bookworm, `aminor-trixie` for Trixie) | Implemented and tested | `discovery/gitmodules.py`, `discovery/catalog.py`, `cli.py discover` | `test_gitmodules.py`, `test_packages_file.py`; report of 2026-11-10 lists 53 Bookworm / 44 Trixie packages |
| Debian metadata from the archive `Sources` index, DEP-12 `upstream/metadata`, `debian/watch` | Implemented and tested | `debian/sources_index.py`, `debian/dep12.py`, `debian/deb822.py` | `test_deb822.py`, `test_watch.py`, `releaseworld.py` fixtures |
| Upstream resolution chain (curated, kernel series, DEP-12, watch, homepage) with rejected candidates kept as evidence | Implemented and tested | `resolve.py`, `upstream/strategies.py`, `upstream/forge.py` | `test_release_resolution.py` (24), `test_forge.py` |
| Release-aware ref selection (exact tag, maintenance branch, packaging tag/branch) | Implemented and tested | `upstream/refs.py` | `test_release_resolution.py`, `test_series_refs.py` |
| Ancestry proof (merge-base on fetched commit graphs) | Implemented and tested | `gitio/ancestry.py`, `gitio/ancestry_probe.sh` | `test_ancestry_selection.py`, `test_release_resolution.py` |
| Kernel series derivation (`6.1.x` -> `linux-6.1.y`) | Implemented and tested | `upstream/kernel.py`, `settings.yaml kernel` | `test_kernel_and_classify.py` |
| Content-base detection for forks with no shared history, with recorded human approval | Implemented and tested | `services/content_base_service.py`, `services/approvals.py` | `test_evidence_units.py`, `test_api.py` |
| Hand-verified overrides (`config/overrides.yaml`) win over generated data | Implemented and tested | `config.py load_overrides`, `resolve.py` | `test_release_resolution.py`, `test_upstream_md_publisher.py` and others |
| Mapping reports (CSV, XLSX, full-fidelity JSON) per release | Implemented and tested | `report.py`, `resolve_bookworm.py` | `test_release_report.py`, `test_mapping_store.py` |
| Git comparison: missing upstream / already present / ARCoS-only, head-based | Implemented and tested | `services/comparison_service.py`, `gitio/workspace.py` | `test_comparison_semantics.py` (32), `test_comparison_integration.py` (11) |
| patch-id equivalence (`git patch-id --stable`) | Implemented and tested | `services/patch_id_service.py` | `test_patch_id_limits.py`, `test_patch_id_reporting.py` |
| Tiered backport detection (trailers, patch-id, reverse-apply, line presence, revert pairing) | Implemented and tested | `services/backport_service.py` | `test_evidence_units.py`, `test_comparison_semantics.py` |
| Criticality from evidence: CVE, advisory, security trailer, `Cc: stable`, `Fixes:`, revert rule | Implemented and tested | `services/criticality_service.py` | `test_criticality.py` (18) |
| External security evidence: Debian patches/changelog and OSV.dev | Implemented and tested | `services/security_service.py`, `debian/patches.py` | `test_comparison_semantics.py` (with fakes); live OSV queries today: **Not verified** |
| Cherry-pick preview in a throwaway workspace; conflict detection | Implemented and tested | `services/patch_service.py preview` | `test_patch_integration.py` (26) |
| Cherry-pick to a new `upstream/<package>/<timestamp>` branch; push only with `push=true`, `APM_ALLOW_PUSH`, API token, unmoved base | Implemented and tested | `services/patch_service.py cherry_pick`, `api/routes/patches.py` | `test_patch_integration.py`, `test_patch_revalidation.py` |
| Patch validation commands (run before push) | Implemented and tested (none configured by default) | `patch_service._run_validation`, `settings.yaml patches` | `test_patch_integration.py` |
| `debian/upstream.md` generation (two fields only) | Implemented and tested | `services/upstream_md_service.py`, `generate_upstream_md.py`, `services/metadata_batch_service.py` | `test_upstream_md.py` (168), `test_metadata_batch.py` |
| `debian/upstream.md` push-only publishing from the reviewed plan; ledger; consolidated report | Implemented and tested | `services/upstream_md_publisher.py`, `publish_upstream_md.py`, `services/publish_ledger.py`, `publishing_report.py` | `test_upstream_md_publisher.py` (127), `test_publish_cli.py`, `test_publish_ledger.py`, `test_publishing_report.py`; real run: `out/upstream-md-branches-2026-11-10.md` (21 Bookworm + 6 Trixie branches; GitHub state **Not verified** today) |
| Publish status (branch on fork, PR detection from `refs/pull/*`, CI checks with a token) | Implemented and tested | `services/publish_status.py`, `api/routes/publish_status.py` | `test_publish_status.py` |
| Never opening a PR in v1 | Implemented and tested | `api/routes/patches.py create_pull_request`, `services/github_service.py` (GET-only client) | `test_github_service.py`, `test_automation_api.py::test_the_existing_pull_request_endpoint_still_refuses` |
| React package dashboard (selection, resolution, comparison, preview, cherry-pick, upstream.md, reports) | Implemented and tested | `frontend/src/pages/DashboardPage.tsx`, `components/` | `DashboardPage.test.tsx` (55), `ErrorAlert.test.tsx` (5) |
| FastAPI backend serving API and built dashboard on one port | Implemented and tested | `api/main.py` | `test_api.py` (55), `test_host_runtime.py` |
| Write protection with `APM_API_TOKEN`; CORS refuses `*` | Implemented and tested | `api/deps.py`, `api/main.py` | `test_api.py`, `test_environment.py` |
| `apm doctor` host checks | Implemented and tested | `doctor.py` | `test_evidence_units.py` |
| Docker image and Compose deployment (read-only root FS, `cap_drop: ALL`, non-root) | Implemented, not verified | `Dockerfile`, `docker-compose.yml`, `docker/entrypoint.sh` | `test_docker_contract.py` (27, static checks of the files) passed; no image was built today (no Docker on this Mac) |

### 5.2 Phase 2 - automation platform (uncommitted)

| Feature | Status label | Where in code | Evidence |
|---|---|---|---|
| Release tracks as validated config (`apm/` rule, unique protected branches, MERGE approval mandatory, TODO tracking) | Implemented and tested | `automation/tracks.py`, `config/tracks.yaml` | `test_automation_config.py` (11) |
| Real RT3/ST7 values (owners, ST7 branch, targets, build `BRANCH`, Jira key, notification targets) | Partially implemented | `config/tracks.yaml` | `apm automation check-config` (run 2026-11-25) lists 8 unconfirmed track values; the Jenkins URL is also `TODO`; owners, notification targets and update modes are placeholders marked TODO in comments (Section 10.4) |
| Scheduled upstream monitoring with run history and no duplicate rows | Implemented and tested | `automation/discovery.py`, `automation/worker.py` | `test_automation_pipeline.py` (sandbox git) |
| Monitoring the real `linux-6.1.y` and `Arrcus/linux` | Blocked by external access | `integrations.git.mode: disabled` | GitHub access lost ~2026-11-12 |
| Analysis: priority, relevance, status per track policy | Implemented and tested | `automation/analysis.py` (reuses v1 `CriticalityService`) | `test_automation_analysis.py` (15) |
| Duplicate detection: patch-id, referenced backport, same-run duplicate | Implemented and tested | `automation/providers/git.py`, `analysis.py` | `test_automation_analysis.py`, `test_automation_pipeline.py` (small histories only; see 9.6) |
| CVE feed beyond commit messages for the kernel (kernel CNA / OSV) | Planned (not implemented) | - | `analysis.py` uses message evidence only |
| Approval engine: 6 types, owners per track, no self-approval, history, audit | Implemented and tested | `automation/approvals.py`, `automation/auth.py` | `test_automation_pipeline.py`, `test_automation_store_and_auth.py` |
| Identity and roles (`tokens` with SHA-256 hashes, or `dev` claimed identity) | Partially implemented | `automation/auth.py` | Tested; no SSO, no token expiry, `production_ready: False` in code |
| Cherry-pick onto `apm/<track>/<component>/batch-NNNN` only; park/stop on conflict; crash recovery; rollback | Implemented and tested | `automation/orchestrator.py`, `automation/providers/git.py` | `test_automation_pipeline.py`, `test_automation_recovery.py` |
| Pushing working branches | Implemented, not verified | `providers/git.py push` | Off by default (`git.push: false`, no `APM_ALLOW_PUSH`); never run against GitHub |
| Build orchestration: trigger once, poll by stored id, timeout, automatic retry for infrastructure failures, log diagnosis | Implemented and tested | `automation/builds.py`, `automation/build_results.py` | `test_automation_pipeline.py`, `test_automation_integrations.py` |
| Build provider used today | Mocked | `providers/builders.py MockBuilder` | Shipped `builder.provider: mock` |
| Jenkins REST adapter (crumb, auth, queue, console log, artifacts, cancel, retries) | Implemented, not verified | `providers/builders.py JenkinsBuilder` | Tested against an in-process fake Jenkins only |
| SIT parameter mapping per track, refusing `TODO` parameters | Implemented and tested | `providers/sit.py` | `test_automation_integrations.py` |
| Real `RT3_ARCOS_BUILDER` / `ST7_ARCOS_BUILDER` builds | Blocked by external access | `config/tracks.yaml build` | No service account; `BRANCH` meaning unconfirmed |
| Test stages in order; required vs optional; BLOCKED propagation | Implemented and tested | `automation/testing.py` | `test_automation_pipeline.py` |
| Test runners: `builtin` checks (build result, `.deb` artifacts, kernel version not going backwards) | Implemented and tested | `providers/test_runners.py BuiltinRunner` | `test_automation_pipeline.py` |
| Test runners: unit / integration / sanity tests | Mocked | `providers/test_runners.py MockRunner` | Results labelled "simulated" |
| Jenkins test-job runner | Implemented, not verified | `providers/test_runners.py JenkinsJobRunner` | Not enabled (`tests.provider: mock`) |
| QA as a separate human stage (`QA_ACCEPTANCE`) | Implemented and tested | `orchestrator._qa`, `POST /batches/{id}/qa` | `test_qa_is_a_human_decision_and_its_absence_blocks_readiness` |
| Consolidated PR payload (one per batch) with Arrcus CI sections; readiness gate re-checked at approval | Implemented and tested | `automation/pull_requests.py`, `automation/readiness.py` | `test_the_consolidated_pr_reports_what_actually_happened`, `test_pr_readiness_cannot_be_approved_once_a_result_regresses` |
| PR creation on GitHub | Implemented, not verified | `providers/pr.py GitHubPullRequestProvider` | Off: needs `enabled: true` + `APM_AUTOMATION_ALLOW_PR_CREATE=1` + token |
| PR provider used today | Mocked | `providers/pr.py MockPullRequestProvider` | Records `MOCK-<batch id>`; nothing is sent |
| APM never merges; a person's merge is recorded | Implemented and tested | `orchestrator.record_merged` (no merge method exists in any provider) | `test_merge_is_approved_by_a_human_and_never_performed_by_apm` |
| Notifications: 10 events, dedupe, per-track filter, mock channel | Implemented and tested | `automation/notifications.py` | `test_automation_integrations.py` |
| Slack webhook and SMTP email channels | Implemented, not verified | `providers/notify.py` | Off by default; tested against fakes |
| SQLite state store (17 tables incl. `schema_version`, WAL, schema-version guard) | Implemented and tested | `automation/store.py` | `test_automation_store_and_auth.py` |
| Background worker: per-track lease locks, crash recovery, track isolation | Implemented and tested | `automation/worker.py` | `test_two_workers_never_work_the_same_track_at_once`, `test_a_discovery_run_left_running_by_a_dead_worker_is_closed` |
| Worker container (opt-in Compose overlay) | Implemented, not verified | `docker-compose.worker.yml` | Static checks in `test_automation_deployment.py`; never started |
| Automation REST API (41 endpoints) | Implemented and tested | `api/routes/automation.py`, `api/automation_schemas.py` | `test_automation_api.py` (14) |
| 9-section automation dashboard | Implemented and tested | `frontend/src/automation/` | `automation.test.tsx` (21, jsdom) |
| Re-request a withdrawn approval from the dashboard | Planned (not implemented) | API `POST /api/automation/approvals` exists; no UI button | - |
| Offline sandbox (fixture repos covering every analysis outcome) | Implemented and tested | `automation/sandbox.py`, `scripts/automation-dev.sh` | Used by the pipeline tests |
| Secret redaction before storage, API output and notifications | Implemented and tested | `automation/redact.py` | `test_credentials_in_a_build_log_are_redacted_before_storage` |
| Claude skill `apm-log-analyst`: read-only collector | Implemented and tested | `.claude/skills/apm-log-analyst/collect.py` | `test_the_collector_reads_a_real_run_and_cannot_write` |
| Claude skill `apm-log-analyst`: quality of the model's answers | Implemented, not verified | `.claude/skills/apm-log-analyst/SKILL.md` | No model evaluation was run |

<div class="page-break"></div>

## 6. System architecture

### 6.1 Overview diagram

```mermaid
flowchart LR
  UI["Browser<br/>React dashboard:<br/>Packages + 9 automation sections"]
  W["Worker process<br/>apm automation worker<br/>per-track lease locks"]
  subgraph App["app process, one uvicorn on :8080"]
    API["FastAPI /api<br/>v1 + /api/automation"]
    V1["v1 services<br/>resolve, compare, patch,<br/>upstream.md publish"]
    AS["AutomationService<br/>reads + records intent"]
  end
  ORC["Orchestrator<br/>batch state machine"]
  PROV["Providers<br/>git, builder, tests,<br/>PR, notify"]
  OUT[("out/ files<br/>mapping, plans, ledgers")]
  WS[("git workspaces")]
  DB[("SQLite state.db<br/>17 tables, WAL")]
  GH["GitHub Arrcus/*<br/>(access lost)"]
  UP["kernel.org, forges,<br/>Debian archive, OSV"]
  EXT["Jenkins/SIT: mock<br/>Slack/SMTP: off<br/>PR creation: off"]
  UI -->|"HTTP JSON"| API
  API --> V1
  API --> AS
  AS --> DB
  V1 --> OUT
  V1 --> WS
  V1 -->|"git over SSH"| GH
  V1 --> UP
  W --> ORC
  W --> DB
  ORC --> DB
  ORC --> PROV
  PROV --> WS
  PROV -.->|"disabled"| GH
  PROV -.-> EXT
```

**Key rule:** the API never runs git, builds or tests inside an automation request. A `POST` under `/api/automation` records intent (queue a run, a decision, a cancel request) and returns; the worker does the work. v1 routes do run git synchronously (comparison, preview), with long client timeouts (up to 20 minutes in `frontend/src/services/api.ts`).

### 6.2 Component responsibilities

| Component | Responsibility | Main files |
|---|---|---|
| Frontend | Hash-routed React SPA: v1 package workflow and 9 automation sections; sends `Authorization: Bearer` (v1 writes) and `X-APM-Token` / `X-APM-User` (automation writes) | `frontend/src/App.tsx`, `pages/`, `automation/`, `services/api.ts`, `services/automationApi.ts` |
| API layer | Validate input, call a service, map errors to codes; no git/GitHub logic | `src/apm/api/main.py`, `api/routes/*.py`, `api/schemas.py`, `api/automation_schemas.py`, `api/errors.py`, `api/deps.py` |
| v1 services | Catalogue, resolution, comparison, criticality, security, backports, patch preview/cherry-pick, upstream.md generation and publishing, publish status | `src/apm/services/*.py`, wired once in `services/container.py` |
| Git layer | Where git runs (local or over an SSH bridge), workspaces, fetch/log/patch-id/cherry-pick/push primitives, ref verification, ancestry probe | `src/apm/gitio/transport.py`, `workspace.py`, `workspaces.py`, `verify.py`, `ancestry.py` |
| Debian and upstream helpers | Debian index, DEP-12, watch, patches; forge URL normalisation; ref selection; strategy chain | `src/apm/debian/`, `src/apm/upstream/` |
| Automation package | Tracks config, analysis, discovery, approvals, readiness, orchestrator, builds, tests, PRs, notifications, auth, redaction, sandbox, CLI | `src/apm/automation/*.py` |
| Providers | Adapters with a mock/disabled and a real implementation each: git, Jenkins builder, SIT mapping, test runners, GitHub PR, Slack/email | `src/apm/automation/providers/` |
| State | v1: files under `out/`; automation: SQLite behind `StateStore` | `services/*_store.py`, `publish_ledger.py`, `automation/store.py` |
| Worker | Background loop: discovery schedule, auto-proposal, batch advancement under per-track locks | `src/apm/automation/worker.py` |
| CLI | `apm` command for v1 and `apm automation ...` | `src/apm/cli.py`, `src/apm/automation/cli.py`, `scripts/apm` |
| Claude skill | Read-only evidence collector and answer format for failure analysis | `.claude/skills/apm-log-analyst/` |

<div class="page-break"></div>

## 7. Frontend

### 7.1 Structure

| Item | Value (from the code) |
|---|---|
| Stack | React 18, TypeScript 5, Vite 5, Vitest 2 + Testing Library (jsdom) - `frontend/package.json` |
| Routing | A small hash router, no library: `#/section?key=value` (`frontend/src/automation/router.tsx`). The server's catch-all serves `index.html` for every non-API path (`api/main.py _serve_frontend`). |
| Data fetching | `useAsyncData` (`hooks/useApi.ts`) and `useAutoRefresh` (5-second polling, paused while the browser tab is hidden; `automation/shared.tsx`) |
| API access | One client: `services/api.ts` (`request`, `post`, `query`) with base `VITE_API_BASE_URL` (default `/api`). Automation calls are in `services/automationApi.ts`. |
| Timeouts | 30 s for quick calls; 60 s for branch listing; 120 s for publish status; 20 min for comparison, preview, cherry-pick and manual-upstream verification |
| Dev server | Vite on 5173 proxies `/api` to `127.0.0.1:8000` (`vite.config.ts`) |
| Types | `types/api.ts` (v1, generated from OpenAPI by `scripts/generate_frontend_types.py`), `types/automation.ts` (hand-written) |
| Unused dependency | `@tanstack/react-query` is declared in `package.json` but not imported anywhere in `frontend/src` |

### 7.2 Identity handling in the browser

| Header | Used for | Where it is kept | Set by |
|---|---|---|---|
| `Authorization: Bearer <APM_API_TOKEN>` | v1 writes (push, approval, file written on server) | `sessionStorage` key `apm.apiToken` (this tab only) | The dashboard asks when a write is refused |
| `X-APM-Token: <personal token>` | Automation writes, `tokens` mode | `sessionStorage` key `apm.automationToken` | "Personal token" field in the automation header |
| `X-APM-User: <identity>` | Automation writes, `dev` mode only | `sessionStorage` key `apm.devUser` | "Act as" drop-down (lists `access.users`) |

In `dev` mode the shell shows a warning banner: *"DEV MODE - identities are claimed, not verified"*. When the worker heartbeat is older than 120 s the shell shows *"The automation worker is not running, so nothing will advance"*. The frontend never sends an `Idempotency-Key` header (the API supports it for `POST /batches`).

### 7.3 Dashboard sections

| Route | Section | Purpose | Data shown | API used | Status |
|---|---|---|---|---|---|
| `#/` | A. Overview | Is the pipeline healthy; what waits for people | Health (`HEALTHY` / `ATTENTION` / `WORKER_STOPPED`), counters (runs, updates, security pending, approvals pending, QA pending, PRs ready), per-track current/target version and latest batch, integrations, auth mode | `GET /automation/overview` | Implemented and tested |
| `#/tracks` | B. Tracks | One card per track, never mixed | Components, protected/upstream branches, versions and their source (config or repository), missing commits, update counts, latest run/batch, owners, unconfirmed `TODO` values | `GET /tracks`; `POST /tracks/{id}/discover`, `/pause`, `/resume` | Implemented and tested |
| `#/discovery` | C. Discovery | Every discovered upstream commit and why it was classified so; build a batch | Filters: track, priority, CVE, repository, status, text; status, priority, CVEs, duplicate status, relevance reason | `GET /updates`; `POST /batches`; `POST /updates/{id}/review` (CANDIDATE or NOT_RELEVANT, reason required) | Implemented and tested |
| `#/approvals` | D. Approvals | Every human gate waiting, and decisions made | Pending and decided approvals, risk, requester, decider, comment | `GET /approvals`; `POST /approvals/{id}/approve`, `/reject` (comment required, confirmation dialog) | Implemented and tested |
| `#/pipeline` | E. Pipeline | One batch from monitoring to merge | 11 stages with status, attempt, failure reason; readiness checks and blockers; cherry-pick items | `GET /batches`, `/batches/{id}`, `/batches/{id}/pipeline`, `/tracks/{id}/pipeline`; `POST cancel` (reason required), `retry`, `rollback`, `skip-conflicts`, `qa` | Implemented and tested |
| `#/builds` | F. Builds and tests | Builds, logs, artifacts, test stages | Job, number, status, failure category, duration; log tail with diagnosis evidence | `GET /builds`, `/builds/{id}/log` | Implemented and tested |
| `#/pull-requests` | G. Pull requests | One consolidated PR per batch and the human steps after it | Title, body preview, compare link, provider, status, review status | `GET /pull-requests`; `POST /batches/{id}/review`, `/batches/{id}/merged` | Implemented and tested |
| `#/logs` | H. Logs and audit | What the automation did and what people did | Logs (level filter), audit trail, runs, notifications (SENT / SUPPRESSED / FAILED) | `GET /logs`, `/audit`, `/runs`, `/notifications` | Implemented and tested |
| `#/config` | I. Configuration | Read-only configuration | Config source and fingerprint, integrations, credential **variable names** (never values), roles, tracks with unconfirmed values | `GET /config` | Implemented and tested |
| `#/packages` | v1 package dashboard | Per-package workflow | Release/package/branch selection, resolution and evidence, comparison commit table, preview, cherry-pick, `debian/upstream.md` generate/push, publish status, report download | `GET /health`, `/releases`, `/packages`, `/branches`, `/upstream/{pkg}`, `/reports`; `POST /comparison`, `/patches/preview`, `/patches/cherry-pick`, `/upstream/verify`, `/upstream-md/generate`, `/upstream-md/pr`, `/upstream/content-base/approve`; `GET /publish-status` | Implemented and tested |

All automation paths above are under `/api/automation`. Tests are jsdom-based (`automation.test.tsx`, `DashboardPage.test.tsx`). A visual and accessibility review in a real browser was **Not verified**.

<div class="page-break"></div>

## 8. Backend and API

### 8.1 Module table

| Module | Responsibility |
|---|---|
| `api/main.py` | Builds the FastAPI app; CORS from `APM_CORS_ORIGINS` (refuses `*`); mounts all routers under `/api`; `GET /health` liveness; serves the built dashboard |
| `api/deps.py` | `container()` dependency; `require_write_access` (Bearer `APM_API_TOKEN`, constant-time compare) |
| `api/errors.py` | Maps v1 `ErrorCode` to HTTP status (for example `BASE_MOVED` 409, `PULL_REQUESTS_DISABLED` 403, `TIMEOUT` 504) |
| `api/schemas.py`, `api/automation_schemas.py` | Request models (automation requests forbid unknown fields) and response shapes |
| `api/routes/*.py` | 9 routers: health, catalog, upstream, comparison, patches, upstream_md, publish_status, reports, automation |
| `services/container.py` | Builds every v1 service once (CLI, API and tests share it); `capabilities()` for `/api/health` |
| `services/catalog_service.py` | Releases, packages per release, real fork branches |
| `services/upstream_service.py`, `resolve.py`, `upstream/*` | Automatic and manual (still verified) upstream resolution |
| `services/mapping_store.py` | Serves the verified mapping from `out/upstream-resolutions.json` instead of recomputing |
| `services/comparison_service.py`, `backport_service.py`, `patch_id_service.py` | Missing / present / ARCoS-only commit sets |
| `services/criticality_service.py`, `security_service.py` | Evidence-based criticality; Debian and OSV.dev evidence |
| `services/patch_service.py` | Preview and cherry-pick on new `upstream/` branches |
| `services/upstream_md_service.py`, `metadata_batch_service.py`, `upstream_md_publisher.py`, `publish_ledger.py`, `publish_status.py` | `debian/upstream.md` generation, plan, push-only publishing, ledger, status |
| `services/github_service.py` | GitHub read-only client (GET only), Compare Link builder, PR body builders |
| `automation/service.py` | Automation facade: wiring from config, actions with role checks, read models |
| `automation/*` (others) | See Sections 9 to 14 |

### 8.2 v1 endpoints (24 routes under `/api`, plus `GET /health`)

Auth: reads are open. "Token" means `Authorization: Bearer <APM_API_TOKEN>` is required **only when `APM_API_TOKEN` is set**; without it the deployment is as open as its network (reported by `/api/health` as `api_token_required: false`).

| Method | Path | Purpose | Auth | Request | Response |
|---|---|---|---|---|---|
| GET | `/health` | Liveness (no git, no disk) | none | - | `{status, version}` |
| GET | `/api/health` | What this deployment can do | none | - | `HealthResponse` (`capabilities`: token required, private access measured, push enabled, `pull_requests: "never"`, git, mapping, storage) |
| GET | `/api/health/workspace` | Git host reachable, workspace writable | none | - | probe result |
| GET | `/api/releases` | Debian releases | none | - | `DebianRelease[]` |
| GET | `/api/packages` | Packages (optionally per release) | none | `?release` | `Package[]` |
| GET | `/api/packages/{package}` | One package | none | - | `Package` / 404 |
| GET | `/api/branches` | Fork's real branches, shipped one flagged | none | `?package&release` | `Branch[]` |
| GET | `/api/upstream/{package}` | Resolve upstream | none | `?release&arcos_branch&refresh` | `UpstreamResolution` |
| POST | `/api/upstream/resolve` | Same, as POST | none | `ResolveRequest` | `UpstreamResolution` |
| POST | `/api/upstream/verify` | Verify a user-supplied upstream | none | `ManualUpstreamRequest` | `UpstreamResolution` |
| GET | `/api/upstream/{package}/evidence` | Resolution evidence | none | `?release` | `ResolutionEvidence[]` |
| POST | `/api/upstream/content-base/approve` | Record a person's approval of a content-matched base tag | Token (always checked) | `ContentBaseApprovalRequest` (`confirm=true`, `verified_by`) | approval record |
| POST | `/api/comparison` | Full comparison | none | `ComparisonRequest` | `ComparisonResult` |
| GET | `/api/comparison/{package}` | Same, as GET | none | `?release&arcos_branch&refresh` | `ComparisonResult` |
| GET | `/api/commits/{package}` | Commit lists only | none | `?release&arcos_branch&kind=missing\|arcos_only\|already_backported\|all` | lists |
| POST | `/api/patches/preview` | Try a selection in a throwaway workspace | none | `PatchRequest` | `CherryPickPreview` |
| POST | `/api/patches/cherry-pick` | Apply to a new `upstream/...` branch; push only if asked | Token when `push=true` | `CherryPickRequest` (`expected_base_sha` required) | `CherryPickResult` (+ PR title/body, `pr_create_url` once pushed) |
| POST | `/api/pull-requests` | Always refused | - | - | 403 `PULL_REQUESTS_DISABLED` |
| GET | `/api/pull-requests/{number}` | Read a PR (GitHub API, token) | none | `?package&release` | `PullRequest` |
| POST | `/api/upstream-md/generate` | Render `debian/upstream.md` | Token when `write_local=true` | `UpstreamMdRequest` | `UpstreamMdDocument` |
| POST | `/api/upstream-md/pr` | Push one package's reviewed file (or dry run) | Token unless `dry_run`; `confirm=true` | `UpstreamMdPrRequest` (`push_only` must be true; extra fields refused) | `PublishResult` |
| GET | `/api/upstream-md/prs` | Ledger entries | none | `?release` | `PublishResult[]` |
| GET | `/api/publish-status` | Branch, PR (from `refs/pull`), checks | none | `?package&branch&base` | `PublishStatusReport` |
| GET | `/api/reports` | Generated reports on disk | none | - | `ReportFile[]` |
| GET | `/api/reports/{name}` | Download one (name matched against a fixed listing; no path joining) | none | - | file |

### 8.3 Automation endpoints (41 routes under `/api/automation`)

Auth: every GET is open. Every POST needs an authenticated automation identity (`X-APM-Token` in `tokens` mode; `X-APM-User` in `dev` mode, plus the Bearer `APM_API_TOKEN` if one is configured). Role checks are in `automation/service.py` and `automation/auth.py`. Errors: `{code, message, detail}` with 400 `INVALID_REQUEST`, 401 `IDENTITY_REQUIRED`, 403 `FORBIDDEN`, 404 `NOT_FOUND`, 409 `CONFLICT`; 503 `AUTOMATION_UNAVAILABLE` when the config or database cannot load (the v1 API keeps working).

| Method | Path | Purpose | Role | Request body | Response |
|---|---|---|---|---|---|
| GET | `/me` | Caller identity | none | - | `IdentityOut` |
| GET | `/identities` | Dev mode: identities to act as (empty otherwise) | none | - | `{mode, identities}` |
| GET | `/config` | Config view; credential variable **names** only | none | - | config view |
| GET | `/worker` | Worker heartbeat | none | - | `{running, last_heartbeat, id, age_seconds}` |
| GET | `/overview` | Executive overview | none | - | `OverviewOut` |
| GET | `/tracks` | All track views | none | - | track views |
| GET | `/tracks/{track_id}` | One track | none | - | track view / 404 |
| GET | `/tracks/{track_id}/pipeline` | Latest batch's pipeline | none | - | pipeline |
| POST | `/tracks/{track_id}/discover` | Queue a discovery run (or return the queued/running one) | operator | - | `RunOut` (202) |
| POST | `/tracks/{track_id}/pause` | Pause monitoring and proposals | operator | - | track view |
| POST | `/tracks/{track_id}/resume` | Resume | operator | - | track view |
| GET | `/updates` | Discovered updates | none | `?track&priority&cve&repository&status&q&component&limit<=2000` | `UpdateOut[]` |
| GET | `/updates/{update_id}` | One update | none | - | `UpdateOut` |
| POST | `/updates/{update_id}/review` | Manual status change of an update not in a batch | operator | `{status, reason}` | `UpdateOut` |
| GET | `/batches` | Batches | none | `?track&status` | `BatchOut[]` |
| POST | `/batches` | Select updates into a new batch (waits for UPDATE_SELECTION) | operator | `{track, component, update_ids[], title?}`; optional `Idempotency-Key` header | `BatchOut` (201) |
| GET | `/batches/{batch_id}` | Batch detail (items, stages, approvals, builds, tests, PR, readiness, logs) | none | - | detail |
| GET | `/batches/{batch_id}/pipeline` | Batch pipeline | none | - | pipeline |
| POST | `/batches/{batch_id}/cancel` | Request cancel | operator | `{reason}` | `BatchOut` |
| POST | `/batches/{batch_id}/retry` | Retry the failed stage | operator | - | `BatchOut` |
| POST | `/batches/{batch_id}/rollback` | Reset the working branch to its base; restart at BRANCH_PREP | operator | `{reason}` | `BatchOut` |
| POST | `/batches/{batch_id}/skip-conflicts` | Set conflicting commits aside (stop mode) | operator | - | `BatchOut` |
| POST | `/batches/{batch_id}/review` | Owner review decision | approver + track owner | `{decision: APPROVED\|CHANGES_REQUESTED, comment}` | `BatchOut` |
| POST | `/batches/{batch_id}/merged` | Record that a person merged the PR | approver + track owner | `{merge_sha, comment}` | `BatchOut` |
| POST | `/batches/{batch_id}/qa` | QA records PASSED/FAILED (decides the open QA_ACCEPTANCE) | qa + track QA owner | `{result, comment}` | `ApprovalOut` |
| GET | `/approvals` | Approvals | none | `?state&track&type` | `ApprovalOut[]` |
| GET | `/approvals/{approval_id}` | One approval | none | - | `ApprovalOut` |
| POST | `/approvals` | Ask again for a gate's approval | operator | `{batch_id, type, comment}` | `ApprovalOut` (201) |
| POST | `/approvals/{approval_id}/approve` | Approve | approver (QA: qa) + track owner, not the requester | `{comment}` (required for MERGE) | `ApprovalOut` |
| POST | `/approvals/{approval_id}/reject` | Reject | same as approve | `{comment}` (required) | `ApprovalOut` |
| GET | `/runs` | Runs | none | `?track` | `RunOut[]` |
| GET | `/runs/{run_id}` | One run | none | - | `RunOut` |
| GET | `/builds` | Builds with their test rows | none | `?track` | builds |
| GET | `/builds/{build_id}/log` | Redacted log, artifacts, diagnosis evidence | none | - | log view |
| GET | `/tests/{test_id}` | One test result | none | - | test result |
| GET | `/pull-requests` | Consolidated PR records | none | `?track` | PR list |
| GET | `/pull-requests/{pr_id}` | One PR record | none | - | PR |
| GET | `/notifications` | Notification history | none | `?track` | list |
| GET | `/logs` | Logs | none | `?track&batch_id&level&run_id&limit<=2000` | list |
| GET | `/audit` | Audit trail | none | `?track&actor_name&limit<=2000` | list |
| GET | `/stages` | Stage names in order | none | - | `string[]` |

`admin` holds every role (`Identity.has`), but approvals still require membership of the track's `owners` lists.

<div class="page-break"></div>

## 9. Upstream discovery and analysis

APM finds upstream commits in two ways. Both reuse the same evidence rules.

| | v1 comparison (per package, on demand) | Automation discovery (per track, scheduled) |
|---|---|---|
| Trigger | A person, via dashboard or `apm compare` | Worker schedule (`monitoring.interval_minutes`, 360 shipped) or `POST /tracks/{id}/discover` |
| Range | `UPSTREAM ^ARCOS` (relevant upstream) and `ARCOS ^UPSTREAM` (ARCoS-specific), head-based; `merge-base --all` only proves the histories are related | `upstream_branch ^protected_branch`, no merges |
| Presence / duplicates | Tiered: DEFINITELY_PRESENT (trailer or patch-id), PROBABLY_PRESENT (reverse-apply or all added lines present), MISSING, UNKNOWN; revert pairing | ALREADY_PRESENT (patch-id), REFERENCED (protected commit names it), DUPLICATE_OF_UPDATE (same patch-id in this run), UNIQUE |
| Criticality evidence | Commit message + Debian patches/changelog + OSV.dev | Commit message only |
| Output | `ComparisonResult` (not stored, except a snapshot of headline numbers in `out/comparisons/`) | Rows in SQLite `updates`, one per (track, component, sha), kept forever |

### 9.1 How automation discovery works

1. `LocalGitProvider.discover` fetches the protected branch into `refs/apm/origin` and the upstream branch into `refs/apm/upstream` (fully qualified `refs/heads/<branch>` sources, which avoids a `fetch.prune` bug seen on the Mac).
2. It counts the missing range, reads up to `max_commits_per_run` commits **oldest first** with their file lists, computes patch-ids for both sides (v1 `PatchIdService`), collects every SHA that protected-branch commit messages reference (`commit <sha> upstream`, `(cherry picked from commit <sha>)`, `[ Upstream commit <sha> ]`), and reads versions from `Makefile` (kernel) or `debian/changelog` (package).
3. `UpdateAnalyzer.analyze` assigns priority, relevance, duplicate status and status (9.2-9.4).
4. `DiscoveryService` inserts each commit with `INSERT OR IGNORE` on the unique key `(track_id, component, sha)`. A known commit is never duplicated; only its duplicate status may be refreshed if it has since landed on the protected branch.
5. Track state stores the tips, merge base, versions, missing count and any patch-id note. New CRITICAL open updates raise a `security_update_discovered` notification.
6. On the next tick the orchestrator may **propose** (not approve) a batch: CANDIDATE updates not in a batch, highest priority first, capped at `max_commits_per_batch` (25), then put back in upstream order for cherry-picking.

```mermaid
sequenceDiagram
  autonumber
  participant API as API
  participant W as Worker
  participant D as Discovery
  participant G as Git provider
  participant A as Analyzer
  participant S as SQLite
  API->>S: run QUEUED (operator or schedule)
  W->>S: take lease lock track:id
  W->>D: run(run_id)
  D->>G: discover(component, limit)
  G->>G: fetch both branches into refs/apm/*
  G->>G: count, log oldest-first, files
  G->>G: patch-ids, references, versions
  G-->>D: DiscoveryRange
  loop each commit read
    D->>A: analyze(commit, policy)
    A-->>D: priority, duplicate, status
    D->>S: INSERT OR IGNORE (track, component, sha)
  end
  D->>S: track state, run SUCCEEDED, next run time
  D->>S: notification for new CRITICAL (deduped)
  W->>S: propose batch (waits for UPDATE_SELECTION)
```

### 9.2 Duplicate detection (automation)

Checked in this order (`analysis.py _duplicate`):

| Result | Rule |
|---|---|
| `ALREADY_PRESENT` | The commit's patch-id equals the patch-id of a commit on the protected branch |
| `REFERENCED` | A protected-branch commit message names this SHA or its mainline SHA (prefix of at least 7 characters) |
| `DUPLICATE_OF_UPDATE` | Same patch-id as an earlier commit in the same run |
| `UNIQUE` | None of the above |

Any non-unique result sets the update's status to `DUPLICATE`. A cherry-pick that turns out empty also marks the update `DUPLICATE` ("already in the branch").

### 9.3 Priority (CVE / `Cc: stable` / `Fixes:`)

From v1 `CriticalityService.assess`, mapped in `analysis.py`:

| Evidence in the commit message | v1 criticality | Automation priority |
|---|---|---|
| `CVE-YYYY-NNNN`, advisory id (DSA, DLA, USN, GHSA, RHSA), or a `Security:` / `Vulnerability:` trailer in the body | CRITICAL | **CRITICAL** |
| `Cc: ...stable@...` | STABLE_RELEVANT | **HIGH** |
| `Fixes: <sha>` trailer | NORMAL | **MEDIUM** |
| No evidence | UNKNOWN | **LOW** |
| `Revert "..."` of a commit that names a CVE/advisory | (evidence: "may undo a security fix") | **REVIEW** |

Words like "fix" or "crash" in a subject never raise priority. Ranking used for selection: CRITICAL < HIGH < REVIEW < MEDIUM < LOW.

### 9.4 Relevance and status

Relevance uses the track's path filters: a path ending in `/` is a prefix, anything else an `fnmatch` pattern. `include_paths` (if set) must be touched; a commit touching only `ignore_paths` is NOT_RELEVANT; no file list gives UNCERTAIN. Shipped `ignore_paths`: `Documentation/`, `sound/`, `drivers/gpu/`, `drivers/staging/` - marked TODO in the config.

Status is decided in this order (`analysis.py _status`):

| # | Condition | Status |
|---|---|---|
| 1 | Not UNIQUE | `DUPLICATE` |
| 2 | Subject is `Linux x.y.z` (stable release marker) | `CANDIDATE` in catch-up mode, else `RELEASE_MARKER` |
| 3 | NOT_RELEVANT | `NEEDS_REVIEW` if it names a CVE, else `NOT_RELEVANT` |
| 4 | Reverts a security fix | `NEEDS_REVIEW` |
| 5 | Track mode is `catch-up` | `CANDIDATE` |
| 6 | Priority at or above `min_priority` (HIGH shipped) | `CANDIDATE` |
| 7 | Relevance UNCERTAIN and it names a CVE | `NEEDS_REVIEW` |
| 8 | Otherwise | `DISCOVERED` (can be selected by hand) |

An operator can move an update that is not in a batch between CANDIDATE, NOT_RELEVANT, NEEDS_REVIEW and DISCOVERED with a reason (audited).

### 9.5 v1 comparison limits

| Limit | Value | Behaviour beyond it |
|---|---|---|
| Commits listed per comparison | 500 (`ComparisonService.max_commits`) | Truncated and reported |
| patch-id per side | 2,000 newest (`PatchIdService.limit`) | Reported, not silently zero |
| Total commits for diff-based checks | 5,000 (`max_total_commits`) | Content checks skipped; commits UNKNOWN, never assumed missing |
| Content (reverse-apply / line) checks | 1,000 (`settings.yaml comparison.content_check_limit`) | UNKNOWN |

### 9.6 Automation discovery limits (important at kernel scale)

| Limit | Shipped value | Effect | Tested? |
|---|---|---|---|
| `max_commits_per_run` | 2,000, **oldest** first | There is **no cursor**: each run reads the same oldest 2,000 missing commits until the protected branch absorbs them. Newer fixes (including newer CVE fixes) are not discovered while the gap is larger than 2,000. `docs/automation-platform/05-UPSTREAM-MONITORING.md` says "the next run continues"; the code does not do that. | No test covers truncation |
| patch-id window | Computed only when the gap is at most 20,000 commits; then only for the **newest** 5,000 per side (`git log -n 5000`) | Gap above 20,000 (RT3 as reported): patch-id duplicate detection is off, with a note. Gap 5,000 to 20,000 (ST7 as reported): the oldest commits - exactly the ones discovery reads - get no patch-id, so ALREADY_PRESENT and DUPLICATE_OF_UPDATE cannot fire for them, **and no note is recorded**. REFERENCED detection still works. | No test covers this |
| Commit body / file list stored | 20,000 characters / 200 files | Truncated |
| CVE coverage | Commit message only | Kernel stable commits rarely name a CVE (design pack: 71 of 27,015 RT3-gap commits - **Not verified**). A kernel CVE feed is Planned. |
| Time and memory at kernel scale | - | **Not verified** (no access to `Arrcus/linux`) |

These two findings come from reading the code on 2026-11-25. They do not affect the sandbox (small histories) and should be fixed or accepted before real RT3/ST7 use (Section 21).

<div class="page-break"></div>

## 10. RT3 and ST7 track management

### 10.1 What RT3 and ST7 are

From `config/tracks.yaml`: RT3 is "ARCoS R-train 3 (**not PREEMPT_RT**). Kernel 6.1.55, follows linux-6.1.y". ST7 is "ARCoS S-train 7. Kernel 6.1.164, follows linux-6.1.y". Both are ARCoS **release trains** on the 6.1 kernel, both following `linux-6.1.y` from kernel.org stable. These are configured values. Their live versions are read from the repository's `Makefile` only when git is enabled, which it is not, so the live versions are **Unconfirmed**. The investigation evidence the config cites (`~/apm-analysis`, 2026-11-17/22) was not re-checked by this review.

### 10.2 Real configuration values

| Field | RT3 | ST7 |
|---|---|---|
| `id` / `name` | `rt3` / RT3 | `st7` / ST7 |
| `release_label` | R8.7.1A | **TODO** ("S-train label") |
| Component | `linux` (kernel) | `linux` (kernel) |
| `repository` | `ssh://git@github.com/Arrcus/linux.git` | `ssh://git@github.com/Arrcus/linux.git` |
| `protected_branch` | `RT3` | **`TODO-confirm: ST7`** |
| `upstream_repository` | kernel.org `stable/linux.git` | kernel.org `stable/linux.git` |
| `upstream_branch` | `linux-6.1.y` | `linux-6.1.y` |
| `current_version` (documented) | 6.1.55 | 6.1.164 |
| `target_version` | **TODO** (linux-6.1.y was 6.1.192 on 2026-11-06 per comment) | **TODO** |
| `update_policy.mode` | `security`, `min_priority: HIGH` (comment: TODO confirm, decision D1) | `catch-up` (comment: TODO confirm, D1) |
| Batch cap / on conflict | 25 / `park` (defaults) | 25 / `park` |
| Monitoring | every 360 min, 2,000 commits per run | same |
| `build.job` | `RT3_ARCOS_BUILDER` ("exists in Jenkins; never triggered by APM yet") | `ST7_ARCOS_BUILDER` |
| Build parameters | `BRANCH`: **TODO**; `DEBIAN_RELEASE: bookworm`; `TARGETS: sa` | `BRANCH`: **TODO**; `DEBIAN_RELEASE: bookworm`; `TARGETS: sa` |
| Build timeout / poll / retries | 240 min / 60 s / 1 | same |
| Artifact path | `/nfs1/newdaily/{working_branch}/` | same |
| Approvals required | all six, including BUILD; no self-approval | same |
| Owners | placeholders `rt3-approver@example.invalid`, `qa@example.invalid`, `operator@example.invalid` (TODO) | placeholders (TODO) |
| Notifications | email `[]`, Slack `""` (TODO) | same |
| `pull_request.jira_key` | `TODO-JIRA` | `TODO-JIRA` |
| Working branch | `apm/rt3/linux/batch-0001`, ... | `apm/st7/linux/batch-0001`, ... |

Global integrations as shipped: `git.mode: disabled`, `git.push: false`, `builder.provider: mock` (Jenkins URL is TODO), `tests.provider: mock`, `pull_requests.provider: mock` with `enabled: false`, notifications mock only.

### 10.3 Isolation rules

| Rule | Enforced by |
|---|---|
| Separate state: every update, batch, run and approval row carries `track_id`; unique `(track_id, component, sha)` | `store.py` schema |
| Separate execution: lease lock `track:<id>` per track; an exception in one track does not stop the other | `worker.py tick` |
| No shared batch: all updates in a batch must belong to the same track and component | `orchestrator.create_batch` ("tracks never share a batch") |
| No shared protected branch: two tracks may not name the same (repository, protected branch) | `tracks.py AutomationConfig._unique` |
| Separate clones: `<workspace>/automation/<track>/<component>` | `providers/git.py workspace` |
| Separate owners: only a track's own approvers / QA owners decide its approvals | `auth.py may_approve` |
| Separate numbering and branches: `apm/rt3/...` vs `apm/st7/...`, batch numbers per track | `tracks.py working_branch`, `create_batch` |

### 10.4 Protected-branch safety

| Safeguard | Where |
|---|---|
| Working-branch template must start with `apm/`; a protected branch inside `apm/` is refused at config load | `tracks.py Track._safety` |
| The protected branch is only fetched into `refs/apm/origin`; it is never a local branch, never checked out by name, never pushed | `providers/git.py` |
| Every write (create, reset, cherry-pick, push) checks the branch is under `apm/` and is not the protected branch | `providers/git.py _require_working` |
| Push needs `integrations.git.push: true` **and** `APM_ALLOW_PUSH=1`; it pushes `<sha>:refs/heads/<branch>` and is never forced | `providers/git.py push`, `gitio/workspace.py push_commit` |
| No merge, rebase, force-push or branch-delete command exists anywhere in `src/` | checked with `grep` on 2026-11-25 |
| A track value that is still `TODO` (for example build `BRANCH`) stops the action before any real system is reached | `providers/sit.py`, `providers/builders.py` |

One weak spot: the builtin `kernel_validation` test checks "the protected branch changed to a commit APM created", but the orchestrator always passes `protected_moved_by_apm: False` (`orchestrator._testing`), so that part of the check can never fail. The protection itself comes from the code paths above, not from this test.

**Unconfirmed values** (`apm automation check-config`, run 2026-11-25): `rt3.components[0].target_version`, `rt3.build.parameters.BRANCH`, `rt3.pull_request.jira_key`, `st7.release_label`, `st7.components[0].protected_branch`, `st7.components[0].target_version`, `st7.build.parameters.BRANCH`, `st7.pull_request.jira_key`. Also TODO: `integrations.builder.jenkins.url`, the owners of both tracks, notification targets, the RT3/ST7 update modes (decision D1) and `ignore_paths`. Free-text `todo` notes in the config: RT3 owners not named; RT3 security-only vs catch-up undecided; merging into RT3 triggers Arrcus auto-cherry-pick (`dst-cherry` to `aminor`) and needs agreement with CI owners; ST7 branch created after GitHub access was lost, so its name and base are unverified; ST7 owners not named.

```mermaid
flowchart TB
  U["linux-6.1.y<br/>kernel.org stable, fetched only"]
  R["RT3<br/>protected, fetched only"]
  S["ST7<br/>protected, name TODO"]
  WR["apm/rt3/linux/batch-NNNN<br/>lock track:rt3"]
  WS["apm/st7/linux/batch-NNNN<br/>lock track:st7"]
  R -->|"created at tip"| WR
  S -->|"created at tip"| WS
  U -->|"cherry-pick -x"| WR
  U -->|"cherry-pick -x"| WS
  WR -.->|"PR, a person merges"| R
  WS -.->|"PR, a person merges"| S
```

<div class="page-break"></div>

## 11. Approval workflow

### 11.1 Approval types

| Type | Requested at stage | Code default | Shipped config | Who may decide | Notes |
|---|---|---|---|---|---|
| `UPDATE_SELECTION` | SELECTION_APPROVAL | required | required | `approver` role and in the track's `owners.approvers` | Requester is the batch creator (an operator, or `scheduler` for proposals) |
| `CHERRY_PICK` | BRANCH_PREP | required | required | approver owner | Nothing is created on disk before this |
| `BUILD` | BUILD | **not** required | required ("a real build costs 2-3 hours of a shared builder") | approver owner | |
| `QA_ACCEPTANCE` | QA | required | required | `qa` role and in `owners.qa` | Forced for manual/jenkins QA runners whatever the policy; also via `POST /batches/{id}/qa` |
| `PR_READINESS` | PR_PREPARATION | required | required | approver owner | Readiness is re-evaluated at the moment of approval; a regression vetoes it |
| `MERGE` | MERGE | always (cannot be turned off) | required | approver owner | A comment is required. Approval means "a person may merge"; APM does not merge |

Owner review is a separate step, not an approval row: an approver-owner records `APPROVED` or `CHANGES_REQUESTED` on the PR record (`POST /batches/{id}/review`).

### 11.2 Rules (enforced in code)

- Only an authenticated identity can decide (`auth.may_approve`).
- The requester may not approve their own request unless `allow_self_approval: true` (false shipped).
- A rejection needs a comment (route); a MERGE approval needs a comment (engine).
- Only a PENDING request can be decided; the state is re-read inside a transaction, so two people cannot both decide it.
- Opening a request is idempotent: if a PENDING one exists for the gate, it is returned.
- On cancel or rejection, open requests become `WITHDRAWN`. On retry or rollback, downstream decisions (BUILD, QA, PR readiness, MERGE) are superseded (`WITHDRAWN`, comment "[superseded: reason]").
- Every request, decision, withdrawal and supersession is written to the `audit` table.

```mermaid
stateDiagram-v2
  [*] --> PENDING: gate reached (request)
  PENDING --> APPROVED: owner approves
  PENDING --> REJECTED: owner rejects (comment)
  PENDING --> WITHDRAWN: batch cancelled or rejected
  APPROVED --> WITHDRAWN: superseded by retry or rollback
  REJECTED --> WITHDRAWN: superseded by retry or rollback
  APPROVED --> [*]
  REJECTED --> [*]
  WITHDRAWN --> [*]
```

### 11.3 Batch lifecycle

```mermaid
flowchart TD
  A["Batch created<br/>operator or auto-proposal"] -->|"UPDATE_SELECTION and<br/>CHERRY_PICK approved"| BP["BRANCH_PREP<br/>create apm/... at protected tip"]
  BP --> CP["CHERRY_PICK<br/>upstream order, park or stop on conflict"]
  CP -->|"BUILD approved"| B["BUILD<br/>trigger once, poll, retry infra errors"]
  B --> T["TESTING<br/>required stages must pass"]
  T --> Q["QA<br/>QA_ACCEPTANCE by a QA owner"]
  Q --> PR["PR_PREPARATION<br/>readiness check, PR payload"]
  PR -->|"PR_READINESS approved"| OR["OWNER_REVIEW<br/>APPROVED or CHANGES_REQUESTED"]
  OR -->|"MERGE approved (comment)"| MA["MERGE_APPROVED<br/>a person merges on GitHub"]
  MA -->|"merge recorded by an owner"| MD["MERGED"]
  A -.->|"rejected"| X["REJECTED"]
  B -.->|"failed"| F["FAILED or BLOCKED<br/>person retries, rolls back or cancels"]
  T -.->|"failed"| F
  Q -.->|"failed"| F
```

Batch statuses: `WAITING_APPROVAL`, `QUEUED`, `RUNNING`, `WAITING_QA`, `BLOCKED`, `FAILED`, `READY_FOR_REVIEW`, `IN_REVIEW`, `MERGE_APPROVED`, `MERGED`, `REJECTED`, `CANCELLED`. Stage statuses: `PENDING`, `WAITING_APPROVAL`, `RUNNING`, `PASSED`, `PASSED_WITH_WARNINGS`, `FAILED`, `SKIPPED`, `BLOCKED`, `CANCELLED`.

### 11.4 APM never merges

There is no merge call in any provider or service (Section 10.4). The MERGE gate only moves the batch to `MERGE_APPROVED`. A repository owner merges on GitHub, then an approver-owner records it (`POST /batches/{id}/merged` with the merge SHA); only then is the batch `MERGED`. In v1, `POST /api/pull-requests` always returns 403 and no code opens a PR.

### 11.5 Audit actions recorded

`discovery.requested`, `batch.created`, `approval.requested`, `approval.approved`, `approval.rejected`, `approval.withdrawn`, `approval.superseded`, `build.triggered`, `batch.cancel_requested`, `batch.retry`, `batch.rollback`, `batch.skip_conflicts`, `review.approved`, `review.changes_requested`, `batch.merged_recorded`, `track.paused`, `track.resumed`, `update.reviewed`. Each row has time, actor, track, batch, subject and redacted details.

<div class="page-break"></div>

## 12. Git and cherry-pick

### 12.1 Git operations that exist

| Operation | v1 (`gitio/workspace.py`) | Automation (`providers/git.py`) |
|---|---|---|
| Create/reuse a repository | `ensure`, `set_remote` | per track/component workspace |
| Fetch | `fetch` (blobless by default) into `refs/apm/<name>`; `backfill_blobs` | full fetch of protected and upstream branches into `refs/apm/origin` / `refs/apm/upstream` |
| Read history | `rev-parse`, `merge-base --all`, `merge-base --is-ancestor`, `rev-list --count`, `log`, `show --stat`, `patch-id --stable` | `git log --reverse --no-merges --name-only`, `git log --format=%B` (references) |
| Read remote refs | `ls-remote` (`gitio/verify.py`), `remote_ref` | - |
| Create a branch | `checkout -q -B <new> <start>` | same, only `apm/...` |
| Cherry-pick | `cherry-pick -x <sha>`, `cherry-pick --abort`, `diff --name-only --diff-filter=U` | same |
| Reset a working branch | - | `reset -q --hard`, `clean -qfd`, re-create the `apm/` branch at a SHA (recovery, rollback) |
| Write a file commit | `commit_file_on` (new commit on a base, for `debian/upstream.md`), `diff --check` | - |
| Push | `push_commit <sha>:refs/heads/<branch>` (never forced; refused if `APM_ALLOW_PUSH` unset) | same, only `apm/...`, also needs `git.push: true` |
| Never | merge, rebase, force push, delete branch, push to a target/protected branch | same |

Where git runs is configuration: locally, or over an SSH bridge for private repositories (`gitio/transport.py`, `APM_GIT_BACKEND`, `APM_PRIVATE_REPOSITORY_PATTERNS`).

### 12.2 Working-branch rules

| Workflow | Branches it may create | Refused |
|---|---|---|
| v1 patch cherry-pick | `upstream/<package>/<timestamp>` (or a caller name under `upstream/` with safe characters) | anything outside `upstream/`, the target branch itself, an existing branch on the fork |
| v1 `debian/upstream.md` | `debian-upstream-tracking`, `debian-upstream-tracking-trixie`, legacy `upstream-metadata/<release>/<package>` | anything else, any name equal to the target branch |
| Automation | `apm/<track>/<component>/batch-<NNNN>` | anything outside `apm/`, the protected branch |

### 12.3 Conflict handling

| Situation | v1 | Automation |
|---|---|---|
| Conflict | Series stops at the conflicting commit; nothing is pushed; workspace discarded; the conflict files are reported | `on_conflict: park` (shipped): abort that commit, record CONFLICT with files, continue; stage ends `PASSED_WITH_WARNINGS`, PR body lists parked commits, resolvers notified. `stop`: batch BLOCKED; a person skips the conflicts, rolls back or cancels |
| Empty pick (already present) | skipped (`cherry-pick --skip`) and the series continues; a preview where nothing would change reports `EMPTY` | update marked DUPLICATE, continue |
| Other git error | FAILED | stage FAILED |
| No commit applied at all | - | stage FAILED |
| Resolve conflicts automatically | never | never |

### 12.4 Recovery and rollback

- **Crash during cherry-pick:** each applied commit's SHA is stored as `checkpoint_sha` before the next one starts. On restart the working branch is reset to the checkpoint and only items with no recorded result are applied (`test_a_crash_mid_cherry_pick_resumes_from_the_last_recorded_commit`).
- **Rollback (operator):** reset the `apm/` branch to `base_sha`, cancel any build, clear item results, supersede downstream approvals, delete the PR record, restart at BRANCH_PREP (CHERRY_PICK approval is kept; selection stays approved).
- **Retry:** BUILD triggers a new attempt; TESTING starts a new attempt; QA and PR readiness re-open their gate; BRANCH_PREP/CHERRY_PICK retries become a rollback.
- **Protected branch:** never touched by any of the above.

```mermaid
sequenceDiagram
  autonumber
  participant W as Worker
  participant O as Orchestrator
  participant G as Git provider
  participant S as SQLite
  W->>O: advance(batch)
  O->>S: CHERRY_PICK approval APPROVED?
  O->>G: create_working_branch(apm/rt3/linux/batch-0001)
  G->>G: fetch protected, then checkout -B apm/... at tip
  G-->>O: base_sha
  O->>S: base_sha = checkpoint_sha = head_sha
  loop each selected commit (upstream order)
    O->>G: cherry_pick(sha)
    alt applied
      G-->>O: APPLIED, new head
      O->>S: item APPLIED, checkpoint_sha = head
    else conflict
      G->>G: cherry-pick --abort
      G-->>O: CONFLICT, files
      O->>S: item CONFLICT (park) or batch BLOCKED (stop)
    else empty
      G-->>O: EMPTY
      O->>S: update DUPLICATE
    end
  end
  opt git.push and APM_ALLOW_PUSH
    O->>G: push sha:refs/heads/apm/... (never forced)
  end
  O->>S: stage PASSED or PASSED_WITH_WARNINGS, move to BUILD
```

<div class="page-break"></div>

## 13. Build, test, QA, PR and notifications

### 13.1 Build

`BuildService.step()` does one small thing per worker tick:

1. **Trigger once.** A `builds` row is written (PENDING) *before* the provider is called, then updated with the provider's id (QUEUED). A restarted worker polls that id instead of starting a second build.
2. **Poll** by the stored handle. Ten consecutive poll errors end the build as ERROR.
3. **Time out** after the track's `timeout_minutes` (240 shipped); the provider's cancel is attempted.
4. **Finish:** fetch the log, **redact it before storing** (last 20,000 characters kept), list artifacts, and classify the failure from the log text.
5. **Retry automatically** only for failures the code did not cause (`INFRASTRUCTURE`, `TIMEOUT`, `PROVIDER_ERROR`), up to `max_retries` (1 shipped). Any other failure stops the batch until a person retries, rolls back or cancels.

| Failure category | Detected from |
|---|---|
| `COMPILE_ERROR` | `error:`, `*** [...] Error N`, `undefined reference to` |
| `CONFIG_ERROR` | `Kconfig` / `.config` with `error` or `invalid` |
| `INFRASTRUCTURE` | no space left, connection refused/reset/timed out, agent offline, host not resolved, `ChannelClosedException` |
| `TEST_FAILURE` | `FAILED`, `tests failed` |
| `TIMEOUT`, `ABORTED`, `PROVIDER_ERROR`, `CONFIGURATION`, `UNKNOWN` | build status, provider error, or no known pattern |

| Provider | What it does | Status |
|---|---|---|
| `MockBuilder` (shipped) | Builds "take" `duration_seconds` (6 s) of wall time; outcome per attempt from `build.mock.outcomes`; log and `.deb` artifact names are fabricated and labelled `[mock] ... no real Jenkins was contacted` | Mocked |
| `JenkinsBuilder` | `buildWithParameters`, queue item, build JSON, `consoleText`, artifacts, `stop` / `cancelItem`; CSRF crumb; user + API token from env vars; network/5xx retried with exponential backoff, 4xx not retried; folder jobs supported | Implemented, not verified |
| `DisabledBuilder` | Used when `provider: jenkins` but the URL is TODO or credentials are missing; every call fails clearly | Implemented and tested |
| `SitBuilder` (mapping) | Turns a track's `build` policy into a job name and **only** the listed parameters; placeholders `{working_branch}`, `{track}`, `{batch_number}`, `{head_sha}`, `{component}`, `{batch_id}`; a `TODO` job or parameter refuses the build | Implemented and tested |

Note: because `SitBuilder` runs before *any* provider, the shipped `config/tracks.yaml` (with `BRANCH: "TODO..."`) refuses a build even on the mock. That is deliberate. The sandbox config sets real-looking values.

### 13.2 Tests

Default stages (used by both tracks, since `tracks.yaml` does not override them), in order:

| Stage | Runner | Required | What it checks |
|---|---|---|---|
| `build_validation` | builtin | yes | The build status is SUCCESS |
| `package_validation` | builtin | yes | Artifacts match the expected pattern (`*.deb`) |
| `kernel_validation` | builtin | yes | Kernel version readable at the working-branch head and not lower than the base (the "protected branch moved" part is hard-coded to pass, Section 10.4) |
| `unit_tests` | mock | yes | Simulated (labelled "simulated"; 40 tests) |
| `integration_tests` | mock | yes | Simulated |
| `sanity_tests` | mock | **no** | Simulated (12 tests) |
| `qa_validation` | manual | yes | Not run here: it is the QA stage (13.3) |

A required stage that fails makes every later stage `BLOCKED` and fails the batch (`tests_failed` notification). An optional failure gives `PASSED_WITH_WARNINGS`. Each attempt has its own rows; a retry starts a new attempt. A stage configured with runner `jenkins` uses `JenkinsJobRunner` only when `integrations.tests.provider: jenkins`; otherwise it falls back to the mock and says so.

### 13.3 QA

QA is a separate stage decided by a person. With the default `manual` runner, a `QA_ACCEPTANCE` approval is always opened (whatever the approval policy says). A QA owner records PASSED or FAILED (`POST /batches/{id}/qa` or approve/reject). FAILED fails the batch. With a `mock` QA runner (sandbox only) the configured outcome is recorded as `mock-qa`. A `jenkins` QA runner is treated as manual (no QA system is integrated).

### 13.4 Readiness gate

`readiness.evaluate()` is the rule nothing bypasses. It runs before the PR is offered for approval and again when someone approves `PR_READINESS`. Checks: not cancelled; selection approved; cherry-pick finished; at least one commit applied; (optional) no parked conflicts; latest build SUCCESS; the build is of the current head; every **required** test stage of the latest attempt PASSED; QA accepted. Any failed check blocks the batch with the list of blockers.

### 13.5 Pull request

| Aspect | Behaviour |
|---|---|
| Granularity | One consolidated PR per batch (`pull_requests.batch_id` is unique), never one per commit |
| Title | `<JIRA> [RT3] linux: N upstream fixes from linux-6.1.y (batch K) - M CVEs`; `TODO-JIRA` until a Jira key is configured |
| Body | Built only from recorded facts: `Problem Description :`, `Root Cause :`, `Fix Details :` (the three sections Arrcus CI checks), table of applied commits with priority and CVEs, parked conflicts with files, skipped commits, build, every test stage, QA, approvals, safety notes (protected branch not modified by automation; APM never merges; Jira id needed; merging may trigger Arrcus auto-cherry-pick) |
| Link | GitHub Compare Link pre-filled with title and body (v1 `pull_request_link`) |
| Lifecycle | `PREVIEW` -> `READY` (PR readiness approved, no provider) or `OPEN` (provider created it) -> `IN_REVIEW` -> `MERGE_APPROVED` -> `MERGED`; `CLOSED` on rejection or cancel |
| `mock` provider (shipped) | Records `MOCK-<batch id>` with a `mock://` URL; nothing is sent. Status becomes `OPEN`. |
| `github` provider | `POST /repos/{owner}/{repo}/pulls`, `draft: true`, `maintainer_can_modify: false`. Only when `pull_requests.enabled: true` **and** `APM_AUTOMATION_ALLOW_PR_CREATE=1` **and** `APM_AUTOMATION_GITHUB_TOKEN` are set. Otherwise it is disabled and the PR stays `READY` with its Compare Link for a person. Implemented, not verified. |
| Merge | No provider has a merge method |

### 13.6 Notifications

| Item | Behaviour |
|---|---|
| Events (10) | `security_update_discovered`, `approval_required`, `cherry_pick_completed`, `cherry_pick_conflict`, `build_started`, `build_failed`, `tests_failed`, `qa_completed`, `pr_ready`, `pipeline_failed` |
| Channels | `mock` (shipped, records only), `slack` (incoming webhook from `APM_SLACK_WEBHOOK_URL`), `email` (SMTP host/user/password from `APM_SMTP_*`, STARTTLS, sender, track recipients) |
| Targets | Track `notifications.email` list; track `slack_channel`; mock target `track:<id>`. Approval requests name the owners in the text but go to the track channels, not to each owner. |
| Per-track filter | Events not listed in the track's `events` are recorded as `SUPPRESSED` |
| Dedupe | Unique `(channel, dedupe_key)`; the key is `event:track:batch:step`. A retried step or restarted worker never sends twice. A repeat is skipped silently (the `DUPLICATE` status exists in the enum but is never written). |
| Failure | Recorded as `FAILED` with a redacted reason; never fails the pipeline |
| Disabled channel | Recorded as `SUPPRESSED` so the history still shows the message |

### 13.7 What is off by default, and why

| Integration | Shipped setting | Switches needed to turn it on | Why it is off |
|---|---|---|---|
| Git against real repositories | `git.mode: disabled` | `mode: local` + SSH access to `Arrcus/linux` | GitHub access lost ~2026-11-12; needs a bot identity |
| Pushing `apm/` branches | `git.push: false` | `push: true` **and** `APM_ALLOW_PUSH=1` | Only one approved machine/identity should push |
| Jenkins/SIT builds | `builder.provider: mock` | `provider: jenkins`, a URL, `APM_JENKINS_USER`, `APM_JENKINS_API_TOKEN`, confirmed `BRANCH` | No service account; `BRANCH` semantics unconfirmed; builds cost 2-3 hours |
| Test jobs | `tests.provider: mock` | `provider: jenkins` + stage jobs | No test jobs named |
| PR creation | `provider: mock`, `enabled: false` | `provider: github`, `enabled: true`, `APM_AUTOMATION_ALLOW_PR_CREATE=1`, `APM_AUTOMATION_GITHUB_TOKEN` | Decision D3/D4 (who opens PRs, which identity) |
| Slack / email | disabled | `enabled: true` + webhook / SMTP env vars + targets | No approved channel or relay |

<div class="page-break"></div>

## 14. Data model

### 14.1 File-based state (v1)

| Path (default) | Written by | Contents |
|---|---|---|
| `config/packages.yaml`, or `APM_PACKAGES_FILE` (`out/packages.yaml` in the container) | `apm discover` (atomic write) | Package catalogue: repository, submodule path, releases, branch per release, pinned commits |
| `config/settings.yaml`, `config/overrides.yaml` | people | Static settings; hand-verified mappings (highest precedence) |
| `out/upstream-mapping.csv` / `.xlsx` | `apm resolve`, `resolve-release` | All-release mapping |
| `out/upstream-mapping-<release>.csv` / `.xlsx` | `apm resolve-release` | Per-release mapping report |
| `out/upstream-resolutions.json` | same run | Full-fidelity resolutions served by `MappingStore` to the dashboard |
| `out/comparisons/` | `ComparisonStore` | Headline numbers of each comparison, keyed by the exact commit pair |
| `out/approvals.yaml` (or `APM_APPROVALS_FILE`) | content-base approvals | Who approved which base tag, when, with what score |
| `out/upstream-md-<release>/<package>/debian/upstream.md` | `apm generate-upstream-md` | The reviewed files |
| `out/upstream-md-plan-<release>.json` / `.md` | same | The branch/commit plan (describes work; performs none) |
| `out/upstream-md-drafts/<package>__<release>.md` | `POST /upstream-md/generate` with `write_local` | Drafts, never treated as reviewed |
| `out/upstream-md-pr-results-<release>.json` / `.md` (and `-dryrun-`) | publisher | The ledger: what was pushed, per package |
| `out/upstream-md-pr-links-<release>.md` (and `-dryrun-`) | publisher | Compare Links a person opens |
| `out/upstream-md-publishing-report.md` / `.json`, `out/upstream-md-publishing-verification.json` | `apm upstream-md-report [--verify]` | Consolidated Bookworm/Trixie report |
| `APM_CACHE_DIR` (default `~/.cache/arcos-package-manager`) | HTTP cache, OSV cache, ancestry cache | Regenerable |
| `APM_WORKSPACE_DIR` / `workspace/` | git workspaces | Clones and probe workdirs |

`out/` and `workspace/` are git-ignored (except `.gitkeep`).

### 14.2 SQLite state (automation)

File `out/automation/state.db` by default (`APM_AUTOMATION_DB` overrides; `/var/lib/apm-state/state.db` in the worker overlay). WAL mode, `busy_timeout` 30 s, file mode 0600, all writes serialised by one lock with `BEGIN IMMEDIATE` transactions. Schema version 1; the store refuses a database with a newer version. Timestamps are UTC ISO-8601 strings; `*_json` columns hold JSON. **No foreign-key constraints are declared**: relationships below are by convention.

| Table | Key columns | Unique key / notes |
|---|---|---|
| `schema_version` | `version` | one row |
| `tracks` | `id`, `name`, `config_hash`, `paused`, `last_discovery_at`, `next_discovery_at`, `state_json` (tips, versions, missing count) | PK `id`; synced from config at start-up |
| `runs` | `id`, `track_id`, `kind` (DISCOVERY/BATCH), `status`, `trigger`, `requested_by`, timestamps, `summary_json`, `error` | |
| `updates` | `id`, `track_id`, `component`, `sha`, `subject`, `body`, `patch_id`, `cves_json`, `fixes_json`, `cc_stable`, `priority`, `relevance`, `duplicate_status`, `status`, `approval_status`, `files_json`, `batch_id`, `discovered_run_id` | **`UNIQUE(track_id, component, sha)`** |
| `batches` | `id`, `track_id`, `component`, `number`, `status`, `current_stage`, `working_branch`, `protected_branch`, `base_sha`, `head_sha`, `checkpoint_sha`, `created_by`, `cancel_requested`, `error` | `UNIQUE(track_id, number)` |
| `batch_items` | `batch_id`, `update_id`, `position`, `pick_result`, `picked_sha`, `conflict_files_json`, `error` | PK `(batch_id, update_id)` |
| `stage_runs` | `batch_id`, `stage`, `attempt`, `status`, timestamps, `heartbeat_at`, `summary`, `failure_reason`, `details_json` | `UNIQUE(batch_id, stage, attempt)` |
| `approvals` | `id`, `track_id`, `batch_id`, `type`, `state`, `requested_action`, `risk`, `requested_by`, `decided_by`, `decided_at`, `comment`, `details_json` | index `(state, track_id)` |
| `builds` | `batch_id`, `attempt`, `provider`, `job`, `branch`, `params_json`, `external_id`, `build_number`, `url`, `status`, `log_excerpt`, `artifacts_json`, `failure_reason`, `failure_category`, `poll_errors` | `UNIQUE(batch_id, attempt)` |
| `test_results` | `batch_id`, `build_id`, `stage`, `attempt`, `required`, `runner`, `status`, `summary`, `failure_reason`, `logs`, counts, `recorded_by`, `state_json` | `UNIQUE(batch_id, stage, attempt)` |
| `pull_requests` | `batch_id`, `provider`, `status`, `title`, `body`, `base`, `head`, `payload_json`, `external_number`, `url`, `compare_url`, `review_status` | **`batch_id` UNIQUE** (one PR per batch) |
| `notifications` | `event`, `track_id`, `batch_id`, `channel`, `target`, `subject`, `message`, `status`, `error`, `dedupe_key` | `UNIQUE(channel, dedupe_key)` |
| `logs` | `ts`, `level`, `track_id`, `batch_id`, `run_id`, `stage`, `message`, `data_json` | redacted on insert |
| `audit` | `ts`, `actor`, `action`, `track_id`, `batch_id`, `subject_type`, `subject_id`, `details_json` | redacted on insert |
| `locks` | `name`, `holder`, `acquired_at`, `expires_at` | PK `name` (lease, e.g. `track:rt3`) |
| `idempotency` | `key`, `scope`, `result_json` | PK `key` |
| `workers` | `id`, `host`, `pid`, `started_at`, `heartbeat_at`, `state` | PK `id` |

```mermaid
erDiagram
  TRACKS ||--o{ RUNS : has
  TRACKS ||--o{ UPDATES : discovers
  TRACKS ||--o{ BATCHES : owns
  BATCHES ||--o{ BATCH_ITEMS : contains
  UPDATES ||--o| BATCH_ITEMS : "selected as"
  BATCHES ||--o{ STAGE_RUNS : stages
  BATCHES ||--o{ APPROVALS : gates
  BATCHES ||--o{ BUILDS : builds
  BUILDS ||--o{ TEST_RESULTS : tests
  BATCHES ||--o| PULL_REQUESTS : "one PR"
```

`logs`, `audit` and `notifications` rows carry `track_id` and `batch_id` (and `run_id` for logs); `locks`, `idempotency`, `workers` and `schema_version` stand alone.

<div class="page-break"></div>

## 15. CLI

Run as `apm <command>` in the container, `scripts/apm <command>` on a host checkout, or `python -m apm <command>`. Global flag: `-v` / `--verbose`.

### 15.1 v1 commands (`src/apm/cli.py`)

| Command | Syntax | Purpose |
|---|---|---|
| `discover` | `apm discover [--json] [--release R]` | Read the `arrcus_rel` manifests and write the package catalogue |
| `resolve` | `apm resolve [--release R]... [--package P]... [--out-dir D] [--no-ancestry]` | Resolve upstreams; write `upstream-mapping.csv/.xlsx` |
| `resolve-release` | `apm resolve-release [--release bookworm] [--out-dir D] [--package P]... [--no-discover] [--no-ancestry]` | Discover + resolve one release and write its report |
| `compare` | `apm compare --package P [--package P2 ...] [--release bookworm] [--refresh]` | Full comparison per package; prints the summary and records the snapshot |
| `approve-content-base` | `apm approve-content-base --package P --verified-by NAME --confirm P [--release bookworm] [--tag T] [--note TEXT]` | Record a person's approval of a content-matched base tag (`--confirm` must repeat the package name) |
| `generate-upstream-md` | `apm generate-upstream-md [--release bookworm] [--branch B] [--package P]... [--out-dir D] [--include-needs-review] [--offline]` | Render `debian/upstream.md` for a release and write the plan; writes nothing remote |
| `publish-upstream-md` | `apm publish-upstream-md [--release R] [--out-dir D] [--plan FILE] (--package P... \| --all) [--dry-run \| --apply] [--confirm P]... [--confirm-count N] [--push-only] [--title-prefix "BR-123: "] [--limit N] [--stop-after-failures 3] [--retry-failed] [--recheck] [--exclude P]... [--show-diff]` | Push reviewed files, one branch per package; dry run unless `--apply`; never opens a PR |
| `upstream-md-report` | `apm upstream-md-report [--out-dir D] [--verify]` | Rebuild the consolidated report; `--verify` reads every pushed branch back (read-only) |
| `doctor` | `apm doctor [--release bookworm] [--repo owner/name]... [--skip-git]` | Check storage, git access and GitHub API access; prints no secret |

### 15.2 Automation commands (`src/apm/automation/cli.py`)

| Command | Syntax | Purpose |
|---|---|---|
| `automation worker` | `apm automation worker [--once] [--interval 5.0]` | Run the background worker (JSON logs, redacted); `--once` runs one tick and prints its report |
| `automation sandbox` | `apm automation sandbox [--dir D] [--reset]` | Build local fixture repositories and a mock-only config under `out/automation/sandbox/` |
| `automation status` | `apm automation status` | Print the overview as JSON |
| `automation check-config` | `apm automation check-config` | Validate the config and list every unconfirmed (`TODO`) value |
| `automation hash-token` | `apm automation hash-token` (token on stdin or prompt) | Print the SHA-256 for the tokens file |

### 15.3 Scripts (`scripts/`)

| Script | Purpose |
|---|---|
| `apm` | The CLI from this checkout with the project venv |
| `server.sh start\|stop\|restart\|status\|logs` | Run API + dashboard without Docker on `APM_HOST:APM_PORT` (default `0.0.0.0:8080`) |
| `setup-venv.sh [--dev]` | Create `.venv` (with test dependencies when `--dev`) |
| `build-frontend.sh` | Build `frontend/dist` (typecheck included) |
| `dev-backend.sh`, `dev-frontend.sh` | Local development servers (API, Vite on 5173) |
| `automation-dev.sh [--reset]` | Sandbox + API + embedded worker on `127.0.0.1:8000`, dev identities, push and PR creation unset |
| `test.sh` | Backend tests, frontend typecheck and tests, then output invariant checks if outputs exist |
| `verify_output.py`, `verify_upstream_md.py <release>`, `verify_pr_ledger.py <release>` | Invariant checks on generated outputs |
| `generate_frontend_types.py` | Generate `frontend/src/types/api.ts` from OpenAPI |
| `env.sh` | Host runtime defaults (sourced by the others) |

<div class="page-break"></div>

## 16. Security and reliability

### 16.1 Authentication and authorization

| Mode | Applies to | How it works | Limits |
|---|---|---|---|
| v1 API token | v1 writes | `Authorization: Bearer <APM_API_TOKEN>`, constant-time compare | Without `APM_API_TOKEN` every request is allowed (reported by `/api/health`) |
| Automation `tokens` (default) | Automation writes | Personal token in `X-APM-Token`; the server knows only SHA-256 hashes from `APM_AUTOMATION_TOKENS_FILE` (outside the repo); roles from `access.users`; approval rights from track `owners` | Hand-issued tokens, no expiry, no rotation tooling, no SSO. Without a tokens file nobody can act. |
| Automation `dev` | Local development only | Caller names an identity in `X-APM-User` (must be in `access.users`); dashboard shows a warning; `APM_API_TOKEN` still required if set | Identity is claimed, not verified |
| Reads | All GET endpoints | No identity needed | Logs, audit, config view and PR bodies are readable by anyone who reaches the port |

The code itself reports `production_ready: False` for automation auth (`auth.describe()`).

### 16.2 Secrets handling

- Secrets come only from environment variables; `.env` (git-ignored) is loaded without overriding real environment variables. Config files hold only the **names** of variables (for example `token_env: APM_JENKINS_API_TOKEN`).
- `GET /api/automation/config` returns credential variable names, never values (`test_the_config_view_shows_names_of_secrets_never_values`). v1 `/api/health` reports only whether a token is set.
- The Docker image contains no secret, key or machine path; SSH keys are mounted read-only.
- Environment variable names used (values not shown): `APM_API_TOKEN`, `APM_GITHUB_TOKEN`, `APM_AUTOMATION_GITHUB_TOKEN`, `APM_AUTOMATION_TOKENS_FILE`, `APM_JENKINS_USER`, `APM_JENKINS_API_TOKEN`, `APM_SLACK_WEBHOOK_URL`, `APM_SMTP_HOST`, `APM_SMTP_USER`, `APM_SMTP_PASSWORD`, `APM_SSH_PASSWORD`, `APM_SSH_IDENTITY_FILE`, `APM_GIT_SSH_KEY_FILE`.

### 16.3 Redaction

`automation/redact.py` masks, before storing in logs, audit, build logs, test logs and notifications (and again when `GET /builds/{id}/log` serves a log): `key=value` / `key: value` for token, password, secret, api_key, webhook; `Authorization: Bearer|Basic ...`; GitHub tokens (`ghp_`, `gho_`, `github_pat_` ...); Slack tokens and webhook URLs; `user:password@` in URLs; PEM private keys; and the literal value of any environment variable whose name contains TOKEN, PASSWORD, SECRET, WEBHOOK or API_KEY (6+ characters). The worker's JSON logging is redacted too. The Claude skill's collector redacts again.

### 16.4 Safe defaults

| Default | Effect |
|---|---|
| No PR is ever opened by v1; automation PR creation needs three switches | No unreviewed PR |
| No merge code anywhere | Merging is always a person |
| Pushing needs `APM_ALLOW_PUSH` (+ API token for v1, + `git.push` for automation); never forced; new branches only | No overwrite of existing branches |
| Protected/target branches refused in code | RT3, ST7, `aminor`, `aminor-trixie` cannot be written |
| Every real integration off in `config/tracks.yaml` | Running the shipped config reaches no external system |
| `TODO` values refuse real actions | An unconfirmed build parameter stops the build |
| MERGE approval cannot be disabled; self-approval off | Two-person rule |
| CORS refuses `*`; no cookies | A random website cannot drive the API |
| Container: read-only root FS, `cap_drop: ALL`, `no-new-privileges`, non-root user, `init` | Smaller blast radius |

### 16.5 Idempotency

| Mechanism | Where |
|---|---|
| Unique `(track_id, component, sha)`: rediscovery never creates a second row or proposal | `updates` |
| An update already in a batch cannot join another | `create_batch` |
| `Idempotency-Key` header on `POST /batches` returns the first result | `idempotency` table |
| Requesting a gate that already has a PENDING approval returns it | `ApprovalEngine.request` |
| Requesting discovery while one is queued/running returns it | `DiscoveryService.request` |
| Build row written before the trigger; polled by stored id | `BuildService.trigger` |
| Notification dedupe per channel | `notifications` unique key |
| v1: ledger supersede rules; a branch that exists is never re-pushed | `publish_ledger.py`, `patch_service.py` |

### 16.6 Crash recovery

- **Worker restart:** discovery runs left RUNNING with no lock holder are closed as FAILED and rescheduled (`Worker.recover`). Batches need nothing: each stage handler resumes from stored state.
- **Cherry-pick:** resumes from `checkpoint_sha` (Section 12.4).
- **Locks:** lease per track, TTL 300 s, renewed after every step; an expired lease can be taken over.
- **Isolation:** an exception in one batch fails only that stage; an exception in one track does not stop the next; a bad tick does not stop the loop. At most 200 steps per batch per tick.
- **Heartbeat:** the dashboard shows "worker not running" when the last heartbeat is older than 120 s.

### 16.7 Known risks (security and reliability)

| Risk | Impact | Mitigation available / needed |
|---|---|---|
| All automation and v1 reads are unauthenticated | Logs, audit, PR bodies visible to anyone on the network | Bind to `127.0.0.1` (`APM_BIND_ADDRESS`) or put SSO in front |
| v1 writes are open when `APM_API_TOKEN` is unset | Anyone reaching the port could trigger a push on a push-enabled host | Always set `APM_API_TOKEN` where `APM_ALLOW_PUSH=1` |
| Tokens never expire; `dev` mode claims identity | Not production identity | SSO / OIDC (Planned) |
| SQLite on one host | One VM only; no multi-host workers | `StateStore` is the only DB code; swap for Postgres if needed |
| Lease TTL 300 s vs a long discovery at kernel scale | With two or more workers, a second worker could take a track whose discovery runs longer than 5 minutes | Run one worker, or renew the lease during discovery (**Not verified** at scale) |
| Discovery window and patch-id window (Section 9.6) | Missed newer fixes; missed patch-id duplicates without a note | Add a cursor; align or remove the patch-id cap |
| Tokens kept in `sessionStorage` | Readable by script in the page (XSS) | Content Security Policy; SSO |

<div class="page-break"></div>

## 17. Deployment

### 17.1 Docker setup

| Item | Value |
|---|---|
| Image stages | `frontend-build` (node:22-alpine, `npm ci`, `tsc --noEmit && vite build`); `base` (python:3.12-slim-bookworm + git, openssh-client, ca-certificates, sshpass; GitHub SSH host keys fetched at build time; non-root user `apm` with `APP_UID`/`APP_GID`); `test` (pytest + tests + Docker files + skill); `runtime` (default) |
| Process | `uvicorn apm.api.main:app --host 0.0.0.0 --port 8080`; one process serves `/api` and the dashboard |
| Entrypoint | `docker/entrypoint.sh` checks `out/`, workspace and cache are writable and the SSH key readable; prints the configuration without secrets |
| Health check | `GET /health` every 30 s (timeout 5 s, start period 20 s, 3 retries); does no git or I/O |
| `docker-compose.yml` | One service `app`; port `${APM_BIND_ADDRESS:-0.0.0.0}:${APM_PORT:-8080}:8080`; volumes `./config:/app/config:ro`, `${APM_OUT_HOST_DIR:-./out}:/app/out`, `${APM_WORKSPACE_HOST_DIR:-./workspace}:/var/tmp/arcos-package-manager`, named volume `apm-cache`, SSH key and known_hosts read-only (or `/dev/null`); `read_only: true`, `tmpfs /tmp`, `cap_drop: [ALL]`, `no-new-privileges`, `init`, `restart: unless-stopped`, `stop_grace_period: 30s` |
| `docker-compose.worker.yml` (opt-in overlay) | Adds `APM_AUTOMATION_DB=/var/lib/apm-state/state.db` and the `apm-state` volume to `app`; adds service `worker` (same image, `apm automation worker --interval 15`, no ports, same hardening, config read-only, shares `apm-state`) |
| Start | `docker compose up -d --build`; with the worker: `docker compose -f docker-compose.yml -f docker-compose.worker.yml up -d` |

Kept as a separate overlay because an existing contract test requires exactly one service in `docker-compose.yml`.

### 17.2 Running locally (sandbox)

```bash
scripts/setup-venv.sh --dev
scripts/automation-dev.sh          # sandbox + API + embedded worker on :8000
scripts/dev-frontend.sh            # dashboard on http://localhost:5173
```

`automation-dev.sh` sets `APM_AUTOMATION_CONFIG`, `APM_AUTOMATION_DB`, `APM_AUTOMATION_WORKSPACE` to the sandbox, `APM_AUTOMATION_AUTH=dev`, `APM_AUTOMATION_EMBEDDED_WORKER=1`, and **unsets** `APM_ALLOW_PUSH` and `APM_AUTOMATION_ALLOW_PR_CREATE`. The sandbox contains local fixture repositories (`linux-stable.git` with 6.1.55-6.1.57, `arrcus-linux.git` with RT3 and ST7, and an `iproute2` pair) built so every analysis outcome appears: CVE, `Cc: stable`, `Fixes:`, ignored paths, release marker, revert of a security fix, patch-id duplicate, referenced backport and a conflict. Nothing reaches a network.

Without Docker, production-like: `scripts/setup-venv.sh`, `scripts/build-frontend.sh`, `scripts/server.sh start` (port 8080), and `apm automation worker` as a separate process.

```mermaid
flowchart TB
  User["Browser"] -->|"HTTP :8080"| U
  subgraph Host["Linux VM (Docker host)"]
    U["container: app<br/>uvicorn: API + dashboard, port 8080"]
    WK["container: worker<br/>apm automation worker --interval 15<br/>no ports"]
    subgraph Vols["mounts and volumes, shared by both containers"]
      CFG[("./config, read-only")]
      OUT[("./out")]
      WSV[("./workspace")]
      ST[("volume apm-state: state.db")]
      CA[("volume apm-cache")]
      KEY[("SSH key, read-only")]
      CFG ~~~ ST
      OUT ~~~ CA
      WSV ~~~ KEY
    end
  end
  U --- Vols
  WK --- Vols
  U -->|"git over SSH"| GH["GitHub Arrcus/*"]
  WK -.->|"disabled as shipped"| GH
  WK -.->|"mock as shipped"| JK["Jenkins / SIT"]
```

**Verification status.** No image was built and no container was started for this review (no Docker on this Mac). The 27 file-level contract tests (`test_docker_contract.py`) and 5 deployment tests (`test_automation_deployment.py`) passed. Earlier project notes record a v1 Compose deployment on a shared VM; its current state is **Not verified**. The image uses Python 3.12; today's tests ran on Python 3.9.6, so 3.12 compatibility is **Not verified** by this run.

<div class="page-break"></div>

## 18. Testing

### 18.1 Results (run on 2026-11-25, this Mac)

| Suite | Command | Result | Duration |
|---|---|---|---|
| Backend (all) | `.venv/bin/python -m pytest -q -p no:cacheprovider` (Python 3.9.6) | **960 passed, 1 skipped, 0 failed** (961 collected) | 356 s (12:26-12:32 IST) |
| - of which automation (8 files) | collected separately | 107 tests, all in the 960 passed | - |
| - of which Phase 1 (34 files) | - | 854 collected: 853 passed, 1 skipped | - |
| Frontend typecheck | `cd frontend && npx tsc --noEmit` | clean (exit 0) | 7 s with vitest (12:27:52-12:27:59 IST) |
| Frontend tests | `cd frontend && npx vitest run` (Vitest 2.1.9, Node 26.8.1) | **81 passed** in 3 files (55 dashboard, 21 automation, 5 error alert) | 4.8 s |

The skipped test is `test_the_real_bookworm_plan_only_proposes_proven_packages`: it needs `out/upstream-md-bookworm/` and a plan with verification levels, which are not on this machine. `git status` was identical before and after the run (the tests wrote nothing into the repository).

### 18.2 Test files and coverage

| File | Tests | Covers |
|---|---|---|
| `test_automation_pipeline.py` | 24 | End to end on real local git: per-track discovery, idempotent rediscovery, gates, rejection, owners only, no self-approval, no cross-track batch, parked conflict, stop + skip, crash resume, rollback, build failure + retry, automatic infra retry, required/optional tests, QA, PR content, readiness regression, merge never performed, cancel, worker locks, idle ticks, git disabled |
| `test_automation_integrations.py` | 17 | Jenkins REST against a fake (crumb, auth, queue, 5xx retry, 401 no retry), folder jobs, SIT mapping and TODO refusal, diagnosis, mock builder, timeout, GitHub PR switches, draft, Slack, SMTP, dedupe |
| `test_automation_store_and_auth.py` | 16 | Unique keys, locks and lease takeover, idempotency, schema guard, redaction, tokens and dev auth, roles, track ownership |
| `test_automation_analysis.py` | 15 | CVE, `Cc: stable`, `Fixes:`, priority, relevance, revert rule, release markers, duplicates, no false prefix match |
| `test_automation_api.py` | 14 | Reads, filters, 401/403, idempotency key, validation, approval flow over HTTP, QA endpoint, queued discovery, secret names only, dev mode + API token, 503 on broken config, v1 PR refusal, OpenAPI |
| `test_automation_config.py` | 11 | Shipped config is safe and secret-free, TODO listing, `apm/` rule, MERGE mandatory, isolation, defaults merge |
| `test_automation_deployment.py` | 5 | Worker overlay hardening and shared state, env-only secrets, skill read-only, collector cannot write |
| `test_automation_recovery.py` | 5 | EMPTY/ERROR picks, dead-worker recovery, pause/resume, secrets in build logs redacted |
| `test_upstream_md.py` | 168 | `debian/upstream.md` generation (two fields, review flags, classification) |
| `test_upstream_md_publisher.py` | 127 | Publishing: branch rules, push-only, never a PR, drift, shared branches, ledger interaction |
| `test_api.py` | 55 | v1 API with services replaced: routes, errors, tokens, CORS |
| `test_github_service.py` | 41 | GitHub read-only client, links, PR body builders (fully mocked) |
| `test_publish_ledger.py` | 39 | The results ledger and its supersede rules |
| `test_evidence_units.py` | 38 | Evidence units: content base, doctor, DEP-12, overrides, backports |
| `test_comparison_semantics.py` | 32 | What a comparison says about each commit, on real git (incl. Debian/OSV evidence with fakes) |
| `test_transport_routing.py` | 31 | Which repositories use the SSH bridge |
| `test_docker_contract.py` | 27 | Dockerfile/Compose promises (static) |
| `test_patch_integration.py` | 26 | Preview and cherry-pick on real git, validation commands |
| `test_release_resolution.py` | 24 | Resolution end to end on real git |
| `test_publish_status.py` | 21 | Branch / PR / checks status |
| `test_criticality.py` | 18 | Evidence-only criticality |
| `test_metadata_batch.py` | 18 | Release-wide generation and plan |
| `test_host_runtime.py` | 17 | One process serves dashboard and API |
| `test_kernel_and_classify.py` | 16 | Kernel series, classification |
| `test_publish_cli.py` | 16 | `apm publish-upstream-md` end to end (local fork, fake GitHub) |
| `test_forge.py`, `test_environment.py` | 14, 14 | URL normalisation; environment and `.env` parsing |
| `test_series_refs.py`, `test_mapping_store.py`, `test_comparison_integration.py` | 12, 11, 11 | Series matching; mapping store; comparison engine on real git |
| `test_packages_file.py`, `test_upstream_service_mapping.py`, `test_release_report.py` | 10, 9, 9 | Catalogue location; mapping reuse; per-release report |
| `test_patch_revalidation.py`, `test_ancestry_selection.py`, `test_patch_id_limits.py`, `test_patch_id_reporting.py` | 8, 8, 7, 6 | Selection re-check; ancestry choice; patch-id degradation and reporting |
| `test_gitmodules.py`, `test_blob_backfill.py`, `test_watch.py`, `test_publishing_report.py`, `test_deb822.py` | 5, 5, 4, 4, 3 | Manifest parsing; blob backfill; watch files; report; deb822 |
| `frontend/.../DashboardPage.test.tsx` | 55 | v1 dashboard workflow |
| `frontend/.../automation.test.tsx` | 21 | Overview, navigation, discovery, approvals, pipeline, config, identity, tracks, builds |
| `frontend/.../ErrorAlert.test.tsx` | 5 | Error code explanations |

(Test counts are pytest's collected items, including parametrised cases.)

### 18.3 Not run, and why

| Not run | Why |
|---|---|
| Docker image build, `docker build --target test`, worker container | No Docker on this Mac |
| Backend on Python 3.12 (image version) | Only 3.9.6 locally |
| Anything against real GitHub, Jenkins/SIT, Slack, SMTP, OSV live | Blocked by access; out of scope for a read-only review |
| Discovery at kernel scale (RT3/ST7 gaps) | No access to `Arrcus/linux` |
| Discovery truncation and the patch-id window at scale (Section 9.6) | No test exists |
| Browser visual / accessibility review | Only jsdom tests |
| Model evaluation of the Claude skill | Only the collector is tested |
| `scripts/test.sh` output invariant checks | Not run separately (they need generated outputs that match the current code) |

<div class="page-break"></div>

## 19. What is remaining

Priority: **P1** needed before any real RT3/ST7 use; **P2** needed before shared/production use; **P3** improvement.

| Item | Status | Remaining work | Blocked by / Owner | Priority |
|---|---|---|---|---|
| Commit and review Phase 2 | Uncommitted | Commit `feature/automation-platform`, open for review (a person opens the PR) | Approval to commit / Somil | P1 |
| Merge Phase 1 hardening into `main` | 11 commits on `feature/delivery-hardening`, not in `main` | Review and merge | Reviewer / repository owners | P1 |
| GitHub access for a bot identity | Blocked by external access | Restore read access to `Arrcus/linux` and package repos; later push to `apm/*` | IT / GitHub org admins; Kuldeep to request | P1 |
| Real discovery on RT3/ST7 | Blocked by external access | `git.mode: local`; run read-only; measure time, memory, counts | GitHub access | P1 |
| Discovery window has no cursor | Partially implemented | Add a cursor (or newest-first for security mode) so runs move past the oldest 2,000 commits | Design decision (Yogendra) / Somil | P1 |
| patch-id window vs discovery window | Partially implemented | Compute patch-ids for the commits actually read; record a note when patch-id is partial; add a scale test | Somil | P1 |
| ST7 branch name, release label, targets | Partially implemented (TODO) | Confirm and set in `tracks.yaml` | ST7 owners | P1 |
| Owners per track (approvers, QA, resolvers, operators) | Partially implemented (placeholders) | Name people; issue personal tokens (hashes in tokens file) | Kuldeep | P1 |
| Update policy per track (D1) | Partially implemented (proposal in config) | Decide RT3 security-only vs catch-up; ST7 catch-up | Kuldeep / release owners | P1 |
| Jenkins/SIT builds | Blocked by external access | Service account; confirm `BRANCH` meaning (D2); set URL and parameters; one approved test build | CI owners; Jenkins admins | P1 |
| Pushing `apm/` branches | Implemented, not verified | Enable `git.push` + `APM_ALLOW_PUSH` on one machine with the bot identity | GitHub access; decision D3/D4 | P1 |
| PR creation policy (D3/D4) | Implemented, not verified | Decide: owner opens from link (current) vs bot opens draft | Kuldeep / Yogendra | P2 |
| Jira key in PR titles | Partially implemented (`TODO-JIRA`) | Set `jira_key` per track (ANPN-/BR-) | Release owners | P2 |
| Auto-cherry-pick on merge into RT3 | Not addressed | Agree with CI owners what happens after a merge into RT3 (`dst-cherry` to `aminor`) | CI owners | P2 |
| Kernel CVE feed | Planned (not implemented) | Add kernel CNA `vulns` / OSV for the kernel to analysis | Somil | P2 |
| Relevance paths from the real `.config` | Planned (not implemented) | Generate `include_paths` from a real build | Kernel team / Somil | P2 |
| Notifications to Slack/email | Implemented, not verified | Approved webhook / SMTP relay; channel and recipients per track | IT / owners | P2 |
| Identity: SSO / expiring tokens | Planned (not implemented) | OIDC or GitHub-team-backed tokens; protect reads | Yogendra (design), IT | P2 |
| Protect read endpoints | Not implemented | Require identity for automation GETs (logs, audit, PR bodies) or bind locally | Yogendra | P2 |
| Docker image build + worker overlay on the VM | Implemented, not verified | Run `docker build --target test`, deploy overlay | VM access and approval | P2 |
| Python 3.12 run | Not verified | Run the suite in the image | Docker host | P2 |
| `kernel_validation` "protected moved" check | Partially implemented | Compare the protected tip before/after, or drop the claim | Somil | P3 |
| UI: re-request a withdrawn approval | Planned (not implemented) | Button calling `POST /approvals` | Somil | P3 |
| Unused frontend dependency | - | Remove `@tanstack/react-query` or use it | Somil | P3 |
| Design docs drift | - | Fix `docs/automation-platform/05` ("next run continues") and the `automation/__init__.py` docstring (mentions a `cherry_pick.py` that does not exist) | Somil | P3 |
| Browser visual / accessibility review | Not verified | Manual review in Chrome/Firefox | Somil | P3 |
| Model evaluation of the Claude skill | Implemented, not verified | Run sample failure questions and grade answers | Somil | P3 |

<div class="page-break"></div>

## 20. Roadmap

```mermaid
flowchart LR
  A["Phase A<br/>Core app hardening"] --> B["Phase B<br/>Real integrations"]
  B --> C["Phase C<br/>Operational readiness"]
```

### Phase A - Core app hardening (no external access needed)

| Task | Done when |
|---|---|
| Commit Phase 2 on `feature/automation-platform`; review; merge Phase 1 hardening into `main` | Both reviewed and merged by a person; CI green |
| Discovery cursor (or security-first ordering) and aligned patch-id window, with a scale test (synthetic history of 30,000 commits) | Test proves later runs reach newer commits and patch-id duplicates are found across the whole read window, or a note is recorded |
| Make `kernel_validation` measure the protected tip (or remove the claim) | Test fails if the protected tip changes during a batch |
| Protect automation reads (or document local-only binding) | Decision recorded; test for 401 on GETs if chosen |
| Lease renewal during long discovery | Test with a slow fake git provider shows no takeover |
| Small fixes: re-request button, unused dependency, doc drift | Merged |
| Run the Docker `test` stage on Python 3.12 | 961 tests collected and passing in the image |

### Phase B - Real integrations

| Task | Done when |
|---|---|
| GitHub bot identity; `git.mode: local` read-only discovery on RT3 and ST7 | One discovery run per track SUCCEEDED; counts, duration and memory recorded; results reviewed by owners |
| Confirm ST7 branch, labels, targets, owners; issue tokens | `apm automation check-config` lists no track TODO except accepted ones |
| Jenkins service account; confirm `BRANCH` (D2); set URL/params | One `RT3_ARCOS_BUILDER` build triggered by APM after a BUILD approval, polled to completion, log and artifacts stored |
| Enable `apm/` branch push on one machine | A real `apm/rt3/linux/batch-0001` exists on GitHub; protected branch unchanged |
| PR policy (D3/D4) | Either an owner opens the PR from the link, or a bot opens a draft PR; Jira check passes |
| Slack and/or email | `approval_required` and `pr_ready` delivered to the agreed channel; failures recorded, not fatal |
| Kernel CVE feed | CRITICAL updates include CVEs not named in commit messages; source recorded |

### Phase C - Operational readiness

| Task | Done when |
|---|---|
| SSO or expiring tokens; reads protected | No claimed identities on the shared host; tokens rotate |
| Worker overlay deployed on the VM; backups of `state.db` | Worker heartbeat healthy for a week; restore tested |
| Runbook: approvals, conflicts, failed builds, rollback; on-call owner | Written and walked through with owners |
| First real batch end to end (security fixes on RT3) | Selection, cherry-pick, build, tests, QA, PR, owner review, merge by a person, recorded in APM |
| Monitoring and reporting (weekly summary) | Owners receive a weekly status; Planned, not designed in detail |

<div class="page-break"></div>

## 21. Risks, blockers and open questions

| # | Risk / blocker / question | Why it matters | Decision needed | From whom |
|---|---|---|---|---|
| R1 | GitHub access lost (~2026-11-12) | Nothing in Phase 2 can touch real repositories; Phase 1 publishing state cannot be re-checked | Approve a bot identity and its scope (read all; push only `apm/*`, `upstream/*`, `debian-upstream-tracking*`) | Kuldeep -> GitHub admins |
| R2 | Discovery reads only the oldest 2,000 missing commits, with no cursor | On RT3 (gap reported ~27,000) newer fixes, including CVE fixes, would not be found until older ones are merged | Accept a cursor / security-first ordering design | Yogendra |
| R3 | patch-id duplicate detection off above 20,000 commits; newest-5,000 window does not match the oldest-first read window | Duplicates may be proposed again; no warning recorded in the 5,000-20,000 case | Approve the fix in Phase A | Yogendra |
| R4 | Builder `BRANCH` semantics unknown; no service account | A real build may need an `arrcus_rel` branch whose `linux` gitlink points at the batch, not the kernel branch | D2: which job, which parameters, which account | CI owners, Kuldeep |
| R5 | Owners not named; ST7 branch unconfirmed | Approvals cannot be decided by the right people; ST7 track cannot run | Name owners; confirm ST7 branch/base | Kuldeep, release owners |
| R6 | RT3 policy undecided (D1) | Security-only keeps batches small; catch-up means thousands of commits | Choose per track | Kuldeep, release owners |
| R7 | Merging into RT3 triggers Arrcus auto-cherry-pick | An APM batch merged into RT3 may flow to `aminor` automatically | Agree the downstream behaviour | CI owners |
| R8 | CVE evidence only from commit messages (kernel) | Most kernel stable fixes do not name a CVE; security priority is under-reported | Approve a kernel CVE feed | Yogendra |
| R9 | Auth is not production-grade; reads are open | Information exposure and claimed identities on a shared host | SSO approach; whether reads need identity | Yogendra, IT |
| R10 | Phase 2 uncommitted; Phase 1 hardening not merged to `main` | Work can be lost; reviewers see an old `main` | Approve commit and review plan | Kuldeep |
| R11 | Not verified at kernel scale (time, memory, lease TTL) | A discovery longer than 5 minutes could lose its lease if two workers run | Run with one worker until measured | Yogendra |
| R12 | SQLite single host | Cannot scale workers across hosts | Accept for now or plan Postgres | Yogendra |
| R13 | Docker image and Python 3.12 not exercised in this review | Deployment surprises | Approve running the test stage on the VM | Kuldeep |
| Q1 | Should APM ever open PRs (bot, draft) or only prepare them? | Affects identity, audit and CI checks | D3/D4 | Kuldeep, Yogendra |
| Q2 | What exactly is "ready for review" (D5)? | Today: build + required tests + QA | Confirm or extend (for example SIT system tests) | QA lead, Yogendra |
| Q3 | Batch size and cadence (D6)? | 25 commits and 6-hour discovery are guesses | Confirm | Release owners |
| Q4 | Should packages (not only the kernel) join tracks now? | The model supports `kind: package`; no package component is configured for RT3/ST7 | Scope decision | Kuldeep |

<div class="page-break"></div>

## 22. Review questions for Yogendra Pal

**Architecture**

1. The API records intent and a separate worker does all git/build work, sharing one SQLite file (WAL). Is this split acceptable for the first deployment, or do you want a queue (for example Redis) or Postgres from the start?
2. v1 routes still run git synchronously inside HTTP requests (up to 20-minute client timeouts). Should v1 comparisons also move to the worker?
3. Is one process serving API and dashboard on one port (no reverse proxy) acceptable on the VM, given that reads are unauthenticated?

**Module boundaries**

4. `automation/` reuses v1 services (`CriticalityService`, `PatchIdService`, `GitWorkspace`, `pull_request_link`) directly. Should these move to a shared core package so v1 and automation cannot drift?
5. Providers (git, builder, tests, PR, notify) each have a mock and a real implementation behind a small interface. Is the interface surface right, especially `BuilderProvider` for SIT?
6. `AutomationService` is both wiring and read models (650 lines). Split now or later?

**RT3/ST7 handling**

7. Tracks are configuration (`config/tracks.yaml`), validated at load, with protected branches refused in code. Is per-track isolation (locks, unique keys, owners) sufficient, or should each track get its own worker/database?
8. For discovery at RT3 scale, do you prefer (a) a cursor over the oldest-first range, (b) newest-first in security mode, or (c) security candidates from a CVE feed first, then catch-up?
9. Should the patch-id check be computed only for the commits read in a run (cheaper and aligned), and is `REFERENCED` detection (commit-message trailers) trustworthy enough on its own?

**Approval ownership**

10. Six gates, all on in the shipped config (BUILD included because builds cost 2-3 hours). Are any of them redundant (for example CHERRY_PICK right after UPDATE_SELECTION)?
11. Approvers are per-track lists in a YAML file, authenticated by hand-issued tokens. Should owners come from GitHub teams or LDAP groups instead?
12. Owner review is recorded in APM rather than read from GitHub. Should APM read the real PR review state once a PR exists?

**PR and merge policy**

13. APM never merges and, in v1, never opens PRs. For automation, is a bot-opened **draft** PR acceptable, or must a person always open it from the link?
14. One consolidated PR per batch (up to 25 commits). Is that reviewable for kernel owners, or should batches be smaller or grouped by subsystem?
15. How should APM interact with Arrcus auto-cherry-pick after a merge into RT3?

**Scope**

16. Is a kernel CVE feed (kernel CNA `vulns` repository / OSV) in scope for this phase?
17. Should Debian packages join RT3/ST7 tracks now, or stay in the v1 per-package workflow?
18. What is the minimum for "production": SSO, protected reads, Postgres, alerting - which of these are required before the first real batch?

<div class="page-break"></div>

## 23. Appendix

### 23.1 Files inspected

| Area | Files |
|---|---|
| Git state | `git status`, `git branch -a`, `git log --oneline -40`, `git diff --stat`, `git log main..HEAD` |
| API | `src/apm/api/main.py`, `deps.py`, `errors.py`, `schemas.py`, `automation_schemas.py`, `routes/{health,catalog,upstream,comparison,patches,upstream_md,publish_status,reports,automation}.py` |
| Automation | `src/apm/automation/{__init__,enums,tracks,store,discovery,analysis,approvals,readiness,auth,orchestrator,builds,build_results,testing,pull_requests,notifications,worker,redact,service,cli,sandbox}.py`, `providers/{__init__,git,builders,sit,test_runners,pr,notify}.py` |
| v1 services and helpers | `src/apm/services/*.py` (module and public-method level; `criticality_service`, `patch_service`, `patch_id_service`, `comparison_service`, `backport_service`, `security_service`, `container` in detail), `gitio/*.py`, `debian/*.py`, `upstream/*.py`, `discovery/*.py`, `resolve.py`, `report.py`, `generate_upstream_md.py`, `publish_upstream_md.py`, `publishing_report.py`, `doctor.py`, `config.py`, `cli.py` |
| Config | `config/settings.yaml`, `config/tracks.yaml`, `.env.example` (variable names only; `.env` was not opened) |
| Frontend | `frontend/package.json`, `vite.config.ts`, `src/App.tsx`, `main.tsx`, `automation/{router,AutomationShell,shared}.tsx`, `automation/pages/*.tsx` (headers and API calls), `services/api.ts`, `services/automationApi.ts`, `pages/DashboardPage.tsx`, `components/*.tsx` (headers) |
| Docker and scripts | `Dockerfile`, `docker-compose.yml`, `docker-compose.worker.yml`, `docker/entrypoint.sh`, `scripts/*` |
| Claude skill | `.claude/skills/apm-log-analyst/SKILL.md`, `collect.py` |
| Tests | `tests/conftest.py`, all 42 `tests/test_*.py` (docstrings, names, counts), 3 frontend test files |
| Existing docs (input, verified against code) | `docs/automation-platform/04-RT3-ST7-TRACK-DESIGN.md`, `05-UPSTREAM-MONITORING.md`, `19-IMPLEMENTATION-STATUS-AND-GAPS.md`; `docs/design/` listing |
| Generated outputs (evidence of past runs) | `out/upstream-md-branches-2026-11-10.md`, `out/upstream-mapping-bookworm.csv` (header and counts) |
| Commands run | backend pytest, `tsc --noEmit`, `vitest run`, `pytest --collect-only`, `apm automation check-config`, `grep` checks for merge/force-push |

**Differences found between existing docs and code:** `05-UPSTREAM-MONITORING.md` says discovery "continues where it stopped" (the code has no cursor); `automation/__init__.py` lists a `cherry_pick.py` module that does not exist (cherry-pick lives in `orchestrator.py` and `providers/git.py`). Counts in `19-IMPLEMENTATION-STATUS-AND-GAPS.md` (960 passed / 1 skipped; 81 frontend; 41 endpoints) match today's run.

### 23.2 Glossary

| Term | Meaning |
|---|---|
| **ARCoS** | Arrcus's network operating system; ships a Linux kernel and forked Debian packages |
| **RT3** | ARCoS R-train 3, a release train (release label R8.7.1A in config). **Not** PREEMPT_RT. Kernel 6.1.55 (configured), follows `linux-6.1.y` |
| **ST7** | ARCoS S-train 7, a release train. Kernel 6.1.164 (configured), follows `linux-6.1.y`; branch name and label unconfirmed |
| **Track** | APM's configuration for one release train: components, protected branch, upstream, policies, owners |
| **Protected branch** | A release branch APM must never write (for example `RT3`, `ST7`, `aminor`) |
| **Working branch** | The only branch automation writes: `apm/<track>/<component>/batch-NNNN`, created at the protected branch's tip |
| **Batch** | One track's selection of upstream commits for one component, carried through all stages, ending in one consolidated PR |
| **Update** | One discovered upstream commit for one track and component |
| **patch-id** | `git patch-id --stable`: a hash of a commit's diff, ignoring metadata and line numbers; the same change has the same patch-id under any SHA |
| **Referenced backport** | A commit whose message names the upstream commit (`commit <sha> upstream`, `(cherry picked from commit <sha>)`) |
| **`Cc: stable`** | A trailer by which upstream asks for a fix to be backported to stable kernels; maps to HIGH priority |
| **`Fixes:`** | A trailer naming the commit a change repairs; evidence of a defect, not of security impact; maps to MEDIUM |
| **CVE** | Common Vulnerabilities and Exposures identifier; a CVE id in a commit maps to CRITICAL |
| **Release marker** | An upstream commit whose subject is `Linux x.y.z` |
| **Park / stop** | Conflict policies: set the conflicting commit aside and continue, or halt the batch |
| **Compare Link** | A GitHub URL that opens a pre-filled "new pull request" page for a pushed branch |
| **Gate** | A stage that waits for a human approval of a given type |
| **Readiness** | The check that build, required tests and QA all passed before a PR may be marked ready |
| **Lease lock** | A time-limited lock in SQLite (`locks` table) so only one worker works on a track at a time |
| **Sandbox** | Local fixture git repositories and a mock-only config for offline demonstration and tests |
| **`debian/upstream.md`** | A two-field file recording a package's upstream source and branch |
