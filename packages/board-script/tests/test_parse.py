"""parse(.bs) -> AST: model layer (Scene), stanzas, qa branches; syntax errors carry line numbers."""

import pytest

from boardscript import ScriptError, parse
from boardscript.nodes import Cue, Ref, Slot


def test_model_layer_equals_golden_scene(pid, source, golden):
    script = parse(source(pid))
    assert [s.model_dump(mode="json") for s in script.scenes] == [golden(f"{pid}.scene.json")]


def test_header_stanzas_and_qas(source):
    script = parse(source("p01"))
    assert (script.id, script.title, script.uses) == ("p01", "四棱锥二面角", [("D1", 4)])
    assert [b.id for b in script.stanzas] == ["b1", "b2", "b3", "b4"]
    assert script.stanzas[2].title == "第二问：作出平面角"
    assert [q.id for q in script.qas] == [*(f"q{i}" for i in range(1, 14)), "_fallback", "_filler"]
    assert script.qas[0].triggers == ["为什么角BED是平面角", "平面角", "为什么是BED", "角BED怎么来的", "BED"]
    assert script.qas[9].triggers[2:4] == ["为什么是120度", "为什么是一百二十度"]  # digits are fine in a trigger
    assert script.qas[-2].triggers == [] and len(script.qas[-1].says) == 2


def test_say_and_action_lines(source):
    b3 = parse(source("p01")).stanzas[2]
    say = b3.says[0]
    assert say.line == 45 and [p.n for p in say.parts if isinstance(p, Cue)] == [1, 2, 3]
    assert [(a.line, a.cue, a.verb) for a in say.actions] == [(46, 1, "pulse"), (47, 2, "show"), (48, 2, "mark"), (49, 3, "show")]
    assert say.actions[1].refs == [Ref("F", ("BE",)), Ref("F", ("E",))]
    assert say.actions[2].refs == [Ref("F", ("rt",), ("B", "E", "P"))]
    assert Slot("?", "F", "c2") in b3.says[1].parts
    b1, b4 = parse(source("p01")).stanzas[0], parse(source("p01")).stanzas[3]
    mark = b1.says[0].actions[2]
    assert (mark.refs, mark.quote, mark.style) == ([Ref("D1", ("q1", "L2"))], "PA⊥底面ABCD", "ring")
    assert b1.says[0].actions[0].opts == {"focus": "q1"} and b4.says[2].actions[1].opts == {"spin": 20.0}
    assert b4.says[0].parts[3:5] == [Cue(2), Slot("=", "F", "be")]  # a cue right in front of the value it reveals
    assert b4.says[0].actions[0].text is None and b4.says[0].actions[1].text == [Slot("=", "F", "be")]
    assert Slot("=", "F", "phi", "deg") in b4.says[2].actions[0].text


def test_cue_digits_are_greedy_and_point_follows():
    script = parse("stanza b1 t\n> 所以@1A1 在底面上，@12B 也是。\n@12 pulse F.B\n")
    assert script.stanzas[0].says[0].parts == ["所以", Cue(1), "A1 在底面上，", Cue(12), "B 也是。"]


def test_scalar_expressions_are_rewritten_not_evaluated():
    script = parse("fig F solid3d\n  solid cube base=square(A,B,C,D; side=a) top=A1,B1,C1,D1\n  param a > 0\n"
                   "  let M = divide(A, B, 1 / 3)\n  ask d = len(A,M)\n  check d == ( a ^ 2 ) / (3*sqrt(a**2))\n")
    scene = script.scenes[0]
    assert scene.params[0].model_dump() == {"name": "a", "cond": "> 0", "line": 3}
    assert scene.lets[0].expr.args == ["A", "B", "1/3"]
    assert scene.checks[0].expr == "(a**2)/(3*sqrt(a**2))"
    assert scene.solid.args["top"] == ["A1", "B1", "C1", "D1"] and scene.solid.args["base"].kw == {"side": "a"}


BAD = """lesson x 标题
fig F solid3d
  solid ball r=2
  let O = meet(AC, BD
  ask phi = eval(1)
  ask q = len(A,B) + 1
  check phi == __import__("os").system("x")
  let m = mid(A,B)
stanza b1 标题
> 一句 @1 话 @1 重复 {x}
@1 fly F.A
> 好的一句。
@1 show F..A
@1 jot big := 字
@1 mark D1.q1.L1 ~"x" wavy
@1 view F spin=
乱写的一行
"""


def test_all_syntax_errors_are_reported_with_lines():
    with pytest.raises(ScriptError) as e:
        parse(BAD)
    assert e.value.lines == [3, 4, 5, 6, 7, 8, 10, 11, 13, 14, 15, 16, 17]
    assert all(d.rule is None and str(d).startswith(f"第{d.line}行") for d in e.value.diags)
    text = str(e.value)
    assert "ball" in text and "eval" in text and "fly" in text and "wavy" in text


@pytest.mark.parametrize("src, line", [
    ("> 没有 stanza 的讲稿\n", 1),
    ("stanza b1 t\n@1 show F.A\n", 2),
    ("stanza b1 t\n> 讲稿\nask x = len(A,B)\n", 3),
    ("stanza b1 t\n> 讲稿\nstanza b1 t\n> 讲稿\n", 3),
    ("fig F solid3d\n  let O = mid(A,B)\nstanza b1 t\n> 讲稿\n", 1),
    ("stanza b1 t\n> 讲稿 {=F.x:min}\n", 2),
    ("stanza b1 t\n> 讲稿\n@1 meas F.AB\n", 3),
])
def test_structural_errors(src, line):
    with pytest.raises(ScriptError) as e:
        parse(src)
    assert e.value.lines == [line]
