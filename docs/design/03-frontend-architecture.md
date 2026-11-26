# 03 · Frontend architecture

## Technology and structure

| Item | Choice | Evidence |
|---|---|---|
| Framework | React 18 + TypeScript 5 (strict) | `frontend/package.json`, `frontend/tsconfig.json` |
| Build | Vite 5. `npm run build` = `tsc --noEmit && vite build` (a type error fails the build) | `frontend/package.json` |
| Routing | A hand-written hash router (`#/section?track=rt3&batch=3`) of about 50 lines, with no dependency | `frontend/src/automation/router.tsx` |
| State | React hooks only: `useAsyncData` (fetch on dependency change, `reload()`) and `useAsyncAction` (run on demand with loading/error). No global store | `frontend/src/hooks/useApi.ts` |
| API client | One `request()` function for every call | `frontend/src/services/api.ts`, `services/automationApi.ts` |
| Styling | One stylesheet with shared classes (`card`, `badge tone-*`, `stat`, `alert`, tables) | `frontend/src/index.css` |
| Shared UI | `Card`, `Badge`, `Field`, `Loading` (counts seconds), `Stat`, `ErrorAlert` (guidance per error code), `ConfirmDialog` | `components/ui.tsx`, `components/ErrorAlert.tsx`, `automation/shared.tsx` |
| Tests | vitest + Testing Library, fetch mocked at the boundary | `src/pages/__tests__`, `src/components/__tests__`, `src/automation/__tests__` |

```
frontend/src/
  App.tsx                       hash routes → pages
  services/api.ts               request(), timeouts, error decoding, identity headers
  services/automationApi.ts     one function per /api/automation endpoint
  types/api.ts, types/automation.ts
  hooks/useApi.ts
  components/                   package-workflow panels + shared UI
  pages/DashboardPage.tsx       the package workflow (#/packages)
  automation/
    AutomationShell.tsx         nav, identity, worker status
    shared.tsx                  status colours, ConfirmDialog, auto-refresh, error guidance
    pages/                      Overview, Tracks, Discovery, Approvals, Pipeline,
                                Builds, PullRequests, Logs, Config
```

## Routing and navigation

| Route | Page | Status |
|---|---|---|
| `#/` | Overview | Implemented, not fully verified |
| `#/tracks` | Release tracks (RT3/ST7 tabs) | Implemented, not fully verified |
| `#/discovery` | Update discovery | Implemented, not fully verified |
| `#/approvals` | Approval center | Implemented, not fully verified |
| `#/pipeline` | Batch stages, commits, actions | Implemented, not fully verified |
| `#/builds` | Builds and tests (out of scope: mock data only) | Implemented, not fully verified |
| `#/pull-requests` | PR preview and owner review (mock provider) | Implemented, not fully verified |
| `#/logs` | Logs, audit, runs, notifications | Implemented, not fully verified |
| `#/config` | Read-only configuration | Implemented, not fully verified |
| `#/packages` | The package workflow (deployed page, unchanged) | Implemented and working |

"Not fully verified" means: it is exercised by 21 vitest tests and was run against the local
sandbox API, but never against real RT3/ST7 data.

## API communication, errors and loading

- **Timeouts.** The quick budget is 30 s. Comparison, cherry-pick and upstream-resolution calls get 20 minutes. Branch listing gets 60 s. A timeout shows `TIMEOUT` with an explanation (`services/api.ts`).
- **Error codes.** Every backend error is `{code, message, detail}`, and the UI explains each code separately:
  - `ErrorAlert` handles the package-workflow codes (`NO_COMMON_ANCESTOR`, `BASE_MOVED`, `PUSH_DISABLED`, …);
  - `AutomationError` handles the track codes (`IDENTITY_REQUIRED`, `FORBIDDEN`, `CONFLICT`, `AUTOMATION_UNAVAILABLE`).
- **Loading and empty states.**
  - Loading uses `Loading`, which counts seconds and names the slow part.
  - Empty states say what would fill the view.
  - Track views refresh every 5 s while open.
- **Identity.**
  - Dev mode: an "Act as" picker sends `X-APM-User`.
  - Tokens mode: a personal token field sends `X-APM-Token`.
  - Both values are kept in `sessionStorage` for the tab only.
  - A permanent banner warns that dev identities are claimed, not verified.

## Dashboard sections

### Package workflow (`#/packages`), deployed

| Panel | Purpose | User interaction | Data shown | API | Status |
|---|---|---|---|---|---|
| Selection (`SelectionPanel`) | Choose what to work on | Debian release, package, ARCoS branch; AUTO or MANUAL upstream (repository + ref) | Packages for the release; branches from the fork, the configured one marked | `GET /releases`, `GET /packages`, `GET /branches`, `GET /upstream/{pkg}`, `POST /upstream/verify` | Working |
| Resolved upstream (`ResolutionCard`) | Show the upstream and its proof | Approve a content-matched base when histories are unrelated | Status, method, repository/ref, verification level, evidence list | `GET /upstream/{pkg}`, `POST /upstream/content-base/approve` | Working |
| Comparison (`CommitTable`) | List upstream commits missing from the fork | Run comparison; select commits; filter | Missing / already backported / ARCoS-only, criticality and evidence, CVEs | `POST /comparison` | Working |
| Patch preview (`PreviewPanel`) | Try the selection safely, then create a branch | Preview; then cherry-pick to a new branch (push only if allowed) | Clean/conflict, applied commits, conflicting files, base SHA, compare link | `POST /patches/preview`, `POST /patches/cherry-pick` | Working |
| Metadata (`UpstreamMdPanel`) | Record the verified upstream in `debian/upstream.md` | Generate; dry run; push (plan-driven) | Rendered file, review flags, result | `POST /upstream-md/generate`, `POST /upstream-md/pr` | Working |
| Publish status (`PublishStatusPanel`) | Where a pushed branch stands | Look up | Branch on the fork, PR detected from git refs, checks | `GET /publish-status` | Working |
| Reports (`DownloadMappingReport`) | Download the mapping workbook and publishing report | Download | Files in `out/` | `GET /reports`, `GET /reports/{name}` | Working |

### Release-track sections (new)

| Section | Purpose | User interaction | Data shown | API | Status |
|---|---|---|---|---|---|
| Overview `#/` | Summary for both tracks | None | Discovered updates, security fixes pending, approvals pending, cherry-pick applied/conflicts, per-track cards. Build/test/QA/PR counters belong to out-of-scope stages | `GET /automation/overview` | Not fully verified |
| Tracks `#/tracks` | One view per track (RT3, ST7 tabs) | Check upstream now; pause/resume | Components, protected and upstream branches, current/target versions (from repo or config), latest run and batch, owners, unconfirmed TODOs | `GET /automation/tracks`, `POST …/discover`, `…/pause`, `…/resume` | Not fully verified |
| Discovery `#/discovery` | Review discovered commits and select a batch | Filters (track, priority, status, CVE, repository, SHA/subject); select; Create batch; mark Candidate / Not relevant with a reason | SHA, subject and reason, repository, CVEs, priority, track, duplicate status, status, approval status | `GET /automation/updates`, `POST /automation/batches`, `POST /automation/updates/{id}/review` | Not fully verified |
| Approvals `#/approvals` | Decide pending requests | Approve or reject in a confirmation dialog; a comment is required to reject or to approve MERGE | Type, track, requested action, risk, requester, time; history | `GET /automation/approvals`, `POST …/approve`, `POST …/reject` | Not fully verified |
| Pipeline `#/pipeline` | Batch progress and cherry-pick status | Retry failed stage, Skip conflicts, Roll back (reason), Cancel batch (reason) | Stage flow with status and failure reasons, readiness checks, per-commit pick result and conflicting files | `GET /automation/tracks/{id}/pipeline`, `GET /automation/batches/{id}`, `POST …/retry`, `…/skip-conflicts`, `…/rollback`, `…/cancel` | Not fully verified |
| Logs and audit `#/logs` | History | Filters (track, level) | Structured logs, audit trail (who, what, when), discovery runs, notification outbox | `GET /automation/logs`, `/audit`, `/runs`, `/notifications` | Not fully verified |
| Configuration `#/config` | Show effective configuration safely | None | Tracks, policies, owners, integration flags, auth mode. Credential **names** only | `GET /automation/config` | Not fully verified |
| Builds and tests, Pull requests | Out of scope for this design | (mock data) | | `GET /automation/builds`, `/pull-requests` | Mock scaffolding |

## Proposed user journey (application scope)

```mermaid
flowchart LR
  a["Tracks: check upstream now"] --> b["Discovery: filter by CRITICAL, read reasons"]
  b --> c["Mark uncertain commits Candidate or Not relevant, with a reason"]
  c --> d["Select commits, Create batch"]
  d --> e["Approvals: owner approves selection, then cherry-pick"]
  e --> f["Pipeline: working branch created, conflicts listed"]
  f --> g["Engineer resolves or skips conflicts, or rolls back"]
  g --> h["Owner reviews the working branch outside APM"]
```

Steps a–g are implemented. Step h is outside APM: owners review the branch in their normal
process. In the current code, after the cherry-pick the batch continues into the out-of-scope
build/test stages (mock). A configurable stop after cherry-pick is planned
([16](16-implementation-status-and-roadmap.md)).

## Gaps

- **Track CLI.** The track views have no command-line equivalent ([11](11-cli-and-user-workflows.md)).
- **Re-requesting an approval.** No button re-requests a withdrawn approval; the API exists (`POST /automation/approvals`).
- **Browser review.** No visual or accessibility review was done in a real browser; the tests use jsdom.
