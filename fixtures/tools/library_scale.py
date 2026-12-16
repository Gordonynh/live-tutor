#!/usr/bin/env python3
"""Scale check of the question library (docs/V09-ARCH.md §10.3 acceptance 5; WP9-K): a synthetic library of 50 000
questions in 2 000 papers (metadata and text only: no pages, no OCR, no lessons on disk), then

    paper list, first screen   LibraryStore.list_papers() (GET /api/library/papers)          ≤ 100 ms
    search, 95th percentile    LibraryStore.search_questions(find=…, filters)               ≤ 50 ms
    full reindex               meta, tags, cards, keys / MinHash / similar, search index    ≤ 3 min
    library.db on disk         after the reindex (with its WAL checkpointed)                 ≤ 200 MB

    scripts/py python fixtures/tools/library_scale.py --dir /tmp/somewhere        # a fresh library there
    scripts/py python fixtures/tools/library_scale.py --questions 5000 --papers 200 --json
    scripts/py python fixtures/tools/library_scale.py --dir … --reuse             # measure an existing one again

``--dir`` must be an empty or new directory outside the repository's ``data/`` (default: a new temporary directory,
removed afterwards unless ``--keep``). Prints numbers only (timings, counts, sizes) and ``ok`` / ``OVER`` per limit;
exit 1 when a limit is passed (the limits apply to the full size only). Timings are wall clock: a busy machine is
slower, so run it alone.

Questions are made from ~150 topic phrases of the four subjects (so the rule tagger and the topic filter have work),
4 000 made-up Chinese words drawn Zipf-like, formulas in OCR and LaTeX spellings, choice questions with options;
5 % are near copies of another question with one number changed (similar pairs for ``dedup``) and 1 % exact copies
(same-question pairs); 60 % have a printed answer, 5 % a linked lesson id.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIMITS = {"paper_list_cold_ms": 100.0, "paper_list_ms": 100.0, "search_p95_ms": 50.0, "reindex_s": 180.0, "db_mb": 200.0}

HAN = [chr(c) for c in range(0x4e00, 0x4e00 + 900)]
TOPICS = {
    "math": ["二面角", "线面角", "异面直线所成的角", "四棱锥", "三棱柱", "函数的单调性", "导数的几何意义", "极值", "零点",
             "等差数列", "等比数列", "数列求和", "椭圆的离心率", "双曲线的渐近线", "抛物线的焦点", "直线与圆的位置关系",
             "向量的数量积", "三角函数的图像", "正弦定理", "余弦定理", "古典概型", "二项式定理", "复数的模", "集合的交集",
             "不等式的解集", "对数函数", "指数函数", "分段函数", "奇偶性", "周期性", "线性规划", "回归方程", "排列组合",
             "条件概率", "正态分布", "空间向量", "平面向量", "圆锥曲线的切线", "数学归纳法", "命题的否定"],
    "physics": ["牛顿第二定律", "匀变速直线运动", "平抛运动", "圆周运动", "万有引力", "动能定理", "机械能守恒", "动量守恒",
                "电场强度", "电势差", "电容器", "闭合电路欧姆定律", "磁感应强度", "安培力", "洛伦兹力", "电磁感应",
                "交变电流", "变压器", "光电效应", "原子核衰变", "简谐运动", "机械波", "光的折射", "热力学第一定律",
                "理想气体状态方程", "斜面上的物块", "弹簧振子", "传送带", "滑块木板", "带电粒子在磁场中的运动"],
    "chem": ["氧化还原反应", "离子方程式", "物质的量", "化学平衡", "平衡常数", "反应速率", "电解池", "原电池", "盐类水解",
             "沉淀溶解平衡", "有机物的结构", "官能团", "同分异构体", "元素周期律", "化学键", "热化学方程式", "pH 计算",
             "勒夏特列原理", "酯化反应", "铝及其化合物", "铁及其化合物", "氮的氧化物", "硫酸", "实验装置", "滴定"],
    "bio": ["细胞膜的结构", "光合作用", "呼吸作用", "有丝分裂", "减数分裂", "基因的分离定律", "自由组合定律", "伴性遗传",
            "遗传系谱图", "DNA 的复制", "转录和翻译", "基因突变", "染色体变异", "生物进化", "神经调节", "激素调节",
            "免疫调节", "植物激素", "种群数量", "群落演替", "生态系统的能量流动", "物质循环", "酶的特性", "ATP"],
}
FORMULAS = ["f(x)=x²-{a}x+{b}", "f(x)=x^{{2}}-{a}x+{b}", "a_{{n+1}}={a}a_n+{b}", "a₁={a}", "x≤{a}", "\\frac{{{a}}}{{{b}}}",
            "{a}0°", "y=sin {a}x", "S_n={a}n²+{b}n", "|PF|={a}", "log_2 {b}", "∠ABC={a}0°", "AB={a}，BC={b}",
            "v₀={a} m/s", "m={b} kg", "E={a} V", "c(H⁺)=10^{{-{a}}} mol/L", "Aa×aa", "3:1"]
PUNCT = ["，", "。", "；", "、", "：", "（", "）"]
EXAMS = ["新课标Ⅰ卷", "新课标Ⅱ卷", "全国甲卷", "全国乙卷", "北京卷", "上海卷", "浙江卷", None]


def _say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def synth(conn, n_questions: int, n_papers: int, seed: int = 11) -> dict[str, int]:
    """Fill an empty library (migrated) with the synthetic papers and questions."""
    rnd = random.Random(seed)
    vocab = ["".join(rnd.choice(HAN[:600]) for _ in range(rnd.choice((2, 2, 3, 4)))) for _ in range(4000)]
    weights = [1 / (i + 5) for i in range(len(vocab))]
    subjects = list(TOPICS)
    now = time.time()
    per = max(1, n_questions // n_papers)
    papers, pages, sections, questions, opts, answers = [], [], [], [], [], []
    texts: list[str] = []
    qid = 0
    for k in range(n_papers):
        pid = f"pp{k + 1:012x}"
        subject = subjects[k % len(subjects)]
        year = 2010 + k % 16
        exam = rnd.choice(EXAMS)
        title = f"{year} {exam or '模拟卷'} {'数学' if subject == 'math' else subject} 第{k}套"
        upd = now - k * 37.0
        n_pages = 4 + k % 5
        papers.append((pid, title, "upload", subject, year, exam, f"{k:064x}", n_pages, "ready", 1, upd - 600, upd))
        pages.extend((pid, n, 1240, 1754, "pdf_text" if k % 3 else "ocr", 0.6 if (k % 97 == 0 and n == 1) else 0.95,
                      "done") for n in range(n_pages))
        sections.extend([(pid, 0, "一、选择题", "choice", 5.0), (pid, 1, "二、填空题", "blank", 5.0),
                         (pid, 2, "三、解答题", "answer", None)])
        count = per if k < n_papers - 1 else n_questions - per * (n_papers - 1)
        for o in range(count):
            qid += 1
            sec = 0 if o < count * 0.4 else (1 if o < count * 0.6 else 2)
            qtype = ("choice", "blank", "answer")[sec]
            r = rnd.random()
            if texts and r < 0.01:  # an exact copy: a same-question pair
                text = rnd.choice(texts)
            elif texts and r < 0.06:  # a near copy with one number changed: a similar pair
                base = rnd.choice(texts)
                digits = [i for i, ch in enumerate(base) if "0" <= ch <= "9"]
                if digits:
                    i = rnd.choice(digits)
                    text = base[:i] + str((int(base[i]) + 1) % 10) + base[i + 1:]
                else:
                    text = base + "（变式）"
            else:
                words = rnd.choices(vocab, weights, k=rnd.randint(30, 70))
                parts = [rnd.choice(TOPICS[subject])]
                for w in words:
                    parts.append(w)
                    x = rnd.random()
                    if x < 0.12:
                        parts.append(rnd.choice(PUNCT))
                    elif x < 0.16:
                        parts.append(" " + rnd.choice(FORMULAS).format(a=rnd.randint(2, 9), b=rnd.randint(1, 9)) + " ")
                    elif x < 0.17:
                        parts.append(rnd.choice(TOPICS[subject]))
                text = f"{o + 1}．" + "".join(parts)
                if qtype == "choice":
                    text += "\n" + " ".join(f"{L}．{rnd.randint(1, 20)}" for L in "ABCD")
            texts.append(text)
            lesson = f"l{qid:010x}" if rnd.random() < 0.05 else None
            questions.append((qid, pid, o, str(o + 1), sec, qtype, 5.0 if sec < 2 else 12.0, text, int(rnd.random() < 0.3),
                              f"m{qid:011x}", lesson, "ready" if lesson else "none", int(r < 0.6), 1, upd, upd))
            if qtype == "choice":
                opts.extend((qid, L, str(rnd.randint(1, 20))) for L in "ABCD")
            if r < 0.6:
                answers.append((qid, rnd.choice(["B", "12/5", "(1,2)", "x=3", "(1) 2√2 (2) 120°"]), "key_section"))
    conn.executemany("INSERT INTO papers (id, title, source, subject, year, exam, sha, page_count, status, split_rev,"
                     " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", papers)
    conn.executemany("INSERT INTO pages (paper_id, n, w, h, text_source, confidence, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     pages)
    conn.executemany("INSERT INTO sections (paper_id, ord, label, qtype, score_each) VALUES (?, ?, ?, ?, ?)", sections)
    conn.executemany("INSERT INTO questions (id, paper_id, ord, label, section_ord, qtype, score, text, has_figure,"
                     " material_id, lesson_id, prep, answer_known, split_rev, created_at, updated_at)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", questions)
    conn.executemany("INSERT INTO question_opts (question_id, label, text) VALUES (?, ?, ?)", opts)
    conn.executemany("INSERT INTO answers (question_id, text, source) VALUES (?, ?, ?)", answers)
    return {"papers": len(papers), "questions": len(questions), "pages": len(pages), "answers": len(answers)}


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


def measure(db, store, rounds: int, seed: int = 5) -> dict[str, float]:
    from contracts.library import QuestionQuery

    out: dict[str, float] = {}
    t = time.perf_counter()
    first = store.list_papers()
    out["paper_list_cold_ms"] = (time.perf_counter() - t) * 1000
    lst = []
    for _ in range(rounds):
        t = time.perf_counter()
        page = store.list_papers()
        lst.append((time.perf_counter() - t) * 1000)
    out["paper_list_ms"] = statistics.median(lst)
    out["paper_list_p95_ms"] = _pct(lst, 0.95)
    out["paper_list_items"] = len(page.items)
    t = time.perf_counter()
    store.list_papers(cursor=first.next_cursor)
    out["paper_list_next_ms"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    store.paper_detail(first.items[0].id)
    out["paper_view_ms"] = (time.perf_counter() - t) * 1000

    rnd = random.Random(seed)
    every_topic = [w for ws in TOPICS.values() for w in ws]
    times = []
    for k in range(rounds * 10):
        kw: dict = {"limit": 50}
        kind = k % 6
        if kind == 1:
            kw.update(subject=rnd.choice(list(TOPICS)), year_from=2012, year_to=2022)
        elif kind == 2:
            kw.update(qtype="answer", has_figure=bool(k % 2))
        elif kind == 3:
            kw["exam"] = "北京卷"
        elif kind == 4:
            kw["answer_known"] = True
        find = rnd.choice(every_topic) if kind != 5 else f"{rnd.choice(every_topic)} {rnd.choice(every_topic)}"
        q = QuestionQuery(find=find, **kw)
        t = time.perf_counter()
        store.search_questions(q)
        times.append((time.perf_counter() - t) * 1000)
    out["search_n"] = len(times)
    out["search_p50_ms"] = _pct(times, 0.5)
    out["search_p95_ms"] = _pct(times, 0.95)
    out["search_max_ms"] = max(times)
    return out


def db_size_mb(path: Path) -> float:
    return sum(p.stat().st_size for p in path.parent.glob(path.name + "*") if p.is_file()) / 1e6


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", help="where to build the library (new or empty; not the repository's data/)")
    ap.add_argument("--questions", type=int, default=50_000)
    ap.add_argument("--papers", type=int, default=2_000)
    ap.add_argument("--rounds", type=int, default=50, help="repetitions of each timing (search: ten times this)")
    ap.add_argument("--reuse", action="store_true", help="measure the library already in --dir (no build)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary directory")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    args = ap.parse_args(argv)

    sys.path[:0] = [str(ROOT / "services" / "tutor"), str(ROOT / "packages" / "contracts")]
    from tutor.library import cli
    from tutor.library.db import DB_NAME, LibraryDB
    from tutor.library.store import LibraryStore

    temp = args.dir is None
    folder = Path(tempfile.mkdtemp(prefix="library-scale-")) if temp else Path(args.dir).resolve()
    data_root = (ROOT / "data").resolve()
    if folder == data_root or data_root in folder.parents:
        print("refusing to write under the repository's data/", file=sys.stderr)
        return 2
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / DB_NAME
    if not args.reuse and any(folder.iterdir()):
        print(f"{folder} is not empty (use --reuse to measure what is there)", file=sys.stderr)
        return 2
    db = LibraryDB(path)
    db.ensure()
    res: dict[str, float | int | str] = {"questions_asked": args.questions, "papers_asked": args.papers}
    try:
        if not args.reuse:
            t = time.perf_counter()
            with db.connect() as conn:
                res.update(synth(conn, args.questions, args.papers))
            res["synth_s"] = round(time.perf_counter() - t, 1)
            _say(f"synthesised in {res['synth_s']} s; reindexing")
        t = time.perf_counter()
        done = cli.reindex_derived(db, folder / "lessons",
                                   progress=lambda i, n: _say(f"  {i}/{n}") if i % 10_000 == 0 else None)
        res["reindex_derived_s"] = round(time.perf_counter() - t, 1)
        t2 = time.perf_counter()
        res["fts_rows"] = cli.reindex_fts(db) or 0
        res["reindex_fts_s"] = round(time.perf_counter() - t2, 1)
        res["reindex_s"] = round(time.perf_counter() - t, 1)
        res.update({k: v for k, v in done.items() if k != "questions"})
        with db.connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        res["db_mb"] = round(db_size_mb(path), 1)
        store = LibraryStore(db, prep_of=lambda lid: ("ready", None))
        res.update({k: round(v, 2) if isinstance(v, float) else v for k, v in measure(db, store, args.rounds).items()})
    finally:
        if temp and not args.keep:
            shutil.rmtree(folder, ignore_errors=True)
    full = args.questions >= 50_000 and args.papers <= 2_000
    verdict = {k: ("ok" if float(res[k]) <= lim else "OVER") for k, lim in LIMITS.items()}
    if args.json:
        print(json.dumps({"results": res, "limits": LIMITS, "verdict": verdict, "full_size": full}, ensure_ascii=False))
    else:
        for k, v in res.items():
            print(f"{k} {v}")
        for k, lim in LIMITS.items():
            print(f"limit {k} {res[k]} <= {lim} {verdict[k]}")
        if not full:
            print("below the full size: the limits are for 50000 questions in 2000 papers")
    return 1 if full and "OVER" in verdict.values() else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", "0")
    sys.exit(main())
