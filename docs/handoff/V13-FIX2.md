# V13-FIX2: fixes from the real-model eval

Date: 2026-12-17. Not pushed. Follows [V13-EVAL](V13-EVAL.md) and [V13-FIX1](V13-FIX1.md). Mocks only, no paid calls.
The section numbers match the seven items; code comments cite them (`V13-FIX2 §n`).

## 1. Guided-learning cache prefix is byte-stable

**Cause.** In mastery turns, two things rewrote earlier bytes, so the next turn's request was not a continuation of
the previous one and the cache breakpoint (on the last message) missed:

- the runtime snapshots (`_context_snapshot` messages) were dropped or replaced at replay;
- `share_mastery_history` rewrote the shared history.

**Change.** Only for mastery (`turns.CACHE_STABLE = {"mastery"}`); chat is unchanged.

- Snapshots are append-only:
  - `ContextBuilder(retain_runtime_snapshots=True)` and `replay_history(keep_snapshots=True)`;
  - `AgenticLoopPipeline.retain_runtime_snapshots` skips the changed-snapshot filter.
- `replay_group` skips tagged snapshot messages instead of emptying them through the legacy fused-notice stripper.
  That stripper was why snapshots vanished even with keep_snapshots.
- `MasteryLoopPipeline.share_history = False` for mastery: no `share_mastery_history` and no state-reference notice.

**Test.** `tests/agentic/test_fix2_cache_prefix.py` runs plan → learn → answer → practice against the in-process mock.
It checks that:

- each turn's first request is a byte prefix of the next turn's request;
- the last request is a prefix too, apart from thinking;
- the tool lists are equal;
- the system prompt changes only once, at the plan → learn mode switch.

It failed before the change.

**Measured** with a scratch simulation (7 turns, 11 requests, character-estimated tokens; wtok weighting as in the
spend ledger):

| | Cache read | Cache write | Weighted |
|---|---|---|---|
| Before | 118,978 | 75,770 | 106,610 |
| After | 185,642 | 32,603 | 59,318 (**−44%**) |

**Gaps.**

- Thinking blocks of earlier turns are stripped at replay, so the cache read covers up to the previous turn's first
  request, not its last.
- The plan → learn switch rewrites the system prompt once per path, because the `mastery_session_mode` block changes.
- Retained snapshots count toward the context budget. They are compacted normally, but a long path reaches the input
  cap (which counts cache reads) a little sooner.
- Not measured against a real model: the next real run should compare `cache_read_input_tokens` per turn.

## 2. Leak guard is context-aware (`agentic/vetmarks.py`)

`LeakGuard.check` keeps the blunt test from `live/answerer.learner_leak` (unchanged). It then confirms a hit per
clause before replacing the paragraph:

- A choice-letter leak always counts.
- A clause about a function that the paragraph defines and the lesson problem does not name is dropped. This is the
  eval's worked example on `h(x)`.
- For scalar check questions, these are masked before the retest:
  - interval endpoints (`[-1,2]`, 区间);
  - counts (`2 个`);
  - value occurrences with no answer cue next to them.
- `$…$` is unfenced first; the blunt test missed `$-1$`.

`pending()` still returns the blunt test, which evidence.py uses.

**Tests** (`tests/agentic/test_fix2_leak_guard.py`):

- the eval's false positive is kept, and its two real catches still fire;
- 6 negatives and 11 positives;
- a closed question frees its value;
- the lesson block keeps the blunt test.

With `test_vetmarks`, 34 passed.

**Gap.** The cues are a fixed Chinese word list: 答案, 结果, 所以, 等于, 就是, 为, 取 … A paraphrase outside it, or an
answer stated through an expression with no cue, still passes the guard.

## 3. The model sees the shuffled option order (`capabilities/mastery/tools.py`)

- The `mastery_quiz` notice now lists the card order. For a choice question it adds 「Your expected answer is option X
  on the card.」
- The `mastery_grade` result adds `options_on_card` and `learner_picked`.
- mastery_loop v2 (§4) tells the model to use the card's labels.

**Test.** `tests/agentic/test_fix2_choice_order.py` is a scripted turn with a shuffled card. It runs on model
`claude-fake`, because m-1's 16k window trims tool results.

## 4. A fast first paragraph in plan turns

- New prompt pack `agentic/prompts/zh/mastery_loop.v2.yaml`. v1 is kept; the manager loads the highest version.
  - New rule: the first round of a turn that starts with tools opens with one sentence of at most 30 characters to the
    learner, then calls the tools.
  - The choice-label rule from §3.
- THIRD_PARTY_NOTICES has a row for it.
- The stage status 「老师在想…」 already shows at turn start (rounds.ts), so nothing changed in the UI.

**Measured** with a latency mock (`tests/agentic/test_fix2_first_paragraph.py`, 0.3 s per model call):

| Turn shape | First paragraph arrives |
|---|---|
| v1 (text only after 3 calls) | 1.12 s, after the 3rd call |
| v2 (sentence in the first call) | **0.33 s**, after the 1st call |

The paragraph event comes before the first tool event.

**Gap.** Whether a real model follows the rule is not measured. The eval had 16–18 s plan turns; rerun it to see.

## 5. Daily cap without a price follows the model class (`library/spend.py`)

Without a price, the tutoring spend is counted in wtok. The default cap was a fixed 300,000 wtok. At Claude Haiku
5.5's list price ($0.10 / $0.50 per M) that is about 0.03 USD, and the eval hit it after 22 turns.

Now `agent_cap(unit, model)` sizes the wtok default as about ¥3 at the answerer's list input price:

- `agent_wtok_cap(model)` reads a static table, `AGENT_WTOK_PRICES` (prices checked 2026-12-16, USD at 7.2).
- An unknown model counts as small (¥1/M), giving 3,000,000.
- There is a floor of 300,000 (`AGENT_WTOK_FLOOR`).
- A cap set by the user still wins.
- `turns.py` passes `target.model`. A spend object without the model argument still works.

| Model | Cap (wtok) |
|---|---|
| claude-haiku-5-5 | 4,170,000 |
| claude-haiku-4-5 | 420,000 |
| sonnet / opus / fable | 300,000 (floor; Opus is about ¥8.6) |
| qwen-flash | 20,000,000 |
| qwen-plus | 3,750,000 |
| deepseek | 1,500,000 |
| unknown | 3,000,000 |

- `DEFAULT_AGENT_CAP["wtok"]` is now 3,000,000 (the unknown-model value).
- The table and the floor are documented in DEPLOY.md under 「聊天和导学的每日上限」.

**Tests.** `tests/sessions/test_fix2_agent_cap.py`:

- the table;
- a user-set cap wins;
- a turn with 355,214 wtok spent passes on Haiku 5.5 and gets the cap sentence on Opus.

`test_v13_store` was updated for the new default.

**The eval's cost numbers.** V13-EVAL priced Haiku-class at $1 / $5 (Haiku 4.5). Claude Haiku 5.5 lists at
$0.10 / $0.50, so its USD per turn is about 10× lower than the report says.

## 6. Judge reads the 根 shorthand (`live/judge.py`)

- 根 and 根下 are √ only when a number or a bracket follows them.
- A 根 at the very end of the answer (根, 二根, 三分之根) is a root with its number missing, so the answer is
  unclear.
- Otherwise 根 stays a word: 根是二 = 2, 较小的根是负一, 有两个根.

Results:

| Answer | Expected value | Result |
|---|---|---|
| 根二, 根下二 | √2 | right |
| 根三 | √3 | right |
| 二根二, 2根2, 二倍根二, 根八 | 2√2 | right |
| 三分之根三, 根三分之一 | √3/3 | right |
| 负根二 | -√2 | right |
| 根二乘根三 | √6 | right |
| a different value | | wrong |

**Tests.** `tests/agentic/test_fix2_judge_shorthand.py`, 23 cases. All judge and poll suites: 637 passed.

**Gap.** 「两个根」 against √2 is graded wrong (it reads 两 as 2), as it was before; it is not a value answer either
way.

## 7. Settings: warning for an answerer without reliable tool use

- `apps/web/src/settings/form.ts` has `WEAK_TOOL_MODELS`, a static list matched on the model id:
  - case-insensitive, with any `provider/` prefix dropped;
  - qwen `-flash`, `-turbo` and `-lite`;
  - open qwen sizes up to 8B.
- When `answerer` resolves to such a model, whether set by hand or picked automatically, the role row in
  `RolesPanel.tsx` shows a hint. The live answer is fine; chat and guided learning need a stronger model.
- No network check.
- Documented in DEPLOY.md under 角色. The `answerer` row now also says that chat and guided learning use it.

**Test.** `apps/web/src/settings/RolesPanel.test.tsx` checks the list, the hint for a model set by hand and for one
picked automatically, and no hint for claude-haiku-5-5.

## Measured

- **e2e** on a separate stack:
  - Setup: fresh `/tmp/lt-e2e-fix2`, with p01–p06, p03-poll, p10 and p11 prepared with `--tts silent`. Tutor on 7960,
    ingest on 7962, Vite on 5373, mock on 7971 with `cube,series,live_draw,agent`.
  - `v13-agent` + `v13-learn`: **17 passed** (32.9 s).
  - Only my own server PIDs and their uv / pnpm wrappers were stopped.
- **pytest:** services/tutor alone 5950 passed, 4 skipped.
- **pnpm test:**
  - pytest 9915 passed, 5 skipped; ingest 204; board-runtime 619; web 1077; tsc clean.
  - check-names 0 hits in 1571 files.
  - The first full run had one failure, the name guard on this handoff (a table word); it was fixed and the guard
    re-run: 27 passed.

## Not done / open

- No real-model rerun (no paid calls in this package). Items 1, 4 and 5 need the next eval run to confirm them on
  Claude Haiku 5.5: cache read per turn, plan-turn first paragraph, and a full day under the cap.
- The remaining qwen-flash leak replacements from V13-EVAL were still not read one by one.
