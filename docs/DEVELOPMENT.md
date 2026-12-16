# 开发说明

本地开发时用得到的东西：页面上能点什么、各条命令、架构和目录。安装和部署见 [DEPLOY.md](DEPLOY.md)。这里的内容大多是从原 README 的「运行」「架构」两节搬过来的，带版本号的说法（「v0.7 起」之类）是当时写下的，版本历史见 [HISTORY.md](HISTORY.md)。

## 页面与操作

`pnpm bootstrap`、`pnpm dev` 之后打开 <http://127.0.0.1:5273/>：

- 首页是聊天客户端：左栏是会话列表（新建、搜索、重命名、置顶、删除，底部是「模型设置」），新会话页的输入框下面有十张样例小卡片。点六张模板题样例之一听课（四棱锥二面角、直三棱柱线面角、函数的单调性与最值、氧化还原配平、遗传系谱与患病概率、分子的空间结构与键角）；也可以直接开 `/?lesson=p01` … `/?lesson=p06`（单独的课程页，和以前一样从读题段开始）。v0.5 另有两张通用档的样例卡片（等差数列 p08、一元二次不等式 p09，手写脚本、真编译器和核验层编出来的无声课 `golden-p08` / `golden-p09`）；v0.8 加两张：平面几何 p10（三角形的高与外接圆）和物理 p11（竖直上抛，带单位），`scripts/py tutor-prep p10 --tts silent`（p11 同）备好后走讲题服务，否则打开无声的 `golden-p10` / `golden-p11`。
- 按空格或「打断提问」暂停，说出或输入问题（p01「为什么角BED是平面角」「第二问没听懂」；p03「极大值和最大值不是一个东西吗」「增区间能用并集吗」；p04「盐酸为什么配十六」「那单线桥呢」；p05「三分之二是怎么来的」「Ⅱ-1为什么是aa」「生一个患病男孩的概率」；p06「氨气为什么是三角锥形」「为什么都是sp3杂化」「水的键角不是104.5度吗」）；输入框上方有三条示例问题可以直接点。p06 的模型可以用鼠标拖着转，双击复位。
- 人声自动打断默认关闭（外放时的回声消除还没有实测，见 [`docs/AEC-RESULT.md`](AEC-RESULT.md)）。戴耳机时在地址后加 `&vad=1` 打开；加 `&mic=0` 则完全不用麦克风，只留按钮和打字；`&uplink=0` 退回 v0.6 的采集（检测器 + 录一句）。v0.7 起麦克风在课页常开：自动打断关着时，按空格 / 「打断提问」后直接说，提问时（poll）不用按键直接说答案。底部操作坞的麦克风键或 `M` 静音（只停上行，不关设备）。
- v0.8：右上角菜单里选颜色（跟随系统 / 浅色 / 深色，存在本机 `lt.pref.theme`）。带参数的函数图下面有滑块，拖动只在页面里换曲线（样例：`/?lesson=golden-s08`）。板面是可移动的画布：板书按栏往右排，镜头自动跟着写；拖动平移，ctrl/⌘ + 滚轮或触控板双指缩放，方向键平移、`+` / `-` 缩放、`0` 看全图；一动手就停止跟随，点「回到书写处」接着跟，「全图」看已写的全部。设置页「每件事用哪个模型」把 `tts` 指到 OpenAI 兼容的语音模型时，现场回答边合成边播（`&stream=0` 关掉，退回整句音频文件）；edge-tts 只出 MP3，仍是整句。设置页的「示意插图」开关缺省关。
- 外放回声实测页：<http://127.0.0.1:5273/aec-test>（两台笔记本外放各测一遍，步骤和结果表在 [`docs/AEC-RESULT.md`](AEC-RESULT.md)；测出来之前 `vad` 不改默认）。
- 在首页的输入框上传 `fixtures/golden/d1.png` … `d6.png`（照片 / PDF 按钮，或粘贴对应的题目文字），按回车或「开始备课」走一遍完整的备课流程：地址变成 `/?s=<会话 id>`，左栏多一个「备课中」的会话，会话里的课程卡片列出已经走过的备课步骤；这时可以去看别的会话或再发一道题，备好了左栏标「可以听了」、标签页标题前加 `(n)`，点卡片上的「开始听课」开讲。课堂开着时，输入框就是课堂的提问框，打字的问答存进会话。
- 题库（v0.9）：左栏「新建」下面的「题库」，或直接开 <http://127.0.0.1:5273/library>（卷视图 `/library/<卷 id>`，`?q=<题 id>` 打开一道题的课堂面板，`?find=…` 是搜索与筛选，可以存书签）。拖进 `fixtures/papers/.gen/` 里生成的样卷（`scripts/py-ingest python fixtures/tools/make_papers.py`，见 [`fixtures/papers/README.md`](../fixtures/papers/README.md)）试导入；`s07-replay-math` 里有 p01 的原题，点开它走样例重放，不调模型。v0.9c：卷视图「校对切分」进校对模式（`←` `→` 换页，`J` `K` 换题，`↑` `↓` 选行（Shift 扩选），`M` 与下一题合并，`S` 从选中行拆开，`A` 标答案，`I` 忽略，`R` 拖框涂掉，`⌘Z` 撤销，`Esc` 退出；每个操作立刻存成一个修订，「保存」确认看过的页并退出；「让模型再切一次」要配 `vision` 模型）；`s13-messy` 是故意编号混乱、低置信的样卷，用来试校对和模型辅助切题（模拟场景 `paper_split`、`paper_split_bad`、`paper_tag`，见 `tutor/testing/scenarios_v09.py`）。有卷面答案的题备好课后，题目行上一致的打 ✓、不一致的标「与卷面答案不一致」，详情抽屉里同样显示（`questions.answer_check`，`tutor/library/answers.py`：以课的结论行为准）。
- 上传别的题目：没有配置写课模型时，题目照常入库并显示，课程卡片显示「还没有接入大模型」和去设置页的链接；配置了以后由模型备课（卡片上显示第几步、第几轮修复）。只和样例差一个字母、一个数的题目也算别的题目（把 p05 的 `Aa` 改成 `aa`，答案就从 1/6 变成 1/3）：页面会说它和哪个样例很像、哪里不同，不会套用样例的讲解。

## 其他命令

```bash
pnpm test                            # 名表检查 + 契约新鲜度 + 精确档金样（p01–p06 与 v0.6 时间基线逐字节比）+ p08/p09、p10/s08、p11 金样新鲜度 + 全部 pytest（两个环境，含 v0.5 的 12 道评测题）+ tsc + vitest
scripts/py python scripts/check-names.py   # 只跑名表检查（见 docs/MVP-ARCH.md §11）
pnpm test:e2e                        # Playwright（本机 Chrome），112 条（v0.8 的真栈用例要先 scripts/py tutor-prep p10 --tts silent、p11 同；v0.6 的验收 10 和 v0.7 的流式识别要先 scripts/py tutor-prep p03-poll --tts silent；v0.7 的假麦克风放 fixtures/audio 里本机 say 合成的成人语音，这些片段不入库，测试前自动在本机生成，只能在 macOS 上生成）；依赖后端的用例要先 pnpm dev 并备好六节课，模型流程（v04-flow.spec.ts、v05-general.spec.ts 的验收 10、settings.spec.ts 的真后端那条）还要先起协议模拟服务 --scenario cube,series,live_draw（见下；v11-draw.spec.ts 要 live_draw），否则这些用例 skip
# 另起一套自己的栈跑 e2e（不碰开发用的 5273 / 7860 / 7862 和 data/）：临时数据目录 + 另外的端口
#   LT_DATA_DIR=/tmp/lt-e2e LT_TTS=silent scripts/py-ingest uvicorn ingest.app:app --port 7962
#   LT_DATA_DIR=/tmp/lt-e2e LT_TTS=silent LT_INGEST_URL=http://127.0.0.1:7962 scripts/py uvicorn tutor.app:app --port 7960
#   LT_WEB_PORT=5373 LT_TUTOR_URL=http://127.0.0.1:7960 pnpm --filter web exec vite --bypass-lock
#   LT_E2E_BASE_URL=http://127.0.0.1:5373 pnpm --filter web exec playwright test library library-b library-review chat
#   （要先 LT_DATA_DIR=/tmp/lt-e2e scripts/py tutor-prep p01 --tts silent 备好样例课，p02–p06 同）
scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario cube,series,live_draw   # 协议模拟服务：同时扮演 Anthropic 和 OpenAI 兼容厂商，密钥只认 lt-mock-key；场景可以逗号连写，按题目原文分派（v0.5 的场景见 tutor/testing/scenarios_v05.py；v0.9c 的切题 / 打标场景 paper_split、paper_split_bad、paper_tag 按提示词分派，见 scenarios_v09.py）
scripts/py python fixtures/tools/golden_check.py check      # 精确档回归：p01–p06 与 v0.6 时间基线逐字节相同；--mask-timing 去掉 Op.t / Op.dur 后与 v0.4 基线比（内容不变）；timing-diff 列出每个动作的时间变化
scripts/py python fixtures/tools/vet_report.py run          # v0.5 评测：12 道通用档题过真实备课管道，统计已核验 / 未核验和讲稿里每个数的来路
scripts/py python fixtures/tools/eval_run.py                # v0.8 评测：12 道题经 ProviderHub 对着进程内的 provider_mock 跑（--mock，缺省，进 CI）；--real 用你在设置页配的模型手动跑，结果写 .results/eval-<日期>.json（不入库），只有数字和原因码
scripts/py python fixtures/tools/build_golden_v08.py        # 重编 p10（plane2d）和联调样例 s08（滑块 + 插图失败卡）的无声金样；build_golden_p11.py 重编 p11；--check 只比较
scripts/py python fixtures/tools/build_golden_v05.py        # 重编 p08 / p09 的无声金样（--check 只比较）
LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts   # 只有带这个变量才重写 docs/demo/*.png；再加 LT_DEMO_COLD=1 会先清空 TTS 缓存，才截得到「备课中」那张
scripts/py python -m tutor.library reindex          # 题库：重建派生表（元数据、规则 / 题目卡标签、题键 / MinHash / 相似题、全文索引）；--fts 只重建索引，--check 只报告不一致；stats 只打计数；--data-dir 指别的数据目录
scripts/py python -m tutor.library export-truth <卷 id> [-o 文件] [--force]   # 把校对过的切分导出成 split_score.py 的标准答案（lt-paper-truth@1），缺省写 fixtures/papers/real/<卷 id>.truth.json（目录忽略全部文件，含题目文字，不入库）；没校对过的卷要 --force
scripts/py-ingest python fixtures/tools/split_score.py data/papers/<卷 id> --truth fixtures/papers/real/<卷 id>.truth.json   # 用导出的标准答案给后来的切分评分
scripts/py python fixtures/tools/library_scale.py --dir <临时目录>   # 题库规模测试：合成 5 万题、2000 份卷（只有元数据和文字，不跑 OCR），量卷列表首屏、搜索 p95、全量 reindex、库文件大小（约 1 分钟；不许写进 data/）
scripts/py tutor-prep p01            # 重新备一节课 → data/lessons/p01/；--tts silent 生成无声版；p03-poll 是 p03 的提问版（同一道题，脚本 fixtures/scripts/p03-poll.bs）
scripts/py python fixtures/tools/check_reveals.py data/lessons/p05   # 检查一节备好的课：没有哪个数比念到它的那个词早出现
scripts/py python fixtures/tools/qa_heldout_report.py -v             # 问答匹配器在留出题集（fixtures/qa_heldout.json）上的命中率；只量不改
scripts/py pytest services/kernel -q # 在主环境里跑任意命令；ingest 环境用 scripts/py-ingest
```

## 注意

- Python 虚拟环境在 `~/.venvs/live-tutor-{main,ingest}`，不在仓库里。一律通过 `scripts/py`、`scripts/py-ingest` 调用，或者自己设 `UV_PROJECT_ENVIRONMENT` 并加 `--no-sync`。
- edge-tts 是联网服务。连不上时课程照样生成：没有声音，时间轴按字数插值，播放器照常走。个别句子配音失败会重试两轮，仍不齐就整节课改为无声（不会出现半有声的课），`pnpm bootstrap` 结尾的 `== voicing` 会报出来；已配好的句子留在缓存里，重跑 `tutor-prep` 只补缺的。
- 没有设置语音识别模型时，语音提问用的是 Chrome 的 Web Speech API，麦克风音频会发到 Google 的识别服务；连不上时语音打断自动关闭，按钮和打字始终可用。设置了 `stt` 模型后，页面把门开着那段的声音（16 kHz PCM，只在内存里）经会话 WebSocket 发给 tutor，由 tutor 转给识别服务：v0.7 起优先流式（OpenAI 兼容连接的 `/realtime?intent=transcription`；百炼走它自己的实时接口），连接没有实时接口或中途出错就自动退回整句（`/audio/transcriptions`）并提示一次；地址加 `?asr=web` 仍用浏览器识别。**流式识别意味着门开着时原始语音实时离开本机、发给你配置的第三方识别服务**；流式实现只对着协议模拟服务验证过，还没有在真实服务上跑过。按了「打断提问」却没听到声音时，页面会再听两次，然后提示改用打字，20 秒后自动接着讲。
- 讲题服务（tutor）中途断开时页面会说明，并改用课程包里的问答分支在本地回答；重新连上后自动切回。
- `data/` 不入库。换机器后重跑 `pnpm bootstrap`（或六条 `tutor-prep`）。
- 没有后端也能看：`/?lesson=golden-p01` … `golden-p06`、`golden-p08` … `golden-p11`（以及联调样例 `golden-s08`）直接读 `fixtures/golden/`，无声。

## 架构

```
浏览器（apps/web + packages/board-runtime）
  Player：可听时钟 → 显示列表 → SVG 板面 / 3D 图 / 材料标注        VoiceClient：VAD、Web Speech、/ws/session
  /settings：连接、探测、角色、试听                                       服务端识别：录一句 → utter + WAV 帧
  /：聊天客户端（会话侧栏、后台备课、课堂面板）
        │ REST /api/*（Vite 代理）                                        │ WebSocket
tutor（services/tutor，7860）
  api      REST、SSE 备课进度、音频
  providers  连接、探测、角色（ProviderHub）、Anthropic / OpenAI 兼容客户端、/api/settings/*
  sessions  聊天会话与打字的问答（/api/sessions、data/sessions.db）
  library  题库（/api/library、data/library.db、data/papers/）：导入与切题编排、检索、考点、去重、备课队列、校对修订、模型辅助切题、答案对照
  prep     材料 → ModelPort（ReplayFirst：样例重放，否则 lesson_writer 两步写 + 修复）→ boardscript 编译 → kernel 求值 → TTS ×4 → bake → 课程包
  live     问答分支匹配（触发短语的字面 → 只点了第几问 → 每课词表上的覆盖度）→ 落空时 answerer 现场回答（拼进脚本编译、核数）
  voice    会话状态机、回声判定、服务端识别    tts  第三方 TTS / edge-tts / 无声回退，字级时间对齐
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
| `services/tutor` | 备课流水线、ModelPort、问答、REST、会话 WebSocket、TTS；v0.9 的 `library/`（题库：库与迁移、导入编排、检索、考点、去重、备课队列、校对修订、模型辅助切题、答案对照、`python -m tutor.library` 命令）；v0.4 的 `providers/`（连接、探测、角色、两种客户端）、`live/answerer.py`（现场回答）、`prep/generate.py` 与 `prep/prompts/`（两步备课）、`voice/stt.py`、`testing/`（协议模拟服务）；`sessions/`（聊天会话：`store.py` 的 SQLite、`api.py` 的 `/api/sessions`） |
| `services/ingest` | 独立 uv 项目：图片 / PDF → 锚点索引；v0.9 的整卷接口（栅格化、文字层、分栏、行分类、跨页切题、裁题材料、校对操作 `edit.py`） |
| `apps/web` | 页面：首页（`src/chat/`，聊天客户端）、题库（`src/library/`，`/library`）、课程页（`/?lesson=`，也作为首页里的课堂面板）、`/settings`（模型设置）、`/aec-test`；`src/Logo.tsx` 是标志，`public/brand/` 是标志动画和字形预览（`wordmark.js` 由 `scripts/brand/wordmark.py` 生成，不要手改）；`e2e/` 是 Playwright 用例 |
| `fixtures/` | 样题、手写脚本、题面图片与期望输出（`golden/`） |
