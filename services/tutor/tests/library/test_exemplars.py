"""WP12-3 (docs/V12-ARCH.md §4, §9, §11.2 WP12-3): the exemplar index of library.db.

Migration 0005 on a v4 database; ``reindex`` (twice the same, marks untouched); where a lesson comes from (photo /
chat lessons are ``skip: source``); depth and uses from meta.json; pin / ban / unmark; ``LibraryExemplars`` as an
``ExemplarSource``; ``too_long`` agrees with ``eligible.kept_stanzas``; the queue calls ``consider`` after a job without
waiting for it; learner.db and sessions.db are never opened; ``dependents`` reads meta.json only; the command line.

Lesson packages are built in ``tmp_path`` from the evaluation cases compiled with the real toolchain (as WP12-2's
tests do). No model, no network, nothing outside ``tmp_path``."""

from __future__ import annotations

import asyncio
import builtins
import json
import pathlib
import shutil
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from contracts import Lesson, LessonState, MaterialDetail
from contracts.library import PrepRequest
from contracts.settings import ModelPrice

from tutor.library import cli, exemplars
from tutor.library.db import LibraryDB, load_migrations, migrate, user_version
from tutor.prep.exemplars import ExemplarSource, toolchain_digest
from tutor.prep.exemplars import eligible as el
from tutor.prep.materials import text_material
from tutor.prep.store import lesson_id_for
from tutor.testing.scenarios_v05 import load_cases

CASES = load_cases()
META = {"model": "conn-0aaad4c2:claude-sonnet-5-5",
        "prompts": {"fig": "fig@v7", "scheme": "scheme@v9", "repair": "repair@v2", "dual": "dual@v1",
                    "stanza": "stanza@v8", "qa": "qa@v6", "analyze": "analyze@v1"},
        "tier": "general", "fallback_from": None, "vet": {"ok": 4, "open": 0, "cut": 0, "timeout": 0}, "dual": "agree",
        "attempts": {"fig": 1, "scheme": 1, "stanza": 6, "qa": 1}, "teaching": {"cross_repeat": 0, "cross_repeat_at": []},
        "engine": "harness",
        "calls": [{"step": "fig", "repair": False}, {"step": "stanza", "unit": "b1", "repair": False}],
        "harness": {"review": {"asked": 5, "ok": 5, "flagged": 0}}}


@pytest.fixture(scope="module")
def compiled():
    tc = el.default_toolchain()
    out = {}
    for cid in ("g02", "g04"):
        case = CASES[cid]
        bundle = text_material(case.problem)
        c = tc.compile(case.script, {"D1": bundle}, problem_text=bundle.material.text, strict=True)
        out[cid] = (case.script, bundle, c.lesson)
    return out


def used(*ids: str, depth: int = 1) -> dict:
    """meta.json of a lesson that used ``ids`` as stanza exemplars (WP12-5's record)."""
    return {**META, "exemplars": {"state": "used", "mode": "stanza", "depth": depth,
                                  "picks": {"stanza": [{"id": i, "sha": "0" * 16, "score": 9.0, "chars": 2000}
                                                       for i in ids], "fig": [], "outline": []}}}


def write_pack(lessons: Path, lid: str, cid: str, compiled, *, meta: dict | None = None, script: str | None = None,
               drop: tuple[str, ...] = ()) -> Path:
    src, bundle, lesson = compiled[cid]
    folder = lessons / lid
    folder.mkdir(parents=True)
    files = {
        "script.bs": script if script is not None else src,
        "lesson.json": lesson.model_dump_json(),
        "meta.json": json.dumps(meta if meta is not None else META, ensure_ascii=False),
        "cache.json": json.dumps({"key": "0" * 64}),
        "material.json": MaterialDetail(material=bundle.material, index=bundle.index,
                                        summary=bundle.summary).model_dump_json(),
        "card.json": CASES[cid].analyze,
    }
    for name, text in files.items():
        if name not in drop:
            (folder / name).write_text(text, encoding="utf-8")
    return folder


class Lib:
    """library.db and data/lessons in ``tmp_path``, with helpers to link questions to lessons."""

    def __init__(self, root: Path) -> None:
        self.data = root / "data"
        self.lessons = self.data / "lessons"
        self.lessons.mkdir(parents=True)
        self.db = LibraryDB(self.data / "library.db")
        self.db.ensure()
        self._n = 0

    def question(self, lesson_id: str | None, text: str, *, source: str = "upload", material: str | None = None,
                 subject: str | None = None) -> int:
        pid = {"upload": "pp0000000000a1", "chat": "pp0000000000c1", "text": "pp0000000000t1"}[source]
        now = time.time()
        self._n += 1
        with self.db.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO papers (id, title, source, subject, status, created_at, updated_at)"
                         " VALUES (?, '卷', ?, ?, 'ready', ?, ?)", (pid, source, subject, now, now))
            cur = conn.execute("INSERT INTO questions (paper_id, ord, label, text, material_id, lesson_id, created_at,"
                               " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                               (pid, self._n, str(self._n), text, material, lesson_id, now, now))
            return int(cur.lastrowid)

    def bank(self, lid: str, cid: str, compiled, **kw) -> Path:
        folder = write_pack(self.lessons, lid, cid, compiled, **kw)
        self.question(lid, CASES[cid].problem)
        return folder

    def table(self, name: str = "exemplars") -> list[tuple]:
        with self.db.connect() as conn:
            return [tuple(r) for r in conn.execute(f"SELECT * FROM {name} ORDER BY lesson_id")]

    def rows(self) -> dict[str, exemplars.ExemplarRow]:
        return {r.lesson_id: r for r in exemplars.LibraryExemplars(self.db, self.lessons).rows()}


@pytest.fixture()
def lib(tmp_path) -> Lib:
    return Lib(tmp_path)


# ============================================================== migration 0005


def only_first(tmp_path: Path, upto: int) -> Path:
    folder = tmp_path / f"mig{upto}"
    folder.mkdir()
    for mg in load_migrations()[:upto]:
        shutil.copy(mg.path, folder / mg.path.name)
    return folder


def tables(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    finally:
        conn.close()


def test_migration_is_number_five():
    assert [(m.version, m.name) for m in load_migrations()[3:5]] == [(4, "review"), (5, "exemplars")]


def test_migration_on_a_v4_database_is_idempotent_and_repeatable(tmp_path):
    path = tmp_path / "library.db"
    assert migrate(path, only_first(tmp_path, 4)) == 4
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO papers (id, source, created_at, updated_at) VALUES ('pp000000000001', 'text', 1, 1)")
    conn.execute("INSERT INTO questions (paper_id, ord, text, lesson_id, created_at, updated_at)"
                 " VALUES ('pp000000000001', 1, '已知等比数列', 'l0000000001', 1, 1)")
    conn.commit()
    conn.close()
    assert not {"exemplars", "exemplar_marks"} & tables(path)

    assert migrate(path) == 6  # V14 migration 0006 runs after 0005
    after = tables(path)
    assert {"exemplars", "exemplar_marks", "idx_exemplars_state"} <= after
    assert (tmp_path / "library.db.bak-v4").exists()
    assert migrate(path) == 6 and tables(path) == after  # second run: nothing to do

    # the file itself can run again on a database that has its tables (IF NOT EXISTS everywhere)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO exemplar_marks (lesson_id, mark, at) VALUES ('l0000000001', 'pin', 1)")
    conn.commit()
    conn.executescript((load_migrations()[4].path).read_text(encoding="utf-8"))
    assert tables(path) == after
    assert conn.execute("SELECT text FROM questions").fetchone() == ("已知等比数列",)
    assert conn.execute("SELECT lesson_id, mark FROM exemplar_marks").fetchall() == [("l0000000001", "pin")]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO exemplar_marks (lesson_id, mark, at) VALUES ('l2', 'love', 1)")
    assert user_version(conn) == 6  # re-running 0005 leaves the version alone
    conn.close()


# ============================================================== reindex


def setup_library(lib: Lib, compiled) -> None:
    lib.bank("lbank00001", "g02", compiled)                                   # a good bank lesson
    lib.bank("lbank00002", "g04", compiled, meta=used("lbank00001"))          # used the first one
    lib.bank("lbank00003", "g02", compiled, meta=used("lbank00002", depth=2))  # a grandchild: depth 2
    lib.bank("lbank00004", "g02", compiled, drop=("cache.json",))             # not finished
    write_pack(lib.lessons, "lphoto0001", "g02", compiled)                    # sent as a photo in chat
    lib.question("lphoto0001", "", source="chat", material="mphoto01")
    write_pack(lib.lessons, "ltyped0001", "g02", compiled)                    # typed in chat
    lib.question("ltyped0001", CASES["g02"].problem, source="chat")
    write_pack(lib.lessons, "lloose0001", "g02", compiled)                    # no question links to it
    lib.question("lmissing01", "没有课包的题")                                 # linked, but no folder


def test_reindex_builds_the_rows(lib, compiled):
    setup_library(lib, compiled)
    report = exemplars.reindex(lib.db, lib.lessons)
    rows = lib.rows()
    assert sorted(rows) == ["lbank00001", "lbank00002", "lbank00003", "lbank00004", "lphoto0001", "ltyped0001"]
    a = rows["lbank00001"]
    assert a.ok and a.source == "bank" and a.tier == "general" and a.kinds == ("calc",) and a.uses == 1
    assert a.depth == 0 and a.problem.startswith("已知等比数列") and a.question_id is not None
    assert a.toolchain == toolchain_digest() and a.indexed_at and a.indexed_at.endswith("Z")
    assert rows["lbank00002"].depth == 1 and rows["lbank00002"].uses == 1
    assert (rows["lbank00003"].state, rows["lbank00003"].why) == ("skip", "depth")
    assert rows["lbank00004"].why == "incomplete"
    assert report["rows"] == 6 and report["added"] == 6 and report["removed"] == report["changed"] == 0
    assert report["ok"] == sum(r.ok for r in rows.values())


def test_photo_and_chat_lessons_are_skip_source_and_keep_no_text(lib, compiled):
    setup_library(lib, compiled)
    exemplars.reindex(lib.db, lib.lessons)
    rows = lib.rows()
    for lid, source in (("lphoto0001", "photo"), ("ltyped0001", "chat")):
        r = rows[lid]
        assert (r.state, r.why, r.source) == ("skip", "source", source)
        assert r.problem == "" and r.topics == () and r.methods == () and r.script_sha == ""
    # the same package linked to a bank question would have been ok: the source alone decides
    assert exemplars.describe(lib.lessons, "lphoto0001", exemplars.Origin("bank", 1, CASES["g02"].problem),
                              metas={}, marks={}, digest=toolchain_digest()).ok


def test_a_photo_lesson_package_is_not_even_read(lib, compiled, monkeypatch):
    write_pack(lib.lessons, "lphoto0001", "g02", compiled)
    lib.question("lphoto0001", "", source="chat", material="mphoto01")
    read = []
    monkeypatch.setattr(el, "read_package", lambda folder: read.append(Path(folder).name))
    row = exemplars.consider(lib.db, lib.lessons, "lphoto0001")
    assert row.why == "source" and read == []


def test_reindex_twice_gives_the_same_table_and_leaves_marks_alone(lib, compiled):
    setup_library(lib, compiled)
    exemplars.set_mark(lib.db, lib.lessons, "lbank00002", "pin", clock=lambda: 123.0)
    exemplars.set_mark(lib.db, lib.lessons, "lnotthere1", "ban", clock=lambda: 124.0)
    marks = lib.table("exemplar_marks")
    exemplars.reindex(lib.db, lib.lessons)
    first = lib.table()
    report = exemplars.reindex(lib.db, lib.lessons)
    assert lib.table() == first  # indexed_at included: unchanged rows are not rewritten
    assert report["added"] == report["removed"] == report["changed"] == 0
    assert lib.table("exemplar_marks") == marks == [("lbank00002", "pin", 123.0), ("lnotthere1", "ban", 124.0)]
    assert exemplars.reindex(lib.db, lib.lessons, check=True)["changed"] == 0


def test_reindex_check_counts_without_writing_and_reindex_drops_stale_links(lib, compiled):
    setup_library(lib, compiled)
    exemplars.reindex(lib.db, lib.lessons)
    before = lib.table()
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = NULL WHERE lesson_id = 'lbank00004'")
    shutil.rmtree(lib.lessons / "lbank00003")
    lib.bank("lbank00005", "g02", compiled)
    report = exemplars.reindex(lib.db, lib.lessons, check=True)
    assert (report["added"], report["removed"]) == (1, 2)
    assert lib.table() == before
    exemplars.reindex(lib.db, lib.lessons)
    assert sorted(lib.rows()) == ["lbank00001", "lbank00002", "lbank00005", "lphoto0001", "ltyped0001"]


def test_reindex_is_deterministic_across_copies(tmp_path, compiled):
    def build(root: Path) -> list[tuple]:
        lib = Lib(root)
        setup_library(lib, compiled)
        exemplars.reindex(lib.db, lib.lessons)
        return [r[:-1] for r in lib.table()]  # without indexed_at

    assert build(tmp_path / "a") == build(tmp_path / "b")


# ============================================================== consider, marks, depth


def test_consider_writes_one_row_and_keeps_uses_up_to_date(lib, compiled):
    lib.bank("lbank00001", "g02", compiled)
    row = exemplars.consider(lib.db, lib.lessons, "lbank00001")
    assert row.ok and lib.rows()["lbank00001"].uses == 0
    lib.bank("lbank00002", "g04", compiled, meta=used("lbank00001"))
    exemplars.consider(lib.db, lib.lessons, "lbank00002")
    rows = lib.rows()
    assert rows["lbank00001"].uses == 1 and rows["lbank00002"].depth == 1
    # same input again: the row is not rewritten
    stamp = lib.table()
    exemplars.consider(lib.db, lib.lessons, "lbank00002")
    assert lib.table() == stamp
    # a lesson no question links to any more loses its row; an unknown one gets none
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = NULL WHERE lesson_id = 'lbank00002'")
    assert exemplars.consider(lib.db, lib.lessons, "lbank00002") is None
    assert exemplars.consider(lib.db, lib.lessons, "lnothing01") is None
    assert sorted(lib.rows()) == ["lbank00001"]


def test_pin_ban_unmark(lib, compiled):
    lib.bank("lbank00001", "g02", compiled, meta=used("lother0001", depth=2))
    assert exemplars.consider(lib.db, lib.lessons, "lbank00001").why == "depth"
    row = exemplars.set_mark(lib.db, lib.lessons, "lbank00001", "pin")
    assert row.ok and row.pinned and row.depth == 0
    assert lib.rows()["lbank00001"].pinned
    assert exemplars.set_mark(lib.db, lib.lessons, "lbank00001", "ban").why == "banned"
    exemplars.reindex(lib.db, lib.lessons)
    assert lib.rows()["lbank00001"].why == "banned"
    assert exemplars.set_mark(lib.db, lib.lessons, "lbank00001", None).why == "depth"
    assert lib.table("exemplar_marks") == []
    with pytest.raises(ValueError):
        exemplars.set_mark(lib.db, lib.lessons, "lbank00001", "love")
    with pytest.raises(ValueError):
        exemplars.set_mark(lib.db, lib.lessons, "../etc", "pin")


def test_teacher_topic_edits_and_subject_reach_the_features(lib, compiled):
    write_pack(lib.lessons, "lbank00001", "g02", compiled)
    qid = lib.question("lbank00001", CASES["g02"].problem, subject="math")
    with lib.db.connect() as conn:
        conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, 'math.seq.arith', 'user', 1)",
                     (qid,))
        conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, 'math.seq.geom', 'user', 0)",
                     (qid,))
    row = exemplars.consider(lib.db, lib.lessons, "lbank00001")
    leaves = dict(row.topics)
    assert leaves.get("math.seq.arith") == 1.0 and "math.seq.geom" not in leaves


# ============================================================== too_long agrees with the cut


def test_too_long_agrees_with_kept_stanzas(lib, compiled):
    src = compiled["g02"][0]
    long = src.replace("brief 写出通项公式和求和公式\n", "brief 写出通项公式和求和公式\n> " + "很长的一句话" * 500 + "\n")
    assert long != src
    lib.bank("lbank00001", "g02", compiled)
    lib.bank("llong00001", "g02", compiled, script=long)
    exemplars.reindex(lib.db, lib.lessons)
    rows = lib.rows()
    assert rows["llong00001"].why == "too_long" and rows["lbank00001"].ok
    for lid, row in rows.items():
        pkg = el.read_package(lib.lessons / lid)
        kept = el.kept_stanzas(pkg.script, row.problem, el.stanza_vet(pkg.lesson))
        assert (row.why == "too_long") == (kept < el.MIN_STANZAS), lid
        assert kept >= el.MIN_STANZAS or not row.ok


# ============================================================== LibraryExemplars


def test_library_exemplars_is_an_exemplar_source(lib, compiled):
    setup_library(lib, compiled)
    exemplars.reindex(lib.db, lib.lessons)
    src = exemplars.LibraryExemplars(lib.db, lib.lessons)
    assert isinstance(src, ExemplarSource)
    ids = [r.lesson_id for r in src.candidates(None)]
    assert ids == sorted(ids) and set(ids) == {"lbank00001", "lbank00002"}
    assert [r.lesson_id for r in src.candidates("general")] == ids and src.candidates("exact") == []
    assert src.script("lbank00001") == compiled["g02"][0]
    assert src.vet("lbank00001") and all(src.vet("lbank00001").values())
    for lid in ("lphoto0001", "ltyped0001", "lnothing01"):
        with pytest.raises(KeyError):
            src.script(lid)
        with pytest.raises(KeyError):
            src.vet(lid)
    # re-prepared since it was indexed: the row no longer describes the script
    (lib.lessons / "lbank00001" / "script.bs").write_text(compiled["g02"][0] + "\n# 改过\n", encoding="utf-8")
    with pytest.raises(KeyError):
        src.script("lbank00001")


def test_rows_of_another_toolchain_are_stale_until_rechecked(lib, compiled):
    lib.bank("lbank00001", "g02", compiled)
    exemplars.consider(lib.db, lib.lessons, "lbank00001", digest="a" * 16)
    today = exemplars.LibraryExemplars(lib.db, lib.lessons, digest="b" * 16)
    assert today.candidates(None) == [] and today.row("lbank00001").why == "stale"
    assert exemplars.recheck_stale(lib.db, lib.lessons, digest="b" * 16) == 1
    assert [r.lesson_id for r in today.candidates(None)] == ["lbank00001"]
    assert exemplars.recheck_stale(lib.db, lib.lessons, digest="b" * 16) == 0


# ============================================================== no learner data


def test_index_build_never_opens_learner_or_session_databases(lib, compiled, monkeypatch):
    for name in ("learner.db", "sessions.db"):
        sqlite3.connect(lib.data / name).close()
    setup_library(lib, compiled)
    real = sqlite3.connect
    opened: list[str] = []

    def guard(database, *a, **kw):
        name = Path(str(database)).name
        opened.append(name)
        if name in ("learner.db", "sessions.db"):
            raise AssertionError(f"opened {name}")
        return real(database, *a, **kw)

    monkeypatch.setattr(sqlite3, "connect", guard)
    exemplars.reindex(lib.db, lib.lessons)
    exemplars.consider(lib.db, lib.lessons, "lbank00002")
    exemplars.set_mark(lib.db, lib.lessons, "lbank00001", "pin")
    src = exemplars.LibraryExemplars(lib.db, lib.lessons)
    src.candidates(None), src.script("lbank00001"), src.vet("lbank00001")
    exemplars.stats(lib.db, lib.lessons)
    exemplars.dependents(lib.lessons, "lbank00001")
    exemplars.recheck_stale(lib.db, lib.lessons)
    assert opened and set(opened) <= {"library.db", ":memory:"}


# ============================================================== dependents, stats


def test_dependents_reads_only_meta_json(lib, compiled, monkeypatch):
    lib.bank("lbank00001", "g02", compiled)
    lib.bank("lbank00002", "g04", compiled, meta=used("lbank00001"))
    lib.bank("lbank00003", "g02", compiled, meta=used("lbank00002", "lbank00001"))
    lib.bank("lbank00004", "g02", compiled)
    # other files that mention the lesson must not count
    (lib.lessons / "lbank00004" / "remarks.json").write_text(json.dumps(used("lbank00001")), encoding="utf-8")
    read: list[str] = []
    real_text, real_open = pathlib.Path.read_text, builtins.open

    def read_text(self, *a, **kw):
        read.append(self.name)
        return real_text(self, *a, **kw)

    def opener(file, *a, **kw):
        read.append(Path(str(file)).name)
        return real_open(file, *a, **kw)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)
    monkeypatch.setattr(builtins, "open", opener)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("db")))
    assert exemplars.dependents(lib.lessons, "lbank00001") == ["lbank00002", "lbank00003"]
    assert exemplars.dependents(lib.lessons, "lbank00002") == ["lbank00003"]
    assert exemplars.dependents(lib.lessons, "lbank00004") == []
    assert read and set(read) == {"meta.json"}


def test_forget_deletes_cache_json_only(lib, compiled):
    lib.bank("lbank00001", "g02", compiled)
    lib.bank("lbank00002", "g04", compiled, meta=used("lbank00001"))
    assert exemplars.forget(lib.lessons, exemplars.dependents(lib.lessons, "lbank00001")) == 1
    assert not (lib.lessons / "lbank00002" / "cache.json").exists()
    assert (lib.lessons / "lbank00002" / "lesson.json").exists() and (lib.lessons / "lbank00001" / "cache.json").exists()


def test_stats(lib, compiled):
    setup_library(lib, compiled)
    exemplars.reindex(lib.db, lib.lessons)
    exemplars.set_mark(lib.db, lib.lessons, "lbank00004", "ban")
    s = exemplars.stats(lib.db, lib.lessons)
    assert s["rows"] == 6 and s["skip_source"] == 2 and s["skip_depth"] == 1 and s["banned"] == 1
    assert s["picks"] == 2 and s["lessons_using_exemplars"] == 2 and s["top5_share"] == 1.0
    assert s["uses_lbank00001"] == 1 and s["uses_lbank00002"] == 1
    assert all(isinstance(v, (int, float)) for v in s.values())


# ============================================================== command line


def test_command_line(lib, compiled, capsys):
    setup_library(lib, compiled)
    args = ["--data-dir", str(lib.data), "exemplars"]
    assert cli.main([*args, "reindex", "--check"]) == 1  # everything to add
    assert lib.table() == []
    assert cli.main([*args, "reindex"]) == 0
    assert cli.main([*args, "reindex", "--check"]) == 0
    out = capsys.readouterr().out
    assert "rows 6" in out and "added 0" in out
    assert cli.main([*args, "ban", "lbank00001"]) == 0
    assert "why banned" in capsys.readouterr().out
    assert cli.main([*args, "unmark", "lbank00001"]) == 0
    assert cli.main([*args, "pin", "lbank00001"]) == 0
    assert lib.table("exemplar_marks")[0][:2] == ("lbank00001", "pin")
    capsys.readouterr()
    assert cli.main([*args, "dependents", "lbank00001"]) == 0
    assert capsys.readouterr().out.splitlines() == ["dependent lbank00002", "dependents 1"]
    assert cli.main([*args, "dependents", "lbank00001", "--forget"]) == 2
    assert (lib.lessons / "lbank00002" / "cache.json").exists()
    assert cli.main([*args, "dependents", "lbank00001", "--forget", "--yes"]) == 0
    assert not (lib.lessons / "lbank00002" / "cache.json").exists()
    capsys.readouterr()
    assert cli.main([*args, "stats"]) == 0
    out = capsys.readouterr().out
    assert "pinned 1" in out and "picks 2" in out
    problem = CASES["g02"].problem
    assert problem[:20] not in out


# ============================================================== the prep queue calls consider


GOLDEN = Path(__file__).resolve().parents[4] / "fixtures" / "golden" / "p01.lesson.json"


class FakePrep:
    """``prepare`` stand-in: writes a lesson.json and a meta.json and ends ready (no model)."""

    def __init__(self, lessons_dir: Path) -> None:
        self.dir = lessons_dir
        self.started: list[str] = []

    async def __call__(self, lesson_id, deps, *, on_state=lambda s: None, **kw):
        self.started.append(lesson_id)
        folder = self.dir / lesson_id
        folder.mkdir(parents=True, exist_ok=True)
        body = GOLDEN.read_text(encoding="utf-8")
        (folder / "lesson.json").write_text(body, encoding="utf-8")
        (folder / "meta.json").write_text(json.dumps({"model": "c1:m"}), encoding="utf-8")
        state = LessonState(id=lesson_id, status="ready", lesson=Lesson.model_validate_json(body))
        on_state(state)
        return state


async def queue_env(data: Path):
    from tutor.library.api import LibraryService
    from tutor.library.imports import IngestClient
    from tutor.library.queue import PrepQueue
    from tutor.library.spend import Spend
    from tutor.prep.config import load_settings
    from tutor.prep.runner import PrepRunner
    from tutor.prep.store import LessonStore
    from tutor.sessions.store import SessionStore

    settings = load_settings(data_dir=data, tts="silent")
    lessons = LessonStore(settings.lessons_dir)
    lessons.dir.mkdir(parents=True, exist_ok=True)
    sessions = SessionStore(data / "sessions.db", settings.lessons_dir)
    sessions.open()
    ingest = IngestClient("http://ingest.test", client=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    service = LibraryService(data, lessons, sessions, ingest)
    service.db.ensure()
    fake = FakePrep(settings.lessons_dir)
    deps = SimpleNamespace(materials=None, model=None)
    runner = PrepRunner(lessons, lambda: deps, prepare_fn=fake)
    price = ModelPrice(input=1, output=1)
    spend = Spend(service.db, current_price=lambda: price, price_of=lambda label: price)
    queue = PrepQueue(service, runner, spend, min_publish_interval=0)
    queue.attach()
    service.queue = queue
    runner.resume_jobs()
    await queue.startup(run_loop=False)
    queue.concurrency = 1
    return SimpleNamespace(service=service, runner=runner, queue=queue, fake=fake, lessons=settings.lessons_dir)


def add_questions(db: LibraryDB, n: int) -> list[int]:
    now = time.time()
    with db.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO papers (id, title, source, status, created_at, updated_at)"
                     " VALUES ('pp0000000000a1', '卷', 'upload', 'ready', ?, ?)", (now, now))
        return [int(conn.execute("INSERT INTO questions (paper_id, ord, label, text, material_id, created_at,"
                                 " updated_at) VALUES ('pp0000000000a1', ?, ?, ?, ?, ?, ?)",
                                 (k, str(k), f"题目文字{k}", f"m{k}", now, now)).lastrowid) for k in (1, 2)][:n]


async def drain(env) -> None:
    for _ in range(50):
        await env.queue.schedule()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        if not env.runner.jobs and env.queue.state().queued == 0:
            return
        while env.runner.jobs:
            await asyncio.gather(*env.runner.jobs.values(), return_exceptions=True)
        await asyncio.sleep(0)


def test_queue_calls_consider_after_a_job_without_waiting_for_it(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    calls: list[tuple[str, float]] = []

    def slow(db, lessons_dir, lesson_id, **kw):
        calls.append((lesson_id, time.monotonic()))
        time.sleep(2)

    monkeypatch.setattr(exemplars, "consider", slow)

    async def go():
        env = await queue_env(data)
        ids = add_questions(env.service.db, 2)
        env.queue.enqueue(PrepRequest(question_ids=ids))
        t0 = time.monotonic()
        await drain(env)
        elapsed = time.monotonic() - t0
        lids = [lesson_id_for(f"m{k}", None) for k in (1, 2)]
        assert env.fake.started == lids  # one at a time (concurrency 1): the second started after the first ended
        with env.service.db.connect() as conn:
            assert [r[0] for r in conn.execute("SELECT state FROM prep_jobs ORDER BY id")] == ["done", "done"]
        assert elapsed < 1.5, elapsed  # the 2 s consider of the first job did not hold the second one back
        await env.queue.shutdown()
        await env.runner.shutdown()
        return lids, t0

    lids, t0 = asyncio.run(go())
    assert exemplars.wait_idle(15)
    assert [c[0] for c in calls] == lids
    assert calls[0][1] - t0 < 1.5


def test_queue_job_end_writes_the_lessons_row(tmp_path):
    data = tmp_path / "data"
    data.mkdir()

    async def go():
        env = await queue_env(data)
        ids = add_questions(env.service.db, 1)
        env.queue.enqueue(PrepRequest(question_ids=ids))
        await drain(env)
        await env.queue.shutdown()
        await env.runner.shutdown()
        return env

    env = asyncio.run(go())
    assert exemplars.wait_idle(30)
    row = exemplars.LibraryExemplars(env.service.db, env.lessons).row(lesson_id_for("m1", None))
    assert row is not None and row.source == "bank" and (row.state, row.why) == ("skip", "incomplete")


def test_a_failing_consider_never_reaches_the_queue(tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("index broke")

    monkeypatch.setattr(exemplars, "consider", boom)
    data = tmp_path / "data"
    data.mkdir()

    async def go():
        env = await queue_env(data)
        ids = add_questions(env.service.db, 2)
        env.queue.enqueue(PrepRequest(question_ids=ids))
        await drain(env)
        with env.service.db.connect() as conn:
            states = [r[0] for r in conn.execute("SELECT state FROM prep_jobs ORDER BY id")]
        await env.queue.shutdown()
        await env.runner.shutdown()
        return states

    assert asyncio.run(go()) == ["done", "done"]
    assert exemplars.wait_idle(15)
