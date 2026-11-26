"""/api/automation: tracks, updates, batches, approvals, builds, tests, PRs, logs.

Like the rest of the API, routes validate and call the service; no git, build
or network work happens in a request. A POST records intent (queue a run, a
decision, a cancel request) and the worker does the work.

Reads are open, as in v1. Every POST needs an automation identity (X-APM-Token,
or X-APM-User in dev mode) holding the role the action requires.
"""

from __future__ import annotations

import os
import threading
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from ...automation.approvals import ApprovalError
from ...automation.auth import AuthError, Identity
from ...automation.enums import ApprovalState, ApprovalType, Stage
from ...automation.orchestrator import OrchestratorError
from ...automation.service import AutomationService, get_automation
from ...automation.store import StoreError
from ...automation.tracks import ConfigError
from ..automation_schemas import (
    ApprovalOut, BatchOut, CreateApprovalRequest, CreateBatchRequest, DecisionRequest,
    IdentityOut, MergedRequest, OverviewOut, OwnerReviewRequest, QaRequest, ReasonRequest,
    ReviewUpdateRequest, RunOut, UpdateOut,
)
from ..deps import require_write_access

router = APIRouter(prefix="/automation", tags=["automation"])

EMBEDDED_ENV = "APM_AUTOMATION_EMBEDDED_WORKER"
_embedded = {"started": False}
_embedded_lock = threading.Lock()


class AutomationUnavailable(RuntimeError):
    pass


def automation() -> AutomationService:
    try:
        service = get_automation()
    except (ConfigError, StoreError, ValueError) as exc:
        raise AutomationUnavailable(str(exc)) from exc
    if os.environ.get(EMBEDDED_ENV, "") == "1" and not _embedded["started"]:
        with _embedded_lock:
            if not _embedded["started"]:
                from ...automation.worker import start_embedded
                start_embedded(service)
                _embedded["started"] = True
    return service


def identity(http: Request, service: AutomationService = Depends(automation)) -> Identity:
    return service.auth.identify(http.headers)


def actor(http: Request, service: AutomationService = Depends(automation)) -> Identity:
    """The caller of a write. In dev mode a configured APM_API_TOKEN is also
    required, so a dev deployment reachable by others is not wide open."""
    who = service.auth.identify(http.headers)
    if service.auth.mode == "dev":
        require_write_access(http, service.environment)
    if not who.authenticated:
        raise AuthError("this action needs an automation identity: send X-APM-Token "
                        "(or X-APM-User in dev mode)")
    return who


def install(app) -> None:
    def body(code: str, message: str, status: int) -> JSONResponse:
        return JSONResponse(status_code=status,
                            content={"code": code, "message": message, "detail": None})

    async def on_error(request, exc):
        status = getattr(exc, "status", 409)
        # Not v1's AUTH_REQUIRED, which means GitHub refused a token.
        code = {400: "INVALID_REQUEST", 401: "IDENTITY_REQUIRED", 403: "FORBIDDEN",
                404: "NOT_FOUND"}.get(status, "CONFLICT")
        return body(code, str(exc), status)

    async def unavailable(request, exc):
        return body("AUTOMATION_UNAVAILABLE", f"automation is not configured: {exc}", 503)

    for kind in (OrchestratorError, ApprovalError, AuthError):
        app.add_exception_handler(kind, on_error)
    app.add_exception_handler(AutomationUnavailable, unavailable)


# -- identity and configuration -------------------------------------------------

@router.get("/me", response_model=IdentityOut)
def me(who: Identity = Depends(identity)):
    return IdentityOut(user=who.user, roles=[r.value for r in who.roles],
                       authenticated=who.authenticated, mode=who.mode)


@router.get("/identities")
def identities(service: AutomationService = Depends(automation)):
    """Dev mode only: the identities the dashboard may act as. Empty otherwise."""
    return {"mode": service.auth.mode, "identities": service.auth.identities()}


@router.get("/config")
def config(service: AutomationService = Depends(automation)):
    return service.config_view()


@router.get("/worker")
def worker(service: AutomationService = Depends(automation)):
    return service.worker_status()


# -- overview and tracks ---------------------------------------------------------

@router.get("/overview", response_model=OverviewOut)
def overview(service: AutomationService = Depends(automation)):
    return service.overview()


@router.get("/tracks")
def tracks(service: AutomationService = Depends(automation)):
    return service.tracks_view()


@router.get("/tracks/{track_id}")
def track(track_id: str, service: AutomationService = Depends(automation)):
    _known_track(service, track_id)
    return service.track_view(track_id)


@router.get("/tracks/{track_id}/pipeline")
def track_pipeline(track_id: str, service: AutomationService = Depends(automation)):
    _known_track(service, track_id)
    return service.pipeline(track_id=track_id)


@router.post("/tracks/{track_id}/discover", response_model=RunOut, status_code=202)
def discover(track_id: str, service: AutomationService = Depends(automation),
             who: Identity = Depends(actor)):
    """Queue a discovery run; the worker runs it. Returns the queued (or
    already queued/running) run."""
    _known_track(service, track_id)
    return service.request_discovery(track_id, who)


@router.post("/tracks/{track_id}/pause")
def pause(track_id: str, service: AutomationService = Depends(automation),
          who: Identity = Depends(actor)):
    _known_track(service, track_id)
    return service.set_paused(track_id, True, who)


@router.post("/tracks/{track_id}/resume")
def resume(track_id: str, service: AutomationService = Depends(automation),
           who: Identity = Depends(actor)):
    _known_track(service, track_id)
    return service.set_paused(track_id, False, who)


def _known_track(service: AutomationService, track_id: str) -> None:
    try:
        service.config.track(track_id)
    except ConfigError as exc:
        raise OrchestratorError(str(exc), 404) from exc


# -- updates -------------------------------------------------------------------

@router.get("/updates", response_model=List[UpdateOut])
def updates(track: Optional[str] = None, priority: Optional[str] = None,
            cve: Optional[str] = None, repository: Optional[str] = None,
            status: Optional[str] = None, q: Optional[str] = None,
            component: Optional[str] = None, limit: int = 500,
            service: AutomationService = Depends(automation)):
    return service.updates(track=track, priority=priority, cve=cve, repository=repository,
                           status=status, q=q, component=component, limit=min(limit, 2000))


@router.get("/updates/{update_id}", response_model=UpdateOut)
def update(update_id: int, service: AutomationService = Depends(automation)):
    return service.update(update_id)


@router.post("/updates/{update_id}/review", response_model=UpdateOut)
def review_update(update_id: int, request: ReviewUpdateRequest,
                  service: AutomationService = Depends(automation),
                  who: Identity = Depends(actor)):
    return service.review_update(update_id, request.status, request.reason, who)


# -- batches -------------------------------------------------------------------

@router.get("/batches", response_model=List[BatchOut])
def batches(track: Optional[str] = None, status: Optional[str] = None,
            service: AutomationService = Depends(automation)):
    return service.batches(track=track, status=status)


@router.post("/batches", response_model=BatchOut, status_code=201)
def create_batch(request: CreateBatchRequest, service: AutomationService = Depends(automation),
                 who: Identity = Depends(actor),
                 idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    """Select updates into a new batch. The batch waits for UPDATE_SELECTION
    approval; nothing is applied until a person approves."""
    if idempotency_key:
        remembered = service.store.remembered(idempotency_key, "create_batch")
        if remembered:
            return service.store.get("batches", remembered["batch_id"])
    batch = service.create_batch(request.track, request.component, request.update_ids, who,
                                 request.title)
    if idempotency_key:
        service.store.remember(idempotency_key, "create_batch", {"batch_id": batch["id"]})
    return batch


@router.get("/batches/{batch_id}")
def batch(batch_id: int, service: AutomationService = Depends(automation)):
    return service.batch_detail(batch_id)


@router.get("/batches/{batch_id}/pipeline")
def batch_pipeline(batch_id: int, service: AutomationService = Depends(automation)):
    service.batch_detail(batch_id)
    return service.pipeline(batch_id=batch_id)


@router.post("/batches/{batch_id}/cancel", response_model=BatchOut)
def cancel(batch_id: int, request: ReasonRequest,
           service: AutomationService = Depends(automation), who: Identity = Depends(actor)):
    return service.cancel(batch_id, who, request.reason)


@router.post("/batches/{batch_id}/retry", response_model=BatchOut)
def retry(batch_id: int, service: AutomationService = Depends(automation),
          who: Identity = Depends(actor)):
    return service.retry(batch_id, who)


@router.post("/batches/{batch_id}/rollback", response_model=BatchOut)
def rollback(batch_id: int, request: ReasonRequest,
             service: AutomationService = Depends(automation), who: Identity = Depends(actor)):
    return service.rollback(batch_id, who, request.reason)


@router.post("/batches/{batch_id}/skip-conflicts", response_model=BatchOut)
def skip_conflicts(batch_id: int, service: AutomationService = Depends(automation),
                   who: Identity = Depends(actor)):
    return service.skip_conflicts(batch_id, who)


@router.post("/batches/{batch_id}/review", response_model=BatchOut)
def owner_review(batch_id: int, request: OwnerReviewRequest,
                 service: AutomationService = Depends(automation),
                 who: Identity = Depends(actor)):
    return service.record_review(batch_id, who, request.decision, request.comment)


@router.post("/batches/{batch_id}/merged", response_model=BatchOut)
def merged(batch_id: int, request: MergedRequest,
           service: AutomationService = Depends(automation), who: Identity = Depends(actor)):
    """Record that a person merged the PR. APM never merges."""
    return service.record_merged(batch_id, who, request.merge_sha, request.comment)


@router.post("/batches/{batch_id}/qa", response_model=ApprovalOut)
def record_qa(batch_id: int, request: QaRequest,
              service: AutomationService = Depends(automation), who: Identity = Depends(actor)):
    """QA records its result: decides the open QA_ACCEPTANCE request."""
    result = request.result.upper()
    if result not in ("PASSED", "FAILED"):
        raise OrchestratorError("result must be PASSED or FAILED", 400)
    pending = service.approvals.list(state=ApprovalState.PENDING.value, batch_id=batch_id,
                                     kind=ApprovalType.QA_ACCEPTANCE.value)
    if not pending:
        raise OrchestratorError("this batch is not waiting for QA")
    return service.decide(pending[0]["id"], who, result == "PASSED", request.comment)


# -- approvals -------------------------------------------------------------------

@router.get("/approvals", response_model=List[ApprovalOut])
def approvals(state: Optional[str] = None, track: Optional[str] = None,
              type: Optional[str] = None, service: AutomationService = Depends(automation)):
    return service.approvals_view(state=state, track=track, kind=type)


@router.get("/approvals/{approval_id}", response_model=ApprovalOut)
def approval(approval_id: int, service: AutomationService = Depends(automation)):
    row = service.store.get("approvals", approval_id)
    if row is None:
        raise OrchestratorError(f"no approval {approval_id}", 404)
    return row


@router.post("/approvals", response_model=ApprovalOut, status_code=201)
def create_approval(request: CreateApprovalRequest,
                    service: AutomationService = Depends(automation),
                    who: Identity = Depends(actor)):
    return service.create_approval(request.batch_id, request.type, who, request.comment)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
def approve(approval_id: int, request: DecisionRequest,
            service: AutomationService = Depends(automation), who: Identity = Depends(actor)):
    return service.decide(approval_id, who, True, request.comment)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut)
def reject(approval_id: int, request: DecisionRequest,
           service: AutomationService = Depends(automation), who: Identity = Depends(actor)):
    if not request.comment.strip():
        raise OrchestratorError("a rejection needs a comment saying why", 400)
    return service.decide(approval_id, who, False, request.comment)


# -- runs, builds, tests, PRs ---------------------------------------------------------

@router.get("/runs", response_model=List[RunOut])
def runs(track: Optional[str] = None, service: AutomationService = Depends(automation)):
    return service.runs(track=track)


@router.get("/runs/{run_id}", response_model=RunOut)
def run(run_id: int, service: AutomationService = Depends(automation)):
    row = service.store.get("runs", run_id)
    if row is None:
        raise OrchestratorError(f"no run {run_id}", 404)
    return row


@router.get("/builds")
def builds(track: Optional[str] = None, service: AutomationService = Depends(automation)):
    return service.builds_view(track=track)


@router.get("/builds/{build_id}/log")
def build_log(build_id: int, service: AutomationService = Depends(automation)):
    return service.build_log(build_id)


@router.get("/tests/{test_id}")
def test_result(test_id: int, service: AutomationService = Depends(automation)):
    return service.test_detail(test_id)


@router.get("/pull-requests")
def pull_requests(track: Optional[str] = None, service: AutomationService = Depends(automation)):
    return service.pull_requests(track=track)


@router.get("/pull-requests/{pr_id}")
def pull_request(pr_id: int, service: AutomationService = Depends(automation)):
    return service.pull_request(pr_id)


# -- notifications, logs, audit ----------------------------------------------------

@router.get("/notifications")
def notifications(track: Optional[str] = None, service: AutomationService = Depends(automation)):
    return service.notifications(track=track)


@router.get("/logs")
def logs(track: Optional[str] = None, batch_id: Optional[int] = None,
         level: Optional[str] = None, run_id: Optional[int] = None, limit: int = 300,
         service: AutomationService = Depends(automation)):
    return service.logs(track=track, batch_id=batch_id, level=level, run_id=run_id,
                        limit=min(limit, 2000))


@router.get("/audit")
def audit(track: Optional[str] = None, actor_name: Optional[str] = None, limit: int = 300,
          service: AutomationService = Depends(automation)):
    return service.audit(track=track, actor=actor_name, limit=min(limit, 2000))


@router.get("/stages")
def stages():
    """The pipeline's stage names, in order."""
    return [s.value for s in Stage]
