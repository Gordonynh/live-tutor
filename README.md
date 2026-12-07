# live-tutor：实时讲题导师（v0.1）

上传一道高考立体几何题，AI 老师出声讲解：左边是原题，讲到哪句就在哪句上划线、画圈；右边白板逐字写推导，并画出可以拖动旋转的三维图（虚实线、辅助线、直角与角弧、度量值）。听不懂随时打断提问，答完从被打断那句的句首接着讲。

**v0.1 没有接入大模型，也没有下载任何模型权重。** 课程脚本是手写的（p01 四棱锥二面角、p02 直三棱柱线面角），其余环节都是真的：OCR 入库、脚本编译、SymPy 内核求值、edge-tts 配音、时间轴烘焙、浏览器播放、WebSocket 会话与打断。接上模型时只需要换一个适配器。

截图在 [`docs/demo/`](docs/demo/)：

| | |
|---|---|
| ![讲到哪句标到哪句](docs/demo/p01-1-material-marks.png) | ![打断提问](docs/demo/p01-4-answering.png) |
| ![讲完](docs/demo/p01-6-done.png) | ![未配置模型](docs/demo/upload-4-unknown-photo-model-not-configured.png) |

## 运行

需要 Node 25 + pnpm 10、uv（Python 3.12）、本机的 Google Chrome。

```bash
pnpm bootstrap     # 只需一次：装依赖、生成契约、备好 p01 / p02 两节课（联网配音，各约 20 秒）
pnpm dev           # 一条命令起三个进程：web 5273、tutor 7860、ingest 7862
```

打开 <http://127.0.0.1:5273/>：

- 点「四棱锥二面角」或「直三棱柱线面角」听课；也可以直接开 `/?lesson=p01`、`/?lesson=p02`。
- 按空格或「打断提问」暂停，说出或输入问题（例如「为什么角BED是平面角」「第二问没听懂」「BD等于多少」）；输入框上方有三条示例问题可以直接点。
- 人声自动打断默认关闭（外放时的回声消除还没有实测）。戴耳机时在地址后加 `&vad=1` 打开；加 `&mic=0` 则完全不用麦克风，只留按钮和打字。
- 在首页上传 `fixtures/golden/d1.png`（或粘贴 p01 的题目文字）走一遍完整的备课流程。
- 上传别的题目：题目照常入库并显示，页面提示「还没有接入大模型」。

其他命令：

```bash
pnpm test                            # 名表检查 + 契约新鲜度 + 全部 pytest（两个环境）+ tsc + vitest
scripts/py python scripts/check-names.py   # 只跑名表检查（见 docs/MVP-ARCH.md §11）
pnpm test:e2e                        # Playwright（本机 Chrome）；先 pnpm dev 才会跑端到端演示用例（否则那 5 条 skip）
LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts   # 只有带这个变量才重写 docs/demo/*.png；再加 LT_DEMO_COLD=1 会先清空 TTS 缓存，才截得到「备课中」那张
scripts/py tutor-prep p01            # 重新备一节课 → data/lessons/p01/；--tts silent 生成无声版
scripts/py pytest services/kernel -q # 在主环境里跑任意命令；ingest 环境用 scripts/py-ingest
```

注意：

- Python 虚拟环境在 `~/.venvs/live-tutor-{main,ingest}`，不在仓库里。一律通过 `scripts/py`、`scripts/py-ingest` 调用，或者自己设 `UV_PROJECT_ENVIRONMENT` 并加 `--no-sync`。
- edge-tts 是联网服务。连不上时课程照样生成：没有声音，时间轴按字数插值，播放器照常走。个别句子配音失败会重试两轮，仍不齐就整节课改为无声（不会出现半有声的课），`pnpm bootstrap` 结尾的 `== voicing` 会报出来；已配好的句子留在缓存里，重跑 `tutor-prep` 只补缺的。
- 语音提问用的是 Chrome 的 Web Speech API，麦克风音频会发到 Google 的识别服务；连不上时语音打断自动关闭，按钮和打字始终可用。按了「打断提问」却没听到声音时，页面会再听两次，然后提示改用打字，20 秒后自动接着讲。
- 讲题服务（tutor）中途断开时页面会说明，并改用课程包里的问答分支在本地回答；重新连上后自动切回。
- `data/` 不入库。换机器后重跑 `pnpm bootstrap`（或两条 `tutor-prep`）。
- 没有后端也能看：`/?lesson=golden-p01`、`golden-p02` 直接读 `fixtures/golden/`，无声。

## 现在能做什么

| 环节 | 状态 |
|---|---|
| 题目入库 | 照片或 PDF → 栅格化 → RapidOCR 逐字框 → 锚点索引、题块、题图区域；单栏版面 |
| 板演脚本 | 行式文本、无坐标；解析器 + 编译器 + 六条规则（实体存在、数字出处、关系先验证、引文精确匹配、公式内无中文、`ask` 必须被用到），报错带行号 |
| 数学内核 | SymPy 精确计算：棱锥、棱柱、长方体、正方体模板；中点、垂足、交点；长度、角、二面角、线面角、距离、面积、体积；垂直、平行、共面、相等的三值判定；中文读法；相机选取 |
| 配音与时间轴 | edge-tts 词级时间戳对齐到讲稿，每个板书动作落在念到的那个字上 |
| 播放器 | 自写 SVG 显示列表播放器：一只可听时钟，逐字板书、MathJax 公式、3D 图正交投影与解析虚实线、材料上的手绘标注；暂停、拖动、跳段都只是改时钟 |
| 打断与问答 | 空格 / 按钮打断（`?vad=1` 时另有页面内 VAD：Silero，失败退到能量门限，压低 → 暂停）；Web Speech 识别；服务端判回声；问题里点到的线、角、第几问要和触发短语对得上才算命中，命中就播放手写的问答分支（可闪动图上的线和角），否则播 `_fallback`；答完回到被打断句的句首，没有打断任何一句（讲完以后、两句之间）就不重播；会话断线时退到本地回答 |
| 未知题目 | 入库、显示原题，课程状态 `failed / model_not_configured`，页面有明确提示 |

## 还是桩的部分

- **大模型**：只有 `ReplayModel`（按题目匹配 `fixtures/scripts/*.bs`）和测试用的 `FakeModel`。`claude-cli`、`anthropic`、`openai-compat` 适配器没有写，`config/models.toml` 里留了注释。没有提示词文件，备课只发一次「整份脚本」请求。
- **临场回答**：只有脚本里预制的问答分支（p01 有 13 条、p02 有 11 条，另加 `_fallback` 和 `_filler`），不会现场推理。
- **服务端 ASR**：只有 `AsrPort` 接口；sherpa-onnx / SenseVoice、Pipecat、WebRTC、`rtc` 音频路由都没有做。
- **学科范围**：只有立体几何的四种模板。2D 函数、化学、生物（p03–p05）是 v0.2 以后的事。
- 预制脚本按行号引用锚点，上传的照片要和 `d1.png` / `d2.png` 的分行一致才能通过编译。

已知问题：外放时的回声消除没有人工实测（`/aec-test` 页面已备好，结果应写入 `docs/AEC-RESULT.md`），所以人声打断默认关闭；真实扬声器出声只在自动化 Chrome 里验证到「音频已解码并按时钟调度」，请在普通 Chrome 里听一遍；板书换行偶尔把 `BD⊥` 和「平面 PAC」拆开；问答匹配只看字面，没点名的问题（「为什么垂直」）和识别错字母的问题会落到 `_fallback`；会话不落盘（备课任务在 tutor 重启后会续跑）。

## 架构

```
浏览器（apps/web + packages/board-runtime）
  Player：可听时钟 → 显示列表 → SVG 板面 / 3D 图 / 材料标注        VoiceClient：VAD、Web Speech、/ws/session
        │ REST /api/*（Vite 代理）                                        │ WebSocket
tutor（services/tutor，7860）
  api      REST、SSE 备课进度、音频
  prep     材料 → ModelPort（ReplayModel）→ boardscript 编译 → kernel 求值 → TTS ×4 → bake → 课程包
  live     问答分支匹配（点名、第几问要对得上 + 字符二元组）
  voice    会话状态机、回声判定          tts  edge-tts / 无声回退
        │ 进程内 import                               │ HTTP
packages/board-script（解析、编译、烘焙）          ingest（services/ingest，7862）
services/kernel（SymPy 几何内核）                   栅格化、OCR、锚点索引、引文定位
packages/contracts（pydantic 模型 → JSON Schema → TS 类型，跨包唯一的共享依赖）
```

数据流：题目 → `Scene`（脚本的模型层）→ `KernelResult`（精确坐标、事实、断言）→ `Lesson`（显示列表 JSON，客户端唯一读的东西）→ 浏览器按时钟渲染。客户端不做任何数学，只做投影和虚实线判断。

| 目录 | 内容 |
|---|---|
| `packages/contracts` | 契约：`Lesson`、`Utt`、`Op`、`Scene`、`KernelResult`、`AnchorIndex`、会话消息、REST 模型 |
| `packages/board-script` | `.bs` 解析器、编译器（六条规则）、`bake` |
| `packages/board-runtime` | 无 React 的 TS 运行时：时钟、时间轴、版面、排版、fig3d、材料视图、播放器 |
| `services/kernel` | 几何 / 数值内核，可选调试 HTTP（7861） |
| `services/tutor` | 备课流水线、ModelPort、问答、REST、会话 WebSocket、TTS |
| `services/ingest` | 独立 uv 项目：图片 / PDF → 锚点索引 |
| `apps/web` | 页面：首页、课程页、`/aec-test`；`e2e/` 是 Playwright 用例 |
| `fixtures/` | 样题、手写脚本、题面图片与期望输出（`golden/`） |

## 文档

- [`docs/MVP-ARCH.md`](docs/MVP-ARCH.md)：MVP 架构。**§9「暂不配置模型」优先于其余部分。**
- [`docs/handoff/WP0.md`](docs/handoff/WP0.md)：契约、命令、脚本文法补充、相机与投影公式、无声时间轴算法。
- 各包的接口与已知缺口：[WP1 内核](docs/handoff/WP1.md)、[WP2 编译器](docs/handoff/WP2.md)、[WP3 运行时与页面](docs/handoff/WP3.md)、[WP4 入库](docs/handoff/WP4.md)、[WP5 语音与会话](docs/handoff/WP5.md)、[WP6 备课与 REST](docs/handoff/WP6.md)。
- [`docs/handoff/FIX1.md`](docs/handoff/FIX1.md)：v0.1 评审后的第一轮修复（14 条缺陷的处理结果、改名对照、实测数字）。与上面几份有出入时以它为准；细节另见 [WP7 联调](docs/handoff/WP7.md)、[WP8 备课与上传加固](docs/handoff/WP8-prep.md)。
- [`docs/GITHUB-SURVEY.md`](docs/GITHUB-SURVEY.md)：组件选型调研。

## 许可与第三方

网页端只用宽松许可的库：MathJax（Apache-2.0）、rough.js（MIT）、霞鹜文楷（OFL-1.1）、React、Vite、`@ricky0123/vad-web`（ISC，自带 Silero VAD）。服务端：FastAPI、SymPy、Lark、RapidOCR、pypdfium2；edge-tts 是 LGPL-3，只在服务端原样使用，且调用的是非官方接口，仅供开发。
