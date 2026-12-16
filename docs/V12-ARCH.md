# v1.2 架构：备课时检索同类例课（exemplar-lesson retrieval for prep）

日期：2026-12-16。基线：v1.1 设计之后的工作树（[`docs/V11-ARCH.md`](V11-ARCH.md)）、备课 harness 第 32 条之后的状态（[`docs/PREP-HARNESS.md`](PREP-HARNESS.md) §11）。名字沿用 [`docs/GLOSSARY-V05.md`](GLOSSARY-V05.md)、V09-ARCH §11、V10-ARCH §11；本文新增的名字集中在 §13，正文第一次出现时加反引号。本文只是设计，没有改代码。

背景：今天备一道新题，写课模型看到的「例子」是按图种固定的一节手写课（`prompts.example()`：精确档 `KIND_EXAMPLE` 五种图各一节 p01–p06，通用档一律 `GENERAL_EXAMPLE` 的 p08 / p09）。通用档的十二道评测题，数列、不等式、概率计数、三角恒等全都看同一节 p08。库里已经有备好、通过编译和核验的课，其中不少和新题同章节、同方法。用户要的是：备新题时从本机库里取 1–2 节**同类、已验证**的课给模型当范例（放在手写例子旁边），目标是首轮通过率更高、修复轮更少、花费和延迟更低、讲法结构更好，并且**能量出来**。

依据（为核对现状读过的代码与数据；下文「现状」只写这些地方能看到的事实）：

- 备课：`prep/prompts/__init__.py`（只读：`prompt`、`example`、`_cut_figs`、`guess_kind`、`_KIND_WORDS`、`KIND_EXAMPLE`、`GENERAL_EXAMPLE`、`MARKERS`）、`prep/prompts/README.md` 与各 `*.v*.md` 的头部、`prep/pipeline.py`（`CACHE_PROMPTS`、`HARNESS_PROMPTS`、`prompt_digests`、`lesson_key`、`reusable_lesson`、`remember_lesson`、`_prepare_streamed`）、`prep/generate.py`（`_Job.fig_request`、`write_scheme`、`write_unknown`、`general_script`、`_problem_block`、`repair_request`）、`prep/stream.py`（`write_streamed`、`general_streamed`）、`prep/harness/{pipeline,stanza,qa,cache}.py`、`prep/runner.py`（`cache_key`、`cached`、`request`、`start`）。
- 题库：`library/{tags,dedup,search,db}.py`、`library/migrations/0001–0004`、`library/topics/math.json`；`modelport/replay.py` 的 `text_similarity`、`problem_key`。
- 评测：`fixtures/tools/eval_run.py`、`fixtures/eval/general/g01–g12.case`、`.results/eval-2026-12-13-13.json` 与 `.results/eval-2026-12-14.json`（只读数字：每题花费、各步修复次数、timeline 里的段数）。
- 本机课包 `data/lessons/*/{meta.json,card.json,script.bs}`：只读元数据、脚本的段结构和字数（没有读学习者库、会话库、设置）。
- 离线探针（scratchpad 里的一次性脚本，不进仓库）：十二道评测题的 `guess_kind`、`tags.rule_tags`、两两 `text_similarity`；四节本机真实课的 fig 部分与各段字数。

约束（仓库规则）：`services/tutor/tutor/prep/prompts/__init__.py` 一个字节都不改（sha256 前 16 位 `714c68c6afc39cb7` 在每个课程缓存键里）；已有课程的缓存键不变；新提示词文字只放新的 `.md` 文件和新模块；不加依赖（`numpy` 已在，向量模型不引入）；名表 0 命中；测试只用 mock；任何学习者数据都不进写课模型的输入（V10-ARCH 决定 1 的守则照旧）。

---

## 0 决定

1. **例课放在手写例子旁边，不替换它。** 手写例子留在 system 里（每节课、每种图逐字节相同，跨课的提示词缓存照旧命中）；例课是 user 消息里新加的一块 `<exemplars>`，只在检索到时出现（§6）。「替换」作为以后的一个实验臂，本版不做。
2. **第一版只给 stanza 和 qa 用，fig / scheme 的例课块做好但缺省关。** 实测修复轮的大头在 stanza（两轮整套 12 题：stanza 12 / 17 次，qa 4 / 7 次，scheme 4 / 3 次，fig 2 / 2 次，§2.4），预算只够量这一处；fig / scheme 的块由开关 `LT_PREP_EXEMPLARS=all` 打开，等有精确档的评测再定（§10.7）。
3. **检索是确定性的打分，不用向量。** 信号：图种（卡片的 `figure`，没有卡片时用题目关键词，猜不到就不算）、考点（`tags.rule_tags` 的叶子与章节）、方法词（卡片 `parts[].methods`、课纲标题里的方法词表）、题型、字面相似度（`text_similarity`），fig 写完以后再加模型层语句签名（`ops`：`solid cube`、`line_line`、`func`、`value`、`binom`…）做第二段重排（§3）。向量检索留接口，不做。
4. **只有干净的课能当例课。** 完整的 `ready` 课、用当前编译器重编 0 错误 0 条 `[讲法]`、通用档未核验 ≤ 10% 且双路一致、不是自己、不是同题或近似题（`problem_key` 相同或 `text_similarity` ≥ 0.85）、来源是题库题或评测例课包（不是聊天里上传的照片）、例课链深度 ≤ 1、老师没有禁用；老师可以置顶。**学习者的任何信号（自评、检查题结果、提问）都不参与**（§4）。
5. **裁剪按字数预算，整段取。** stanza 块：一节例课的题目（≤ 200 字）+ 头部和 fig 块 + 按顺序整段取讲稿（跳过含未核验块的段）+ 至多两条非保留的 qa，合计 ≤ 3 000 字（约 2 000 token），少于两段讲稿就不用这节课。fig 块 ≤ 1 200 字、课纲提纲块 ≤ 600 字（§5）。
6. **新提示词名 `exemplar`，文件 `exemplar.v1.md`。** 不给 `fig` / `scheme` / `stanza` / `qa` 加新版本：`prompt(name)` 和 `prompt_digests()` 都取最新文件，加一个 `stanza.v9.md` 会让所有课的缓存键一起变。`exemplar` 不在 `CACHE_PROMPTS` / `HARNESS_PROMPTS` 里，只有用了例课的课，键里才有它的摘要（§6.4）。
7. **缓存键记下用了哪几节例课，查缓存时用课包里记下的那一组重算。** 新键 = 今天的键 + `{"exemplars": {prompt, digest, cut, picks: [[step, lesson_id, script_sha16], …]}}`；没有例课时键与 v1.1 逐字节相同。查缓存不重新检索：课包的 `cache.json` 记着当时的 picks，用它重算键，所以库里后来多了更像的课也不会让已备好的课失效（§7）。
8. **冷启动与今天逐字节相同。** 开关关、索引为空、没有过门槛的候选：每个模型请求、`lesson_key`、同样模型回答下的 `script.bs` 都与 v1.1 相同（§8）。开关在各包做完、实验之前缺省 `off`。
9. **索引放进 `library.db`（迁移 0005），评测用文件夹例课包。** `exemplars` 是派生表（`python -m tutor.library exemplars reindex` 随时重建），`exemplar_marks` 存老师的置顶 / 禁用。备课只通过 `ExemplarSource` 接口取例课：应用里是 `LibraryExemplars`，评测和测试里是 `FolderExemplars`（§9）。
10. **用「上游冻结」的配对实验量效果。** 8 道题（四个章节各两道互为例课），对照与例课两臂共用同一份 analyze / fig / scheme / dual 回答（回答缓存重放），只有 stanza / qa 不同；顺序 对照–例课–例课–对照，各两轮。按 eval 的 Sonnet 单价估约 **$5.0**，分两段跑，第一段 $2.7 之后看结果再决定跑不跑第二段。百炼不用（§10）。

---

## 1 范围

| 做 | 不做（v1.2） |
|---|---|
| 例课索引（派生表）、资格检查、确定性检索、按步裁剪、`exemplar.v1.md` | 向量 / 嵌入检索（留 `ExemplarScorer` 接口） |
| stanza / qa 共享前缀里的例课块（缺省方案） | 用例课替换 system 里的手写例子 |
| fig / scheme 的例课块（开关 `all`，缺省关） | 旧管道（`LT_PREP_ENGINE=legacy`）的例课 |
| 缓存键带 picks、按课包记录查缓存、`meta.json` 的 `exemplars` 记录 | 例课被禁用后自动重备依赖它的课（只列出，§9.4） |
| 课包多写 `scheme.json`（以后的例课提纲和方法词用） | 现场回答（answerer）用例课 |
| 老师置顶 / 禁用（命令行） | 网页上的置顶 / 禁用按钮（WP12-9，可选） |
| eval 的回答缓存重放、逐段首轮通过率、照搬比例、配对比较脚本 | 用学习者数据挑例课或排序 |

---

## 2 现状

### 2.1 提示词与例子怎么拼

- 文件 `<name>.v<n>.md`，`_FILE = ^([a-z]+)\.v(\d+)\.md$`（名字只能是小写字母）。`prompt(name)` 缺省取**最新**版本；`prompt(name, n)` 读指定版本；头部 `inputs` 与正文占位必须一致。
- `example(examples_dir, kind, figs_only)`：精确档按 `KIND_EXAMPLE` 取 `fixtures/scripts/p0x.bs`，通用档按 `GENERAL_EXAMPLE` 取 p08（calc）/ p09（line1d），去掉 `#` 注释；`figs_only` 只留头部和 fig 块。
- fig 的例子按 `_Job.guess()` 选：卡片的 `figure` 在两张表里就用它，否则 `guess_kind(problem)`；`guess_kind` 什么都没猜到时返回 `solid3d`。
- stanza 请求（`harness/stanza.py`）：① system = `stanza@v8` 渲染（规则、速查、完整例子），同一档同一种图的每节课逐字节相同；② 第一条 user = `shared_prefix(head, fig_src, tier, results, scheme, extra)`，一节课内所有 stanza 请求、修复、qa 请求逐字节相同，`cache_prefix=1` 标在 ① ② 上；③ 第二条 user 是本段任务。qa（`qa@v6`）发同一个 system 和同一个 ②，自己的说明在第二条 user。`HarnessRun._unit_key` 为步骤缓存另算一次 `shared_prefix`（课纲截到本段）。
- fig 请求的 user = `head + card_block(card) + 任务句`；scheme 请求的 user = `head + card_block + <model_layer> + <kernel_facts> …`；dual（第二路读题）、analyze、review、live 各有自己的输入。修复请求 `repair_request` 原样带上第一条 user。

### 2.2 缓存键

- `prompt_digests(names)`：每个名字的**最新文件**的 sha256 前 16 位，外加 `prompts/__init__.py`。
- `lesson_key`：题目（规整后的文字或材料 sha256）+ `prompt_digests(CACHE_PROMPTS [+ HARNESS_PROMPTS])` + writer / vision 模型名 + harness 的引擎与 analyze 设置。`live`、`memory` 不在名单里，所以 v1.0 / v1.1 加 `live.v3.md`、`live.v4.md`、`memory.v1.md` 都没有改变任何课的键。
- 课程缓存按课的 id（文件夹）查：`cache.json` 的 `key` 等于请求算出的键、有 `lesson.json`、没有 `job.json` 就命中。`runner.request` 在开始备课**之前**算键。
- 回答缓存（`ProviderModel.cache_dir`）按请求全文；步骤缓存（`harness/cache.py`）的 stanza / qa 键包含 system 和共享前缀。eval 的 `--real` 不开任何缓存。

### 2.3 题库与课包里有什么

- `questions`：`text`、`qtype`、`qkey`、`has_figure`、`lesson_id`、难度；`tags`：考点叶子（`rule` / `card` / `model` / `user` 四种来源，老师删掉的记 weight 0）；`similar`：同题（`same`，同 `qkey` 且题图一致）与近似题（`near`，`text_similarity` ≥ 0.85）。`tags.rule_tags(subject, text)` 和 `dedup.minhash` 都能直接算一段文字，不必入库。
- `topics/math.json` 的叶子有 `id`（`math.seq.arith`）、`name`、`aliases`、`rules`，有的有 `kinds`。
- 课包：`meta.json`（`tier`、`fallback_from`、`vet`、`dual`、`attempts`、`prompts`、`engine`、`harness.card` 的计数、`teaching.cross_repeat`、`calls`）、`card.json`（`givens`、`parts[].methods`、`quantities`、`figure`）、`review.json`、`script.bs`、`lesson.json`（每块的已核验 / 未核验标记）、`material.json`（`summary`）。**课纲不落盘**（只在内存里）。
- 本机 `data/lessons` 52 个目录，29 个有 `meta.json`，其中真实模型写的约 16 节、多数是精确档立体几何；其余是 replay 夹具。通用档的真实课很少，所以通用档的评测必须自带例课包（§10）。

### 2.4 评测里看到的数（harness，Sonnet 写课、Haiku 做 analyze / review）

| | eval-2026-12-13-13（qa@v5） | eval-2026-12-14（qa@v6） |
|---|---|---|
| 12 题修复合计 fig / scheme / stanza / qa | 2 / 4 / 12 / 4 | 2 / 3 / 17 / 7 |
| 每题花费 | $0.183 | $0.210（stanza $0.102、qa $0.036、review $0.031） |
| §10 选的 8 题：stanza 段数 / 修过的段 / 首轮通过率 | 43 / 5 / 88% | 44 / 11 / 75% |
| §10 选的 8 题：花费 | $1.46 | $1.78 |

同样的提示词，两轮之间 stanza 首轮通过率差 13 个点：**一轮 8 题量不出中等大小的效果**，这决定了 §10 的设计。

### 2.5 离线探针（十二道评测题，没有模型调用）

- `guess_kind`：g08（排列）和 g10–g12（三角）落到缺省的 `solid3d`；十二题的卡片 `figure` 都对（calc / line1d）。所以没有卡片时图种信号只在关键词真的命中时才算。
- `rule_tags`：g01 `math.seq.arith`、g02 `math.seq.geom`、g04 / g05 `math.ineq.quad`、g06 `math.ineq.abs`、g08 `math.comb.perm`、g09 `math.prob.classical`、g10 `math.trig.identity`、g11 `math.trig.sumdiff`；g07、g12 一个都没有，g03 多出一个 `math.comb.binom`。所以考点要按章节放宽，并且要有方法词和字面相似度兜底。
- 两两字面相似度最高 0.70（g04–g05）、0.61（g01–g02），都低于近似题门槛 0.85：同章节的兄弟题不会被当成近似题排除。
- 本机四节真实课：整份脚本 2.8–3.8 K 字，头部 + fig 块 0.2–0.45 K 字，每段讲稿 0.25–0.55 K 字。一节课去掉 qa 约 2.5 K 字，所以 3 000 字的预算大多能放下整节课的讲稿。

---

## 3 检索信号与打分

### 3.1 新题这一侧（fig 之前就有）

| 特征 | 来源 | 没有时 |
|---|---|---|
| `kind` 图种 | 卡片 `figure`；没有卡片时按 `prompts._KIND_WORDS`（只读）找关键词，真的命中才算 | None，不计分 |
| `topics` 考点叶子与权重 | `tags.rule_tags(subject, problem)`（subject 用 `meta.detect_subject`，猜不到为 None）；题目在题库里时并上 `tags` 表里老师加的（weight 1）、减去老师删的 | 空 |
| `chapters` 章节 | 叶子 id 去掉最后一段（`math.seq.arith` → `math.seq`） | 空 |
| `methods` 方法词 | 卡片 `parts[].methods`（规整：NFKC、去空白）；题目文字里命中 `METHOD_WORDS` 的词 | 空 |
| `qtype` 题型 | `meta.guess_qtype(problem)` | `other` |
| `text` | 规整后的题目文字（前 1 500 字） | — |

### 3.2 例课这一侧（建索引时算好）

同样的六项（题目文字取题库题的 `text`，评测包取 case 的题目），另加：`tier`；`kinds`（`script.bs` 里全部 `fig X <kind>`）；`ops`（fig 块里每行的头词和用到的度量 / 构造名，如 `solid cube`、`line_line`、`len`、`parallel`、`func`、`value`、`binom`、`solve`）；`methods` 还并上 `scheme.json` 各段标题和 brief、`script.bs` 段标题里命中 `METHOD_WORDS` 的词；质量项（§4）；`depth`、`uses`。

`METHOD_WORDS` 是新模块里的一张手写词表（约 40 个，高中常用的方法名：捆绑法、插空法、列举、分类讨论、配方、数轴、穿根、弦化切、错位相减、裂项、平移、建系、向量法、等体积、展开图、二项分布、换元、判别式…），改它算检索版本变化（`RETRIEVER` 加一）。

### 3.3 打分

候选先过硬条件：资格（§4）、档位相容（见 3.4）、不是自己、不是同题 / 近似题。分数：

| 项 | 分 |
|---|---|
| 图种相同（`kind` 在例课 `kinds` 里） | +4 |
| 考点叶子重合：Σ min(w, w′) | ×3 |
| 章节相同（至少一个） | +1 |
| 方法词重合个数（至多 3） | ×2 |
| 题型相同 | +1 |
| 字面相似度 s（< 0.85） | +2·s |
| 置顶 | +2 |
| 质量：所有步一次通过 +0.5；review 没有意见 +0.25 | ≤ +0.75 |

门槛：分数 ≥ 4，**并且**考点叶子、章节、方法词三者至少有一项重合（只靠图种相同不够：十二道通用档题图种全是 calc）。排序：分数降序 → `uses` 升序（少用过的优先，防一节课垄断）→ `lesson_id` 升序。打分只用整数和固定小数，结果与机器无关。

### 3.4 两段检索

- **第一段（analyze 之后、fig 之前）**：用 3.1 的特征打分，取前 4 名作候选表。fig 块（开关 `all`）用第 1 名，课纲提纲块用前 2 名。档位相容：新题 `kind` 是模板图时只要精确档例课，是 calc / line1d 时只要通用档例课，不知道时两档都要。
- **第二段（fig 通过、档位已定，建 `HarnessRun` 时）**：只留和本课档位相同、`kinds` 有交集的候选，加 `ops` 的 Jaccard ×4 重排，取第 1 名给 stanza 块。候选表里没有合格的就用实际的 `kind` 和 `ops` 再检索一次（确定性，几毫秒）。fig 失败转通用档、或 `!unsupported` 的课同样走第二段。
- 两段都没有结果就不加任何块。记录（§7.4）写明每一步用了哪节课、分数多少、候选几个。

### 3.5 以后的向量检索

`ExemplarScorer` 是一个函数接口 `(query, candidate) -> float`，缺省就是上表。以后要加向量相似度，向量存在索引表里、带上向量模型的 id，**缓存键仍只记 picks**，所以向量本身的浮点差异不影响课程缓存的可复现。需要外部嵌入接口（要花钱）或本地模型（要下载、加依赖），本版都不做。

---

## 4 哪些课能当例课

建索引时逐条检查，不过的记 `state = skip` 和原因码（`why`），`exemplars list --skipped` 能看到。

| 条件 | 怎么判 | 原因码 |
|---|---|---|
| 完整的 ready 课 | 有 `lesson.json`、`script.bs`、`meta.json`、`cache.json`，没有 `job.json`；`complete_lesson` 为真 | `incomplete` |
| 真实模型写的 | `meta.model` 不是 replay / scripted / mock | `not_model` |
| 档位干净 | `tier` 是 exact 或 general；`fallback_from` 为空；warnings 里没有 `prep_tail`、`vet_cut`、`fig_fallback` | `fallback` |
| 通用档核验够好 | `dual == agree`；未核验块 ≤ 10% | `vet` |
| 当前编译器下仍然干净 | 用当前工具链重编 `script.bs`（严格模式）：0 个错误、0 条 `[讲法]`、`teaching.cross_repeat == 0`；记 `toolchain` 摘要（board-script、kernel 源文件的 sha256 前 16 位），摘要变了的行检索时当作过期、后台重查 | `stale` / `recompile` |
| 讲法是现在的写法 | 写课提示词不早于 `fig@v5`、`stanza@v6`（旧管道 `script@v7`），即「先写后说」以后 | `old_prompts` |
| 来源可以用 | 题库题的课（`questions.lesson_id`），或评测 / 夹具例课包；聊天里上传的照片、PDF 备的课不用（照片里可能有手写和名字） | `source` |
| 例课链不太深 | `depth` = 1 + 它用过的例课的最大 `depth`（没用例课是 0）；只收 `depth ≤ 1`；老师置顶的课 `depth` 记 0 | `depth` |
| 老师没禁用 | `exemplar_marks.mark != ban` | `banned` |
| 放得下 | §5 的裁剪至少留下两段讲稿 | `too_long` |

检索时另外排除（与新题有关，所以不进索引）：课的 id 等于正在备的课（`force` 重备时它自己就是最像的）；`problem_key` 相同；`text_similarity` ≥ `dedup.NEAR_MIN`（0.85）。

**学习者数据一概不用**：自评「听懂了」、检查题对错、提问、播放记录都在 `learner.db` / `sessions.db`，索引构建和检索都不打开这两个库（有测试，§11 WP12-3）。老师的置顶 / 禁用是内容策展，不是学习者数据。review 的意见来自 task 模型，可以当质量项。

---

## 5 裁剪与预算

字数按 `len(str)` 算（与 provider 估 token 时的 字数 / 1.5 一致），全部是确定性的切法；`CUT = "c1"`，改切法就加一。

| 块 | 给谁 | 内容 | 上限 |
|---|---|---|---|
| `<exemplars>` stanza 块 | 每个 stanza 请求（含修复）和 qa 请求的共享前缀 | 1 节例课：题目（≤ 200 字，超出截断加「…」）→ 头部（`lesson`、`use`、`tier`、`aim`）和 fig 块 → 讲稿按顺序整段取，跳过含未核验块的段，到预算为止 → 至多 2 条非保留 qa（不取 `_fallback` / `_filler`） | 3 000 字；少于 2 段讲稿就不用 |
| fig 块（`all`） | fig 请求（含修复） | 1 节例课：题目 + 头部 + fig 块（同 `figs_only` 的切法，在新模块里重写，不调用私有的 `_cut_figs`） | 1 200 字 |
| 提纲块（`all`） | scheme 请求（含修复） | 1–2 节例课：题目 + 各段的段标题（`stanza b2 思路：…`），有 `scheme.json` 时加每段的 role | 600 字 |

所有块都去掉 `#` 注释；锚点、标签、名字原样保留（例子里的锚点只对例题有效，提示词里说明，§6.2）。dual、analyze、review、live 的请求都不加块。

**花费估算**（Sonnet：输入 $3、缓存写 $3.75、缓存读 $0.30、输出 $15 每百万 token；按 字数 / 1.5 估）：stanza 块约 2 000 token，写一次 $0.0075，被约 9 次请求（6 段 + 1.5 次段修复 + qa + qa 修复）读到 $0.0054，合计约 **$0.013 / 课**（默认方案）；开 `all` 再加 fig 约 $0.0026、scheme 约 $0.0013。一次段修复约 $0.03（输出占大头），所以**每课少 0.5 次修复就回本**；今天约 2.4 次 / 课。

---

## 6 接进提示词

### 6.1 不动 `prompts/__init__.py`

新代码只**读**它：`prompt()`、`MARKERS`、`_KIND_WORDS`、`KIND_EXAMPLE`、`TEMPLATE_KINDS`（`generate.py`）。切 fig 块的几行在新模块里重写。测试断言文件 sha256 前 16 位仍是 `714c68c6afc39cb7`。

### 6.2 新文件 `prep/prompts/exemplar.v1.md`

```
---
name: exemplar
version: 1
role: lesson_writer
inputs: [lessons]
---
```

正文要点（中文，渲染后整块就是 `<exemplars>…</exemplars>`）：

- 下面是**另一道同类题**已经备好、通过了全部检查的一节课（节选）。只学它怎么拆段、每段写什么、板上的式子怎么一步一步写、什么时候提问；
- 题目不同：例课里的数、字母、锚点（`D1.q…`）、`#标签`、槽位、结论都**属于例题**，一个也不能搬进这节课；这节课的数只能来自本题题目和内核事实表；
- 和这节课的课纲不一致时，以课纲为准；例课的段数、长短不是要求；
- `{{lessons}}`：每节例课一段 `<exemplar n="1">`，里面依次是 `<exemplar_problem>`、`<exemplar_script>`。

不加固定短语：例课块不是独立的请求，scripted mock 仍按 system 的 `MARKERS` 和 user 里 qa 的短语分类。测试断言渲染后的块里**不含任何** `MARKERS` 的值（否则 qa 的分类会错，PREP-HARNESS §11 第 32 条）。fig、提纲两种块用同一个文件，`lessons` 的内容不同；块的开头一句由代码按步骤选（「下面是同类题的模型层」/「下面是同类题的分段」），写在新模块里，不在 `.md` 里——这句话进请求全文，改它要改 `CUT`。

### 6.3 插在哪

| 请求 | 位置 | 改的代码 |
|---|---|---|
| stanza、qa（默认方案） | 第一条 user 的最前面：`<exemplars>…</exemplars>\n\n` + 原来的共享前缀 | `harness/stanza.shared_prefix` 加参数 `exemplars: str = ""`；`HarnessRun._request` 与 `_unit_key` 都传同一个 `self.exemplars`（两处必须一致，否则步骤缓存键与请求不符） |
| fig（`all`） | `head + card_block` 之后、任务句之前 | `generate._Job` 加字段 `exemplar_fig: str = ""`，`fig_request` 拼进去；harness 第 5 阶段的通用档 fig 请求（`harness/general.py`）同样 |
| scheme（`all`） | `head + card_block` 之后、`<model_layer>` 之前 | `generate.write_scheme` 读 `job.exemplar_outline` |

放在共享前缀**最前面**是常见的 few-shot 顺序（先看例子再看本题），并且整块在 `cache_prefix=1` 的范围里：一节课内只写一次缓存、其余全是缓存读。system 一个字节不变，跨课的 system 缓存照旧。

### 6.4 `prompt()` 的版本与已有的键

- 如果把例课写进 `stanza.v9.md`：`prompt("stanza")` 自动取 v9，`prompt_digests` 里 `stanza@v8` 变成 `stanza@v9`，**所有** harness 课的键都变（缓存全部落空），回答缓存也全部落空；而且没有例课时也得用 v9 渲染，冷启动就不再逐字节相同。所以不这样做。
- `exemplar` 是新名字，不在 `CACHE_PROMPTS` / `HARNESS_PROMPTS`：`prompt_digests()` 的缺省输出不变 → 没用例课的课、以前备的所有课，键都不变。
- 代码用 `prompt("exemplar")`（最新版）。以后加 `exemplar.v2.md` 只改变**用了例课**的课的键（查缓存时用课包里记的 picks 重算，摘要换了就不命中、重备），和改其他写课提示词的语义一致。
- `prompts/README.md` 的表里加一行 `exemplar@v1`（WP12-4）。

---

## 7 缓存键与可复现

### 7.1 键里多什么

`lesson_key(model, *, text, material_sha, engine, exemplars=None)`：`exemplars` 为 None 或 picks 为空时与 v1.1 逐字节相同；否则 `basis["exemplars"]`：

```json
{"prompt": "exemplar@v1", "digest": "<exemplar.v1.md 的 sha256 前 16 位>", "cut": "c1",
 "picks": [["stanza", "l1603ba0cf9", "<script.bs 的 sha256 前 16 位>"], ["fig", "…", "…"]]}
```

picks 按步骤固定顺序（fig、outline、stanza）再按名次排列。检索版本（`RETRIEVER`）和索引摘要不进键：键描述的是「请求里放了什么」，picks + 例课脚本摘要 + 切法 + 提示词摘要已经决定了块的全文。

### 7.2 查缓存不重新检索

- `runner.cache_key` 照旧在备课前算**基础键**（不带例课）。`runner.cached` 认两种：`cache.json` 的 `key` 等于基础键（以前的课、没用例课的课）；或者 `cache.json` 里有 `exemplars` 记录，并且用这份记录重算的键等于 `key`（新函数 `pipeline.stored_key(folder, model, text, sha, engine)`）。
- 所以：库里后来多了更像的例课、某节例课被重备（脚本变了）或被禁用，都**不会**让已经备好的课失效；只有题目、写课提示词（含 `exemplar.v*.md`）、模型、切法变了才失效——和今天一样。
- 开关从开切到关，用过例课的课照样命中（课本身没有问题）；要重备用 `force`。
- 备完以后，`runner` 的 `done` 用这次实际的 picks（`meta.json` 的 `exemplars.picks`）算**最终键**交给 `remember_lesson`，`cache.json` 写 `{"key": 最终键, "exemplars": {…picks…}}`。`job.json` 里仍存基础键（中断后续跑时重新检索，结果按 §3 是确定的）。

### 7.3 其余两层缓存

- 回答缓存按请求全文：同一组 picks、同样的例课脚本 → 请求逐字节相同 → 重放。例课脚本变了 → 块变了 → 不会读到旧回答。
- 步骤缓存：stanza / qa 键里本来就有共享前缀，例课块在前缀里，自动区分。测试断言 `_unit_key` 与实际请求用的是同一个块。

### 7.4 `meta.json` 的记录（只有 id 和数，没有文字）

```json
"exemplars": {"state": "used", "mode": "stanza", "retriever": "r1", "cut": "c1", "prompt": "exemplar@v1",
  "index": "<候选集摘要 16 位>", "candidates": 7, "depth": 1,
  "picks": {"stanza": [{"id": "l1603ba0cf9", "sha": "…", "score": 13.4, "chars": 2612}], "fig": [], "outline": []}}
```

`state`：`off`（开关关，不写这个字段）、`empty`（索引空）、`none`（没有过门槛的）、`used`。日志只写状态、个数、分数、字数。

### 7.5 可复现

检索是 (题目文字, 卡片, 卡片之后的 fig, 索引快照) 的纯函数：整数 / 固定小数打分、确定的排序、没有随机数和时间。卡片和 fig 来自模型，但会进回答缓存，重放时相同。`exemplar_probe.py`（§10.5）能对任意题目离线打印检索结果，用来复核。

---

## 8 冷启动

| 情况 | 请求 | `lesson_key` | `script.bs`（同样的模型回答） | `meta.json` |
|---|---|---|---|---|
| `LT_PREP_EXEMPLARS=off`（各包做完、实验之前的缺省） | 与 v1.1 逐字节相同 | 相同 | 相同 | 相同 |
| 开着、索引为空 / 没有过门槛的候选 | 相同 | 相同 | 相同 | 多 `exemplars.state = empty / none` |
| 旧管道（legacy）或 harness 崩溃后回到旧管道 | 相同（不检索） | 相同 | 相同 | 不写 `exemplars` |

测试（WP12-7）：同一个 scripted mock 场景，`off`、空索引、有索引但门槛挡住三种情况下，记录全部请求，逐字节比对；`prompt_digests()` 的输出、`lesson_key` 回归用例、`__init__.py` 摘要都不变。

---

## 9 索引与题库

### 9.1 表（`library/migrations/0005_exemplars.sql`）

- `exemplars`（派生，可整表重建）：`lesson_id` 主键、`state`（ok / skip）、`why`、`question_id`、`tier`、`kinds`、`ops`、`topics`、`methods`（JSON）、`qtype`、`pkey`（`problem_key`）、`problem`（≤ 1 500 字，取题库题的文字）、`script_sha`、`chars`、`depth`、`uses`、`quality`、`toolchain`、`indexed_at`。
- `exemplar_marks`（不派生，reindex 不碰）：`lesson_id` 主键、`mark`（pin / ban）、`at`。

### 9.2 什么时候建

- 题库备课队列（`library/queue.py`）的任务以 `ready` 结束、课被记进课程缓存之后，后台 `exemplars.consider(lesson_id)`：读课包、重编、写一行（约 0.1–1 秒，不挡队列）。
- `python -m tutor.library exemplars reindex`：扫描所有挂在题目上的课，整表重建；`--check` 只报差异。启动时若 `toolchain` 摘要变了，后台重查标成过期的行。
- 题目的考点被老师改了（`set_user_tags`）只影响新题一侧的特征；例课一侧在下一次 reindex 时更新。

### 9.3 接口

- `prep/exemplars/source.py`：`ExemplarSource` 协议（`candidates(tier: str | None) -> list[ExemplarRow]`、`script(lesson_id) -> str`、`vet(lesson_id) -> dict[str, bool]`）；`FolderExemplars(path)` 从一个放着若干课包的文件夹即时建内存索引（同一套特征和资格检查，`source = pack`）。
- `library/exemplars.py`：`LibraryExemplars(db, lessons_dir)` 读 `exemplars` 表；建索引、`consider`、命令行。prep 不 import library（避免循环），由 `prep/wiring.py` 按设置注入到 `PrepDeps.exemplars`。

### 9.4 命令行（`python -m tutor.library exemplars …`）

`reindex [--check]`、`list [--skipped] [--topic math.seq]`、`show <lesson_id>`（特征、分数项、用过它的课数）、`pin <lesson_id>` / `ban <lesson_id>` / `unmark <lesson_id>`、`dependents <lesson_id>`（扫描 `data/lessons/*/meta.json` 的 picks，列出用它当过例课的课；`--forget` 删掉它们的 `cache.json`，下次打开时重备，要老师自己确认）、`stats`（每节例课被用的次数、前 5 节占的比例）。

---

## 10 离线实验

### 10.1 要回答的问题

在 stanza / qa 前缀里放一节同章节的例课，stanza 段首轮通过率是否提高、stanza + qa 修复是否减少，同时不让课变差、不多花钱、首段不变慢。

### 10.2 题与例课

- 8 道题，四个章节各取字面最接近的两道，互为例课（留一法）：数列 g01、g02（0.61）；不等式 g04、g05（0.70）；概率 g07、g09（古典概型 / 独立重复，都求概率）；三角 g10、g11（0.48）。
- 例课包 = 第 R0 轮（对照）备出的这 8 节课（`--keep`），用 `FolderExemplars` 按 §4 检查；检索 g01 时排除 g01 自己，自然会选到 g02。某节课没过资格检查，它的兄弟题在例课臂里就没有例课（如实报「覆盖」，不换题）。

### 10.3 设计：上游冻结、配对、对照–例课–例课–对照

| 轮 | 臂 | analyze / fig / scheme / dual | stanza / qa | 估价 |
|---|---|---|---|---|
| R0 | 对照 1 | 真实调用，写进回答缓存目录 | 真实调用 | 8 × $0.185 ≈ $1.48 |
| R1 | 例课 1（`--exemplar-steps stanza`） | 从回答缓存重放（请求逐字节相同，$0） | 真实调用 + 例课块 | 8 × ($0.138 + $0.013) ≈ $1.21 |
| R2 | 例课 2 | 重放 | 真实调用 + 例课块 | ≈ $1.21 |
| R3 | 对照 2 | 重放 | 真实调用（不读回答缓存） | 8 × $0.138 ≈ $1.10 |

- 两臂的课纲**完全相同**，差别只有例课块，课纲随机性（两轮之间最大的噪声来源）被拿掉了。
- review 两臂都关（`LT_PREP_REVIEW=off`，每课省约 $0.03），live 关（`--no-live`），analyze 开（卡片是检索信号，Haiku，很便宜）。
- 单价按 eval 的缺省（全按 Sonnet 算，analyze 实际走 Haiku，所以实付略低）。合计 **≈ $5.0**，余额约 $5.9。
- **分两段**：第一段 R0 + R1（≈ $2.7）。R1 有任何一课不是 ready / 答案没命中 / 没 passed，或每课花费比 R0 的同口径（stanza + qa）高 25% 以上，就停，不跑第二段。第一段实付超过 $2.9 也停。每轮用 `--budget-usd` 封顶（按估价累计，超过就不再开新题）。
- 不用百炼：harness 没有在千问写课上验证过，失败会淹没效果，而且不是生产用的模型。

### 10.4 指标（eval 记录，全部是数和代码，没有文字）

- **主指标**：stanza 段首轮通过率 = 没有修过的段 / 全部段（两轮合并，每臂约 88 段）；stanza + qa 修复次数 / 课。
- **护栏**：ready、答案命中、passed 每轮 8/8；未核验比例 ≤ 对照 + 3 个点；`[讲法]` 诊断合计 ≤ 对照 + 2；`2:number_unsourced` 不多于对照；每课 stanza + qa 花费 ≤ 对照 × 1.05；首段 p50 ≤ 对照 + 1.5 s；`copy_ratio`（课里 ≥ 8 字的讲稿分句与它的例课逐字相同的比例，按 `teaching._plain` 的读法）每课 ≤ 15%。
- **记录**：每课 picks、分数、块字数、覆盖（8 题里有几题真的用上了例课）、各段修复原因。
- **人工**：随便抽 4 对（同题两臂），盲看段落结构是否更好，三档打分，写进交接文档。

### 10.5 判定与能量出来的大小

- 对照两轮的历史数据（§2.4）：首轮通过率 75–88%。合并约 88 段时，首轮通过率提高 **10 个点**大约是 z ≈ 1.9（单侧 0.05 的边上）；配对去掉课纲噪声后实际会好一些。**小于 8 个点的效果，这点预算证明不了**，照实写。
- 通过（缺省改成 `stanza`）：合并首轮通过率 例课 − 对照 ≥ +8 个点，stanza + qa 修复 / 课不高于对照，护栏全过。
- 不确定（0 到 +8）：缺省保持 `off`，功能和记录留着，下次有预算再量。
- 有害（任一护栏不过）：保持 `off`，按修复原因和 `copy_ratio` 查原因。

### 10.6 只用 mock 的整条管道测试（WP12-7，CI 里跑，不花钱）

1. **冷启动**：§8 三种情况，scripted mock（`scenarios_v05`）的 g01 / g04 / g07 场景，请求全文逐字节等于 `off`。
2. **有例课**：`FolderExemplars` 指向一个测试包（夹具：用 `fixtures/scripts/p08.bs`、`p09.bs` 加一份合格的 `meta.json` / `cache.json` / `lesson.json` 拼成两节「备好的课」）：每个 stanza 请求和 qa 请求的第一条 user 以同一块 `<exemplars>` 开头、逐字节相同、`cache_prefix=1`；system 与 `off` 时逐字节相同；dual、analyze、review、live 请求里没有例课块；`stanza` 模式下 fig / scheme 请求与 `off` 相同，`all` 模式下多出各自的块；scripted mock 的分类结果不变；课照常 ready。
3. **键**：最终键 ≠ 基础键；同样输入两次结果相同；`cache.json` 记的 picks 重算等于 `key`；之后往包里加一节更像的课，`runner.cached` 仍命中；禁用那节例课仍命中；改 `exemplar.v1.md`（测试里换一个临时目录）不命中。
4. **eval**：`eval_run --mock --engine harness --no-live --exemplars <测试包>` 12/12 ready、passed，报告里有 `exemplars`、`unit_first_pass`、`copy_ratio`；`--answer-cache` + `--replay-steps` 时 analyze / fig / scheme / dual 的调用数为 0。

### 10.7 以后（不在本次预算里）

- fig / scheme 例课块（`all`）：通用档 fig 修复只有 2/12、scheme 3–4/12，太少量不出来；值得量的是精确档（新模板、新度量）。精确档题集（p01–p06 的题目加本机六节真实精确档课当例课包）约 6 题 × 2 臂 × $0.2 ≈ $2.4，等有预算。
- 「替换手写例子」臂：同样的上游冻结设计，多一臂。

---

## 11 工作包

### 11.0 分包规则

沿用 V11 §10.0：一个包一个代理，写入的文件互不重叠（「文件」列以外只读）；每包交代码、测试、`docs/handoff/V12-<包名>.md`（写实测数字与缺口）；名表 0 命中（`scripts/check-names.py` 的 `ROOTS` 加本文，由 WP12-0 改）；`pnpm test` 不红；测试只用 mock。`services/tutor/tutor/prep/prompts/__init__.py` 任何包都不许改；`prep/prompts/qa.v6 2.md`（未跟踪文件）不要动。不改契约（`meta.json`、`cache.json` 不是契约；题库没有新的 REST 接口，WP12-9 除外）。

### 11.1 工作包

| 包 | 内容 | 文件（只有本包写） | 依赖 | 规模 |
|---|---|---|---|---|
| **WP12-0 评测工具** | `eval_run`：`--answer-cache DIR`、`--replay-steps a,b`（只有列出的步骤读缓存，所有步骤都写）、`--exemplars DIR\|none`、`--exemplar-steps stanza\|all`、`--budget-usd`；每课报 `unit_first_pass`、`copy_ratio`、`exemplars`；`ProviderModel` 加按步骤过滤读取的参数（缺省不过滤，行为不变）；`exemplar_ab.py` 读 2–4 个结果文件出配对比较（合并首轮通过率、差值的 bootstrap 区间、护栏表）；`check-names.py` 的 `ROOTS` 加本文 | `fixtures/tools/{eval_run.py,exemplar_ab.py}`、`fixtures/eval/general/test_eval_run.py`、`services/tutor/tutor/modelport/provider.py`（只加参数）、`services/tutor/tests/prep/test_replay_steps.py`、`scripts/check-names.py` | — | M |
| **WP12-1 课包多写课纲** | 有课纲的课在课包里写 `scheme.json`（`LessonScheme`，和 `card.json` 一样是课的文字，不进日志、不进 `meta.json`） | `services/tutor/tutor/prep/pipeline.py`（只改 `extra` 文件那几行）、`services/tutor/tests/prep/test_scheme_file.py` | — | S |
| **WP12-2 特征与资格** | `prep/exemplars/{__init__,features,eligible,source}.py`：两侧特征（§3.1、§3.2）、`METHOD_WORDS`、`ops` 签名、资格检查（§4，含重编与 `toolchain` 摘要）、`ExemplarSource` 协议与 `FolderExemplars` | `services/tutor/tutor/prep/exemplars/{__init__,features,eligible,source}.py`、`services/tutor/tests/prep/test_exemplar_features.py`、`test_exemplar_eligible.py` | — | M |
| **WP12-3 题库索引** | 迁移 0005；`library/exemplars.py`（`LibraryExemplars`、`consider`、`reindex`、标记、`dependents`、`stats`）；队列完成时调用 `consider`；命令行子命令 | `services/tutor/tutor/library/{exemplars.py,migrations/0005_exemplars.sql}`、`library/queue.py`（只加一处调用）、`library/cli.py`（只加子命令）、`services/tutor/tests/library/test_exemplars.py` | WP12-2 | M |
| **WP12-4 检索、裁剪、提示词** | `prep/exemplars/{retrieve,cut}.py`：打分与门槛（§3.3）、两段检索、排除自己 / 同题 / 近似题、三种块的切法与预算（§5）、`render`；`prompts/exemplar.v1.md`；`prompts/README.md` 加一行 | `services/tutor/tutor/prep/exemplars/{retrieve,cut}.py`、`services/tutor/tutor/prep/prompts/{exemplar.v1.md,README.md}`、`services/tutor/tests/prep/test_exemplar_retrieve.py`、`test_exemplar_cut.py` | WP12-2 | M |
| **WP12-5 接进管道** | `LT_PREP_EXEMPLARS`（off / stanza / all，`prep/config.py`）；`PrepDeps.exemplars`；`write_harnessed` 在 analyze 之后做第一段检索、`stream.write_streamed` / `_Job` 带上计划；`fig_request`、`write_scheme`、`harness/general.py` 的通用档 fig 请求按模式加块；`shared_prefix(…, exemplars="")`；`HarnessRun` 第二段检索、`_request` 与 `_unit_key` 用同一块；`meta.json` 的 `exemplars` 记录与 `depth`；`wiring.py` 注入 `LibraryExemplars` | `services/tutor/tutor/prep/{generate.py,stream.py,config.py,wiring.py}`、`prep/harness/{pipeline.py,stanza.py,general.py}`、`prep/pipeline.py`（`PrepDeps`、meta 记录；与 WP12-1、WP12-6 改的位置不重叠，按包的顺序合并）、`services/tutor/tests/prep/test_exemplar_pipeline.py` | WP12-4 | M |
| **WP12-6 缓存键** | `lesson_key(…, exemplars=None)`、`stored_key`；`runner.cached` 认两种键；`runner` 的 `done` 用实际 picks 算最终键，`cache.json` 记 picks | `services/tutor/tutor/prep/{pipeline.py（lesson_key 一段）,runner.py}`、`services/tutor/tests/prep/test_exemplar_key.py` | WP12-5 | S |
| **WP12-7 冷启动与整条管道的 mock 测试** | §8 与 §10.6 的全部用例；测试用例课包夹具 | `services/tutor/tests/prep/test_exemplar_cold.py`、`test_exemplar_e2e_mock.py`、`fixtures/eval/exemplars/test-pack/*` | WP12-5、WP12-6、WP12-0 | S–M |
| **WP12-8 真实实验（手动，计费）** | 按 §10 跑 R0–R3（先 R0、R1，看停止条件）；`exemplar_ab.py` 出表；把数字、判定、缺省值的决定写进交接文档和 PREP-HARNESS §11 新的一条；通过就把缺省改成 `stanza` | `docs/handoff/V12-EXP.md`、`docs/PREP-HARNESS.md`（只加一条）、`prep/config.py`（只改缺省值） | 全部 | S（人工 2–3 小时，约 $5） |
| **WP12-9 网页置顶 / 禁用（可选）** | 题目详情里「设为范例 / 不再用作范例」；`GET/PUT /api/library/exemplars/{lesson_id}`；契约生成 | `packages/contracts/contracts/library.py`、生成文件、`library/api.py`（只加路由）、`apps/web/src/library/*` 对应组件与测试 | WP12-3 | S–M |

**里程碑**：v1.2a = WP12-0 到 WP12-7（缺省 `off`，功能完整、可测、冷启动不变）；v1.2b = WP12-8 的实验与缺省值决定；WP12-9 随后。

### 11.2 各包验收

- **WP12-0**：不给新参数时 `eval_run --mock` 的 JSON 与改前相同（除新加的字段）；`--replay-steps analyze,fig,scheme,dual` 在第二次 mock 运行里这四步的 provider 调用数为 0、stanza 不为 0；`--budget-usd` 到额度后不再开新题、已开的题跑完；`exemplar_ab.py` 对两份手写的小结果文件算出已知的差值和区间。
- **WP12-1**：有课纲的课多一个 `scheme.json`，能被 `LessonScheme` 读回；没有课纲的课不写；日志扫描不含课纲文字；其余课包文件逐字节不变。
- **WP12-2**：十二道评测题的特征与 §2.5 的探针一致（`guess_kind` 落空时 `kind` 是 None）；`ops` 对 p01–p06、p08、p09 和四节本机真实课的签名写成快照；每个资格原因码至少一个正例一个反例；重编失败、`toolchain` 摘要不同都判出来；`FolderExemplars` 对同一文件夹两次结果相同。
- **WP12-3**：迁移对 v4 的库幂等、可重复执行；`reindex` 两次结果相同，`exemplar_marks` 不受影响；`consider` 在队列任务完成后被调用且不挡队列（桩里睡 2 秒，队列下一个任务照常开始）；索引构建期间 `learner.db`、`sessions.db` 从未被打开（把这两个路径的 `sqlite3.connect` 打桩成抛错）；照片来源的课是 `skip: source`；`dependents` 只读 `meta.json` 的 picks。
- **WP12-4**：打分表每一项一个用例；门槛（只有图种相同不选）；排序的三级比较；自己、同 `problem_key`、相似度 0.85 的课被排除，0.84 的不排除；第二段换档位后重新检索；三种块的字数上限、整段取、跳过未核验段、少于两段不用、不取保留 qa、去注释；渲染块不含任何 `MARKERS` 值；`exemplar.v1.md` 能被 `prompt("exemplar")` 读出且占位与头部一致；`prompt_digests()` 缺省输出不变。
- **WP12-5**：§10.6 第 2 条；`_unit_key` 与实际请求的共享前缀逐字节相同；harness 崩溃回到旧管道时没有例课、`meta.json` 不写 `exemplars`；`meta.json` 只有 id、数、状态（扫描不含题目和脚本文字）；预算（`LT_PREP_BUDGET`）照样生效，例课块计入输入 token。
- **WP12-6**：§10.6 第 3 条；`exemplars=None` 和空 picks 时 `lesson_key` 与 v1.1 的回归用例逐字节相同；`job.json` 存基础键，续跑重新检索得到同一组 picks。
- **WP12-7**：§8 的三种情况和 §10.6 全部通过；`shasum -a 256 services/tutor/tutor/prep/prompts/__init__.py` 前 16 位仍是 `714c68c6afc39cb7`。
- **WP12-8**：交接文档有 R0–R3（或只有 R0、R1 及停下的原因）的完整表格、实付金额、判定；缺省值按 §10.5 改或不改。

### 11.3 共同验收

`pnpm test` 全绿（名表 0 命中、契约新鲜、两个 Python 环境、tsc、vitest）；现有 e2e 不改也全过；精确档 p01–p06 的编译结果不变；`lesson_key` 回归用例不变；没有新依赖。

---

## 12 风险

1. **例课的错误跟着传下去。** 一节「通过了检查」的课仍可能有讲法上的毛病，模型会照着学。缓解：资格要求重编干净、`[讲法]` 0 条、通用档未核验 ≤ 10%，切的时候跳过含未核验块的段；老师可以禁用；`dependents` 能列出受影响的课；`meta.json` 记着每节课用了谁，出了问题能追。
2. **风格趋同、越传越窄。** 同一章节的课都学同一节例课，再拿学出来的课当例课，几代以后讲法收敛、错误放大。缓解：例课链深度 ≤ 1（只有没用过例课的课、或老师置顶的课的「学生」能当例课）；排序时少用过的优先；`stats` 报前 5 节例课的占比，过高时提醒老师置顶别的课；手写例子一直在 system 里，作为不变的锚。
3. **照搬例题的数、名字、锚点。** 会表现为 `2:number_unsourced`、`4:anchor`、`1:tag_*` 修复变多。缓解：提示词明说；编译器本来就会退回题目以外的数和不存在的锚点；实验护栏看这几类原因和 `copy_ratio`。
4. **花费反而变多。** 每课多约 $0.013，修复不减就是净亏 7%。缓解：实验护栏；不过就不开；块的字数上限是硬的。
5. **隐私。** 例课块把库里另一道题的题目和讲稿发给写课模型。缓解：只用题库题和评测包的课，不用聊天上传的照片；只取题目文字和脚本，不取材料原图、OCR 原文、qa 以外的任何会话内容；学习者库和会话库在索引和检索时都不打开（有测试）；日志只有 id 和数；`LT_PREP_EXEMPLARS=off` 一键关掉。用户换了模型提供方以后，旧题目会随例课发给新的提供方，这一点写进设置页的说明。
6. **缓存键语义变复杂。** 两种键、按记录重算，容易写错。缓解：`stored_key` 只有一个实现、`runner` 只调用它；§10.6 第 3 条把「库变了仍命中」「提示词变了不命中」都钉住。
7. **评测噪声比效果大。** 见 §10.5：只能证明 ≥ 8–10 个点的提高。缓解：上游冻结的配对设计、两轮、照实报告不确定。
8. **mock 分类被例课块弄错。** 例课脚本里理论上可能出现某个提示词的固定短语。缓解：渲染时检查，含 `MARKERS` 值的段落不取（测试守着）。

---

## 13 新名字

| 名字 | 是什么 |
|---|---|
| `exemplar`（提示词名）、`exemplar.v1.md` | 例课块的说明文字与占位 `lessons` |
| `LT_PREP_EXEMPLARS` | off（实验前缺省）/ stanza / all |
| `prep/exemplars/` | 新包：`features`、`eligible`、`source`、`retrieve`、`cut` |
| `ExemplarSource`、`FolderExemplars`、`LibraryExemplars` | 取例课的接口与两个实现 |
| `ExemplarRow`、`ExemplarPlan`、`ExemplarPick` | 索引的一行、一节课的检索计划、一次选用 |
| `ExemplarScorer` | 打分函数接口（以后接向量） |
| `METHOD_WORDS`、`ops` | 方法词表、模型层语句签名 |
| `RETRIEVER = "r1"`、`CUT = "c1"` | 检索版本、切法版本 |
| `exemplars`、`exemplar_marks` | `library.db` 的两张新表（迁移 0005） |
| `stored_key` | 用课包记录的 picks 重算课程缓存键 |
| `depth`、`uses` | 例课链深度、被用作例课的次数 |
| `unit_first_pass`、`copy_ratio` | eval 的逐段首轮通过率、照搬比例 |
| `--answer-cache`、`--replay-steps`、`--exemplars`、`--exemplar-steps`、`--budget-usd` | eval 新参数 |
| `exemplar_probe.py`、`exemplar_ab.py` | 离线看检索结果、配对比较 |

---

## 14 待定（需要用户决定）

1. **开关的缺省**：本文建议 WP 做完时 `off`，实验通过后改成 `stanza`。也可以做完就开（冷启动本来就逐字节相同，只有库里有合格的课才生效），但那样就没有对照了。
2. **聊天里打字输入的题**（不是照片）备出的课能不能当例课。本文保守地只用题库题；打字的题本身不是学习者数据，放开能让例课池大很多。
3. **实验花费**：第一段约 $2.7、全部约 $5.0，占剩余 Claude API 预算（约 $5.9）的大部分。要不要只跑第一段、第二段以后再跑。
4. **近似题**（相似度 ≥ 0.85，只改了几个数）要不要当例课：它最像，但最容易被照搬数。本文先排除，可以作为以后实验的一臂。
5. **fig / scheme 块（`all`）**：本文缺省关、等精确档评测。要不要先在精确档的几节真实课上用 `force` 重备看一眼（每节约 $0.2）。

**已定（2026-12-16）：** 1 缺省 `off`，实验通过才改成 `stanza`；2 只有题库里的题能当例课，聊天里打进来的题先不算；3 先只跑第一阶段（R0、R1，约 2.7 美元），看停止条件再说；4 近似题不当例课；5 fig / scheme 块的精确档测量放到下一轮预算。

---

## 15 v1.2 落地状态（2026-12-16）

**提交**：设计与决定；WP12-0 评测工具 f566fd7；WP12-1 课纲文件 d22920b；WP12-2 特征与资格 caf4cbe；WP12-3 题库索引 65f25c8；WP12-4 检索、裁剪、`exemplar@v1` cdcffff；WP12-5 接进管道 ce1a8f0；WP12-6 缓存键 8c66487；WP12-7 冷启动与整条管道 mock 测试 234e481；实验中发现的资格 bug f68388d。`pnpm test` 全绿；关着时所有请求、课包与缓存键与 v1.1 逐字节相同（WP12-7 对 32 次脚本化备课、357 个请求核过）；`prompts/__init__.py` 哈希不变。

**实验第一段**（`docs/handoff/V12-EXP.md`）：段首轮通过率 61% → 78%（+17 个点，区间 [−5, +38]），修复 / 课 2.6 → 1.4，护栏全过；但没拿到例课的题在两臂之间也平均变了 +12.5 个点，一轮的噪声和效应一样大。**缺省仍是 `off`**；第二段（约 2.3 美元）等预算。实测覆盖只有 4/8：评测课包里 3 节因为未核验比例超过 10% 不能当例课。

**用之前**：打开 `LT_PREP_EXEMPLARS=stanza` 前先跑 `scripts/py python -m tutor.library exemplars reindex` 建索引。
