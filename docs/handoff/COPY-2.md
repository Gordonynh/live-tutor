# COPY-2: the guided-learning screens (/learn) and the /learn header

Inputs: [`docs/COPY-STYLE.md`](../COPY-STYLE.md), the learn rows of the copy audit of 2026-12-17 that
[COPY-1](COPY-1.md) skipped, and the strings [V13-UX1](V13-UX1.md) added. Date: 2026-12-17. Not pushed.

## Rows done

All 15 skipped learn rows (P0 7, P1 3, P2 5) and the learn parts of the two partial rows.

| P | Where | Now |
|---|---|---|
| P0 | `learn/Objective.tsx` 门槛 | 「掌握 62%，到 80% 算学会 · 做过 n 题，对 m 题」 |
| P0 | `agent/outline.ts` practice line (门槛) | 「再练几道，稳定做对就算学会」 |
| P0 | `agent/outline.ts` `topicDisplayName` (path id tail as the name) | 「导学 · 未命名」; no id reaches the screen |
| P0 | `learn/api.ts` 「出错了（500）」 | 「没成功，再试一次。」; no connection: 「连不上后台，稍后刷新再试。」 (was 「连不上讲题服务。」) |
| P0 | `learn/ModeSwitch.tsx` 回合 | 「等老师说完再切换」 |
| P0 | `learn/api.ts` `path_busy` (回合 / 路径) | 「老师正在讲，等这段说完再改。」 |
| P0 | `mastery_wiring.py` `BUSY_TEXT` | 「这个导学正在另一个窗口里学，等那边说完再继续。」 |
| P1 | `agent/outline.ts` probe (探查题) | 「先做一道题，看你会不会」 |
| P1 | 导学路径 → 导学 (`PathPage.tsx`, `learn/api.ts` `no_path`, `mastery_wiring.py` refusal) | one sentence everywhere, `NO_PATH_TEXT`: 「这个导学打不开了，回「我的导学」重新选一个。」 |
| P1 | 模块 → 单元 (`agent/outline.ts` draft issues, `learn/Outline.tsx` move buttons) | 「单元」 |
| P2 | `learn/LearnApp.tsx` header | see Navigation |
| P2 | `learn/Atlas.tsx` intro | 「挑一个考点，老师先和你定大纲，再一个个知识点带你学，学会了才往下走；该复习时会提醒你。」 |
| P2 | `learn/Objective.tsx` button | 「练几道题」 |
| P2 | `agent/outline.ts` CTA | 「开始学」 |
| P2 | `agent/mode.ts` learn hint | 「按大纲一个个知识点学，答对了才往下走」 |
| P1 partial | 「需要在设置里配一个模型」 in `learn/api.ts`, `Atlas`, `NewPath`, `MasteryView` | `NO_MODEL_TEXT` 「先去模型设置接上一个模型，才能开始导学」, each with a 「去模型设置」 link (`data-testid="learn-no-model"`); the atlas's disabled card says 「先去模型设置接上一个模型」 |
| P2 partial | 会话 in `LearnApp.tsx` | gone (the header entry is now 首页); `no_session` / `not_mastery` say 对话 |

Neighbouring strings changed for consistency:

- `agent/outline.ts`: teach 「先讲这个知识点，再看你懂没懂」, answer_pending 「上面的题还在等你答」 (no 卡片), CTAs
  「再练一道」 「开始复习」 「接着问老师」.
- `learn/api.ts`: `no_topic` 「题库里找不到这个考点了，换一个试试。」; any unknown refusal (including the 422s whose
  detail is an exception text) reads 「没成功，再试一次。」, never the detail.
- Atlas empty state 「还没有导学。点「新建导学」，挑一个考点开始。」; NewPath empty tree 「题库里还没有考点。可以换「写一句目标」开始。」;
  Objective practice error 「没出成题，再试一次。」, busy 「正在出题…」.

## Navigation

`/learn`'s header: brand (home) · 「← 返回」 (COPY-1's `BackLink`, fallback `/`) · 首页 · 题库 · 导学 · 我的学习 · 模型设置,
the sidebar's entries (`data-testid="learn-nav"`). Inside /learn the atlas, a new path and a path page are pushState
routes, so 「← 返回」 steps back between them like the browser's back button when the student came from this site.

## UX1 strings

`ANSWER_TEXT` / `QUICK_REPLIES` in `agent/answering.ts` and `AskUserCard`'s form read well against the guide. One
change: `formBusy` got its full stop (「老师还在说，等一下再交。」). The backend sentences UX1 added in
`agentic/answering.py` (`FORM_SENT_REMARK`, `TEACH_FIRST_REMARK`, `ONE_AT_A_TIME_REMARK`) are tool results for the model,
never shown (tool rows show only the label), so they were left as they are. 「我的回答：」 and 不会 / 不确定 are fine.

## Backend strings on learn screens

- Quiz cards of guided learning were headed 「第 2 次 · medium」: the engine sends `easy` / `medium` / `hard` and
  `quizTitle` printed it raw. It now goes through `difficultyText` (「中等」).
- `sse.py` tool label `mastery_assess`: 「测评」 → 「看你讲得对不对」.
- `learner/recommend.py`: the home card's reason 「『二面角』掌握度 0.62（依据 4 条）」 → 「『二面角』掌握了六成（做过 4 次）」
  (`primer.tenths`, COPY-1's wording).
- Checked and left: the mastery tool rows (labels only, no summaries), `rounds.ts` phases, the hand-off card, the
  other `sse.py` labels, `api/mastery.py` (codes only; the front end words them).
- Not changed: `learning/prompts.py` `default_module_name` reads 「模块 {index}」 from the prompt pack
  `prompts/zh/learning.v1.yaml`. It has no caller in the service (only a test pins it to the pack), so nothing shows it
  today; the prompt file was not touched. `mastery_wiring.py`'s 「这条导学路径来自题库的考点…」 is model context, not
  screen text. `prep/prompts/__init__.py` untouched (sha256 prefix 714c68c6afc39cb7).

## Tests

- New: `apps/web/src/learn/api.test.ts` (refusal sentences, no status code, no internal words);
  `services/tutor/tests/learner/test_recommend_words.py`; in `LearnApp.test.tsx` the header (back link and the five
  entries, no 会话) and the no-model sentence with its link; in `quiz.test.ts` the difficulty in Chinese.
- Updated for the changed strings: `outline.test.ts`, `answering.test.ts`, `MasteryAnswering.test.tsx`,
  `Objective.test.tsx`. No e2e spec asserted a changed learn string.
- `e2e/v13-agent.spec.ts` §10.4: it counted turns by reading the finished event-stream body back from the browser
  (`"t":"turn"`). In the first full run that read came back empty (0 instead of 1) while the tutor log shows exactly one
  `POST …/turns` and the reply; the spec passed alone. It now counts the `POST …/turns` requests the page made, which is
  what it means ("the answer did not start another turn"). Nothing in the product changed for it.
- e2e on a separate stack: fresh `LT_DATA_DIR` in the session scratchpad (`lt-e2e-copy2`, only the silent sample
  lessons p01–p06, p03-poll, p10, p11 copied in from COPY-1's stack), tutor 7960, ingest 7962, Vite 5373, mock 7971
  `cube,series,live_draw,agent,practice`. 5273 / 7860 / 7862 / 7871 and `data/` not touched.
  - Run 1 (before the spec fix): 126 passed, 1 failed (§10.4 above), 8 not run (the rest of the serial v13-agent file),
    5 skipped.
  - **Run 2: 135 passed, 5 skipped, 0 failed (6.1 min). Run 3, right after on the same data dir: 135 passed,
    5 skipped, 0 failed (6.1 min).** The 5 skips are the specs' own (real audio). COPY-1's 10 failures are gone (its
    re-run fixes hold).
  - Only the PIDs I started (and their uv / pnpm children) were stopped.
- `pnpm test` once at the end, exit 0: name check 0 hits (1 659 files); pytest 10 234 passed, 5 skipped; ingest 204;
  board-runtime 619; web 1 144 (93 files).
