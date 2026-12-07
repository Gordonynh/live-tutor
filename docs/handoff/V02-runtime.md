# V02-runtime 交接：函数图像、化学方程式和表格的渲染

2026-12-07。范围：`packages/board-runtime/src/**`、`apps/web/src`（两处文案）、`apps/web/e2e/v02.spec.ts`。规格是 [`docs/V02-ARCH.md`](../V02-ARCH.md) §5，分工是 [`V02-DESIGN.md`](V02-DESIGN.md) §4.4。没有新增依赖，没有动清单和锁文件，没有执行 git 写操作。

三个占位渲染器都换成了真实现：`plot2dRenderer`、`chemRenderer` 不再带 `stub`，`TABLE_STUB = false`，`figs.test.ts` 里三个 `skipIf` 块现在都在跑。

## 1 命令与结果

```bash
pnpm --filter @lt/board-runtime test      # 96 passed（12 个文件）；设计阶段是 62 passed + 9 skipped
pnpm --filter web test                    # 46 passed
pnpm -r --if-present typecheck            # 两个包都通过
scripts/py python scripts/check-names.py  # 只看本包的文件：0 命中（全仓库的结果见 §6）

# e2e：对着一个已经在跑的非默认端口，不碰 5273
cd apps/web && pnpm exec vite --bypass-lock --port 5393 --strictPort &
LT_E2E_BASE_URL=http://127.0.0.1:5393 pnpm exec playwright test e2e/v02.spec.ts e2e/lesson.spec.ts
#   12 passed + 1 skipped（skipped 的是要 tutor 服务的那条）；v0.1 的七张基准图原样通过
```

生产构建也试了一次（`vite build --outDir <临时目录>`，再用 `vite preview` 在 5394 打开 `golden-p04`）：mhchem 打进了主包，方程式和线桥正常，控制台没有报错。两个临时服务都已停掉，`apps/web/dist` 没有动。

## 2 做了什么

| 文件 | 内容 |
|---|---|
| `src/figs/plot2d.ts` | 函数图像。`plotFrame`（窗口线性映到块内，不等比）、`parsePlotEnt`、`curvePolylines` / `cutPolylines`（按屏幕弧长从左到右截）、`plotSvg` |
| `src/figs/chem.ts` | 方程式。`chemLayout`（一行排版，按图和宽度缓存）、`partMath`、`chemSvg` |
| `src/figs/table.ts` | `fig.grid` 的表格：手画的格线、每格文字和公式混排 |
| `src/figs/draw.ts` | 三者共用：带种子的 rough.js 笔画（连成一条子路径）、文字 / 公式混排、字形光晕、斜体点名 |
| `src/typeset.ts` | 打开 mhchem：引入 `MhchemConfiguration.js`，`packages` 加 `'mhchem'` |
| `src/board.ts` | 板面跟随的对象从「最后一行字」改成「列里最靠下的、已经上板的块」（见 §4） |
| `src/font.ts` | `BOARD_FONT` 挪到这里（`board.ts` 仍然导出），免得 `figs/` 反过来依赖 `board.ts` |
| `src/figs/{plot2d,chem,table}.test.ts`、`typeset.test.ts` | 新增 25 条单测 |
| `apps/web/src/Home.tsx`、`lessonSource.ts` | 首页多两张样例卡片（p03、p04）；「没有这个样例」的提示改成 p01 到 p04 |
| `apps/web/e2e/v02.spec.ts` + 四张基准图 | 5 条用例，见 §5 |

### plot2d

- 块高 316，窗口铺满（左右留 30、上 22、下 26 放轴名、箭头和刻度）。窗口不含 0 时轴贴在边上。
- `axes`：先画 x 轴，再画 y 轴，最后淡入刻度、`O`、`x`、`y` 和刻度处的浅色网格线。轴是 rough.js 的手画线，曲线是内核采样点连成的精确折线（数据不加抖动）。
- `f` / `arc(f,i)`：按进度从左到右画出；曲线画到右端时在旁边淡入 `y=<curves[f].tex>`。
- `zone(f,i)`：增用暖色、减用冷色的竖带，顶上一个 ↗ / ↘（离 y 轴太近时让开）。
- 点名的位置对每张图是固定的：八个方向里离「所在曲线、两条轴、所有 `level` 线、`span` 的两条竖线、自己的切线、色带箭头、别的点」最远的那个，所以后面的东西出现时名字不会跳。
- `drop(A)`：到两轴的虚线；坐标和已有刻度重合时不重复写（p03 的 A、B 都重合）。`tan(A)`：屏幕上固定 90 像素，斜率按两轴各自的比例换算。`span`：轴上加粗、端点实心 / 空心、两条竖虚线。
- 刻度数字画在曲线上层，背后是同形的描边光晕（不是白底方块），压在色带或曲线上也看得清。
- `pulse`：曲线、色带、点、切线、水平线、垂线、区间、坐标轴都有对应的闪法；进度 0 和 1 时输出与没有它时逐字相同。

### chem

- 整行按「所有系数都在」排版并缩到列宽以内（字号上限 22；p04 缩到 19.3，正好占满 14 到 546），所以系数出现时别的东西不动。每个 `ChemPart` 单独排，化合价挂在**元素符号**的中心（`O4` 取 `O` 的中心，不是 `O4` 的中心）。
- `eqn` 一段一段从左到右淡入（像板书写字），单独 `show` 一种物质只写它；两种相邻的物质都单独写了，中间的加号才出现。
- 系数用红色，化合价用蓝色，「得到」的线桥用青色、「失去」的用橙色，单线桥用紫色。箭头和长等号是手画线；`eqsign` 时箭头淡出、两道等号画出来。
- 线桥：从起点原子竖直出去、横过去、带箭头回到终点原子，是**一条连续路径**，前 70% 画线，画完出箭头，后 30% 淡入标注。同一个原子同一侧有两条腿时相隔 9 像素，并按走向排好左右，避免一条线桥的横线穿过另一条的腿；双线桥的标注会让开从上一层穿下来的单线桥的腿。
- 块高由图决定：上方有几层线桥、下方有几层、化合价最高多高。p04 是 170（上两层、下一层）；手造的一条没有线桥的短方程式是 77。

### 表格

表头列按最宽的表头定宽（54 到 96），其余列均分；行高 40，内容更高时撑开；一格放不下时缩小那一格的字号。格线随第一个出现的格子画出。

## 3 用到的开源件与许可

没有新装任何包。

| 件 | 版本 | 许可 | 说明 |
|---|---|---|---|
| MathJax mhchem 扩展 | `@mathjax/src` 4.1.3 自带 | Apache-2.0 | `mjs/input/tex/mhchem/MhchemConfiguration.js` |
| `mhchemparser` | 4.2.1 | Apache-2.0（`LICENSE.txt` 核对过） | MathJax 自己的依赖，经包内的 `#mhchem/*` 子路径引入；Vite 开发服务和生产打包都能解析 |
| rough.js | 4.6.6（v0.1 已有） | MIT | 轴、格线、等号、线桥 |

客户端没有 GPL / AGPL 的东西。

## 4 和规格、脚手架不一样的地方

- **单独排版电荷段有一个坑。** 设计文档说 `\ce{^2-}` 能单独排，这是对的；但 `\ce{^2+}`、`\ce{^3+}` 单独排时，mhchem 把加号当成物质之间的分隔，排出来是「上标 2」后面跟一个基线上的 `+`。运行时现在把形如 `^n+` / `^n-` 的段改排成 `{\vphantom{A}}^{n+}`（就是 mhchem 在完整化学式里自己生成的写法），见 `partMath`。p04 没有离子，这条是用手造的离子方程式在浏览器里看出来的。**内核不需要改**，`ChemPart.s` 照规格给 `^3+` 即可。
- **板面跟随改了。** p03 的第四段只有图动作、没有板书；图块排在表格和两条结论下面，原来的跟随只认文字行，于是整段都看不到正在画的图。现在跟随「最靠下的已上板的块」，图和表格刚上板时也会滚进视野。v0.1 两节课的图在最上面，行为不变（七张基准图逐像素通过）。
- **滚动位置不是时间的纯函数**（v0.1 就是这样：往下拖和往回拖，同一块会停在视野的下沿或上沿）。所以 `v02.spec.ts` 里「拖回去还是原来的画面」比的是图块的标记，不是整页截图。
- 图块的 SVG 是纯函数，`chemLayout` 按图对象做了缓存（`WeakMap`），不影响纯函数性。
- `data-term` 的 `data-x` / `data-w` 是化学式加标注加 ↑↓ 的范围，不含系数；系数是另一个带 `data-coef` 的元素。

## 5 在浏览器里看到的

Vite 起在 5393，假时钟。基准图就是截图（1440 × 900）：

| | |
|---|---|
| ![p03 画到一半](../../apps/web/e2e/__screenshots__/p03-1-drawing.png) | p03 第四段：表格填完，坐标轴和 A、B 已标出，第二段弧画到一半；板面已经滚到图 |
| ![p03 讲完](../../apps/web/e2e/__screenshots__/p03-2-done.png) | p03 讲完：三条色带、两条切线、[−2,2]、C、D、两条水平线；图钉在顶上 |
| ![p04 配平中](../../apps/web/e2e/__screenshots__/p04-1-balancing.png) | p04 第四段开头：骨架、四个化合价、三个系数；给 16、8 留着空位 |
| ![p04 讲完](../../apps/web/e2e/__screenshots__/p04-2-done.png) | p04 讲完：六个系数、长等号、上下两条线桥 |

另外看过、没有留基准图的：p04 的问答 q7（单线桥画在双线桥上面一层，箭头落在 Mn 上，「得到 2×5e⁻」的标注让开了它的腿）；手造的三张图（带括号的 `Cu(NO3)2`、离子方程式、化合价是分数的 `Fe3O4`）；手造的一张 plot（坐标不是刻度的点的 `drop`、`meas` 标签、各种 `pulse`、同时画 f 和 f′）。

`v02.spec.ts` 的五条：表格逐格出现然后图滚进视野并画完（含两张基准图和一次「拖回去标记不变」）；p03 打字提问后图上的点会闪；p04 从骨架到线桥（含两张基准图、物质位置前后不变、板面上没有等宽回退字）；p04 问单线桥，画出来、回答结束后消失；首页有四张卡片。

## 6 `pnpm test` 的结果

最后跑的一次退出码是 1，失败都不在本包名下，我没有动：

- `scripts/check-names.py`：1 处命中，`services/kernel/tests/test_func_cases.py:209`（名表里的一个词，提示改用 `stanzas`）；`packages/contracts/tests/test_name_guard.py::test_this_repository_is_clean` 因此也失败。
- `services/kernel/tests/test_func_cases.py`：15 条失败（kernel-func 的包当时还在写）。
- 其余：Python 主环境 1644 passed、2 skipped；ingest 41 passed；`tsc` 两个包通过；board-runtime 96 passed；web 46 passed。

## 7 缺口

> 2026-12-07 补：下面打了删除线的三条在 v0.2 评审后的修复里解决了，另外修了页面横向溢出和「回答指着板上还没有的东西」，见 [V02-FIX-runtime](V02-FIX-runtime.md)。§2 里「同一侧两条腿相隔 9 像素」现在是 12 像素，「p04 是 170」现在是 136。

- **没有逐句听着看。** 看的是若干个时刻的画面和假时钟下的问答流程，没有按真实时间从头播一遍，也没有配音。
- **两条曲线同时画时，名字会挤。** p03 的 f 和 f′ 都从上边界穿出，两个 `y=…` 标签靠得很近，第二个会往下挪一行，但可能压到另一条曲线。p03 的讲解不画 f′，所以没碰到。
- `drop` 写在轴上的坐标不避让 `O` 和别的刻度（坐标是分数、又靠近原点时会碰到）。
- ~~化学方程式上方始终给单线桥留着一层（p04 里只有问答 q7 用到），平时方程式上面空着大约 37 逻辑像素。~~
- ~~一行排不下的长方程式只会整体缩小，不会折行；字号没有下限。~~
- ~~相邻元素的化合价标注不互相避让（都标出来、元素又很窄时会贴在一起；p04 只标 Mn 和 Cl）。~~
- 表格一次揭示多格时是同时淡入的，没有从左到右的先后（`cellProgress` 的验收测试规定了每格取最大进度）。
- 表格和图里的中文宽度是估的（一个汉字一个字宽），没有用画布量；楷体下够准。
- `demo.spec.ts` 和 `voice.spec.ts` 没有跑（前者要默认端口上的三个进程）；`docs/demo/*.png` 没有动。
- 首页的副标题还写着「上传一道立体几何题」，没有改（上传走的备课流程不在本包范围内，没有验证它对新题型的表现）。
