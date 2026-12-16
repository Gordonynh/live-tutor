# V09-FIX2 v0.9c 缺口：模型辅助崩溃后补跑、模型打标的入口、负载下不稳的计时测试

日期：2026-12-16。接 [`V09-FIX1.md`](V09-FIX1.md)；v0.9c 的状态在 [`docs/V09-ARCH.md`](../V09-ARCH.md) §17（§17.4 缺口表已按本文改）。没有改契约、没有改备课产物和 `lesson_key`，`prep/prompts/__init__.py` 的哈希仍是 `714c68c6afc39cb7`，没有调用任何付费模型。

## 改动

| # | 内容 | 文件 |
|---|---|---|
| 1 | 自动模型辅助切题可续跑：每份卷一个标记，导入恢复时在裁题前补跑，运行器空闲时补跑已导入完的卷 | `services/tutor/tutor/library/{assist,imports}.py` |
| 2 | 模型打标的入口：开关（缺省关）+ 导入后自动打；`GET` / `PATCH` / `POST /api/library/tag` | `services/tutor/tutor/library/{assist,imports,api}.py` |
| — | `app.py` 一行：`assist_hook(library.store, hub, library.review)`（多传 `review`，补跑后的修订要按校对的办法重裁） | `services/tutor/tutor/app.py` |
| 3 | 四个测试文件里与机器负载有关的断言 | `services/kernel/tests/{test_flat,test_vet_run,test_vet_units}.py`、`services/tutor/tests/learner/test_consolidate.py`、新脚本 `scripts/test-perf.sh` |
| 测试 | 新文件 10 个用例；`test_assist.py` 接线用例改一行 | `services/tutor/tests/library/test_assist_triggers.py`、`test_assist.py` |

### 1 自动模型辅助崩溃后补跑（§3.6）

**原来**：第 3 步 `save_split` 之后调挂钩；进程在模型这一遍中途死掉，重启后 `split_rev != 0` 跳过第 3 步，第 4 步裁的是规则切分，这一遍再也不跑。

**标记**：`library.db` 的 `meta('assist_auto:<卷 id>')`。`auto_assist` 在发第一个请求前写 `started`，跑完写结果：`adopted`、`rejected`、拒绝原因（`budget`、`no_pages`、`split_rev_changed`、提供方错误码…）或 `error`（意外异常）。关机（`CancelledError`）和进程被杀都不写，标记留在 `started`。**写了结果的卷不再自动跑**（只跑一次；校对页的按钮照样能手动跑）。

**两个补跑点**：

1. **导入恢复时（主要的一处）**：`ImportRunner._run_upload` 第 3 步多一支：`split_rev != 0` 且这份卷**还没有存任何题**时也调挂钩。挂钩只在标记为空（死在规则切分与这一遍之间）或 `started`（死在这一遍里）时跑。因为在裁题之前，采用的修订直接被第 4 步裁成题，不需要重裁；已经存了题的卷不走这里（否则题的序号会对不上新修订）。
2. **运行器空闲时**：`_loop` 每次 `drain()` 完调 `idle()` → 挂钩的 `resume()` → `resume_pending`：标记为 `started`、已经不在 `importing` 的卷（比如这一遍本身就是在空闲时补跑、又被杀了），各跑一次，新修订交给 `Review.adopted`（与「让模型再切一次」按钮同一条路：只重裁图变了的题，行按键保留，重算卷状态），然后发 `paper` 事件。启动时运行器先 `drain` 一遍上次没跑完的批，所以「启动时」也就是第一次空闲时。

**条件**（都满足才发请求）：配了 `vision` 模型（没有时什么都不做，标记留着，配上之后再补）；当前修订还是 `author = rule`；有置信度 < 0.8、没有 `failed` / `assist_rejected` 的页；标记不是已完成的结果。每批 30 页照旧算在 `meta('assist_pages:<批 id>')`（空闲补跑按卷所在的批算）；每个请求前照旧估花费、超过每日上限就停（标记 `budget`）；实际花费照旧记 `spend scope = split`。中途被杀时已经答过的页在回答缓存里，补跑时这些页不再请求模型、记 0。标记为 `started` 但已经没法跑的卷（被人改过 → `not_rule`；批的 30 页已用完 → `cap`；没有低置信页了 → `no_pages`；卷被删 → `gone`）改成结果，不会每次空闲都看一遍。

**刻意不做**：标记为空、已经导入完的卷**不补**。这包括导入时没配 `vision` 模型的卷：以后配上模型也不会在后台把旧卷全过一遍（那是用户没要求的花费，§6.4）；本修复之前就崩溃过的卷也分不出来，只能在校对页手动跑。

测试（`test_assist_triggers.py`）：
- `test_a_crash_inside_the_pass_is_resumed_before_cropping`：两页低置信，第 2 个请求时「进程死掉」（`Killed`，什么都来不及收拾）→ 标记 `started`、只有规则修订、没有题、没裁图；下一个进程恢复这一批：只发 1 个请求（第 1 页走缓存），修订 2 `author = model`，三道题都是从修订 2 裁的（每道一次），卷 `ready`，批用了 2 页；再下一个进程重跑这一批并空闲：0 个请求。
- `test_a_crash_between_the_rule_split_and_the_pass`：死在挂钩开始之前（标记为空）→ 恢复后跑这一遍，题从修订 2 裁。
- `test_a_finished_pass_is_not_run_again`：这一遍被每日上限拒绝（`budget`），之后死在裁题里；抬高上限再恢复、再空闲：0 个请求，题仍是规则修订的。
- `test_an_imported_paper_with_a_cut_short_pass_is_run_once_when_idle`：没配模型导入完的卷，配上 `vision` 后空闲：0 个请求（不补旧卷）；标记 `started` 时没模型 → 不动、标记留着；空闲补跑时再被杀 → 仍 `started`；再来一次：2 个请求、采用、题行移到修订 2、卷 `ready`、有事件；再空闲：不再请求。
- `test_the_resumed_pass_keeps_the_batch_and_daily_caps`：批的 30 页已用完 → 0 个请求、标记 `cap`；还剩 1 页 → 只发 1 个；每日上限 → 0 个请求、标记 `budget`。
- `test_a_paper_edited_or_deleted_meanwhile_is_left_alone`：被人改过的卷 → `not_rule`、0 个请求；不存在的卷 → `gone`。

原有 26 个 `test_assist.py` 用例原样过（`auto_assist` 第二次调用本来就返回 None，现在多一个原因）。

### 2 `run_tag` 的入口（§4.4、§6.4、§12.3 Q5）

设计说模型打标「可选，缺省关」、「只给没有规则标签的题打」、「受批预算（每批 200 题）和每日上限约束」，没有点名路由。`task` 角色会退到写课模型（`ProviderModel.resolve`），而 hub 会自动给 `task` 选模型，所以「配了 `task` 模型就自动打」等于「配了任何模型就自动花钱」，与「缺省关」相反。取最小的一致做法：

- **开关**：`meta('model_tag')`，`auto` 为开，缺省没有这一行 = 关。`assist.tag_auto(store)` / `set_tag_auto(store, on)`。
- **自动**：导入的一份卷存完题、定了状态、发过 `paper` 事件之后，`ImportRunner` 调挂钩的 `tag(批 id, 卷 id)` → `auto_tag`：开关开、有 `task`（或写课）模型时，取这份卷**没有任何生效标签**的题（`untagged`：规则、题目卡、用户、模型标签都算；与 `run_tag` 的口径相同）交给 `run_tag`，每批最多 200 题（`meta('tag_questions:<批 id>')`），每个请求照旧先比每日上限，花费记 `spend scope = tag`；打上了就再发一次 `paper` 事件。挂钩出错只记异常类名，导入照常结束。崩溃后不补打（卷已经不在 `importing`，下面的路由可以补）。
- **路由**（`api.py`，与其他题库路由一样受 `LocalOnly`）：
  - `GET /api/library/tag` → `{available, auto}`（`available`：有能打标的模型）。
  - `PATCH /api/library/tag` `{auto: bool}` → 同上。
  - `POST /api/library/tag` `{question_ids: [...]}`（≤ 200）或 `{paper_id}`（这份卷没有标签的题）→ `{asked, tagged, rejected, skipped, stopped}`（`rejected` 的键是题 id 字符串，值是原因码；`stopped` 是 `budget` 或提供方错误码）；没有模型 409 `tag_unavailable`，两项都没给 422 `nothing_to_tag`，未知卷 404。打上了就给涉及的卷发 `paper` 事件。
  - 请求体用 `api.py` 里的两个小模型（`TagSwitch`、`TagRun`），**没进契约**（不动 `packages/contracts`、不用重新生成 TS）；网页还没有按钮和开关。

测试（`paper_tag` 场景，`scenarios_v09.answer_tag`）：开关缺省关 → 导入后 0 个打标请求；打开 → 卷标题「2025 数学试卷」定了数学，只给规则没打上的两道题各发一个请求，写 `source = model`，有规则标签的那道不动，批计数 2，`spend` 里有 `tag` 的花费；没有 `task` / 写课模型 → 0 个请求；批里只剩 1 题的额度 → 最多 1 个请求、计数到 200，再调返回 None；经真 app：`GET` / `PATCH` 的形状、409 / 422 / 404、按卷打（问 = 没标签的题数，之后 `untagged` 为空）、按题 id 再打（都有标签了，0 个请求、全部 `skipped`）。

### 3 负载下不稳的计时测试

原则：断言的**内容**照旧，**时间**改成本进程的 CPU 时间（`time.process_time()`，包括工作线程；被测的都是单线程 SymPy，空闲机器上 CPU 时间就等于墙钟时间），或者改成不依赖时间的结构性检查；原来的墙钟上限保留在 `LT_PERF=1` 下，`scripts/test-perf.sh`（新）只跑这五个用例并打开它，在空闲机器上手动跑。`pnpm test` 不设 `LT_PERF`。本机在 30 个 `yes` 压满 10 核时，四个文件 116 个用例全过，`test-perf.sh` 5 个也过。

| 测试 | 原来卡时间的断言 | 现在查的 |
|---|---|---|
| `test_flat.py::test_cold_solve_median_is_within_60_ms` | p01 BDE 冷解 7 次，墙钟中位数 ≤ 60 ms（实测 5.5 ms） | 同样 7 次冷解，**CPU 时间**中位数 ≤ 60 ms；`LT_PERF=1` 时墙钟中位数也 ≤ 60 ms |
| `test_vet_units.py::test_unit_claims_fit_the_live_budget` | 48 条单位向量各在直播预算（800 ms / 每条 300 ms，墙钟）下跑：不超时、最慢 < 300 ms。忙的机器上墙钟超时直接让断言失败 | 每条冷判一次（判定缓存清空、绑定在计时外建好）、**不设时限**：判定不是 `timeout`，CPU 时间 < 300 ms（看着慢时最多再试两次取最小：前面测试超时被弃的工作线程可能还在烧 CPU）；`LT_PERF=1` 时再按原样在直播预算下跑一遍：不超时且墙钟 < 300 ms。本机最慢一条 14.8 ms CPU |
| `test_vet_run.py::test_live_budget_runs` | 两条判断在 800 ms 预算下（墙钟）得到 ok / bad | 冷跑、不设时限：判定仍是 ok / bad；三次冷跑的最小 CPU 时间（含建绑定）< 800 ms；`LT_PERF=1` 时按原样在 800 ms 下跑 |
| `test_vet_run.py::test_whole_call_budget` | 8 条每条睡 0.15 s 的判断、整次预算 400 ms：墙钟 < 1.5 s | 数被调用的次数：400 ms 里每条 0.15 s 最多开始 3 条（机器忙只会更少），断言 ≤ 3（预算确实截停了这次调用，没有 8 条全跑），并且有 `timeout`、没有 `bad`；墙钟 < 1.5 s 只在 `LT_PERF=1` 下 |
| `test_vet_run.py::test_all_vectors_inside_the_prep_budget` | 每个向量墙钟 / 条数 ≤ 0.4 s（备课每条 400 ms 的上限）。忙的机器上条目超时被弃、线程继续烧 CPU，拖慢后面的向量 | 每个向量**不设单条时限**、按 CPU 时间算每条平均 ≤ 0.4 s（看着慢就清判定缓存再试，最多三次取最小）；不设时限也就不会留下被弃的线程。`LT_PERF=1` 时先按原样测墙钟 |
| `test_consolidate.py::test_one_run_per_learner_and_cancel` | 启动整理后固定 `sleep(0.05)` 就认定它已经在等模型，再测「第二次启动被拒」和取消；忙的机器上摘要（在工作线程里读库）50 ms 没做完，取消发生在请求模型之前，`len(slow.calls) == 1` 失败 | 轮询到模型真的被调用（最多 10 s）再做同样的检查：一个学习者同一时间只有一次整理、取消后状态 `cancelled`、游标不动、模型只被调用一次 |

`test_consolidate.py` 里别的用例都用注入的时钟，不受负载影响；改的是测试文件，没有碰 `services/tutor/tutor/learner/`。

## 测试

- `scripts/py pytest services/tutor/tests/library -q`：666 过、2 跳过（`test_assist_triggers.py` 新增 10 个）。
- 四个计时测试文件：116 过（压满 CPU 时同样）；`scripts/test-perf.sh`：5 过。
- `pnpm test` 退出码 0：名表 0 命中（1211 个文件），契约新鲜，金样检查通过；主环境 pytest **7782 过、4 跳过**，ingest 204 过；tsc 通过；vitest 板书运行时 619、网页 839 过。

## 缺口

- 本修复之前崩溃过的卷分不出来（没有标记），不自动补；导入时没配 `vision` 的卷配上模型后也不补（刻意）。只能在校对页手动「让模型再切一次」。
- 自动打标崩溃后不补打；网页没有打标按钮和开关（路由有了）；打标请求的路由体没进契约。
- `meta` 里的 `assist_pages:<批 id>`、`tag_questions:<批 id>`、`assist_auto:<卷 id>` 都不清理（每批 / 每卷一行，很小）。
- 真实视觉模型、真实 `tag@v1` 的效果仍没有量。
