"""The reading stanza ``b0`` (v0.6, docs/V05-ARCH.md §3.2, §3.5): one sentence of narration per line of the
problem text, each with a ``mark`` that underlines that line on the material. Deterministic, no model: it is
written as soon as the anchor index exists, so a new problem starts speaking within seconds while the model is
still writing the rest of the lesson.

    src = reading_script(bundle)            # a whole script: header, stanza b0, a temporary qa _fallback
    say = speakable_zh("PA⊥平面ABCD")       # "PA垂直于平面ABCD"

The script only quotes the material by anchor (``mark D1.q1.L2 rule``, a whole line, no quoted text), so rule 4
cannot fail on it, and every number it says is in the problem text (rule 2). It is compiled like any other
script (``Toolchain.compile``); the pipeline puts the compiled stanza in front of the model-written ones.
"""

from __future__ import annotations

import re
import unicodedata

from contracts import AnchorIndex

from .materials import MaterialBundle

STANZA = "b0"
TITLE = "读题"
BRIEF = "先把题目从头到尾读一遍"
OPENING = "我们先把题目读一遍。"
FALLBACK = "这个问题我先记下来，我们接着往下讲。"  # the temporary qa _fallback of a streamed lesson
FILLER = "我们稍等一下。"  # the temporary qa _filler: played when playback catches up with the preparation
ALIAS = "D1"
MAX_SAY = 120  # characters of one sentence; a longer line is cut at a comma

# symbol -> how it is read out (docs/V05-ARCH.md §3.2; the six of the spec first)
SPOKEN = {
    "⊥": "垂直于", "∥": "平行于", "//": "平行于", "∠": "角", "△": "三角形", "√": "根号", "²": "的平方",
    "³": "的立方", "≤": "小于等于", "≥": "大于等于", "≠": "不等于", "≈": "约等于", "=": "等于", "<": "小于",
    ">": "大于", "×": "乘", "÷": "除以", "±": "正负", "−": "减", "+": "加", "°": "度", "π": "派", "∈": "属于",
    "∉": "不属于", "∩": "交", "∪": "并", "⊆": "包含于", "∞": "无穷", "∵": "因为", "∴": "所以", "→": "到",
    "⇒": "推出", "⇔": "等价于", "≌": "全等于", "∽": "相似于", "⊙": "圆", "∅": "空集", "α": "阿尔法",
    "β": "贝塔", "θ": "西塔", "ω": "欧米伽", "λ": "兰姆达", "φ": "斐",
}
_POWER = re.compile(r"\^\{?([0-9A-Za-z]+)\}?")
_SYMBOLS = re.compile("|".join(re.escape(k) for k in sorted(SPOKEN, key=len, reverse=True)))
_JOIN = re.compile(r"[{}$_]")  # TeX grouping, math mode and subscripts: a_{10} is read "a10"
_DROP = re.compile(r"[\\@#`|]")  # TeX commands and script marks; @ { } are not allowed in narration (parser)
_SPACES = re.compile(r"\s+")


def _power(m: re.Match) -> str:
    p = m.group(1)
    return {"2": "的平方", "3": "的立方"}.get(p, f"的{p}次方")


def speakable_zh(text: str) -> str:
    """What the tutor says for a line of problem text: math symbols read out in Chinese (⊥ 垂直于, ∥ 平行于,
    ∠ 角, △ 三角形, √ 根号, ² 的平方, ≤ 小于等于 …), powers ``^2`` / ``^n`` read as 的平方 / 的n次方, TeX and script
    marks (``{ } $ \\ _ @ #``) dropped. Letters and digits stay as they are: rule 2 finds every number of the
    sentence in the problem text."""
    s = unicodedata.normalize("NFC", text)
    s = _POWER.sub(_power, s)
    s = _SYMBOLS.sub(lambda m: SPOKEN[m.group()], s)
    s = _JOIN.sub("", s)
    s = _DROP.sub(" ", s)
    s = _SPACES.sub(" ", s).strip()
    return s


def _sentences(text: str) -> list[str]:
    """One line as sentences of at most MAX_SAY characters (cut after a comma or a full stop)."""
    out: list[str] = []
    while len(text) > MAX_SAY:
        cut = max(text.rfind(p, 0, MAX_SAY) for p in "，。；,;")
        cut = cut + 1 if cut > 0 else MAX_SAY
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        out.append(text)
    return [s for s in out if any(ch.isalnum() for ch in s)]


def reading_lines(index: AnchorIndex, alias: str = ALIAS) -> list[str]:
    """The narration and action lines of stanza b0 (without its header)."""
    out = [f"> {OPENING}"]
    # A photo usually catches the edge of the neighbouring questions (the last options of the one above):
    # once the OCR found a question block, loose text blocks outside it are not read out.
    has_question = any(b.kind == "question" and b.lines for b in index.blocks)
    for block in index.blocks:
        if block.kind == "figure" or not block.lines:
            continue
        if has_question and block.kind != "question":
            continue
        first = True
        for line in block.lines:
            for k, say in enumerate(_sentences(speakable_zh(line.text))):
                out.append(f"> {say}")
                if first:
                    out.append(f"@0 view {alias} focus={block.id}")
                    first = False
                if k == 0:
                    out.append(f"@0 mark {alias}.{line.id} rule")
    return out


def reading_script(bundle: MaterialBundle, alias: str = ALIAS) -> str | None:
    """A script whose only stanza is b0, with the temporary qa branches a streamed lesson carries. None when the
    material has no line to read (a photo the OCR found nothing on)."""
    lines = reading_lines(bundle.index, alias)
    if len(lines) <= 1:
        return None
    body = "\n".join(lines)
    return (f"lesson gen 讲题\nuse {alias}\n\nstanza {STANZA} {TITLE}\nbrief {BRIEF}\n{body}\n\n"
            f"qa _fallback\n> {FALLBACK}\n\nqa _filler\n> {FILLER}\n")


TEMP_QAS = f"qa _fallback\n> {FALLBACK}\n\nqa _filler\n> {FILLER}\n"
