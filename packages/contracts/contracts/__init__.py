"""Shared contracts: the single source of truth. JSON Schema and TS types are generated from
these models by ``python -m contracts.gen`` (``pnpm gen:contracts``)."""

from .anchor import AnchorBlock, AnchorChar, AnchorIndex, AnchorLine
from .common import COLUMN_W, CONTRACT_VERSION, Quad, Vec3
from .kernel import (
    AskDecl,
    Call,
    CheckDecl,
    CheckResult,
    Fact,
    FactForm,
    KernelResult,
    LetDecl,
    ParamDecl,
    Proof,
    ProveDecl,
    Scene,
    SolidSpec,
    Term,
)
from .lesson import (
    Camera,
    Fig,
    Lesson,
    MarkRel,
    Material,
    MatStyle,
    Op,
    OpBase,
    OpFigMark,
    OpFigMeas,
    OpFigPulse,
    OpFigShow,
    OpFigView,
    OpMath,
    OpMatMark,
    OpMatView,
    OpText,
    Page,
    Qa,
    Run,
    Stanza,
    TextRole,
    TimeSpan,
    Utt,
)
from .ports import KernelPort, TtsPort, TtsResult, TtsWord
from .rest import LessonCreate, LessonCreated, LessonState, LessonStatus, MaterialCreated, MaterialDetail
from .session import (
    Ask,
    AsrFinal,
    BargeOnset,
    ClientCaps,
    DownMsg,
    ErrorMsg,
    Greet,
    Halt,
    LiveUtt,
    PlayState,
    Pos,
    Ready,
    Resume,
    ResumeAt,
    Ruling,
    TurnEnd,
    Typed,
    UpMsg,
)

__all__ = [n for n in dir() if not n.startswith("_")]
