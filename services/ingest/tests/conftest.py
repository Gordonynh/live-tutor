import json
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
