# WP7 交接：端到端联调（2026-12-07）

## 改了什么

- `fixtures/scripts/p01.bs`、`p02.bs`：q6 加触发短语「向量」，p01 的 q3 加「对称」（WP6 报告的「可以用向量法做吗」落到 `_fallback`）；`fixtures/golden/p0x.lesson.json` 用 `build_golden.py` 重新生成，只多了这三个触发短语。
- `apps/web/src/voice/VoiceClient.ts`：`mic: false` 时不再创建识别器，`caps.asr` 为 `none`，页面右下角显示「文字问答」（WP3 报告的问题）。
- `apps/web/src/Home.tsx`：样例卡片在 tutor 有 `p01` / `p02` 时指向有声的托管课，否则指向 `golden-*`。
- `apps/web/playwright.config.ts`：Chrome 启动参数加 `--disable-audio-output`。本机自动化 Chrome 不加它时 `AudioContext.currentTime` 不走；加了以后真实的音频路径（解码 MP3、按可听时钟调度）在测试里跑通，只是不出声。
- `apps/web/e2e/demo.spec.ts`（新）：对真实三进程的端到端演示用例，栈没起时整组 skip；截图写到 `docs/demo/`（2026-12-07 起只有 `LT_DEMO_SHOTS=1` 才写那里，平时写 `apps/web/e2e/.results/`）。`LT_DEMO_COLD=1` 会先清空 `data/cache/tts`，用来测冷启动的备课耗时。`e2e/assets/unknown-p03.png` 是一张「未知题目」的图片。
- `scripts/bootstrap.sh`：最后备好 p01、p02 两节课。
- 删掉 `services/tutor/tests/test_scaffold.py`；两处「对方还是脚手架就 skip」的测试改成硬依赖。
- `README.md`（新）。

没有新增依赖，没有动根目录清单和锁文件。

## 实测（本机，2026-12-07）

- `pnpm test`：contracts 新鲜度通过；pytest 主环境 360 passed、ingest 41 passed；tsc 两个包通过；vitest 53 + 24 passed。
- `pnpm --filter web test:e2e`（`pnpm dev` 已起）：13 passed。
- `tutor-prep p01`：冷缓存 19.2 秒，24/24 句有声；`p02`：20.3 秒，25/25 句有声；缓存热时各约 1.7 秒。`--tts silent`：1.8 秒，全部 `interp`。
- 首页上传 `d1.png` → 可播放：冷缓存 18.7–19.5 秒（几乎全是 edge-tts），热缓存 0.3 秒。
- `src/voice/tools/session-smoke.mjs`（WAV 当麦克风）对真实栈：Silero VAD 压低 → 暂停 → Web Speech 识别 → 服务端判回声 → 续播；文字提问 → `commit` → `live.utt` → `turn.end`。

## 没解决的

- 扬声器真实出声、外放回声消除（`/aec-test`）仍需人工验证。
- `@mathjax/mathjax-newcm-font` 仍靠 Vite / vitest 别名解析（要改就得动依赖清单）。
- 每次上传都会新建一个 `data/lessons/l…` 目录，没有清理。（已解决，见 WP8-prep §2）
- tutor 以 `--reload` 运行，改动被监视目录下的任何文件（包括测试）都会重启进程，进行中的备课任务随之丢失。（已解决，见 WP8-prep §2）
