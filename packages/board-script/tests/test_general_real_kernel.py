"""WP5-D with the real kernel (WP5-B calc / line1d / diagram, WP5-C vet), when it is importable: the compiler's
claims are what the vet layer reads. Only states and kinds are asserted, not the kernel's wording."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, compile_detailed

kernel_mod = pytest.importorskip("kernel")

PROBLEM = "等差数列 {a_n} 中，a_1=2，公差 d=3。求 a_10 和前 10 项和 S_10；解不等式 x^2-3x-4<0。"
SRC = r"""lesson t1 等差数列
tier general
aim 求第十项和前十项和
fig W calc
  var n int > 0
  var x real
  func a(n) = 2 + 3*(n - 1)
  func f(x) = x^2 - 3*x - 4
  let a1 = 2
  let d = 3
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  ask s = solve(lt(x^2 - 3*x - 4, 0), x)
  check a10 == 29

fig N line1d
  from W.s
  span (-1, 4)

fig G plot2d
  func f(x) = x^2 - 3*x - 4

stanza b1 求第十项
brief 用通项公式求第十项
> 先写通项公式，@1 化简，@2 代入得到第十项是 {=W.a10}。
@1 eq #c1 := a_n=a_1+(n-1)d
@1 eq := =3n-1
@2 jot conclusion #k1 := 所以 $a_{10}=3\times 10-1=29$
> 注意 @1 这里是 n 减一。
@1 mark #c1 ~"(n-1)d" shade := 注意是 n 减一
stanza b2 求和
brief 求前十项和
> 前十项和是 {=W.s10}。@1 列表，@2 写和。
@1 tab #t := n | 1 | 2 | 3 / a_n | 2 | 5 | 8
@2 eq := S_{10}=\frac{10(a_1+a_{10})}{2}=155
@2 jot remark := 由 $a_{10}=29$ 得前十项和为 154
stanza b3 不等式
brief 解不等式
> 解集是 {=W.s}，@1 画在数轴上，@2 再画图。
@1 show N.axis N.set(s)
@2 show G.f
qa _fallback
> 这个问题我们课后再看。
"""


@pytest.fixture(scope="module")
def real():
    return kernel_mod.Kernel()


def test_a_general_lesson_with_the_real_vet_layer(real):
    out = compile_detailed(SRC, real, problem_text=PROBLEM)
    states = {tuple(c.parts): v.state for c, v in out.vet}
    assert states[("a_{3}=8",)] == "ok" and states[("a_1+(n-1)d =3n-1",)] == "ok"
    assert states[("(-1,4)",)] == "ok" and states[("x**2-3*x-4",)] == "ok"
    marks = [[(op.k, op.vet, op.vet_why) for op in u.ops] for st in out.lesson.stanzas for u in st.utts]
    assert marks[0] == [("math", "ok", None), ("math", "ok", None), ("text", "ok", None)]
    assert marks[2] == [("tab", "ok", None), ("math", "ok", None), ("text", "open", "text")]  # mixed_text: 154
    assert marks[3] == [("fig.show", "ok", None), ("fig.show", "ok", None)]


def test_the_real_vet_layer_rejects_a_wrong_step(real):
    with pytest.raises(ScriptError) as e:
        compile_detailed(SRC.replace("=3\\times 10-1=29$", "=3\\times 10-1=28$"), real, problem_text=PROBLEM)
    assert any("[核验]" in str(d) and d.line == 28 for d in e.value.diags)
    with pytest.raises(ScriptError) as e:
        compile_detailed(SRC.replace("| 5 | 8", "| 5 | 9"), real, problem_text=PROBLEM)
    assert any("[核验] 表格第2行第4格" in str(d) for d in e.value.diags)


def test_a_comma_list_of_relations_is_checked_one_by_one(real):
    """2026-12-13 (g02): 「$a_1=2,\\quad a_2=5$」 was one claim the vet layer could not read (open / parse); each relation
    is now its own claim, and a wrong one in the list is still caught."""
    src = SRC.replace("@2 eq := S_{10}=\\frac{10(a_1+a_{10})}{2}=155",
                      "@2 eq := S_{10}=\\frac{10(a_1+a_{10})}{2}=155\n@2 eq := a_1=2,\\quad a_2=5")
    out = compile_detailed(src, real, problem_text=PROBLEM)
    states = {tuple(c.parts): v.state for c, v in out.vet}
    assert states[("a_1=2",)] == "ok" and states[("a_2=5",)] == "ok"
    with pytest.raises(ScriptError) as e:
        compile_detailed(src.replace("a_2=5", "a_2=6"), real, problem_text=PROBLEM)
    assert any("[核验]" in str(d) and "a_2=6" in str(d) for d in e.value.diags)


def test_a_board_that_names_its_quantities_with_the_real_vet_layer(real):
    """2026-12-13 (g09): P_1 and N are the board's own names (the calc block asks only p); P = N × P_1 meets the
    probability ask, so the definitions and every use of them are ok. A wrong count makes that line bad."""
    problem = "抛一枚均匀的硬币5次，每次正面朝上的概率为1/2，求恰好出现3次正面朝上的概率。"
    src = r"""lesson t2 二项分布
tier general
aim 求恰好三次正面的概率
fig W calc
  ask p = choose(5, 3) * (1/2)^3 * (1/2)^2

stanza b1 求概率
brief 一种情形的概率乘选法数
> 一种情形的概率是 @1 二分之一的五次方，@2 选法数是 C 五取三，@3 所以概率是 {=W.p}。
@1 eq #c1 := P_1=\left(\frac{1}{2}\right)^3\left(\frac{1}{2}\right)^2=\frac{1}{32}
@2 eq #c2 := N=C_5^3=10
@3 eq #c3 := P=N\times P_1
qa _fallback
> 这个问题我们课后再看。
"""
    out = compile_detailed(src, real, problem_text=problem)
    assert [v.state for _, v in out.vet] == ["ok", "ok", "ok"]
    with pytest.raises(ScriptError) as e:
        compile_detailed(src.replace("C_5^3=10", "C_5^3=20"), real, problem_text=problem)
    assert any("[核验]" in str(d) for d in e.value.diags)


SUM_PROBLEM = "已知数列{a_n}的前n项和S_n=n^2+2n，求a_1、a_5和通项公式a_n。"
SUM_SRC = r"""lesson t3 由前n项和求通项
tier general
aim 由前 n 项和求通项
fig W calc
  var n int > 0
  func S(n) = n^2 + 2*n
  func a(n) = S(n) - S(n - 1)
  ask a1 = value(S, 1)
  ask an = simplify(a(n))
  check a1 == 3
  check an == 2*n + 1

stanza b1 求通项
brief 首项单独求，n≥2 时相减
> 首项就是 S 一，@1是 {=W.a1}。
@1 jot derive := $n=1$ 时 $a_1=S_1=1^2+2\times1=3$
> 再看 n 大于等于二，@1两式相减，得到 {=W.an}。
@1 jot derive := $n\ge2$ 时，$a_n=S_n-S_{n-1}=${=W.an}
> 写成一行，@1就是这样。
@1 jot derive := $a_n=S_n-S_{n-1}\ (n\geq2)$
qa _fallback
> 这个问题我们课后再看。
"""


def test_a_condition_with_the_real_vet_layer(real):
    """2026-12-13 (g03): the conditions 「$n=1$ 时」「$n\\ge2$ 时」「$(n\\geq2)$」 are not claims; the relations after them are
    checked for every n they allow, and the blocks are ok. A line false at the condition's value is bad."""
    out = compile_detailed(SUM_SRC, real, problem_text=SUM_PROBLEM)
    assert [(c.when, v.state) for c, v in out.vet] == [(["n=1"], "ok"), ([r"n\ge2"], "ok"), ([r"n\geq2"], "ok")]
    marks = [(op.k, op.vet) for st in out.lesson.stanzas for u in st.utts for op in u.ops]
    assert marks == [("text", "ok")] * 3
    with pytest.raises(ScriptError) as e:
        compile_detailed(SUM_SRC.replace(r"1^2+2\times1=3", r"1^2+2\times1=4"), real, problem_text=SUM_PROBLEM)
    assert any("[核验]" in str(d) for d in e.value.diags)
    bad = SUM_SRC.replace(r"$n\ge2$ 时，$a_n=S_n-S_{n-1}=${=W.an}", r"$n\ge2$ 时，$a_n=2n$")
    with pytest.raises(ScriptError) as e:
        compile_detailed(bad, real, problem_text=SUM_PROBLEM)
    assert any("[核验]" in str(d) and "n=2 时" in str(d) for d in e.value.diags)


TRI_PROBLEM = "已知sinα=3/5，且α为锐角，求sin2α的值。"
TRI_SRC = r"""lesson t4 直角三角形检验
tier general
aim 用直角三角形检验
fig W calc
  let sina = 3/5
  ask cosa = sqrt(1 - sina^2)
  ask sin2a = 2*sina*cosa
  check sin2a == 24/25

fig T diagram
  pt A (0, 0)
  pt B (4, 0)
  pt C (4, 3)
  line ab (0, 0) (4, 0)
  line bc (4, 0) (4, 3)
  line ca (4, 3) (0, 0)
  label "5" at (1.8, 1.9)
  label "3" at (4.3, 1.5)

stanza b1 检验
brief 对边 3、斜边 5
> 画一个直角三角形，@1对边是三，斜边是五。
@1 show T.ca
> 由勾股定理，@1邻边是四。
@1 eq := AB=\sqrt{5^2-3^2}=\sqrt{16}=4
> 所以 cos α 是邻边比斜边，@1等于{=W.cosa}。
@1 eq := \cos\alpha=\dfrac{AB}{AC}=\dfrac{4}{5}
> 再代进二倍角公式，@1得到{=W.sin2a}。
@1 eq := \sin2\alpha=2\times\dfrac{BC}{AC}\times\dfrac{AB}{AC}=\dfrac{24}{25}
qa _fallback
> 这个问题我们课后再看。
"""


def test_segment_names_with_the_real_vet_layer(real):
    """2026-12-13 (g11): AB, AC, BC of the board's own right triangle are segments, not products; the diagram writes AC
    and BC, the board computes AB, and cos α = AB/AC meets the problem: all ok. A wrong ratio stays open (AB is still
    confirmed by the sin 2α line)."""
    out = compile_detailed(TRI_SRC, real, problem_text=TRI_PROBLEM)
    assert [v.state for _, v in out.vet] == ["ok", "ok", "ok"]
    wrong = compile_detailed(TRI_SRC.replace(r"\dfrac{AB}{AC}=\dfrac{4}{5}", r"\dfrac{BC}{AC}=\dfrac{3}{5}")
                             .replace("等于{=W.cosa}", "等于五分之三"), real, problem_text=TRI_PROBLEM)
    assert [v.state for _, v in wrong.vet] == ["ok", "open", "ok"]
