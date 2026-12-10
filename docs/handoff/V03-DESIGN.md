# V03-DESIGN 交接：v0.3 的设计、脚手架和四个包的分工

**补记（联调后）**：四个包都已交活并联调，本文 §1、§7 说的「桩」「skip」「没在浏览器里看过」都是设计阶段的状态；§6 列的六句播错分支里五句已由匹配器的新规则改对。现状见 [V03](V03.md)，有出入时以它为准。

2026-12-07。基线 v0.2（HEAD `a3e5b4e`）。先读 [`docs/V03-ARCH.md`](../V03-ARCH.md)（规格），再读本文（谁做什么、接口、验收）。本轮没有执行任何 git 写操作，改动都在工作区里；没有接大模型，没有下载模型，没有新增依赖，没有动清单和锁文件，没有起过任何服务。

v0.3 加两种图：遗传系谱（`pedigree`，p05）和分子的球棍模型（`mol3d`，p06）。这一轮只做了设计和脚手架：契约、分派桩、两节手写课、材料图、样例、问答向量和各包的验收测试。四个包可以同时开工，互不等待：每个包都对着 `fixtures/golden/p05.*`、`p06.*` 开发。

## 1 现在的状态

```bash
pnpm test        # 退出码 0。v0.3 的验收测试在桩还没换掉时是 skip，不是 fail
```

| 已经有的 | 位置 |
|---|---|
| 规格 | `docs/V03-ARCH.md` |
| 契约（已重新生成 schema 和 TS） | `packages/contracts/contracts/{kernel,lesson,ports}.py`、`__init__.py`；新模型 `PedScene` `MolScene` `PedFig` `MolFig` 等，`Fact.source`，四个新的 `Fact.kind` |
| 内核分派 + 两个桩 | `services/kernel/kernel/engine.py`（`_route`）、`bio.py`、`mol.py`（`STUB = True`，调用即 `NotImplementedError`） |
| 运行时的两个占位渲染器 | `packages/board-runtime/src/figs/{pedigree,mol3d}.ts`（`stub: true`，画一个虚线框，块高已是规格里的数），已登记 |
| 编译器的开关 | `boardscript.FIG_KINDS`（现在没有这两种） |
| 题目 | `fixtures/problems/p06_mol_shape.md`（新写）；`p07_bio_dihybrid.md`（新写，故意不配脚本，给「未知题目」的测试用） |
| 手写课程 | `fixtures/scripts/p05.bs`（5 段 24 句，18 条问答）、`p06.bs`（5 段 27 句，20 条问答），各带 `_fallback`、`_filler` |
| 材料 | `fixtures/golden/d5.png`（题目文字加一张 PIL 画的系谱图）、`d6.png`，和真实 OCR 的 `d5.index.json`、`d6.index.json`；工具 `fixtures/tools/make_materials_v03.py` |
| 样例 | `fixtures/golden/p05.{scene,kernel,lesson}.json`、`p06.*`；工具 `fixtures/tools/build_golden_v03.py`（`--check` 校验新鲜度） |
| 问答 | `fixtures/qa_vectors.json` 加了 p05 143 条、p06 155 条；`fixtures/qa_heldout.json` 加了每课 40 句留出题和 15 句确认题；`qa_parity.json` 随之重新生成 |

实际跑出来的效果：`scripts/py tutor-prep p05 --tts silent --data <临时目录>` 在「script」阶段失败并逐行列出语法错误（解析器还不认识 `pedigree`），这是预期的中间状态；p06 同理。p05 / p06 的样例课能在 jsdom 里的播放器从头播到尾（`figs/v03.test.ts`）：图是占位框，p05 的棋盘格已经是真的表格块（表格渲染器是 v0.2 的），板书行和公式都排得出来。**没有在浏览器里看过**（见 §7）。

## 2 分工

**原则：只动自己名下的文件。要动别人的，写进自己的交接文档，不要直接改。** 契约（`packages/contracts`）、样例和工具（`fixtures/**`）、`docs/V03-ARCH.md`、问答匹配器（`services/tutor/tutor/live/brain.py`、`apps/web/src/qaMatch.ts`、`qaNames.ts`）归负责人；觉得规格、样例或验收测试有错，写下来，不要改样例或测试去迁就实现。

| 包 | 名下的文件 | 不许动 |
|---|---|---|
| **kernel-bio** | `services/kernel/kernel/bio.py`、新建的 `kernel/bio_*.py`、`services/kernel/tests/test_bio_*.py`（自己加的） | `engine.py`、`reader_zh.py`、`exprs.py`、`guard.py`、`errors.py`、`func*.py`、`chem*.py`、`mol*.py`；`tests/test_bio_golden.py`、`test_v03_routing.py`（验收，只读） |
| **kernel-mol** | `services/kernel/kernel/mol.py`、新建的 `kernel/mol_*.py`（数据表 `mol_data.py` 在这里）、`services/kernel/tests/test_mol_*.py`（自己加的） | 同上，另加 `bio*.py`；`tests/test_mol_golden.py`（只读） |
| **compiler** | `packages/board-script/boardscript/**`、`packages/board-script/tests/test_v03_*.py`（自己加的；原有测试文件只在必须时改，并说明） | `services/**`、`fixtures/**`；`tests/test_v03_golden.py`、`tests/conftest.py`（只读） |
| **runtime** | `packages/board-runtime/**`（`figs/v03.test.ts` 是验收，只删不改：只许删掉 `skipIf` 用不着的那一半说明）、`apps/web/**`（`src/voice/`、`src/qaMatch.ts`、`src/qaNames.ts` 除外） | 契约的生成物 `packages/contracts/ts/index.ts` |

两个内核包共用的文件都是只读的，可以 import：`reader_zh.spoken` / `zh_int` / `latex` / `space_latin`（分数、整数的读法和写法）、`guard.call_with_timeout`、`errors.KernelError`、`exprs.parse_scalar`（`check` 和 `val` 的标量式）；kernel-mol 另外可以 import `chem_formula`（化学式解析）和 `chem_names`（物质、元素的中文名）。个体、基因型、杂化类型、键角的读法写在自己的 `bio_*.py` / `mol_*.py` 里。

`fixtures/tools/build_golden_v03.py` 里的 `Genetics`、`Pedigree`、`solve_molecule`、`TEMPLATES` 是规格的可执行版本，**可以读，不可以 import**（内核不能依赖 `fixtures/`），也不必照它的写法：它是蛮力枚举，只求对。

依赖：**不新增任何依赖**，不动根目录的 `package.json`、`pnpm-lock.yaml`、`pyproject.toml`、`uv.lock`。pedigreejs 是 GPL，不能用；three.js、3Dmol.js、RDKit 这一轮决定不用（理由在 V03-ARCH §8）。确实缺东西就写进交接文档。

## 3 包与包之间的接口

```
.bs ──compiler.parse──▶ AnyScene ──KernelPort.evaluate──▶ KernelResult ──compiler.compile/bake──▶ Lesson ──runtime──▶ 板面
            (boardscript)            (kernel.Kernel → bio / mol)                                  (figs/pedigree, figs/mol3d)
```

1. **compiler → kernel**：`contracts.PedScene` / `MolScene`，形状以 `fixtures/golden/p05.scene.json`、`p06.scene.json` 为准（逐字段相等，含 `line`）。编译器照旧只认 `KernelPort`，不 import `kernel`。
2. **kernel → compiler**：`contracts.KernelResult`，以 `p05.kernel.json`、`p06.kernel.json` 为准（哪些字段逐字相等见 V03-ARCH §6）。编译器从里面读：`facts[名].spoken / latex`（槽位，含自动的个体、物质、元素事实）、`proofs[名].status / spoken / board`、`checks`、`warnings`，以及 `fig`（检查实体是否存在：`inds`、`unions`、`gens`、`tables`；`mols[].id`、`mols[].lobes`），并把 `fig` 原样放进 `Lesson.figs`。
3. **kernel 内部**：`engine.Kernel.evaluate / holds` 已按 `kind` 转给 `bio.evaluate(scene, op_timeout_s)` / `bio.holds(scene, rel, op_timeout_s)`（`mol` 同）。签名不要改。出错抛 `kernel.errors.KernelError(msg, line)`。实现完成后删掉模块里的 `STUB = True`，验收测试自动开始跑。
4. **compiler → runtime**：`contracts.Lesson`，以 `p05.lesson.json`、`p06.lesson.json` 为准。新东西只有 `fig.show` / `fig.pulse` / `fig.meas` 的 `ents` 里出现新的实体字符串（V03-ARCH §2.3 两张表，写法固定、不含空格），`fig.grid` 指向系谱图的棋盘格，`fig.view` 指向 mol3d 的图。
5. **runtime 内部**：`figs/registry.ts` 的 `FigRenderer`；占位渲染器带 `stub: true`。换成真实现后删掉标记，`figs/v03.test.ts` 里的两个 `skipIf` 块自动开始跑；它们靠 V03-ARCH §5.2、§5.3 列的 `data-*` 属性找元素。

对着样例开发时互不依赖：compiler 用 `tests/conftest.py` 的 `StubKernel`（回放 `p0x.kernel.json`；`MATERIAL` 已加上 p05 → d5、p06 → d6）；runtime 直接读 `p0x.lesson.json`（`golden.ts` 已加上 `goldenPedigree()`、`goldenMol()`）；两个内核包读 `p0x.scene.json`。

## 4 各包要做的事和验收

### 4.1 kernel-bio

实现 `kernel/bio.py` 的 `evaluate`、`holds`（V03-ARCH §2.1、§4.1），删掉 `STUB`。

```bash
scripts/py pytest services/kernel -q        # test_bio_golden.py 的 19 条不再 skip，全部通过；原有 838 条不能坏
```

`test_bio_golden.py`：与 `p05.kernel.json` 的规范字段逐字相等，横坐标满足布局性质；不写 `mode` 时只凭图得出常隐和同一个 ⅙；伴 X 隐性（父亲不携带致病基因）的患病男孩 ⅛ 与男孩患病 ¼；常显（有中生无、男病女正）；两个奠基家庭的图（Ⅰ-4 定不下来不影响答案，问她本人的基因型则报错）；定不下方式的图只证得出能证的、要算概率就报错；三张常染色体棋盘格和一张伴 X 的；10 种坏输入各带正确行号；`holds` 的真、假、未定；单题 1 秒内。

提醒：

- 概率用 `fractions.Fraction` 或 SymPy 有理数，全程不出现浮点。读法里的分数用 `reader_zh.spoken`、`reader_zh.latex`（样例里是 `\dfrac{1}{6}`、「六分之一」）；基因型分布里的小分数是 `\tfrac`。
- 「奠基者的每种站得住的组合都当成一个假设，要求答案在每个假设下相同」是规格的一部分（V03-ARCH §4.1），不是参考实现的偷懒。
- 参考实现是对所有人的基因型做全枚举，p05 的规模毫秒级。二十人的图要先做约束传播再枚举（或逐代消元），否则会超时；验收只到八个人。
- 请另写 `test_bio_*.py` 覆盖：`carrier=yes`、`gene B b`、`mate` 没有孩子的夫妻、伴 X 显性、伴 Y（`prob(…, affected)` 能算、`geno()` 报错）、四代的图、性别不明的奠基者、`cond` 的条件概率为零时报错、`val` 和 `check`。

### 4.2 kernel-mol

实现 `kernel/mol.py` 的 `evaluate`、`holds`（V03-ARCH §2.2、§4.2），数据表放 `kernel/mol_data.py`，删掉 `STUB`。

```bash
scripts/py pytest services/kernel -q        # test_mol_golden.py 的 33 条不再 skip，全部通过
```

`test_mol_golden.py`：与 `p06.kernel.json` 全等（图也是规范的，坐标容差 1e-6）；15 种分子和离子的 a、x、b、孤对、对数、杂化、形状、键级和模板几何（BF₃、SO₂、SO₃、NH₄⁺、H₃O⁺、CCl₄、H₂S、PH₃、CS₂、BeCl₂、SO₄²⁻、CO₃²⁻、NO₃⁻、PCl₅、SF₆）；键角「能算的算、算不出的查表、查不到的报错」和 `source` 的有无（算出来的值导出 JSON 时没有 `source` 这个键）；极性；断言的读法（含离子、含不成立的断言）；13 种坏输入的行号；`holds`；1 秒内。

提醒：

- 坐标用 SymPy 精确值存，输出时才转浮点并保留六位小数；`-0.0` 要写成 `0.0`。
- 数据表目前只有 NH₃ 和 H₂O 两行。加行要有出处，并在交接文档里列出来请人核对；没有出处的数不要加。
- 物质名直接用 `chem_names.SPECIES_ZH`（NH₃ 是「氨气」，样例里的读法是「氨气分子是三角锥形」）。

### 4.3 compiler

`grammar.lark`、`parser.py`、`compiler.py`、`bake.py`（V03-ARCH §2）。做完把 `"pedigree"`、`"mol3d"` 加进 `parser.FIG_KINDS`（**两个都加了验收才开始跑**）。

```bash
scripts/py pytest packages/board-script -q  # test_v03_golden.py 的 51 条不再 skip（最后一条另等两个内核）；原有 421 条不能坏
```

`test_v03_golden.py`：p05 / p06 解析出的场景与样例相等；用回放内核编译并烘焙后与 `p0x.lesson.json` 相等（引文四边形容差 0.002），并且没有调用过 `holds`；`lint` 没有任何警告；规格里引的几行脚本编译成什么；27 条规则反例各报出（行号, 规则号）；内核说断言不成立时 `{?…}` 所在的两行报规则 3；`view` 在 mol3d 上合法；13 条语法错误各只报一行；最后一条在两个内核都实现以后做端到端比对。需要改的地方（供参考，不是全部）：

- `parser.py`：`KIND_HEADS`、`REQUIRED` 加两种；`ind`、`mate`、`mode`、`gene`、`mol` 这几种行建议像 `rxn` 一样用正则读，不走 Lark；`let` 在 pedigree 里的右值只能是 `cross(基因型, 基因型)`；两种图各自的度量 / 谓词白名单（V03-ARCH §2.1、§2.2 的两张表）；事件词、方式、形状 id 的白名单。
- `compiler.py`：`_model_ok`（先定义后使用）加两种；规则 2 的范围加上 `mol` 行、不含 `ind` 等行；`_ent` 按种类分支（两张实体表）；`meas` 在 pedigree 上只接个体、在 mol3d 上只接 `ang(…)`；`view` 对 mol3d 放行；`grid` 对 pedigree 放行、对 mol3d 报错；`:deg` 对 `bondangle` 报规则 1；汉字数词的免查词表按需要补（三角锥形、四面体、八面体、三角双锥、一比二比一 这类）。
- `bake.py`：`SLOW_ENT` 加四种写法（V03-ARCH §2.5）。

注意别让 v0.1 / v0.2 的行为变：`build_golden.py` 重新生成的 p01 / p02、`build_golden_v02.py --check` 的 p03 / p04 应该和现在的文件一字不差。

### 4.4 runtime

`figs/pedigree.ts`、`figs/mol3d.ts`（V03-ARCH §5），`apps/web` 的首页卡片和提示文案，`RUNTIME_VERSION` 改成 0.3.0。

```bash
pnpm --filter @lt/board-runtime test        # figs/v03.test.ts 的 12 条不再 skip；原有用例不能坏
pnpm -r --if-present typecheck
pnpm --filter web test
```

`figs/v03.test.ts` 现在已经在跑的部分（登记表、块高、两节课在播放器里从头到尾、每个公式都排得出来）要保持通过。真实现的验收是那两个 `skipIf` 块：系谱图的符号、位置、逐代画出、标签和圈、闪动与 `basis`、回答先于图时临时画出再收走；分子的格子、深度排序、键级、拖动与 `view` 等价、孤电子对、角弧和数值（含 180° 不出 NaN）、虚线框、形状名、闪动与 `basis`、回答先于图。另外请你自己在浏览器里看 `/?lesson=golden-p05`、`golden-p06`（`pnpm exec vite --port <非默认端口>`），截图写进交接文档；不要覆盖 `docs/demo/*.png`。

提醒：分子的投影、相机约定直接用 `fig3d.ts` 里现成的 `project`；系谱图的手绘线条用 `figs/draw.ts` 里的 rough.js 封装；`basis` 不认识的名字要丢掉而不是报错。

## 5 负责人这一轮动过的、不在四个包名下的文件

| 文件 | 改了什么 | 为什么 |
|---|---|---|
| `packages/contracts/**` | 新模型、四个新的 `Fact.kind`、`Fact.source`；新的 `tests/test_contracts_v03.py`（v0.3 样例的结构和数值断言，一直在跑） | 任务本身 |
| `services/kernel/kernel/engine.py` | `_route` 加两条分派；import 两个新场景类 | 分派桩 |
| `services/kernel/kernel/{bio,mol}.py`、`tests/test_v03_routing.py`、`test_bio_golden.py`、`test_mol_golden.py` | 桩、分派的测试、两个包的验收 | 同上 |
| `packages/board-script/tests/conftest.py`、`tests/test_v03_golden.py` | `MATERIAL` 加 p05 → d5、p06 → d6；编译器的验收 | 新测试要用 |
| `packages/board-runtime/src/figs/{registry,index,pedigree,mol3d}.ts`、`src/{golden,index}.ts`、`figs/v03.test.ts` | `FigRenderer.stub`（可缺省）；两个占位渲染器及其登记和导出；读样例的辅助函数；验收 | 登记表脚手架 |
| `packages/board-runtime/src/figs/figs.test.ts` | 「不认识的种类没有渲染器」的例子从 `pedigree` 换成 `crystal` | `pedigree` 现在有渲染器了 |
| `services/tutor/tests/prep/test_modelport.py`、`test_cli.py` | 「有题目、没有脚本」的例子从 p05 换成 p07 | p05 现在有脚本了 |
| `services/tutor/tests/prep/test_brain.py` | `test_heldout_set`：命中数的下限仍按 v0.2 的四节课数（160 句、153 句能答、≥ 118 命中、≤ 2 播错）；p05 / p06 只查「40 句、标的分支存在、没有播错」 | 匹配器还不认识新课的实体（V03-ARCH §7），而且新课的留出题多半成了触发短语（§6），给它们定命中下限没有意义 |
| `apps/web/e2e/demo.spec.ts`、`e2e/assets/unknown-p07.png` | 「未知题目」的用例改用 p07（图由 `make_materials_v03.py` 画）；旧的 `unknown-p05.png` 还在，没人引用 | 同上。**这条 e2e 没有重跑**（要起默认端口上的三个进程） |
| `fixtures/tools/check_reveals.py` | 个体的名字不当作「算出来的值」（同物质、元素） | 让它能检查 p05 / p06（两份样例都报 ok） |
| `scripts/check-names.py` | 检查范围加上 `docs/V03-ARCH.md` | 新文档里定义了名字 |
| `README.md` | 「还是桩的部分」和「文档」各改一句，说明 v0.3 只有设计 | 免得读者以为 p05 没开始或已经能跑 |

`Fact.source` 用了 pydantic 的 `exclude_if`（2.12 起有，环境里是 2.14.4）：值是 null 时导出不带这个键，所以 v0.1 / v0.2 的样例和它们的逐字节比对都不受影响（`test_contracts_v03.py` 里有断言）。

## 6 两节课是怎么核对的

- **题目的答案**：`build_golden_v03.py` 独立算，并对题目文件里印的答案断言。p05：枚举、闭式 ⅔ × ¼、固定种子的模拟三方一致，都是 ⅙；只看图、不看题目说的遗传方式，五种方式里相容的只有常隐。p06：电子对数、孤对数、杂化、形状、键角的写法逐项对上；模板方向都是单位向量、夹角余弦是理想值；arccos(−1/3) 四舍五入到分是 109°28′。`test_contracts_v03.py` 再从样例文件本身重查一遍。
- **讲稿里的数**：脚本里没有手写的计算结果；工具里有规则 2 的检查（`jot` 和讲稿里的阿拉伯数字必须在题目原文里）和规则 6 的检查（每个 `ask` 都被用到）。两节样例课每句 `say` 都不含阿拉伯数字。
- **出现时机**：`check_reveals.py` 对两份样例都是 ok。写的时候它拦下过一批提前出现的数（提示点放在「键角就是」前面，比数值早两三个字），现在提示点都紧贴在槽位前面。
- **材料上的标注**：把样例课里每个 `mat.mark` 的四边形画回 d5 / d6 的图上看过，都落在对的字上，题图的框套住了整张系谱图（临时图，不入库）。
- **公式**：两节课里每个公式、标签、表格格子都过了一遍 MathJax，没有一个退成等宽原文（`figs/v03.test.ts`）。

**问答的写法和实测**（匹配器没有动；数字来自 `qa_heldout_report.py`，Python 和 TS 两份匹配器逐条相同）

1. 留出题（每课 40 句）是在五段讲稿写完、任何一条分支和触发短语都还不存在的时候写下来的，先存了盘。之后才写分支；`ok` 是对着回答的文字标的，标完才第一次跑匹配器。
2. **但是这 40 句不干净。** 分支是同一个人紧接着写的，写触发短语时这些问题就在眼前，结果多数成了触发短语本身。第一次也是唯一一次测：p05 39 / 40，p06 40 / 40，播错 0。去掉字面上就是触发短语或向量的（`--strict`），p05 只剩 1 句，p06 剩 0 句，这个数说明不了什么。
3. 所以另写了**确认题**（每课 15 句，写在分支之后，故意换了说法：孤对电子、空间构型、角形、爸爸妈妈、2/3），只测了一次：**p05 2 / 15（13%），p06 5 / 15（33%），播错 0**，其余落到 `_fallback`。这是换一批说法时会看到的水平，比 v0.2 的确认题（54 句里 38 句）差得多，主要原因是 V03-ARCH §7 那三处。
4. 向量是看着分支写的（每条分支前四条触发短语，加上手写的变体，加上应该落空的问题）。第一遍有 9 句去了错的分支，据此改了触发短语：p05 删掉撞在一起的 `Ⅱ-1为什么是aa`、把 q9 的「患病概率是多少」换成「孩子患病的概率是多少」、q11 加「男孩患病的概率是多少」、q14 加「什么是杂合子」、q17 加「遗传系谱题怎么做」；p06 删掉 q9 的「水为什么是弯的」、q15 加「二氧化碳是什么杂化」、新增 q20（四个分子各是什么形状）。改完以后留出题和确认题的结果没有变。
5. 改不掉、**没有放进向量**的错分支（匹配器读不出区别，见 V03-ARCH §7）：
   - p05：「Ⅱ-1为什么是aa」→ q3（讲的是父母为什么是 Aa，里面提到 Ⅱ-1 是 aa）；「I-1的基因型」「为什么是Aa」→ q4（讲的是 Ⅱ-1）；「一代一号的父母是什么基因型」→ q3（图上没有他的父母）。
   - p06：「二氧化硫为什么是V形」→ q9（讲的是水）；「二氧化硫是什么形状」→ q20；「二氧化碳为什么是气体」→ q14（讲的是直线形）。
6. 向量里如实记成 `_fallback` 的有：「第一步没听懂」「2/3是怎么得到的」「那个表格是什么」「这道题最后等于多少」「1/6怎么来的」「aa是什么意思」；「H2O分子为什么是角形」「杂化轨道理论是什么」「为什么孤对电子越多键角越小」「sp3和sp2有什么区别」「107度怎么来的」。

## 7 缺口

- **四个包都还没有实现。** 验收测试是按规格写的，还没被任何实现跑过，里面可能有和规格对不上的地方；发现了请报给负责人，不要改测试凑数。数一下：内核 52 条（bio 19、mol 33）、编译器 51 条、运行时 12 条在 skip。
- **没有在浏览器里看过。** 只在 jsdom 的播放器里把两节样例课播到了结尾，并把材料标注画回图上看了位置。占位框、棋盘格块、板书行在真浏览器里的样子没有看；`\mathrm{II}\text{-}2`、`\tfrac`、`109^\circ28'` 只验证到「MathJax 排得出来」，没看排出来好不好看。e2e 没有重跑；`demo.spec.ts` 的「未知题目」一条改了素材和文字，没验证。`docs/demo/*.png` 没动。
- **问答**：见 §6。新课的留出题不干净，确认题的命中率很低，有六句已知会播错分支。匹配器要补的三处不在四个包里，建议在四个包做完后的联调里和 `scripts/bootstrap.sh`（备六节课）、首页卡片的 e2e 一起做。
- **没有人听过。** 「大 A 小 a」「s p 三 杂化」「VSEPR 模型」「X 染色体」「西格玛键」这些读法 edge-tts 念成什么样没有试；讲稿里「σ」写成了「西格玛」就是因为拿不准。
- **数据的出处只写到书名和章。** NH₃ 107°、H₂O 105° 是人教版的写法，104.5° 是通行的实验值；没有核对页码、版次，也没有请化学老师看过。NH₃ 没有收实验值（各处的写法不一致，没有可靠出处就不收）。
- **讲稿里不是内核算出来的话**：定性的解释（孤电子对「离中心原子更近，也更胖」、平面正方形为什么不稳定、杂化是什么、sp² 指向平面三角形的顶点、算不出确定的数时要人群里携带者的比例）是手写的教材说法，没有库条目支撑，也没有人审过。p06 q4 里「三个成键，剩下两个凑成一对」这类个数是手写的（内核把个数读成「二」，「二个」不能念；v0.2 留下的老问题）。
- **p05 的题目文字里没有图。** 材料上的系谱图是照题意加画的，Ⅱ-3、Ⅲ-1 两个编号是我们起的，题目里没有；讲稿里说了「在图上记作」。真正的高考题是题设只在图里，那需要题图解析，这一轮没有碰。
- **布局只试过八个人以内的图**（p05 和验收里的几张）；规格把横坐标定成「不规范、满足性质」，就是因为没有把握给出一个适合所有图的算法。
- **伴 Y 遗传**只在「是否与图相容」这一步被参考实现跑过；它不写基因型的规定（`geno()` 报错）是规格里定的，参考实现和验收测试都没有覆盖。
- `kernel-bio` 的参考是全枚举，人多了会指数爆炸；规格没有规定算法，验收只到八个人。
- `tutor-prep p05` / `p06` 在编译器完成前会失败（语法错误）；`scripts/bootstrap.sh` 和首页还是四节课。
- 规格里留给实现的自由度：系谱图的横坐标；两个渲染器的配色、线宽、符号大小、字号。
- 没有做的见 V03-ARCH §8。
