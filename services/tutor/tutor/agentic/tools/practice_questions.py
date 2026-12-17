"""``practice_questions``: a practice set in the chat (docs/V14-ARCH.md §5.2, §3.3; WP14-3b).

A terminal tool. The chat turn itself is the exploration, so the question pipeline runs **inside this turn** with
``explore=False``: plan once, then one call per question; the cards stream one by one (§4.3), a set card closes them,
and the turn ends. What the tool decides and what it hands to the practice runtime:

* **Arguments** (the model's): ``topic``, ``count`` (1–5, default 3; the chat cap is ``PracticeBatch.max_questions_chat``),
  ``question_types``, ``difficulty``, and what to mimic: ``mimic_question_ids`` (library questions) or
  ``mimic_message_id`` (a message the student sent in this session; 0, V14-FIX1: the message that started this turn
  when it reads as a problem, else the student's latest problem). A mimicked message is read **by id** from the
  session (the student's own words; the model cannot rewrite it, as with ``start_lesson``) and goes into the library's
  「零散题目」 paper like any problem sent in chat (an equal question already there is reused); mimicking then runs on
  that library question.
* **Guards**: chat turns only (guided learning poses with ``mastery_quiz``); at most ``SESSION_DAILY_PRACTICE`` sets per
  session and day (§5.2); the daily tutoring cap and the batch caps are the runtime's (§8.3).
* **Exploration trace** (the pipeline's shared material instead of an explore stage): the session's last few messages
  (the student's and the tutor's text, never a card or a secret) and the tool's arguments.
* **The run** is ``agentic/practice.py``'s ``run_set`` (WP14-3a) on the running turn (``practice.current_host``):
  ``explore=False`` with the trace, ``max_questions=5``, ``extra_time_s = PRACTICE_EXTRA_S`` (added to the turn's
  time); it streams the practice cards into this turn (answers only in ``secret_json``), stores the batch in the
  library and charges the calls to this chat turn. Its ``PracticeOutcome`` is read as counts (:func:`_outcome`); the
  model is told the counts, never a question or an answer.

Nothing here logs the topic, the message, the trace or the arguments: ids, counts and reason codes only.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

from .start_lesson import LessonStarter, current_env

log = logging.getLogger("tutor.agentic")

#: ``agentic/practice.py`` (WP14-3a): ``async def run_set(request, *, host, explore, exploration_trace, max_questions,
#: extra_time_s, ...) -> PracticeOutcome``.
ENTRY = "run_set"
COUNT_DEFAULT = 3
COUNT_MAX = 5  # §5.2 / §8.3: the chat tool's cap (``limits.PracticeBatch.max_questions_chat``)
SESSION_DAILY_PRACTICE = 5  # §5.2: sets per session and day
MIMIC_MAX = 5
CURRENT_MESSAGE = 0  # V14-FIX1: mimic_message_id = 0 → the problem the student just sent
TRACE_MESSAGES = 6
TRACE_CHARS = 300
TOPIC_MAX = 200
QUESTION_TYPES = ("choice", "true_false", "fill_in_blank", "short_answer", "written")
DIFFICULTIES = ("easy", "medium", "hard")
TEXT_KINDS = ("chat", "problem", "ask", "reply", "answer")

#: A terminal tool's result is shown to the student as the turn's last paragraph (the loop's final response, like
#: check_question's and start_lesson's), and it stays in the history the model reads later: so it speaks to the
#: student and carries no instruction for the model (WP14-6: the earlier wording told the student 「不要在正文里写题目或答案」).
DONE_SAY = "题出好了：{completed} 道{failed}，就在下面的题卡里。先自己做，交了答案我们再接着说。"
NONE_SAY = "这次一道题也没有出成（{reason}）。跟学生说一声，换个说法或换个考点再试，或者先用聊天讲。"
CAP_SAY = "这个会话今天已经出过 {n} 组练习题了，先不再出。用聊天讲，或者请学生去题库「出一组题」。"
MASTERY_SAY = "导学里出题用 mastery_quiz；题库里的题可以用它的 library_question_id。"
UNAVAILABLE_SAY = "现在出不了练习题。先用聊天讲，或者用 check_question 出一道检查题。"


class Refused(Exception):
    def __init__(self, code: str, say: str) -> None:
        super().__init__(code)
        self.code, self.say = code, say


# ---------------------------------------------------------------- reading the arguments


def _count(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return COUNT_DEFAULT
    try:
        n = int(float(raw))
    except (TypeError, ValueError):
        return COUNT_DEFAULT
    return max(1, min(COUNT_MAX, n))


def _types(raw: Any) -> list[str]:
    items = raw if isinstance(raw, (list, tuple)) else [raw] if isinstance(raw, str) else []
    out: list[str] = []
    for t in items:
        s = str(t or "").strip().lower()
        if s in QUESTION_TYPES and s not in out:
            out.append(s)
    return out


def _difficulty(raw: Any) -> str | None:
    s = str(raw or "").strip().lower()
    return {"易": "easy", "中": "medium", "难": "hard", "1": "easy", "2": "medium", "3": "hard"}.get(s, s) \
        if s else None


def _ids(raw: Any) -> list[int]:
    items = raw if isinstance(raw, (list, tuple)) else [raw] if raw is not None else []
    out: list[int] = []
    for x in items:
        if isinstance(x, bool):
            continue
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out[:MIMIC_MAX]


# ---------------------------------------------------------------- guards and sources


def _day_start(now: float) -> float:
    d = datetime.fromtimestamp(now)
    return datetime(d.year, d.month, d.day).timestamp()


def sets_today(deps: Any, session_id: str, now: float | None = None) -> int:
    """Practice sets of this session since local midnight: the larger of its set cards (sessions.db) and its batches
    (library.db ``gen_batches``), so a set that stored nothing or showed no card still counts once."""
    since = _day_start(time.time() if now is None else now)
    cards = batches = 0
    sessions = getattr(deps, "sessions", None)
    if sessions is not None:
        try:
            with sessions.connection() as conn:
                cards = conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ? AND kind = 'practice_set'"
                                     " AND created_at >= ?", (session_id, since)).fetchone()[0]
        except Exception as exc:  # noqa: BLE001 - a count that cannot be read is zero
            log.info("practice_questions: set cards not counted (%s)", type(exc).__name__)
    library = getattr(deps, "library", None)
    if library is not None:
        try:
            with library.db.connect() as conn:
                batches = conn.execute("SELECT COUNT(*) FROM gen_batches WHERE session_id = ? AND created_at >= ?",
                                       (session_id, since)).fetchone()[0]
        except Exception as exc:  # noqa: BLE001 - a library before migration 0006
            log.info("practice_questions: batches not counted (%s)", type(exc).__name__)
    return max(int(cards or 0), int(batches or 0))


def current_problem_message(env: Any) -> int:
    """``mimic_message_id = 0`` (V14-FIX1): the student's message that started this turn when it reads as a problem,
    else the student's latest message that does (as ``start_lesson`` picks its default). The model never sees message
    ids, so 0 is how it names "the problem the student just typed"; the text is still read from the store."""
    from .start_lesson import route_of

    starter = LessonStarter(env.deps)
    cur = getattr(env, "user_message_id", None)
    if cur is not None and route_of(starter.user_message(env.session_id, int(cur)) or "") == "lesson":
        return int(cur)
    latest = starter.latest_problem_message(env.session_id)
    if latest is None:
        raise Refused("no_message", "这个会话里没有学生自己发的题；要仿题库里的题，用 mimic_question_ids。")
    return int(latest)


def message_question(deps: Any, session_id: str, message_id: int) -> int:
    """The library question holding the student's message ``message_id`` of this session (「零散题目」): an equal
    question there is reused, else the message is added like any problem sent in chat. The text is the stored
    message, never anything the model wrote."""
    text = LessonStarter(deps).user_message(session_id, int(message_id))
    if text is None or not text.strip():
        raise Refused("no_message", "这个会话里找不到学生的这条消息；只能仿学生自己发的题，或者用 mimic_question_ids 仿题库里的题。")
    text = text.strip()
    library = getattr(deps, "library", None)
    if library is None:
        raise Refused("no_library", UNAVAILABLE_SAY)
    from tutor.library.store import CHAT_PAPER_ID

    with library.db.connect() as conn:
        row = conn.execute("SELECT id FROM questions WHERE paper_id = ? AND text = ? ORDER BY id DESC LIMIT 1",
                           (CHAT_PAPER_ID, text)).fetchone()
    if row is not None:
        return int(row[0])
    return int(library.store.chat_question(text, None, None))


def exploration_trace(deps: Any, session_id: str, request: dict[str, Any]) -> str:
    """The pipeline's shared material in place of an explore stage (§5.2): the session's last messages (text only,
    no cards, no secrets) and what the tool was asked for. Goes to the model only, never to a log."""
    lines: list[str] = ["## 这回合的对话（最近几条）"]
    sessions = getattr(deps, "sessions", None)
    rows: list[dict[str, Any]] = []
    if sessions is not None:
        try:
            rows = [m for m in sessions.messages(session_id)
                    if m.get("kind") in TEXT_KINDS and (m.get("text") or "").strip()]
        except Exception as exc:  # noqa: BLE001 - a trace without the conversation
            log.info("practice_questions: conversation not read (%s)", type(exc).__name__)
    for m in rows[-TRACE_MESSAGES:]:
        who = "学生" if m.get("role") == "user" else "老师"
        text = " ".join(str(m.get("text") or "").split())[:TRACE_CHARS]
        lines.append(f"- {who}：{text}")
    if len(lines) == 1:
        lines.append("- （没有）")
    lines.append("## 出题要求（聊天里的老师给的）")
    if request.get("topic"):
        lines.append(f"- 主题：{request['topic']}")
    lines.append(f"- 题数：{request.get('count')}")
    if request.get("question_types"):
        lines.append("- 题型：" + "、".join(request["question_types"]))
    if request.get("difficulty"):
        lines.append(f"- 难度：{request['difficulty']}")
    if request.get("mode") == "mimic":
        lines.append(f"- 仿题：题库里的 {len(request.get('question_ids') or [])} 道题")
    return "\n".join(lines)


def _runtime() -> Any:
    """``async (request, trace) -> outcome`` over ``practice.run_set`` on the running turn; None when there is no
    practice runtime or no running turn to stream the cards into."""
    try:
        from tutor.agentic import practice
    except ImportError:
        return None
    run = getattr(practice, ENTRY, None)
    current = getattr(practice, "current_host", None)
    host = current() if callable(current) else None
    if not callable(run) or host is None:
        return None
    from tutor.agentic.limits import PRACTICE_EXTRA_S

    async def go(request: dict[str, Any], trace: str) -> Any:
        return await run(request, host=host, explore=False, exploration_trace=trace, max_questions=COUNT_MAX,
                         extra_time_s=PRACTICE_EXTRA_S)

    return go


def _outcome(raw: Any) -> dict[str, Any]:
    """The runtime's ``PracticeOutcome`` as counts: ``set_id``, ``requested``, ``completed``, ``failed``, ``skipped``,
    ``paper_id``, ``paper_title``, ``reason`` (``None`` / ``budget`` / an error code). Anything else (card ids, the
    set card, the topic) is dropped."""
    get = raw.get if isinstance(raw, dict) else lambda k, d=None: getattr(raw, k, d)
    out: dict[str, Any] = {}
    for key in ("requested", "completed", "failed", "skipped"):
        try:
            out[key] = max(0, int(get(key, 0) or 0))
        except (TypeError, ValueError):
            out[key] = 0
    for key in ("set_id", "paper_id", "paper_title"):
        value = get(key, None)
        out[key] = str(value) if isinstance(value, str) and value else None
    reason = get("error", None) or get("reason", None) or ("budget" if get("stopped", False) else None)
    out["reason"] = str(reason) if isinstance(reason, str) and reason else None
    return out


REASON_WORDS = {"plan_unusable": "出题计划没定下来", "quiz_failed": "每道题都没通过检查", "mimic_empty": "要仿的题都带图，仿不了",
                "topic_required": "没有主题", "cap": "今天的辅导额度用完了", "budget": "到了这一批的上限"}


# ---------------------------------------------------------------- the tool


class PracticeQuestionsTool(BaseTool):
    """Generate a short practice set in the chat; ends the turn."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="practice_questions",
            description=(
                "Make a short practice set (1-5 questions) for the student and END the turn: the system writes the "
                "questions, checks their answers and shows them one by one as answer cards (the student answers "
                "on the cards; the system grades). Use it only when the student asks to practise. topic: what to "
                "practise. When the student typed a problem and wants questions like it, ALWAYS pass "
                "mimic_message_id: 0 means the student's current message (or their latest problem), and the system "
                "reads the problem itself; never retell the problem in topic. Like library questions: "
                "mimic_question_ids (ids from library_questions). Never write the questions or answers in your text."
            ),
            parameters=[
                ToolParameter(name="topic", type="string", required=False, nullable=True,
                              description="the topic or skill to practise, e.g. 等差数列求和"),
                ToolParameter(name="count", type="integer", required=False, nullable=True, minimum=1,
                              maximum=COUNT_MAX, description="how many questions (default 3)"),
                ToolParameter(name="question_types", type="array", required=False, nullable=True,
                              items={"type": "string", "enum": list(QUESTION_TYPES)},
                              description="wanted types: choice, true_false, fill_in_blank, short_answer, written"),
                ToolParameter(name="difficulty", type="string", required=False, nullable=True,
                              enum=list(DIFFICULTIES), description="easy / medium / hard"),
                ToolParameter(name="mimic_question_ids", type="array", required=False, nullable=True,
                              items={"type": "integer"}, max_items=MIMIC_MAX,
                              description="library question ids to make similar questions to"),
                ToolParameter(name="mimic_message_id", type="integer", required=False, nullable=True, minimum=0,
                              description="the student's message holding a problem to make similar questions to: 0 = "
                                          "the student's current message (or latest problem); else that message's "
                                          "id"),
            ],
        )

    def request_of(self, env: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
        """The ``PracticeRequest`` (as a dict) for these arguments; raises :class:`Refused`."""
        topic = " ".join(str(kwargs.get("topic") or "").split())[:TOPIC_MAX]
        request: dict[str, Any] = {"mode": "custom", "count": _count(kwargs.get("count"))}
        qtypes = _types(kwargs.get("question_types"))
        if qtypes:
            request["question_types"] = qtypes
        diff = _difficulty(kwargs.get("difficulty"))
        if diff in DIFFICULTIES:
            request["difficulty"] = diff
        ids = _ids(kwargs.get("mimic_question_ids"))
        mid = kwargs.get("mimic_message_id")
        if mid is not None and not isinstance(mid, bool):
            try:
                mid = int(mid)
                if mid == CURRENT_MESSAGE:
                    mid = current_problem_message(env)
                ids = [message_question(env.deps, env.session_id, mid)]
            except (TypeError, ValueError):
                raise Refused("no_message", "mimic_message_id 要是学生消息的 id（0 = 学生刚发的这条）。") from None
        if ids:
            request.update(mode="mimic", question_ids=ids)
        elif not topic:
            raise Refused("topic_required", "要出练习题，先给一个主题（topic），或者给要仿的题。")
        if topic:
            request["topic"] = topic
        return request

    async def execute(self, **kwargs: Any) -> ToolResult:
        env = current_env()
        if env is None or env.deps is None:
            return ToolResult(content=UNAVAILABLE_SAY, success=False, metadata={"summary": "出不了题"})
        if env.mode == "mastery":
            return ToolResult(content=MASTERY_SAY, success=False, metadata={"summary": "导学里不用这个"})
        run = _runtime()
        if run is None:
            log.warning("practice_questions: the practice runtime is not available")
            return ToolResult(content=UNAVAILABLE_SAY, success=False, metadata={"summary": "出不了题"})
        try:
            n = sets_today(env.deps, env.session_id)
            if n >= SESSION_DAILY_PRACTICE:
                raise Refused("daily_cap", CAP_SAY.format(n=n))
            request = self.request_of(env, kwargs)
        except Refused as r:
            log.info("practice_questions refused (%s)", r.code)
            return ToolResult(content=r.say, success=False, metadata={"summary": "没有出题", "refused": r.code})
        trace = exploration_trace(env.deps, env.session_id, request)
        try:
            got = _outcome(await run(request, trace))
        except Exception as exc:  # noqa: BLE001 - the model is told it failed, the turn goes on
            log.warning("practice_questions: run failed (%s)", type(exc).__name__)
            return ToolResult(content=NONE_SAY.format(reason="出题出了错"), success=False,
                              metadata={"summary": "没有出成", "practice": {"reason": "error"}})
        log.info("practice_questions: set %s, %d of %d (%s)", got["set_id"] or "-", got["completed"],
                 got["requested"], got["reason"] or "ok")
        meta = {"practice": got, "summary": f"出成 {got['completed']} 道" if got["completed"] else "没有出成"}
        if not got["completed"]:
            reason = REASON_WORDS.get(got["reason"] or "", "这次没出成")
            return ToolResult(content=NONE_SAY.format(reason=reason), success=False, metadata=meta)
        failed = f"（另有 {got['failed']} 道没通过检查，没有出）" if got["failed"] else ""
        return ToolResult(content=DONE_SAY.format(completed=got["completed"], failed=failed), terminate_turn=True,
                          metadata=meta)


__all__ = ["ENTRY", "PracticeQuestionsTool", "SESSION_DAILY_PRACTICE", "exploration_trace", "message_question",
           "sets_today"]
