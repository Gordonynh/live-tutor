# WP8 交接：备课与上传的加固（评审缺陷 #8、#11、#13、#14 与 WP7 遗留）

2026-12-07。范围：`services/tutor/tutor/{prep,tts,api}`、`scripts/bootstrap.sh`、根目录与 `apps/web` 的清单、`apps/web/e2e/demo.spec.ts`、`apps/web/playwright.config.ts`。本文与 WP6 / WP7 有出入的地方以本文为准。

## 1 配音：要么全有，要么全无（#8）

- `prep/pipeline.py: voice()`：一批配完后，失败的句子（抛异常，或结果里没有音频）再补配，最多两轮（间隔 1 秒、3 秒）。一轮里连续失败 3 句就提前收场，剩下的留给下一轮；引擎从头就不通时只补一轮。
- 补配后仍有句子没有声音：**整节课改为无声**（所有句子 `audio: null`、`timing: "interp"`），课程状态仍是 `ready`，`lesson.warnings` 里有一条「配音不完整（原因）：N/M 句重试 2 次后仍然失败，整节课改为无声…」。不再出现一部分句子有声、一部分无声的课程包。
- 选「整节无声」而不是「状态失败」的理由：§9.3 规定 edge-tts 不可用时课程照样能播，这条路径也是离线测试路径；已配好的句子留在 `data/cache/tts`，重新备课只会再请求失败的那几句。
- 没有可读文字的句子（引擎抛 `TtsError` 而不是 `TtsUnavailable`）保持无声，不算失败，另有一条警告。
- `prep/tts.py: load_tts("edge")` 不再套 `FallbackTts`，流水线直接拿到 `TtsUnavailable`，警告里因此带上了原因。`FallbackTts` 仍在 `tutor.tts` 里，改成连续 3 次 `TtsUnavailable` 才进入冷却，并提供 `reset()`。
- `pnpm bootstrap` 结尾有一段 `== voicing`，逐课报告 `voiced 24/24`、`NOT FULLY VOICED: 0/24 …（原因）` 或 `NOT PREPARED`；无声的课不算错误，退出码不变。`tutor-prep` 的退出码也不变（0 = ready）。

## 2 上传

- `POST /api/materials`（#14）：边收边计数，上限 40 MB（与 ingest 相同）。超过即 413，`detail = {reason: "too_large", message}`，不会转给 ingest；带 `Content-Length` 的请求不解析就拒绝。被拒绝的请求体会被读完丢弃（最多 4 倍上限），这样浏览器和 Vite 代理拿到的是 413 而不是连接被重置。没有 `file` 字段是 422。
- `POST /api/lessons`：课程 id 是请求内容的哈希（`l` + `sha256(material_id + 文本)` 的前 10 位十六进制），同一份材料或同一段文字每次都备到同一个 `data/lessons/l…` 目录，不再每次上传新建一个。重复请求会重新跑一遍流水线（配音有缓存，约 0.3 秒，脚本改了也能生效）；同一请求正在备课时直接返回同一个 id，不重复起任务。ingest 的材料 id 本来就是文件哈希。
- 清理：每次新建备课任务时，删除超过 `LT_LESSON_TTL_DAYS`（默认 7，`0` 表示不删）没有写入、也没有被 tutor 进程读过的上传课程。只动生成的 id（`l` + 10 位十六进制）和它们的 `.tmp` 残留；`p01`、`p02`、`tutor-prep --id …` 的包不动。之前留下的 `l…` 目录到期后会在下一次上传时删掉。
- 续跑：任务开始时在课程目录写 `job.json`（请求本身），正常结束时删除。tutor 启动时（路由的 lifespan）发现 `job.json` 就重新跑这个任务，所以 `pnpm dev` 重载不会再让备课中的课程变成 404；正常关停（重载、Ctrl-C）不计次数，进程被强杀累计 3 次后放弃，状态为 `failed / internal_error`。
- `pnpm dev` 的 `--reload-dir` 收窄到四个源码目录（`services/tutor/tutor`、`services/kernel/kernel`、`packages/board-script/boardscript`、`packages/contracts/contracts`），改测试文件不再重启 tutor。

## 3 端到端测试

- `pnpm test:e2e`（根目录，新）等于 `pnpm --filter web test:e2e`。
- `demo.spec.ts` 的截图默认写到 `apps/web/e2e/.results/`；只有 `LT_DEMO_SHOTS=1` 才写 `docs/demo/`（#11）。
- `LT_E2E_BASE_URL`：对一套已经起好的、不在默认端口上的服务跑测试（此时不自动起 Vite）；`LT_E2E_INGEST_URL`：`demo.spec.ts` 检查 ingest 是否在线用的地址。
- `apps/web` 去掉了没有用到的依赖 `mathjax`、`zustand`（#13），锁文件已更新。`packages/board-runtime/package.json` 里还有一个同样没被引用的 `mathjax`，不在本包范围内，没有动。
