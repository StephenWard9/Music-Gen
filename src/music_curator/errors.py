"""Errors that are safe to show to the AI assistant, and redaction for everything else."""

from __future__ import annotations

import logging
import re
from typing import Any


class CuratorError(Exception):
    """An anticipated failure, returned to the assistant as structured data."""

    def __init__(self, code: str, message: str, *, hint: str | None = None, retryable: bool = False, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": redact(self.message), "retryable": self.retryable}
        if self.hint:
            error["hint"] = self.hint
        if self.details:
            error["details"] = self.details
        return {"ok": False, "error": error}


_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(cookie|authorization|x-goog-visitor-id)\b(\"?\s*[:=]\s*\"?)[^\r\n\"]+"),
    re.compile(r"(?i)((?:__Secure-|__Host-)?[\w-]*(?:SID|SIDTS|SIDCC|LOGIN_INFO))=[^;\s\"']+"),
    re.compile(r"(?i)\bSAPISIDHASH\s+\S+"),
    re.compile(r"(?i)\bBearer\s+\S+"),
    re.compile(r"(?i)(\"?(?:access_token|refresh_token|client_secret)\"?\s*[:=]\s*\"?)[^\s\",}]+"),
    re.compile(r"\bya29\.[\w-]+"),
]


def redact(text: str) -> str:
    text = _SECRET_PATTERNS[0].sub(r"\1\2[redacted]", text)
    text = _SECRET_PATTERNS[1].sub(r"\1=[redacted]", text)
    text = _SECRET_PATTERNS[2].sub("SAPISIDHASH [redacted]", text)
    text = _SECRET_PATTERNS[3].sub("Bearer [redacted]", text)
    text = _SECRET_PATTERNS[4].sub(r"\1[redacted]", text)
    return _SECRET_PATTERNS[5].sub("[redacted]", text)


class RedactingFormatter(logging.Formatter):
    """Redacts the finished line, so tracebacks are covered as well as messages."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
