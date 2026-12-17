"""v1.1 WP11-7 (docs/V11-ARCH.md §7, §10.2): the static board of a live answer in the chat thread — the ``board_json``
column added to a v1.0 database (idempotent), ``board`` written and read through ``/api/sessions``, the 64 KB limit
(dropped, the text kept), old messages unchanged, search over text only, nothing of the board in the logs."""

import json
import logging
import sqlite3
from pathlib import Path

import pytest
from contracts import ANSWER_BOARD_MAX_BYTES, AnswerBoard, ChatMessage, ChatSessionDetail
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tutor.sessions.api import build_session_router
from tutor.sessions.store import IMPORT_KEY, SessionStore

ROOT = Path(__file__).resolve().parents[4]
F = json.loads((ROOT / "fixtures" / "golden" / "p01.lesson.json").read_text(encoding="utf-8"))["figs"]["F"]
SECRET = "ZQX-board-only"  # a word only the board has: search must not find it, logs must not show it


def show(i: int, ents: list[str]) -> dict:
    return {"id": f"live.{i}", "at": 0, "t": 0, "dur": 400, "k": "fig.show", "fig": "F", "ents": ents}


def board(ops: list[dict] | None = None) -> dict:
    fig = {**F, "pts": {**F["pts"], "Q": [1, 1, 1]}, "segs": {**F["segs"], "OQ": ["O", "Q"]}}
    return {"v": 1, "figs": {"F": {"fig": fig, "base": "F", "ops": ops if ops is not None else [show(1, ["OQ"])]}}}


def v10_db(path: Path) -> str:
    """A sessions.db as v1.0 left it (no board_json), with one session, its problem, card and a Q&A."""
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
            created_at REAL NOT NULL);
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


def columns(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[1] for r in conn.execute("PRAGMA table_info(messages)")]
    finally:
        conn.close()


class NoLessons:
    def get(self, _id):
        return None


@pytest.fixture
def db(tmp_path):
    return tmp_path / "data" / "sessions.db"


@pytest.fixture
def client(db):
    store = SessionStore(db)
    app = FastAPI()
    app.include_router(build_session_router(store, NoLessons()))
    with TestClient(app) as c:
        c.store = store
        yield c


def test_the_fixture_board_is_a_valid_answer_board():
    b = AnswerBoard.model_validate(board())
    assert list(b.figs) == ["F"] and b.figs["F"].base == "F" and len(b.model_dump_json()) < ANSWER_BOARD_MAX_BYTES


def test_migration_on_a_v10_db_is_idempotent(db):
    sid = v10_db(db)
    before = columns(db)
    assert "board_json" not in before
    old = SessionStore(db).messages(sid)
    added = ["board_json", "extra_json", "secret_json"]  # v1.3 (WP13-0) adds the last two
    assert columns(db) == before + added
    # opened again (a restart), twice: nothing more is added, nothing fails, the messages read the same
    for _ in range(2):
        again = SessionStore(db)
        again.open()
        assert columns(db) == before + added
        assert again.messages(sid) == old
    # the old messages read exactly as v1.0 wrote them: no board key at all
    assert [sorted(m) for m in old] == [["created_at", "id", "kind", "lesson_id", "material_id", "role", "spoken", "text"]] * 4
    assert [m["text"] for m in old] == ["求二面角", "", "为什么 BD⊥AC？", "因为底面是正方形。"]


def test_a_new_db_has_the_column(db):
    store = SessionStore(db)
    s = store.create("p01", text="题")
    assert "board_json" in columns(db)
    msg = store.add_message(s["id"], "tutor", "answer", "答", board_json=json.dumps(board()))
    assert msg["board"] == board()
    assert "board" not in store.add_message(s["id"], "tutor", "answer", "答")


def test_board_round_trip_through_the_api(client, db):
    sid = v10_db(db)
    r = client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "连接 OQ。", "board": board()})
    assert r.status_code == 200 and r.json()["board"] == AnswerBoard.model_validate(board()).model_dump(mode="json")
    detail = client.get(f"/api/sessions/{sid}").json()
    msgs = detail["messages"]
    assert [m["kind"] for m in msgs] == ["problem", "lesson", "ask", "answer", "answer"]
    # GET carries the board on that answer only; the old messages have no "board" key in their JSON
    assert ["board" in m for m in msgs] == [False, False, False, False, True]
    assert msgs[-1]["board"]["figs"]["F"]["ops"][0]["ents"] == ["OQ"]
    parsed = ChatSessionDetail.model_validate(detail)
    assert parsed.messages[-1].board is not None and parsed.messages[3].board is None
    # the old answer's JSON is byte for byte what v1.0 sent
    assert ChatMessage.model_validate(msgs[3]).model_dump_json() == json.dumps(msgs[3], ensure_ascii=False, separators=(",", ":"))


def test_board_over_64kb_is_dropped_and_the_text_kept(client, db):
    sid = v10_db(db)
    ents = [f"P{i}" for i in range(40)]
    big = board([show(i, ents) for i in range(300)])
    assert len(AnswerBoard.model_validate(big).model_dump_json().encode()) > ANSWER_BOARD_MAX_BYTES
    r = client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "讲完了。", "board": big})
    assert r.status_code == 200 and "board" not in r.json() and r.json()["text"] == "讲完了。"
    last = client.get(f"/api/sessions/{sid}").json()["messages"][-1]
    assert last["text"] == "讲完了。" and "board" not in last
    # just under the limit is kept
    n = 1
    while len(AnswerBoard.model_validate(board([show(i, ents) for i in range(n + 1)])).model_dump_json().encode()) <= ANSWER_BOARD_MAX_BYTES:
        n += 1
    fits = board([show(i, ents) for i in range(n)])
    assert len(AnswerBoard.model_validate(fits).model_dump_json().encode()) <= ANSWER_BOARD_MAX_BYTES
    r = client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "刚好。", "board": fits})
    assert r.status_code == 200 and len(r.json()["board"]["figs"]["F"]["ops"]) == n


def test_board_on_a_question_is_dropped_and_a_bad_board_refused(client, db):
    sid = v10_db(db)
    r = client.post(f"/api/sessions/{sid}/messages", json={"role": "user", "kind": "ask", "text": "问", "board": board()})
    assert r.status_code == 200 and "board" not in r.json()
    bad = board()
    bad["figs"]["F"]["fig"] = {"kind": "nope"}
    assert client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "答", "board": bad}).status_code == 422
    assert client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "答", "board": {"v": 2, "figs": {}}}).status_code == 422


def test_unreadable_stored_board_does_not_break_the_thread(client, db):
    sid = v10_db(db)
    client.get(f"/api/sessions/{sid}")  # migrates
    conn = sqlite3.connect(db)
    conn.execute("UPDATE messages SET board_json = ? WHERE kind = 'answer'", (json.dumps({"v": 9, "figs": 1}),))
    conn.commit()
    conn.close()
    r = client.get(f"/api/sessions/{sid}")
    assert r.status_code == 200 and "board" not in r.json()["messages"][-1]


def test_search_ignores_the_board_and_logs_show_none_of_it(client, db, caplog):
    sid = v10_db(db)
    b = board()
    b["figs"]["F"]["fig"]["pts"][SECRET] = [0, 0, 0]
    with caplog.at_level(logging.DEBUG):
        client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "连接 OQ。", "board": b})
        client.post(f"/api/sessions/{sid}/messages", json={"role": "tutor", "kind": "answer", "text": "大的。",
                                                          "board": board([show(i, [SECRET] * 40) for i in range(300)])})
        client.get(f"/api/sessions/{sid}")
    assert client.get("/api/sessions", params={"q": SECRET}).json()["sessions"] == []
    assert client.get("/api/sessions", params={"q": "OQ"}).json()["sessions"][0]["id"] == sid
    assert client.get("/api/sessions", params={"q": "solid3d"}).json()["sessions"] == []
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert SECRET not in logged and "连接" not in logged and "solid3d" not in logged
