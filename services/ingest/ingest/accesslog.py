"""uvicorn's request lines without query strings (v1.0 fix, docs/V10-ARCH.md §15; docs/DEPLOY.md 隐私).

uvicorn writes one line per request to the ``uvicorn.access`` logger (``client - "GET /path?query HTTP/1.1" 200``)
and one per WebSocket handshake to ``uvicorn.error`` (``client - "WebSocket /ws/session?…" [accepted]``). The query
string is where user text travels (the library search ``find=``, the chat-session search ``q=``), so ``install()``
puts a filter on both loggers that cuts every path argument of those lines at its ``?``. Method, path and status stay.
No route of tutor or ingest carries user text in a path segment (only generated ids, hashes and file names), so the
path is kept whole.

A copy of ``tutor/accesslog.py`` (the two services have separate environments and share no code but ``contracts``);
keep them the same. ``ingest.app`` calls ``install()`` when it is imported; uvicorn configures its loggers before it
imports the app, so the filter is in place for every documented way of starting the service. ``LT_ACCESS_LOG_QUERY=1``
keeps the query strings (debugging only). ``--no-access-log`` still turns the request lines off altogether.
"""

from __future__ import annotations

import logging
import os

LOGGERS = ("uvicorn.access", "uvicorn.error")
KEEP_ENV = "LT_ACCESS_LOG_QUERY"


def strip_query(value: object) -> object:
    """A request path with its query string cut off; anything that is not a path comes back unchanged."""
    if isinstance(value, str) and value.startswith("/") and "?" in value:
        return value.split("?", 1)[0]
    return value


class NoQuery(logging.Filter):
    """Cuts the query string off every path argument of uvicorn's request and WebSocket lines (never drops a line)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and args and any(isinstance(a, str) and a.startswith("/") and "?" in a
                                                   for a in args):
            record.args = tuple(strip_query(a) for a in args)
        return True


def install(env: dict[str, str] | None = None) -> bool:
    """Put one ``NoQuery`` on each of uvicorn's loggers (idempotent). False when ``LT_ACCESS_LOG_QUERY=1`` keeps them."""
    env = os.environ if env is None else env
    if env.get(KEEP_ENV, "").strip() in ("1", "true", "yes"):
        return False
    for name in LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, NoQuery) for f in logger.filters):
            logger.addFilter(NoQuery())
    return True


__all__ = ["KEEP_ENV", "LOGGERS", "NoQuery", "install", "strip_query"]
