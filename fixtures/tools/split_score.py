#!/usr/bin/env python3
"""Score question splits (``contracts.SplitPlan``) against the truth of a paper (V09-ARCH §10.1, §10.5).

    scripts/py-ingest python fixtures/tools/split_score.py data/papers/pp0123456789ab --truth fixtures/papers/.gen/s02-double-cross/s02-double-cross.truth.json
    scripts/py-ingest python fixtures/tools/split_score.py plans/ --truth-dir fixtures/papers/.gen --check pdf
    scripts/py-ingest python fixtures/tools/split_score.py plan.json --truth t.json --layouts data/papers/<pid>/layout --json

A plan argument is a SplitPlan JSON file, a paper directory (``split.json`` and, when present, ``layout/<n>.json``,
as ingest writes ``data/papers/<pid>/``) or a directory of SplitPlan files. With ``--truth-dir`` each plan finds its
truth by ``paper_id`` or file name (``<name>.split.json`` / ``<name>.json`` ↔ ``<name>.truth.json``; scanned truths
are named ``<name>-scan``).

The truth (``make_papers.py`` writes it; WP9-K's ``export-truth`` should write the same) has ``pages[].lines``
(id, text, rect, optional quad for scans, role, owner) and ``plan``, a SplitPlan whose line ids are those truth
lines. Predicted lines are mapped to truth lines by geometry, never by id, so any reader's line ids work:

- **layout mode** (PageLayouts given): every predicted line id → its quad → the truth line under its centre;
- **region mode** (plan only): every truth line → the predicted question whose region rect contains its centre.

Metrics (one paper; ``aggregate`` sums counts over many):

- ``boundary_f1``: a predicted question is correct when the truth body lines (stem, sub-question and option lines)
  it covers have Jaccard ≥ ``iou`` (0.9) with one truth question's body lines (one-to-one, greedy); F1 over
  questions. Covering a header, title, section heading or the answer zone counts against it.
- ``line_accuracy``: truth body lines owned by the predicted question matched to their truth question.
- ``sequence_exact``: the printed numbers in paper order are exactly the truth's.
- ``section_accuracy`` / ``qtype_accuracy`` / ``score_accuracy``: over matched questions.
- ``split_rate``: F1 of sub-questions and options (label equal and text ≥ 0.8 similar) over all questions.
- ``figure_accuracy``: truth figures whose owner's match claims them (layout mode: by the figure's rect; region
  mode: the match lists a figure and a region holds the figure's centre).
- ``answer_accuracy``: matched questions with a printed answer whose plan answer has similar text.
- ``answer_leaks`` (must be 0): truth answer lines (【答案】【解析】, the 「参考答案」 zone) that end up in a
  question: their text inside a question's ``text``, an answer marker in a question's ``text``, or (layout mode) a
  predicted body line on an answer line.
- ``name_leaks`` (must be 0): occurrences of the header's student name in the plan, the layouts and any extra
  texts given.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

BODY = ("stem", "part", "option")
ANSWER_ROLES = ("answer", "key", "key_head")
MARKERS = ("【答案】", "【解析】", "【详解】", "【分析】", "参考答案", "答案解析")

THRESHOLDS = {
    # V09-ARCH §10.1 acceptance 2–4 (synthetic papers)
    "pdf": {"boundary_f1": 0.98, "sequence_exact": 1.0, "section_accuracy": 1.0, "qtype_accuracy": 1.0,
            "score_accuracy": 1.0, "split_rate": 0.95, "answer_leaks": 0, "name_leaks": 0},
    "scan": {"boundary_f1": 0.92, "figure_accuracy": 0.9, "answer_leaks": 0, "name_leaks": 0},
}


# ---------------------------------------------------------------- text and geometry


def norm(s: str | None) -> str:
    """For comparing texts: NFKC, lower case, no whitespace, no script markers (``x^{2}`` ~ ``x2`` ~ OCR's ``x2``)."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    return "".join(c for c in s if not c.isspace() and c not in "^_{}")


def similar(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def norm_label(s: str | None) -> str:
    return norm(s).strip("().．、") if s is not None else ""


def _poly(item: dict) -> list[tuple[float, float]]:
    q = item.get("quad")
    if q:
        return [(q[i], q[i + 1]) for i in range(0, 8, 2)]
    r = item["rect"]
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]


def _center(item: dict) -> tuple[float, float]:
    if "rect" in item:
        r = item["rect"]
        return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
    q = item["quad"]
    return (sum(q[0::2]) / 4, sum(q[1::2]) / 4)


def _inside(pt, poly, pad: float = 0.0) -> bool:
    x, y = pt
    if pad:
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        if not (min(xs) - pad <= x <= max(xs) + pad and min(ys) - pad <= y <= max(ys) + pad):
            return False
        if len(poly) == 4 and poly[0][1] == poly[1][1]:  # axis-aligned: the padded box decides
            return True
    inside = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _in_rect(pt, r, pad: float = 0.0) -> bool:
    return r[0] - pad <= pt[0] <= r[2] + pad and r[1] - pad <= pt[1] <= r[3] + pad


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _iou(a, b) -> float:
    o = _overlap(a, b)
    if not o:
        return 0.0
    return o / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - o)


def _quad_rect(q) -> list[float]:
    xs, ys = q[0::2], q[1::2]
    return [min(xs), min(ys), max(xs), max(ys)]


# ---------------------------------------------------------------- truth access


def load(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def truth_lines(truth: dict) -> dict[str, dict]:
    out = {}
    for p in truth["pages"]:
        for ln in p["lines"]:
            out[ln["id"]] = {**ln, "page": p["n"]}
    return out


def _map_point(truth_by_page: dict[int, list[dict]], page: int, pt) -> str | None:
    """The truth line under a point (nearest centre among those containing it; else the nearest within reach)."""
    cands = truth_by_page.get(page, [])
    hits = [ln for ln in cands if _inside(pt, _poly(ln), pad=0.002)]
    if not hits:
        near = [(abs(_center(ln)[1] - pt[1]), ln) for ln in cands if _in_rect(pt, ln["rect"], pad=0.012)]
        hits = [min(near, key=lambda t: t[0])[1]] if near else []
    if not hits:
        return None
    return min(hits, key=lambda ln: (_center(ln)[0] - pt[0]) ** 2 + 4 * (_center(ln)[1] - pt[1]) ** 2)["id"]


# ---------------------------------------------------------------- scoring one paper


def score(plan: dict, truth: dict, layouts: dict[int, dict] | None = None, *, iou: float = 0.9,
          extra_texts: list[str] | tuple = ()) -> dict:
    """Score one SplitPlan (dict or model) against one truth. ``layouts`` maps page number → PageLayout (dict or
    model); without them the region rects decide which question a truth line falls in."""
    plan = _as_dict(plan)
    layouts = {int(k): _as_dict(v) for k, v in (layouts or {}).items()}
    tl = truth_lines(truth)
    by_page: dict[int, list[dict]] = {}
    for ln in tl.values():
        by_page.setdefault(ln["page"], []).append(ln)
    tplan = truth["plan"]
    tq = tplan["questions"]
    pq = plan.get("questions", [])
    mode = "layout" if layouts else "regions"

    # predicted question index → truth line ids it holds as body; and as answer lines
    held: list[set[str]] = [set() for _ in pq]
    held_answers: list[set[str]] = [set() for _ in pq]
    owner_of: dict[str, int] = {}
    if mode == "layout":
        pred_line = {}
        for n, lay in layouts.items():
            for ln in lay.get("lines", []):
                pred_line[ln["id"]] = (n, _quad_rect(ln["quad"]))
        for i, q in enumerate(pq):
            ans = set(q.get("answer_lines") or [])
            for reg in q.get("regions", []):
                for lid in reg.get("lines", []):
                    if lid not in pred_line:
                        continue
                    n, r = pred_line[lid]
                    t = _map_point(by_page, n, ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2))
                    if t is None:
                        continue
                    (held_answers if lid in ans else held)[i].add(t)
        for i, s in enumerate(held):
            for t in s:
                owner_of.setdefault(t, i)
    else:
        for t in tl.values():
            c = _center(t)
            best, best_o = None, 0.0
            for i, q in enumerate(pq):
                for reg in q.get("regions", []):
                    if reg["page"] != t["page"] or not _in_rect(c, reg["rect"], pad=0.002):
                        continue
                    o = _overlap(reg["rect"], t["rect"]) or 1e-9
                    if o > best_o:
                        best, best_o = i, o
            if best is None:
                continue
            if t["role"] == "answer":
                held_answers[best].add(t["id"])
            else:
                held[best].add(t["id"])
                owner_of[t["id"]] = best

    # ---- matching truth ↔ predicted questions
    tsets = [set(lid for r in q["regions"] for lid in r["lines"] if tl[lid]["role"] in BODY) for q in tq]
    pairs = []
    for a, ts in enumerate(tsets):
        for b, ps in enumerate(held):
            inter = len(ts & ps)
            if inter:
                pairs.append((inter / len(ts | ps), a, b))
    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
    match_t: dict[int, int] = {}
    match_p: dict[int, int] = {}
    jacc: dict[int, float] = {}
    for j, a, b in pairs:
        if a in match_t or b in match_p:
            continue
        match_t[a], match_p[b], jacc[a] = b, a, j
    tp = sum(1 for a in match_t if jacc[a] >= iou)
    prec = tp / len(pq) if pq else (1.0 if not tq else 0.0)
    rec = tp / len(tq) if tq else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    good = {a: b for a, b in match_t.items() if jacc[a] >= iou}

    body_total = sum(len(s) for s in tsets)
    body_ok = sum(1 for a, ts in enumerate(tsets) for lid in ts if a in match_t and owner_of.get(lid) == match_t[a])

    # ---- numbers, sections, types, scores
    t_labels = [norm_label(q["label"]) for q in tq]
    p_labels = [norm_label(q.get("label")) for q in pq]
    tsec = {s["ord"]: s for s in tplan["sections"]}
    psec = {s["ord"]: s for s in plan.get("sections", [])}

    def sec_label(secs, ord_):
        return norm(secs[ord_]["label"]) if ord_ is not None and ord_ in secs else None

    sec_ok = qt_ok = sc_ok = 0
    mismatches = []
    for a, b in good.items():
        t, p = tq[a], pq[b]
        ls, lp = sec_label(tsec, t["section"]), sec_label(psec, p.get("section"))
        s_ok = ls == lp or (ls is not None and lp is not None and (ls.startswith(lp) or lp.startswith(ls)))
        q_ok = t["qtype"] == p.get("qtype")
        c_ok = (t["score"] is None and p.get("score") is None) or (
            t["score"] is not None and p.get("score") is not None and abs(float(t["score"]) - float(p["score"])) < 1e-6)
        sec_ok += s_ok
        qt_ok += q_ok
        sc_ok += c_ok
        if not (s_ok and q_ok and c_ok):
            mismatches.append({"label": t["label"], "section": [ls, lp], "qtype": [t["qtype"], p.get("qtype")],
                               "score": [t["score"], p.get("score")]})
    nm = len(good)

    # ---- sub-questions and options
    def parts_of(q):
        text = q.get("text") or ""
        return [(norm_label(pt["label"]), text[pt["c0"]:pt["c1"]]) for pt in q.get("parts") or []]

    def opts_of(q):
        return [(norm_label(o["label"]).upper(), o["text"]) for o in q.get("options") or []]

    t_items = sum(len(q.get("parts") or []) + len(q.get("options") or []) for q in tq)
    p_items = sum(len(q.get("parts") or []) + len(q.get("options") or []) for q in pq)
    items_ok = 0
    for a, b in match_t.items():
        for get in (parts_of, opts_of):
            avail = list(get(pq[b]))
            for lab, txt in get(tq[a]):
                hit = next((k for k, (l2, t2) in enumerate(avail) if l2 == lab and similar(txt, t2) >= 0.8), None)
                if hit is not None:
                    items_ok += 1
                    avail.pop(hit)
    ip = items_ok / p_items if p_items else (1.0 if not t_items else 0.0)
    ir = items_ok / t_items if t_items else 1.0
    split_rate = 2 * ip * ir / (ip + ir) if ip + ir else 0.0

    # ---- figures
    tfig = {f["id"]: {**f, "page": p["n"]} for p in truth["pages"] for f in p["figures"]}
    owner_key = {q["key"]: k for k, q in enumerate(tq)}
    fig_total = sum(1 for f in tfig.values() if f.get("owner"))
    fig_ok = 0
    if mode == "layout":
        pfig = {}
        for n, lay in layouts.items():
            for f in lay.get("figures", []):
                pfig[f["id"]] = (n, f["rect"])
        claimed: dict[str, int] = {}
        for i, q in enumerate(pq):
            for fid in q.get("figures") or []:
                if fid not in pfig:
                    continue
                n, r = pfig[fid]
                best = max((f for f in tfig.values() if f["page"] == n),
                           key=lambda f: _iou(r, f["rect"]) + (1 if _in_rect(_center({"rect": r}), f["box"]) else 0),
                           default=None)
                if best and (_iou(r, best["rect"]) > 0.2 or _in_rect(_center({"rect": r}), best["box"])):
                    claimed.setdefault(best["id"], i)
        for fid, f in tfig.items():
            if f.get("owner") and owner_key[f["owner"]] in match_t and claimed.get(fid) == match_t[owner_key[f["owner"]]]:
                fig_ok += 1
    else:
        for fid, f in tfig.items():
            a = owner_key.get(f.get("owner"))
            if a is None or a not in match_t:
                continue
            p = pq[match_t[a]]
            c = _center(f)
            if p.get("figures") and any(r["page"] == f["page"] and _in_rect(c, r["rect"], pad=0.004)
                                        for r in p.get("regions", [])):
                fig_ok += 1

    # ---- answers
    ans_total = sum(1 for q in tq if q.get("answer"))
    ans_ok = 0
    for a, b in match_t.items():
        ta, pa = tq[a].get("answer"), pq[b].get("answer")
        if ta and pa:
            x, y = norm(ta["text"]), norm(pa.get("text"))
            if similar(x, y) >= 0.6 or (len(y) >= 2 and (x in y or y in x)):
                ans_ok += 1

    # ---- leaks
    leaks = []
    for i, q in enumerate(pq):
        raw = unicodedata.normalize("NFKC", q.get("text") or "")
        nt = norm(raw)
        for m in MARKERS:
            if unicodedata.normalize("NFKC", m) in raw:
                leaks.append({"question": q.get("label"), "why": "marker", "text": m})
        for t in tl.values():
            if t["role"] not in ANSWER_ROLES:
                continue
            n = norm(t["text"])
            first = t["kind"] in ("answer_inline", "answer_head", "qstart", "section")
            if len(n) >= (4 if first else 6) and n in nt:
                leaks.append({"question": q.get("label"), "why": "text", "line": t["id"], "text": t["text"]})
        if mode == "layout":
            for lid in held[i]:
                if tl[lid]["role"] in ANSWER_ROLES:
                    leaks.append({"question": q.get("label"), "why": "line", "line": lid, "text": tl[lid]["text"]})
    seen = set()
    uniq = []
    for lk in leaks:
        k = (lk["question"], lk.get("line") or lk["text"])
        if k not in seen:
            seen.add(k)
            uniq.append(lk)

    # ---- names
    names = truth.get("names") or []
    blob = json.dumps(plan, ensure_ascii=False) + json.dumps(layouts, ensure_ascii=False) + "".join(extra_texts)
    name_leaks = sum(blob.count(n) for n in names)

    pages = plan.get("pages") or []
    review = [p["n"] for p in pages if p.get("confidence", 1.0) < 0.8]
    return {
        "paper": truth["name"], "variant": truth.get("variant", "pdf"), "mode": mode,
        "acceptance": truth.get("acceptance", True),
        "questions": {"truth": len(tq), "pred": len(pq), "matched": tp},
        "boundary_f1": round(f1, 4), "precision": round(prec, 4), "recall": round(rec, 4),
        "line_accuracy": round(body_ok / body_total, 4) if body_total else 1.0,
        "sequence_exact": t_labels == p_labels,
        "sequence": {"truth": [q["label"] for q in tq], "pred": [q.get("label") for q in pq]},
        "section_accuracy": round(sec_ok / nm, 4) if nm else 0.0,
        "qtype_accuracy": round(qt_ok / nm, 4) if nm else 0.0,
        "score_accuracy": round(sc_ok / nm, 4) if nm else 0.0,
        "mismatches": mismatches,
        "split_rate": round(split_rate, 4),
        "figure_accuracy": round(fig_ok / fig_total, 4) if fig_total else None,
        "answer_accuracy": round(ans_ok / ans_total, 4) if ans_total else None,
        "answer_leaks": len(uniq), "leaks": uniq,
        "name_leaks": name_leaks,
        "review_pages": review,
        "_counts": {"tp": tp, "pred": len(pq), "truth": len(tq), "body_ok": body_ok, "body_total": body_total,
                    "seq_ok": int(t_labels == p_labels), "matched": nm, "sec_ok": sec_ok, "qt_ok": qt_ok,
                    "sc_ok": sc_ok, "items_ok": items_ok, "t_items": t_items, "p_items": p_items, "fig_ok": fig_ok,
                    "fig_total": fig_total, "ans_ok": ans_ok, "ans_total": ans_total},
    }


def _as_dict(x):
    if hasattr(x, "model_dump"):
        return x.model_dump(mode="json")
    return x


def score_layout(layout: dict, truth_page: dict) -> dict:
    """Reading order of one PageLayout against the truth page: each layout line is mapped to the truth line under
    its centre; ``order_exact`` when the mapped sequence visits every truth line (running header / footer aside)
    in the truth's order."""
    layout = _as_dict(layout)
    n = truth_page["n"]
    by_page = {n: truth_page["lines"]}
    seq = []
    for ln in layout.get("lines", []):
        r = _quad_rect(ln["quad"])
        t = _map_point(by_page, n, ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2))
        if t and (not seq or seq[-1] != t):
            seq.append(t)
    order = {ln["id"]: k for k, ln in enumerate(truth_page["lines"])}
    want = [ln["id"] for ln in truth_page["lines"] if ln["kind"] != "noise"]
    got = [t for t in seq if t in set(want)]
    inv = sum(1 for a, b in zip(got, got[1:]) if order[a] > order[b])
    return {"page": n, "order_exact": got == want, "missing": [t for t in want if t not in set(got)],
            "inversions": inv, "mapped": len(got), "truth": len(want)}


# ---------------------------------------------------------------- many papers


def aggregate(results: list[dict]) -> dict:
    c: dict[str, float] = {}
    for r in results:
        for k, v in r["_counts"].items():
            c[k] = c.get(k, 0) + v
    prec = c["tp"] / c["pred"] if c.get("pred") else 0.0
    rec = c["tp"] / c["truth"] if c.get("truth") else 0.0
    ip = c["items_ok"] / c["p_items"] if c.get("p_items") else 1.0
    ir = c["items_ok"] / c["t_items"] if c.get("t_items") else 1.0

    def rate(a, b):
        return round(c[a] / c[b], 4) if c.get(b) else None
    return {
        "papers": len(results),
        "boundary_f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0.0,
        "precision": round(prec, 4), "recall": round(rec, 4),
        "line_accuracy": rate("body_ok", "body_total"),
        "sequence_exact": round(c["seq_ok"] / len(results), 4) if results else None,
        "section_accuracy": rate("sec_ok", "matched"), "qtype_accuracy": rate("qt_ok", "matched"),
        "score_accuracy": rate("sc_ok", "matched"),
        "split_rate": round(2 * ip * ir / (ip + ir), 4) if ip + ir else 0.0,
        "figure_accuracy": rate("fig_ok", "fig_total"), "answer_accuracy": rate("ans_ok", "ans_total"),
        "answer_leaks": sum(r["answer_leaks"] for r in results), "name_leaks": sum(r["name_leaks"] for r in results),
    }


def check(summary: dict, variant: str = "pdf") -> list[str]:
    """Failures of an ``aggregate`` (or one ``score``) against the §10.1 thresholds for ``pdf`` or ``scan``."""
    out = []
    for k, want in THRESHOLDS[variant].items():
        got = summary.get(k)
        if isinstance(got, bool):
            got = float(got)
        if k.endswith("leaks"):
            if got != want:
                out.append(f"{k} = {got}, must be {want}")
        elif got is not None and got < want:
            out.append(f"{k} = {got}, needs ≥ {want}")
    return out


# ---------------------------------------------------------------- CLI


def _load_plan(f: Path) -> dict:
    d = load(f)
    return d["plan"] if isinstance(d, dict) and "plan" in d and "format" in d else d  # a truth scores its own plan


def _plans(arg: Path) -> list[tuple[str, dict, dict[int, dict]]]:
    """(name hint, plan, layouts) for a plan file, a paper directory or a directory of plans."""
    if arg.is_file():
        return [(_stem(arg), _load_plan(arg), _layouts(arg.parent / "layout") if arg.name == "split.json" else {})]
    if (arg / "split.json").exists():
        return [(arg.name, load(arg / "split.json"), _layouts(arg / "layout"))]
    out = []
    for f in sorted(arg.glob("*.json")):
        d = _load_plan(f)
        if isinstance(d, dict) and "questions" in d and "paper_id" in d:
            out.append((_stem(f), d, {}))
    for sub in sorted(p for p in arg.iterdir() if p.is_dir() and (p / "split.json").exists()):
        out.append((sub.name, load(sub / "split.json"), _layouts(sub / "layout")))
    return out


def _stem(p: Path) -> str:
    return re.sub(r"\.(split|plan|truth)$", "", p.stem)


def _layouts(d: Path) -> dict[int, dict]:
    if not d.is_dir():
        return {}
    return {int(f.stem): load(f) for f in d.glob("*.json") if f.stem.isdigit()}


def _truth_index(d: Path) -> dict[str, Path]:
    idx = {}
    for f in d.rglob("*.truth.json"):
        idx[f.name[:-len(".truth.json")]] = f
    return idx


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("plans", nargs="+", type=Path, help="SplitPlan file, paper directory or directory of plans")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--truth", type=Path, help="truth file (one plan)")
    g.add_argument("--truth-dir", type=Path, help="directory searched for <name>.truth.json")
    ap.add_argument("--layouts", type=Path, help="directory of <n>.json PageLayouts (one plan)")
    ap.add_argument("--iou", type=float, default=0.9, help="Jaccard for a question boundary to count (default 0.9)")
    ap.add_argument("--check", choices=sorted(THRESHOLDS), help="exit 1 when the summary misses these thresholds")
    ap.add_argument("--json", action="store_true", help="print JSON")
    a = ap.parse_args(argv)
    items = [it for p in a.plans for it in _plans(p)]
    if not items:
        print("no plans found", file=sys.stderr)
        return 2
    idx = _truth_index(a.truth_dir) if a.truth_dir else {}
    results = []
    for hint, plan, layouts in items:
        if a.truth:
            truth = load(a.truth)
        else:
            path = idx.get(hint) or idx.get(plan.get("paper_id", ""))
            if not path:
                print(f"{hint}: no truth found, skipped", file=sys.stderr)
                continue
            truth = load(path)
        if a.layouts:
            layouts = _layouts(a.layouts)
        results.append(score(plan, truth, layouts, iou=a.iou))
    if not results:
        return 2
    summary = aggregate(results)
    if a.json:
        print(json.dumps({"papers": [{k: v for k, v in r.items() if k != "_counts"} for r in results],
                          "summary": summary}, ensure_ascii=False, indent=1))
    else:
        print(f"{'paper':30s} {'mode':7s} {'F1':>6s} {'seq':>4s} {'sec':>5s} {'type':>5s} {'score':>5s} "
              f"{'split':>6s} {'fig':>5s} {'leak':>4s} {'name':>4s}")
        for r in results:
            fig = "-" if r["figure_accuracy"] is None else f"{r['figure_accuracy']:.2f}"
            name = r["paper"] + ("-scan" if r["variant"] == "scan" else "")
            print(f"{name:30s} {r['mode']:7s} {r['boundary_f1']:6.3f} {'yes' if r['sequence_exact'] else 'NO':>4s} "
                  f"{r['section_accuracy']:5.2f} {r['qtype_accuracy']:5.2f} {r['score_accuracy']:5.2f} "
                  f"{r['split_rate']:6.3f} {fig:>5s} {r['answer_leaks']:4d} {r['name_leaks']:4d}")
            for lk in r["leaks"][:5]:
                print(f"    leak in {lk['question']}: {lk['why']} {lk['text']}")
        print("summary " + json.dumps(summary, ensure_ascii=False))
    if a.check:
        fails = check(summary, a.check)
        for f in fails:
            print(f"FAIL {f}", file=sys.stderr)
        return 1 if fails else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
