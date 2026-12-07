from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from kernel.serve import make_server


@pytest.fixture
def base():
    srv = make_server("127.0.0.1", 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def post(url: str, body) -> tuple[int, dict]:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_health_evaluate_holds(base, golden):
    with urllib.request.urlopen(base + "/health", timeout=5) as r:
        assert json.loads(r.read()) == {"ok": True}
    scene = golden("p01.scene.json")
    code, out = post(base + "/evaluate", scene)
    assert code == 200 and out["facts"]["phi"]["deg"]["exact"] == "120"
    code, out = post(base + "/holds", {"scene": scene, "rel": {"fn": "perp", "args": ["DE", "PC"], "kw": {}}})
    assert (code, out) == (200, {"holds": True})


def test_errors_are_422_with_the_line(base, golden):
    scene = golden("p01.scene.json")
    scene["lets"][1]["expr"]["args"] = ["B", "PQ"]
    code, out = post(base + "/evaluate", scene)
    assert code == 422 and out["line"] == 9 and "unknown point Q" in out["error"]
    code, out = post(base + "/evaluate", {"nope": 1})
    assert code == 422 and out["line"] is None
    code, _ = post(base + "/nowhere", {})
    assert code == 404
