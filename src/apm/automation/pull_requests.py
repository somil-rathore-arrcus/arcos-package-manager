"""Consolidated pull requests: one per batch, never one per commit.

The payload is built from what was recorded - applied commits, parked
conflicts, CVEs, the build, every test stage, QA, the approvals - so the
description can only say what actually happened. The body carries the three
sections Arrcus CI's description check requires (`Problem Description :`,
`Root Cause :`, `Fix Details :`). A Jira id is required by Arrcus CI in the
title; until one is configured the title says TODO and the body says why.

Lifecycle: PREVIEW -> READY (PR readiness approved) -> OPEN (provider created
it, or a person opened it from the compare link) -> IN_REVIEW ->
MERGE_APPROVED -> MERGED (recorded after a person merged). Nothing here merges.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..services.github_service import pull_request_link, repo_slug
from .enums import PickResult, PRStatus, TestStage
from .providers import IntegrationDisabled, IntegrationError
from .providers.pr import PullRequestProvider
from .store import StateStore, now
from .tracks import Track


class PullRequestManager:
    def __init__(self, store: StateStore, provider: PullRequestProvider) -> None:
        self.store = store
        self.provider = provider

    def for_batch(self, batch_id: int) -> Optional[Dict]:
        return self.store.one("SELECT * FROM pull_requests WHERE batch_id = ?", (batch_id,))

    def payload(self, track: Track, batch: Dict) -> Dict:
        component = track.component(batch["component"])
        items = self.store.all(
            "SELECT bi.*, u.sha, u.short_sha, u.subject, u.priority, u.cves_json, u.source_branch "
            "FROM batch_items bi JOIN updates u ON u.id = bi.update_id WHERE bi.batch_id = ? "
            "ORDER BY bi.position", (batch["id"],))
        applied = [i for i in items if i["pick_result"] == PickResult.APPLIED.value]
        parked = [i for i in items if i["pick_result"] == PickResult.CONFLICT.value]
        skipped = [i for i in items if i["pick_result"] in (PickResult.EMPTY.value, "SKIPPED")]
        cves = sorted({c for i in applied for c in (i["cves"] or [])})
        build = self.store.one(
            "SELECT * FROM builds WHERE batch_id = ? ORDER BY attempt DESC LIMIT 1", (batch["id"],))
        attempt = self.store.scalar(
            "SELECT MAX(attempt) FROM test_results WHERE batch_id = ? AND stage != ?",
            (batch["id"], TestStage.QA_VALIDATION.value)) or 0
        tests = self.store.all(
            "SELECT * FROM test_results WHERE batch_id = ? AND attempt = ? AND stage != ? ORDER BY id",
            (batch["id"], attempt, TestStage.QA_VALIDATION.value))
        qa = self.store.one(
            "SELECT * FROM test_results WHERE batch_id = ? AND stage = ? ORDER BY attempt DESC LIMIT 1",
            (batch["id"], TestStage.QA_VALIDATION.value))
        approvals = self.store.all(
            "SELECT * FROM approvals WHERE batch_id = ? ORDER BY id", (batch["id"],))
        state = ((self.store.get("tracks", track.id) or {}).get("state") or {}) \
            .get("components", {}).get(component.name, {})
        current = state.get("current_version") or component.current_version or "unknown"
        jira = _jira(track)
        title = (f"{jira} [{track.name}] {component.name}: {len(applied)} upstream "
                 f"{'fix' if len(applied) == 1 else 'fixes'} from {component.upstream_branch} "
                 f"(batch {batch['number']})")
        if cves:
            title += f" - {len(cves)} CVE{'s' if len(cves) != 1 else ''}"

        lines: List[str] = []
        add = lines.append
        add("Problem Description :")
        add(f"{track.name} ({component.name} {current}) is missing {len(applied)} upstream "
            f"commit(s) from {component.upstream_branch}"
            + (f", including fixes for {', '.join(cves)}." if cves else "."))
        add("")
        add("Root Cause :")
        add(f"{component.protected_branch} has not yet taken these fixes from "
            f"{component.upstream_repository} {component.upstream_branch}. They were found by "
            "APM upstream monitoring and selected under the track's update policy "
            f"({track.update_policy.mode}).")
        add("")
        add("Fix Details :")
        add(f"Cherry-picked (git cherry-pick -x, upstream order) onto `{batch['working_branch']}` "
            f"from `{component.protected_branch}` at `{(batch['base_sha'] or '')[:12]}`.")
        add("")
        add("| # | Upstream commit | Subject | Priority | CVEs |")
        add("|---|---|---|---|---|")
        for index, item in enumerate(applied, 1):
            add(f"| {index} | `{item['short_sha']}` | {_cell(item['subject'])} | {item['priority']} "
                f"| {', '.join(item['cves'] or []) or '-'} |")
        if parked:
            add("")
            add(f"**Not included - cherry-pick conflict ({len(parked)})**, needs an engineer:")
            for item in parked:
                files = ", ".join(item["conflict_files"] or []) or "unknown files"
                add(f"- `{item['short_sha']}` {_cell(item['subject'])} - conflicts in {files}")
        if skipped:
            add("")
            add(f"Already present, skipped ({len(skipped)}): "
                + ", ".join(f"`{i['short_sha']}`" for i in skipped))
        add("")
        add("### Build")
        if build:
            add(f"- {build['provider']} `{build['job']}` #{build['build_number']}: "
                f"**{build['status']}**" + (f" - {build['url']}" if build.get("url") else ""))
        else:
            add("- no build recorded")
        add("")
        add("### Tests")
        if tests:
            add("| Stage | Required | Status | Summary |")
            add("|---|---|---|---|")
            for row in tests:
                add(f"| {row['stage']} | {'yes' if row['required'] else 'no'} | {row['status']} "
                    f"| {_cell(row['summary'] or row['failure_reason'] or '')} |")
        else:
            add("- no test results recorded")
        add("")
        add("### QA")
        add(f"- {qa['status']}: {qa['summary'] or ''}" if qa else "- QA has not recorded a result")
        add("")
        add("### Approvals")
        for row in approvals:
            who = f" by {row['decided_by']}" if row.get("decided_by") else ""
            add(f"- {row['type']}: {row['state']}{who}")
        add("")
        add("### Safety")
        add(f"- `{component.protected_branch}` was not modified by automation.")
        add("- APM never merges. A repository owner merges after the MERGE approval.")
        if jira.startswith("TODO"):
            add("- Arrcus CI requires a Jira id in the title (checker_jira); replace TODO-JIRA "
                "before opening.")
        add(f"- Merging into {component.protected_branch} may trigger Arrcus auto-cherry-pick "
            "(auto_cherry_pick.yml); confirm the downstream branches with the owners.")
        body = "\n".join(lines)
        slug = repo_slug(component.repository)
        compare_url = None
        if slug:
            compare_url, _ = pull_request_link(slug, component.protected_branch,
                                               batch["working_branch"], title, body)
        return {
            "batch_id": batch["id"], "track": track.id, "component": component.name,
            "title": title, "body": body, "base": component.protected_branch,
            "head": batch["working_branch"], "repository": component.repository,
            "commits": [{"sha": i["sha"], "subject": i["subject"], "priority": i["priority"],
                         "cves": i["cves"] or []} for i in applied],
            "conflicts": [{"sha": i["sha"], "subject": i["subject"],
                           "files": i["conflict_files"] or []} for i in parked],
            "cves": cves, "build_status": build["status"] if build else None,
            "tests": [{"stage": r["stage"], "status": r["status"], "required": bool(r["required"])}
                      for r in tests],
            "qa_status": qa["status"] if qa else None, "compare_url": compare_url,
        }

    def preview(self, track: Track, batch: Dict) -> Dict:
        """Create or refresh the PREVIEW record. Never sends anything."""
        payload = self.payload(track, batch)
        existing = self.for_batch(batch["id"])
        values = dict(title=payload["title"], body=payload["body"], base=payload["base"],
                      head=payload["head"], repository=payload["repository"],
                      payload_json=payload, compare_url=payload["compare_url"], updated_at=now())
        if existing:
            if existing["status"] == PRStatus.PREVIEW.value:
                self.store.update("pull_requests", existing["id"], **values)
            return self.for_batch(batch["id"])
        self.store.insert("pull_requests", batch_id=batch["id"], track_id=track.id,
                          provider=self.provider.name, status=PRStatus.PREVIEW,
                          created_at=now(), **values)
        return self.for_batch(batch["id"])

    def mark_ready(self, track: Track, batch: Dict) -> Dict:
        """After PR readiness approval: open it through the provider if one is
        enabled, otherwise leave it READY with its compare link for a person."""
        record = self.preview(track, batch)
        if record["status"] != PRStatus.PREVIEW.value:
            return record
        status, number, url, note = PRStatus.READY, None, None, None
        if self.provider.creates:
            try:
                created = self.provider.create(repo_slug(record["repository"]), {
                    **record["payload"], "batch_id": batch["id"]})
                status, number, url = PRStatus.OPEN, created.number, created.url
            except (IntegrationDisabled, IntegrationError) as exc:
                note = str(exc)
        self.store.update("pull_requests", record["id"], status=status, external_number=number,
                          url=url, updated_at=now())
        if note:
            self.store.log("WARNING", f"pull request not opened automatically: {note}",
                           track_id=track.id, batch_id=batch["id"], stage="PR_PREPARATION")
        return self.for_batch(batch["id"])

    def set_status(self, batch_id: int, status: PRStatus, **values) -> Optional[Dict]:
        record = self.for_batch(batch_id)
        if record:
            self.store.update("pull_requests", record["id"], status=status, updated_at=now(),
                              **values)
        return self.for_batch(batch_id)


def _jira(track: Track) -> str:
    return track.pull_request.jira_key.strip() or "TODO-JIRA"


def _cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")[:160]
