# WP4 交接：材料入库（`services/ingest`）

2026-12-07。独立 uv 项目，环境 `~/.venvs/live-tutor-ingest`，没有新增依赖，没有动任何清单或锁文件。

## 1 命令

```bash
scripts/py-ingest pytest services/ingest -q                      # 41 passed，约 5 秒
scripts/py-ingest uvicorn ingest.app:app --host 127.0.0.1 --port 7862    # pnpm dev 已包含
scripts/py-ingest python -m ingest fixtures/golden/d1.png        # 调试：打印给模型的文字摘要
```

## 2 HTTP 接口（7862）

| 接口 | 请求 | 返回 |
|---|---|---|
| `POST /materials` | multipart：`file`（图片或 PDF，≤ 40 MB）；可选表单字段 `material_id` | `MaterialCreated {material_id}`。坏文件 400，超限 413 |
| `GET /materials/{id}?alias=D1` | `alias` 只影响 `summary` 里的前缀，默认 `D1` | `MaterialDetail {material, index, summary}`，即 `contracts.rest` 里的模型，tutor 可以原样转发 |
| `GET /materials/{id}/pages/{n}.png` | | 页面 PNG。`Page.img` 就是 `pages/<n>.png`，相对于 `/materials/{id}/` |
| `POST /materials/{id}/resolve` | JSON `{line, quote}`；`line` 写 `q1.L2` 或 `D1.q1.L2` 都行；`quote` 省略或为空表示整行 | `{mat, page, quads, src, coarse}`，字段与 `mat.mark` 同名。行不存在 404 |
| `GET /health` | | `{status:"ok", service:"ingest"}` |

- 不传 `material_id` 时，id 是 `"m" + sha256 前 12 位`，同一个文件重复上传直接返回，不再 OCR。
- 传 `material_id`（`[A-Za-z0-9][A-Za-z0-9_-]{0,63}`）可以指定 id，例如把 `fixtures/golden/d1.png` 登记成 `d1`。同 id 不同内容会覆盖。
- 落盘位置：`$LT_DATA_DIR/materials/<id>/{index.json, meta.json, source, pages/<n>.png}`；`LT_DATA_DIR` 是相对路径时从仓库根算起，默认 `data`。先写临时目录再改名。
- 上传是串行的（一把锁）。OCR 模型在服务启动时后台加载。

## 3 索引的规则

- **页面**：图片先按 EXIF 转正；长边超过 2400 像素的缩到 2400。PDF 用 pypdfium2 按 200 dpi 栅格化（同样封顶 2400），最多 20 页。`Page.w/h` 是落盘 PNG 的像素尺寸，所有四边形按它归一化。
- **行**：一条 RapidOCR 检测框就是一行，文字去掉空白，`chars` 是 RapidOCR 的逐字框（`return_single_char_box`）。同一视觉行上的多个检测框（比如选择题的 A、B、C、D 四个选项）各算一行，按从左到右排。
- **题块**：行首匹配 `17.`、`3、`、`1．`、`例2`、`第5题` 开新题，编号按出现顺序（`q1`、`q2`…），**不是**印刷题号。`(1)`、`（2）` 是小问，不拆块。`2.5米`、`3、4、5` 不算题号。整份材料没有题号时，每页是一个题块。有题号的页面上，第一个题号之前的行（卷头、上一页的续行）是 `kind:"text"` 的块，id 为 `t1`、`t2`…。
- **题图**：把 OCR 行涂掉以后，剩下的墨迹里宽和高都 ≥ 2.5 倍行高的连通区域就是题图（虚线靠一格膨胀连起来）。落在题图附近一个行高以内、最多三个非汉字字符或以「图」开头的 OCR 行（顶点字母、「图1」）并入题图，不出现在文字里。题图归给与它在竖直方向重叠最多的题块，id 为 `q1.fig1`。题块的 `quad` 包住它的行和题图。
- 多页时题号跨页连续（PDF 两页各一题得到 `q1`（第 0 页）、`q2`（第 1 页））。
- 对 `d1.png`、`d2.png` 实跑，行号、文字、行框、逐字框与 `fixtures/golden/d{1,2}.index.json` 一致（测试里断言误差 < 0.005）。题图框比样例略小：样例是画布矩形，这里是墨迹加标注的外接框（IoU > 0.6）。

## 4 resolve 的规则

`ingest.resolve.resolve(index, line_id, quote) -> Resolved(mat, page, quads, src, coarse)`

- 行文字和引文都逐字做 NFKC 并去空白后精确查找，取第一次出现。大小写不折叠，不做任何模糊匹配。
- 命中：`quads` 是一个四边形，沿该行自身的方向（照片有倾斜）包住命中的逐字框；`src = "q1.L1[22:30]"`，下标是 `AnchorLine.text` 的码点下标；`coarse = false`。
- 没命中：`quads = [整行的 quad]`，`src = "q1.L1"`，`coarse = true`，由客户端画成侧边条。
- 引文为空：整行，`coarse = false`。
- `ingest.resolve.crop(page_img, quad, pad)` 把四边形摆正裁出来；`ingest.ocr.ocr_line(img)` 只做识别不做检测。

**WP2 注意**：boardscript 在主环境里，import 不到 `ingest`。编译器要么自己按上面的规则在 `AnchorIndex` 上解析引文（约 40 行，`resolve.py` 可以照着写，不依赖 OCR），要么调 `POST /materials/{id}/resolve`。两边的 `src` 和 `coarse` 语义要一致。

## 5 实测

- `d1.png`、`d2.png` 每页 0.4–0.6 秒；一页 1654×2339、19 行、两张题图的整卷页 1.7 秒（本机 CPU，模型已加载；加载模型另需约 0.7 秒）。验收线是 8 秒。
- 裁图回读：14 条引文（d1 七条、d2 七条）裁出后重新识别，全部得到原文。裁图时四周留 4 像素。

## 6 已知缺口

- RapidOCR 的逐字框有几个像素的横向误差，贴着框裁（留边为 0）时偶尔会切掉末字的边（`C` 读成 `O`）。客户端画圈、画框请向外留一点。没有做按墨迹吸附的精修。
- 行末的 `；：，` 可能被识别成半角（样例里就是）；`AnchorLine.text` 保留 OCR 原样，匹配靠 NFKC。小写 `l` 可能被读成 `1`。
- 不支持纯文字材料（`Material.kind = "text"`）：ingest 只收文件。
- 只处理单栏版面；不识别公式结构（分式、根号会被读成一行字符或漏掉）；不读题图内容。
- 拍到桌面、纸边阴影时，阴影可能被当成一块题图；环绕整页的边框会被忽略。
- 题块不跨页：续到下一页的内容是下一页的 `text` 块（那一页有题号时）或新的题块（那一页没有题号时）。
