"""Test helpers. ``scene(...)`` builds a ``Scene`` dict from model-layer text, the way the WP2
parser will (this is a tiny stand-in, not the real parser)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parents[3] / "fixtures" / "golden"
_CALL = re.compile(r"^([a-z_]+)\((.*)\)$", re.S)


def _split(s: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [x.strip() for x in out + [cur] if x.strip()]


def term(s: str):
    s = s.strip()
    m = _CALL.match(s)
    if not m:
        return s
    pos, _, kw = m.group(2).partition(";")
    return {"fn": m.group(1), "args": [term(a) for a in _split(pos, ",")],
            "kw": dict(tuple(x.strip() for x in item.split("=", 1)) for item in _split(kw, ","))}


def make_scene(text: str) -> dict:
    """Parse the lines of a fig block (without the ``fig`` header). Line numbers start at 1."""
    sc = {"name": "F", "kind": "solid3d", "solid": None, "params": [], "lets": [], "segs": [],
          "asks": [], "proves": [], "checks": []}
    lines = [ln.strip() for ln in text.strip().splitlines()]
    for no, s in enumerate(lines, 1):
        head, _, rest = s.partition(" ")
        rest = rest.strip()
        if head == "solid":
            tpl, _, kv = rest.partition(" ")
            args = {}
            for item in _split(kv, " "):
                k, v = item.split("=", 1)
                args[k] = _split(v, ",") if k == "top" else term(v)
            sc["solid"] = {"template": tpl, "args": args, "line": no}
        elif head == "param":
            name, _, cond = rest.partition(" ")
            sc["params"].append({"name": name, "cond": cond.strip() or None, "line": no})
        elif head in ("let", "ask", "prove"):
            name, expr = (x.strip() for x in rest.split("=", 1))
            sc[head + "s"].append({"name": name, "expr": term(expr), "line": no})
        elif head == "seg":
            sc["segs"] += rest.split()
        elif head == "check":
            name, expr = (x.strip() for x in rest.split("==", 1))
            sc["checks"].append({"name": name, "expr": expr, "line": no})
        elif s:
            raise ValueError(f"line {no}: {s!r}")
    return sc


@pytest.fixture
def scene():
    return make_scene


@pytest.fixture
def call():
    from contracts import Call

    return lambda s: Call.model_validate(term(s))


@pytest.fixture
def golden():
    def load(name: str) -> dict:
        return json.loads((GOLDEN / name).read_text(encoding="utf-8"))

    return load
