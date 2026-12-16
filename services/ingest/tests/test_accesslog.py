"""ingest's uvicorn request lines carry no query string (copy of tutor's filter; docs/V10-ARCH.md §15)."""

import logging
from pathlib import Path

from ingest import accesslog


def test_importing_the_app_installs_the_filter_and_it_cuts_the_query():
    from ingest import app as _app  # noqa: F401 - ``uvicorn ingest.app:app`` imports this module

    for name in accesslog.LOGGERS:
        assert sum(isinstance(f, accesslog.NoQuery) for f in logging.getLogger(name).filters) == 1
    logger = logging.getLogger("uvicorn.access")
    rec = logger.makeRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:5", "GET", "/materials/m1?alias=D1", "1.1", 200), None)
    assert all(f.filter(rec) for f in logger.filters)
    assert rec.getMessage() == '127.0.0.1:5 - "GET /materials/m1 HTTP/1.1" 200'
    assert accesslog.install(env={"LT_ACCESS_LOG_QUERY": "1"}) is False


def test_the_copy_matches_tutors():
    root = Path(__file__).resolve().parents[3]
    body = lambda p: p.read_text().split('"""', 2)[2]  # noqa: E731 - the code after the module docstring
    assert body(root / "services/ingest/ingest/accesslog.py") == body(root / "services/tutor/tutor/accesslog.py")
