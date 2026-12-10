"""One error shape for every failure the API can return.

A caller should never have to parse three different error bodies: invalid input, an unknown
mint, a missing database and an internal fault all arrive as ``{"error": {code, message}}`` with
the right status code.
"""

from __future__ import annotations


class ApiError(Exception):
    """An expected API failure with a stable machine-readable code."""

    def __init__(self, *, status_code: int, code: str, message: str, mint: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.mint = mint

    def body(self) -> dict:
        error: dict[str, str] = {"code": self.code, "message": self.message}
        if self.mint is not None:
            error["mint"] = self.mint
        return {"error": error}
