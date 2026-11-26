"""Adapters to the outside world, each behind a small interface.

Every adapter has a mock (or local) implementation that needs no credential and
reaches nothing outside this machine, and a real one that is disabled until
configuration and the environment both enable it.
"""


class IntegrationDisabled(RuntimeError):
    """A real integration was needed but is switched off or not configured."""


class IntegrationError(RuntimeError):
    """A real integration answered with an error."""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable
