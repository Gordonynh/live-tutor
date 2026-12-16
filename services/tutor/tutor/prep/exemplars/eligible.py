"""Which lessons may be shown to the writer as an exemplar (docs/V12-ARCH.md §4; WP12-2).

A lesson package is checked once, when it is indexed; the first condition it fails is its reason code (``why``):

==============  ==========================================================================================
``incomplete``   lesson.json, script.bs, meta.json, cache.json present, no job.json, ``complete_lesson``
``not_model``    meta.model is a real model, not replay / scripted / mock / fake
``source``       the lesson of a question-bank question (``bank``) or of an evaluation / fixture pack (``pack``)
``banned``       the teacher did not ban it (``exemplar_marks.mark = ban``)
``fallback``     tier exact or general, no ``fallback_from``, no prep_tail / vet_cut / fig_fallback warning
``old_prompts``  written with fig@v5 and stanza@v6 or later (one-piece pipeline: script@v7 or later)
``vet``          general tier: dual == agree and at most 10 % of the stanzas' blocks 未核验
``depth``        exemplar chain depth ≤ 1 (a pinned lesson counts 0)
``too_long``     the stanza cut (§5) keeps at least two stanzas
``recompile``    the current toolchain compiles script.bs strictly with 0 errors, 0 ``[讲法]``, 0 cross repeats
``stale``        (a stored row) indexed under another ``toolchain_digest`` than today's: re-check it
==============  ==========================================================================================

The cheap checks run first, the compile last. Nothing here opens a learner's data (``learner.db``, ``sessions.db``):
only the lesson package's own files. Logs carry ids, codes and counts, never problem or script text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .features import parse_script

log = logging.getLogger("tutor.prep.exemplars")

INCOMPLETE = "incomplete"
NOT_MODEL = "not_model"
SOURCE = "source"
BANNED = "banned"
FALLBACK = "fallback"
OLD_PROMPTS = "old_prompts"
VET = "vet"
DEPTH = "depth"
TOO_LONG = "too_long"
RECOMPILE = "recompile"
STALE = "stale"
REASONS = (INCOMPLETE, NOT_MODEL, SOURCE, BANNED, FALLBACK, OLD_PROMPTS, VET, DEPTH, TOO_LONG, RECOMPILE, STALE)

REQUIRED = ("lesson.json", "script.bs", "meta.json", "cache.json")
JOB = "job.json"
SOURCES = frozenset({"bank", "pack"})  # §14 decision 2: typed chat problems and uploaded photos are not sources
NOT_MODELS = frozenset({"replay", "scripted", "mock", "fake"})
BAD_WARNINGS = ("prep_tail", "vet_cut", "fig_fallback")
MIN_PROMPTS = {"fig": 5, "stanza": 6, "script": 7}  # 「先写后说」 and later
VET_OPEN_MAX = 0.10
MAX_DEPTH = 1

# §5: the stanza block. The authoritative cut is WP12-4's (``exemplars.cut``); ``kept_stanzas`` here follows the same
# rule so the index can tell a lesson that would never fit.
STANZA_BUDGET = 3000
PROBLEM_CHARS = 200
MIN_STANZAS = 2
ELLIPSIS = "…"


# ---------------------------------------------------------------- the package


@dataclass(frozen=True)
class Package:
    """The files of one lesson package that the checks read (never audio, never anything outside the folder)."""

    lesson_id: str
    folder: Path
    files: frozenset[str]
    meta: dict[str, Any] = field(default_factory=dict)
    script: str = ""
    lesson: Any = None  # contracts.Lesson, None when missing or unreadable
    card: dict[str, Any] | None = None
    scheme: Any = None  # contracts.LessonScheme from scheme.json (WP12-1), None before it exists
    material: Any = None  # prep.materials.MaterialBundle from material.json, None when missing

    @property
    def material_text(self) -> str:
        return getattr(getattr(self.material, "material", None), "text", "") or ""


def read_json(path: Path) -> Any:
    """A JSON file, or None when missing or unreadable."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_package(folder: Path | str) -> Package:
    """Read a lesson folder; never raises (a missing or broken file is just absent)."""
    from contracts import Lesson, LessonScheme, MaterialDetail

    from ..materials import MaterialBundle

    folder = Path(folder)
    files = frozenset(p.name for p in folder.iterdir() if p.is_file()) if folder.is_dir() else frozenset()
    meta = read_json(folder / "meta.json") if "meta.json" in files else None
    script = ""
    if "script.bs" in files:
        try:
            script = (folder / "script.bs").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            script = ""
    lesson = scheme = material = None
    if "lesson.json" in files:
        try:
            lesson = Lesson.model_validate_json((folder / "lesson.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lesson = None
    if "scheme.json" in files:
        try:
            scheme = LessonScheme.model_validate_json((folder / "scheme.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            scheme = None
    if "material.json" in files:
        try:
            d = MaterialDetail.model_validate_json((folder / "material.json").read_text(encoding="utf-8"))
            material = MaterialBundle(d.material, d.index, d.summary)
        except (OSError, ValueError):
            material = None
    card = read_json(folder / "card.json") if "card.json" in files else None
    return Package(lesson_id=folder.name, folder=folder, files=files, meta=meta if isinstance(meta, dict) else {},
                   script=script, lesson=lesson, card=card if isinstance(card, dict) else None, scheme=scheme,
                   material=material)


# ---------------------------------------------------------------- facts of a package


def stanza_vet(lesson: Any) -> dict[str, bool]:
    """Stanza id → True when no block of it carries a 未核验 mark (``vet == "open"``). Exact-tier lessons have no
    marks: every stanza is clean."""
    if lesson is None:
        return {}
    return {st.id: not any(op.vet == "open" for u in st.utts for op in u.ops) for st in lesson.stanzas}


def open_share(lesson: Any) -> float:
    """未核验 blocks ÷ marked blocks over the stanzas (``generate.vet_count``; qa branches not counted)."""
    ok = opened = 0
    for st in getattr(lesson, "stanzas", None) or []:
        for u in st.utts:
            for op in u.ops:
                ok += op.vet == "ok"
                opened += op.vet == "open"
    return opened / (ok + opened) if ok + opened else 0.0


def prompt_versions(meta: Mapping[str, Any]) -> dict[str, int]:
    """``{"fig": 5, "stanza": 6, …}`` from meta.json ``prompts`` (``{"fig": "fig@v5", …}``)."""
    out: dict[str, int] = {}
    prompts = meta.get("prompts")
    if isinstance(prompts, dict):
        for name, pid in prompts.items():
            m = re.fullmatch(r"([a-z]+)@v(\d+)", str(pid))
            if m and m.group(1) == name:
                out[name] = int(m.group(2))
    return out


def quality(meta: Mapping[str, Any]) -> float:
    """§3.3 quality: +0.5 when every step passed at the first answer (no repair call), +0.25 when review ran and
    flagged nothing."""
    calls = meta.get("calls")
    if isinstance(calls, list) and calls:
        first = not any(isinstance(c, dict) and c.get("repair") for c in calls)
    else:
        units = ((meta.get("harness") or {}).get("units") or []) if isinstance(meta.get("harness"), dict) else []
        attempts = meta.get("attempts") if isinstance(meta.get("attempts"), dict) else {}
        first = (not any(isinstance(u, dict) and u.get("repairs") for u in units)
                 and all(attempts.get(k, 1) <= 1 for k in ("fig", "scheme", "script")))
    review = (meta.get("harness") or {}).get("review") if isinstance(meta.get("harness"), dict) else None
    clean = isinstance(review, dict) and bool(review.get("asked")) and not review.get("flagged")
    return 0.5 * first + 0.25 * clean


def depth_of(meta: Mapping[str, Any], *, pinned: bool = False, lookup: Callable[[str], int] | None = None) -> int:
    """§4 exemplar chain depth: 0 for a lesson written without exemplars or pinned by the teacher; else the depth meta.json
    recorded (``exemplars.depth``, the lesson's own depth = 1 + the deepest exemplar it used, WP12-5), or, when not
    recorded, 1 + the deepest of its picks (``lookup``, unknown ones 0)."""
    if pinned:
        return 0
    rec = meta.get("exemplars")
    if not isinstance(rec, dict) or rec.get("state") != "used":
        return 0
    if isinstance(rec.get("depth"), int):
        return int(rec["depth"])
    return 1 + max((lookup(i) if lookup else 0 for i in pick_ids(meta)), default=0)


def pick_ids(meta: Mapping[str, Any]) -> list[str]:
    """Ids of the exemplars a lesson used (meta.json ``exemplars.picks``, every step), in order, without duplicates."""
    rec = meta.get("exemplars")
    picks = rec.get("picks") if isinstance(rec, dict) else None
    out: list[str] = []
    if isinstance(picks, dict):
        for step in ("fig", "outline", "stanza"):
            for p in picks.get(step) or []:
                pid = p.get("id") if isinstance(p, dict) else None
                if isinstance(pid, str) and pid not in out:
                    out.append(pid)
    return out


def cut_problem(problem: str) -> str:
    text = (problem or "").strip()
    return text if len(text) <= PROBLEM_CHARS else text[:PROBLEM_CHARS] + ELLIPSIS


def kept_stanzas(script: str, problem: str, vet: Mapping[str, bool] | None = None, budget: int = STANZA_BUDGET) -> int:
    """How many stanzas the §5 stanza cut keeps: problem (≤ 200 characters) + header and fig blocks, then the stanzas in
    order, whole, skipping those with a 未核验 block or a prompt marker, until the next one does not fit."""
    from ..prompts import MARKERS

    parsed = parse_script(script)
    used = len(cut_problem(problem)) + len(parsed.front)
    kept = 0
    for sec in parsed.sections:
        if sec.kind != "stanza" or (vet or {}).get(sec.id) is False or any(m in sec.text for m in MARKERS.values()):
            continue
        if used + 2 + len(sec.text) > budget:
            break
        used += 2 + len(sec.text)
        kept += 1
    return kept


# ---------------------------------------------------------------- the toolchain digest


def toolchain_roots() -> tuple[Path, ...]:
    """What decides whether a script still compiles clean: the compiler, the kernel and the ``[讲法]`` checks."""
    from ..config import repo_root

    root = repo_root()
    return (root / "packages" / "board-script" / "boardscript", root / "services" / "kernel" / "kernel",
            root / "services" / "tutor" / "tutor" / "prep" / "teaching.py")


def _files(root: Path) -> list[Path]:
    if root.is_file():
        return [root]
    return sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                  and p.suffix not in (".pyc", ".pyo") and not p.name.startswith("."))


@lru_cache(maxsize=8)
def _digest(roots: tuple[Path, ...]) -> str:
    h = hashlib.sha256()
    for root in roots:
        base = root.parent
        for path in _files(root):
            h.update(path.relative_to(base).as_posix().encode())
            h.update(b"\0")
            h.update(path.read_bytes())
            h.update(b"\0")
    return h.hexdigest()[:16]


def toolchain_digest(roots: tuple[Path, ...] | None = None) -> str:
    """sha256 (first 16 hex digits) of the board-script compiler, the kernel and ``prep/teaching.py`` source files
    (paths and bytes, ``__pycache__`` left out). Kept per process: restart to see edited sources."""
    return _digest(tuple(roots) if roots is not None else toolchain_roots())


def stale(recorded: str | None, current: str | None = None) -> bool:
    """A row checked under another toolchain than today's must be checked again before it is used."""
    return recorded != (current if current is not None else toolchain_digest())


@lru_cache(maxsize=1)
def default_toolchain() -> Any:
    """The real compiler and kernel, without the board lint (Node): the lesson already passed it when it was written,
    and an index must not depend on whether Node is installed."""
    from ..toolchain import load_toolchain

    return load_toolchain(memo=True, lint=False)


def recompile_problems(pkg: Package, toolchain: Any = None) -> int:
    """Number of problems the current toolchain finds in ``script.bs``: a strict compile's errors, ``[讲法]``
    diagnostics and cross-stanza repeats (0 = clean). A package without its material, or whose script uses more than
    one material, counts as one problem (it cannot be compiled the way it was written)."""
    from ..scheme import kinds_of
    from ..teaching import check_teaching, cross_repeats, utt_lines
    from ..toolchain import ScriptError

    aliases = (parse_script(pkg.script).head.get("use") or "").split()
    if pkg.material is None or len(aliases) != 1:
        return 1
    tc = toolchain if toolchain is not None else default_toolchain()
    try:
        compiled = tc.compile(pkg.script, {aliases[0]: pkg.material}, problem_text=pkg.material_text, strict=True)
    except ScriptError as e:
        return max(len(e.diagnostics), 1)
    except Exception:  # noqa: BLE001 - an index never crashes on a package
        log.info("exemplars: %s did not compile", pkg.lesson_id)
        return 1
    scheme = pkg.scheme
    order = [(p.id, p.kind, p.brief) for p in scheme.parts] if scheme is not None else None
    kinds = kinds_of(scheme)
    try:
        found = len(check_teaching(pkg.script, compiled.lesson, kinds, order))
        found += len(cross_repeats(compiled.lesson, utt_lines(pkg.script, compiled.lesson), kinds))
    except Exception:  # noqa: BLE001
        log.info("exemplars: %s teaching check failed", pkg.lesson_id)
        return 1
    return found


# ---------------------------------------------------------------- the checks (None = passes, else the reason code)


def check_complete(pkg: Package, source: str | None = None) -> str | None:
    """``cache.json`` is written by the prep runner only: a pack kept by ``eval_run --keep`` never has one (it prepares
    through ``prepare`` directly), so a ``pack`` needs the other files only (V12-EXP: R0's packs were all
    ``incomplete``). A ``bank`` lesson still needs it — that is what says the runner finished it."""
    from ..pipeline import complete_lesson

    required = [n for n in REQUIRED if not (source == "pack" and n == "cache.json")]
    if any(name not in pkg.files for name in required) or JOB in pkg.files or pkg.lesson is None or not pkg.script:
        return INCOMPLETE
    return None if complete_lesson(pkg.lesson) else INCOMPLETE


def check_model(meta: Mapping[str, Any]) -> str | None:
    label = meta.get("model")
    if not isinstance(label, str) or not label.strip():
        return NOT_MODEL
    words = set(re.split(r"[:+\s/]+", label.lower()))
    return NOT_MODEL if words & NOT_MODELS else None


def check_source(source: str | None) -> str | None:
    return None if source in SOURCES else SOURCE


def check_mark(mark: str | None) -> str | None:
    return BANNED if mark == "ban" else None


def check_tier(pkg: Package) -> str | None:
    tier = pkg.meta.get("tier") or getattr(pkg.lesson, "tier", None)
    if tier not in ("exact", "general") or pkg.meta.get("fallback_from"):
        return FALLBACK
    warnings = list(getattr(pkg.lesson, "warnings", None) or [])
    return FALLBACK if any(str(w).startswith(BAD_WARNINGS) for w in warnings) else None


def check_prompts(meta: Mapping[str, Any]) -> str | None:
    v = prompt_versions(meta)
    if "fig" in v and v["fig"] < MIN_PROMPTS["fig"]:
        return OLD_PROMPTS
    if "stanza" in v:
        return None if v["stanza"] >= MIN_PROMPTS["stanza"] and "fig" in v else OLD_PROMPTS
    if "script" in v:
        return None if v["script"] >= MIN_PROMPTS["script"] else OLD_PROMPTS
    return OLD_PROMPTS


def check_vet(pkg: Package) -> str | None:
    tier = pkg.meta.get("tier") or getattr(pkg.lesson, "tier", None)
    if tier != "general":
        return None
    if pkg.meta.get("dual") != "agree":
        return VET
    return VET if open_share(pkg.lesson) > VET_OPEN_MAX + 1e-9 else None


def check_depth(depth: int) -> str | None:
    return DEPTH if depth > MAX_DEPTH else None


def check_fit(pkg: Package, problem: str) -> str | None:
    return TOO_LONG if kept_stanzas(pkg.script, problem, stanza_vet(pkg.lesson)) < MIN_STANZAS else None


def check_recompile(pkg: Package, toolchain: Any = None) -> str | None:
    if recompile_problems(pkg, toolchain):
        return RECOMPILE
    cross = (pkg.meta.get("teaching") or {}).get("cross_repeat") if isinstance(pkg.meta.get("teaching"), dict) else 0
    return RECOMPILE if cross else None


@dataclass(frozen=True)
class Verdict:
    """The outcome of ``check``: ``why`` is None for an eligible lesson, else the first reason code it failed."""

    why: str | None
    depth: int = 0
    quality: float = 0.0
    toolchain: str = ""

    @property
    def ok(self) -> bool:
        return self.why is None


def check(pkg: Package, *, problem: str, source: str | None, mark: str | None = None, depth: int | None = None,
          toolchain: Any = None, recompile: bool = True, digest: str | None = None) -> Verdict:
    """All §4 conditions in order, cheapest first. ``problem``: the problem text the exemplar block will show (bank
    question / evaluation case); ``source``: ``bank`` / ``pack`` / anything else; ``mark``: the teacher's ``pin`` / ``ban``;
    ``depth``: computed by the caller over the whole index (default: ``depth_of`` with unknown picks 0);
    ``recompile=False`` skips the compile (a caller that knows it passed under today's ``digest``)."""
    meta = pkg.meta
    d = depth if depth is not None else depth_of(meta, pinned=mark == "pin")
    digest = digest if digest is not None else toolchain_digest()
    why = (check_complete(pkg, source) or check_model(meta) or check_source(source) or check_mark(mark) or check_tier(pkg)
           or check_prompts(meta) or check_vet(pkg) or check_depth(d) or check_fit(pkg, problem)
           or (check_recompile(pkg, toolchain) if recompile else None))
    if why:
        log.info("exemplars: %s skipped (%s)", pkg.lesson_id, why)
    return Verdict(why=why, depth=d, quality=quality(meta), toolchain=digest)


__all__ = ["BANNED", "DEPTH", "FALLBACK", "INCOMPLETE", "MAX_DEPTH", "MIN_STANZAS", "NOT_MODEL", "OLD_PROMPTS",
           "PROBLEM_CHARS", "REASONS", "RECOMPILE", "SOURCE", "SOURCES", "STALE", "STANZA_BUDGET", "TOO_LONG", "VET",
           "VET_OPEN_MAX", "Package", "Verdict", "check", "check_complete", "check_depth", "check_fit", "check_mark",
           "check_model", "check_prompts", "check_recompile", "check_source", "check_tier", "check_vet", "cut_problem",
           "default_toolchain", "depth_of", "kept_stanzas", "open_share", "pick_ids", "prompt_versions", "quality",
           "read_json", "read_package", "recompile_problems", "stale", "stanza_vet", "toolchain_digest", "toolchain_roots"]
