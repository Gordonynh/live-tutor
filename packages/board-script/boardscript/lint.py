"""Pacing check of a compiled lesson (docs/V05-ARCH.md §5.2 step 3; TEACH §7.3 rule 2, §7.5).

The lesson is put on its timeline with the same plan ``bake`` uses (silent, interpolated timing unless TTS
results are given) and every sentence is checked:

* more than ``CUE_MAX`` writing ops (``bake.PEN_KINDS``) on one cue: the board would start several blocks at
  once (error);
* ``OVERLAP_MAX`` or more writing ops in time at once, each in its own time before the pen is shared (error,
  "板书比语速快太多，请拆到下一句");
* a board line (``text``, ``math``, ``swap``, ``tab``) that, with one pen, would still be writing more than
  ``LAG_MS`` after its sentence ends (error, same message);
* a sentence longer than ``LONG_MS`` once baked (warning).

In a model-written lesson the errors go back to the repair loop; ``strict=False`` (hand-written lessons) makes
them warnings. Diagnostics carry the script line of the action (or of the sentence) when the parsed ``Script``
is given; ``script_lines`` builds that map with the compiler's id scheme.

    from boardscript.lint import pacing          # not ``import boardscript.lint``: the package attribute
    diags = pacing(lesson, script)               # ``boardscript.lint`` is the compiler's lint() function
"""

from __future__ import annotations

from typing import Mapping, Sequence

from contracts import Lesson, TtsResult, TtsWord, Utt

from . import bake as _bake
from .errors import Diag
from .nodes import Script

CUE_MAX = 2  # writing ops one cue may start (TEACH §7.3 rule 2)
OVERLAP_MAX = 3  # this many writing ops in time at once is too much board for the speech
LAG_MS = 1500  # a board line still being written this long after its sentence
LONG_MS = 20000  # a sentence longer than this once baked
BOARD_LINES = frozenset({"text", "math", "swap", "tab"})
TAG = "[节奏]"
TOO_FAST = "板书比语速快太多，请拆到下一句"

# verb of an action line -> the op kinds it can compile to (to find the line of an op)
VERB_KINDS = {"jot": {"text"}, "eq": {"math"}, "tab": {"tab"}, "show": {"fig.show"}, "pulse": {"fig.pulse"},
              "mark": {"fig.mark", "mat.mark", "line.mark"}, "meas": {"fig.meas"}, "grid": {"fig.grid"},
              "view": {"fig.view", "mat.view"}, "pic": {"pic"}, "swap": {"swap"}, "wipe": {"wipe"}, "page": {"page"}}


def script_lines(script: Script) -> dict[str, int]:
    """Utterance id → line of its ``>`` line, op id → line of its action, with the compiler's ids: ``b2.u3``,
    ``qa.q1.u1``, ``poll.k1.hint.u1``; op ``<utt id>.<n>``. Ops are matched to action lines in order by verb,
    so an action the compiler dropped (a material mark without anchors) does not shift the rest."""
    out: dict[str, int] = {}

    def says(prefix: str, items) -> None:
        for i, say in enumerate(items, 1):
            out[f"{prefix}.u{i}"] = say.line

    for sec in script.stanzas:
        says(sec.id, sec.says)
    for sec in script.qas:
        says(f"qa.{sec.id}", sec.says)
    for poll in script.polls:
        for group in ("ask", "right", "hint", "reveal"):
            says(f"poll.{poll.id}.{group}", getattr(poll, group))
    return out


def _say_actions(script: Script | None) -> dict[str, list]:
    if script is None:
        return {}
    out: dict[str, list] = {}

    def add(prefix: str, items) -> None:
        for i, say in enumerate(items, 1):
            out[f"{prefix}.u{i}"] = list(say.actions)

    for sec in script.stanzas:
        add(sec.id, sec.says)
    for sec in script.qas:
        add(f"qa.{sec.id}", sec.says)
    for poll in script.polls:
        for group in ("ask", "right", "hint", "reveal"):
            add(f"poll.{poll.id}.{group}", getattr(poll, group))
    return out


def _op_lines(utt: Utt, actions: Sequence, fallback: int) -> dict[str, int]:
    lines, k = {}, 0
    for op in utt.ops:
        j = k
        while j < len(actions) and op.k not in VERB_KINDS.get(actions[j].verb, ()):
            j += 1
        if j < len(actions):
            lines[op.id], k = actions[j].line, j + 1
        else:
            lines[op.id] = fallback
    return lines


def _short(op) -> str:
    if op.k == "text" or (op.k == "swap" and op.runs is not None):
        s = "".join(r.s if r.t == "text" else f"${r.s}$" for r in op.runs)
    elif op.k in ("math", "swap"):
        s = op.tex or ""
    elif op.k.startswith("fig."):
        s = f"{op.k[4:]} {op.fig}." + ",".join(getattr(op, "ents", []) or [getattr(op, "table", "")])
    else:
        s = op.k
    return s if len(s) <= 24 else s[:23] + "…"


def _check_utt(utt: Utt, plan: _bake.UttPlan, busy: int | None, line: int, ops_at: dict[str, int],
               level: str) -> list[Diag]:
    diags: list[Diag] = []
    pen = [(op, p) for op, p in zip(utt.ops, plan.ops) if p.pen]

    # 1. more than CUE_MAX writing ops on one cue
    by_cue: dict[int, list] = {}
    for op, _ in pen:
        by_cue.setdefault(op.at, []).append(op)
    crowded = {at for at, ops in by_cue.items() if len(ops) > CUE_MAX}
    for at, ops in sorted(by_cue.items()):
        if at in crowded:
            third = ops[CUE_MAX]
            diags.append(Diag(ops_at.get(third.id, line), None,
                              f"{TAG} 同一个提示点上有 {len(ops)} 个写字动作（最多 {CUE_MAX} 个："
                              + "、".join(_short(o) for o in ops) + "），板上会同时动起来；请把多出来的挪到后面的提示点或下一句",
                              level))

    # 2. OVERLAP_MAX writing ops in time at once, each in its own time
    events = sorted([(p.t, 1, i) for i, (_, p) in enumerate(pen)] + [(p.t + p.dur, 0, i) for i, (_, p) in enumerate(pen)])
    live: set[int] = set()
    for _, kind, i in events:  # an end at the same ms as a start comes first: touching is not overlapping
        if kind == 0:
            live.discard(i)
            continue
        live.add(i)
        if len(live) >= OVERLAP_MAX:
            ops = [pen[j][0] for j in sorted(live)]
            if len({o.at for o in ops}) == 1 and ops[0].at in crowded:
                continue  # one crowded cue, reported above
            diags.append(Diag(ops_at.get(pen[i][0].id, line), None,
                              f"{TAG} {TOO_FAST}：这句里有 {len(ops)} 块板书同时在写（" + "、".join(_short(o) for o in ops) + "）",
                              level))
            break

    # 3. a board line still being written LAG_MS after the sentence, with one pen
    timed = [op.model_copy(update={"t": p.t, "dur": p.dur}) for op, p in zip(utt.ops, plan.ops)]
    queued = _bake.pen_queue(timed, floors={op.id: p.floor for op, p in zip(utt.ops, plan.ops)}, busy_until=busy)
    worst = max(((op.t + op.dur - plan.total, op) for op in queued if op.k in BOARD_LINES), default=None,
                key=lambda x: x[0])
    if worst is not None and worst[0] > LAG_MS:
        late, op = worst
        diags.append(Diag(ops_at.get(op.id, line), None,
                          f"{TAG} {TOO_FAST}：「{_short(op)}」要到这句话说完 {late / 1000:.1f} 秒后才写得完（最多 {LAG_MS / 1000:.1f} 秒）",
                          level))

    # 4. a long sentence
    if plan.total > LONG_MS:
        diags.append(Diag(line, None, f"{TAG} 这句话烘焙后长 {plan.total / 1000:.1f} 秒（超过 {LONG_MS // 1000} 秒），"
                                      "学生不容易跟上，请拆成几句", "warning"))
    return diags


def pacing(lesson: Lesson, script: Script | None = None, *,
           tts: Mapping[str, TtsResult | Sequence[TtsWord]] | None = None, speed: float = 1.0,
           strict: bool = True) -> list[Diag]:
    """Every pacing problem of a compiled lesson, in line order (see the module doc). ``script``: the parsed
    script the lesson was compiled from, for line numbers (without it every diagnostic is on line 1).
    ``tts``: word timings by utterance id (default: the silent timeline, which is what a script is checked on
    before it is voiced). ``strict=False``: the errors become warnings."""
    tts = tts or {}
    level = "error" if strict else "warning"
    lines = script_lines(script) if script is not None else {}
    acts = _say_actions(script)
    head = script.line if script is not None else 1
    diags: list[Diag] = []
    for _, _, _, utts in _bake.tracks(lesson):
        busy = None
        for utt in utts:
            entry = tts.get(utt.id)
            if isinstance(entry, TtsResult):
                plan = _bake.plan_utt(utt, entry.words, dur=entry.dur or None, figs=lesson.figs, speed=speed)
            else:
                plan = _bake.plan_utt(utt, entry, figs=lesson.figs, speed=speed)
            line = lines.get(utt.id, head)
            diags += _check_utt(utt, plan, busy, line, _op_lines(utt, acts.get(utt.id, []), line), level)
            baked = _bake.bake_utt(utt, entry.words if isinstance(entry, TtsResult) else entry,
                                   dur=(entry.dur or None) if isinstance(entry, TtsResult) else None,
                                   figs=lesson.figs, speed=speed, busy_until=busy)
            end = _bake.pen_end(baked)
            gap = baked.dur + _bake.UTT_GAP
            busy = end - gap if end is not None else (busy - gap if busy is not None else None)
    return sorted(diags, key=lambda d: d.line)

