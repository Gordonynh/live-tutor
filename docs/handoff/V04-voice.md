# V04-voice 交接：语音包（TTS 适配器、字级时间对齐、服务端识别、浏览器录音）

2026-12-10。基线是负责人的 v0.4 脚手架（`docs/handoff/V04-DESIGN.md`）。规格见 `docs/V04-ARCH.md` §5。本轮没有 git 写操作；本机没有任何密钥，也没有读过任何密钥；没有装依赖、没有动锁文件。手动起过一次 vite（5391 端口，给 e2e 用），用完按 PID 停掉了。3000 端口上另一个项目的 vite 没动。

## 1 做了什么

### 服务端（`services/tutor/tutor/`）

| 文件 | 内容 |
|---|---|
| `tts/factory.py` | `make_tts(conn, binding)`，删掉了 `STUB`。分派规则：`anthropic` 报错；百炼 `cosyvoice-*` 走 WebSocket；豆包语音（`openspeech.bytedance.com`，或预设 `volcengine` 且模型是 `seed-tts*` / `seed-icl*` / `volc.*`）走 SSE；MiniMax `speech-*` 走 `t2a_v2`；其余 `openai` 连接走 `/audio/speech` |
| `tts/openai_compat.py`（新） | `OpenAICompatTts`：请求体 `{model, input, voice, response_format:"mp3", speed}`；回来的 PCM 包成 WAV；时长从容器里读；`words=[]` |
| `tts/vendor_dashscope.py`（新） | `DashScopeTts`：CosyVoice 的 `run-task` / `continue-task` / `finish-task`，带 `word_timestamp_enabled`，音频是二进制帧，字的时间取 `result-generated` 里的 `sentence.words`（毫秒，同一句以最新一次为准）。`DashScopeStt`：Paraformer / Fun-ASR 实时识别，只收 16 kHz 单声道 WAV，每句只留最后一次结果（DeepTutor 原来会把中间结果也拼进去） |
| `tts/vendor_volcengine.py`（新） | `VolcengineTts`：豆包语音 V3 SSE，`audio_params` 里同时开 `enable_timestamp`（1.0 音色）和 `enable_subtitle`（2.0 音色），读 `sentence.words[] {word, startTime, endTime}`。基址是方舟主机时改用 `https://openspeech.bytedance.com/api/v3` |
| `tts/vendor_minimax.py`（新） | `MiniMaxTts`：`t2a_v2` 非流式、hex 音频，不给字级时间（原因见 §3） |
| `tts/timing.py` | `AlignedTts` 实现完毕，删掉了 `STUB`。另有 `fold` / `read_number` / `read_int` / `align_transcript`：两边折叠成同一种写法（全角转半角、转小写、去标点、两→二；阿拉伯数字转成读法，例如 120→一百二十、2/3→三分之二、3.5→三点五、50%→百分之五十、√6→根号六），然后用 `difflib.SequenceMatcher` 逐字对齐。回来的词都是 `say` 的子串，所以 `align_words` 和 bake 能精确找到；一个数被拆成两个词时会合并 |
| `tts/speech_http.py`（新） | 语音接口共用的部分：`join_audio_path`、鉴权头、状态码映射到 `ProviderError`（中文 `public`，`detail` 只放状态码和厂商错误码）、重试（408 / 429 / 5xx / 529、超时、连接错误；0.25、0.5、1 秒，`retry-after` 不超过 2 秒时照它等）。另有 `SpeechTtsError` / `SpeechTtsFatal`：既是 `ProviderError`，又分别是 `TtsUnavailable` / `TtsError`，所以 `FallbackTts` 和备课的重试逻辑不用改 |
| `tts/wav.py`（新） | `pcm_to_wav`、`parse_pcm_type`、`wav_info`、`audio_ms`、`normalize_audio` |
| `voice/stt.py` | `OpenAICompatStt` 和 `make_stt`，删掉了 `STUB`。`/audio/transcriptions` multipart；`words=True` 时发 `verbose_json` 和 `timestamp_granularities[]=word`，秒换算成毫秒并保证单调。`gpt-4o(-mini)-transcribe` 要字级时间时不发请求，直接报 `unsupported`。百炼实时模型交给 `DashScopeStt` |
| `voice/session.py` | 主循环从 `receive_text` 改成 `receive()`。`utter` 先登记；紧跟的二进制帧交给 `stt` 识别（后台任务，15 秒超时），回 `asr.final{id, text}`。错误码：`asr_unavailable`（没配 stt）、`audio_too_long`（超过 1 MB 或 20 秒）、`asr_failed`（识别失败，`message` 是 `ProviderError.public`）、`bad_message`（没有 `utter` 的二进制帧，或大小对不上）。新的 `utter` 会取消上一段还没识别完的。`ready.asr`：`caps.asr = "server"` 时填 stt 名，否则和原来一样。**日志不再记问题原文**，只记长度、方式和分支 |
| `voice/api.py` | 四个处理函数：`/voices`（只列有文档的音色：api.openai.com 的固定音色，以及 MiniMax 账号下的音色；其余回 `unsupported`，请人手填）、`/voice/preview`（音频，`no-store`）、`/voice/timing`（`TimingPreview`：engine / aligned / interp 加覆盖率）、`/voice/transcribe`（multipart，不超过 1 MB，超了回 413）。上游失败回 400 `{"detail": 中文, "code": ProviderErrorCode}` |
| `voice/asr.py` | 只改了说明：旧的 `AsrPort` 已被 `SttPort` 取代 |

### 页面（`apps/web/src/`）

| 文件 | 内容 |
|---|---|
| `voice/capture.ts`（新） | `Endpointer`：能量门限加噪声底；起说 100 ms，静音 800 ms 收句，最长 15 秒，6 秒没说话就放弃。另有 `Downsampler`（任意采样率降到 16 kHz）、`encodeWav`（PCM16 单声道）、`Utterance`（只截人声前后各 300 ms），以及 `startWorkletRecorder`（AudioWorklet 内联成 Blob URL；不用 ScriptProcessor）。`createServerAsr` 返回 `AsrHandle`，接口和 `speech.ts` 一样，`machine.ts` 没改。录音上传后就丢掉 |
| `voice/VoiceClient.ts` | `SocketLike.send` 放宽成 `string \| ArrayBuffer`；新增 `deps.capture`、`opts.asr`（`'auto' \| 'web'`，默认读地址里的 `?asr=web`）、`opts.sttWaitMs`。每次收到 `ready` 和麦克风就绪时选一次识别方式：`ready.stt` 有值、能录音、没加 `?asr=web` 时用服务端识别，否则用 Web Speech，再没有就只能打字。上传的顺序是：`utter` → 二进制帧 → 等 `asr.final`（按 id 匹配），或等 `error{asr_*}`（错误不带 id，就结掉最早的一个）。退路有三层：`asr_unavailable` 或录不了音时切到 Web Speech 并重新开始听，Web Speech 也没有就提示打字；`asr_failed` 或超时只结束这一次，按钮触发的倾听会照状态机的规则重试；连接断开时，没等到结果的上传全部失败。`caps.asr` 会报 `"server"` |
| `voiceBridge.ts` | `ready` 事件多了一个可选字段 `stt` |

## 2 从 DeepTutor 抄的文件（请负责人加进 `THIRD_PARTY_NOTICES.md` 的表）

每个文件第一行都是来源行，第二行起写明源路径和改动。都来自 DeepTutor 1.6.15，Apache-2.0。没有碰 Codex OAuth、飞书 / 企业微信、thinking-orbs 这些带 MIT 声明的部分。

| live-tutor 文件 | DeepTutor 源 | 取了什么 |
|---|---|---|
| `services/tutor/tutor/tts/openai_compat.py` | `deeptutor/services/voice/adapters/openai_compat.py`、`services/voice/config.py` | `/audio/speech` 请求、格式表、JSON 标头的音频 |
| `services/tutor/tutor/voice/stt.py` | `deeptutor/services/voice/adapters/openai_compat.py`、`services/voice/base.py` | `/audio/transcriptions` multipart、text / json / verbose_json 解析、content-type 去参数 |
| `services/tutor/tutor/tts/speech_http.py` | `deeptutor/services/voice/base.py`、`services/llm/provider_core/base.py` | `join_audio_path`、不回显上游正文、瞬时错误重试 |
| `services/tutor/tutor/tts/wav.py` | `deeptutor/services/voice/audio.py` | `pcm_to_wav`、PCM content-type 解析 |
| `services/tutor/tutor/tts/vendor_minimax.py` | `deeptutor/services/voice/adapters/minimax.py` | `t2a_v2` 请求与校验 |
| `services/tutor/tutor/tts/vendor_volcengine.py` | `deeptutor/services/voice/adapters/volcengine.py` | 请求头、SSE 循环、完成码 |
| `services/tutor/tutor/tts/vendor_dashscope.py` | `deeptutor/services/voice/adapters/dashscope.py` | WebSocket 地址、run-task / finish-task、task-started 校验、分帧发送、句子解析 |

`voice/api.py` 的音色查询照的是 DeepTutor `services/voice/discovery.py` 的「不猜音色」原则和 MiniMax `get_voice` 的请求形状。代码是重写的，文件头没有写来源行；负责人觉得需要的话可以补一行。

## 3 查过的官方文档（2026-12-10）

| 内容 | 网址 | 结论 |
|---|---|---|
| OpenAI 语音合成 | https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create | `voice` 可取 alloy, ash, ballad, coral, echo, fable, onyx, nova, sage, shimmer, verse, marin, cedar；`response_format` 可取 mp3/opus/aac/flac/wav/pcm；`speed` 0.25–4；`input` 不超过 4096 字；不给字级时间 |
| OpenAI 语音转写 | https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create | 沿用负责人查的结论：字级时间戳要 `verbose_json`，`gpt-4o-*-transcribe` 只出 json/text |
| 豆包语音 V3 单向流式 SSE | https://docs.volcengine.com/docs/6561/1598757 | 鉴权用 `X-Api-Key` 加 `X-Api-Resource-Id`。时间戳开关在 `req_params.audio_params.enable_timestamp`（1.0 音色）和 `enable_subtitle`（2.0 音色）。返回形状是 `sentence.words[] {word, startTime, endTime, confidence}`。**文档没写时间单位**：示例看起来是秒，代码按秒读，只有值大于 1000 时才当毫秒 [未验证] |
| 百炼 CosyVoice 客户端事件 | https://help.aliyun.com/zh/model-studio/cosyvoice-client-events | 事件顺序是 run-task → continue-task → finish-task。`word_timestamp_enabled` 放在 `payload.parameters`，只在流式输出时有效。音频走二进制帧 |
| 百炼 CosyVoice 服务端事件 | https://help.aliyun.com/zh/model-studio/cosyvoice-server-events | 字级时间在 `result-generated` 的 `payload.output.sentence.words[] {text, begin_time, end_time}`，单位毫秒。**时间是相对整段还是相对每句，文档没写**：代码遇到倒退就把这句整体平移 [未验证] |
| MiniMax t2a_v2 | https://platform.minimax.cn/docs/api-reference/speech-t2a-http | `subtitle_enable` 加 `subtitle_type: "word"` 只在流式（`stream=true`）时随包返回 `timestamped_words`（毫秒）；非流式只给一个句级精度的字幕文件链接。**所以 MiniMax 适配器目前不给字级时间**，靠对齐或插值。流式字级字幕没做：最后一包会不会重复整段音频，文档没写清 |

百炼的 WebSocket 地址 `wss://<host>/api-ws/v1/inference` 和 `Authorization: Bearer` 来自 DeepTutor 的实现，这一轮没有在文档里再核对。

## 4 测试（都实际跑过）

```bash
scripts/py pytest services/tutor/tests/voice -q        # 84 passed, 1 failed（下面第 1 条，测试或模拟服务的问题）
pnpm --filter web exec vitest run                       # 9 files, 105 passed
pnpm --filter web exec tsc --noEmit                     # ok
# e2e：用非默认端口起 vite，跑完按 PID 停
pnpm --filter web exec vite --bypass-lock --port 5391 --strictPort &
LT_E2E_BASE_URL=http://127.0.0.1:5391 pnpm --filter web exec playwright test e2e/server-asr.spec.ts   # 2 passed
LT_E2E_BASE_URL=http://127.0.0.1:5391 pnpm --filter web exec playwright test e2e/voice.spec.ts e2e/lesson.spec.ts  # 13 passed, 1 skipped（要真 tutor 的那条，原来就是 skip）
pnpm test                                               # exit 1，失败都在别的包（§5）
```

新加的测试：

- `tests/voice/test_voice_timing.py`（23 条）：数字读法、折叠、对齐（数字和符号、拆开的数、截到时长以内），以及 `AlignedTts` 的几种情况：引擎自带时间时不转写、别的句子被拒、对齐器任何异常都不影响句子、好的转写会被采用。
- `tests/voice/test_voice_server_asr.py`（6 条）：`ready.stt` 和 `ready.asr`；utter → 二进制 → `asr.final` → `ask`；没有 utter 的二进制帧；超长、超大、大小不符、没配 stt 各回什么；识别失败回 `asr_failed` 且不带密钥；真适配器对模拟服务跑一遍，查临时目录为空、日志里没有问题原文和密钥。
- `tests/voice/test_voice_adapters.py`（12 条）：分派和名字；OpenAI 合成的重试、错误类型（auth 不是 `TtsUnavailable`）、PCM 包 WAV；whisper 的字是毫秒且单调；连不上、模型不存在。另外在测试里写了一个本地厂商模拟服务（MiniMax `t2a_v2` / `get_voice`、豆包 SSE、百炼 WebSocket 的合成和识别），对它测了请求形状、字级时间和鉴权失败。
- `tests/voice/test_voice_api.py`（6 条）：四个设置路由和会话音频路由。
- `apps/web/src/voice/capture.test.ts`（10 条）：WAV 头和截断、降采样（跨块）、断句（起止、放弃、最长、短促杂音），以及 `createServerAsr`（完整一轮、空结果、失败码、abort 之后丢弃一切、录不了音）。
- `apps/web/src/voice/VoiceClient.server.test.ts`（7 条）：utter 帧紧跟二进制帧 → `asr.final` → `ask:speech`；重连后 greet 报 `server`；`asr=web` 和服务端没有 stt；`asr_unavailable` 退到 Web Speech 并重新听；`asr_failed` 重试；两种识别都没有时提示打字；上传超时。
- `apps/web/e2e/server-asr.spec.ts`（2 条）：真 Chrome 用假麦克风（`--use-file-for-fake-audio-capture`，测试里生成一段 0.5 秒静音、1.2 秒正弦波、2.5 秒静音的 WAV），会话服务由测试扮演、充当模拟 STT。查到的是一个 16 kHz 单声道 16 位 WAV 帧，大小等于 `utter.bytes`，然后页面发 `ask{via:"speech"}` 并显示回答；`?asr=web` 时不上传。

## 5 需要别的包或负责人处理的

1. **验收测试 `test_v04_voice.py::test_alignment_failure_or_mismatch_leaves_words_empty` 过不了，原因在测试或模拟服务，不在实现。** 测试在 `synthesize` 之前调了 `cfg.spoken.clear()`，可 `synthesize` 会把这句话重新记进 `cfg.spoken`；而 `provider_mock` 的转写是先查 `spoken`、查不到才用 `cfg.transcript`，所以转写回来的还是原句，覆盖率 1.0。建议在 `tutor/testing/provider_mock.py` 的 `o_transcribe` 里改成 `text = cfg.transcript if cfg.transcript is not None else cfg.spoken.get(...) or ""`，也就是设了固定转写就优先用它。这样改不影响别的测试（`test_alignment_by_transcribing…` 没设 `transcript`）。同一个不匹配的情形，我在 `test_voice_timing.py::test_aligned_tts_rejects_a_transcript_of_another_sentence` 里已经覆盖了。这两个文件归负责人，我没改。
2. **providers 包**：`hub.tts()` 用 `make_tts(conn, binding)` 造实例，`align` 角色有模型时外面包一层 `AlignedTts(tts, aligner)`；`hub.stt()` / `hub.aligner()` 用 `make_stt`。两个工厂都可能抛 `ProviderError`（比如 anthropic 连接，或 MiniMax、豆包、百炼没选音色），hub 要接住、退回 None，并把原因写进 `RoleState.reason`。试连的 tts / stt / align 可以直接调这两个工厂。`voice/api.py` 只用到 hub 的 `connection(id)` 和 `aligner()`。
3. **model-use 包 / `prep/tts.py`**：`CachedTts` 不存 `TtsResult.timing`，缓存命中后对齐过的结果会变回默认的 `"engine"`。建议在 meta 里加一个 `timing` 字段。缓存键用的是 `inner.name`，已经包含连接、模型、音色（非默认语速时还有 `@<speed>x`，对齐后还有 `+align:<模型>`），够用了。临场回答（`LiveBrain`）用 `hub.tts()` 时，规格 §5.2 说临场不对齐；如果 hub 给的是 `AlignedTts`，要用 `.inner` 跳过对齐。
4. **web-settings 包**：录一句试试可以直接用 `createServerAsr`（`apps/web/src/voice/capture.ts`）：把 `upload` 换成 `POST /api/settings/voice/transcribe` 的 multipart（字段 `file`、`connection`、`model`、`words`），就能复用录音和断句。预览失败时读 400 返回里的 `code`。`/voices` 回 `unsupported` 时显示手填框。
5. **负责人**：把 §2 的表加进 `THIRD_PARTY_NOTICES.md`。`aiohttp`（百炼 WebSocket 用）不在 `services/tutor/pyproject.toml` 里，是经 edge-tts 间接装上的。为了稳妥，providers 包改依赖时可以顺手显式写上（Apache-2.0）。

`pnpm test` 里另外两处失败不归语音包：名表检查打中了 `prep/generate.py`、`prep/pipeline.py`、`docs/handoff/V04-web-settings.md` 里的一个名表里的「备注」词（见 check-names 的输出）；`test_v04_model_use.py::test_an_untraceable_number_downgrades_to_the_fallback` 的问题被问答匹配器命中了 q4 分支，没走到 `_live`。

## 6 缺口

- **一次真实服务都没调过。** 所有厂商都只对过模拟服务，包括我在测试里照文档写的那个厂商模拟服务。豆包的时间单位、百炼句内时间的基准、MiniMax 和豆包的业务错误码都标了 [未验证]。中文对齐在真实 Whisper 上的效果（它把中文切成什么粒度的「词」、数字写成什么样）、0.85 的门槛合不合适，都没有实测。
- MiniMax 没做字级时间（要用流式字幕，见 §3）。百炼 TTS 只认 `cosyvoice-*`，Qwen-TTS 走的是 OpenAI 兼容通路，百炼兼容模式未必有 `/audio/speech`，这一点没核实。
- 规格写「按钮再按一次结束录音」，但 `machine.ts` 规定不改，那里再按一次的意思是「算了，接着讲」，所以录音只靠静音或最长 15 秒收句。要改得先改状态机的规则。
- 断句是能量门限，没有接 Silero。开着 `vad=1` 时，Silero 只负责触发打断，录音的收句仍然用能量门限。外放时讲解声会抬高噪声底；倾听时播放器已经暂停，影响应该不大，但没在真机上测过。
- 服务端识别在页面侧没有临时字幕，只显示「（在听…）」和「（识别中…）」两个状态字幕。识别的延迟（录完到 `asr.final`）没有实测。按钮触发时没有超时；VAD 触发时，状态机在静音后只等 4 秒结果，识别慢的话这次提问会被放弃。
- `/voices` 没有列 edge-tts 的音色（它不是连接）。设置页的 tts 行如果要选 edge 音色，需要另外约定。
