"""Silent golden lessons for the v0.5 general-tier samples p08 / p09 (docs/V05-ARCH.md §9.1 WP5-H).

Unlike p01–p06 (whose ``lesson.json`` files are written by hand-checked builders and are the exact-tier
baseline, ``golden_check.py``), these are produced by the real toolchain: the hand-written script
``fixtures/scripts/pNN.bs`` is compiled by ``boardscript.compile_detailed`` with the real kernel and vet
layer against the typed-text material of ``fixtures/problems/pNN_*.md``, then baked with no audio
(``timing = interp``). They give the web page and the runtime snapshot tests (acceptance 9) real
general-tier lessons: tier, aim, briefs, vet marks, calc / tab / line1d.

    scripts/py python fixtures/tools/build_golden_v05.py           # write fixtures/golden/p08|p09.lesson.json
    scripts/py python fixtures/tools/build_golden_v05.py --check   # exit 1 when a file is out of date

A change in the compiler, kernel or vet that changes these lessons shows up as ``--check`` failing; look
at the diff, then rebuild (and refresh the vitest snapshots that read them).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "fixtures" / "golden"
SAMPLES = {"p08": "p08_arith_series.md", "p09": "p09_quad_ineq.md"}

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_golden import dump  # noqa: E402  (same pretty JSON as p01–p06)


def problem_text(md: str) -> str:
    keep = [ln for ln in md.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "答案"))]
    return "\n".join(keep)


def build(pid: str) -> dict:
    from boardscript import bake, compile_detailed, parse
    from kernel import Kernel
    from tutor.prep.materials import text_material

    problem = problem_text((ROOT / "fixtures" / "problems" / SAMPLES[pid]).read_text(encoding="utf-8"))
    bundle = text_material(problem)
    src = (ROOT / "fixtures" / "scripts" / f"{pid}.bs").read_text(encoding="utf-8")
    uses = parse(src).uses
    alias = uses[0][0] if uses else "D1"
    out = compile_detailed(src, Kernel(), bundle.index, problem_text=problem, materials={alias: bundle.material})
    lesson = bake(out.lesson)  # a script with errors raised ScriptError above
    return json.loads(lesson.model_dump_json())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="compare with the files instead of writing them")
    args = ap.parse_args()
    stale = 0
    for pid in SAMPLES:
        obj = build(pid)
        text = dump(obj)
        path = GOLDEN / f"{pid}.lesson.json"
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                print(f"out of date: {path.relative_to(ROOT)}")
                stale += 1
            continue
        path.write_text(text, encoding="utf-8")
        marks = [op.get("vet") for s in obj["stanzas"] for u in s["utts"] for op in u["ops"] if op.get("vet")]
        print(f"wrote {path.relative_to(ROOT)}: tier={obj.get('tier')} {len(obj['stanzas'])} stanzas, "
              f"ok={marks.count('ok')} open={marks.count('open')}")
    if args.check and not stale:
        print("p08, p09 golden lessons are up to date")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
