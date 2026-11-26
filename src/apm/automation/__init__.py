"""End-to-end kernel and package update automation for release tracks.

The v1 tool answers "what is upstream that we do not have?" for one package at
a time, when a person asks. This package runs that question on a schedule for
each release track (RT3, ST7, ...), and carries the answer through approval,
cherry-pick onto a dedicated working branch, build, tests, QA and a
consolidated pull request - stopping wherever a human has to decide.

Layers, from the outside in:

  api/routes/automation.py   HTTP: validates, records intent, never runs git
  service.py                 the facade the API and CLI share
  worker.py                  the background loop: locks, schedules, advances
  orchestrator.py            the per-batch state machine
  approvals.py, readiness.py the gates nothing can bypass
  analysis.py, discovery.py  what is new, what matters, what is already here
  cherry_pick.py             applies commits to apm/* working branches only
  builds.py, testing.py      build and test orchestration over providers
  pull_requests.py           consolidated PR payloads and lifecycle
  notifications.py           events to Slack / email / mock
  providers/                 git, Jenkins, SIT, test, PR, notification adapters
  store.py                   SQLite persistence behind a repository class

Every real integration is disabled by default and every write to a protected
branch is refused in code, not by convention.
"""
