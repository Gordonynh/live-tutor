"""fixtures/vet_vectors.json: every vector gives its expected verdict, and the reader takes at least
95% of the "should parse" forms (docs/V05-ARCH.md §2.4.3, v0.5 acceptance 4 and 14)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts import Claim, VetBasis
from kernel.vet import env_for, run
from kernel.vet.latex_in import VetOpen, read

VECTORS = Path(__file__).resolve().parents[3] / "fixtures" / "vet_vectors.json"
DOC = json.loads(VECTORS.read_text(encoding="utf-8"))
BASES = {k: VetBasis.model_validate(v) for k, v in DOC["bases"].items()}


def claims_of(v: dict) -> list[Claim]:
    if v["kind"] == "chain":
        out, last = [], None
        for k, step in enumerate(v["steps"]):
            text = step
            if step.startswith("=") and last is not None:
                text = last.rsplit("=", 1)[-1] + step
            out.append(Claim(id=f"s{k}", line=k + 1, kind="rel", parts=[text], prev=f"s{k - 1}" if k else None))
            last = text
        return out
    return [Claim(id="c", line=1, kind=v["kind"], parts=v["parts"], join=v.get("join", "all"), ref=v.get("ref"))]


def label(verdict) -> str:
    return verdict.state if verdict.state != "open" else f"open:{verdict.why}"


def test_enough_vectors():
    assert len(DOC["vectors"]) >= 150
    assert sum(1 for v in DOC["vectors"] if v["should_parse"]) >= 100
    assert len({v["id"] for v in DOC["vectors"]}) == len(DOC["vectors"])


@pytest.mark.parametrize("v", DOC["vectors"], ids=[v["id"] for v in DOC["vectors"]])
def test_vector(v):
    got = run(BASES[v["basis"]], claims_of(v), 20000)
    want = v["expect"] if isinstance(v["expect"], list) else [v["expect"]]
    assert [label(g) for g in got] == want, [g.model_dump(exclude_defaults=True) for g in got]
    for g in got:
        assert (g.state == "bad") == (g.counter is not None)
        assert (g.state == "open") == (g.why is not None)


def _parses(v: dict) -> bool:
    env = env_for(BASES[v["basis"]])
    texts = v["steps"] if v["kind"] == "chain" else v["parts"]
    if v["kind"] in ("set", "func"):
        return True  # not LaTeX relations; covered by test_vector
    for t in texts:
        if t.startswith("="):
            continue
        try:
            read(t, env)
        except VetOpen as e:
            if e.why in ("parse", "unit"):
                return False
    return True


def test_parse_coverage():
    should = [v for v in DOC["vectors"] if v["should_parse"]]
    ok = [v["id"] for v in should if _parses(v)]
    rate = len(ok) / len(should)
    assert rate >= 0.95, sorted(set(v["id"] for v in should) - set(ok))


def test_should_not_parse_forms_are_open():
    for v in DOC["vectors"]:
        if not v["should_parse"]:
            assert v["expect"] in ("open:parse", "open:unit"), v["id"]
