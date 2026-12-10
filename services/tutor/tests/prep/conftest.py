"""Shared fixtures for the WP6 tests. Nothing here touches the network: the model is
ReplayModel / FakeModel, TTS is SilentTts (or a fake with bytes), ingest is an httpx MockTransport.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from contracts import KernelResult, Lesson, TtsResult

from tutor.modelport import ReplayModel
from tutor.prep.config import load_settings, repo_root
from tutor.prep.materials import MaterialSource
from tutor.prep.pipeline import PrepDeps
from tutor.prep.toolchain import Compiled, ScriptError
from tutor.tts import SilentTts, TtsUnavailable

ROOT = repo_root()
GOLDEN = ROOT / "fixtures" / "golden"
P01 = (ROOT / "fixtures" / "problems" / "p01_pyramid_dihedral.md").read_text(encoding="utf-8")
P01_SCRIPT = (ROOT / "fixtures" / "scripts" / "p01.bs").read_text(encoding="utf-8")


_HEADER = re.compile(r"^lesson\s+(\S+)", re.M)


class GoldenToolchain:
    """Stand-in for boardscript + kernel that serves the hand-checked golden lessons, so the
    pipeline tests do not depend on (or pay for) the real compiler and SymPy."""

    name = "golden"

    def __init__(self, golden_dir: Path):
        self.dir = Path(golden_dir)

    def compile(self, src, materials, *, problem_text=None, strict=True) -> Compiled:
        m = _HEADER.search(src)
        if not m:
            raise ScriptError(["第1行 缺少 `lesson <id> <标题>` 文件头"])
        path = self.dir / f"{m.group(1)}.lesson.json"
        if not path.is_file():
            raise ScriptError([f"第1行 没有 {m.group(1)} 的样例课程（GoldenToolchain 只认样例）"])
        lesson = Lesson.model_validate_json(path.read_text(encoding="utf-8"))
        for alias, bundle in materials.items():
            if alias in lesson.materials and bundle.material.pages:
                lesson.materials[alias] = bundle.material
        result = KernelResult.model_validate_json((self.dir / f"{m.group(1)}.kernel.json").read_text(encoding="utf-8"))
        return Compiled(lesson, {result.name: result})

    def bake(self, lesson, voiced) -> Lesson:
        """Stretch the silent timeline of each voiced utterance to the length of its audio."""
        for stanza_or_qa in [*lesson.stanzas, *lesson.qas]:
            for utt in stanza_or_qa.utts:
                res = voiced.get(utt.id)
                if res is None or not utt.dur:
                    continue
                k = res.dur / utt.dur
                utt.times = [(c0, c1, round(t0 * k), round(t1 * k)) for c0, c1, t0, t1 in utt.times]
                for op in utt.ops:
                    op.t, op.dur = round(op.t * k), round(op.dur * k)
                utt.dur, utt.timing = res.dur, "tts"
        return lesson


class VoicedTts:
    """Fake engine with audio bytes and one word per timed character."""

    name = "fake-voice"

    def __init__(self):
        self.said: list[str] = []

    async def synthesize(self, say: str) -> TtsResult:
        self.said.append(say)
        res = await SilentTts(words=True).synthesize(say)
        return TtsResult(audio=b"ID3" + say.encode(), mime="audio/mpeg", dur=res.dur * 2, words=res.words)


class BrokenTts:
    name = "broken"

    def __init__(self):
        self.calls = 0

    async def synthesize(self, say: str) -> TtsResult:
        self.calls += 1
        raise OSError("network is unreachable")


class FlakyTts(VoicedTts):
    """Voiced, except that call number n (1-based, in arrival order) fails when ``fails(n, say)``."""

    name = "flaky-voice"

    def __init__(self, fails):
        super().__init__()
        self.fails, self.calls = fails, 0

    async def synthesize(self, say: str) -> TtsResult:
        self.calls += 1
        if self.fails(self.calls, say):
            raise TtsUnavailable(f"503 on call {self.calls}")
        return await super().synthesize(say)


def ingest_down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def offline_materials(handler=ingest_down) -> MaterialSource:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MaterialSource("http://ingest.test", GOLDEN, client=client)


# pytest runs with --import-mode=importlib, so tests cannot import this file: everything is a fixture.


@pytest.fixture
def root() -> Path:
    return ROOT


@pytest.fixture
def p01_text() -> str:
    return P01


@pytest.fixture
def p01_script() -> str:
    return P01_SCRIPT


@pytest.fixture
def voiced_tts() -> VoicedTts:
    return VoicedTts()


@pytest.fixture
def broken_tts() -> BrokenTts:
    return BrokenTts()


@pytest.fixture
def flaky_tts():
    """``flaky_tts(fails)``: see FlakyTts."""
    return FlakyTts


@pytest.fixture(autouse=True)
def no_tts_retry_delay(monkeypatch):
    """Keep the retry passes of ``pipeline.voice``, drop the waiting between them."""
    monkeypatch.setattr("tutor.prep.pipeline.TTS_RETRY_DELAYS_S", (0.0, 0.0))


@pytest.fixture
def make_materials():
    """``make_materials(handler=None)``: a MaterialSource whose ingest is an httpx mock
    (default: connection refused)."""
    return offline_materials


@pytest.fixture
def settings(tmp_path):
    return load_settings(data_dir=tmp_path / "data", tts="silent")


@pytest.fixture
def replay() -> ReplayModel:
    return ReplayModel(ROOT / "fixtures" / "scripts", ROOT / "fixtures" / "problems")


@pytest.fixture
def deps(settings, replay) -> PrepDeps:
    """Pipeline wiring with the golden stand-in for compiler + kernel (see test_integration.py for
    the real ones)."""
    return PrepDeps(
        model=replay,
        toolchain=GoldenToolchain(GOLDEN),
        tts=SilentTts(),
        materials=offline_materials(),
        lessons_dir=settings.lessons_dir,
    )


@pytest.fixture
def p01_lesson() -> Lesson:
    return Lesson.model_validate_json((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"))

# v0.4 provider protocol mock (docs/V04-ARCH.md §8)
from tutor.testing.fixtures import live_env, mock_server, provider_mock  # noqa: E402,F401
