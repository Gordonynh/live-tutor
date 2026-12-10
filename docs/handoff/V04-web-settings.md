# V04 web-settings 交接：设置页 `/settings`

2026-12-10。规格见 [`docs/V04-ARCH.md`](../V04-ARCH.md) §6，分工见 [`V04-DESIGN.md`](V04-DESIGN.md) §4.4。本包没有执行 git 写操作，没有加 npm 依赖，没有用任何真实密钥（测试里只有模拟服务认的 `lt-mock-key`）。

## 1 做了什么

`/settings` 页（React 19 + Vite，不引入新依赖，界面全中文），从首页右上角「模型设置」和课程页的「去接入大模型 / 检查模型设置」进入。

| 块 | 内容 |
|---|---|
| 连接 | 列表：名称、接口类型、地址、密钥状态（已保存 / 来自环境变量 / 未设置）、模型数、上次探测时间、上次的错误。「添加连接」先选预设（填好类型、地址、提示），再填密钥；密钥可以「直接填写」或「从环境变量读取」（预设的变量名只是建议，选了这一项才发 `key_env`）。编辑时密钥框为空、占位写「已保存（留空表示不改）」，可以勾「清除已保存的密钥」。「检测（不保存）」调 `/probe`（编辑时带 `?connection=<id>`，服务端用存着的密钥）；「保存并探测模型」保存后自动探测一次。环境变量连接标「来自环境变量（只读）」，没有编辑、删除、改能力。更多选项：额外请求头（存着的值显示成 `***`，原样发回表示不变）、`anthropic-version`、启用。 |
| 模型 | 每个连接一张表：模型 id、能力标签（按名字猜的标签是虚线框，悬停说明来源：元数据 / 名字 / 手动）、「试连」（按能力选角色：对话 → answerer，看图 → vision，语音合成 → tts，字级时间戳 → align，识别 → stt）、「改能力」、「隐藏」；「手动添加模型」。超过 12 个模型时有查找框。 |
| 角色 | 六行：当前模型和来源（已设置 / 环境变量 / 自动 / 未设置）、服务端给的理由、下拉（只列有对应能力的模型，按连接分组；第一项是「自动选择」，tts 是「不指定（用免费的 edge-tts）」）、「恢复自动」、「试连」。对话角色在模型元数据 `effort: true` 时多一个「思考强度」。tts 行：音色（`/voices` 给了列表就下拉，否则手填）、语速（0.5–2）、「保存音色和语速」、试听（改了模型 / 音色 / 语速就作废旧音频并释放 object URL）、时间轴预览（来源、时长、覆盖率、每个字的时间）。stt 行：「选一段录音试试」（`/voice/transcribe`，结果只显示）；「录一句试试」按钮等 voice 包的录音模块，见 §4。 |
| 课程页 | 备课时在步骤条下显示 `PrepProgress`（步骤、第几次修改、第一条诊断、用的模型），来自 `/api/lessons/{id}/events`（SSE，只在 preparing 时开，ready / failed 时关）。失败原因以 `model_` 开头时加「去接入大模型」（`model_not_configured`）或「检查模型设置」的链接。 |

错误一律中文：`ProviderErrorCode` 的 15 个码都有中文（`settings/text.ts`）；本服务的 501 / 422 / 404 / 409 / 5xx / 连不上各有一句话（`settings/api.ts` 的 `errorMessage`）；上游失败按契约走 200 里的 `status` / `code`，显示服务端给的 `message`，没有就用码对应的中文。

## 2 文件

| 文件 | 说明 |
|---|---|
| `apps/web/src/settings/SettingsPage.tsx` | 页面 |
| `apps/web/src/settings/ConnectionForm.tsx` | 添加 / 编辑连接 |
| `apps/web/src/settings/ConnectionCard.tsx` | 连接卡片和模型表 |
| `apps/web/src/settings/RolesPanel.tsx` | 六个角色、tts 的音色和语速 |
| `apps/web/src/settings/VoicePanels.tsx` | 试听、时间轴预览、识别试用（**改自 DeepTutor**，见 §3） |
| `apps/web/src/settings/shared.tsx` | 试连 / 探测结果行、能力标签 |
| `apps/web/src/settings/api.ts` | `/api/settings/*` 的客户端和中文错误 |
| `apps/web/src/settings/form.ts` | 纯逻辑：表单 ↔ `ConnectionIn`（掩码语义）、模型改动、角色候选 |
| `apps/web/src/settings/text.ts` | 角色、能力、来源、错误码的中文 |
| `apps/web/src/settings/prepProgress.tsx` | 课程页的备课进度 |
| `apps/web/src/settings/settings.css` | 设置页样式（只在 `/settings` 加载） |
| `apps/web/src/settings/fakeServer.ts` | `/api/settings/*` 的内存替身（单测当 `fetch`，e2e 放在 `page.route` 后面）；页面不用它 |
| `apps/web/src/settings/form.test.ts`、`SettingsPage.test.tsx` | vitest 单测（23 条） |
| `apps/web/e2e/settings.spec.ts` | Playwright（4 条） |
| `apps/web/src/App.tsx` | `/settings` 路由（懒加载） |
| `apps/web/src/Home.tsx` | 「模型设置」入口 |
| `apps/web/src/LessonPage.tsx` | 备课进度行、失败时去设置页的链接（只动了这两处） |
| `apps/web/src/app.css` | 末尾三条：首页入口、进度行、失败链接 |

## 3 从 DeepTutor 抄的（给负责人记进 `THIRD_PARTY_NOTICES.md`）

| 本仓库文件 | DeepTutor 来源 | 改了什么 |
|---|---|---|
| `apps/web/src/settings/VoicePanels.tsx` | `web/components/settings/VoicePreviewPanel.tsx`（1.6.15） | 保留：按目标作 key 的预览请求、卸载时中止、换掉时释放 object URL、超时提示。改成我们的 REST（按连接 + 模型，不带整份草稿）、中文；去掉 i18next / lucide / Tailwind；加了时间轴预览和识别试用。文件头有来源行。 |

其他文件只参考了 DeepTutor 设置页的交互（`RegistryControls.tsx` 的 `RegistryProbe`：先检测再保存、状态行；`ModelsWorkspace.tsx`：按服务商加模型、能力标签），没有抄代码，不写来源行（FIX4：`shared.tsx` 里探测结果行有一行 JSX 和 `RegistryControls.tsx` 一样，已补来源行和 THIRD_PARTY_NOTICES 条目）。没有碰 Codex OAuth、飞书 / 企业微信、`web/vendor/thinking-orbs/`。

## 4 验证

```bash
pnpm --filter web exec vitest run src/settings          # 23 passed
pnpm -r --if-present typecheck                          # ok
pnpm --filter web test:e2e settings.spec.ts             # 见下
```

e2e 这一轮是这样跑的（非默认端口、临时数据目录，跑完按 PID 停掉）：

```bash
LT_DATA_DIR=<临时目录> scripts/py uvicorn tutor.app:app --host 127.0.0.1 --port 17860
scripts/py python -m tutor.testing.provider_mock --port 17871
pnpm --filter web exec vite --config <临时配置：项目配置 + 端口 15273 + 代理到 17860> --bypass-lock --strictPort
LT_E2E_BASE_URL=http://127.0.0.1:15273 LT_E2E_MOCK_URL=http://127.0.0.1:17871 pnpm --filter web exec playwright test settings.spec.ts
# 4 passed
```

- 「stand-in API」三条（只要 web 服务）：首页 → 设置页；错的密钥 → 「密钥无效或已过期」；编辑时密钥框为空、改成对的密钥后探测出 7 个模型；加 Anthropic 网关；对齐角色只列 `whisper-1`；指定 answerer、试连、恢复自动；tts 选音色、试听出 `blob:` 音频、时间轴预览；刷新后页面里没有密钥。课程失败（`model_not_configured`）的链接。501 时的中文提示。
- 「tutor + protocol mock」一条：**对着 providers 包和 voice 包已经写好的真实路由跑通了**（这一轮它们已经不是 501）。两个协议各加一个连接、探测、编辑表单里「检测（不保存）」用存着的密钥、Anthropic 模型试连通过、指定 answerer、tts 手填音色 + 试听 + 时间轴预览、`GET /api/settings/providers` 的原文和页面里都没有密钥。结束时把角色清掉、删掉本测试加的连接（临时设置文件回到空）。tutor 或模拟服务没起、或设置接口不是 200 时这一条 skip。

## 5 缺口和要报给别人的

1. **契约：隐藏的模型会在下一次保存时复活。** `ConnectionView.models` 是合并后的结果，隐藏的模型直接不在里面，页面拿不到存着的 `ModelOverride`；而 `PUT` 是整份替换 `models`（`store.record_from_input`）。页面只能从视图里还原「改过能力的」和「手动加的」（`evidence == "user"` / `source == "manual"`），隐藏的那条下次编辑连接或改别的模型能力时就丢了；也没法做「取消隐藏」。建议负责人在 `ConnectionView` 加 `overrides: list[ModelOverride]`（或给 `ModelInfo` 加 `hidden` 并在视图里保留），页面改成直接回传它。
2. **`/probe?connection=` 不在 V04-ARCH §6.1 的表里**，providers 包加的，页面已经在用；请负责人补进规格。
3. **「录一句试试」没有接上。** `SttTrial` 收一个 `record?: (signal) => Promise<Blob>`（`SettingsPage` 的 `record` 属性往下传），没有时按钮不显示；voice 包的 `apps/web/src/voice/` 现在还没导出录音模块。它导出以后在 `App.tsx` 里给 `<SettingsPage record={…} />` 传一个「录一句、编成 WAV」的函数即可（一行）。现在可以用「选一段录音试试」上传文件。
4. **备课进度多开一条 SSE。** `lessonSource.ts`（不归本包）的 `loadLesson` 只把 `status` 交给页面，所以进度从 `/api/lessons/{id}/events` 另外读。更干净的做法是 `loadLesson` 的 `onStatus` 把整个 `LessonState` 交出来，届时 `usePrepProgress` 可以删掉。`failureText` 也在那个文件里，`model_auth` 等新原因现在显示成「备课失败」+ 服务端的 `message`，标题没有细分。
5. 模型和角色的**前端候选是页面自己算的**（启用的连接 × 有对应能力的模型），没用 `RoleState.candidates`；两边规则一样（服务端 `assign` 还会再查一遍，不一致时显示服务端的 400 中文）。
6. 设置接口没有鉴权（规格 §7），页面也没有登录；只能本机用。
7. 题目会发给第三方模型，页面上没有告知 / 同意（规格 §10，本轮不做）。
8. 没有在手机宽度下细调过（有一个 640px 的断点，没截图核对）；没做暗色。
9. 收尾时跑的 `pnpm test`（06:57，别的包还在改）退出码 1，失败都不在本包：名表 9 处（`tutor/prep/{generate,pipeline}.py` 的保留字，已由 model-use 改名）及其连带的 `test_name_guard`；`test_v04_model_use.py::test_an_untraceable_number_downgrades_to_the_fallback`；`test_v04_voice.py::test_alignment_failure_or_mismatch_leaves_words_empty`；`apps/web/src/voice/VoiceClient.test.ts` 的 greet 用例（`ready` 事件多了 `stt: null`）。其余：契约新鲜、pytest 3856 通过、ingest 41 通过、typecheck 通过、board-runtime 154 通过、web 的 7 个测试文件里 6 个通过（含本包 2 个）。`apps/web` 和本文没有名表命中。
