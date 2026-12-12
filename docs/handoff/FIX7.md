# FIX7：v0.7 复审缺陷修复

2026-12-11。输入是对 v0.7（`docs/handoff/V07.md`）的独立复审，共 14 条。全部处理了，没有跳过的；有几条只能做到「如实报告、加回归上限」，见各条说明和 §3。名字按 [`docs/GLOSSARY-V05.md`](../GLOSSARY-V05.md)，新增的几个已补进词表。

全程只用 mock 和脚本化场景：没读任何密钥，没新增依赖，没下载任何东西，没做 git 写操作。`pnpm dev`（5273 / 7860 / 7862）和协议模拟服务（7871，`--scenario cube,series`）是我起的两个进程组（各自 `start_new_session`），用完按进程组号停掉；3000 端口上另一个项目的 vite（PID 90504）没碰。

**`vad` 仍默认关**（`LessonPage.tsx` 只认 `vad=1`）。修复后回声门的「自打断」问题在仿真里没有了，但漏打断仍有若干格超过规格，真机外放测试（`docs/AEC-RESULT.md`）照旧是改默认值的前提。

## 1 各条状态

| # | 缺陷 | 状态 | 改了什么 | 证据 |
|---|---|---|---|---|
| 1 | 输出时延超过约 350 ms 时回声门自打断 | **已修** | `echoGate.ts`：时延搜索范围 0–300 → **0–640 ms**；`DelayMeter.best()` 新增 `edge`，峰值落在范围最后一格时当作「时延未知」（保持保守参考、不学耦合、不存设备值）；已有时延的设备如果攒够帧后峰值落在边上，时延改回未知；第一次估计要求相关 ≥ 0.8（攒够 120 帧后 ≥ 0.6，原来 0.5），因为范围外的时延会在范围内留下 0.5–0.65 的假峰 | 复审的 `bt.test.ts`：d 350 / 400 / 500 在 c 0.2、0.4 下误打断**全部 0.00 / 10 分钟**（修前 d 400 c 0.4 为 88.7，d 500 为 372–438），学到的 d = 360 / 408 / 496–504、k ≈ c。仓库仿真新增「长时延」一组（c 0.1–0.8 × d 300–600），误打断**全部 ≤ 0.60 / 10 分钟**。单测：d 400 / 560 学得出来，d 640（范围边上）保持未知且什么都不存 |
| 2 | 时延只在 `begin()` 后 2 s 内测一次，`setDevice()` 不重测 | **已修** | 时延改为只用**参考可听**的帧来测（`DelayMeter.add(…, minRef)`，各时延上参考都低于 `learnRef` 的帧不计），攒满 2 s 可听帧后评估，之后每 16 帧再评估，直到有可信估计为止；已有时延的则评估一次就停（原行为）。`setDevice()` 重置测量（含播放中途切换），并清掉判决窗 | 复审的 `delay.test.ts`：开头静音 1.8 s / 2.5 s、播放 20 s 时换设备，**都是 9/9 打断确认**、d = 96（修前 0/9、d = null）。仓库单测同样四种情况（另加开头静音 8 s） |
| 3 | 外放时任何 Silero onset 都让状态机压低到 0.2 并发 `barge.onset` | **已修** | `uplink/index.ts`：判决为 `echo`（外放播放中）时，检测器的 `onset` 先扣住，等回声门自己也 `dipOk` 了才发给 `VoiceClient`；这段人声没等到 `dipOk` 就结束则静默丢弃；判决不再是 `echo`（停播、耳机）时扣住的作废，由门的 `voiced` / `open` 走原路径 | 复审的 `onset.test.ts`：uplink 只发 `["detector"]`，**没有 `onset`**（修前有）。新单测：导师回声上的 Silero onset 不外发、不压低；学生随后开口时恰好发一次 `onset`；扣住的 onset 在回声门起疑前结束则什么都不发 |
| 4 | 复检把真学生打断判成回声；仿真报告的漏打断率偏低 | **已修** | `EchoGate.recheck(mic, voiced)`：测量窗最后一帧 Silero 仍在人声里就判 `voice`，绝不丢句（只取 `sileroWorker` 的状态，`levelVad` 的挂尾会罩住回声本身，不问它）。仿真：复检判回声的那次确认如果是真学生，记为**漏打断**（`dropped` 列），并把 Silero 建模成「句子本身 + 7 帧挂尾」的 oracle 传给复检 | 主扫描总体漏 1.8%（3320 句，其中 4 句是复检丢的、已计入）。新单测（uplink）：复检期间 Silero 仍在说话 → 不丢；Silero `quiet` 之后同样的电平 → 判回声（变异检查：去掉这个条件后该测试失败） |
| 5 | 验收 3 没达标，测试断言比规格松 | **已改成如实断言** | `echoGate.test.ts`：常量 `SPEC_MISS = 0.1`（规格）和 `KNOWN_FAIL_C08_MISS = 0.2`；c ≤ 0.6 按规格断言，c 0.8 明确标成「已知未达标」的回归上限；测试名写明哪部分达标；真实语音包络那条现在也断言漏打断（c 0.2 和 c 0.4 且 d ≤ 100 按规格，其余标已知未达标、上限 40%）；输出里列出所有超过 10% 的格 | 见 §2：验收 3 **未达标**（不是「部分达标」）：合成语音主扫描 c 0.8 有 3 格超 10%；长时延 c ≥ 0.6 / d ≥ 400 和 d ≥ 500 有多格超；真实语音包络 c 0.4 d ≥ 200 和 c ≥ 0.6 全部超 |
| 6 | 外放时的预录过时、不连续、丢学生的第一个音 | **已修** | `preRoll.ts` 重写：门关时**每一帧都进环**（带标记：被判为回声 / 播放中像人声 / 空闲时听到），跳帧（回声尾）时清空，所以环里永远是一段连续音频。开门时：耳机 / 空闲模式发最近 27 帧（864 ms），但不越过最近一个回声帧；外放模式发**最近一段像人声的连续帧**（段内允许 ≤ 12 帧停顿），往前多带 3 帧引入（安静的起音），最多 47 帧（1504 ms，`PRE_MS_MAX` 是 2000），最近 12 帧内没有人声就不发。外放时手动打断也只发这段人声（原来直接清空）。隐私：环最多 1.5 s，仍只在内存里 | 复审的 `preroll.test.ts`：`pre_ms 480`，帧号 **`[5000,5001,5002,6000…6011]`**（修前 `[1,2,6000…6011]`：60 秒前的帧拼在前面，起音 5000–5002 丢了）。e2e 外放：第一次 onset 比 halt 早 1118–1121 ms，在 1504 ms 之内 |
| 7 | 帧时间取主线程收到消息的时刻 | **已修** | `tap.worklet.ts` 每帧随 `{b, t}` 发出帧中点的上下文时间（`currentFrame` + 帧在本渲染量子里结束的位置）；新模块 `uplink/clock.ts` 的 `FrameClock` 用最近 64 帧（约 2 s）里最小的「到达 − 上下文时间」把它映射到 `performance.now()`（长任务只会让到达变晚，最小值不受影响；时钟真跳变时一个窗口内跟上）。课程页 uplink 和 `/aec-test` 都改用它；旧格式（裸 `ArrayBuffer`）仍兼容 | 单测：0.5 次 / 秒、100–250 ms 的长任务下，`FrameClock` 误差 ≤ 1 ms，按到达时间的误差 > 100 ms；`Decimator` 报的帧结束位置在 16 / 44.1 / 48 kHz 下误差 ≤ 2 个输入样本。仿真加了长任务模型：用 worklet 时钟时 c 0.4 / 0.8 × d 50 / 150 误打断 ≤ 0.61 / 10 分钟（与无长任务的基线相同）。注：我的仿真里按到达时间的那组这次也是 0，复审用他的抖动钩子测到 1.23；差别在随机种子和抖动建模，没有去对齐 |
| 8 | 流式 `open` 卡住时每句都等 | **已修** | `session.py`：`port.open` 与「这句已经关了」赛跑：句子关了之后 open 最多再等到它开始后 `STREAM_STALL_S` = 1.5 s（短句时健康但稍慢的握手照样能用流式），超过就放弃（`stall`），这句**立刻**退回整句识别；`timeout` / `unreachable` / `server` / `invalid_response` / `stall` 连续 `STREAM_STALL_MAX` = 2 次，本会话不再试流式；成功一次计数清零。open 刚好在放弃时成功的，那条流被 `abort` | 新 pytest：永不回 `session.updated` 的端点（`HangingPort`），三句话每句从 `utter.close` 到 `asr.final` 都 < 1 s，第三句不再调用 `open`，`stt_degraded` 只发一次；`unreachable` 一次 → 成功清零 → `server` 两次后放弃，第五句直接走整句。`test_v07_stream.py` 55 passed |
| 9 | `say` 片段的许可 | **已修** | `fixtures/audio/.gitignore` 忽略 `*.wav` 和 `labels.json`，**片段不入库**；`make_fixtures.py --ensure` 缺什么就在本机重建全部片段和标注，没有 macOS `say` 时说明一句、退出 0；`scripts/test-all.sh`、vitest 和 Playwright 的全局 setup（`apps/web/test/ensureAudio.ts`）都先跑它；用到片段的测试在没有片段时 skip（`signal`、`silero.fixtures`、`uplink`、pytest 的 `clip_pcm`）。README 和 `THIRD_PARTY_NOTICES.md` 写明原因和以后可入库的来源（AISHELL-1 Apache-2.0，或成年人签字同意的录音） | `git check-ignore` 确认 `fixtures/audio/ask-tingting.wav` 被忽略；`git status` 里 `fixtures/audio/` 只剩 `.gitignore`、`README.md`、`make_fixtures.py`。注意：这只解决「不再分发」；我对 Apple 许可的理解与复审相同，但没有法律意见 |
| 10 | 第三方声明不全 | **部分修** | `licenses/` 新增 `onnxruntime-LICENSE.txt`（MIT）、`silero-vad-LICENSE.txt`（MIT）、`vad-web-LICENSE.txt`（ISC，附注：npm 包声明 ISC 但没带 LICENSE 文件）；`THIRD_PARTY_NOTICES.md` 写明 ORT wasm 静态链接了 Eigen（MPL-2.0）、Abseil、FlatBuffers、protobuf-lite、XNNPACK 等，都不是 GPL / AGPL | **缺口**：ONNX Runtime v1.31.1 的 `ThirdPartyNotices.txt` 全文没有拷进来（npm 包里没有，这次不联网下载）。分发构建前要把上游 tag `v1.31.1` 的这个文件原样放到 `licenses/onnxruntime-ThirdPartyNotices.txt`；声明里列的组件清单是按 ORT 构建推断的，没有对照二进制核实 |
| 11 | 复检固定跳 5 帧 | **已修** | `EchoGate.recheckSkipFrames` = max(3, ceil((d + 15 + 64) / 32))，时延未知时按整个范围算（23 帧） | 单测：d 0 → 3、d 200 → 9、d 296 → 12；d 296 时导师回声尾落在第 6–9 帧，跳 5 帧会把它算进去判成「人声」，现在判回声 |
| 12 | 外放 e2e 的延迟数字有误导 | **已修** | `v07-voice.spec.ts`：同时打印「第一次 onset → halt」和「最后一次 onset → halt」，断言至少有一次 onset、**第一次 onset → halt ≤ 2.5 s** | 两次全量 e2e：第一次 onset → halt **1118 / 1121 ms**（2 次 onset），最后一次 → halt 251 / 252 ms。新设备上第一个候选在保守参考下压低后放弃，第二个才确认，这约 0.9 s 是已知代价（§3） |
| 13 | 手动打断防抖按来源分开 | **已修** | `VoiceClient.cut()`：按钮和空格共用一个 300 ms 防抖（§6.5） | `VoiceClient.v07.test.ts` 改写：双击、按键抖动、点击加空格（300 ms 内）都算一下；e2e `voice.spec.ts` 的「空格然后点按钮」中间补了 350 ms（与 `lesson.spec.ts` 相同） |
| 14 | 杂项 | **已修** | e2e 写到临时目录的 `lt-e2e-*.wav` 由 Playwright 全局 teardown 删除；`settings.spec.ts` 先等「音色」变成下拉框再选（修掉竞态）；`v04-flow` 往 `data/lessons` 写新课属于该用例的正常行为，没改 | 两次 e2e 结束后临时目录里 `lt-e2e-*.wav` 为 0 个；`settings.spec` 两次都过 |

## 2 仿真数字（离线，`ECHO_REPORT=1 npx vitest run src/voice/echoGate.test.ts --silent=false`）

和 V07 同一套回声模型。漏打断现在**包括复检丢掉的句子**；复检用 Silero oracle（见第 4 条，偏乐观）。

主扫描（正常音量 −26 dBFS，c 0.1–0.8 × d 0–200 × 噪声 −56 / −46 / −36 dBFS，60 格）：总体漏 **1.8%**（3320 句，4 句为复检丢弃）；误打断最差 0.61 / 10 分钟（c 0.8 d 50 −46），其余 0；c ≤ 0.6 每格 ≤ 5.5%；**超过规格 10% 的格：c 0.8 d 50 −36 dBFS 14.0%、c 0.8 d 200 −56 10.7%、c 0.8 d 200 −46 10.7%**。

长时延（−46 dBFS）：

| c \ d | 300 | 400 | 500 | 600 |
|---|---|---|---|---|
| 0.1 | 1.8% | 0 | 3.7% | 9.1% |
| 0.2 | 0 | 3.6% | 7.1% | **14.5%** |
| 0.4 | 0 | 1.9% | 9.4% | **13.0%** |
| 0.6 | 3.8% | **18.5%** | **16.7%** | **28.3%** |
| 0.8 | 8.9% | **24.1%** | **20.0%** | **37.9%** |

误打断全部 ≤ 0.60 / 10 分钟。漏得多的原因是物理上的：确认需要在「压低后的导师声」到达麦克风之后再听到 3 个热帧，时延越长，短句越可能先说完。测试对 c ≤ 0.4 且 d ≤ 400 按规格断言，其余是回归上限 45%。

真实语音包络（Tingting 当导师，学生两句，−46 dBFS）：误打断全 0；漏打断 c 0.2：0 / 0 / 3.3% / 6.9%（d 0 / 100 / 200 / 400），c 0.4：0 / 1.7% / **13.6%** / **16.9%**，c 0.6：5.1% / **15.0%** / **17.2%** / **22.6%**，c 0.8：**13.8%** / **21.7%** / **28.8%** / **32.8%**。

第一句：已存耦合 39/40；**没见过的设备 1/40**（V07 是 4/40）：时延范围放宽到 640 ms、第一次估计要求更高的相关，保守参考维持得更久。这是为了不再把错的时延和耦合存成设备值而付的代价。

## 3 测试

| 命令 | 结果 |
|---|---|
| `pnpm test` | **退出码 0**：`make_fixtures.py --ensure`；名表 0 命中（660 个文件）；契约新鲜；`golden_check.py check --mask-timing` 与 `check`：p01–p06 都匹配；`build_golden_v05 --check` 过；pytest **5736 passed, 2 skipped**；ingest 41 passed；tsc 0 错；vitest board-runtime 377 passed、web **603 passed** |
| `pnpm test:e2e`（自起 `pnpm dev` 5273 / 7860 / 7862 + mock 7871） | 第一次 82 / 83：`voice.spec.ts:118` 因第 13 条的共用防抖失败（空格后 300 ms 内点按钮现在算同一下），补 350 ms 等待后重跑全量 **83 passed，0 失败，0 skip**（4.8 分钟） |
| 复审复现脚本（scratchpad `v07rev/sim/`，用修后的代码跑） | `bt`、`delay`、`onset`、`preroll` 结果见 §1；`echo.test.ts` 不传 Silero 状态，所以它看到的复检丢弃数没变，这一条以仓库仿真和 uplink 单测为准 |
| 隐私 | dev 与 mock 日志里搜不到 `RIFF`、测试说过的话（「老师，」「为什么二面角」「负一」「正切值为什么」）；临时目录 `lt-e2e-*.wav` 0 个 |

## 4 改动的文件

- 回声门与上行：`apps/web/src/voice/echoGate.ts`、`uplink/index.ts`、`uplink/clock.ts`（新）、`uplink/preRoll.ts`、`uplink/gate.ts`、`uplink/tap.worklet.ts`、`VoiceClient.ts`、`AecTest.tsx`、`tools/tap-check.mjs`
- 测试：`echoGate.test.ts`、`uplink/{uplink,preRoll,gate,frames,tap.worklet,signal,silero.fixtures}.test.ts`、`uplink/clock.test.ts`（新）、`VoiceClient.v07.test.ts`、`services/tutor/tests/voice/test_v07_stream.py`、e2e `v07-voice.spec.ts`、`voice.spec.ts`、`settings.spec.ts`
- 服务端：`services/tutor/tutor/voice/session.py`
- 片段与测试基础设施：`fixtures/audio/.gitignore`（新）、`fixtures/audio/make_fixtures.py`、`fixtures/audio/README.md`、`apps/web/test/ensureAudio.ts`（新）、`apps/web/vite.config.ts`、`apps/web/playwright.config.ts`、`apps/web/tsconfig.json`、`scripts/test-all.sh`
- 文档与声明：`THIRD_PARTY_NOTICES.md`、`licenses/{onnxruntime,silero-vad,vad-web}-LICENSE.txt`（新）、`README.md`、`docs/GLOSSARY-V05.md`、本文

## 5 仍然存在的缺口

1. **验收 3 未达标**（§2）：c 0.8、长时延（≥ 400–500 ms）和真实语音包络下漏打断超 10%。误打断已全部在预算内。下一步仍是 WP7-C 提的分频带比较，或在时延长时放宽「压低后才确认」的要求（会增加误打断风险，需要仿真先证明）。
2. **范围外的时延**：640 ms 以外的时延，大多数情况下峰值落在边上被识别为未知；但在规整的合成音节上，700 ms 以上偶尔会在范围内留下相关 0.6–0.7 的假峰（单测里写明了）。真实语音加噪声的模型里假峰 ≤ 0.55，低于门槛。
3. **新设备第一句**更难打断（1/40）；`/aec-test` 测过的设备不受影响。
4. 复检用的 Silero 状态在仿真里是 oracle；真机上 Silero 漏掉很轻的学生时仍可能丢句。
5. 第 7 条：仿真里按到达时间那组没能复现复审的 1.23 / 10 分钟；修复的正确性以 `FrameClock` 单测为准。`/aec-test` 的 `?gate=fallback` 备用门仍按自己的 0–300 ms 搜索时延（只用于对比，不是课程页路径）。
6. 第 10 条：ORT 的 `ThirdPartyNotices.txt` 全文待拷入；vad-web 的 ISC 版权行是占位。
7. 第 9 条：片段不入库后，非 macOS 机器上这些测试会 skip（`server-asr`、`v04-flow` 两个 e2e 在缺片段时会直接报错而不是 skip）。
8. 外放 e2e 仍没有真实声学回声（Chrome `--disable-audio-output`），「不被导师自己打断」只靠仿真和真机测试。
