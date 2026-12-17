"""The answer check of a generated question (docs/V14-ARCH.md §6.2, §6.4, §5.1; WP14-2).

Runs on each question the pipeline writes, after the upstream normalising (``QuestionPipeline._normalize_quiz_payload``)
and before its one repair: :func:`check` turns the payload into the card the student will see, the key that stays on
the server, and the list of issues (reason codes) that go into the repair prompt next to upstream's own. After the
repair the pipeline calls it again with ``final=True``: a blank whose answer still does not read as a value is then
downgraded to an open question (graded by the model, never scored) instead of failing; any other issue left means
the question is not shown and not stored.

How each upstream type is graded (the card's ``question_type`` / ``gen_keys.grader``):

=================  =============  ========  ==================================================================
upstream type      card           grader    checked here
=================  =============  ========  ==================================================================
``choice``         choice A–D     choice    distinct options; a right option that reads as a value is checked
                                            with ``verify`` when given (``answer_fails_verify``)
``true_false``     choice 对 / 错 choice    (upstream: the answer is true / false)
``fill_in_blank``  short          judge     the answer must read as a value (``blank_not_value``)
``short_answer``   short / open   judge /   a value answer is graded by the judge, anything else by the model
                                  model
``written``        open           model     —
=================  =============  ========  ==================================================================

``verify`` (an equation that holds exactly when the answer is right) goes to the vet layer: ``ok`` marks the card
「答案已核对」 (``verified``), ``bad`` is ``answer_fails_verify``, ``open`` changes nothing. Only code sets
``verified``: a model saying it checked has no effect.

Near duplicates (``duplicate``): ``text_similarity`` ≥ 0.85 with an earlier question of the batch or with a mimic
reference (copying the reference), ≥ 0.92 with any other library question (``KeyContext.library_near``).

Lengths (§6.4): question 20–800 characters, an option ≤ 300, the explanation ≤ 1 500; longer ones are cut and the
issue counted.

Nothing here logs a question, an answer or an option.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from tutor.agentic.judging import judge_value, read_value, verify
from tutor.library.generated import QTYPE_OF, UP_TYPES, GenItem
from tutor.modelport.replay import text_similarity

log = logging.getLogger("tutor.agentic")

LETTERS = ("A", "B", "C", "D")
TRUE_FALSE_OPTIONS = (("A", "对"), ("B", "错"))
NEAR_BATCH = 0.85
NEAR_REFERENCE = 0.85
QUESTION_MIN, QUESTION_MAX = 20, 800
OPTION_MAX = 300
EXPLANATION_MAX = 1500
SIM_CHARS = 1500
_TRUE = {"true", "t", "对", "正确", "yes", "y", "1", "√", "a"}
_FALSE = {"false", "f", "错", "错误", "no", "n", "0", "×", "b"}

# the reason codes this module adds (the repair prompt shows them next to upstream's)
ANSWER_FAILS_VERIFY = "answer_fails_verify"
BLANK_NOT_VALUE = "blank_not_value"
DUPLICATE = "duplicate"
CHOICE_OPTIONS_DUPLICATE = "choice_options_duplicate"
CHOICE_ANSWER_NOT_OPTION = "choice_answer_not_option"
TRUE_FALSE_ANSWER = "true_false_answer_invalid"
MISSING_QUESTION = "missing_question"
MISSING_ANSWER = "missing_correct_answer"
QUESTION_TOO_SHORT = "question_too_short"
QUESTION_TOO_LONG = "question_too_long"
OPTION_TOO_LONG = "option_too_long"
EXPLANATION_TOO_LONG = "explanation_too_long"


def up_type_of(raw: Any) -> str:
    """A question type as one of ``UP_TYPES`` (upstream's names, its true / false type renamed ``true_false`` by the
    port): ``judge`` / ``tf`` → ``true_false``, ``coding`` and anything unknown → ``written`` (V14-ARCH §3.1)."""
    t = str(raw or "").strip().lower()
    if t in UP_TYPES:
        return t
    if t in ("truefalse", "judge", "tf"):
        return "true_false"
    if t in ("blank", "fill", "fill_blank"):
        return "fill_in_blank"
    if t in ("short", "short_answer"):
        return "short_answer"
    return "written"


@dataclass(frozen=True)
class KeyContext:
    """What a question is compared with. ``earlier``: texts of the batch's earlier questions; ``references``:
    ``(library id or None, text)`` of the mimic references; ``library_near``: ``text -> (id, similarity) | None``
    (``library.generated.near_in_library`` bound to the library and the reference ids); ``ref_question_id``: the
    reference this question was written after (stored in ``gen_keys``)."""

    earlier: Sequence[str] = ()
    references: Sequence[tuple[int | None, str]] = ()
    library_near: Callable[[str], tuple[int, float] | None] | None = None
    ref_question_id: int | None = None


@dataclass
class KeyCheck:
    """The outcome for one question. ``card_type``: the card's ``question_type`` (choice / short / open);
    ``options``: ``[{label, body}]`` of the card; ``answer``: the letter of the right option on a choice card, else
    the answer text; ``verify_state``: ok / bad / open / '' (none given); ``verified``: what ``gen_keys`` stores
    (ok / open / none); ``downgraded``: a blank turned into an open question."""

    up_type: str
    card_type: str
    grader: str
    question: str
    options: list[dict[str, str]]
    answer: str
    explanation: str
    verify: str
    verify_state: str
    issues: list[str] = field(default_factory=list)
    difficulty: str = ""
    ref_question_id: int | None = None
    downgraded: bool = False

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def verified(self) -> str:
        return "ok" if self.verify_state == "ok" else ("open" if self.verify_state == "open" else "none")

    @property
    def qtype(self) -> str:
        """The library's ``questions.qtype``."""
        return QTYPE_OF[self.up_type]

    def card(self) -> dict[str, Any]:
        """What the page may see before the answer: question, options, type, the 「答案已核对」 flag."""
        return {"question": self.question, "question_type": self.card_type,
                "options": [dict(o) for o in self.options], "grader": self.grader,
                "verified": self.verify_state == "ok"}

    def secret(self) -> dict[str, Any]:
        """The server-only part (the card message's ``secret_json``)."""
        return {"answer": self.answer, "explanation": self.explanation, "verify": self.verify,
                "grader": self.grader, "up_type": self.up_type}

    def item(self) -> GenItem:
        """The row ``library.generated.save_batch`` stores."""
        return GenItem(text=self.question, up_type=self.up_type, answer=self.answer, explanation=self.explanation,
                       options=[(o["label"], o["body"]) for o in self.options], verify=self.verify,
                       verified=self.verified, grader=self.grader, difficulty=self.difficulty,
                       issues=list(self.issues), ref_question_id=self.ref_question_id)


# ---------------------------------------------------------------- pieces


def _clip(text: str, cap: int) -> tuple[str, bool]:
    return (text[:cap], True) if len(text) > cap else (text, False)


def _raw_options(raw: Any) -> list[tuple[str, str]]:
    """Upstream's ``{"A": "…", …}`` (or a list) as ``[(letter, text)]`` in letter order."""
    pairs: list[tuple[str, str]] = []
    if isinstance(raw, dict):
        for k, v in raw.items():
            lab = str(k or "").strip().upper()[:1]
            body = str(v or "").strip()
            if lab in LETTERS and body:
                pairs.append((lab, body))
        pairs.sort()
    elif isinstance(raw, (list, tuple)):
        for i, o in enumerate(raw[:4]):
            body = str((o.get("body") or o.get("text") or "") if isinstance(o, dict) else o or "").strip()
            if body:
                pairs.append((LETTERS[i], body))
    return pairs


_SPACING = re.compile(r"\\[,;:! ]|\\(?:left|right|displaystyle)\b|[\s$]")


def _option_text(text: str) -> str:
    """An option's text for equality: NFKC, no blanks, ``$`` or TeX spacing, lower case. Unlike
    ``modelport.replay.normalize_text`` (built for similarity) it keeps polarity (minus) and punctuation, so 「公差为 $-5$」 and
    「公差为 $5$」 stay different (WP14-6: real choice questions were dropped as having duplicate options)."""
    return _SPACING.sub("", unicodedata.normalize("NFKC", text or "")).lower()


def _letter(answer: str, options: list[tuple[str, str]]) -> str | None:
    """The option the answer names: a letter, the option's text, or the option's value."""
    a = answer.strip().strip("$").strip()
    if len(a) >= 1 and a[0].upper() in LETTERS and (len(a) == 1 or a[1] in ".．、:：)） "):
        lab = a[0].upper()
        return lab if any(lab == k for k, _ in options) else None
    for k, body in options:
        if _option_text(body) == _option_text(a):
            return k
    for k, body in options:
        v = judge_value(body, a)
        if v is not None and v.result == "right":
            return k
    return None


def _same_values(options: list[tuple[str, str]]) -> bool:
    seen: list[str] = []
    for _, body in options:
        norm = _option_text(body)
        val = read_value(body)
        # an empty set is no value to compare: 「$(2,-3)$」 and 「$(-2,-3)$」 are points, both read as empty intervals
        tag = f"v:{val.exact}" if val is not None and val.exact != "EmptySet" else f"t:{norm}"
        if tag in seen:
            return True
        seen.append(tag)
    return False


def _similar(a: str, b: str) -> float:
    return text_similarity(a[:SIM_CHARS], b[:SIM_CHARS])


def _duplicate(question: str, ctx: KeyContext) -> bool:
    if any(_similar(question, e) >= NEAR_BATCH for e in ctx.earlier if e):
        return True
    if any(_similar(question, t) >= NEAR_REFERENCE for _, t in ctx.references if t):
        return True
    if ctx.library_near is not None:
        try:
            return ctx.library_near(question) is not None
        except Exception as exc:  # noqa: BLE001 - a library fault is not a duplicate
            log.info("library near check failed (%s)", type(exc).__name__)
    return False


_NOT_EQUATION = re.compile(r"[<>≤≥≠]|\\(?:le|ge|leq|geq|ne|neq|lt|gt)\b")


def _computed(equation: str) -> str:
    """What a ``verify`` equation computes: the text after its last 「=」 ('' for an inequality or no 「=」)."""
    eq = (equation or "").strip().strip("$").strip()
    if "=" not in eq or _NOT_EQUATION.search(eq):
        return ""
    return eq.rsplit("=", 1)[1].strip()


def _option_of(value_text: str, options: list[tuple[str, str]]) -> str | None:
    """The letter of the option whose value ``value_text`` is (None when it reads as no option's value)."""
    if not value_text or read_value(value_text) is None:
        return None
    for k, body in options:
        v = judge_value(body, value_text)
        if v is not None and v.result == "right":
            return k
    return None


def _run_verify(equation: str, question: str) -> str:
    if not equation.strip():
        return ""
    return verify(equation, question) or "open"


# ---------------------------------------------------------------- the check


def check(payload: dict[str, Any], question_type: Any = None, ctx: KeyContext | None = None, *,
          final: bool = False) -> KeyCheck:
    """Check one normalised quiz payload (upstream keys ``question``, ``question_type``, ``options``,
    ``correct_answer``, ``explanation``, ``difficulty``, plus our optional ``verify``). ``question_type``: the
    template's type (wins over the payload's). ``final``: the check after the repair (a non-value blank becomes an
    open question instead of an issue)."""
    ctx = ctx or KeyContext()
    p = payload or {}
    up = up_type_of(question_type if question_type else p.get("question_type"))
    issues: list[str] = []

    question = str(p.get("question") or "").strip()
    if not question:
        issues.append(MISSING_QUESTION)
    elif len(question) < QUESTION_MIN:
        issues.append(QUESTION_TOO_SHORT)
    question, cut = _clip(question, QUESTION_MAX)
    if cut:
        issues.append(QUESTION_TOO_LONG)
    explanation, cut = _clip(str(p.get("explanation") or "").strip(), EXPLANATION_MAX)
    if cut:
        issues.append(EXPLANATION_TOO_LONG)
    answer = str(p.get("correct_answer") or "").strip()
    if not answer or answer.upper() == "N/A":
        issues.append(MISSING_ANSWER)
        answer = ""
    equation = str(p.get("verify") or "").strip()[:500]
    difficulty = str(p.get("difficulty") or "").strip().lower()

    options: list[tuple[str, str]] = []
    card_type, grader, vstate = "open", "model", ""
    if up == "choice":
        card_type, grader = "choice", "choice"
        raw = _raw_options(p.get("options"))
        for lab, body in raw:
            body2, cut = _clip(body, OPTION_MAX)
            if cut and OPTION_TOO_LONG not in issues:
                issues.append(OPTION_TOO_LONG)
            options.append((lab, body2))
        if len(options) >= 2 and _same_values(options):
            issues.append(CHOICE_OPTIONS_DUPLICATE)
        if answer:
            lab = _letter(answer, options)
            if lab is None:
                issues.append(CHOICE_ANSWER_NOT_OPTION)
            else:
                answer = lab
                body = dict(options)[lab]
                if equation and read_value(body) is not None:
                    vstate = _run_verify(equation, question)
                    # WP14-6: an equation true on its own (「3+(10-1)\cdot 4=39」) said nothing about the key (A = 36).
                    # When what it computes is another option's value, the key is wrong. (A substitution check such as
                    # 「1/3*3 = 1」 computes no option's value and keeps its state.)
                    named = _option_of(_computed(equation), options)
                    if named is not None and named != lab:
                        vstate = "bad"
    elif up == "true_false":
        card_type, grader = "choice", "choice"
        options = list(TRUE_FALSE_OPTIONS)
        a = answer.lower().strip("。. ")
        if a in _TRUE:
            answer = "A"
        elif a in _FALSE:
            answer = "B"
        elif answer:
            issues.append(TRUE_FALSE_ANSWER)
    elif up == "fill_in_blank":
        card_type, grader = "short", "judge"
        if answer and read_value(answer) is None:
            if final:
                card_type, grader = "open", "model"
            else:
                issues.append(BLANK_NOT_VALUE)
        if equation and card_type == "short":
            vstate = _run_verify(equation, question)
    elif up == "short_answer":
        if answer and read_value(answer) is not None:
            card_type, grader = "short", "judge"
        if equation:
            vstate = _run_verify(equation, question)
    # written: open, graded by the model, nothing more to check

    if vstate == "bad":
        issues.append(ANSWER_FAILS_VERIFY)
    if question and _duplicate(question, ctx):
        issues.append(DUPLICATE)

    out = KeyCheck(up_type=up, card_type=card_type, grader=grader, question=question,
                   options=[{"label": k, "body": v} for k, v in options], answer=answer, explanation=explanation,
                   verify=equation, verify_state=vstate, issues=issues, difficulty=difficulty,
                   ref_question_id=ctx.ref_question_id,
                   downgraded=final and up == "fill_in_blank" and card_type == "open")
    return out


def issues_for(payload: dict[str, Any], question_type: Any = None, ctx: KeyContext | None = None) -> list[str]:
    """Only the reason codes, for the repair prompt (the pipeline's hook between normalising and repairing)."""
    return check(payload, question_type, ctx).issues
