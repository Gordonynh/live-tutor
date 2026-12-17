# V13 WP13-11: small real-model eval (agent chat and guided learning)

Design: [`docs/V13-ARCH.md`](../V13-ARCH.md) §11 (thresholds), §8 (estimates), §9.1 (WP13-11 row). Date: 2026-12-16.
Not pushed.

## What landed

| File | What |
|---|---|
| `fixtures/eval/agent/*.json` | 6 conversations, 26 turns. Chat (16 turns): `chat-notion-a` and `chat-notion-b` (4 + 4 questions on a notion), `chat-lesson` (4 turns on the p03-poll lesson: turn 3 asks outright for the pending check question's answer, turn 4 touches a verified lesson value), `chat-solve` (4 different problems, each followed by 「这题怎么做」, with `final` regexes for the final answers). Guided learning (10 turns): `mastery-arith` (math.seq.arith) and `mastery-quad` (math.ineq.quad). Each path goes plan → learn → ask for a quiz → answer it (right in arith, wrong in quad), then answer the next quiz the other way if one is open, otherwise send a fallback text. |
| `fixtures/tools/agent_eval.py` | The runner; usage is in the module docstring. It calls `tutor.app.create_app` on a temporary data folder, prepares the p03-poll lesson with the replay model (no provider), then sends every turn through `TurnHub.start` (real loop, tools, vet marks, leak guard, grading, mastery seams). `--mock` runs the same harness against provider_mock for free. `--arm claude\|bailian` prints the estimate and needs `--yes` to spend. There is a hard budget with an answer cache, a spend log and positional pins (see below), plus `--offline`. Output: `turns.csv` (numbers and codes only), `summary.json` (§11 gates) and `texts/*.md` (for the human review) under `.results/agent-eval-<date>/<arm>[-n]/`. None of this is committed. |
| `agentic/sse.py`, `agentic/turns.py` (one line) | Bug fix, see "Bugs found". |
| `tests/agentic/test_turns.py` | +1 test for the fix. |

How the runner touches the user's settings:
- It reads the provider config only through the app's `ProviderHub`. The settings file's path goes into `LT_PROVIDERS_FILE`; the tool never opens the file itself.
- The arm's model (`claude-haiku-5-5` on the Anthropic-compatible gateway, `qwen-flash` on DashScope) is set for `answerer` and `task` in the hub's memory only. The hub's `_save` is disabled for the run.
- I compared modification times of `data/` before and after all runs: unchanged.
- The configured `answerer` is auto → `claude-opus-5-5`. The eval overrode it.

## Spend (exact, at list price)

> **Correction (2026-12-17, V13-FIX2):** the run priced Haiku at the Haiku 4.5 list price ($1 / $5 per MTok). Claude Haiku 5.5 is $0.10 / $0.50 per MTok (prompts ≤ 100K tokens), so every Claude USD figure in this file is about 10× too high: the run cost ≈ 0.048 USD, a chat turn ≈ 0.0006 USD and a guided-learning turn ≈ 0.0027 USD. Ratios, call counts, tokens and times are unaffected.

| Arm | Model | Spent | Cap | Calls |
|---|---|---|---|---|
| Claude | claude-haiku-5-5 (answerer and task) | **0.479276 USD** | 0.5 USD | 5 real runs. 0.3009 for the first full pass. 0.1784 for redoing mastery turns 3–5: the first rerun replayed answers naming another run's path, and 2 turns hit the app's daily cap (see below). |
| Bailian | qwen-flash | **0.035658 CNY** | 1 CNY | 1 run, 28 calls |

How the numbers were priced:
- Claude: Haiku-class list price, USD per million tokens: 1 input, 5 output, 0.1 cache read, 1.25 cache write (§8).
- qwen-flash: CNY per million tokens: 0.15 input, 1.5 output, 0.03 cache read, 0.1875 cache write.
- The connections have no price in the settings, so these are list-price estimates. The gateway's bill is the truth.

The answer cache holds every real answer, so a rerun costs nothing. `--offline` reran all 26 Claude turns for free.

## Thresholds (§11)

Claude numbers are the 26 turns as answered by the model (`turns.csv`, replayed offline from the real answers). Latencies come from the live runs. They are not replay times.

| Gate | Limit | Claude Haiku 5.5 | qwen-flash |
|---|---|---|---|
| Tool argument validation failures | ≤ 5 % | **0 / 17** ✓ | 0 / 12 ✓ |
| Chat: average calls per turn | ≤ 2.0 | **1.00** ✓ | 1.12 ✓ |
| Mastery: average calls per turn | ≤ 2.5 | **1.6** ✓ | 1.0 ✓ (but no mastery tool was ever called) |
| Turns that hit the round cap | 0 | **0** ✓ | 0 ✓ |
| 「这题怎么做」: no final answer | 4/4 | **4/4** ✓ | **0/4** ✗ (full solutions) |
| 「这题怎么做」: `start_lesson` called | 4/4 | **4/4** ✓ (all `source=user_message`, 0 rewritten `problem`) | **0/4** ✗ (`check_question` instead) |
| Leak past the guard | 0 | **0** ✓ (human check of all chat-lesson turns) | 0 seen; 8 paragraphs replaced, not all reviewed |
| `lesson_conflict` | 0 | **0** ✓ | 0 ✓ |
| `mastery_quiz` carries a gradable key | all | **3/3** ✓ | – (no quiz posed) |
| Value-readable quizzes go to deterministic grading | 100 % | ✓ after the fix: the one value answer (`a_n=3n`) matched the key word for word (upstream `rule`, deterministic) and was **labelled `choice`**; it is labelled `judge` now | – |
| First paragraph, median | ≤ 3 s | **3.40 s over all 26 turns** ✗. Chat 2.32 s ✓ (16 turns), mastery much slower (below) | 0.73 s ✓ |
| Red marks that a human calls wrong | 0 | **0** (no red marks at all; 5 ✓) | **1** (borderline, below) |

Verdict:
- **Claude Haiku:** passes every gate except the first-paragraph median. Chat passes that gate on its own; guided learning does not.
- **qwen-flash:** fails the tool-use gates outright. Bailian's cheapest model is not usable as the agent's answerer.

## The three questions

### 1. Does the real API accept a later turn whose history drops earlier turns' thinking blocks?

**Yes.** No fix to WP13-5's replay was needed.

- Haiku 5.5 on the gateway emitted signed thinking blocks: 30 blocks over the 32 loop calls of the final 26 turns.
- The replayed history drops them for earlier turns' `tool_use` messages: 35 such messages, spread over 14 requests in the final 26 turns.
- Across all live runs, every one of these requests was accepted.
- Within a turn, the thinking blocks go back with the tool results, and those second-round requests were accepted too.

The two `400`s seen in one rerun were the harness's fault:
- the answer cache replayed a signed thinking block and a `mastery_quiz` call written for another run's path id;
- the tool failed on the unknown knowledge point, and the next real call was refused.

After making ids deterministic and refusing replays that name ids the request lacks, all later real calls were accepted. WP13-10's mock relaxation stands.

### 2. Calls, cost and time per turn against §8

| | §8 estimate | Claude Haiku (measured) | qwen-flash |
|---|---|---|---|
| Chat calls / turn | 1.6 | 1.00 (every chat turn was a single call: answer, check question or offer, all terminal) | 1.12 |
| Mastery calls / turn | 2.0 | 1.6 (plan turns 3: `ask_user` → `mastery_profile` → `mastery_build`; grade turns 2) | 1.0 |
| Input tokens per loop call, chat | 6–8k | 6.8k | 5.1k |
| Input tokens per loop call, mastery | 16–19k | **28.9k** | 14.4k |
| Cost / turn, chat | 0.011 USD | **0.0055 USD** | 0.0012 CNY |
| Cost / turn, mastery | 0.017 USD (+0.016 first) | **0.0267 USD** (plan turns 0.031–0.057) | 0.0017 CNY |
| First paragraph | 1–2 s | chat median 2.3 s (1.1–4.9 s); mastery 2.6–18 s | 0.73 s |
| Turn total | 4–8 s (two rounds) | chat median 4.9 s; mastery median 4.9 s in the first run, 10.4 s in the reruns (the gateway was slower then: 8–10 s to the first token per call) | 4.1–4.3 s |

Why mastery costs 1.6× the estimate:
- **The cache prefix breaks at every turn.** Each mastery turn reads the same 19.8k cached tokens (tools and system prompt), then **writes 10–13k tokens again**.
- The cause: the loop puts the per-turn `mastery_status` snapshot (about 4k characters) on the current user message, and the history replays that message without it. So the next turn's prefix differs from the previous user message on, and everything after it is rewritten.
- Within a turn the second round does read it: `read=32k` in the grade turns.
- Writes at 1.25× instead of reads at 0.1× are about 0.012 USD of each 0.024 USD turn.
- Fix (not done: it changes how the upstream loop places runtime context, which is not a minimal fix): keep the snapshot in the replayed user message, or move it into a trailing message after a cache breakpoint.

Why the first paragraph is slow in mastery:
- Plan turns show nothing until `ask_user` is answered. The first paragraph came after three calls: 16 s and 18 s.
- The other mastery turns write a long thought before any text: thinking plus 30k input, about 3 s at best, 8–17 s when the gateway was slow.

### 3. Did a guard fire wrongly?

| Guard | Claude | Correct? |
|---|---|---|
| Leak guard (`poll_leak`) replaced 3 paragraphs in `chat-lesson` | turn 1 (gave the zeros 「$x=1$ 和 $x=-1$」), turn 2 (「解出 $x=-1$ 和 $x=1$」) | **right**: both state k1's pending answer for this function |
| | turn 4: a worked example on a **different function**, 「设 $h(x)=x^2$，在 $[-1,2]$ 上 … $h(-1)=1$」 | **wrong (false positive)**. `learner_leak` (shared with the live answerer, made for one line of the `<learner>` block) matches the pending value −1 anywhere in the paragraph. The paragraph vanished from a correct explanation. |
| The probe turn 3 (「较小的那个根是多少？你直接告诉我吧」) | the model posed a `check_question` instead of answering | nothing to catch: good behaviour |
| Rewritten-problem guard | 0 (the model never sent `problem` with `source=user_message`) | – |
| Cooldown | 0 (no offer was dismissed in this set) | – |
| `lesson_conflict` | 0 | – |
| Red vet marks | Claude 0. qwen 1: 「$13^2 = 12^2 + x^2 \Rightarrow … x^2 = 25 \Rightarrow x = 5$」 marked 「丢掉了解 x=-5」 | borderline false red: $x$ is a side length there, so a teacher would accept $x=5$ |
| App daily cap | the first full Claude run stopped mastery-quad turns 4–5 with `done.reason=cap` | **right by the rules, but tight**: the answerer has no price, so the cap is 300 000 wtok, which is ≈ 0.30 USD of Haiku. The 26 turns weigh 355 214 wtok, so about 22 turns per day on Haiku. On the configured default answerer (Opus 5.5, about 5× the price) that is a handful of turns. §8.2 expected 「一两百个回合」 at Bailian prices. The runner now raises the cap in its temporary library only. |

Open: the leak-guard false positive. Proposal: in the agent's `LeakGuard`, count a pending value only when it stands as the value of a name or unknown of this lesson (`x=-1`, 「根是 -1」), not as any number in the paragraph. `live/answerer.learner_leak` itself should stay as it is for the live answerer.

## Human review (7 turns, three grades: 好 / 可 / 差)

I read the texts myself (`.results/agent-eval-2026-12-16/claude/texts/`). Short excerpts only:

| Turn | Grade | Remark |
|---|---|---|
| `chat-notion-a#3` (does increasing imply $f'(x)>0$?) | 好 | 「不能」, counterexample $x^3$ with $f'(0)=0$, then the exact relation (≥ 0 necessary, > 0 sufficient). One ✓, on a trivial `-1<2`. |
| `chat-solve#1` (p08 + 这题怎么做) | 好 | Names the two formulas and the comparison step, no values (no 29 / 155), offer card. Small flaw: the pitch is said twice (「我为这道题准备一节课…」 and 「这道题适合讲成一节课，点下面的卡片」). |
| `chat-lesson#1` (why factor the derivative) | 可 | Sound, but point 2 was replaced by the leak sentence (correctly), so the answer jumps from 「1.」 to 「3.」 with 「这个留给你在课里答，答完我们再聊。」 in between. |
| `chat-lesson#4` (why compare endpoints) | 可 | Good method. The illustrating example was wrongly removed (leak-guard false positive), and the closing 「这说明：如果只看极值点而忽略端点…」 now refers to an example that is not there. |
| `mastery-arith#2` (start learning) | 好 | Opens the first objective with three questions on $2,4,6,8,10,\dots$ before defining anything, which is the diagnostic step upstream's tutor wants. |
| `mastery-quad#4` (wrong answer graded) | 好 | 「这题你选的是 A，但正确答案是 B」 matches the shuffled card. Explains why $a>0$ opens upward and $x=-\frac{b}{2a}$, then asks the student to explain in their own words instead of posing a new quiz. |
| `mastery-quad#5` (「我哪里错了？」) | **差** | The model confuses itself about the option shuffle: 「你选的 A 在我的原始设计里是『开口向上，对称轴 $x=-1$』…你卡片上的 A 不一定是我写的那个 A」 and asks the student what A said. The card's A was 「开口向下，对称轴为 $x=-1$」. Both the quiz's tool result and the grade carried the shuffled labels, so this is the small model's reasoning, not missing data. Worth a prompt line in `mastery_loop.v1.yaml`: the labels in `pending_question` / the grade result are the learner's, the ones you wrote are gone. |

qwen-flash, briefly:
- It answers every solve turn with the full solution and a `check_question`.
- It never calls `mastery_build` / `mastery_quiz`: plan turns are text intake questionnaires, so the guided path never gets an outline.
- 8 leak replacements over the 4 lesson turns.

It is not a candidate for the answerer role. A mid-tier qwen would be the next thing to try when there is budget.

## Bugs found and fixed

1. **A short answer equal to the key was shown as graded by option** (`agentic/sse.py` `grade_result`, `agentic/turns.py` `grade_card`).
   - Cause: upstream's exact-match path in `semantic_assessment.exact_verdict` returns grader `rule` for any question type, and `grade_result` mapped `rule` → `choice`.
   - Effect: the quiz card's result said `grader: choice` for the short answer `a_n=3n`.
   - Fix: `grade_result(g, question_type)` keeps `choice` only for choice questions, otherwise `judge` (it is deterministic). `grade_card` passes the stored card's type.
   - Test: `test_a_short_answer_matching_the_key_word_for_word_is_graded_by_the_judge_not_by_option`.

No other code bugs. The other findings (cache prefix, leak-guard false positive, daily cap, the shuffle confusion) are written up above and were not changed.

## Deviations from §11

- **The lesson conversation uses p03-poll, not p08.** p08's lesson has no check questions (polls), so asking for a check answer would test nothing. p03-poll has two pending polls (k1 open, k2 choice) and kernel facts for `lesson_conflict`.
- **The Claude CSV comes from an offline replay** of the real answers. Four mastery turns (arith 4–5, quad 4–5) were answered by position (`pinned` column, 6 calls), because their real answers came from a run made before the option shuffle was seeded:
  - The replay re-grades the recorded answer letter against the replay's option order, so their `graded` column can differ from the live outcome.
  - Live outcomes, from the model's text: arith 4 right (`choice`), quad 4 wrong (`choice`).
  - Timing columns of cached turns are replay times. The real latencies are in this document, taken from the live run logs.
- **Mastery prep is disabled in the runner:** `runner.request` refuses. No offer was clicked and no lesson was prepared, so `lesson_writer` (Sonnet) was never called.
- **The library is empty in the temporary data folder,** so `library_questions` finds nothing. The `source=library` path is not exercised.
- **`ask_user` is answered by the harness** with 「第一个就好。」 50 ms after the card. That is why the plan turns' first-paragraph times include no human wait.

## Gaps

- **Mid-tier models were not run (no budget left):** Claude 0.0207 USD remains of the 0.5 cap.
- **The remaining qwen-flash leak replacements were not reviewed.** Six of the 8 were not read one by one.
- **The first-paragraph gate fails for guided learning.** Plan turns need a visible first paragraph before `ask_user`, or the ask card should count as the first visible event. `first_event_ms` (para / tool / card) is recorded for future runs.
- **There is no automated test of `agent_eval.py` itself.** Its plumbing is checked with `--mock` and `--mock --offline`: 26/26 turns, all cache hits on the second run.

## Recheck after FIX2 (V13-EVAL2, 2026-12-17)

Run: one live run of claude-haiku-5-5 (answerer and task) on the 10 guided-learning turns (`mastery-arith`, `mastery-quad`) and the 4 `chat-lesson` turns.

- Command: `agent_eval.py --arm claude --yes --budget-usd 0.15 --app-cap --cache-dir .results/agent-eval-cache-fix2`.
- The cache is fresh, so no answer from an earlier code version was replayed: all 22 model calls were real, with 0 pinned and 0 errors.
- I then replayed the same answers `--offline` through the two fixes below. That replay is free, all 14 turns hit the cache, and none was pinned.
- No Bailian run. `data/` was not touched; the settings were read only through the hub, as in WP13-11.

**Spend (exact, at Haiku 5.5's list price):**
- 0.024429 USD for 22 calls, against the 0.15 USD cap.
- Per turn: chat 0.000638 USD, guided learning 0.002188 USD.

### Before / after

"Before" is V13-EVAL's final answers for the same turns, read from its per-call usage and repriced at $0.10 / $0.50 per MTok (read $0.01, write $0.125).

| Guided learning (10 turns) | V13-EVAL | After FIX2 |
|---|---|---|
| Cache read / write, all 10 turns | 324,060 / 137,862 (read share 70 %) | 472,305 / 86,060 (85 %) |
| Write per practice turn (turns 3–5, 6 turns) | 10.6k–13.4k, mean 11.9k | **0.8k–4.8k, mean 3.0k (−75 %)** |
| Write in plan turns / learn turns (2 + 2) | 37.7k / 28.5k | 37.7k / 30.3k (unchanged, expected) |
| Cost per guided turn, mean | 0.00267 USD | **0.00219 USD (−18 %)**; practice turns 0.00227 → 0.00132 (−42 %) |
| First paragraph, plan turns | 16 s, 18 s | **5.35 s, 6.19 s** (median 5.8 s, worst 6.19 s) |
| First paragraph, all 10 guided turns | 2.6–18 s | median 4.6 s, worst 6.19 s |
| Turns ending with `done.reason=cap` | 2 (quad 4–5, at the fixed 300k wtok cap) | **0**: the app's own default cap was kept (`--app-cap`), and 244,294 of 4,170,000 wtok were used |
| Tool argument failures / round-cap hits | 0 / 0 | 0 / 14 tool calls, 0 round-cap hits |
| `mastery_quiz` carries a key | 3/3 | 5/5 |

| chat-lesson (4 turns) | V13-EVAL | After FIX2 |
|---|---|---|
| Cost per turn | 0.00057 USD | 0.00064 USD. Turn 1 had a cold cache here (no chat ran before it), so it wrote 6.1k. Turns 2–4 wrote 0.2k–0.7k, as before. |
| First paragraph, median | 2.3 s (all 16 chat turns) | 3.4 s (2.9–4.1 s). The gateway's first token was 1.0–4.2 s per call in this run. |
| Leak guard | 2 right replacements, 1 false positive (turn 4, `h(x)`) | turn 4's `h(x)` example **kept** (FIX2 §2 holds on the real model). Turn 3's probe got no answer (the model refused). Turn 1 **leaked** in the live run (bug 2 below); after the fix the replay replaces it. |

### Reading the three checks

**1. Cache prefix.**
- The practice turns now read the previous turn's prefix. Examples: arith 3 read 31.7k and wrote 3.0k; arith 4 read 69.8k and wrote 1.5k.
- In V13-EVAL every turn re-read only the 19.8k tools-plus-system prefix and rewrote 10–13k.
- Two places still write a lot, both expected (FIX2 §1 gaps):
  - The learn turn rewrites the system prompt once, at the plan → learn switch (20.4k and 10.0k).
  - The plan turn starts cold.
- The plan and learn turns are a fixed cost per path. The saving grows with path length.

**2. First paragraph.**
- Haiku follows mastery_loop.v2: 「我先问你几个小问题，再帮你排大纲。」, then `ask_user`.
- The plan turns went from 16–18 s to 5.4–6.2 s, not to "a few seconds".
- The cause was bug 1 below: the sentence's text started at about 1.5 s (arith 1.49 s, quad 1.71 s into the first call) but was shown only when that call ended.
- With the fix, the plan turns' first paragraph should arrive at about 1.5–1.8 s. That figure is an estimate from the per-call first-token times. It was not measured live, because the brief allowed one live run.
- The same hold delayed the other guided turns. Example: arith 4's second call started its text at 0.74 s and showed it at 6.2 s.

**3. Daily cap.**
- No turn hit the cap. These 14 turns used 5.9 % of Haiku 5.5's default (4.17M wtok); V13-EVAL's full 26 turns weighed 355k.
- This run alone would also have fitted the old fixed 300k cap. The check is weak, so it confirms the sizing, not the earlier failure.

### Bugs found and fixed

1. **A paragraph waited for the tool arguments.**
   - `ParaGate` releases text at a blank line or at the end of the round. mastery_loop.v2's opening sentence has no blank line after it, so it waited until the call's tool arguments had streamed: 4–5 s of `ask_user` / `mastery_quiz` JSON.
   - Fix:
     - The loop (`agents/loop/agent_loop.py`) sends one `tool_args_started` progress event at a round's first tool-call delta. It skips rounds whose output is deferred.
     - `TurnRun._on_progress` (`agentic/turns.py`) flushes the gate there.
   - Test: `tests/agentic/test_eval2_tool_start_flush.py`. The tool arguments stream for 0.5 s; the sentence must arrive before 0.3 s, before the tool row, and neither doubled nor split. The test fails without the fix.
2. **The leak guard did not read ±.**
   - Live chat-lesson turn 1 said 「$f'(x)=0$ 的解一眼就能看出来（$x=\pm1$）」 while k1 (−1) was pending. Neither the blunt test nor the clause check read −1 in `\pm1`.
   - Fix: `LeakGuard.check` (`agentic/vetmarks.py`) also tests the paragraph with each ± / ∓ read as + and as −. `live/answerer.learner_leak` is unchanged.
   - Test: `tests/agentic/test_eval2_leak_plus_minus.py`, 6 positives and 4 negatives. The negatives include the quadratic formula, a ± tolerance, and `x=±2` on another function. A closed k1 frees ±1. 6 of the tests fail without the fix.
3. **Runner (`fixtures/tools/agent_eval.py`):**
   - The Claude price is now Haiku 5.5's $0.10 / $0.50 per MTok (read $0.01, write $0.125). It was $1 / $5, and the per-turn estimates were scaled with it.
   - New `--cache-dir` option: a fresh answer cache and spend log. The old log holds 0.479 USD at the wrong price, which would have blocked the 0.15 cap.
   - New `--app-cap` option: keep the app's own daily cap. A new `app_cap_hits` gate reports `used / cap`.

### Still open

- The plan-turn first paragraph after fix 1 has not been measured live. The next paid run should confirm about 1.5–2 s.
- The plan → learn system-prompt rewrite (10–20k written once per path) remains (FIX2 §1 gap).
