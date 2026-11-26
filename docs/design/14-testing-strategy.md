# 14 · Testing strategy

## Approach

- **Real git, not mocked git.** Comparison, patch-id, preview and cherry-pick tests build real repositories in temporary folders (`tests/gitfixtures.py`; the track layer's `automation/sandbox.py`). A mock would confirm whatever the code already believes.
- **Fakes only at external boundaries.** Debian archive, OSV and GitHub are faked with in-process fakes (`httpx.MockTransport`, fake SMTP).
- **API tests** use FastAPI's `TestClient` with services replaced (package workflow) or a real service on the sandbox (track layer).
- **Frontend tests** mock `fetch`, not the API module, so URLs, query strings, headers and error decoding are exercised.
- **Deployment contract tests** read `Dockerfile`, `docker-compose*.yml`, `.env.example` and `.dockerignore` and assert the hardening and secret rules.

## Inventory (collected 2026-11-23)

| Area | Test files (cases) |
|---|---|
| Package discovery | `test_gitmodules.py` (5), `test_packages_file.py` (10) |
| Upstream resolution | `test_release_resolution.py` (24), `test_upstream_service_mapping.py` (9), `test_ancestry_selection.py` (8), `test_forge.py` (14), `test_watch.py` (4), `test_series_refs.py` (12), `test_kernel_and_classify.py` (16), `test_mapping_store.py` (11), `test_evidence_units.py` (38), `test_metadata_batch.py` (18), `test_deb822.py` (3), `test_release_report.py` (9) |
| Comparison and patch matching | `test_comparison_semantics.py` (32), `test_comparison_integration.py` (11), `test_patch_id_limits.py` (7), `test_patch_id_reporting.py` (6), `test_blob_backfill.py` (5) |
| CVE / criticality | `test_criticality.py` (18) |
| Git preview and cherry-pick | `test_patch_integration.py` (26), `test_patch_revalidation.py` (8) |
| upstream.md and publishing | `test_upstream_md.py` (168), `test_upstream_md_publisher.py` (127), `test_publish_ledger.py` (39), `test_publish_cli.py` (16), `test_publish_status.py` (21), `test_publishing_report.py` (4), `test_github_service.py` (41) |
| API (package workflow) | `test_api.py` (55) |
| Transport, environment, host | `test_transport_routing.py` (31), `test_environment.py` (14), `test_host_runtime.py` (17) |
| Deployment contract | `test_docker_contract.py` (27), `test_automation_deployment.py` (5) |
| Track layer: analysis, config | `test_automation_analysis.py` (15), `test_automation_config.py` (11) |
| Track layer: state, auth, approvals | `test_automation_store_and_auth.py` (16) |
| Track layer: RT3/ST7 pipeline on real git | `test_automation_pipeline.py` (24), `test_automation_recovery.py` (5) |
| Track layer: API | `test_automation_api.py` (14) |
| Out-of-scope adapters (Jenkins, PR, Slack, email) | `test_automation_integrations.py` (17) |
| Frontend: package page and errors | `DashboardPage.test.tsx`, `ErrorAlert.test.tsx` (60 tests) |
| Frontend: track sections | `automation/__tests__/automation.test.tsx` (21 tests) |

## Results

| Run | Where | Result |
|---|---|---|
| Backend, whole suite, 2026-11-23 | Mac, `.venv` Python 3.9.6 | **960 passed, 1 skipped, 0 failed** (5 min 49 s). The skip, `test_upstream_md_publisher.py:848`, needs a generated Bookworm mapping |
| Track-layer tests alone, 2026-11-23 | same | **107 passed** |
| Frontend, 2026-11-23 | Node 26 | `tsc --noEmit` clean; **81 passed**; production build succeeds |
| Backend before the track work (`6a1d45d`), 2026-11-23 | Mac | 853 passed, 1 skipped |
| Backend on the VM, 2026-11-17 | VM venv Python 3.11, clean copy, HOME overridden | 798 passed, **55 failed**, 1 skipped. The same code passes on the Mac. Cause **Unconfirmed**; environmental (likely git identity/HOME on that host) |

## Verification table

| Capability | Tests exist | Passed (2026-11-23) | Verified against real systems |
|---|---|---|---|
| Package discovery and resolution | Yes | Yes | Yes, before access was lost |
| Comparison, patch-id, backport tiers | Yes | Yes | Yes, before access was lost |
| CVE / criticality rules | Yes | Yes | Partly (Debian/OSV live calls not re-checked) |
| Preview and push-only cherry-pick | Yes | Yes | Yes (27 `debian/upstream.md` branches pushed by 2026-11-10) |
| RT3/ST7 config validation and isolation | Yes | Yes | No (no access) |
| Track discovery and duplicate detection | Yes | Yes | No |
| Approval rules | Yes | Yes | No (no real identities) |
| Working-branch cherry-pick, conflicts, recovery, rollback | Yes | Yes | No |
| Track API (41 endpoints) | Partly: 32 routes exercised over HTTP or through the service layer, 9 not at all (listed below) | Yes | No |
| Dashboard track sections | Yes (jsdom) | Yes | No browser review |
| Error handling (codes, 401/403/404/409/422/503) | Yes | Yes | n/a |

## Not executed, and why

| Not run | Why |
|---|---|
| Docker test stage (`docker build --target test .`) | No Docker on the development Mac; needs the VM and approval |
| Python 3.12 (the image's version) | Only Python 3.9 locally |
| Anything against the real Arrcus repositories | Access lost |
| Kernel-scale discovery (about 27,000 commits) | Same |
| Load or concurrency tests (several users, several workers) | Not written |
| Browser end-to-end tests (Playwright or similar) | Not written |

## Known test gaps (from the 2026-11-23 verification)

| Gap | Effect |
|---|---|
| No test calls `POST /automation/approvals`, `POST /automation/updates/{id}/review`, `GET /automation/worker`, `GET /automation/tracks/{id}/pipeline`, `GET /automation/updates/{id}`, `GET /automation/approvals/{id}`, `GET /automation/runs/{id}`, `GET /automation/pull-requests[/{id}]` | Those routes are implemented but not covered |
| No test for the batch-size cap (`max_commits_per_batch`) | Cap logic untested |
| No test for "rollback then re-run" invalidating earlier results | The defect in [17](17-limitations-and-open-questions.md) went unnoticed |
| No test for approvals created out of order | Same |

Planned: add these tests before the next review; add a Docker test-stage run on the VM; add one
browser smoke test of the Discovery → Approvals → Pipeline path.
