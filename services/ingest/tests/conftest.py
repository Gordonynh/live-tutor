import importlib.util
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from contracts import AnchorIndex
from ingest.index import Built, build

GOLDEN = Path(__file__).resolve().parents[3] / "fixtures" / "golden"


@dataclass
class Sample:
    built: Built
    golden: AnchorIndex
    seconds: float  # wall time of build(), OCR models already loaded

    @property
    def index(self) -> AnchorIndex:
        return self.built.index


@pytest.fixture(scope="session")
def samples() -> dict[str, Sample]:
    from ingest.ocr import get_engine

    get_engine()
    out = {}
    for mid in ("d1", "d2"):
        t = time.perf_counter()
        built = build((GOLDEN / f"{mid}.png").read_bytes(), mid)
        dt = time.perf_counter() - t
        golden = AnchorIndex.model_validate(json.loads((GOLDEN / f"{mid}.index.json").read_text(encoding="utf-8")))
        out[mid] = Sample(built, golden, dt)
    return out


@pytest.fixture(scope="session")
def d1(samples) -> Sample:
    return samples["d1"]


@pytest.fixture(scope="session")
def d2(samples) -> Sample:
    return samples["d2"]


# ---------------------------------------------------------------- v0.9 synthetic papers (WP9-D)
#
# ``papers`` generates fixtures/papers/specs/*.json into fixtures/papers/.gen/ (cached by spec hash, outside git;
# LT_PAPERS_DIR overrides) on first use and skips when local Chrome / node / the font is missing. See
# fixtures/papers/README.md for the truth format and fixtures/tools/split_score.py for scoring a SplitPlan.

TOOLS = Path(__file__).resolve().parents[3] / "fixtures" / "tools"


def _tool(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up while the class is built
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def make_papers():
    """The generator module (fixtures/tools/make_papers.py)."""
    return _tool("make_papers")


@pytest.fixture(scope="session")
def split_score():
    """The scorer module (fixtures/tools/split_score.py): ``score(plan, truth, layouts)``, ``aggregate``,
    ``check(summary, "pdf" | "scan")``, ``score_layout(layout, truth_page)``."""
    return _tool("split_score")


@pytest.fixture(scope="session")
def papers(make_papers):
    """name → ``make_papers.Paper`` (``pdf``, ``truth``, ``scan_pdf``, ``scan_truth``, ``photos``, ``acceptance``)
    for every spec; generated once per spec change."""
    try:
        return make_papers.generate(log=lambda *_: None)
    except make_papers.Unavailable as e:
        pytest.skip(f"synthetic papers need local Chrome: {e}")


@pytest.fixture(scope="session")
def acceptance_papers(papers):
    """The papers the §10.1 thresholds apply to (all but the deliberately messy one)."""
    return {k: p for k, p in papers.items() if p.acceptance}
