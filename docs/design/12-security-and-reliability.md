# 12 · Security and reliability

## Authentication and authorization

| Layer | Mechanism | Code | Production-ready? |
|---|---|---|---|
| Package workflow, reads | Open to anyone who can reach the port | - | Intentional; depends on network placement |
| Package workflow, writes (push, file write, approval) | `APM_API_TOKEN` as `Authorization: Bearer`, compared in constant time. **Unset means writes are open** (reported by `/api/health`) | `api/deps.py` `require_write_access` | Shared token only, no per-person identity |
| Push permission | `APM_ALLOW_PUSH=1` only on the one host meant to push; elsewhere every push is refused (`PUSH_DISABLED`) | `config.py`, `gitio/workspace.py` | Yes, as a host gate |
| Track layer, reads | Open, as above | - | Same |
| Track layer, writes | `tokens` mode (default): personal token in `X-APM-Token`; the server knows only SHA-256 hashes from `APM_AUTOMATION_TOKENS_FILE`. `dev` mode: `X-APM-User` names a configured identity (**claimed, not verified**). Dev mode with `APM_API_TOKEN` set also needs that token | `automation/auth.py`, `routes/automation.py` `actor` | **No.** No SSO, no token expiry, manual issuing |
| Roles | `viewer`, `operator`, `approver`, `qa`, `admin` from `access.users`; approvals also need the track's `owners` list; no self-approval | `auth.py`, `approvals.py` | Logic tested; identity source not production-grade |

Without a tokens file, nobody can perform a track write in `tokens` mode. That is the safe
default.

## GitHub and repository access

| Item | Current state |
|---|---|
| Read access to private Arrcus repositories | **Lost around 2026-11-12.** The deploy key authenticates, but every private repository answers "Repository not found" |
| Identity used for pushes (package workflow) | One person's key on one host. A dedicated bot identity is recommended (pending decision) |
| GitHub API token | Optional, read-only use (PR detection and checks). The application never opens PRs |
| Track layer | `integrations.git.mode: disabled` as shipped: no git command reaches any repository |

## Secrets

| Rule | How |
|---|---|
| No secret in code, config or image | Environment only (`.env`, mode 600, git-ignored); `.dockerignore` excludes `.env`, keys and `*_token*`. `test_docker_contract.py` checks this |
| Credential names, not values, in config | `config/tracks.yaml` names env vars (`token_env: …`). `GET /automation/config` shows names only (tested) |
| Redaction (track layer) | `automation/redact.py` masks token/password/secret/webhook pairs, `Authorization` headers, GitHub and Slack token shapes, `user:pass@` URLs, private-key blocks, and the values of env vars named `*TOKEN*`, `*PASSWORD*`, `*SECRET*`, `*WEBHOOK*`, `*API_KEY*`. It is applied to logs, audit, notifications and stored build/test logs **before storage** (tested) |
| Never printed | `apm doctor` and the container entrypoint never print secrets (`test_docker_contract.py`) |

## Protected branches

- **Package workflow:**
  - Every branch created is under `upstream/` and must differ from the target.
  - The target is never written.
  - Pushes are never forced.
  - A stale preview is refused (`BASE_MOVED`, `STALE_SELECTION`).
- **Track layer:**
  - Only `apm/` branches are created.
  - Every checkout, cherry-pick or push checks `_require_working`.
  - The protected tip lives only in `refs/apm/origin`.
  - Config validation refuses protected branches under `apm/`.
  - Tested: the fork's RT3 tip is unchanged after a full run.
- **Outside APM:** whether GitHub branch protection is enabled on `RT3`/`ST7` is **Unconfirmed**. APM does not depend on it.

## Input validation and error handling

- Pydantic request models. Track requests refuse unknown fields (for example `"push": true` gives 422).
- Branch names are validated (`validate_patch_branch`; the track template is validated at load).
- Git commands are built with `shlex.quote` around every caller- or config-supplied value (`gitio/workspace.py`, `automation/providers/git.py`).
- Errors carry codes; the UI explains each code. Failures in one track or one package are isolated: the worker catches per track, and resolution records `FAILED` per package.

## Reliability

| Concern | Behaviour |
|---|---|
| Idempotency | Unique keys (updates, batches, stage attempts, notifications). `Idempotency-Key` on batch creation. A queued discovery run is returned instead of a second one |
| Concurrency | Per-track SQLite leases (expire and can be taken over). WAL. One API process |
| Crash recovery | The cherry-pick resumes from the stored checkpoint. Discovery runs left `RUNNING` by a dead worker are closed as `FAILED` and run again on schedule |
| Safe failure | Integration errors become a FAILED stage with the reason; they never pass silently. Notifications never fail a step |
| Long operations | Track git work runs in the worker, not in HTTP requests (exceptions: see below). The package workflow's comparison runs in the request, with a 20-minute client timeout |
| Auditability | `audit` table (actor, action, subject, details); `approvals` history; publishing ledgers for the package workflow |

## Risks and findings (verification, 2026-11-23)

| # | Finding | Severity | Recommendation |
|---|---|---|---|
| S1 | Dev mode accepts claimed identities | High if used on a shared host | Use `tokens` mode or SSO. Dev mode only on `127.0.0.1` (`scripts/automation-dev.sh` binds there) |
| S2 | Package-workflow writes are open when `APM_API_TOKEN` is unset | Medium | Require the token in every shared deployment (already the deployment guide's advice) |
| S3 | `POST /automation/approvals` can open a request for a later gate early (see [08](08-approval-workflow.md)) | Medium | Accept only the batch's current gate |
| S4 | `rollback` (git) and `retry` at the build stage do work inside the HTTP request | Medium | Queue them for the worker |
| S5 | `GET /automation/builds/{id}/log` can call the builder for a build without a stored log; reads are anonymous | Low (builder is mock today) | Serve stored logs only |
| S6 | SQLite WAL side files are created with the default umask (0644 observed); `state.db` is 0600 | Low | Restrictive umask |
| S7 | Build parameters are stored and served unredacted | Low (none secret today) | Redact `params_json` |
| S8 | Reads are unauthenticated in both layers (release-branch names, commit lists) | Low/Medium (internal data) | Decide whether reads need an identity |
| S9 | `scripts/automation-dev.sh` unsets push variables but trusts the sandbox config | Low | Keep it local-only |
