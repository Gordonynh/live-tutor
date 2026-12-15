"""WP10-A: the evidence sink (V10-ARCH §3.3): background writes, a bounded queue, failures kept inside."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from tutor.learner.db import LearnerDB
from tutor.learner.evidence import QuestionInfo
from tutor.learner.learners import LearnerService
from tutor.learner.sink import EvidenceSink, MemorySink


class Lookup:
    def chat_question(self, chat):
        return None

    def find(self, *, question_id=None, lesson_id=None):
        return QuestionInfo()


@pytest.fixture
def service(tmp_path) -> LearnerService:
    return LearnerService(LearnerDB(tmp_path / "learner.db"), Lookup())


def lesson(sink, conn="c1", **study):
    sink.study(conn, lesson_id="p01", learner=study.get("learner"), chat=study.get("chat"), ts=1.0)
    sink.ask(conn, turn=1, stanza="b1", stanza_kind="idea", in_poll=False, answer_by="qa", mode="voice",
             words="<b>为什么</b>\x07" + "长" * 400, ts=2.0)
    sink.check(conn, poll_id="k1", stanza="b1", stanza_kind="idea", poll_kind="open", outcome="right", tries=1,
               answer_ms=1200, pick=None, ts=3.0)
    sink.play(conn, seen=["b1"], furthest="b1", finished=False, replays=0, skipped=[], read_skipped=None, rate=None,
              listen_ms=800, ts=4.0)


def kinds(service):
    with service.db.connect() as conn:
        return [r[0] for r in conn.execute("SELECT kind FROM evidence ORDER BY seq")]


def test_writes_in_the_background_with_cleaned_words(service):
    sink = EvidenceSink(service)
    lesson(sink)
    assert sink.flush()
    assert kinds(service) == ["study", "ask", "check", "play"]
    with service.db.connect() as conn:
        words = conn.execute("SELECT words FROM evidence WHERE kind = 'ask'").fetchone()[0]
    assert words.startswith("＜b＞为什么＜/b＞") and "\x07" not in words and len(words) == 300
    assert threading.current_thread() is not sink._thread
    sink.close()


def test_a_reconnect_reuses_the_connection_key_within_the_window(service):
    sink = EvidenceSink(service)
    lesson(sink, "c1")
    lesson(sink, "c2")  # the same (learner, chat, lesson) right after: same key, nothing new
    assert sink.flush()
    assert len(kinds(service)) == 4
    sink.reuse_s = 0
    lesson(sink, "c3")
    assert sink.flush()
    assert len(kinds(service)) == 8


def test_a_full_queue_drops_the_oldest(service):
    sink = EvidenceSink(service, maxsize=2)
    gate = threading.Event()
    real = service.write
    service.write = lambda items: (gate.wait(5), real(items))[1]
    sink.study("c1", lesson_id="p01", learner=None, chat=None)  # taken by the writer, which then waits
    for i in range(10):
        sink.ask("c1", turn=i, mode="typed", words="x")
    gate.set()
    assert sink.flush()
    assert sink.stats["dropped"] >= 7


def test_write_errors_are_counted_and_logged_by_code(service, caplog):
    sink = EvidenceSink(service)
    service.write = lambda items: (_ for _ in ()).throw(sqlite3.OperationalError("attempt to write"))
    lesson(sink)
    assert sink.flush()
    assert sink.stats["failed"] == 4 and "write failed (OperationalError)" in caplog.text
    assert "为什么" not in caplog.text


def test_events_without_a_study_are_dropped(service):
    sink = EvidenceSink(service)
    sink.ask("nobody", turn=1, mode="typed")
    assert sink.flush() and kinds(service) == []


def test_memory_sink_records_calls():
    m = MemorySink()
    lesson(m)
    assert [c[0] for c in m.calls] == ["study", "ask", "check", "play"]
