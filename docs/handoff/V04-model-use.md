# V04-model-use 交接：真正的 ModelPort、未知题目的两步备课、临场回答

2026-12-10。规格见 [`docs/V04-ARCH.md`](../V04-ARCH.md) §4，分工见 [`V04-DESIGN.md`](V04-DESIGN.md) §4.2。本包没有执行任何 git 写操作，没有用任何密钥，没有装依赖，也没有起常驻服务。测试里的模拟服务由 pytest 起停，端口由系统分配。

## 1 做了什么

| 文件 | 内容 |
|---|---|
| `tutor/modelport/provider.py` | `ProviderModel(hub, cache_dir=None)`：按 `REQUEST_ROLE` 映射角色，每次调用都 `hub.resolve`（设置页一改，下一次请求就生效）；没有模型时抛 `ModelNotConfigured`；`ProviderError` 原样往上抛。回答缓存在 `<data>/cache/model/<sha256(连接:模型 + 提示词版本 + 请求)>.txt`，`live`、带图片的请求、空回答和非 `stop` 结束的回答都不缓存。`ReplayFirst(replay, provider)`：只要是同一道样例题且有手写脚本就重放；否则有 `lesson_writer` 时交给模型，没有时仍由 `ReplayModel` 回答，所以 v0.3 的拒绝原话（「很像但不是同一道题」「未配置大模型」）一字不差。`pick(problem, hint)` 供流水线选写稿人。`STUB = False`。 |
| `tutor/prep/generate.py`（新） | 两步备课（§4.3）。第一步 `fig@v1` 只要 `lesson`/`use`/`fig`，在后面拼一个临时的呈现层后编译，只保留关于 fig 块的诊断，内核结果用来出事实表。第二步 `script@v1` 给出事实表、实体清单和通过检查的模型层，要 `stanza`/`qa`。模型如果连 fig 也重写了，就整份照收。每步最多修复 3 轮（共 4 次回答），最后一次对 `check` 宽松。`PrepProgress` 依次是 `fig/script`（status `model`）、`compile`（status `script`）、`repair`（attempt 从 2 开始，`detail` 是第一条诊断，引号里的内容和从题目连续抄来的 6 个字以上都换成「…」，不超过 200 字）、`tts`。另有 `vision` 读题图，失败就跳过，读出的内容只作提示，锚点仍以 OCR 索引为准。 |
| `tutor/prep/pipeline.py` | 用 `writer_of`（`ReplayFirst.pick`）选写稿人：带 `two_step` 的模型走 `generate.write_unknown`，重放和 `FakeModel` 仍走 v0.3 的单次请求，原有测试不受影响。每个状态都带 `LessonState.model`。`ProviderError` 按 §2.7 映射成 `model_auth` / `model_rate_limited` / `model_timeout` / `model_unreachable` / `model_error`，`message` 只用 `e.public`。`PrepDeps` 加了 `package_meta`（写 `material.json`、`meta.json`）和 `examples_dir`。 |
| `tutor/prep/wiring.py` | `default_deps` 改为 `ReplayFirst(ReplayModel, ProviderModel(hub, cache))`，`package_meta=True`。`RoleTts` 每一句都先找 hub 的 tts 角色，没有就用 `LT_TTS`（edge / silent），并走磁盘缓存。`hub=None` 时用 `settings` 新建一个 hub，这样 `tutor-prep` 也能用上配置好的模型。CLI 传了 `--tts` 时强制用那个引擎。 |
| `tutor/prep/toolchain.py` | `MemoKernel`：按场景 JSON 缓存 `evaluate` 的结果（LRU 64，返回深拷贝），`holds` 不缓存，直接转给内核。`BoardScriptToolchain.evaluate_figs(src)`。`load_toolchain(memo=True)`。 |
| `tutor/prep/prompts/__init__.py`、`{fig,script,repair,live,vision}.v1.md` | 提示词加载器：文件头里的 `inputs` 必须和正文的 `{{占位}}` 一一对应，`render` 时缺了或多了都报错。速查表由 `boardscript.parser` 的白名单生成。按图的种类挑例子：solid3d 用 p01，plot2d 用 p03，chem 用 p04，pedigree 用 p05，mol3d 用 p06；第一步还不知道种类时按关键词猜。硬规则 `RULES` 是 MVP-ARCH §4.1 六条的中文写法。 |
| `tutor/live/chain.py` | `LiveBrain`：命中分支就播分支；落空且 `answerer` 有模型时，`match` 返回 `"_live"`，由 `LiveAnswerer` 回答；否则播 `_fallback`。`name` 为 `"replay"` 或 `"replay+<连接>:<模型>"`。有回答模型时，构造时在线程里先编译一遍课程预热。任何失败都会补播课程的 `_fallback`。日志只记轮次、模型、句数和原因码。`STUB = False`。 |
| `tutor/live/answerer.py`（新） | 读课程包（`script.bs`、`kernel.json`、`material.json`；没有 `material.json` 的旧包从课程的材料推：照片用金样锚点，打字的题用文字材料）。用 `live@v1` 组提示词，流式读取，后台任务一边读模型一边编译。逐句处理：净化只认 `> ` 行和 `@n pulse/mark/show/jot/meas/grid` 行，其余任何一行都作废整段；`!fallback` 表示模型主动放弃；每句不超过 120 字，最多 3 句。然后拼成 `qa live<轮次>`，用 `strict=False` 编译整份脚本（`check` 只关乎 fig，对回答的规则没有影响）。只有动作行出错时去掉动作重编一次；讲稿有错，或落在拼接行上的 `[规则2]` 错误或警告，都按失败处理。接着合成语音（hub 的 tts，没有就用构造时给的引擎，再没有就无声），用 `bake_utt` 烘焙，音频放进 `SessionClips`。一行以 `>` 开头的文字刚出现时，就把上一句交出去，所以第一句不用等整段写完。 |
| `tutor/live/board.py`（新） | 事实表（槽位、读法、LaTeX、断言状态）、实体清单（按五种图分别列）、`ScriptView`（被打断的段落，标出播到哪一句；板面上已有的 show/jot/meas/eq/grid/mark；分支说过的话）。兼容两种 `kernel.json` 格式。 |
| 测试（新） | `tests/prep/test_model_use_prep.py`（24 条）、`test_model_use_live.py`（23 条）、`test_model_use_e2e.py`（3 条） |

DeepTutor：本包没有抄 DeepTutor 的代码（provider 内核归 providers 包，提示词是自己写的），所以 `THIRD_PARTY_NOTICES.md` 不用为本包加行。

## 2 验收和测试（实际跑过的）

```
scripts/py pytest services/tutor/tests/prep/test_v04_model_use.py -q      # 8 passed, 1 failed（见 §3.1）
scripts/py pytest services/tutor/tests/prep/test_model_use_*.py -q        # 50 passed
scripts/py pytest services/tutor/tests -q                                 # 1764 passed, 2 skipped, 2 failed（§3.1 那条 + voice 包的 1 条）
pnpm test                                                                 # 失败：名表 1 处（web-settings 的交接文档）、上面两条
scripts/py tutor-prep p01 --tts silent --data <临时目录>                     # ready；包里有 material.json、meta.json（model: replay）
scripts/py tutor-prep p07 --tts silent --data <临时目录>                     # exit 1，model_not_configured，v0.3 原话
```

自己写的测试覆盖了这些情况：

- 净化器挡住 `qa`/`stanza`/`fig`/散文/`view`。
- 关系标记被内核否定时只去掉动作。
- 第二句数字不对时，前一句已经发出，再补 `_fallback`。
- 汉字数词「七」对不上内核的值时降级；「三分之二倍根号六」对得上就放行。
- `!fallback`、空回答、超过 3 句、超过 120 字。
- 流中途出错（前一句已经发出）；首行超时。
- 第一句在模型写完之前就发出（流被事件卡住时验证）。
- `SessionClips` 里的音频和 `timing="tts"`；没有 tts 角色时用备用引擎。
- 第二轮的提示词里有上一轮的问答、板面和当前段。
- `name`/`match` 跟着 answerer 角色变。
- 没有 `material.json` 时用金样锚点（`mat.mark` 不是 coarse）。
- 两步备课的进度序列、`meta.json`、`material.json`。
- 永远编译不过时 4 次后报 `script_error`。
- 只修第二步。
- 9 种 `ProviderError` 码映射到对应的 `reason`。
- 模型卡住时报 `model_timeout`。
- 缓存键（标签、提示词版本、模型；live 不缓存）。
- `ReplayFirst` 的路由（p07 有题目没脚本，交给模型）。
- 读题图只作提示，读题图失败就跳过。

**端到端，一道新题**（正方体 A1C 与底面所成角的正切，不在 fixtures 里，题目在测试文件里，用真编译器和真内核）：

- 第一步第一次写了不存在的点 `Z`，修一次通过；第二步第一次写了来路不明的数 `2.83`，修一次通过。最后课程 `ready`，`t = sqrt(2)/2` 念作「二分之根号二」。
- 然后在这份课程包上问一个匹配不到的问题，拿到模型的临场回答。
- 这条测试跑了两遍：一遍用 `FakeHub`，一遍用**真 `ProviderHub` 加协议模拟服务**。后一遍里，lesson_writer 走 Anthropic 线路（4 次 `/v1/messages`），answerer 走 OpenAI 兼容线路的流式接口，tts 用 `tts-1` 的 `/audio/speech`，课程每一句都配了音，临场回答的音频也进了 `SessionClips`。模拟服务的日志里没有密钥。

**p01 拼接编译的耗时**（V04-ARCH §10 要求量）：

- 预热之后每句 4.9–5.5 ms（156 行的脚本，`test_compile_time_of_one_spliced_sentence -s` 会打印出来）。
- 进程里第一次编译约 110 ms，包括内核求解 p01；`LiveBrain` 在会话开始时就在线程里预热。
- 端到端延迟主要取决于模型第一句的生成时间和 TTS，没有拿真实服务量过。

## 3 要负责人处理的

1. **验收测试 `test_an_untraceable_number_downgrades_to_the_fallback` 本身有问题**：问题「BE到底多长呀能不能再说」命中了 p01 的 `q4`（trigger，0.714），模型根本不会被调用，播出来的是 q4，而 `test_a_hit_never_calls_the_model` 要求的正是命中就不调模型。建议把问题换成一句匹配不到的，比如同一文件里用过的「这条高为什么在三角形外面不会出现」。`test_model_use_live.py::test_the_same_question_as_the_acceptance_test_but_one_that_misses` 就是这条测试换了问题之后的写法，已经通过。测试文件没有改。
2. **`app.py`**：`brain_factory(..., tts=...)` 现在默认是 `"auto"`，第一次需要时按环境变量（`LT_TTS`、`LT_TTS_VOICE`、`LT_DATA_DIR`）造 v0.3 的引擎，而不是按 `create_app(settings)` 传进来的 `settings`。建议在 `app.py` 里显式传 `tts=load_tts(settings.tts, settings.tts_voice, settings.data_dir / "cache" / "tts")`。只有「配了 answerer、没配 tts」的时候才会用到它。
3. **名表**：`docs/handoff/V04-web-settings.md:80` 有一个名表里的词，`pnpm test` 和 `test_name_guard` 因此失败（不归本包）。本包原来把「照片读出的提示」起名为同一个词，已经改成 `reading`。
4. `tests/voice/test_v04_voice.py::test_alignment_failure_or_mismatch_leaves_words_empty` 失败，归 voice 包。
5. `tutor/prep/cli.py` 不归本包。它的说明和 `--adapter` 还写着「只有 replay」，其实 `default_deps` 已经接上了 hub，配置了 lesson_writer 后，`tutor-prep` 遇到未知题目会调用模型。可以考虑改一下帮助文字。另外，在设了 `LT_*` 环境变量连接的机器上，`test_cli.py` 里的 p07 会真的去调模型。

## 4 和规格不一样的地方（有意为之）

- **新包才写 `material.json` / `meta.json`**：由 `PrepDeps.package_meta` 控制，`default_deps`（app、CLI）打开，测试夹具 `deps` 不打开。这是因为 `test_pipeline.py` 断言了课程包里恰好有四个文件。v0.3 留下的包（没有 `material.json`）在临场回答时从课程本身推出材料。
- **临场编译用 `strict=False`**：它只影响 fig 块里的 `check`。模型写的课如果是在最后一次宽松编译时才通过的，严格模式永远编不过；对回答本身的规则（实体、关系、数字、公式、动词）没有影响。
- **降级播的是课程自己的 `_fallback`**，没有另写一句「再算一下」之类的话。模型写的课程，`_fallback` 是模型按提示词写的；手写的六节课仍是原来那句。
- **动作动词多放了 `grid`**：编译器的 `QA_VERBS` 本来就允许，系谱题的问答分支会用到。
- **`repair@v1` 是用户消息的模板**，系统提示沿用那一步自己的；请求的 `prompt` 记作 `repair@v1+fig@v1`。修复时只带「第一次的问题 + 上一次的回答 + 诊断和带行号的编译稿」，不把每一轮都累积进去。
- **v0.3 的单次请求流程保留**：`MAX_REPAIRS = 2`，给 `ReplayModel` / `FakeModel` 用。模型走两步，每步 3 轮（`generate.MAX_FIXES`）。
- `LiveBrain` 多了两个关键字参数 `tts=`、`answerer=`，`brain_factory` 多了 `tts=`，原有的签名都没有变。

## 5 缺口

- 没有调用过任何真实模型。两份写稿提示词能不能让真实模型写出编译得过的脚本，完全没有验证过；只用脚本化的回答测了修复循环。六节手写课的语法和规则对模型来说负担很重，3 轮修复可能不够（V04-ARCH §10）。
- 临场回答的提示词每次都带呈现层速查表、模型层、事实表、实体、当前段和板面。量过 p01：系统提示 2718 字，用户消息 1070 字。系统提示在同一节课里不变，但没有接提示缓存。真实服务首句 4 秒内的延迟目标也没有量过。
- 一句里讲稿和动作都错时，只会先试「去掉动作」，失败就整句放弃，不会让模型重写（临场没有修复轮）。
- 只有 `!unsupported` 的课（模型层表达不了的题）能编译，课里不带图；没有专门测过。
- `vision` 只读前两页，只用 PNG / JPEG。
- 回答缓存不会自动清理。
- 系谱题的「自由组合」（p07，两对基因）内核不支持。这道题会走到模型那里，但写不出能编译的模型层，最后报 `script_error`。要内核加双基因才行，不归本包。
