"""The background worker: schedules discovery and advances batches.

Separate from the API: the API records intent (queue a discovery run, an
approval decision, a cancel request) and returns at once; the worker does the
work. Run it as its own process (`apm automation worker`, or the `worker`
service in docker-compose.worker.yml). For local development only, the API
can host it in a thread (APM_AUTOMATION_EMBEDDED_WORKER=1) - still the same
code, still behind the same locks.

Each tick, per enabled track, under a lease lock named `track:<id>` so two
workers never work on the same track at once:
  1. run queued discovery runs, then a scheduled one if it is due;
  2. auto-propose batches where the policy allows (never auto-approve);
  3. advance every open batch until it has nothing more to do right now.
A failure in one track is logged and the next track still runs.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import uuid
from typing import Dict, Optional

from .enums import BatchStatus, CLOSED_BATCH, RunKind, RunStatus
from .store import now

log = logging.getLogger(__name__)

MAX_STEPS_PER_BATCH = 200


class Worker:
    def __init__(self, service, worker_id: Optional[str] = None, lock_ttl: float = 300.0,
                 tick_seconds: float = 5.0) -> None:
        self.service = service
        self.store = service.store
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.lock_ttl = lock_ttl
        self.tick_seconds = tick_seconds
        self._started = False

    def heartbeat(self, state: str = "running") -> None:
        moment = now()
        self.store.execute(
            "INSERT INTO workers (id, host, pid, started_at, heartbeat_at, state) VALUES "
            "(?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET heartbeat_at = excluded.heartbeat_at, "
            "state = excluded.state",
            (self.worker_id, socket.gethostname(), os.getpid(), moment, moment, state))

    def recover(self) -> None:
        """After a crash: discovery runs left RUNNING by a dead worker are
        closed as FAILED (the schedule runs them again). Batches need nothing:
        every stage handler resumes from stored state."""
        for run in self.store.all("SELECT * FROM runs WHERE status = ? AND kind = ?",
                                  (RunStatus.RUNNING.value, RunKind.DISCOVERY.value)):
            holder = self.store.lock_holder(f"track:{run['track_id']}")
            if holder is None:
                self.store.update("runs", run["id"], status=RunStatus.FAILED, finished_at=now(),
                                  error="worker stopped during the run; it will be scheduled again")
                self.store.log("WARNING", f"recovered interrupted discovery run {run['id']}",
                               track_id=run["track_id"], run_id=run["id"])

    def tick(self) -> Dict:
        if not self._started:
            self.recover()
            self._started = True
        self.heartbeat()
        report: Dict = {}
        for track in self.service.config.tracks:
            if not track.enabled:
                continue
            name = f"track:{track.id}"
            if not self.store.acquire_lock(name, self.worker_id, self.lock_ttl):
                report[track.id] = "locked by another worker"
                continue
            try:
                report[track.id] = self._track(track)
            except Exception as exc:  # noqa: BLE001 - isolate tracks from each other
                log.exception("track %s failed", track.id)
                self.store.log("ERROR", f"worker error: {exc}", track_id=track.id)
                report[track.id] = f"error: {exc}"
            finally:
                self.store.release_lock(name, self.worker_id)
        return report

    def _track(self, track) -> Dict:
        done: Dict = {"discovery_runs": 0, "proposed": 0, "steps": 0}
        discovery = self.service.discovery
        queued = self.store.all(
            "SELECT * FROM runs WHERE track_id = ? AND kind = ? AND status = ? ORDER BY id",
            (track.id, RunKind.DISCOVERY.value, RunStatus.QUEUED.value))
        # With git disabled a scheduled run could only fail; a manual request
        # still runs and records why.
        if not queued and self.service.git_enabled and discovery.due(track):
            queued = [discovery.request(track.id, "scheduler", trigger="schedule")]
        for run in queued:
            discovery.run(run["id"])
            done["discovery_runs"] += 1
            self.store.acquire_lock(f"track:{track.id}", self.worker_id, self.lock_ttl)
        paused = (self.store.get("tracks", track.id) or {}).get("paused")
        if not paused:
            done["proposed"] = len(self.service.orchestrator.propose(track))
        open_batches = self.store.all(
            f"SELECT id FROM batches WHERE track_id = ? AND status NOT IN "
            f"({','.join('?' for _ in CLOSED_BATCH)}) ORDER BY id",
            (track.id, *[s.value for s in CLOSED_BATCH]))
        for row in open_batches:
            for _ in range(MAX_STEPS_PER_BATCH):
                if not self.service.orchestrator.advance(row["id"]):
                    break
                done["steps"] += 1
                self.store.acquire_lock(f"track:{track.id}", self.worker_id, self.lock_ttl)
        return done

    def run_forever(self, stop: Optional[threading.Event] = None) -> None:
        stop = stop or threading.Event()
        log.info("automation worker %s started (tick %.1fs)", self.worker_id, self.tick_seconds)
        while not stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop must survive a bad tick
                log.exception("worker tick failed")
            stop.wait(self.tick_seconds)
        self.heartbeat("stopped")


def start_embedded(service, tick_seconds: float = 2.0) -> threading.Event:
    """Development convenience: the worker in a daemon thread of the API."""
    stop = threading.Event()
    worker = Worker(service, tick_seconds=tick_seconds)
    thread = threading.Thread(target=worker.run_forever, args=(stop,), daemon=True,
                              name="apm-automation-worker")
    thread.start()
    return stop
