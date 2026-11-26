"""Human approval gates. Nothing here approves anything by itself.

A gate asks: has an authorised person approved this action for this batch?
If the policy does not require approval, yes. Otherwise there must be an
APPROVED request of that type for the batch, decided by someone the track's
owners list allows, who did not ask for it (unless the policy allows that).
A missing decision keeps the batch waiting; a rejection stops it.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from .auth import AuthService, Identity
from .enums import ApprovalState, ApprovalType, NotificationEvent
from .notifications import NotificationService
from .store import StateStore, now
from .tracks import AutomationConfig, Track

DESCRIPTIONS = {
    ApprovalType.UPDATE_SELECTION: "Select these upstream commits for the batch",
    ApprovalType.CHERRY_PICK: "Cherry-pick the selected commits onto the working branch",
    ApprovalType.BUILD: "Trigger the Jenkins/SIT build of the working branch",
    ApprovalType.QA_ACCEPTANCE: "Accept the batch after QA validation",
    ApprovalType.PR_READINESS: "Mark the consolidated pull request ready for owner review",
    ApprovalType.MERGE: "Approve merging the reviewed pull request (a person merges it)",
}


class ApprovalError(RuntimeError):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


class ApprovalEngine:
    def __init__(self, store: StateStore, config: AutomationConfig, auth: AuthService,
                 notifier: NotificationService) -> None:
        self.store = store
        self.config = config
        self.auth = auth
        self.notifier = notifier

    # -- queries -----------------------------------------------------------

    def latest(self, batch_id: int, kind: ApprovalType) -> Optional[Dict]:
        return self.store.one(
            "SELECT * FROM approvals WHERE batch_id = ? AND type = ? ORDER BY id DESC LIMIT 1",
            (batch_id, kind.value),
        )

    def status(self, track: Track, batch_id: int, kind: ApprovalType) -> ApprovalState:
        """APPROVED when not required; otherwise the latest decision's state."""
        if not track.approvals.needs(kind):
            return ApprovalState.APPROVED
        row = self.latest(batch_id, kind)
        if row is None:
            return ApprovalState.PENDING
        return ApprovalState(row["state"])

    def is_approved(self, track: Track, batch_id: int, kind: ApprovalType) -> bool:
        return self.status(track, batch_id, kind) is ApprovalState.APPROVED

    def list(self, state: Optional[str] = None, track_id: Optional[str] = None,
             kind: Optional[str] = None, batch_id: Optional[int] = None,
             limit: int = 200) -> List[Dict]:
        clauses, params = [], []
        for column, value in (("state", state), ("track_id", track_id), ("type", kind),
                              ("batch_id", batch_id)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self.store.all(
            f"SELECT * FROM approvals {where} ORDER BY id DESC LIMIT ?", [*params, limit])

    # -- requests and decisions -------------------------------------------

    def request(self, track: Track, batch_id: Optional[int], kind: ApprovalType,
                requested_by: str, risk: str = "MEDIUM", action: str = "",
                **details) -> Dict:
        """Open a request, or return the PENDING one already open for this gate."""
        with self.store.transaction():
            if batch_id is not None:
                open_row = self.store.one(
                    "SELECT * FROM approvals WHERE batch_id = ? AND type = ? AND state = ?",
                    (batch_id, kind.value, ApprovalState.PENDING.value),
                )
                if open_row:
                    return open_row
            row_id = self.store.insert(
                "approvals", track_id=track.id, batch_id=batch_id, type=kind,
                state=ApprovalState.PENDING, requested_action=action or DESCRIPTIONS[kind],
                risk=risk, requested_by=requested_by, requested_at=now(), details_json=details,
            )
        self.store.audit(requested_by, "approval.requested", track_id=track.id,
                         batch_id=batch_id, subject_type="approval", subject_id=row_id,
                         type=kind.value)
        owners = track.owners.qa if kind is ApprovalType.QA_ACCEPTANCE else track.owners.approvers
        self.notifier.emit(
            NotificationEvent.APPROVAL_REQUIRED, track, batch_id,
            f"[{track.name}] approval needed: {kind.value.replace('_', ' ').lower()}",
            f"{action or DESCRIPTIONS[kind]} (batch {batch_id}, risk {risk}). "
            f"Approvers: {', '.join(owners) or 'none configured'}.",
            key=f"approval-{row_id}",
        )
        return self.store.get("approvals", row_id)

    def decide(self, approval_id: int, identity: Identity, approve: bool,
               comment: str = "", check=None) -> Dict:
        """Record a human decision. `check` may veto an approval (e.g. readiness)."""
        row = self.store.get("approvals", approval_id)
        if row is None:
            raise ApprovalError(f"no approval {approval_id}", 404)
        if row["state"] != ApprovalState.PENDING.value:
            raise ApprovalError(f"approval {approval_id} is already {row['state']}")
        track = self.config.track(row["track_id"])
        kind = ApprovalType(row["type"])
        reason = self.auth.may_approve(identity, track, kind)
        if reason:
            raise ApprovalError(reason, 403)
        if (identity.user == row["requested_by"] and not track.approvals.allow_self_approval):
            raise ApprovalError(
                f"{identity.user} requested this action and may not approve it "
                "(approvals.allow_self_approval is false)", 403)
        if approve and not comment.strip() and kind in (ApprovalType.MERGE,):
            raise ApprovalError("a merge approval needs a comment", 400)
        if approve and check is not None:
            veto = check(row)
            if veto:
                raise ApprovalError(f"cannot approve: {veto}")
        state = ApprovalState.APPROVED if approve else ApprovalState.REJECTED
        with self.store.transaction():
            current = self.store.get("approvals", approval_id)
            if current["state"] != ApprovalState.PENDING.value:
                raise ApprovalError(f"approval {approval_id} is already {current['state']}")
            self.store.update("approvals", approval_id, state=state, decided_by=identity.user,
                              decided_at=now(), comment=comment.strip() or None)
        self.store.audit(identity.user, f"approval.{state.value.lower()}", track_id=track.id,
                         batch_id=row["batch_id"], subject_type="approval",
                         subject_id=approval_id, type=kind.value, comment=comment)
        return self.store.get("approvals", approval_id)

    def withdraw_open(self, batch_id: int, actor: str, reason: str) -> None:
        for row in self.store.all(
            "SELECT * FROM approvals WHERE batch_id = ? AND state = ?",
            (batch_id, ApprovalState.PENDING.value),
        ):
            self.store.update("approvals", row["id"], state=ApprovalState.WITHDRAWN,
                              decided_by=actor, decided_at=now(), comment=reason)
            self.store.audit(actor, "approval.withdrawn", track_id=row["track_id"],
                             batch_id=batch_id, subject_type="approval", subject_id=row["id"],
                             reason=reason)
