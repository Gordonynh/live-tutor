"""WP9-F: same and similar questions (``tutor.library.dedup``, docs/V09-ARCH.md §4.6; acceptance §10.2 item 3).

* the same question from a text-layer paper and from a scan (OCR spacing and a slightly different figure render) → same,
  and it shares the lesson;
* p05 with ``Aa`` changed to ``aa`` → near, not same, no shared lesson, ``diff`` names the change;
* the same text with another figure → not same (near, ``题图不同``);
* MinHash / LSH / dHash building blocks."""

from __future__ import annotations

import json

import numpy as np
import pytest
from contracts.library import ImportOptions, SplitPlan, SplitQuestion

from tutor.library import dedup
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore
from tutor.modelport.replay import problem_body
from tutor.prep.config import repo_root

PROBLEMS = repo_root() / "fixtures" / "problems"


def problem(name: str) -> str:
    return problem_body(next(PROBLEMS.glob(f"{name}_*.md")).read_text(encoding="utf-8"))


@pytest.fixture
def store(tmp_path):
    return LibraryStore(LibraryDB(tmp_path / "library.db"))


def add_paper(store, pid, texts, *, figure=False):
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(pid, title=pid, source="upload", sha=pid * 2, files=[], items=[], bid=bid)
    qs = [SplitQuestion(key=f"q{i + 1}", label=str(i + 7), qtype="answer", text=t, regions=[],
                        figures=["fig"] if figure else [], confidence=1.0) for i, t in enumerate(texts)]
    store.save_split(SplitPlan(paper_id=pid, rev=1, author="rule", pages=[], sections=[], questions=qs))
    ids = [store.add_question(pid, i, q, None, 1) for i, q in enumerate(qs)]
    store.finish_paper(pid)
    return ids


def set_figure(store, qid, gray):
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET fig_hash = ?, has_figure = 1 WHERE id = ?", (dedup.dhash_gray(gray), qid))
        dedup.apply(conn, [qid])


VECTOR_HASH = "d993b29292b6246d"  # the same constant as services/ingest/tests/test_fig_hash.py: both ends hash alike


def test_dhash_matches_the_ingest_implementation_on_the_shared_vector():
    ys, xs = np.mgrid[0:64, 0:90]
    arr = (128 + 100 * np.sin(xs / 5.0 + (ys // 9) * 1.3) * np.cos(ys / 17.0)).astype(np.float64)
    assert dedup.dhash_gray(arr) == VECTOR_HASH


def pyramid(seed=0, noise=0.0, shift=0):
    """A figure: a bright triangle on a light page. ``noise`` adds scan noise, ``shift`` moves it a few pixels."""
    rng = np.random.default_rng(seed)
    img = np.full((200, 300), 235.0)
    for y in range(40, 170):
        half = int((y - 40) * 0.6)
        img[y, 150 + shift - half:150 + shift + half] = 40.0
    img[165:172, 60:240] = 30.0
    return np.clip(img + rng.normal(0, noise, img.shape) * 255, 0, 255)


def bars(seed=0):
    img = np.full((200, 300), 235.0)
    for k, h in enumerate([30, 90, 140, 60, 110]):
        img[170 - h:170, 30 + k * 50:60 + k * 50] = 40.0
    return img


def pairs(store):
    with store.db.connect() as conn:
        return {(r["question_id"], r["other_id"]): (r["kind"], r["score"], json.loads(r["diff"]))
                for r in conn.execute("SELECT * FROM similar")}


# ---------------------------------------------------------------- the acceptance scenarios


def test_a_text_layer_question_and_its_scan_are_the_same_and_share_the_lesson(store):
    text = problem("p01")
    scan = "7．（本小题满分15分）\n" + text.replace("，", "，\n").replace("(1)", "（1）").replace(" ", "")  # OCR spacing, label
    (a,) = add_paper(store, "pp0000000000d1", ["7．" + text], figure=True)
    (b,) = add_paper(store, "pp0000000000d2", [scan], figure=True)
    set_figure(store, a, pyramid(seed=1))
    with store.db.connect() as conn:  # the first paper's question has been prepared
        conn.execute("UPDATE questions SET lesson_id = 'l9', prep = 'ready' WHERE id = ?", (a,))
    set_figure(store, b, pyramid(seed=2, noise=0.04, shift=3))  # the scan: noisy, a few pixels off
    p = pairs(store)
    assert p[(a, b)][0] == "same" and p[(b, a)][0] == "same" and p[(a, b)][1] == 1.0
    with store.db.connect() as conn:
        assert conn.execute("SELECT lesson_id, prep FROM questions WHERE id = ?", (b,)).fetchone()[:] == ("l9", "ready")
        assert dedup.same_lesson(conn, b) == ("l9", "ready")
        got = dedup.similar_list(conn, b)
    assert [(s.id, s.kind) for s in got] == [(a, "same")]


def test_p05_with_aa_for_Aa_is_near_not_same_and_keeps_its_own_lesson(store):
    text = problem("p05")
    assert "Aa" in text
    (a,) = add_paper(store, "pp0000000000d3", [text])
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'l5', prep = 'ready' WHERE id = ?", (a,))
    (b,) = add_paper(store, "pp0000000000d4", [text.replace("Aa", "aa")])
    p = pairs(store)
    kind, score, diff = p[(b, a)]
    assert kind == "near" and 0.85 <= score <= 0.99
    assert any("Aa" in d and "aa" in d for d in diff) and diff[0].startswith("「") and "→" in diff[0]
    assert diff[0].index("aa") < diff[0].index("Aa")  # b → a: 「aa」→「Aa」
    kind2, _, diff2 = p[(a, b)]  # from a's side the arrow turns round: 「Aa」→「aa」
    assert kind2 == "near" and diff2[0].index("Aa") < diff2[0].index("aa")
    with store.db.connect() as conn:
        assert conn.execute("SELECT lesson_id FROM questions WHERE id = ?", (b,)).fetchone()[0] is None
        assert dedup.same_lesson(conn, b) is None
        assert dedup.near_counts(conn, [a, b]) == {a: 1, b: 1}
        near = dedup.similar_list(conn, b, "near")
    assert near[0].id == a and near[0].prep == "ready" and near[0].label == "7"


def test_the_same_text_with_another_figure_is_not_the_same(store):
    text = problem("p01")
    (a,) = add_paper(store, "pp0000000000d5", [text], figure=True)
    (b,) = add_paper(store, "pp0000000000d6", [text], figure=True)
    set_figure(store, a, pyramid())
    set_figure(store, b, bars())
    assert dedup.hamming(dedup.dhash_gray(pyramid()), dedup.dhash_gray(bars())) > dedup.DHASH_MAX
    kind, _, diff = pairs(store)[(b, a)]
    assert kind == "near" and diff == [dedup.FIGURE_DIFF]


def test_one_question_with_a_figure_and_one_without_are_not_the_same(store):
    text = problem("p02")
    (a,) = add_paper(store, "pp0000000000d7", [text], figure=True)
    (b,) = add_paper(store, "pp0000000000d8", [text])
    assert pairs(store)[(a, b)][0] == "near"
    assert dedup.figures_agree(None, False, None, False) and not dedup.figures_agree(None, True, None, False)
    assert not dedup.figures_agree("0" * 16, True, None, True)


def test_unrelated_questions_are_not_related(store):
    add_paper(store, "pp0000000000d9", [problem("p01"), problem("p04"), problem("p08")])
    assert pairs(store) == {}


# ---------------------------------------------------------------- the machinery


def test_apply_is_idempotent_and_follows_edits(store):
    text = problem("p03")
    (a,) = add_paper(store, "pp0000000000e1", [text])
    (b,) = add_paper(store, "pp0000000000e2", [text.replace("3", "4", 1)])
    assert pairs(store)[(a, b)][0] == "near"
    with store.db.connect() as conn:
        dedup.apply(conn, [a, b])
        dedup.apply(conn, [a, b])
    assert len(pairs(store)) == 2
    store.set_question_text(b, text)  # corrected to read exactly like a
    assert pairs(store)[(a, b)][:2] == ("same", 1.0)
    store.set_question_text(b, "完全不同的一道题：求证任意三角形内角和为180度。" * 3)
    assert pairs(store) == {}
    with store.db.connect() as conn:  # deleting a paper takes its rows with it
        store.delete_paper("pp0000000000e1")
        assert conn.execute("SELECT COUNT(*) FROM qband WHERE question_id = ?", (a,)).fetchone()[0] == 0


def test_questions_get_a_key_a_minhash_and_sixteen_bands(store):
    (a,) = add_paper(store, "pp0000000000e3", [problem("p01")])
    with store.db.connect() as conn:
        row = conn.execute("SELECT qkey, mh FROM questions WHERE id = ?", (a,)).fetchone()
        bands = conn.execute("SELECT band FROM qband WHERE question_id = ? ORDER BY band", (a,)).fetchall()
    assert len(row["qkey"]) == 16 and len(row["mh"]) == dedup.MH_N * 4
    assert [r[0] for r in bands] == list(range(dedup.BANDS))
    assert np.array_equal(dedup.mh_from_bytes(row["mh"]), dedup.minhash(problem("p01")))


def test_minhash_estimates_the_overlap():
    base = problem("p01")
    near = base.replace("2", "3", 1)
    other = problem("p04")
    same = dedup.jaccard_estimate(dedup.minhash(base), dedup.minhash(base))
    close = dedup.jaccard_estimate(dedup.minhash(base), dedup.minhash(near))
    far = dedup.jaccard_estimate(dedup.minhash(base), dedup.minhash(other))
    assert same == 1.0 and close > 0.6 and far < 0.2
    assert dedup.minhash("") is None and dedup.minhash("a") is not None
    shared = set(dedup.bands_of(dedup.minhash(base))) & set(dedup.bands_of(dedup.minhash(near)))
    assert shared  # LSH would have found it


def test_dhash_survives_noise_and_tells_figures_apart():
    h = dedup.dhash_gray(pyramid())
    assert len(h) == 16
    assert dedup.hamming(h, dedup.dhash_gray(pyramid(seed=5, noise=0.05, shift=2))) <= dedup.DHASH_MAX
    assert dedup.hamming(h, dedup.dhash_gray(bars())) > dedup.DHASH_MAX
    assert dedup.dhash_gray(np.zeros((5, 5, 3))) == dedup.dhash_gray(np.zeros((9, 9))) == "0" * 16
    assert dedup.dhash_gray(pyramid() / 255) == h  # 0..1 arrays read the same
    with pytest.raises(ValueError):
        dedup.dhash_gray(np.zeros(5))


def test_dhash_bytes_reads_an_image_when_pil_is_there():
    pil = pytest.importorskip("PIL.Image")
    import io

    im = pil.fromarray(pyramid().astype("uint8"))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    assert dedup.dhash_bytes(buf.getvalue()) == dedup.dhash_gray(pyramid().astype("uint8"))
    assert dedup.dhash_bytes(b"not an image") is None


def test_apply_can_hash_the_figure_itself(store):
    (a,) = add_paper(store, "pp0000000000e4", [problem("p01")], figure=True)
    pytest.importorskip("PIL.Image")
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(pyramid().astype("uint8")).save(buf, "PNG")
    with store.db.connect() as conn:
        dedup.apply(conn, [a], figure=lambda qid: buf.getvalue())
        assert conn.execute("SELECT fig_hash FROM questions WHERE id = ?", (a,)).fetchone()[0] is not None


def test_a_near_list_is_capped_and_best_first(store):
    base = problem("p03")
    texts = [base] + [base.replace("3", str(4 + i % 5), 1) + ("。" * (i // 5)) for i in range(25)]
    ids = add_paper(store, "pp0000000000e5", texts)
    with store.db.connect() as conn:
        got = dedup.similar_list(conn, ids[0], "near")
    assert len(got) <= dedup.NEAR_CAP
    assert [s.score for s in got] == sorted((s.score for s in got), reverse=True)
    assert all(len(s.diff) <= 3 and s.excerpt == (texts[ids.index(s.id)])[:80] for s in got)
