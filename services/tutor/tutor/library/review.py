"""Review of a paper's split, the tutor side (docs/V09-ARCH.md §3.7, §7.4, §9.1; WP9-I; contracts in
``contracts.library``: ``SplitEdit``, ``SplitEditRequest``, ``SplitEditApply``, ``SplitUndo``; handoff
docs/handoff/V09-I0.md and V09-I.md).

``Review`` (one per ``LibraryService``) keeps the split revisions of ``library.db`` and the questions in step with them:

* ``edit(pid, SplitEditRequest)``: optimistic concurrency on ``papers.split_rev`` (409 ``split_rev_changed``), the
  edits applied by ingest (``POST /papers/{pid}/edit``; a pasted-text paper has no pages, so its ``merge`` /
  ``relabel`` / ``confirm`` are applied here and the other edits are 422 ``bad_edit``), the questions that changed
  recropped, then one transaction: the revision (``MAX(rev) + 1``, ``author = user``), its ``split_edits`` row (always
  after the revision: ``split_revisions`` rows are never replaced here), the paper made current on it, the question
  rows brought in line, the revisions beyond ``SPLIT_KEEP`` pruned (never the current one, nor the one it was made
  from, so one undo always works).
* ``undo(pid, SplitUndo)``: back to the current revision's ``base_rev`` (422 ``nothing_to_undo`` when it has none or
  it was pruned). Only ``papers.split_rev`` moves; the revision undone stays, and the next edit takes ``MAX(rev) + 1``.
  The questions that differ are recropped, and since a material id comes from its picture they get their old ids back.
* ``adopted(pid, before, plan)``: a revision written by someone else (the model pass, ``assist.run_assist``) is made
  the questions' truth the same way.

Question rows follow the plan by key: ``questions.ord`` is the index in the current plan's ``questions``, so the row of
key ``k`` is found through the plan it was written for. A key that stays keeps its row (id, tags, session, lesson); a
new key gets a new row; a key that is gone takes its row with it (sessions lose the soft reference). Only questions
whose regions, masks, answer lines or figures changed are recropped. When a question's text changes (its ``qkey``, or
the text itself when it has no key) its lesson is unlinked: ``lesson_id`` NULL, badge 「未备」, ``answer_check`` NULL,
its session no longer points at it and its queued / running prep job is cancelled; the old lesson is left to the
prune. A question whose text did not change keeps its lesson. A question without a lesson whose material (or text)
already has one (undo back to it, the same picture again) is linked to it.

Logs carry ids, revision numbers and counts only, never question text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from contracts.library import (REVIEW_BELOW, SPLIT_KEEP, PageLayout, QueueCancel, SplitAnswer, SplitEditApply,
                               SplitEditRequest, SplitPart, SplitPlan, SplitQuestion, SplitUndo)

from ..prep.store import LESSON_ID, lesson_id_for
from . import indexing
from .imports import IngestError
from .store import qkey_of

log = logging.getLogger("tutor.library")

TEXT_OPS = frozenset({"merge", "relabel", "confirm"})  # the edits a pasted-text paper (no pages) can take


class ReviewError(Exception):
    """An HTTP-facing refusal: ``status``, ``reason`` (code) and a user message without question text."""

    def __init__(self, status: int, reason: str, message: str) -> None:
        super().__init__(reason)
        self.status, self.reason, self.message = status, reason, message


def _crop_key(q: SplitQuestion) -> str:
    """What the question material depends on: same value = the same picture, no recrop."""
    return json.dumps([[r.model_dump(mode="json") for r in q.regions], [m.model_dump(mode="json") for m in q.masks],
                       q.answer_lines, q.figures], sort_keys=True)


def _row_key(q: SplitQuestion) -> str:
    """Everything a question row is made of (not its confidence)."""
    return q.model_dump_json(exclude={"confidence", "flags"})


def text_changed(old_text: str, new_text: str) -> bool:
    a, b = qkey_of(old_text), qkey_of(new_text)
    if a is None and b is None:
        return (old_text or "").strip() != (new_text or "").strip()
    return a != b


# ---------------------------------------------------------------- pasted-text papers


def apply_text_edits(plan: SplitPlan, edits: list, rev: int) -> SplitPlan:
    """``merge``, ``relabel`` and ``confirm`` on a plan without pages (a pasted paper); anything else, or an edit that
    does not apply, is ``ReviewError(422, "bad_edit")`` naming its index."""
    qs = [q.model_copy(deep=True) for q in plan.questions]
    pages = {p.n: p.model_copy(deep=True) for p in plan.pages}
    sections = {s.ord for s in plan.sections}

    def bad(i: int, what: str) -> ReviewError:
        return ReviewError(422, "bad_edit", f"第 {i + 1} 条操作用不上：{what}")

    def find(i: int, key: str) -> int:
        for k, q in enumerate(qs):
            if q.key == key:
                return k
        raise bad(i, f"没有题 {key}")

    for i, e in enumerate(edits):
        if e.op not in TEXT_OPS:
            raise bad(i, "粘贴的卷没有页面，只能合并、改号、确认")
        if e.op == "merge":
            a, b = find(i, e.question), find(i, e.next)
            if b != a + 1:
                raise bad(i, f"{e.next} 不是紧接在 {e.question} 后面的题")
            qa, qb = qs[a], qs[b]
            shift = len(qa.text) + 1 if qa.text else 0
            text = f"{qa.text}\n{qb.text}" if qa.text else qb.text
            parts = list(qa.parts) + [SplitPart(label=p.label, c0=p.c0 + shift, c1=p.c1 + shift) for p in qb.parts]
            answer = qa.answer
            if answer is None:
                answer = qb.answer
            elif qb.answer is not None:
                answer = SplitAnswer(text=f"{qa.answer.text}\n{qb.answer.text}", source=qa.answer.source,
                                     lines=list(dict.fromkeys(qa.answer.lines + qb.answer.lines)))
            qs[a] = qa.model_copy(update={"text": text, "parts": parts, "options": list(qa.options) + list(qb.options),
                                          "answer": answer, "flags": sorted(set(qa.flags) | set(qb.flags))})
            del qs[b]
        elif e.op == "relabel":
            k = find(i, e.question)
            given = e.model_fields_set - {"op", "question"}
            if "section" in given and e.section is not None and e.section not in sections:
                raise bad(i, f"没有第 {e.section} 个大题")
            qs[k] = qs[k].model_copy(update={f: getattr(e, f) for f in given})
        else:  # confirm
            missing = [n for n in e.pages if n not in pages]
            if missing:
                raise bad(i, f"没有第 {missing[0] + 1} 页")
            for n in e.pages:
                pages[n] = pages[n].model_copy(update={"confidence": 1.0, "flags": [f for f in pages[n].flags
                                                                                     if f == "failed"]})
    return plan.model_copy(update={"rev": rev, "author": "user", "base_rev": plan.rev, "questions": qs,
                                   "pages": [pages[p.n] for p in plan.pages]})


# ---------------------------------------------------------------- the service


@dataclass
class _Outcome:
    changed: list[int] = field(default_factory=list)  # rows written (new or changed): question events
    deleted: list[int] = field(default_factory=list)
    unlinked: list[int] = field(default_factory=list)
    watch: list[str] = field(default_factory=list)  # lessons linked here that are being prepared


class Review:
    def __init__(self, lib: Any) -> None:
        """``lib``: the ``LibraryService`` (``db``, ``store``, ``events``, ``ingest``, ``lessons``, ``sessions``,
        ``runner``, ``watcher``; ``queue`` once WP9-G's queue is attached)."""
        self.lib = lib
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, pid: str) -> asyncio.Lock:
        return self._locks.setdefault(pid, asyncio.Lock())

    # ---------------------------------------------------------------- reads

    def plan(self, pid: str) -> SplitPlan:
        plan = self.lib.store.split(pid)
        if plan is None:
            raise ReviewError(404, "no_split", "这份卷还没有切分")
        return plan

    def page_lines(self, pid: str, n: int) -> dict[str, Any]:
        """The lines and figures of one page (``layout/<n>.json``) for the review page: id, box, class and text of
        each line, id and box of each figure. Coordinates are page-normalised like everything in the plan."""
        path = Path(self.lib.runner.paper_dir(pid)) / "layout" / f"{n}.json"
        if n < 0 or not path.is_file():
            raise ReviewError(404, "no_page", "没有这一页")
        lay = PageLayout.model_validate_json(path.read_text(encoding="utf-8"))
        lines = []
        for ln in lay.lines:
            xs, ys = ln.quad[0::2], ln.quad[1::2]
            rect = [round(v, 5) for v in (min(xs), min(ys), max(xs), max(ys))]
            lines.append({"id": ln.id, "rect": rect, "kind": ln.kind, "text": ln.text})
        return {"page": lay.page, "w": lay.w, "h": lay.h, "lines": lines,
                "figures": [{"id": f.id, "rect": list(f.rect)} for f in lay.figures]}

    def _paper(self, pid: str) -> dict[str, Any]:
        row = self.lib.store.paper_row(pid)
        if row is None:
            raise ReviewError(404, "no_paper", "没有这份试卷")
        if row["status"] == "importing":
            raise ReviewError(409, "importing", "这份试卷还在导入，导入完再校对")
        return row

    @staticmethod
    def _check_rev(row: dict[str, Any], base_rev: int) -> None:
        if row["split_rev"] != base_rev:
            raise ReviewError(409, "split_rev_changed", "切分已经被改过了，页面会重新读一遍")

    def _next_rev(self, pid: str) -> int:
        with self.lib.db.connect() as conn:
            r = conn.execute("SELECT COALESCE(MAX(rev), 0) FROM split_revisions WHERE paper_id = ?", (pid,)).fetchone()
        return int(r[0]) + 1

    # ---------------------------------------------------------------- edit / undo / adopt

    async def edit(self, pid: str, req: SplitEditRequest) -> SplitPlan:
        async with self._lock(pid):
            row = self._paper(pid)
            self._check_rev(row, req.base_rev)
            old = self.plan(pid)
            rev = self._next_rev(pid)
            if row["source"] == "upload":
                new = await self._ingest_edit(pid, old, req, rev)
            else:
                new = apply_text_edits(old, req.edits, rev)
            edits_json = json.dumps([e.model_dump(mode="json") for e in req.edits], ensure_ascii=False)
            out = await self._commit(pid, row, old, new, insert=edits_json)
        self._after(pid, out)
        log.info("paper %s split revision %d from %d (%d edit(s); %d changed, %d removed, %d unlinked)", pid, new.rev,
                 old.rev, len(req.edits), len(out.changed), len(out.deleted), len(out.unlinked))
        return new

    async def undo(self, pid: str, req: SplitUndo) -> SplitPlan:
        async with self._lock(pid):
            row = self._paper(pid)
            self._check_rev(row, req.base_rev)
            cur = self.plan(pid)
            base = cur.base_rev
            if base is None:
                with self.lib.db.connect() as conn:
                    r = conn.execute("SELECT base_rev FROM split_edits WHERE paper_id = ? AND rev = ?",
                                     (pid, cur.rev)).fetchone()
                base = r[0] if r is not None else None
            target = None
            if base is not None:
                with self.lib.db.connect() as conn:
                    r = conn.execute("SELECT plan_json FROM split_revisions WHERE paper_id = ? AND rev = ?",
                                     (pid, base)).fetchone()
                target = SplitPlan.model_validate_json(r[0]) if r is not None else None
            if target is None:
                raise ReviewError(422, "nothing_to_undo", "没有可以撤销的修订")
            out = await self._commit(pid, row, cur, target, insert=None)
        self._after(pid, out)
        log.info("paper %s split undone: revision %d back to %d", pid, cur.rev, target.rev)
        return target

    async def adopted(self, pid: str, before: SplitPlan | None, plan: SplitPlan) -> None:
        """``plan`` is already the paper's current revision (written by the model pass): bring the questions, the
        paper status and the page view in line with it. Nothing to do when the revision did not change."""
        if before is None or plan.rev == before.rev:
            return
        async with self._lock(pid):
            row = self.lib.store.paper_row(pid)
            if row is None or row["split_rev"] != plan.rev:
                return
            out = await self._commit(pid, row, before, plan, insert=None, current=plan.rev)
        self._after(pid, out)
        log.info("paper %s model split revision %d adopted (%d changed, %d removed)", pid, plan.rev, len(out.changed),
                 len(out.deleted))

    async def _ingest_edit(self, pid: str, old: SplitPlan, req: SplitEditRequest, rev: int) -> SplitPlan:
        """``POST /papers/{pid}/edit`` of ingest; its 422 ``bad_edit`` message (indices, keys, line ids) is kept."""
        ingest = self.lib.ingest
        body = SplitEditApply(plan=old, edits=req.edits, rev=rev)
        try:
            r = await ingest.client().post(f"{ingest.base_url}/papers/{pid}/edit", content=body.model_dump_json(),
                                           headers={"content-type": "application/json"})
        except httpx.HTTPError:
            raise ReviewError(502, "ingest_unavailable", "连不上 ingest 服务") from None
        if r.status_code >= 400:
            detail: Any = None
            try:
                detail = r.json().get("detail")
            except ValueError:
                pass
            if isinstance(detail, dict) and detail.get("reason") == "bad_edit":
                i = detail.get("index")
                where = f"第 {int(i) + 1} 条操作用不上" if isinstance(i, int) else "有一条操作用不上"
                msg = str(detail.get("message") or "")
                raise ReviewError(422, "bad_edit", f"{where}（{msg.split(': ', 1)[-1][:120]}）")
            reason = detail.get("reason") if isinstance(detail, dict) else None
            raise ReviewError(502 if r.status_code >= 500 else 422, str(reason or "ingest_error")[:40],
                              "ingest 没有应用这些操作")
        try:
            return SplitPlan.model_validate_json(r.content)
        except ValueError:
            raise ReviewError(502, "ingest_bad_answer", "ingest 的回答不对") from None

    async def _crops(self, pid: str, row: dict[str, Any], old: SplitPlan, new: SplitPlan
                     ) -> dict[str, tuple[str | None, str | None]]:
        """``key → (material id, fig hash)`` of the questions of ``new`` that must be cropped again (new key, or a
        different picture). A pasted paper has no pictures: nothing."""
        if row["source"] != "upload":
            return {}
        before = {q.key: _crop_key(q) for q in old.questions}
        out: dict[str, tuple[str | None, str | None]] = {}
        failed = 0
        for q in new.questions:
            if before.get(q.key) == _crop_key(q) or not q.regions:
                if not q.regions and q.key not in before:
                    out[q.key] = (None, None)
                continue
            try:
                res = await self.lib.ingest.crop(pid, q)
                out[q.key] = (res.material_id, res.fig_hash)
            except IngestError as e:
                failed += 1
                out[q.key] = (None, None)
                log.info("paper %s question %s: crop failed (%s)", pid, q.key, e.reason)
        if failed:
            log.info("paper %s: %d crop(s) failed after a review edit", pid, failed)
        return out

    async def _commit(self, pid: str, row: dict[str, Any], old: SplitPlan, new: SplitPlan, *, insert: str | None,
                      current: int | None = None) -> _Outcome:
        """Crop what changed, then one transaction: (``insert``: the new revision and its ``split_edits`` row,
        ``insert`` being the edits' JSON), the paper on ``new``, the question rows, the prune."""
        crops = await self._crops(pid, row, old, new)
        expect = row["split_rev"] if current is None else current
        out = _Outcome()
        now = time.time()
        with self.lib.db.connect() as conn:
            cur = conn.execute("SELECT split_rev FROM papers WHERE id = ?", (pid,)).fetchone()
            if cur is None or cur[0] != expect:
                raise ReviewError(409, "split_rev_changed", "切分已经被改过了，页面会重新读一遍")
            if insert is not None:
                conn.execute("INSERT INTO split_revisions (paper_id, rev, author, plan_json, created_at)"
                             " VALUES (?, ?, ?, ?, ?)", (pid, new.rev, new.author, new.model_dump_json(), now))
                conn.execute("INSERT INTO split_edits (paper_id, rev, base_rev, edits_json, created_at)"
                             " VALUES (?, ?, ?, ?, ?)", (pid, new.rev, old.rev, insert, now))
            self._activate(conn, pid, new, now)
            self._rows(conn, pid, old, new, crops, now, out)
            # the newest SPLIT_KEEP stay, and always the current one and the one it was made from (one undo)
            conn.execute("DELETE FROM split_revisions WHERE paper_id = ? AND rev != ? AND rev != ? AND rev NOT IN"
                         " (SELECT rev FROM split_revisions WHERE paper_id = ? ORDER BY rev DESC LIMIT ?)",
                         (pid, new.rev, new.base_rev or new.rev, pid, SPLIT_KEEP))
            nq = conn.execute("SELECT COUNT(*) FROM questions WHERE paper_id = ?", (pid,)).fetchone()[0]
            status = row["status"]
            if status in ("review", "ready"):
                low = conn.execute("SELECT COUNT(*) FROM pages WHERE paper_id = ? AND status = 'done' AND confidence"
                                   " IS NOT NULL AND confidence < ?", (pid, REVIEW_BELOW)).fetchone()[0]
                if row["source"] != "upload":
                    low = sum(1 for p in new.pages if p.confidence < REVIEW_BELOW)
                status = "review" if nq == 0 or low else "ready"
            conn.execute("UPDATE papers SET status = ?, updated_at = ? WHERE id = ?", (status, now, pid))
            indexing.after_questions_changed(conn, out.changed + out.deleted)
        return out

    @staticmethod
    def _activate(conn, pid: str, plan: SplitPlan, now: float) -> None:
        """The paper on ``plan`` (as ``store.save_split`` does, without writing the revision row)."""
        conn.execute("DELETE FROM sections WHERE paper_id = ?", (pid,))
        for s in plan.sections:
            conn.execute("INSERT INTO sections (paper_id, ord, label, qtype, score_each) VALUES (?, ?, ?, ?, ?)",
                         (pid, s.ord, s.label, s.qtype, s.score_each))
        for p in plan.pages:
            conn.execute("UPDATE pages SET confidence = ? WHERE paper_id = ? AND n = ?", (p.confidence, pid, p.n))
        conn.execute("UPDATE papers SET split_rev = ?, updated_at = ? WHERE id = ?", (plan.rev, now, pid))

    def _known_lesson(self, material_id: str | None, text: str) -> tuple[str, str, str | None] | None:
        """A lesson that already exists for this material (or text): ``(lesson id, prep, reason)``."""
        if not material_id and not (text or "").strip():
            return None
        lid = lesson_id_for(material_id, None if material_id else text.strip())
        if not LESSON_ID.fullmatch(lid) or self.lib.lessons.get(lid) is None:
            return None
        prep_of = self.lib.store.prep_of
        prep, reason = prep_of(lid) if prep_of is not None else ("none", None)
        return lid, prep, reason

    def _rows(self, conn, pid: str, old: SplitPlan, new: SplitPlan, crops: dict[str, tuple[str | None, str | None]],
              now: float, out: _Outcome) -> None:
        rows = {r["ord"]: dict(r) for r in conn.execute("SELECT * FROM questions WHERE paper_id = ?", (pid,))}
        by_key: dict[str, dict[str, Any]] = {}
        for i, q in enumerate(old.questions):
            if i in rows:
                by_key[q.key] = rows.pop(i)
        strays = sorted(rows.values(), key=lambda r: r["ord"])  # rows no plan question maps to (a cut-short import)
        old_q = {q.key: q for q in old.questions}
        new_keys = {q.key for q in new.questions}
        conn.execute("UPDATE questions SET ord = -1 - ord WHERE paper_id = ?", (pid,))
        for key, r in by_key.items():
            if key not in new_keys:
                conn.execute("DELETE FROM questions WHERE id = ?", (r["id"],))
                out.deleted.append(r["id"])
        for j, q in enumerate(new.questions):
            r = by_key.get(q.key)
            material, fig = crops.get(q.key, (r["material_id"], r["fig_hash"]) if r is not None else (None, None))
            if r is not None and q.key not in crops and _row_key(q) == _row_key(old_q[q.key]):
                conn.execute("UPDATE questions SET ord = ?, split_rev = ? WHERE id = ?", (j, new.rev, r["id"]))
                continue
            fields: dict[str, Any] = {
                "ord": j, "label": q.label, "section_ord": q.section, "qtype": q.qtype, "score": q.score,
                "text": q.text, "qkey": qkey_of(q.text), "has_figure": int(bool(q.figures)), "fig_hash": fig,
                "material_id": material, "answer_known": int(q.answer is not None), "split_rev": new.rev,
                "updated_at": now}
            lesson = r["lesson_id"] if r is not None else None
            if r is not None and lesson and text_changed(r["text"], q.text):
                fields.update(lesson_id=None, prep="none", prep_reason=None, answer_check=None)
                out.unlinked.append(r["id"])
                lesson = None
            if not lesson:
                known = self._known_lesson(material, q.text)
                if known is not None:
                    fields.update(lesson_id=known[0], prep=known[1], prep_reason=known[2])
                    if known[1] in ("running", "queued"):
                        out.watch.append(known[0])
            if r is None:
                fields.update(paper_id=pid, created_at=now)
                cols = ", ".join(fields)
                cur = conn.execute(f"INSERT INTO questions ({cols}) VALUES ({', '.join('?' * len(fields))})",
                                   tuple(fields.values()))
                qid = int(cur.lastrowid)
            else:
                qid = r["id"]
                conn.execute(f"UPDATE questions SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                             (*fields.values(), qid))
                conn.execute("DELETE FROM question_parts WHERE question_id = ?", (qid,))
                conn.execute("DELETE FROM question_opts WHERE question_id = ?", (qid,))
                conn.execute("DELETE FROM answers WHERE question_id = ?", (qid,))
            for i, part in enumerate(q.parts):
                conn.execute("INSERT INTO question_parts (question_id, ord, label, c0, c1) VALUES (?, ?, ?, ?, ?)",
                             (qid, i, part.label, part.c0, part.c1))
            for opt in q.options:
                conn.execute("INSERT OR REPLACE INTO question_opts (question_id, label, text) VALUES (?, ?, ?)",
                             (qid, opt.label, opt.text))
            if q.answer is not None:
                conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, ?, ?)",
                             (qid, q.answer.text, q.answer.source))
            out.changed.append(qid)
        for k, r in enumerate(strays):
            conn.execute("UPDATE questions SET ord = ? WHERE id = ?", (len(new.questions) + k, r["id"]))

    def _after(self, pid: str, out: _Outcome) -> None:
        """Outside the transaction: sessions, the queue, the watcher and the page's events."""
        lib = self.lib
        gone = out.deleted + out.unlinked
        if gone:
            try:
                lib.sessions.clear_questions(gone)
            except Exception as exc:  # noqa: BLE001 - the soft reference is only a convenience
                log.warning("clearing sessions of reviewed questions failed (%s)", type(exc).__name__)
        queue = getattr(lib, "queue", None)
        if out.unlinked and queue is not None:
            try:
                queue.cancel(QueueCancel(question_ids=out.unlinked))
            except Exception as exc:  # noqa: BLE001
                log.warning("cancelling prep of reviewed questions failed (%s)", type(exc).__name__)
        for lid in out.watch:
            lib.watcher.watch(lid)
        for qid in out.changed:
            state = lib.store.question_state(qid)
            if state is not None:
                lib.events.publish("question", state)
        lib.events.paper(lib.store, pid)
