"""Test runners: how one test stage is executed.

  builtin  APM checks what it can see itself (build result, artifacts, the
           kernel version on the working branch)
  mock     simulated result from config, clearly labelled as simulated
  jenkins  a Jenkins job, through the same builder provider as builds
  manual   a person records the result (QA); never decided by APM

A runner returns a TestOutcome or None ("still running, ask again").
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..enums import BuildStatus, FINISHED_BUILD, TestStatus
from ..tracks import TestStagePolicy
from . import IntegrationDisabled, IntegrationError
from .builders import BuildHandle, BuilderProvider


@dataclass
class TestOutcome:
    __test__ = False
    status: TestStatus
    summary: str
    failure_reason: Optional[str] = None
    logs: str = ""
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    external_url: Optional[str] = None
    details: Dict = field(default_factory=dict)


class TestRunner:
    __test__ = False
    name = "abstract"

    def run(self, stage: TestStagePolicy, context: Dict, state: Dict) -> Optional[TestOutcome]:
        raise NotImplementedError


class BuiltinRunner(TestRunner):
    name = "builtin"

    def run(self, stage, context, state):
        build = context.get("build") or {}
        check = getattr(self, f"_{stage.name.value}", None)
        if check is None:
            return TestOutcome(TestStatus.SKIPPED, f"no builtin check for {stage.name.value}")
        return check(build, context)

    @staticmethod
    def _build_validation(build, context):
        if build.get("status") != BuildStatus.SUCCESS.value:
            return TestOutcome(TestStatus.FAILED, "the build did not succeed",
                               f"build status is {build.get('status')}", failed=1)
        return TestOutcome(TestStatus.PASSED,
                           f"build #{build.get('build_number')} of {build.get('job')} succeeded",
                           passed=1)

    @staticmethod
    def _package_validation(build, context):
        artifacts = [a.get("name", "") for a in (build.get("artifacts") or [])]
        patterns = context.get("expected_artifacts") or ["*.deb"]
        missing = [p for p in patterns if not any(fnmatch.fnmatch(a, p) for a in artifacts)]
        if missing:
            return TestOutcome(TestStatus.FAILED, "expected packages are missing",
                               "no artifact matches " + ", ".join(missing),
                               logs="\n".join(artifacts), failed=len(missing))
        return TestOutcome(TestStatus.PASSED, f"{len(artifacts)} artifact(s) present",
                           logs="\n".join(artifacts), passed=len(patterns))

    @staticmethod
    def _kernel_validation(build, context):
        base, head = context.get("base_version") or "", context.get("head_version") or ""
        problems = []
        if context.get("component_kind") == "kernel" and not head:
            problems.append("could not read the kernel version at the working-branch head")
        if base and head and _version_tuple(head) < _version_tuple(base):
            problems.append(f"kernel version went backwards ({base} -> {head})")
        if context.get("protected_moved_by_apm"):
            problems.append("the protected branch changed to a commit APM created")
        if problems:
            return TestOutcome(TestStatus.FAILED, "kernel validation failed", "; ".join(problems),
                               failed=len(problems))
        return TestOutcome(TestStatus.PASSED,
                           f"kernel {head or base or 'n/a'}; protected branch untouched", passed=2)


class MockRunner(TestRunner):
    name = "mock"

    def run(self, stage, context, state):
        status = TestStatus(stage.mock_outcome.upper())
        total = 40 if stage.name.value != "sanity_tests" else 12
        failed = 0 if status is TestStatus.PASSED else 2
        log = [f"[mock] {stage.name.value}: simulated run - no real test system was used",
               f"[mock] {total - failed} passed, {failed} failed"]
        if failed:
            log += [f"[mock] FAILED test_{stage.name.value}_case_07: expected 0, got -22 (EINVAL)",
                    f"[mock] FAILED test_{stage.name.value}_case_19: timeout after 30s"]
        return TestOutcome(
            status, f"simulated: {total - failed}/{total} passed",
            failure_reason=None if status is TestStatus.PASSED else f"{failed} simulated test(s) failed",
            logs="\n".join(log), passed=total - failed, failed=failed,
            details={"simulated": True},
        )


class JenkinsJobRunner(TestRunner):
    """Runs a stage as a Jenkins job; polls it on later ticks via `state`."""

    name = "jenkins"

    def __init__(self, builder: BuilderProvider) -> None:
        self.builder = builder

    def run(self, stage, context, state):
        if not stage.job:
            return TestOutcome(TestStatus.FAILED, "no job configured",
                               f"tests.stages[{stage.name.value}].job is empty")
        try:
            if not state.get("external_id"):
                handle = self.builder.trigger(stage.job, {"BRANCH": context["working_branch"]},
                                              context)
                state.update(external_id=handle.external_id, build_number=handle.build_number,
                             url=handle.url, metadata=handle.metadata, job=stage.job)
                return None
            handle = BuildHandle(job=state["job"], external_id=state["external_id"],
                                 build_number=state.get("build_number"), url=state.get("url"),
                                 metadata=state.get("metadata") or {})
            result = self.builder.status(handle)
            state.update(build_number=handle.build_number, url=handle.url, metadata=handle.metadata)
            if result.status not in FINISHED_BUILD:
                return None
            passed = result.status is BuildStatus.SUCCESS
            return TestOutcome(
                TestStatus.PASSED if passed else TestStatus.FAILED,
                f"{stage.job} #{handle.build_number}: {result.status.value}",
                failure_reason=None if passed else f"job finished {result.status.value}",
                logs=self.builder.logs(handle, 200), external_url=handle.url,
            )
        except (IntegrationDisabled, IntegrationError) as exc:
            return TestOutcome(TestStatus.FAILED, "the test job could not run", str(exc))


def _version_tuple(version: str) -> List[int]:
    return [int(p) if p.isdigit() else 0 for p in version.split(".")]
