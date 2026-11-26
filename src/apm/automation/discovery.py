"""Upstream monitoring: find what is new for a track, analyse it, remember it.

One discovery run per track reads every component's upstream range (commits
on the upstream branch the protected branch cannot reach), analyses each
commit, and records it once: the (track, component, sha) key means a second
run never creates a second row or a second proposal for the same commit.
History stays: a commit's row keeps its first discovery run and time.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from .analysis import UpdateAnalyzer
from .enums import (
    NotificationEvent, OPEN_UPDATE, Priority, PRIORITY_RANK, RunKind, RunStatus,
    UpdateStatus,
)
from .notifications import NotificationService
from .providers.git import GitProvider
from .store import StateStore, later, now
from .tracks import AutomationConfig, Track

log = logging.getLogger(__name__)


class DiscoveryService:
    def __init__(self, store: StateStore, config: AutomationConfig, git: GitProvider,
                 analyzer: UpdateAnalyzer, notifier: NotificationService) -> None:
        self.store = store
        self.config = config
        self.git = git
        self.analyzer = analyzer
        self.notifier = notifier

    def request(self, track_id: str, actor: str, trigger: str = "manual") -> Dict:
        """Queue a discovery run, or return the one already queued or running."""
        track = self.config.track(track_id)
        existing = self.store.one(
            "SELECT * FROM runs WHERE track_id = ? AND kind = ? AND status IN (?, ?) "
            "ORDER BY id DESC LIMIT 1",
            (track.id, RunKind.DISCOVERY.value, RunStatus.QUEUED.value,
             RunStatus.RUNNING.value),
        )
        if existing:
            return existing
        run_id = self.store.insert(
            "runs", track_id=track.id, kind=RunKind.DISCOVERY, status=RunStatus.QUEUED,
            trigger=trigger, requested_by=actor, created_at=now(),
        )
        self.store.audit(actor, "discovery.requested", track_id=track.id,
                         subject_type="run", subject_id=run_id, trigger=trigger)
        return self.store.get("runs", run_id)

    def due(self, track: Track) -> bool:
        if not (track.enabled and track.monitoring.enabled):
            return False
        row = self.store.get("tracks", track.id)
        if row and row["paused"]:
            return False
        upcoming = row["next_discovery_at"] if row else None
        return not upcoming or upcoming <= now()

    def run(self, run_id: int) -> Dict:
        run = self.store.get("runs", run_id)
        track = self.config.track(run["track_id"])
        self.store.update("runs", run_id, status=RunStatus.RUNNING, started_at=now())
        self.store.log("INFO", f"discovery started for {track.name}", track_id=track.id,
                       run_id=run_id, stage="MONITORING")
        summary: Dict = {"components": {}}
        try:
            for component in track.components:
                summary["components"][component.name] = self._component(
                    track, component.name, run_id)
        except Exception as exc:  # noqa: BLE001 - recorded on the run, not raised
            self.store.update("runs", run_id, status=RunStatus.FAILED, finished_at=now(),
                              error=str(exc)[:2000], summary_json=summary)
            self.store.log("ERROR", f"discovery failed: {exc}", track_id=track.id,
                           run_id=run_id, stage="MONITORING")
            self.notifier.emit(
                NotificationEvent.PIPELINE_FAILED, track, None,
                f"[{track.name}] upstream monitoring failed",
                f"Discovery run {run_id} failed: {exc}", key=f"run-{run_id}",
            )
            self._schedule_next(track)
            return self.store.get("runs", run_id)
        self.store.update("runs", run_id, status=RunStatus.SUCCEEDED, finished_at=now(),
                          summary_json=summary)
        self._schedule_next(track)
        self.store.log("INFO", f"discovery finished for {track.name}", track_id=track.id,
                       run_id=run_id, stage="MONITORING", **_totals(summary))
        return self.store.get("runs", run_id)

    def _schedule_next(self, track: Track) -> None:
        self.store.update(
            "tracks", track.id, last_discovery_at=now(),
            next_discovery_at=later(track.monitoring.interval_minutes * 60),
        )

    def _component(self, track: Track, name: str, run_id: int) -> Dict:
        component = track.component(name)
        found = self.git.discover(track.id, component, track.monitoring.max_commits_per_run)
        start = self.store.scalar(
            "SELECT COALESCE(MAX(position), 0) FROM updates WHERE track_id = ? AND component = ?",
            (track.id, name),
        ) or 0
        seen_patch_ids: Dict[str, str] = {}
        counts = {"read": len(found.commits), "total_missing": found.total,
                  "truncated": found.truncated, "new": 0, "known": 0,
                  "candidates": 0, "duplicates": 0, "critical": 0}
        new_critical: List[Dict] = []
        moment = now()
        for offset, commit in enumerate(found.commits, start=1):
            patch_id = found.patch_ids.get(commit.sha)
            result = self.analyzer.analyze(
                commit, track.update_policy, equivalent=found.equivalent,
                referenced=found.referenced, seen_patch_ids=seen_patch_ids,
                patch_id=patch_id,
            )
            if patch_id:
                seen_patch_ids.setdefault(patch_id, commit.sha)
            inserted = self.store.insert_ignore(
                "updates", track_id=track.id, component=name, sha=commit.sha,
                short_sha=commit.sha[:12], subject=commit.subject, body=commit.body[:20000],
                author=commit.author, authored_at=commit.authored_at,
                repository=found.repository, source_branch=found.upstream_branch,
                position=start + offset, kind=result.kind,
                stable_version=result.stable_version, patch_id=patch_id,
                cves_json=result.cves, fixes_json=result.fixes, cc_stable=result.cc_stable,
                criticality=result.criticality, priority=result.priority,
                evidence_json=result.evidence, relevance=result.relevance,
                relevance_reason=result.relevance_reason,
                duplicate_status=result.duplicate_status, duplicate_of=result.duplicate_of,
                status=result.status, status_reason=result.status_reason,
                files_json=commit.files[:200], discovered_run_id=run_id,
                discovered_at=moment, updated_at=moment,
            )
            if inserted is None:
                counts["known"] += 1
                self._refresh_duplicate(track.id, name, commit.sha, result)
                continue
            counts["new"] += 1
            if result.status is UpdateStatus.CANDIDATE:
                counts["candidates"] += 1
            if result.status is UpdateStatus.DUPLICATE:
                counts["duplicates"] += 1
            if result.priority is Priority.CRITICAL and result.status in OPEN_UPDATE:
                counts["critical"] += 1
                new_critical.append({"sha": commit.sha[:12], "subject": commit.subject,
                                     "cves": result.cves})

        state = self.store.get("tracks", track.id)["state"] or {}
        state.setdefault("components", {})[name] = {
            "upstream_tip": found.upstream_tip, "protected_tip": found.protected_tip,
            "merge_base": found.merge_base, "current_version": found.current_version
            or component.current_version, "target_version": found.target_version
            or component.target_version, "missing_commits": found.total,
            "patch_id_note": found.patch_id_note, "checked_at": moment,
        }
        self.store.update("tracks", track.id, state_json=state)
        if new_critical:
            lines = "\n".join(
                f"- {c['sha']} {c['subject']} ({', '.join(c['cves']) or 'no CVE id'})"
                for c in new_critical[:20])
            self.notifier.emit(
                NotificationEvent.SECURITY_UPDATE_DISCOVERED, track, None,
                f"[{track.name}] {len(new_critical)} new critical upstream fix(es) in {name}",
                f"Discovery run {run_id} found:\n{lines}", key=f"run-{run_id}-{name}",
            )
        return counts

    def _refresh_duplicate(self, track_id: str, component: str, sha: str, result) -> None:
        """A commit seen before that has since landed on the protected branch is
        a duplicate now; nothing else about a known row is rewritten."""
        if result.status is not UpdateStatus.DUPLICATE:
            return
        self.store.execute(
            "UPDATE updates SET status = ?, status_reason = ?, duplicate_status = ?, "
            "duplicate_of = ?, updated_at = ? WHERE track_id = ? AND component = ? "
            "AND sha = ? AND status IN (?, ?, ?)",
            (UpdateStatus.DUPLICATE.value, result.status_reason,
             result.duplicate_status.value, result.duplicate_of, now(), track_id,
             component, sha, *[s.value for s in OPEN_UPDATE]),
        )

    def proposable(self, track: Track, component: str) -> List[Dict]:
        """Candidates for a new batch, most important first, capped."""
        rows = self.store.all(
            "SELECT * FROM updates WHERE track_id = ? AND component = ? AND status = ? "
            "AND batch_id IS NULL ORDER BY position",
            (track.id, component, UpdateStatus.CANDIDATE.value),
        )
        rows.sort(key=lambda r: (PRIORITY_RANK[Priority(r["priority"])], r["position"]))
        chosen = rows[: track.update_policy.max_commits_per_batch]
        # Cherry-pick order is upstream order, whatever the priority.
        return sorted(chosen, key=lambda r: r["position"])


def _totals(summary: Dict) -> Dict:
    totals: Dict[str, int] = {}
    for counts in summary.get("components", {}).values():
        for key, value in counts.items():
            if isinstance(value, bool):
                continue
            totals[key] = totals.get(key, 0) + int(value)
    return totals
