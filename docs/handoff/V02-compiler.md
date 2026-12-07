# V02-compiler 交接：板演脚本的 plot2d / chem（`packages/board-script`）

> **2026-12-07 补记**：v0.2 评审之后规则 2 管到了 `eq` 行和讲稿里的汉字数词（缺陷 5），紧跟在公式后面的槽位并进同一段公式（缺陷 14），`show` 一条内核画不出的线桥是规则 1 的错误（缺陷 8），本文相应的说法已经过时，以 [FIX2](FIX2.md) §4 为准。

2026-12-07。规格是 [`docs/V02-ARCH.md`](../V02-ARCH.md) §2，分工见 [`V02-DESIGN.md`](V02-DESIGN.md) §4.3。本轮没有执行任何 git 写操作，没有新增依赖。

## 1 现在的状态

`boardscript.FIG_KINDS` = `solid3d`、`plot2d`、`chem`。p03.bs、p04.bs 解析出的场景与 `p0x.scene.json` 相等；用回放内核（`tests/conftest.py` 的 `StubKernel`，回放 `p0x.kernel.json`）编译并烘焙后与 `p0x.lesson.json` 相等（引文四边形容差 0.002），`lint` 没有任何警告，全程没有调用 `kernel.holds`。v0.1 的行为没变：原有 121 条测试原样通过，p01 / p02 逐数相等。

**真内核已经接上。** 我开工时 `kernel/func.py`、`kernel/chem.py` 还是脚手架，先对着回放内核做完；收尾时两个内核模块都已经去掉了 `STUB`，于是：

- `test_v02_golden.py::test_with_the_real_kernels` 两条不再 skip，都通过：p03 / p04 经真内核编译并烘焙，与样例相等（p03 的窗口、刻度、曲线采样按规格不比）。
- `test_v02_compiler.py` 末尾加了 10 条走真内核的测试（内核包不可用或还是脚手架时自动 skip）：两份脚本 `lint` 无警告；编译器留给内核的 6 种错误各回到正确的行；`check` 不一致；一条离子方程式（物质 id `MnO4_m`、`Fe_2p`、`H_p` 两边对得上）；一个样例之外的二次函数。
- `scripts/py tutor-prep p03 --tts silent --data <临时目录>`、`p04` 同样，都是退出码 0。生成的 `lesson.json` 和样例比：讲稿、动作、`at`、`ents`、`cells` 全等，只有引文四边形差在 0.002 以内。临时目录已删，没有动 `data/`。

## 2 接口上的变化

公开函数的签名都没变（`parse`、`compile`、`compile_detailed`、`lint`、`bake`、`bake_utt`）。变的是：

- `Script.scenes` 的元素现在是 `Scene | PlotScene | ChemScene`（`nodes.SceneT`）；`FigBlock.seg_lines` 只对 solid3d 有内容。
- 编译器发给 `KernelPort.evaluate` 的就是这三种场景之一。内核返回的 `fig.kind` 与场景的种类不一致时，报在 `fig` 行（`rule=None`），该图的引用不再连带报错。
- 新动词 `grid`，新动作 `fig.grid`；`show` / `pulse` / `meas` 的 `ents` 按图的种类解释。
- `boardscript.parser` 另外公开两个纯文本函数，编译器用它们从 `rxn` 行算物质 id 和元素：`species_id("MnO4^-") == "MnO4_m"`、`formula_elements("Ca(OH)2") == ["Ca", "O", "H"]`（不是化学式时返回 `None`）。

## 3 实现了什么

### 3.1 文法和解析（`grammar.lark`、`parser.py`）

- `fig <名> <种类>`；每种图的语句头在 `parser.KIND_HEADS`。写错种类的语句是那一行的语法错误。
- **plot2d**：`func f(x) = <式>`、`span [a, b]`（四种开闭）、`let g = deriv(f)`（进 `funcs`）、`let A = at(f, <标量式>)`（进 `lets`）、`ask` / `prove` / `check`。度量和谓词的白名单是 `PLOT_MEASURES`、`PLOT_PREDICATES`。参数都是叶子，写回成字符串（去空白，`^` → `**`）；不接受嵌套调用和 `;` 后的命名参数。
- **chem**：`rxn` 行用正则读（`_rxn`），不走 Lark。箭头是两边带空白的 `->`、`=`、`<=>`，恰好一个；物质之间是两边带空白的 `+`；化学式按 §2.2 的文法，另外检查括号配对、至少含一个元素；标注是汉字或 `aq s l g`；` ^` / ` v` 前面必须有空白。同一种物质（按 id）出现两次、写了系数、箭头某一边是空的，都是语法错误。
- **呈现层**：引用括号里可以有数字（`G.arc(f,1)`）；`grid <图>.<表> [row=] [col=] [to=]`。
- 一行坏语句只报一条：`func` / `rxn` 行本身写坏了，不再追加「缺少 func / rxn 行」；`fig` 头写坏了，它下面的语句不再逐行报「只能写在 fig 块里」（v0.1 会逐行报，这是唯一一处 v0.1 报错行为的变化）。

### 3.2 六条规则（`compiler.py`）

| 规则 | v0.2 里做了什么 |
|---|---|
| 1 | fig 块内按**行号**查「先定义后使用」：`_plot_ok`（函数、点、ask、`lo` / `hi` / `span`；函数体里只许 `x`、`pi`、`e`）、`_chem_ok`（元素和物质 id 从 `rxn` 行算出；ask 互相引用要在后面）。函数名、ask 名、prove 名互不重复，点不重复。呈现层：两张实体表（`_ent_plot`、`_ent_chem`，都查内核返回的图）；`grid` 的表、行、列、`to` 没有 `col`；`meas` 在函数图像上只能标点；`:deg` 照旧只用于角 |
| 2 | 白名单的来源不变（题目原文，NFKC）。新增检查 `func`、`span`、`rxn` 行里的数（`rxn` 里是下标和电荷数），按整个数字比较。`ask` / `prove` / `check` / `let` 行不查。没有任何原文时，白名单退成这些行里的数的并集（同 v0.1 的模板） |
| 3 | `{?G.c}` 必须 proved，不变。新种类没有关系标记，编译器不为它们调用 `holds`（测试断言了 `stub.asked == []`） |
| 4、5 | 没动 |
| 6 | `ask` 被 `let`、导函数的 `let`、`span` 引用也算用到（只对 plot2d 扫这些）。物质、元素的自动事实不是 `ask`，不受这条管 |

不属于六条规则、报在动作行的编译错误（`rule=None`）：非立体图上的 `view` 和关系标记 `mark`；chem 上的 `meas`；非 plot2d 的图或材料上的 `grid`；`grid` 的未知选项。

### 3.3 烘焙（`bake.py`）

§2.5 的三条：`BOUNDS["fig.grid"] = (400, 1200)`；`fig.show` 含慢实体时用 `SLOW_SHOW = (700, 1600)`（`SLOW_ENT`，只看实体字符串）；`TEX_LAYOUT` 加 `ce`。v0.1 的实体没有一个匹配 `SLOW_ENT`，所以 p01 / p02 的时间轴没变。

## 4 规格没写明、由我定的地方

请负责人过目，不合适就改规格或告诉我改实现。

1. **plot2d 至少要有一行 `func`**（只有 `let g = deriv(…)` 不算），否则「图「G」缺少 func 行」。契约允许 `funcs` 为空，但没有函数的图没有意义。
2. **标量式里能用哪些函数**：plot2d 的函数体、`span`、参数、`check` 都用同一份（`sqrt exp ln sin cos tan abs`）；chem 只有 `sqrt`。规格只写了函数体的白名单。能不能算由内核决定。
3. **保留名**（plot2d：`x lo hi span pi e`；chem：`left right`）当 `ask` / `prove` / 函数名用是语法错误（`rule=None`）；重名是规则 1。
4. **参数检查用一张签名表**（`compiler.PLOT_SIG`、`CHEM_SIG`）：每个算子的每个位置是函数、点、区间、标量、元素还是物质。只查表里列出的位置；**个数不查**，语义也不查（`ox(Mn, KCl)`：锰在方程式里、但不在 KCl 里，交给内核）。内核的词汇表和这张表对不上时，以内核为准改这张表。
5. **`meas` 标了函数图像上不是点的实体**（`meas G.f = …`）算规则 1（类型不符）；chem 上的 `meas` 是 `rule=None`，它的值里的槽位照样算「用到了」，免得再连带一条规则 6。
6. **`grid` 的列号**：`col=0`、小数、负数、`to` 小于 `col` 都算「列号超出范围」（规则 1）。`arc(f,03)` 输出成 `arc(f,3)`。
7. **`span` 的方括号**在文法里写成两条规则 `lbr` / `rbr`（带别名），不是规格里的终结符 `LBR` / `RBR`：圆括号和算式里的括号是同一个记号，写成终结符会冲突。接受的语言相同。

## 5 动了哪些文件

都在名下（`packages/board-script/**`）：

- `boardscript/grammar.lark`、`parser.py`、`compiler.py`、`bake.py`、`nodes.py`、`__init__.py`（只改了文档串）。
- 新增 `tests/test_v02_compiler.py`（192 条，其中 10 条走真内核）。
- `tests/test_v02_golden.py` **改了一处**：`test_with_the_real_kernels` 里原来写 `kernel.func` / `kernel.chem`，但 `kernel` 包是在第一次用到时才加载这两个模块的，直接取属性会 `AttributeError`（去掉 skip 条件后这条测试一跑就错，和实现无关）。改成 `importlib.import_module("kernel.func")`，断言没动。

名下以外的文件没有改。另外说明一件事：我跑过一次 `fixtures/tools/build_golden.py`（它没有 `--check`，会重写 p01 / p02 的样例）；重写出来的文件和原来一字不差，`git status` 里这些文件没有变化。

## 6 验收（实际结果）

```
scripts/py pytest packages/board-script -q        # 350 通过，0 skip
pnpm test                                         # 退出码 0（最终一次），见下
```

`pnpm test` 跑了四次，其他包同时在改，所以结果随时间变：

1. 内核还是脚手架时：退出码 0，pytest 主环境 1467 通过、45 skip。
2. 两个内核刚落地时：退出码 1，原因不在我名下。名字检查在 `services/kernel/kernel/func.py` 第 2 行命中了名表里的一个词，`packages/contracts` 里跑同一个检查的那条 pytest 跟着失败。那个文件归 kernel-func，我没有改，对方随后自己改掉了。
3. 退出码 1，这次是我自己的：本文档初稿把上面那条命中原样抄了进来，名字检查扫到了本文档。删掉引文后解决。
4. 退出码 0，结果如下：

- 名字检查通过，契约生成物是新的；
- pytest 主环境 1520 通过、2 skip（两条都在 `services/kernel/tests/test_v02_routing.py`：内核实现后「桩会抛 NotImplementedError」那两条按设计跳过）；ingest 环境 41 通过；
- `tsc` 两个包通过；vitest board-runtime 96 通过，web 46 通过；
- `build_golden_v02.py --check` 通过。

第 4 次之后我又单独跑了一遍名字检查，它再次失败：命中在 `services/kernel/tests/test_func_cases.py` 第 209 行（kernel-func 正在写的新文件，不在我名下，没有改）。也就是说，此刻再跑 `pnpm test` 会因为这一处而失败，与本包无关；本包自己的 350 条那时仍然全部通过。

`test_v02_golden.py` 里 37 条原来 skip 的现在全部通过：场景相等、编译烘焙后相等、没有警告、20 条规则反例、8 条语法错误、`grid` 选格、真内核端到端 2 条。`test_v02_compiler.py`（192 条）另外覆盖：离子方程式和带括号的化学式的解析、物质 id、约 50 种语法错误的行号、fig 块内先定义后使用（plot2d 16 条、chem 12 条）、规则 2 的三种新行、规则 6 的 `let` / `span`、两张实体表的正反例（接受 20 种写法，拒绝 39 种）、各种图不支持的动词、`grid` 的 20 种错误写法、问答分支里的 `grid`、内核报错的行号、内核返回的种类不符、一份脚本里三种图各一张、烘焙的新上下限。

## 7 缺口

- **真内核只在收尾时接过一轮**，覆盖面是 p03、p04 和上面说的两节小课。其余 `test_v02_compiler.py` 的测试用的是回放内核，它不看场景内容。
- 内核报错的文字自带 `line 15:` 前缀，编译器照 v0.1 的做法原样拼进诊断，所以读起来是「第15行 内核无法求解图「G」：line 15: root(g, 3): g has 2 real zeros」：行号重复，后半句是英文。没有动（不想解析别人包的报错文本）。
- **规则 2 对手写的化学式只查了一半。** v0.1 把紧跟在大写字母后面的数字当作点名的一部分（`A1`），这条没动。于是 `jot` 里手写 `\ce{H2O}` 的 2 不查，`\ce{MnCl3}` 的 3（跟在小写字母后面）和 `\ce{16HCl}` 的 16 会查。系数拦得住，下标不一致。p04 的脚本里化学式全部来自槽位，没有受影响。要一致的话，得让规则 2 认识 `\ce{…}`，留给负责人决定。
- **化学式只查写法，不查元素表**：`Xx2` 能通过解析，由内核报错。`[` `]` 在 id 里和 `(` `)` 一样被去掉，`Ca(OH)2` 和写成 `CaOH2` 的物质 id 相同，会被当成同一种物质报「出现了两次」。
- **签名表只和内核对过上面这些例子**（§4 第 4 条）；p03 / p04 用到的算子都对得上，没用到的写法（`rising`、`incr` 之外的组合、`gain(El, 物质)` 等）没有逐个试。
- 多个 `func` 时 trend 表只有第一个的（规格如此）；`grid` 目前只可能用在 `trend` 上，但实现不认表名，内核给什么表就能揭示什么表。
- 没有改 `README.md`（不在名下），那里还没有提 v0.2 的脚本写法。
