#!/usr/bin/env bash
# Run the release-track automation locally, offline, against the sandbox.
#
#   scripts/automation-dev.sh            # API + embedded worker on :8000
#   scripts/automation-dev.sh --reset    # rebuild the sandbox repositories first
#
# Then, in another terminal:  scripts/dev-frontend.sh   (dashboard on :5173)
#
# Everything is local: fixture git repositories under out/automation/sandbox,
# mock Jenkins, mock tests, mock PRs and mock notifications. Identities are
# claimed with X-APM-User (APM_AUTOMATION_AUTH=dev) - never use this mode on a
# shared host.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
PY="${APM_PYTHON:-./.venv/bin/python}"

SANDBOX="${APM_SANDBOX_DIR:-$PWD/out/automation/sandbox}"
RESET=""
[ "${1:-}" = "--reset" ] && RESET="--reset"
"$PY" -m apm automation sandbox --dir "$SANDBOX" $RESET

export APM_AUTOMATION_CONFIG="$SANDBOX/tracks.sandbox.yaml"
export APM_AUTOMATION_DB="$SANDBOX/state.db"
export APM_AUTOMATION_WORKSPACE="$SANDBOX/workspace"
export APM_AUTOMATION_AUTH=dev
export APM_AUTOMATION_EMBEDDED_WORKER=1
# The sandbox never pushes; make sure a stray environment cannot change that.
unset APM_ALLOW_PUSH APM_AUTOMATION_ALLOW_PR_CREATE

exec "$PY" -m uvicorn apm.api.main:app --host "${APM_HOST:-127.0.0.1}" --port "${APM_PORT:-8000}"
