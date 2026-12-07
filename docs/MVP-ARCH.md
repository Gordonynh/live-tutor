# 实时讲题导师 MVP 架构（v0.1）

日期：2026-12-07。本文只定 MVP，凡与长期设计不同处以本文为准。

> **重要：先读 §9「暂不配置模型」修订。§9 优先于本文其余部分**，凡冲突（Pipecat、ASR、ModelPort 适配器、WP5/WP6 验收）以 §9 为准。
版本与许可来自当日的 `gh api`、PyPI、npmmirror 查询。标 [未验证] 的是没有实跑或没有读到原文的结论。

## 0 十条决定

1. **一个播放器、一只时钟。** 预制课和临场回答的音频都由浏览器自己播放，板书只跟「可听时钟」走。WebRTC 只负责上行麦克风。
2. **语音框架用 Pipecat 1.18 + SmallWebRTC**，单进程、不需要媒体服务器；浏览器回声消除 + Silero VAD + smart-turn v3.2 + sherpa-onnx（SenseVoice）。
3. **TTS 用 edge-tts 一条线**（预制与临场同一个音色），藏在 `TtsPort` 后面。Kokoro 只做离线备选：它不念拉丁字母，立体几何的顶点名全靠字母。
4. **模型只写「板演脚本」**（行式文本，无坐标）。Python 编译器调 SymPy 内核算出坐标和数值，产出 JSON 显示列表。
5. **内核 = SymPy + 自写算子层**（模板化立体图形、构造子、度量、三值断言、中文朗读器）。v0.2 加 RDKit。
6. **材料一律栅格化再 OCR**：pypdfium2 + RapidOCR 字符框，产出锚点索引。模型只看文字摘要，用「行号 + 引文」指位置。v0.1 客户端直接显示页面 PNG，不引入 pdf.js。
7. **白板是自写的 SVG 显示列表播放器**，只复用叶子库：MathJax 4（SVG）、rough.js、霞鹜文楷。每个揭示动画都是进度的纯函数。
8. **3D 不用 WebGL**：内核给三维坐标和面表，客户端做正交投影，凸多面体的虚实线用解析规则判断，可拖动旋转。
9. **ModelPort 自写三个适配器**（claude-cli、Anthropic API、OpenAI 兼容），不用 LiteLLM。备课离线跑，临场回答先播垫话。
10. **版面在客户端算**（偏离长期设计），固定 560 逻辑像素宽的列，纯函数、可重放。

## 1 范围

### v0.1 首个演示（端到端）

1. 学生上传一道高考立体几何题的照片或 PDF，或直接输入题目文字。
2. 页面显示备课进度（识别 → 建模 → 写讲稿 → 配音），用 claude-cli 约 1–3 分钟 [估计，未实测]。
3. 点「开始」：AI 出声讲解；左侧是上传的原题，讲到哪句就在那句上划线、画圈；右侧白板逐字写推导，并画出一张三维图（虚实线、辅助线、直角与角弧标记、度量值），可拖动旋转。
4. 学生随时开口或按空格打断提问。AI 先说一句垫话，再用 1–3 句回答，回答时可以闪动图上已有的线和角；答完从被打断那句的句首接着讲。
5. 验收题：`fixtures/problems/p01_pyramid_dihedral.md`、`p02_prism_line_plane.md`。

不做：登录、计费、多题整卷、手写批改、移动端、断线续传。

### 增量

| 版本 | 内容 | 新增组件 |
|---|---|---|
| v0.2 | 2D 函数与圆锥曲线（p03）；化学（p04）：配平、方程式、2D 结构式；整页多题的版面与公式识别；Kokoro 离线 TTS；pdf.js 清晰缩放 | JSXGraph（取 MIT）、RDKit 2026.9.3、ChemPy 或 SymPy 零空间、MathJax mhchem、PP-DocLayout_plus-L + PP-FormulaNet_plus-M |
| v0.3 | 生物（p05）：系谱图、棋盘格、孟德尔概率；3D 分子；课中提问与分支 | 自写系谱布局与枚举器、three.js 0.187 或 3Dmol.js 3.0 |

## 2 组件选型

### 复用

| 用途 | 组件（仓库） | 许可 | 版本 | 理由 |
|---|---|---|---|---|
| 语音编排、传输 | Pipecat（pipecat-ai/pipecat） | BSD-2 | `pipecat-ai==1.18.0`，extras `webrtc,silero,runner` | 唯一自带本地中文 ASR/VAD/中文轮次模型的框架；一个 Python 进程 |
| 浏览器语音客户端 | pipecat-ai/pipecat-client-web | BSD-2 | `@pipecat-ai/client-js@1.18.0`、`@pipecat-ai/small-webrtc-transport@1.11.4` | 麦克风走 getUserMedia，浏览器回声消除生效 |
| ASR | sherpa-onnx（k2-fsa/sherpa-onnx）+ SenseVoice-small int8 | Apache-2.0；模型为 FunASR 模型许可（需署名） | `sherpa-onnx==2.0.3` | 本机实测 7.2 秒中文用 0.3–0.6 秒；无 torch |
| VAD、轮次 | Silero VAD v6、smart-turn v3.2（均随 Pipecat）；页面内 `@ricky0123/vad-web@0.0.31` | MIT / BSD-2 / ISC | 随 Pipecat | 服务端判回合，页面内做本地压低与暂停 |
| TTS（开发） | edge-tts（rany2/edge-tts） | LGPL-3（仅服务端、不改源码） | `edge-tts==7.4.2` | 实测有中文词级 WordBoundary，能念字母；非官方接口，只用于开发 |
| TTS（离线备选，v0.2） | Kokoro v1.1-zh + kokoro-onnx | Apache-2.0 / MIT | `kokoro-onnx==0.6.1` | 默认不装：依赖 espeak-ng（GPL-3），且不念拉丁字母 |
| 数学内核 | SymPy（sympy/sympy） | BSD-3 | `sympy==1.14.0` | 实测精确求二面角、截面，20–190 毫秒 |
| 表达式与脚本解析 | Lark（lark-parser/lark） | MIT | `lark==1.3.1` | 白名单文法；不把模型输出交给 `parse_expr`（内部用 eval） |
| OCR 字符框 | RapidOCR（RapidAI/RapidOCR） | Apache-2.0 | `rapidocr==3.10.0` | 实测中文、字母、`⊥∥∠` 都有逐字框；只依赖 onnxruntime |
| PDF 栅格化 | pypdfium2 | Apache-2.0 / BSD-3 | `pypdfium2==5.15.2` | 实测可用；PyMuPDF 是 AGPL，不用 |
| 公式排版 | MathJax（mathjax/MathJax-src） | Apache-2.0 | `mathjax@4.1.3`（tex-svg） | 直接产出 SVG，能放进板面 SVG；KaTeX 是 HTML，要套 foreignObject |
| 手绘笔触 | rough.js（rough-stuff/rough） | MIT | `roughjs@4.6.6` | 划线、圈、框；项目已冻结但很小，可随时 vendor |
| 手写字体 | 霞鹜文楷 Screen（lxgw/LxgwWenKai） | OFL-1.1 | `lxgw-wenkai-screen-web@1.530.0` | 已按 unicode-range 分包；随包附 OFL 声明 |
| Web | Vite 8.4、React 19.3、zustand 5.1、TypeScript | MIT / Apache-2.0 | 以锁文件为准 | |
| 服务 | FastAPI 0.165、uvicorn、pydantic 2.14 | MIT / BSD | 以锁文件为准 | pydantic 模型是契约的唯一来源 |
| 模型 SDK | `anthropic`、`openai` 官方 SDK | MIT / Apache-2.0 | 以锁文件为准 | 只在对应适配器里用 |

付费升级路径（均未测，无密钥）：TTS 用火山豆包或 DashScope CosyVoice-v3（大陆）、Azure（海外，Pipecat 已内置 CJK 词边界）；ASR 用火山流式或自托管 FunASR；OCR 用 Mathpix `v3/text`；模型见 §6。

### 明确不用

| 组件 | 原因 |
|---|---|
| LiteLLM | 核心 MIT，但 2026 年 3 月 PyPI 包被投毒（1.82.7、1.82.8），另有报道 1.107.0 再次中招 [第二起未核对官方公告]；它也不支持 claude-cli。我们只需要三个适配器，约 250 行 |
| GSAP、tldraw、Remotion、GeoGebra | 非开源许可或商用受限 |
| PyMuPDF、ChatTTS、pedigreejs、Asymptote、Open Babel、FormalGeo 代码 | GPL / AGPL |
| TEN framework | 附加条款禁止在终端设备上托管 |
| MinerU、marker/surya | 许可带附加条件；输出只到块级 |
| LiveKit Agents | 需要独立媒体服务器，本地中文要自写插件；留作生产备选 |

### 自写及理由

| 模块 | 规模 | 为什么不复用 |
|---|---|---|
| 板演脚本解析器与编译器 | 约 1200 行 Python | 没有现成 DSL 同时满足「无坐标、按名引用、提示点绑定讲稿」 |
| 几何算子层、模板、相机打分、中文朗读器 | 约 1800 行 Python | Penrose 不精确、AlphaGeometry/Newclid 只做 2D 证明；没有任何内核带中文读法 |
| 板面运行时（时钟、版面、渲染、fig3d、虚实线） | 约 2500 行 TS | 现有引擎要么是创作期工具（motion-canvas、manim-web），要么是编辑器（Excalidraw）；没有可用的许可宽松的多面体虚线库 |
| 锚点索引与引文解析 | 约 500 行 Python | 高亮库解决的是用户选区，不是程序化标注 |
| ModelPort、备课流水线、临场回答 | 约 900 行 Python | 见上 |
| sherpa-onnx 的 Pipecat STT 服务 | 约 120 行 | Pipecat 自带的 FunASR 服务会拉 torch（约 2 GB） |

## 3 仓库与进程

```
live-tutor/
  package.json  pnpm-workspace.yaml  .npmrc(registry=npmmirror)
  pyproject.toml            # uv workspace：kernel、board-script、contracts、tutor
  .python-version           # 3.12
  config/models.toml  config/dev.env
  docs/MVP-ARCH.md
  fixtures/problems/*.md
  fixtures/golden/          # p01.bs p01.kernel.json p01.lesson.json d1.png d1.index.json audio/
  packages/
    contracts/              # pydantic 模型 → schema/*.json → ts/index.ts（生成，勿手改）
    board-script/           # Python：parse、compile、lint、bake
    board-runtime/          # TS，无 React：clock、layout、render/*、fig3d、material
  services/
    kernel/                 # Python：ops、templates、camera、reader_zh；可选 HTTP
    tutor/tutor/            # api/ modelport/ prep/ live/ voice/ tts/  + app.py
    ingest/                 # 独立 uv 项目与 venv：render、ocr、index、resolve
  apps/web/                 # Vite + React；src/voice/ 归 WP5，其余归 WP3
  scripts/                  # bootstrap.sh fetch-models.sh gen-contracts.sh
  data/  models/            # 不入库：materials/ lessons/ sessions/ cache/；sherpa 模型
```

| 进程 | 端口 | 启动 | 说明 |
|---|---|---|---|
| web | 5273 | `vite` | `/api` 代理到 7860 |
| tutor | 7860 | `uv run uvicorn tutor.app:app` | REST、WebRTC 信令、Pipecat 管线、备课任务；进程内 import `kernel` 与 `boardscript` |
| ingest | 7862 | `uv run --project services/ingest uvicorn ingest.app:app` | OCR 吃 CPU，模型要常驻，所以单独进程 |
| kernel（可选） | 7861 | `uv run kernel-serve` | 仅调试用；正常由 tutor 进程内调用 |

本机已占用 3000、5000、7000、8765、8788、8789、11434（Ollama，在跑但没有拉任何模型），以上端口已避开。

**一条命令：** `pnpm bootstrap`（装依赖、生成契约、取模型），然后 `pnpm dev`（`concurrently@10` 同时起 web、tutor、ingest）。不要叫 `pnpm setup`，那是 pnpm 的内置命令。

**本机注意：**
- `~/Desktop/Projects` 下的 `.venv` 会被系统加隐藏标记，Python 3.13+ 会忽略其中的 `.pth`，可编辑安装失效。统一用 Python 3.12，并把虚拟环境放到 `~/.venvs/live-tutor-{main,ingest}`（`UV_PROJECT_ENVIRONMENT`）。
- PyPI 用阿里云源走 uv；大文件卡住时换清华源或用 curl 分段。
- 调研时下载的 SenseVoice、流式 zipformer、Kokoro 模型（约 1 GB）在临时目录 `/private/tmp/claude-501/-Users-gordonyoung-Desktop-Projects/421de46a-3466-4bf0-866a-4f1aec43e085/scratchpad/voice-test/models`，可能被清理。`fetch-models.sh` 先从那里拷贝，没有再从 sherpa-onnx 的 GitHub Releases 下载。
- 磁盘现有约 142 GB 可用（`df` 实测），不是 45 GB。

## 4 板演脚本与显示列表

### 4.1 脚本（`.bs`）

行式纯文本，一行一条，`#` 起注释。分两层：

**模型层**（只有备课的「建模」调用能写）：

```
fig <名> solid3d
  solid <模板> <参数…>             # pyramid / prism / cube / cuboid
  param a > 0                      # 字母量
  let <点> = mid(X,Y) | foot(X, YZ) | foot(X, plane(A,B,C)) | meet(XY, ZW) | divide(X,Y, 1/3)
  seg XY …                         # 声明辅助线
  ask <名> = len(X,Y) | ang(X,Y,Z) | dihedral(B, PC, D) | line_plane(XY, plane(…))
             | line_line(XY,ZW) | dist(X, plane(…)) | volume(body) | area(face(…)) | cos|sin|tan(<名>)
  prove <名> = perp(…) | parallel(…) | coplanar(…) | eq(<式>, <式>)
  check <名> == <式>               # 模型自报答案，内核比对
```

- 底面写法：`square(A,B,C,D; side=2)`、`rect(A,B,C,D; AB=2, AD=1)`、`rtri(A,B,C; right=A, AB=2, AC=2)`、`regtri(A,B,C; side=2)`。顶点规则：`over=A height=2`（过 A 的垂线上）或 `over=center`。
- 点名是一个大写字母加可选数字（`A1`）；两个点名连写是线段（`PC`、`A1M`）。
- **没有坐标字面量。** 模板里的数必须出现在题目原文里。模板表达不了的题，输出一行 `!unsupported <原因>`，课程降级为不带图的讲解并记入 `warnings`。

**呈现层**（备课的「讲稿」调用和临场回答都能写，不能新增实体或事实）：

```
stanza <id> <标题>
> 讲稿，可含 @n 提示点与槽位
@n <动词> <对象…> [键=值…] [:= 文本或 LaTeX]
```

| 动词 | 作用 | 例 |
|---|---|---|
| `jot <角色>` | 写一行字，`$…$` 内是公式；角色取 headline / derive / remark / conclusion | `@1 jot derive := $\angle BED$ 是平面角` |
| `eq` | 写一条独立公式 | `@1 eq := \cos\angle BED={=F.cosphi}` |
| `show` | 让图中实体出现 | `@2 show F.BE F.E` |
| `pulse` | 闪动强调图中实体 | `@1 pulse F.PC` |
| `mark` | 图上的关系标记，或材料上的标注 | `@1 mark F.rt(B,E,P)`；`@1 mark D1.q1.L2 ~"PA=2" ring` |
| `meas` | 在图上显示度量值 | `@1 meas F.BE F.DE = {=F.be}` |
| `view` | 转动图，或把材料滚到某处 | `@1 view F spin=20`；`@0 view D1 focus=q1` |

- **提示点**：`@n` 写在讲稿里要触发动作的那个字前面，动作行以同一个 `@n` 开头；`@0` 指句首。模型不数字数。
- **槽位**：`{=F.phi}` 取内核事实的精确值，`{=F.phi:deg}` 取角度制；板书里渲染成 LaTeX，讲稿里换成中文读法（「一百二十度」「负二分之一」）。`{?F.c2}` 把一条已证断言念出来（「DE 垂直于 PC」）；断言没证成则整句编译失败。
- **引用**：图内 `F.P`、`F.PC`、`F.face(P,A,C)`、`F.ang(B,E,D)`、`F.rt(B,E,P)`（直角在中间那个点）、`F.body`；材料 `D1.q1.L2 ~"引文"`。
- 材料标注样式：rule（划线）、ring（圈）、frame（框）、shade（涂色）、bar（侧边条）。

**编译器强制的规则**（违反即报错，带行号，交给模型修）：

1. 引用的实体、事实、锚点必须存在且类型相符。
2. 讲稿与 `jot` 里的阿拉伯数字，要么是槽位，要么原样出现在题目原文里。`eq` 里的字面数字 v0.1 放行。中文数词 v0.1 不查。（v0.2 评审后两条都收紧了：`eq` 里槽位之外的数也查，汉字数词对不上题目和内核的值时给警告，见 `docs/V02-ARCH.md` §2.4。）
3. `mark F.rt(…)`、平行等关系标记先让内核确认成立。
4. 材料引文在该行内**精确匹配**（去空格、统一全半角后）。匹配不上就退到整行侧边条并标 `coarse`，绝不对字母和数字做模糊匹配。
5. `$…$` 内不允许中文（MathJax 的中文回退未验证）。
6. 每个 `ask` 至少被引用一次；`check` 不一致时修一次，仍不一致以内核值为准并记 `warnings`。

### 4.2 显示列表（`lesson.json`）

编译器的输出，也是客户端唯一读的东西。结构由 `packages/contracts` 定义：

```
Lesson   { v, id, title, column_w:560, warnings[], materials{}, figs{}, stanzas[] }
Fig      { kind:"solid3d", convex, pts{名:[x,y,z]}, faces[[点名…]]（外法向朝外；立体的棱由面表推出）, segs{辅助线名:[点,点]}, camera{yaw,pitch} }
Stanza   { id, title, utts[] }
Utt      { id, say, audio, dur, timing:"tts"|"interp", times[[c0,c1,t0,t1]…], ops[] }
Op       { id, at（say 中的字符偏移）, t, dur（毫秒，相对本句起点）, k, …按 k 而定 }
```

| `k` | 字段 |
|---|---|
| `text` | `role`、`runs[{t:"text"\|"math", s}]` |
| `math` | `tex` |
| `fig.show` / `fig.pulse` | `fig`、`ents[]` |
| `fig.mark` | `fig`、`rel`（right / arc / parallel / equal）、`pts[]` |
| `fig.meas` | `fig`、`ents[]`、`tex` |
| `fig.view` | `fig`、`yaw?`、`pitch?`、`spin?` |
| `mat.mark` | `mat`、`page`、`style`、`quads[[8 个数，页面归一化 0–1]]`、`src`、`coarse` |
| `mat.view` | `mat`、`page`、`quad` |

客户端不做任何数学：三维坐标、面表、默认相机（内核在几组候选视角里按「投影后点线不重叠」打分选出）都来自内核。客户端只做正交投影和虚实线判断。

**虚实线规则（凸多面体）**：面的外法向背对视线即为正面。立体的棱，只要相邻的面有一个是正面就画实线；辅助线段两端都落在同一个正面上画实线，其余画虚线。约 80 行 TS，拖动旋转时每帧重算。非凸体与曲面体留到 v0.2。

### 4.3 揭示如何由 TTS 时间戳调度

1. **编译**：槽位展开、朗读器规范化后得到 `say`；去掉 `@n`，记下它在 `say` 里的字符偏移 `at`。
2. **配音**：`TtsPort.synthesize(say)` 返回音频和词表 `[(词, t0, t1)]`。
3. **对齐**（`bake`）：按顺序把每个词定位到 `say` 的字符区间，得到 `times`。`t` 取第一个字符区间盖过 `at` 的词的 `t0`。`dur` 取到本句下一个提示点的间隔，按类型夹在上下限内（text 每个写出来的字形 60–120 毫秒，fig.show 400–900，mark 300–800）；板书行（text、math）最晚在句末后 350 毫秒写完。
4. **无时间戳时**：按字符数在句内线性插值（标点加权），`timing` 记为 `interp`。
5. **播放**：可听时钟 = `AudioContext.currentTime − 起播时刻 − outputLatency`。每帧对当前句的每个 op 算 `progress = clamp((now − t)/dur, 0, 1)` 并调用 `render(op, progress)`；之前的句子一律为 1。暂停、打断、拖动进度、重播都只是改时钟。
6. **临场回答**走同一条路：服务端整句合成后把 `Utt`（含音频地址、`times`、已烘焙的 `ops`）整个发来。

### 4.4 完整示例一：四棱锥二面角（p01）

```
lesson p01 四棱锥二面角
use D1

fig F solid3d
  solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=2
  let O = meet(AC, BD)
  let E = foot(B, PC)
  seg AC BD BE DE
  ask phi    = dihedral(B, PC, D)
  ask cosphi = cos(phi)
  ask be     = len(B,E)
  ask bd     = len(B,D)
  prove c1 = perp(BD, plane(P,A,C))
  prove c2 = perp(DE, PC)
  check phi == 2*pi/3

stanza b2 第一问
> @1先把四棱锥画出来。第一问要证 BD 垂直于平面 PAC。
@1 show F.body
> @1连接 AC 和 BD，正方形的对角线互相垂直，所以 BD 垂直于 AC。
@1 show F.AC F.BD F.O
@1 mark F.rt(B,O,C)
> @1又因为 PA 垂直于底面，所以 PA 垂直于 BD。
@1 pulse F.PA
> BD 垂直于平面 PAC 内两条相交的直线，@1所以{?F.c1}。
@1 jot derive := $BD\perp AC$，$BD\perp PA$，$AC\cap PA=A$ $\Rightarrow$ $BD\perp$ 平面 $PAC$
@1 pulse F.face(P,A,C)

stanza b3 第二问：作出平面角
> 第二问求二面角 B-PC-D。@1棱是 PC，@2过 B 作 PC 的垂线，垂足记为 E，@3再连接 DE。
@1 pulse F.PC
@2 show F.BE F.E
@2 mark F.rt(B,E,P)
@3 show F.DE
> 由对称性，{?F.c2}，@1所以角 BED 就是这个二面角的平面角。
@1 mark F.ang(B,E,D)
@1 jot derive := $\angle BED$ 是二面角 $B\text{-}PC\text{-}D$ 的平面角

stanza b4 计算
> 在三角形 BED 里，@1BE 和 DE 都等于{=F.be}，@2BD 等于{=F.bd}。
@1 meas F.BE F.DE = {=F.be}
@2 meas F.BD = {=F.bd}
> @1用余弦定理，角 BED 的余弦等于{=F.cosphi}。
@1 eq := \cos\angle BED=\dfrac{BE^2+DE^2-BD^2}{2\cdot BE\cdot DE}={=F.cosphi}
> @1所以二面角 B-PC-D 的大小是{=F.phi:deg}。
@1 jot conclusion := 二面角 $B\text{-}PC\text{-}D$ 的大小为 ${=F.phi:deg}$
@1 view F spin=20
```

`b1`（审题，在材料上标注）见 §4.5。内核应得（已手算并用数值复核）：E = (4/3, 4/3, 2/3)，BE = DE = 2√6/3，BD = 2√2，cos = −1/2，φ = 120°。

`b3` 第一句编译后（时间为示意值，坐标保留四位）：

```json
{"figs":{"F":{"kind":"solid3d","convex":true,
  "pts":{"A":[0,0,0],"B":[2,0,0],"C":[2,2,0],"D":[0,2,0],"P":[0,0,2],"O":[1,1,0],"E":[1.3333,1.3333,0.6667]},
  "faces":[["A","D","C","B"],["P","A","B"],["P","B","C"],["P","C","D"],["P","D","A"]],
  "segs":{"AC":["A","C"],"BD":["B","D"],"BE":["B","E"],"DE":["D","E"]},
  "camera":{"yaw":-28,"pitch":18}}},
 "stanzas":[{"id":"b3","title":"第二问：作出平面角","utts":[
  {"id":"b3.u1","say":"第二问求二面角 B-PC-D。棱是 PC，过 B 作 PC 的垂线，垂足记为 E，再连接 DE。",
   "audio":"audio/b3.u1.mp3","dur":8420,"timing":"tts",
   "times":[[0,3,0,520],[3,4,520,700],[4,7,700,1280]],
   "ops":[
    {"id":"b3.u1.1","at":15,"t":2610,"dur":600,"k":"fig.pulse","fig":"F","ents":["PC"]},
    {"id":"b3.u1.2","at":21,"t":3540,"dur":900,"k":"fig.show","fig":"F","ents":["BE","E"]},
    {"id":"b3.u1.3","at":21,"t":3540,"dur":400,"k":"fig.mark","fig":"F","rel":"right","pts":["B","E","P"]},
    {"id":"b3.u1.4","at":41,"t":6730,"dur":700,"k":"fig.show","fig":"F","ents":["DE"]}]}]}]}
```

### 4.5 完整示例二：在上传的照片上标注

学生拍了 p01 的题面。ingest 给模型的锚点摘要（纯文字，没有坐标）：

```
材料 D1（照片，1 页）
[D1.q1.L1] 如图，在四棱锥P-ABCD中，底面ABCD是边长为2的正方形，   0.97
[D1.q1.L2] PA⊥底面ABCD，PA=2。                                    0.95
[D1.q1.L3] (1)求证：BD⊥平面PAC；                                   0.96
[D1.q1.L4] (2)求二面角B-PC-D的大小。                               0.96
[D1.q1.fig1] 题图
```

讲稿：

```
stanza b1 审题
> 先看题目。@1底面是边长为 2 的正方形，@2PA 垂直于底面，而且 PA 等于 2。
@0 view D1 focus=q1
@1 mark D1.q1.L1 ~"边长为2的正方形" rule
@2 mark D1.q1.L2 ~"PA⊥底面ABCD" ring
@2 mark D1.q1.L2 ~"PA=2" shade
> @1第二问要求的是这个二面角的大小。
@1 mark D1.q1.L4 ~"二面角B-PC-D" rule
```

第一条 `mark` 的解析：引文在 L1 的字符区间是 [22, 30)，取这 8 个字符框的并，得到一个四边形（数值为示意）：

```json
{"id":"b1.u1.2","at":5,"t":1180,"dur":700,"k":"mat.mark","mat":"D1","page":0,"style":"rule",
 "quads":[[0.412,0.118,0.655,0.118,0.655,0.171,0.412,0.171]],"src":"q1.L1[22:30]","coarse":false}
```

客户端在页面 PNG 上叠一层同坐标系的 SVG，用 rough.js 生成笔画，`stroke-dashoffset` 随 `progress` 推进。念到「底面是」的那一刻开始划线。

锚点索引（`index.json`）：`{material, sha256, pages[{n,w,h,img}], blocks[{id,page,kind,quad,lines[{id,text,conf,quad,chars[{c,q,conf}]}]}]}`，坐标一律页面归一化。

## 5 会话协议与打断

### REST（tutor，7860）

| 接口 | 作用 |
|---|---|
| `POST /api/materials`（multipart） | 转给 ingest，返回 `{material_id}`；`GET /api/materials/{id}` 取索引与页面图 |
| `POST /api/lessons` `{material_id? , text?}` | 开始备课，返回 `{lesson_id}` |
| `GET /api/lessons/{id}`、`…/events`（SSE） | 状态 `ocr → model → script → tts → ready \| failed`；就绪后带 `lesson.json` |
| `GET /api/lessons/{id}/audio/{utt}.mp3` | 预制音频 |
| `POST /api/offer` | SmallWebRTC 信令，请求体带 `lesson_id` |
| `GET /api/sessions/{sid}/audio/{utt}.mp3` | 临场回答的音频 |

### 实时消息

走 Pipecat 的 RTVI 数据通道（`server-message` / `client-message`，具体 API 名以 1.18 源码为准，WP5 首日核对）。负载统一为 `{t, …}`：

| 方向 | `t` | 内容 |
|---|---|---|
| 上行 | `greet` | `lesson_id`、客户端能力（回声消除是否开启、音频路由） |
| 上行 | `pos` | 当前 `stanza`、`utt`、可听毫秒、状态（playing / paused / answering）；变化时发，另每秒一次 |
| 上行 | `barge.onset` | 页面 VAD 检出人声，附 `utt`、毫秒 |
| 上行 | `halt` | 提交打断：`by` 取 vad / button，附 `utt`、毫秒 |
| 上行 | `typed` | 文字提问 |
| 上行 | `resume` | 学生要求继续 |
| 下行 | `ready` | 会话号、所用 ASR/TTS/模型名 |
| 下行 | `asr.partial` / `asr.final` | 识别文本（字幕用） |
| 下行 | `ruling` | `commit`（确认是提问，附文本）或 `resume`（噪声或回声，附原因） |
| 下行 | `live.utt` | 一句临场回答：完整的 `Utt`（音频地址、`times`、`ops`） |
| 下行 | `turn.end` | 回答结束，附建议的续播位置；提问时没有打断任何一句（讲完以后、两句之间）则 `resume` 为 null，客户端不重播 |
| 下行 | `error` | 错误码与说明 |

### 打断流程

```
0 ms        页面 VAD 检出人声 → 播放器音量降到 20%，发 barge.onset
≥300 ms     人声仍在 → 播放器暂停并记住位置，界面显示「在听」
            （VAD 判为误触发 → 恢复音量，什么都没发生）
回合结束     服务端 Silero + smart-turn 判定 → SenseVoice 出终稿
            ├ 空、不足两个字、或与正在播的讲稿相似度 ≥ 0.6（回声）→ ruling.resume → 从暂停处续播
            └ 否则 → ruling.commit → 客户端立刻播一句本地缓存的垫话（「嗯，我看一下」）
回答        服务端逐句产出 live.utt → 同一个播放器播放并执行板书
            期间再次打断 → halt → 服务端取消任务，客户端丢弃未播的句子
结束        turn.end → 停 600 ms，从被打断那句的句首重播（resume 为 null 时留在原处）；临场加的闪动与标记清除
手动        空格或按钮 = 立即暂停 + halt{by:"button"}。这条路不依赖回声消除，任何时候可用
```

音频路由有两档，由 WP5 的外放实测决定默认值：
- `local`（默认）：浏览器自己播放，同步最准。
- `rtc`（兜底）：服务端把同一段音频经 WebRTC 下行，回声消除一定有参考信号；板书按 `utt.start` 到达时刻加一个标定偏移调度。

## 6 ModelPort 与提示词

```python
class ModelRequest(BaseModel):
    role: Literal["model", "script", "repair", "live"]
    system: str
    messages: list[Msg]            # v0.1 只有文本
    max_tokens: int = 4096
    effort: Literal["low", "medium", "high"] | None = None
    timeout_s: float = 300

class ModelPort(Protocol):
    name: str
    async def complete(self, req: ModelRequest) -> str: ...
    def stream(self, req: ModelRequest) -> AsyncIterator[str]: ...   # 文本增量
```

| 适配器 | 实现 | 用途 |
|---|---|---|
| `claude-cli` | 子进程 `claude -p --model … --output-format stream-json --include-partial-messages --system-prompt … --tools "" --no-session-persistence`，题目走 stdin，在空目录里运行 | 今天唯一可用；备课够用，临场偏慢。这些参数在 2.1.312 的 `--help` 里存在，行为 [未验证] |
| `anthropic` | 官方 SDK，`ANTHROPIC_API_KEY`；`claude-opus-5-5`（备课）、`claude-haiku-5-5`（临场） | 有密钥后切换。实现前先读 claude-api 技能；注意不支持 prefill 和强制 tool_choice |
| `openai-compat` | 官方 `openai` SDK + `base_url` | Ollama、DashScope Qwen、DeepSeek、豆包；大陆栈走这条 |

路由写在 `config/models.toml`，按 `role` 选适配器与模型。默认：`model`、`script`、`repair` 用 claude-cli + opus-5-5，`live` 用 claude-cli + haiku-5-5。结果按 `sha256(模型 + 提示词版本 + 输入)` 缓存到 `data/cache/`。测试用 `FakeModel`（返回 golden 脚本）。

Anthropic 不向中国大陆提供服务；claude-cli 只是开发期工具，面向大陆的产品路径是 `openai-compat`。

### 备课（离线，两次调用加修复）

1. **建模**（role=model，effort high）。输入：题目原文、模板与构造子速查表、一个例子。输出：只有 `fig` 块。编译 → 内核求值。报错则把带行号的诊断发回去修，最多两次。
2. **讲稿**（role=script）。输入：题目原文、锚点摘要、内核事实表（`F.phi = 2π/3（120°）`、`F.c1 已证：BD⊥平面PAC`）、实体清单、动词速查表、一个例子。输出：全部 `stanza`。编译与规则检查，同样最多修两次。
3. **配音**：逐句 `TtsPort`，并发 4；对齐、烘焙，写出课程包 `data/lessons/<id>/{lesson.json, script.bs, audio/}`。

提示词放在 `services/tutor/tutor/prep/prompts/*.md`，带版本号。系统提示的固定结构：角色 → 输出格式（只许输出脚本）→ 速查表 → 硬规则（§4.1 的六条）→ 例子。

### 临场回答（role=live）

- 输入：题目原文、事实表与实体清单、当前 `stanza` 的脚本与播放位置、最近三轮对话、学生的话。
- 输出：1–3 句呈现层脚本，只许用 `pulse`、`mark`、`show`、`jot`，不许出现事实表之外的数。
- 流式处理：每凑齐一句（下一行 `>` 出现或输出结束）就编译、合成、下发。编译失败的句子去掉动作行只保留讲稿；讲稿里有非法数字则整句丢弃，改说「这个我需要再算一下」。
- 例：学生问「为什么角 BED 就是平面角」→
  ```
  > 因为@1BE 和@2DE 分别在两个半平面里，而且都垂直于棱 PC，这正是二面角平面角的定义。
  @1 pulse F.BE
  @2 pulse F.DE
  ```
- 延迟预期（claude-cli）：垫话 0.3 秒内，首句 4–10 秒 [估计，未实测]。换成 API 或本地 Ollama 后同一套代码。

## 7 工作包

**第 0 波（负责人，先做，半天）— WP0 契约与样例。** 产出 `packages/contracts`（pydantic 模型、生成的 JSON Schema 与 TS 类型）和 `fixtures/golden/`（本文的 `p01.bs`、手写的 `p01.kernel.json` 与 `p01.lesson.json`、一张题面图 `d1.png` 及其 `d1.index.json`、用 edge-tts 合成的音频）。各包先对着样例开发，互不等待。验收：`pnpm gen:contracts && uv run pytest packages/contracts -q`。

**第 1 波（六个包并行）：**

| 包 | 输入 → 输出 | 独占目录 | 验收命令与标准 |
|---|---|---|---|
| **WP1 内核** | `Scene`（解析后的模型层）→ `KernelResult`（坐标、面表、相机、事实的 exact / latex / spoken / float、断言三值结论） | `services/kernel/**` | `uv run --package kernel pytest services/kernel -q`：p01 得 φ = 2π/3、cos = −1/2、BE = 2√6/3；p02 得 sin = √6/3；带参数 `a` 的例子保持精确；朗读器把 −1/2 读成「负二分之一」；单题 < 1 秒；每个算子有超时 |
| **WP2 脚本编译器** | `.bs` + `KernelPort` + `AnchorIndex` → `Lesson`（未烘焙）；`bake(lesson, 词表)` → `Lesson` | `packages/board-script/**` | `uv run --package boardscript pytest packages/board-script -q`：`p01.bs` 编译结果与 golden 结构一致，§4.4 的 `at` 为 15、21、41；六条规则各有一个反例报出带行号的错误；引文匹配不上时退为 `coarse` |
| **WP3 板面运行时与页面** | `lesson.json` + 音频 → 浏览器里同步播放；暴露 `Player.load / play / pause / seek / appendUtt` | `packages/board-runtime/**`、`apps/web/**`（除 `src/voice/`） | `pnpm --filter @lt/board-runtime test`（时钟、版面、虚实线的纯函数单测：p01 默认视角下 PA、AB、AD… 的虚实与手工标注一致）；`pnpm --filter web test:e2e`（Playwright 用假时钟在 5 个时刻截图比对）；手工：`/?lesson=golden-p01` 能播、能拖动旋转、能暂停续播 |
| **WP4 材料入库** | 图片或 PDF → `AnchorIndex` + 页面 PNG + 文字摘要；`resolve(行号, 引文)` → 四边形 | `services/ingest/**` | `cd services/ingest && uv run pytest -q`：`d1.png` 的索引里有一行精确含 `PA⊥底面ABCD`；`resolve` 返回的四边形裁出来重新 OCR 得到同一串字；PDF 走栅格化；一页 < 8 秒 |
| **WP5 语音与会话** | 麦克风 → `asr.*`、`ruling`；`TtsPort`（edge 实现）；页面侧 `VoiceClient`（连接、VAD、压低与暂停、收发消息） | `services/tutor/tutor/{voice,tts}/**`、`apps/web/src/voice/**` | `uv run --package tutor pytest services/tutor/tests/voice -q`：喂入 WAV 得到正确终稿；回声文本被判 `resume`；edge 词表单调且覆盖 ≥ 95% 字符。手工 `/aec-test`：外放讲稿 60 秒记录误触发次数，再插话 10 次记录命中数，结果写入 `docs/AEC-RESULT.md` 并据此定默认路由 |
| **WP6 备课与临场编排** | 题目 → 课程包；学生的话 → `live.utt` 流；REST 接口；ModelPort 三个适配器 | `services/tutor/tutor/{modelport,prep,live,api}/**`、`app.py`、`config/` | `uv run --package tutor pytest services/tutor/tests/prep -q`（FakeModel 走通全流程、修复循环会收敛或在两次后报错）；`uv run tutor-prep fixtures/problems/p01_pyramid_dihedral.md --adapter claude-cli` 产出 `ready` 的课程包且 `F.phi` 为 120° |

接口约定：WP6 通过 `tts.synthesize()` 用 WP5 的 TTS，通过 `voice.create_session(brain)` 挂载管线；WP3 只通过 `VoiceClient` 的事件与 WP5 交互；跨包只 import `contracts`。

**第 2 波：** WP7 端到端联调与演示脚本（p01、p02 全流程，记录各阶段耗时）→ WP8 2D 图与函数 → WP9 化学 → WP10 生物 → WP11 整页版面与公式、离线 TTS。

## 8 风险与推迟项

### 风险

| 风险 | 对策 |
|---|---|
| **外放时的回声消除**（Sia 正是败在这里）。Chrome 是否把页面本地播放的声音纳入回声参考 [未验证]，Safari 同样 | WP5 第一周实测；不行就切 `rtc` 路由；空格打断始终可用 |
| 整条链路没有端到端跑过；Pipecat 的 RTVI 消息 API 是按文档写的 | WP5 首日先做最小回环 |
| edge-tts 是非官方接口，可能限流，首包 2–3 秒 | 只用于开发；备课时合成并缓存；`TtsPort` 可换 |
| claude-cli 临场回答慢 | 垫话；回答限 3 句；可选本地 Ollama（需另拉模型，质量未评估） |
| 模板覆盖不了的立体图形（如只给 PA=PB=PC） | `!unsupported` 降级为无图讲解；v0.2 加约束求解 |
| 题设只在题图里、OCR 读错数字 | v0.1 不读图，按识别文本讲；界面显示识别出的题目供学生核对 |
| SymPy 化简在多参数嵌套根式上可能卡住 | 每算子超时，退到数值随机实例验证，结果缓存 |
| 中文公式行内排版、长板面 SVG 性能 | `$…$` 内禁中文；写完的列冻结；必要时换 Canvas |
| SenseVoice 模型许可需署名，商用条款待通读；ASR 只测过合成语音 | 上线前复核；生产换火山或 FunASR |

### 明确推迟（长期设计里有，MVP 不做）

- 三条车道里的「预演」车道与两路模型对冲（D1）；可信等级与事实账本（D5）。
- 题设出处核对与「题目理解卡」（D6、I2）；定理前提依赖检查（I5）；口播审查（I8）；模态标记与错值槽；`gauge` / `tmp` / `whatif`。
- 服务端排版与哈希自检（D11）；WebSocket + Opus 自有传输与分支预推（D10）；原生音频引擎与桌面壳（D9、D12）。
- 三级可撤销打断简化为「压低 → 暂停 → 裁决」；麦克风按 VAD 开门的隐私门控（D8）；断线续传。
- 手写作答批改（§6.5）、题图配准（§6.4）、公式内部符号级锚点、课中提问与分支。
- 合规闸 G0、双栈评测、成本计量、离线评测集（v0.1 只有 5 道样题的冒烟测试）。

## 9 修订：v0.1 暂不配置模型（2026-12-07，优先于上文）

用户决定：**大模型先不配置**，也不下载、不配置任何本地 AI 模型（ASR、TTS 模型权重）。v0.1 照样要端到端可演示，因此做以下调整。

### 9.1 模型层
- `ModelPort` 只定义接口（§6 的 `ModelRequest` / `ModelPort` 照旧），**只实现 `ReplayModel` 与测试用 `FakeModel`**。`claude-cli`、`anthropic`、`openai-compat` 三个适配器不写，`config/models.toml` 里留注释占位。
- 课程脚本由人手写（实现组负责写好），放在 `fixtures/scripts/p01.bs`、`p02.bs`。`ReplayModel` 按题目匹配（fixture id，或题目文本规范化后与 fixture 原文的字符相似度 ≥ 0.8）返回对应脚本；**仍然走完整的编译 → 内核 → 配音 → 烘焙流水线**，所以接上真模型时只换适配器。
- 上传的题若匹配不到脚本：照常入库、显示原题和锚点，课程状态为 `failed`，`reason = "model_not_configured"`，前端给出明确提示，不崩。

### 9.2 临场回答：预制问答分支
没有模型时，打断后的回答来自脚本里手写的**问答分支**，在备课时一起编译、配音：

```
qa q1 为什么角BED是平面角 | 平面角 | 为什么是BED | BED
> 因为@1BE 和@2DE 分别在两个半平面里，而且都垂直于棱 PC，这正是二面角平面角的定义。
@1 pulse F.BE
@2 pulse F.DE
```

- `qa <id> <触发短语1> | <触发短语2> …`，下面是 1–3 句呈现层脚本，规则同 `stanza`（只许 pulse / mark / show / jot / meas，不许新增实体）。
- 匹配（2026-12-07 按评审缺陷 1 改过，细则见 `docs/handoff/WP6.md` §6）：问题和触发短语各自读成「点到的名字」（点名串如 `BD`、`A1M`、`B-PC-D`，以及第几问）和其余文字的字符二元组；名字对不上（`BD` 对 `BE`、`AM⊥BB1` 对 `AM⊥BC`、第二问对第一问）就不算命中，对得上再看二元组的 Jaccard；取最高分，≥ 0.57 命中。v0.2 评审后在这一步后面加了两步（只点了第几问的问题；按每课词表算的覆盖度），数字和汉字数词、化学式和中文名也折成同一个东西，规则写在 `services/tutor/tutor/live/brain.py` 的文档串里，概要和实测见 `docs/handoff/FIX2.md` §3。未命中走 `qa _fallback`（每课必有一条，比如「这个问题需要接入大模型后我才能现场回答。我们先接着往下讲。」）。
- 每个 p01/p02 脚本至少 4 条问答分支 + `_fallback`。
- `Lesson` 增加 `qas: [{id, triggers[], utts[]}]`，`Utt` 结构不变。

### 9.3 语音
- **不用 Pipecat**（它的价值在服务端 VAD/轮次/ASR，均需模型；推迟到配置模型后）。会话走 FastAPI **WebSocket** `/ws/session`，消息即 §5 的 `{t,…}` 表（去掉 `asr.partial`；`ruling` 仍由服务端给）。
- **ASR**：`AsrPort` 接口；v0.1 默认实现是**浏览器 Web Speech API**（Chrome `webkitSpeechRecognition`，`lang=zh-CN`，interim 结果做字幕），识别终稿以 `ask {text, via:"speech"}` 上行。浏览器不支持时只保留文字输入框。sherpa-onnx/SenseVoice 实现只留接口占位，不下载模型。
- **VAD**：页面内 `@ricky0123/vad-web`（随 npm 包附带的 Silero，不单独下载、不另行配置）做「压低 → 暂停」；若其资源加载失败，退化为基于 RMS 能量的简单门限。空格/按钮打断始终可用。
- **回声判定**：服务端收到 `ask` 时，与当前正在播的 `utt.say` 做字符相似度，≥ 0.6 判回声 → `ruling.resume`。
- **TTS**：edge-tts（联网服务，无需本地模型）不变；全部讲稿、问答分支、垫话、fallback 在备课时合成并缓存。edge-tts 不可用时，降级为无声 + 按字数插值时间轴（`timing:"interp"`），播放器照常运行（这也是离线测试路径）。

### 9.4 验收改动
- WP5：`uv run --package tutor pytest services/tutor/tests/voice -q`（WebSocket 会话回环：`greet` → `ask` → `ruling.commit` → `live.utt` → `turn.end`；回声文本判 `resume`；edge 词表单调且覆盖 ≥ 95% 字符，联网不可用时该测试 skip）。手工 `/aec-test` 照旧。
- WP6：`uv run tutor-prep fixtures/problems/p01_pyramid_dihedral.md` 用 `ReplayModel` 产出 `ready` 课程包，`F.phi` 为 120°，含 ≥ 4 条 qa；未知题目返回 `model_not_configured`。
- 课程演示：`/?lesson=p01`、`/?lesson=p02` 能播放、能语音或文字打断并听到匹配的分支回答，答完回到被打断句的句首。

## 10 WP0 落地补充（2026-12-07）

契约、脚手架和样例已落地，细节见 `docs/handoff/WP0.md`，其中对本文的补充：

- 模板写法：`solid prism base=rtri(A,B,C; right=A, AB=2, AC=2) top=A1,B1,C1 height=2`（直棱柱）；`cuboid`、`cube` 同样用 `base=… top=…`。`plane(…)`、`face(…)` 可写三个以上共面的点。
- 关系标记新增 `F.eq(AB,AC)`、`F.par(AB,CD)`；问答保留 id `_fallback`、`_filler`。
- 锚点 id 相对于材料（`q1.L1`），脚本里经别名引用（`D1.q1.L1`）。
- 相机与投影公式、无声时间轴的参考算法、朗读写法，以 `docs/handoff/WP0.md` §4、§6、§7 为准。§4.4 例子里的相机 −28 / 18 只是示意，样例用 −12 / 18。
- 样例放在 `fixtures/scripts/*.bs` 与 `fixtures/golden/`（比 §3 多了 `p0x.scene.json`、`d2.*`、`p02.*`；v0.1 不含音频文件）。

## 11 命名与名表检查（2026-12-07，评审缺陷 2 的修订）

本项目的协议名、文法关键字和接口名避开一张保留名表。v0.1 评审发现本文早先的 §4、§5 自己写回了几个重名，实现照着做了。现已全仓库改名，本文、各交接文档、契约、文法、样例与数据都以下表为准：

| 位置 | 现用名 |
|---|---|
| 脚本里的讲解段关键字；`Lesson` 的段列表；契约类；`pos` 与 `turn.end.resume` 的段字段 | `stanza`；`stanzas`；`Stanza`；`stanza`（段 id 仍写 `b1`…，句 id 仍是 `b1.u2`） |
| `jot` 的角色（`text` 动作的 `role`） | `headline` / `derive` / `remark` / `conclusion` |
| 页面侧「压低音量」事件、对应的阶段、可调参数 | `dip{volume}`、`dipped`、`dip` |
| 会话首帧；它缺失时的错误码 | `greet`；`no_greet` |
| 运行时与页面里跟着改的名字 | `seekStanza`、`STANZA_GAP`、`TrackEntry.stanza`、样式类 `.stanza` / `.stanzas` |

其余名字（`utt`、`ops`、`pos`、`halt`、`ruling`、`live.utt`、`turn.end`、材料标注样式 `rule / ring / frame / shade / bar` 等）未变。

**机械检查。** `scripts/check-names.py` 在 `pnpm test` 的第一步运行（`scripts/test-all.sh`），`packages/contracts/tests/test_name_guard.py` 是它的单测：

- 名表只存规范化名字的 SHA-256，不存原名。每行附「应该改用什么」，报错时直接给出。
- 检查范围：`apps/`、`packages/`、`services/`、`fixtures/`、`scripts/`、`config/`、`README.md`、本文和 `docs/handoff/`，含注释、字符串、JSON 键和样式类；不查 `node_modules`、锁文件、二进制文件和 `docs/GITHUB-SURVEY.md`。
- 比对方式：把每个标识符按下划线、连字符、驼峰和数字边界拆成词，任意连续 1–4 个词转小写后拼起来算哈希。所以 `fooBar`、`foo_bar`、`FOO-BAR` 算同一个名字，藏在 `currentFoo`、`foo_of` 里也会命中。
- 豁免：只给第三方库的成员名用，在那一行写 `names-ok: <理由>`（现有三处：SymPy 的两个成员，在 `services/kernel/kernel/reader_zh.py` 和 `func.py`；NumPy 的一个成员，在 `services/ingest/ingest/layout.py`。`check-names.py` 的输出末尾会报这个数）。自己起的名字不豁免，改名。
- 加名字：`echo <名字> | scripts/py python scripts/check-names.py --digest` 得到一行哈希，填上替代名后加进表里。不要把原名写进仓库，包括注释、文档和提交说明。

名表目前是设计阶段列出的重名、评审指出的重名和它们的规则变形，共 20 行；以后加名字也只交哈希。
