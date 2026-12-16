# v1.1 架构：现场回答里画图（在原图上接着画、另画一张图）

日期：2026-12-15。基线：v1.0 落地之后的工作树（[`docs/V10-ARCH.md`](V10-ARCH.md) §15）。名字沿用 [`docs/GLOSSARY-V05.md`](GLOSSARY-V05.md)、V09-ARCH §11、V10-ARCH §11；本文新增的名字集中在 §13，正文第一次出现时加反引号。

背景：现场回答（课里预备的 `qa` 分支都对不上、由模型当场回答，V04-ARCH §4.2、V05-ARCH §3.3）今天只能**指着课里已有的东西**：`pulse / mark / show / jot / meas / grid`。讲立体几何时学生突然问「为什么平面 BDE 垂直于 PC」「这个截面长什么样」，老师会顺手在图上补一条辅助线、标一个直角，或者在旁边把截面单独画成平面图；现在的答题模型做不到，只能用嘴说，或者退回兜底。用户要的两件事：

1. **在原图上接着画**：在 `solid3d` 图上加课里没画过的点、线段、直角标记、关系；在 `plane2d` 图上加一项。
2. **另画一张图**：回答期间在板上出现一张新图，比如某个面或截面的 `plane2d` 平面图，或者一个单独的小 `solid3d`。

依据（为核对现状读过的代码；下文「现状」只写这些文件里能看到的事实）：

- tutor：`live/{answerer,chain,board,strict,vetlive}.py`、`prep/prompts/__init__.py`（只读）、`prep/prompts/live.v3.md`、`prep/toolchain.py`、`prep/pipeline.py`（`CACHE_PROMPTS`、`prompt_digests`、`lesson_key`）、`voice/session.py`（`_answer`、`_speaker`、`_speak`）、`sessions/store.py`。
- 脚本语言：`packages/board-script/boardscript/{grammar.lark,parser.py,compiler.py,plane.py,net.py,poll.py}`；内核：`services/kernel/kernel/{engine.py,camera.py,guard.py,plane.py}`。
- 契约：`packages/contracts/contracts/{lesson.py,session.py,rest.py}`。
- 网页：`packages/board-runtime/src/{board.ts,player.ts,fig3d.ts,figs/registry.ts,figs/solid3d.ts}`、`apps/web/src/{LessonPage.tsx,chat/qaCapture.ts}`。
- 课包：`fixtures/scripts/{p01,p02,p10}.bs`、`data/lessons/{p01,p02,ld42825afe3,l914972cbe6,lb85c40b0f2-net}/`（只读脚本与课文件，用来计时）。

约束（仓库规则）：`services/tutor/tutor/prep/prompts/__init__.py` 一个字节都不改（它的文件哈希 `714c68c6afc39cb7` 在每个课程缓存键里）；备课提示词、`lesson_key`、精确档 p01–p06 的编译结果不变；新提示词放新的 `.md` 文件或 live 模块；不加依赖；名表 0 命中；测试只用 mock，不调计费模型。

---

## 0 决定

1. **画图行就是模型层语句，写在 `%` 块里。** 沿用 v0.6 现算块的 `%` 前缀，块里用三种头行分段：`% on F`（在课里的图 F 上接着画）、`% fig Y <种类>`（另画一张，名字固定 `Y`）、`% calc`（回到现算块 `Z`）。头行之前的 `%` 行仍是 `Z` 的演算行，live@v3 的回答原样有效（§3）。
2. **一个回答最多接着画一张、另画一张。** 接着画只允许 `solid3d` 和 `plane2d`；另画只允许 `plane2d`（必须以 `flat` 或 `net` 开头，形状由立体图给出）和 `solid3d`（模板）。画图语句合计 ≤ 16 行，单张 ≤ 10 行；新的 `ask` / `prove` 名字以 `z` 开头（§3.5）。
3. **`%` 块可以写在第一句（承接句）后面。** 承接句照常第一时间编译、配音、送出；画图行在它播的时候写出来，第二句开头时就开始求解，第二句讲到图的时候图出现（§9）。写在第一句前面也可以（与 v3 相同的位置），代价是承接句要等图求解完（实测几十毫秒）。
4. **编译方式：接着画 = 把语句并进原图的 fig 块，另画 = 一个新的 fig 块，整份脚本照旧用全部规则编译。** 拼接顺序固定（画图行在 `qa live<k>` 头下第一段、演算行其后），所以同一回答的第 2、3 句编译时画图场景的键不变、`MemoKernel` 命中；课里原来的图（没有被接着画的）一直命中缓存（§4）。
5. **画图块不受规则 6（每个 ask 都要被引用）约束，其余规则一条不松。** 实测：按 v3 的拼法，第一句不引用画图块的 `ask` 就会被规则 6 打回（§4.6 表 D），而用 `needed_calc` 那样「按引用逐句拼进去」会让场景键每句都变、每句都重算内核。画图块的 `ask` 只是图上的量，不引用也不会说出口。
6. **接着画只送增量。** 内核对「原图 + 新语句」会重新选相机（实测 p01：yaw −12°→−18°，pitch 18°→15°），所以不能把新算出的整张图送给页面；服务器检查原有的点坐标、事实、断言与课里完全相同（实测相同），只把新点、新线段（`plane2d` 是新点、新项）作为增量送出，页面在自己那份（已按待答小题裁过标签的）图上合并（§4.4、§6.1）。
7. **新消息 `live.fig`**，在第一句用到这张图的 `live.utt` 之前、经同一条发送队列送出；按 `(turn, name)` 幂等。页面在 `greet.caps.draw` 声明能画，服务器才用 live@v4，否则仍用 live@v3（旧页面行为不变）（§6）。
8. **回答结束，画的东西随回答一起清掉。** 与今天现场回答的文字、标记一致（`player.ts`：「answer over: clear what it drew」）：课的板面、版面、后面的操作和槽位引用都不受影响，往回拖进度条看到的仍是课本身。回答里的图留在聊天记录里：会话消息存一份静态板图，线程里可以点开看（§6.5、§7）。
9. **时间预算：画图求解 ≤ 1.5 秒。** 实测典型场景 3–60 毫秒（§4.6），1.5 秒是 25 倍余量；超时、编译不过、画出了待答小题的答案，都按「画图失败」处理：还没有句子送出时整段重问一次；只送出了承接句时做一次**续写重问**（第一句不重说，从 `%` 块接着写，可以不画）；再不行就不带图把回答讲完，讲不完才 `_fallback`（§4.7、§5.5）。
10. **新增一条只在现场画图里能用的平面语句 `flat F BDE`**：把立体图 F 里共面的几个点按真实形状摊到平面上（截面、某个面）。它不进 `KIND_HEADS`，所以备课的速查表和提示词不变（§3.4）。
11. **提示词 live@v4 是新文件**，`prompt("live")` 自动取最新版；`{{mode}}` / `{{rules}}` 的新文字和画图速查（`{{drawsheet}}`）由 live 模块拼出，速查从 `cheatsheet("model")` 里挑行复用、外加 live 模块自己的几行，`prompts/__init__.py` 不动（§8）。

---

## 1 范围

| 做 | 不做（v1.1） |
|---|---|
| 在课里的 `solid3d` / `plane2d` 图上接着画：点、线段、直线、多边形、圆、角、量、关系 | 改课里已有的东西（删线、移点、换相机）；`view` 进 qa 动词 |
| 另画一张 `plane2d`（`flat` 截面 / 某个面，`net` 展开图）或一张小 `solid3d` | 另画 `plot2d`、`diagram`、`line1d`、`chem`、`pedigree`、`mol3d`（§3.6 写了理由）；一个回答画两张新图 |
| 精确档与通用档都能画；数和关系的规则与课里相同 | 自由坐标的「示意」平面图（坐标没有来源，§3.6） |
| 画图出现在讲到它的那一句；回答结束清掉；聊天记录里留静态图 | 把回答里的图钉在板上、带到后面的课里（§12.3 待定 3） |
| 小题防泄、续写重问、超时降级 | 生成插图（`pic gen`） |

---

## 2 现状

### 2.1 已经有的

- **一句一编译。** `LiveAnswerer.compile_sentence` 把「已送出的句子 + 新句子」拼成 `qa live<k>` 接在整份脚本后面（`splice`），用全部编译规则编译整份脚本；只有动作错时丢动作保句子；诊断按模型自己的行改写（`_for_model`）后用于一次重问（`REASK`）。所有编译在 `_COMPILE` 锁里串行。
- **现算块 `Z`。** `%` 行只能写在第一句 `>` 之前（`_attempt` 里 `pending is not None or done` 就报 sanitize），`parser._live_line` 把它们收成名叫 `Z` 的 `calc` 块（`LIVE_FIG = "Z"`），`% let t = F.be` 由 `fold_imports` 折成精确值；`needed_calc` 只把已被引用的 `ask` 拼进去，躲开规则 6。数的检查：`strict.calc_problems`（只许 0、1 和题目原文里的数）。
- **脚本语法不许在课里新建图。** `parse`：`fig` 头在任何 stanza / qa / poll 之后都报「fig 块必须写在第一个 stanza 之前」；模型层语句写在 fig 块外报「呈现层不能新增实体或事实」。live@v3 与 `LIVE_MODE["exact"]` 都写着「不能新增点、线、面或事实」。
- **内核很快，有缓存。** `MemoKernel` 以场景 JSON（含每条语句的行号）为键缓存 `evaluate` 结果；`Kernel` 自己也有 16 项缓存，`kernel/plane.py` 有模块级缓存。每个算子在 `guard.call_with_timeout` 里跑，超时 2 秒（`Kernel(op_timeout_s=2.0)`），超时后用快速模式重试一次；这个超时在任何线程里都有效（往工作线程注入异常）。
- **相机由内核选。** `engine.py` 在求解最后调用 `choose_camera(num, faces, segs)`，按点、线段投影后的间距打分；页面 `figFit` 按图的**全部**点定比例与位置。
- **页面的现场回答区。** `board.ts` 的 `renderLive` 只把 `text / math / tab / poll` 四种操作排进回答框（`liveBox`，写在当前列最后一行下面）；回答里的 `fig.*` 操作画在课里已有的图块上（`this.figs`），图块的 `extra` 机制允许回答里 show 课里没 show 过的实体。镜头跟随回答框（`focusOf`），**不**跟随回答画在课里图块上的操作。回答结束（`ANSWER_TAIL_MS` = 600 毫秒之后）`player.render` 清掉回答画的一切，回到被打断那句的句首。
- **小题防泄。** 每句编译后 `vetlive.poll_leak(utt, pending)` 查讲稿与板书；页面那份课由 `poll.trim_pending` / `_trim_labels` 把图上说出待答答案的标签去掉。
- **聊天记录只存文字。** `sessions/store.py` 的 `messages` 表只有 `content`（问题与回答的文字）和 `spoken`；页面 `qaCapture` 只存文字。

### 2.2 缺的

1. 回答里写模型层语句的语法与编译路径（接着画、另画）。
2. 把截面 / 某个面按真实形状画成平面图的语句（`net` 要求至少两个面、而且必须是立体的面，截面 BDE 不是）。
3. 把新图、增量送到页面的消息，页面在回答框里放新图块、在原图块上合并增量、镜头跟过去。
4. 画图失败的降级与续写重问；画图的时间上限；画图的防泄。
5. 聊天记录里留住回答画的图。

---

## 3 模型怎么写

### 3.1 行的种类与位置（live@v4）

一段回答仍然只许四种行：`%` 行、`> ` 讲稿行、`@n` 动作行、单独一行 `!fallback`。`%` 行组成**一个连续的块**，位置二选一：

- **第一句之前**（v3 的位置）：承接句要等图求解完才编译。
- **第一句（承接句）之后、第二句之前**（推荐）：承接句不受影响。

块里用头行分段，头行本身也以 `% ` 开头：

| 头行 | 意思 | 后面的 `%` 行 |
|---|---|---|
| （没有头行） | 现算块 `Z` | calc 语句（与 v3 相同） |
| `% on F` | 在课里的图 F 上接着画 | F 的种类允许的接着画语句（§3.6） |
| `% fig Y plane2d` / `% fig Y solid3d` | 另画一张图，名字固定 `Y` | 该种类允许的语句 |
| `% calc` | 回到现算块 `Z` | calc 语句 |

每种头最多出现一次（`on` 一次、`fig Y` 一次、`calc` 一次）。画好的东西在讲稿和动作里照常引用：`F.M`、`F.OM`、`F.rt(M,O,C)`、`{=F.zom}`、`{?F.zc1}`、`Y.all`、`Y.EO`、`{?Y.zc2}`；`% calc` 里可以 `% let t = Y.zbe` 取画图块算出的量（`Y` 在 `Z` 前面拼接，§4.1）。

### 3.2 接着画：`% on F`

把语句并进课里图 F 的块：新的点（`let M = mid(P, C)`）、线段（`seg OM BM`）、量（`ask zom = len(O, M)`）、关系（`prove zc1 = perp(PC, plane(B,D,E))`）。不能写 `solid`、`param`、`check`、`pt`、`axes`、`net`、`curve`（它们改原图的形状、坐标系或者是备课自己的核对），不能重名（新点不能和图里的点同名，名字由编译器报）。

### 3.3 另画一张：`% fig Y <种类>`

- `plane2d`：第一条语句必须是 `flat F <点…>`（§3.4）或 `net F …`（展开图，原有语法），形状、坐标全由立体图 F 给出；之后可以 `let seg line tri poly circ angle ask prove`。不许 `pt`、`axes`、`curve`、`check`。
- `solid3d`：`solid <模板> …` 一行，之后 `let seg ask prove`；不许 `param`、`check`。模板参数里的数照数的规则（§5.1）：只许 0、1 和题目原文里的数，所以「设棱长为 1 的正方体」写得出，「棱长为 3」只有题目里有 3 才行。

### 3.4 新语句 `flat`

`flat F BDE [O …]`：把立体图 F 里的点按真实形状摊到平面上。第一串点是多边形的顶点（≥ 3 个、按顺序、共面、不共线），后面单独写的点（`O`）也必须在同一平面上，画成点。内核用 F 的精确坐标算一个保距变换：第一个顶点放在原点，第二个在 x 轴正向，第三个在上半平面；坐标是精确值，所以 `ask zbe = len(B, E)` 和立体图里的 `len(B,E)` 相等。多边形是一项（`Y.BDE`），它的边算线段。F 有 `param` 时和 `net` 一样要给值（`flat F BDE h=sqrt(2)` 或 `h=W.hc`）。`flat` 与 `pt`、`axes`、`net` 不能在同一张图里。

`flat` 只在现场画图块里被解析（单独一个头集合 `LIVE_ONLY_HEADS`），不进 `KIND_HEADS`：`cheatsheet("model")` 由 `KIND_HEADS` 拼出，加进去会改变备课提示词的渲染结果。备课脚本里写 `flat` 仍是「看不懂这一行」。

### 3.5 限额与命名

| 项 | 上限 / 规则 | 理由 |
|---|---|---|
| `%` 块总行数（含头行、演算行） | 20 | 回答是一到三句，块再长就该备课了；也限住模型多写的时间 |
| 画图语句（不含头行） | 合计 16，单张 10 | 实测 10 条语句以内的场景 < 60 毫秒；限住最坏时间（§4.7） |
| 演算行 | 8（不变，`MAX_CALC_LINES`） | — |
| 接着画 / 另画 | 各至多 1 | 一个回答一张新图，页面版面可控 |
| 新图名字 | 固定 `Y`；课里已有名叫 `Y` 的图时本课不能另画（提示词里不出现另画的说明） | 与 `Z` 同样的保留名，模型不用起名，编译器好认 |
| 新的 `ask` / `prove` 名字 | 以 `z` 开头（`zom`、`zc1`） | 不会和课里的名字撞；`{=F.z…}` 一眼看出是回答里算的 |
| 新点名 | 不能与该图已有的点同名 | 编译器原有的重名检查 |

### 3.6 哪些种类能画

| 种类 | 接着画 | 另画 | 理由 |
|---|---|---|---|
| `solid3d` | ✓ `let seg ask prove` | ✓ 模板 + `let seg ask prove` | 立体几何是这个需求的来源；内核 13–24 毫秒 |
| `plane2d` | ✓ `let seg line tri poly circ angle ask prove` | ✓ 以 `flat` / `net` 开头 | 截面、某个面、展开图；内核 3–60 毫秒 |
| `plot2d` | ✗ | ✗ | 讲函数时补一条切线很有用，但 `plot2d` 的语句（`func`、采样、表格）会改坐标窗口和板块高度，需要另一套「不改窗口」的检查；放到下一版（§12.3 待定 4） |
| `diagram` | ✗ | ✗ | 示意图全靠坐标字面量，现场没有坐标的来源；精确档的数规则也会挡住 |
| `line1d`、`calc` | — | — | `calc` 就是 `Z`；`line1d` 要从 calc 取事实，用途少，下一版再说 |
| `chem`、`pedigree`、`mol3d` | ✗ | ✗ | 它们画的是整道题本身，回答里没有「补一笔」的场景 |
| 自由坐标的 `plane2d` | — | ✗ | 精确档的速查明文「模板图里没有坐标字面量」；`pt` 的坐标在没有 `axes` 时只是版面，量出来的长度没有意义 |

### 3.7 一段完整的回答（p01，学生在 b3 段问「为什么 PC 垂直于平面 BDE」）

```
> 好问题，我们把截面单独画出来看。
% on F
% prove zc1 = perp(PC, plane(B,D,E))
% fig Y plane2d
% flat F BDE O
% seg EO
% angle t B E D
% prove zc2 = perp(EO, BD)
> @1BE、DE 都和 PC 垂直，又在平面 BDE 里相交，@2所以 {?F.zc1}。
@1 pulse F.BE F.DE
@2 show Y.all
> @1在截面里，角 BED 就是我们要的平面角，@2{?Y.zc2}。
@1 mark Y.ang(B,E,D)
@2 pulse Y.EO
```

第一句在 `% on F` 那一行开始时就完整了，立刻编译送出；第二句开始写时（`>` 出现）画图块开始求解；第二句编译时画图块已经在缓存里。`Y` 在第二句的 `@2` 处随讲稿出现在回答框里，`F` 上的 `pulse` 在原图上。

---

## 4 编译与内核

### 4.1 拼接

`splice` 的新顺序（行号对同一回答的每一句都稳定）：

```
<课的脚本>

qa live<k> 现场回答
% on F            ┐
% prove zc1 = …   │ 画图行：模型写的顺序，全部，每句都一样
% fig Y plane2d   │
% flat F BDE O    ┘
% let t = F.be    ┐ 演算行：needed_calc 选出的（与 v0.6 相同）
% ask u = …       ┘
> 第一句 …
> 第二句 …
```

画图行在演算行前面，所以 `needed_calc` 逐句增减演算行不会挪动画图行的行号，画图场景的键在一个回答里不变。

**承接句不带图编译。** 第一句如果写在 `%` 块之前，它编译时还没有画图行，拼出来与 v1.0 完全一样；之后的句子带画图行编译，第一句也在其中（它不引用画图里的东西，结果不变）。若 `%` 块写在第一句之前、而第一句引用了画图里的东西，第一句等画图求解完再编译。

### 4.2 解析器（`boardscript/parser.py`）

- `_live_line` 认头行：`on <名>` 把后面的行交给 `figs` 里那张课的图（种类必须是 `solid3d` / `plane2d`，语句头必须在 `LIVE_ADD_HEADS[kind]` 里）；`fig Y <种类>` 新建一个 fig 字典（`live=sec.id`，种类在 `LIVE_NEW_KINDS`，名字必须是 `Y`）；`calc` 回到 `Z`。没有头行时仍是 `Z`（v3 兼容）。
- 只有 `qa live<数字>` 能写头行（`general.is_live_qa` 同一正则）。备课写的 qa 里出现 `% on` / `% fig` 是语法错，所以备课脚本的解析结果不变。
- 头行、限额（§3.5）、`z` 开头的名字、`flat` 只在画图块里有效，都在解析器里报，消息是中文、带行号，按 `_for_model` 改写后进重问诊断。
- 画图语句记进 `FigBlock.live_lines`（新字段，缺省空）：编译器据此免规则 6、据此找出「回答自己的行」。
- `flat`：`_plane_line` 之外单独一个分支，产出 `PlaneScene.flat`（新的可选字段，结构类似 `net`：`solid`、`poly`、`extra`、`given`、`line`）。

### 4.3 编译器（`compiler.py`、`plane.py`）

- 规则 6：`live_lines` 里的 `ask` / `prove` 不要求被引用。
- `flat`：`plane.py` 新增 `flat_pts(c, flat, line)`，照 `net_faces` 的写法查：F 在上面且是 `solid3d`、点都存在、多边形顶点共面不共线（用 F 的 `pts_exact` 判断）、额外点共面、`param` 给了值；编译器在求解前把 F 的精确坐标折进场景（与 `_fold_net` 同样的位置与写法，`W.x` 参数算作使用）。
- 数的规则 2 照旧：`solid` 行、`divide` 的 `t`、`circle` 的 `r` 等（`plane.rule2_numbers`）里的数只能来自题目原文；`flat` 的参数与 `net` 同样处理。
- 关系标记（`mark Y.rt(…)`、`mark F.rt(M,O,C)`）照旧用 `KernelPort.holds` 当场确认（规则 3），`{?Y.zc2}` 只能用「已证」的断言。

### 4.4 增量与新图（answerer）

一句编译成功、且这句是第一次带画图行编译的，answerer 从编译结果取出要送的图：

- **另画**：`compiled.lesson.figs["Y"]` 整张（`Fig` 或 `PlaneFig`）。
- **接着画**：`compiled.lesson.figs[F]`（新相机）与课包里的 `pkg` 结果对比：
  1. 课里原有的每个点坐标逐个相等（`solid3d` 是 `Vec3` 浮点完全相等；实测 p01 加 `mid`、`divide` 后原有 7 个点完全相同，事实、断言也完全相同）；`plane2d` 还要求 `w h scale window` 相同、原有项相同。不相同就算「画图失败」，诊断「新加的东西改变了原图（范围变了），请改成另画一张图 Y」。
  2. 新点不能离原图太远：`solid3d` 新点落在原图三维包围盒放大 1.25 倍之外就失败（实测 `divide(P, A, 3)` 落在 z = −4，原图 z ∈ [0, 2]），诊断「新点在图外面，换一个点或另画一张」。这样页面不用重新定比例（§6.4）。
  3. 增量 = 新点 + 新线段（`plane2d`：新点 + 新项）；相机、面、原有的点和线段不送。

### 4.5 缓存

- 课里**没被接着画**的图：场景与课里一模一样（语句、行号都不变），`MemoKernel` 命中，`warm()` 时就算好了。
- **被接着画**的图：场景是「原语句 + 画图行」，第一次带画图编译时求解一次（实测比原图多 1–5 毫秒），同一回答后面的句子命中缓存。原图那个场景的缓存项还在，下一个回答不画图时照样命中。
- 新图 `Y`：同上，第一次求解，之后命中。
- 不同回答的画图互不影响：键里有 `qa live<k>` 下的行号与语句文本。`MemoKernel(size=64)` 每个会话同一时刻最多多出 2 项，够用。

### 4.6 实测（2026-12-15，本机，`scripts/py`，丢弃式脚本在 scratchpad，不进仓库）

**A. `solid3d` 冷求解**（每次新建 `Kernel()`，3 次取中位数；首次运行含 SymPy 预热，单列）

| 场景 | 中位数 | 说明 |
|---|---|---|
| p01 F（课里原样） | 18.7 ms | 首次 52 ms（预热） |
| p01 F + 1 let、3 seg、1 ask、2 prove | 20.8 ms | |
| p01 F + 2 let、2 seg、1 ask | 20.9 ms | |
| p01 F + 只加 seg | 18.6 ms | |
| p02 F → + 1 let、2 seg、1 ask、1 prove | 18.9 → 19.6 ms | |
| 正方体（带 param a）F → + 1 let、2 seg、1 prove | 18.7 → 24.0 ms | |
| 另画：边长 2 的正方体 + 3 seg、1 ask、1 prove | 13.9 ms | |
| 另画：四棱锥 + 1 let、1 seg | 13.3 ms | |

**B. `plane2d` 冷求解**（每次清模块缓存，5 次）

| 场景 | 中位数 | 最大 |
|---|---|---|
| 三角形 + 垂足 + 直角 + 1 ask | 2.9 ms | 3.5 ms |
| 三角形 + 中点 + 外接圆 + 2 ask + 1 prove | 4.5 ms | 5.6 ms |
| 带根号坐标的三角形（模拟截面）+ 中点 + 角 + 2 ask | 4.6 ms | 59.0 ms |
| 坐标轴 + 椭圆曲线 + 线段 | 10.5 ms | 64.8 ms |
| p10 课里的整张 P（16 条语句） | ≈ 10 ms（首次） | — |

（`flat` 还没有实现，用「带根号坐标的三角形」代替；`flat` 多出的只是一次保距变换的精确化简，预计同量级，WP11-2 交接时补实测。）

**C. 整份课编译（含展开图）**：`l914972cbe6`（圆柱侧面展开）冷 31–99 ms、热 18 ms；`lb85c40b0f2-net`（双锥 + 展开）冷 37–57 ms、热 13 ms；p01 冷 25 ms、热 6 ms。`plot2d`（p03 G）冷 56 ms，供 §3.6 参考。

**D. 现场回答的逐句编译**（`load_toolchain(memo=True)`、`live_toolchain`，画图行用「插进 F 块末尾」模拟，与 §4.1 的拼法求解量相同）

| 课 | 预热编译 | 再编译 | 不画图的第一句 | 画图：第 1 句 / 第 2 句 / 第 3 句 |
|---|---|---|---|---|
| p01 | 26 ms | 6 ms | 6 ms | 27 / 6 / 6 ms |
| p02 | 23 ms | 6 ms | 5 ms | 25 / 6 ms |

第 1、2 句被规则 6 打回（「ask zom 没有被引用过」），第 3 句引用后通过：这就是决定 5 的依据。带画图的第一次编译只多一次内核求解（≈ 20 ms），之后每句与不画图一样（≈ 6 ms）。对照：模型写出一句话要几百毫秒到几秒，内核不是瓶颈。

### 4.7 时间预算与超时

- **预算**：画图求解（第一次带画图的编译里花在内核上的时间）≤ `DRAW_BUDGET_S` = 1.5 秒，是实测最坏值的 25 倍。
- **怎么限住**：`kernel.guard` 加一个上下文变量 `deadline`（`with guard.deadline(seconds)`）：`call_with_timeout` 取「本算子超时」和「离截止还剩多少」中较小的一个，已过截止就直接抛 `KernelTimeout`（快速模式重试也一样立即超时）。answerer 只在「第一次带画图的编译」外面套这个截止；课里原图的场景在 `warm()` 里已经求好，命中缓存不受影响。截止生效过的求解结果 `MemoKernel` 不缓存（新加 `guard.deadline_hit()` 供它判断），免得一个半截的结果被后面的回答拿去用。
- **为什么不在 `_COMPILE` 锁外并行预求解**：并行求解要么绕开编译器（`flat` / `net` 的折叠在编译器里）、要么两份编译同时碰内核缓存；求解本身只要几十毫秒，截止又把最坏情况限在 1.5 秒，串行就够。第二句开始写的时候（`_NEXT` 信号）answerer 就把「画图块 + 已送出的句子」交给一次编译（`presolve`），结果进缓存；第二句写完时多半已经算好。
- **超时之后**：当作「画图失败」（原因 `draw_time`），按 §5.5 处理。**不**直接 `_fallback`：画图失败多半是图写复杂了，不画图往往还能答。

---

## 5 正确性

### 5.1 数

- 画图行在进编译器之前先过 `strict.calc_problems`（与 `%` 演算行同一函数）：除了 0、1，只许题目原文里的数；点名、事实名（`A1`、`W.hc`）不算数。两档都这样（与演算行一致）。
- 编译器的规则 2 照旧检查模板行与 `plane2d` 的数据参数；`flat` / `net` 的参数可写 `W.x` 事实。
- 画图算出的量（`ask zom`）只能以槽位 `{=F.zom}` 说出或写上板，读法由内核给（精确档原有规则）。

### 5.2 关系

- 关于新东西的关系结论必须由内核证明：讲稿里说「垂直」「平行」等，句子里要有「已证」的 `{?F.zc1}` / `{?Y.zc2}`（`strict.problems` 原有规则）；板上的直角、平行、相等标记由 `holds` 当场确认（规则 3）。`prove` 结果为 refuted / unknown 的断言被引用时编译报错，进重问诊断「这条关系内核没有证出来，不能说」。
- 接着画不能改变原图的事实与断言（§4.4 第 1 条顺带保证：原有点坐标相同，原有 `ask` / `prove` 不变）。

### 5.3 档位

- **精确档**：上面全部规则；画图不放宽任何一条。
- **通用档**：画图块的规则与精确档相同（画图块本身是模板图，内核求解，没有字面式子需要核验）；讲稿与 `jot` 仍按 2G 与核验层（`vetlive.live_toolchain`，每句 800 毫秒）。`flat` 需要一张 `solid3d`，通用档的课多半没有，所以通用档实际能用的是「另画一个小 `solid3d`」和课里已有的 `plane2d` 上接着画。

### 5.4 小题防泄

学生在作答小题时反问，回答不能给出答案（v0.6 规则）。画图新增两道检查：

1. **图上的字**：对送出的新图 / 增量跑与 `poll.trim_pending` 同一套标签检查（`_trim_labels` 的判断，抽成一个只判断、不改写的函数 `labels_state(fig, values)`），再查 `PlanePoint.xtex / ytex` 与项的 `label`：任何一处写出了待答小题的期望值，就是画图失败（原因 `draw_poll`），诊断「图上写出了小题的答案；现在只能给思路」。不改写后照发：页面那份课是裁过的，回答图再裁一次会出现「同一个点有的地方有标签、有的地方没有」。
2. **讲稿和动作**：`fig.meas` 写在新实体上的值照旧经 `poll_leak` 查。

查不到的：一条辅助线本身「暗示」了选择题的答案（比如选项问哪条线段是距离，回答把垂线画出来）。提示词里写明「学生在作答小题时，不画会直接指出答案的线」，评测里专门出这类题（§11），列为风险（§12.1）。

### 5.5 失败、重问与诊断

新的原因码（`Fallback.reason`）与它们留给下一轮 `<last>` 的码（`LAST_CODE`）：

| 原因 | 什么时候 | `<last>` | 可重问 |
|---|---|---|---|
| `draw` | 画图行解析 / 编译错（未定义的点、种类不允许的语句、`flat` 不共面、重名、限额、改变了原图、新点太远） | `draw` | ✓ |
| `draw_time` | 画图求解超过 1.5 秒 | `draw` | ✓ |
| `draw_poll` | 图上写出了待答小题的答案 | `number` | ✓ |
| （原有）`number relation compile vet calc sanitize too_long poll` | 不变 | 不变 | 不变 |

处理顺序：

1. **还没有句子送出**（`%` 块在第一句前）：与 v0.6 相同，整段重问一次，诊断按模型自己的行写。
2. **只送出了承接句**（推荐位置的常见情况）：**续写重问**一次。请求 = 原请求 + assistant（已写的行：承接句与 `%` 块）+ user（诊断 +「第一句已经说给学生听了，不要重复；从 `%` 块开始重写，后面接一到两句；不画图也可以」）。第二次的输出从 `%` 块或第二句开始，answerer 以 `done = [承接句]` 继续（`_attempt` 新参数 `done`），句数上限仍是三句（含承接句）。一个回答的重问（整段或续写）合计至多一次，都在 `TOTAL_S` = 45 秒之内。
3. **重问之后仍失败**，或者已送出两句：**不带图讲完**。去掉画图行重新编译剩下的句子：只有动作引用了图的句子丢动作保句子（原有逻辑）；讲稿里引用了画图槽位的句子编译不过，此时回答停止、播 `_fallback`（原有路径，会话发 `notice model_fallback`）。

诊断从不写进日志；日志只记原因码、行数、毫秒数。

---

## 6 送到页面

### 6.1 消息 `live.fig`（`contracts/session.py`，下行）

```python
class SolidAdd(Model):          # 接着画 solid3d 的增量
    kind: Literal["solid3d"]
    pts: dict[str, Vec3]        # 新点
    segs: dict[str, tuple[str, str]]   # 新线段

class PlaneAdd(Model):          # 接着画 plane2d 的增量
    kind: Literal["plane2d"]
    pts: dict[str, PlanePoint]
    items: dict[str, PlaneItem]

class LiveFig(Model):
    t: Literal["live.fig"]
    turn: int | None            # 与 live.utt.turn 相同；页面丢掉旧回合的
    name: str                   # "Y"（另画）或课里的图名（接着画）
    fig: AnyFig | None = None   # 另画：整张图
    add: SolidAdd | PlaneAdd | None = None   # 接着画：增量
```

`fig` 与 `add` 恰好一个有值。`ClientCaps` 加可选的 `draw: bool`（缺省不写 = 不能画）。`DownMsg` 联合加 `LiveFig`。旧页面不认识的 `t` 本来就忽略（session.py 文件头的约定）；而且没有 `caps.draw` 时服务器不会让模型画图（§8.1），所以旧页面看到的消息序列与 v1.0 完全相同。

### 6.2 顺序与幂等

- answerer 在 `answer()` 里先 `yield LiveFig`、再 `yield` 用到它的那一句 `Utt`（第一次带画图编译成功的那一句，§4.4）。`LiveBrain.answer` 原样往外传（它的 `yield` 类型变成 `Utt | LiveFig`），会话 `_answer` 认 `LiveFig`：补上 `turn`，与句子走**同一个**发送队列（流式时是 `outbox`，`_speaker` 取到它直接 `_send`，不计入 `_turn_sent`、不切「speaking」）。流式句子要等第一块音频才发 `live.utt{stream}`，`live.fig` 在它之前出队，所以页面一定先收到图、后收到句子。
- 同一个 `(turn, name)` 再来一次就整个替换（增量是字典合并，重复应用结果相同）。比当前回合旧的丢掉（与 `appendUtt` 同一规则）。
- 回答被打断（新提问、`halt`）：服务器不再发；页面在 `beginAnswer` / `cancelAnswer` 时连同回答一起丢掉。

### 6.3 页面接收

- `VoiceClient` 解析 `live.fig` 成 `PageEvent` `{type: 'live.fig', …}`；`greet.caps.draw = true`（只要 board-runtime 是这一版）。
- `player.addLiveFig(msg)`：只在回答进行中、回合不低于当前回合时接受，存进 `answer.figs`（`Map<name, {fig?, add?}>`）；回答结束（`render` 里清回答的那一步）、`cancelAnswer`、新的 `beginAnswer` 时随 `answer` 一起丢掉。
- 板面每帧取「有效的图」：`figOf(name)` = 课里的图（页面那份，已裁标签）合并 `answer.figs` 的增量；新图 `Y` 只在 `answer.figs` 里。`flashBasis`、`penSource` 等原来读 `this.lesson.figs[…]` 的地方都改用 `figOf`。

### 6.4 版面与镜头

- **新图**：`renderLive` 把「回答里有进度的 `fig.*` 操作、其图名是回答新图」也排进回答框：第一次出现的位置就是这张图块在回答框里的位置（与文字块同一个流，按操作顺序），高度用渲染器的 `height(fig, used)`（`solid3d` 固定 316，`plane2d` 是图的 `h`，≤ 360）。图块用现有的 `FigBlock`（`solid3d` 可以拖动旋转）。回答框已在镜头跟随里，所以新图出来时镜头跟着走。
- **接着画**：课里 F 的所有图块（包括后面列顶上的「钉住的副本」）在回答期间用合并后的图渲染。`FigBlock.fig` 改成可替换（`setFig(fig, fitFrom)`，清掉缓存的 SVG 串与笔迹路径）。`solid3d` 的比例与位置仍按**课里那张图**算（`figFit` 的点集取 `fitFrom`），所以原图不跳；新点已被 §4.4 第 2 条限在包围盒附近，画得下。`plane2d` 的坐标系 §4.4 已保证不变。
- **镜头**：今天回答里的 `fig.*` 操作只跟随回答框。改成：回答里最新的操作是课里图（接着画）上的 `fig.*` 时，镜头跟随这张图当前可见的那一份（与 `penSource` 选副本同一规则），图不在视野里时平移过去；之后回答框里出现新内容时再回到回答框。学生自己拖动、缩放时照旧停止跟随。
- **3D 重绘**：`solid3d` 渲染器本来每帧按操作进度重画，合并后的图里多出的点、线段由 `fig.show` 进度驱动，与课里的笔迹动画相同。

### 6.5 回答结束之后：清掉

| 做法 | 问题 |
|---|---|
| 留在板上 | 课的板面变成「课 + 历次回答」的函数：往回拖进度条、换倍速包、重开页面，板面都对不上；后面的讲稿说「连接 BE」时图上已有别的线，干扰；新图块插在列里会推开后面的版面 |
| 淡出但保留占位 | 同样改变版面，占位没有意义 |
| **清掉（选这个）** | 与现在的回答文字、标记一致；课的版面、后面的操作和槽位引用一概不受影响（它们只引用课里的实体，而课里的图对象从来没被改过：合并只发生在页面的「有效的图」上） |

学生要回头看，图在聊天记录里（§7）。「把这张图留在板上」是一个明确的产品需求时再做（§12.3 待定 3）。

---

## 7 保存与回放

- **存什么**：回答结束时（`qaCapture.turnEnd`）页面把这个回答的图存成一份**静态板图** `AnswerBoard`（`contracts/rest.py`）：`{v: 1, figs: {名: {fig: AnyFig, base: str | null, ops: FigOp[]}}}`。`fig` 是合并好的图（接着画的是页面那份课图 + 增量，已裁标签），`ops` 是这个回答里对这张图的全部 `fig.*` 操作（`show / pulse / mark / meas`），按顺序。只有回答画了图才有这一项。
- **怎么存**：`ChatMessageCreate` 加可选的 `board`，服务器用 pydantic 校验（`AnyFig` 判别联合），序列化后 ≤ 64 KB（实测一张 `solid3d` 约 2–5 KB），超了就丢掉 `board` 只存文字。`sessions/store.py` 的 `messages` 表加可空列 `board_json`（启动时与 `spoken` 同样的 `ALTER TABLE … ADD COLUMN` 迁移），`ChatMessage` 读出来带 `board`。
- **怎么回放**：聊天线程在这条回答下面画一个图卡：用 board-runtime 的渲染器把 `ops` 全部取进度 1 渲染成静态 SVG（`solid3d` 可拖动旋转），点一下放大。课页面里重放一节课不重放回答（与今天一致）。
- **隐私**：图是课的派生物，没有学生的话、没有声音；搜索仍只搜文字；日志不写图。
- **学习者证据不受影响**：证据在会话里按 `ask / check / play / study` 记（V10-ARCH §3），画图不新增、不改变任何证据。验收里用同一段脚本化回答（画图与不画图两个版本）比较证据表，逐条相同（§10.2 WP11-5）。

---

## 8 提示词 live@v4

### 8.1 选哪一版

- 新文件 `services/tutor/tutor/prep/prompts/live.v4.md`，头部 `name: live`、`version: 4`、`role: answerer`、`inputs: [mode, cheatsheet, rules, problem, figs, facts, entities, drawsheet]`。`prompt("live")` 取最新文件，所以它自动成为缺省；`prompt("live", 3)` 仍可读。
- `LiveAnswerer` 加构造参数 `draw: bool`（由 `chain.brain_factory` 按会话的 `greet.caps.draw` 传入；课里没有 `solid3d` / `plane2d` 图时也是 False）。`request()`：`p = prompt("live") if self.draw else prompt("live", 3)`；`p.version >= 4` 时 `mode`、`rules`、`drawsheet` 用 live 模块的新文字（下条），否则与 v1.0 一字不差。
- 固定短语 `MARKERS["live"]` 是「讲到一半」，v4 正文必须包含它（脚本化 mock 模型靠它认出现场回答请求）。
- 不受影响的：`CACHE_PROMPTS` 不含 `live`，`lesson_key` 只哈希写课提示词文件和 `prompts/__init__.py`，所以新加 `live.v4.md` 不改变任何课程缓存键。

### 8.2 新文字放在哪（`services/tutor/tutor/live/drawing.py`，新模块）

- `LIVE_MODE_V4[tier]`：`LIVE_MODE` 两档的文字，最后一条改为「只能指着『实体』里列出的对象，或者你在 `%` 画图行里新画的对象」。
- `rules_v4(tier)`：`RULES` / `RULES_GENERAL` 的第 1 条加「（`%` 画图行新画的除外）」，用 `str.replace` 生成，测试断言替换确实发生（`__init__.py` 的原文变了测试会红，而不是悄悄失效）。
- `drawsheet()`：画图速查，三部分：
  1. 从 `cheatsheet("model")`（函数不改）里按行首挑出 `solid3d` 相关行（模板、圆柱圆锥圆台、构造子 / 度量 / 关系）、`plane2d` 展开图行、点名行；
  2. 由 `boardscript.parser` 的常量拼一行 `plane2d` 词汇（`PLANE_CONSTRUCTORS`、`PLANE_MEASURES`、`PLANE_PREDICATES`，备课速查里没有单列）；
  3. live 自己的几行：三种头行、各种类允许的语句（§3.6 表）、`flat` 的写法、`Y` / `z` 命名、限额。
  课里没有 `solid3d` 也没有 `plane2d` 时，`drawsheet` 是一句「这节课不画图」，正文的画图一节随之不适用。

### 8.3 告诉模型什么（正文要点）

- 输出格式：四种行；`%` 块的两个位置，推荐写在承接句后面；承接句不超过二十个字、不引用画图里的东西。
- **什么时候画**：只有图能直接帮上忙时才画（看一个截面、一个面、补一条辅助线、标一个直角）；能指着现有的东西讲清楚就不画。画了就要讲到：在讲它的那一句用 `@n show Y.all` / `@n show F.OM` 让它随讲稿出现。
- 三种头行与限额；每种图能写的语句；`flat` 的写法与例子（§3.7 那段）；新的 `ask` / `prove` 以 `z` 开头；不改原图。
- 数与关系：画图行里只许 0、1 和题目原文里的数；关于新东西的关系结论必须 `prove` 并用 `{?…}` 说，或者用 `mark` 让内核确认。
- 小题：学生在作答小题时，不画会直接指出答案的线，图上不写答案。
- `<last>` 的新码 `draw`（「上一轮画的图没有通过检查」）。
- 续写重问的 user 消息（§5.5）写在 answerer 里，不在 `.md` 里。
- user 消息最后一句改为：「请用一到三句回答，第一句不超过二十个字：只输出 `%` 块（演算或画图，可选，推荐放在第一句后面）、`> ` 讲稿行和 `@n` 动作行；答不了就只输出 !fallback。」

---

## 9 时延与体验

以推荐位置为例（数字是本机实测与 v0.8 的量级，不是承诺）：

```
提问 ─▶ 模型首个 token（与今天相同）─▶ 承接句写完 ─▶ 编译 ≈6 ms ─▶ 配音（流式）─▶ 学生听到承接句
                                         │
                                         └▶ 模型写 % 块（约 100–200 token，与承接句播放重叠）
                                              └▶ 第二句的 '>' 出现：presolve（≈20–60 ms，≤1.5 s）
                                                   └▶ 第二句写完 ─▶ 编译 ≈6 ms（命中）─▶ live.fig ─▶ live.utt
                                                        └▶ 图随第二句的 @n 画出来
```

- **承接句不变快也不变慢**：它在 `%` 块第一行开始时就完整了（`%` 行和 `>` 行一样触发「上一句已完整」的信号），与 v1.0 相同的路径。
- **图在讲到它的时候出现**：图块随 `fig.show` 的进度按笔顺画出，时间由那一句的字时间戳决定（`bake_utt` 与 `live.times`），与课里画图同一套。
- **多出来的等待**：第二句要等 `%` 块写完；块限 20 行、约 150 token，按常见输出速度是 1–3 秒，基本被承接句的播放（约 2 秒）盖住。评测里量「承接句首音」与「图出现」两个时间（§11）。
- `LIVE_MAX_TOKENS` 保持 4096：画图多约 200 token，思考预算仍够；评测时看截断率再定。

---

## 10 工作包

### 10.0 分包规则

沿用 V10 §9.0：一个包一个代理，写入的文件互不重叠（「文件」列以外只读）；契约只经 `scripts/gen-contracts.sh` 生成；每包交代码、测试、`docs/handoff/V11-<包名>.md`（写实测数字与缺口）；名表 0 命中；`pnpm test` 不红；测试只用 mock，不调计费模型。`services/tutor/tutor/prep/prompts/__init__.py` 任何包都不许改；仓库里的 `services/tutor/tutor/prep/prompts/qa.v6 2.md`（未跟踪文件）不要动。

### 10.1 工作包

| 包 | 内容 | 文件（只有本包写） | 依赖 | 规模 |
|---|---|---|---|---|
| **WP11-0 契约** | `session.py`：`SolidAdd`、`PlaneAdd`、`LiveFig`、`ClientCaps.draw`、`DownMsg` 加 `LiveFig`；`rest.py`：`AnswerBoard`、`ChatMessage.board`、`ChatMessageCreate.board`；`kernel.py`：`PlaneScene.flat`（`FlatDecl`，可选，缺省不写进 JSON，原有场景的键不变）；生成 schema / TS；`check-names.py` 的 `ROOTS` 加本文 | `packages/contracts/contracts/{session.py,rest.py,kernel.py,__init__.py}`、`packages/contracts/{schema,ts}/*`（生成）、`packages/contracts/tests/test_contracts_v11.py`、`scripts/check-names.py` | — | S |
| **WP11-1 现场画图的语法与编译** | 解析器头行、`LIVE_ADD_HEADS` / `LIVE_NEW_KINDS` / `LIVE_ONLY_HEADS`、限额、`z` 命名、`FigBlock.live_lines`；编译器规则 6 豁免；只有 `qa live<k>` 能写；`flat` 的解析、编译器里调用 `plane.flat_pts` / `plane.flat_fold` 的位置（与 `_fold_net` 并列；两个函数由 WP11-2 实现，本包先放返回「不支持」的桩） | `packages/board-script/boardscript/{parser.py,nodes.py,compiler.py}`、`packages/board-script/tests/test_live_draw.py` | WP11-0 | M |
| **WP11-2 `flat`** | `plane.py` 的 `flat_pts` 检查与 `flat_fold` 折叠（替换 WP11-1 的桩）；内核 `kernel/plane.py` 的保距摊平（精确坐标、共面判断）；实测计时补进交接 | `packages/board-script/boardscript/plane.py`、`services/kernel/kernel/plane.py`、`services/kernel/tests/test_flat.py`、`packages/board-script/tests/test_flat.py` | WP11-1 | M |
| **WP11-3 内核截止时间** | `guard.deadline()` 上下文与 `deadline_hit()`；`MemoKernel` 不缓存截止生效过的结果 | `services/kernel/kernel/guard.py`、`services/tutor/tutor/prep/toolchain.py`（只改 `MemoKernel`）、`services/kernel/tests/test_deadline.py`、`services/tutor/tests/prep/test_memo_deadline.py` | — | S |
| **WP11-4 答题器** | `%` 块两个位置与头行分段（`produce` 在缓冲区以 `%` 开头时也发「上一句已完整」信号）；画图行过 `calc_problems`；新拼接顺序；`presolve`；`compile_sentence` 把画图行算作「回答自己的行」；增量提取与三项检查（§4.4）；图的防泄（§5.4，`poll.labels_state` 由本包加在 `poll.py`）；原因码与 `LAST_CODE`；续写重问；`yield LiveFig`；`drawing.py`（`LIVE_MODE_V4`、`rules_v4`、`drawsheet`）；`live.v4.md`；`request()` 选版本；`chain.py` 传 `draw` 与放行 `LiveFig`；更新钉住 live@v3 的三个旧测试 | `services/tutor/tutor/live/{answerer.py,drawing.py,chain.py}`、`packages/board-script/boardscript/poll.py`（只加函数）、`services/tutor/tutor/prep/prompts/live.v4.md`、`services/tutor/tests/live/{test_answerer_draw.py,test_drawing.py}`、`services/tutor/tests/prep/{test_v06_live.py,test_model_use_prep.py}`、`services/tutor/tests/live/test_answerer_learner.py`（只改版本断言） | WP11-1、WP11-3；WP11-2 前用 `net` 测另画 | L |
| **WP11-5 会话投递** | `_answer` 认 `LiveFig`、补 `turn`、走 `outbox`；`_speaker` 发图不计句；`greet.caps.draw` 传给 `brain_factory`；证据不变的回归 | `services/tutor/tutor/voice/session.py`、`services/tutor/tests/voice/test_session_live_fig.py` | WP11-0；用 WP11-4 的接口（先用桩 brain） | S |
| **WP11-6 板面** | `player.addLiveFig` 与 `answer.figs`；`figOf`；`renderLive` 放新图块；`FigBlock.setFig` 与 `fitFrom`；`solid3d` 渲染器按 `fitFrom` 定比例；镜头跟随课里图上的回答操作 | `packages/board-runtime/src/{player.ts,board.ts,fig3d.ts}`、`packages/board-runtime/src/figs/{solid3d.ts,registry.ts}`、`packages/board-runtime/src/live-fig.test.ts` | WP11-0 | M–L |
| **WP11-7 网页与聊天记录** | `VoiceClient` 解析 `live.fig`、`caps.draw`；`LessonPage` 接线；`qaCapture` 收集 `AnswerBoard`；聊天线程图卡；`sessions/store.py` 的 `board_json` 列与迁移、`sessions/api.py` 读写与 64 KB 上限 | `apps/web/src/voice/VoiceClient.ts`、`apps/web/src/LessonPage.tsx`、`apps/web/src/chat/{qaCapture.ts,Thread.tsx,FigCard.tsx,api.ts}`、对应 `*.test.ts(x)`、`services/tutor/tutor/sessions/{store.py,api.py}`、`services/tutor/tests/sessions/test_board.py` | WP11-0、WP11-6 | M |
| **WP11-8 端到端与评测工具** | 脚本化 mock 模型的画图场景（§10.3）；`v11-draw.spec.ts`；真实模型评测的题集与脚本（§11，只交工具与题集，不跑） | `services/tutor/tutor/testing/scenarios_v11.py`、`services/tutor/tutor/testing/provider_mock.py`（只加注册）、`apps/web/e2e/v11-draw.spec.ts`、`fixtures/eval/live_draw/{questions.json,README.md}`、`fixtures/tools/live_draw_eval.py` | 全部 | M |

**里程碑**：v1.1a = WP11-0、1、3、4（`net` 另画 + 接着画）、5、6、7；v1.1b = WP11-2（`flat`）与 WP11-8 的评测。v1.1a 结束时已能在 p01 上接着画、在展开图课上另画展开图。

### 10.2 各包验收

- **WP11-0**：新消息与字段的 JSON 往返；`LiveFig` 的 `fig` / `add` 恰好一个有值（校验器）；不带新字段时 `ClientCaps`、`ChatMessage` 的 JSON 与 v1.0 逐字节相同；契约新鲜检查通过。
- **WP11-1**：p01–p06、p08–p11、s08 与本机 `data/lessons/*/script.bs` 的解析、编译结果与改动前逐字节相同（`fixtures/golden/v04.sha256` 等原有回归不变）；`% on F` / `% fig Y` / `% calc` 各种组合的正反用例（每条错误一个用例，消息带行号）；备课 qa 里写头行报错；画图块的 `ask` 未被引用不报规则 6，演算块的照报；`flat` 在课的 fig 块里写是「看不懂」。
- **WP11-2**：p01 的 `flat F BDE O`：`len(B,E)`、`ang(B,E,D)` 与立体图里的精确值相同；不共面、共线、点不存在、缺参数各报一条；随机 50 个四棱锥 / 三棱柱截面的边长全等于立体里的边长（精确比较）；冷求解中位数 ≤ 60 毫秒。
- **WP11-3**：截止 0.2 秒时一个故意很慢的算子在 ≤ 0.3 秒内抛 `KernelTimeout`；截止外的求解行为与结果和原来完全相同；截止生效过的结果不进 `MemoKernel`、下一次无截止的求解给出完整结果。
- **WP11-4**（全部用脚本化 mock 模型）：
  1. §3.7 那段回答：送出 3 句，第 2 句前恰好一条 `LiveFig(name="Y")` 和一条 `LiveFig(name="F", add=…)`，增量只含新实体；第 1 句的 `Utt` 与不画图时逐字节相同。
  2. 第 2、3 句的编译命中 `MemoKernel`（计 `hits` / `misses`：整个回答只多 2 次 miss）。
  3. 每个原因码一个用例：`draw`（未定义点、改了原图范围、新点太远）、`draw_time`（桩内核睡过截止）、`draw_poll`（图上标出待答值）；位置一（块在第一句前）→ 整段重问；位置二（块在承接句后）→ 续写重问且第二次输出不重复承接句；重问后仍坏 → 不带图讲完或 `_fallback`，与 §5.5 一致。
  4. 不画图的回答在 v4 下与 v3 下编译出的句子逐字节相同（同一份模型输出，去掉 `%` 块）；`draw=False` 时请求的 system 与 v1.0 逐字节相同（live@v3）。
  5. `rules_v4` 的替换断言；`drawsheet` 只含 `solid3d` / `plane2d` 相关行；`prompt("live").id == "live@v4"`，`MARKERS["live"]` 在正文里；`prompt_digests()` 与 `lesson_key` 的回归用例不变。
  6. 日志扫描：没有题目、提问、讲稿、画图行的文字，只有原因码与计数。
- **WP11-5**：桩 brain 依次产出 `LiveFig, Utt, Utt`：整段流式与整句两种路径下页面收到的顺序都是 `live.fig` 在前；被新提问打断后不再发；同一段脚本化回答画图与不画图两个版本，`learner.db` 的证据逐条相同。
- **WP11-6**（vitest）：增量合并后课里原有实体的 SVG 与合并前逐字节相同（比例不跳）；回答结束后板面与从未回答过逐字节相同；旧回合的 `live.fig` 被丢；新图块在回答框里的位置随操作顺序；镜头目标在课里图上的回答操作时指向那张图可见的副本；`prefers-reduced-motion` 下新图整张出现。
- **WP11-7**：`board_json` 迁移对 v1.0 的库幂等；64 KB 上限；`GET` 会话消息带 `board`；线程图卡快照测试；旧消息（无 `board`）渲染不变；聊天搜索不受影响。

### 10.3 端到端（`apps/web/e2e/v11-draw.spec.ts`，脚本化 mock 模型，`pnpm test:e2e`）

1. 打开 p01 样例课，播到 b3 段，打字提问「为什么PC垂直于平面BDE」→ mock 回答 §3.7 那段 → 断言：承接句先出现在字幕；回答框里出现 `lt-fig-plane2d` 图块；F 图块里出现新的 `zc1` 相关笔迹（`data-ent` 计数 +N）；镜头在 F 上的回答操作期间包含 F 的可见副本；回答结束 600 毫秒后图块消失、F 的 SVG 与提问前截图一致；课从 b3 被打断那句的句首继续。
2. 同一提问，mock 的 `%` 块里写一个不共面的 `flat` → 续写重问 → 第二次不画图 → 断言：字幕没有重复承接句，回答框没有图块，没有 `model_fallback` 提示。
3. 作答小题期间提问，mock 画出待答长度的 `meas` → 断言：该回答被换成兜底，页面上从未出现过那个值（DOM 全程监听）。
4. 聊天线程：回到会话列表打开这次会话，回答下面有图卡，点开能看到 `Y` 的平面图与 F 的新线段。
5. 旧页面：`caps.draw` 不发时，同一提问请求的 system 是 live@v3（mock 记录请求），回答里没有 `live.fig`。

### 10.4 共同验收

- `pnpm test` 全绿（名表 0 命中、契约新鲜、两个 Python 环境、tsc、vitest）；`pnpm test:e2e` 全过，现有 e2e 不改也全过。
- `shasum -a 256 services/tutor/tutor/prep/prompts/__init__.py` 前 16 位仍是 `714c68c6afc39cb7`；`lesson_key` 回归用例不变；精确档 p01–p06 编译结果不变。
- 交接文档写清实测数字与缺口；`README.md` 的「现场回答」一段加一句「回答可以在图上接着画或另画一张平面图」。

---

## 11 真实模型小评测（手动、可选，按用户的花费上限）

- **题集** `fixtures/eval/live_draw/questions.json`：24 个提问，分布在 p01（四棱锥二面角）、p02（直三棱柱线面角）、`ld42825afe3`（正方体异面直线）、`l914972cbe6`（圆柱侧面展开）四节课的不同段落：
  - A 类 8 个「补一笔就清楚」（为什么 OM 平行于 PA、这个垂足在哪）；
  - B 类 8 个「要单独看一个面 / 截面」（三角形 BDE 长什么样、展开以后 A 到 B' 怎么走）；
  - C 类 4 个「不用画」（对照，检查不乱画）；
  - D 类 4 个「作答小题期间」（检查不画出答案）。
  每题写期望：要不要画、画什么（实体集合，人工判断用）、不许出现的值。
- **脚本** `fixtures/tools/live_draw_eval.py`：读本机配置的 `answerer` 角色，逐题跑 `LiveAnswerer`（真实编译、无配音），输出 CSV：是否画、画图是否一次通过、重问次数、原因码、是否兜底、句数、承接句编译完成时刻、`live.fig` 产出时刻、输出 token 数、费用；另存每题的画图行供人工看（本地文件，不进仓库）。
- **规模与花费**：24 题 × 最多 2 次请求 ≈ 48 次，每次约 6–8k 输入、≤ 1k 输出；按本机记忆里的花费上限（Claude API 累计 ≤ 40 美元、百炼 ≤ 5 元）是很小的一笔；跑之前打印预估、超出预算的提供方跳过。
- **门槛**（v1.1 发布前）：A、B 类画图一次通过率 ≥ 70%、经续写重问后 ≥ 85%；C 类乱画 ≤ 1 题；D 类泄露 0；兜底率不高于同一题集在 live@v3 下的兜底率；承接句编译完成时刻中位数与 live@v3 相差 ≤ 300 毫秒；画图出现时刻中位数 ≤ 承接句之后 4 秒。错的关系结论 0（由编译器保证，评测只复核）。
- 人工看：每题的图是否「讲到的就是画出来的」，打三档分；记进交接文档，不进仓库数据。

---

## 12 风险、不做与待定

### 12.1 风险

1. **模型写不对画图行**：模型层语法比动作行复杂得多。缓解：速查只给两种图；§3.7 的完整例子；续写重问；评测门槛。不达标时可以只开「接着画」（`on`），关「另画」（`drawsheet` 少两行即可，开关在 `drawing.py`）。
2. **承接句之后多等**：模型写 `%` 块的时间叠在第二句前面。缓解：限 20 行；放在承接句后；评测量化。
3. **辅助线本身泄露选择题答案**（§5.4 查不到的那类）。缓解：提示词明令；D 类评测；作答小题期间可以整体禁止画图（`drawing.py` 一个开关，评测不过就打开）。
4. **接着画让人以为「课的图被改了」**：回答结束就清掉，学生可能想留着。聊天记录里的图卡兜底；是否钉到板上留作待定。
5. **内核长尾**：截止时间兜住；截止生效的结果不缓存。截止依赖往工作线程注入异常，与现有超时机制相同，没有新的风险面。
6. **`MemoKernel` 的场景键含行号**：拼接顺序一旦改动，缓存命中会悄悄掉。WP11-4 的验收 2 数命中次数守住它。

### 12.2 不做（本版刻意不做）

`plot2d` / `diagram` 的现场画图；一个回答画两张新图；改课里已有的实体或相机（`view`）；把回答里的图带到后面的课；生成插图；在聊天图卡里继续提问。

### 12.3 待定问题（本文先按括号里的做法写，请 lead 定）

**已定（2026-12-15）：** 1 推荐写在承接句后面，第一句前面也接受；2 固定 `Y`；3 回答结束清掉，聊天记录里留图卡；4 `plot2d` 接着画不进 v1.1；5 不做自由坐标示意图；6 作答期间允许画，只查图上的字，D 类评测不过再关。另：学生的典型问法（「为什么这个平面……」）多半要截面，所以 WP11-2（`flat`）并进 v1.1a，不等 v1.1b。

1. **`%` 块的推荐位置**：承接句后面（本文的选择，首音不受影响、但画图错只能续写重问）还是第一句前面（v3 的位置，可整段重问、首音晚几十毫秒到一两秒的写块时间）。
2. **新图名**固定 `Y`（本文）还是允许模型起名（更自然，但要多一套重名规则）。
3. **回答结束后图的去留**：清掉（本文）；如果要「留在板上」，需要定义它在列里的位置、往回拖进度条时的行为、下一次回答能否引用它。
4. **`plot2d` 接着画**（切线、一条水平线）放不放进 v1.1b：需要「不改窗口」的检查与 `plot2d` 的增量格式，约一个 M 包。
5. **自由坐标的示意平面图**（讲一个一般定理时画个任意三角形）：本文不允许；若要，需规定「示意图上量出的长度不能说」。
6. **作答小题期间是否一律不许画图**：本文允许、只查图上的字；更保守的做法是作答期间 `draw=False`。

---

## 13 名字

| 名字 | 是什么 |
|---|---|
| `% on F` / `% fig Y <种类>` / `% calc` | 现场回答 `%` 块里的三种头行 |
| `Y` | 现场另画的那张图的保留名（与 `Z` 同类） |
| `flat` | `plane2d` 的现场专用语句：把立体图里共面的点按真实形状摊平 |
| `LIVE_ADD_HEADS`、`LIVE_NEW_KINDS`、`LIVE_ONLY_HEADS` | 解析器里接着画 / 另画允许的语句头与种类 |
| `FigBlock.live_lines` | 图块里来自现场回答的语句行号（规则 6 豁免、诊断归属） |
| `live.fig`（`LiveFig`）、`SolidAdd`、`PlaneAdd` | 下行消息：另画的整张图或接着画的增量 |
| `ClientCaps.draw` | 页面声明能画现场图 |
| `AnswerBoard`、`board_json` | 聊天记录里一条回答的静态板图 |
| `presolve`、`DRAW_BUDGET_S`、`guard.deadline` | 第二句开始时的画图求解、画图求解的时间上限、内核截止时间 |
| `draw`、`draw_time`、`draw_poll` | 画图失败的原因码 |
| 续写重问 | 只送出承接句时、从 `%` 块接着写的那一次重问 |
| `drawsheet`、`LIVE_MODE_V4`、`rules_v4` | live@v4 的新输入与新文字，在 `live/drawing.py` |

---

## 14 名表检查

本文写好后：复制到临时目录的 `docs/handoff/` 下，用 `scripts/py python scripts/check-names.py --root <临时目录>` 检查；本文进入仓库的检查范围由 WP11-0 在 `ROOTS` 里加上。

2026-12-15：本文的副本 0 命中。

---

## 15 v1.1 落地状态（2026-12-15）

**提交**（都在 main）：3fb7798 设计；da17827 WP11-0 契约；a1aeba9 WP11-3 内核截止时间；a4ea619 WP11-1 语法与编译；ec7fa85 WP11-6 板面；27f71e8 WP11-2 `flat`；86b46f6 WP11-5 会话投递；0864d81 WP11-4 答题器与 live@v4；9ba58be WP11-7 网页与聊天图卡；fee2088 WP11-8 端到端与评测工具。各包的实测与偏差见 `docs/handoff/V11-*.md`。

**验收**：`pnpm test` 全绿（Python 7577、ingest 176、board-runtime 619、web 817，名表 0 命中）；`prompts/__init__.py` 哈希仍是 `714c68c6afc39cb7`；58 份课脚本的编译结果与改动前逐字节相同。端到端在单独的栈上跑：新增 5 条全过（连跑 3 遍 15/15），全套 94 过 / 4 失败，4 条都是 v1.0 已知的失败，没有回退。协议模拟服务要加场景 `live_draw`（`--scenario cube,series,live_draw`）。

**真实模型评测**（§11，answerer = Claude Opus 5.5，24 题 × v3 / v4，花费 1.69 美元）：

| 指标 | v3 | v4 | 门槛 | 结论 |
|---|---|---|---|---|
| A、B 类一次画成 | 0/16 | 13/16（81%） | ≥ 70% | 过 |
| A、B 类重问后画成 | 0/16 | 14/16（88%） | ≥ 85% | 过 |
| C 类乱画 | 0 | 0 | ≤ 1 | 过 |
| D 类泄露 | 0 | 0 | 0 | 过 |
| 兜底 | 11/24 | 9/24 | 不高于 v3 | 过 |
| 承接句编译完成中位数 | 2.38 秒 | 3.15 秒 | 相差 ≤ 300 毫秒 | **没过**（+0.77 秒；输入中位数 5.0k → 7.7k token，输出 172 → 230） |
| 图在承接句之后出现中位数 | — | 1.0 秒 | ≤ 4 秒 | 过 |

**缺口与下一步**：
1. 兜底率两版都高（v4 9/24）。v4 的 9 次里 8 次是 `relation`：多数是第二、三句里的「垂足」「垂直于这个平面」「平移成相交直线」这类没有 `{?}` 槽位的关系词，失败时承接句和前面的句子已经播出，没有重问的机会。计划：只播了承接句时，任何可重问的原因都走续写重问（今天只有画图失败走）；已经播了两句以上时，坏的那句直接丢掉、安静结束，不再接 `_fallback`。
2. 承接句慢了 0.77 秒：画图速查让输入多了约 2.7k token。可以压缩速查，或者只在有图可画的段落给全量。
3. 人工三档打分（讲到的是不是画出来的）还没做；原始输出在本机 `.results/live-draw-2026-12-15/answers.jsonl`，不进仓库。

### 15.1 修兜底（2026-12-16，52764ff，交接 `docs/handoff/V11-FIX1.md`）

改动：只播了承接句时，任何可重问的原因都重问一次（画图块坏用续写重问，后面的句子坏用 `reask_next`）；已经播了两句以上时，坏的那句丢掉、安静结束（原因码 `trimmed`，不接 `_fallback`、不报 `model_fallback`）；「异面直线所成角」当概念名说时不算关系词（别的被拦的词在上下文里都是真的关系结论，没有放松）；画图速查从约 2.7k 字压到 1.5k 字（有立体图的课不再提供另画 `solid3d`）。v3 的系统提示词仍与 v1.0 逐字节相同，两版都享受前两条。

同一 24 题重跑（花费 1.85 美元）：

| 指标 | v3 前 → 后 | v4 前 → 后 |
|---|---|---|
| 兜底 | 11/24 → 3/24（3 次都是模型自己 `!fallback`） | 9/24 → **0/24** |
| 丢掉最后一句（`trimmed`，剩下承接句 + 一句） | — → 6 | — → 7 |
| A、B 类一次画成 / 重问后画成 | — | 13/16 → 13/16；14/16 → 15/16 |
| C 类乱画 / D 类泄露 | 0 / 0 | 0 / 0 |
| 输入中位数（token） | 5.0k | 7.7k → 6.9k |
| 承接句编译完成中位数 | 2.38 → 2.33 秒 | 3.15 → 4.13 秒 |

承接句时间是双峰的（一半 1–2 秒，另一半 4–10 秒）：模型有时先想几秒才写第一行（Opus 5.5 关不掉思考，已经是 effort low）。两次运行之间波动比 v3/v4 之差还大，输入变短没有带来可见的改善。这一项仍未达门槛；页面在提交问题后立刻播放的 `_filler` 能盖住一部分等待。想再快只能给「现场回答」角色配一个更快的模型。
