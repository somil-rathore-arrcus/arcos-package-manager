# 13 · Deployment architecture

## Current deployment

| Item | Value | Evidence |
|---|---|---|
| Where | One Linux VM on the team network ("the team VM"), Docker Compose | Earlier investigation, `docker inspect` on 2026-11-17 |
| Version running | `6a1d45d` (package workflow only). The track layer is **not deployed** | Same |
| Port | 8080 (host) → 8080 (container), `GET /health` → 200 | Same |
| How code gets there | Git bundles copied to the VM (no CI/CD) | `docs/deployment.md`, `docs/operations.md` |
| Repository access from the VM | **Lost around 2026-11-12** | Earlier investigation |

## Container image (`Dockerfile`)

| Stage | Base | Purpose |
|---|---|---|
| `frontend-build` | `node:22-alpine` | `npm ci`, then `npm run build` (typecheck + Vite). Node exists only here |
| `base` | `python:3.12-slim-bookworm` | git, openssh-client, sshpass; GitHub host keys fetched over HTTPS; pinned Python dependencies (`constraints.txt`); app code and config; unprivileged user `apm` (`APM_UID`/`APM_GID`) |
| `test` | `base` | pytest plus the tests and deployment-contract files: `docker build --target test .` |
| `runtime` (default) | `base` | Adds the built dashboard; `HEALTHCHECK` on `/health`; `uvicorn apm.api.main:app --host 0.0.0.0 --port 8080` |

## Compose (`docker-compose.yml`): one service, `app`

| Setting | Value |
|---|---|
| Ports | `${APM_BIND_ADDRESS:-0.0.0.0}:${APM_PORT:-8080}:8080` |
| Configuration | `env_file: .env`, plus fixed in-container paths (`APM_CACHE_DIR`, `APM_WORKSPACE_DIR`, `APM_PACKAGES_FILE`, `APM_APPROVALS_FILE`) |
| Volumes | `./config:/app/config:ro`; `out/` (generated state); workspace (git clones); cache volume; SSH key and `known_hosts` **read-only**, `/dev/null` when unset |
| Hardening | `read_only: true`, `tmpfs: /tmp`, `cap_drop: [ALL]`, `no-new-privileges`, `init: true`, no privileged mode, no Docker socket |
| Lifecycle | `restart: unless-stopped`, `stop_grace_period: 30s`; uvicorn graceful shutdown 20 s |
| Health | `/health` answers without git or disk access, so a slow remote never marks the container unhealthy. `/api/health` reports capabilities |

The frontend is served by the same process: `frontend/dist` at `/`, the API at `/api`. There is no
separate web server and no CORS in normal use.

## Track layer (not deployed): opt-in overlay

`docker-compose.worker.yml` adds a `worker` service from the **same image**:
- it runs `apm automation worker --interval 15`;
- it has no ports;
- it uses the same hardening;
- it mounts config read-only;
- it shares the `apm-state` volume (SQLite) with `app`.

Usage: `docker compose -f docker-compose.yml -f docker-compose.worker.yml up -d`. It was never
started; there is no Docker on the development Mac.

```mermaid
flowchart LR
  browser["Engineer browser"] -->|"http :8080"| app
  subgraph vm["Team VM - Docker Compose"]
    app["app: uvicorn, API + dashboard (read-only rootfs)"]
    worker["worker (opt-in overlay): apm automation worker"]
    cfg[("./config :ro")]
    out[("out/ - files")]
    ws[("workspace - git clones")]
    cache[("apm-cache volume")]
    state[("apm-state volume - SQLite (overlay only)")]
    keys[("SSH key, known_hosts :ro")]
  end
  app --- cfg & out & ws & cache & keys
  worker --- cfg & out & ws & cache & keys & state
  app --- state
  app -->|"git over SSH"| gh[("GitHub: Arrcus forks")]
  app -->|"HTTPS"| deb[("Debian archive, salsa, OSV")]
  worker -->|"git over SSH (when enabled)"| gh
```

## Environment configuration (names only)

| Group | Variables |
|---|---|
| Runtime | `APM_UID`, `APM_GID`, `APM_PORT`, `APM_BIND_ADDRESS`, `APM_OUT_HOST_DIR`, `APM_WORKSPACE_HOST_DIR`, `APM_CACHE_HOST_DIR` |
| Write protection | `APM_API_TOKEN`, `APM_ALLOW_PUSH`, `APM_CORS_ORIGINS` (never `*`) |
| Git transport | `APM_GIT_BACKEND` (`local`/`ssh`/`auto`), `APM_GIT_SSH_KEY_FILE`, `APM_SSH_KNOWN_HOSTS_FILE`, `APM_SSH_*` (bridge host), `APM_PRIVATE_REPOSITORY_PATTERNS` |
| GitHub (read-only use) | `APM_GITHUB_TOKEN`, `APM_GITHUB_API_URL` |
| Track layer | `APM_AUTOMATION_CONFIG`, `APM_AUTOMATION_DB`, `APM_AUTOMATION_WORKSPACE`, `APM_AUTOMATION_AUTH`, `APM_AUTOMATION_TOKENS_FILE`, `APM_AUTOMATION_EMBEDDED_WORKER` (development only) |

All are documented in `.env.example`, which holds no values for secrets (checked by
`test_docker_contract.py`).

## Deployment steps (package workflow, from `docs/deployment.md`)

1. `cp .env.example .env`; set `APM_UID`/`APM_GID`, the SSH key path and `APM_API_TOKEN`.
   Set `APM_ALLOW_PUSH=1` only on the host that is meant to push.
2. `docker compose up -d --build`.
3. Open `http://<host>:8080/`. `GET /api/health` shows what this deployment can do.

For the track layer (when approved): add the overlay, set `APM_AUTOMATION_AUTH=tokens` and a
tokens file, and keep `integrations.git.mode: disabled` until a bot identity has access.

## Troubleshooting (common)

| Symptom | Likely cause | Check |
|---|---|---|
| Container unhealthy | The process is not running (`/health` does no I/O) | `docker compose logs app` |
| "Repository not found" on every private repo | Access lost for the key's account | `apm doctor`, `git ls-remote` with the deploy key |
| `PUSH_DISABLED` | `APM_ALLOW_PUSH` not set on this host | `/api/health` → `push_enabled` |
| Entrypoint refuses to start | Workspace not writable or key not readable by `APM_UID` | The entrypoint message names the fix |
| `AUTOMATION_UNAVAILABLE` (503) on track pages | Invalid or missing `config/tracks.yaml` | `apm automation check-config` |
| Refs vanish in a workspace on a non-Docker host | Global `fetch.prune=true` with short refspecs (package workflow) | `git config --global fetch.prune` |

More: `docs/troubleshooting.md`, `docs/operations.md`.
