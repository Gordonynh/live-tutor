"""Generated illustrations, ``pic gen := 一句图注`` (v0.8, WP8-G; docs/V05-ARCH.md §9.4, OPS §13.3, TEACH §11).

OFF by default. Only when the teacher switches it on (settings page, ``PicturePanel``) does the prep pipeline compile
``pic gen`` lines (``compile(…, pic_gen=True)``) and then call ``make_pictures`` here:

* every ``OpPic`` with ``gen`` (stanzas only, at most ``PIC_GEN_MAX`` = 4 per lesson) starts ``pending``;
* one picture at a time (a lesson never runs two generations at once, so the model and the voice keep their latency
  budget), each with a hard ``GEN_TIMEOUT_S`` = 15 s budget for the request, the optional download and the checks;
* success → the image is written to ``<lesson folder>/pics/gen.<n>.<png|jpg|webp>`` and the op becomes ``ready`` with
  ``img = "pics/gen.<n>.<ext>"`` (relative to the lesson base URL, served by ``build_pic_router``);
* timeout, a refused caption, a provider error, an image that is not PNG / JPEG / WebP (SVG never), switched off or no
  model → ``failed``: the page shows the failure card and the lesson goes on. The card's height never depends on the
  state (``figs/pic.ts``), so nothing on the board moves whichever way it ends.

Illustration only: the narration must not depend on what the picture shows (generation is not reliable and arrives
seconds late); exact geometry and data are drawn with plane2d / plot2d, never generated. ``detail_refs`` flags
sentences next to a generated picture that point into it ("看图中左边的…"); ``WRITER_RULE`` is the line the writer
prompt carries when pictures are on.

The prompt sent to the image model is built from the script's caption only (``gen_prompt``), never from anything the
student said. Logs carry the picture number, the state, the reason and the time, never the caption or the prompt.
The model is the ``image_gen`` capability: ``LT_ROLE_IMAGE_GEN=<connection>:<model>`` > the model chosen on the
settings page > the first ``image_gen`` model of an enabled OpenAI-compatible connection (only used once the teacher
has switched pictures on, which is the consent to pay for them). Wire format: OpenAI-compatible
``POST {base}/images/generations``; tests run against the mock endpoint only.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import struct
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx
from contracts import PIC_GEN_MAX, Lesson, OpPic, PicGen
from pydantic import BaseModel, ConfigDict, Field

from ..providers.base import ProviderError, ResolvedConnection
from ..providers.discovery import auth_headers, normalize_base_url, valid_url
from ..providers.errors import from_status, map_exception

log = logging.getLogger("tutor.prep.pictures")

GEN_TIMEOUT_S = 15.0  # TEACH §11.5: a picture not there after 15 s is a failure card, the lesson goes on
PIC_DIR = "pics"
MAX_BYTES = 10 * 1024 * 1024  # an image bigger than this is refused (the page downsamples to ≤ 2048 anyway)
MAX_SIDE = 4096  # PNG header check against decompression bombs
PREFS_FILE = "pictures.json"
ENV_MODEL = "LT_ROLE_IMAGE_GEN"
FALLBACK_SIZE = "1024x1024"  # endpoints that only take square images (the card keeps 4:3 and fits the image in)

Reason = Literal["off", "no_model", "refused", "timeout", "provider", "bad_image", "over_limit"]

WRITER_RULE = (
    "可以用 `@n pic gen := 一句图注` 在讲解段里放一张示意插图（每课最多 4 张，图注 ≤ 40 字、不含公式和数字）。"
    "插图只起烘托作用：生成可能失败或晚几秒到，讲稿绝不能依赖图里的细节（不说「看图中左边的…」，只说「这张图示意了…」）；"
    "精确的几何、函数图像和数据一律用 fig 块，不用生成插图。"
)

PROMPT = (
    "为高中课堂画一张示意插图：{caption}。要求：简洁的线条插画风格，浅色干净背景，主体居中；"
    "画面中不要出现任何文字、字母、数字、公式或坐标轴；不画真实人物的肖像；不含暴力、血腥或令人不适的内容；"
    "适合中学生观看。"
)

# Captions that never go to an image model (content safety, minors). The compiler already keeps them plain text
# without `$`, slots or `{`; this is the second gate, on the server, before any request.
_REFUSE = re.compile(
    r"血腥|暴力|残肢|尸体|自杀|自残|裸|色情|性感|情色|毒品|吸毒|赌博|枪击|爆炸物|恐怖袭击|武器制作|"
    r"真人|肖像|照片|明星|领导人|主席|总统|总理|"
    r"nude|naked|sex|gore|blood|suicide|portrait|photo\s+of",
    re.I,
)
_MATHY = re.compile(r"[$\\{}^_=<>]")
_POLICY = re.compile(r"content_policy|safety|moderation|sensitive|data_inspection", re.I)

# Narration that points into the picture (TEACH §11.3 step 4): flagged in the sentence that shows a generated picture
# and the one after it. Plain "这张图示意了…" is fine.
_DETAIL = re.compile(
    r"(?:插图|这张图|图片|画面|图)(?:中|里|上)(?:的)?(?:第[一二三四五六七八九十\d]|左|右|上方|下方|上面|下面|中间|角落|那|哪|几|颜色)"
    r"|(?:看|数一数|数数|找找?)(?:一下)?(?:这张|这幅)?(?:插图|图片|画面)(?:中|里|上)?"
    r"|(?:插图|图片|画面)(?:中|里|上)(?:可以)?(?:看到|看出|数出|量出|读出)"
)


# ----------------------------------------------------------------------------------------------- prompt and checks


def gen_prompt(caption: str) -> str:
    """The image prompt: a fixed frame around the script's caption (never the student's words)."""
    return PROMPT.format(caption=" ".join(caption.split()))


def refuse_reason(caption: str) -> str | None:
    """Why this caption is not sent to an image model, or None. Chinese, safe to show (no caption in it)."""
    text = caption.strip()
    if not text:
        return "图注是空的"
    if len(text) > 40:
        return "图注超过 40 字"
    if _MATHY.search(text):
        return "图注里有公式记号：精确的式子和数据不用生成插图"
    if _REFUSE.search(text):
        return "图注不适合生成插图（内容安全）"
    return None


def detail_refs(lesson: Lesson) -> list[str]:
    """Warnings for sentences that lean on a generated picture's details: the sentence that shows it and the next
    sentence of the same stanza. Only utterance ids, never the text (logs and warnings carry no narration)."""
    out: list[str] = []
    for stanza in lesson.stanzas:
        for i, utt in enumerate(stanza.utts):
            if not any(isinstance(op, OpPic) and op.gen is not None for op in utt.ops):
                continue
            for u in stanza.utts[i:i + 2]:
                if _DETAIL.search(u.say):
                    msg = f"{u.id}：讲稿依赖了生成插图里的细节（插图只作示意，可能没有生成出来）"
                    if msg not in out:
                        out.append(msg)
    return out


def detail_utts(lesson: Lesson) -> list[tuple[str, str | None]]:
    """FIX8 #6: (utterance id, id of the generated picture it leans on) for every sentence ``detail_refs`` flags."""
    out: list[tuple[str, str | None]] = []
    for stanza in lesson.stanzas:
        for i, utt in enumerate(stanza.utts):
            pic = next((op.id for op in utt.ops if isinstance(op, OpPic) and op.gen is not None), None)
            if pic is None:
                continue
            for u in stanza.utts[i:i + 2]:
                if _DETAIL.search(u.say) and all(u.id != x for x, _ in out):
                    out.append((u.id, pic))
    return out


def writer_rules(rules: str, toolchain: object) -> str:
    """FIX8 #6: the writer prompt's rules, with ``WRITER_RULE`` when the toolchain keeps ``pic gen`` lines (the
    settings switch is on). Off (the default): unchanged, so the prompt never mentions pictures."""
    on = getattr(toolchain, "pictures_on", None)
    try:
        keep = bool(on()) if callable(on) else False
    except Exception:  # noqa: BLE001 - an unreadable switch is off
        keep = False
    return f"{rules}\n{WRITER_RULE}" if keep else rules


# ----------------------------------------------------------------------------------------------- image bytes


@dataclass(frozen=True)
class GenImage:
    data: bytes = field(repr=False)
    mime: str  # image/png | image/jpeg | image/webp

    @property
    def ext(self) -> str:
        return {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[self.mime]


class BadImage(Exception):
    """The bytes are not an image the board may show."""


def sniff(data: bytes) -> GenImage:
    """PNG / JPEG / WebP by their magic bytes (the declared type is not trusted; SVG, HTML, GIF are refused)."""
    if len(data) > MAX_BYTES:
        raise BadImage("too_big")
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 33 and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE):
            raise BadImage("size")
        return GenImage(data, "image/png")
    if data.startswith(b"\xff\xd8\xff") and len(data) > 64:
        return GenImage(data, "image/jpeg")
    if len(data) > 16 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return GenImage(data, "image/webp")
    raise BadImage("type")


# ----------------------------------------------------------------------------------------------- the image model


@runtime_checkable
class ImageGenPort(Protocol):
    """One image model. ``generate`` raises ProviderError (or BadImage); the caller enforces the 15 s budget."""

    name: str

    async def generate(self, prompt: str, w: int, h: int) -> GenImage: ...


class OpenAIImageGen:
    """OpenAI-compatible ``POST {base}/images/generations`` (``response_format: b64_json``; a ``url`` answer is
    downloaded within the same budget, without the key when it points to another host). One fallback: a 400 that
    names the size is asked again at 1024 × 1024."""

    def __init__(self, conn: ResolvedConnection, model: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 timeout_s: float = GEN_TIMEOUT_S) -> None:
        if conn.kind != "openai":
            raise ValueError("image generation needs an OpenAI-compatible connection")
        self.conn, self.model = conn, model
        self.name = f"{conn.id}:{model}"
        self._transport = transport
        self._timeout = timeout_s

    def __repr__(self) -> str:
        return f"OpenAIImageGen({self.name})"

    async def generate(self, prompt: str, w: int, h: int) -> GenImage:
        if not valid_url(self.conn.base_url):
            raise ProviderError("invalid_url", "连接地址不合格")
        base = normalize_base_url("openai", self.conn.base_url)
        url = f"{base}/images/generations"
        headers = {**auth_headers(self.conn), "Content-Type": "application/json"}
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout, follow_redirects=False) as client:
            body: dict[str, Any] = {"model": self.model, "prompt": prompt, "n": 1, "size": f"{w}x{h}",
                                    "response_format": "b64_json"}
            res = await self._post(client, url, body, headers)
            if res.status_code == 400 and "size" in res.text.lower() and body["size"] != FALLBACK_SIZE:
                body["size"] = FALLBACK_SIZE
                res = await self._post(client, url, body, headers)
            if res.status_code in (400, 403) and _POLICY.search(res.text[:2000]):
                raise ProviderError("refused", "生图服务拒绝了这张图（内容安全）", status=res.status_code)
            if res.status_code >= 400:
                raise from_status(res.status_code, res.text[:2000], detail=f"images status={res.status_code}")
            try:
                item = (res.json().get("data") or [None])[0] or {}
            except (ValueError, AttributeError) as exc:
                raise ProviderError("invalid_response", "生图服务的回答看不懂") from exc
            if item.get("b64_json"):
                try:
                    return sniff(base64.b64decode(item["b64_json"], validate=True))
                except (binascii.Error, ValueError) as exc:
                    raise BadImage("b64") from exc
            link = item.get("url")
            if isinstance(link, str) and valid_url(link):
                same = urlsplit(link).netloc == urlsplit(base).netloc
                got = await self._get(client, link, auth_headers(self.conn) if same else {})
                if got.status_code >= 400:
                    raise from_status(got.status_code, "", detail=f"image download status={got.status_code}")
                return sniff(got.content)
            raise ProviderError("invalid_response", "生图服务没有给出图片")

    @staticmethod
    async def _post(client: httpx.AsyncClient, url: str, body: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        try:
            return await client.post(url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise map_exception(exc) from exc

    @staticmethod
    async def _get(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> httpx.Response:
        try:
            async with client.stream("GET", url, headers=headers) as res:
                chunks, size = [], 0
                async for chunk in res.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise BadImage("too_big")
                    chunks.append(chunk)
                return httpx.Response(res.status_code, content=b"".join(chunks), headers=res.headers)
        except httpx.HTTPError as exc:
            raise map_exception(exc) from exc


# ----------------------------------------------------------------------------------------------- settings


class PicPrefs(BaseModel):
    """``<settings dir>/pictures.json``: the switch (default off) and an optional model ``<connection>:<model>``."""

    model_config = ConfigDict(extra="ignore")
    on: bool = False
    model: str | None = None


class PicSettingsIn(BaseModel):
    """``PUT /api/settings/pictures``."""

    model_config = ConfigDict(extra="forbid")
    on: bool
    model: str | None = Field(default=None, description='"<connection>:<model>"; null = automatic')


class PicSettings(BaseModel):
    """``GET /api/settings/pictures``: the switch, the model that would draw, the models that can."""

    on: bool
    model: str | None = Field(description="the stored choice, null = automatic")
    using: str | None = Field(description="the model that would be used now (<connection>:<model>), null = none")
    reason: str = Field(description="Chinese: where `using` came from, or why there is none")
    candidates: list[str] = Field(default_factory=list)
    timeout_s: float = GEN_TIMEOUT_S
    max_per_lesson: int = PIC_GEN_MAX


def prefs_path(providers_file: Path) -> Path:
    """The switch lives next to the provider settings file (same gitignored settings directory)."""
    return Path(providers_file).parent / PREFS_FILE


def load_prefs(path: Path) -> PicPrefs:
    """Missing or unreadable file → off (the safe default)."""
    try:
        return PicPrefs.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return PicPrefs()


def save_prefs(path: Path, prefs: PicPrefs) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pictures-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(prefs.model_dump_json())
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class ImageModel:
    conn: ResolvedConnection
    model: str
    why: str

    @property
    def label(self) -> str:
        return f"{self.conn.id}:{self.model}"


def _candidates(hub: Any) -> list[tuple[ResolvedConnection, str]]:
    """(connection, model) of every enabled OpenAI-compatible connection whose model can generate images, in the
    hub's order (settings connections first, then the environment's)."""
    if hub is None:
        return []
    out = []
    for c in hub._candidates():  # noqa: SLF001 (the hub has no image role; same list the role pickers use)
        if c.conn.kind == "openai" and "image_gen" in c.model.caps:
            out.append((c.conn, c.model.id))
    return out


def _split(label: str | None) -> tuple[str, str] | None:
    conn, sep, model = (label or "").strip().partition(":")
    return (conn, model) if sep and conn and model else None


def resolve_image_model(hub: Any, prefs: PicPrefs, env: Mapping[str, str] | None = None) -> ImageModel | None | str:
    """The model that draws: environment > settings page > first candidate. Returns an ``ImageModel``, or a Chinese
    reason (str) why there is none."""
    env = os.environ if env is None else env
    cands = _candidates(hub)
    for source, label in (("环境变量 " + ENV_MODEL, env.get(ENV_MODEL)), ("设置页的选择", prefs.model)):
        pick = _split(label)
        if pick is None:
            continue
        conn = hub.connection(pick[0]) if hub is not None else None
        if conn is None:
            return f"{source}里的连接 {pick[0]} 不存在"
        if conn.kind != "openai":
            return f"{source}里的连接不是 OpenAI 兼容接口，不能生成图片"
        return ImageModel(conn, pick[1], f"{source}：{pick[0]}:{pick[1]}")
    if not cands:
        return "没有能生成图片的模型：在连接里探测或手动添加一个带「生成图片」能力的模型"
    conn, model = cands[0]
    return ImageModel(conn, model, f"自动：{conn.name} 上第一个能生成图片的模型")


def pic_settings(hub: Any, prefs: PicPrefs, env: Mapping[str, str] | None = None) -> PicSettings:
    got = resolve_image_model(hub, prefs, env)
    using, reason = (got.label, got.why) if isinstance(got, ImageModel) else (None, got or "")
    return PicSettings(on=prefs.on, model=prefs.model, using=using, reason=reason,
                           candidates=[f"{c.id}:{m}" for c, m in _candidates(hub)])


def image_port(hub: Any, prefs: PicPrefs, env: Mapping[str, str] | None = None, *,
               transport: httpx.AsyncBaseTransport | None = None) -> ImageGenPort | None:
    """The port ``make_pictures`` uses; None when switched off or no model can draw."""
    if not prefs.on:
        return None
    got = resolve_image_model(hub, prefs, env)
    return OpenAIImageGen(got.conn, got.model, transport=transport) if isinstance(got, ImageModel) else None


# ----------------------------------------------------------------------------------------------- the lesson


def gen_ops(lesson: Lesson) -> Iterator[OpPic]:
    """The generated-picture ops of a lesson, in board order (stanzas only: qa and poll verbs never include pic)."""
    for stanza in lesson.stanzas:
        for utt in stanza.utts:
            for op in utt.ops:
                if isinstance(op, OpPic) and op.gen is not None:
                    yield op


def apply_states(lesson: Lesson, states: Mapping[int, PicGen]) -> Lesson:
    """A copy of ``lesson`` whose generated pictures take the given states (by ``gen.n``). Nothing else changes, in
    particular no op's position, time or size: the card keeps the room it had."""
    out = lesson.model_copy(deep=True)
    for op in gen_ops(out):
        new = states.get(op.gen.n)  # type: ignore[union-attr]
        if new is not None:
            op.gen = new.model_copy()
    return out


def patch_package(folder: Path, states: Mapping[int, PicGen]) -> list[Path]:
    """Write the states into ``lesson.json`` and every ``lesson@<x>.json`` of a lesson folder (same op ids across
    speeds). Atomic per file; returns the files changed."""
    changed: list[Path] = []
    for path in sorted(Path(folder).glob("lesson*.json")):
        try:
            lesson = Lesson.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        new = apply_states(lesson, states)
        if new == lesson:
            continue
        _write_atomic(path, new.model_dump_json().encode("utf-8"))
        changed.append(path)
    return changed


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class PicResult:
    n: int
    op: str
    state: Literal["ready", "failed"]
    reason: Reason | None = None
    ms: int = 0
    code: str | None = None  # ProviderError.code / BadImage kind, for logs and the handoff numbers


@dataclass
class PicReport:
    lesson: Lesson
    results: list[PicResult]
    model: str | None = None

    @property
    def states(self) -> dict[int, PicGen]:
        return {op.gen.n: op.gen for op in gen_ops(self.lesson)}  # type: ignore[union-attr]


OnUpdate = Callable[[str, PicGen], Awaitable[None] | None]


async def make_pictures(lesson: Lesson, folder: Path, port: ImageGenPort | None, *, on: bool,
                        timeout_s: float = GEN_TIMEOUT_S, on_update: OnUpdate | None = None,
                        clock: Callable[[], float] = time.monotonic) -> PicReport:
    """Generate the lesson's pictures one after another and return the lesson with their final states (ready or
    failed; nothing stays pending). ``on=False`` (the default setting) or ``port=None`` fails every picture without
    any request. ``on_update(op id, gen)`` runs after each picture (to tell a page that already has the lesson)."""
    states: dict[int, PicGen] = {}
    results: list[PicResult] = []
    seen = 0

    async def done(op: OpPic, gen: PicGen, res: PicResult) -> None:
        states[gen.n] = gen
        results.append(res)
        log.info("pic gen n=%d state=%s reason=%s code=%s ms=%d", res.n, res.state, res.reason, res.code, res.ms)
        if on_update is not None:
            got = on_update(op.id, gen)
            if asyncio.iscoroutine(got):
                await got

    for op in list(gen_ops(lesson)):
        g = op.gen
        assert g is not None
        seen += 1
        if g.state != "pending":  # already settled by an earlier run
            continue
        failed = g.model_copy(update={"state": "failed", "img": None})
        if seen > PIC_GEN_MAX:  # board order; the compiler already stops at 4, this guards hand-made packages
            await done(op, failed, PicResult(g.n, op.id, "failed", "over_limit"))
            continue
        if not on:
            await done(op, failed, PicResult(g.n, op.id, "failed", "off"))
            continue
        if port is None:
            await done(op, failed, PicResult(g.n, op.id, "failed", "no_model"))
            continue
        if refuse_reason(g.caption):
            await done(op, failed, PicResult(g.n, op.id, "failed", "refused"))
            continue
        t0 = clock()
        try:
            image = await asyncio.wait_for(port.generate(gen_prompt(g.caption), g.w, g.h), timeout_s)
            name = f"gen.{g.n}.{image.ext}"
            await asyncio.to_thread(_write_atomic, Path(folder) / PIC_DIR / name, image.data)
        except (asyncio.TimeoutError, TimeoutError):
            res = PicResult(g.n, op.id, "failed", "timeout", _ms(clock() - t0), "timeout")
        except BadImage as exc:
            res = PicResult(g.n, op.id, "failed", "bad_image", _ms(clock() - t0), str(exc))
        except ProviderError as exc:
            reason: Reason = "timeout" if exc.code == "timeout" else "refused" if exc.code == "refused" else "provider"
            res = PicResult(g.n, op.id, "failed", reason, _ms(clock() - t0), exc.code)
        except Exception as exc:  # noqa: BLE001: a picture never fails the lesson
            res = PicResult(g.n, op.id, "failed", "provider", _ms(clock() - t0), type(exc).__name__)
        else:
            ready = g.model_copy(update={"state": "ready", "img": f"{PIC_DIR}/{name}"})
            await done(op, ready, PicResult(g.n, op.id, "ready", None, _ms(clock() - t0)))
            continue
        await done(op, failed, res)

    return PicReport(apply_states(lesson, states), results, getattr(port, "name", None) if on else None)


def fail_pending(lesson: Lesson) -> Lesson:
    """Every picture still pending becomes failed (switched off after compile, or the run was cut)."""
    states = {op.gen.n: op.gen.model_copy(update={"state": "failed", "img": None})  # type: ignore[union-attr]
              for op in gen_ops(lesson) if op.gen and op.gen.state == "pending"}
    return apply_states(lesson, states) if states else lesson


def _ms(s: float) -> int:
    return max(0, round(s * 1000))


# ----------------------------------------------------------------------------------------------- HTTP


PIC_NAME = re.compile(r"gen\.[1-9]\d*\.(?:png|jpg|webp)")
_MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def build_pic_router(prefs_file: Path, hub: Any, folder_of: Callable[[str], Path | None], *,
                          env: Mapping[str, str] | None = None) -> Any:
    """``GET/PUT /api/settings/pictures`` (the switch) and ``GET /api/lessons/{id}/pics/{name}`` (the images).
    The lead mounts it in ``app.py`` (``app.include_router(build_pic_router(prefs_path(settings.providers_file),
    hub, store.folder))``)."""
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import Response

    router = APIRouter(prefix="/api")

    @router.get("/settings/pictures", response_model=PicSettings)
    async def get_pictures() -> PicSettings:
        return pic_settings(hub, load_prefs(prefs_file), env)

    @router.put("/settings/pictures", response_model=PicSettings)
    async def put_pictures(body: PicSettingsIn) -> PicSettings:
        model = (body.model or "").strip() or None
        if model is not None and _split(model) is None:
            raise HTTPException(400, detail="模型要写成「连接:模型」")
        prefs = PicPrefs(on=body.on, model=model)
        save_prefs(prefs_file, prefs)
        log.info("pictures switched %s", "on" if prefs.on else "off")
        return pic_settings(hub, prefs, env)

    @router.get("/lessons/{lesson_id}/pics/{name}", response_class=Response)
    # no return annotation: under future annotations it is the string "Response", which FastAPI cannot resolve
    # from this function-local import and app.openapi() failed; response_class says the same thing
    async def lesson_pic(lesson_id: str, name: str):  # type: ignore[no-untyped-def]
        folder = folder_of(lesson_id)
        path = folder / PIC_DIR / name if folder is not None and PIC_NAME.fullmatch(name) else None
        if path is None or not path.is_file():
            raise HTTPException(404, detail="no picture")
        data = path.read_bytes()
        try:
            image = sniff(data)
        except BadImage:
            raise HTTPException(404, detail="no picture") from None
        return Response(data, media_type=image.mime, headers={
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'",
            "Cache-Control": "private, max-age=86400"})

    return router


def summary(results: Iterable[PicResult]) -> dict[str, Any]:
    """Counts for meta.json / the handoff: no captions."""
    rs = list(results)
    return {"asked": len(rs), "ready": sum(r.state == "ready" for r in rs),
            "failed": {k: sum(r.reason == k for r in rs) for k in sorted({r.reason for r in rs if r.reason})}}


__all__ = [
    "FALLBACK_SIZE", "GEN_TIMEOUT_S", "MAX_BYTES", "PIC_DIR", "PROMPT", "WRITER_RULE", "BadImage", "GenImage",
    "ImageGenPort", "ImageModel", "OpenAIImageGen", "PicReport", "PicResult", "PicPrefs", "PicSettings",
    "PicSettingsIn", "apply_states", "build_pic_router", "detail_refs", "fail_pending", "gen_ops",
    "gen_prompt", "image_port", "load_prefs", "make_pictures", "patch_package", "pic_settings", "prefs_path",
    "refuse_reason", "resolve_image_model", "save_prefs", "sniff", "summary",
]
