"""Anchor index produced by ingest (MVP-ARCH §4.5).

Ids are relative to the material: block ``q1``, its lines ``q1.L1``…, its figure ``q1.fig1``.
A script refers to them through the lesson alias: ``D1.q1.L2``. ``OpMatMark.src`` uses the
relative form: ``q1.L1[22:30]``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import Model, Quad
from .lesson import Page


class AnchorChar(Model):
    c: str = Field(description="one character")
    q: Quad
    conf: float


class AnchorLine(Model):
    id: str = Field(description='"<block id>.L<n>", n from 1')
    text: str = Field(description="exactly the concatenation of chars[i].c, no spaces")
    conf: float
    quad: Quad
    chars: list[AnchorChar]

    @model_validator(mode="after")
    def _text_matches_chars(self) -> "AnchorLine":
        if "".join(ch.c for ch in self.chars) != self.text:
            raise ValueError(f"{self.id}: text must equal the concatenation of chars")
        return self


class AnchorBlock(Model):
    id: str = Field(description='"q<n>" for a question, "q<n>.fig<m>" for its figures')
    page: int
    kind: Literal["question", "figure", "text"]
    quad: Quad
    lines: list[AnchorLine] = Field(description="empty for figures")


class AnchorIndex(Model):
    material: str = Field(description="material id")
    sha256: str = Field(description="hex digest of the uploaded file")
    pages: list[Page]
    blocks: list[AnchorBlock]
