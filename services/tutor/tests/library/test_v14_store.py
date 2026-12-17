"""v1.4 WP14-0 (docs/V14-ARCH.md §4.1–§4.5, §6.1, §9.2): contracts, storage and names for the question pipeline.

- ``library.db`` migration 0006: a version-5 file goes to version 6 with its rows untouched; a second run changes
  nothing; ``LibraryDB`` reads version 6 only.
- ``gen_batches`` / ``gen_keys``: a gen paper is an ordinary paper (``PaperSource`` gen), its keys go with it, and no
  key column or value shows in ``QuestionSummary`` / ``QuestionDetail`` or the search index.
- No route returns ``secret_json`` or a generated key (every GET route of the real app is walked, with a practice
  session and a gen question in place).
- Contracts: ``AgentMode`` / ``ChatStatus`` practice, practice cards and the set card, ``PracticeRequest``,
  ``TurnCreate.practice`` / ``followup``; v1.3 payloads keep their bytes; the generated files are fresh.
- Spend scope ``practice`` under the tutoring cap; request names ``agent_practice`` / ``agent_practice_followup``;
  the lesson prompt digest; ``docs/V14-ARCH.md`` in the name guard's roots.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from contracts import (AgentEvent, AgentPracticeSet, AgentQuiz, ChatMessage, ChatSession, ChatSessionCreate,
                       MessageExtra, PracticeRequest, QuestionAnswer, QuestionDetail, QuestionQuery, QuestionSummary,
                       TurnCreate)
from contracts.library import Cost, PaperSummary, SplitOption, SplitQuestion
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from tutor.library import db as dbmod
from tutor.library.db import MIGRATIONS_DIR, SCHEMA_VERSION, LibraryDB, MigrationError, latest_version, migrate
from tutor.library.store import LibraryStore

ROOT = Path(__file__).resolve().parents[4]
SECRET = "ZQXkey7781"  # a word only the keys hold: no response may contain it
SECRET_EXPL = "解析只在服务端七七八一"
EVENTS = TypeAdapter(AgentEvent)
KEY_COLUMNS = {"up_type", "answer", "explanation", "verify", "verified", "grader", "issues_json", "ref_question_id"}


# ---------------------------------------------------------------- helpers


def v5_folder(tmp_path: Path) -> Path:
    """The migrations as v1.3 shipped them (0001…0005)."""
    folder = tmp_path / "migs-v5"
    folder.mkdir()
    for mg in sorted(MIGRATIONS_DIR.glob("000[1-5]_*.sql")):
        shutil.copy(mg, folder / mg.name)
    assert len(list(folder.glob("*.sql"))) == 5
    return folder


def schema(path: Path) -> dict[str, list[str]]:
    conn = sqlite3.connect(path)
    try:
        objs = conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('table', 'index') "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
        out = {}
        for kind, name in objs:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({name})")] if kind == "table" else []
            out[f"{kind}:{name}"] = cols
        return out
    finally:
        conn.close()


def dump(path: Path, tables: list[str]) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}
    finally:
        conn.close()


def question(text: str, options: list[tuple[str, str]] = (), qtype: str = "choice", label: str = "1") -> SplitQuestion:
    return SplitQuestion(key="q" + label, label=label, qtype=qtype, text=text, regions=[], confidence=1.0,
                         options=[SplitOption(label=a, text=b) for a, b in options])


def gen_set(store: LibraryStore, *, session_id: str = "s0123456789ab", learner_id: str | None = "l1") -> tuple[str, int]:
    """A generated set as WP14-2 will store it: a gen paper (ready), one question with options, its key."""
    pid = "pp" + "a1b2c3d4e5f6"
    store.create_paper(pid, title="练习 · 等差数列 · 12-17", source="gen", sha=None, files=[], items=[], bid="")
    store.set_paper(pid, status="ready")
    qid = store.add_question(pid, 0, question("已知等差数列 $a_3=5$，$a_7=13$，则 $S_9$ 等于多少？",
                                              [("A", "72"), ("B", "81"), ("C", "90"), ("D", "99")]), None, 0)
    with store.db.connect() as conn:
        conn.execute("INSERT INTO gen_batches (id, paper_id, learner_id, session_id, mode, topic, topic_ids_json, "
                     "requested, completed, failed, prompt_sha, model, created_at) "
                     "VALUES ('gb0123456789ab', ?, ?, ?, 'custom', '等差数列', '[\"math.seq.arith\"]', 5, 1, 4, "
                     "'0123456789abcdef', 'mock:m', ?)", (pid, learner_id, session_id, time.time()))
        conn.execute("INSERT INTO gen_keys (question_id, up_type, answer, explanation, verify, verified, grader) "
                     "VALUES (?, 'choice', ?, ?, ?, 'ok', 'choice')", (qid, SECRET, SECRET_EXPL, f"S_9 = {SECRET}"))
    return pid, qid


# ---------------------------------------------------------------- migration 0006


def test_a_v5_library_goes_to_v6_with_its_rows_untouched_and_a_second_run_changes_nothing(tmp_path):
    path = tmp_path / "data" / "library.db"
    old = v5_folder(tmp_path)
    assert migrate(path, old) == 5
    store = LibraryStore(LibraryDB(path, old))
    store.create_paper("pp000000000001", title="某卷", source="upload", sha="f" * 64, files=[], items=[], bid="")
    qid = store.add_question("pp000000000001", 0, question("求二面角的大小。", qtype="answer"), None, 1)
    with store.db.connect() as conn:
        conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, '60°', 'key_section')", (qid,))
        conn.execute("INSERT OR IGNORE INTO tags (question_id, topic_id, source) VALUES (?, 'math.solid.dihedral', 'rule')",
                     (qid,))
    old_tables = ["papers", "questions", "answers", "tags", "question_opts"]
    before, before_schema = dump(path, old_tables), schema(path)

    assert latest_version() == SCHEMA_VERSION == 6
    assert migrate(path) == 6
    after_schema = schema(path)
    assert dump(path, old_tables) == before
    added = {k: v for k, v in after_schema.items() if k not in before_schema}
    assert {k: v for k, v in after_schema.items() if k in before_schema} == before_schema  # nothing old changed
    assert added["table:gen_batches"] == ["id", "paper_id", "learner_id", "session_id", "mode", "topic",
                                          "topic_ids_json", "point_ref", "mimic_of_json", "requested", "completed",
                                          "failed", "prompt_sha", "model", "created_at"]
    assert added["table:gen_keys"] == ["question_id", "up_type", "answer", "explanation", "verify", "verified",
                                       "grader", "issues_json", "ref_question_id"]
    assert {k for k in added if k.startswith("index:")} == {"index:idx_gen_batches_paper", "index:idx_gen_batches_learner",
                                                            "index:idx_gen_batches_session", "index:idx_gen_keys_ref"}
    assert (path.parent / "library.db.bak-v5").exists()

    assert migrate(path) == 6  # second run: nothing to do
    assert schema(path) == after_schema and dump(path, old_tables) == before
    # the SQL itself is idempotent too (a process that raced the first run)
    conn = sqlite3.connect(path)
    for stmt in dbmod._statements((MIGRATIONS_DIR / "0006_generated.sql").read_text(encoding="utf-8")):
        conn.execute(stmt)
    conn.close()
    assert schema(path) == after_schema
    assert LibraryDB(path).ensure() == SCHEMA_VERSION


def test_library_db_reads_its_own_version_only(tmp_path, monkeypatch):
    path = tmp_path / "library.db"
    assert LibraryDB(path).ensure() == 6
    monkeypatch.setattr(dbmod, "SCHEMA_VERSION", 7)  # as if a migration file were missing
    with pytest.raises(MigrationError):
        LibraryDB(path).ensure()
    # a test's own folder is not held to it
    assert LibraryDB(tmp_path / "other.db", v5_folder(tmp_path)).ensure() == 5


# ---------------------------------------------------------------- gen papers and keys


def test_a_gen_paper_is_an_ordinary_paper_and_its_keys_go_with_it(tmp_path):
    store = LibraryStore(LibraryDB(tmp_path / "library.db"))
    pid, qid = gen_set(store)
    summary = store.paper_summary(pid)
    assert isinstance(summary, PaperSummary) and summary.source == "gen" and summary.status == "ready"
    assert [p.id for p in store.list_papers(source="gen").items] == [pid]
    detail = store.paper_detail(pid)
    assert detail is not None and [q.id for q in detail.questions] == [qid]
    assert [o.label for o in detail.questions[0].options] == ["A", "B", "C", "D"]

    store.delete_paper(pid)  # 「整批可删」: the batch row and the keys go too
    with store.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM gen_keys").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM gen_batches").fetchone()[0] == 0


def test_no_key_column_or_value_shows_in_question_payloads_or_search(tmp_path):
    store = LibraryStore(LibraryDB(tmp_path / "library.db"))
    pid, qid = gen_set(store)
    assert not KEY_COLUMNS - {"answer"} & (set(QuestionSummary.model_fields) | set(QuestionDetail.model_fields))
    payloads = [store.question_detail(qid, answer=True), store.question_detail(qid),
                store.paper_detail(pid), store.list_questions(paper=pid),
                store.search_questions(QuestionQuery(find="等差数列"))]
    for p in payloads:
        text = p.model_dump_json()
        assert SECRET not in text and SECRET_EXPL not in text and "S_9 =" not in text
    assert store.question_detail(qid, answer=True).answer is None  # gen keys are not printed answers
    found = store.search_questions(QuestionQuery(find="等差数列"))
    assert [q.id for q in found.items] == [qid]
    assert store.search_questions(QuestionQuery(find=SECRET)).items == []
    assert store.search_questions(QuestionQuery(find="解析只在服务端")).items == []
    row = json.loads(found.items[0].model_dump_json())
    assert row.get("generated", True) is True and row.get("key_status", "ok") == "ok"  # filled by WP14-2's summary
    # an ordinary question's summary keeps its old bytes
    store.create_paper("pp000000000001", title="某卷", source="upload", sha="f" * 64, files=[], items=[], bid="")
    old = store.add_question("pp000000000001", 0, question("求二面角的大小。", qtype="answer"), None, 1)
    row = json.loads(store.question_detail(old).model_dump_json())
    assert "generated" not in row and "key_status" not in row


# ---------------------------------------------------------------- no route returns a key


def test_no_route_returns_secret_json_or_a_generated_key(tmp_path):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    app = create_app(load_settings(data_dir=tmp_path / "data", tts="silent"))
    with TestClient(app) as c:
        sessions = app.state.sessions
        library: LibraryStore = app.state.library.store
        sid = sessions.create(None, None, None, "等差数列 · 练习", mode="practice")["id"]
        pid, qid = gen_set(library, session_id=sid)
        req = MessageExtra(practice=PracticeRequest(topic="等差数列", count=5))
        sessions.add_message(sid, "user", "practice_req", "出一组题", extra_json=req.model_dump_json())
        card = MessageExtra.model_validate({"turn_id": "t1", "card": {
            "kind": "practice", "question_id": "pq1", "prompt": "$S_9$ 等于多少？", "question_type": "choice",
            "options": [{"label": "A", "body": "72"}, {"label": "B", "body": "81"}], "grader": "choice",
            "set_id": "gb0123456789ab", "index": 1, "total": 5, "library_question_id": qid, "verified": True}})
        msg = sessions.add_message(sid, "tutor", "practice", "", extra_json=card.model_dump_json(),
                                   secret_json=json.dumps({"pq1": {"answer": SECRET, "explanation": SECRET_EXPL}}))
        done = MessageExtra.model_validate({"turn_id": "t1", "card": {
            "kind": "practice_set", "set_id": "gb0123456789ab", "mode": "custom", "topic": "等差数列",
            "requested": 5, "completed": 1, "failed": 4, "question_ids": ["pq1"], "paper_id": pid}})
        sessions.add_message(sid, "tutor", "practice_set", "", extra_json=done.model_dump_json())

        detail = c.get(f"/api/sessions/{sid}")
        assert detail.status_code == 200
        shown = [m for m in detail.json()["messages"] if m["id"] == msg["id"]][0]
        assert shown["kind"] == "practice" and shown["extra"]["card"]["index"] == 1
        assert ChatMessage.model_validate(shown).extra.card.kind == "practice"
        assert {m["kind"] for m in detail.json()["messages"]} >= {"practice_req", "practice", "practice_set"}

        def walk(routes):
            for r in routes:
                if type(r).__name__ == "_IncludedRouter":
                    yield from walk(r.original_router.routes)
                else:
                    yield r

        lid = app.state.learners.default_id()
        params = {"session_id": sid, "sid": sid, "lesson_id": "p01", "lid": lid, "qid": str(qid), "pid": pid}
        seen = 0
        for route in walk(app.routes):
            path = getattr(route, "path", "")
            if "GET" not in (getattr(route, "methods", None) or ()) or path.endswith("/events") \
                    or path in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"):
                continue
            url = re.sub(r"\{(\w+)(?::path)?\}", lambda m: params.get(m.group(1), "1"), path)
            for query in ("", "?q=等差数列", "?answer=1", "?find=等差数列", "?source=gen"):
                r = c.get(url + query)
                assert SECRET not in r.text and SECRET_EXPL not in r.text, url + query
                assert "secret_json" not in r.text and "gen_keys" not in r.text, url + query
            seen += 1
        assert seen >= 30
        q = c.get(f"/api/library/questions/{qid}?answer=1")
        assert q.status_code == 200 and q.json()["id"] == qid


# ---------------------------------------------------------------- contracts


def test_practice_mode_status_and_message_kinds():
    assert ChatSessionCreate.model_validate({"mode": "practice"}).mode == "practice"
    with pytest.raises(ValidationError):
        ChatSessionCreate.model_validate({"mode": "practice", "path_id": "p-1"})
    s = ChatSession(id="s1", title="练习", created_at=1, updated_at=2, status="practice")
    assert json.loads(s.model_dump_json())["status"] == "practice"
    for kind in ("practice_req", "practice", "practice_set"):
        ChatMessage(id=1, role="tutor", kind=kind, created_at=1)


def test_practice_request_sources():
    r = PracticeRequest.model_validate({"topic": "等差数列"})
    assert (r.mode, r.count, r.question_types, r.difficulty) == ("custom", 5, [], None)
    assert json.loads(r.model_dump_json()) == {"mode": "custom", "topic": "等差数列", "topic_ids": [],
                                               "question_ids": [], "count": 5, "question_types": []}
    PracticeRequest.model_validate({"topic_ids": ["math.seq.arith"], "point_ref": {"path_id": "p1", "point_id": "k2"},
                                    "question_types": ["choice", "fill_in_blank"], "difficulty": "hard", "count": 10})
    PracticeRequest.model_validate({"mode": "mimic", "question_ids": [3, 4]})
    PracticeRequest.model_validate({"mode": "mimic", "paper_id": "pp0123456789ab"})
    PracticeRequest.model_validate({})  # an empty topic is the runtime's topic_required, not a 422
    for bad in ({"mode": "mimic"}, {"mode": "mimic", "question_ids": [1], "paper_id": "pp1"},
                {"question_ids": [1]}, {"paper_id": "pp1"}, {"count": 11}, {"count": 0},
                {"question_types": ["coding"]}, {"difficulty": "extreme"}, {"topic": "x" * 201},
                {"mode": "mimic", "question_ids": list(range(11))}, {"answer": "B"}):
        with pytest.raises(ValidationError):
            PracticeRequest.model_validate(bad)


def test_turn_create_practice_and_followup_keep_old_bytes():
    assert json.loads(TurnCreate(text="x").model_dump_json()) == {"text": "x"}
    assert json.loads(TurnCreate.model_validate({"quiz": {"question_id": "q1", "answer": "B"}}).model_dump_json()) == \
        {"text": "", "quiz": {"question_id": "q1", "answer": "B"}}
    t = TurnCreate.model_validate({"practice": {"topic": "等差数列", "count": 3}})
    assert t.practice is not None and t.practice.count == 3 and t.followup is None
    f = TurnCreate.model_validate({"text": "为什么公差是 2", "followup": "pq2"})
    assert f.followup == "pq2"
    for bad in ({"followup": "pq2"}, {"text": " ", "followup": "pq2"},
                {"quiz": {"question_id": "q1", "answer": "B"}, "practice": {"topic": "x"}},
                {"text": "x", "followup": "pq2", "quiz": {"question_id": "q1"}},
                {"text": "x", "followup": ""}):
        with pytest.raises(ValidationError):
            TurnCreate.model_validate(bad)


def test_practice_cards_have_no_place_for_an_answer_and_round_trip():
    answer_words = {"answer", "correct_answer", "expected", "key", "secret", "explanation", "verify"}
    assert not set(AgentQuiz.model_fields) & answer_words
    assert not set(AgentPracticeSet.model_fields) & answer_words
    with pytest.raises(ValidationError):
        AgentQuiz.model_validate({"kind": "practice", "question_id": "q", "prompt": "?", "question_type": "short",
                                  "grader": "judge", "explanation": "…"})
    old = AgentQuiz.model_validate({"kind": "check", "question_id": "c1", "prompt": "?", "question_type": "short",
                                    "grader": "judge"})
    assert set(json.loads(old.model_dump_json())) == {"kind", "question_id", "prompt", "question_type", "options",
                                                      "grader", "verified"}  # v1.3 bytes
    samples = [
        {"t": "turn", "seq": 0, "turn_id": "t1", "message_id": 5, "mode": "practice"},
        {"t": "stage", "seq": 1, "stage": "planning", "state": "start"},
        {"t": "progress", "seq": 2, "label": "第 1/5 题", "done": 1, "total": 5},
        {"t": "card", "seq": 3, "message_id": 9, "card": {
            "kind": "practice", "question_id": "pq1", "prompt": "$S_9$ = ?", "question_type": "choice",
            "options": [{"label": "A", "body": "72"}], "grader": "choice", "set_id": "gb0123456789ab", "index": 1,
            "total": 5, "library_question_id": 12, "verified": True}},
        {"t": "card", "seq": 4, "message_id": 10, "card": {
            "kind": "practice_set", "set_id": "gb0123456789ab", "mode": "mimic", "requested": 3, "completed": 2,
            "failed": 1, "skipped": 2, "question_ids": ["pq1", "pq2"], "paper_id": "pp0123456789ab",
            "paper_title": "练习 · 等差数列 · 12-17"}},
        {"t": "error", "seq": 5, "code": "plan_unusable"},
        {"t": "error", "seq": 6, "code": "topic_required"},
        {"t": "error", "seq": 7, "code": "mimic_empty"},
        {"t": "error", "seq": 8, "code": "quiz_failed"},
        {"t": "done", "seq": 9, "reason": "budget"},
    ]
    for raw in samples:
        ev = EVENTS.validate_python(raw)
        assert EVENTS.validate_json(EVENTS.dump_json(ev)) == ev
    with pytest.raises(ValidationError):
        EVENTS.validate_python({"t": "card", "seq": 0, "card": {"kind": "practice", "question_id": "q", "prompt": "?",
                                                                "question_type": "choice", "grader": "choice",
                                                                "index": 0}})


def test_library_contract_additions_are_optional():
    s = QuestionSummary(id=1, paper_id="pp1", ord=0, label="1", qtype="choice", excerpt="…", prep="none",
                        generated=True, key_status="ok")
    assert json.loads(s.model_dump_json())["key_status"] == "ok"
    with pytest.raises(ValidationError):
        QuestionSummary(id=1, paper_id="pp1", ord=0, label="1", qtype="choice", excerpt="…", prep="none",
                        key_status="maybe")
    a = QuestionAnswer(text="60°", source="key_section")
    assert json.loads(a.model_dump_json()) == {"text": "60°", "source": "key_section"}
    assert QuestionAnswer(text="81", source="gen", explanation="…").explanation == "…"
    assert QuestionQuery.model_validate({"generated": True}).generated is True


def test_generated_contracts_are_fresh():
    from contracts import gen

    for path, text in gen.build().items():
        assert path.exists() and path.read_text(encoding="utf-8") == text, f"stale: {path.name} (run pnpm gen:contracts)"


# ---------------------------------------------------------------- spend, request names, prompt digest, names


def test_practice_spend_shares_the_tutoring_cap(tmp_path):
    from tutor.library.spend import AGENT_SCOPES, SCOPES, Spend

    assert "practice" in SCOPES and AGENT_SCOPES == ("chat", "mastery", "practice")
    spend = Spend(LibraryDB(tmp_path / "library.db"), clock=lambda: 1_800_000_000.0)
    spend.add("job", "1", Cost(amount=100.0, unit="wtok"))
    spend.add("chat", "s0123456789ab", Cost(amount=40.0, unit="wtok"))
    spend.add("practice", "s0123456789ac", Cost(amount=37.0, unit="wtok"))
    assert spend.day_total("wtok") == 100.0  # the prep cap does not see practice
    assert spend.agent_total("wtok") == 77.0
    assert spend.scope_total("practice", "wtok", ref="s0123456789ac") == 37.0


def test_practice_request_names_map_to_the_answerer():
    from typing import get_args

    from tutor.modelport import ModelRequest
    from tutor.providers.base import REQUEST_ROLE, ROLE_CAPS

    assert REQUEST_ROLE["agent_practice"] == REQUEST_ROLE["agent_practice_followup"] == "answerer"
    assert set(get_args(ModelRequest.model_fields["role"].annotation)) == set(REQUEST_ROLE)
    assert set(REQUEST_ROLE.values()) <= set(ROLE_CAPS)  # no new provider role
    for name in ("agent_practice", "agent_practice_followup"):
        ModelRequest(role=name, system="s", messages=[])


def test_prompt_digest_unchanged_and_v14_in_the_name_roots():
    digest = hashlib.sha256((ROOT / "services/tutor/tutor/prep/prompts/__init__.py").read_bytes()).hexdigest()
    assert digest.startswith("714c68c6afc39cb7")
    names = (ROOT / "scripts" / "check-names.py").read_text(encoding="utf-8")
    assert '"docs/V14-ARCH.md"' in names
