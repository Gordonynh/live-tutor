"""Where prep gets its exemplar lessons from (docs/V12-ARCH.md §9.3; WP12-2).

``ExemplarSource`` is all retrieval (WP12-4) and the pipeline (WP12-5) see. Two implementations:

* ``FolderExemplars(path)``: a folder of lesson packages (an evaluation pack, a test fixture), indexed in memory on
  first use with the same features and checks as the library index, ``source = pack``. Deterministic: the same
  folder gives the same rows, in ``lesson_id`` order (no clock, no randomness).
* ``LibraryExemplars`` (WP12-3, ``tutor.library.exemplars``) reads the ``exemplars`` table of ``library.db``.

``build_row`` turns one package into an ``ExemplarRow`` (one row of the index, §9.1); WP12-3 calls it for the
library. Rows hold ids, features, numbers and the problem text the block will show; never a learner's data.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from . import eligible
from .features import LessonFeatures, lesson_features, problem_text, without_comments


@dataclass(frozen=True)
class ExemplarRow:
    """One lesson of the exemplar index (``exemplars`` table, §9.1). ``state`` is ``ok`` or ``skip`` (``why`` the reason
    code, ``eligible.REASONS``). ``topics`` are ``(leaf id, weight)``; ``script_sha`` the first 16 hex digits of
    script.bs's sha256 (the lesson cache key records it, §7.1); ``chars`` the script's length without comments."""

    lesson_id: str
    state: str
    why: str | None
    source: str | None
    tier: str | None
    kind: str | None
    kinds: tuple[str, ...]
    ops: tuple[str, ...]
    topics: tuple[tuple[str, float], ...]
    chapters: tuple[str, ...]
    methods: tuple[str, ...]
    qtype: str
    pkey: str
    problem: str
    script_sha: str
    chars: int
    depth: int
    uses: int
    quality: float
    pinned: bool
    toolchain: str
    question_id: int | None = None
    indexed_at: str | None = None  # set by the library index; None in memory

    @property
    def ok(self) -> bool:
        return self.state == "ok"

    @property
    def features(self) -> LessonFeatures:
        return LessonFeatures(kind=self.kind, topics=self.topics, chapters=self.chapters, methods=self.methods,
                              qtype=self.qtype, text=self.problem, tier=self.tier, kinds=self.kinds, ops=self.ops,
                              pkey=self.pkey)

    def as_dict(self) -> dict[str, Any]:
        """Plain JSON-able values (tuples as lists), for the library table."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ExemplarRow":
        d = dict(data)
        for key in ("kinds", "ops", "chapters", "methods"):
            d[key] = tuple(d.get(key) or ())
        d["topics"] = tuple((str(t), float(w)) for t, w in d.get("topics") or ())
        return cls(**d)


@runtime_checkable
class ExemplarSource(Protocol):
    """What prep reads exemplars through (§9.3)."""

    def candidates(self, tier: str | None) -> list[ExemplarRow]:
        """Eligible rows (``state == ok``) of ``tier`` (None: both tiers), in ``lesson_id`` order."""
        ...

    def script(self, lesson_id: str) -> str:
        """The lesson's ``script.bs`` as written. KeyError for a lesson that is not in the index."""
        ...

    def vet(self, lesson_id: str) -> dict[str, bool]:
        """Stanza id → True when no block of the stanza is 未核验 (exact tier: all True). KeyError as ``script``."""
        ...


def script_sha(script: str) -> str:
    return hashlib.sha256(script.encode("utf-8")).hexdigest()[:16]


def build_row(folder: Path | str, *, problem: str | None = None, source: str | None, mark: str | None = None,
              depth: int | None = None, uses: int = 0, question_id: int | None = None, toolchain: Any = None,
              recompile: bool = True, digest: str | None = None, subject: str | None = None,
              added: Iterable[str] = (), removed: Iterable[str] = ()) -> ExemplarRow:
    """Read, describe and check one lesson package. ``problem``: the question bank text (None: the package's own
    material text). The features are computed for skipped lessons too (``exemplars list --skipped`` shows them)."""
    pkg = eligible.read_package(folder)
    text = problem if problem is not None else pkg.material_text
    verdict = eligible.check(pkg, problem=text, source=source, mark=mark, depth=depth, toolchain=toolchain,
                             recompile=recompile, digest=digest)
    feats = lesson_features(text, pkg.script, pkg.card, pkg.scheme, tier=pkg.meta.get("tier") or None,
                            subject=subject, added=added, removed=removed)
    return ExemplarRow(
        lesson_id=pkg.lesson_id, state="ok" if verdict.ok else "skip", why=verdict.why, source=source,
        tier=feats.tier, kind=feats.kind, kinds=feats.kinds, ops=feats.ops, topics=feats.topics,
        chapters=feats.chapters, methods=feats.methods, qtype=feats.qtype, pkey=feats.pkey,
        problem=problem_text(text), script_sha=script_sha(pkg.script) if pkg.script else "",
        chars=len("\n".join(without_comments(pkg.script))), depth=verdict.depth, uses=uses,
        quality=verdict.quality, pinned=mark == "pin", toolchain=verdict.toolchain, question_id=question_id)


def freshen(row: ExemplarRow, digest: str | None = None) -> ExemplarRow:
    """An eligible row indexed under another toolchain than today's is ``skip: stale`` until it is checked again
    (§4: the index re-checks it in the background)."""
    if row.ok and eligible.stale(row.toolchain, digest):
        return replace(row, state="skip", why=eligible.STALE)
    return row


class FolderExemplars:
    """Every lesson package directly under ``path`` (one folder per lesson, the folder name is the lesson id), indexed
    in memory on first use. ``problems``: problem text per lesson id (default: the package's material text);
    ``marks``: the teacher's ``pin`` / ``ban`` per lesson id; ``toolchain``: the compiler for the recompile check
    (default: the real one, without the board lint); ``recompile=False`` skips that check (tests)."""

    source = "pack"

    def __init__(self, path: Path | str, *, problems: Mapping[str, str] | None = None,
                 marks: Mapping[str, str] | None = None, toolchain: Any = None, recompile: bool = True,
                 digest: str | None = None):
        self.path = Path(path)
        self.problems = dict(problems or {})
        self.marks = dict(marks or {})
        self.toolchain = toolchain
        self.recompile = recompile
        self.digest = digest
        self._rows: list[ExemplarRow] | None = None
        self._by_id: dict[str, ExemplarRow] = {}

    def _folders(self) -> list[Path]:
        if not self.path.is_dir():
            return []
        return sorted((p for p in self.path.iterdir() if p.is_dir() and not p.name.startswith(".")),
                      key=lambda p: p.name)

    def rows(self) -> list[ExemplarRow]:
        """Every package, eligible or not, in ``lesson_id`` order."""
        if self._rows is None:
            folders = self._folders()
            metas = {f.name: eligible.read_json(f / "meta.json") for f in folders}
            metas = {k: v for k, v in metas.items() if isinstance(v, dict)}
            uses: dict[str, int] = {}
            for meta in metas.values():
                for pid in eligible.pick_ids(meta):
                    uses[pid] = uses.get(pid, 0) + 1
            depths: dict[str, int] = {}

            def depth(lid: str, seen: frozenset[str] = frozenset()) -> int:
                if lid in depths:
                    return depths[lid]
                meta = metas.get(lid)
                if meta is None or lid in seen:  # unknown, or a cycle: no chain to follow
                    return 0
                got = eligible.depth_of(meta, pinned=self.marks.get(lid) == "pin",
                                        lookup=lambda i: depth(i, seen | {lid}))
                depths[lid] = got
                return got

            digest = self.digest if self.digest is not None else eligible.toolchain_digest()
            self._rows = [build_row(f, problem=self.problems.get(f.name), source=self.source,
                                    mark=self.marks.get(f.name), depth=depth(f.name), uses=uses.get(f.name, 0),
                                    toolchain=self.toolchain, recompile=self.recompile, digest=digest)
                          for f in folders]
            self._by_id = {r.lesson_id: r for r in self._rows}
        return list(self._rows)

    def candidates(self, tier: str | None) -> list[ExemplarRow]:
        return [r for r in self.rows() if r.ok and (tier is None or r.tier == tier)]

    def _folder(self, lesson_id: str) -> Path:
        self.rows()
        if lesson_id not in self._by_id:
            raise KeyError(lesson_id)
        return self.path / lesson_id

    def script(self, lesson_id: str) -> str:
        return eligible.read_package(self._folder(lesson_id)).script

    def vet(self, lesson_id: str) -> dict[str, bool]:
        return eligible.stanza_vet(eligible.read_package(self._folder(lesson_id)).lesson)


__all__ = ["ExemplarRow", "ExemplarSource", "FolderExemplars", "build_row", "freshen", "script_sha"]
