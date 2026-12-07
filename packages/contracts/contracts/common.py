"""Shared primitives.

Conventions used by every contract:

* Times are integer milliseconds. Inside an ``Utt`` they are relative to the start of that utterance.
* Character offsets index Unicode code points of the string they refer to (``Utt.say`` or an
  ``AnchorLine.text``). All text is BMP, so this equals the JS UTF-16 index.
* Page coordinates are normalised to 0..1 (x to the right, y down, origin top-left of the page image).
* A ``Quad`` is 8 numbers ``[x0,y0, x1,y1, x2,y2, x3,y3]``: top-left, top-right, bottom-right,
  bottom-left of the (possibly rotated) box, in reading orientation.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = 1
COLUMN_W = 560


class Model(BaseModel):
    """Base class: unknown keys are an error, so typos in hand-written JSON are caught."""

    model_config = ConfigDict(extra="forbid")


Quad = Annotated[
    tuple[float, float, float, float, float, float, float, float],
    Field(description="[x0,y0,x1,y1,x2,y2,x3,y3] TL,TR,BR,BL, page-normalised 0..1"),
]
Vec3 = Annotated[tuple[float, float, float], Field(description="[x,y,z], right-handed, z up")]
Pair = Annotated[tuple[float, float], Field(description="two numbers: a plot2d point [x,y] in maths coordinates (y up)")]
