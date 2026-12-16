# v0.9 架构：整卷入库、题库与索引、批量备课

日期：2026-12-14。基线：v0.8 之后的工作树（聊天式首页 [`docs/handoff/CHAT.md`](handoff/CHAT.md)、画布板面、备课 harness 为默认引擎）。名字沿用 [`docs/GLOSSARY-V05.md`](GLOSSARY-V05.md)；本文新增的名字集中在 §11，正文第一次出现时加反引号。

用户的反馈（原话）：「目前纯纯是对话框，一次只能处理一个题目，用户传一堆试卷完全无法处理，且没有综合高效完善的资料库与索引架构」。

目标：一次拖进一堆试卷（多页 PDF、一组照片、整段粘贴的文字），自动切成一道道题，进**题库**；题库可按卷浏览、按条件筛选、全文搜索；选中多道题**批量备课**，在后台排队、限并发、限花费、可暂停、重启后接着跑；点开任意一道题就用现有的课堂面板听课。聊天首页照常处理单道题。

依据（为核对现状读过的代码和文档，下文「现状」只写这些文件里能看到的事实）：

- 文档：`README.md`、`docs/DEPLOY.md`、`docs/DEVELOPMENT.md`、`docs/HISTORY.md`、`docs/handoff/CHAT.md`、`docs/V05-ARCH.md`（体例）。
- ingest：`services/ingest/ingest/{app,layout,ocr,index,resolve,store,render}.py`。
- tutor：`services/tutor/tutor/api/routes.py`、`app.py`、`sessions/{store,search,api}.py`、`prep/{pipeline,store,materials,wiring,config}.py`、`prep/harness/budget.py`（只读）、`modelport/{replay,provider}.py`、`providers/base.py`。
- 网页：`apps/web/src/chat/*`、`App.tsx`、`lessonSource.ts`。
- 契约：`packages/contracts/contracts/{anchor,rest,settings,lesson,gen}.py`。
- 本机数据目录的大小与 `meta.json` 里的用量（只看了 `data/lessons/`、`data/materials/` 的文件大小和 `usage` 计数；**没有打开** `data/settings/`）。
- 草稿目录里的一次性探针（§2.3），不进仓库。

约束（用户给定）：不下载任何新模型；客户端不引入 GPL / AGPL；Python 依赖用 uv 装进现有两个环境（main / ingest），JS 用 pnpm；新库要核许可；不用保留名表里的名字（`scripts/py python scripts/check-names.py` 0 命中）；不打开 `data/settings/` 和 `providers.json`；DEPLOY 里的「单用户、无鉴权、单进程」前提不变；`services/tutor/tutor/prep/harness/*` 与 `docs/PREP-HARNESS.md` 由别人在改，本设计不改它们。

---

## 0 决定

1. **整卷先切题，每道题变成一份普通材料。** 切出来的每道题由 ingest 按题的区域裁图、拼接，连同已有的 OCR 字框换算坐标，存成一份标准的 `data/materials/m…`（块 `q1`、`q1.L1…`、`q1.fig1`，与今天单题照片一模一样）。下游的备课、锚点、划线、课程缓存**一行不改**就能用。这份派生材料叫 `题材料`（`question material`）。
2. **题库是 tutor 里的一个新 SQLite 文件 `data/library.db`**，用标准库 `sqlite3`、WAL、带编号的迁移（`PRAGMA user_version`）。不并进 `sessions.db`：生命周期不同（题库的派生表可整体重建），备份和迁移也分开。不引入 ORM、不另起数据库服务（§4.1）。
3. **ingest 仍是无状态的计算服务**，只加「按页」的接口：栅格化、取 PDF 文字层或 OCR、版面（分栏、题号、答案区、姓名栏）、确定性切题、裁题材料。编排、存库、调模型都在 tutor（ProviderHub 在 tutor 进程里）。OCR 锁从「整份文件」改成「一页」，批量导入时聊天里的单题上传最多等一页（§3.1）。
4. **确定性切题是主路，模型辅助是可选的第二遍**：只对置信度低的页、且配置了 `vision` 或 `task` 角色、且在预算内时自动跑；模型只能引用已有的行号和图号，输出过校验才采用，否则保留确定性结果并标「待校对」。切错了有**人工校对**界面（合并、拆分、改框、标答案、涂掉）。
5. **答案与解析不进题材料。** 卷面「参考答案」区和题内的【答案】【解析】行从裁图里涂白、不进题目文字、不进全文索引、不给写课模型；单独存，只在题库详情里折叠显示，备好课后用来**对照**（§5.6）。
6. **姓名栏不入库。** 首页卷头匹配「姓名 / 班级 / 学号 / 考号 / 准考证号 / 座位号」的行：文字丢弃、页面图上涂白，缺省开启（§8）。
7. **全文检索用 FTS5 + 预先切好的汉字二元组**，不装分词词典、不下载模型。探针实测 FTS5 自带的 `trigram` 分词查不到两个字的词（§2.3），所以自己切二元组、用 `unicode61` 分词器建索引；单字查询退到字面扫描。公式文字先规整（上标、下标、全半角、OCR 与 LaTeX 写法统一）。
8. **同题复用课，近似题只提示。** 题干规整后完全相同（沿用 `modelport.replay.problem_key`）且题图感知哈希相近，才共用一节课；只差一个数的近似题（沿用 `text_similarity` 与 `key_difference`，即今天「和样例很像」那套）**不复用**，只在题库里标「相似题」并说出哪里不同。这与 FIX3 §1 的原则一致：差一个数，答案就不同。
9. **批量备课走持久化队列**：队列在 `library.db`，重启（含 `pnpm dev` 的 `--reload`）后接着跑；批量任务默认并发 2，聊天和「现在就听」的题不排队；按失败原因决定重试；单课的上限仍是 harness 的 `PrepBudget`，另加**每批**和**每天**的花费上限（§6）。
10. **花费按钱算要有单价。** 今天备课只记 token（`meta.json` 的 `usage`），没有单价。v0.9 在设置页的模型表里加可选的单价（元 / 百万 token）；填了就按元算预算，没填就按加权 token 算（§6.4）。
11. **界面放在聊天外壳里**：`/library` 是聊天客户端的另一个视图，左栏会话列表照旧，课堂仍是同一个 `LessonPage embed` 面板。题库里点开一道题才建会话（批量备课不刷屏左栏）。聊天输入框可以一次附多个文件，多文件或多页 PDF 引到题库导入；一张照片里切出几道题时让用户挑一道（§7.6）。
12. **分三个里程碑**：v0.9a「整卷能进、能点开听」（端到端，第一件事就交付价值）→ v0.9b「能搜、能批量备课」→ v0.9c「能校对、模型辅助、对答案」。每个里程碑只用 mock 和本机合成的样卷就能测完（§10）。

---

## 1 范围

| 做 | 不做（v0.9） |
|---|---|
| 一次导入多个文件：PDF（含多页、带文字层或纯扫描）、照片组、粘贴的整卷文字 | Word（`.docx`）试卷：提示「另存为 PDF 再导入」（§12.3 Q15） |
| 切题：题号、大题、小问、选择题选项、分栏、跨页 / 跨栏的题、题图归属、答案区和题内答案解析分离、卷头姓名栏 | 识别学生的手写作答、批改、给分 |
| 确定性切题 + 可选的模型辅助切题 + 人工校对 | 手写题目的 OCR（RapidOCR 对手写效果差，原样入库、标低置信） |
| 题库：卷 → 大题 → 题 → 小问；题材料；课、会话的关联；元数据；考点树；规则打标、可选的模型打标；同题 / 相似题 | 向量检索、语义搜索（需要嵌入模型或付费接口） |
| 全文检索（汉字二元组）、筛选、分页、高亮；索引重建命令 | 在线题库抓取、导出成 Word / PDF 试卷、组卷 |
| 持久化备课队列：优先级、并发、单课 / 每批 / 每天的花费上限、暂停 / 继续 / 取消、重试、重启续跑；同题共用课 | 多用户、账号、共享题库、云同步 |
| 题库界面：卷列表、卷视图、搜索结果、多选批量备课、队列条、校对；键盘与窄屏 | 给学生的「做题模式」（先做后听）：留到以后 |
| 隐私：姓名栏不入库、日志不写题目和答案文字、源文件导入后删除 | 自动识别并涂掉作答痕迹（只提供手动「涂掉」） |

---

## 2 现状（读代码与探针所得）

### 2.1 已经有的

| 部分 | 现状 | 出处 |
|---|---|---|
| 上传 | `POST /api/materials` 收一个 multipart `file`，上限 40 MB，原样转给 ingest；页面输入框一次只能附一个文件（`<input type="file" accept="image/*,application/pdf">`，没有 `multiple`） | `api/routes.py` `read_upload`，`chat/Composer.tsx` |
| 栅格化 | PDF 用 pypdfium2 按 200 dpi、长边不超过 2400 px 渲染，**最多 20 页**；照片按 EXIF 转正 | `ingest/render.py` |
| OCR | RapidOCR，单字框；一把全局锁 `_lock`，一次一页 | `ingest/ocr.py` |
| 版面 | 文件头注释写明「v0.1 handles a single column」：按行中心的 y 排行、行内按 x 排；题号正则 `_QSTART` 认「17.」「3、」「例2」「第5题」；题图是去掉文字后的大块墨迹连通域，按「题块所占的纵向区间」分给题 | `ingest/layout.py` |
| 锚点索引 | 一份材料的所有页的块按顺序编号 `q1…qn`、`t1…`；材料 id = `m` + 文件 sha256 前 12 位，同一文件再传不重做 | `ingest/index.py`、`ingest/app.py` |
| 构建锁 | `_building` 锁住**整份文件**的构建：一份 20 页 PDF 在 OCR 时，别的上传都要等 | `ingest/app.py` |
| 存储 | `data/materials/<id>/{index.json, meta.json, source, pages/<n>.png}`，临时目录写好再改名 | `ingest/store.py` |
| 一份材料 = 一节课 | `POST /api/lessons {material_id}` 用整份材料备**一节**课：`problem = bundle.material.text`，即所有行拼起来。一张多题的卷子会被当成一道「题」，连同卷面答案一起交给写课模型 | `prep/pipeline.py` `_prepare`，`prep/materials.py` |
| 备课任务 | 进程内 `dict[lesson_id, asyncio.Task]`，**没有并发上限**；未完成的任务留 `job.json`，重启后续跑，异常退出 3 次放弃；同一请求在跑就并入 | `api/routes.py` `start`、`resume_jobs` |
| 课程缓存 | 课 id 由材料 id / 文字哈希而来；`lesson_key` = 题（规整文字或材料 sha256）+ 写课提示词摘要 + 模型；命中直接返回，不调模型 | `prep/store.py` `lesson_id_for`，`prep/pipeline.py` `lesson_key` |
| 清理 | 每次新任务先删 `LT_LESSON_TTL_DAYS`（缺省 7）天没用的上传课，只保留会话用到的（`keep=sessions.lesson_ids`） | `api/routes.py` `prune` |
| 花费 | 只记 token：`meta.json` 的 `usage`（calls、input、cache read / write、output）与每次调用一行 `calls`；harness 每节课有 `PrepBudget`（缺省 24 次调用、输出 12 万、输入 40 万 token、720 秒）。**没有单价、没有钱**；只有评测脚本 `eval_run.py` 用一张写死的参考单价（USD 3 / 15 / 0.3 / 3.75 每百万）算相对成本 | `prep/pipeline.py` `prepare`，`prep/harness/budget.py`，`fixtures/tools/eval_run.py` |
| 会话 | `data/sessions.db`：`sessions`、`messages`、`meta`；搜索是 `INSTR(LOWER(..))` 字面匹配、不排序；状态每次读时由 LessonStore 算 | `sessions/store.py`、`sessions/search.py` |
| 相似题 | `problem_key`（全半角、空格、句读宽容；大小写、数字、正负号、上标、括号严格）、`same_problem`、`text_similarity`（difflib 比率）、`key_difference`（「Aa」→「aa」）。只用于样例重放和「和样例很像」的提示 | `modelport/replay.py` |
| 题目卡 | harness 的步骤 A 写 `ProblemCard`（小问、每问的 `kind`、方法族 `methods`），存为课目录里的 `card.json` | `contracts/lesson.py`、`contracts/gen.py` |
| 模型角色 | `vision`（读题图）、`task`（小任务，回落到写课模型）；请求角色经 `REQUEST_ROLE` 映射 | `providers/base.py` |
| 网页 | 聊天客户端：左栏会话、线程、课堂面板（`LessonPage embed`）；有会话在备课时每 2 秒轮询列表；没有题库视图 | `chat/ChatApp.tsx`、`chat/Sidebar.tsx` |

### 2.2 缺的

1. 多文件上传、整卷导入、按页进度、单页失败不拖累整份。
2. 分栏、跨页、答案区、卷头的处理；题级的切分和裁图。
3. 题库：卷 / 题 / 小问的数据模型、元数据、考点、检索、分页。
4. 备课的排队、并发上限、按钱的预算、暂停取消、按原因重试。
5. 批量备课出来的课会被 7 天清理删掉（`keep` 只认会话）。
6. 在题库里浏览、筛选、多选、校对的界面。

### 2.3 探针（草稿目录里的一次性脚本，2026-12-14）

| 探针 | 结果 |
|---|---|
| 现有版面跑 `fixtures/golden/d1…d6.png`（1600×900） | 每张都是 1 个题块（d1、d2、d5 另有 1 个题图），每页 0.3–1.0 秒 |
| 本机宋体（`Songti.ttc`，26 px）画一张双栏合成卷（1240×1754：卷头含姓名、选择题 3 道含选项和一幅三角形图、解答题 17–19 带小问、右栏底部「参考答案」） | 1.3 秒。**两栏交错**：`q2` 里先是左栏「1.已知集合…」再是右栏「(1)求f(x)的单调区间」；题图被分给了答案块；「1.A2.A3.CD=12/5」「17.a=2n…」被当成两道题；「姓名：张小明…」落在文字块 `t1` 里 |
| 同一张卷的 OCR 字符 | **上下标丢失**：「x²-3x+2」→「x-3x+2」，「aₙ」「a₁」→「a」，「x³」→「x」（同一字体放大到 d3 的字号时「x³」认得出）；「D. ∅」丢了「∅」；选项间的空格没了（「A.(1,2)B.(0,2)」） |
| 40 行的分栏原型：取中间 30%–70% 宽度里被行框覆盖最少的 x 当栏缝，通栏行先排，再左栏、右栏；题号按「期望下一个号」顺序接受；「参考答案」之后进答案区 | 顺序完全正确：Q1、Q2、Q3、Q17、Q18、Q19，答案行单列；栏缝处只有 2 行跨过（都是卷头通栏行） |
| Chrome 无头打印 HTML 成带文字层的 PDF，pypdfium2 `get_text_range` | 文字准确，含「x³」「∅」；HTML 的上标 `<sup>2</sup>` 读成单独一行「x\r\n2」，下标 `aₙ` 读成「an」：**上下标要靠 `get_charbox` 的基线和字高还原**，不能只拿纯文字 |
| SQLite 版本 | main、ingest 两个环境都是 3.50.4（FTS5、`trigram`、`contentless_delete` 都可用） |
| FTS5 `trigram` | 「单调递增」查得到，两个字的「单调」**0 条** |
| 自切汉字二元组 + `unicode61`，5 万条约 250 字的合成题 | 建索引 7.0 秒；短语查询 1–3 毫秒；「单调递增」→「单调 调递 递增」短语命中；`f(x)`、`2ax` 命中；单字不进索引 |
| 页面图格式（一张 1600×900 的上传页） | PNG（optimize）1401 KB，WebP 质量 90 为 169 KB，WebP 无损 934 KB |
| 本机课程目录 | 58 节课 297 MB（每节 2–6 MB，51–70 个音频文件，含 1.25 / 1.5 倍速）；`data/cache` 369 MB |
| 模型写的课的用量（5 份 `meta.json`） | 15–19 次调用；未缓存输入 1.2–2.8 万、缓存读 7.4–15.6 万、缓存写 0.4–3.9 万、输出 0.6–1.3 万 token；按 `eval_run.py` 的参考单价约 **$0.18–0.44 一节**。100 道题一批约 $20–40 |

结论：确定性切题可行，但必须先解决分栏顺序、答案区和题号序列；OCR 会丢上下标，带文字层的 PDF 应优先读文字层；检索不能直接用 `trigram`。

---

## 3 整卷批量入库

### 3.1 流程与进程分工

```
浏览器                    tutor（7860）                                   ingest（7862）
多文件拖入 ──逐个上传──▶ /api/library/imports/{bid}/files                写 data/papers/<pid>/in/<k>（tutor 写）
                          │ 文件 sha256 → 已入库则标「重复」，不再处理
「开始导入」 ───────────▶ 导入任务 ImportRunner（库里持久化）
                          ├─ POST /papers/{pid}/files/{k}/pages ─────────▶ 栅格化全部页 → pages/<n>.webp；每页是否有可用文字层
                          ├─ 逐页 POST /papers/{pid}/pages/{n}/layout ───▶ 文字层或 OCR（每页一把锁）→ 纠斜 → 卷头涂白 → 分栏 → 行分类
                          │                                                 → layout/<n>.json（PageLayout）
                          ├─ POST /papers/{pid}/split ───────────────────▶ 跨页确定性切题 → SplitPlan（含置信度）
                          ├─（可选）低置信页走 split@v1（vision / task 角色），校验后合并
                          ├─ 逐题 POST /papers/{pid}/crop ───────────────▶ 题材料 data/materials/m…（拼图 + 换算锚点）
                          ├─ 写 library.db：卷、大题、题、小问、选项、答案、元数据、规则考点、索引、去重
                          └─ SSE /api/library/events：import 进度、paper 变化
```

- **共享数据目录**：tutor 把上传文件写到 `data/papers/<pid>/in/`，ingest 从同一目录读，不再把几十 MB 的文件经 HTTP 转一遍。DEPLOY 已要求两个进程用同一个 `LT_DATA_DIR`。目录归属：`in/` 归 tutor，`pages/`、`layout/`、`split.json` 归 ingest，`data/materials/` 仍归 ingest，`library.db` 归 tutor。
- **一页一把锁**：ingest 新增的页级接口和现有 `POST /materials` 都在每一页的 OCR 前后拿锁（今天 `_building` 锁的是整份文件）。批量导入 200 页时，聊天里的一张照片最多等当前这一页（实测 0.3–1.3 秒，2400 px 的扫描页估计 2–4 秒）。
- **单页失败隔离**：某页栅格化、OCR 或版面出错，该页记 `failed` 和原因码，其余页照跑；切题时这一页的位置留空，卷状态为「部分完成」，页面上能单独「重试这一页」。某道题裁图失败只影响这道题。
- **进度**：导入任务每完成一页、每切完一份卷就写库并发一个 `import` 事件（文件名、页 n / 共 m、当前步骤、已切出几道题）。
- **重启续跑**：导入任务和每页状态都在库里；tutor 启动时把 `running` 的导入任务改回 `queued` 接着跑，已完成的页不重做（`layout/<n>.json` 在就跳过）。

### 3.2 输入的三种形态

| 形态 | 怎么成卷 | 备注 |
|---|---|---|
| PDF | 一个文件一份卷 | 上限 **100 MB、200 页**（题库导入单独的上限，聊天上传仍是 40 MB / 20 页）；tutor 的 `read_upload` 已支持 `cap` 参数 |
| 照片组 | 一次拖入的照片缺省合成**一份卷**，按文件名自然序排页；导入对话框里可以改成「每张一份」、可以上下移动页序 | 照片单张仍按 40 MB |
| 粘贴的文字 | 一段文字一份卷 | 走同一个行分类器（§3.4），没有页和坐标；题材料用现有的 `text_material` |

**幂等**：每个文件的 sha256 记在 `source_files`；照片组的卷 id 由排好序的各文件 sha256 再哈希而来（`pp` + 12 位十六进制）；同一个文件再传，导入项直接标「已在题库：《…》」，不重跑。题材料的 id 由拼好的题图内容而来（沿用 `material_id_for`），所以同一道题重切一遍，材料 id 和课 id 都不变。

### 3.3 一页的版面（ingest，`PageLayout`）

1. **文字来源**：PDF 页先试文字层（pypdfium2 `PdfTextPage`）。可用的条件：本页字符 ≥ 30，其中可打印、非私用区字符 ≥ 90%。可用时按 `get_charbox` 得到每个字的框，**按基线偏移和字高还原上下标**（比所在行基线高出 ≥ 0.25 行高且字高 ≤ 0.75 倍的记为上标，低出的记为下标），在文字里写成 `x^2`、`a_n`（连续两个以上的上 / 下标字加花括号：`x^{10}`、`a_{n+1}`），字框照旧一字一框；记号 `^ _ { }` 各占一个零宽字框（放在下一个字的左缘），所以行文字仍等于各字拼接（`AnchorLine` 的规则，WP9-0 定）。不可用（扫描件、字体没有 ToUnicode 的乱码）时走 OCR。照片一律 OCR。
2. **纠斜**：取 OCR 行框上边的中位角度，超过 0.5° 时只在**坐标上**旋转到水平再做后续判断，不重跑 OCR；存下来的字框仍是原图坐标（`resolve` 本来就按行的方向画框）。
3. **页眉页脚**：多页间同一纵向位置重复的行、匹配「第 n 页 / 共 n 页」「- n -」的行标为 `noise`。
4. **卷头姓名栏**（缺省开）：第一页、第一道大题或题号之前、匹配 `姓名|班级|学号|考号|准考证号|座位号|学校` 的行：文字不写进 `PageLayout`，在页面图上涂白，只记一个计数（§8）。
5. **分栏**：在去掉通栏行（宽度 > 0.6 页宽）之后，取页宽 30%–70% 区间里被行框覆盖最少的 x 当栏缝；跨过栏缝的行数 ≤ 5% 时认定双栏，再在每栏里递归一次找三栏（A3 横排卷）。阅读顺序：栏缝之上的通栏行 → 各栏自上而下 → 栏缝之下的通栏行。这是 XY 切分的简化做法，自己写，不引库。探针（§2.3）证实对双栏合成卷正确。
6. **题图**：沿用 `layout.find_figures` 与 `split_figure_labels`（不改），只把题图归到所在栏。
7. **行分类**（全部是正则，作用在「NFKC 前先把上标换成 `^n`」的文字上，复用 `problem_key` 的 `_SUPER` 表）：

| 类 | 规则（要点） |
|---|---|
| `section` 大题 | `^[一二三四五六七八九十]{1,3}[、.．]` 后接「选择 / 单项选择 / 多项选择 / 填空 / 解答 / 判断 / 实验 / 计算 / 非选择」等；同时抽出「本题共 n 小题，每小题 m 分」 |
| `qstart` 题号 | 今天的 `_QSTART` 加上「n．」全角点、「n.（12分）」；**且**行首在本栏左缘 1.5 个行高以内（防止正文里的「x=1.」） |
| `part` 小问 | `^[（(]\s*(\d{1,2}|[ⅰⅱⅲⅳ]|i{1,3}|iv)\s*[)）]`、`①…⑩` |
| `option` 选项 | `(?:^|\s|[)）])([A-DＡ-Ｄ])\s*[.．、]`，一行可以有多个（「A.(1,2)B.(0,2)」切成两项） |
| `answer_head` 答案区 | `^(参考)?答案(及|与)?(解析|评分标准|详解)?\s*$`、`^(参考答案|答案解析)` |
| `answer_inline` 题内答案 | `^【?(答案|解析|详解|分析|点睛|点评)】?[:：]?` |
| `caption` 图注 | `^图\s*\d+` |
| `title` 卷名 | 第一页通栏、字高 ≥ 1.2 倍中位行高，含「试卷 / 试题 / 考试 / 测试 / 卷」 |

### 3.4 跨页切题（确定性，`split.py`）

输入是一份卷所有页的 `PageLayout`，按阅读顺序拼成一条行流。

1. **题号序列**：期望号从第一个 `qstart` 的号开始；接受一个 `qstart` 的条件是号 = 期望号，或在期望号之后 1–3 以内（记一个「缺号」标记），或紧跟在 `section` 行之后（大题之间常常续号、也有重新从 1 开始的卷子）。不满足的 `qstart` 当正文。进入答案区后不再接受题号。
2. **题的范围**：从接受的题号行到下一个接受的题号行（或 `section`、答案区、卷尾）之前；跨栏、跨页时自然续上，记下每一段的 `(页, 矩形, 行号列表)`。
3. **大题与题型**：题属于它前面最近的 `section`；题型先看大题名（选择 / 多选 / 填空 / 解答 / 判断），没有大题名时看内容：有 ≥ 2 个选项 → 选择题，有「＿＿」或「（　）」空位且没有小问 → 填空题，否则解答题。分值取「（12 分）」或大题里的「每小题 m 分」。
4. **小问与选项**：在题的文字里按 `part`、`option` 切出小问（字符区间）和选项（标号 + 文字），供界面显示和后续按小问讲。
5. **题图**：同栏内与题的纵向范围重叠最多的题图归这道题；没有重叠的归同栏里紧挨在它上面的题；有图注「图 n」时优先归文字里提到「如图 n」的题。
6. **答案**：答案区按题号再切一遍，第 n 段归第 n 题；题内 `answer_inline` 行到下一道题之前的行归本题。答案行一律进 `answer_lines`，裁图时涂白（§3.5），**不进题目文字**。
7. **置信度**（每页一个 0–1 的数）：`序列覆盖率 ×（1 − 未归属正文行占比）× 惩罚`，惩罚项包括缺号、多栏页上一道题占了 60% 以上的页高、有题图没有归属、题号出现在栏中间。低于 0.8 的页标「待校对」，卷状态显示「待校对 n 页」。
8. **输出** `SplitPlan`（§9.3），写 `data/papers/<pid>/split.json` 并存进 `library.db` 的 `split_revisions`（`author = rule`）。

粘贴文字走同一个行分类和第 1–7 步（没有坐标的步骤跳过）。

### 3.5 题材料（裁图与拼接，`crop.py`）

- 一道题的各段矩形按顺序裁下（四周留 12 px），**竖着拼成一张图**（段间 24 px 白边）；涂掉 `answer_lines` 的行框和用户画的涂抹框；长边超过 2400 px 时缩放。存成一份普通材料：`pages/0.png`、`index.json`、`meta.json`（`kind = photo`，另记 `paper`、`question` 便于反查）。
- 锚点：这道题的全部题目行（按顺序）组成块 `q1`，行号 `q1.L1…`，题图 `q1.fig1…`；每个字框从原页坐标换算到拼接图坐标。**不重跑 OCR**，所以 OCR 字符与卷面一致，划线位置也对。
- 题目文字 = 块 `q1` 各行文字；这就是 `Material.text`，也就是备课时交给模型的 `problem`。选择题的选项在里面，答案不在里面。
- 材料 id = `material_id_for(拼接图 PNG 的 sha256)`，同一道题重切不变；`lesson_id_for(material_id, None)` 也就不变，现有课程缓存直接生效。
- 一道题只有文字、没有坐标（粘贴的卷）：用 `text_material(题目文字)`，不进 ingest。

### 3.6 模型辅助切题（可选的第二遍，v0.9c）

- 触发：页置信度 < 0.8，且 `vision` 角色有模型（发页面图，长边缩到 1600 px，加 OCR 行表）或只有 `task` 角色（只发行表：`[行号] (x0,y0,x1,y1) 文字`，坐标是页面比例），且本次导入的辅助预算还够（缺省每批最多 30 页，§6.4）。用户也可以在校对界面对某页点「让模型再切一次」。
- 提示词 `split@v1`（`services/tutor/tutor/library/prompts/split.v1.md`）：要求严格 JSON，**只能引用给出的行号和图号**：每道题的题号、所属大题、题目行号列表、题图号列表、答案行号列表、忽略的行号列表。不许写任何题目文字。
- 校验：所有 id 都存在；每行至多属于一道题；题号递增；每道题非空；答案行不与题目行重叠。不过校验 → 丢弃，保留确定性结果，页仍标「待校对」，记 `assist_rejected`。过了校验且覆盖率不低于确定性结果 → 采用，`author = model`，置信度记为 0.85（仍低于人工确认的 1.0）。
- 请求走 `ProviderModel`，所以有现成的回答缓存；新增请求角色 `split`（映射到 `vision`，没有时 `task`）。mock 场景 `paper_split` 进测试。

### 3.7 人工校对（v0.9c）

卷视图里点「校对切分」进入校对模式（§7.4）：页面图上画出每道题的框（编号、颜色交替），答案区灰色斜线，涂抹区实心。操作都落成 `SplitEdit`：

| 操作 | 含义 |
|---|---|
| `merge` | 把相邻的两道题合成一道（跨页续写被切开时用） |
| `split` | 在某一行之前把一道题拆成两道 |
| `recrop` | 拖动某段矩形的边或角，框里的行重新归属 |
| `mark` | 把选中的行标为题目 / 答案 / 忽略 |
| `redact` | 在页面上画一个涂抹框（作答痕迹、名字） |
| `relabel` | 改题号、改所属大题、改题型 |

每次提交带 `base_rev`（乐观并发），生成新修订（`author = user`），只重裁受影响的题。一道题的题目文字变了（`qkey` 变了）时，它原来关联的课解除关联、状态回到「未备」，旧课留给 7 天清理；没变时课保留。保留最近 20 个修订，可以撤销到上一个。

---

## 4 题库与索引

### 4.1 存储选型：SQLite（`data/library.db`）

- 单用户、单进程（DEPLOY 的硬约束），一台机器上几千份卷、几万道题：SQLite 足够，几十万行的派生表也不是问题（§2.3：5 万条建全文索引 7 秒、查询毫秒级）。
- 标准库 `sqlite3`，不加依赖；与 `sessions.db` 同样的写法（WAL、`busy_timeout`、每次调用一个连接、线程锁、文件权限 600）。
- FTS5 是 SQLite 自带的（公有领域），两个环境的 3.50.4 都有。
- 备份照 DEPLOY 的做法：`sqlite3 data/library.db ".backup …"`。
- 不选：独立的数据库服务（多一个进程要管）、ORM 与迁移框架（新依赖，收益小）、列式分析库（没有中文全文检索）、独立搜索引擎（新服务或新依赖，这个规模用不上）。

**迁移**：`services/tutor/tutor/library/migrations/NNNN_<名字>.sql`，编号从 0001 起连续，启动时按编号顺序执行未执行过的：每个迁移一个 `BEGIN IMMEDIATE` 事务，最后在同一事务里写 `PRAGMA user_version`（迁移文件自己不写 `BEGIN` / `COMMIT`）。迁移前若库已存在且版本 ≥ 1，先 `VACUUM INTO 'library.db.bak-v<旧版本>'`（保留最近 2 个）；库比代码新时拒绝启动。不写降级迁移；派生表（全文索引、去重桶、规则标签）任何时候都能用 `reindex` 重建（§4.7）。

### 4.2 数据模型

```
papers          卷：id 'pp…' PK, title, title_set, source(upload|text|chat), subject, year, region, exam(卷别), grade,
                sha UNIQUE（「零散题目」为 NULL）, page_count, status(importing|ready|review|partial|failed), split_rev, created_at, updated_at
source_files    源文件：sha PK, paper_id → papers ON DELETE CASCADE, ord, kind(pdf|photo|text), name, bytes
pages           页：(paper_id, n) PK（n 从 0 起、跨文件连续编号）, file_sha, file_page, w, h, text_source(pdf_text|ocr), confidence（切题置信度）,
                status(pending|done|failed), reason, ms
sections        大题：(paper_id, ord) PK, label, qtype, score_each
questions       题：id INTEGER PK AUTOINCREMENT（删了不复用）, paper_id → papers CASCADE, ord, label('17'), section_ord, qtype(choice|multi|blank|
                answer|judge|other), score, text（题目文字，规整前）, qkey（problem_key 的 sha256 前 16 位）,
                fig_hash（题图 dHash，64 位十六进制，可空）, has_figure, material_id, lesson_id, prep（缓存的状态）,
                prep_reason, answer_known, difficulty_est(1–3), difficulty_set, mh BLOB（MinHash 64×u32）, split_rev,
                created_at, updated_at
question_parts  小问：(question_id, ord) PK, label, c0, c1（在 text 里的字符区间）
question_opts   选项：(question_id, label) PK, text
answers         卷面答案：question_id PK → questions CASCADE, text, source(key_section|inline)   ← 不进全文索引
tags            标签：(question_id, topic_id, source) PK, source(rule|card|model|user), weight（user 删除记 0）
similar         相似：(question_id, other_id) PK, kind(same|near), score, diff（「Aa」→「aa」）
qfts            FTS5 虚表（contentless，rowid = questions.id）：body, tags, src
qband           MinHash 分桶：(band, bucket, question_id)，索引 (band, bucket)
split_revisions (paper_id, rev) PK, author(rule|model|user), plan_json, created_at
import_batches  导入任务：id 'ib…' PK, status, options_json, created_at, updated_at
import_items    导入项：(batch_id, ord) PK, kind, name, bytes, group_key, file_sha, paper_id → papers SET NULL, state, step,
                pages_done, pages_total, questions, reason, duplicate_of
prep_jobs       备课队列：§6.1
spend           花费账：(day, scope, ref) PK, amount, unit(cny|wtok)
meta            键值：队列开关、并发、上限、单价快照、导入的旧会话标记等
```

`sessions.db` 只加一列：`sessions.question_id INTEGER NULL`（沿用 `spoken` 那种启动时 `ALTER TABLE` 的做法）。两库之间是软引用；`reindex` 会清掉悬空的引用。

**课与会话怎么挂上**：

- 题 → 课：`questions.lesson_id`。备课仍由现有流程写 `data/lessons/<id>/`，库里只缓存状态（`prep`），以 LessonStore 为准，`reindex --status` 能从课目录重算。
- 同题共用课：多道题可以指向同一个 `lesson_id`（§4.6）。
- 题 → 会话：题库里**点开**一道题时，`POST /api/library/questions/{id}/open` 找 `question_id` 相同的会话，没有就新建（标题「卷名 · 第 17 题」，第一条消息是题材料），返回会话 id；之后的打字和口头问答照旧存在会话里。批量备课不建会话，左栏不会被几百条刷屏。
- 聊天发出的单题也进题库：建会话时同时在一份虚拟卷「零散题目」（`source = chat`）下加一道题，所以全部题目都能搜。题库初始化时把已有会话的题一次性导入（与 `sessions` 初建时导入旧课同样的 `meta` 标记）。
- **清理**：`build_router(keep=…)` 的 `keep` 改成「会话用到的课 ∪ 题库关联的课 ∪ 队列里的课」。否则批量备好的课 7 天后会被删掉。

### 4.3 元数据

| 字段 | 怎么来（确定性优先） | 用户能改 |
|---|---|---|
| 学科 | 卷名、文件名里的「数学 / 物理 / 化学 / 生物 / 语文 / 英语 / 历史 / 地理 / 政治」；没有时按题目关键词表投票（化学方程式的「→」「↑」、元素符号；「基因型」「染色体」；「电场」「加速度」…） | 是 |
| 年份 | 卷名里的 `(19|20)\d{2}` 年、「20xx 届」 | 是 |
| 地区 / 卷别 | 卷名里的「新课标Ⅰ卷 / 全国甲卷 / 新高考Ⅱ卷 / 北京卷 / 上海卷 …」（表驱动，写在 `meta.py`） | 是 |
| 来源 | 上传 / 粘贴 / 聊天；文件名 | 卷名可改 |
| 题型、分值 | §3.4 第 3 步 | 是 |
| 考点 | §4.4 | 是 |
| 难度 | **估计**：同一大题里越靠后越难（前 1/3 易、中间中、后 1/3 难），解答题最后两题为难；界面写「估计」。不调模型 | 是（`difficulty_set` 优先） |
| 有图 | 有归属的题图 | — |
| 有答案 | `answers` 里有这道题 | — |
| 可能走精确档 | 考点叶子上挂的模板图种（`solid3d`、`plot2d`、`chem`、`pedigree`、`mol3d`、`plane2d`）；只是提示 | — |

### 4.4 考点树与打标

- 考点树是手写的 JSON：`services/tutor/tutor/library/topics/{math,physics,chem,bio}.json`，每个叶子有稳定 id（`math.func.mono` 这样）、中文名、别名、关键词规则（正则列表）、可选的模板图种。v0.9 先覆盖数学约 150 个叶子、物理 / 化学 / 生物各约 60–80 个，对齐高中教材章节；其他学科能导入、能搜，但没有考点。
- **规则打标**（缺省，零花费）：题目规整文字逐条匹配叶子的关键词规则，取命中的叶子（最多 5 个，按规则权重和命中次数排序）。例如「二面角」→ `math.solid.dihedral`；`直线.{0,12}与平面.{0,12}所成(的)?角|线面角` → `math.solid.line_plane`。
- **题目卡收割**（零额外花费）：一道题备好课后，若课目录里有 `card.json`（harness 步骤 A 的 `ProblemCard`），把 `parts[].methods` 按叶子名 / 别名对上考点，记 `source = card`；对不上的方法名存为自由标签。
- **模型打标**（可选，缺省关）：提示词 `tag@v1`，`task` 角色，输入题目文字（不发图）和本学科叶子的 id 与名字列表，输出最多 3 个叶子 id，必须在列表里，否则丢弃；只给没有规则标签的题打；受批预算和每日上限约束（§6.4）；回答缓存照旧。
- 用户在详情里加 / 删标签记 `source = user`，删除是权重 0 的记录，`reindex` 不会把它加回来。

### 4.5 全文检索

**规整**（`library/normalize.py`，一个函数用在入库、查询、高亮三处）：

1. 上标、下标换成 `^n`、`_n`（`problem_key` 的 `_SUPER` 表，再加下标表 `₀…₉ₙₘ`）；连字符统一成 `-`；NFKC；小写。
2. LaTeX 写法（模型辅助切题或将来别的来源可能给出）统一成同一种平写：去掉 `\left` `\right` 和只包一个记号的花括号，`\frac{a}{b}` → `a/b`，`\sqrt{x}` → `√x`，`\cdot` `\times` → `×`，`\le` `\leq` → `≤`，`\ne` → `≠`，希腊字母命令 → 对应字符，`x^{2}` → `x^2`。今天的 OCR **不出 LaTeX**，这一步只是让两种来源搜得到同一个东西。
3. 记下规整后每个字符对应原文的位置（与 `resolve.find_quote` 一样的 `owner` 数组），高亮要用。

**切词**：汉字连续段切成相邻二元组（「单调递增」→「单调 调递 递增」），单个汉字的段保留单字；字母数字段整体作一个词（`f`、`x`、`2ax`、`x^2` 里的 `^` 被 `unicode61` 当分隔符，`x^2` 成为 `x`、`2` 两个相邻词，短语查询仍能命中）。切好的串存进 FTS5 表 `qfts(body, tags, src)`，分词器 `unicode61 remove_diacritics 0`，`contentless_delete = 1`。`tags` 列放考点名和别名，`src` 列放卷名、年份、卷别。

**查询**：用户的查询同样规整、切词，每个空格隔开的片段变成一个短语，片段之间是 AND；排序用 `bm25(qfts, 3.0, 1.0, 0.5)`（正文权重最高）。查询全是单字时（如「圆」），退到 `questions.text` 上的 `instr` 扫描（5 万道题约 15 MB 文本，一次扫描几十毫秒），按卷名、题号排序。筛选条件（学科、年份区间、卷别、题型、考点前缀、状态、有图、有答案、卷）是普通 SQL 条件，与 FTS 结果按 rowid 连接。

**高亮**：服务端在规整文字里找每个查询片段的所有出现位置，经 `owner` 映射回原文区间，截一段 ≤ 120 字的摘要（复用 `sessions/search.py` 的 `bounded_excerpt` 的取窗方式），返回摘要和其中的区间 `hl: [[s, e], …]`；页面用 `<mark>` 包起来。

**分页**：卷列表和按卷浏览用键集游标（`(updated_at, id)` 或 `(paper_id, ord)`，编码成不透明字符串）；排名结果用偏移游标，最多翻到第 1000 条，超过时提示「请加筛选条件」。每页缺省 50、最多 100。

### 4.6 同题与相似题

- **同题**（`same`）：`qkey` 相同（`problem_key` 规整后的 sha256 前 16 位），且两边都没有题图，或两边题图的 dHash（9×8 灰度差分，PIL + numpy 自己算）汉明距离 ≤ 6。同题共用课：备课前先查有没有同题已经 `ready` 或正在排队 / 在跑，有就直接挂上，不另备。
- **相似**（`near`）：候选用 MinHash（题目规整文字的字符 3-gram，64 个哈希，blake2b 加种子，numpy 算）+ LSH（16 段 × 4 行，存 `qband`）；候选再用现有的 `text_similarity` 确认，≥ 0.85 记为相似，`diff` 用 `key_difference` 写出前三处不同（「『x^2-3x+2』→『x^2-4x+3』」）。**相似题不共用课**，只在详情里列出「相似题 n 道」，方便老师比较变式。
- 规模：5 万道题 × 16 段 = 80 万行 `qband`，有索引，插入和查询都是常数级；`text_similarity` 只对候选算。

### 4.7 索引重建

```bash
scripts/py python -m tutor.library reindex            # 全部派生表：qfts、qband/similar、规则标签、题目卡标签、qkey/fig_hash、prep 状态
scripts/py python -m tutor.library reindex --fts      # 只重建全文索引（改了规整或切词规则以后）
scripts/py python -m tutor.library reindex --check    # 只报告不一致（悬空的课 / 会话引用、缺材料、索引行数不符），不改
scripts/py python -m tutor.library import <文件…> [--each]   # 命令行导入（开发和大批量用）
scripts/py python -m tutor.library stats              # 卷 / 题 / 课 / 队列 / 花费的计数（只有数字）
scripts/py python -m tutor.library export-truth <卷 id>      # 把校对后的切分导出成评测用的标准答案（§10.5）
```

重建在一个事务里换表（建 `qfts_new`，填好后改名），tutor 运行时也能跑（与 tutor 同进程的锁不共享，靠 SQLite 的写锁与 `busy_timeout`，重建期间搜索仍用旧表）。

### 4.8 规模估计（一台机器）

| 量 | 估计 | 依据 |
|---|---|---|
| 导入时间 | 1000 份卷 × 8 页 × 1–3 秒 ≈ 2–7 小时（单线程 OCR）；带文字层的 PDF 每页约 0.1 秒 | §2.3 实测；文字层不过 OCR |
| 页面图 | WebP 质量 90，每页约 150–400 KB，8000 页约 1–3 GB（PNG 约 8 倍） | §2.3 |
| 题材料 | 每题一张拼接 PNG，约 50–300 KB | 题区域只占页面的一部分 |
| `library.db` | 5 万道题：正文约 15 MB，FTS 约 30–60 MB，`qband` 约 20 MB | §2.3 |
| 课 | 每节 2–6 MB，**1 万节约 50 GB**；批量备课缺省不配 1.25 / 1.5 倍速（首次打开时再补），约省一半音频 | §2.3 |
| 花费 | 一节约 $0.18–0.44（参考单价），1 万节约 $2000–4400 | §2.3 |

所以题库可以大，**课要按需备**：缺省导入不自动备课；批量备课对话框先给出题数、预计花费和磁盘。

---

## 5 与现有备课的衔接

### 5.1 不改的

`prepare`、`lesson_key`、课程缓存、`job.json` 续跑、SSE `/api/lessons/{id}/events`、`LessonPage`、问答与语音。题材料就是普通材料。

### 5.2 改的

| 改动 | 原因 |
|---|---|
| 把 `api/routes.py` 里的 `start` / `resume_jobs` / `jobs` / `PrepFeed` 抽成 `prep/runner.py` 的 `PrepRunner`，`build_router` 与队列共用 | 队列要能启动任务、知道任务何时结束、区分「用户取消」和「进程关闭」 |
| 用户取消一个在跑的任务：删 `job.json`、写 `failed / cancelled`；进程关闭仍按今天的「留给下个进程」处理 | 今天 `task.cancelled()` 一律当成干净关闭 |
| 队列启动的任务用 `dataclasses.replace(deps, speeds=())`（批量任务不配倍速包） | 省一半音频和配音时间；第一次打开这道题时（`POST /api/library/questions/{id}/open`）另起一个只配倍速的小任务，复用 `pipeline` 里配倍速包的函数（`_speeds` / `write_speeds`）。它们要的是未烘焙的课和配音结果：WP9-G 先确认能否从课目录和配音缓存重建；不能时退回「批量任务照配倍速」，并在交接文档里写明 |
| `keep` 加上题库与队列的课 | §4.2 |

### 5.3 卷面答案对照（v0.9c）

一道有卷面答案的题备好课以后，取课里的最终答案（通用档是 `calc` 的所求和 `scheme.answer`，精确档是内核事实里的答案槽位），与卷面答案比较：两边都能被核验层的 LaTeX → SymPy 规整解析时比较数值 / 集合；否则比较规整文字。结果写 `questions` 的 `answer_check`：`agree`（一致）、`differ`（不一致）、`unknown`（比不了）。题库详情显示「与卷面答案一致 / 不一致」，不一致的题在卷视图里有个小标记。**这只给使用者看，不改课、不进课堂面板**；卷面答案本身也可能印错。

---

## 6 批量备课队列

### 6.1 队列表与状态

```
prep_jobs(id INTEGER PK, question_id, lesson_id, material_id, text, priority, state, attempts, next_at,
          reason, batch_id, est_json, cost_json, created_at, started_at, ended_at)
          唯一约束：同一 lesson_id 在 queued / running 里只有一行（同题共用课、重复点击都并到这一行）
state:    queued → running → done | failed | cancelled；queued ⇄ paused（整队暂停时不改行，只看 meta 开关）
```

题的状态（`questions.prep`）由队列和 LessonStore 合成，界面上的徽标：

| 徽标 | 条件 |
|---|---|
| 未备 | 没有课，也不在队列里 |
| 排队中 | 队列里 `queued`（整队暂停时显示「已暂停」） |
| 备课中 | `running`，或 LessonStore 状态是 ocr / model / script / tts |
| 可以听 | 课 `ready` |
| 失败 | 最后一次 `failed`，附原因文字（沿用 `failureText`） |

### 6.2 调度

- **优先级**：0 = 聊天发题、题库里点了「现在就听」；1 = 题库里打开过的题；2 = 批量。同一优先级先进先出。
- **并发**：批量任务（优先级 2）最多 `concurrency` 个同时跑，缺省 2，可在队列条里改为 1–4；优先级 0、1 的任务**不占批量名额、不等**（与今天聊天发题的行为相同），但运行中的总数达到 `concurrency + 2` 时，新的批量任务不再启动。不抢占已经在跑的任务。
- **调度器**：tutor 进程里一个 asyncio 任务，被「有新任务入队」「有任务结束」「暂停 / 继续」「每 30 秒」唤醒；每次取最高优先级、`next_at` 已到的 `queued` 行，检查预算（§6.4），通过就交给 `PrepRunner.start`。
- **聊天入口**：`POST /api/lessons` 仍立即开始（不改变聊天的手感），同时在队列表里登记一行 `priority = 0, state = running`，好让花费记账和状态统一。

### 6.3 暂停、取消、重试、重启

- **暂停 / 继续**：整队一个开关（`meta.queue_paused`），暂停后不再启动新任务，正在跑的跑完；单个任务可以「移出队列」。
- **取消**：取消排队中的任务直接标 `cancelled`；取消在跑的任务 = `PrepRunner.cancel(lesson_id, user=True)`（§5.2）。可以按选中的题、按卷、按批取消。
- **重试**（按失败原因，原因码来自 `LessonState.reason`）：

| 原因 | 做法 |
|---|---|
| `model_rate_limited`、`model_timeout`、`model_unreachable`、`ingest_unavailable` | 自动重试，间隔 1 分钟、5 分钟、30 分钟，最多 3 次；同一分钟里 3 个任务因限流失败时整队暂停 10 分钟 |
| `model_auth`、`model_not_configured` | 不重试；**整队暂停**，队列条提示「模型连接有问题，去设置页」 |
| `budget`（§6.4） | 不重试；整队暂停，提示上限已到 |
| `script_error`、`model_error`、`model_truncated`、`internal_error`、`material_not_found` | 不自动重试；可手动「重新备课」（`force`） |
| 进程异常退出 | 沿用 `job.json` 与 `MAX_JOB_RUNS = 3` |

- **重启**：调度器启动时把 `running` 但没有对应 `job.json` 的行改回 `queued`（有 `job.json` 的由现有 `resume_jobs` 续跑，调度器认领它的结束回调）。`pnpm dev` 的 `--reload` 也走这条路。

### 6.4 花费与上限

- **单价**：`contracts.settings.ModelOverride` 加可选的 `price: ModelPrice`（元 / 百万 token：输入、输出、缓存读、缓存写；可选元 / 百万字符的语音合成单价）。设置页模型表多一列「单价」。不内置任何单价表（各家价格常变，写死会误导）。
- **记账**：每个任务结束后读它的 `meta.json` `usage`（已有），按写课模型的单价折算成元；没有单价时折成**加权 token** = 输入 + 5 × 输出 + 0.1 × 缓存读 + 1.25 × 缓存写（与 `PrepBudget` 对缓存读打 0.1 折的口径一致），单位 `wtok`。写进 `spend`（按天、按批、按任务）。题图读取（`vision`）、模型切题、模型打标的调用也照此记账。
- **预估**：最近 20 个完成任务花费的中位数（没有历史时用 0.3 元或 10 万 wtok），乘以「去掉同题共用和已有课」后的题数。
- **三层上限**：
  1. 单课：harness 的 `PrepBudget`（不改，由 `LT_PREP_BUDGET` 配）。
  2. 每批：批量备课对话框显示预估，用户确认后上限 = 1.5 × 预估；批内累计到上限时，该批剩余任务标 `cancelled / budget`。
  3. 每天：缺省 **30 元**（有单价时）或 **500 万 wtok**（没有单价时，约 50 节课），在队列条里改；启动每个任务前检查「今天已花 + 本任务预估 ≤ 上限」，不满足就整队暂停。
- 已在跑的任务不会被打断，所以每天的实际花费最多超出上限一节课的 `PrepBudget`；文档和界面都照实写。
- 模型切题、模型打标各有每批的页数 / 题数上限（缺省 30 页、200 题），也计入每天的上限。

### 6.5 同题共用与缓存

入队前三层去重：① 同题（§4.6）已有 `ready` 课或在队列里 → 挂上，不入队；② 同一 `lesson_id`（同一题材料）→ 唯一约束并到已有行；③ 真跑起来以后，现有的课程缓存（`lesson_key`）、模型回答缓存、harness 的步骤缓存照常生效。预估里把 ①② 扣掉，对话框写「其中 n 道与已备好的题相同，直接复用」。

---

## 7 界面

### 7.1 入口与路由

- 左栏「新建」下面加一行「题库」（图标 + 卷数），当前在题库视图时高亮；队列有任务时右侧显示一个小进度（「3/40」）。
- 路由：`/library`（题库首页）、`/library/<卷 id>`（卷视图）、`?q=<题 id>`（打开题的课堂面板）、`?find=<查询>&…`（搜索与筛选，可分享到书签）。`App.tsx` 把 `/library` 也交给 `ChatApp`，由它切换视图；生产部署的 SPA 回落规则加 `/library`（DEPLOY 的表）。
- 组件放 `apps/web/src/library/`，样式 `library.css` 只用 `app.css` 的颜色变量（浅色、深色都对），沿用 `chat.css` 的 `.sb-mark`（备课中 / 可以听 / 失败）、`.modal`、菜单样式；新加的「排队中」「已暂停」两种徽标用同一套形状。

### 7.2 题库首页

```
┌ 左栏（会话） ┬────────────────────────────────────────────────────────────────┐
│ 新建         │ [ 搜索题目、卷名、考点…            ]  [导入试卷]                  │
│ ▸ 题库 12    │ 学科▾ 年份▾ 卷别▾ 题型▾ 考点▾ 状态▾ □有图 □有答案   按卷 | 按题   │
│ 今天 …       │ ─ 队列：备课中 2 · 排队 38 · 今天 6.2 / 30 元   [暂停] [详情] ─  │
│              │ ┌ 2025 新课标Ⅰ卷 数学 ─ 19 题 ▇▇▇▇░░░░ 可以听 8 · 失败 1 · 待校对 1 页 │
│              │ ├ 2024 全国甲卷 理综 ─ 导入中 5/12 页 …                          │
│              │ └ 零散题目 ─ 7 题                                                │
└──────────────┴────────────────────────────────────────────────────────────────┘
```

- **导入**：拖进页面任何位置或点「导入试卷」，弹出导入对话框：文件列表（PDF 各一份卷；照片缺省合成一份卷，可改「每张一份」、上下移动），「粘贴整卷文字」页签，两个勾选项：「涂掉卷头的姓名栏」（缺省开）、「导入后自动备课」（缺省关，勾上时显示预估花费）。点「开始导入」后对话框关闭，卷列表里出现「导入中 n/m 页」的行，实时更新。重复的文件在对话框里就标「已在题库」。
- **按卷**：卷卡片按最近更新排序；进度条是各状态题数的堆叠（颜色之外都有文字）。
- **按题**（有搜索词时自动切到这里）：结果行 = 题号、卷名、题型、摘要（高亮）、徽标、考点签；滚动到底自动加载下一页。

### 7.3 卷视图

- 头部：卷名（可改）、元数据（学科、年份、卷别，可改）、按钮「全部未备的题备课」「校对切分」「⋯」（删除卷、重新切分、导出标准答案）。
- 题列表按大题分组：每行 = 复选框、题号、题型签、题图缩略（题材料的图，懒加载）或文字摘要、徽标、考点签、「相似 n」。选择题在行内展开显示选项。
- **多选**：点复选框、Shift 点选连续一段、⌘/Ctrl+A 全选可见题；选中后底部浮出操作条：「备课 n 道（预计 ¥x / y 万 token，其中 k 道直接复用）」「移出队列」「重新备课」「加标签」。批量备课先弹确认（显示每批上限）。
- **打开一道题**：点行（或回车）→ 右侧展开课堂面板，与聊天里完全相同的 `LessonPage embed`；题列表收窄成一栏（与聊天线程收窄的规则一样）。课还没备 → 面板里是课程卡片（「现在就备」按钮，优先级 0，显示现有 `PrepInfo` 步骤）；在备 → 步骤进度；失败 → 原因和「重新备课」。会话在第一次打开时建（§4.2）。
- **详情抽屉**（行的「⋯ → 详情」）：完整题目文字、小问、考点（可增删）、难度（估计 / 手设）、相似题列表（带 `diff`）、「显示卷面答案」（折叠，缺省收起）、答案对照结果。

### 7.4 校对模式（v0.9c）

左边页面缩略列，中间是当前页的大图和题框，右边是这一页的题列表。键盘：`←` `→` 换页，`J` `K` 换题，`M` 与下一题合并，`S` 在选中的行前拆开，`A` 把选中行标为答案，`I` 忽略，`R` 画涂抹框，`⌘Z` 撤销到上一修订，`Esc` 退出。框的边和角可以拖。底部状态「本页置信度 0.62 · 缺号 4」，「让模型再切一次」按钮（没有配置 `vision` / `task` 时灰掉并说明）。保存后受影响的题材料重裁，列表里那几道题闪一下。

### 7.5 键盘与可访问性

- 题库视图：`/` 聚焦搜索框；`J` / `K` 或 `↓` / `↑` 在列表里移动；`回车` 打开；`X` 勾选，`Shift+X` 连选；`B` 对选中的题批量备课（弹确认）；`Esc` 依次关闭抽屉、面板、清空选择。**不用空格**（课堂面板里空格是打断提问）。焦点在课堂面板里时，列表的快捷键不生效。
- 列表是 `role="listbox"`、`aria-multiselectable`，徽标有文字，进度条有 `aria-valuenow`；动效遵守 `prefers-reduced-motion`（沿用 `.spin` 的做法）。

### 7.6 窄屏与聊天首页

- < 760 px：左栏照旧是抽屉；筛选收进一个「筛选」底部面板；卷卡片和题行单列；操作条固定在底部。< 900 px：打开题时课堂面板盖住列表（列表留一个「← 题目」返回），与聊天里「线程到课下方」的规则一致。
- 聊天输入框：文件选择加 `multiple`；**选了多个文件，或一份 PDF 超过 2 页**时，输入框上方出现一行「这像是试卷。导入题库，切成一道道题？」[导入题库]（缺省）/[只讲这一份]，导入后线程里出现一张「导入卡片」（进度 + 「去题库看」）。
- **一张照片里有几道题**（确定性切题得到 ≥ 2 道，且置信度 ≥ 0.8）：不再把整张图当一道题，线程里出现「这张图里有 3 道题，讲哪一道？」和三张题图缩略，点哪道就用那道的题材料备课；「都要」把它们导入题库并排队。这修掉了今天多题照片被当成一道题交给模型的问题。

---

## 8 隐私与安全

- **不入库的东西**：卷头姓名栏的文字（§3.3 第 4 步，缺省开，文字丢弃、页面图涂白，只记涂掉了几行）；导入成功后删除 `data/papers/<pid>/in/` 的源文件（只留 sha256 做幂等，页面图和题材料足够重切）。学生的作答痕迹不自动识别，校对界面有手动「涂掉」。文件名会显示在导入记录里（不进全文索引）；文件名本身可能带学生名字，界面在导入项上提供「改名」，并在 DEPLOY 里写明。
- **日志**：只写 id、页号、计数、耗时、原因码；不写题目文字、答案文字、搜索词、文件名（与 `sessions/store.py`、`pipeline.prepare` 今天的日志口径一致）。`providers/redact.py` 只管密钥，不会替我们挡住题目文字，所以这条靠代码约定和 §10.4 的日志扫描来保证。模型切题、打标的请求与回答只进回答缓存（`data/cache/model/`，与今天一致），不进日志。
- **答案不提前给学生**：答案行不进题材料、不进题目文字、不进全文索引、不进写课提示；题库详情里折叠显示，课堂面板里没有。题库是单用户的，使用者自己能看到答案，这是有意的（老师、家长用法），但学生用同一台机器时「显示卷面答案」要多点一下。
- **文件权限**：`library.db` 600，`data/papers/` 700（与 `providers.json` 同样的做法）。
- **上传检查**：沿用 `read_upload` 的流式计数与 413；PDF 页数上限 200；照片解码炸弹由 PIL 的 `DecompressionBombError` 挡住（`render.py` 已处理）；文件名只用来显示，存盘一律用编号。
- **单用户、无鉴权、单进程不变**（DEPLOY「限制」）。题库让「能打开页面的人看到全部」的后果更重：整套卷子、搜索、批量备课都能用别人的模型额度。DEPLOY 的「给别人用」一节要加一句：题库导入的是整套试卷，对外开放前务必加认证。
- **未成年人**：不存音频的约定不变；题库不新增任何关于学生的数据（会话仍是唯一记录学生提问的地方）。
- **版权**：题库只存使用者自己上传的内容，不抓取、不分发；导出功能只导出切分的标准答案（坐标和行号），不导出题目。

---

## 9 接口与契约

### 9.1 tutor REST（全部在 `/api/library` 下，JSON；写操作受 `LocalOnly` 的 Origin 检查，不用另加）

```
POST   /imports                         ImportCreate{options} → ImportBatch                      建导入任务
POST   /imports/{bid}/files             multipart file + group(可选) → ImportItem                单个文件，≤ 100 MB
POST   /imports/{bid}/text              {text, title?} → ImportItem                               粘贴的整卷
POST   /imports/{bid}/start             → ImportBatch                                              开始处理
GET    /imports/{bid}                   → ImportBatch
POST   /imports/{bid}/cancel            → ImportBatch

GET    /papers?cursor&limit&subject&year&exam&status&source      → PaperList{items: PaperSummary[], next_cursor}
GET    /papers/{pid}                    → PaperDetail{paper, sections, questions: QuestionSummary[]}
PATCH  /papers/{pid}                    PaperPatch{title?, subject?, year?, region?, exam?} → PaperSummary
DELETE /papers/{pid}                    → 204（题删；课留给清理；会话的 question_id 置空）
GET    /papers/{pid}/pages/{n}          → 页面图（image/webp），经 tutor 读 data/papers/
GET    /papers/{pid}/split              → SplitPlan（v0.9c）
PUT    /papers/{pid}/split              SplitEditRequest{base_rev, edits} → SplitPlan；409 = 修订已变
POST   /papers/{pid}/split/assist       {pages: int[]} → SplitPlan（v0.9c，模型再切）

GET    /questions?find&subject&year&exam&qtype&topic&prep&has_figure&answer_known&paper&sort&cursor&limit
                                        → QuestionPage{items: QuestionSummary[], next_cursor, total}
GET    /questions/{id}?answer=1         → QuestionDetail（answer 只在 answer=1 时给）
PATCH  /questions/{id}                  QuestionPatch{qtype?, tags_add?, tags_remove?, difficulty?} → QuestionDetail
POST   /questions/{id}/open             → QuestionOpen{session_id, lesson_id|null}（没课时按优先级 0 入队）

GET    /topics?subject                  → TopicNode[]

POST   /prep/estimate                   PrepRequest{question_ids? | paper_id?, only_missing=true, force=false} → PrepEstimate
POST   /prep                            PrepRequest → PrepQueued{queued, reused, skipped, batch_id, cap}
GET    /queue                           → QueueState
PATCH  /queue                           QueuePatch{paused?, concurrency?, daily_cap?} → QueueState
POST   /queue/cancel                    {question_ids? | paper_id? | batch_id?} → QueueState

GET    /events                          SSE（见 9.2）
```

v0.9a 不做队列：`/questions/{id}/open` 只建会话；页面像聊天发题一样自己调 `POST /api/lessons {material_id}` 拿到课 id，再 `POST /questions/{id}/link {lesson_id}` 把课挂到题上。v0.9b 起这两步并进 `/open` 和队列，`/link` 保留给兼容。

错误：404 未知 id；409 切分修订冲突；413 文件过大；422 参数错；`detail = {reason, message}`，与现有路由相同。

### 9.2 事件流 `GET /api/library/events`（SSE，`sse-starlette`，与备课进度同一种做法）

| 事件名 | 数据 | 何时 |
|---|---|---|
| `import` | `ImportProgress{batch_id, ord, paper_id, state, pages_done, pages_total, questions, reason}` | 每页完成、每份卷切完、失败 |
| `paper` | `PaperChanged{id, rev, counts}` | 卷的元数据、切分修订、各状态题数变化 |
| `question` | `QuestionState{id, prep, lesson_id, reason, answer_check}` | 题的备课状态变化（由 LessonStore 的 `publish` 和队列驱动） |
| `queue` | `QueueState` | 开关、并发、运行数、花费变化（最多每秒一次） |

迟到的订阅者先收到当前 `queue` 和进行中的导入的快照。页面只开一条这样的流，不再按题轮询；单题的备课步骤仍用现有的 `/api/lessons/{id}/events`（课堂面板和课程卡片已经在用）。

### 9.3 契约（`packages/contracts/contracts/library.py`，经 `scripts/gen-contracts.sh` 生成 JSON Schema 与 TS）

| 类型 | 字段要点 |
|---|---|
| `PageLayout`（ingest → tutor） | `page, w, h, source(pdf_text|ocr), skew, columns: list[Rect], lines: list[LayoutLine{id, text, quad, chars, conf, column, kind}], figures: list[LayoutFigure{id, rect, column}], redacted: int, confidence`（读字的置信度，不是切题置信度）；行 id `p<n>.L<k>`、图 id `p<n>.fig<k>`；坐标都是页面比例 |
| `SplitPlan` | `paper_id, rev, author, pages: list[PageSplitInfo{n, confidence, flags}], sections: list[SplitSection], questions: list[SplitQuestion{key, label, section, qtype, score, text, regions: list[SplitRegion{page, rect, lines}], figures, parts, options, answer_lines, masks, answer: SplitAnswer, confidence, flags}], ignored, answer_zone: list[SplitRegion]` |
| ingest 页级接口的请求与回答 | `RasterRequest{start, max_pages, redact}` / `RasterResult{pages: list[RasterPage{n, file_page, w, h, text_layer, reason}]}`、`LayoutRequest{redact}`、`SplitRequest{pages, rev}`、`CropResult{material_id, text}` |
| `SplitEdit` | 判别联合：`merge` `split` `recrop` `mark` `redact` `relabel`（§3.7）；`SplitEditRequest{base_rev, edits}` |
| `ImportOptions` / `ImportCreate` / `ImportText` / `ImportBatch` / `ImportItem` / `ImportProgress` | §3.1；批状态 `open`（收文件中）→ `running` → `done` / `cancelled` |
| `PaperMeta` / `PaperSummary` / `PaperDetail` / `PaperList` / `PaperPatch` / `PaperChanged` / `SectionInfo` / `PageInfo` | `PaperSummary.counts: PrepCounts{none, queued, running, ready, failed}`，`status: PaperStatus`；`PaperDetail` 另带 `pages: list[PageInfo]` |
| `QuestionSummary` / `QuestionDetail` / `QuestionPage` / `QuestionPatch` / `QuestionOpen` / `QuestionLink` / `QuestionState` | `prep: QuestionPrep = none|queued|paused|running|ready|failed`；`excerpt`；`thumb`（题材料图的地址）；`options`。v0.9b 加 `hl: list[tuple[int, int]]`、`similar: int`、考点（WP9-E0，连同 `QuestionPatch`），v0.9c 加 `answer_check`（WP9-I0） |
| `TopicNode` | `id, name, aliases, children, kinds` |
| `PrepRequest` / `PrepEstimate` / `PrepQueued` / `QueueState` / `QueuePatch` / `Cost` | `Cost{amount, unit: cny|wtok}` |
| `ModelPrice`（`settings.py`） | `input, output, cache_read, cache_write`（元 / 百万 token），`tts_chars`（元 / 百万字符，可空）；挂在 `ModelOverride.price` |

`gen.py` 的 `ROOTS` 加：`paper-list`、`paper-detail`、`question-page`、`question-detail`、`split-plan`、`split-edit-request`、`import-batch`、`queue-state`、`prep-estimate`、`page-layout`。WP9-0 加了其中 v0.9a 的 7 个，另加三个事件与回答 `import-progress`、`question-open`、`question-state`；`split-edit-request`（WP9-I0）、`queue-state`、`prep-estimate`（WP9-E0）由各自的契约包加。ingest 也依赖 `contracts`，所以 `PageLayout`、`SplitPlan` 两边同一份定义。

### 9.4 ingest 新接口（只给 tutor 调，仍只听 127.0.0.1）

```
POST /papers/{pid}/files/{k}/pages        {start, max_pages} → {pages: [{n, file_page, w, h, text_layer: bool, reason}]}   栅格化，写 pages/<n>.webp
POST /papers/{pid}/pages/{n}/layout       {redact: bool} → PageLayout                 文字层或 OCR，写 layout/<n>.json
POST /papers/{pid}/split                  {pages: int[], rev} → SplitPlan             确定性切题
POST /papers/{pid}/crop                   SplitQuestion → {material_id, text}          题材料（data/materials/）
POST /papers/{pid}/edit                   {plan, edits} → SplitPlan                    应用校对操作（v0.9c）
```

---

## 10 里程碑与工作包

### 10.0 分包规则

沿用 V05-ARCH §9.0：每个包一个代理完成，**写入的文件互不重叠**（「文件」列以外只读）；每个里程碑第一个包定契约；契约只经 `scripts/gen-contracts.sh` 生成；每包交代码、测试、`docs/handoff/V09-<包名>.md`（接口、实测数字、缺口）；名表检查 0 命中；`pnpm test` 不红。测试只用 mock（`tutor.testing.provider_mock`）和本机生成的样卷（§10.5）。

### 10.1 v0.9a「整卷能进、能点开听」

**交付**：一次拖进多份卷（PDF / 照片组 / 文字），自动切题，题库列表和卷视图里看得到每道题和状态，点开任意一题就在课堂面板里备课、听课。没有队列、没有搜索。

| 包 | 内容 | 文件（只有本包写） | 依赖 |
|---|---|---|---|
| **WP9-0 契约与库骨架** | `library.py` 的 v0.9a 部分（`PageLayout`、`SplitPlan`、`Import*`、`Paper*`、`Question*` 的摘要与详情、`QuestionOpen`）；`gen.py`；迁移执行器与 `0001_init.sql`（§4.2 除 `qfts`、`qband`、`similar`、`prep_jobs`、`spend` 外的表）；`check-names.py` 的 `ROOTS` 加 `docs/V09-ARCH.md` | `packages/contracts/contracts/{library.py,__init__.py,gen.py}`、`packages/contracts/{schema,ts}/*`（生成）、`packages/contracts/tests/test_contracts_v09.py`、`services/tutor/tutor/library/{__init__.py,db.py}`、`services/tutor/tutor/library/migrations/0001_init.sql`、`services/tutor/tests/library/test_db.py`、`scripts/check-names.py` | — |
| **WP9-A ingest 整卷** | 页级接口（§9.4 前四个）；文字层读取与上下标还原；纠斜（坐标层面）；页眉页脚；姓名栏涂白；分栏与阅读顺序；行分类；跨页确定性切题；题材料裁图拼接与锚点换算；OCR 锁改成每页；页面图 WebP；论文目录 `data/papers/` | `services/ingest/ingest/{paper.py,textlayer.py,columns.py,classify.py,split.py,crop.py,redact.py,app.py,render.py,store.py}`、`services/ingest/tests/{test_textlayer.py,test_columns.py,test_classify.py,test_split.py,test_crop.py,test_redact.py,test_paper_api.py}` | WP9-0 |
| **WP9-B 题库服务** | `LibraryStore`（卷、页、大题、题、小问、选项、答案、导入任务的读写）；`ImportRunner`（持久化、逐页调 ingest、单页失败隔离、重启续跑、`import` / `paper` 事件）；粘贴文字切题；`/api/library` 的 v0.9a 路由与 SSE；`/questions/{id}/open` 建会话；`/link`；虚拟卷「零散题目」与已有会话的一次性导入；`keep` 并上题库的课；会话表加 `question_id` | `services/tutor/tutor/library/{store.py,imports.py,textsplit.py,api.py,events.py,legacy.py}`、`services/tutor/tutor/app.py`、`services/tutor/tutor/sessions/store.py`、`services/tutor/tests/library/{test_store.py,test_imports.py,test_api_v09a.py}` | WP9-0；接 WP9-A 的接口先用桩 |
| **WP9-C 网页：题库 v0.9a** | `/library` 路由；左栏「题库」入口；导入对话框（多文件、照片组排序、粘贴页签、姓名栏开关）；卷列表（导入进度、状态堆叠条）；卷视图（大题分组、题行、徽标、题图缩略）；点开题 → `createLesson` + `/link` + `/open` → 复用 `LessonPage embed`；单条 SSE；窄屏规则 | `apps/web/src/library/{LibraryView.tsx,PaperList.tsx,PaperView.tsx,QuestionRow.tsx,ImportDialog.tsx,api.ts,events.ts,library.css}`、对应 `*.test.tsx`、`apps/web/src/App.tsx`、`apps/web/src/chat/{ChatApp.tsx,Sidebar.tsx}`、`apps/web/e2e/library.spec.ts` | WP9-0 |
| **WP9-D 样卷与评分** | 合成样卷生成器（§10.5）；标准答案格式；切分评分脚本；把 p01–p06 的原题原文放进几份样卷，好让 e2e 用样例重放听课 | `fixtures/tools/{make_papers.py,split_score.py}`、`fixtures/papers/specs/*.json`、`fixtures/papers/README.md`、`services/ingest/tests/conftest.py`（生成样卷的 fixture） | — |

**v0.9a 验收**（`pnpm test` + `pnpm test:e2e`，全部 mock 与本机生成的样卷）：

1. `test_columns.py`：双栏、三栏（A3 横排）、单栏、带通栏标题、带跨栏大图的合成页，阅读顺序与标准答案逐行一致。
2. `test_split.py`（文字层 PDF 样卷 12 份）：题边界 F1 ≥ 0.98；题号序列完全正确；大题、题型、分值全对；小问与选项切分 ≥ 95%。（扫描样卷 12 份：题边界 F1 ≥ 0.92，题图归属 ≥ 0.9。）
3. `test_split.py::test_answers_never_in_question`：所有样卷里，没有任何答案行（「参考答案」区或【答案】【解析】行）进入任何一道题的 `text` 或题材料的锚点；题材料图上答案行的位置像素全白。**硬性要求，0 例外。**
4. `test_redact.py`：卷头含「姓名：张小明 班级：高三(2)班 考号：…」的样卷，`PageLayout`、`library.db`（全库 `LIKE '%张小明%'`）、`data/papers/` 与 `data/materials/` 的所有文件里都找不到这个名字；对涂白后的页面图重跑 OCR 也认不出这个名字。
5. `test_textlayer.py`：`x^2`、`a_n`、`x³`、`∅`、全角括号在文字层路径下原样还原（对照 §2.3 的探针）。
6. `test_crop.py`：跨页的题（第 1 页右栏底部到第 2 页左栏顶部）拼成一张图、锚点 `q1.L1…` 连续；`resolve` 对题材料里的任意引文返回的框落在拼接图里对应字的位置（误差 ≤ 2 px）；同一道题重切，材料 id 不变。
7. `test_paper_api.py`：一份 30 页的扫描样卷导入过程中，另一个线程 `POST /materials` 一张照片，等待时间 ≤ 单页 OCR 时间 + 0.5 秒（锁是每页的）。
8. `test_imports.py`：导入 3 个文件（其中 1 个重复、1 页故意损坏）→ 重复文件标 `duplicate_of`；坏页 `failed`，其余页和题照常入库，卷状态 `partial`；中途杀掉 runner 再起，不重做已完成的页；`import` 事件按页到达。
9. `test_api_v09a.py`：`/questions/{id}/open` 首次建会话、再次返回同一个；删卷后会话还在、`question_id` 为空；`keep()` 含题库关联的课，7 天清理不删它们；聊天发题后题出现在「零散题目」里。
10. e2e `library.spec.ts`：拖入 2 份 PDF 样卷 + 一组 3 张照片 → 列表出现 3 份卷并显示「导入中」→ 完成后进卷视图，题数、题号、大题与标准答案一致 → 点开含 p01 原题的那道题 → 课堂面板播放（样例重放，不调模型）→ 左栏出现「卷名 · 第 n 题」会话 → 窄屏（700 px）下面板盖住列表、返回可用。
11. 隐私扫描：测试结束后日志里没有题目文字、答案文字、文件名（§10.4 共同验收）。

### 10.2 v0.9b「能搜、能批量备课」

**交付**：全文检索与筛选、元数据与考点、同题 / 相似题；持久化备课队列（优先级、并发、预算、暂停取消、重试、重启续跑）；多选批量备课；聊天输入框多文件与「这张图里有几道题」。

| 包 | 内容 | 文件 | 依赖 |
|---|---|---|---|
| **WP9-E0 契约 v0.9b** | `QuestionPage` 的检索字段、`TopicNode`、`PrepRequest` / `PrepEstimate` / `PrepQueued` / `QueueState` / `QueuePatch` / `Cost`、`ModelPrice` 与 `ModelOverride.price`；迁移 `0002_search.sql`（`qfts`、`qband`、`similar`）、`0003_queue.sql`（`prep_jobs`、`spend`） | `packages/contracts/contracts/{library.py,settings.py,gen.py}`、生成物、`packages/contracts/tests/test_contracts_v09b.py`、`services/tutor/tutor/library/migrations/{0002_search.sql,0003_queue.sql}` | v0.9a |
| **WP9-E 检索** | 规整（上下标、LaTeX 平写、位置映射）、二元组切词、FTS 读写与换表重建、查询解析、bm25 与筛选、单字回退、高亮与摘要、游标分页；`reindex --fts` | `services/tutor/tutor/library/{normalize.py,search.py}`、`services/tutor/tests/library/{test_normalize.py,test_search.py}`、`fixtures/library/search_vectors.json` | WP9-E0 |
| **WP9-F 元数据、考点、去重** | 学科 / 年份 / 卷别 / 题型 / 难度估计；考点树 JSON（数学、物理、化学、生物）与规则打标；题目卡收割；`qkey`、dHash、MinHash + LSH、同题 / 相似与 `diff`；`reindex` 的其余部分与 `stats`、`--check` | `services/tutor/tutor/library/{meta.py,tags.py,dedup.py,cards.py,cli.py,__main__.py}`、`services/tutor/tutor/library/topics/*.json`、`services/tutor/tests/library/{test_meta.py,test_tags.py,test_dedup.py,test_cli.py}`、`fixtures/library/tag_vectors.json` | WP9-E0 |
| **WP9-G 备课队列** | `PrepRunner`（从 `routes.py` 抽出、用户取消与进程关闭分开、结束回调）；`PrepQueue`（调度、优先级、并发、重试表、整队暂停、重启认领、同题去重）；花费记账、单价、预估、三层上限；`/prep*`、`/queue*` 路由与 `queue` / `question` 事件；`/open` 改为入队；批量任务不配倍速、首次打开补倍速 | `services/tutor/tutor/prep/runner.py`、`services/tutor/tutor/api/routes.py`、`services/tutor/tutor/library/{queue.py,spend.py,api_prep.py}`、`services/tutor/tests/library/{test_runner.py,test_queue.py,test_spend.py}` | WP9-E0；与 WP9-B 的 `api.py` 不重叠（新路由放 `api_prep.py`，由 WP9-B 已留的挂载点挂上） |
| **WP9-H 网页 v0.9b** | 搜索框与筛选条、按题结果（高亮、无限滚动）、`?find=` 路由；多选与操作条、批量备课确认（预估、复用数、上限）；队列条（暂停 / 继续 / 并发 / 每日上限 / 取消）；详情抽屉（考点增删、难度、相似题）；设置页模型表的单价列；聊天输入框 `multiple`、「这像是试卷」提示、导入卡片、「这张图里有几道题」选择 | `apps/web/src/library/{SearchBar.tsx,Filters.tsx,ResultList.tsx,SelectionBar.tsx,PrepDialog.tsx,QueueBar.tsx,QuestionDrawer.tsx}`、对应测试、`apps/web/src/chat/{Composer.tsx,Thread.tsx,api.ts}`、`apps/web/src/settings/`（模型表的单价列所在文件）、`apps/web/e2e/library-b.spec.ts` | WP9-E0 |

**v0.9b 验收**：

1. `test_normalize.py` 与 `search_vectors.json`（≥ 120 条）：「x²」「x^2」「x^{2}」三种写法互相搜得到；「a₁」「a_1」「a_{1}」同；全角 / 半角括号、「≤」与「\leq」同；`owner` 映射对每条向量往返一致。
2. `test_search.py`：二元组短语查询、多片段 AND、单字回退、筛选组合、bm25 排序稳定（同分按卷与题号）、高亮区间落在原文的对应字上；合成 5 万题库：建索引 ≤ 30 秒，第 95 百分位查询 ≤ 50 毫秒（含筛选与摘要）。
3. `test_dedup.py`：同一道题来自文字层样卷和扫描样卷 → 同题、共用课；p05 把「Aa」改成「aa」的变式 → 相似、不共用、`diff` 含「Aa」→「aa」；把题图换成另一幅、文字不变 → 不是同题。
4. `test_tags.py`：`tag_vectors.json`（≥ 150 道带人工考点的合成题）规则打标的前 3 命中率 ≥ 80%（基线，记录实测值）；用户删掉的标签 `reindex` 后不回来；题目卡收割把 `methods` 对上叶子。
5. `test_queue.py`：
   - 并发：60 个批量任务、`concurrency = 2`，任何时刻在跑的批量任务 ≤ 2；期间聊天发题立即开始。
   - 优先级：排队时点开一道未备的题 → 它下一个启动。
   - 重试：mock 回 429 → 1 / 5 / 30 分钟（用假时钟）后重试，第 4 次失败标 `failed`；`model_auth` → 整队暂停且后续任务不启动。
   - 预算：每天上限设为 2 节课的花费 → 第 3 个任务启动前整队暂停，`queue` 事件带原因；批上限同理。
   - 重启：任务跑到一半重建 app（同一数据目录）→ 已完成的不重跑，在跑的由 `job.json` 续跑并被调度器认领，排队的按原顺序继续。
   - 取消：取消在跑的任务 → `job.json` 删除、状态 `cancelled`，重启后不复活；进程关闭（lifespan 结束）→ 下次续跑（与今天一致）。
   - 同题：同一题材料被两道题和一次重复点击请求 → 队列里只有一行。
6. `test_spend.py`：有单价时按元记账，与手算一致到 0.01 元；没有单价时按加权 token；预估取最近 20 个的中位数。
7. e2e `library-b.spec.ts`：搜索「二面角」→ 结果高亮 → 筛选「数学 / 解答题」→ 多选 5 道 → 确认框显示预估和「其中 n 道直接复用」→ 队列条出现 → 暂停 → 继续 → 全部「可以听」（mock 场景与样例重放）；聊天输入框选 2 个文件 → 提示导入题库 → 导入卡片 → 去题库看；上传一张含 3 道题的照片 → 选择第 2 道 → 只用那道题的题材料备课。
8. 精确档回归：p01–p06 的 `lesson.json` 按 V05-ARCH §2.2 的要求不变（`golden_check.py`）。

### 10.3 v0.9c「能校对、模型辅助、对答案」

| 包 | 内容 | 文件 | 依赖 |
|---|---|---|---|
| **WP9-I0 契约 v0.9c** | `SplitEdit` 联合与 `SplitEditRequest`；`QuestionState.answer_check`；迁移 `0004_review.sql`（`questions.answer_check`、修订保留） | `packages/contracts/contracts/library.py`、生成物、`packages/contracts/tests/test_contracts_v09c.py`、`services/tutor/tutor/library/migrations/0004_review.sql` | v0.9b |
| **WP9-I 校对** | ingest `edit` 接口（应用操作、重算归属、只重裁受影响的题）；tutor 侧修订、乐观并发、撤销、`qkey` 变化时解除课的关联；校对界面与键盘 | `services/ingest/ingest/edit.py`、`services/ingest/tests/test_edit.py`、`services/tutor/tutor/library/review.py`、`services/tutor/tests/library/test_review.py`、`apps/web/src/library/{SplitEditor.tsx,SplitEditor.test.tsx}`、`apps/web/e2e/library-review.spec.ts` | WP9-I0 |
| **WP9-J 模型辅助** | `split@v1`、`tag@v1` 提示词；`library/assist.py`（触发条件、校验、合并、预算、记账）；请求角色 `split`、`tag` 与 `REQUEST_ROLE` 映射；mock 场景 `paper_split`、`paper_split_bad`、`paper_tag` | `services/tutor/tutor/library/{assist.py,prompts/split.v1.md,prompts/tag.v1.md}`、`services/tutor/tutor/providers/base.py`（只加两行映射）、`services/tutor/tutor/modelport/__init__.py`（只扩 `role` 字面量）、`services/tutor/tutor/testing/scenarios_v09.py`、`services/tutor/tests/library/test_assist.py` | WP9-I0 |
| **WP9-K 答案对照与收尾** | 答案比较（§5.3）；`export-truth`；DEPLOY / DEVELOPMENT / README / HISTORY 更新（题库、`data/papers/`、`library.db` 的备份与隐私、SPA 路由加 `/library`）；5 万题规模测试脚本；联调记录 `docs/handoff/V09.md` | `services/tutor/tutor/library/answers.py`、`services/tutor/tests/library/test_answers.py`、`fixtures/tools/library_scale.py`、`docs/{DEPLOY.md,DEVELOPMENT.md,HISTORY.md}`、`README.md`、`docs/handoff/V09.md` | WP9-I0 |

**v0.9c 验收**：

1. `test_edit.py` / `test_review.py`：合并、拆分、改框、标答案、涂掉、改号各一例，结果与手工构造的期望 `SplitPlan` 相同；`base_rev` 过期返回 409；撤销回到上一修订且题材料 id 也回到原值；改了题目文字的题解除课的关联，没改的保留。
2. `test_assist.py`：置信度 < 0.8 的样卷页在配置了 mock `vision` 时自动走一遍，`paper_split` 场景把题边界 F1 从确定性的值提高到 ≥ 0.98；`paper_split_bad`（引用不存在的行号、一行归两题）被拒，页保持「待校对」；每批 30 页上限生效；没有配置模型时不调用、按钮灰掉。
3. `test_answers.py`：卷面答案「12/5」与课的答案 `\frac{12}{5}` 判 `agree`；「(1,2)」与「1<x<2」判 `agree`；数值不同判 `differ`；解析不了判 `unknown`；结果不出现在任何发给页面的课程数据里。
4. e2e `library-review.spec.ts`：打开一份「待校对」样卷 → 用键盘合并被切开的跨页题、把一行标为答案 → 保存 → 题数和题图更新，徽标从「待校对」消失。
5. 规模（`library_scale.py`，合成 5 万题、2000 份卷的元数据，不跑 OCR）：卷列表首屏 ≤ 100 毫秒，搜索第 95 百分位 ≤ 50 毫秒，`reindex` 全量 ≤ 3 分钟，库文件 ≤ 200 MB。

### 10.4 每个里程碑共同的验收

- `pnpm test` 全绿（名表 0 命中、契约新鲜、pytest 两个环境、tsc、vitest）；`pnpm test:e2e`（`pnpm dev` + mock）全过。
- 精确档 p01–p06 的回归不变；聊天首页的现有 e2e（`chat.spec.ts` 等）不改也全过。
- 隐私：测试结束扫描数据目录与日志：没有音频以外的新增原始上传残留（`data/papers/*/in/` 为空）、没有姓名样本、日志里没有题目 / 答案 / 搜索词 / 文件名。
- 交接文档写清实测数字与缺口；DEPLOY 的「数据目录」表加 `library.db` 与 `data/papers/`。

### 10.5 样卷（本机生成，不下载数据集）

- **生成器** `fixtures/tools/make_papers.py`：读 `fixtures/papers/specs/*.json`（每份卷的题目、大题、分值、选项、小问、题图种类、答案区方式、卷头、栏数、纸张方向），渲染成 HTML，用本机 Chrome 无头打印成**带文字层的 PDF**（e2e 已要求本机 Chrome，`channel: 'chrome'`）；字体用已经在 `node_modules` 里的霞鹜文楷屏幕版（OFL-1.1，经它自带的 CSS 加载），macOS 上另用系统宋体出一组变体（只在本机生成、不入库）。再用 pypdfium2 把 PDF 栅格化，加 0.3°–1.5° 旋转、轻微噪点和亮度不均，得到**扫描版**；照片组就是扫描版的逐页 PNG。题图用 SVG 画（三角形、四棱锥线框、函数图、表格）。
- **标准答案**：生成器同时写 `<卷>.truth.json`（每道题的题号、大题、题型、所在页与矩形、题图、小问、选项、答案文字），坐标由 Chrome 打印前在页面里量出的元素框换算。
- **覆盖面**（12 份）：单栏 / 双栏 / A3 三栏；大题续号与每大题从 1 起；跨栏、跨页的题；带图的选择题；题内【答案】【解析】；卷末「参考答案」；卷头姓名栏；页眉页脚；只有一道题的卷；含 p01–p06 原题原文的卷（e2e 用样例重放听课，不调模型）；一份故意编号混乱、低置信度的卷（给校对和模型辅助用）。
- 生成物放 `fixtures/papers/.gen/`（`.gitignore`），像 `fixtures/audio` 的 `say` 片段一样测试前生成；生成不了（没有 Chrome）时相关用例 skip 并说明。
- **评分** `split_score.py`：题边界 F1（按行归属）、题号序列准确率、题图归属准确率、答案泄漏数（必须 0）、姓名泄漏数（必须 0）。真实卷子的评测：用户在校对界面改好后 `export-truth` 导出到 `fixtures/papers/real/`（`.gitignore`，不入库），同一个脚本评分。

---

## 11 名字

本文新增的名字（契约、表、事件、提示词、命令里用的就是这些）：

| 名字 | 中文 | 说明 |
|---|---|---|
| `library` / `library.db` | 题库 | tutor 里的模块与 SQLite 文件 |
| `paper` | 卷 | 一份试卷，可由多个源文件组成；id `pp…` |
| `section` | 大题 | 「一、选择题」 |
| `question` | 题 | 有题号的一道题；库里是整数 id |
| `part` | 小问 | 「(1)」；与 `CardPart` 同义 |
| `option` | 选项 | A–D |
| `question material` | 题材料 | 一道题裁图拼接出的普通材料 `m…` |
| `PageLayout` | 页版面 | ingest 一页的行、栏、题图 |
| `SplitPlan` / `SplitEdit` | 切分方案 / 校对操作 | §3.4、§3.7 |
| `qkey` | 题键 | `problem_key` 规整文字的哈希，判同题 |
| `fig_hash` | 题图指纹 | dHash |
| `same` / `near` | 同题 / 相似题 | §4.6 |
| `topic` | 考点 | 考点树的叶子，id 形如 `math.solid.dihedral` |
| `import batch` / `import item` | 导入任务 / 导入项 | id `ib…` |
| `PrepRunner` / `PrepQueue` | 备课执行器 / 备课队列 | §5.2、§6 |
| `wtok` | 加权 token | 没有单价时的花费单位 |
| `split@v1` / `tag@v1` | 切题 / 打标提示词 | §3.6、§4.4 |
| `answer_check` | 答案对照 | `agree` / `differ` / `unknown` |

刻意避开的：不用 `check` 作答案对照的字段名（与模型层的 `check` 撞，V05-ARCH §11.3 同理），用 `answer_check`；队列状态不用会和 `LessonStatus` 混淆的 `ready`，题的徽标状态集合 `QuestionPrep` 单独定义。

---

## 12 风险、不做与待定

### 12.1 风险

| # | 风险 | 缓解 |
|---|---|---|
| R1 | OCR 丢上下标和符号（§2.3 实测「x²」→「x」，「∅」丢失），题目文字错了，写课模型会读错题 | 带文字层的 PDF 走文字层并还原上下标；扫描件的题材料仍是**图**，`vision` 角色读的是图（今天就这样），OCR 文字只作锚点；低置信行在详情里标黄；校对界面可改；模型辅助切题时同时请模型指出疑似丢上标的行（只标记，不改字） |
| R2 | 真实试卷版式远比合成样卷乱（拍照弯曲、阴影、手写批注、表格题） | 置信度 + 「待校对」；校对界面；`export-truth` 把用户改好的卷变成回归用例；评测指标在真实卷上单独记录，不与合成卷混算 |
| R3 | 答案泄漏给学生（答案区没认出来、题内解析行格式少见） | 答案区规则表可扩充；合成样卷覆盖常见格式且「答案泄漏 = 0」是硬验收；卷末答案区之后的行一律不进题；校对的「标为答案」 |
| R4 | 姓名漏涂（卷头格式少见、名字写在页边） | 规则覆盖常见字段名；校对界面「涂掉」；DEPLOY 写明限制 |
| R5 | 批量备课花费失控 | 三层上限；确认框给预估；没有单价时用加权 token；限流时整队暂停；每天最多超一节课的 `PrepBudget`，照实写在界面上 |
| R6 | 磁盘涨得快（一节课 2–6 MB） | 缺省不自动备课；批量不配倍速；`stats` 报磁盘；预估框显示磁盘；题库的课不受 7 天清理，所以要提供「删除这份卷的课」 |
| R7 | 队列把聊天挤慢（模型限流、edge-tts 并发） | 聊天优先级 0、不排队；批量并发缺省 2；限流时整队暂停而不是继续撞 |
| R8 | 单进程里 SQLite 写冲突（导入、队列、会话同时写） | 每个库一把线程锁、短事务、WAL、`busy_timeout`；重建索引用换表，不长时间持锁 |
| R9 | 模型切题编造内容 | 只许引用行号和图号；校验不过就丢；不许输出题目文字 |
| R10 | 同题误判导致张冠李戴（文字一样、图不一样） | 同题要求题图指纹也相近；有疑问时宁可不复用（再花一节课的钱） |
| R11 | `routes.py` 抽出 `PrepRunner` 时破坏现有的续跑与清理 | WP9-G 先把现有 `test_api.py`、`test_lesson_cache.py`、`test_sessions_api.py` 跑绿再加新功能；行为对照表写进交接文档 |
| R12 | 考点树手写，覆盖与准确率有限 | 先做与内核对应的四科；规则命中率作为基线记录；用户改的标签优先；题目卡收割零成本补充 |
| R13 | 合成样卷让指标好看、真实卷子不行 | 真实卷子评测通道（`fixtures/papers/real/`，不入库）；验收数字注明「合成样卷」 |

### 12.2 不做（本版刻意不做）

Word 试卷导入；手写作答识别与批改；向量 / 语义检索；在线题库抓取；组卷与导出；多用户与共享；做题模式；自动识别作答痕迹；模型估难度；LaTeX 公式 OCR 模型（需要下载模型）；中文分词词典（词典文件大，对检索收益小，二元组已够用）。

### 12.3 待定问题与本文的决定（不再请示，按此执行；要改随时改）

| # | 问题 | 决定 |
|---|---|---|
| Q1 | 题库单独一个库，还是并进 `sessions.db`？ | 单独 `library.db`（§4.1） |
| Q2 | 聊天发的单题进不进题库？ | 进，放「零散题目」；旧会话一次性导入 |
| Q3 | 导入后自动备课？ | 缺省关；导入对话框可勾，勾时显示预估 |
| Q4 | 模型辅助切题缺省开不开？ | 只在低置信页、有 `vision` / `task` 模型、每批 ≤ 30 页时自动跑；否则手动按钮 |
| Q5 | 模型打标？ | 缺省关 |
| Q6 | 卷面答案给不给写课模型？ | 不给；只做事后对照，题库详情里折叠显示 |
| Q7 | 源文件留不留？ | 导入成功后删，只留 sha256、页面图和题材料 |
| Q8 | 卷头姓名栏涂不涂？ | 缺省涂 |
| Q9 | 批量备课配不配 1.25 / 1.5 倍速？ | 不配；第一次打开这道题时补 |
| Q10 | 批量并发 | 2（可调 1–4）；聊天与「现在就听」不排队 |
| Q11 | 花费上限缺省值 | 每天 30 元（有单价）或 500 万加权 token（没有单价，约 50 节课）；每批 = 1.5 × 预估 |
| Q12 | 单价从哪来？ | 用户在设置页填；不内置价格表 |
| Q13 | 相似阈值与同题条件 | 相似：`text_similarity` ≥ 0.85；同题：`qkey` 相同且题图 dHash 距离 ≤ 6；相似题不共用课 |
| Q14 | 题库导入的文件上限 | 100 MB、200 页一个文件（聊天仍 40 MB、20 页） |
| Q15 | Word 试卷 | v0.9 不支持，提示另存为 PDF |
| Q16 | 难度 | 按题位估计 + 用户可改；不调模型 |
| Q17 | 考点树覆盖 | 数学、物理、化学、生物；其他学科只做导入和检索 |
| Q18 | 题库界面放哪？ | 聊天外壳里的 `/library` 视图，课堂面板共用 |
| Q19 | 页面图格式 | 卷的页面图存 WebP（质量 90，探针里约为 PNG 的 1/8）；题材料仍是 PNG（沿用 `Page.img` 与 `image/png` 的约定） |
| Q20 | 一张照片里有多道题时 | 让用户挑一道；「都要」则导入题库 |
| Q21 | 点开题时建会话，还是备课时就建？ | 点开时建；批量备课不建 |

---

## 13 许可

| 组件 | 用在哪 | 许可 | 状态 |
|---|---|---|---|
| SQLite（含 FTS5，Python 标准库 `sqlite3`） | `library.db`、全文检索 | 公有领域 | 已有（3.50.4） |
| pypdfium2 5.15.2（PDFium） | 栅格化、文字层与字框 | Apache-2.0 / BSD-3-Clause（PDFium 为 BSD-3） | 已有（ingest） |
| RapidOCR 3.10.0 + onnxruntime | OCR（模型随 wheel） | Apache-2.0 / MIT | 已有（ingest） |
| Pillow | 裁图、拼接、涂白、WebP、dHash | MIT-CMU（HPND） | 已有 |
| numpy | 分栏投影、MinHash | BSD-3-Clause | 已有（两个环境） |
| sse-starlette、FastAPI | 题库事件流与路由 | BSD-3-Clause / MIT | 已有 |
| 霞鹜文楷屏幕版（`lxgw-wenkai-screen-web`） | 合成样卷的字体（由 Chrome 嵌入 PDF） | OFL-1.1（允许嵌入） | 已有（node_modules） |
| Google Chrome（本机） | 生成样卷 PDF（只在测试时） | 本机软件，不分发 | e2e 已要求 |
| 系统宋体（macOS） | 只在本机生成一组样卷变体，不入库 | 系统字体，不分发 | 可选 |

**没有新增依赖**：Python 两个环境、网页都不加包。客户端没有 GPL / AGPL。

---

## 14 名表检查

本文写好后：

- 仓库：`scripts/py python scripts/check-names.py`。
- 本文：复制到临时目录的 `docs/handoff/` 下，用 `scripts/py python scripts/check-names.py --root <临时目录>` 检查。本文进入仓库的检查范围由 WP9-0 在 `ROOTS` 里加上。

2026-12-14：仓库 842 个文件 0 命中（3 行豁免，均为原有）；本文的副本 0 命中。初稿里提到的一个第三方数据库的名字命中了名表，已改成泛称。

---

## 15 v0.9a 落地状态（2026-12-14 联调）

WP9-0、A、B、C、D 并行完成后第一次合起来跑。联调改了下面几处（各自一个提交，都带测试）：

| 问题 | 改法 |
|---|---|
| 卷上的题文字带印出的题号和分值（`7．（18分）如图…`），`problem_key` 与 p01 不同，样例不重放；题库的 `qkey` 也因此随卷而变 | `problem_key` 自己去掉开头的一个题号（`n.` `n、` `第n题`）和紧跟的分值（`(n分)` `(本小题满分n分)`）；后面紧跟数字的不动（`3.5 kg`、`1、2、3`）。重放、金样材料匹配、`qkey` 都经它，所以只改这一处 |
| 题的裁图与 p01 是同一道题，但行的断法不同，手写讲稿逐行引用 d1 的行，编译不过 | 写课的是重放、材料的行又不是样例的行时，用样例的金样材料（`same_problem` 成立，符合 FIX3 §1）；学生拍的样例原图（行与金样相同）仍用自己的材料 |
| 姓名栏在 layout 才涂白，raster 与 layout 之间页面图和文字层侧车里还有姓名；导入被取消或进程被杀时会留在盘上 | 卷的第一页在 raster 时、页面图第一次写盘前涂白（文字层用文字层的行，扫描 / 照片多跑一次 OCR；这次 OCR 失败就不写这一页，记 `ocr_failed`）；`RasterRequest.redact`（缺省 true）由 tutor 按导入选项传；layout 再查一遍，`PageLayout.redacted` 是两次之和 |
| 「零散题目」里旧会话的样例照片题（`d1`）缩略是 `/api/materials/d1/pages/0.png`（404），摘要为空 | 金样材料用它自己的页面名（`d1.png`），文字从金样索引回填 |
| 粘贴文字「A.1 B.-1 C.i D.-i」不切成选项；摘要带着选项原文（OCR 的选项行粘在一起时也是） | 选项标记后面允许数字；有选项的题摘要截到第一个选项标记（`textsplit.excerpt`） |
| 题库开的会话在课备好后被改成课的标题，「卷名 · 第 n 题」丢了 | 带 `question_id` 的会话建时就记 `title_set`（同用户改过名） |
| e2e：样例重放 15 秒内备好会自动播放，用例却只等「开始听课」按钮；卷名在「加载中…」时就被读走 | 等「课堂在播」或「开始听课」二者之一；等卷名加载完再读 |

`docs/handoff/V09-A.md` 联调开始时与提交一致，没有未提交的改动；其中「姓名栏涂白发生在 layout 这一步」一条已按上面的改法改写。

### 15.1 验收（§10.1）

本机 Apple Silicon；样卷是 WP9-D 生成器的 12 份验收卷（`s13-messy` 不计）。

| # | 内容 | 结果 | 实测 |
|---|---|---|---|
| 1 | 分栏与阅读顺序 | 通过 | `test_columns.py` 9 个用例；单栏、双栏、A3 三栏、通栏标题、跨栏大图逐行一致 |
| 2 | 切题指标 | 通过 | 文字层 12 份：题边界 F1 1.0，题号序列 1.0，大题 / 题型 / 分值 1.0，小问与选项 1.0，题图 1.0，行归属 1.0；扫描 12 份：F1 0.947（线 0.92），序列 1.0，题图 1.0，行归属 0.986。每页（raster→split）文字层 0.27 s，扫描 2.18 s（含第一页多出的一次 OCR） |
| 3 | 答案不进题目 | 通过 | 两组样卷答案泄漏 0（文字、行 id、锚点、材料图上答案行位置的像素都查）；合成用例 `test_answers_never_in_question_synthetic` |
| 4 | 姓名涂白 | 通过 | `test_redact.py` 12 个用例：版面、方案、`data/papers/`、`data/materials/` 无姓名，对存下的页面图重跑 OCR 认不出；新加的用例只跑 raster、不跑 layout，盘上同样没有姓名。两组样卷姓名泄漏 0。e2e 与手动导入后扫描整个数据目录：0 处 |
| 5 | 文字层上下标、∅、全角括号 | 通过 | `test_textlayer.py` 6 个用例 |
| 6 | 跨页题拼图、锚点、`resolve` | 通过 | `test_crop.py` 8 个用例；引文框误差 ≤ 2 px，重切材料 id 不变 |
| 7 | 每页一把锁 | 通过 | 30 页扫描卷导入中传一张聊天照片：单独 0.71 s，导入中 2.05 s，一页 OCR 中位 1.42 s（最长 1.71 s） |
| 8 | 导入：重复、坏页、杀掉续跑、按页事件 | 通过 | `test_imports.py` 11 个用例 |
| 9 | `/open`、删卷、`keep`、聊天题进「零散题目」 | 通过 | `test_api_v09a.py` 10 个用例（联调加了样例缩略一条，并在打开—关联那条里断言会话标题不被课改掉） |
| 10 | e2e `library.spec.ts` | 通过 | 真栈（另起一套 ingest / tutor / web，数据目录是临时目录，没有配置模型，TTS 静音）：2 份文字层 PDF + 3 张照片 → 3 份卷，题号与大题同标准答案 → 点开 p01 那道题 → 样例重放、课堂面板播放 → 左栏「卷名 · 第 7 题」→ 700 px 面板盖住列表、返回可用；整条 11–12 s。`chat.spec.ts` 同一套栈上 2 条照常通过 |
| 11 | 隐私 | 通过 | `test_logs_carry_no_question_text_answers_or_file_names`（DEBUG 级）；联调那套栈的 ingest / tutor 日志没有汉字、没有文件名；导入后 `data/papers/*/in/` 为空 |

`pnpm test` 全绿：名表 0 命中，契约新鲜，p01–p06 精确档回归不变，主环境 pytest 6575 通过（2 跳过），ingest 171 通过（12 份样卷的两条验收用例真跑，不跳过），tsc 通过，vitest 板书运行时 610、网页 694 通过。

手动导入（经 `/api/library`，照片组，`photos = one`）：`s10-cross-page` 扫描 4 张 → 5 题，题号、大题、题型与标准答案一致，4 页全读出，卷 `ready`，6.6 s；`s01-single-basic` 扫描 3 张 → 10 题、3 个大题，全对，`ready`，6.1 s。两份都没有「待校对」页。

### 15.2 还没做 / 已知差距

- 扫描版题边界 F1 0.947：OCR 整行漏读（只有下划线的行）时那一行不进题；OCR 把同一行的两个选项粘在一起时选项文字不准（题界不受影响）。
- 样例重放落在金样材料上：课堂里显示的是样例的原图，不是卷上裁下的那块（只影响 p01–p06 这几道样例题）。
- 只在合成样卷上量过；真实卷子要等 v0.9c 的校对与 `export-truth`。
- v0.9b（检索、筛选、考点、同题、批量备课队列）与 v0.9c（校对、模型辅助、对答案）都还没开始；「重试这一页」、列出导入任务、取消导入的界面也没有。

---

## 16 v0.9b 落地状态（2026-12-14 联调）

WP9-E0、E、F、G、H 各自提交后第一次合起来跑。联调补了下面几处（各带测试）：

| 问题 | 改法 |
|---|---|
| H 的文件有 15 处名表命中（备课确认框、抽屉、搜索框里的三个标注类名和变量） | 改成 remark 一族的名字；名表 0 命中 |
| `GET /questions/{id}` 不填 `same` / `near` | 取详情后调 `dedup.fill_detail` |
| `finish_paper` 不调 `after_questions_changed`，卷级学科要等重建索引才从题文猜出 | 卷状态写完后对该卷全部题调一次 |
| 备课完成后题目卡的方法名到不了考点和检索；同题孪生的课只在孪生的课目录里有时才复用 | 队列在任务 `done` 时调 `cards.apply` 并重写检索行；去重候选加上 `dedup.same_lesson`（孪生的课 ready / running / queued，包括它自己接上的），预估和入队的 `reused` 随之变 |
| 网页打开一题仍是三次调用，v0.9b 的 `/open` 入队从没跑过 | `openQuestion` 只调 `/open`（优先级 0，任务启动时会话换到这节课）；「重新备课」= `POST /prep {force}` 再 `/open`；课被队列扣住时面板等 `question` 状态 |
| 整队暂停时 `/open` 不启动：一个没配模型的聊天题让队列停在 `model_not_configured`，之后连样例题都打不开（e2e 暴露） | `/open` 是用户的手势，和聊天一样不受暂停约束（只启动这一行，且不碰带失败原因、等重试的行）；批量任务照旧受暂停约束 |
| `fig_hash` 没人写，同文字不同图的两题被当同题 | ingest 在裁题时算题里最大一幅图的 dHash（`CropResult.fig_hash`，与 tutor 的 `dedup.dhash_gray` 同一算法，两边测同一个向量），tutor 在 `add_question` 里写进 `questions.fig_hash` |
| 聊天里「这张图里有几道题」靠「导入再删卷」 | 新增 ingest `POST /probe` 和 tutor `POST /api/library/probe`：临时目录里读页、切题，每道题裁成材料，随即删掉页和版面，不留卷；选择卡点哪道就用哪道的题材料开聊天题，「都要」才导入并入队 |
| `test_queue.py` 在整套里偶尔红 | 整套重跑和并行 8 份都复现不了；原因是三处靠挂钟的等待：一处 `sleep(0.01)` 等任务结束、一处最多 10 秒的轮询、REST 测试的 10 秒总预算。改成等那个任务本身、按循环轮数而不是秒数、「30 秒内毫无进展才算卡住」 |

### 16.1 验收（§10.2）

本机 Apple Silicon。`pnpm test` 全绿：名表 0 命中，契约新鲜，p01–p06 精确档两项（`--mask-timing` 与逐字节）、p08–p11 金样新鲜度通过，主环境 pytest 7101 通过（4 跳过），ingest 176 通过，tsc 通过，vitest 板书运行时 610、网页 760 通过。

| # | 内容 | 结果 | 实测 |
|---|---|---|---|
| 1 | 规整与向量（E） | 通过 | `test_normalize.py` 230 个用例；`search_vectors.json` 185 条（规整 103、等价组 18、查询 64，要求 ≥ 120）；「x²」「x^2」「x^{2}」「a₁」「a_1」、全角半角括号、「≤」与「\leq」互相搜得到，`owner` 映射往返一致 |
| 2 | 检索（E） | 通过 | `test_search.py` 112 个用例；合成 5 万题、5000 份卷：建索引 8.0–10.1 秒（限 30），500 次查询（含筛选与摘要）p50 6.6–7.9 ms、p95 24.5–29.8 ms（限 50）、p99 81–92 ms、最大 118–153 ms。慢路径在 p95 之外：极常见词 p50 71–80 ms，单字扫描 p50 35–39 ms，「≤」符号扫描单次约 360 ms |
| 3 | 同题 / 相似（F，联调补了真图） | 通过 | `test_dedup.py`：文字层 ↔ 扫描（OCR 换行、全角括号、图加噪声偏移 3 像素）→ 同题并共用课；p05「Aa」→「aa」→ 相似、不共用、`diff` 含「Aa」→「aa」；同文字不同图 → 近似，`diff = ["题图不同"]`。**联调端到端**：真栈导入样卷 s07 的文字层 PDF、它的扫描 PDF 和一份把 p01 题图换成三棱柱、文字不变的变体：p01 那题文字层 ↔ 扫描是同题，变体与二者都是近似（题图不同）。ingest 测试 `test_fig_hash.py`：同一题的文字层版与扫描版题图汉明距离 ≤ 6，不同题的题图 > 6 |
| 4 | 规则打标（F） | 通过（基线） | `tag_vectors.json` 216 题（数学 80、物理 55、化学 41、生物 40）：前 3 命中 213 / 216 = **98.6%**，前 1 命中 90.3%（线 80%）。规则和题是同一个人写的，真实卷子会低得多；用户删掉的标签重建后不回来；题目卡方法名对上叶子；联调加了「课备好后题目卡标签进检索行」的用例 |
| 5 | 队列（G） | 通过 | `test_queue.py` 45 个用例（并发、优先级、重试表、整队暂停、每日 / 批上限、重启认领、取消与进程关闭、同题、REST）；`test_runner.py` 12 个。联调加：题目卡收割、孪生的课已 ready / queued 时复用、暂停时 `/open` 照样启动 |
| 6 | 记账（G） | 通过 | `test_spend.py` 11 个用例：元与手算一致到 0.01 元，没有单价按加权 token，预估取最近 20 个的中位数 |
| 7 | e2e `library-b.spec.ts` | 通过 | 在**自己的栈**上（另起 ingest 7962 / tutor 7960 / 网页 5373，临时数据目录，静音，没有配模型；不碰开发用的栈和 `data/`）：A（搜索 → 筛选 → 选 5 → 确认框 → 暂停 → 继续 → 全部「可以听」→ 详情抽屉）约 10 秒，B（2 个 PDF → 提示 → 导入卡 → 去题库看）4 秒，C（一张含多题的照片 → 选第 2 道，探针不建卷、没有导入批、只备那道题的材料）5 秒；`library.spec.ts`、`chat.spec.ts` 同栈通过 |
| 8 | 精确档回归 | 通过 | `golden_check.py check --mask-timing` 与 `check` 两项通过，p01–p06 不变 |

整套 `pnpm test:e2e`（自己的栈、前面备好 p01–p06、p03-poll、p10、p11 的静音课，协议模拟服务 7871）：**87 通过，4 失败**，全部与本版无关：`demo.spec` 的 p01 真实音频、`v07-voice` 的回声门（要有声的课；这里的课是 `--tts silent`）；`v04-flow`（模拟服务的 `/v1/messages` 次数多于断言的 +5）和 `v05-general` 验收 10（「写课纲」没出现）在备课队列接入**之前**的提交（`b2419e9`）上同样失败，而单独在干净栈上也失败，是这套模拟场景与当前备课管道的差异，不是联调引入的。

隐私（§10.4）：整套 e2e 之后扫描自己栈的数据目录和日志：`data/papers/*/in/` 没有残留，数据目录里没有姓名样本（样卷卷头的姓名、考号），tutor 与 ingest 日志里没有汉字、没有文件名、没有搜索词。页面图里的姓名涂白由 `test_redact.py`（OCR 复认）负责，这里没有重做。

### 16.2 与设计、契约的偏离（来自各交接文档，合并）

1. **契约**：E0 之后联调又加了 `CropResult.fig_hash`、`ProbeQuestion`、`ProbeResult` 和根 `probe-result`（都是新增，没有改旧字段）。
2. **E**：片段边上的单个汉字从短语里去掉；短语之间隔着标点时在词表里插分隔词（`qq<码>` / `qqgap`），所以短语不跨句读；`limit` > 100 现在是 422；重建索引在 tutor 进程里占着库的线程锁（5 万题约 9 秒）。
3. **F**：考点树叶子数数学 98、物理 76、化学 49、生物 46（设计约 150 / 60–80），文件是章 → 叶两层；规整用 `tags.fold`，不是检索的 `normalize`；题型推断是设计之外的补充；dHash 加了 2 个灰度级的死区（扫描页白底会因噪声翻位）；模型打标没做；没做 `reindex --status`。
4. **G**：批上限只取消该批其余的排队行、不整队暂停；**批量任务照配 1 / 1.25 / 1.5 倍速**（设计是不配、首次打开补）——流式备课里未烘焙的节只在内存里，落盘的只有烘焙后的课，补不出倍速包；接口留好了（`PrepQueue(batch_speeds=…)`），联调没有动；失败尝试不记账，`ModelPrice.tts_chars` 暂未用于配音花费，任务模型和识图模型的 token 都按写课模型的单价折算（元数偏小或略偏）。
5. **H**：没做「加标签」批量按钮；队列条一直在；`aria-selected` 仍表示「在课堂面板里打开」；导入卡放在聊天首页欢迎页，不在会话线程里。联调后三次调用的打开和「导入再删卷」的探针两条偏离已经消除（见上）。
6. **联调新增**：`/open` 不受整队暂停约束（G 原先的选择，e2e 证明它会把样例题也挡住）；选择卡点一道题得到的是聊天题（会话标题是自动的，不再是「卷名 · 第 n 题」，因为这时没有卷）。

### 16.3 还没做 / 已知差距

- 真实卷子上的数字都没有：考点打标 98.6% 是自己写的题；切题、同题 / 相似题只在合成样卷上量过。
- 已入库的旧题没有 `fig_hash`（v0.9a 导入的）：有图的两题只比「是否有图」，重新导入或 `reindex` 带图后才分得开。`reindex` 目前不会补算 `fig_hash`（需要页面图，tutor 环境没有 PIL）。
- 没有模型连接时，聊天里一道要模型的题会让整队停在 `model_not_configured`；批量任务要等用户在队列条上「继续」，而继续后那一行会再失败再暂停，直到配好模型或把它取消。
- 批量备课仍按任务配倍速（G 偏离 1，上面第 4 条）；失败尝试和配音字数不进花费。
- 探针选出的某一道题和「都要」产生的卷之间没有关联：先点一道再「都要」，同一道题会备两次（题材料相同则共用课缓存，花费 0，但会多一个会话）。
- e2e：`v04-flow`、`v05-general` 验收 10 与模拟场景不合；有声音的两条（`demo` 的 p01、`v07-voice`）要有声的课才过。`v0.9c` 的校对、模型辅助切题、卷面答案对照都没开始。
- `test_search.py::test_fifty_thousand_questions` 限 p95 50 ms 是挂钟断言，机器很忙时会红。

---

## 17 v0.9c 落地状态（2026-12-16 联调）

**提交**（都在 main）：`6e0b5c8` WP9-I0 契约 v0.9c；`cdaf822` WP9-J 模型辅助切题与打标；`3294c2f` WP9-K 答案对照、`export-truth`、规模脚本、文档，`8c4d4dd` 交接补记；`eb15f4c` WP9-I 校对；联调 V09-FIX1（交接 [`docs/handoff/V09-FIX1.md`](handoff/V09-FIX1.md)）；缺口 V09-FIX2（[`docs/handoff/V09-FIX2.md`](handoff/V09-FIX2.md)：模型辅助崩溃后补跑、模型打标入口、计时测试）。各包的实测与偏离见 `docs/handoff/V09-I0.md`、`V09-I.md`、`V09-J.md`、`V09-K.md`，v0.9 整体的记录在 `V09.md`。

联调改了四处：

| 问题 | 改法 |
|---|---|
| WP9-K 不能改 `store.py`，`answers.attach` 在运行时包了 `LibraryStore._summary` 和 `LibraryEvents.publish` 来补 `answer_check` | 摘要、`link`、`question_state` 直接读 `questions.answer_check`，`PrepWatcher.apply` 的事件带上它，队列在比对改了这一行时把新值放进随后的事件；`attach` 删掉。行为不变（原有用例原样过，新用例覆盖每个构造点） |
| 课包里没有课纲指定的答案槽位，「一致」= 等于 `kernel.json` 里任何一个数值事实，中间量（p01 的 `cos φ`）也算一致 | 课的最终答案取**结论行**（讲稿 `jot conclusion`，`lesson.json` 里 `role = conclusion` 的板书行；精确档引用的就是答案槽位），加上与之相等的内核事实的其他写法。只等于中间量 → `unknown`；没有结论行的课不判一致；`differ` 仍要卷面的值在课里哪儿都没有。不改备课产物和 `lesson_key` |
| 网页不显示答案对照 | 题目行（卷视图、搜索结果）与详情抽屉：一致是淡色 ✓，不一致写「与卷面答案不一致」，比不了 / 没比过不显示；`question` 事件按快照覆盖；课堂面板里没有 |
| WP9-K 按设计写的 I / J 文档有出入 | 自动模型辅助只认 `vision`、一页一个请求（页面图 ≤ 4 MB + 行表，答案区的行不发）、每个导入批 30 页、花费进每日上限；`split.json` 只是第一次规则切分；修订保留 20 个外加当前和它的 base；键位、模拟场景、e2e 命令补全 |

### 17.1 验收（§10.3）

本机 Apple M1 Max。

| # | 内容 | 结果 | 实测 |
|---|---|---|---|
| 1 | `test_edit.py` / `test_review.py` | 通过 | ingest `test_edit.py` 26 条（六种操作各与手工期望方案逐字段相同、`confirm`、连续操作、带序号的拒绝、新键不重用）；`test_review.py` 7 条经真 app（409、422 带序号、只重裁两道、改号不重裁、合并解除关联且删行、撤销两次回到导入时的材料 id、`nothing_to_undo`、撤销后新号 `MAX+1`、剪枝保留当前与 base、粘贴卷、日志无题目文字） |
| 2 | `test_assist.py` | 通过 | 26 个用例；`s13-messy` 题边界 F1 规则 0.857 → `paper_split` **1.000**（两种来源各一遍）；`paper_split_bad` 被拒（`unknown_line`），不写修订，页仍「待校对」并记 `assist_rejected`；35 页全低置信的卷自动只发 30 个请求、同批再触发 0 个；没有 `vision` 模型 0 个请求、按钮灰 |
| 3 | `test_answers.py` | 通过 | 58 个用例（WP9-K 44 个 + 联调 14 个）：验收的四条（「12/5」对 `\frac{12}{5}`、「(1,2)」对「1<x<2」一致，数值不同不一致，解析不了比不了）；真金样 p01 / p02 / p03 / p05 的结论行：`120°` 一致、`-1/2`（中间量）比不了、`90°` 不一致；经真 app 断言课、会话、课目录不带这一列，改这一列前后逐字节不变 |
| 4 | e2e `library-review.spec.ts` | 通过 | 联调的栈上 `--repeat-each 3`：3 / 3（每次约 1.1 s），整套里也过（WP9-I 在它自己的栈上也连过 3 次）：待校对 → 键盘 `←` `J`×4 `M` 合并跨页题 → 点「提示」行 `A`、`⌘Z`、再 `A` → 保存 → 题数 7 → 6、两道题的材料 id 变了、徽标「待校对」消失 |
| 5 | 规模（`library_scale.py`） | 通过 | 5 万题、2000 份卷：卷列表首屏 3.8 ms（≤ 100），搜索 p95 10.7 ms（≤ 50），全量 `reindex` 54.0 s（≤ 180），库 141.0 MB（≤ 200）（WP9-K 实测，联调没有改到这些路径） |

共同验收（§10.4）：`pnpm test` 退出码 0：名表 0 命中（1202 个文件），契约新鲜，精确档 p01–p06 两项（`--mask-timing` 与逐字节）和 p08–p11 金样新鲜度通过；主环境 pytest **7763 过、4 跳过**，ingest 202 过；tsc 通过；vitest 板书运行时 619、网页 834 过（本包加 3 条）。题库与学习者两组 pytest 单独跑 878 过、2 跳过；`test_answers.py` 58 过。`prep/prompts/__init__.py` 的哈希仍是 `714c68c6afc39cb7`；没有调用任何付费模型。隐私扫描见 §17.2；日志里只有题 id 和异常类名。

### 17.2 端到端（整套）

ingest 8362、tutor 8360、网页 5773、协议模拟服务 8371（`--scenario cube,series,live_draw`；`library-review` 自己现做样卷、不调模型，不需要 v0.9 的切题场景），临时数据目录在会话草稿目录，`LT_TTS=silent`，开始时没有配模型；先静音 `tutor-prep` p01–p06、p03-poll、p10、p11，再 `scenarios_v11 prep`。没碰 5273 / 7860 / 7862 和 `data/`，只停了自己起的进程（按 PID）。

整套 **95 过、4 失败、13 没跑**：失败的是 `demo` p01 有声、`v07-voice` 回声门（要有声的课）、`v04-flow`（模拟服务请求次数）、`v05-general` 验收 10，与 v0.9b（§16.1）、v1.1 的基线相同；没跑的是 `demo` 串行组。基线 94 过，多出的是 `library-review`。没有新的失败。跑完扫描这套栈：`data/papers/*/in/` 没有残留，tutor、ingest 日志里没有汉字（没有题目、答案、搜索词、文件名）。

### 17.3 与设计、契约的偏离（来自各交接文档，合并）

1. **I0**：操作另加 `confirm`；撤销路由 `POST …/split/undo` 回到 `base_rev`，新号 `MAX(rev)+1`；`answer_check` 也在 `QuestionSummary` 上；`split_edits` 另建表、不改 `split_revisions` 的列。
2. **I**：每个操作立即成为一个修订，「保存」只确认看过的页；剪枝另留当前修订的 base；多了 `GET …/pages/{n}/lines`、`GET …/split/assist`、`POST …/split/edit` 三条路由；ingest 应用操作不写 `split.json`；拖框搬来的答案行仍是答案行；一道题被改得没有题目行时整批 422；解除关联时同时清会话、取消排队。
3. **J**：只认 `vision`（没有时不退到 `task` / 写课模型，免得悄悄花主模型的钱）；「题号递增」改成「题按阅读顺序」；图片不缩放（≤ 4 MB 原样发）；一页一个请求，跨页靠 `continues`；`assist_rejected` 写在当前修订的 `plan_json` 上；打标对任何已生效标签都跳过、整条回答有一处错就丢。
4. **K**：`export-truth` 带题目文字（按 `fixtures/papers/README.md` 的格式），只写到忽略全部内容的 `fixtures/papers/real/`。
5. **联调**：§5.3 的「课的最终答案（`scheme.answer`、答案槽位）」改成课的结论行（课包里没有那个槽位）；答案对照的标记也放在详情抽屉里；`POST …/link` 的响应现在也带 `answer_check`（快照）。

### 17.4 还没做 / 已知差距

- ~~模型辅助的自动一遍崩溃后不补跑~~（V09-FIX2 已补，[`docs/handoff/V09-FIX2.md`](handoff/V09-FIX2.md)）：每份卷一个标记 `meta('assist_auto:<卷 id>')`（`started` → 结果）；导入恢复时在裁题前补跑（死在规则切分与这一遍之间也算），已导入完的卷在运行器空闲时补跑一次并按校对的办法重裁；只跑一次，守每批 30 页、每日上限和记账。仍不补的：本修复之前崩溃过的卷（没有标记）、导入时没配 `vision` 的旧卷（刻意不在后台花钱），这些只能在校对页手动跑。
- ~~`run_tag` 没有入口~~（V09-FIX2）：开关 `meta('model_tag') = auto`（缺省关，Q5），开着时导入存完题后给没有任何标签的题自动打（每批 200 题、每日上限）；`GET` / `PATCH` / `POST /api/library/tag`（请求体不在契约里）。仍缺：网页按钮和开关、打标崩溃后不补打；`assist_pages:` / `tag_questions:` / `assist_auto:` 这些 `meta` 键不清理。
- ~~`pnpm test` 在忙的机器上有四个文件的计时断言不稳~~（V09-FIX2）：`test_flat` 冷解、`test_vet_run`、`test_vet_units` 改按 CPU 时间或结构性检查，`test_consolidate` 改成等到模型被调用；原来的墙钟上限在 `LT_PERF=1`（`scripts/test-perf.sh`）下。
- 模型辅助切题只对着脚本化的模拟模型测过，真实视觉模型的效果没有量；`tag@v1` 同样。
- 答案对照：认不出结论行以外的最终答案（课没写 `jot conclusion` 就永远不判一致）；结论行可能是某一问的中间结论；选择题字母、证明题、夹在文字里的式子比不了；旧库里已比过的行不按新规则重比，没有「全部重比」的命令。
- 校对：「缺号」不说缺的是哪个号；行很多的页上行按钮不进 Tab 顺序；两个页面同时校对同一份卷时后存的收到 409 重读，没有实时同步；撤销后被删掉的题的标签、手设难度不回来。
- 真实卷子：切题、考点、同题 / 相似题、答案对照都只在合成数据上量过；`export-truth` 还没导出过真实卷。
- v0.9b 的缺口仍在（§16.3）。
