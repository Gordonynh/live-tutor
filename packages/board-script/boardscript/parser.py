"""``parse(text) -> Script``: line-oriented reader for ``.bs`` files (MVP-ARCH §4.1, §9.2).

Each line is classified by its head word; structured lines are parsed with the Lark grammar in
``grammar.lark`` and every name is then checked against a whitelist. Nothing is evaluated.
All syntax errors of a file are collected and raised together as one ``ScriptError``.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from lark import Lark, Token, Tree
from lark.exceptions import UnexpectedCharacters, UnexpectedEOF, UnexpectedInput, UnexpectedToken

from contracts import Call, Scene

from .errors import Diag, ScriptError
from .nodes import Action, Cue, FigBlock, Part, Ref, Say, Script, Section, Slot

TEMPLATES = {"pyramid", "prism", "cube", "cuboid"}
SOLID_KEYS = {"apex", "base", "over", "height", "top"}
BASES = {"square", "rect", "rtri", "regtri"}
CONSTRUCTORS = {"mid", "foot", "meet", "divide"}
MEASURES = {"len", "ang", "dihedral", "line_plane", "line_line", "dist", "volume", "area", "cos", "sin", "tan"}
PREDICATES = {"perp", "parallel", "coplanar", "eq"}
OBJECTS = {"plane", "face"}
GEOM_FNS = BASES | CONSTRUCTORS | MEASURES | PREDICATES | OBJECTS
SCALAR_FNS = {"sqrt"}

VERBS = {"jot", "eq", "show", "pulse", "mark", "meas", "view"}
ROLES = {"headline", "derive", "remark", "conclusion"}
STYLES = {"rule", "ring", "frame", "shade", "bar"}
MODEL_HEADS = {"solid", "param", "let", "seg", "ask", "prove", "check"}

POINT = r"[A-Z][0-9]*"
POINT_RE = re.compile(POINT)
POINTS_RE = re.compile(f"(?:{POINT})+")
NAME_RE = re.compile(r"[a-z_][A-Za-z0-9_]*")
IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_ID = r"[A-Za-z_][A-Za-z0-9_]*"
SLOT_RE = re.compile(r"\{([=?])(%s)\.(%s)(?::(%s))?\}" % (_ID, _ID, _ID))
SAY_RE = re.compile(r"@(\d+)|" + SLOT_RE.pattern)
ACTION_RE = re.compile(r"@(\d+)\s+([A-Za-z_]+)\s*(.*)")

STARTS = ["m_fig", "m_solid", "m_param", "m_def", "m_seg", "m_check", "a_refs", "a_mark", "a_view"]


class _Bad(Exception):
    """A problem on the current line (turned into a Diag by ``parse``)."""


@lru_cache(maxsize=1)
def _lark() -> Lark:
    grammar = Path(__file__).with_name("grammar.lark").read_text(encoding="utf-8")
    return Lark(grammar, parser="lalr", start=STARTS, maybe_placeholders=True)


def split_points(s: str) -> list[str] | None:
    """``"A1M"`` → ``["A1", "M"]``; None when ``s`` is not a run of point names."""
    return POINT_RE.findall(s) if POINTS_RE.fullmatch(s) else None


def _tree(start: str, src: str) -> Tree:
    try:
        return _lark().parse(src, start=start)
    except UnexpectedEOF:
        raise _Bad(f"这一行不完整：「{src}」") from None
    except UnexpectedToken as e:
        if e.token.type == "$END":
            raise _Bad(f"这一行不完整：「{src}」") from None
        raise _Bad(f"语法错误：「{e.token}」不该出现在这里（「{src}」第 {e.column} 列）") from None
    except UnexpectedCharacters as e:
        raise _Bad(f"语法错误：不认识的字符「{src[e.pos_in_stream]}」（「{src}」第 {e.column} 列）") from None
    except UnexpectedInput as e:  # pragma: no cover - other Lark input errors
        raise _Bad(f"语法错误：{e}") from None


# ---------------------------------------------------------------- expressions

_OPS = {"add": "+", "sub": "-", "mul": "*", "div": "/", "pow": "**"}


def _scalar(node: Tree | Token) -> str:
    """Write a scalar expression back as text (``2*pi/3``, ``sqrt(6)/3``); no geometry inside."""
    if isinstance(node, Token):
        return str(node)
    if node.data in _OPS:
        a, b = node.children
        return f"{_scalar(a)}{_OPS[node.data]}{_scalar(b)}"
    if node.data == "neg":
        return f"-{_scalar(node.children[0])}"
    if node.data == "paren":
        return f"({_scalar(node.children[0])})"
    fn, args, kws = node.children  # call
    if fn not in SCALAR_FNS or kws is not None or args is None:
        raise _Bad(f"算式里不能用「{fn}(…)」")
    return f"{fn}({','.join(_scalar(a) for a in args.children)})"


def _term(node: Tree | Token, allowed: set[str]) -> str | Call:
    """An argument: a leaf name, a geometry ``Call`` from ``allowed``, or a scalar expression."""
    if isinstance(node, Tree) and node.data == "call" and node.children[0] not in SCALAR_FNS:
        fn, args, kws = node.children
        if fn not in GEOM_FNS:
            raise _Bad(f"未知的算子「{fn}」")
        if fn not in allowed:
            raise _Bad(f"这里不能用「{fn}(…)」，可用：{'、'.join(sorted(allowed))}")
        inner = OBJECTS | MEASURES
        kw = {str(k.children[0]): _scalar(k.children[1]) for k in (kws.children if kws else [])}
        return Call(fn=str(fn), args=[_term(a, inner) for a in (args.children if args else [])], kw=kw)
    return _scalar(node)


def _call(node: Tree | Token, allowed: set[str], what: str) -> Call:
    term = _term(node, allowed)
    if not isinstance(term, Call):
        raise _Bad(f"{what} 的右边必须是一个算子调用（{'、'.join(sorted(allowed))}）")
    return term


# ---------------------------------------------------------------- model layer


def _model_line(head: str, rest: str, no: int, fig: dict) -> None:
    if head == "solid":
        if fig["solid"] is not None:
            raise _Bad("一个 fig 只能有一行 solid")
        template, *items = _tree("m_solid", rest).children
        if template not in TEMPLATES:
            raise _Bad(f"未知的立体模板「{template}」，可用：{'、'.join(sorted(TEMPLATES))}")
        args: dict[str, str | Call | list[str]] = {}
        for item in items:
            key, *vals = item.children
            if key not in SOLID_KEYS or key in args:
                raise _Bad(f"solid 的参数「{key}」不认识或重复，可用：{'、'.join(sorted(SOLID_KEYS))}")
            if len(vals) > 1 or key == "top":
                args[str(key)] = [_scalar(v) for v in vals]
            else:
                args[str(key)] = _term(vals[0], BASES)
        fig["solid"] = {"template": str(template), "args": args, "line": no}
    elif head == "param":
        name, cmp_, expr = _tree("m_param", rest).children
        cond = f"{cmp_} {_scalar(expr)}" if cmp_ is not None else None
        fig["params"].append({"name": str(name), "cond": cond, "line": no})
    elif head in ("let", "ask", "prove"):
        name, expr = _tree("m_def", rest).children
        if head == "let":
            if not POINT_RE.fullmatch(name):
                raise _Bad(f"let 定义的是点，名字应是一个大写字母加可选数字，而不是「{name}」")
            call = _call(expr, CONSTRUCTORS, "let")
        else:
            if not NAME_RE.fullmatch(name):
                raise _Bad(f"{head} 的名字应以小写字母开头，而不是「{name}」")
            call = _call(expr, MEASURES if head == "ask" else PREDICATES, head)
        fig[head + "s"].append({"name": str(name), "expr": call, "line": no})
    elif head == "seg":
        for name in _tree("m_seg", rest).children:
            if len(split_points(name) or []) != 2:
                raise _Bad(f"seg 后面是两个点名连写的线段，而不是「{name}」")
            fig["segs"].append(str(name))
            fig["seg_lines"].setdefault(str(name), no)
    elif head == "check":
        name, expr = _tree("m_check", rest).children
        fig["checks"].append({"name": str(name), "expr": _scalar(expr), "line": no})


# ---------------------------------------------------------------- presentation layer


def _slot(m: re.Match, g: int = 0) -> Slot:
    kind, fig, name, fmt = m.group(g + 1, g + 2, g + 3, g + 4)
    if fmt is not None and (kind == "?" or fmt != "deg"):
        raise _Bad(f"槽位「{m.group(0)}」的格式只能是 :deg，且只用于 {{=…}}")
    return Slot(kind, fig, name, fmt)


def _say_parts(text: str) -> list[Part]:
    parts: list[Part] = []
    seen: set[int] = set()
    pos = 0

    def literal(s: str) -> None:
        bad = next((ch for ch in s if ch in "@{}"), None)
        if bad:
            raise _Bad(f"讲稿里的「{bad}」只能用于提示点 @n 或槽位 {{=F.x}}、{{?F.c}}")
        if s:
            parts.append(s)

    for m in SAY_RE.finditer(text):
        literal(text[pos:m.start()])
        pos = m.end()
        if m.group(1) is None:
            parts.append(_slot(m, 1))
            continue
        n = int(m.group(1))
        if n in seen:
            raise _Bad(f"提示点 @{n} 在这句讲稿里出现了两次")
        seen.add(n)
        if n == 0 and parts:
            raise _Bad("@0 固定指句首，不要写在讲稿中间")
        if n:
            parts.append(Cue(n))
    literal(text[pos:])
    if not any(isinstance(p, (str, Slot)) for p in parts):
        raise _Bad("讲稿是空的")
    return parts


def _payload(text: str) -> list[str | Slot]:
    """Board text / LaTeX with slots. Braces that are not a slot stay literal (LaTeX groups)."""
    parts: list[str | Slot] = []
    pos = 0
    for m in SLOT_RE.finditer(text):
        if m.start() > pos:
            parts.append(text[pos:m.start()])
        parts.append(_slot(m))
        pos = m.end()
    if pos < len(text):
        parts.append(text[pos:])
    return parts


def _ref(node: Tree) -> Ref:
    *ids, args = node.children
    return Ref(str(ids[0]), tuple(str(i) for i in ids[1:]),
               tuple(str(a) for a in args.children) if args is not None else None)


def _action(no: int, cue: int, verb: str, rest: str) -> Action:
    if verb not in VERBS:
        raise _Bad(f"未知的动词「{verb}」，可用：{'、'.join(sorted(VERBS))}")
    act = Action(line=no, cue=cue, verb=verb)
    if verb in ("jot", "eq"):
        head, sep, text = rest.partition(":=")
        head, text = head.strip(), text.strip()
        if not sep or not text:
            raise _Bad(f"{verb} 要写成「{verb}{' <角色>' if verb == 'jot' else ''} := 内容」")
        if verb == "jot":
            if head not in ROLES:
                raise _Bad(f"jot 的角色「{head}」不认识，可用：{'、'.join(sorted(ROLES))}")
            act.role = head
        elif head:
            raise _Bad("eq 和 := 之间不能有别的东西")
        act.text = _payload(text)
    elif verb in ("show", "pulse"):
        act.refs = [_ref(r) for r in _tree("a_refs", rest).children]
    elif verb == "meas":
        head, sep, text = rest.partition("=")
        if not sep or not text.strip():
            raise _Bad("meas 要写成「meas F.XY … = 值」")
        act.refs = [_ref(r) for r in _tree("a_refs", head).children]
        act.text = _payload(text.strip())
    elif verb == "mark":
        ref, quote, style = _tree("a_mark", rest).children
        act.refs = [_ref(ref)]
        act.quote = quote[2:-1] if quote is not None else None
        if style is not None and style not in STYLES:
            raise _Bad(f"未知的标注样式「{style}」，可用：{'、'.join(sorted(STYLES))}")
        act.style = str(style) if style is not None else None
    else:  # view
        target, *opts = _tree("a_view", rest).children
        act.refs = [Ref(str(target), ())]
        for opt in opts:
            key, val = opt.children
            if key in act.opts:
                raise _Bad(f"view 的选项「{key}」重复")
            text = ".".join(str(c) for c in val.children)
            act.opts[str(key)] = text if val.data == "path" else float(text) * (-1 if val.data == "neg_num" else 1)
    return act


# ---------------------------------------------------------------- file


def parse(text: str) -> Script:
    script = Script()
    diags: list[Diag] = []
    figs: list[dict] = []
    fig: dict | None = None  # the open fig block
    sec: Section | None = None
    seen_ids: set[tuple[str, str]] = set()
    has_header = False

    for no, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head, _, rest = line.partition(" ")
        rest = rest.strip()
        try:
            if line.startswith(">"):
                if sec is None:
                    raise _Bad("讲稿行（>）必须写在 stanza 或 qa 下面")
                sec.says.append(Say(no, _say_parts(line[1:].strip())))
            elif line.startswith("@"):
                m = ACTION_RE.fullmatch(line)
                if not m:
                    raise _Bad("动作行要写成「@n <动词> …」")
                if sec is None or not sec.says:
                    raise _Bad("动作行必须跟在一句讲稿（>）后面")
                sec.says[-1].actions.append(_action(no, int(m.group(1)), m.group(2), m.group(3).strip()))
            elif head == "lesson":
                if has_header:
                    raise _Bad("lesson 头只能出现一次")
                has_header = True
                lid, _, title = rest.partition(" ")
                if not re.fullmatch(r"[\w.-]+", lid, re.A):
                    raise _Bad("lesson 头要写成「lesson <id> <标题>」")
                script.id, script.title, script.line = lid, title.strip(), no
            elif head == "use":
                for alias in rest.split():
                    if not IDENT_RE.fullmatch(alias) or alias in dict(script.uses):
                        raise _Bad(f"use 的材料别名「{alias}」不合法或重复")
                    script.uses.append((alias, no))
            elif head == "!unsupported":
                script.unsupported.append((rest or "未说明原因", no))
            elif head == "fig":
                if sec is not None:
                    raise _Bad("fig 块必须写在第一个 stanza 之前")
                name, kind = _tree("m_fig", rest).children
                if kind != "solid3d":
                    raise _Bad(f"v0.1 只支持 solid3d，不支持「{kind}」")
                if any(f["name"] == name for f in figs):
                    raise _Bad(f"图「{name}」重复定义")
                fig = {"name": str(name), "kind": "solid3d", "solid": None, "params": [], "lets": [], "segs": [],
                       "asks": [], "proves": [], "checks": [], "line": no, "seg_lines": {}}
                figs.append(fig)
            elif head in MODEL_HEADS:
                if fig is None:
                    raise _Bad(f"「{head}」只能写在 fig 块里（呈现层不能新增实体或事实）")
                _model_line(head, rest.split(" #")[0].split("\t#")[0].strip(), no, fig)
            elif head in ("stanza", "qa"):
                fig = None
                sid, _, tail = rest.partition(" ")
                if not IDENT_RE.fullmatch(sid):
                    raise _Bad(f"{head} 要写成「{head} <id> …」，id 由字母、数字、下划线组成")
                if (head, sid) in seen_ids:
                    raise _Bad(f"{head} 的 id「{sid}」重复")
                seen_ids.add((head, sid))
                sec = Section(kind=head, id=sid, line=no)
                if head == "stanza":
                    sec.title = tail.strip()
                    script.stanzas.append(sec)
                else:
                    sec.triggers = [t.strip() for t in re.split(r"[|｜]", tail) if t.strip()]
                    script.qas.append(sec)
            else:
                raise _Bad(f"看不懂这一行：「{line[:40]}」")
        except _Bad as e:
            diags.append(Diag(no, None, str(e)))
            if line.startswith(">") and sec is not None:
                sec.says.append(Say(no, []))  # keep the following action lines attached
            elif head == "solid" and fig is not None and fig["solid"] is None:
                fig["solid"] = False  # reported already; do not also report "missing solid"

    for f in figs:
        if not f["solid"]:
            if f["solid"] is None:
                diags.append(Diag(f["line"], None, f"图「{f['name']}」缺少 solid 行"))
            continue
        line, seg_lines = f.pop("line"), f.pop("seg_lines")
        script.figs.append(FigBlock(Scene.model_validate(f), line, seg_lines))
    if diags:
        raise ScriptError(diags)
    return script
