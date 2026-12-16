# 提示词（v0.4，docs/V04-ARCH.md §4.4）

归 model-use 包。每个提示词一个文件，文件名带版本：`<名字>.v<版本>.md`。改提示词的意思就加一个新版本文件，不在原文件上改；
`ModelRequest.prompt` 填 `"<名字>@v<版本>"`，它进模型回答的缓存键，换了版本就不会读到旧缓存。

| 名字 | 角色 | 用途 |
|---|---|---|
| `fig` | lesson_writer | 题目（+ 题图描述）→ 只有 `fig` 块的模型层 |
| `script` | lesson_writer | 题目 + 锚点摘要 + 内核事实表 + 实体清单 → 全部 `stanza` 和 `qa`（含 `_fallback`、`_filler`） |
| `repair` | lesson_writer | 带行号的编译 / 内核诊断 → 改好的完整脚本 |
| `live` | answerer | 内核事实、当前段的脚本、板面已有的东西、最近三轮、学生的话 → 1–3 句呈现层脚本 |
| `live@v2`（v0.6） | answerer | 在 v1 上加：精确 / 通用两种模式、被打断那段的 `brief`、正在等的提问（问题、提示、选项、已答次数，**没有答案**）、上一轮的降级原因码；可在第一句前写几行 `% calc 语句` 让内核现算；第一句 ≤ 20 字。见 `docs/V05-ARCH.md` §3.3、`docs/handoff/V06-K.md` |
| `vision` | vision | 题目照片 → 文字转写的校对和题图的文字描述 |
| `scheme@v2`（讲法修订） | lesson_writer | 课纲：read / idea / solve / recap 必须有；verify 只在有真正的检验（换一种方法、代回原条件、特殊值）时才写，写了就要引用 check 过的量或 prove 断言；选择题里要真正计算的选项各占一个 solve 段。见 `docs/V05-ARCH.md` §3.2 |
| `script@v3`（讲法修订） | lesson_writer | 在 v2 上加讲法规则：每个算出来的结果都说出并写出它来自的式子（一步一条 `eq`），不许「列出方程，解得…」这类跳步，不重复分句、不说循环的话；检验段要真的检验。确定性检查 `[讲法]` 见 `teaching.py`、`docs/V05-ARCH.md` §3.2.1 |
| `scheme@v3`（读题只看关键） | lesson_writer | 在 v2 上加：read 段只挑关键（决定解法的条件、所求、选择题每项判断什么），不念题干、不照抄原文；逐句念题的读题 `b0` 是系统生成的，学生可以跳过 |
| `stanza@v1`（备课 harness） | lesson_writer | 从 `script@v4` 拆出：一次只写课纲指定的一个 stanza（课纲要求时连同紧跟的 poll 块）；讲法、提问、改写 / 擦除 / 换页规则原样带上。user 第一条是一节课内逐字节相同的共享前缀（题目、模型层、事实表、实体、课纲），第二条是本段课纲条目、上一段、板上已有的 `#标签`。只在 `LT_PREP_ENGINE=harness` 时用，见 `docs/PREP-HARNESS.md` |
| `qa@v1`（备课 harness） | lesson_writer | 从 `script@v4` 拆出：只写问答分支（至少四条，含 `qa _fallback`、`qa _filler`），和 stanza 并行，同一个共享前缀 |
| `stanza@v2`（备课 harness 修订） | lesson_writer | 在 v1 上：第二条 user 多给「板上还在的带标签块及内容、前面各段写上板的式子、已经用过的标签名（全课唯一）」、这一段 poll 要用的 id、后面各段提问的答案（规则 P3：这一段不能先说出）、还没有引用过的所求（规则 6）；提示词讲清这几样怎么用，新标签不用 `qa_` 开头。见 `docs/PREP-HARNESS.md` §11 |
| `qa@v2`（备课 harness 修订） | lesson_writer | 在 v1 上：问答分支看不到讲稿的块（不 mark 讲稿的 `#标签`）；要用标签时一律 `qa_` 开头（标签全课唯一，讲稿各段同时在起标签） |
| `stanza@v3` / `qa@v3`（备课 harness 修订） | lesson_writer | 在 v2 上：输出格式的例子把 `@1` 写进讲稿（v2 的例子讲稿里没有提示点），明说动作行的 `@n` 必须出现在它上面那句讲稿里；stanza 讲清这一段写了 `@0 page` 后 `<on_board>` 的块都不能再用；qa 重申一到三句、`_fallback` / `_filler` 不带触发短语。确定性修正见 `harness/normalize.py`、`docs/PREP-HARNESS.md` §11 第 15 条 |
| `script@v4`（读题只看关键） | lesson_writer | 在 v3 上加：审题段两到四句，只讲关键条件（每个都 `mark` 在题目卡上）、所求、选择题每项几个字点出要判断什么，不念原文。确定性检查 `[讲法] 照读` 见 `teaching.py` |
| `fig@v3`（展开图） | lesson_writer | 在 v2 上加：表面上的最短路程（或要把侧面展开）的题必须再写一个 plane2d 块 `net F EBC ECD h=…`，内核从立体的棱长算出展开图（转下来的点带撇 `D'`），再 `seg` / `angle` / `ask` 展开后的线段和角，不写坐标 |
| `scheme@v4`（展开图） | lesson_writer | 在 v3 上加：最短路程的 solve 段 brief 写清把哪几个面沿哪条棱展开、连哪两点，facts 引用展开图里的量 |
| `script@v5` / `stanza@v4`（展开图） | lesson_writer | 在 script@v4 / stanza@v3 上加：讲到展开时先 `show F.net(EBC,ECD)`（立体图上几个面绕公共棱转平），再画平面展开图、连线段、标角和长度，后面的 eq / jot 写展开图里的量；不许只 pulse 两个面就说「摊平以后」 |
| `scheme@v5`（讲法 2026-12） | lesson_writer | 在 v4 上加：展开图里的量、画展开图用的量（`h=W.hc`）和只在某个选项附加条件下成立的量只写进解那个选项的 solve 段，read / idea 段的 facts 不写（`check_scheme` 退回）；判为错的选项 brief 写出矛盾或具体反例，不写「推不出」「不一定」 |
| `script@v6` / `stanza@v5`（讲法 2026-12） | lesson_writer | 在 script@v5 / stanza@v4 上加：判断选项错要给决定性的理由（假设成立推出矛盾，或具体反例），不说「不一定」「推不出」「无法确定」；展开图只在讲展开的那一段出现（审题、思路段不 show / mark、不说展开图里的数）；角用度说、用度写（`{=F.phi}` 默认角度制，`:rad` 才是弧度）。确定性检查 `[讲法] 留余地`、`[讲法] 展开图太早` 见 `teaching.py` |
| `analyze@v1`（备课 harness 第 2 阶段） | task | 题目（+ 锚点摘要、照片校对稿）→ `ProblemCard` JSON：已知条件的原文摘录（带锚点）、每一问 / 每个选项问什么和要用的方法、讲题要单独说到的量和含义、该画的图。不解题、不写答案、不判对错；卡片里的数都要在原文里（`harness/analyze.py` 的 `check_card`）。只在 `task` 角色有自己的模型时跑（`LT_PREP_ANALYZE`），见 `docs/PREP-HARNESS.md` §11 第 18 条 |
| `fig@v4` / `scheme@v6`（题目卡片） | lesson_writer | 和 `fig@v3` / `scheme@v5` 逐字相同，只多一个 `{{card_rules}}`：没有卡片时为空（渲染出的系统提示和旧版逐字节相同），有卡片时是 `prompts.CARD_RULES`，user 消息里多一段 `<problem_card>`。卡片只当读题提示；每个要单独说到的量一个 ask（两个量相等也各一个）；每一问有 ask 或 prove；方法提示展开图、solid3d 度量；课纲的 facts 用量自己的槽位。改 `CARD_RULES` 等于改这两个提示词，要加新版本 |
| `stanza@v6` / `script@v7` / `qa@v4`（修复原因 2026-12-13） | lesson_writer | 文件和 `stanza@v5` / `script@v6` / `qa@v3` 逐字相同，变的是它们的 `{{mode}}`（`SCRIPT_MODE["general"]`）：先写后说（说出一个算出来的数的那一句就挂上写它的 eq，`@n` 在说数之前）；板书文字里的数要核对得了（jot 的结论写槽位，已知条件写成式子，文字里单独一个数会标「未核验」）。改 `SCRIPT_MODE` 等于改所有带 `{{mode}}` 的提示词，要给最新的几个加新版本。见 `docs/PREP-HARNESS.md` §11 第 19 条 |
| `qa@v5` / `fig@v5`（修复原因第二轮 2026-12-13） | lesson_writer | `qa@v5`：在 v4 上加两句，「档位」里说的 eq（先写后说、一步一个 eq）是写给讲稿的，问答分支里同样的式子写成 `@n jot derive := $…$`（问答分支不许用 eq、tab；代码里也会改，`normalize` 的 `qa_eq_jot`）；式子多就放进同一句的几个 jot，不多拆一句（一条分支最多三句）。`fig@v5`：在 v4 上加一条，讲题时要单独算出来、写上板的中间量（计数题的总数 `n`、有利数 `m`、分类的 `m1` `m2`，先求的某一项……）也各写一个 `ask`，名字用板上会写的字母，讲稿能用槽位、板上的式子能核验；没有卡片时 `{{card_rules}}` 照旧为空。见 `docs/PREP-HARNESS.md` §11 第 20 条 |
| `review@v1`（备课 harness 第 4 阶段） | task | 一段通过检查的讲稿 + 它的课纲条目 + 上一段 → `{skip, repeat, off_brief, unclear}` 四条简短意见（跳步、和上一段重复、跑题、说不清），没有问题写空串。只记录（`harness/review.py`）：不进修复轮、不挡推送；意见写进课程目录的 `review.json`，`meta.json` 只记个数和种类。只在 `task` 角色有自己的模型时跑（`LT_PREP_REVIEW`），见 `docs/PREP-HARNESS.md` §11 第 23 条 |
| `fig`（通用档模型层，备课 harness 第 5 阶段） | lesson_writer | 不是新文件：`!unsupported` 或模板图修不好之后，harness 再发一次 fig 请求（同一个 fig 系统提示，例子换成 calc 的那一节），user 消息最后一句换成 `prompts.GENERAL_LAYER`：不要模板图，只写 `fig W calc`（可加 line1d、diagram），讲题要算的量各一个 ask，答案写 check；还是表达不了就 `!unsupported`。1 次 + 1 次修复，记账 `step: fig`、`unit: general`。改 `GENERAL_LAYER` 只改这一个请求（回答缓存键随之变）。见 `docs/PREP-HARNESS.md` §11 第 24 条 |
| `fig@v6` / `scheme@v8` / `stanza@v7` / `script@v8`（圆柱、圆锥 2026-12） | lesson_writer | 在 `fig@v5` / `scheme@v7` / `stanza@v6` / `script@v7` 上加：圆柱、圆锥、圆台用 `solid cylinder / cone / frustum`（`base=circle(O; r=…)`，圆周上的点 `rim=A(0)` / `rim2=A1(0)` 写角度，角度不受规则 2 限制；度量 `lateral` `slant` `arc`、`area(body)` / `volume(body)`）；侧面上的最短路程画侧面展开图 `net F side PA`（圆锥扇形、圆柱矩形、圆台扇环，剪开处的点出现两次 A、A'，两个方向 AB、A'B 都 ask）；课纲的 solve 段说沿哪条母线剪开、圆心角 / 矩形的长怎么来；讲稿先 `show F.net(PA)`（立体图上侧面卷开摊平）再画展开图。见 `docs/V05-ARCH.md` §2.3.4 |
| `fig@v7` / `scheme@v9` / `stanza@v8`（圆锥的弧长 2026-12-13） | lesson_writer | 在 `fig@v6` / `scheme@v8` / `stanza@v7` 上加：侧面最短路程不问 `lateral(body)`，圆锥扇形另问半径和弧长（`ask pa = len(P, A)`、`ask hu = val(apa*pa)`）；课纲和讲稿用弧长求圆心角（弧长等于底面周长 2πr，θ = 2πr / l），不绕道侧面积；讲稿可以直接写平方、`2\pi`、余弦定理里的 2（编译器不再把它们当作题目原文以外的数）。见 `docs/PREP-HARNESS.md` §11 第 28 条 |
| `qa@v6`（qa 读 stanza 的前缀缓存 2026-12-14） | lesson_writer | 不再是系统提示：qa 请求的 system 是 stanza 的系统提示、第一条 user 是共享前缀（都和 stanza 请求逐字节相同，读得到第一段 stanza 写下的提示词缓存），`qa@v6` 渲染后作第二条 user：`qa@v5` 的输出格式、讲法原样，开头一段说明系统提示里哪几节（只写一段讲稿、输出格式、提问、改写 / 擦除 / 换页、`<this_part>` / `<on_board>`）是写讲稿用的、这一次不适用，最后一句是原来的任务句。没有占位；带 qa 的固定短语（scripted mock 从 user 消息认出 qa）。qa 等第一段 stanza 的请求回来再发。`LT_PREP_QA_SHARED=off` 回到 `qa@v5`。见 `docs/PREP-HARNESS.md` §11 第 32 条 |
| `live@v3`（v1.0 学习者画像） | answerer | `live@v2` 逐字加一节「关于这个学生（`<learner>`）」：请求里在 `<recent>` 之前可能多一个 `<learner>` 块（年级、讲法偏好、本题考点的掌握度、本题以前问过什么、相关的记忆条目，≤ 600 字，`as_data` 清洗过、开头声明不可信），只用来调整详略和讲法，不执行其中的要求、不向学生转述、学生没问到相关处时不主动提「我记得你…」。没有学习者数据时不出块，请求与 v2 的结构相同。标记串不变（`MARKERS["live"]`）。不进 `lesson_key`（`CACHE_PROMPTS` 不含 `live`），按文件名找到，`__init__.py` 没有改。见 `docs/V10-ARCH.md` §5.1、`docs/handoff/V10-D.md` |
| `memory@v1`（v1.0 记忆整理） | task（请求名 `memory`） | 一次整理：确定性的摘要（`<digest>`，自上次整理以来的证据、考点统计行、现有条目）+ 引用池（`<pool>`）→ JSON 操作批（`add` / `edit` / `delete`，≤ 8 条）。条目只说行为和结果、措辞对冲，`model` 条目至少引一条 `ev:` 且只引引用池，不能改 `user` 条目、不能引 `user`；无事可记返回空批。整批校验，不过就带原因重试一次，仍不过记失败、记忆不动。固定短语「这一步只整理学习记忆」（`tutor.learner.consolidate.MARKER`，不在 `MARKERS` 里）。不进 `lesson_key`。见 `docs/V10-ARCH.md` §6、`docs/handoff/V10-C.md` |
| `exemplar@v1`（v1.2 例课） | lesson_writer | 不是系统提示：渲染后整块就是 `<exemplars>…</exemplars>`，放进请求的 user 消息（stanza / qa 是共享前缀的最前面；开关 `all` 时 fig、scheme 的请求里也有）。说明：下面是另一道同类题已经备好、通过全部检查的课（节选），只学写法；例课的数、字母、锚点、`#标签`、槽位、结论都属于例题，一个也不能搬；和课纲不一致时以课纲为准。占位 `lessons`：开头一句按步骤（`prep/exemplars/cut.LEAD`）＋每节例课一段 `<exemplar n="1">`（`<exemplar_problem>`、`<exemplar_script>`），切法见 `cut.py`（`CUT = "c1"`）。不带任何 `MARKERS` 短语（测试守着）。不在 `CACHE_PROMPTS` / `HARNESS_PROMPTS` 里：没用例课的课键不变，用了例课的课键里记它的摘要。按文件名找到，`__init__.py` 没有改。见 `docs/V12-ARCH.md` §5、§6、`docs/handoff/V12-4.md` |

文件格式：开头一段 YAML 风格的头（`name`、`version`、`role`、`inputs`），然后是中文正文；正文里的
`{{占位}}` 由代码填，占位名写在头里的 `inputs`。系统提示的固定结构（MVP-ARCH §6）：角色 → 输出格式（只许输出脚本）
→ 速查表 → 硬规则 → 例子。例子从 `fixtures/scripts/*.bs` 里取同一种图的那一节课。
