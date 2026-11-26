"""Turn pipeline events into messages, once each, on every configured channel.

A notification failure never fails the pipeline: it is recorded (FAILED, with
a redacted reason) and the work carries on. The (channel, dedupe key) unique
key means a retried step or a restarted worker cannot send the same event
twice.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from .enums import NotificationEvent, NotificationStatus
from .providers import IntegrationDisabled
from .providers.notify import Channel, EmailChannel, MockChannel, SlackChannel
from .redact import redact_text
from .store import StateStore, now
from .tracks import Integrations, Track

log = logging.getLogger(__name__)


class NotificationService:
    def __init__(self, store: StateStore, integrations: Integrations,
                 channels: Optional[Dict[str, Channel]] = None) -> None:
        self.store = store
        self.integrations = integrations
        settings = integrations.notifications
        self.channels: Dict[str, Channel] = channels or {}
        if not channels:
            if settings.mock.enabled:
                self.channels["mock"] = MockChannel()
            self.channels["slack"] = SlackChannel(settings.slack)
            self.channels["email"] = EmailChannel(settings.email)

    def emit(self, event: NotificationEvent, track: Optional[Track],
             batch_id: Optional[int], subject: str, message: str,
             key: str = "") -> List[Dict]:
        subject = redact_text(subject)
        message = redact_text(message)
        dedupe = f"{event.value}:{track.id if track else '-'}:{batch_id or '-'}:{key}"
        wanted = track is None or event.value in track.notifications.events
        recorded = []
        for name, channel in self.channels.items():
            targets = self._targets(name, track)
            status, error = NotificationStatus.SENT, None
            if self.store.one(
                "SELECT id FROM notifications WHERE channel = ? AND dedupe_key = ?",
                (name, dedupe),
            ):
                continue
            if not wanted:
                status, error = NotificationStatus.SUPPRESSED, "event not enabled for this track"
            else:
                try:
                    error = channel.send(subject, message, targets)
                except IntegrationDisabled as exc:
                    status, error = NotificationStatus.SUPPRESSED, str(exc)
                except Exception as exc:  # noqa: BLE001 - recorded, never raised
                    status, error = NotificationStatus.FAILED, redact_text(str(exc))
                    log.warning("notification via %s failed: %s", name, error)
            row_id = self.store.insert_ignore(
                "notifications", event=event, track_id=track.id if track else None,
                batch_id=batch_id, channel=name, target=", ".join(targets) or None,
                subject=subject, message=message[:8000], status=status,
                error=error, dedupe_key=dedupe, created_at=now(),
            )
            if row_id:
                recorded.append(self.store.get("notifications", row_id))
        return recorded

    def _targets(self, channel: str, track: Optional[Track]) -> List[str]:
        if track is None:
            return []
        if channel == "email":
            return list(track.notifications.email)
        if channel == "slack":
            return [track.notifications.slack_channel] if track.notifications.slack_channel else []
        return [f"track:{track.id}"]

    def describe(self) -> Dict[str, Dict]:
        settings = self.integrations.notifications
        return {
            "mock": {"enabled": settings.mock.enabled},
            "slack": {"enabled": settings.slack.enabled,
                      "credential_env": settings.slack.webhook_env,
                      "configured": isinstance(self.channels.get("slack"), SlackChannel)
                      and self.channels["slack"].configured},
            "email": {"enabled": settings.email.enabled,
                      "credential_env": [settings.email.host_env, settings.email.user_env,
                                         settings.email.password_env],
                      "configured": isinstance(self.channels.get("email"), EmailChannel)
                      and self.channels["email"].configured},
        }
