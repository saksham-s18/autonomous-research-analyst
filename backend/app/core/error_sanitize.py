"""Scrub credentials out of error text before it is logged or surfaced."""

from __future__ import annotations

import re


def sanitize_error_message(message: str) -> str:
    """Remove API keys, bearer tokens and passwords from ``message``."""

    if not message:
        return ""

    sanitized = re.sub(
        r"(Bearer\s+)[A-Za-z0-9_\-\.]+",
        r"\1[REDACTED]",
        message,
        flags=re.IGNORECASE,
    )
    sanitized = re.sub(
        r"(gsk_|sk-|key-|api[_-]?key[:=]\s*)[A-Za-z0-9_\-\.]+",
        r"[REDACTED_API_KEY]",
        sanitized,
        flags=re.IGNORECASE,
    )
    sanitized = re.sub(
        r"(password[:=]\s*)\S+",
        r"\1[REDACTED]",
        sanitized,
        flags=re.IGNORECASE,
    )

    return sanitized.strip()
