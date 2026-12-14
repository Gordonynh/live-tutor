# 合成样卷（v0.9 整卷导入）

V09-ARCH §10.5 的样卷：本机生成的带文字层 PDF、扫描版（图像 PDF + 照片组）和每份卷的标准答案。**只有 `specs/*.json` 和两个脚本入库**，生成物在 `fixtures/papers/.gen/`（目录里自带一个内容为 `*` 的 `.gitignore`，不用改根目录的 `.gitignore`）。

```bash
scripts/py-ingest python fixtures/tools/make_papers.py              # 全部，按 spec 哈希缓存（约 9 秒，缓存命中时 < 1 秒）
scripts/py-ingest python fixtures/tools/make_papers.py s07-replay-math --force
scripts/py-ingest python fixtures/tools/make_papers.py --list       # 每份卷覆盖什么
scripts/py-ingest python fixtures/tools/make_papers.py --songti     # 另出一组系统宋体的变体（只在 macOS）
scripts/py-ingest python fixtures/tools/split_score.py <切分方案或卷目录…> --truth-dir fixtures/papers/.gen --check pdf
```

需要：本机 Google Chrome、`node`、`node_modules` 里的 `playwright-core` 与 `lxgw-wenkai-screen-web`（`pnpm install` 已装）、ingest 环境的 pypdfium2 / Pillow / numpy。缺任何一个时 `make_papers.generate` 抛 `Unavailable`，pytest 的 `papers` fixture 跳过并说明原因。不下载任何东西。

## 生成物

```
.gen/<name>/
  <name>.pdf                带文字层（Chrome 打印），字体霞鹜文楷屏幕版（OFL-1.1，嵌入 PDF）
  <name>.truth.json         标准答案（variant = pdf）
  <name>-scan.pdf           扫描版：只有图像（200 dpi、长边 ≤ 2400 px、纸色、光照不均、噪点、0.3°–1.5° 旋转）
  <name>-scan/page-<k>.jpg  同样的页做成照片组（k 从 1，文件名自然序即页序）
  <name>-scan.truth.json    扫描版的标准答案（坐标随页面旋转；扫描 PDF 与照片组共用）
  <name>.html               排版用的页面（调试用）
  stamp                     spec、生成器、字体版本、引用的 p0x 原题的哈希；不变就不重生成
```

生成时持有 `.gen/.lock`（`flock`），几个 pytest 进程同时跑会排队而不是互相覆盖；每份卷先写临时目录再改名。`LT_PAPERS_DIR` 可改输出目录。

## 测试里怎么用

`services/ingest/tests/conftest.py` 提供（都是 session 级）：

| fixture | 内容 |
|---|---|
| `papers` | `name → Paper`：`pdf`、`truth`（dict）、`scan_pdf`、`scan_truth`、`photos`（照片路径列表）、`dir`、`acceptance` |
| `acceptance_papers` | 计入验收的 12 份（去掉 `s13-messy`） |
| `split_score` | 评分模块：`score(plan, truth, layouts=None)`、`aggregate(results)`、`check(summary, "pdf" \| "scan")`、`score_layout(layout, truth_page)`、`norm(text)` |
| `make_papers` | 生成器模块（`generate`、`build`、`atoms`…） |

```python
def test_split_quality(papers, acceptance_papers, split_score):
    results = [split_score.score(my_split(p.pdf), p.truth, my_layouts(p.pdf)) for p in acceptance_papers.values()]
    assert split_score.check(split_score.aggregate(results), "pdf") == []
```

## spec 格式（`specs/<name>.json`，`name` 必须等于文件名）

| 字段 | 含义 |
|---|---|
| `acceptance` | 缺省 true；false 的卷不计入 §10.1 的阈值 |
| `covers` | 这份卷覆盖的情形（`--list` 显示） |
| `subject` | 契约的 `Subject` |
| `page` | `size`（A4 / A3 / B5）、`landscape`、`columns`（1–3）、`font`（px）、`lead`（行距倍数）、`margin` [上,右,下,左] px、`gap` 栏间距 |
| `title`、`title2`、`subtitle` | 卷名（两行）与副标题，通栏居中 |
| `student` | 姓名栏那一行；`student_align` 缺省居中。写进 PDF，但不进标准答案的 `lines`，单列在 `pages[0].redact` |
| `notice` | 注意事项行（通栏） |
| `running` | `header`、`footer` 每页重复，`{n}` 页号、`{N}` 总页数 |
| `style` | `qnum`（缺省 `{n}．`）、`opt`（缺省 `{L}．`）、`score`（缺省 `（{s}分）`） |
| `numbering` | `continuous`（缺省）或 `restart`（每道大题从 1 起） |
| `answers` | `key` 卷末「参考答案」、`inline` 题后【答案】【解析】、`both`、`none` |
| `key` | `title`、`newpage`、`span`（通栏标题）、`align`、`by_section`（答案按大题分组，组前写「一、选择题」） |
| `sections[]` | `title`（缺省则没有大题标题）、`qtype`、`score_each`、`span`（通栏标题）、`break`、`questions[]` |

题（`questions[]`）：`stem`（`\n` 强制换段）、`options`、`parts`（不带「(1)」时自动加）、`score`（印出「（12分）」）、`answer`（`\n` 分段）、`analysis`（【解析】）、`figure`（`kind`：triangle / pyramid / prism / plot / table / incline / circuit / bars / pedigree；`w`、`h`；`span` 跨栏；`at`：`stem` 题干后（缺省）或 `end`；`fn`、`rows`、`values`、`angle`）、`space`（题后留白 px）、`break`（`page` / `column`）、`n`（印出的号，覆盖自动编号）、`qtype`、`fixture`（`p01`…`p06`：题干和小问逐字取自 `fixtures/problems/<id>_*.md`，与样例重放读的是同一段文字）。

**行内写法就是契约里文字层还原后的写法**：`x^2`、`a_n`、`a_{n+1}`、`SO_4^{2-}`、`^{15}N`。`^`、`_` 只作标记（填空的横线用全角「＿」），不支持嵌套。排版时不会在两个 ASCII 字母数字之间断行，所以 p01–p06 的文字跨行后 `problem_key` 不变。

## 标准答案格式（`lt-paper-truth@1`）

```jsonc
{
  "format": "lt-paper-truth@1", "name": "s02-double-cross", "variant": "pdf",   // pdf | scan | songti
  "acceptance": true, "covers": ["…"], "text_layer": true,
  "scan": null,                       // 扫描版：{"angles": [每页旋转度数，逆时针为正], "dpi": […], "long_edge": 2400}
  "files": {"pdf": "s02-double-cross.pdf"},          // 扫描版另有 "photos": ["s02-double-cross-scan/page-1.jpg", …]
  "paper": {"title": "…", "subject": "math", "pages": 2, "size": "A4", "landscape": false, "columns": 2},
  "names": ["张小明"],                 // 必须在导入后消失的名字
  "pages": [{
    "n": 0, "w": 793.7, "h": 1122.5,  // pdf 版是 CSS px，扫描版是图像像素；坐标一律是页面比例 0..1
    "columns": [[x0, y0, x1, y1], …],
    "lines": [{"id": "p0.L8", "text": "1．已知集合A={x|x^2-3x+2<0}，B={x|0<x<2}，则",
               "rect": [x0, y0, x1, y1], "quad": […8 个数，只有扫描版…], "column": 0,
               "kind": "qstart", "role": "stem", "owner": "q1", "band": 4}],
    "figures": [{"id": "p0.fig1", "rect": […墨迹框…], "box": […图片框…], "column": 0, "owner": "q4", "kind": "triangle"}],
    "redact": [{"text": "姓名：张小明　　班级：高三(2)班　　考号：20250117", "rect": […]}]
  }],
  "plan": { /* contracts.SplitPlan：paper_id = name，author = "user"，行 id 与图 id 指上面的 lines / figures */ },
  "replay": [{"key": "q7", "label": "7", "fixture": "p01", "text": "<题目文字>"}]
}
```

- `lines` 按阅读顺序：页眉 → 各「带」自上而下（通栏行自成一带；分栏的带里先左栏再右栏）→ 页脚。页内有跨栏大图时，图上方的分栏带是平衡过的（两栏等高），阅读顺序是「上带左栏、上带右栏、大图、下带左栏…」。
- `kind` 是 §3.3 第 7 步按正则**应当**得到的类：段首行取段的类（`title`、`section`、`qstart`、`part`、`option`、`answer_inline`、`answer_head`），续行是 `text`，页眉页脚是 `noise`。答案区里以号开头的行按正则也是 `qstart`（切题时不接受）。
- `role`：`title`、`subtitle`、`notice`、`header`、`footer`、`section`、`stem`、`part`、`option`（题目行）、`answer`（题内【答案】【解析】）、`key_head`、`key`（答案区）。`owner` 是题的 key；答案区一行有几道题的答案时另有 `owners`。
- `plan.questions[].text` = 该题的 `stem` / `part` / `option` 行文字用 `\n` 连起来（不含答案行），与契约「题目文字」一致；`parts` 的 `c0`、`c1` 是它里面的区间；`regions` 按「同一页、同一栏带」分段，含题图和题内答案行（`answer_lines`）。选项行的文字是各选项用一个空格连起来。
- `plan.ignored` 只列副标题和注意事项（卷名、大题标题、页眉页脚按契约是隐含的）。`plan.pages[].confidence` 全是 1，`flags` 为空；题跨栏或跨页时题的 `flags` 是 `["cross_page"]`。
- 「实验题」「计算题」两种大题记为 `answer`（解答）。

## 评分（`split_score.py`）

预测的行与标准答案的行**按几何对应，不按 id**，所以任何读法的行号都行：给了 PageLayout（`--layouts` 或卷目录里的 `layout/<n>.json`）时，每个预测行取它中心下的标准行（**layout 模式**）；只有切分方案时，每个标准行归到包含它中心的那道题的 `region`（**region 模式**，题内答案行在 region 里是正常的，不算错）。

| 指标 | 定义 | 文字层阈值 | 扫描阈值 |
|---|---|---|---|
| `boundary_f1` | 一道预测题覆盖的标准题目行与某道标准题的题目行 Jaccard ≥ 0.9（一对一）即为对；按题算 F1。吞进卷头、大题标题、答案区的行都会拉低 Jaccard | ≥ 0.98 | ≥ 0.92 |
| `sequence_exact` | 题号序列与标准完全一致 | 全对 | — |
| `section_accuracy` / `qtype_accuracy` / `score_accuracy` | 在配上的题里；大题标签允许一方是另一方的前缀 | 全对 | — |
| `split_rate` | 小问与选项：标签相同且文字相似度 ≥ 0.8，按全部题算 F1 | ≥ 0.95 | — |
| `figure_accuracy` | 标准题图被它所属题的配对题认领 | — | ≥ 0.9 |
| `answer_accuracy` | 有卷面答案的题，方案里的答案文字相似 | 记录 | 记录 |
| `answer_leaks` | 答案行的文字出现在某题 `text` 里、题目文字里有【答案】【解析】「参考答案」等标记、或（layout 模式）题目行落在答案行上 | 0 | 0 |
| `name_leaks` | `names` 在方案、版面和额外给的文字里出现的次数 | 0 | 0 |
| `line_accuracy` | 标准题目行归到配对题的比例 | 记录 | 记录 |

另有 `score_layout(PageLayout, truth_page)`：阅读顺序是否与标准逐行一致（`order_exact`）、逆序对数、漏掉的行，给 `test_columns.py` 用。`--json` 输出每份卷的明细（含泄漏的行和不一致的题）。

**真实卷子**：WP9-K 的 `export-truth` 导出到 `fixtures/papers/real/`（不入库，需要时给那个目录加忽略规则），写同样的格式（至少 `pages[].lines` 的 `id/text/rect/role/owner` 和 `plan`），同一个脚本评分。

## 样卷一览

| 名字 | 版式 | 覆盖 |
|---|---|---|
| `s01-single-basic` | A4 单栏 3 页 | 卷头姓名栏（左对齐）、注意事项、页眉页脚、选择 / 填空 / 解答连续编号、选项一行四个、填空空位、（20分）、第 9 题跨页、参考答案另起一页 |
| `s02-double-cross` | A4 双栏 2 页 | 通栏卷名与姓名栏、三角形题图、选项四个 / 两个 / 一个一行、∅、全角括号、`x^2`、`a_n`、`a_{n+1}`、题跨栏（第 8 题）与跨页（第 15 题）、卷末答案分栏续排 |
| `s03-a3-triple` | A3 横排三栏 2 页 | 单选 + 多选（每题 6 分）+ 实验 + 计算、斜面与电路题图、题跨栏、`v_0`、`10^{-3}`、`m/s^2` |
| `s04-inline-answers` | A4 单栏 2 页 | 每题后【答案】【解析】（多行），无答案区，无姓名栏 |
| `s05-restart-numbering` | A4 双栏 2 页 | 每道大题从 1 起编号、`H_2O`、`SO_4^{2-}`、`Fe^{3+}`、答案区按大题分组 |
| `s06-span-figure` | A4 双栏 2 页 | 页中跨栏函数图、跨栏表格、通栏大题标题、「如图1」、无答案 |
| `s07-replay-math` | A4 双栏 2 页 | 第 7、8、9 题是 p01、p02、p03 原题（含四棱锥、三棱柱图）；答案区跨页 |
| `s08-replay-science` | A4 单栏 2 页 | p04、p05、p06 原题 + 两道别的题，题内【答案】，无分值 |
| `s09-single-question` | A4 单栏 1 页 | 只有一道题（p05 + 系谱图），无卷名、无大题、无姓名栏 |
| `s10-cross-page` | A4 单栏 4 页 | 长题跨页（第 2 题的图在下一页）、第 4 题跨页、每页页眉页脚、座位号、参考答案另起一页 |
| `s11-options-variety` | A4 双栏 2 页 | 长选项折行、多选、判断题（√ ×）、半角选项标号「A. 」、通栏答案标题、答案区跨页 |
| `s12-bio-key-crosspage` | A4 双栏 2 页 | 柱形图、系谱图、表格、`^{15}N`、`Ca^{2+}`、答案区从左栏底部续到右栏 |
| `s13-messy` | A4 单栏 1 页 | **不计入验收**：缺号、倒序、重号、行首「2.5 m/s」「1.8 N」、没有大题标题 |

## 已知的坑（给读文字层、切题的人）

- Chrome 打印的上标在 pdfium 的 `get_text_range` 里是单独一行（`x\r\n2`），下标直接接在后面（`an+1`）；要用 `get_charbox` 的基线还原（§3.3 第 1 步）。
- pdfium 把**行末**的 ASCII 连字符报成 U+FFFE（它的断字记号），如 `OH^-` 在行末时读成 `OH￾`。
- 题目文字带着印出的题号和分值（`7．（18分）如图，…`），所以它的 `problem_key` 与 `fixtures/problems/p01_*.md` **不相同**；去掉开头的 `^\d{1,3}[.．、](（\d+分）)?` 后才相同（`test_replay_questions_are_the_fixture_problems` 守着）。e2e 要样例重放，需要重放匹配或题库在送去备课前去掉题号。
- 选项一行几个时，每个选项是单独定位的一段，文字层里选项之间可能没有空格。
- 题图是位图（SVG 在页面里画成 PNG 再放进去），所以图里的字母不进文字层；`figures[].rect` 是墨迹框，`box` 是图片框。
