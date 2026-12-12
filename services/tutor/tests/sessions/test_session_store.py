"""SessionStore (tutor.sessions.store): sessions, messages, pin / rename, search, cascade delete, the one-time import."""

import json
import os
import stat
import time

from tutor.sessions.search import bounded_excerpt, normalize_query
from tutor.sessions.store import PICTURE_TITLE, SessionStore, title_from_text


def make_store(tmp_path, lessons=None):
    return SessionStore(tmp_path / "data" / "sessions.db", lessons)


def test_title_from_text():
    assert title_from_text("  已知  数列\n{an} 满足 a1=1 ") == "已知 数列 {an} 满足 a1=1"
    assert title_from_text("一" * 30) == "一" * 20 + "…"
    assert title_from_text("") == PICTURE_TITLE and title_from_text(None) == PICTURE_TITLE


def test_create_get_messages(tmp_path):
    store = make_store(tmp_path)
    s = store.create("l0123456789", text="求二面角 B-PC-D 的大小")
    assert s["id"].startswith("s") and len(s["id"]) == 13
    assert (s["title"], s["lesson_id"], s["pinned"], s["title_set"]) == ("求二面角 B-PC-D 的大小", "l0123456789", False, False)
    assert store.get(s["id"])["title"] == s["title"]
    msgs = store.messages(s["id"])
    assert [(m["role"], m["kind"]) for m in msgs] == [("user", "problem"), ("tutor", "lesson")]
    assert msgs[0]["text"] == "求二面角 B-PC-D 的大小" and msgs[1]["lesson_id"] == "l0123456789"
    pic = store.create("l1111111111", material_id="mabc")
    assert pic["title"] == PICTURE_TITLE and store.messages(pic["id"])[0]["material_id"] == "mabc"
    assert store.get("snope") is None
    # the file is private to the user
    assert stat.S_IMODE(os.stat(tmp_path / "data" / "sessions.db").st_mode) == 0o600


def test_order_pin_rename_and_auto_title(tmp_path):
    store = make_store(tmp_path)
    a = store.create("la", text="甲")
    time.sleep(0.01)
    b = store.create("lb", text="乙")
    assert [s["id"] for s in store.list()] == [b["id"], a["id"]]
    store.patch(a["id"], pinned=True)
    assert [s["id"] for s in store.list()] == [a["id"], b["id"]]  # pinned first
    assert store.get(a["id"])["updated_at"] == a["updated_at"]  # pinning is not use
    store.patch(a["id"], pinned=False)
    assert [s["id"] for s in store.list()] == [b["id"], a["id"]]

    store.auto_title(b["id"], "四棱锥二面角")
    assert store.get(b["id"])["title"] == "四棱锥二面角"
    store.patch(b["id"], title="  我的题  ")
    assert store.get(b["id"])["title"] == "我的题" and store.get(b["id"])["title_set"]
    store.auto_title(b["id"], "四棱锥二面角")  # a title the user set is kept
    assert store.get(b["id"])["title"] == "我的题"
    assert store.patch("snope", title="x") is None


def test_add_message_and_search(tmp_path):
    store = make_store(tmp_path)
    a = store.create("la", text="函数 f(x)=x³−3x+1 的单调区间")
    b = store.create("lb", text="配平 KMnO₄")
    assert store.add_message(a["id"], "user", "ask", "为什么导数等于零的点是极值点？")["kind"] == "ask"
    store.add_message(a["id"], "tutor", "answer", "因为导数在这里变号。")
    assert store.get(a["id"])["updated_at"] > a["updated_at"]
    assert [s["id"] for s in store.list()][0] == a["id"]
    assert store.add_message("snope", "user", "ask", "x") is None

    hits = store.list("导数")
    assert [s["id"] for s in hits] == [a["id"]] and "导数" in hits[0]["match"]
    assert [s["id"] for s in store.list("kmno")] == [b["id"]]  # case-insensitive
    assert [s["id"] for s in store.list("配平")] == [b["id"]]  # in the title: no excerpt needed
    assert store.list("100%") == []  # literal, not a LIKE pattern
    assert len(store.list("  ")) == 2


def test_spoken_messages_and_old_databases(tmp_path):
    import sqlite3

    db = tmp_path / "data" / "sessions.db"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as conn:  # a database from before spoken questions were kept
        conn.executescript(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', title_set INTEGER NOT NULL"
            " DEFAULT 0, lesson_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, preferences_json TEXT"
            " DEFAULT '{}');"
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES"
            " sessions(id) ON DELETE CASCADE, role TEXT NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL DEFAULT"
            " '', material_id TEXT, lesson_id TEXT, created_at REAL NOT NULL);"
            "INSERT INTO sessions VALUES ('sold', '旧题', 0, 'lo', 1, 1, '{}');"
            "INSERT INTO messages (session_id, role, kind, content, created_at) VALUES ('sold', 'user', 'ask', '旧问题', 1);"
        )
    store = make_store(tmp_path)
    assert [m["spoken"] for m in store.messages("sold")] == [False]
    store.add_message("sold", "user", "ask", "这一步为什么要移项", spoken=True)
    store.add_message("sold", "tutor", "answer", "为了把未知数放到一边。", spoken=True)
    assert [(m["kind"], m["spoken"]) for m in store.messages("sold")] == [("ask", False), ("ask", True), ("answer", True)]


def test_delete_cascades(tmp_path):
    store = make_store(tmp_path)
    a = store.create("la", text="甲")
    store.add_message(a["id"], "user", "ask", "问题")
    assert store.delete(a["id"]) is True
    assert store.get(a["id"]) is None and store.messages(a["id"]) == []
    assert store.delete(a["id"]) is False
    import sqlite3

    with sqlite3.connect(tmp_path / "data" / "sessions.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0


def test_import_ready_user_lessons_once(tmp_path):
    lessons = tmp_path / "data" / "lessons"

    def lesson(folder, title, material=None, ready=True):
        d = lessons / folder
        d.mkdir(parents=True)
        if ready:
            (d / "lesson.json").write_text(json.dumps({"title": title, "materials": {}}), encoding="utf-8")
        else:
            (d / "state.json").write_text("{}", encoding="utf-8")
        if material:
            (d / "material.json").write_text(json.dumps({"material": material}), encoding="utf-8")

    lesson("lb85c40b0f2", "八面体综合", {"id": "m8b46b4fab66a", "kind": "photo", "pages": [], "text": "如图"})
    lesson("l0f73233059", "等差数列求和", {"id": "t-1", "kind": "text", "pages": [], "text": "已知等差数列"})
    lesson("p01", "四棱锥二面角")  # a sample
    lesson("lb85c40b0f2.bak-x", "备份")  # a backup folder
    lesson("l23f48cecf4", "", ready=False)  # failed / unfinished
    store = make_store(tmp_path, lessons)
    got = {s["lesson_id"]: s for s in store.list()}
    assert set(got) == {"lb85c40b0f2", "l0f73233059"}
    assert got["lb85c40b0f2"]["title"] == "八面体综合"
    msgs = store.messages(got["lb85c40b0f2"]["id"])
    assert msgs[0]["material_id"] == "m8b46b4fab66a" and msgs[0]["text"] == ""
    assert store.messages(got["l0f73233059"]["id"])[0]["text"] == "已知等差数列"
    assert store.lesson_ids() == {"lb85c40b0f2", "l0f73233059"}

    # once: a deleted imported session does not come back, not even in a new process
    store.delete(got["lb85c40b0f2"]["id"])
    again = make_store(tmp_path, lessons)
    assert {s["lesson_id"] for s in again.list()} == {"l0f73233059"}


def test_search_helpers():
    assert normalize_query("  x " * 100) == ("  x " * 100).strip()[:200]
    text = "前面很长的一段话。" * 10 + "关键词在这里" + "后面也很长。" * 10
    ex = bounded_excerpt(text, "关键词")
    assert "关键词" in ex and ex.startswith("…") and ex.endswith("…") and len(ex) <= 82
    assert bounded_excerpt("", "x") == ""
