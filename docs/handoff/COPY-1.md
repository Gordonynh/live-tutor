# COPY-1: UI copy pass and navigation fixes

Inputs: [`docs/COPY-STYLE.md`](../COPY-STYLE.md) (bd2209e) and the copy audit of 2026-12-17 (126 table rows: P0 31, P1 41,
P2 54, plus 6 navigation gaps). Date: 2026-12-17. Not pushed.

## Done

| Priority | Rows | Done | Skipped |
|---|---|---|---|
| P0 | 31 | 24 | 7 (learn) |
| P1 | 41 | 38 | 3 (learn); row 「需要在设置里配一个模型」 done except its learn files |
| P2 | 54 | 49 | 5 (learn); row 「会话 → 对话」 done except `learn/LearnApp.tsx:49` |
| Navigation gaps | 6 | 5 | 1 (the /learn header) |

### Navigation

- `apps/web/src/nav.tsx` (new): `BackLink` 「← 返回」. When the referrer is this site's and there is history, it calls
  `history.back()`; otherwise the link opens its fallback (home by default).
- The standalone lesson page (`/?lesson=…`) has it at the top left (sample lessons and 「上次没听完的课」 land there).
  A failed lesson's links are 「去模型设置」 (only for reasons the model settings can fix) · 「先听一节样例课」 · 「← 返回」.
- The settings page's 「返回首页」 is the same back link.
- 「去设置」 → 「去模型设置」 everywhere it means `/settings`. The learner tab 「设置」 is now 「偏好」, and the paused bar's link
  says 「去偏好」, so the two settings pages have different names.
- `/aec-test` has a 「回首页」 link.

### Debug switch

- `apps/web/src/debug.ts` (new). It is on with `?debug=1`, or with the 「显示调试信息」 box at the bottom of 模型设置
  (localStorage `lt.debug`). Off by default.
- Behind the switch:
  - the lesson footer's 配音 / 模型 ids (the title of `.session`; the visible label stays 语音问答 / 打字问答 / 离线问答);
  - the prep line's diagnostic, its 「第 n/m 次」 maximum and 「模型：…」 (without debug: 「写讲稿（第 2 次）」);
  - the split editor's confidence number (without debug: 「这页切得不太确定」 below 0.8);
  - a failed lesson's reason, server message and detail (`<pre data-testid="failure-debug">`).

### Backend failure sentences

- `services/tutor/tutor/prep/failure.py` (new): one fixed sentence per reason (`STUDENT`). A failed `LessonState.message`
  is now that sentence. Exceptions: the near-sample text of `model_not_configured` stays, and 「已取消」 stays.
- The diagnostics go to `progress.detail` of the failed state. They are masked like a progress event (no quotes, no run
  of problem text, nothing about a poll) and cut at 200 characters, and only the debug view shows them. The log gets the
  reason and the repair cause ids (`causes.repair_causes`), never the text. Exceptions put only their type name in the
  detail. `tutor-prep` prints the detail on stderr.
- The provider error `not_configured` now maps to `model_not_configured`, not `model_error`.
- `pipeline.py` no longer builds `模型调用失败：<repr>` or 「…修复 n 次后仍未通过编译：…」 for the page. Its strings are
  now inputs to the detail only. `prep/prompts/__init__.py` and the prompt files are untouched (hash prefix
  714c68c6afc39cb7).
- The front end maps by reason too (`lessonSource.failureText`), so lessons that failed before this change, whose
  state.json still has the old compiler text, also show the sentence. `studentText()` decides whether a server message
  may go on screen as it is: it must be Chinese, with no status line, address, path or command.

### Internal words in chat

- Tool rows: the folded line says what the tutor did, e.g. 「老师做了：查题库、出一道检查题」. Failures add 「，有一步没成功」.
- An unnamed tool shows 「老师在准备」 (front end and `sse.tool_label`), never its id.
- A failed row shows only 「没成功」, never its model-facing summary. `start_lesson`'s offer summary is now 「建议讲一节课」.
- 回合, 内核, 核验, 课卡 / 题卡 and 讲题服务 are gone from the student's screens and from fixed backend sentences:
  `start_lesson` / `practice_questions` *_SAY, `vetmarks`, `voice/session` notices, `sse` labels and the 「老师在想」
  stage.

### Judgement calls

- `.session` labels: 文字问答 → 打字问答, 本地问答 → 离线问答. Several e2e specs read them, so they were updated.
- Primer: 「掌握度 0.62（依据 2 条）」 → 「掌握了六成（才做过 2 次，还说不准）」 (`primer.tenths`).
- Some neighbouring strings outside the table were changed for consistency:
  - 会话 → 对话 in the agent refusal texts, the library delete dialog and the learner settings tab;
  - 档案 → 学习记录;
  - 「讲题服务」 → 「后台」 in the connection form hints, the split editor and the agent API.
- The vet legend (only with `?vet=1`) now says 已核对 / 没核对, and the caption dot's aria-label matches.

## Skipped (for the main session, after the learn work lands)

Every learn row, because those files belong to the other agent:

- P0:
  - `learn/Objective.tsx:97` 门槛
  - `agent/outline.ts:103` 门槛
  - `agent/outline.ts:229-230` path id as the name
  - `learn/api.ts:65` 出错了（500）
  - `learn/ModeSwitch.tsx:33` 回合
  - `learn/api.ts:49` 回合 / 路径
  - `mastery_wiring.py:45` 回合 / 路径
- P1:
  - `agent/outline.ts:101` 探查题
  - 导学路径 → 导学 (`learn/PathPage.tsx:148`, `learn/api.ts:50`, `mastery_wiring.py:394`)
  - 模块 → 单元 (`agent/outline.ts:164-166`, `learn/Outline.tsx:56,59`)
- P2:
  - `learn/LearnApp.tsx:48-61` (the header: also the navigation gap, add 首页 · 题库 · 导学 · 我的学习 · 模型设置)
  - `learn/Atlas.tsx:34`
  - `learn/Objective.tsx:124`
  - `agent/outline.ts:111-112`
  - `agent/mode.ts:33`
- Partial rows, with their learn parts left:
  - 「需要在设置里配一个模型」 → 「先去模型设置接上一个模型」: `learn/api.ts:53`, `learn/Atlas.tsx:41,46`,
    `learn/NewPath.tsx:178`, `learn/MasteryView.tsx:95`;
  - 会话 → 对话: `learn/LearnApp.tsx:49`.
- `apps/web/e2e/v13-learn.spec.ts:170,188` reads 「按算式判分」 now (`agent/quiz.ts` changed). The file had the other
  agent's uncommitted edits during my run, so it failed there. I fixed it after their commit 96a6d0a and did not run it
  again.

## Tests

- New tests:
  - `apps/web/src/nav.test.tsx` (back link with and without history);
  - `apps/web/src/debug.test.ts` (switch, gated prep line and confidence, failure sentences, `studentText`);
  - `services/tutor/tests/prep/test_failure_text.py` (sentence per reason, masked detail, log ids only);
  - `services/tutor/tests/learner/test_primer_words.py`;
  - `e2e/lesson.spec.ts`: 「← 返回」 back to /library, and the fallback to home.
- Updated: every test that asserted a changed string, including the snapshots `AgentThread` and `PracticeThread` (only
  the changed strings). The diagnostics asserts in the prep tests now read `progress.detail`.
- `pnpm test` (once, at the end, exit 0):
  - name check 0 hits (1 656 files);
  - pytest 10 233 passed, 5 skipped;
  - ingest 204;
  - board-runtime 619;
  - web 1 140 (92 files).
- e2e, on a separate stack: fresh `LT_DATA_DIR` in the session scratchpad (p01–p06, p03-poll, p10, p11 prepared with
  `--tts silent`), tutor 7960, ingest 7962, Vite 5373, mock 7971 `cube,series,live_draw,agent,practice`.
  - Full run: 123 passed, 10 failed, 5 skipped. The failures:
    - 8 page screenshots: the header now has 「← 返回」, the tally says 「你问了 0 次」 and the footer says 离线问答. The
      board pixels are unchanged; I checked the diff images.
    - 1 v05 spec: two legend strings I had missed.
    - 1 was `v13-learn` §10.7, the old 「判分：内核」 string (fixed afterwards, see above).
  - I regenerated the 16 baselines of `lesson` / `v02` / `v03` and fixed the v05 strings. A re-run of
    `lesson v02 v03 v05-general` gave 39 passed. All four servers were stopped afterwards.
