# 实时讲题导师 v0.2 架构：函数图像与化学方程式

日期：2026-12-07。基线是 v0.1（`docs/MVP-ARCH.md`，§9 与 §11 仍然有效）。本文只写 v0.2 新增和改动的部分；没提到的一律照 v0.1。分工和验收命令在 [`docs/handoff/V02-DESIGN.md`](handoff/V02-DESIGN.md)；联调后的结果、对规格的补充和实测数字在 [`docs/handoff/V02.md`](handoff/V02.md)，两者有出入时以后者为准。评审之后改掉的规格（规则 2、单调区间合并、化合价范围、配法不唯一、画不出的线桥、相邻公式段、问答匹配）已经写回本文相应的小节，来龙去脉在 [`docs/handoff/FIX2.md`](handoff/FIX2.md)。

v0.2 仍然**不接大模型、不下载模型**：两节新课（p03 函数单调性与最值、p04 氧化还原配平）是手写脚本，走完整的 解析 → 内核 → 编译 → 配音 → 烘焙 → 播放 流水线。

## 0 决定

1. **图有了「种类」。** `fig <名> <种类>`，种类取 `solid3d`（v0.1）、`plot2d`（函数图像）、`chem`（一条反应方程式）。一种图一套模型层语句、一个内核模块、一个渲染器；呈现层动词和显示列表的动作是共用的。
2. **内核的输出形状不变。** 每种图都交出 `KernelResult { fig, facts, proofs, checks }`。新东西（导函数、区间、化合价、系数、物质名称）全是 `Fact`，都有 `exact / latex / spoken`，所以槽位 `{=G.x}`、`{?G.c}` 和六条编译规则原样适用。
3. **只新增一个动作 `fig.grid`**（揭示内核生成的表格的若干格）。曲线、点、切线、化合价、系数、线桥都是「图中实体」，用 v0.1 的 `fig.show` / `fig.pulse` 揭示，实体字符串按图的种类解释。
4. **客户端仍然不做数学，也不做化学。** 曲线是内核采样好的折线，窗口、刻度、单调区间、切线斜率由内核给；方程式的每一段、化合价、系数、线桥的起止原子和标注文字由内核给。客户端只做坐标映射和排版。
5. **化学式用 mhchem 记法。** 内核输出 `\ce{…}`，客户端打开 MathJax 自带的 mhchem 扩展（`@mathjax/src` 里已有，依赖 `mhchemparser` 4.2.1，Apache-2.0，随 MathJax 已装；**不新增依赖**）。
6. **数字照旧只能来自槽位。** 规则 2 不放松：`func`、`span`、`rxn` 行里的数要在题目原文里；讲稿和 `jot` 里的系数、化合价、区间端点、函数值全部写槽位。
7. 名字都过了 `scripts/check-names.py`。注意名表里有一个表示「正负」的英文词及其变形，连注释里都不能用；导数正负表在本项目叫 **trend 表**，单调方向叫 `dir`。

## 1 两道题

| | p03 `fixtures/problems/p03_function.md` | p04 `fixtures/problems/p04_chem_balance.md` |
|---|---|---|
| 题目 | f(x)=x³−3x+1，求单调区间；求 [−2,2] 上的最值 | 配平 KMnO₄+HCl(浓)→KCl+MnCl₂+Cl₂↑+H₂O，画双线桥 |
| 脚本 | `fixtures/scripts/p03.bs`：5 段 21 句，13 条问答 | `fixtures/scripts/p04.bs`：5 段 25 句，19 条问答 |
| 材料 | `fixtures/golden/d3.png` + `d3.index.json` | `d4.png` + `d4.index.json` |
| 图 | `G`（plot2d）：坐标轴、曲线分三段画、极值点 A B、端点 C D、单调区间色带、水平切线、[−2,2] 标记、trend 表 | `R`（chem）：骨架 → 化合价 → 系数逐个出现 → 等号 → 双线桥；问答里有单线桥 |
| 答案 | 增 (−∞,−1)、(1,+∞)，减 (−1,1)；最大 3（x=−1 或 2），最小 −1（x=−2 或 1） | 2、16、2、2、5、8；转移 10e⁻ |

材料图由 `fixtures/tools/make_materials_v02.py` 画出（指数和下标按印刷体排），索引由**真实的 ingest**（RapidOCR）生成。OCR 把指数和下标读成了 Unicode 上下标：`x³`、`KMnO₄`；引文匹配先做 NFKC，所以脚本里写 `~"f(x)=x³-3x+1"` 或 `~"KMnO₄+HCl(浓)"` 都能精确命中，规则 2 的数字白名单也是 NFKC 之后取的（p03：1、2、3；p04：2、4）。

## 2 板演脚本的扩展

### 2.0 共同部分

```
fig <名> <种类>            # 种类 ∈ solid3d | plot2d | chem；boardscript.FIG_KINDS 列出已实现的
  <该种类的模型层语句>
```

- 每种图允许的语句头：`solid3d`：solid param let seg ask prove check；`plot2d`：func span let ask prove check；`chem`：rxn ask prove check。写错种类的语句（在 `plot2d` 里写 `solid`）是语法错误，报在那一行。一行坏语句只报一条，不连带报「缺少 func」。
- **`plot2d` 和 `chem` 的语句按源文件顺序求值**（契约里每条都带 `line`）：`let A = at(f, x1)` 可以用前面的 `ask x1`。规则 1 的「先定义后使用」也按行号查。
- `ask` / `prove` / `check` 的写法不变：`ask <小写开头的名> = <度量>(…)`，`prove <名> = <谓词>(…)`，`check <ask 名> == <标量式>`。参数的叶子仍是原样字符串；标量式写回时去空白、`^` 写成 `**`（`lo^3` → `lo**3`，`nHCl - clox` → `nHCl-clox`）。
- 行尾注释 ` # …` 照旧。

### 2.1 plot2d 的模型层

```
fig G plot2d
  func f(x) = x^3 - 3*x + 1        # 函数：名字是一个小写字母加可选数字，自变量固定为 x
  let g = deriv(f)                 # 导函数（也是函数，可以画、可以再求导）
  span [-2, 2]                     # 题目限定的区间；[ ] 闭、( ) 开。之后 lo、hi、span 可用
  let A = at(f, x1)                # 曲线上的点；第二个参数是标量式（数、lo、hi、前面的标量 ask）
  ask …   prove …   check …
```

文法（加进 `grammar.lark`）：

```
m_func:   ID "(" ID ")" "=" expr          // func f(x) = <式>
m_span:   LBR expr "," expr RBR           // span [-2, 2]
LBR: "[" | "("        RBR: "]" | ")"
```

- 函数体是标量式，允许的函数：`sqrt exp ln sin cos tan abs`，常数 `pi`、`e`，变量只有 `x`；**不支持隐式乘法**（写 `3*x`）。内核用自己的白名单文法解析，任何东西都不 `eval`。
- `let`：名字小写 → 函数，右边只能是 `deriv(<函数>)`；名字是点名（大写字母加可选数字）→ 点，右边只能是 `at(<函数>, <标量式>)`。
- 保留名：`x`、`lo`、`hi`、`span`、`pi`、`e`。函数名、`ask` 名、`prove` 名互不重复。
- `Scene`：`PlotScene { name, kind:"plot2d", funcs[FuncDecl], span, lets[LetDecl], asks, proves, checks }`。`func` 和函数型 `let` 都进 `funcs`（`expr` 分别是标量式字符串和 `Call{fn:"deriv"}`），点型 `let` 进 `lets`。样例：`fixtures/golden/p03.scene.json`。

**度量**（`ask`）

| 写法 | `Fact.kind` | 含义 |
|---|---|---|
| `expr(f)` | expr | 函数的展开式 |
| `factored(f)` | expr | 因式分解后的式子 |
| `root(f, i)` | scalar | f 的第 i 个实零点（从小到大，i 从 1 起）；实零点不是有限个、或没有第 i 个 → 报错 |
| `value(f, <标量式>)` | scalar | 函数值 |
| `val(<标量式>)` | scalar | 算术：`val(lo)`、`val(lo^3)`、`val(-3*lo)` |
| `piece(f, i)` | interval | f 的第 i 个单调区间（按导数零点划分定义域，从左到右） |
| `incr(f)` / `decr(f)` | interval | 全部增 / 减区间（逐个列出，**不用并集号**） |
| `interval(span)`、`interval(<区间 ask>)` | interval | 把一个区间取成事实 |
| `max(f, I)` / `min(f, I)` | scalar | 有界闭区间 I 上的最大 / 最小值；I 是 `span` 或区间 ask |
| `argmax(f, I)` / `argmin(f, I)` | points | 取到最值的全部 x |

**谓词**（`prove` 与 `holds`）：`pos(f, I)` / `neg(f, I)`（f 在区间 I 上恒正 / 恒负）、`rising(f, I)` / `falling(f, I)`（单调增 / 减）、`localmax(f, P)` / `localmin(f, P)`（点 P 是 f 的极大 / 极小值点）、`eq(a, b)`（两个标量）。

### 2.2 chem 的模型层

```
fig R chem
  rxn KMnO4 + HCl(浓) -> KCl + MnCl2 + Cl2 ^ + H2O     # 未配平的骨架，一张图一条
  ask …   prove …   check …
```

`rxn` 行不走 Lark，按下面的规则读（见 `fixtures/tools/build_golden_v02.py` 的 `parse_rxn`）：

- 箭头是两边带空白的 `->`、`=` 或 `<=>`；物质之间用两边带空白的 `+` 分开（所以 `Fe^3+` 里的 `+` 不会被当成分隔）。
- 一种物质 = 化学式 + 可选的 `(标注)` + 可选的 ` ^`（气体）或 ` v`（沉淀）。
  化学式：`([A-Z][a-z]?\d* | "(" | ")"\d* | "[" | "]"\d*)+` 加可选的电荷 `^n+` / `^n-`（n 省略为 1）：`KMnO4`、`Ca(OH)2`、`MnO4^-`、`Fe^3+`。
  标注：汉字（`浓`、`稀`）或 `aq s l g`。它和原子团括号不冲突：原子团里是大写开头的元素符号。
- 不写系数（系数由内核算）。同一种物质不能出现两次。
- **物质 id**（槽位和实体里用）：化学式去掉括号；电荷写成 `_np` / `_nm`（`MnO4^-` → `MnO4_m`，`Fe^3+` → `Fe_3p`）。p04 的六个 id 就是化学式本身。
- `Scene`：`ChemScene { name, kind:"chem", rxn{lhs[], rhs[], arrow, line}, asks, proves, checks }`，物质是 `SpeciesDecl { formula, tag, state }`。样例：`fixtures/golden/p04.scene.json`。

**度量**

| 写法 | `Fact.kind` | 含义（p04 的值） |
|---|---|---|
| `ox(El, 物质)` | oxstate | 元素在该物质里的化合价（`ox(Mn, KMnO4)` = +7） |
| `gain(El)` / `loss(El)` | count | 每个原子得 / 失的电子数（Mn 5，Cl 1）；元素没被还原 / 氧化 → 报错 |
| `gain(El, 物质)` / `loss(El, 物质)` | count | 每个该物质的化学式单位得 / 失的电子数（`loss(Cl, Cl2)` = 2） |
| `lcm(a, b)` | count | 最小公倍数，参数是前面的 count（10） |
| `coef(物质)` | count | 配平后的系数（最小正整数） |
| `transfer()` | count | 转移的电子总数（10） |
| `atoms(El, 物质)` | count | 系数 × 下标（`atoms(Cl, Cl2)` = 10） |
| `atoms(El, left)` / `atoms(El, right)` | count | 一侧的原子总数 |
| `val(<标量式>)` | count 或 scalar | 前面的 ask 之间的算术；结果是非负整数时 kind 为 count |
| `equation()` | equation | 配平后的整条方程式 |

另外，**每种物质和每种元素自动是一条事实**（不用 `ask`，规则 6 不管它们）：`{=R.KMnO4}` 念「高锰酸钾」、板书成 `\ce{KMnO4}`；`{=R.Mn}` 念「锰」。`ask` 名以小写开头，所以不会撞名。

**谓词**：`reduced(El)`、`oxidized(El)`、`oxidant(物质)`、`reductant(物质)`、`conserved()`（得失电子总数相等）、`balanced()`（各元素原子数与电荷守恒）、`eq(a, b)`。

### 2.3 呈现层

动词不变，多一个 `grid`；引用的括号里现在可以有数字：

```
ref_args: "(" ref_arg ("," ref_arg)* ")"
ref_arg:  ID | NUMBER
a_grid:   ref view_opt*                   // grid G.trend row=d col=1 to=3
```

| 动词 | solid3d | plot2d | chem |
|---|---|---|---|
| `show` / `pulse` | v0.1 的实体 | 下表 | 下表 |
| `mark F.rt(…)` 等关系标记 | ✓ | ✗ | ✗ |
| `meas … = 值` | 线段 | 只能是点（在点旁写值） | ✗ |
| `view F …` | ✓ | ✗ | ✗ |
| `grid G.<表> …` | ✗ | ✓ | ✗（没有表） |

打 ✗ 的写法是编译错误（不属于六条规则，`rule=None`），报在动作行。材料上的 `mark D1…`、`view D1…` 与图的种类无关，照旧。问答分支允许的动词：pulse / mark / show / jot / meas / **grid**。

**plot2d 的实体**（`show G.<实体>`，输出到 `ents` 时去掉空白）

| 实体 | 画什么 | 规则 1 的检查 |
|---|---|---|
| `axes` | 两条坐标轴、箭头、原点 O、刻度 | — |
| `f` | 函数 f 的整条曲线，从左往右画 | `f` 在 `fig.curves` 里 |
| `arc(f,i)` | 曲线落在第 i 个单调区间上的那一段 | 1 ≤ i ≤ `len(fig.pieces[f])` |
| `zone(f,i)` | 第 i 个单调区间的竖直色带（增、减两种颜色）加一个 ↗ / ↘ | 同上 |
| `A` | 点 A：圆点和名字 | `A` 在 `fig.pts` 里 |
| `drop(A)` | 从 A 到两条轴的虚线，轴上标出坐标 | 同上 |
| `tan(A)` | 过 A 的一小段切线 | `fig.pts[A].slope` 不是 null |
| `level(A)` | 过 A 的水平虚线，横贯窗口 | `A` 在 `fig.pts` 里 |
| `span` | x 轴上的区间：端点记号（闭实心、开空心）、加粗的一段、两条竖虚线 | `fig.span` 不是 null |

**chem 的实体**

| 实体 | 画什么 | 规则 1 的检查 |
|---|---|---|
| `eqn` | 骨架：每种物质的化学式、标注、↑↓、加号和箭头；没有系数 | — |
| `<物质 id>` | 那一种物质（`show` 时单独写出它，`pulse` 时闪它） | id 在 `fig.terms` 里 |
| `coef(<物质 id>)` | 它前面的系数（系数是 1 时什么也不画） | 同上 |
| `coefs` | 全部系数 | — |
| `eqsign` | 把箭头换成配平后的长等号 | — |
| `ox(El)` | 这种元素每一处上方的化合价 | 方程式里有这种元素 |
| `ox(El,<物质 id>)` | 只标这一种物质里的 | 该物质含这种元素 |
| `bridge(El)` | 这种元素的双线桥（箭头和「得到 2×5e⁻」之类的标注） | `fig.bridges` 里有这个 id |
| `wire` | 单线桥 | `fig.bridges` 里有 `wire` |

**`grid`**：`grid <图>.<表> [row=<行名>] [col=<n> [to=<m>]]`，一次揭示表里的一批格子，编译成 `fig.grid { fig, table, cells[[行, 列]…] }`：

- 行：写了 `row=` 就是那一行，否则是全部行。列：写了 `col=n` 就是第 n 列（`to=m` 则是 n 到 m），否则是全部列。列号从 1 起，第 0 列是行表头。
- `cells` = 选中的行 × 选中的列，**再加上每个选中行的表头格** `[行, 0]`，按（行、列）排序去重。先前的动作已经揭示过的格子可以重复列出。
- 行名不在表里、列号超出范围、表名不存在、`to` 没有 `col`：规则 1 的错误。
- trend 表的行名是 `x`、`d`、`f`。例：`grid G.trend row=x` → 第 0 行全部 6 格；`grid G.trend row=d col=1` → `[[1,0],[1,1]]`；`grid G.trend col=2` → `[[0,0],[0,2],[1,0],[1,2],[2,0],[2,2]]`。

**槽位**：`{=G.名}` 对任何 kind 的事实都一样：讲稿里取 `spoken`，板书里取 `latex`。`:deg` 仍然只用于角。`{?G.名}` 照旧（断言必须 proved）。p03 里的例子：

```
> @1{?G.s1}，@2所以函数在这一段单调递增。
@1 grid G.trend row=d col=1
@2 grid G.trend row=f col=1
```

编译成 `say = "在区间负无穷到负一上，f(x) 的导数大于零，所以函数在这一段单调递增。"`，两个 `fig.grid` 的 `at` 是 0 和 23。

### 2.4 六条规则在 v0.2 里

| 规则 | 变化 |
|---|---|
| 1 存在且类型相符 | 加上：图的种类与语句、动词相符；上面两张实体表；`grid` 的表、行、列；`chem` 里引用的元素和物质 id 必须在 `rxn` 里（编译器按 §2.2 的规则从 `rxn` 行算出 id 和元素）；`plot2d` 里引用的函数、点、ask、`lo` / `hi` / `span` 先定义后使用。参数个数和语义错误（`root(g, 3)` 没有第三个零点）交给内核，内核的 `KernelError.line` 就是诊断的行号 |
| 2 数字出处 | 不变，范围加上 `func`、`span`、`rxn` 行（都按整个数字比较；`rxn` 里就是下标和电荷数）。`ask` / `prove` / `check` 行和 `root(g, 1)` 之类的序号不查。`0` 在 `jot` 里不是例外：`jot` 里写 `f'(x)=0` 会被拦下，这类式子写进 `eq`。**`eq` 里槽位之外的数也查**（评审缺陷 5，错误级）：`0`、`1` 和名字的下标（`x_1`、`A_{1}`）放行，其余的数要在题目原文里，否则写槽位。**讲稿和 `jot` 文字里写成汉字的数**对照「题目原文 + 本课内核算出的所有值」，对不上给警告（不拦编译）：词里的数字（三角形、第二问、二氧化锰）和量词前的个位数（两个零点、分三步）不查；十以上的数、以及电子 / 原子 / 分子 / 离子的个数一律查 |
| 3 关系先验证 | `{?…}` 不变。新种类没有关系标记，所以编译器**不会**为它们调用 `kernel.holds` |
| 4 引文 | 不变 |
| 5 公式里没有中文 | 不变。`\ce{…}` 可以用；物质的标注（浓）不进公式，由图自己用板书字体写 |
| 6 `ask` 必须被用到 | 不变；被 `let` 引用也算（`at(f, x1)`）。自动生成的物质、元素事实不算 `ask` |

### 2.5 烘焙

`bake.py` 的改动只有三处，其余算法（WP0 §7）不变；`fixtures/tools/build_golden_v02.py` 用的就是这三条，编译并烘焙出来的 p03 / p04 要和样例逐数相等：

- `BOUNDS["fig.grid"] = (400, 1200)`。
- `fig.show` 的 `ents` 里只要有一个「慢实体」，区间就用 `(700, 1600)` 而不是 `(400, 900)`。慢实体由字符串判断，不看图的种类：`^(?:[a-z]\d*|arc\(.*\)|eqn|bridge\(.*\)|wire)$`（整条曲线、曲线的一段、方程式骨架、线桥）。
- `TEX_LAYOUT` 加上 `ce`（`\ce` 自己不画东西；`\ce{KMnO4}` 算 5 个字形）。

## 3 契约（`packages/contracts`）

都是加法，`CONTRACT_VERSION` 仍是 1，v0.1 的 scene / kernel / lesson 文件原样通过校验。

- **场景**：`Scene`（solid3d，类名不变）、`PlotScene`、`ChemScene`；联合 `AnyScene` 按 `kind` 区分。新模型：`FuncDecl`、`SpanDecl`、`RxnDecl`、`SpeciesDecl`。JSON Schema 多了 `any-scene.schema.json`。
- **图**：`Fig`（solid3d，类名不变）、`PlotFig`、`ChemFig`；联合 `AnyFig`。`Lesson.figs` 和 `KernelResult.fig` 的类型换成 `AnyFig`。
  - `PlotFig { kind, window{x0,x1,y0,y1}, xticks[], yticks[], curves{名:{tex, paths[[[x,y]…]…]}}, pts{名:{x,y,on,xtex,ytex,slope}}, pieces{函数名:[{x0,x1,dir,tex}]}, span{x0,x1,closed,tex}|null, tables{名:FigTable} }`；`pieces` 的 `x0` / `x1` 为 null 表示无界。
  - `FigTable { rows[{key, cells[[Run…]…]}] }`，`cells[0]` 是行表头，各行等长。
  - `ChemFig { kind, terms[{id, side, coef, parts[{s, el, ox}], tag, state}], arrow, bridges[{id, style, src, dst, above, label[Run]}] }`；`src` / `dst` 是 `[第几个 term, 第几个 part]`。
- **动作**：新增 `fig.grid { fig, table, cells[[行,列]] }`，共十种。`fig.mark`、`fig.view` 只用于 solid3d。
- **事实**：`Fact.kind` 增加 `expr interval points count oxstate species element equation`；`Fact.float` 可以是 null（kind 为 expr、interval、points、species、element、equation 时）。`KernelResult.pts_exact` 的值可以是两个数（plot2d）；chem 为空。
- **端口**：`KernelPort.evaluate(scene: AnyScene)`、`holds(scene: AnyScene, rel)`。
- TS 里多一个别名 `Pair = [number, number]`（曲线采样点、格子下标、线桥端点共用）。

## 4 内核

`Kernel.evaluate` / `holds` 按 `scene.kind` 分派（`engine._route`）：`solid3d` 留在 `engine.py`，`plot2d` → `kernel/func.py`，`chem` → `kernel/chem.py`。两个新模块各自实现

```python
def evaluate(scene, op_timeout_s=2.0) -> KernelResult      # scene 是 PlotScene / ChemScene
def holds(scene, rel: Call, op_timeout_s=2.0) -> bool | None
```

共同约定：输入有错抛 `KernelError(msg, line)`；精确运算；脚本文本不经过 `eval` / `sympify` / `parse_expr`；每条语句受 `op_timeout_s` 限时（`guard.call_with_timeout`）；`check` 不一致时 `ok=false`、以内核值为准并写一条 warning（同 v0.1）；`elapsed_ms` 填实测值。

### 4.1 `kernel/func.py`（plot2d）

**求值**：按行号依次处理 `funcs`、`span`、`lets`、`asks`、`proves`，最后 `checks`，再造图。函数体用白名单文法解析成 SymPy 表达式并 `expand`；`deriv` 是 `sp.diff` 后 `expand`。v0.2 的验收范围是多项式；有理式、指数、对数能算就算，零点或单调区间求不出来（`solveset` 给不出有限集）就报 `KernelError`，不猜。

**单调区间划分**：定义域被导数的实零点切开，每一段取一个内点看导数的正负，得到 `up` / `down` / `flat`。`incr` / `decr` 是所有同方向的段；相邻两段方向相同、中间只隔一个函数有定义的驻点时并成一段（x³ 的增区间是 (−∞,+∞)，1/x 的减区间仍是两段）。`piece()`、导数正负表、`arc`、`zone` 仍按零点切开的原样。

**事实的写法**（p03 的值见 `fixtures/golden/p03.kernel.json`，那里的每个字符串都是规范）

| kind | `exact` | `latex` | `spoken` |
|---|---|---|---|
| expr | `str(式)`：`3*x**2 - 3` | `sp.latex(式)`：`3 x^{2} - 3`；`factored` 是 `sp.latex(sp.factor(式))`：`3 \left(x - 1\right) \left(x + 1\right)` | `reader_zh.spoken`：「三 x 的平方减三」「x 的立方减三 x 加一」；因式分解式照现有朗读器读：「三乘括号 x 加一括号完括号 x 减一括号完」 |
| scalar | 同 v0.1 | 同 v0.1 | 同 v0.1（「负一」） |
| interval（一个） | `Interval.open(-oo, -1)`、`Interval(-2, 2)` | `(-\infty,-1)`、`[-2,2]`、`(1,+\infty)`：括号按开闭，端点用标量的 latex，无穷写 `-\infty` / `+\infty`，逗号后不留空 | 「负无穷到负一」「负二到二」「一到正无穷」；开闭不念 |
| interval（多个） | `Union(Interval.open(-oo, -1), Interval.open(1, oo))` | 用 `,\ ` 连接：`(-\infty,-1),\ (1,+\infty)` | 用「，和」连接：「负无穷到负一，和一到正无穷」 |
| points | `{-1, 2}` | `-1,\ 2` | 两个用「或」：「负一或二」；三个以上前面用顿号 |

expr、interval、points 的 `float` 是 null。

**断言的读法**（函数的叫法：`func f` → 板书 `f(x)`、口头「f(x)」；`let g = deriv(f)` → `f'(x)`、「f(x) 的导数」）

| 谓词 | `spoken` | `board` |
|---|---|---|
| `pos(g, i1)` | 在区间负无穷到负一上，f(x) 的导数大于零 | `在 $(-\infty,-1)$ 上，$f'(x)>0$` |
| `neg(g, i2)` | 在区间负一到一上，f(x) 的导数小于零 | `在 $(-1,1)$ 上，$f'(x)<0$` |
| `rising(f, i1)` / `falling` | f(x) 在区间负无穷到负一上单调递增 / 递减 | `$f(x)$ 在 $(-\infty,-1)$ 上单调递增` |
| `localmax(f, A)` / `localmin` | f(x) 在 x 等于负一处取得极大值 / 极小值 | `$f(x)$ 在 $x=-1$ 处取得极大值` |
| `eq(a, b)` | 「<a 的读法>等于<b 的读法>」 | `$<a 的 latex>=<b 的 latex>$` |

拉丁字母和汉字之间留一个空格（同 v0.1）。判定是三值的：符号上证得出 → proved；找到反例 → refuted；都不行 → unknown。

**图**

- `pts`：每个点型 `let`：`x`、`y`（浮点）、`on`（所在函数）、`xtex` / `ytex`（精确坐标的 latex）、`slope`（该点导数的浮点值）。`pts_exact` 是 `[str(x), str(y)]`。
- `pieces`：**每个函数**（含导函数）一份划分；`span`：照抄声明；`curves`：每个函数一条，`tex` 是它的板书叫法。
- `tables["trend"]`：**第一个 `func`** 的导数正负与单调性表，三行 `x`、`d`、`f`，列是区间和导数零点交替。表头格依次是 `$x$`、导函数的叫法（脚本里有 `deriv(该函数)` 的 `let` 就用它的叫法，否则 `f'(x)`）、`$f(x)$`。区间列：区间的 tex、`+` / `-`、`\nearrow` / `\searrow`（`flat` 时 `0`、`\rightarrow`）。零点列：零点的 latex、`0`、文字 run「极大值 」或「极小值 」加上函数值的公式 run；不是极值点时只有文字「无极值」。p03 的整张表见样例。
- **窗口、刻度、采样点不逐数规范**（像 v0.1 的相机），但要满足这些性质（`services/kernel/tests/test_func_golden.py` 在查）：
  - 窗口盖住所有命名点、`span` 两端和原点方向的 0，每边留出至少 8% 的余量，总宽不超过内容范围的 2.2 倍。样例的算法：取所有命名点、`span` 端点、各 `func` 的导数零点和 0 的最小最大值，两边各放宽 15%，四舍五入到两位小数（p03：x ∈ [−2.6, 2.6]，y ∈ [−1.6, 3.6]）。
  - 刻度是窗口内的整数（不含 0），窗口超过 12 个单位时放大步长；`tex` 是数的 latex。
  - 每条曲线是若干条折线（每个连续分支一条），x 严格递增，全部落在窗口内；曲线从上下边界穿出的地方要有一个正好落在边界上的点；相邻采样点的 x 间距不超过窗口宽度的 1/40；**所有命名点、单调区间的分界点、`span` 两端都是采样点**（运行时按 x 范围截取 `arc`，靠这一条保证端点对得上）；坐标保留四位小数。

### 4.2 `kernel/chem.py`（chem）

**化学式**：按 §2.2 的文法解析成「显示段」和「各元素原子数」。显示段就是 `ChemPart`：元素连同下标一段（`Mn`、`O4`），括号各一段（`(`、`)2`），电荷一段（`^2-`）；`s` 是这一段的 mhchem 源文，`el` 是元素符号（非元素段为 null）。

**化合价**（规则表，按顺序；结果是有理数）

1. 只含一种元素：化合价 = 电荷 ÷ 原子数（单质为 0，`Fe^3+` 为 +3）。
2. 固定值：碱金属 +1，碱土金属 +2，Al +3，F −1；H +1（只和金属结合时 −1）；O −2（过氧化物 −1：只含 H、碱金属、碱土金属和 O，且按 O −1 正好电中性；含 F 时不预设）。
3. 还有不止一个未定元素、且不含氧：卤素 Cl / Br / I 取 −1，S 取 −2。
4. 还有不止一个未定元素：拆出常见原子团按其内部规则定（至少要有 NO₃⁻、SO₄²⁻、CO₃²⁻、OH⁻、NH₄⁺、PO₄³⁻、ClO₃⁻、MnO₄⁻、Cr₂O₇²⁻）。
5. 剩下恰好一个未定元素：按「代数和等于电荷」解出。还剩两个以上 → `KernelError`。
6. 每个算出的化合价都对照该元素所在族的范围，超出就 `KernelError`（ZnO₂、HNO₄ 被拒绝）。过氧键让金属超出范围时改让氧取平均值：CrO₅ 的 Cr 是 +6、O 是 −6/5，H₂SO₅ 的 S 是 +6。和氢结合的硅按中学的约定：SiH₄ 里 Si +4、H −1。

`ChemPart.ox` 是化合价的 latex：`+7`、`-1`、`0`、`+\dfrac{8}{3}`（正数带加号）。模块另外公开 `oxidation_tex(formula) -> {元素: latex}`（测试直接用它）。

**配平**：组成矩阵每种元素一行、电荷一行，左边为正右边为负，求零空间。恰好一维 → 化成最小正整数；零维（配不平）→ `KernelError`，行号是 `rxn` 行。多于一维时再加得失电子的记账行：两边都出现的价态，原子数守恒；只在一边出现的价态按顺序两两配对。这样定下唯一配法就用它，并把所做的假设写进 warnings（KMnO₄ + H₂S + H₂SO₄、KMnO₄ + H₂O₂ + H₂SO₄ 都是 2, 5, 3, 1, 2, 5, 8，转移 10 个电子）；仍然定不下来（Cl₂ + ClO₂、NO + NO₂ 这类比例自由的）→ `KernelError`。

**得失电子**：对每种元素比较两边出现的化合价集合；集合相同的元素没有变价。v0.2 只支持「恰好一种元素被还原、恰好一种被氧化，各自只有一种变化」（歧化、归中、多种元素同时变价 → `KernelError`，说明不支持）。对变价元素：`per` = 每个原子的变化量；变价的原子数 `n` = 生成物里处于新价态的那种物质的 系数 × 下标；总数 = `n × per`。两种元素的总数必须相等（否则是内核自己的错，抛异常），它就是 `transfer()`。氧化剂是含被还原元素（旧价态）的反应物，还原剂同理。

**事实的写法**（p04 的值见 `fixtures/golden/p04.kernel.json`，全部规范）

| kind | `exact` | `latex` | `spoken` |
|---|---|---|---|
| oxstate | `7`、`-1`、`0` | `+7`、`-1`、`0` | 「正七价」「负一价」「零价」 |
| count | `10` | `10` | 「十」（`zh_int`） |
| species | 化学式 `KMnO4` | `\ce{KMnO4}` | 中文名「高锰酸钾」；带 浓 / 稀 标注的酸念溶液名：HCl(浓) →「浓盐酸」，H2SO4(稀) →「稀硫酸」 |
| element | `Mn` | `\ce{Mn}` | 「锰」 |
| equation | `2KMnO4 + 16HCl = 2KCl + 2MnCl2 + 5Cl2 + 8H2O` | `\ce{2KMnO4 + 16HCl = 2KCl + 2MnCl2 + 5Cl2 ^ + 8H2O}`（系数 1 不写；↑↓ 写成 ` ^`、` v`；标注不写；**两边之间一律用 ` = `**） | 「两个高锰酸钾和十六个浓盐酸反应，生成两个氯化钾、两个氯化锰、五个氯气和八个水」（系数 1 不念；2 念「两」；每侧最后两项用「和」，前面用顿号） |

名称来自内核自带的词典（高中常见物质，建在 `kernel/chem_names.py`；至少要有本文和测试里出现的：高锰酸钾、氯化氢 / 盐酸、氯化钾、氯化锰、氯气、水、二氧化锰、硫酸、硝酸、硫酸铜、硫酸亚铁、硝酸铜、一氧化氮、硫酸铝、氢气、氧气，以及 1–20 号元素和 Mn、Fe、Cu、Zn、Ag、Br、I、Ba、Cr 的元素名）。词典里没有的物质：`spoken` 退成化学式本身，并写一条 warning。

**断言的读法**

| 谓词 | `spoken` | `board` |
|---|---|---|
| `reduced(Mn)` | 锰元素化合价降低，被还原 | `$\ce{Mn}$ 化合价降低，被还原` |
| `oxidized(Cl)` | 氯元素化合价升高，被氧化 | `$\ce{Cl}$ 化合价升高，被氧化` |
| `oxidant(KMnO4)` | 高锰酸钾是氧化剂 | `$\ce{KMnO4}$ 是氧化剂` |
| `reductant(HCl)` | 浓盐酸是还原剂 | `$\ce{HCl}$ 是还原剂` |
| `conserved()` | 得失电子总数相等 | `得失电子总数相等` |
| `balanced()` | 方程式两边各元素的原子个数相等 | `两边各元素的原子个数相等` |

**图**：`terms` 先左后右，按脚本顺序，带配平后的 `coef`。`bridges` 最多三条（变价的原子分在几种物质里的那条不放进图，内核写一条 warning；脚本里 `show` 它或 `R.wire` 是规则 1 的编译错误，报错里带原因。NH₃ + O₂ 只有 `bridge(N)`）：

| `id` | `style` | 从 → 到 | `above` | `label` |
|---|---|---|---|---|
| `bridge(<被还原的元素>)` | double | 反应物里的它 → 生成物里（新价态）的它 | true | 文字「得到 」+ 公式 |
| `bridge(<被氧化的元素>)` | double | 同上 | false | 文字「失去 」+ 公式 |
| `wire` | single | 反应物里被氧化的元素 → 反应物里被还原的元素 | true | 公式 `<总数>e^-` |

公式的写法：`n\times ke^-`；`k` 是 1 时写 `n\times e^-`；`n` 是 1 时写 `ke^-`；每个原子的得失数不是整数时只写总数（Fe₃O₄ + CO：`8e^-`）。p04：`2\times 5e^-`、`10\times e^-`、`10e^-`。端点是 `[term 下标, part 下标]`，取该物质里这种元素的第一段。

## 5 运行时（`packages/board-runtime`）

### 5.1 渲染器登记表

`src/figs/registry.ts`。板面不再认识图的内部，只做三件事：按 `fig.kind` 取渲染器、问它块高、把当前进度下的图动作交给它换回 SVG 标记。

```ts
interface FigRenderer<K> {
  kind: K;  drag: 'rotate' | null;
  height(fig, used?): number;                // 560 宽的列里这一块的逻辑高度
  placed?(ops): boolean;                     // 缺省：出现过 fig.show 才上板
  svg(fig, ops: [FigOp, progress][], box: {w, h, dyaw, dpitch, used?}): string;   // 纯函数
  extra?(fig, ops, box): {top, bottom};      // 此刻比块高多出来要用的地方（缺省没有）
  basis?(fig, ents): string[];               // 闪动这些实体时板上得先有什么（缺省就是它们自己）
}
registerFigRenderer(r);  figRenderer(kind);  flashBasis(fig, pulseOp, progress);
```

v0.2 评审后加的三样（2026-12-07，见 [`docs/handoff/V02-FIX-runtime.md`](handoff/V02-FIX-runtime.md)）：

- **`used`**：这节课主轨上 `show` 过的实体。板面在 `setLesson` 时数出来，交给 `height` 和 `box`。渲染器可以只给这些留地方（化学图不再给只在问答里出现的单线桥空着一层）。不给 `used` 就是「图里有的都留」。
- **`extra`**：回答里画了块没留地方的东西时，块临时长高多少（逻辑像素，上、下各一个数）。板面据此改块的 `aspect-ratio` 和 `viewBox`（`0 -top 560 h+top+bottom`），渲染器照常在原坐标里画，多出来的部分落在 y < 0 或 y > h。
- **`basis` 和 `flashBasis`**：临场回答可能指着板上还没有的东西（学生问早了）。播放器对回答轨上每个 `fig.pulse`，在它前面补一个 `fig.show`，实体是 `basis` 给的那些，进度在闪动的前四成里从 0 走到 1，然后一直留到回答结束。`show` 对已经在板上的东西不起作用（渲染器对同一个实体取最大进度），所以平时什么都不变；板上没有时，图块随之上板，回答结束随回答一起消失。主轨上的 `pulse` 不补。三种图的 `basis`：`plot2d` 是坐标轴、点所在的曲线、点本身（色带再带上它那一段曲线）；`chem` 是骨架加实体本身；`solid3d` 是 `body` 加点名的点和线段（面只补顶点，不上色；角补两条边，不留角弧）。

一种图一个文件：`figs/solid3d.ts`（包住 v0.1 的 `fig3d.ts`）、`figs/plot2d.ts`、`figs/chem.ts`。表格不是图的种类，是板面上单独的一块：`figs/table.ts` 的 `tableHeight(table)`、`tableSvg(table, 每格进度, 宽)`、`cellProgress(ops)`；`collectItems` 在第一个 `fig.grid` 处放一个 `{kind:'table', fig, table}`，它不会把图带上板。`board.ts` 里的 `FigBlock` 走登记表，另有 `TableBlock`。

所有渲染器都要满足：同样的输入给出同样的字符串；`pulse` 在进度 0 和 1 时不留痕迹；临场回答里的图动作叠加在主轨之后（`ops` 已按这个顺序给）。

### 5.2 plot2d

- 把 `fig.window` 线性映到块内（留出轴标和刻度的边距），x、y **等比例与否由渲染器定**（p03 的窗口 5.2 × 5.2，块 560 × 316，建议不等比、铺满）。
- `axes`：两条轴、箭头、`O`、`xticks` / `yticks` 的刻度线和标签（MathJax）。`f`：`curves[f].paths` 连成的折线，按进度从左到右出现（`stroke-dashoffset` 或按 x 截断）。`arc(f,i)`：只画 x 落在 `pieces[f][i-1]` 的 `[x0, x1]`（null 用窗口边界）里的采样点；因为分界点一定是采样点，所以三段接起来正好是整条曲线。同一段曲线只画一笔：三段 `arc` 都画完以后再 `show f` 不重画，整条 `f` 画完而 `arc` 没画全时只画 `f`（回答里先画整条曲线、再闪某一段时会碰到）。正在画的曲线被闪动时，闪到画到的地方为止。
- `zone(f,i)`：同一 x 范围的半透明竖带，`up` 和 `down` 用两种颜色，顶上一个 ↗ / ↘。`A`：圆点加斜体名字，名字避开曲线。`drop(A)`：到两轴的虚线，在轴上写 `xtex` / `ytex`（与已有刻度重合时不重复写）。`tan(A)`：过 A、斜率 `slope` 的一小段（屏幕长度固定，约 90 逻辑像素）。`level(A)`：y = A.y 的水平虚线。`span`：x 轴上 `[x0, x1]` 加粗，端点按 `closed` 画实心或空心，两条竖虚线。
- 刻度数字的位置对每张图是固定的（`tickSpots`，和点名一样不看当前显示了什么）：默认居中写在刻度正下方 / 正左方；刻度上会有竖直辅助线（某个点的垂线、`span` 的端点）或水平辅助线（某个点的水平线），或者曲线正好穿过那个位置时，挪到刻度旁边，先试远离原点的一侧。
- `fig.meas`：在点旁写 `tex`。`fig.pulse`：对应的实体加粗变色闪两下（`pulseLevel`）。
- 测试钩子：每个画出来的实体的最外层元素带 `data-ent="<实体字符串>"`；刻度标签带 `data-tick="x<值>"` / `"y<值>"`；`meas` 的标签带 `data-meas="<点名>"`。

### 5.3 chem

- 排版：从左到右是 [系数][化学式各段][（标注）][↑↓]，物质之间是加号，中间是箭头或等号（笔画长 1.7 字宽，两侧各空 0.5 字宽）。一行排得下（字号不小于 17）就排一行；排不下就**折行**而不再缩小：折成尽量少的几行，在加号或箭头前面断，使最长的一行最短，断在箭头处不吃亏时就断在箭头处；续行缩进 1.2 字宽，以加号或箭头开头。每个 `ChemPart` 单独排版 `\ce{<s>}`（Node 里已验证 `\ce{Mn}`、`\ce{O4}`、`\ce{)2}`、`\ce{^2-}` 都能单独排），按宽度依次摆放，于是每一段的中心 x 是已知的，化合价和线桥就挂在这上面。整行**始终按「全部系数都在」的宽度排版并缩放到列宽以内**，这样系数出现时别的东西不会挪位置。标注「(浓)」的括号用公式字形、汉字用板书字体（各自的宽度是准的）；`aq` 这类拉丁标注整个是一个公式。
- `eqn` 按进度从左到右写出；单独的 `<物质 id>` 只写那一种。`coef(id)` / `coefs`：系数淡入，系数为 1 时不画。`eqsign`：箭头淡出、长等号淡入。`ox(…)`：在对应段的正上方写 `ox`（小一号，用强调色）；相邻两个标注放在各自元素正上方会挤到一起时（`HCl` 的 +1 和 −1），向两边各让开一点，保持 3 像素的间隔，新标注淡入时旁边的是滑开而不是跳开。
- `bridge(El)`：从 `src` 段到 `dst` 段的折线箭头，`above` 为真走上方、否则走下方，中间写 `label`（文字 run 用板书字体，公式 run 用 MathJax）；化合价标注在线桥和化学式之间。`wire`：同样的画法，只在反应物一侧；同一行上方有双线桥时比它再高一层，免得重叠。箭头按进度画出，标注在后 30% 淡入。同一个原子同一侧的两条腿相隔 12 像素，腿的端点离化合价标注 7 像素。
- 折行以后，两端不在同一行的线桥走两行之间的空当：从上一行的原子往下、横过去、再往下落到下一行的原子，每条这样的线桥各占一层，层的先后取腿和横线交叉最少的那种；标注让开所有穿过它的腿（包括自己从上一行下来的那条）。
- 块高由图和 `used` 决定：每行上方、下方各留用得到的层数。第一行上方和最后一行下方只给主轨会画的线桥留；回答里画别的（p04 的 q7 画单线桥），块按 `extra` 临时长高 37 像素，答完收回。p04 是 136（上一层、下一层；评审前是 170，上面空着一层），回答单线桥时 173。
- mhchem：`typeset.ts` 里加 `import '@mathjax/src/js/input/tex/mhchem/MhchemConfiguration.js'`，`packages` 加 `'mhchem'`。内核给的方程式两边用 ` = `，不要在 `\ce` 里用 `->`：MathJax 给 mhchem 箭头用的专用字形在单独的字体扩展包里，本仓库没有装。`@mathjax/src` 用包内的 `#mhchem/*` 子路径引入 `mhchemparser`，Node 和 vitest 已验证可用，Vite 打包要实测一次。
- 测试钩子：每种物质的组元素带 `data-term="<id>" data-x="<左端>" data-w="<宽>"`（缩放后的逻辑像素）；画出来的系数带 `data-coef="<id>"`；每个化合价标注带 `data-ox="<id>:<part 下标>"`；线桥带 `data-bridge="<id>"`。

### 5.4 表格

`tableSvg`：等宽的列，表头列稍窄也可以；横线竖线随第一个出现的格子画出；每格的内容按 `Run` 排（文字用板书字体，公式用 MathJax），居中，按进度淡入。每个画出来的格子带 `data-cell="<行>,<列>"`。`tableHeight` 由行数和行内最高的内容决定。

### 5.5 页面

`apps/web`：首页加两张样例卡片（p03、p04）；`lessonSource.ts` 里「可用的样例」的提示补上两个新名字。其余页面逻辑不用动。

## 6 规范与不规范

| | 规范（各包的输出要与样例相等） | 不规范 |
|---|---|---|
| scene | 全部 | — |
| kernel（两种） | `facts`、`proofs`、`checks`、`pts_exact`、`params`、`warnings`（`Fact.expr` / `Proof.expr` 的空格除外） | `elapsed_ms` |
| kernel p03 的图 | `kind`、`pts`、`pieces`、`span`、`tables`、各曲线的 `tex` | `window`、`xticks`、`yticks`、曲线的 `paths`（要满足 §4.1 的性质） |
| kernel p04 的图 | 全部 | — |
| lesson | `say`、动作的种类、顺序、`at`、`ents`、`cells`、`runs`、`tex`、`src`；用无声时间轴时 `times` / `t` / `dur` 也逐数相等 | 引文四边形（容差 0.002）；有词表时的时间 |

样例由 `fixtures/tools/build_golden_v02.py` 生成。它不是内核也不是编译器：数学和化学在里面用 SymPy 另算一遍，并和题目文件里印的答案逐项断言（单调区间、最值及取到的点；六个系数、转移 10 个电子、四个化合价、两边原子数）。

## 7 没做和推迟的

- 大模型、提示词、临场推理：照旧没有。问答仍是字面匹配，`fixtures/qa_vectors.json` 里如实记着答不了的问法。
- plot2d：含参讨论、分段函数、隐函数、圆锥曲线、两条曲线的交点、不等式区域、滑块；`view`（缩放平移）；多个函数各自的 trend 表（现在只有第一个 `func` 的）。
- chem：歧化与归中、多种元素同时变价、离子方程式的拆分、结构式和机理、实验装置、计量计算；词典以外的物质名称。离子（电荷守恒）在文法、契约和验收测试里都有，p04 用不到。
- 讲稿里「二个」这种数词搭配：内核的计数读法是「二」，脚本里避免在槽位后面直接跟「个」。要彻底解决得给计数事实加一种带量词的读法，留到接模型时一起做。
