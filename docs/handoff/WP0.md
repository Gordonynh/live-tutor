# WP0 交接：契约、脚手架、依赖、样例

2026-12-07。读完本文再动手。与 `docs/MVP-ARCH.md` 冲突处，以 §9 和本文为准。

## 1 命令

```bash
pnpm bootstrap          # pnpm install + 两个 uv sync + 生成契约（已跑过，一般不用再跑）
pnpm dev                # web 5273、tutor 7860、ingest 7862（已实测三个端口都通，/api 代理到 7860，/ws 代理到 ws://7860）
pnpm gen:contracts      # pydantic → packages/contracts/schema/*.json + ts/index.ts
pnpm test               # 名表检查 + 契约新鲜度 + 全部 pytest（两个环境）+ tsc + vitest
```

Python 一律走包装脚本（内部是 `uv run --no-sync`，并设好 `UV_PROJECT_ENVIRONMENT`），在任何目录下都能用：

```bash
scripts/py pytest services/kernel -q                 # 主环境 ~/.venvs/live-tutor-main
scripts/py pytest packages/board-script -q
scripts/py pytest services/tutor/tests/voice -q
scripts/py tutor-prep fixtures/problems/p01_pyramid_dihedral.md
scripts/py-ingest pytest services/ingest -q          # ingest 环境 ~/.venvs/live-tutor-ingest
```

等价的手写形式：`UV_PROJECT_ENVIRONMENT=$HOME/.venvs/live-tutor-main uv run --no-sync pytest packages/contracts -q`。
MVP-ARCH §7 里的 `uv run --package X pytest …` 也能用，但**必须带 `--no-sync` 并设好环境变量**。
ingest **不要** `cd services/ingest && uv run`（不设变量会在仓库里建 `.venv`），用 `scripts/py-ingest`。
pytest 已配 `--import-mode=importlib` 和 `asyncio_mode=auto`，各包的 `tests/` 不需要 `__init__.py`。

不要再加依赖，不要动根目录的 `package.json`、`pnpm-lock.yaml`、`pyproject.toml`、`uv.lock`、`services/ingest/uv.lock`。
各包自己的 `package.json` 里可以改 `scripts`，不能改依赖。缺依赖写到 `docs/handoff/<WP>.md`。

## 2 模块名与目录

| 目录 | 发行名 / import 名 | 环境 | 归属 |
|---|---|---|---|
| `packages/contracts` | `contracts`；TS 包 `@lt/contracts`（`ts/index.ts`，生成物） | 主 + ingest | WP0，只读 |
| `packages/board-script` | `boardscript` | 主 | WP2 |
| `services/kernel` | `kernel`；入口 `kernel-serve = kernel.serve:main` | 主 | WP1 |
| `services/tutor` | `tutor`；入口 `tutor-prep = tutor.prep.cli:main`；`tutor.app:app` | 主 | WP5（`voice/`、`tts/`）、WP6（其余） |
| `services/ingest` | `ingest`；`ingest.app:app` | ingest | WP4 |
| `packages/board-runtime` | `@lt/board-runtime`（`src/index.ts`） | pnpm | WP3 |
| `apps/web` | `web` | pnpm | WP3；`src/voice/` 归 WP5 |

两个入口脚本已经在 `pyproject.toml` 里声明并装好，对应模块现在是占位（返回 2），照这个路径实现即可，**不要改入口名**（改了要重装）。
`tutor/app.py`、`ingest/app.py`、`board-runtime/src/index.ts`、`apps/web/src/*` 都是占位，直接覆盖。各包 `tests/test_scaffold.py` 可删。

## 3 实际安装的版本

Python 3.12.11，uv 0.13.13，Node 25.9，pnpm 10.28.1。全部与 MVP-ARCH §2 的钉版一致，没有降级。

- 主环境：fastapi 0.165.2、starlette 1.10.0、uvicorn 0.55.0（standard）、pydantic 2.14.4、sympy 1.14.0、lark 1.3.1、edge-tts 7.4.2、httpx 0.29.0、sse-starlette 3.7.1、python-multipart 0.0.34、websockets 17.4、numpy 2.5.5、pytest 9.2.0、pytest-asyncio 1.5.0、jsonschema 4.26.0、httpx2 2.18.0。
- ingest 环境：rapidocr 3.10.0、onnxruntime 1.32.0、pypdfium2 5.15.2、pillow 13.0.0、numpy 2.5.5、fastapi、uvicorn、python-multipart、pydantic、httpx、httpx2、pytest、pytest-asyncio，以及可编辑安装的 `contracts`。
- Web：vite 8.4.1、react / react-dom 19.3.1、typescript 7.0.2、zustand 5.1.0、mathjax 4.1.3、@mathjax/src 4.1.3、roughjs 4.6.6、lxgw-wenkai-screen-web 1.530.0、@ricky0123/vad-web 0.0.31、onnxruntime-web 1.31.1、vitest 5.1.2、@playwright/test 1.65.2、jsdom 31.0.1、@vitejs/plugin-react 6.3.1、vite-plugin-static-copy 4.1.1、concurrently 10.1.0、@types/react 19.3.3、@types/react-dom 19.3.0、@types/node 26.6.11。

注意：
- **starlette 1.10 的 `TestClient` 以 `httpx2` 为后端**（已装）。应用代码里发 HTTP 请求仍用 `httpx`。
- **TypeScript 是 7.0（原生编译器）**：`tsconfig` 用 `moduleResolution: "bundler"`，不要用 `baseUrl` 之类已移除的选项。两个包的 `tsc --noEmit` 已通过。
- RapidOCR 3.10 的 wheel 自带 PP-OCRv6 small 的 det / rec 和 cls 模型，**首次运行不联网**。调用：`RapidOCR()(path, return_word_box=True, return_single_char_box=True)`，结果的 `boxes / txts / scores / word_results`，`word_results[i]` 是 `(字, 置信度, 四点框)` 的序列。
- MathJax：浏览器里用 `mathjax/tex-svg.js`；要同步排版或在 Node / vitest 里排版，用 `@mathjax/src/js/*` + `liteAdaptor`（已在 Node 里实测能把 `\dfrac{2\sqrt{6}}{3}` 转成 SVG）。
- Playwright：`apps/web/playwright.config.ts` 已配 `channel: 'chrome'`（本机 Chrome 158，已实测能启动），不要 `playwright install`。
- pnpm 会提示 `Ignored build scripts: protobufjs`，无害。

## 4 契约（`packages/contracts/contracts/*.py`）

唯一来源是 pydantic 模型；`ts/index.ts` 和 `schema/*.json` 是生成物，勿手改。所有模型 `extra="forbid"`。字段说明都在源码的 `Field(description=…)` 里，也生成到了 TS 注释里。要点：

- `Lesson { v:1, id, title, column_w:560, warnings[], materials{别名→Material}, figs{名→Fig}, stanzas[], qas[] }`
- `Utt { id, say, audio|null, dur, timing, times[[c0,c1,t0,t1]], ops[] }`。`Utt.id`：讲解是 `<stanza>.u<n>`，问答是 `qa.<qa id>.u<n>`。`audio` 是相对课程根地址的路径（`audio/b3.u1.mp3`），`null` 表示无声。
- `Op` 是按 `k` 区分的联合，九种：`text`、`math`、`fig.show`、`fig.pulse`、`fig.mark`、`fig.meas`、`fig.view`、`mat.mark`、`mat.view`。`Op.id = <utt id>.<n>`，按动作行在脚本里的顺序编号。
- `fig.mark.pts`：`right` / `arc` 是 `[X, 顶点, Y]`；`parallel` / `equal` 是 `[A,B,C,D]`，表示 AB∥CD / AB=CD。
- 图内实体字符串（`ents`）：`"P"` 点、`"PC"` / `"A1M"` 线段（两端点顺序不限）、`"face(P,A,C)"`、`"ang(B,E,D)"`、`"body"`。图上的东西在被 `fig.show` 之前都不可见。
- `Qa { id, triggers[], utts[] }`。`_` 开头的 id 是保留字、不参与匹配：`_fallback`（必有）、`_filler`（可选，每个 utt 是一句垫话，`ruling.commit` 后客户端任选一句播放）。
- `Material { id, kind, pages[{n,w,h,img}], text }`；`AnchorIndex`、`AnchorBlock`、`AnchorLine`、`AnchorChar`。**锚点 id 相对于材料**：块 `q1`、行 `q1.L1`、题图 `q1.fig1`；脚本里写 `D1.q1.L2`（`D1` 是 `use D1` 声明的别名，指本课的第一份材料）；`mat.mark.src` 写 `q1.L1[22:30]`。`AnchorLine.text` 必须等于 `chars[].c` 的拼接（有校验），不含空格。
- `Quad` 是 8 个数：左上、右上、右下、左下，页面归一化。
- `Scene`（模型层解析结果，WP2 产出、WP1 消费）：`{name, kind, solid{template, args, line}, params[], lets[], segs[], asks[], proves[], checks[]}`。表达式是 `Call{fn, args[], kw{}}`，叶子是原样字符串（点名、线名、已定义的名字或标量式 `2*pi/3`）；标量式由内核自己用白名单文法解析。样例：`fixtures/golden/p0x.scene.json`。
- `KernelResult { name, fig, pts_exact, params, facts{名→Fact}, proofs{名→Proof}, checks{}, warnings[], elapsed_ms }`。`Fact { name, kind, expr, exact, latex, spoken, float, deg|null }`，角度的主形式是弧度，`deg` 是同样四个字段的角度制形式。`Proof { name, expr, status: proved|refuted|unknown, spoken, board }`。
- 端口（`contracts.ports`，仅 Python）：
  - `KernelPort.evaluate(scene) -> KernelResult`；`KernelPort.holds(scene, rel: Call) -> bool | None`（编译器在输出关系标记前调用，规则 3）。
  - `TtsPort.synthesize(say) -> TtsResult{audio: bytes, mime, dur, words[TtsWord{text,t0,t1}]}`（毫秒）。
- 会话消息（`/ws/session`，每帧一个 `{t,…}`）：上行 `greet`、`pos`、`barge.onset`、`halt`、`ask`、`typed`、`resume`；下行 `ready`、`asr.final`（保留，浏览器 ASR 下不用）、`ruling`、`live.utt`、`turn.end`、`error`。客户端提问一律发 `ask {text, via: "speech"|"typed"}`；`typed` 只为兼容 §5，服务端按 `ask` 处理。`ruling` 带 `verdict`、`text`、`reason`（`echo`/`empty`/`noise`）、`qa`（命中的分支 id）。TS 里 `error` 消息的类型名是 `ErrorMsg`。
- REST：`MaterialCreated`、`MaterialDetail{material, index, summary}`、`LessonCreate`、`LessonCreated`、`LessonState{id, status, reason, message, lesson}`（SSE 每个事件也是它）。未配置模型：`status="failed"`、`reason="model_not_configured"`。

### 相机与投影（内核打分与客户端绘制必须一致）

世界坐标右手系、z 向上。ψ = yaw，θ = pitch（度）：

```
x' = x·cosψ − y·sinψ        y' = x·sinψ + y·cosψ
screen_x      = x'
screen_y(向上) = y'·sinθ + z·cosθ          （SVG 的 y 取负）
toward_viewer = −y'·cosθ + z·sinθ          （越大越靠近观察者）
```

面的顶点从外侧看是逆时针（右手定则给出外法向）；外法向的 `toward_viewer > 0` 即正面。`fig.view` 的 `yaw` / `pitch` 是绝对目标，`spin` 是 yaw 的相对增量。

## 5 样例

| 文件 | 内容 |
|---|---|
| `fixtures/scripts/p01.bs`、`p02.bs` | 手写课程脚本：4 个 stanza（b1 审题带材料标注）、问答分支（p01 13 条、p02 11 条）、`_fallback`、`_filler` |
| `fixtures/golden/d1.png`、`d2.png` | 1600×900 的「题面照片」（宋体、旋转 0.6°、光照不均、噪声、带题图） |
| `fixtures/golden/d1.index.json`、`d2.index.json` | RapidOCR 实跑出的逐字框；题图区域里的顶点字母已剔除，题图块是 `q1.fig1` |
| `fixtures/golden/p0x.scene.json` | `.bs` 里 fig 块应解析成的 `Scene`（含行号） |
| `fixtures/golden/p0x.kernel.json` | 期望的内核输出 |
| `fixtures/golden/p0x.lesson.json` | 期望的显示列表，`timing:"interp"`、`audio:null`，可直接喂给播放器 |
| `fixtures/tools/make_materials.py` | `scripts/py-ingest python fixtures/tools/make_materials.py` 重新生成图片和索引 |
| `fixtures/tools/build_golden.py` | `scripts/py python fixtures/tools/build_golden.py` 重新生成 scene / kernel / lesson |
| `fixtures/qa_vectors.json`、`fixtures/tools/build_qa_vectors.py` | 问答匹配的共用测试向量（Python 与 TS 两份实现都要对上分支和分数）；改了触发短语或匹配规则后重跑这个脚本刷新分数 |
| `fixtures/tools/check_reveals.py` | `scripts/py python fixtures/tools/check_reveals.py data/lessons/p01`：检查烘焙后的课程里有没有「先显示、后念到」的数值，收尾转图有没有把讲过的面转到背面 |

`build_golden.py` **不是**内核也不是编译器：两道题的几何是手写的、用 SymPy 断言核对过（E = (4/3, 4/3, 2/3)、BE = 2√6/3、cos = −1/2、φ = 2π/3；AM = √2、A1M = √6、sin = √6/3），呈现层只读得懂这两份脚本用到的写法。WP1 / WP2 可以读它当参考，但不要 import 它。

已知的真实 OCR 行为（保留在样例里）：行末的 `；` `，` `：` 可能被识别成半角 `;` `,` `:`。引文匹配必须先去空格并做 NFKC（规则 4）；对这两张图，NFKC 前后长度相同，下标可以直接对应。d1 的 L1[22:30] 正好是「边长为2的正方形」。

样例里**规范性**的部分（各包的输出应与之相等）：`pts_exact`、`facts[*].exact / float`、`deg.exact`、`proofs[*].status`、`faces`、`segs`、`Op` 的种类、顺序、`at`、`ents` / `pts` / `runs` / `src`、`say`。**非规范性**：`camera`（任何不重叠的视角都行；样例取 p01 `{yaw:-12,pitch:18}`、p02 `{yaw:-62,pitch:20}`，MVP-ARCH §4.4 里的 −28 / 18 会让 O 压在 PB 上，没有采用）、`elapsed_ms`、`Fact.expr` 的空格写法、`times` / `t` / `dur` 的具体数值（见 §7）。

## 6 脚本文法的补充（WP1、WP2 需要实现）

1. **文件头**：`lesson <id> <标题>`，`use D1`（别名，按出现顺序对应本课的材料）。
2. **棱柱类模板**（MVP-ARCH 只列了名字）：
   - `solid prism base=<底面> top=A1,B1,C1 height=2`：直棱柱，侧棱垂直于底面；`top` 的点依次在 `base` 各点正上方。
   - `solid cuboid base=rect(A,B,C,D; AB=2, AD=1) top=A1,B1,C1,D1 height=3`；`solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1`（高等于边长）。
   - `Scene.solid.args` 里 `top` 是点名列表，其余是字符串或 `Call`。
   - 坐标约定（与样例一致）：底面第一个点在原点，第二个点在 +x 方向，底面在 z=0，立体在 z>0。`square(A,B,C,D)` → A(0,0,0)、B(s,0,0)、C(s,s,0)、D(0,s,0)；`rtri(A,B,C; right=A, AB=2, AC=2)` → A(0,0,0)、B(2,0,0)、C(0,2,0)。
3. **`plane(…)` 与 `face(…)` 可以写三个以上的点**（`plane(B,C,C1,B1)`），内核要验证共面；朗读和板书用写出来的全部点名：「平面 BCC1B1」、`$BCC_1B_1$`。
4. **关系标记的引用**：除 `F.rt(X,V,Y)`、`F.ang(X,V,Y)` 外，新增 `F.eq(AB,AC)` → `rel:"equal", pts:[A,B,A,C]`，`F.par(AB,CD)` → `rel:"parallel", pts:[A,B,C,D]`。都要先经 `KernelPort.holds` 确认。
5. **问答分支**：`qa <id> 触发1 | 触发2 | …`；`qa _fallback`、`qa _filler` 没有触发短语。分支里每个 `>` 行是一个 `Utt`。
6. **提示点**：`@` 后跟十进制数字（贪婪），所以 `@1A1 在底面上…` 是提示点 1 后面跟着点 A1。
7. **槽位原样替换，不自动加空格**。要空格就在脚本里写：`所以 {?F.c1}。`（p01 的 b2 因此比 §4.4 的原文多一个空格）。
8. **规则 6 的「被引用」** 包括被别的 `ask` / `check` 引用（p02 的 `theta` 只被 `sin(theta)` 用到）。
9. **规则 2** 里，点名中的数字（`A1`、`BCC1B1`）按「题目原文里出现过」处理。
10. `view D1 focus=q1` → `mat.view`，`quad` 取块 `q1` 的四边形。`jot` 里 `$…$` 之外的槽位单独成一个 math run（v0.2 评审后：紧跟在公式后面的并进那一段，`$x_1=${=G.x1}` 是一段 `x_1=-1`）。
11. p01 的 fig 块比 §4.4 多两行 `ask pb = len(P,B)`、`ask pc = len(P,C)`（问答 q4 要用）。

### 朗读与 LaTeX（样例采用的写法，WP1 的朗读器请对齐）

| 值 | `exact` | `latex` | `spoken` |
|---|---|---|---|
| −1/2 | `-1/2` | `- \dfrac{1}{2}` | 负二分之一 |
| 2√6/3 | `2*sqrt(6)/3` | `\dfrac{2 \sqrt{6}}{3}` | 三分之二倍根号六 |
| √6/3 | `sqrt(6)/3` | `\dfrac{\sqrt{6}}{3}` | 三分之根号六 |
| 2√2 | `2*sqrt(2)` | `2 \sqrt{2}` | 二倍根号二 |
| √2 | `sqrt(2)` | `\sqrt{2}` | 根号二 |
| 2 | `2` | `2` | 二 |
| 2π/3 | `2*pi/3` | `\dfrac{2 \pi}{3}` | 三分之二派 |
| 120° | `120` | `120^\circ` | 一百二十度 |
| arcsin(√6/3) | `asin(sqrt(6)/3)` | `\arcsin{\left(\dfrac{\sqrt{6}}{3} \right)}` | 反正弦三分之根号六；角度制「约五十四点七度」、`\approx 54.7^\circ` |

- `exact` 是 SymPy 的 `str()`；`latex` 是 `sympy.latex(x, inv_trig_style="full")` 把 `\frac` 换成 `\dfrac`；角度制是 `<数>^\circ`。
- 断言：`perp(BD, plane(P,A,C))` → spoken「BD 垂直于平面 PAC」，board `$BD\perp$ 平面 $PAC$`；`perp(DE, PC)` →「DE 垂直于 PC」、`$DE\perp PC$`；点名里的数字在 LaTeX 里写成下标（`BB_1`）。拉丁字母与汉字之间留一个空格。

## 7 无声时间轴（`timing:"interp"`）的参考算法

样例用的是下面这套，WP2 的 `bake` 在没有词表时照此实现，就能与样例逐数相等（不强制）：

- 每个字符的时长（毫秒）：空白 0；`，、,` 260；`。！？；：.!?;:` 420；`-` 60；ASCII 字母数字 240；汉字 210；其余 120。
- `times`：每个有时长的字符一段 `[c0,c1,t0,t1]`；时长为 0 的字符并入前一段（句首的并入后一段）。`dur` 是总和。
- `Op.t`：包含 `at` 的那一段的 `t0`（`at` 落在并入的空白上则取 `t1`）；`at` 在句末取 `dur`。
- `Op.dur`：到本句下一个更晚的提示点（没有就到句末）的间隔，再夹到区间内：`fig.show` 400–900、`fig.pulse` 500–1000、`fig.mark` / `mat.mark` 300–800、`fig.meas` 400–900、`fig.view` 800–2000、`mat.view` 400–900、`math` 600–2400、`text` 每个字形 60–120。字形数按写到板上的算，不按 TeX 源码长度：文字 run 数非空白字符；公式 run 里一个符号命令（`\perp`、`\sqrt`）算 1，排版命令（`\text`、`\dfrac` 等）、花括号、`_`、`^` 不算，所以 `B\text{-}PC\text{-}D` 是 6、`\dfrac{2 \sqrt{6}}{3}` 是 4。`text` 和 `math` 另有上限：最晚在句末后 350 毫秒（运行时的句间隔）结束。
- 有词表时，`at == 0` 的提示点落在第一个词的 `t0`，不是 0（音频开头有一小段静音）。

## 8 给各包的提醒

- **WP1**：输入用 `p0x.scene.json`，输出对 `p0x.kernel.json`。`Fact.kind`：`len`→length，`dihedral` / `line_plane` / `ang` / `line_line`→angle，`cos|sin|tan`→scalar，`area`、`volume`。还要实现 `holds`。
- **WP2**：`.bs` → `Scene` 对 `p0x.scene.json`（`line` 是 1 起的源文件行号，`Call.kw` 没有时是 `{}`）；编译结果对 `p0x.lesson.json`。在 WP1 就绪前，可用 `p0x.kernel.json` 做一个假的 `KernelPort`。
- **WP3**：`fixtures/golden/p0x.lesson.json` 可直接播放（无声，按 `dur` 走时钟）；材料图在同目录，`Material.pages[].img` 是相对路径。`vite.config.ts` 已放开 `server.fs.allow` 到仓库根。`fig.view` 的 `yaw/pitch/spin` 可能是 `null`。
- **WP4**：对 `d1.png` 实跑应得到与 `d1.index.json` 相同的四行文字。题图里的顶点字母会被 OCR 成单字行，需要按版面把它们归到 `q1.fig1`（样例生成时是因为知道题图位置才剔除的）。`contracts` 在 ingest 环境里可直接 import。
- **WP5 / WP6**：会话消息与 REST 模型都在 `contracts` 里；`config/models.toml`、`config/dev.env` 是占位。edge-tts 不可用时走 §7 的无声时间轴。
