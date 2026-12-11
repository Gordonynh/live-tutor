# FIX5 交接：v0.5 独立评审后的修复

2026-12-11。基线是 HEAD `8096f07`（v0.4）加上没提交的 v0.5 改动。独立评审给 v0.5 列了 15 条缺陷：3 条 Critical、5 条 High、3 条 Medium、2 条 Low、2 条 Nit。本文记录修完后的状态。**与 V05 系列文档有出入时以本文为准。**

全程只用 mock：`FakeChat` 脚本化场景、`tutor.testing.provider_mock`，以及真编译器、真内核、真核验层。没读任何密钥，没新增依赖，没做 git 写操作。e2e 按任务在默认端口（5273 / 7860 / 7862）起 `pnpm dev`，模拟服务开在 7871，用完按 PID 停掉；3000 端口上另一个项目的 vite（PID 90504）没碰。`data/settings/providers.json` 最后仍是空的。

## 1 结果

| 要求 | 结果 |
|---|---|
| 15 条缺陷 | 15 条都改了。#5、#8 有一部分做不到，写在 §4 缺口里 |
| `pnpm test` | 退出码 0。具体：check-names 0 命中（526 个文件）；契约新鲜；`golden_check.py check` 显示 p01–p06 与 v0.4 逐字节相同；`build_golden_v05.py --check` 显示 p08 / p09 新鲜；pytest 4860 过、2 skip（真实服务冒烟，要密钥）；ingest 41 过；tsc 干净；vitest：board-runtime 212 过，web 111 过 |
| `pnpm dev` + 模拟服务（`--scenario cube,series`）后跑 `pnpm test:e2e` | **64 过，0 失败，0 skip**，3.3 分钟。最后一次代码改动后又从头跑了一遍 |
| 评测 12 题（`vet_report.py run`） | 12 / 12 ready；块 ok 76、open 1（1%，和以前一样）；讲稿的数无来路 0。新增 3 句淡点，属于宁严勿松，见 §4 |

## 2 缺陷

复现脚本在评审的 scratchpad `exp/` 里。下表「证据」一栏写的是改完后复现脚本的输出，以及对应的回归测试。

| # | 级别 | 缺陷 | 处理 | 证据 |
|---|---|---|---|---|
| 1 | Critical | 题面里任何关系都会成为锚，而且锚定先于推导链判断 | **已修。** ① `judge_rel` 先做链上一步的判断：上一步可用、`_step` 判为 lost / differ，就直接 `bad`，不再拿别的 ask 或题面去重新锚定；② 题面关系只能锚定链头，而且链头不能是结论形式（`x=c`、`x∈S`、`x` 与常数比较）；③ `_problem_refs` 跳过选项里的 `$…$`（`A.` / `(B)` / `C、` 一直到行尾或句末）和条件从句（若 / 当 / 如果 / 假如 / 假设 / 倘若 / 要是 …… 时 / 则 / ，）；④ 编译器：板书正文或讲稿里点选项（「选 A」「答案是 B」「选项 C」）时，这一块或这一句标 open，因为核验层判断不了哪个字母是对的 | v1 / v3：带选项、「当 $x=4$ 时」、「若 $x>5$」时，`x=4` 判 `bad`；链 `…→(x-1)(x-3)=0→x=4` 判 ok、ok、**bad**；跨 ask 的重新锚定判 bad。t10：「解集是 $2<x<3$，选 A」给出 `[核验]` 诊断。测试：`services/kernel/tests/test_fix5_vet.py`、`test_fix5_compile.py::test_naming_a_choice_option_is_never_ticked` |
| 2 | Critical | 括号里的关系看不见，`\boxed{}` 能藏住错答案 | **已修。** 新函数 `claims.unwrap()`：识别关系、写断言之前，先剥掉 `\boxed` `\fbox` `\underline` `\mathbf` `\bm` `\boldsymbol` `\color{c}{…}` `\textcolor` `\colorbox`，以及独立的 `{…}`（板上照原样显示）。新函数 `claims.nested_relation()`：某个数学段在 `\text` 之外的任意层级有关系符、却没成为断言（如 `P(X=2)`、`\{x\mid x>3\}`），这一块就标 `open`（`parse`） | t14 的四种写法都判 `[核验] … 2<x<3 不成立`。测试：`test_fix5_compile.py::test_a_wrapped_wrong_answer_is_caught`（5 种）、`…nested_relation_is_open`、`test_fix5_text.py` |
| 3 | Critical | 讲稿步骤能在 `dual` 对上之后改写 calc，而「对上」照样保留 | **已修。** ① 通用档里，模型层检查过、第二次读题也做过之后，`assemble(..., keep_figs=False)` 一律丢掉模型答案里的 fig 块，只用检查过的 `fig_src`（`drop_figs`）；只有没有模型层时（`!unsupported` / 模板图失败），才用讲稿自己带的 calc；② `DualMark` 新增 `value` 字段，记两次读题对上的答案值。`mark_dual` 发现编译出来的答案事实不是这个值（或者没有这个事实），就降为 `differ`：答案事实标 open（model）。最终的 `dual` 取编译结果里的值（`compiled_dual`） | 改写 calc 的讲稿不再生效：板上的 32 / 185 对着检查过的 calc 判 `bad`，进修复。测试：`test_fix5_prep.py::test_the_script_step_cannot_rewrite_…`、`…assemble_drops_…`、`…other_than_the_agreed_one_is_differ` |
| 4 | High | calc 没有 `check`、课纲答案是 null 或课纲被丢时，没有第二次读题，图例却说有 | **已修。** ① 课纲校验：通用档模型层里有 calc 的 ask 时，`answer` 不许是 null（进课纲修复轮）；② 仍然没有答案（课纲被丢）时，取最后一条 `check` 的量，再没有就取最后一个 calc 的最后一个 ask，照样读第二次（`last_calc_ask`）；`late_reading` 同理，只要讲稿里的 calc 有 ask 就做；③ `VetLegend`：只有某个 calc 是 `dual = agree`、而且没有 differ / skipped 时，才显示「（答案另经两次独立理解对上）」 | p4 两种变体都是 `dual: 1`、`meta.dual = differ`，185 那几行标「未核验（model）」。测试：`test_fix5_prep.py::test_a_calc_without_check_…`（null / 课纲被丢两种）、`…null_answer_is_a_scheme_error…`、`apps/web/src/lesson/VetLegend.test.ts` |
| 5 | High | `dual` 的修复轮把第二次读题给第一个模型看了，之后的 agree 不再独立 | **已修。** ① `[双路]` 诊断不再附第二次读题写的 calc，也不给它求出的值，只说「另一次独立读题求出的所求和你的 calc 里 s10（155）不一致」；② 修复后的答案如果等于已经透露过的那次读题，就再做一次**全新的** `dual@v1`（它谁的写法都没见过），这次也对上才算 `agree`；全新那次读不出来，就记 `differ`；修复后仍不等，就是 `differ`（不多发请求） | 修复诊断里没有 185，也没有 `fig V calc`。p5 场景：修复抄了误读；全新那次读对了，就是 `differ`。测试：`test_fix5_prep.py::test_a_repair_that_copies_…`、`…does_not_see_the_second_reading`、`test_v05_route.py::test_dual_differ_…`（改了期望）。p5 原脚本仍得 agree，见 §4 |
| 6 | High | `_unconfirmed` 拆数字比较，分数被拆开，答案的数字出现在题面里就漏标 | **已修。** 按整个值比：open 的事实取 `numval(exact)`（`2/5`），集合用 `set_values`；断言用核验层给的各边值（`verdict.sides`）。标量答案只要等于某一边，集合答案只要全部被各边覆盖，就降为 open（model）。答案值**不扣**题面里的数。原来按数字比的规则保留 | t11（g07，differ）：「所求概率 $\frac{3+1}{10}=\frac{2}{5}$」、`1-\frac{6}{10}=\frac{2}{5}`、小结行都改标「未核验（model）」，`\binom{5}{2}=10` 仍然 ok。测试：`test_fix5_compile.py::test_an_unconfirmed_fraction_answer_is_never_ticked` |
| 7 | High | ok 块里的正文从来不读 | **已修。** ① 块里有断言（或槽位）时，正文里说到的非 0 / 1 的数，必须是本块断言或槽位写出的数，否则这一块标 open（`text`）；题面的数、前面块的数不再算来源。「第十一项」这种「第 N 项」也算正文里的数；② 新增比较词表 `COMPARE_WORDS`（成立、开口、大于、小于、等于、之间、外侧、两侧、取值、同号、异号、正数、负数、倍、一半 ……），只在有断言的块里起作用；纯文字块（标题行「求两根 → 看开口」）照旧不标 | t3 / t4 那 4 个例子都改标 open（`text`）。测试：`test_fix5_compile.py::test_prose_numbers_…`、`…comparison_words_…`；`test_general_rules.py` 里两条改成更严的期望（见 §3） |
| 8 | High | 讲稿规则 G2 只按无符号数字查成员，说错的话照样送进 TTS | **大部分已修。** ① 讲稿里的数按带符号的精确值读：负二 → −2，三分之一 → 1/3，百分之二十 → 1/5，负五分之二 → −2/5（`spoken_values`）；板书的分数和负数也按整值记（`signed_literals`）；② 内核事实的值不再在哪都放行，也要满足「附近」规则，或者是本句槽位的值；③ 计数课里（calc 用了 choose / perm / fact，或题面说到概率 / 排列 / 组合 / 多少种）「种个类组对次」前面的小数目也要查。「五种排法」这种方法数，题面里有同一个数也不算来源。没有来源时标 open，不报错；④ 一句话里报出两个算出来的数、顺序和附近板书相反，标 open；⑤ 比较词带数（大于二、小于负二、不超过三，「在二和三之间」「二、三两侧」），附近 ok 块里必须写着同方向、同数的关系，否则标 open（0 和 1 不查）；⑥ 「…的一半」「两倍」带算出来的数，标 open；⑦ 分数 / 负数没有来源：组成它的数字都见过，就标 open，否则按 G2 报错 | 改完后：「x 大于二且小于三」标 open；「小于负二」标 open 或报错；「三分之一」「五分之十六」标 open；「负二十九 / 负一百五十五」标 open；「第十项是一百五十五，前十项和是二十九」标 open；「其余的人有五种排法」「三个对象」标 open；「…的一半」「结果是二十九」标 open。测试：`test_fix5_compile.py::test_wrong_spoken_statements_get_the_faint_dot`（7 种）、`…negative_said…`、`…correct_narration_keeps_no_dot`、`test_fix5_text.py`。做不到的部分见 §4 |
| 9 | Medium | 数值恒等测试的取样窗口太窄 | **已修。** 随机取样之前，先放一组固定的远点：实数 ±10.37 … ±1000.3，含对数间隔的一串和 0.0137；正整数 21 … 999；整数 −1000 … 999；按定义域过滤 | v4：`|x-10|=10-x`、`\sqrt{(x-10)^2}=10-x`、`\frac{|x-9|}{9-x}=1`、`\lfloor n/21\rfloor=0` 都不再判 ok；真恒等式仍判 ok。测试：`test_fix5_vet.py`（参数化）；p08 / p09 金样不变 |
| 10 | Medium | 备课里 G4 从来不是错误 | **已修。** `BoardScriptToolchain.compile` 传 `open_rule="error" if strict else "warn"`：前几轮报错，最后一轮（以及截段后的宽松编译、临场回答）只警告。只因两次读题不一致而 open（`model`）的断言不计入 G4：这类断言修复轮修不好 | t13：19/28 open 现在是 `[规则G4]` 错误。测试：`test_fix5_compile.py::test_g4_is_an_error_…`、`…does_not_count_claims_open_only_because…` |
| 11 | Medium | 迟到的第二次读题，`goal` 等于 calc 的任何一个事实就算对上 | **已修。** 只和一个答案比：课纲的 `answer`（指向这个 calc 时），否则最后一条 `check` 的量，否则最后一个 ask。场景 `unsupported` / `unsupported_after_repair` / `fig_fail` 的第二次读题改成读 a10（`DUAL_A10`），因为 g01 的 calc check 的是 a10 | 测试：`test_fix5_prep.py::test_the_late_reading_is_compared_with_the_checked_answer_only`（读 S₁₀=155 → differ；读 a10 → agree） |
| 12 | Low | 第二次读题的提示词把 `scheme.aim` 当成「所求」 | **已修。** `goal_sentence()` 只写一句话，点出答案那个 ask 本身：「题目要求的量里，这次只求记作 s10 的那一个（另一份理解里求它的那一步是：<课纲里引用它的 solve 段的 brief>）」。不给公式；没有课纲时写「题目最后要求的那个量，记作 s10」 | `test_v05_route.py`（改了期望：请求里有「记作 s10」，没有 aim） |
| 13 | Low | 课纲被丢时 stanza 标题不查；截段跳过 aim / brief 的数字检查 | **已修。** 通用档里 stanza 标题也走 `_head_text`：题面和内核都没有的数是 `[规则2]`，备课里按错误处理（精确档不变，金样不受影响）。`cut_script` 改用 `check_script`（宽松），所以规则 2 的数在截段后照样是错误 | t7：「stanza b3 第十项等于28」报 `[规则2] stanza 标题里的数 28 …`。测试：`test_fix5_compile.py::test_a_number_in_a_stanza_title_…`、`test_fix5_prep.py::test_the_cut_path_keeps_the_rule_2_checks` |
| 14 | Nit | line1d 在空心端点下面画实心根点 | **已修。** 新函数 `pointEnd(fig, x)`：某个集合以 x 为端点、但没有集合取到 x 时，`pt` 画成空心（`data-pt="open"`）；有集合取到就照旧画实心 | `packages/board-runtime/src/figs/line1d.test.ts`（新增 1 条） |
| 15 | Nit | `!unsupported` 只认 ASCII | **已修。** 先做 NFKC 再匹配（`！`、全角字母都认），前后可以带反引号 | 测试：`test_fix5_prep.py::test_unsupported_in_any_spelling_…`（4 种写法），原因都读成「数列求和」 |

## 3 改动

### 源码

| 文件 | 改了什么 |
|---|---|
| `services/kernel/kernel/vet/claims.py` | #1：链上一步的判断先于锚定；题面关系只锚定不是结论的链头 |
| `services/kernel/kernel/vet/binds.py` | #1：`_premise_spans`，题面关系跳过选项和条件从句 |
| `services/kernel/kernel/vet/sample.py` | #9：固定远点 `_SPREAD` |
| `packages/board-script/boardscript/claims.py` | #2：`unwrap`、`nested_relation`；#7：`COMPARE_WORDS`、`compare_words` |
| `packages/board-script/boardscript/general.py` | #2：剥外壳，嵌套关系标 `parse`；#6：`_unconfirmed` 按整值比；#7：`Block.prose`、`cmpword`、「第 N 项」；#8：`spoken_values`、`signed_literals`、`board_comparisons`、计数课、顺序、比较、倍数规则；G4 不计 `model`；#1：选项字母标 open |
| `packages/board-script/boardscript/compiler.py` | #8：`spoken_numbers(..., keep_counts)`，默认不变；#13：通用档标题走 `_head_text` |
| `services/tutor/tutor/prep/generate.py` | #3：`drop_figs`，`assemble(keep_figs)`；#4：`last_calc_ask`；#5：修复诊断不再泄露第二次读题，加上全新那次读题；#11：迟到的读题只比一个答案；#12：`goal_sentence`；#13：截段用 `check_script`；#15：NFKC 加反引号 |
| `services/tutor/tutor/prep/toolchain.py` | #3：`DualMark.value`、`mark_dual` 的降级、`compiled_dual`；#10：`open_rule` |
| `services/tutor/tutor/prep/scheme.py` | #4：通用档有 calc ask 时 `answer` 不许是 null |
| `services/tutor/tutor/testing/scenarios_v05.py` | #11：`DUAL_A10`，3 个迟到读题场景用它 |
| `apps/web/src/lesson/VetLegend.tsx` | #4：`answerConfirmed`，括号里那句只在 agree 时显示 |
| `packages/board-runtime/src/figs/line1d.ts` | #14：`pointEnd`，开端点上的点画成空心 |
| `docs/handoff/V05.md` | 缺口里两条改成指向本文 |

### 测试

| 文件 | 内容 |
|---|---|
| `services/kernel/tests/test_fix5_vet.py`（新，15 条） | 选项和条件从句、错的末步、跨 ask、题面仍能锚定链头、窄窗口的非恒等式、真恒等式 |
| `packages/board-script/tests/test_fix5_text.py`（新，34 条） | `unwrap`、`nested_relation`、带符号的讲稿值、计数、`signed_literals`、`board_comparisons`、比较词 |
| `services/tutor/tests/prep/test_fix5_compile.py`（新，26 条） | 真编译器、内核和核验层，覆盖 #2 #6 #7 #8 #10 #13 和选项字母 |
| `services/tutor/tests/prep/test_fix5_prep.py`（新，14 条） | 真管道加脚本化场景，覆盖 #3 #4 #5 #11 #13 #15 |
| `apps/web/src/lesson/VetLegend.test.ts`（新，2 条） | 图例的 dual 措辞 |
| `packages/board-runtime/src/figs/line1d.test.ts`（加 1 条） | 开端点上的点画成空心 |
| `packages/board-script/tests/test_general_rules.py`（改 2 条） | **有意改了期望（#7）：**「由 $2+27=29$ 知第十项是 29」现在是 open（没有断言写出 a₁₀），写成 `a_{10}=2+27=29` 才是 ok；「其中 27 是上面算的」现在是 open，27 写进 `$…$` 才是 ok |
| `services/tutor/tests/prep/test_v05_route.py`（改 2 条） | 第二次读题请求的「所求」一句（#12）；`DualMark` 带上对上的值（#3）；`[双路]` 诊断里没有 185，也没有第二次读题的 calc（#5） |

## 4 缺口

- **#8 只能做到一部分。** 讲稿说的是对的数、却安错了量（「公差是二」，2 是 a₁，也是题面的数），检查不出来；单个算出来的数安错了量、但附近板书上确实有这个数，也检查不出来。交换只靠顺序启发式判断，两个数换个说法顺序的正常句子也会被标淡点。比较只看「比较词 + 一个数」和「A 和 B 之间 / 两侧」两种句式。
- **#5：** 全新那次读题如果和第一次读题犯同一个错（相关的误读），仍会得到 agree。这是两次读题方法本身的限度。评审的 p5 脚本只有一个 dual 回答，`FakeChat` 会重复它，所以「全新」那次就是同一个误读，原脚本仍得 agree。全新那次读对了的情形见测试。
- **#9** 仍然是取样：只在 |x| > 1000 以外才不成立的非恒等式仍会判 ok。
- **#1** 选项和条件从句按句式识别（`A.`–`H.` 标号；若 / 当 / 如果 / 假如 / 假设 / 倘若 / 要是）。「已知 $x>0$」这种给定条件，仍能锚定不是结论的链头。讲稿点选项时一律标淡点，选对了也一样。
- **评测集多了 3 句淡点**（119 句里 3 句，块的 open 比例不变）：g06「一个数的绝对值小于三，就是这个数夹在负三和三之间」（一般性质，附近没有写这个关系的块）；g09「十乘三十二分之一」（板上只写了 10/32，没写 1/32）；g10「五分之二倍根号五」（板上写的是 2/√5，按文字对不上）。都是宁严勿松。
- **迟到的第二次读题现在多跑一些：** 讲稿里的 calc 只要有 ask 就做，以前只在有 `check` 时做，所以多一次模型请求。
- **#3 之后，**通用档讲稿在模型层之外新加的 fig 块（比如一条 line1d）会被丢掉。引用它的地方编译失败，走修复轮。
- 仍然没有调用过任何真实模型服务：淡点比例、修复轮数、G4 变成错误之后的通过率，都要等有密钥后实测。
