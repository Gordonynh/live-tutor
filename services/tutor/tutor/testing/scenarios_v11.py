"""Scripted model answers for v1.1 (docs/V11-ARCH.md §10.3): drawing in live answers, on the p01 sample lesson
(figure F, solid3d), so the browser test ``apps/web/e2e/v11-draw.spec.ts`` runs with no real model.

One scenario, ``live_draw``, served by the protocol mock next to the others
(``python -m tutor.testing.provider_mock --port 7871 --scenario cube,series,live_draw``). The mock routes a request
to it when the request quotes p01's problem (``scenarios.combined``); the answer depends on the question, the
prompt version (``（live@v4）`` when the page declared ``greet.caps.draw``, ``（live@v3）`` otherwise) and on which
of the three requests of an answer it is:

========================  ===============================================  ====================================
question                  first request (live@v4)                          re-ask
========================  ===============================================  ====================================
``QUESTION_DRAW``         §3.7 (``drawing.EXAMPLE_NEW`` + seg EO on F)     —
``QUESTION_FLAT``         the acknowledgement, then a ``%`` block whose    continue re-ask (「第一句已经说给学生听
                          ``flat`` is not coplanar → reason ``draw``       了」): one more sentence, no drawing
``QUESTION_POLL``         draws on F and writes the pending poll's value   whole re-ask (「还没有播给学生」): the
                          with ``meas`` in the first sentence → ``poll``   same leak again → the answer falls back
========================  ===============================================  ====================================

Under live@v3 every question gets ``PLAIN`` (no ``%`` block), so a page without ``caps.draw`` sees an ordinary
answer. Any other request quoting p01 (another question, not a live request) gets ``!fallback``.

The poll case needs a lesson with a poll **and** a solid3d figure; none of the fixtures has one. ``prep_poll_lesson``
builds ``p01-drawpoll`` (p01 plus an open poll on BE after b3, ``POLL_BE``) into a data directory with the replay
model, no model call::

    LT_DATA_DIR=/tmp/lt-e2e scripts/py python -m tutor.testing.scenarios_v11 prep --tts silent
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
P01_PROBLEM_FILE = ROOT / "fixtures" / "problems" / "p01_pyramid_dihedral.md"
P01_SCRIPT = ROOT / "fixtures" / "scripts" / "p01.bs"
POLL_LESSON = "p01-drawpoll"

LIVE_MARKER = "讲到一半"  # MARKERS["live"]: every live@ prompt has it
V4_MARKER = "（live@v4）"
V3_MARKER = "（live@v3）"
CONTINUE_MARKER = "第一句已经说给学生听了"  # LiveAnswerer.reask_continue
REASK_MARKER = "还没有播给学生"  # LiveAnswerer.reask

QUESTION_DRAW = "为什么PC垂直于平面BDE"  # matches no qa branch of p01 (tests/live/test_answerer_draw.py)
QUESTION_FLAT = "截面BDE是什么形状"  # matches no qa branch either (score 0.49 < the threshold)
QUESTION_POLL = "为什么要先算PB和PC"  # asked while poll k1 of p01-drawpoll waits: the judge says "question"

ACK = "好问题，我们把截面单独画出来看。"
# §3.7 (``drawing.EXAMPLE_NEW``) with one more segment on F, so the lesson figure gets a visible addition (EO)
ANSWER_DRAW = f"""> {ACK}
% on F
% seg EO
% prove zc1 = perp(PC, plane(B,D,E))
% fig Y plane2d
% flat F BDE O
% seg EO
% angle t B E D
% prove zc2 = perp(EO, BD)
> @1BE、DE 都和 PC 垂直，又在平面 BDE 里相交，@2所以 {{?F.zc1}}，@3截面画在旁边。
@1 pulse F.BE F.DE
@2 show F.EO
@3 show Y.all
> @1在截面里，角 BED 就是我们要的平面角，@2{{?Y.zc2}}。
@1 mark Y.ang(B,E,D)
@2 pulse Y.EO
"""
# B, D, E and A are not coplanar (A is off the line BD of the base, where plane BDE meets it): WP11-2's flat_pts
# refuses the drawing, the first sentence has gone out → reason draw → continue re-ask
ANSWER_FLAT_BAD = f"""> {ACK}
% fig Y plane2d
% flat F BDEA
% seg EO
> @1BE 和 DE 都垂直于 PC，@2截面就是这个四边形。
@1 pulse F.BE F.DE
@2 show Y.all
"""
GO_ON = """> @1因为 {?F.c3}，又 {?F.c2}，PC 就垂直于截面里两条相交的直线。
@1 pulse F.BE F.DE
"""
# the drawing measures BE while the poll on BE waits: poll_leak (the meas text) → reason poll, before any sentence
ANSWER_POLL_LEAK = """% on F
% ask zbe = len(B, E)
% seg BO
> @1我们直接把 BE 的长度标在图上。
@1 meas F.BE = {=F.zbe}
> 这样就不用先算 PB 和 PC 了。
"""
PLAIN = """> 好问题，我们看一下。
> @1BE 和 DE 都和 PC 垂直，@2{?F.c3}。
@1 pulse F.BE F.DE
@2 mark F.rt(B,E,P)
"""
FALLBACK = "!fallback\n"

POLL_BE = r"""poll k1 after=b3 open expect={=F.be} wait=60
> 先自己算一算：BE 的长度是多少？
+ 对，@1BE 就是{=F.be}。
@1 meas F.BE = {=F.be}
- 提示一下：三角形 PBC 是直角三角形，BE 是斜边 PC 上的高。
= 我们一起算：@1BE 等于 PB 乘 BC 再除以 PC，就是{=F.be}。
@1 meas F.BE = {=F.be}
"""
# what the page must never show while k1 waits (the expected value, in the spellings the board and captions use)
POLL_VALUE_SPELLINGS = ("\\sqrt{6}", "√6", "√{6}", "根号六", "根号 6", "2\\sqrt6")


def p01_problem() -> str:
    from ..modelport.replay import problem_body

    return problem_body(P01_PROBLEM_FILE.read_text(encoding="utf-8"))


def poll_script() -> str:
    """p01's script with ``POLL_BE`` right after stanza b3 (before ``stanza b4``)."""
    src = P01_SCRIPT.read_text(encoding="utf-8")
    anchor = "\nstanza b4 "
    if src.count(anchor) != 1:
        raise ValueError("p01.bs: stanza b4 must be there exactly once")
    src = src.replace("lesson p01 ", f"lesson {POLL_LESSON} ", 1)
    return src.replace(anchor, f"\n{POLL_BE.strip()}\n{anchor}", 1)


# ---------------------------------------------------------------- reading a request (either protocol)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return ""


def messages(body: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
    """``(system, [(role, text), …])`` of an Anthropic Messages or OpenAI chat-completions body."""
    system = _text(body.get("system"))
    turns: list[tuple[str, str]] = []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role, text = str(m.get("role", "")), _text(m.get("content"))
        if role in ("system", "developer"):
            system += text
        else:
            turns.append((role, text))
    return system, turns


_QUESTION = re.compile(r"<question>\n(.*?)\n</question>", re.S)


def prompt_version(body: dict[str, Any]) -> str | None:
    """``"live@v4"`` / ``"live@v3"`` for a live request, else None."""
    system, turns = messages(body)
    text = system + "".join(t for _, t in turns[:1])
    if LIVE_MARKER not in text:
        return None
    return "live@v4" if V4_MARKER in system else "live@v3" if V3_MARKER in system else "live@?"


def classify(body: dict[str, Any]) -> tuple[str | None, str, str]:
    """``(version, question, kind)``: kind is ``first``, ``reask`` (whole) or ``continue``."""
    version = prompt_version(body)
    _, turns = messages(body)
    first = turns[0][1] if turns else ""
    m = _QUESTION.search(first)
    question = "".join(m.group(1).split()) if m else ""
    users = [t for role, t in turns[1:] if role == "user"]
    kind = "first"
    if users and CONTINUE_MARKER in users[-1]:
        kind = "continue"
    elif users and REASK_MARKER in users[-1]:
        kind = "reask"
    return version, question, kind


class LiveDraw:
    """The ``live_draw`` scenario: ``reply(body)`` for the mock, ``seen`` the (version, question key, kind) of every
    live request it answered (no question text)."""

    name = "live_draw"
    heard = QUESTION_DRAW

    def __init__(self) -> None:
        self.problem = p01_problem()
        self.seen: list[tuple[str | None, str, str]] = []

    @staticmethod
    def key(question: str) -> str:
        for k, q in (("draw", QUESTION_DRAW), ("flat", QUESTION_FLAT), ("poll", QUESTION_POLL)):
            if q in question:
                return k
        return "other"

    def answer(self, version: str | None, question: str, kind: str) -> str:
        if version is None:
            return FALLBACK
        k = self.key(question)
        if k == "poll":
            return ANSWER_POLL_LEAK  # the same leak on the re-ask: the answer falls back
        if version != "live@v4":
            return PLAIN if k != "other" else FALLBACK
        if k == "draw":
            return ANSWER_DRAW
        if k == "flat":
            return GO_ON if kind == "continue" else ANSWER_FLAT_BAD
        return FALLBACK

    def reply(self, body: dict[str, Any]) -> str:
        version, question, kind = classify(body)
        self.seen.append((version, self.key(question), kind))
        return self.answer(version, question, kind)


def register(table: dict[str, dict[str, Any]]) -> None:
    """Add ``live_draw`` to a registry shaped like ``scenarios.SCENARIOS`` (the command-line mock's)."""
    try:
        sc = LiveDraw()
    except OSError:  # outside the repository (no fixtures/problems)
        return
    table[LiveDraw.name] = {"reply": sc.reply, "heard": sc.heard, "make": LiveDraw, "problem": sc.problem,
                            "instance": sc}


# ---------------------------------------------------------------- the poll lesson


def prep_poll_lesson(data_dir: Path | None = None, tts: str = "silent", lesson_id: str = POLL_LESSON) -> int:
    """Prepare ``p01-drawpoll`` (``poll_script``) into ``data_dir`` (default ``LT_DATA_DIR``) with the replay model:
    the hand-written variant mechanism of ``tutor-prep p03-poll``, from a temporary scripts folder, so no fixture
    file is added. Exit code as ``tutor-prep``: 0 ready, 1 failed."""
    from dataclasses import replace

    from ..modelport.provider import ReplayFirst
    from ..modelport.replay import ReplayModel
    from ..prep.config import load_settings
    from ..prep.pipeline import prepare
    from ..prep.wiring import default_deps

    settings = load_settings(**({"data_dir": Path(data_dir).resolve()} if data_dir else {}))
    deps = default_deps(settings, tts)
    with tempfile.TemporaryDirectory(prefix="lt-v11-") as tmp:
        problems, scripts = Path(tmp) / "problems", Path(tmp) / "scripts"
        problems.mkdir()
        scripts.mkdir()
        shutil.copy(P01_PROBLEM_FILE, problems / P01_PROBLEM_FILE.name)
        shutil.copy(P01_SCRIPT, scripts / "p01.bs")
        (scripts / f"{lesson_id}.bs").write_text(poll_script().replace(f"lesson {POLL_LESSON} ", f"lesson {lesson_id} "),
                                                 encoding="utf-8")
        replay = ReplayModel(scripts_dir=scripts, problems_dir=problems)
        provider = getattr(deps.model, "provider", None)
        model = ReplayFirst(replay, provider) if provider is not None else replay
        state = asyncio.run(prepare(lesson_id, replace(deps, model=model), text=p01_problem(), hint=lesson_id))
    if state.status != "ready":
        print(f"{lesson_id}: {state.status} {state.reason}\n{state.message}", file=sys.stderr)
        return 1
    polls = [p.id for p in state.lesson.polls]
    print(f"{lesson_id}: ready → {settings.lessons_dir / lesson_id} (polls {', '.join(polls) or '-'})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tutor.testing.scenarios_v11")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep", help=f"prepare the e2e lesson {POLL_LESSON} (p01 + an open poll on BE after b3)")
    p.add_argument("--data", type=Path, help="data directory (default: LT_DATA_DIR)")
    p.add_argument("--tts", choices=["edge", "silent"], default="silent")
    p.add_argument("--id", default=POLL_LESSON)
    sub.add_parser("show", help="print the scripted answers (JSON)")
    args = ap.parse_args(argv)
    if args.cmd == "prep":
        return prep_poll_lesson(args.data, args.tts, args.id)
    print(json.dumps({"draw": ANSWER_DRAW, "flat": ANSWER_FLAT_BAD, "go_on": GO_ON, "poll": ANSWER_POLL_LEAK,
                      "plain": PLAIN, "poll_block": POLL_BE}, ensure_ascii=False, indent=1))
    return 0


__all__ = ["ACK", "ANSWER_DRAW", "ANSWER_FLAT_BAD", "ANSWER_POLL_LEAK", "GO_ON", "LiveDraw", "PLAIN", "POLL_BE",
           "POLL_LESSON", "POLL_VALUE_SPELLINGS", "QUESTION_DRAW", "QUESTION_FLAT", "QUESTION_POLL", "classify",
           "messages", "poll_script", "prep_poll_lesson", "prompt_version", "register"]


if __name__ == "__main__":
    raise SystemExit(main())
