"""Notification channels: mock (always local), Slack webhook, SMTP email.

Credentials come only from environment variables named in config. A channel
that is disabled, or whose credential is missing, never sends: the service
records the message as SUPPRESSED so the history still shows it.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import List, Optional

import httpx

from ..tracks import EmailSettings, SlackSettings
from . import IntegrationDisabled, IntegrationError


class Channel:
    name = "abstract"

    def send(self, subject: str, message: str, targets: List[str]) -> str:
        """Send and return a short delivery note; raise on failure."""
        raise NotImplementedError


class MockChannel(Channel):
    """Delivers nowhere. The notifications table is the outbox."""

    name = "mock"

    def __init__(self) -> None:
        self.sent: List[dict] = []

    def send(self, subject: str, message: str, targets: List[str]) -> str:
        self.sent.append({"subject": subject, "message": message, "targets": targets})
        return "recorded by the mock channel; nothing left this machine"


class SlackChannel(Channel):
    name = "slack"

    def __init__(self, settings: SlackSettings, client: Optional[httpx.Client] = None,
                 environ=None) -> None:
        self.settings = settings
        self.environ = os.environ if environ is None else environ
        self.client = client

    @property
    def configured(self) -> bool:
        return self.settings.enabled and bool(self.environ.get(self.settings.webhook_env))

    def send(self, subject: str, message: str, targets: List[str]) -> str:
        if not self.configured:
            raise IntegrationDisabled(
                f"Slack is disabled or {self.settings.webhook_env} is not set")
        url = self.environ[self.settings.webhook_env]
        payload = {"text": f"*{subject}*\n{message}"}
        channel = (targets[0] if targets else "") or self.settings.default_channel
        if channel:
            payload["channel"] = channel
        client = self.client or httpx.Client(timeout=15)
        try:
            response = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise IntegrationError(f"Slack webhook unreachable: {type(exc).__name__}",
                                   retryable=True) from exc
        finally:
            if self.client is None:
                client.close()
        if response.status_code >= 300:
            raise IntegrationError(f"Slack webhook answered HTTP {response.status_code}",
                                   retryable=response.status_code >= 500)
        return f"posted to Slack{(' ' + channel) if channel else ''}"


class EmailChannel(Channel):
    name = "email"

    def __init__(self, settings: EmailSettings, smtp_factory=smtplib.SMTP,
                 environ=None) -> None:
        self.settings = settings
        self.smtp_factory = smtp_factory
        self.environ = os.environ if environ is None else environ

    @property
    def configured(self) -> bool:
        return (self.settings.enabled and bool(self.settings.sender)
                and bool(self.environ.get(self.settings.host_env)))

    def send(self, subject: str, message: str, targets: List[str]) -> str:
        if not self.configured:
            raise IntegrationDisabled(
                f"email is disabled, has no sender, or {self.settings.host_env} is not set")
        if not targets:
            raise IntegrationDisabled("no email recipients configured for this track")
        mail = EmailMessage()
        mail["Subject"] = subject
        mail["From"] = self.settings.sender
        mail["To"] = ", ".join(targets)
        mail.set_content(message)
        host = self.environ[self.settings.host_env]
        user = self.environ.get(self.settings.user_env, "")
        password = self.environ.get(self.settings.password_env, "")
        try:
            with self.smtp_factory(host, self.settings.port, timeout=20) as smtp:
                if self.settings.starttls:
                    smtp.starttls()
                if user and password:
                    smtp.login(user, password)
                smtp.send_message(mail)
        except (OSError, smtplib.SMTPException) as exc:
            raise IntegrationError(f"SMTP delivery failed: {type(exc).__name__}",
                                   retryable=True) from exc
        return f"mailed {len(targets)} recipient(s)"
