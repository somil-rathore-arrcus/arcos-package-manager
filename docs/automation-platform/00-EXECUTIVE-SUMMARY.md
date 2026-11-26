# 00 - Executive summary: APM release-track automation (RT3 / ST7)

Written 2026-11-23 for Somil's manager and the Linux team.

## In one paragraph

APM (the ARCoS Package Manager) now contains a working, tested automation platform for the
kernel release trains RT3 and ST7. It discovers new upstream stable commits and rates them:
CVE, `Cc: stable` and `Fixes:` evidence, duplicates found by patch-id. Every sensitive step
waits for a named human approver. The approved commits are cherry-picked onto a dedicated
`apm/...` working branch, never the release branch. The batch is then built (Jenkins/SIT
adapter), tested and QA-validated, and a consolidated PR with the full evidence is prepared
for the owners. **APM never merges.** A person merges and records it.

Today it runs end to end on a local sandbox of real git repositories. The build, test, PR and
notification systems are **mocks**, because GitHub, Jenkins, SIT, Slack and email access are
not available. Each real integration is written and switched off. It is turned on with one
config change plus a credential in the environment.

## Status at a glance

| Area | Status |
|---|---|
| Upstream monitoring, CVE/priority analysis, duplicate (patch-id) detection | Implemented and tested |
| RT3 / ST7 track config with protected-branch safety and TODO tracking | Implemented and tested |
| Approval engine: 6 approval types, owner lists, no self-approval, audit | Implemented and tested |
| Cherry-pick on working branches: conflicts parked or stopped, recovery, rollback | Implemented and tested |
| Build orchestration: retries, timeouts, failure diagnosis | Implemented and tested (mock builder) |
| Jenkins REST adapter and SIT parameter mapping | Implemented, not externally verified |
| Test stages and QA as a separate human decision | Implemented and tested (mock runners) |
| Consolidated PR payload (Arrcus CI's 3 body sections), lifecycle, never-merge | Implemented and tested (mock PR provider) |
| GitHub PR creation | Implemented, not externally verified. Off by default (three switches) |
| Slack / email notifications | Implemented, not externally verified. Mock channel active |
| SQLite state, worker with per-track locks, idempotency, crash recovery | Implemented and tested |
| Dashboard: 9 automation sections, all actions wired to the API | Implemented and tested |
| Claude skill `apm-log-analyst` (read-only) | Implemented and tested (collector) |
| Real GitHub / Jenkins / SIT / Slack / SMTP connections | **Blocked by external access** |
| Security-only vs catch-up per track, bot identity, BRANCH meaning for builders | **Pending approval** (proposals only) |
| CVE feed (kernel CNA / OSV), Confluence reporting, SSO | Proposed |

## What was built (where)

| Part | Location |
|---|---|
| Backend automation package (27 modules) | `src/apm/automation/` |
| REST API (41 endpoints: 26 GET, 15 POST, `/api/automation/*`) | `src/apm/api/routes/automation.py` |
| Track configuration (safe defaults, TODOs marked) | `config/tracks.yaml` |
| Local sandbox (real git fixtures, mock integrations) | `apm automation sandbox`, `scripts/automation-dev.sh` |
| Worker container (opt-in) | `docker-compose.worker.yml` |
| Dashboard sections A–I | `frontend/src/automation/` |
| Claude skill | `.claude/skills/apm-log-analyst/` |
| Tests | `tests/test_automation_*.py`, `frontend/src/automation/__tests__/` |
| These documents | `docs/automation-platform/` |

## Architecture (as implemented)

```mermaid
flowchart TB
  up[("Upstream: linux-6.1.y and package repos")] --> disc["DiscoveryService + LocalGitProvider"]
  disc --> ana["UpdateAnalyzer: CVE, Cc stable, Fixes, relevance, patch-id"]
  ana --> orch["Orchestrator: one state machine per batch"]
  orch --> rt3["RT3 batches: apm/rt3/..."]
  orch --> st7["ST7 batches: apm/st7/..."]
  rt3 & st7 --> appr["ApprovalEngine: human gates"]
  appr --> cp["Cherry-pick on working branch"]
  cp --> build["BuildService: SitBuilder + Jenkins or mock"]
  build --> tests["TestOrchestrator: 6 stages"]
  tests --> qa["QA: human QA_ACCEPTANCE"]
  qa --> pr["PullRequestManager: one PR per batch"]
  pr --> review["Owner review"] --> merge["MERGE approval"] --> human["A person merges, APM records it"]
  db[("SQLite state")] -.- orch
  worker["Worker: schedule + per-track locks"] -.- orch
  notify["Notifications: mock, Slack, email"] -.- orch
  ui["Dashboard + API"] -.- db
  claude["Claude apm-log-analyst: read-only"] -.- db
```

Full diagrams: [02-TARGET-ARCHITECTURE.md](02-TARGET-ARCHITECTURE.md) and
[03-END-TO-END-WORKFLOW.md](03-END-TO-END-WORKFLOW.md).

## Safety guarantees (each one enforced in code and tested)

1. **The protected branch is never written.** Only `apm/` branches are created; a config that
   puts a protected branch under `apm/` is refused. A test checks that RT3's tip in the fork is
   unchanged after a full run.
2. **No step runs without a recorded human approval** where policy requires one. MERGE
   approval cannot be switched off. Approvers must be listed as owners of that track, and
   nobody approves their own request.
3. **Nothing is called ready while a required build, test or QA result is missing or
   failed.** This is checked when the PR is prepared and again at the moment of approval.
4. **APM never merges.** No code path calls a merge; a person merges and records it.
5. **Real integrations are off by default.** No credential lives in code or config. Secrets
   are redacted from logs, the audit trail, notifications and the API.

## Tests

**Backend:**

| Suite | Result |
|---|---|
| Existing backend baseline, before any change (6a1d45d) | 853 passed, 1 skipped |
| Full backend suite after the change | **960 passed, 1 skipped, 0 failed** (853 existing + 107 new) |

**Frontend:**

| Suite | Result |
|---|---|
| Existing frontend baseline | 60 passed, `tsc` clean |
| Frontend after the change | 81 passed (60 existing unchanged + 21 new), `tsc` clean |

Not run: the Docker test stage, which needs a Docker host and was not available here, and any
test against real GitHub, Jenkins, SIT, Slack or SMTP (blocked).

## What is blocked or needs a decision

| Item | Needed from |
|---|---|
| GitHub access to `Arrcus/linux` for a bot identity (lost ~2026-11-12) | Lakshya / IT |
| Jenkins service account, and what `BRANCH` means for `RT3/ST7_ARCOS_BUILDER` (kernel branch vs `arrcus_rel` branch) | CI / SIT owners |
| SIT and QA systems to call, or confirmation that QA stays manual | SIT / QA leads |
| Named RT3 and ST7 owners (approvers, QA, conflict resolvers) and the confirmed ST7 branch | Linux team manager |
| D1: RT3 security-only vs catch-up; ST7 catch-up | Manager + Linux team |
| Slack webhook and SMTP relay approval | IT |
| A Jira id rule for automation PRs (Arrcus CI `checker_jira`) | CI owners |

Full checklist: [18-FUTURE-INTEGRATION-CHECKLIST.md](18-FUTURE-INTEGRATION-CHECKLIST.md).

## How to see it working (5 minutes, offline)

```bash
scripts/automation-dev.sh      # terminal 1: sandbox + API + worker on :8000
scripts/dev-frontend.sh        # terminal 2: dashboard on http://localhost:5173
```

Then act as `rt3-approver@example.invalid` and approve in the **Approval Center**. Watch the
**Pipeline**: RT3 parks one conflict; ST7's first mock build fails and is retried. Record QA as
`qa@example.invalid`, then preview the consolidated PR. Step by step:
[17-LOCAL-SETUP-AND-EXECUTION.md](17-LOCAL-SETUP-AND-EXECUTION.md).

## Documents

| # | Document |
|---|---|
| 01 | [Current architecture](01-CURRENT-ARCHITECTURE.md) |
| 02 | [Target architecture](02-TARGET-ARCHITECTURE.md) |
| 03 | [End-to-end workflow](03-END-TO-END-WORKFLOW.md) |
| 04 | [RT3 / ST7 track design](04-RT3-ST7-TRACK-DESIGN.md) |
| 05 | [Upstream monitoring](05-UPSTREAM-MONITORING.md) |
| 06 | [Security and patch analysis](06-SECURITY-AND-PATCH-ANALYSIS.md) |
| 07 | [Approval workflow](07-APPROVAL-WORKFLOW.md) |
| 08 | [Automatic cherry-pick](08-AUTOMATIC-CHERRY-PICK.md) |
| 09 | [Jenkins / SIT builder integration](09-JENKINS-SIT-BUILDER-INTEGRATION.md) |
| 10 | [Testing and QA workflow](10-TESTING-AND-QA-WORKFLOW.md) |
| 11 | [PR and merge workflow](11-PR-AND-MERGE-WORKFLOW.md) |
| 12 | [Notification architecture](12-NOTIFICATION-ARCHITECTURE.md) |
| 13 | [Dashboard design](13-DASHBOARD-DESIGN.md) |
| 14 | [Database and API design](14-DATABASE-AND-API-DESIGN.md) |
| 15 | [Claude log analyst](15-CLAUDE-LOG-ANALYST.md) |
| 16 | [Security and failure recovery](16-SECURITY-AND-FAILURE-RECOVERY.md) |
| 17 | [Local setup and execution](17-LOCAL-SETUP-AND-EXECUTION.md) |
| 18 | [Future integration checklist](18-FUTURE-INTEGRATION-CHECKLIST.md) |
| 19 | [Implementation status and gaps](19-IMPLEMENTATION-STATUS-AND-GAPS.md) |
