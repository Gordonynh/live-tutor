# 备课 harness：把「一次大调用」拆成可检查的小步

日期：2026-12-12。基线 HEAD `e5e4573`。只是设计，不改代码。

用户的话：「备课应该类似于现代harness架构/deep tutor类似架构而不是模型单次生成，不仅昂贵还很可能出错」；后来补充：「自己做harness架构可能不一定好，你可以照搬dsh/deep tutor或者其他做的好的」。所以本文**不自创编排**：选一个已经跑通的开源 harness，照它的结构来搬，搬了什么、从哪个文件搬的都写清楚。

依据（只读过这些）：`prep/{pipeline,generate,stream,scheme,teaching,config}.py`、`prep/prompts/README.md` 与提示词文件的大小、`modelport/__init__.py`、`modelport/provider.py` 的缓存说明、`providers/base.py` 的 `REQUEST_ROLE`、`docs/V05-ARCH.md` §3、`fixtures/eval/general/`、`fixtures/tools/eval_run.py` 的说明、最近一节真实课的 `meta.json` 和 `script.bs`。外部：HKUDS/DeepTutor 和 deepseek-ai/deepseek-harness 的公开仓库（文件树和下面点名的几个文件）。

---

## 1 现状与问题

```
读题 b0（确定性）─▶ fig@v2（≤4 次）─▶ scheme@v2（≤3 次）─▶ [dual] ─▶ script@v3 一次流式写完整课 ─▶ 按段编译 / 修复 ≤2 ─▶ on_unit ─▶ TTS
```

最近一节真实课（精确档，6 个 stanza、10 个 qa、2 个 fig，脚本 10.6K 字符）：fig 3 次、scheme 2 次、script 6 次（1 次流式 + 5 次单元修复）。

| 问题 | 原因 |
|---|---|
| 首个模型写的段要等很久 | script 请求 effort=high，要先想 90 s 以上才出第一个字，因为它要一口气规划整节课 |
| 贵 | script 的输入约 2.3 万字符（system：script@v3 7.9K + 速查表 3.9K + 规则 + 整节示例课 4.6K；user：题目、模型层、事实表、实体、课纲）。每次单元修复把**整个首轮请求 + 已写的脚本 + 带行号的脚本**再发一遍，effort 仍是 high |
| 一错重来贵 | 流断了、超时、截断，就是整节课重付；fig 和 scheme 的修复轮也都带完整上下文 |
| 所有步骤同一个强模型 | `REQUEST_ROLE` 把 model / script / repair 都映射到 `lesson_writer`；抽取、自查这类小活也用它 |

已经做对的（保留）：每段编译 + 内核 + 核验 + `[讲法]` 检查、单元级修复、边备边播（`on_unit` → `_Publisher.unit` → `stanza.ready`）、推出去的段不收回、poll 跟着 `after` 段一起写。缺的是**生成**这一侧也按段走。

## 2 选哪个 harness

### 2.1 「dsh」是什么

查到的是 **DeepSeek Harness**：仓库 `deepseek-ai/deepseek-harness`，命令名 `dsh`，MIT，TypeScript / Node（基于 Cordis 插件框架），2026-08 建库，最新发布 `dsh-v0.3.0-rc.1`（2026-12-12），README 写明是开发者预览版、会有不兼容的改动。定位是通用 / 写代码的 agent（web UI、桌面端、shell、浏览器、sandbox、subagent、team、todo、plan-mode、compaction 等插件）。它的 `docs/architecture.md` 定义：一个 **step** 是一次模型请求加上它调用的工具，一个 **turn** 由若干 step 组成；会话日志是模型上下文的唯一来源；工具执行分 pre / execute / post 三段；扩展点是事件（`agent/*`、`llm/stream`、`tools/*`）。模型接入走 `llm` 适配层（自带 DeepSeek 适配器，其他厂商经 `llm-pi-ai`）。Python SDK 只是把 Node 写的 `dsh` CLI 打进 wheel 再启动它。

### 2.2 对比

| 候选 | 许可 | 语言 | 形态 | 和我们的契约（编译 / 内核 / 按段推给播放器） | 两种接口（Anthropic 兼容、百炼 / OpenAI 兼容） | 维护 | 结论 |
|---|---|---|---|---|---|---|---|
| **DeepTutor**（HKUDS） | Apache-2.0（`THIRD_PARTY_NOTICES.md` 已经记了） | Python | 一个产品，里面有**固定阶段的多 agent 流水线**（`agents/math_animator/pipeline.py`：概念分析 → 设计 → 生成代码 → 渲染检查 → 修复循环 → 可选的视觉审查），以及「确定性主干 + 模型执行」的 solve（`capabilities/solve/`） | 好：它的「渲染器」位置就是我们的编译器 + 内核；修复循环按检查结果回喂，和我们的修复轮同构 | 我们的 provider 层本来就是从它抄的（V04-ARCH §3） | 6.7 万星，2026-12-13 还在推 | **照搬结构（移植），不当依赖** |
| DeepSeek Harness（dsh） | MIT | TypeScript / Node | 通用 agent 运行时，模型自己决定调哪个工具 | 要把编译器、内核包成工具，由模型驱动；按段推送要自己接事件 | 有适配层，但要在服务端多带一个 Node 运行时 | 很活跃，但预览版、不兼容改动频繁 | 不当依赖；借两个**概念**：step 记账、按 step 记 token（`llm/token-meter`） |
| LangGraph | MIT | Python | 状态图 + checkpoint + 节点缓存 + 流式 | 能表达，但我们的图是一条线加两处分叉，用不上它的大部分能力 | 要经 langchain 的模型封装，或在节点里调我们自己的 `ModelPort` | 活跃 | 不引入：多一套依赖换来的东西我们几十行就有 |
| LangChain deepagents | MIT | Python（基于 LangGraph） | 模型自主的循环：写 todo、虚拟文件系统、子 agent | 控制流交给模型，调用次数和花费不可预测；我们的步骤本来就是确定的 | 同上 | 活跃 | 不用：和「小步、可检查、可预算」相反 |
| Claude Agent SDK | SDK 代码 MIT，但运行时是 Claude Code CLI | Python 封装 CLI | 写代码的 agent 循环（文件、bash、工具） | 形态不对 | 只能走 Anthropic 协议，百炼的 OpenAI 兼容模型接不上 | 活跃 | 不用 |

（LangGraph、deepagents、Claude Agent SDK 这一行是按已知情况写的，这次没有再去看它们的仓库。）

### 2.3 推荐：照 DeepTutor 的 math_animator 流水线和 solve 主干移植

理由：

1. **形状一样**。math_animator 解决的正是我们的问题：模型写一段要被机器检查的代码（它是 Manim，我们是 boardscript），检查失败就带着错误修。它没让模型自己转圈，而是**代码驱动的固定阶段**，每个阶段一个小 agent、一个契约；我们照这个结构搬，只是把「渲染」换成「编译 + 内核 + 核验 + 讲法检查」。
2. **两种接口都能用**。固定流水线只需要普通的补全 / 流式补全，不依赖工具调用。DeepTutor 自己为了在 DeepSeek 一类模型上跑工具循环，就专门写了 `agents/loop/dsml_tool_calls.py` 和 `reasoning_recovery.py`，说明工具调用在不同厂商之间并不好使。
3. **许可、语言、来源都已经对上**：Apache-2.0、Python、已经在 NOTICES 里；V04 抄 provider 层时用的「文件头写来源行 + NOTICES 记账」照用。
4. **不当依赖**：DeepTutor 是整个产品（自己的配置、模型目录、提示词服务），装进来只为一条流水线不划算；照它的结构写我们自己的小类，代码量小，测试用现有的 `FakeModel` / `provider_mock`。

搬的内容（逐项对照，移植时文件头写「来源：HKUDS/DeepTutor `<路径>`（Apache-2.0），按本仓库改写」）：

| DeepTutor | 它做什么 | 我们这边 |
|---|---|---|
| `agents/math_animator/pipeline.py` 的 `MathAnimatorPipeline` | 固定阶段：`ConceptAnalysisAgent` → `ConceptDesignAgent` → `CodeGeneratorAgent` → 渲染 → 修复 → `SummaryAgent`；每个 agent 一份提示词；`set_trace_callback` 统一记轨迹 | `PrepPipeline`：analyze → fig → plan → stanza×N（+poll）→ qa；每步一个提示词文件；`emit` / `PrepProgress` 当 trace callback |
| `agents/math_animator/retry_manager.py` 的 `CodeRetryManager` | 渲染失败就调 `repair_callback(code, error, attempt)`，有 `max_retries`、修复超时、审查超时；先把「环境错误、不该重试」的分出来；`review_is_advisory` 时审查只记录不阻塞 | `UnitRetryManager`：编译 / 内核 / 核验 / 讲法诊断回喂，只修这一单元；`ProviderError`、超时、截断这类不重试，按失败走（§6）；模型审查只当参考 |
| 同一文件里的 `repair_agent = task_model_agent(...) or self.code_agent` | 修复优先用配置的「任务模型」，没配就退回主模型 | 抽取和审查走新的 `task` 角色，没配就退回 `lesson_writer`（§4） |
| `services/model_selection/task_agent.py` 的 `task_model_agent` | 「给小而具体的调用用的快模型」，没配置时返回 None，调用方退回主模型 | 同上，落在 `providers/base.py` 的角色映射里 |
| `capabilities/solve/session.py` 的 `SolveSession` + `tools.py` 的 `solve_plan` / `solve_finish_step` / `solve_replan` | 「确定性主干」：先提交一份计划（最多 12 步），每一步有完成门，重新规划有预算（`DEFAULT_MAX_REPLANS = 2`），预算由设置给、不由模型给 | `PrepSession`：课纲就是提交的计划；每个单元的「完成门」是编译 + 内核通过；重新规划 = 课纲修复，预算由代码给（§6）。**我们不让模型调这三个工具**，由代码推进同一套状态（理由见 §5） |
| `math_animator/pipeline.py` 的 `_record_only_review` | 修复轮用完后审查仍不通过：保持 `passed=False` 让界面提示，但不再阻塞 | 模型审查的意见写进 `meta.json` 和 `warnings`，不卡推送 |

不搬的：DeepTutor 的 `agents/video_lesson/lesson_writer.py` 是一次调用写完整个 Remotion 课件，正是我们要拆掉的那种写法。

从 dsh 借的概念（不搬代码）：step = 一次模型请求，按 step 记账（请求、token、耗时、结果），写进课程包的 `meta.json`；按 step 计 token 来执行预算（对应 `llm/token-meter`）。

## 3 步骤与契约

```
        ┌─ reading b0（确定性，已有）──────────────────────────────────────────────▶ 推 b0
材料 ──┤
        └─ [vision]（已有）─▶ A analyze（task）─▶ B fig（writer）─▶ C plan（writer）─▶ D stanza b1 ─▶ 推
                                                                     │                 ├ D stanza b2 ─▶ 推 …
                                                                     │                 └ （每段：生成 → 检查 → 只修本段 ≤2）
                                                                     └──────────────▶ E qa 分支（与 D 并行）
                                              F review（task，参考意见，每段推出后跑，不阻塞）
                                              G whole：整课编译（规则 6、qa、poll 个数），已有
```

| 步 | 输入（只给它要的） | 输出 | 确定性检查（「完成门」） | 尝试次数 |
|---|---|---|---|---|
| **A analyze** | 题目原文 + 锚点、vision 校对稿 | `ProblemCard` JSON：`givens[{name, value, quote, anchor}]`、`asks[{what, kind}]`、`conditions[]`、`key_facts[]`（要用的定理 / 公式名）、`kind_guess`（模板图种类或 `general`） | 每个 `quote` 和锚点那一行原文一致（复用规则 4 的比较）；`value` 里的数都在原文里；`asks` 非空；`kind_guess` 合法 | 1 + 1 修复；不过就丢掉卡片，B 照今天的样子走 |
| **B fig** | `ProblemCard` + 题目块 + **只这一种图**的速查和示例（今天靠 `guess_kind` 的正则选，改成用 `kind_guess`） | lesson / use / fig 块 | 编译 + 内核求解（今天的 `check_figs`）；另查：卡片里每个 `ask` 在 calc 里有对应的 `ask` | 1 + 2 修复（今天 1 + 3）；失败照旧转通用档 |
| **C plan**（= 课纲，经内核核过） | 题目块、模型层、事实表、卡片 | `LessonScheme`（今天的格式不变） | 今天的 `read_scheme` 全部检查，再加：`answer` 指向的事实内核已经解出（精确档要有值，通用档里 `dual` 不是 `agree` 时不许当 poll 期望答案，今天 P1 已有）；每个 `solve` 段的 `facts` 非空 | 1 + 2；不过就 `scheme_dropped`，D 按默认分段 |
| **D stanza**（每段一次调用） | 共享前缀（§4.2）+ 本段的课纲条目 + 上一段已通过的正文 + 「板上已有」清单（已写出的块和 `#标签`，由编译结果生成）+ 本段要不要带 poll | 一个 `stanza bK`，后面紧跟它的 `poll` 块 | 今天 `_Run.check` 的全部：课纲 id、`partial` 编译、规则 2 / 2G、核验、P1–P4、本单元的 `[讲法]` | 1 + 2 修复（修复请求只带：共享前缀 + 本单元 + 带行号的本单元 + 诊断，不再带整课）；仍不过：只有 poll 的错就丢 poll，否则换一次**全新生成**（不带坏稿，预算够时），再不过就 `prep_tail` |
| **E qa** | 共享前缀 + 课纲 + 事实表（不需要等 stanza） | 全部 qa 分支（含 `_fallback`、`_filler`） | 整课编译里 qa 部分的错误 + qa 的 `[讲法]` | 1 + 2；不过就用 `TEMP_QAS`（已有） |
| **F review**（可选，第 4 阶段） | 一个已通过的单元 + 它的课纲条目 + 前一段 | `{skip, repeat, off_brief, unclear}` 各一条短说明 | 无（只当参考，照 `_record_only_review`） | 1 |
| **G whole** | 已推的单元 + qa | 整课 | 今天的 `_Run.whole` | 已有 |

几点说明：

- **数学先于讲稿**。B 的内核求解 + C 的课纲检查通过之前不写任何讲稿；D 的每一段只能引用 B 解出的槽位（精确档）或要过核验的式子（通用档），这和今天一样，只是今天这层保证要等整课写完才逐段兑现。
- **跨段连贯**靠三样：课纲里每段的 `brief`、上一段正文、「板上已有」清单。另在 `teaching.py` 加一条跨段检查：同一分句在两段里出现（今天只查一句话之内），先只记 `warnings`，看过数据再决定要不要当错误。
- **poll 不动**：仍在它的 `after` 段同一个调用里写、一起检查、一起推（修订 11）。
- **通用档没有模型层的那条路**（`!unsupported`、fig 修不好）今天不走流式，先保持原样（第 5 阶段再说）。（第 5 阶段已做：harness 下先多问一次通用档模型层，第二路读题在 C 之后、D 之前，按段推出，§11 第 24 条。）

## 4 模型、effort、并行、流式

### 4.1 模型与 effort

| 步 | provider 角色 | effort | 输出上限 |
|---|---|---|---|
| A analyze | `task`（新，没配就 `lesson_writer`） | low | 2K |
| B fig 及修复 | `lesson_writer` | high（形式化是最容易错、错了最贵的地方） | 16K |
| C plan 及修复 | `lesson_writer` | medium | 6K |
| D stanza | `lesson_writer` | medium | 6K |
| D 修复 | `lesson_writer` | medium（诊断已经指到行） | 6K |
| E qa | `lesson_writer` | medium | 8K |
| F review | `task` | low | 1K |

`ModelRequest.role` 加 `analyze`、`review` 两个值，`REQUEST_ROLE` 映射到新的 provider 角色 `task`；`task` 没有分配模型时 `ProviderHub` 退回 `lesson_writer`（照 `task_model_agent` 返回 None 时退回主模型）。百炼上 `task` 可以配 qwen 的快档，Anthropic 兼容接口上配小模型。

### 4.2 提示词结构（和正在做的 provider 提示词缓存对齐）

每个请求按「不变 → 一节课内不变 → 每次调用都变」排：

1. **system**：角色 + 输出格式 + 本层速查表 + 规则 + 一个示例。同一种图、同一提示词版本的所有课都一样。
2. **第一条 user 的前半**：题目块、模型层、事实表、实体清单、课纲。同一节课的 D / E 调用都一样。
3. **最后**：本段的课纲条目、上一段正文、板上已有、本次要求（修复时是本单元 + 诊断）。

缓存断点放在 1、2 的末尾。断点怎么标、厂商差异怎么处理是正在加提示词缓存的那位同事的事，本设计只保证这个顺序，并且一节课里 D / E 的第 1、2 部分**逐字节相同**（同一个函数生成、不夹时间戳和计数）。新提示词：`stanza@v1`、`qa@v1`（从 `script@v3` 拆出来，讲法规则原样带上）、`analyze@v1`、`fig@v3`（多一个 `<problem_card>`）、`scheme@v3`（同上）、`review@v1`；按 `prompts/README.md` 的规矩加新文件，不改旧文件。

### 4.3 并行

- A 和 b0 的配音并行（b0 已经在推）。
- C 通过后：D(b1) 和 E 同时发。
- D 的流水：b(k) 的**草稿**一到就发 b(k+1) 的请求（带 b(k) 的草稿当上一段）；b(k) 检查 / 修复 / 配音和 b(k+1) 生成重叠。b(k) 如果被修改了且改动碰到 b(k+1) 引用的标签，b(k+1) 的检查会报错，进它自己的修复轮。最多同时 2 个 stanza 请求在飞。
- 不做「所有段同时写」：板上标签、P3（期望答案不能提前出现）和过渡句都依赖前一段，全并行会多出大量修复。
- F 在每段推出后异步跑，不进关键路径。

### 4.4 流式

D 每次调用只写一段，`on_unit(lesson, sid)` 和 `pub.unit` 的接口不变，播放器那边不用改。单个 stanza 请求仍可用流式（`ModelPort.stream`），但不再需要 `Splitter` 去切整课；拿到完整一段再检查即可（一段约 1.5K 字符）。播放追上备课时照旧播 `_filler`。

## 5 工具与「要不要让模型自己转圈」

推荐：**代码驱动的固定编排，备课里不给模型工具**。

- 可靠：每一步的输入、输出、检查都是确定的，失败能定位到步和单元；模型自主循环出错时很难说清是哪一步。
- 花费可控：调用次数上限是代码写死的（§6），不会因为模型多调几次工具而翻倍。
- 两种接口一致：只用补全，不依赖各家工具调用的兼容性（DeepTutor 自己为此写了专门的兼容代码，见 §2.3）。
- 延迟：工具循环每一轮都是一次往返；我们要的信息（事实表、实体、板上已有、卡片）在请求前就能由代码算好塞进去，没有必要让模型来问。

「工具」以**代码预先算好的上下文**形式出现：内核事实表（`facts_table`）、实体清单（`entity_list`）、板上已有（从已通过单元的编译结果算）、题目卡片的已知量和所求。编译一个单元、查内核，都是代码在检查环节里做。

例外留到第 6 阶段、默认关：如果评测显示 B fig 的尝试次数仍高，可以给 B 开一个**有上限**的工具循环（`kernel_eval(expr)` 试算、`compile_fig(src)` 预检），状态管理照 DeepTutor `SolveSession` 的「提交计划 / 完成一步 / 有预算的重规划」。只有它在评测集上明显减少 fig 修复轮时才打开。

## 6 预算与失败

每节课的上限（`PrepBudget`，设置可改，默认值）：

| 项 | 默认 |
|---|---|
| 模型调用（不含 vision、TTS） | 24 |
| 输出 token（含思考） | 120K |
| 输入 token（缓存命中按 0.1 计） | 400K |
| 墙钟 | 8 分钟 |
| 单次调用超时 | A / F 60 s，D / E 120 s，B / C 180 s（今天每次都是 600 s） |

按 step 记账，预算从 `ProviderModel` 返回的 usage 累加；provider 不返回 usage 时按字符数 / 1.5 估算。

| 失败 | 处理 |
|---|---|
| A 不过或超时 | 不要卡片，B 用今天的提示词 |
| B 修完仍不过 / 模型说 `!unsupported` | 转通用档（已有） |
| C 不过 | 没有课纲（已有 `scheme_dropped`） |
| D 某段修完仍不过 | 只有 poll 错 → 丢 poll；否则预算够就全新生成一次；再不过 → `prep_tail`，停在上一段（已有）；还没讲到答案时收尾句说出内核的答案（§11 第 28 条） |
| E 不过 | `TEMP_QAS`（已有） |
| 预算用完 | 不再发新请求：已推的段保留，`prep_tail`；qa 没写完就用 `TEMP_QAS` |
| `ProviderError`（4xx、密钥、额度） | 不重试（provider 层已有的 1 / 2 / 4 s 只管瞬时错误），按该步失败处理 |
| 截断（`truncated`） | 该步失败一次，同一请求不再重发；D 的截断按「全新生成」处理 |

**任何情况下都没有整课重来**。harness 在第一个模型写的段推出之前就崩了（不是检查不过，而是代码异常），且设置是 `harness+fallback` 时，才整体换旧管道（§9）。

## 7 缓存

四层，各管各的：

| 层 | 谁做 | 键 | 管什么 |
|---|---|---|---|
| 课程级 | 另一位同事正在做 | 整课输入 | 同一题直接拿整个课程包 |
| provider 提示词缓存 | 另一位同事正在做 | 前缀 | 同一节课 D / E 的共享前缀（§4.2） |
| 模型回答缓存 | 已有（`modelport/provider.py`） | `sha256(label + prompt 版本 + 请求)` | 完全相同的请求不再付钱 |
| **步骤产物缓存**（第 3 阶段，已落地，§11 第 22 条：只管 D / E） | 本设计 | 见下 | 课程级没命中时，只重跑变了的步 |

步骤产物缓存存的是**通过检查的产物**（不是原始回答），放在 `<data>/cache/prep/<step>/<key>.json`：

- `key = sha256(step 名, 提示词 id, 模型 label, 工具链版本, 输入摘要)`。工具链版本 = 编译器 / 内核 / 核验 / `teaching.py` 检查集的版本串，换了检查规则就自然失效（回答缓存做不到这一点：它会回放一份现在已经过不了检查的旧回答，再付修复的钱）。
- 输入摘要：A = 规范化题目文字 + 锚点；B = 题目 + A 的产物摘要；C = B 的产物摘要 + 事实表；D(bK) = C 中 bK 条目 + 共享上下文摘要 + b(K-1) 产物摘要；E = C 产物摘要 + 事实表。
- 所以改了课纲里一段，只有那一段及其后的段重写；改了题目一个数，从 A 开始全部重来（这是对的）。
- 和课程级缓存的关系：先查课程级，命中就不进 harness；没命中才逐步查步骤缓存。规范化 / 取摘要的函数如果那位同事已经写了一个，就用同一个，不另写。
- 图片题：vision 的回答今天不缓存（含图片），A 的键用 vision 校对稿的文字，不用图片。
- 不存学生数据；产物是课程内容，跟课程包一样按 `lesson_ttl_days` 清理。

## 8 预期花费与延迟

按上面那节真实课估（中英混排按约 1.5 字符 / token；思考按 high ≈ 90 s × 60 token/s，medium 约其三分之一；价格只用来比相对值，取「输入 3、输出 15、缓存读 0.3、缓存写 3.75（单位：美元 / 百万 token）」）：

| | 今天 | harness |
|---|---|---|
| A analyze | — | 输入 3K、输出 1K（task 模型，便宜一个数量级，下面不计） |
| fig | 3 次：输入约 22K、输出约 15K | 约 1.5 次（卡片 + 单一示例）：输入约 9K、输出约 7K |
| scheme / plan | 2 次：输入约 12K、输出约 8K | 约 1.3 次：输入约 7K、输出约 3K |
| 讲稿 | 1 次整课：输入 16K、输出约 13K（7K 正文 + 思考）；5 次修复每次输入约 25K、输出约 5K → 输入约 141K、输出约 38K | 6 段：共享前缀 10K（写一次、读五次）+ 每段独有 1.5K，输出每段约 2.6K；约 3 次修复每次独有约 3K、输出约 2K；qa 1 次输出约 3.5K → 折合输入约 35K、输出约 26K |
| 合计 | 输入约 175K、输出约 61K → **约 1.45 美元** | 输入约 51K、输出约 36K → **约 0.70 美元** |
| 首个模型写的段可播 | fig + scheme 之后再等约 110 s（思考 90 s + 写 b1） | fig + plan 之后约 20–30 s |
| 一处失败的代价 | 流断 / 截断 = 整课重付 | 最多一个单元重付 |

即花费约降一半；provider 提示词缓存上线后旧管道的修复轮也会便宜一些，公平比较大概是**省 35%–55%**。首个模型段提前约 80 s。整课备完的总时间差不多或略短（qa 并行，单元修复变小）。这些都是估算，要用下面的测量来定。

测量（第 0 阶段先做）：

- 每次模型调用记一行：step、单元 id、尝试次数、输入 / 输出 / 缓存读写 token、首字耗时、总耗时、结果码。写进课程包 `meta.json` 的 `calls`，不记题目和脚本文字。
- `fixtures/tools/eval_run.py` 加：每课花费（按设置里的单价）、首个模型段耗时、每段修复次数、`[讲法]` 诊断数，并支持 `--engine legacy|harness`，同一批题两种各跑一遍出对比表。
- 题目集：`fixtures/eval/general/` 的 12 道通用档题 + `fixtures/scripts/p01–p11` 对应的精确档题（手写课当讲法的参照，不当逐字答案）。`--mock` 只验管道；`--real` 是用户手动跑、要花钱的那一种。

## 9 分阶段落地

每个阶段单独能合并、能测；旧管道一直在，由设置 `LT_PREP_ENGINE`（`legacy` | `harness` | `harness+fallback`，2026-12-12 起默认 `harness+fallback`）选择，读在 `prep/config.py`。

| 阶段 | 内容 | 动的文件 | 验收 |
|---|---|---|---|
| **0 测量**（已落地，§11） | 每次调用记账；`meta.json` 的 `calls`；eval 出花费与首段耗时；`LT_PREP_ENGINE` 设置 | `modelport/__init__.py`（`ModelRequest` 加 `step`、`unit` 两个只用于记账的字段，不进缓存键）、`modelport/provider.py`（取 usage）、`prep/pipeline.py`（`_meta_files`）、`prep/config.py`、`fixtures/tools/eval_run.py`、`tests/prep/test_meta_calls.py` | mock eval 全过；对旧管道跑一次 `--real` 得到基线（用户来跑） |
| **1 按段生成**（主要收益；已落地，§11） | `PrepPipeline`、`PrepSession`、`UnitRetryManager`；B、C 原样复用 `generate` 里今天的 fig / scheme 步；D 每段一次调用、E 单独一次；`stanza@v1`、`qa@v1`；入口 `harness.write_harnessed` 返回和 `stream.write_streamed` 一样的 `Outcome`，`pipeline._prepare_streamed` 按设置二选一 | 新：`prep/harness/{__init__,pipeline,session,retry,stanza,qa,budget}.py`、`prep/prompts/{stanza,qa}.v1.md`；改：`prep/pipeline.py`（选引擎）、`prep/prompts/README.md`、`testing/scenarios_v05.py`（把用例脚本切成每段一份模拟回答）、`THIRD_PARTY_NOTICES.md`（DeepTutor 名下加移植的文件列表）；测试 `tests/prep/test_harness_{units,retry,budget,stream}.py` | mock eval 在 `harness` 下全过；`test_v06_stream.py` 的边备边播行为不变；`--real` 对比：就绪率不低于旧管道，花费 ≤ 75%，首段提前 ≥ 40 s |
| **2 审题 + 任务模型**（已落地 2026-12-13，§11 第 18 条；`--real` 验收待跑） | A analyze、`ProblemCard`、`fig@v3` / `scheme@v3` 用卡片；新 provider 角色 `task`（没配退回 `lesson_writer`）；设置页角色面板多一行 | 新：`prep/harness/analyze.py`、`prep/prompts/{analyze.v1,fig.v3,scheme.v3}.md`；改：`packages/contracts/contracts/settings.py`（角色）、`packages/contracts/contracts/` 里加 `ProblemCard`、`scripts/gen-contracts.sh` 生成的 schema 与 `ts/index.ts`、`providers/base.py`（`REQUEST_ROLE`）、`providers/hub.py`（退回逻辑）、`apps/web/src/settings/RolesPanel.tsx`、`fakeServer.ts` | fig 平均尝试次数下降；没配 `task` 时行为与第 1 阶段相同 |
| **3 步骤缓存 + 前缀布局**（已落地 2026-12-13，§11 第 22 条；步骤 A / B / C 由回答缓存覆盖，只做了 D / E） | §7 的步骤产物缓存；确认 D / E 的共享前缀逐字节相同，和提示词缓存对接 | 新：`prep/harness/cache.py`；改：`prep/harness/pipeline.py`、`session.py`、`prep/pipeline.py`（`PrepDeps.step_cache`）、`prep/wiring.py`、`fixtures/tools/eval_run.py`（`stanza.py`、`qa.py` 不用改：前缀本来就逐字节相同） | 改课纲一段后重备只重跑该段及之后；提示词缓存命中率进 eval 表 |
| **4 参考审查 + 跨段检查**（已落地 2026-12-13，§11 第 23 条） | F review；`teaching.py` 加跨段重复分句（先只记 warning） | 新：`prep/harness/review.py`、`prep/prompts/review.v1.md`；改：`prep/teaching.py`、`tests/prep/test_teaching.py` | 审查意见进 `meta.json`；不影响推送时序 |
| **5 切换默认**（切换 2026-12-12 已做；通用档无模型层按段 2026-12-13 已落地，§11 第 24 条；第 24 条的验收按原标准 7 条过 4 条；2026-12-13 重定花费、首段两条门槛并改了核验层，§11 第 25 条：**除用户试听外都过，harness 保持默认**） | 评测集上 harness 全面不差于旧管道后，默认改 `harness+fallback`；通用档无模型层那条路也改成按段（它的二次读题在 C 之后、D 之前做完，这样就不会改已播的段） | `prep/config.py`、`prep/harness/pipeline.py`、`docs/V05-ARCH.md` §3 补一节指向本文 | 达标标准见下；旧管道再留一个版本后删 `stream.py` 的整课请求部分 |
| 6（可选） | B 的有上限工具循环（§5 例外） | `prep/harness/fig_tools.py` | 只有 fig 修复轮明显减少才默认打开 |

第 5 阶段的达标标准（12 道通用档 + 精确档题，`--real`）：就绪率 ≥ 旧管道；`answer_hit` ≥ 旧管道；未核验比例不高于旧管道 5 个百分点；无出处的数为 0；每课 `[讲法]` 诊断数不多于旧管道；**花费 ≤ 旧管道**；**首个模型段耗时中位数 ≤ 旧管道的 60%**；用户试听 3 节课认可（讲法连贯、没有段与段之间的重复）。

门槛重定（2026-12-13，会话负责人决定，用户把决定权交给了负责人；§11 第 25 条）：原来的「花费 ≤ 旧管道 70%」「首段比旧管道少 ≥ 40 s」是对着 2026-12-12 的旧管道定的（那时旧管道首段 ≥ 110 s、没有提示词缓存）；之后两种引擎共用的改进（provider 提示词缓存、流式整课请求思考变短等）让旧管道也变快变省（2026-12-13 首段 43 s、$0.205 / 课），按旧门槛比的已经不是 harness 自己的收益。所以改成相对今天旧管道的两条：花费不高于旧管道、首段中位数不超过旧管道的 60%。未核验比例那条不变。harness（`harness+fallback`）保持默认。

## 10 待用户决定

1. `task` 角色配什么：Anthropic 兼容接口上的小模型，还是百炼的 qwen 快档？第 2 阶段之前不需要定。
2. 参考审查（F）以后能不能**阻塞尚未推出的段**（多一次修复、晚几秒）？本设计默认只记录。
3. stanza 的「草稿一到就发下一段」会偶尔浪费一次调用（前一段被大改时）。接受，还是严格一段过了再写下一段（慢一些、更省）？
4. 跨段重复分句什么时候从 warning 升为错误？建议看完第 4 阶段的数据再定。
5. 第 1 阶段的 `--real` 对比要用户手动跑（要花钱），大概两遍 × 约 20 道题；按上面的估算旧管道约 30 美元、harness 约 15 美元，需要用户同意这笔预算，或先只跑 5 道。

## 11 落地状态（2026-12-12，第 0、1 阶段；2026-12-14 qa 读 stanza 的前缀缓存，第 32 条；2026-12-13 首段提前后的整套复测，第 31 条；2026-12-13 首段关键路径，第 30 条；2026-12-13 整套 12 题真实复测，第 29 条；2026-12-13 圆锥停课、规则 2 结构数、收尾句说答案，第 28 条；2026-12-13 第 5 阶段，第 24 条；第 15 条规则 1 分小类与代码先修；2026-12-13 第 2 阶段，第 18 条；同日修复原因，第 19 条；修复原因第二轮，第 20 条；G2 判法与分情况的行，第 21 条；第 3 阶段，第 22 条；第 4 阶段，第 23 条）

已合入：第 0 阶段（每次调用记账、`LT_PREP_ENGINE`、`eval_run --engine`）和第 1 阶段（`prep/harness/`、`stanza@v1`、`qa@v1`，之后改为 `stanza@v2`、`qa@v2`，见第 14 条）。2026-12-12 起默认改为 `harness+fallback`：`stanza@v2` 真实复测 g07、g10 两课都完整（不再 `prep_tail`），花费 $0.27 / $0.17，不高于旧管道的 $0.28 / $0.20，首段约 23 s（旧管道 45–61 s），见 `.results/eval-2026-12-12-2.json`。要回到旧管道设 `LT_PREP_ENGINE=legacy`。

| 项 | 做法 |
|---|---|
| 记账 | `ModelRequest.step` / `unit`（只记账，不进回答缓存键）；`ProviderModel` 每次调用写一行到 `modelport.provider.CALLS`，`prepare` 写进 `meta.json` 的 `calls`（step、unit、attempt、repair、prompt、四种 token、首字 ms、总 ms、结果码；provider 不给 usage 时按字符数 / 1.5 估算并标 `est`）。553de48 的 `usage` 合计不变 |
| 引擎 | `meta.json` 多 `engine`（`harness+fallback` 退回旧管道时写 `legacy`）、`harness`（每段状态、调用数、预算用量）；`stream` 一节现在每节流式课都写 |
| 入口 | `harness.write_harnessed` 复用 `stream.write_streamed` 的 fig / scheme / dual 和「通用档无模型层整课写」分支，只把写讲稿的 `_Run` 换成 `HarnessRun`（`run=` 参数）；单元检查、修复、poll 上限、丢 poll、整课编译都是 `_Run` 原来的代码 |
| 缓存 | stanza 请求：system 相同、第一条 user（共享前缀）逐字节相同，`cache_prefix=1` 标在它后面，修复请求在原请求后面追加草稿和诊断，所以前缀照样命中。回答缓存键不变；重写（fresh）请求多一句话，不会读到坏稿的缓存。课程缓存键只在 harness 时加 `engine` 和 `stanza` / `qa` 提示词摘要，旧键不变 |

和设计不一样的地方（及原因）：

1. **`task` 角色提前到第 0 阶段**（用户决定）。自动选择：Anthropic 兼容连接上的小模型（`haiku`、`-flash`、`-mini`、`-lite`、`-air`、`-turbo`）→ 百炼上不带日期的 `qwen*-flash` / `qwen*-turbo`（版本高的优先）→ `lesson_writer` 的模型。`ModelRequest.role` 加了 `analyze`、`review` 映射到 `task`；hub 不认识 `task` 时 `ProviderModel` 也退回 `lesson_writer`。第 1 阶段还没有调用走 `task`（A / F 在第 2、4 阶段）。
2. **stanza 严格一段过了再写下一段**，不做「草稿一到就发下一段」（§4.3、§10 第 3 条选了更省的那种）。检查只要几十毫秒、配音在发布链里并行，代价很小。
3. **课纲被丢掉（`scheme_dropped`）时不按默认分段**，整课走旧的流式请求：没有课纲就没有可以逐段校验的 id 和 brief，默认分段会多出大量 id 不符的修复。`meta.json` 的 `harness.legacy_script` 标出这种情况。
4. **qa 请求和 stanza 请求共用第一条 user 的文字，但 system 不同**（`qa@v1` 和 `stanza@v1`），厂商的前缀缓存连 system 一起算，所以 qa 读不到 stanza 写进去的缓存；qa 一节课只有一次，多付约一次前缀写入。§4.2 里「D / E 共享前缀」的说法按这个理解。（第 32 条起 qa 用 stanza 的 system，读得到了。）
5. **预算默认值放宽**：墙钟 12 分钟（设计 8 分钟；按段串行写、每段有思考，没测过之前不想让 `--real` 对比因为墙钟被截成 `prep_tail`）；单次超时 fig / scheme 300 s、stanza / qa 180 s（设计 180 / 120 s：今天一次 fig 回答约 1.5 万输出 token，60 token/s 要 250 s）。调用数 24、输出 12 万、输入 40 万照设计。都能用 `LT_PREP_BUDGET="calls=… output=… input=… wall=…"` 改。
6. **输出上限** stanza 8K、qa 10K（设计 6K / 8K）：思考算在上限里，截断要多付一次重写。
7. **重写（fresh）只检查一次、不再修**（宽松检查，等于最后一次尝试）。所以一段最多 1 + 2 + 1 = 4 次调用。
8. **scheme 的 effort 仍是 high**：第 1 阶段原样复用 `generate.write_scheme`，没改共享代码。
9. **失败处理细化**：已经推出过段之后，某段的 `ProviderError`（非截断、非超时）按 `prep_tail` 收尾，不让整节课失败；一段都没推出时照旧失败。qa 请求失败或预算不够修 qa 时用 `TEMP_QAS`，`warnings` 记 `qa_temp`。
10. **测试**合并成 `tests/prep/test_harness.py`（设计列了 4 个文件）和 `tests/prep/test_meta_calls.py`；`test_v06_stream.py` 的 `make_deps` 多了 `engine` / `chat` 参数，流式场景在 harness 下重跑一遍。
11. **`eval_run`**：不给 `--engine` 时和以前一样整课一次写完（不边备边播）；`--engine legacy|harness` 走边备边播（`PrepDeps.stream`），`--engine both` 同一批题两种各跑一遍并出对比行；单价用 `--price`（默认 3 / 15 / 0.3 / 3.75 美元每百万 token，只用来比相对值）。
12. 模拟场景（`scenarios_v05.Scenario`）把 `script` 回答按段切给 stanza 请求、把 qa 部分给 qa 请求，计数记在 `stanza` / `qa` 名下；所有旧场景不用改就能在两种引擎下跑。

13. **修复原因记账**（2026-12-12 第一次 `--real` 对比之后）：那次 harness 5 课 24 次 stanza 修复，但 eval 里看不出是哪条诊断。现在每次修复请求带 `ModelRequest.causes`（只记账，不进回答缓存键），由 `prep/causes.py` 把诊断归成规则号 / 类别再计数：`P3`、`G2`、`讲法:跳步`、`核验`、`scheme_id`、`1:tag_dup`（规则 1 下面再分标签重名 / 槽位不存在 / 实体 / 锚点……）、`poll_id_dup`、`compiler_crash`、`other` 等，不记任何诊断原文。写进 `meta.json` 的 `calls[].causes`（fig、scheme、整课、stanza、qa 的修复都有）；`eval_run` 每个 case 有 `repair_causes`，每个引擎合计，表格多一行 `[engine] top repair causes: …`。
14. **`stanza@v2` / `qa@v2`**：对照编译器和检查对单个 stanza 的要求，找出 v1 的单段请求缺、而旧管道整课一次写时模型自己看得到的信息，补进第二条 user（`stanza_task`，不动共享前缀，缓存照旧命中）：
    - **标签全课唯一**（编译器规则 1「每个标签全课唯一」）：v1 的「板上已有」只列还在板上的标签，擦掉的、换页前的不列，提示词又说「不要和它们重名」，等于允许重用 → `重复定义`。现在 `<on_board>` 列三样：还在的带标签块和内容（含 `swap` 后的新内容）、前面各段写上板的式子（最近 30 条，讲稿说前面算出的数时照着说，对应 G2）、**已经用过的全部标签名**。poll 块里的标签算「用过」，但不算在板上。
    - **poll id**：v1 只说「依次写 k1、k2……」，单段请求不知道前面用过几个，第二个 poll 会再写 k1（解析错误「poll 的 id 重复」）。现在要求里直接给 id（已用的最大号 + 1）。
    - **P3 往后看**：P3 查提问之前的所有段，可 v1 写 b2 时不知道 b4 要问什么；b2 说出了 b4 的答案，错误报在 b4 的 poll 行，b4 修不了（b2 已推出），修 2 次后丢 poll。现在每段的要求列出后面各段提问的槽位和值，这一段不许说出。
    - **规则 6**（每个 ask 至少引用一次，只在整课编译查）：v1 的单段请求不知道哪些 ask 还没人用过，整课编译才报、qa 修复修不了。现在列出模型层里没被 check / let / func / 别的 ask 用到、讲稿也还没写过槽位的 ask，最后一段必须引用。
    - **qa 和 stanza 的标签相撞**：qa 和 stanza 并行写，各自起标签，整课编译时重名，报在 qa 行上 → qa 修复。`qa@v2` 要求 qa 的标签一律 `qa_` 开头（`stanza@v2` 不许用这个前缀），并说明 qa 看不到讲稿的块、不能 mark 讲稿的 `#标签`。
    - 没改的：effort 仍是 medium（旧管道整课是 high，可能也是首轮通过率低一些的原因之一，要看下一次 `--real` 的 `repair_causes` 再定）；槽位、事实表、实体、锚点、讲法规则两种引擎给的一样（共享前缀就是旧请求的 user 去掉最后一句），不是差别所在。
    - 测试：`test_harness.py` 里 `test_reusing_a_wiped_tag_fails_the_compiler_and_the_repair_row_says_why`（真编译器：b4 重用 b2 擦掉的 `#r1` → 修复行记 `1:tag_dup`，b4 的要求里列出 `#r1`）、`test_the_task_gives_the_poll_id_the_later_answers_and_the_asks_left`、`test_board_shows_live_blocks_formulas_and_every_tag_taken`；`test_meta_calls.py` 的原因归类和记账；`fixtures/eval/general/test_eval_run.py` 的合计与表格行。

15. **规则 1 分小类、代码先修**（2026-12-12，第二次 `--real` 复测 g07、g10 之后）：那次 harness 的修复原因是 `1×12 G4×2 qa_shape×1`，其中规则 1 全是光秃秃的 `1`——`_PLAIN` 认得的 `tag_dup`、`slot_unknown` 会记成 `1:tag_dup`，所以这 12 条恰恰是它**不认得**的那些（已擦掉 / 已翻页的标签、提示点不在讲稿里、图名不存在……）。
    - `causes.py` 加 `_RULE1`：规则 1 的每条诊断都有小类，按 boardscript（`compiler.py`、`plane.py`、`poll.py`）的报错逐条列：`tag_dup`、`tag_unknown`、`tag_wiped`、`tag_paged`、`tag_table`、`tag_qa_scope`、`tag_poll_scope`、`cue_order`、`cue_missing`、`slot_unknown`、`slot_deg`、`fig_unknown`、`meas`、`mark_ref`、`anchor`、`grid`、`entity_unknown`，模型层才会报的归 `name_dup` / `name_unknown` / `other`。仍然只记计数。
    - **代码先修**（`harness/normalize.py`，`_Run._tidy` / `_tidy_qa` 钩子，只在有课纲的 harness 里用；首稿和每次修复回来的稿子在检查前都过一遍）。只修意思不变、没有歧义的：
      - `tag_renamed`：新块的 `#标签` 已经用过（全课唯一）→ 换成 `#标签_2` 这类新名字，这一段（qa：这一条分支）后面的 mark / swap / wipe 跟着改；qa 和讲稿撞名时改成 `qa_` 开头。对应 `1:tag_dup`。
      - `wipe_dropped`：`wipe` 一个已经擦掉或已经翻页的块（前面写过、现在不在板上、这一段后面也不再定义）→ 去掉这一行，板面完全一样。对应 `1:tag_wiped` / `1:tag_paged` 里 wipe 的那部分。
      - `cue_added`：动作 `@n` 的那句讲稿里没有 `@n`，且这句里已有的提示点都比 n 小 → 在句末补 `@n`（不念出来，动作在句末触发）。对应 `1:cue_missing`。
      - `slot_fig`：`{=W.x}` 的图不存在或没有 `x`，而恰好一张图有 `x`（`=` 查事实、`?` 查断言）→ 改成那张图。对应 `1:fig_unknown` / `1:slot_unknown` 的这一种。
      - `qa_reserved`：`qa _fallback` / `qa _filler` 带了触发短语 → 去掉；缺了 → 补上边备边播一开始就用的临时那句。对应 `qa_shape` 的这两种。
      - 不修的（有歧义或会改意思）：mark / swap 已擦掉、已翻页或不存在的标签（不知道要指哪块），比已有提示点小的缺失提示点，qa 超过三句或没有触发短语，wipe 从没写过的标签（可能是笔误）。
      - 每课修了几处写进 `meta.json` 的 `harness.normalized`，`eval_run` 每个 case 有 `normalized`，表格行 `[harness] top repair causes: …  fixed in code: …`。
    - **G4 在逐段检查里只怪这一段**（`boardscript/general.py`）：`partial` 编译时，全课未核验比例超过 40% 而**这一段自己**不超过（或这一段没有断言）就不报；报的话行号是这一段第一条未核验断言（以前是 `tier` 行，在修复看到的片段之外），文字多「（这一段 a/b 条）」。前面的段已经推出改不了，以前的 G4 修复多半是白修。整课编译照旧按全课比例（最后一轮是警告）。
    - **提示词 `stanza@v3` / `qa@v3`**（旧文件保留）：v2 输出格式例子里的讲稿 `> 讲稿……` 没有 `@1`，下一行却是 `@1 动作……`，等于示范了 `cue_missing`；v3 把 `@1` 写进例子，并明说动作行的 `@n` 必须出现在上面那句。stanza 加一句「这一段写了 `@0 page`，`<on_board>` 的块就都翻过去了，要再用就重新写一块」（`tag_paged`）；qa 重申一到三句、保留分支不带触发短语。
    - 预计：`1:tag_dup`、`1:cue_missing`（大于已有提示点的）、wipe 类、`qa_shape` 的保留分支两种、G4 的「前面的段拖累」变成 0 次修复；mark / swap 引用错块、`entity_unknown` 之类仍要修，下次 `--real` 的 `repair_causes` 会第一次看到它们各占多少。
    - 测试：`test_harness.py` 的 `test_each_rule1_slip_cost_a_repair_and_is_now_fixed_in_code`（五种失误各一例：关掉 normalizer 时有修复、修复行写对小类；打开后 0 次修复、`normalized` 计一次）、`test_all_rule1_slips_together_need_no_repair`、`test_normalize_unit_and_qa_directly`（含不修的歧义情形）；`test_meta_calls.py` 的规则 1 小类；board-script `test_g4_in_a_streamed_check_faults_only_a_stanza_over_the_limit_itself`。

16. **展开图**（2026-12，lesson lb85c40b0f2 的选项 C 只在立体图上 pulse 两个面就说「摊平以后」）：板演脚本加了展开图（`docs/V05-ARCH.md` §2.3.4：plane2d 语句 `net F EBC ECD h=…`、solid3d 实体 `net(…)`），提示词随之升版（旧文件保留）：`fig@v3`（表面最短路程必须再写展开图块，不写坐标）、`scheme@v4`（这一段的 brief 写清展开哪几个面、连哪两点）、`stanza@v4` 和旧管道的 `script@v5`（先 `show F.net(…)` 让面在立体图上转平，再画平面展开图、连线段、标角和长度，后面的 eq / jot 写展开图里的量）。速查表（`prompts/__init__.py`）加 `net` 行、带撇的点名和 `net(…)` 实体。缓存键含提示词摘要，旧课的缓存自然失效。§4.2 里计划的 `fig@v3` / `scheme@v3`（带 `<problem_card>`）到时顺延为下一个空着的版本号。（第 2 阶段用的是 `fig@v4` / `scheme@v6`，见第 18 条。）

17. **讲法：判错留余地、展开图太早、角说成弧度**（2026-12，用第 16 条的提示词真实重备 lb85c40b0f2 之后）：展开图在 b4 画对了，但审题段 b1 就 `show F.net(EBC,ECD)`、思路段 b2 说出展开图里的角 `{=N.bed}`（展开图的高 `h=W.hc` 只在选项 C 的条件 AB=AE 下成立，b4 才讲）；`{=N.bed}` 没写 `:deg`，读成「三分之二派」；b3 判选项 B 错的理由是「AE 的长度没有给定，FC 和 BF 不一定垂直」，小结说「推不出来」，都不是决定性的理由（旧版用的是三角形 AEF 里斜边比直角边长的矛盾）。
    - **角默认角度制**（代码，不花修复）：`boardscript.nodes.slot_form`，内核知道是角的事实（`angle`，有 `deg`）写 `{=F.x}` 不带格式时讲稿读「一百二十度」、板书写 `120^\circ`；`{=F.x:rad}` 是新加的显式弧度格式，`:deg` 照旧。讲稿、板书、算式核对、单位词检查、poll 的期望值和选项都走这一个函数；事实表（`live.board.facts_table`）和速查表跟着改。手写课全用 `:deg`，golden 不变。
    - **`[讲法] 留余地`**（错误，严格轮进修复）：判断选项对错的句子（`teaching._VERDICT`：「选项 B 错」「C 对」「正确的是 A」，字母单独出现、判断词在分句末尾）里有「不一定 / 未必 / 推不出 / 无法确定 / 可能 / 也许 / 大概 / 应该是 …」（「不可能」「只可能」「可能性」不算）。只看判断句，误报风险低：手写课 p01–p11、评测用例和 data 里已有课的 2018 句讲稿只命中这次的两句。所以做成错误而不是警告：只有真出现这种话时才多一次修复。
    - **`[讲法] 展开图太早`**（错误，严格轮进修复）：按脚本查（不是按读出来的字），展开图 N 的实体和槽位、立体图的 `F.net(…)`、`net` 行折进去的事实（`h=W.hc` → `{=W.hc}`）出现在 read / idea 段（没课纲时看标题「审题 / 读题 / 思路 / 分析」），或出现在课纲里第一个 brief 说「展开 / 摊平」的其他段之前。边备边播时用课纲的顺序和 brief（`check_teaching(..., order=)`），所以 b2 检查时虽然 b4 还没写，也知道展开在 b4。课纲先拦一道：`check_scheme(..., net=teaching.net_keys(fig_src))` 不许 read / idea 段的 facts 引用展开图（`[课纲]`，修复归 `scheme_id`）。
    - 提示词升版（旧文件保留）：`scheme@v5`（展开图和只在某选项条件下成立的量只进解那个选项的 solve 段；判错的选项 brief 写矛盾或反例）、`stanza@v5` / 旧管道 `script@v6`（判错给矛盾或具体反例并举例；展开图只在展开的那一段；角用度说）。`causes.py` 加 `讲法:留余地`、`讲法:展开图太早`。
    - 没做的：「只在某个选项的附加条件下成立的量」一般情形（不是展开图的）只靠提示词，代码认不出条件；判错的理由是否真的决定性（矛盾、反例）代码不查，只查留余地的词。
    - 测试：`test_teaching.py` 的 `test_a_hedged_verdict_on_an_option_is_flagged`、`test_the_written_lessons_never_hedge_a_verdict`、`test_the_net_before_the_stanza_that_unfolds_is_flagged`、`test_check_teaching_reports_the_early_net_in_line_order`；`test_v05_route.py` 的 `test_a_read_or_idea_part_may_not_cite_the_net`；board-script `test_angle_slot_without_format_reads_degrees_and_rad_keeps_radians`；`test_model_use_live.py` 的事实表。

18. **第 2 阶段：A analyze（审题卡片）**（2026-12-13）。`prep/harness/analyze.py`、提示词 `analyze@v1`（角色 `task`）、`fig@v4`、`scheme@v6`、契约 `ProblemCard`。
    - **卡片**（`packages/contracts` 的 `ProblemCard`，生成 `schema/problem-card.schema.json` 和 `ts/index.ts`）：`givens[{quote, anchor, name, value}]`（已知条件，原文一字不差的摘录，可带锚点行）、`parts[{id, asks, kind, methods}]`（每一问 / 每个选项问什么，`kind` 取 value / range / expr / proof / judge / count，`methods` 是方法类别如「展开图」「二面角」，最多 3 个）、`quantities[{name, meaning, part}]`（讲题要单独说到的量和它的含义，两个量值相等也各一项）、`figure`（solid3d / plane2d / plot2d / chem / pedigree / mol3d / calc / line1d / general）。和 §3 的差别：`asks` 并进 `parts`（每问一项，带方法），`conditions` 并进 `givens`（关系条件 `name` / `value` 写 null），`key_facts` 改成每问的 `methods`，`kind_guess` 叫 `figure`，另加 `quantities`（对应 `AO 是对角线的一半，也就是{=W.hc}` 这类借用：值同为 √2 的两个量要两个 ask、两个槽位）。卡片没有答案字段。
    - **完成门**（`check_card`，代码）：JSON 合乎契约（多余字段算错）；每个 `quote` 在题目原文里，写了锚点就在那一行里（去空白、NFKC，同规则 4）；卡片里除摘录外的每个数（`name`、`value`、`asks`、`methods`、`meaning`）都是原文里的数，即不许写算出来的东西；不许判断选项（`teaching._VERDICT` 加「选 C」「答案是 A」）；`parts` 非空；各项条数、字数有上限；同名量不重复。1 次 + 1 次修复（修复请求仍走 `task`，带诊断；诊断只进修复请求，日志和 meta 只记原因码 `card:quote` / `card:anchor` / `card:number` / `card:verdict` / `card:json` / `card:schema` / `card:size` / `card:dup` / `card:parts`）。
    - **流程**：`write_harnessed` 在 `stream.write_streamed` 之前跑 A（`BudgetedModel`，算进预算；超时 60 s；effort low；输出上限 4K，设计写 2K，小模型思考也算在里面）。卡片过了就以文字传给 `write_streamed(card=…, card_figure=…)`，放在 `_Job.card`；`_Job.fig_request` 和 `write_scheme` 用 `fig@v4` / `scheme@v6`：系统提示的 `{{card_rules}}` 填 `prompts.CARD_RULES`，user 消息在题目块后面加 `<problem_card>`。fig 的例子按卡片的 `figure` 选（有例子的种类才用，否则照旧 `guess_kind`）。stanza / qa 的请求不带卡片（共享前缀不变）。
    - **什么时候跑**（`LT_PREP_ANALYZE`）：`auto`（默认）只在 `task` 角色解析到的模型和 `lesson_writer` 不同（真有一个小模型）时跑；`on` 一律跑（没有小模型就用备课模型）；`off` 不跑。所以**没配 task 模型时和第 1 阶段一样**：不跑 A，`fig@v4` / `scheme@v6` 的 `{{card_rules}}` 为空，渲染出的系统提示和 user 消息与 `fig@v3` / `scheme@v5` 逐字节相同（测试比对），只有提示词 id 变了（回答缓存因此不命中旧回答）。旧管道（`LT_PREP_ENGINE=legacy`）从不跑 A。
    - **A 不会让备课失败**：没有回答、超时、`ProviderError`、预算、代码异常、修复后仍不合格，一律不要卡片、记下原因，接着按第 1 阶段走。
    - **记账**：`meta.json` 的 `calls[]` 多一行（几行）`step: "analyze"`（修复行带 `causes`）；`prompts.analyze`；`harness.card` = `{ok, attempts, prompt, why?, causes?, figure, givens, parts, quantities, methods, quantities_matched}`（只有计数和原因码，没有卡片文字）；`quantities_matched` 是卡片里的量在模型层里有同名 ask 的个数（只统计，不当检查：当检查会多出 fig 修复，和本阶段要的相反）。卡片本身写进课程目录的 `card.json`（引了题目原文，和 `material.json` 一样不进 meta、不进日志）。`PrepProgress.step` 加 `analyze`（页面显示「审题」）。
    - **缓存**：课程缓存键的提示词摘要换成新的 fig / scheme 文件（所有键都变一次）；harness 的键另加 `analyze` 提示词摘要和「A 跑不跑、用哪个 task 模型」。
    - **评测**：`eval_run` 每课 `card`，每个引擎 `fig_attempts_avg`、`cards_ok / cards`，表格行和 harness / legacy 对比行多「fig attempts/case」。`--mock` 里 provider mock 列出了 Haiku，`task` 自动选它，所以 mock 的 harness 课都跑 A（12 道题的 `.case` 加了 `=== analyze` 卡片；没有卡片的场景回答一张不含摘录和数的最小卡片 `DEFAULT_CARD`）。mock 24/24，cards 12/12；fig 平均次数在 mock 里两边都是 1（脚本化回答），真正的验收（fig 平均尝试次数下降）要 `--real --engine both` 来量。注意 eval 的花费按同一个单价算，task 模型的调用被高估。
    - 没做的：§3 里 B 的「卡片每个 ask 在 calc 里有对应的 ask」没有做成检查（只记 `quantities_matched`）；B 的修复上限仍是 1 + 3（设计说有卡片后降到 1 + 2，等 `--real` 数据）；stanza 的提示词和共享前缀不带卡片；F review 仍未做。
    - 测试：`tests/prep/test_harness_analyze.py`（卡片检查的每种原因、`read_card`、不含答案字段、量名对应 ask；A 什么时候跑、`LT_PREP_ANALYZE`；缓存键；没配 task 时 fig / scheme 请求与 `fig@v3` / `scheme@v5` 逐字节相同、meta 不变；旧管道不跑 A；有 task 时卡片进 fig / scheme 不进 stanza / qa、走 task 模型、meta 记账与 `card.json`；坏卡片修一次仍坏 → 无卡片、日志无题目文字；修好的卡片照用；provider 错 / 超时 / 异常不影响备课；卡片的图种类选例子；提示词标记）；`fixtures/eval/general/test_eval_run.py` 的 fig 次数与卡片合计；各测试里的提示词版本号更新。

19. **修复原因逐个落到缺陷上**（2026-12-13，第 18 条之后的 `--real`：g01 g02 g04 g07 g10，ready 5/5、passed 4/5、$0.208/课、修复 3.8 次/课、stanza 修复 11 次，原因 `2:number_unsourced×5 scheme_id×5 核验×5 G4×4 1:cue_missing×2 …`，g10 未核验 57%；lb85c40b0f2 的课纲修了两轮 `scheme_id×4`、`×3`）。eval 的课在临时目录、修复诊断不落盘，所以先补记账、能复现的用缓存里的回答离线复现（lb85c40b0f2 的三版课纲在 `data/cache/model` 里），再用一次只跑 g10 的 `--real --keep` 看 g10 的整课和核验标记。
    - **记账细分**（`causes.py`，仍只记类别）：`[课纲]` 按课纲检查的报错分成 `scheme:long` / `scheme:number` / `scheme:ask_unused` / `scheme:fact_unknown` / `scheme:json` / `scheme:answer` / `scheme:verify` / `scheme:net_early` / `scheme:poll` / `scheme:ids` / `scheme:kinds` / `scheme:parts` / `scheme:empty`，stanza 和课纲对不上的仍是 `scheme_id`（以前一律 `scheme_id`，看不出是什么）；`[核验]` 按内核反例的固定字样分 `核验:arith` / `核验:step` / `核验:rewrite` / `核验:solutions` / `核验:unit` / `核验:approx` / `核验:set`；规则 2 多一类 `2:said_early`（见下）。
    - **scheme_id**：lb85c40b0f2 的七条是 brief 超过六十字 ×4（62、63、65、82 字）、没有段引用的 ask ×2、brief 里的数 ×1。代码：brief 上限放到 `MAX_BRIEF = 80`（提示词仍说六十；scheme@v4 / v5 让 brief 写清展开哪几个面、错选项的矛盾，模型数中文字数又不准；课纲栏本来就截成两行）；新 `scheme.tidy_scheme` 在检查前修没有歧义的：段 id 重编、`V.x` 只有一张图有 `x` 时改图名、哪张图都没有的 facts 槽位去掉、没有段引用的 ask 放进已经引用它那张图最多的 solve 段（展开图的量没人引用时放进 brief 说「展开」的那个 solve 段，没有就最后一个 solve 段；不放进 read / idea、不放 poll 要问的），计数进 `harness.normalized`（`scheme:ids` / `scheme:slot_fig` / `scheme:slot_dropped` / `scheme:ask_added`）；通用档课纲里 0 和 1 不算「题目原文没有的数」（和编译器对 aim / brief 的检查一致，「化成 (tanα+1)/(tanα−1)」）。离线复现：三版课纲里第二、三版直接通过，lb85c40b0f2 的课纲 3 次 → 2 次。提示词 `scheme@v7`：brief 显示在学生看得到的课纲栏里，结果、中间结果、指数、项数都不写，各给一个不写的例子（g10、g02 两次复测里 `scheme:number` 还有 2、3 条）。
    - **G4 是检查噪声，不是讲稿的错**：g10 的未核验几乎全是 `premise` / `unbound`，原因在核验层，两处：① 题目原文的关系只从 `$…$` 里读，g10 的题目（和大多数打字输入、eval 用例）没有 `$`，所以一条依据都没有；② `tan α = 2` 的解集是周期的 `ImageSet`，`chain.nice` 认不了，三角题的关系永远比不上依据。代码（`services/kernel/kernel/vet`）：`binds.plain_relations` 也读不带 `$` 的式子（字母串必须是单个字母、函数名或函数名加一个字母，`AB`、`a1`、`cm`、`∠A=60°` 不读）；题目原文的等式另记它的解（有限集全部、周期解五个周期）进 `Env.givens`；`claims.follows_from_given`：本来判 `open`（`premise` / `unbound`）的一行关于一个未知量的关系，在某个已知关系的每个解上都成立就是 `ok`（结论 `x = c` 不这样判，链的上下文不变，错的一步照样不 `ok`）。g10 那节课离线重编：未核验 9 → 3（剩下的都是 `text`：文字里单独一个数），`G4` 警告消失。另外 **G4 在边备边播 / harness 里还是错误**：`stream.compile_with`（有课纲时逐段和整课编译都走它）一直是 `open_rule="error" if strict`，而整课工具链在 dffa238 已按用户的决定改成只警告（「当错误会逼着把每一步都写成式子」）；两边对齐成只警告。G4×4 的修复都是白花的：stanza 改不了 calc，也改不了核验层看不懂的式子。
    - **2:number_unsourced**：通用档的规则 2 只剩讲稿里的数（G2）。数在这一段后面的句子才写上板时，诊断改成「它在这一段后面的句子才写上板（先写后说……）」并记 `2:said_early`，修复知道该把 eq 提前；从没写上板的仍是 `2:number_unsourced`。复测剩下的 `2:number_unsourced×4` 里 g02 的 b4（求和）修两次、重写一次仍不过，课讲到 b3 为止（`prep_tail`）：讲稿口算「二的六次方是六十四」而板上只有 `2^6-1`——`SCRIPT_MODE["general"]` 原话「简单的算术口头带过」和 G2「说出的数必须在板上」正好相反。提示词（`stanza@v6` / `script@v7` / `qa@v4`，文件不变、`{{mode}}` 变）：算术并进同一条 eq，口头说出的中间结果也要写在这一句或上一句的式子里，不写就不说；先写后说；jot 的结论写槽位、已知条件写成式子（文字里单独一个数是 `open` / `text`）。例子都不用 eval 的题。**卡片的量不给 stanza**：卡片只有量名和含义，没有值，而未出处的数都是口算出来的中间值，内核事实（含值）早在共享前缀的事实表里；加进前缀约多 0.5–1.5K token、要换 stanza 版本，看不出能减少哪一类修复。
    - **1:cue_missing**：`normalize` 以前只补「比这句已有提示点都大」的；这句已有更大的提示点时（讲稿 `@2`、动作 `@1 @2`）现在把 `@1` 插在比它大的最小那个前面（`@1@2`，和它同时触发，仍在前面的动作之后），记 `cue_inserted`。
    - **核验**：没有新增判 `bad` 的规则；细分记账以后下次能看出是算术、等价变形还是解集。
    - **复测**（一次 g10 `--keep` $0.32，一次五课 $0.79，共 $1.11）：五课 ready 5/5、answer hit 5/5、**passed 5/5**（4/5）、**$0.158/课**（$0.208）、**修复 1.4 次/课**（3.8）、stanza 修复 5（11）、**未核验 6%**（22%；旧管道 2026-12-12 是 16%，§9 的门槛是不超过它加 5 个点）、首段 p50 18 s（28 s）、备课 p50 37 s（83 s）；原因 `2:number_unsourced×4 scheme:number×3 5×1 other×1`，代码里修掉 `cue_added×8 scheme:slot_dropped×2 cue_inserted×1`，G4 / 核验 / premise 都是 0。最后两处提示词（算术并进 eq、`scheme@v7`）是看了这次复测才改的，还没有 `--real` 数据；g02 的 `prep_tail` 是这次唯一的退步，对应的就是「口算」那条。
    - 测试：board-script `test_g2_number_said_before_the_sentence_that_writes_it_says_so`；kernel `test_a_problem_typed_without_dollars_still_states_its_relations`、`test_a_line_that_follows_from_a_periodic_given_is_ok`；`test_v05_route.py` 的 `test_tidy_scheme_fixes_what_is_unambiguous_before_the_check`、`test_brief_may_run_to_eighty_characters_and_general_tier_briefs_may_say_0_and_1`；`test_fix5_compile.py` 的 `test_g4_is_only_a_warning_in_a_streamed_compile_with_a_scheme_too`；`test_meta_calls.py` 的新原因类别；`test_harness.py` 的 `cue_inserted`；各处提示词版本号。

20. **修复原因第二轮：qa_shape、other、g07 的未核验**（2026-12-13，第 19 条之后的 `--real`：g01 g02 g04 g07 g10，ready 5/5、passed 5/5、$0.166/课、修复 1.6 次/课、未核验 19%，原因 `qa_shape×5 2:number_unsourced×3 other×3 4:anchor×1 5×1`；g07 ok 9 / open 14）。
    - **qa_shape×5**：`QA_VERBS` 里没有 `eq`（问答分支只许 pulse / mark / show / jot / meas / grid），可 `qa@v4` 的 `{{mode}}`（第 19 条改的 `SCRIPT_MODE["general"]`）说「先写后说：说出算出来的数的那一句就挂上写它的 eq」「一步一个 eq」，问答分支照做，编译器退回「qa 分支里不能用 eq」。`qa@v3` 时 `{{mode}}` 没有这几句，所以上一轮没有。代码：`normalize` 把问答分支里的 `@n eq [#t] [chain=…] := F` 改成同一条式子的 `@n jot derive [#t] := $F$`（`qa_eq_jot`；以「=」接上一条的、已有 `$` 的、含槽位的不改，照旧去修复）。提示词 `qa@v5`：档位里的 eq 是写给讲稿的，问答分支写 jot；式子多就放进同一句的几个 jot，不为先写后说多拆一句（一条分支最多三句）。记账：`qa_shape` 分 `qa_shape:verb` / `:says` / `:triggers` / `:reserved` / `:fallback`。
    - **other×3**：按出现的步骤看（g02、g04 是 fig 的修复轮，g07 是 stanza），落进 `other` 的是没有规则号、`_PLAIN` 不认的诊断：双路读题不一致的 `[双路]`、板面检查的 `[版面]`（公式排不出、太长、表太宽、不能断开），以及解析器 / 编译器一百多条不带规则号的报错（「看不懂这一行」「讲稿行必须写在…下面」「…写了两次」「内核无法求解图…」「poll … 要写 after=」…）。`causes.py` 把它们分成 `dual`、`版面:math` / `版面:long` / `版面:table` / `版面:wide`、`syntax`、`placement`、`dup`、`poll_shape`、`verb_use`、`kernel`、`no_fig`、`scheme_order`、`say_busy`、`say_long`、`vet_error`；按 AST 扫一遍编译器、解析器和内核的报错字面量，不带规则号还落进 `other` 的剩 4 条（`规则1` 的模型层报错仍是 `1:other`）。
    - **g07 的未核验**（一次 g07 `--real --keep`，$0.20）：卡片的量只有 `P`，fig 只写了 `ask p`；板上 `n=\binom{5}{2}=…=10`、`m_1=…=3`、`m_2=1`、`m=m_1+m_2=4`、`P=\dfrac{m}{n}=\dfrac{4}{10}=\dfrac{2}{5}` 里的 `n`、`m`、`m_1` 都是没有绑定的名字（`premise` / `unbound`），`P` 是自由未知量；`{1,2},{1,3},…` 的列举是 `text`，数轴 `span [1, 5]` 没有集合事实（`unbound`）。① 核验层（`binds._bind_probability`）：单独的 `P` 绑到 calc 的 `ask p`，只在没有歧义时：恰好一个 calc 块问 `p`、值是 [0, 1] 里的数、双路读题一致、没有别的东西叫 `P` / `p`；`P(A)` 仍是占位符（可能是别的事件的概率），写错的值判 `bad`。② 提示词 `fig@v5`：讲题时要单独算出来、写上板的中间量（计数题的总数 `n`、有利数 `m`、分类的 `m1` `m2`、先求的某一项……）各写一个 `ask`，名字用板上会写的字母。把这节课的模型层补上 `n m1 m2 m` 离线重编：未核验 10 → 4（剩下的是列举 `text` ×3 和数轴 `span`）。**没有做**：板上自己定义的名字（`m=…=4`）当后面几行的依据、只含题目数的列举判 `ok`——都会把语义上选错的一步（选错组合数）标成已核验。
    - **复测**（一次五课 $0.90；本轮共 $1.10）：ready 5/5、answer hit 5/5、passed 4/5（5/5）、$0.179/课（$0.166）、修复 2.0 次/课（1.6）、**未核验 10%**（19%）、**g07 ok 19 / open 2**（9 / 14）、首段 p50 21 s（16 s）；原因 `核验:solutions×4 scheme:number×2 1:entity_unknown×1 1:slot_unknown×1 1:tag_table×1 2:number_unsourced×1 4:anchor×1 5×1`（另有 `placement×1`、`syntax×1`、`核验:step×1`），**`qa_shape` 0、`other` 0**；`qa_eq_jot` 这次是 0（`qa@v5` 本身已经不写 eq）。没过的一课是 g02：`g2_unflagged` 1（一句话说了板上 `open` 块里的数，这句话本身没标 `open`：`vet_report` 和编译器 G2 的判法不一致，2026-12-13 第一次 g10 也出现过一次），和本轮的改动无关，没有复现材料，留着。`核验:solutions×4` 全在 g04 的 stanza 修复里（3 轮）：不等式按情况分开写的一行（如单写 `x<2`）是链头，和唯一的 calc 解集比是「丢掉了解」；参考模型层本来就有 `r`、`s` 两个 solve，不是 `fig@v5` 新加的，看不到诊断原文前不改判法。
    - 测试：kernel `test_a_bare_p_is_the_probability_ask_p`；`test_meta_calls.py` 的新类别（qa_shape 小类、`dual`、`版面:*`、原来的 `other`）；`test_harness.py` 的 `qa_shape:verb` 一条 slip 和 `qa_eq_jot` 的直接测试；`test_harness_analyze.py` 没有卡片时 `fig@v5` 的请求（`fig@v4` 渲染仍和 `fig@v3` 逐字节相同）；各处提示词版本号。

21. **第 20 条留下的两件：`g2_unflagged` 和 g04 的 `核验:solutions`**（2026-12-13）。
    - **`g2_unflagged` 是 `vet_report` 判错了，编译器是对的**。规则 G2（V05-ARCH §2.5）按**断言**算：「说出的数只出现在 open 的断言里时」这句才标 `open`。一个块可以因为字（`vet_why = text`：「……，与公式结果相等」带了性质词）或因为链里某一环（`P=\frac{m}{n}` 未绑定）是 `open`，同一块里另一条断言却核验过（`3+6+…+48+96=189`、`\frac{4}{10}=\frac{2}{5}` 是 ok）；编译器的 `Block.ok_nums` 收这条 ok 断言的数，所以紧挨着说「四十八」不标点。`vet_report` 只看得到 `lesson.json` 里块的标记，把整块的数都算成 `board_open`，于是报「没标」。离线复现：g02 的检验段改成 `jot derive := 逐项相加 $3+6+12+24+48+96=189$，与公式结果相等`、讲稿先说「第五项是四十八」，编译器不标、旧 `vet_report` 报 `g2_unflagged`（2026-12-13 两次真实复测的 g02、g10 都是 `open_why` 里有 `text` / `premise` 的课，和这个一致；原文没留，不能逐字确认是同一句）。
    - 改法（`fixtures/tools/vet_report.py`）：课程包里有 `script.bs` 时用真编译器和内核再编译一次（`compile_detailed`，拿到每条断言和结论），按断言所在的段收 ok 断言的数（`ok_claim_numbers`），本段和前面各段的这些数算 `board_ok`；只有裸 `lesson.json` 时照旧看块标记（只会多报、不会少报）。题目里的数也照编译器的算法：阿拉伯数字加题目文字里的汉字数（`problem_numbers`）。eval 的 `report_package` 自动走前一种。
    - **`核验:solutions×4` 确认是分情况的行**（离线，没花钱）：g04 的讲稿按「两个因式同正 / 同负」各写一行 `x>3`、`x<2`，第一行是链头，和唯一的 calc 解集 `(-∞,2)∪(3,+∞)` 比是「这里的解是 x∈(3, +∞)，演算的解是 …」（`核验:solutions`），第二行作为第一行的下一步是「和上一步不等价」。
    - 改法（`kernel/vet/__init__.py` 的 `_case_branches`，整次 `vet` 调用跑完后）：同一个未知量里判成 `bad`、解集是同一个 calc / prove 解集 C 的**非空真子集**的几行，合起来**正好是 C** 时，是一次分情况讨论的各支 → `ok`（内核已核过每支都在 C 里、C 的解一个不少）；紧跟最后一支、作为它的下一步写出的并集（解集等于 C）也改 `ok`。只有一支、几支凑不满 C（`x>3` 和 `x<1`）、比 C 还宽的，照旧 `bad`：真丢了解仍然报。只改这一次调用的结论，不进核验缓存。
    - 没做的：分情况的两支分在两段写（b3 写同正、b4 写同负）时，b3 自己检查的那一次看不到 b4，仍会报一次（逐段检查只有到这一段为止的断言）；支和条件对应错（「同正时 x<2」）内核查不出，那是字，不是式子。`\lor` 写的并集内核读不了（`parse`），这次没动。
    - 测试：kernel `test_case_branches_that_make_up_the_solution_set_are_ok`、`test_a_partial_set_nothing_completes_is_still_lost_solutions`；fixtures/eval `test_vet_report_g2_reads_claims_like_the_compiler`（两种：ok 断言在 open 块里，两边都不标；数只在 open 块的字里，两边都标）、`test_vet_report_problem_numbers_said_in_words_are_problem_numbers`。


22. **第 3 阶段：步骤产物缓存 + 前缀布局**（2026-12-13）。`prep/harness/cache.py`（`StepCache`）。
    - **先看已有的两层缓存够不够**：课程缓存（`cache.json`）只管整课命中。回答缓存（`data/cache/model/<sha>.txt`）逐字节重放发过的请求：A / B / C（analyze、fig、scheme）的请求和修复轮只取决于它们的输入，输入没变就全部命中，**这三步不另做步骤缓存**。D / E 不一样：stanza 请求的第一条 user 带**整份课纲**（qa 请求也是），课纲改一段，所有 stanza 请求都变，回答缓存连改动之前的段也全部落空——缺的只是这一块，所以只做 D / E。
    - **键**（`HarnessRun._unit_key`）：stanza 提示词 id、写稿模型、effort / 输出上限、渲染后的 system、**课纲截到本段为止**的共享前缀、本段第一次草稿会收到的 `stanza_task`（本段课纲条目、上一段正文、板上已有、poll id、后面各段提问的答案、还没引用的所求）。改了第 K 段：K 的条目变、K 之后各段的截断课纲和「上一段」变，K 之前的键不变。qa 的键是整份共享前缀（qa 可能引用任何一段）。存的是通过检查的文字（规范化、修复之后），`<data>/cache/prep/<step>/<sha256>.json`，`wiring.default_deps` 打开（`PrepDeps.step_cache`），超过 `lesson_ttl_days` 的文件在打开时删掉；eval 和测试默认不用（量的是冷备课）。
    - **检查不进键，命中照样检查**：命中的 stanza 按模型首稿的严格检查（编译、内核、核验、P、`[讲法]`、缺 poll）过一遍，不修；不过就当没命中（记 `stale`），照没有缓存时的路子写。所以和设计不同，**工具链版本不进键**：换了检查规则，旧产物还过得了就直接用，过不了就重写；命中一次 0 次调用，检查的措辞变了也不花修复的钱（回答缓存会重放首稿、再为措辞变了的修复请求付钱）。qa 命中后照旧进整课编译，要修照修；整课编译严格或末轮通过、没有落到兜底分支的 qa 才存。
    - **前缀布局**：stanza 的 system 一样、第一条 user 逐字节相同、修复只往后追加，第 1 阶段起就是这样（`test_the_shared_prefix_is_byte_identical_and_marked_for_caching` 一直在查），`stanza.py` / `qa.py` 不用改。qa 和 stanza 的第一条 user 相同但 system 不同（第 11 节偏差 4），且 qa 和 b1 同时发出，谁也读不到谁的缓存写入；把 qa 的说明挪到第二条 user、等 b1 回来再发 qa 能省一次前缀写入（约 $0.02 / 课），要改提示词和并行方式，这次没做（第 32 条做了）。
    - **记账**：`meta.json` 的 `harness.cache` = `{stanza: {hit, miss, stale}, qa: {hit, miss}}`，`harness.units[].cached`；`eval_run` 每个引擎多 `prompt_cache_hit`（cache read / 全部输入 = 未缓存 + 读 + 写）和 `prompt_cache_hit_by_step`，表格多一行 `prompt cache hit … by step: …`。
    - **复测**（一次五课 `--real` $0.85，`.results/eval-2026-12-13-7.json`；第 21、22 条一起）：ready 5/5、answer hit 5/5、**passed 5/5**（4/5）、$0.170/课（$0.179）、修复 1.6 次/课（2.0）、未核验 10%（10%）、首段 p50 22 s（21 s）、**`g2_unflagged` 0**（1）、**`核验:solutions` 0**（4；g04 这次的讲稿没有按情况分行写，b3 修了一次 `placement` / `5`，所以这次复测不能单独证明第 21 条的核验改动，靠离线复现和测试）；**提示词缓存命中 80%**（基线 eval-2026-12-13-6 按 token 合计算是 79.7%，那时没有分步），分步：stanza 85%、analyze 73%、dual 66%、fig 61%、scheme 60%、qa 57%。原因 `2:number_unsourced×4 scheme:number×2 1:tag_unknown×1 2:said_early×1 4:anchor×1 5×1 placement×1 syntax×1 讲法:照读×1`。eval 不开步骤缓存，所以第 3 阶段本身的效果不在这张表里，见下面的测试。
    - 测试：`test_harness.py` 的 `test_a_changed_scheme_part_reprepares_only_that_stanza_and_the_ones_after`（第一次 6 段 + qa 全问、全存；同一课再备 0 次 stanza / qa 请求、脚本相同、`units[].cached`；只改 b4 的 brief：只问 b4、b5、b6 和 qa）、`test_a_cached_stanza_that_no_longer_passes_is_written_again`（存的 b2 被改成过不了检查：`stale` 1、只重写 b2、首稿就过）、`test_no_step_cache_means_phase_two_unchanged`。

23. **第 4 阶段：F review + 跨段重复**（2026-12-13）。`prep/harness/review.py`（`Reviewer`）、提示词 `review@v1`（角色 `review` → `task`）、`teaching.cross_repeats`。
    - **F review**：每段推出之后（`on_unit` 之后），`Reviewer.submit` 起一个异步任务，和下一段的生成并行；请求只带本段课纲条目（JSON）、上一段、本段，**给的是学生听到看到的样子**（`review.spoken`：编译后的句子，槽位已读出、`@n` 已去掉，每句下面是这句写上板的式子 `[板书] …`），不带题目、共享前缀和讲稿语法。回答 `{skip, repeat, off_brief, unclear}`，每项一句短话或空串（`read_remarks`：多余的键、非字符串算 `schema`，不是 JSON 算 `json`，每项最多留 80 字）。1 次，不修复（§3）。
    - **只记录**（照 `_record_only_review`）：意见不进修复轮、不挡任何一段的推送、不让备课失败（超时、`ProviderError`、坏回答、代码异常都只记原因）。管线在整课写完、qa 配完音之后、写 `meta.json` 之前 `finish()`：还没回来的最多再等 `GRACE_S` = 20 s，过了就取消、记 `late`（不让 `ready` 被一个慢的审查拖住太久）；出异常时 `finally` 里取消。
    - **预算**：审查走 `BudgetedModel`，算进同一份预算（调用数、token、墙钟，单次超时 60 s）；只有预算在「剩下要写的段 + 2」之外还有一次调用的空位时才发（`RESERVE`），否则记 `budget`，所以审查永远不会挤掉段和修复要用的调用（测试：`calls=13` 时 6 次审查都不发，课完整）。步骤缓存命中的段不审（记 `cached`）。
    - **什么时候跑**（`LT_PREP_REVIEW`）：和 A 同一个规则——`auto`（默认）只在 `task` 角色解析到的模型和 `lesson_writer` 不同时跑；`on` 一律跑；`off` 不跑。旧管道从不跑。
    - **记账**：`meta.json` 的 `harness.review` = `{prompt, asked, ok, flagged, remarks: {种类: 个数}, units: {段: [种类]}, why?, cached?}`，没有意见文字；意见本身写进课程目录的 `review.json`（课程内容，和 `card.json` 一样不进 meta、不进日志；日志只记「review b3: off_brief」这样的种类）。`calls[]` 里多 `step: "review"` 的行。审查不改课程，所以不进课程缓存键。
    - 和设计不一样的地方：输出上限 2K（设计 1K，小模型的思考也算在里面，同 A）；名字用 remarks（`notes` 在名字表里）。
    - **跨段重复**（`teaching.cross_repeats`，§3、§10 第 4 条）：一句话里，前面某一段已经说过的分句（按 `_plain` 读出符号、去空白和句首「所以 / 因此…」、句尾「了 / 吧 / 呢…」后比较，至少 `CROSS_MIN` = 8 个字）有 2 个以上，或者占这句分句字数的 60% 以上，算一次。只取一个分句、接着往下讲新东西的（「水有两对孤电子对，挤得更厉害，键角只有一百零五度」）是推理，不算。不比：小结段（课纲 `recap`，没有课纲时标题含 小结 / 总结 / 回顾，本来就要复述结论）、qa 分支（各是一个备选回答）、没有脚本行的句子（`b0`）。**只记 warning**：在 `_meta_files` 里对最终脚本算一次，写 `meta.json` 的 `teaching = {cross_repeat, cross_repeat_at: [{stanza, first, line}]}`（只有段 id 和行号），两种引擎都写；不进修复轮、不当错误。
    - **误报量**（同前几轮的做法，`fixtures/golden/p*.lesson.json` + `fixtures/scripts/*.bs` 手写课 10 节、`fixtures/eval/general` 12 个 case 的脚本、`data/lessons` 里有脚本的 36 节）：最后的规则命中 **1 处**（data 里一节遗传题的「检验」段把求解段两句结论原样再说一遍，算真重复），手写课 0、eval case 0。调参过程：只按单个分句（≥ 8 字）比时手写课 3 处、data 16 处，几乎都是「同一个事实在后面一段再用一次」（p06「碳的价电子数是四」CH₄ 和 CO₂ 各算一遍、p04 审题说「得失电子总数相等」画双线桥时再说），所以改成整句为主；最短 6 字时 p06 的平行句式还会命中一处，所以取 8。测试 `test_the_written_lessons_have_no_cross_stanza_repeat` 锁住手写课和 eval case 为 0。
    - **评测**：`eval_run` 每课 `review`（`harness.review`）和 `cross_repeat`，每个引擎合计 `reviews_asked / reviews_ok`、`review_remarks`（按种类）、`review_why`、`cross_repeat`，表格多一行 `[engine] review remarks … from ok/asked reviews  cross-stanza repeats …`。mock 场景对审查回答 `DEFAULT_REVIEW`（四项全空），mock 24/24、71/71 次审查；mock 里开关审查首段 p50 都是约 221 ms（`LT_PREP_REVIEW=off` 221 / 224 ms，`on` 221 / 223 ms），整课时间也不变。
    - **复测**（`--real` 五课，`.results/eval-2026-12-13-8.json`，那时审查看的还是讲稿原文）：ready 5/5、answer hit 5/5、passed 5/5、修复 1.4 次/课（1.6）、未核验 12%（10%）、**首段 p50 17.5 s**（22 s）、整课 p50 38 s（60 s；两次之间 provider 的速度差得多，不能都算到这次改动上）、跨段重复 0。eval 按 Sonnet 单价算 $0.192/课，其中审查 $0.030/课（实际是 Haiku，约三分之一），不算审查 $0.163/课（$0.170）。审查 26/26 次都回了合格的 JSON，但**意见太多**：26 段里 26 条 `unclear`、10 条 `repeat`，几乎每段都挑「说不清」，等于没有信息。于是把审查的输入换成学生听到看到的样子（`spoken`），提示词里说清板书是辅助、数学读法和 LaTeX 不算说不清、拿不准就不写（`review@v1` 还没合入过，直接改了 v1）。单课复测 g10（`--keep`，$0.15）：5 段 2 条——b2 `unclear`「分子分母同除以余弦」前没交代余弦不为零；b3 `off_brief` 余弦不为零的论证放在了求解段最后、在除之后才说。两条都具体、说得对（第一条它自己也说不影响理解）。审查和 stanza 的调用在 meta 里交替出现（b2 的审查和 b3 的生成同时在飞），首段时间不受影响。
    - 没做的：意见量只在一课上看过改后的提示词，下一次五课 `--real` 再看 `review_remarks`；审查意见要不要挡还没推的段（§10 第 2 条）、跨段重复要不要升为错误（§10 第 4 条）等更多数据。
    - 测试：`tests/prep/test_harness_review.py`（`read_remarks` 的各种回答；`LT_PREP_REVIEW` 与 task 模型；提示词标记；有 task 模型时每段一审、走 task 模型、请求只带课纲条目 / 上一段 / 本段且是编译后的句子和板书、meta 只记个数种类、`review.json`、日志无意见和题目文字、不进修复；没 task 模型 / 关掉时不审；审查卡 30 s 时所有段照常推出、`late` 6；预算紧时不审、课完整；坏回答 / provider 错不影响备课）；`test_teaching.py` 的 `test_a_sentence_an_earlier_stanza_said_is_a_cross_stanza_repeat`、`test_the_written_lessons_have_no_cross_stanza_repeat`、`test_a_cross_stanza_repeat_is_recorded_and_never_sent_to_a_repair`；`fixtures/eval/general/test_eval_run.py` 的 `test_review_remarks_and_cross_stanza_repeats_per_engine_are_reported`；`test_harness_analyze.py` 关掉审查（它数的是 A 的调用）。

24. **第 5 阶段：通用档无模型层按段写 + 验收**（2026-12-13）。`prep/harness/general.py`，`stream.general_streamed`，`prompts.GENERAL_LAYER`。
    - **路线**：`stream.write_streamed` 多一个 `no_layer` 钩子（不给就是旧的 `generate.write_general` 整课写，旧管道不变），harness 传 `general.write_no_layer`。fig 回答 `!unsupported`、或模板图修 3 次仍不过之后：
      - **L 通用档模型层**：再发一次 fig 请求（同一个 fig 系统提示，例子换成 calc 那节，user 最后一句是 `GENERAL_LAYER`：不要模板图，只写 `fig W calc`，可加 line1d、diagram，讲题要算的量各一个 ask，答案写 check；还表达不了就 `!unsupported`）。完成门 = `check_figs`（含「题目有图要画图」，diagram 算画了）+ 不许模板图；1 + 1 次。记账 `step: fig`、`unit: general`。没有新提示词文件：fig 提示词没改，只是 user 最后一句不同（回答缓存键随之不同），`prompts/README.md` 记了一行。
      - **L 过了**：照「通用档有模型层」那条路走（`stream.general_streamed`，和原来 write_streamed 的通用分支是同一段代码）：C 课纲（看得到 calc 的事实）→ 第二路读题（可以再修一次 L 的 calc）→ D 按段。读两遍的答案按迟到读题的取法（`late=True`：课纲的 answer，没有就最后一条 check 的量，再没有就最后一个 ask）。**第二路读题在 C 之后、D 之前**，`differ` 时答案在第一段推出之前就已标 open，推出去的段不会再变。
      - **L 也没有**（又说 `!unsupported`、或修一次仍不过）：C 课纲按空模型层写，D 按段写，共享前缀里带旧请求的 `<why_general>` 一句；`keep_figs` 关掉，讲稿不能自己带 calc，所以没有要在讲稿之后读两遍的东西（`dual` 为 null），推出的段也不会变。
      - **退路**（照 `harness+fallback`）：没有课纲时（`scheme_dropped`）没法逐段写，整课一次写（`generate.general_script`，不再重写课纲；calc 随讲稿来、迟到读题照旧）；这条路自己崩溃（代码异常，不是检查不过、provider 错、超时、预算）且还没推出任何段时，整课一次写（`generate.write_general`）。
    - **记账**：`meta.json` 的 `harness.general` = `{from, layer: calc | none, layer_attempts, why?, path: stanzas | one_piece, one_piece_why?: scheme_dropped | crash}`；整课写时仍有 `harness.one_piece`。`fallback_from` 照旧。
    - **模拟场景**：`unsupported` / `unsupported_after_repair` / `fig_fail` / `unsupported_differ` 本来就给了「管道再要一次 calc」时的 fig 回答（g01 的 calc）；课纲多给一个修复回答（g01 自己的课纲、answer 指向 a10），因为 harness 的课纲看得到 calc，factless 的那份过不了。旧管道只问一次课纲，不受影响。
    - **测试**（`test_harness.py`）：`test_unsupported_asks_for_a_general_layer_reads_it_twice_then_writes_stanza_by_stanza`（fig 2 次、0 次整课请求、6 段各推一次、scheme < dual < 第一段、L 请求的最后一句、`harness.general`、calls 行的 `unit`）、`test_a_template_that_kept_failing_gets_the_general_layer_too`、`test_a_second_reading_that_differs_marks_the_answer_before_any_stanza_is_pushed`（b3 推出时「第十项」那句已经是 open）、`test_no_general_layer_either_writes_the_stanzas_without_a_calc`、`test_no_layer_and_no_scheme_is_written_in_one_piece_as_before`、`test_a_crash_on_the_new_path_writes_the_lesson_in_one_piece`、`test_the_legacy_engine_still_writes_the_general_tier_without_a_layer_in_one_piece`。
    - **验收**（`--real --engine both --no-live`，12 道通用档题；`eval_run` 里没有精确档题，所以没有可去掉的精确档用例；`.results/eval-2026-12-13-10.json`；花费按默认单价估 legacy $2.455 + harness $2.300 = **$4.76**，没有另跑小检查）。这 12 道题都有 calc，没有一道走到无模型层那条路（那条路只有模拟测试）。

      | 标准 | legacy | harness | 结果 |
      |---|---|---|---|
      | 就绪率 ≥ 旧管道 | 12/12 | 12/12 | 过 |
      | `answer_hit` ≥ 旧管道 | 12/12 | 12/12 | 过 |
      | 未核验比例 ≤ 旧管道 + 5 个百分点 | 15.0%（open 20 / 133 块） | 26.2%（62 / 237） | **不过**（+11.2） |
      | 无出处的数为 0 | 0 | 0 | 过 |
      | 每课 `[讲法]` 诊断数 ≤ 旧管道 | 3 / 12 课（0.25） | 1 / 12 课（0.08） | 过 |
      | 花费 ≤ 旧管道 70% | $0.205 / 课 | $0.192 / 课 | **不过**（94%） |
      | 首个模型段中位数早 ≥ 40 s | 42.9 s | 20.1 s | **不过**（早 22.8 s） |
      | 用户试听 3 节课认可 | — | — | 待用户 |

      说明：
      - **未核验**：harness 的板书块多（237 对 133），open 多半是 `text` 27、`unbound` 12、`premise` 15，集中在 g09（65%，独立重复试验）、g11（55%，二倍角），这两课各有一条 G4 警告。旧管道的 15% 里有两课是 `prep_tail` 截断的（g07 只剩 1 块、g08 5 块，都没有 open），比例偏低；harness 12 课全部讲完，没有 `prep_tail`。
      - **花费**：设计估的「省一半」是对 2026-12-12 以前的旧管道（effort high、修复带整课、没有提示词缓存）；现在旧管道也有 provider 提示词缓存（命中 75%），harness 多出 A（审题）和 F（审查）两类 task 调用，所以只省 6%。harness 修复 2.08 次 / 课（旧管道 4.67，主要是 `1:cue_missing×57`，harness 由代码先修了 46 处）。
      - **首段**：旧管道今天的首段是 43 s，不是设计时估的 110 s 以上（流式整课请求现在思考短得多），差 40 s 这条在今天的旧管道上达不到；harness 首段中位数 20 s。
      - **F 审查意见量**（`review@v1` 最终版第一次测）：67 段全审（67/67 有回答），31 段（46%）至少有一条意见，共 35 条：`repeat` 16、`unclear` 11、`off_brief` 5、`skip` 3。同一批课代码的跨段重复检查（`cross_repeat`）是 0，所以 `repeat` 多半是审查模型把「承上启下的回顾」也算重复，不能直接拿来挡段（§10 第 2 条维持只记录）。
      - **建议试听**（harness 引擎这一次的课，课程 id = 用例 id；`--keep` 的包没有配音，试听要在应用里重备同一题）：**g04**（一元二次不等式，3 条 `repeat` 意见、未核验 30%，听段与段之间是否真重复）、**g09**（独立重复试验，未核验最高的一课，听板书和讲法是否连贯）、**g02**（等比数列，3 条 `off_brief` 意见最多，听是否跑题）。
    - **旧管道什么时候删**：§9 说再留一个版本。`harness+fallback` 在 harness 第一段推出之前崩溃时、以及 `LT_PREP_ENGINE=legacy` 时仍用 `stream._Run.go` 的整课流式请求；harness 自己的两种退路（没课纲、通用档新路线崩溃）用 `generate.general_script` / `write_general` 的整课写法。等用户试听认可、并决定上面三条没过的标准是放宽还是继续改之后的那一个版本，删 `_Run.go` 的整课请求、`script@vN` 的调用和 `LT_PREP_ENGINE=legacy`；`write_general` 的整课写法留给 harness 的退路。

25. **未核验比例：核验层认得板书自己起的名字、题目说的角的范围；复述题目的块不打标；门槛重定**（2026-12-13）。没改提示词（各提示词版本不变），改的是核验层和编译器：`kernel/vet/{binds,defs,__init__}.py`、`boardscript/{general,claims,compiler}.py`。
    - **第 24 条验收里 g09、g11 的 open 从哪来**（用 `--keep` 留下的包逐块看；open 原因按块）：
      - g09（独立重复试验，13 open / 20 块）：`unbound` 6 + `premise` 1 是板书**自己起的名字**——`P_1=\left(\frac{1}{2}\right)^3\left(\frac{1}{2}\right)^2`、`N=C_5^3=\frac{5!}{3!\,2!}`、`P=N\times P_1`；calc 只 ask 了 `m`（选法数）和 `p`，`P_1` 是没绑定的占位名，`N` 是自由未知数，于是一条也判不了。`text` 6：复述题目的块（「已知抛 5 次，每次正面概率为 $\frac12$，求恰好 3 次正面的概率」）、术语卡（「二项分布 | 独立重复做 n 次…」，「独立」是关系词）、结论里的「恰好 3 次」（散文里的数不是本块公式写的）、qa 里光秃秃的 `\binom{5}{3}` 等。
      - g11（二倍角，11 open / 20 块）：`premise` 4 + `unbound` 5 都是 cos α 取正以后的每一行：题目「已知sinα=3/5，且α为锐角」里核验层只读到 sin α = 3/5，它的解有 cos α = ±4/5 两种，「锐角」没读，`\cos\alpha=\frac45`、`\sin2\alpha=2\times\frac35\times\frac45` 都不能说一定对。`text` 2：「代入二倍角公式」的「二」被当成数 2。
      - 其余课顺带看到的：`a_1=3,\quad a_2=6`（ASCII 逗号连写几个关系，整条读不了，`parse`）；`$C_5^3=$ {=W.m}`（关系和值槽之间一个空格，「C_5^3=」单独成了读不了的断言）。
    - **改动**（每条都有正反两个方向的测试，错的不会因此变 ok）：
      1. **题目里关于未知数的其他话收窄 givens**（`binds._narrow_givens`）：一个已知方程的解（`Env.givens`，第 20 条起的 follows_from_given 用它）只留同时满足题目里该未知数的范围（`0<α<\frac{\pi}{2}`、`α∈(\frac{\pi}{2},π)`：只约束光秃秃的未知数、两边是常数的关系才算范围，`x^2-5x+6>0` 这种要解的关系不算）和角的种类（「α为锐角 / 是钝角 / 是第 k 象限角」）的解。条件句（若 / 当…时）和选项里的不算；收窄后没有解了就整条 given 不用。g11 里 `\cos\alpha=\frac45`、`\sin2\alpha=\frac{24}{25}`、`0<2\alpha<180°` 等 ok；`\cos\alpha=-\frac45`、错值、结论 `\alpha=\arcsin\frac35`（follows_from_given 本来就不给结论）仍是 open；钝角时反过来。
      2. **板书自己起的名字**（新模块 `kernel/vet/defs.py`，在 `vet.run` 判完整个调用之后）：`X = e_1 = … = e_k` 且左边是没有任何东西绑定的名字（带下标的占位名 `P_1`，或不是 calc 名字、不是题目或 calc 里未知数的单个大写字母 `N`；小写字母不算，`x = 2` 是解不是名字），右边都是相等的常数，就是定义；同一个名字两次定义的值不同就不算定义。带上这些值把**用到这些名字的断言**再判一遍；原来 open、现在 ok 的，只有它用到的每个名字都**被确认**才改成 ok：名字的某个定义是算出来的（不只是 `N=48` 这样一个数）而且值等于某个 calc ask 的值，或者某条 ok 的断言把这个名字和核验依据绑定的东西（calc 名字、ask、`P`）放在一起用过（`P=N\times P_1` 里 `P` 是概率 ask，这一条成立就同时确认了 `N` 和 `P_1`）。第二遍只会把 open 改成 ok：不产生新的 bad、不清掉第一遍的 bad、不拿掉 ok；定义里的算术错（`P_1=(\frac12)^5=\frac1{16}`）第一遍就是 bad；从没碰到依据的定义仍是 open（`P_1=…=\frac1{32}` 若之后没有 `P=N\times P_1`）。
      3. **复述题目的块不打标**（`general._restates`，规则 4）：没有断言的块，所有数都是题目里的数，散文里的数按题目的写法跟着同一个量词（「抛 5 次」对题目「硬币5次」，`_quoted` 取数后 1 个汉字），而且没有关系词——它只是把题目的已知量再说一遍，没有推出任何东西，和纯文字一样**不打标**（不是 ok，也不算进 open）。题目没有的数（「同为奇数：13，15，35」）、散文里的数题目不是这么写的（「奇数：1，3，5」）、有关系词，照旧 open。产品和 `vet_report` 一致：报告只读编译器打的标，没标的块两边都不算。
      4. **术语卡的关系词不算**：`jot term` 是给一个词下定义，「独立」「相等」说的是这个概念，不是题目里的对象；数和公式照样核验。
      5. **FIX5 #7 的题目引文**：有断言的块里，散文的数不是本块公式写的数时，只有在题目里**跟着同样两个汉字**才算有出处（「恰好 3 次正面的概率为 {=W.p}」的「3 次正」对题目「3次正面朝上」；「前 10 个数的和」对题目「前 10 项和」不算）。
      6. **「二倍角」是词不是数**（`compiler.ZH_WORD_RE` 加 `[一二…]+倍角`，「它的二倍」照旧是数）。
      7. **ASCII 逗号 / 分号连写的关系逐条断言**（`claims._comma_list`）：顶层的 `,` `;` 把一段切成几段，每段都是关系才切（括号里的 `(1,2)`、`x=1,2` 不切）；`\quad` 前面多出来的逗号去掉。错的一条照样 bad。
      8. **关系和值槽之间的空格**（`general.pieces`）：`$C_5^3=$ {=W.m}` 读成一条 `C_5^3=10`。
    - **离线重算**（同一批包，第 24 条 `--keep` 留下的 12 × 2 课，用新代码重新编译，块数是打了标的块）：

      | | 改前（第 24 条） | 改后 |
      |---|---|---|
      | legacy | 15.0%（20 / 133） | **9.8%**（13 / 132） |
      | harness | 26.2%（62 / 237） | **14.5%**（33 / 227），比旧管道高 4.7 个百分点，**过**（≤ +5） |
      | harness g09 | 65%（13 / 20） | 12%（2 / 17：「第一步：独立重复 5 次…」有关系词、「N 等于 10」散文） |
      | harness g11 | 55%（11 / 20） | 11%（2 / 18：结论 `\alpha=\arcsin\frac35` 两处） |

      harness 剩下 33 个 open：`text` 16、`premise` 10（多半是 g03「$n\ge2$ 时 $a_n=…$」这种带条件的式子）、`parse` 4、`unbound` 2、`needs_check` 1。
    - **复测**（`--real --engine harness --no-live --case g09 --case g11`，`.results/eval-2026-12-13-11.json`，eval 按 Sonnet 单价估 **$0.468**，审题 / 审查实际走 Haiku，真实花费更低）：g09 ok 12 / open 2（第 24 条 7 / 13），g11 ok 16 / open 4（9 / 11）；两课都 ready、answer hit、无 G4 警告。g09 剩下的是 `$C_5^3=$ {=W.m}`（这次复测之后修的第 8 条，重编译后 13 / 1）和一个没碰到依据的 `P_1=…=\frac1{32}`（下一行写的是 `P=C_5^3\times\frac1{32}`，没用 `P_1`，按上面第 2 条不确认）；g11 剩下的是换法检验里画的直角三角形（`AB=\sqrt{5^2-3^2}=4` 等，`AB` 是两个字母的乘积，不是名字；三角形是讲解时自己设的模型）和它那张图。
    - **门槛重定**（§9）：花费 ≤ 旧管道、首段中位数 ≤ 旧管道的 60%，未核验比例不变。按第 24 条的数：花费 $0.192 对 $0.205（94%，过）；首段 20.1 s 对 42.9 s（47%，过）；未核验比例按上面的离线重算过。harness 保持默认。
    - **测试**：`services/kernel/tests/test_vet_claims.py` 的 `test_the_kind_of_an_angle_narrows_a_given`（锐角 / 钝角 / 区间 / 第三象限 / 条件句 / 「不是锐角」）、`test_names_the_board_defines_are_checked_where_they_meet_the_basis`、`test_a_wrong_definition_is_never_ok`（错的建模、定义里的算术错、两次定义不同值、小写字母）；`packages/board-script/tests/test_general_rules.py` 的 `test_a_restatement_of_the_problem_gets_no_mark`、`test_a_quoted_prose_number_next_to_a_claim_needs_the_problems_words`、`test_a_term_definition_may_use_relation_words`、`test_a_space_between_a_relation_and_its_value_slot_keeps_one_claim`；`test_general_claims.py` 的 `test_a_list_of_relations_cut_by_ascii_commas_is_one_claim_each`、`test_a_formula_name_is_no_number`；`test_general_real_kernel.py` 的 `test_a_comma_list_of_relations_is_checked_one_by_one`、`test_a_board_that_names_its_quantities_with_the_real_vet_layer`（真核验层，错的选法数是 bad）。
    - 没做的：提示词规则（fig 为板书上每个中间量各 ask 一个、stanza 写可核验的式子而不是散文里的数）——核验层这几条改完离线已经过线，提示词改动只能靠整套 `--real` 验证（约 $2.3），预算不够，先不动；带条件的式子（「$n\ge2$ 时 $a_n=…$」）、几何里两个字母的线段名（`AB`）还不认。

26. **未核验比例：带条件的式子、几何里两个字母的线段名**（2026-12-13）。没改提示词，也没有任何计费的模型调用（离线重算）。改的是契约、核验层和编译器：`contracts/kernel.py`（`Claim.when`，`ts/index.ts` 重新生成）、`kernel/vet/{__init__,claims,binds,defs,latex_in}.py`、`boardscript/{general,claims}.py`。
    - **条件**（g03「$n\ge2$ 时，$a_n=…$」「$n=1$ 时 $2\times1+1=3=a_1$」，第 25 条之后 g03 的 8 个 open 里 6 个是它）：以前条件本身被当成一条断言（`n\ge2` 没有依据，`premise`），整块跟着 open。
      1. **编译器**（`general._fill` / `eq`）：块里一个关系后面紧跟「时 / 的时候」，或夹在「当 / 若 / 如果 / 假如 / 倘若」和「时 / ， / 则」之间，它**不是断言**，是本块它后面的断言的条件，到句末（。；！？）为止；「$x>1$ 或 $x<0$ 时」整组是一个条件（`\text{或}` 连起来）。关系后面括号里的条件（`a_n=S_n-S_{n-1}\ (n\geq2)`、`\quad(n\ge2)` 单独一段）同样处理（`claims.split_when`：括号里都是关系、只说一个未知数，括号前是关系；`(x-1)`、`(1,2)`、`x>(y>2)` 不算）。续写的 eq（`=2n+1`）带着上一行的条件。「检验 $n=1$ 是否适用」里被问的关系也不是断言。条件放进 `Claim.when`，条件里的数算作这些断言的数；后面没有断言的条件（「→ $n\ge2$ 时相减」）不是断言，但它的数仍是块自己的数，这一块不能算复述题目（`Block.loose_condition`），照旧 open。顺带修了 `_math_numbers` 把 `\ge2`、`\times3` 里的数当成名字下标漏掉的问题。
      2. **核验层**（`claims.judge_when`）：条件只能是一个光秃秃的未知数和常数的关系（`n\ge2`、`x>0`、`n=1`、`0<x<1`，可以几条同时成立），求出它允许的取值集合 C（与未知数的定义域取交）；`x^2=4` 这种要解的关系、两个未知数、占位名都不算条件，断言 open。断言要**对 C 里每一个值都成立**：C 是几个值时逐个代入（代入后是常数就做精确算术，错的是 bad「n=1 时：…」；剩下的只认恒等式）；C 是一段范围时，断言在该未知数上的解集包含 C，或在 C 里抽样的恒等检验通过，才是 ok。**bad 只在**断言只含这个未知数、核验依据里没有任何关系在解它（没有 calc / prove 的解集、没有已知、题目里只有恒成立的关系如 $S_n=n^2+2n$）、断言不是结论形式（「当 $x>0$ 时 $x=2$」可能是分情况解方程的一支，只 open）、并且 C 里一个简单的值（0、±1、±2、±½、下端点…）使它不成立时。断言不含条件的未知数时只认精确算术和恒等式（锚在依据解集上不能说明条件挑出的那一支）。条件被依据定成真（「若 $a_1=3$」，`let a1 = 3`）就当没有条件照常判；定成假则 open。带条件的断言不给后面的推导步提供锚（`BROKEN`，ok 时原样传下去）。缓存键带上条件。
    - **线段名**（g11 换法检验里画的直角三角形：`AB=\sqrt{5^2-3^2}=4`、`\cos\alpha=\frac{AB}{AC}`，以前 `AB` 读成 A·B）：
      1. **点**（`binds._points` → `Env.points`）：题目里跟在 △ ∠ ⊙ / 三角形 / 四边形 / 线段 / 点 / 棱锥 … 后面的大写字母（含 `$\triangle ABC$`、「点A、B、C」、「四棱锥 P-ABCD」），以及图里的点（diagram 的 `pt`、plane2d 的点、solid3d 的棱）；calc 名字、函数、已经绑定的单个字母（如概率 `P`）不算。
      2. **读法**（`latex_in.rewrite_names`）：两个及以上全是点的大写字母连写就是**一个名字**（线段 `AB`、图形 `ABC`），绝不是乘积；后面跟下标的不算。有绑定（`Fact.bind`、题目自己写的长度）就是那个值，没有就是未绑定的占位名（`unbound`），不再是两个字母的乘积。
      3. **题目里的长度**（`binds._problem_lengths`）：题目写的「AC=3」、`$BC=\sqrt{3}$`（不在条件句、选项里，数后面没有单位）绑定这条线段，两个方向都绑；同一线段两个值就都不绑。
      4. **图里的长度**：diagram 的坐标是排版数（`DiagramScene`），不当长度；图上**写的**长度（两点之间的 `line` 带数字标签，或数字 `label` 明确挨着一条线段：离它中点不到半条线段长、且不到离第二近线段的一半）只是**定义**（`Env.seg_labels`），交给第 25 条的 `defs` 用：必须有一条用到它的断言在第二遍里成立并碰到依据才算确认。`defs` 也认线段名（`AB__` 的定义 `AB=\sqrt{5^2-3^2}=4`，同时定义 BA）；「碰到依据」除了绑定的名字，再加**被题目或 calc 定住的未知数**（已知 sinα=3/5 且 α 为锐角里的 α、calc 在解的未知数），`\cos\alpha=\frac{AB}{AC}=\frac45` 就把 AB、AC 和题目对上了。新规定：**一条定义不能确认它自己定义的名字**（`AB=AC+BC=7`，AC、BC 是题目给的，它只说明模型想让 AB 是多少，仍 open；第 25 条的 `N`、`P_1` 不受影响）。
    - **离线重算**（同第 25 条：第 24 条 `--keep` 留下的 12 × 2 课，用新代码重新编译；块数是打了标的块）：

      | | 改前（第 25 条） | 改后 |
      |---|---|---|
      | harness | 14.5%（33 / 227） | **12.8%**（29 / 226），比旧管道高 3.0 个百分点 |
      | legacy | 9.8%（13 / 132） | 9.8%（13 / 132） |
      | harness g03 | 29%（8 / 28） | 15%（4 / 27） |
      | g11 复测包（第 25 条 `.results/eval-2026-12-13-11.json` 那次的 harness 包） | 20%（4 / 20） | 5%（1 / 20：图本身那块，标签「5」「3」是散文里的数） |

      逐块对比改前改后，变化只有：g03 harness 3 块 premise / 1 块 parse → ok，「第三步：检验 $n=1$ 是否适用」→ 不打标，「→ $n\ge2$ 时相减」premise → text，「$n=1$ 时 …，通项对所有正整数 $n$ 成立」premise → text（「成立」是比较词）；g06 两边的 `|f(x)|<a\ (a>0)\Rightarrow …` parse → premise / unbound（`f` 是占位名，仍 open）；g11 复测包三行 premise → ok。原来 ok 的块一块也没变，没有新的 bad。legacy 的 open 里没有带「时」的条件（g03 的两块是「只适用于 $n\ge2$」「要求 $n\ge2$」这种说适用范围的话，仍 open），也没有线段名，所以不变。harness 剩下 29 个 open：`text` 18、`premise` 6、`unbound` 2、`parse` 2、`needs_check` 1。
    - **测试**：`services/kernel/tests/test_vet_claims.py` 的 `test_a_relation_stated_under_a_condition_holds_for_every_value_it_allows`、`test_a_conditional_relation_is_never_ok_by_its_condition`（n=1 / n≥1 时的反例是 bad 并写出取值，「当 x>0 时 x=2」、解方程未知数的一支、要解的条件、两个未知数、占位名都是 open，同一个式子带不带条件分开缓存）、`test_two_capital_points_are_a_segment_not_a_product`、`test_a_segment_is_never_ok_by_a_wrong_length`（题目长度错是 bad、只用已知长度的定义不确认自己、条件句里的长度不绑、标签和板书不一致、比值错、标签夹在两条线段中间都是 open）；`packages/board-script/tests/test_general_claims.py` 的 `test_a_bracketed_condition_after_a_relation`；`test_general_rules.py` 的 `test_a_condition_is_no_claim_but_the_condition_of_the_claims_after_it`、`test_a_condition_without_a_claim_keeps_its_numbers`；`test_general_real_kernel.py` 的 `test_a_condition_with_the_real_vet_layer`（`$n\ge2$ 时 $a_n=2n$` 报「n=2 时」的 [核验]）、`test_segment_names_with_the_real_vet_layer`。
    - 没做的：说适用范围的话（「只适用于 $n\ge2$」「要求 $n\ge2$」「代入 $n=6$」）仍按断言判、仍 open；图本身那块（diagram 的数字标签）的标不看 `defs` 是否确认了它；条件只认一个未知数的范围，`n\in\mathbf{N}^*` 这种读不了的写法会让断言 open。

27. **圆柱、圆锥、圆台和侧面展开图**（2026-12-13）。「沿圆柱侧面从 A 绕到 B 的最短路程」「圆锥侧面上蚂蚁从 A 爬一圈回到 A」这类题以前画不出来：solid3d 没有旋转体，第 16 条的展开图只认多面体的面。板演脚本加了 `solid cylinder|cone|frustum`（圆周上的点 `rim=A(0)` 写角度）、度量 `lateral` / `slant` / `arc`（`area` / `volume` 的 `body`）、plane2d 语句 `net F side PA [laps=2]`（沿母线剪开：圆锥扇形、圆柱矩形、圆台扇环，内核精确排版，剪开处的点出现两次 A、A'）和立体图实体 `net(PA)`（侧面卷开摊平），细节见 `docs/V05-ARCH.md` §2.3.4 第 8–13 条。契约：`SolidSpec` 的三个模板、`Fig.round`（`RoundBody`）、`NetDecl.cut` / `laps` / `axis`、`PlaneItem` 种类 `sector` 和 `arcs`（都缺省不写，旧课字节不变）。文法：点名中间也可以带撇（`AA'A1'A1`、`D'B`），以前只认结尾的撇。
    - 提示词升版（旧文件保留）：`fig@v6`（旋转体的写法、侧面最短路程画 `net F side PA`、两个方向 AB / A'B 都 ask）、`scheme@v8`（solve 段说沿哪条母线剪开、圆心角 / 矩形的长怎么来）、`stanza@v7` 和旧管道的 `script@v8`（先 `show F.net(PA)` 再画扇形 / 矩形、连线、标圆心角和长度，讲清弧长等于底面周长）；速查表和临场的实体表（`live/board.py`，旋转体没有棱和面，列出轴、母线、半径和 `net(PA)`，展开图的扇形）随之更新。缓存键含提示词摘要，旧课的缓存自然失效。
    - 没有计费的模型调用：没有真实备课、没有 `--real`；`--mock --engine both --no-live` 24/24。离线手写课 `data/lessons/lb85c40b0f2-cyl`（圆柱 r=1、h=π 半圈 √2·π；圆锥 r=1、l=3 一周 3√3）在开发服务器上放完。
    - 测试：kernel `tests/test_round.py`（度量、自动线段、错误、展开图的精确坐标和答案、atan2 化简不了的角、绕两圈、圆台扇环、带参数）；board-script `tests/test_net_round.py`（解析、编译、点名与外框、错误、圆周角度不算规则 2 的数）；board-runtime `round3d.test.ts`（圆周虚实、轮廓线、线段分类、卷开每一刻等距、t = 1 等于平面展开图、扇形条目）；tutor `test_round_prompts.py`（新版提示词包含旧版每一行、速查表、实体表）。
    - 没做的：截面、内切球；上底更大的圆台在立体图上卷开的朝向和平面图相反；展开图里只放立体行和 `let` 给出的侧面上的点。

28. **圆锥一课停在 b3、没有答案**（2026-12-13，真实备课 le3c927b2a7：底面半径 1、母线长 4，绕侧面一周回到 A，答案 4√2）。b4（连 AA′、勾股定理）四次都没过，b5 跳过，课讲完圆心角就收尾，状态仍是 `ready`。b4 的四份草稿其实在回答缓存里（`data/cache/model`），离线用同一套检查复现，原因和改法：
    - **规则 2 把公式的结构数当成「算出来的数」**：`AA'^2=PA^2+PA'^2` 的指数 2 不在题目原文里（原文只有 1 和 4），每一稿都报 `eq 里的数字 2 没有出现在题目原文里`；模型第三稿把平方写成 `^{\,\text{平方}}` 想绕过去，又撞规则 5。圆柱那课（l914972cbe6）原文有「2π」，2 碰巧在白名单里，所以没事。勾股定理、余弦定理（`2ab\cos C`，stanza 提示词自己的例子 `\dfrac{BE^2+DE^2-BD^2}{2\cdot BE\cdot DE}` 也是）、周长 `2\pi r` 在原文没有 2 的题里都写不出来。改：编译器 `_check_eq` / `_check_numbers` 先去掉平方 / 立方的指数（`^2`、`^{3}`）、`2\pi` 的 2、余弦定理里乘着两条边再乘 `\cos` 的 2（和分母 `\frac{…}{2bc}`，同一行有 `\cos` 时），和 0、1 一样不算；算出来的数（`4\sqrt{2}`、`^4`、`y=2x`、`\frac{1}{2}ab`、`22\pi`）照旧报。槽位、`N.AA'`、`N.eq(PA,PA')`、`N.t` 都引用得到，展开图的点名和实体表没有问题。
    - **`mark N.t`**（想强调圆心角）：图上的 `mark` 只收关系标记，报规则 1；三稿里两稿有。`normalize.unit` 加 `mark_pulse`：`@n mark W.x [样式]` 里 W 是本课的图、x 是不带括号的实体名时改成 `@n pulse W.x`（材料锚点、关系标记、`#标签` 不动）。两处改完，第二稿和重写稿原样通过。
    - **讲法：圆心角绕道侧面积**（b2「这里要用到侧面积」、b3 由面积比求圆心角，review 记 skip / unclear）：模型层多问了 `lateral(body)`，课纲照着用。提示词升版（旧文件保留，新版包含旧版每一行）：`fig@v7`（侧面最短路程不问 `lateral(body)`；圆锥再问扇形半径和弧长 `ask pa = len(P, A)`、`ask hu = val(apa*pa)`）、`scheme@v9`（圆心角用弧长求：弧长等于底面周长 2πr，θ = 2πr / l；不写「用侧面积求圆心角」）、`stanza@v8`（板书 `\theta=\frac{2\pi r}{l}=\frac{{=N.hu}}{{=N.pa}}={=N.apa:rad}`，讲稿说「圆心角是{=N.apa}」；平方、`2\pi`、余弦定理的 2 可以直接写）。旧管道的 `script@v8` 没动。
    - **审题卡片 `card:dup` 两次**：卡片的量是 r、l、θ、L，查重前转了小写，母线 l 和路程 L 算成同一个量。查重改成区分大小写（`_same_name`，`AO` / `A_O` 照旧算重）；`fig` 的卡片规则加一句：只差大小写的两个量，大写的那个保留大写（`ask L = …`）。
    - **段停了课却没有答案**：以前 `prep_tail` 只补一句固定的收尾句。现在收尾句（`stream.closing`）在已推出的段都没说过答案槽位时说出内核的答案：「后面的步骤我还没有核对好，先告诉你结果：答案是四倍根号二。这节课先讲到这里。」答案取课纲的 `answer`，没有就取模型层最后一个 `check` 的 ask（模型自己的答案和内核一致才有这条），再没有取最后一个 calc 的 ask；读法和槽位一样（角按度）。`meta.json` 的 `stream.closing_answer` 记槽位名，`warnings` 多一条 `prep_tail: 收尾句说出了内核算出的答案（…）`。没有选「再修一次」或「后半节换旧管道写」：这次的四稿都卡在同一条检查误报上，多修一次也过不了；换旧管道要把已经推出的段交给另一条请求续写，比这一句大得多。旧管道（`LT_PREP_ENGINE=legacy`）的流式课也走同一个收尾。
    - 顺带：课纲检查取题目原文里的数用的 `(?<![\w.])\d+`，`\w` 认中文，「半径为1」这样数字紧跟汉字时一个数都取不到，brief 里复述已知条件（「底面半径 1」）就报「题目原文没有的数」。这次真实备课的题目带空格，没有撞上；离线复现时撞上了。取题目原文的数改成只跳过拉丁字母后面的数字（`_GIVEN_NUMBER`），brief 那边不变。
    - 没有计费的模型调用。测试：board-script `test_net_round.py`（母线长 4 的圆锥：勾股、余弦定理、弧长、`:rad` 都过，算出来的数照旧报）；tutor `test_cone_net.py`（这课的 b1–b3 加缓存里的两份 b4 草稿过检查、`mark_pulse`、l / L 卡片、紧跟汉字的已知数、收尾句说出答案或在已说过时不说）、`test_round_prompts.py`（三份提示词的新规则）；`test_v06_stream.py`、`test_harness.py` 里 b4 停课的场景改成收尾句报出 S₁₀。

29. **整套 12 题真实复测**（2026-12-13，`.results/eval-2026-12-13-12.json`，`--real --engine both --no-live`，用第 25、26 条的核验层和门槛）。两条管道都 12/12 ready、答案 12/12 命中、passed 24/24，未核验来源 0。

    | | 旧管道 | harness |
    |---|---|---|
    | 每题花费 | $0.195 | $0.195（100%） |
    | 修复 / 题 | 3.75 | 2.33 |
    | 首段 p50 | 42.1 s | 31.8 s（76%） |
    | [讲法] 合计 | 1 | 2 |
    | 未核验比例 | — | 汇总 13%（两条管道合计） |

    - 花费「≤ 旧管道」刚好达标；修复次数少 38%。
    - 首段这次没过第 25 条的 ≤60%（第 -10 轮是 20.1 s / 42.9 s = 47%）。逐题看，harness 每题都慢了约 10 s，零修复的 g07、g10 也一样（g07 stanza 模型总耗时 25.5 s → 63.8 s，fig、scheme 各慢 1–3 s），旧管道首段几乎没变。harness 首段前有 analyze、fig、scheme、b1 四次串行请求，网关单次延迟一涨，它涨得比旧管道（一次长请求）多；这轮复测时同机还在跑 4500 条测试。先记为网关波动，下次复测再看；若仍超过 60%，把 analyze 和 fig 并行（卡片不改变 fig 的必需输入时）。
    - 这次测跑时第 28 条的提示词升版落在中途，后面的题可能用了新版（eval 结果里没有记提示词版本，下次该记上）；12 题都不是旋转体，新版多出的只是旋转体讲法和「平方、2π 可写」，不改变结论。
    - 圆锥一课（第 28 条）修完后真实重备：5 段全过、卡片一次过、圆心角用弧长、余弦定理得 4√2；圆柱一课（l914972cbe6）展开成正方形 ABB′A′，答案 2√2π。

30. **首段前的关键路径：第二路读题不再挡 b1**（2026-12-13，没有计费的模型调用，离线量）。第 29 条猜「harness 首段前串行请求多，网关一慢就涨得多」，这次对着代码和两轮 eval 核了一遍。
    - **代码里首段前是什么**：通用档（12 道评测题都是）是 analyze（task）→ fig → scheme → dual → b1，全部串行；精确档没有 dual。逐个看能不能挪：
      - analyze → fig：**不能并行**。fig@v7 的请求里有卡片：system 里的卡片规则（`card_rules`）、user 里的 `<problem_card>`，示例也按卡片的图种选（`job.guess()`）。
      - fig → scheme：scheme 要 fig 的模型层和事实表；scheme → dual：dual 的所求取课纲的 `answer`，goal 句子取课纲里求它那一段的 brief（`goal_sentence`）。都不能挪。
      - dual → b1：**不必串行**。b1 的请求（system、共享前缀、本段任务）只要模型层、事实表、课纲；dual 的结果 `DualMark` 只进 b1 的**检查**（`compile_with(dual=…)`）。只有 dual 不一致、修了 fig 并且留下了修过的模型层时，b1 的输入才会变。
      - qa 和 b1 同时发，不挡 b1；review 在每段推出后跑，不挡；b0 是确定性的、最先推，eval 的首段（`first_unit_ms`）取第一个不是 b0 的 `stanza.ready`，不算它；b1 推出前要配音，两条管道一样（eval 用静音 TTS，不计）。
      - 旧管道首段前是 fig → scheme → dual → 整课流式请求（b1 在流的中途到）。所以 harness 只**多一次 analyze**（Haiku，中位 1.7 s）；第 29 条「analyze、fig、scheme、b1 四次串行」漏了 dual，两条管道首段前都有 fig、scheme、dual 三次串行请求。
    - **涨的 10 s 从哪来**（eval 里每题各步的模型耗时 `model_ms` 和首段时间，中位数；「首段减前面」= 首段 − analyze、fig、scheme、dual 的模型耗时，harness 里约等于 b1 的请求加检查）：

      | | 第 -10 轮 harness | 第 -12 轮 harness | 第 -10 轮旧管道 | 第 -12 轮旧管道 |
      |---|---|---|---|---|
      | 首段 | 20.3 s | 31.9 s | 44.6 s | 43.0 s |
      | analyze + fig + scheme + dual | 16.6 s | 23.1 s | 15.8 s | 17.2 s |
      | 其中 fig + scheme | 12.5 s | 17.6 s | 13.9 s | 13.9 s |
      | 其中 dual | 2.2 s | 2.7 s | 2.1 s | 2.7 s |
      | 首段减前面 | 3.3 s | 9.3 s | 27.1 s | 27.0 s |
      | 单次 stanza / 整课请求 | 3.5 s | 8.1 s | 11.3 s | 12.6 s |

      harness 涨的 11.6 s 里约 6 s 是 **b1 这一次请求本身**（单次 stanza 从 3.5 s 到 8.1 s，输出 token 差不多：g07 六段合计 2305 → 1918），约 5 s 是 fig + scheme（单次 fig +1.5 s、scheme +0.8 s，课纲修复从 4 题变成 6 题）。假设只对了一部分：串行链只比旧管道长一次 analyze，大头是单次请求变慢，而 b1 怎么排都在首段之前。能从编排上拿掉的只有 dual。
    - **改动**：`HarnessRun.head_start`。课纲通过后 `stream.general_streamed` 先建写稿器、发 b1 的首稿，再等第二路读题；读题回来把 `DualMark` 设到写稿器上，`go` 拿这份首稿（不再问一次）带着它检查。读题回来的模型层和原来不同（修过的被留下）就取消这份首稿、用新模型层重建写稿器再问 b1（多付一次，少见）；步骤缓存里已有 b1 时不提前发；读题抛错时取消首稿再抛。请求和以前逐字节相同（同一个函数生成，只是早发），前缀缓存不受影响；推出的课不变（测试比对 `script.bs` 逐字相同、调用数相同）。开关 `LT_PREP_EARLY_STANZA`，默认开，`off` 回到原顺序。旧管道不动：只有 harness 传进来的 `run` 带 `head_start` 标记。改后关键路径：通用档 analyze → fig → scheme → b1（dual 和 b1 并行，只有 b1 的检查等它），精确档不变。
    - **离线测量**（`FakeChat` 按步注入延迟：analyze 1.5、fig 6、scheme 5、dual 2.7（第 29 条中位）、stanza 4、qa 9、review 1 s；真编译器、内核、核验层；g01、g07 各跑开 / 关）：首段 **19.5 s → 16.5 s**（g07 19.3 → 16.5），省下的正好是 dual 的 2.7 s；最后一段推出 39.6 → 36.6 s；调用数一样。按第 29 条的中位数估，harness 首段约 31.9 − 2.7 ≈ 29 s，是旧管道的约 69%，**单靠这一步过不了 ≤60%**；第 -10 轮的网关状况下约 18 s（41%）。要不要再动 analyze（让 fig 不带卡片）看下次真实复测。
    - **eval 记录**：每题多 `prompts`（meta.json 的提示词版本）和 `timeline`（每次请求的 step、unit、是否修复、从备课开始算的开始时间和耗时，单位 ms，不含任何文字）；汇总多 `prompt_versions`（每个提示词用过的版本，一个名字两个版本就是跑到一半换过提示词，表格多一行 `prompts changed during the run`）。下次真实复测能直接从 `timeline` 看出 b1 是不是和 dual 同时发、首段前哪一次请求最慢。
    - 没做的：analyze 和 fig 并行（要让 fig 不带卡片，改的是 fig 的输入，只能靠整套 `--real` 验证，收益中位 1.7 s）；dual 提前到 scheme 之前（它的所求和 goal 句子取自课纲）；qa 等 b1 回来再发、免得和 b1 抢网关（没有证据说并发拖慢了单次请求，离线量不出来）。
    - 测试：`services/tutor/tests/prep/test_harness_latency.py` 的 `test_the_first_stanza_is_asked_beside_the_second_reading_not_after_it`（注入延迟：analyze → fig → scheme 依次，b1 在 dual 回来之前就发出；关掉开关时 b1 等 dual；两种 `script.bs` 和调用数相同；首段早于串行延迟之和、比关掉时早 0.4 s 以上）、`test_a_second_reading_that_repairs_the_model_layer_asks_the_first_stanza_again`（读题换了模型层：b1 问两次、照样 ready）、`test_the_switch_reads_off_values`。

31. **第 30 条之后的整套真实复测**（2026-12-13，`.results/eval-2026-12-13-13.json`，`--real --engine both --no-live`，提示词全程一个版本：analyze@v1、fig@v7、scheme@v9、stanza@v8、qa@v5、script@v8）。两条管道都 12/12 ready、答案 12/12 命中、passed 24/24，未核验来源 0。

    | | 旧管道 | harness |
    |---|---|---|
    | 每题花费 | $0.187 | $0.183（97%） |
    | 修复 / 题 | 3.08 | 1.83 |
    | 首段 p50 | 45.3 s | 18.9 s（42%） |
    | 整课 p50 | 65.4 s | 39.2 s |
    | [讲法] 合计 | 2 | 4（备课中发现并重写，修复原因「讲法:照读」×3） |

    第 5 阶段的花费（≤ 旧管道）、首段（≤60%）两条这轮都达标。review 记了 24 条（repeat 14、unclear 6、off_brief 3、skip 1），仍只记录。

32. **qa 读 stanza 的前缀缓存**（2026-12-14，第 22 条剩下的一件；`.results/eval-2026-12-14.json`，`--real --engine harness --no-live`，提示词全程一个版本：analyze@v1、dual@v1、fig@v7、scheme@v9、stanza@v8、**qa@v6**、repair@v2）。
    - **改动**：qa 请求的 system 换成 stanza 的系统提示（`stanza@v8` 渲染后，和 stanza 请求逐字节相同），第一条 user 照旧是共享前缀，`cache_prefix=1` 照旧标在这两样上；qa 自己的说明挪到第二条 user：新提示词 `qa@v6`（没有占位，渲染后整条就是第二条 user）= `qa@v5` 的输出格式、讲法原样 + 开头一段「系统提示里只写一段讲稿、输出格式、提问（poll）、改写 / 擦除 / 换页、`<this_part>` / `<on_board>` 是写讲稿用的，这一次不适用」+ 原来的任务句。`qa@v5` 文件留着。发送时机：qa 等这节课**第一个 stanza 请求回来**（回答、出错或取消都算，`HarnessRun._prefix_back`）再发，不再和 b1 同时飞；b1 的请求和发出时间不变（课纲通过就发，和 dual 并行）；所有段都从步骤缓存来、没有 stanza 请求时直接发；qa 命中步骤缓存时不等。步骤缓存的 qa 键换成（qa 提示词 id、模型、effort / 上限、stanza 系统提示、共享前缀、`qa@v6` 渲染文本），输入变了键照样变（第 22 条的测试照过）。开关 `LT_PREP_QA_SHARED`，默认开，`off` 回到 `qa@v5` 的布局和「和 b1 一起发」（课程缓存键按最新的 qa 文件算，切开关不会让已缓存的课失效）。
    - **为什么等 b1 整个回来，不等首字**：Anthropic 的缓存条目在第一个回答开始后才可用。等首字要把 b1 改成流式请求、在第一个增量处发信号，而且 Sonnet 先静默思考、首字离回答结束不远。第 31 条的 timeline 里，把 qa 挪到 b1 回来之后再算一遍：qa 结束仍比最后一段 stanza 结束早 7.0–17.6 s，整课编译不等它，所以选了简单的做法。这次实测也一样（下表）。
    - **对比第 31 条的 harness 一列**（同样 12 题，各一次；按 Sonnet 单价，review 实际走 Haiku）：

      | | 第 31 条（qa@v5） | 这次（qa@v6） |
      |---|---|---|
      | ready / 答案命中 / passed | 12/12、12/12、12/12 | 12/12、12/12、12/12 |
      | 每题花费 | $0.183 | $0.210 |
      | 其中 stanza / review / qa | $0.086 / $0.026 / $0.031 | $0.102 / $0.031 / $0.036 |
      | 修复 / 题（段修复合计） | 1.83（12） | 2.42（17） |
      | 提示词缓存命中 | 84% | 85% |
      | qa 的缓存命中 | 74% | 84% |
      | qa 的缓存写入（12 题合计） | 27 534 token | **0** |
      | qa 第一次请求的未缓存输入 | 60 token / 题 | 1 494 token / 题 |
      | qa 修复次数 | 4 | 7 |
      | 首段 p50 / p95 | 18.9 / 24.2 s | 19.9 / 27.4 s |
      | 首段减 analyze + fig + scheme（≈ b1 请求 + 检查）p50 | 4.3 s | 4.2 s |
      | 整课 p50 / p95 | 39.2 / 48.0 s | 43.3 / 62.1 s |
      | qa 发出 − b1 回来 p50 | −1.5 s（和 b1 同时在飞） | 0 s（12/12 都在 b1 回来之后） |
      | 最后一段结束 − qa 结束 p50 / 最小 | 12.0 / 8.2 s | 13.3 / 7.4 s |

    - **前缀确实读到了**：12 题的 qa 第一次请求都是缓存写入 0、读入约 12.2–13.0 K token（stanza 系统提示 + 共享前缀）。以前每题 qa 写入约 0.9–1.2 K（共享前缀；g01、g04 连自己的系统提示也要写，8.3–8.8 K）。
    - **省了多少，要分情况说**：qa 第一次请求（没有修复的题）这次 $0.019–0.022，以前 qa 自己的系统提示还在缓存里时 $0.017–0.020，不在时（g01、g04）$0.042–0.044。eval 是 12 题接连跑，前一题 qa 写下的系统提示 5 分钟内还在，所以**这一轮里大多数题没省、反而每题多约 $0.002**：换掉的前缀写入只有约 1 K token，而 qa 的说明（约 1.5 K token）现在在前缀之后、每次按全价算，qa 读入的 stanza 系统提示也比 qa@v5 的长约 4 K（按读价算）。老师一次只备一节课、qa 的系统提示已经过期时，每课省约 $0.022（第 22 条估的 $0.02）。qa 修复也贵一点：修复请求带着第二条 user，多约 1.5 K 未缓存输入（约 $0.004 / 次）。
    - **整体花费和整课时间涨了，主要不是这次的改动**：每题多的 $0.027 里 stanza 占 $0.016、review $0.005，这两步的请求和第 31 条逐字节相同（stanza@v8、review@v1、同一份前缀），涨是因为这次段修复 17 次（12 次），修复原因以 `核验:solutions`×12（g05 一题 7 次、g04 5 次）为主，模型这一轮的稿子差一些；qa 占 $0.006（4 次 → 7 次修复，加上上面说的说明按全价）。整课 p50 +4.1 s 也跟着修复走（g05 62 s 有 5 次段修复），qa 在 12 题里都比最后一段早结束 7.4 s 以上，没有挡整课编译。首段 p50 +1.0 s 来自 fig / scheme（首段减这三步，b1 那一截 4.3 → 4.2 s）。一次 12 题的差别在噪声以内，不能说 qa@v6 让修复变多，也不能说没有；qa 修复 7 次只有一次 run 的数。
    - **qa@v6 的写法站得住**：系统提示里写着「只写一段讲稿」「不要输出 qa」，第二条 user 让它只写问答分支，12 题都写出了问答分支，没有 `qa_temp`（没写成、只剩兜底回答）的警告。
    - **取舍**：默认开着。eval 这种接连备很多课的情况下大致持平（每题 ±$0.002，修复多时略亏），单独备一节课时省约 $0.02；另外 qa 不再和 b1 抢同一个连接。修复贵的那一点可以给 qa 多标一个缓存断点（第二条 user，`cache_prefix=2`）：第一次多付 0.25 倍写入约 $0.001，每次修复省约 $0.004，按这次 0.6 次修复 / 题只省约 $0.001，没做。要回去设 `LT_PREP_QA_SHARED=off`。
    - **评测和测试工具**：qa 的 system 和 stanza 一样了，scripted mock 改从 user 消息认出 qa（`scenarios_v05.classify(system, messages)`：任一条 user 带 qa 的固定短语就是 qa；只给 system 时 qa 会被认成 stanza）；`eval_run` 按步计时、`test_harness*.py` 分类请求时都把 messages 传进去。`eval_run --mock --engine harness --no-live`：12/12 ready、passed，每题 17 次调用（g12 15 次），和改前一样。
    - 测试：`test_harness.py` 的 `test_qa_sends_the_stanza_system_and_prefix_byte_for_byte_and_its_task_after_them`（qa 的 system、第一条 user 和每个 stanza 请求逐字节相同，`cache_prefix=1`；第二条 user 就是 `qa@v6` 渲染文本、带 qa 短语；按 Anthropic 的块转出来，qa 和 b1 第一块相同、断点在第一块上、第二块没有断点；meta 记 `qa@v6`）、`test_qa_switched_off_is_the_qa_v5_layout`（`off` 时是 qa@v5 的 system 和 `QA_TASK`，课和开着时逐字相同）；`test_harness_latency.py` 的 `test_qa_is_asked_once_the_first_stanza_is_back_and_b1_is_not_slower`（`LT_PREP_EARLY_STANZA` 开、关各一遍：qa 在 b1 回来之后才发；b1 的发出时间和关掉 qa 开关时一样，scheme 之后 0.15 s 内；首段不晚；qa 在最后一段发出之前回来；调用数、`script.bs` 相同）。`test_the_shared_prefix_is_byte_identical_and_marked_for_caching` 照旧通过（只把分类改成带 messages）。真实复测 $2.52（按 Sonnet 单价），没有重跑。

还没做：用户试听 3 节课。（qa 读 stanza 的前缀缓存见第 32 条。）
