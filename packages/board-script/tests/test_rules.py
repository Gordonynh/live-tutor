"""The six compiler rules of MVP-ARCH §4.1: each violation is reported with its source line."""

import pytest

from boardscript import ScriptError, compile, lint


def errors(src, kernel, anchors=None, **kw):
    with pytest.raises(ScriptError) as e:
        compile(src, kernel, anchors, **kw)
    return [(d.line, d.rule) for d in e.value.diags], str(e.value)


# ---------------------------------------------------------------- rule 1: references exist, types match

@pytest.mark.parametrize("old, new, needle", [
    ("@2 show F.BE F.E", "@2 show F.BE F.X", "没有点 X"),  # unknown point
    ("@2 show F.BE F.E", "@2 show F.AE F.E", "线段 AE"),  # neither an edge nor a declared seg
    ("@2 show F.BE F.E", "@2 show F.phi", "是事实"),  # a fact is not an entity
    ("@2 show F.BE F.E", "@2 show G.BE", "图「G」不存在"),  # unknown figure
    ("@2 show F.BE F.E", "@2 show F.rt(B,E,P)", "只能跟在 mark 后面"),  # a relation is not an entity
    ("@2 show F.BE F.E", "@4 show F.BE", "@4"),  # cue missing from the say line
    ("都等于@2{=F.be}", "都等于@2{=F.bx}", "事实 F.bx 不存在"),  # unknown fact
    ("都等于@2{=F.be}", "都等于@2{=F.c1}", "它是断言"),  # proof used as a value
    ("都等于@2{=F.be}", "都等于@2{=F.be:deg}", "不是角"),  # a length has no degree form
    ("由对称性，{?F.c2}", "由对称性，{?F.phi}", "它是事实"),  # fact used as a statement
    ('@3 mark D1.q1.L2 ~"PA=2" shade', '@3 mark D1.q1.L9 ~"PA=2" shade', "锚点 D1.q1.L9 不存在"),
    ("@0 view D1 focus=q1", "@0 view D1 focus=q7", "锚点 D1.q7 不存在"),
    ("@3 mark F.ang(B,E,D)", "@3 mark F.PC", "关系标记"),  # mark needs a relation or an anchor
    ("  let E = foot(B, PC)", "  let E = foot(B, PX)", "点 X 还没有定义"),  # model layer
    ("  ask cosphi = cos(phi)", "  ask cosphi = cos(psi)", "名字 psi 还没有定义"),
    ("  check phi == 2*pi/3", "  check rho == 2*pi/3", "不是一个 ask"),
])
def test_rule1_unknown_or_mistyped_reference(source, kernel, anchors, mutate, old, new, needle):
    src, line = mutate(source(), old, new)
    found, text = errors(src, kernel(), anchors())
    assert (line, 1) in found and needle in text
    assert f"第{line}行 [规则1]" in text


# ---------------------------------------------------------------- rule 2: numbers come from the problem

@pytest.mark.parametrize("old, new, bad", [
    ("而且 @3PA 等于 2。", "而且 @3PA 等于 3。", "3"),  # say
    ("都等于@2{=F.be}", "都等于@2 1.63", "1.63"),  # a computed value typed by hand
    ("$\\angle BED$ 是二面角", "$\\angle BED=120^\\circ$ 是二面角", "120"),  # jot
    ("side=2) over=A height=2", "side=2) over=A height=5", "5"),  # template numbers too
])
def test_rule2_number_not_in_problem_text(source, kernel, anchors, mutate, old, new, bad):
    src, line = mutate(source(), old, new)
    found, text = errors(src, kernel(), anchors())
    assert found == [(line, 2)] and f"数字 {bad} " in text.replace("的数 ", "的数字 ")


@pytest.mark.parametrize("new, rules", [
    ("@2 meas F.BD = 2.83", [1, 2]),  # by hand: bound to nothing, and not a number of the problem
    ("@2 meas F.BD = {=F.be}", [1]),  # BE's length beside BD
    ("@2 meas F.BD = {=F.pc}", [1]),  # PC = 2√3, BD = 2√2
    ("@2 meas F.BD = {=F.phi}", [1]),  # an angle beside a segment
    ("@2 meas F.E = {=F.be}", [1]),  # a point is not a segment
    ("@2 meas F.face(P,B,C) = {=F.be}", [1]),
])
def test_meas_on_a_solid_is_the_length_of_that_segment(source, kernel, anchors, mutate, new, rules):
    """FIX3 §5 for solids: beside a segment only a length slot equal to that segment's."""
    src, line = mutate(source(), "@2 meas F.BD = {=F.bd}", new)
    found, _ = errors(src, kernel(), anchors())
    assert sorted(found) == [(line, r) for r in rules]


def test_meas_on_a_solid_may_use_an_equal_length(source, kernel, anchors, mutate):
    """p01 writes BE's value beside DE too (DE = BE by symmetry); PB = BD = 2√2 is as good."""
    assert "meas F.BE F.DE = {=F.be}" in source()
    src, _ = mutate(source(), "@2 meas F.BD = {=F.bd}", "@2 meas F.BD = {=F.pb}")
    compile(src, kernel(), anchors())


def test_rule2_allows_problem_numbers_point_names_slots_and_eq(source, kernel, anchors, mutate):
    src, _ = mutate(source("p02"), "> @1M 是 BC 的中点。", "> @1M 是 BC 的中点，第 2 问用到 A1、BCC1B1。")
    assert lint(src, kernel("p02"), anchors("p02")) == []  # p02 has A1, BB_1, \dfrac{2}{\sqrt{6}} in eq
    # the reference text can be given explicitly; then "2" is no longer allowed
    found, _ = errors(source(), kernel(), anchors(), problem_text="四棱锥 P-ABCD，PA⊥底面")
    assert {rule for _, rule in found} == {2} and (7, 2) in found and (24, 2) in found


# ---------------------------------------------------------------- rule 3: the kernel confirms relations

@pytest.mark.parametrize("old, new, needle", [
    ("@2 mark F.rt(B,E,P)", "@2 mark F.rt(B,E,D)", "不是直角"),  # angle BED is 120 degrees
    ("@1 mark F.rt(B,O,C)", "@1 mark F.par(AC,BD)", "不平行"),
    ("@1 mark F.rt(B,O,C)", "@1 mark F.eq(AC,AB)", "不相等"),
    ("@1 pulse F.face(P,A,C)", "@1 pulse F.face(P,A,C,D)", "不共面"),
])
def test_rule3_relation_refuted_by_kernel(source, kernel, anchors, mutate, old, new, needle):
    src, line = mutate(source(), old, new)
    found, text = errors(src, kernel(), anchors())
    assert found == [(line, 3)] and needle in text


def test_rule3_unknown_verdict_and_unproved_statement(source, kernel, anchors):
    stub = kernel()
    stub.holds = lambda scene, rel: None
    found, text = errors(source(), stub, anchors())
    assert (37, 3) in found and "无法确认" in text

    def refute(data):
        data["proofs"]["c2"]["status"] = "refuted"
    found, text = errors(source(), kernel(patch=refute), anchors())
    assert found == [(50, 3), (85, 3), (123, 3)] and "没有证成" in text  # every sentence that says {?F.c2}


# ---------------------------------------------------------------- rule 4: exact quote or coarse bar

@pytest.mark.parametrize("quote", ["PA=3", "PA=2!", "pa=2", "PA⊥底面ABCD，PA=2。(1)"])
def test_rule4_unmatched_quote_falls_back_to_coarse_bar(source, kernel, anchors, mutate, quote):
    src, line = mutate(source(), '~"PA=2" shade', f'~"{quote}" shade')
    idx = anchors()
    lesson = compile(src, kernel(), idx)
    op = lesson.stanzas[0].utts[0].ops[3]
    l2 = idx.blocks[0].lines[1]
    assert op.model_dump(exclude={"id", "at", "t", "dur"}) == {
        "k": "mat.mark", "mat": "D1", "page": 0, "style": "bar", "quads": [l2.quad], "src": "q1.L2", "coarse": True}
    assert len(lesson.warnings) == 1 and lesson.warnings[0].startswith(f"第{line}行 [规则4]")
    diags = lint(src, kernel(), idx)
    assert [(d.line, d.rule, d.severity) for d in diags] == [(line, 4, "warning")]


@pytest.mark.parametrize("quote, fatal", [("PA=3", True), ("pa=2", True), ("PA=2!", True), ("边长为3", True),
                                          ("底面是菱形", False), ("PA=2", None)])
def test_rule4_strict_quotes_refuse_a_missed_letter_or_digit(source, kernel, anchors, mutate, quote, fatal):
    """FIX3 §1 (the prep pipeline compiles with ``strict_quotes``): a quote with a Latin letter or
    a digit that is not in the material means the script is about another problem."""
    src, line = mutate(source(), '~"PA=2" shade', f'~"{quote}" shade')
    diags = [(d.line, d.rule, d.severity) for d in lint(src, kernel(), anchors(), strict_quotes=True)]
    assert diags == ([] if fatal is None else [(line, 4, "error" if fatal else "warning")])
    if fatal:
        with pytest.raises(ScriptError, match="一字不差"):
            compile(src, kernel(), anchors(), strict_quotes=True)
    else:
        assert compile(src, kernel(), anchors(), strict_quotes=True)


@pytest.mark.parametrize("quote, src_ref", [
    ("PA=2", "q1.L2[10:14]"),
    (" P A ＝ ２ ", "q1.L2[10:14]"),  # spaces removed, full-width folded
    ("PA=2.", None),  # no fuzzy matching of punctuation either: "。" is not "."
    ("底面ABCD,PA", "q1.L2[3:12]"),  # the line has a full-width comma
    ("  ", "q1.L2"),  # an empty quote means the whole line, not a miss
])
def test_rule4_match_is_exact_after_normalisation(source, kernel, anchors, mutate, quote, src_ref):
    src, _ = mutate(source(), '~"PA=2" shade', f'~"{quote}" shade')
    op = compile(src, kernel(), anchors()).stanzas[0].utts[0].ops[3]
    assert (op.src, op.coarse) == ((src_ref, False) if src_ref else ("q1.L2", True))
    assert op.style == ("shade" if src_ref else "bar")


def test_rule4_quad_spans_the_matched_character_boxes(source, kernel, anchors):
    idx = anchors()
    op = compile(source(), kernel(), idx).stanzas[0].utts[0].ops[1]
    chars = idx.blocks[0].lines[0].chars[22:30]
    assert op.src == "q1.L1[22:30]" and "".join(c.c for c in chars) == "边长为2的正方形"
    (quad,) = op.quads
    assert all(0 <= v <= 1 for v in quad)
    # the box follows the tilt of the line and encloses every matched character box
    xs, ys = quad[0::2], quad[1::2]
    for ch in chars:
        assert min(xs) - 1e-4 <= min(ch.q[0::2]) and max(ch.q[0::2]) <= max(xs) + 1e-4
        assert min(ys) - 1e-4 <= min(ch.q[1::2]) and max(ch.q[1::2]) <= max(ys) + 1e-4
    assert quad[0] == pytest.approx(chars[0].q[0], abs=0.002) and quad[2] == pytest.approx(chars[-1].q[2], abs=0.002)
    line = idx.blocks[0].lines[0].quad  # top edge parallel to the line's top edge (in pixels)
    slope = lambda q: (q[3] - q[1]) * 900 / ((q[2] - q[0]) * 1600)  # noqa: E731
    assert slope(quad) == pytest.approx(slope(line), abs=1e-3)
    # neighbours are left out: the box ends before the next character begins
    after = idx.blocks[0].lines[0].chars[30]
    assert quad[2] < after.q[2]


def test_mark_without_quote_and_block_level_anchor(source, kernel, anchors, mutate):
    src, _ = mutate(source(), '@3 mark D1.q1.L2 ~"PA=2" shade', '@3 mark D1.q1.fig1 frame')
    src, _ = mutate(src, '@1 mark D1.q1.L4 ~"二面角B-PC-D" rule', '@1 mark D1.q1 ~"二面角B-PC-D" rule')
    idx = anchors()
    lesson = compile(src, kernel(), idx)
    fig = lesson.stanzas[0].utts[0].ops[3]
    assert (fig.style, fig.src, fig.coarse, fig.quads) == ("frame", "q1.fig1", False, [idx.blocks[1].quad])
    assert lesson.stanzas[0].utts[1].ops[0].src == "q1.L4[4:13]"  # searched line by line inside the block


# ---------------------------------------------------------------- rule 5: no CJK inside math

@pytest.mark.parametrize("old, new", [
    ("$\\angle BED$ 是二面角", "$\\angle BED 是角$ 是二面角"),  # jot
    ("@1 eq := \\cos\\angle BED", "@1 eq := \\cos 角 BED"),  # eq
    ("@2 meas F.BD = {=F.bd}", "@2 meas F.BD = {=F.bd}，约"),  # meas value
])
def test_rule5_cjk_inside_math(source, kernel, anchors, mutate, old, new):
    src, line = mutate(source(), old, new)
    found, text = errors(src, kernel(), anchors())
    assert found == [(line, 5)] and "公式里不能有中文" in text


def test_unbalanced_dollar_is_an_error(source, kernel, anchors, mutate):
    src, line = mutate(source(), "$\\angle BED$ 是二面角", "$\\angle BED 是二面角")
    found, _ = errors(src, kernel(), anchors())
    assert (line, None) in found


# ---------------------------------------------------------------- rule 6: asks are used, checks agree

def test_rule6_unreferenced_ask(source, kernel, anchors, mutate):
    src, line = mutate(source(), "  ask pc     = len(P,C)", "  ask pc     = len(P,C)\n  ask ad = len(A,D)")
    found, text = errors(src, kernel(), anchors())
    assert found == [(line + 1, 6)] and "ask ad 没有被引用" in text
    # a reference from another ask or from a check counts (p02: theta is only used by sin(theta))
    assert lint(source("p02"), kernel("p02"), anchors("p02")) == []


def test_rule6_check_disagrees_with_kernel(source, kernel, anchors, mutate):
    src, line = mutate(source(), "check phi == 2*pi/3", "check phi == pi/3")

    def disagree(data):
        data["checks"]["phi"] = {"name": "phi", "expected": "pi/3", "got": "2*pi/3", "ok": False}
    found, text = errors(src, kernel(patch=disagree), anchors())
    assert found == [(line, 6)] and "pi/3" in text and "2*pi/3" in text
    # after one repair round the caller compiles with strict_checks=False: the kernel value wins
    lesson = compile(src, kernel(patch=disagree), anchors(), strict_checks=False)
    assert len(lesson.warnings) == 1 and lesson.warnings[0].startswith(f"第{line}行 [规则6]")
    assert lesson.stanzas[3].utts[2].say.endswith("一百二十度。")


def test_all_violations_are_reported_together(source, kernel, anchors, mutate):
    src, l1 = mutate(source(), "@2 show F.BE F.E", "@2 show F.BE F.X")
    src, l2 = mutate(src, "而且 @3PA 等于 2。", "而且 @3PA 等于 3。")
    src, l5 = mutate(src, "@1 eq := \\cos\\angle BED", "@1 eq := \\cos 角 BED")
    found, _ = errors(src, kernel(), anchors())
    assert found == sorted([(l1, 1), (l2, 2), (l5, 5)])
