# fixtures/audio：v0.7 上行测试片段

给 v0.7 上行流水线（`apps/web/src/voice/uplink/`）和 Silero 的信号测试用（`docs/V05-ARCH.md` §9.3 验收 1、2，§10）。

## 来源与许可（FIX7：片段不入库）

- **全部是本机用 macOS `say` 合成的成人普通话**（`Tingting`，zh_CN；`Meijia`，zh_TW），再用 `afconvert` 转成 PCM16 单声道 WAV。不是任何人的录音，没有下载，**没有未成年人的声音**，也没有课中采集的音频。
- **许可：这些 WAV 不能随仓库分发。** Apple 的 macOS 许可只允许个人在本机使用系统语音，不允许再分发或公开其输出，所以 `*.wav` 和 `labels.json` 写在本目录的 `.gitignore` 里，**不提交、不发布**；每台开发机自己生成。仓库里只有生成脚本和本说明。
- 自动生成：`scripts/test-all.sh`（`pnpm test`）、vitest 和 Playwright 的全局 setup（`apps/web/test/ensureAudio.ts`）都会先跑 `make_fixtures.py --ensure`：缺哪个就在本机重建全部片段和标注；没有 macOS `say` 时什么也不做，用到片段的测试自己 skip。
- 手动：`scripts/py python fixtures/audio/make_fixtures.py`（重写）；`--check` 在临时目录重建并比对标注（2026-12-11 本机重建结果一致）。标注和片段总是一起生成，换了 macOS 语音版本也不会对不上。
- 如果将来需要能入库、能分享的片段：按 V05-ARCH §10 用 AISHELL-1（Apache-2.0）的节选，或成年人本人签字同意的录音，并写进 `THIRD_PARTY_NOTICES.md`。
- 片段之间、片段前后的静音是生成脚本补的数字零；测试里另加确定性的白噪声（种子固定，`apps/web/src/voice/tools/replay.ts` 的 `withNoise`），不入库。

| 文件 | 采样率 | 时长 | 内容 | 用途 |
|---|---|---|---|---|
| `ask-tingting.wav` | 16 kHz | 5.61 s | 1.2 s 静音 +「老师，为什么二面角是这个角？」+ 1.5 s 静音；逗号处有约 290 ms 的内部停顿 | 一句提问；内部停顿不能把一句劈成两句 |
| `two-meijia.wav` | 16 kHz | 5.83 s | 1.0 s +「等一下。」+ 1.5 s 停顿 +「我没听懂这一步。」+ 1.2 s | 两句之间门要关上再开 |
| `answer-tingting.wav` | 16 kHz | 2.48 s | 1.0 s +「负一」+ 1.0 s | 短作答；首字是清擦音 f（能量低，最容易丢首字） |
| `ask-tingting-48k.wav` | 48 kHz | 3.23 s | 0.8 s +「这一步是怎么来的？」+ 1.0 s | 经 `tap.worklet.ts` 的 48 k → 16 k 抽取再进流水线 |

总计约 755 KB（上限 3 MB）。

## 标注（`labels.json`）

每个语音段的 `start` / `end` 是**该片段采样率下的样本号**（另给 `start_ms` / `end_ms`）。

怎么来的：生成脚本把 `say` 的输出裁到第一个和最后一个绝对值超过 66（约 −54 dBFS）的样本，再按固定的静音长度拼接，所以段界是构造出来的、精确到样本。人工核对：按 32 ms 一帧打印能量包络（`#` > 0.02、`+` > 0.003、`.` > 3e-4），逐段看段界落在包络起落处、段内最长停顿（`ask-tingting` 逗号处 9 帧 ≈ 288 ms，其余 ≤ 1 帧）。没有人工逐句试听。

注意：段界取在 −54 dBFS，比测试里加的 −50 dBFS 噪声还低，所以噪声较大时检测器「晚几帧」是正常的（`answer-tingting` 的首字 f 在 −50 dBFS 噪声下 levelVad 晚 4 帧），测试按这个设了容差。

## 隐私

测试与回放工具只在内存里处理这些文件，不写任何音频。不要把学生的课堂录音放进这个目录。
