# live-tutor：实时讲题导师（v0.3）

上传一道高考题，AI 老师出声讲解：左边是原题，讲到哪句就在哪句上划线、画圈；右边白板逐字写推导，并按题型画图：立体几何是可以拖动旋转的三维图（虚实线、辅助线、直角与角弧、度量值），函数题是逐段画出的函数图像（单调区间色带、极值点、切线、导数正负表），氧化还原题是配平中的方程式（化合价、逐个出现的系数、双线桥和单线桥），遗传题是逐代画出的系谱图（基因型标在每个人下面，旁边列棋盘格），物质结构题是可以拖动旋转的球棍模型（孤电子对、价层电子对的四面体、键角）。听不懂随时打断提问，答完从被打断那句的句首接着讲。

**没有接入大模型，也没有下载任何模型权重。** 课程脚本是手写的（p01 四棱锥二面角、p02 直三棱柱线面角、p03 函数的单调性与最值、p04 氧化还原方程式配平、p05 遗传系谱与患病概率、p06 分子的空间结构与键角），其余环节都是真的：OCR 入库、脚本编译、内核求值（几何、函数、化学、遗传、分子结构五个模块，SymPy 和有理数精确计算）、edge-tts 配音、时间轴烘焙、浏览器播放、WebSocket 会话与打断。板书和讲稿里的每个数（导数、区间、最值、化合价、系数、电子数、基因型的概率、电子对数、键角）都由内核算出，脚本里不写；遗传方式、每一步推理和分子的形状是内核证过的断言，证不出来就编译不过。接上模型时只需要换一个适配器。

截图在 [`docs/demo/`](docs/demo/)：

| | |
|---|---|
| ![讲到哪句标到哪句](docs/demo/p01-1-material-marks.png) | ![打断提问](docs/demo/p01-4-answering.png) |
| ![函数图像：单调区间与极值点](docs/demo/p03-4-monotonic-intervals-and-extrema.png) | ![函数题讲完：闭区间上的最值](docs/demo/p03-6-done.png) |
| ![化合价与系数](docs/demo/p04-3-coefficients.png) | ![追问单线桥：画在双线桥上方](docs/demo/p04-4-answering-single-line-bridge.png) |
| ![系谱图：推出已知的基因型](docs/demo/p05-3-genotypes.png) | ![遗传题讲完：棋盘格与患病概率](docs/demo/p05-6-done.png) |
| ![问早了：回答把氨分子临时画出来](docs/demo/p06-3-answering-ammonia.png) | ![四个分子的键角](docs/demo/p06-6-done.png) |
| ![讲完](docs/demo/p01-6-done.png) | ![未配置模型](docs/demo/upload-4-unknown-photo-model-not-configured.png) |

## 运行

需要 Node 25 + pnpm 10、uv（Python 3.12）、本机的 Google Chrome。

```bash
pnpm bootstrap     # 只需一次：装依赖、生成契约、备好 p01 到 p06 六节课（联网配音，冷缓存时每节 20 到 50 秒）
pnpm dev           # 一条命令起三个进程：web 5273、tutor 7860、ingest 7862
```

打开 <http://127.0.0.1:5273/>：

- 点六张样例卡片之一听课（四棱锥二面角、直三棱柱线面角、函数的单调性与最值、氧化还原配平、遗传系谱与患病概率、分子的空间结构与键角）；也可以直接开 `/?lesson=p01` … `/?lesson=p06`。
- 按空格或「打断提问」暂停，说出或输入问题（p01「为什么角BED是平面角」「第二问没听懂」；p03「极大值和最大值不是一个东西吗」「增区间能用并集吗」；p04「盐酸为什么配十六」「那单线桥呢」；p05「三分之二是怎么来的」「Ⅱ-1为什么是aa」「生一个患病男孩的概率」；p06「氨气为什么是三角锥形」「为什么都是sp3杂化」「水的键角不是104.5度吗」）；输入框上方有三条示例问题可以直接点。p06 的模型可以用鼠标拖着转，双击复位。
- 人声自动打断默认关闭（外放时的回声消除还没有实测）。戴耳机时在地址后加 `&vad=1` 打开；加 `&mic=0` 则完全不用麦克风，只留按钮和打字。
- 在首页上传 `fixtures/golden/d1.png` … `d6.png`（或粘贴对应的题目文字）走一遍完整的备课流程。
- 上传别的题目：题目照常入库并显示，页面提示「还没有接入大模型」。只和样例差一个字母、一个数的题目也算别的题目（把 p05 的 `Aa` 改成 `aa`，答案就从 1/6 变成 1/3）：页面会说它和哪个样例很像、哪里不同，不会套用样例的讲解。

其他命令：

```bash
pnpm test                            # 名表检查 + 契约新鲜度 + 全部 pytest（两个环境）+ tsc + vitest
scripts/py python scripts/check-names.py   # 只跑名表检查（见 docs/MVP-ARCH.md §11）
pnpm test:e2e                        # Playwright（本机 Chrome），50 条；先 pnpm dev 并备好六节课才会跑端到端演示用例（否则依赖后端的 15 条 skip：demo.spec.ts 的 14 条和 lesson.spec.ts 的 1 条）
LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts   # 只有带这个变量才重写 docs/demo/*.png；再加 LT_DEMO_COLD=1 会先清空 TTS 缓存，才截得到「备课中」那张
scripts/py tutor-prep p01            # 重新备一节课 → data/lessons/p01/；--tts silent 生成无声版
scripts/py python fixtures/tools/check_reveals.py data/lessons/p05   # 检查一节备好的课：没有哪个数比念到它的那个词早出现
scripts/py python fixtures/tools/qa_heldout_report.py -v             # 问答匹配器在留出题集（fixtures/qa_heldout.json）上的命中率；只量不改
scripts/py pytest services/kernel -q # 在主环境里跑任意命令；ingest 环境用 scripts/py-ingest
```

注意：

- Python 虚拟环境在 `~/.venvs/live-tutor-{main,ingest}`，不在仓库里。一律通过 `scripts/py`、`scripts/py-ingest` 调用，或者自己设 `UV_PROJECT_ENVIRONMENT` 并加 `--no-sync`。
- edge-tts 是联网服务。连不上时课程照样生成：没有声音，时间轴按字数插值，播放器照常走。个别句子配音失败会重试两轮，仍不齐就整节课改为无声（不会出现半有声的课），`pnpm bootstrap` 结尾的 `== voicing` 会报出来；已配好的句子留在缓存里，重跑 `tutor-prep` 只补缺的。
- 语音提问用的是 Chrome 的 Web Speech API，麦克风音频会发到 Google 的识别服务；连不上时语音打断自动关闭，按钮和打字始终可用。按了「打断提问」却没听到声音时，页面会再听两次，然后提示改用打字，20 秒后自动接着讲。
- 讲题服务（tutor）中途断开时页面会说明，并改用课程包里的问答分支在本地回答；重新连上后自动切回。
- `data/` 不入库。换机器后重跑 `pnpm bootstrap`（或六条 `tutor-prep`）。
- 没有后端也能看：`/?lesson=golden-p01` … `golden-p06` 直接读 `fixtures/golden/`，无声。

## 现在能做什么

| 环节 | 状态 |
|---|---|
| 题目入库 | 照片或 PDF → 栅格化 → RapidOCR 逐字框 → 锚点索引、题块、题图区域；单栏版面 |
| 板演脚本 | 行式文本、无坐标；`fig <名> <种类>` 五种图（`solid3d`、`plot2d`、`chem`、`pedigree`、`mol3d`）各有自己的模型层语句；解析器 + 编译器 + 六条规则（实体存在、数字出处、关系先验证、引文精确匹配、公式内无中文、`ask` 必须被用到），报错带行号。备课时带字母或数字的引文对不上材料是错误（那说明讲稿写的不是这道题）；系谱图上个体下面、分子键角旁边的 `meas` 只能写这个个体、这个键角自己的槽位；一行板书或一句讲稿里用槽位写出的等式、不等式和「乘 / 加 / 除以…等于」会被算一遍（½(5 − 4×1) = 0、109°28′ < 107° 这样「数都对、式子不对」的行编译不过，接着上一行写的 `= …` 也查）。数字出处管到 `jot`、`eq` 和模型层语句：不在题目原文里的数只能写槽位；讲稿里写成汉字的数（「最大值是五」）对不上题目和内核的任何一个值时给警告 |
| 内核 | 精确计算（SymPy、有理数），按图的种类分五个模块。**几何**：棱锥、棱柱、长方体、正方体模板；中点、垂足、交点；长度、角、二面角、线面角、距离、面积、体积；垂直、平行、共面、相等的三值判定；相机选取。**函数**：白名单文法解析函数式（不 `eval`）；导函数、因式分解、零点、单调区间（中间只隔一个不变号的驻点的同向区间会并成一段）、闭区间最值及取到的点；恒正 / 恒负、单调、极值点的三值判定；窗口、刻度、曲线采样、导数正负表。**化学**：化学式解析（括号、电荷、结晶水）、化合价规则表（算出的化合价超出该元素可能的范围就报错）、零空间配平（原子和电荷定不下唯一配法时再加得失电子守恒）、得失电子与线桥（变价的原子分在几种物质里时不画那条线桥）、400 多种常见物质和离子的中文名。**遗传**：一对等位基因、五种遗传方式（常显、常隐、伴 X 显、伴 X 隐、伴 Y）；只凭系谱图推遗传方式（哪几种与图相容）；每个人基因型的后验概率和后代的概率（有理数枚举，不抽样；奠基者不设先验，答案取决于题目没给的基因型时报错）；棋盘格；「无中生有为隐性」这类带着图上证据的口诀读法；系谱图的布局。**分子结构**：AXₙ 型分子和离子的价层电子对数、孤电子对数、杂化类型、VSEPR 模型和空间结构、极性；中心原子能带哪些原子有一张表，第二周期的中心原子不超过四对电子，氢不超过四个（NF₅、OF₆、PH₅、OS₂、AlO₂⁻ 都报「不支持」）；理想构型的精确坐标；键角能算的算（109°28′ 来自 arccos(−1/3)），算不出的只查一张带出处的数据表（现在只有 NH₃、H₂O 两行），查不到就报错。五个模块都给出中文读法 |
| 配音与时间轴 | edge-tts 词级时间戳对齐到讲稿，每个板书动作落在念到的那个字上 |
| 播放器 | 自写 SVG 显示列表播放器：一只可听时钟，逐字板书、MathJax 公式（化学式用它自带的 mhchem）、材料上的手绘标注；图按种类走渲染器登记表：3D 图正交投影与解析虚实线，函数图像（曲线逐段画出、色带、切线、区间、刻度数字自动让开曲线和辅助线），化学方程式（系数出现时别的不挪位、化合价对准元素符号、线桥；一行排不下就折行，线桥走两行之间），遗传系谱图（方框、圆圈、菱形，逐代画出，基因型标在符号下面，图例），分子的球棍模型（正交投影的 SVG，原子、键和孤电子对的瓣一起按深度排序，键角弧、价层电子对的虚线框，可拖动旋转），逐格揭示的表格；跟着讲课滚动时，压在固定图块下面的那一行整行滚出去，不留半行；暂停、拖动、跳段都只是改时钟 |
| 打断与问答 | 空格 / 按钮打断（`?vad=1` 时另有页面内 VAD：Silero，失败退到能量门限，压低 → 暂停）；Web Speech 识别；服务端判回声；问题先和触发短语比字面（点到的线、角、第几问、函数值、物质、系谱图上的个体、基因型、杂化类型要对得上；系谱课里「Ⅱ-2 的父母」「Ⅱ-2 的妻子」按图读成那几个人，图上没有的（「Ⅰ-1 的父母」）谁也答不了，单说的「孩子」「父母」是问的对象，触发短语里没有它的分支不答；数字和汉字数词、化学式和中文名、`Ⅱ-2` 和「二代二号」、`Aa` 和「大 A 小 a」算同一个东西，`Aa`、`AA`、`aa` 是三个不同的东西），比不上再按每条分支讲的是什么来判（从触发短语和回答文字建的词表），命中就播放手写的问答分支（可闪动图上的线和角；问早了、要指的东西还没画出来时，回答期间临时画出来，答完消失），否则播 `_fallback`；答完回到被打断句的句首，没有打断任何一句（讲完以后、两句之间）就不重播；会话断线时退到本地回答 |
| 未知题目 | 入库、显示原题，课程状态 `failed / model_not_configured`，页面有明确提示 |

## 还是桩的部分

- **大模型**：只有 `ReplayModel` 和测试用的 `FakeModel`。`ReplayModel` 只在题目文字和样例相同（不计空格、全半角和句读；字母分大小写，数字、正负号、指数、括号都要一样）时重放 `fixtures/scripts/*.bs`，相像但不相同的题目一律按没有模型处理；所以重新拍的照片只要 OCR 错一个字就不会被认成样例。`claude-cli`、`anthropic`、`openai-compat` 适配器没有写，`config/models.toml` 里留了注释。没有提示词文件，备课只发一次「整份脚本」请求。
- **临场回答**：只有脚本里预制的问答分支（p01 有 13 条、p02 有 11 条、p03 有 13 条、p04 有 19 条、p05 有 18 条、p06 有 20 条，另加 `_fallback` 和 `_filler`），不会现场推理。匹配器是确定性的规则，不是模型：留出的 160 句问法（每节课 40 句，写的时候没看触发短语）经真实会话发一遍，153 句有分支能答的里第一次命中 121 句（79%；p01 30/38、p02 30/35、p03 31/40、p04 30/40），播错分支 2 句（都在 p03），其余落到 `_fallback`；匹配器定稿后另写的 60 句是 38/54（70%）、播错 1 句。评审前的匹配器在同一批题上是 104 句（68%）。细节和这组数字的局限见 [`docs/handoff/FIX2.md`](docs/handoff/FIX2.md) §3。**p05 / p06 没有干净的命中率**：这两节课的留出题和分支出自同一个人之手，多数就是触发短语本身（39 / 40 和 40 / 40 说明不了什么）；换了说法另写的 30 句确认题是 p05 5 / 15、p06 8 / 15，没有播错，其余落到 `_fallback`，而且其中 4 句是联调时看着改好的（见 [`docs/handoff/V03.md`](docs/handoff/V03.md) §5）。v0.3 评审另写了 90 句：修之前 p05 能答的 32 句里命中 13 句、p06 的 31 句里命中 17 句，播错 5 句；修之后是 21 句和 22 句，没有播错，但这 90 句是看着改的，同样不算干净的数（[`docs/handoff/FIX3.md`](docs/handoff/FIX3.md) §3）。也就是说新课上换一种说法多半答不上。
- **服务端 ASR**：只有 `AsrPort` 接口；sherpa-onnx / SenseVoice、Pipecat、WebRTC、`rtc` 音频路由都没有做。
- **学科范围**：立体几何的四种模板；一元函数的单调性与最值（验收范围是多项式，不含参数、分段函数、圆锥曲线）；一条「恰好一种元素被氧化、一种被还原」的反应的配平（歧化、归中、多种元素同时变价会在 `rxn` 那一行报「不支持」；配法不唯一的反应里，只有「靠得失电子守恒就能定下来」的那一类能配，如 KMnO₄ + H₂O₂ + H₂SO₄）。遗传：一对等位基因的系谱题（两对基因、连锁、致死、人群基因频率都不做；夫妻必须在同一代里相邻；真题里「题设只在图里」的系谱要先做题图解析，没有做，p05 材料上的图是照题意加画的）。物质结构：只收 AXₙ（一个中心原子、周围是同一种原子）；HCN、乙烯、乙炔、甲醛、带孤电子对的五对和六对（XeF₄、SF₄）都在 `mol` 那一行报「不支持」；有孤电子对的分子只有 NH₃、H₂O 有键角。
- 预制脚本按行号引用锚点，上传的照片要和 `d1.png` … `d6.png` 的分行一致才能通过编译。

已知问题：外放时的回声消除没有人工实测（`/aec-test` 页面已备好，结果应写入 `docs/AEC-RESULT.md`），所以人声打断默认关闭；真实扬声器出声只在自动化 Chrome 里验证到「音频已解码并按时钟调度」，请在普通 Chrome 里听一遍；板书换行偶尔把 `BD⊥` 和「平面 PAC」拆开；问答匹配不懂语义，没点名的问题（「为什么垂直」）、用了课里没出现过的词的问法和识别错字母的问题会落到 `_fallback`，两条分支讲得一样多的问题不猜，个别问法会播错分支（留出题集上 160 句里 2 句）；汉字数词的检查是启发式的，写错的数碰巧等于别的某个值时查不出来；折成两行的方程式，线桥只能走两行之间，和课本上的画法不一样；系谱内核把图上所有人的表现型都当条件，个别题（携带者已经生过正常孩子）算出来的数和常见答案不一样；键角的出处只写到书名和章，没有请化学老师核对；分子的图是理想构型（NH₃、H₂O 画成 109°28′ 的样子，数值以标注为准）；五配位、六配位的分子（PCl₅、SF₆）球大，转到哪个角度都有原子互相压着；立体图、函数图像上的 `meas` 还没有和它标的线段、点绑定（系谱图和分子图已经绑定）；会话不落盘（备课任务在 tutor 重启后会续跑）。

## 架构

```
浏览器（apps/web + packages/board-runtime）
  Player：可听时钟 → 显示列表 → SVG 板面 / 3D 图 / 材料标注        VoiceClient：VAD、Web Speech、/ws/session
        │ REST /api/*（Vite 代理）                                        │ WebSocket
tutor（services/tutor，7860）
  api      REST、SSE 备课进度、音频
  prep     材料 → ModelPort（ReplayModel）→ boardscript 编译 → kernel 求值 → TTS ×4 → bake → 课程包
  live     问答分支匹配（触发短语的字面 → 只点了第几问 → 每课词表上的覆盖度）
  voice    会话状态机、回声判定          tts  edge-tts / 无声回退
        │ 进程内 import                               │ HTTP
packages/board-script（解析、编译、烘焙）          ingest（services/ingest，7862）
services/kernel（几何 / 函数 / 化学 / 遗传 / 分子）  栅格化、OCR、锚点索引、引文定位
packages/contracts（pydantic 模型 → JSON Schema → TS 类型，跨包唯一的共享依赖）
```

数据流：题目 → `Scene` / `PlotScene` / `ChemScene` / `PedScene` / `MolScene`（脚本的模型层）→ `KernelResult`（图、事实、断言）→ `Lesson`（显示列表 JSON，客户端唯一读的东西）→ 浏览器按时钟渲染。客户端不做任何数学、化学和遗传学：曲线是内核采样好的折线，方程式的每一段、化合价、系数、线桥的起止原子，系谱图上每个人的位置和连线，分子里每个原子的坐标、键级、孤电子对的方向都由内核给，客户端只做投影、深度排序、坐标映射和排版。

| 目录 | 内容 |
|---|---|
| `packages/contracts` | 契约：`Lesson`、`Utt`、`Op`、`Scene`、`KernelResult`、`AnchorIndex`、会话消息、REST 模型 |
| `packages/board-script` | `.bs` 解析器、编译器（六条规则）、`bake` |
| `packages/board-runtime` | 无 React 的 TS 运行时：时钟、时间轴、版面、排版、`figs/`（按种类登记的图渲染器：solid3d、plot2d、chem、pedigree、mol3d，外加表格）、材料视图、播放器 |
| `services/kernel` | 内核：`engine.py`（几何，并按图的种类分派）、`func*.py`（函数）、`chem*.py`（化学）、`bio*.py`（遗传）、`mol*.py`（分子结构），可选调试 HTTP（7861） |
| `services/tutor` | 备课流水线、ModelPort、问答、REST、会话 WebSocket、TTS |
| `services/ingest` | 独立 uv 项目：图片 / PDF → 锚点索引 |
| `apps/web` | 页面：首页、课程页、`/aec-test`；`e2e/` 是 Playwright 用例 |
| `fixtures/` | 样题、手写脚本、题面图片与期望输出（`golden/`） |

## 文档

- [`docs/MVP-ARCH.md`](docs/MVP-ARCH.md)：MVP 架构。**§9「暂不配置模型」优先于其余部分。**
- [`docs/handoff/WP0.md`](docs/handoff/WP0.md)：契约、命令、脚本文法补充、相机与投影公式、无声时间轴算法。
- 各包的接口与已知缺口：[WP1 内核](docs/handoff/WP1.md)、[WP2 编译器](docs/handoff/WP2.md)、[WP3 运行时与页面](docs/handoff/WP3.md)、[WP4 入库](docs/handoff/WP4.md)、[WP5 语音与会话](docs/handoff/WP5.md)、[WP6 备课与 REST](docs/handoff/WP6.md)。
- [`docs/handoff/FIX1.md`](docs/handoff/FIX1.md)：v0.1 评审后的第一轮修复（14 条缺陷的处理结果、改名对照、实测数字）。与上面几份有出入时以它为准；细节另见 [WP7 联调](docs/handoff/WP7.md)、[WP8 备课与上传加固](docs/handoff/WP8-prep.md)。
- [`docs/V02-ARCH.md`](docs/V02-ARCH.md)：v0.2 的规格（图的种类、两套模型层语句、实体表、`fig.grid`、两个新内核模块、渲染器）。[`docs/handoff/V02.md`](docs/handoff/V02.md)：v0.2 联调结果、实测数字和缺口；各包细节见 [设计](docs/handoff/V02-DESIGN.md)、[函数内核](docs/handoff/V02-kernel-func.md)、[化学内核](docs/handoff/V02-kernel-chem.md)、[编译器](docs/handoff/V02-compiler.md)、[运行时](docs/handoff/V02-runtime.md)。
- [`docs/handoff/FIX2.md`](docs/handoff/FIX2.md)：v0.2 评审后的修复与联调（15 条缺陷的处理结果、匹配器的新规则和留出题集上的实测、内核与编译规则的变化、缺口）。**与 v0.2 的其他文档有出入时以它为准**；课程脚本、运行时和页面这一块的细节另见 [`docs/handoff/V02-FIX-runtime.md`](docs/handoff/V02-FIX-runtime.md)。
- [`docs/V03-ARCH.md`](docs/V03-ARCH.md)：v0.3 的规格（`pedigree` 和 `mol3d` 两种图：模型层语句、内核的推断与读法、契约、渲染器、匹配器的新名字）。[`docs/handoff/V03.md`](docs/handoff/V03.md)：v0.3 联调结果、截图里看到并改掉的问题、留出题集的实测和缺口，**与 v0.3 的其他文档有出入时以它为准**；各包细节见 [设计](docs/handoff/V03-DESIGN.md)、[遗传内核](docs/handoff/V03-kernel-bio.md)、[分子内核](docs/handoff/V03-kernel-mol.md)、[编译器](docs/handoff/V03-compiler.md)、[运行时](docs/handoff/V03-runtime.md)。
- [`docs/handoff/FIX3.md`](docs/handoff/FIX3.md)：v0.3 评审后的修复（13 条缺陷的处理结果：相像的题目不再套用样例、匹配器的三条新规则、编译器的 `meas` 绑定和算式检查、分子内核的限制、渲染上的五处），实测数字和缺口。**与 v0.3 的其他文档有出入时以它为准。**
- [`docs/GITHUB-SURVEY.md`](docs/GITHUB-SURVEY.md)：组件选型调研。

## 许可与第三方

网页端只用宽松许可的库：MathJax（Apache-2.0；v0.2 打开了它自带的 mhchem 扩展，扩展用的 `mhchemparser` 4.2.1 也是 Apache-2.0，随 MathJax 已装，v0.2 和 v0.3 都没有新增依赖）、rough.js（MIT）、霞鹜文楷（OFL-1.1）、React、Vite、`@ricky0123/vad-web`（ISC，自带 Silero VAD）。服务端：FastAPI、SymPy、Lark、RapidOCR、pypdfium2；edge-tts 是 LGPL-3，只在服务端原样使用，且调用的是非官方接口，仅供开发。v0.3 的系谱图和球棍模型是自己写的 SVG 渲染器：pedigreejs 是 GPL-3，不能用，也没有用；three.js（MIT）、3Dmol.js（BSD-3）、RDKit（BSD-3）评估过，没有采用（理由见 [`docs/V03-ARCH.md`](docs/V03-ARCH.md) §8）。
