"""What a model is told about a lesson (docs/V04-ARCH.md §4.2, §4.3): the kernel facts it may cite
as slots, the entities of each figure, the stanza being played and what is already on the board.

Everything here is read from the lesson package (``script.bs``, ``kernel.json``) or from the kernel
results of a script being written. Nothing is computed: the model only ever sees values the kernel
produced, and it has to write them back as slots (``{=F.be}``), never as numbers.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from contracts import KernelResult

_SECTION = re.compile(r"^(stanza|qa)\s+(\S+)(?:\s+(.*))?$")
_FIG = re.compile(r"^fig\s+(\S+)\s+(\S+)")
_ACTION = re.compile(r"^@(\d+)\s+([A-Za-z_]+)\b")
BOARD_VERBS = ("show", "jot", "meas", "eq", "grid", "mark")  # what stays on the board after it happened


def kernel_results(data: Mapping[str, Any]) -> dict[str, KernelResult]:
    """``kernel.json`` of a package is ``{fig name: KernelResult}``; a golden ``pNN.kernel.json`` is
    one bare ``KernelResult``. Both are accepted."""
    if not data:
        return {}
    if "facts" in data and "name" in data:
        r = KernelResult.model_validate(data)
        return {r.name: r}
    return {name: v if isinstance(v, KernelResult) else KernelResult.model_validate(v) for name, v in data.items()}


def facts_table(results: Mapping[str, KernelResult]) -> str:
    """One line per slot the script may use, with the kernel's spoken and LaTeX forms."""
    out: list[str] = []
    for name, r in results.items():
        out.append(f"图 {name}（{r.fig.kind}）")
        for fact in r.facts.values():
            if fact.kind == "individual":
                out.append(f"  {{={name}.{fact.name}}}  个体 {fact.name}，读作「{fact.spoken}」")
                continue
            if fact.deg is not None:  # an angle: a slot without a format is in degrees (boardscript.nodes.slot_form)
                line = (f"  {{={name}.{fact.name}}}  {fact.expr}  读作「{fact.deg.spoken}」  LaTeX ${fact.deg.latex}$"
                        f"（角，默认角度制；弧度写 {{={name}.{fact.name}:rad}}，读作「{fact.spoken}」）")
            else:
                line = f"  {{={name}.{fact.name}}}  {fact.expr}  读作「{fact.spoken}」  LaTeX ${fact.latex}$"
            out.append(line)
        for proof in r.proofs.values():
            state = {"proved": "已证", "refuted": "不成立，不能用", "unknown": "未定，不能用"}[proof.status]
            out.append(f"  {{?{name}.{proof.name}}}  {proof.expr}  {state}：{proof.spoken}")
    return "\n".join(out) if out else "（没有内核事实）"


def _names(items: Iterable[Any], key: str = "id") -> list[str]:
    out = []
    for it in items:
        v = it.get(key) if isinstance(it, Mapping) else getattr(it, key, None)
        if v is not None:
            out.append(str(v))
    return out


def entity_list(results: Mapping[str, KernelResult]) -> str:
    """The things of each figure a ``show`` / ``pulse`` / ``mark`` / ``meas`` line can point at."""
    out: list[str] = []
    for name, r in results.items():
        fig = r.fig.model_dump(mode="json")
        kind = fig.get("kind")
        parts: list[str] = []
        if kind == "solid3d":
            parts.append("点 " + " ".join(f"{name}.{p}" for p in fig.get("pts", {})))
            edges = []
            for face in fig.get("faces", []):
                for a, b in zip(face, face[1:] + face[:1]):
                    if f"{b}{a}" not in edges and f"{a}{b}" not in edges:
                        edges.append(f"{a}{b}")
            body = fig.get("round")  # 2026-12: a cylinder / cone / frustum (no faces; rims and generatrices)
            if edges:
                parts.append("棱 " + " ".join(f"{name}.{e}" for e in edges))
            if fig.get("segs"):
                what = "轴、母线、半径和辅助线" if body else "辅助线"
                parts.append(f"{what} " + " ".join(f"{name}.{s}" for s in fig["segs"]))
            if fig.get("faces"):
                parts.append("面 " + " ".join(f"{name}.face({','.join(f)})" for f in fig["faces"]))
            parts.append(f"整体 {name}.body；直角记号 {name}.rt(X,Y,Z)（直角在 Y）；角 {name}.ang(X,Y,Z)")
            if body:
                parts.append(f"侧面展开（沿一条母线剪开、卷开摊平，括号里写那条母线，和展开图的 net … side 行一样）{name}.net(PA)")
            else:
                parts.append(f"展开（几个面绕公共棱转平，面的顺序和展开图的 net 行一样）{name}.net(EBC,ECD)")
        elif kind == "plot2d":
            parts.append("曲线 " + " ".join(f"{name}.{c}" for c in fig.get("curves", {})))
            if fig.get("pts"):
                parts.append("点 " + " ".join(f"{name}.{p}" for p in fig["pts"]))
            if fig.get("tables"):
                parts.append("表 " + " ".join(f"{name}.{t}" for t in fig["tables"]))
        elif kind == "chem":
            parts.append("物质 " + " ".join(f"{name}.{t}" for t in _names(fig.get("terms", []))))
            if fig.get("bridges"):
                parts.append("双线桥 " + " ".join(f"{name}.{b}" for b in _names(fig["bridges"])))
        elif kind == "pedigree":
            parts.append("个体 " + " ".join(f"{name}.{i}" for i in _names(fig.get("inds", []))))
            parts.append(f"整张图 {name}.chart；图例 {name}.legend；一代 {name}.gen(1)；子女 {name}.kids(X,Y)")
            if fig.get("tables"):
                parts.append("棋盘格 " + " ".join(f"{name}.{t}" for t in fig["tables"]))
        elif kind == "mol3d":
            parts.append("分子 " + " ".join(f"{name}.{m}" for m in _names(fig.get("mols", []))))
        elif kind == "plane2d":  # exact plane constructions and unfolded nets (2026-12: moved vertices are primed, D')
            parts.append("点 " + " ".join(f"{name}.{p}" for p in fig.get("pts", {})))
            items = fig.get("items", {})
            word = {"seg": "线段", "line": "直线", "poly": "多边形", "sector": "扇形（侧面展开图）", "circ": "圆",
                    "curve": "曲线", "angle": "角"}
            for k, w in word.items():
                names = [n for n, it in items.items() if it.get("kind") == k]
                if names:
                    parts.append(f"{w} " + " ".join(f"{name}.{n}" for n in names))
            parts.append(f"全部 {name}.all；关系记号 {name}.rt(X,Y,Z) {name}.eq(AB,CD) {name}.par(AB,CD)")
        out.append(f"图 {name}（{kind}）：" + "；".join(parts))
    return "\n".join(out) if out else "（没有图）"


# ---------------------------------------------------------------- the script, by position


@dataclass
class Sentence:
    say: str  # the `> ` line, as written (slots unexpanded)
    actions: list[str] = field(default_factory=list)


@dataclass
class Section:
    kind: str  # stanza | qa
    id: str
    title: str
    lines: list[str] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)


@dataclass
class ScriptView:
    """``script.bs`` cut into its parts, enough to tell a model where the lesson is."""

    head: list[str]  # lesson / use lines
    figs: dict[str, str]  # fig name -> block source
    kinds: dict[str, str]  # fig name -> kind
    sections: list[Section]

    @classmethod
    def parse(cls, src: str) -> "ScriptView":
        head: list[str] = []
        figs: dict[str, list[str]] = {}
        kinds: dict[str, str] = {}
        sections: list[Section] = []
        fig: str | None = None
        for raw in src.splitlines():
            line = raw.rstrip()
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if m := _FIG.match(s):
                fig = m.group(1)
                kinds[fig] = m.group(2)
                figs[fig] = [s]
                continue
            if m := _SECTION.match(s):
                fig = None
                sections.append(Section(m.group(1), m.group(2), (m.group(3) or "").strip(), [s]))
                continue
            if s.startswith(("lesson ", "use ")) and not sections:
                head.append(s)
                fig = None
                continue
            if fig is not None and raw[:1].isspace():
                figs[fig].append(line)
                continue
            fig = None
            if sections:
                sec = sections[-1]
                sec.lines.append(s)
                if s.startswith(">"):
                    sec.sentences.append(Sentence(s))
                elif _ACTION.match(s) and sec.sentences:
                    sec.sentences[-1].actions.append(s)
        return cls(head, {k: "\n".join(v) for k, v in figs.items()}, kinds, sections)

    def section(self, sid: str | None) -> Section | None:
        return next((s for s in self.sections if s.kind == "stanza" and s.id == sid), None)

    def stanza_text(self, stanza: str | None, utt: str | None) -> str:
        """The interrupted stanza with the sentence being played marked."""
        sec = self.section(stanza)
        if sec is None:
            return "（课还没有开始讲，或者位置未知）"
        k = _utt_index(utt, stanza)
        out = [sec.lines[0]]
        n = 0
        for line in sec.lines[1:]:
            if line.startswith(">"):
                n += 1
            mark = "   ← 播到这一句" if line.startswith(">") and n == k else ""
            out.append(line + mark)
        return "\n".join(out)

    def board(self, stanza: str | None, utt: str | None) -> list[str]:
        """Board actions (show / jot / meas / eq / grid / mark) of every sentence up to and including
        the one being played, in lesson order."""
        if stanza is None:
            return []
        out: list[str] = []
        k = _utt_index(utt, stanza)
        for sec in self.sections:
            if sec.kind != "stanza":
                continue
            last = len(sec.sentences) if sec.id != stanza else (k or len(sec.sentences))
            for sent in sec.sentences[:last]:
                for act in sent.actions:
                    m = _ACTION.match(act)
                    if m and m.group(2) in BOARD_VERBS:
                        out.append(f"{m.group(2)} {act[m.end():].strip()}")
            if sec.id == stanza:
                break
        return out

    def said(self, qa_id: str) -> str:
        sec = next((s for s in self.sections if s.kind == "qa" and s.id == qa_id), None)
        return "".join(s.say.lstrip("> ").strip() for s in sec.sentences) if sec else ""


def _utt_index(utt: str | None, stanza: str | None) -> int | None:
    """``b4.u2`` → 2 when it belongs to ``stanza``."""
    if not utt or not stanza or not utt.startswith(stanza + ".u"):
        return None
    tail = utt[len(stanza) + 2:]
    return int(tail) if tail.isdigit() else None
