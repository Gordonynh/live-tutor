"""v0.9c contracts (WP9-I0; docs/V09-ARCH.md §3.6, §3.7, §5.3, §9.3, §10.3; handoff docs/handoff/V09-I0.md): review
edits of a split (``SplitEdit``, ``SplitEditRequest``, ``SplitEditApply``, ``SplitUndo``, ``SplitAssist``),
``answer_check`` and the library migration ``0004_review``."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"
HANDOFF = ROOT / "docs" / "handoff" / "V09-I0.md"
OLD_HANDOFFS = [ROOT / "docs" / "handoff" / n for n in ("V09-0.md", "V09-E0.md")]
NEW_KEYS = {"answer_check", "base_rev"}

EDIT = TypeAdapter(c.SplitEdit)


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def ts_interface(name: str) -> str:
    return TS.read_text(encoding="utf-8").split(f"export interface {name} {{", 1)[1].split("\n}", 1)[0]


def examples(path: Path) -> list[tuple[str, dict]]:
    return [(n, json.loads(b)) for n, b in re.findall(r"<!-- example: (\w+) -->\s*```json\n(.*?)```",
                                                      path.read_text(encoding="utf-8"), re.S)]


def keys_deep(obj: object) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in keys_deep(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in keys_deep(v)}
    return set()


ROW = {"id": 1, "paper_id": "pp0123456789ab", "ord": 0, "label": "1", "qtype": "choice", "excerpt": "x", "prep": "none"}


def plan(**kw) -> dict:
    q = {"key": "q1", "label": "1", "qtype": "answer", "text": "求 x。",
         "regions": [{"page": 0, "rect": [0.1, 0.1, 0.9, 0.3], "lines": ["p0.L1"]}], "confidence": 0.6}
    return {"paper_id": "pp0123456789ab", "rev": 1, "author": "rule", "pages": [{"n": 0, "confidence": 0.6}],
            "sections": [], "questions": [q], **kw}


# ------------------------------------------------------------------ backward compatibility


@pytest.mark.parametrize("path", OLD_HANDOFFS, ids=lambda p: p.name)
def test_older_examples_round_trip_byte_identical(path: Path):
    ex = examples(path)
    assert ex
    for name, raw in ex:
        model = getattr(c, name)
        out = model.model_validate(raw).model_dump_json()
        assert not (NEW_KEYS & keys_deep(json.loads(out))), name
        if name != "QuestionPatch":  # a patch is sent with only the fields set; its full dump writes qtype: null
            assert model.model_validate_json(out).model_dump_json() == out


def test_question_rows_without_answer_check_keep_their_bytes():
    q = c.QuestionSummary.model_validate(ROW)
    assert q.answer_check is None and "answer_check" not in json.loads(q.model_dump_json())
    d = c.QuestionDetail(**q.model_dump(), paper_title="卷", text="x")  # how the store builds a detail
    assert "answer_check" not in json.loads(d.model_dump_json())
    s = c.QuestionState(id=1, prep="ready", lesson_id="l1")
    assert s.model_dump_json() == '{"id":1,"prep":"ready","lesson_id":"l1","reason":null}'


def test_split_plan_without_base_rev_keeps_its_bytes():
    p = c.SplitPlan.model_validate(plan())
    out = p.model_dump_json()
    assert "base_rev" not in out
    assert c.SplitPlan.model_validate_json(out).model_dump_json() == out


# ------------------------------------------------------------------ answer_check


@pytest.mark.parametrize("value", ["agree", "differ", "unknown"])
def test_answer_check_round_trips(value: str):
    s = c.QuestionState(id=3, prep="ready", lesson_id="l1", answer_check=value)
    out = s.model_dump_json()
    assert json.loads(out)["answer_check"] == value
    assert c.QuestionState.model_validate_json(out) == s
    jsonschema.validate(json.loads(out), schema("question-state"))
    q = c.QuestionSummary.model_validate({**ROW, "answer_check": value})
    assert c.QuestionSummary.model_validate_json(q.model_dump_json()).answer_check == value


def test_answer_check_values_are_closed():
    with pytest.raises(ValidationError):
        c.QuestionState(id=1, prep="ready", answer_check="right")
    with pytest.raises(ValidationError):
        c.QuestionSummary.model_validate({**ROW, "answer_check": "check"})


def test_answer_check_is_in_every_question_view():
    for name in ("QuestionSummary", "QuestionDetail", "QuestionState"):
        assert "answer_check?: AnswerCheck | null;" in ts_interface(name)
    assert 'export type AnswerCheck = "agree" | "differ" | "unknown";' in TS.read_text(encoding="utf-8")


# ------------------------------------------------------------------ split edits


EDITS = [
    {"op": "merge", "question": "q16", "next": "q17"},
    {"op": "split", "question": "q3", "before": "p1.L12"},
    {"op": "split", "question": "q3", "before": "p1.L12", "label": "4"},
    {"op": "recrop", "question": "q5", "region": 0, "page": 2, "rect": [0.05, 0.4, 0.5, 0.72]},
    {"op": "recrop", "question": "q5", "page": 3, "rect": [0.05, 0.0, 0.5, 0.2]},
    {"op": "mark", "lines": ["p2.L30", "p2.L31"], "to": "answer", "question": "q5"},
    {"op": "mark", "lines": ["p2.L32"], "to": "question", "question": "q6"},
    {"op": "mark", "lines": ["p0.L1"], "to": "ignore"},
    {"op": "redact", "page": 0, "rect": [0.6, 0.02, 0.98, 0.08]},
    {"op": "relabel", "question": "q7", "label": "18"},
    {"op": "relabel", "question": "q7", "section": None},
    {"op": "relabel", "question": "q7", "qtype": "blank", "section": 1},
    {"op": "confirm", "pages": [0, 1]},
]


@pytest.mark.parametrize("raw", EDITS, ids=lambda r: r["op"])
def test_each_edit_round_trips(raw: dict):
    e = EDIT.validate_python(raw)
    assert type(e).__name__ == "Split" + raw["op"].capitalize()
    out = EDIT.dump_json(e)
    assert EDIT.validate_json(out) == e
    req = c.SplitEditRequest(base_rev=4, edits=[e])
    back = c.SplitEditRequest.model_validate_json(req.model_dump_json())
    assert back == req and back.model_dump_json() == req.model_dump_json()
    jsonschema.validate(json.loads(req.model_dump_json()), schema("split-edit-request"))


def test_relabel_writes_only_what_it_changes():
    e = EDIT.validate_python({"op": "relabel", "question": "q7", "section": None})
    assert e.model_fields_set == {"op", "question", "section"}
    assert json.loads(EDIT.dump_json(e)) == {"op": "relabel", "question": "q7", "section": None}  # null = clear
    e = c.SplitRelabel(op="relabel", question="q7", label="18")
    assert e.model_dump_json() == '{"op":"relabel","question":"q7","label":"18"}'
    req = c.SplitEditRequest(base_rev=1, edits=[e])
    assert c.SplitEditRequest.model_validate_json(req.model_dump_json()) == req


@pytest.mark.parametrize("raw", [
    {"op": "glue", "question": "q1"},                                          # unknown op
    {"op": "merge", "question": "q1", "next": "q1"},                           # same question
    {"op": "merge", "question": "q1"},                                         # next missing
    {"op": "split", "question": "q1", "before": "L12"},                        # not a line id
    {"op": "split", "question": "q1", "before": "p1.fig2"},                    # a figure is not a line
    {"op": "recrop", "question": "q1", "page": 0, "rect": [0.5, 0.1, 0.4, 0.3]},  # x1 < x0
    {"op": "recrop", "question": "q1", "page": 0, "rect": [0.1, 0.1, 1.2, 0.3]},  # outside the page
    {"op": "recrop", "question": "q1", "page": 0, "rect": [0.1, 0.1, 0.1, 0.3]},  # empty
    {"op": "recrop", "question": "q1", "region": -1, "page": 0, "rect": [0.1, 0.1, 0.2, 0.3]},
    {"op": "mark", "lines": [], "to": "ignore"},                               # no lines
    {"op": "mark", "lines": ["p0.L1"], "to": "answer"},                        # answer of which question?
    {"op": "mark", "lines": ["p0.L1"], "to": "ignore", "question": "q1"},      # ignore takes no question
    {"op": "mark", "lines": ["p0.L1"], "to": "figure", "question": "q1"},
    {"op": "redact", "page": -1, "rect": [0.1, 0.1, 0.2, 0.2]},
    {"op": "relabel", "question": "q1"},                                       # nothing to change
    {"op": "relabel", "question": "q1", "label": None},                        # label cannot be cleared
    {"op": "relabel", "question": "q1", "qtype": None},                        # qtype cannot be cleared
    {"op": "relabel", "question": "q1", "label": ""},
    {"op": "relabel", "question": "", "label": "2"},
    {"op": "confirm", "pages": []},
    {"op": "merge", "question": "q1", "next": "q2", "extra": 1},               # unknown keys are errors
])
def test_bad_edits_are_refused(raw: dict):
    with pytest.raises(ValidationError):
        EDIT.validate_python(raw)


def test_edit_request_bounds():
    one = {"op": "confirm", "pages": [0]}
    with pytest.raises(ValidationError):
        c.SplitEditRequest.model_validate({"base_rev": 1, "edits": []})
    with pytest.raises(ValidationError):
        c.SplitEditRequest.model_validate({"base_rev": 0, "edits": [one]})
    with pytest.raises(ValidationError):
        c.SplitEditRequest.model_validate({"edits": [one]})
    with pytest.raises(ValidationError):
        c.SplitEditRequest.model_validate({"base_rev": 1, "edits": [one] * (c.SPLIT_EDITS_MAX + 1)})
    req = c.SplitEditRequest.model_validate({"base_rev": 7, "edits": EDITS})
    assert [e.op for e in req.edits] == [r["op"] for r in EDITS]  # order kept


def test_edit_apply_carries_a_plan_and_a_new_rev():
    body = c.SplitEditApply.model_validate({"plan": plan(), "edits": [EDITS[0]], "rev": 5})
    out = body.model_dump_json()
    assert c.SplitEditApply.model_validate_json(out).model_dump_json() == out
    jsonschema.validate(json.loads(out), schema("split-edit-apply"))
    assert c.SplitEditApply.model_validate({"plan": plan(), "edits": [EDITS[0]]}).rev is None
    edited = c.SplitPlan.model_validate(plan(rev=5, author="user", base_rev=1))
    assert json.loads(edited.model_dump_json())["base_rev"] == 1
    with pytest.raises(ValidationError):
        c.SplitPlan.model_validate(plan(base_rev=0))


def test_undo_and_assist():
    assert c.SplitUndo(base_rev=3).model_dump_json() == '{"base_rev":3}'
    with pytest.raises(ValidationError):
        c.SplitUndo(base_rev=0)
    assert c.SplitAssist(pages=[0, 2]).pages == [0, 2]
    with pytest.raises(ValidationError):
        c.SplitAssist(pages=[])


# ------------------------------------------------------------------ generated files and the handoff


def test_new_roots_exist_and_ts_mentions_them():
    for stem in ("split-edit-request", "split-edit-apply"):
        assert stem in gen.ROOTS and (SCHEMA / f"{stem}.schema.json").exists()
    ts = TS.read_text(encoding="utf-8")
    assert ("export type SplitEdit = SplitMerge | SplitSplit | SplitRecrop | SplitMark | SplitRedact | SplitRelabel "
            "| SplitConfirm;") in ts
    assert "export const SPLIT_KEEP = 20;" in ts
    assert "edits: SplitEdit[];" in ts_interface("SplitEditRequest")
    assert "base_rev?: number | null;" in ts_interface("SplitPlan")


def test_generated_files_are_fresh():
    stale = [p for p, t in gen.build().items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    assert not stale


def test_handoff_examples_are_valid():
    ex = examples(HANDOFF)
    assert {n for n, _ in ex} >= {"SplitEditRequest", "QuestionState", "SplitEditApply"}
    roots = {"SplitEditRequest": "split-edit-request", "SplitEditApply": "split-edit-apply",
             "QuestionState": "question-state"}
    for name, raw in ex:
        getattr(c, name).model_validate(raw)
        if name in roots:
            jsonschema.validate(raw, schema(roots[name]))


# ------------------------------------------------------------------ migration 0004_review


@pytest.fixture
def dbm():
    return pytest.importorskip("tutor.library.db")


def first(dbm, tmp_path: Path, upto: int) -> Path:
    folder = tmp_path / f"mig{upto}"
    folder.mkdir()
    for mg in dbm.load_migrations()[:upto]:
        shutil.copy(mg.path, folder / mg.path.name)
    return folder


def conn_of(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def test_0004_is_shipped(dbm):
    migs = dbm.load_migrations()
    assert (migs[3].version, migs[3].name) == (4, "review")
    assert dbm.latest_version() >= 4


def test_fresh_library_has_the_review_schema(dbm, tmp_path: Path):
    path = tmp_path / "library.db"
    assert dbm.migrate(path) == dbm.latest_version()
    conn = conn_of(path)
    assert columns(conn, "questions")[-1] == "answer_check"
    assert columns(conn, "split_edits") == ["paper_id", "rev", "base_rev", "edits_json", "created_at"]
    conn.close()


def test_a_v09b_library_upgrades_keeps_rows_and_is_idempotent(dbm, tmp_path: Path):
    path = tmp_path / "library.db"
    assert dbm.migrate(path, first(dbm, tmp_path, 3)) == 3  # what v0.9b / v1.0 / v1.1 ship
    conn = conn_of(path)
    conn.execute("INSERT INTO papers (id, source, split_rev, created_at, updated_at) "
                 "VALUES ('pp000000000001', 'upload', 1, 1, 1)")
    conn.execute("INSERT INTO split_revisions VALUES ('pp000000000001', 1, 'rule', ?, 1)",
                 (c.SplitPlan.model_validate(plan(paper_id="pp000000000001")).model_dump_json(),))
    qid = conn.execute("INSERT INTO questions (paper_id, ord, text, lesson_id, prep, created_at, updated_at) "
                       "VALUES ('pp000000000001', 0, '求 x。', 'l1', 'ready', 1, 1)").lastrowid
    conn.commit()
    before = columns(conn, "questions")
    conn.close()

    assert dbm.migrate(path) == dbm.latest_version()
    assert (tmp_path / "library.db.bak-v3").exists()
    conn = conn_of(path)
    assert columns(conn, "questions") == before + ["answer_check"]
    assert conn.execute("SELECT text, lesson_id, prep, answer_check FROM questions WHERE id = ?",
                        (qid,)).fetchone() == ("求 x。", "l1", "ready", None)
    raw = conn.execute("SELECT plan_json FROM split_revisions").fetchone()[0]
    assert c.SplitPlan.model_validate_json(raw).rev == 1
    conn.close()

    assert dbm.migrate(path) == dbm.latest_version()  # second run: nothing to do, no error
    assert dbm.migrate(path) == dbm.latest_version()
    conn = conn_of(path)
    assert columns(conn, "questions").count("answer_check") == 1
    conn.close()


def test_split_edits_follow_their_revision(dbm, tmp_path: Path):
    path = tmp_path / "library.db"
    dbm.migrate(path)
    conn = conn_of(path)
    conn.execute("INSERT INTO papers (id, source, created_at, updated_at) VALUES ('pp000000000001', 'upload', 1, 1)")
    for rev in (1, 2, 3):
        conn.execute("INSERT INTO split_revisions VALUES ('pp000000000001', ?, ?, '{}', 1)",
                     (rev, "rule" if rev == 1 else "user"))
    edits = json.dumps([EDITS[0]])
    conn.execute("INSERT INTO split_edits VALUES ('pp000000000001', 2, 1, ?, 2)", (edits,))
    conn.execute("INSERT INTO split_edits (paper_id, rev, base_rev, created_at) VALUES ('pp000000000001', 3, 2, 3)")
    assert conn.execute("SELECT edits_json FROM split_edits WHERE rev = 3").fetchone() == ("[]",)
    with pytest.raises(sqlite3.IntegrityError):  # an edit record needs its revision
        conn.execute("INSERT INTO split_edits VALUES ('pp000000000001', 9, 3, '[]', 4)")
    # pruning a revision drops its edit record; the base_rev of a kept one may then point at nothing
    conn.execute("DELETE FROM split_revisions WHERE paper_id = 'pp000000000001' AND rev = 2")
    assert conn.execute("SELECT rev, base_rev FROM split_edits").fetchall() == [(3, 2)]
    loaded = TypeAdapter(list[c.SplitEdit]).validate_json(edits)
    assert loaded[0].op == "merge"
    conn.execute("DELETE FROM papers WHERE id = 'pp000000000001'")  # the paper's cascade reaches here too
    assert conn.execute("SELECT COUNT(*) FROM split_edits").fetchone() == (0,)
    conn.close()
