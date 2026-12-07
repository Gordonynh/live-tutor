# WP3 交接：板面运行时（`packages/board-runtime`）与页面（`apps/web`，`src/voice/` 除外）

2026-12-07。没有新增依赖，没有动根目录清单和锁文件。

## 1 命令与结果

```bash
pnpm --filter @lt/board-runtime test      # 53 passed（8 个文件，约 1 秒）
pnpm --filter web test                    # 24 passed（含 WP5 的 3 个文件；本包 1 个：qaMatch）
pnpm --filter web test:e2e                # 8 个用例：tutor 没起时 7 passed + 1 skipped，起了是 8 passed
pnpm -r --if-present typecheck            # 两个包都通过
```

- e2e 用本机 Chrome（`channel: 'chrome'`），自己起 Vite（`pnpm exec vite --bypass-lock`，已有 5273 就复用）。基准图在 `apps/web/e2e/__screenshots__/`（p01 五个时刻 + 一张回答中 + p02 终态），容差 200 像素；改了样式要删掉基准图重跑两遍。
- Vite 8 有「同一项目只许一个 dev 进程」的锁：别人已经起了一个（比如换了端口），`pnpm dev` 会直接报错退出。需要并存时用 `pnpm exec vite --bypass-lock`。
- 开发入口：`/?lesson=golden-p01`、`golden-p02`（读 `fixtures/golden/`，不需要后端）；`/?lesson=p01`（走 tutor，有声）；`/aec-test`（WP5 的页面）；`/`（样例入口 + 上传 / 粘贴题目）。
- 查询参数：`clock=fake`（假时钟，测试用，`window.__lt = {player, clock, voice, ready}`）、`voice=local|session`（强制问答通道）、`mic=0`（传给 `VoiceClient`）、`autoplay=1`、`material=<id>`（备课失败时显示上传的原题）。

## 2 运行时的结构（都是纯函数 + 很薄的 DOM 层）

| 文件 | 内容 |
|---|---|
| `clock.ts` | `Clock` 接口；`FakeClock`（测试）；`AudioClock`（可听时钟 = 起点 + 上下文时间 − 输出延迟，`emitNow()` 是不减延迟的「正在送出」位置，音频按它调度）；`ContextTime`（AudioContext 挂起或卡住时改走墙上时钟，恢复后无跳变切回）；`PerfClock` |
| `timeline.ts` | 主轨：句间隔 350 ms、段间隔 800 ms；`locate`、`resumePoint`（被打断句的句首；落在间隔里取下一句）、`opProgress`、`spokenChars` |
| `layout.ts` | 560 列的版面：`collectItems`（图由第一个引用它的 op 占位）、`layoutColumn(items, measurer)`；中文逐字可断、拉丁词和公式不拆、标点不居行首；每个片段有揭示区间 `u0..u1` |
| `typeset.ts` | MathJax 4 源码模块 + liteAdaptor，同步、带缓存，浏览器 / Node / vitest 同一条路。TeX 出错时退成等宽原文，不抛 |
| `fig3d.ts` | 投影（WP0 §4 的公式）、面法向、虚实线规则、`figState(fig, ops+进度)`、`figSvg(fig, state, view)`（返回 SVG 字符串）、标签避让 |
| `material.ts` / `materialView.ts` | rough.js 笔画（种子取自 op id，逐帧不抖）+ `stroke-dashoffset`；`mat.view` 的缩放平移；`kind:"text"` 的材料按 tutor 的虚拟版面排字，标注能对上 |
| `board.ts` | 每个版面块一个 `<svg>`；文字逐字淡入，公式用裁剪矩形扫出；图块 `position: sticky` 钉在顶上，可拖动旋转、双击复位 |
| `audio.ts` | 每句一个 `AudioBufferSourceNode`，提前 400 ms 预排下一句；`setVolume` 用于压低 |
| `player.ts` | 见下 |

### Player

```ts
const player = new Player({ board, material, clock?, measurer? });   // clock 缺省是 AudioContext 时钟
await player.load(lesson, baseUrl, { materialUrl? });                 // baseUrl 接 Utt.audio；materialUrl 缺省 baseUrl + page.img
player.play(); player.pause(); player.toggle();
player.seek(ms); player.seekUtt(id); player.seekStanza(id);
player.playQa(qaId, { filler? });      // 本地播一条问答分支，播完回到被打断句的句首；id 不存在返回 false
player.beginAnswer({ filler? });       // ruling.commit：冻结讲解，可先播一句 _filler
player.appendUtt(utt);                 // live.utt；没有在回答时会自己进入回答态
player.endAnswer(resume?);             // turn.end：排队的句子播完后停 600 ms，从 resume.utt（缺省是被打断那句）句首重播；幂等
player.dropPending();                  // 丢弃还没开始播的临场句
player.cancelAnswer();                 // 立刻丢掉整段回答，停在续播点
player.setVolume(0.2);                 // 压低 / 恢复
player.on('state' | 'utt' | 'frame' | 'answered', fn);  player.position();  player.render();
```

- 状态：`idle / playing / paused / answering / ended`。回答期间主轨时间冻结，临场句的 `fig.*` 叠加在图上，`text` / `math` 写在板面底部的蓝色便签区；回答结束后这些都消失（渲染只看时间，没有残留状态）。
- 图要等到第一个 `fig.show` 才出现在板面上；只有 `pulse` / `mark` 不会把图放上去。
- 临场句的 `Utt.audio` 按课程根地址解析（WP6 就是这么给的）；绝对地址和 `/` 开头的原样使用。

## 3 页面与语音的接口

- `apps/web/src/voiceBridge.ts` 是 WP5 先建的，我没有改。页面只按它的事件表驱动 `Player`（`LessonPage.tsx` 里的 `onVoice`）：`dip → setVolume`、`pause → pause`、`drop → dropPending`、`resume → play`、`commit → beginAnswer({filler:true})`、`live → appendUtt`、`turn.end → endAnswer`。位置在句子 / 状态变化时和每秒各报一次（`setPosition`）。
- `apps/web/src/localVoice.ts`：同一个 `VoiceBridge` 的本地实现，不连服务、不开麦克风，用 `qaMatch.ts`（与 WP6 §6 同一套打分）从 `lesson.qas` 里选分支。样例课（`golden-*`）用它；托管课用 WP5 的 `VoiceClient`，**连接在收到 `ready` 之前就断开时自动退到本地实现**。`qas` 为空时提示「没有预制问答」并续播。
- 空格键由语音层自己监听（两种实现都是）。页面在按钮被点击后会让它失焦，否则下一次空格会再点一次按钮。
- 没有语音识别时（本地实现，或 `caps.asr !== "speech"`），按打断会把焦点放进输入框。

## 4 给其他包的话

- **MathJax 字体别名**：`typeset.ts` 静态引入了 `@mathjax/mathjax-newcm-font` 的 12 个动态字形文件（math、symbols、arrows、greek、accents…）。这个包只是 `@mathjax/src` 的依赖，所以在 `packages/board-runtime/vitest.config.ts` 和 `apps/web/vite.config.ts` 里各加了一条 `resolve.alias`。**建议负责人把 `@mathjax/mathjax-newcm-font@4.1.3` 加为 `@lt/board-runtime` 的直接依赖**，届时两处别名可以删。没列入的字形范围（西里尔、哥特体等）会渲染成空白，不会报错。
- 行内公式必须关掉 MathJax 4 的行内断行（`linebreaks: {inline: false}`），否则一条公式会被拆成多个 `<svg>`。
- **WP6 / 负责人**：`mat.view` 的 quad 几乎是整页时缩放不明显，属正常。一课只显示第 0 页。
- **WP5**：`mic=0` 时 `caps.asr` 仍是 `"speech"`，所以页面右下角显示「语音问答」。

## 5 已知缺口

- **真实出声没有验证**。本机的自动化 Chrome（有头、无头）和内置浏览器里，`AudioContext` 的状态是 `running` 但 `currentTime` 停在 0.0058 不动，最小的振荡器页面也一样，是环境问题。正因如此加了 `ContextTime`：上下文不走时改用墙上时钟，课程照常（无声）播放。音频调度逻辑用假的 AudioContext 做了单测（起播偏移、预排、暂停、拖动、挂起后恢复），MP3 能取到并解码（24 段）。**请在普通 Chrome 里打开 `/?lesson=p01` 听一遍**，重点看划线是否卡在读到的那个字上。
- 文字换行只按宽度断，`BD⊥` 和「平面 PAC」可能被拆到两行。
- 度量标签、点名的避让是启发式的（8 个方向 / 6 个候选位置），很密的图上仍可能压线。
- 非凸体、曲面体没有虚实线规则（`fig.convex` 没有检查）。
- 首页的提交（`POST /api/materials`、`POST /api/lessons`，然后跳到 `?lesson=<id>` 轮询状态）**没有实测**；实测过的是 `?lesson=p01`（有会话、能问答）和 `?lesson=p03`（`model_not_configured` 的提示）。
- 生产构建能过（`vite build`），主包约 4 MB（MathJax 与字形数据），没有做拆包。
