"""Refresh ``fixtures/qa_vectors.json``, the test vectors the two qa matchers share.

    scripts/py python fixtures/tools/build_qa_vectors.py           # rewrite the scores
    scripts/py python fixtures/tools/build_qa_vectors.py --check   # fail if a file is stale

The file is written by hand: ``lessons.<id>`` lists questions with the branch that must answer
them (``_fallback`` for the ones no branch may claim), ``pairs`` pins single question / trigger
scores. This tool only fills in ``threshold``, every ``score`` (6 decimals) and every ``via``
(which rule selected the branch: trigger / notion / part, empty for the fallback) from the
Python matcher, ``tutor.live.brain``, run on ``fixtures/golden/<id>.lesson.json``; the TypeScript
mirror (``apps/web/src/qaMatch.ts``) must reproduce the same branches, scores and rules. It
refuses to write when the Python matcher itself sends a question to another branch than the file
says: then fix the triggers (``fixtures/scripts/*.bs``, then ``build_golden.py``), the matcher, or
the vector.

It also writes two files the TypeScript mirror needs:

* ``apps/web/src/qaNames.ts``: the kernel's Chinese names of elements and substances
  (``services/kernel/kernel/chem_names.py``, and the extra molecules of ``mol_data.py``), which the
  lexicon of a chem or mol3d lesson is built from;
* ``fixtures/qa_parity.json``: what the Python matcher answers to every question of the held-out
  set ``fixtures/qa_heldout.json`` (branch, score, rule). Nothing is expected of these answers
  except that the mirror gives the same ones; the held-out set itself is never written.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from contracts import Lesson
from kernel.chem_names import ELEMENT_ZH, SOLUTION_ZH, SPECIES_ZH
from kernel.mol_data import MOL_ZH
from tutor.live.brain import THRESHOLD, match_qa, score

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "fixtures" / "qa_vectors.json"
HELDOUT = ROOT / "fixtures" / "qa_heldout.json"
PARITY = ROOT / "fixtures" / "qa_parity.json"
NAMES = ROOT / "apps" / "web" / "src" / "qaNames.ts"


def dump(data: dict) -> str:
    """One vector per line."""
    row = lambda r: json.dumps(r, ensure_ascii=False, separators=(", ", ": "))  # noqa: E731
    out = ["{", f'  "about": {json.dumps(data["about"], ensure_ascii=False)},', f'  "threshold": {data["threshold"]},',
           '  "pairs": [', ",\n".join(f"    {row(r)}" for r in data["pairs"]), "  ],", '  "lessons": {']
    blocks = [f'    "{pid}": [\n' + ",\n".join(f"      {row(r)}" for r in rows) + "\n    ]"
              for pid, rows in data["lessons"].items()]
    return "\n".join(out) + "\n" + ",\n".join(blocks) + "\n  }\n}\n"


def names_ts() -> str:
    def table(name: str, data: dict[str, str]) -> str:
        rows, line = [], "  "
        for k, v in data.items():
            item = f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}, "
            if len(line) + len(item) > 118:
                rows.append(line.rstrip())
                line = "  "
            line += item
        rows.append(line.rstrip())
        return f"export const {name}: Record<string, string> = {{\n" + "\n".join(rows) + "\n};\n"

    return ("// Written by fixtures/tools/build_qa_vectors.py from services/kernel/kernel/chem_names.py and mol_data.py. Do not\n"
            "// edit: change the kernel's tables and run the tool. qaMatch.ts builds the lexicon of a chem or mol3d lesson from it.\n\n"
            "/** element symbol -> Chinese name */\n" + table("ELEMENT_ZH", ELEMENT_ZH)
            + "\n/** formula as the kernel spells it -> Chinese name of the substance or ion */\n" + table("SPECIES_ZH", SPECIES_ZH)
            + "\n/** formula -> name of its solution (a 浓 / 稀 tag goes in front) */\n" + table("SOLUTION_ZH", SOLUTION_ZH)
            + "\n/** molecules and ions of the structure chapter that SPECIES_ZH does not have */\n" + table("MOL_ZH", MOL_ZH))


STRIPPED = 3  # triggers kept per branch in the "stripped" lessons of the parity file


def stripped(lesson: Lesson) -> Lesson:
    """The lesson with only the first few triggers of each branch: most questions then miss their
    trigger, so the notion stage decides."""
    cut = lesson.model_copy(deep=True)
    for qa in cut.qas:
        qa.triggers = qa.triggers[:STRIPPED]
    return cut


def parity(lessons: dict[str, Lesson], vectors: dict[str, list[dict]]) -> str:
    held = json.loads(HELDOUT.read_text(encoding="utf-8"))
    out = {"about": "What tutor.live.brain answers; apps/web/src/qaMatch.ts must answer the same (branch, score, rule). `heldout`: "
                    "every question of fixtures/qa_heldout.json on the golden lessons. `stripped`: every question of "
                    "fixtures/qa_vectors.json on the same lessons with only the first `keep` triggers of each branch left, which "
                    "sends most of them through the notion stage. Written by fixtures/tools/build_qa_vectors.py; these are "
                    "not expectations.",
           "keep": STRIPPED, "heldout": {}, "stripped": {}}

    def answers(lesson: Lesson, questions: list[str]) -> list[dict]:
        rows = []
        for q in questions:
            m = match_qa(lesson, q)
            rows.append({"q": q, "qa": m.qa, "score": round(m.score, 6), "via": m.via})
        return rows

    for pid, rows in held["lessons"].items():
        out["heldout"][pid] = answers(lessons[pid], [r["q"] for r in rows])
    for pid, rows in vectors.items():
        out["stripped"][pid] = answers(stripped(lessons[pid]), [r["q"] for r in rows])
    row = lambda r: json.dumps(r, ensure_ascii=False, separators=(", ", ": "))  # noqa: E731

    def block(name: str) -> str:
        parts = [f'    "{pid}": [\n' + ",\n".join(f"      {row(r)}" for r in rows) + "\n    ]" for pid, rows in out[name].items()]
        return f'  "{name}": {{\n' + ",\n".join(parts) + "\n  }"

    text = (f'{{\n  "about": {json.dumps(out["about"], ensure_ascii=False)},\n  "keep": {STRIPPED},\n'
            + block("heldout") + ",\n" + block("stripped") + "\n}\n")
    assert json.loads(text) == out
    return text


def main() -> int:
    old = PATH.read_text(encoding="utf-8")
    data = json.loads(old)
    data["threshold"] = THRESHOLD
    wrong = []
    lessons: dict[str, Lesson] = {}
    for pair in data["pairs"]:
        pair["score"] = round(score(pair["q"], pair["t"]), 6)
    for pid, rows in data["lessons"].items():
        lesson = Lesson.model_validate_json((ROOT / "fixtures" / "golden" / f"{pid}.lesson.json").read_text(encoding="utf-8"))
        lessons[pid] = lesson
        seen = set()
        for row in rows:
            m = match_qa(lesson, row["q"])
            if m.qa != row["qa"]:
                wrong.append(f"{pid}: {row['q']!r} goes to {m.qa} ({m.score:.3f}), the file says {row['qa']}")
            if row["q"] in seen:
                wrong.append(f"{pid}: {row['q']!r} is listed twice")
            seen.add(row["q"])
            row["score"] = round(m.score, 6)
            row["via"] = m.via
    if wrong:
        print("\n".join(wrong), file=sys.stderr)
        return 1
    new = dump(data)
    assert json.loads(new) == data
    files = [(PATH, new), (NAMES, names_ts()), (PARITY, parity(lessons, data["lessons"]))]
    if "--check" in sys.argv[1:]:
        stale = [path for path, text in files if not path.exists() or path.read_text(encoding="utf-8") != text]
        for path in stale:
            print(f"{path.relative_to(ROOT)} is stale: run fixtures/tools/build_qa_vectors.py", file=sys.stderr)
        return 1 if stale else 0
    for path, text in files:
        path.write_text(text, encoding="utf-8")
    for pid, rows in data["lessons"].items():
        miss = sum(r["qa"] == "_fallback" for r in rows)
        via = {v: sum(r["via"] == v for r in rows) for v in ("trigger", "notion", "part")}
        print(f"{pid}: {len(rows)} questions, {len(rows) - miss} answered by a branch "
              f"({via['trigger']} by a trigger, {via['notion']} by notions, {via['part']} by the part), {miss} left to _fallback")
    print(f"wrote {PATH.relative_to(ROOT)} (threshold {THRESHOLD}, {len(data['pairs'])} pairs), "
          f"{NAMES.relative_to(ROOT)}, {PARITY.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
