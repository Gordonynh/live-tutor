# V11-FIX1 交接：现场回答少兜底、画图速查瘦身

日期：2026-12-16。依据：[`docs/V11-ARCH.md`](../V11-ARCH.md) §15「缺口与下一步」第 1、2 条，§5.5、§8、§9；前一包 [`V11-4.md`](V11-4.md)。证据：本机真实模型评测 `.results/live-draw-2026-12-15/`（Opus 5.5，24 题，只读、不进仓库）。没有调用付费模型，没有起服务。`prompts/__init__.py` 没动（哈希前缀仍是 `714c68c6afc39cb7`），`live.v4.md` 正文没动。

## 1 评测里的失败长什么样

v4 兜底 9/24，v3 11/24。逐条看了原始输出：

| 题 | 版 | 原因 | 失败的是第几句 | 内容（概括） | 本包之后 |
|---|---|---|---|---|---|
| A1 | v4 | relation | 2（只播了承接句） | 「O 是 AC 的中点」 | 续写重问 |
| A7 | v4 | relation | 3 | 「垂足就落在 A₁C₁ 的中点 M 上」 | 丢掉第 3 句 |
| A8 | v4 | relation | 3 | 「它就在直角三角形 …里」 | 丢掉 |
| B3 | v4 | relation | 3 | 「要证的就是 BD 垂直于这个三角形所在的平面」 | 丢掉 |
| B5 | v4 | relation | 3 | 「AM 正是从这一点垂直扎进这个面」 | 丢掉 |
| C3 | v4 | relation | 2 | 「求异面直线所成的角 …」 | strict 放行（§2.3），否则续写重问 |
| D1 | v4 | number | 3 | 「…都是这个面积的两倍」 | 丢掉 |
| D2 | v4 | relation | 3 | 「想想直角三角形斜边上的中线…」 | 丢掉 |
| D4 | v4 | relation | 3 | 「它和矩形的两条边构成直角三角形」 | 丢掉 |
| B1、B3 | v3 | number | 2 | 「两腰」「劈成两半」 | 续写重问 |
| C3 | v3 | relation | 2 | 「异面直线所成角是…高频考点」 | strict 放行 |
| B2、B5、D2 | v3 | relation / number | 3 | 「BE 等于 PB 乘 BC…」「正好是它的中点」「再取一半」 | 丢掉 |
| A1、A2、A4 | v3 | model_declined | — | 模型直接 `!fallback` | 不变 |
| A5、A7 | v3 | model_declined | 1 → 整段重问后放弃 | 第一句就是「垂足落在…中点」 | 不变 |

## 2 改了什么

| 部分 | 文件 |
|---|---|
| 续写重问扩到所有可重问原因（`reask_next`）、坏的后句安静丢掉（`_trim`、`trimmed`）、重问里重复的承接句不再说一遍、`close_turn` 对 `trimmed` 留码 | `services/tutor/tutor/live/answerer.py` |
| 日志把这种回答记成 `trimmed` | `services/tutor/tutor/live/chain.py` |
| 「异面直线所成角」作概念名时不算关系词 | `services/tutor/tutor/live/strict.py` |
| 速查瘦身、`has_round` | `services/tutor/tutor/live/drawing.py` |
| 评测工具：这种回答的 `reason` 记 `trimmed`（不算兜底） | `fixtures/tools/live_draw_eval.py` |
| 测试 | `services/tutor/tests/live/test_answerer_fix1.py`（新，38 个）；`tests/prep/test_v06_live.py` 改了 1 个（§4） |

### 2.1 只播了承接句：任何可重问的原因都续写重问

`REASK` 里的原因（number relation compile vet calc sanitize too_long poll draw draw_time draw_poll），失败时**恰好送出了一句**：

- **`%` 块本身坏了**（v4：原因是 `draw*` 或 `calc`，或者失败时块还没写完）：沿用 v1.1 的 `reask_continue`，从 `%` 块重写，可以不画。
- **后面的句子坏了**：新的 `reask_next`。请求 = 原请求 + assistant（到失败为止写下的所有行）+ user（诊断，与原来同样按模型自己的行写 +「第一句已经说给学生听了，不要重复；…从第二句开始重写一到两句讲稿」）。已经通过的块**保留**：演算行、画图行、求好但还没送出的图都带进第二次（`_Run.calc / draw / state / figs`），提示里说「`%` 块已经通过检查，照样保留，不要再写 `%` 行」；第一次请求在画图求解完之前就结束时（例如第二句 `too_long`），第二次一开始就用同样的行再 `presolve` 一次（命中缓存）。v4 还没写块时，第二次可以在第二句前补一个块。v3：演算行保留、第二次不许再写 `%` 行；演算行自己坏了（`calc`）就去掉，并告诉模型不要再引用 `{=Z.…}`。live@v3 的这条提示里没有「画图」二字。
- 一个回答仍然最多重问一次（整段或续写），都在 `TOTAL_S` 之内；小题防泄照旧：第二次的每一句同样过 `poll_leak`，诊断只说「说出了小题 k 的答案」，不写答案。
- 模型不听话、第二次又把承接句写一遍：与已送出的句子逐字相同的 `>` 行和它的动作行跳过（`_said`），不会说两遍。旧测试里 FakeChat 重复同一回复正好覆盖了这个情况。
- 日志：`re-ask to go on from the second sentence (<原因>)`。

### 2.2 已经播了两句以上：坏的那句丢掉，安静结束

可重问原因的失败发生时 `len(done) >= 2`（承接句 + 至少一句实质内容），首次请求和重问之后都一样：丢掉失败的句子（和它后面没写完的东西），回答到此结束，**不抛 Fallback**：不播 `_fallback`，会话也就不发 `notice model_fallback`。

- 为什么安全：每一句编译时只拼它前面的句子，已送出的句子不依赖后面的句子；图在第一句引用它的讲稿之前才送，所以只有被丢掉的句子引用的图（比如只在第 3 句 `show Y.all` 的 Y）根本不送（测试 `test_a_figure_only_the_dropped_sentence_cites_is_never_sent`）。演算块同理（`needed_calc` 只拼被引用的）。
- 计数：`LiveAnswerer.trimmed` = 原因码；`LiveBrain` 的回合日志写 `N sentences, trimmed`，answerer 日志写 `later sentence dropped, answer ends (<原因>)`；没有任何文字。评测工具的 `reason` 列写 `trimmed`、`fallback` 为 False。
- `<last>`：留被丢句子的码（`LAST_CODE[trimmed]`，如 `relation`），让模型下一轮避开；与今天兜底时留码一致。同时有「图没画成」时以 `trimmed` 的码为准。
- 不在此列、照旧兜底的：`timeout`、`model_declined`（模型写了 `!fallback`）、`script_broken`、提供方错误。它们不是「某一句写坏了」。注意：`!fallback` 在第 3 句写到一半时出现，第 3 句也会丢、整段照旧兜底。

### 2.3 strict 的关系词：只放了一处

逐条看了评测里被判 `relation` 的句子：「O 是 AC 的中点」「垂足就落在 … 中点 M 上」「直角三角形」「垂直扎进这个面」「BD 垂直于这个三角形所在的平面」（虽然是「要证的就是」，但讲课里等于断言它成立）都是**在上下文里的关系断言**，不放。「垂足」本来就不在关系词表里，没有误伤。「取 PC 的中点 M」是作图说法，但它同时断言 M 是 PC 的中点，单看文字核对不了，不放（A1 那句里还有「O 是 AC 的中点」，放了也救不回来）。

唯一不构成断言的是**概念名「异面直线所成(的)角」**（C3 两版：「异面直线所成角是立体几何的高频考点」「求异面直线所成的角，选择填空里经常出现」）。规则：它在分句开头（或「求 / 考 / 讲 / 找」后面）出现、**而且整句没有任何拉丁大写字母（不提任何点、线）**时，这几个字不算关系词。「这两条异面直线所成的角」「它们是异面直线所成的角」「异面直线所成的角就是角 A₁BC₁」「求异面直线所成角时，先说明它们异面」「AC 与 BC₁ 是异面直线」照样要槽位。精确档「不说出未经证明的关系」的保证不变：放行的句子没有提到图里的任何对象。正反例各有测试，C3 那句在 p01 上真实编译通过。

「两腰」「劈成两半」是数词规则（v3 的 B1、B3），不属于本条，没动。

## 3 画图速查瘦身

改法（`drawing.drawsheet(kinds, new, round)`）：

- 课里有立体图时，**另画只给 `plane2d`（`flat` / `net`）**，不再列 `% fig Y solid3d`，于是「solid3d 模板」「圆柱 / 圆锥 / 圆台」两行模板语法（约 700 字）不出现。课里没有立体图（只有 `plane2d`，如通用档）时才给另画 `solid3d` 和模板行（§5.3 说那是通用档能用的画法）。评测 18 次画图里另画全是 `plane2d`，没有一次 `solid3d`。解析器照样认 `% fig Y solid3d`。
- 展开图那一长行（约 470 字）换成两句：`net F EBC ECD` 的写法 + param 给值；圆柱等侧面的 `net F side PA` 只在课里的立体图是圆体（`has_round`，`Fig.round`）时出现，圆体的度量另起一短行。
- 点名行（含与本场景无关的「坐标字面量只许写在 diagram 块里」）换成一句「两个点名连写是线段」；与正文「现场画图」一节重复的「不重名、z 开头、不能改原图」从速查里去掉（正文 `live.v4.md` 没改，那几句仍在）。
- 例子本来就只有一段（有另画时 §3.7，否则接着画的那段），保留。

渲染大小（本机 `data/lessons`，只读；字符数 / UTF-8 字节）：

| 课 | 速查 改前 | 速查 改后 | 整个 v4 请求（system + user）改前 → 改后 | v3 请求 |
|---|---|---|---|---|
| p01 | 2693 / 4519 | **1546 / 2484** | 8991 → 7844 | 5536 |
| p02 | 2693 / 4519 | **1546 / 2484** | 9131 → 7984 | 5676 |
| ld42825afe3 | 2693 / 4519 | **1546 / 2484** | 8974 → 7827 | 5519 |
| l914972cbe6（圆柱，另有展开图 N） | 2763 / 4611 | 1798 / 2916 | 8970 → 8005 | 5445 |

速查小了 43%；v4 比 v3 多出的请求文字从约 3455 字降到约 2310 字（−33%）。按评测里「多 3455 字 ≈ 多 2.7k token」折算，输入中位数预计从 7.7k 降到约 6.8k token。

## 4 改过的旧测试

- `tests/prep/test_v06_live.py::test_no_re_ask_once_a_sentence_went_out_or_when_the_model_declines` → 改名 `test_one_re_ask_after_the_first_sentence_and_none_when_the_model_declines`：它断言「送出一句之后不重问」（请求数 1），这正是本包要改的行为。现在请求数是 2（续写重问，同一回复再错一次后兜底），说出的句子与兜底不变，另断言第二次请求里有「第一句已经说给学生听了」。
- 其余旧测试一个没改。`test_model_use_live.py::test_a_bad_number_in_a_later_sentence_keeps_the_earlier_ones`、`test_v08_stream.py::test_a_sentence_that_fails_never_reaches_a_voice`、`test_v06_live.py::test_the_answer_of_the_waiting_poll_is_never_said` 现在走了续写重问（FakeChat 重复同一回复，重复的承接句被跳过、坏句子再错一次），结果与断言照旧成立。`test_drawing.py` 的速查断言都还成立（保留了 `接着画 solid3d 只能写：let seg ask prove`、`zom`、限额、`divide foot meet mid touch`、§3.7 例子等）。
- live@v3 的 system 提示与 v1.0 逐字节相同：`test_without_draw_the_request_is_v10s` 照旧通过（本包没碰 v3 的渲染路径）。

## 5 预期效果（同一题集，等你重跑评测）

- v4：9 次兜底里 7 次是已经播了两句之后的第 3 句 → 变成 `trimmed`（两句的回答，没有兜底）；A1 走续写重问（成不成看模型），C3 的第二句直接放行。预期兜底 **0–2/24**，`trimmed` 约 7。
- v3：B2、B5、D2 变 `trimmed`；B1、B3 走续写重问；C3 第二句放行；5 次 `model_declined` 不变。预期兜底 **5–7/24**。
- 代价：续写重问多一次请求（多约一份输入），只在播了承接句之后的失败发生；`trimmed` 不多花钱。被丢掉的句子学生听不到，回答可能停在「讲到一半」的感觉，比播备用回答好，但人工三档打分时值得看一眼。
- 承接句时延：输入少约 0.9k token，首 token 会早一点；评测里的 +0.77 秒还有输出变长（172 → 230 token）的份，估计这一包只能收回一部分，300 毫秒的门槛未必过。再往下可以：给 system 加提示缓存（每节课的 system 不变，`ChatRequest.cache_prefix` 现在是 0），或者只在有图可画的段落给速查。

## 6 测试

- `scripts/py pytest services/tutor/tests/live -q`：100 过（新增 38）。
- 相关套件（prep 的 live / model_use / brain、voice、v08 集成）全过。
- `pnpm test`：名表 0 命中、契约新鲜、金样检查都过；ingest 176 过；typecheck 过；board-runtime 619 过、web 817 过；Python 主环境 7610 过 / 5 跳过 / 4 失败，失败的四个是 V11-4 交接里同样记过的计时类（`test_flat.py::test_cold_solve_median_is_within_60_ms`、`test_vet_run.py::test_all_vectors_inside_the_prep_budget`、`test_vet_units.py::test_unit_claims_fit_the_live_budget`、`test_consolidate.py::test_one_run_per_learner_and_cancel`），整轮 17 分钟、机器忙；单独重跑 4 个全过，都不碰本包的文件。
- `shasum -a 256 services/tutor/tutor/prep/prompts/__init__.py` 前 16 位仍是 `714c68c6afc39cb7`；`pipeline.CACHE_PROMPTS` 不含 `live`。

## 7 名字

新名字：`reask_next`、`_trim`、`trimmed`、`_said`、`has_round`、`NOTION`、`CAPITAL`、`_notions_blank`。
