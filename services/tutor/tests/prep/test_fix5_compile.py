"""FIX5 (v0.5 review) with the real compiler, kernel and vet layer: wrapped relations (#2), unconfirmed
answers (#6), prose next to a checked formula (#7), the narration (#8), rule G4 in prep (#10) and stanza
titles (#13). Each test edits one line of an evaluation case (fixtures/eval/general) and compiles it the
way prep does (``check_script``)."""

from __future__ import annotations

from functools import cache

import pytest

from tutor.prep.generate import check_script
from tutor.prep.materials import text_material
from tutor.prep.toolchain import DualMark, ScriptError, load_toolchain
from tutor.testing import scenarios_v05 as v05


@cache
def tc():
    return load_toolchain()


@cache
def cases():
    return v05.load_cases()


def compile_case(name: str, old: str | None = None, new: str = "", *, problem: str | None = None,
                 dual: DualMark | None = None, strict: bool = True):
    case = cases()[name]
    src = case.script
    if old is not None:
        assert old in src, old
        src = src.replace(old, new)
    problem = problem or case.problem
    return check_script(tc(), src, text_material(problem), problem, strict, None, dual)


def errors(*args, **kw) -> list[str]:
    with pytest.raises(ScriptError) as e:
        compile_case(*args, **kw)
    return e.value.diagnostics


def blocks(compiled):
    for st in compiled.lesson.stanzas:
        for u in st.utts:
            for op in u.ops:
                if op.vet is not None:
                    body = getattr(op, "tex", None) or "".join(r.s for r in (getattr(op, "runs", None) or []))
                    yield op, body


def block(compiled, needle: str):
    found = [op for op, body in blocks(compiled) if needle in body]
    assert found, needle
    return found[0]


def utt(compiled, needle: str):
    found = [u for st in [*compiled.lesson.stanzas, *compiled.lesson.qas] for u in st.utts if needle in u.say]
    assert found, needle
    return found[0]


G4_CONCL = "> 所以解集是{=W.s}。@1开口向上的二次式，大于零取两根两边。\n@1 jot conclusion := 解集是 $x<2$ 或 $x>3$"
G4_LAST = "@1 jot conclusion := 解集是 $x<2$ 或 $x>3$\n\nqa q1"


# ---------------------------------------------------------------- #2 relations inside braces


@pytest.mark.parametrize("line", [
    "@1 jot conclusion := 由 $(x-2)(x-3)>0$ 得 $\\boxed{2<x<3}$",
    "@1 eq := \\boxed{2<x<3}",
    "@1 jot conclusion := 由 $(x-2)(x-3)>0$ 得 ${2<x<3}$",
    "@1 eq := (x-2)(x-3)>0 \\Rightarrow \\boxed{2<x<3}",
    "@1 eq := \\color{red}{2<x<3}",
])
def test_a_wrapped_wrong_answer_is_caught(line):
    diags = errors("g04", G4_LAST, line + "\n\nqa q1")
    assert any("[核验]" in d and "2<x<3" in d for d in diags)


def test_a_wrapped_right_answer_is_ok_and_a_nested_relation_is_open():
    ok = compile_case("g04", G4_LAST, "@1 jot conclusion := 解集是 $\\boxed{x<2}$ 或 $\\boxed{x>3}$\n\nqa q1")
    assert block(ok, "boxed").vet == "ok"
    nested = compile_case("g04", G4_LAST, "@1 jot conclusion := 解集是 $\\{x\\mid x<2\\}$\n\nqa q1", strict=False)
    op = block(nested, "x\\mid")
    assert (op.vet, op.vet_why) == ("open", "parse")


# ---------------------------------------------------------------- #6 the unconfirmed answer by value


def test_an_unconfirmed_fraction_answer_is_never_ticked():
    c = compile_case("g07", dual=DualMark("W", "p", "differ"))
    for needle in ("\\frac{3+1}{10}=\\frac{2}{5}", "1-\\frac{6}{10}=\\frac{2}{5}"):
        op = block(c, needle)
        assert (op.vet, op.vet_why) == ("open", "model")
    assert block(c, "\\binom{5}{2}=10").vet == "ok"  # not the answer: still checked
    assert utt(c, "等于五分之二").vet == "open"


# ---------------------------------------------------------------- #7 prose in a block with claims


@pytest.mark.parametrize("new", ["@1 jot conclusion := $a_{10}=29$，公差是 2",
                                 "@1 jot conclusion := $a_{10}=29$，所以第十一项也是 29"])
def test_prose_numbers_next_to_a_checked_formula_open_the_block(new):
    c = compile_case("g01", "@1 jot conclusion := $a_{10}=29$，$S_{10}=155$", new, strict=False)
    op = block(c, "a_{10}=29")
    assert (op.vet, op.vet_why) == ("open", "text")


@pytest.mark.parametrize("new,needle", [("@1 jot conclusion := 所以 $x<2$ 或 $x>3$ 时不等式不成立", "不成立"),
                                        ("@1 jot conclusion := 解集是 $x<2$ 或 $x>3$，开口向下", "开口向下")])
def test_comparison_words_next_to_a_checked_formula_open_the_block(new, needle):
    c = compile_case("g04", G4_CONCL, "> 所以解集是{=W.s}。@1开口向上。\n" + new, strict=False)
    op = block(c, needle)
    assert (op.vet, op.vet_why) == ("open", "text")


def test_the_unchanged_cases_keep_their_ticks():
    c = compile_case("g01")
    assert block(c, "a_{10}=29").vet == "ok"
    c = compile_case("g04")
    assert block(c, "x<2").vet == "ok"


# ---------------------------------------------------------------- #8 the narration


@pytest.mark.parametrize("name,old,new,needle", [
    ("g04", G4_CONCL, G4_CONCL.replace("所以解集是{=W.s}。", "所以解集是 x 大于二且小于三。"), "大于二且小于三"),
    ("g09", "每次正面朝上的概率是二分之一", "每次正面朝上的概率是三分之一", "三分之一"),
    ("g01", "> 所以，@1第十项是{=W.a10}，前十项和是{=W.s10}。", "> 所以，@1第十项是一百五十五，前十项和是二十九。",
     "第十项是一百五十五"),
    ("g01", "> 所以，@1第十项是{=W.a10}，前十项和是{=W.s10}。", "> 所以，@1第十项是二十九，前十项和是一百五十五的一半。",
     "一半"),
    ("g08", "其余的人有六种排法", "其余的人有五种排法", "五种排法"),
    ("g08", "一共四个对象排成一排", "一共三个对象排成一排", "三个对象"),
    ("g01", "> 求和公式是@1首项加末项，乘以项数，再除以二。", "> 求和公式是@1首项加末项，乘以项数，再除以二，结果是二十九。",
     "结果是二十九"),
])
def test_wrong_spoken_statements_get_the_faint_dot(name, old, new, needle):
    c = compile_case(name, old, new)
    assert utt(c, needle).vet == "open"


@pytest.mark.parametrize("name,old,new", [
    ("g04", G4_CONCL, G4_CONCL.replace("所以解集是{=W.s}。", "所以解集是 x 小于负二或者大于三。")),
    ("g01", "> 所以，@1第十项是{=W.a10}，前十项和是{=W.s10}。", "> 所以，@1第十项是负二十九，前十项和是{=W.s10}。"),
])
def test_a_negative_said_where_the_board_has_none_is_reported_or_dotted(name, old, new):
    try:
        c = compile_case(name, old, new)
    except ScriptError as e:
        assert any("负" in d and "G2" in d for d in e.diagnostics)
        return
    assert utt(c, "负二").vet == "open"


def test_correct_narration_keeps_no_dot():
    for name in ("g01", "g04", "g07", "g08"):
        c = compile_case(name)
        assert not [u.say for st in c.lesson.stanzas for u in st.utts if u.vet], name
    # the one conservative dot of the set: 「十乘三十二分之一」 says 1/32, the board only writes 10/32
    c = compile_case("g09")
    assert [u.say[:13] for st in c.lesson.stanzas for u in st.utts if u.vet] == ["检验一下：十乘三十二分之一"]


# ---------------------------------------------------------------- #10 G4 in prep, #13 titles


def test_g4_is_only_a_warning_even_in_the_strict_rounds():
    # G4 as an error pushed the writer to turn every spoken step into a checkable formula; prep keeps it a warning
    extra = "\n".join(f"@1 eq := T_{{{k}}}=3\\times{k}" for k in range(11, 30))
    old = "@1 jot headline := 通项公式 → 代入求项 → 求和公式"
    diags = errors("g01", old, old + "\n" + extra)  # strict: only the pacing rules object to 20 writes on one cue
    assert diags and not any("[规则G4]" in d for d in diags)
    lenient = compile_case("g01", old, old + "\n" + extra, strict=False)
    assert any("[规则G4]" in w for w in lenient.lesson.warnings)


def test_g4_is_only_a_warning_in_a_streamed_compile_with_a_scheme_too():
    """2026-12-13: ``stream.compile_with`` (the harness's per-stanza and whole-lesson check when there is a scheme)
    still made G4 an error in strict rounds after the toolchain made it a warning (dffa238): G4 repairs a stanza could
    not fix (eval 2026-12-13: G4×4)."""
    import json

    from contracts import LessonScheme
    from tutor.prep.stream import compile_with

    case = cases()["g01"]
    extra = "\n".join(f"@1 eq := T_{{{k}}}=3\\times{k}" for k in range(11, 30))
    old = "@1 jot headline := 通项公式 → 代入求项 → 求和公式"
    src = case.script.replace(old, old + "\n" + extra)
    scheme = LessonScheme.model_validate(json.loads(case.scheme))
    for strict in (True, False):
        try:
            c = compile_with(tc(), src, text_material(case.problem), case.problem, strict=strict, scheme=scheme)
        except ScriptError as e:  # strict: the pacing rules may object to 20 writes on one cue, never G4
            assert not any("[规则G4]" in d for d in e.diagnostics)
            continue
        assert any("[规则G4]" in w for w in c.lesson.warnings)


def test_g4_does_not_count_claims_open_only_because_the_readings_differed():
    c = compile_case("g07", dual=DualMark("W", "p", "differ"))  # strict: 3 of 7 claims open (model)
    assert not any("[规则G4]" in w for w in c.lesson.warnings)


def test_a_number_in_a_stanza_title_is_a_rule_2_error_in_prep():
    diags = errors("g01", "stanza b3 求第十项", "stanza b3 第十项等于28")
    assert any("[规则2]" in d and "标题" in d and "28" in d for d in diags)


def test_naming_a_choice_option_is_never_ticked():
    """#1 end to end: g04 asked as a choice question. A right board line next to 「选 B」 and the sentence
    「所以选 B」 are open: the vet layer cannot tell which letter is the right one."""
    problem = "不等式 $x^2-5x+6>0$ 的解集是（  ）\nA. $2<x<3$　B. $x<2$ 或 $x>3$　C. $x>3$　D. $x<2$"
    old = G4_CONCL
    new = "> 所以选 B。@1开口向上的二次式，大于零取两根两边。\n@1 jot conclusion := 解集是 $x<2$ 或 $x>3$，选 B"
    c = compile_case("g04", old, new, problem=problem, strict=False)
    op = block(c, "选 B")
    assert (op.vet, op.vet_why) == ("open", "text")
    assert utt(c, "所以选 B").vet == "open"
    wrong = new.replace("$x<2$ 或 $x>3$，选 B", "$2<x<3$，选 A").replace("选 B", "选 A")
    assert any("[核验]" in d and "2<x<3" in d for d in errors("g04", old, wrong, problem=problem))
