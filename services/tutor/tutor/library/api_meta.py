"""``/api/library`` routes of v0.9b's metadata part (docs/V09-ARCH.md §9.1; WP9-F).

    GET    /topics?subject                 → TopicNode[]   the chapters of the topic tree(s) with subtrees and counts
    PATCH  /questions/{id}                 QuestionPatch → QuestionDetail   (qtype, tags_add / tags_remove, difficulty)
    GET    /questions/{id}/similar         → SimilarQuestion[]   same ones first, then near ones by score (at most 40)

Errors: 404 unknown question, 422 unknown topic id (``detail = {reason: "unknown_topic", message}``). Writes are covered
by ``LocalOnly``. A removal (``tags_remove``) is stored as a ``user`` tag of weight 0: it hides the topic from then on
and no reindex adds it back. After a change the question's search row is rewritten (``indexing.after_questions_changed``
re-runs the derived steps, which keep every ``user`` row). Nothing here logs question text or topic names.

Mounted next to ``build_library_router`` (``tutor.app``): ``app.include_router(build_meta_router(library))``.
"""

from __future__ import annotations

import time

from contracts.library import QuestionDetail, QuestionPatch, SimilarQuestion, TopicNode
from fastapi import APIRouter, HTTPException

from . import dedup, indexing, tags


def _err(status: int, reason: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"reason": reason, "message": message})


def build_meta_router(lib) -> APIRouter:
    router = APIRouter(prefix="/api/library")
    store = lib.store

    @router.get("/topics", response_model=list[TopicNode], response_model_exclude_none=True)
    def topics(subject: str | None = None) -> list[TopicNode]:
        with lib.db.connect() as conn:
            cnt = tags.counts(conn)
        return tags.tree_nodes(subject, cnt)

    def question_or_404(qid: int) -> None:
        if store.question_row(qid) is None:
            raise _err(404, "no_question", "没有这道题")

    @router.patch("/questions/{qid}", response_model=QuestionDetail)
    def patch_question(qid: int, patch: QuestionPatch) -> QuestionDetail:
        question_or_404(qid)
        fields = patch.model_fields_set
        with lib.db.connect() as conn:
            if "qtype" in fields:
                conn.execute("UPDATE questions SET qtype = ?, updated_at = ? WHERE id = ?", (patch.qtype, time.time(), qid))
            if "difficulty" in fields:
                conn.execute("UPDATE questions SET difficulty_set = ?, updated_at = ? WHERE id = ?",
                             (patch.difficulty, time.time(), qid))
            if "tags_add" in fields or "tags_remove" in fields:
                try:
                    tags.set_user_tags(conn, qid, patch.tags_add or (), patch.tags_remove or ())
                except tags.TopicError as exc:
                    raise _err(422, "unknown_topic", "不认识的考点") from exc
            if fields:
                indexing.after_questions_changed(conn, [qid])
        detail = store.question_detail(qid)
        if detail is None:
            raise _err(404, "no_question", "没有这道题")
        with lib.db.connect() as conn:
            return dedup.fill_detail(conn, detail)

    @router.get("/questions/{qid}/similar", response_model=list[SimilarQuestion])
    def similar(qid: int) -> list[SimilarQuestion]:
        question_or_404(qid)
        with lib.db.connect() as conn:
            return dedup.similar_list(conn, qid, limit=2 * dedup.NEAR_CAP)

    return router
