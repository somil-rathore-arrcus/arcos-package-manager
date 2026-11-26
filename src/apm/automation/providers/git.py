"""The git provider: discovery ranges, patch-ids and cherry-picks on a clone.

Built on v1's GitWorkspace, so fetching, log parsing, patch-id and
cherry-pick behave exactly as they do for package comparisons. What this adds
is the track discipline:

  * the protected branch is only ever fetched, into refs/apm/origin, and is
    never a local branch, never checked out by name and never pushed;
  * the only branches created or pushed are under apm/ (WORKING_PREFIX);
  * pushing needs the config flag AND this machine's APM_ALLOW_PUSH, and is
    never forced.
"""

from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

from ...gitio.transport import LocalGit
from ...gitio.workspace import GitWorkspace, GitWorkspaceError
from ...services.patch_id_service import PatchIdService
from ..enums import PickResult
from ..tracks import Component, is_working_branch
from . import IntegrationDisabled

log = logging.getLogger(__name__)

ORIGIN = "origin"
UPSTREAM = "upstream"
ORIGIN_REF = f"refs/apm/{ORIGIN}"
UPSTREAM_REF = f"refs/apm/{UPSTREAM}"

_SEP = "\x1e"
_FIELD = "\x1f"
# Kernel stable backports name their mainline commit; ARCoS cherry-picks name theirs.
REFERENCE = re.compile(
    r"(?:^commit ([0-9a-f]{40}) upstream\.?$|\(cherry picked from commit ([0-9a-f]{7,40})\)"
    r"|^\[ Upstream commit ([0-9a-f]{7,40}) \]$)",
    re.MULTILINE,
)


@dataclass
class Commit:
    sha: str
    subject: str
    body: str = ""
    author: str = ""
    authored_at: str = ""
    files: List[str] = field(default_factory=list)

    @property
    def mainline_sha(self) -> Optional[str]:
        match = re.search(r"^commit ([0-9a-f]{40}) upstream\.?$", self.body, re.MULTILINE)
        return match.group(1) if match else None


@dataclass
class DiscoveryRange:
    repository: str
    upstream_branch: str
    protected_branch: str
    upstream_tip: str
    protected_tip: str
    merge_base: Optional[str]
    total: int
    commits: List[Commit]
    truncated: bool
    # upstream sha -> protected sha carrying the same diff (patch-id).
    equivalent: Dict[str, str] = field(default_factory=dict)
    patch_ids: Dict[str, str] = field(default_factory=dict)
    patch_id_note: Optional[str] = None
    # Every sha the protected branch's messages say it already carries.
    referenced: Set[str] = field(default_factory=set)
    current_version: str = ""
    target_version: str = ""


@dataclass
class PickOutcome:
    result: PickResult
    sha: Optional[str] = None
    conflict_files: List[str] = field(default_factory=list)
    message: str = ""


class GitProvider:
    """Interface. `DisabledGitProvider` and `LocalGitProvider` implement it."""

    name = "abstract"

    def discover(self, track_id: str, component: Component, limit: int) -> DiscoveryRange:
        raise NotImplementedError

    def create_working_branch(self, track_id: str, component: Component,
                              branch: str) -> str:
        raise NotImplementedError

    def checkout_at(self, track_id: str, component: Component, branch: str,
                    sha: str) -> None:
        raise NotImplementedError

    def cherry_pick(self, track_id: str, component: Component, sha: str) -> PickOutcome:
        raise NotImplementedError

    def head(self, track_id: str, component: Component) -> str:
        raise NotImplementedError

    def protected_tip(self, track_id: str, component: Component, refresh: bool = True) -> str:
        raise NotImplementedError

    def read_version(self, track_id: str, component: Component, rev: str) -> str:
        raise NotImplementedError

    def push(self, track_id: str, component: Component, branch: str, sha: str) -> str:
        raise NotImplementedError


class DisabledGitProvider(GitProvider):
    name = "disabled"

    def _refuse(self, *args, **kwargs):
        raise IntegrationDisabled(
            "git integration is disabled (integrations.git.mode: disabled). "
            "Use the local sandbox (apm automation sandbox) or enable it once "
            "repository access is confirmed."
        )

    discover = create_working_branch = checkout_at = cherry_pick = _refuse
    head = protected_tip = read_version = push = _refuse


class LocalGitProvider(GitProvider):
    name = "local"

    def __init__(self, root: Path, allow_push: bool = False, timeout: int = 120,
                 long_timeout: int = 1800, committer_name: str = "ARCoS Package Manager",
                 committer_email: str = "arcos-package-manager@localhost",
                 patch_ids: Optional[PatchIdService] = None) -> None:
        self.root = Path(root)
        self.allow_push = allow_push
        self.transport = LocalGit(timeout=timeout)
        self.timeout = timeout
        self.long_timeout = long_timeout
        self.committer_name = committer_name
        self.committer_email = committer_email
        self.patch_id_service = patch_ids or PatchIdService(limit=5000, max_total_commits=20000)

    # -- plumbing ----------------------------------------------------------

    def workspace(self, track_id: str, component: Component) -> GitWorkspace:
        path = self.root / track_id / component.name
        ws = GitWorkspace(
            self.transport, str(path), timeout=self.timeout,
            long_timeout=self.long_timeout, committer_name=self.committer_name,
            committer_email=self.committer_email, allow_push=self.allow_push,
        )
        ws.ensure()
        return ws

    def _fetch(self, ws: GitWorkspace, component: Component) -> None:
        for name, url, ref in ((ORIGIN, component.repository, component.protected_branch),
                               (UPSTREAM, component.upstream_repository,
                                component.upstream_branch)):
            result = ws.fetch(name, url, _qualified(ref), blobless=False)
            if not result.ok:
                raise GitWorkspaceError(f"could not fetch {ref} from {url}", result.stderr)

    # -- discovery ---------------------------------------------------------

    def discover(self, track_id: str, component: Component, limit: int) -> DiscoveryRange:
        ws = self.workspace(track_id, component)
        self._fetch(ws, component)
        upstream_tip = ws.rev_parse(UPSTREAM_REF)
        protected_tip = ws.rev_parse(ORIGIN_REF)
        merge_base = ws.merge_base(UPSTREAM_REF, ORIGIN_REF)
        missing = f"{UPSTREAM_REF} ^{ORIGIN_REF}"
        total = ws.count(missing, no_merges=True)
        commits = self._commits(ws, missing, limit)
        result = DiscoveryRange(
            repository=component.upstream_repository,
            upstream_branch=component.upstream_branch,
            protected_branch=component.protected_branch,
            upstream_tip=upstream_tip, protected_tip=protected_tip,
            merge_base=merge_base, total=total, commits=commits,
            truncated=total > len(commits),
        )
        # Reuse v1's patch-id matching: same diff on the protected branch means
        # the change is already there under another SHA.
        equivalence = self.patch_id_service.compare(
            ws, missing, f"{ORIGIN_REF} ^{UPSTREAM_REF}", total_commits=total,
        )
        result.equivalent = dict(equivalence.equivalent)
        result.patch_ids = dict(equivalence.upstream_patch_ids)
        if not equivalence.available:
            result.patch_id_note = equivalence.reason
        result.referenced = self._references(ws, f"{ORIGIN_REF} ^{UPSTREAM_REF}")
        result.current_version = self._version(ws, ORIGIN_REF, component)
        result.target_version = self._version(ws, UPSTREAM_REF, component)
        return result

    def _commits(self, ws: GitWorkspace, rev_range: str, limit: int) -> List[Commit]:
        # Oldest first and capped from the oldest end: the next run continues
        # where this one stopped.
        fmt = _SEP + _FIELD.join(["%H", "%an <%ae>", "%aI", "%s", "%b"]) + _FIELD
        result = ws.shell(
            f"git log --reverse --no-merges --name-only "
            f"--format={shlex.quote(fmt)} {rev_range}",
            timeout=self.long_timeout,
        )
        if not result.ok:
            raise GitWorkspaceError("git log failed", result.stderr.strip())
        commits = []
        for chunk in result.stdout.split(_SEP):
            if not chunk.strip():
                continue
            parts = chunk.split(_FIELD)
            if len(parts) < 6:
                continue
            sha, author, when, subject, body, names = parts[:6]
            commits.append(Commit(
                sha=sha.strip(), author=author.strip(), authored_at=when.strip(),
                subject=subject.strip(), body=body.strip(),
                files=[n.strip() for n in names.splitlines() if n.strip()],
            ))
            if len(commits) >= limit:
                break
        return commits

    def _references(self, ws: GitWorkspace, rev_range: str) -> Set[str]:
        result = ws.shell(f"git log --format=%B {rev_range}", timeout=self.long_timeout)
        found = set()
        for match in REFERENCE.finditer(result.stdout if result.ok else ""):
            found.update(g for g in match.groups() if g)
        return found

    def _version(self, ws: GitWorkspace, rev: str, component: Component) -> str:
        if component.kind != "kernel":
            text = ws.read_file("debian/changelog", rev) or ""
            match = re.match(r"^\S+ \(([^)]+)\)", text)
            return match.group(1) if match else ""
        makefile = ws.read_file("Makefile", rev) or ""
        values = dict(re.findall(r"^(VERSION|PATCHLEVEL|SUBLEVEL)\s*=\s*(\d+)", makefile,
                                 re.MULTILINE))
        if {"VERSION", "PATCHLEVEL", "SUBLEVEL"} <= set(values):
            return f"{values['VERSION']}.{values['PATCHLEVEL']}.{values['SUBLEVEL']}"
        return ""

    def read_version(self, track_id: str, component: Component, rev: str) -> str:
        return self._version(self.workspace(track_id, component), rev, component)

    # -- working branches --------------------------------------------------

    def protected_tip(self, track_id: str, component: Component, refresh: bool = True) -> str:
        ws = self.workspace(track_id, component)
        if refresh:
            result = ws.fetch(ORIGIN, component.repository,
                              _qualified(component.protected_branch), blobless=False)
            if not result.ok:
                raise GitWorkspaceError("could not fetch the protected branch", result.stderr)
        return ws.rev_parse(ORIGIN_REF)

    def create_working_branch(self, track_id: str, component: Component,
                              branch: str) -> str:
        """Create `branch` at the protected branch's current tip; return that tip."""
        _require_working(branch, component)
        ws = self.workspace(track_id, component)
        self._fetch(ws, component)
        base = ws.rev_parse(ORIGIN_REF)
        ws.checkout_new_branch(branch, base)
        return base

    def checkout_at(self, track_id: str, component: Component, branch: str,
                    sha: str) -> None:
        """Put `branch` at `sha` with a clean tree: recovery after a crash or a
        rollback. Only ever an apm/ branch."""
        _require_working(branch, component)
        ws = self.workspace(track_id, component)
        ws.cherry_pick_abort()
        ws.shell("git reset -q --hard && git clean -qfd")
        ws.checkout_new_branch(branch, sha)

    def cherry_pick(self, track_id: str, component: Component, sha: str) -> PickOutcome:
        ws = self.workspace(track_id, component)
        current = ws.shell("git symbolic-ref -q --short HEAD").stdout.strip()
        _require_working(current, component)
        result = ws.cherry_pick(sha)
        if result.ok:
            return PickOutcome(PickResult.APPLIED, sha=ws.rev_parse("HEAD"))
        conflicts = ws.conflicted_paths()
        output = (result.stdout + "\n" + result.stderr).strip()
        if conflicts:
            ws.cherry_pick_abort()
            return PickOutcome(PickResult.CONFLICT, conflict_files=conflicts,
                               message=_tail(output))
        if "empty" in output.lower() or "nothing to commit" in output.lower():
            ws.cherry_pick_abort()
            ws.shell("git reset -q --hard")
            return PickOutcome(PickResult.EMPTY, message="the change is already in the branch")
        ws.cherry_pick_abort()
        return PickOutcome(PickResult.ERROR, message=_tail(output))

    def head(self, track_id: str, component: Component) -> str:
        return self.workspace(track_id, component).rev_parse("HEAD")

    def push(self, track_id: str, component: Component, branch: str, sha: str) -> str:
        _require_working(branch, component)
        if not self.allow_push:
            raise IntegrationDisabled(
                "pushing is disabled (integrations.git.push and APM_ALLOW_PUSH)")
        ws = self.workspace(track_id, component)
        result = ws.push_commit(component.repository, sha, branch)
        if not result.ok:
            raise GitWorkspaceError(f"push of {branch} failed", result.stderr)
        return sha


def _qualified(branch: str) -> str:
    """refs/heads/<branch>. A short source in `+RT3:refs/apm/origin` is not
    matched against the remote's refs when pruning, so on a host with
    fetch.prune=true every second fetch deleted the destination ref."""
    return branch if branch.startswith("refs/") else f"refs/heads/{branch}"


def _require_working(branch: str, component: Component) -> None:
    if not branch or not is_working_branch(branch) or branch == component.protected_branch:
        raise GitWorkspaceError(
            f"refusing to write {branch!r}: automation only writes apm/ working "
            f"branches, never the protected branch {component.protected_branch!r}"
        )


def _tail(text: str, lines: int = 12) -> str:
    return "\n".join(text.splitlines()[-lines:])
