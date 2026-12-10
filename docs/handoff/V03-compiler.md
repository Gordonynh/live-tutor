# V03-compiler 交接：板演脚本的 pedigree / mol3d（`packages/board-script`）

**补记（联调后）**：`test_v03_golden.py` 里的开关已删；p06.bs 第四段开头加了一行 `@0 view M spin=-50`，这份验收里引的那句脚本和 `b4.u1` 的断言跟着改了（见 [V03](V03.md) §3）。联调没有改本包的代码。

2026-12-07。规格是 [`docs/V03-ARCH.md`](../V03-ARCH.md) §2，分工见 [`V03-DESIGN.md`](V03-DESIGN.md) §4.3。本轮没有执行任何 git 写操作，没有新增依赖，没有起过服务，没有接大模型。

## 1 现在的状态

`boardscript.FIG_KINDS` = `solid3d`、`plot2d`、`chem`、`pedigree`、`mol3d`。

- p05.bs、p06.bs 解析出的场景与 `p0x.scene.json` 相等；用回放内核（`tests/conftest.py` 的 `StubKernel`）编译并烘焙后与 `p0x.lesson.json` 相等（引文四边形容差 0.002），`lint` 没有任何警告，全程没有调用 `kernel.holds`。
- **两个真内核都已经接上。** 我开工时 `kernel/bio.py`、`kernel/mol.py` 还是桩，先对着回放内核做完；收尾时两个模块都去掉了 `STUB`，于是 `test_v03_golden.py::test_with_the_real_kernels` 两条不再 skip，都通过（p05 的横坐标按规格不比）。
- `scripts/py tutor-prep p05 --tts silent --data <临时目录>`、`p06` 同样，都是退出码 0。生成的 `lesson.json` 和样例比：`figs`、讲稿、动作、`at`、`ents`、`cells`、时间轴全等；差别只有引文四边形（p05 最大 0.0008，p06 最大 0.0015）和一条「未配音」的警告。临时目录在会话的 scratchpad 里，没有动 `data/`。
- v0.1 / v0.2 的行为没变：包里原有的 419 条测试原样通过（p01–p04 编译烘焙后与样例逐数相等的那些都在里面），`build_golden_v02.py --check`、`build_golden_v03.py --check`、`build_qa_vectors.py --check` 都是退出码 0。我没有跑会重写文件的 `build_golden.py`（它不 import `boardscript`，重跑说明不了编译器的事）。

## 2 接口上的变化

公开函数的签名都没变（`parse`、`compile`、`compile_detailed`、`lint`、`bake`、`bake_utt`）。变的是：

- `Script.scenes` 的元素现在可以是 `PedScene`、`MolScene`（`nodes.SceneT`）。
- 没有新动词，没有新动作。`fig.show` / `fig.pulse` / `fig.meas` 的 `ents` 按图的种类解释；`fig.grid` 可以指系谱图的棋盘格；`fig.view` 可以指 mol3d 的图。
- `boardscript.parser` 新公开的常量（编译器在用，别的包也可以读）：`IND_ID_RE`、`MODES`、`EVENT_WORDS`、`SHAPES`、`MODELS`、`ANGLE_SOURCES`、`PED_SIG`、`MOL_SIG`；`boardscript.compiler.genotypes(alleles)` 给出一对字母下全部八种基因型写法。
- **给 runtime 的一个约定**：`pair(甲,乙)`、`kids(甲,乙)` 写进 `ents` 时一律按 `fig.unions` 里的顺序（`a` 在前），脚本里两个顺序都能写。样例里本来就是这个顺序，所以样例没变。`gen(03)` 写成 `gen(3)`。

## 3 实现了什么

### 3.1 解析（`parser.py`；`grammar.lark` 没有改）

- `KIND_HEADS`：pedigree 是 `gene ind mate mode let ask prove check`，mol3d 是 `mol ask prove check`；`REQUIRED` 是 `ind`、`mol`。写错种类的语句是那一行的语法错误。
- **pedigree**：`gene`、`ind`、`mate`、`mode` 按空白切词读，不走 Lark。
  - `ind <编号> <性别> <表现型> [of=…] [geno=…] [carrier=yes|no]`：编号是 `(I|II|III|IV|V)[1-9][0-9]?`；三个选项顺序随意、各写一次；`of=` 是两个编号，逗号后不留空格；`geno=` 只查形状（两个字母，或 `X?X?`、`X?Y`）。
  - `mate <编号> <编号>`；`mode` 取五种方式之一，最多一行；`gene <大写字母> <它的小写>`，最多一行。
  - `let <小写开头的名字> = cross(<基因型>, <基因型>)`，右边只能是 `cross`。
  - `ask` 的度量 `geno prob cond share val`，`prove` 的谓词 `recessive dominant autosomal xlinked excluded mode genotype eq`。
- **mol3d**：`mol <化学式>` 用 chem 的化学式正则读，一行一个，不带标注和 `^` / `v`，不带系数；同一个分子（按 id）写两次是语法错误。度量 `sigma valence need lone pairs hybrid angle ideal`，谓词 `shape model polar nonpolar lt eq`。
- 参数都是叶子，写回成字符串，和 v0.2 的做法相同（`_flat_call`）。
- **参数个数在解析时查**（`PED_SIG`、`MOL_SIG`），不对就是那一行的语法错误。`fig` 块的 13 条验收反例各只报一行。

### 3.2 六条规则（`compiler.py`）

| 规则 | v0.3 里做了什么 |
|---|---|
| 1 | fig 块内按**行号**查「先定义后使用」：`_ped_ok`（`of=`、`mate`、度量和谓词里的个体；`share` 的棋盘格；`val` / `eq` / `check` 的算式里只能有前面的 ask）、`_mol_ok`（分子 id 从它的 `mol` 行起算；`lt` / `eq` 的两个参数是前面的 ask 名）。词汇也在这里查：事件是五个词之一或一个基因型，方式是五种之一，形状和 VSEPR 模型是表里的 id，`angle` 的第二个参数只能是 `measured`，基因型的字母要和 `gene` 行一致、显性字母在前。个体重复、名字重复（`let` / `ask` / `prove` 之间）也是规则 1。呈现层：两张实体表（`_ent_ped`、`_ent_mol`，都查内核返回的图） |
| 2 | 新增 `mol` 行里的数（下标和电荷数），一行一条。`ind`、`mate`、`let`、`gene`、`mode` 行不查。没有任何原文时，白名单退成这些 `mol` 行里的数的并集 |
| 3 | `{?G.m1}` 必须 proved，不变。新种类没有关系标记，编译器不为它们调用 `holds`（测试断言了 `stub.asked == []`） |
| 4、5 | 没动 |
| 6 | 新种类按签名表只看「该是 ask 的位置」，所以事件 `aa`、`male` 不会把同名的 ask 算成用到了。个体、物质、元素的自动事实不是 `ask` |

不属于六条规则、报在动作行的编译错误（`rule=None`）：系谱图上的 `view`；两种新图上的关系标记 `mark`；mol3d 上的 `grid`；`meas` 标在系谱图上不是个体的实体、或分子模型上不是 `ang(…)` 的实体。被拒绝的 `meas` 仍然会展开它的值，里面的槽位照样算「用到了」，不会再连带一条规则 6。

### 3.3 烘焙（`bake.py`）

只改了 `SLOW_ENT`，加上 `chart`、`gen(…)`、`mol(…)`、`cage(…)`（V03-ARCH §2.5）。v0.1 / v0.2 的实体没有一个匹配新加的写法（`test_which_entities_are_drawn_stroke_by_stroke` 逐个列了）。

### 3.4 汉字数词

两节课不改任何词表就已经没有警告（「三角锥形」靠的是「角」在量词表里）。为了不靠巧合，免查词表加了「角锥」「角双锥」两个后缀（三角锥、三角双锥）。只会少报，不会多报。

## 4 规格没写明、由我定的地方

请负责人过目，不合适就改规格或告诉我改实现。

1. **参数个数算语法错误**（v0.2 是留给内核的）。个数来自规格的两张度量表，并和两个真内核对过：`prob` 至少一个事件，`cond` 至少一个事件加一个条件，`angle` 一个或两个参数。
2. **`share(棋盘格, 事件…)` 可以写多个事件。** 规格只写了一个；`kernel.bio` 接受多个（同时成立），我按内核放开了。
3. **mol3d 的 `eq(a, b)` 两边只能是 ask 的名字**，不能是算式（`kernel.mol` 就是这么读的，和 `lt` 一样）。pedigree 的 `eq`、`val` 是算式。mol3d 没有 `val`（规格的表里没有）。
4. **`model(分子, 形状)` 只接受五种 VSEPR 模型**（`linear trigonal tetra bipyramid octa`）；写 `bent`、`pyramid` 是规则 1，提示改用 `shape`。规格的表里这两种的模型名是「—」。
5. **`gene` 管整个 fig 块**，写在哪一行都一样（场景里它没有行号）。字母不能是 X、Y。
6. **基因型分两步查**：形状在解析时查（`geno=`、`cross`），字母在规则 1 查（所有出现基因型的地方）。在这种遗传方式下成不成立（常隐的图上写 `XAXa`）留给内核。
7. **个体重复定义是规则 1，分子重复是语法错误**（后者照 `rxn` 里物质重复的做法）。
8. **父母只查「前面定义过」**；一男一女、在更早的一代、夫妻的编号要相邻，都由内核报（「编号要相邻」是我在 `kernel.bio` 上碰到的：`mate II1 II4` 报在 `mate` 行；规格只把「夫妻之间没有别人」写成布局要满足的性质，没说是输入错误）。
9. **没有保留名。** 事件词、形状 id、`measured` 都只出现在各自的位置上，和 ask 的名字不会混，所以 `ask male = …` 是合法的。
10. **`meas` 一次可以标几个个体**（`meas G.I1 G.I2 = {=G.g1}`），和 v0.1 标几条线段一样。
11. **`pair` / `kids` 的顺序规范化**，见 §2。

## 5 动了哪些文件

都在名下（`packages/board-script/**`）和本文：

- `boardscript/parser.py`、`compiler.py`、`bake.py`、`nodes.py`、`__init__.py`（后两个只是类型别名和文档串）。`grammar.lark`、`quote.py`、`errors.py` 没有改。
- 新增 `tests/test_v03_compiler.py`（267 条，其中 11 条走真内核，内核还是桩时自动 skip）。
- 原有的测试文件一个都没有改，`tests/test_v03_golden.py`、`tests/conftest.py` 也没有改。

v0.1 / v0.2 用户能看到的变化只有两句报错的文字（规则号和行号不变）：非立体图上的 `view` 现在说「只用于立体图和分子模型」，没有表的图上的 `grid` 现在说「只用于函数图像的表格和系谱图的棋盘格」。

## 6 验收（实际结果）

```
scripts/py pytest packages/board-script -q        # 737 通过，2 skip
pnpm test                                         # 退出码 0
```

- 包内：`test_v03_golden.py` 51 通过、2 skip（那两条是「种类还没打开时 fig 行报错」，种类打开后按设计跳过）；`test_v03_compiler.py` 267 通过；其余 419 条是原有的，全部通过。
- `pnpm test` 跑了两次，都是退出码 0。最后一次：名字检查 316 个文件 0 命中；契约生成物是新的；pytest 主环境 3273 通过、4 skip；ingest 41 通过；`tsc` 通过；vitest board-runtime 130 通过，web 64 通过。没有看到名下以外的失败。
- 另外手工跑了两节样例之外的小课过真内核（`gene B b`、没有孩子的夫妻、`carrier=no`、pedigree 14 个算子里的 12 个；BF₃、SO₂、NH₄⁺、SF₆ 和全部 14 个 mol3d 算子），都没有诊断，读法正常。其中三段固化成了测试（`test_ion_ids_reach_the_molecule_kernel`、`test_another_chart_through_the_pedigree_kernel`、`test_what_the_compiler_leaves_to_*`）。

`test_v03_compiler.py` 覆盖：两种图的全部语句和 80 多种语法错误的行号（pedigree 54 条、mol3d 23 条参数化的，另有几条成组的）；fig 块内先定义后使用（pedigree 25 条、mol3d 18 条），出错时不调用内核；`gene` 换字母后全块的基因型都按新字母查；规则 2 的 `mol` 行和无原文时的退路；规则 6 的 9 种情形；两张实体表的正反例（拒绝 pedigree 32 种、mol3d 23 种写法，每种恰好一条规则 1）；实体跟着内核返回的图走；`meas`、`view`、`grid`、`mark` 在各种图上的 11 种不许的写法；问答分支里不许 `view`；棋盘格的选行选列；新 kind 的槽位（`:deg`、事实和断言写反）；断言不成立、`check` 不一致；一份脚本里两种图；内核换种类回答、内核报错的行号；烘焙的慢实体。

## 7 缺口

- **没有在浏览器里看过，没有听过。** 编译器只保证输出与样例相等；`ents` 的新写法 runtime 画成什么样不在本包。
- **回放内核不看场景。** `test_v03_compiler.py` 里大多数测试用的是它，所以「编译器放行的写法内核认不认」只靠那 11 条真内核测试、验收里的两条端到端和 §6 的手工小课；mol3d 的 14 个算子都过了一遍真内核，pedigree 的 14 个里过了 12 个（`dominant`、`xlinked` 没有试），每个算子只试了一两种参数。
- **内核报错的文字自带 `line 11:` 前缀而且是英文**，编译器照 v0.1 的做法原样拼进诊断（「第11行 内核无法求解图「G」：line 11: II1 and II4 are a couple but …」）。v0.2 留下的老问题，没有动。
- **规则 2 对手写的大写字母后面的数字不查**（v0.1 把它当点名的一部分）：手写的 `Ⅱ-2` 里的 2 会查，`II2` 和 `\ce{CH4}` 里的不查。两节课里个体和化学式全部来自槽位，没有受影响。
- **化学式只查写法**：`mol Xx2`、`mol Ca(OH)2` 能通过解析，是不是 AXₙ 由内核报。
- **汉字数词仍是启发式**：p06 问答里手写的「三个成键，剩下两个凑成一对」这类个数靠量词表放行，不是内核给的（V03-DESIGN §7 已经记了）。
- **伴 Y 遗传**：`geno()` 报错是内核的事，编译器这边没有专门的测试。
- 没有改 `README.md`（不在名下），那里还写着 v0.3 只有设计；`scripts/bootstrap.sh` 和首页也还是四节课。
