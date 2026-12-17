"""v1.3 WP13-0 (docs/V13-ARCH.md §4.1, §4.3–§4.5, §9.2): contracts, storage and names for the agent loop.

- ``sessions.db``: ``messages.extra_json`` / ``secret_json``, ``sessions.mode`` / ``path_id`` and the table
  ``agent_turns`` added to a v1.2 database idempotently; old rows read exactly as before; turns go with their session.
- An old page that creates a session with only ``lesson_id`` gets what it got before (contract and route).
- No route returns anything of ``secret_json`` (every GET route of the real app is walked).
- ``ChatSessionCreate`` / ``ChatMessage`` / ``AgentEvent`` contracts; cards carry no expected answer.
- Spend scopes ``chat`` / ``mastery`` with the shared tutoring cap, apart from the prep day total.
- Request names ``agent_chat`` / ``agent_mastery`` / ``agent_aux``; the prompt digest the lesson keys hang on.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

import pytest
from contracts import (AgentEvent, AgentQuiz, ChatMessage, ChatSession, ChatSessionCreate, ChatSessionDetail,
                       MessageExtra, QuizReply, SessionLessonCreate, TurnCreate)
from contracts.library import Cost
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from tutor.sessions.api import build_session_router
from tutor.sessions.store import IMPORT_KEY, SessionStore

ROOT = Path(__file__).resolve().parents[4]
SECRET = "ZQX-secret-only-7781"  # a word only secret_json holds: no response may contain it
EVENTS = TypeAdapter(AgentEvent)


# ---------------------------------------------------------------- a sessions.db as v1.2 left it


def v12_db(path: Path) -> str:
    """sessions.db after v1.1 / v1.2 (board_json, no v1.3 columns or table): one lesson session with a Q&A."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', title_set INTEGER NOT NULL DEFAULT 0,
            lesson_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, preferences_json TEXT DEFAULT '{}',
            question_id INTEGER, learner_id TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, role TEXT NOT NULL, kind TEXT NOT NULL,
            content TEXT NOT NULL DEFAULT '', material_id TEXT, lesson_id TEXT, spoken INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL, board_json TEXT);
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """
    )
    sid = "s0123456789ab"
    conn.execute("INSERT INTO meta VALUES (?, '1')", (IMPORT_KEY,))
    conn.execute("INSERT INTO sessions (id, title, lesson_id, created_at, updated_at) VALUES (?, '四棱锥', 'p01', 1, 1)",
                 (sid,))
    rows = [("user", "problem", "求二面角", None, 1.0), ("tutor", "lesson", "", "p01", 1.0),
            ("user", "ask", "为什么 BD⊥AC？", None, 2.0), ("tutor", "answer", "因为底面是正方形。", None, 3.0)]
    for role, kind, text, lesson, at in rows:
        conn.execute("INSERT INTO messages (session_id, role, kind, content, lesson_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (sid, role, kind, text, lesson, at))
    conn.commit()
    conn.close()
    return sid


def schema(path: Path) -> dict[str, list[str]]:
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in tables if t != "sqlite_sequence"}
    finally:
        conn.close()


class NoLessons:
    def get(self, _id):
        return None


@pytest.fixture
def db(tmp_path):
    return tmp_path / "data" / "sessions.db"


def agent_message(store: SessionStore, sid: str) -> dict:
    """A check card whose expected answer is in secret_json (as WP13-5 / WP13-6 will write it)."""
    extra = MessageExtra.model_validate({"turn_id": "t1", "card": {
        "kind": "check", "question_id": "c1", "prompt": "$\\log_2 8$ 等于多少？", "question_type": "short",
        "grader": "judge"}})
    return store.add_message(sid, "tutor", "check", "", extra_json=extra.model_dump_json(),
                             secret_json=json.dumps({"c1": {"answer": SECRET}}))


# ---------------------------------------------------------------- storage


def test_old_db_gains_the_columns_and_the_table_idempotently(db):
    sid = v12_db(db)
    before = schema(db)
    assert "agent_turns" not in before
    old = SessionStore(db).messages(sid)
    after = schema(db)
    assert after["messages"] == before["messages"] + ["extra_json", "secret_json"]
    assert after["sessions"] == before["sessions"] + ["mode", "path_id"]
    assert after["agent_turns"] == ["turn_id", "session_id", "user_message_id", "status", "model_turn_json", "summary",
                                    "usage_json", "created_at", "updated_at"]
    for _ in range(2):  # restarts: nothing more is added, nothing fails, the rows read the same
        again = SessionStore(db)
        again.open()
        assert schema(db) == after
        assert again.messages(sid) == old
    # the old messages and session read exactly as v1.2 wrote them: no extra / secret keys
    assert [sorted(m) for m in old] == [["created_at", "id", "kind", "lesson_id", "material_id", "role", "spoken", "text"]] * 4
    row = SessionStore(db).get(sid)
    assert (row["mode"], row["path_id"]) == (None, None)


def test_agent_session_and_messages(db):
    store = SessionStore(db)
    hooked = []
    store.on_create = lambda *a: hooked.append(a) or 7
    chat = store.create(None, mode="chat")
    assert (chat["mode"], chat["path_id"], chat["lesson_id"]) == ("chat", None, None)
    assert store.messages(chat["id"]) == []  # no empty problem message for an agent session
    mastery = store.create(None, "带我学空间角", mode="mastery", path_id="p-1")
    assert (mastery["mode"], mastery["path_id"]) == ("mastery", "p-1")
    assert hooked == []  # an agent session's text is not a problem for 「零散题目」
    lesson = store.create("p01", "求二面角")
    assert lesson["mode"] is None and len(hooked) == 1

    msg = agent_message(store, chat["id"])
    assert msg["kind"] == "check" and msg["extra"]["card"]["question_id"] == "c1"
    assert "secret" not in json.dumps(msg) and SECRET not in json.dumps(msg)
    plain = store.add_message(chat["id"], "user", "chat", "什么是二面角？")
    assert "extra" not in plain
    card = store.add_message(chat["id"], "tutor", "lesson", "", lesson_id="p01",
                             extra_json=json.dumps({"card": {"kind": "lesson", "lesson_id": "p01", "prepared": True}}))
    assert card["lesson_id"] == "p01"
    # each message validates against ChatMessage as the api builds it
    for m in store.messages(chat["id"]):
        ChatMessage(**m)
    # secret_json is stored, searchable by nobody
    with store.connection() as conn:
        assert SECRET in conn.execute("SELECT secret_json FROM messages WHERE id = ?", (msg["id"],)).fetchone()[0]
    assert store.list(SECRET) == []


def test_turns_go_with_their_session(db):
    store = SessionStore(db)
    a = store.create(None, mode="chat", learner_id="k1")
    b = store.create(None, mode="chat", learner_id="k2")
    with store.connection() as conn:
        for tid, sid in (("t1", a["id"]), ("t2", a["id"]), ("t3", b["id"])):
            conn.execute("INSERT INTO agent_turns (turn_id, session_id, status, model_turn_json, created_at, updated_at)"
                         " VALUES (?, ?, 'done', '[]', 1, 1)", (tid, sid))
    assert store.delete(a["id"])
    assert store.reassign_learner("k2", delete=True) == 1
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_turns").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):  # a turn needs a session
            conn.execute("INSERT INTO agent_turns (turn_id, session_id, created_at, updated_at) VALUES ('x', 'nope', 1, 1)")


# ---------------------------------------------------------------- routes


def test_an_old_page_creates_a_lesson_session_as_before(db):
    payload = {"lesson_id": "p01", "text": "求二面角"}
    body = ChatSessionCreate.model_validate(payload)
    assert body.model_dump(mode="json", exclude_none=True) == payload
    assert json.loads(body.model_dump_json()) == {**payload, "material_id": None, "title": None}  # no mode / path_id keys

    class Ready:
        def get(self, _id):
            from contracts import LessonState
            return LessonState(id="p01", status="model")

    app = FastAPI()
    app.include_router(build_session_router(SessionStore(db), Ready()))
    with TestClient(app) as c:
        r = c.post("/api/sessions", json=payload)
        assert r.status_code == 200
        s = r.json()
        assert sorted(s) == ["created_at", "id", "lesson_id", "pinned", "status", "title", "updated_at"] or \
            sorted(s) == ["created_at", "id", "lesson_id", "pinned", "reason", "status", "title", "updated_at"]
        assert s["status"] == "preparing" and "path_id" not in s
        detail = c.get(f"/api/sessions/{s['id']}").json()
        assert [(m["role"], m["kind"]) for m in detail["messages"]] == [("user", "problem"), ("tutor", "lesson")]
        assert all("extra" not in m for m in detail["messages"])


def test_no_route_returns_secret_json(tmp_path):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    app = create_app(load_settings(data_dir=tmp_path / "data", tts="silent"))
    with TestClient(app) as c:
        store: SessionStore = app.state.sessions
        sid = store.create("p01", "求二面角")["id"]
        msg = agent_message(store, sid)
        lid = app.state.learners.default_id()
        detail = c.get(f"/api/sessions/{sid}")
        assert detail.status_code == 200
        shown = [m for m in detail.json()["messages"] if m["id"] == msg["id"]][0]
        assert shown["extra"]["card"]["kind"] == "check" and "secret" not in json.dumps(shown)

        def walk(routes):
            for r in routes:
                if type(r).__name__ == "_IncludedRouter":
                    yield from walk(r.original_router.routes)
                else:
                    yield r

        params = {"session_id": sid, "sid": sid, "lesson_id": "p01", "lid": lid}
        seen = 0
        for route in walk(app.routes):
            path = getattr(route, "path", "")
            if "GET" not in (getattr(route, "methods", None) or ()) or path.endswith("/events") \
                    or path in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"):
                continue
            url = re.sub(r"\{(\w+)(?::path)?\}", lambda m: params.get(m.group(1), "1"), path)
            for query in ("", "?q=二面角"):
                r = c.get(url + query)
                assert SECRET not in r.text, url
                assert "secret_json" not in r.text, url
            seen += 1
        assert seen >= 30
        # the list with search, and the message route's answer, likewise
        r = c.post(f"/api/sessions/{sid}/messages", json={"role": "user", "kind": "ask", "text": "为什么？"})
        assert r.status_code == 200 and SECRET not in r.text


# ---------------------------------------------------------------- contracts


def test_session_create_needs_a_lesson_or_a_mode():
    with pytest.raises(ValidationError):
        ChatSessionCreate.model_validate({})
    with pytest.raises(ValidationError):
        ChatSessionCreate.model_validate({"mode": "chat", "path_id": "p-1"})  # path_id needs mastery
    with pytest.raises(ValidationError):
        ChatSessionCreate.model_validate({"mode": "lesson"})
    assert ChatSessionCreate.model_validate({"mode": "chat"}).lesson_id is None
    m = ChatSessionCreate.model_validate({"mode": "mastery", "path_id": "p-1"})
    assert json.loads(m.model_dump_json())["path_id"] == "p-1"


def test_chat_session_and_message_keep_their_old_bytes():
    s = ChatSession(id="s1", title="t", lesson_id="p01", created_at=1, updated_at=2, status="ready")
    assert "path_id" not in json.loads(s.model_dump_json())
    agent = ChatSession(id="s2", title="t", created_at=1, updated_at=2, status="mastery", path_id="p-1")
    assert json.loads(agent.model_dump_json())["path_id"] == "p-1"
    m = ChatMessage(id=1, role="tutor", kind="answer", text="x", created_at=1)
    assert "extra" not in json.loads(m.model_dump_json())
    for kind in ("chat", "reply", "quiz", "check", "offer", "handoff", "asku"):
        ChatMessage(id=1, role="tutor", kind=kind, created_at=1)
    ChatSessionDetail(session=agent, messages=[])


def test_agent_events_round_trip():
    samples = [
        {"t": "turn", "seq": 0, "turn_id": "t1", "message_id": 5, "mode": "chat"},
        {"t": "stage", "seq": 1, "stage": "exploring", "state": "start"},
        {"t": "para", "seq": 2, "round": 0, "index": 0, "text": "**二面角**是 $\\angle AOB$。"},
        {"t": "marks", "seq": 3, "marks": [{"para": 0, "tex": "\\frac12+\\frac13=\\frac25", "state": "bad",
                                            "why": "左边等于 5/6，右边等于 2/5"}]},
        {"t": "tool", "seq": 4, "call_id": "c1", "name": "library_questions", "label": "查题库 · 二面角",
         "show": {"keyword": "二面角"}},
        {"t": "tool_done", "seq": 5, "call_id": "c1", "ok": True, "summary": "3 道，2 道已备好课"},
        {"t": "card", "seq": 6, "message_id": 9, "card": {"kind": "offer", "source": "library", "question_id": 12,
                                                          "title": "某卷 · 第 9 题", "prepared": True}},
        {"t": "card", "seq": 7, "card": {"kind": "ask", "call_id": "c2", "questions": [
            {"id": "q1", "prompt": "想先看哪一种？", "options": [{"label": "定义"}, {"label": "例题"}]}]}},
        {"t": "card", "seq": 8, "card": {"kind": "handoff", "handoff": "new", "path_name": "空间角"}},
        {"t": "card", "seq": 9, "card": {"kind": "lesson", "lesson_id": "l0123456789ab"}},
        {"t": "progress", "seq": 10, "label": "建大纲", "done": 1, "total": 3},
        {"t": "wait", "seq": 11, "call_id": "c2"},
        {"t": "result", "seq": 12, "message_id": 10},
        {"t": "error", "seq": 13, "code": "model_rate_limited"},
        {"t": "done", "seq": 14, "reason": "budget"},
    ]
    for raw in samples:
        ev = EVENTS.validate_python(raw)
        again = EVENTS.validate_json(EVENTS.dump_json(ev))
        assert again == ev
    for bad in ({"t": "thinking", "seq": 0, "text": "…"}, {"t": "done", "seq": 0, "reason": "ok"},
                {"t": "para", "seq": 0, "round": 0, "index": 0, "text": "x", "reasoning": "…"}):
        with pytest.raises(ValidationError):
            EVENTS.validate_python(bad)


def test_a_question_card_has_no_place_for_the_expected_answer():
    fields = set(AgentQuiz.model_fields)
    assert not fields & {"answer", "correct_answer", "expected", "key", "secret"}
    with pytest.raises(ValidationError):
        AgentQuiz.model_validate({"kind": "quiz", "question_id": "q", "prompt": "?", "question_type": "choice",
                                  "grader": "choice", "correct_answer": "B"})
    graded = AgentQuiz.model_validate({"kind": "quiz", "question_id": "q", "prompt": "?", "question_type": "choice",
                                       "options": [{"label": "A", "body": "1"}, {"label": "B", "body": "2"}],
                                       "grader": "choice", "result": {"question_id": "q", "outcome": "right",
                                                                      "grader": "choice", "correct_label": "B"}})
    assert graded.result is not None and graded.result.correct_label == "B"


def test_request_bodies():
    assert TurnCreate.model_validate({"text": "什么是二面角？"}).quiz is None
    t = TurnCreate.model_validate({"quiz": {"question_id": "q1", "answer": "B"}})
    assert t.quiz == QuizReply(question_id="q1", answer="B")
    assert json.loads(TurnCreate(text="x").model_dump_json()) == {"text": "x"}
    with pytest.raises(ValidationError):
        TurnCreate.model_validate({"text": "x" * 4001})
    assert SessionLessonCreate(offer=9).force is False


def test_generated_contracts_are_fresh():
    from contracts import gen

    for path, text in gen.build().items():
        assert path.read_text(encoding="utf-8") == text, f"stale: {path.name} (run pnpm gen:contracts)"


# ---------------------------------------------------------------- spend, request names, prompt digest


def test_spend_scopes_and_the_tutoring_cap(tmp_path):
    from tutor.library.db import LibraryDB
    from tutor.library.spend import AGENT_SCOPES, DEFAULT_AGENT_CAP, SCOPES, Spend

    assert {"chat", "mastery"} <= set(SCOPES) and AGENT_SCOPES == ("chat", "mastery", "practice")  # V14 adds practice
    assert DEFAULT_AGENT_CAP == {"cny": 3.0, "wtok": 3_000_000.0}  # V13-FIX2: wtok sized per model
    spend = Spend(LibraryDB(tmp_path / "library.db"), clock=lambda: 1_800_000_000.0)
    spend.add("job", "1", Cost(amount=100.0, unit="wtok"))
    spend.add("chat", "s0123456789ab", Cost(amount=40.0, unit="wtok"))
    spend.add("chat", "s0123456789ab", Cost(amount=2.0, unit="wtok"))
    spend.add("mastery", "p-1", Cost(amount=8.0, unit="wtok"))
    spend.add("mastery", "p-1", Cost(amount=0.01, unit="cny"))
    assert spend.day_total("wtok") == 100.0  # the prep cap does not see tutoring
    assert spend.agent_total("wtok") == 50.0 and spend.agent_total("cny") == 0.01
    assert spend.scope_total("chat", "wtok", ref="s0123456789ab") == 42.0
    assert spend.agent_cap("cny") == Cost(amount=3.0, unit="cny")
    assert spend.agent_cap("wtok") == Cost(amount=3_000_000.0, unit="wtok")
    spend.set_agent_cap(5.0, "cny")
    assert spend.agent_cap("cny").amount == 5.0 and spend.agent_cap("wtok").amount == 3_000_000.0
    assert spend.daily_cap().amount == 5_000_000.0  # the prep cap is its own


def test_request_names_map_to_existing_roles():
    from typing import get_args

    from tutor.modelport import ModelRequest
    from tutor.providers.base import REQUEST_ROLE, ROLE_CAPS

    assert REQUEST_ROLE["agent_chat"] == REQUEST_ROLE["agent_mastery"] == "answerer"
    assert REQUEST_ROLE["agent_aux"] == "task"
    assert set(get_args(ModelRequest.model_fields["role"].annotation)) == set(REQUEST_ROLE)
    assert set(REQUEST_ROLE.values()) <= set(ROLE_CAPS)  # no new provider role
    for name in ("agent_chat", "agent_mastery", "agent_aux"):
        ModelRequest(role=name, system="s", messages=[])


def test_prompt_digest_and_name_roots_unchanged_by_this_package():
    digest = hashlib.sha256((ROOT / "services/tutor/tutor/prep/prompts/__init__.py").read_bytes()).hexdigest()
    assert digest.startswith("714c68c6afc39cb7")
    assert '"docs/V13-ARCH.md"' in (ROOT / "scripts" / "check-names.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- learner.db migration 0002 (tables only; WP13-3 reads)

MASTERY_TABLES = {"mastery_paths", "mastery_path_sessions", "mastery_interactions", "mastery_events",
                  "mastery_learning_evidence", "mastery_path_leases", "mastery_topic_meta"}


def test_learner_db_migration_0002(tmp_path):
    from tutor.learner.db import LearnerDB, insert_learner, latest_version, migrate

    folder = tmp_path / "migs"
    folder.mkdir()
    src = ROOT / "services/tutor/tutor/learner/migrations"
    (folder / "0001_init.sql").write_text((src / "0001_init.sql").read_text(encoding="utf-8"), encoding="utf-8")
    old = LearnerDB(tmp_path / "learner.db", folder)
    assert old.ensure() == 1  # a v1.0 file with a learner and its evidence
    with old.connect() as conn:
        lid = old.default_learner_id()
        conn.execute("INSERT INTO evidence (id, learner_id, ts, kind, conn, ref) VALUES ('e1', ?, 1, 'check', 'c', 'k')",
                     (lid,))
    assert latest_version() == 2 and migrate(old.path) == 2 and migrate(old.path) == 2  # once, then nothing
    assert (tmp_path / "learner.db.bak-v1").exists()

    db = LearnerDB(old.path)
    with db.connect() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert MASTERY_TABLES <= names
        assert not names & {"mastery_topic_sources", "reading_progress", "reading_activities",
                            "mastery_schema_migrations"}
        for t in MASTERY_TABLES:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
            assert "learner_id" in cols, t
        assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 1  # v1.0 data untouched

        other = insert_learner(conn, "妹妹")
        for pid, who in (("p1", lid), ("p2", other)):
            conn.execute("INSERT INTO mastery_paths (path_id, learner_id, state_json, revision, created_at, updated_at)"
                         " VALUES (?, ?, '{}', 0, 1, 1)", (pid, who))
            conn.execute("INSERT INTO mastery_topic_meta (path_id, learner_id, topic_id, created_at, updated_at)"
                         " VALUES (?, ?, 'T1', 1, 1)", (pid, who))
            conn.execute("INSERT INTO mastery_interactions (interaction_id, path_id, learner_id, status, question_json,"
                         " created_at, updated_at) VALUES (?, ?, ?, 'awaiting_input', '{}', 1, 1)", ("i" + pid, pid, who))
        meta = conn.execute("SELECT rule_tags_json, emoji FROM mastery_topic_meta WHERE path_id = 'p1'").fetchone()
        assert tuple(meta) == ("{}", "🧭")
        # one open question per path; one path per conversation
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO mastery_interactions (interaction_id, path_id, learner_id, status, question_json,"
                         " created_at, updated_at) VALUES ('ix', 'p1', ?, 'registered', '{}', 1, 1)", (lid,))
        conn.execute("INSERT INTO mastery_path_sessions VALUES ('p1', ?, 's0123456789ab', 1, 1)", (lid,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO mastery_path_sessions VALUES ('p2', ?, 's0123456789ab', 1, 1)", (other,))
        with pytest.raises(sqlite3.IntegrityError):  # a path belongs to a learner that exists
            conn.execute("INSERT INTO mastery_paths (path_id, learner_id, state_json, revision, created_at, updated_at)"
                         " VALUES ('p3', 'lrnobody', '{}', 0, 1, 1)")
        # deleting a learner deletes its paths and everything under them, nobody else's
        conn.execute("DELETE FROM learners WHERE id = ?", (other,))
        for t in ("mastery_paths", "mastery_topic_meta", "mastery_interactions"):
            assert [r[0] for r in conn.execute(f"SELECT DISTINCT learner_id FROM {t}")] == [lid], t
