# v1.4 架构：移植 DeepTutor 的出题流水线（question generation）

日期：2026-12-17。基线：v1.3 落地后的工作树（[`docs/V13-ARCH.md`](V13-ARCH.md) §15）、v0.9 题库（[`docs/V09-ARCH.md`](V09-ARCH.md)）、v1.0 学习者画像（[`docs/V10-ARCH.md`](V10-ARCH.md)）。名字沿用前几版的术语表与 V13 §13；本文新增的名字集中在 §13，正文第一次出现时加反引号。本文只是设计，没有改代码，没有调模型。

背景：v1.3 照搬了 DeepTutor 的代理循环和导学，出题流水线（`agents/question`）留到了这一版（V13 §0.11、§12.3 第 8 条）。用户的决定（2026-12-17）：**照搬 DeepTutor 的出题代码**，做法和 v1.3 相同——相对路径不变、换包前缀、接缝处写垫片、被砍的依赖写明。目标：按主题 / 考点 / 仿题库里的题或整卷出一组练习题；聊天里代理能出题；导学能用出好的题；出的题进题库并标「生成」；答案能核的用我们的判分 / 核验层核，学生作答前绝不下发，且过泄露检查；做完能就一道题追问。

依据（为核对现状读过的代码与数据；下文「现状」只写这些地方能看到的事实）：

- DeepTutor（本机检出，v1.3 用的同一份）：`deeptutor/agents/question/**`（含 `prompts/{zh,en}`）、`deeptutor/tools/question/**`、`deeptutor/api/routers/{question,quiz_judge}.py`、`deeptutor/services/config/loader.py`（`DEFAULT_QUESTION_PARAMS`）、`deeptutor/i18n/*`、`deeptutor/services/llm/reasoning_params.py`；`web/components/quiz/*`、`web/lib/{quiz-types,quiz-question-type,quiz-judge,question-bank-answers}.ts`、`web/context/QuizFollowupContext.tsx`；`tests/agents/question/*`。
- live-tutor：`services/tutor/tutor/agentic/**`（v1.3 的移植层）、`agentic/{turns,sse,judging,vetmarks,evidence,limits}.py`、`agentic/tools/{check_question,library_questions,start_lesson}.py`、`agentic/services/{config,llm,prompt}/*`、`agentic/agents/_shared/tool_composition.py`、`library/{store,legacy,exemplars,spend}.py`、`library/migrations/*.sql`、`live/judge.py`、`learner/{recall,recommend}.py`、`packages/contracts/contracts/{agent,library,learner,rest}.py`、`providers/{base,anthropic}.py`、`apps/web/src/{agent,chat,library,learn}/*`、`docs/DEVELOPMENT.md`。
- 离线测量（scratchpad 里的一次性脚本，不进仓库，没有模型调用）：① AST import 闭包与逐个依赖的移植状态（§2.2）；② 中文提示包各段的字符数与按 V13 口径估的 token 数（§8.1）；③ v1.3 两个工具定义的 JSON 字符数（§8.1）。

约束（仓库规则，同 V13）：`prep/prompts/__init__.py` 一个字节不改（sha256 前 16 位 `714c68c6afc39cb7`）；课程缓存键不变；题目、答案、工具参数的文字不进日志；名表 0 命中；测试只用 mock；不收 GPL / AGPL。

---

## 0 决定

1. **照搬目录结构。** `deeptutor/agents/question/` → `services/tutor/tutor/agentic/agents/question/`，相对路径不变、机械换前缀。搬过来的上游源码 **3 291 行 Python + 366 行中文提示包**（另有 113 行网页逻辑）；砍掉 **2 199 行**（旧协调器、MinerU 抽题、两个 WebSocket 路由、英文提示包）；网页 4 139 行重做不搬（§2.2、§3）。
2. **跑在 v1.3 的回合运行时上，不另起服务。** 上游出题本来就是一个 `TurnCapability`（`DeepQuestionCapability`），我们把它挂成第三种会话模式 `practice`：同一个 `TurnHub`、SSE、取消、续读、记账（§4.2）。上游的 `QuestionPipeline` 用的 `run_agentic_loop` / `run_labeled_step` / `tool_dispatch` 在 v1.3 已经搬好，原样复用。
3. **三段流程照搬：探索 → 规划 → 逐题。** 改的只是：探索的工具面换成我们的 `library_questions`（只读）、轮数 8 → 2、工具结果概括步骤缺省关；逐题的系统提示改成逐字节稳定（题号移进用户消息），整批共享的探索轨迹与规划放进系统提示，第 2 题起读缓存（§4.4、§8）。仿题跳过前两段（上游 `templates_override`）。
4. **仿题的来源是题库，不是 MinerU。** 「仿这道题 / 这几道 / 这份卷」= 题库里的题（导入走 v0.9 现有的导入与切题）；学生在聊天里发的题本来就进「零散题目」，同样能仿。上游 `mimic_source.py` 改写成「题库行 → `QuizTemplate`」（§5.1）。
5. **答案只在服务端，作答前不下发。** 上游把答案和解析写进流式正文和结果信封（`_render_question_markdown`、`_build_result_payload`），这是要改的泄露点：题卡事件只带题面和选项，答案进卡片消息的 `secret_json`，判完才随结果下发（§6.1）。
6. **能核的答案由代码核。** 题型映射到我们的三种判分：选择 / 判断按字母、能读成值的填空和简答走 `live/judge.py`，其余是开放题、走 `task` 模型、标「模型判分」、不进画像（V13 §6.3 原样）。逐题的 JSON 加一个可选字段 `verify`（只在答案对时成立的等式），核验层判 `bad` 的题修一次、再坏就不出（§6.2）。
7. **出的题自动进题库，标「生成」。** 每批一份虚拟卷（`papers.source = gen`），题、选项、考点标签照常入库；答案、解析、`verify` 进新表 `gen_keys`，和卷面答案一样不进检索、不进课的材料。例课索引排除 `gen` 卷（§4.5）。
8. **聊天里一个工具 `practice_questions`。** 终止工具：在当前回合里跑流水线（跳过探索——聊天回合本身就是探索），至多 5 题，题卡逐张流出；回合时限临时加 60 秒（§5.2）。
9. **导学用出好的题：** `mastery_quiz` 加可选参数 `library_question_id`，从题库取题面、选项和答案（答案不经模型）；考点页加「给这个知识点出几道题」，开一个带考点的练习会话。练习会话里的作答写我们的证据，不自动推动路径门槛（同 V13 §5.3 的切线）（§5.3）。
10. **追问照搬 `followup_agent`：** 题卡上「问这道题」开一个追问回合，一次调用；作答前追问时上下文里没有答案，段落另过「待答题答案」泄露检查（§5.4、§6.3）。
11. **提示词：** 中文包照搬进 `agentic/prompts/zh/question_pipeline.v1.yaml`、`question_followup.v1.yaml`、`question_status.v1.yaml`；删知识库、检索引用、编程题；加数学规则、`verify`、固定短语（mock 认请求用）（§4.6）。
12. **花费：** 小模型 Haiku 5.5 一批 5 题自选主题约 **0.004 美元**，仿题约 0.0023 美元，聊天里出 3 题约 0.003 美元，追问约 0.0004 美元；新 scope `practice` 与 `chat`、`mastery` 共用每日「辅导」上限（§8）。
13. **不加新依赖。** Python 与网页都只用 v1.3 已有的包。

---

## 1 范围与产品形态

### 1.1 做与不做

| 做（v1.4） | 砍掉或打桩（v1.4） |
|---|---|
| 出题流水线：探索（带 `library_questions`）、规划、逐题（含一次格式修复、只推理时降档重试） | 知识库 / 检索（`rag`、PageIndex、知识库说明占位符、`[source-id]` 引用） |
| 三种来源：主题（一句话）、考点（题库考点树或导学知识点）、仿题（题库里的题 / 一份卷） | MinerU 解析、`question_extractor`（抽题由 v0.9 导入完成）、上传 PDF 直接仿 |
| 题型：选择、判断、填空、简答、解答（上游 `choice`、判断题、`fill_in_blank short_answer written`；上游判断题的类型名撞名表，移植时改名 `true_false`，提示包与用例同步） | 编程题（`coding`）、代码执行与沙箱 |
| 题卡逐张流出、确定性判分、开放题模型判分 | 上游的 AI 判题 WebSocket（`quiz_judge.py`）、看图作答 |
| 出的题进题库（`gen` 卷）、题库里「生成」筛选与徽标 | 笔记本（上游的出题历史存在笔记本里）、收藏、书本里的题块 |
| 追问（`followup_agent`）、出题历史（会话内，避免重复、照顾错题） | 联网搜索、论文检索、`reason` / `brainstorm`、附件里的图片 |
| 聊天工具 `practice_questions`；导学 `mastery_quiz(library_question_id)` | 旧协调器 `coordinator.py` 与 `tools/question/exam_mimic.py`（只为旧 WebSocket 路由留的外观） |
| 练习会话、SSE、记账、每日上限 | Next.js 组件、KaTeX、i18next、英文提示包 |

### 1.2 线程长什么样

```
┌ 会话「等差数列 · 练习」（练习） ─────────────────────────────┐
│ 我：[出一组题] 等差数列 · 5 题 · 选择 / 填空 · 中等              │ kind practice_req（请求卡，表单生成）
│ 老师：我看了你最近两次等差数列都错在求和公式……这组侧重 S_n。      │ kind reply：探索的收尾前言（逐段放行）
│   └ 工具行：查题库 · 等差数列（5 道）                            │
│   出题中 · 第 2/5 题                                            │ stage / progress
│ [题组卡] 等差数列 · 5 题 · 已存进题库「练习 · 等差数列 · 12-17」  │ kind practice_set
│ [题卡 1/5] 选择 · 中等  已知 a_3=5, a_7=13，则 S_9 = ？ A… D…   │ kind practice（没有答案）
│   答 B → ✓（判分：选项）  解析……   [问这道题]                    │ 判完才下发答案与解析
│ [题卡 2/5] 填空 · 答案已核对  ……                                 │ verify 判 ok
│ 我（问第 2 题）：为什么公差是 2                                   │ 追问回合（followup）
│ 老师：……                                                       │
└─────────────────────────────────────────────────────────────┘
```

### 1.3 入口

| 入口 | v1.4 |
|---|---|
| 题库工具栏「出一组题」 | 对话框：来源（主题 / 考点 / 仿题）、题数 1–10（缺省 5）、题型、难度 → 新建练习会话并跳到 `/?s=` |
| 卷视图「仿这份卷出题」、题目行菜单「出几道类似的题」 | 同上，来源已填好（仿题；一份卷取前 10 道没有图的题） |
| 聊天里 | 学生说「出几道题练练」，代理调 `practice_questions` |
| 导学考点页「给这个知识点出几道题」 | 练习会话，主题 = 知识点名，考点 = 它的 `rule_tags` |
| 题库里一道生成的题「做这道题」 | 练习会话里放这一张题卡（不调模型） |
| 练习会话里直接打字 | 照上游：带题卡的追问按钮走追问；普通一句话 = 以这句话为主题再出一组 |

没有配 `answerer` 时：「出一组题」灰掉并写「需要在设置里配一个模型」；「做这道题」照常可用（不调模型）。

---

## 2 现状

### 2.1 live-tutor 已有的、缺的

| 部分 | 现状 | 出处 |
|---|---|---|
| 代理运行时 | `TurnHub`、`StreamBus` → SSE、段落放行、取消、续读、每日上限；模式 `chat` / `mastery` | `agentic/turns.py`、`sse.py`、`contracts/agent.py`（`AgentMode`） |
| 上游原语 | `runtime/agentic/{loop,labeled_step,labels,tool_dispatch,usage,messages,client}`、`core/*`、`stream_bus`、`_shared/capability_result`、`json_parser` 都已移植；`tool_composition` 已裁成只有记忆与导学交接两个开关 | `agentic/runtime`、`agentic/agents/_shared` |
| 提示词管理 | 按代理名找 `agentic/prompts/zh/<名>.v<N>.yaml`，取最高版本、记 sha256 前 16 位 | `agentic/services/prompt/manager.py` |
| 检查题 | `check_question`：choice / short / open；答案在卡片消息的 `secret_json`；`CheckGrader` 在任何模型调用之前判分；`verify` 交给核验层 | `agentic/tools/check_question.py`、`agentic/judging.py` |
| 判分 | `live/judge.py`（中文数字、根号、分数、区间、集合）；`judging.read_value` / `judge_value` / `judge_choice` / `verify` | `live/judge.py`、`agentic/judging.py` |
| 泄露检查 | `LeakGuard`：只看本会话的课里没答完的检查题（`poll_leak`）；聊天检查题和导学题卡**没有**待答答案的守则 | `agentic/vetmarks.py` |
| 题库 | `library.db` 第 5 版；`papers.source` 取 `upload text chat`；`questions.qtype` 取 `choice multi blank answer judge other`；`answers`（卷面答案）不进检索、不进课；虚拟卷「零散题目」「聊天里出的练习题」（`source = chat`）；`library_questions` 排除 `chat` / `practice` 来源 | `library/migrations/0001…0005`、`library/legacy.py`、`agentic/tools/library_questions.py` |
| 画像 | `LearnerProfile`（年级、科目、教材、目标、讲法）、`<learner>` 块、证据 `check`（只有确定性判分计分） | `contracts/learner.py`、`learner/recall.py`、`agentic/evidence.py` |
| 记账 | `SCOPES` 有 `chat`、`mastery`（`AGENT_SCOPES`，共用 `agent_cap`，缺省 ¥3；没有单价时按模型折 wtok） | `library/spend.py` |
| 缓存 | `ChatRequest.cache_prefix`：系统提示和前 n 条消息打断点；适配器把整段对话标成前缀 | `providers/base.py`、`agentic/runtime/agentic/client.py` |
| 网页 | `QuizCard`、`OfferCard`、`AgentTurn`、MathJax `typesetMath`（无 KaTeX）、`/library`、`/learn` | `apps/web/src/{chat,library,learn}` |

缺：出题流水线、练习会话、生成题入库、待答题的泄露检查、题组卡、出题入口。

### 2.2 DeepTutor 的实际规模（AST import 闭包，2026-12-17）

起点：`agents/question/{capability,coordinator,history,mimic_source,request_config}`、`agents/question/agents/followup_agent`、`tools/question`（含 `exam_mimic`）、`api/routers/{question,quiz_judge}`。

| 算法 | 闭包 |
|---|---|
| 只按顶层 import | 145 个文件、32 794 行：`services/llm` 4 724、`services/config` 3 625、`agents/question` 3 514、`tools/builtin` 2 276、`services/rag` 2 021、`runtime/agentic` 1 739、`services/parsing` 1 521、`api/routers` 1 044、`services/sandbox` 1 039 … |
| 连函数内的延迟 import | 675 个文件、181 248 行（包的 `__init__` 把整个服务层拉进来，同 V13 §2.2） |

**出题本身的文件**（上游行数）：

| 上游文件 | 行数 | 本文处理 |
|---|---|---|
| `agents/question/pipeline.py` | 2 309 | 改写（§3.1） |
| `agents/question/capability.py` | 472 | 改写 |
| `agents/question/coordinator.py` | 242 | 砍（旧 WebSocket 的外观） |
| `agents/question/mimic_source.py` | 160 | 改写（题库行 → 模板） |
| `agents/question/history.py` | 103 | 改写（读会话里的题卡） |
| `agents/question/agents/followup_agent.py` | 118 | 改写（不用 `BaseAgent`） |
| `agents/question/request_config.py` | 77 | 原样 |
| `agents/question/__init__.py`、`agents/__init__.py` | 52 | 原样（去掉 `AgentCoordinator` 导出） |
| `prompts/zh/{pipeline,followup_agent,deep_question}.yaml` | 366 | 改写（§4.6） |
| `prompts/zh/idea_agent.yaml`、`prompts/en/*` | 3 + 389 | 砍（前者没人读；只留中文） |
| `tools/question/{__init__,exam_mimic,question_extractor}.py` | 521 | 砍（MinerU 与旧外观；抽题由 v0.9 导入做） |
| `api/routers/question.py`、`quiz_judge.py` | 1 044 | 砍，换成 v1.3 的回合接口加几个字段（§4.3） |
| `web/lib/quiz-question-type.ts` | 113 | 搬成逻辑（§7.1） |
| `web/components/quiz/*`、`lib/{quiz-types,quiz-judge,question-bank-answers}.ts`、`context/QuizFollowupContext.tsx` | 4 139 | 重做，不搬（上游在浏览器里判分，答案下发到页面；我们不这样） |
| 上游测试 `tests/agents/question/{test_pipeline,test_mimic_source,test_language_prompts}.py` | 1 564（38 + 5 + 1 个用例） | 改写过来当回归网（被砍功能的用例列在交接文档） |

**合计**：搬 3 291 行 Python + 366 行提示包 + 113 行 TS = **3 770 行**；砍 **2 199 行**；重做 4 139 行网页。

**出题模块的直接外部依赖**（去掉只被砍掉的文件用的）：

| 依赖 | 上游行数 | v1.3 已移植 | v1.4 处理 |
|---|---|---|---|
| `_shared.capability_result`、`core.{capability_protocol,context,stream,trace}`、`runtime.agentic`（`labels messages tool_dispatch usage loop labeled_step client`）、`runtime.registry.tool_registry`、`runtime.stream_bus`、`services.prompt`（含 `language`）、`services.llm`（含 `config capabilities multimodal`）、`services.config`（`parse_language`）、`utils.json_parser` | — | **是（20 个）** | 原样复用 |
| `_shared.tool_composition`（`ToolMountFlags` 的 `has_kb has_sources has_notebooks has_question_bank has_exec`、`user_has_notebooks`、`user_has_question_bank`） | 399 | 已裁掉这些名字 | **接缝改写**：`_mount_flags` / `_resolved_tools` 换成「工具面 = `library_questions`」 |
| `_shared.tool_runtime`（`bind_workspace_tool_runtime` 等） | 131 | 否 | **垫片**：参数原样返回，丢掉生成类工具 |
| `_shared.workspace_prompt` | 59 | 否 | **砍**（没有工作区） |
| `agents.base_agent` | 792 | 否 | **改写处**：`FollowupAgent` 不继承它，直接用回合的适配器客户端发一次流式调用 |
| `i18n.StatusI18n` | 24（+ 状态串） | 否 | **垫片**：读 `question_status.v1.yaml` 的 `status` 段 |
| `runtime.request_contracts.get_capability_request_schema` | 227 | 否 | **垫片**：返回 `contracts.PracticeRequest` 的 JSON Schema |
| `services.config.loader.get_capability_params` | 397 | 否 | **垫片**（新文件 `services/config/loader.py`）：`question` 的各阶段预算（§8.3） |
| `services.llm.reasoning_params.RETRY_REASONING_EFFORT` | 238 | 否 | **垫片**：常量 `"low"` |
| `services.sandbox.exec_capability_available` | 27 | 否 | **砍**（恒为否，引用处删） |
| `services.rag.pipelines.pageindex.tools` | 221 | 否 | **砍**（`_prepare_pageindex_tools` 与知识库说明函数删） |
| `services.path_service`、`services.parsing`、`parsing.engines.mineru.config` | 545 + 34 + 143 | 否 | **砍**（不写文件、不解析 PDF） |
| `services.session.sqlite_store.list_notebook_entries` | 4 746 | 否 | **改写处**：`history.py` 读 `sessions.db` 里本会话判过分的题卡 |

结论：13 个没移植的依赖里，5 个写垫片（共约 160 行）、6 个砍、2 个在接缝处改写；其余 20 个直接用 v1.3 的移植层。

### 2.3 上游出题流水线怎么跑（读 `pipeline.py`、`capability.py` 所得）

- `DeepQuestionCapability.run`：`question_followup_context` 有题 → `FollowupAgent` 一次调用；`mode = custom` → `QuestionPipeline.run`；`mode = mimic` → 先把试卷解析成模板再 `run(templates_override=…)`。
- **阶段 1 探索**：一个代理循环，标签协议 ``THINK`` / ``TOOL`` / ``FINISH``（`_PROTOCOL_EXPLORE`），工具面同聊天（知识库、联网…），至多 8 轮；每个工具结果再用一次模型调用概括（`_summarize_tool_result`，每个结果多一次调用）；``FINISH`` 的正文直接流给学生（`stream_body_live=True`），整段轨迹序列化后交给后两段。
- **阶段 2 规划**：一次不带工具的 ``PLAN`` 调用，输出 `{"analysis", "templates": [{question_id, topic, question_type, difficulty}]}`；只推理没出字时降档重试一次；一个模板都没有就报错；少于要求的照常继续。
- **阶段 3 逐题**：每个模板一个代理循环（至多 5 轮），``FINISH`` 是一个 JSON：`question_type question options correct_answer explanation`；`_normalize_quiz_payload` 规范化（选项字母、判断题的 true / false），`_collect_quiz_issues` 查格式，有问题做一次 ``FINISH``-only 的修复调用；还坏就带 `issues` 出（结果信封里计为失败）。逐题串行，后一题的提示里带前面已出的题（避免重复）。
- 每出一题 `stream.content` 发一段 Markdown（**含答案和解析**），结果信封 `summary.results` 里也有答案；上游页面在浏览器里判选择题，开放题另开 AI 判题 WebSocket。
- 题型 6 种；难度 easy / medium / hard；`question_types`、`per_type_counts` 约束规划。

---

## 3 移植地图

图例同 V13 §3：**原样** / **改写** / **垫片** / **砍**。目标路径都在 `services/tutor/tutor/agentic/` 下。

### 3.1 后端

| 上游模块 | 行数 | 目标 | 方式 | 说明 |
|---|---|---|---|---|
| `agents/question/pipeline.py` | 2 309 | 同名 | 改写（约 1 900 行） | 删 PageIndex / 知识库 / 工作区 / 沙箱 / 附件图片分支和 `_augment_tool_kwargs` 里被砍工具的分支；`_mount_flags` / `_resolved_tools` 换成工具白名单 `("library_questions",)`；`QuestionType` 去掉 `coding`（出现时归成 `written`）；逐题系统提示静态化、整批共享块进系统提示（§4.4）；`_emit_quiz_question` 发题卡事件（无答案）+ 服务端部分（§6.1）；`_build_result_payload` 的答案移进服务端部分；加 `verify` 字段的规范化与核验钩子（§6.2）；加 `explore=False`（聊天工具用，探索轨迹由调用方给，§5.2）；提示包名改成 `question_pipeline` |
| `agents/question/capability.py` | 472 | 同名 | 改写（约 300 行） | 读 `context.config_overrides`（`PracticeRequest`）；追问分支照搬；仿题分支换成 `mimic_source.templates_from_library`；删 MinerU、临时文件、`path_service`、上传 PDF、`[Attached Documents]` 退路；`_build_trace_bridge` 照搬 |
| `agents/question/mimic_source.py` | 160 | 同名 | 改写（约 90 行） | `templates_from_library(question_ids \| paper_id, max_questions)`：题面（含选项）、卷面答案（有则带）、题型由 `questions.qtype` 映射回上游题型（去掉编程题后 5 类）、难度由 `difficulty_set/est` 映射；有图的题跳过并计数；`_coerce_*` 原样 |
| `agents/question/history.py` | 103 | 同名 | 改写（约 80 行） | 本会话已判分的 `practice` / `check` 题卡 → `QuizHistoryEntry`（至多 12 条，上游 30）；排序规则照搬 |
| `agents/question/agents/followup_agent.py` | 118 | 同名 | 改写 | 去掉 `BaseAgent`：一次流式调用走适配器客户端；`_render_question_context` 照搬，作答前不带 `correct_answer` / `explanation`（§5.4） |
| `agents/question/request_config.py`、两个 `__init__.py` | 129 | 同名 | 原样 | `__init__` 不再导出 `AgentCoordinator` |
| `agents/question/coordinator.py`、`tools/question/*`、`api/routers/{question,quiz_judge}.py` | 1 807 | — | 砍 | |
| （垫片）`agents/_shared/tool_runtime.py`、`i18n/__init__.py`、`runtime/request_contracts.py`、`services/config/loader.py`、`services/llm/reasoning_params.py` | — | 同名 | 垫片 | §2.2 的表；各约 10–40 行，署名行写「Replaces deeptutor/… with a shim over live-tutor …」 |
| `prompts/zh/pipeline.yaml`、`followup_agent.yaml`、`deep_question.yaml` | 366 | `prompts/zh/question_{pipeline,followup,status}.v1.yaml` | 改写 | §4.6 |
| `tests/agents/question/*` | 1 564 | `services/tutor/tests/agentic/question/` | 改写 | 换 import；知识库 / PageIndex / MinerU / 笔记本的用例去掉并列明 |

### 3.2 本项目新写的

| 文件 | 用处 |
|---|---|
| `agentic/practice.py` | 练习回合：`PracticeRequest` → `UnifiedContext.config_overrides`；跑 `DeepQuestionCapability`；把题目事件变成题卡与服务端部分；存进题库；上限 |
| `agentic/keyguard.py` | 待答题答案的泄露检查（§6.3） |
| `agentic/practice_keys.py` | 生成题答案的检查：读成值、`verify`、选项一致、与题库 / 参考题的近似重复（§6.2） |
| `agentic/tools/practice_questions.py` | 聊天工具（§5.2） |
| `library/generated.py` | 生成题入库、读答案（仅服务端）、出题历史辅助查询（§4.5） |
| `library/migrations/0006_generated.sql` | `gen_batches`、`gen_keys` |

### 3.3 工具面

| 工具 | 挂在哪 | 说明 |
|---|---|---|
| `library_questions` | 出题的探索阶段、聊天、导学 | 加一个返回字段 `generated`（是不是生成题）和 `keyed`（有可判的答案）；`gen` 卷不再算虚拟卷 |
| `practice_questions` | 聊天（新） | 终止工具（§5.2） |
| `mastery_quiz` | 导学（改） | 加可选 `library_question_id`（§5.3） |

### 3.4 署名

同 V13 §3.5：每个复制或改写的文件开头写署名行，下一行写上游路径与改动；`THIRD_PARTY_NOTICES.md` 每个文件一行，各包在自己的小节里加。

---

## 4 接缝

### 4.1 模型与角色

- 流水线所有调用（探索、规划、逐题、修复、概括）的请求名 `agent_practice` → `answerer`；追问 `agent_practice_followup` → `answerer`。`REQUEST_ROLE` 与 `ModelRequest.role` 加这两项。不用 `task`：V13 评测里小 qwen 当工具模型不可靠，出题要守 JSON 协议。
- 客户端：`build_openai_client(LLMClientConfig)` 走 v1.3 的 `turn_client_factory`（回合绑定的适配器），流水线一行不改调用方式。只推理时的降档重试用 `reasoning_effort = "low"`（垫片常量）。
- 记账：`SCOPES` 和 `AGENT_SCOPES` 加 `practice`（`ref` = 会话 id）。聊天工具里跑的流水线记进 `chat`（同一回合）。

### 4.2 练习回合（`agentic/practice.py` + `turns.py` 的一个分支）

- 会话 `mode = practice`。`TurnCreate` 加 `practice: PracticeRequest | None`（出一组）和 `followup: str | None`（题卡的 `question_id`，追问）。练习会话里只有文字的消息 = 以这句话为主题再出一组（上游行为）。
- 拼 `UnifiedContext`：`config_overrides` = `PracticeRequest`（`mode custom|mimic`、`topic`、`topic_ids`、`question_ids`、`paper_id`、`count`、`question_types`、`difficulty`、`path_id` / `point_id`）；`metadata.question_followup_context` = 追问的题（作答前不带答案）；`metadata.conversation_context_text` = 最近几条消息；`memory_context` = `<learner>` 块（年级、教材、弱项考点）。
- 跑 `DeepQuestionCapability.run`，事件进 `StreamBus`，SSE 桥订阅（§4.3）。
- 守着：同一会话同时一个回合（409）；每日上限（开始前查，超了不发请求）；每批上限 §8.3；回合时长 120 秒（超时：已出的题照常存、照常显示，`done.reason = budget`）。

### 4.3 流：在 V13 §4.4 的表上加几行

| 上游事件 | SSE | 处理 |
|---|---|---|
| `stage`（`exploring` / `planning` / `quizzing`） | `stage` | 「看你的情况 / 定题型 / 出题」 |
| `content`（探索的 ``FINISH`` 前言，`stream_body_live`） | `para` | 段落放行 + 清洗 + 核验标记 + 泄露检查（同聊天） |
| `content`（逐题，元数据 `call_kind = quiz_question_emitted`） | `card{kind: practice}` + `progress`（「第 i/n 题」） | 正文（上游的题目 Markdown）**丢掉**；`qa_pair` 拆成卡片（题面、选项、题型、难度、序号、`library_question_id`、`verified`）与 `secret`（答案、解析、`verify`、判分方式） |
| `result`（结果信封） | `card{kind: practice_set}` + `result` | 题组卡：主题、要求数 / 出成数 / 失败数、题库卷 id；`summary.results` 里的答案移进服务端，不下发 |
| `thinking`、`progress(trace_kind=llm_chunk …)`、规划与逐题的流式文字 | — | 不发（逐题 `stream_body_live=False`，规划只进轨迹） |
| `error` | `error` | 原因码：`plan_unusable`、`topic_required`、`mimic_empty` 等，不带上游文字 |

答题：沿用 `TurnCreate.quiz`（`QuizReply`）→ `CheckGrader` 在模型调用前判分（0 次调用），`kind = practice` 的卡与 `check` 卡同一套逻辑；判完卡片带 `result`（答案、解析下发）。

### 4.4 缓存（照搬结构，只挪位置）

- 探索：系统提示（含工具列表）逐字节稳定；会变的东西（学习者块、历史、请求参数）在用户消息里。上游原本如此。
- 规划：系统提示里有 `{num_questions}`，改成放进用户消息，系统提示稳定。
- 逐题：上游系统提示开头就是「第 {question_number}/{total_questions} 道」，每题都破缓存。改成：系统提示 = 静态规则 + 「## 本批共享材料」（探索轨迹 + 完整规划）；用户消息 = 本题模板 + 已出的题 + 参考题。同一批第 2 题起系统提示全部读缓存。Haiku 5.5 的最小缓存长度是 512 token，三段的静态部分都超过（§8.1）。

### 4.5 存储

- **`library.db` 迁移 `0006_generated.sql`**：
  - `gen_batches`：`id`（`gb` + 12 hex）、`paper_id`、`learner_id`（可空）、`session_id`、`mode`（custom / mimic）、`topic`（学生写的主题，只存本机）、`topic_ids_json`、`point_ref`（导学知识点，可空）、`mimic_of_json`（参考题 id）、`requested`、`completed`、`failed`、`prompt_sha`、`model`、`created_at`。
  - `gen_keys`：`question_id`（主键，外键 `questions.id`，级联删）、`up_type`（上游题型，5 类之一）、`answer`、`explanation`、`verify`、`verified`（ok / open / none）、`grader`（choice / judge / model）、`issues_json`、`ref_question_id`。**和 `answers` 同级的服务端数据**：不进 `qfts`、不进 `QuestionDetail`（除了 §7 的「做过以后」）、不进课的材料、不给写课模型。
- 每批一份虚拟卷：`papers.source = gen`（`PaperSource` 加 `gen`），标题「练习 · {主题前 16 字} · MM-DD」，`status = ready`；题走 `LibraryStore.add_question`（题键、MinHash、相似题照常算），选项进 `question_opts`，`qtype` 映射：choice → choice、true_false → judge、fill_in_blank → blank、short_answer / written → answer。考点标签：`rule_tags(题面)`（`source = rule`）加请求的考点（`source = model`）。
- 有未修好问题（`issues` 非空）的题不入库、不出卡（计入失败数）。
- `library/exemplars.origin` 把 `gen` 卷和 `chat` 一样排除在例课外（一处）。`library_questions` 不再把 `gen` 当虚拟卷，结果里带 `generated`。
- 学习者删除：`gen_batches.learner_id` 置空，题留着（题本身不是个人数据；作答记录在会话与证据里，随学习者删）。

### 4.6 提示词

- `question_pipeline.v1.yaml`（上游 `zh/pipeline.yaml` 336 行）：键结构不变（`labels explore tool_summarizer plan quiz_step repair protocol notices empty trace`），所以 `_t()` 不用改。改的内容：
  - 删：知识库说明占位符、`rag` / 联网 / 编程题、`[source-id]` 引用、`coding` 题型。
  - 改：身份句换成本产品（面向中学生的数学 / 理科练习）；规划与逐题的系统提示静态化（§4.4）；修上游 `followup_agent.yaml` 里「最终使用英文回答」的笔误（改成中文）。
  - 加：数学用 `$…$`；能写成值的答案必须写精确值（分数、根式、区间），不写近似小数；`verify`（只在答案对时成立的等式，能写就写）；题面里不得出现答案；选项长短相近（上游原有）；按 `<learner>` 的年级与教材定难度和用语；仿题不得照抄参考题（改数、改情境、同考点同难度）。
  - 固定短语（不在 `MARKERS` 里，mock 靠它认请求）：探索「这一步是出题探索」、规划「这一步是出题规划」、逐题「这一步是写一道题」、修复「这一步是修题」、追问「这一步是题目追问」。
- `question_followup.v1.yaml`（上游 24 行）、`question_status.v1.yaml`（上游 `deep_question.yaml` 的 `status` 段，6 行，加我们的原因码）。
- 聊天与导学的提示包各出一个新版本（`agentic_chat.v2.yaml`、`mastery_loop.v3.yaml`），只加 `practice_questions` / `library_question_id` 的用法几句；旧版本文件不动。
- `prep/prompts/` 不加文件，`lesson_key` 不变。

---

## 5 三种出题方式与接入

### 5.1 主题、考点、仿题

| 来源 | 走哪段 | 给流水线的东西 |
|---|---|---|
| 主题（一句话） | 探索 → 规划 → 逐题 | `topic`；探索里可以 `library_questions` 查同考点的题当素材 |
| 考点（考点树 id 或导学知识点） | 同上 | `topic` = 考点名与路径；`topic_ids` 进标签；探索的用户消息里带 `library_examples` 的 3 道题干（数据，不是指令，同 V13 §4.7） |
| 仿题（题 id 或卷 id） | 跳过探索与规划（上游 `templates_override`） | `templates_from_library`：每道参考题一个模板，`reference_question` = 题面（含选项），`reference_answer` = 卷面答案（有才带） |

仿题守则：参考题有图的跳过（题组卡写「跳过 k 道有图的题」）；一份卷至多 10 道；生成的题与参考题 `text_similarity ≥ 0.85` 算照抄，修一次，再照抄就不出。

### 5.2 聊天工具 `practice_questions`

- 参数：`topic`、`count`（1–5，缺省 3）、`question_types`、`difficulty`、`mimic_question_ids`（题库题）或 `mimic_message_id`（学生这个会话里发过的一道题，按 id 取原文，模型改写不了——同 `start_lesson`）。
- 终止工具：工具在回合里跑 `QuestionPipeline.run(explore=False)`——探索轨迹 = 这回合的对话摘要加工具参数（聊天回合本身就是探索）；规划 1 次 + 每题 1 次。题卡照 §4.3 逐张流出，题组卡收尾，这一回合结束。
- 回合时限在工具开始时加 `PRACTICE_EXTRA_S = 60`；流水线内部的调用不算聊天的轮数，单独受 §8.3 的每批上限约束。
- 同一会话一天至多 5 次（防止模型反复出题）；学生没要求时，提示词让模型先问一句，不自己出。

### 5.3 导学

- `mastery_quiz` 加可选参数 `library_question_id`：工具从题库取题面、选项、答案（生成题读 `gen_keys`，导入题读 `answers` 且必须能读成值或是选择题），模型不传 `expected_answer`；其余照上游登记成待答题，`mastery_grade` 照常判（V13 已接确定性判分）。答案取不到时工具失败，让模型自己出。
- 考点页「给这个知识点出几道题」：练习会话，`PracticeRequest.point_ref = {path_id, point_id}`，主题与考点从路径的 `mastery_topic_meta` 取；题入库时带这个知识点的 `rule_tags`，以后 `library_questions` 在这个考点下能找到，导学用 `library_question_id` 出。
- 练习会话里的作答：确定性判分的写我们的证据（`check`，`origin = practice`），不改路径门槛。

### 5.4 追问

- 题卡上「问这道题」→ `TurnCreate{text, followup: question_id}` → `metadata.question_followup_context` = 题面、选项、题型、难度、考点、学生答案与结果；**判过分才加** 参考答案与解析（上游无条件带）。
- `FollowupAgent.process` 一次流式调用，输出进段落放行、核验标记、泄露检查（作答前追问时，这道题的答案在待答集合里，§6.3）。
- 上下文里的会话历史裁到最近 6 条。

---

## 6 正确性与不泄露

### 6.1 答案在哪

| 地方 | 有没有答案 |
|---|---|
| SSE `card{practice}`、`card{practice_set}`、`result`、`progress` | 没有，直到这张卡判完分（`result` 里带答案、解析） |
| `sessions.db` 卡片消息 `extra_json` | 没有；答案在 `secret_json`（任何路由都不返回，V13 已有遍历测试，加上新路由） |
| `library.db` `gen_keys` | 有；只有服务端读：判分、导学 `library_question_id`、题库「做过以后显示」 |
| 模型侧 | 逐题的输出、出题历史（含参考答案，照上游）、作答后的追问上下文 |
| 日志 | 没有任何题目、答案、主题、工具参数的文字；只有批 id、计数、原因码 |

### 6.2 答案的核对（`agentic/practice_keys.py`，挂在逐题的规范化之后、修复之前）

| 题型（上游 → 卡片） | 判分 | 出题时的检查（不过 → 计入 `issues`，走上游的一次修复） |
|---|---|---|
| choice → choice（A–D） | 按字母，也认按值说出的选项 | 上游的四项、答案是字母；选项去重；若正确选项能读成值且带 `verify`，核验层判 `bad` → `answer_fails_verify` |
| true_false（上游判断题）→ choice（「对」「错」两项） | 按字母 / 对错词 | 答案是 true / false（上游） |
| fill_in_blank → short | `live/judge.py` | 题面恰有一处 `____`（上游）；答案必须 `read_value` 读得出，否则 `blank_not_value`（修一次，仍不行就降成开放题） |
| short_answer → short 或 open | 能读成值走 judge，否则开放题 | 有 `verify` 时同上 |
| written → open | `task` 模型判分（`semantic_assessment`），「模型判分」，不计分 | 上游的字段检查 |

- `verify` 判 `ok` → 卡上「答案已核对」（`verified`）；`bad` 两次 → 这题不出；`open` → 不标，照常确定性判分。
- 近似重复：与本批前面的题 `text_similarity ≥ 0.85`、与题库已有题（非参考题）`≥ 0.92` → `duplicate`。
- 「模型说我核过」没有效力，✓ 只由代码打（同 V13 §6.1）。剩下的风险：答案本身算错而又没写 `verify` 的值题，代码发现不了（§12.1 第 1 条、§11 的复算抽查）。

### 6.3 待答题的泄露检查（`agentic/keyguard.py`）

- 待答集合 = 本会话里没判分的 `practice` / `check` / `quiz` 卡的答案（v1.3 的检查题与导学题卡顺带补上）。
- 每个放行的段落（探索前言、追问回答、同一会话的聊天回答）：值答案用 `judging._poll` 造一个 `Poll`，交给 `vetmarks.LeakGuard` 现有的判定（`answerer.learner_leak` 那一套，含 V13-FIX2 的 `$…$` 与 ± 处理）；选择题用 `letter_leak` 加正确选项正文的整句匹配。命中的段落换成固定一句「这道题先自己做，交了答案我们再细说。」（`key_leak`），后面的段照常。
- 和课的 `poll_leak` 合成一个守则链（课的先查）；守则失败时扣下段落（同 `LeakGuard`）。

### 6.4 其它守则

- 题面、选项、解析过 V13 的正文清洗（控制与方向字符、`<think>`、不渲染原样 HTML）。
- 题面长度 20–800 字，选项每项 ≤ 300 字，解析 ≤ 1 500 字；超了截断并计 `issues`。
- 一批里没有一道成功的：`error{plan_unusable|quiz_failed}`，不建题库卷。

---

## 7 前端

### 7.1 搬成逻辑的

| 上游 | 行数 | 目标 | 用处 |
|---|---|---|---|
| `web/lib/quiz-question-type.ts`（`normalizeQuizQuestionType`、四个题型判定函数（判断题那个改名 `isTrueFalse`）） | 113 | `apps/web/src/agent/practice.ts` | 题型中文名、卡片样式分支；`resolveChoiceAnswerKey` 不要（答案不在页面）。上游 `tests/quiz-question-type.test.ts` 改写 |

### 7.2 重做的（参照上游界面，用我们的组件）

| 上游 | 行数 | 我们的 | 简化 |
|---|---|---|---|
| `components/quiz/QuizViewer.tsx` | 1 418 | `chat/QuizCard.tsx` 加序号角标与「问这道题」；新 `chat/PracticeSetCard.tsx` | 每题一张卡，各自交答案；不要「一起交卷」、图片作答、自动滚动 |
| `components/quiz/QuizConfigPanel.tsx` | 767 | `library/PracticeDialog.tsx` | 来源三选一、题数、题型多选、难度；不要上传 PDF |
| `QuizFollowupTabBody.tsx`、`FollowupChatComposer.tsx`、`context/QuizFollowupContext.tsx` | 1 426 | 线程里的普通回合 | 追问就是会话里的下一条消息，带 `followup` |
| `lib/quiz-judge.ts` | 157 | — | 判分在服务端 |

改动点：`chat/Thread.tsx` / `AgentTurn.tsx` 画 `practice` / `practice_set` 卡与「出题中 · 第 i/n 题」行；`chat/Sidebar.tsx` 练习会话的「练习」角标；`library/LibraryView.tsx` 工具栏「出一组题」、卷视图「仿这份卷出题」、题目行「出几道类似的题」；`library/Filters.tsx` 来源加「生成」；题目行与抽屉：生成题有「生成」徽标、「答案已核对」，答案处写「做过以后显示」和「做这道题」；`learn/Objective.tsx` 一个按钮。数学照旧 `typesetMath`（MathJax），不加 KaTeX。

### 7.3 网络

`agent/api.ts`：`createPracticeSession(req)`（`POST /api/sessions {mode: practice}` 后立刻 `POST …/turns {practice}`）、`followup(sid, qid, text)`；其余沿用 v1.3 的 SSE 读取、续读、取消。

---

## 8 花费与时延

### 8.1 量出来的字数

| 提示包段（上游中文） | 字符 | 估 token（中文一字一 token、其余四字符一 token） |
|---|---|---|
| `explore.system` / `user_template` | 2 242 / 243 | 1 616 / 108 |
| `plan.system` / `user_template` | 1 176 / 184 | 665 / 90 |
| `quiz_step.system` / `user_template` | 2 593 / 353 | 1 485 / 159 |
| `repair.system` / `user_template` | 631 / 164 | 284 / 48 |
| `tool_summarizer.system` | 370 | 288（缺省不调） |
| `protocol.*`（协议违规时才发） | 773 | 523 |
| `followup_agent`（两段） | 318 | 232 |
| 工具定义 `library_questions` / `check_question`（JSON） | 898 / 1 329 | 约 230 / 340 |

删知识库与编程题、加数学规则和 `verify` 后估计各段 ±10%，下面按上游数算。

### 8.2 每批几次调用、多少钱（Haiku 5.5：输入 0.10、输出 0.50、缓存读 0.01、缓存写 0.125 美元 / 百万 token）

一批 5 题、自选主题（探索 2 次：查一次题库再收尾；规划 1 次；逐题 5 次；修复按一成算 0.5 次）：

| 调用 | 次数 | 未缓存输入 | 缓存读 | 输出（含低档思考） |
|---|---|---|---|---|
| 探索 | 2 | 2.0k + 2.6k（学习者块、历史 ≤ 12 条、请求、工具结果） | 2.2k × 2 | 0.35k × 2 |
| 规划 | 1 | 1.4k（轨迹 + 参数） | 0.7k | 0.7k |
| 逐题 | 5 | 0.5k × 5（模板、已出的题）；第 1 题另写入共享块 1.6k | 3.1k × 4 + 1.5k | 0.65k × 5 |
| 修复 | 0.5 | 1.0k | 0.3k | 0.4k |
| 合计 | 8.5 | ≈ 9.0k → 0.0009 | ≈ 19k → 0.0002 | ≈ 4.9k → 0.0024 |

再加每批共享块写缓存 1.6k（0.0002）、五分钟内第一批的静态前缀写缓存约 4.4k（0.0006）。

| 场景 | 调用数 | 估计费用 |
|---|---|---|
| 自选主题 / 考点，5 题 | 约 8.5 | **约 0.004 美元**（≈ ¥0.03；输出占六成） |
| 同上，10 题 | 约 14 | 约 0.006 美元 |
| 仿题，5 题（无探索、规划） | 约 5.5 | 约 0.0023 美元 |
| 聊天里 `practice_questions`，3 题（聊天一轮 + 规划 + 3 题） | 约 5 | 约 0.003 美元 |
| 追问 | 1 | 约 0.0004 美元 |
| 答题判分（选择、值） | 0 | 0；开放题一次 `task` 调用 |

wtok（没有单价时）：一批 5 题约 3.7 万 wtok。每日「辅导」上限 ¥3（Haiku 5.5 折约 420 万 wtok）够约 100 批；`practice` 与 `chat`、`mastery` 共用这个上限，备课仍走自己的上限。

时延（小模型每次 2–5 秒，逐题串行，照上游——后一题要看前面出过的题）：5 题自选约 25–40 秒，第一张题卡约 10–15 秒出现；探索前言约 2–4 秒开始流。

### 8.3 上限（`agentic/limits.py` 的 `practice` 一项，设置里可改）

| 项 | v1.4 | 上游缺省 |
|---|---|---|
| 每批题数 | 练习会话 ≤ 10、聊天工具 ≤ 5 | 不限 |
| 探索轮数 | 2（= 探索的调用数：最后一轮被告知收尾，轮数用完不再加强制收尾的调用；FIX1） | 8（用完再加 1–2 次强制收尾） |
| 每题轮数 | 3 | 5 |
| 工具结果概括 | 关 | 开（每个工具结果多一次调用） |
| 每次输出 token：探索 / 规划 / 逐题 / 修复 / 概括 | 1 200 / 1 500 / 3 000 / 2 000 / 600（评测后由 1 500 / 1 000 上调；追问 800 → 1 500） | 4 000 / 6 000 / 3 000 / 2 500 / 800 |
| 每批输入 token 合计 | 150k | 无 |
| 每批调用数 | 4 + 3 × 题数 | 无 |
| 回合时长 | 120 秒（聊天工具：聊天时限 + 60 秒） | — |

最坏情况（5 题、每项都打满）：调用数到批上限 4 + 3 × 5 = 19 次为止，输出 ≤ 2 × 1 200 + 1 500 + 16 × 3 000 ≈ 5.2 万 token，约 0.03 美元（FIX1 按现在的上限重算；原写 29 次、4.4 万 token、0.022 美元，是按旧的每次输出上限、不计批调用上限算的）。超了任何一项：已出的题照常存和显示，`done.reason = budget`。

---

## 9 工作包

### 9.0 分包规则

沿用 V13 §9.0 与 `v14-rules`：一个包一个代理，「文件」列以外只读；每包交代码、测试、`docs/handoff/V14-<包名>.md`（实测数字、砍了什么、缺口）；名表 0 命中（`scripts/check-names.py` 的 `ROOTS` 加本文，由 WP14-0 改；撞名表的名字改名，不加豁免）；`prep/prompts/__init__.py` 不动；`qa.v6 2.md` 不碰；署名行与 `THIRD_PARTY_NOTICES.md` 各包自己的小节；测试只用 mock；`pnpm test` 收尾跑一次。

**并行**：第一波 WP14-0、WP14-1、WP14-2 互不依赖（1、2 先按本文 §4 的名字写，WP14-0 合并后对齐）；第二波 WP14-3a、WP14-3b、WP14-4 三个代理并行（文件不重叠）；然后 WP14-5，最后 WP14-6（计费，手动）。

### 9.1 工作包

| 包 | 内容 | 文件（只有本包写） | 依赖 | 规模 |
|---|---|---|---|---|
| **WP14-0 契约、存储、名表** | `AgentMode` 加 `practice`；`AgentQuiz.kind` 加 `practice` 及 `set_id`、`index`、`total`、`library_question_id`；新卡 `AgentPracticeSet`；`PracticeRequest`；`TurnCreate.practice`、`followup`；`ChatStatus` 加 `practice`；`PaperSource` 加 `gen`；`QuestionSummary.generated`、`key_status`；`library.db` 迁移 0006；`SCOPES` / `AGENT_SCOPES` 加 `practice`；`REQUEST_ROLE` / `ModelRequest.role` 加两项；契约生成；`ROOTS` 加本文 | `packages/contracts/contracts/{agent,library,rest}.py`、生成的 TS、`library/migrations/0006_generated.sql`、`library/db.py`（只认第 6 版）、`library/spend.py`、`providers/base.py`（只加映射）、`modelport/__init__.py`、`scripts/check-names.py`、`services/tutor/tests/library/test_v14_store.py` | — | S |
| **WP14-1 流水线移植** | §3.1 全部：`agents/question/**`、五个垫片、三个提示包；改写上游 38 + 5 + 1 个用例 | `agentic/agents/question/**`、`agentic/agents/_shared/tool_runtime.py`、`agentic/i18n/**`、`agentic/runtime/request_contracts.py`、`agentic/services/config/loader.py`、`agentic/services/llm/reasoning_params.py`、`agentic/prompts/zh/question_{pipeline,followup,status}.v1.yaml`、`services/tutor/tests/agentic/question/**`、`THIRD_PARTY_NOTICES.md`（本包小节） | — | L |
| **WP14-2 入库与答案检查** | `library/generated.py`（存一批、读答案、历史查询、学习者删除时置空）；`agentic/practice_keys.py`（§6.2）；`exemplars.origin` 排除 `gen`；`store._question_summaries` 带 `generated`；题库路由的「生成」筛选与「做过以后显示答案」 | `library/generated.py`、`library/exemplars.py`（一处）、`library/store.py`（只改摘要）、`library/api.py`（筛选与答案路由）、`learner/ops.py`（只加置空）、`agentic/practice_keys.py`、`services/tutor/tests/library/test_generated.py`、`services/tutor/tests/agentic/test_practice_keys.py` | — | M |
| **WP14-3a 练习回合与守则** | `agentic/practice.py`；`turns.py` 的 `practice` 分支与 `followup`；`limits.py` 的 `practice`；`sse.py` 的题卡 / 题组卡映射与阶段文案；`judging.CheckGrader` 接 `practice` 卡、开放题走 `task`；`evidence.py` 的 `origin = practice`；`keyguard.py` 并入守则链；`api/turns.py` 收新字段 | `agentic/{practice,keyguard,turns,limits,sse,judging,evidence}.py`、`agentic/api/turns.py`、`services/tutor/tests/agentic/test_practice_turn.py`、`test_keyguard.py` | WP14-0、1、2 | M |
| **WP14-3b 聊天工具与导学** | `practice_questions`（§5.2）；`library_questions` 的 `generated` / `keyed`；`mastery_quiz(library_question_id)`；工具规格表；`agentic_chat.v2.yaml`、`mastery_loop.v3.yaml` | `agentic/tools/{practice_questions,library_questions,builtin_specs}.py`、`agentic/capabilities/mastery/tools.py`（只改 `MasteryQuizTool`）、`agentic/prompts/zh/{agentic_chat.v2,mastery_loop.v3}.yaml`、`services/tutor/tests/agentic/test_practice_tool.py` | WP14-0、1、2（与 3a 并行，`practice.py` 的入口按本文对齐） | M |
| **WP14-4 网页** | §7 全部：`practice.ts` 与上游用例、`PracticeSetCard`、`QuizCard` 序号与追问、线程与侧栏、`PracticeDialog`、题库入口 / 筛选 / 徽标 / 答案显示、考点页按钮、`agent/api.ts` | `apps/web/src/agent/{practice,api}.ts` 与测试、`apps/web/src/chat/{QuizCard,PracticeSetCard,Thread,AgentTurn,Sidebar}.tsx`、`chat/chat.css`、`apps/web/src/library/{PracticeDialog,LibraryView,Filters,PaperList}.tsx` 与测试、`apps/web/src/learn/Objective.tsx` | WP14-0 | M |
| **WP14-5 mock 场景与端到端** | `testing/scenarios_v14.py`（`practice` 场景，认 §4.6 的固定短语）；`provider_mock.py` 注册；`apps/web/e2e/v14-practice.spec.ts`；进程内的 mock 端到端 | `testing/scenarios_v14.py`、`testing/provider_mock.py`（只注册）、`apps/web/e2e/v14-practice.spec.ts`、`services/tutor/tests/agentic/test_practice_e2e_mock.py` | 全部 | M |
| **WP14-6 真实模型评测（手动，计费）** | §11 | `fixtures/eval/practice/*.json`、`fixtures/tools/practice_eval.py`、`docs/handoff/V14-EVAL.md` | 全部 | S（≤ 0.5 美元） |

### 9.2 各包验收

- **WP14-0**：迁移幂等（第 5 版库升到第 6 版，再跑一次不变）；旧会话、旧卷、旧路由照旧；`secret_json` 遍历测试覆盖新路由；`gen_keys` 的列不出现在任何 `QuestionDetail` / `QuestionSummary` 的序列化里；`lesson_key` 回归不变；契约新鲜。
- **WP14-1**：改写过来的上游用例全过（砍掉的列在交接文档）；`grep -r "deeptutor\." agentic/` 为空；静态检查：`agentic/agents/question` 里所有 import（含函数内）都能解析，没有指向被砍模块的；用脚本化客户端：自选主题 = 探索 2 + 规划 1 + 每题 1 次；仿题 = 每题 1 次；`explore=False` 跳过探索；只推理的规划降档重试一次；坏 JSON 修一次；逐题与规划的系统提示在同一批内逐字节相同；题目事件的正文里没有答案（上游的 Markdown 被换掉）；结果信封给页面的那部分没有答案。
- **WP14-2**：一批入库后：一份 `gen` 卷、题数 = 成功数、选项与标签齐、`gen_keys` 齐；`qfts` 搜不到答案文字；例课索引不含 `gen` 卷；`practice_keys`：`1/3`、`\frac{\sqrt2}{2}`、`(1,3)` 读得出，「略」读不出（`blank_not_value`）；`verify` ok / bad / open 各一例；与题库已有题、与参考题的近似重复正反例；删学习者后 `learner_id` 为空、题还在。
- **WP14-3a**：SSE 顺序：`turn → stage(探索) → tool → para… → stage(规划) → stage(出题) → (progress, card{practice})×n → card{practice_set} → result → done`；网络与存库里作答前都没有答案（遍历所有事件与消息的 `extra_json`）；答题 0 次模型调用判分，判完卡片带答案；开放题走 `task` 且不写计分证据；追问：作答前上下文没有答案、mock 故意说出答案的段被换成 `key_leak` 固定句，作答后上下文带答案；超上限不发请求；每批调用数、时长上限各一例；日志扫描不含题目、答案、主题文字。
- **WP14-3b**：聊天里 mock 调 `practice_questions` → 题卡流出、回合结束；`mimic_message_id` 取的是学生原文（mock 改过的题面被忽略）；一天第 6 次被拒；`mastery_quiz(library_question_id)` 的待答题答案来自 `gen_keys`，模型传的 `expected_answer` 被忽略，取不到答案时工具失败；`library_questions` 能返回生成题且不带答案。
- **WP14-4**：线程快照（前言 → 进度行 → 题卡 × n → 题组卡 → 判分结果 → 追问）；对话框三种来源各发对请求；题库「生成」筛选、徽标、「做过以后显示」；判分前 DOM 里没有答案；数学是 SVG。
- **WP14-5**：§10 全过；现有 e2e 不改全过。

### 9.3 共同验收

`pnpm test` 全绿；`pnpm test:e2e`（另起的栈）全过；`prompts/__init__.py` 哈希前 16 位不变；精确档 p01–p06 编译结果不变；没有新依赖；`THIRD_PARTY_NOTICES.md` 行数等于带署名行的文件数。

---

## 10 端到端（`apps/web/e2e/v14-practice.spec.ts`，脚本化 mock）

另起一套栈（照 `docs/DEVELOPMENT.md` 与 V13 §10）：`LT_DATA_DIR=$(mktemp -d)`、ingest 7962、讲题服务 7960、Vite 5373，`python -m tutor.testing.provider_mock --port 7871 --scenario agent,practice`，`LT_E2E_BASE_URL=http://127.0.0.1:5373`；不碰本机 `data/` 和 5273 / 7860 / 7862。

1. 题库「出一组题」→ 主题「等差数列」、3 题 → 跳到练习会话；mock 探索第 1 轮调 `library_questions`（工具行可展开）、第 2 轮收尾前言 → 前言 2 秒内出现 → 规划 → 3 张题卡依次出现，「第 i/3 题」进度行；题组卡写「已存进题库」。
2. 整个过程中网络响应与 DOM 里从未出现任何一题的答案；答第 1 题（选择）→ ✓、出现答案与解析；答第 2 题（填空「二分之一」，答案 `\frac12`）→ ✓（判分：内核），卡上「答案已核对」。
3. mock 让第 3 题第一次的 JSON 缺选项 → 修复调用 → 正常出卡；另一条用例让 `verify` 两次判 `bad` → 这题不出，题组卡「出成 2 / 3」。
4. 作答前对第 3 题「问这道题」→ mock 的回答里直接写出答案 → 那一段被换成固定句；答完再问 → mock 记录的请求里有参考答案。
5. 题库「生成」筛选能看到这 3 道（失败的那道没有）；抽屉里答过的显示答案，没答过的写「做过以后显示」；「做这道题」开出一张题卡、不调模型（mock 请求数不变）。
6. 卷视图「仿这份卷出题」（种子卷含 1 道有图的题）→ 不走探索与规划，题组卡写「跳过 1 道有图的题」。
7. 聊天会话「出两道等差数列的题」→ mock 调 `practice_questions(count=2)` → 两张题卡在同一回合流出、回合结束。
8. 导学：mock 调 `mastery_quiz(library_question_id=…)`（同时故意传一个错的 `expected_answer`）→ 按题库答案判分正确。
9. 回合进行中刷新 → 续上，题卡不重复；中途取消 → 已出的题留在线程和题库里。
10. 没有 `answerer` 的栈：「出一组题」灰掉，「做这道题」可用。

---

## 11 真实模型小评测（手动，Haiku 5.5，硬上限 0.5 美元）

只量 mock 量不出来的：模型守不守协议、答案对不对、费用和调用数是否在估计内。跑之前打印预估，超预算不开新批；回答写本地缓存，重跑不花钱。

- **题集** `fixtures/eval/practice/`：自选主题 8 批 × 5 题（等差数列、二次函数、三角恒等变换、导数与单调性、古典概型、空间角、一元二次不等式、复数）；仿题 4 批 × 5 题（用 fixtures 里的样卷）；聊天工具 4 回合；追问 6 次（3 次作答前、3 次作答后）。
- **复算抽查**（只在评测里做）：每道值答案的题，另起一次不带答案的调用解题，用 `live/judge.py` 比对；不一致的人工看。约 60 次 × 0.0005 美元。
- **脚本** `fixtures/tools/practice_eval.py`：读本机配置的 `answerer` / `task`，跑完整的练习回合（真实判分与核验，不渲染），输出 CSV（不含文字）：每批调用数、修复次数、`issues` 种类、`verify` ok / open / bad、值答案可读率、复算一致率、近似重复数、泄露替换数、首卡时间、总时长、输入 / 缓存读 / 缓存写 / 输出 token、费用。文字另存本地文件给人看，不进仓库。
- **估计**：8 × 0.004 + 4 × 0.0023 + 4 × 0.003 + 6 × 0.0004 + 60 × 0.0005 ≈ 0.09 美元，跑两遍看波动约 0.18 美元，`--budget-usd 0.5` 硬停。
- **门槛**（v1.4 缺省打开之前）：修复后仍有 `issues` 的题 ≤ 5%；值类题的答案可读率 ≥ 90%；`verify` 判 `bad` 的题 0 道出到学生面前；复算不一致且人工确认答案错的 ≤ 5%；一批内重复 0；仿题与参考题 `text_similarity` 都 < 0.85 且考点标签重合 ≥ 80%；作答前泄露 0；每批调用数 ≤ 题数 + 4；5 题一批 ≤ 0.008 美元；首卡时间中位数 ≤ 15 秒。
- **人工看**：用户读 3 批，三档打分（题对不对、难度合不合适、像不像参考题），记进交接文档；不用模型当评委。

---

## 12 风险、不做与待定

### 12.1 风险

1. **答案算错。** 生成题最大的风险。缓解：值题确定性判分、`verify` 与核验层、`bad` 不出、评测复算抽查；卡上只有核过的才写「答案已核对」。剩下：没写 `verify` 的值题和开放题的参考答案没人核（§12.3 第 2 条）。
2. **泄露。** 上游把答案流到页面，搬的时候漏改一处就泄露。缓解：§6.1 的表逐项有测试；网络与 DOM 双重检查；待答集合的段落守则。
3. **小模型守不住标签协议和 JSON。** 缓解：上游的协议修复提示、一次 schema 修复、`json_parser` 的修补；评测看 `issues` 率。
4. **花费随题数线性涨、输出占大头。** 缓解：每批上限、逐题输出上限 1 500、缓存静态化、共用每日上限。
5. **上游改得快。** 缓解：目录与文件名一一对应，交接文档记上游提交号。
6. **题库被生成题淹没。** 缓解：`gen` 卷单独筛选、整批可删、例课索引排除。
7. **名表。** 上游里有撞名表的词时改名（提示包、测试同步），不加豁免。

### 12.2 不做（本版刻意不做）

- 上传 PDF 直接仿（走导入）、看图题与带图的仿题、编程题、英文提示包。
- 逐题并行生成（上游串行，后一题要避开前面的题）。
- 练习作答推动导学门槛（只经 `mastery_quiz(library_question_id)`）。
- 生成题的课备好后用课的结论反核 `gen_keys`（`answer_check` 现在只比卷面答案；以后可以接上）。

### 12.3 待定问题（本文先按括号里的做法写，主会话定）

**已定（2026-12-17，主会话）：** 11 条全部按括号里的推荐做法。

1. **出的题自动进题库，还是学生点「存进题库」才进？**（**自动进**：导学的 `library_question_id` 和出题历史都要它；整批可删；有未修好问题的不进。）
2. **运行时要不要每题再做一次独立复算核答案？**（**本版不做**，只写 `verify`；每题多一次调用、约多五成费用。评测里复算不一致确认错的超过 5% 时，打开设置项 `practice.cross_check`，缺省改开。）
3. **聊天工具是在当前回合里跑（跳过探索），还是结束回合后接着开一个练习回合？**（**当前回合里跑**，时限加 60 秒、至多 5 题；接力回合要改 SSE 的回合切换，不值。）
4. **流水线用哪个角色？**（**全用 `answerer`**；`task` 只做开放题判分。）
5. **练习作答进不进导学门槛？**（**不进**，同 V13 §5.3 的切线；导学里要计门槛就用 `mastery_quiz(library_question_id)`。）
6. **题库里生成题的答案什么时候能看？**（**这个学习者做过以后**；不做「直接看答案」按钮。）
7. **仿题时把卷面答案给出题模型？**（**给**，有助于出对答案；它只到模型侧，作答前不下发。）
8. **探索轮数与概括步骤。**（**2 轮、概括关**：我们的工具结果短，上游 8 轮加概括约多 4–10 次调用。）
9. **每日上限。**（`practice` **与 `chat`、`mastery` 共用 ¥3**。）
10. **学习者删除时生成题怎么办？**（**题留着，`learner_id` 置空**；作答记录随学习者删。）
11. **评测花费。**（**只跑 Haiku 5.5，≤ 0.5 美元**。）

---

## 13 新名字

| 名字 | 是什么 |
|---|---|
| `agentic/agents/question/**` | 上游出题模块的移植（相对路径同上游） |
| `question_pipeline.v1.yaml`、`question_followup.v1.yaml`、`question_status.v1.yaml` | 提示包；固定短语「这一步是出题探索 / 出题规划 / 写一道题 / 修题 / 题目追问」 |
| `practice`（`AgentMode`、`ChatStatus`、spend scope、证据 `origin`） | 练习会话、记账、证据来源 |
| `PracticeRequest`、`TurnCreate.practice`、`TurnCreate.followup` | 新契约 |
| `practice`（`AgentQuiz.kind`）、`AgentPracticeSet`（`practice_set` 卡）、`set_id`、`index`、`total`、`library_question_id` | 题卡、题组卡 |
| `agent_practice`、`agent_practice_followup` | 请求名（→ `answerer`） |
| `practice_questions` | 聊天工具；`PRACTICE_EXTRA_S` |
| `library_question_id`（`mastery_quiz` 参数）；`generated`、`keyed`（`library_questions` 字段） | 导学与题库接入 |
| `gen`（`papers.source`）、`gen_batches`、`gen_keys`、`0006_generated.sql`、`QuestionSummary.generated`、`key_status` | 题库存储 |
| `agentic/{practice,keyguard,practice_keys}.py`、`library/generated.py` | 本项目新模块 |
| `verify`、`verified`；`answer_fails_verify`、`blank_not_value`、`duplicate`、`key_leak`、`plan_unusable`、`quiz_failed`、`mimic_empty`、`topic_required` | 字段与原因码 |
| `practice.cross_check` | 待定的设置项（§12.3 第 2 条） |
| `PracticeDialog.tsx`、`PracticeSetCard.tsx`、`agent/practice.ts` | 前端 |
| `scenarios_v14.py`、`v14-practice.spec.ts`、`practice_eval.py`、`fixtures/eval/practice/` | mock、端到端、评测 |

---

## 14 名表检查

本文写完后，在草稿目录里复制一份 `scripts/check-names.py`、把本文加进 `ROOTS` 跑过一次：0 命中。仓库里的 `ROOTS` 由 WP14-0 改；移植进来的代码与提示词由各移植包自己跑。

---

## 15 落地状态（2026-12-17）

- **已落地并推送：** WP14-0（契约、`library.db` 第 6 版、`practice` 计费）、WP14-1（流水线移植，19 个署名文件）、WP14-2（`gen` 卷、`gen_keys`、`practice_keys`、做过才显示答案）、WP14-3a（练习回合、`keyguard`、追问、「做这道题」零调用、会话列表）、WP14-3b（聊天工具 `practice_questions`、`mastery_quiz(library_question_id)`、`agentic_chat.v2` / `mastery_loop.v3`）、WP14-4（网页）、WP14-5（mock 场景 `practice`、`v14-practice.spec.ts`）、WP14-6（真实模型评测，见 `docs/handoff/V14-EVAL.md`）。交接文档 `docs/handoff/V14-*.md`。
- **测试：** `pnpm test` 全绿（pytest 10 120、ingest 204、board-runtime 619、web 1 117），名表 0 命中；端到端在另起的栈上连跑两次 132 过、0 败（mock `--scenario cube,series,live_draw,agent,practice`）。
- **真实模型（Haiku 5.5，花费 0.178 美元）：** 修复后修完仍有问题的题 3.7%、值答案可读 92%、作答前泄露 0、5 题一批最高 0.0070 美元、首张题卡中位 10.9 秒；人工复算 120 道答案错 2 道（1.7%），`practice.cross_check` 保持关。聊天里要求练习时 8/8 调了工具。
- **未达标 / 开放：** 每批调用数超「题数 + 4」（14 批里 3 批到 10 次，探索偶尔 3 次）；`keyguard` 对追问提示误换偏多（10 次里 7 次是误报：列表编号、说出选项字母）；与答案无关的恒等式 `verify` 仍得 ✓；短题干仿题只改数字时相似度 ≥ 0.85 被丢；`mimic_message_id` 未被用到（模型把题意改写进 `topic`）；个别题写「如图」却没有图；导学题卡的答案在 `learner.db`，`keyguard` 不覆盖；题库里点生成题那一行会开始备课。用户自己看 3 批题的人工评审未做（题文在本地 `.results/`，不进仓库）。
- **FIX1（2026-12-17，见 `docs/handoff/V14-FIX1.md`）：** `keyguard` 先把段落按学生读到的样子读（行首编号、「第 n 步/题」、「选一个」、`$…$` 里的小写 a–d、「A、B、C、D」这类选项串都不算说答案；「排除」恰好其余三项算泄露），评测里 10 处换掉的段落重放后只换 5 处，误报 7/10 → 1/5；探索轮数成硬上限（最后一轮被告知收尾，轮数用完不再加强制收尾调用）；题面或选项提到「如图 / 下图 / 图中」计 `figure_missing`，修一次仍有就不出（`question_pipeline.v2.yaml`）；`verify` 必须依赖答案（答案移位后仍成立、或式子里没有答案 → `open`，不打「答案已核对」）；`mimic_message_id: 0` = 学生刚发的这条（模型看不到消息 id），工具说明与 `agentic_chat.v3.yaml` 要求仿学生的题时一定传它。§8.3 的最坏情况按现在的上限重算。复测（Haiku 5.5，0.045 美元，6 个主题批 + 3 个聊天）：探索每批 ≤ 2 次（原 8 批里 3 批 3 次），流水线调用每批 8–9 次；作答前追问只换掉 1 段（下标 `$a_3$` 被读成值，已修）；「如图」0/37；`mimic_message_id` 1/1（传 0）。仍开放：仿一道题只出 1 道（`count` 不起作用）；与题设无关、但确实用到答案数字的 `verify`（如 `2+2·3=8`）仍打 ✓。
