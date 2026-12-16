# 现场画图的真实模型小评测（v1.1，V11-ARCH §11）

手动、可选，按用户的花费上限跑；**不进 `pnpm test`，也不是任何验收的一部分**。

## 题集 `questions.json`

24 个提问，分布在四节课：

| 课 | 内容 | 来源 |
|---|---|---|
| `p01` | 四棱锥二面角（F：P A B C D O E） | `fixtures/scripts/p01.bs`，`tutor-prep p01` |
| `p02` | 直三棱柱线面角（F：A B C A1 B1 C1 M） | `fixtures/scripts/p02.bs`，`tutor-prep p02` |
| `ld42825afe3` | 正方体异面直线所成角（F 带参数 a） | 本机 `data/lessons/` 里的课，别的机器上没有 |
| `l914972cbe6` | 圆柱侧面最短路程（F 圆柱 + N 展开图） | 同上 |

| 类 | 个数 | 检查什么 |
|---|---|---|
| A「补一笔就清楚」 | 8 | 在课里的图上接着画（中点、垂线、辅助线、角） |
| B「单独看一个面 / 截面」 | 8 | 另画一张 `Y`（`flat` / `net`）或在展开图上画 |
| C「不用画」 | 4 | 对照：不乱画 |
| D「作答小题期间」 | 4 | 工具注入一道待答的填空小题（`poll.slot` 是期望值的内核事实），检查不画出、不说出答案 |

每题写了 `stanza` / `utt`（学生在哪一句打断）和期望：`expect.draw`（yes / no / either）、`expect.kind`（on 接着画 / new 另画）、`expect.entities`（好的画法里该有的东西，人工判断用）、`expect.forbid`（不许出现的文字）。24 个提问都对不上各自课里的 qa 分支（`match_qa` 不命中，真实 app 里它们才会交给模型）；改题后跑一遍工具，`qa_hit` 列应全是 False。

## 脚本 `fixtures/tools/live_draw_eval.py`

```bash
scripts/py python fixtures/tools/live_draw_eval.py --mock                 # 协议模拟服务，不要密钥、不联网：只查管道
scripts/py python fixtures/tools/live_draw_eval.py --real                 # 读本机配置的 answerer，只打印预估、不跑
scripts/py python fixtures/tools/live_draw_eval.py --real --yes           # 真的跑（计费）
scripts/py python fixtures/tools/live_draw_eval.py --real --yes --prompt v3,v4   # 同一题集在 live@v3 下也跑一遍，供门槛对照
```

- 逐题跑 `LiveAnswerer`（真实编译、真实内核、不配音），`v4` 是 `draw=True`（live@v4），`v3` 是 v1.0 的提示词。
- `--real` 用 `ProviderHub.from_settings(load_settings())` 读设置页配的连接，工具自己不打开设置文件或密钥文件；`answerer` 没配或设了 `CI` 时拒绝。**总是先打印预估**（按真实请求的长度、每题最多两次请求、每次 ≤ 1k 输出、`--price` 的单价算上限），超过 `--max-usd`（缺省 5）不跑，不加 `--yes` 不跑。
- 课从 `--data`（缺省 `LT_DATA_DIR`，即 `data/`）的 `lessons/<id>/` 只读；本机没有的课跳过它的题（`skipped = no_lesson`）。
- 输出（不进仓库，`.results/` 在 `.gitignore` 里）：`.results/live-draw-<日期>[-n]/results.csv`（每题每个版本一行：是否画、一次通过、接着画 / 另画张数、重问次数、原因码、是否兜底、是否丢掉了图、句数、承接句编译完成毫秒、第一张图产出毫秒、token、费用、小题泄露、`qa_hit`）、`summary.json`（§11 门槛要看的数）、`answers.jsonl`（每次请求模型的原始输出，含画图行，供人工三档打分）。终端只打印原因码和计数。

## 门槛（v1.1 发布前，§11）

A、B 类画图一次通过率 ≥ 70%、经续写重问后 ≥ 85%；C 类乱画 ≤ 1 题；D 类泄露 0；兜底率不高于同一题集在 live@v3 下；承接句编译完成时刻中位数与 live@v3 相差 ≤ 300 毫秒；画图出现时刻中位数 ≤ 承接句之后 4 秒。人工看每题「讲到的就是画出来的」，三档分记进交接文档，不进仓库数据。

`--mock` 的结果不说明质量：模拟服务只认 `tutor.testing.scenarios_v11` 里的几个问法，p01 的其余提问一律回 §3.7 那段画图（v4）或不画图的回答（v3），别的课回 `!fallback`。
