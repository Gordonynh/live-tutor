# 部署指南

这份文档讲怎么把巧课利（仓库 live-tutor）装起来、跑起来、接上模型和语音，以及想让别人通过局域网或互联网访问时要做什么、目前做不到什么。

先说结论：这个项目是**为单人本机使用写的**。本机开发（`pnpm dev`）是唯一经常走的路；生产构建和反向代理后面的部署在本仓库里**没有测试过**，下面给出的做法是按代码推出来的，配置片段都只是示例。没有账号、没有鉴权、没有 Docker，详见文末「限制」。

日常开发要用的命令和页面操作见 [DEVELOPMENT.md](DEVELOPMENT.md)。

## 准备

| 需要 | 说明 |
|---|---|
| Node.js 与 pnpm | 开发用的是 Node 25 和 pnpm 10（`package.json` 的 `packageManager` 是 `pnpm@10.28.1`，可以用 corepack 装）。更老的 Node 没有试过。 |
| uv | 管 Python 环境。Python 要求 3.12（`>=3.12,<3.13`，见 `pyproject.toml` 和 `.python-version`）；本机没有 3.12 时 uv 会自己下载一份。 |
| Google Chrome | 只有跑 `pnpm test:e2e`（Playwright 用本机 Chrome，`channel: 'chrome'`，不另下浏览器）时需要。听课用 Chrome 最稳，其他浏览器没有测过。 |
| bash | `scripts/` 下都是 bash 脚本。只在 macOS 上开发和测试过；Linux 应该可以，没有验证；Windows 没有原生支持。 |
| 网络 | 装依赖要联网。默认配音用 edge-tts，是联网服务，备课时要连得上；连不上时课程会生成为无声版（见「排错」）。 |

**镜像。** `.npmrc` 把 npm 源设成了 `registry.npmmirror.com`，`pyproject.toml` 和 `services/ingest/pyproject.toml` 把默认 PyPI 源设成了阿里云镜像，`uv.lock` 里记的下载地址也是阿里云镜像。这两个镜像在国外也能访问，只是可能慢；要换源需要改这几个文件并重新生成锁文件。

**Python 环境放在仓库外面。** 有两个独立的环境：

| 环境 | 默认位置 | 装的是 | 调用方式 |
|---|---|---|---|
| main | `~/.venvs/live-tutor-main` | contracts、board-script、kernel、tutor | `scripts/py <命令>` |
| ingest | `~/.venvs/live-tutor-ingest` | services/ingest（OCR，独立的 uv 项目） | `scripts/py-ingest <命令>` |

位置可以用环境变量 `LT_MAIN_VENV`、`LT_INGEST_VENV` 改（`scripts/bootstrap.sh`、`scripts/py`、`scripts/py-ingest` 都认）。不要在仓库里建 `.venv`；要直接用 uv 时自己设 `UV_PROJECT_ENVIRONMENT` 并加 `--no-sync`。

## 本机安装和运行

```bash
pnpm bootstrap     # 只需一次
pnpm dev           # 起三个进程
```

`pnpm bootstrap`（`scripts/bootstrap.sh`）依次做这些事：

1. `pnpm install --frozen-lockfile`；
2. 用 `uv sync --frozen` 建 main 和 ingest 两个 Python 环境；
3. 生成契约（`scripts/gen-contracts.sh`：pydantic 模型 → JSON Schema → TypeScript 类型）；
4. 建 `data/materials`、`data/lessons`、`data/sessions`、`data/cache`；
5. 用手写脚本备好六节样例课 p01 到 p06 和提问样例 p03-poll（edge-tts 联网配音，冷缓存时每节 20 到 50 秒），最后打印一张 `== voicing` 表，哪节没配齐音会写出来。

不下载任何模型权重：OCR（RapidOCR）的小模型随 wheel 一起装；浏览器端的 Silero VAD 模型和 onnxruntime-web 的 wasm 来自 `node_modules`。

`pnpm dev` 用 concurrently 起三个进程：

| 进程 | 地址 | 是什么 |
|---|---|---|
| web | `127.0.0.1:5273` | Vite 开发服务器（`apps/web`）。把 `/api` 和 `/ws` 代理到 tutor；另外只读地提供 `/fixtures/golden/`（无声金样课）和 `/voice-models/`（VAD 模型与 wasm）。 |
| tutor | `127.0.0.1:7860` | 讲题服务（`services/tutor`，FastAPI + uvicorn，`--reload`）：REST、备课进度的 SSE、会话 WebSocket `/ws/session`、语音、模型设置接口。内核（`services/kernel`）和脚本编译器在它进程里直接 import。 |
| ingest | `127.0.0.1:7862` | 题目入库（`services/ingest`）：图片 / PDF 栅格化、OCR、锚点索引。只有 tutor 调它（`LT_INGEST_URL`），浏览器不直接访问。 |

内核另有一个可选的调试 HTTP 服务（`scripts/py kernel-serve`，默认 7861），正常运行用不到。

打开 <http://127.0.0.1:5273/>。不配置任何模型时，六节模板课、问答分支、edge-tts 配音和浏览器语音识别都能用；上传别的题目会照常入库并显示原题，但课程卡片会提示「还没有接入大模型」。

不起后端也能看：`/?lesson=golden-p01` … `golden-p06`、`golden-p08` … `golden-p11` 直接读 `fixtures/golden/`，没有声音。

## 接入模型与语音

模型和语音都在设置页配：<http://127.0.0.1:5273/settings>（首页左栏底部的「模型设置」）。不配也能用，见上一节。

### 连接

连接只分线路协议，不分厂商（`packages/contracts/contracts/settings.py` 的 `ConnKind`）：

| 种类 | 走的接口 | 用于 |
|---|---|---|
| `anthropic` | Anthropic Messages API（`POST /v1/messages`，流式 SSE；`GET /v1/models` 探测） | Claude，以及任何兼容 Anthropic 接口的网关。中国大陆连不上 `api.anthropic.com`，把地址改成网关地址即可（填到服务根，结尾的 `/v1` 会自动去掉） |
| `openai` | OpenAI 兼容接口（`/chat/completions`、`/models`、`/audio/speech`、`/audio/transcriptions`） | OpenAI 和兼容它的厂商、本机 vLLM / Ollama |

表单里的「服务商」只是预设（`services/tutor/tutor/providers/presets.py`），选了以后地址、密钥、名称都能改。预设有：Anthropic、Anthropic 兼容网关、OpenAI、DeepSeek、阿里云百炼（兼容模式）、硅基流动、Moonshot / Kimi、智谱、火山方舟（豆包）、MiniMax（国内站）、百度千帆、Ollama、vLLM、其他 OpenAI 兼容地址。预设的地址抄自 DeepTutor，没有逐个复核，以厂商文档为准。

保存连接时会自动调一次 `GET models`（不计费），也可以先点「检测（不保存）」。每个模型按能力分类（对话、看图、语音合成、语音识别、带字级时间的识别、向量、生图）：先看接口返回的元数据，没有就按模型名猜，都可以在模型表里手动改。接口不给模型列表时，在表里手动加模型。

### 角色

每个角色选一个模型（`contracts.settings.Role`）。优先级：设置页里选的 > 环境变量 `LT_ROLE_<角色>` > 自动。

| 角色 | 做什么 | 没设置时 |
|---|---|---|
| `lesson_writer` 写课 | 没见过的题：写图、课纲和讲稿，编译不过就带着诊断修 | 自动挑一个对话模型；一个都没有时，新题目报「还没有接入大模型」 |
| `task` 小任务 | 备课里便宜的小调用（抽取、审查，见 [PREP-HARNESS.md](PREP-HARNESS.md)） | Anthropic 兼容连接上的小模型，否则百炼上的快速 qwen 模型，否则和写课同一个模型 |
| `answerer` 现场回答 | 问答分支都对不上的问题，逐句流式回答，每句都要编译、核数；v1.3 起聊天和导学也用它（要调工具） | 和写课同一个模型；没有时播兜底回答 |
| `vision` 读题图 | 读上传的照片，只作写课的提示（锚点仍以 OCR 为准） | 写课模型能看图就用它；可以没有 |
| `tts` 语音合成 | 备课配音和现场回答的配音 | **不自动选**（第三方语音收费），用 edge-tts |
| `stt` 语音识别 | 学生说的问题 | 自动挑第一个识别模型；没有时用浏览器识别 |
| `align` 对时间 | 语音合成不给字级时间时，把合成的音频转写一遍对齐到字 | 自动挑带字级时间的识别模型；没有时按字数插值 |

`answerer` 绑到调工具不可靠的小模型时，设置页在这个角色下面提示一句（`apps/web/src/settings/form.ts` 的 `WEAK_TOOL_MODELS`，按模型名匹配的静态名单，不联网检查）：百炼的小 qwen（名字带 `-flash`、`-turbo`、`-lite`，以及 8B 及以下的开源 qwen）。V13-EVAL 里 qwen-flash 没过任何一道调工具的关：该开课时直接写完整解答，导学一次工具都没调。课堂里的临场回答不调工具，可以继续用它；聊天和导学请换更强的模型。

语音适配器（读的是代码，`tutor/tts/factory.py`、`tutor/voice/stt.py`、`tutor/voice/stream_stt.py`）：

- 合成：OpenAI 兼容 `/audio/speech`（通用）；百炼 CosyVoice（WebSocket）；豆包语音（SSE）；MiniMax。`anthropic` 连接没有语音合成。现场回答的流式合成只在 OpenAI 兼容连接（以及百炼、豆包的可选适配器）上有；edge-tts 只出整句 MP3。
- 识别：OpenAI 兼容 `/audio/transcriptions`（整句）和 `/realtime?intent=transcription`（流式），百炼 Paraformer / Fun-ASR 实时识别；本机识别（sherpa-onnx）只是个桩，没有实现。
- 百炼、豆包、MiniMax 的语音适配器和流式识别**只对着本仓库的协议模拟服务验证过**，没有在真实服务上跑过。

另有「示意插图」（生成插图，`image_gen` 能力），设置页开关，**缺省关**；模型可用 `LT_ROLE_IMAGE_GEN=<连接 id>:<模型>` 指定。

### 聊天和导学的每日上限

聊天和导学（v1.3 的代理辅导，用 `answerer` 角色的模型）共用一个每日上限，和备课的上限分开记账。

- 在设置里给 `answerer` 的模型填了价格：按元计，缺省每天 **3 元**。
- 没填价格：按加权 token（wtok = 输入 + 5 × 输出 + 0.1 × 缓存读 + 1.25 × 缓存写）计，缺省上限按模型的公开输入价折成约 3 元（`library/spend.py` 的 `AGENT_WTOK_PRICES`，按模型名匹配，美元按 7.2 换算，2026-12-16 的价格）：

| 模型名里含 | 输入价（元 / 百万 token） | 缺省上限（wtok） | 约等于 |
|---|---|---|---|
| `haiku`（Claude Haiku 5.5） | 0.72 | 4 170 000 | 300 个评测里那样的回合 |
| `haiku-4`（Claude Haiku 4.5） | 7.2 | 420 000 | 30 个回合 |
| `sonnet` / `opus` / `fable` | 14.4 / 28.8 / 57.6 | 300 000（下限） | 超过 3 元：Opus 约 8.6 元 |
| `qwen-flash` / `qwen-turbo` / `qwen-plus` / `qwen-max` | 0.15 / 0.3 / 0.8 / 2.4 | 20 000 000 / 10 000 000 / 3 750 000 / 1 250 000 | |
| `deepseek` | 2.0 | 1 500 000 | |
| 别的（表里没有的模型） | 按小模型 1.0 算 | 3 000 000 | |

  上限不低于 v1.3 原来的 300 000 wtok，所以贵的模型没填价格时一天可能花到 3 元以上。表只用来定这个缺省值；要准确记账，在设置里给模型填价格。设置页填的上限（同一单位）优先于这些缺省值。
- 用到上限后，聊天和导学回一句「今天的辅导额度用完了……」，不再调模型；已经备好的课照样能听。

### 密钥放在哪里

- 设置页里填的密钥只存在服务端的 `data/settings/providers.json`（目录权限 700、文件 600）。`data/` 在 `.gitignore` 里，**不会进 git**；不要把这个目录拷进仓库或发给别人。任何接口的响应、页面和日志里，密钥都显示成 `***`。
- 存下的密钥绑定保存时的主机：把连接地址改到别的主机，除非重新填密钥，否则旧密钥会被丢掉，不会发到新地址。
- 也可以用环境变量，见 [`.env.example`](../.env.example)：`ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL`、`OPENAI_API_KEY` / `OPENAI_BASE_URL`、`LT_LLM_KIND` / `LT_LLM_BASE_URL` / `LT_LLM_API_KEY`，它们在设置页上显示为只读连接（`env-anthropic`、`env-openai`、`env-llm`）；`LT_ROLE_<角色>=<连接 id>:<模型>`（tts 是 `<连接 id>:<模型>:<音色>`）。设置页上的连接也可以写「从环境变量读取」，只接受以 `_API_KEY` 结尾的变量名。
- **`.env` 不会被自动读取。** 代码里没有加载 `.env` 的地方，`pnpm dev` 和 `scripts/py` 也不读它。要用的话，启动前在同一个 shell 里导出：`set -a; . ./.env; set +a`，再 `pnpm dev`。
- 设置文件的位置可以用 `LT_PROVIDERS_FILE` 改。

### 默认配音

没有设置 `tts` 角色时用 edge-tts，相关的环境变量：`LT_TTS`（`edge` 或 `silent`）、`LT_TTS_VOICE`（缺省 `zh-CN-XiaoxiaoNeural`）、`LT_TTS_PROXY`（edge-tts 走的 HTTP 代理，只从环境变量读）。edge-tts 调用的是微软的非官方接口，LGPL-3 许可，只在服务端原样使用，适合开发和自用；给别人用时建议配一个正式的 `tts` 角色。

### 不用真实密钥试一遍模型流程

```bash
scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario cube,series,live_draw
```

这是协议模拟服务，同时扮演 Anthropic 和 OpenAI 兼容厂商，密钥只认 `lt-mock-key`。在设置页添加「其他 OpenAI 兼容地址」`http://127.0.0.1:7871/openai/v1` 和「Anthropic 兼容网关」`http://127.0.0.1:7871/anthropic`，密钥都填 `lt-mock-key`；写课选 `claude-opus-5-5`，回答选 `deepseek-chat`，语音合成选 `tts-1`（音色 `alloy`），识别选 `whisper-1`。然后在首页粘贴「在正方体 ABCD-A1B1C1D1 中，棱长为 2。求直线 A1C 与平面 ABCD 所成角的正切值。」（模板题）或「已知等差数列 {a_n} 中，a_1=2，公差 d=3。求 a_10 及前 10 项和 S_10。」（非模板题，走通用档）。模拟服务的语音是静音。

真实服务的冒烟测试（会计费）：设好 `.env.example` 里的 `LT_LIVE_*` 和 `LT_LIVE_SMOKE=1`，再跑 `scripts/py pytest services/tutor/tests/providers/test_providers_live.py`。

## 环境变量一览

只列运行时会读的变量（在代码里核对过）。tutor 的几项「备课设置」也可以写进 `config/dev.env`（`KEY=VALUE`），环境变量优先；`config/dev.env` 里的端口号（`LT_WEB_PORT` 等）和 `LT_MODEL` 只是说明，没有代码读它们，端口由 `package.json` 里的命令行决定。

| 变量 | 谁读 | 缺省 | 作用 |
|---|---|---|---|
| `LT_ALLOWED_HOSTS` | tutor | 空 | 逗号分隔的主机名，加到允许的 Host / Origin 里（缺省只认 `127.0.0.1`、`localhost`、`::1`）。从别的机器访问时必须设，见下一节 |
| `LT_DATA_DIR` | tutor（环境或 dev.env）、ingest（只读环境） | `data` | 数据目录，相对路径按仓库根算。改它时两个进程都要设 |
| `LT_INGEST_URL` | tutor | `http://127.0.0.1:7862` | ingest 的地址 |
| `LT_TTS` / `LT_TTS_VOICE` / `LT_TTS_PROXY` | tutor | `edge` / `zh-CN-XiaoxiaoNeural` / 无 | 默认配音，见上 |
| `LT_LESSON_TTL_DAYS` | tutor | `7` | 上传题目生成的课多少天没用就删（会话里引用的课保留）；`0` 表示不删 |
| `LT_PREP_ENGINE` | tutor | `harness+fallback` | 备课用哪套写法：`legacy`、`harness`、`harness+fallback`（见 [PREP-HARNESS.md](PREP-HARNESS.md)） |
| `LT_PREP_BUDGET` | tutor | 见代码 | 一次备课的预算，如 `calls=24 output=120000 input=400000 wall=720` |
| `LT_PREP_ANALYZE` / `LT_PREP_REVIEW` / `LT_PREP_EARLY_STANZA` | tutor | `auto` / `auto` / `on` | 备课 harness 的几个开关 |
| `LT_PROVIDERS_FILE` | tutor | `data/settings/providers.json` | 模型设置文件 |
| `ANTHROPIC_*`、`OPENAI_*`、`LT_LLM_*`、`LT_ROLE_*` | tutor | 无 | 环境变量里的连接和角色，见上 |
| `LT_ROOT` | tutor | 自动找 | 仓库根（缺省从代码位置往上找 `pnpm-workspace.yaml`） |
| `LT_MAIN_VENV` / `LT_INGEST_VENV` | scripts | `~/.venvs/live-tutor-{main,ingest}` | Python 环境位置 |
| `LT_E2E_BASE_URL` | Playwright | `http://127.0.0.1:5273` | e2e 指向一个已经在跑的页面 |

## 给别人用：局域网或互联网

### 先弄清楚三件事

1. **tutor 只接受本机地址。** `services/tutor/tutor/guard.py` 检查每个请求的 `Host`，以及写操作和 WebSocket 握手的 `Origin`：主机名不在允许表里就回 400 / 403（`{"detail":"只接受本机地址的请求"}`）或关闭 WebSocket。这是为了防 DNS 重绑定。所以从别的机器访问时，**必须把浏览器地址栏里的那个主机名（或 IP）加进 `LT_ALLOWED_HOSTS`**，否则页面能打开，但上传题目、新建会话、语音会话都会失败。
2. **麦克风要安全上下文。** 浏览器只在 `https://` 或 `localhost` / `127.0.0.1` 下给 `getUserMedia`，`AudioWorklet` 也一样（采集和流式播放都用它）。用 `http://<局域网 IP>` 打开时，打字提问和按钮还在，但语音提问用不了。要让别的设备说话，就得上 HTTPS。
3. **没有鉴权。** 任何能打开页面的人都能看到全部会话、改模型设置、上传题目消耗你的模型额度。设置接口不返回明文密钥，但可以改角色和连接。放到互联网上之前，务必在反向代理上加一层认证（比如 Basic Auth），或者只在内网 / VPN 里开放。**题库让后果更重**：导入的是整套试卷（含卷面答案），能打开页面的人能浏览、搜索全部卷子，看到卷面答案和答案对照，还能批量备课、校对切分、让模型辅助切题，用的都是你的模型额度。对外开放题库前务必先加认证。

### 局域网里临时给一台设备用（开发服务器）

最省事的办法是直接用开发服务器，让页面监听所有网卡。`pnpm dev` 里 web 的监听地址写死在 `apps/web/vite.config.ts`（`127.0.0.1`），所以三个进程分开起：

```bash
# 三条命令各开一个终端，都在仓库根目录
LT_ALLOWED_HOSTS=192.168.1.20 scripts/py uvicorn tutor.app:app --host 127.0.0.1 --port 7860   # tutor 仍只听本机
scripts/py-ingest uvicorn ingest.app:app --host 127.0.0.1 --port 7862                         # ingest 仍只听本机
pnpm --filter web dev --host 0.0.0.0                                                          # 页面听所有网卡
```

`192.168.1.20` 换成这台机器的局域网 IP（就是别的设备地址栏里写的那个）。别的设备打开 `http://192.168.1.20:5273/`。要用麦克风，要么上 HTTPS（见下），要么在那台设备的 Chrome 里打开 `chrome://flags/#unsafely-treat-insecure-origin-as-secure`，填上 `http://192.168.1.20:5273` 并启用（只适合自己测试）。

这样做页面走的是开发服务器（热更新、未压缩），只适合临时用。这条路也没有完整测过：[AEC-RESULT.md](AEC-RESULT.md) 的外放测试页用过 `--host 0.0.0.0`，但那一页不连 tutor。

### 生产构建

页面可以构建成静态文件：

```bash
pnpm --filter web build      # 输出到 apps/web/dist/
```

页面只用相对路径访问后端：REST 走 `/api/...`，会话 WebSocket 按页面的协议拼成 `ws(s)://<当前主机>/ws/session`，代码里没有写死后端地址（只有一条报错提示文字写着 `127.0.0.1:7860`）。所以只要在同一个域名下把这几类路径分好就行：

| 路径 | 交给 | 备注 |
|---|---|---|
| `/api/` | tutor `127.0.0.1:7860` | 含 SSE（`/api/lessons/<id>/events` 备课进度、`/api/library/events` 题库的导入 / 队列 / 题状态），代理不能缓冲；聊天上传题目的请求体最大 40 MB（tutor 和 ingest 都是这个上限），**题库导入的一份 PDF 最大 100 MB、200 页**（照片仍是一张 40 MB），代理的请求体上限要放到 100 MB 以上 |
| `/ws/` | tutor `127.0.0.1:7860` | WebSocket（`/ws/session`），要转发 Upgrade，读超时要长 |
| `/fixtures/golden/` | 仓库的 `fixtures/golden/` 目录 | 构建产物里**没有**这些文件，开发服务器是用插件提供的。样例卡片 p08 到 p11 没有在服务端备好时、以及 `?lesson=golden-*` 都要读它们。不提供的话这些样例打不开 |
| 其他 | `apps/web/dist/` | 单页应用：找不到的路径（`/settings`、`/aec-test`、题库 `/library` 与 `/library/<卷 id>`）要回落到 `index.html`。`/voice-models/` 已经在构建时拷进 `dist/` |

构建出的 `index.html` 自带一条 `Content-Security-Policy` meta（`connect-src 'self'` 等），同源部署不用改。

后端不经过 `pnpm dev`，单独起（在仓库根目录，两个进程各占一个终端或交给守护进程）：

```bash
LT_ALLOWED_HOSTS=tutor.example.com scripts/py uvicorn tutor.app:app --host 127.0.0.1 --port 7860
scripts/py-ingest uvicorn ingest.app:app --host 127.0.0.1 --port 7862
```

- 不要加 `--reload`，也**不要开多个 worker**：会话、备课任务、现场回答的音频都在 tutor 进程的内存里，只能是一个进程。
- tutor 和 ingest 都只听 `127.0.0.1`，由反向代理对外。ingest 没有 Host 检查，不要把它暴露出去。
- 用什么守护进程（systemd、launchd、supervisor）都行，仓库里没有现成的服务文件。

另一个办法是 `pnpm --filter web preview`：它在 `127.0.0.1:5273` 提供 `dist/`，沿用开发配置里的 `/api`、`/ws` 代理和 `/fixtures/golden/`，并以响应头发送 CSP。但 Vite 自己说 preview 不是给生产用的，而且它对非 IP 的 Host 有拦截（`allowedHosts`），放在域名后面需要额外配置。本仓库没有这样部署过。

### 反向代理示例（未在本仓库测试）

下面两段都是**示例**，没有在这个仓库里跑过。`/srv/live-tutor` 换成仓库的实际位置，`tutor.example.com` 换成你的域名，并且同一个名字要写进 `LT_ALLOWED_HOSTS`。

Caddy（自动申请 HTTPS 证书；WebSocket 和 SSE 不用额外配置）：

```caddyfile
tutor.example.com {
	# 没有鉴权的服务放到公网，至少加一层 Basic Auth（密码哈希用 caddy hash-password 生成）
	# basic_auth {
	# 	teacher <hashed-password>
	# }

	request_body {
		max_size 110MB    # 题库导入的一份 PDF 最大 100 MB
	}

	handle /api/* {
		reverse_proxy 127.0.0.1:7860
	}
	handle /ws/* {
		reverse_proxy 127.0.0.1:7860
	}
	handle /fixtures/golden/* {
		root * /srv/live-tutor
		file_server
	}
	handle {
		root * /srv/live-tutor/apps/web/dist
		try_files {path} /index.html
		file_server
	}
}
```

nginx：

```nginx
server {
    listen 443 ssl;
    server_name tutor.example.com;
    # ssl_certificate     /path/to/fullchain.pem;
    # ssl_certificate_key /path/to/privkey.pem;

    # 没有鉴权的服务放到公网，至少加一层 Basic Auth
    # auth_basic "live-tutor";
    # auth_basic_user_file /etc/nginx/live-tutor.htpasswd;

    client_max_body_size 110m;            # 聊天上传上限 40 MB，题库导入的一份 PDF 最大 100 MB
    root /srv/live-tutor/apps/web/dist;

    location /api/ {
        proxy_pass http://127.0.0.1:7860;
        proxy_set_header Host $host;      # 这个名字要在 LT_ALLOWED_HOSTS 里
        proxy_buffering off;              # 备课进度是 SSE
        proxy_read_timeout 1h;
    }

    location /ws/ {
        proxy_pass http://127.0.0.1:7860;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 1h;
    }

    location /fixtures/golden/ {
        alias /srv/live-tutor/fixtures/golden/;
    }

    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

局域网里没有公网域名时，HTTPS 可以用 Caddy 的 `tls internal`（Caddy 自己的本地 CA）或 mkcert 签的证书，但每台访问的设备都要信任这个 CA，否则浏览器不认为是安全上下文。

Basic Auth 下 WebSocket 能不能带上凭据取决于浏览器，Chrome 对同源的 WebSocket 一般会带，没有在这里验证过。

## 数据目录

`data/` 不进 git，换机器后要重跑 `pnpm bootstrap`（或六条 `scripts/py tutor-prep p01` …）。里面有：

| 位置 | 内容 | 要不要备份 |
|---|---|---|
| `data/settings/` | `providers.json`（连接、**密钥**、角色选择）、`pictures.json`（示意插图开关） | 要，但它含密钥，备份要加密、不要外传 |
| `data/sessions.db` | SQLite：首页的会话列表、打字和口头提问的问答 | 要。tutor 运行时复制可能拿到不一致的文件，先停 tutor 再复制，或用 `sqlite3 data/sessions.db ".backup 备份路径"` |
| `data/learner.db` | SQLite（v1.0）：学习者、证据（学了哪题、提问原话、检查题结果、回放、自评）、考点统计、记忆条目、整理记录。文件权限 600 | 要。与 `sessions.db` 同样先停 tutor 再复制，或 `sqlite3 data/learner.db ".backup 备份路径"`；单个学习者也可在「我的学习 → 设置」导出 JSON / Markdown、导入为新学习者或覆盖 |
| `data/lessons/` | 备好的课（`lesson.json`、`script.bs`、`kernel.json`、音频等）。上传题目的课超过 `LT_LESSON_TTL_DAYS` 天没用会被删 | 可选。样例课能用 `pnpm bootstrap` 重建；模型写的课重建要再花钱 |
| `data/materials/` | 上传的原题（原文件、页面 PNG、OCR 索引），由 ingest 写；题库里每道题裁出来的「题材料」也在这里 | 和 `lessons/` 一起备份 |
| `data/library.db` | SQLite（v0.9）：题库。卷、页、大题、题（题目文字）、小问、选项、**卷面答案**、切分修订（最近 20 个，另外总留着当前修订和它的上一个）和校对操作、考点标签、全文索引、同题 / 相似题、备课队列、花费账、答案对照结果。文件权限 600。升级迁移前自动留一份 `library.db.bak-v<旧版本>`（保留最近 2 个） | 要。与 `sessions.db` 同样先停 tutor 再复制，或 `sqlite3 data/library.db ".backup 备份路径"`。全文索引、去重桶、规则标签这些派生表丢了可以用 `scripts/py python -m tutor.library reindex` 重建（5 万题约 1 分钟，见 [handoff/V09.md](handoff/V09.md)）；卷、题、答案、你改过的标签和切分不能重建 |
| `data/papers/` | 题库的卷（v0.9）：`<卷 id>/pages/<n>.webp` 页面图（卷头姓名栏已涂白）、`layout/<n>.json` 每页的版面、`split.json` 第一次规则切分的方案（校对和模型辅助切题产生的修订只在 `library.db` 里）。导入时的原文件放在 `in/`，**导入成功后删掉**，只留 sha256 做查重。目录权限 700 | 和 `library.db` 一起备份（重新切分、校对都要页面图）。每页约 150–400 KB，一千份卷约 1–3 GB |
| `data/cache/` | `tts/`（配音缓存）、`model/`（模型回答缓存）、`prep/`（备课步骤缓存） | 可以不备份；删掉只会让下次备课变慢、多花钱 |

`data/sessions.db`、`data/learner.db`、`data/library.db`、`data/papers/` 和 `data/materials/` 里有学生上传的题目、整套试卷、提的问题和学习记录，给别人用时要按个人数据对待。`learner.db` 的清空在「我的学习 → 设置 → 清空记忆」（可留档案，清空后 `VACUUM`）；删一个学习者会删掉它的全部记录；删聊天会话会清掉那次提问的原话。

证据写入时记下当时这道题的考点；之后在题库里改了题的考点（手动改标签、重跑标注），历史证据不跟着变。要按新标签重算：`scripts/py python -m tutor.learner reindex [--learner ID]`（重写证据的考点快照、重建考点统计；已不在题库里的题保持原样；再跑一次什么都不改；tutor 开着也能跑）。

## 隐私

- 题目文字（和题图，若设置了 `vision`）会发给你配置的模型服务。
- 学生的录音**不落盘、不进日志**：原始音频只在内存里（单句最多 20 秒），问题和回答的原文也不写日志。会话列表、打字和口头提问的文字存在 `data/sessions.db`。
- **没有设置 `stt` 模型时**，语音提问用的是 Chrome 的 Web Speech API，麦克风音频会发到 Google 的识别服务；连不上时语音打断自动关闭，按钮和打字照常可用。地址加 `?asr=web` 也会强制用浏览器识别。
- **设置了 `stt` 模型时**，页面把门开着那段声音（16 kHz PCM）经会话 WebSocket 发给 tutor，再由 tutor 转给你配置的识别服务；优先流式识别，这意味着学生说话时原始语音实时离开本机、发给那家第三方服务。
- 设置了第三方 `tts` 时，讲稿文字会发给那家语音服务；edge-tts 会把讲稿发给微软。
- 学习记录（v1.0，`data/learner.db`）只在本机，不上报、不进日志（日志只有原因码和计数，没有提问原话、记忆条目、档案文字、题目文字）。发给模型的只有两处：配了回答模型时，现场回答带一段 ≤ 600 字的 `<learner>` 资料（年级、讲法偏好、本题考点的掌握度、本题以前问过的话、相关记忆条目；不含显示名、目标、教材）；开了「整理」时，新证据的摘要（含提问原话，除非关掉了「记住我问过的原话」）发给 `task` 模型。「暂停记录」时什么都不记。
- 题库（v0.9）：卷头匹配「姓名 / 班级 / 学号 / 考号 / 准考证号 / 座位号 / 学校」的行缺省不入库（文字丢弃、页面图第一次写盘前涂白），漏掉的可在校对里手动「涂掉」；学生的作答痕迹不会自动识别。**文件名**会显示在导入记录里（不进检索、不进日志），文件名本身可能带学生名字，导入前改名。卷面答案只存在 `library.db`：不进题材料、不进题目文字和检索、不发给写课模型、不进课堂面板；「答案对照」（卷面答案与课的答案一致 / 不一致）只在题库里给使用者看，不写进课。题目文字照常发给写课模型；v0.9c 的模型辅助切题只在给「读题图」（`vision`）选了模型时运行（没有时什么都不发），把低置信页的页面图（超过 4 MB 不发）和这一页的行文字、坐标、大题标题、图的位置发给这个模型（答案区的行不发），每个导入批最多 30 页，花费记进每日上限（作用域 `split`）。日志里只有 id、页号、计数、耗时和原因码，没有题目、答案、搜索词和文件名。`python -m tutor.library export-truth` 导出的标准答案里有题目文字，写在 `fixtures/papers/real/`（目录自带忽略全部文件的 `.gitignore`），不要提交或外传。
- uvicorn 自己的访问日志（每个请求一行 `"GET /路径 HTTP/1.1" 200`，WebSocket 握手也是一行）**不带查询串**：tutor 和 ingest 启动时在 `uvicorn.access` / `uvicorn.error` 上装了过滤器，把路径里 `?` 之后的部分去掉（题库搜索的 `find=`、会话搜索的 `q=` 就在查询串里）；方法、路径、状态码照常记。路径本身只有生成的 id 和文件名，没有用户文字。上面的启动命令和 `pnpm dev` 都已生效，不用加参数。排查问题时要看完整 URL，起服务前设 `LT_ACCESS_LOG_QUERY=1`。连请求行都不想留，仍可给 uvicorn 加 `--no-access-log`（可选）。

## 限制

- **没有账号、没有鉴权**：所有人共用一份会话列表和一份模型设置。只适合自己或可信的小范围使用；对外开放必须在反向代理上加认证。
- **几个学习者共用一台电脑时没有隔离**：切换学习者不设密码，不是安全边界，谁都能看到、删掉别人的记录；请求头 `X-Learner` 也不是认证。
- **单进程**：tutor 不能多 worker、不能多副本；ingest 的 OCR 一次只做一页（题库整卷导入时，聊天里的上传最多等当前这一页）。没有做过并发或压力测试；题库的规模只用合成的 5 万题、2000 份卷（只有元数据和文字，不跑 OCR）量过，见 [handoff/V09.md](handoff/V09.md)。
- **没有 Docker 镜像、没有服务文件**，仓库里也没有部署脚本。生产构建（`vite build`）和反向代理后面的整套流程都没有端到端测过。
- **只在 macOS 上开发和测试**；e2e 的假麦克风片段用 macOS 的 `say` 在本机生成，其他系统上这些用例会跳过。
- **人声自动打断默认关闭**：外放时的回声门只在离线仿真里测过，真机外放没有实测（[AEC-RESULT.md](AEC-RESULT.md) 还是待填的模板）。戴耳机时可以在课程页地址后加 `&vad=1` 打开。
- edge-tts 是非官方接口，随时可能不可用。

## 排错

| 现象 | 原因和办法 |
|---|---|
| 课程没有声音，`pnpm bootstrap` 结尾的 `== voicing` 写着 `NOT FULLY VOICED` | edge-tts 连不上。课照样生成：没有声音，时间轴按字数插值，播放器照常走。个别句子失败会重试两轮，仍不齐就整节改为无声（不会半有声）。检查网络（需要时设 `LT_TTS_PROXY`），再跑 `scripts/py tutor-prep <课程 id>`，已配好的句子在缓存里，只补缺的 |
| 页面说「连不上讲题服务（127.0.0.1:7860）」 | tutor 没起来或起在别的端口。看 `pnpm dev` 里 `tutor` 那一路的输出；或者先打开 `?lesson=golden-p01` 看无声版 |
| 讲到一半 tutor 断了 | 页面会说明，并改用课程包里的问答分支在本地回答；重新连上后自动切回 |
| 从别的机器访问，上传、新建会话失败，返回 `只接受本机地址的请求` | `LT_ALLOWED_HOSTS` 没有包含地址栏里的主机名或 IP，见上文 |
| 别的设备上没有麦克风权限提示，语音提问不能用 | 不是安全上下文（`http://` 加局域网 IP）。上 HTTPS，或者只用打字 |
| 上传新题后卡片显示「还没有接入大模型」 | 没有可用的写课模型。到 `/settings` 加一个连接，确认 `lesson_writer` 有模型 |
| 上传和样例几乎一样的题，没有套用样例讲解 | 有意为之：只有和样例文字完全一样（不计空格、全半角和句读）才重放手写脚本，差一个字母或数字都按新题处理 |
| 说话不会自动打断 | 人声自动打断默认关闭。按空格或「打断提问」后再说；戴耳机时可以加 `&vad=1` |
| 在中国大陆语音提问没反应 | 没配 `stt` 时用的是 Google 的浏览器识别，可能连不上。配一个 `stt` 模型，或打字提问 |
| 按了「打断提问」却没听到声音 | 页面会再听两次，然后提示改用打字，20 秒后自动接着讲 |
| `.env` 里写了密钥但设置页看不到环境连接 | `.env` 不会自动加载，见「密钥放在哪里」 |
| `pnpm dev` 报端口被占用 | 三个端口（5273、7860、7862）都是固定的，web 用了 `strictPort`。先停掉占用的进程 |
| e2e 用例大量 skip | 依赖后端的用例要先 `pnpm dev` 并备好课程；模型流程的用例还要先起协议模拟服务。细节见 [DEVELOPMENT.md](DEVELOPMENT.md) 的「其他命令」 |
