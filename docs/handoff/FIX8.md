# FIX8：v0.8 复审缺陷修复

2026-12-11。输入是对 v0.8（`docs/handoff/V08.md`）的独立复审，共 11 条。**全部处理了，没有跳过的**；第 6 条最后一轮（非严格编译）只记日志不拦，见 §3。名字按 [`docs/GLOSSARY-V05.md`](../GLOSSARY-V05.md)，新增的几个已补进词表（§0 规则 4 的 v0.8 行）。

全程只用 mock：没读任何密钥，没新增依赖（锁文件、`package.json`、`pyproject.toml` 未变），没下载任何东西，没做 git 写操作。`pnpm dev`（5273 / 7860 / 7862）和协议模拟服务（7871，`--scenario cube,series`）是我起的两个进程组（各自 `start_new_session`，PID 46516、46517），跑完按进程组号停掉；3000 端口上另一个项目的 vite（PID 90504）没碰。复审的复现脚本在复审会话的 scratchpad（`v08rev/`），修复后都重跑了。

## 1 各条状态

| # | 缺陷 | 状态 | 改了什么 | 证据 |
|---|---|---|---|---|
| 1 | 流式句中途 halt 后 resume（或回声误报、断线）课卡死 | **已修** | 契约不变（被取消的流仍**没有** `live.sealed`，V08-0 §7 第 6 条，已补一句说明）。页面侧：`Player.endAnswer`（`turn.end`）先调用新的 `sealOpenStreams()`，把每条还没封的流按**已经收到的音频长度**封上（走 `liveSealed` 的同一路径：设 `utt.dur`、封流、没开始的句子改槽长）。三种触发最后都有 `turn.end`：服务端的 Resume 发 `turn.end`；回声误报的 `goOn` 同理；断线时状态机 `stop` 补发 `turn.end`（`machine.ts` 已有）。`StreamClip` 新增 `sealed(stream)`、`receivedMs(stream)` | 复审的 `stuck.rev.test.ts`：修前 15 s 后停在 `{"utt":"qa.l.u1","ms":600,"state":"answering"}`，修后 `state playing`，课回到 `b2.u1`。新单测 `player.v08.test.ts`「FIX8 #1」3 条：halt → pause/drop → play + `turn.end` 后回答结束；断线时两句（一句收到 800 ms、一句没收到）都封上、`dur` = 800；正常顺序（`live.sealed` 在前）不受影响 |
| 2 | 底稿绑定了单位字母时写错的单位得 ✓（`km/h` 被读成 km ÷ h） | **已修** | `vet/latex_in.py` `fold_units`：单位串在 `/` 后面接到一个底稿绑定了的单位字母（`h`、`s`、`g`…）时 `VetOpen("unit")`，和 `t_1 = 4 h` 一样（`*` 后面不变：`2\,\text{kg}\times g` 照旧是乘重力加速度）。`_side`：写了单位、但单位约掉成纯数的一边（`km/m`）记成纯数（量纲 0），不再当「裸边」按关系的单位重读 | 复审的 `units_kmh.py` / `p11_units.py`：`v_0=0.3 km/h` 修前 `ok`（✓），修后 `open:unit`；`v_0 = 72 km/h` 修前 `bad`「右边等于 4800 m/s」，修后 `open:unit`；`h_m = 300 m/h` 修前 `ok`，修后 `open:unit`。p11 变体编译出的板书 `v_0=0.3 km/h` 现在 `vet: 'open'`。写成 `\text{km/h}` 的照旧能核（`v_0=72\,\text{km/h}` → `ok`，`20\,\text{km/h}` → `bad`）。新 pytest `test_fix8_a_bound_unit_letter_after_slash_is_open`（4 例）、`test_fix8_written_units_that_cancel_are_a_pure_number`、`test_fix8_a_board_line_with_km_per_bound_h_is_never_ok` |
| 3 | 带单位的数在 ÷ 和 `/` 下不是一个整体 | **已修** | 解析器 `power()`：一个因子（数、`10^3`、括号、分式）后面紧跟的 `unit` 记号并进这个因子，比 `*`、`/` 结合得紧：`20\,\text{m}\div 4\,\text{s}` = (20 m)/(4 s)。在解析器里做而不是在记号里加括号，所以「一边只是一个数」的判断（`Side.num`，约数位用）不受影响 | 复审的 `units_div.py`：`…=5\,\text{m}\cdot\text{s}` 两例修前 `ok`，修后 `bad`「量纲不一致：『20 m/4 s』是速度（m/s）…」；`…=5\,\text{m/s}` 修前 `bad`，修后 `ok`；`2\times10^3\,\text{m}/4\,\text{s}=500\,\text{m/s}` → `ok`。`\bar v=…` 仍 `open:parse`：原因是 `\bar` 不在白名单（与单位无关；`v=100\,\text{m}/20\,\text{s}` 是 `open:unbound`，`\frac{h}{t_1}=100\,\text{m}/20\,\text{s}` 正确地 `bad`）。新 pytest 6 例 |
| 4 | 零量丢了量纲 | **已修** | 解析时写出来的 0 带单位（`0\,\text{m}`、`(v_0-v_0)\,\text{m}`）先记成一个正的占位符号 `ZQ` × 量纲标记，量纲检查（`calc_units.split` 的加法、关系两边）照常进行，之后在这一边的数值里换回 0。`units.reconcile` 不再把值为 0 的边排除在量纲比较之外（有量纲的边一定是写出来的） | 复审的三例 `0\,\text{m}+2\,\text{s}=2\,\text{s}`、`2\,\text{s}-0\,\text{m}=2\,\text{s}`、`0\,\text{m}=0\,\text{s}` 修前 `ok`，修后都 `bad`；`0\,\text{m}=0`、`0\,\text{m}+2\,\text{m}=2\,\text{m}`、`\frac{0\,\text{m}}{2\,\text{s}}=0\,\text{m/s}` 仍 `ok`。新 pytest 6 例 |
| 5 | 槽位后面讲稿里的单位词不核 | **已修** | 新模块 `boardscript/say_units.py`（board-script 不依赖内核，所以带一张自己的小表：解析器 `UNIT_WORDS` 的 SI 倍数和量纲，常见中文单位词，含 `米每秒`、`平方米`、`米每二次方秒`、`米每秒平方`、`千米每小时`）。编译器 `_say`：槽位的事实有 `unit` 时，紧跟在槽位后面的单位词必须量纲和倍数都一致，否则 `[规则2]` 错误「讲稿在 {=W.t1} 后面说了『分钟』，这个值的单位是 s」。只认不会混淆的词（单独的「时」「分」「度」不认：「…时」「…分之一」是普通的字）；后面不说单位照旧可以 | 复审的 `p11_units.py`：`{=W.t1}分钟落回` 修前编译通过，修后报上面那条错；`{=W.hm}千米` 现在两条错（新规则 + 原来的 G2「千」）。原 p11 编译通过、金样不变。新 pytest：`packages/board-script/tests/test_say_units.py`（15 例），`test_fix8_the_unit_said_after_a_slot_is_the_facts`（2 例）、`test_fix8_p11_with_its_own_unit_words_compiles` |
| 6 | 「讲稿不能依赖插图」没有执行 | **已修**（最后一轮只记日志） | `pictures.py`：`detail_utts(lesson)`（被标出的句子 id 和它依赖的插图 op）、`writer_rules(rules, toolchain)`。`BoardScriptToolchain`：`pictures_on()`、`picture_details(src, lesson)`；开关开着时，**严格编译**把「看图中左边的…」这类句子变成 `第N行 [插图] …` 诊断进修复循环（行号取这句的第一个 op，诊断里不带讲稿原文）；非严格的最后一轮只记一条不带文字的 warning。写稿提示：`generate._write_script` 和 `stream.py` 的 `script@v2` 请求在开关开着时把 `WRITER_RULE` 接在规则后面；关着（缺省）时提示词一字不变 | 新 pytest（`test_v08_integration.py`）：s08 的插图前一句改成「…看图中左边的那个部分」，开关开 → `ScriptError` 带 `[插图]`；开关关 → 插图行被丢、没有这条诊断；`writer_rules` 开 / 关 / 无开关 / 非工具链对象四种情况 |
| 7 | plane2d 接受退化的三角形和多边形 | **已修** | `plane.py` `_item`：`poly`（`tri` 也是）所有点共线 → `KernelError`「ABC 的点都在一条直线上（面积为 0），画不成三角形」；四个点以上时检查不相邻的边是否相交或相碰（`_self_crossing`，数值判断带相对容差，只用于拒绝图形）→「多边形 ABCD 的边 AB 和 CD 相交（自相交），换一个点的顺序」。`area(A,B,C,D)` 对自相交的点序同样拒绝 | 复审的 `plane_probe2.py` / `plane_probe3.py`：共线 `tri ABC`、`tri ABM`（M 为中点）、四点共线 `poly ABCD` → 「一条直线上」；蝴蝶形 `poly ABCD` → 「边 AB 和 CD 相交」，行号 7；`plane_probe.py` 其余 30+ 退化情况结果不变。新 pytest `test_fix8_flat_and_self_crossing_polygons_are_refused`（含一个顶点处是平角的四边形照常可画、面积 1） |
| 8 | 流里超过 2 s 的缺口不是「一次跳过」 | **已修** | `ring.worklet.ts`：缺口超过 `RING_MAX_GAP_S` 时只补 2 s 静音，同时把多出来的部分记进 `shift`，之后的位置减去它（`arm` 时清零），下一块不会被当成又一个缺口。`streamClip.ts`（重采样路径）：补完静音后 `srcNext` 前进整个缺口 | 复审的 `gap.rev.test.ts`：修前「500 ms 声、2000 ms 静、40 ms 一下、1000 ms 静、其余」，修后 24 kHz「500 ms 声 \| 2000 ms 静 \| 1000 ms 声」，48 kHz 相同（另有重采样滤波器边缘的单个样本）。新单测：`streamClip.test.ts`「FIX8 #8」（24 / 48 kHz 中间无洞、`drainedMs` ≈ 3500）、`ring.worklet.test.ts`（缺口后两块紧挨着播） |
| 9 | 环形缓冲里的硬边（咔哒声） | **已修** | `RingCore.process`：没封的流快要放空时，最后 15 ms 按斜坡把增益压到 0（数据及时到了就按同样速度升回去）；欠载那一块之后增益置 0，恢复播放从斜坡开始；`arm` 时增益一律从 0 开始（原来沿用上一条流结束时的增益）。头注释同步 | 复审的 `click.rev.test.ts`：欠载前最后样本修前 `0.5 → 0`，修后 `0.003, 0.001, 0.000`；恢复修前 `0 → 0.5`，修后 `0.001, 0.003, 0.004`；下一条流修前 `0.5, 0.5, 0.5`，修后 `0.001, 0.003, 0.004`。新单测「no hard edges」：相邻样本差处处 ≤ 一个斜坡步长。原有 4 条依赖「第二条流满增益开始」的单测改成从斜坡之后逐样本比较（断言内容不变）。e2e 的 OfflineAudioContext 测试照旧通过（见 §2） |
| 10 | 暗色 `--rest` 对比度不到 4.5 | **已修** | `app.css` 暗色块 `--rest: #747b89` → `#8a91a0`；`theme.v08.test.ts` 的配对由 `['--rest','--bg',3]` 改成页面底色和卡片都 ≥ 4.5 | `#8a91a0`：页面底 `#14161a` 5.73、卡片 `#1f2228` ≈ 5.0、板面纸 `#1e2127` 5.10。`--poll-off`（3.47）是禁用态，按规则可以低于 4.5，没改 |
| 11 | 常见单位写法仍是 `open` | **已修** | `\Omega`（数后，底稿没绑定 `Omega` 时）、`\mu\text{m}` / `\text{μm}`（`normalise` 会把 μ 变成 `\mu`，`text_unit` 里换回来）、`{\rm s}`（`normalise` 把老式开关写法改成 `\mathrm{s}`）、`\text{kWh}`（= kW·h）、`\text{t}`（吨；只在 `\text{}` 里认，裸字母 `t` 仍是时间） | 复审列的五种都能核了：`6\,\text{V}/2\,\text{A}=3\,\Omega` ok / `=4\,\Omega` bad；`1\,\mu\text{m}=10^{-6}\,\text{m}` ok / `10^{-3}` bad；`t_1 = 4\,{\rm s}` ok / `{\rm min}` bad；`1\,\text{kWh}=3.6\times10^6\,\text{J}` ok / `10^3` bad；`1\,\text{t}=1000\,\text{kg}` ok / `1\,\text{kg}` bad。新 pytest 9 例 |

## 2 测试

| 命令 | 结果 |
|---|---|
| `pnpm test`（`scripts/test-all.sh`） | **退出码 0**：名表 0 命中（728 个文件）；契约新鲜；`golden_check.py check --mask-timing` 与 `check`（p01–p06）都过；p08 / p09、p10 / s08、p11 金样都是最新；pytest **6207 passed、2 skipped**；ingest 41 passed；tsc 0 错；vitest board-runtime **555 passed**、web 626 passed |
| `pnpm test:e2e`（`pnpm dev` + mock 7871） | 见 §2.1 |
| 复审复现脚本 | 全部重跑，数字见 §1 各条 |

单项复跑：`scripts/py pytest services/kernel -q` 1893 passed（加新测试前）；`test_vet_units.py` 79 passed（含 p11 变体）；`test_plane.py` + board-script 1399 passed；`npx vitest run src/player.v08.test.ts src/ring.worklet.test.ts src/streamClip.test.ts src/theme.v08.test.ts` 全过。

### 2.1 e2e

**97 passed、0 skip、0 失败**（5.0 分钟，退出码 0；`pnpm dev` 5273 / 7860 / 7862 + mock 7871 `--scenario cube,series`，`data/lessons` 里已备 p01–p06、p03-poll、p10、p11）。与环和流式有关的几条：

- OfflineAudioContext 里的真 worklet：`{"s1ms":101.35,"silentBefore":true,"ramp":[0.001,0.251,0.5,0.5],"gap":[0,0],"afterGap":0.25,"overlapDropped":true,"drained":true,"s2ms":600.02}`（第二条流现在从斜坡开始，首个非零样本晚 1 个样本，600.00 → 600.02 ms，仍在断言范围内）。
- 流式回答：`live.utt` → 首个可听样本 **57 ms**，判决 → 出声 97 ms，118 帧，`live.sealed` 1980 ms。
- 外放回声门：第一次 onset → halt 1126 ms（2 次 onset），耳机 253 ms，与 FIX7 相同。
- 暗色截图 4 张都过（`--rest` 只用于字幕里未念到的部分，截图基线没有变化）。

跑完后：按进程组号停掉我的两个进程组，5273 / 7860 / 7862 / 7871 不再监听；3000 端口的 vite 仍在。`data/` 里没有测试问句原文。

## 3 缺口

1. **第 6 条的最后一轮**：修复循环用完、非严格编译时，依赖插图的句子仍会进课，只记一条 warning（不带讲稿）。要彻底，可以在这时把这张插图标成 `failed` 或删掉这句；没做，因为改课的内容超出了这次复审的范围。插图开关缺省关，关着时这条路径走不到。
2. **第 2 条的取舍**：底稿绑定了 `h`、`s` 之类的字母时，`20 m/s`、`72 km/h` 这种**不带 `\text{}`** 的写法现在一律 `open`（不再误判，但也不核）。写成 `\text{m/s}` 照常能核。提示词速查表里可以加一句「单位写在 `\text{}` 里」，这次没改提示词。
3. **第 5 条只核紧跟槽位的单位词**：「{=W.t1}，也就是四分钟」这类隔开的说法、单独的「时」「分」不核。
4. **第 8、9 条**的改动在 Node 逐样本测试和 Chrome OfflineAudioContext 里验证；真扬声器上的主观听感没测。欠载前的 15 ms 淡出意味着缓冲低于 15 ms 时音量会短暂下降（之前是直接断音）。
5. 复审顺带提到的 `\bar v` 仍是 `open:parse`（`\bar` 不在白名单），不属于这 11 条，没改。
