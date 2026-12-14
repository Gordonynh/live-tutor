"""WP9-B: the import runner against a fake ingest (docs/V09-ARCH.md §3.1, §3.2; acceptance 8 of §10.1).

Duplicates by sha, a broken page that fails alone, restart without redoing finished pages, questions or files,
``import`` events page by page, photo groups, pasted text, cancelling, and the source files deleted after import."""

from __future__ import annotations

import asyncio

import pytest
from contracts.library import ImportOptions, ImportProgress

from tutor.library.store import group_sha, paper_id_for

Q = lambda label, text, **kw: {"label": label, "text": text, **kw}  # noqa: E731


def three_page_paper(make_pdf, bad_page: int | None = None) -> bytes:
    pages = [
        {"title": "2025 期中数学测试卷", "questions": [Q("1", "1.已知集合A={1,2}，求A的子集个数", answer="4"),
                                                    Q("2", "2.函数f(x)=x^2的最小值")]},
        {"questions": [Q("3", "3.解方程x^2-3x+2=0"), Q("4", "4.求二面角的大小", figure=True)]},
        {"questions": [Q("5", "5.数列{a_n}满足a_1=1，求通项")]},
    ]
    if bad_page is not None:
        pages[bad_page]["bad"] = True
    return make_pdf(*pages)


async def run(parts, bid):
    parts.store.set_batch(bid, "running")
    await parts.runner.drain()


async def test_three_files_one_duplicate_one_broken_page(parts, make_pdf, data_dir):
    a = make_pdf({"questions": [Q("1", "1.求函数y=sinx的周期")]}, {"questions": [Q("2", "2.求y=cosx的最大值")]})
    b = three_page_paper(make_pdf, bad_page=1)
    first = parts.store.new_batch(ImportOptions())
    parts.upload(first.id, "pdf", "旧卷.pdf", a)
    await run(parts, first.id)
    pid_a = paper_id_for(__import__("hashlib").sha256(a).hexdigest())
    assert parts.store.paper_row(pid_a)["status"] == "ready"

    batch = parts.store.new_batch(ImportOptions())
    dup = parts.upload(batch.id, "pdf", "旧卷-副本.pdf", a)  # already in the library
    parts.upload(batch.id, "pdf", "期中.pdf", b)
    again = parts.upload(batch.id, "pdf", "期中-副本.pdf", b)  # twice in this batch
    assert dup.state == "duplicate" and dup.duplicate_of == pid_a
    assert again.state == "duplicate" and again.duplicate_of is None

    q = None

    async def collect():
        nonlocal q
        q = parts.events.subscribe()

    await collect()
    await run(parts, batch.id)
    done = parts.store.batch(batch.id)
    assert done.status == "done"
    items = {it.ord: it for it in done.items}
    pid_b = items[1].paper_id
    assert items[0].state == "duplicate" and items[0].duplicate_of == pid_a
    assert items[2].state == "duplicate" and items[2].duplicate_of == pid_b
    assert items[1].state == "partial" and (items[1].pages_done, items[1].pages_total) == (3, 3)

    detail = parts.store.paper_detail(pid_b)
    assert detail.paper.status == "partial" and detail.paper.title == "2025 期中数学测试卷"
    assert [(p.n, p.status, p.reason) for p in detail.pages] == [(0, "done", None), (1, "failed", "ocr_failed"),
                                                                    (2, "done", None)]
    assert [x.label for x in detail.questions] == ["1", "2", "5"]  # the broken page's questions are missing
    assert detail.questions[0].answer_known and detail.questions[0].material_id.startswith("m")
    assert detail.questions[0].thumb == f"/api/materials/{detail.questions[0].material_id}/pages/0.png"
    assert items[1].questions == 3
    # nothing is redone for the duplicates, the broken page was tried once
    assert parts.ingest.count("raster", pid_b) == 1 and parts.ingest.count("layout", pid_b) == 3
    # §8: data/papers/ is 700; Q7: source files and the staging area are gone
    assert (data_dir / "papers").stat().st_mode & 0o777 == 0o700
    assert not any((data_dir / "papers" / pid_b / "in").glob("*"))
    assert not any((data_dir / "papers" / ".staging").glob("*/*"))

    # import events arrive page by page for the paper's item
    events = []
    while not q.empty():
        kind, data = q.get_nowait()
        if kind == "import" and data.ord == 1:
            events.append(data)
    assert all(isinstance(e, ImportProgress) for e in events)
    reading = [e.pages_done for e in events if e.step == "layout"]
    assert reading[:4] == [0, 1, 2, 3]
    assert events[-1].state == "partial"


@pytest.mark.parametrize("kill", [("layout", 2), ("crop", "3")])
async def test_restart_resumes_without_redoing(parts, make_pdf, killed, kill):
    content = three_page_paper(make_pdf)
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "期中.pdf", content)
    parts.ingest.kill.add(kill)
    parts.store.set_batch(batch.id, "running")
    with pytest.raises(killed):
        await parts.runner.drain()
    pid = parts.store.batch(batch.id).items[0].paper_id
    assert parts.store.paper_row(pid)["status"] == "importing"
    before = parts.ingest.calls.copy()

    parts.restart()  # a new process: new objects and a new ingest, same files
    await parts.runner.drain()  # the batch is still running: it is picked up
    after = parts.ingest.calls
    assert parts.store.batch(batch.id).status == "done"
    assert parts.store.paper_row(pid)["status"] == "ready"
    assert after[("raster", pid, 0)] == 0  # the file was rasterised before the kill
    for n in range(3):  # pages read before the kill are not read again
        assert before[("layout", pid, n)] + after[("layout", pid, n)] == (2 if kill == ("layout", n) else 1)
    if kill[0] == "crop":
        assert after[("split", pid)] == 0
        assert after[("crop", pid, "1")] == 0 and after[("crop", pid, "2")] == 0  # stored before the kill
        assert after[("crop", pid, "3")] == 1
    assert [q.label for q in parts.store.paper_detail(pid).questions] == ["1", "2", "3", "4", "5"]


async def test_rasterising_failure_of_one_page_and_of_a_whole_file(parts, make_pdf, make_photo):
    batch = parts.store.new_batch(ImportOptions(photos="one"))
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [Q("1", "1.甲")]}, {"badraster": True}))
    p1 = parts.upload(batch.id, "photo", "IMG_1.jpg", make_photo({"questions": [Q("1", "1.乙")]}))
    p2 = parts.upload(batch.id, "photo", "IMG_2.jpg", make_photo({"questions": [Q("2", "2.丙")]}))
    await run(parts, batch.id)
    items = parts.store.batch(batch.id).items
    assert items[0].state == "partial"
    pid_pdf = items[0].paper_id
    assert [p.status for p in parts.store.paper_detail(pid_pdf).pages] == ["done", "failed"]
    # the two photos are one paper, pages in upload order
    assert items[1].paper_id == items[2].paper_id == paper_id_for(group_sha([p1.file_sha, p2.file_sha]))
    detail = parts.store.paper_detail(items[1].paper_id)
    assert detail.paper.page_count == 2 and [q.label for q in detail.questions] == ["1", "2"]
    assert detail.paper.title == "IMG_1"


async def test_photo_groups_and_each(parts, make_photo):
    batch = parts.store.new_batch(ImportOptions(photos="each"))
    for i in range(3):
        parts.upload(batch.id, "photo", f"{i}.jpg", make_photo({"questions": [Q("1", f"1.题{i}")]}), group="g")
    for i in range(2):
        parts.upload(batch.id, "photo", f"x{i}.jpg", make_photo({"questions": [Q("1", f"1.另{i}")]}))
    await run(parts, batch.id)
    items = parts.store.batch(batch.id).items
    assert len({it.paper_id for it in items[:3]}) == 1  # the group
    assert len({it.paper_id for it in items[3:]}) == 2  # each ungrouped photo alone
    assert parts.store.paper_row(items[0].paper_id)["page_count"] == 3
    # the same group again is a duplicate as a whole
    again = parts.store.new_batch(ImportOptions(photos="each"))
    for i in range(3):
        parts.upload(again.id, "photo", f"{i}.jpg", make_photo({"questions": [Q("1", f"1.题{i}")]}), group="g")
    assert all(it.state == "duplicate" for it in parts.store.batch(again.id).items)


async def test_pasted_text_paper(parts):
    text = ("2024 高二物理测试卷\n姓名：____ 班级：____\n一、选择题：每小题 4 分\n"
            "1. 下列说法正确的是\nA. 甲 B. 乙 C. 丙 D. 丁\n【答案】B\n"
            "二、解答题\n13.（10分）小车从静止开始做匀加速运动\n(1)求加速度\n(2)求位移\n参考答案\n1. B\n13. a=2m/s²\n")
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "text", "", text.encode())
    await run(parts, batch.id)
    item = parts.store.batch(batch.id).items[0]
    assert item.state == "done" and item.questions == 2
    detail = parts.store.paper_detail(item.paper_id)
    assert detail.paper.source == "text" and detail.paper.status == "ready"
    assert detail.paper.title == "2024 高二物理测试卷"
    assert [(s.label, s.qtype, s.score_each) for s in detail.sections] == [("一、选择题", "choice", 4.0),
                                                                          ("二、解答题", "answer", None)]
    q1, q13 = detail.questions
    assert (q1.qtype, q1.score, [o.label for o in q1.options]) == ("choice", 4.0, ["A", "B", "C", "D"])
    assert q1.material_id is None and q1.thumb is None
    assert (q13.label, q13.score) == ("13", 10.0)
    full = parts.store.question_detail(q13.id, answer=True)
    assert [p.label for p in full.parts] == ["1", "2"]
    assert "a=2" not in full.text and full.answer.text == "a=2m/s²" and full.answer.source == "key_section"
    first = parts.store.question_detail(q1.id, answer=True)
    assert "【答案】" not in first.text and first.answer.source == "inline"
    assert parts.store.question_detail(q1.id).answer is None
    assert parts.ingest.calls == {}  # a paste never goes to ingest


async def test_cancel_removes_papers_without_questions(parts, make_pdf):
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [Q("1", "1.甲")]}, {"questions": [Q("2", "2.乙")]}))
    parts.upload(batch.id, "pdf", "b.pdf", make_pdf({"questions": [Q("1", "1.丙")]}))
    parts.store.set_batch(batch.id, "running")
    orig = parts.ingest.layout

    def layout_then_cancel(pid, n):
        parts.store.cancel_batch(batch.id)  # the user cancels while the first page is read
        return orig(pid, n)

    parts.ingest.layout = layout_then_cancel
    await parts.runner.drain()
    b = parts.store.batch(batch.id)
    assert b.status == "cancelled" and {it.state for it in b.items} == {"cancelled"}
    assert all(it.paper_id is None for it in b.items)  # no question made it: the papers are gone
    assert parts.store.list_papers().items == []


async def test_crop_failure_only_hits_that_question(parts, make_pdf):
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [Q("1", "1.好题"), Q("2", "2.这题裁不了")]}))
    await run(parts, batch.id)
    item = parts.store.batch(batch.id).items[0]
    detail = parts.store.paper_detail(item.paper_id)
    assert item.state == "partial" and detail.paper.status == "partial"
    assert [q.material_id is not None for q in detail.questions] == [True, False]


async def test_low_confidence_page_means_review(parts, make_pdf):
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [Q("1", "1.甲")], "conf": 0.5}))
    await run(parts, batch.id)
    summary = parts.store.paper_summary(parts.store.batch(batch.id).items[0].paper_id)
    assert (summary.status, summary.review_pages) == ("review", 1)


async def test_ingest_down_fails_the_file(parts, make_pdf):
    import httpx

    from tutor.library.imports import IngestClient

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    parts.runner.ingest = IngestClient("http://ingest.test", client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [Q("1", "1.甲")]}))
    await run(parts, batch.id)
    item = parts.store.batch(batch.id).items[0]
    assert (item.state, item.reason) == ("failed", "ingest_unavailable")
    assert parts.store.paper_row(item.paper_id)["status"] == "failed"


async def test_background_loop_picks_up_running_batches(parts, make_pdf):
    batch = parts.store.new_batch(ImportOptions())
    parts.upload(batch.id, "pdf", "a.pdf", make_pdf({"questions": [Q("1", "1.甲")]}))
    parts.store.set_batch(batch.id, "running")
    parts.runner.start()
    try:
        for _ in range(200):
            if parts.store.batch(batch.id).status == "done":
                break
            await asyncio.sleep(0.01)
    finally:
        await parts.runner.stop()
    assert parts.store.batch(batch.id).status == "done"


async def test_the_figure_hash_of_the_crop_decides_same_or_near(parts, make_pdf):
    """Same text, another figure → not the same question; the same figure (re-scanned, a few bits off) → the same."""
    text = "5.如图，在三棱锥P-ABC中，PA⊥平面ABC，AB⊥BC，PA=AB=BC=2，点E为PC的中点，求直线AE与平面PBC所成角的正弦值"
    parts.ingest.fig_hashes[text] = "d993b29292b6246d"

    async def paper(title, hash_):
        parts.ingest.fig_hashes[text] = hash_
        b = parts.store.new_batch(ImportOptions())
        parts.upload(b.id, "pdf", f"{title}.pdf", make_pdf({"title": title, "questions": [Q("5", text, figure=True)]}))
        await run(parts, b.id)
        with parts.store.db.connect() as conn:
            return conn.execute("SELECT id, fig_hash FROM questions WHERE paper_id IN"
                                " (SELECT id FROM papers WHERE title = ?)", (title,)).fetchone()

    a = await paper("甲卷", "d993b29292b6246d")
    b = await paper("乙卷", "26d99b4a4d4d9b92")  # the complement: every bit differs
    c = await paper("丙卷", "d993b29292b6246f")  # one bit off
    assert (a["fig_hash"], b["fig_hash"], c["fig_hash"]) == ("d993b29292b6246d", "26d99b4a4d4d9b92", "d993b29292b6246f")
    with parts.store.db.connect() as conn:
        kind = {(r["question_id"], r["other_id"]): r["kind"] for r in conn.execute("SELECT * FROM similar")}
    assert kind[(a["id"], b["id"])] == "near" and kind[(a["id"], c["id"])] == "same"
