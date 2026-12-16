# V10-FIX1 交接：访问日志去查询串、段落栏「已掌握，可跳过」、`reindex`

日期：2026-12-16。提交：`1178353`（代码与测试），文档另一个提交。依据：[`docs/V10-ARCH.md`](../V10-ARCH.md) §15.5 的三条缺口（§3.4、§5.3、15.4 的隐私扫描），[`V10-A.md`](V10-A.md) §5，[`V10-E.md`](V10-E.md) §2 第 1 条，`docs/DEPLOY.md` 隐私一节的访问日志说明。没有调用付费模型，没有起服务，没碰 `data/`。`prep/prompts/__init__.py` 没动（哈希前缀仍是 `714c68c6afc39cb7`）。结果记在 V10-ARCH §15.6，§15.5 的缺口表已改。

## 1 改了什么

| 部分 | 文件 |
|---|---|
| 访问日志过滤器 | `services/tutor/tutor/accesslog.py`（新）、`services/ingest/ingest/accesslog.py`（新，同一份代码）；`tutor/app.py` 的 `create_app`、`ingest/app.py` 导入时安装 |
| 「已掌握，可跳过」：契约 | `packages/contracts/contracts/learner.py` 的 `LessonMastery`（`ts/index.ts` 重新生成） |
| 「已掌握，可跳过」：服务端 | `tutor/learner/primer.py` 的 `lesson_mastery`；`tutor/learner/api_stats.py` 的 `GET /{lid}/lesson-mastery` |
| 「已掌握，可跳过」：网页 | `apps/web/src/lesson/SchemeRail.tsx`（`recapStanzas`、`mastered` 属性、标记）、`learner/Primer.tsx`（`useLessonMastered`）、`learner/api.ts`（`lessonMastery`）、`LessonPage.tsx`（两处段落栏传 `mastered`） |
| `reindex` | `tutor/learner/reindex.py`（新）、`tutor/learner/cli.py`（子命令） |
| 文档 | `docs/DEPLOY.md`（隐私一节的访问日志、学习记录备份下面加 `reindex` 一段）、`docs/V10-ARCH.md`（§8.1 路由表、§15.2 第 7 条、§15.3、§15.4、§15.5、新 §15.6） |

### 1.1 访问日志

uvicorn 每个请求在 `uvicorn.access` 写一行 `client - "GET /路径?查询 HTTP/1.1" 200`，WebSocket 握手在 `uvicorn.error` 写 `client - "WebSocket /路径?查询" [accepted]`。`NoQuery` 过滤器把这些行里以 `/` 开头、带 `?` 的参数截到 `?` 之前，不丢行，别的日志行原样通过。

- **在哪装**：tutor 在 `create_app` 里（每种建 app 的方式都经过它），ingest 在 `ingest.app` 模块导入时。uvicorn 先 `configure_logging()`（dictConfig）再导入 app，`--reload` 的子进程也是先配日志后导入，所以 `pnpm dev`、DEPLOY 里的两条命令都生效；dictConfig 不清 logger 上已有的过滤器，`install()` 幂等。
- **路径段**：查了所有路由的路径参数，只有生成的 id（`lid`、`pid`、`qid`、`bid`、`material_id` …）、哈希和文件名（音频、图片），没有用户文字，所以路径整段保留。
- **开关**：`LT_ACCESS_LOG_QUERY=1` 保留查询串（排查用）。`--no-access-log` 照样可用，DEPLOY 里改成「可选」。
- vite 开发服务器不记请求行；协议模拟服务（`tutor.testing.provider_mock`）不是给使用者的服务，没装。

### 1.2 段落栏「已掌握，可跳过」

**段与考点怎么对应**：课程包的段没有考点（V10-E §2 当时没做的原因）。§3.4 规定检查题对不上小问时「给全题的考点」，这里同样处理：题的考点就是每一段的考点。§5.3 只要求在「已掌握考点的小结段」上标，所以：

1. 服务端 `lesson_mastery`：题 = `question_id`，或按 `lesson_id` 找到的唯一一道题（与课前卡、证据写入同一规则，`QuestionLookup.find`）；考点 = 与证据同样的快照（`evidence.snapshot`）里权重 ≥ 0.5（`stats.MASTERY_MIN_WEIGHT`，与掌握度计分同一条线）的考点；先 `ensure_fresh`，逐个看 `topic_stat(...).state`。回 `{question_id, topics, mastered, all_mastered}`，没有数据时是空表、`all_mastered: false`，不回 204。
2. 页面 `useLessonMastered(lessonId)`：有 `lt.learner`、不是 `golden-` 课时每个课 id 问一次；`all_mastered` 且 `topics` 非空才算；出错、没有学习者都当作没有。
3. `SchemeRail` 的 `mastered` 为真时，给小结段（`recapStanzas`：标题含「小结 / 总结 / 回顾」，`b0` 是读题段，读法与 `tutor/learner/evidence.py` 的 `stanza_kinds` 相同：按「读题 → 思路 → 检验 → 小结」的顺序第一组命中的词决定）在标题后加一个灰色小字「已掌握，可跳过」，按钮的 title 加一句「这节课的考点你已掌握，这一段可以跳过」。点它照常跳过去播；进度、自动播放、课里的一切都不变。

金样里有小结段的是 p08、p09、p10、p11（都是最后一段），p01–p06 没有（也没有段落栏）。两边的测试用同一张表核对读法。

### 1.3 `python -m tutor.learner reindex [--learner ID]`

设计里写作 `reindex --learner`；题库的 `python -m tutor.library reindex` 由另一个包在改，这次没动，放在学习者的命令行里（以后题库的 `reindex` 想加 `--learner` 开关，直接调 `tutor.learner.reindex.reindex` 即可）。

- 对每条带 `question_id` 的证据，按题库**现在**的标签算 sink 今天会写的快照（`QuestionLookup.find` → `snapshot`：权重 > 0、user > card > rule > model、user 权重 0 表示删掉、最多 5 个）和学科；与存的不同才改 `topics_json`、`subject`，并重写这条证据的 `evidence_topic`。有改动的学习者在**同一个事务里** `stats.rebuild`（考点统计、规则条目、`orphan`）。
- 不动的：没有题号的证据；题已不在题库里的证据（删卷不改历史，计入 `missing`）；保留期折进 `topic_stats.base_json` 的计数（证据已删，留在原考点下）。
- 幂等：第二次运行找不到要改的行，不 rebuild、什么都不写（连遗忘风险也不会因为时间变了被重写）。
- 输出只有计数：`learners evidence changed missing rebuilt topics questions seconds`；没有 `library.db` 时多一行 `library none`，什么都不改。日志一行 `learner evidence relabelled: learner=<id> changed=<n> topics=<n>`。tutor 开着也能跑（SQLite 锁加 busy timeout，与 `rebuild` 一样）。

## 2 测试

| 测试 | 内容 |
|---|---|
| `services/tutor/tests/test_accesslog.py`（新，4 个） | 经 uvicorn 自己的 `H11Protocol`（假 transport，不开端口）跑真实请求：装过滤器前请求行里有 `find=`，装之后三条请求行只有方法、路径、状态码，没有 `?`、百分号编码和原文；WebSocket 握手行去掉查询、别的 `uvicorn.error` 行不变；幂等、经过 uvicorn 的 `LOGGING_CONFIG` dictConfig 之后过滤器还在、`LT_ACCESS_LOG_QUERY=1` 不装；`create_app` 装上 |
| `services/ingest/tests/test_accesslog.py`（新，2 个） | 导入 `ingest.app` 后两个 logger 各一个过滤器、请求行去查询；两份 `accesslog.py` 的代码（文档串之后）逐字相同 |
| `services/tutor/tests/learner/test_reindex.py`（新，3 个） | 60 节课的证据（study / ask / check / self / play，6 道题）按旧标签经 `LearnerService.write` 增量写入；题库改标签（user 删一个、user 加一个、改权重、加一个、清空）后 `reindex`；与另一个库里**同样的证据按新标签增量写入**比：`topic_stats` 全部列（浮点逐位）、证据的 `subject` / `topics_json` / `evidence_topic`、规则条目都相等；隔一天再跑：0 改动、0 rebuild、三样都不变；题和卷删掉后它的证据与统计原样（`missing` 计数）；没有题库时不改；命令行两次运行的输出、未知学习者退出 |
| `services/tutor/tests/learner/test_recommend.py`（+1） | `/lesson-mastery`：没有数据时 `mastered` 空；按课 id 找到题、唯一考点掌握 → `all_mastered`；一个掌握一个薄弱 → 否；只有轻标签（< 0.5）→ 空考点；找不到题、不给参数、没有题库 → 空；未知学习者 404 |
| `services/tutor/tests/learner/test_evidence.py`（+1） | 金样课的小结段（与 vitest 同一张表） |
| `apps/web/src/lesson/SchemeRail.test.tsx`（新，5 个） | `recapStanzas` 对金样与边界标题；`mastered` 时只有小结段有标记、点它照常 `onJump`、进度文字不变；没掌握不标；`useLessonMastered` 每课只问一次、全部掌握才标，部分掌握 / 没有数据 / 500 / 没有学习者 / `golden-` 课都不标 |

`pnpm test`（`1178353` 加本文档）：**退出码 0**。名表 0 命中；契约新鲜；金样检查都过；主环境 pytest 7781 过、5 跳过；ingest 204 过；tsc 0 错；vitest board-runtime 619 过、web 839 过（67 个文件）。

## 3 与设计的出入

- 「已掌握，可跳过」按整道题判断、只标小结段（§5.3 的字面意思）；没做到「每段自己的考点」——课程包没有这种对应，要做得等检查题对到小问（V10-A §5 第 3 条）或写课时给段标考点。几道题共用一节课（按课找不到唯一的题）时页面不传题号，不标；课前卡也是这样。
- 小结段的读法在 TS 里复制了一份（`recapStanzas`），靠两边同一张金样表的测试防止走样。
- `reindex` 放在 `python -m tutor.learner` 下，不是题库 `reindex` 的 `--learner` 开关（见 1.3）。
- 访问日志的过滤器在 tutor 和 ingest 各一份相同代码（两个服务的环境分开，只共享 `contracts`；把日志过滤器放进契约包不合适），有测试比对。

## 4 注意

- 第一次整跑 web vitest 时（同时在跑 pytest，机器很忙）有 1 个用例失败，单独重跑两遍 839 / 839 全过，没定位是哪个，像是时间相关的偶发。
