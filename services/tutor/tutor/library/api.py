"""``/api/library``: the question library's REST routes and event stream, v0.9a part (docs/V09-ARCH.md §9.1, §9.2;
WP9-B; contracts in ``contracts.library``, handoff docs/handoff/V09-0.md and V09-B.md).

    POST   /imports                      ImportCreate → ImportBatch
    POST   /imports/{bid}/files          multipart ``file`` (+ ``group``) → ImportItem; ≤ 100 MB (a photo ≤ 40 MB)
    POST   /imports/{bid}/text           ImportText → ImportItem
    POST   /imports/{bid}/start          → ImportBatch (the runner takes it in the background)
    GET    /imports/{bid}                → ImportBatch
    POST   /imports/{bid}/cancel         → ImportBatch
    GET    /papers?cursor&limit&subject&year&exam&status&source → PaperList
    GET    /papers/{pid}                 → PaperDetail
    PATCH  /papers/{pid}                 PaperPatch → PaperSummary
    DELETE /papers/{pid}                 → 204 (questions go; lessons stay for the TTL; sessions lose question_id)
    GET    /papers/{pid}/pages/{n}       → image/webp
    GET    /papers/{pid}/pages/{n}/lines → {page, w, h, lines: [{id, rect, kind, text}], figures: [{id, rect}]} (review)
    GET    /papers/{pid}/split           → SplitPlan (v0.9c, WP9-I: the current revision)
    PUT    /papers/{pid}/split           SplitEditRequest → SplitPlan; 409 split_rev_changed, 422 bad_edit (also
                                         POST /papers/{pid}/split/edit)
    POST   /papers/{pid}/split/undo      SplitUndo → SplitPlan; 409 split_rev_changed, 422 nothing_to_undo
    GET    /papers/{pid}/split/assist    → {available} (a model can serve the split pass: the button is on)
    POST   /papers/{pid}/split/assist    SplitAssist → SplitPlan (``library.assist.run_assist``; 409 assist_unavailable
                                         without a model, 501 when the module is not there)
    GET    /tag                          → {available, auto} (V09-FIX2: model tagging, §4.4; ``auto`` off by default)
    PATCH  /tag                          {auto} → {available, auto} (tag each import's questions without topics)
    POST   /tag                          {question_ids} | {paper_id} → {asked, tagged, rejected, skipped, stopped}
                                         (``library.assist.run_tag``, ≤ 200 questions, daily cap; 409 tag_unavailable
                                         without a task model)
    GET    /questions?find&subject&year_from&year_to&exam&qtype&topic&prep&has_figure&answer_known&paper&sort&cursor
           &limit → QuestionPage (the whole QuestionQuery: filters, full-text ``find``, hl / mode / capped / pieces)
    GET    /questions/{id}?answer=1      → QuestionDetail (the printed answer only with answer=1)
                                         v1.4 (WP14-2): a generated question's key (source gen, with its
                                         explanation) only once this learner (X-Learner) has done it — a graded card
                                         naming it as library_question_id; before that answer is null (「做过以后显示」).
                                         The 「生成」 filter: ``generated`` of QuestionQuery, ``GET /papers?source=gen``
    POST   /probe                        multipart `file` (a photo) → ProbeResult (how it splits; no paper is stored)
    POST   /questions/{id}/open          → QuestionOpen (the question's chat session, made on first open)
    POST   /questions/{id}/link          QuestionLink → QuestionState (attach a lesson started with POST /api/lessons)
    GET    /events                       SSE: import / paper / question

Errors: 404 unknown id, 409 wrong state, 413 too large, 422 bad input; ``detail = {reason, message}``. Writes are
covered by ``LocalOnly`` like every other route. Single process, no auth (DEPLOY). Nothing here logs question text,
answers, file names or titles.

``LibraryService`` holds the pieces (database, store, runner, events, prep watcher) and is ``app.state.library``;
WP9-G mounts its queue routes (``api_prep.py``) from it next to this router (see ``tutor.app``).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from contracts.library import (PAPER_MAX_BYTES, ImportBatch, ImportCreate, ImportItem, ImportProgress, ImportText,
                               PaperDetail, PaperList, PaperPatch, PaperSummary, ProbeResult, QuestionAnswer,
                               QuestionDetail, QuestionLink,
                               QuestionOpen, QuestionPage, QuestionQuery, QuestionState, SplitAssist, SplitEditRequest,
                               SplitPlan, SplitUndo)
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse
from starlette.datastructures import UploadFile

from ..api.routes import DRAIN_FACTOR, FORM_OVERHEAD_BYTES, MAX_UPLOAD_BYTES
from ..prep.store import LESSON_ID, LessonStore
from ..sessions.store import SessionStore
from . import dedup, generated, legacy, search
from .db import DB_NAME, LibraryDB
from .events import LibraryEvents, PrepWatcher
from .imports import ImportRunner, IngestClient, IngestError
from .review import Review, ReviewError
from .store import CHAT_PAPER_ID, LibraryStore, golden_page, prep_from_state, thumb_of

log = logging.getLogger("tutor.library")

BATCH_ID = re.compile(r"ib[0-9a-f]{12}")
PAPER_ID = re.compile(r"pp[0-9a-f]{12}")
PHOTO_MAX_BYTES = MAX_UPLOAD_BYTES  # one photo of a library import: the chat's 40 MB (§3.2)
MAX_NAME = 200


def _err(status: int, reason: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"reason": reason, "message": message})


def sniff(content: bytes) -> str | None:
    """pdf | photo | word | None, from the first bytes (the file name is never trusted)."""
    head = content[:16]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*")):
        return "photo"
    if head[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "photo"
    if content[4:8] == b"ftyp" and content[8:12] in (b"heic", b"heix", b"heif", b"mif1", b"msf1", b"avif"):
        return "photo"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"\xd0\xcf\x11\xe0"):
        return "word"
    return None


def display_name(name: str | None) -> str:
    base = re.split(r"[\\/]", name or "")[-1].strip()
    return "".join(c for c in base if c.isprintable())[:MAX_NAME]


class _TooLarge(Exception):
    pass


async def read_paper_upload(request: Request, cap: int = PAPER_MAX_BYTES) -> tuple[str, bytes, str | None]:
    """``(file name, content, group)`` of a multipart upload with a ``file`` part and an optional ``group`` field,
    counted while it streams in like ``api.routes.read_upload`` (413 over ``cap``; the rest of a refused body is
    drained so the browser gets the answer)."""
    limit = cap + FORM_OVERHEAD_BYTES
    seen, more = 0, True

    async def receive():
        nonlocal seen, more
        message = await request.receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            more = bool(message.get("more_body"))
            if seen > limit:
                raise _TooLarge
        else:
            more = False
        return message

    async def refuse() -> HTTPException:
        nonlocal seen, more
        while more and seen <= DRAIN_FACTOR * limit:
            message = await request.receive()
            seen += len(message.get("body", b""))
            more = message["type"] == "http.request" and bool(message.get("more_body"))
        return _err(413, "too_large", f"文件超过 {cap // (1024 * 1024)} MB")

    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise await refuse()
    try:
        async with Request(request.scope, receive).form(max_files=1, max_fields=8) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise _err(422, "no_file", "multipart field `file` is required")
            content = await file.read(cap + 1)
            if len(content) > cap:
                raise _TooLarge
            group = form.get("group")
            group = group.strip()[:64] or None if isinstance(group, str) else None
            return file.filename or "", content, group
    except _TooLarge:
        raise await refuse() from None


class LibraryService:
    """The library of one tutor process: ``data/library.db``, ``data/papers/``, the import runner, the event hub
    and the prep watcher."""

    def __init__(self, data_dir: Path, lessons: LessonStore, sessions: SessionStore, ingest: IngestClient,
                 golden_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.lessons, self.sessions, self.ingest = lessons, sessions, ingest
        self.golden_dir = golden_dir
        self.db = LibraryDB(self.data_dir / DB_NAME)
        self.store = LibraryStore(self.db, prep_of=self.prep_of, golden_dir=golden_dir)
        self.events = LibraryEvents()
        self.watcher = PrepWatcher(self.store, lessons, self.events)
        self.runner = ImportRunner(self.store, ingest, self.events, self.data_dir / "papers")
        self.review = Review(self)  # v0.9c (WP9-I): split revisions, review edits, undo
        self._background: set[asyncio.Task] = set()

    def ensure_search_index(self) -> bool:
        """A v0.9a library has no full-text index yet: build it on first open (``search.ensure_index``)."""
        with self.db.connect() as conn:
            built = search.ensure_index(conn)
        if built:
            log.info("full-text index built for an existing library")
        return built

    def prep_of(self, lesson_id: str) -> tuple[str, str | None]:
        if not LESSON_ID.fullmatch(lesson_id):
            return "none", None
        return prep_from_state(self.lessons.get(lesson_id))

    def lesson_ids(self) -> set[str]:
        """Lessons the library links (merged into the TTL prune's ``keep``)."""
        return self.store.lesson_ids()

    # ---------------------------------------------------------------- chat problems

    def chat_hook(self, session_id: str, lesson_id: str | None, text: str | None, material_id: str | None) -> int | None:
        return legacy.chat_hook(self.store, self._chat_added)(session_id, lesson_id, text, material_id)

    def _chat_added(self, qid: int, lesson_id: str | None) -> None:
        if lesson_id:
            self.watcher.watch(lesson_id)
        state = self.store.question_state(qid)
        if state is not None:
            self.events.publish_threadsafe("question", state)
        self._spawn(self._fill_texts())

    async def _fill_texts(self) -> None:
        try:
            if await legacy.fill_texts(self.store, self._material_text):
                self.events.paper(self.store, CHAT_PAPER_ID)
        except Exception:  # noqa: BLE001 - best effort
            log.exception("filling chat question texts failed")

    async def _material_text(self, material_id: str) -> str | None:
        """Ingest's text of a material; a sample (golden fixture) material, which ingest does not have, from its
        index."""
        golden = golden_page(self.golden_dir, material_id)
        if golden is not None:
            return golden[1]
        return await self.ingest.material_text(material_id)

    def _spawn(self, coro) -> None:
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()
            return
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    # ---------------------------------------------------------------- lifespan

    async def startup(self) -> None:
        await asyncio.to_thread(self.db.ensure)
        await asyncio.to_thread(self.ensure_search_index)
        await asyncio.to_thread(legacy.import_sessions, self.store, self.sessions)
        for lesson_id in self.store.running_lessons():
            self.watcher.watch(lesson_id)
        self.runner.start()
        self._spawn(self._fill_texts())

    async def shutdown(self) -> None:
        await self.runner.stop()
        await self.watcher.stop()
        tasks = list(self._background)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.ingest.aclose()


class TagSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto: bool


class TagRun(BaseModel):
    """One of the two: the questions, or a paper (its questions without any topic)."""

    model_config = ConfigDict(extra="forbid")
    question_ids: list[int] = Field(default_factory=list, max_length=200)
    paper_id: str | None = Field(default=None, pattern=r"^pp[0-9a-f]{12}$")


def build_library_router(lib: LibraryService) -> APIRouter:
    store, events, runner = lib.store, lib.events, lib.runner

    @asynccontextmanager
    async def lifespan(_app):
        await lib.startup()
        try:
            yield
        finally:
            await lib.shutdown()

    router = APIRouter(prefix="/api/library", lifespan=lifespan)

    def batch_or_404(bid: str) -> ImportBatch:
        batch = store.batch(bid) if BATCH_ID.fullmatch(bid) else None
        if batch is None:
            raise _err(404, "no_batch", "没有这个导入任务")
        return batch

    def open_batch(bid: str) -> ImportBatch:
        batch = batch_or_404(bid)
        if batch.status != "open":
            raise _err(409, "batch_not_open", "这个导入任务已经开始，不能再添加文件")
        return batch

    def paper_or_404(pid: str) -> dict[str, Any]:
        row = store.paper_row(pid) if PAPER_ID.fullmatch(pid) else None
        if row is None:
            raise _err(404, "no_paper", "没有这份试卷")
        return row

    def question_or_404(qid: int) -> dict[str, Any]:
        row = store.question_row(qid)
        if row is None:
            raise _err(404, "no_question", "没有这道题")
        return row

    def progress(item: ImportItem) -> None:
        runner.progress(item)

    # ---------------------------------------------------------------- imports

    @router.post("/probe")
    async def probe(request: Request) -> ProbeResult:
        """How one picture splits, without a paper being stored (the chat's 「这张图里有几道题」, §7.6): each question
        found comes back with its cropped material and picture; nothing else stays."""
        _, content, _ = await read_paper_upload(request, PHOTO_MAX_BYTES)
        if sniff(content) != "photo":
            raise _err(422, "unsupported_type", "只能看照片")
        try:
            result = await lib.ingest.probe(content)
        except IngestError as e:
            raise _err(502 if e.status is None or e.status >= 500 else 422, e.reason, "读不出这张图") from None
        return result.model_copy(update={"questions": [q.model_copy(update={"thumb": thumb_of(q.material_id)})
                                                       for q in result.questions]})

    @router.post("/imports")
    async def create_import(body: ImportCreate | None = None) -> ImportBatch:
        return store.new_batch((body or ImportCreate()).options)

    @router.post("/imports/{bid}/files")
    async def add_file(bid: str, request: Request) -> ImportItem:
        open_batch(bid)
        filename, content, group = await read_paper_upload(request)
        kind = sniff(content)
        if kind == "word":
            raise _err(422, "word_unsupported", "暂不支持 Word 试卷，请另存为 PDF 再导入")
        if kind is None:
            raise _err(422, "unsupported_type", "只能导入 PDF 或照片")
        if kind == "photo" and len(content) > PHOTO_MAX_BYTES:
            raise _err(413, "too_large", f"照片超过 {PHOTO_MAX_BYTES // (1024 * 1024)} MB")
        group = group or (request.query_params.get("group") or "").strip()[:64] or None
        sha = hashlib.sha256(content).hexdigest()
        open_batch(bid)  # still open after the upload streamed in
        item = store.add_item(bid, kind, display_name(filename), len(content), group if kind == "photo" else None, sha)
        if item.state != "duplicate":
            runner.stage(bid, item.ord, content)
        progress(item)
        return item

    @router.post("/imports/{bid}/text")
    async def add_text(bid: str, body: ImportText) -> ImportItem:
        open_batch(bid)
        if not body.text.strip():
            raise _err(422, "empty_text", "粘贴的文字是空的")
        data = body.text.encode("utf-8")
        sha = hashlib.sha256(data).hexdigest()
        item = store.add_item(bid, "text", (body.title or "").strip(), len(data), None, sha)
        if item.state != "duplicate":
            runner.stage(bid, item.ord, data)
        progress(item)
        return item

    @router.post("/imports/{bid}/start")
    async def start_import(bid: str) -> ImportBatch:
        batch = batch_or_404(bid)
        if batch.status == "open":
            store.set_batch(bid, "running")
            runner.wake()
        return batch_or_404(bid)

    @router.get("/imports/{bid}")
    async def get_import(bid: str) -> ImportBatch:
        return batch_or_404(bid)

    @router.post("/imports/{bid}/cancel")
    async def cancel_import(bid: str) -> ImportBatch:
        batch = batch_or_404(bid)
        if batch.status in ("open", "running"):
            was_open = batch.status == "open"
            store.cancel_batch(bid)
            if was_open:  # the runner never saw it: drop what was staged
                runner.drop_staging(bid)
            for item in batch_or_404(bid).items:
                progress(item)
        return batch_or_404(bid)

    # ---------------------------------------------------------------- papers

    @router.get("/papers")
    async def list_papers(cursor: str | None = None, limit: int | None = None, subject: str | None = None,
                          year: int | None = None, exam: str | None = None, status: str | None = None,
                          source: str | None = None) -> PaperList:
        try:
            return store.list_papers(cursor=cursor, limit=limit, subject=subject, year=year, exam=exam,
                                     status=status, source=source)
        except ValueError:
            raise _err(422, "bad_cursor", "翻页参数无效") from None

    @router.get("/papers/{pid}")
    async def get_paper(pid: str) -> PaperDetail:
        paper_or_404(pid)
        detail = store.paper_detail(pid)
        if detail is None:
            raise _err(404, "no_paper", "没有这份试卷")
        return detail

    @router.patch("/papers/{pid}")
    async def patch_paper(pid: str, body: PaperPatch) -> PaperSummary:
        paper_or_404(pid)
        try:
            out = store.patch_paper(pid, body)
        except ValueError:
            raise _err(422, "title_required", "卷名不能为空") from None
        if out is None:
            raise _err(404, "no_paper", "没有这份试卷")
        events.paper(store, pid)
        return out

    @router.delete("/papers/{pid}", status_code=204)
    async def delete_paper(pid: str) -> Response:
        row = paper_or_404(pid)
        if row["status"] == "importing":
            raise _err(409, "importing", "这份试卷还在导入，先取消导入")
        ids = store.delete_paper(pid) or []
        lib.sessions.clear_questions(ids)
        runner.remove_paper_files(pid)
        log.info("paper %s deleted (%d question(s))", pid, len(ids))
        return Response(status_code=204)

    @router.get("/papers/{pid}/pages/{n}")
    async def page_image(pid: str, n: int) -> FileResponse:
        paper_or_404(pid)
        path = runner.paper_dir(pid) / "pages" / f"{n}.webp"
        if n < 0 or not path.is_file():
            raise _err(404, "no_page", "没有这一页")
        return FileResponse(path, media_type="image/webp")

    # ---------------------------------------------------------------- review of the split (v0.9c, WP9-I)

    def _review_err(e: ReviewError) -> HTTPException:
        return _err(e.status, e.reason, e.message)

    @router.get("/papers/{pid}/pages/{n}/lines")
    async def page_lines(pid: str, n: int) -> dict[str, Any]:
        paper_or_404(pid)
        try:
            return await asyncio.to_thread(lib.review.page_lines, pid, n)
        except ReviewError as e:
            raise _review_err(e) from None

    @router.get("/papers/{pid}/split")
    async def get_split(pid: str) -> SplitPlan:
        paper_or_404(pid)
        try:
            return lib.review.plan(pid)
        except ReviewError as e:
            raise _review_err(e) from None

    async def edit_split(pid: str, body: SplitEditRequest) -> SplitPlan:
        paper_or_404(pid)
        try:
            return await lib.review.edit(pid, body)
        except ReviewError as e:
            raise _review_err(e) from None

    router.add_api_route("/papers/{pid}/split", edit_split, methods=["PUT"], response_model=SplitPlan)
    router.add_api_route("/papers/{pid}/split/edit", edit_split, methods=["POST"], response_model=SplitPlan)

    @router.post("/papers/{pid}/split/undo")
    async def undo_split(pid: str, body: SplitUndo) -> SplitPlan:
        paper_or_404(pid)
        try:
            return await lib.review.undo(pid, body)
        except ReviewError as e:
            raise _review_err(e) from None

    def _assist_module():
        try:
            from . import assist  # WP9-J
        except ImportError:
            return None
        return assist if hasattr(assist, "run_assist") else None

    @router.get("/papers/{pid}/split/assist")
    async def assist_available(pid: str, request: Request) -> dict[str, Any]:
        paper_or_404(pid)
        mod = _assist_module()
        hub = getattr(request.app.state, "providers", None)
        check = getattr(mod, "model_available", None) if mod is not None else None
        try:
            ok = bool(check(hub)) if callable(check) else False
        except Exception:  # noqa: BLE001 - a broken provider setting: the button stays grey
            ok = False
        return {"available": ok, "reason": None if ok else ("assist_missing" if mod is None else "assist_unavailable")}

    @router.post("/papers/{pid}/split/assist")
    async def assist_split(pid: str, body: SplitAssist, request: Request) -> SplitPlan:
        row = paper_or_404(pid)
        mod = _assist_module()
        if mod is None:
            raise _err(501, "assist_missing", "这个版本还不能自动重切")
        if row["status"] == "importing":
            raise _err(409, "importing", "这份试卷还在导入，导入完再校对")
        before = store.split(pid)
        hub = getattr(request.app.state, "providers", None)
        try:
            plan = await mod.run_assist(store, hub, pid, body.pages)
        except Exception as e:  # noqa: BLE001 - the refusals of assist.py, by class name (it may not be there yet)
            names = {c.__name__ for c in type(e).__mro__}
            if "AssistUnavailable" in names:
                raise _err(409, "assist_unavailable", "还没接能看图的模型，去模型设置里接一个才能自动重切") from None
            if "AssistConflict" in names:
                raise _err(409, "split_rev_changed", "切分已经被改过了，页面会重新读一遍") from None
            if "AssistRefused" in names:
                reason = str(getattr(e, "reason", "assist_refused"))[:40]
                raise _err(422, reason, "模型这次没有切") from None
            raise
        try:
            await lib.review.adopted(pid, before, plan)
        except ReviewError as e:
            raise _review_err(e) from None
        return plan

    # ---------------------------------------------------------------- model tagging (V09-FIX2, §4.4)

    def _tag_status(request: Request) -> dict[str, Any]:
        from . import assist

        hub = getattr(request.app.state, "providers", None)
        try:
            ok = assist.model_available(hub, "tag")
        except Exception:  # noqa: BLE001 - a broken provider setting: no model
            ok = False
        return {"available": ok, "auto": assist.tag_auto(store)}

    @router.get("/tag")
    async def tag_status(request: Request) -> dict[str, Any]:
        return _tag_status(request)

    @router.patch("/tag")
    async def tag_switch(body: TagSwitch, request: Request) -> dict[str, Any]:
        from . import assist

        assist.set_tag_auto(store, body.auto)
        return _tag_status(request)

    @router.post("/tag")
    async def tag_now(body: TagRun, request: Request) -> dict[str, Any]:
        from . import assist

        if body.paper_id is not None:
            paper_or_404(body.paper_id)
            ids = assist.untagged(store, body.paper_id)
        elif body.question_ids:
            ids = body.question_ids
        else:
            raise _err(422, "nothing_to_tag", "要给出题目或试卷")
        hub = getattr(request.app.state, "providers", None)
        try:
            res = await assist.run_tag(store, hub, ids)
        except assist.AssistUnavailable:
            raise _err(409, "tag_unavailable", "还没接能打考点的模型，去模型设置里接一个") from None
        if res.tagged:
            with store.db.connect() as conn:
                pids = [r[0] for r in conn.execute(
                    f"SELECT DISTINCT paper_id FROM questions WHERE id IN ({','.join('?' * len(res.tagged))})",
                    res.tagged)]
            for pid in pids:
                lib.events.paper(store, pid)
        return {"asked": res.asked, "tagged": res.tagged, "rejected": {str(k): v for k, v in res.rejected.items()},
                "skipped": res.skipped, "stopped": res.stopped}

    # ---------------------------------------------------------------- questions

    @router.get("/questions")
    async def list_questions(query: Annotated[QuestionQuery, Query()]) -> QuestionPage:
        try:
            return await asyncio.to_thread(store.search_questions, query)
        except ValueError:
            raise _err(422, "bad_cursor", "翻页参数无效") from None

    def learner_of(request: Request) -> tuple[str | None, bool]:
        """The request's learner (``X-Learner``) and whether it is the default one; (None, False) without learners."""
        learners = getattr(request.app.state, "learners", None)
        if learners is None:
            return None, False
        lid = learners.resolve(request.headers.get("x-learner"))
        return lid, lid == learners.default_id()

    def generated_answer(qid: int, request: Request) -> QuestionAnswer | None:
        """v1.4: a generated question's key as ``QuestionAnswer(source=gen)``, once this learner has done it."""
        key = generated.read_key(lib.db, qid)
        if key is None:
            return None
        try:
            lid, default = learner_of(request)
        except Exception:  # noqa: BLE001 - an unknown learner has done nothing
            return None
        if not generated.answered_by(lib.sessions, qid, lid, default=default):
            return None
        return QuestionAnswer(text=generated.answer_text(lib.db, key), source="gen",
                              explanation=key.explanation or None)

    @router.get("/questions/{qid}")
    async def get_question(qid: int, request: Request, answer: int = 0) -> QuestionDetail:
        question_or_404(qid)
        session = lib.sessions.by_question(qid)
        detail = store.question_detail(qid, answer=bool(answer), session_id=session["id"] if session else None)
        if detail is None:
            raise _err(404, "no_question", "没有这道题")
        if answer and detail.answer is None and getattr(detail, "generated", None):
            detail.answer = await asyncio.to_thread(generated_answer, qid, request)
        with lib.db.connect() as conn:
            return dedup.fill_detail(conn, detail)

    @router.post("/questions/{qid}/open")
    async def open_question(qid: int) -> QuestionOpen:
        q = question_or_404(qid)
        lesson_id = q["lesson_id"]
        queue = getattr(lib, "queue", None)  # WP9-G (api_prep.py): no lesson yet → queued first in line (priority 0)
        if queue is not None:
            lesson_id = await queue.open_question(qid) or lesson_id
        session = lib.sessions.by_question(qid)
        if session is not None:
            if lesson_id and session["lesson_id"] != lesson_id:
                lib.sessions.set_lesson(session["id"], lesson_id)
            return QuestionOpen(session_id=session["id"], lesson_id=lesson_id or session["lesson_id"])
        title = f"{q['paper_title'] or '未命名试卷'} · 第 {q['label']} 题"
        text = None if q["material_id"] else (q["text"] or None)
        row = lib.sessions.create(lesson_id, text=text, material_id=q["material_id"], title=title, question_id=qid)
        log.info("question %d opened as session %s", qid, row["id"])
        return QuestionOpen(session_id=row["id"], lesson_id=lesson_id)

    @router.post("/questions/{qid}/link")
    async def link_question(qid: int, body: QuestionLink) -> QuestionState:
        q = question_or_404(qid)
        if not LESSON_ID.fullmatch(body.lesson_id) or lib.lessons.get(body.lesson_id) is None:
            raise _err(404, "no_lesson", "没有这节课")
        state = store.link(qid, body.lesson_id)
        if state is None:
            raise _err(404, "no_question", "没有这道题")
        session = lib.sessions.by_question(qid)
        if session is not None and session["lesson_id"] != body.lesson_id:
            lib.sessions.set_lesson(session["id"], body.lesson_id)
        if state.prep == "running":
            lib.watcher.watch(body.lesson_id)
        events.publish("question", state)
        events.paper(store, q["paper_id"])
        return state

    # ---------------------------------------------------------------- events

    @router.get("/events")
    async def library_events() -> EventSourceResponse:
        async def stream():
            queue = events.subscribe()
            try:
                for bid in store.batches("running"):
                    batch = store.batch(bid)
                    for it in batch.items if batch else []:
                        snap = ImportProgress(batch_id=it.batch_id, ord=it.ord, paper_id=it.paper_id, state=it.state,
                                              pages_done=it.pages_done, pages_total=it.pages_total,
                                              questions=it.questions, reason=it.reason)
                        yield {"event": "import", "data": snap.model_dump_json()}
                while True:
                    kind, data = await queue.get()
                    yield {"event": kind, "data": data.model_dump_json()}
            finally:
                events.unsubscribe(queue)

        return EventSourceResponse(stream(), ping=15)

    return router
