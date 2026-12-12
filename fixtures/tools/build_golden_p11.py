"""Silent golden lesson for the v0.8 physics sample p11 (docs/V05-ARCH.md §9.4 WP8-H: units and dimensions).

Same recipe as ``build_golden_v05.py`` (p08 / p09): the hand-written script ``fixtures/scripts/p11.bs`` is compiled
by ``boardscript.compile_detailed`` with the real kernel (calc with units) and vet layer (dimension check) against
the typed-text material of ``fixtures/problems/p11_vertical_throw.md``, then baked with no audio.

    scripts/py python fixtures/tools/build_golden_p11.py           # write fixtures/golden/p11.lesson.json
    scripts/py python fixtures/tools/build_golden_p11.py --check   # exit 1 when the file is out of date

Kept apart from ``build_golden_v05.py`` so the v0.8 packages do not edit one shared file; the lead may fold the
sample into its ``SAMPLES`` table at integration.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "fixtures" / "golden"
SAMPLES = {"p11": "p11_vertical_throw.md"}

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_golden import dump  # noqa: E402  (same pretty JSON as p01–p06)
from build_golden_v05 import problem_text  # noqa: E402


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
    ap.add_argument("--check", action="store_true", help="compare with the file instead of writing it")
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
        print("p11 golden lesson is up to date")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
