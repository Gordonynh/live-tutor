"""The scheme of a model-written lesson (v0.5, docs/V05-ARCH.md §3.2; TEACH §4.3).

``scheme@v2`` (``scheme@v1`` before) answers strict JSON (``contracts.LessonScheme``). The contract only checks the
shape; the checks that need the kernel's fact table are here, with Chinese diagnostics the repair round can use:

- 3–6 parts with ids b1, b2, … in order; a solve problem (every problem of this tutor) has the four kinds
  read / idea / solve / recap (``REQUIRED_KINDS``); titles ≤ 16 characters, one-sentence aim and briefs;
- verify is optional (scheme@v2): a lesson has one only when there is a real check to show (another method,
  the result put back into the problem's conditions, a special value). A verify part that is there must cite a
  checked ask or a proof, and in the exact tier, with no checked ask and no proof in the kernel, there can be no
  verify part (in the general tier the vet layer checks what it writes): the guard of 检验 against made-up numbers
  stays, a filler 检验 (「both sides are equal」 and repeated conclusions) goes;
- every slot in ``facts`` exists; every ask is used by some part (rule 6, early); a read / idea part cites nothing of an
  unfolded net (展开图, 2026-12: its values often hold only under the condition of the option that unfolds);
- ``answer`` names an ask (required when the model layer has a ``check``, and in the general tier whenever a
  calc block has asks: FIX5 #4); a poll's ``expect`` is a fact
  that no earlier part uses (P3, early);
- aim, titles and briefs carry no number that is not in the problem text (they go into the script as
  ``aim`` / ``brief`` lines, where the compiler's number rules apply too, and prep writes them back on
  every repair round, so a bad number there could never be repaired in the script step); in the general tier 0 and 1
  are free, as in the compiler's own aim / brief check. A brief may have up to ``MAX_BRIEF`` characters (the prompt
  asks for sixty).

Before the check, ``tidy_scheme`` fixes what is unambiguous in code (2026-12-13, docs/PREP-HARNESS.md §11 item 19):
renumbered ids, a slot naming the one figure that has the name, an unknown ``facts`` slot dropped, an ask no part
cites added to the solve part that cites its figure.

The script step then follows the scheme: ``apply_scheme`` writes the aim, every stanza title and brief
from the scheme into the model's script (no repair round is spent on a reworded title), and
``script_diagnostics`` reports stanzas that are missing, extra or out of order.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping

from pydantic import ValidationError

from contracts import KernelResult, LessonScheme

REQUIRED_KINDS = ("read", "idea", "solve", "recap")  # scheme@v2: verify only when there is a real check
MIN_PARTS, MAX_PARTS = 3, 6
MAX_TITLE = 16
MAX_SENTENCE = 60
# A brief may run past the prompt's sixty characters by a third (2026-12-13): since scheme@v4 / v5 a solve brief names
# the faces and edge of an unfolding and the points joined, and a wrong option's brief its contradiction, and the model
# counts Chinese characters loosely (lb85c40b0f2: briefs of 62, 63, 65 characters were sent back three times). The rail
# shows two lines of the playing part's brief either way; the prompt still asks for sixty.
MAX_BRIEF = 80
# Facts that list the things of a figure rather than answer an ``ask`` (chem species / elements, pedigree people).
NOT_ASKED = frozenset({"species", "element", "individual"})
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
# the numbers of the problem text: ``\w`` above is Unicode, so 「半径为1」 (a CJK character right before the digit) gave no
# number at all and every brief that repeats a given was refused (§11 item 28); only a Latin name (a1, S10) is skipped
_GIVEN_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?")
_STANZA = re.compile(r"^stanza\s+(\S+)(?:\s+(.*))?$")
_HEADER_KEYS = ("aim", "brief")
_FENCE = re.compile(r"^\s*```")
_UNFOLD = re.compile(r"展开|摊平|展成|铺平")  # the brief of the solve part that unfolds a net (teaching._UNFOLDS)


class SchemeError(Exception):
    def __init__(self, diagnostics: list[str]):
        super().__init__("\n".join(diagnostics))
        self.diagnostics = diagnostics


# ---------------------------------------------------------------- the fact table


def fact_keys(results: Mapping[str, KernelResult]) -> set[str]:
    return {f"{name}.{f}" for name, r in results.items() for f in r.facts}


def ask_keys(results: Mapping[str, KernelResult]) -> set[str]:
    return {f"{name}.{f.name}" for name, r in results.items() for f in r.facts.values() if f.kind not in NOT_ASKED}


def proof_keys(results: Mapping[str, KernelResult]) -> set[str]:
    return {f"{name}.{p}" for name, r in results.items() for p in r.proofs}


def checked_keys(results: Mapping[str, KernelResult]) -> set[str]:
    return {f"{name}.{c.name}" for name, r in results.items() for c in r.checks.values()}


def answer_of(scheme: LessonScheme | None, results: Mapping[str, KernelResult]) -> str | None:
    """The slot of what the problem asks for: the scheme's ``answer``; without a scheme, the ask of the
    last ``check`` (the model's own final answer); else None (nothing is compared)."""
    if scheme is not None:
        return scheme.answer
    checked = [f"{name}.{c.name}" for name, r in results.items() for c in r.checks.values()]
    return checked[-1] if checked and checked[-1] in fact_keys(results) else None


# ---------------------------------------------------------------- reading and checking


def scheme_text(out: str) -> str:
    """The JSON object of a model's answer (fences and anything around the braces dropped), pretty-printed
    when it parses, so the repair prompt can point at lines."""
    body = "\n".join(ln for ln in out.replace("\r\n", "\n").splitlines() if not _FENCE.match(ln)).strip()
    a, b = body.find("{"), body.rfind("}")
    if a >= 0 and b > a:
        body = body[a:b + 1]
    try:
        return json.dumps(json.loads(body), ensure_ascii=False, indent=1)
    except ValueError:
        return body


def tidy_scheme(text: str, results: Mapping[str, KernelResult],
                net: Collection[str] = ()) -> tuple[str, dict[str, int]]:
    """Deterministic fixes of a scheme answer before it is checked (docs/PREP-HARNESS.md §11 item 19), only where the
    intent is unambiguous; nothing said changes (aim, titles, briefs untouched). Returns the text (pretty-printed JSON
    when anything changed) and the counts (``scheme:<kind>``), never any of the text:

    - ``scheme:ids``: part ids that are not b1, b2, … in order are renumbered (an id is only a position);
    - ``scheme:slot_fig``: a slot ``V.x`` (in ``facts``, ``answer`` or ``poll.expect``) whose figure does not exist or
      has no ``x``, while exactly one figure has ``x``, names that figure; a ``facts`` slot that names nothing at all
      is dropped (``scheme:slot_dropped``; it could never be cited);
    - ``scheme:ask_added``: an ask no part cites goes into the ``facts`` of the solve part that cites the most of its
      figure (the first such), else of the last solve part (the stanza writer of the harness would otherwise have to
      bring it into the last part, whatever that part is about); never into a read / idea part, and never an ask a
      poll expects (P3).
    """
    try:
        data = json.loads(text)
    except ValueError:
        return text, {}
    parts = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(parts, list) or not all(isinstance(p, dict) for p in parts):
        return text, {}
    n: dict[str, int] = {}

    def count(kind: str) -> None:
        n[f"scheme:{kind}"] = n.get(f"scheme:{kind}", 0) + 1

    want = [f"b{i}" for i in range(1, len(parts) + 1)]
    if [p.get("id") for p in parts] != want and MIN_PARTS <= len(parts) <= MAX_PARTS:
        for p, i in zip(parts, want):
            p["id"] = i
        count("ids")
    facts, proofs = fact_keys(results), proof_keys(results)
    owners: dict[str, list[str]] = {}
    for key in facts | proofs:
        fig, _, name = key.partition(".")
        owners.setdefault(name, []).append(fig)

    def fixed(slot: object) -> object:
        if not isinstance(slot, str) or slot in facts or slot in proofs or "." not in slot:
            return slot
        figs = owners.get(slot.partition(".")[2], [])
        if len(figs) == 1:
            count("slot_fig")
            return f"{figs[0]}.{slot.partition('.')[2]}"
        return slot

    for p in parts:
        if isinstance(p.get("facts"), list):
            kept = []
            for slot in p["facts"]:
                slot = fixed(slot)
                if isinstance(slot, str) and slot not in facts and slot not in proofs:
                    count("slot_dropped")
                    continue
                if slot not in kept:
                    kept.append(slot)
            p["facts"] = kept
        if isinstance(p.get("poll"), dict) and "expect" in p["poll"]:
            p["poll"]["expect"] = fixed(p["poll"]["expect"])
    if "answer" in data:
        data["answer"] = fixed(data["answer"])
    cited = {s for p in parts for s in (p.get("facts") if isinstance(p.get("facts"), list) else [])}
    polled = {p["poll"].get("expect") for p in parts if isinstance(p.get("poll"), dict)}
    solves = [p for p in parts if p.get("kind") == "solve" and isinstance(p.get("facts"), list)]
    for ask in sorted(ask_keys(results) - cited - polled):
        if not solves:
            break
        fig = ask.partition(".")[0]  # a net's ask lands in the solve part that already cites the net (or the last one)
        by_fig = [(sum(1 for s in p["facts"] if s.partition(".")[0] == fig), -k, p) for k, p in enumerate(solves)]
        best = max(by_fig, key=lambda t: (t[0], t[1]))
        unfolds = [p for p in solves if _UNFOLD.search(str(p.get("brief", "")))] if (ask in net or fig in net) else []
        target = best[2] if best[0] else (unfolds or solves)[0 if unfolds else -1]
        target["facts"].append(ask)
        count("ask_added")
    if not n:
        return text, {}
    return json.dumps(data, ensure_ascii=False, indent=1), n


def parse_scheme(text: str) -> LessonScheme:
    try:
        return LessonScheme.model_validate_json(text)
    except ValidationError as e:
        diags = []
        for err in e.errors()[:12]:
            where = ".".join(str(x) for x in err.get("loc", ())) or "整体"
            diags.append(f"[课纲] {where}：{_ERROR_ZH.get(err.get('type', ''), err.get('msg', '格式不对'))}")
        raise SchemeError(diags or ["[课纲] 不是一个合法的 JSON 对象"]) from e


_ERROR_ZH = {
    "json_invalid": "不是合法的 JSON（只输出一个 JSON 对象）",
    "missing": "缺少这个键",
    "extra_forbidden": "多了这个键（只许 aim、parts、answer，段里只许 id title brief kind facts poll）",
    "literal_error": "取值不在允许的范围里",
    "string_type": "应该是字符串",
    "list_type": "应该是数组",
}


def check_scheme(scheme: LessonScheme, results: Mapping[str, KernelResult], problem: str,
                 tier: str = "exact", net: Collection[str] = ()) -> list[str]:
    """Diagnostics of a parsed scheme against the fact table (empty: good). ``net``: the figures of an unfolded net and
    the facts its ``net`` line folds in (``N``, ``W.hc``; ``teaching.net_keys``): a read / idea part may not cite them."""
    d: list[str] = []
    parts = scheme.parts
    if not MIN_PARTS <= len(parts) <= MAX_PARTS:
        d.append(f"[课纲] parts 要有 {MIN_PARTS} 到 {MAX_PARTS} 段，现在是 {len(parts)} 段")
    want = [f"b{i}" for i in range(1, len(parts) + 1)]
    if [p.id for p in parts] != want:
        d.append(f"[课纲] 段的 id 要依次是 {' '.join(want)}，现在是 {' '.join(p.id for p in parts)}")
    missing = [k for k in REQUIRED_KINDS if k not in {p.kind for p in parts}]
    if missing:
        d.append(f"[课纲] 讲题课的这四类段都要有：缺 {' '.join(missing)}（read idea solve recap；"
                 "verify 只在有真正的检验时才写）")
    allowed = set(_GIVEN_NUMBER.findall(problem))
    if tier == "general":  # 0 and 1 are free there, as in the compiler's brief / aim check (「化成 (tanα+1)/(tanα-1)」)
        allowed |= {"0", "1"}

    def sentence(where: str, text: str, limit: int) -> None:
        if not text.strip() or "\n" in text:
            d.append(f"[课纲] {where} 要写一句话，不能为空、不能换行")
        elif len(text) > limit:
            d.append(f"[课纲] {where} 不能超过 {limit} 个字，现在是 {len(text)} 个字")
        extra = sorted({n for n in _NUMBER.findall(text) if n not in allowed})
        if extra:
            d.append(f"[课纲] {where} 里有题目原文没有的数 {' '.join(extra)}：课纲里不写算出来的数")

    sentence("aim", scheme.aim, MAX_SENTENCE)
    facts, proofs, asks = fact_keys(results), proof_keys(results), ask_keys(results)
    used: set[str] = set()
    for i, p in enumerate(parts):
        sentence(f"parts[{i}].title", p.title, MAX_TITLE)
        sentence(f"parts[{i}].brief", p.brief, MAX_BRIEF)
        for slot in p.facts:
            if slot not in facts and slot not in proofs:
                d.append(f"[课纲] parts[{i}].facts：{slot} 不在内核事实里（写成「图名.名字」，只用内核事实里列出的）")
        if p.poll is not None:
            if p.poll.expect not in facts:
                d.append(f"[课纲] parts[{i}].poll.expect：{p.poll.expect} 不是内核算出的量")
            elif p.poll.expect in used:
                d.append(f"[课纲] parts[{i}].poll.expect：{p.poll.expect} 在前面的段里已经用过，提问前不能先说出答案")
        used.update(p.facts)
    unused = sorted(asks - used)
    if unused:
        d.append(f"[课纲] 这些 ask 没有被任何一段用到：{' '.join(unused)}")
    for i, p in enumerate(parts):
        early = [f for f in p.facts if f in net or f.partition(".")[0] in net] if p.kind in ("read", "idea") else []
        if early:
            d.append(f"[课纲] parts[{i}].facts：{' '.join(early)} 是展开图里的量（或画展开图要用的量），只放进讲把侧面展开的"
                     "那个 solve 段：它常常要用那个选项才给的条件。审题、思路段只说要判断什么、用什么方法，不引用它")
    checked = (checked_keys(results) & facts) | proofs
    for i, p in enumerate(parts):
        if p.kind != "verify":
            continue
        if not checked and tier == "exact":  # general tier: the vet layer checks what a verify part writes
            d.append(f"[课纲] parts[{i}] 是 verify 段，可是内核事实里没有 check 过的量或 prove 断言，检验无从引用："
                     "删掉这一段（没有真正的检验就不写 verify），或者改成 solve / recap")
        elif checked and not set(p.facts) & checked:
            d.append(f"[课纲] parts[{i}]（verify）要引用一个 check 过的量或一条 prove 断言：{' '.join(sorted(checked))}；"
                     "没有换一种方法、代回原题条件或取特殊值这样的检验可讲，就删掉这一段")
    if scheme.answer is not None:
        if scheme.answer not in asks:
            d.append(f"[课纲] answer：{scheme.answer} 不是内核算出的量（写所求那个 ask 的槽位，如 W.s10）")
    elif checked_keys(results):
        d.append("[课纲] answer 不能是 null：模型层里有 check，写出题目所求那个量的槽位")
    elif tier == "general" and any(getattr(r.fig, "kind", None) == "calc" and r.facts for r in results.values()):
        # FIX5 #4: the answer is what the second reading checks; with a calc there is always one to name
        d.append("[课纲] answer 不能是 null：通用档的模型层里有 calc 的 ask，写出题目所求那个量的槽位（如 W.s10）")
    return d


def read_scheme(text: str, results: Mapping[str, KernelResult], problem: str, tier: str = "exact",
                net: Collection[str] = ()) -> LessonScheme:
    """Parse and check; raises SchemeError with the diagnostics."""
    scheme = parse_scheme(text)
    diags = check_scheme(scheme, results, problem, tier, net)
    if diags:
        raise SchemeError(diags)
    return scheme


# ---------------------------------------------------------------- the script follows the scheme


def _unindented(line: str) -> bool:
    return bool(line) and not line[0].isspace()


def apply_scheme(src: str, scheme: LessonScheme) -> str:
    """The script with the scheme's ``aim`` as its header line and, for every stanza whose id is in the
    scheme, the scheme's title and brief. The model's own aim and brief lines are dropped."""
    parts = {p.id: p for p in scheme.parts}
    out: list[str] = []
    for line in src.splitlines():
        head = line.split(" ", 1)[0] if _unindented(line) else ""
        if head in _HEADER_KEYS:
            continue
        m = _STANZA.match(line) if _unindented(line) else None
        if m and m.group(1) in parts:
            p = parts[m.group(1)]
            out += [f"stanza {p.id} {p.title}", f"brief {p.brief}"]
            continue
        out.append(line)
    at = next((i for i, ln in enumerate(out) if _unindented(ln) and ln.split(" ", 1)[0] in ("fig", "stanza", "qa")),
              len(out))
    out.insert(at, f"aim {scheme.aim}")
    if at and out[at - 1].strip():
        out.insert(at, "")
    return "\n".join(out).rstrip() + "\n"


def script_diagnostics(src: str, scheme: LessonScheme) -> list[str]:
    """Stanzas that do not follow the scheme: the stanza ids must be the scheme's, in its order."""
    want = [p.id for p in scheme.parts]
    got = [(no, m.group(1)) for no, line in enumerate(src.splitlines(), 1)
           if _unindented(line) and (m := _STANZA.match(line))]
    if [i for _, i in got] == want:
        return []
    d: list[str] = []
    for k, (no, sid) in enumerate(got):
        if k >= len(want) or sid != want[k]:
            expect = want[k] if k < len(want) else "（课纲里没有这一段）"
            d.append(f"第{no}行 [课纲] 这里应该是 stanza {expect}，写成了 stanza {sid}；"
                     f"stanza 要依次是 {' '.join(want)}，和课纲一致")
            break
    if len(got) < len(want):
        last = got[-1][0] if got else 1
        d.append(f"第{last}行 [课纲] 少了课纲里的段：{' '.join(want[len(got):])}")
    return d or [f"第1行 [课纲] stanza 要依次是 {' '.join(want)}，和课纲一致"]


def kinds_of(scheme: LessonScheme | None) -> dict[str, str]:
    return {p.id: p.kind for p in scheme.parts} if scheme else {}


__all__ = ["REQUIRED_KINDS", "SchemeError", "answer_of", "apply_scheme", "ask_keys", "check_scheme", "checked_keys",
           "fact_keys", "kinds_of", "parse_scheme", "proof_keys", "read_scheme", "scheme_text", "script_diagnostics"]
