"""WP9-K: the printed answer against the lesson's answer (docs/V09-ARCH.md §5.3; acceptance 3 of §10.3): the
comparison itself, the lesson side (``kernel.json``), the column and its events, the queue hook (a ready lesson is
compared, a redo clears it, a linked ready lesson is compared once) and, through the real app, that the result is in
the library and in nothing a lesson page receives. v0.9c integration: the store carries the column itself (no
wrapping), and only the lesson's conclusion lines count as its final answer."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from contracts import Lesson, LessonState
from contracts.library import PrepRequest, QuestionQuery, QueueState, QuestionState
from fastapi.testclient import TestClient

from tutor.app import create_app
from tutor.library import answers
from tutor.library.api import LibraryService
from tutor.library.imports import IngestClient
from tutor.library.queue import PrepQueue
from tutor.library.spend import Spend
from tutor.prep.config import load_settings, repo_root
from tutor.prep.runner import PrepRunner
from tutor.prep.store import LessonStore, lesson_id_for
from tutor.sessions.store import SessionStore

GOLDEN = repo_root() / "fixtures" / "golden" / "p01.lesson.json"


def fact(name, kind, latex, deg=None):
    return {"name": name, "kind": kind, "expr": name, "exact": "0", "latex": latex, "spoken": "", "float": None,
            "deg": {"exact": "0", "latex": deg, "spoken": "", "float": None} if deg else None}


KERNEL = {"F": {"name": "F", "facts": {
    "phi": fact("phi", "angle", r"\dfrac{2 \pi}{3}", r"120^\circ"),
    "be": fact("be", "length", r"\dfrac{2 \sqrt{6}}{3}"),
    "ratio": fact("ratio", "scalar", r"\dfrac{12}{5}"),
    "rng": fact("rng", "interval", r"\left(1, 2\right)"),
    "h2o": fact("h2o", "species", r"\mathrm{H_2O}"),
}}}


# ============================================================== acceptance 3: the comparison


@pytest.mark.parametrize("printed, lesson, want", [
    ("12/5", [r"\frac{12}{5}"], "agree"),  # §10.3 acceptance 3
    ("(1,2)", ["1<x<2"], "agree"),  # §10.3 acceptance 3: an interval written two ways
    ("1<x<2", [r"\left(1, 2\right)"], "agree"),
    ("3", [r"\frac{12}{5}"], "differ"),  # different values
    ("1<x<3", ["1<x<2"], "differ"),
    ("(1,3)", ["1<x<2"], "differ"),
    ("@@#", [r"\frac{12}{5}"], "unknown"),  # nothing readable
    ("12/5", [], "unknown"),  # a lesson without values
    ("2.4", [r"\frac{12}{5}"], "agree"),
    ("1.41", [r"\sqrt{2}"], "agree"),  # a printed decimal against its rounding
    ("1.42", [r"\sqrt{2}"], "differ"),
    ("2√2", [r"2 \sqrt{2}"], "agree"),
    ("120°", [r"\dfrac{2 \pi}{3}"], "agree"),
    ("x=1或x=2", [r"\{1, 2\}"], "agree"),
    ("x=±2", [r"\{-2, 2\}"], "agree"),
    ("{1,3}", [r"\{3, 1\}"], "agree"),
    ("a≤-1或a≥3", [r"(-\infty, -1] \cup [3, +\infty)"], "agree"),
    ("[1,+∞)", [r"x \ge 1"], "agree"),
    ("x>3", [r"(3, +\infty)"], "agree"),
    ("x∈(1,2)", [r"(1, 2)"], "agree"),
    ("y=2x+1", ["1 + 2 x"], "agree"),  # expressions by evaluation
    ("y=2x-1", ["1 + 2 x"], "differ"),
    ("BE=2√6/3", [r"\dfrac{2 \sqrt{6}}{3}"], "agree"),
    ("20 m/s", ["20"], "agree"),  # a trailing unit
    ("答：所求概率为 3/10。", [r"\frac{3}{10}"], "agree"),
    ("17．(1) 2√2 (2) 120°", [r"2 \sqrt{2}", r"\dfrac{2 \pi}{3}"], "agree"),  # number, sub-questions
    ("(1) 2√2；(2) 90°", [r"2 \sqrt{2}", r"\dfrac{2 \pi}{3}"], "differ"),  # one of two pieces differs
    ("(1) 证明略 (2) 120°", [r"\dfrac{2 \pi}{3}"], "agree"),  # prose without mathematics says nothing
    ("(1) 由余弦定理得 c=√7 (2) 120°", [r"\sqrt{7}", r"\dfrac{2 \pi}{3}"], "agree"),  # the value after the words
    ("(1) 由余弦定理得 c=√7 (2) 120°", [r"\dfrac{2 \pi}{3}"], "differ"),
    ("(1) 当 a>0 时单调递增 (2) 120°", [r"\dfrac{2 \pi}{3}"], "unknown"),  # prose around mathematics: not read
    ("【答案】12/5\n【解析】由题意……", [r"\frac{12}{5}"], "agree"),  # only the 【答案】 part counts
    ("【答案】B\n【解析】因为 x=3", ["3"], "unknown"),  # a choice letter
    ("【解析】因为 x=3", ["3"], "unknown"),  # only an analysis
    ("见解析", ["1"], "unknown"),
])
def test_compare(printed, lesson, want):
    assert answers.compare(printed, lesson) == want


def test_a_point_and_an_interval_written_alike_are_told_apart_by_the_lesson():
    assert answers.compare("(1,2)", [r"(1, 2)"]) == "agree"
    kinds = {r.kind for r in answers.readings("(1,2)")}
    assert kinds == {"set", "tuple"}
    assert answers.compare("(2,1)", [r"(1, 2)"]) == "unknown"  # not an interval (wrong order), a point of no kind here


def test_pieces_keep_only_the_answer_and_cut_at_sub_questions():
    assert answers.pieces("17．（1）2√2；（2）120°") == ["2√2", "120°"]
    assert answers.pieces("【答案】(1,2)【解析】略") == ["(1,2)"]
    assert answers.pieces("0.4") == ["0.4"]  # a decimal is not a question number


# ============================================================== the lesson side


def test_lesson_answers_are_the_value_facts_of_kernel_json(tmp_path):
    (tmp_path / "kernel.json").write_text(json.dumps(KERNEL), encoding="utf-8")
    got = answers.lesson_answers(tmp_path)
    assert r"\dfrac{12}{5}" in got and r"120^\circ" in got and "120" in got
    assert r"\mathrm{H_2O}" not in got  # a species is not a value
    assert answers.lesson_answers(tmp_path / "missing") == [] and answers.lesson_answers(None) == []
    single = tmp_path / "single"
    single.mkdir()
    (single / "kernel.json").write_text((repo_root() / "fixtures" / "golden" / "p01.kernel.json").read_text(
        encoding="utf-8"), encoding="utf-8")
    assert "120^\\circ" in answers.lesson_answers(single)  # one result at the top level is read too


# ============================================================== v0.9c integration: the final answer is the lesson's conclusion


def lesson_dir(tmp_path: Path, name: str, kernel: dict, conclude) -> Path:
    ready_lesson(tmp_path, name, kernel, conclude)
    return tmp_path / name


def test_agree_needs_a_conclusion_an_intermediate_value_is_unknown(tmp_path):
    folder = lesson_dir(tmp_path, "l1", KERNEL, [r"\dfrac{2 \sqrt{6}}{3}"])  # the lesson concludes BE only
    facts, finals = answers.lesson_answers(folder), answers.final_answers(folder)
    assert answers.compare("2√6/3", facts, finals) == "agree"
    assert answers.compare("BE=2√6/3", facts, finals) == "agree"
    assert answers.compare("12/5", facts) == "agree"  # WP9-K's loose rule: any kernel value
    assert answers.compare("12/5", facts, finals) == "unknown"  # now: a value computed on the way is not the answer
    assert answers.compare("(1) 2√6/3 (2) 12/5", facts, finals) == "unknown"  # one piece only intermediate
    assert answers.compare("3", facts, finals) == "differ"  # nowhere in the lesson: still differ
    assert answers.compare("(1) 2√6/3 (2) 3", facts, finals) == "differ"


def test_a_lesson_without_conclusions_never_agrees_but_still_differs(tmp_path):
    folder = lesson_dir(tmp_path, "l2", KERNEL, None)
    facts, finals = answers.lesson_answers(folder), answers.final_answers(folder)
    assert answers.conclusions(folder) == [] and finals == []
    assert answers.compare("12/5", facts, finals) == "unknown"
    assert answers.compare("2√6/3", facts, finals) == "unknown"
    assert answers.compare("3", facts, finals) == "differ"  # the printed value is nowhere in the lesson
    assert answers.compare("@@#", facts, finals) == "unknown"


def test_a_conclusion_accepts_the_other_forms_of_its_fact(tmp_path):
    folder = lesson_dir(tmp_path, "l3", KERNEL, [])  # p01's own conclusion 「…的大小为 120°」 only
    facts, finals = answers.lesson_answers(folder), answers.final_answers(folder)
    assert r"120^\circ" in finals and "120" in finals and r"\dfrac{2 \pi}{3}" in finals
    for printed in ("120°", "120", "2π/3", "答：二面角 B-PC-D 的大小为 120°"):
        assert answers.compare(printed, facts, finals) == "agree", printed
    assert answers.compare("12/5", facts, finals) == "unknown"


def test_conclusions_come_from_the_stanzas_only(tmp_path):
    folder = lesson_dir(tmp_path, "l4", KERNEL, [r"\dfrac{12}{5}"])
    lesson = json.loads((folder / "lesson.json").read_text(encoding="utf-8"))
    op = {"id": "q.u1.1", "at": 0, "t": 0, "dur": 100, "k": "text", "role": "conclusion",
          "runs": [{"t": "math", "s": "7"}]}
    lesson["qas"] = [{"id": "q", "utts": [{"id": "q.u1", "say": "x", "ops": [op]}]}]
    lesson["polls"] = [{"id": "k1", "reveal": [{"id": "r1", "say": "x", "ops": [op]}]}]
    (folder / "lesson.json").write_text(json.dumps(lesson), encoding="utf-8")
    got = answers.conclusions(folder)
    assert r"\dfrac{12}{5}" in got and "所以 \\dfrac{12}{5}" in got and "7" not in got
    assert "120^\\circ" in got  # p01's own conclusion line
    (folder / "lesson.json").write_text("{broken", encoding="utf-8")
    assert answers.conclusions(folder) == [] and answers.conclusions(None) == []


@pytest.mark.parametrize("problem, printed, want", [
    ("p01", "120°", "agree"), ("p01", "-1/2", "unknown"),  # cos φ is on the way to φ: loose said agree
    ("p01", "2√6/3", "unknown"), ("p01", "90°", "differ"),
    ("p02", "√6/3", "agree"), ("p02", "1/3", "differ"),
    ("p03", "(2) 3；-1", "agree"),
    ("p05", "1/6", "agree"), ("p05", "1/3", "unknown"),  # loose said agree
])
def test_golden_lessons(tmp_path, problem, printed, want):
    golden = repo_root() / "fixtures" / "golden"
    (tmp_path / "lesson.json").write_text((golden / f"{problem}.lesson.json").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "kernel.json").write_text((golden / f"{problem}.kernel.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert answers.compare(printed, answers.lesson_answers(tmp_path), answers.final_answers(tmp_path)) == want


def test_check_lesson_uses_the_conclusions(tmp_path):
    lib = make_lib(tmp_path)
    ids = seed(lib, [("m1", "2√6/3"), ("m2", "12/5"), ("m3", "3")])
    lid = lesson_id_for("mx", None)
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = ?", (lid,))
    ready_lesson(lib.lessons.dir, lid, KERNEL, [r"\dfrac{2 \sqrt{6}}{3}"])
    answers.check_lesson(lib.db, lib.lessons.dir, lid)
    assert [col(lib, q) for q in ids] == ["agree", "unknown", "differ"]


# ============================================================== the column


def make_lib(data: Path):
    settings = load_settings(data_dir=data, tts="silent")
    lessons = LessonStore(settings.lessons_dir)
    lessons.dir.mkdir(parents=True, exist_ok=True)
    sessions = SessionStore(data / "sessions.db", settings.lessons_dir)
    sessions.open()
    ingest = IngestClient("http://ingest.test", client=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    lib = LibraryService(data, lessons, sessions, ingest)
    lib.db.ensure()
    return lib


def seed(lib, rows: list[tuple[str, str | None]], pid: str = "pp0000000000a1") -> list[int]:
    """One paper; a question per row (material, printed answer or None)."""
    now = time.time()
    ids = []
    with lib.db.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO papers (id, title, source, status, created_at, updated_at)"
                     " VALUES (?, '期中卷', 'upload', 'ready', ?, ?)", (pid, now, now))
        for k, (material, answer) in enumerate(rows, 1):
            qid = int(conn.execute("INSERT INTO questions (paper_id, ord, label, text, material_id, answer_known,"
                                   " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                   (pid, k, str(k), f"题目文字{k}", material, int(answer is not None), now, now)).lastrowid)
            if answer is not None:
                conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, ?, 'key_section')", (qid, answer))
            ids.append(qid)
    return ids


def lesson_json(conclude: list[str] | None) -> str:
    """p01's lesson whose board concludes ``conclude`` (math runs added to p01's own conclusion utterance); None:
    p01 with no conclusion line at all."""
    lesson = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for st in lesson["stanzas"]:
        for u in st["utts"]:
            ops = u.get("ops") or []
            mine = [o for o in ops if o.get("k") == "text" and o.get("role") == "conclusion"]
            if not mine:
                continue
            if conclude is None:
                u["ops"] = [o for o in ops if o not in mine]
                continue
            for n, tex in enumerate(conclude, len(ops) + 1):
                ops.append({**mine[0], "id": f"{u['id']}.{n}", "runs": [{"t": "text", "s": "所以 "}, {"t": "math", "s": tex}]})
    return json.dumps(lesson, ensure_ascii=False)


def conclusions_of(kernel: dict) -> list[str]:
    """A lesson that concludes every value of ``kernel`` (so its facts are all final answers)."""
    return [f["latex"] for r in kernel.values() if isinstance(r.get("facts"), dict) for f in r["facts"].values()
            if f["kind"] in answers.VALUE_KINDS]


def ready_lesson(lessons_dir: Path, lid: str, kernel: dict = KERNEL, conclude: list[str] | None | bool = True) -> None:
    """A ready lesson folder: p01's lesson and ``kernel`` as kernel.json. ``conclude``: True = its board concludes
    every value of ``kernel``; a list = those; None = no conclusion line at all."""
    folder = lessons_dir / lid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lesson.json").write_text(lesson_json(conclusions_of(kernel) if conclude is True else conclude),
                                        encoding="utf-8")
    (folder / "kernel.json").write_text(json.dumps(kernel), encoding="utf-8")


def col(lib, qid: int) -> str | None:
    return answers.read_check(lib.db, qid)


def test_check_lesson_writes_agree_differ_unknown_and_null(tmp_path):
    lib = make_lib(tmp_path)
    ids = seed(lib, [("m1", "12/5"), ("m2", "3"), ("m3", "B"), ("m4", None)])
    lid = lesson_id_for("mx", None)
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = ?", (lid,))
    ready_lesson(lib.lessons.dir, lid)
    before = {p.name: p.read_bytes() for p in (lib.lessons.dir / lid).iterdir()}
    changed = answers.check_lesson(lib.db, lib.lessons.dir, lid)
    assert sorted(changed) == ids[:3]
    assert [col(lib, q) for q in ids] == ["agree", "differ", "unknown", None]
    assert answers.check_lesson(lib.db, lib.lessons.dir, lid) == []  # nothing changed the second time
    assert {p.name: p.read_bytes() for p in (lib.lessons.dir / lid).iterdir()} == before  # the lesson is untouched
    assert sorted(answers.clear(lib.db, lid)) == ids[:3]
    assert [col(lib, q) for q in ids] == [None] * 4
    assert answers.refresh(lib.db, lib.lessons.dir, ids[0], lid, ready=True) and col(lib, ids[0]) == "agree"
    assert not answers.refresh(lib.db, lib.lessons.dir, ids[0], lid, ready=True)  # has a value: left alone
    assert answers.refresh(lib.db, lib.lessons.dir, ids[0], lid, ready=False) and col(lib, ids[0]) is None


def test_the_store_carries_the_column_on_summaries_details_and_question_states(tmp_path):
    """v0.9c integration: ``LibraryStore`` reads ``questions.answer_check`` itself (no wrapping of ``_summary`` or
    ``publish`` any more); the values and the JSON are what WP9-K's ``attach`` produced."""
    lib = make_lib(tmp_path)
    (q,) = seed(lib, [("m1", "12/5")])
    assert not hasattr(answers, "attach") and not hasattr(lib.store, "_answer_check_attached")
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET answer_check = 'differ' WHERE id = ?", (q,))
    assert lib.store.question_detail(q).answer_check == "differ"
    assert lib.store.paper_detail("pp0000000000a1").questions[0].answer_check == "differ"
    assert lib.store.search_questions(QuestionQuery()).items[0].answer_check == "differ"
    assert lib.store.question_state(q).answer_check == "differ"
    assert lib.store.answer_checks([q, q, 999]) == {q: "differ"}
    state = lib.store.link(q, "l" + "0" * 15)
    assert state is not None and state.answer_check == "differ"

    async def go():  # the watcher's badge event is a snapshot too
        sub = lib.events.subscribe()
        lib.watcher.apply("l" + "0" * 15, "ready", None)
        return sub.get_nowait()[1]

    event = asyncio.run(go())
    assert isinstance(event, QuestionState) and event.answer_check == "differ" and event.prep == "ready"
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET answer_check = NULL WHERE id = ?", (q,))
    detail = lib.store.question_detail(q)
    assert detail.answer_check is None and "answer_check" not in detail.model_dump_json()  # absent = not compared
    assert "answer_check" not in lib.store.question_state(q).model_dump_json()


# ============================================================== the queue hook


class FakePrep:
    """``prepare`` stand-in: writes p01's lesson and ``kernel`` as the lesson's kernel.json (no model)."""

    def __init__(self, lessons_dir: Path) -> None:
        self.dir = Path(lessons_dir)
        self.kernel: dict = KERNEL
        self.started: list[str] = []

    async def __call__(self, lesson_id, deps, *, text=None, material_id=None, on_state=lambda s: None, **kw):
        self.started.append(lesson_id)
        on_state(LessonState(id=lesson_id, status="model"))
        await asyncio.sleep(0)
        ready_lesson(self.dir, lesson_id, self.kernel)
        (self.dir / lesson_id / "meta.json").write_text(json.dumps({"usage": {"input_tokens": 1000}}), encoding="utf-8")
        state = LessonState(id=lesson_id, status="ready", lesson=Lesson.model_validate_json(GOLDEN.read_text("utf-8")))
        on_state(state)
        return state


class Materials:
    async def get(self, material_id):
        raise OSError("no ingest")


async def start_queue(data: Path):
    lib = make_lib(data)
    fake = FakePrep(lib.lessons.dir)
    deps = SimpleNamespace(materials=Materials(), model=None)
    runner = PrepRunner(lib.lessons, lambda: deps, prepare_fn=fake)
    queue = PrepQueue(lib, runner, Spend(lib.db, current_price=lambda: None, price_of=lambda label: None),
                      min_publish_interval=0)
    queue.attach()
    lib.queue = queue
    runner.resume_jobs()
    await queue.startup(run_loop=False)
    return lib, queue, runner, fake


async def pump(queue, runner, rounds: int = 20) -> None:
    for _ in range(rounds):
        await queue.schedule()
        await asyncio.sleep(0)
        while runner.jobs:
            await asyncio.gather(*runner.jobs.values(), return_exceptions=True)
        await asyncio.sleep(0)
        if not any(r[0] in ("queued", "running") for r in queue._live.values()):
            return


def test_a_ready_lesson_is_compared_a_redo_clears_it_and_the_event_carries_it(tmp_path):
    async def go():
        lib, queue, runner, fake = await start_queue(tmp_path)
        sub = lib.events.subscribe()
        a, b = seed(lib, [("m1", "12/5"), ("m2", "7")])
        queue.enqueue(PrepRequest(question_ids=[a, b]))
        await pump(queue, runner)
        assert (col(lib, a), col(lib, b)) == ("agree", "differ")
        events = []
        while not sub.empty():
            kind, data = sub.get_nowait()
            if kind == "question":
                events.append(data)
        last = {e.id: e for e in events}
        assert last[a].answer_check == "agree" and last[b].answer_check == "differ" and last[a].prep == "ready"

        fake.kernel = {"F": {"name": "F", "facts": {"x": fact("x", "scalar", "7")}}}
        seen: list = []
        orig = fake.__call__

        async def spy(lesson_id, deps, **kw):
            seen.append((col(lib, a), col(lib, b)))  # what the rows say while the redo runs
            return await orig(lesson_id, deps, **kw)

        runner.prepare_fn = spy
        queue.enqueue(PrepRequest(question_ids=[a, b], force=True, only_missing=False))
        await pump(queue, runner)
        assert (None, None) in seen  # cleared when the redo started
        assert (col(lib, a), col(lib, b)) == ("differ", "agree")  # compared with the new lesson
        await queue.shutdown()
        await runner.shutdown()

    asyncio.run(go())


def test_a_question_linked_to_a_lesson_that_is_ready_is_compared_at_once(tmp_path):
    async def go():
        lib, queue, runner, fake = await start_queue(tmp_path)
        (q,) = seed(lib, [("m1", "(1,2)")])
        lid = lesson_id_for("m1", None)
        ready_lesson(lib.lessons.dir, lid)
        await queue.open_question(q)
        assert col(lib, q) == "agree" and not fake.started
        await queue.shutdown()
        await runner.shutdown()

    asyncio.run(go())


def test_no_answer_text_in_the_logs(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    lib = make_lib(tmp_path)
    ids = seed(lib, [("m1", "答：所求概率为 3/10。"), ("m2", "(1) 证明略 (2) 120°")])
    lid = lesson_id_for("mx", None)
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = ?", (lid,))
    ready_lesson(lib.lessons.dir, lid, {"F": {"facts": "broken"}}, conclude=None)
    answers.check_lesson(lib.db, lib.lessons.dir, lid)
    assert [col(lib, q) for q in ids] == ["unknown", "unknown"]
    assert "概率" not in caplog.text and "证明" not in caplog.text and "3/10" not in caplog.text


# ============================================================== through the app: in the library, never in a lesson


@pytest.fixture
def client(tmp_path):
    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    deps = SimpleNamespace(materials=Materials(), model=None)
    app = create_app(settings, lambda: deps)  # type: ignore[arg-type,return-value]
    app.state.runner.prepare_fn = FakePrep(settings.lessons_dir)
    with TestClient(app) as c:
        yield c


def wait_idle(client, stall: float = 30.0) -> None:
    last, since = None, time.monotonic()
    while True:
        s = QueueState.model_validate(client.get("/api/library/queue").json())
        if s.queued == 0 and s.running == 0:
            return
        if (s.queued, s.running, s.done_today) != last:
            last, since = (s.queued, s.running, s.done_today), time.monotonic()
        elif time.monotonic() - since > stall:
            raise AssertionError("the queue did not drain")
        time.sleep(0.02)


def test_the_check_is_in_the_library_and_in_no_lesson_data_the_page_receives(client):
    lib = client.app.state.library
    a, b = seed(lib, [("mat1", "12/5"), ("mat2", "3")])
    opened = client.post(f"/api/library/questions/{a}/open").json()
    assert client.post("/api/library/prep", json={"question_ids": [b]}).status_code == 200
    wait_idle(client)
    lid_a, lid_b = lesson_id_for("mat1", None), lesson_id_for("mat2", None)

    # in the library: summary (paper view), detail, search results
    assert client.get(f"/api/library/questions/{a}").json()["answer_check"] == "agree"
    assert client.get(f"/api/library/questions/{b}").json()["answer_check"] == "differ"
    paper = client.get("/api/library/papers/pp0000000000a1").json()
    assert {q["id"]: q.get("answer_check") for q in paper["questions"]} == {a: "agree", b: "differ"}
    assert {q["id"]: q.get("answer_check") for q in client.get("/api/library/questions").json()["items"]} == \
        {a: "agree", b: "differ"}

    # not in anything a lesson page gets: the lesson and its state, the session, the lesson files; and what the page
    # gets is byte for byte the same whatever the check says
    def lesson_side():
        out = [client.get(f"/api/lessons/{lid}").text for lid in (lid_a, lid_b)]
        out.append(client.get(f"/api/sessions/{opened['session_id']}").text)
        for lid in (lid_a, lid_b):
            out += [f.read_text(encoding="utf-8") for f in sorted((lib.lessons.dir / lid).rglob("*"))
                    if f.is_file() and f.suffix in (".json", ".bs")]
        return out

    seen = lesson_side()
    assert all("answer_check" not in t and "12/5" not in t for t in seen)
    with lib.db.connect() as conn:
        conn.execute("UPDATE questions SET answer_check = CASE id WHEN ? THEN 'differ' ELSE 'agree' END", (a,))
    assert lesson_side() == seen
