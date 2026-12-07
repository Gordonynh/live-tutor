# WP1 交接：几何 / 数值内核

2026-12-07，已完成。目录 `services/kernel/**`，只依赖 `contracts`、`sympy`、`lark`、`numpy`（`kernel-serve` 只用标准库）。没有新增依赖，没有动根目录清单。

## 1 用法

```python
from kernel import Kernel, KernelError, KernelTimeout, evaluate, holds

k = Kernel(op_timeout_s=2.0)          # 满足 contracts.KernelPort；按 Scene 内容缓存（16 条）
result = k.evaluate(scene)            # contracts.Scene 或它的 dict → contracts.KernelResult
ok = k.holds(scene, Call(fn="perp", args=["DE", "PC"]))   # True / False / None（无法判定）
evaluate(scene); holds(scene, rel)    # 模块级快捷方式，共用一个默认 Kernel
```

- 输入不合法抛 `KernelError`，带 `.line`（1 起的源行号）和 `.msg`，`str(e)` 形如 `line 9: unknown point Q`。`KernelTimeout` 是它的子类。`seg` 没有自己的行号，报在 `solid` 那一行。
- `scripts/py kernel-serve [--port 7861]`：调试用 HTTP。`GET /health`，`POST /evaluate`（Scene JSON → KernelResult JSON），`POST /holds`（`{scene, rel}` → `{holds}`）；出错返回 422 `{error, line}`。
- 验收：`scripts/py pytest services/kernel -q`（等价于 `UV_PROJECT_ENVIRONMENT=$HOME/.venvs/live-tutor-main uv run --no-sync --package kernel pytest services/kernel -q`）。

## 2 模块

| 文件 | 内容 |
|---|---|
| `engine.py` | `Kernel`、`Solved`：参数 → 模板 → `let` → `seg` → `ask` → `prove` → `check` → 相机 |
| `templates.py` | `pyramid / prism / cuboid / cube`，底面 `square / rect / rtri / regtri`，给出精确顶点和外法向朝外的面表 |
| `geom.py` | SymPy 精确向量运算：规范化 `canon`、三值判零 `zero3`、构造子、度量 |
| `exprs.py` | 标量式的白名单文法（Lark），不经过 `eval / sympify / parse_expr` |
| `reader_zh.py` | 中文读法、LaTeX、角度制、断言的读法与板书 |
| `camera.py` | 投影公式（与 WP0 §4 一致）和候选视角打分 |
| `guard.py` | 每算子超时 |
| `serve.py` | `kernel-serve` |

## 3 支持的写法

**模板**（坐标约定同 WP0 §6：底面第一个点在原点，第二个点在 +x，底面在 z=0 且从上往下看逆时针）

```
solid pyramid apex=P base=<底面> over=<底面顶点>|center height=<式>     # center = 底面顶点的重心
solid prism   base=<底面> top=A1,B1,C1 height=<式>                    # 直棱柱
solid cuboid  base=rect(…)|square(…) top=A1,B1,C1,D1 height=<式>
solid cube    base=square(…) top=A1,B1,C1,D1                          # 高 = 边长
square(A,B,C,D; side=s)    rect(A,B,C,D; AB=w, AD=h)（也认 CD、BC）
rtri(A,B,C; right=A, AB=p, AC=q)（三边任给两条，含「一条直角边 + 斜边」）    regtri(A,B,C; side=s)
```

面表：底面 `[v0, vn-1, …, v1]`，棱锥侧面 `[顶点, vi, vi+1]`，棱柱顶面按 `top` 顺序、侧面 `[vi, vi+1, ti+1, ti]`，与样例一致。`convex` 恒为 `true`。

**参数**：`param a > 0`（也认 `>= 0`、`< 0`、`> 1`、`> 0, < 2`、无条件）。`Scene.params` 先于 `solid` 处理，所以模板里可以直接用。`KernelResult.params` 是画图用的数值实例（`> 0` 取 2；有上下界取中点），`fig.pts` 和各 `float` 都在这个实例上取值；`pts_exact`、`exact`、`latex`、`spoken` 保持符号形式（`sqrt(3)*a`、「根号三 a」）。

**构造子**：`mid(X,Y)`、`foot(X, YZ)`、`foot(X, plane(…))`、`meet(XY, ZW)`（先验共面，平行或异面报错）、`meet(XY, plane(…))`、`divide(X,Y, t)`（AX = t·AB）。点的位置上可以嵌套构造子：`len(A, mid(B,C))`。

**度量**（`Fact.kind`）

| 写法 | kind | 说明 |
|---|---|---|
| `len(X,Y)`、`len(XY)` | length | |
| `dist(X, plane(…))`、`dist(X, YZ)`、`dist(XY, ZW)`、`dist(X,Y)` | length | 点面、点线、异面直线、两点 |
| `ang(X,V,Y)` | angle | 顶点在中间，[0, π] |
| `dihedral(X, AB, Y)`、`dihedral(X, A, B, Y)` | angle | 半平面法：X、Y 向棱作垂线后的夹角，[0, π]，钝角就是钝角 |
| `line_plane(XY, plane(…))` | angle | [0, π/2]，以 `asin` 形式给出 |
| `line_line(XY, ZW)` | angle | 异面直线所成角，[0, π/2] |
| `area(face(…))`、`area(A,B,C,…)` | area | 平面多边形，按给定顺序 |
| `volume(body)`、`volume(A,B,C,D)` | volume | 整个立体（由面表算）；四面体 |
| `cos / sin / tan(<角的名字或度量>)` | scalar | `tan` 在直角处报错 |

角的主形式是弧度，能化成 π 的有理倍数就化（`2*pi/3`），否则留 `acos(…)` / `asin(…)`。`deg`：整数或两位以内小数给精确值（`120^\circ`、「一百二十度」、`22.5^\circ`），其余常数角四舍五入到一位小数（`\approx 54.7^\circ`、「约五十四点七度」）；**含参数的角没有度数读法**，`deg.latex / spoken` 沿用弧度形式，只有 `deg.exact / float` 是角度制。

**断言**（`prove` 与 `holds` 共用）：`perp`、`parallel`（别名 `par`）各支持 线–线、线–面、面–面；`coplanar(A,B,C,D…)`（也可写线名）；`collinear(…)`；`eq(x, y)`（别名 `equal`），两边可以是线段名（取长度）、度量、`ask` 名或标量式，如 `eq(BE, DE)`、`eq(len(A,B), len(C,D))`、`eq(ang(B,E,D), 2*pi/3)`、`eq(BE^2 + DE^2, 16/3)`。`holds` 另外接受标注用的 `rt(X,V,Y)`（V 处是直角）和 `ang(X,V,Y)`（三点不重合即成立）。WP2 现在发来的四种（`perp("VX","VY")`、`parallel`、`eq(len,len)`、`coplanar`）都已用真编译器跑通。
平行的含义是「平行且不重合」：`parallel(AB, BA)`、线在面内、同一个平面都判 `False`。

**标量式**（`check`、`eq`、模板参数、`divide` 的比值）：整数与小数、`+ - * /`、`^` 或 `**`（指数须是绝对值不超过 12 的常数）、括号、`pi` / `π`、`√x`、后缀 `°`（`120°` = 2π/3）、函数 `sqrt sin cos tan asin acos atan abs`、参数名、前面的 `ask` 名、线段名（取长度）。**不支持隐式乘法**（`2a`、`2√6` 要写成 `2*a`、`2*√6`）。其余一律报错。

## 4 三值结论与超时

- `proved`：符号上恒为零。`refuted`：常数情形精确判非零；含参数时在数值实例上明显非零（即「对一般的参数不成立」，例如 `eq(AB, AD)` 在 `rect(…; AB=a, AD=b)` 里是 `refuted`）。`unknown`：数值上处处为零但符号化简证不出来。浮点从不用来证明。
- 同一个角的两种反三角写法（`acos(…)` 对 `atan(…)`）化简常常证不出相等；内核在数值相等的前提下再比较余弦，相同即判相等。
- 每条语句（`solid`、每个 `let / ask / prove / check`、每次 `holds`）在工作线程里跑，默认 2 秒（`Kernel(op_timeout_s=…)`，`None` 关闭）。超时后以「快速模式」重试一次：不做符号化简，断言只做数值反驳（结果只会是 `refuted` 或 `unknown`），度量保留未化简的精确式；降级记入 `warnings`。再超时抛 `KernelTimeout`（带行号）。任何线程里都可用（不依赖 `signal`）。
- `check`：相等 `ok=true`；不相等 `ok=false`，以内核值为准并写一条 warning；只能数值确认时 `ok=true` 并写 warning。`expected / got` 是 SymPy 的 `str()`。

## 5 与样例的关系

`p01`、`p02` 的输出与 `fixtures/golden/p0x.kernel.json` 逐字段相等（`pts_exact`、`params`、`facts`、`proofs`、`checks`、`warnings`、`fig.pts / faces / segs`，连 `Fact.expr` 的空格写法也一致）。不同的只有：

- `elapsed_ms`：实测值（约 20 毫秒；进程里第一次求值约 90 毫秒）。
- `camera`：p01 选出 `{-12, 18}`，与样例相同；p02 选出 `{-58, 18}`（样例是手填的 `{-62, 20}`，同样让面 BCC1B1 朝向观察者）。

相机打分：候选 yaw −78…78（步长 2）× pitch {12, 15, 18, 21, 24, 28}。清晰度 = 投影后「不同点之间」和「点到它在三维里不在其上的线段」的最小距离 ÷ 包围盒对角线。得分 = min(清晰度, 0.09) + 0.02 ×（落在正面上的构造点所占比例）− 0.01 ×（离教科书视角 −24 / 18 的距离）。MVP-ARCH §4.4 的 −28 / 18 在 p01 上清晰度只有 0.017（O 压在 PB 上），不会被选中。

## 6 朗读器补充（WP0 §6 表格之外）

- 分数先读分母；和式有公分母时整体读：`(1+√5)/2` →「二分之一加根号五」，LaTeX `\dfrac{1 + \sqrt{5}}{2}`。
- 字母：`√3·a` →「根号三 a」，`a³` →「a 的立方」，`a/2` →「二分之 a」，`√(a²+4)` →「根号下 a 的平方加四」；相邻字母之间留空格（「三 a h」）。
- 断言：`平面 PAB 垂直于平面 PCD` / `平面 $PAB\perp$ 平面 $PCD$`；`MN 平行于平面 PAB` / `$MN\parallel$ 平面 $PAB$`；`AB 等于 AC` / `$AB=AC$`；`A、B、C1、D1 四点共面` / `$A$，$B$，$C_1$，$D_1$ 四点共面`。`$…$` 里没有中文。`eq` 的标量一侧读它的值（`A1B 等于二倍根号二`）。断言被否定时读法照样给出，由编译器决定是否报错。
- 没有读法规则的值（极少见）：`spoken` 退为「约 x 点 xx」并写 warning，不抛错。

## 7 已知不足

- 模板只有四种；`over` 只接受底面顶点或 `center`。只给 PA=PB=PC 之类约束的题仍需 `!unsupported`（MVP-ARCH §8）。
- 含参数的长式子读出来有歧义（「a 的平方加四分之二」），演示题不涉及。
- 超时靠向工作线程注入异常，只在字节码边界生效；SymPy 是纯 Python，够用。
- 相机只看点线是否重叠和构造点是否在正面，不考虑标注文字的遮挡。

## 8 测试

`scripts/py pytest services/kernel -q`：156 通过，约 6 秒（其中约 3 秒是故意触发的超时）。覆盖：与两份样例逐字段比对；p01 φ = 2π/3、cos = −1/2、BE = 2√6/3，p02 sin = √6/3；带参数 `a` 的正方体和带参数 `h` 的棱锥保持精确；四种模板与四种底面；全部构造子、度量（含钝二面角）、断言的 proved / refuted / unknown；`check` 不一致；36 种错误输入都带行号；朗读表；相机；超时与数值回退；白名单文法拒绝注入；单题 < 1 秒（实测每题约 20 毫秒，进程里第一次约 90 毫秒，不含 import SymPy 的约 1 秒；`holds` 命中缓存后约 0.3 毫秒）；`kernel-serve` 回环。
