"""v0.9b contracts (WP9-E0; docs/V09-ARCH.md §9.3, §10.2; handoff docs/handoff/V09-E0.md): search fields, topics,
the prep queue and spend, model prices."""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"
HANDOFF = ROOT / "docs" / "handoff" / "V09-E0.md"
V09A_HANDOFF = ROOT / "docs" / "handoff" / "V09-0.md"


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def ts_interface(name: str) -> str:
    return TS.read_text(encoding="utf-8").split(f"export interface {name} {{", 1)[1].split("\n}", 1)[0]


def examples(path: Path) -> list[tuple[str, dict]]:
    return [(n, json.loads(b)) for n, b in re.findall(r"<!-- example: (\w+) -->\s*```json\n(.*?)```",
                                                      path.read_text(encoding="utf-8"), re.S)]


def cost(amount: float = 1, unit: str = "cny") -> dict:
    return {"amount": amount, "unit": unit}


# ------------------------------------------------------------------ backward compatibility


def ov_json() -> str:
    return c.ModelOverride(id="m").model_dump_json()


def test_v09a_examples_still_validate():
    ex = examples(V09A_HANDOFF)
    assert len(ex) >= 4
    for name, raw in ex:
        getattr(c, name).model_validate(raw)


def test_a_v09a_question_row_gets_null_search_fields():
    row = {"id": 1, "paper_id": "pp0123456789ab", "ord": 0, "label": "1", "qtype": "choice", "excerpt": "x",
           "prep": "none"}
    q = c.QuestionSummary.model_validate(row)
    assert (q.hl, q.similar, q.topics, q.difficulty, q.difficulty_set, q.paper_name) == (None,) * 6
    page = c.QuestionPage.model_validate({"items": [row]})
    assert (page.mode, page.capped, page.pieces) == (None, None, None)
    detail = c.QuestionDetail.model_validate({**row, "paper_title": "卷", "text": "x"})
    assert (detail.same, detail.near) == (None, None)
    assert c.QuestionDetail(**q.model_dump(), paper_title="卷", text="x")  # how the store builds a detail
    # none of the new keys is written when unset: v0.9a bytes stay the same
    out = json.loads(q.model_dump_json())
    assert set(out) == set(row) | {"options", "has_figure", "answer_known", "material_id", "thumb", "lesson_id",
                                   "prep_reason", "section_ord", "score"}
    assert "price" not in json.loads(ov_json()) and "mode" not in json.loads(page.model_dump_json())


def test_a_v09a_connection_has_no_price():
    ov = c.ModelOverride.model_validate({"id": "m", "caps": ["chat"], "hidden": True})
    assert ov.price is None
    c.ConnectionIn.model_validate({"name": "x", "kind": "openai", "base_url": "http://h", "models": [{"id": "m"}]})


# ------------------------------------------------------------------ search, topics, patches


def test_question_query_defaults_and_bounds():
    q = c.QuestionQuery()
    assert (q.sort, q.limit, q.find) == ("relevance", 50, None)
    for bad in ({"limit": 0}, {"limit": 101}, {"year_from": 1900}, {"sort": "random"}, {"qtype": "essay"},
                {"typo": 1}):
        with pytest.raises(ValidationError):
            c.QuestionQuery.model_validate(bad)


def test_hl_is_pairs_of_ints():
    row = {"id": 1, "paper_id": "p", "ord": 0, "label": "1", "qtype": "blank", "excerpt": "二面角", "prep": "none",
           "hl": [[0, 3]]}
    assert c.QuestionSummary.model_validate(row).hl == [(0, 3)]
    with pytest.raises(ValidationError):
        c.QuestionSummary.model_validate({**row, "hl": [[0, 1, 2]]})


def test_question_patch_fields_set_and_clear():
    p = c.QuestionPatch.model_validate({"difficulty": None})
    assert "difficulty" in p.model_fields_set and p.difficulty is None
    assert c.QuestionPatch().model_fields_set == set()
    for bad in ({"qtype": None}, {"difficulty": 4}, {"tags_add": ["a"] * 21}):
        with pytest.raises(ValidationError):
            c.QuestionPatch.model_validate(bad)


def test_topic_tree_is_recursive():
    tree = c.TopicNode.model_validate({"id": "math", "name": "数学", "children": [
        {"id": "math.solid", "name": "立体几何", "children": [{"id": "math.solid.dihedral", "name": "二面角",
                                                              "kinds": ["solid3d"]}]}]})
    assert tree.children[0].children[0].kinds == ["solid3d"]
    with pytest.raises(ValidationError):
        c.TopicNode.model_validate({"id": "x", "name": "x", "kinds": ["hologram"]})
    assert "children?: TopicNode[];" in ts_interface("TopicNode")
    jsonschema.validate(json.loads(tree.model_dump_json()), schema("topic-node"))


# ------------------------------------------------------------------ queue


def test_prep_request_needs_exactly_one_target():
    assert c.PrepRequest(question_ids=[1, 2]).only_missing is True
    assert c.PrepRequest(paper_id="pp0123456789ab").force is False
    for bad in ({}, {"question_ids": [1], "paper_id": "pp"}, {"question_ids": []}, {"question_ids": list(range(2001))}):
        with pytest.raises(ValidationError):
            c.PrepRequest.model_validate(bad)


def test_queue_cancel_needs_exactly_one_target():
    c.QueueCancel(batch_id="pb0123456789ab")
    for bad in ({}, {"batch_id": "a", "paper_id": "b"}):
        with pytest.raises(ValidationError):
            c.QueueCancel.model_validate(bad)


def test_cost_units_and_amounts():
    assert c.Cost(amount=0, unit="wtok").unit == "wtok"
    for bad in ({"amount": -1, "unit": "cny"}, {"amount": 1, "unit": "usd"}):
        with pytest.raises(ValidationError):
            c.Cost.model_validate(bad)


def test_queue_patch_bounds():
    assert c.QueuePatch().model_fields_set == set()
    for bad in ({"concurrency": 0}, {"concurrency": 5}, {"daily_cap": 0}, {"daily_cap": cost()}):
        with pytest.raises(ValidationError):
            c.QueuePatch.model_validate(bad)


def test_queue_state_defaults_and_reasons():
    s = c.QueueState(today=cost(0), daily_cap=cost(30), priced=True)
    assert (s.paused, s.concurrency, s.jobs, s.batches, s.pause_reason) == (False, 2, [], [], None)
    for reason in ("user", "model_auth", "model_not_configured", "budget", "rate_limited"):
        assert c.QueueState(today=cost(0), daily_cap=cost(30), priced=True, paused=True, pause_reason=reason)
    with pytest.raises(ValidationError):
        c.QueueState(today=cost(0), daily_cap=cost(30), priced=True, pause_reason="tired")


def test_prep_estimate_requires_every_number():
    full = {"selected": 1, "skipped": 0, "reused": 0, "to_prep": 1, "per_lesson": cost(0.3), "history": 0,
            "total": cost(0.3), "cap": cost(0.45), "today": cost(0), "daily_cap": cost(30), "over_daily": False,
            "priced": True}
    c.PrepEstimate.model_validate(full)
    for key in full:
        with pytest.raises(ValidationError):
            c.PrepEstimate.model_validate({k: v for k, v in full.items() if k != key})


def test_model_price():
    p = c.ModelPrice(input=2, output=8)
    assert (p.cache_read, p.cache_write, p.tts_chars) == (None, None, None)
    ov = c.ModelOverride(id="m", price=p)
    assert c.ModelOverride.model_validate(json.loads(ov.model_dump_json())).price == p
    with pytest.raises(ValidationError):
        c.ModelPrice(input=-1, output=1)
    with pytest.raises(ValidationError):
        c.ModelPrice.model_validate({"input": 1})


# ------------------------------------------------------------------ generated files


def test_new_roots_exist_and_ts_mentions_them():
    for stem in ("question-query", "question-patch", "topic-node", "prep-request", "prep-estimate", "prep-queued",
                 "queue-state", "queue-patch", "queue-cancel"):
        assert stem in gen.ROOTS and (SCHEMA / f"{stem}.schema.json").exists()
    assert "price?: ModelPrice | null;" in ts_interface("ModelOverride")
    assert "similar?: number | null;" in ts_interface("QuestionSummary")
    assert "daily_cap: Cost;" in ts_interface("QueueState")
    assert "unit: CostUnit;" in ts_interface("Cost")


def test_generated_files_are_fresh():
    stale = [p for p, t in gen.build().items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    assert not stale


# ------------------------------------------------------------------ the handoff's examples


def test_handoff_examples_are_valid():
    ex = examples(HANDOFF)
    assert {n for n, _ in ex} >= {"QuestionPage", "QuestionQuery", "QuestionPatch", "TopicNode", "PrepRequest",
                                  "PrepEstimate", "PrepQueued", "QueueState", "QueuePatch", "QueueCancel",
                                  "ModelOverride"}
    for name, raw in ex:
        model = getattr(c, name)
        model.model_validate(raw)
        root = {"QuestionPage": "question-page", "QuestionQuery": "question-query", "QuestionPatch": "question-patch",
                "TopicNode": "topic-node", "PrepRequest": "prep-request", "PrepEstimate": "prep-estimate",
                "PrepQueued": "prep-queued", "QueueState": "queue-state", "QueuePatch": "queue-patch",
                "QueueCancel": "queue-cancel"}.get(name)
        if root:
            jsonschema.validate(raw, schema(root))
