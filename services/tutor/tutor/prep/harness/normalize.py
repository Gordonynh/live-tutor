"""Deterministic fixes of a stanza or qa draft before it is checked (docs/PREP-HARNESS.md §11 item 15): rule-1 slips a
single request makes because it cannot see the whole lesson, fixed in code where the intent is unambiguous, so they
cost no repair round. Nothing here changes what is said, a number, or what a block shows:

* ``tag_renamed``: a new block whose ``#tag`` is already taken (tags are unique in the lesson, wiped and paged-away ones
  too; in a qa part, a tag a stanza or an earlier branch defined) gets a fresh name, and the ``mark`` / ``swap`` /
  ``wipe`` lines after it in the same unit (qa: the same branch) follow it. A qa tag gets the ``qa_`` prefix.
* ``wipe_dropped``: ``wipe #t`` of a block already gone (wiped, or on an earlier page) is a no-op; the line goes.
* ``cue_added``: an action ``@n`` whose sentence has no ``@n`` (and every cue of the sentence is lower) gets the cue at
  the end of the sentence (the action fires when the sentence ends; the spoken text is unchanged).
* ``cue_inserted`` (2026-12-13): the same with a higher cue in the sentence: ``@n`` goes right before the lowest cue
  above it, so the action fires together with that one, still after the actions before it.
* ``slot_fig``: ``{=W.x}`` naming a figure that does not exist, or one without ``x``, while exactly one figure has
  ``x`` (a fact for ``=``, a proof for ``?``), names that figure (the same value).
* ``qa_reserved``: ``qa _fallback`` / ``qa _filler`` written with trigger phrases lose them; a missing ``qa _fallback``
  / ``qa _filler`` is added with the temporary text every streamed lesson starts with.
* ``qa_eq_jot`` (2026-12-13, §11 item 20): ``@n eq [#t] [chain=…] := F`` in a qa branch (qa allows no ``eq``; the
  general tier's ``{{mode}}`` tells the stanzas to hang an eq on the sentence that says a number, and the qa request
  followed it) is the same formula written the qa way, ``@n jot derive [#t] := $F$``. Not when ``F`` continues the
  line before (``= …``), already has ``$`` or holds a slot (``{=…}`` / ``{?…}``): those stay and go to the repair.
* ``mark_pulse`` (§11 item 28): ``@n mark W.x [style]`` on a figure entity (``mark N.t ring`` for the angle of a net) is
  not a mark: on a figure ``mark`` takes only a relation (``W.rt(…)`` / ``ang`` / ``eq`` / ``par``), and the draft
  meant to stress that entity, which is ``pulse W.x``. Only for a figure of the lesson and a bare entity name (no
  parentheses, no quote); a material anchor (``D1.q1.L1``) is left alone.

Returns the text and the counts (``meta.json`` ``harness.normalized``); never logs any of the text.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

from ..reading import FALLBACK, FILLER
from .stanza import board_state

_ACT = re.compile(r"^(\s*@(\d+)\s+)([A-Za-z_]+)\b(.*)$")
_SAY = re.compile(r"^\s*(>|\+|-|=)\s")
_CUE = re.compile(r"@(\d+)")
_TAG = re.compile(r"#([A-Za-z_][A-Za-z0-9_]*)")
_SLOT = re.compile(r"\{([=?])([A-Za-z_]\w*)\.([A-Za-z_]\w*)")
_POLL = re.compile(r"^poll\s")
_QA = re.compile(r"^qa\s+(\S+)(.*)$")
_MARK_ENTITY = re.compile(r"^\s*([A-Za-z_]\w*)\.([A-Za-z_][\w']*)(?:\s+[a-z]+)?\s*$")  # `` N.t`` / `` N.t ring``
_DEFS = ("jot", "eq", "tab")
_REFS = ("mark", "swap", "wipe")


def _fresh(base: str, taken: set[str]) -> str:
    k = 2
    while f"{base}_{k}" in taken:
        k += 1
    return f"{base}_{k}"


def _def_tag(verb: str, rest: str) -> str | None:
    head = rest.partition(":=")[0]
    m = _TAG.search(head)
    return m.group(1) if verb in _DEFS and m else None


def _sub_tag(line: str, old: str, new: str, *, head_only: bool) -> str:
    head, sep, tail = line.partition(":=") if head_only else (line, "", "")
    return re.sub(rf"#{re.escape(old)}\b", f"#{new}", head) + sep + tail


class _Walk:
    """One pass over the lines of a unit (or of the qa part), keeping the board as the compiler would see it."""

    def __init__(self, used: Iterable[str], live: Iterable[str], figs: dict[str, tuple[set[str], set[str]]] | None,
                 qa: bool) -> None:
        self.used, self.live, self.figs, self.qa = set(used), set(live), figs or {}, qa
        self.n: Counter[str] = Counter()

    def run(self, lines: list[str]) -> list[str]:
        defined_later = [set() for _ in lines]
        seen: set[str] = set()
        for i in range(len(lines) - 1, -1, -1):  # tags a line further down defines (a wipe before them is not dead)
            defined_later[i] = set(seen)
            if (m := _ACT.match(lines[i])) and (t := _def_tag(m.group(3), m.group(4))):
                seen.add(t)
        out: list[str] = []
        say: int | None = None  # index in ``out`` of the sentence the next action lines belong to
        renames: dict[str, str] = {}
        in_poll = False
        for i, line in enumerate(lines):
            line = self._slots(line)
            s = line.strip()
            if self.qa and (m := _QA.match(s)):
                renames, say = {}, None  # a qa branch only uses its own blocks
                line = self._reserved(m.group(1), m.group(2), line)
            elif _POLL.match(s):
                in_poll, say = True, None
            elif s.startswith("stanza "):
                in_poll, say = False, None
            if _SAY.match(line):
                say = len(out)
                out.append(line)
                continue
            m = _ACT.match(line)
            if m is None:
                out.append(line)
                continue
            cue, verb, rest = int(m.group(2)), m.group(3), m.group(4)
            if self.qa and verb == "eq" and (jot := _eq_as_jot(rest)) is not None:
                line, verb, rest = f"{m.group(1)}jot{jot}", "jot", jot
                self.n["qa_eq_jot"] += 1
            if verb == "mark" and (me := _MARK_ENTITY.match(rest)) and me.group(1) in self.figs:
                line, rest = f"{m.group(1)}pulse {me.group(1)}.{me.group(2)}", f" {me.group(1)}.{me.group(2)}"
                verb = "pulse"
                self.n["mark_pulse"] += 1
            if (tag := _def_tag(verb, rest)) is not None:
                if tag in self.used:
                    taken = self.used | defined_later[i]
                    base = f"qa_{tag}" if self.qa and not tag.startswith("qa_") else tag
                    new = base if base not in taken else _fresh(base, taken)
                    line = _sub_tag(line, tag, new, head_only=True)
                    renames[tag] = new
                    self.n["tag_renamed"] += 1
                    tag = new
                else:
                    renames.pop(tag, None)
                self.used.add(tag)
                if not in_poll and not self.qa:
                    self.live.add(tag)
            elif verb in _REFS and (t := _TAG.match(rest.strip())):
                tag = t.group(1)
                if tag in renames:
                    line = _sub_tag(line, tag, renames[tag], head_only=verb == "swap")
                    tag = renames[tag]
                if verb == "wipe" and not in_poll and not self.qa:
                    if tag in self.used and tag not in self.live and tag not in defined_later[i]:
                        self.n["wipe_dropped"] += 1
                        continue
                    self.live.discard(tag)
            elif verb == "page" and not in_poll and not self.qa:
                self.live.clear()
            if cue and say is not None:
                have = {int(c) for c in _CUE.findall(out[say])}
                if cue not in have and cue > max(have, default=0):
                    out[say] = out[say].rstrip() + f"@{cue}"
                    self.n["cue_added"] += 1
                elif cue not in have:  # a later cue is there: the action fires with it (just before it)
                    nxt = min(c for c in have if c > cue)
                    out[say] = re.sub(rf"@{nxt}(?!\d)", f"@{cue}@{nxt}", out[say], count=1)
                    self.n["cue_inserted"] += 1
            out.append(line)
        return out

    def _slots(self, line: str) -> str:
        if not self.figs:
            return line

        def fix(m: re.Match[str]) -> str:
            kind, fig, name = m.groups()
            k = 0 if kind == "=" else 1
            if fig in self.figs and name in self.figs[fig][k]:
                return m.group(0)
            hits = [f for f, names in self.figs.items() if name in names[k]]
            if len(hits) != 1:
                return m.group(0)
            self.n["slot_fig"] += 1
            return f"{{{kind}{hits[0]}.{name}"

        return _SLOT.sub(fix, line)

    def _reserved(self, qid: str, rest: str, line: str) -> str:
        if qid in ("_fallback", "_filler") and rest.strip():
            self.n["qa_reserved"] += 1
            return f"qa {qid}"
        return line


def _eq_as_jot(rest: str) -> str | None:
    """`` [#t] [chain=…] := F`` of an eq → `` derive [#t] := $F$``, or None when it cannot be written as one jot."""
    head, sep, formula = rest.partition(":=")
    formula = formula.strip()
    if not sep or not formula or formula.startswith("=") or "$" in formula or re.search(r"\{[=?]", formula):
        return None
    words = head.split()
    if any(not (w.startswith("#") or w.startswith("chain=")) for w in words):
        return None
    tags = [w for w in words if w.startswith("#")]
    if len(tags) > 1:
        return None
    return f" derive{(' ' + tags[0]) if tags else ''} := ${formula}$"


def figs_of(results: dict | None) -> dict[str, tuple[set[str], set[str]]]:
    """Figure name → (fact names, proof names) of the kernel results."""
    return {name: (set(r.facts), set(r.proofs)) for name, r in (results or {}).items()}


def unit(text: str, accepted: list[str], figs: dict[str, tuple[set[str], set[str]]] | None = None) -> tuple[str, Counter]:
    """A stanza draft (with its polls) after the accepted units."""
    b = board_state(accepted)
    w = _Walk(b.used, b.live, figs, qa=False)
    out = "\n".join(w.run(text.splitlines()))
    return (out if w.n else text), w.n


def qa(text: str, accepted: list[str], figs: dict[str, tuple[set[str], set[str]]] | None = None) -> tuple[str, Counter]:
    """The qa part, after all the stanzas (whose tags it must not reuse)."""
    w = _Walk(board_state(accepted).used, (), figs, qa=True)
    lines = w.run(text.splitlines())
    ids = {m.group(1) for ln in lines if (m := _QA.match(ln.strip()))}
    for qid, say in (("_fallback", FALLBACK), ("_filler", FILLER)):
        if qid not in ids:
            lines += ["", f"qa {qid}", f"> {say}"]
            w.n["qa_reserved"] += 1
    out = "\n".join(lines).strip() + "\n"
    return (out if w.n else text), w.n


__all__ = ["figs_of", "qa", "unit"]
