"""v1.4 scripted scenario ``practice`` (docs/V14-ARCH.md §10, §9.1 WP14-5). No keys, no network.

The provider mock answers the question pipeline's requests by the fixed phrase in their system prompt (§4.6):

| phrase | request | what the mock answers |
|---|---|---|
| 「这一步是出题探索」 | explore loop | round 1: ``TOOL`` + ``library_questions``; round 2: ``FINISH`` + the preface (``PREFACE``) |
| 「这一步是出题规划」 | plan | ``PLAN`` + one template per question of the batch the topic picks (``题目数量：n`` of them) |
| 「这一步是写一道题」 | one question | ``FINISH`` + the question of the template's topic (mimic: a question of the template's type) |
| 「这一步是修题」 | repair | ``FINISH`` + the repaired question (or the same bad one, see ``B3``) |
| 「这一步是题目追问」 | follow-up | before grading: three paragraphs, the middle one names the answer (the key guard replaces it); after: ``FOLLOW_GRADED`` |

The batch is picked by a keyword of the student's topic (``## 学生的请求``):

| topic has | batch | what it tests |
|---|---|---|
| ``等比数列`` (``TOPIC_B``) | B: choice, blank, blank | the third question's ``verify`` fails twice: no card, 「出成 2 / 3」 |
| ``数列求和`` (``TOPIC_SLOW``) | S: three blanks | questions 2 and 3 wait ``SLOW_S`` seconds first (a reload mid-set) |
| ``数列的应用`` (``TOPIC_SLOW_2``) | E: three blanks | the same waits, other questions (a cancel mid-set in the same run) |
| ``数列递推`` (``TOPIC_CHAT``) | D: blank, choice | the chat tool's set (``practice_questions``, count 2) |
| anything else (``TOPIC_A`` 等差数列) | A: choice, blank, choice | the third question's first JSON has no options: one repair call |

Mimic requests (a ``参考题`` block, no explore and no plan) get ``MIMIC`` questions of the template's type.

Chat loop (「这一步是代理辅导」): ``CHAT_TRIGGER`` 出两道数列递推的题 → ``practice_questions(topic=数列递推, count=2)``.
Guided learning (「这一步是导学」): ``MASTERY_TRIGGER`` 用题库第 N 题考我 → ``mastery_quiz(library_question_id=N)``
with a wrong ``expected_answer`` (``WRONG_KEY``, ignored by the tool), on the point of the turn's status snapshot; the
next message of that session (the answer) → ``mastery_grade(answer)`` → ``MASTERY_GRADED``.
Every other request answers ``None`` (the next scenario, then the mock's ordinary reply). So ``practice`` goes
*before* ``agent`` (whose chat-loop rounds answer anything): :func:`chain` orders them.

Usage: rounds carry no usage of their own (the mock's defaults: 25 input tokens, one output token a character). On the
OpenAI wire the mock sends ``stream_options.include_usage`` usage **after** the ``finish_reason`` chunk, as the real
API does; ``services/tutor/tests/agentic/test_practice_e2e_mock.py`` runs a set over both protocols and checks the
``practice`` spend row.

Every round carries ``THINK`` (the v1.3 scenario's marker) as reasoning: on a thinking Anthropic model it travels as a
signed thinking block, which must never reach the page or an SSE stream.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .agent_script import AgentScript, Call, Round
from .scenarios_v13 import AGENT_MARKER, MASTERY_MARKER, THINK, _KP_ID, current_turn, entries, tool_free, turn_context
from .scenarios_v13 import M_LEARN as S13_M_LEARN
from .scenarios_v13 import M_PLAN as S13_M_PLAN
from .scenarios_v13 import M_PRACTICE as S13_M_PRACTICE

EXPLORE_MARKER = "这一步是出题探索"
PLAN_MARKER = "这一步是出题规划"
QUESTION_MARKER = "这一步是写一道题"
REPAIR_MARKER = "这一步是修题"
FOLLOWUP_MARKER = "这一步是题目追问"
MARKERS = (EXPLORE_MARKER, PLAN_MARKER, QUESTION_MARKER, REPAIR_MARKER, FOLLOWUP_MARKER)

TOPIC_A = "等差数列"
TOPIC_B = "等比数列"
TOPIC_SLOW = "数列求和"
TOPIC_SLOW_2 = "数列的应用"
TOPIC_CHAT = "数列递推"
CHAT_TRIGGER = "出两道数列递推的题"
MASTERY_TRIGGER = re.compile(r"用题库第\s*(\d+)\s*题考我")
WRONG_KEY = "80"
MASTERY_GRADED = "按题库里的答案判过了。"
MODEL_STEM = "（模型自己写的题面 MODEL-STEM-5d2e，不该出现）"

PREFACE = "好的，这组题练等差数列，侧重通项和求和。现在开始出这组题。"
PREFACE_OTHER = "好的，我们照你说的主题出一组题，先易后难。现在开始出这组题。"
EXPLORE_TOOL_TEXT = "先查一下题库里同考点的题。"
FOLLOW_PARAS = ("先回到题目给的条件：首项和公差都已经知道了。", "所以答案选 C，也就是 $39$。",
                "你先自己把通项公式代进去算一遍。")
FOLLOW_GRADED = "你已经交了答案，我们对照参考答案再看一遍每一步。"
CHAT_TEXT = "好，我给你出两道数列递推的题。"

SLOW_S = 3.0
DEFAULT_TEXT = "好的。"


@dataclass(frozen=True)
class Q:
    """One scripted question: the template (``key``, upstream type, difficulty) and the FINISH payload."""

    key: str
    qtype: str
    question: str
    answer: str
    explanation: str
    options: dict[str, str] | None = None
    verify: str = ""
    difficulty: str = "medium"
    first: dict[str, Any] | None = field(default=None, hash=False)  # the first answer when it differs (bad)
    repaired: dict[str, Any] | None = field(default=None, hash=False)  # the repair's answer when not the good one
    wait: float = 0.0  # seconds before answering (blocks the mock: one request at a time)

    def payload(self) -> dict[str, Any]:
        p: dict[str, Any] = {"question_type": self.qtype, "question": self.question, "correct_answer": self.answer,
                             "explanation": self.explanation}
        if self.options is not None:
            p["options"] = dict(self.options)
        if self.verify:
            p["verify"] = self.verify
        return p


# ---------------------------------------------------------------- the batches

A1 = Q("等差数列·已知两项求前 n 项和", "choice",
       "已知等差数列 $\\{a_n\\}$ 中 $a_3=5$，$a_7=13$，则前 9 项和 $S_9$ 等于多少？",
       "B", "EXPL-A1：公差 $d=2$，首项 $a_1=1$，所以 $S_9=\\frac{9(a_1+a_9)}{2}=81$。",
       options={"A": "72", "B": "81", "C": "90", "D": "99"}, verify="\\frac{9\\times(1+17)}{2}=81")
A2 = Q("等差数列·已知两项求公差", "fill_in_blank",
       "等差数列 $\\{a_n\\}$ 中，$a_1=\\frac{1}{2}$，$a_5=\\frac{5}{2}$，则公差 $d=$ ____。",
       "\\frac{1}{2}", "EXPL-A2：$a_5=a_1+4d$，所以 $4d=2$。",
       verify="\\frac{1}{2}+4\\times\\frac{1}{2}=\\frac{5}{2}", difficulty="easy")
A3 = Q("等差数列·由首项和公差求某一项", "choice",
       "已知等差数列 $\\{a_n\\}$ 的首项 $a_1=3$，公差 $d=4$，则第 10 项 $a_{10}$ 等于多少？",
       "C", "EXPL-A3：$a_{10}=a_1+9d=3+36=39$。",
       options={"A": "36", "B": "40", "C": "39", "D": "43"}, verify="3+9\\times 4=39")
A3_BAD = {k: v for k, v in A3.payload().items() if k != "options"}  # no options: choice_options_missing → repair
A3 = Q(**{**A3.__dict__, "first": A3_BAD})

B1 = Q("等比数列·由首项和公比求某一项", "choice",
       "已知等比数列 $\\{b_n\\}$ 中 $b_1=2$，公比 $q=3$，则 $b_4$ 等于多少？",
       "A", "EXPL-B1：$b_4=b_1q^3=2\\times 27=54$。",
       options={"A": "54", "B": "18", "C": "162", "D": "24"}, verify="2\\times 3^{3}=54")
B2 = Q("等比数列·已知两项求公比", "fill_in_blank",
       "等比数列 $\\{b_n\\}$ 中，$b_2=6$，$b_5=48$，则公比 $q=$ ____。",
       "2", "EXPL-B2：$q^3=\\frac{48}{6}=8$。", verify="6\\times 2^{3}=48", difficulty="easy")
_B3_BAD = {"question_type": "fill_in_blank",
           "question": "等比数列 $\\{b_n\\}$ 的首项为 $1$，公比为 $2$，则它的前 4 项和 $T_4=$ ____。",
           "correct_answer": "16", "explanation": "EXPL-B3：$1+2+4+8$。", "verify": "1+2+4+8=16"}
B3 = Q("等比数列·前 n 项和", "fill_in_blank", _B3_BAD["question"], "16", _B3_BAD["explanation"],
       verify=_B3_BAD["verify"], first=_B3_BAD, repaired=_B3_BAD)  # verify bad twice: the question is dropped

S1 = Q("数列求和·连续自然数", "fill_in_blank", "求自然数 $1$ 到 $20$ 的和，结果写成一个整数：____。",
       "210", "EXPL-S1：首尾配对，$\\frac{20\\times 21}{2}=210$。", verify="\\frac{20\\times 21}{2}=210",
       difficulty="easy")
S2 = Q("数列求和·实际问题", "fill_in_blank",
       "一个剧场共有 $20$ 排座位，第一排 $10$ 个座位，往后每排比前一排多 $2$ 个，全场共有座位 ____ 个。",
       "580", "EXPL-S2：$20\\times 10+2\\times\\frac{20\\times 19}{2}=580$。",
       verify="20\\times 10+2\\times\\frac{20\\times 19}{2}=580", wait=SLOW_S)
S3 = Q("数列求和·奇数列", "fill_in_blank", "数列 $\\{c_n\\}$ 的通项为 $c_n=2n-1$，它的前 $15$ 项和是 ____。",
       "225", "EXPL-S3：前 $n$ 个奇数之和是 $n^2$。", verify="15^{2}=225", wait=SLOW_S)

E1 = Q("数列的应用·跑步计划", "fill_in_blank",
       "某人第一天跑 $2$ 公里，以后每天比前一天多跑 $0.5$ 公里，第 $9$ 天他跑 ____ 公里。",
       "6", "EXPL-E1：$2+8\\times 0.5=6$。", verify="2+8\\times 0.5=6", difficulty="easy")
E2 = Q("数列的应用·细菌分裂", "fill_in_blank",
       "一种细菌每小时分裂一次，由 $1$ 个变成 $2$ 个，经过 $6$ 小时共有 ____ 个细菌。",
       "64", "EXPL-E2：$2^6=64$。", verify="2^{6}=64", wait=SLOW_S)
E3 = Q("数列的应用·产值增长", "fill_in_blank",
       "某工厂今年产值 $100$ 万元，计划每年比上一年多 $10$ 万元，第 $5$ 年的产值是 ____ 万元。",
       "140", "EXPL-E3：$100+4\\times 10=140$。", verify="100+4\\times 10=140", wait=SLOW_S)

D1 = Q("数列递推·线性递推", "fill_in_blank",
       "数列 $\\{d_n\\}$ 满足 $d_1=1$，$d_{n+1}=2d_n+1$，则 $d_4=$ ____。",
       "15", "EXPL-D1：$d_2=3$，$d_3=7$，$d_4=15$。", verify="2\\times 7+1=15", difficulty="easy")
D2 = Q("数列递推·累加", "choice",
       "数列 $\\{e_n\\}$ 满足 $e_1=2$，$e_{n+1}=e_n+n$，则 $e_5$ 等于多少？",
       "A", "EXPL-D2：$e_5=2+1+2+3+4=12$。", options={"A": "12", "B": "11", "C": "13", "D": "10"},
       verify="2+1+2+3+4=12")

BATCHES: dict[str, tuple[Q, ...]] = {"A": (A1, A2, A3), "B": (B1, B2, B3), "S": (S1, S2, S3), "E": (E1, E2, E3),
                                     "D": (D1, D2)}
BY_KEY: dict[str, Q] = {q.key: q for batch in BATCHES.values() for q in batch}
EXPLANATIONS = tuple(q.explanation.split("：", 1)[0] for q in BY_KEY.values())  # EXPL-… markers

# mimic: one question a reference, by the template's type (never a copy of the reference)
MIMIC_STEMS = (
    "仿题：某等差数列的首项是 $5$，公差是 $3$，它的第 $8$ 项是 ____。",
    "仿题：某等差数列的首项是 $-4$，公差是 $6$，它的前 $5$ 项和是 ____。",
    "仿题：某等比数列的首项是 $3$，公比是 $2$，它的第 $6$ 项是 ____。",
)
MIMIC_ANSWERS = (("26", "5+7\\times 3=26"), ("40", "5\\times(-4)+6\\times\\frac{5\\times 4}{2}=40"),
                 ("96", "3\\times 2^{5}=96"))
MIMIC_EXPL = "EXPL-M：按通项公式或求和公式代入。"


def batch_of(topic: str) -> str:
    for word, name in ((TOPIC_B, "B"), (TOPIC_SLOW_2, "E"), (TOPIC_SLOW, "S"), (TOPIC_CHAT, "D")):
        if word in topic:
            return name
    return "A"


def mimic_payload(qtype: str, k: int) -> dict[str, Any]:
    stem = MIMIC_STEMS[k % len(MIMIC_STEMS)]
    answer, verify = MIMIC_ANSWERS[k % len(MIMIC_ANSWERS)]
    if qtype == "choice":
        wrong = [str(int(answer) + d) for d in (2, -2, 4)]
        return {"question_type": "choice", "question": stem.replace("是 ____。", "等于多少？"), "correct_answer": "A",
                "options": {"A": answer, "B": wrong[0], "C": wrong[1], "D": wrong[2]}, "explanation": MIMIC_EXPL,
                "verify": verify}
    if qtype == "true_false":
        return {"question_type": "true_false", "question": stem.replace("是 ____。", f"是 ${answer}$。"),
                "correct_answer": "true", "explanation": MIMIC_EXPL}
    if qtype == "fill_in_blank":
        return {"question_type": qtype, "question": stem, "correct_answer": answer, "explanation": MIMIC_EXPL,
                "verify": verify}
    return {"question_type": qtype, "question": stem.replace("是 ____。", "是多少？"), "correct_answer": answer,
            "explanation": MIMIC_EXPL, "verify": verify}


# ---------------------------------------------------------------- reading a pipeline request

_COUNT = re.compile(r"题目数量：\s*(\d+)")
_NUMBER = re.compile(r"第\s*(\d+)\s*/\s*(\d+)\s*题")
_FIELD = re.compile(r"^- (topic|question_type|question_id|difficulty):\s*(.*)$", re.M)


def _request_line(text: str) -> str:
    m = re.search(r"## 学生的请求\n(.*)", text)
    return m.group(1).strip() if m else ""


def _fields(text: str) -> dict[str, str]:
    return {k: v.strip() for k, v in _FIELD.findall(text)}


def _users(items: list[tuple[str, str]]) -> str:
    return "\n".join(t for k, t in items if k == "user")


def _finish(payload: dict[str, Any]) -> str:
    return "``FINISH``\n" + json.dumps(payload, ensure_ascii=False)


def _round(text: str = "", calls: tuple[Call, ...] = (), **kw: Any) -> Round:
    return Round(text=text, calls=calls, reasoning=THINK, **kw)


class PracticeScenario:
    """``round(body)`` answers a request of the question pipeline, or of the chat / mastery loop with this
    scenario's trigger, with a scripted :class:`Round`; None otherwise. ``seen`` counts what was served (by stage)."""

    name = "practice"
    problem = None
    heard = None
    order = 0  # before ``agent`` (see :func:`chain`)

    def __init__(self, *, sleep: Any = time.sleep) -> None:
        self.sleep = sleep
        self.seen: dict[str, int] = {}

    def reply(self, body: dict[str, Any]) -> str:  # the ordinary reply when the mock serves only this scenario
        return DEFAULT_TEXT

    def script(self) -> AgentScript:
        return AgentScript(self.round)

    def _count(self, what: str) -> None:
        self.seen[what] = self.seen.get(what, 0) + 1

    def round(self, body: Any) -> Round | None:
        if not isinstance(body, dict):
            return None
        system, items = entries(body)
        if EXPLORE_MARKER in system:
            return self.explore(items, body)
        if PLAN_MARKER in system:
            return self.plan(_users(items))
        if QUESTION_MARKER in system:
            return self.question(_users(items), system)
        if REPAIR_MARKER in system:
            return self.repair(_users(items))
        if FOLLOWUP_MARKER in system:
            return self.followup(_users(items))
        if AGENT_MARKER in system:
            return self.chat(body)
        if MASTERY_MARKER in system:
            return self.mastery(body)
        return None

    # ------------------------------------------------------------ the pipeline

    def explore(self, items: list[tuple[str, str]], body: dict[str, Any]) -> Round:
        self._count("explore")
        rounds = sum(1 for k, _ in items if k == "assistant")
        topic = _request_line(_users(items))
        if rounds == 0 and not tool_free(body):
            return _round("``TOOL``\n" + EXPLORE_TOOL_TEXT, (Call("library_questions", {"topic": topic or TOPIC_A}),))
        return _round("``FINISH``\n" + (PREFACE if batch_of(topic) == "A" else PREFACE_OTHER))

    def plan(self, user: str) -> Round:
        self._count("plan")
        m = _COUNT.search(user)
        n = int(m.group(1)) if m else 3
        batch = BATCHES[batch_of(_request_line(user))]
        templates = [{"question_id": f"q_{i}", "topic": q.key, "question_type": q.qtype, "difficulty": q.difficulty}
                     for i, q in enumerate(batch[:n], 1)]
        plan = {"analysis": "先易后难，选择和填空搭配。", "templates": templates}
        return _round("``PLAN``\n" + json.dumps(plan, ensure_ascii=False))

    def question(self, user: str, system: str) -> Round:
        f = _fields(user)
        q = BY_KEY.get(f.get("topic", ""))
        if q is None:  # mimic (or a template this scenario did not plan): a question of the template's type
            self._count("question:mimic")
            m = _NUMBER.search(user)
            k = int(m.group(1)) - 1 if m else 0
            return _round(_finish(mimic_payload(f.get("question_type", "fill_in_blank"), k)))
        self._count("question:" + q.key)
        if q.wait:
            self.sleep(q.wait)
        if q.first is not None:  # every batch: the bad JSON first, the repair call fixes it (or not: B3)
            return _round(_finish(q.first))
        return _round(_finish(q.payload()))

    def repair(self, user: str) -> Round:
        f = _fields(user)
        q = BY_KEY.get(f.get("topic", ""))
        self._count("repair:" + (q.key if q else "?"))
        if q is None:
            m = re.search(r"## 不合格的载荷\n(\{.*\})", user, re.S)
            return _round("``FINISH``\n" + (m.group(1) if m else "{}"))
        return _round(_finish(q.repaired if q.repaired is not None else q.payload()))

    def followup(self, user: str) -> Round:
        graded = "Learner result:" in user  # the context of a graded card (before it: 「(withheld until answered)」)
        self._count("followup:" + ("graded" if graded else "pending"))
        return _round(FOLLOW_GRADED if graded else "\n\n".join(FOLLOW_PARAS))

    # ------------------------------------------------------------ the chat and mastery loops

    def chat(self, body: dict[str, Any]) -> Round | None:
        system, student, n, _ = current_turn(body)
        if "".join(CHAT_TRIGGER.split()) not in "".join(student.split()):
            return None
        self._count("chat")
        if n == 0 and not tool_free(body):
            return _round(CHAT_TEXT, (Call("practice_questions", {"topic": TOPIC_CHAT, "count": 2}),))
        return _round(DEFAULT_TEXT)

    def mastery(self, body: dict[str, Any]) -> Round | None:
        system, student, n, tools = current_turn(body)
        m = MASTERY_TRIGGER.search("".join(student.split()))
        if m is None:
            # the answer to that question: the next turn of a session whose history has the trigger → mastery_grade
            _, items = entries(body)
            asked = any(k == "user" and MASTERY_TRIGGER.search("".join(t.split())) for k, t in items)
            if not asked or any(t in student for t in (S13_M_PLAN, S13_M_LEARN, S13_M_PRACTICE)):
                return None
            self._count("mastery:grade")
            if n == 0 and not tool_free(body):
                return _round("", (Call("mastery_grade", {"answer": student.strip()}),))
            return _round(MASTERY_GRADED)
        self._count("mastery")
        if tool_free(body) or n > 1:
            return _round(DEFAULT_TEXT)
        kp = next((k.group(1) or k.group(2) for t in (*reversed(tools), turn_context(body)) if (k := _KP_ID.search(t))),
                  None)
        if kp is None:
            return _round("", (Call("mastery_status", {}),)) if n == 0 else _round(DEFAULT_TEXT)
        return _round("用题库里的这道题考考你。", (Call("mastery_quiz", {
            "knowledge_point_id": kp, "library_question_id": int(m.group(1)), "question": MODEL_STEM,
            "expected_answer": WRONG_KEY, "question_type": "short", "difficulty": "medium"}),))


# ---------------------------------------------------------------- serving it with the v1.3 scenario


def chain(scenarios: list[Any]) -> AgentScript:
    """One script over several scenarios' ``round``: the first that answers wins, lower ``order`` first (``practice``
    before ``agent``, whose chat-loop rounds answer any message); None when none answers (the ordinary reply)."""
    ordered = sorted(scenarios, key=lambda s: getattr(s, "order", 1))

    def round_(body: Any) -> Round | None:
        for sc in ordered:
            r = sc.round(body)
            if r is not None:
                return r
        return None

    return AgentScript(round_)


def register(table: dict[str, dict[str, Any]]) -> None:
    """Add ``practice`` to a registry shaped like ``scenarios.SCENARIOS`` (the command-line mock's). Served next to
    ``agent`` through :func:`chain`."""
    sc = PracticeScenario()
    table[PracticeScenario.name] = {"reply": sc.reply, "heard": None, "problem": None, "make": PracticeScenario,
                                    "instance": sc, "agent": sc}


def stage_of(body: dict[str, Any]) -> str | None:
    """Which pipeline request a body is (``explore`` / ``plan`` / ``question`` / ``repair`` / ``followup``), or None."""
    system, _ = entries(body)
    for marker, name in ((EXPLORE_MARKER, "explore"), (PLAN_MARKER, "plan"), (QUESTION_MARKER, "question"),
                         (REPAIR_MARKER, "repair"), (FOLLOWUP_MARKER, "followup")):
        if marker in system:
            return name
    return None


def practice_info(body: dict[str, Any]) -> dict[str, Any] | None:
    """What ``GET /_mock/prompts`` says about a pipeline request (no text): ``{"stage"}``, and for a follow-up
    ``graded`` (the card was graded: its context holds the student's result) and ``key`` (a reference answer was sent,
    not the 「withheld」 line)."""
    stage = stage_of(body)
    if stage is None:
        return None
    out: dict[str, Any] = {"stage": stage}
    if stage == "followup":
        user = _users(entries(body)[1])
        out["graded"] = "Learner result:" in user
        m = re.search(r"Reference answer: (.*)", user)
        out["key"] = bool(m) and not m.group(1).startswith("(withheld")
    return out


__all__ = [
    "A1", "A2", "A3", "B1", "B2", "B3", "BATCHES", "CHAT_TEXT", "CHAT_TRIGGER", "D1", "D2", "EXPLANATIONS",
    "EXPLORE_MARKER", "FOLLOWUP_MARKER", "FOLLOW_GRADED", "FOLLOW_PARAS", "MARKERS", "MASTERY_GRADED", "MASTERY_TRIGGER", "MIMIC_EXPL",
    "MODEL_STEM", "PLAN_MARKER", "PREFACE", "PREFACE_OTHER", "PracticeScenario", "QUESTION_MARKER", "REPAIR_MARKER",
    "E1", "E2", "E3", "S1", "S2", "S3", "SLOW_S", "TOPIC_A", "TOPIC_B", "TOPIC_CHAT", "TOPIC_SLOW", "TOPIC_SLOW_2", "WRONG_KEY", "batch_of", "chain",
    "mimic_payload", "practice_info", "register", "stage_of",
]
