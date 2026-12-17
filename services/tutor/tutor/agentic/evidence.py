"""The agent turns and the learner record (docs/V13-ARCH.md §4.3, §5.3, §6.3, §6.4; WP13-6).

* **Evidence** (:class:`AgentEvidence`): a check answer graded by code becomes a ``check`` evidence row (V10 §3.2
  quality: right = 1.0, wrong = 0.0 as ``reveal``), with its origin in the idempotency key: ``conn`` =
  ``agent:<session>``, ``ref`` / ``poll_id`` = ``chat:<question id>`` for a chat check card (``check_question``)
  or ``mastery:<question id>:<attempt>`` for a ``mastery_grade`` attempt (the guided-learning assessment sink,
  ``learning.seams.set_assessment_sink``). Only ``rule`` / ``kernel`` graded attempts are written: a model-graded
  answer never counts (§6.3). Topics: the session's library question for a chat check, the knowledge point's rule
  tags (``mastery_topic_meta.rule_tags``) for a mastery attempt. 「暂停记录」 is honoured; no answer text is kept.
  v1.4 (docs/V14-ARCH.md §5.3; WP14-3a): a code-graded ``practice`` card (a question of a practice set) is origin
  ``practice``: ``ref`` / ``poll_id`` = ``practice:<question id>``, topics from its library question
  (``library_question_id``: the generated question's tags) when it was stored. It never moves a guided-learning gate.
* **The ``<learner>`` block** (:meth:`AgentEvidence.memory_of`, the turn's ``memory_context``): the learner's block
  (``learner.recall.agent_block``: the session's question topics, else the mastery path's) and, when the session
  has a ready lesson, a ``<lesson>`` block with its title, problem and the kernel's verified facts, minus every line
  that would state the answer of a check question the student has not finished (§6.4 item 3).
* **``read_memory``** (:meth:`AgentEvidence.memory_reader`): the learner's active memory entries, read only.

Nothing here logs a question, an answer or an entry: ids, kinds and outcomes only.
"""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger("tutor.agentic")

LESSON_LINES = 8
LESSON_PROBLEM_CHARS = 300


class AgentEvidence:
    """``learners``: ``LearnerService`` (None: nothing is written or read); ``sessions``: ``SessionStore``;
    ``lessons``: ``LessonStore``; ``guard``: the ``LeakGuard`` (its pending-poll test filters the lesson block)."""

    def __init__(self, learners: Any, sessions: Any = None, lessons: Any = None, guard: Any = None) -> None:
        self.learners, self.sessions, self.lessons, self.guard = learners, sessions, lessons, guard

    # ------------------------------------------------------------ who

    def learner_of(self, session: dict[str, Any] | None) -> str | None:
        if self.learners is None:
            return None
        try:
            return self.learners.resolve((session or {}).get("learner_id"))
        except Exception:  # noqa: BLE001
            return None

    def _info(self, session: dict[str, Any], question_id: int | None = None) -> Any:
        from tutor.learner.evidence import QuestionInfo

        lookup = getattr(self.learners, "lookup", None)
        if lookup is None:
            return QuestionInfo()
        try:
            if question_id is not None:  # v1.4: a practice card's library question
                return lookup.find(question_id=question_id, lesson_id=None)
            return lookup.find(question_id=session.get("question_id"), lesson_id=session.get("lesson_id"))
        except Exception as exc:  # noqa: BLE001
            log.info("agent evidence: question lookup failed (%s)", type(exc).__name__)
            return QuestionInfo()

    # ------------------------------------------------------------ evidence

    def _write(self, lid: str, *, session_id: str, ref: str, outcome: str, poll_kind: str, info: Any,
               topics: list[Any] | None = None) -> bool:
        from contracts import EvidenceCheck

        from tutor.learner.evidence import check_quality
        from tutor.learner.ids import new_evidence_id

        if self.learners.settings(lid).paused:
            return False
        kept = "right" if outcome == "right" else "reveal"
        item = EvidenceCheck(kind="check", id=new_evidence_id(), learner_id=lid, ts=time.time(), session_id=session_id,
                             conn=f"agent:{session_id}", ref=ref[:120], poll_id=ref[:120], poll_kind=poll_kind,
                             outcome=kept, tries=1, quality=check_quality(kept, 1),
                             lesson_id=None, question_id=info.question_id, subject=info.subject,
                             topics=list(topics if topics is not None else info.topics)[:5])
        return bool(self.learners.write([item]))

    @staticmethod
    def origin_of(card: dict[str, Any]) -> str:
        """``practice`` for a question of a practice set (v1.4), else ``chat`` (a check card)."""
        return "practice" if card.get("kind") == "practice" else "chat"

    def record_check(self, session: dict[str, Any], card: dict[str, Any], secret: dict[str, Any], outcome: str) -> None:
        """A chat check card or a practice card graded by code (``CheckGrader``'s ``record``)."""
        lid = self.learner_of(session)
        if lid is None or outcome not in ("right", "wrong"):
            return
        origin = self.origin_of(card)
        if origin == "practice":
            from tutor.learner.evidence import QuestionInfo

            lqid = card.get("library_question_id")
            # not stored in the library: no question, no topics to credit
            info = self._info(session, lqid) if isinstance(lqid, int) and not isinstance(lqid, bool) else \
                QuestionInfo()
        else:
            info = self._info(session)
        wrote = self._write(lid, session_id=str(session["id"]), ref=f"{origin}:{card.get('question_id')}",
                            outcome=outcome, poll_kind="choice" if card.get("question_type") == "choice" else "open",
                            info=info)
        log.info("session %s: %s evidence %s (%s)", session.get("id"), origin, "written" if wrote else "skipped",
                 outcome)

    def _point_topics(self, path_id: str, point_id: str) -> list[Any]:
        from contracts import EvidenceTopic

        try:
            from tutor.agentic.learning.storage import LearningStore

            topic = LearningStore().get_topic(path_id)
        except Exception as exc:  # noqa: BLE001
            log.info("agent evidence: path topics not read (%s)", type(exc).__name__)
            return []
        tags = (getattr(getattr(topic, "metadata", None), "rule_tags", None) or {}).get(point_id) or []
        return [EvidenceTopic(topic_id=str(t), weight=1.0) for t in list(dict.fromkeys(tags))[:5]]

    async def assessment_sink(self, record: Any, item: dict[str, Any]) -> None:
        """``learning.seams`` assessment sink: every graded mastery attempt; only ``rule`` / ``kernel`` ones are
        written (§6.3)."""
        _ = item
        grader = str(getattr(record, "grader", "") or "")
        correct = getattr(record, "is_correct", None)
        if grader not in ("rule", "kernel") or correct is None or self.learners is None:
            return
        sid = str(getattr(record, "session_id", "") or "")
        session = self.sessions.get(sid) if self.sessions is not None and sid else None
        lid = self.learner_of(session or {})
        if lid is None:
            return
        from tutor.learner.evidence import QuestionInfo

        attempt = getattr(record, "attempt_id", "") or getattr(record, "attempt_count", 1)
        ref = f"mastery:{getattr(record, 'question_id', '')}:{attempt}"
        topics = self._point_topics(str(getattr(record, "mastery_path_id", "") or ""),
                                    str(getattr(record, "knowledge_point_id", "") or ""))
        qtype = str(getattr(record, "question_type", "") or "")
        wrote = self._write(lid, session_id=sid or "mastery", ref=ref, outcome="right" if correct else "wrong",
                            poll_kind="choice" if qtype in ("choice", "single_choice", "multiple_choice") else "open",
                            info=QuestionInfo(), topics=topics)
        log.info("mastery attempt evidence %s (%s, %s)", "written" if wrote else "skipped", grader,
                 "right" if correct else "wrong")

    # ------------------------------------------------------------ prompt blocks

    def topics_of(self, session: dict[str, Any]) -> tuple[int | None, list[str]]:
        from tutor.learner.recall import question_topics

        info = self._info(session)
        topics = question_topics(info.topics)
        if not topics and session.get("path_id"):
            try:
                from tutor.agentic.learning.storage import LearningStore

                topic = LearningStore().get_topic(str(session["path_id"]))
                meta = getattr(topic, "metadata", None)
                seen: list[str] = []
                for tags in (getattr(meta, "rule_tags", None) or {}).values():
                    seen += [t for t in tags if t not in seen]
                topics = seen[:3]
            except Exception as exc:  # noqa: BLE001
                log.info("agent evidence: path topics not read (%s)", type(exc).__name__)
        return info.question_id, topics

    def lesson_block(self, session: dict[str, Any]) -> str:
        """``<lesson>`` for a session whose lesson is ready: title, problem, verified facts; no pending answer."""
        lesson_id = session.get("lesson_id")
        if not lesson_id or self.lessons is None:
            return ""
        from tutor.learner.recall import as_data

        from .vetmarks import _problem_of, lesson_facts

        try:
            state = self.lessons.get(lesson_id)
            lesson = self.lessons.lesson(lesson_id) if state is not None and state.status == "ready" else None
        except (OSError, ValueError):
            lesson = None
        if lesson is None:
            return ""
        leaks = self.guard.pending(session) if self.guard is not None else None
        lines = [f"这节课：{as_data(lesson.title, 60)}", f"题目：{as_data(_problem_of(lesson), LESSON_PROBLEM_CHARS)}"]
        facts = []
        for fact in lesson_facts(self.lessons.folder(lesson_id)).values():
            name = getattr(fact, "bind", None) or getattr(fact, "name", "")
            if not name or not getattr(fact, "latex", ""):
                continue
            facts.append(f"- {as_data(name, 30)} = {as_data(fact.latex, 60)}")
        if facts:
            lines.append("课里核验过的结论（不得说成别的值）：")
            lines += facts[:LESSON_LINES]
        if leaks is not None:
            kept = []
            for ln in lines:
                try:
                    if leaks(ln):
                        continue
                except Exception:  # noqa: BLE001 - when in doubt, leave the line out
                    continue
                kept.append(ln)
            lines = kept
        return "<lesson>\n" + "\n".join(lines) + "\n</lesson>" if lines else ""

    def memory_of(self, session: dict[str, Any]) -> str:
        """The turn's ``memory_context``: ``<learner>`` (when there is anything to say) and ``<lesson>``."""
        parts: list[str] = []
        lid = self.learner_of(session)
        if lid is not None:
            from tutor.learner.recall import agent_block

            qid, topics = self.topics_of(session)
            leaks = self.guard.pending(session) if self.guard is not None else None
            try:
                block = agent_block(self.learners.db, lid, question_id=qid, lesson_id=session.get("lesson_id"),
                                    topics=topics, leaks=leaks)
            except Exception as exc:  # noqa: BLE001
                log.info("agent evidence: learner block failed (%s)", type(exc).__name__)
                block = None
            if block:
                parts.append(block)
        lesson = self.lesson_block(session)
        if lesson:
            parts.append(lesson)
        return "\n\n".join(parts)

    def memory_reader(self, session: dict[str, Any]) -> str:
        lid = self.learner_of(session)
        if lid is None:
            return ""
        from tutor.learner.recall import memory_text

        try:
            return memory_text(self.learners.db, lid)
        except Exception as exc:  # noqa: BLE001
            log.info("agent evidence: memory not read (%s)", type(exc).__name__)
            return ""


__all__ = ["AgentEvidence"]
