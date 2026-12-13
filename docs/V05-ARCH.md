# v0.5–v0.8 架构：两档讲题、通用板书与核验、实时语音

日期：2026-12-11。基线 v0.4（HEAD `8096f07`）。名字一律按 [`docs/GLOSSARY-V05.md`](GLOSSARY-V05.md)；本文出现的规格名字都带「规格的」前缀并加反引号。

用户的目标：实时讲题要有**扎实的原理和效果**，做到**模板题保持精确，非模板题也能讲好**；要细，要有具体的技术做法。

依据（只读过这些）：

- 设计规格：`TEACHING-INFERENCE.md`（下称 TEACH）全文；`BOARD-OPS.md`（OPS）、`BOARD-RENDER.md`（RENDER）、`BOARD-TIMELINE.md`（TIMELINE）、`SESSION-PROTOCOL.md`（PROTO）、`AUDIO.md`（AUDIO）、`UI-FLOW.md`（UI）的术语表与 §0–§3，以及下文引用到的各节。
- 三份差距分析（板书、实时、教学，下称 GAP-B、GAP-L、GAP-T）。三份 GAP 对同一概念起过不同的名字（例如导师提问在 GAP-T 叫 `poll`、在 GAP-L 叫 `check`），本文以 GLOSSARY-V05 为准统一；GAP 里的取舍与本文冲突处以本文为准，冲突点在 §11.3 列出。
- 本仓库：`docs/V04-ARCH.md`、`docs/handoff/V04.md` §5 缺口、`README.md`，以及为核对现状读过的 `prep/generate.py`、`contracts/{lesson,session,ports}.py`、`boardscript/{grammar.lark,parser.py}`、`fixtures/scripts/p03.bs`、`prep/prompts/{fig,live}.v1.md`。

约束（用户给定）：客户端不引入 GPL / AGPL（MIT、Apache、OFL 可以）；本机没有 API 密钥，所有测试对着 `services/tutor/tutor/testing/provider_mock.py`；未成年人数据最少化（不存原始音频）；下载走国内镜像；不用保留名表里的名字（`scripts/check-names.py`）。

---

## 0 决定

1. **两档讲题，档位是编译模式，不是两套词汇。** `tier exact`（精确档）= v0.4 的全部规则原样：讲稿和板书里的每个数都是内核槽位。`tier general`（通用档）= 同一套板书词汇，但规则 2 换成规则 2G：模型可以直接写式子和数，每条可机检的断言都由核验层 `vet` 用 SymPy 核对，核对通过的标「已核验」，核不了的标「未核验」，核对失败的退回模型修复（有上限），修不好的截掉，**核验失败的内容永远到不了学生面前**。
2. **精确档的内容一个字不动。** p01–p06 的 `lesson.json` 在 v0.5 里逐字节不变（新字段缺省不输出）；v0.6 起烘焙规则变了（一支笔排队、新的书写时长表，§5.2），`Op.t`、`Op.dur` 两个时间字段会变，所以从 v0.6 起的不变量是「**除 `Op.t` / `Op.dur` 外逐字节不变**」，时间字段在 WP6-I 重定一次基线（修订 15）；五种模板图和五个内核模块的精确性不降。
3. **通用档的数优先走内核。** 通用档新增 `calc` 图种：模型先把题目形式化（变量、定义域、已知、所求），内核用 SymPy 精确求解，得到事实表（这就是 TEACH §20.2 的「求解先行」，但不让模型写代码进沙箱，仍是白名单文法）。讲稿和板书引用 `calc` 的槽位时是「已核验」；模型自己写的式子才走核验层。**但内核只能保证「按这个形式化算得对」，保证不了「形式化本身读对了题」**，所以题目所求（`scheme.answer`）还要过双路形式化 `dual@v1`：另一次独立的模型调用只看题目、不看第一次的 `calc`，自己写一个 `calc` 求所求，内核比较两边的答案；对不上的量一律降为「未核验」（`why = "model"`，§2.3.1）。规格 TEACH §20.2.2 的「交叉验证：第二种方法」由此落地。
4. **修好 `!unsupported`。** 今天它从未被处理，模型说「模板表达不了」以后还会白白消耗 3 轮修复（`prep/generate.py:147`）。v0.5 起它是一个路由信号：立即转通用档，不进修复循环；模板图修 3 轮仍不过也转通用档，而不是整课 `script_error`。
5. **备课仍是主路。** 课前写好、编译、核验、配音、烘焙；课中只生成两样东西：学生提问的临场回答、作答之后的追问回应。两者都过同一个编译器和核验层。规格的「每回合实时生成」不照搬（理由见 §3）。
6. **讲完就问。** 新增 `poll`：关键段讲完后导师提一个能用一句话或一个数回答的问题，倒计时等学生说或打字或点选项，服务端确定性判分（不调模型），按结果播预先烘焙好的答对 / 提示 / 揭晓句。期望答案必须是内核槽位或已核验的值。
7. **板面引擎：扩展 SVG 运行时，不换 Canvas。** 规格描述的手写观感（手写字体、假笔迹遮罩、双遍手绘、笔尖、一支笔、列流与跟随、公式按字形块揭示）全部在 SVG 上重做；规格里只为 Canvas 服务的部分（位图缓存、像素裁剪器、公式位图、几何回报与回放核对）不做。板面仍是可听时钟的纯函数。理由见 §4.1。
8. **时间仍在烘焙期定。** 提示点是字符偏移，不是规格的词号；一支笔排队、书写时长都在 `bake` 里离线算好，可在 Python 里测。只有 v0.8 的流式临场回答需要「字时晚到只往后延」这一条运行时规则。
9. **实时语音按 AUDIO 的原理重做上行**：常驻采集 worklet、能量 VAD → Silero VAD（onnxruntime-web，在 Worker 里跑）、语音门 + 864 ms 预录、回声门。回声门**不用**常见的耦合能量门（它会系统性高估回声，外放时学生几乎打不断导师）：我们的主轨音频是事先烘好的整段文件，知道扬声器此刻在放哪个样本，所以用精确参考 + 时延对齐 + 按设备记住的耦合系数（§6.4）。
10. **协议只在现有 `/ws/session` 上加消息**，名字全部是我们的（§7）。
11. **里程碑**：v0.5「非模板题能讲」→ v0.6「会问会等、像在写」→ v0.7「随时开口」→ v0.8「更快更全」。每个里程碑只用 mock 就能测完、能单独发布（§9）。
12. **不做**：口语练习与口语考试、计费与余额、续课链、长期记忆（v0.8 前）、学生手写上传、题卡重排、纠错签、几何回报与持久化、运行时板面校验回报、软件 AGC、默认开启的生图。

---

## 1 范围

| 做 | 不做 |
|---|---|
| 通用档：`calc`、核验层、规则 2G、通用板书词汇（文字角色与强调、公式、函数图、数轴、表格、示意图、角标记、术语签、对照表、选择题、滑块、图片卡、课纲侧栏、标注 / 改写 / 擦除 / 换页） | 「未核验也照样当真讲」：未核验的内容必须带标记，讲稿里不许把它当结论 |
| 路由：模板 → 通用的分流，`!unsupported` 修好 | 让模型写 SymPy 代码进沙箱（TEACH §20.2.2 的建议） |
| `poll`：提问、等待、判分、追问 | 每段都问（TEACH §5.4 的风格）：一课 1–4 个 |
| 手写观感（SVG）、可听时钟修正、倍速 | Canvas 双层、位图缓存、`PixelGate` |
| 常驻采集、两级 VAD、预录、回声门、手动打断、流式识别、流式合成（仅临场回答） | 常见的耦合门；桌面原生采集；`MicWindow` |
| 协议扩展、界面（操作坞、倒计时、课纲侧栏、核验图例、通知） | 计费、续课卡、外部接力、历史回放页 |

---

## 2 两档讲题

### 2.1 档位的定义

| | 精确档 `tier exact`（缺省） | 通用档 `tier general` |
|---|---|---|
| 脚本头 | 没有 `tier` 行 | `tier general` |
| 图种 | `solid3d` `plot2d` `chem` `pedigree` `mol3d`（v0.8 加 `plane2d`）+ `calc` `line1d` `diagram` | 同左，全部可用 |
| 板书词汇 | 全部（§2.3） | 全部 |
| 数的规则 | 规则 2：讲稿、`jot`、`eq` 里每个算出来的数都必须是槽位或题目原文里的数；汉字数词也查 | 规则 2G（§2.5）：可以写字面的数和式子；每条断言过核验层 |
| 关系词（垂直、平行、相等…） | 只能出现在带 `{?F.c}` 的句子里（临场回答）或先证后标（规则 3） | 同精确档的「先证后标」；不带槽位的关系结论所在的板书行标「未核验」 |
| 板上的核验标记 | 不显示（全部由构造保证） | 每个含断言的块带 `Op.vet`：`ok` → 行尾小绿勾「已核验」，`open` → 灰色「未核验」角标 |
| 修复上限 | 每步 3 轮（不变） | 每步 3 轮，核验诊断与编译诊断同一个循环 |
| 修不好 | `script_error`（不变） | 截掉核验失败的段及其后面依赖它的段，插固定收尾句，`notice{code:"vet_cut"}`；截到第一个求解段之前则 `script_error` |

**同一节课只有一个档位。** 通用档的课里也可以用模板图和 `calc` 的槽位（那部分自然是「已核验」）；精确档的课里也可以用表格、数轴、示意图等新词汇，只是每个数都得是槽位。所以「档位」只决定数的来路规则，不决定能画什么。

### 2.2 精确档：保持不变的东西

全部原样保留（GAP-T §3、GAP-B §2 已逐条列出，这里只点名）：规则 1–6；内核槽位与读法（`reader_zh`）；关系先证后标（`KernelPort.holds`）；材料引文精确匹配与 `coarse`；算式按槽位精确值核对（`boardscript/arith.py`）；临场回答拼成 `qa live<k>` 整体编译、`live/strict.py` 更严的数与关系规则、失败补播 `_fallback`；`ReplayFirst` 只在题目与样例逐字相同时重放；内核每条语句限时（`kernel/guard.py`）；白名单文法，从不 `eval`。

回归要求（每个里程碑都验收）：`fixtures/golden` 下 p01–p06 的 `lesson.json` 与 v0.4 基线比较——v0.5 逐字节相同；v0.6 起把每个 op 的 `t`、`dur` 置零后逐字节相同，`t` / `dur` 另与 WP6-I 重定的时间基线逐字节相同（修订 15）；`fixtures/tools/check_reveals.py` 全过；问答向量 `qa_vectors.json` 命中不退。比较工具 `fixtures/tools/golden_check.py`（`--mask-timing` 开关）和 v0.4 基线的哈希文件 `fixtures/golden/v04.sha256` 由 WP5-H 在 v0.5 第一天、任何代码改动之前生成。新字段一律 `exclude_if` 缺省不输出（契约里 `Ready.stt` 已经是这个写法）。读题段 `b0`（v0.6）只加给模型写的课；`ReplayFirst` 重放的 p01–p06 不加 `b0`。

### 2.3 通用板书词汇

模型能用的全部词汇。「模型层」写在 `fig` 块里，「呈现层」写在 stanza 的动作行 `@n <动词> …` 里。名字对照见 GLOSSARY §3。

| 用途 | 写法（例） | 产出 | 里程碑 | 规格对照（只为读规格） |
|---|---|---|---|---|
| 文字行 + 角色 | `@1 jot derive #k1 := 已知 $a_1=2$，**公差** $d=3$` | `OpText{role, runs, tag?}`；角色 `headline` `derive` `remark` `conclusion` `term` `quote` | 已有 / v0.5 扩展 | OPS §3.1、§5 |
| 行内强调 | `**关键**` → `stress`，`==条件==` → `shade`，`__结论__` → `rule`，`[[3]]` → `ring`；`$…$` 内部不解析 | `Run.mark` | v0.5 | OPS §5.4、§5.8 |
| 术语签 | `@1 jot term := 公差 \| 相邻两项的差` | `OpText{role:"term"}`，排版时可与上一张同行 | v0.5 | OPS §12.2 |
| 引用学生的问题 | `@0 jot quote := …`（只出现在临场回答里，文字来自 `ruling.text`，不进日志） | `OpText{role:"quote"}` | v0.6 | OPS §5.9 |
| 公式 | `@1 eq #c1 := a_n=a_1+(n-1)d`；续写 `@2 eq := =3n-1`；`chain=L2` 显式分链 | `OpMath{tex, tag?, vet?}` | 已有 / v0.5 加 `vet` | OPS §6 |
| 函数图 | `fig G plot2d` + `func f(x) = …`（v0.2 起已有） | `PlotFig` | 已有 | OPS §9 |
| 数轴 | `fig N line1d` + `from W.s`（取 `calc` 的区间 / 解集事实）或 `span [-2, 5]`、`pt A = W.r:1` | `LineFig{window, ticks, sets, pts}`；实体 `axis`、`set(s)`、`A` | v0.5 | OPS §10 |
| 表格 | `@1 tab #t := n \| 1 \| 2 \| 3 / a_n \| {=W.a1} \| {=W.a2} \| {=W.a3}`；`@1 tab pair := 甲 \| 乙 / …` | `OpTab{rows, style, tag?}`，单元按顺序揭示 | v0.5 | OPS §11、§12.1 |
| 示意图（归一化） | `fig S diagram` + `box` `oval` `line` `arrow` `poly` `arc` `angle` `label` 语句 | `DiagramFig`；整图一个坐标系，等比缩进 496 × ≤240 框，y 向上，右上角小字「示意」 | v0.5 | OPS §7（我们改成整图共用坐标，见 §2.3.3） |
| 角标记 | `diagram` 里 `angle th B A C [right]`；立体图沿用 `@1 mark F.rt(B,E,P)` | 图内实体 | v0.5（diagram）/ 已有 | OPS §8 |
| 精确平面构图 | `fig P plane2d` + `tri` `circ` `let M = mid(B, C)` `prove q = perp(AH, BC)` | `PlaneFig` | v0.8 | TEACH §20.3 |
| 展开图（表面最短路程） | `fig N plane2d` + `net F EBC ECD h=W.hc`；立体图上 `@1 show F.net(EBC,ECD)` | `PlaneScene.net`（`NetDecl`）→ `PlaneFig`；solid3d 实体 `net(…)` | 2026-12 | — （见 §2.3.4） |
| 圆柱、圆锥、圆台和侧面展开 | `solid cone base=circle(O; r=1) apex=P slant=3 rim=A(0)`；`net G side PA`；立体图上 `@1 show G.net(PA)` | `SolidSpec`（cylinder / cone / frustum）→ `Fig.round`（`RoundBody`）；`NetDecl.cut` / `laps` / `axis` → `PlaneItem` kind `sector`（`arcs`） | 2026-12 | — （见 §2.3.4 第 8 条起） |
| 演算（求解先行） | `fig W calc` + `var` `func` `let` `ask` `prove` `check` | `CalcFig`（板上不占块）+ 事实 | v0.5 | TEACH §20.2 |
| 选择题 / 检查问题 | `poll k2 after=b5 choice wait=45` + `opt A {=W.s}` … | `Lesson.polls[]` + 板上 `OpPoll` 卡片 | v0.6 | OPS §13.1、TEACH §9 |
| 滑块 | `plot2d` 里 `param a in [-2, 2] step 0.5` | `PlotCurve.family`，页面本地切换 | v0.8 | OPS §13.2、TEACH §10 |
| 图片卡 | `@1 pic D1.q1.fig1`（裁切材料里的题图）；v0.8 `@1 pic gen := 一句图注`（可选，缺省关） | `OpPic{mat, page, quad}` / `OpPic{gen}` | v0.5 / v0.8 | OPS §13.3 |
| 课纲侧栏 | 脚本头 `aim <核心问题>`，每个 stanza 下 `brief <一句话>` | `Lesson.aim`、`Stanza.brief` → `SchemeRail` | v0.5 | OPS §14、UI §11 |
| 高亮 / 圈注 / 批注 | `@2 mark #k1 ~"公差" ring`、`@2 mark #c1 ~"(n-1)d" shade := 注意是 n 减一` | `OpLineMark{tag, from, to, style, gloss?}` | v0.5 | OPS §15.1–15.3 |
| 改写 | `@1 swap #c1 := a_n=3n-1` | `OpSwap`：原块在 `t` 时淡出、新内容在同一位置写出 | v0.6 | OPS §15.4 |
| 擦除 / 换页 | `@1 wipe #k1`、`@0 page` | `OpWipe` / `OpPage` | v0.6 | OPS §15.5 |

#### 2.3.1 `calc` 的模型层

```
fig W calc
  var x real                         # 未知量与定义域：real | int | pos | nonneg，可加条件：var n int > 0
  var n int > 0
  func a(n) = 2 + 3*(n - 1)          # 复用 plot2d 的 func 行与 func_expr 白名单
  let a1 = 2                         # 常量：字面数必须出现在题目原文里（规则 2 对模型层原样适用）
  let d = 3
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  ask r   = solve(eq(x^2 - 4*x + 3, 0), x)     # 有限解集
  ask s   = solve(lt(x^2 - 3*x - 4, 0), x)     # 区间并
  ask p   = choose(5, 2) / 2^5
  prove q = holds(gt(s10, 100))
  check a10 == 29                    # 题目答案已知时：内核核对
```

- 语句头沿用现有的 `var`（新）、`func`、`let`、`ask`、`prove`、`check`；关系一律写成调用 `eq lt le gt ge any all`，不改表达式文法的优先级（`grammar.lark` 的 `call` 规则已能解析）。
- 函数白名单在 `kernel/func_expr.py` 现有的 `sqrt exp ln sin cos tan abs pi e` 上加：`asin acos atan floor ceil`、`choose perm fact gcd lcm`、`value solve roots factored expand simplify sum prod limit deriv integral interval`（后面这一组只许出现在 `ask` 的顶层调用里）。
- 事实种类：已有 `scalar`；新增 `set`（有限解集）、`interval`（区间并）、`expr`（表达式）、`truth`（真假）。读法：数值用 `reader_zh.spoken`，表达式用 `func_read.expr_spoken` / `expr_latex`，区间用 `func_read.interval_tex` 并新写 `interval_spoken`（「x 大于负一且小于四」），有限集读成「x 等于一或三」。
- 每条语句走 `guard.call_with_timeout`：备课 2 s，临场 1 s；超时 → 带行号的 `KernelError`「这一步内核算不出来，请拆小」，进修复。解不出闭式时**不给近似事实**（近似要产品决定，见 §11.2 Q3）。
- `CalcFig{kind:"calc"}` 在板上不占块（渲染器 `height = 0`）；它的事实给讲稿、表格、数轴、`poll` 用。
- **双路形式化 `dual@v1`**（修订 1）：`calc` 编译求解之后，备课管道另发一次请求（同一个 `lesson_writer` 角色，提示词 `dual@v1`，输入只有题目原文和「所求」一句话，**不给第一次的 `calc`**），要求写一个只含 `var` `func` `let` `ask` 的 `calc` 块，`ask` 名固定为 `goal`。内核求解后用与 `check` 相同的精确比较（标量 `simplify(a − b) == 0`；集合、区间比较集合相等）对比 `scheme.answer` 所指的量和 `goal`：
  - 相等 → `CalcFig.dual = "agree"`，答案事实及其槽位照常是「已核验」。
  - 不等 → 把两份 `calc` 和两个答案一起交给 `fig@v2` 的修复轮（算一轮修复，不另开上限）；修复后仍不等 → `CalcFig.dual = "differ"`：答案事实标 `Fact.vet = "open"`、`why = "model"`；引用它的槽位所在的块和句子显示「未核验」；它不能做 `poll` 的期望答案（P1）；G5 不再要求结论与它 `ok`，而是要求结论那行显示「未核验」；`meta.json` 记 `dual: differ`。
  - 第二路编译不过或超时（备课 60 s）→ `dual = "skipped"`，按 `differ` 处理（宁可多标，不可漏标）。
  - 只比较答案，不比较中间量：形式化读错题几乎总会让答案对不上；中间量（包括 `poll` 问的中间量）仍按槽位「已核验」，它们的风险由答案这一道关间接覆盖。
  - 精确档不做（模板题的形式化由模板文法和内核约束，v0.4 的行为不变）。

#### 2.3.2 `line1d`

- 内核：`sympy.solve_univariate_inequality(…, relational=False)` 或直接取 `calc` 的 `interval` / `set` 事实；每段 `{lo, hi, lo_open, hi_open, lo_tex, hi_tex}`，±∞ 记 `null`；刻度取 1 / 2 / 5 × 10^k 的漂亮步长，端点一定是刻度，窗口外扩一格。
- 契约 `LineFig{kind:"line1d", window:[x0, x1], ticks:[{v, tex}], sets:{名:[段…]}, pts:{名:{x, tex}}}`。
- 渲染（`figs/line1d.ts`）：高 96；集合在轴上方 8 px 画粗线段，开端空心圈、闭端实心点，无穷端加箭头；相邻刻度数字会重叠时隔一个显示。修掉规格的三个缺陷（刻度没有数字、不处理 lo > hi、越界点画出面板，OPS §10.6）：刻度有数字，lo > hi 编译期报错，所有点都在窗口内（窗口由内核按点算）。

#### 2.3.3 `diagram`（示意图的归一化）

规格的做法是每个图形各自等比缩进 496 × 200（OPS §7.3），多个图形之间没有共同坐标系，所以画不出「箭头指着小车」。我们改成**整图一个坐标系，整图归一化**：

```
fig S diagram
  box car (0,0) (4,2) "小车"
  arrow f (4,1) (7,1) "$F$"
  line ground (-1,0) (9,0)
  oval w1 (0.5,-0.4) (1.3,0.4)
  angle th B A C            # 三个已命名点；可加 right
  label "光滑水平面" at (4,-0.6)
```

1. 收集全部有限点的包围盒；`scale = min(496 / W, 240 / H)`，非有限或 ≤ 0 时取 1；量化到 0.01（OPS §0.3 的做法，保证确定性）。
2. y 向上（数学坐标），渲染时翻转；所有形状共用同一个 `scale` 和平移。
3. 标签的位置先取声明的锚点，与线段相交或与其他标签重叠时在 8 个方向里选重叠面积最小的，平局按固定顺序（确定性）。
4. 坐标字面量只在 `diagram` 块里允许（它们是版面数，不会被讲出来）；标签里的数服从规则 2 / 2G。
5. 右上角固定小字「示意」；`diagram` 不能承载关系结论（`prove` 不可用），精确关系用 `plane2d`（v0.8）。
6. 揭示：有标签时形状占前 70%、标签后 30%（OPS §7.5）。

#### 2.3.4 展开图 `net`（2026-12）

表面上的最短路程（沿表面从一点到另一点、蚂蚁爬行、绕侧面一周）要像课本那样把经过的面摊平再连线段。模型不写坐标，展开图从立体图的面推出来：

```
fig F solid3d
  solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) over=center height=h
  param h > 0
fig W calc
  ask hc = sqrt(2^2 - (sqrt(2))^2)
fig N plane2d
  net F EBC ECD h=W.hc      # 立体图 F 的面按展开顺序；h 取 calc 的事实（也可写 h=sqrt(2)）
  seg BD'
  angle t B E D'
  ask bed = ang(B, E, D')   # 2*pi/3，即 120°
  ask bd = len(B, D')       # 2*sqrt(3)
  check bd == 2*sqrt(3)
```

1. **链**：两个以上立体的面，每个面和前一个面共一条棱（两个点在两个面上都相邻），不重复；面写成那个面的顶点连写，起点、方向随意（`boardscript/net.py` 的 `chain` 换成立体自己的顶点顺序）。立体图要写在展开图上面。
2. **点名**：第一个面的点名不变；后面每个面绕它和前一个面的公共棱转下来，带来的点是移动后的副本，名字加撇（`D'`），名字已占用就再加一撇（正方体侧面绕一周回到 `A`：`A'`、`A1'`）。公共棱两端沿用前一个面里的名字。点名文法因此允许尾随的撇（`[A-Z][0-9]*'*`，`D'` 在 TeX 里就是 D′），只有展开图会产生这种点。
3. **参数**：立体图的 `param` 只要出现在这几个面的坐标里，就必须给值：`h=<不含空格的式子>`（数服从规则 2）或 `h=W.x`（前面某张图的事实，编译器折成精确值，算作引用了它）。
4. **编译器**（规则 1，`plane.check_scene` / `net_faces`）查立体图存在、面在立体里、成链、参数齐全；然后把场景折好再交内核（`_fold_net`）：`faces` 换成立体的顶点顺序，填 `names`（二维点名，逐面）和 `coords`（立体的精确坐标，参数是符号），`given` 里的事实换成精确值。有 `net` 的图不写 `pt`，其余语句（`let`、`seg`、`angle`、`ask`、`prove`、`check`、关系标记）照常。
5. **内核**（`kernel/plane.py` 的 `unfold`）：每个面按立体的精确棱长等距摆平：第一条公共棱竖直（立体里 z 大的一端在上），第一个面在它左边；公共棱两端等高时横放，第一个面在立体里低于这条棱就放在下面。后面每个面的新点由它到公共棱两端的距离定位，落在公共棱的另一侧。每个面加一个 `poly` 条目，名字是二维点名连写（`EBC`、`ECD'`），所以 `show N.ECD'`、`N.ED'`（面的边）都是实体。
6. **立体图上的转动**：solid3d 实体 `net(EBC,ECD)`（编译器同样查成链，写成立体的顶点顺序），`fig.show` 的进度里后面的面依次绕公共棱转到第一个面所在的平面（转角是两个面外法向的夹角，凸多面体即 π 减二面角），转完标出带撇的点名（`board-runtime/src/net3d.ts`）。课里用到 `net(…)` 时，立体图的缩放一开始就给摊平后的面留出位置。烘焙按至少 `NET_TURN_PX` 的笔程给时长（约 1.4 s 起）。
7. 面的链只用于多面体（棱锥、双锥、棱柱、正方体、长方体的面）；圆柱、圆锥、圆台的侧面见下面第 8 条起。

**圆柱、圆锥、圆台**（2026-12）：

```
fig F solid3d
  solid cylinder base=circle(O; r=1) top=O1 height=pi rim=A(0) rim2=A1(0),B(180)
  ask lat = lateral(body)            # 侧面积；area(body) 表面积、volume(body)、slant(body) 母线长
  ask arcb = arc(A1, B)              # 同一圆周上两点之间的劣弧
fig N plane2d
  net F side AA1                     # 沿母线 AA1 剪开：矩形 AA'A1'A1（长 2πr、宽 h）
  seg AB
  ask ab = len(A, B)                 # sqrt(2)*pi
  check ab == sqrt(pi^2 + pi^2)

fig G solid3d
  solid cone base=circle(O; r=1) apex=P slant=3 rim=A(0)
fig M plane2d
  net G side PA                      # 沿母线 PA 剪开：扇形 PAA'（半径 l = 3，圆心角 2πr/l = 120°）
  seg AA'
  angle t A P A'
  ask aa = len(A, A')                # 3*sqrt(3)：从 A 绕侧面一周回到 A
  check aa == 3*sqrt(3)
```

8. **立体**（`kernel/templates.py` 的 `build_round`）：`cylinder base=circle(O; r=…) top=O1 height=h`、`cone base=circle(O; r=…) apex=P height=h|slant=l`、`frustum base=circle(O; r=…) top=circle(O1; r=…) height=h|slant=l`。轴是 z 轴，底面圆心在原点，没有面（`Fig.faces` 为空），`Fig.round`（`RoundBody`：种类、两个圆心或顶点的点名、两个半径的浮点值、立体行写的点）告诉页面这是旋转体。圆周上的点写在 `rim=`（底面）/ `rim2=`（上底面）里，每个是 `点名(角度)`：角度是度，从上往下看逆时针，0 在 +x；契约里是 `Call(fn=<点名>, args=[<角度>])`。角度不受规则 2 限制（是位置，像不带 axes 的平面图坐标；意义由 check 钉住）。度量：`lateral(body)`、`area(body)`（多面体也可以，是所有面的面积和）、`volume(body)`、`slant(body)`、`arc(A, B)`（同一圆周的两个点，劣弧；对径点是半圆）。轴、过圆周上的点的母线（锥顶到底面的点、底面的点到上底面同角度的点）和圆心到圆周上的点的半径自动是 `Fig.segs`，不写 seg 也能 show。
9. **画法**（`board-runtime/src/round3d.ts`，fig3d.ts 调用）：`body` 是两个圆周（圆锥一个）加两条轮廓母线；圆周上一段在侧面背向观察者、它围的圆面也背向时画虚线。线段按中点分类：在侧面上看侧面朝向，在底面 / 上底面上看那个圆面，在立体里面（轴、穿过立体的弦）是虚线，外面是实线。缩放和范围把两个圆周算进去。
10. **侧面展开图**（plane2d 语句 `net F side PA [laps=2] [h=…]`）：`side` 后面是剪开的母线（圆锥：顶点和底面圆周上的点；圆柱、圆台：底面圆周上的点和上底面圆周上同角度的点；`boardscript/net.py` 的 `side_cut` 换成内核的顺序）。点名（`side_names`）：立体的点里在侧面上的都进展开图（圆周上的点、锥顶、`let M = mid(P, A)` 这样建在侧面上的点；圆心和内部的点不进），第 k 圈的副本带 k 个撇，剪开处的点在另一头再出现一次（A、A'；绕两圈 A、A'、A''），锥顶只有一个。外框（`side_outline`）：圆柱 `[A, A', A1', A1]`（poly）、圆锥 `[P, A, A']`、圆台 `[A, A', A1', A1]`（新的 `PlaneItem` 种类 `sector`：`path` 是整圈外框，`arcs` 列出哪几段是圆弧，其余的直边像多边形的边一样是线段实体）。编译器（`plane.side_net`、`_fold_net`）把 `cut` 排好、填 `names`（一行）、`axis`（底面圆心、上底面圆心或锥顶、种类）和立体所有点的精确坐标。
11. **内核**（`kernel/plane.py` 的 `unfold_round`）：从坐标精确算出半径、高、母线长，逆时针绕立体（从上往下看）就是展开图里往右走。圆柱：剪开处底端在原点，矩形宽 2πr·laps、高 h；圆锥：锥顶在原点，扇形半径 l、每圈圆心角 2πr/l，开口向下、左右对称；圆台：以截出它的圆锥的锥顶为圆心的扇环（上底大时开口向上）。点的角度用 `_exact_angle`：整数或小数度的角回到 π 的有理倍（`atan2` 化简不了 cos 100° 的情形），否则留 `atan2`。扇形的 `area(PAA')` 是扇形面积，不是多边形面积。
12. **立体图上的卷开**（solid3d 实体 `net(PA)`，`round3d.ts` 的 `sidePose`）：剪开处对面的那条母线不动，侧面在它的切平面里摊平，每一刻都是等距的（圆柱以 r/(1−t) 的半径展开；圆锥母线长不变，底面半径从 r 长到 l，那时就是平的扇形），同时整块转到正对默认镜头、平移到立体右边；t = 1 时和平面展开图一样（A 在左、A' 在右，扇形挂在锥顶下面），带撇的点名在转完时标出。烘焙时 `body` 按两个圆周和两条轮廓线的笔程给时长。
13. 没做：圆柱、圆锥的截面和内切球；圆台上底比下底大时立体图上的卷开转向和平面图不一样（平面图开口向上，3D 里挂在锥顶下面）；侧面上的点只认立体行和 `let` 给的点（展开图里另加的点用 plane2d 的 `let`）。

### 2.4 核验层 `vet`

#### 2.4.1 数据流

```
 编译器（boardscript，通用档）
   ├─ 收集断言 Claim：eq 行、jot 里的 $…$、tab 单元、line1d 的字面区间、讲稿里的数
   ├─ 建依据 VetBasis：题目原文的数、各 fig 的事实（calc 为主）、符号绑定、定义域
   └─ KernelPort.vet(basis, claims, budget) ──► 内核进程 kernel/vet/
                                               ├ latex_in：LaTeX → SymPy（白名单树）
                                               ├ claims：按种类判定（表 2.4.4）
                                               └ chain：推导链逐步判定
       ◄── [VetVerdict{claim id, state: ok/open/bad, why, counter?}]
   ├─ ok / open → 写到 Op.vet / Op.vet_why
   └─ bad → ScriptError「第 37 行 [核验] … 不成立：x=2 时左边 -1，右边 -5」→ 修复循环
```

核验放在内核进程里，因为 SymPy、`guard` 的限时、`MemoKernel` 的缓存都在那里；`KernelPort` 加一个方法：

```python
def vet(self, basis: VetBasis, claims: list[Claim], budget_ms: int) -> list[VetVerdict]: ...
```

#### 2.4.2 断言从哪里抽

| 来源 | 抽法 | 断言 |
|---|---|---|
| `eq := …` | 先按顶层的 `\Rightarrow` `\Leftrightarrow` `\therefore` `⇒` `∴` `，` `\quad` 切成段；每段按关系符 `= < > \le \ge \ne \approx` 切成链 `e0 R1 e1 R2 e2 …` | 等式链、不等式链；`⇒` 前后两段构成推导一步 |
| 以 `=` 开头的 `eq` | 把上一条 `eq` 的最后一个表达式补到前面 | 链的续写 |
| `jot` 里的 `$…$` | 每个数学段一条；两个相邻数学段之间的文字恰好是「或」「且」「，」时合成 `any` / `all` | 同上 |
| `{=W.x}` / `{?W.q}` 槽位 | 不抽：由构造保证 | — |
| `tab` 单元 | 单元里的 `$…$` 照 `jot`；纯数字单元当作「数值出现」。**表头能绑定时逐格核对**（修订 7）：首行（或首列）的表头单元能经 `VetBasis.binds` 绑到 `calc` 的 `func`（如 `a_n`）、另一行（列）的表头是它的自变量（如 `n`）时，每个数据单元生成断言 `a(n_i) = 单元值` | 数值、等式、逐格代入 |
| `line1d` 的 `span` / 字面区间 | 端点与 `calc` 的区间事实比较；没有 `calc` 区间可比时整张数轴 `vet = open`（`why = "unbound"`） | 区间 |
| `plot2d` 的 `func` 行（通用档） | 与 `calc` 里同名 `func` 比：SymPy 下恒等 → 图 `vet = ok`；不同名或不恒等 → 图 `vet = open`（`why = "plot"`）。内核同时算出这些函数在定义域内的实零点和驻点（`solveset`，300 ms），窗口不覆盖时自动外扩（最多扩到原宽的 4 倍，再不够就 `open` 并记 `warnings`）（修订 5，TEACH §20.2.4 第 5 条） | 函数一致、关键点在图内 |
| 讲稿 `>` 行 | 用现有的 `spoken_numbers` / `zh_number` / `fold_numerals` 抽出口语里的数 | 数字一致（规则 2G 的 G2） |

一行抽不出任何断言、但含数字或关系词（垂直、平行、相等、全等、相切…）的 `jot` → 这一块 `vet = open`，`vet_why = "text"`（文字推理，核验层看不懂）。纯概念文字（没有数、没有关系词）不打标记。复述题目的块也不打标记（2026-12-13，PREP-HARNESS §11 第 25 条）：没有断言、每个数都是题目里的数、正文里的数按题目的写法跟着同一个量词（「抛 5 次」对题目「硬币5次」）、没有关系词——它只是把已知量再说一遍。`jot term` 是给一个词下定义，里面的关系词不算。

**块的核验结论怎么合成**（修订 4）：一块里常常既有 `$…$` 又有正文里的数，例如「由 $a_{10}=29$ 得前十项和为 155」。规则：

1. 块 `vet = ok` 当且仅当：至少有一条断言；每条断言都 `ok`；并且**数学段以外的正文**里出现的每个数（阿拉伯数字、汉字数词，用 `spoken_numbers` / `zh_number` 抽）都能在下列之一找到相等的值：题目原文、本块引用的槽位、本块里 `ok` 断言的某一边、更早 `ok` 块里断言的某一边。上例的 155 若不在这些地方 → 整块 `open`（`why = "text"`），不打绿勾。
2. 有任何一条断言 `open` → 整块 `open`，`vet_why` 取第一条 `open` 的原因。
3. 正文里的关系词（垂直、平行、相切、全等、相似、单调、递增、递减、最大、最小、恒成立、无解、唯一……，词表放在 `boardscript/claims.py`）不在任何 `{?F.c}` 槽位里 → 整块 `open`（`why = "text"`）。
4. 绿勾只画在整块 `ok` 的行尾；不存在「一行里一半已核验」的显示。

#### 2.4.3 LaTeX → SymPy

1. 规整：去掉 `\left` `\right` `\,` `\;` `\!`；`\dfrac` `\tfrac` → `\frac`；`\cdot` `\times` → 乘；`^\circ` 和 `°` → `\cdot\pi/180`；`\%` → `/100`；全角字符折成半角；数学段里有中日韩文字 → 直接 `open`（规则 5 本来就不许）。
2. 解析：`sympy.parsing.latex.parse_latex(s, backend="lark")`（SymPy 1.14 自带，用的是仓库已有的 Lark，不需要 antlr），整段放在 `guard.call_with_timeout(150 ms)` 里；长度上限 400 字符、嵌套深度上限 40。
   **实测覆盖（2026-12-11，本仓库 SymPy 1.14.0，修订 9）**：`a_{10}=29`、`S_{10}`、`1<x<3`、`20\,\text{m/s}`、`x=1 \text{ 或 } x=3` 都抛 `UnexpectedCharacters`；`a_1`、`a_n` 能解析；`BE` 被解析成 `B*E`；`f(x)=x^2` 返回二义树；`0.25` 变成二进制浮点；`\frac{2}{3}+\frac{1}{6}=\frac{5}{6}` 直接求值成 `True`，两边丢了。所以解析前必须先做下面的**预改写**（`latex_in.py`，自己的词法，不用正则拼 LaTeX）：
   - 下标：`X_{…}` / `X_d` 整体换成占位符号 `X__…`（`a_{10}` → `a__10`，`S_n` → `S__n`），再由 `binds` 映射（`a__10` → `a(10)`）。
   - 多字母名：`binds` 里有的多字母名（`BE`、`AB`）先换成占位符号，避免被拆成乘积。
   - 已知函数的调用：`binds` 里的 `func` 名后跟括号时改写成占位函数，消掉二义。
   - 关系：**先在顶层按关系符切开，每一边单独解析成表达式**，从不把整条关系交给 `parse_latex`（否则纯数值的关系被直接求成 `True` / `False`，诊断拿不到两边的值）；连写的 `1<x<3` 由此自然拆成两条。
   - `\text{…}` / `\mathrm{…}`：内容是「或 / 且 / or / and」→ 当作 `any` / `all` 的分隔；其他内容（单位、文字）→ 这条断言 `open`（`why = "unit"` 或 `"parse"`）。
   - 小数：按源码字符串改写成 `\frac{25}{100}` 再解析（第 4 条）。
   - 覆盖门槛：WP5-C 交付时，`fixtures/vet_vectors.json` 里标为「应可解析」的写法（≥ 100 条，高中数列、方程、不等式、三角、概率的常见写法）解析成功率 ≥ 95%；达不到就在 `latex_in.py` 里用 Lark（MIT，已有依赖）自写一个只覆盖白名单的 LaTeX 子集文法替换 `parse_latex`，产出同一棵白名单树。
3. 白名单树：遍历解析结果，只认 `Add Mul Pow Symbol Integer Rational Float Abs sqrt exp log sin cos tan asin acos atan factorial binomial floor ceiling Sum Product Limit Derivative Integral Eq Ne Lt Le Gt Ge` 和 `pi` `E` `I`；出现别的节点 → `open`（`why = "parse"`）。不调用 `sympify`，不 `eval` 任何字符串（与 `kernel/exprs.py` 的原则一致）。
4. 小数：按源码里的十进制字符串转成有理数（`0.25` → `1/4`），不经过二进制浮点；`\approx` 两边按有效数字比。
5. 符号绑定 `VetBasis.binds`：`calc` 的 `let a1` 绑 `a_1` `a_{1}` `a1`；`func a(n)` 绑 `a_n` `a_{n}` `a(n)`，`a_{10}` → `a(10)`；`S_n` 同理；`f'(x)` → `deriv(f)`；模板图的事实按槽位名绑（`F.be` 绑 `BE`，由内核在事实上带 `latex` 名）。没绑上的符号留作自由符号。绑定在预改写阶段按占位符号做，不在解析之后按名字猜。
6. 单位（v0.8 以前，修订 6）：`calc` 在 v0.8 之前不认单位，所以单位不能被当成变量核对。数学段里「数字后面紧跟一个字母」且该字母属于常见单位字母表（`m s g kg N J W V A K h L mol Pa Hz`，表放在 `latex_in.py`），或者出现在 `\text{}` / `\mathrm{}` 里 → 这条断言 `open`（`why = "unit"`），**即使那个字母在 `binds` 里绑了某个量也不代入**（防止把「20 m」里的 m 当成质量 m 代进去）。v0.8 的 WP8-H 把这一条换成真正的量纲核对。

#### 2.4.4 判定

| 断言形态 | 判定（依次尝试，先得出结论者为准） | 结论 |
|---|---|---|
| 没有自由符号（`3\times4=12`、`\frac{2}{3}+\frac{1}{6}=\frac{5}{6}`） | 精确计算 `simplify(L - R) == 0` | 成立 `ok`；不成立 `bad`（诊断给两边的值） |
| 自由符号都绑到了有值的事实 | 代入后同上 | `ok` / `bad` |
| 恒等式（`x^2-4x+3=(x-1)(x-3)`） | 符号：`simplify(L - R) == 0`（150 ms）；不行则数值：在定义域内取 20 个点（固定种子 `20261211`；`real` 取 [−7.3, 7.3] 均匀、`int>0` 取 1..20、`pos` 取 (0.1, 9)；分母绝对值 < 1e-6 的点换掉），mpmath 30 位，`|L−R| ≤ 1e-9·max(1,|L|,|R|)` 全部成立 | 全成立 `ok`；任一点明显不等则不是恒等式，转下一行 |
| 关于未知量（`var`）的方程 / 不等式，且在推导链里有上一步 | `solveset` 比较解集（300 ms）：相等 → 「这一步等价」；新的一步多出解（增根）→ `open`，`why = "needs_check"`，直到后面有一步把增根去掉；少了解（失根）→ `bad`，诊断给出丢掉的解。算不出解集时：把后一步的已知解代回前一步（防增根）、把前一步的已知解代入后一步（防失根），这种情况最多给 `open`（`why = "needs_check"`），不给 `ok`；不等式在临界点划分的每段取中点判真值。**「这一步等价」只有在上一步是 `ok` 时才记 `ok`，否则记 `open`（`why = "premise"`），见下文「前提锚定」** | `ok` / `open` / `bad` |
| 关于未知量的方程 / 不等式，没有上一步（链头或单独一行） | 依据里有关于同一组未知量的关系（`calc` 的 `ask r = solve(R, x)` 的 `R`、`prove` / `check` 的关系，或题目原文里规整后相同的式子）时，**比较解集**：与依据的解集相等 → `ok`（这一行就是链的「锚」）；是依据解集的真超集 → `open`（`why = "needs_check"`）；漏了依据的解 → `bad`。**不再用「依据的每个解代进去都成立」判 `ok`**：`x^2-4x+3=(x-1)(x-3)^2` 在 x=1、3 处都成立，但它的解集是 {1, 3, 4}，不是正确的变形（修订 3）。没有依据可比 → `open`（`why = "premise"`） | `ok` / `open` / `bad` |
| 结论形如 `x = c`、`x=1` 或 `x=3`、`x\in(1,3)` | 与依据里同一未知量的解集（`calc` 的 `ask`）比较；集合相等 → `ok`，不等 → `bad`。依据里没有这个未知量的解 → 按推导链的一步处理（上一步 `ok` 且等价才 `ok`，否则 `open`，`why = "premise"`）。依据的解来自 `dual = differ` 的 `ask` → 最多 `open`（`why = "model"`） | `ok` / `open` / `bad` |
| 带 `\approx` | 依据值（或断言另一边精确算出的值）四舍五入到断言写出的位数后相等 → `ok`；没有可比的值 → `open` | `ok` / `open` / `bad` |
| 解析失败、自由符号无法绑定且不是恒等式、超时、带单位（v0.8 前） | — | `open`（`why` = `parse` / `unbound` / `timeout` / `unit`）；**超时永远不判 `bad`** |

**前提锚定**（修订 2）：推导链逐步判定的只是「这一步与上一步等价」，不是「这一步对」。如果链头本身抄错了题（题目是 $x^2-4x+3=0$，板上写成 $x^2-4x-3=0$），后面每一步都与上一步等价，最后得出错误答案，却每一行都打绿勾——这正是要杜绝的「教错了还不标」。所以：

1. 链里第 k 步记 `ok` 的条件是：第 k−1 步 `ok`，且这一步与第 k−1 步等价（或第 k 步本身是恒等式、纯算术，与上一步无关地成立）。
2. 链头（以及单独一行的方程 / 不等式）只有按上表「没有上一步」那一行与依据比上了才 `ok`；比不上依据的链头是 `open`（`why = "premise"`，悬停「前一步没能核对，这一步只保证由它推出」），它后面等价的各步也都是 `open`（`premise`），直到某一步本身能和依据比上（重新锚定）。
3. `bad` 不传染：链中某步 `bad` 本来就进修复；修好以前整课不会到学生面前。
4. `premise` 与其他 `open` 一样计入 G4 的比例，显示上就是普通的「未核验」。
5. **由已知条件推出**（2026-12-13，`kernel/vet/claims.py` 的 `follows_from_given`）：一行关于一个未知量的关系，按上面几条判成 `open`（`premise`，或没有任何依据的 `unbound`），而它在题目原文里关于同一未知量的某个已知关系的**每一个解**上都成立（有限解集的全部元素；周期解如 $\tan\alpha=2$ 取 $\arctan 2+k\pi$，$k=-2…2$），就是 `ok`：它没有说出已知条件之外的东西。结论（`x = c`、`x\in S`）不这样判（同「题目原文的关系只锚链头、不锚结论」）；链的上下文不变，后面的步骤照旧逐步比较，不会因此把错的一步判成 `ok`。题目原文的关系除了 `$…$` 里的，也读不带 `$` 的式子（`binds.plain_relations`：「已知tanα=2」「解不等式x^2-5x+6>0」；字母串有歧义的如 `AB`、`a1`、`cm`、`∠A=60°` 不读）。以前三角题（解集是 `ImageSet`，比不了）和题目没写 `$` 的题，每一行代入已知的推导都是 `premise`。

预算：备课每条断言 400 ms、整课 20 s（超出的一律 `open` 并在 `meta.json` 记数）；临场每条 300 ms、每句 800 ms。结果按「依据指纹 + 断言规整后的文本」缓存（`MemoKernel` 同一套）。

#### 2.4.5 显示

- `ok`：行尾一个小绿勾（12 px，`BoardTheme.green`），悬停 / 读屏「已核验」。
- `open`：行尾灰色小字「未核验」（`BoardTheme.dim`），悬停显示 `vet_why` 的中文：「式子没能解析」「有没定义的量」「核验超时」「文字推理，无法机检」「可能有增根，需要检验」「前一步没能核对，这一步只保证由它推出」（`premise`）「含单位，暂不核对」（`unit`）「图里的函数没能和演算对上」（`plot`）「两次独立理解题目得到的答案不一致」（`model`）。
- 课程页右上角 `VetLegend`：「✓ 已核验：按对题目的理解，内核或符号计算核对过（答案另经两次独立理解对上）；未核验：没能自动核对，请自己检查」，并显示本课两类的个数。`dual = differ` 时图例下多一行「这道题的答案没有被独立确认」。
- 精确档的课不显示任何标记（全部由构造保证），也不显示图例。
- 字幕：`Utt.vet = open` 的句子在字幕末尾显示一个淡色小点（§8）。讲稿里的数受 G2 约束、性质结论受 G8 约束（§2.5），所以「说的」不会比「写的」多出不带标记的未核验内容。

### 2.5 规则 2G（通用档的数）与其他规则

| # | 规则 | 违反时 |
|---|---|---|
| G1 | `eq`、`jot`、`tab` 里可以写字面的数和式子；每条断言过核验层；`bad` 不许留 | 错误，进修复 |
| G2 | 讲稿里说出的每个数必须在下列之一出现过：题目原文；槽位；本 stanza 里在这句之前（含这句的提示点）已经上板的断言；更早 stanza 里 `ok` 的断言。说出的数只出现在 `open` 的断言里时，这句 `Utt.vet = "open"`（字幕淡显一个小点）。**就近**（修订 8）：一个数只是「碰巧在板上别处出现过」不够——除题目原文和槽位外，它必须出现在本句提示点写出的块、或本 stanza 上一句写出的块里的 `ok` 断言中；只在更远处出现 → 不报错，但这句 `Utt.vet = "open"`（防止「a 十等于二十八」靠板上别处的 28 蒙混过关） | 错误「第 N 行 讲稿说了『七』，板上和题目里都没有这个数」 |
| G3 | 关系词不带 `{?}` 槽位：允许；所在的 `jot` 若没有可核验的断言则 `vet = open` | — |
| G4 | 模型写的课里，数学断言中 `open` 超过 40% | 只记 `warnings`（dffa238 起整课编译如此；2026-12-13 起边备边播 / harness 有课纲的逐段与整课编译也如此，见 PREP-HARNESS §11 第 19 条）。最初的设计是前几轮当错误、最后一轮放过 |
| G5 | `calc` 有 `check` 或方案里标了「答案」的 `ask` 时，`recap` 段或最后一个 `solve` 段必须有一条与它 `ok` 的结论（`dual = differ / skipped` 时改为：必须有一条与它相等、并显示为「未核验」的结论） | 错误「结论没有和内核答案对上」 |
| G6 | 坐标字面量只许出现在 `diagram` 块里 | 错误 |
| G7 | `tab` 里不是槽位的纯数字单元，若不在题目原文里也不在任何 `ok` 断言里 → 这张表 `vet = open`；表头能绑定时逐格核对（§2.4.2），逐格 `bad` 进修复 | 逐格 `bad`：错误 |
| G8 | 讲稿里的性质结论（§2.4.2 块合成规则第 3 条的关系词表：垂直、平行、相切、单调、递增、最大、最小、恒成立、无解、唯一……）不带 `{?F.c}` 槽位，并且本句提示点写出的块不是 `ok` → 这句 `Utt.vet = "open"`（修订 8；规格 TEACH §20.2.4 第 9 条只管数，这里把「说的性质」也管上） | — |
| 其余 | 规则 1（实体存在）、3（关系先证）、4（引文精确）、5（公式内无中文）、6（`ask` 必须被用到）对两档都原样生效 | 错误 |

### 2.6 路由：选档与 `!unsupported`

#### 2.6.1 今天的 bug

`prep/generate.py:147`：`check_figs` 只在「既没有 fig 行、也没有 `!unsupported`」时报错；有 `!unsupported` 时照样把 `fig_src + _PROBE` 交给编译器，编译器不认识这一行 → `ScriptError` → `_step` 进修复循环，3 轮修复全部浪费（每轮最多 32K token、最长 600 s），最后 `StepFailed` → `script_error`。提示词 `fig.v1.md:23` 明明教了模型这样说，管道却从来没接住它。

#### 2.6.2 修法（WP5-E）

```python
_UNSUPPORTED = re.compile(r"^\s*!unsupported\b[ \t]*(.*)$", re.M)

class Unsupported(Exception):           # 不是 ScriptError：_step 不捕获它
    def __init__(self, reason: str): self.reason = reason[:80]

def check_figs(...):
    m = _UNSUPPORTED.search(fig_src)
    if m: raise Unsupported(m.group(1).strip())
    ...
```

- `_step` 对首次回答和每次修复回答都一样：`Unsupported` 直接冒出去（模型修到一半说「做不了」也接得住）。
- `write_unknown` 捕获 `Unsupported` → `write_general(..., reason=…)`；捕获 fig 步骤的 `StepFailed`（模板图修 3 轮仍不过）→ 也转 `write_general`，`Lesson.warnings` 记 `fig_fallback`。
- 原因只记类别和长度（可能含题目原文的片段），日志不记原文。
- 测试：mock 的 fig 回答是 `!unsupported 数列求和` → 断言 mock 日志里 fig 步骤只有 **1** 次请求、0 次修复；课程 `tier = general`，状态 `ready`。

#### 2.6.3 选档流程

```
题目 ─ ReplayFirst：和样例逐字相同？──是──► 重放手写脚本（精确档，v0.3 原样）
        │否
        ▼
  fig@v2（lesson_writer）：模型三选一
   (a) 只用模板图（可带 calc / line1d / diagram）──► 编译 + 内核，修复 ≤ 3 ──过──► 精确档：script@v2（exact 模式）
   │                                                         └─ 3 轮仍不过 ──┐
   (b) 不用模板图，用 calc（可带 line1d / diagram）────────────────────────────┤
   (c) 一行 !unsupported <原因> ──（立即，不修复）──────────────────────────────┤
                                                                               ▼
                                     通用档：calc 编译求解（若有）→ scheme@v1 → dual@v1（有 answer 时）→ script@v2（general 模式）
                                             → 编译 + 核验，修复 ≤ 3 → ready（或 vet_cut / script_error）
```

- (a)(b) 的区别由模型决定，提示词 `fig@v2` 的速查表按三层排例子：「能用模板就用模板（精确）；只有算式没有图，用 `calc`；都不合适就写 `!unsupported`」。`guess_kind` 仍只用来挑例子。
- 精确档也走 `scheme@v1`（v0.5 起所有模型写的课都有课纲）。
- `LessonState.tier`、`meta.json` 的 `tier`、`fallback_from`（`unsupported` / `fig_failed` / 空）、`vet: {ok, open, cut}` 计数、`dual`（`agree` / `differ` / `skipped` / 空）；进度 `PrepProgress.step` 增加 `scheme`、`vet` 两个取值（`dual@v1` 算在 `vet` 步里）。
- `ready.model` 照旧；`ready` 加 `tier`，页面据此决定是否显示 `VetLegend`。

### 2.7 失败与降级（汇总）

| 情况 | 精确档 | 通用档 |
|---|---|---|
| 模型层编译不过 | 修复 ≤ 3 → 转通用档（v0.5 起） | 修复 ≤ 3 → 没有 `calc` 也能讲（纯通用词汇） |
| 讲稿编译错误 | 修复 ≤ 3 → `script_error` | 同左 |
| 核验 `bad` | — | 修复 ≤ 3（同一个循环）→ 截掉该段及之后依赖它的段（依赖 = 引用了该段 `#tag` 或其断言里的数），补一句固定收尾「后面的计算我们核对清楚再讲」，`notice{vet_cut}` |
| 截掉以后没有任何 `solve` 段 | — | `script_error` |
| 临场回答核验 `bad` | — | 第一句前：带诊断重问一次（只此一次）；仍不过或已发过句子：停下，补播 `_fallback` |
| 内核或核验超时 | 内核超时 → 错误进修复 | 核验超时 → `open`，不算错 |

---

## 3 备课与临场

### 3.1 为什么不照搬「每回合实时生成」

规格的方案是每个回合由 LLM 流式写出讲稿和板书，TTS 流式合成，板书锚到词号（TEACH §2、§19.1）。好处是开口快、能跟着学生走；代价是正确性只能事后补（TEACH §20.1 的 C1–C10），而且需要一整套「服务端以为的板面 = 学生看到的板面」的时序规则（TEACH §7.4 R1–R8、§12.4 S1–S5）。我们的「先备课、后播放」在正确性和可复现上更强（GAP-T §3），所以：**能事先写的都事先写并核对；只有依赖学生当下说什么的内容才临场生成。**

### 3.2 什么在课前写（全部过编译与核验）

| 产物 | 谁写 | 检查 | 里程碑 |
|---|---|---|---|
| 读题段 `b0`：每行题目原文一句讲稿 + `mat.mark` 划线 | `prep/reading.py`，确定性，不调模型；`speakable_zh()` 把 `⊥ ∥ ∠ △ √ ²` 换成「垂直于、平行于、角、三角形、根号、的平方」 | 只用材料，规则 4 | v0.6 |
| 模型层（模板图 / `calc` / `line1d` / `diagram`） | `fig@v2` | 编译 + 内核求解 + 修复 ≤ 3 | v0.5 |
| 课纲 `scheme` | `scheme@v1`，严格 JSON（`LessonScheme`），见下 | 校验不过修复 ≤ 2 | v0.5 |
| 第二路形式化（只在通用档、有 `answer` 时） | `dual@v1`，只看题目原文 | 内核求解 + 与 `answer` 精确比较（§2.3.1） | v0.5 |
| 全部 stanza（讲稿 + 板书） | `script@v2` | 编译 + 规则 2 / 2G + 核验 + 修复 ≤ 3 | v0.5 |
| `poll`（问题、`+` `-` `=` 句、选项、期望答案） | `script@v2` 同一步写 | P1–P4（§3.4） | v0.6 |
| 问答分支 `qa`（含 `_fallback`、`_filler`） | `script@v2` | 同 v0.4 | 已有 |
| 配音、字级时间、烘焙、一支笔排队、版面体检 | 管道 | `boardLint`（v0.6） | 已有 / v0.6 |
| 倍速档的音频与时间 | 管道（TTS 的 `speed` 参数再合成一档） | 同上 | v0.6 |

`LessonScheme`：

```
{aim: "核心问题，一句话",
 parts: [{id: "b1", title: "≤16 字", brief: "一句话摘要", kind: "read|idea|solve|verify|recap",
          facts: ["W.a10", "W.s"],                 # 这段要用的槽位
          poll: {expect: "W.a10", kind: "open|choice"} | null}],
 answer: "W.s10" | null}                           # 题目所求，G5 用
```

校验：`facts` 都在事实表里；每个 `ask` 至少被某段用到（提前满足规则 6）；`poll.expect` 不在它之前各段的 `facts` 里（提前满足 P3）；3–6 段；solve 题必须有 `read` `idea` `solve` `recap` 四类（`solve` 可以有好几段）。`verify` 可选（讲法修订，`scheme@v2`）：只有真正的检验（换一种方法再算、把结果代回题目原始条件、取特殊值）才写；写了的每个 `verify` 段都要引用一个 `check` 过的 `ask` 或一条 `prove`（TEACH §4.3 第 3 条，作为防编造的护栏保留）；精确档里内核事实没有 `check` / `prove` 时不许有 `verify` 段，通用档里 `verify` 段写的式子另有核验层把关。选择题逐项判断时，要真正计算或推理的选项各占一个 `solve` 段，简单的几项可以合成一段。`script@v3` 的提示词带上方案；编译器软规则：stanza 的 id、标题、`brief` 与方案一致（模型写的课当错误）。

讲法修订的起因：一节照片题（立体几何选择题，判断四个结论）数学全对，但讲得不好。五类段都必须有逼出了凑数的「检验」段（一句「代回去两边相等」加上重复前面的结论）；两个要算的选项挤在一段里，决定结果的方程只剩一句「列出方程，解得」；一句话里同一个结论说两遍（槽位 `{?…}` 读出来就是刚说过的那句）；整节课板上只有八行字。`scheme@v1` / `script@v2` 文件保留，新课用 `scheme@v2` / `script@v3`（提示词换了意思就加版本，缓存键随之变）。

#### 3.2.1 讲法规则与确定性检查（`script@v3`，`prep/teaching.py`）

`script@v3` 在 v2 上加的讲法规则：

- 每个算出来的结果都交代它来自哪个式子：口语说出式子，同一句用 `eq` 写成板上一行，再说结果；写不出数时先用字母写关系，再用 `=` 开头的续写行给槽位。精确档里式子中的数仍只能是题目原文里的数、0、1 或槽位。
- 不许跳步：不说「列出方程，解得…」「代入可得…」「解得…」这类不给式子的话；用到的公式要讲清从哪来。
- 决定结果的步骤（求出所求的方程、判断选项的依据、要代入的式子）必须上板，一步一条 `eq`；只有简单的四则运算可以口头带过。
- 一句话里不重复同一个分句（槽位读出来就是那条结论，不要再自己说一遍）；不说循环的话（用结论解释结论）。
- 检验段只在课纲有 `verify` 时写，要真的检验（另一种算法，或代回原始条件说出两边各是多少）。
- 每个 stanza 三到八句（v2 是三到六句），求解段可以多几句把步骤讲全；问答分支里说到算出来的结果，用 `jot $…=…$` 把式子写出来。

确定性检查（`teaching.check_teaching`，诊断 `第N行 [讲法] …`，落在 `>` 句的脚本行上，和编译错误一样进 `repair@v2` 修复轮）：

| 检查 | 触发条件 | 范围 |
|---|---|---|
| 重复分句 | 一句话（编译后的 `Utt.say`，槽位已展开）按逗号、句号等切成分句，去掉空格和句首的「所以 / 因此 / 即」等，长度 ≥ 4 字的分句出现两次 | 所有 stanza 和非保留的 qa 分支 |
| 跳步 | 句子里有「列出方程 / 列方程 / 解得 / 可得 / 求得」，或「代入」后面跟着结果（得 / 等于 / 就是 / 是 / 为），而这一句和同一段的下一句都没有写出一个关系式上板（`eq` / `jot` / `swap` / `tab` 的文字里有 `=`、`<`、`\le`、`\parallel` 等关系符号；只写结果的 `jot` 不算） | 有课纲时只查 `solve` / `verify` 段（审题、思路、小结可以只说方法）和非保留的 qa 分支；没有课纲时查所有 stanza |
| 照读 | 审题段的句子合起来照念了题目原文（`script@v4`，见 `teaching.py`） | 有课纲时 `read` 段；没有课纲时标题含「读题 / 审题」的段 |
| 留余地（2026-12） | 判断选项对错的句子（「选项 B 错」「C 对」「正确的是 A」，字母单独出现、判断词在分句末尾，所以「A 对 B 的压力」「B 对应的点」不算）里有「不一定 / 未必 / 推不出 / 无法确定 / 可能（不含不可能、只可能、可能性）/ 也许 / 大概 / 应该是」等：判错要给矛盾或具体反例，判对要给证明。手写课和评测用例的 2000 多句里没有一句命中 | 所有 stanza 和非保留的 qa 分支 |
| 展开图太早（2026-12） | 展开图（有 `net` 行的 plane2d 图的实体或槽位、立体图的 `F.net(…)`、`net` 行折进去的事实如 `h=W.hc` 的 `{=W.hc}`）出现在讲展开的那一段之前：按脚本（`boardscript.parse`）查，不按读出来的文字 | `read` / `idea` 段（没有课纲时标题含「审题 / 读题 / 思路 / 分析」），以及课纲里第一个 brief（或标题）说「展开 / 摊平」的其他段之前的各段；课纲 `scheme@v5` 也不许 read / idea 段的 facts 引用它们（`scheme.check_scheme` 的 `net`） |

角的槽位（2026-12）：内核知道是角的事实（`deg` 不为空的 `angle`）写 `{=F.phi}` 不带格式时按角度制读写（「一百二十度」、`120^\circ`；`boardscript.nodes.slot_form`），`{=F.phi:rad}` 才是弧度，`:deg` 照旧可写；讲稿、板书、算式核对、poll 的期望值都走同一个函数。

只在严格编译轮跑：最后一轮（非严格）不查，所以一节课不会因为讲法被判失败或截断，讲法检查只多花修复轮。边备边播（§3.5）时，一个单元的检查只报这个单元自己的 `[讲法]` 诊断，整课编译只报 qa 部分的（`stream.own_lines`）：已经推出去的段不能再改，它们的问题不能卡住后面的段。诊断引用句子时放在「」里，进度事件里由 `public_detail` 遮掉；日志只记条数。

### 3.3 什么在课中生成

| 场合 | 生成什么 | 怎么检查 | 失败 |
|---|---|---|---|
| 学生提问，问答分支命中 | 不生成：播预制分支（零延迟） | — | — |
| 学生提问，分支落空 | 1–3 句讲稿 + 呈现层动作（`live@v2`）；精确档可在前面写几行 `% <calc 语句>` 让内核现算（GAP-T WP-E）；通用档还可以写字面式子 | 拼进脚本成 `qa live<k>` 整体编译；精确档 `live/strict.py`；通用档规则 2G + 核验（临场预算） | 第一句前可带诊断重问一次；否则补播 `_fallback` |
| `poll` 作答 | 不生成：判分确定性，播预制的 `+` / `-` / `=` 句 | — | 读不出答案 → 固定句「你能说一下算出来的数吗？」 |
| `poll` 等待中学生反问（「为什么要代五」） | 走提问流程，`AskContext.poll` 带上 poll id 和已作答次数，答完回到同一个 poll | 同上 | 同上 |
| 课纲被打乱 | 不重规划：答完从被打断那句的句首接着讲（已有） | — | — |

临场提示词 `live@v2` 在 `live@v1` 的基础上加：当前 stanza 的 `brief`、当前 poll 的状态、上一轮的降级原因码（`number` / `relation` / `compile` / `vet` / `timeout`，不含原文）；第一句 ≤ 20 字（承接句），以压首句延迟。

### 3.4 提问—作答循环（`poll`，v0.6）

#### 脚本

```
poll k1 after=b4 open expect={=W.a10} wait=30
> 那你来算一下，第十项是多少？
+ 对，@1就是{=W.a10}。
@1 eq := a_{10}={=W.a10}
- 提示一下：把十代进通项公式。
= 我们一起算：@1三乘十减一，等于{=W.a10}。
@1 eq := a_{10}=3\times10-1={=W.a10}

poll k2 after=b5 choice wait=45
> 这个不等式的解集是哪一个？
opt A {=W.s}
opt B {=W.s2} why=把不等号方向弄反了
opt C {=W.s3} why=忘了开口方向
+ 选对了。
- 再看看开口方向。
= 正确的是 A，{=W.s}。
```

编译规则（模型写的课里都是错误）：

- **P1**：`expect` 必须是槽位（数值、集合、区间事实），或在通用档里是一条 `ok` 的断言的值；`open` 的值不能当期望答案；通用档里 `dual` 不是 `agree` 时，答案那个量也不能（修订 1）——判错一个算对了的学生比不问更糟。
- **P2**：问题句（`>`）和提示句（`-`）里不能出现期望值——既不能有这个槽位，也不能有与它相等的数（复用 `_known_numbers` 的折叠）；揭晓句（`=`）必须含期望值。
- **P3**：期望值在 `after=` 那段之前的讲稿和板书里不得出现。
- **P4**（choice）：2–4 个选项，全是槽位或 `ok` 值；内核判定恰好一个与期望相等，其余两两不同；每个错项必须有 `why=`，`why` 里不许有数。
- 一课 1–4 个 poll；方案里每个 poll 对应一段。

契约：`Lesson.polls[]` = `Poll{id, after, kind, wait_ms, ask:[Utt], right:[Utt], hint:[Utt], reveal:[Utt], opts:[{letter, tex, spoken}]}`；**期望值和每个选项的对错只在服务端课程包里**，下发给页面的 `lesson.json` 去掉（`GET /api/lessons/{id}` 出口处裁剪），学生在开发者工具里看不到答案。**`right` 与 `reveal` 两组句子也一并裁掉**（修订 10）：按 P2 揭晓句必须含期望值，答对句通常也含，它们的 `say` 文字和音频文件名一旦随 `lesson.json` 下发，答案就泄露了。页面只拿到 `ask` 和 `hint`（P2 保证这两组不含答案）；判分后服务端在 `poll.result.utts` 里把要播的那组句子（含 op、字时、音频 URL）随结果下发。这两组句子的音频文件名用 `sha256(课程 id + 句子 id + 服务端随机盐)` 的前 24 位，不可从课程包推出；`GET` 课程包的出口函数和课程音频目录列表都不暴露它们。choice 的板上卡片是 `OpPoll`（题干 + 选项框，题干写完才可点）。

#### 运行

```
播放器：after 段最后一句播完 → 播 poll.ask → 状态 polling（倒计时 PollTimer、开麦不用打断、输入框、选项可点）
  学生说话 / 打字 / 点选项 ──► reply{poll, text?, pick?, via: speech|typed|tap}
  服务端 judge（确定性）──► poll.result{poll, outcome, play}
     right    → 播 right 句 → 继续主轨
     wrong    → 第一次：播 hint 句，重新计时；第二次：播 reveal 句 → 继续
     unclear  → 播固定句「你能说一下算出来的数吗？」，重新计时（不算一次 wrong）
     question → 照提问流程回答（ruling / live.utt / turn.end），回来后重新进入同一个 poll
  倒计时到 ──► poll.timeout{poll, n} → 第一次 hint，第二次 reveal
  同一课连续两个 poll 都超时 → 后面的 poll 只播 ask + reveal，不再等（TEACH §5.3 第 5 步「降低提问频率」）
  输入框非空 → 页面本地冻结倒计时（不上行）
```

判分器 `live/judge.py`：

1. 选项：认 `A–D`、`Ａ–Ｄ`、「选二」「第二个」；再把作答与各选项的读法比对（`live/brain.py` 的 `read()`）。
2. 数值：从文本抽数，支持阿拉伯数字、小数、分数「三分之二」、根式「二倍根号六」、负数、「度」、「派 / π」（复用 `compiler.zh_number`、`fold_numerals` 和 `tts/timing.py` 的数字读法表反向），转成 SymPy 有理数 + 根式与期望精确比较；小数作答按有效数字容差（期望 √6/3，说「零点八二」算对）。
3. 集合与区间：「一和三」「x 大于一小于三」转成集合 / 区间比较。
4. 读不出数，或有疑问词（`brain.py` 的 intents）→ `unclear` 或 `question`。`unclear` 优先于 `wrong`：拿不准就追问，不判错。
5. 结果只在会话内存；日志只记 `poll id + outcome`，不记作答原文。
6. 断线时（`FailoverVoice`）页面没有答案，也没有 `reveal` 句（修订 10），不判分：等倒计时到点播页面内置的固定句「这道题我们连上以后再对答案」，继续主轨，`outcome = skipped`；重连后不补播。

### 3.5 边备边播（v0.6）

- ingest 出锚点索引后立刻生成并配音 `b0`，SSE 推 `stanza.ready{stanza:"b0"}`，页面可以先播（新题首音从「几分钟」降到「几秒」）。
- `script@v2` 改成流式请求；每看到下一个 `stanza` 行，就把「模型层 + 已通过的各段 + 这一段 + 临时的 `qa _fallback`」编译一次（编译器 `partial=True`：跳过规则 6 和 `qa` 结构检查）并核验；通过就配音、烘焙、推 `stanza.ready`，页面用 `appendEntry` 接到时间线末尾。
- 某段不过：只对这一段修复 ≤ 2（带前面各段作上下文）；仍不过就停在上一段、插固定收尾、课程 `ready` 并记 `warnings`。**已经播出的段永远不收回。**
- **`poll` 跟着它的 `after` 段一起写、一起编译**（修订 11）：提示词要求模型把 `poll kN after=bM` 块紧接在 `stanza bM` 之后输出；逐段编译时 P1–P4 只依赖已通过的段和事实表，可以就地检查；通过后与 `bM` 一起推 `stanza.ready`。原稿「poll 最后写」的问题是：播放常常比备课快，`bM` 播完时 poll 还不存在，提问就被跳过了。若某个 poll 编译不过，丢掉这个 poll（`warnings` 记 `poll_dropped`），不阻塞后面的段。
- 全部段通过后再完整编译一次（规则 6、`qa`、poll 的「一课 1–4 个」与方案对应）；问答分支在最后写，不阻塞开讲。
- 播放追上备课时：播 `_filler`（或固定的「我们稍等一下」），`tutor.state{state:"thinking"}`。

### 3.6 备课 harness（2026-12，默认引擎）

上面 §3.2、§3.5 写的是**旧管道**：fig → scheme → [dual] → 一次流式请求写完整课，再逐段切开检查。2026-12-12 起默认引擎是 `harness+fallback`（`LT_PREP_ENGINE`，`prep/config.py`）：同样的 fig、scheme、dual 步，讲稿改成**每段一次调用**（`stanza@vN`）、问答分支单独一次（`qa@vN`），修复只带本段，所有调用走一份按 step 记账的预算；另有审题卡片（A，task 模型）、步骤产物缓存、只记录的参考审查（F）。§3.5 的契约（`on_unit` → `stanza.ready`、推出去的段不收回、poll 跟着它的 `after` 段、整课编译最后做）不变，播放器那边没有改。

通用档没有模型层的那条路（`!unsupported`、模板图修不好，§2.6.3）在旧管道里仍整课一次写完、一次推出（calc 随讲稿来，第二路读题只能在整课编译后做）；harness 下先多问一次通用档模型层（calc），第二路读题在课纲之后、第一段之前做完，所以也按段推出。

设计、步骤契约、和设计不一样的地方、每一阶段的 `--real` 数据都在 **`docs/PREP-HARNESS.md`**（§3 步骤与契约、§6 预算与失败、§9 分阶段落地、§11 落地状态）。旧管道（`stream.py` 的整课流式请求、`script@vN`）在 harness 成为默认后**再留一个版本**：harness+fallback 在 harness 第一段推出之前崩溃时还要用它，`LT_PREP_ENGINE=legacy` 也还能选；下一个版本（第 5 阶段验收通过、用户试听认可之后的那次发布）删掉 `stream.py` 里 `_Run.go` 的整课请求和 `script@vN` 的调用，`generate.write_general` 的整课写法同时只留给 harness 的两种退路（课纲丢掉、harness 自己崩溃），见 PREP-HARNESS.md §11 第 24 条。

---

## 4 板面引擎

### 4.1 决定：扩展 SVG 运行时，不换 Canvas 2D

| 考虑 | Canvas 2D（规格 RENDER 的路线） | 扩展现有 SVG 运行时 |
|---|---|---|
| 已有资产 | 五个图渲染器（`solid3d` `plot2d` `chem` `pedigree` `mol3d`）、表格、材料标注全部是「纯函数出 SVG 字符串」（`figs/registry.ts`），换 Canvas 等于重写；3D 图的拖动旋转也要重写 | 原样保留，新块按同一个 `FigRenderer` 契约加 |
| 公式 | 需要 KaTeX → foreignObject → 位图，规格自己列出 WebKit 字体失效、画布污染、`\text{中文}` 空白（RENDER §28、OPS §19.1） | MathJax 4 直接出 SVG 路径，矢量、DOM 无关、Node 可跑（`typeset.ts`） |
| 遮罩揭示 | 需要 `PixelGate` 把抗锯齿遮罩变成整像素裁剪、跨帧累积（RENDER §16） | SVG `<mask>` + `stroke-dashoffset` 天然单调、无锯齿，每帧只改一个属性 |
| 确定性 | 每帧重画，要位图缓存（RENDER §21）、帧预算看门狗 | 板面是可听时钟的纯函数；拖进度、暂停、打断、重放都只是改时钟 |
| 规模 | 适合上千元素的无限画布 | 一节课几十到两百块；超了用 `content-visibility: auto` |
| 测试 | 需要像素比对 | 版面是纯数据（`layoutColumn` 在 Node 里跑），加 `layoutDigest` 快照；Playwright 截图照旧 |
| 风险 | 数周重写、全部基准截图重录 | Safari 上 mask + dashoffset 的重绘开销要实测（§11.1 R4） |

**结论：扩展 SVG。** 规格的「像在写」五要素（RENDER §0）全部可以在 SVG 上实现（§4.2）；Canvas 路线带来的正是我们没有的那些问题。若以后真遇到 SVG 性能瓶颈，退路是「写完的块栅格化成 `<img>`」（局部、按块），不是换引擎。

### 4.2 从规格学来的效果在 SVG 上怎么做

| 效果 | 规格出处 | 我们的做法 | 里程碑 |
|---|---|---|---|
| 手写字体按书写系统选 | OPS §5.3、RENDER §11 | 霞鹜文楷屏幕版（OFL，已在用，含拉丁字形）为主；可选一个 OFL 拉丁手写体（npmmirror 的 `@fontsource` 包）只用于纯拉丁词元；按码点切段；日韩不做。排版前先等字体（已有，`measure.ts`） | 已有 / v0.8 可选 |
| 字体度量定行高 | OPS §5.3、RENDER §11.3 | 文楷屏幕版 `upm 2048, hhea 1900/−500` → `lineH = q4(nat × 1.15)`，替换 0.88 / 0.24 / 0.34 经验值 | v0.6 |
| 断行与禁则 | OPS §5.7、RENDER §12 | `breakLines`：码点 → 字素（`Intl.Segmenter`）→ 揭示单元 `inkUnits`（拉丁词、`3.14`、`don't` 各一个；CJK 一字一个）→ UAX #14（`linebreak@1.1.0`，MIT）→ 中文行首 / 行尾禁则 → 贪心填行；数学段是不可断的整体 | v0.6 |
| 按角色的间距 | OPS §4.2 | `SPACING[role] = [上, 下]`：`headline [24,12]` `derive [10,6]` `remark [6,4]` `conclusion [14,10]` `term [8,8]` `math [12,8]` `fig [16,12]` `tab [16,12]` `poll [14,10]`；块间距 = `max(上块下距, 本块上距)` | v0.6 |
| 假笔迹遮罩揭示 | RENDER §15 | `sweep.ts`（纯函数）：每个揭示单元一段折线（拉丁「一峰一谷」：大写与 `bdfhklt` 和数字峰高 0.68，`gjpqy` −0.14，其他 0.42，谷 0.06；CJK 五点 N 字，抖动用码点 × 2654435761 的乘法哈希）；整行首尾相连成**一条**路径并记下每个单元的弧长区间；`<mask><path stroke-width=行高×2 pathLength=总弧长 stroke-dashoffset=…/></mask>`，每帧只改 dashoffset；遮罩里再套前沿裁剪矩形 `sweepFront`（宽 = 笔尖 x），防止之字形先露出右边的字。写完立即去掉 mask | v0.6 |
| 公式按字形块揭示 | OPS §6.5 第 6 步、RENDER §18 | 不扫像素：遍历 MathJax 输出树累计 `transform`，取每个字形路径的控制点包围盒，按 x 排序、间隙 > 0.15 em 断块，得到 `MathSvg.glyphRuns`；遮罩同上，每块一段五点折线，每块 90 ms | v0.6 |
| rough 手绘、双遍、线宽抖动 | OPS §4.4、RENDER §10 | `figs/sketch.ts`：`strokes(seed, compose, pen)`；rough.js generator 每遍新选项（`seed = nonZero(seed + u)`、`disableMultiStroke`、`preserveVertices`）；贝塞尔按 Wang 公式展平（ε = 1/12 px，坐标 q10）；首尾 < 0.05 的折线并成一笔；沿弧长每约 80 px 一档、±8% 线宽（LCG 1664525 / 1013904223）；第二遍线宽 ×0.85、透明度 ×0.65，描完第一遍再描第二遍；粗糙度表：曲线 0.4、轴与网格 0.6、弧 0.8、普通 1、圈 1.3（bowing 1.5）、下划线 1.6（bowing 2），`min(w,h) ≤ 40` 的矩形 / 椭圆 ≤ 0.6；**数据曲线（函数图的曲线、分子球棍）不手抖** | v0.6 |
| 箭头一笔画完 | OPS §4.5 | 杆 → 翼 1 → 回尖 → 翼 2，翼长 `clamp(杆长 × 0.25, 8, 16)`，夹角 30° | v0.6 |
| 笔尖 | RENDER §14 | `pen.ts`：位置 = f(时钟)，不存状态。找到此刻唯一在写的「要笔」op（烘焙保证只有一个，§5.2）；前 `clamp(距离/1.8, 60, 120)` ms 从上一个 op 的终点飞过来（线性 + 抛物线抬起 `6 × (字号/22) × 4f(1−f)` px，透明度 0.65）；其余时间在扫笔路径 / 描线上，弧长 = 总弧长 × `ease(进度)`；空闲 > 120 ms 隐藏。屏幕恒定 24 px；`reducedMotion` 时不画 | v0.6 |
| 列流、翻页、两列并排 | OPS §4.7、RENDER §7 | 单列 560 保留；v0.6 加 `page`：页高 = `clamp(视口高 − 48, 560, 1600)`，满页换新页，stanza 开头可 `@0 page`；v0.8 宽屏（≥ 2×560+48）两页并排；每页顶部重钉本页引用的图（「图一直可见」是我们的特色，GAP-B §2 第 11 条）。**v0.8 之后改成画布**：不再翻页，每个布局页是画布上的一栏（x = n × 608），原题卡片在第 0 栏左边；图的复本只在原图不在旁边时显示（[`handoff/CANVAS.md`](handoff/CANVAS.md)） | v0.6 / v0.8 |
| 相机跟随 | RENDER §8.4、§8.6、§8.7 | `BoardView.follow`：活动块越出视口 15%–85% 才滚；用户滚动 / 拖动后 300 ms 内不自动滚并置 `tracking = false`，出现「回到当前」按钮；新内容出现且停手 300 ms 后恢复；遮挡边距读 `data-lt-cover` 元素（底部回答框、操作坞）；不做缩放与惯性。**v0.8 之后**由画布镜头取代（`camera.ts` / `canvas.ts`）：按栏跟随、平移和缩放（τ 87 ms）、拖动惯性、双指 / ctrl+滚轮缩放，按钮改为「回到书写处」，另有「全图」；`mat.mark` 在原题卡片可见且不小于适配缩放的 45 % 时不动镜头（[`handoff/CANVAS.md`](handoff/CANVAS.md)） | v0.6 |
| 上屏提前量 | RENDER §6.3、§6.6 | 板面时刻 = `clock.now() + (rafTs + period − performance.now())`，`period` 由 `FrameCadence`（8 样本中位数）给；只用于画板，不用于音频排程 | v0.6 |
| 行内标注 | OPS §5.8、RENDER §17.6 | `shade` 矩形 (x−3, y−1, w+6, h+2) 透明度 0.55 画在字下；`ring` 椭圆宽 = 区间宽 + 左右留白（默认 9，紧邻空格时 `clamp(空格宽 − 2, 2, 9)`），高 = 行高 + 8；`rule` 从 (x, y+h−2) 到 (x+w, y+h−1) 微斜；种子 `hashSeed(op.id + "#" + r)`；在被标注的最后一个揭示单元写完后，再用一个单元的时长画出。行本身是蓝色时强调改橙 | v0.5（静态）/ v0.6（揭示时机） |
| 小部件分阶段揭示 | RENDER §20 | 表格：框线 → 表头 → 单元按顺序；选择题卡片：题干前 50%，选项框与文字后 50% 依次（OPS §13.1） | v0.5 / v0.6 |
| 读屏 | RENDER §23 | 块完全揭示后加入视觉隐藏的 `<ol aria-live="polite">`；公式和槽位读**内核给的中文读法**（编译器在 op 上带 `spoken`）；通用档的字面公式也由内核读：核验层已经把它解析成白名单树，`func_read.expr_spoken` 照同一棵树出中文读法，随 `Op.spoken` 下发；解析失败的公式读「公式」加原始 LaTeX。**不用 MathJax 自带的 speech-rule-engine**：仓库里的 5.0.0-rc.4 只带 af / ca / da / de / en / es / euro / fr / hi / it / ko / nb / nemeth / nn / sv 的规则表，没有中文（修订 12，2026-12-11 查 `node_modules`） | v0.6 |
| 主题 | RENDER §25 | 颜色从 TS 常量抽成 `BoardTheme`（键 `ink accent red blue green amber dim`），CSS 变量对应；暗色 v0.8 | v0.6 |
| 减弱动态 | RENDER §26.2、§28 | `prefers-reduced-motion` 时块进度 > 0 即整块显示，不画遮罩与笔尖 | v0.6 |
| 几何指纹 | OPS §4.6、TIMELINE §14–§15 | 不上线、不持久化；只做测试工具 `layoutDigest(ColumnLayout)`（量化后 FNV-1a 32），对每节金样课存快照，版面意外变化时测试失败 | v0.6 |
| 公式位图、位图缓存、PixelGate、几何回报、回放重建 | RENDER §16、§18、§21；TIMELINE §16–§19 | 不做（§4.1） | — |

### 4.3 块种类与渲染器：模板图和通用块并存

```
lesson.json ─► collectItems ─► layoutColumn（纯函数，Node 可跑）─► Block[] ─► BoardView（SVG DOM）
                                   │                                         │ 每帧：opProgress(now)
   Block.kind:                     │                                         ▼
   text / math / tab / poll / pic  │                        共享内核：sketch.ts（手绘）、sweep.ts（遮罩）、pen.ts（笔尖）
   fig ─► figs/registry.ts ────────┘                        共享样式：BoardTheme、SPACING、REVEAL_COST
          solid3d plot2d chem pedigree mol3d   （模板，内核精确数据，数据曲线不手抖）
          calc(height 0) line1d diagram         （v0.5）
          plane2d                               （v0.8）
```

- 每种图仍是 `FigRenderer{height(fig, used), svg(fig, state, view), placed(ents)}`；新图种只加文件和登记表一行。
- 模板图的数据（坐标、曲线、配平、系谱、键角）全部来自内核，客户端只做投影、映射、排版——不因 v0.6 的手绘升级而改变（升级只作用于轴、辅助线、框、标注、示意图）。
- 一个 stanza 里模板图与通用块可以混用：例如通用档的课里，函数部分用 `plot2d`（槽位，已核验），数列部分用 `calc` + `tab`。

### 4.4 改写、擦除、换页与「纯函数」

`swap` / `wipe` / `page`（v0.6）看起来是可变操作，但板面仍是时钟的纯函数：t 时刻的板面 = 所有 `Op.t ≤ t` 的操作按时间顺序作用的结果，版面在整课排版时一次算好：

- `swap #tag`：块的高度预留为 `max(旧, 新)`；t 时旧内容 120 ms 淡出，新内容按自己的 `dur` 写出；之后的块不移动。
- `wipe #tag`：t 时淡出，空间保留到本页结束（不回收，避免下方跳动）。
- `page`：t 时新开一页，旧页整体滑出；拖回 t 之前，旧页回来。
- 擦除不影响 `poll` 卡片的作答状态（那是会话状态，不是 op）。

---

## 5 时间线

### 5.1 提示点与字级时间（字符偏移，不是词号）

规格把板书锚到「第几段话的第几个词」，要求「拿去合成的文本 = 拿去数词号的文本」，并在服务端复刻客户端的分词（TEACH §6.3.2）。我们的提示点 `@n` 编译成 `Op.at` = 最终 `Utt.say` 里的字符偏移；TTS 的字 / 词边界对齐到讲稿的字符上（`tts/timing.py` 两边做同样的折叠）；烘焙时 op 的开始 = 第一个越过 `at` 的字的开始。三级字时（引擎 > 识别对齐 > 按字插值）保持不变。好处：不依赖 TTS 的分词，插值时也有确定的时间。

### 5.2 烘焙：书写时长与一支笔（v0.6）

`bake.py`：

1. `REVEAL_COST` 按动作种类给理想时长与下限（取 TEACH §7.2 / TIMELINE §0.3 的常数）：文字每揭示单元 120 ms、下限 60 ms；公式每字形块 90 ms；形状按内核给的相对描线长度分配，最短 400 ms，有标签时标签占 30%；表格、选择题卡片按文字占比（表格 0.7、选择题 0.5、数轴 0.4、函数图 0.35）；高亮 240 ms；单块理想上限 8000 ms（下限优先）。
2. `pen_queue(ops)`：要笔的 op（`text` `math` `tab` `poll` `fig.show`（含描线的实体）`fig.mark` `line.mark` `swap`）按 `t` 排序；每个的开始 = `max(自己的 t, 上一个要笔 op 的结束 + 80 ms)`（80 ms 留给笔飞过去）；推迟量 > 1500 ms 时 `dur` 压到 `max(下限, dur/3)`，> 4000 ms 压到 `max(下限, dur/6)`（RENDER §14.5 的 3× / 6× 搬到离线）；板书行仍受「最多超出句末 350 ms」约束，冲突时压缩 `dur`。不要笔的：`fig.pulse` `fig.view` `mat.*` `fig.meas`（淡入）。
3. 编译期节奏检查（`boardscript/lint.py`）：同一句里 ≥ 3 个写字类动作时间重叠，或某行板书在句末之后还要 > 1500 ms 才写得完 → 「板书比语速快太多，请拆到下一句」；同一提示点上 > 2 个写字类动作 → 错误（TEACH §7.3 第 2 条）；单句烘焙后 > 20 s 告警。模型写的课里这些是错误，进修复。

结果：同一时刻最多一个块在「写」，笔尖有唯一位置；全部离线、确定、可在 pytest 里测。

这一节会改变所有课（包括精确档 p01–p06）的 `Op.t` / `Op.dur`（修订 15）。WP6-I 用 `golden_check.py --mask-timing` 先证明除时间字段外不变，再重写 `fixtures/golden/*.lesson.json` 并生成 `fixtures/golden/v06-timing.sha256`；重定基线的差异（每课每个 op 的旧 / 新 `t`、`dur`）写进 `docs/handoff/V06-WP6-I.md`，`check_reveals.py` 在新基线上全过。

### 5.3 可听时钟修正（v0.6）

`clock.ts` 的 `AudioClock`：

- `OutputLatency`：`outputLatency` 必须是正有限数且 `|v − 512/sampleRate| ≥ 1e−9`（丢掉 WebKit 的占位值，AUDIO §23）；否则若 `getOutputTimestamp()` 可用，延迟 = `currentTime − (contextTime + (performance.now() − performanceTime)/1000)`，夹到 [0, 0.4] s；再否则 `baseLatency`；最后缺省 0.025 s。每 1000 ms 至多重估一次。
- `syncMs`：用户手调偏移 [−300, 300] ms，步长 10，存 `lt.pref.syncMs`；**只加在板面读数上**，`pos.ms`、`halt.ms` 上报不含它（AUDIO §34 第 13 条：偏移不能带进上报）。
- 上屏提前量 `FrameCadence`（§4.2）。
- 测试：假 AudioContext，`outputLatency = 512/24000` 时被丢弃；时间戳法夹到 0.4；偏移夹取；上报不含偏移。

### 5.4 打断与截断

| 轨道 | 打断时 | 恢复时 |
|---|---|---|
| 主轨（预制课） | `halt{by, utt, ms}`；音频 15 ms 淡出（v0.7，替代今天的硬切）；板面停在此刻 | 从被打断那句的**句首**重播：时钟回到句首，这句的板书随时钟回退后重新写出（已有，学生重新听到完整一句） |
| 回答轨（临场回答） | 没开始的句子整句丢弃（已有） | — |
| 回答轨（v0.8 流式） | 按 `stream` 丢弃在途音频；服务端取消生成与合成 | — |
| polling | 打断不适用（导师没在说）；学生说话直接是作答 | — |

v0.6 起 `live.utt` / `ruling` / `turn.end` 带 `turn`；页面丢弃 `turn` 小于当前的回答句，`Player.appendUtt` 只在 `beginAnswer` 之后接受句子（GAP-B §3.17：防止被打断的旧回答的迟到句子接进新回答）。服务端在新的 `ruling.commit` 时取消上一轮在途生成。旧回答还没发出第一句时，新问题和旧问题用「；」拼起来一起答（TEACH §5.6）。

### 5.5 倍速（v0.6）

`speed ∈ {1, 1.25, 1.5}`。预制课：备课时用 TTS 的速度参数多合成需要的档（缓存键已含 `@<speed>x`），各自 `bake` 出一套 `times / op.t / op.dur`，课程包多 `lesson@1.25.json` 等；切档时按「当前句 + 句内比例」映射位置。不做客户端变调或时间伸缩（SoundTouch 是 LGPL、Rubber Band 是 GPL；`AudioBufferSourceNode.playbackRate` 会变调）。临场回答用当时的 `speed` 合成。规格的做法是「板书按倍速压缩、TTS 服务端变速」（TEACH §6.3.5），效果一致。

### 5.6 重放

板面是时钟的纯函数，重放 = 时钟回到 0；拖进度条、点 stanza 跳转 = 改时钟；切后台回来 = 按此刻时钟重画（已有）。不需要规格的回放模式、几何确认与 15 s 回放超时（TIMELINE §19–§20）。临场回答不落盘（未成年人数据最少化），重放时不出现。

### 5.7 流式回答的时间（v0.8）

- 回答句编译通过就立刻发 `live.utt`：`audio = null`、`dur` 和 `times` 是插值估计，`stream` 是流号；随后二进制音频帧，再 `live.times{utt, times}`（引擎给出字时后整体替换），最后 `live.sealed{utt, dur}`。
- op 的 `t` 由覆盖字符 `at` 的那段 `times` 算出；`live.times` 到达后重算**还没开始**的 op，正在写的 op 只延长不缩短（规格 PROTO §7.2 的规则）。
- 回答轨上流式条目的时钟由环形 worklet 回报的已播样本数外推（`AudioClock` 加「外部来源」模式，只用于流式条目），主轨不变。

---

## 6 实时语音

### 6.1 链路

```
上行（v0.7）
 getUserMedia{echoCancellation, noiseSuppression, autoGainControl}
   → tap.worklet.ts（常驻，16 kHz Int16，512 样本 = 32 ms 一帧，transferable）
   → frames.ts：step(frame, ctx) → Action[]（纯函数，副作用在外）
        ├ levelMeter / voiceBars（回声门没确认前清零）
        ├ echoGate（播放中）
        ├ levelVad ──热升级──► sileroWorker（Dedicated Worker，onnxruntime-web）
        ├ gate（closed / open / tail）+ preRoll（27 帧）
        └ micPolicy（唯一决定是否上行的地方）
   → 整句路径：WAV 一帧（v0.4 原样，给只支持整句的 stt）
   → 流式路径：utter.open → PCM 帧 → utter.close（服务端流式识别）
下行
 主轨：AudioEngine 解码整段文件，按 AudioClock 排程（不变）
 回答轨（v0.8 流式）：二进制帧 → streamClip → ring.worklet.ts（30 s 环）→ 扬声器
```

### 6.2 采集与 VAD

| 项 | 做法 | 规格出处 |
|---|---|---|
| 采集 | 先试 `new AudioContext({sampleRate: 16000})` 让浏览器做高质量重采样；抛错（Firefox 接 MediaStream）时退回设备采样率 + 自写抽取：48 k → 16 k 用 3:1 多相 FIR（31 阶），44.1 k 用分数位置插值前加同一低通（常见做法只有三点平均，8 kHz 处仅 −3.5 dB，AUDIO §34 第 7 条）。开课时起，整节课不关；麦克风静音只停上行、不关设备 | AUDIO §6、§7 |
| 能量 VAD `levelVad` | 64 帧环；噪底取 20 分位，只在没人说话且无连续超阈时学；开阈 `max(3e-4, 噪底 × 3.5)`，播放中 × 3.8；关阈 噪底 × 2；起 2 帧、落 13 帧。取代今天的 `RmsGate`（EMA 噪底）和 `Endpointer` 两套阈值 | AUDIO §11 |
| 神经 VAD `sileroWorker` | Silero v5（`silero_vad_v5.onnx`，2.3 MB，MIT）在 Dedicated Worker 里用 onnxruntime-web（MIT）跑；输入名运行时读 `session.inputNames`；RNN 状态 [2,1,128]；队列 ≤ 3 帧，超出丢帧后 reset 状态（常见做法在主线程「单飞」丢帧，AUDIO §34 第 11 条）；阈值：空闲 0.35 / 0.25、最短 4 帧，播放中 0.5 / 0.25、最短 9 帧，结束容忍 7 帧；门关着时才从 `levelVad` 热升级（不把一段话劈成两半）；SIMD 探测失败（`WebAssembly.validate` 一个 v128 小模块）则一直用 `levelVad`。不再用 `@ricky0123/vad-web` 的 `MicVAD`（它不知道导师是否在播放，阈值固定） | AUDIO §12、§13 |
| 加载 | 进课页就预加载；串行锁 + 跨课缓存（Cache Storage）；两段超时 15 s / 60 s；资源同源放在 `/voice-models/`，构建时从 node_modules 复制（`onnxruntime-web` 的 `ort-wasm-simd-threaded.wasm` 约 14.8 MB、压缩后约 3–4 MB；模型 2.3 MB）；CSP 加 `wasm-unsafe-eval`。不做「先下载一个 worklet 包再丢掉」那一步（AUDIO §34 第 10 条） | AUDIO §12.3–12.8 |
| 设备变化（修订 14） | 监听 `navigator.mediaDevices` 的 `devicechange` 和采集轨的 `ended`：输入设备被拔掉 → 用缺省设备重开采集（同一个 worklet，`preRoll` 清空），失败则 `micState = off` 并出麦克风卡片；输出设备变化（插拔耳机、蓝牙连上）→ 重新判断耳机模式、按新设备哈希重载或重学回声耦合系数（§6.4 第 4、7 条）、重做时延对齐。不做采集窗口与路由探测（`MicWindow`、`RouteProbe`），只做这两个事件。本文初稿漏了这一项：回声门按输出设备记耦合系数，换了设备不重载就会用错系数 | AUDIO §8、§9 |

### 6.3 语音门与预录

- `gate`：`closed` → `open`（开门先补发 `preRoll` 再发实时帧）→ `tail`（说完后再送：神经 7 帧、能量 1 帧）→ `closed`。
- `preRoll`：`Int16Array(27 × 512)` 环（≈ 864 ms）；门关时积累，但播放中且回声门判定「不像人声」的帧不进（免得补发回声）。今天录音从 `asr.start()` 才开始、还要先等新 worklet 起来，学生的第一个字很可能丢了（GAP-L V7），这是 v0.7 首先要修的。
- 导师停播后 13 帧内忽略输入（回声尾巴）；手动打断后门强开 94 帧（≈ 3 s，`forceOpen`），期间没检测到人声到期关。

### 6.4 回声：常见做法哪里不好，我们怎么做

**规格的分析**（AUDIO §15.6、§34 第 1–5、19 条；TEACH §21 第 1 条）：常见做法外放时靠「回声耦合能量门」判断真打断——参考电平取播放器**最近 250 ms 输出电平的最大值**，不做时延对齐；耦合系数取比值的 **90 分位再乘 1.4**；外放笔记本耦合约 0.4 时阈值 ≈ 0.56 × 导师电平，**学生要和导师差不多响才打得断**；一节 2.5 分钟的课里学生开口 **18 次被拦下**，「随时打断」退化成「按空格打断」；每节课第一次播放的前约 1 s（不足 32 个样本）完全打不断；打断复检判为回声后**清空重学**，又是 1 s 打不断；门控模式下疑似开口**不压低**音量，最需要压低的场景反而没用。

**我们的做法**（`apps/web/src/voice/echoGate.ts`）——关键是**我们有精确的回声参考**：主轨音频是事先烘好的整段文件，`AudioEngine` 精确知道每个 ctx 时刻排的是哪个 buffer 的哪个样本。

1. **精确参考**：`AudioEngine.preload` 解码后顺手算该 buffer 的 32 ms 一格 RMS 包络（`Float32Array`，一节课几百 KB 以内），挂在 utt id 上；参考 `ref(t)` = 包络在「此刻扬声器正发出的位置」的值 × 当前增益（用户音量 × `dip` 系数）。位置由 `AudioClock` 给，**不取窗口最大值**。流式回答（v0.8）由环形 worklet 每 4 个量子回报 `outLevel`。
2. **时延对齐**：每次播放开始后的前 2 s，在 0–300 ms 内对麦克风 RMS 包络与参考包络做互相关取峰得到 d，之后用 `ref(t − d)`。
3. **耦合系数**：只在「不响」的帧上学 `mic / ref`，取 **75 分位**，裕量 **1.2**，阈值下限 0.004；512 ms 窗口里 ≥ 10 帧响 = 确认，≥ 2 帧响 = 可以 `dip`。
4. **按设备记住**：按输出设备（`enumerateDevices` 的 `audiooutput` label 的哈希，不存原文）把耦合系数存 `localStorage`，下节课第一句就能打断。
5. **复检不清空**：确认打断后导师一停，跳过 5 帧、测 10 帧，均值 < 开门时 0.3 倍 → 判为回声，耦合 × 1.25（不清空重学）。
6. **门控模式下也压低**：`dipOk` 首次为真就 `dip` 到 0.2；`quiet` 或 1 s 未确认就恢复；`dip` 无续命 0.8 s 自动恢复（今天靠 `vad.end` 才恢复）。
7. **浏览器 AEC 照开**（`echoCancellation: true`），声学门是第二层；检测到耳机输出（设备名含 headphone / 耳机 / AirPods 等，或用户在设置里勾选）时跳过声学门。
8. **文本层回声判定**（`voice/echo.py`：转写与正在播的句子模糊子串匹配 ≥ 0.6，疑问词豁免）保留作最后一道。
9. 被拦下 608 ms 仍未确认 → 打断键上方提示「没听清，按空格打断」6 s。

默认值：`vad` 仍默认关，直到用 `/aec-test` 在至少两台外放笔记本上测出数据写进 `docs/AEC-RESULT.md`（WP7-G）；之后改为「AEC 生效（`track.getSettings().echoCancellation === true`）且回声门已标定」时默认开。

### 6.5 打断判决、压低、手动打断

- `bargeVerdict({playing, vadKind, aec, sinceUttStartMs, gate})`（纯函数）：不在播放 → 放行；有 AEC 且神经 VAD 且距句首 < 400 ms → 拒绝（AEC 收敛期）；其余由回声门把关。
- 疑似开口 → `dip`（0.2）；确认 → 停播（15 ms 淡出）+ `halt{by:"vad"}`；未确认 → 恢复。
- 手动打断：空格（不在输入区、不在 IME 组字中：`isComposing` 或 `keyCode === 229`、非重复、无修饰键、`defaultPrevented` 为假）或按钮，300 ms 防抖 → `halt{by:"button"}` + `forceOpen`。补上今天缺的 IME 判断和防抖，按钮获得焦点时空格也要生效（GAP-L V12）。
- `micPolicy(link, paused, micReady, muted, playerState) → {uplink, why}`：唯一决定是否上行的地方；`polling` 时上行（不需要打断）；结果变化才记一行日志。

### 6.6 播放

- 主轨：`AudioEngine`（`AudioBufferSourceNode` 按 `AudioClock` 排程）不变；加两级增益（用户音量 × `dip` 系数）、停播 15 ms 淡出、`dip` 0.8 s 无续命自动恢复（v0.7）。
- 流式回答（v0.8）：`ring.worklet.ts`：30 s 环；按 `sample0` 补静音 / 去重叠（容差 8 样本，最多补 2 s）；首包预缓冲 60 ms 且**每条流复位**（不复位的话，一次欠载后每段都要攒 300 ms，AUDIO §34 第 9 条）；欠载后 300 ms；15 ms 逐样本增益斜坡；淡出停播并冻结已播毫秒；流采样率 ≠ 上下文采样率时用 `resample4`（4 阶 Hermite，不用线性插值，AUDIO §34 第 8 条）。

### 6.7 流式识别与流式合成

| | 做法 | 里程碑 |
|---|---|---|
| 流式识别 | `StreamSttPort.open(rate, language) → SttStream{feed(pcm), partials(), close() → SttResult, abort()}`。按用户定的「Anthropic + OpenAI 兼容」方向（修订 13）：实现一：OpenAI 兼容的实时转写 WebSocket（`/v1/realtime` 的转写会话，服务端增量事件给 partial，完成事件给 final）；实现二：百炼 Paraformer 实时 WebSocket（厂商协议；今天 `tts/vendor_dashscope.py` 一次性塞整段 WAV，改成边收边推）；实现三（可选，本机、无密钥）：sherpa-onnx 流式 zipformer 中文模型（Apache-2.0，模型从 ModelScope / hf-mirror.com 拉）。**每个联网实现都必须配一个按该协议公开文档写的线格式 mock**（`provider_mock.py` 里的路由，或 `testing/mock_<厂商>.py`），握手、音频帧、增量与完成事件、错误帧都要覆盖；没有线格式 mock 的实现不进里程碑验收、在设置页标「实验」且缺省不可选。所有实现的交接文档写明「未在真实服务上验证」，直到用户配了密钥跑过 `eval_run.py --real`。连接不支持流式时，整句识别路径（`utter` + WAV）照旧。`asr.partial` 节流 150 ms；partial 连续两次相同且 ≥ 2 个字时先跑 `QaBrain.match`（纯本地），`asr.final` 命中同一分支就直接 `ruling.commit`；模型路径不提前启动 | v0.7 |
| ASR 热词 | 转写请求带本课词表（点名、函数名、物质名、术语，取自 `brain.py` 的 lexicon），≤ 200 字；OpenAI 兼容 `/audio/transcriptions` 的 `prompt` 字段 | v0.6 |
| 流式合成（只给临场回答） | `TtsPort.stream(say) → AsyncIterator[TtsChunk{pcm, words}]`；首选 OpenAI 兼容 `/audio/speech` 的 `response_format: "pcm"`（24 kHz）分块读（mock 已有该端点，WP8-A 加分块输出）；百炼 CosyVoice WebSocket、豆包 V3 SSE 是可选适配器，同样要有线格式 mock 才进验收（修订 13）；edge-tts 只出 MP3，留在整句路径。**流式只流已经编译、核验通过的那一句的音频，绝不把模型的 token 直接送进 TTS**（`answerer.py` 模块说明写死，并有测试：未编译的句子不得调用 `tts.stream`） | v0.8 |
| 预制课 | 继续用整段文件（零风险、可缓存、可跳转） | — |

### 6.8 资源与镜像

- npm 一律 `registry.npmmirror.com`（`onnxruntime-web`、`@ricky0123/vad-web` 已装在 1.31.1 / 0.0.31；`linebreak` 新装）；Silero 模型直接取 `@ricky0123/vad-web/dist/silero_vad_v5.onnx`（npm 包随附，国内可达），备选 ModelScope；构建脚本 `scripts/fetch-voice-models.mjs` 只从 node_modules 复制并校验 SHA-256，不联网。
- PyPI 走阿里云镜像（`mirrors.aliyun.com/pypi/simple`）；v0.5–v0.8 的服务端**不新增 Python 依赖**（`parse_latex` 的 lark 后端用已有的 Lark 1.3.1；SymPy 1.14.0 已有）。
- sherpa-onnx 模型（可选）从 ModelScope / hf-mirror.com，放 `data/models/`（不入库）。

### 6.9 隐私（未成年人）

- 学生音频只在内存：整句 WAV、流式 PCM 都只在 `SttStream` / 请求对象里，转写完就丢，不落盘、不进日志；只有门开的帧上传（流式上行意味着更多原始语音离开设备，设置页写明第三方识别服务的数据政策，并提供本机 sherpa-onnx 选项）。
- `poll` 作答文本、判分结果、提问原文：只在会话内存；日志只记 id、结果码、长度。
- 按设备的回声耦合系数、学习者偏好：只在浏览器 `localStorage`，设备名只存哈希。
- 每课音频摘要 `audioDigest`（误触发、拦截、手动打断次数、说完到 `asr.final` 毫秒、说完到首音毫秒）：只在本地，默认不上传。
- 课中「拍一张我的草稿」、长期记忆：不在 v0.5–v0.8 范围。

---

## 7 协议（`/ws/session`，在 v0.4 上扩展）

帧仍是 `{t, …}` 的 JSON 文本帧，加二进制帧。新字段缺省不输出（`exclude_if`），老页面与新服务端、新页面与老服务端都能互通（未知 `t` 忽略）。

### 7.1 上行

| `t` | 字段 | 说明 | 里程碑 |
|---|---|---|---|
| `greet` | `lesson_id, caps{aec, route, asr, vad}` | 已有；`caps.asr` 加 `"stream"` 取值 | 已有 / v0.7 |
| `caps.update` | `caps` | 麦克风迟到就绪、VAD 升级到 silero 后补报；重连成功后也补报 | v0.7 |
| `pos` | `stanza, utt, ms, state` | 已有；`state` 加 `"polling"`；`ms` 不含 `syncMs`；回答期间 500 ms 一次 | 扩展 v0.6 |
| `barge.onset` | `utt, ms` | 已有 | 已有 |
| `halt` | `by: vad / button, utt, ms` | 已有；打字发送也发（已有） | 已有 |
| `ask` / `typed` | `text, via` | 已有；polling 时页面改发 `reply` | 已有 |
| `resume` | — | 已有 | 已有 |
| `utter` + 1 个二进制 WAV 帧 | `id, mime, rate, ms, bytes` | 已有（整句识别） | 已有 |
| `utter.open` | `id, rate: 16000, pre_ms` | 门开时；随后的二进制帧是裸 PCM16LE、16 kHz、每帧 1024 字节，无头，属于这个 `id` | v0.7 |
| `utter.close` | `id, reason: end / max / abort` | 门关、20 s 上限或放弃 | v0.7 |
| `reply` | `poll, text?, pick?, via: speech / typed / tap` | 作答；`pick` 是选项字母 | v0.6 |
| `poll.timeout` | `poll, n` | 倒计时到点（页面计时） | v0.6 |

### 7.2 下行

| `t` | 字段 | 说明 | 里程碑 |
|---|---|---|---|
| `ready` | `session, asr, tts, model, stt?`，加 `tier`、`stream{asr, tts}` | `tier` 决定是否显示 `VetLegend`；`stream` 告诉页面能否走流式 | 扩展 v0.5 / v0.7 |
| `asr.partial` | `id, text` | 流式中间结果，只做字幕 | v0.7 |
| `asr.final` | `id, text` | 已有 | 已有 |
| `ruling` | `verdict, text, reason, qa`，加 `turn` | `turn` 每次 commit 加一 | 扩展 v0.6 |
| `live.utt` | `seq, utt`，加 `turn`、`stream?` | 通用档的句子里 op 带 `vet`，`utt.vet` 可能为 `open` | 扩展 v0.6 / v0.8 |
| `live.times` | `utt, times` | 流式句子的字级时间到了，整体替换插值 | v0.8 |
| `live.sealed` | `utt, dur` | 这句音频发完，给真实时长 | v0.8 |
| 二进制 | 头 8 字节大端：`stream` u32、`sample0` u32；之后 PCM16LE 24 kHz 单声道 | 流式回答的音频；与上行二进制方向相反，不冲突 | v0.8 |
| `turn.end` | `resume`，加 `turn` | 已有 | 扩展 v0.6 |
| `poll.result` | `poll, outcome: right / wrong / unclear / question / skipped, play: right / hint / reveal / ask / none, tries, utts?` | `play` 为 `hint` / `ask` 时页面播课程包里预烘焙的句子；为 `right` / `reveal` 时播 `utts` 里随结果下发的句子（课程包里没有它们，§3.4） | v0.6 |
| `tutor.state` | `state: thinking / speaking / idle` | 服务端在模型想、TTS 合成时报（页面已知播放态，这里只补页面不知道的） | v0.6 |
| `notice` | `code, text` | `code`：`model_fallback`（临场降级，只给类别）、`vet_cut`、`tts_silent`（`FallbackTts.degraded`）、`stt_degraded`（退到 Web Speech）、`prep_tail`（边备边播停在中途） | v0.6 |
| `error` | `code, message` | 已有 | 已有 |

### 7.3 REST 与 SSE

- `POST /api/lessons`：不变；备课 SSE 进度 `PrepProgress` 加 `step: "scheme" / "vet"`；v0.6 加事件 `stanza.ready{stanza}`（边备边播）。
- `GET /api/lessons/{id}`：出口处裁掉 `polls[].opts[].right`、期望值以及 `polls[].right` / `polls[].reveal` 两组句子（§3.4）；返回 `tier`、`aim`、`vet` 计数、`dual`。
- `GET /api/lessons/{id}/speed/{x}`（v0.6）：倍速档的课程包；不存在时 404，页面隐藏该档。

---

## 8 界面流程变化

| 位置 | 变化 | 规格出处 | 里程碑 |
|---|---|---|---|
| 首页 / 备课进度 | 进度文字加「写课纲」「核验」两步；通用档显示「这道题不在模板里，用通用讲法：能核验的步骤会标 ✓，其余标『未核验』」；`fig_fallback` 时说明原因类别 | UI §25 | v0.5 |
| 课程页左上 | `SchemeRail`：`aim` 一行 + 段列表（标题、`brief` 两行内），当前段高亮、已过的段打勾、带 poll 的段按结果着色（对 / 提示后对 / 揭晓），可点击跳转（我们比规格多的能力，保留） | UI §11 | v0.5（v0.6 加 poll 着色） |
| 板面 | 核验标记（行尾 ✓ / 「未核验」）；右上角 `VetLegend`（只在通用档）；示意图右上角「示意」；图片卡（题图裁切） | — | v0.5 |
| 板面 | 手写揭示、笔尖、手绘、翻页、跟随与「回到当前」按钮、读屏列表、减弱动态（翻页和「回到当前」在 v0.8 之后由画布取代，见下面「v0.8 之后」两行） | RENDER §8、§14、§15、§23、§26 | v0.6 |
| 板面 | `PollCard`：题干写完后选项可点（`<button aria-pressed>`），结果画勾 / 叉 | OPS §13.1、UI §14.1 | v0.6 |
| 底部 | `PollTimer` 倒计时药丸：CSS 动画 + 负 `animation-delay`（重挂载不跳），缺省 30 s，输入框非空时冻结；polling 时状态文字「该你了：说出答案，或打字」 | UI §12 | v0.6 |
| 右上 | `NoticeStack`：最多 5 条，悬停暂停自动消失 | UI §17 | v0.6 |
| 菜单 | 倍速 1 / 1.25 / 1.5；音量；同步偏移滑块（蓝牙耳机用）；都存 `lt.pref.*`，读时校验，非法回默认 | UI §8、§24 | v0.6 |
| 底部操作坞 | `Dock` + `dockModel`（纯函数，表驱动单测）：麦克风键（开 / 静音 / 不可用 / 启动中）、打断键、打字行；`voiceBars` 声纹条与 `levelMeter`（回声门没确认前清零，学生不会看到导师的声音让「自己的声纹」跳） | UI §6、§7 | v0.7 |
| 左栏 | 麦克风被拒时的卡片（「点地址栏左边的锁 → 允许麦克风」），`PermissionStatus.onchange` + `window.focus` 复查，变成 granted 自动重开 | UI §3.8、PROTO §3.3 | v0.7 |
| 全局 | 快捷键：空格（打断）、`M` 静音、`T` 聚焦输入框、`P` 播放 / 暂停，都遵守「非输入区、非 IME」；输入框 Enter 发送前查 `isComposing` 与 `keyCode === 229` | UI §19 | v0.6（键）/ v0.7（M） |
| 全局 | 首次开麦提示 `micHint`：每课一次，第一句讲完且没在采集时出现 8 s | UI §6.6 | v0.7 |
| 聊天记录 | `role="log" aria-live="polite"`；临场回答框顶部引用学生的问题（`jot quote`） | UI §10、§26 | v0.6 |
| 字幕 | 通用档里 `Utt.vet = open` 的句子在字幕末尾显示一个淡色小点 | — | v0.5 |
| 课后 | 本课小结卡：问了几次、命中几个分支、poll 对几道；只在页面内存 | UI §22 | v0.6 |
| 首页 | 聊天客户端（`apps/web/src/chat/`）：会话侧栏（置顶 / 今天 / 昨天 / 7 天内 / 更早，搜索、重命名、置顶、删除）；发出题目即建会话、**后台备课**，备好了左栏标「可以听了」、标签页标题带未读数；「开始听课」后课程页作为面板开在会话旁边（`LessonPage` 的 `embed`）；「先读一遍题目」开关（`lt.pref.readFirst`，缺省关，关着时面板从 `b0` 之后的段开讲）；会话和打字的问答存 `data/sessions.db`（`/api/sessions`）。原来的 `Home.tsx` 删除 | — | v0.8 之后（[`handoff/CHAT.md`](handoff/CHAT.md)） |
| 板面 | 画布：原题是画布上的第一张卡片，板书按栏排，镜头跟随、可拖动缩放，「回到书写处」「全图」；打字的题目在卡片上自动折行（`textPage`，引文四边形经 `TextPage.remap` 落到折行后的位置） | RENDER §7、§8、§9；UI §18 | v0.8 之后（[`handoff/CANVAS.md`](handoff/CANVAS.md)） |
| 不做 | 伴学形象、口语考试界面、余额卡、续课卡、外部接力、历史回放页、课中上传 | UI §13、§17.4、§3.10–3.11、§23、§15 | — |

---

## 9 里程碑与工作包

### 9.0 分包规则

- 每个工作包（WP）由一个代理完成，**写入的文件互不重叠**（「文件」列以外的文件只读）；需要别包的接口时先用桩，联调由负责人做。
- 每个里程碑的第一个包是「契约与文法」：先把所有新契约、生成的 TS 类型 / JSON Schema、解析器节点定下来，其余包按契约并行。
- 契约改动只经 `scripts/gen-contracts.sh` 生成（`packages/contracts/schema/*.json`、`packages/contracts/ts/index.ts`），手改生成物不算。
- 每个包都交：代码、测试、`docs/handoff/V0x-<包名>.md`（接口、实测数字、缺口）；名表检查 0 命中；`pnpm test` 不红。
- 测试只用 mock：`tutor.testing.provider_mock`（Anthropic + OpenAI 兼容 + 语音），v0.7 加模拟流式识别 WebSocket，v0.8 加模拟流式合成。
- 「输入」列写规格章节和本文章节；实现者只读这些，不读别的材料。

### 9.1 v0.5「非模板题能讲」

**交付**：任意一道题都能产出一节可播的课：模板题走精确档（不变），模板表达不了的题走通用档（`calc` + 通用板书 + 核验标记 + 课纲侧栏）。`!unsupported` 修好。

| 包 | 内容 | 文件（只有本包写） | 输入 |
|---|---|---|---|
| **WP5-A 契约与文法** | `Lesson.tier/aim`、`Stanza.brief`、`Op.vet/vet_why`、`Utt.vet`、`Run.mark`、`OpText.tag`、`OpMath.tag`、`OpTab`、`OpLineMark`、`OpPic`、`CalcScene/CalcFig`、`LineScene/LineFig`、`DiagramScene/DiagramFig`、`LessonScheme/SchemePart`、`VetBasis/Claim/VetVerdict`、`KernelPort.vet`、`PrepProgress.step` 新值、`LessonState.tier`、`Ready.tier`；解析器：`tier` `aim` `brief` 行、`calc` `line1d` `diagram` 的模型层语句、动词 `tab` `pic` `mark #tag`、`jot term/quote`、`#tag`、`chain=`、行内强调记号；`check-names.py` 的 `ROOTS` 加 `docs/GLOSSARY-V05.md`、`docs/V05-ARCH.md` | `packages/contracts/contracts/{lesson,kernel,ports,rest,session}.py`、`packages/contracts/{schema,ts}/*`（生成）、`packages/contracts/tests/test_contracts_v05.py`、`packages/board-script/boardscript/{grammar.lark,parser.py,nodes.py}`、`packages/board-script/tests/test_parse_v05.py`、`scripts/check-names.py` | GLOSSARY §1–§3、§8；本文 §2.3、§2.4.1、§3.2、§7；OPS §0、§3、§5.4、§7、§10、§11、§12.2、§15.1–15.3；TEACH §4.2、§19.1.1–19.1.3 |
| **WP5-B 内核 `calc`、`line1d`、`diagram`** | `calc` 求值（白名单扩展、事实种类 `set/interval/expr/truth`、读法、限时）；`line1d` 的窗口、刻度、集合段；`diagram` 的整图归一化与标签 8 方向选位（§2.3.3）；`engine.py` 按 kind 分派，并加 `Kernel.vet()`（薄壳，调用 WP5-C 的 `kernel.vet.run`）；`plot2d` 关键点（实零点、驻点）计算与窗口外扩（§2.4.2，修订 5）；`dual@v1` 的两份 `calc` 答案比较函数 `calc.same_answer()`（修订 1） | `services/kernel/kernel/{calc.py,calc_read.py,line1d.py,diagram.py,engine.py,func_expr.py,func_plot.py}`、`services/kernel/tests/{test_calc.py,test_line1d.py,test_diagram.py,test_plot_keys.py}` | 本文 §2.3.1–2.3.3；TEACH §19.5、§20.2.2；OPS §7、§10 |
| **WP5-C 核验层 `vet`** | `kernel/vet/`：`latex_in.py`（规整 + 预改写：下标 / 多字母名 / 已知函数占位、关系先切开两边分别解析、`\text{}` 处理、单位字母判 `unit` + `parse_latex(backend="lark")` 或自写子集文法 + 白名单树 + 小数转有理数，§2.4.3，修订 6、9）、`binds.py`（符号绑定）、`claims.py`（表 2.4.4 的判定）、`chain.py`（推导链、增根 / 失根、前提锚定 `premise`，修订 2）、单独方程按解集与依据比较（修订 3）、`sample.py`（固定种子取点）；`serve.py` 的调试端点；缓存 | `services/kernel/kernel/vet/*`、`services/kernel/kernel/serve.py`、`services/kernel/tests/test_vet_*.py`、`fixtures/vet_vectors.json`（含 ≥ 100 条「应可解析」写法） | 本文 §2.4；TEACH §20.2.3–20.2.8、§19.4 |
| **WP5-D 编译器：通用档** | `tier` 模式；规则 2G（G1–G8，含 G2 就近、G8 性质结论，修订 8）、块核验结论合成（§2.4.2，修订 4）、`tab` 表头绑定逐格断言（修订 7）、通用档 `plot2d` 的 `func` 与 `calc` 比对（修订 5）、`tab` / `pic` / `Run.mark` / `jot term` 的编译、`scheme` 一致性软规则、`#tag` 先定义后引用、`mark #tag` 引文精确匹配（规则 4 照用）→ `OpLineMark` 的字符区间；收集断言、调 `KernelPort.vet`、写 `Op.vet`；`bad` → 带行号诊断；`diagram` 的归一化在内核还是编译器：**在内核**（`DiagramFig` 已是归一化坐标） | `packages/board-script/boardscript/{compiler.py,general.py,claims.py}`、`packages/board-script/tests/test_general_*.py`、`packages/board-script/tests/conftest.py`（假内核加 `vet`） | 本文 §2.1、§2.4.2、§2.5；TEACH §7.3、§19.1.3、§20.2.4 第 9 条；OPS §15.3 |
| **WP5-E 备课路由与提示词** | 修 `!unsupported`（§2.6.2）；`write_general`；`fig@v2`、`scheme@v1`、`dual@v1`（双路形式化与比较流程，修订 1）、`script@v2`（exact / general 两种模式）、`repair@v2`；方案校验；`LessonState.tier`、`meta.json`（`tier`、`fallback_from`、`vet` 计数、`dual`）；`vet_cut` 截断；`ready.tier` 的赋值（`voice/session.py` 里只改 `Ready` 构造这一处）与 `GET /api/lessons/{id}` 返回 `tier` / `aim` / `vet` / `dual`（修订 16：初稿这两个文件在 v0.5 无人负责） | `services/tutor/tutor/prep/{generate.py,pipeline.py,store.py,scheme.py,toolchain.py}`（`MemoKernel` 透传并缓存 `vet`）、`services/tutor/tutor/prep/prompts/{__init__.py,fig.v2.md,scheme.v1.md,dual.v1.md,script.v2.md,repair.v2.md}`、`services/tutor/tutor/voice/session.py`（仅 `Ready` 构造）、`services/tutor/tutor/api/routes.py`、`services/tutor/tests/prep/test_v05_route.py` | 本文 §2.6、§2.7、§3.2；TEACH §4.3、§19.1–19.2、§20.2.5 |
| **WP5-F 运行时：通用块** | 版面：文字角色 `term/quote`、行内强调与 `MarkPath`、`#tag` 行的字符区间几何、`OpLineMark` 静态绘制、核验标记、`tab`（列宽两阶段分配：最小宽 = 最长不可断单元 + 16，余量按文字量分）、`pic` 裁切；图渲染器 `line1d`、`diagram`（`calc` 高 0）；登记表 | `packages/board-runtime/src/{layout.ts,board.ts,measure.ts,marks.ts}`、`packages/board-runtime/src/figs/{line1d.ts,diagram.ts,tab.ts,registry.ts,index.ts}`、对应 `*.test.ts` | 本文 §2.3、§2.4.5、§4.3；OPS §5.4、§5.8、§7、§10、§11、§12.1–12.2、§13.3；RENDER §17.6、§20 |
| **WP5-G 页面** | `SchemeRail`、`VetLegend`、备课进度文字、字幕的 `open` 小点；`LessonPage` 接入 | `apps/web/src/LessonPage.tsx`、`apps/web/src/Home.tsx`、`apps/web/src/lesson/{SchemeRail.tsx,VetLegend.tsx}`、`apps/web/e2e/v05-general.spec.ts` | 本文 §8；UI §11、§17、§25 |
| **WP5-H 样例、mock 场景、评测** | 手写通用档示范课 `p08`（等差数列：`calc` + `tab`）与 `p09`（一元二次不等式：`calc` + `line1d` + 一个故意的 `open` 行）；mock 场景 `series`、`ineq`、`prob`、`unsupported`、`fig_fail`、`vet_bad_then_fix`、`vet_cut`、`dual_differ`（第二路答案不同）、`chain_premise`（链头抄错题）、`mixed_text`（正文里有错数）；精确档回归工具 `golden_check.py`（`--mask-timing`）与 v0.4 基线 `v04.sha256`，**第一天、任何代码改动之前生成**（修订 15）；`fixtures/eval/general/` 12 道题（数列 3、不等式 3、概率与计数 3、三角恒等 3）各配脚本化回答；`vet_report.py`（统计 ok / open / bad、讲稿数字来源） | `fixtures/scripts/{p08,p09}.bs`、`fixtures/problems/p08_*.md`、`p09_*.md`、`fixtures/eval/general/*`、`fixtures/tools/{vet_report.py,golden_check.py}`、`fixtures/golden/v04.sha256`、`services/tutor/tutor/testing/{scenarios.py,scenarios_v05.py}` | 本文 §2、§3.2；TEACH §19.5、§19.6 |

**v0.5 验收**（全部只用 mock，`pnpm test` + `pnpm test:e2e`）：

1. `test_v05_route.py::test_unsupported_routes_without_repair`：fig 回答 `!unsupported 数列求和` → mock 日志里 fig 步骤恰好 1 次请求、0 次修复；`tier = general`；状态 `ready`。
2. `::test_unsupported_after_a_repair`：首答编译错、修复答 `!unsupported` → 转通用档，不再修复。
3. `::test_template_failure_falls_back_to_general`：模板图 3 轮修复仍不过 → `tier = general`、`warnings` 含 `fig_fallback`、`ready`。
4. `test_vet_*.py`：恒等式 `ok`；算术错 `bad` 并给出两边的值；推导链失根 `bad`、增根 `open`（`needs_check`）；带 `\approx` 的有效数字；解析失败 `open`（`parse`）；超时 `open`（`timeout`）且不判 `bad`；`fixtures/vet_vectors.json` ≥ 150 条全过。
5. `test_general_*.py`：G2「讲稿说了板上没有的数」报错；G4 前几轮报错、最后一轮放过；G5 结论与 `calc` 答案对不上报错；G6 坐标出了 `diagram` 报错；规则 1、3、4、5、6 在通用档仍生效。
6. 场景 `vet_bad_then_fix`：首答 `a_{10}=28` → 修复诊断含「[核验]」→ 次答通过；`lesson.json` 里所有 `eq` 的 `vet ∈ {ok, open}`，没有 `bad`；结论那行 `ok`。
7. 场景 `vet_cut`：修不好 → 截到上一段、固定收尾句、`notice vet_cut`、仍 `ready`；截到第一个 `solve` 段之前 → `script_error`。
8. 精确档回归：p01–p06 的 `lesson.json` 与 v0.4 基线逐字节相同（`fixtures/golden` 的哈希文件）；`check_reveals.py` 全过；`qa_vectors.json` 命中不退。
9. vitest：`line1d` 快照（开闭端、无穷端、刻度避让）；`diagram` 归一化（退化点集、负坐标、极端长宽比、标签 8 方向选位的确定性）；`tab` 列宽；核验标记；行内强调几何；`layoutColumn` 对 p08 / p09 的快照。
10. Playwright `v05-general.spec.ts`（起 mock，场景 `series`）：首页粘贴数列题 → 进度出现「写课纲」「核验」→ 播放 → `SchemeRail` 显示 `aim` 和各段 `brief` → 板上至少一个 ✓ 和一个「未核验」→ `VetLegend` 计数与 `lesson.json` 一致。
11. 评测（mock）：12 道题全部 `ready`；讲稿里的数 100% 来自题目 / 槽位 / 板上断言；`bad = 0`；记录 `open` 比例（基线，不设门槛）。
12. 名表检查 0 命中（`ROOTS` 已含本文和词表）。
13. 核验防误标（修订 1–4、7、8）：场景 `chain_premise`（题目 $x^2-4x+3=0$，板上链头写成 $x^2-4x-3=0$ 并一路正确变形）→ 链上每一行都是「未核验」（`premise`），没有一个绿勾；`x^2-4x+3=(x-1)(x-3)^2` 判 `bad`；场景 `mixed_text`（「由 $a_{10}=29$ 得前十项和为 154」）→ 该块 `open`；表头 `n | a_n` 的表里写错一格 → 修复诊断指出那一格；讲稿「a 十等于二十八」而 28 只出现在别段 → `Utt.vet = open`；场景 `dual_differ` → `meta.json` 的 `dual = differ`、答案行「未核验」、`VetLegend` 多出「答案没有被独立确认」、该量不能做 `poll` 期望（v0.6 起）。
14. 解析覆盖：`vet_vectors.json` 里「应可解析」的写法（含 `a_{10}`、`S_{10}`、`1<x<3`、`BE`、`f(x)`）解析成功率 ≥ 95%；`20\,\text{m/s}` 判 `open`（`unit`），且绑定了 `m` 时也不代入。

### 9.2 v0.6「会问会等、像在写」

**交付**：`poll` 提问—作答循环；临场回答支持通用档与现场演算；边备边播；手写揭示（遮罩、笔尖、双遍手绘、一支笔）；断行与间距；可听时钟修正；倍速；改写 / 擦除 / 换页；版面体检；通知。

| 包 | 内容 | 文件 | 输入 |
|---|---|---|---|
| **WP6-A 契约与文法** | `Poll`、`Lesson.polls`、`OpPoll`、`OpSwap`、`OpWipe`、`OpPage`、`reply`、`poll.timeout`、`poll.result`、`tutor.state`、`notice`、`turn` 字段、`pos.state="polling"`、`AskContext.poll`；解析 `poll` 块（`+ - =` 行、`opt … why=`）、`swap` `wipe` `page`、临场回答的 `% ` 行 | `packages/contracts/contracts/{lesson,session,rest}.py`、生成物、`packages/contracts/tests/test_contracts_v06.py`、`packages/board-script/boardscript/{grammar.lark,parser.py,nodes.py}`、`packages/board-script/tests/test_parse_v06.py` | 本文 §3.4、§4.4、§7；TEACH §5、§9；PROTO §8、§9 |
| **WP6-B 编译器：poll 与改写** | P1–P4；`after` 段存在；`swap/wipe` 引用存在；choice 卡片 op；裁剪答案的导出函数（期望值、选项对错、`right` / `reveal` 两组句子，修订 10）；方案与 poll 对应；`script@v2` 提示词里 poll / `swap` / `wipe` / `page` 的写法与「poll 紧跟 after 段输出」（修订 11）；手写样例 `p03-poll` 与 v0.6 的 mock 场景（修订 16：初稿这几个文件无人负责） | `packages/board-script/boardscript/{compiler.py,poll.py}`、`packages/board-script/tests/test_poll_*.py`、`services/tutor/tutor/prep/prompts/script.v2.md`、`fixtures/scripts/p03-poll.bs`、`services/tutor/tutor/testing/scenarios_v06.py` | 本文 §3.4；TEACH §5.4、§9.3 |
| **WP6-C 判分器** | `live/judge.py`（§3.4 的 1–5）；`fixtures/poll_vectors.json` ≥ 200 条（各种说法 → outcome） | `services/tutor/tutor/live/judge.py`、`services/tutor/tests/voice/test_judge.py`、`fixtures/poll_vectors.json` | 本文 §3.4；TEACH §9.3–9.5、§13.5 |
| **WP6-D 会话** | polling 流程、`reply` → 判分 → `poll.result`、`right` / `reveal` 句随 `poll.result.utts` 下发（修订 10）、question 分流后回到 poll、超时与「降低提问频率」、`turn` 编号、在途回答取消与输入合并、`tutor.state`、`notice`、ASR 热词 | `services/tutor/tutor/voice/{session.py,stt.py}`、`services/tutor/tests/voice/test_v06_session.py` | 本文 §3.3–3.4、§5.4、§7；TEACH §5.3、§5.6、§13.5；PROTO §8 |
| **WP6-E 播放器与时间线** | `PlayerState.polling`；播 poll 句子；按 `poll.result.play` 切换，`right` / `reveal` 播 `poll.result.utts`（修订 10）；`turn` 过滤；`appendUtt` 只在 `beginAnswer` 后接受；倍速档切换映射；`FrameCadence` 接入 | `packages/board-runtime/src/{player.ts,timeline.ts}`、`player.test.ts`、`timeline.test.ts` | 本文 §3.4、§5.4–5.5；TIMELINE §10、§12 |
| **WP6-F 页面：poll 与偏好** | `PollCard`、`PollTimer`、`NoticeStack`、菜单（倍速、音量、同步偏移）、`lt.pref.*`、`machine.ts` 的 polling 分支、快捷键与 IME、聊天记录 `role="log"`、课后小结卡 | `apps/web/src/voice/machine.ts`、`apps/web/src/lesson/{PollCard.tsx,PollTimer.tsx,NoticeStack.tsx,Menu.tsx,prefs.ts}`、`apps/web/src/LessonPage.tsx`、`apps/web/e2e/v06-poll.spec.ts` | 本文 §8；UI §8、§9、§12、§14.1、§17、§19、§24 |
| **WP6-G 手写揭示** | `sweep.ts`、`pen.ts`、`figs/sketch.ts`（`Stroke`、双遍、线宽带、箭头一笔）；`board.ts` 接入遮罩、前沿、笔尖、行内标注的揭示时机、`swap/wipe/page` 绘制、读屏列表、`BoardTheme`、`reducedMotion`、跟随与遮挡；各渲染器从 `draw.ts` 迁到 `sketch.ts`（数据曲线不手抖） | `packages/board-runtime/src/{board.ts,sweep.ts,pen.ts,theme.ts}`、`packages/board-runtime/src/figs/{sketch.ts,draw.ts,solid3d.ts,plot2d.ts,chem.ts,pedigree.ts,mol3d.ts,table.ts,tab.ts,line1d.ts,diagram.ts}`（`tab.ts` 的分阶段揭示，修订 16）、对应测试 | 本文 §4.2、§4.4；RENDER §8、§10、§14、§15、§17、§20、§23、§25、§26；OPS §4.4–4.5 |
| **WP6-H 排版** | `breakLines`（`Intl.Segmenter` + `linebreak` + 禁则）、`inkUnits` 与每单元 x、前缀测宽 + 2000 条 LRU + 字体就绪、字体度量行高、`SPACING`、`page` 的分页、`swap` 预留高度、`MathSvg.glyphRuns`、`layoutDigest` | `packages/board-runtime/src/{layout.ts,measure.ts,typeset.ts,digest.ts}`、`layout.test.ts`、`typeset.test.ts`、`packages/board-runtime/package.json`（加 `linebreak`） | 本文 §4.2；OPS §4.2、§5.3–5.7、§6.3–6.5；RENDER §11、§12 |
| **WP6-I 烘焙与节奏检查** | `REVEAL_COST`、`pen_queue`、`boardscript/lint.py`（节奏、同一提示点 ≤ 2、单句 > 20 s）；倍速档的 `bake` | `packages/board-script/boardscript/{bake.py,lint.py}`、`packages/board-script/tests/test_pen_queue.py`、`test_lint.py` | 本文 §5.2；TEACH §7.2、§7.5；TIMELINE §5、§9；OPS §17 |
| **WP6-J 时钟** | `OutputLatency`、`syncMs`、`FrameCadence` | `packages/board-runtime/src/{clock.ts,cadence.ts}`、`clock.test.ts`、`cadence.test.ts` | 本文 §5.3；TIMELINE §3；AUDIO §23；RENDER §6.3、§6.6 |
| **WP6-K 临场回答 v2** | `live@v2`；通用档临场核验（预算 300 / 800 ms）；精确档的 `% calc` 行拼成 `fig Z calc`（`CalcScene.imports` 传入已有事实的精确值）；第一句前带诊断重问一次；`quote` 角色的问题引用 | `services/tutor/tutor/live/{answerer.py,strict.py,vetlive.py,chain.py}`、`services/tutor/tutor/prep/prompts/{__init__.py,live.v2.md}`（v0.6 的提示词登记只归本包）、`services/tutor/tests/prep/test_v06_live.py` | 本文 §3.3；TEACH §12、§19.1.2、§20.2.5–20.2.6 |
| **WP6-L 边备边播与读题段** | `prep/reading.py`（`b0`、`speakable_zh`）；`script@v2` 流式 + 逐段编译核验（编译器 `partial=True` 的调用方），poll 随 after 段就地编译（修订 11）；`stanza.ready` SSE；停在中途的收尾；倍速档合成 | `services/tutor/tutor/prep/{reading.py,stream.py,pipeline.py,tts.py}`、`services/tutor/tutor/api/routes.py`、`services/tutor/tests/prep/test_v06_stream.py` | 本文 §3.2、§3.5、§5.5；TEACH §3.3、§3.8、§20.2.6 |
| **WP6-M 版面体检** | `packages/board-runtime/src/lint.ts` + Node 入口：读 `lesson.json`，用 `estimateMeasurer` 排一遍，报 MathJax 解析失败、公式缩放 < 0.6、表格缩字 < 0.8、单个揭示单元超列宽；`prep/toolchain.py` 在编译后以子进程调用，问题按行号映射回脚本进修复 | `packages/board-runtime/src/lint.ts`、`scripts/board-lint.mjs`、`services/tutor/tutor/prep/toolchain.py`、`lint.test.ts` | 本文 §4.2；OPS §6.7、§16、§19.2；TEACH §19.4 |

注：`compiler.py` 在 v0.6 只归 WP6-B（`partial=True` 开关也由 WP6-B 实现，WP6-L 只调用）；`pipeline.py` 只归 WP6-L；`LessonPage.tsx` 只归 WP6-F；`prep/toolchain.py` 只归 WP6-M，WP6-L、WP6-K 只调用它已有的编译 / 核验入口，需要新入口时由 WP6-M 加；`prompts/__init__.py` 只归 WP6-K，`script.v2.md` 只归 WP6-B（修订 16）。

**v0.6 验收**：

1. 编译：P1–P4 各正反例；`swap/wipe` 引用不存在报错；导出的 `lesson.json` 里没有期望值、选项对错、`right` / `reveal` 句子，课程包里也搜不到期望值的任何写法（数字、汉字读法、LaTeX）；`dual = differ` 的量当 `expect` 报错（修订 1、10）。
2. 判分：`poll_vectors.json` 全过（含「三分之二」「零点八二」「二倍根号六」「选 B」「第二个」「x 大于一小于三」、带疑问词 → question、读不出 → unclear）。
3. 会话（假 brain）：状态序列 right；wrong → hint → right；wrong ×2 → reveal；timeout → hint → timeout → reveal；polling 中反问 → 回答 → 回到同一 poll；连续两个 poll 超时 → 之后不等待；日志里没有作答原文。
4. 临场：mock 回答含核验 `bad` 的式子 → 重问一次 → 仍 `bad` → `_fallback`，`notice model_fallback`；`% ask t = value(…)` 现算的新数以槽位读出；被打断的旧回答的迟到 `live.utt`（`turn` 小）被丢弃。
5. 揭示：`sweep.test`（路径单调向右、同输入同输出）；`pen.test`（同一 t 两次结果相同；t 倒退位置倒退 = 无状态；飞行段起止连续）；`test_pen_queue.py`（重叠被排开、推迟量大被压缩、确定性）；Playwright 截图在进度 0.3 / 0.6 / 1.0 各一张（完成态与旧版逐像素比较的差异只来自字体度量和间距，人工过一遍后重录基准）。
6. 时钟：WebKit 占位延迟被丢弃；时间戳法夹到 0.4 s；`pos.ms` 不含 `syncMs`。
7. 边备边播（mock）：`b0` 在请求后 ≤ 10 s 内 `stanza.ready`（edge-tts 换成 mock TTS 时）；某段修不好 → 停在上一段 + 固定收尾 + `notice prep_tail`，已推出的段不变；poll 与它的 after 段在同一个 `stanza.ready` 里推出，播放快于备课时 poll 也不会被跳过（修订 11）。
8. 版面体检：超长公式的 mock 脚本 → 进修复。
9. 精确档回归：`golden_check.py --mask-timing` 对 v0.4 基线逐字节相同（内容不变）；时间字段与 WP6-I 重定的 `v06-timing.sha256` 相同；p01–p06 另多出 `layoutDigest` 快照，不加 `b0`（修订 15；初稿写「`lesson.json` 不变」，与 §5.2 改烘焙矛盾）。
10. Playwright `v06-poll.spec.ts`：手写样例 `p03-poll`（p03 加两个 poll）打字「负一」→ 判对、播 right 句、`SchemeRail` 该段着绿；选择题点 B → 画叉、播 hint。

### 9.3 v0.7「随时开口」

**交付**：常驻采集与两级 VAD、预录（不再丢首字）、回声门（精确参考）、打断判决、操作坞与麦克风权限、流式识别（mock WebSocket）、AEC 实测流程。

| 包 | 内容 | 文件 | 输入 |
|---|---|---|---|
| **WP7-A 上行流水线** | `tap.worklet.ts`、`frames.ts`（`step()` 纯函数）、`levelVad.ts`、`preRoll.ts`、`gate.ts`；录音文件离线回放测试 | `apps/web/src/voice/uplink/{tap.worklet.ts,frames.ts,levelVad.ts,preRoll.ts,gate.ts}`、对应测试、`apps/web/src/voice/tools/`（录音回放工具）、`fixtures/audio/`（测试语音片段及其来源、许可与人工标注的语音段，见 §10，修订 17） | 本文 §6.1–6.3；AUDIO §6、§7、§11、§14 |
| **WP7-B Silero** | `sileroWorker.ts`（Worker、队列 ≤ 3、阈值随播放切换、热升级接口）、`silero.ts`（加载器：预加载、串行锁、Cache Storage、两段超时、SIMD 探测）、`scripts/fetch-voice-models.mjs`、`/voice-models/` 构建复制、CSP | `apps/web/src/voice/uplink/{sileroWorker.ts,silero.ts}`、`apps/web/src/voice/silero.ts`（删除旧实现）、`apps/web/src/voice/vad.ts`、`scripts/fetch-voice-models.mjs`、`apps/web/vite.config.ts` | 本文 §6.2、§6.8；AUDIO §12、§13 |
| **WP7-C 回声门与播放** | `echoGate.ts`（§6.4 的 1–6、9）；`AudioEngine` 的包络、两级增益、15 ms 淡出、`dip` 自动恢复 | `apps/web/src/voice/echoGate.ts`、`packages/board-runtime/src/audio.ts`、`audio.test.ts`、`echoGate.test.ts` | 本文 §6.4、§6.6；AUDIO §15、§16、§21、§22、§34 |
| **WP7-D 策略与状态机** | `micPolicy.ts`、`bargeVerdict.ts`（表驱动）、`machine.ts`（onset → dip → 确认 → halt；polling 时直接作答；手动打断强开）、`VoiceClient.ts`（接 uplink、`caps.update`、重连退避 `[0, 2000, 3000, 5000]` 后保持 5 s、空格 IME 与防抖、`devicechange` 与采集轨 `ended` 的处理，§6.2，修订 14）、`linkStep` | `apps/web/src/voice/{micPolicy.ts,bargeVerdict.ts,machine.ts,VoiceClient.ts,link.ts,capture.ts}` | 本文 §6.5；AUDIO §17、§18、§19；PROTO §3、§6、§15 |
| **WP7-E 操作坞与麦克风界面** | `dockModel.ts`、`Dock.tsx`、`MicCard.tsx`（权限卡）、`VoiceBars.tsx`（24 频带 Goertzel，16 kHz、512 点 Hann、0–4 kHz）、`levelMeter`、`micHint`、`M` 快捷键；`LessonPage` 接入 | `apps/web/src/lesson/{dockModel.ts,Dock.tsx,MicCard.tsx,VoiceBars.tsx}`、`apps/web/src/LessonPage.tsx`、`apps/web/e2e/v07-voice.spec.ts` | 本文 §8；UI §6、§7、§3.8；AUDIO §30 |
| **WP7-F 服务端流式识别** | 契约 `utter.open/close`、`asr.partial`、`caps.update`、`ready.stream`、`StreamSttPort`；`voice/stream_stt.py`（OpenAI 兼容实时转写为主、百炼实时为可选适配器、sherpa-onnx 适配器桩，§6.7，修订 13）；`session.py` 收 PCM 帧（只在流对象里，20 s 上限）；partial 提前匹配；**每个联网实现一个线格式 mock**：OpenAI 兼容实时转写加在 `provider_mock.py`，百炼实时放 `testing/mock_dashscope.py`（按收到的字节数回放预设 partial，握手 / 增量 / 完成 / 错误帧齐全） | `packages/contracts/contracts/{session.py,ports.py}`、生成物、`services/tutor/tutor/voice/{stream_stt.py,session.py}`、`services/tutor/tutor/tts/vendor_dashscope.py`、`services/tutor/tutor/testing/{provider_mock.py,mock_dashscope.py}`、`services/tutor/tests/voice/test_v07_stream.py` | 本文 §6.7、§7；PROTO §5、§7；AUDIO §3 |
| **WP7-G AEC 实测流程** | `/aec-test` 页面接新的 uplink 与回声门、导出统计；`docs/AEC-RESULT.md` 模板与填写说明（由用户在真机外放测） | `apps/web/src/voice/{AecTest.tsx,aecTestMain.tsx,aec-test.html}`、`docs/AEC-RESULT.md` | 本文 §6.4；AUDIO §36 |

注：v0.7 没有单独的契约包：WP7-F 的契约部分（`utter.open/close`、`asr.partial`、`caps.update`、`ready.stream`、`StreamSttPort`）第一天先交并生成 TS 类型，WP7-A/D/E 按它并行（修订 18）。

**v0.7 验收**：

1. 信号测试（合成信号与 `fixtures/audio/` 里来源与许可明确的成人语音片段，不含未成年人声音，修订 17）：`levelVad` 的起止帧号；开门时补发 ≥ 800 ms 预录；静音 → 说话 → 静音的门状态序列。
2. Silero：vitest 在 Node 里用 onnxruntime-web 跑测试录音，语音段检出与参考标注误差 ≤ 2 帧；队列满时丢帧并 reset；SIMD 不可用时保持 `levelVad`。
3. 回声仿真（离线）：麦克风 = 学生录音 + 耦合 × 延迟(导师输出) + 噪声，扫耦合 0.1–0.8、延迟 0–200 ms、信噪比；学生正常音量时漏打断率 ≤ 10%（常见的耦合门接近 100%）；导师播放、学生不说话时误打断 ≤ 每 10 分钟 1 次；耦合按设备持久化后第一句即可打断。
4. 纯函数：`bargeVerdict`、`micPolicy`、`dockModel`、`linkStep` 表驱动全覆盖。
5. Playwright（Chrome 假麦克风 `--use-file-for-fake-audio-capture`，耳机模式）：播放中说话 → 400 ms 内 `halt{by:"vad"}`；按空格打断时 IME 组字中不触发；polling 时直接说答案 → `reply{via:"speech"}`。
6. 流式识别（线格式 mock WebSocket，OpenAI 兼容实时转写与百炼实时各一套）：页面显示 `asr.partial`；partial 稳定时提前命中问答分支；mock 注入错误帧 / 断流时退回整句识别；服务端临时目录与日志里没有音频、没有转写原文（修订 13）。
7. 回归：整句识别路径（`utter` + WAV）照旧可用；`vad` 默认仍关（等 `AEC-RESULT.md`）。
8. 设备变化（假 `mediaDevices`）：输入设备拔掉 → 重开采集或出麦克风卡片；输出设备变化 → 耳机模式重判、耦合系数按新设备重载（修订 14）。

### 9.4 v0.8「更快、更全」

**交付**：临场回答的流式合成与环形播放；`plane2d`；滑块；翻页两列；可选生成插图；`calc` 的单位与量纲；暗色主题；评测 real 模式。

| 包 | 内容 | 文件 | 输入 |
|---|---|---|---|
| **WP8-0 契约与文法**（修订 18） | v0.8 全部新契约与文法一次定下：`PlaneScene/PlaneFig`、`PlotCurve.family` 与 `param` 行、`OpPic{gen}` 与 `pic gen` 行、`calc` 的单位字面量（`let v0 = 20 m/s`）、`TtsPort.stream` / `TtsChunk`、`live.times`、`live.sealed`、`live.utt.stream`、二进制下行帧头；编译器对 `plane2d` 的分派钩子（调用 WP8-D 的 `boardscript/plane.py`）、`engine.py` 对 `plane2d` 的分派（调用 WP8-C 的 `plane.py`）、`figs/registry.ts` 登记 `plane2d` 与 `pic`；其余包按契约用桩并行 | `packages/contracts/contracts/{lesson,kernel,ports,session}.py`、`packages/contracts/{schema,ts}/*`（生成）、`packages/contracts/tests/test_contracts_v08.py`、`packages/board-script/boardscript/{grammar.lark,parser.py,nodes.py,compiler.py}`、`packages/board-script/tests/test_parse_v08.py`、`services/kernel/kernel/engine.py`、`packages/board-runtime/src/figs/{registry.ts,index.ts}` | 本文 §2.3、§5.7、§7；TEACH §10、§11、§20.3；OPS §13.2、§13.3、§19.3 |
| **WP8-A 流式合成（服务端）** | `TtsPort.stream` 的实现、OpenAI 兼容 `pcm` 分块（首选）、百炼 / 豆包流式（可选，各带线格式 mock，修订 13）；`session.py` 二进制下行（8 字节头）、`live.times`、`live.sealed`；mock 流式合成；mock 生图端点 `/openai/v1/images/generations`（确定性 PNG，给 WP8-G 用，修订 18）；「未编译的句子不得调用 `tts.stream`」测试 | `services/tutor/tutor/tts/{base.py,openai_compat.py,vendor_dashscope.py,vendor_volcengine.py}`、`services/tutor/tutor/voice/session.py`、`services/tutor/tutor/live/answerer.py`、`services/tutor/tutor/testing/{provider_mock.py,mock_dashscope.py,mock_volcengine.py}` | 本文 §5.7、§6.7、§7；PROTO §5、§7；TEACH §6 |
| **WP8-B 环形播放（页面）** | `ring.worklet.ts`、`streamClip.ts`、`resample4`、`AudioClock` 外部来源模式；回答轨接入 | `packages/board-runtime/src/{ring.worklet.ts,streamClip.ts,resample.ts,clock.ts,player.ts}`、OfflineAudioContext 测试 | 本文 §5.7、§6.6；AUDIO §20–§23、§25–§26 |
| **WP8-C `plane2d` 内核** | 复用 `geom.py`（z = 0）：中点、垂足、交点、定比分点；圆、切点、圆与直线交点（精确）；`holds` 三值；标签 8 方向选位（内核算好放进 `PlaneFig`）；隐式曲线 marching squares（200 × 200，numpy） | `services/kernel/kernel/{plane.py,plane_read.py}`、`services/kernel/tests/test_plane.py` | TEACH §20.3；OPS §19.3 |
| **WP8-D `plane2d` 渲染与编译** | `figs/plane2d.ts`（等比进 520 × 360、y 翻转、手绘描边、`fig.mark` 的直角 / 等长 / 平行记号）；编译器的 `plane2d` 实体与签名；示范课 `p10` | `packages/board-runtime/src/figs/plane2d.ts`、`packages/board-script/boardscript/plane.py`、`fixtures/scripts/p10.bs` | TEACH §20.3；RENDER §17 |
| **WP8-E 滑块** | 内核参数族（≤ 41 个取值，超了报错让脚本加大 step）、`PlotCurve.family`；`SliderBar`（原生 `<input type="range">`，本地切换 `family.paths[i]`，不上行、不重编译）；讲稿里的数仍只引用默认取值下的槽位 | `services/kernel/kernel/{func.py,func_plot.py}`、`packages/board-runtime/src/figs/plot2d.ts`、`apps/web/src/lesson/SliderBar.tsx` | OPS §13.2、§19.4；TEACH §10 |
| **WP8-F 两列与跟随** | 宽屏两页并排、窄屏横向翻页；每页重钉图 | `packages/board-runtime/src/{board.ts,layout.ts}` | RENDER §7、§8；UI §18 |
| **WP8-G 生成插图（可选，缺省关）** | `pic gen`：`image_gen` 角色、占位不重排、15 s 超时、每课 ≤ 4 张、只作插画（讲稿不依赖图中细节）、右上角「示意插图」；设置页开关 | `services/tutor/tutor/prep/pictures.py`、`packages/board-runtime/src/figs/pic.ts`、`apps/web/src/settings/PicturePanel.tsx` | OPS §13.3；TEACH §11；RENDER §19 |
| **WP8-H 单位与量纲** | `calc` 的 `let v0 = 20 m/s`；`sympy.physics.units` 量纲检查；核验层按单位换算后比较；物理示范课 | `services/kernel/kernel/{calc.py,calc_units.py,vet/units.py,vet/claims.py,vet/latex_in.py}`（v0.8 里这几个文件只归本包；`latex_in.py` 把 v0.5 的 `unit` 一律 `open` 换成量纲核对）、`fixtures/scripts/p11.bs` | TEACH §19.5、§20.2.4 第 4 条 |
| **WP8-I 评测 real 模式与暗色主题** | `fixtures/tools/eval_run.py`：缺省 `--mock`（对着 `provider_mock` 跑，进 CI）；`--real` 只在用户设了密钥时手动跑，输出 `.results/eval-<日期>.json`，不进任何验收；`BoardTheme` 暗色 | `fixtures/tools/eval_run.py`、`packages/board-runtime/src/theme.ts`、`apps/web/src/app.css` | TEACH §19.6；RENDER §25 |

注：v0.8 里契约、`grammar.lark` / `parser.py` / `nodes.py` / `compiler.py`、`engine.py`、`figs/registry.ts` 只归 WP8-0（修订 18：初稿 v0.8 没有契约与文法包，WP8-C/D/E/G/H 都要改这些文件，必然冲突）；`voice/session.py`、`answerer.py`、`provider_mock.py` 只归 WP8-A；`clock.ts`、`player.ts` 只归 WP8-B；`board.ts`、`layout.ts` 只归 WP8-F；`calc.py` 与 `kernel/vet/*` 只归 WP8-H。

**v0.8 验收**：mock 流式合成下，回答句编译通过到首个音频样本出声 ≤ 300 ms（不含模型时间）；`ring.worklet` 的 OfflineAudioContext 逐样本测试（预缓冲每条流复位、补静音 / 去重叠、淡出）；`live.times` 到达后未开始的 op 重算、正在写的只延长；`plane2d` 的垂足、交点、切点、平行求交报错；标签不压线快照；滑块切换不发任何网络请求；生成插图缺省关、开启后超时显示占位失败卡；量纲不一致的式子 `bad`。

### 9.5 每个里程碑共同的验收

- `pnpm test` 全绿（名表 0 命中、契约新鲜、pytest、tsc、vitest）；`pnpm test:e2e`（`pnpm dev` + mock）全过。
- 精确档 p01–p06 的 `lesson.json` 按 §2.2 的回归要求不变（v0.5 逐字节；v0.6 起时间字段对新基线）；问答向量与留出题集命中不退。
- 隐私：测试结束扫描数据目录和日志，没有音频文件、没有问题 / 作答 / 回答原文。
- 交接文档 `docs/handoff/V0x.md` 写清实测数字与缺口；README 更新到该版本。

---

## 10 许可

| 组件 | 用在哪 | 许可 | 状态 | 来源 / 镜像 |
|---|---|---|---|---|
| SymPy 1.14.0（含 `parsing.latex` 的 lark 后端） | 内核、`calc`、核验层 | BSD-3-Clause | 已有 | 阿里云 PyPI |
| mpmath 1.3.0 | SymPy 依赖、核验取点 | BSD-3-Clause | 已有 | 同上 |
| Lark 1.3.1 | 脚本文法、`parse_latex` 后端 | MIT | 已有 | 同上 |
| numpy 2.5.5 | 内核（marching squares） | BSD-3-Clause | 已有 | 同上 |
| rough.js 4.6.6 | 手绘内核（锁版本：输出依赖内部随机数顺序） | MIT | 已有 | npmmirror |
| MathJax 4.1.3（`@mathjax/src`）+ mhchem | 公式 SVG、`glyphRuns` | Apache-2.0 | 已有 | npmmirror |
| speech-rule-engine 5.0.0-rc.4（MathJax 自带） | 不启用：没有中文规则表；字面公式的中文读法由内核出（§4.2 读屏） | Apache-2.0 | 已装，不用 | — |
| 测试用语音片段（v0.7 信号测试） | 成人朗读的普通话短句，从 AISHELL-1（OpenSLR SLR33，Apache-2.0，国内镜像）挑 ≤ 20 句，总计 ≤ 2 MB，放 `fixtures/audio/`，附来源与许可说明；或开发者本人朗读并在 README 写明同意。**不用任何未成年人的声音**，不用课中采集的音频 | Apache-2.0 / 自录 | v0.7 新增 | OpenSLR 国内镜像 |
| 霞鹜文楷屏幕版 `lxgw-wenkai-screen-web` 1.530.0 | 板书字体 | OFL-1.1 | 已有 | npmmirror |
| `linebreak` 1.1.0 + `unicode-trie` + `tiny-inflate` | UAX #14 断行 | MIT | v0.6 新增 | npmmirror |
| 拉丁手写体（如 Patrick Hand，`@fontsource` 包） | 纯拉丁词元（可选） | OFL-1.1 | v0.8 可选 | npmmirror |
| onnxruntime-web 1.31.1 | Silero 推理（Worker） | MIT | 已装，v0.7 直接用 | npmmirror |
| Silero VAD v5 模型（`silero_vad_v5.onnx`，2.3 MB） | 神经 VAD | MIT | 已有文件 | 随 `@ricky0123/vad-web` 的 npm 包；备选 ModelScope |
| `@ricky0123/vad-web` 0.0.31 | v0.7 起只取模型文件，不再用 `MicVAD` | ISC | 已有 | npmmirror |
| `Intl.Segmenter`、Web Audio、AudioWorklet | 字素切分、音频 | 浏览器内置 | — | — |
| sherpa-onnx + 流式 zipformer 中文模型 | 本机流式识别（可选） | Apache-2.0（模型按其发布页许可，接入前核对并记 `THIRD_PARTY_NOTICES.md`） | v0.7 可选 | ModelScope / hf-mirror.com |
| `anthropic` 2.19.0、`openai` 3.66.0 | 模型调用（v0.4） | Apache-2.0 | 已有 | 阿里云 PyPI |
| edge-tts | 服务端配音（v0.3 起） | LGPL-3.0，只在服务端原样使用 | 已有 | 同上 |
| KaTeX | 不采用（MathJax SVG 已覆盖，且避开位图问题） | MIT | 不用 | — |
| CortexJS Compute Engine | 不采用（核验在 SymPy 侧） | MIT | 不用 | — |
| SoundTouch / Rubber Band | 不采用（倍速用备课多烘一档） | LGPL / GPL | 拒绝 | — |
| 其他手写字体（Klee One、Nanum、小赖） | 不采用（不做日韩） | OFL | 不用 | — |

客户端新增依赖只有 `linebreak` 一族（MIT）；全部写进 `THIRD_PARTY_NOTICES.md`。没有 GPL / AGPL。

---

## 11 风险与待定

### 11.1 风险

| # | 风险 | 缓解 |
|---|---|---|
| R1 | 真实模型写不好 `calc` 或通用档讲稿，修复轮多、`open` 比例高 | 示范课 `p08` `p09` 人工写；速查表从文法和白名单自动生成；G4 把 `open` 比例压在 40% 以下；mock 先把把关逻辑测扎实；有密钥后用 WP8-I 的 real 模式量通过率。**mock 通过不代表质量结论** |
| R2 | 零等价不可判定，数值兜底可能误判恒等 | 固定种子 20 点 + 定义域取样 + 相对误差阈值；只在「恒等式」一类上用数值兜底；方程一律比解集；任何反例都判 `bad` 并给出反例 |
| R3 | `parse_latex` 对模型写的 LaTeX 覆盖不全，`open` 偏多（实测 `a_{10}`、`S_{10}`、`1<x<3` 都解析不了，§2.4.3） | 预改写 + 两边分别解析 + 95% 覆盖门槛，达不到就换自写子集文法；规整表先覆盖高中常见写法；`fixtures/vet_vectors.json` 收集解析失败的真实写法逐步补；`open` 不是错误，只是诚实标记 |
| R4 | SVG `mask` + 每帧改 `stroke-dashoffset` 在 Safari / WKWebView 上的重绘开销 | 一块一个 mask，写完立即去掉；仍慢则退到「矩形裁剪 + 前沿 x」 |
| R5a | 「已核验」被误读成「答案一定对」：内核只核对「按这个理解算得对」 | 双路形式化 `dual@v1`；前提锚定；图例写明口径（§2.3.1、§2.4.4、§2.4.5） |
| R5 | 「未核验」标记让学生不信任整节课 | 标记小而安静；图例解释；G4 限制比例；讲稿不把 `open` 的内容当结论（G2 让说出的数都在板上） |
| R6 | polling 与外放回声：导师的问题被当成学生作答 | polling 只在问题句播完后开麦；回声门 + 文本层 `is_echo` 对比刚播的问题句 |
| R7 | 判分读错口头答案 | `unclear` 优先于 `wrong`；`poll_vectors.json`；ASR 热词 |
| R8 | 边备边播：前段已播、后段编译不过 | 已播段不可变，后段只修自己；修不好就固定收尾；方案先定结构 |
| R9 | 流式绕过内核的诱惑（为了快把 token 直送 TTS） | §6.7 的硬规则 + 测试 |
| R10 | 两套播放路径（整段 + 环形）时钟不同 | 环形只用于回答轨；外部来源模式单测 |
| R11 | 回声门误拦小孩的轻声 | 裕量与下限用真实录音调；手动打断永远可用且醒目 |
| R12 | 契约字段增多，Python 与 TS 漂移 | 只经生成脚本；契约测试；精确档金样逐字节比 |
| R13 | 断行、度量、间距一改，所有基准截图要重录 | v0.6 分两步：先换断行与度量（重录 + 人工过），再上遮罩（完成态与前一步逐像素相同才算对） |

### 11.2 待用户决定

1. **Q1 「未核验」的产品口径**：本文选择「显示标记，但讲稿不把它当结论」。是否还要允许学生一键「只看已核验」？
2. **Q2 `vad` 默认值**：等 `docs/AEC-RESULT.md` 的真机外放数据（需要用户在两台笔记本上测）。
3. **Q3 近似值**：`calc` 解不出闭式时是否允许近似事实（讲稿会出现「约等于」）。本文暂不允许。
4. **Q4 生成插图**：v0.8 做成可选、缺省关；是否需要（成本、内容审核、未成年人）。
5. **Q5 流式上行与第三方识别**：流式识别把更多原始语音交给第三方，需要设置页的告知文字；是否默认用本机 sherpa-onnx。

### 11.3 与三份 GAP 的取舍差异

| 话题 | GAP 的建议 | 本文 | 理由 |
|---|---|---|---|
| 非模板题的数 | GAP-T / GAP-B：只许内核槽位（`calc` 梯级 `rung`），不要「未验证放行」 | 通用档允许字面式子，逐条核验，`open` 明确标记 | 用户的目标明确要求「核不了的标未核验」；我们保留「失败的永远不上板」这条底线，并用 G2 保证讲稿不说板上没有的数 |
| 示意图 | GAP-T：不做 `sketch`；GAP-B：做 `diagram`，整图一个坐标系 | 做 `diagram`（GAP-B 的做法） | 物理、生物、装置题需要示意 |
| 滑块、图片卡 | GAP-T：不做；GAP-B：滑块做（内核参数族），生图不做 | 滑块 v0.8；图片卡 v0.5 只裁题图，生成插图 v0.8 可选缺省关 | 用户列入词汇；裁题图零风险 |
| 导师提问的名字 | GAP-T `poll`；GAP-L `check`（与模型层 `check` 撞） | `poll`，作答 `reply`，结果 `poll.result` | 避开已有的 `check` |
| 选择题判分在哪 | GAP-B：页面本地判（答案在 `lesson.json`）；GAP-T：只在服务端 | 服务端判，页面拿不到答案；断线时 `skipped` | 防看答案；判分逻辑一处 |
| 揭示单元的名字 | GAP-B `grains`（与 RENDER 的 `Grain` 同名） | `inkUnits`、`inkTimes` | 不搬规格的词 |
| `amend/erase` | GAP-T / GAP-B：不做 | `swap` / `wipe` / `page`，作为带时间的 op，板面仍是时钟的纯函数 | 用户列入词汇；§4.4 说明不破坏纯函数性质 |
| `rung` 梯级 | GAP-T：`calc` 里写推导梯级，板书推导由内核排版 | v0.5 不做；推导链由核验层对模型写的 `eq` 链判定（§2.4.4） | 一种机制覆盖两档；以后需要「内核排版的推导」再加 |

---

## 12 名表检查

本文与 `docs/GLOSSARY-V05.md` 复制到临时目录的 `docs/handoff/` 下，用 `scripts/py python scripts/check-names.py --root <临时目录>` 检查：0 处命中（2026-12-11）。仓库本身的 `scripts/py python scripts/check-names.py` 同日也跑过（结果见交付说明）。两份文件进入仓库的检查范围由 WP5-A 在 `ROOTS` 里加上。

---

## 修订记录

2026-12-11，对抗式评审后修订。评审共 28 条（第 1–18 条为高 / 中，已按下表改入本文；第 19–28 条为低，未改）。正文里的「修订 N」与下表编号一致。

| # | 严重度 | 改了什么 | 位置 |
|---|---|---|---|
| 1 | 高 | 新增双路形式化 `dual@v1`：第二次独立形式化只求所求，内核比较答案；对不上 → 答案 `open`（`model`）、不能做 `poll` 期望、G5 改为「显示未核验」、图例加一行；图例口径改为「按对题目的理解核对过」 | §0 决定 3、§2.3.1、§2.4.5、§2.5 G5、§2.6.3、§3.2、§3.4 P1、WP5-B、WP5-E、v0.5 验收 13 |
| 2 | 高 | 前提锚定：链的第 k 步 `ok` 需第 k−1 步 `ok`；比不上依据的链头及其后续等价步骤为 `open`（`premise`）；结论行无依据时同样处理 | §2.4.4、WP5-C、v0.5 验收 13 |
| 3 | 高 | 单独一行的方程 / 不等式改为与依据**比较解集**，不再用「依据的解代入成立」判 `ok` | §2.4.4、WP5-C |
| 4 | 高 | 定义块核验结论的合成规则：正文里的数和关系词也要有着落，否则整块 `open`；绿勾只画在整块 `ok` 的行尾 | §2.4.2、WP5-D、v0.5 验收 13 |
| 5 | 中 | 通用档 `plot2d` 的 `func` 与 `calc` 同名函数比对（`plot`）；内核算关键点并外扩窗口 | §2.4.2、WP5-B（加 `func_plot.py`）、WP5-D |
| 6 | 中 | v0.8 以前带单位的断言一律 `open`（`unit`），单位字母不代入绑定 | §2.4.3 第 6 条、§2.4.4、WP5-C、WP8-H |
| 7 | 中 | `tab` 表头能绑定时逐格生成断言 | §2.4.2、§2.5 G7、WP5-D |
| 8 | 中 | G2 加「就近」；新增 G8（讲稿里的性质结论）；字幕小点的说法改正 | §2.4.5、§2.5、WP5-D、v0.5 验收 13 |
| 9 | 中 | 写入 `parse_latex` lark 后端的实测覆盖；规定预改写、关系两边分别解析、95% 覆盖门槛与自写子集文法的退路 | §2.4.3、R3、WP5-C、v0.5 验收 14 |
| 10 | 中 | `poll` 的 `right` / `reveal` 句不进 `lesson.json`，改由 `poll.result.utts` 下发；音频文件名加盐；断线时播固定句 | §3.4、§7.2、§7.3、WP6-B、WP6-D、WP6-E、v0.6 验收 1 |
| 11 | 中 | 边备边播时 poll 紧跟 after 段输出、就地编译，编译不过则丢掉并记 `poll_dropped` | §3.5、WP6-B、WP6-L、v0.6 验收 7 |
| 12 | 中 | 读屏不用 speech-rule-engine（没有中文规则表），字面公式的中文读法由内核出 | §4.2、§10 |
| 13 | 中 | 流式识别 / 合成以 OpenAI 兼容协议为主；厂商协议为可选适配器，必须有线格式 mock 才进验收 | §6.7、WP7-F、WP8-A、v0.7 验收 6 |
| 14 | 中 | 处理 `devicechange` 和采集轨 `ended`（重开采集、重判耳机、重载耦合系数） | §6.2、WP7-D、v0.7 验收 8 |
| 15 | 高 | 精确档不变量拆成「内容逐字节不变」和「时间字段在 WP6-I 重定一次基线」；新增 `golden_check.py --mask-timing` 与 `v04.sha256`（WP5-H 第一天生成）；`b0` 不加给重放课 | §0 决定 2、§2.2、§5.2、WP5-H、v0.6 验收 9、§9.5 |
| 16 | 中 | 补齐无人负责的文件：v0.5 的 `voice/session.py`（`Ready` 构造）与 `api/routes.py` 归 WP5-E；v0.6 的 `script.v2.md`、`p03-poll.bs`、`scenarios_v06.py` 归 WP6-B，`prompts/__init__.py` 归 WP6-K，`figs/tab.ts` 归 WP6-G；写明 `toolchain.py` 只归 WP6-M；board-script 的 `conftest.py` 归 WP5-D | §9.1、§9.2 |
| 17 | 中 | 测试录音的来源（AISHELL-1，Apache-2.0，或开发者自录）、许可、体积上限，禁止未成年人声音 | §10、WP7-A、v0.7 验收 1 |
| 18 | 高 | 新增 WP8-0 契约与文法，收回 v0.8 共用文件；mock 生图端点归 WP8-A；`calc.py`、`vet/*` 在 v0.8 只归 WP8-H；`eval_run.py` 缺省 `--mock`；v0.7 的契约部分第一天先交 | §9.3 注、§9.4 |

新增名字（已登记进 `GLOSSARY-V05.md`）：`dual@v1`、`CalcFig.dual`（`agree` / `differ` / `skipped`）、`Fact.vet`、`vet_why` 新取值 `premise` / `unit` / `plot` / `model`、规则 G8、`poll.result.utts`、`warnings` 代码 `poll_dropped`、`golden_check.py`。修订后再次跑名表检查，结果见下。

名表检查（修订后，2026-12-11）：仓库 `scripts/py python scripts/check-names.py` → 431 个文件 0 命中（3 行豁免，均为原有）；本文与 `GLOSSARY-V05.md` 的副本用 `--root` 检查 → 0 命中。
