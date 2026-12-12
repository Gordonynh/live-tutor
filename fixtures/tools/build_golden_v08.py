"""Silent golden lesson for the v0.8 plane-geometry sample p10 (docs/V05-ARCH.md §9.4 WP8-D).

The same pattern as ``build_golden_v05.py`` (p08 / p09): the hand-written script ``fixtures/scripts/p10.bs`` is
compiled by ``boardscript.compile_detailed`` with the real kernel against the typed-text material of
``fixtures/problems/p10_*.md``, then baked with no audio (``timing = interp``). p10 is an exact-tier lesson with a
``plane2d`` figure: foot of an altitude, two midpoints, a circumcircle, a right-angle mark, an equal-length and a
parallel mark. The web page and the runtime snapshot tests read it.

Integration (lead) adds ``s08``, a test sample that is not a demo lesson (``fixtures/v08/s08.bs``): a plot2d figure with
a parameter slider (``param``, WP8-E) and one generated picture (``pic gen``, WP8-G), compiled with pictures switched
on and the picture then marked ``failed`` (timeout), as ``prep/pictures.py`` leaves it after its 15 s budget. The
browser tests use it (slider switching sends no request; the failed card).

    scripts/py python fixtures/tools/build_golden_v08.py           # write fixtures/golden/p10.lesson.json, s08.lesson.json
    scripts/py python fixtures/tools/build_golden_v08.py --check   # exit 1 when the file is out of date

The figure is laid out by ``kernel/plane.py`` (WP8-C). Until that module is built the kernel answers "not built
yet" and this tool says so and writes nothing (exit 2).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "fixtures" / "golden"
SAMPLES = {"p10": "p10_triangle_altitude.md", "s08": "s08.md"}
# where each sample's script and problem live (default: fixtures/scripts, fixtures/problems)
PLACE = {"s08": ROOT / "fixtures" / "v08"}

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_golden import dump  # noqa: E402  (same pretty JSON as p01–p06)
from build_golden_v05 import problem_text  # noqa: E402,F401  (same problem text: no headings, no answer line)


def build(pid: str) -> dict:
    from boardscript import bake, compile_detailed, parse
    from kernel import Kernel
    from tutor.prep.materials import text_material

    problems = PLACE.get(pid, ROOT / "fixtures" / "problems")
    scripts = PLACE.get(pid, ROOT / "fixtures" / "scripts")
    problem = problem_text((problems / SAMPLES[pid]).read_text(encoding="utf-8"))
    bundle = text_material(problem)
    src = (scripts / f"{pid}.bs").read_text(encoding="utf-8")
    uses = parse(src).uses
    alias = uses[0][0] if uses else "D1"
    pics = pid in PLACE  # the test sample keeps its `pic gen` line (pictures switched on)
    out = compile_detailed(src, Kernel(), bundle.index, problem_text=problem, materials={alias: bundle.material},
                           pic_gen=pics)
    lesson = bake(out.lesson)  # a script with errors raised ScriptError above
    if pics:
        from tutor.prep.pictures import apply_states, gen_ops

        failed = {op.gen.n: op.gen.model_copy(update={"state": "failed", "img": None})  # type: ignore[union-attr]
                  for op in gen_ops(lesson)}
        lesson = apply_states(lesson, failed)
    return json.loads(lesson.model_dump_json())


def main() -> int:
    from boardscript import ScriptError

    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="compare with the file instead of writing it")
    args = ap.parse_args()
    stale = 0
    for pid in SAMPLES:
        try:
            obj = build(pid)
        except ScriptError as e:
            if any("not built yet" in d.msg for d in e.diags):
                print(f"{pid}: the plane2d kernel (kernel/plane.py, WP8-C) is not built yet; nothing written")
                return 2
            raise
        text = dump(obj)
        path = GOLDEN / f"{pid}.lesson.json"
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                print(f"out of date: {path.relative_to(ROOT)}")
                stale += 1
            continue
        path.write_text(text, encoding="utf-8")
        fig = obj["figs"].get("P")
        if fig is None:
            print(f"wrote {path.relative_to(ROOT)}: {len(obj['stanzas'])} stanzas")
            continue
        print(f"wrote {path.relative_to(ROOT)}: {len(obj['stanzas'])} stanzas, figure {fig['w']} x {fig['h']} px, "
              f"scale {fig['scale']}, {len(fig['pts'])} points, {len(fig['items'])} items")
    if args.check and not stale:
        print(f"{', '.join(SAMPLES)} golden lessons are up to date")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
