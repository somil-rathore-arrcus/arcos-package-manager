# 12 · Notification architecture

Code: `NotificationService` (`src/apm/automation/notifications.py`), channels
(`src/apm/automation/providers/notify.py`).

## Events

| Event | Emitted when | Code |
|---|---|---|
| `security_update_discovered` | A discovery run finds new CRITICAL open updates | `discovery.py` |
| `approval_required` | Any approval request is opened | `approvals.py` |
| `cherry_pick_completed` | Cherry-pick stage finished | `orchestrator.py` |
| `cherry_pick_conflict` | Conflicts parked, or a stop-mode conflict | `orchestrator.py` |
| `build_started` | A build is triggered | `builds.py` |
| `build_failed` | A build failed and will not be retried automatically | `orchestrator.py` |
| `tests_failed` | A required test stage failed | `orchestrator.py` |
| `qa_completed` | QA accepted or rejected | `orchestrator.py` |
| `pr_ready` | PR readiness approved | `orchestrator.py` |
| `pipeline_failed` | Discovery failed or another stage failed | `discovery.py`, `orchestrator.py` |

Each track lists the events it wants in `notifications.events`; others are recorded as SUPPRESSED.

## Channels

| Channel | Credential (env var names only) | Default | Status |
|---|---|---|---|
| mock | none — the `notifications` table is the outbox | on | Implemented and tested |
| Slack incoming webhook | `APM_SLACK_WEBHOOK_URL` | off | Implemented, not externally verified |
| Email over SMTP (STARTTLS, optional login) | `APM_SMTP_HOST`, `APM_SMTP_USER`, `APM_SMTP_PASSWORD`; `sender` and port in config | off | Implemented, not externally verified |

Targets: email → the track's `notifications.email` list; Slack → the track's `slack_channel` (or the
default channel); mock → `track:<id>`.

```mermaid
flowchart LR
  ev["Pipeline event"] --> ns["NotificationService.emit"]
  ns --> red["Redact subject and message"]
  red --> dd{"Already sent on this channel? (channel + dedupe key)"}
  dd -->|"yes"| skip["Skip"]
  dd -->|"no"| en{"Event enabled for the track?"}
  en -->|"no"| sup["Record SUPPRESSED"]
  en -->|"yes"| send["Channel.send"]
  send -->|"ok"| sent["Record SENT"]
  send -->|"disabled or no credential"| sup2["Record SUPPRESSED with reason"]
  send -->|"error"| fail["Record FAILED (redacted reason), pipeline continues"]
```

## Guarantees

| Guarantee | How | Test |
|---|---|---|
| Never sent twice | Unique `(channel, dedupe_key)`; key = event + track + batch + step/attempt | `test_notifications_are_deduplicated_and_disabled_channels_are_suppressed` |
| A failure never fails the pipeline | Exceptions are caught and recorded as FAILED | `test_slack_posts_json_and_a_failure_is_recorded_not_raised` |
| No secret in a message | Subject and message are redacted before sending and storing (env secret values, token shapes, Slack webhook URLs, `user:pass@` URLs) | same test checks the webhook path is not stored |
| Disabled channels send nothing | Channel raises `IntegrationDisabled`; recorded SUPPRESSED | same as dedupe test |
| Email uses STARTTLS and login when configured | `EmailChannel.send` | `test_email_uses_starttls_login_and_sends_once` |

## History

Every notification is a row: `event`, `track_id`, `batch_id`, `channel`, `target`, `subject`,
`message`, `status` (SENT / FAILED / SUPPRESSED; a repeat is skipped, not stored), `error`,
`dedupe_key`, `created_at`.
`GET /api/automation/notifications?track=` serves them to the Logs & Audit page.

## Not built

| Item | Status |
|---|---|
| Per-person routing (e.g. only the approvers of an approval) | Proposed |
| Daily digest | Proposed |
| Retry of a FAILED notification | Proposed |
| Approved Slack app / webhook and SMTP relay for APM | Blocked by external access |
