"""``tutor-prep <problem.md | fixture id>``: build a lesson package with ReplayModel.

    scripts/py tutor-prep fixtures/problems/p01_pyramid_dihedral.md
    scripts/py tutor-prep p02 --tts silent

Writes ``data/lessons/<id>/{lesson.json, script.bs, kernel.json, audio/}`` and prints a summary.
Exit code 0 = ready, 1 = failed (e.g. ``model_not_configured``), 2 = bad usage.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from contracts import LessonState

from ..modelport.replay import fixture_id, problem_body
from .config import load_settings
from .pipeline import all_utts, prepare
from .store import LESSON_ID
from .wiring import default_deps


def _problem(arg: str, root: Path) -> tuple[str, str] | None:
    """``(name, text)`` of a problem given as a file path or a fixture id."""
    path = Path(arg)
    name = None
    if not path.is_file():
        found = sorted((root / "fixtures" / "problems").glob(f"{arg}_*.md"))
        base, sep, _ = arg.partition("-")
        if not found and sep and (root / "fixtures" / "scripts" / f"{arg}.bs").is_file():
            # v0.6: a hand-written variant of a fixture (``p03-poll``): the base problem, the variant's script
            found, name = sorted((root / "fixtures" / "problems").glob(f"{base}_*.md")), arg
        if not found:
            return None
        path = found[0]
    return name or fixture_id(path.stem), problem_body(path.read_text(encoding="utf-8"))


def _report(state: LessonState, folder: Path) -> None:
    lesson = state.lesson
    utts = list(all_utts(lesson))
    qas = [qa.id for qa in lesson.qas if not qa.id.startswith("_")]
    print(f"lesson   {lesson.id}  {lesson.title}  → {folder}")
    print(f"stanzas  {len(lesson.stanzas)}（{sum(len(b.utts) for b in lesson.stanzas)} 句）")
    print(f"qa       {len(qas)} 条：{' '.join(qas)}；保留分支：{' '.join(q.id for q in lesson.qas if q.id.startswith('_'))}")
    print(f"audio    {sum(u.audio is not None for u in utts)}/{len(utts)} 句有配音")
    for fig, result in json.loads((folder / "kernel.json").read_text(encoding="utf-8")).items():
        for name, fact in result["facts"].items():
            deg = f"（{fact['deg']['float']:.4g}°）" if fact.get("deg") else ""
            print(f"fact     {fig}.{name} = {fact['exact']}{deg}")
        for name, proof in result["proofs"].items():
            print(f"proof    {fig}.{name} {proof['status']}：{proof['spoken']}")
    for w in lesson.warnings:
        print(f"warning  {w}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tutor-prep", description="Prepare a lesson package: replay a hand-written script when the problem has one, else write it with the lesson_writer model (v0.4; settings page or LT_* environment).")
    ap.add_argument("problem", help="problem file (.md / .txt) or fixture id (p01)")
    ap.add_argument("--id", help="lesson id (default: the fixture id / file name prefix)")
    ap.add_argument("--material", help="id of an ingested material to annotate (default: golden fixture or text)")
    ap.add_argument("--tts", choices=["edge", "silent"], help="default: LT_TTS (edge)")
    ap.add_argument("--data", type=Path, help="data directory (default: LT_DATA_DIR)")
    ap.add_argument("--adapter", default="replay", choices=["replay"], help="kept for compatibility; the model is chosen by the lesson_writer role")
    args = ap.parse_args(argv)

    settings = load_settings(**({"data_dir": args.data.resolve()} if args.data else {}))
    problem = _problem(args.problem, settings.root)
    if problem is None:
        print(f"tutor-prep: no such problem file or fixture id: {args.problem}", file=sys.stderr)
        return 2
    name, text = problem
    lesson_id = args.id or name
    if not LESSON_ID.fullmatch(lesson_id):
        print(f"tutor-prep: bad lesson id {lesson_id!r} (use --id)", file=sys.stderr)
        return 2

    deps = default_deps(settings, args.tts)
    state = asyncio.run(
        prepare(lesson_id, deps, text=text, material_id=args.material, hint=name,
                on_state=lambda s: print(f"status   {s.status}", flush=True))
    )
    if state.status != "ready":
        print(f"reason   {state.reason}\n{state.message}", file=sys.stderr)
        if state.progress and state.progress.detail:  # the diagnostics (masked), which the page shows in debug only
            print(state.progress.detail, file=sys.stderr)
        return 1
    _report(state, settings.lessons_dir / lesson_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
