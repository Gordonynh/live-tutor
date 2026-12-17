"""The chat's problems in the library (docs/V09-ARCH.md §4.2, Q2; WP9-B).

Every problem sent in chat becomes a question of the virtual paper 「零散题目」 (``source = chat``), so all problems
can be found in one place:

* ``import_sessions``: once per library (``meta`` flag ``imported_sessions``, like ``sessions.db``'s
  ``imported_lessons``), the sessions that existed before the library are added, oldest first. A session whose
  ``question_id`` points at no question (a library file that was deleted) is added again.
* ``chat_hook``: ``SessionStore.on_create`` for the sessions made after that.
* ``fill_texts``: a photo problem's question has the material's recognised text filled in, best effort: from ingest,
  or from the golden fixture's index for a sample material (the question stays without text when ingest is down).

Logs carry counts only.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from ..sessions.store import SessionStore
from .store import LibraryStore

log = logging.getLogger("tutor.library")

IMPORT_KEY = "imported_sessions"


def import_sessions(store: LibraryStore, sessions: SessionStore) -> int:
    """The chat sessions as questions of 「零散题目」, once. Returns how many were added."""
    if store.db.meta_get(IMPORT_KEY) is not None:
        return 0
    known = store.question_ids()
    count = 0
    for row in sessions.problems():
        if row["question_id"] is not None and row["question_id"] in known:
            continue
        text, material_id = (row["text"] or "").strip(), row["material_id"]
        if not text and not material_id:  # a sample lesson opened from the list: no problem of the student's
            continue
        qid = store.chat_question(text, material_id, row["lesson_id"], now=row["created_at"])
        sessions.set_question(row["id"], qid)
        count += 1
    store.db.meta_set(IMPORT_KEY, str(int(time.time())))
    if count:
        log.info("added %d chat problem(s) to the library", count)
    return count


def chat_hook(store: LibraryStore, on_added: Callable[[int, str | None], None] | None = None
              ) -> Callable[[str, str | None, str | None, str | None], int | None]:
    """``SessionStore.on_create``: a new chat problem → a question of 「零散题目」; ``on_added(question id, lesson id)``
    then (the service starts the prep watcher and publishes the events)."""

    def hook(_session_id: str, lesson_id: str | None, text: str | None, material_id: str | None) -> int | None:
        qid = store.chat_question(text, material_id, lesson_id)
        if on_added is not None:
            on_added(qid, lesson_id)
        return qid

    return hook


PRACTICE_PAPER_ID = "pp000000000001"
PRACTICE_PAPER_TITLE = "聊天里出的练习题"
PRACTICE_SOURCE = "chat"  # contracts.PaperSource has upload | text | chat: a virtual paper is a chat paper


def practice_question(store: LibraryStore, text: str, lesson_id: str | None, now: float | None = None) -> int:
    """v1.3 (docs/V13-ARCH.md §4.7, §5.3; WP13-6): a practice problem the agent wrote and the student started a lesson
    on, as the next question of the virtual paper 「聊天里出的练习题」 (id ``PRACTICE_PAPER_ID``, made on first use).
    Its ``papers.source`` is ``chat`` like 「零散题目」 (the paper contract has no ``practice`` value), so
    ``library.exemplars.origin`` already keeps it out of the exemplar index and no subject / year is guessed."""
    from contracts.library import SplitQuestion

    now = time.time() if now is None else now
    with store.db.connect() as conn:
        if conn.execute("SELECT 1 FROM papers WHERE id = ?", (PRACTICE_PAPER_ID,)).fetchone() is None:
            conn.execute("INSERT INTO papers (id, title, source, sha, status, created_at, updated_at)"
                         " VALUES (?, ?, ?, NULL, 'ready', ?, ?)",
                         (PRACTICE_PAPER_ID, PRACTICE_PAPER_TITLE, PRACTICE_SOURCE, now, now))
        nxt = conn.execute("SELECT COALESCE(MAX(ord) + 1, 0) FROM questions WHERE paper_id = ?",
                           (PRACTICE_PAPER_ID,)).fetchone()[0]
    q = SplitQuestion(key=f"q{nxt + 1}", label=str(nxt + 1), qtype="other", text=(text or "").strip(), regions=[],
                      confidence=1.0)
    prep = "none"
    if lesson_id and store.prep_of is not None:
        try:
            prep = store.prep_of(lesson_id)[0]
        except Exception:  # noqa: BLE001
            prep = "none"
    return store.add_question(PRACTICE_PAPER_ID, nxt, q, None, 0, lesson_id=lesson_id, prep=prep, now=now)


async def fill_texts(store: LibraryStore, material_text: Callable) -> int:
    """Fill the text of the chat paper's photo questions from their materials. Returns how many were filled."""
    filled = 0
    for qid, material_id in store.chat_questions_without_text():
        text = await material_text(material_id)
        if text and text.strip():
            store.set_question_text(qid, text.strip())
            filled += 1
    if filled:
        log.info("filled the text of %d chat question(s)", filled)
    return filled
