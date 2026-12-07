# WP2 交接：板演脚本解析、编译、烘焙（`packages/board-script`，import 名 `boardscript`）

2026-12-07，已完成。只依赖 `contracts` 和 `lark`，不 import `kernel` / `ingest` / `tutor`。

## 1 接口

```python
from boardscript import parse, compile, compile_detailed, bake, bake_utt, lint, ScriptError, Diag

script = parse(text)                       # -> Script；语法错抛 ScriptError（一次报全，带行号）
script.scenes                              # list[contracts.Scene]，模型层（可直接喂给内核）
script.stanzas / script.qas / script.uses    # 呈现层 AST（boardscript.nodes）

lesson = compile(text_or_script, kernel, anchors=None, *,
                 problem_text=None,        # 规则 2 的「题目原文」；缺省用 anchors 里的行文本
                 materials=None,           # {别名: contracts.Material}，覆盖自动生成的 Material
                 strict_checks=True)       # False：check 不一致降为 warnings（以内核值为准）
# -> contracts.Lesson（未烘焙：audio=None, dur=0, timing="interp", times=[], 各 op 的 t=dur=0）
out = compile_detailed(…同上…)             # Compiled(lesson, results{图名: KernelResult}, diags[警告])

lesson = bake(lesson, tts=None, *, audio=None)
#   tts:   {utt_id: contracts.TtsResult | [TtsWord…]}；没有的句子走无声插值（timing="interp"）
#   audio: {utt_id: "audio/b3.u1.mp3"}；缺省时，带音频字节的 TtsResult 记为 audio/<utt_id>.mp3
utt = bake_utt(utt, words=None, *, dur=None, audio=None)   # 单句版

diags = lint(text, kernel, anchors=None, **同上)            # 不抛异常，返回全部错误与警告
```

- `kernel` 只需满足 `contracts.KernelPort`（`evaluate`、`holds`）。已用真内核（`kernel.Kernel`）跑通 p01、p02，结果除相机外与样例一致。
- `anchors`：一个 `AnchorIndex`，或按 `use` 顺序排的列表（元素可以是 `None`）。没有索引的材料，其动作（`mark D1…`、`view D1`）被丢弃并各记一条 warning，其余照常编译。
- 错误：`ScriptError.diags` 是 `[Diag(line, rule, msg, severity)]`，`rule` 为 1–6 或 `None`（语法、结构、内核）。`str(e)` 每行形如 `第24行 [规则1] 图 F 里没有点 X`，可直接发回模型修。所有错误一次报全。
- 警告进 `Lesson.warnings`（同样带行号）：规则 4 的 coarse 退化、`strict_checks=False` 下的 check 不一致、缺索引的材料动作、`!unsupported`、内核自己的 warnings。
- 修复循环的用法（规则 6）：先 `strict_checks=True` 编译；check 不一致修一次后仍不一致，就用 `strict_checks=False` 再编一次。

## 2 实现了什么

- **文法**（`grammar.lark`，LALR）：文件按行处理，行首词分派，结构化的部分（模型层语句、动作行的引用与选项、表达式）交给 Lark；模板、算子、动词、角色、样式都是白名单，任何东西都不求值。讲稿、标题、触发短语、`:=` 之后的内容是自由文本，只扫描 `@n` 和槽位。
- **模型层** → `Scene`，与 `p0x.scene.json` 相等。标量式原样写回（去空白，`^` 统一成 `**`）：`2*pi/3`、`sqrt(6)/3`、`(a**2)/3`。算式里只允许 `sqrt(…)`。
- **呈现层**：`stanza`、`qa`（`_fallback` 必有，`_filler` 可选；普通分支 1–3 句、至少一个触发短语、只许 pulse / mark / show / jot / meas）。
- **六条规则**（各有带行号的反例测试）：
  1. 图、点、线段（必须是棱或已声明的 `seg`）、`face` / `ang`、事实、断言、`:deg`（只用于角）、提示点、材料别名、锚点都要存在且类型相符；fig 块内「先定义后使用」也在这里查。
  2. 讲稿、`jot`、`meas` 的值里的阿拉伯数字必须出现在题目原文里（按整个数字比较，NFKC 后）；点名里的数字（`A1`、`A_1`、`A_{1}`）不算；`eq` 放行；模板（`solid` 行）里的数同样要在原文里。
  3. `mark F.rt/eq/par(…)`、四点以上的 `face(…)` 先问 `kernel.holds`，只有 `True` 放行；`{?F.c}` 的断言必须是 `proved`。
  4. 引文在该行内去空白、NFKC 后精确匹配，取第一次出现；匹配不上 → `style:"bar"`、整行四边形、`src:"q1.L2"`、`coarse:true`，并记 warning。不折叠大小写，不做模糊匹配。
  5. `$…$`、`eq`、`meas` 的值里不许有中文（含全角标点）；`$` 不成对也报错。
  6. 每个 `ask` 至少被槽位、别的 `ask` / `prove` / `check` 引用一次；`check` 不一致按 `strict_checks` 报错或记 warning。
- **bake**：有词表时用 `difflib` 把词序列对到 `say` 上（忽略标点、空白、大小写、全半角；对不上的词跳过），op 的 `t` 取第一个盖过 `at` 的词的 `t0`（`at == 0` 就是第一个词的 `t0`）；对上的字符不足一半就退回插值。没有词表时按 WP0 §7 的算法插值；只有音频时长时把插值时间轴拉伸到该时长。`dur` 的夹取区间同 WP0 §7（`text` 按写出来的字形数算；`text`、`math` 最晚在句末后 350 毫秒结束）。已用真实 edge-tts 词表试过 4 句，覆盖率都是 100%。

## 3 给其他包

- **WP1**：编译器发给 `holds` 的 `Call`：`rt(X,V,Y)` → `perp("VX","VY")`；`par(AB,CD)` → `parallel("AB","CD")`；`eq(AB,CD)` → `eq(len(A,B), len(C,D))`；多点面 → `coplanar("B","C","C1","B1")`。`evaluate` 抛的任何异常都转成一条诊断，行号取异常的 `.line`，没有就用 `fig` 行。
- **WP3**：`mat.mark.quads` 是沿行方向的包围框（与 `ingest.resolve` 同一算法），和样例里的数相差不到 0.002。没有引文的 `mark D1.q1.L2 ring` 标整行（`coarse:false`）；锚点可以是题块或题图（`mark D1.q1.fig1 frame`）。`view D1` 不带 `focus` 时 `quad` 是整页。coarse 的标注 `style` 一律是 `bar`。
- **WP4**：`src`、`coarse`、空引文的语义与 `ingest.resolve` 一致。编译器另外支持「锚点是题块」：在块内逐行找，第一行命中为准。
- **WP6**：`toolchain.py` 里的调用方式与本包一致，`services/tutor/tests/prep/test_integration.py` 实跑 5 通过。未烘焙的 Lesson 也能通过契约校验，但 `dur=0`，播放前必须 `bake`。

## 4 与文档的出入

- 规则 2 也检查 `meas` 的字面值和 `solid` 行的数（MVP-ARCH 只点名讲稿和 `jot`）。
- 没有引文匹配上时 `style` 改写成 `bar`（脚本写的样式不保留）。
- `Op.id` 的序号按**实际输出**的 op 连续编号（被丢弃的材料动作不占号）。
- 模型层语句行尾允许 ` # 注释`；呈现层只有整行注释。

## 5 验收（实际结果）

```
UV_PROJECT_ENVIRONMENT=$HOME/.venvs/live-tutor-main uv run --no-sync --package boardscript pytest packages/board-script -q
scripts/py pytest packages/board-script -q          # 等价
```

96 通过（约 1.7 秒）。其中：p01、p02 编译后烘焙与 `p0x.lesson.json` 相等（引文四边形按 0.002 容差比）；`b3.u1` 的 `at` 为 15、21、41；六条规则各有反例且带行号；引文不匹配退为 coarse；问答分支编进 `Lesson.qas`（当时 6 条 + `_fallback` + `_filler`；现在 p01 13 条、p02 11 条，见 FIX1）；真内核一遍（`kernel` 包不可用时自动 skip）。

## 6 已知缺口

- 引文只在单行内匹配，不跨行；同一行出现多次时只取第一次。
- 中文数词不查（按 MVP-ARCH）；`jot` 里的 `^2`、`90^\circ` 这类字面数字会被规则 2 拦下，推导请写进 `eq`。
- 没有「临场回答片段」的单独编译入口（§9 下用不到）；将来接模型时可在 `_Compiler` 上加一个只编译几句 `>` 的入口。
- 模板参数的个数与搭配（如 `pyramid` 必须有 `apex`）不在编译器里查，交给内核报错。
- 多个 `fig`、多份材料的路径有代码，没有专门的测试。
