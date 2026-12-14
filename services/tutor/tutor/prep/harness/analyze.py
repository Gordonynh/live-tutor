# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/math_animator/pipeline.py (its first stage: an analysis agent before design and code)
# and services/model_selection/task_agent.py (task_model_agent: a fast model for small calls, None → the main model),
# structure only.
"""Step A of the prep harness (docs/PREP-HARNESS.md §3, §4.1, §9 phase 2): a cheap ``task`` model reads the problem into a
``ProblemCard`` (contracts) before fig and scheme.

    analyze@v1 (role "analyze" → provider role task, effort low) ─▶ check_card ─▶ one repair ─▶ card | None

The card is a reading aid for fig@v4 / scheme@v6 (``prompts.CARD_RULES``): givens quoted from the problem, what each
part / option asks and the method families it needs, the quantities the lesson will name with their meanings, the
figure kind. The check (``check_card``) is the step's completion gate: every quote is in the problem (in its anchor line
when it names one, rule 4's comparison), every number of the card is a number of the problem (nothing computed), no
verdict on an option, at least one part, bounded sizes. Anything else that goes wrong (no task model, a provider error,
a timeout, the budget, a card still invalid after its repair) leaves the prep without a card: fig and scheme are then
exactly today's requests. Step A never fails a prep.

When it runs (``LT_PREP_ANALYZE``): ``auto`` (default) only when the ``task`` role resolves to another model than
``lesson_writer``, so a setup without a task model behaves as phase 1 did; ``on`` always (the writer's model answers
when there is no task model); ``off`` never.

Nothing here logs problem, card or answer text: only counts and cause codes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from contracts import PrepProgress, ProblemCard
from pydantic import ValidationError

from ...modelport import ModelPort, ModelRequest, Msg
from ...providers.base import ProviderError
from ..materials import MaterialBundle
from ..prompts import prompt
from ..scheme import scheme_text
from ..teaching import _VERDICT
from .budget import BudgetSpent

log = logging.getLogger("tutor.prep")

ENV = "LT_PREP_ANALYZE"  # auto | on | off
EFFORT = "low"
MAX_TOKENS = 4_000  # the doc says 2 K; a small model that thinks spends some of it before the JSON
FIXES = 1  # one repair round (§3: 1 + 1)
MAX_GIVENS, MAX_PARTS, MAX_QUANTITIES, MAX_METHODS = 12, 8, 16, 3
MAX_QUOTE, MAX_ASKS, MAX_MEANING, MAX_METHOD, MAX_NAME = 80, 60, 40, 12, 16
_NUM = re.compile(r"\d+(?:\.\d+)?")
_ANSWER = re.compile(r"(?:答案|正确答案|应选|故选|选项)\s*(?:是|为|选)?\s*[A-D](?![A-Za-z'])|(?<![A-Za-z'])选\s*[A-D](?![A-Za-z'])")
_REPAIR = ("上面的题目卡片没有通过检查。下面是检查给出的问题：\n\n<diagnostics>\n{diags}\n</diagnostics>\n\n"
           "请逐条改正，重新输出完整的 JSON 对象。仍然只输出 JSON，不要解释，不要 Markdown 代码块标记。")


class CardError(Exception):
    """The card failed the check; ``diagnostics`` go back to the model, ``causes`` (codes only) into meta.json."""

    def __init__(self, diagnostics: list[str], causes: Counter[str]) -> None:
        super().__init__("\n".join(diagnostics))
        self.diagnostics, self.causes = diagnostics, causes


def mode(env: Mapping[str, str] | None = None) -> str:
    """``LT_PREP_ANALYZE`` normalised: on | off | auto (unset or unknown)."""
    v = ((os.environ if env is None else env).get(ENV) or "").strip().lower()
    return "on" if v in ("on", "1", "yes", "true") else "off" if v in ("off", "0", "no", "false") else "auto"


def task_model(model: ModelPort) -> str | None:
    """The label of the model serving ``analyze`` when it is not the writer's (a real task model), else None."""
    port = getattr(model, "provider", model)
    label = getattr(port, "label", None)
    if not callable(label):
        return None
    task, writer = label("analyze"), label("script")
    return task if task is not None and task != writer else None


def enabled(model: ModelPort, env: Mapping[str, str] | None = None) -> bool:
    m = mode(env)
    return m == "on" or (m == "auto" and task_model(model) is not None)


# ---------------------------------------------------------------- the check


def _norm(s: str) -> str:
    return "".join(unicodedata.normalize("NFKC", s).split())


def _numbers(s: str) -> set[str]:
    return set(_NUM.findall(unicodedata.normalize("NFKC", s)))


def anchor_lines(bundle: MaterialBundle | None) -> dict[str, str]:
    """``{"D1.q1.L1": text}`` of the material's anchor lines (alias D1, as in the anchor summary)."""
    if bundle is None:
        return {}
    return {f"D1.{ln.id}": ln.text for b in bundle.index.blocks for ln in b.lines}


def read_card(out: str) -> ProblemCard:
    """The card of a model answer, or ``CardError`` (not JSON, or not the schema)."""
    text = scheme_text(out)
    try:
        data = json.loads(text)
    except ValueError:
        raise CardError(["不是一个 JSON 对象。"], Counter({"card:json": 1})) from None
    if isinstance(data, dict):  # a null optional field is written as null by the prompt's example
        data = {k: v for k, v in data.items() if v is not None}
    try:
        return ProblemCard.model_validate(data)
    except ValidationError as e:
        diags = [f"字段 {'.'.join(str(x) for x in err['loc'])}：{err['msg']}" for err in e.errors()[:10]]
        raise CardError(diags, Counter({"card:schema": len(diags)})) from None


def check_card(card: ProblemCard, problem: str, anchors: Mapping[str, str] | None = None) -> None:
    """The completion gate of step A (see the module docstring); ``CardError`` with every finding."""
    anchors = dict(anchors or {})
    source = _norm(problem + "\n" + "\n".join(anchors.values()))
    allowed = _numbers(problem + "\n" + "\n".join(anchors.values()))
    diags: list[str] = []
    causes: Counter[str] = Counter()

    def bad(cause: str, text: str) -> None:
        diags.append(text)
        causes[cause] += 1

    if not card.parts:
        bad("card:parts", "parts 是空的：每一问（每个选项）写一项。")
    for what, items, cap in (("givens", card.givens, MAX_GIVENS), ("parts", card.parts, MAX_PARTS),
                             ("quantities", card.quantities, MAX_QUANTITIES)):
        if len(items) > cap:
            bad("card:size", f"{what} 最多 {cap} 项（现在 {len(items)} 项）。")
    for i, g in enumerate(card.givens):
        where = f"givens[{i}]"
        if not g.quote.strip() or len(g.quote) > MAX_QUOTE:
            bad("card:size", f"{where}.quote 要有内容、不超过 {MAX_QUOTE} 个字。")
        elif _norm(g.quote) not in source:
            bad("card:quote", f"{where}.quote「{g.quote}」不在题目原文里：要从原文一字不差地摘出来。")
        elif g.anchor is not None:
            line = anchors.get(g.anchor)
            if line is None:
                bad("card:anchor", f"{where}.anchor {g.anchor} 不是锚点摘要里的行（找不到就写 null）。")
            elif _norm(g.quote) not in _norm(line):
                bad("card:anchor", f"{where}.quote 不在锚点 {g.anchor} 这一行里（写它所在的那一行，或者写 null）。")
    names: list[str] = []
    for i, q in enumerate(card.quantities):
        where = f"quantities[{i}]"
        if not q.name.strip() or len(q.name) > MAX_NAME:
            bad("card:size", f"{where}.name 要有内容、不超过 {MAX_NAME} 个字。")
        if not q.meaning.strip() or len(q.meaning) > MAX_MEANING:
            bad("card:size", f"{where}.meaning 要有内容、不超过 {MAX_MEANING} 个字。")
        names.append(_same_name(q.name))
    for n, k in Counter(names).items():
        if n and k > 1:
            bad("card:dup", f"quantities 里同一个量写了 {k} 次（{n}）：每个量一项。")
    for i, p in enumerate(card.parts):
        where = f"parts[{i}]"
        if not p.asks.strip() or len(p.asks) > MAX_ASKS:
            bad("card:size", f"{where}.asks 要有内容、不超过 {MAX_ASKS} 个字。")
        if len(p.methods) > MAX_METHODS or any(not m.strip() or len(m) > MAX_METHOD for m in p.methods):
            bad("card:size", f"{where}.methods 最多 {MAX_METHODS} 个，每个不超过 {MAX_METHOD} 个字。")
    # nothing computed: every number of the card (outside the quotes, which are the problem's own words) is the problem's
    texts: list[tuple[str, str]] = [(f"givens[{i}].{k}", v) for i, g in enumerate(card.givens)
                                    for k, v in (("name", g.name), ("value", g.value)) if v]
    texts += [(f"parts[{i}].asks", p.asks) for i, p in enumerate(card.parts)]
    texts += [(f"parts[{i}].methods", "、".join(p.methods)) for i, p in enumerate(card.parts) if p.methods]
    texts += [(f"quantities[{i}].{k}", v) for i, q in enumerate(card.quantities)
              for k, v in (("name", q.name), ("meaning", q.meaning))]
    for where, text in texts:
        extra = sorted(_numbers(text) - allowed)
        if extra:
            bad("card:number", f"{where} 里的数 {'、'.join(extra)} 不在题目原文里：卡片不算任何东西，不写算出来的数。")
    for where, text in texts:
        if _VERDICT.search(text) or _ANSWER.search(text):
            bad("card:verdict", f"{where} 判断了选项或写了答案：卡片只写每一问问什么，不判断对错。")
    if diags:
        raise CardError(diags, causes)


def _same_name(name: str) -> str:
    """When two quantities are the same one (``card:dup``): ``AO`` and ``A_O``, ``BD'`` and ``BD``; case counts, since
    textbooks name different quantities ``l`` and ``L`` (slant height and path length) or ``r`` and ``R`` (§11 item 28:
    the cone card had both and was refused twice)."""
    return re.sub(r"[\s_'′’]", "", unicodedata.normalize("NFKC", name))


def quantity_key(name: str) -> str:
    """The ask name fig@v4 is told to use for a card quantity: lower case, no ``_``, primes or spaces (``h_c`` → hc)."""
    return re.sub(r"[\s_'′’]", "", unicodedata.normalize("NFKC", name)).lower()


_ASK = re.compile(r"^\s+ask\s+([A-Za-z_]\w*)\s*=", re.M)


def matched(card: ProblemCard, fig_src: str) -> int:
    """How many of the card's quantities have an ask of their own name in the model layer (meta.json; not a check)."""
    asks = {a.lower() for a in _ASK.findall(fig_src)}
    return sum(1 for q in card.quantities if quantity_key(q.name) in asks)


def card_text(card: ProblemCard) -> str:
    """The card as fig@v4 / scheme@v6 see it in ``<problem_card>``: the JSON, nulls and empty lists dropped."""
    return json.dumps(card.model_dump(mode="json", exclude_none=True), ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- the step


@dataclass
class Analysis:
    """What step A gave: the card or None, and its accounting (meta.json ``harness.card``, never card text)."""

    card: ProblemCard | None = None
    why: str | None = None  # no card: off | invalid | timeout | budget | provider:<code> | error
    attempts: int = 0
    causes: dict[str, int] = field(default_factory=dict)  # cause codes of the findings sent back / left over

    def summary(self, fig_src: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": self.card is not None, "attempts": self.attempts, "prompt": prompt("analyze").id}
        if self.why:
            out["why"] = self.why
        if self.causes:
            out["causes"] = dict(self.causes)
        c = self.card
        if c is not None:
            out.update(figure=c.figure, givens=len(c.givens), parts=len(c.parts), quantities=len(c.quantities),
                       methods=sum(len(p.methods) for p in c.parts))
            if fig_src is not None and c.quantities:
                out["quantities_matched"] = matched(c, fig_src)
        return out


def request(head: str, timeout_s: float) -> ModelRequest:
    p = prompt("analyze")
    return ModelRequest(role="analyze", system=p.render(), prompt=p.id, step="analyze", effort=EFFORT,
                        max_tokens=MAX_TOKENS, timeout_s=timeout_s,
                        messages=[Msg(role="user", content=f"{head}\n\n请整理这道题的题目卡片（只输出 JSON）。")])


def repair(first: ModelRequest, out: str, err: CardError) -> ModelRequest:
    fix = _REPAIR.format(diags="\n".join(err.diagnostics[:20]))
    return first.model_copy(update={"causes": dict(err.causes), "messages": [
        first.messages[0], Msg(role="assistant", content=out), Msg(role="user", content=fix)]})


async def analyze(model: ModelPort, head: str, problem: str, bundle: MaterialBundle | None, *,
                  emit: Callable[..., None] | None = None, timeout_s: float = 60.0) -> Analysis:
    """Step A: one request, its check, at most ``FIXES`` repairs. Never raises (but ``CancelledError``)."""
    res = Analysis()
    anchors = anchor_lines(bundle)
    first = request(head, timeout_s)
    req = first
    for attempt in range(1, FIXES + 2):
        if emit is not None:
            emit("model", PrepProgress(step="analyze", attempt=attempt, max_attempts=FIXES + 1))
        res.attempts = attempt
        try:
            out = await asyncio.wait_for(model.complete(req), timeout_s + 5)
        except (asyncio.TimeoutError, TimeoutError):
            res.why = "timeout"
        except BudgetSpent:
            res.why = "budget"
        except ProviderError as e:
            res.why = f"provider:{e.code}"
        except Exception as e:  # noqa: BLE001 - step A is optional: no card, the prep goes on (§6)
            log.info("analyze: %s", type(e).__name__)
            res.why = "error"
        if res.why is not None:
            log.info("analyze: no card (%s, attempt %d)", res.why, attempt)
            return res
        try:
            card = read_card(out)
            check_card(card, problem, anchors)
        except CardError as e:
            res.causes = dict(Counter(res.causes) + e.causes)
            log.info("analyze: card rejected (attempt %d/%d): %s", attempt, FIXES + 1,
                     " ".join(f"{k}×{v}" for k, v in sorted(e.causes.items())))
            if attempt > FIXES:
                res.why = "invalid"
                log.info("analyze: no card (invalid after %d repair)", FIXES)
                return res
            req = repair(first, out, e)
            continue
        res.card = card
        log.info("analyze: card with %d givens, %d parts, %d quantities, figure %s", len(card.givens), len(card.parts),
                 len(card.quantities), card.figure)
        return res
    return res


__all__ = ["Analysis", "CardError", "analyze", "card_text", "check_card", "enabled", "matched", "mode",
           "quantity_key", "read_card", "task_model"]
