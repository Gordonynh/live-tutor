# V04-providers 交接：provider 层

2026-12-10。规格见 [`docs/V04-ARCH.md`](../V04-ARCH.md) §2、§6.1；分工见 [`V04-DESIGN.md`](V04-DESIGN.md) §2、§4.1。本轮没有 git 写操作；没有用任何真实密钥、没有注册账号、没有读 DeepTutor 的 `data/` 和 `.env`；没有起长驻服务（测试里的模拟服务由 pytest 起停，端口由系统分配）。

## 1 做了什么

`hub.STUB = False`。没有任何连接时六个角色都解析为 None，服务和 v0.3 一样（已用 `create_app` + 临时数据目录核对：`GET /api/settings/providers` 六个角色都是 `none`，数据目录里没有写任何文件）。

| 文件 | 内容 | 来源 |
|---|---|---|
| `services/tutor/tutor/providers/errors.py`（新） | SDK 异常 / HTTP 状态 / 流里的 `error` 事件 → `ProviderError`；中文 `PUBLIC` 文案；`retry-after` 解析；`call_with_retry`（1、2、4 秒，`retry-after` ≤ 10 秒照它等） | 改自 DeepTutor `services/llm/error_mapping.py`、`provider_core/base.py` |
| `providers/discovery.py`（新） | URL 校验与规整、鉴权头、`discovery_request`（Anthropic 翻页、Ollama `/api/tags`、百炼原生目录、OpenRouter）、`probe`、`model_services`、按名字分能力、`merge_models` | 改自 DeepTutor `services/settings/provider_probe.py`、`services/llm/utils.py`、`services/llm/capabilities.py` |
| `providers/store.py`（新） | 设置文件（目录 700、文件 600、临时文件 → fsync → `os.replace`）、`***` 掩码还原、`conn-<8 位十六进制>`、环境变量连接 | 改自 DeepTutor `services/config/model_catalog.py` |
| `providers/anthropic.py`（新） | `AnthropicChat`：普通、流式（原始事件、空闲 90 秒守卫）、图片块、同角色合并、`effort` 只在元数据支持时发 | 改自 DeepTutor `provider_core/anthropic_provider.py` |
| `providers/openai_compat.py`（新） | `OpenAICompatChat`：普通、流式、温度规则、`max_completion_tokens` / `stream_options` / `temperature` 被拒后换参数重试一次并按模型记住 | 改自 DeepTutor `provider_core/openai_compat_provider.py`、`services/provider_registry.py`（Kimi 温度） |
| `providers/api.py`（填） | 八个 `/api/settings/*` 路由 | 改自 DeepTutor `api/routers/settings.py`（`***` 用存着的密钥补、报错不回显） |
| `providers/prefs.py`（新） | 偏好表、`best_chat`、`first_with` | 自写 |
| `providers/redact.py`（新） | 日志脱敏：包一层 `logging` 的 record factory，所有 logger 的记录在创建时就把已登记的密钥和 `Bearer …` / `x-api-key: …` / `sk-…` 换成 `***`（含异常堆栈） | 自写 |
| `providers/hub.py`（填） | `ProviderHub`：解析、客户端缓存、语音端口、视图、增删改、探测、角色、试连 | 自写 |
| `providers/__init__.py` | 只改了文件说明 | — |
| `services/tutor/pyproject.toml`、`uv.lock` | 加 `anthropic==2.19.0`、`openai==3.66.0`（阿里云镜像上当天最新）；连带新增 `docstring-parser 0.18.0`（MIT）、`jiter 0.19.0`（MIT）、`sniffio 1.3.1`（MIT/Apache-2.0）；`opentelemetry-api` 锁文件里原来就有 | — |
| `services/tutor/tests/providers/test_providers_{units,clients,api,live}.py`（新） | 见 §4 | — |

主环境装依赖用的是 `uv add --no-sync --package tutor …` 然后 `uv sync --inexact --frozen`（只加不删）。

**许可**：`anthropic` 2.19.0 的 METADATA 写的是 Apache-2.0（规格 §2.6 / §7 写的是 MIT，请负责人改正 README 的依赖许可表）；`openai` 3.66.0 是 Apache-2.0。都不是 GPL / AGPL。

**请负责人加进 `THIRD_PARTY_NOTICES.md` 表里的行**（文件头都已写来源行和改动说明）：

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/providers/errors.py` | `deeptutor/services/llm/error_mapping.py`, `deeptutor/services/llm/provider_core/base.py` | error classification by SDK class name and status, Retry-After parsing, transient retry loop |
| `services/tutor/tutor/providers/discovery.py` | `deeptutor/services/settings/provider_probe.py`, `deeptutor/services/llm/utils.py`, `deeptutor/services/llm/capabilities.py` | model listing probe, discovery URLs, metadata classification, auth headers, vision name prefixes |
| `services/tutor/tutor/providers/store.py` | `deeptutor/services/config/model_catalog.py` | atomic settings write, secret mask and restore, connection ids |
| `services/tutor/tutor/providers/anthropic.py` | `deeptutor/services/llm/provider_core/anthropic_provider.py` | client construction, message and image conversion, turn merging, streamed event loop with idle guard |
| `services/tutor/tutor/providers/openai_compat.py` | `deeptutor/services/llm/provider_core/openai_compat_provider.py`, `deeptutor/services/provider_registry.py` | client construction, message sanitising, temperature and max_completion_tokens rules, stream chunk parsing |
| `services/tutor/tutor/providers/api.py` | `deeptutor/api/routers/settings.py` | masked-key restore for unsaved forms, no upstream text in errors |

没有抄 CSSwitch / Hermes / thinking-orbs 对应的部分，不需要额外的 MIT 声明。

## 2 行为要点（给 model-use、voice、web-settings）

### 2.1 解析

- 优先级：设置文件 > `LT_ROLE_<ROLE>` > 自动。设置里的选择指向的连接不存在、已停用、或模型（已知时）没有该能力：这一项作废，`RoleState.reason` 写「设置里的选择作废：…」，退回环境变量 / 自动。环境变量的选择同样检查。
- 自动：`lesson_writer` 按偏好表（`prefs.py`；先比偏好序，同序时设置连接先于环境变量连接）；`answerer` 同一个模型、`effort="low"`；`vision` 先看备课模型能不能读图，否则第一个有 `vision` 的；`stt` 第一个有 `stt` 的（只看 `openai` 连接）；`align` 只在 `tts` 有模型、且那个连接的预设不是 `dashscope` / `volcengine` / `minimax`（这三家的原生语音可能自带字级时间）时，选第一个有 `stt_words` 的；`tts` 从不自动选。
- 第一次 `resolve` 时，从没探测过的已启用连接会在后台各探测一次（10 秒），结果写回设置文件；只在有事件循环时发生。服务启动时不发请求。
- `hub.tts()` / `stt()` / `aligner()` 用 voice 包的 `make_tts` / `make_stt` 造，按「角色 + 连接 + 绑定」缓存（`stt()` 每次 greet 调用，不会每次新建）；工厂抛 `NotImplementedError` 或 `ProviderError` 时返回 None（退回 v0.3 的路）。`tts()` 在 `align` 有模型时包 `AlignedTts`。

### 2.2 两个客户端

- SDK 的 `max_retries=0`；密钥一律显式传（空的就传 `"no-key"`），`base_url` 一律显式传：这样 Anthropic SDK 2.x 不会去读环境变量里的密钥或磁盘上的 profile（它的凭据查找顺序里有这两样）。
- 重试只针对 `ProviderError.transient`（`rate_limited`、`timeout`、`unreachable`、`server`）；`retry-after` 超过 10 秒时不等、直接抛（调用方降级，不让临场回答卡住）。流式只在第一个增量之前重试。
- Anthropic：不发 `temperature`、`thinking`、预填；`effort` 只在探测到的 `ModelInfo.effort is True` 时放进 `output_config`（没探测过的连接不发）。`refusal` → `ProviderError(refused)`；`max_tokens` → `finish="length"`。`api_version` 作为 `anthropic-version` 头，缺省 `2023-06-01`。
- OpenAI 兼容：`temperature=0.3`，`gpt-5*`、`o1/o3/o4*`、`kimi*`、`k3*` 不发；`effort` 只在元数据说支持时作为 `reasoning_effort` 发（OpenAI 兼容的列表没有这种元数据，所以实际上不发）；空的 `system` 不发。三种参数被拒（400 正文里提到 `max_completion_tokens` / `stream_options` / `temperature`）时换参数重试一次，并按模型记在客户端里。
- 地址不合法时，两个客户端的每次调用都抛 `ProviderError(invalid_url)`，不去连。

### 2.3 REST（给 web-settings）

和 V04-ARCH §6.1 一致，补充：

- `POST /api/settings/connections` 回 200（不是 201）+ `ConnectionView`。
- `POST /api/settings/probe?connection=<id>`：编辑已有连接时带上它的 id，表单里的 `***`（密钥和头）用存着的值补；不带时 `***` 当作没有密钥。什么都不存。
- 400：角色绑定不合法（连接不存在 / 停用、模型没有该能力、Anthropic 连接配语音、`speed` 不在 0.5–2）；`detail` 是中文。404：没有这个连接。409：改 / 删环境变量连接。
- 探测失败时保留上一次成功的模型列表，`ConnectionView.last_error` 写错误码；成功时清掉。
- `ConnectionView.models` 是「探测结果 + 人工改动」合并后的列表，**隐藏的模型不出现**。`PUT` 时 `models` 是整份人工改动表（覆盖），页面要从视图重建它：`source="manual"` 的是人加的，`evidence="user"` 的是人改过能力的。隐藏的模型从视图里看不到，所以页面没法把隐藏表原样带回（见 §5 第 1 条）。
- 试连：chat 角色发「请只回答一个字：好」（`max_tokens` 16，不带 system）；`vision` 附 8×8 纯色 PNG；`tts` 合成「你好」；`stt` / `align` 先用这个连接自己的 tts 模型（没有就用 edge-tts）合成一句已知的话再转写，`align` 要求返回字级时间戳。Anthropic 连接试语音角色回 `code="unsupported"`。

## 3 和规格的出入

- `retry-after` > 10 秒：规格只说「不超过 10 秒时照它等」，没说超过怎么办；这里选择不重试直接抛。
- `assign` 对列表里没有的模型放行（能力未知），只拒绝「已知且没有该能力」的模型；否则环境变量连接（不能加人工模型）在列表接口不可用时就没法指派。
- `LT_ROLE_<ROLE>` 的解析：第一个 `:` 前是连接 id，其后是模型；`tts` 再从右边切一个 `:` 作音色（所以 Ollama 那种带 `:` 的模型名在 `tts` 上会被误切，其他角色没问题）。
- 环境变量连接：`ANTHROPIC_API_KEY` / `OPENAI_API_KEY` 存在才建 `env-anthropic` / `env-openai`（单有 `ANTHROPIC_BASE_URL` 不建：本机就只有这个变量）；`env-llm` 以 `LT_LLM_BASE_URL` 存在为准，密钥可以为空（本机 Ollama）。

## 4 测试（都实际跑过）

```bash
scripts/py pytest services/tutor/tests/providers -q -rs
# 116 passed, 2 skipped（test_providers_live.py：没有 LT_LIVE_SMOKE=1）
```

| 文件 | 条数 | 内容 |
|---|---|---|
| `test_v04_providers.py`（负责人的验收） | 19 | 全部通过，未改 |
| `test_mock_protocol.py`（负责人的） | 12 | 全部通过 |
| `test_providers_units.py` | 61 | URL 校验与规整、各家探测地址、按名字分能力（27 个模型名）、Anthropic / OpenRouter / 百炼元数据、人工改动合并、状态码 → 错误码（15 例）、SDK 异常类名与流内错误事件、`retry-after`、重试循环、脱敏（含异常堆栈）、偏好表顺序 |
| `test_providers_clients.py` | 12 | `effort` 只在元数据支持时发；Anthropic 的头、版本、图片、同角色合并、日志里没有密钥；流式只在第一个增量前重试；拒答；`retry-after` 过长不等；坏地址 / 连不上；OpenAI 温度规则与图片；流式带 `include_usage`；`content_filter`；401 不重试且不含密钥；**另起一个本地服务模拟三种参数被拒**（模拟服务没有这种行为）：换参数重试并记住、推理文字不进正文；客户端缓存与连接一改就重建 |
| `test_providers_api.py` | 12 | `TestClient` 走完全部路由：增改删、掩码进出、422 / 404 / 409 / 400、环境变量连接只读、`probe` 不存且能用 `?connection=` 补密钥、角色设置与清除、试连的 chat / vision / 错误 / Anthropic 语音；试连 tts / stt / align（voice 包已经落地，这条实际跑了，没有 skip）；删连接后角色作废有理由、重启后状态还在；自动选 answerer / vision / stt、停用连接退出自动；`LT_ROLE_TTS` 带音色；后台探测只发一次；没有连接时一切为 None 且不写文件 |
| `test_providers_live.py` | 2 | 真实服务冒烟（探测、16 token 对话、流式），没有 `LT_LIVE_SMOKE=1` 时 skip |

名表：`scripts/py python scripts/check-names.py` 对 provider 包的文件没有命中（写代码时撞上过一次表里的词，按提示改了名）。

`pnpm test`（2026-12-10 最后一次）：退出码 1，**失败都不在 provider 包**，没有去修：

- 名表 10 处命中（都不在 provider 包）：`docs/handoff/V04-web-settings.md` 第 80 行（web-settings 包），`services/tutor/tutor/prep/generate.py`（167、169、170、223、228 行）和 `prep/pipeline.py`（301、312、316 行）里一个名表里的词（提示建议改成 remark / jot），归 model-use 包；`packages/contracts/tests/test_name_guard.py` 因此也失败。
- `services/tutor/tests/prep/test_v04_model_use.py::test_an_untraceable_number_downgrades_to_the_fallback`（model-use 包，进行中）。
- `services/tutor/tests/voice/test_v04_voice.py::test_alignment_failure_or_mismatch_leaves_words_empty`（voice 包，进行中）。
- 其余：Python 3856 条中 3853 通过；ingest 41 通过；typecheck 通过；board-runtime vitest 154 通过；web vitest 88 通过；契约新鲜。

## 5 缺口与要负责人决定的

1. **契约缺口**：`ConnectionView` 不返回人工改动表，`ModelInfo` 没有 `hidden` 字段，所以页面无法显示、也无法在 `PUT` 时原样带回「已隐藏」的模型（一次保存就会把隐藏取消掉）。建议给 `ModelInfo` 加 `hidden: bool = False`，视图里保留隐藏的模型但标出来；hub 这边改动很小（`merge_models` 不再丢弃，`_candidates` 跳过 hidden）。
2. 没有调用过任何真实服务。各家对 `stream_options`、`max_completion_tokens`、`temperature` 的拒绝措辞只按 OpenAI 的写法匹配关键词，国内厂商的实际措辞没核对；拒绝的措辞对不上时就会直接报 `bad_request`。
3. `presets.py` 的基址没有复核（沿用负责人的说明）。
4. Anthropic 兼容网关列模型时如果没有 `capabilities`，就按名字分类，`effort` 未知，不发。
5. `ProviderHub` 在内存里缓存设置文件，进程外改文件要重启才生效。
6. 设置接口没有鉴权，服务只能绑 127.0.0.1（V04-ARCH §7）。
7. 规格 §2.6 / §7 说 `anthropic` 是 MIT，实际 2.19.0 是 Apache-2.0。
