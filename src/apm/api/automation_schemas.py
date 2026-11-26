"""Request and response bodies for /api/automation.

Requests are strict (unknown fields refused). Responses document the fields
the dashboard relies on and allow the rest, because they are read straight
from the state store.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..automation.enums import ApprovalType


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateBatchRequest(Request):
    track: str
    component: str
    update_ids: List[int] = Field(min_length=1)
    title: Optional[str] = None


class ReviewUpdateRequest(Request):
    status: str = Field(description="CANDIDATE, NOT_RELEVANT, NEEDS_REVIEW or DISCOVERED")
    reason: str


class DecisionRequest(Request):
    comment: str = ""


class CreateApprovalRequest(Request):
    batch_id: int
    type: ApprovalType
    comment: str = ""


class ReasonRequest(Request):
    reason: str = ""


class OwnerReviewRequest(Request):
    decision: str = Field(description="APPROVED or CHANGES_REQUESTED")
    comment: str = ""


class MergedRequest(Request):
    merge_sha: str = ""
    comment: str = ""


class QaRequest(Request):
    result: str = Field(description="PASSED or FAILED")
    comment: str = ""


class Response(BaseModel):
    model_config = ConfigDict(extra="allow")


class UpdateOut(Response):
    id: int
    track_id: str
    component: str
    sha: str
    short_sha: str
    subject: str
    repository: str
    source_branch: str
    cves: List[str] = []
    priority: str
    duplicate_status: str
    status: str
    approval_status: str
    batch_id: Optional[int] = None


class BatchOut(Response):
    id: int
    track_id: str
    component: str
    number: int
    title: str
    status: str
    current_stage: str
    working_branch: str
    protected_branch: str


class ApprovalOut(Response):
    id: int
    track_id: str
    batch_id: Optional[int] = None
    type: str
    state: str
    requested_action: str
    risk: str
    requested_by: str
    requested_at: str
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None
    comment: Optional[str] = None


class RunOut(Response):
    id: int
    track_id: str
    kind: str
    status: str
    trigger: str
    created_at: str


class IdentityOut(Response):
    user: str
    roles: List[str]
    authenticated: bool
    mode: str


class OverviewOut(Response):
    total_runs: int
    updates_discovered: int
    security_pending: int
    approvals_pending: int
    qa_pending: int
    prs_ready: int
    pipeline_health: str
    tracks: List[Dict]
