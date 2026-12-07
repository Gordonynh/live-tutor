"""Measure the qa matcher on ``fixtures/qa_heldout.json`` (it measures, it never rewrites anything).

    scripts/py python fixtures/tools/qa_heldout_report.py              # the matcher in the tree
    scripts/py python fixtures/tools/qa_heldout_report.py -v           # also list every miss
    scripts/py python fixtures/tools/qa_heldout_report.py --set confirm   # the second, smaller set
    scripts/py python fixtures/tools/qa_heldout_report.py --brain old_brain.py   # another matcher file

The held-out questions were written before their author read the trigger phrases; ``ok`` lists
the branches whose answer addresses the question, an empty list means ``_fallback`` is right.
Per lesson and in total it prints

* hit: answerable questions that reached one of their ``ok`` branches on the first try;
* fallback: answerable questions that got ``_fallback`` (a miss, but nothing false was said);
* wrong: questions (answerable or not) that were sent to a branch that does not answer them;
* held: unanswerable questions that correctly got ``_fallback``.

``--strict`` leaves out the questions that are literally a trigger phrase of the lesson or a row of
``fixtures/qa_vectors.json`` (those were tuned on), so the rate is over unseen wordings only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from contracts import Lesson

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "fixtures" / "qa_heldout.json"


def load_brain(path: str | None):
    if path is None:
        from tutor.live import brain
        return brain
    spec = importlib.util.spec_from_file_location("brain_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def measure(brain, strict: bool = False, which: str = "lessons") -> dict[str, dict]:
    data = json.loads(PATH.read_text(encoding="utf-8"))
    vectors = json.loads((ROOT / "fixtures" / "qa_vectors.json").read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for pid, rows in data[which].items():
        lesson = Lesson.model_validate_json((ROOT / "fixtures" / "golden" / f"{pid}.lesson.json").read_text(encoding="utf-8"))
        seen = {brain.normalize(t) for qa in lesson.qas for t in qa.triggers}
        seen |= {brain.normalize(r["q"]) for r in vectors["lessons"].get(pid, [])}
        res = {"n": 0, "answerable": 0, "hit": 0, "fallback": 0, "wrong": 0, "held": 0, "rows": []}
        for row in rows:
            if strict and brain.normalize(row["q"]) in seen:
                continue
            m = brain.match_qa(lesson, row["q"])
            ok = row["ok"]
            if m.qa in ok:
                kind = "hit"
            elif m.qa == "_fallback":
                kind = "fallback" if ok else "held"
            else:
                kind = "wrong"
            res["n"] += 1
            res["answerable"] += bool(ok)
            res[kind] += 1
            res["rows"].append((kind, row["q"], m.qa, m.score, ok))
        out[pid] = res
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", help="path of another brain.py to measure")
    ap.add_argument("--strict", action="store_true", help="leave out questions that are a trigger or a shared vector")
    ap.add_argument("--set", default="lessons", choices=("lessons", "confirm"), help="which question set (default: the 40 per lesson)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    res = measure(load_brain(args.brain), args.strict, args.set)
    total = {k: sum(r[k] for r in res.values()) for k in ("n", "answerable", "hit", "fallback", "wrong", "held")}
    for pid, r in [*res.items(), ("all", total)]:
        print(f"{pid}: {r['n']} questions, {r['answerable']} answerable | hit {r['hit']} ({r['hit'] / max(1, r['answerable']):.0%})"
              f" | fallback {r['fallback']} | wrong {r['wrong']} ({r['wrong'] / max(1, r['n']):.1%}) | held {r['held']}")
    if args.verbose:
        for pid, r in res.items():
            for kind, q, qa, s, ok in r["rows"]:
                if kind in ("fallback", "wrong"):
                    print(f"  {pid} {kind:8} {q}  -> {qa} ({s:.3f}), ok: {' '.join(ok) or '_fallback'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
