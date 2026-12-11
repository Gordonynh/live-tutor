"""Assemble the golden kernel / scene / lesson fixtures from fixtures/scripts/*.bs.

    scripts/py python fixtures/tools/build_golden.py

Fixture tooling only. It is NOT the kernel (WP1) or the compiler (WP2): the geometry of the two
problems is written out by hand below and merely verified with SymPy, and the script reader
understands just enough of ``.bs`` to turn the hand-written lessons into a display list with
``timing: "interp"``. Everything written is validated against the contracts.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

import sympy as sp
from sympy import Matrix, Rational, pi, sqrt

import contracts as c

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "fixtures" / "golden"
SCRIPTS = ROOT / "fixtures" / "scripts"

# ---------------------------------------------------------------- Chinese reader (reference)

DIGITS = "零一二三四五六七八九"


def zh_int(n: int) -> str:
    if n < 0:
        return "负" + zh_int(-n)
    if n < 10:
        return DIGITS[n]
    out, units, zero = "", [(1000, "千"), (100, "百"), (10, "十")], False
    for u, name in units:
        d, n = divmod(n, u)
        if d:
            out += ("零" if zero and out else "") + DIGITS[d] + name
            zero = False
        elif out:
            zero = True
    if n:
        out += ("零" if zero else "") + DIGITS[n]
    return out[1:] if out.startswith("一十") else out


def spoken(e: sp.Expr) -> str:
    e = sp.nsimplify(e)
    if e.is_Rational:
        neg, e = ("负", -e) if e < 0 else ("", e)
        return neg + (zh_int(e.p) if e.q == 1 else f"{zh_int(e.q)}分之{zh_int(e.p)}")
    r, rest = e.as_coeff_Mul()
    neg, r = ("负", -r) if r < 0 else ("", r)
    if rest == pi:
        core, times = "派", ""
    elif rest.is_Pow and rest.exp == Rational(1, 2) and rest.base.is_Integer:
        core, times = f"根号{zh_int(int(rest.base))}", "倍"
    elif rest.func in (sp.asin, sp.acos, sp.atan) and r == 1:
        return neg + {"asin": "反正弦", "acos": "反余弦", "atan": "反正切"}[rest.func.__name__] + spoken(rest.args[0])
    else:
        raise ValueError(f"reader: unsupported {e}")
    num = core if r.p == 1 else f"{zh_int(r.p)}{times}{core}"
    return neg + (num if r.q == 1 else f"{zh_int(r.q)}分之{num}")


def latex(e: sp.Expr) -> str:
    return sp.latex(e, inv_trig_style="full").replace(r"\frac", r"\dfrac")


def form(e: sp.Expr) -> dict:
    return {"exact": str(e), "latex": latex(e), "spoken": spoken(e), "float": round(float(e), 9)}


def deg_form(e: sp.Expr) -> dict:
    d = sp.nsimplify(e * 180 / pi)
    if d.is_Integer:
        return {"exact": str(d), "latex": f"{d}^\\circ", "spoken": f"{zh_int(int(d))}度", "float": float(d)}
    x = round(float(d), 1)
    whole, frac = str(x).split(".")
    return {"exact": str(d), "latex": f"\\approx {x}^\\circ",
            "spoken": f"约{zh_int(int(whole))}点{DIGITS[int(frac)]}度", "float": round(float(d), 9)}


# ---------------------------------------------------------------- geometry helpers (SymPy, exact)


def V(*xs) -> Matrix:
    return Matrix([sp.sympify(x) for x in xs])


def foot_on_line(x: Matrix, a: Matrix, b: Matrix) -> Matrix:
    d = b - a
    return a + d * ((x - a).dot(d) / d.dot(d))


def length(a: Matrix, b: Matrix) -> sp.Expr:
    return sp.sqrt((a - b).dot(a - b))


def angle(u: Matrix, v: Matrix) -> sp.Expr:
    return sp.acos(sp.simplify(u.dot(v) / sp.sqrt(u.dot(u) * v.dot(v))))


def normal(a: Matrix, b: Matrix, cc: Matrix) -> Matrix:
    return (b - a).cross(cc - a)


def is_zero(m) -> bool:
    return all(sp.simplify(x) == 0 for x in (m if isinstance(m, Matrix) else [m]))


def split_pts(s: str) -> list[str]:
    return re.findall(r"[A-Z]\d*", s)


def tex_name(s: str) -> str:
    return "".join(p[0] + (f"_{p[1:]}" if len(p) > 1 else "") for p in split_pts(s))


# ---------------------------------------------------------------- the two problems, by hand


def problem_p01() -> dict:
    A, B, C, D, P = V(0, 0, 0), V(2, 0, 0), V(2, 2, 0), V(0, 2, 0), V(0, 0, 2)
    O = (A + C) / 2  # meet(AC, BD): diagonals of the square
    assert is_zero((O - B).cross(D - B))
    E = foot_on_line(B, P, C)
    assert E == V(Rational(4, 3), Rational(4, 3), Rational(2, 3))
    phi = angle(B - foot_on_line(B, P, C), D - foot_on_line(D, P, C))
    assert foot_on_line(D, P, C) == E  # the same foot: ∠BED is the plane angle
    assert phi == 2 * pi / 3
    n_pac = normal(P, A, C)
    return dict(
        pts={"A": A, "B": B, "C": C, "D": D, "P": P, "O": O, "E": E},
        faces=[["A", "D", "C", "B"], ["P", "A", "B"], ["P", "B", "C"], ["P", "C", "D"], ["P", "D", "A"]],
        camera={"yaw": -12, "pitch": 18},  # textbook view; scored for point/segment separation
        facts={
            "phi": ("angle", phi),
            "cosphi": ("scalar", sp.cos(phi)),
            "be": ("length", length(B, E)),
            "bd": ("length", length(B, D)),
            "pb": ("length", length(P, B)),
            "pc": ("length", length(P, C)),
        },
        proofs={
            "c1": is_zero((D - B).cross(n_pac)),
            "c2": is_zero((E - D).dot(C - P)),
            "c3": is_zero((E - B).dot(C - P)),
            "c4": is_zero((D - B).dot(C - A)),
        },
        expect={"phi": 2 * pi / 3, "cosphi": Rational(-1, 2), "be": 2 * sqrt(6) / 3, "bd": 2 * sqrt(2),
                "pb": 2 * sqrt(2), "pc": 2 * sqrt(3)},
    )


def problem_p02() -> dict:
    A, B, C = V(0, 0, 0), V(2, 0, 0), V(0, 2, 0)
    A1, B1, C1 = V(0, 0, 2), V(2, 0, 2), V(0, 2, 2)
    M = (B + C) / 2
    n_abc = normal(A, B, C)
    d = M - A1
    theta = sp.asin(sp.simplify(sp.Abs(d.dot(n_abc)) / sp.sqrt(d.dot(d) * n_abc.dot(n_abc))))
    assert is_zero(normal(B, C, C1).dot(B1 - B))  # B, C, C1, B1 coplanar
    return dict(
        pts={"A": A, "B": B, "C": C, "A1": A1, "B1": B1, "C1": C1, "M": M},
        faces=[["A", "C", "B"], ["A1", "B1", "C1"], ["A", "B", "B1", "A1"], ["B", "C", "C1", "B1"],
               ["C", "A", "A1", "C1"]],
        camera={"yaw": -62, "pitch": 20},  # keeps face BCC1B1 towards the viewer
        facts={
            "theta": ("angle", theta),
            "sintheta": ("scalar", sp.simplify(sp.sin(theta))),
            "am": ("length", length(A, M)),
            "a1m": ("length", length(A1, M)),
            "aa1": ("length", length(A, A1)),
            "bc": ("length", length(B, C)),
        },
        proofs={
            "c1": is_zero((M - A).dot(C - B)),
            "c2": is_zero((B1 - B).dot(M - A)),
            "c3": is_zero((M - A).cross(normal(B, C, C1))),
            "c4": is_zero((A1 - A).cross(n_abc)),
        },
        expect={"sintheta": sqrt(6) / 3, "am": sqrt(2), "a1m": sqrt(6), "aa1": sp.Integer(2), "bc": 2 * sqrt(2)},
    )


PROBLEMS = {"p01": ("d1", problem_p01), "p02": ("d2", problem_p02)}

# ---------------------------------------------------------------- model layer -> Scene

CALL = re.compile(r"^([a-z_]+)\((.*)\)$", re.S)


def split_top(s: str, seps: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch in seps and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [x.strip() for x in out + [cur] if x.strip()]


def parse_term(s: str):
    s = s.strip()
    m = CALL.match(s)
    if not m:
        return s
    pos, _, kw = m.group(2).partition(";")
    kws = dict(tuple(x.strip() for x in item.split("=", 1)) for item in split_top(kw, ","))
    return {"fn": m.group(1), "args": [parse_term(a) for a in split_top(pos, ",")], "kw": kws}


def parse_scene(lines: list[tuple[int, str]]) -> dict:
    scene = None
    for no, raw in lines:
        s = raw.strip()
        head, _, rest = s.partition(" ")
        rest = rest.strip()
        if head == "fig":
            name, kind = rest.split()
            scene = {"name": name, "kind": kind, "solid": None, "params": [], "lets": [], "segs": [],
                     "asks": [], "proves": [], "checks": []}
        elif head == "solid":
            template, _, kv = rest.partition(" ")
            args = {}
            for item in split_top(kv, " "):
                k, v = item.split("=", 1)
                parts = split_top(v, ",")
                args[k] = parts if len(parts) > 1 else parse_term(v)
            scene["solid"] = {"template": template, "args": args, "line": no}
        elif head == "param":
            name, _, cond = rest.partition(" ")
            scene["params"].append({"name": name, "cond": cond.strip() or None, "line": no})
        elif head in ("let", "ask", "prove"):
            name, expr = (x.strip() for x in rest.split("=", 1))
            scene[head + "s"].append({"name": name, "expr": parse_term(expr), "line": no})
        elif head == "seg":
            scene["segs"] += rest.split()
        elif head == "check":
            name, expr = (x.strip() for x in rest.split("==", 1))
            scene["checks"].append({"name": name, "expr": expr, "line": no})
        else:
            raise ValueError(f"line {no}: unknown model-layer statement {s!r}")
    return c.Scene.model_validate(scene).model_dump(mode="json")


def show_term(t) -> str:
    if isinstance(t, str):
        return t
    kw = "; " + ", ".join(f"{k}={v}" for k, v in t["kw"].items()) if t["kw"] else ""
    sep = "," if t["fn"] in ("plane", "len", "face", "ang") else ", "
    return f"{t['fn']}({sep.join(show_term(a) for a in t['args'])}{kw})"


def proof_reading(expr: dict) -> tuple[str, str]:
    assert expr["fn"] == "perp", expr
    a, b = expr["args"]
    if isinstance(b, dict):  # line ⊥ plane
        plane = "".join(b["args"])
        return f"{a} 垂直于平面 {plane}", f"${tex_name(a)}\\perp$ 平面 ${tex_name(plane)}$"
    return f"{a} 垂直于 {b}", f"${tex_name(a)}\\perp {tex_name(b)}$"


def build_kernel(pid: str, scene: dict) -> dict:
    prob = PROBLEMS[pid][1]()
    for name, want in prob["expect"].items():
        got = prob["facts"][name][1]
        assert sp.simplify(got - want) == 0, (pid, name, got, want)
    pts = prob["pts"]
    assert [a["name"] for a in scene["asks"]] == list(prob["facts"]), "script asks != hand table"
    assert [p["name"] for p in scene["proves"]] == list(prob["proofs"]), "script proves != hand table"
    facts = {}
    for ask in scene["asks"]:
        kind, val = prob["facts"][ask["name"]]
        val = sp.nsimplify(sp.simplify(val))
        facts[ask["name"]] = {**form(val), "name": ask["name"], "kind": kind, "expr": show_term(ask["expr"]),
                              "deg": deg_form(val) if kind == "angle" else None}
    proofs = {}
    for pr in scene["proves"]:
        spoken_, board = proof_reading(pr["expr"])
        proofs[pr["name"]] = {"name": pr["name"], "expr": show_term(pr["expr"]),
                              "status": "proved" if prob["proofs"][pr["name"]] else "refuted",
                              "spoken": spoken_, "board": board}
    checks = {}
    for ch in scene["checks"]:
        want = sp.sympify(ch["expr"])
        got = sp.sympify(facts[ch["name"]]["exact"])
        checks[ch["name"]] = {"name": ch["name"], "expected": str(want), "got": str(got),
                              "ok": sp.simplify(want - got) == 0}
    result = {
        "name": scene["name"],
        "fig": {
            "kind": "solid3d", "convex": True,
            "pts": {k: [round(float(x), 6) for x in v] for k, v in pts.items()},
            "faces": prob["faces"],
            "segs": {s: split_pts(s) for s in scene["segs"]},
            "camera": prob["camera"],
        },
        "pts_exact": {k: [str(x) for x in v] for k, v in pts.items()},
        "params": {},
        "facts": facts, "proofs": proofs, "checks": checks,
        "warnings": [], "elapsed_ms": 0.0,
    }
    # faces must be counter-clockwise seen from outside (outward normal away from the centroid)
    solid = sorted({p for f in prob["faces"] for p in f})
    centre = sum((pts[p] for p in solid), V(0, 0, 0)) / len(solid)
    for f in prob["faces"]:
        n = normal(pts[f[0]], pts[f[1]], pts[f[2]])
        assert n.dot(pts[f[0]] - centre) > 0, f"face {f} is not outward"
        assert all(is_zero(n.dot(pts[p] - pts[f[0]])) for p in f), f"face {f} is not planar"
    return c.KernelResult.model_validate(result).model_dump(mode="json")


# ---------------------------------------------------------------- presentation layer -> Lesson

SLOT = re.compile(r"\{([=?])([A-Za-z]\w*)\.(\w+)(?::(\w+))?\}")
CUE = re.compile(r"@(\d+)")
DUR = {"fig.show": (400, 900), "fig.pulse": (500, 1000), "fig.mark": (300, 800), "fig.meas": (400, 900),
       "fig.view": (800, 2000), "mat.mark": (300, 800), "mat.view": (400, 900), "math": (600, 2400)}
TEXT_MS = (60, 120)  # per written glyph of a jot line
TAIL_MS = 350  # a board line may run this far past the end of its sentence (the runtime's gap between sentences)
TEX_LAYOUT = {"text", "dfrac", "frac", "tfrac", "mathrm", "mathbf", "mathit", "left", "right", "quad", "qquad",
              "displaystyle", "limits"}
TEX_TOKEN = re.compile(r"\\([A-Za-z]+)|\\.|\S")


def glyphs(runs: list[dict]) -> int:
    """Written glyphs of a jot line: characters of the text runs, and for a math run what MathJax
    draws: a symbol command (``\\perp``, ``\\sqrt``) is one glyph, layout commands, braces, ``_``
    and ``^`` are none. Mirrors ``boardscript.bake.glyphs``."""
    n = 0
    for run in runs:
        if run["t"] != "math":
            n += sum(not ch.isspace() for ch in run["s"])
            continue
        for m in TEX_TOKEN.finditer(run["s"]):
            if m.group(1):
                n += m.group(1) not in TEX_LAYOUT
            elif not m.group().startswith("\\"):
                n += m.group() not in "{}_^&~$"
    return max(n, 1)


def char_ms(ch: str) -> int:
    """Silent-timeline model (timing = "interp"): ms taken by one character of ``say``."""
    if ch.isspace():
        return 0
    if ch in "，、,":
        return 260
    if ch in "。！？；：.!?;:":
        return 420
    if ch == "-":
        return 60
    if ch.isascii() and ch.isalnum():
        return 240
    if "一" <= ch <= "鿿":
        return 210
    return 120


def interp_times(say: str) -> tuple[list[list[int]], int]:
    spans: list[list[int]] = []
    t = 0
    for i, ch in enumerate(say):
        ms = char_ms(ch)
        if ms == 0 and spans:
            spans[-1][1] = i + 1  # silent characters ride on the previous span
            continue
        if ms == 0:
            continue
        spans.append([spans[-1][1] if spans else 0, i + 1, t, t + ms])
        t += ms
    return spans, t


def time_at(spans: list[list[int]], dur: int, at: int) -> int:
    for c0, c1, t0, t1 in spans:
        if c0 <= at < c1:
            return t0 if at == c0 else t1
    return dur


def norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s).replace(" ", "")


class Compiler:
    def __init__(self, kernel: dict, alias: str, index: dict):
        self.k, self.alias, self.index = kernel, alias, index
        self.lines = {ln["id"]: ln for b in index["blocks"] for ln in b["lines"]}
        self.blocks = {b["id"]: b for b in index["blocks"]}

    def slot(self, m: re.Match, mode: str) -> str:
        kind, fig, name, fmt = m.groups()
        assert fig == self.k["name"], m.group(0)
        if kind == "?":
            proof = self.k["proofs"][name]
            assert proof["status"] == "proved", f"{name} is not proved"
            return proof["spoken"] if mode == "say" else proof["board"]
        fact = self.k["facts"][name]
        src = fact["deg"] if fmt == "deg" else fact
        return src["spoken"] if mode == "say" else src["latex"]

    def say(self, text: str) -> tuple[str, dict[int, int]]:
        # cues are read before the slots are filled in: a value may start with a digit
        out, cues, pos = "", {0: 0}, 0
        for m in CUE.finditer(text):
            out += SLOT.sub(lambda s: self.slot(s, "say"), text[pos:m.start()])
            cues[int(m.group(1))] = len(out)
            pos = m.end()
        return out + SLOT.sub(lambda s: self.slot(s, "say"), text[pos:]), cues

    def ents(self, toks: list[str]) -> tuple[str, list[str]]:
        fig = {t.split(".", 1)[0] for t in toks}
        assert fig == {self.k["name"]}, toks
        ents = [t.split(".", 1)[1] for t in toks]
        pts = self.k["fig"]["pts"]
        for e in ents:
            assert e == "body" or all(p in pts for p in split_pts(e.partition("(")[2] or e)), f"unknown entity {e}"
        return self.k["name"], ents

    def quote(self, ref: str, quote: str) -> tuple[list[list[float]], str]:
        line = self.lines[ref]
        i = norm(line["text"]).find(norm(quote))
        assert i >= 0 and len(norm(line["text"])) == len(line["text"]), f"quote {quote!r} not in {ref}"
        j = i + len(norm(quote))
        a, b = line["chars"][i]["q"], line["chars"][j - 1]["q"]
        return [[a[0], a[1], b[2], b[3], b[4], b[5], a[6], a[7]]], f"{ref}[{i}:{j}]"

    def action(self, verb: str, rest: str) -> dict:
        body, _, text = rest.partition(":=")
        body, text = body.strip(), text.strip()
        if verb == "jot":
            runs = []
            for i, part in enumerate(re.split(r"\$", text)):
                if not part:
                    continue
                if i % 2:
                    assert not re.search(r"[一-鿿]", part), f"CJK inside math: {part}"
                    runs.append({"t": "math", "s": SLOT.sub(lambda m: self.slot(m, "tex"), part)})
                else:
                    runs.append({"t": "text", "s": part})
            return {"k": "text", "role": body, "runs": runs}
        if verb == "eq":
            return {"k": "math", "tex": SLOT.sub(lambda m: self.slot(m, "tex"), text)}
        if verb in ("show", "pulse"):
            fig, ents = self.ents(body.split())
            return {"k": f"fig.{verb}", "fig": fig, "ents": ents}
        if verb == "meas":
            lhs, _, val = body.partition("=")
            fig, ents = self.ents(lhs.split())
            return {"k": "fig.meas", "fig": fig, "ents": ents, "tex": SLOT.sub(lambda m: self.slot(m, "tex"), val.strip())}
        if verb == "view":
            target, *opts = body.split()
            kv = dict(o.split("=", 1) for o in opts)
            if target == self.alias:
                block = self.blocks[kv["focus"]]
                return {"k": "mat.view", "mat": target, "page": block["page"], "quad": block["quad"]}
            return {"k": "fig.view", "fig": target, **{k: float(v) for k, v in kv.items()}}
        if verb == "mark" and body.startswith(self.alias + "."):
            m = re.fullmatch(r'(\S+)\s+~"([^"]+)"\s+(\w+)', body)
            ref = m.group(1).split(".", 1)[1]
            quads, src = self.quote(ref, m.group(2))
            page = next(b["page"] for b in self.index["blocks"] if any(ln["id"] == ref for ln in b["lines"]))
            return {"k": "mat.mark", "mat": self.alias, "page": page, "style": m.group(3), "quads": quads,
                    "src": src, "coarse": False}
        if verb == "mark":
            m = re.fullmatch(r"(\w+)\.(rt|ang|par|eq)\(([^)]*)\)", body)
            rel = {"rt": "right", "ang": "arc", "par": "parallel", "eq": "equal"}[m.group(2)]
            pts = [p for arg in m.group(3).split(",") for p in split_pts(arg)]
            self.check_rel(rel, pts)
            return {"k": "fig.mark", "fig": m.group(1), "rel": rel, "pts": pts}
        raise ValueError(f"unknown verb {verb}")

    def check_rel(self, rel: str, pts: list[str]) -> None:
        P = {k: V(*v) for k, v in self.k["pts_exact"].items()}
        if rel == "right":
            x, v, y = (P[p] for p in pts)
            assert is_zero((x - v).dot(y - v)), f"not a right angle: {pts}"
        elif rel == "equal":
            a, b, cc, d = (P[p] for p in pts)
            assert sp.simplify(length(a, b) - length(cc, d)) == 0, f"not equal: {pts}"
        elif rel == "parallel":
            a, b, cc, d = (P[p] for p in pts)
            assert is_zero((b - a).cross(d - cc)), f"not parallel: {pts}"

    def utt(self, uid: str, text: str, actions: list[tuple[int, str, str]]) -> dict:
        say, cues = self.say(text)
        times, dur = interp_times(say)
        ops = []
        for n, (cue, verb, rest) in enumerate(actions, 1):
            at = cues[cue]
            ops.append({"id": f"{uid}.{n}", "at": at, "t": time_at(times, dur, at), "dur": 0, **self.action(verb, rest)})
        starts = sorted({o["t"] for o in ops} | {dur})
        for o in ops:
            gap = next((t for t in starts if t > o["t"]), dur) - o["t"]
            if o["k"] == "text":
                n = glyphs(o["runs"])
                lo, hi = TEXT_MS[0] * n, TEXT_MS[1] * n
            else:
                lo, hi = DUR[o["k"]]
            o["dur"] = int(min(max(gap, lo), hi))
            if o["k"] in ("text", "math"):  # board lines end with the sentence
                o["dur"] = min(o["dur"], dur + TAIL_MS - o["t"])
        return {"id": uid, "say": say, "audio": None, "dur": dur, "timing": "interp", "times": times, "ops": ops}


def read_script(path: Path) -> dict:
    """Split a .bs file into header, model-layer lines and presentation sections."""
    out = {"id": None, "title": None, "use": None, "fig": [], "sections": []}
    sec = None
    for no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        head, _, rest = s.partition(" ")
        if head == "lesson":
            out["id"], _, out["title"] = rest.partition(" ")
        elif head == "use":
            out["use"] = rest.strip()
        elif head == "fig" or (raw.startswith(" ") and sec is None):
            out["fig"].append((no, raw))
        elif head in ("stanza", "qa"):
            sid, _, tail = rest.partition(" ")
            sec = {"type": head, "id": sid, "tail": tail.strip(), "utts": []}
            out["sections"].append(sec)
        elif head == ">":
            sec["utts"].append({"text": rest.strip(), "actions": []})
        elif head.startswith("@"):
            verb, _, tail = rest.partition(" ")
            sec["utts"][-1]["actions"].append((int(head[1:]), verb, tail.strip()))
        else:
            raise ValueError(f"{path.name}:{no}: cannot read {s!r}")
    return out


def build_lesson(script: dict, kernel: dict, index: dict) -> dict:
    comp = Compiler(kernel, script["use"], index)
    stanzas, qas = [], []
    for sec in script["sections"]:
        prefix = sec["id"] if sec["type"] == "stanza" else f"qa.{sec['id']}"
        utts = [comp.utt(f"{prefix}.u{i}", u["text"], u["actions"]) for i, u in enumerate(sec["utts"], 1)]
        if sec["type"] == "stanza":
            stanzas.append({"id": sec["id"], "title": sec["tail"], "utts": utts})
        else:
            triggers = [t.strip() for t in sec["tail"].split("|") if t.strip()]
            qas.append({"id": sec["id"], "triggers": triggers, "utts": utts})
    text = "\n".join(ln["text"] for b in index["blocks"] for ln in b["lines"])
    lesson = {
        "v": c.CONTRACT_VERSION, "id": script["id"], "title": script["title"], "column_w": c.COLUMN_W,
        "warnings": [],
        "materials": {script["use"]: {"id": index["material"], "kind": "photo", "pages": index["pages"], "text": text}},
        "figs": {kernel["name"]: kernel["fig"]},
        "stanzas": stanzas, "qas": qas,
    }
    return v06_timing(c.Lesson.model_validate(lesson).model_dump(mode="json"))


def v06_timing(lesson: dict) -> dict:
    """v0.6 (docs/V05-ARCH.md §5.2, revision 15): the files carry the production bake's ``Op.t`` / ``Op.dur``
    (reveal costs, one pen); every other byte stays the builder's own, so ``golden_check.py --mask-timing`` still
    compares them with v0.4. The bake keeps each sentence's ``dur`` and ``times`` (asserted here)."""
    from boardscript import bake

    baked = bake(c.Lesson.model_validate(lesson)).model_dump(mode="json")
    timing: dict[str, tuple[int, int]] = {}
    for key in ("stanzas", "qas"):
        for new_sec, old_sec in zip(baked[key], lesson[key]):
            for new_u, old_u in zip(new_sec["utts"], old_sec["utts"]):
                assert (new_u["id"], new_u["dur"], new_u["times"]) == (old_u["id"], old_u["dur"], old_u["times"]), new_u["id"]
                timing.update({op["id"]: (op["t"], op["dur"]) for op in new_u["ops"]})
    for key in ("stanzas", "qas"):
        for sec in lesson[key]:
            for u in sec["utts"]:
                for op in u["ops"]:
                    op["t"], op["dur"] = timing[op["id"]]
    return lesson


# ---------------------------------------------------------------- output


def dump(obj) -> str:
    """Pretty JSON where anything that fits in 150 columns stays on one line."""
    def enc(o, ind, key=None):
        pad = "  " * ind
        compact = json.dumps(o, ensure_ascii=False, separators=(", ", ": "))
        if not isinstance(o, (dict, list)) or not o or len(compact) + 2 * ind < 150:
            return compact
        if isinstance(o, dict):
            items = [f"{pad}  {json.dumps(k, ensure_ascii=False)}: {enc(v, ind + 1, k)}" for k, v in o.items()]
            return "{\n" + ",\n".join(items) + f"\n{pad}}}"
        if key == "times":  # many small spans: ten per line
            rows = [", ".join(json.dumps(x, separators=(",", ":")) for x in o[i:i + 10]) for i in range(0, len(o), 10)]
            return "[\n" + ",\n".join(f"{pad}  {r}" for r in rows) + f"\n{pad}]"
        return "[\n" + ",\n".join(f"{pad}  {enc(v, ind + 1)}" for v in o) + f"\n{pad}]"
    return enc(obj, 0) + "\n"


def main() -> int:
    for pid, (mid, _) in PROBLEMS.items():
        script = read_script(SCRIPTS / f"{pid}.bs")
        scene = parse_scene(script["fig"])
        kernel = build_kernel(pid, scene)
        index = json.loads((GOLDEN / f"{mid}.index.json").read_text(encoding="utf-8"))
        lesson = build_lesson(script, kernel, index)
        for name, obj in (("scene", scene), ("kernel", kernel), ("lesson", lesson)):
            path = GOLDEN / f"{pid}.{name}.json"
            text = dump(obj)
            assert json.loads(text) == obj
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
        n_utt = sum(len(b["utts"]) for b in lesson["stanzas"])
        total = sum(u["dur"] for b in lesson["stanzas"] for u in b["utts"])
        print(f"  {pid}: {len(lesson['stanzas'])} stanzas, {n_utt} utts, {total / 1000:.1f}s silent, {len(lesson['qas'])} qa")
        for name, f in kernel["facts"].items():
            print(f"    {name:9s} {f['exact']:18s} {f['spoken']:12s} {f['latex']}" + (f"   [{f['deg']['spoken']}]" if f["deg"] else ""))
        for name, p in kernel["proofs"].items():
            print(f"    {name:9s} {p['status']:8s} {p['spoken']}   |   {p['board']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
