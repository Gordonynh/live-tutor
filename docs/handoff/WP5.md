# WP5 交接：TTS、会话 WebSocket、页面语音层

2026-12-07，最终版。按 MVP-ARCH §9.3 实现；没有新增依赖，没有动清单、锁文件和 `vite.config.ts`。

## 1 TTS（`tutor.tts`）

```python
from tutor.tts import EdgeTts, SilentTts, FallbackTts, TtsError, TtsUnavailable

tts = FallbackTts(EdgeTts())               # 推荐：edge-tts，连不上就退成无声
r = await tts.synthesize("先看题目。")       # contracts.TtsResult{audio, mime, dur, words[TtsWord{text,t0,t1}]}，毫秒
```

- `EdgeTts(voice="zh-CN-XiaoxiaoNeural", *, rate="+0%", timeout_s=30, proxy=None)`，`name = "edge-tts:<voice>"`。返回 MP3（24 kHz 单声道 48 kbps）和 WordBoundary 词表；`dur` 由 MP3 帧头算出。词表保证 `t0` 不减、相邻词不重叠。代理可用环境变量 `LT_TTS_PROXY`。
- 失败一律抛 `TtsUnavailable`（`TtsError` 的子类）：断网、超时、限流、没有音频。整句没有可念的字抛 `TtsError`。调用方 `except TtsError` 后走无声时间轴即可。
- `SilentTts()`：`audio=b""`、`words=[]`、`dur` 按 WP0 §7 的字符时长表；`name = "none"`。`SilentTts(words=True)` 每个计时字符给一个词，离线也能走词对齐那条路。
- `FallbackTts(primary, fallback=SilentTts(), cooldown_s=60)`：不抛 `TtsError`；主引擎失败后 60 秒内直接走备用，避免每句都等一次超时。`.degraded`、`.last_error` 可查。**判断一句是否有声看 `result.audio` 是否为空。**
- 辅助：`interp_times(say) -> (times, dur)`、`align_words(say, words) -> [[c0,c1,t0,t1]]`、`coverage(say, words)`、`mp3_duration_ms(bytes)`。`align_words` 只是参考实现，正式对齐在 `boardscript.bake`。
- 手工试：`scripts/py python -m tutor.tts "先看题目。" -o /tmp/a.mp3`（打印词表、时长、覆盖率）。

## 2 会话（`tutor.voice`）——给 WP6

```python
from tutor.voice import create_router, AskContext, EchoBrain

app.include_router(create_router(brain_factory, tts_name=tts.name))   # 挂出 WebSocket /ws/session
```

- `brain_factory(lesson_id) -> Brain`，可同步可异步；每个连接在收到 `hello` 时调用一次。课程不存在请抛 `LookupError`（客户端收到 `error{code:"lesson_not_found"}`，连接不断）。
- `Brain` 只要求一个方法：

  ```python
  async def answer(self, text: str, ctx: AskContext) -> AsyncIterator[Utt]:   # 写成 async 生成器
      yield utt          # 逐句产出已烘焙的 contracts.Utt；学生再次打断时会在当前 await 处收到 CancelledError
  ```

  可选属性（有就用）：`name`（→ `ready.model`，缺省 "unknown"）、`tts_name`（→ `ready.tts`）、`lesson: contracts.Lesson`（**回声判定要用它查 `utt.say`，`turn.end.resume.beat` 也靠它；没有就不做回声判定**）、`match(text, ctx) -> str | None`（→ `ruling.qa`，同步异步皆可）。
- `AskContext`：`session, lesson_id, via("speech"|"typed"), beat, utt, ms, state, history[(问题, qa id)]`。`beat/utt` 是被打断的**讲解句**（不会是临场句）。
- WP6 的 `tutor.live.QaBrain` 已按这个接口实现，`app.py` 里是 `create_router(brain_factory(store.lesson), tts_name=…)`。
- 单独起一个只有会话的服务（EchoBrain，不依赖备课）：`scripts/py python -m tutor.voice --lesson fixtures/golden/p01.lesson.json --port 7860`。
- `Utt.audio` 原样下发，仍是「相对课程根地址」的路径；临场句的 id 要全局唯一（`qa.<id>.u<n>` 即可）。

### 服务端行为（协议不变，都在 `contracts.session` 里）

| 上行 | 处理 |
|---|---|
| `hello` | 建 brain，回 `ready{session, asr:"web-speech"\|"none", tts, model}`；`hello` 之前的其他消息回 `error{code:"no_hello"}` |
| `pos` / `barge.onset` | 记录位置；`state != "answering"` 的 `pos` 更新「续播点」 |
| `halt` | 取消进行中的回答（之后不会再有这次回答的 `live.utt`），记下 `by` |
| `ask` / `typed` | 先取消进行中的回答，再裁决：规范化后不足 2 个字 → `ruling.resume{reason:"empty"}`；全是语气词 → `"noise"`；`via=speech`、上一次 `halt` 不是按钮、且与正在播的句子（或它与前一句的拼接）相似度 ≥ 0.6 → `"echo"`；否则 `ruling.commit{text, qa}` → `live.utt{seq, utt}`… → `turn.end{resume:{beat, utt}}` |
| `resume` | 取消进行中的回答；若有未收尾的回合，补发 `turn.end` |

- **每个 `ruling.commit` 之后恰好有一个 `turn.end`**，除非被更新的 `commit` 顶替。回答被 `halt` 取消后，`turn.end` 在这次打断「没有产生新回答」时补发（紧跟在 `ruling.resume` 之后，或在收到上行 `resume` 时）。
- brain 抛异常：`error{code:"brain_failed"}` 后照常 `turn.end`。格式不对的消息：`error{code:"bad_message"}`，连接不断。
- 回声相似度是「模糊子串」：`1 − (把听到的文本改成讲稿某个子串所需的最少编辑数) / 听到的长度`，规范化同 §9.2（NFKC、小写、只留字母数字）。听到的话里有讲稿里没有的疑问词（为什么、怎么、吗…）时不判回声，所以对着当前这句问「为什么 DE 垂直于 PC」不会被吞掉。

## 3 页面（`apps/web/src/voice/`）——给 WP3

**`apps/web/src/voiceBridge.ts` 是 WP5 建的**（开工时还不存在），只有类型：`PlaybackPos`、`VoicePhase`、`VoiceEvent`、`VoiceBridge`。WP3 的 `LessonPage` 与 `LocalVoice` 已按它接好。

```ts
import { VoiceClient } from './voice';
const voice = new VoiceClient();            // implements VoiceBridge
voice.on((e) => { /* 见下表 */ });
await voice.start(lessonId);                 // 连 /ws/session，开麦克风、VAD、语音识别（尽力而为，失败不抛）
player.onPosition((p) => voice.setPosition(p));   // beat/utt/state 变化时调一次，另约每秒一次
```

| 事件 | 页面该做的事 |
|---|---|
| `duck{volume}` | 播放器音量设为 `volume`（0.2 = 压低，1 = 恢复） |
| `pause{by}` | 暂停并记住位置；界面显示「在听」。若之前压低过，紧跟一个 `duck{volume:1}` |
| `drop` | 丢弃还没开始播的临场句（每次确认打断都会发；讲解中是空操作） |
| `resume{reason}` | 从暂停处续播（回声、噪声、没说话、学生按了继续） |
| `caption{text, final}` | 字幕 |
| `commit{text, qa}` | 立刻播一句本地缓存的垫话（`lesson.qas` 里 `_filler` 的任一句） |
| `live{seq, utt}` | `Player.appendUtt(utt)` |
| `turn.end{resume}` | 已排队的临场句播完后：清掉临场标记，停 600 ms，从 `resume.utt` 句首重播。可能重复收到，请幂等 |
| `phase{phase}` | `off / idle / ducked / listening / deciding / answering`，界面状态用 |
| `ready` / `closed` / `error` | 连接状态 |

- 方法：`interrupt()`（空格或按钮；正在听时再按一次 = 算了，继续）、`ask(text)`（文字提问）、`resume()`、`stop()`。`VoiceClient` 自己监听空格键（焦点在输入框时不拦截），页面不用再绑。
- `new VoiceClient({ url?, mic?: false, vad?: false, duck?, confirmMs?, silenceMs?, maxListenMs?, rulingMs?, deps? })`。`mic:false` 只留按钮和文字；`vad:false` 麦克风只用于识别，人声不自动打断。`deps` 可替换 WebSocket、麦克风、VAD、识别器（单测就是这么做的）。
- 状态机在 `machine.ts`，是纯函数 `step(state, input) → {state, effects}`：
  - `idle/answering` —人声→ `ducked`（音量 20%，发 `barge.onset`，同时启动识别）—300 ms 后人声仍在→ `listening`（暂停，发 `halt{by:"vad"}`）；300 ms 内人声已停 → 恢复音量，什么都没发生。
  - `listening` —识别终稿→ `deciding`（发 `ask{via:"speech"}`）—`ruling.commit`→ `answering` —`turn.end`→ `idle`；`ruling.resume` → `idle` 并续播。
  - VAD 触发的 `listening` 在人声停后 4 秒没有终稿（或总共 12 秒）→ 续播并上行 `resume`。按钮触发的 `listening` 不超时（学生可能要打字），再按一次才续播。
  - 8 秒等不到裁决 → 续播（`reason:"timeout"`）。连接断开 → 自动重连（1、2、4…10 秒），断开时若正在听会先发 `resume{reason:"closed"}`。
- **VAD**（`vad.ts`）：先试 Silero v5（`@ricky0123/vad-web` 的 `MicVAD`，用我们自己的带回声消除的流），加载失败退到 `rms.ts` 的能量门限。模型、worklet、onnxruntime 的 wasm 都用 Vite 的 `?url` 引入，**不需要改 `vite.config.ts`，也不需要拷贝静态资源**；这些文件在一个懒加载分块里（wasm 约 15 MB，只在开了语音时才下载）。`MicVAD` 只接受「目录前缀」，这里把整条 URL 放在前缀里、文件名落进 `#` 片段（见 `silero.ts` 的注释），升级 vad-web 时要复查。
- **语音识别**（`speech.ts`）：`webkitSpeechRecognition`，`zh-CN`，`continuous=false`，中间结果做字幕。Chrome 会把麦克风音频发到 Google 的识别服务；连不上（`network`）或被拒（`not-allowed`）时，`VoiceClient` 发 `error{code:"asr_unavailable"}` 并关掉 VAD 打断（否则每次暂停都问不出问题），按钮和文字照常。**没有识别器时人声不会自动打断**（`caps.vad = "none"`）。
- `/aec-test`：组件 `AecTest`，WP3 已在 `App.tsx` 里接了路由；也可以直接开 `http://127.0.0.1:5273/src/voice/aec-test.html`。参数：`?quiet=60&cues=10&gap=6&vad=rms&audio=<url>`。内置样例音频 `src/voice/assets/aec-sample.mp3`（p01 全部讲解句，edge-tts 合成，67 秒，405 KB）。

### 无人值守的浏览器冒烟（`apps/web/src/voice/tools/`）

用一个 WAV 文件当麦克风（`--use-file-for-fake-audio-capture`），不出声、不碰真麦克风。无头 Chrome 里 AudioContext 要加 `--disable-audio-output` 才会走时钟（`--mute-audio` 不行）。

```bash
ffmpeg -t 20 -i apps/web/src/voice/assets/aec-sample.mp3 -ar 48000 -ac 1 -c:a pcm_s16le -bitexact /tmp/speech.wav
cd apps/web
node src/voice/tools/vad-smoke.mjs /tmp/speech.wav                      # 开 /aec-test，读计数：VAD 是否加载、是否触发
node src/voice/tools/session-smoke.mjs /tmp/speech.wav [页面地址] [ws 地址] [课程 id]   # VoiceClient + 真会话服务
```

## 4 验收（实测）

| 命令 | 结果 |
|---|---|
| `scripts/py pytest services/tutor/tests/voice -q`（等价于 `uv run --no-sync --package tutor pytest …`） | **29 passed**，约 3 秒。含会话回环 `hello → ask → ruling.commit → live.utt → turn.end`、回声判 `resume`、`halt` 取消、edge 词表单调且覆盖 100%（联网；连不上时该条 skip） |
| `pnpm --filter web exec vitest run src/voice` | **20 passed**（状态机 9、`VoiceClient` 9、RMS 门限 2） |
| `pnpm --filter web typecheck` | 通过 |
| `vad-smoke.mjs`（真 Chrome 158，开发服务器与 `vite build` 产物各跑一次） | Silero 加载成功；8 秒语音触发 2–3 次并全部确认，8 秒静音 0 次；`vad=rms` 同样 2 / 0 |
| `session-smoke.mjs` 对 `tutor.app`（课程 p01） | 假麦克风播 b1.u1 → 压低 → 暂停 → Web Speech 识别出「先看题目」→ 服务端判 `echo` → 续播；文字问「为什么角BED是平面角」→ `commit`（q1）→ `live.utt` → `turn.end{b1, b1.u1}` |

## 5 没做完的

- **`/aec-test` 的外放人工实测没有做**（需要有人坐在扬声器前），所以没有 `docs/AEC-RESULT.md`，默认仍是 `local` 路由 + 语音打断开启。请人工跑一次，把页面给出的 Markdown 存成 `docs/AEC-RESULT.md`；误触发多就在页面上默认 `new VoiceClient({ vad: false })`。`rtc` 路由没有实现。
- 回声阈值按 §9.3 取 0.6。实测里 Web Speech 有一次把「先看题目」听成「今天看题目」，相似度正好 0.6，离边界很近。
- `AsrPort` 只有接口（`tutor.voice.asr`），服务端不识别语音，也不发 `asr.final`。
- 会话不落盘（`data/sessions/` 没有用到），断线重连后是新会话，不续传。
- 二进制帧会让该连接以 1011 关闭（客户端不会发）。
