"""The states the automation records and the dashboard renders.

Strings, not integers, so the database, the API and the logs all read the same
word. Adding a value is safe; renaming one is a migration.
"""

from __future__ import annotations

from enum import Enum


class Stage(str, Enum):
    """The pipeline, in order. A batch moves left to right and never skips a
    stage silently: a stage that does not apply is recorded as SKIPPED."""

    MONITORING = "MONITORING"
    ANALYSIS = "ANALYSIS"
    SELECTION_APPROVAL = "SELECTION_APPROVAL"
    BRANCH_PREP = "BRANCH_PREP"
    CHERRY_PICK = "CHERRY_PICK"
    BUILD = "BUILD"
    TESTING = "TESTING"
    QA = "QA"
    PR_PREPARATION = "PR_PREPARATION"
    OWNER_REVIEW = "OWNER_REVIEW"
    MERGE = "MERGE"


BATCH_STAGES = [
    Stage.SELECTION_APPROVAL, Stage.BRANCH_PREP, Stage.CHERRY_PICK, Stage.BUILD,
    Stage.TESTING, Stage.QA, Stage.PR_PREPARATION, Stage.OWNER_REVIEW,
    Stage.MERGE,
]


class StageStatus(str, Enum):
    PENDING = "PENDING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    RUNNING = "RUNNING"
    PASSED = "PASSED"
    # Finished, but with something a person must read (conflicts parked).
    PASSED_WITH_WARNINGS = "PASSED_WITH_WARNINGS"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    # Cannot start because an earlier required stage failed or was rejected.
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


TERMINAL_STAGE = {
    StageStatus.PASSED, StageStatus.PASSED_WITH_WARNINGS, StageStatus.FAILED,
    StageStatus.SKIPPED, StageStatus.BLOCKED, StageStatus.CANCELLED,
}
GOOD_STAGE = {StageStatus.PASSED, StageStatus.PASSED_WITH_WARNINGS, StageStatus.SKIPPED}


class BatchStatus(str, Enum):
    WAITING_APPROVAL = "WAITING_APPROVAL"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_QA = "WAITING_QA"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    IN_REVIEW = "IN_REVIEW"
    MERGE_APPROVED = "MERGE_APPROVED"
    MERGED = "MERGED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


CLOSED_BATCH = {BatchStatus.MERGED, BatchStatus.REJECTED, BatchStatus.CANCELLED}


class UpdateStatus(str, Enum):
    """Where one discovered upstream commit stands for one track."""

    DISCOVERED = "DISCOVERED"
    CANDIDATE = "CANDIDATE"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    NOT_RELEVANT = "NOT_RELEVANT"
    DUPLICATE = "DUPLICATE"
    # A stable release marker ("Linux 6.1.57"): sets the target version and is
    # never cherry-picked on its own.
    RELEASE_MARKER = "RELEASE_MARKER"
    SELECTED = "SELECTED"
    APPLIED = "APPLIED"
    CONFLICT = "CONFLICT"
    SKIPPED = "SKIPPED"
    REJECTED = "REJECTED"
    MERGED = "MERGED"


OPEN_UPDATE = {UpdateStatus.CANDIDATE, UpdateStatus.NEEDS_REVIEW, UpdateStatus.DISCOVERED}


class Priority(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    REVIEW = "REVIEW"


PRIORITY_RANK = {
    Priority.CRITICAL: 0, Priority.HIGH: 1, Priority.REVIEW: 2,
    Priority.MEDIUM: 3, Priority.LOW: 4,
}


class DuplicateStatus(str, Enum):
    UNIQUE = "UNIQUE"
    # Same diff (patch-id) already on the protected branch.
    ALREADY_PRESENT = "ALREADY_PRESENT"
    # A commit on the protected branch names this one ("commit X upstream",
    # "cherry picked from commit X").
    REFERENCED = "REFERENCED"
    # Same diff as another update discovered in this run.
    DUPLICATE_OF_UPDATE = "DUPLICATE_OF_UPDATE"
    UNKNOWN = "UNKNOWN"


class ApprovalType(str, Enum):
    UPDATE_SELECTION = "UPDATE_SELECTION"
    CHERRY_PICK = "CHERRY_PICK"
    BUILD = "BUILD"
    QA_ACCEPTANCE = "QA_ACCEPTANCE"
    PR_READINESS = "PR_READINESS"
    MERGE = "MERGE"


class ApprovalState(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    # The batch closed (cancelled, superseded) before anyone decided.
    WITHDRAWN = "WITHDRAWN"


class RunKind(str, Enum):
    DISCOVERY = "DISCOVERY"
    BATCH = "BATCH"


class RunStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PickResult(str, Enum):
    APPLIED = "APPLIED"
    CONFLICT = "CONFLICT"
    # The change is already in the branch: cherry-pick produced nothing.
    EMPTY = "EMPTY"
    ERROR = "ERROR"


class BuildStatus(str, Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    ABORTED = "ABORTED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"


FINISHED_BUILD = {
    BuildStatus.SUCCESS, BuildStatus.FAILURE, BuildStatus.ABORTED,
    BuildStatus.TIMEOUT, BuildStatus.ERROR,
}


class TestStatus(str, Enum):
    __test__ = False  # not a pytest class

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    BLOCKED = "BLOCKED"


class TestStage(str, Enum):
    __test__ = False

    BUILD_VALIDATION = "build_validation"
    PACKAGE_VALIDATION = "package_validation"
    KERNEL_VALIDATION = "kernel_validation"
    UNIT_TESTS = "unit_tests"
    INTEGRATION_TESTS = "integration_tests"
    SANITY_TESTS = "sanity_tests"
    QA_VALIDATION = "qa_validation"


class PRStatus(str, Enum):
    # A payload exists; nothing has been sent anywhere.
    PREVIEW = "PREVIEW"
    # PR readiness approved; waiting for a person (or an enabled provider) to open it.
    READY = "READY"
    OPEN = "OPEN"
    IN_REVIEW = "IN_REVIEW"
    MERGE_APPROVED = "MERGE_APPROVED"
    MERGED = "MERGED"
    CLOSED = "CLOSED"


class NotificationEvent(str, Enum):
    SECURITY_UPDATE_DISCOVERED = "security_update_discovered"
    APPROVAL_REQUIRED = "approval_required"
    CHERRY_PICK_COMPLETED = "cherry_pick_completed"
    CHERRY_PICK_CONFLICT = "cherry_pick_conflict"
    BUILD_STARTED = "build_started"
    BUILD_FAILED = "build_failed"
    TESTS_FAILED = "tests_failed"
    QA_COMPLETED = "qa_completed"
    PR_READY = "pr_ready"
    PIPELINE_FAILED = "pipeline_failed"


class NotificationStatus(str, Enum):
    SENT = "SENT"
    FAILED = "FAILED"
    # The channel is disabled, so nothing left this process (still recorded).
    SUPPRESSED = "SUPPRESSED"
    # Same event already sent (deduplication key matched).
    DUPLICATE = "DUPLICATE"


class Role(str, Enum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    APPROVER = "approver"
    QA = "qa"
    ADMIN = "admin"
