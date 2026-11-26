"""The pipeline end to end on real git: discovery, gates, cherry-pick, build,
tests, QA, PR, review and merge - with every integration on its mock.

The sandbox's upstream and fork repositories are only fetched from; each test
works in its own clone and state database.
"""

from __future__ import annotations

import pytest

from automation_support import (
    OPERATOR, QA, approve, approver, batch_of, drive, git_out, make_service, pending,
    sandbox_config_path, tick, who,
)
from apm.automation import readiness
from apm.automation.approvals import ApprovalError
from apm.automation.enums import (
    ApprovalType, BatchStatus, DuplicateStatus, Role, Stage, StageStatus, TestStage, TestStatus,
    UpdateStatus,
)
from apm.automation.orchestrator import OrchestratorError
from apm.automation.providers.git import ORIGIN_REF
from apm.automation.worker import Worker

__all__ = ["make_service", "sandbox_config_path"]

SELECTION_AND_PICK = [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK]


def subjects(service, track, status=None):
    return {u["subject"]: u for u in service.updates(track=track, status=status)}


def stage(service, batch_id, name):
    return service.orchestrator.stage_row(batch_id, name)


def pending_for(service, kind, batch_id):
    rows = [r for r in pending(service, kind) if r["batch_id"] == batch_id]
    return rows[0] if rows else None


# -- discovery and analysis --------------------------------------------------------

def test_discovery_classifies_each_track_independently(make_service):
    service = make_service()
    tick(service)
    rt3, st7 = subjects(service, "rt3"), subjects(service, "st7")

    tcp = "tcp: fix race in tcp_close() leading to use-after-free"
    assert rt3[tcp]["cves"] == ["CVE-2026-31002"] and rt3[tcp]["priority"] == "CRITICAL"
    # ST7 carries the same diff under another SHA: patch-id finds it.
    assert st7[tcp]["duplicate_status"] == DuplicateStatus.ALREADY_PRESENT.value
    assert st7[tcp]["status"] == UpdateStatus.DUPLICATE.value
    # RT3 names the mm fix in "cherry picked from".
    mm = "mm: fix NULL dereference in do_wp_page()"
    assert rt3[mm]["duplicate_status"] == DuplicateStatus.REFERENCED.value
    assert st7[mm]["status"] == UpdateStatus.SELECTED.value  # catch-up proposed it
    assert rt3["Documentation: bridge: fix typo"]["status"] == UpdateStatus.NOT_RELEVANT.value
    assert rt3["Linux 6.1.57"]["status"] == UpdateStatus.RELEASE_MARKER.value
    assert st7["Linux 6.1.57"]["status"] == UpdateStatus.SELECTED.value
    revert = 'Revert "ipv4: fib: fix CVE-2026-29999 out-of-bounds lookup"'
    assert rt3[revert]["status"] == UpdateStatus.NEEDS_REVIEW.value
    # Already on ST7 (it is based on 6.1.56): never offered to ST7 at all.
    assert "ext4: fix off-by-one in inode bitmap check" in rt3
    assert "ext4: fix off-by-one in inode bitmap check" not in st7

    track = service.track_view("rt3")
    linux = track["components"][0]
    assert (linux["current_version"], linux["target_version"]) == ("6.1.55", "6.1.57")
    assert service.track_view("st7")["components"][0]["current_version"] == "6.1.56"


def test_rediscovery_never_duplicates_updates_or_batches(make_service):
    service = make_service()
    worker = tick(service)
    before = (len(service.updates()), len(service.batches()))
    for track in ("rt3", "st7"):
        service.discovery.request(track, OPERATOR)
    worker.tick()
    assert (len(service.updates()), len(service.batches())) == before
    runs = service.runs()
    assert len(runs) == 4 and all(r["status"] == "SUCCEEDED" for r in runs)
    assert runs[0]["summary"]["components"]["linux"]["known"] > 0


def test_a_queued_discovery_is_returned_instead_of_queueing_another(make_service):
    service = make_service()
    first = service.discovery.request("rt3", OPERATOR)
    assert service.discovery.request("rt3", OPERATOR)["id"] == first["id"]


# -- approvals gate execution ---------------------------------------------------------

def test_nothing_is_written_until_selection_and_cherry_pick_are_approved(make_service, tmp_path):
    service = make_service()
    worker = tick(service, 3)
    batch = batch_of(service, "rt3")
    assert batch["status"] == BatchStatus.WAITING_APPROVAL.value
    assert batch["current_stage"] == Stage.SELECTION_APPROVAL.value
    assert batch["base_sha"] is None, "no branch before approval"
    assert [a["type"] for a in pending(service, track="rt3")] == ["UPDATE_SELECTION"] * 2

    approve(service, [ApprovalType.UPDATE_SELECTION], track="rt3")
    tick(service, 2, worker)
    batch = batch_of(service, "rt3")
    assert batch["current_stage"] == Stage.BRANCH_PREP.value and batch["base_sha"] is None
    assert any(a["type"] == "CHERRY_PICK" for a in pending(service, track="rt3"))


def test_a_rejected_selection_stops_the_batch_and_releases_nothing(make_service):
    service = make_service()
    worker = tick(service, 2)
    batch = batch_of(service, "rt3")
    request = [r for r in pending(service, ApprovalType.UPDATE_SELECTION, "rt3")
               if r["batch_id"] == batch["id"]][0]
    service.decide(request["id"], who(service, approver("rt3")), False, "not this week")
    tick(service, 2, worker)
    batch = service.store.get("batches", batch["id"])
    assert batch["status"] == BatchStatus.REJECTED.value
    assert stage(service, batch["id"], Stage.BRANCH_PREP)["status"] == StageStatus.BLOCKED.value
    rows = service.updates(track="rt3", status=UpdateStatus.REJECTED.value)
    assert rows and all(r["approval_status"] == "REJECTED" for r in rows)


def test_only_the_tracks_own_approvers_may_decide(make_service):
    service = make_service()
    tick(service, 2)
    request = pending(service, ApprovalType.UPDATE_SELECTION, "rt3")[0]
    with pytest.raises(ApprovalError, match="not an approver for RT3"):
        service.decide(request["id"], who(service, approver("st7")), True, "")
    with pytest.raises(ApprovalError, match="approver role"):
        service.decide(request["id"], who(service, OPERATOR), True, "")
    with pytest.raises(ApprovalError, match="authenticated"):
        service.decide(request["id"], service.auth.identify({}), True, "")


def test_the_requester_may_not_approve_their_own_selection(make_service):
    def operators_approve(config):
        config.access.users["rt3-approver@example.invalid"].append(Role.OPERATOR)
        config.track("rt3").update_policy.auto_propose = False

    service = make_service(operators_approve)
    tick(service)
    ids = [u["id"] for u in service.updates(track="rt3", status="CANDIDATE", component="linux")]
    batch = service.create_batch("rt3", "linux", ids[:2], who(service, approver("rt3")))
    tick(service)
    request = pending(service, ApprovalType.UPDATE_SELECTION, "rt3")[0]
    assert request["requested_by"] == approver("rt3") and request["batch_id"] == batch["id"]
    with pytest.raises(ApprovalError, match="may not approve it"):
        service.decide(request["id"], who(service, approver("rt3")), True, "")


def test_an_update_cannot_join_two_batches_or_cross_tracks(make_service):
    def manual(config):
        for track in config.tracks:
            track.update_policy.auto_propose = False

    service = make_service(manual)
    tick(service)
    rt3_ids = [u["id"] for u in service.updates(track="rt3", status="CANDIDATE", component="linux")]
    st7_ids = [u["id"] for u in service.updates(track="st7", status="CANDIDATE")]
    service.create_batch("rt3", "linux", rt3_ids[:1], who(service, OPERATOR))
    with pytest.raises(OrchestratorError, match="already in batch"):
        service.create_batch("rt3", "linux", rt3_ids[:1], who(service, OPERATOR))
    with pytest.raises(OrchestratorError, match="tracks never share a batch"):
        service.create_batch("rt3", "linux", st7_ids[:1], who(service, OPERATOR))


# -- cherry-pick ---------------------------------------------------------------------

def test_cherry_pick_applies_on_a_working_branch_and_parks_the_conflict(make_service, tmp_path,
                                                                     sandbox_config_path):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["current_stage"] not in (
        "SELECTION_APPROVAL", "BRANCH_PREP", "CHERRY_PICK"), SELECTION_AND_PICK)
    batch = batch_of(service, "rt3")
    items = {i["subject"]: i for i in service.batch_detail(batch["id"])["items"]}
    assert items["net: bridge: fix FDB ageing overflow"]["pick_result"] == "CONFLICT"
    assert items["net: bridge: fix FDB ageing overflow"]["conflict_files"] == ["net/bridge/br_fdb.c"]
    assert sum(1 for i in items.values() if i["pick_result"] == "APPLIED") == 4
    pick = stage(service, batch["id"], Stage.CHERRY_PICK)
    assert pick["status"] == StageStatus.PASSED_WITH_WARNINGS.value
    assert any(n["event"] == "cherry_pick_conflict" for n in service.notifications("rt3"))

    clone = tmp_path / "ws" / "rt3" / "linux"
    assert git_out(clone, "rev-parse", "--abbrev-ref", "HEAD") == "apm/rt3/linux/batch-0001"
    log = git_out(clone, "log", "--format=%B", f"{batch['base_sha']}..HEAD")
    assert log.count("(cherry picked from commit") == 4
    # The protected branch is untouched, in the clone and in the "remote".
    assert git_out(clone, "rev-parse", ORIGIN_REF) == batch["base_sha"]
    fork = sandbox_config_path.parent / "repos" / "arrcus-linux.git"
    assert git_out(fork, "rev-parse", "RT3") == batch["base_sha"]
    assert "apm/" not in git_out(fork, "branch", "--list")


def test_stop_on_conflict_blocks_and_skipping_continues(make_service):
    def stop(config):
        config.track("rt3").update_policy.on_conflict = "stop"

    service = make_service(stop)
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["status"] == "BLOCKED",
          SELECTION_AND_PICK)
    batch = batch_of(service, "rt3")
    assert stage(service, batch["id"], Stage.CHERRY_PICK)["status"] == "FAILED"
    assert stage(service, batch["id"], Stage.BUILD)["status"] == "BLOCKED"
    applied_before = [i for i in service.batch_detail(batch["id"])["items"]
                      if i["pick_result"] == "APPLIED"]
    tick(service, 2, worker)
    assert batch_of(service, "rt3")["status"] == "BLOCKED", "waits for a person"

    service.skip_conflicts(batch["id"], who(service, OPERATOR))
    tick(service, 1, worker)
    items = service.batch_detail(batch["id"])["items"]
    assert [i["pick_result"] for i in items].count("SKIPPED") == 1
    assert [i["pick_result"] for i in items].count("APPLIED") == 4
    assert len(applied_before) == 2, "work before the conflict was preserved"
    assert batch_of(service, "rt3")["current_stage"] != Stage.CHERRY_PICK.value


def test_a_crash_mid_cherry_pick_resumes_from_the_last_recorded_commit(make_service, tmp_path):
    service = make_service()
    worker = tick(service)
    batch = batch_of(service, "rt3")
    drive(service, worker, lambda: bool(pending_for(service, ApprovalType.CHERRY_PICK, batch["id"])),
          [ApprovalType.UPDATE_SELECTION])
    approve(service, [ApprovalType.CHERRY_PICK], track="rt3")
    service.orchestrator.advance(batch["id"])  # BRANCH_PREP only, no worker loop
    batch = batch_of(service, "rt3")
    assert batch["current_stage"] == "CHERRY_PICK"
    track = service.config.track("rt3")
    component = track.component("linux")
    items = service.batch_detail(batch["id"])["items"]
    # Simulate a worker that died after git committed the first pick but before
    # the result was stored: the commit exists, the database does not know it.
    service.git.checkout_at("rt3", component, batch["working_branch"], batch["base_sha"])
    service.git.cherry_pick("rt3", component, items[0]["sha"])
    assert git_out(tmp_path / "ws" / "rt3" / "linux", "rev-parse", "HEAD") != batch["base_sha"]

    service.orchestrator.advance(batch["id"])
    log = git_out(tmp_path / "ws" / "rt3" / "linux", "log", "--format=%s",
                  f"{batch['base_sha']}..HEAD")
    assert log.count(items[0]["subject"]) == 1, "re-picked once, not twice"
    assert stage(service, batch["id"], Stage.CHERRY_PICK)["status"] == "PASSED_WITH_WARNINGS"


def test_rollback_resets_only_the_working_branch_and_reruns(make_service, tmp_path):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["current_stage"] == "TESTING"
          or batch_of(service, "rt3")["current_stage"] == "QA", SELECTION_AND_PICK)
    batch = batch_of(service, "rt3")
    rolled = service.rollback(batch["id"], who(service, OPERATOR), "re-run from a fresh base")
    assert rolled["current_stage"] == Stage.BRANCH_PREP.value and rolled["head_sha"] == batch["base_sha"]
    assert all(i["pick_result"] is None for i in service.batch_detail(batch["id"])["items"])
    assert git_out(tmp_path / "ws" / "rt3" / "linux", "rev-parse", "HEAD") == batch["base_sha"]
    # The approved cherry-pick still stands, so the batch runs again by itself.
    tick(service, 2, worker)
    again = service.batch_detail(batch["id"])
    assert sum(1 for i in again["items"] if i["pick_result"] == "APPLIED") == 4
    assert any(a["action"] == "batch.rollback" for a in service.audit(track="rt3"))


# -- build, tests, QA, readiness ---------------------------------------------------------

def test_a_failed_build_blocks_later_stages_until_a_person_retries(make_service):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "st7")["status"] == "FAILED",
          SELECTION_AND_PICK)
    batch = batch_of(service, "st7")
    assert batch["current_stage"] == Stage.BUILD.value
    build = service.builds.latest(batch["id"])
    assert build["status"] == "FAILURE" and build["failure_category"] == "COMPILE_ERROR"
    assert "br_fdb.c" in build["failure_reason"]
    for later in (Stage.TESTING, Stage.QA, Stage.PR_PREPARATION):
        assert stage(service, batch["id"], later)["status"] == "BLOCKED"
    assert any(n["event"] == "build_failed" for n in service.notifications("st7"))
    tick(service, 2, worker)
    assert service.builds.latest(batch["id"])["attempt"] == 1, "no automatic retry of a compile error"

    service.retry(batch["id"], who(service, OPERATOR))
    tick(service, 1, worker)
    assert service.builds.latest(batch["id"])["status"] == "SUCCESS"
    assert service.builds.latest(batch["id"])["attempt"] == 2
    assert stage(service, batch["id"], Stage.BUILD)["attempt"] == 2


def test_infrastructure_failures_are_retried_automatically_once(make_service):
    def flaky(config):
        config.track("rt3").build.mock.outcomes = ["ERROR", "SUCCESS"]

    service = make_service(flaky)
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["current_stage"] in ("TESTING", "QA"),
          SELECTION_AND_PICK)
    builds = service.store.all("SELECT * FROM builds WHERE batch_id = ? ORDER BY attempt",
                               (batch_of(service, "rt3")["id"],))
    assert [b["status"] for b in builds] == ["ERROR", "SUCCESS"]


def test_a_failed_required_test_blocks_readiness(make_service):
    def failing_unit_tests(config):
        for item in config.track("rt3").tests.stages:
            if item.name is TestStage.UNIT_TESTS:
                item.mock_outcome = "FAILED"

    service = make_service(failing_unit_tests)
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["status"] == "FAILED",
          SELECTION_AND_PICK)
    batch = batch_of(service, "rt3")
    rows = {r["stage"]: r["status"] for r in service.tests.rows(batch["id"])}
    assert rows["unit_tests"] == "FAILED"
    assert rows["integration_tests"] == rows["sanity_tests"] == "BLOCKED"
    assert stage(service, batch["id"], Stage.QA)["status"] == "BLOCKED"
    state = readiness.evaluate(service.store, service.config.track("rt3"), batch, service.approvals)
    assert not state.ready and any("unit_tests" in b for b in state.blockers)
    assert not pending(service, ApprovalType.PR_READINESS)
    assert any(n["event"] == "tests_failed" for n in service.notifications("rt3"))


def test_an_optional_failure_warns_without_blocking(make_service):
    service = make_service()
    worker = tick(service)
    # The sandbox's first ST7 build fails on purpose; a person retries it.
    drive(service, worker, lambda: batch_of(service, "st7")["status"] == "FAILED",
          SELECTION_AND_PICK)
    service.retry(batch_of(service, "st7")["id"], who(service, OPERATOR))
    drive(service, worker, lambda: batch_of(service, "st7")["current_stage"] == "QA")
    batch = batch_of(service, "st7")
    assert stage(service, batch["id"], Stage.TESTING)["status"] == "PASSED_WITH_WARNINGS"
    sanity = [r for r in service.tests.rows(batch["id"]) if r["stage"] == "sanity_tests"][0]
    assert sanity["status"] == "FAILED" and not sanity["required"]


def test_qa_is_a_human_decision_and_its_absence_blocks_readiness(make_service):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["status"] == "WAITING_QA",
          SELECTION_AND_PICK)
    batch = batch_of(service, "rt3")
    qa = service.tests.qa_row(batch["id"])
    assert qa["status"] == TestStatus.RUNNING.value and qa["recorded_by"] is None
    tick(service, 3, worker)
    assert batch_of(service, "rt3")["status"] == "WAITING_QA", "never assumed"
    state = readiness.evaluate(service.store, service.config.track("rt3"), batch, service.approvals)
    assert any(b.startswith("QA accepted") for b in state.blockers)

    request = pending_for(service, ApprovalType.QA_ACCEPTANCE, batch["id"])
    with pytest.raises(ApprovalError, match="qa role"):
        service.decide(request["id"], who(service, approver("rt3")), True, "")
    service.decide(request["id"], who(service, QA), False, "boot test hangs on the SA target")
    tick(service, 1, worker)
    batch = batch_of(service, "rt3")
    assert batch["status"] == "FAILED" and batch["current_stage"] == "QA"
    assert service.tests.qa_row(batch["id"])["failure_reason"] == "boot test hangs on the SA target"


# -- PR, review, merge --------------------------------------------------------------------

def run_to_review(service, worker, track="rt3"):
    drive(service, worker, lambda: batch_of(service, track)["status"] in (
        "READY_FOR_REVIEW", "IN_REVIEW"),
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK, ApprovalType.QA_ACCEPTANCE,
           ApprovalType.PR_READINESS])
    return batch_of(service, track)


def test_the_consolidated_pr_reports_what_actually_happened(make_service):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: bool(pending(service, ApprovalType.PR_READINESS, "rt3")),
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK, ApprovalType.QA_ACCEPTANCE])
    batch = batch_of(service, "rt3")
    record = service.prs.for_batch(batch["id"])
    assert record["status"] == "PREVIEW", "nothing is sent before PR readiness approval"
    body = record["body"]
    for section in ("Problem Description :", "Root Cause :", "Fix Details :"):
        assert section in body
    assert "CVE-2026-31001" in body and "CVE-2026-31002" in body
    assert "net: bridge: fix FDB ageing overflow" in body and "conflicts in net/bridge/br_fdb.c" in body
    assert "**SUCCESS**" in body and "| unit_tests | yes | PASSED |" in body
    assert "QA accepted by qa@example.invalid" in body
    assert record["title"].startswith("ANPN-0000 [RT3] linux: 4 upstream fixes")
    assert record["payload"]["cves"] == ["CVE-2026-31001", "CVE-2026-31002"]
    assert record["base"] == "RT3" and record["head"] == "apm/rt3/linux/batch-0001"


def test_pr_readiness_cannot_be_approved_once_a_result_regresses(make_service):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: bool(pending(service, ApprovalType.PR_READINESS, "rt3")),
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK, ApprovalType.QA_ACCEPTANCE])
    batch = batch_of(service, "rt3")
    drive(service, worker, lambda: bool(pending_for(service, ApprovalType.PR_READINESS, batch["id"])),
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK, ApprovalType.QA_ACCEPTANCE])
    service.store.execute("UPDATE builds SET status = 'FAILURE' WHERE batch_id = ?", (batch["id"],))
    request = pending_for(service, ApprovalType.PR_READINESS, batch["id"])
    with pytest.raises(ApprovalError, match="build succeeded"):
        service.decide(request["id"], who(service, approver("rt3")), True, "ship it")


def test_merge_is_approved_by_a_human_and_never_performed_by_apm(make_service, sandbox_config_path):
    service = make_service()
    worker = tick(service)
    batch = run_to_review(service, worker)
    assert service.prs.for_batch(batch["id"])["status"] in ("OPEN", "IN_REVIEW")
    assert service.prs.for_batch(batch["id"])["external_number"] == f"MOCK-{batch['id']}"
    with pytest.raises(OrchestratorError, match="not an owner"):
        service.record_review(batch["id"], who(service, approver("st7")), "APPROVED", "")
    service.record_review(batch["id"], who(service, approver("rt3")), "APPROVED", "reviewed")
    tick(service, 1, worker)
    request = pending_for(service, ApprovalType.MERGE, batch["id"])
    assert request
    with pytest.raises(OrchestratorError, match="not been approved"):
        service.record_merged(batch["id"], who(service, approver("rt3")), "", "")
    with pytest.raises(ApprovalError, match="needs a comment"):
        service.decide(request["id"], who(service, approver("rt3")), True, "")
    service.decide(request["id"], who(service, approver("rt3")), True, "merge after CI")
    tick(service, 3, worker)
    batch = batch_of(service, "rt3")
    assert batch["status"] == BatchStatus.MERGE_APPROVED.value, "approved, not merged"
    fork = sandbox_config_path.parent / "repos" / "arrcus-linux.git"
    assert git_out(fork, "rev-parse", "RT3") == batch["base_sha"]

    service.record_merged(batch["id"], who(service, approver("rt3")), "f" * 40, "merged on GitHub")
    batch = batch_of(service, "rt3")
    assert batch["status"] == BatchStatus.MERGED.value
    assert service.prs.for_batch(batch["id"])["status"] == "MERGED"
    merged = service.updates(track="rt3", status=UpdateStatus.MERGED.value)
    assert len(merged) == 4


def test_cancel_stops_the_build_withdraws_approvals_and_frees_the_updates(make_service):
    def slow(config):
        config.track("rt3").build.mock.duration_seconds = 3600

    service = make_service(slow)
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "rt3")["current_stage"] == "BUILD",
          SELECTION_AND_PICK)
    batch = batch_of(service, "rt3")
    assert service.builds.latest(batch["id"])["status"] in ("QUEUED", "RUNNING")
    service.cancel(batch["id"], who(service, OPERATOR), "superseded")
    tick(service, 1, worker)
    batch = service.store.get("batches", batch["id"])
    assert batch["status"] == BatchStatus.CANCELLED.value
    assert service.builds.latest(batch["id"])["status"] == "ABORTED"
    assert stage(service, batch["id"], Stage.BUILD)["status"] == "CANCELLED"
    freed = [u for u in service.updates(track="rt3", component="linux")
             if u["subject"] == "tcp: fix race in tcp_close() leading to use-after-free"][0]
    assert freed["status"] == UpdateStatus.CANDIDATE.value and freed["batch_id"] is None


# -- worker ------------------------------------------------------------------------------

def test_two_workers_never_work_the_same_track_at_once(make_service):
    service = make_service()
    first, second = Worker(service, worker_id="w1"), Worker(service, worker_id="w2")
    assert service.store.acquire_lock("track:rt3", "w1", 300)
    report = second.tick()
    assert report["rt3"] == "locked by another worker"
    assert isinstance(report["st7"], dict)
    service.store.release_lock("track:rt3", "w1")
    assert isinstance(first.tick()["rt3"], dict)


def test_extra_ticks_while_waiting_change_nothing(make_service):
    service = make_service()
    worker = tick(service, 2)
    snapshot = (service.store.scalar("SELECT COUNT(*) FROM approvals"),
                service.store.scalar("SELECT COUNT(*) FROM stage_runs"),
                service.store.scalar("SELECT COUNT(*) FROM notifications"))
    tick(service, 5, worker)
    assert snapshot == (service.store.scalar("SELECT COUNT(*) FROM approvals"),
                        service.store.scalar("SELECT COUNT(*) FROM stage_runs"),
                        service.store.scalar("SELECT COUNT(*) FROM notifications"))


def test_a_disabled_git_integration_fails_clearly_and_is_not_scheduled(make_service):
    from apm.automation.providers.git import DisabledGitProvider

    service = make_service(git=DisabledGitProvider())
    assert Worker(service).tick()["rt3"]["discovery_runs"] == 0
    run = service.discovery.request("rt3", OPERATOR)
    tick(service)
    run = service.store.get("runs", run["id"])
    assert run["status"] == "FAILED" and "git integration is disabled" in run["error"]
