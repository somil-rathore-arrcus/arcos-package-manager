# 13 - Dashboard design

The existing React + TypeScript dashboard now has nine automation sections next to the
original package page. It reuses the existing design system: `index.css` classes,
`components/ui.tsx`, `ErrorAlert` and `hooks/useApi.ts`. It adds no new npm dependency.

| Status | Meaning here |
|---|---|
| Implemented and tested | Built, covered by vitest tests (81 frontend tests pass, see [19](19-IMPLEMENTATION-STATUS-AND-GAPS.md)) and driven end to end against the local sandbox API |
| Mocked | Data on screen comes from mock builds, tests, PRs and notifications until real integrations are enabled |

## Structure

```mermaid
flowchart LR
  app["App.tsx: hash router"] --> nav["AppNav: one nav strip"]
  app --> pkg["#/packages: DashboardPage (v1, unchanged)"]
  app --> shell["AutomationShell: identity, worker status"]
  shell --> ov["#/ Overview"]
  shell --> tr["#/tracks"]
  shell --> di["#/discovery"]
  shell --> ap["#/approvals"]
  shell --> pi["#/pipeline"]
  shell --> bu["#/builds"]
  shell --> pr["#/pull-requests"]
  shell --> lo["#/logs"]
  shell --> co["#/config"]
  ov & tr & di & ap & pi & bu & pr & lo & co --> api["services/automationApi.ts"]
  api --> http["services/api.ts request(): /api/automation/*"]
```

| File | Role |
|---|---|
| `frontend/src/App.tsx` | Routes `#/…` to a section; `#/packages` keeps the v1 dashboard with its own header |
| `frontend/src/automation/router.tsx` | ~50-line hash router (`#/section?track=rt3&batch=3`), no dependency |
| `frontend/src/automation/AutomationShell.tsx` | Nav, identity picker (dev) or token field (tokens), worker badge |
| `frontend/src/automation/shared.tsx` | Status colours, `ConfirmDialog`, 5-second auto-refresh, error guidance |
| `frontend/src/automation/pages/*.tsx` | The nine sections below |
| `frontend/src/services/automationApi.ts` | One function per backend endpoint |
| `frontend/src/types/automation.ts` | Types for every response |
| `frontend/src/services/api.ts` | Changed only to export `request`/`post`/`query` and to send `X-APM-User` / `X-APM-Token` |

The default route `#/` is now the Executive Overview. The package dashboard moved to
`#/packages`. Everything on it works as before, and its 60 existing tests pass unchanged.

## Identity on the page

| Auth mode (backend) | What the page shows | What it sends on a POST |
|---|---|---|
| `dev` (local only) | "Act as" picker of the configured identities, plus a banner: **DEV MODE – identities are claimed, not verified** | `X-APM-User: <identity>` |
| `tokens` (default) | A field to paste a personal automation token | `X-APM-Token: <token>` |

Both values are kept in `sessionStorage` for that tab only, like v1's API token, and are never
part of the built code. Reads need no identity.

## Sections

| # | Section | Reads | Actions (each one calls the API) |
|---|---|---|---|
| A | **Executive Overview** `#/` | `GET /overview` | none: summary only |
| B | **Release Tracks** `#/tracks` | `GET /tracks` | Check upstream now (`POST /tracks/{id}/discover`), Pause/Resume |
| C | **Update Discovery** `#/discovery` | `GET /updates?track&priority&status&cve&repository&q` | Create batch from selected updates (`POST /batches`), manual review: Candidate / Not relevant with a required reason (`POST /updates/{id}/review`) |
| D | **Approval Center** `#/approvals` | `GET /approvals?state=PENDING`, history | Approve / Reject (`POST /approvals/{id}/approve or reject`) behind a confirmation dialog; reject and merge-approve require a comment |
| E | **Automation Pipeline** `#/pipeline` | `GET /tracks/{id}/pipeline`, `GET /batches/{id}/pipeline`, `GET /batches/{id}` | Retry, Skip conflicts, Roll back (reason), Cancel (reason), QA passed/failed (`POST /batches/{id}/qa`) |
| F | **Builds & Tests** `#/builds` | `GET /builds`, `GET /builds/{id}/log` | none: logs, artifacts, parameters, test stages |
| G | **Pull Requests** `#/pull-requests` | `GET /pull-requests` | Owner approve / request changes (`POST /batches/{id}/review`), Record merged (`POST /batches/{id}/merged`) |
| H | **Logs & Audit** `#/logs` | `GET /logs`, `/audit`, `/runs`, `/notifications` | none |
| I | **Configuration** `#/config` | `GET /config` | none: read-only, no secret values |

### What each section shows

- **A Overview:**
  - pipeline health (`HEALTHY` / `ATTENTION` / `WORKER_STOPPED`)
  - total runs, updates discovered, security fixes pending, approvals pending
  - cherry-pick applied/conflicts, builds succeeded/failed/running, tests passed/failed/blocked
  - QA pending, PRs ready for review
  - one card per track (current → target kernel, pending work, latest batch)
  - an integrations table that labels every mock as a mock.
- **B Tracks:**
  - one tab per track: RT3 and ST7 are never mixed in one view
  - components with protected branch, upstream branch, current and target versions (and whether each version came from the repository or from config)
  - latest run and latest batch (working branch, stage)
  - pending, applied and conflicts
  - build, test, QA and PR status
  - owners and every **unconfirmed TODO value** from the config.
- **C Discovery:**
  - columns: SHA, message (with the reason for its status), repository and branch, CVE, priority, track/component, duplicate status (and what it duplicates), status, approval status, review
  - only open updates can be selected
  - **Create batch** refuses a selection that mixes tracks or components.
- **D Approvals:**
  - columns: type, track, requested action, risk, requester, time
  - the decision history shows who decided, when, and their comment
  - a refusal (wrong role, not an owner, own request) is shown with the backend's reason.
- **E Pipeline:**
  - the stage flow Monitoring → Analysis → Selection approval → Branch prep → Cherry-pick → Build → Testing → QA → PR preparation → Owner review → Merge
  - each stage is coloured by status (PASSED, PASSED_WITH_WARNINGS, WAITING_APPROVAL, RUNNING, FAILED, BLOCKED, CANCELLED…) with its summary and failure reason
  - the readiness checklist and its blockers
  - the batch's commits with pick result and conflict files.
- **F Builds & Tests:**
  - Jenkins job, track, build number, branch, status, duration, failure category and reason
  - log viewer with the diagnosis evidence lines, artifacts, parameters sent
  - every test stage (required/optional, status, summary).
- **G Pull Requests:**
  - each consolidated batch with its commits, conflicts and CVEs
  - build, test and QA status
  - the PR body as plain text (exactly what would be submitted), the compare link and the review status
  - the page states that **APM never merges**.
- **H Logs & Audit:**
  - structured logs (track and level filters), the audit trail (actor, action, subject), run history and the notification outbox (SENT / SUPPRESSED / FAILED per channel).
- **I Configuration:**
  - tracks, monitoring interval, update policy, approval policy, build job and parameters, test stages, owners, notifications, integration flags and the auth mode
  - credentials appear only as **environment-variable names** (for example `APM_JENKINS_API_TOKEN`), never as values. The API sends no values, and a test checks this.

## States every view handles

| State | How it is shown |
|---|---|
| Loading | The existing `Loading` component (counts seconds) |
| Empty | A one-line hint telling the reader what would fill the view (e.g. "Run Check upstream now") |
| Error | `AutomationError`: backend message plus guidance for `IDENTITY_REQUIRED`, `FORBIDDEN`, `CONFLICT`, `AUTOMATION_UNAVAILABLE`; other codes fall back to v1's `ErrorAlert` |
| Worker stopped | A warning in the shell: actions are recorded but nothing advances until the worker runs |
| Dev mode | A permanent banner: identities are claimed, not verified |

Read views refresh every 5 seconds while open. The pipeline advances in the worker, not in the
browser.

## Tests (vitest + Testing Library)

`frontend/src/automation/__tests__/automation.test.tsx` uses `src/test/automationServer.ts`.
That helper mocks `fetch` (not the API module), so URLs, query strings, headers and error
decoding are all exercised. The tests cover:

- **Overview:** the counters and both tracks; the dev-mode banner; the worker-stopped warning; the unconfigured-backend message.
- **Navigation:** every section, and the package dashboard is still reachable.
- **Discovery:** the filter query string; batch creation posts the selected ids with `X-APM-User`; mixing tracks is refused; manual review requires a reason and posts it.
- **Approvals:** approve posts the comment only after confirmation; reject without a comment is blocked; history; a refusal for an identity that may not approve.
- **Pipeline:** stages with FAILED/BLOCKED and readiness blockers; retry calls the API; cancel requires a reason.
- **Configuration:** env-var names are shown and no secret value is.
- **Identity:** the dev header and the tokens-mode header on writes.
- **Tracks:** separate views and unconfirmed values. **Builds:** log viewer with evidence.

## Not done (honest list)

- No browser-level visual or accessibility audit was run. The tests use jsdom.
- There is no button to re-request a withdrawn approval (`POST /approvals`). The API exists.
- There are no charts. Counts and tables only, which was enough for the requested views.
