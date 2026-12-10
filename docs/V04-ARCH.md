# v0.4 架构：接上大模型和语音模型

日期：2026-12-10。基线 v0.3（HEAD `59ca22d`）。用户的话：「按照 Anthropic API 和 OpenAI 兼容接口来做，模型要能自动探测，用户手动改，也要支持语音模型」，并且「DeepTutor 这个项目大量代码很值得用和照抄」。

本文是规格；分工、接口和验收在 [`docs/handoff/V04-DESIGN.md`](handoff/V04-DESIGN.md)。凡与 MVP-ARCH §6、§9 冲突处以本文为准：§9「暂不配置模型」到 v0.4 解除，但**没有配置任何模型时，整个服务的行为和 v0.3 一字不差**（手写课程重放、问答分支、edge-tts、浏览器 Web Speech）。

本机没有任何 API 密钥。本轮所有验证都对着本地的协议模拟服务（§8.1）；真实服务的冒烟测试只在用户以后设了环境变量时才跑（§8.4）。

## 0 决定

1. **两种连接，不是一个厂商一种。** 连接只有两种线路协议：`anthropic`（Anthropic Messages API）和 `openai`（OpenAI 兼容接口，`base_url` 任意）。DeepSeek、通义（DashScope 兼容模式）、硅基流动、Moonshot、智谱、豆包方舟、MiniMax、本机 vLLM / Ollama 都是 `openai`；能讲 Anthropic Messages 的国内网关是 `anthropic`。厂商只是「预设」：填好表单的默认值。
2. **`base_url` 一律可改。** 中国大陆连不上 `api.anthropic.com`，所以 `anthropic` 连接最常见的用法是填一个兼容网关的地址。
3. **模型自动探测，人可以改。** 加连接后调一次 `GET …/models`，按元数据和模型名给每个模型分能力（chat、vision、tts、stt、stt_words、embedding、image_gen），再按偏好表给每个角色选一个默认模型。人可以加列表里没有的模型、改能力、给每个角色指定模型。优先级：**设置文件 > 环境变量 > 自动默认**。
4. **六个角色**：`lesson_writer`（备课写脚本）、`answerer`（临场回答）、`vision`（读题图，可选）、`tts`、`stt`（学生的提问）、`align`（给没有字级时间戳的语音对时间）。
5. **用官方 SDK**：`anthropic`（Apache-2.0，2.19.0 的元数据；原先这里误写成 MIT）和 `openai`（Apache-2.0）的 Python SDK，都关掉 SDK 自带重试，由我们统一重试。不用 LiteLLM（MVP-ARCH §0 第 9 条）。语音接口和模型探测用已有的 `httpx`。
6. **大量照抄 DeepTutor**（Apache-2.0）：provider 内核、厂商表、模型探测与能力分类、密钥掩码、语音适配器、设置页的交互。逐文件对照见 §3；每个抄来的文件开头写来源行，`THIRD_PARTY_NOTICES.md` 记账。
7. **模型的输出不可信。** 讲稿和板书里的每个数仍然只能来自内核槽位；模型写的脚本必须过编译器的全部规则，临场回答也一样（把回答拼成脚本里的一个 `qa` 块再编译，§4.2）。查不清来路的数，整段回答降级成 `_fallback`。
8. **字级时间三级**：语音引擎自带的时间戳 > 用带字级时间戳的识别模型把合成的音频转写一遍对齐 > 按字数插值。
9. **服务端识别**：浏览器录一句话（沿用现有的 VAD / 能量门限断句），整句 WAV 走会话 WebSocket 发给服务端，服务端调 `/audio/transcriptions`，回 `asr.final`，页面再走原来的 `ask{via:"speech"}`。Web Speech 只留作没有配 stt 时的退路。
10. **密钥只在服务端**：存在数据目录下的设置文件里（权限 600，`data/` 本来就不入库），任何接口返回和日志里都只有「已设置」和 `***`。

## 1 范围

做：§2 provider 层、§4 两处用模型（临场回答、未知题目的备课）、§5 语音（TTS 适配器、字级时间对齐、服务端识别、浏览器录音）、§6 设置接口和设置页、§8 模拟服务与测试。

不做：流式识别（WebSocket 实时 ASR）、实时语音模型（Realtime API）、工具调用、多轮对话记忆落盘、多用户与登录、计费与用量统计、Embedding / RAG、Bedrock / Vertex / Azure 专用客户端、OAuth 登录的厂商（DeepTutor 里的 Codex、Copilot、CodeBuddy）、自动换模型的回退链。

## 2 provider 层

### 2.1 位置

放在 tutor 服务里：`services/tutor/tutor/providers/`。不另起 uv 工作区成员（少一份锁文件改动；只有 tutor 用它）。

| 文件 | 内容 | 状态 |
|---|---|---|
| `base.py` | `ResolvedConnection`、`ResolvedRole`、`ChatMsg`、`ImagePart`、`ChatRequest`、`ChatResult`、`ChatClient`（协议）、`ProviderError`、`ROLE_CAPS`、`REQUEST_ROLE`、重试表 | 设计已定，已写 |
| `presets.py` | 厂商预设（契约 `Preset`） | 已写 |
| `hub.py` | `ProviderHub`：解析角色、给出客户端 / TTS / STT、设置的增删改 | 接口已定，桩 |
| `api.py` | `/api/settings/*` | 路由已定，桩（501） |
| `anthropic.py`、`openai_compat.py` | 两个 `ChatClient` | 待写 |
| `discovery.py` | 探测与能力分类 | 待写 |
| `store.py` | 设置文件读写、掩码与还原、环境变量连接 | 待写 |
| `errors.py` | SDK 异常与 HTTP 状态 → `ProviderError` | 待写 |
| `prefs.py` | 自动默认的偏好表 | 待写 |
| `redact.py` | 日志脱敏过滤器 | 待写 |

### 2.2 连接

契约 `contracts.ConnectionIn`（写）/ `ConnectionView`（读），在 `packages/contracts/contracts/settings.py`。

| 字段 | 说明 |
|---|---|
| `id` | 服务端生成：`conn-<8 位十六进制>`；环境变量连接固定为 `env-anthropic`、`env-openai`、`env-llm` |
| `kind` | `anthropic` \| `openai` |
| `base_url` | `anthropic`：服务根，SDK 自己加 `/v1/messages`，用户填了结尾的 `/v1` 就去掉（照 DeepTutor 的处理）。`openai`：原样，到 `/v1` 为止（DeepSeek 可以不带 `/v1`）；用户贴了完整的 `…/chat/completions`、`/audio/speech` 等，去掉这段后缀（DeepTutor `provider_probe` 的后缀表） |
| `api_key` / `key_env` | 密钥直接存，或者指一个环境变量名（`key_env` 优先）。写入时缺省或 `"***"` 表示不变，`""` 表示清空 |
| `headers` | 额外请求头（网关常用）。值按密钥对待：只存、不回显 |
| `api_version` | `anthropic`：`anthropic-version` 头，缺省 `2023-06-01`（网关普遍认这个；官方已有 `2026-10-21`，它对所有模型拒收 `temperature`，我们本来就不发） |
| `preset` | 预设 id；语音适配器按它分派（§5.1） |
| `models` | 人工改动：加模型（列表里没有的）、改能力、隐藏 |
| `enabled` | 停用的连接不参与自动默认 |

鉴权头：`anthropic` 用 `x-api-key` + `anthropic-version`；`openai` 用 `Authorization: Bearer`。不做 Azure 的 `api-key` 头（DeepTutor 有，不需要）。

预设（`presets.py`，基址抄自 DeepTutor 的 `provider_registry.PROVIDERS`，没有逐个复核）：Anthropic、Anthropic 兼容网关、OpenAI、DeepSeek、百炼（DashScope 兼容模式）、硅基流动、Moonshot、智谱、火山方舟、MiniMax（国内站 `api.minimaxi.com`）、千帆、Ollama、vLLM、其他 OpenAI 兼容地址。

### 2.3 设置文件、环境变量、密钥

- 文件：`Settings.providers_file`，默认 `<data>/settings/providers.json`，`LT_PROVIDERS_FILE` 可改。目录权限 700、文件 600；写入走「临时文件 → fsync → `os.replace`」（照抄 DeepTutor `ModelCatalogService.save`）。`data/` 在 `.gitignore` 里；`.env` 也加进去了，`.env.example` 入库。
- 格式：`{"version": 1, "connections": [...], "roles": {"answerer": RoleBinding, ...}, "detected": {"<conn id>": {"at": ISO, "models": [ModelInfo]}}}`。探测结果单独存（环境变量连接也要存），连接本身只存人写的东西。
- 读出：`ConnectionView` 没有任何密钥字段，`headers` 的值一律 `"***"`；`key_set`、`key_source`（settings / env / none）告诉页面有没有密钥。写入时按 DeepTutor 的 `restore_catalog_secrets` 规则把 `"***"` 还原成存着的值。
- 环境变量（全部可选，见 `.env.example`）：

| 变量 | 作用 |
|---|---|
| `ANTHROPIC_API_KEY`（`ANTHROPIC_BASE_URL`） | 连接 `env-anthropic` |
| `OPENAI_API_KEY`（`OPENAI_BASE_URL`） | 连接 `env-openai` |
| `LT_LLM_KIND`、`LT_LLM_BASE_URL`、`LT_LLM_API_KEY` | 连接 `env-llm`（任意厂商） |
| `LT_ROLE_<ROLE>` | `"<连接 id>:<模型>"`；tts 可写 `"<连接>:<模型>:<音色>"` |
| `LT_PROVIDERS_FILE` | 设置文件位置 |

环境变量连接在设置页只读（`origin: "env"`）。设置文件里的角色选择指向一个已经删掉的连接时，这一项作废，退回环境变量 / 自动，并在 `RoleState.reason` 里写明。

- 日志：`redact.py` 给 `tutor` 的 logger 装一个过滤器，把已知的密钥串和 `Bearer …`、`x-api-key: …` 换成 `***`。上游的响应体不进日志（可能回显密钥或题目），只记状态码和错误码（DeepTutor `provider_probe` 的做法）。

### 2.4 探测与能力分类

`hub.detect(conn_id) -> DetectResult`。只读、不计费、不改别的设置。

- 地址：`anthropic` → `GET {base}/v1/models`，按 `has_more` / `last_id` 用 `after_id` 翻页（[官方文档](https://platform.claude.com/docs/en/api/models-list)，2026-12-10 查）。`openai` → `GET {base}/models`；`has_more` / `last_id` 也照翻（DeepTutor 的循环）；百炼官方主机改走原生目录 `…/api/v1/models?page_no=&page_size=`（带能力元数据），Ollama 走 `/api/tags`（都抄 DeepTutor `discovery_request`）。最多 30 页，超时 20 秒。
- 状态（DeepTutor 的分类改成我们的错误码）：200 且认得出列表 → `ok`；401 → `auth`；403 → `forbidden`；404 / 405 / 501 或返回的不是列表 → `unsupported`（这个端点不给列表，请手动加模型）；429 → `rate_limited`；其他非 200 → `server`；超时 → `timeout`；连不上 → `unreachable`；URL 不合法（非 http/https、带用户名密码、端口不对）→ `invalid_url`。`message` 是写给人的中文，不含上游原文。
- 能力分类（每个模型一个 `caps` 集合和一个 `evidence`）：
  1. **元数据**（`evidence: "metadata"`）：Anthropic 的模型对象有 `capabilities`：每个模型都有 `chat`，`image_input.supported` → `vision`，`effort.supported` → `ModelInfo.effort`，`max_input_tokens` / `max_tokens` 照抄。OpenRouter 的 `architecture.output_modalities`、百炼原生目录的 `capabilities`（`TG`、`TTS`、`ASR` …）用 DeepTutor 的 `model_services` 读。
  2. **模型名**（`evidence: "name"`，元数据没有时）：

  | 能力 | 名字规则（不分大小写） |
  |---|---|
  | `tts` | `tts`、`speech`（不含 `-to-text`）、`cosyvoice`、`sambert`、`t2a`、`fish-?speech`、`speech-0`、`speech-02` |
  | `stt` | `whisper`、`transcribe`、`asr`、`paraformer`、`sensevoice`、`funasr` |
  | `stt_words` | 只有 `whisper`（官方文档：`timestamp_granularities` 要 `verbose_json`，`gpt-4o-transcribe` / `gpt-4o-mini-transcribe` 只出 `json`）；本机 whisper 服务是否支持要靠试连（§2.8）确认 |
  | `embedding` | `embed`、`bge-`、`e5-`、`gte-`、`m3e` |
  | `image_gen` | `dall-e`、`gpt-image`、`flux`、`stable-diffusion`、`sdxl`、`wanx`、`cogview`、`seedream`、`kolors` |
  | `vision`（另加 `chat`） | `-vl`、`vl-`、`vision`、`qvq`、`gpt-4o`、`gpt-4.1`、`gpt-5`、`claude-`、`gemini`、`glm-4v`、`glm-4.\dv`、`internvl`、`minicpm-v`、`llava`（DeepTutor `capabilities.MODEL_OVERRIDES` 的视觉表） |
  | `chat` | 以上都不是（也不含 `rerank`、`moderation`）的模型 |
  3. **人改的**（`evidence: "user"`）：`ConnectionIn.models[].caps` 覆盖前两者；`source: "manual"` 的模型只来自人。

### 2.5 角色与默认

| 角色 | 需要的能力 | 用在哪 | 自动默认 |
|---|---|---|---|
| `lesson_writer` | chat | 备课：题目 → 场景 → 脚本，修复循环 | 偏好表第一项 |
| `answerer` | chat | 匹配不到问答分支时的临场回答 | 和 `lesson_writer` 同一个模型，`effort: "low"`（同一个强模型调低档，往往比换小模型好，也省一份缓存） |
| `vision` | vision | 读题图（可选） | `lesson_writer` 的模型有 `vision` 就用它，否则第一个有 `vision` 的模型 |
| `tts` | tts | 讲稿和临场回答的语音 | **不自动选**：没设就是 `LT_TTS`（edge-tts）。付费语音由人来选 |
| `stt` | stt | 学生的提问 | 第一个有 `stt` 的模型（有 `stt_words` 的不优先） |
| `align` | stt_words | 给没有字级时间戳的语音对时间 | 只有 `tts` 设了、而且那个引擎不出时间戳时才自动选第一个有 `stt_words` 的模型 |

偏好表（`prefs.py`，按序匹配模型 id，先比较已启用的设置连接，再比较环境变量连接）：`claude-opus-5-5` → `claude-opus-*` → `claude-sonnet-*` → `claude-*` → `deepseek-*`（`reasoner` / `v\d` 优先于 `chat`）→ `qwen3?-max*` → `kimi-k*` → `glm-[45]*` → `gpt-5*` → `gpt-4o*` → 其他 `chat` 模型（列表顺序）。`RoleState.reason` 写选中的理由（「自动：Anthropic 连接上最强的模型」）。

FIX4 更正：偏好表加了 `gpt-6*`（排在 `gpt-5*` 前；`gpt-5` / `gpt-5-mini` 2026-12-11 停用，见 OpenAI 弃用表）、`qwen-plus/turbo/flash`、`doubao`、`moonshot`、`gemini` 等；`-pro` / `-codex` / `-search` / `-realtime` / `-audio` / `-tts` 这类不算偏好；**不再按列表顺序兜底**：一个模型都不在偏好表里时不自动选，原因里请人手动选。`answerer` 自动选时避开只会推理的模型（`deepseek-reasoner`、`*-r1`、`o1/o3/o4`、`qwq`、`thinking`），同一连接上有普通对话模型就用它。名字分类加了反例：`realtime`、视频、`audio` 模型什么角色都不给；`asr` / `paraformer` 算 stt；`tao-8k` 算向量模型。

指定的模型没有该角色要的能力时 `assign` 报 `ValueError`（REST 400）；能力是人改过的就以人为准。

### 2.6 ProviderHub 与两个客户端

`ProviderHub`（`hub.py`，接口已定）：

```python
hub = ProviderHub.from_settings(settings)       # app.state.providers
hub.resolve(role) -> ResolvedRole | None         # 设置 > 环境 > 自动；None 时调用方退回 v0.3 的行为
hub.chat_client(conn) -> ChatClient              # 每个连接缓存一个；连接一改就关掉重建
hub.tts() / hub.stt() / hub.aligner()            # TtsPort / SttPort | None（由 voice 包的工厂造）
hub.view() / upsert() / delete() / detect() / assign()   # 设置接口
```

`ChatClient`（`base.py`）：`chat(req) -> ChatResult`、`stream(req) -> AsyncIterator[str]`、`aclose()`。只做文字和图片输入，不做工具调用。两个实现都：SDK 的 `max_retries=0`，由我们按 DeepTutor `LLMProvider._call_with_retry` 的规则重试（408 / 429 / 5xx / 529、超时、连接错误；1、2、4 秒；`retry-after` 不超过 10 秒时照它等）；**流式只在第一个增量之前重试**，之后出错直接抛；失败一律抛 `ProviderError`（DeepTutor 是返回 `finish_reason="error"` 的响应，这里改成异常）。

**Anthropic**（`anthropic.py`，改自 DeepTutor `AnthropicProvider`）：`AsyncAnthropic(api_key, base_url, default_headers, max_retries=0)`；`system` 走顶层字段；图片转成 `{"type":"image","source":{"type":"base64",…}}`；连续同角色的消息合并（照抄 `_merge_consecutive`）。

- 不发 `temperature`（Opus 5.5 和 2026-10-21 版本都会 400）。
- 不发 `thinking`：Opus 5.5 不许关，缺省就是自适应。`effort` 只在 `ModelInfo.effort` 为真时放进 `output_config`，兼容网关一般不认这个字段，所以元数据不明时不发。
- 不预填 assistant（4.6 以后的模型都 400）。
- 流式：读原始事件，`content_block_delta` 里 `text_delta` 的文字往外给，`thinking_delta` / `signature_delta` 丢掉；`error` 事件（如 `overloaded_error`）→ `ProviderError(code="server")`；`message_delta.stop_reason == "refusal"` → `ProviderError(code="refused")`；空闲 90 秒没有事件算超时（DeepTutor 的空闲守卫）。事件顺序见[流式文档](https://platform.claude.com/docs/en/build-with-claude/streaming)（2026-12-10 查）。
- 默认模型 id 只出现在偏好表和 `.env.example`：`claude-opus-5-5`。
- 不抄：提示缓存的断点预算（我们的系统提示短；以后备课用长速查表时再开顶层 `cache_control`）、工具相关、思考块回放、`json_repair`。

**OpenAI 兼容**（`openai_compat.py`，改自 DeepTutor `OpenAICompatProvider`）：`AsyncOpenAI(api_key or "no-key", base_url, default_headers, max_retries=0)`；只走 `chat.completions`（不走 Responses API）；`system` 作为第一条消息；图片用 `image_url` 的 data URL。

- `max_tokens`；遇到「请用 `max_completion_tokens`」的 400 换参数重试一次并记住（DeepTutor 的 `supports_max_completion_tokens`）。
- 不发 `temperature` 给 `gpt-5*`、`o1/o3/o4*`、`kimi*`（DeepTutor 的 `_supports_temperature` 与 `model_overrides`）；别的模型发 0.3。
- 流式：`stream_options: {"include_usage": true}`，被 400 拒了就去掉重试一次并记住；`delta.content` 往外给，`reasoning_content` / `reasoning` 丢掉；`finish_reason == "content_filter"` → `refused`；`length` → `ChatResult.finish = "length"`。
- 不抄：key pool、Responses API 熔断、工具参数修补、按厂商注入 thinking 参数（`reasoning_params`）。

依赖：`anthropic`、`openai` 两个包由 providers 包加进 `services/tutor/pyproject.toml`，从阿里云镜像装，版本钉死并更新 `uv.lock`。`anthropic` 1.x 依赖 `httpx2`（主环境里已有 2.18.0）。都不是 GPL / AGPL。

### 2.7 错误映射

| 来源 | `ProviderError.code` | 给人看的话（例） | 备课的 `LessonState.reason` | 临场 |
|---|---|---|---|---|
| 401 / `AuthenticationError` | `auth` | 密钥无效或已过期 | `model_auth` | `_fallback` |
| 403 / `PermissionDeniedError` | `forbidden` | 这个密钥没有用这个模型或这个地区的权限 | `model_auth` | `_fallback` |
| 404（对话） / `NotFoundError` | `not_found` | 连接上没有这个模型 | `model_error` | `_fallback` |
| 429 / `RateLimitError` | `rate_limited`；正文有 `insufficient_quota` / `Arrearage` 时 `quota` | 请求太多 / 额度用完 | `model_rate_limited` | `_fallback` |
| 超时（`APITimeoutError`、`TimeoutError`） | `timeout` | 模型响应超时 | `model_timeout` | `_fallback` |
| 连接失败（`APIConnectionError`、`ConnectError`） | `unreachable` | 连不上这个地址 | `model_unreachable` | `_fallback` |
| 400 且是上下文太长 | `context_too_long` | 题目材料太长 | `model_error` | `_fallback` |
| 其他 400 | `bad_request` | 请求被拒绝（参数不被接受） | `model_error` | `_fallback` |
| 5xx、529、流里的 `error` 事件 | `server` | 服务暂时不可用 | `model_error` | `_fallback` |
| `refusal` / `content_filter` | `refused` | 模型拒绝回答 | `model_error` | `_fallback` |
| 返回体读不懂 | `invalid_response` | 返回的内容格式不对 | `model_error` | `_fallback` |
| 角色没有模型 | （`ModelNotConfigured`） | 未配置大模型 | `model_not_configured`（v0.3 原样） | `_fallback` |

`ProviderError.public` 只放应用自己写的中文；`detail` 放脱敏后的诊断，只进 debug 日志。分类先看 SDK 异常类名（不 import SDK，照 DeepTutor `error_mapping._class_named`），再看状态码，最后看消息里的关键词。

### 2.8 试连（健康检查）

- `POST /api/settings/probe`（表单还没存）和 `POST …/connections/{id}/detect`：只调 `GET models`，不计费。
- `POST …/connections/{id}/test {role, model}`：**一次小的计费调用，只在用户点按钮时发**。chat 角色发「请只回答一个字：好」，`max_tokens` 16；`vision` 附一张 8×8 的纯色 PNG 问颜色；`tts` 合成「你好」并返回时长；`stt` / `align` 先用这个连接的 tts（没有就用 edge-tts，再没有就用 `fixtures` 里的一段音频）合成一句已知的话再转写，`align` 还要求返回字级时间戳。结果 `TrialResult{ok, code, latency_ms, message, sample}`。
- 服务启动时不发任何请求。设置里有连接但从没探测过时，第一次 `resolve` 在后台探测一次（10 秒超时），结果写回设置文件。

## 3 从 DeepTutor 抄什么

来源：本机 `/Users/…/Projects/DeepTutor`（HKUDS/DeepTutor 1.6.15，Apache-2.0，`LICENSE` 原文已复制到 `licenses/DeepTutor-LICENSE.txt`；没有 NOTICE 文件）。每个抄来或改写的文件第一行：

```
# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
```

下一行写 DeepTutor 的源路径和「改了什么」，并在 `THIRD_PARTY_NOTICES.md` 的表里加一行。DeepTutor 自己的 `THIRD_PARTY_NOTICES.md` 里的三项（CSSwitch、Hermes Agent、thinking-orbs，都是 MIT）对应 Codex OAuth、飞书 / 企业微信机器人和 `web/vendor/thinking-orbs/`，这些**一律不抄**；谁抄了就要把对应的 MIT 声明一起带上。

| DeepTutor 源 | → live-tutor | 取 | 丢 |
|---|---|---|---|
| `services/llm/provider_core/base.py` | `providers/base.py`（已写）、两个客户端 | 接口形状、瞬时错误判定（状态码、消息关键词、`retry-after`）、1/2/4 秒重试、空内容清洗 | 工具调用、图片失败退回纯文本、metrics |
| `services/llm/provider_core/anthropic_provider.py` | `providers/anthropic.py` | 消息转换、图片块、同角色合并、`/v1` 去尾、流式事件循环与空闲守卫、usage 换算、错误体提取 | 思考块回放、缓存断点、工具、`provider_response_state` |
| `services/llm/provider_core/openai_compat_provider.py` | `providers/openai_compat.py` | 客户端构造、消息清洗、`max_tokens` / `max_completion_tokens`、温度规则、流式分块解析（去掉推理文字）、错误体提取 | Responses API、key pool、工具调用累积、熔断 |
| `services/llm/exceptions.py`、`error_mapping.py` | `providers/base.py`（`ProviderError`）、`providers/errors.py` | 错误分类、`retry_after_seconds` | 类层次（合成一个带 `code` 的类） |
| `services/llm/capabilities.py`（`MODEL_OVERRIDES` 视觉表） | `providers/discovery.py` | 按名字判断视觉的前缀表 | 其余能力表 |
| `services/llm/utils.py`（`build_auth_headers`、`collect_model_names`、`sanitize_url`） | `providers/discovery.py` | 三个函数（鉴权头去掉 Azure） | 其余 |
| `services/provider_registry.py` | `providers/presets.py`（已写） | 厂商名和默认基址 | 路由、别名、wire_api |
| `services/settings/provider_probe.py` | `providers/discovery.py` | `probe_provider` 整体（改用 httpx）、`discovery_request`、`model_services`、`detect_capabilities`、状态分类、不回显上游正文 | 搜索服务探测、aiohttp |
| `services/config/model_catalog.py` | `providers/store.py` | 原子写、`CATALOG_SECRET_MASK` 掩码与还原、连接 id 生成 | 多服务目录结构、多用户路径、embedding 特例 |
| `api/routers/settings.py`（`test-provider`、`fetch-models`） | `providers/api.py` | 「表单里的 `***` 用存着的密钥补上」的流程、报错不回显 | 其余几十个路由 |
| `services/voice/base.py` | `tts/base.py`（扩充）、`voice/stt.py` | `join_audio_path`、`normalize_stt_content_type`、超时包装、错误类的公开文案 | Markdown → 语音的清洗（我们的讲稿本来就是纯文字） |
| `services/voice/config.py` | `tts/openai_compat.py` 内 | `TTSConfig` / `STTConfig` 的字段 | 鉴权方式里的 Azure / Token |
| `services/voice/adapters/openai_compat.py` | `tts/openai_compat.py`、`voice/stt.py` | `/audio/speech`、`/audio/transcriptions`（multipart）、格式表、`verbose_json` 退回 | OpenRouter 聊天音频；**另加** `timestamp_granularities[]=word` 与 `words` 解析 |
| `services/voice/adapters/dashscope.py`、`volcengine.py`、`minimax.py` | `tts/vendor_dashscope.py` 等（voice 包按需） | 原生接口的请求与错误处理 | 和字级时间戳无关的分支 |
| `services/voice/discovery.py` | `voice/api.py`（音色列表） | MiniMax、百炼的音色查询与「不猜音色」原则 | edge 以外的猜测 |
| `services/voice/audio.py`（`pcm_to_wav`） | `tts/wav.py` | PCM → WAV | ffmpeg 转码（我们只收 WAV） |
| `web/components/settings/ConnectionsEditor.tsx`、`AddProviderPanel.tsx`、`ProviderModelDiscovery`、`ModelTestPanel.tsx`、`VoicePreviewPanel.tsx` | `apps/web/src/settings/*`（照着写，不 import） | 交互：预设填表、密钥框「留空不改」、探测按钮与能力标签、试连状态、试听文本框（换选择就作废旧音频、释放 object URL） | Next.js、Tailwind、lucide、i18next（我们没有这些依赖，界面中文写死） |
| `services/voice/speech_text.py` | 不抄 | — | 它把 LaTeX 念成英文；我们的读法来自内核的 `reader_zh` |

## 4 模型怎么用

### 4.1 ModelPort 适配器

`ModelPort` 接口不变（`complete` / `stream`）。`ModelRequest` 加了两样（已改，`tutor/modelport/__init__.py`）：`role` 多一个 `"vision"`，`Msg.images`（题目照片），`prompt`（`"<提示词名>@v<版本>"`，进缓存键）。

```
ReplayFirst(ReplayModel, ProviderModel(hub))
  └ 题目和某个样例是同一道题（problem_key 相等）→ 重放手写脚本，不调模型（v0.3 原样）
  └ 否则 → ProviderModel：REQUEST_ROLE 映射角色 → hub.resolve → ChatClient
           没有模型 → ModelNotConfigured（备课报 model_not_configured，和 v0.3 一样）
```

`ProviderModel` 的回答按 `sha256(连接:模型 + prompt + 请求内容)` 缓存到 `<data>/cache/model/`（MVP-ARCH §6）；`role="live"` 不缓存。`LessonState.model` 写「replay」或「连接:模型」。

### 4.2 临场回答

```
问题 ──QaBrain.match──▶ 命中 ───────────────────────────────▶ 播预制分支（不调模型）
                       └ 落空 ─▶ answerer 没有 ─────────────▶ _fallback（v0.3 原样）
                                └ 有 ─▶ ruling.qa = "_live"，页面先播垫话
                                        提示词（live@v1）→ 流式 → 逐句：
                                        净化 → 拼进脚本编译 → 数字核对 → TTS → bake → live.utt
                                        任何一步失败 ─▶ 停，补播 _fallback
```

- **提示词输入**（全部中文，`prep/prompts/live.v1.md`）：题目原文；内核事实表（每个槽位的名字、读法、LaTeX，断言的名字、状态、读法，来自课程包的 `kernel.json`）；实体清单（图上的点、线、面、物质、个体…）；被打断那一段的脚本原文和播到的那一句；板面上已经出现的东西（按 `Pos` 把课程里时间早于这一点的 `fig.show` / `jot` / `meas` 列出来）；最近三轮问答（只在会话内存里）；学生的话。
- **输出格式**：1–3 句呈现层脚本，只许 `> ` 讲稿行和 `@n pulse|mark|show|jot|meas …` 动作行；数一律写槽位（`{=F.be}`、`{?F.c1}`），不许写数字；答不了就只输出一行 `!fallback`。
- **净化**：逐行检查，只留匹配上面两种形式的行；出现 `stanza`、`qa`、`fig`、`lesson`、`use` 等任何别的行，整段作废（防止模型借回答注入新的块）。每句讲稿不超过 120 字。
- **编译**：把句子拼成课程包 `script.bs` 末尾的一个 `qa live<轮次>` 块（触发短语随便写一个，不参与匹配），用课程包里的材料（`material.json`，备课时写进包里）和一个按场景缓存的内核（`MemoKernel`：`evaluate` 结果按场景 JSON 缓存；`holds` 照常算）整体编译，`strict=True`，然后从结果里取出这个 `qa` 的句子。编译器的规则对它全部生效：实体存在、关系先验证、数字出处、公式内无中文、只许呈现层动作。这样不用给编译器加「片段模式」。动作行出错：去掉这句的动作行、只留讲稿重编一次；讲稿本身出错：失败。
- **数字核对**：规则 2 的错误，以及落在拼接行号范围内的「汉字数词对不上任何值」的警告，在临场回答里都算失败。失败发生在第一句：整段换成 `_fallback`；发生在后面的句子：前面已发的句子留着，停下来补播 `_fallback`。
- **句子 id 与音频**：编译器给的 id 是 `qa.live<轮次>.u<n>`（以 `qa.` 开头，会话层本来就不把它当作续播点）。逐句用 `hub.tts()`（没有就用 v0.3 的 edge-tts / 无声）合成、`boardscript.bake_utt` 烘焙，音频放进 `SessionClips`（内存，按会话），`Utt.audio = "/api/sessions/<sid>/audio/<utt>.mp3"`（绝对路径，播放器的 `resolveUrl` 原样使用）。会话结束时清掉。
- **流式分句**：每收到下一个 `> ` 行或流结束就处理前一句；第一句出来就发，不等全段。延迟目标：垫话 0.3 秒内，第一句 4 秒内 [估计，未实测]。
- **日志**：只记「轮次、命中方式、模型、句数、降级原因」，不记问题和回答原文（未成年人的数据，§7）。
- `ready.model`：`"replay"` 或 `"replay+<连接>:<模型>"`。

### 4.3 未知题目的备课

```
ocr ─▶ [vision] ─▶ fig（lesson_writer, fig@v1）─▶ 编译模型层 + 内核求值 ─┐ 出错：repair@v1，最多 3 轮
                                                                         ▼
                 script（lesson_writer, script@v1，带内核事实表和实体清单）─▶ 编译全稿 ─┐ 出错：repair@v1，最多 3 轮
                                                                                       ▼
                                                                            tts ─▶ [align] ─▶ bake ─▶ ready
```

- 两步走（MVP-ARCH §6）：先只要 `fig` 块，编译、求值，内核报错带行号发回去修；通过以后把事实表、实体清单交给第二步写 `stanza` 和 `qa`（含 `_fallback`、`_filler`），再编译，修。每步最多 3 次修复，最后一次对 `check` 不符宽松处理（v0.3 的做法）。
- `vision`（可选）：上传的是图片且 `vision` 角色有模型时，把原图和 OCR 文本一起给它，要「逐行校对后的题目文字」和「题图的文字描述」；校对文字只用来提示模型，锚点和引文仍以 OCR 索引为准（规则 4 不变）。
- 例子：从 `fixtures/scripts/*.bs` 里选同一种图的那一节课；图的种类第一步由模型在 `fig` 行里写出来，选例子用关键词猜（立体几何 / 函数 / 方程式 / 系谱 / 分子），猜不出就给 p01。
- 进度：`LessonState.progress = PrepProgress{step, attempt, max_attempts, detail}`；`detail` 是第一条诊断的前 200 字，不含题目原文。`LessonStatus` 的取值不变（页面老代码照常工作）。
- 课程包多两个文件：`material.json`（`MaterialDetail`，临场编译要用）、`meta.json`（`{"model": …, "prompts": {…}, "tts": …, "align": …}`）。
- 模型写的脚本和手写的一视同仁：规则不放宽，编译不过就是 `script_error`，不会出现「先讲着再说」的课。

### 4.4 提示词

放在 `services/tutor/tutor/prep/prompts/`，文件名 `<名字>.v<版本>.md`，改意思就加新版本（README 在那个目录里）。五个：`fig`、`script`、`repair`、`live`、`vision`。系统提示的结构：角色 → 输出格式（只许输出脚本）→ 速查表（模板、构造子、度量、动词、槽位写法，从文法和内核的白名单生成，不手抄）→ 硬规则（§4.1 的六条加 v0.2、v0.3 的补充）→ 一个例子。

### 4.5 不信任模型的输出

模型的输出只进三个地方：编译器（脚本）、净化器（临场回答，再进编译器）、`vision` 的文字（只作提示）。没有一处直接到达学生：每个数来自内核，每个引文对得上材料，每个关系有证明，失败就降级。模型输出不进日志。

FIX4 收紧：备课时规则 2 的汉字数词告警对模型写的脚本算错误，进修复循环，修不掉这一步就失败；扫描先做 NFKC（⑦、７、² 算数字），并认大写数字（叁、玖）、廿 / 卅、罗马数字、英文数词。临场回答比课程更严（`live/strict.py`）：一切裸数都不许说（题目原文里的也不行）、「等于」后面必须是槽位、「垂直 / 平行 / 直角 / 相等 / 全等…」只能出现在带 `{?F.x}` 槽位的句子里、不许说选哪个选项；不过关就整段换成中性的「这个问题我先记下，我们接着往下讲。」（手写课的 `_fallback` 说「需要接入大模型」，接了模型时不再播它）。写课一步的 `max_tokens` 是 32000（Opus 5.5 的思考也算在里面），流式请求；到了上限（`stop_reason: max_tokens` / `finish_reason: length`）是单独的错误 `truncated` → `model_truncated`，不进修复循环。学生的话进提示词前把 `<`、`>` 换成全角、去掉控制字符、限 300 字。

## 5 语音

### 5.1 TTS

`tutor.tts.factory.make_tts(conn, binding) -> TtsPort`（接口已定）：

| 连接 | 适配器 | 字级时间 |
|---|---|---|
| `openai`（任意厂商） | `POST {base}/audio/speech`，`{model, input, voice, response_format: "mp3", speed}`（[官方参考](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create)，2026-12-10 查；`input` 最多 4096 字） | 没有 → §5.2 对齐 |
| `preset == "dashscope"` 且模型是 `cosyvoice-*` | 百炼原生语音合成（改自 DeepTutor `DashScopeTTSAdapter`；它用 HTTP 接口，字级时间戳在 WebSocket 接口的 `word_timestamp_enabled` 里 [未验证，要查文档]） | 有则用 |
| `preset == "volcengine"` | 豆包语音 V3（改自 DeepTutor `VolcengineTTSAdapter`，SSE；时间戳参数 [未验证]） | 有则用 |
| `preset == "minimax"` | `t2a_v2`（改自 DeepTutor `MiniMaxTTSAdapter`；`subtitle_enable` 给的是句级还是字级 [未验证]） | 有则用 |
| 没设 `tts` 角色 | edge-tts（v0.3 原样，`LT_TTS`） | 有 |
| `anthropic` | 没有语音接口，报错 | — |

`name` = `"<连接>:<模型>:<音色>"`，它是 TTS 缓存键的一部分。格式：要 mp3（现有的 `mp3_duration_ms` 能算时长）；只给 PCM 的引擎包成 WAV（`pcm_to_wav`）。合成失败抛 `TtsUnavailable`，备课的「全有或全无」规则（v0.3）不变。

### 5.2 字级时间

`tutor.tts.timing.AlignedTts(inner, aligner)`（接口已定）：

1. 引擎给了词：原样用，`TtsResult.timing = "engine"`。
2. 没给、`align` 角色有模型：把这句的音频交给 `aligner.transcribe(audio, mime, words=True)`（`response_format=verbose_json`、`timestamp_granularities[]=word`，[官方参考](https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create)，2026-12-10 查：只有 `whisper-1` 给 `words`）。转写的词和讲稿两边都先做同样的折叠（全半角、阿拉伯数字 ↔ 汉字读法、字母大小写、去标点），再用现有的 `align_words` 对到讲稿的字上；覆盖率 ≥ 0.85 才用，`timing = "aligned"`。FIX4 起覆盖率按转写里逐字对上的字算（`timing.matched_share`，不再按两个对上的字之间的整段算），另外还要：词数够、时间单调、词铺满音频的 60% 以上、每字 30–1500 毫秒、零时长的词不超过三成（`timing.judge_alignment`，设置页预览用同一个判断）。
3. 否则不给词，`bake` 按字数插值。识别失败不让句子失败。

**模型退役（FIX4 #10，[OpenAI 弃用表](https://developers.openai.com/api/docs/deprecations)，2026-12-10 查）**：`tts-1` / `tts-1-hd` / `gpt-4o-mini-tts` 2027-01-06 停用，官方替代只有 Realtime API 的 `gpt-realtime-2.1-mini`（本项目还不支持 Realtime，届时用别家 `/audio/speech`、MiniMax 或 `LT_TTS=edge`）；`whisper-1` / `gpt-4o-transcribe` / `gpt-4o-mini-transcribe` 2027-02-26 停用，替代 `gpt-transcribe`（stt 可用；文档没说它给不给 `verbose_json` 的字级时间，按「试一次」处理）。`whisper-1` 停用后的对齐计划：百炼录音文件识别（paraformer）有字级时间戳，做成第二种 `aligner`（DashScope 原生异步接口，提交 → 轮询 → 取 `words[].begin_time/end_time`），接口参数要先查官方文档再做；在那之前没有对齐模型时按字数插值，课照样能上。

对齐只在备课时跑（每句多一次识别调用，结果和音频一起进 TTS 缓存；缓存键带上对齐模型名）。临场回答不对齐（会多一秒延迟），引擎没有时间戳时用插值。设置页的「时间轴预览」（`/api/settings/voice/timing`）显示一句话的词、来源和覆盖率。

### 5.3 服务端识别

```
页面                                                   tutor
listening 开始 ─ 录音（16 kHz 单声道 PCM16）
  断句：现有 RMS 门限 / Silero（vad=1）静音 800 ms；最长 15 秒；按钮再按一次结束
  ─ utter{id, mime:"audio/wav", rate, ms, bytes} ─▶
  ─ 二进制帧（WAV，≤ 1 MB）────────────────────────▶  stt.transcribe(...)（内存里，不落盘）
                                       ◀─ asr.final{id, text}   或 error{asr_failed | asr_unavailable | audio_too_long}
  onFinal(text) → ask{text, via:"speech"}（v0.3 原路：回声判定、裁决、回答）
```

- 会话协商：`ready.stt` 有值（`"<连接>:<模型>"`）时页面用服务端识别，`greet.caps.asr = "server"`；没有就退回 Web Speech（`caps.asr = "speech"`），都没有就只能打字。`?asr=web` 强制用 Web Speech。
- 页面侧写成和 `speech.ts` 一样的 `AsrHandle`（`start` / `abort`，回调 `onInterim` / `onFinal` / `onEnd`），状态机 `machine.ts` 不改。`SocketLike.send` 放宽成 `string | ArrayBuffer`。录音用 AudioWorklet（降采样到 16 kHz），编码 WAV 在浏览器里做，服务端不需要 ffmpeg。
- `asr.final` 的文字为空：页面按「没听到」处理（现有的重试两次、然后提示打字）。
- 识别用 `stt` 角色，`language` 缺省 `zh`。OpenAI 兼容的走 `/audio/transcriptions` multipart（改自 DeepTutor `OpenAICompatSTTAdapter`）；百炼原生 Paraformer 走它的 WebSocket（DeepTutor 已有，要 aiohttp，环境里有）。
- 回声判定照旧在 `ask` 上做。

### 5.4 临场回答的音频

`SessionClips`（`tutor/voice/clips.py`，已写）：内存里按会话存，最多 200 段 / 64 MB，先进先出；`GET /api/sessions/{sid}/audio/{name}`（已写）取，`Cache-Control: no-store`。这是老师的声音，不是学生的。

## 6 设置接口与设置页

### 6.1 REST

全部在 tutor（7860），经 Vite 代理到页面。契约在 `contracts.settings`，TS 类型已生成。

| 方法 | 路径 | 请求 → 回答 | 包 |
|---|---|---|---|
| GET | `/api/settings/providers` | → `ProviderSettings` | providers |
| POST | `/api/settings/connections` | `ConnectionIn` → `ConnectionView` | providers |
| PUT | `/api/settings/connections/{id}` | `ConnectionIn` → `ConnectionView` | providers |
| DELETE | `/api/settings/connections/{id}` | → 204（环境变量连接 409） | providers |
| POST | `/api/settings/connections/{id}/detect` | → `DetectResult` | providers |
| POST | `/api/settings/connections/{id}/test` | `TrialRequest` → `TrialResult` | providers（tts / stt 调 voice 的工厂） |
| POST | `/api/settings/probe[?connection=<id>]` | `ConnectionIn` → `DetectResult`（不存；带 `connection` 时表单里的 `***` 用这个连接存着的密钥和头补上） | providers |
| PUT | `/api/settings/roles` | `RolesUpdate` → `ProviderSettings` | providers |
| GET | `/api/settings/voices?connection=&model=` | → `VoiceList` | voice |
| POST | `/api/settings/voice/preview` | `VoicePreviewRequest` → 音频 | voice |
| POST | `/api/settings/voice/timing` | `VoicePreviewRequest` → `TimingPreview` | voice |
| POST | `/api/settings/voice/transcribe` | multipart（≤ 1 MB）→ `{text, words}` | voice |
| GET | `/api/sessions/{sid}/audio/{name}` | → 音频 | voice（已写） |

错误：校验错误 422（FastAPI 默认）；业务错误 400 / 404 / 409，`{"detail": "<中文>"}`；上游失败不用 5xx，而是 200 的 `DetectResult` / `TrialResult` 里带 `code`。本服务只监听 127.0.0.1，设置接口没有登录（§7）。

### 6.2 设置页 `/settings`

React 19 + Vite（不引入新依赖），从首页和「未配置模型」的提示进入。三块：

1. **连接**：列表（名字、种类、地址、密钥状态、模型数、上次探测时间、错误）；「添加连接」先选预设（填好种类、地址、密钥变量名和一行提示），再填密钥；密钥框留空表示不改（显示「已保存」）；保存后自动探测一次。环境变量连接只读、标「来自环境变量」。
2. **模型**：每个连接下的模型表，能力用标签显示（来源：元数据 / 名字 / 手动），可改能力、加模型、隐藏；「探测」「试连」按钮显示状态和耗时。
3. **角色**：六行，每行显示当前模型和来源（设置 / 环境变量 / 自动 / 无）和理由，下拉里只列有对应能力的模型，可「恢复自动」。tts 行带音色下拉（`/voices`；拿不到就手填）、语速、试听（文本框 + 播放；换了选择就作废旧音频并释放 object URL，照 DeepTutor `VoicePreviewPanel`）和「时间轴预览」；stt 行带「录一句试试」（用 §5.3 的录音模块，结果只显示，不存）。

## 7 隐私与安全

- 密钥：只在服务端；设置文件 600；`ConnectionView` 没有密钥字段；日志过滤器；上游响应体不回显、不记录；`ResolvedConnection` 的 `repr` 不含密钥。
- 学生是未成年人：录音只在内存里过一遍，转写完就丢，不落盘、不记日志；转写文字只在会话内存（`history`）里，会话结束就没了；日志里不记问题原文（v0.3 的 `session.py` 现在会把问题写进 info 日志，voice 包要改成只记长度）。设置页的「录一句试试」同样不存。
- 发给模型的东西：题目、课程脚本、学生的话。不发学生身份信息（本来也没有）。
- 设置接口无鉴权：服务只绑 127.0.0.1；绑别的地址之前要先加鉴权（列为缺口）。FIX4 起 `tutor.guard.LocalOnly` 挡 DNS 重绑定：`Host` 只认 127.0.0.1 / localhost / ::1（加 `LT_ALLOWED_HOSTS`），会改东西的请求和 WebSocket 带了别处的 `Origin` 就拒绝。
- 已存的密钥只发给保存时的那个主机（FIX4）：改了接口地址的协议、主机或端口，又没填新密钥，旧密钥和自定义头的值丢掉；探测时临时换地址也不带已存的密钥。`key_env` 只能是 `XXX_API_KEY` 这样的名字，不能借它读别的环境变量。
- 依赖许可：`anthropic` 2.19.0（Apache-2.0）、`openai` 3.66.0（Apache-2.0），连带 docstring-parser（MIT）、jiter（MIT）、sniffio（MIT 或 Apache-2.0）；不引入 GPL / AGPL 的客户端库。edge-tts（LGPL-3）照旧只在服务端原样使用。

## 8 测试

### 8.1 协议模拟服务（已写）

`tutor.testing.provider_mock`：一个 FastAPI 应用，两个前缀：`/anthropic`（`GET /v1/models` 翻页带 `capabilities`；`POST /v1/messages` 普通和流式，事件顺序照官方文档；错误体 `{"type":"error","error":{…}}`；对 Opus 5 系拒收 `temperature`）、`/openai/v1`（`/models`、`/chat/completions` 普通和流式、`/audio/speech`、`/audio/transcriptions` 的 `json` / `text` / `verbose_json` + `words`）。行为由 `MockConfig` 控制：回答（字符串或函数）、按路径注入的失败序列（如 `[429, 529]`）、流中途的 `error` 事件、拒答、列表接口强制状态、分页大小。每个请求记进 `cfg.log`（不记密钥）。合成的语音是静音，但记住「音频哈希 → 文字」，转写这段音频时返回原文并给出均匀的字级时间，所以「合成 → 对齐」可以离线测。

pytest：`from tutor.testing.fixtures import mock_server, provider_mock`（每次测试重置配置，整个会话一个服务，端口由系统分配）。手动：`scripts/py python -m tutor.testing.provider_mock --port 7871`，在设置页里加连接，地址填 `http://127.0.0.1:7871/openai/v1`，密钥 `lt-mock-key`（不是真密钥）。

`tutor.testing.fakes`：`FakeHub` / `FakeChat`，model-use 包不等 providers 包就能测。

### 8.2 契约测试

- `packages/contracts/tests/test_contracts_v04.py`（在跑）：视图没有密钥字段、写入模型的掩码语义、`ProviderSettings` 对得上 schema、`utter` / `asr.final` / `ClientCaps.asr = "server"`、`PrepProgress`、`TtsResult.timing`。
- `services/tutor/tests/providers/test_mock_protocol.py`（在跑，12 条）：模拟服务的线路格式对得上官方文档。

### 8.3 各包的验收（桩换掉以前 skip）

`tests/providers/test_v04_providers.py`、`tests/prep/test_v04_model_use.py`、`tests/voice/test_v04_voice.py`；web-settings 包写 `apps/web/src/settings/*.test.tsx`（vitest + jsdom，`fetch` 打桩）和 `apps/web/e2e/settings.spec.ts`。端到端（联调时）：起模拟服务（7871）、tutor（非默认端口、临时数据目录）、页面，在设置页加两个连接、探测、选角色，然后上传一道没有手写脚本的题，模拟服务按提示词回 p01 的脚本 → 课程 `ready`；在课上问一个匹配不到的问题 → 收到模型回答的 `live.utt`；录一句话 → `asr.final`。

### 8.4 真实服务冒烟（可选）

`LT_LIVE_SMOKE=1` 并设了 `LT_LIVE_ANTHROPIC_KEY`（可加 `LT_LIVE_ANTHROPIC_BASE_URL`、`LT_LIVE_ANTHROPIC_MODEL`）或 `LT_LIVE_OPENAI_KEY`（`LT_LIVE_OPENAI_BASE_URL`、`LT_LIVE_OPENAI_MODEL`）时才跑，否则 skip（fixture `live_env`）。每条只做最小的调用：探测、一次 16 token 的对话、一次流式、（有语音模型时）合成一句再转写。会计费。

## 9 命名

- `scripts/check-names.py` 的检查范围加了本文和 `.env.example`。抄 DeepTutor 的代码时同样要过名表检查；名表里有一些常见英文词（例如契约里本想用的一个「备注」字段名就撞上了，改成了 `hint`），撞上了就改名，不加豁免。
- 新的保留名：问答 id `_live`（`ruling.qa`，表示回答来自模型）；拼接用的 `qa live<轮次>`；句子 id `qa.live<轮次>.u<n>`。
- 新契约名：`ConnectionIn`、`ConnectionView`、`ModelInfo`、`ModelOverride`、`DetectResult`、`RoleBinding`、`RoleState`、`RoleAssign`、`RolesUpdate`、`Preset`、`ProviderSettings`、`TrialRequest`、`TrialResult`、`VoiceInfo`、`VoiceList`、`VoicePreviewRequest`、`TimingPreview`、`WordTime`、`PrepProgress`、`Utter`、`SttResult`、`SttPort`；别名 `ConnKind`、`Capability`、`Role`、`RoleSource`、`ProviderErrorCode`、`CapEvidence`。`Test…` 开头的名字不用（pytest 会当成测试类）。

## 10 没有验证的和风险

- **没有真实调用过任何一家服务**，只对过模拟服务。兼容网关、各国内厂商对 `stream_options`、`max_completion_tokens`、`effort`、图片输入、`verbose_json` 的支持各不相同，§2.6 的「被拒就去掉重试一次并记住」是为此准备的，但没有实测。
- 预设的基址抄自 DeepTutor，没有逐个复核；MiniMax 国内站的地址来自 DeepTutor 的注释。
- 百炼 CosyVoice、豆包语音、MiniMax 的字级时间戳参数没有查文档（§5.1 标了 [未验证]）；做之前要查官方文档并在交接文档里写明网址和日期。
- 中文的字级对齐：Whisper 对中文给的「词」是一个字还是几个字、数字是不是写成阿拉伯数字，没有实测；0.85 的覆盖率门槛是估的。
- 临场回答的延迟（垫话之后第一句 4 秒内）是估计。拼接编译每句要重新编译整份脚本（内核结果有缓存），p01 的编译时间要量。
- 模型写脚本的成功率完全未知：六节手写课的语法和规则对模型来说很重，修复 3 轮可能不够；`fig` 和 `script` 两步的提示词要靠真实模型调。
- 题目文字会发给第三方模型服务；面向学生使用前需要告知并取得同意（这是产品层面的事，本轮没有界面）。
- 设置接口没有鉴权，只能本机使用。

## 11 引用的文档

| 内容 | 网址 | 查阅日期 |
|---|---|---|
| Anthropic 列模型 | https://platform.claude.com/docs/en/api/models-list | 2026-12-10 |
| Anthropic 流式事件 | https://platform.claude.com/docs/en/build-with-claude/streaming | 2026-12-10 |
| OpenAI 语音合成 | https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create | 2026-12-10 |
| OpenAI 语音转写（字级时间戳只在 `whisper-1` 的 `verbose_json`） | https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create | 2026-12-10 |
| OpenAI 对话流式分块 | https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create | 本轮没能取到（请求中断）；分块格式按通行写法与 DeepTutor 的解析器 |
| DeepTutor 源码 | 本机 `Projects/DeepTutor`，1.6.15，commit `2f1cfecfc` | 2026-12-10 |
