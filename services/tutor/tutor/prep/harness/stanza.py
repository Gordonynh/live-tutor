"""The requests of step D (one stanza per call; E, the qa branches, in ``qa.py``), docs/PREP-HARNESS.md §3, §4.2.

Order, stable first, so provider prompt caching (``ChatRequest.cache_prefix = 1``: system and the first user message are
marked) hits across the calls of one lesson:

1. ``system``: ``stanza@v1`` / ``qa@v1`` rendered (rules, cheat sheet, example): the same for every lesson of a tier and
   kind;
2. first user message, ``shared_prefix``: problem block, model layer, kernel facts, entities, scheme. Built once per
   lesson by one function, no counters or times in it, so every stanza call (first drafts, repairs, fresh drafts) sends
   it byte for byte; the qa call sends the same text after its own system prompt;
3. second user message: what this call is for (this part of the scheme, the stanza before it, what is on the board,
   the poll instruction); a repair adds the draft and the diagnostics after it.
"""

from __future__ import annotations

import json
import re

from contracts import KernelResult, LessonScheme, SchemePart

from ...live.board import entity_list, facts_table
from ...modelport import ModelRequest, Msg
from ..generate import finish
from ..prompts import prompt

STANZA_MAX_TOKENS = 8_000  # one stanza ≈ 1.5 K characters; thinking counts against the cap (doc: 6 K; docs §11 item 6)
EFFORT = "medium"
_TAG_DEF = re.compile(r"^@\d+\s+(jot|eq|tab)\b[^:]*?#([A-Za-z_]\w*)")
_WIPE = re.compile(r"^@\d+\s+wipe\s+#([A-Za-z_]\w*)")
_PAGE = re.compile(r"^@\d+\s+page\b")
_STANZA = re.compile(r"^(stanza)\s+(\S+)")


def shared_prefix(head: str, fig_src: str, tier: str, results: dict[str, KernelResult], scheme: LessonScheme,
                  extra: str = "") -> str:
    """Part 2 of every D / E request of one lesson (the legacy script request's user turn without its last line)."""
    plan = json.dumps(scheme.model_dump(mode="json"), ensure_ascii=False, indent=1)
    return (f"{head}\n\n<model_layer>\n{finish(fig_src, tier, None).strip()}\n</model_layer>\n\n"
            f"<kernel_facts>\n{facts_table(results)}\n</kernel_facts>\n\n<entities>\n{entity_list(results)}\n</entities>\n\n"
            f"<scheme>\n{plan}\n</scheme>{extra}")


def board(units: list[str]) -> str:
    """What is on the board after the accepted units: the ``#tags`` still usable (a ``page`` clears the board, a
    ``wipe`` removes one), from the units' own lines (deterministic)."""
    tags: dict[str, str] = {}
    for unit in units:
        for line in unit.splitlines():
            line = line.strip()
            if _PAGE.match(line):
                tags.clear()
            elif m := _WIPE.match(line):
                tags.pop(m.group(1), None)
            elif m := _TAG_DEF.match(line):
                tags[m.group(2)] = m.group(1)
    if not tags:
        return "（板上还没有带标签的块）"
    return "\n".join(f"#{t}（{kind}）" for t, kind in tags.items())


def stanza_task(part: SchemePart, prev: str | None, units: list[str], *, fresh: bool = False) -> str:
    plan = json.dumps(part.model_dump(mode="json", exclude_none=True), ensure_ascii=False, indent=1)
    if part.poll is not None:
        poll = (f"课纲要求这一段讲完后提问：stanza {part.id} 的最后一句后面紧接着写 poll 块（after={part.id}，"
                f"{part.poll.kind}，期望 {part.poll.expect}）。")
    else:
        poll = "课纲没有要求这一段后面提问：不要写 poll。"
    again = "\n（上一次写的这一段没有通过检查，请重新完整地写这一段。）" if fresh else ""
    return (f"<this_part>\n{plan}\n</this_part>\n\n<previous>\n{prev.strip() if prev else '（这是第一段，前面只有系统生成的读题）'}\n"
            f"</previous>\n\n<on_board>\n{board(units)}\n</on_board>\n\n"
            f"请只写 stanza {part.id}（id、标题、brief 和课纲一致）。{poll}不要写别的段，不要写 qa。{again}")


def stanza_request(system: str, prefix: str, part: SchemePart, prev: str | None, units: list[str], *,
                   timeout_s: float, fresh: bool = False) -> ModelRequest:
    return ModelRequest(role="script", prompt=prompt("stanza").id, step="stanza", unit=part.id, effort=EFFORT,
                        max_tokens=STANZA_MAX_TOKENS, timeout_s=timeout_s, system=system,
                        messages=[Msg(role="user", content=prefix),
                                  Msg(role="user", content=stanza_task(part, prev, units, fresh=fresh))])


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
                        messages=[*base.messages, Msg(role="assistant", content=draft), Msg(role="user", content=fix)])


__all__ = ["EFFORT", "board", "excerpt", "repair_request", "shared_prefix", "stanza_request", "stanza_task", "unit_range"]
