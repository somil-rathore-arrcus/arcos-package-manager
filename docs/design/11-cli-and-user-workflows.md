# 11 · CLI and user workflows

The CLI is `apm` (`python -m apm`; in Docker `apm` inside the container; on a host,
`scripts/apm`). It builds the same services as the API (`services/container.py`,
`automation/service.py`), so a command and an API call behave the same way. The global
option `-v` turns on INFO logging. The output below comes from `apm --help` and the argparse
definitions on 2026-11-23.

## Package workflow commands (implemented and working)

| Command | Purpose | Arguments | Output | Errors |
|---|---|---|---|---|
| `apm discover` | Read the `arrcus_rel` manifests → package catalogue | `--json` (print packages as JSON), `--release R` (filter for `--json`) | `packages.yaml` at `APM_PACKAGES_FILE`; a per-release count | Manifest unreachable (git error) |
| `apm resolve` | Resolve upstreams and write the mapping sheet | `--release` (repeatable), `--package` (repeatable), `--out-dir` (default `out/`), `--no-ancestry` | Mapping CSV/JSON/XLSX in `out/` | Per-package `FAILED` / `NEEDS_REVIEW` rows, not exceptions |
| `apm resolve-release` | Discover and resolve **one** release, with its own report | `--release` (default `bookworm`), `--out-dir`, `--package` (repeatable), `--no-discover`, `--no-ancestry` | Release report in `out/` | Same |
| `apm compare` | Run the full comparison and record a snapshot | `--release` (default `bookworm`), `--package` (required, repeatable), `--refresh` | Summary; snapshot in `out/comparisons/` | `NO_COMMON_ANCESTOR`, `UPSTREAM_NOT_RESOLVED`, git errors |
| `apm approve-content-base` | Approve a content-matched base for a fork with no shared history | `--package` (required), `--verified-by` (required), `--confirm` (must repeat the package name), `--release`, `--tag`, `--note` | A record in `out/approvals.yaml`; the next re-resolve command is printed | Refused without a matching `--confirm` |
| `apm generate-upstream-md` | Render `debian/upstream.md` for a release; writes nothing remote | `--release`, `--branch`, `--package`, `--out-dir`, `--include-needs-review`, `--offline` | Files and a plan in `out/` | Packages with review flags are skipped unless included |
| `apm publish-upstream-md` | Push reviewed `debian/upstream.md` files, one branch per package; **never opens a PR**. A dry run unless `--apply` | `--release`, `--out-dir`, `--plan`, `--package` / `--all`, `--dry-run` / `--apply`, `--confirm`, `--confirm-count`, `--push-only`, `--title-prefix`, `--limit`, `--stop-after-failures`, `--retry-failed`, `--recheck`, `--exclude`, `--show-diff` | A ledger (JSON + Markdown) with a compare link per branch | `DRIFT`, `BRANCH_EXISTS`, `CONFLICT`, `PUSH_FAILED`, … per package |
| `apm upstream-md-report` | Rebuild the consolidated Bookworm/Trixie publishing report | `--out-dir`, `--verify` (check each pushed branch on GitHub, read-only) | Report in `out/` | - |
| `apm doctor` | Check storage, git access and GitHub API access without printing secrets | `--release`, `--repo` (repeatable), `--skip-git` | A checklist | Failed checks are listed with the fix |

## Track-layer commands (`apm automation …`)

| Command | Purpose | Arguments | Output | Status |
|---|---|---|---|---|
| `apm automation check-config` | Validate `config/tracks.yaml` (or `APM_AUTOMATION_CONFIG`) and list every TODO | - | `OK: … (2 track(s))` plus TODO paths; exit 1 if invalid | Implemented and working |
| `apm automation status` | The overview as JSON (all tracks) | - | JSON | Implemented, not fully verified |
| `apm automation worker` | Run the worker: track discovery, batch progress, per-track leases | `--once` (one tick), `--interval S` (default 5) | JSON log lines; with `--once`, a per-track report | Implemented, not fully verified |
| `apm automation sandbox` | Build local fixture repositories and a mock-only config | `--dir D` (default `out/automation/sandbox`), `--reset` | Path of `tracks.sandbox.yaml` and the env vars to set | Implemented and working (local only) |
| `apm automation hash-token` | SHA-256 of a personal token for the tokens file | token on stdin | The hash | Implemented and working |

Helper script: `scripts/automation-dev.sh [--reset]` builds the sandbox and starts the API with an
embedded worker on `127.0.0.1:8000` in dev identity mode. It is for local development only.

## Intended minimum-command workflow for engineers

The brief suggested this workflow:

```
apm discover --track RT3
apm analyze  --track RT3
apm prepare  --track RT3
apm status   --track RT3
```

**These commands do not exist.** `apm discover` exists, but it discovers *packages* and has no
`--track` option. Today the same steps are done through the dashboard or the API:

| Intended | Today (API / dashboard) | Proposed CLI (planned, not implemented) |
|---|---|---|
| Discover updates for RT3 | `POST /api/automation/tracks/rt3/discover`, or **Check upstream now** on the Tracks page; the worker runs it | `apm automation discover --track rt3 [--wait]` |
| Analyse | Happens inside discovery; results via `GET /api/automation/updates?track=rt3` or the Discovery page | `apm automation updates --track rt3 [--priority CRITICAL] [--status CANDIDATE]` |
| Prepare a working branch | `POST /api/automation/batches`, two approvals, then the worker cherry-picks | `apm automation prepare --track rt3 --component linux --updates 12,15,18` (creates the batch; approvals stay human) |
| Status | `GET /api/automation/tracks/rt3`, or the Tracks and Pipeline pages; `apm automation status` (all tracks, JSON) | `apm automation status --track rt3` (human-readable) |

Design rule for the planned commands: they call `AutomationService` (the same methods as the API),
need the same identity and roles, and **never approve anything**.

## How CLI operations reach state

```mermaid
flowchart LR
  cli["apm command"] --> c1["services/container.py (package workflow)"]
  cli --> c2["automation/service.py (track layer)"]
  c1 --> f[("out/ files")]
  c1 --> g[("git workspaces")]
  c2 --> db[("SQLite state.db")]
  c2 --> w[("worker clones")]
  api["API process"] --> c1 & c2
```

The CLI and the API share files and the database. The track layer's SQLite (WAL, 30 s busy
timeout) and the per-track leases make a CLI worker and an API process safe to run together on
one host. The package workflow's files have no cross-process lock except the mapping store, so
two simultaneous publish runs should be avoided (`publish-upstream-md` is designed to run alone).
