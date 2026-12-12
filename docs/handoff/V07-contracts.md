# V07-contracts 交接：v0.7 流式识别的契约（WP7-F 的契约部分）

2026-12-11。规格见 [`docs/V05-ARCH.md`](../V05-ARCH.md) §6.7、§7、§9.3（注：v0.7 没有单独的契约包，WP7-F 的契约部分第一天先交，修订 18），名字按 [`docs/GLOSSARY-V05.md`](../GLOSSARY-V05.md)。本文定下 v0.7 新增的全部会话消息、上行 PCM 帧格式、`StreamSttPort` / `SttStream` 端口，以及「谁在什么时候发什么」。**服务端实现（`voice/stream_stt.py`、`voice/session.py` 收帧、线格式 mock）不在本次交付**，WP7-F 的其余部分和 WP7-A/D/E 按本文并行。没有 git 写操作，没有读任何密钥，没有起服务。

## 0 结论

- 新消息：上行 `caps.update`、`utter.open`、`utter.close`；下行 `asr.partial`；字段 `ClientCaps.asr` 加 `"stream"`、`Ready.stream{asr, tts}`、`ErrorMsg.id`、`AsrFinal.id` 的含义扩到流。新字段缺省不输出，v0.6 的每条消息字节不变（有测试）。
- 端口：`contracts.ports.StreamSttPort`（`name`、`async open(rate, language, *, hotwords) → SttStream`）与 `SttStream`（`feed`、`partials`、`close → SttResult`、`abort`），都是 `runtime_checkable` 的 `Protocol`，不进 JSON Schema / TS。
- 常量（Python，`contracts.session`）：`UTTER_RATE = 16000`、`UTTER_FRAME_BYTES = 1024`、`UTTER_MAX_FRAME_BYTES = 4096`、`UTTER_MAX_MS = 20000`、`UTTER_MAX_BYTES = 640000`、`PRE_MS_MAX = 2000`、`PARTIAL_GAP_MS = 150`。TS 侧没有常量导出（`gen.py` 不归本包），页面按本文 §2 的数写死，`UtterOpen.rate` 在 TS 里是字面类型 `16000`。
- **一个刻意的决定**：流式识别结束后，仍由页面把 `asr.final` 的文字作为 `ask{via:"speech"}`（polling 时 `reply{via:"speech"}`）发上来，和 v0.4 整句识别完全一样；服务端不自己替页面提问。§6.7「`asr.final` 命中同一分支就直接 `ruling.commit`」落在服务端：partial 稳定时先跑 `QaBrain.match` 并缓存，`ask` 到达且文字与 `asr.final` 相同、命中同一分支时立即 commit，不再匹配（多一次本机往返，换来页面对 polling / 打字 / 回声复检的唯一控制权）。理由见 §4.4。
- `pnpm test` 与 `golden_check.py check`（含 `--mask-timing`）通过，数字见 §8。

## 1 改了哪些文件

| 文件 | 内容 |
|---|---|
| `packages/contracts/contracts/session.py` | `ClientCaps.asr` 加 `"stream"`；上行 `CapsUpdate`、`UtterOpen`、`UtterClose`（并入 `UpMsg`）；下行 `AsrPartial`（并入 `DownMsg`）、`ReadyStream` 与 `Ready.stream`、`ErrorMsg.id`；`AsrFinal` 说明；7 个常量；模块说明 |
| `packages/contracts/contracts/ports.py` | `SttStream`、`StreamSttPort` |
| `packages/contracts/schema/up-msg.schema.json`、`down-msg.schema.json`、`packages/contracts/ts/index.ts` | 只由 `scripts/gen-contracts.sh` 生成 |
| `packages/contracts/tests/test_contracts_v07.py`（新） | 见 §8 |
| `docs/handoff/V07-contracts.md`（新） | 本文 |

§9.3 文件列表以外动了一个文件：`packages/contracts/contracts/__init__.py`，只加新名字的再导出（`AsrPartial`、`CapsUpdate`、`ReadyStream`、`UtterClose`、`UtterOpen`、`StreamSttPort`、`SttStream`）。`gen.py` 只为 `__all__` 里的模型出 TS 接口，不导出的话 TS 的 `UpMsg` 会引用不存在的接口；V05-A、V06-A 也是这样做的。

## 2 上行 PCM 帧格式

| 项 | 规定 |
|---|---|
| 承载 | WebSocket **二进制帧**（`ws.send(ArrayBuffer 或 TypedArray)`），不用 base64，不包在 JSON 里 |
| 编码 | 有符号 16 位整数，**小端**（PCM16LE），单声道，无头、无容器 |
| 采样率 | 16000 Hz，只有这一个值（`utter.open.rate`） |
| 每帧大小 | 页面发**恰好 1024 字节**（512 样本 = 32 ms，`tap.worklet.ts` 的一帧）。服务端接受 2–4096 字节的偶数长度（`UTTER_MAX_FRAME_BYTES`），按字节计数，不要求对齐到 512 样本；空帧、奇数长度、超过 4096 字节的帧是 `bad_message` |
| 码率 | 32 000 字节 / 秒（256 kbit/s 未压缩），门开时才发 |
| 单条上限 | 20 s（`UTTER_MAX_MS`），预录在内 = 640 000 字节 = 625 帧（`UTTER_MAX_BYTES`） |
| 归属 | 一个 `utter.open{id}` 之后、同 `id` 的 `utter.close` 之前的**所有**二进制帧都属于这个 `id`；中间可以夹任意文本帧（`pos`、`barge.onset`、`halt`、`caps.update`……），文本帧不打断流（这一点和 v0.4 的 `utter` 不同：`utter` 要求紧接着就是它的二进制帧） |
| 预录 | 流的开头 `pre_ms` 毫秒是门开之前录的（`preRoll`，满时 27 帧 = 864 ms），和实时帧一样一帧一帧发，紧接 `utter.open` 之后、实时帧之前；`pre_ms` = 预录帧数 × 32，范围 0–2000 |
| 与下行二进制 | 方向相反，不冲突；v0.8 的下行二进制帧有 8 字节头，上行没有 |
| 同一时刻 | 最多一个流是开着的；流开着时页面不发 `utter`（整句） |

页面实现要点（WP7-A / WP7-D）：

- 发 `Int16Array` 视图本身（`ws.send(view)`），不要发 `view.buffer`：worklet 传来的数组可能是更大缓冲区上的视图。浏览器都是小端主机，`Int16Array` 的内存布局就是 PCM16LE。
- 套接字没开时不发 `utter.open`，也不发帧（丢弃并计数，进 `audioDigest`）；`ws.bufferedAmount` 超过 256 KB 记一次告警。
- 发出 `utter.open` 后、页面自己 20 s 到点时发 `utter.close{reason:"max"}` 并关门。

## 3 消息形状

所有例子都是合法消息（`test_contracts_v07.py` 会把本文 ```json 块里每一行以 `{"t":` 开头的对象拿去校验）。

### 3.1 握手：`greet.caps.asr = "stream"`、`ready.stream`

```python
class ClientCaps(Model):
    aec: bool
    route: Literal["local", "rtc"]
    asr: Literal["speech", "server", "stream", "none"]   # v0.7 加 "stream"
    vad: Literal["silero", "rms", "none"]

class ReadyStream(Model):        # v0.7
    asr: bool                    # 本会话可以走流式识别
    tts: bool                    # 流式合成（v0.8）；v0.7 恒为 false

class Ready(Model):
    ...                          # v0.4–v0.6 的字段不变
    stream: ReadyStream | None = None   # 缺省不输出；没有 = 没有流式（v0.6 服务端）
```

- `asr: "stream"` 的意思是「页面两种上行都会：流式（`utter.open` …）和整句（`utter` + WAV）」，是 `"server"` 的超集。页面只在 `ready.stream.asr` 为 `true` 时走流式，否则按 `"server"` 走整句。
- 服务端回 `ready.stream.asr = true` 的条件（WP7-F 定）：`caps.asr == "stream"` 且配了能流式的识别实现（`StreamSttPort`）。`ready.stt` 照旧写整句识别的名字；流式实现的名字由 WP7-F 决定是否也写进 `stt`（例如 `"openai-realtime:gpt-4o-transcribe"`）。
- 兼容：v0.6 服务端不认 `"stream"`，`greet` 会被拒（`error{code:"bad_message"}`）。页面和服务端同仓同发，不做跨版本协商。

```json
{"t": "greet", "lesson_id": "p03", "caps": {"aec": true, "route": "local", "asr": "stream", "vad": "rms"}}
{"t": "ready", "session": "s-7f3a", "asr": "openai:gpt-4o-transcribe", "tts": "edge-tts:zh-CN-XiaoxiaoNeural", "model": "replay", "stt": "openai:gpt-4o-transcribe", "stream": {"asr": true, "tts": false}}
{"t": "ready", "session": "s-7f3b", "asr": "web-speech", "tts": "none", "model": "replay", "stream": {"asr": false, "tts": false}}
```

### 3.2 `caps.update`（上行）

```python
class CapsUpdate(Model):
    t: Literal["caps.update"]
    caps: ClientCaps             # 整组能力，不是差量
```

- 什么时候发：麦克风迟到就绪（`aec` 这时才知道）；`levelVad` 热升级到 `sileroWorker`（`vad: "rms"` → `"silero"`），或 Silero 出错退回 `"rms"`；重连成功、重新 `greet` 之后也可以补发一次（无害）。
- 服务端整组替换自己的副本，**不回任何消息**；`ready.stream` 不因此重发（流式与否在握手时定，`caps.update` 把 `asr` 从 `"server"` 改成 `"stream"` 不会让本会话变成可流式）。
- `greet` 之前发 → `error{code:"no_greet"}`（和其他消息一样）。

```json
{"t": "caps.update", "caps": {"aec": true, "route": "local", "asr": "stream", "vad": "silero"}}
```

### 3.3 `utter.open` / `utter.close`（上行）

```python
class UtterOpen(Model):
    t: Literal["utter.open"]
    id: str                      # 页面起的名字，会话内唯一（和 utter 的 id 同一个命名空间），回显在 asr.partial / asr.final / error
    rate: Literal[16000]
    pre_ms: int                  # 0..2000；开头这么多毫秒是预录

class UtterClose(Model):
    t: Literal["utter.close"]
    id: str
    reason: Literal["end", "max", "abort"]
```

| `reason` | 页面什么时候发 | 服务端怎么做 |
|---|---|---|
| `end` | `gate` 从 `tail` 回到 `closed`（说完，拖尾送完） | 收尾识别，回 `asr.final{id}` |
| `max` | 这条流到了 20 s | 用已有的音频收尾，回 `asr.final{id}` |
| `abort` | 放弃这句：用户静音、`echoGate.recheck()` 判为回声、打字发送、离开页面、门开后其实没说话（`forceOpen` 到期无人声） | 丢掉音频，**这个 id 什么都不回** |

```json
{"t": "utter.open", "id": "u12", "rate": 16000, "pre_ms": 864}
{"t": "utter.close", "id": "u12", "reason": "end"}
{"t": "utter.open", "id": "u13", "rate": 16000, "pre_ms": 0}
{"t": "utter.close", "id": "u13", "reason": "abort"}
{"t": "utter.close", "id": "u14", "reason": "max"}
```

不合法的例子（契约拒绝）：`rate` 不是 16000；`pre_ms` 为负或大于 2000；`reason` 不在三个值里；多出未知字段（`Model` 是 `extra="forbid"`）。

### 3.4 `asr.partial` / `asr.final`（下行）

```python
class AsrPartial(Model):         # v0.7
    t: Literal["asr.partial"]
    id: str                      # utter.open 的 id
    text: str                    # 到目前为止的整句猜测，替换同 id 的上一条（前面的字也可能变）

class AsrFinal(Model):           # 已有；v0.7 起 id 也可以是 utter.open 的 id
    t: Literal["asr.final"]
    text: str                    # 空 = 什么也没认出来
    id: str | None = None
```

- `asr.partial` 只做字幕：页面不据此提问、不据此作答。同一 id 至多每 150 ms 一条（`PARTIAL_GAP_MS`，服务端节流），`asr.final` 之后不再有；识别实现可能一条都不给。
- `asr.final` 对一个流至多一条：`utter.close{end|max}` 之后，或服务端先到了 20 s 上限时。`abort` 的流、被新 `utter.open` / `utter` 顶掉的流没有 `asr.final`。
- 文字不进日志（只记 id、毫秒数、字数）。

```json
{"t": "asr.partial", "id": "u12", "text": "为什么"}
{"t": "asr.partial", "id": "u12", "text": "为什么二面角"}
{"t": "asr.partial", "id": "u12", "text": "为什么二面角是这个角"}
{"t": "asr.final", "id": "u12", "text": "为什么二面角是这个角？"}
{"t": "asr.final", "id": "u13", "text": ""}
```

### 3.5 `error.id`（下行）

```python
class ErrorMsg(Model):
    t: Literal["error"]
    code: str
    message: str                 # 中文，给学生看的，不含转写原文
    id: str | None = None        # v0.7：这条错误说的是哪个 utter / utter.open；缺省不输出
```

```json
{"t": "error", "code": "asr_unavailable", "message": "服务端没有配置流式识别", "id": "u12"}
{"t": "error", "code": "asr_failed", "message": "语音识别失败，请再说一次或打字", "id": "u12"}
{"t": "error", "code": "bad_message", "message": "audio frame of 1023 bytes", "id": "u12"}
{"t": "error", "code": "bad_message", "message": "binary frame without utter"}
```

## 4 谁在什么时候发什么

记号：`→` 上行（页面 → 服务端），`←` 下行。`[PCM×n]` 是 n 个 1024 字节的二进制帧。

### 4.1 开课

```
→ greet{lesson_id, caps{aec, route, asr:"stream", vad:"rms"}}
← ready{…, stream{asr:true, tts:false}}
   （Silero 加载完，门关着时热升级）
→ caps.update{caps{…, vad:"silero"}}
```

麦克风这时还没就绪（权限卡还开着）时，`greet` 照发（`aec:false`、`vad:"none"`），就绪后补一条 `caps.update`。

### 4.2 不在播放时提问（暂停 / 讲完 / 两句之间）

```
   （levelVad / sileroWorker 确认 voiced，gate: closed → open）
→ utter.open{id:"u12", rate:16000, pre_ms:864}
→ [PCM×27]（预录）  [PCM×n]（实时）
← asr.partial{id:"u12", text:"为什么"} …        （节流 150 ms）
   （quiet，tail 送完，gate → closed）
→ utter.close{id:"u12", reason:"end"}
← asr.final{id:"u12", text:"为什么二面角是这个角？"}
→ ask{text:"为什么二面角是这个角？", via:"speech"}
← ruling{verdict:"commit", qa:"q2", turn:4} → live.utt … → turn.end
```

### 4.3 播放中打断（barge-in）

```
   （onset：页面 dip 到 0.2）
→ barge.onset{utt, ms}
   （echoGate 确认 + bargeVerdict 放行：停播 15 ms 淡出）
→ halt{by:"vad", utt, ms}                 ← 先 halt，服务端先取消在途回答
→ utter.open{id, rate:16000, pre_ms:864}  ← 预录覆盖开口到确认之间的音节
→ [PCM×27] [PCM×n] … utter.close{id, reason:"end"}
← asr.partial … asr.final{id, text}
→ ask{text, via:"speech"}
```

未确认（`onset` 后 1 s 内没确认，或 `quiet`）：恢复音量，不发 `halt`；如果门已经开了、流已经开了，发 `utter.close{reason:"abort"}`。手动打断（空格 / 按钮）：`halt{by:"button"}`，门强开 94 帧（`forceOpen`），期间检测到人声就照常 `utter.open` …；没人声到期关门，若已开流则 `abort`。

回声复检（`echoGate.recheck()`）判为回声：`utter.close{reason:"abort"}`，然后 `resume`（页面从被打断那句的句首接着播）。

### 4.4 polling 时作答

```
← （页面在 polling：poll 的问句已播完，倒计时在走）
→ utter.open{id, …} → [PCM…] → utter.close{id, reason:"end"}
← asr.final{id, text:"负一"}
→ reply{poll:"k1", text:"负一", via:"speech"}
← poll.result{poll:"k1", outcome:"right", play:"right", tries:0, utts:[…]}
```

polling 时不需要打断判决（`micPolicy` 直接上行，不发 `halt`）。

为什么仍由页面发 `ask` / `reply`：页面才知道此刻是 polling 还是在问问题（`machine.ts` 的状态）、学生是否同时在打字、回声复检有没有推翻这次开口；服务端代发会和页面的状态机抢同一个回合。代价只是一次本机往返；「提前匹配」照样省掉模型 / 匹配时间：

- 服务端在 partial 连续两次相同且 ≥ 2 个字时跑 `QaBrain.match`（纯本地），按 `(id, 文字)` 缓存结果；
- `asr.final` 的文字与缓存的文字相同时，把结果挂到这个 `final` 上；
- 紧接着到达的 `ask{via:"speech"}` 文字与该 `asr.final` 相同 → 直接用缓存的分支 `ruling.commit`；不同（页面改过）→ 正常匹配；
- 模型路径不提前启动（§6.7）。

### 4.5 到 20 s 上限

```
→ utter.open{id} → [PCM×625]
   （页面到点）→ utter.close{id, reason:"max"} ← asr.final{id, text}
```

服务端兜底：累计字节到 640 000 时立即按 `max` 收尾并回 `asr.final{id}`；之后这个 id 的帧和 `utter.close` **静默忽略**（不报错）。

### 4.6 流式不可用或失败

| 情形 | 服务端 | 页面 |
|---|---|---|
| `ready.stream.asr` 为 `false` | — | 不发 `utter.open`，用 `utter` + WAV（v0.4 原样） |
| 页面仍发了 `utter.open`（不该发） | `error{code:"asr_unavailable", id}`；这个 id 后续的帧和 close 静默丢弃 | 本会话改走整句 |
| `StreamSttPort.open` 失败、`feed` / `close` 抛错、识别服务断流、出错误帧 | 用自己内存里的这段音频副本（≤ 20 s）改走整句识别 `SttPort.transcribe`（包成 WAV），成功则照常 `asr.final{id}`，并发一次 `notice{code:"stt_degraded"}`；整句也失败 → `error{code:"asr_failed", id}` | 收到 `asr.final` 照常；收到 `asr_failed` 按 v0.4 处理（提示再说一次或打字） |
| 帧不合法（空、奇数长度、> 4096 字节） | `error{code:"bad_message", id}`，中止这个流；后续帧和 close 静默丢弃 | 记日志；下一句照常开新流 |
| 没有开着的流、也没有 `utter` 时来了二进制帧 | `error{code:"bad_message"}`（无 id，v0.4 已有） | — |
| 断线 | 中止开着的流，丢掉音频 | 重连后重新 `greet`；不续传旧流 |

页面不需要为重试保留音频：失败时的整句兜底在服务端做，页面在 `utter.close` 之后就可以丢掉这句的 PCM。

### 4.7 其他规则

- 新 `utter.open` 或 `utter` 到达时还有开着的流 → 服务端中止旧流（不回 `asr.final`），开始新的。
- `halt`、`resume`、`ask`、`typed`、`reply` 不影响开着的流；页面要放弃时自己发 `utter.close{reason:"abort"}`（例如学生改为打字发送）。
- 建议（WP7-F 定具体数）：流开着但 5 s 没有帧，服务端视同 `utter.close{reason:"end"}`；`close()` 等最终结果最多 15 s（沿用 `STT_TIMEOUT_S`），超时 `abort` 并回 `error{code:"asr_failed", id}`。
- `ruling` 的回声判定（`voice/echo.py`）照旧作用在 `ask` 的文字上。

## 5 错误码（和音频有关的）

| `code` | 带 `id` | 含义 |
|---|---|---|
| `asr_unavailable` | 是（流）/ 否（整句，v0.4） | 没有配识别，或本会话没有流式 |
| `asr_failed` | 流式带；整句建议也带（WP7-F） | 识别失败（流式与整句兜底都失败） |
| `audio_too_long` | 整句时带 | 整句 `utter` 超过 20 s / 1 MB（流式不报这个，到点直接收尾） |
| `bad_message` | 流里的坏帧带；无主二进制帧不带 | 帧格式不对 |

## 6 端口：`StreamSttPort` / `SttStream`（`contracts.ports`）

```python
@runtime_checkable
class SttStream(Protocol):
    async def feed(self, pcm: bytes) -> None: ...          # PCM16LE，任意偶数字节；失败抛 ProviderError，之后只能 abort
    def partials(self) -> AsyncIterator[str]: ...          # 每次变化给整句猜测；流结束 / 中止 / 失败时结束；不因服务失败抛错
    async def close(self) -> SttResult: ...                # 收尾，返回 SttResult(text, dur=喂入的毫秒数)；失败抛 ProviderError
    async def abort(self) -> None: ...                     # 丢弃；幂等，不抛错，close / 失败之后也可调

@runtime_checkable
class StreamSttPort(Protocol):
    name: str                                              # 例如 "openai-realtime:gpt-4o-transcribe"
    async def open(self, rate: int = 16000, language: str | None = "zh", *,
                   hotwords: list[str] | None = None) -> SttStream: ...   # 失败抛 ProviderError
```

- 会话的用法：`utter.open` → `stream = await port.open(16000, "zh", hotwords=self._hot)`；每个帧 `await stream.feed(frame)`；另一个任务 `async for text in stream.partials()` 节流后发 `asr.partial`；`utter.close{end|max}` → `res = await stream.close()` → `asr.final{id, text=fix_terms(res.text)}`；`abort` / 断线 / 被顶掉 → `await stream.abort()`。
- 音频只在内存：`SttStream` 只把它送往识别服务，不落盘、不进日志；会话另存一份 ≤ 640 000 字节的 `bytearray` 给整句兜底，出结果即丢。
- 实现（WP7-F）：OpenAI 兼容实时转写（主）、百炼实时（可选适配器）、sherpa-onnx（桩）。每个联网实现配一个线格式 mock（`provider_mock.py` / `testing/mock_dashscope.py`）。
- `SttPort`（整句）不变；一个对象可以同时实现两个协议。`isinstance(x, StreamSttPort)` 只查 `name` 和 `open`。

## 7 不变的东西

- 整句路径 `utter{id, mime:"audio/wav", rate, ms, bytes}` + 一个 WAV 二进制帧、`asr.final`、`ask{via:"speech"}`：一字不改。
- v0.6 的全部消息：新字段缺省不输出，字节不变；`ready` 没有 `stream` 键、`error` 没有 `id` 键，除非服务端填了。
- 课程契约、`lesson.json`：没动。p01–p06 的金样不受影响。

## 8 测试与结果

`packages/contracts/tests/test_contracts_v07.py`：旧消息字节不变；三条上行、一条下行的往返与拒绝（`rate`、`pre_ms` 边界、`reason`、未知字段）；`ready.stream`、`error.id`；常量自洽（1024 字节 = 512 样本 = 32 ms，640 000 字节 = 625 帧 = 20 s，预录 864 ms ≤ `PRE_MS_MAX`）；JSON Schema 接受 / 拒绝；TS 里有新接口、`UpMsg` / `DownMsg` 并集包含它们、`rate: 16000` 是字面类型；生成物新鲜；`StreamSttPort` / `SttStream` 的 `runtime_checkable` 判定与一个脚本化的桩流（open → feed → partials → close / abort）；本文 ```json 块里的每条例子都能通过校验。

实测（2026-12-11）：`pytest packages/contracts` 167 过（其中 v0.7 新增 40）；`pnpm test` 退出码 0：名表 0 命中（598 个文件）、契约新鲜、`golden_check.py check --mask-timing` 与 `check` 都过、`build_golden_v05.py --check` 过、pytest 5681 过 2 skip、ingest 41 过、tsc 0 错、vitest 366 + 147 过。

## 9 缺口（留给 WP7-F 服务端与页面各包）

- 服务端还不认新消息：现在的 `voice/session.py` 收到 `utter.open` / `utter.close` / `caps.update` 会忽略，随后的 PCM 帧会被当成「没有 `utter` 的二进制帧」回 `bad_message`；`ready` 不填 `stream`（等于 `false`），所以按本文实现的页面在 WP7-F 落地前会自动走整句路径。页面若在 `greet` 里报 `asr:"stream"`，现服务端算出的 `ready.asr` 是 `"none"`（它只认 `"server"` / `"speech"`），WP7-F 要改这一行。
- TS 侧没有常量（`UTTER_FRAME_BYTES` 等），页面写死 §2 的数；要导出需改 `gen.py`（不归本包）。
- `ClientCaps` 没有「耳机模式」「AEC 已标定」之类字段：v0.7 的回声门全在页面内，服务端不需要；以后要上报再加。
- 流式实现的名字写在 `ready.stt` 还是另起字段，留给 WP7-F（本契约没有新增字段，`ready.stt` 是自由字符串）。
