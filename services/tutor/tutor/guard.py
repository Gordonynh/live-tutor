"""Loopback-only guard of the tutor app (FIX4 #3).

The tutor holds provider keys and listens on 127.0.0.1. A page on another site cannot read its
replies (no CORS), but with DNS rebinding a hostile name can resolve to 127.0.0.1, and then the
browser treats the tutor as that site. Two checks close that:

* ``Host``: only loopback names (``127.0.0.1``, ``localhost``, ``::1``; plus ``testserver`` for
  Starlette's TestClient and anything in ``LT_ALLOWED_HOSTS``) are served. A rebinding page sends
  its own name as the Host, so it gets a 400.
* ``Origin``: a state-changing HTTP request (not GET / HEAD / OPTIONS) or a WebSocket handshake
  that carries an ``Origin`` header must come from one of those hosts (any port: the Vite dev server
  on :5273 proxies with its own origin). Requests without ``Origin`` (curl, scripts, tests) pass.

Plain ASGI so it covers WebSockets too.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

LOOPBACK = ("127.0.0.1", "localhost", "::1", "testserver")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def allowed_hosts(extra: Iterable[str] = ()) -> frozenset[str]:
    env = [h.strip().lower() for h in os.environ.get("LT_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return frozenset([*LOOPBACK, *(h.lower() for h in extra), *env])


def host_name(host: str) -> str:
    """``127.0.0.1:7860`` → ``127.0.0.1``; ``[::1]:7860`` → ``::1``."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else ""
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class LocalOnly:
    def __init__(self, app: Any, hosts: Iterable[str] | None = None) -> None:
        self.app = app
        self.hosts = frozenset(hosts) if hosts is not None else allowed_hosts()

    def _origin_ok(self, origin: str) -> bool:
        try:
            name = urlsplit(origin).hostname or ""
        except ValueError:
            return False
        return name.lower() in self.hosts

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        status = None
        if host_name(headers.get("host", "")) not in self.hosts:
            status = 400
        elif "origin" in headers and (kind == "websocket" or scope.get("method", "GET") not in SAFE_METHODS) \
                and not self._origin_ok(headers["origin"]):
            status = 403
        if status is None:
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = ('{"detail":"只接受本机地址的请求"}').encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json; charset=utf-8"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


__all__ = ["LOOPBACK", "LocalOnly", "allowed_hosts", "host_name"]
