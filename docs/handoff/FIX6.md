# FIX6 交接：v0.6 独立评审后的修复

2026-12-11。基线是 HEAD `79427e4`（v0.5）加上没提交的 v0.6 改动（见 [`V06.md`](V06.md)）。独立评审给 v0.6 列了 12 条缺陷（#1–#11 加一组小问题 #12）。本文记录修完后的状态。**与 V06 系列文档有出入时以本文为准。**

全程只用 mock：`FakeChat` / `SlowChat` 脚本化场景、`tutor.testing.provider_mock`、mock / 静音 TTS，以及真编译器、真内核、真核验层。没读任何密钥，没新增依赖，没做 git 写操作。e2e 在默认端口（5273 / 7860 / 7862）起 `pnpm dev`，模拟服务开在 7871（`--scenario cube,series`），两者都是我起的进程组，用完按 PID 停掉；3000 端口上另一个项目的 vite（PID 90504）没碰。

## 1 结果

| 要求 | 结果 |
|---|---|
| 12 条缺陷 | #1–#11 都修了；#12 三个小问题都修了。#1 的「编译器标出泄露答案的 qa 分支」和 #4 的「后面各段的讲稿」没做，理由见 §4 |
| `pnpm test` | 退出码 0（最后一次在全部改动之后跑）：check-names 0 命中（596 个文件）；契约新鲜；`golden_check.py check --mask-timing` 显示 p01–p06 与 `v04.sha256` 一致（files、build、compiled）；`golden_check.py check` 与 `v06-timing.sha256` 一致；p08 / p09 金样新鲜；pytest 5641 过、2 skip（真实服务冒烟，要密钥）；ingest 41 过；tsc 干净；vitest：board-runtime 366 过，web 147 过 |
| `pnpm test:e2e`（`pnpm dev` + 模拟服务） | 最后一遍全量 **75 过、0 失败、0 skip**（3.7 分钟），见 §3 |

## 2 缺陷

评审的复现脚本在评审 scratchpad 的 `v06rev/` 里。下表「证据」一栏写的是改完后复现脚本的输出，以及对应的回归测试。

| # | 缺陷 | 处理 | 证据 |
|---|---|---|---|
| 1 | 预制 qa 分支在提问期间说出答案 | **已修。** `LiveBrain._route`：命中的分支先过同一个 poll 守卫（`vetlive.poll_leak`，对「正在作答的 poll + 当前段及以后的 poll」，会话已关掉的 poll 不算）。分支有一句泄露时：有临场模型就交给模型（模型的句子照样过守卫）；没有模型只播泄露之前的那几句（思路，不给答案），一句都不剩就播 `_fallback`。`match` 与 `answer` 用同一个判断。`AskContext` 新增 `closed`（会话已关掉的 poll），`pending_polls(..., closed)` 不再把它们算进去 | 真 tutor 上 `ws_probe.py`：「零点怎么求」→ `q3` 只播「先提公因数……拆成两个一次因式」，没有「x 等于负一」；随后「负一」→ `right`。在 k2 问「减区间是什么」→ `q7` 只播前两句，没有「减区间是负一到一」。测试：`services/tutor/tests/voice/test_fix6_session.py` 里 3 条分支测试 |
| 2 | 新上传（边备边播）的课在备完之前到达的 poll 从不判分 | **已修。** ① 备课管道在每次推 `stanza.ready` 之前把服务端那一份（含 `key`）交给 `on_lesson`；`LessonStore.partial` 存在内存里，`LessonStore.lesson(id)` 在课没备完时返回它，任务结束时清掉；② 会话因此能 greet 一节还在备的课；`LiveBrain.refresh()` 每次取最新的那一份（更多的段、poll，`ready` 后的正式课和课程包），会话在每条 `pos` / `reply` / `poll.timeout` / 提问前调用 `_refresh()`，重新建索引（`_polls`、句子顺序等） | 测试：`test_v06_stream.py::test_fix6_a_poll_of_a_lesson_still_being_prepared_is_judged`（真管道、真路由、配音放慢：poll 推出后、`ready` 之前，会话判分 `right`，判分时课的状态仍不是 ready）；`test_fix6_session.py::test_a_streamed_lesson_judges_its_polls_before_it_is_ready`（后推来的 open 和 choice poll 都判分） |
| 3 | 开发服务器把完整的服务端课程包和讲稿交出去 | **已修。** `apps/web/vite.config.ts`：`fs.allow` 只剩 `apps/web`、`packages`、`node_modules`；`fs.deny` 加 `**/data/**`、`**/*.bs`、`**/fixtures/scripts/**`（保留 `.env`、证书、`.git`）；`/fixtures` 中间件只送 `fixtures/golden/` 下的文件，不再认 `.bs` | `pnpm dev` 下 curl：`/@fs/<repo>/data/lessons/p03-poll/lesson.json`、`…/script.bs`、`/@fs/<repo>/fixtures/scripts/p03-poll.bs`、`data/settings/providers.json`、`README.md` 全是 403；`/fixtures/scripts/p03-poll.bs` 返回页面的 index.html（SPA 回退，不是讲稿）；`/fixtures/golden/p01.lesson.json` 仍是 200 |
| 4 | 页面那一份在 `figs` 和 `qas` 里仍有答案，`answer_leaks` 不查那里 | **已修（图、问答、其他 poll 的选项）。** `boardscript.poll.trim_answers(lesson, closed=())` 在原来的裁剪之后，对每个有 `key` 而不在 `closed` 里的 poll 再裁一遍（`trim_pending`）：图里写出期望值的标注（`tex`、`xtex`、表格格子、刻度等字符串）置空；别的 poll 的选项里写出它的，置空（连同卡片 op 里的那份）；qa 分支在第一句说出它（或说出 choice 的正确字母 / 序号）之前截断，一句不剩就不下发。`answer_leaks(page, server, closed=())` 也查这三处（以及别的 poll 的问题句和提示句）。所有出口都走它（`GET`、倍速包、SSE）。会话关掉一个 poll 后，页面带上自己的会话 id 再取一次（`GET /api/lessons/{id}?session=<sid>`，倍速包同样可带）：服务端按这个会话已关掉的 poll 裁，标注和选项回来；页面用 `withOpened`（`apps/web/src/lesson/opened.ts`）把它们合进当前的包、倍速包和之后推来的段，不会再被裁回去（重连后的新会话那一份更「紧」，不采用）。会话登记在 `session._OPEN`，只在内存 | `page.py` 那份裁剪后：`pieces.f` 的 tex 为 `''`、`pts.A.xtex` 为 `''`、刻度 `-1` 为 `''`；k2 选项 A、B 为空（含 k1 的 -1），C 保留；q3 只剩第一句，q7 / q10 / q11 不下发；`answer_leaks` 对未裁那份报出 13 处。测试：`test_poll_export.py` 新 3 条；`test_fix6_session.py::test_the_page_copy_gives_a_closed_polls_labels_back_to_its_session`（真路由 + 真会话：关掉 k1 前 `xtex` 为空，之后是 `-1`，陌生会话 id 拿到的是裁过的那份）；`opened.test.ts` 2 条 |
| 5 | 会话按需揭晓任何 poll 的答案，问之前就可以 | **已修。** 会话记下播放到过的最远一句（`_furthest`，按课里句子的顺序）和播放过的提问句（`pos{state: playing}` 落在 `poll.<id>.ask.*`）。一个 poll 只有「到过它 `after` 段的最后一句」或「它的提问句播过」才算到达；`pos{polling}` 对没到达的 poll 不打开；`reply` / `poll.timeout` 只认 `self._polling` 那一个已到达的 poll，否则回 `error{code: poll_not_open}`（页面的 ruling 计时到点后照常重新等待）。页面重连或重新 greet 时（`ready` 事件）若正停在一个 poll 上，先报 `after` 段最后一句、再报等待、再 `pollOpen`（`reopen()`） | `probe_session.py`：刚 greet 就 `reply{k2, B}`、`reply{k2, C}`、两次 `poll.timeout{k1}`、伪造的 `pos{polling}` 后答 k3，全是 `poll_not_open`，一条 `poll.result` 都没有（脚本因此一直等 poll.result，超时退出）。测试：`test_v06_session.py` 新 3 条（`test_a_poll_not_reached_reveals_nothing` 等）；原测试的 `polling()` 帮手改成先报提问句在播、再报等待 |
| 6 | 学生加了解释，对的答案被判错 | **已修。** 判分器先删掉「因为 / 由于 …」从句；按 `，；。` 分句读：每句取「x 等于」之后的值（有多个「x 等于」时各段都要一致），没有就取最后一个带值的「等于 / 是」之后；只要有一句点名了未知数（「所以 x 等于负一」），就只看这类句子；各句的值不一致 → `unclear`，不判 `wrong` | 「负一，因为x加一等于零」`right`；「较小的是负一，较大的是一」`unclear`；「x等于负一或x等于一」`unclear`；「x加一等于零，所以x等于负一」`right`；「导数等于零时x等于负一」仍 `right`。向量 `fix6-01`…`09` |
| 7 | 判分器把错的、否定的答案判对 | **已修。** 更正词（不对 / 错了 / 应该是 …，「对不对」不算）后面要有值才算更正，只取更正之后那段；末尾的「不对」后面什么都没有，就当前面说的都被划掉 → `unclear`；「A和B都不对」同理；「正负一」「±1」读成两个值（对一个数是含糊 → `unclear`，对集合是集合）；「选N」而 N 又等于某个选项的值时 → `unclear`（「选项二」「第二个」仍按序号） | 「29不对」`unclear`；「A和B都不对」`unclear`；「正负一」「x等于正负一」`unclear`；「选二」「选2」「选四」（choice_num，A=2、C=4）`unclear`；「二十九对不对」仍 `right`。向量 `fix6-10`…`22`；原向量 `choice_num-07`（「选二」→ right B）**有意改成** `unclear` |
| 8 | 判分器把等价写法判错 | **已修。** 「根号 X 分之 Y」多一种读法 √(Y/X)；「的 N 倍」= ×N，「的一半」= ÷2；U+2010–2012 折成减号；百分数按小数比（67% = 0.67，按两位小数四舍五入的规则）；弧度角的期望，不带单位的数也按度试一次；单调区间（内核读成「…到…」的区间）只比端点，开闭不论 | 「根号三分之二」「根号六的二倍」「67%」「百分之六十七」「‐1」、弧度 2π/3 答「120」、k2 打「[-1,1]」全是 `right`；「百分之六十六」`unclear`；不等式解集「[1,3]」对 (1,3) 仍 `wrong`。向量 `fix6-23`…`35`；`test_degrees_only_when_the_slot_is_in_degrees` **有意改了期望**（「一百二十」对弧度 2π/3 现在是 right，「六十」是 wrong） |
| 9 | 临场回答的 poll 守卫不认选项字母 | **已修。** `boardscript.poll.letter_leak`：choice poll 的正确字母或序号，紧挨着「选 / 是 / 为 / 答案 / 正确 / 对 / 选项」之一（「正确的是 A」「A 对」「选第一个」「应该选A」），就算说出答案；「A 点在 D 点的左边」不算。`poll_leak` 对说的话和板上写的字都查；qa 分支的截断用同一个函数 | `LiveAnswerer(p03-poll).compile_sentence(1, [], Sentence("> 正确的是 A。"), at=("b3","k2"))` 现在抛 `Fallback("poll")`。测试：`test_v06_live.py::test_fix6_the_right_letter_…`、`test_poll_export.py::test_a_choice_letter_in_a_qa_branch_counts` |
| 10 | （v0.6 之前就有）没核过的「负一」能通过严格规则 | **已修。** `strict.chinese_problems`：前面紧挨「负 / 正」的汉字数一律算数（不再按「看一看」的规则放过）；`poll._hit_text` 先折财务数字（负壹 = 负一） | 精确档 b6 处「极大值是负一。」「函数在负一处取极小值。」、k1 处「较小的根是负壹。」都报 `汉字数词`，走回退。测试：`test_v06_live.py::test_fix6_a_signed_numeral_is_a_number` |
| 11 | （读代码得出）poll 中途在 `ready` 后重新 greet，会丢掉 poll 状态 | **已修。** ① 有了 #2，边备边播的课一开始就连上会话，`ready` 后不再需要重新 greet（只有 `lesson_not_found` 时仍会）；② 页面在每次 `ready`（会话路由）时，若正停在一个没结束的 poll 上，调 `reopen()`：报位置、报等待、`pollOpen`，下一次作答照常是 `reply` | tsc；e2e v06-poll 全过。没有专门的浏览器测试（需要在 poll 中途断开会话） |
| 12 | 小问题 | **已修。** ① 三个 Finder 副本（`pnpm-lock 2.yaml`、`data/lessons/p04/script 2.bs`、`data/lessons/p04/kernel 2.json`，都是较旧的版本，与正本不同）移到了 `~/.Trash/live-tutor-fix6-strays/`（可恢复，没有永久删除）；`data/cache/tts/` 里另有约 650 个「* 2.*」缓存副本，评审没列，没动。② `scripts/test-all.sh` 先跑 `golden_check.py check --mask-timing`（内容对 v0.4），再跑 `check`（v0.6 时间）。③ 断行：箭头（→ ⇒ …）不出现在行首；文字里的关系符（⊥ = ∥ …）不出现在行尾；以关系符或箭头结尾的行内公式（`BD\perp`、`\Rightarrow`）和后面的字不分行；用带空格的箭头连起来的步骤链（标题行）只在步骤之间断行 | `layoutDigest` 快照 p01–p04、p06 变了，逐行看过：p01 / p02 b2.u4 从「…⇒ BD⊥」/「平面 PAC」变成「…=A」/「⇒ BD⊥ 平面 PAC」；p03 / p04 / p06 的标题行从「…→ 比极」/「值和端点值」变成「…→」/「比极值和端点值」。e2e 基准重录 4 张（`p01-4-construct`、`p01-6-answer`、`p04-1-balancing`、`v06-p01-derive-100`），看过。测试：`layout.test.ts` 新 2 条 |

## 3 e2e

- 第一遍全量（改断行规则之前那一版）：70 过、5 失败。4 条是断行改变带来的截图差异（预期中）；1 条是 `settings.spec.ts`「音色」下拉框还没出现（`Element is not a <select>`），单独重跑通过，与本次改动无关（没改设置页）。看第一遍的 p04 截图时发现「配系|数」在词中间断开，于是加了上面 ③ 的「步骤链只在步骤之间断行」，再看截图、重录 4 张。
- 第二遍全量（全部改动之后）：**75 过，0 失败**，3.7 分钟。之后按 PID 停掉了我起的 `pnpm dev` 进程组和模拟服务；3000 端口上的 vite 仍在。
- `v06-poll.spec.ts`（p03-poll，验收 10）两遍都过：页面拿到的课里 k1 的标注被裁掉，判分后取回。

## 4 缺口

- **#4 只裁了图、问答分支和别的 poll 的选项。** poll 之后各段的讲稿和板书仍在页面那一份里（例如 b3 说「x 等于负一」），懂开发者工具的学生往后翻能看到。要真正做到「整份课程包里搜不到」，需要把课程包按 poll 分批下发（服务端按会话已关掉的 poll 放出后面的段），这会改变离线时「继续主轨」的行为（§3.4 第 6 条）、拖动进度条越过 poll、倍速包和边备边播的推送，改动面太大，这次没做。图的**曲线数据本身**（采样点、刻度的位置）也不裁：图画出来就看得到。离线时（走本地分支）被裁掉的标注和选项不会回来，后面那几段的图少几个标注，choice 卡片少几个选项（离线时 poll 本来就跳过）。
- **#1：** 没让编译器把「说出还没问的 poll 答案」的 qa 分支标出来。p03-poll 的 q3、q7 等在 poll 结束之后是正当的回答，报错会拒绝正常的手写课，而加 `warnings` 会让页面把它当提示说出来；运行时的守卫已经覆盖。没有模型时截断后剩下的句子可能显得没说完。
- **#5：** 「到达」是按页面报的位置判断的，伪造位置的客户端仍能先报 `after` 段最后一句再答题。播放器跳过 `after` 段最后一句直接跳进提问句（拖进度条）时，靠「提问句播过」这一条判断到达。
- **#2：** 备课中的课没有课程包（`script.bs` 还没写），临场模型回答在 `ready` 之前走 `_fallback`；`ready` 后 `refresh()` 换上正式课和课程包。
- **#6–#8：** 判分仍是规则式的。评审 `cases.tsv` 里没列为缺陷的几条仍不同：「二十九二十九」`unclear`（评审期望 right）、「一二九」`unclear`（期望 wrong）、「0.81」对 √6/3 是 `unclear`（截断，期望 wrong）、「f(-1)」`right`（期望 unclear）、「三分二」「半」`unclear`；`cases2.tsv` 里麦克风收到导师自己的提示句（「提示一下：让括号里…」）判 `wrong`（pass），属于回声问题，没处理。「选二」这类在选项值不含 2 时仍按第二个选项。单调区间的判断依据是期望读法里的「到」字。
- **#11：** 没有浏览器端的断线重连测试。
- 仍然没有调用过任何真实模型服务。
