"""compile(.bs, KernelPort, AnchorIndex) -> unbaked Lesson; structure equals the golden lessons."""

import pytest

from boardscript import ScriptError, bake, compile, compile_detailed, lint, parse
from contracts import Lesson


def ops_of(lesson: Lesson, uid: str):
    utts = [u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts]
    return next(u for u in utts if u.id == uid).ops


def pop_quads(lesson: dict) -> list[list[float]]:
    """Take the quote quads out of a lesson dict (golden values are a reference, not normative)."""
    ops = [op for sec in [*lesson["stanzas"], *lesson["qas"]] for u in sec["utts"] for op in u["ops"]]
    return [q for op in ops if op["k"] == "mat.mark" for q in op.pop("quads")]


def assert_equals_golden(got: dict, want: dict) -> None:
    got_quads, want_quads = pop_quads(got), pop_quads(want)
    assert got == want
    assert len(got_quads) == len(want_quads)
    for a, b in zip(got_quads, want_quads):
        assert a == pytest.approx(b, abs=0.002)  # golden: corner boxes; here: box along the line


def test_compiled_and_baked_equals_golden(pid, source, kernel, anchors, golden):
    lesson = compile(source(pid), kernel(pid), anchors(pid))
    assert_equals_golden(bake(lesson).model_dump(mode="json"), golden(f"{pid}.lesson.json"))


def test_with_the_real_kernel(pid, source, anchors, golden):
    """Cross-package check through the KernelPort contract (boardscript itself never imports kernel)."""
    from kernel import Kernel

    lesson = compile(source(pid), Kernel(), anchors(pid))
    want = golden(f"{pid}.lesson.json")
    # any non-degenerate view is fine; v0.6: set before baking, the bake measures strokes in that view (§5.2)
    fig = lesson.figs["F"]
    camera = type(fig.camera).model_validate(want["figs"]["F"]["camera"])
    lesson = lesson.model_copy(update={"figs": {**lesson.figs, "F": fig.model_copy(update={"camera": camera})}})
    assert_equals_golden(bake(lesson).model_dump(mode="json"), want)


def test_unbaked_structure_matches_golden(pid, source, kernel, anchors, golden):
    """Everything except the timeline is already final after compile."""
    got = compile(source(pid), kernel(pid), anchors(pid)).model_dump(mode="json")
    want = golden(f"{pid}.lesson.json")
    for lesson in (got, want):
        for sec in [*lesson["stanzas"], *lesson["qas"]]:
            for utt in sec["utts"]:
                assert utt["audio"] is None and utt["timing"] == "interp"
                utt["dur"], utt["times"] = 0, []
                for op in utt["ops"]:
                    op["t"] = op["dur"] = 0
    assert_equals_golden(got, want)


def test_cue_offsets_of_arch_4_4(source, kernel, anchors):
    lesson = compile(source(), kernel(), anchors())
    utt = lesson.stanzas[2].utts[0]
    assert utt.id == "b3.u1"
    assert utt.say == "第二问求二面角 B-PC-D。棱是 PC，过 B 作 PC 的垂线，垂足记为 E，再连接 DE。"
    assert [(op.id, op.at, op.k) for op in utt.ops] == [
        ("b3.u1.1", 15, "fig.pulse"), ("b3.u1.2", 21, "fig.show"), ("b3.u1.3", 21, "fig.mark"), ("b3.u1.4", 41, "fig.show")]
    assert utt.say[15:17] == "棱是" and utt.say[21] == "过" and utt.say[41:] == "再连接 DE。"
    assert utt.ops[2].model_dump(include={"rel", "pts"}) == {"rel": "right", "pts": ["B", "E", "P"]}


def test_slots_expand_to_reading_in_say_and_latex_on_board(source, kernel, anchors):
    lesson = compile(source(), kernel(), anchors())
    b4 = lesson.stanzas[3]
    assert b4.utts[0].say == "在三角形 BED 里，BE 和 DE 都等于三分之二倍根号六，BD 等于二倍根号二。"
    assert [op.k for op in b4.utts[0].ops] == ["fig.pulse", "fig.meas", "fig.pulse", "fig.meas"]
    assert b4.utts[0].ops[1].tex == r"\dfrac{2 \sqrt{6}}{3}"
    assert b4.utts[0].say[b4.utts[0].ops[1].at:].startswith("三分之二倍根号六")  # the cue sits on the value
    assert [op.tex for op in b4.utts[1].ops] == [r"\cos\angle BED=\dfrac{BE^2+DE^2-BD^2}{2\cdot BE\cdot DE}", r"=- \dfrac{1}{2}"]
    assert b4.utts[2].say.endswith("的大小是一百二十度。")
    assert b4.utts[2].ops[0].runs[-1].model_dump() == {"t": "math", "s": r"120^\circ"}
    assert lesson.stanzas[1].utts[3].say.endswith("所以 BD 垂直于平面 PAC。")  # {?F.c1}, verbatim spacing


def test_jot_runs_value_slot_outside_math_and_spliced_proof(source, kernel, anchors, mutate):
    src, _ = mutate(source(), "@1 jot conclusion := 二面角", "@1 jot conclusion := 因为 {?F.c1}，所以是 {=F.phi:deg} 即 ${=F.phi:rad}$ # ")
    runs = [r.model_dump() for r in ops_of(compile(src, kernel(), anchors()), "b4.u3")[0].runs]
    assert runs[:5] == [
        {"t": "text", "s": "因为 "}, {"t": "math", "s": r"BD\perp"}, {"t": "text", "s": " 平面 "},
        {"t": "math", "s": "PAC"}, {"t": "text", "s": "，所以是 "}]
    assert runs[5:8] == [{"t": "math", "s": r"120^\circ"}, {"t": "text", "s": " 即 "}, {"t": "math", "s": r"\dfrac{2 \pi}{3}"}]


def test_angle_slot_without_format_reads_degrees_and_rad_keeps_radians(source, kernel, anchors, mutate):
    """An angle the kernel knows is said and written in degrees by default (「一百二十度」, not 「三分之二派」);
    ``:rad`` asks for the radian form, ``:deg`` is the default spelled out."""
    src, _ = mutate(source(), "B-PC-D @1的大小是{=F.phi:deg}。", "> 所以二面角 B-PC-D @1的大小是{=F.phi}，弧度是{=F.phi:rad}。")
    src, _ = mutate(src, "的大小为 ${=F.phi:deg}$", r"@1 jot conclusion := 二面角 $B\text{-}PC\text{-}D$ 的大小为 ${=F.phi}$ 即 ${=F.phi:rad}$")
    lesson = compile(src, kernel(), anchors())
    utt = lesson.stanzas[3].utts[2]
    assert utt.say.endswith("的大小是一百二十度，弧度是三分之二派。")
    runs = [r.model_dump() for r in utt.ops[0].runs]
    assert {"t": "math", "s": r"120^\circ"} in runs and runs[-1] == {"t": "math", "s": r"\dfrac{2 \pi}{3}"}


def test_qa_branches_are_compiled_into_lesson(pid, source, kernel, anchors):
    lesson = compile(source(pid), kernel(pid), anchors(pid))
    ids = [qa.id for qa in lesson.qas]
    assert ids[-2:] == ["_fallback", "_filler"] and len(ids) - 2 >= 4
    for qa in lesson.qas:
        assert bool(qa.triggers) != qa.id.startswith("_")
        assert [u.id for u in qa.utts] == [f"qa.{qa.id}.u{i}" for i in range(1, len(qa.utts) + 1)]
        assert all(u.say and "@" not in u.say and "{" not in u.say for u in qa.utts)


def test_p01_qa_ops(source, kernel, anchors):
    lesson = compile(source(), kernel(), anchors())
    q1 = lesson.qas[0].utts[0]
    assert q1.say.startswith("因为 BE 和 DE 分别在两个半平面里")
    assert [(op.at, op.k, op.ents) for op in q1.ops] == [(3, "fig.pulse", ["BE"]), (8, "fig.pulse", ["DE"])]
    q4 = lesson.qas[3]
    assert "PB 等于二倍根号二，PC 等于二倍根号三" in q4.utts[0].say
    assert q4.utts[1].ops[0].model_dump(include={"k", "ents", "tex"}) == {
        "k": "fig.meas", "ents": ["BE"], "tex": r"\dfrac{2 \sqrt{6}}{3}"}


def test_kernel_gets_the_parsed_scene_and_relation_calls(source, kernel, anchors, golden):
    stub = kernel("p02")
    compile(source("p02"), stub, anchors("p02"))
    assert [s.model_dump(mode="json") for s in stub.scenes] == [golden("p02.scene.json")]
    asked = [(r.fn, [a if isinstance(a, str) else (a.fn, a.args) for a in r.args]) for r in stub.asked]
    assert ("eq", [("len", ["A", "B"]), ("len", ["A", "C"])]) in asked  # mark F.eq(AB,AC)
    assert ("perp", ["MA", "MB"]) in asked  # mark F.rt(A,M,B): right angle at M
    assert ("coplanar", ["B", "C", "C1", "B1"]) in asked  # F.face(B,C,C1,B1)


def test_material_and_figure_come_from_index_and_kernel(source, kernel, anchors, golden):
    lesson = compile(source(), kernel(), anchors())
    assert lesson.materials["D1"].model_dump(mode="json") == golden("p01.lesson.json")["materials"]["D1"]
    assert lesson.figs["F"] == kernel().result.fig
    assert (lesson.v, lesson.id, lesson.title, lesson.column_w, lesson.warnings) == (1, "p01", "四棱锥二面角", 560, [])


def test_accepts_a_parsed_script_and_returns_details(source, kernel, anchors):
    out = compile_detailed(parse(source()), kernel(), anchors())
    assert out.results["F"].facts["phi"].deg.exact == "120" and out.diags == []
    assert lint(source(), kernel(), anchors()) == []


def test_without_anchors_material_actions_are_dropped_with_warnings(source, kernel):
    lesson = compile(source(), kernel())
    assert lesson.materials == {}
    assert [u.ops for u in lesson.stanzas[0].utts] == [[], []]
    assert len(lesson.warnings) == 5 and lesson.warnings[0].startswith("第25行") and "D1" in lesson.warnings[0]
    assert len(lesson.stanzas[1].utts[1].ops) == 2  # figure actions are untouched


def test_unsupported_lesson_has_no_figure(kernel):
    src = ("lesson px 只给了 PA=PB=PC\n!unsupported 模板表达不了这个立体\nstanza b1 讲解\n> 这道题我们不画图，直接讲思路。\n"
           "@0 jot remark := 先找外心\nqa _fallback\n> 我们先接着往下讲。\n")
    lesson = compile(src, kernel())
    assert lesson.figs == {} and "模板表达不了这个立体" in lesson.warnings[0]
    assert lesson.stanzas[0].utts[0].ops[0].k == "text"
    with pytest.raises(ScriptError) as e:
        compile(src.replace("@0 jot remark := 先找外心", "@0 show F.body"), kernel())
    assert e.value.lines == [5] and e.value.diags[0].rule == 1


def test_kernel_failure_is_one_diagnostic_at_the_kernel_line(source, anchors):
    class Broken:
        def evaluate(self, scene):
            err = ValueError("foot(B, PC): 点 E 无法确定")
            err.line = 9
            raise err

        def holds(self, scene, rel):
            return None

    with pytest.raises(ScriptError) as e:
        compile(source(), Broken(), anchors())
    assert e.value.lines == [9] and "无法确定" in str(e.value)  # no cascade of "unknown figure" errors


@pytest.mark.parametrize("old, new, line_delta, needle", [
    ("@1 pulse F.PA F.BD", "@1 view F spin=20", 0, "qa 分支里不能用 view"),
    ("qa _fallback", "qa _other", 0, "_fallback"),
    ("@1 pulse F.PA F.BD", "@1 pulse F.PA F.BD\n> 一\n> 二\n> 三", -2, "1–3 句"),
    ("@1 view F spin=20", "@1 view F zoom=2", 0, "yaw"),
    ("@1 pulse F.PA F.BD", "@1 pulse F.PA G.BD", 0, "同一张图"),
])
def test_structure_errors(source, kernel, anchors, mutate, old, new, line_delta, needle):
    src, line = mutate(source(), old, new)
    with pytest.raises(ScriptError) as e:
        compile(src, kernel(), anchors())
    assert needle in str(e.value)
    assert e.value.diags[0].line in (line + line_delta, 3)  # 3 = the lesson header (missing _fallback)


def test_lint_returns_syntax_and_rule_diagnostics_without_raising(source, kernel, anchors, mutate):
    assert [(d.line, d.rule) for d in lint("stanza b1 t\n> 讲稿 {oops}\n", kernel())] == [(2, None)]
    src, line = mutate(source(), "@2 show F.BE F.E", "@2 show F.BE F.X")
    src, warn_line = mutate(src, '~"PA=2" shade', '~"PA=9" shade')
    assert [(d.line, d.rule, d.severity) for d in lint(src, kernel(), anchors())] == [
        (warn_line, 4, "warning"), (line, 1, "error")]


def test_bom_crlf_and_tabs_are_tolerated(source, kernel, anchors):
    src = "\ufeff" + source().replace("\n", "\r\n").replace("  ask", "\task")
    assert compile(src, kernel(), anchors()) == compile(source(), kernel(), anchors())
