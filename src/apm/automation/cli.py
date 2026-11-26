"""`apm automation ...`: the worker, the local sandbox, status and token hashes."""

from __future__ import annotations

import getpass
import json
import logging
import os
import sys

from .redact import redact


def add_arguments(sub) -> None:
    p = sub.add_parser("automation", help="release-track update automation (RT3/ST7)")
    commands = p.add_subparsers(dest="automation_command", required=True)

    worker = commands.add_parser("worker", help="run the background worker")
    worker.add_argument("--once", action="store_true", help="run one tick and exit")
    worker.add_argument("--interval", type=float, default=5.0, help="seconds between ticks")
    worker.set_defaults(func=cmd_worker)

    sandbox = commands.add_parser(
        "sandbox", help="build local fixture repositories and a mock-only config")
    sandbox.add_argument("--dir", help="where to build it (default out/automation/sandbox)")
    sandbox.add_argument("--reset", action="store_true", help="delete and rebuild it")
    sandbox.set_defaults(func=cmd_sandbox)

    status = commands.add_parser("status", help="print the overview as JSON")
    status.set_defaults(func=cmd_status)

    check = commands.add_parser("check-config", help="validate the automation config")
    check.set_defaults(func=cmd_check)

    token = commands.add_parser(
        "hash-token", help="read a token on stdin and print its SHA-256 for the tokens file")
    token.set_defaults(func=cmd_hash_token)


def _json_logging() -> None:
    class JsonFormatter(logging.Formatter):
        def format(self, record):
            return json.dumps(redact({
                "ts": self.formatTime(record), "level": record.levelname,
                "logger": record.name, "message": record.getMessage(),
            }))

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def cmd_worker(args) -> int:
    from .service import build_service
    from .worker import Worker

    _json_logging()
    service = build_service()
    worker = Worker(service, tick_seconds=args.interval)
    if args.once:
        print(json.dumps(worker.tick(), indent=2, default=str))
        return 0
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        worker.heartbeat("stopped")
    return 0


def cmd_sandbox(args) -> int:
    from pathlib import Path

    from .sandbox import DEFAULT_DIR, build

    path = build(Path(args.dir) if args.dir else DEFAULT_DIR, reset=args.reset)
    print(f"sandbox config: {path}")
    print("run the API and worker against it:")
    print(f"  export APM_AUTOMATION_CONFIG={path}")
    print(f"  export APM_AUTOMATION_DB={path.parent / 'state.db'}")
    print(f"  export APM_AUTOMATION_WORKSPACE={path.parent / 'workspace'}")
    print("  export APM_AUTOMATION_AUTH=dev   # local only: identities are claimed")
    print("  scripts/automation-dev.sh        # or: apm automation worker")
    return 0


def cmd_status(args) -> int:
    from .service import build_service

    print(json.dumps(build_service().overview(), indent=2, default=str))
    return 0


def cmd_check(args) -> int:
    from .tracks import ConfigError, config_path, load_config

    try:
        config = load_config()
    except ConfigError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {config_path()} ({len(config.tracks)} track(s))")
    for track in config.tracks:
        todo = track.unconfirmed()
        print(f"  {track.id}: {len(track.components)} component(s), "
              f"{len(todo)} unconfirmed value(s)")
        for item in todo:
            print(f"    TODO {item}")
    return 0


def cmd_hash_token(args) -> int:
    from .auth import hash_token

    token = sys.stdin.readline() if not sys.stdin.isatty() else getpass.getpass("token: ")
    if not token.strip():
        print("no token given", file=sys.stderr)
        return 1
    print(hash_token(token))
    return 0
