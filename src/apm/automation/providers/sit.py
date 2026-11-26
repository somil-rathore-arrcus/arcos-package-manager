"""SIT builder integration: what a track's build means in Arrcus terms.

Kept apart from the Jenkins client: Jenkins knows jobs and parameters, this
module knows tracks. It turns a track's build policy and a batch into a job
name and exactly the parameters that job is configured to take - nothing is
sent that the track did not list - and resolves where the images land.

Known from read-only evidence (not verified by running anything):
  RT3_ARCOS_BUILDER / ST7_ARCOS_BUILDER take BRANCH, DEBIAN_RELEASE,
  CONFIG_FILE, CLEAN_BUILD, FORCE_BUILD, TARGETS, NOTIFICATION_EMAILS, and
  publish images under /nfs1/newdaily/<BRANCH>/<timestamp>/. Whether BRANCH
  may be an apm/ working branch of the kernel repository (rather than an
  arrcus_rel manifest branch) is NOT confirmed - see the track's `todo`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict

from ..tracks import BuildPolicy, Track, is_todo
from . import IntegrationDisabled

PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::[^}]*)?\}")


@dataclass
class SitBuildRequest:
    job: str
    parameters: Dict[str, str]
    artifact_path: str


class SitBuilder:
    def __init__(self, policy: BuildPolicy) -> None:
        self.policy = policy

    def request(self, track: Track, context: Dict) -> SitBuildRequest:
        job = self.policy.job.strip()
        if not job or is_todo(job):
            raise IntegrationDisabled(f"track {track.id} has no confirmed build job (build.job)")
        parameters = {}
        for name, template in self.policy.parameters.items():
            if is_todo(template):
                raise IntegrationDisabled(
                    f"build parameter {name} of track {track.id} is still a TODO; "
                    "confirm it before any build is triggered")
            parameters[name] = render(str(template), context)
        artifact_path = render(self.policy.artifact_path_template, context) \
            if self.policy.artifact_path_template else ""
        return SitBuildRequest(job=job, parameters=parameters, artifact_path=artifact_path)


def render(template: str, context: Dict) -> str:
    def value(match):
        key = match.group(1)
        if key not in context:
            raise IntegrationDisabled(f"unknown placeholder {{{key}}} in build parameters")
        return match.group(0).format(**{key: context[key]})

    return PLACEHOLDER.sub(value, template)
