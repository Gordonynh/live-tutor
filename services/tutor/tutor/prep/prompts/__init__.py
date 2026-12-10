"""Prompt files (docs/V04-ARCH.md §4.4): ``<name>.v<version>.md`` next to this module.

    p = prompt("fig")                     # newest version of fig
    system = p.render(cheatsheet=..., example=...)
    req.prompt = p.id                     # "fig@v1": part of the model response cache key

A file is a small header between ``---`` lines (``name``, ``version``, ``role``, ``inputs``) and a
Chinese body whose ``{{placeholders}}`` are the header's ``inputs``. ``render`` refuses a missing
or an unknown placeholder, so a prompt and its caller cannot drift apart silently.

The cheat sheet (templates, constructors, measures, verbs, slot syntax) is generated from the
parser's whitelists in ``boardscript.parser``, not copied by hand (§4.4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
_FILE = re.compile(r"^([a-z]+)\.v(\d+)\.md$")
_SLOT = re.compile(r"\{\{(\w+)\}\}")

# The hand-written lesson shown as the example for each figure kind.
KIND_EXAMPLE = {"solid3d": "p01", "plot2d": "p03", "chem": "p04", "pedigree": "p05", "mol3d": "p06"}
# Guessing the kind of figure from the problem text, before the model has written a fig line.
_KIND_WORDS = (
    ("pedigree", ("遗传", "系谱", "基因", "患病", "显性", "隐性", "杂交", "自交", "配子")),
    ("mol3d", ("分子", "杂化", "空间构型", "键角", "价层电子对", "VSEPR", "孤电子对")),
    ("chem", ("配平", "氧化", "还原", "化学方程式", "反应", "电子转移", "离子")),
    ("plot2d", ("函数", "f(x)", "导数", "单调", "极值", "最大值", "最小值", "零点", "图像")),
    ("solid3d", ("棱锥", "棱柱", "正方体", "长方体", "二面角", "平面", "垂直", "四面体", "体积")),
)


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    role: str
    inputs: tuple[str, ...]
    body: str

    @property
    def id(self) -> str:
        return f"{self.name}@v{self.version}"

    def render(self, **values: str) -> str:
        missing = set(self.inputs) - set(values)
        extra = set(values) - set(self.inputs)
        if missing or extra:
            raise KeyError(f"prompt {self.id}: missing {sorted(missing)}, unknown {sorted(extra)}")
        return _SLOT.sub(lambda m: str(values[m.group(1)]), self.body)


def _parse(path: Path) -> Prompt:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: no header")
    head: dict[str, str] = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        head[key.strip()] = value.strip()
    inputs = tuple(x.strip() for x in head.get("inputs", "").strip("[]").split(",") if x.strip())
    body = text[m.end():].strip() + "\n"
    used = set(_SLOT.findall(body))
    if used != set(inputs):
        raise ValueError(f"{path.name}: placeholders {sorted(used)} != inputs {sorted(inputs)}")
    return Prompt(head["name"], int(head["version"]), head.get("role", ""), inputs, body)


@cache
def prompt(name: str, version: int | None = None) -> Prompt:
    """The prompt ``name`` at ``version`` (default: the newest file)."""
    found = {int(m.group(2)): p for p in HERE.glob(f"{name}.v*.md") if (m := _FILE.match(p.name)) and m.group(1) == name}
    if not found:
        raise FileNotFoundError(f"no prompt file {name}.v*.md in {HERE}")
    v = version if version is not None else max(found)
    if v not in found:
        raise FileNotFoundError(f"no prompt file {name}.v{v}.md")
    p = _parse(found[v])
    if p.name != name or p.version != v:
        raise ValueError(f"{found[v].name}: header says {p.id}")
    return p


def guess_kind(problem: str) -> str:
    for kind, words in _KIND_WORDS:
        if any(w in problem for w in words):
            return kind
    return "solid3d"


def example(examples_dir: Path, kind: str, figs_only: bool = False) -> str:
    """The hand-written lesson for ``kind`` (comments dropped), or only its header and fig blocks."""
    fid = KIND_EXAMPLE.get(kind, "p01")
    path = Path(examples_dir) / f"{fid}.bs"
    if not path.is_file():
        return "（没有例子）"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
    if figs_only:
        cut = next((i for i, ln in enumerate(lines) if ln.startswith(("stanza ", "qa "))), len(lines))
        lines = lines[:cut]
    return "\n".join(ln for i, ln in enumerate(lines) if ln.strip() or (i and lines[i - 1].strip())).strip()


@cache
def cheatsheet(layer: str = "all") -> str:
    """``layer``: "model" (fig blocks), "present" (stanza / qa) or "all"."""
    from boardscript import parser as p
    from boardscript.compiler import QA_VERBS

    j = lambda xs: " ".join(sorted(xs))  # noqa: E731
    model = [
        "【模型层】fig <名> <种类>，种类：" + j(p.FIG_KINDS) + "；每种图可用的语句（按顺序）：",
        *[f"  {kind}：{' / '.join(heads)}（必需：{p.REQUIRED[kind]}）" for kind, heads in p.KIND_HEADS.items()],
        "  solid3d 模板：" + j(p.TEMPLATES) + "；底面：" + j(p.BASES) + "；模板参数键：" + j(p.SOLID_KEYS),
        "  solid3d 构造子（let）：" + j(p.CONSTRUCTORS) + "；度量（ask）：" + j(p.MEASURES)
        + "；关系（prove）：" + j(p.PREDICATES) + "；对象：" + j(p.OBJECTS),
        "  plot2d 度量：" + j(p.PLOT_MEASURES) + "；关系：" + j(p.PLOT_PREDICATES) + "；函数体可用：" + j(p.FUNC_FNS),
        "  chem 度量：" + j(p.CHEM_MEASURES) + "；关系：" + j(p.CHEM_PREDICATES),
        "  pedigree 度量：" + j(p.PED_MEASURES) + "；关系：" + j(p.PED_PREDICATES) + "；遗传方式：" + " ".join(p.MODES)
        + "；性别：" + " ".join(p.SEXES) + "；表型：" + " ".join(p.PHENOS) + "；个体编号如 I1 II2 III1",
        "  mol3d 度量：" + j(p.MOL_MEASURES) + "；关系：" + j(p.MOL_PREDICATES) + "；构型：" + " ".join(p.SHAPES),
        "  点名：一个大写字母加可选数字（A、A1）；两个点名连写是线段（PC、A1M）；没有坐标字面量。",
    ]
    present = [
        "【呈现层】stanza <id> <标题> 或 qa <id> <触发短语1> | <触发短语2> …，下面是讲稿和动作：",
        "  > 讲稿，@n 写在要触发动作的那个字前面（@0 指句首），可含槽位",
        "  @n <动词> <对象…> [键=值…] [:= 文本或 LaTeX]",
        "  动词：" + j(p.VERBS) + "；qa 分支里只许：" + j(QA_VERBS),
        "  jot 的角色：" + j(p.ROLES) + "；材料标注样式：" + j(p.STYLES),
        "  槽位：{=F.x} 取内核算出的值（讲稿里念成中文读法），{=F.x:deg} 取角度制，{?F.c1} 念出一条已证的断言",
        "  引用：F.P、F.PC、F.face(P,A,C)、F.ang(B,E,D)、F.rt(B,E,P)（直角在中间那个点）、F.body；"
        "材料 D1.q1.L2 ~\"引文\"（引文与该行原文一字不差）",
        "  保留的问答分支：qa _fallback（兜底，不带触发短语）、qa _filler（垫话，不带触发短语）",
    ]
    return "\n".join({"model": model, "present": present}.get(layer, model + present))


RULES = """1. 引用的图、点、线、面、事实、断言、材料锚点必须存在且类型相符；不能新增脚本里没有的实体或事实。
2. 讲稿、jot、eq 里的阿拉伯数字，要么写成槽位，要么原样出现在题目原文里；汉字数词也一样（「三分之二」这种算出来的值必须用槽位）。
3. mark 的关系标记（直角、平行、相等）要内核确认成立；{?F.c} 只能用状态为「已证」的断言。
4. 材料引文 ~"…" 必须和锚点那一行的原文一字不差（去空格、统一全半角后）。
5. $…$ 和 eq 的公式里不能有中文。
6. 每个 ask 至少被引用一次；check 写的是你自己算的答案，内核会核对。"""
