# V09-FIX1 v0.9c 联调：交接

日期：2026-12-16。v0.9c 四个包都已提交（`6e0b5c8` I0 契约、`cdaf822` J 模型辅助、`3294c2f` + `8c4d4dd` K 答案对照与文档、`eb15f4c` I 校对）之后的第一次合起来跑。v0.9c 的落地状态写在 [`docs/V09-ARCH.md`](../V09-ARCH.md) §17，本文记改了什么、为什么。没有改契约、没有改备课的产物和 `lesson_key`，`prep/prompts/__init__.py` 的哈希仍是 `714c68c6afc39cb7`。

## 改动

| # | 内容 | 文件 |
|---|---|---|
| 1 | `answer_check` 原生：`LibraryStore._summary`（卷视图、搜索、详情、v1.0 推荐里的题）、`link`、`question_state` 直接读这一列；新方法 `answer_checks(qids)`；`PrepWatcher.apply` 发的 `question` 事件带上它；队列 `_announce` 在比对改了这一行时把新值放进紧接着发出的事件。删掉 `answers.attach`（包 `_summary` 和 `publish` 的那层）和 `PrepQueue.attach` 里的调用 | `services/tutor/tutor/library/{store,events,queue,answers}.py` |
| 2 | 「一致」收紧：课的最终答案 = 课的结论行（见下） | `services/tutor/tutor/library/answers.py` |
| 3 | 网页：题目行的小标记、详情抽屉里同样的标记、`question` 事件按快照覆盖 | `apps/web/src/library/{QuestionRow,QuestionDrawer,LibraryView}.tsx`、`library.css` |
| 4 | 文档对照代码 | `README.md`、`docs/{DEPLOY,DEVELOPMENT,HISTORY}.md`、`docs/handoff/V09.md`、`docs/V09-ARCH.md` §17 |
| 测试 | `test_answers.py` 44 → 58；vitest 加 3 条 | `services/tutor/tests/library/test_answers.py`、`apps/web/src/library/{QuestionRow,LibraryView}.test.tsx` |

### 1 `answer_check` 原生，行为不变

WP9-K 不能改 `store.py`，所以在 `attach` 里包了两层：摘要里这一项为空时从行里补，`question` 事件里为空时按题 id 读库补。现在构造的地方自己读：

- 摘要：`SELECT *` 的行本来就有这一列，`_summary` 写 `answer_check=r["answer_check"]`。
- `QuestionState`：`link`、`question_state` 多选这一列；`PrepWatcher.apply`（徽标变化，最频繁的一种事件）一次查出改了徽标的那几道题的值。
- 时间上唯一的差别：`attach` 是在**发出**事件时读库，`_announce` 里先 `link`（构造事件）再 `refresh`（可能写这一列）再发。现在 `refresh` 返回「改没改」，改了就用新值替换事件里的那一项，发出去的内容与原来相同。
- 一处顺带的变化：`POST /questions/{id}/link` 的**响应**（也是 `QuestionState`）现在也带这一项（原来只有事件被补，响应没被补）。契约说它是快照，这样更一致；网页不读这个响应里的这一项。

证明：`test_the_store_carries_the_column_on_summaries_details_and_question_states`（取代原来的 `attach` 用例：详情、卷视图、搜索、`question_state`、`link`、监视器的事件都带这一列，空时 JSON 里没有这个键，`answers` 里已经没有 `attach`）；队列两条用例（课好了比对并在事件里带上、重新备课清空、挂到已好的课马上比）和经真 app 的「在题库里、不在任何课程数据里」那条一字未改照样过。

### 2 「一致」怎么判（收紧）

**问题**：课包里没有记下课纲指定的「最终答案」槽位（`scheme.answer` 只在备课时用），WP9-K 只好拿 `kernel.json` 里全部数值事实比，卷面答案等于任何一个中间量（p01 的 `cos φ = -1/2`、p05 的某个中间概率）都算一致。

**找到的来源**：课的**结论行**。讲稿里 `jot conclusion` 的那一行就是板书上的「结论」框，编进 `lesson.json` 的 `stanzas[].utts[].ops[]`（`k = text`、`role = conclusion`），备课本来就写、一直在课目录里。精确档里结论行引用的正是答案槽位（p01：`二面角 … 的大小为 ${=F.phi:deg}$`，编出来是 `120^\circ`），通用档的提示词示例里小结段也是 `@1 jot conclusion := $S_{10}={=W.s10}$`。金样 p01–p06、p08–p11 每一节都有结论行，多问的题每一问一行（p03 的增减区间和最值、p11 的两问）。别的候选都不行：`SchemePoll.expect`、提问的 `key` 是讲到一半问的中间量（课纲检查甚至要求提问的答案之前不能用过）；`aim` 是一句话的问题；最后一段的槽位没有落盘；`meta.json` 只有 `dual` 的结论（agree / differ / skipped），没有槽位。

**规则**（`compare(printed, facts, finals)`，`check_lesson` 用 `final_answers(课目录)`）：

- `final_answers` = 结论行里的每个公式片段、整行、整行在最后一个「：」「为」「是」之后的部分，再加上**与其中某个相等的内核事实的其他写法**（结论写 `120°`，卷面印 `120` 或 `2π/3` 也算；`120^\circ` 本身读成弧度）。只看 `stanzas`，不看 `qas`（学生的提问）和提问。
- 卷面答案的每一块：等于某个最终答案 → 对上；只等于课里别的值（中间量）→ 什么也证明不了；课里**任何**值（最终的或中间的）都不等、但有可比的 → 不等。
- `differ`：有一块不等（与 WP9-K 相同：卷面的值课里哪儿都没有）。`agree`：至少一块对上最终答案，其余块也对上或是不含数学的文字。其余 `unknown`，包括「有一块只等于中间量」。
- **课里没有结论行**：`final_answers` 是空的，**不判一致**（结果是 `unknown`），`differ` 照旧。没有选「宽松规则 + 标仅供参考」：那要在契约里加一个值或字段（I0 定了不再动契约），而且一个可能是假的 ✓ 比不显示更误导人；「不一致」在宽松规则下本来就可靠，所以保留。
- `compare(printed, facts)`（不给 `finals`）仍是 WP9-K 的宽松规则，比较向量的 34 条测试原样通过。

测试：`test_agree_needs_a_conclusion_an_intermediate_value_is_unknown`、`test_a_lesson_without_conclusions_never_agrees_but_still_differs`、`test_a_conclusion_accepts_the_other_forms_of_its_fact`、`test_conclusions_come_from_the_stanzas_only`、`test_golden_lessons`（真金样 p01 / p02 / p03 / p05：`120°` 一致、`-1/2` 原来一致现在比不了、`90°` 不一致；p05 的 `1/3` 原来一致现在比不了……）、`test_check_lesson_uses_the_conclusions`。原有用例的测试课改成「结论行写出内核的全部值」（`ready_lesson(conclude=True)`），所以它们的期望不变；日志那条改用没有结论行的课。

### 3 网页

- 题目行（卷视图、搜索结果）的标签里：`agree` 一个淡色的 ✓（`aria-label` / `title`「与卷面答案一致」），`differ`「与卷面答案不一致」（红字浅底，`title` 说卷面答案也可能印错），`unknown` 和没比过什么都不显示。
- 详情抽屉「显示卷面答案」旁边同样的标记（§5.3 说详情要显示）。
- `question` 事件是快照：`LibraryView` 每次都用事件里的值覆盖这一行（没有这一项 = 没比过，标记消失，比如重新备课开始时）。
- 课堂面板里没有：标记只在 `QuestionRow` / `QuestionDrawer`，课堂面板不用它们；vitest 断言打开那道题后课堂面板里没有标记、没有「卷面答案」字样。

### 4 文档

README、DEPLOY、DEVELOPMENT 里关于 I / J 的描述按代码改了：自动模型辅助只认 `vision`（不是「`vision` 或 `task`」），一页一个请求、发页面图（≤ 4 MB）和行表、答案区的行不发、每个导入批最多 30 页、花费进每日上限；手动按钮「让模型再切一次」没配 `vision` 时是灰的；`split.json` 只是第一次规则切分（修订在 `library.db`）；修订保留最近 20 个外加当前和它的 base；校对键位补 `↑` `↓` 选行、「每个操作立刻存一个修订，保存 = 确认看过的页」；模拟场景补 `paper_tag` 与 `scenarios_v09.py`；e2e 命令补 `library-review`；答案对照改成「以课的结论为准」。其余（键位、`confirm`、30 页、只引用行号图号、`export-truth`）与代码一致。`V09.md` 的「待 I / J」换成实际的提交和结果，v0.9c 的状态写进 V09-ARCH §17。

## 端到端（自己的栈）

ingest 8362、tutor 8360、网页 5773、协议模拟服务 8371（`--scenario cube,series,live_draw`；`library-review` 自己现做样卷、不调模型，不需要 v0.9 的切题场景），临时数据目录在会话草稿目录，`LT_TTS=silent`，开始时没有配模型；先静音 `tutor-prep` p01–p06、p03-poll、p10、p11，再 `scenarios_v11 prep`。没碰 5273 / 7860 / 7862 和 `data/`，只停了自己起的进程（按 PID）。运行：`LT_E2E_BASE_URL=http://127.0.0.1:5773 LT_E2E_MOCK_URL=http://127.0.0.1:8371 LT_E2E_INGEST_URL=http://127.0.0.1:8362 LT_INGEST_URL=http://127.0.0.1:8362 npx playwright test`。

| 运行 | 过 | 失败 | 没跑 |
|---|---|---|---|
| 整套 | **95** | 4：`demo` p01 有声、`v07-voice` 回声门（都要有声的课，这里是静音课）、`v04-flow`（模拟服务的请求次数断言）、`v05-general` 验收 10 —— 都是已知失败，与 V11-8 的基线相同 | 13（`demo` 串行组，p01 失败后不跑，同基线） |
| `library-review.spec.ts` 单独，`--repeat-each 3` | 3 / 3（每次约 1.1 s） | 0 | 0 |

基线是 94 过（V11-8）；多出的 1 条是 WP9-I 的 `library-review`。没有新的失败，v08 的滑块这次没有抖。`library`、`library-b`、`chat` 在整套里照常通过（本包改了题目行，它们也过）。

隐私（§10.4）：跑完扫描这套栈：`data/papers/*/in/` 没有残留文件；tutor、ingest 的日志里没有汉字（没有题目、答案、搜索词、文件名）。

## 测试

`pnpm test` 退出码 0：名表 0 命中（1202 个文件），契约新鲜，精确档 p01–p06 两项（`--mask-timing` 与逐字节）和 p08–p11 金样新鲜度通过；主环境 pytest **7763 过、4 跳过**，ingest 202 过；tsc 通过；vitest 板书运行时 619、网页 834 过（本包加 3 条）。题库与学习者两组 pytest 单独跑 878 过、2 跳过；`test_answers.py` 58 过。`prep/prompts/__init__.py` 的哈希仍是 `714c68c6afc39cb7`；没有调用任何付费模型。

## 缺口

- 结论行之外的最终答案认不出：一节没有 `jot conclusion` 的课（模型没照示例写）永远不会判一致；结论只写成文字（「遗传方式：常染色体隐性遗传」）时按规整文字比，写法不同就比不了。
- 结论行可能是某一问的中间结论（p08 的 `S_{10}=155>150`），卷面印的若正是它，也算一致；比 WP9-K 窄得多，但不是严格的「课纲的答案槽位」。要严格就得让备课把槽位写进课目录（改备课产物，本包不做）。
- 旧库里已经比过的行不会按新规则自动重比：课重新备、题重新挂到课上（`/open`）时才重比；没有「全部重比」的命令。
- J、I 的已知缺口照旧，见 V09-ARCH §17.4。
