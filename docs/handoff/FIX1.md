# FIX1 交接：v0.1 评审后的第一轮修复（2026-12-07）

基线是评审时的 v0.1。评审列了 15 条缺陷；这一轮分四个包并行修（改名、问答与时间、页面语音、备课与上传），最后联调一遍。本文是汇总，与 WP0–WP7 有出入的地方以本文和 [`WP8-prep.md`](WP8-prep.md) 为准；各 WP 文档里已就地更新的段落标了「FIX1」或日期。

## 1 缺陷处理结果

| # | 缺陷 | 结果 | 主要位置 |
|---|---|---|---|
| 1 | 问答匹配播错分支 | 已修。匹配器重写（点名、第几问要对得上），分支和触发短语补齐；见 §4 | `services/tutor/tutor/live/brain.py`、`apps/web/src/qaMatch.ts`、`fixtures/scripts/*.bs`、`fixtures/qa_vectors.json` |
| 2 | 契约和文法里的重名 | 已修。全仓库改名，`pnpm test` 第一步做名表检查；见 §2 | `scripts/check-names.py`、`docs/MVP-ARCH.md` §11 |
| 3 | 会话断线后提问没有反应 | 已修。断线退到本地回答并有提示，重连后切回 | `apps/web/src/voice/failover.ts` |
| 4 | 按钮打断后识别器无声结束，页面一直「在听」 | 已修。重听 2 次，然后提示打字，20 秒后自动续播 | `apps/web/src/voice/machine.ts` |
| 5 | 讲完以后（或两句之间）提问会重播上一句 | 已修。服务端只在确实打断了某一句时给续播点，客户端也忽略更早的续播点 | `services/tutor/tutor/voice/session.py`、`packages/board-runtime/src/player.ts` |
| 6 | 页面刚打开时的提问被丢掉 | 已修。socket 与麦克风并行打开；未就绪时的问题排队 | `apps/web/src/voice/VoiceClient.ts`、`failover.ts` |
| 7 | 外放打断没有实测 | **部分**。人声打断改为默认关闭（`?vad=1` 才开，页脚提示戴耳机）；`/aec-test` 的人工实测仍然没有人做，`docs/AEC-RESULT.md` 仍不存在 | `apps/web/src/LessonPage.tsx` |
| 8 | 一次配音失败得到半有声的课 | 已修。补配两轮，仍不齐则整节无声；`pnpm bootstrap` 结尾报告 | `services/tutor/tutor/prep/pipeline.py`，细则见 WP8-prep §1 |
| 9 | 结果比话先出现 | 已修。数值、关系标记都挂在说出它的那个词上；长公式拆成推导行和 `=值` 续行 | `fixtures/scripts/*.bs`、`fixtures/tools/check_reveals.py` |
| 10 | p02 收尾的转动把关键面转到背面 | 已修。`spin=-12`，面 BCC1B1 保持朝前 | `fixtures/scripts/p02.bs` |
| 11 | e2e 每次都覆盖 `docs/demo/*.png` | 已修。只有 `LT_DEMO_SHOTS=1` 才写 | `apps/web/e2e/demo.spec.ts` |
| 12 | 板书时长按 TeX 源码长度算 | 已修。按写出来的字形数算，不超过句末 + 350 ms；偏移 0 的提示点落在第一个词的 `t0` | `packages/board-script/boardscript/bake.py` |
| 13 | 没用到的直接依赖 | 已修。`apps/web` 去掉两个，`packages/board-runtime` 去掉一个（联调时补的），锁文件离线更新 | `apps/web/package.json`、`packages/board-runtime/package.json`、`pnpm-lock.yaml` |
| 14 | 上传没有大小上限 | 已修。tutor 边收边计数，40 MB，超出 413 | `services/tutor/tutor/api/routes.py` |
| 15 | 实现几乎都没有进 git | **未处理**，留给仓库主人决定（本轮按要求不执行任何 git 写操作） | — |

WP7 的三条遗留也一并解决（WP8-prep §2、§3）：同一份上传总是备到同一个 `data/lessons/l…` 目录并按 TTL 清理；备课任务在 tutor 重启后续跑；根目录有了 `pnpm test:e2e`。

## 2 改名对照

本项目的协议名、文法关键字和接口名避开一张保留名表。原名不写进仓库（包括本文、注释和提交说明），名表里只存哈希；下表只列「哪个位置现在叫什么」。完整规则在 `docs/MVP-ARCH.md` §11。

| 位置 | 现用名 |
|---|---|
| 脚本里的讲解段关键字 | `stanza` |
| `Lesson` 的段列表；契约类 | `stanzas`；`Stanza` |
| `pos` 与 `turn.end.resume` 的段字段 | `stanza`（段 id 仍写 `b1`…，句 id 仍是 `b1.u2`） |
| `jot` 的角色（`text` 动作的 `role`） | `headline` / `derive` / `remark` / `conclusion` |
| 页面侧「压低音量」事件；对应的阶段；可调参数 | `dip{volume}`；`dipped`；`dip` |
| 会话首帧；它缺失时的错误码 | `greet`；`no_greet` |
| 运行时与页面里跟着改的名字 | `seekStanza`、`STANZA_GAP`、`TrackEntry.stanza`、样式类 `.stanza` / `.stanzas` |

没有变的：`utt`、`ops`、`pos`、`halt`、`ruling`、`live.utt`、`turn.end`，材料标注样式 `rule / ring / frame / shade / bar`。

这一轮新增的名字（都过了名表检查）：页面事件 `caps{asr,vad}`、`route{route,reason}`、`listen{mode}`；类 `FailoverVoice`；状态机参数 `asrRetries`、`typeMs`；环境变量 `LT_DEMO_SHOTS`、`LT_E2E_BASE_URL`、`LT_E2E_INGEST_URL`、`LT_LESSON_TTL_DAYS`；课程目录里的 `job.json`。

检查方法：`scripts/py python scripts/check-names.py`（`pnpm test` 的第一步）。命中时报出文件、行号和应该改用的名字；第三方库的成员名在那一行写 `names-ok: <理由>` 豁免（v0.1 修完时是两处；v0.2 的函数内核又加了一处 SymPy 成员，现有三处）。

## 3 行为上的变化（给读过 WP0–WP7 的人）

**页面与会话**
- 人声自动打断默认关闭，`/?lesson=p01&vad=1` 才开。空格、按钮、打字不受影响。
- 页面用 `FailoverVoice(VoiceClient, LocalVoice)`：会话断开、3 秒内连不上或课程在服务端不存在时，由课程包里的问答分支在本地回答，聊天区有一行说明；重连后切回。
- `turn.end.resume` 可以是 null：提问时没有打断任何一句就不重播。
- `greet.caps` 报的是 socket 打开那一刻知道的能力，麦克风晚到时以页面事件 `caps` 为准。
- 按钮打断后没听到声音：重听 2 次 → 提示「没有听到声音。请输入问题，或者按空格接着讲。」→ 20 秒后续播。没有识别器时仍然一直等打字。

**脚本与烘焙**
- p01 有 13 条问答分支（q7–q13 是这一轮加的），p02 有 11 条（q7–q11）。q1–q6 的 id 没变。
- p01 多了两条 `prove`（`c3 = perp(BE, PC)`、`c4 = perp(BD, AC)`）；p01 共 38 句（讲解 11 句、问答 27 句），p02 共 35 句（讲解 13 句、问答 22 句）。
- `text` / `math` 动作的时长按字形数算，并且不晚于句末 + 350 ms。
- 新工具：`fixtures/tools/check_reveals.py <lesson.json>` 检查每个数值是否在说到它时才出现；`fixtures/tools/build_qa_vectors.py [--check]` 刷新或校验匹配向量。

**备课与上传**（细则在 WP8-prep）
- 配音要么全有要么全无；`load_tts("edge")` 不再套 `FallbackTts`。
- 上传课程的 id 是请求内容的哈希；`LT_LESSON_TTL_DAYS`（默认 7）到期清理；`job.json` 续跑。
- `POST /api/materials` 超过 40 MB 返回 413，`detail = {reason: "too_large", message}`。

## 4 问答匹配

规则在 WP6 §6。要点：问题和触发短语各读成「点到的名字」（`BD`、`A1M`、`B-PC-D`、第几问）和其余文字的字符二元组；两边各有对方没有的名字就不可能命中；没点名的问题够不着专讲某条线的分支；阈值 0.57。Python 和 TS 两份实现都要对上 `fixtures/qa_vectors.json`（p01 172 条、p02 153 条，外加 26 对单独的分数），分支和分数（1e-6）都比。

**联调时的独立复测。** 先只看题面和讲稿，不看触发短语，给每道题写了 15 句学生会说的话（其中 7 句碰巧已在向量里，换成了新的说法，所以 p01 的替换 2 句、p02 的替换 5 句是看过触发短语之后写的）。在修之前的匹配结果：

| | 命中正确分支 | 落到 `_fallback` | 播错分支 |
|---|---|---|---|
| p01 | 12 / 15 | 3 | 0 |
| p02 | 14 / 15 | 1 | 0 |

合计 26 / 30（87%）。四句没命中的：

| 题 | 问法 | 原因 | 修法 |
|---|---|---|---|
| p01 | 余弦定理那一步能再讲一下吗 | 没有讲余弦定理的分支 | 新增 q13（余弦定理代入），触发短语含关键词 `余弦定理` |
| p01 | 余弦值是负的说明什么 | q10 只有「余弦为什么是负的」一种说法 | q10 加 `余弦是负的`、`余弦值是负的`、`余弦是负数` |
| p01 | PC的长度是多少 | 没有分支以 PC 为名 | q4 的第一句本来就说了 PB、PC 的值，加 `PC等于多少`、`PC的长度`、`PB等于多少`、`PB的长度` |
| p02 | AM的长是怎么求的 | 「求」和「算」字面不同，多一个「长」字后掉到 0.55 | q5 加 `AM怎么求`、`AM的长怎么求`；各「怎么算」分支都补了「怎么求」 |

另外，被换掉的 7 句里有一句「为什么要过B作PC的垂线」原先在向量里记的是 `_fallback`，其实 q9 能答，加了触发短语。上一轮如实记成 `_fallback` 的问法里还顺手接上了几条：`PA垂直BD怎么来的` → q5、`BE的值怎么得到的` → q4、`余弦定理怎么用的` 和 `为什么余弦是负二分之一` → q13、`中线为什么垂直底边` → p02 q1、`第二问讲慢一点` → p02 q8。

修完以后又写了第二批（每题 10 句，其中 2 句已在向量里）：19 / 20，没命中的是「有没有别的做法」，两节课的 q6 都加了 `别的做法 / 其他做法 / 别的解法 / 其他解法`。两批 57 句现在全部经真实的 `/ws/session` 命中预期分支，并已加进 `qa_vectors.json`。

新增回答的数学核对：q13 说的是 cos∠BED = (BE² + DE² − BD²) / (2·BE·DE)，BE = DE = 2√6/3、BD = 2√2，分子 8/3 + 8/3 − 8 = −8/3，分母 16/3，得 −1/2；数值都来自内核槽位（`{=F.be}`、`{=F.bd}`、`{=F.cosphi}`），`packages/board-script/tests/test_fixture_answers.py` 用真内核断言同一个式子。q4 第一句里 PB = 2√2、PC = 2√3 也是槽位。

**仍然答不了的**（落到 `_fallback`，都在向量里记着）：没点名的问题（`为什么垂直`、`怎么算`）；题目条件类（`为什么PA垂直于底面`、`AA1等于多少`、`AB等于多少`）；脚本里没讲的推理（`三角形PBC为什么是直角三角形`、`AA1为什么垂直于AM`、`为什么取BC中点`、`角A1MA等于多少度`）；语音识别把字母认错的问题。`BED的面积是多少` 会被 `角BED等于多少` 接走，字面匹配分不开。

## 5 实测（本机，2026-12-07，联调后）

| 命令 | 结果 |
|---|---|
| `pnpm test` | 退出码 0。名表检查 221 个文件、20 行、0 命中；契约新鲜；pytest 主环境 778 passed、ingest 41 passed；tsc 两个包通过；vitest 55 + 44 passed |
| `scripts/py tutor-prep p01` / `p02`（真 edge-tts） | 都是 `ready`；p01 38/38 句有声、13 条分支，p02 35/35 句有声、11 条分支；`check_reveals.py` 对两个 `data/lessons/*/lesson.json` 都报 ok |
| `pnpm test:e2e`（`pnpm dev` 起在默认端口） | 19 passed，0 skipped：`demo.spec.ts` 5、`lesson.spec.ts` 8、`voice.spec.ts` 6；跑完 `docs/demo/*.png` 字节不变 |
| `LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts` | 5 passed，`docs/demo/` 16 张里重写了 15 张；`upload-2-preparing.png` 要冷缓存才截得到，另用 `LT_DEMO_COLD=1` 跑了上传那一条（上传到可播放 27.8 秒），跑之前把 `data/cache/tts` 挪开、跑完并回去 |
| 57 句新问法经 `/ws/session`（`typed`） | 57 / 57 命中预期分支 |

## 6 没做完的

- `/aec-test` 的外放实测和 `docs/AEC-RESULT.md`（缺陷 7 的后半）。做完再决定人声打断是否改回默认开启。
- 真实扬声器出声仍只在自动化 Chrome 里验证过。
- 缺陷 15：实现没有进 git。
- `docs/MVP-ARCH.md` §4.4 和 §9.2 里的脚本例子还是旧的提示点位置和触发短语，只当示意。
- 配音不完整的警告在页面上只是聊天区的一行系统消息。
- 没有识别器（或识别器报致命错误）时，按钮打断后仍然一直等打字，不会自动续播。
- 阶段为 `off` 时空格和「打断提问」不起作用（只有问题会排队）。
- `session-smoke.mjs` 改成传 `vad: true` 之后没有重跑（它会把音频发到 Google 的识别服务）。
- `write_package` 在删除旧目录和改名之间被强杀仍可能丢掉那个课程目录（原有的窄竞态）。
- 本轮的 e2e 在 `data/lessons/` 里留下了几个 `l…` 目录，到期后会在下一次上传时清掉。
