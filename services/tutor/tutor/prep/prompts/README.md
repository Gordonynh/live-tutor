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

文件格式：开头一段 YAML 风格的头（`name`、`version`、`role`、`inputs`），然后是中文正文；正文里的
`{{占位}}` 由代码填，占位名写在头里的 `inputs`。系统提示的固定结构（MVP-ARCH §6）：角色 → 输出格式（只许输出脚本）
→ 速查表 → 硬规则 → 例子。例子从 `fixtures/scripts/*.bs` 里取同一种图的那一节课。
