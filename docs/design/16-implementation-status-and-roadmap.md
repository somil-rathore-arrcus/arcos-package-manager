# 16 · Implementation status and roadmap

## Feature matrix

| Feature | Current status | Existing implementation | Remaining work | Priority |
|---|---|---|---|---|
| Package discovery from the manifest (Bookworm, Trixie) | Implemented and working | `discovery/gitmodules.py`, `catalog.py`, `apm discover` | Re-verify when access returns | High |
| Upstream resolution with git proof | Implemented and working | `resolve.py`, `upstream/*`, `gitio/ancestry.py`, mapping store | Close the open Trixie review items (separate list in the publishing report) | Medium |
| Commit comparison, patch-id, tiered backport detection | Implemented and working | `comparison_service.py`, `patch_id_service.py`, `backport_service.py` | Kernel-scale limits (see 17) | Medium |
| Evidence-only criticality (CVE, advisories, `Cc: stable`, `Fixes:`, Debian, OSV) | Implemented and working | `criticality_service.py`, `security_service.py` | - | - |
| Preview and push-only cherry-pick (package) | Implemented and working | `patch_service.py`, `/api/patches/*` | Validation commands (none configured) | Medium |
| `debian/upstream.md` publishing | Implemented and working | `upstream_md_*`, `publish_ledger.py` | - | - |
| RT3/ST7 track configuration and validation | Implemented, not fully verified | `automation/tracks.py`, `config/tracks.yaml` | Confirm the TODOs: ST7 branch, owners, targets, Jira | High |
| Track discovery and history | Implemented, not fully verified | `automation/discovery.py`, worker | Run on the real kernel (**Blocked**); measure scale | High |
| Track analysis: priority, relevance, duplicates | Implemented, not fully verified | `automation/analysis.py` (reuses criticality + patch-id) | Reuse the tiered backport detector; mark "unknown" when patch-id is unavailable; real relevance paths | High |
| Manual review of uncertain commits | Implemented, not fully verified | `POST /automation/updates/{id}/review`, Discovery buttons | Add a test | Medium |
| Batches and approvals (selection, cherry-pick, merge record) | Implemented, not fully verified | `orchestrator.py`, `approvals.py`, `auth.py` | Fix out-of-order approval requests; decide rollback re-approval | High |
| Working-branch preparation and cherry-pick history | Implemented, not fully verified | `providers/git.py`, `orchestrator.py` | Fix the rollback result reuse; move rollback git work to the worker | High |
| Conflict parking / stop + skip / rollback / cancel | Implemented, not fully verified | `orchestrator.py` | Add tests for the defects found | High |
| Stop the track pipeline after cherry-pick (phase-1 end state) | **Planned, not implemented** | Stages are fixed (`enums.BATCH_STAGES`); build/test/QA/PR run as mocks | A configurable final stage, or disable the later stages | High |
| Track CLI (`discover`, `updates`, `prepare`, `status --track`) | **Planned, not implemented** | Only `apm automation status` (all tracks, JSON) | Thin commands over `AutomationService` | Medium |
| Dashboard sections (Overview, Tracks, Discovery, Approvals, Pipeline, Logs, Config) | Implemented, not fully verified | `frontend/src/automation/` | Browser review; hide the out-of-scope sections in phase 1 | Medium |
| SQLite state, leases, idempotency, recovery | Implemented, not fully verified | `automation/store.py`, `worker.py` | Foreign keys, migrations, umask | Medium |
| Identity and roles | **Partially implemented** | Dev identities or hashed personal tokens; roles; owners | SSO or GitHub-team-backed identity; token expiry | High (before any shared use) |
| Secret redaction | Implemented, not fully verified | `automation/redact.py` | Redact stored build parameters | Low |
| Deployment of the track layer | **Planned, not implemented** | Opt-in `docker-compose.worker.yml` (never started) | Run the Docker test stage; deploy on the VM after approval | Medium |
| Repository access for a bot identity | **Blocked** | - | IT / repository owners | High |
| Kernel CVE data source | **Planned, not implemented** | - | Kernel CNA `vulns` or OSV for Linux | Medium |
| Build, SIT, test and QA execution; PR creation; notifications; scheduled runs | **Out of scope** (mock-only scaffolding exists, disabled) | `automation/builds.py`, `testing.py`, `pull_requests.py`, `notifications.py`, `providers/*`, worker schedule | Future integration (phase 4+) | - |

## Roadmap

```mermaid
flowchart LR
  p1["Phase 1: core application framework"] --> p2["Phase 2: update analysis improvements"]
  p2 --> p3["Phase 3: approval and Git workflow hardening"]
  p3 --> p4["Phase 4: operational readiness"]
  p4 -.-> fut["Future integrations: Jenkins/SIT, build and test, PRs, notifications, schedules"]
```

### Phase 1: Core application framework

1. Commit the track-layer work on its branch and have it reviewed (it is uncommitted today).
2. Fix the verified defects:
   - rollback reuses old results;
   - approval requests can be created out of order;
   - `rollback` and `retry` do work in the request;
   - an unknown track in `POST /batches` returns 500;
   - WAL file permissions.
3. Make the batch end after cherry-pick plus human review (a configurable final stage). Hide the
   out-of-scope sections on the dashboard.
4. Track CLI: `apm automation discover|updates|prepare|status --track`.
5. Fill the RT3/ST7 TODOs with the Linux team: branch names, owners, target versions.
6. Add the missing tests listed in [14](14-testing-strategy.md).

### Phase 2: Update analysis improvements

1. Reuse the tiered `BackportDetector` for tracks (adapted backports).
2. Report "duplicate status unknown" when patch-id cannot be computed.
3. A kernel CVE data source (kernel CNA `vulns` / OSV) alongside the message evidence.
4. Relevance from the real ARCoS kernel `.config` (compiled-file list), not placeholder paths.
5. Kernel-scale strategy: work per stable release (tag) for catch-up tracks; paginate discovery.

### Phase 3: Approval and Git workflow hardening

1. Real identity: SSO in front of the API, or GitHub-team-backed tokens with expiry. Retire dev mode outside laptops.
2. Approvals only for the current gate. Decide whether a rollback needs a fresh cherry-pick approval.
3. Optional: per-commit approval inside a batch (pending decision).
4. Conflict-resolution flow: record an engineer's resolved commit against a parked update (pending decision).
5. Read authorization (who may see the track data), if required.

### Phase 4: Operational readiness

1. Bot identity with read access (and push to `apm/*` only, if approved). Enable `integrations.git.mode: local`.
2. Run the Docker test stage on the VM. Deploy the worker overlay next to the existing container.
3. Back up `state.db`. Set a retention policy for `logs`.
4. Runbook for the track layer (start, stop, recover, rotate tokens).

### Future integrations (outside this design)

These parts exist as **mock-only, disabled scaffolding** and can be designed separately when
approved:
- Jenkins/SIT build triggering;
- automated test and QA stages;
- pull request creation;
- Slack and email notifications;
- scheduled (nightly) discovery.

Each needs its own access, owners and review. Nothing in phases 1–3 depends on them.
