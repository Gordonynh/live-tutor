# 巧课利 Chalkwise

上传一道高考题，AI 老师出声讲解：左边是原题，讲到哪句就在哪句上划线、画圈；右边白板一笔一笔写推导，并按题型画图（可以旋转的立体几何图、函数图像、配平中的化学方程式、遗传系谱图、分子的球棍模型、平面几何图）。听不懂随时打断提问，答完从被打断那句的句首接着讲。板书和讲稿里的数字都由内核（SymPy、有理数精确计算）算出，不由模型直接写；模型写的式子要过编译器和核验层，核不过的到不了学生面前。不接任何模型也能跑六节手写的样例课。仓库名是 `live-tutor`。

*Chalkwise (repo `live-tutor`) is a voice tutor for Chinese gaokao (college entrance exam) problems. It explains a problem out loud while writing the derivation and drawing figures on a whiteboard, and the student can interrupt with a question at any time. Every number on the board comes from a symbolic kernel rather than from a language model. The UI and docs are in Chinese. It runs locally and works without any model configured, using six hand-written sample lessons.*

| | |
|---|---|
| ![四棱锥二面角：打断提问，回答时高亮图上的线](docs/demo/p01-4-answering.png) | ![函数图像：单调区间与极值点](docs/demo/p03-4-monotonic-intervals-and-extrema.png) |
| ![氧化还原配平：化合价与系数](docs/demo/p04-3-coefficients.png) | ![遗传系谱：棋盘格与患病概率](docs/demo/p05-6-done.png) |
| ![分子结构：问早了，回答把氨分子临时画出来](docs/demo/p06-3-answering-ammonia.png) | ![平面几何：垂足、中点、外接圆](docs/demo/v08-p10-light.png) |
| ![物理：带单位的演算与核验（暗色）](docs/demo/v08-p11-dark.png) | ![暗色主题：四棱锥](docs/demo/v08-p01-dark.png) |

截图来自 v0.8，之后板面改成了可平移缩放的画布、首页改成了聊天式，版式和图上略有不同。更多截图在 [`docs/demo/`](docs/demo/)。

## 主要功能

- **按题型画图的白板。** 精确档有六种图：立体几何（虚实线、辅助线、直角与角弧）、函数图像（单调区间、极值点、切线、导数正负表，带参数的图有滑块）、氧化还原方程式（化合价、逐个出现的系数、双线桥和单线桥）、遗传系谱（逐代画出、基因型、棋盘格）、分子结构（球棍模型、孤电子对、键角）、平面几何（垂足、中点、交点、圆与切点）。板面是一张可以拖动和缩放的画布，镜头跟着正在写的地方走。
- **数字只来自内核。** 内核按图的种类分模块，用 SymPy 和有理数精确计算；脚本里写的数如果不在题目里、也不是内核算出来的，编译不过。`calc` 演算块支持单位和量纲检查。
- **两档讲题。** 模板图能表达的题走精确档；表达不了的走通用档：模型先写演算块让内核求解，再用通用板书（公式、表格、数轴、示意图）写课。模型直接写的每条式子都由核验层（SymPy）核对，通过的打「已核验」，核不了的标「未核验」，核对失败的退回模型修，修不好的整段截掉。题目所求还会由第二次独立读题确认。
- **随时打断。** 按空格、点按钮、说话或打字提问。先用确定性的匹配器找课里手写的问答分支；配了回答模型时，对不上的问题由模型现场回答，回答同样逐句编译、核数。答完回到被打断那句的句首。讲题服务断线时退到页面本地的问答分支。
- **提问和等待作答。** 老师讲完一段可以提问，开放题说出来或打字（「三分之二」「二倍根号六」「x 大于一小于三」都认），选择题点选项。判分是确定性的，不用模型；期望答案只留在服务端，不下发给页面。
- **语音。** 默认用 edge-tts 配音，播放时板书跟着「可听时钟」走，每个动作落在念到的那个字上。可以接第三方语音合成（OpenAI 兼容、百炼 CosyVoice、豆包、MiniMax）；接了 OpenAI 兼容的合成时，现场回答边合成边播。识别默认用浏览器的 Web Speech，也可以接服务端识别（OpenAI 兼容，含流式）。
- **聊天式首页。** 发出一道题就多一个会话，课在后台备，备好了左栏提醒；会话和问答存在本机 SQLite。另有暗色主题、1 / 1.25 / 1.5 倍速、可选的生成插图（缺省关）。
- **题库（v0.9a、v0.9b）。** 一次拖进多份试卷（带文字层的 PDF、扫描件、照片组）或粘贴整卷文字，自动分栏、切题（大题、题号、分值、小问、选项、题图；答案区和【答案】【解析】不进题目），卷头的姓名栏在页面图第一次写盘前涂白。卷列表看导入进度和各题状态，卷视图里点开任意一题就在课堂面板里备课、听课，会话标题是「卷名 · 第 n 题」。聊天里发过的题也收进「零散题目」；聊天里一次选多个文件，或发一张含几道题的照片，会提示导入题库或选一道来讲。数据在 `data/library.db` 与 `data/papers/`。
  - **搜索与筛选（v0.9b）。** 题库首页的搜索框对全部题目做全文检索（上下标、全角半角、LaTeX 与 Unicode 写法互通，命中处高亮），可按学科、年份、卷别、题型、考点、备课状态、有图、有答案筛选；每题自动记学科、年份、题型、难度估计和考点（规则打标，可在详情抽屉里增删、改难度），同题与相似题互相链接。
  - **批量备课队列（v0.9b）。** 多选若干题（或整卷），确认框先给预计花费和「其中 n 道直接复用」，再放进持久化队列：同时备课 1–4 节，聊天和手点的题优先，限流自动重试，重启接着跑；队列条上随时暂停、继续、取消，并按每日上限和每批上限自动暂停。设置页的模型表有「单价」一列（元 / 百万 token），填了才按元记账，没填按加权 token。
- **学习者画像与长期记忆（v1.0）。** 听课时记下「证据」：学了哪道题、在哪一段问了什么、检查题答得怎样、回放和跳过、课末自评「听懂了 / 还不太懂」。由证据确定性地算出每个考点的掌握度、该复习的时间和「薄弱 / 可能薄弱」（依据少于 3 条写「还说不准」），首页「接着学」给该复习的考点和推荐题，课前卡提一句上次卡在哪。配了模型时，现场回答会带上一小段关于这个学习者的资料（`<learner>`，≤ 600 字，只调整讲法，不改编译和核数）；可选的「整理」每天最多一次把新的证据交给你配的模型，写成带引用、措辞对冲的记忆条目（缺省每天上限 0.5 元）。备好的课仍是大家共用的，不按人重备。「我的学习」里看得见、改得了：考点、记忆条目（可改、可隐藏、可删，依据被删的条目可「保留」或删除）、每一条记录（可删）、设置（暂停记录、不记原话、保留期、导出 / 导入 / 清空）。同一台电脑可以有几个学习者，加了第二个才出现切换。数据在 `data/learner.db`，只在本机。
### 已知限制

- **人声自动打断默认关闭。** 外放时的回声门只在离线仿真里测过，还没有在真机扬声器上实测（[`docs/AEC-RESULT.md`](docs/AEC-RESULT.md) 是待填的模板）。现在要先按空格或按钮再说话；戴耳机时可以在课程页地址后加 `&vad=1`。
- **问答匹配不懂语义。** 手写分支靠规则匹配，换一种说法常常答不上，落到兜底回答；不配回答模型时不会现场推理。
- **模板覆盖面窄。** 例如遗传只做一对等位基因，分子结构只做 AXₙ 型，配平只做一种元素被氧化、一种被还原的反应。模板外的题走通用档，只有能算、能核的部分打「已核验」。
- **验证程度不一。** 备课用真实模型跑过评测（见 [`docs/PREP-HARNESS.md`](docs/PREP-HARNESS.md)）；流式识别和百炼、豆包、MiniMax 的语音适配器只对着仓库里的协议模拟服务验证过。
- **题库还没有 v0.9c。** 没有人工校对、模型辅助切题和卷面答案对照（v0.9c）；考点标签是规则打的，准确率只在自己写的合成题上量过（前 3 命中 98.6%，真实题会低得多）；批量备课仍按任务配 1 / 1.25 / 1.5 倍速，花费预估对「同题复用」以外的题按最近 20 节的中位数估；切题是确定性规则，只在本机合成的样卷上量过（文字层 12 份题边界 F1 1.0，扫描 12 份 0.947），真实卷子的版式更乱。
- **学习者画像刚落地。** 只用合成学习者评测过（`fixtures/learners/README.md`）：M1–M4 是按「证据本身能做到多少」重新定的门槛达到的，原来的门槛（薄弱判定精确率 0.85 / 召回率 0.7、掌握度相关 0.6）仍然达不到，有据考点上的精确率只比随机猜好约 1.5 倍；检查题少时掌握度长期「说不准」。模型整理和带画像的现场回答只对着脚本化的模拟模型测过，真实模型下的整理质量、回答有没有乱提记忆都还没有测（`docs/V10-ARCH.md` §10.3）。学习者切换不设密码，**不是安全边界**：同一台电脑上的人都能看到每个人的记录。
- **单用户、没有鉴权。** 设计成在自己电脑上用。要给别人用请先读 [`docs/DEPLOY.md`](docs/DEPLOY.md) 的「限制」。

## 快速开始

需要 Node.js（开发用 25）和 pnpm 10、[uv](https://docs.astral.sh/uv/)（Python 3.12，没有的话 uv 会自己装）。只在 macOS 上测过。

```bash
pnpm bootstrap     # 只需一次：装依赖、建两个 Python 环境（在 ~/.venvs/ 下）、生成契约、备好样例课
pnpm dev           # 起三个进程：web 5273、tutor 7860、ingest 7862
```

打开 <http://127.0.0.1:5273/>，点输入框下面的样例卡片听课。

不配置任何模型也能用：p01 到 p06 六节课（四棱锥二面角、直三棱柱线面角、函数的单调性与最值、氧化还原配平、遗传系谱与患病概率、分子的空间结构与键角）的课程脚本是手写的，其余环节都是真的：OCR 入库、脚本编译、内核求值、edge-tts 配音、浏览器播放、语音会话与打断。`pnpm bootstrap` 备课时要联网配音；连不上 edge-tts 时课照样生成，只是没有声音。上传别的题目会照常入库并显示原题，课程卡片提示「还没有接入大模型」。

页面上还能做什么、各条命令的用法见 [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md)。

## 接入模型

打开 <http://127.0.0.1:5273/settings>（首页左栏底部的「模型设置」），添加连接（Anthropic Messages 或 OpenAI 兼容接口，内置了国内常见厂商的预设），再给各个角色（写课、现场回答、读题图、语音合成、语音识别等）选模型。

密钥只存在本机的 `data/settings/providers.json`（权限 600）。整个 `data/` 目录在 `.gitignore` 里，不会被提交；页面、接口响应和日志里密钥都显示成 `***`。也可以用环境变量，见 [`.env.example`](.env.example)。

角色、语音适配器、环境变量和隐私说明见 [`docs/DEPLOY.md`](docs/DEPLOY.md#接入模型与语音)。

## 仓库结构

| 目录 | 内容 |
|---|---|
| `apps/web` | 网页（React + Vite）：聊天式首页、课程页、模型设置页、外放回声测试页；`e2e/` 是 Playwright 用例 |
| `packages/contracts` | 跨包共享的契约：pydantic 模型 → JSON Schema → TypeScript 类型 |
| `packages/board-script` | 板演脚本（`.bs`）的解析器、编译器和时间轴烘焙（Python） |
| `packages/board-runtime` | 浏览器端运行时（TypeScript，不依赖 React）：时钟、排版、各类图的渲染器、播放器 |
| `services/kernel` | 内核：几何、函数、化学、遗传、分子结构、演算与核验（SymPy） |
| `services/tutor` | 讲题服务：备课流水线、模型连接与角色、问答、语音、REST 与会话 WebSocket |
| `services/ingest` | 题目入库：图片 / PDF 栅格化、OCR、锚点索引（独立的 Python 环境） |
| `fixtures/` | 样题、手写课程脚本、题面图片、金样输出、评测集 |
| `docs/` | 设计文档、各版本的联调记录、截图、部署指南 |
| `scripts/` | 安装、测试、调用 Python 环境的脚本，以及名表检查 |
| `config/` | 开发默认值（`dev.env`）和样例重放的配置（`models.toml`） |

架构图和更细的目录说明见 [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md#架构)。

## 测试

```bash
pnpm test        # 名表检查、契约新鲜度、金样回归、两个 Python 环境的 pytest、tsc、vitest
pnpm test:e2e    # Playwright，用本机的 Google Chrome
```

依赖后端的 e2e 用例要先 `pnpm dev` 并备好课程，模型流程的用例还要先起协议模拟服务，否则这些用例会跳过。语音相关测试用的假麦克风片段由 macOS 的 `say` 在本机生成，不在仓库里。细节见 [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md#其他命令)。

## 文档

- [`docs/DEPLOY.md`](docs/DEPLOY.md)：部署指南。安装、进程和端口、接入模型与语音、给别人用（局域网 / 互联网）、数据目录、隐私、限制、排错。
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md)：开发说明。页面操作、命令参考、架构。
- [`docs/HISTORY.md`](docs/HISTORY.md)：v0.1 到 v0.8 及之后的版本记录，以及各版本的规格和联调文档索引。
- [`docs/MVP-ARCH.md`](docs/MVP-ARCH.md)：最初的 MVP 架构（§9「暂不配置模型」优先于其余部分）。
- [`docs/V05-ARCH.md`](docs/V05-ARCH.md)：v0.5 到 v0.8 的架构（两档讲题、通用板书与核验、提问—作答、手写观感、实时语音）；名词见 [`docs/GLOSSARY-V05.md`](docs/GLOSSARY-V05.md)。
- [`docs/V09-ARCH.md`](docs/V09-ARCH.md)：v0.9 题库的设计（整卷导入、切题、题库与检索、批量备课队列）和 v0.9a、v0.9b 的落地状态（§15、§16）。
- [`docs/V10-ARCH.md`](docs/V10-ARCH.md)：v1.0 学习者画像与长期记忆的设计（证据、考点统计、记忆条目、模型整理、隐私）和落地状态（§15）。
- [`docs/PREP-HARNESS.md`](docs/PREP-HARNESS.md)：备课流程的拆分设计和真实模型上的评测记录。
- [`docs/AEC-RESULT.md`](docs/AEC-RESULT.md)：外放回声实测的步骤和结果表（待填）。
- [`docs/handoff/`](docs/handoff/)：各工作包和各版本的联调记录。

## 许可与第三方声明

**本项目自己的许可证还没有选定**，仓库里暂时没有 LICENSE 文件。在加上许可证之前，请不要假定可以按某种开源许可使用这里的代码。

仓库里有改编自其他项目的代码和随网页分发的二进制文件，来源、许可和改动说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)，许可证原文在 [`licenses/`](licenses/)：

- 模型连接、语音适配器和设置页试听面板中有大量代码改自 [DeepTutor](https://github.com/HKUDS/DeepTutor)（Apache-2.0），每个文件开头注明了来源。
- 网页端的 Silero VAD 模型（MIT，随 `@ricky0123/vad-web` 安装）和 onnxruntime-web 的 wasm（MIT）在构建时从 `node_modules` 复制到 `/voice-models/`。

作为普通依赖安装（没有复制进仓库）的主要库：

- 网页端：React、Vite、MathJax（Apache-2.0，含 mhchem 扩展）、rough.js（MIT）、霞鹜文楷（OFL-1.1）、`@ricky0123/vad-web`（ISC）、onnxruntime-web（MIT）、linebreak（MIT）。
- 服务端：FastAPI、SymPy、Lark、RapidOCR、pypdfium2、`anthropic` 与 `openai` 官方 SDK（Apache-2.0）。edge-tts 是 LGPL-3，只在服务端原样使用；它调用的是非官方接口，仅适合开发和自用。

各版本新增依赖的记录见 [`docs/HISTORY.md`](docs/HISTORY.md#依赖与许可的变化)。
