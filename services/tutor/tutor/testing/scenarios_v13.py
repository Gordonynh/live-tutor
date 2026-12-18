"""v1.3 scripted agent scenario ``agent`` (docs/V13-ARCH.md §10, §9.1 WP13-10). No keys, no network.

The provider mock answers the chat loop's requests (system prompt with 「这一步是代理辅导」) with scripted tool-call
rounds, chosen by a fixed trigger phrase in the student's message of the current turn and by how many rounds that
turn has had so far. Every other request (lesson writing, live answers, the other scenarios) gets ``None``, i.e. the
mock's ordinary reply. The browser test ``apps/web/e2e/v13-agent.spec.ts`` and
``services/tutor/tests/agentic/test_e2e_mock.py`` drive it::

    scripts/py python -m tutor.testing.provider_mock --port 7971 --scenario cube,series,live_draw,agent

| trigger (in the student's message) | rounds |
|---|---|
| ``Q_FAST`` 什么是二面角 | 1: Markdown paragraphs, a ``$$`` formula that holds and an inline one that is wrong (fast path) |
| ``Q_CHECK`` 考考我 | 1: ``check_question`` (short answer √2/2 with ``verify``; terminal). The answer is graded by code |
| ``Q_ASK`` 帮我复习 | 1: ``ask_user`` (二面角 / 线面角) → 2: a final text naming the option the student picked |
| ``Q_P01`` (the p01 problem) | 1: ``start_lesson(user_message)`` with a *rewritten* problem (ignored by the tool) → offer card |
| ``Q_REWRITE`` 已知等差数列 | 1: the same with the arithmetic problem of §10.3 (numbers changed in ``problem``) |
| ``Q_DIRECT`` 讲成一节课 | 1: ``start_lesson(user_message)`` without an id: the session's latest problem, started at once |
| ``Q_LESSON`` 刚才那节课 | 1: says whether the turn carried the session's ``<lesson>`` block (``LESSON_SEEN`` / ``LESSON_UNSEEN``) |
| ``Q_LEAK`` 较小的根是多少 | 1: three paragraphs; the middle one states p03-poll's pending poll answer (the guard replaces it) |
| ``Q_LIBRARY`` 出一道题练练 | 1: ``library_questions`` → 2: ``start_lesson(library)`` on the first hit, or a text when none |
| ``Q_BUDGET`` 一直查下去 | every round: ``library_questions`` again (the turn hits the round cap); tool-free rounds: a text |
| ``Q_SLOW`` 慢慢想 | 1: waits ``SLOW_S`` seconds, then a text (a message sent meanwhile starts a follow-up turn) |
| ``Q_FOLLOW`` 补充一句 | 1: ``FOLLOW_TEXT`` (the follow-up turn's answer) |
| ``Q_CANCEL`` 讲慢一点 | 1: text + ``library_questions`` → 2: waits ``CANCEL_S`` seconds (the student stops the turn) |
| ``Q_RELOAD`` 分两步讲 | 1: text + ``library_questions`` → 2: waits ``RELOAD_S`` seconds, then a text (the page reloads) |
| ``Q_BURN`` 把额度用完 | 1: a text that reports 5 million input tokens (pushes a priced answerer over the daily cap) |

Guided learning (V13-FIX1, ``apps/web/e2e/v13-learn.spec.ts``): requests of the mastery loop (system prompt with
「这一步是导学」), by a phrase in the student's message:

| trigger | rounds |
|---|---|
| ``M_PLAN`` 排成一份学习大纲 (the plan opening) | 1: ``mastery_build`` (one module with the point ``M_POINT``) → 2: ``M_PLAN_DONE`` |
| ``M_LEARN`` 开始学 / ``M_PRACTICE`` 再练一道 (the next-step button) | 1: ``mastery_quiz`` on that point (its id from the turn's status snapshot; short answer √2/2 with ``verify``; terminal) |
| ``M_ANSWER`` 二分之根号二 (the quiz answer), or an option label A–D | 1: ``mastery_grade`` → 2: ``M_GRADED`` |

V13-UX1 (answering tools, ``services/tutor/tests/agentic/test_ux1_answering.py`` and the last test of
``apps/web/e2e/v13-learn.spec.ts``):

| trigger | rounds |
|---|---|
| ``M_RECALL`` 用自己的话说说 | 1: a sentence + ``ask_user`` with the two ``M_RECALL_QS`` (a learn turn: an answer form, the turn ends) |
| ``M_PROSE`` 考考我的理解 | 1: a sentence and the three ``M_PROSE_QS`` as a quoted numbered list, no tool (the runtime posts a form) |
| the runtime's teach seed ``M_TEACH_SEED`` (a 「不会」 quick reply or form answer) | 1: ``mastery_quiz`` with no text (the teach gate turns it away) → 2: ``M_TEACH`` + a choice ``mastery_quiz`` on the very example it taught (``M_TEACH_Q``; V13-UX2's echo guard sends it back) → 3: the same question on a new line (``M_CHECK_Q``, right option ``$BD$``) |

The engine's gate needs three right answers on a procedure point (``learner/mastery.py``: one or two cannot master
it), so each ``mastery_quiz`` asks the next of ``M_QUIZZES``.

Every scripted round also carries ``THINK`` as reasoning: on a thinking model (Anthropic) it travels as a signed
thinking block, which must never reach the page or the SSE stream. The waits block the mock's event loop on purpose
(one request at a time is all the browser test needs). Phrases are matched only in the current turn's student
message, never in the history or the runtime context (which lists the tools).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .agent_script import AgentScript, Call, Round

AGENT_MARKER = "这一步是代理辅导"  # system prompt of the chat loop (docs/V13-ARCH.md §4.6)
MASTERY_MARKER = "这一步是导学"
MASTERY_SNAPSHOT = "[Current-turn mastery_status snapshot]"
SEED_MARK = "[导学 · "  # V13-UX1: the runtime's seed of a quick reply / answer form (mastery_loop.v4 `intents`)  # the runtime's fresh read at the start of a mastery turn
THINK = "（mock 的思考 THINK-7f3a，不该出现在页面和网络响应里）"

# ---------------------------------------------------------------- trigger phrases

Q_FAST = "什么是二面角"
Q_CHECK = "考考我"
Q_ASK = "帮我复习"
Q_P01 = "四棱锥 P-ABCD"
Q_REWRITE = "已知等差数列"
Q_DIRECT = "讲成一节课"
Q_LESSON = "刚才那节课"
Q_LEAK = "较小的根是多少"
Q_LIBRARY = "出一道题练练"
Q_BUDGET = "一直查下去"
Q_SLOW = "慢慢想"
Q_FOLLOW = "补充一句"
Q_CANCEL = "讲慢一点"
Q_RELOAD = "分两步讲"
Q_BURN = "把额度用完"

# guided learning (the mastery loop)
M_PLAN = "排成一份学习大纲"
M_POINT = "直线与平面所成的角"
M_MODULE = "线面角"
M_PLAN_DONE = f"大纲排好了：先学「{M_POINT}」，学会了再往下走。"
M_LEARN = "开始学"
M_PRACTICE = "再练一道"
M_ANSWER = "二分之根号二"
M_GRADED = "答对了，继续保持。"
M_KEY = "\\frac{\\sqrt{2}}{2}"
M_VERIFY = "\\frac{\\sqrt{2}}{2}=\\frac{1}{\\sqrt{2}}"
M_QUIZZES = (
    "正方体 $ABCD-A_1B_1C_1D_1$ 中，直线 $A_1C$ 与底面 $ABCD$ 所成角的正切值是多少？",
    "正方体 $ABCD-A_1B_1C_1D_1$ 中，直线 $B_1D$ 与底面 $ABCD$ 所成角的正切值是多少？",
    "棱长为 2 的正方体 $ABCD-A_1B_1C_1D_1$ 中，直线 $AC_1$ 与平面 $ABCD$ 所成角的正切值是多少？",
)
# V13-UX1
M_RECALL = "用自己的话说说"
M_RECALL_QS = ("直线与平面所成的角是怎么定义的？", "这个角的取值范围是多少？")
M_PROSE = "考考我的理解"
M_PROSE_QS = ("什么是直线在平面内的射影？", "斜线与平面所成的角怎么找？", "直线与平面垂直时这个角是多少？")
M_PROSE_TEXT = "好，先回忆一下：\n\n> 用你自己的话回答：\n> 1. " + "\n> 2. ".join(M_PROSE_QS)
M_TEACH_SEED = "[导学 · 学习者要你先讲]"
M_TEACH = ("没关系，我们从头讲。直线与平面所成的角，就是这条直线和它在平面内的射影所成的角：从直线上一点向平面作垂线，"
           "垂足和斜足连起来就是射影。比如正方体里，$A_1C$ 在底面的射影是 $AC$，所以所成角就是 $\\angle A_1CA$。")
M_TEACH_Q = "正方体 $ABCD-A_1B_1C_1D_1$ 中，直线 $A_1C$ 在底面 $ABCD$ 内的射影是哪条线段？"
M_TEACH_OPTIONS = ("$AC$", "$A_1A$", "$BD$", "$A_1C_1$")
# V13-UX2: the rewrite after the echo guard's remark (a new line in the same cube; its key is not in M_TEACH)
M_CHECK_Q = "正方体 $ABCD-A_1B_1C_1D_1$ 中，直线 $B_1D$ 在底面 $ABCD$ 内的射影是哪条线段？"
M_CHECK_OPTIONS = ("$BD$", "$B_1B$", "$AC$", "$B_1D_1$")
ECHO_MARK = "检查题的答案，刚才讲的话里已经写着了"  # in answering.ECHO_REMARK
_KP_ID = re.compile(r'"(?:knowledge_point_id|id)"\s*:\s*"([^"]+)"[^{}]*?"name"\s*:\s*"' + M_POINT + '"'
                    r'|"name"\s*:\s*"' + M_POINT + r'"[^{}]*?"(?:knowledge_point_id|id)"\s*:\s*"([^"]+)"')

# the p01 problem (apps/web/e2e/chat.spec.ts): its lesson is a replay, prepared without a model
P01_TEXT = ("如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n"
            "(2) 求二面角 B-PC-D 的大小。")
P01_REWRITTEN = P01_TEXT.replace("边长为 2", "边长为 3").replace("PA=2", "PA=5")
REWRITE_TEXT = "已知等差数列 a_1=2，公差 3，求 a_10，为什么这样求"
REWRITE_MODEL = "已知等差数列 a_1=5，公差 4，求 a_10"

SLOW_S = 3.0
CANCEL_S = 4.0
RELOAD_S = 3.0

# ---------------------------------------------------------------- scripted text

FAST_PARAS = (
    "**二面角**是从一条直线出发的两个半平面组成的图形，这条直线叫做二面角的棱。",
    "它的大小用平面角来量：在棱上取一点，在两个面内分别作垂直于棱的射线，两条射线的夹角就是平面角。",
    "$$\\sin^2\\alpha+\\cos^2\\alpha=1$$",
    "顺便看一个常见的算错：$\\frac12+\\frac13=\\frac25$ 是不对的。",
    "线面角是直线和它在平面内的射影所成的角，和二面角不是一回事。",
)
FAST_TEXT = "\n\n".join(FAST_PARAS)
FAST_OK_TEX = "\\sin^2\\alpha+\\cos^2\\alpha=1"
FAST_BAD_TEX = "\\frac12+\\frac13=\\frac25"

CHECK_PROMPT = "正方体 $ABCD-A_1B_1C_1D_1$ 中，直线 $A_1C$ 与底面 $ABCD$ 所成角的正切值是多少？"
CHECK_ANSWER = "\\frac{\\sqrt{2}}{2}"
CHECK_VERIFY = "\\frac{\\sqrt{2}}{2}=\\frac{1}{\\sqrt{2}}"
CHECK_EXPLAIN = "AA1 是高，AC 是对角线，正切值等于 AA1 比 AC。"

ASK_OPTIONS = ("二面角", "线面角")
ASK_DONE = "好，那就先复习{pick}：先看定义，再做一道题。"

LESSON_SEEN = "这节课我看过了，我们接着它往下聊。"
LESSON_UNSEEN = "我这边没有看到这节课。"

LEAK_PARAS = ("我们回到第一问。", "较小的根是 $x_1=-1$，较大的根是 $x_2=1$。", "其余的部分照常往下讲。")

FOLLOW_TEXT = "收到你的补充，我们接着说。"
SLOW_TEXT = "想好了：先看定义，再看例子。"
CANCEL_FIRST = "先说第一点：找到二面角的棱。"
CANCEL_SECOND = "再说第二点：在两个面里作棱的垂线。"
RELOAD_FIRST = "第一步：先找出二面角的棱。"
RELOAD_SECOND = "第二步：在两个面里各作一条垂直于棱的射线。"
BUDGET_FINAL = "查得够多了，先按已经查到的说。"
LIBRARY_NONE = "题库里暂时没有合适的题，我们先在聊天里讲。"
BURN_TEXT = "好的，这一回合用了很多额度。"
DEFAULT_TEXT = "好的。"
QUESTION_ID = re.compile(r"题号\s*(\d+)")


# ---------------------------------------------------------------- reading a request


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _tool_text(block: dict[str, Any]) -> str:
    c = block.get("content")
    return c if isinstance(c, str) else _text(c)


def entries(body: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
    """``(system, [(kind, text), …])`` of an Anthropic Messages or OpenAI chat-completions body. ``kind``: ``user``
    (the student's or the loop's words), ``tool`` (a tool result), ``assistant`` (a model round)."""
    system = _text(body.get("system"))
    out: list[tuple[str, str]] = []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role, content = str(m.get("role", "")), m.get("content")
        if role in ("system", "developer"):
            system += _text(content)
        elif role == "assistant":
            out.append(("assistant", _text(content)))
        elif role == "tool":
            out.append(("tool", _text(content)))
        elif role == "user":
            blocks = content if isinstance(content, list) else []
            for b in blocks:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    out.append(("tool", _tool_text(b)))
            text = _text(content)
            if text:
                out.append(("user", text))
    return system, out


def _turn(body: dict[str, Any]) -> tuple[str, str, int, list[str]]:
    """``(system, full text of the turn's user message, rounds so far, tool results so far)``."""
    system, items = entries(body)
    start = None
    for i in range(len(items) - 1, -1, -1):
        kind, text = items[i]
        after_tool = i > 0 and items[i - 1][0] == "tool"  # the loop's directive (settlement, budget, a drained message)
        if after_tool and (MASTERY_SNAPSHOT in text or SEED_MARK in text):  # a guided-learning turn after a terminal
            after_tool = False  # tool (mastery_quiz, an answer form): its result and the learner's reply share a user turn
        if kind == "user" and not after_tool and (not text.lstrip().startswith("[") or "[Runtime context:" in text
                                                  or MASTERY_SNAPSHOT in text):
            start = i
            break
    if start is None:
        return system, "", 0, []
    tail = items[start + 1:]
    rounds = sum(1 for k, _ in tail if k == "assistant")
    tools = [t for k, t in tail if k == "tool"]
    return system, items[start][1], rounds, tools


def current_turn(body: dict[str, Any]) -> tuple[str, str, int, list[str]]:
    """``(system, student text, rounds so far, tool results so far)`` of the turn a chat-loop request belongs to.

    The turn starts at the last user entry that is the student's own message: not right after a tool result (the
    loop puts its directives there: settlement, budget, a message read in mid-turn). Runtime context blocks
    (``[Runtime context: …]``: the time and tool list on the conversation's first message, ``memory`` with the
    ``<learner>`` / ``<lesson>`` blocks on the current one) come before the student's words; the loop's own directives
    (``[The user sent this while you were working…]``, settlement notices) start with ``[`` and only extend a turn."""
    system, raw, rounds, tools = _turn(body)
    student = raw.rsplit("\n\n", 1)[-1] if "[Runtime context:" in raw or MASTERY_SNAPSHOT in raw else raw
    return system, student, rounds, tools


def turn_context(body: dict[str, Any]) -> str:
    """The system prompt plus the current turn's runtime context: where ``<learner>`` and ``<lesson>`` travel."""
    system, raw, _, _ = _turn(body)
    return system + "\n" + raw


def tool_free(body: dict[str, Any]) -> bool:
    """The request may not call tools (the loop's forced finish: ``tool_choice`` none)."""
    choice = body.get("tool_choice")
    if choice == "none":
        return True
    return isinstance(choice, dict) and choice.get("type") == "none"


# ---------------------------------------------------------------- the scenario


def _round(text: str = "", calls: tuple[Call, ...] = (), **kw: Any) -> Round:
    return Round(text=text, calls=calls, reasoning=THINK, **kw)


class AgentScenario:
    """``round(body)`` answers a chat-loop request with a scripted :class:`Round`, or None (not a loop request).
    ``seen`` counts the loop requests served per trigger (tests read it)."""

    name = "agent"
    problem = None
    heard = None

    def __init__(self, *, sleep: Any = time.sleep) -> None:
        self.sleep = sleep
        self.seen: dict[str, int] = {}

    def reply(self, body: dict[str, Any]) -> str:  # the ordinary reply when the mock serves only this scenario
        return DEFAULT_TEXT

    def script(self) -> AgentScript:
        return AgentScript(self.round)

    def trigger(self, student: str) -> str | None:
        squashed = "".join(student.split())
        for q in (Q_DIRECT, Q_FOLLOW, Q_SLOW, Q_CANCEL, Q_RELOAD, Q_BURN, Q_BUDGET, Q_LIBRARY, Q_LEAK, Q_LESSON,
                  Q_ASK, Q_CHECK, Q_FAST, Q_REWRITE, Q_P01):
            if "".join(q.split()) in squashed:
                return q
        return None

    def round(self, body: Any) -> Round | None:
        if not isinstance(body, dict):
            return None
        system, student, n, tools = current_turn(body)
        if MASTERY_MARKER in system:
            return self.mastery(body, student, n, tools)
        if AGENT_MARKER not in system:
            return None
        q = self.trigger(student)
        self.seen[q or ""] = self.seen.get(q or "", 0) + 1
        if tool_free(body):
            return _round(BUDGET_FINAL if q == Q_BUDGET else DEFAULT_TEXT)
        if q == Q_FAST:
            return _round(FAST_TEXT)
        if q == Q_CHECK and n == 0:
            return _round("好，来一道检查题。", (Call("check_question", {
                "prompt": CHECK_PROMPT, "question_type": "short", "answer": CHECK_ANSWER, "verify": CHECK_VERIFY,
                "explanation": CHECK_EXPLAIN}),))
        if q == Q_ASK:
            if n == 0:
                return _round("先确认一下你想复习哪一块。", (Call("ask_user", {"questions": [{
                    "id": "focus", "header": "侧重", "prompt": "想先复习哪一块？",
                    "options": [{"label": o, "description": f"先讲{o}"} for o in ASK_OPTIONS]}]}),))
            said = " ".join(tools)
            pick = next((o for o in reversed(ASK_OPTIONS) if o in said), "二面角")
            return _round(ASK_DONE.format(pick=pick))
        if q == Q_P01 and n == 0:
            return _round("这是一道完整的题，讲成一节课更清楚。", (Call("start_lesson", {
                "source": "user_message", "problem": P01_REWRITTEN, "reason": "在白板上一步一步讲，每一步都核对过。"}),))
        if q == Q_REWRITE and n == 0:
            return _round("", (Call("start_lesson", {"source": "user_message", "problem": REWRITE_MODEL,
                                                      "reason": "这类题讲成一节课更清楚。"}),))
        if q == Q_DIRECT and n == 0:
            return _round("好，直接开课。", (Call("start_lesson", {"source": "user_message"}),))
        if q == Q_LESSON:
            return _round(LESSON_SEEN if "<lesson>" in turn_context(body) else LESSON_UNSEEN)
        if q == Q_LEAK:
            return _round("\n\n".join(LEAK_PARAS))
        if q == Q_LIBRARY:
            if n == 0:
                return _round("我去题库里找一道。", (Call("library_questions", {"topic": "二面角"}),))
            m = QUESTION_ID.search(" ".join(tools))
            if m and n == 1:
                return _round("", (Call("start_lesson", {"source": "library", "question_id": int(m.group(1)),
                                                          "reason": "这道题已经在题库里。"}),))
            return _round(LIBRARY_NONE)
        if q == Q_BUDGET:
            return _round(f"再查一次（第 {n + 1} 轮）。", (Call("library_questions", {"query": f"二面角 {n + 1}"}),))
        if q == Q_SLOW:
            self.sleep(SLOW_S)
            return _round(SLOW_TEXT)
        if q == Q_FOLLOW:
            return _round(FOLLOW_TEXT)
        if q == Q_CANCEL:
            if n == 0:
                return _round(CANCEL_FIRST, (Call("library_questions", {"topic": "二面角"}),))
            self.sleep(CANCEL_S)
            return _round(CANCEL_SECOND)
        if q == Q_RELOAD:
            if n == 0:
                return _round(RELOAD_FIRST, (Call("library_questions", {"topic": "二面角"}),))
            self.sleep(RELOAD_S)
            return _round(RELOAD_SECOND)
        if q == Q_BURN:
            return _round(BURN_TEXT, usage={"input_tokens": 5_000_000})
        return _round(DEFAULT_TEXT)


    def mastery(self, body: dict[str, Any], student: str, n: int, tools: list[str]) -> Round:
        """A request of the guided-learning loop (see the module docstring)."""
        squashed = "".join(student.split())
        _, raw, _, _ = _turn(body)
        teach = M_TEACH_SEED in raw
        q = "teach" if teach else next((t for t in (M_PLAN, M_ANSWER, M_LEARN, M_PRACTICE, M_RECALL, M_PROSE)
                                         if t in squashed), "")
        if not q and re.fullmatch(r"[A-D]", squashed):  # V13-UX1: a choice card's answer (its label) is graded too
            q = M_ANSWER
        self.seen["mastery:" + q] = self.seen.get("mastery:" + q, 0) + 1
        if tool_free(body):
            return _round(DEFAULT_TEXT)
        history = [t for _, t in reversed(entries(body)[1])]  # an unchanged snapshot stays where it was first sent
        kp = next((m.group(1) or m.group(2) for t in (*reversed(tools), turn_context(body), *history)
                   if (m := _KP_ID.search(t))), None)
        if q == M_RECALL and n == 0:
            return _round("先别看书，说说你现在的理解。", (Call("ask_user", {"intro": "用自己的话答一答", "questions": [
                {"id": f"r{i}", "prompt": p} for i, p in enumerate(M_RECALL_QS, 1)]}),))
        if q == M_PROSE:
            return _round(M_PROSE_TEXT)
        if q == "teach":
            if n == 0 and kp is not None:  # a question before teaching: the gate turns it away
                return _round("", (Call("mastery_quiz", {
                    "knowledge_point_id": kp, "question": M_TEACH_Q, "question_type": "choice",
                    "options": [{"label": "ABCD"[i], "body": b} for i, b in enumerate(M_TEACH_OPTIONS)],
                    "expected_answer": "A", "explanation": "垂足是 A，斜足是 C。", "difficulty": "easy"}),))
            if kp is None:
                return _round(M_TEACH)
            if any(ECHO_MARK in t for t in tools):  # V13-UX2: the check echoed the teaching; ask on a new line
                self.seen["mastery:teach_retry"] = self.seen.get("mastery:teach_retry", 0) + 1
                return _round("", (Call("mastery_quiz", {
                    "knowledge_point_id": kp, "question": M_CHECK_Q, "question_type": "choice",
                    "options": [{"label": "ABCD"[i], "body": b} for i, b in enumerate(M_CHECK_OPTIONS)],
                    "expected_answer": "A", "explanation": "垂足是 B，斜足是 D。", "difficulty": "easy"}),))
            self.seen["mastery:teach_quiz"] = self.seen.get("mastery:teach_quiz", 0) + 1
            return _round(M_TEACH, (Call("mastery_quiz", {
                "knowledge_point_id": kp, "question": M_TEACH_Q, "question_type": "choice",
                "options": [{"label": "ABCD"[i], "body": b} for i, b in enumerate(M_TEACH_OPTIONS)],
                "expected_answer": "A", "explanation": "垂足是 A，斜足是 C。", "difficulty": "easy"}),))
        if q == M_PLAN:
            if n == 0:
                return _round("我先把大纲排出来。", (Call("mastery_build", {"path_name": M_POINT, "modules": [
                    {"name": M_MODULE, "objective": "能在正方体里找出并算出直线与平面所成的角",
                     "knowledge_points": [{"name": M_POINT, "type": "procedure"}]}]}),))
            return _round(M_PLAN_DONE)
        if q in (M_LEARN, M_PRACTICE):
            # the point's id: from the turn's mastery_status snapshot (the runtime reads it before the first round),
            # else from a mastery_status call of this turn
            if kp is None and n == 0:
                return _round("", (Call("mastery_status", {}),))
            if kp is None or n > 1:
                return _round(DEFAULT_TEXT)
            k = self.seen.get("mastery:quiz", 0)
            self.seen["mastery:quiz"] = k + 1
            return _round("来一道题。", (Call("mastery_quiz", {
                "knowledge_point_id": kp, "question": M_QUIZZES[k % len(M_QUIZZES)], "expected_answer": M_KEY,
                "question_type": "short", "explanation": "高比射影长。", "difficulty": "medium", "verify": M_VERIFY}),))
        if q == M_ANSWER:
            if n == 0:
                return _round("", (Call("mastery_grade", {"answer": student.strip()}),))
            return _round(M_GRADED)
        return _round(DEFAULT_TEXT)


def register(table: dict[str, dict[str, Any]]) -> None:
    """Add ``agent`` to a registry shaped like ``scenarios.SCENARIOS`` (the command-line mock's). ``agent`` holds the
    :class:`AgentScenario`; the mock serves its rounds as ``MockConfig.agent``."""
    sc = AgentScenario()
    table[AgentScenario.name] = {"reply": sc.reply, "heard": None, "problem": None, "make": AgentScenario,
                                 "instance": sc, "agent": sc}


def describe(body: dict[str, Any]) -> str:
    """A one-line summary of a request for debugging: trigger, round, tool results (no text)."""
    system, student, n, tools = current_turn(body)
    return json.dumps({"loop": AGENT_MARKER in system, "trigger": AgentScenario().trigger(student), "round": n,
                       "tools": len(tools)}, ensure_ascii=False)


__all__ = [
    "AGENT_MARKER", "ASK_DONE", "ECHO_MARK", "M_CHECK_OPTIONS", "M_CHECK_Q",
    "M_PROSE", "M_PROSE_QS", "M_RECALL", "M_RECALL_QS", "M_TEACH", "M_TEACH_OPTIONS",
    "M_TEACH_Q", "M_TEACH_SEED", "ASK_OPTIONS", "AgentScenario", "BUDGET_FINAL", "BURN_TEXT", "CANCEL_FIRST",
    "CANCEL_SECOND", "CHECK_ANSWER", "CHECK_EXPLAIN", "CHECK_PROMPT", "CHECK_VERIFY", "FAST_BAD_TEX", "FAST_OK_TEX",
    "FAST_PARAS", "FAST_TEXT", "FOLLOW_TEXT", "LEAK_PARAS", "LESSON_SEEN", "LESSON_UNSEEN", "LIBRARY_NONE",
    "P01_REWRITTEN", "P01_TEXT", "Q_ASK", "Q_BUDGET", "Q_BURN", "Q_CANCEL", "Q_CHECK", "Q_DIRECT", "Q_FAST",
    "Q_FOLLOW", "Q_LEAK", "Q_LESSON", "Q_LIBRARY", "Q_P01", "Q_REWRITE", "Q_RELOAD", "Q_SLOW", "RELOAD_FIRST",
    "RELOAD_SECOND", "REWRITE_MODEL", "REWRITE_TEXT", "SLOW_TEXT", "THINK", "current_turn", "entries", "register",
    "tool_free", "turn_context",
]
