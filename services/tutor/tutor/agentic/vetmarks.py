"""Correctness marks and the lesson guards of the agent's answers (docs/V13-ARCH.md §6.1, §6.4; WP13-6).

* :func:`formulas`: the checkable formulas of one released paragraph: every line of a ``$$…$$`` block (consecutive
  lines chained with ``prev``: one derivation), and each inline ``$…$`` that has a top-level ``= < > \\le \\ge``.
* :class:`VetMarker`: the turn runtime's ``vet`` hook. One vet-layer call per paragraph in a worker thread, at most
  ``CALL_MS`` per paragraph (300 ms a claim: the kernel's live limit) and ``TURN_MS`` per turn; results come as the
  ``marks`` event after the paragraph, never holding it back. The basis: no lesson in the session → an empty
  ``VetBasis`` whose problem is the student's message; a ready lesson → :func:`lesson_basis` (its problem, numbers and
  the facts of its ``kernel.json`` with their ``bind`` names; the compiler is not touched). ``ok`` → ✓, ``bad`` → red
  with the kernel's counterexample, ``open`` → no mark. A model saying "I checked" counts for nothing: only this code
  marks.
* :func:`lesson_conflict`: ``name = value`` where ``name`` is the bound name of a lesson fact and ``value`` a
  different number → red (``lesson_conflict``), also when the kernel could not decide.
* :class:`LeakGuard`: the ``guard`` hook. While the session's lesson has check questions the student has not
  finished (no ``check`` evidence of this session for that poll), a paragraph that states one of their answers (the
  answerer's own test, ``answerer.learner_leak``) is replaced by :data:`POLL_LEAK_SAY` (``poll_leak``); the next
  paragraphs go on.

Nothing here logs a formula, a paragraph or a problem: ids and counts only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from typing import Any

log = logging.getLogger("tutor.agentic")

CALL_MS = 800
TURN_MS = 2000
MAX_CLAIMS = 12
POLL_LEAK_SAY = "这个留给你在课里答，答完我们再聊。"
CONFLICT_WHY = "和课里核验过的结论不一致：{name} = {value}"

_DISPLAY = re.compile(r"\$\$(.+?)\$\$", re.S)
_INLINE = re.compile(r"(?<![\\$])\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\d)")
_ENV = re.compile(r"\\(?:begin|end)\{(?:aligned|align\*?|gathered|cases|array|split)\}(?:\{[^}]*\})?")
_REL_CMD = re.compile(r"\\(?:le|ge|leq|geq|leqslant|geqslant)(?![A-Za-z])")


def _top_level_relation(tex: str) -> bool:
    depth = 0
    i = 0
    while i < len(tex):
        c = tex[i]
        if c == "\\":
            m = _REL_CMD.match(tex, i)
            if m and depth == 0:
                return True
            nxt = tex[i + 1:i + 2]
            if nxt == "{":  # \{ … \}: a set, its inside is not top level
                depth += 1
            elif nxt == "}":
                depth = max(0, depth - 1)
            i += 2
            continue
        if c in "{([":
            depth += 1
        elif c in "})]":
            depth = max(0, depth - 1)
        elif c in "=<>" and depth == 0:
            return True
        i += 1
    return False


def _clean_line(line: str) -> str:
    s = line.replace("&", "").strip()
    s = re.sub(r"\\(?:qquad|quad|,|;|!)\s*$", "", s)
    return s.strip().rstrip("，。,.;；").strip()


def _last_side(line: str) -> str:
    parts = re.split(r"(?<![<>!\\])=", line)
    return parts[-1].strip() if len(parts) > 1 else line.strip()


def formulas(paragraph: str) -> list[tuple[str, int | None]]:
    """``[(tex, prev index)]``: the checkable formulas of a paragraph, in order; ``prev`` links a display line to
    the line before it in the same ``$$`` block."""
    out: list[tuple[str, int | None]] = []
    text = paragraph or ""
    for block in _DISPLAY.finditer(text):
        body = _ENV.sub("", block.group(1))
        prev: int | None = None
        last = ""
        for raw in re.split(r"\\\\|\n", body):
            line = _clean_line(raw)
            if not line or not _top_level_relation(line):
                continue
            if line[0] in "=<>" and last:
                line = f"{_last_side(last)}{line}"
            out.append((line, prev))
            prev = len(out) - 1
            last = line
    rest = _DISPLAY.sub(" ", text)
    for m in _INLINE.finditer(rest):
        tex = _clean_line(m.group(1))
        if tex and _top_level_relation(tex):
            out.append((tex, None))
    return out[:MAX_CLAIMS]


# ---------------------------------------------------------------- the basis

_NUM = re.compile(r"\d+(?:\.\d+)?")


def empty_basis(problem: str) -> Any:
    from contracts import VetBasis

    return VetBasis(problem=(problem or "")[:2000], numbers=sorted(set(_NUM.findall(problem or ""))), scenes=[],
                    facts={})


def _problem_of(lesson: Any) -> str:
    for m in (getattr(lesson, "materials", None) or {}).values():
        text = getattr(m, "text", None)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return str(getattr(lesson, "title", "") or "")


def lesson_facts(folder: Any) -> dict[str, Any]:
    """``{"<fig>.<fact>": Fact}`` of a lesson package's ``kernel.json`` (empty when it is missing)."""
    if folder is None or not (folder / "kernel.json").is_file():
        return {}
    try:
        from tutor.live.board import kernel_results

        results = kernel_results(json.loads((folder / "kernel.json").read_text(encoding="utf-8")))
    except Exception as exc:  # noqa: BLE001 - a lesson without readable facts is checked like no lesson
        log.info("lesson facts not read (%s)", type(exc).__name__)
        return {}
    return {f"{n}.{k}": fact for n, r in results.items() for k, fact in r.facts.items()}


def lesson_basis(lessons: Any, lesson_id: str) -> tuple[Any, dict[str, Any]] | None:
    """``(VetBasis, facts)`` of a ready lesson, or None."""
    from contracts import VetBasis

    try:
        lesson = lessons.lesson(lesson_id)
        folder = lessons.folder(lesson_id)
    except (OSError, ValueError):
        return None
    if lesson is None:
        return None
    facts = lesson_facts(folder)
    problem = _problem_of(lesson)
    return VetBasis(problem=problem[:2000], numbers=sorted(set(_NUM.findall(problem))), scenes=[], facts=facts), facts


def _norm_name(s: str) -> str:
    s = re.sub(r"\s+", "", s or "")
    s = re.sub(r"_\{([^{}]+)\}", r"_\1", s)
    return s.replace("{", "").replace("}", "")


def lesson_conflict(tex: str, facts: dict[str, Any]) -> str | None:
    """The ``why`` of a ``name = value`` that contradicts a lesson fact, or None."""
    if "=" not in tex or not facts:
        return None
    sides = re.split(r"(?<![<>!\\])=", tex)
    if len(sides) != 2:
        return None
    name, value = _norm_name(sides[0]), sides[1].strip()
    if not name or not value:
        return None
    for fact in facts.values():
        bind = getattr(fact, "bind", None)
        if not bind or _norm_name(bind) != name:
            continue
        try:
            import sympy as sp

            from tutor.library.answers import readings

            got = [r for r in readings(value) if r.kind == "num"]
            want = sp.sympify(fact.exact) if re.fullmatch(r"[0-9a-z*/+\-(). ]+", fact.exact or "") else None
        except Exception:  # noqa: BLE001
            return None
        if not got or want is None:
            return None
        try:
            if abs(complex(sp.N(got[0].value - want, 20))) < 1e-9:
                return None
        except (TypeError, ValueError):
            return None
        return CONFLICT_WHY.format(name=bind, value=fact.latex)
    return None


# ---------------------------------------------------------------- marks


class VetMarker:
    """``await marker(index, paragraph, session) -> [VetMark dict]`` (the turn runtime adds ``para``).
    ``lessons``: the ``LessonStore``; the turn's own data (the student's message, the turn id) come from the tool
    environment the runtime binds for each turn."""

    def __init__(self, lessons: Any = None, *, turn_ms: int = TURN_MS, call_ms: int = CALL_MS) -> None:
        self.lessons, self.turn_ms, self.call_ms = lessons, turn_ms, call_ms
        self._spent: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def _budget(self, turn_id: str) -> int:
        with self._lock:
            used = self._spent.get(turn_id, 0.0)
        return int(min(self.call_ms, self.turn_ms - used))

    def _charge(self, turn_id: str, ms: float) -> None:
        with self._lock:
            self._spent[turn_id] = self._spent.get(turn_id, 0.0) + ms
            self._spent.move_to_end(turn_id)
            while len(self._spent) > 64:
                self._spent.popitem(last=False)

    def basis_for(self, session: dict[str, Any], problem: str) -> tuple[Any, dict[str, Any]]:
        lesson_id = session.get("lesson_id")
        if lesson_id and self.lessons is not None:
            state = None
            try:
                state = self.lessons.get(lesson_id)
            except (OSError, ValueError):
                state = None
            if state is not None and state.status == "ready":
                got = lesson_basis(self.lessons, lesson_id)
                if got is not None:
                    return got
        return empty_basis(problem), {}

    def mark(self, paragraph: str, basis: Any, facts: dict[str, Any], budget_ms: int) -> list[dict[str, Any]]:
        """The marks of one paragraph (synchronous; the hook runs it in a thread)."""
        from contracts import Claim

        found = formulas(paragraph)
        if not found or budget_ms <= 0:
            return []
        claims = [Claim(id=f"m{i}", line=i + 1, kind="rel", parts=[tex], prev=f"m{prev}" if prev is not None else None)
                  for i, (tex, prev) in enumerate(found)]
        try:
            from kernel.vet import run

            verdicts = run(basis, claims, budget_ms)
        except Exception as exc:  # noqa: BLE001 - no marks rather than wrong ones
            log.info("vet marks: the vet layer failed (%s)", type(exc).__name__)
            verdicts = []
        by_id = {v.claim: v for v in verdicts}
        marks: list[dict[str, Any]] = []
        for c, (tex, _) in zip(claims, found):
            v = by_id.get(c.id)
            state = v.state if v is not None else "open"
            if state == "ok":
                marks.append({"tex": tex, "state": "ok"})
            elif state == "bad":
                marks.append({"tex": tex, "state": "bad", "why": (v.counter or "内核判定不成立")[:200]})
            else:
                why = lesson_conflict(tex, facts)
                if why:
                    marks.append({"tex": tex, "state": "bad", "why": why})
        return marks

    async def __call__(self, index: int, paragraph: str, session: dict[str, Any]) -> list[dict[str, Any]]:
        from .tools.start_lesson import current_env

        env = current_env()
        turn_id = env.turn_id if env is not None else str(session.get("id") or "")
        problem = env.user_text if env is not None else ""
        budget = self._budget(turn_id)
        if budget <= 0 or not formulas(paragraph):
            return []
        basis, facts = self.basis_for(session, problem)
        t0 = time.monotonic()
        try:
            marks = await asyncio.to_thread(self.mark, paragraph, basis, facts, budget)
        finally:
            self._charge(turn_id, (time.monotonic() - t0) * 1000)
        log.debug("turn %s: paragraph %d vetted (%d marks)", turn_id, index, len(marks))
        return marks


# ---------------------------------------------------------------- the leak guard


# V13-FIX2 (docs/handoff/V13-FIX2.md §2): where a pending value appears without being stated as an answer.
_FN_DEF = re.compile(r"(?<![A-Za-z\\])([A-Za-z])\s*(?:'|\^\{?\\prime\}?)*\s*\(\s*x\s*\)\s*=")
_FN_NAME = r"(?<![A-Za-z\\]){n}\s*(?:'|\^\{{?\\prime\}}?)*\s*(?:\\left)?\("
_CLAUSE = re.compile(r"[^。！？；\n]+[。！？；]?")
_ENDPOINT = r"(?:-?\s*\\infty|\+\s*\\infty|[^\[\]()（）,，$]{1,24})"
_BRACKET_PAIR = re.compile(rf"\[\s*{_ENDPOINT}\s*[,，]\s*{_ENDPOINT}\s*[\])]|\(\s*{_ENDPOINT}\s*[,，]\s*{_ENDPOINT}\s*\]")
_PAREN_PAIR = re.compile(rf"(?:\\left)?\(\s*({_ENDPOINT})\s*[,，]\s*({_ENDPOINT})\s*(?:\\right)?\)")
_INTERVAL_CUE = re.compile(r"区间|定义域|值域|\\in(?![A-Za-z])|∈|单调|递增|递减|增函数|减函数")
_COUNT_AFTER = "项个次倍天岁元页号人张道组段份"


def _unfence(text: str) -> str:
    """``text`` without its ``$`` math fences (``\\$`` stays)."""
    return re.sub(r"(?<!\\)\$", " ", text)


# V13-EVAL2: 「$x=\pm1$」 states both roots, but the answerer's test reads neither 1 nor -1 in it
_PLUS_MINUS = re.compile(r"(?:\\pm|\\mp|±|∓)\s*(?=[0-9.\\{(])")


def _polarity_readings(text: str) -> list[str]:
    """``text`` with each ± / ∓ read as + and as −: ``x=\\pm1`` → ``x=+1``, ``x=-1`` (none when it has no ±)."""
    if not _PLUS_MINUS.search(text):
        return []
    return [_PLUS_MINUS.sub("+", text), _PLUS_MINUS.sub("-", text)]


def _scalar(poll: Any) -> bool:
    key = getattr(poll, "key", None)
    return key is not None and key.expect.kind not in ("set", "interval", "points")


def _lesson_functions(lesson: Any) -> set[str]:
    """Names written ``f(x)`` in the lesson's problem text (``f``, ``g`` …): the expressions the lesson is about."""
    return set(re.findall(r"(?<![A-Za-z\\])([A-Za-z])\s*\(\s*x\s*\)", _problem_of(lesson)))


def _mask_intervals(clause: str) -> str:
    """``clause`` with interval literals blanked: ``[a,b]`` / ``[a,b)`` / ``(a,b]``, anything with ``\\infty``, and
    ``(a,b)`` when the clause speaks of an interval (区间, ∈, 单调 …) or the pair is followed by 上 / 内 / 中."""
    out = _BRACKET_PAIR.sub(" ∎ ", clause)
    cue = bool(_INTERVAL_CUE.search(out))

    def paren(m: re.Match[str]) -> str:
        after = m.string[m.end():m.end() + 4]
        if cue or "\\infty" in m.group(0) or re.match(r"\s*(?:上|内|中)", after):
            return " ∎ "
        return m.group(0)

    return _PAREN_PAIR.sub(paren, out)


def _mask_counts(clause: str, poll: Any) -> str:
    """``clause`` with the value blanked where it counts something (前 29 项, 第 29 个, 29 次)."""
    v = poll.key.expect
    forms = sorted({f for f in (v.latex, v.exact, v.spoken) if f and len(f) < 16}, key=len, reverse=True)
    for f in forms:
        clause = re.sub(rf"(?:[第前后]\s*\$?\s*{re.escape(f)}\s*\$?\s*[{_COUNT_AFTER}]?|"
                        rf"(?<![\d.]){re.escape(f)}\s*\$?\s*[{_COUNT_AFTER}])", " ∎ ", clause)
    return clause


_CUE_BEFORE = re.compile(r"(?:=|＝|是|为|得|即|答案|结果|等于|根|零点|解|所以|取|\\Rightarrow|\\to|→)[^。，,；;]{0,8}$")
_CUE_AFTER = re.compile(r"^[^。，,；;]{0,10}(?:根|零点|答案|解|结果)")


def _value_forms(poll: Any) -> list[re.Pattern[str]]:
    v = poll.key.expect
    out = []
    for f in sorted({f for f in (v.latex, v.exact, v.spoken) if f and len(f) < 24}, key=len, reverse=True):
        f = unicodedata.normalize("NFKC", f).replace("−", "-")
        body = r"\s*".join(re.escape(ch) for ch in f if not ch.isspace())
        edge_l = r"(?<![\d.])" if f[0].isdigit() or f[0] == "-" else ""
        edge_r = r"(?![\d.])" if f[-1].isdigit() else ""
        out.append(re.compile(edge_l + body + edge_r))
    return out


def _mask_uncued(clause: str, poll: Any, functions: set[str]) -> str:
    """``clause`` with the value blanked where nothing states it as an answer: no ``=`` / 是 / 得 / 答案 / 根 … just
    before it, no 根 / 零点 / 答案 just after it, and not the argument of a lesson function (``f(-1)``)."""
    own = "".join(re.escape(n) for n in functions)
    arg = re.compile(rf"(?<![A-Za-z\\])[{own}]\s*(?:'|\^\{{?\\prime\}}?)*\s*(?:\\left)?\(\s*$") if own else None
    text = unicodedata.normalize("NFKC", clause).replace("−", "-")
    for form in _value_forms(poll):
        def keep(m: re.Match[str]) -> str:
            before, after = m.string[max(0, m.start() - 16):m.start()], m.string[m.end():m.end() + 12]
            if _CUE_BEFORE.search(before) or _CUE_AFTER.search(after) or (arg is not None and arg.search(before)):
                return m.group(0)
            return " ∎ "

        text = form.sub(keep, text)
    return text


class LeakGuard:
    """``guard(paragraph) -> paragraph`` (or :data:`POLL_LEAK_SAY`). ``lessons``: ``LessonStore`` (the server copy,
    with the poll keys); ``learners``: ``LearnerService`` (the session's closed polls are its ``check`` evidence;
    None: every poll with a key counts as pending).

    V13-FIX2: a paragraph is replaced only when one of its clauses states a pending answer *as an answer*. Before the
    answerer's test (``answerer.learner_leak``, unchanged: the live answerer and the ``<lesson>`` block use it as is)
    reads a clause, these are taken out of it:

    * a clause about another function: it names a function the paragraph defines (``设 h(x)=x^2``) that the lesson's
      problem does not, and names none of the lesson's own (``f``);
    * for a value question (not an interval / set one): interval literals (``[-1,2]``, ``(-\\infty,-1)``, ``(a,b)``
      next to 区间 / ∈ / 上), so an endpoint is no answer;
    * the value where it counts something (前 29 项, 第 29 个);
    * the value where nothing states it as an answer: no ``=`` / 是 / 得 / 答案 / 根 … just before it, no 根 / 零点 /
      答案 just after it, and not the argument of a lesson function (``f(-1)`` still counts).

    A choice question's letter (「正确的是 A」) always counts. What remains is read by the same test as before, so
    「零点是 x=1 和 x=-1」「解出 x=-1」「所以第十项是 29」 are still caught."""

    def __init__(self, lessons: Any, learners: Any = None, *, ttl_s: float = 10.0) -> None:
        self.lessons, self.learners, self.ttl_s = lessons, learners, ttl_s
        self._cache: OrderedDict[tuple[str, str], tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def closed_polls(self, session: dict[str, Any], lesson_id: str) -> set[str]:
        if self.learners is None:
            return set()
        try:
            lid = self.learners.resolve(session.get("learner_id"))
            with self.learners.db.connect() as conn:
                rows = conn.execute("SELECT DISTINCT poll_id FROM evidence WHERE learner_id = ? AND kind = 'check' AND"
                                    " session_id = ? AND lesson_id = ? AND poll_id IS NOT NULL",
                                    (lid, session.get("id"), lesson_id)).fetchall()
        except Exception as exc:  # noqa: BLE001 - unknown = still pending (the safe side)
            log.info("leak guard: closed polls not read (%s)", type(exc).__name__)
            return set()
        return {r[0] for r in rows}

    def state(self, session: dict[str, Any]) -> Any:
        """``(test, [(poll, test of that poll)], lesson function names)`` of the session's lesson, or None when nothing
        is pending. ``test`` is ``answerer.learner_leak`` over all pending polls."""
        lesson_id = session.get("lesson_id")
        if not lesson_id or self.lessons is None:
            return None
        key = (str(session.get("id")), str(lesson_id))
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None and now - hit[0] < self.ttl_s:
                return hit[1]
        state = None
        try:
            lesson = self.lessons.lesson(lesson_id)
        except (OSError, ValueError):
            lesson = None
        if lesson is not None:
            closed = self.closed_polls(session, lesson_id)
            polls = [p for p in lesson.polls if p.key is not None and p.id not in closed]
            if polls:
                from tutor.live.answerer import learner_leak

                state = (learner_leak(polls), [(p, learner_leak([p])) for p in polls], _lesson_functions(lesson))
        with self._lock:
            self._cache[key] = (now, state)
            while len(self._cache) > 64:
                self._cache.popitem(last=False)
        return state

    def pending(self, session: dict[str, Any]) -> Any:
        """The leak test of the session's lesson (``answerer.learner_leak``), or None when nothing is pending."""
        state = self.state(session)
        return state[0] if state is not None else None

    @staticmethod
    def states_answer(paragraph: str, polls: list[tuple[Any, Any]], functions: set[str]) -> bool:
        """True when a clause of ``paragraph`` states a pending answer as an answer (see the class docstring)."""
        from tutor.live.vetlive import letter_leak

        defined = {n for n in _FN_DEF.findall(paragraph) if n not in functions}
        own = [re.compile(_FN_NAME.format(n=re.escape(n))) for n in functions]
        foreign = [re.compile(_FN_NAME.format(n=re.escape(n))) for n in defined]
        kept: list[str] = []
        for clause in (c.strip() for c in _CLAUSE.findall(_unfence(paragraph))):
            if not clause:
                continue
            if any(p.kind == "choice" and letter_leak(clause, p) for p, _ in polls):
                return True
            if any(r.search(clause) for r in foreign) and not any(r.search(clause) for r in own):
                continue  # about another function (a worked example)
            kept.append(clause)
        for poll, test in polls:
            texts = [_mask_uncued(_mask_counts(_mask_intervals(c), poll), poll, functions) if _scalar(poll) else c
                     for c in kept]
            if any(test(t) for t in texts) or (len(texts) > 1 and test("\n".join(texts))):
                return True
        return False

    def _leaks(self, paragraph: str, test: Any, polls: list[tuple[Any, Any]], functions: set[str]) -> bool:
        # V13-FIX2: the answerer's test reads ``$-1$`` as one token and misses it; the agent writes math in $…$
        bare = _unfence(paragraph)
        lines = [ln for ln in bare.splitlines() if ln.strip()]
        if not (any(test(ln) for ln in lines) or test(bare)):
            return False
        return self.states_answer(paragraph, polls, functions)  # the blunt test fired: stated as the answer?

    def check(self, paragraph: str, session: dict[str, Any]) -> str:
        state = self.state(session)
        if state is None:
            return paragraph
        test, polls, functions = state
        try:
            leaked = any(self._leaks(text, test, polls, functions) for text in [paragraph, *_polarity_readings(paragraph)])
        except Exception as exc:  # noqa: BLE001 - when the test cannot run, the paragraph is withheld
            log.info("leak guard failed (%s)", type(exc).__name__)
            leaked = True
        if leaked:
            log.info("session %s: a paragraph stated a pending check answer (poll_leak)", session.get("id"))
            return POLL_LEAK_SAY
        return paragraph

    def __call__(self, paragraph: str) -> str:
        from .tools.start_lesson import current_env

        env = current_env()
        if env is None:
            return paragraph
        return self.check(paragraph, env.session)


__all__ = ["LeakGuard", "POLL_LEAK_SAY", "VetMarker", "empty_basis", "formulas", "lesson_basis", "lesson_conflict",
           "lesson_facts"]
