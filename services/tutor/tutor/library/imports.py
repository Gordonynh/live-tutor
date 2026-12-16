"""Whole-paper imports (docs/V09-ARCH.md §3.1, §3.2; WP9-B): ``ImportRunner`` and the ingest page-level client.

Flow of one batch (everything persisted in ``library.db``, so a restart picks up where it stopped):

1. ``POST /imports/{bid}/files`` and ``…/text`` stage each upload as ``data/papers/.staging/<bid>/<ord>`` (named by
   number, never by file name) and record an item. A file already in the library is a ``duplicate`` at once.
2. ``…/start``: the runner plans papers: a PDF or a pasted text is one paper, photos with the same ``group`` (or all
   ungrouped photos when ``options.photos == "one"``) are one paper with pages in upload order. Paper id ``pp`` + 12
   hex of the file sha (of the sorted file shas for a photo group, of the UTF-8 text for a paste). Staged files move to
   ``data/papers/<pid>/in/<k>`` (k = order of the file in the paper).
3. Per paper, in order: rasterise each file (``POST /papers/{pid}/files/{k}/pages``; the pages and the item's step
   are written in one transaction), read each pending page (``…/pages/{n}/layout``; a failed page is ``failed`` with a
   reason code and the others go on), split the pages that were read (``…/split``, revision 1), crop each question
   (``…/crop``; a failed crop leaves that question without a material). A pasted text is split here
   (``textsplit``) and never goes to ingest.
4. The paper's status is decided (ready / review / partial / failed), the items end done / partial / failed, and the
   paper's source files are deleted (Q7: only the sha, page images and question materials stay).

Restart: a batch still ``running`` is run again; pages already ``done`` / ``failed``, files already rasterised, a
split already saved and questions already stored are skipped. A cancelled runner task (process shutdown or a crash)
writes nothing on its way out. The automatic model pass (v0.9c) is asked again on a resumed paper that has a split but
no stored question yet (it runs only when its marker says it never finished, see ``library.assist``); when no batch is
left the runner idles and calls ``assist.resume()`` (cut-short passes of papers already imported).

Logs carry ids, page numbers, counts, times and reason codes only: never question text, answers or file names.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
from contracts.library import (CropResult, ProbeResult, ImportItem, ImportProgress, LayoutRequest, PageLayout, RasterRequest,
                               RasterResult, SplitPlan, SplitQuestion, SplitRequest)
from pydantic import BaseModel, ValidationError

from .events import LibraryEvents
from .store import UNTITLED, LibraryStore, group_sha, paper_id_for
from .textsplit import split_text

log = logging.getLogger("tutor.library")

STAGING = ".staging"
_REASON = re.compile(r"[a-z][a-z0-9_]{0,39}")


class IngestError(Exception):
    """``reason``: ingest_unavailable (no connection), ingest_bad_answer (not the contract), or a reason code from
    ingest's ``detail.reason`` (else ``ingest_error``)."""

    def __init__(self, reason: str, status: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


class IngestClient:
    """The page-level ingest routes (§9.4), contract models in and out."""

    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=5.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _call(self, method: str, path: str, body: BaseModel | None = None) -> httpx.Response:
        try:
            r = await self.client().request(method, f"{self.base_url}{path}",
                                            content=body.model_dump_json() if body is not None else None,
                                            headers={"content-type": "application/json"} if body is not None else None)
        except httpx.HTTPError as e:
            raise IngestError("ingest_unavailable") from e
        if r.status_code >= 400:
            reason = "ingest_error"
            try:
                detail = r.json().get("detail")
                code = detail.get("reason") if isinstance(detail, dict) else None
                if isinstance(code, str) and _REASON.fullmatch(code):
                    reason = code
            except (ValueError, AttributeError):
                pass
            raise IngestError(reason, r.status_code)
        return r

    async def _model(self, cls: type[BaseModel], method: str, path: str, body: BaseModel | None = None) -> Any:
        r = await self._call(method, path, body)
        try:
            return cls.model_validate_json(r.content)
        except ValidationError as e:
            raise IngestError("ingest_bad_answer", r.status_code) from e

    async def raster(self, pid: str, k: int, start: int, redact: bool = True) -> RasterResult:
        return await self._model(RasterResult, "POST", f"/papers/{pid}/files/{k}/pages",
                                 RasterRequest(start=start, redact=redact))

    async def layout(self, pid: str, n: int, redact: bool) -> PageLayout:
        return await self._model(PageLayout, "POST", f"/papers/{pid}/pages/{n}/layout", LayoutRequest(redact=redact))

    async def split(self, pid: str, pages: list[int], rev: int) -> SplitPlan:
        return await self._model(SplitPlan, "POST", f"/papers/{pid}/split", SplitRequest(pages=pages, rev=rev))

    async def crop(self, pid: str, q: SplitQuestion) -> CropResult:
        return await self._model(CropResult, "POST", f"/papers/{pid}/crop", q)

    async def probe(self, data: bytes, redact: bool = True) -> ProbeResult:
        """``POST /probe``: how one picture splits, without a paper (the bytes go over the wire; no paper directory)."""
        try:
            r = await self.client().post(f"{self.base_url}/probe", files={"file": ("probe", data)},
                                         data={"redact": "true" if redact else "false"})
        except httpx.HTTPError as e:
            raise IngestError("ingest_unavailable") from e
        if r.status_code >= 400:
            reason = "ingest_error"
            try:
                detail = r.json().get("detail")
                code = detail.get("reason") if isinstance(detail, dict) else None
                if isinstance(code, str) and _REASON.fullmatch(code):
                    reason = code
            except (ValueError, AttributeError):
                pass
            raise IngestError(reason, r.status_code)
        try:
            return ProbeResult.model_validate_json(r.content)
        except ValidationError as e:
            raise IngestError("ingest_bad_answer", r.status_code) from e

    async def material_text(self, material_id: str) -> str | None:
        """``Material.text`` of an ingest material (the chat paper's photos); None when it cannot be read."""
        try:
            r = await self._call("GET", f"/materials/{material_id}")
            text = r.json().get("material", {}).get("text")
        except (IngestError, ValueError, AttributeError):
            return None
        return text if isinstance(text, str) else None


def _mkdir700(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _title_of(name: str) -> str:
    stem = Path(name).stem.strip() if name else ""
    return stem[:100] or UNTITLED


class _Cancelled(Exception):
    pass


class ImportRunner:
    def __init__(self, store: LibraryStore, ingest: IngestClient, events: LibraryEvents, papers_dir: Path) -> None:
        self.store, self.ingest, self.events = store, ingest, events
        self.papers_dir = Path(papers_dir)
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._busy = asyncio.Lock()
        # v0.9c (WP9-J, docs/V09-ARCH.md §3.6): ``await assist(batch_id, paper_id)`` right after the first rule split,
        # before cropping: the model pass over low-confidence pages (``library.assist.assist_hook``, set by the app).
        # V09-FIX2: when it also has ``resume()`` it is awaited each time the loop idles, and ``tag(batch_id,
        # paper_id)`` after a paper's questions are stored (``library.assist.AutoHooks``)
        self.assist: Callable[[str, str], Awaitable[Any]] | None = None

    # ---------------------------------------------------------------- files

    def staged(self, bid: str, ord_: int) -> Path:
        return self.papers_dir / STAGING / bid / str(ord_)

    def stage(self, bid: str, ord_: int, content: bytes) -> None:
        _mkdir700(self.papers_dir)
        folder = _mkdir700(self.papers_dir / STAGING / bid)
        path = folder / str(ord_)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(content)

    def unstage(self, bid: str, ord_: int) -> None:
        self.staged(bid, ord_).unlink(missing_ok=True)

    def paper_dir(self, pid: str) -> Path:
        return self.papers_dir / pid

    def _input(self, pid: str, k: int) -> Path:
        return self.paper_dir(pid) / "in" / str(k)

    def _drop_inputs(self, pid: str) -> None:
        shutil.rmtree(self.paper_dir(pid) / "in", ignore_errors=True)

    def drop_staging(self, bid: str) -> None:
        folder = self.papers_dir / STAGING / bid
        shutil.rmtree(folder, ignore_errors=True)

    def remove_paper_files(self, pid: str) -> None:
        shutil.rmtree(self.paper_dir(pid), ignore_errors=True)

    # ---------------------------------------------------------------- background loop

    def start(self) -> None:
        """The background loop (lifespan): runs every batch left ``running`` by an earlier process, then waits."""
        if self._task is None or self._task.done():
            self._wake.set()
            self._task = asyncio.get_running_loop().create_task(self._loop())

    def wake(self) -> None:
        self._wake.set()

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            try:
                await self.drain()
                await self.idle()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the loop alive; the batch stays running for the next wake
                log.exception("library import loop failed")
                await asyncio.sleep(5)

    async def idle(self) -> None:
        """No batch left: the hook's ``resume()`` (the automatic model passes a dying process cut short)."""
        resume = getattr(self.assist, "resume", None)
        if resume is None:
            return
        async with self._busy:
            try:
                ran = await resume()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the markers stay; tried again at the next idle
                log.warning("resuming model split passes failed (%s)", type(e).__name__)
                return
        for pid in ran or ():
            self.events.paper(self.store, pid)

    async def drain(self) -> None:
        """Run every ``running`` batch, oldest first, until none is left."""
        async with self._busy:
            seen: set[str] = set()
            while True:
                todo = [b for b in self.store.batches("running") if b not in seen]
                if not todo:
                    return
                seen.add(todo[0])
                await self.run_batch(todo[0])

    # ---------------------------------------------------------------- one batch

    def progress(self, item: ImportItem, step: str | None = None) -> None:
        self.events.publish("import", ImportProgress(
            batch_id=item.batch_id, ord=item.ord, paper_id=item.paper_id, state=item.state, step=step,
            pages_done=item.pages_done, pages_total=item.pages_total, questions=item.questions, reason=item.reason))

    def _emit(self, bid: str, ord_: int) -> None:
        item = self.store.item(bid, ord_)
        if item is not None:
            self.progress(item, self.store.item_step(bid, ord_))

    def _cancelled(self, bid: str) -> bool:
        batch = self.store.batch(bid)
        return batch is None or batch.status == "cancelled"

    async def run_batch(self, bid: str) -> None:
        batch = self.store.batch(bid)
        if batch is None or batch.status != "running":
            return
        t0 = time.monotonic()
        papers = self.plan(bid)
        for pid, ords in papers:
            if self._cancelled(bid):
                break
            try:
                await self.run_paper(bid, pid, ords)
            except _Cancelled:
                break
        if self._cancelled(bid):
            self._after_cancel(bid)
        else:
            self.store.set_batch(bid, "done")
            self.drop_staging(bid)
        log.info("import batch %s ended in %.1f s", bid, time.monotonic() - t0)

    def plan(self, bid: str) -> list[tuple[str, list[int]]]:
        """Papers of the batch in order: ``(paper id, item ords)``. Makes the ones not made yet (idempotent)."""
        batch = self.store.batch(bid)
        assert batch is not None
        photos_one = batch.options.photos == "one"
        groups: dict[str, list[ImportItem]] = {}
        order: list[str] = []
        for item in batch.items:
            if item.state == "duplicate":
                self.unstage(bid, item.ord)
                continue
            if item.kind == "photo":
                key = f"g:{item.group}" if item.group else ("photos" if photos_one else f"i:{item.ord}")
            else:
                key = f"i:{item.ord}"
            if key not in groups:
                order.append(key)
            groups.setdefault(key, []).append(item)
        out: list[tuple[str, list[int]]] = []
        for key in order:
            members = groups[key]
            have = {it.paper_id for it in members if it.paper_id}
            if have:  # planned by an earlier run
                pid = sorted(have)[0]
                out.append((pid, [it.ord for it in members if it.paper_id == pid]))
                continue
            live = [it for it in members if it.state not in ("cancelled", "failed")]
            fresh: list[ImportItem] = []
            for it in live:  # a file already in another paper (imported since it was uploaded)
                other = self.store.paper_of_file(it.file_sha)
                if other is not None:
                    self.store.update_item(bid, it.ord, state="duplicate", duplicate_of=other)
                    self.unstage(bid, it.ord)
                    self._emit(bid, it.ord)
                else:
                    fresh.append(it)
            if not fresh:
                continue
            first = fresh[0]
            if first.kind == "photo":
                sha = group_sha(it.file_sha for it in fresh)
                existing = self.store.paper_of_file(sha)
                if existing is not None:
                    for it in fresh:
                        self.store.update_item(bid, it.ord, state="duplicate", duplicate_of=existing)
                        self.unstage(bid, it.ord)
                        self._emit(bid, it.ord)
                    continue
                source, title = "upload", _title_of(first.name)
            else:
                sha = first.file_sha
                source = "text" if first.kind == "text" else "upload"
                title = (first.name.strip()[:100] or UNTITLED) if first.kind == "text" else _title_of(first.name)
            pid = paper_id_for(sha)
            if self.store.paper_row(pid) is not None:  # same id, other content (12 hex collide): keep the old one
                for it in fresh:
                    self.store.update_item(bid, it.ord, state="failed", reason="paper_id_taken")
                    self.unstage(bid, it.ord)
                    self._emit(bid, it.ord)
                continue
            files = [(it.file_sha, k, it.kind, it.name, it.bytes) for k, it in enumerate(fresh)]
            self.store.create_paper(pid, title=title, source=source, sha=sha, files=files,
                                    items=[it.ord for it in fresh], bid=bid)
            out.append((pid, [it.ord for it in fresh]))
        self.store.resolve_duplicates(bid)
        for pid, ords in out:
            self._move_inputs(bid, pid, ords)
        return out

    def _move_inputs(self, bid: str, pid: str, ords: list[int]) -> None:
        _mkdir700(self.papers_dir)
        inbox = _mkdir700(self.paper_dir(pid) / "in")
        for k, o in enumerate(ords):
            src, dst = self.staged(bid, o), inbox / str(k)
            if src.is_file() and not dst.exists():
                os.replace(src, dst)

    # ---------------------------------------------------------------- one paper

    async def run_paper(self, bid: str, pid: str, ords: list[int]) -> None:
        paper = self.store.paper_row(pid)
        if paper is None:
            return
        if paper["status"] != "importing":
            self._finish_items(bid, pid, ords, paper["status"])
            return
        batch = self.store.batch(bid)
        assert batch is not None
        t0 = time.monotonic()
        for o in ords:
            self.store.update_item(bid, o, state="running")
        if paper["source"] == "text":
            await self._run_text(bid, pid, ords[0], batch.options.redact_names)
        else:
            await self._run_upload(bid, pid, ords, batch.options.redact_names)
        status = self.store.finish_paper(pid, failed_items=self._any_item_failed(bid, ords))
        self._finish_items(bid, pid, ords, status)
        self._drop_inputs(pid)
        self.events.paper(self.store, pid)
        if await self._tag(bid, pid):
            self.events.paper(self.store, pid)
        log.info("paper %s imported: %s, %d page(s), %d question(s), %.1f s", pid, status,
                 len(self.store.pages(pid)), len(self.store.question_ords(pid)), time.monotonic() - t0)

    def _any_item_failed(self, bid: str, ords: list[int]) -> bool:
        items = [self.store.item(bid, o) for o in ords]
        return len(ords) > 1 and any(it is not None and it.reason for it in items)

    def _finish_items(self, bid: str, pid: str, ords: list[int], status: str) -> None:
        pages = self.store.pages(pid)
        nq = len(self.store.question_ords(pid))
        for o in ords:
            item = self.store.item(bid, o)
            if item is None or item.state in ("done", "partial", "failed", "duplicate", "cancelled"):
                continue
            mine = [p for p in pages if p["file_sha"] == item.file_sha]
            if status == "failed" or (item.reason and not any(p["status"] == "done" for p in mine)
                                      and item.kind != "text"):
                state = "failed"
            elif status == "partial" or any(p["status"] == "failed" for p in mine) or item.reason:
                state = "partial"
            else:
                state = "done"
            reason = item.reason or (("no_questions" if nq == 0 else None) if state == "failed" else None)
            if state == "failed" and reason is None:
                reason = "import_failed"
            self.store.update_item(bid, o, state=state, step="store", questions=nq, reason=reason)
            self._emit(bid, o)

    async def _run_text(self, bid: str, pid: str, ord_: int, redact: bool) -> None:
        if self.store.split(pid) is None:
            path = self._input(pid, 0)
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                self.store.update_item(bid, ord_, reason="source_missing")
                return
            self.store.update_item(bid, ord_, step="split")
            self._emit(bid, ord_)
            plan, title = split_text(text, pid, 1, redact_names=redact)
            self.store.save_split(plan)
            paper = self.store.paper_row(pid)
            if title and paper is not None and not paper["title_set"] and paper["title"] == UNTITLED:
                self.store.set_paper(pid, title=title[:100])
        await self._store_questions(bid, pid, [ord_], crop=False)

    async def _run_upload(self, bid: str, pid: str, ords: list[int], redact: bool) -> None:
        items = {o: self.store.item(bid, o) for o in ords}
        # 1. rasterise each file, in order
        for k, o in enumerate(ords):
            if self.store.item_step(bid, o) in ("layout", "split", "crop", "store"):
                continue
            self._check(bid)
            item = items[o]
            assert item is not None
            self.store.update_item(bid, o, step="pages")
            self._emit(bid, o)
            start = len(self.store.pages(pid))
            try:
                result = await self.ingest.raster(pid, k, start, redact)
                self.store.add_pages(pid, item.file_sha, result.pages, bid, o)
                bad = sum(1 for p in result.pages if p.reason)
                log.info("paper %s file %d: %d page(s), %d unreadable", pid, k, len(result.pages), bad)
            except IngestError as e:
                self.store.add_pages(pid, item.file_sha, [], bid, o, reason=e.reason)
                log.info("paper %s file %d: rasterising failed (%s)", pid, k, e.reason)
            self._emit(bid, o)
            self.events.paper(self.store, pid)
        # 2. read each page
        by_sha = {it.file_sha: o for o, it in items.items() if it is not None}
        for page in self.store.pages(pid):
            if page["status"] != "pending":
                continue
            self._check(bid)
            n, o = page["n"], by_sha.get(page["file_sha"])
            t0 = time.monotonic()
            try:
                layout = await self.ingest.layout(pid, n, redact)
                ms = int((time.monotonic() - t0) * 1000)
                self.store.set_page(pid, n, status="done", w=layout.w, h=layout.h, text_source=layout.source, ms=ms,
                                    reason=None)
                self._maybe_title(pid, layout)
                log.info("paper %s page %d read in %d ms (%s, %d line(s))", pid, n, ms, layout.source,
                         len(layout.lines))
            except IngestError as e:
                self.store.set_page(pid, n, status="failed", reason=e.reason,
                                    ms=int((time.monotonic() - t0) * 1000))
                log.info("paper %s page %d failed (%s)", pid, n, e.reason)
            if o is not None:
                self._count_pages(bid, pid, o, by_sha)
            self.events.paper(self.store, pid)
        # 3. split the pages that were read
        paper = self.store.paper_row(pid)
        assert paper is not None
        if paper["split_rev"] == 0:
            done = [p["n"] for p in self.store.pages(pid) if p["status"] == "done"]
            if not done:
                return
            self._check(bid)
            for o in ords:
                self.store.update_item(bid, o, step="split")
                self._emit(bid, o)
            try:
                plan = await self.ingest.split(pid, done, 1)
            except IngestError as e:
                for o in ords:
                    self.store.update_item(bid, o, reason=e.reason)
                log.info("paper %s split failed (%s)", pid, e.reason)
                return
            if plan.paper_id != pid:
                plan = plan.model_copy(update={"paper_id": pid})
            self.store.save_split(plan)
            log.info("paper %s split: %d question(s)", pid, len(plan.questions))
            await self._assist(bid, pid)
        elif not self.store.question_ords(pid):
            # resumed before any question was stored: the pass may have been cut short (or never begun) by a dying
            # process; the hook runs it only if it never finished, and before cropping, so nothing is cropped twice
            self._check(bid)
            await self._assist(bid, pid)
        # 4. crop and store each question
        await self._store_questions(bid, pid, ords, crop=True)

    async def _assist(self, bid: str, pid: str) -> None:
        if self.assist is None:
            return
        try:
            await self.assist(bid, pid)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the rule split stays; the import goes on
            log.warning("paper %s: model split pass failed (%s)", pid, type(e).__name__)

    async def _tag(self, bid: str, pid: str) -> bool:
        """The hook's ``tag`` (automatic model tagging, off by default); True when a question got tags."""
        tag = getattr(self.assist, "tag", None)
        if tag is None:
            return False
        try:
            res = await tag(bid, pid)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the rule tags stay; the import is done
            log.warning("paper %s: model tagging failed (%s)", pid, type(e).__name__)
            return False
        return bool(getattr(res, "tagged", None))

    def _maybe_title(self, pid: str, layout: PageLayout) -> None:
        titles = [ln.text.strip() for ln in layout.lines if ln.kind == "title" and ln.text.strip()]
        if not titles:
            return
        paper = self.store.paper_row(pid)
        if paper is None or paper["title_set"]:
            return
        # the title line of the paper's first page wins over the file name; later pages do not rename it
        pages = self.store.pages(pid)
        if pages and layout.page == pages[0]["n"]:
            self.store.set_paper(pid, title=" ".join(titles)[:100])

    def _count_pages(self, bid: str, pid: str, o: int, by_sha: dict[str, int]) -> None:
        sha = next((s for s, oo in by_sha.items() if oo == o), None)
        mine = [p for p in self.store.pages(pid) if p["file_sha"] == sha]
        self.store.update_item(bid, o, pages_done=sum(1 for p in mine if p["status"] != "pending"),
                               pages_total=len(mine))
        self._emit(bid, o)

    async def _store_questions(self, bid: str, pid: str, ords: list[int], *, crop: bool) -> None:
        plan = self.store.split(pid)
        if plan is None:
            return
        present = self.store.question_ords(pid)
        for o in ords:
            self.store.update_item(bid, o, step="crop" if crop else "store", questions=len(present))
            self._emit(bid, o)
        failed = 0
        for i, q in enumerate(plan.questions):
            if i in present:
                continue
            self._check(bid)
            material_id = fig_hash = None
            if crop and q.regions:
                try:
                    cropped = await self.ingest.crop(pid, q)
                    material_id, fig_hash = cropped.material_id, cropped.fig_hash
                except IngestError as e:
                    failed += 1
                    log.info("paper %s question %d: crop failed (%s)", pid, i, e.reason)
            self.store.add_question(pid, i, q, material_id, plan.rev, fig_hash=fig_hash)
            present.add(i)
            for o in ords:
                self.store.update_item(bid, o, questions=len(present))
                self._emit(bid, o)
        if failed:
            log.info("paper %s: %d crop(s) failed", pid, failed)

    def _check(self, bid: str) -> None:
        if self._cancelled(bid):
            raise _Cancelled

    def _after_cancel(self, bid: str) -> None:
        """A cancelled batch: papers with questions stay (``partial``), papers without any are removed."""
        batch = self.store.batch(bid)
        if batch is None:
            return
        pids = sorted({it.paper_id for it in batch.items if it.paper_id})
        for pid in pids:
            paper = self.store.paper_row(pid)
            if paper is None or paper["status"] != "importing":
                continue
            if self.store.question_ords(pid):
                self.store.set_paper(pid, status="partial")
                self._drop_inputs(pid)
                self.events.paper(self.store, pid)
            else:
                self.store.delete_paper(pid)
                self.remove_paper_files(pid)
        self.drop_staging(bid)
        for it in batch.items:
            self._emit(bid, it.ord)
