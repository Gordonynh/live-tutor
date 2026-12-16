"""The requests of step D (one stanza per call; E, the qa branches, in ``qa.py``), docs/PREP-HARNESS.md §3, §4.2.

Order, stable first, so provider prompt caching (``ChatRequest.cache_prefix = 1``: system and the first user message are
marked) hits across the calls of one lesson:

1. ``system``: ``stanza@v8`` rendered (rules, cheat sheet, example): the same for every lesson of a tier and kind; the
   qa call (``qa@v6``, §11 item 32) sends it too;
2. first user message, ``shared_prefix``: problem block, model layer, kernel facts, entities, scheme. Built once per
   lesson by one function, no counters or times in it, so every stanza call (first drafts, repairs, fresh drafts) and
   the qa call send it byte for byte (qa's own instructions are its second user message);
3. second user message (``stanza_task``): what this call is for (this part of the scheme, the stanza before it, what is
   on the board and which tag names are taken, the poll to write and its id, the answers of the later polls, the asks
   not yet written); a repair adds the draft and the diagnostics after it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from contracts import KernelResult, LessonScheme, SchemePart

from ...live.board import entity_list, facts_table
from ...modelport import ModelRequest, Msg
from ..causes import repair_causes
from ..generate import finish
from ..prompts import prompt

STANZA_MAX_TOKENS = 8_000  # one stanza ≈ 1.5 K characters; thinking counts against the cap (doc: 6 K; docs §11 item 6)
EFFORT = "medium"
BOARD_LINES = 30  # formulas of the earlier stanzas shown in <on_board> (the latest ones)
BOARD_LINE_MAX = 90
_BLOCK = re.compile(r"^@\d+\s+(jot|eq|tab)\b(.*?):=(.*)$")
_TAG = re.compile(r"#([A-Za-z_][A-Za-z0-9_]*)")
_SWAP = re.compile(r"^@\d+\s+swap\s+#([A-Za-z_]\w*)\s*:=(.*)$")
_POLL = re.compile(r"^poll\s+(\S+)")
_FIG = re.compile(r"^fig\s+([A-Za-z_]\w*)\b")
_ASK = re.compile(r"^\s+ask\s+([A-Za-z_]\w*)\s*=")
_SLOT = re.compile(r"\{[=?]([A-Za-z_]\w*)\.([A-Za-z_]\w*)")
_WIPE = re.compile(r"^@\d+\s+wipe\s+#([A-Za-z_]\w*)")
_PAGE = re.compile(r"^@\d+\s+page\b")
_STANZA = re.compile(r"^(stanza)\s+(\S+)")


def shared_prefix(head: str, fig_src: str, tier: str, results: dict[str, KernelResult], scheme: LessonScheme,
                  extra: str = "", exemplars: str = "") -> str:
    """Part 2 of every D / E request of one lesson (the legacy script request's user turn without its last line).
    ``exemplars``: the rendered ``<exemplars>`` block (docs/V12-ARCH.md §6.3), first, then a blank line; "" leaves the
    prefix byte for byte as it was (§8). ``HarnessRun._request`` and ``_unit_key`` pass the same string."""
    plan = json.dumps(scheme.model_dump(mode="json"), ensure_ascii=False, indent=1)
    return (f"{exemplars}\n\n" if exemplars else "") + (f"{head}\n\n<model_layer>\n{finish(fig_src, tier, None).strip()}\n</model_layer>\n\n"
            f"<kernel_facts>\n{facts_table(results)}\n</kernel_facts>\n\n<entities>\n{entity_list(results)}\n</entities>\n\n"
            f"<scheme>\n{plan}\n</scheme>{extra}")


@dataclass
class Board:
    """The board after the accepted units, read from their own lines (deterministic)."""

    live: dict[str, tuple[str, str]] = field(default_factory=dict)  # tag → (jot | eq | tab, content): still usable
    used: list[str] = field(default_factory=list)  # every tag defined so far, wiped or paged away too (unique per lesson)
    written: list[tuple[str, str]] = field(default_factory=list)  # (stanza id, content) of every jot / eq / tab line
    polls: list[str] = field(default_factory=list)  # poll ids so far


def board_state(units: list[str]) -> Board:
    b = Board()
    for unit in units:
        sid = (m.group(2) if (m := _STANZA.match(unit)) else "?")
        in_poll = False
        for line in unit.splitlines():
            line = line.strip()
            if m := _POLL.match(line):
                in_poll = True
                b.polls.append(m.group(1))
                continue
            if m := _BLOCK.match(line):
                tag = (t.group(1) if (t := _TAG.search(m.group(2))) else None)
                if tag is not None and tag not in b.used:
                    b.used.append(tag)
                if in_poll:  # a poll's blocks show only when it is asked: not on the board for later stanzas
                    continue
                b.written.append((sid, m.group(3).strip()))
                if tag is not None:
                    b.live[tag] = (m.group(1), m.group(3).strip())
            elif in_poll:
                continue
            elif _PAGE.match(line):
                b.live.clear()
            elif m := _WIPE.match(line):
                b.live.pop(m.group(1), None)
            elif (m := _SWAP.match(line)) and m.group(1) in b.live:
                b.live[m.group(1)] = (b.live[m.group(1)][0], m.group(2).strip())
    return b


def _cut(text: str, n: int = BOARD_LINE_MAX) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"


def board(units: list[str]) -> str:
    """``<on_board>``: the tagged blocks still on the board (with what they say), the formulas written so far, and the
    tag names already taken (a tag is unique in the whole lesson, wiped and paged-away ones too: compiler rule)."""
    b = board_state(units)
    out = ["板上还在、可以 mark / swap / wipe 的带标签块：",
           *([f"#{t}（{kind}）{_cut(text)}" for t, (kind, text) in b.live.items()] or ["（没有）"])]
    if b.written:
        shown = b.written[-BOARD_LINES:]
        out += ["前面各段写上板的内容（讲稿里说的数要出自题目原文、槽位或板上核验过的式子）：",
                *([f"……（更早的 {len(b.written) - len(shown)} 条略）"] if len(b.written) > len(shown) else []),
                *(f"{sid}: {_cut(text)}" for sid, text in shown)]
    out.append("已经用过的标签名（全课唯一，新块不能再用，擦掉的、换页前的也算）：" + (" ".join(f"#{t}" for t in b.used) or "（没有）"))
    return "\n".join(out)


def next_poll_id(units: list[str]) -> str:
    """The id the next poll takes: poll ids are unique in the lesson (``poll 的 id「k1」重复`` is a parse error)."""
    used = board_state(units).polls
    nums = [int(m.group(1)) for pid in used if (m := re.fullmatch(r"k(\d+)", pid))]
    return f"k{max(nums, default=len(used)) + 1}"


def asks_of(fig_src: str) -> list[str]:
    """``W.an`` for every ``ask`` of the model layer that nothing else in its fig block uses (a check, a let / func, a
    later ask): those count as used only when the script writes their slot (rule 6, checked on the whole lesson)."""
    out: list[str] = []
    blocks: list[tuple[str, list[str]]] = []
    for line in fig_src.splitlines():
        if m := _FIG.match(line):
            blocks.append((m.group(1), []))
        elif blocks and line[:1].isspace():
            blocks[-1][1].append(line)
    for fig, lines in blocks:
        for i, line in enumerate(lines):
            m = _ASK.match(line)
            if m is None:
                continue
            others = "\n".join(lines[:i] + lines[i + 1:])
            if not re.search(rf"\b{re.escape(m.group(1))}\b", others):
                out.append(f"{fig}.{m.group(1)}")
    return out


def referenced(units: list[str]) -> set[str]:
    """``W.an`` of every slot the units write (``{=W.an}``, ``{=F.phi:deg}``, ``{?F.c1}``, ``expect={=W.x}``)."""
    return {f"{m.group(1)}.{m.group(2)}" for u in units for m in _SLOT.finditer(u)}


def _value(results: dict[str, KernelResult] | None, slot: str) -> str:
    fig, _, name = slot.partition(".")
    fact = (results or {}).get(fig).facts.get(name) if fig in (results or {}) else None
    return f"（值 ${fact.latex}$，读作「{fact.spoken}」）" if fact is not None and getattr(fact, "latex", None) else ""


def stanza_task(part: SchemePart, prev: str | None, units: list[str], *, fresh: bool = False,
                scheme: LessonScheme | None = None, results: dict[str, KernelResult] | None = None,
                asks: list[str] | None = None) -> str:
    """The second user message of a stanza request (stanza@v2): this part of the scheme, the stanza before it, the
    board, the poll to write (with the id it takes), the answers of the polls after it (rule P3 reads every stanza
    before a poll), and the asks no stanza has written yet (rule 6). All of it read from the scheme, the model layer and
    the accepted units; nothing the legacy whole-lesson request did not have in its own output."""
    plan = json.dumps(part.model_dump(mode="json", exclude_none=True), ensure_ascii=False, indent=1)
    if part.poll is not None:
        poll = (f"课纲要求这一段讲完后提问：stanza {part.id} 的最后一句后面紧接着写 poll 块，id 写 {next_poll_id(units)}"
                f"（after={part.id}，{part.poll.kind}，期望 {{={part.poll.expect}}}{_value(results, part.poll.expect)}）。")
    else:
        poll = "课纲没有要求这一段后面提问：不要写 poll。"
    parts = scheme.parts if scheme is not None else []
    at = next((i for i, p in enumerate(parts) if p.id == part.id), len(parts))
    later = [p for p in parts[at + 1:] if p.poll is not None]
    if later:
        poll += "\n后面的段还要提问，这一段的讲稿和板书里不能说出、写出这些答案（阿拉伯数字、汉字读法、公式都不行，规则 P3）：" + "；".join(
            f"{p.id} 讲完问 {{={p.poll.expect}}}{_value(results, p.poll.expect)}" for p in later)
    left = [a for a in (asks or []) if a not in referenced(units)]
    if left:
        last = at >= len(parts) - 1 and bool(parts)
        need = "这是最后一段：没有引用过的所求要在这一段里用槽位引用（规则 6）" if last else \
            "课讲完之前每个所求都要用槽位引用一次（规则 6），这一段讲到的就用槽位写"
        poll += f"\n还没有引用过的所求：{' '.join('{=' + a + '}' for a in left)}。{need}。"
    again = "\n（上一次写的这一段没有通过检查，请重新完整地写这一段。）" if fresh else ""
    return (f"<this_part>\n{plan}\n</this_part>\n\n<previous>\n{prev.strip() if prev else '（这是第一段，前面只有系统生成的读题）'}\n"
            f"</previous>\n\n<on_board>\n{board(units)}\n</on_board>\n\n"
            f"请只写 stanza {part.id}（id、标题、brief 和课纲一致）。{poll}\n不要写别的段，不要写 qa。{again}")


def stanza_request(system: str, prefix: str, part: SchemePart, prev: str | None, units: list[str], *,
                   timeout_s: float, fresh: bool = False, scheme: LessonScheme | None = None,
                   results: dict[str, KernelResult] | None = None, asks: list[str] | None = None) -> ModelRequest:
    return ModelRequest(role="script", prompt=prompt("stanza").id, step="stanza", unit=part.id, effort=EFFORT,
                        max_tokens=STANZA_MAX_TOKENS, timeout_s=timeout_s, system=system,
                        messages=[Msg(role="user", content=prefix),
                                  Msg(role="user", content=stanza_task(part, prev, units, fresh=fresh, scheme=scheme,
                                                                       results=results, asks=asks))])


def excerpt(src: str, first: int, end: int) -> str:
    """Lines ``first`` .. ``end - 1`` (1-based) of a built script, numbered as in the whole script, so the compiler's
    ``第N行`` diagnostics point into it."""
    lines = src.splitlines()
    body = "\n".join(f"{i:>3}| {lines[i - 1]}" for i in range(first, min(end, len(lines) + 1)))
    return "（只列出这一部分；行号是整节课脚本里的行号，前面的段已经讲过，不能改）\n" + body


def unit_range(src: str, sid: str) -> tuple[int, int] | None:
    """1-based [first, end) lines of stanza ``sid`` (with its polls) in a built script."""
    lines = src.splitlines()
    at = next((i for i, ln in enumerate(lines) if (m := _STANZA.match(ln)) and m.group(2) == sid), None)
    if at is None:
        return None
    end = next((i for i in range(at + 1, len(lines)) if re.match(r"^(stanza|qa)\s", lines[i])), len(lines))
    return at + 1, end + 1


def repair_request(base: ModelRequest, draft: str, numbered: str, diagnostics: list[str], part: str) -> ModelRequest:
    """repair@v2 for one stanza (or the qa part): the base request's messages unchanged (so its cached prefix is read),
    then the draft and the numbered excerpt with the diagnostics. Never the whole lesson."""
    p = prompt("repair")
    fix = p.render(part=part, numbered=numbered, diagnostics="\n".join(diagnostics[:30]))
    return ModelRequest(role="repair", system=base.system, max_tokens=base.max_tokens, effort=base.effort,
                        timeout_s=base.timeout_s, prompt=f"{p.id}+{base.prompt}", step=base.step, unit=base.unit,
                        causes=repair_causes(diagnostics),
                        messages=[*base.messages, Msg(role="assistant", content=draft), Msg(role="user", content=fix)])


__all__ = ["EFFORT", "Board", "asks_of", "board", "board_state", "excerpt", "next_poll_id", "referenced", "repair_request",
           "shared_prefix", "stanza_request", "stanza_task", "unit_range"]
