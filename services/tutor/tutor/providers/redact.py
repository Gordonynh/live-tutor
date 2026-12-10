"""Log redaction (docs/V04-ARCH.md §2.3, §7): keys and auth headers never reach a log line.

``install()`` wraps the logging record factory once per process, so every record (ours, uvicorn's,
the SDKs', httpx's) is checked when it is created, whichever logger or handler it goes to. A record
is rewritten when its formatted message or traceback contains a registered secret (the hub registers
every stored key and header value) or looks like a credential: ``Bearer …``, ``x-api-key: …``,
``api-key=…``, ``sk-…``. The replacement is ``***``.

Only the level check runs before the factory, so the cost is one regex pass per emitted record.
"""

from __future__ import annotations

import logging
import re
import threading

MASK = "***"
_MIN_SECRET = 6  # shorter strings would mask ordinary words

_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=\-]{6,}"),
    re.compile(r"(?i)((?:x-api-key|api-key|api_key|apikey|authorization|x-goog-api-key)[\"']?\s*[:=]\s*[\"']?)"
               r"(?!\*\*\*)[^\s\"',}]{4,}"),
    re.compile(r"\b(sk-(?:ant-)?)[A-Za-z0-9_\-]{12,}"),
)

_lock = threading.Lock()
_secrets: set[str] = set()
_installed = False


def add_secret(value: str | None) -> None:
    """Remember a value to mask wherever it appears (keys, header values)."""
    if value and len(value) >= _MIN_SECRET and value != MASK:
        with _lock:
            _secrets.add(value)


def redact(text: str) -> str:
    if not text:
        return text
    with _lock:
        known = sorted(_secrets, key=len, reverse=True)
    for secret in known:
        if secret in text:
            text = text.replace(secret, MASK)
    for pat in _PATTERNS:
        text = pat.sub(lambda m: m.group(1) + MASK, text)
    return text


def _clean(record: logging.LogRecord) -> None:
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001 - a broken format string is the handler's problem, not ours
        return
    cleaned = redact(message)
    if cleaned != message:
        record.msg, record.args = cleaned, None
    if record.exc_info and not record.exc_text:
        text = logging.Formatter().formatException(record.exc_info)
        cleaned = redact(text)
        if cleaned != text:
            record.exc_text = cleaned


def install() -> None:
    """Idempotent. Wraps the current record factory (keeps whatever another library installed)."""
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        _clean(record)
        return record

    logging.setLogRecordFactory(factory)


__all__ = ["MASK", "add_secret", "install", "redact"]
