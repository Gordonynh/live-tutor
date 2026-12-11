"""Exact-tier regression: p01–p06 ``lesson.json`` against the v0.4 baseline hashes.

    scripts/py python fixtures/tools/golden_check.py check                 # byte for byte (v0.5)
    scripts/py python fixtures/tools/golden_check.py check --mask-timing   # ignore Op.t / Op.dur (v0.6 on)
    scripts/py python fixtures/tools/golden_check.py generate              # write fixtures/golden/v04.sha256

docs/V05-ARCH.md §2.2 and revision 15: in v0.5 the exact-tier lessons must stay byte-identical to
v0.4; from v0.6 on (new bake rules, §5.2) only ``Op.t`` and ``Op.dur`` may change, so
``--mask-timing`` sets both to 0 in every op before hashing. ``Utt.dur``, ``Utt.times`` and every
other field still count.

Three sources are hashed for every lesson, each under its own view in the baseline file:

``files``     the committed ``fixtures/golden/pNN.lesson.json`` bytes (view ``bytes``; masked: ``masked``).
``build``     the same lessons rebuilt in memory by the fixture builders that baked them
              (``build_golden.py`` for p01–p02, ``build_golden_v02.py`` for p03–p04,
              ``build_golden_v03.py`` for p05–p06), serialised with the builder's own ``dump``.
              Nothing is written. Checked against the same ``bytes`` / ``masked`` hashes as ``files``,
              so a contract change that starts emitting a new default field shows up here even
              before anyone rebakes the files.
``compiled``  the production path without model and voice: ``boardscript.compile(.bs, Kernel(),
              anchors)`` then ``bake`` (silent, interpolated timing), ``model_dump(mode="json")``.
              Hashed as compact JSON (view ``compiled``; masked: ``compiled-masked``). It differs
              from the files in camera, curve samples and quote quads (the builders write reference
              values there), so it has its own hashes; it guards the compiler, bake and kernel code
              that v0.5 packages edit.

``generate`` refuses to run when a builder's output differs from the committed file (the tree is
not the v0.4 state) and refuses to overwrite an existing baseline without ``--force``.

Baseline format: ``<sha256>  <view>/<pid>.lesson.json``, one per line; ``#`` starts a comment.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "fixtures" / "tools"
GOLDEN = ROOT / "fixtures" / "golden"
SCRIPTS = ROOT / "fixtures" / "scripts"
BASELINE = GOLDEN / "v04.sha256"

PIDS = ("p01", "p02", "p03", "p04", "p05", "p06")
MATERIAL = {"p01": "d1", "p02": "d2", "p03": "d3", "p04": "d4", "p05": "d5", "p06": "d6"}
BUILDER = {"p01": "build_golden", "p02": "build_golden", "p03": "build_golden_v02", "p04": "build_golden_v02",
           "p05": "build_golden_v03", "p06": "build_golden_v03"}
SOURCES = ("files", "build", "compiled")
OP_TIMING = ("t", "dur")


# ---------------------------------------------------------------- canonical forms


def canonical(obj: Any) -> bytes:
    """Compact JSON, key order kept (the contract's field order), UTF-8."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def mask_timing(obj: Any) -> Any:
    """A copy with ``t`` and ``dur`` set to 0 in every op (every dict in a list under ``"ops"``,
    at any depth). Nothing else is touched: ``Utt.dur``, ``Utt.times`` and ``Run.t`` stay."""
    out = copy.deepcopy(obj)

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for key, val in o.items():
                if key == "ops" and isinstance(val, list):
                    for op in val:
                        if isinstance(op, dict):
                            for f in OP_TIMING:
                                if f in op:
                                    op[f] = 0
                walk(val)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(out)
    return out


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- sources


def _load(name: str):
    """A fresh copy of a builder module, as if it were run on its own (the builders patch the
    modules they import, e.g. ``build_golden_v02`` adds ``ce`` to ``build_golden.TEX_LAYOUT``)."""
    spec = importlib.util.spec_from_file_location(f"_golden_check_{name}", TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def from_files() -> dict[str, bytes]:
    return {pid: (GOLDEN / f"{pid}.lesson.json").read_bytes() for pid in PIDS}


def from_build() -> dict[str, bytes]:
    """The builders' ``main`` minus the writing: the text each one would write for ``lesson``."""
    out: dict[str, bytes] = {}
    mods: dict[str, Any] = {}
    for pid in PIDS:
        name = BUILDER[pid]
        if name not in mods:
            mods[name] = _load(name)
        mod = mods[name]
        if name == "build_golden":
            mid, _ = mod.PROBLEMS[pid]
            script = mod.read_script(mod.SCRIPTS / f"{pid}.bs")
            kernel = mod.build_kernel(pid, mod.parse_scene(script["fig"]))
            index = json.loads((mod.GOLDEN / f"{mid}.index.json").read_text(encoding="utf-8"))
            text = mod.dump(mod.build_lesson(script, kernel, index))
        else:
            dump: Callable[[Any], str] = mod.v02.dump if name == "build_golden_v03" else mod.dump
            text = dump(mod.build(pid)["lesson"])
        out[pid] = text.encode("utf-8")
    return out


def from_compiled() -> dict[str, bytes]:
    from boardscript import bake, compile
    from contracts import AnchorIndex
    from kernel import Kernel

    out: dict[str, bytes] = {}
    for pid in PIDS:
        source = (SCRIPTS / f"{pid}.bs").read_text(encoding="utf-8")
        anchors = AnchorIndex.model_validate_json((GOLDEN / f"{MATERIAL[pid]}.index.json").read_text(encoding="utf-8"))
        lesson = bake(compile(source, Kernel(), anchors))
        out[pid] = canonical(lesson.model_dump(mode="json"))
    return out


LOADERS: dict[str, Callable[[], dict[str, bytes]]] = {"files": from_files, "build": from_build, "compiled": from_compiled}


def views(source: str, raw: bytes) -> dict[str, str]:
    """``{view: sha256}`` of one lesson from one source."""
    masked = sha(canonical(mask_timing(json.loads(raw))))
    if source == "compiled":
        return {"compiled": sha(raw), "compiled-masked": masked}
    return {"bytes": sha(raw), "masked": masked}


# ---------------------------------------------------------------- baseline file


def read_baseline(path: Path = BASELINE) -> dict[str, str]:
    """``{"<view>/<pid>.lesson.json": sha256}``."""
    table: dict[str, str] = {}
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        digest, _, name = line.partition("  ")
        if len(digest) != 64 or not name:
            raise ValueError(f"{path.name}:{no}: expected '<sha256>  <view>/<pid>.lesson.json'")
        table[name.strip()] = digest
    return table


def generate(path: Path = BASELINE, force: bool = False) -> str:
    if path.exists() and not force:
        raise SystemExit(f"{path.relative_to(ROOT)} exists; the baseline is written once (use --force to replace it)")
    files, built, compiled = from_files(), from_build(), from_compiled()
    stale = [pid for pid in PIDS if built[pid] != files[pid]]
    if stale:
        raise SystemExit("builder output differs from the committed files, refusing to record a baseline: " + ", ".join(stale))
    rows: dict[str, list[str]] = {}
    for source, data in (("files", files), ("compiled", compiled)):
        for pid in PIDS:
            for view, digest in views(source, data[pid]).items():
                rows.setdefault(view, []).append(f"{digest}  {view}/{pid}.lesson.json")
    head = [
        "# v0.4 baseline of the exact-tier lessons (docs/V05-ARCH.md §2.2, revision 15).",
        "# Written by: scripts/py python fixtures/tools/golden_check.py generate",
        "# Checked by: scripts/py python fixtures/tools/golden_check.py check [--mask-timing]",
        "# bytes/            raw bytes of fixtures/golden/pNN.lesson.json (= the builders' output)",
        "# masked/           compact JSON of the same lesson with every Op.t / Op.dur set to 0",
        "# compiled/         compact JSON of bake(compile(.bs, Kernel(), anchors)).model_dump(mode='json')",
        "# compiled-masked/  the same with every Op.t / Op.dur set to 0",
    ]
    text = "\n".join(head + [r for view in ("bytes", "masked", "compiled", "compiled-masked") for r in rows[view]]) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def check(mask: bool = False, sources: tuple[str, ...] = SOURCES, path: Path = BASELINE) -> list[str]:
    """Mismatches as readable lines; empty when everything matches the baseline."""
    want = read_baseline(path)
    problems: list[str] = []
    for source in sources:
        data = LOADERS[source]()
        for pid in PIDS:
            for view, digest in views(source, data[pid]).items():
                if view.endswith("masked") != mask:
                    continue
                key = f"{view}/{pid}.lesson.json"
                if key not in want:
                    problems.append(f"{source}: {key} is missing from {path.name}")
                elif want[key] != digest:
                    problems.append(f"{source}: {pid}.lesson.json differs from the v0.4 baseline ({view})")
    return problems


# ---------------------------------------------------------------- cli


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="record the baseline hashes of the current tree")
    g.add_argument("--out", type=Path, default=BASELINE)
    g.add_argument("--force", action="store_true", help="replace an existing baseline")
    k = sub.add_parser("check", help="compare the current tree with the baseline")
    k.add_argument("--mask-timing", action="store_true", help="ignore Op.t / Op.dur (from v0.6 on)")
    k.add_argument("--source", choices=SOURCES, action="append", help="check only this source (repeatable)")
    k.add_argument("--baseline", type=Path, default=BASELINE)
    args = ap.parse_args(argv)

    if args.cmd == "generate":
        generate(args.out, args.force)
        print(f"wrote {args.out}")
        return 0
    sources = tuple(args.source or SOURCES)
    problems = check(args.mask_timing, sources, args.baseline)
    mode = "content (Op.t / Op.dur masked)" if args.mask_timing else "byte for byte"
    if problems:
        print(f"exact-tier regression, {mode}:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    print(f"p01–p06 match the v0.4 baseline, {mode} ({', '.join(sources)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
