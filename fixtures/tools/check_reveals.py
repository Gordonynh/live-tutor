"""Check a baked lesson: nothing is shown before it is said, and the figure never turns a face
the lecture points at away from the viewer.

    scripts/py python fixtures/tools/check_reveals.py data/lessons/p01      # a prepared package (real TTS timings)
    scripts/py python fixtures/tools/check_reveals.py fixtures/golden/p02.lesson.json

For a package the kernel values come from its ``kernel.json``; for a bare lesson file from
``fixtures/golden/<lesson id>.kernel.json``. Exit code 1 when something is shown more than
``EARLY_MS`` before its word, or a turn hides a key face. ``packages/board-script/tests/
test_fixture_timing.py`` runs the same functions on the silent and on a word-timed timeline.

What counts as "shown": a ``meas`` label appears at the start of its op; a jotted line and a
formula are written left to right in proportion to their glyphs, so a value at the end of a line
starts to appear when the glyphs before it are done. v0.2: a table cell revealed by ``grid`` and
the coefficient / oxidation-state labels of a reaction appear at the start of their op.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from boardscript.bake import glyphs
from contracts import Lesson, Run, Utt

ROOT = Path(__file__).resolve().parents[2]
EARLY_MS = 300  # how long before its word a result may start to appear
LATE_MS = 800  # … and how long after the word has begun


def spoken_at(utt: Utt, k: int) -> int:
    """Start of the word (timed span) that holds character ``k`` of ``say``."""
    return next((t0 for c0, c1, t0, _ in utt.times if c0 <= k < c1), utt.dur)


def reveal_of(op, latex: str) -> int | None:
    """When the value ``latex`` starts to appear in ``op``; None when the op does not show it."""
    if op.k == "fig.meas":
        return op.t if op.tex == latex else None
    if op.k == "math":
        if not op.tex.endswith(latex):
            return None
        before = glyphs([Run(t="math", s=op.tex[: -len(latex)])]) if op.tex != latex else 0
        return op.t + round(op.dur * before / glyphs([Run(t="math", s=op.tex)]))
    if op.k == "text":
        for i, run in enumerate(op.runs):
            if run.t != "math":
                continue
            # the whole run, or its right-hand side: the compiler joins `$x_1=${=G.x1}` into one run
            lhs = run.s[: -len(latex)] if run.s.endswith(latex) and run.s != latex else ""
            if run.s == latex or lhs.endswith("="):
                lead = [*op.runs[:i], *([Run(t="math", s=lhs)] if lhs else [])]
                return op.t + round(op.dur * (glyphs(lead) if lead else 0) / glyphs(op.runs))
    return None


def fig_values(lesson: Lesson, op, seen: set) -> list[str]:
    """LaTeX of the kernel values a figure op puts on the board at its start (v0.2): the cells a
    ``fig.grid`` reveals for the first time (``seen`` remembers them), and the coefficient and
    oxidation-state labels of a ``fig.show`` on a reaction."""
    fig = lesson.figs.get(getattr(op, "fig", ""))
    if fig is None:
        return []
    if op.k == "fig.grid":
        rows = fig.tables[op.table].rows
        new = [(r, c) for r, c in op.cells if c > 0 and (op.fig, op.table, r, c) not in seen]
        seen.update((op.fig, op.table, r, c) for r, c in new)
        return [run.s for r, c in new for run in rows[r].cells[c] if run.t == "math"]
    if op.k != "fig.show" or fig.kind != "chem":
        return []
    out = []
    for ent in op.ents:
        head, _, args = ent.rstrip(")").partition("(")
        if ent == "coefs" or head == "coef":
            out += [str(t.coef) for t in fig.terms if t.coef != 1 and (ent == "coefs" or t.id == args)]
        elif head == "ox":
            el, _, sid = args.partition(",")
            out += [p.ox for t in fig.terms if not sid or t.id == sid for p in t.parts if p.el == el and p.ox is not None]
    return out


def value_reveals(lesson: Lesson, facts: dict) -> list[tuple[str, str, int, int]]:
    """(op id, spoken value, reveal start, start of the spoken value) for every op that shows a
    kernel value its own sentence also says. ``facts``: name -> Fact as JSON."""
    forms = []
    for fact in facts.values():
        if fact.get("kind") in ("species", "element", "individual"):  # names of things (chem, mol3d, pedigree), not results
            continue
        forms.append((fact["latex"], fact["spoken"]))
        if fact.get("deg"):
            forms.append((fact["deg"]["latex"], fact["deg"]["spoken"]))

    def said(utt: Utt, op, spoken: str) -> int:
        k = utt.say.find(spoken, op.at)  # said at or after the cue …
        return k if k >= 0 else utt.say.find(spoken)  # … or earlier in the sentence

    out = []
    main_seen: set = set()
    main_known: set[str] = set()  # values an earlier sentence has put on the board
    for sec in [*lesson.stanzas, *lesson.qas]:
        main = sec in lesson.stanzas  # an answer is an overlay on the finished lesson
        seen, known = (main_seen, main_known) if main else (set(main_seen), set(main_known))
        for utt in sec.utts:
            fresh: set[str] = set()
            for op in utt.ops:
                for latex, spoken in forms:
                    shown = reveal_of(op, latex)
                    if shown is None:
                        continue
                    fresh.add(latex)
                    k = said(utt, op, spoken)
                    if k >= 0:
                        out.append((op.id, spoken, shown, spoken_at(utt, k)))
                    break
                # a figure value is checked where it first comes up: a table that repeats a number
                # from an earlier sentence is not revealing it
                for latex in dict.fromkeys(fig_values(lesson, op, seen)):
                    fresh.add(latex)
                    if latex in known:
                        continue
                    found = [(k, spoken) for k, spoken in ((utt.say.find(spoken, op.at), spoken) for form, spoken in forms if form == latex) if k >= 0]
                    if found:
                        k, spoken = min(found)
                        out.append((op.id, spoken, op.t, spoken_at(utt, k)))
            known |= fresh
    return out


def toward_viewer(v, yaw: float, pitch: float) -> float:
    """docs/handoff/WP0.md §4: positive for the outward normal of a face turned to the viewer."""
    a, t = math.radians(yaw), math.radians(pitch)
    return -(v[0] * math.sin(a) + v[1] * math.cos(a)) * math.cos(t) + v[2] * math.sin(t)


def front_faces(fig, yaw: float, pitch: float) -> set[frozenset[str]]:
    out = set()
    for face in fig.faces:
        a, b, c = (fig.pts[p] for p in face[:3])
        u, w = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        if toward_viewer(n, yaw, pitch) > 1e-9:
            out.add(frozenset(face))
    return out


def turns_away(lesson: Lesson) -> list[tuple[str, str, float]]:
    """(op id, face, yaw) wherever a ``view`` turns a face away that the lecture has pointed at
    (``pulse F.face(…)`` on a face of the solid) and that the default camera shows from the front."""
    out = []
    for name, fig in lesson.figs.items():
        if fig.kind != "solid3d":  # only solids have faces and a camera
            continue
        yaw, pitch = fig.camera.yaw, fig.camera.pitch
        solid = {frozenset(f) for f in fig.faces}
        key: set[frozenset[str]] = set()
        for stanza in lesson.stanzas:
            for utt in stanza.utts:
                for op in utt.ops:
                    if op.k == "fig.pulse" and op.fig == name:
                        named = {frozenset(e[5:-1].split(",")) for e in op.ents if e.startswith("face(")}
                        key |= named & solid & front_faces(fig, fig.camera.yaw, fig.camera.pitch)
                    if op.k != "fig.view" or op.fig != name:
                        continue
                    y1 = (op.yaw if op.yaw is not None else yaw) + (op.spin or 0)
                    p1 = op.pitch if op.pitch is not None else pitch
                    for i in range(1, 41):  # the turn is eased but monotonic: sample the path
                        y, p = yaw + (y1 - yaw) * i / 40, pitch + (p1 - pitch) * i / 40
                        out += [(op.id, "".join(sorted(f)), y) for f in key - front_faces(fig, y, p)]
                    yaw, pitch = y1, p1
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(argv[0])
    if path.is_dir():
        lesson = Lesson.model_validate_json((path / "lesson.json").read_text(encoding="utf-8"))
        results = json.loads((path / "kernel.json").read_text(encoding="utf-8"))
    else:
        lesson = Lesson.model_validate_json(path.read_text(encoding="utf-8"))
        result = json.loads((ROOT / "fixtures" / "golden" / f"{lesson.id}.kernel.json").read_text(encoding="utf-8"))
        results = {result["name"]: result}
    facts = {f"{fig}.{name}": fact for fig, result in results.items() for name, fact in result["facts"].items()}
    utts = [u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts]
    print(f"{lesson.id}: {len(utts)} sentences, timing {sorted({u.timing for u in utts})}")
    bad = 0
    for op, spoken, shown, said in value_reveals(lesson, facts):
        verdict = "EARLY" if shown < said - EARLY_MS else "late" if shown > said + LATE_MS else "ok"
        bad += verdict == "EARLY"
        print(f"  {verdict:5s} {op:14s} shown {shown:6d}  said {said:6d}  ({shown - said:+5d} ms)  {spoken}")
    for utt in utts:
        for op in utt.ops:
            if op.k in ("text", "math") and op.t + op.dur > utt.dur + 350:
                bad += 1
                print(f"  LONG  {op.id}: ends {op.t + op.dur - utt.dur} ms after its sentence")
    for op, face, yaw in turns_away(lesson)[:1]:
        bad += 1
        print(f"  AWAY  {op}: face {face} is turned away at yaw {yaw:.0f}")
    print("FAILED" if bad else "ok")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
