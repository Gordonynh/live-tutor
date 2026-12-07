# WP6 交接：ModelPort、备课流水线、问答分支、REST（`services/tutor/tutor/{modelport,prep,live,api}`、`app.py`、`config/`）

> **2026-12-07 补记**：v0.2 评审之后问答匹配器在 §6 的规则后面加了两步，并且会折叠数字、函数值和化学式（缺陷 1 到 3），本文相应的说法已经过时，以 [FIX2](FIX2.md) §3 为准。

2026-12-07。按 MVP-ARCH §6 + §9.1 / §9.2 实现。没有新增依赖，没有动清单和锁文件。

## 1 命令

```bash
scripts/py pytest services/tutor/tests/prep -q            # 59 passed，约 2 秒，不联网
scripts/py tutor-prep fixtures/problems/p01_pyramid_dihedral.md   # → data/lessons/p01/，约 23 秒（edge-tts）；再跑一次走缓存约 2 秒
scripts/py tutor-prep p02 [--tts silent] [--id demo] [--material <id>] [--data <dir>]
scripts/py uvicorn tutor.app:app --port 7860              # pnpm dev 已包含
```

`tutor-prep` 的参数是题目文件或样例 id；退出码 0 = ready，1 = failed（stderr 第一行是 `reason   model_not_configured`），2 = 用法错误。
`data/lessons/p01`、`p02` 已经用 edge-tts 生成好（24 / 25 句全部有声），`/?lesson=p01` 直接可用；`data/` 不入库，换机器要重跑上面两条。

## 2 课程包与状态

`data/lessons/<id>/{lesson.json, script.bs, kernel.json, audio/<utt id>.mp3}`；失败的课只有 `state.json`（一个 `LessonState`）。先写 `<id>.tmp` 再改名；重跑失败不会破坏已有的好包。

- `lesson.json` 的 `id` 一律等于包目录名（REST 生成的是 `l` + 请求内容 sha256 的前 10 位十六进制，同一份上传总是同一个目录，见 WP8-prep §2；CLI 默认取样例 id）。
- `Utt.audio = "audio/<utt id>.mp3"`（含 `qa.q1.u1`、`qa._fallback.u1`、`qa._filler.u1`），无声的句子是 `null`。
- `kernel.json`：`{图名: KernelResult}`，调试和 CLI 报告用，客户端不读。
- 状态：`ocr → model → script → tts → ready | failed`。`reason` 取值：`model_not_configured`（没有匹配的预制脚本）、`script_error`（修两次仍编译不过，`message` 是带行号的诊断）、`model_error`、`material_not_found`、`ingest_unavailable`、`internal_error`。修复时状态会回到 `model` 再到 `script`。
- 配音失败不会让课程失败。2026-12-07 起（评审缺陷 8，细则见 WP8-prep §1）：失败的句子补配两轮，仍有缺的就**整节课改为无声**（全部 `audio: null`、`timing:"interp"`），`lesson.warnings` 里有一条「配音不完整（原因）…整节课改为无声」；不再有半有声的课程包。

## 3 REST（7860）——给 WP3

| 接口 | 说明 |
|---|---|
| `POST /api/materials`（multipart `file`） | 转给 ingest，返回 `{material_id}`；ingest 没起是 502，`detail = {reason:"ingest_unavailable", message}` |
| `GET /api/materials/{id}` | `MaterialDetail`。先问 ingest，问不到再找 `fixtures/golden/<id>.index.json`（`d1`、`d2` 离线可用） |
| `GET /api/materials/{id}/{Page.img}` | 页面图。**客户端一律用 `/api/materials/${material.id}/${page.img}`**（ingest 的是 `pages/0.png`，样例材料的是 `d1.png`） |
| `POST /api/lessons` `{material_id?, text?}` | 立即返回 `{lesson_id}`，后台备课；两个都没有是 422 |
| `GET /api/lessons/{id}` | `LessonState`；进程重启后从磁盘读（`tutor-prep` 重跑后也会读到新包）；不存在 404 |
| `GET /api/lessons/{id}/events` | SSE，**不带事件名**（用 `es.onmessage`），每条 `data` 是一个 `LessonState`；先发当前状态，到 `ready` / `failed` 后服务端关流（客户端要 `es.close()`，否则会自动重连再收一次终态） |
| `GET /api/lessons/{id}/audio/{utt}.mp3` | 即 `/api/lessons/{id}/` + `Utt.audio` |
| `GET /api/lessons` | 已知课程 id 列表（额外加的） |
| `WS /ws/session` | WP5 的路由，brain 是 `QaBrain`；`ready.model = "replay"` |

- 只给 `text` 时：文字与某个样例材料的识别文本相似度 ≥ 0.8 就直接用那份样例材料（所以输入 p01 的题面，左侧会显示 `d1.png` 并照常标注）；否则生成一份 `kind:"text"` 的材料（`pages: []`，锚点坐标是虚拟版面：第 i 行占第 i 个横条，字符等宽），`mat.mark` 的四边形只有在客户端自己按同样版面排字时才有意义。
- 没做：`POST /api/offer`（§9.3 已取消）；`GET /api/sessions/{sid}/audio/…`（临场句就是课程包里的问答分支，`live.utt.utt.audio` 仍相对于课程根地址）。

## 4 ModelPort（`tutor.modelport`）

`ModelRequest`、`Msg`、`ModelPort`（`name`、`complete`、`stream`）照 §6。`ModelNotConfigured` 是「没有模型能答」的统一异常。

- `ReplayModel(scripts_dir, problems_dir, threshold=0.8)`：从请求的用户消息里取 `<problem id="p01">…</problem>`；先按 id，再按规范化文本（NFKC、小写、只留字母数字和数学符号；样例去掉 `#` 标题行和「答案」行）与样例的 `difflib` 相似度 ≥ 0.8 匹配，返回 `fixtures/scripts/<id>.bs`。匹配不到、或匹配到但没有脚本（p03–p05）、或 `role="live"` → `ModelNotConfigured`。
- `FakeModel(responses)`：按次序返回（最后一个重复；元素是异常就抛出），或传一个函数；`.calls` 记录请求。
- `load_model(root)` 读 `config/models.toml` 的 `[default]`；`adapter` 不是 `replay` 就抛 `ModelNotConfigured`。接真模型：实现 `ModelPort`，在 `modelport/registry.py` 里加一个分支。

与 §6 的差别：备课只发**一次** `role="script"` 请求，要整份脚本（fig 块 + stanza + qa），而不是「建模」「讲稿」两次；编译不过时把诊断用 `role="repair"` 发回去，最多两次，第三次编译用 `strict_checks=False`（`check` 不一致降为警告）。提示词只有一句占位的系统提示（`prep/pipeline.py: SYSTEM`），没有 `prompts/*.md`，也没有按哈希缓存模型输出——接真模型时再补。TTS 结果有缓存：`data/cache/tts/<sha256(引擎名+文本)>.{json,bin}`。

## 5 流水线（`tutor.prep`）

```python
from tutor.prep.pipeline import PrepDeps, prepare
state = await prepare(lesson_id, deps, text=…, material_id=…, hint=…, on_state=callback)   # 不抛异常，返回 LessonState
```

`PrepDeps(model, toolchain, tts, materials, lessons_dir)`。`toolchain` 是对 `boardscript.compile_detailed` / `bake` 和 `kernel.Kernel()` 的薄封装（`prep/toolchain.py`），编译在线程里跑。配音并发 4；`result.audio` 为空就当无声。规则 2 的「题目原文」：有 `text` 用 `text`，否则用材料的识别文本。

## 6 问答匹配（`tutor.live`）

`match_qa(lesson, text) -> QaMatch(qa, score, hit)`；`QaBrain(lesson)` 满足 `tutor.voice.Brain`（`name`、`lesson`、`match`、`answer`）。

2026-12-07 按评审缺陷 1 重写（原来的字符二元组 Jaccard 会把 `BD` 和 `BE`、`AM⊥BB1` 和 `AM⊥BC` 当成一回事）。仍然是确定性的，不用模型。`apps/web/src/qaMatch.ts` 是逐行对应的 TS 实现；两边都要对上 `fixtures/qa_vectors.json` 里每个问题的分支和分数（p01 172 条、p02 153 条，其中各有约三十条落到 `_fallback`：一部分是必须落空的闲聊和没点名的问题，一部分是如实记下的、目前没有分支能答的问法）。

**读一句话**（问题和触发短语同样处理）：NFKC、转大写；把「第一问 / 第(2)问 / 第二小题」换成 `#1`、`#2`；符号和几种说法折叠成同一个写法（`⊥` → 垂直、`垂直于` → 垂直、`为啥` → 为什么、`是多少 / 多长` → 多少、`sin` → 正弦 …）；去掉口头语（老师、请问、的、吗 …）和各种「没听懂」。然后分成两部分：

- **名字**：连着的点名串（`BD`、`A1M`、`B-PC-D`、`b pc d`）各算一个名字，取其点的集合排序后拼起来，所以 `BD` = `DB`、`PAC` = `APC`；`#1`、`#2` 也是名字。
- **二元组**：名字之间每一段剩余文字（只留汉字和数字）里的字符二元组；单独一个字的段不算。

**一对（问题，触发短语）的得分**，J 是两边二元组集合的 Jaccard（两边都没有二元组但都有名字时算 1）：

| 情况 | 得分 |
|---|---|
| 两边都没有名字 | 触发短语的二元组全在问题里（关键词，如 `平面角`）→ `0.6 + 0.4·触发大小/问题大小`（大小 = 名字数 + 二元组数）；否则 J |
| 只有问题有名字 | 同上的关键词规则；否则 `0.8·J` |
| 只有触发短语有名字 | `0.45·J`（没点名的问题够不着专讲某条线的分支） |
| 两边都有名字 | `0.4·共有/(共有 + 3·问题多出的 + 触发多出的) + 0.6·J`；名字完全相同且触发短语的二元组全在问题里时，取它和关键词规则的较大者；两边各有对方没有的名字时再乘 0.3 |

每个分支取触发短语里的最高分，分支之间取最高（并列取靠前的）。≥ 0.57 命中，否则 `_fallback`；`_` 开头的分支和没有讲稿的分支不参与匹配。`ruling.qa` 是实际播放的分支 id（未命中时就是 `"_fallback"`）。

**写触发短语的办法**：一条分支讲的是哪条线、哪个角，就在触发短语里写出来（`为什么AM垂直于BB1`）；换一种问法就再写一条；概念类的问题用不带名字的关键词（`三线合一`、`射影`）；「第一问没听懂」这类写成 `第一问怎么做 | 第一问思路 | 第一问再讲一遍 | 第一问`。改完重跑 `fixtures/tools/build_golden.py` 和 `fixtures/tools/build_qa_vectors.py`，再把新问法加进 `qa_vectors.json`。

**已知的局限**：只看字面。名字相同、问法只差在语义上的分不开（`BED的面积是多少` 会被 `角BED等于多少` 接走）；没点名的问题（`为什么垂直`、`没听懂`）一律落到 `_fallback`；语音识别把字母认错时名字对不上，也落到 `_fallback`。

## 7 已知缺口与给别人的话

- 触发短语已按 §6 的办法补过（评审缺陷 1）；没覆盖到的问法落到 `_fallback`，补法见 §6 末尾。
- 预制脚本按行号引用锚点（`D1.q1.L4`），所以上传的照片只有在 OCR 分行与样例一致时才能编译通过；分行不同会得到 `script_error`（诊断里有「锚点 … 不存在」）。实测 `d1.png`、`d2.png` 经真实 ingest 上传 → 备课 → `ready`，四条引文都精确命中。
- 一课只支持一份材料（别名固定 `D1`）。
- `GET /api/lessons` 会列出本进程里失败的课。
- 备课任务在 tutor 进程内跑；2026-12-07 起进程重启后会按 `job.json` 续跑（WP8-prep §2）。
- `services/tutor/tests/test_scaffold.py`（WP0 的占位）仍然通过，可以删。
