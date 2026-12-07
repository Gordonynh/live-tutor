# V02-kernel-chem 交接：化学内核

> **2026-12-07 补记**：v0.2 评审之后化合价加了范围检查（缺陷 9）、分数的线桥标注只写总数（缺陷 10）、配法不唯一时加得失电子的记账行（缺陷 11）、画不出的线桥不再放进图（缺陷 8），本文相应的说法已经过时，以 [FIX2](FIX2.md) §4 为准。

2026-12-07。规格是 [`docs/V02-ARCH.md`](../V02-ARCH.md) §2.2、§4.2，分工见 [`V02-DESIGN.md`](V02-DESIGN.md) §4.2。本轮没有执行任何 git 写操作，没有新增依赖（只用到已有的 SymPy、Lark）。

## 1 结果

- `kernel.chem.evaluate` / `holds` / `oxidation_tex` 已实现，`STUB` 已删。p04 的场景算出来与 `fixtures/golden/p04.kernel.json` 全等（图、事实、断言、核对、警告），经调试用的 HTTP 服务（临时起在 7893 端口，已停）再取一次也全等。
- 用真实内核跑 `tutor-prep p04 --tts silent --data <临时目录>`：能跑完，产出的 `lesson.json` 的 `figs` 和 60 句讲稿与 `p04.lesson.json` 相同。
- 85 条高中氧化还原方程式：66 条完整求解（系数、转移电子数、被还原与被氧化的元素、三条线桥），19 条属于规格说不支持的类型（歧化、归中、多种元素同时变价），`evaluate` 在 `rxn` 行报「not supported」，但模块函数 `balance`、`electrons` 仍给出系数和电子数。期望值是照课本方程式手写的，不是从内核抄的。

## 2 文件

| 文件 | 内容 |
|---|---|
| `services/kernel/kernel/chem.py` | 场景求解：物质 → 系数 → 得失电子 → `ask` → `prove` → `check` → 图。另有文本接口 `read_equation`、`balance`、`electrons`、`is_balanced` |
| `services/kernel/kernel/chem_formula.py` | 化学式解析（括号、方括号、结晶水、电荷）和化合价规则表 |
| `services/kernel/kernel/chem_reader.py` | 读法：化合价、计数、物质名、方程式、线桥标注、断言 |
| `services/kernel/kernel/chem_names.py` | 词典：1–92 号元素名；406 种物质和离子（不算离子 334 种）；14 种溶液名 |
| `services/kernel/tests/test_chem_formula.py` | 解析 11 例、坏化学式 27 例、化合价 106 例、结晶水、词典体检、物质名 |
| `services/kernel/tests/test_chem_redox.py` | 上面的 85 条方程式 |
| `services/kernel/tests/test_chem_scene.py` | 度量、断言、核对、读法、坏输入的行号、限时、文本接口 |

没有动别人的文件。

## 3 做法

**化学式**：正则切词，元素符号查表（不在表里的报错），任何文本都不求值。`Formula` 里有显示段 `parts`、位点 `sites`（一个元素记号一个位点，带原子数）、电荷、物质 id 和整条 mhchem 源文。结晶水的点接受 `·`、`.`、`*`，统一写成 `*`；显示段是 `*5`（Node 里验证过 `\ce{*5}` 能单独排版）。

**化合价**按位点算，不按元素算，所以 NH₄NO₃ 的两个氮分别是 −3 和 +5；分不开的取平均（Fe₃O₄ 是 +8/3）。规则顺序同规格 §4.2，实现时补了这些：

- 规则 3 逐个赋值，电负性大的先来（Cl、Br、I、S），所以 ICl 得到 I +1、Cl −1。
- 规则 4 的原子团共 31 个（`_GROUPS`），除规格列的九个外还有 HSO₄⁻、SO₃²⁻、NO₂⁻、NH₃、NH₂⁻、ClO⁻ 到 ClO₄⁻、CrO₄²⁻、C₂O₄²⁻、CH₃COO⁻、CN⁻、SCN⁻ 等。只剩一个未定元素、但它占两个位点且都落在原子团里时也按原子团拆（NH₄NO₃）。
- 过二硫酸根 S₂O₈²⁻ 先于固定值处理：S 取 +6，氧取平均 −7/4。
- 固定值加起来对不上电荷、且含氧时，放开氧重算（KO₂ 的氧是 −1/2）。
- 氢「只和金属结合」里把硼也算进去（NaBH₄ 的氢是 −1）。
- 结晶水的每一段单独算（Na₂O₂·8H₂O 的过氧根不会和水平均）。
- 五种规则算不对或算不出的物质按组成查表（`_WHOLE`）：FeS₂、CuFeS₂、FeCr₂O₄、Si₃N₄、SiC。

**配平**：组成矩阵加电荷行，`sp.Matrix.nullspace()`。零维报「cannot be balanced」，多于一维报「N independent balancings」，一维但有零或负的分量也报错。求出系数后再按原子数和电荷重数一遍。

**得失电子**：对每种元素，按价态统计两边的原子数之差，减少的价态是来源，增加的是去向。恰好一个来源和一个去向才算「一种变化」。这比规格里「比较价态集合」宽一点：旁观的同种元素可以处在别的价态（H₂O₂ + Fe²⁺ + H⁺ 里硫酸根和水的氧不妨碍判定 −1 → −2）。在样例工具支持的那类反应上结果相同。

**线桥端点**：几种反应物或生成物都含有该价态的原子时，若总数超过变价的原子数（有旁观的）且恰好只有一种物质的原子数等于变价原子数，就取它（Cu + H₂O₂ + H₂SO₄ 里取水而不是硫酸铜）；否则取第一种并写一条 warning。

**限时**：每条语句经 `guard.call_with_timeout`，超时抛 `KernelTimeout` 并带行号。结果按场景内容缓存 16 条，`evaluate` 返回深拷贝。

## 4 与规格不同或规格没写的地方

请负责人确认，需要的话我按规格改回去。

1. **不是氧化还原的反应可以求解**：照常配平和出图，`bridges` 为空；`transfer()`、`gain`、`loss` 在各自的行报错，`reduced` / `oxidized` / `oxidant` / `reductant` 判为 refuted，`conserved()` 为 proved。
2. **`gain(El, 物质)` / `loss(El, 物质)` 只数处于变价价态的原子**：反应物数旧价态，生成物数新价态。`loss(Cl, Cl2)` 仍是 2；`loss(Cl, KCl)` 会报错（样例工具会给 1）。
3. **`oxidant` / `reductant` 可能是 unknown**：Al + NaOH + H₂O 里 +1 价的氢在两种反应物里而且全部被还原，内核不猜哪一个是氧化剂。
4. **物质 id 与元素符号相同时只留物质那条事实**（Fe + CuSO₄ 里的 `Fe`、`Cu`，kind 是 species，读法相同）。
5. **`ask` / `prove` 的名字必须小写开头**，不能是 `left`、`right`、`pi`、函数名，不能重名。
6. **标注 `aq` 也念溶液名**（HCl(aq) 念「盐酸」）；浓、稀只对词典里有溶液名的物质加前缀。
7. **结晶水的 id** 把点写成 `_`（`CuSO4_5H2O`）。规格的 `rxn` 文法里没有结晶水，脚本目前写不出来，只有内核和文本接口能用。
8. **一种元素在一种物质里有两个价态时**，`ox(El, 物质)` 报错并列出两个值；`oxidation_tex` 用 `,\ ` 连起来。
9. 得失电子数不是整数时（Fe₃O₄ 的每个铁 8/3），事实的 kind 是 scalar，线桥标注写成 `3\times \dfrac{8}{3}e^-`。

## 5 测试结果（实际运行）

| 命令 | 结果 |
|---|---|
| `scripts/py pytest services/kernel/tests/test_chem_*.py -q` | 454 通过（golden 32、formula 174、redox 175、scene 73） |
| `scripts/py pytest services/kernel -q` | 782 通过，2 跳过（两条都是「桩已换掉」的提示） |
| `scripts/py pytest packages/board-script services/kernel -q` | 1132 通过，2 跳过（含编译器的端到端比对） |
| `scripts/py python fixtures/tools/build_golden_v02.py --check` | 退出码 0 |
| `pnpm test` | **退出码 1**。唯一的失败见下一条；其余：主环境 2099 通过、2 跳过，ingest 41 通过，类型检查通过，board-runtime 96 通过，web 46 通过 |

`pnpm test` 的失败不在我名下，没有改：`scripts/check-names.py` 报 `services/kernel/tests/test_func_cases.py:209` 的注释里有一个名表里的词（工具给的替换提示是 stanzas），连带 `packages/contracts/tests/test_name_guard.py::test_this_repository_is_clean` 失败。那个文件属于 kernel-func，把注释里的那个英文动词换掉即可。我的四个模块和三个测试文件没有命中。

## 6 缺口

- **零空间二维的常见反应被拒绝**：KMnO₄ + H₂O₂ + H₂SO₄、Na₂S₂O₃ + H₂SO₄ 都是。规格要求报错，实现照做。要支持得加一条化学约束（例如声明 H₂O₂ 只被氧化），需要脚本文法配合，没有做。
- **歧化、归中、多种元素同时变价**不出线桥、整个场景报错（规格如此）。`chem.electrons` 用「同种元素按价态顺序配对」能算出这些反应的电子数（19 条都对上了），但脚本里用不到；线桥要支持的话得先定同一种元素两条桥的实体名。
- **平均价态的副作用**：Fe₃O₄ + HCl → FeCl₂ + FeCl₃ + H₂O 本来不是氧化还原，按平均价态会被当成铁的歧化而拒绝。线桥标注里会出现分数（`9\times \dfrac{1}{3}e^-`、`40\times \dfrac{1}{4}e^-`），课本通常不这样写。
- **线桥端点仍可能不合习惯**：NH₃ + O₂ 里氧去了 NO 和 H₂O 两处，只画到第一处（有 warning）。第 3 节的取法是按原子数推的，不是化学上的证明。
- **化合价的约定**：NCl₃ 算成 N +3、Cl −1，SiH₄ 算成 Si −4，有机物的碳取平均。没列进 `_WHOLE` 的含两种过渡金属的物质会报错（CuFeO₂）。
- **词典以外的物质**念成化学式本身并有 warning，配音会很怪。词典没有请人校对过，是我按高中教材的叫法写的；测试只保证每个键能解析、能算出化合价、名字是汉字。
- **没有做**：半反应里的电子 `e^-`、离子方程式的拆分、反应条件、计量计算、同一物质两边都出现（催化剂）。
- 计数的读法仍是「二」，方程式里的系数 2 念「两个」（规格如此）；「个」对离子和金属单质不太顺（「三个铜」）。
- 浏览器里没有看过化学图（那是 runtime 包的事）；我只核对了数据。
