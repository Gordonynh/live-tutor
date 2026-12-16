"""uvicorn's request lines carry no query string (v1.0 fix: the library and chat-session search words travel there;
docs/V10-ARCH.md §15, docs/DEPLOY.md 隐私)."""

from __future__ import annotations

import asyncio
import logging
import logging.config
from types import SimpleNamespace

import pytest
from uvicorn.config import LOGGING_CONFIG, Config
from uvicorn.logging import AccessFormatter
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.server import ServerState

from tutor import accesslog

WORDS = "二面角"
QUERY = "find=%E4%BA%8C%E9%9D%A2%E8%A7%92&limit=20"


class Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(AccessFormatter('%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s',
                                          use_colors=False))
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def access():
    """The access logger with a capturing handler and the filter installed; restored afterwards."""
    logger = logging.getLogger("uvicorn.access")
    saved = (logger.filters[:], logger.handlers[:], logger.level, logger.propagate)
    for f in [f for f in logger.filters if isinstance(f, accesslog.NoQuery)]:
        logger.removeFilter(f)
    h = Lines()
    logger.handlers, logger.propagate = [h], False
    logger.setLevel(logging.INFO)
    yield logger, h
    logger.filters, logger.handlers, logger.level, logger.propagate = saved


def _request(raw: bytes) -> None:
    """One request through uvicorn's own h11 protocol (no socket): the access line it writes is the real one."""

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})

    class Transport(asyncio.Transport):
        def __init__(self) -> None:
            super().__init__()
            self.out = b""
            self.closed = False

        def get_extra_info(self, name, default=None):
            return {"sockname": ("127.0.0.1", 7860), "peername": ("127.0.0.1", 50000)}.get(name, default)

        def write(self, data: bytes) -> None:
            self.out += data

        def close(self) -> None:
            self.closed = True

        def is_closing(self) -> bool:
            return self.closed

        def pause_reading(self) -> None: ...
        def resume_reading(self) -> None: ...
        def set_protocol(self, protocol) -> None: ...

    async def run() -> None:
        config = Config(app=app, lifespan="off", log_config=None, access_log=True)
        state = ServerState()
        proto = H11Protocol(config=config, server_state=state, app_state={}, _loop=asyncio.get_running_loop())
        t = Transport()
        proto.connection_made(t)
        proto.data_received(raw)
        for _ in range(50):
            if b"ok" in t.out and not state.tasks:
                break
            await asyncio.sleep(0.01)
        proto.connection_lost(None)

    asyncio.run(run())


def test_the_request_line_keeps_method_path_and_status_but_not_the_query(access):
    logger, h = access
    raw = f"GET /api/library/questions?{QUERY} HTTP/1.1\r\nHost: 127.0.0.1:7860\r\n\r\n".encode()
    _request(raw)
    assert len(h.lines) == 1 and "find=" in h.lines[0]  # without the filter the words are there (percent-encoded)
    h.lines.clear()
    assert accesslog.install(env={}) is True
    _request(raw)
    _request(b"GET /api/sessions?q=%E4%BA%8C HTTP/1.1\r\nHost: 127.0.0.1:7860\r\n\r\n")
    _request(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:7860\r\n\r\n")
    assert h.lines == ['INFO:     127.0.0.1:50000 - "GET /api/library/questions HTTP/1.1" 200 OK',
                       'INFO:     127.0.0.1:50000 - "GET /api/sessions HTTP/1.1" 200 OK',
                       'INFO:     127.0.0.1:50000 - "GET /api/health HTTP/1.1" 200 OK']
    assert not any("?" in x or "%E4" in x or WORDS in x for x in h.lines)


def test_websocket_handshake_lines_lose_the_query_too():
    logger = logging.getLogger("uvicorn.error")
    saved = logger.filters[:]
    try:
        accesslog.install(env={})
        rec = logger.makeRecord("uvicorn.error", logging.INFO, __file__, 1, '%s - "WebSocket %s" [accepted]',
                                ("127.0.0.1:50000", f"/ws/session?{QUERY}"), None)
        assert all(f.filter(rec) for f in logger.filters)
        assert rec.getMessage() == '127.0.0.1:50000 - "WebSocket /ws/session" [accepted]'
        other = logger.makeRecord("uvicorn.error", logging.INFO, __file__, 1, "Started server process [%d]", (42,), None)
        assert all(f.filter(other) for f in logger.filters) and other.getMessage() == "Started server process [42]"
    finally:
        logger.filters = saved


def test_install_is_idempotent_survives_uvicorns_dict_config_and_can_be_opted_out(access):
    logger, _ = access
    assert accesslog.install(env={"LT_ACCESS_LOG_QUERY": "1"}) is False
    assert not any(isinstance(f, accesslog.NoQuery) for f in logger.filters)
    accesslog.install(env={})
    accesslog.install(env={})
    assert sum(isinstance(f, accesslog.NoQuery) for f in logger.filters) == 1
    logging.config.dictConfig(LOGGING_CONFIG)  # what uvicorn does at start (before it imports the app)
    assert sum(isinstance(f, accesslog.NoQuery) for f in logger.filters) == 1
    assert accesslog.strip_query("/a/b?x=1") == "/a/b" and accesslog.strip_query("GET") == "GET"
    assert accesslog.strip_query(200) == 200


def test_create_app_installs_the_filter(tmp_path, monkeypatch, access):
    """``uvicorn tutor.app:app`` (pnpm dev, DEPLOY) builds the app through ``create_app``."""
    logger, _ = access
    monkeypatch.delenv("LT_ACCESS_LOG_QUERY", raising=False)
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    create_app(load_settings(data_dir=tmp_path / "data", tts="silent"), lambda: SimpleNamespace())  # type: ignore[arg-type,return-value]
    assert any(isinstance(f, accesslog.NoQuery) for f in logger.filters)
