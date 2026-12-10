# V04-DESIGN 交接：v0.4 的设计、脚手架和四个包的分工

2026-12-10。基线 v0.3（HEAD `59ca22d`）。先读 [`docs/V04-ARCH.md`](../V04-ARCH.md)（规格），再读本文（谁做什么、接口、验收）。本轮没有执行任何 git 写操作；没有用任何密钥（本机也没有）、没有注册账号、没有读 DeepTutor 的 `data/` 和 `.env`；没有装新依赖、没有动锁文件；没有起长驻服务（测试里的模拟服务由 pytest 在系统分配的端口上起停）。

## 1 现在的状态

```bash
pnpm test        # 名表、契约新鲜度、全部 pytest、tsc、vitest。v0.4 的验收测试在桩换掉以前是 skip
```

没有配置任何模型时，服务的行为和 v0.3 一样：`ProviderHub.resolve` 恒为 None，`LiveBrain` 就是 `QaBrain`，备课仍用 `ReplayModel`，TTS 仍是 edge-tts，识别仍是 Web Speech。新的 REST 路由已挂上，除了 `/api/sessions/{sid}/audio/{name}` 以外都回 501。

| 已经有的 | 位置 |
|---|---|
| 规格 | `docs/V04-ARCH.md` |
| 契约（已生成 schema 和 TS） | `packages/contracts/contracts/settings.py`（新）；`session.py`（`Utter`，`AsrFinal.id`，`ClientCaps.asr` 加 `"server"`，`Ready.stt`）；`rest.py`（`PrepProgress`，`LessonState.progress` / `.model`）；`ports.py`（`SttPort`、`SttResult`，`TtsResult.timing`）；`gen.py`（9 个新 schema、6 个别名） |
| 契约测试 | `packages/contracts/tests/test_contracts_v04.py`（7 条，在跑） |
| provider 层的类型和接口 | `services/tutor/tutor/providers/{base,presets,hub,api,__init__}.py` |
| 语音的接口 | `tutor/tts/factory.py`（`make_tts`）、`tutor/tts/timing.py`（`AlignedTts`）、`tutor/voice/stt.py`（`make_stt`）、`tutor/voice/api.py`（路由）、`tutor/voice/clips.py`（**已实现**）、`voice/session.py`（`create_router(..., stt=)`，`ready.stt`） |
| 用模型的接口 | `tutor/modelport/provider.py`（`ProviderModel`）、`tutor/modelport/__init__.py`（`ModelRequest.role` 加 `vision`、`Msg.images`、`ModelRequest.prompt`）、`tutor/live/chain.py`（`LiveBrain`、`brain_factory`、`LIVE_QA`）、`tutor/prep/wiring.py`（`default_deps(..., hub=)`）、`tutor/prep/prompts/README.md` |
| 装配 | `tutor/app.py`：`ProviderHub`、`SessionClips`、三个新路由、`LiveBrain`；`tutor/prep/config.py`：`Settings.providers_file` |
| 协议模拟服务 | `tutor/testing/provider_mock.py`、`fixtures.py`、`fakes.py`（`FakeHub`、`FakeChat`） |
| 模拟服务的协议测试 | `services/tutor/tests/providers/test_mock_protocol.py`（12 条，在跑） |
| 三个 Python 包的验收 | `tests/providers/test_v04_providers.py`（19 条）、`tests/prep/test_v04_model_use.py`（9 条）、`tests/voice/test_v04_voice.py`（6 条），共 34 条，现在 skip |
| 许可 | `THIRD_PARTY_NOTICES.md`、`licenses/DeepTutor-LICENSE.txt`（DeepTutor `LICENSE` 原文） |
| 配置 | `.env.example`；`.gitignore` 加 `.env`；`scripts/check-names.py` 的范围加 `docs/V04-ARCH.md`、`.env.example` |

## 2 分工

**原则：只动自己名下的文件。要动别人的，写进自己的交接文档，不要直接改。** 契约、`app.py`、`prep/config.py`、`tutor/testing/**`、三份验收测试、`docs/V04-ARCH.md`、问答匹配器（`live/brain.py`、`apps/web/src/qaMatch.ts`、`qaNames.ts`）归负责人。觉得规格、接口或验收测试有错，写下来报给负责人，不要改测试凑数。

| 包 | 名下的文件 | 交接文档 |
|---|---|---|
| **providers** | `services/tutor/tutor/providers/**`（`base.py`、`presets.py` 只许加，不许改已有签名）；`services/tutor/tests/providers/test_providers_*.py`（自己加）；**Python 依赖**：`services/tutor/pyproject.toml`、根目录 `uv.lock`（加 `anthropic`、`openai`，阿里云镜像，版本钉死；三个 Python 包里只有你改依赖） | `docs/handoff/V04-providers.md` |
| **model-use** | `tutor/modelport/provider.py`（及新建的 `modelport/*.py`；`replay.py`、`fake.py` 不动）、`tutor/live/chain.py`、新建的 `tutor/live/answerer.py`、`tutor/live/board.py` 等、`tutor/prep/pipeline.py`、`prep/wiring.py`、`prep/toolchain.py`（加 `MemoKernel`）、`prep/prompts/**`、新建的 `prep/generate.py`；`tests/prep/test_model_use_*.py`（自己加） | `docs/handoff/V04-model-use.md` |
| **voice** | `tutor/tts/**`（`factory.py`、`timing.py` 的签名不改）、`tutor/voice/**`（`clips.py` 可改实现不改接口；`session.py` 的消息处理、`api.py` 的处理函数、`stt.py`、`asr.py`）；`apps/web/src/voice/**`、`apps/web/src/voiceBridge.ts`；`tests/voice/test_voice_*.py`、`apps/web/src/voice/*.test.ts`（自己加） | `docs/handoff/V04-voice.md` |
| **web-settings** | 新建的 `apps/web/src/settings/**`、`apps/web/src/App.tsx`（加 `/settings` 路由）、`Home.tsx`（入口）、`LessonPage.tsx`（只改「未配置模型」的提示，加去设置页的链接和备课进度的显示）、`app.css`（设置页的样式放在 `settings/settings.css` 也行）；`apps/web/e2e/settings.spec.ts` | `docs/handoff/V04-web-settings.md` |

都不许动：`packages/contracts/**`（要改契约，写给负责人）、`packages/board-script/**`、`packages/board-runtime/**`、`services/kernel/**`、`services/ingest/**`、`fixtures/**`、三份 `test_v04_*.py`。**不加任何 npm 依赖**；Python 依赖只有 providers 包加，而且只加 `anthropic`、`openai`。

每个包抄 DeepTutor 的代码时：文件第一行写来源行（`# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.`，TS 文件用 `//`），第二行写源路径和改了什么；在自己的交接文档里列出这些文件，**由负责人**统一加进 `THIRD_PARTY_NOTICES.md` 的表（避免四个包同时改一个文件）。不抄 DeepTutor 里 Codex OAuth、飞书 / 企业微信、`web/vendor/thinking-orbs/` 的代码（它们带别的 MIT 声明）。

## 3 包与包之间的接口（已定，不改签名）

```
                         ┌──────────── web-settings ────────────┐
                         │ /settings 页：REST（契约 contracts.settings）│
                         └───────┬───────────────────────┬──────┘
                                 │ /api/settings/*       │ /api/settings/voice*
                     providers ──┴── api.py              voice ── voice/api.py
                         │  ProviderHub                    │  make_tts / make_stt / AlignedTts
                         │  resolve · chat_client · tts() · stt() · aligner()
                         ▼                                 ▲  (hub 调 voice 的工厂造 TtsPort / SttPort)
                     model-use ── ProviderModel（备课）、LiveBrain（临场）── SessionClips ── voice 路由
```

### 3.1 providers → model-use、voice

- `ProviderHub.resolve(role) -> ResolvedRole | None`；`ResolvedRole{role, connection: ResolvedConnection, binding: RoleBinding, source}`，`label = "<连接 id>:<模型>"`。
- `ProviderHub.chat_client(conn) -> ChatClient`：`chat(ChatRequest) -> ChatResult`、`stream(ChatRequest) -> AsyncIterator[str]`、`aclose()`。`ChatRequest{model, system, messages: tuple[ChatMsg], max_tokens, effort, timeout_s, stop}`；`ChatMsg{role, text, images: tuple[ImagePart]}`。失败抛 `ProviderError{code, public, status, retry_after, detail}`。`effort` 由调用方给（answerer 用 `binding.effort or "low"`），客户端自己决定发不发（`ModelInfo.effort`）。
- `ProviderHub.tts() / stt() / aligner()`：hub 用 `tutor.tts.factory.make_tts(conn, binding)`、`tutor.voice.stt.make_stt(conn, binding)` 造，`tts()` 在 `align` 有模型时包一层 `AlignedTts`。函数内 import（voice 没写完时 hub 也能导入）。
- 测试替身：`tutor.testing.fakes.FakeHub`、`FakeChat`，和真 hub 的这一半接口一样。

### 3.2 voice → providers、model-use

- `make_tts(conn, binding) -> TtsPort`，`name = "<连接>:<模型>:<音色>"`；`make_stt(conn, binding) -> SttPort`，`name = "<连接>:<模型>"`；`SttPort.transcribe(audio, mime, *, language="zh", words=False) -> SttResult`。都抛 `ProviderError`（voice 包从 `tutor.providers` import 它）。
- `AlignedTts(inner, aligner, min_coverage=0.85)`：语义见 V04-ARCH §5.2；`TtsResult.timing` 标来源。
- `SessionClips.put(sid, utt_id, audio, mime) -> url`（已实现）：model-use 的 `LiveBrain` 往里放，voice 的路由往外取。
- 会话：`create_router(brain_factory, *, tts_name, path, stt)`，`stt` 是 `hub.stt`（每次 greet 调一次）。`utter` 帧和二进制帧的处理、`asr.final`、错误码 `asr_failed` / `asr_unavailable` / `audio_too_long` 归 voice。`Session.run` 现在用 `receive_text`，要改成 `receive()` 分文本和二进制；二进制帧只在刚收到 `utter` 之后接受，其他时候回 `error{bad_message}`。

### 3.3 model-use 的入口

- `ReplayFirst(replay, provider_model)`（新，放 `modelport/provider.py`，验收里 import 这个名字）：`ReplayModel` 认得的题直接重放，否则交给 `ProviderModel`。
- `default_deps(settings, tts=None, hub=None)`：有 hub 时 `model = ReplayFirst(...)`，`tts = hub.tts() or load_tts(...)`。
- `LiveBrain(lesson, hub, package_dir, clips)`、`brain_factory(lessons, hub, lessons_dir, clips)`：签名已定；`match` 返回分支 id、`"_fallback"` 或 `LIVE_QA`（`"_live"`）。`name` 在 answerer 有模型时是 `"replay+<label>"`。
- `prepare()` 发出的 `LessonState` 带 `progress`、`model`；失败的 `reason` 按 V04-ARCH §2.7。

### 3.4 web-settings 只认 REST

路径和载荷见 V04-ARCH §6.1，类型从 `@lt/contracts` import（`ProviderSettings`、`ConnectionIn`、`ConnectionView`、`DetectResult`、`RolesUpdate`、`TrialRequest`、`TrialResult`、`VoiceList`、`VoicePreviewRequest`、`TimingPreview`…）。后端没写完时：vitest 里给 `fetch` 打桩；手动看页面时起模拟服务（`scripts/py python -m tutor.testing.provider_mock --port 7871`）只能当「厂商」用，设置接口本身要等 providers 包。录一句试试用 voice 包的录音模块（`apps/web/src/voice/` 导出），它没写完时这一行先隐藏。

## 4 各包要做的事和验收

### 4.1 providers

写 `anthropic.py`、`openai_compat.py`、`discovery.py`、`store.py`、`errors.py`、`prefs.py`、`redact.py`，填 `hub.py` 和 `api.py`，删掉 `hub.STUB`。依赖：`anthropic`、`openai`（先在阿里云镜像上查可用的最新版本，钉死；`anthropic` 1.x 用 `httpx2`）。

```bash
scripts/py pytest services/tutor/tests/providers -q      # test_v04_providers.py 的 19 条不再 skip，全部通过；协议测试 12 条不能坏
```

验收覆盖：密钥文件 600 且只在文件里、视图和 JSON 里没有密钥和头的值；`***` 保留、`""` 清空；环境变量连接只读；Anthropic 探测翻两页、读 `capabilities`、带 `anthropic-version`；OpenAI 探测按名字分类（`whisper-1` 有 `stt_words`，`gpt-4o-transcribe` 没有）；404 / 401 / 429 / 500 / 连不上 / 坏地址的状态；列表不可用时手动加模型；角色优先级设置 > 环境 > 自动、清掉设置后回到环境、tts 不自动选；没有能力的模型不能指派；两种客户端的普通和流式；429、503 重试后成功，401 不重试且错误里没有密钥；流中途的错误事件、拒答。

另外自己测：`effort` 只在元数据说支持时发；`stream_options` / `max_completion_tokens` 被拒后的降级；日志过滤器；`/api/settings/*` 全部路由（`TestClient`）；试连对 tts / stt / align 的分派（调 voice 的工厂；voice 没写完时这几条先 skip）。

提醒：DeepTutor 的客户端是「失败时返回带 `finish_reason="error"` 的响应」，我们改成抛 `ProviderError`；SDK 的重试一律关掉；`AsyncAnthropic` 的 `base_url` 不要带 `/v1`。

### 4.2 model-use

写 `ProviderModel`、`ReplayFirst`、回答缓存；备课两步加修复循环（V04-ARCH §4.3）和 `PrepProgress`；`LiveBrain` 与 `live/answerer.py`（V04-ARCH §4.2：提示词、净化、拼接编译、数字核对、逐句 TTS 与烘焙、`SessionClips`）；五个提示词文件；`MemoKernel`；课程包里加 `material.json`、`meta.json`。删掉 `modelport/provider.STUB` 和 `live/chain.STUB`。

```bash
scripts/py pytest services/tutor/tests/prep -q            # test_v04_model_use.py 的 9 条不再 skip；原有的不能坏
scripts/py pytest services/tutor/tests/voice -q           # 会话层的老测试不能坏（LiveBrain 是 QaBrain 的子类）
```

验收覆盖：角色映射、没有模型时 `ModelNotConfigured`；未知题目第一次脚本编译不过、修一次后 `ready`，进度里有 `repair` 第 2 次、上限 ≥ 3，进度里没有题目原文，`LessonState.model = "conn:m"`；`ProviderError(auth)` → `reason = "model_auth"`；样例题不调模型；匹配不到的问题 → `_live`、回答编译过、槽位读成内核的读法、动作是 `fig.pulse`、句子 id 以 `qa.live` 开头、提示词里有事实表和当前段；写了来路不明的数（`7`）→ `_fallback`；命中的问题不调模型；模型失败 → `_fallback`。

另外自己测：净化器挡住 `stanza` / `fig` / `qa` 行；动作行出错只留讲稿；第二句数字不对时前一句已发、后面补 `_fallback`；`!fallback`；流式第一句先发；`vision` 的输入只作提示；真实编译器 + 内核（`test_integration.py` 的路子）跑一遍 p01 的临场回答，量编译耗时写进交接文档。

提醒：编译器的问答块规则见 MVP-ARCH §9.2（只许 pulse / mark / show / jot / meas）；规则 2 的汉字数词只给警告，临场回答要把落在拼接行号范围里的这类警告当失败（V04-ARCH §4.2）。`session.py` 的问题日志归 voice 包改。

### 4.3 voice

服务端：`tts/openai_compat.py`（`/audio/speech`）、`tts/factory.py`、`tts/timing.py`（对齐：两边的折叠、`align_words`、覆盖率）、`tts/wav.py`；按需的厂商适配器（百炼、豆包语音、MiniMax，**先查官方文档确认字级时间戳参数，在交接文档里写网址和日期**）；`voice/stt.py`（`/audio/transcriptions`，`words=True` 时 `verbose_json` + `timestamp_granularities[]=word`）；`session.py` 的 `utter` 处理和日志不记原文；`voice/api.py` 的音色列表、试听、时间轴预览、转写试用。页面：`voice/capture.ts`（AudioWorklet 录音、16 kHz、WAV 编码、断句）做成 `AsrHandle`；`VoiceClient` 按 `ready.stt` 选服务端识别或 Web Speech，`?asr=web` 强制后者；`SocketLike.send` 放宽。删掉 `tts/factory.STUB`、`tts/timing.STUB`、`voice/stt.STUB`。

```bash
scripts/py pytest services/tutor/tests/voice -q           # test_v04_voice.py 的 6 条不再 skip；原有的不能坏
pnpm --filter web test                                     # 页面侧的单测（自己加：录音的 WAV 编码、断句、utter 帧的顺序、asr.final → ask、退回 Web Speech）
```

验收覆盖：`/audio/speech` 出音频没有词；合成 → 用 `whisper-1` 转写对齐，`timing = "aligned"`、覆盖率 ≥ 0.85、时间单调、不超过时长，请求带 `verbose_json` 和 `word`；转写失败或转写的话对不上时不给词、句子照样有声；`gpt-4o-transcribe` 普通转写可以、要词就报错；鉴权失败是 `ProviderError(auth)` 且不含密钥；`anthropic` 连接没有语音。

另外自己测：会话的 `utter` → 二进制 → `asr.final` → 页面发 `ask`（用 `FakeHub(stt=…)` 或模拟服务）；超长 / 超大 / 没有 `utter` 的二进制帧；音频不落盘（测试里检查临时目录为空）；`ready.stt`。

### 4.4 web-settings

`/settings` 页（V04-ARCH §6.2）：连接列表与表单（预设、密钥框留空不改、环境变量连接只读）、探测与模型表（能力标签、手动加模型和改能力）、试连、六个角色的选择（来源、理由、恢复自动）、tts 的音色和试听与时间轴预览、stt 的「录一句试试」；首页和「未配置模型」提示的入口；课程页显示备课进度（`LessonState.progress`）。界面全中文，不加 npm 依赖。

```bash
pnpm -r --if-present typecheck
pnpm --filter web test                                     # settings/*.test.tsx（自己写：渲染、表单的掩码语义、角色下拉只列有能力的模型、错误显示 code 对应的中文）
pnpm --filter web test:e2e settings.spec.ts                # 需要 tutor 在跑；没跑时 skip（照 demo.spec.ts 的做法）
```

提醒：DeepTutor 的设置页是 Next.js + Tailwind + lucide + i18next，只照着它的交互写，不 import、不抄样式依赖；抄了逻辑的文件同样写来源行。在浏览器里看页面时用非默认端口（`pnpm --filter web exec vite --port <端口>`，代理目标改成你起的 tutor 端口）和临时数据目录；另一个项目的 vite 在 3000 端口，别动它；只按 PID 停自己起的进程。

## 5 负责人这一轮动过的文件

| 文件 | 改了什么 |
|---|---|
| `packages/contracts/contracts/{settings(新),session,rest,ports,__init__,gen}.py`、`schema/*.json`、`ts/index.ts` | §1 表里的契约；重新生成 |
| `packages/contracts/tests/test_contracts_v04.py` | 新 |
| `services/tutor/tutor/providers/*`（新） | 类型、预设、hub 和路由的桩 |
| `services/tutor/tutor/{tts/factory,tts/timing,voice/stt,voice/api,voice/clips}.py`（新） | 语音的接口和桩；`clips.py` 已实现 |
| `services/tutor/tutor/voice/session.py` | `Session` / `create_router` 多一个 `stt` 参数，`ready.stt` |
| `services/tutor/tutor/{modelport/__init__,modelport/provider(新),live/chain(新),prep/wiring,prep/config,app}.py` | §1 表 |
| `services/tutor/tutor/testing/*`（新） | 模拟服务、fixture、替身 |
| `services/tutor/tests/providers/*`（新）、`tests/prep/test_v04_model_use.py`、`tests/voice/test_v04_voice.py`（新）；`tests/prep/conftest.py`、`tests/voice/conftest.py`（末尾加一行 import fixture） | 验收与协议测试 |
| `services/tutor/tutor/prep/prompts/README.md`（新） | 提示词的文件约定 |
| `THIRD_PARTY_NOTICES.md`、`licenses/DeepTutor-LICENSE.txt`、`.env.example`（新）；`.gitignore`；`scripts/check-names.py` | §1 表 |
| `docs/V04-ARCH.md`、本文（新）；`README.md` | 规格、交接；README 加了 v0.4 一节和文档链接 |

## 6 缺口

- 三个 Python 包的 34 条验收没有被任何实现跑过，可能有和规格对不上的地方；web-settings 的验收由那个包自己写。
- 只有模拟服务，没有真实调用；国内厂商的兼容差异、字级时间戳的厂商参数、中文对齐的效果都没有实测（V04-ARCH §10）。
- 模拟服务的对话流式分块格式没能对着官方页面核（页面没取到），按通行格式和 DeepTutor 的解析器写的。
- `presets.py` 的基址抄自 DeepTutor，没有复核。
- 设置接口没有鉴权（只绑 127.0.0.1）。
- 题目会发给第三方模型；面向学生之前要有告知和同意的界面（不在本轮范围）。
- `THIRD_PARTY_NOTICES.md` 只记了负责人这一轮写的两个文件；各包抄的文件由负责人在联调时补进去。
