# V02-DESIGN 交接：v0.2 的设计、脚手架和四个包的分工

2026-12-07。基线 v0.1（HEAD `7f0d1dd`）。先读 [`docs/V02-ARCH.md`](../V02-ARCH.md)（规格），再读本文（谁做什么、接口、验收）。本轮没有执行任何 git 写操作，改动都在工作区里。

v0.2 加两种图：函数图像（`plot2d`，p03）和化学方程式（`chem`，p04）。这一轮只做了设计和脚手架：契约、分派桩、手写课程、材料图、样例和各包的验收测试。四个包可以同时开工，互不等待：每个包都对着 `fixtures/golden/p03.*`、`p04.*` 开发。

## 1 现在的状态

```bash
pnpm test        # 全绿。v0.2 的验收测试在桩还没换掉时是 skip，不是 fail
```

| 已经有的 | 位置 |
|---|---|
| 规格 | `docs/V02-ARCH.md` |
| 契约（已重新生成 schema 和 TS） | `packages/contracts/contracts/{lesson,kernel,common,ports}.py`、`schema/any-scene.schema.json` |
| 内核分派 + 两个桩 | `services/kernel/kernel/engine.py`（`_route`）、`func.py`、`chem.py`（`STUB = True`，调用即 `NotImplementedError`） |
| 运行时登记表 + 三个占位 | `packages/board-runtime/src/figs/{registry,solid3d,plot2d,chem,table,index}.ts`；`board.ts`、`layout.ts` 已接好 |
| 编译器的开关 | `boardscript.FIG_KINDS`（现在只有 `solid3d`） |
| 手写课程 | `fixtures/scripts/p03.bs`（5 段 21 句，13 条问答）、`p04.bs`（5 段 25 句，17 条问答），各带 `_fallback`、`_filler` |
| 材料 | `fixtures/golden/d3.png`、`d4.png` 和真实 OCR 的 `d3.index.json`、`d4.index.json`；工具 `fixtures/tools/make_materials_v02.py` |
| 样例 | `fixtures/golden/p03.{scene,kernel,lesson}.json`、`p04.*`；工具 `fixtures/tools/build_golden_v02.py`（`--check` 校验新鲜度） |
| 问答向量 | `fixtures/qa_vectors.json` 加了 p03 228 条、p04 225 条 |

实际跑出来的效果：`tutor-prep p03` / `p04` 现在会在「script」阶段失败并列出语法错误（解析器还不认识新语句），这是预期的中间状态；`/?lesson=golden-p03`、`golden-p04` 能播完（vitest 里的 jsdom 播放器，另在浏览器里各开了一次：Vite 起在 5391 端口、假时钟拖到结尾，控制台没有报错，材料上的划线、圈、涂色都落在对的字上），图是占位框，`\ce{…}` 因为 mhchem 还没打开显示成等宽的原文。

## 2 分工

**原则：只动自己名下的文件。要动别人的，写进自己的交接文档，不要直接改。** 契约（`packages/contracts`）、样例（`fixtures/**`）、`docs/V02-ARCH.md` 归负责人；觉得规格或样例有错，写下来，不要改样例去迁就实现。

| 包 | 名下的文件 | 不许动 |
|---|---|---|
| **kernel-func** | `services/kernel/kernel/func.py`、新建的 `kernel/func_*.py`、`services/kernel/tests/test_func*.py` | `engine.py`、`exprs.py`、`reader_zh.py`、`guard.py`、`chem*.py`（只 import，不改） |
| **kernel-chem** | `services/kernel/kernel/chem.py`、新建的 `kernel/chem_*.py`（词典、规则表）、`services/kernel/tests/test_chem*.py` | 同上，另加 `func*.py` |
| **compiler** | `packages/board-script/boardscript/**`、`packages/board-script/tests/test_v02*.py`（原有测试文件只在必须时改，并说明） | `services/**`、`fixtures/**` |
| **runtime** | `packages/board-runtime/**`、`apps/web/**`（`src/voice/` 除外） | 契约的生成物 `packages/contracts/ts/index.ts` |

两个内核包共用的文件都是只读的。需要朗读器里没有的读法（区间、化合价、物质名），写在自己的 `func_*.py` / `chem_*.py` 里，可以调用 `reader_zh.spoken`、`reader_zh.zh_int`、`reader_zh.latex`、`reader_zh.space_latin`。需要标量式解析，用 `exprs.parse_scalar(text, resolve, line)`：它的白名单里没有 `exp`、`ln`、`e`，函数体的文法请在 `func_*.py` 里另写一份（同样用 Lark、同样不 `eval`），不要改 `exprs.py`。

依赖：**不新增任何依赖**，不动根目录的 `package.json`、`pnpm-lock.yaml`、`pyproject.toml`、`uv.lock`。mhchem 是 `@mathjax/src@4.1.3` 自带的扩展，它用的 `mhchemparser@4.2.1`（Apache-2.0）已经作为 MathJax 的依赖装在 `node_modules` 里；SymPy、Lark 都是现成的。确实缺东西就写进交接文档。

## 3 包与包之间的接口

```
.bs ──compiler.parse──▶ AnyScene ──KernelPort.evaluate──▶ KernelResult ──compiler.compile/bake──▶ Lesson ──runtime──▶ 板面
            (boardscript)              (kernel.Kernel → func / chem)                              (figs/*)
```

1. **compiler → kernel**：`contracts.PlotScene` / `ChemScene`，形状以 `fixtures/golden/p03.scene.json`、`p04.scene.json` 为准（逐字段相等，含 `line`）。编译器照旧只认 `KernelPort`，不 import `kernel`。
2. **kernel → compiler**：`contracts.KernelResult`，以 `p03.kernel.json`、`p04.kernel.json` 为准（哪些字段逐字相等见 V02-ARCH §6）。编译器从里面读：`facts[名].spoken / latex`（槽位，含自动的物质、元素事实）、`proofs[名].status / spoken / board`、`checks`、`warnings`，以及 `fig`（检查实体是否存在：`curves`、`pts`、`pieces`、`span`、`tables`；`terms`、`bridges`），并把 `fig` 原样放进 `Lesson.figs`。
3. **kernel 内部**：`engine.Kernel.evaluate / holds` 已按 `kind` 转给 `func.evaluate(scene, op_timeout_s)` / `func.holds(scene, rel, op_timeout_s)`（`chem` 同）。签名不要改。出错抛 `kernel.errors.KernelError(msg, line)`。实现完成后删掉模块里的 `STUB = True`，验收测试自动开始跑。`chem` 另外公开 `oxidation_tex(formula) -> dict[str, str]`。
4. **compiler → runtime**：`contracts.Lesson`，以 `p03.lesson.json`、`p04.lesson.json` 为准。新东西只有：`fig.show` / `fig.pulse` / `fig.meas` 的 `ents` 里出现新的实体字符串（V02-ARCH §2.3 两张表，写法固定、不含空格），和新动作 `fig.grid { fig, table, cells }`。
5. **runtime 内部**：`figs/registry.ts` 的 `FigRenderer`；占位渲染器带 `stub: true`，表格是 `TABLE_STUB`。换成真实现后删掉标记，`figs.test.ts` 里的 `skipIf` 块自动开始跑；它们靠 V02-ARCH §5.2–§5.4 列的 `data-*` 属性找元素。

对着样例开发时互不依赖：compiler 用 `tests/conftest.py` 的 `StubKernel`（回放 `p0x.kernel.json`）；runtime 直接读 `p0x.lesson.json`；两个内核包读 `p0x.scene.json`。

## 4 各包要做的事和验收

### 4.1 kernel-func

实现 `kernel/func.py` 的 `evaluate`、`holds`（V02-ARCH §2.1、§4.1），删掉 `STUB`。

```bash
scripts/py pytest services/kernel -q        # test_func_golden.py 不再 skip，全部通过；原有 161 条不能坏
```

`test_func_golden.py`：与 `p03.kernel.json` 的规范字段逐字相等；窗口、刻度、采样满足性质；`holds` 的 12 个真假；6 种坏输入各带正确行号；`check` 不一致时以内核值为准；单题 1 秒内。请另写 `test_func_*.py` 覆盖：别的多项式（重根、没有实零点的导数、常数函数）、开区间上的 `max` 报错、`rising` / `falling`、朗读表、白名单文法拒绝注入。

### 4.2 kernel-chem

实现 `kernel/chem.py` 的 `evaluate`、`holds`、`oxidation_tex`（V02-ARCH §2.2、§4.2），词典放 `kernel/chem_names.py`，删掉 `STUB`。

```bash
scripts/py pytest services/kernel -q        # test_chem_golden.py 不再 skip，全部通过
```

`test_chem_golden.py`：与 `p04.kernel.json` 全等（图也是规范的）；6 条方程式的配平（含一条离子方程式）；15 个化学式的化合价；MnO₂ + HCl 的得失电子、读法和线桥标注；`holds` 的真假；7 种坏输入的行号；1 秒内。请另写 `test_chem_*.py` 覆盖：带括号的化学式、过氧化物、配不平和配法不唯一的报错、歧化反应报「不支持」、词典外物质的 warning。

### 4.3 compiler

`grammar.lark`、`parser.py`、`compiler.py`、`bake.py`（V02-ARCH §2）。做完把 `"plot2d"`、`"chem"` 加进 `parser.FIG_KINDS`（可以先加一个）。

```bash
scripts/py pytest packages/board-script -q  # test_v02_golden.py 不再 skip；原有 121 条不能坏
```

`test_v02_golden.py`：p03 / p04 解析出的场景与样例相等；用回放内核编译并烘焙后与 `p0x.lesson.json` 相等（引文四边形容差 0.002），并且没有调用过 `holds`；`lint` 没有任何警告；20 条规则反例各报出（行号, 规则号）；8 条语法错误各只报一行；`grid` 的选格；最后一条在两个内核模块都实现以后做端到端比对。需要改的地方（供参考，不是全部）：

- `parser.py`：按种类分派模型层语句头；`func`、`span`、`rxn`；`let` 的两种右值；`ref_args` 里的数字；动词 `grid`；种类各自的度量 / 谓词白名单。`nodes.FigBlock.scene` 的类型换成 `AnyScene`。
- `compiler.py`：`_model_ok`（先定义后使用）按种类分支；规则 2 的白名单来源加上 `func` / `span` / `rxn` 行；`_ent` 按种类分支（两张实体表）；`_op` 里 `mark` / `view` / `meas` 对新种类的拒绝；`grid`；问答动词表加 `grid`；`self.figs[…].edges` 只对 solid3d 有意义。
- `bake.py`：V02-ARCH §2.5 的三条。

注意别让 v0.1 的行为变：`fixtures/tools/build_golden.py` 重新生成的 p01 / p02 应该和现在的文件一字不差，原有的编译测试是逐数比对的。

### 4.4 runtime

`figs/plot2d.ts`、`figs/chem.ts`、`figs/table.ts`、`typeset.ts`（打开 mhchem），`apps/web` 的首页卡片和提示文案（V02-ARCH §5）。

```bash
pnpm --filter @lt/board-runtime test        # figs.test.ts 的三个 skipIf 块开始跑；原有用例不能坏
pnpm -r --if-present typecheck
pnpm --filter web test
```

`figs.test.ts` 现在已经在跑的部分（登记表、表格块的位置、p03 / p04 在播放器里从头到尾、纯函数性）要保持通过。真实现的验收是那三个 `skipIf` 块，外加请你自己在浏览器里看 `/?lesson=golden-p03`、`golden-p04`（`pnpm exec vite --bypass-lock --port <非默认端口>`），截图写进交接文档；不要覆盖 `docs/demo/*.png`。e2e 的基准图只在你改了 v0.1 的样式时才需要重录。

## 5 负责人这一轮动过的、不在四个包名下的文件

| 文件 | 改了什么 | 为什么 |
|---|---|---|
| `packages/contracts/**` | 新模型、`fig.grid`、`Fact.kind` / `float`；`tests/test_contracts.py` 的动作清单加一项；新的 `tests/test_contracts_v02.py`（v0.2 样例的结构和数值断言，一直在跑） | 任务本身 |
| `services/kernel/kernel/engine.py` | `_route` 和 `evaluate` / `holds` 开头的分派；类型标注换成 `AnyScene` | 分派桩 |
| `services/kernel/tests/test_v02_routing.py` | 新增：分派本身的测试（与桩是否换掉无关） | 同上 |
| `packages/board-script/boardscript/parser.py`、`__init__.py` | 加 `FIG_KINDS`，`fig` 行的种类检查改成查它（报错文案相应变了） | 给验收测试一个开关 |
| `packages/board-script/tests/conftest.py` | `MATERIAL` 加了 p03 → d3、p04 → d4 | 新测试要用 |
| `packages/board-runtime/src/{board,layout,index,golden,fig3d.test}.ts` | 板面走登记表；`BoardItem` 多了 `table`、图块可带高度；`collectItems` 处理 `fig.grid`；`RUNTIME_VERSION` 改成 0.2.0 | 登记表脚手架；`Lesson.figs` 的类型变成联合以后 v0.1 的代码要过类型检查 |
| `services/tutor/tests/prep/test_modelport.py`、`test_cli.py` | 「有题目、没有脚本」的例子从 p03 换成 p05 | p03 现在有脚本了 |
| `apps/web/e2e/demo.spec.ts`、`e2e/assets/unknown-p05.png` | 「未知题目」的用例改用 p05（新画了一张图）；旧的 `unknown-p03.png` 还在，没人引用 | 同上。**这条 e2e 没有重跑**（要起默认端口上的三个进程） |
| `fixtures/tools/check_reveals.py` | 非 solid3d 的图跳过「转图」检查；物质、元素名不当作「算出来的值」 | 让它能检查 p03 / p04（两节课都报 ok） |
| `scripts/check-names.py` | 检查范围加上 `docs/V02-ARCH.md` | 新文档里定义了名字 |

## 6 两节课是怎么核对的

- **数学和化学**：`build_golden_v02.py` 里用 SymPy 独立算，并对题目文件里的答案断言：p03 的增减区间、最大值 3（x = −1 或 2）、最小值 −1（x = −2 或 1），另外验证 f′ 的正负集合就是增减区间、每个采样点都在曲线上；p04 的六个系数 2、16、2、2、5、8，四个化合价 +7、+2、−1、0，转移 10 个电子（2 × 5 = 10 × 1），每种元素两边原子数相等。`packages/contracts/tests/test_contracts_v02.py` 再从样例文件本身重查一遍。
- **讲稿里的数**：脚本里没有手写的计算结果；工具里有一遍规则 2 的检查（它拦下过一处 `jot` 里的 `f'(x)=0`，已改成 `eq`）和规则 6 的检查（拦下过一个没用到的 `ask`）。样例课里每句 `say` 都不含阿拉伯数字。
- **出现时机**：`check_reveals.py` 对两份样例都是 ok（值不早于它被念到的 300 毫秒）。
- **问答**：写法和 FIX1 一样分三批。第一批（看着分支写的）p03 88 句、p04 92 句；第二批（只看题目和讲稿写的）p03 19 句里当时只命中 6 句、p04 21 句命中 7 句，另有 3 句被**错的分支**接走（「求导有什么用」「氯化氢的系数为什么是十六」「生成一摩尔氯气转移多少电子」）。据此补了触发短语、删掉两个太宽的关键词（p04 的「浓盐酸」「为什么是十」）、新增四条分支（p03 q13 极值点的判断；p04 q15 每摩尔氯气转移的电子、q16 每个原子得失几个电子、q17 氯化钾和氯化锰的系数）。第三批各 10 句新问法：p03 当时 2 句答对、2 句答偏，p04 0 句命中、1 句答偏；再补一轮后，三批里除了下面列的全部到达预期分支。所有问法和它们现在到达的分支都在 `qa_vectors.json` 里（Python 和 TS 两份匹配器都对得上）。

## 7 缺口

- **字面匹配的问答对新问法的命中率低**（见上：没看过触发短语写的问法，第一次只中三成左右）。向量里如实记成 `_fallback` 的有：「为什么分成三段」「这个表怎么看」「三是怎么算出来的」「转移电子的物质的量」「氧化产物和还原产物的比」等。还有两处答得不够准、但没法靠加短语解决：「f(0)等于多少」会被端点求值的分支接走（讲的是代入的方法，例子是 x = −2）；「生成两摩尔氯气转移多少电子」会被「每摩尔氯气转移二摩尔电子」那条接走（要学生自己乘）。匹配器把 `f(1)`、`f(2)` 里的 `(1)`、`(2)` 读成「第几问」，负号不算字，所以 `f(2)` 和 `f(-2)` 分不开；脚本里已按这个行为安排了触发短语，匹配器本身没动。
- **浏览器里只看过占位状态**（拖到结尾各看了一眼，没有逐句听、逐句看）。mhchem 只在 Node 里试过（`\ce{2KMnO4 + 16HCl = …}`、单独的 `\ce{Mn}`、`\ce{)2}`、`\ce{^2-}` 能排出 SVG），没在 Vite 的页面里试过，也没看过排出来的样子。
- **e2e 没有重跑**；`demo.spec.ts` 的「未知题目」一条改了素材和文字，没验证。`docs/demo/*.png` 没动。
- 验收测试是按规格写的、还没被任何实现跑过，里面可能有和规格对不上的地方；发现了请报给负责人，不要改测试凑数。
- `tutor-prep p03` / `p04` 在编译器完成前会失败（语法错误）；`README.md` 还没有提 v0.2。
- 规格里留给实现的自由度：plot2d 的窗口、刻度、采样（只查性质）；渲染器的配色、间距、块高。
- 没有做的见 V02-ARCH §7。
