"""Refresh ``fixtures/qa_vectors.json``, the test vectors the two qa matchers share.

    scripts/py python fixtures/tools/build_qa_vectors.py           # rewrite the scores
    scripts/py python fixtures/tools/build_qa_vectors.py --check   # fail if the file is stale

The file is written by hand: ``lessons.<id>`` lists questions with the branch that must answer
them (``_fallback`` for the ones no branch may claim), ``pairs`` pins single question / trigger
scores. This tool only fills in ``threshold`` and every ``score`` (6 decimals) from the Python
matcher, ``tutor.live.brain``, run on ``fixtures/golden/<id>.lesson.json``; the TypeScript mirror
(``apps/web/src/qaMatch.ts``) must reproduce the same branches and scores. It refuses to write
when the Python matcher itself sends a question to another branch than the file says: then fix
the triggers (``fixtures/scripts/*.bs``, then ``build_golden.py``), the matcher, or the vector.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from contracts import Lesson
from tutor.live.brain import THRESHOLD, match_qa, score

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "fixtures" / "qa_vectors.json"


def dump(data: dict) -> str:
    """One vector per line."""
    row = lambda r: json.dumps(r, ensure_ascii=False, separators=(", ", ": "))  # noqa: E731
    out = ["{", f'  "about": {json.dumps(data["about"], ensure_ascii=False)},', f'  "threshold": {data["threshold"]},',
           '  "pairs": [', ",\n".join(f"    {row(r)}" for r in data["pairs"]), "  ],", '  "lessons": {']
    blocks = [f'    "{pid}": [\n' + ",\n".join(f"      {row(r)}" for r in rows) + "\n    ]"
              for pid, rows in data["lessons"].items()]
    return "\n".join(out) + "\n" + ",\n".join(blocks) + "\n  }\n}\n"


def main() -> int:
    old = PATH.read_text(encoding="utf-8")
    data = json.loads(old)
    data["threshold"] = THRESHOLD
    wrong = []
    for pair in data["pairs"]:
        pair["score"] = round(score(pair["q"], pair["t"]), 6)
    for pid, rows in data["lessons"].items():
        lesson = Lesson.model_validate_json((ROOT / "fixtures" / "golden" / f"{pid}.lesson.json").read_text(encoding="utf-8"))
        seen = set()
        for row in rows:
            m = match_qa(lesson, row["q"])
            if m.qa != row["qa"]:
                wrong.append(f"{pid}: {row['q']!r} goes to {m.qa} ({m.score:.3f}), the file says {row['qa']}")
            if row["q"] in seen:
                wrong.append(f"{pid}: {row['q']!r} is listed twice")
            seen.add(row["q"])
            row["score"] = round(m.score, 6)
    if wrong:
        print("\n".join(wrong), file=sys.stderr)
        return 1
    new = dump(data)
    assert json.loads(new) == data
    if "--check" in sys.argv[1:]:
        if new != old:
            print("fixtures/qa_vectors.json is stale: run fixtures/tools/build_qa_vectors.py", file=sys.stderr)
            return 1
        return 0
    PATH.write_text(new, encoding="utf-8")
    for pid, rows in data["lessons"].items():
        miss = sum(r["qa"] == "_fallback" for r in rows)
        print(f"{pid}: {len(rows)} questions, {len(rows) - miss} answered by a branch, {miss} left to _fallback")
    print(f"wrote {PATH.relative_to(ROOT)} (threshold {THRESHOLD}, {len(data['pairs'])} pairs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
