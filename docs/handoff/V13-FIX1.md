# V13-FIX1: e2e cleanup, the spoken-math judge, the guided-learning script

Date: 2026-12-16. Not pushed. Follows [V13-10](V13-10.md) and [V13-9](V13-9.md).

## 1. v04-flow / v05-general: why the prep makes more calls

The extra calls are intended. Nothing was wrong with the pipeline.

- **2154fdb (2026-12-12)** made the prep harness the default engine (`LT_PREP_ENGINE=harness+fallback`,
  docs/PREP-HARNESS.md). It sends one request per stanza and one for the qa branches, where the legacy engine sent
  one script request.
- **fa3382d (2026-12-13)** added step A (`analyze@v1`, the 「读题助手」 card). **d41ec14 (2026-12-13)** added step F
  (`review@v1`, record-only). Both run only when the `task` role resolves to a model other than the writer's. On the
  mock that is claude-haiku-5-5 on the same connection.
- The cube lesson makes **17 calls**: analyze 2 + fig 2 + scheme 1 + stanza 5 + 1 stanza repair + qa 1 + review 5.
  This is exactly the lesson's own `meta.json` per-call accounting. The analyze draft fails its card check because
  the cube scenario scripts no card, so a repair follows and the lesson is written without a card.

What changed:

- `provider_mock`: `/_mock/prompts` now also reports `model` and `step`. `prep_step` labels each request by the
  sentence its prep prompt opens with. A test checks that every current prep prompt is labelled.
- `v04-flow` counts the lesson's calls per step and compares them with the lesson:
  - one stanza request per written stanza;
  - at least one fig repair and one stanza repair;
  - one scheme request and one qa request;
  - reviews: 0, or one per stanza;
  - analyze: at most 2;
  - every call is a prep step.
- `v05-general` acceptance 10 had no call count. Its real failures were:
  - The board marks are a teacher view since 5914f39, so the lesson now opens with `&vet=1`.
  - Against the instant mock, the harness is past 写课纲 before the page opens. The scheme step is now read from
    the mock's log. The stubbed test still checks the progress line.

## 2. Test isolation

- **chat.spec**: 「先读一遍题目」 also lives in the default learner's server prefs. Each test now sets `read_first`
  on the server first (null or true). The afterEach closes the page, then puts the prefs back.
- **library-b A**:
  - A rerun imports papers whose questions already have lessons, so the button says 「备课 0 道」. The old click
    waited on a disabled button until the 8-minute timeout. The test now uses 重新备课 in that case.
  - Batches queued in a test are cancelled afterwards. Orphaned batch jobs from an earlier failed run (their paper
    deleted, `question_id` null) are cancelled first. Then A resumes the queue until no chat leftover is queued.
- **Queue fix (library/queue.py, product code).** A chat lesson asked for without a model used to stay parked in the
  queue as `model_not_configured`. It ran again at every resume, failed again and paused the queue again. Leftovers
  from library-b C, v04-flow test 1 and demo's unknown problem held A's batch until its timeout.
  - Now a chat row (no question, no batch) that ends with `model_auth` or `model_not_configured` is marked `failed`.
    The chat card already says why, and the student asks again.
  - The queue still pauses. Batch and question jobs park as before.
  - Test: `test_a_chat_lesson_without_a_model_fails_and_is_not_parked`.
- **Evidence left by the v13 specs.** v13-agent and v13-learn now delete the default learner's evidence recorded while
  they run (`e2e/chat.ts` `dropEvidenceSince`). Their kernel-graded answers on 直线与平面所成的角 had turned
  learner.spec's 「依据 1 条」 into 「依据 4 条」 on the next run.

## 3. Silent lessons

`e2e/chat.ts` `silentLesson(request, id)` returns a skip reason when a ready lesson has no audio file on any sentence.

- These skip on it: demo p01, p04 and p06 (the real audio clock), and v07-voice's echo gate.
- demo p05 runs on the fake clock and only drops its "every sentence voiced" check.

## 4. The deterministic judge

I probed `live/judge.py` through `judge_value`.

**Already read correctly:** 二分之根号二, 根号几, 根号下, 负…, 几点几, 百分之…, 几倍根号几, 派 and 几分之几π. The
claim in V13-10 that 二分之根号二 comes out unclear did not reproduce.

**Fixed:**
- 圆周率: was not read. 四分之三圆周率 was even marked wrong.
- 三倍的根号二: was marked wrong.
- 派对 and 一派胡言: were read as π. They now stay unclear.

**Tests:** `tests/agentic/test_judging_spoken.py` has 41 forms read right, 11 fragments that stay unclear and 5 wrong
values that stay wrong. The existing judge tests are unchanged: 599 passed with the new file.

**Left as is:**
- 根二 is read as 2, so it is wrong, not unclear.
- 根号二的二分之一 is unclear.

## 5. Guided learning in the mock (`scenarios_v13`, `M_*`)

What the script does:

| The student sends | The script answers |
|---|---|
| 排成一份学习大纲 | `mastery_build` (one module with 直线与平面所成的角), then 大纲排好了… |
| 开始学 / 再练一道 | `mastery_quiz` (√2/2 with `verify`, terminal). The point id comes from the turn's status snapshot. |
| 二分之根号二 | `mastery_grade`, then a text |

- **Three answers to master a point.** `learner/mastery.py` caps the mastery of a point with one or two answers, so
  a procedure point needs three right answers. `v13-learn` practises three times (PRACTICE). The §10.7 case in
  `v13-agent` was skipped before. It now drives the same rounds through the turn API and checks that the atlas ring
  goes from 0 to 100. The library topic tree has no 空间角 node, so 直线与平面所成的角 stands in.
- **Mock fix.** After a terminal tool, the quiz result travels in one user message together with the learner's reply.
  The mock demanded the quiz call's thinking block in that request. WP13-11 found that the real API accepts it
  (V13-EVAL question 1). The mock now treats such a message as a new turn. A message of tool results alone still needs
  the block.
- I briefly changed the runtime replay (`model_history.py`) to keep that thinking block. I reverted it once V13-EVAL
  showed it was not needed.
- **Test:** `tests/agentic/test_e2e_mastery_mock.py` runs the whole app against the in-process mock: plan, learn,
  three kernel-graded answers, then mastered.

## 6. Wirings

- **Sidebar.** ChatApp's sidebar `onSelect` uses `sessionRoute`. A mastery session loads `/learn?path=…&s=…`. Not
  covered by vitest: the ChatApp test harness belongs to WP13-8 / 10.
- **我的学习 → 考点.** Each row links 「带我学这个考点」 to `/learn?topic=<id>`. MeView vitest checks it.

## Measured

- **e2e** on a separate stack:
  - Setup: fresh `LT_DATA_DIR=/tmp/lt-e2e-fix1`; p01–p06, p03-poll, p10 and p11 prepared with `--tts silent`; tutor
    on 7960, ingest on 7962, Vite on 5373, mock on 7971 with `cube,series,live_draw,agent`.
  - Two consecutive full runs on the same data dir: **124 passed, 5 skipped, 0 failed** each, 5.8 minutes each.
  - Before this package: 108 passed, 4 failed, 2 skipped, 13 did not run.
  - The 5 skips and their reasons: demo p01, p04 and p06, and v07-voice's echo gate, all because the lesson is silent;
    v11-draw case 4, which needs the lesson p01-drawpoll and predates this package.
  - An earlier full run failed library-b A and learner.spec. Both were fixed (the queue fix and the evidence cleanup
    above), and the two runs above came after that.
  - Servers were started with `run_in_background`. Only their own PIDs (and their `uv` / `pnpm` wrappers) were stopped.
- **pytest:**
  - agentic + providers + sessions: 1932 passed, 2 skipped (before the queue change);
  - judge suites: 599 passed;
  - test_queue: 46 passed (with the new test);
  - test_e2e_mastery_mock: 1 passed.
- **pnpm test:** exit 0. check-names 0 hits in 1562 files; pytest 9855 passed and 5 skipped, plus 204 in the ingest environment; board-runtime 619; web 1074.
