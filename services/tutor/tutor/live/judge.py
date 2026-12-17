"""Judge: mark a student's answer to a poll (docs/V05-ARCH.md §3.4, steps 1–5). Deterministic, no model.

    judged = judge(poll, text="三分之二倍根号六")       # spoken or typed
    judged = judge(poll, pick="B")                      # a tapped option
    judged = judge_reply(poll, reply)                   # contracts.Reply
    judged.outcome   # "right" | "wrong" | "unclear" | "question"
    judged.pick      # choice polls: the letter read (tapped, said or matched by value), for poll.result.pick
    judged.rule      # why, as a code (below); never any text of the answer

The poll must be the server's copy (``Poll.key`` set); a trimmed poll raises ``ValueError``. Session
bookkeeping (tries, hint after the first wrong answer, reveal after the second, timeouts) is the session's
business (WP6-D); the judge only reads one answer.

Order of the steps
------------------
1. **Question or pass first.** A hint request (提示 / 提醒) is a pass (``wrong``, rule ``pass``: the
   session plays the hint). A question word that asks for an explanation (为什么, 怎么, 什么意思, 没听懂,
   再讲一遍 …) or for a fact (多少, 几, 什么, 哪) makes the answer a ``question`` even when it has a number
   in it (「为什么是二十九」). 吗 / 是不是 / 对吗 / ？ only make it a question when no answer can be read:
   「是二十九吗」 is a tentative answer and is judged.
2. **Options** (choice polls). ``pick`` (tap) is taken as is. In text: a letter ``A``–``D`` (full-width
   too; a lone lower-case letter or one after 选 / 是), an ordinal 第二个 / 选二 / 选项二 / 二号; a letter
   after 不是 / 不选 is struck out. Otherwise the answer is read as a value and compared with the value of
   every option (``PollKey.opts``), then folded and compared with every option's reading (``PollOpt.spoken``).
3. **Values** (open polls, and choice answers given as a value). The text is folded (NFKC, financial
   numerals, 两 → 二, ``²`` → ``^2``, LaTeX ``\\frac`` ``\\sqrt`` ``\\pi`` …), cut after the last 等于 / = / 是 / 为
   (「a 十等于二十九」 → 二十九) and read with a small parser of spoken and written math: Arabic and Chinese
   numerals (``compiler.zh_number``), decimals, 负 / 正, 三分之二, 一又二分之一, 百分之五十, 根号 / 根号下 / √ /
   三次根号, 二倍根号六 / 二倍的根号六, 派 / π / 圆周率 (not 派 inside 派对, 一派胡言 …), 度 / °, 的平方, ^, 加 减 乘
   除以, 括号. 「X 分之 Y 加 Z」 is read both ways
   (the kernel's own reading 「二分之一加根号五」 = (1+√5)/2, and 1/2+√5); either reading may match.
   The value is compared exactly (SymPy, ``simplify(a − b) == 0`` after a 30-digit numeric screen). A
   decimal answer is right when it is the expected value rounded half up to the places said, with at least
   two significant figures (√6/3 → 「零点八二」 is right); cut off instead of rounded (2/3 → 「零点六六」) or
   rounded to one significant figure (√6/3 → 「零点八」) it is ``unclear`` (close: ask again, do not mark it
   wrong). Degrees and radians convert both ways for angles. Several different numbers: after a correction
   word (不对, 说错了, 应该是) the last one counts; otherwise they are a hedge (「二十八还是二十九」, 「2 9」) →
   ``unclear``.
4. **Sets and intervals.** 「一和三」, 「x 等于一或三」, 「x 大于一小于三」, 「一小于 x 小于三」, 「x≤-1 或 x>4」,
   「负无穷到一和三到正无穷」, 开区间 / 闭区间 / 左开右闭 …, bracket notation through the kernel's whitelist
   reader (``kernel.vet.latex_in.read_set``), 无解 / 空集, 全体实数. 且 intersects, 或 unites, a comma / 和
   between two inequalities intersects when that leaves something (「x 大于一，x 小于三」) and unites
   otherwise. A range said with 到 and no 开 / 闭 is compared by its ends only (the kernel itself reads
   monotonic intervals that way). Systems: 「x 等于二，y 等于一」 or ``(2,1)``, in the order of the
   expected reading.
5. **Unreadable → ``unclear``**, never ``wrong``: no value, a value that does not parse, a hedge, a letter
   that is not an option. Pass phrases with no value (不会, 不知道, 算不出来) are ``wrong`` (rule ``pass``);
   waiting phrases (等一下, 让我想想) are ``unclear`` (rule ``wait``, the session may just restart the timer).

The result lives in session memory only. This module logs ``poll id + outcome + rule`` at debug level and
nothing of the answer (§3.4 step 5; minors' privacy).

Rule codes: ``tap`` ``letter`` ``ordinal`` ``value`` ``approx`` ``set`` ``spoken`` (how a right / wrong was
read); ``question`` ``pass`` ``wait`` ``none`` (nothing readable) ``many`` (a hedge, several letters) ``vague``
(十几) ``off`` (a letter or ordinal that is not an option) ``trunc`` (a decimal cut off instead of rounded, or
rounded to one significant figure: asked again).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

import sympy as sp

from boardscript.compiler import fold_numerals, zh_number
from contracts import Poll, PollOutcome, PollValue, Reply

log = logging.getLogger("tutor.live.judge")

UNCLEAR_SAY = "你能说一下算出来的数吗？"  # the fixed sentence of an unclear answer (§3.3)
MAX_TEXT = 200  # longer answers are cut (a transcript, not an essay)
MAX_EXP = 64  # |exponent| the parser accepts
MAX_DIGITS = 15
MAX_DEPTH = 24  # brackets and roots inside one another
MAX_BITS = 4096  # size of a rational power the parser builds
LETTERS = "ABCD"


@dataclass(frozen=True)
class Judged:
    outcome: PollOutcome  # only right / wrong / unclear / question; timeout and skipped are the session's
    pick: str | None = None
    rule: str = "none"


# ------------------------------------------------------------------ public API


def judge(poll: Poll, text: str | None = None, pick: str | None = None) -> Judged:
    """Mark one answer to ``poll`` (the server's copy, with ``key``)."""
    if poll.key is None:
        raise ValueError(f"poll {poll.id} has no key: the judge needs the server's copy of the lesson")
    out = _judge(poll, text, pick)
    log.debug("poll %s: %s (%s)", poll.id, out.outcome, out.rule)
    return out


def judge_reply(poll: Poll, reply: Reply) -> Judged:
    return judge(poll, text=reply.text, pick=reply.pick)


# ------------------------------------------------------------------ words

_HINT = re.compile(r"提示|提醒一下|给点思路|给个思路|点拨")
_EXPLAIN = re.compile(
    r"为什么|为啥|怎么|怎样|如何|什么意思|啥意思|什么叫|没听懂|听不懂|不懂|不明白|不理解|没明白|没听清|听不清|"
    r"再说一遍|再讲一遍|再说一次|再讲一次|再讲|重讲|能不能|可不可以|可以吗|能吗")
_FACT = re.compile(r"多少|什么|啥|哪|谁|(?<![十百千好])几(?![何乎遍次十百千])")
_PROBE = re.compile(r"[?？]|吗|么$|是不是|对不对|对吧|是吧|呢")
_PASS = re.compile(r"不会|不知道|不清楚|不晓得|算不出|没算出|想不出|做不出|没做出|放弃|跳过|不想做|太难|告诉我答案|"
                   r"直接说答案|公布答案|说答案吧|没思路")
_WAIT = re.compile(r"等一下|等等|稍等|等会|让我想想|我想想|想一想|想一下|还在算|正在算|在算|算一下|我算算")
_VAGUE = re.compile(r"[十百千]几|几[十百千]|[一二三四五六七八九]+[一二三四五六七八九]个?左右")
_CORRECT = re.compile(r"(?<!对)不对|错了|说错|哦不|不不|更正|改一下|改成|应该是|我是说")
# FIX6 #6: a clause that justifies (因为 x 加一等于零) holds no answer; it is dropped before reading
_BECAUSE = re.compile(r"(?:因为|由于|因|since|because)[^,;。]*", re.I)
# FIX6 #7: 正负一 / ±1 is two values (a hedge for one number, a set for a set)
_PLUSMINUS = re.compile(r"(?:正负|±)\s*((?:根号下?|√)?[零一二三四五六七八九十百千万\d.]+(?:分之(?:根号)?[零一二三四五六七八九十百千万\d.]+)?)")
# FIX6 #7: 选二 is the second option, or the option whose value is 2
_XUAN_N = re.compile(r"选([一二三四1-4])(?!个|项|号|分之|十|点|倍|根|百)")
# words that only contain a numeral and say no value; blanked before reading
_WORDS = re.compile(
    r"第[零〇一二三四五六七八九十百千\d]+(?:项|个|问|步|题|小题|种|行|列|象限)?|一下|一起|一样|一定|一共|一般|一直|一遍|一些|"
    r"一会儿?|万一|统一|唯一|一点儿|一步|一眼|一边|一致|一切|几何|几乎|"
    r"平方厘米|平方分米|平方千米|平方米|立方厘米|立方分米|立方米")
_FILLER = re.compile(r"我觉得|我认为|我猜|我算的|我算出来|算出来|应该|可能|大概|好像|答案|结果|嗯|呃|啊|哦|吧|呢|吗|"
                     r"是不是|对不对|对吧|是吧|对吗|是吗|[?？!！。]")


def _fold(text: str) -> str:
    """NFKC, financial numerals, 两 → 二, superscripts, LaTeX commands → plain symbols."""
    s = text[:MAX_TEXT].replace("²", "^2").replace("³", "^3")
    s = unicodedata.normalize("NFKC", s)
    s = fold_numerals(s).replace("负的", "负").replace("两", "二").replace("〇", "零").replace("−", "-").replace("–", "-")
    s = s.translate(_DASHES)  # FIX6 #8: ‐ ‑ ‒ (U+2010–2012) are minus too
    s = _latex(s)
    s = _PLUSMINUS.sub(r"\1或负\1", s)  # FIX6 #7
    # FIX6 #8: 根号六的二倍 = 2√6, 根号六的一半 = √6 / 2
    s = re.sub(r"的([零一二三四五六七八九十百\d.]+)倍", r"×\1", s).replace("的一半", "÷2")
    return s


_DASHES = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-"})


def _brace(s: str, i: int) -> tuple[str, int] | None:
    """Content of the {...} group starting at s[i] == '{' and the index after it."""
    if i >= len(s) or s[i] != "{":
        return None
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
    return None


def _char(s: str, i: int) -> tuple[str, int] | None:
    """One-character argument of a command written without braces (``\\frac23``)."""
    while i < len(s) and s[i] == " ":
        i += 1
    return (s[i], i + 1) if i < len(s) and s[i].isalnum() else None


_TEX_SIMPLE = (
    (r"\left", ""), (r"\right", ""), (r"\,", ""), (r"\;", ""), (r"\!", ""), (r"\quad", ""),
    (r"\cdot", "*"), (r"\times", "*"), (r"\div", "÷"), (r"\pi", "π"), (r"\infty", "∞"),
    (r"^{\circ}", "°"), (r"^\circ", "°"), (r"\circ", "°"), (r"\leqslant", "≤"), (r"\geqslant", "≥"),
    (r"\leq", "≤"), (r"\geq", "≥"), (r"\le", "≤"), (r"\ge", "≥"), (r"\lt", "<"), (r"\gt", ">"), (r"\neq", "≠"),
    (r"\ne", "≠"), (r"\cup", "∪"), (r"\cap", "∩"), (r"\varnothing", "∅"), (r"\emptyset", "∅"),
    (r"\mathbb{R}", "R"), (r"\{", "⦃"), (r"\}", "⦄"), (r"\%", "%"), (r"\approx", "≈"),
)


def _latex(s: str) -> str:
    if "\\" not in s:
        return s
    out, i = [], 0
    while i < len(s):
        for cmd in (r"\dfrac", r"\tfrac", r"\frac"):
            if s.startswith(cmd, i):
                a = _brace(s, i + len(cmd)) or _char(s, i + len(cmd))
                b = (_brace(s, a[1]) or _char(s, a[1])) if a else None
                if a and b:
                    out.append(f"(({_latex(a[0])})/({_latex(b[0])}))")
                    i = b[1]
                    break
        else:
            if s.startswith(r"\sqrt", i):
                j = i + 5
                n = "√"
                if j < len(s) and s[j] == "[":
                    k = s.find("]", j)
                    if k > 0 and s[j + 1 : k].strip() == "3":
                        n, j = "∛", k + 1
                a = _brace(s, j)
                if a:
                    out.append(f"{n}({_latex(a[0])})")
                    i = a[1]
                else:
                    out.append(n)
                    i = j
                continue
            out.append(s[i])
            i += 1
            continue
    s = "".join(out)
    for old, new in _TEX_SIMPLE:
        s = s.replace(old, new)
    return s


# ------------------------------------------------------------------ lexer

_ZH_RUN = re.compile(r"[零一二三四五六七八九十百千万亿]+(?:点[零一二三四五六七八九]+)?")
_AR_RUN = re.compile(r"\d+(?:\.\d+)?")
_POW_RE = re.compile(r"的([零一二三四五六七八九十\d]+)次方")
_LATIN = re.compile(r"[A-Za-z]+")
_BARE_ROOT_ARG = re.compile(r"[零一二三四五六七八九十百千\d(（]")  # V13-FIX2: 根 + a number is √ (see _KEYS)

# (word, token); tried in this order at every position, before the numerals
_KEYS: tuple[tuple[str, tuple], ...] = (
    ("百分之", ("pct",)), ("三次根号", ("root", 3)), ("根号下", ("root", 2, "under")), ("根号", ("root", 2)),
    # V13-FIX2: the shorthand 根二 / 根下二 / 二根二 / 三分之根三 (only right before a number: 根是二, 两个根 stay words)
    ("根下", ("root", 2, "under", "bare")), ("根", ("root", 2, "bare")),
    ("√", ("root", 2)), ("∛", ("root", 3)),
    ("的算术平方根", ("post", 2)), ("的平方根", ("post", 2)), ("的立方根", ("post", 3)), ("开根号", ("post", 2)),
    ("开平方", ("post", 2)), ("开方", ("post", 2)), ("的平方", ("pow", 2)), ("的立方", ("pow", 3)),
    ("分之", ("fen",)), ("一半", ("half",)), ("又", ("you",)),
    ("乘以", ("mul",)), ("乘上", ("mul",)), ("乘", ("mul",)), ("×", ("mul",)), ("*", ("mul",)), ("·", ("mul",)),
    ("倍的", ("mul",)), ("倍", ("mul",)), ("除以", ("div", "said")), ("÷", ("div",)), ("/", ("div",)),
    ("加上", ("add",)), ("加", ("add",)), ("+", ("add",)), ("减去", ("sub",)), ("减", ("sub",)), ("-", ("sub",)),
    ("负", ("neg",)), ("正无穷", ("inf",)), ("正", ("pos",)), ("^", ("caret",)),
    ("括号完", ("rp",)), ("括号", ("lp",)), ("(", ("lp",)), (")", ("rp",)),
    # V13-FIX1: 派 in an ordinary word is no π (派对, 一派胡言), and 圆周率 is
    *((w, ("word", w)) for w in ("一派胡言", "派对", "派出", "派人", "派系", "派别", "派遣", "派送", "派发", "派头", "派生")),
    ("圆周率", ("pi",)), ("派", ("pi",)), ("π", ("pi",)), ("无穷大", ("inf",)), ("无穷", ("inf",)), ("无限大", ("inf",)), ("∞", ("inf",)),
    ("°", ("deg",)), ("度", ("deg",)), ("%", ("pctpost",)),
    ("大于等于", ("rel", "ge")), ("大于或等于", ("rel", "ge")), ("不小于", ("rel", "ge")), ("≥", ("rel", "ge")),
    (">=", ("rel", "ge")), ("小于等于", ("rel", "le")), ("小于或等于", ("rel", "le")), ("不大于", ("rel", "le")),
    ("≤", ("rel", "le")), ("<=", ("rel", "le")), ("大于", ("rel", "gt")), (">", ("rel", "gt")), ("超过", ("rel", "gt")),
    ("小于", ("rel", "lt")), ("<", ("rel", "lt")), ("不等于", ("not",)), ("不是", ("not",)), ("≠", ("not",)),
    ("约等于", ("eq",)), ("等于", ("eq",)), ("=", ("eq",)), ("≈", ("eq",)), ("还是", ("hedge",)), ("是", ("eq",)),
    ("为", ("eq",)),
    ("或者", ("or",)), ("或", ("or",)), ("∪", ("or",)), ("要么", ("hedge",)),
    ("并且", ("and",)), ("而且", ("and",)), ("且", ("and",)), ("∩", ("and",)), ("同时", ("and",)),
    ("以及", ("list",)), ("和", ("list",)), ("跟", ("list",)), ("与", ("list",)), ("、", ("list",)), (",", ("list",)),
    (";", ("list",)), ("到", ("range",)), ("至", ("range",)), ("~", ("range",)),
    ("开区间", ("ends", "oo")), ("闭区间", ("ends", "cc")), ("左开右闭", ("ends", "oc")), ("左闭右开", ("ends", "co")),
    ("全体实数", ("all",)), ("任意实数", ("all",)), ("一切实数", ("all",)), ("实数集", ("all",)),
    ("无解", ("none",)), ("空集", ("none",)), ("没有解", ("none",)), ("∅", ("none",)),
    ("⦃", ("lb",)), ("⦄", ("rb",)), ("{", ("lb",)), ("}", ("rb",)), ("[", ("lsq",)), ("]", ("rsq",)),
)
_VALUE_END = {"num", "pi", "inf", "rp", "pow", "post", "deg", "pctpost", "var", "half"}
_MATH = {"num", "pi", "inf", "root", "post", "pow", "fen", "you", "mul", "div", "add", "sub", "neg", "pos",
         "caret", "lp", "rp", "deg", "pct", "pctpost", "half", "var"}
_ATOM_START = {"num", "pi", "inf", "root", "lp", "var", "half", "pct"}


def _lex(s: str, letters: bool) -> list[tuple]:
    """Tokens of a folded answer. ``letters``: single Latin letters are variables (expression polls);
    otherwise they are ``("x", letter)`` markers (the unknown of an inequality, a name before 等于)."""
    toks: list[tuple] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch.isspace():
            toks.append(("space",))
            i += 1
            continue
        m = _POW_RE.match(s, i)
        if m:
            n = zh_number(m.group(1)) if not m.group(1).isdigit() else m.group(1)
            toks.append(("pow", int(n)) if n and n.isdigit() else ("sep",))
            i = m.end()
            continue
        for word, tok in _KEYS:
            if s.startswith(word, i):
                if tok[-1] == "bare":
                    # 根 + a number, or 根 at the very end (a root with its number missing: unclear, not a word)
                    if not (_BARE_ROOT_ARG.match(s, i + len(word)) or not s[i + len(word):].strip(" 。.!！?？")):
                        continue
                    tok = tok[:-1]
                if tok[0] == "deg" and not (toks and toks[-1][0] in _VALUE_END):
                    tok = ("sep",)  # 角度, 长度: not a unit after a value
                toks.append(tok)
                i += len(word)
                break
        else:
            m = _ZH_RUN.match(s, i) or _AR_RUN.match(s, i)
            if m:
                toks.append(_number(m.group()))
                i = m.end()
                continue
            m = _LATIN.match(s, i)
            if m:
                w = m.group()
                low = w.lower()
                if low in ("pi",):
                    toks.append(("pi",))
                elif low == "sqrt":
                    toks.append(("root", 2))
                elif low in ("inf", "infty", "oo"):
                    toks.append(("inf",))
                elif w == "U":
                    toks.append(("or",))
                elif len(w) == 1:
                    toks.append(("var", low) if letters else ("x", w))
                else:
                    toks.append(("word", w))
                i = m.end()
                continue
            toks.append(("sep",))
            i += 1
    return toks


def _number(run: str) -> tuple:
    """("num", Rational, decimals or None, significant figures) or ("bad",)."""
    if run[0].isdigit():
        text = run
    else:
        text = zh_number(run)
        if text is None:
            return ("bad",)
    whole, _, frac = text.partition(".")
    if len(whole) + len(frac) > MAX_DIGITS:
        return ("bad",)
    value = sp.Rational(text) if frac else sp.Integer(int(whole))
    sig = len((whole + frac).lstrip("0")) if frac else len(whole.lstrip("0"))
    return ("num", value, len(frac) if frac else None, sig)


# ------------------------------------------------------------------ parser

DEG = sp.Symbol("deg_unit")


class _Bad(Exception):
    pass


class _Parser:
    """Recursive descent over one run of math tokens. ``loose``: 「X 分之 …」 and 根号下 take the rest of the
    sum (the kernel's reading convention) instead of one product."""

    def __init__(self, toks: list[tuple], loose: bool) -> None:
        self.t = toks
        self.i = 0
        self.loose = loose

    def peek(self) -> str | None:
        return self.t[self.i][0] if self.i < len(self.t) else None

    def take(self) -> tuple:
        tok = self.t[self.i]
        self.i += 1
        return tok

    def parse(self) -> sp.Expr:
        v = self.sum()
        if self.i != len(self.t):
            raise _Bad
        return v

    def sum(self) -> sp.Expr:
        v = self.signed()
        while self.peek() in ("add", "sub") or self._said_div():
            op = self.take()[0]
            w = self.signed()
            if op == "div":  # loose: 「根号五加一除以二」 divides the whole sum said before it
                if w == 0:
                    raise _Bad
                v = v / w
            else:
                v = v + w if op == "add" else v - w
        return v

    def _said_div(self) -> bool:
        return self.loose and self.peek() == "div" and len(self.t[self.i]) > 1

    def signed(self) -> sp.Expr:
        polarity = 1
        while self.peek() in ("neg", "pos", "sub", "add"):
            if self.take()[0] in ("neg", "sub"):
                polarity = -polarity
        return polarity * self.term()

    def term(self) -> sp.Expr:
        v = self.prod()
        if self.peek() == "you":  # 一又二分之一
            self.take()
            return v + self.term()
        if self.peek() == "fen":  # 三分之二: the denominator comes first
            self.take()
            num = self.sum() if self.loose else self.signed_prod()
            if v == 0:
                raise _Bad
            return num / v
        return v

    def signed_prod(self) -> sp.Expr:
        polarity = 1
        while self.peek() in ("neg", "pos", "sub", "add"):
            if self.take()[0] in ("neg", "sub"):
                polarity = -polarity
        return polarity * self.prod()

    def prod(self) -> sp.Expr:
        v = self.unary()
        while True:
            p = self.peek()
            if p == "mul":
                self.take()
                v = v * self.signed_unary()
            elif p == "div" and not (self.loose and len(self.t[self.i]) > 1):
                self.take()
                w = self.signed_unary()
                if w == 0:
                    raise _Bad
                v = v / w
            elif p in _ATOM_START and p not in ("num", "half"):  # 二根号六, 2π, 3x (but 2十9 is no product)
                v = v * self.unary()
            else:
                return v

    def signed_unary(self) -> sp.Expr:
        polarity = 1
        while self.peek() in ("neg", "pos", "sub", "add"):
            if self.take()[0] in ("neg", "sub"):
                polarity = -polarity
        return polarity * self.unary()

    def unary(self) -> sp.Expr:
        if self.peek() == "pct":
            self.take()
            return self.power() / 100
        return self.power()

    def power(self) -> sp.Expr:
        v = self.atom()
        while True:
            p = self.peek()
            if p == "pow":
                v = self._pow(v, self.take()[1])
            elif p == "caret":
                self.take()
                e = self.signed_atom()
                if not (e.is_Rational and abs(e) <= MAX_EXP):
                    raise _Bad
                v = self._pow(v, e)
            elif p == "post":
                v = sp.root(v, self.take()[1])
            elif p == "deg":
                self.take()
                v = v * DEG
            elif p == "pctpost":
                self.take()
                v = v / 100
            else:
                return v

    @staticmethod
    def _pow(v: sp.Expr, e) -> sp.Expr:
        e = sp.Rational(e)
        if abs(e) > MAX_EXP or (v == 0 and e < 0):
            raise _Bad
        if v.is_Rational and max(int(v.p).bit_length(), int(v.q).bit_length()) * abs(e) > MAX_BITS:
            raise _Bad  # 9^9^9: no answer is that large
        return v ** e

    def signed_atom(self) -> sp.Expr:
        polarity = 1
        while self.peek() in ("neg", "sub", "pos", "add"):
            if self.take()[0] in ("neg", "sub"):
                polarity = -polarity
        return polarity * self.atom()

    def atom(self) -> sp.Expr:
        p = self.peek()
        if p is None:
            raise _Bad
        tok = self.take()
        if p == "num":
            return tok[1]
        if p == "half":
            return sp.Rational(1, 2)
        if p == "pi":
            return sp.pi
        if p == "inf":
            return sp.oo
        if p == "var":
            return sp.Symbol(tok[1])
        if p == "root":
            n = tok[1]
            if len(tok) > 2 and self.loose:  # 根号下 二加一
                arg = self.sum()
            else:
                arg = self.power_no_deg()
            if arg.is_number and arg.is_negative:
                raise _Bad
            return sp.root(arg, n) if n != 2 else sp.sqrt(arg)
        if p == "lp":
            v = self.sum()
            if self.peek() != "rp":
                raise _Bad
            self.take()
            return v
        raise _Bad

    def power_no_deg(self) -> sp.Expr:
        """The argument of 根号: one atom with its powers (根号六, 根号(2+1), √x^2 is √(x²))."""
        v = self.atom()
        while self.peek() in ("pow", "caret"):
            if self.take()[0] == "pow":
                v = self._pow(v, self.t[self.i - 1][1])
            else:
                e = self.signed_atom()
                if not (e.is_Rational and abs(e) <= MAX_EXP):
                    raise _Bad
                v = self._pow(v, e)
        return v


@dataclass
class _Run:
    """One stretch of math tokens of an answer and what it reads as."""

    toks: list[tuple]
    values: list[sp.Expr]  # one per reading (tight, then loose when different); [] when it does not parse
    approx: tuple[int, int] | None  # (decimal places, significant figures) when the run is one decimal number
    struck: bool = False  # after 不是 / 不等于


def _runs(toks: list[tuple]) -> list[_Run]:
    """Maximal stretches of math tokens, read. A space only breaks a stretch between two numbers."""
    out: list[_Run] = []
    cur: list[tuple] = []
    struck = False
    prev_not = False

    def close() -> None:
        nonlocal cur
        body = [t for t in cur if t[0] != "space"]
        if any(t[0] in _ATOM_START for t in body):
            out.append(_read_run(body, struck))
        cur = []

    for k, tok in enumerate(toks):
        kind = tok[0]
        if kind == "space":
            nxt = next((t for t in toks[k + 1 :] if t[0] != "space"), None)
            last = next((t for t in reversed(cur) if t[0] != "space"), None)
            if last and nxt and last[0] == "num" and nxt[0] == "num":
                close()
                struck = False
            continue
        if kind in _MATH:
            if not cur:
                struck = prev_not
            cur.append(tok)
            prev_not = False
        else:
            close()
            prev_not = kind == "not"
    close()
    return out


def _read_run(body: list[tuple], struck: bool) -> _Run:
    values: list[sp.Expr] = []
    depth = top = 0
    for t in body:
        depth += {"lp": 1, "rp": -1, "root": 1}.get(t[0], 0)
        top = max(top, depth)
    readings = [(body, False), (body, True)]
    rooted = _root_fraction(body)
    if rooted is not None:  # FIX6 #8: 根号三分之二 is also √(2/3)
        readings.append((rooted, False))
    for toks, loose in readings if top <= MAX_DEPTH else ():
        try:
            v = _Parser(toks, loose).parse()
        except (_Bad, ZeroDivisionError, ValueError, TypeError, OverflowError, RecursionError):
            continue
        if v.has(sp.nan, sp.zoo):
            continue
        if not any(_same(v, w) for w in values):
            values.append(v)
    approx = None
    pct = any(t[0] in ("pct", "pctpost") for t in body)
    core = [t for t in body if t[0] not in ("neg", "sub", "pos", "add", "deg", "pct", "pctpost")]
    if len(core) == 1 and core[0][0] == "num" and (core[0][2] or pct):
        # FIX6 #8: 67% and 百分之六十七 are 0.67, two decimal places more than the digits said
        approx = ((core[0][2] or 0) + (2 if pct else 0), core[0][3])
    return _Run(body, values, approx, struck)


def _root_fraction(body: list[tuple]) -> list[tuple] | None:
    """The tokens with every 「根号 X 分之 Y」 read as 根号(X 分之 Y); None when there is none."""
    out: list[tuple] = []
    k, changed = 0, False
    while k < len(body):
        t = body[k]
        if (t[0] == "root" and len(t) == 2 and k + 3 < len(body) and body[k + 1][0] == "num"
                and body[k + 2][0] == "fen" and body[k + 3][0] == "num"):
            out += [t, ("lp",), body[k + 1], body[k + 2], body[k + 3], ("rp",)]
            k += 4
            changed = True
            continue
        out.append(t)
        k += 1
    return out if changed else None


# ------------------------------------------------------------------ comparing


def _same(a, b) -> bool:
    """Exact equality of two SymPy values (numbers, ±∞, expressions in letters)."""
    try:
        if a == b:
            return True
        if a.has(sp.oo, -sp.oo) or b.has(sp.oo, -sp.oo):
            return False
        d = sp.expand(a - b)
        if d == 0:
            return True
        if d.free_symbols:
            return sp.simplify(d) == 0
        n = sp.N(d, 30)
        if not n.is_number or abs(n) > sp.Float("1e-20"):
            return False
        return sp.simplify(d) == 0 or abs(n) < sp.Float("1e-25")
    except (TypeError, ValueError, AttributeError):
        return False


def _close(expected: sp.Expr, answer: sp.Expr, places: int, sig: int) -> str | None:
    """How a decimal answer stands to the expected value: ``"approx"`` when it is the expected value rounded
    half up to the places said with at least two significant figures (√6/3 → 0.82); ``"trunc"`` when it is
    the value cut off there (2/3 → 0.66) or a rounding with one significant figure (√6/3 → 0.8): close, but
    not what was asked, so the student is asked again; None otherwise."""
    if expected.free_symbols or expected.has(sp.oo, -sp.oo) or not expected.is_real:
        return None
    try:
        exact = Decimal(str(sp.N(expected, 40)))
        said = Decimal(int(answer.p)) / Decimal(int(answer.q))
    except (TypeError, ValueError, ArithmeticError, AttributeError):
        return None
    step = Decimal(1).scaleb(-places)
    if said == exact.quantize(step, ROUND_HALF_UP):
        return "approx" if sig >= 2 else "trunc"
    if said == exact.quantize(step, ROUND_DOWN):
        return "trunc"
    return None


def _as_expected(v: sp.Expr, want: PollValue) -> sp.Expr:
    """An answer value in the expected value's units: 度 and π convert for angles."""
    if not v.has(DEG):
        if want.deg and v.has(sp.pi):
            return sp.nsimplify(v * 180 / sp.pi)
        return v
    if want.deg:
        return v.subs(DEG, 1)
    if want.kind in ("angle", "bondangle") or _value(want).has(sp.pi):
        return v.subs(DEG, sp.pi / 180)
    return v.subs(DEG, 1)


_EXACT_NAMES = {"Interval": sp.Interval, "Union": sp.Union, "FiniteSet": sp.FiniteSet, "EmptySet": sp.S.EmptySet,
                "Reals": sp.S.Reals, "oo": sp.oo, "sqrt": sp.sqrt, "pi": sp.pi, "E": sp.E, "Tuple": sp.Tuple,
                "Rational": sp.Rational, "Integer": sp.Integer, "log": sp.log, "exp": sp.exp, "sin": sp.sin,
                "cos": sp.cos, "tan": sp.tan, "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "Abs": sp.Abs,
                "root": sp.root, "open": None, "Lopen": None, "Ropen": None, "True": sp.true, "False": sp.false}
_EXACT_OK = re.compile(r"[A-Za-z0-9_ .,(){}*/+\-]*")
_cache: dict[str, object] = {}


def _value(want: PollValue):
    """The expected value as a SymPy object (``exact`` is SymPy ``str()`` written by the compiler; it is still
    checked against a whitelist before it is read)."""
    hit = _cache.get(want.exact)
    if hit is not None:
        return hit
    text = want.exact
    if not _EXACT_OK.fullmatch(text) or "__" in text:
        raise ValueError("poll value is not a SymPy value string")
    for name in re.findall(r"[A-Za-z_]\w*", text):
        if name not in _EXACT_NAMES and len(name) > 1:
            raise ValueError("poll value uses a name outside the whitelist")
    names = {k: v for k, v in _EXACT_NAMES.items() if v is not None}
    v = sp.sympify(text, locals=names)
    if isinstance(v, (set, frozenset)):
        v = sp.FiniteSet(*v)
    if len(_cache) > 256:
        _cache.clear()
    _cache[want.exact] = v
    return v


def _shape(want: PollValue) -> str:
    v = _value(want)
    if isinstance(v, sp.FiniteSet) and v and all(isinstance(e, sp.Tuple) for e in v):
        return "tuples"
    if isinstance(v, sp.Set):
        return "region"
    if isinstance(v, sp.logic.boolalg.BooleanAtom):
        return "truth"
    if isinstance(v, sp.Expr) and v.free_symbols:
        return "expr"
    return "scalar"


# ------------------------------------------------------------------ reading values


@dataclass(frozen=True)
class _Read:
    """What one reading of an answer found: ``hit`` (equals the wanted value), ``value`` (a value was read)."""

    hit: bool
    value: bool
    rule: str = "value"
    many: bool = False  # several different values, none chosen


def _after_eq(toks: list[tuple]) -> list[tuple]:
    """The tokens after the last 等于 / = / 是 / 为 that has a value after it; all tokens when there is none
    (「二十九是对的」)."""
    for k in reversed([k for k, t in enumerate(toks) if t[0] == "eq"]):
        tail = toks[k + 1 :]
        if any(t[0] in _ATOM_START for t in tail):
            return tail
    return toks


_NAME = re.compile(r"(?<![A-Za-z])[A-Za-z]_?[{(]?[\d零一二三四五六七八九十]+[})]?")


def _eq_segments(toks: list[tuple]) -> tuple[bool, list[list[tuple]]]:
    """FIX6 #6: where the value of one clause is. When the unknown is named right before 等于 (「x 等于负一」), every
    such 等于 gives a segment (up to the next 等于), and they must agree; otherwise the tokens after the last 等于 with a
    value after it (「a 十等于三乘十减一等于二十九」); no such 等于: all tokens. ``True`` with the x-segments."""
    solid = [(k, t) for k, t in enumerate(toks) if t[0] != "space"]
    eqs = [k for k, t in enumerate(toks) if t[0] == "eq"]

    def before(k: int) -> tuple | None:
        prev = [t for j, t in solid if j < k]
        return prev[-1] if prev else None

    xeqs = [k for k in eqs if (b := before(k)) is not None and b[0] == "x"]
    if xeqs:
        segs = []
        for k in xeqs:
            nxt = next((j for j in eqs if j > k), len(toks))
            seg = toks[k + 1 : nxt]
            if any(t[0] in _ATOM_START for t in seg):
                segs.append(seg)
        if segs:
            return True, segs
    return False, [_after_eq(toks)]


def _read_scalar(s: str, want: PollValue, corrected: bool) -> _Read:
    exp = _value(want)
    expr = _shape(want) == "expr"
    if not expr:
        s = _NAME.sub(" ", s)  # a10, S_{10}, a十: the name before 等于, not a value
    # FIX6 #6: clause by clause (「较小的是负一，较大的是一」 is two answers: ask again, never wrong)
    clauses: list[tuple[bool, list[_Run]]] = []
    for part in re.split(r"[,;。]", s):
        if not part.strip():
            continue
        xeq, segs = _eq_segments(_lex(part, letters=expr))
        runs = [r for seg in segs for r in _runs(seg) if not r.struck and r.values]
        if runs:  # a run that does not parse is dropped; none left: nothing read
            clauses.append((xeq, runs))
    if not clauses:
        return _Read(False, False)
    if any(x for x, _ in clauses):  # 「x 加一等于零，所以 x 等于负一」: the clause that names the unknown
        clauses = [c for c in clauses if c[0]]
    runs = clauses[-1][1] if corrected else [r for _, rs in clauses for r in rs]

    def hit(r: _Run) -> _Read:
        for v in r.values:
            got = _as_expected(v, want)
            if _same(got, exp):
                return _Read(True, True)
            if r.approx and got.is_Rational:
                near = _close(exp, got, *r.approx)
                if near == "approx":
                    return _Read(True, True, "approx")
                if near == "trunc":
                    return _Read(False, True, "trunc", many=True)
            if _plain_angle(v, want) and _same(v * sp.pi / 180, exp):  # FIX6 #8: 「120」 for 2π/3
                return _Read(True, True)
        return _Read(False, True)

    if len(runs) == 1 or corrected:
        return hit(runs[-1])
    first = runs[0].values[0]
    if all(any(_same(first, v) for v in r.values) for r in runs[1:]):
        return hit(runs[-1])
    return _Read(False, True, "value", many=True)  # 「二十八还是二十九」, 「2 9」: ask again, do not mark wrong


def _plain_angle(v: sp.Expr, want: PollValue) -> bool:
    """An answer without a unit to an angle in radians: it may be degrees said without 度."""
    return (want.kind in ("angle", "bondangle") and not want.deg and v.is_Rational and v != 0
            and _value(want).has(sp.pi))


# ---- sets and intervals

_FLIP = {"gt": "lt", "lt": "gt", "ge": "le", "le": "ge"}


def _ray(op: str, v: sp.Expr) -> sp.Set:
    if op == "gt":
        return sp.Interval.open(v, sp.oo)
    if op == "ge":
        return sp.Interval(v, sp.oo)
    if op == "lt":
        return sp.Interval.open(-sp.oo, v)
    return sp.Interval(-sp.oo, v)


@dataclass
class _Piece:
    region: sp.Set
    rays: int = 0  # how many one-sided constraints made it (a lone ray: 1)
    ends_known: bool = True  # False: a range said with 到 and no 开 / 闭


def _piece(items: list[tuple]) -> _Piece | None:
    """One stretch between 或 / 且 / 和: a value, a range (… 到 …), or a chain of inequalities."""
    items = [t for t in items if t[0] != "space"]
    if not items:
        return None
    kinds = [t[0] for t in items]
    if kinds == ["all"] or (kinds == ["x"] and items[0][1] == "R"):
        return _Piece(sp.S.Reals)
    if kinds == ["none"]:
        return _Piece(sp.S.EmptySet)
    if "range" in kinds:
        ends = next((t[1] for t in items if t[0] == "ends"), None)
        vals = [t for t in items if t[0] == "v"]
        if len(vals) != 2 or kinds.count("range") != 1 or kinds.index("range") < kinds.index("v"):
            return None
        lo, hi = vals[0][1], vals[1][1]
        if not (lo.is_extended_real and hi.is_extended_real):
            return None
        e = ends or "oo"
        lo_open = e[0] == "o" or lo == -sp.oo
        hi_open = e[1] == "o" or hi == sp.oo
        try:
            iv = sp.Interval(lo, hi, lo_open, hi_open)
        except (TypeError, ValueError):
            return None
        return _Piece(iv, ends_known=ends is not None)
    if "rel" not in kinds:  # a value, maybe "x 等于 …"
        vals = [t[1] for t in items if t[0] == "v"]
        rest = [k for k in kinds if k not in ("v", "x", "eq")]
        if len(vals) != 1 or rest:
            return None
        v = vals[0]
        if v.free_symbols or v.has(sp.oo, -sp.oo):
            return None
        return _Piece(sp.FiniteSet(v))
    # a chain: x > 1 < 3, 1 < x < 3, > 1 < 3, x ≥ 2
    items = [t for t in items if t[0] not in ("eq",)]
    region: sp.Set = sp.S.Reals
    n = 0
    k = 0
    while k < len(items):
        t = items[k]
        if t[0] == "x":
            k += 1
        elif t[0] == "v" and k + 2 < len(items) and items[k + 1][0] == "rel" and items[k + 2][0] == "x":
            region = region & _ray(_FLIP[items[k + 1][1]], t[1])
            n += 1
            k += 2
        elif t[0] == "rel" and k + 1 < len(items) and items[k + 1][0] == "v":
            region = region & _ray(t[1], items[k + 1][1])
            n += 1
            k += 2
        else:
            return None
    return _Piece(region, rays=n) if n else None


def _region_items(toks: list[tuple]) -> list[tuple] | None:
    """Tokens → items: ("v", value) for every math run (tight reading), the rest as they are."""
    out: list[tuple] = []
    cur: list[tuple] = []

    def close() -> bool:
        nonlocal cur
        body = [t for t in cur if t[0] != "space"]
        cur = []
        if not body:
            return True
        if not any(t[0] in _ATOM_START for t in body):
            return not any(t[0] not in ("neg", "pos", "sub", "add") for t in body)
        run = _read_run(body, False)
        if not run.values:
            return False
        out.append(("v", run.values[0]))
        return True

    for tok in toks:
        if tok[0] in _MATH and tok[0] != "var":
            cur.append(tok)
        elif tok[0] == "space":
            if cur and cur[-1][0] == "num":
                if not close():
                    return None
            continue
        else:
            if not close():
                return None
            if tok[0] in ("sep", "word", "lb", "rb"):
                continue
            out.append(tok)
    if not close():
        return None
    return out


def _region(s: str) -> tuple[sp.Set, bool] | None:
    """An answer read as a set of reals, and whether its ends' openness was said."""
    bracket = _bracket(s)
    if bracket is not None:
        return bracket, True
    s = _BETWEEN.sub(r"\1到\2", s)  # 一和三之间 → 一到三
    s = _INDEXED.sub(r"\1", s)  # x1 = 1, x_2 = 3: the unknown with an index
    toks = _lex(s, letters=False)
    tail = toks
    solid = [t for t in toks if t[0] != "space"]
    toks = solid
    eqs = [k for k, t in enumerate(toks) if t[0] == "eq" and not (k and toks[k - 1][0] == "x")]
    if eqs:  # 解集是 …, 范围为 … (but not x 等于 …)
        tail = toks[eqs[-1] + 1 :]
    items = _region_items(tail)
    if not items:
        return None
    pieces: list[tuple[str, list[tuple]]] = []
    cur: list[tuple] = []
    glue = "or"
    for it in items:
        if it[0] in ("or", "and", "list", "hedge"):
            if cur:
                pieces.append((glue, cur))
            cur = []
            glue = it[0]
        elif it[0] == "not":
            return None
        else:
            cur.append(it)
    if cur:
        pieces.append((glue, cur))
    if not pieces:
        return None
    total: _Piece | None = None
    known = True
    for glue, body in pieces:
        p = _piece(body)
        if p is None:
            return None
        known = known and p.ends_known
        if total is None:
            total = p
            continue
        if glue == "hedge":
            return None
        if glue == "and":
            total = _Piece(total.region & p.region, total.rays + p.rays)
        elif glue == "list" and total.rays and p.rays and (total.region & p.region) is not sp.S.EmptySet:
            total = _Piece(total.region & p.region, total.rays + p.rays)
        else:
            total = _Piece(total.region | p.region, total.rays + p.rays)
    return (total.region, known) if total else None


_BETWEEN = re.compile(r"([^和到与]+)(?:和|与|到)([^和到与]+?)之间")
_INDEXED = re.compile(r"(?<![A-Za-z])([A-Za-z])_?\{?[0-9]\}?(?=\s*(?:=|等于))")
_BRACKET = re.compile(r"[(\[][^()\[\]]*,[^()\[\]]*[)\]]")


def _bracket(s: str) -> sp.Set | None:
    """Interval / set notation, read by the kernel's whitelist reader: (1,3), [2,+∞), (-∞,1)∪(3,+∞), ⦃1,3⦄."""
    if not (_BRACKET.search(s) or "⦃" in s or "{" in s):
        return None
    m = re.search(r"(?:等于|是|为|=)([^等是为=]*)$", s)
    body = re.sub(r"^[a-z]\s*∈", "", (m.group(1) if m else s).strip())
    body = body.replace("U", "∪").replace("⦃", r"\{").replace("⦄", r"\}")
    if "{" in body and r"\{" not in body:
        body = body.replace("{", r"\{").replace("}", r"\}")
    body = body.replace("+∞", r"+\infty").replace("∞", r"\infty")
    if re.search(r"[一-鿿]", body):
        return None
    try:
        from kernel.vet.latex_in import VetOpen, read_set
    except ImportError:  # pragma: no cover
        return None
    try:
        got = read_set(body)
    except (VetOpen, ValueError, TypeError):
        return None
    return got if isinstance(got, sp.Set) else None


def _left(p: sp.Set) -> float:
    return float(sp.N(p.inf)) if p.inf.is_finite else (-1e300 if p.inf == -sp.oo else 1e300)


def _parts(s: sp.Set) -> list[sp.Set] | None:
    if s is sp.S.EmptySet:
        return []
    if s == sp.S.Reals:
        return [sp.Interval(-sp.oo, sp.oo)]
    if isinstance(s, sp.Interval):
        return [s]
    if isinstance(s, sp.FiniteSet):
        try:
            return [sp.FiniteSet(v) for v in sorted(s, key=lambda v: float(sp.N(v)))]
        except TypeError:
            return None
    if isinstance(s, sp.Union):
        out: list[sp.Set] = []
        for a in s.args:
            got = _parts(a)
            if got is None:
                return None
            out += got
        return sorted(out, key=_left)
    return None


def _same_region(want: sp.Set, got: sp.Set, ends_known: bool) -> bool:
    a, b = _parts(want), _parts(got)
    if a is None or b is None or len(a) != len(b):
        return False
    for p, q in zip(a, b):
        if isinstance(p, sp.FiniteSet) != isinstance(q, sp.FiniteSet):
            return False
        if isinstance(p, sp.FiniteSet):
            if not _same(next(iter(p)), next(iter(q))):
                return False
            continue
        if not (_same(p.start, q.start) and _same(p.end, q.end)):
            return False
        if ends_known and (p.left_open != q.left_open or p.right_open != q.right_open):
            return False
    return True


def _read_region(s: str, want: PollValue) -> _Read:
    got = _region(s)
    if got is None:
        return _Read(False, False)
    region, known = got
    exp = _value(want)
    if not isinstance(exp, sp.Set):  # a single value written as a set: {3}
        exp = sp.FiniteSet(exp)
    # FIX6 #8: a monotonic interval may be written open or closed (单调区间的端点写开写闭都可以): ends only
    return _Read(_same_region(exp, region, known and not _monotone(want)), True, "set")


def _monotone(want: PollValue) -> bool:
    """The expected value is a monotonic interval (the kernel reads those 「负一到一」, 「负无穷到负一，和一到正无穷」),
    not the solution set of an inequality (「x 大于一且小于三」), whose open / closed ends matter."""
    return want.kind == "interval" and "到" in want.spoken and not re.search(r"大于|小于|不等|且", want.spoken)


_VAR_EQ = re.compile(r"([a-z])\s*等于")


def _read_tuples(s: str, want: PollValue) -> _Read:
    """Solutions of a system: 「x 等于二，y 等于一」 or (2,1); several joined with 或."""
    exp = _value(want)
    names = _VAR_EQ.findall(want.spoken.lower())
    size = len(next(iter(exp)))
    sols: set[tuple] = set()
    for part in re.split(r"或者|或|∪|;", s):
        tup = _tuple(part, names, size)
        if tup is None:
            continue
        sols.add(tup)
    if not sols:
        return _Read(False, False)
    want_set = [tuple(e) for e in exp]
    ok = len(sols) == len(want_set) and all(any(all(_same(a, b) for a, b in zip(t, w)) for w in want_set) for t in sols)
    return _Read(ok, True, "set")


def _tuple(part: str, names: list[str], size: int) -> tuple | None:
    m = re.search(r"\(([^()]*)\)", part)
    if m and "," in m.group(1):
        vals = []
        for bit in m.group(1).split(","):
            runs = _runs(_lex(bit, letters=False))
            if len(runs) != 1 or not runs[0].values:
                return None
            vals.append(runs[0].values[0])
        return tuple(vals) if len(vals) == size else None
    toks = _lex(part, letters=False)
    found: dict[str, sp.Expr] = {}
    k = 0
    while k < len(toks):
        t = toks[k]
        if t[0] == "x" and k + 1 < len(toks) and toks[k + 1][0] == "eq":
            j = k + 2
            body = []
            while j < len(toks) and toks[j][0] in _MATH and toks[j][0] != "var":
                body.append(toks[j])
                j += 1
            run = _read_run([b for b in body if b[0] != "space"], False)
            if not run.values:
                return None
            found[t[1].lower()] = run.values[0]
            k = j
        else:
            k += 1
    if names and all(n in found for n in names) and len(names) == size:
        return tuple(found[n] for n in names)
    return None


def _read(s: str, want: PollValue, corrected: bool) -> _Read:
    shape = _shape(want)
    if shape == "region":
        return _read_region(s, want)
    if shape == "tuples":
        return _read_tuples(s, want)
    if shape == "truth":
        return _Read(False, False)
    got = _read_scalar(s, want, corrected)
    if not got.value and want.kind in ("set", "points"):
        return _read_region(s, want)
    return got


# ------------------------------------------------------------------ options

_ORDINAL = re.compile(r"(?:第|选项|选)([一二三四1-4])(?:个|项|号|个选项)?(?!分之|十|点|倍|根|百)|([一二三四1-4])号")
_LETTER = re.compile(r"(?<![A-Za-z])([A-D])(?![A-Za-z])")
_LOWER = re.compile(r"(?:选|是|选项|答案)\s*([a-d])(?![A-Za-z])")
_STRIKE = re.compile(r"(?:不是|不选|排除)\s*(?:选项?)?\s*([A-Da-d])(?![A-Za-z])|(?<![A-Za-z])([A-Da-d])\s*(?:不对|错了|不是)")
_ORD_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _letters(s: str) -> tuple[list[str], str]:
    """Letters an answer names, in order (struck letters removed), and the rule that found them."""
    struck = {(m.group(1) or m.group(2)).upper() for m in _STRIKE.finditer(s)}
    found: list[tuple[int, str, str]] = []
    for m in _ORDINAL.finditer(s):
        n = _ORD_NUM[m.group(1) or m.group(2)]
        found.append((m.start(), LETTERS[n - 1], "ordinal"))
    plain = _STRIKE.sub(" ", s)
    for m in _LETTER.finditer(plain):
        found.append((m.start(), m.group(1), "letter"))
    for m in _LOWER.finditer(plain):
        found.append((m.start(1), m.group(1).upper(), "letter"))
    bare = re.sub(r"[\s。.!！?？,，、]|吧|吗|呢|啊|嗯", "", s)
    if re.fullmatch(r"[a-d]", bare):
        found.append((0, bare.upper(), "letter"))
    found.sort()
    seen: list[str] = []
    rule = "letter"
    for _, letter, why in found:
        if letter in struck:
            continue
        if letter in seen:
            seen.remove(letter)
        seen.append(letter)
        rule = why
    return seen, rule


def _xuan_is_value(poll: Poll, plain: str) -> bool:
    """「选N」 in the answer while N is also the value of some option."""
    key = poll.key
    assert key is not None
    for m in _XUAN_N.finditer(plain):
        n = sp.Integer(_ORD_NUM[m.group(1)])
        for want in key.opts.values():
            try:
                if _same(_value(want), n):
                    return True
            except (ValueError, TypeError, AttributeError):
                continue
    return False


def _bare(s: str) -> str:
    return re.sub(r"[\s，,。、]", "", s)


def _judge_choice(poll: Poll, plain: str, s: str, corrected: bool) -> Judged | None:
    """Options of a choice poll; None when the answer names no option (the caller decides)."""
    key = poll.key
    assert key is not None
    letters_on = [o.letter for o in poll.opts] or list(key.opts) or list(LETTERS)
    found, rule = _letters(plain)
    if found and rule == "ordinal" and _xuan_is_value(poll, plain):
        return Judged("unclear", None, "many")  # FIX6 #7: 选二 when an option's value is 2: which one is meant?
    if found:
        if len(found) > 1 and not corrected:
            return Judged("unclear", None, "many")
        letter = found[-1]
        if letter not in letters_on:
            return Judged("unclear", None, "off")
        return Judged("right" if letter == key.letter else "wrong", letter, rule)
    # a value: the right option first, then every option
    reads: dict[str, _Read] = {}
    for letter in letters_on:
        want = key.opts.get(letter) or (key.expect if letter == key.letter else None)
        if want is None:
            continue
        reads[letter] = _read(s, want, corrected)
    hits = [k for k, r in reads.items() if r.hit]
    if len(hits) == 1:
        return Judged("right" if hits[0] == key.letter else "wrong", hits[0], "value")
    if len(hits) > 1 or any(r.many for r in reads.values()):
        return Judged("unclear", None, "many")
    folded = _bare(s)
    said = [o.letter for o in poll.opts if o.spoken and _bare(o.spoken) and _bare(o.spoken) in folded]
    if len(said) == 1:
        return Judged("right" if said[0] == key.letter else "wrong", said[0], "spoken")
    if any(r.value for r in reads.values()):
        bare, n = _bare(s), len(letters_on)
        if len(bare) == 1 and bare in "一二三四"[:n] + "1234"[:n]:
            return Judged("unclear", None, "off")  # a bare 二 that is no option's value: maybe the second option
        return Judged("wrong", None, "value")
    return None


# ------------------------------------------------------------------ the steps


def _says_something(text: str, poll: Poll) -> bool:
    """``text`` names a value (or, for a choice poll, an option)."""
    if poll.kind == "choice" and _letters(_FILLER.sub(" ", text))[0]:
        return True
    toks = _lex(_WORDS.sub(" ", _FILLER.sub(" ", text)), letters=False)
    return any(t[0] in _ATOM_START or t[0] in ("all", "none") for t in toks)



def _judge(poll: Poll, text: str | None, pick: str | None) -> Judged:
    key = poll.key
    assert key is not None
    if pick is not None and poll.kind == "choice":
        letter = unicodedata.normalize("NFKC", pick).strip().upper()
        letters_on = [o.letter for o in poll.opts] or list(key.opts)
        if letter not in letters_on:
            return Judged("unclear", None, "off")
        return Judged("right" if letter == key.letter else "wrong", letter, "tap")
    if not text or not text.strip():
        return Judged("unclear", None, "none")
    s = _fold(text)
    if _HINT.search(s):
        return Judged("wrong", None, "pass")
    if _EXPLAIN.search(s) or _FACT.search(_WORDS.sub(" ", s)):
        return Judged("question", None, "question")
    if _VAGUE.search(s):
        return Judged("unclear", None, "vague")
    # FIX6 #6: a justification (因为 …) holds no answer
    s = _BECAUSE.sub(" ", s)
    # FIX6 #7: a correction counts only with an answer after it (「一不对，负一」); a trailing 不对 / 错了 with nothing
    # after it strikes what was said (「29不对」「A和B都不对」): ask again
    corrected = False
    last = None
    for last in _CORRECT.finditer(s):
        pass
    if last is not None:
        tail = s[last.end():]
        if _says_something(tail, poll):
            s, corrected = tail, True
        elif _says_something(s[: last.start()], poll):
            return Judged("unclear", None, "struck")
    plain = _FILLER.sub(" ", s.replace("是不是", " ").replace("对不对", " "))
    body = _WORDS.sub(" ", plain)
    if poll.kind == "choice":
        got = _judge_choice(poll, plain, body, corrected)
        if got is not None:
            return got
    else:
        read = _read(body, key.expect, corrected)
        if read.many:
            return Judged("unclear", None, read.rule if read.rule == "trunc" else "many")
        if read.value:
            return Judged("right" if read.hit else "wrong", None, read.rule)
    if _PASS.search(s):
        return Judged("wrong", None, "pass")
    if _WAIT.search(s):
        return Judged("unclear", None, "wait")
    if _PROBE.search(s):
        return Judged("question", None, "question")
    return Judged("unclear", None, "none")
