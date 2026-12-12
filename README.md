# 巧课利 Chalkwise（仓库 live-tutor，v0.8）

上传一道高考题，AI 老师出声讲解：左边是原题，讲到哪句就在哪句上划线、画圈；右边白板逐字写推导，并按题型画图：立体几何是可以拖动旋转的三维图（虚实线、辅助线、直角与角弧、度量值），函数题是逐段画出的函数图像（单调区间色带、极值点、切线、导数正负表），氧化还原题是配平中的方程式（化合价、逐个出现的系数、双线桥和单线桥），遗传题是逐代画出的系谱图（基因型标在每个人下面，旁边列棋盘格），物质结构题是可以拖动旋转的球棍模型（孤电子对、价层电子对的四面体、键角）。听不懂随时打断提问，答完从被打断那句的句首接着讲。

**不配置任何模型也能用**：六节课的课程脚本是手写的（p01 四棱锥二面角、p02 直三棱柱线面角、p03 函数的单调性与最值、p04 氧化还原方程式配平、p05 遗传系谱与患病概率、p06 分子的空间结构与键角），其余环节都是真的：OCR 入库、脚本编译、内核求值（几何、函数、化学、遗传、分子结构五个模块，SymPy 和有理数精确计算）、edge-tts 配音、时间轴烘焙、浏览器播放、WebSocket 会话与打断。板书和讲稿里的每个数（导数、区间、最值、化合价、系数、电子数、基因型的概率、电子对数、键角）都由内核算出，脚本里不写；遗传方式、每一步推理和分子的形状是内核证过的断言，证不出来就编译不过。v0.4 起可以接大模型和语音模型（见下面的「模型与语音配置」）：没见过的题由模型写板演脚本，问答分支答不上的问题由模型现场回答，模型写的东西照样要过编译器的全部规则，数字只能来自内核。本机没有任何密钥，v0.4 的模型流程只对着本地的协议模拟服务跑通过，还没有调用过真实的模型服务。

**v0.5：模板之外的题也能讲。** 五种模板图（精确档）表达不了的题走**通用档**：模型先写一个 `calc` 演算块（变量、已知、所求，内核用 SymPy 精确求解），再用通用板书（公式、表格、数轴 `line1d`、示意图 `diagram`、术语签、行内强调、高亮批注）写课；模型直接写的每条式子都由核验层（`vet`，SymPy）核对：核对通过的行尾打小绿勾「已核验」，核不了的标灰色「未核验」，核对失败的退回模型修复，修不好的截掉，**核验失败的内容到不了学生面前**。题目所求另由第二次独立读题（`dual@v1`）确认，对不上就把答案标「未核验」。模型回答 `!unsupported` 时立即转通用档，不再白白修复。每节模型写的课都有课纲（左栏 `SchemeRail`），通用档的课页面右上角有核验图例。模板题（p01–p06）的课一个字节都没变。规格见 [`docs/V05-ARCH.md`](docs/V05-ARCH.md)，联调结果见 [`docs/handoff/V05.md`](docs/handoff/V05.md)。

**v0.6：会问会等、像在写。** 老师会在讲完一段后**提问并等你回答**（`poll`）：开放题直接说或打字（「负一」「三分之二」「二倍根号六」「x 大于一小于三」都认），选择题点选项；判分是确定性的（`live/judge.py`，不用模型），答对播答对句、段在课纲侧栏变绿，答错先给提示再揭晓，倒计时到了也一样，读不出来就追问「你能说一下算出来的数吗？」，等待时反问也照常回答，答完回到同一道题；**期望答案只在服务端**，下发给页面的课程包和事件里没有答案、没有答对句和揭晓句。板面**像手写**：每行字由一条之字形扫笔遮罩逐个揭示单元地写出，笔尖跟着墨迹前沿走，图的轴、框、箭头和示意图是双遍手绘（数据曲线不手抖），同一时刻只有一支笔在写（烘焙时排队）；断行按 UAX #14 和中文禁则，间距按角色，行高取字体度量；`swap` / `wipe` / `page` 改写、擦除、换页。模型写的新题**边备边播**：先播不用模型的读题段 `b0`，后面的段逐段编译、核验、配音后推给页面（mock 下第一句可播约 0.6 秒）。临场回答升级到 `live@v2`：通用档也能现场核验，精确档可以先写几行 `% calc` 让内核当场算新数。另有可听时钟修正（输出延迟、蓝牙耳机用的同步偏移滑块）、倍速 1 / 1.25 / 1.5（备课时多合成两档）、通知栈、编译期节奏检查和版面体检（超长公式、表格缩字进修复）。p01–p06 的课内容不变，只有动作时间按新烘焙规则重定（`fixtures/golden/v06-timing.sha256`）。手写的提问样例是 `p03-poll`（p03 加两道提问）。联调结果见 [`docs/handoff/V06.md`](docs/handoff/V06.md)。

**v0.7：随时开口。** 进课页麦克风就常开（`uplink`：采集 worklet 把任意采样率转成 16 kHz、32 ms 一帧，两级 VAD：能量 `levelVad` 先上，Silero 在 Worker 里加载好后在没人说话的间隙热升级成 `sileroWorker`），门关着时一直攒预录（864 ms；外放时是最近一段像人声的连续音频加 3 帧引入，最多 1.5 s），开门先补发预录，**学生的第一个字不再丢**。外放时的**回声门**用的是精确参考：播放器知道此刻扬声器在放哪个音频文件的哪一格（32 ms RMS 包络 × 当前增益），对齐时延（0–640 ms，蓝牙 / HDMI 音箱也在内；峰值落在范围边上就当时延未知、保守处理）、按输出设备记住耦合系数（`localStorage`，设备名只存哈希），疑似开口先把老师压低，确认了才停；离线仿真里学生正常音量时总体漏打断 1.8%（常见的耦合门在同一仿真里漏 67.7%），**但耦合 0.8、长时延和真实语音包络下有若干格超过规格的 10%**（[`docs/handoff/FIX7.md`](docs/handoff/FIX7.md)）。打断判决、上行策略、重连退避都是表驱动的纯函数；空格打断不在输入法组字时触发，按钮和空格共用一个 300 ms 防抖。底部操作坞有麦克风键（`M` 静音）、声纹条和电平；麦克风被拒时左栏出权限卡片，改成允许后自动重开。设置了识别模型时，**流式识别**：门一开页面就把 PCM 帧经会话 WebSocket 发上去（`utter.open` → 二进制帧 → `utter.close`），tutor 接 OpenAI 兼容的实时转写（百炼实时为可选适配器，sherpa-onnx 只是桩），字幕先显示 `asr.partial`，流断了自动退回整句识别。**人声自动打断仍默认关闭**：要先在真机外放上跑 `/aec-test`（[`docs/AEC-RESULT.md`](docs/AEC-RESULT.md)）。原始音频只在内存里（单句最多 20 秒），不落盘、不进日志。联调结果见 [`docs/handoff/V07.md`](docs/handoff/V07.md)，复审修复见 [`docs/handoff/FIX7.md`](docs/handoff/FIX7.md)。

**v0.8：更快、更全。** 现场回答**边合成边播**：答句编译、核验通过后才送去合成（模型的原始输出从不进 TTS），OpenAI 兼容 `/audio/speech` 的 `pcm` 分块（百炼 CosyVoice、豆包 V3 为可选适配器）经会话 WebSocket 以二进制帧（8 字节头：流号、首样本号）下行，页面的环形 worklet（30 s 环、每条流 60 ms 预缓冲、补静音 / 去重叠、15 ms 斜坡、4 阶 Hermite 重采样）出声，板书时钟跟着已播样本走；mock 下实测答句到达页面到第一个样本出声 30–61 ms、中位 58 ms（真 Chrome，10 次），连同模型和编译在内从判决到出声约 100 ms。新图种 **`plane2d`**（精确平面几何：垂足、中点、交点、定比分点、圆、切点，三值判定，标签由内核 8 方向选位不压线，隐式曲线用 marching squares）和示范课 **p10**（三角形的高、中位线与外接圆）；函数图的**参数滑块**（`param a in [-2, 2] step 1/2`，最多 41 个取值，切换只在页面本地换画好的曲线，不发任何请求，讲稿里的数仍是默认取值）；`calc` 的**单位与量纲**（`let v0 = 20 m/s`，SymPy 量纲检查，核验层换算单位后再比较，量纲不一致的式子标 ✗）和物理示范课 **p11**（竖直上抛）；板面**分页**：按板面高度自动翻页，宽屏两页并排、窄屏横向翻页，每页把它用到的图重新钉在页首，←/→、横滑可以往回翻；**暗色主题**（菜单里选「跟随系统 / 浅色 / 深色」）；可选的**生成插图**（`pic gen := 图注`，**缺省关**，设置页「示意插图」开关，每课最多 4 张、每张 15 s，超时或失败显示占位卡，课照讲）；评测脚本 `eval_run.py`（`--mock` 进 CI，`--real` 只在你配了密钥后手动跑）。联调结果见 [`docs/handoff/V08.md`](docs/handoff/V08.md)。

**v0.8 之后：画布板面、聊天式首页。** 板面不再翻页：整块板是一张**可移动的画布**，原题是画布上的第一张卡片（在第 0 栏左边，读题时镜头放大到正在读的那一段），板书按栏往右排，镜头跟着正在写的地方平移缩放；学生可以拖、滚轮 / 双指缩放，一动手就不再跟随，点「回到书写处」接着跟，「全图」看已写的全部（[`docs/handoff/CANVAS.md`](docs/handoff/CANVAS.md)）。打字粘贴的题目在卡片上**自动折行**（不再一行原文排成一条长带），标注照样落在对的字上。首页（`/`）改成**聊天客户端**（[`docs/handoff/CHAT.md`](docs/handoff/CHAT.md)）：发出一道题就在左栏多一个会话，**课在后台备**，不用守着页面等；备好了左栏标「可以听了」，点「开始听课」后课堂作为大面板在会话旁边展开。读题段可有可无：「先读一遍题目」开关（存在本机 `lt.pref.readFirst`，缺省关）关着时课堂面板从读题段 `b0` 之后开讲。会话和打字的问答存在 `data/sessions.db`（`/api/sessions`）。产品名改为 **巧课利 Chalkwise**，标志在 `apps/web/src/Logo.tsx`，标志动画和字形预览在 `apps/web/public/brand/`。

截图在 [`docs/demo/`](docs/demo/)：

| | |
|---|---|
| ![讲到哪句标到哪句](docs/demo/p01-1-material-marks.png) | ![打断提问](docs/demo/p01-4-answering.png) |
| ![函数图像：单调区间与极值点](docs/demo/p03-4-monotonic-intervals-and-extrema.png) | ![函数题讲完：闭区间上的最值](docs/demo/p03-6-done.png) |
| ![化合价与系数](docs/demo/p04-3-coefficients.png) | ![追问单线桥：画在双线桥上方](docs/demo/p04-4-answering-single-line-bridge.png) |
| ![系谱图：推出已知的基因型](docs/demo/p05-3-genotypes.png) | ![遗传题讲完：棋盘格与患病概率](docs/demo/p05-6-done.png) |
| ![问早了：回答把氨分子临时画出来](docs/demo/p06-3-answering-ammonia.png) | ![四个分子的键角](docs/demo/p06-6-done.png) |
| ![讲完](docs/demo/p01-6-done.png) | ![未配置模型](docs/demo/upload-4-unknown-photo-model-not-configured.png) |
| ![平面几何 p10：垂足、中点、外接圆，等长与平行记号](docs/demo/v08-p10-light.png) | ![暗色主题：p10](docs/demo/v08-p10-dark.png) |
| ![暗色主题：物理题 p11，带单位的演算与核验](docs/demo/v08-p11-dark.png) | ![暗色主题：p01](docs/demo/v08-p01-dark.png) |

## 运行

需要 Node 25 + pnpm 10、uv（Python 3.12）、本机的 Google Chrome。

```bash
pnpm bootstrap     # 只需一次：装依赖、生成契约、备好 p01 到 p06 六节课和提问样例 p03-poll（联网配音，冷缓存时每节 20 到 50 秒）
pnpm dev           # 一条命令起三个进程：web 5273、tutor 7860、ingest 7862
```

打开 <http://127.0.0.1:5273/>：

- 首页是聊天客户端：左栏是会话列表（新建、搜索、重命名、置顶、删除，底部是「模型设置」），新会话页的输入框下面有十张样例小卡片。点六张模板题样例之一听课（四棱锥二面角、直三棱柱线面角、函数的单调性与最值、氧化还原配平、遗传系谱与患病概率、分子的空间结构与键角）；也可以直接开 `/?lesson=p01` … `/?lesson=p06`（单独的课程页，和以前一样从读题段开始）。v0.5 另有两张通用档的样例卡片（等差数列 p08、一元二次不等式 p09，手写脚本、真编译器和核验层编出来的无声课 `golden-p08` / `golden-p09`）；v0.8 加两张：平面几何 p10（三角形的高与外接圆）和物理 p11（竖直上抛，带单位），`scripts/py tutor-prep p10 --tts silent`（p11 同）备好后走讲题服务，否则打开无声的 `golden-p10` / `golden-p11`。
- 按空格或「打断提问」暂停，说出或输入问题（p01「为什么角BED是平面角」「第二问没听懂」；p03「极大值和最大值不是一个东西吗」「增区间能用并集吗」；p04「盐酸为什么配十六」「那单线桥呢」；p05「三分之二是怎么来的」「Ⅱ-1为什么是aa」「生一个患病男孩的概率」；p06「氨气为什么是三角锥形」「为什么都是sp3杂化」「水的键角不是104.5度吗」）；输入框上方有三条示例问题可以直接点。p06 的模型可以用鼠标拖着转，双击复位。
- 人声自动打断默认关闭（外放时的回声消除还没有实测，见 [`docs/AEC-RESULT.md`](docs/AEC-RESULT.md)）。戴耳机时在地址后加 `&vad=1` 打开；加 `&mic=0` 则完全不用麦克风，只留按钮和打字；`&uplink=0` 退回 v0.6 的采集（检测器 + 录一句）。v0.7 起麦克风在课页常开：自动打断关着时，按空格 / 「打断提问」后直接说，提问时（poll）不用按键直接说答案。底部操作坞的麦克风键或 `M` 静音（只停上行，不关设备）。
- v0.8：右上角菜单里选颜色（跟随系统 / 浅色 / 深色，存在本机 `lt.pref.theme`）。带参数的函数图下面有滑块，拖动只在页面里换曲线（样例：`/?lesson=golden-s08`）。板面是可移动的画布：板书按栏往右排，镜头自动跟着写；拖动平移，ctrl/⌘ + 滚轮或触控板双指缩放，方向键平移、`+` / `-` 缩放、`0` 看全图；一动手就停止跟随，点「回到书写处」接着跟，「全图」看已写的全部。设置页「每件事用哪个模型」把 `tts` 指到 OpenAI 兼容的语音模型时，现场回答边合成边播（`&stream=0` 关掉，退回整句音频文件）；edge-tts 只出 MP3，仍是整句。设置页的「示意插图」开关缺省关。
- 外放回声实测页：<http://127.0.0.1:5273/aec-test.html>（两台笔记本外放各测一遍，步骤和结果表在 [`docs/AEC-RESULT.md`](docs/AEC-RESULT.md)；测出来之前 `vad` 不改默认）。
- 在首页的输入框上传 `fixtures/golden/d1.png` … `d6.png`（照片 / PDF 按钮，或粘贴对应的题目文字），按回车或「开始备课」走一遍完整的备课流程：地址变成 `/?s=<会话 id>`，左栏多一个「备课中」的会话，会话里的课程卡片列出已经走过的备课步骤；这时可以去看别的会话或再发一道题，备好了左栏标「可以听了」、标签页标题前加 `(n)`，点卡片上的「开始听课」开讲。课堂开着时，输入框就是课堂的提问框，打字的问答存进会话。
- 上传别的题目：没有配置写课模型时，题目照常入库并显示，课程卡片显示「还没有接入大模型」和去设置页的链接；配置了以后由模型备课（卡片上显示第几步、第几轮修复）。只和样例差一个字母、一个数的题目也算别的题目（把 p05 的 `Aa` 改成 `aa`，答案就从 1/6 变成 1/3）：页面会说它和哪个样例很像、哪里不同，不会套用样例的讲解。

其他命令：

```bash
pnpm test                            # 名表检查 + 契约新鲜度 + 精确档金样（p01–p06 与 v0.6 时间基线逐字节比）+ p08/p09、p10/s08、p11 金样新鲜度 + 全部 pytest（两个环境，含 v0.5 的 12 道评测题）+ tsc + vitest
scripts/py python scripts/check-names.py   # 只跑名表检查（见 docs/MVP-ARCH.md §11）
pnpm test:e2e                        # Playwright（本机 Chrome），97 条（v0.8 的真栈用例要先 scripts/py tutor-prep p10 --tts silent、p11 同；v0.6 的验收 10 和 v0.7 的流式识别要先 scripts/py tutor-prep p03-poll --tts silent；v0.7 的假麦克风放 fixtures/audio 里本机 say 合成的成人语音，这些片段不入库，测试前自动在本机生成，只能在 macOS 上生成）；依赖后端的用例要先 pnpm dev 并备好六节课，模型流程（v04-flow.spec.ts、v05-general.spec.ts 的验收 10、settings.spec.ts 的真后端那条）还要先起协议模拟服务 --scenario cube,series（见下），否则这些用例 skip
scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario cube,series   # 协议模拟服务：同时扮演 Anthropic 和 OpenAI 兼容厂商，密钥只认 lt-mock-key；场景可以逗号连写，按题目原文分派（v0.5 的场景见 tutor/testing/scenarios_v05.py）
scripts/py python fixtures/tools/golden_check.py check      # 精确档回归：p01–p06 与 v0.6 时间基线逐字节相同；--mask-timing 去掉 Op.t / Op.dur 后与 v0.4 基线比（内容不变）；timing-diff 列出每个动作的时间变化
scripts/py python fixtures/tools/vet_report.py run          # v0.5 评测：12 道通用档题过真实备课管道，统计已核验 / 未核验和讲稿里每个数的来路
scripts/py python fixtures/tools/eval_run.py                # v0.8 评测：12 道题经 ProviderHub 对着进程内的 provider_mock 跑（--mock，缺省，进 CI）；--real 用你在设置页配的模型手动跑，结果写 .results/eval-<日期>.json（不入库），只有数字和原因码
scripts/py python fixtures/tools/build_golden_v08.py        # 重编 p10（plane2d）和联调样例 s08（滑块 + 插图失败卡）的无声金样；build_golden_p11.py 重编 p11；--check 只比较
scripts/py python fixtures/tools/build_golden_v05.py        # 重编 p08 / p09 的无声金样（--check 只比较）
LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts   # 只有带这个变量才重写 docs/demo/*.png；再加 LT_DEMO_COLD=1 会先清空 TTS 缓存，才截得到「备课中」那张
scripts/py tutor-prep p01            # 重新备一节课 → data/lessons/p01/；--tts silent 生成无声版；p03-poll 是 p03 的提问版（同一道题，脚本 fixtures/scripts/p03-poll.bs）
scripts/py python fixtures/tools/check_reveals.py data/lessons/p05   # 检查一节备好的课：没有哪个数比念到它的那个词早出现
scripts/py python fixtures/tools/qa_heldout_report.py -v             # 问答匹配器在留出题集（fixtures/qa_heldout.json）上的命中率；只量不改
scripts/py pytest services/kernel -q # 在主环境里跑任意命令；ingest 环境用 scripts/py-ingest
```

注意：

- Python 虚拟环境在 `~/.venvs/live-tutor-{main,ingest}`，不在仓库里。一律通过 `scripts/py`、`scripts/py-ingest` 调用，或者自己设 `UV_PROJECT_ENVIRONMENT` 并加 `--no-sync`。
- edge-tts 是联网服务。连不上时课程照样生成：没有声音，时间轴按字数插值，播放器照常走。个别句子配音失败会重试两轮，仍不齐就整节课改为无声（不会出现半有声的课），`pnpm bootstrap` 结尾的 `== voicing` 会报出来；已配好的句子留在缓存里，重跑 `tutor-prep` 只补缺的。
- 没有设置语音识别模型时，语音提问用的是 Chrome 的 Web Speech API，麦克风音频会发到 Google 的识别服务；连不上时语音打断自动关闭，按钮和打字始终可用。设置了 `stt` 模型后，页面把门开着那段的声音（16 kHz PCM，只在内存里）经会话 WebSocket 发给 tutor，由 tutor 转给识别服务：v0.7 起优先流式（OpenAI 兼容连接的 `/realtime?intent=transcription`；百炼走它自己的实时接口），连接没有实时接口或中途出错就自动退回整句（`/audio/transcriptions`）并提示一次；地址加 `?asr=web` 仍用浏览器识别。**流式识别意味着门开着时原始语音实时离开本机、发给你配置的第三方识别服务**；流式实现只对着协议模拟服务验证过，还没有在真实服务上跑过。按了「打断提问」却没听到声音时，页面会再听两次，然后提示改用打字，20 秒后自动接着讲。
- 讲题服务（tutor）中途断开时页面会说明，并改用课程包里的问答分支在本地回答；重新连上后自动切回。
- `data/` 不入库。换机器后重跑 `pnpm bootstrap`（或六条 `tutor-prep`）。
- 没有后端也能看：`/?lesson=golden-p01` … `golden-p06`、`golden-p08` … `golden-p11`（以及联调样例 `golden-s08`）直接读 `fixtures/golden/`，无声。

## 现在能做什么

| 环节 | 状态 |
|---|---|
| 题目入库 | 照片或 PDF → 栅格化 → RapidOCR 逐字框 → 锚点索引、题块、题图区域；单栏版面 |
| 板演脚本 | 行式文本、无坐标；`fig <名> <种类>` 五种图（`solid3d`、`plot2d`、`chem`、`pedigree`、`mol3d`）各有自己的模型层语句；解析器 + 编译器 + 六条规则（实体存在、数字出处、关系先验证、引文精确匹配、公式内无中文、`ask` 必须被用到），报错带行号。备课时带字母或数字的引文对不上材料是错误（那说明讲稿写的不是这道题）；系谱图上个体下面、分子键角旁边的 `meas` 只能写这个个体、这个键角自己的槽位；一行板书或一句讲稿里用槽位写出的等式、不等式和「乘 / 加 / 除以…等于」会被算一遍（½(5 − 4×1) = 0、109°28′ < 107° 这样「数都对、式子不对」的行编译不过，接着上一行写的 `= …` 也查）。数字出处管到 `jot`、`eq` 和模型层语句：不在题目原文里的数只能写槽位；讲稿里写成汉字的数（「最大值是五」）对不上题目和内核的任何一个值时给警告 |
| 内核 | 精确计算（SymPy、有理数），按图的种类分五个模块。**几何**：棱锥、棱柱、长方体、正方体模板；中点、垂足、交点；长度、角、二面角、线面角、距离、面积、体积；垂直、平行、共面、相等的三值判定；相机选取。**函数**：白名单文法解析函数式（不 `eval`）；导函数、因式分解、零点、单调区间（中间只隔一个不变号的驻点的同向区间会并成一段）、闭区间最值及取到的点；恒正 / 恒负、单调、极值点的三值判定；窗口、刻度、曲线采样、导数正负表。**化学**：化学式解析（括号、电荷、结晶水）、化合价规则表（算出的化合价超出该元素可能的范围就报错）、零空间配平（原子和电荷定不下唯一配法时再加得失电子守恒）、得失电子与线桥（变价的原子分在几种物质里时不画那条线桥）、400 多种常见物质和离子的中文名。**遗传**：一对等位基因、五种遗传方式（常显、常隐、伴 X 显、伴 X 隐、伴 Y）；只凭系谱图推遗传方式（哪几种与图相容）；每个人基因型的后验概率和后代的概率（有理数枚举，不抽样；奠基者不设先验，答案取决于题目没给的基因型时报错）；棋盘格；「无中生有为隐性」这类带着图上证据的口诀读法；系谱图的布局。**分子结构**：AXₙ 型分子和离子的价层电子对数、孤电子对数、杂化类型、VSEPR 模型和空间结构、极性；中心原子能带哪些原子有一张表，第二周期的中心原子不超过四对电子，氢不超过四个（NF₅、OF₆、PH₅、OS₂、AlO₂⁻ 都报「不支持」）；理想构型的精确坐标；键角能算的算（109°28′ 来自 arccos(−1/3)），算不出的只查一张带出处的数据表（现在只有 NH₃、H₂O 两行），查不到就报错。五个模块都给出中文读法 |
| 配音与时间轴 | edge-tts 词级时间戳对齐到讲稿，每个板书动作落在念到的那个字上 |
| 播放器 | 自写 SVG 显示列表播放器：一只可听时钟，逐字板书、MathJax 公式（化学式用它自带的 mhchem）、材料上的手绘标注；图按种类走渲染器登记表：3D 图正交投影与解析虚实线，函数图像（曲线逐段画出、色带、切线、区间、刻度数字自动让开曲线和辅助线），化学方程式（系数出现时别的不挪位、化合价对准元素符号、线桥；一行排不下就折行，线桥走两行之间），遗传系谱图（方框、圆圈、菱形，逐代画出，基因型标在符号下面，图例），分子的球棍模型（正交投影的 SVG，原子、键和孤电子对的瓣一起按深度排序，键角弧、价层电子对的虚线框，可拖动旋转），逐格揭示的表格；板面是一张可移动的画布，镜头跟着正在写的地方走（见下面「画布与聊天」一行）；暂停、拖动、跳段都只是改时钟 |
| 打断与问答 | 空格 / 按钮打断（`?vad=1` 时另有页面内 VAD：Silero，失败退到能量门限，压低 → 暂停）；Web Speech 识别；服务端判回声；问题先和触发短语比字面（点到的线、角、第几问、函数值、物质、系谱图上的个体、基因型、杂化类型要对得上；系谱课里「Ⅱ-2 的父母」「Ⅱ-2 的妻子」按图读成那几个人，图上没有的（「Ⅰ-1 的父母」）谁也答不了，单说的「孩子」「父母」是问的对象，触发短语里没有它的分支不答；数字和汉字数词、化学式和中文名、`Ⅱ-2` 和「二代二号」、`Aa` 和「大 A 小 a」算同一个东西，`Aa`、`AA`、`aa` 是三个不同的东西），比不上再按每条分支讲的是什么来判（从触发短语和回答文字建的词表），命中就播放手写的问答分支（可闪动图上的线和角；问早了、要指的东西还没画出来时，回答期间临时画出来，答完消失），否则播 `_fallback`；答完回到被打断句的句首，没有打断任何一句（讲完以后、两句之间）就不重播；会话断线时退到本地回答 |
| 未知题目 | 入库、显示原题。没有写课模型：课程状态 `failed / model_not_configured`，页面有提示和去设置页的链接。有写课模型：两步备课（先图后讲稿），每步编译不过最多修 3 轮，页面显示进度；模型出错按原因报 `model_auth` / `model_rate_limited` / `model_timeout` / `model_unreachable` / `model_error` |
| 通用档（v0.5） | 选档：模板图能表达就走精确档（v0.4 原样），否则（模型只写 `calc` / `line1d` / `diagram`、回答 `!unsupported`、或模板图修 3 轮仍不过）走通用档。备课多两步：课纲 `scheme@v1`（严格 JSON，3–6 段，审题 / 思路 / 求解 / 检验 / 小结）和第二次独立读题 `dual@v1`。核验层：LaTeX 子集自写解析（不用 `parse_latex`，不 `eval`），等式链、推导链（增根 `open`、失根 `bad`）、前提锚定（链头抄错题的整条链都「未核验」）、单位一律「未核验」、表格表头能绑定时逐格核对；块的核验结论还要求正文里的数和关系词有着落；讲稿说的数必须在题目、槽位或就近的已核验板书里（规则 G2）。修不好的段截掉并补固定收尾句（`vet_cut`）。页面：课纲侧栏、核验图例（计数与 `lesson.json` 一致，答案未经独立确认时多一行）、`Utt.vet = open` 的字幕后一个淡点、备课进度多「写课纲」「核验」两步 |
| 提问与手写（v0.6） | `poll` 提问—作答：开放题 / 选择题、确定性判分（数值、分数、根式、小数按有效数字、集合与区间、选项字母与「第二个」）、提示与揭晓、倒计时、连续两题超时后不再等；答案与答对 / 揭晓句只在服务端，判分后随 `poll.result` 下发。手写揭示：扫笔遮罩、笔尖、双遍手绘、一支笔（烘焙排队，`pen_queue`）；断行、按角色的间距、换页、改写、擦除；边备边播（`stanza.ready`，读题段 `b0` 先播）；`live@v2`（通用档临场核验、`% calc` 现场演算、首句前带诊断重问一次）；回答编号 `turn`；可听时钟修正与同步偏移；倍速包；通知；节奏检查与版面体检进修复 |
| 随时开口（v0.7） | 常驻采集 `uplink`（`tap.worklet.ts` 16 kHz / 512 样本、能量 `levelVad` → 热升级 `sileroWorker`、门 `closed / open / tail`、864 ms 预录，外放时取连续的人声段）；回声门 `echoGate`（`AudioEngine` 的精确包络参考、时延对齐、按输出设备记耦合、复检不清空、两级压低）；`bargeVerdict` / `micPolicy` / `linkStep` 表驱动；空格防抖与输入法判断；设备插拔重开；操作坞、声纹条、权限卡片、`M` 静音；流式识别（`utter.open` / PCM / `utter.close`、`asr.partial`、OpenAI 兼容实时转写与百炼实时各配线格式 mock，出错退回整句）；`/aec-test` 外放实测页。`vad` 仍默认关 |
| 更快、更全（v0.8） | 现场回答流式合成（`TtsPort.stream`：OpenAI 兼容 `pcm` 分块，百炼 / 豆包可选，各带线格式 mock）→ 二进制下行帧 → `ring.worklet`（预缓冲每条流复位、补静音 / 去重叠、淡出、`resample4`），`live.times` 到了只重排没开始的板书；`plane2d` 内核（`geom.py` 的 z = 0、圆与切点精确、`holds` 三值、标签 8 方向选位、marching squares）、渲染器和示范课 p10；滑块（`PlotCurve.family`、`SliderBar`，本地切换）；分页（两页并排 / 横向翻页、每页重钉图、续写的等式跟着上一行翻页）；`calc` 单位与量纲（`calc_units.py`、`vet/units.py`）和示范课 p11；暗色主题；生成插图（缺省关，`prep/pictures.py`）；`eval_run.py --mock / --real` |
| 画布与聊天（v0.8 之后） | 画布板面（`camera.ts` / `canvas.ts`、`BoardView`）：原题卡片在第 0 栏左边，各栏并排，镜头按栏跟随、读题时放大到正在读的那一段；拖动、缩放、键盘、「回到书写处」「全图」；打字的题目在卡片上自动折行（`textPage`，标注由 `TextPage.remap` 映射到折行后的位置）。聊天式首页（`apps/web/src/chat/`）：会话侧栏（分组、搜索、重命名、置顶、删除、未读提醒）、后台备课、课堂作为面板在会话旁边打开、「先读一遍题目」开关；`/api/sessions` 与 `data/sessions.db`（`services/tutor/tutor/sessions/`） |
| 模型与语音（v0.4） | Anthropic Messages 和 OpenAI 兼容两种连接、自动探测模型并按能力分类、六个角色可手动指定；现场回答逐句编译核数；第三方 TTS（OpenAI 兼容、百炼、豆包语音、MiniMax）和字级时间对齐；服务端识别。见「模型与语音配置」 |

## 模型与语音配置

不配置也能用：六节手写课、问答分支、edge-tts 配音、浏览器识别都和 v0.3 一样。要让模型给没见过的题备课、现场回答问答分支答不上的问题、用第三方语音，打开 <http://127.0.0.1:5273/settings>（首页左栏底部的「模型设置」）。

**两种连接。** 连接只分线路协议，不分厂商：

| 种类 | 走的接口 | 用于 |
|---|---|---|
| `anthropic` | Anthropic Messages API（`POST /v1/messages`，流式 SSE；`GET /v1/models` 探测） | Claude；任何兼容 Anthropic 接口的网关。中国大陆连不上 `api.anthropic.com`，把地址改成网关地址即可（填到服务根，结尾的 `/v1` 会自动去掉） |
| `openai` | OpenAI 兼容接口（`/chat/completions`、`/models`、`/audio/speech`、`/audio/transcriptions`） | OpenAI 和所有兼容它的国内厂商、本机 vLLM / Ollama |

表单里的「服务商」只是预设，选了以后地址、密钥、名称都能改。常用的地址（抄自 DeepTutor 的预设，没有逐个复核，以厂商文档为准）：

| 厂商 | 种类 | `base_url` |
|---|---|---|
| DeepSeek | openai | `https://api.deepseek.com` |
| 阿里云百炼（通义，兼容模式） | openai | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| 硅基流动 SiliconFlow | openai | `https://api.siliconflow.cn/v1` |
| Moonshot / Kimi | openai | `https://api.moonshot.cn/v1` |
| 智谱 BigModel | openai | `https://open.bigmodel.cn/api/paas/v4` |
| 火山方舟（豆包） | openai | `https://ark.cn-beijing.volces.com/api/v3`（豆包语音是另一套地址和密钥，另建一个连接） |
| MiniMax（国内站） | openai | `https://api.minimaxi.com/v1`（国际站 `api.minimax.io`，密钥不通用） |
| 百度千帆 | openai | `https://qianfan.baidubce.com/v2` |
| OpenAI | openai | `https://api.openai.com/v1` |
| Ollama / vLLM（本机） | openai | `http://127.0.0.1:11434/v1` / `http://127.0.0.1:8000/v1` |
| Anthropic 兼容网关 | anthropic | 网关给的地址 |

**探测。** 保存连接时自动调一次 `GET models`（不计费），也可以先点「检测（不保存）」。每个模型按能力分类：对话、看图、语音合成、语音识别、带字级时间的识别、向量、生图。先看接口返回的元数据（Anthropic 的 `capabilities`、OpenRouter / 百炼的模态字段），没有就按模型名猜（虚线框的标签就是猜的，鼠标悬停看来源），都可以在模型表里「改能力」「隐藏」。接口不给模型列表时（有些网关和语音服务没有），在表里手动加模型。

**角色。** 每个角色选一个模型，下拉只列有相应能力的模型；「试连」发一次最小请求：

| 角色 | 做什么 | 没设置时 |
|---|---|---|
| `lesson_writer` 写课 | 没见过的题：先写图（fig 块），再写讲稿和问答分支；编译不过就带着行号诊断修，每步最多 3 轮 | 自动挑对话模型（偏好表：Claude Opus → Sonnet → DeepSeek → 通义 Max → Kimi → GLM → GPT）；一个都没有时，未知题目报「还没有接入大模型」 |
| `answerer` 现场回答 | 问答分支都对不上的问题：以内核的事实表、当前段落和板面为依据，逐句流式回答，每句拼进脚本整体编译一遍，有来路不明的数就改播 `_fallback` | 和写课同一个模型，思考档调低；没有时播 `_fallback`（v0.3 的行为） |
| `vision` 读题图 | 上传的照片交给它读一遍，只作写课的提示（锚点仍以 OCR 为准） | 写课模型能看图就用它；可以没有 |
| `tts` 语音合成 | 备课配音和现场回答的配音：OpenAI 兼容的 `/audio/speech`，另有百炼 CosyVoice、豆包语音、MiniMax 的适配器；要填音色 | **不自动选**（第三方语音收费），用 edge-tts |
| `stt` 语音识别 | 页面录的问题：OpenAI 兼容的 `/audio/transcriptions`（`whisper-1`、`gpt-4o-transcribe` 等）、百炼实时识别 | 自动挑第一个识别模型；没有时用浏览器识别 |
| `align` 对时间 | 语音合成不给字级时间时，把合成的音频转写一遍对齐到字（`verbose_json` + 字级时间戳，覆盖率不到 0.85 就不用） | 自动挑带字级时间的识别模型（如 `whisper-1`）；没有时按字数插值 |

优先级：设置页里选的 > 环境变量 `LT_ROLE_*` > 自动。「恢复自动」清掉设置页的选择。每个角色旁边写着现在用的是哪个模型、来自哪里、为什么。

**密钥。** 只存在服务端的 `data/settings/providers.json`（目录 700、文件 600，`data/` 不入库）；任何接口的响应、页面和日志里都是 `***`，编辑连接时密钥框留空表示不改。也可以用环境变量（见 [`.env.example`](.env.example)，复制成 `.env` 或直接 export）：`ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL`、`OPENAI_API_KEY` / `OPENAI_BASE_URL`、`LT_LLM_KIND` / `LT_LLM_BASE_URL` / `LT_LLM_API_KEY`，它们在设置页上显示为只读连接；`LT_ROLE_<角色>=<连接 id>:<模型>`（tts 是 `<连接 id>:<模型>:<音色>`）。设置接口没有鉴权，tutor 只监听 127.0.0.1。

**隐私。** 题目文字（和题图，若设置了 `vision`）会发给你配置的模型服务；学生的录音只在内存里转发给识别服务，不落盘；问题和回答的原文不写日志。

**本地试一遍整条流程（不用任何真实密钥）：** `scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario cube,series` 起协议模拟服务，在设置页添加「其他 OpenAI 兼容地址」`http://127.0.0.1:7871/openai/v1` 和「Anthropic 兼容网关」`http://127.0.0.1:7871/anthropic`，密钥都填 `lt-mock-key`；写课选 `claude-opus-5-5`，回答选 `deepseek-chat`，语音合成选 `tts-1`（音色 `alloy`），识别选 `whisper-1`；然后在首页的输入框粘贴「在正方体 ABCD-A1B1C1D1 中，棱长为 2。求直线 A1C 与平面 ABCD 所成角的正切值。」（模板题，精确档）或「已知等差数列 {a_n} 中，a_1=2，公差 d=3。求 a_10 及前 10 项和 S_10。」（非模板题，通用档：板上有 ✓ 和「未核验」）。模拟服务的语音是静音。真实服务的冒烟测试：设好 `.env.example` 里的 `LT_LIVE_*` 和 `LT_LIVE_SMOKE=1` 后跑 `scripts/py pytest services/tutor/tests/providers/test_providers_live.py`。

## 还是桩的部分

- **大模型**：适配器、备课（v0.5：图 → 课纲 → 第二次读题 → 讲稿）、现场回答都写好了，但**只对着协议模拟服务测过**，真实模型能不能在 3 轮修复内写出编译得过的脚本、通用档的「未核验」比例、现场回答的首句延迟，都没有量过；v0.5 评测集的 12 道题的回答是手写的，1% 的「未核验」比例只是基线，不代表模型质量。没有配置模型时只有 `ReplayModel`：只在题目文字和样例相同（不计空格、全半角和句读；字母分大小写，数字、正负号、指数、括号都要一样）时重放 `fixtures/scripts/*.bs`，相像但不相同的题目一律按没有模型处理；所以重新拍的照片只要 OCR 错一个字就不会被认成样例。内核模板不会的题（比如两对等位基因的遗传题）v0.5 起走通用档，能讲，但只有 `calc` 能算、核验层能核的部分打绿勾。
- **临场回答**：不配置 `answerer` 时只有脚本里预制的问答分支（p01 有 13 条、p02 有 11 条、p03 有 13 条、p04 有 19 条、p05 有 18 条、p06 有 20 条，另加 `_fallback` 和 `_filler`），不会现场推理。匹配器是确定性的规则，不是模型：留出的 160 句问法（每节课 40 句，写的时候没看触发短语）经真实会话发一遍，153 句有分支能答的里第一次命中 121 句（79%；p01 30/38、p02 30/35、p03 31/40、p04 30/40），播错分支 2 句（都在 p03），其余落到 `_fallback`；匹配器定稿后另写的 60 句是 38/54（70%）、播错 1 句。评审前的匹配器在同一批题上是 104 句（68%）。细节和这组数字的局限见 [`docs/handoff/FIX2.md`](docs/handoff/FIX2.md) §3。**p05 / p06 没有干净的命中率**：这两节课的留出题和分支出自同一个人之手，多数就是触发短语本身（39 / 40 和 40 / 40 说明不了什么）；换了说法另写的 30 句确认题是 p05 5 / 15、p06 8 / 15，没有播错，其余落到 `_fallback`，而且其中 4 句是联调时看着改好的（见 [`docs/handoff/V03.md`](docs/handoff/V03.md) §5）。v0.3 评审另写了 90 句：修之前 p05 能答的 32 句里命中 13 句、p06 的 31 句里命中 17 句，播错 5 句；修之后是 21 句和 22 句，没有播错，但这 90 句是看着改的，同样不算干净的数（[`docs/handoff/FIX3.md`](docs/handoff/FIX3.md) §3）。也就是说新课上换一种说法多半答不上。
- **服务端 ASR**：只接第三方识别服务（设置 `stt` 角色），一句话录完再整段上传，不是流式；本机识别（sherpa-onnx / SenseVoice）、Pipecat、WebRTC 都没有做。
- **学科范围**：立体几何的四种模板；一元函数的单调性与最值（验收范围是多项式，不含参数、分段函数、圆锥曲线）；一条「恰好一种元素被氧化、一种被还原」的反应的配平（歧化、归中、多种元素同时变价会在 `rxn` 那一行报「不支持」；配法不唯一的反应里，只有「靠得失电子守恒就能定下来」的那一类能配，如 KMnO₄ + H₂O₂ + H₂SO₄）。遗传：一对等位基因的系谱题（两对基因、连锁、致死、人群基因频率都不做；夫妻必须在同一代里相邻；真题里「题设只在图里」的系谱要先做题图解析，没有做，p05 材料上的图是照题意加画的）。物质结构：只收 AXₙ（一个中心原子、周围是同一种原子）；HCN、乙烯、乙炔、甲醛、带孤电子对的五对和六对（XeF₄、SF₄）都在 `mol` 那一行报「不支持」；有孤电子对的分子只有 NH₃、H₂O 有键角。
- 预制脚本按行号引用锚点，上传的照片要和 `d1.png` … `d6.png` 的分行一致才能通过编译。

已知问题：外放时的回声消除没有人工实测（`/aec-test` 页面已备好，结果应写入 `docs/AEC-RESULT.md`），所以人声打断默认关闭；真实扬声器出声只在自动化 Chrome 里验证到「音频已解码并按时钟调度」，请在普通 Chrome 里听一遍；板书换行偶尔把 `BD⊥` 和「平面 PAC」拆开；问答匹配不懂语义，没点名的问题（「为什么垂直」）、用了课里没出现过的词的问法和识别错字母的问题会落到 `_fallback`，两条分支讲得一样多的问题不猜，个别问法会播错分支（留出题集上 160 句里 2 句）；汉字数词的检查是启发式的，写错的数碰巧等于别的某个值时查不出来；折成两行的方程式，线桥只能走两行之间，和课本上的画法不一样；系谱内核把图上所有人的表现型都当条件，个别题（携带者已经生过正常孩子）算出来的数和常见答案不一样；键角的出处只写到书名和章，没有请化学老师核对；分子的图是理想构型（NH₃、H₂O 画成 109°28′ 的样子，数值以标注为准）；五配位、六配位的分子（PCl₅、SF₆）球大，转到哪个角度都有原子互相压着；立体图、函数图像上的 `meas` 还没有和它标的线段、点绑定（系谱图和分子图已经绑定）；讲课时的语音会话不落盘（备课任务在 tutor 重启后会续跑；首页的会话列表和打字的问答存在 `data/sessions.db`，口头的问答和提问的作答不存）。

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
| `services/tutor` | 备课流水线、ModelPort、问答、REST、会话 WebSocket、TTS；v0.4 的 `providers/`（连接、探测、角色、两种客户端）、`live/answerer.py`（现场回答）、`prep/generate.py` 与 `prep/prompts/`（两步备课）、`voice/stt.py`、`testing/`（协议模拟服务）；`sessions/`（聊天会话：`store.py` 的 SQLite、`api.py` 的 `/api/sessions`） |
| `services/ingest` | 独立 uv 项目：图片 / PDF → 锚点索引 |
| `apps/web` | 页面：首页（`src/chat/`，聊天客户端）、课程页（`/?lesson=`，也作为首页里的课堂面板）、`/settings`（模型设置）、`/aec-test`；`src/Logo.tsx` 是标志，`public/brand/` 是标志动画和字形预览（`wordmark.js` 由 `scripts/brand/wordmark.py` 生成，不要手改）；`e2e/` 是 Playwright 用例 |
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
- [`docs/V04-ARCH.md`](docs/V04-ARCH.md)：v0.4 的规格（provider 层、探测与角色、现场回答、两步备课、语音、设置页、隐私）。[`docs/handoff/V04.md`](docs/handoff/V04.md)：v0.4 联调结果、测试和缺口，**与 v0.4 的其他文档有出入时以它为准**；各包细节见 [设计](docs/handoff/V04-DESIGN.md)、[providers](docs/handoff/V04-providers.md)、[用模型](docs/handoff/V04-model-use.md)、[语音](docs/handoff/V04-voice.md)、[设置页](docs/handoff/V04-web-settings.md)。
- [`docs/V05-ARCH.md`](docs/V05-ARCH.md)：v0.5–v0.8 的架构（两档讲题、通用板书与核验、提问—作答、手写观感、实时语音）；名字一律按 [`docs/GLOSSARY-V05.md`](docs/GLOSSARY-V05.md)。[`docs/handoff/V05.md`](docs/handoff/V05.md)：v0.5 联调结果、验收表、实测数字和缺口，**与 v0.5 的其他文档有出入时以它为准**；各包细节见 [契约与文法](docs/handoff/V05-A.md)、[内核](docs/handoff/V05-B.md)、[核验层](docs/handoff/V05-C.md)、[编译器](docs/handoff/V05-D.md)、[备课路由](docs/handoff/V05-E.md)、[运行时](docs/handoff/V05-F.md)、[页面](docs/handoff/V05-G.md)、[样例与评测](docs/handoff/V05-H.md)。
- [`docs/handoff/V06.md`](docs/handoff/V06.md)：v0.6 联调结果、验收表（§9.2 的 1–10 与 §9.5）、实测数字和缺口，**与 V06-A … V06-M 有出入时以它为准**。
- [`docs/handoff/V07.md`](docs/handoff/V07.md)：v0.7 联调结果、验收表（§9.3 的 1–8 与 §9.5）、回声仿真表、打断延迟、缺口，以及**真机外放回声测试要你做的事**；**与 V07-contracts、V07-A … V07-G 有出入时以它为准**。[`docs/AEC-RESULT.md`](docs/AEC-RESULT.md)：外放实测的步骤和结果表（待填）。
- [`docs/handoff/V08.md`](docs/handoff/V08.md)：v0.8 联调结果、验收表（§9.4 与 §9.5）、实测数字（流式首音、plane2d、滑块、分页、量纲）、缺口和「v0.8 之后还剩什么」；**与 V08-0、V08-A … V08-I 有出入时以它为准**。
- [`docs/handoff/CANVAS.md`](docs/handoff/CANVAS.md)：v0.8 之后的画布板面（镜头怎么跟随、学生怎么拖和缩放、常数表）。[`docs/handoff/CHAT.md`](docs/handoff/CHAT.md)：聊天式首页（会话侧栏、后台备课、课堂面板、`/api/sessions` 和 `data/sessions.db`）。
- [`docs/GITHUB-SURVEY.md`](docs/GITHUB-SURVEY.md)：组件选型调研。

## 许可与第三方

网页端只用宽松许可的库（v0.8 没有新增任何依赖：流式合成、环形播放、`plane2d`、滑块、单位（`sympy.physics.units` 随 SymPy）、暗色主题和生成插图都是自己写的；v0.7 没有新增依赖：Silero VAD v5 模型（MIT，随 `@ricky0123/vad-web` 安装）和 `onnxruntime-web` 1.31.1（MIT）的 wasm 在构建时从 node_modules 复制到 `/voice-models/`，见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)；v0.6 新增 `linebreak` 1.1.0 做 UAX #14 断行，连带 `unicode-trie`、`base64-js`、`pako` 0.2.9、`tiny-inflate`，都是 MIT；倍速不做客户端变调，没有引入 SoundTouch / Rubber Band）：MathJax（Apache-2.0；v0.2 打开了它自带的 mhchem 扩展，扩展用的 `mhchemparser` 4.2.1 也是 Apache-2.0，随 MathJax 已装，v0.2 和 v0.3 都没有新增依赖）、rough.js（MIT）、霞鹜文楷（OFL-1.1）、React、Vite、`@ricky0123/vad-web`（ISC，自带 Silero VAD）。服务端：FastAPI、SymPy、Lark、RapidOCR、pypdfium2；edge-tts 是 LGPL-3，只在服务端原样使用，且调用的是非官方接口，仅供开发。v0.4 新增服务端依赖 `anthropic` 2.19.0 和 `openai` 3.66.0（都是 Apache-2.0，官方 SDK，自带重试关掉），连带 docstring-parser、jiter（MIT）和 sniffio（MIT 或 Apache-2.0）；网页端没有新增依赖。v0.4 的 provider 层、语音适配器和设置页的试听面板有大量代码改自 [DeepTutor](https://github.com/HKUDS/DeepTutor)（Apache-2.0），每个文件开头写了来源，清单和许可证见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。v0.3 的系谱图和球棍模型是自己写的 SVG 渲染器：pedigreejs 是 GPL-3，不能用，也没有用；three.js（MIT）、3Dmol.js（BSD-3）、RDKit（BSD-3）评估过，没有采用（理由见 [`docs/V03-ARCH.md`](docs/V03-ARCH.md) §8）。
