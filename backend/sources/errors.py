"""Exceptions raised by the source client.

Every message is built from non-secret parts only: the API key never enters an exception,
a log line or a database column (see ``redact``). Exception text is safe to log.
"""

from __future__ import annotations


class SourceError(Exception):
    """Base class for every failure the source client raises."""


class MissingApiKey(SourceError):
    """``COINGECKO_API_KEY`` is absent or empty."""


class UnknownEndpoint(SourceError):
    """A path outside the allowlist was requested."""


class AuthError(SourceError):
    """401/403 — the key is missing, expired or not entitled. Never retried."""


class RateLimited(SourceError):
    """429 persisted after the retry budget."""


class ServerError(SourceError):
    """5xx persisted after the retry budget."""


class RequestRejected(SourceError):
    """4xx other than 401/403/429. A bad path or parameter is a bug, not a transient."""

    def __init__(self, status: int, detail: str = "") -> None:
        self.status = status
        super().__init__(f"HTTP {status}{': ' + detail if detail else ''}")


class TransportFailure(SourceError):
    """Connection error or timeout persisted after the retry budget."""


class MalformedResponse(SourceError):
    """A 2xx response whose body is not the JSON envelope the API documents."""


class BudgetExhausted(SourceError):
    """The application-level call cap is reached; the client fails closed."""

    def __init__(self, window: str, count: int, cap: int) -> None:
        self.window = window
        self.count = count
        self.cap = cap
        super().__init__(f"{window} call budget exhausted ({count}/{cap})")


def redact(text: str, secret: str) -> str:
    """Remove ``secret`` from ``text`` so it can be logged or stored."""
    if not text:
        return text
    if secret:
        text = text.replace(secret, "***")
    return text
