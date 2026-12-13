# live-tutor 统一词表（v0.5 起）

日期：2026-12-11。基线 v0.4（HEAD `8096f07`）。配套的架构与里程碑在 [`docs/V05-ARCH.md`](V05-ARCH.md)。

## 0 规则

1. **live-tutor 的代码、契约、脚本文法和文档只用本表「我们的名字」一列。** 七份设计规格各自另起了一套名字，而且互相不一致；本表把它们对到同一个名字上。讨论规格时写「规格的 `xxx`」并加反引号，不要把规格的名字搬进代码。
2. **概念在仓库里已经有名字的，用已有的名字**（`stanza`、`Utt`、`jot`、`halt`、`pos`、`dip`、`turn`……）。只有仓库里没有的概念才起新名字；新名字都避开了七份规格里用过的词（少数同义同名的巧合在 §10 列出）。
3. 新名字落进仓库前跑 `scripts/py python scripts/check-names.py`；本文件和 `V05-ARCH.md` 也用 `--root` 在副本上检查过（见文末）。名表里的词一律换名，不加豁免。
4. 「状态」列：**已有** = v0.4 仓库里就有；**扩展** = 已有的名字加了取值或字段；**v0.5 / v0.6 / v0.7 / v0.8** = 在那个里程碑新增（见 `V05-ARCH.md` §9）；**不引入** = 这个规格概念我们不做，名字也不进仓库。
5. 表头缩写：OPS = `BOARD-OPS.md`，RENDER = `BOARD-RENDER.md`，TIMELINE = `BOARD-TIMELINE.md`，PROTO = `SESSION-PROTOCOL.md`，AUDIO = `AUDIO.md`，UI = `UI-FLOW.md`，TEACH = `TEACHING-INFERENCE.md`。「—」表示那份规格没有定义这个概念。

---

## 1 课程、段与教学编排

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 一次实时连接（页面 ↔ tutor） | `session`（`ready.session`、`sid`） | — | — | — | lesson（`lesson_id`） | — | `lessonId`、`LessonSession` | lesson（`lesson_id`） | 已有 |
| 备课产物（显示列表） | `Lesson`（`lesson.json`） | — | — | — | — | — | — | — | 已有 |
| 讲题档位 | `tier`：`exact`（精确档）/ `general`（通用档）；脚本头一行 `tier general` | — | — | — | — | — | — | — | v0.5 |
| 模板表达不了的声明 | `!unsupported <原因>`（fig 步骤的唯一输出行） | — | — | — | — | — | — | — | 扩展（v0.5 修好） |
| 续讲链的根、元素种子的命名空间 | 不引入；手绘种子 = `hashSeed(lesson.id + "/" + op.id)` | `lessonRoot` | 课程根会话 id | `rootId` | root lesson | — | — | root lesson | 不引入 |
| 课程目标类型 | 不引入（只讲题） | — | — | — | `goal.type` | 课程目标种类 | `lessonKind` | `goal.type` | 不引入 |
| 教学段（课纲的一步） | `Stanza`（脚本 `stanza b2 <标题>`） | `syllabus.steps[]` | `outline` 的一步 | `agenda` 的一步 | step | — | stanza | step | 已有 |
| 段标题 | `Stanza.title` | `headingText` | — | — | — | — | `label` | `headingText` | 已有 |
| 课纲（备课时的结构化方案） | `scheme`（契约 `LessonScheme`，提示词 `scheme@v1`） | `syllabus` | `outline` | `agenda` | outline（`OutlineStore`） | — | roadmap（`roadmapStore`） | syllabus、`Planner`、`PlanState` | v0.5 |
| 课纲里的一段 | `SchemePart{id, title, brief, kind, facts, poll}` | `steps[]` | — | — | step | — | `stanzas[]` | `steps[]` | v0.5 |
| 段的教学用途 | `SchemePart.kind`：`read`（审题）/ `idea`（思路）/ `solve`（求解）/ `verify`（检验）/ `recap`（小结） | — | — | — | — | — | — | solve 的步骤模板 | v0.5 |
| 核心问题 | `aim`（脚本头一行；`Lesson.aim`） | `coreQuestion` | — | — | — | — | `bigQuestion` | `coreQuestion` | v0.5 |
| 段摘要 | `brief`（stanza 下一行；`Stanza.brief`） | `summary` | — | — | — | — | `gist` | `summary` | v0.5 |
| 课纲侧栏 | `SchemeRail` | 侧栏课纲 | — | — | `OutlineStore` | — | 路线图侧栏 | 侧栏 | v0.5 |
| 课纲进度 | 不发消息；= 播放位置所在的 stanza（加 poll 结果着色） | `milestone` | — | — | step 进度 | — | `roadmap_step` | `milestone` | 已有（推导） |
| 读题段 | `b0`（ingest 之后确定性生成，不调模型） | — | — | — | — | — | — | 开场段 | v0.6 |
| 收尾小结 | `recap` 段（只复述已出现过的槽位和 poll 结论） | — | — | — | `closing` | `closing` | `closing` | `closing` | v0.5 |
| 求解先行的演算块 | `calc`（fig 种类） | — | — | — | — | — | — | Solve-first、`Facts` | v0.5 |
| 第二路独立形式化（交叉验证答案） | `dual@v1`（提示词）；结果 `CalcFig.dual`：`agree` / `differ` / `skipped`；答案事实上的 `Fact.vet` | — | — | — | — | — | — | 交叉验证：第二种方法 | v0.5 |
| 内核事实 / 槽位 | `Fact`；槽位 `{=F.x}`（值）、`{?F.c}`（已证关系） | — | — | — | — | — | — | 已验证事实 | 已有 |
| 预制问答分支 | `qa`（保留 id `_fallback`、`_filler`） | — | — | — | — | — | — | — | 已有 |
| 临场回答 | 临场回答（角色 `answerer`，提示词 `live@v1` → `live@v2`） | — | — | — | — | — | — | `Composer` | 已有 |
| 临场回答的一轮 | `turn`（`LiveBrain.turn`、`turn.end`；v0.6 起 `live.utt.turn`、`ruling.turn`） | `round` | — | `turnNo` | `round` | `round` | `turn` | `round` | 扩展 |
| 导师提问、等学生作答 | `poll`（脚本块 `poll k1 after=b4 open expect={=W.v} wait=30`） | `await_learner` | — | — | awaiting / `asking` | `await_answer` | `awaiting` / `ask` | `awaiting` / `asking` / `Q` 行 | v0.6 |
| 选择题 | `poll … choice`；板上卡片 `OpPoll`（`k:"poll"`） | `quiz` | gadget `quiz` | `quiz` | quiz | — | `quiz{query, options}` | `quiz` | v0.6 |
| 选项 | `opt`（`opt A {=W.s} why=…`） | `picks` | — | — | `alternatives` | — | `options` | `picks` | v0.6 |
| 错项的错因 | `opt … why=<文字>` | — | — | — | — | — | — | `rationale`、错误类型 | v0.6 |
| 期望答案 | `expect`（槽位，或已核验的值） | — | — | — | — | — | — | `QuizRecord.key` | v0.6 |
| 等作答时长 | `wait_ms`（脚本里 `wait=30` 写秒） | — | — | — | `wait_s` | — | `waitSec` | `wait_s` | v0.6 |
| 作答后播的句子 | poll 的三种讲稿行：`+`（答对）、`-`（提示）、`=`（揭晓） | — | — | — | — | — | — | — | v0.6 |
| 播放器的等作答状态 | `polling`（`PlayerState`） | — | — | — | `asking` | `await_answer` | `awaiting` | `asking` | v0.6 |
| 学生作答（上行） | `reply{poll, text?, pick?, via}` | — | — | — | `quiz_pick` | — | `pick{quizId, option, body}` | `quiz_pick` | v0.6 |
| 判分 | `judge`（`live/judge.py`，确定性，不调模型） | — | — | — | — | — | — | `QuizKeeper` | v0.6 |
| 判分结果（下行） | `poll.result{poll, outcome, play, tries, utts?}`（`utts`：答对 / 揭晓句随结果下发，不进 `lesson.json`）；`outcome`：`right` / `wrong` / `unclear` / `question` / `skipped` | `panel_state` 的 `outcome` | `gadgetState` | `set_control` | `amend` 的 `verdict` | — | — | `panel_state` | v0.6 |
| 作答超时（上行） | `poll.timeout{poll, n}` | — | — | — | — | — | — | 待答超时 | v0.6 |
| 学生正在打字 | 不上行；页面本地冻结倒计时 | — | — | — | `typing{on}` | — | `typing{on}` | `typing{on}` | 不引入 |
| 长期记忆 | 不做（v0.8 以前） | — | — | — | recall / trait / idea | — | 学习档案 | `recall`、`RecallService` | 不引入 |

## 2 讲稿、语音与时间

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 一句讲稿 | `Utt`（id `b2.u3`、`qa.<id>.u<n>`、`qa.live<k>.u<n>`） | `utter`（动词） | — | `utterance`、`VoiceTrack` | say / utt | `line_ref`、`track` | `utteranceId` | say / utt | 已有 |
| 讲稿的最终朗读文本 | `Utt.say` | — | — | — | say 文本 | — | — | say 文本 | 已有 |
| 动作的触发点 | 提示点 `@n` → `Op.at`（`Utt.say` 里的**字符偏移**） | `cue{utter, word}` | `Cue{utteranceId, wordNo}` | `cue{utteranceId, wordNo}` | `anchor{say_id, word_no}` | — | `cue` | `anchor{say_id, word_no}` | 已有 |
| 句内字级时间 | `Utt.times`（`[c0, c1, t0, t1]`）、`Utt.timing`（`tts` / `interp`） | — | — | `word_times`、`clause_timing` | `word_times`、`clause` | — | `word_times`、`line_mark` | word times、clause | 已有 |
| 动作的开始与时长 | `Op.t`、`Op.dur`（烘焙时定，相对本句） | — | `Show.startMs/endMs` | `DrawState.startAt/endAt` | — | — | — | — | 已有 |
| 烘焙 | `bake`（`boardscript/bake.py`） | — | `RevealPlanner`（外部） | `WriteScheduler.admit` | `InkSchedule` | `RevealTimeline` | — | `simulateBoard` | 已有 |
| 书写时长表 | `REVEAL_COST`（bake.py，按动作种类） | §17 揭示时长 | — | `Quota` | — | — | — | 计划时长 | v0.6 |
| 一支笔排队 | `pen_queue`（烘焙期，离线） | — | 一支笔、积压追赶 | `SprintLine` | — | — | — | 一支笔串行补写 | v0.6 |
| 揭示进度 | `opProgress(now)`（时钟的纯函数） | — | `Show{phase, drive}` | `DrawState{phase, drive}` | — | — | — | — | 已有 |
| 可听时钟 | `Clock.now()`（`AudioClock`） | — | `EarClock.heardMs` | `EarClock.earMs` | heard clock | `EarClock.earPos` | 可听时钟 | heard clock | 已有 |
| 输出延迟估计 | `OutputLatency`（clock.ts） | — | — | `DEFAULT_LATENCY_S` 等 | — | `LatencyEstimator` | — | 输出延迟缺省估计 | v0.6 |
| 用户音画偏移 | `syncMs`（`localStorage` 键 `lt.pref.syncMs`） | — | — | `USER_SHIFT_MAX_MS` | 同步偏移 | `tutor.earOffsetMs` | `avSyncMs` | 学生手调偏移 | v0.6 |
| 上屏提前量 | `FrameCadence`（帧间隔中位数） | — | `CadenceMeter` | — | — | — | — | — | v0.6 |
| 时间线轨道 | `Track`（主轨、回答轨，`buildMainTrack`） | — | — | — | — | — | — | — | 已有 |
| 打断（上行） | `halt{by, utt, ms}` | — | — | `stop_talk` | `cut{round, utt, heard_ms}` | `cut_in` | `cut_in{turn, stream, heardMs}` | `cut` | 已有 |
| 播放位置（上行） | `pos{stanza, utt, ms, state}` | — | — | `play_report` | `listen_progress` | `heard`（上行） | `heard_report` | `listen_progress` | 已有 |
| 续播点 | `turn.end.resume`（被打断那句的句首） | — | — | — | — | — | — | 回顾句 | 已有 |
| 倍速 | `speed`（1 / 1.25 / 1.5；备课时多烘一档） | — | `pace()` | `tempo` | `set_pace` / `pace` | `pace` | `tempo{rate}` | `pace` | v0.6 |
| 流式语音的流号 | `stream`（u32） | — | — | `streamNo` | utt（整数） | `track` | `stream` | utt | v0.8 |
| 流内首样本位置 | `sample0` | — | — | — | 样本偏移 | `sample_pos` | — | 样本偏移 | v0.8 |
| 一段流式回答开始 | `live.utt`（带 `stream`） | — | — | `voice_begin` | `say_begin` | `voice_open` | `voice_open` | `say_begin` | v0.8 |
| 流式字级时间 | `live.times{utt, times}` | — | — | `word_times` / `clause_timing` | `word_times` / `clause` | — | `word_times` / `line_mark` | `word_times` / `clause` | v0.8 |
| 流式回答的一句播完 | `live.sealed{utt, dur}` | — | — | `voice_finish` | `say_end` | `voice_close` | `voice_close` | `say_end` | v0.8 |

## 3 板书词汇（两档共用）

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 显示列表条目 | `Op`（字段 `k` 区分种类） | `op` / `verb` | 语义指令 | `board_op` / `op.verb` | `draw` / `cmd.verb` | — | `draw_op.op.kind` | `draw` / `cmd.verb` | 已有 |
| 指令序号 | 不需要；`Op.id = <utt id>.<n>` | `ord` | `order` | `opSeq` | `serial` | — | `seq` | `serial` | 不引入 |
| 板上的一块（版面单元） | `Block`（layout.ts） | `BoardItem` | `Piece` | `BoardItem` | 场景元素 | — | — | element | 已有 |
| 引用标签 | `#tag`（`jot` / `eq` / `tab` 可带；`mark` / `swap` / `wipe` 引用） | `name` / `on` | `pid` / `host` | `handle` / `ref` / `owner` | element name | — | `ref` | `name` / `on` | v0.5 |
| 写一行字 | `jot <role> := …`（`OpText`，`k:"text"`） | `inscribe` | `jot` | `prose` | `jot` | — | — | `inscribe` | 已有 |
| 文字角色 | `role`：`headline` / `derive` / `remark` / `conclusion`，v0.5 加 `term`、`quote` | `tone` | `genre` | — | — | — | — | `tone` | 扩展 |
| 术语签 | `jot term := 术语 \| 释义` | `termtag` | `termTag` | `termTag` | — | — | — | `termtag` | v0.5 |
| 行内强调 | `Run.mark`：`stress` / `shade` / `rule` / `ring`（脚本里 `**…**`、`==…==`、`__…__`、`[[…]]`） | `accents` + `look`（`stress` / `tint` / `loop` / `underscore`） | `Strip.stress`、`Anno.sort`（`swatch` / `ring` / `rule`） | `shade` / `ring` | — | — | — | `look` | v0.5 |
| 公式 | `eq := <LaTeX>`（`OpMath`，`k:"math"`） | `formula` | `formula` | `formula` | — | — | — | `formula` | 已有 |
| 函数图 y = f(x) | `plot2d`（fig 种类，内核采样） | `graph` | gadget `graph` | `graph` | — | — | — | `graph` | 已有 |
| 数轴 | `line1d`（fig 种类） | `ruler` | gadget `ruler` | `ruler` | — | — | — | `ruler` | v0.5 |
| 脚本写的表格 | `tab`（`OpTab`，`k:"tab"`） | `grid` | `tabular` | `grid` | — | — | — | `grid` | v0.5 |
| 揭示内核表格的单元 | 动词 `grid` → `OpFigGrid`（`k:"fig.grid"`） | — | — | — | — | — | — | — | 已有 |
| 对照两栏 | `tab pair`（表格的预设样式） | `versus` | `versus` | `compare` | — | — | — | `versus` | v0.5 |
| 示意图（整图归一化） | `diagram`（fig 种类；全图一个坐标系，等比缩进框，角上标「示意」） | `sketch` | `sketch` / `FigureShape` | `sketch` | — | — | — | `sketch` | v0.5 |
| 角标记 | `diagram` / `plane2d` 的 `angle` 语句；立体图沿用 `fig.mark`（`rel: arc / right`） | `arcmark` | `arcMark` | `arcmark` | — | — | — | `arcmark` | 扩展 |
| 精确平面构图 | `plane2d`（fig 种类） | §19.3 构图 | — | — | — | — | — | `construct` | v0.8 |
| 展开图 | `net`（`plane2d` 语句 `net F EBC ECD h=…`，`PlaneScene.net` / `NetDecl`；立体图实体 `net(EBC,ECD)`，转下来的点带撇 `D'`） | — | — | — | — | — | — | — | 2026-12 |
| 圆柱 / 圆锥 / 圆台 | `cylinder` / `cone` / `frustum`（solid3d 模板，`base=circle(O; r=…)`，圆周上的点 `rim=A(0)` / `rim2=A1(0)`；`Fig.round` / `RoundBody`） | — | — | — | — | — | — | — | 2026-12 |
| 侧面展开图 | `net F side PA`（`NetDecl.cut` / `laps` / `axis`；扇形、扇环是 `PlaneItem` 种类 `sector`，`arcs` 是圆弧段；立体图实体 `net(PA)`，剪开处的点出现两次 `A`、`A'`） | — | — | — | — | — | — | — | 2026-12 |
| 母线 / 侧面积 / 劣弧 | `slant(body)` / `lateral(body)` / `arc(A, B)`（solid3d 度量；`area(body)` 表面积、`volume(body)`） | — | — | — | — | — | — | — | 2026-12 |
| 参数滑块 | `slider`（`plot2d` 里 `param a in [lo, hi] step s`，内核预算参数族，页面本地切换） | `dial` | — | — | `board_event` | — | `gadget_event` | `dial` | v0.8 |
| 图片卡 | `pic`（v0.5：裁切材料里的题图 `pic D1.q1.fig1`；v0.8：可选的生成插图，缺省关） | `picture` | `picture` | `picture` | — | — | `picture` | `picture` | v0.5 / v0.8 |
| 高亮、圈注、批注 | `mark #tag ~"引文" shade / ring / rule / stress [:= 批注]` → `OpLineMark`（`k:"line.mark"`）；图上 `pulse` / `mark`；材料上 `mat.mark` | `tint` / `encircle` | `swatchOn` / `ringOn` | `shade` / `ring` | — | — | `mark_text` | `tint` / `encircle` | v0.5 |
| 改写已写的块 | `swap #tag := …`（`k:"swap"`） | `amend` | `amend` | `patch` | `amend` | — | — | `amend` | v0.6 |
| 擦掉一块 | `wipe #tag`（`k:"wipe"`） | `erase` | `erase` | `retiredAt` | — | — | — | `erase` | v0.6 |
| 换一页板 | `page`（`k:"page"`） | 清板 | — | — | — | — | — | 全部 `erase` | v0.6 |
| 控件状态 | 会话状态（`poll.result` 画到卡片上），不是 op | `panel_state` | `gadgetState` | `set_control` | `amend` | — | — | `panel_state` | v0.6 |
| 颜色 | `BoardTheme` 的键：`ink` / `accent` / `red` / `blue` / `green` / `amber` / `dim` | `hue`（`pencil` / `signal` / …） | 主题色板 | `look` | — | — | — | `hue` | v0.6 |
| 题卡 | 不引入；原题照片（v0.8 之后是画布上第 0 栏左边的原题卡片 `.lt-matcard`，之前在左栏）+ `mat.mark` 精确引文标注 | 卡片口吻 | `slab*` | — | — | — | 参考题侧栏 | 题卡口吻 | 不引入 |
| 纠错签 | 不引入 | `fixtag` | `fixTag` | `fixTag` | — | — | — | `fixtag` | 不引入 |
| 学生手写 | 不引入 | `scribble` | `scribble` | `scribble` | — | — | — | 学生手写 | 不引入 |

## 4 板面渲染

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 板面视图 | `BoardView`（board.ts） | — | `BoardEngine`、`BoardMount` | — | — | — | 白板挂载组件 | — | 已有 |
| 列、页 | `column`（逻辑宽 560）、`page`（v0.6 起） | `col` | `lane` | `lane` | — | — | — | 列 | 扩展 |
| 排版 | `layoutColumn` → `ColumnLayout` | `FlowCursor`、放置 | `PieceStore`、列流 | `writeHead`、`BoardLedger` | `Scene` | — | — | — | 已有 |
| 文本行 / 同样式的一段 | `Line` / `Frag` | `LineBox` / `Seg` | `Row` / `Strip` | — | — | — | — | — | 已有 |
| 揭示单元（一个词或一个字） | `inkUnits` | `WordCell` | `Grain` | — | — | — | — | 揭示单元 | v0.6 |
| 每个揭示单元的时间窗 | `inkTimes` | — | `slotWindows` | `slots` | — | — | — | — | v0.6 |
| 假笔迹遮罩揭示 | `sweep`（sweep.ts：SVG `mask` + `stroke-dashoffset`） | — | `QuillDriver`、`SweepPath`、`WriteSlot` | — | — | — | — | — | v0.6 |
| 遮罩的前沿 | `sweepFront`（前沿 x 的裁剪矩形） | — | 前沿 x | — | — | — | — | — | v0.6 |
| 笔尖 | `PenTip`（pen.ts，时钟的纯函数） | — | `NibMotion`、`NibCursor` | — | — | — | — | — | v0.6 |
| 手绘内核 | `sketch.ts`（`strokes()`；rough.js generator） | `makeTrails` | `SketchKit` | — | — | — | — | — | v0.6 |
| 一道手绘描线 | `Stroke` | `Trail` | `Trace` | — | — | — | — | — | v0.6 |
| 行内标注的几何 | `MarkPath`（沿用 material.ts） | `InlineAnnot` | `Anno` | — | — | — | — | — | v0.5 |
| 公式排版 | `typesetMath`（MathJax 4 → SVG 路径，矢量） | 公式位图化 | `FormulaPrinter`（位图） | — | — | — | — | KaTeX | 已有 |
| 公式的字形块 | `glyphRuns`（`MathSvg.glyphRuns`，按 x 合并的字形区间） | 墨迹块 | 墨迹块 | — | — | — | — | 公式记号 | v0.6 |
| 测宽 | `Measurer`（`canvasMeasurer` / `estimateMeasurer`） | 测量接口 | `AdvanceMeter` | — | — | — | — | — | 已有 |
| 断行 | `breakLines`（`linebreak` + 中文禁则） | §5.7 断行 | `FlowShaper` | — | — | — | — | — | v0.6 |
| 板书字体 | `BOARD_FONT`、`loadBoardFont` | §5.3 字体族 | `TypeVault` | — | — | — | — | — | 已有 |
| 自动跟随 | `BoardView.follow` + `tracking` | — | `Lens`、`trackingGoal` | — | 跟随 | — | `boardViewStore` 跟随 | — | 扩展（v0.6） |
| 浮层遮挡 | `data-lt-cover` 属性 + `coverInset()` | — | `OcclusionProbe` | — | — | — | `data-occlude` | — | v0.6 |
| 版面指纹（只用于测试） | `layoutDigest` | `geoDigest`、`engineTag` | `layoutStamp` | `fingerprint`、`engineTag` | engine tag | — | — | engine tag | v0.6 |
| 几何回报与持久化 | 不引入（版面由 `lesson.json` 确定性重算） | `layoutReport`、`storedLayout` | — | `geometry_report`、`geometry_confirm` | geometry report / ack | — | `geometry_ack` | geometry report / ack | 不引入 |
| 回放重建 | 不需要（重放 = 时钟回到 0；跳转 = 改时钟） | `rerun` | — | `restored`、`RestoreRunner` | `rebuild`、`HistoryRebuilder` | — | `backfill` | `rebuild` | 不引入 |
| 读屏列表 | `boardReader`（`aria-live` 有序列表，读内核给的中文读法） | — | `OverlayLayer` | — | — | — | 读屏 | — | v0.6 |
| 备课期版面体检 | `boardLint`（Node 端排一遍版） | §19.2 校验反馈 | — | — | — | — | — | `board_check`（运行时上报） | v0.6 |
| 减弱动态 | `reducedMotion` | — | 减弱动态 | — | — | — | 减少动态 | — | v0.6 |

## 5 会话协议（`/ws/session`，每帧 `{t, …}`）

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 握手 | `greet` / `ready` | — | — | `session_ok` | `greet` / `welcome` | `greet` / `welcome` | `greet` / `welcome` | `greet` / `welcome` | 已有 |
| 客户端能力 | `ClientCaps`；迟到就绪后补报 `caps.update{caps}` | — | `CapsProbe` | `caps.wordTimes` | `flags` | `abilities`、`greet.client` | `abilities` | `flags` | 扩展（v0.7） |
| 学生提问 | `ask{text, via}`；打字的旧名 `typed` 等同 `ask{via:"typed"}` | — | — | — | `typed`、`voice` | `typed_msg` | `typed{body}` | `typed` | 已有 |
| 疑似开口 | `barge.onset{utt, ms}` | — | — | — | `voice{begin}` | `voice_edge{rise}` | `voice_edge` | `voice{begin}` | 已有 |
| 整句录音上行 | `utter{id, mime, rate, ms, bytes}` + 一个 WAV 二进制帧 | — | — | — | `voice` + 二进制帧 | 二进制语音帧 | — | `voice` | 已有 |
| 流式录音上行 | `utter.open{id, rate, pre_ms}` → 若干 PCM 二进制帧 → `utter.close{id, reason}` | — | — | — | `voice{begin/end}` + 帧 | `voice_edge` + 帧 | `voice_edge` | `voice{begin/end}` | v0.7 |
| 识别结果 | `asr.partial{id, text}`（v0.7）/ `asr.final{id, text}` | — | — | — | `heard{done}`（下行） | — | `asr_text{firm}` | `heard{done}` | 扩展 |
| 裁决 | `ruling{verdict: commit / resume, reason, qa, turn}` | — | — | — | — | — | — | — | 已有 |
| 回答句 | `live.utt{seq, utt, turn, stream?}` | — | — | — | `say_begin` + `draw` | `voice_open` | `voice_open` | say + draw | 扩展 |
| 回答结束 | `turn.end{resume, turn}` | — | — | — | `phase` 前进 | — | — | — | 已有 |
| 导师状态 | `tutor.state{state: thinking / speaking / idle}` | — | — | `turn_state` | `phase{activity}` | `phase{state}` | `phase{turn, state}` | `phase{activity}` | v0.6 |
| 课内通知 | `notice{code, text}` | — | — | — | `advisory` | — | `advisory{code, text, extra}` | `advisory` | v0.6 |
| 错误 | `error{code, message}` | — | — | — | `fault` | — | `fault` | `fault` | 已有 |
| 暂停 / 继续 | 页面本地 `pause()`，经 `pos{state:"paused"}` 告诉服务端 | — | — | — | `hold` / `unhold` | `freeze` / `thaw` | `hold` / `unhold` | `hold` / `unhold` | 已有 |
| 结束 | 关页面即断开，不发结束消息 | — | — | — | `leave` / `ended` | — | `farewell` / `goodbye` | `leave` / `ended` | 不引入 |
| 下行流式音频帧头 | 8 字节大端：`stream` u32 + `sample0` u32，后接 PCM16LE 24 kHz | — | — | — | 12 字节头 | 12 字节头 | — | 12 字节头 | v0.8 |
| 计量与余额 | 不引入 | — | — | — | `meter` | — | `meter` | `meter` | 不引入 |
| 上传凭证 | 不引入（沿用 REST `/api/materials`） | — | — | — | `upload_pass` | — | `upload_pass` | `upload_pass` | 不引入 |
| 连接状态 | 页面 `Load` + 纯函数 `linkStep(state, event)` | — | — | — | `LinkStore.linkState` | — | `link` | — | 扩展（v0.7） |

## 6 音频

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 采集 worklet | `tap.worklet.ts`（16 kHz、Int16、512 样本一帧） | — | — | — | — | `voice-tap` | — | — | v0.7 |
| 上行总控 | `uplink`（`apps/web/src/voice/uplink/`；每帧一个纯函数 `step()`） | — | — | — | `MicController` | `VoiceInput` | — | — | v0.7 |
| 能量 VAD | `levelVad`（取代 `RmsGate` 和 `Endpointer`） | — | — | — | — | `LevelDetector` | `detector: energy` | — | v0.7 |
| 神经 VAD | `sileroWorker`（Dedicated Worker 里跑 onnxruntime-web + Silero v5） | — | — | — | — | `NeuralDetector`、`NeuralModelLoader` | `detector: neural` | — | v0.7 |
| VAD 种类 | `ClientCaps.vad`：`silero` / `rms` / `none` | — | — | — | — | `DetectorKind` | `detector` | — | 已有 |
| 检测事件 | `onset`（疑似）/ `voiced`（确认）/ `quiet`（说完） | — | — | — | — | `DetectorEdge`（`hint` / `rise` / `fall`） | — | — | v0.7 |
| 语音门 | `gate`：`closed` / `open` / `tail` | — | — | — | — | `SpeechGate`（`shut` / `passing` / `hangover`） | — | — | v0.7 |
| 预录 | `preRoll`（27 帧 ≈ 864 ms；外放时为最近一段像人声的帧加 3 帧引入，最多 47 帧 ≈ 1504 ms，FIX7） | — | — | — | — | `Lookback` | — | 预录 | v0.7 |
| 声学回声门 | `echoGate` | — | — | — | 能量门 | `EchoGuard` | 能量门 | 能量门 | v0.7 |
| 打断后的回声复检 | `echoGate.recheck()` | — | — | — | — | `EchoAudit` | — | — | v0.7 |
| 文本层回声判定 | `is_echo`（`voice/echo.py`） | — | — | — | — | — | — | — | 已有 |
| 打断判决 | `bargeVerdict`（纯函数） | — | — | — | — | `cutInPolicy` | — | — | v0.7 |
| 上行策略 | `micPolicy`（纯函数） | — | — | — | `computeCapture` | `uplinkPolicy` | `micIntent` | — | v0.7 |
| 采集意图 | 只有一个开关 `muted`；权限给了就开 | — | — | — | `auto` / `open` / `silent` | `MicWish` | `micIntent` | — | v0.7 |
| 麦克风状态 | `micState`：`off` / `starting` / `on` / `muted` / `denied` | — | — | — | `SoundStore` | `MicStatus` | `micMode` | — | v0.7 |
| 麦克风权限 | `micPermit`：`granted` / `denied` / `prompt` / `absent` | — | — | — | 权限闸门 | `MicPermission` | `micAccess`、`micBlock` | — | v0.7 |
| 压低导师音量 | `dip`（名表指定的词） | — | — | — | `dip` | `dip` | `dip` | 压低 | 已有 |
| 手动打断 | 空格 / 按钮 → `halt{by:"button"}`；语音门强开 3 s（`forceOpen`） | — | — | — | 手动打断 | `forceListen` | `cutIn()` | 手动打断 | 扩展 |
| 软件 AGC | 不引入（只用浏览器 AGC） | — | — | — | — | `SoftGain` | — | — | 不引入 |
| 整句音频播放 | `AudioEngine`（audio.ts，`AudioBufferSourceNode` 按时钟排程） | — | — | — | — | — | — | — | 已有 |
| 流式播放（环形缓冲） | `ring.worklet.ts` + `streamClip.ts`（只给流式回答） | — | — | — | `SpeechPlayer` | `voice-ring`、`SpeechOut` | — | 30 s 环 | v0.8 |
| 下行重采样 | `resample4`（4 阶 Hermite） | — | — | — | — | `StreamResampler`（线性） | — | — | v0.8 |
| 电平表、声纹条 | `levelMeter`、`voiceBars` | — | — | — | — | `VoiceMeter`、`VoiceBands` | 电平、声纹条 | — | v0.7 |
| 采集看门狗与每课摘要 | `audioDigest` | — | — | — | — | `CaptureWatchdog`、`UplinkTrace` | — | — | v0.7 |
| 导师出声区间 | 不引入 | — | — | — | 导师可听性 | `SpeakerPresence` | `tutorHeard` | — | 不引入 |
| 采集窗口、路由探测 | 不引入 | — | — | — | — | `MicWindow`、`RouteProbe` | — | — | 不引入 |

## 7 界面

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 课程页 | `LessonPage` | — | — | — | — | — | `/lesson` 课中 HUD | — | 已有 |
| 操作坞 | `Dock` + 视图模型 `dockModel` | — | — | — | — | — | 操作坞 `mode` / `hint` | — | v0.7 |
| 倒计时药丸 | `PollTimer` | — | — | — | 待答倒计时 | — | 倒计时药丸 | 待答倒计时环 | v0.6 |
| 选择题卡片 | `PollCard`（块里的 `<button>`） | quiz 构造器 | gadget quiz、`OverlayLayer` | — | — | — | 课中小测卡 | — | v0.6 |
| 字幕 | 底部字幕条（字级高亮）+ 聊天记录（`role="log"`） | — | — | 句子 `said` / `lost` | `CaptionStore` | — | `captionStore`、字幕抽屉 | 字幕 | 已有 |
| 通知 | `NoticeStack` | — | — | — | `advisory` | — | 通知栈 | — | v0.6 |
| 核验图例 | `VetLegend` | — | — | — | — | — | — | — | v0.5 |
| 学习者偏好 | `localStorage` 键 `lt.pref.volume` / `lt.pref.syncMs` / `lt.pref.speed` / `lt.pref.mic` | — | — | — | — | `tutor.earOffsetMs` | `prefStore`、`tutor.pref.*` | — | v0.6 |
| 首次开麦提示 | `micHint` | — | — | — | — | — | 首次「点麦克风」提示 | — | v0.7 |
| 状态文字 | `statusLabel` | — | — | — | — | — | 状态药丸 | — | 已有 |

## 8 核验层（通用档）

| 概念 | 我们的名字 | OPS | RENDER | TIMELINE | PROTO | AUDIO | UI | TEACH | 状态 |
|---|---|---|---|---|---|---|---|---|---|
| 核验层 | `vet`（`services/kernel/kernel/vet/`；`KernelPort.vet`） | — | — | — | — | — | — | `Verifier` | v0.5 |
| 可机检的断言 | `Claim`（等式链、不等式、数值、区间、解集） | — | — | — | — | — | — | 断言 | v0.5 |
| 核验依据 | `VetBasis`（题目原文的数 + 内核事实 + 符号绑定 + 定义域） | — | — | — | — | — | — | `Facts` | v0.5 |
| 核验结论 | `VetState`：`ok`（已核验）/ `open`（未核验）/ `bad`（核验失败，只出现在备课和修复里，不会到学生面前） | — | — | — | — | — | — | 通过 / 未验证 / 失败 | v0.5 |
| 板上的核验标记 | `Op.vet`（`ok` / `open`，精确档不写；一块的结论按 V05 §2.4.2 的合成规则）；讲稿句 `Utt.vet`（G2、G8 不满足时为 `open`）；`Op.vet_why`（未核验的原因，给读屏和悬停）：`parse` / `unbound` / `timeout` / `text` / `needs_check` / `premise` / `unit` / `plot` / `model` | — | — | — | — | — | — | 未验证标记 | v0.5 |
| 推导链 | `chain`（同一 stanza 里连续的 `eq`；`chain=<名>` 可显式指定） | — | — | — | — | — | — | 方程变形链 | v0.5 |
| 前提锚定 | 链头与依据比上才 `ok`；比不上的链头及其后续等价步骤 `vet_why = premise` | — | — | — | — | — | — | — | v0.5 |
| 符号绑定 | `VetBasis.binds`（`a_1` ↔ `a1`、`a_n` ↔ `a(n)`、`S_{10}` ↔ `S(10)`） | — | — | — | — | — | — | 形式化 | v0.5 |
| 数字一致规则 | 规则 2G（通用档，G1–G8；G2 就近、G8 讲稿里的性质结论）；规则 2（精确档，原样） | — | — | — | — | — | — | 口语—板书一致 | v0.5 |
| 修复 | `repair@v2`（核验诊断与编译诊断走同一个修复循环，每步最多 3 轮） | — | — | — | — | — | — | 重写该行 | 扩展 |
| 核验修不好时截断 | `vet_cut`（`notice` 代码，也写进 `Lesson.warnings`） | — | — | — | — | — | — | 改成保守说法 | v0.5 |
| 精确档金样比较 | `fixtures/tools/golden_check.py`（`--mask-timing` 只比内容）、`fixtures/golden/v04.sha256`、`v06-timing.sha256` | — | — | — | — | — | — | — | v0.5 / v0.6 |
| 边备边播丢掉的 poll | `warnings` 代码 `poll_dropped` | — | — | — | — | — | — | — | v0.6 |
| 运行时板面校验回报 | 不引入（备课期 `boardLint` 代替） | §19.2 回报通道 | — | — | — | — | — | `board_check` | 不引入 |

---

## 9 新名字总表（按里程碑）

- **v0.5**：`tier`（`exact` / `general`）、`calc`、`line1d`、`diagram`、`angle`（diagram 语句）、`tab`、`tab pair`、`pic`、`#tag`、`mark #tag …`（`OpLineMark`，`k:"line.mark"`）、文字角色 `term` / `quote`、行内强调 `Run.mark`（`stress` / `shade` / `rule` / `ring`）、`scheme`（`LessonScheme`、`SchemePart`、`kind`：`read` / `idea` / `solve` / `verify` / `recap`）、`aim`、`brief`、`SchemeRail`、`vet`（`VetBasis`、`Claim`、`VetState`：`ok` / `open` / `bad`、`Op.vet`、`Op.vet_why`（含 `premise` / `unit` / `plot` / `model`）、`Utt.vet`、`chain`、`binds`）、规则 2G（G1–G8）、`dual@v1`、`CalcFig.dual`（`agree` / `differ` / `skipped`）、`Fact.vet`、`golden_check.py`、`vet_cut`、`VetLegend`、`Unsupported`（异常）、提示词 `fig@v2` / `scheme@v1` / `script@v2` / `repair@v2`、`PrepProgress.step` 新取值 `scheme` / `vet`、`LessonState.tier`。
- **v0.6**：`poll`、`opt`、`expect`、`wait_ms`、`why=`、poll 讲稿行 `+` / `-` / `=`、`polling`、`reply`、`poll.result`（`outcome`：`right` / `wrong` / `unclear` / `question` / `skipped`）、`poll.timeout`、`poll.result.utts`、`poll_dropped`、`judge`、`tutor.state`、`notice`、`PollCard`、`PollTimer`、`NoticeStack`、`swap`、`wipe`、`page`、`b0`、`stanza.ready`（备课 SSE 事件）、`REVEAL_COST`、`pen_queue`、`sweep`、`sweepFront`、`PenTip`、`sketch.ts`、`Stroke`、`inkUnits`、`inkTimes`、`glyphRuns`、`breakLines`、`OutputLatency`、`syncMs`、`FrameCadence`、`BoardTheme`、`boardReader`、`boardLint`、`layoutDigest`、`reducedMotion`、`data-lt-cover`、`speed`、`lt.pref.*`、提示词 `live@v2`、临场回答里的演算行 `% <calc 语句>`。
- **v0.7**：`uplink`、`tap.worklet.ts`、`levelVad`、`sileroWorker`、`onset` / `voiced` / `quiet`、`gate`（`closed` / `open` / `tail`）、`preRoll`、`echoGate`、`bargeVerdict`、`micPolicy`、`muted`、`micState`、`micPermit`、`forceOpen`、`levelMeter`、`voiceBars`、`audioDigest`、`Dock`、`dockModel`、`micHint`、`linkStep`、`utter.open` / `utter.close`、`asr.partial`、`caps.update`、`ready.stream`、`StreamSttPort` / `SttStream`。FIX7 补充：`FrameClock`（`uplink/clock.ts`，按 worklet 的上下文时钟给上行帧定采集时刻）、`PRE_ECHO_FRAMES` / `PRE_LEAD` / `PRE_GAP`（预录）、`STREAM_STALL`（服务端流式识别「卡住」的失败码）。
- **v0.8**：`stream`、`sample0`、`live.times`、`live.sealed`、`ring.worklet.ts`、`streamClip.ts`、`resample4`、`plane2d`、`slider`、`pic` 的生成插图、`TtsPort.stream`。FIX8 补充：`Player.sealOpenStreams`（`turn.end` 时把被取消、没有 `live.sealed` 的流按已到的音频长度封上）、`StreamClip.sealed` / `receivedMs`、`boardscript/say_units.py`（`check_after_slot`：槽位后面说的单位词要和事实的单位一致）、`detail_utts` / `writer_rules`（`prep/pictures.py`）、`BoardScriptToolchain.picture_details` / `pictures_on`。
- **2026-12（展开图）**：`net`（plane2d 语句）、`NetDecl`、`PlaneScene.net`、solid3d 实体 `net(…)`、带撇的点名（`D'`）、`boardscript/net.py`（`chain` / `names` / `points`）、`kernel/plane.py` 的 `unfold`、`board-runtime/src/net3d.ts`（`netPose` / `netNames` / `netHinge` / `netMoved`）、`NET_TURN_PX`、提示词 `fig@v3` / `scheme@v4` / `script@v5` / `stanza@v4`。
- **2026-12（圆柱、圆锥、圆台）**：模板 `cylinder` / `cone` / `frustum`、`rim` / `rim2` / `slant` 键、底面 `circle(…)`、`RoundBody` / `Fig.round`、度量 `lateral` / `slant` / `arc`（`area` / `volume` 的 `body`）、`net F side PA`（`NetDecl.cut` / `laps` / `axis`）、`PlaneItem` 种类 `sector` 和 `arcs`、`boardscript/net.py` 的 `side_cut` / `side_names` / `side_outline`、`kernel/templates.py` 的 `Round` / `build_round`、`kernel/plane.py` 的 `unfold_round` / `_exact_angle`、`board-runtime/src/round3d.ts`（`roundGeo` / `rimRuns` / `silhouettes` / `roundSegVisible` / `sideCut` / `sideNames` / `sidePose`）、`fig3d.netShape`、点名里中间的撇（`AA'A1'A1`）、提示词 `fig@v6` / `scheme@v8` / `stanza@v7` / `script@v8`。
- **2026-12（讲法：留余地、展开图太早、角用度）**：槽位格式 `:rad`、`boardscript.nodes.slot_form` / `SLOT_FORMATS`（角的槽位默认角度制）、`[讲法] 留余地`（`teaching.hedged_verdict`、`HEDGES`）、`[讲法] 展开图太早`（`teaching.early_net`、`net_figs`、`net_keys`、`EARLY_KINDS`）、`check_scheme` 的 `net`、修复原因 `讲法:留余地` / `讲法:展开图太早`、提示词 `scheme@v5` / `script@v6` / `stanza@v5`。

## 10 一词多义：读规格时特别注意

| 词 | 在规格里 | 在我们这里 | 处理 |
|---|---|---|---|
| `ask` | 导师的提问（TEACH `awaiting.ask`、UI `connStore.ask`）；文字口吻「提问句」（OPS） | 模型层语句 `ask <名> = …`（向内核要一个量）；上行消息 `ask`（学生提问） | 我们已经一词两义，导师提问绝不再叫 ask，叫 `poll` |
| `check` | `board_check`（客户端回报降级） | 模型层语句 `check <ask> == <式>`（核对最终答案） | 版面检查叫 `boardLint`，核验层叫 `vet`，导师提问叫 `poll`；`check` 不再派新义 |
| `slot` | 口语考试的发言权（PROTO、UI；AUDIO 叫 `mic_baton`） | 内核槽位 `{=F.x}` / `{?F.c}` | 发言权不做；时间窗叫 `inkTimes`，不叫 slots |
| `grid` | 表格指令（OPS、TIMELINE、TEACH） | 动词 `grid` = 揭示内核表格的单元（`fig.grid`） | 脚本写的表格另叫 `tab` |
| `utter` | 导师语音段的声明（OPS 的动词） | 上行消息 `utter`：学生一句录音 | 方向相反，规格的这个词不进来 |
| `anchor` | 书写锚点 `{say_id, word_no}`（PROTO、TEACH） | 材料 OCR 锚点 `AnchorIndex` / `AnchorBlock` / `AnchorLine` | 我们的对应物是提示点 `@n`（字符偏移） |
| `cue` | `{utter, word}`（词号） | 脚本节点 `Cue`（`@n`，字符偏移） | 单位不同；不引入词号 |
| `stanza` | UI 的路线图一步（`stanzas[{id, label, gist}]`） | 课的一段（`Stanza{id, title, brief, utts}`） | 保持我们的结构 |
| `say` / `utt` | say = 一段话，utt = 整数流号 | `Utt` = 一句讲稿对象，`Utt.say` = 它的文字 | 流式的整数流号叫 `stream` |
| `round` / `turn` | 对话回合（PROTO / TEACH 叫 round，UI 叫 turn） | `turn`：临场回答的轮次 | 不引入 round |
| `phase` | 服务端回合阶段（三份规格三套取值） | 页面 `VoicePhase`、`load.phase` | 服务端状态叫 `tutor.state` |
| `track` | AUDIO 的流号；TIMELINE 的 `VoiceTrack` | `Track` = 时间线上的主轨 / 回答轨 | 流号叫 `stream` |
| `BoardItem` | 板上元素记录（OPS、TIMELINE） | layout.ts 里版面输入的联合类型 | 板上元素叫 `Block`；规格的写「元素记录」 |
| `span` | RENDER 的区间进度函数 | `PlotFig.span`（函数图的定义区间） | 不派新义 |
| `verdict` | 小测结果（PROTO）；题卡对错（OPS） | `ruling.verdict`（`commit` / `resume`） | 判分结果叫 `outcome` |
| `echo` | AUDIO 的声学回声门 | `voice/echo.py`：转写文字层的回声判定 | 声学的叫 `echoGate`，文档里写清两层 |
| `capture` | 是否上行麦克风帧（PROTO、AUDIO） | `capture.ts`：v0.4 录一句的录音器 | v0.7 拆进 `uplink/`，概念叫上行 |
| `fallback` | AUDIO 的延迟估计来源 | `_fallback` 分支、`FallbackTts` | 延迟来源用 `default` |
| `probe` | AUDIO 的 `RouteProbe` | `POST /api/settings/probe`（试连） | 不派新义 |
| `scheme` / `plan` | TEACH 的 `Planner`、`PlanState` | `scheme`：备课时的课纲方案 | 不用 plan / syllabus |
| `jot` | PROTO、RENDER 的写字指令 | `jot <role>` | 同义同名（巧合），不引入对方的参数（`tone`、`accents`） |
| `greet` / `typed` / `dip` | 同义 | 同义 | 名表指定用这几个词，保持 |
| `ready` | AUDIO 输入就绪；PROTO `attachment_ready` | 下行 `ready`（握手应答），也是课程状态 `ready` | 都不改 |
| `stream` / `turn` | UI 的 `cut_in{turn, stream, heardMs}`：回合号、语音流号 | `turn`（已有）、`stream`（v0.8 流号） | 同义同名（巧合），保持 |
| `quote` | OPS `tint{quote}`：阅读材料里的引文 | 文字角色 `quote`：引用学生的问题 | 不派规格的义 |
| `shade` / `ring` / `rule` | TIMELINE 的标注种类；RENDER 的 `Anno.sort` 用 `ring` / `rule` | 材料标注样式 `MatStyle`，v0.5 起也是板书行内强调和 `mark #tag` 的样式 | 意思一致，沿用一组名字 |

---

名表检查：两份文件复制到临时目录的 `docs/handoff/` 下，用 `scripts/py python scripts/check-names.py --root <临时目录>` 检查（`docs/GLOSSARY-V05.md` 和 `docs/V05-ARCH.md` 还不在 `ROOTS` 里；WP5-A 把它们加进去）。结果见 `V05-ARCH.md` 文末。

2026-12-11 修订（对抗式评审，见 `V05-ARCH.md` 文末「修订记录」）：新增 `dual@v1`、`CalcFig.dual`、`Fact.vet`、`vet_why` 新取值 `premise` / `unit` / `plot` / `model`、规则 G8、`poll.result.utts`、`poll_dropped`、`golden_check.py`；读屏的中文读法改由内核给出（不用 speech-rule-engine）。修订后两份文件重新用 `--root` 检查。
