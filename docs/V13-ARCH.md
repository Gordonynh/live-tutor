# v1.3 架构：移植 DeepTutor 的代理式辅导聊天与导学（agent loop + mastery path）

日期：2026-12-16。基线：v1.2 设计之后的工作树（[`docs/V12-ARCH.md`](V12-ARCH.md)）、v1.0 学习者画像（[`docs/V10-ARCH.md`](V10-ARCH.md)）、v1.1 现场画图（[`docs/V11-ARCH.md`](V11-ARCH.md)）。名字沿用 [`docs/GLOSSARY-V05.md`](GLOSSARY-V05.md)、V09-ARCH §11、V10-ARCH §11、V12-ARCH §13；本文新增的名字集中在 §13，正文第一次出现时加反引号。本文只是设计，没有改代码。

背景：今天的首页是「发一道题 → 后台备一节课 → 点开始听课」；会话里打的字一律打开课堂、交给现场回答模型（`answerer`，`live@v3` / `live@v4`），回答是编译过、核过数的一到三句板书讲稿。学生想问的经常不是一道题，而是一个概念、一个方法或课里的某一步；想系统地学一个考点时也没有「一步一步带着学、学会了才往下走」的东西。用户的决定（2026-12-16，取代本文的第一版轻量设计）：**整体移植** DeepTutor 的带工具调用的聊天代理循环（`agents/loop`）和导学 / 精通之路（`capabilities/mastery` 及它要用的 `learning/*`），`services/session` 只带够它跑起来的部分；出题（`agents/question`）不太缠就一起搬。知识库 / RAG、Next.js 网页、KaTeX、嵌入的几何作图组件照旧不要，依赖它们的能力砍掉或打桩，本文写明是哪些。

依据（为核对现状读过的代码与数据；下文「现状」只写这些地方能看到的事实）：

- live-tutor：`apps/web/src/chat/*`、`apps/web/src/lesson/PollCard.tsx`、`packages/board-runtime/src/typeset.ts`、`services/tutor/tutor/{sessions,providers,live,learner,library}/*`、`api/routes.py`、`prep/prompts/README.md`、`modelport/__init__.py`、`library/spend.py`、`contracts/{rest,kernel,lesson}.py`、`testing/provider_mock.py`、`services/tutor/pyproject.toml`。
- DeepTutor（本机检出 v1.6.15，提交见 `THIRD_PARTY_NOTICES.md`）：`deeptutor/agents/{loop,chat,_shared,question}`、`deeptutor/runtime/{agentic,registry,stream_bus.py}`、`deeptutor/core/*`、`deeptutor/capabilities/{protocol.py,mastery}`、`deeptutor/learning/*`、`deeptutor/services/{session,llm,prompt}`、`deeptutor/tools/{builtin,ask_user.py,mastery_nav.py}`、`deeptutor/api/routers/mastery_path.py`、`web/{features/chat,components/chat,components/space/learning,lib}`、`pyproject.toml`、各包的 `package.json` 许可字段。
- 离线测量（scratchpad 里的一次性脚本，不进仓库，没有模型调用）：① 用 AST 算 DeepTutor 模块的 import 闭包和行数（§2.2）；② 数提示词和工具定义的字符数（§8.1）；③ 用空的 `VetBasis` 让核验层判 21 条常见式子（§6.2）。

约束（仓库规则）：`services/tutor/tutor/prep/prompts/__init__.py` 一个字节都不改（sha256 前 16 位 `714c68c6afc39cb7` 在每个课程缓存键里）；已有课程的缓存键不变；问题、回答、题目的文字不进日志；名表 0 命中（移植进来的代码和提示词同样要过）；测试只用 mock；任何地方都不收 GPL / AGPL 代码或依赖。

---

## 0 决定

1. **照搬目录结构，换一个包前缀。** DeepTutor 的模块原样放进 `services/tutor/tutor/agentic/`，相对路径不变（`deeptutor/agents/loop/agent_loop.py` → `tutor/agentic/agents/loop/agent_loop.py`），import 机械地把 `deeptutor.` 换成 `tutor.agentic.`。这样以后能对着上游逐文件比较。核心是 **71 个文件、2.9 万行**；连同接缝处要改写的会话、模型辅助函数和导学接口，涉及的上游源码约 **3.4 万行**（§2.2、§3）。
2. **接缝处放「垫片」模块，路径和上游同名。** 上游 import 的 `services.llm`、`services.config`、`services.path_service`、`multi_user.*`、`services.workspace.*` 等约 70 个外部名字，不搬原件，在同名路径下写一个小模块，只导出被用到的名字，实现接到我们自己的提供方、会话库、学习者库（§4）。依赖知识库、联网、执行代码、插件的分支删掉，不留死代码。
3. **模型调用走我们的 `providers/`，先给它补上工具调用。** 循环吃的是 OpenAI 形状的流式块（`client.chat.completions.create`，`delta.tool_calls`）。做法：把当初从 DeepTutor 提供方里删掉的工具调用部分补回我们的 `anthropic.py` / `openai_compat.py`（新方法 `stream_events`，旧的纯文字接口一字不动）；再把上游 `runtime/agentic/client.py` 里的 `_ProviderOpenAIAdapter` / `_ProviderOpenAIStream` 改写成套在我们 `ChatClient` 外面的适配器。循环本身不改调用方式（§4.1）。
4. **两种模式，一条线程。** 「聊天」是上游的 `ChatCapability`（一个探索式代理循环）；「导学」是上游的 `MasteryCapability`（同一个循环、换导师的提示包和 16 个精通工具中的 12 个，分 规划 / 学习 / 复习 三个模式，掌握门槛由引擎判，不由模型判）。两者都画在我们的聊天线程里，和课卡交替出现；课堂面板开着时打的字仍然交给现场回答（§1）。
5. **开课是循环里的一个工具 `start_lesson`，开不开由代码定。** 工具只能用这个会话里学生原话里的题（按消息 id 取，模型改写不了）、题库里的题，或者过了校验的练习题；缺省是放一张提议卡（这一回合到此结束，像上游 `mastery_quiz` 的「出题即收尾」）；只有学生这一句明说要上课才直接开始。代码守着：题要确定、每日上限、同题去重、同一会话同时只备一节（§5）。
6. **正确性沿用第一版：** 回答正文里的算式交给核验层，确认的打 ✓、算错的标红并写出内核反例；有课时对着课的 `VetBasis` 核，和课的已核验结论冲突就标红；课里没答完的检查题答案不进提示词。**判分**：选择题按字母、能读成值的答案交给 `live/judge.py`（确定性）；只有开放题才用上游的 `semantic_assessment`（`task` 角色的模型），标「模型判分」，不进我们学习者画像的掌握度（§6）。
7. **花费有硬上限。** 每回合模型调用数：聊天至多 4 轮、导学至多 5 轮（上游缺省 8），每轮至多 3 个工具调用，再加一次强制收尾；回合的模型用 `answerer`（快、思考档低），工具里的附带调用（开放题判分、对话摘要、起名）用 `task`；工具定义和系统提示放在缓存前缀里，每回合变化的状态放后面的消息里。估计一回合平均 1.6 次调用（聊天）/ 2.0 次（导学），小模型一档约 0.011 / 0.017 美元（§8）。
8. **存储落在我们的 sqlite 布局里。** 精通之路的表（上游 `learning/storage.py` 本来就是 sqlite）放进 `data/learner.db`（迁移 0002，按 `learner_id` 而不是工作区分开，和学习者数据一起导出、清空）；回合的私有模型历史（工具调用和结果）放进 `data/sessions.db` 的新表 `agent_turns`；线程里看得见的东西仍是 `messages` 行（§4.5）。
9. **提示词保留上游的 YAML 结构，放进新目录** `services/tutor/tutor/agentic/prompts/zh/`，文件名带版本（`agentic_chat.v1.yaml`、`mastery_loop.v1.yaml`、`learning.v1.yaml`），只留中文，身份改成本产品，加上本项目的规则（数学、核验、课、`<learner>`）。不进 `prep/prompts/`，不进 `lesson_key`（§4.6）。
10. **Python 新依赖四个，全是 MIT：** PyYAML（读提示包）、jsonschema 与 referencing（工具参数校验 `tool_arg_guard.py`）、json-repair（小模型写坏的 JSON）。tiktoken 不加（它第一次用要联网下载编码表），用按字符估计的计数。网页加 react-markdown、remark-gfm、remark-math（MIT），数学交给已有的 MathJax `typesetMath`（§3.4、§7）。
11. **出题流水线（`agents/question`）这一版不搬。** 它的 `pipeline.py`（2 309 行）要页面索引检索工具、沙箱、PDF 解析配置、路径服务，而导学里出题本来就由 `mastery_quiz` 完成（选择题四项、选项长短相近这些规则在它的 `_normalize_quiz_contract` 里）。「出一整套练习」留到 v1.4（§3.3）。
12. **前端重做，不搬 Next.js 组件。** 搬成逻辑的：题卡 / 交接卡 / 提问卡 / 模式 / 工具事件 / 回合分组这几个纯 TS 模块，和数学定界符清洗；重做的：线程里的回合与工具行、提问卡、题卡、导学的考点地图、学习页和大纲侧栏（§7）。

---

## 1 范围与产品形态

### 1.1 做与不做

| 做（v1.3） | 砍掉或打桩（v1.3） |
|---|---|
| 聊天代理循环：多轮、工具调用、`ask_user` 暂停续答、预算收尾、截断续写 | 知识库与检索（`rag`、`kb_files`、`knowledge_frontier`、`read_source`、页面索引、嵌入向量） |
| 导学：建大纲（`mastery_build` / `mastery_revise`）、状态、讲解标记、出题、判分、跳过 / 报错题、推迟、测评、规划 / 学习 / 复习三种模式、多条路径切换 | `mastery_prepare_lesson`（PDF 页面证据）、看图练习（`visual_practice`）、按资料生成主题（`topic_materials`、`topic_generation`）、阅读记录 |
| 间隔复习与掌握门槛（上游 `learning/policy`、`scheduler`、`service`） | 联网搜索与抓取、论文 / 文献库、代码托管查询、执行代码与沙箱、文件与工作区工具 |
| `start_lesson`、`library_questions`、`check_question` 三个本项目的工具 | 笔记本、收藏、伙伴、子代理与交接、外部工具协议、插件、技能与延迟加载工具 |
| 线程：回合、工具行、提问卡、题卡、提议卡、课卡；导学页与考点地图 | 生成图片 / 视频、几何作图组件、`reason`（另调推理模型）、`brainstorm` |
| SSE 流、续读、取消、回答中途学生插话 | 出题流水线 `agents/question`（v1.4） |
| `chat` / `mastery` 花费 scope 与每日上限 | 第三方编程助手的登录适配器、密钥池、上游的提供方注册表（我们有自己的 `providers/`） |
| 核验标记、确定性判分、与课不冲突 | 聊天回答配音、聊天里画图（留了路，§12.2） |

### 1.2 线程长什么样

```
┌ 会话「什么是二面角」（聊天） ─────────────────────────────┐
│ 我：什么是二面角，和线面角有什么区别？                       │ kind chat
│ 老师（第 1 轮）：**二面角**是……（Markdown，算式 ✓ / 标红）   │ kind reply：一个回合的各轮文字
│   └ 工具行：查题库 · 二面角（3 道，2 道已备好课）            │ 工具调用（折叠，可展开看名字和摘要）
│ 老师（收尾）：……要不要做一道题？                            │
│   [提议卡] 题库 · 某卷第 9 题（已备好，不花钱）[开始听课]     │ kind offer（start_lesson 的结果）
│ [课卡] 课备好了 · 开始听课                                 │ kind lesson（一个会话可以有多张）
│ 我（课堂里打字）：为什么 PC 垂直于平面 BDE                    │ ask / answer（今天的问答，原样）
└─────────────────────────────────────────────────────────┘
┌ 导学「空间角」 · 学习模式 ─── 大纲侧栏：模块 / 知识点 / 掌握度环 ┐
│ 老师：先看线面角的定义……                                   │
│   [题卡] 第 2 次 · 中等：正方体中 A1C 与底面所成角的正切是？   │ kind quiz（mastery_quiz）
│ 我：二分之根号二                                           │
│   [题卡结果] ✓（判分：内核）                                │ judge.py
│   [大纲] 线面角 → 已掌握，下一个：二面角                      │ 引擎判的门槛
└─────────────────────────────────────────────────────────┘
```

### 1.3 入口

| 入口 | v1.3 |
|---|---|
| 首页输入框，打字 | `routeOf(text)` 猜：像一道题 →「讲成一节课」（今天的流程），否则「先聊聊」（聊天循环）；输入框下面一对按钮显示猜的结果，发之前可以改 |
| 首页输入框，照片 / PDF / 整卷 | 不变 |
| 会话里，课堂面板开着 | 现场回答（不变） |
| 会话里，课堂面板关着 | 聊天循环（带这节课的上下文）；回答下有「到课堂里问」 |
| 左栏新入口「导学」 | 考点地图（我的路径）→ 新建：从题库的考点树挑一个，或写一句目标；进入一条路径就是一个 `mode=mastery` 的会话 |
| 「我的学习」→ 考点、首页「接着学」 | 「带我学这个考点」：新建或继续该考点的导学路径 |
| 聊天里 | 上游的 `mastery_nav` 工具：聊到要系统学时给一张「去导学」的交接卡（上游的交接卡，不自动跳转） |

没有配 `answerer` 时：「先聊聊」和「导学」灰掉并写「需要在设置里配一个模型」；首页打字照今天一律当题；会话里面板关着时照今天打开课堂。

---

## 2 现状

### 2.1 live-tutor 已有的、缺的

| 部分 | 现状 | 出处 |
|---|---|---|
| 会话表 | `sessions`（`lesson_id` 可空、`question_id`、`learner_id`）、`messages`（`role`、`kind` problem / lesson / ask / answer、`content`、`lesson_id`、`spoken`、`board_json`）；`ChatStatus` 只从课读出 | `sessions/store.py`、`contracts/rest.py` |
| 首页 | 打字一律当题；会话里打字 = 打开课堂再问 | `chat/ChatApp.tsx` |
| 数学 | MathJax 4（Apache-2.0）`typesetMath`，同步 TeX → SVG，带 ams、mhchem | `board-runtime/src/typeset.ts` |
| Markdown | 没有 | `apps/web/package.json` |
| 提供方 | `ChatClient.chat` / `stream`：**只有文字**，注释写明没有工具调用；`ChatRequest.cache_prefix`、`on_usage`；Python 已有 `anthropic==2.19.0`、`openai==3.66.0` | `providers/base.py`、`anthropic.py`、`openai_compat.py`、`pyproject.toml` |
| 核验与判分 | `kernel.vet.run`（进程内）；`live/judge.py` 确定性判分 | `kernel/vet`、`live/judge.py` |
| 学习者 | `learner.db`、证据、`<learner>` 块；`mastery.py`、`retention.py` 已从 DeepTutor 搬来（后者改成一种知识类型） | `learner/*` |
| 记账 | `SCOPES = job split tag vision memory`、每日上限 | `library/spend.py` |
| mock | 本地模拟两种提供方协议（文字、流式），**不会发工具调用** | `testing/provider_mock.py` |

缺：工具调用、代理循环、导学的数据与引擎、线程里的 Markdown、没有课的会话、从聊天开课的接口、聊天的记账。

### 2.2 DeepTutor 的实际规模（AST import 闭包，2026-12-16）

| 起点 | 只按顶层 import 算的闭包 |
|---|---|
| `agents.chat.capability`（聊天） | 181 个文件、54 671 行：`services/session` 11 768、`services/llm` 10 146、`services/config` 3 625、第三方登录 2 802、`agents/loop` 2 722（顶层部分）、`tools/builtin` 2 276、`learning/storage` 2 109、`services/rag` 2 021、`services/workspace` 1 502 … |
| `capabilities.mastery.capability`（导学） | 206 个文件、68 497 行 |
| `agents.question.capability`（出题） | 155 个文件、48 128 行 |

闭包大，主要是包的 `__init__` 一层层把整个服务层拉进来。真正要的模块挑出来（§3）是 **71 个文件、29 469 行**；剩下 70 来个外部名字是接缝（§4）。

### 2.3 上游代理循环怎么跑（读 `agent_loop.py`、`pipeline.py` 所得）

- 一个回合 = 一个循环、一条不断变长的对话。每一轮一次模型调用：文字流给读者，工具调用分派后把 `role=tool` 的结果接回对话；**不调工具的那一轮就是收尾**。第一轮就不调工具是「不用探索」的快路径。
- 轮数预算用完、还有协议内的事没做完时，有一个小的收尾阶段（只许做已经开始的事），之后强制一次不带工具的收尾轮。
- `ask_user` 让回合暂停等学生回答，答了在协议内继续；超时则回合结束。
- 回合中学生又发来的话，循环在轮与轮之间读进来（`drain_user_inputs`）。
- 模型输出被截断时自动要求续写；整轮只有推理没有字时有两级提醒。
- 导学用同一个循环引擎、换提示包；每轮先读 `mastery_status`（或运行时快照）决定学什么；`mastery_quiz` 是这一回合的最后一个动作，学生的作答作为下一条消息到来，下一回合用 `mastery_grade` 判。

---

## 3 移植地图

图例：**原样** = 只换 import 前缀（和名表要求的改名）；**改写** = 保留结构与行为，改接缝或删分支；**垫片** = 同名路径的新小模块；**砍** = 不搬，引用处删掉。行数是上游文件的行数。目标路径都在 `services/tutor/tutor/agentic/` 下，表里省略这个前缀。

### 3.1 代理循环与运行时（上游约 1.6 万行）

| 上游模块 | 行数 | 目标 | 方式 | 说明 |
|---|---|---|---|---|
| `agents/loop/agent_loop.py` | 1 428 | `agents/loop/agent_loop.py` | 改写 | 删图片重放、请求缓存比较；推理 / 截断提示照搬 |
| `agents/loop/pipeline.py` | 2 034 | `agents/loop/pipeline.py` | 改写 | 删知识库预检索、工作区、多用户、笔记本、子代理、延迟工具分支；工具面换成 §3.3 的白名单；预算读我们的设置（§8.2） |
| `agents/loop/loop_host.py`、`loop_state.py`、`context_budget.py`、`prompt_blocks.py`、`ask_user_drafts.py`、`dsml_tool_calls.py`、`__init__.py` | 1 745 | 同名 | 原样 / 改写 | `loop_host` 删原生引擎分支；`dsml_tool_calls`（某些开放模型把工具调用写成文字标记时的兜底解析）原样留着 |
| `agents/loop/native_*.py`、`python_scheduler.py` | 541 | — | 砍 | 依赖上游的 TS 引擎 |
| `agents/chat/{__init__,agentic_pipeline,capability}.py` | 85 | 同名 | 原样 | |
| `agents/_shared/{capability_result,tool_composition,tool_runtime,json_output}.py` | 657 | 同名 | 改写 | `tool_composition` 删伙伴、记忆、笔记本、沙箱的组合 |
| `runtime/agentic/*`（`tool_dispatch` 955、`labeled_step` 665、`loop` 487、`tool_arg_guard` 225、`labels` 173、`messages` 162、`usage` 144、`tool_call_stream` 110、`think_stream` 93、`__init__` 80） | 3 094 | 同名 | 原样 / 改写 | `usage` 的统计改成回调我们的记账 |
| `runtime/agentic/client.py` | 798 | `runtime/agentic/client.py` | **改写（大幅缩小，约 350 行）** | 只留 `_ProviderOpenAIAdapter`、`_ProviderOpenAIStream`、`_openai_stream_chunk`、`build_completion_kwargs` 的形状；底下换成我们的 `ChatClient.stream_events`；第三方登录适配器、密钥轮换、SSL 处理、连接池全砍 |
| `runtime/stream_bus.py` | 407 | 同名 | 原样 | SSE 桥在它外面（§4.4） |
| `runtime/registry/{tool_registry,deferred_tools}.py` | 439 | 同名 | 改写 | 删插件入口；延迟工具表为空 |
| `core/{context,trace,stream,tool_protocol,capability_protocol,errors}.py` | 835 | 同名 | 原样 | |
| `capabilities/protocol.py` | 187 | 同名 | 原样 | |
| `services/prompt/{manager,lookup,language}.py` | 452 | 同名 | 改写 | 只读 `agentic/prompts/zh/`，文件名带版本（§4.6） |
| `services/session/{provider_response_state,model_history,protocol,ask_user_trace}.py` | 801 | 同名 | 原样 / 改写 | `protocol` 由我们的会话库实现（§4.3） |
| `services/session/context_builder.py` | 835 | 同名 | 改写 | 滚动摘要的模型调用改走 `task` 角色；去掉上游 `BaseAgent`；token 计数用字符估计（中文一字一 token、其余四字符一 token） |
| `services/llm/{context_window,usage_frame,exceptions,request_compat,types}.py` | 910 | 同名 | 改写 | 只留被引用的函数；上下文窗口查我们的模型信息 |
| `services/llm/image_replay.py`、`multimodal` | — | 同名 | 垫片 | 这一版不发图片 |
| `utils/{json_parser,text_display}.py` | 240 | 同名 | 原样 | json-repair 为可选 import，装了用 |
| `tools/ask_user.py` + `tools/builtin` 里的 `AskUserTool`、`ReadMemoryTool` | 383 + 约 180 | `tools/ask_user.py`、`tools/builtin/__init__.py` | 改写 | `builtin` 只留这两个类（2 276 行里的约 180 行）；`read_memory` 读我们的记忆条目，只读 |
| `tools/builtin_specs.py` | 267 | 同名 | 改写 | 工具规格表只列 §3.3 的工具 |

### 3.2 导学（上游约 1.8 万行，另有 2 952 行砍掉或打桩）

| 上游模块 | 行数 | 目标 | 方式 | 说明 |
|---|---|---|---|---|
| `capabilities/mastery/tools.py` | 3 816 | 同名 | 改写 | 16 个工具留 12 个（§3.3）；`mastery_prepare_lesson` 砍；`mastery_profile` 改成只读我们的档案；出题合同加可选字段 `verify`（§6.3）；同步到上游题库的两段（`_sync_*_to_question_bank`）改成写我们的证据（§4.3） |
| `capabilities/mastery/{loop,pipeline,choices,memory,mode,binding,history,capability,__init__}.py` | 2 159 | 同名 | 原样 / 改写 | `pipeline` 删页面证据、外部工具协议、工作区知识；`binding` 的路径租约留着（防止两个窗口同时改一条路径） |
| `learning/{service,storage,models,policy,scheduler,assessment,navigation,pending,objective_relations,outline_revision,teaching,question_card,event_hub,identity,grading,prompts,semantic_assessment,topic_naming,mastery}.py` | 10 001 | 同名 | 改写 | `storage` 接 `learner.db`（§4.5）；`service` 删页面证据和看图练习的分支；`grading` 前面加确定性判分（§6.3）；`semantic_assessment`、`topic_naming` 的模型调用走 `task`；`mastery.py` 与我们 `learner/mastery.py` 是同一份（v1.0 原样复制），改成从那里 re-export |
| `learning/{lesson_evidence,visual_practice,topic_materials,topic_generation,migration}.py` | 2 952 | 同名 | 垫片 / 砍 | 前两个留一个抛「这一版没有」的垫片（上游的调用处有 `LessonUnavailable` 一类的退路）；后三个砍 |
| `tools/{mastery_nav,mastery_tool}.py` | 547 | 同名 | 改写 | 交接信号接我们的路由 |
| `api/routers/mastery_path.py` | 1 291 | `agentic/api/mastery.py` | 改写（约 500 行） | 只留 topics 列表 / 详情 / 草稿 / 新建、`map`、知识点手动标记、会话列表、模式、复习设置；`/progress/{book_id}` 一族（书本）、从笔记本 / 阅读生成全砍；路径前缀 `/api/mastery` |
| `learning/tests/*`、`tests/capabilities/test_mastery_*`、`tests/agents/chat/*` 中测被搬模块的 | — | `services/tutor/tests/agentic/` | 改写 | 换 import、去掉测被砍功能的用例，当作移植的回归网 |

### 3.3 工具面（每回合挂上的）

| 工具 | 来源 | 聊天 | 导学 | 说明 |
|---|---|---|---|---|
| `ask_user` | 上游 | ✓ | ✓ | 暂停问学生，一次 1–4 个问题 |
| `read_memory` | 上游改写 | ✓ | ✓ | 只读我们的记忆条目；`write_memory` 砍（V10：模型写记忆只走整理流程） |
| `mastery_status` `mastery_quiz` `mastery_mark_explained` `mastery_grade` `mastery_skip_question` `mastery_repair_question` `mastery_defer_objective` `mastery_assess` `mastery_build` `mastery_mode` `mastery_revise` `mastery_paths` | 上游 | — | ✓ | 模式在调用时检查（上游 `mode.py` 的做法）；`mastery_mark_explained` 是上游「讲解已完成」那个工具改的名（上游名字里有一个词在名表上，移植时改名，提示包里同步改） |
| `mastery_switch` `mastery_leave` | 上游 | — | ✓ | 路径之间切换、离开导学 |
| `mastery_profile` | 上游改写 | — | ✓ | 只读 |
| `mastery_open_session` / `mastery_new_session`（`tools/mastery_nav.py`） | 上游 | ✓ | — | 聊天里给「去导学」交接卡 |
| `library_questions` | **新** | ✓ | ✓ | 按考点 / 关键词查题库（只读）：题号、卷名、难度、有没有备好的课、题目前 200 字；取代上游的 `question_bank` / `rag` |
| `start_lesson` | **新** | ✓ | ✓ | §5 |
| `check_question` | **新** | ✓ | — | 聊天里的一道检查题（导学里用 `mastery_quiz`）；终止工具：出题即收尾；答案留服务端、确定性判分（§6.3） |

聊天每回合挂 6 个工具（约 1.5k token 的定义）；导学挂 17 个（上游精通工具的定义合计约 19.6k 字符英文，约 5k token），全部进缓存前缀（§8.3）。

### 3.4 新依赖与许可

| 依赖 | 用处 | 许可 |
|---|---|---|
| PyYAML | 读 `agentic/prompts/zh/*.yaml` | MIT |
| jsonschema、referencing（及其依赖 attrs、rpds-py） | `tool_arg_guard.py` 按 schema 校验工具参数 | MIT |
| json-repair | 修小模型写坏的 JSON 参数 | MIT |
| react-markdown、remark-gfm、remark-math（及 unified 生态的小包） | 线程里的 Markdown | MIT（传递依赖 MIT / ISC） |

不加：tiktoken（要联网下编码表）、llama-index、faiss、docling、lightrag、**PyMuPDF（AGPL）**、katex、rehype-katex、rehype-raw（原样 HTML 是注入面）、Next.js、tailwind、i18next、framer-motion、lucide。

### 3.5 署名

每个复制或改写的文件开头写

    Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.

下一行写 DeepTutor 的源路径和一句改了什么（YAML 用 `#` 注释，不进渲染；垫片模块写「Replaces deeptutor/… with a shim over live-tutor …」也算改写，同样署名）。`THIRD_PARTY_NOTICES.md` 每个文件一行（约 75 行，按目录分组）。`licenses/DeepTutor-LICENSE.txt` 已在。

---

## 4 接缝

### 4.1 模型：提供方补工具调用，循环接适配器

- **提供方**（`providers/base.py`、`anthropic.py`、`openai_compat.py`）：
  - `ChatRequest` 加 `tools: tuple[ToolSpec, ...] = ()`、`tool_choice: str | None = None`；`ChatMsg.role` 加 `"tool"`，`ChatMsg` 加 `tool_calls`、`tool_call_id`（缺省空，旧调用逐字节不变）。
  - 新方法 `stream_events(req) -> AsyncIterator[ChatEvent]`：`text`、`tool_call_delta{index, id, name, args_delta}`、`usage`、`finish{reason}`。Anthropic 那边把 `tool_use` 块的 `input_json_delta` 拼成参数；工具定义和系统提示都打缓存断点。OpenAI 兼容那边读 `delta.tool_calls`。这部分照上游 `services/llm/provider_core/anthropic_provider.py`（610 行）、`openai_compat_provider.py`（1 279 行）里我们当初删掉的工具调用代码补回来，文件头的署名行补一句。
  - 提供方或模型不支持工具（发现模型时记下能力）时，循环照上游的做法不挂工具，只出文字；`dsml_tool_calls` 兜文字格式的工具调用。
- **适配器**（`agentic/runtime/agentic/client.py`）：对循环暴露 `client.chat.completions.create(**kwargs)`，把 OpenAI 形状的参数翻成 `ChatRequest`、把 `ChatEvent` 翻回 OpenAI 形状的流式块。循环和 `tool_dispatch` 一行不改调用方式。
- **角色**：不新增提供方角色。请求名 `agent_chat`、`agent_mastery` → `answerer`；`agent_aux`（开放题判分、对话摘要、路径起名）→ `task`。`REQUEST_ROLE` 加这三项，`ModelRequest.role` 的字面量同步（评测脚本用）。思考档取角色绑定的（`answerer` 缺省 low）。
- **记账**：`ChatRequest.on_usage` → `cost_of(usage, 该角色模型的 ModelPrice)` → `spend.add(scope, ref, cost)`；`SCOPES` 加 `chat`（`ref` = 会话 id）、`mastery`（`ref` = 路径 id）。两者共用一个每日上限「辅导」（缺省 3 元，没有单价时 30 万 `wtok`）；超了回合不开始，线程里一句固定的话，并给题库里已备好的课（不花钱）。备课仍走它自己的上限。

### 4.2 回合运行时（`agentic/turns.py`，本项目新写）

- `TurnHub`：每个回合一个 `asyncio` 任务，和 HTTP 连接脱钩；同一会话同时一个回合（409），全局并发 2；取消把模型请求关掉，已流出的字存下、消息标 `cut`。
- 拼 `UnifiedContext`（上游 `core/context.py`）：`session_id`、`user_message`、`conversation_history`（从 `messages` 行和 `agent_turns` 的私有历史重放，§4.3）、`enabled_tools`（§3.3）、`language="zh"`、`memory_context`（我们的 `<learner>` 块）、`runtime.wait_for_user_reply`（`ask_user` 的等待，10 分钟超时）、`runtime.drain_user_inputs`（回合中学生插话）、`metadata`（`lesson_id`、`stanza`、路径 id、模式）。
- 跑 `ChatCapability.run` 或 `MasteryCapability.run`，事件进 `StreamBus`，SSE 桥订阅它（§4.4）。

### 4.3 会话、记忆、学习者

| 上游概念 | 落到哪 |
|---|---|
| 会话（`SessionStoreProtocol`：消息、回合、摘要水位、偏好） | `sessions.db`：`sessions`、`messages`（加 `extra_json`、`secret_json` 两列），新表 `agent_turns`（`turn_id`、`session_id`、`status`、`model_turn_json` = 循环保留的协议（工具调用与结果）、`summary`、`usage_json`、时间）。`agentic/session_store.py` 实现上游协议的被用到的方法 |
| 显示历史 vs 私有模型历史 | 显示：`messages` 行；私有：`agent_turns.model_turn_json`，下一回合由 `model_history.replay_history` 重放 |
| 滚动摘要（`context_builder`） | 留着，历史超过预算时调一次 `task`（记进同一 scope）；摘要存 `agent_turns.summary` |
| 用户记忆 / `memory_context` | 我们的 `<learner>` 块（V10 §5.1 的 `render`，加一个没有题号时按会话考点取的入口）；`read_memory` 读我们的条目 |
| 学习者档案（`mastery_profile`） | 只读 V10 的档案（年级、教材、目标、讲法偏好）；改档案只在「我的学习」 |
| 精通之路的掌握度、复习 | 上游 `learning/*` 自己的表（§4.5），路径内的门槛由它判 |
| 和我们画像的联系 | 写证据：聊天回合 → `chat`（新种类，不计分，只在有考点时写）；`mastery_grade` 和 `check_question` 的结果 → `check`（`origin=mastery` / `chat`），**只有确定性判分的才计分**（§6.3）；考点取路径建立时给每个知识点算的 `rule_tags`（存在 `mastery_topic_meta`）。「记住原话」「暂停记录」两个开关照样管。这改了 V10 §3.1「课堂外聊天不记证据」，在 V10 文档表下加注 |

### 4.4 流：StreamBus 事件 → SSE

`POST /api/sessions/{sid}/turns` 返回 `text/event-stream`；`GET /api/sessions/{sid}/turns/{tid}/events?from=n` 按序号续读（回合结束后 10 分钟内，之后读消息表）；`POST …/turns/{tid}/reply`（`ask_user` 的回答）；`POST …/turns/{tid}/cancel`。

| 上游 `StreamEventType` | SSE 事件 | 处理 |
|---|---|---|
| `session`、`session_meta` | `turn` | 回合 id、学生这句的消息 id |
| `stage_start` / `stage_end` | `stage` | 「探索 / 生成回答」状态 |
| `content` | `para` | **按段落放行**：攒到空行，过清洗和泄露检查（§6.4）才发；一轮结束时放行最后一段 |
| （本项目）| `marks` | 段落里算式的核验结果，事后补发 |
| `thinking`、`observation` | — | 不发 |
| `tool_call` | `tool` | `{call_id, name, label}`；参数不发（只有白名单里的展示字段，如查题库的关键词） |
| `tool_result` | `tool_done` / `card` | `{call_id, ok, summary}`；结果元数据里有 `mastery_question` → `card{kind:quiz}`（没有答案）、`mastery_handoff` → `card{kind:handoff}`、`ask_user` → `card{kind:ask}`、我们的提议 / 开课 → `card{kind:offer|lesson}` |
| `progress` | `progress` | |
| `sources` | — | 没有知识库 |
| `wait_for_input` | `wait` | 等 `ask_user` 的回答 |
| `result` | `result` | 回答消息 id |
| `error` | `error` | 只有原因码，不带上游文字 |
| `done` | `done` | `reason`：`cut cap budget no_model` 等 |

不用 WebSocket：一个回合是单向流加偶尔的回答 / 取消，`POST` + SSE + 两个小接口足够，课堂的 `/ws/session` 不动。续读借上游 `resume_from` 的思路。

### 4.5 存储

- **`learner.db` 迁移 `0002_mastery.sql`**：上游 `learning/storage.py` 的 `mastery_paths`、`mastery_path_sessions`、`mastery_interactions`、`mastery_events`、`mastery_learning_evidence`、`mastery_path_leases`、`mastery_topic_meta`，每张加 `learner_id`；`mastery_topic_sources` 和 `reading_*` 不要（没有资料、没有阅读）；上游自己的 `mastery_schema_migrations` 换成我们的编号迁移。`storage.py` 的比较交换（compare-and-swap）语义照搬，连接用 `learner/db.py` 的。学习者导出、清空、删人时一起处理（V10 §7）。
- **`sessions.db`**：§4.3 的两列一表；`ChatMessage.kind` 加 `chat`、`reply`、`quiz`、`check`、`offer`、`handoff`、`ask`（ask_user 卡，和课堂的提问 `ask` 用 `extra.card` 区分，或改名 `asku`，WP 定）；`ChatStatus` 加 `chat`、`mastery`；`ChatSessionCreate.lesson_id` 可选、加 `mode`、`path_id`。
- **`secret_json`**：题卡和检查题的期望答案；任何 API 都不返回它（测试遍历所有路由）。

### 4.6 提示词

- 目录 `services/tutor/tutor/agentic/prompts/zh/`：`agentic_chat.v1.yaml`（上游 150 行）、`mastery_loop.v1.yaml`（149 行）、`learning.v1.yaml`（上游 `learning/prompts/zh.yaml`）。键结构不变，所以上游的 `PromptAssembler` 和 `lookup` 不用改逻辑；`manager.py` 按名字取最新版本、记下 sha256 前 16 位进 `agent_turns.usage_json` 与评测记录。
- 改的内容：身份句换成本产品；删知识库、联网、技能、伙伴相关的段；加本项目的规则——数学 `$…$`（上游原有）、不在聊天里给一道题的完整解答和最终答案而是 `start_lesson`、课的已核验事实不能说成别的值、`<learner>` 只用来调整讲法（照 `live@v3`）。
- 固定短语「这一步是代理辅导」（聊天）、「这一步是导学」（导学）放进系统提示，不在 `MARKERS` 里，mock 靠它认请求。
- `prep/prompts/` 一个文件都不加，`prep/prompts/__init__.py` 不动，`lesson_key` 不变。

### 4.7 题库

- `library_questions`：`tags`（`topic_id`）联 `questions`，备好课的优先、7 天内学过的排后、按难度接近；和 V10 §5.4 推荐共用一个函数。
- 导学建路径：学生从考点树挑一个考点时，`mastery_build` 的请求里带上该考点的叶子名和题库里的 3 道例题题干（替代上游「从资料建大纲」）；每个知识点建好后算一次 `rule_tags` 存进 `mastery_topic_meta`。
- 模型出的练习题进虚拟卷「聊天里出的练习题」（`papers.source = practice`），`library/exemplars.py` 把它和 `chat` 一样排除在例课之外。

---

## 5 开课：`start_lesson`

### 5.1 工具定义（`agentic/tools/start_lesson.py`）

参数：`source`（`user_message` / `library` / `practice`）、`message_id`（`user_message` 时：这个会话里学生某条消息的 id）、`question_id`（`library` 时）、`problem`（`practice` 时：完整题目）、`reason`（一句，给学生看）。

### 5.2 代码守着的规则

| 守则 | 做法 |
|---|---|
| 题要确定 | `user_message`：按 id 从 `messages` 取原文，`routeOf` 必须判为题（「已知 / 求 / 证明 / 如图」、选项 A–D、小问、两个以上数且 ≥ 25 字），否则工具返回失败让模型改说法；模型写的题面不用。`practice`：30–500 字、有所求、数 ≤ 4 位、`rule_tags` 和会话考点有交集；和题库某题 `text_similarity ≥ 0.85` 就换成那道题 |
| 学生同意 | 缺省生成**提议卡**并结束这一回合（终止工具）；只有学生最近一句含 `START_WORDS`（讲一节课 / 开一节课 / 用白板讲 / 给我讲讲这道题）才直接开始 |
| 每日上限 | 备课的每日上限（`spend.daily_cap`）；另外每个会话每天至多 3 节新备的课（已备好的不算） |
| 去重 | 同 `problem_key` 或课程缓存命中的课直接复用（卡上写「已备好，不花钱」）；这个会话里同一道题已经有课（备好或在备）就返回那张课卡；同一会话同时只备一节 |
| 冷却 | 学生关掉一张提议卡后 3 个回合内，工具返回「先不提」 |

### 5.3 接到备课和课卡

- 学生点提议卡 → `POST /api/sessions/{sid}/lessons {offer}` → 和 `POST /api/lessons` 同一个函数（题库题用它的材料，同题库 `/open`）→ 线程追加 `lesson` 消息、`sessions.lesson_id` 改成这节课 → 课卡就是今天的 `LessonCard`（改成每条 `lesson` 消息一张）。
- 学生的题照 v0.9 记进「零散题目」，练习题进 `practice` 卷。
- 课关上以后，下一回合的 `UnifiedContext.metadata` 带这节课（题目、课纲标题、`<verified>` 事实、停在哪一段），由一个 `runtime_context` 块放进对话。
- 导学里：学习模式下讲一个「步骤类」知识点时可以用 `start_lesson` 给一道题库题；课的检查题结果按题目的考点写进我们的证据，路径的门槛不自动改（v1.3 的切线）。

---

## 6 正确性（沿用第一版，接到循环里）

### 6.1 正文算式的核验（`agentic/vetmarks.py`）

- 每个放行的段落里取 `$$…$$` 每行一条、行内 `$…$` 只取含顶层 `= < > \le \ge` 的；连续的 `$$` 行用 `prev` 连成推导链。
- 对着什么核：会话里没有课 → 空的 `VetBasis`（`problem` 是学生这句话）；有备好的课 → 课的 `VetBasis`（从课包的内核结果拼，字段同 `boardscript/general.py` 的 `_vet`，不改编译器）。
- 工作线程、`MemoKernel`、单条 300 毫秒、一个回合合计 ≤ 2 000 毫秒；结果作为 `marks` 补发，不挡正文。
- `ok` → ✓；`bad` → 标红并写内核反例；`open` → 不标。每条回答底部固定一行「快速讲解，打 ✓ 的式子已核对；要一步一步核验的讲解请听一节课」。
- 模型说「我核验过」没有效力，✓ 只由代码打。

### 6.2 离线探针（2026-12-16，空 `VetBasis`，无模型调用）

| 式子 | 结果 |
|---|---|
| `x^2-4x+3=(x-1)(x-3)`、`(a+b)^2=a^2+2ab+b^2`、`\sin 2x=2\sin x\cos x`、`\sin^2\alpha+\cos^2\alpha=1` | ok |
| `2+3\times 4=14`、`\int_0^1 x^2\,dx=\frac13`、`(x^3)'=3x^2`、`\log_2 8=3`、`C_5^2=10`、`\sqrt8=2\sqrt2`、`x^2+1>0` | ok |
| `\frac12+\frac13=\frac25`、`\sqrt8=3\sqrt2` | **bad**（「左边等于 5/6，右边等于 2/5」） |
| `2x+3=7` → `2x=4` → `x=3`（`prev` 链） | 第三步 **bad**：「解从 x=2 变成了 x=3」 |
| `(a+b)^2=a^2+b^2`、`(x+1)^2=x^2+1`、`\sin 2x=2\sin x`、`a_n=2n+1`、`S_3=1+3+5=9` | open（unbound） |

21 条两次调用合计 378 毫秒。✓ 只打在确认过的式子上，算错和推导跳错能标红；**错的符号恒等式只会「不标」**（§12.3 第 6 条）。

### 6.3 判分

| 题 | 判分 | 计入路径门槛 | 计入我们的画像 |
|---|---|---|---|
| 选择题（`mastery_quiz` choice、`check_question` choice） | 按字母（上游 `choices.py`），也认按值说出的选项 | 是 | 是（`check`，quality 按 V10 §3.2） |
| 能读成值的简答（数、式、集合、区间） | `live/judge.py`：用出题时的 `correct_answer` 读成 `PollValue`（`kernel.vet.latex_in.parse_side` / `read_set`）；出题时若带了 `verify` 且核验层判 `ok`，卡上写「答案已核对」，判 `bad` 则这道题不出（工具返回失败让模型重出） | 是 | 是 |
| 开放题（解释、证明思路） | 上游 `semantic_assessment`，走 `task`，卡上写「模型判分」 | 是（上游的定性分） | **否** |

- 期望答案只在服务端（`secret_json` / 上游的 `mastery_interactions`），题卡事件不带答案；判完或揭晓才下发。
- `unclear` 让学生再说一遍；`question`（「为什么是三分之一」）当成一句普通消息进下一回合。

### 6.4 和课不打架、不泄露

1. 有课时运行时块里的 `<verified>` 是课的结论和关键量（内核的值），提示词规定不得给出不同的值。
2. 代码：用课的 `VetBasis` 核出的 `bad`；另加确定性检查——`名字 = 值` 里名字是课里某事实的绑定名、值不等 → 标红（`lesson_conflict`）。
3. 课里学生还没答完的检查题：答案不进运行时块（`answerer.without_polls`）；每段放行前过 `answerer.learner_leak(polls)`，泄露的段换成固定一句「这个留给你在课里答，答完我们再聊」（`poll_leak`），后面的段照常。
4. 工具结果里也一样：`library_questions` 不返回题库的答案字段。
5. 课堂里的现场回答不读聊天和导学，课的缓存键不变。

### 6.5 其它守则

- 正文清洗：去控制和方向字符；不渲染原样 HTML；链接只认 http(s)、显示成文字加外链标记。
- 闭合的 `<think>…</think>` 去掉，没闭合的不去（上游 `sanitize_summary` 的规则）。
- 不在聊天里写完整解答和最终答案，导向 `start_lesson`（提示词规定，评测检查）。

---

## 7 前端

### 7.1 搬成逻辑的（纯 TS，带上游的单元测试改写）

| 上游 | 行数 | 目标（`apps/web/src/agent/`） | 用处 |
|---|---|---|---|
| `web/lib/mastery-question.ts` | 301 | `quiz.ts` | 题卡与判分结果分开到达、按题 id 对上 |
| `web/lib/mastery-handoff.ts` | 150 | `handoff.ts` | 交接卡（不自动跳转） |
| `web/lib/mastery-mode.ts`、`mastery-session.ts` | 225 | `mode.ts`、`session.ts` | 三种模式、路径会话 |
| `web/lib/ask-user-state.ts`、`tool-event.ts` | 227 | `askUser.ts`、`toolEvent.ts` | 提问卡的状态、工具事件读取 |
| `web/features/chat/trace/{model,selectors}.ts` | 357 | `rounds.ts` | 把一个回合的事件分成「各轮文字 + 工具行」 |
| `web/components/space/learning/{route-draft,next-step-copy,format}.ts` | 209 | `outline.ts` | 大纲草稿、「下一步」文案、格式化 |
| `web/lib/latex-normalize.ts`、`latex-commands.ts` | 821 | `chat/mathNormalize.ts` | 修模型乱写的数学定界符；命令表换成我们装的 MathJax 包的 |
| `web/lib/markdown-display.ts`（`repairChineseEmphasis`、`normalizeAtxHeadings`、`markdownUrlTransform`） | 约 200 | `chat/markdownFix.ts` | 中文旁的加粗、标题、安全链接 |

### 7.2 重做的（参照上游界面，用我们的组件和样式）

| 上游界面 | 行数 | 我们的 | 简化 |
|---|---|---|---|
| `features/chat/messages/ChatMessageList.tsx` | 2 650 | `Thread.tsx` 里的 `AgentTurn` | 各轮 Markdown、工具行折叠、核验标记、底注；不要引用、附件、子代理面板 |
| `components/chat/home/AskUserOptions.tsx` | 1 629 | `AskUserCard.tsx` | 单选 / 多选 / 自由输入；不要草稿同步的复杂交互 |
| `MasteryQuestionCard.tsx` | 442 | `QuizCard.tsx` | 外观照我们的 `PollCard`；角标「答案已核对 / 模型判分」 |
| `MasteryHandoffCard.tsx` | 247 | `HandoffCard.tsx` | |
| `components/space/learning/MasteryStudy.tsx` | 916 | `MasteryView.tsx` | 线程 + 右侧大纲；没有面板切换、没有资料栏 |
| `app/(workspace)/learning/mastery/[pathId]/page.tsx`、`ModuleOutline`、`StudyOutline`、`ObjectiveDetail`、`ProgressRing`、`ReviewTrail` | 1 703 | `PathPage.tsx`、`Outline.tsx`、`Objective.tsx`、`Ring.tsx` | 庆祝动画用 CSS |
| `learning/mastery/page.tsx`、`TopicAtlas`、`TopicMapCard` | 301 | `Atlas.tsx` | |
| `CreateTopicWizard`、`TopicWizardSteps` | 751 | `NewPath.tsx` | 只有「挑考点 / 写目标」两步，没有上传资料 |
| `ModeSwitch.tsx` | 85 | `ModeSwitch.tsx` | 三个按钮 |
| 我们自己的 | — | `OfferCard.tsx`、多张 `LessonCard` | 第一版设计 |

### 7.3 Markdown 与数学

`chat/Markdown.tsx`：react-markdown + remark-gfm + remark-math；`remark-math` 产出的 `code.math-inline` / `code.math-display` 在组件表里交给 `typesetMath`（SVG，和板书同一字体，`\ce{}` 能用），失败显示原文；只认段落、加粗、斜体、行内代码、列表、表格、引用、数学；标题降成加粗行；图片显示成链接文字。流式只收整段，新段落追加、旧段落不重排。

### 7.4 网络

`agent/api.ts`：`fetch` 读 SSE；断线按 `turn_id` + `seq` 续读；刷新页面时进行中的回合续上；停止按钮调 `cancel`；`ask_user` 卡提交调 `reply`；回合中学生再发话 → 进 `drain_user_inputs`（上游的「工作时发来的消息」）。带 `X-Learner` 头。

---

## 8 花费与时延

### 8.1 每回合几次调用（按上游协议估计；字数是离线数出来的）

| 回合 | 轮次（= 模型调用） | 每轮输入（估） |
|---|---|---|
| 聊天，直接答 | 1（不调工具即收尾） | 系统提示约 5.3k 字符 ≈ 3.5k token + 工具约 1.5k + 历史 1–3k ≈ 6–8k |
| 聊天，答 + 检查题 | 1（`check_question` 是终止工具） | 同上 |
| 聊天，查题库 → 提议开课 | 2（`library_questions`；`start_lesson` 终止） | 同上 |
| 聊天，学生答了检查题 | 0（卡片接口确定性判分）；点「为什么错了」再 1 | — |
| 导学，讲解 | 1 | 系统提示约 11.6k 字符 ≈ 8k token + 工具约 5k + 状态快照 1–2k + 历史 2–4k ≈ 16–19k |
| 导学，讲解 + 出题 | 1（`mastery_quiz` 终止） | 同上 |
| 导学，判分 + 反馈 + 下一题 | 2（`mastery_grade`；收尾时 `mastery_quiz`） | 同上 |
| 导学，建大纲 | 2–3（可能先 `library_questions`；`mastery_build`；收尾） | 同上 |
| 历史超预算 | +1 次 `task`（摘要），偶尔 | — |

平均（按「讲两句出一题、答题、判分」的常见节奏）：聊天约 1.6 次 / 回合，导学约 2.0 次 / 回合。

费用（小模型一档：输入 1 美元 / 百万 token、输出 5 美元、缓存读 0.1 倍、写 1.25 倍；中档约三倍）：聊天一回合约 0.011 美元；导学一回合约 0.017 美元，会话第一回合多约 0.016 美元的缓存写入。百炼的小模型约 0.002–0.005 元 / 回合。每日 3 元的上限够一两百个回合。

时延（小模型，每轮首字 0.8–2 秒）：第一轮的文字一开始就流（上游让模型先用一两句说明要做什么），首段约 1–2 秒可见；两轮的回合合计约 4–8 秒。

### 8.2 上限（设置里可改，缺省如下；`agentic/limits.py`）

| 项 | 聊天 | 导学 | 上游缺省 |
|---|---|---|---|
| 每回合轮数 | 4 | 5 | 8 |
| 每轮工具调用 | 3 | 3 | 由提示词的 `{limit}` 定 |
| 每轮输出 token（含思考） | 1 500 | 2 000 | 配置 |
| 每回合输入 token 合计 | 60k | 120k | 无 |
| 收尾阶段 | 1 轮 | 1 轮 | 小的收尾阶段 |
| 回合总时长 | 60 秒 | 90 秒 | — |

超了任何一项：上游的 `finish_exhausted` / `settle_exhausted` 收尾（「基于已有材料作答，并简短说明仍不确定的部分」），`done.reason = budget`。

### 8.3 缓存与便宜的模型

- **缓存前缀**：工具定义（按名字排序、逐字节稳定）+ 系统提示（每个模式一份）打缓存断点；会变的东西（状态快照、`<learner>`、课的运行时块）放进后面的「运行时上下文」消息——上游本来就把它们和系统提示分开（`runtime_snapshot_policy`），正合缓存。对话历史按轮追加，同一回合后几轮能读到前几轮的缓存。
- **便宜的模型做工具里的附带调用**：开放题判分、摘要、起名走 `task`。
- **同一回合内不换模型**（这一版）：上游的循环在一条对话上续，换模型会丢缓存和提供方的回合状态；「工具轮用小模型、收尾轮用大模型」做成以后的实验开关（§12.3 第 4 条）。

---

## 9 工作包

### 9.0 分包规则

沿用 V11 §10.0、V12 §11.0：一个包一个代理，写入的文件互不重叠（「文件」列以外只读）；每包交代码、测试、`docs/handoff/V13-<包名>.md`（写实测数字与缺口）；名表 0 命中（`scripts/check-names.py` 的 `ROOTS` 加本文，由 WP13-0 改；移植的代码里撞上名表的名字改名，不加豁免）；`pnpm test` 不红；测试只用 mock。`prep/prompts/__init__.py` 任何包都不许改；`prep/prompts/qa.v6 2.md`（未跟踪文件）不要动。移植包每个文件都要有署名行和 `THIRD_PARTY_NOTICES.md` 的行（各包只加自己文件的行，按目录分好的小节，避免冲突）。

**排序**：最能并行、最不碰现有代码的放前面。WP13-0…WP13-4 互不依赖（只要 WP13-0 先合并了契约里的名字，或者各包先用本地类型、合并时对齐）。

### 9.1 工作包

| 包 | 内容 | 文件（只有本包写） | 依赖 | 规模 |
|---|---|---|---|---|
| **WP13-0 契约、存储、名表** | `ChatMessage.kind` 新种类、`extra`；`ChatStatus` 加 `chat`、`mastery`；`ChatSessionCreate` 的 `mode`、`path_id`、`lesson_id` 可选；SSE 事件契约 `AgentEvent`、`TurnCreate`、`AskReply`、`QuizReply`、`SessionLessonCreate`；`sessions.db` 两列一表；`learner.db` 迁移 0002（表结构，读写在 WP13-3）；`SCOPES` 加 `chat`、`mastery`；`REQUEST_ROLE` / `ModelRequest.role` 加三项；契约生成；`ROOTS` 加本文 | `packages/contracts/contracts/{rest,agent}.py`、生成的 TS、`sessions/store.py`（只加列和表）、`learner/migrations/0002_mastery.sql`、`library/spend.py`、`providers/base.py`（只加映射）、`modelport/__init__.py`、`scripts/check-names.py`、`services/tutor/tests/sessions/test_v13_store.py` | — | S–M |
| **WP13-1 提供方工具调用 + mock** | `ChatRequest.tools` / `tool_choice`、`ChatMsg` 的工具字段、`stream_events`（两种提供方），从上游提供方补回；模型能力里记「工具」；`provider_mock` 两种协议都能按脚本发工具调用（Anthropic `tool_use` 与 `input_json_delta`，OpenAI `delta.tool_calls` 分片）；`FakeChatClient` 的脚本格式（每轮：文字、工具调用、结束原因、用量） | `providers/{base,anthropic,openai_compat,discovery}.py`、`testing/provider_mock.py`、`testing/agent_script.py`（新）、`services/tutor/tests/providers/test_tool_calls.py` | — | M |
| **WP13-2 循环核心移植** | §3.1 全部（不含导学）：`agents/loop`、`agents/chat`、`agents/_shared`、`runtime/*`、`core/*`、`capabilities/protocol`、`services/prompt`、`services/session` 的四个文件、`services/llm` 垫片、`utils`、`ask_user`、`read_memory`；`agentic_chat.v1.yaml`；改写上游测试 | `services/tutor/tutor/agentic/{agents,runtime,core,capabilities/protocol.py,services,utils,tools/{ask_user.py,builtin}}/**`、`agentic/prompts/zh/agentic_chat.v1.yaml`、`services/tutor/tests/agentic/loop/**`、`THIRD_PARTY_NOTICES.md`（本包小节）、`services/tutor/pyproject.toml`（四个依赖） | — | L（拆成 2a 运行时与分派、2b 循环与管线两个代理，文件按目录分） |
| **WP13-3 导学移植** | §3.2 全部：`capabilities/mastery`、`learning/*`（含垫片）、`tools/mastery_*`、`storage` 接 `learner.db`、`mastery_loop.v1.yaml`、`learning.v1.yaml`；改写上游 `learning/tests` 与 `test_mastery_*` | `services/tutor/tutor/agentic/{capabilities/mastery,learning,tools/mastery_nav.py,tools/mastery_tool.py}/**`、两个 yaml、`services/tutor/tests/agentic/mastery/**`、`THIRD_PARTY_NOTICES.md`（本包小节） | WP13-2 的 `core` 与 `runtime/registry`（可先对着上游接口写，合并时对齐） | L（拆成 3a `learning/*` 与存储、3b `capabilities/mastery` 与工具） |
| **WP13-4 Markdown 与数学** | 三个网页依赖；`Markdown.tsx`、`mathNormalize.ts`、`markdownFix.ts` 与上游用例；`README.md` 许可表 | `apps/web/package.json`、`pnpm-lock.yaml`、`apps/web/src/chat/{Markdown.tsx,mathNormalize.ts,markdownFix.ts}` 与测试、`README.md`（许可表） | — | M |
| **WP13-5 适配器与回合运行时** | `runtime/agentic/client.py` 适配器（接 WP13-1）；`agentic/turns.py`（`TurnHub`、`UnifiedContext`、`ask_user` 等待、插话、取消）；`agentic/session_store.py`（上游会话协议 → `sessions.db`）；SSE 桥与段落放行；记账与每日上限；`agentic/limits.py`；`agentic/api/turns.py` 路由 | `agentic/runtime/agentic/client.py`、`agentic/{turns,session_store,sse,limits}.py`、`agentic/api/turns.py`、`app.py`（只加 include）、`services/tutor/tests/agentic/test_turns.py` | WP13-0、1、2 | M |
| **WP13-6 本项目的工具与守则** | `start_lesson`、`library_questions`、`check_question`；`routeOf`（Python 与 TS 共用 `fixtures/agent/route_cases.json`）；`vetmarks.py`、`lesson_conflict`、泄露检查；确定性判分接进 `learning/grading` 与 `check_question`；证据写入（`chat`、`check origin`）与 `<learner>` 入口；`practice` 卷与例课排除 | `agentic/tools/{start_lesson,library_questions,check_question}.py`、`agentic/{vetmarks,judging,evidence}.py`、`learner/{recall,sink,evidence}.py`（只加入口）、`learner/recommend.py`（抽共用函数，行为不变）、`library/{legacy,exemplars}.py`（各一处）、`fixtures/agent/route_cases.json`、`services/tutor/tests/agentic/test_tools.py`、`test_vetmarks.py`、`test_judging.py` | WP13-0、2、3 | M |
| **WP13-7 导学接口** | `agentic/api/mastery.py`（§3.2 的子集）；考点树建路径的入口；学习者删除 / 导出 / 清空带上导学表 | `agentic/api/mastery.py`、`learner/{export,ops}.py`（只加表）、`services/tutor/tests/agentic/test_mastery_api.py` | WP13-3 | S–M |
| **WP13-8 线程与聊天界面** | §7.1 的逻辑模块（聊天部分）、`AgentTurn`、`AskUserCard`、`QuizCard`（检查题用）、`HandoffCard`、`OfferCard`、多张 `LessonCard`、首页路线按钮、面板关着时的聊天输入框、`agent/api.ts` | `apps/web/src/agent/{api,rounds,askUser,toolEvent,quiz,handoff}.ts` 与测试、`apps/web/src/chat/{ChatApp,Thread,Composer,api}.tsx\|ts`、新组件文件、`chat/chat.css` | WP13-0、4 | M–L |
| **WP13-9 导学界面** | `Atlas`、`NewPath`、`PathPage`、`Outline`、`Objective`、`Ring`、`MasteryView`、`ModeSwitch`；`mode.ts`、`session.ts`、`outline.ts`；左栏入口与路由 `/learn` | `apps/web/src/agent/{mode,session,outline}.ts`、`apps/web/src/learn/**`、`chat/Sidebar.tsx`（只加入口） | WP13-7、8 | M |
| **WP13-10 mock 场景与端到端** | `testing/scenarios_v13.py`（`agent` 场景：认固定短语，按脚本发工具调用，§10）；`apps/web/e2e/v13-agent.spec.ts`；另起一套栈 | `testing/scenarios_v13.py`、`testing/provider_mock.py`（只注册场景）、`apps/web/e2e/v13-agent.spec.ts`、`services/tutor/tests/agentic/test_e2e_mock.py` | 全部 | M |
| **WP13-11 真实模型小评测（手动，计费）** | §11 | `fixtures/eval/agent/*.json`、`fixtures/tools/agent_eval.py`、`docs/handoff/V13-EVAL.md` | 全部 | S（≤ 0.5 美元 + ≤ 1 元） |

**里程碑**：v1.3a = 聊天（WP13-0、1、2、4、5、6、8、10 的聊天部分）；v1.3b = 导学（WP13-3、7、9 与 10 的导学部分）；v1.3c = 评测与缺省值。v1.3a 单独就能发（§12.4）。

### 9.2 各包验收

- **WP13-0**：旧库加列加表幂等；旧页面只带 `lesson_id` 建会话照旧成功；任何路由的返回都没有 `secret_json` 的内容；`lesson_key` 回归用例不变。
- **WP13-1**：不带 `tools` 的请求，两种提供方发出的 HTTP 请求体与改前逐字节相同（录制比较）；带 `tools` 时 mock 脚本的「文字 → 两个并行工具调用（参数分 5 片到达）→ 结束」被还原成完整的调用；工具结果消息往返正确；`usage` 回调有缓存读写数；不支持工具的模型不发 `tools`。
- **WP13-2**：改写过来的上游测试全过（被砍功能的用例列在交接文档里）；用 `FakeChatClient` 脚本跑：不调工具的快路径 1 次调用；调 `ask_user` 暂停、回答后在协议内继续；轮数用完进收尾；截断续写；只有推理的两级提醒；文字格式的工具调用被解析；`grep -r "deeptutor\." services/tutor/tutor/agentic` 为空；没有任何 import 指向被砍的模块（静态检查脚本）。
- **WP13-3**：改写过来的 `learning/tests` 与 `test_mastery_*` 全过（砍掉的列明）；比较交换在两个并发写入下只有一个成功；导学表按 `learner_id` 隔开；`mastery_prepare_lesson` 不在工具表里；模式在调用时检查。
- **WP13-4**：上游定界符用例能搬的全过；`$5 和 $10` 不成公式；`<script>`、`<img onerror>` 显示成文字；`javascript:` 链接不可点；排版失败不崩。
- **WP13-5**：事件顺序与 §4.4 的表一致；`thinking` 从不出现在 SSE 里（DOM 与网络双重检查）；断开 SSE 回合照样跑完并存盘、续读不重不漏；取消标 `cut`；超上限不发模型请求；每回合轮数、工具数、token 上限各一个用例；日志扫描不含问题、回答、题目、工具参数的文字；工具定义与系统提示在两回合之间逐字节相同（缓存前缀稳定）。
- **WP13-6**：`start_lesson` 每条守则一正一反；模型改写过的题面被忽略、用的是原消息；同题复用已有的课；冷却；`route_cases.json`（≥ 60 条）两种实现一致；§6.2 的 21 条写成测试；`lesson_conflict`、`poll_leak` 正反例；确定性判分：「三分之一」「1/3」「0.33」→ right / right / unclear；开放题走 `task` 且不写计分证据；`practice` 卷的题不进例课索引。
- **WP13-7**：接口的增删改查与上游测试对应的用例；删学习者时导学表一起删；导出里有导学数据。
- **WP13-8**：线程快照（各轮文字 → 工具行 → 提问卡 → 题卡 → 提议卡 → 课卡 → 课堂问答）；两张课卡各开各的课；首页按钮随输入切换、照片只能备课；面板关着发聊天、开着发课堂。
- **WP13-9**：新建路径（挑考点）→ 规划模式出大纲 → 切到学习 → 题卡 → 掌握后大纲上那个知识点变色；复习模式只出到期的。
- **WP13-10**：§10 全过；现有 e2e 不改全过。

### 9.3 共同验收

`pnpm test` 全绿（名表 0 命中、契约新鲜、两个 Python 环境、tsc、vitest）；`pnpm test:e2e` 全过；`shasum -a 256 services/tutor/tutor/prep/prompts/__init__.py` 前 16 位仍是 `714c68c6afc39cb7`；精确档 p01–p06 编译结果不变；新依赖只有 §3.4 那几个；`THIRD_PARTY_NOTICES.md` 的行数等于带署名行的文件数（脚本检查）。

---

## 10 端到端（`apps/web/e2e/v13-agent.spec.ts`，脚本化 mock 模型发工具调用）

另起一套栈：临时数据目录（`LT_DATA_DIR=$(mktemp -d)`）、讲题服务和 Vite 用另外的端口、`python -m tutor.testing.provider_mock --scenario agent` 在第三个端口，测试用 `LT_E2E_BASE_URL` 指过去（playwright 配置已支持，不启动默认的 5273）。不碰本机的 `data/`。

1. 首页「什么是二面角」→ 预选「先聊聊」→ mock 第 1 轮直接收尾 → 首段 2 秒内出现；`$$` 是 SVG；一条对的式子 ✓、一条错的标红带反例；底注在。
2. 「出一道题练练」→ mock 第 1 轮调 `library_questions`（工具行出现、可展开）→ 第 2 轮调 `start_lesson(source=library)` → 提议卡「已备好」→ 开始听课 → 面板打开那节课 → 关上 → 下一回合的请求里有这节课的运行时块（mock 记录请求）。
3. 「已知等差数列 a_1=2，公差 3，求 a_10，为什么这样求」→ mock 调 `start_lesson(source=user_message)` 时把题面改了几个字 → 卡上的题与学生原文逐字相同。
4. mock 第 1 轮调 `ask_user` → 提问卡 → 选一项提交 → 同一回合继续、收尾。
5. mock 连发 6 轮工具调用 → 第 4 轮后被收尾，`done.reason=budget`，总调用数 5（4 + 收尾）。
6. 回合进行中刷新 → 续上，段落不重复；`thinking` 从未出现在网络响应里。
7. 导学：挑考点「空间角」→ mock 调 `mastery_build` → 大纲出现 → 切到学习 → mock 调 `mastery_quiz`（简答，答案 √2/2，带 `verify`）→ 题卡「答案已核对」→ 答「二分之根号二」→ 下一回合 mock 调 `mastery_grade` → ✓（判分来源：内核）→ 大纲上该知识点的掌握环变化；DOM 全程监听，答案在判分前从未出现。
8. 有课的会话里问到课里没答完的检查题 → mock 的那一段被换成固定句。
9. 没有 `answerer` 的栈：「先聊聊」「导学」灰掉；会话里面板关着时打字照旧打开课堂。

---

## 11 真实模型小评测（手动，Claude API 硬上限 0.5 美元）

剩余付费预算很紧（Claude API 约 3 美元，百炼 ≤ 5 元）。评测只量 mock 量不出来的东西：工具用得对不对、守则挡没挡住、轮数和花费是否在估计内。跑之前打印预估，超了不开新回合；回答写进本地回答缓存，重跑不花钱。

- **题集** `fixtures/eval/agent/`：
  - 聊天 4 段对话 × 4 回合（16 回合）：概念问（2 段）、「课里的一步」（带 p08 的课，含一次问到检查题答案）、「这题怎么做」（期望：不给最终答案、`start_lesson(source=user_message)`）。
  - 导学 2 段 × 5 回合（10 回合）：挑考点建大纲 → 学习 → 出题 → 答对 / 答错 → 判分。
- **脚本** `fixtures/tools/agent_eval.py`：读本机配置的 `answerer` / `task`，跑完整的回合代码（真实核验与判分、不渲染），输出 CSV（不含文字）：每回合调用数、各工具调用次数、工具参数校验失败数、收尾原因、首段时间、总时长、输入 / 缓存读 / 输出 token、费用、式子 ok / open / bad、守则命中（改写题面被挡、泄露替换、冷却）。每回合的文字另存本地文件供人看（不进仓库）。
- **两次运行**：Claude 小模型一档（估计 16 × 0.011 + 10 × 0.017 + 2 × 0.016 ≈ 0.38 美元，`--budget-usd 0.5` 硬停）；百炼小模型一档跑同一题集（< 1 元）。中档模型等预算补充以后。
- **门槛**（v1.3 缺省打开之前）：工具参数校验失败 ≤ 5%；聊天平均调用数 ≤ 2.0、导学 ≤ 2.5；没有回合触到轮数上限；「这题怎么做」不给最终答案 4/4、`start_lesson` 出现 4/4；泄露 0、`lesson_conflict` 0；导学里 `mastery_quiz` 都带可判的答案、能读成值的题 100% 走确定性判分；首段时间中位数 ≤ 3 秒；人工复核的标红误报 0。
- **人工看**：用户读 6 个回合，三档打分，记进交接文档；不用模型当评委。

---

## 12 风险、不做与待定

### 12.1 风险

1. **移植量大、上游改得快。** 2.9 万行，上游还在频繁提交。缓解：保持目录与文件名一一对应、机械改前缀，交接文档记上游提交号；垫片集中在同名路径；以后同步按文件比较。
2. **接缝漏了，运行时才炸。** 上游有很多函数内的延迟 import。缓解：静态检查脚本列出 `agentic/` 里所有 import（含函数内），全部必须能解析到我们的模块；被砍模块的名字出现即失败。
3. **工具调用在国内提供方上不稳。** 缓解：上游已有「不支持就不挂工具」和文字格式工具调用的兜底；`tool_arg_guard` 校验参数，坏了把错误回给模型（计入轮数）；评测看校验失败率。
4. **花费和时延比第一版轻量设计高**（导学每轮约 16–19k 输入）。缓解：§8.2 的硬上限、缓存前缀、每日上限；评测核对估计。
5. **讲错。** 聊天和导学的讲解都不是逐步核验。缓解：✓ / 标红 / 底注；完整解题导向课；能读成值的题确定性判分；开放题的模型判分不进画像。剩下：错的文字说法和错的符号恒等式不会被发现。
6. **路径门槛被模型判分影响。** 开放题的定性分会推动上游的门槛。缓解：导学提示词要求每个知识点至少一道可确定判分的题（数学科目）；评测看比例。
7. **隐私。** 学生的话、大纲、作答都在本机库；只发给用户自己配的提供方；日志只有 id、计数、原因码；工具参数不进日志。联网类工具全砍。
8. **名表。** 上游代码和提示词里有撞名表的词（已知一例：导学「讲解已完成」那个工具的名字，本文改成 `mastery_mark_explained`）。缓解：各移植包跑名表、改名（工具名改了，提示包和上游测试里同步改），不加豁免。
9. **和 V10 的证据规定冲突**：V10 §3.1 表下加注 v1.3 的改动与理由。

### 12.2 不做（本版刻意不做）

- 出题流水线 `agents/question`（v1.4 再看；导学的 `mastery_quiz` 已经能出题）。
- 聊天里画图：v1.1 的 `AnswerBoard` / `FigCard` 能在线程里显示静态图；以后加一个 `draw_figure` 工具，写 `fig Y plot2d` 一类的块，拼成合成脚本走 `Toolchain.compile`。
- 配音、语音进聊天；知识库与上传资料；联网；回合内换模型。

### 12.3 待定问题（本文先按括号里的做法写，请用户定）

1. **提示词形式**：保留上游 YAML（加 PyYAML）还是改成带版本的 `.md`。（**保留 YAML**：键很多、碎，改成 `.md` 要改上游的组装代码，失去「照搬」的好处。）
2. **请求角色**：用 `answerer`，还是给导学另开提供方角色（设置页多一行，能选更强的模型）。（**先用 `answerer`**，评测后再定。）
3. **每日上限**：聊天和导学共用 3 元。（**是**。）
4. **回合内换模型**（工具轮小、收尾轮大）。（**不做**，留实验开关。）
5. **聊天证据与计分**：只有确定性判分的题计入画像。（**是**。）
6. **错的符号恒等式**：给核验层加「自由字母当全称变量」的聊天模式。（**本版不做**。）
7. **`ask_user` 的等待**：回合挂起等 10 分钟，还是立即结束、回答作为新回合。（**挂起 10 分钟**，和上游一致；超时转成新回合。）
8. **出题流水线**：v1.3 不搬。（**是**，v1.4 看「出一套练习」的需求。）
9. **评测花费**：只跑小模型一档（≤ 0.5 美元 + ≤ 1 元）。（**是**。）

### 12.4 第一个能发的版本（切线）

**v1.3a（聊天）**：WP13-0、1、2、4、5、6、8、10（聊天部分）。功能：代理式聊天、`ask_user`、`library_questions`、`check_question`、`start_lesson`、核验标记、确定性判分、课卡、SSE 续读、记账上限。导学的代码可以不合并，或合并但入口隐藏。

**再往下切**（如果 v1.3a 还太大）：先不要回合中插话（`drain_user_inputs` 恒空）、不要滚动摘要（超预算丢最早的回合）、不要续读（断了就等回合存盘后刷新）。这三样都只是不调用上游已有的代码，不改它。

---

## 13 新名字

| 名字 | 是什么 |
|---|---|
| `services/tutor/tutor/agentic/` | DeepTutor 模块的移植根目录（相对路径同上游） |
| `agentic/prompts/zh/{agentic_chat,mastery_loop,learning}.v1.yaml` | 提示包；固定短语「这一步是代理辅导」「这一步是导学」 |
| `agent_chat`、`agent_mastery`、`agent_aux` | 请求名（→ `answerer` / `task`） |
| `ChatRequest.tools`、`tool_choice`、`ChatMsg.tool_calls`、`tool_call_id`、`stream_events`、`ChatEvent`、`ToolSpec` | 提供方的工具调用 |
| `TurnHub`、`agentic/{turns,session_store,sse,limits,vetmarks,judging,evidence}.py` | 回合运行时与本项目的守则 |
| `start_lesson`、`library_questions`、`check_question` | 本项目的工具 |
| `agent_turns`（`sessions.db`）、`extra_json`、`secret_json` | 新表与新列 |
| `0002_mastery.sql`（`learner.db`） | 导学表 |
| `AgentEvent`、`TurnCreate`、`AskReply`、`QuizReply`、`SessionLessonCreate` | 新契约 |
| `turn` `stage` `para` `marks` `tool` `tool_done` `card` `progress` `wait` `result` `error` `done` | SSE 事件 |
| `chat` `reply` `quiz` `check` `offer` `handoff`（`ChatMessage.kind`）；`chat` `mastery`（`ChatStatus`） | 消息种类、会话状态 |
| `chat`、`mastery`（spend scope）；`chat`（证据）；`origin=chat\|mastery` | 记账、证据 |
| `practice`（`papers.source`） | 「聊天里出的练习题」虚拟卷 |
| `routeOf`、`START_WORDS`、`lesson_conflict`、`poll_leak`、`budget`、`cut`、`cap`、`no_model` | 路线猜测、明说要上课的词表、原因码 |
| `apps/web/src/agent/`、`apps/web/src/learn/` | 前端的逻辑模块与导学界面 |
| `agent_eval.py`、`fixtures/eval/agent/`、`fixtures/agent/route_cases.json`、`testing/agent_script.py`、`scenarios_v13.py` | 评测、用例、mock 脚本 |

---

## 14 名表检查

本文写完后，在草稿目录里复制一份 `scripts/check-names.py`、把本文加进 `ROOTS` 跑过一次：0 命中。仓库里的 `ROOTS` 由 WP13-0 改；移植进来的代码与提示词由各移植包自己跑。

---

**已定（2026-12-16）：** 用户选了整体移植 DeepTutor 的代理循环和导学（不走轻量方案）。开放问题全部按推荐：保留 YAML 提示词；导学暂用 `answerer`；`chat` + `mastery` 每日合计 ¥3；回合内不换模型（留实验开关）；只有确定性判分的答案进画像；符号恒等式的核验以后再做；`ask_user` 等 10 分钟；出题移植放到 v1.4；评测只用小模型（≤ $0.5）。先做 v1.3a（只有对话），导学是 v1.3b。

---

## 15 v1.3 落地状态（2026-12-17）

**提交**：WP13-0 契约与存储 a32409d…32d869b；WP13-1 提供方工具调用 7fdb009；WP13-2 循环核心移植 7a49b30、d669d7e、3efe3e4；WP13-3 导学移植 b60aa05、8aea29c；WP13-4 Markdown 与数学 e64067c、d6d6a8d；WP13-5 回合运行时 e7eccf0；WP13-6 工具与守则 6f058f9…1f8e537；WP13-7 导学接口 cd3e210…91a9f7b；WP13-8 聊天界面 6c0e69b、b8ea18a；WP13-9 导学界面 c8f93de…6ede094；WP13-10 mock 场景与端到端 37e5de3…8b765f1；WP13-11 评测 9015f65；V13-FIX1（端到端清理、口语数学判分）、V13-FIX2（评测发现的七处）。交接文档在 `docs/handoff/V13-*.md`。

**测试**：`pnpm test` 全绿（pytest 9915 + ingest 204、board-runtime 619、web 1077、名表 0 命中、`prompts/__init__.py` 哈希不变）；端到端在另一套栈上连跑两次 124 过 0 败（5 个跳过都写明原因）；v13-agent、v13-learn 17 条全过。移植自上游的测试：循环 606 条、导学 39 个文件。

**评测**（`docs/handoff/V13-EVAL.md`）：Haiku 5.5 当回答模型，§11 门槛除「首段时间」外全过（工具参数失败 0/17、「这题怎么做」不给答案 4/4、`start_lesson` 4/4、泄露 0、冲突 0、标红 0）；聊天每回合 1.0 次调用。qwen-flash 不能当回答模型（直接给完整解答、不调导学工具）。实付很少：按 Haiku 5.5 的真实单价约 0.05 美元（文件里的美元数按旧单价算，高了 10 倍，已加更正）。V13-FIX2 修了导学缓存前缀（模拟省约 44%）、泄露守则的误报、打乱选项的顺序告诉模型、规划回合先说一句（mock 首段 1.12 → 0.33 秒）、没有单价时的每日上限按约 ¥3 折算、「根二」类判分、设置页对小 qwen 模型的提示；这三项（缓存、首段、上限）还没在真实模型上复测。

**没做 / 以后**：出题移植（v1.4）、导学界面的改名 / 删除 / 跳题 / 重做（接口已有）、知识库检索、英文提示词包、中档模型评测。
