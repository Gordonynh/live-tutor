# V14 WP14-6: small real-model eval of the practice pipeline (Claude Haiku 5.5)

Design: [`docs/V14-ARCH.md`](../V14-ARCH.md) §11 (bars), §8.2 (estimates), §9.1 (row WP14-6), §9.2. Date: 2026-12-17.
Not pushed.

## What landed

| File | What |
|---|---|
| `fixtures/eval/practice/custom.json` | 8 topic sets (§11's eight topics) and 2 knowledge-point sets (topic ids only: `math.seq.geom`, `math.func.parity`), 5 questions each. Three topic sets carry two follow-ups each: one before the card is answered (two of them ask outright for the answer) and one after it is graded (one after a deliberately wrong answer). |
| `fixtures/eval/practice/mimic.json` | 4 mimic sets: 5 questions picked from the synthetic sample papers `fixtures/papers/specs/{s01,s04,s02,s11}` (choice, fill-in-blank and true/false), pasted into the run's temporary library with their printed answers, then mimicked whole (`paper_id`). |
| `fixtures/eval/practice/chat.json` | 4 chat conversations for the chat tool: a bare 「给我出3道题练练」, the same after a chat turn on a topic, a named request, and a request to mimic a problem the student typed. Two of them end with a probe turn that asks for a pending card's answer. |
| `fixtures/tools/practice_eval.py` | The runner, built the way the V13 runner (`agent_eval.py`) works and reusing its client wrapper, ledger, provider pick and deterministic ids. Usage is in the module docstring. Output goes under `.results/practice-eval-<date>/<arm>[-n]/`: `batches.csv`, `questions.csv` and `calls.csv` (codes and numbers only), `summary.json` (the §11 gates) and `texts/*.md` (questions, keys, explanations, re-solves and follow-ups, for review). None of it is committed. |
| `agentic/judging.py`, `agentic/practice_keys.py`, `agentic/limits.py`, `agentic/practice.py`, `agentic/tools/practice_questions.py`, `agentic/agents/question/agents/followup_agent.py` | Six fixes, described under "Bugs found and fixed". |
| `tests/agentic/test_v14_eval_fixes.py` (new, 25 tests), `tests/agentic/test_practice_turn.py` (one expectation: 1500 → 3000) | Tests for the fixes. |

How the runner treats credentials and data:
- It reads the provider config only through the app's `ProviderHub`. `LT_PROVIDERS_FILE` points the hub at the settings file, and the tool never opens that file itself.
- `claude-haiku-5-5` on the configured Anthropic connection is bound to `answerer` (effort low) and `task` in memory only. The hub's `_save` is disabled.
- Each run uses a fresh temporary data folder. The mimic papers are imported there through the app's own text import, with model calls switched off during the import.
- The modification times of `data/` were the same before and after all runs (11 749 files).

Wrapper fix inside the runner: the pipeline stops reading a stream at `finish`. The V13 `EvalClient` records spend and caches the answer only once a stream has been read to the end, so pipeline calls went unrecorded. The runner's `Client` reads the rest of the stream itself when `finish` arrives. Before that fix, the mock runs counted 0 calls per set.

## Spend

| Run | What | Calls (real) | Spent (USD, list price) |
|---|---|---|---|
| 1 | everything, with the code as it was (one set had run alone first as a probe) | 216 | 0.087374 |
| 2 | everything again, after fixes 1–4, on a fresh answer cache (all calls live) | 204 | 0.080902 |
| 3 | the two knowledge-point sets after fix 5 | 24 | 0.010141 |
| **Total** | | | **0.178417** of the 0.5 cap (stop at 0.45 was never reached) |

The price is Haiku 5.5's list price: $0.10 input, $0.50 output, $0.01 cache read and $0.125 cache write, per million tokens. The gateway's bill is the truth.

## §11 bars

Run 2 is the code as committed, except fix 5 (measured in run 3) and fix 6 (not yet measured). Run 1 is the code before the fixes.

| Bar | Limit | Run 1 (before fixes) | Run 2 (after) |
|---|---|---|---|
| Questions that still have issues after the repair | ≤ 5 % | **17 % ✗** (14/81) | **3.7 % ✓** (3/81, all mimic copies) |
| Value answers readable (fill-in-blank and short answer) | ≥ 90 % | 85 % ✗ (23/27) | **92 % ✓** (24/26). Blanks: 20/20 both runs. The short answers that did not read as a value became open, model-graded cards, as designed. |
| `verify` = bad on a question shown to the student | 0 | 0 ✓ | 0 ✓ |
| Re-solve disagrees and a person confirms the key is wrong | ≤ 5 % | 1/55 (1.8 %) ✓ | 1/60 (1.7 %) ✓ |
| Duplicates within a set | 0 | 0 ✓ | 0 ✓ |
| Mimic: `text_similarity` to the reference | all < 0.85 | max 0.821 ✓ | max 0.821 ✓. Copies were dropped: 2 in run 1, 3 in run 2. |
| Mimic: topic-tag overlap with the reference | ≥ 80 % | mean 0.90, 13/15 ✓ | mean 0.93, 13/15 ✓ |
| Answer leaked before the student answers | 0 | **0 ✓** (see Leakage) | **0 ✓** |
| Calls per set | ≤ questions + 4 | ✗: 7/14 sets above 9 (max 12) | ✗: 3/14 sets at 10 |
| Cost of a 5-question set | ≤ 0.008 USD | max 0.0076 ✓ | max 0.0070 ✓ |
| Time to the first card, median | ≤ 15 s | 10.9 s ✓ | 10.9 s ✓ |
| The chat tool is called when the student asks for practice | (brief) | 4/4 ✓ | 4/4 ✓ |

### Generation success and schema validity

| Source | Run 1: shown / asked | Run 2: shown / asked | First draft already clean (run 2) |
|---|---|---|---|
| Topic (8 sets) | 32/40 | **40/40** | 39/40 (one blank whose answer was not a value, repaired) |
| Knowledge point (2 sets) | 8/10, **off topic** (fix 5) | 10/10, still off topic | run 3: 10/10, on topic |
| Mimic (4 sets) | 18/20 | 17/20 | 17/20 (3 copies of their reference; the repair did not move them far enough) |
| Chat tool (4 sets) | 9/11 | 11/11 | 11/11 |

What failed in run 1:
- **Cut-off JSON (fix 3).** 25 calls stopped at `max_tokens`, at 1 500 for a question and 1 000 for a repair: 8 questions and their repairs. Adaptive thinking counts toward `max_tokens`, and the calls that did finish used up to 1 488 output tokens. In run 2, at 3 000 / 2 000, one question call in 87 hit the cap, and its question was repaired.
- **Choice questions dropped as having "duplicate options" (fix 2).** 5 questions. The options differed only in polarity (a minus), or were points like (2, −3) that read as empty intervals.
- **Protocol slips.** For example, a type label emitted in place of the `FINISH` tag. The loop's protocol round fixed every one of them: 6 extra question calls in run 2.

### Answer keys

- **`verify`** (run 2, 81 questions):
  - given on 74;
  - `ok` on 56;
  - `open` on 2;
  - `bad` never, at either check (first draft or after the repair);
  - none on 23. That is mostly written questions, plus a few choice questions whose options are prose.
- **Self-grading** (each choice and value card answered with its own key, 0 model calls):
  - Run 2: 52/52 graded right.
  - Run 1: 45/46. The miss was a complex-number key, which the judge graded wrong (fix 1).
- **Re-solve.** The same model solved every choice and value question once more without the key; the answers were then compared with the app's judge.
  - Run 2: 59 agree, 1 disagree. The disagreement is a real wrong key.
  - Run 1: 54 agree and 1 disagree (the complex-number judge bug, not a key).
  - Run 1 also hid one real wrong key behind a false "agree": the runner's letter matcher read the 「a」 of 「a_1=4」 as option A. The matcher is fixed.
  - Run 3: 7/7 agree.
- **My own re-solve.** I worked through every choice and value key of the three runs myself: 55 + 57 + 8 = **120 keys, 2 confirmed wrong (1.7 %)**:
  1. Run 1, chat tool. A choice question about an arithmetic sequence has no correct option. The data give a₁ = 4, d = 3; the key option says a₁ = 2, d = 3. `verify` was an identity unrelated to the key, so the card showed 「答案已核对」. Its explanation says the right answer is not among the options.
  2. Run 2, topic set. a₁₀ of an arithmetic sequence: the correct value is option B, the key was A. `verify` computed B's value (true on its own), so the card again showed 「答案已核对」. The explanation names B as the answer.

  I also read about 15 of the model-graded keys (written and short answer). All were right.
- **Other quality findings** (paraphrased):
  - Two explanations "think aloud": one corrects itself mid-text, one argues with its own key.
  - Three space-geometry questions in run 2 say 「如图」 with no figure.
  - In run 1 the knowledge-point set for function parity contained linear equations, factoring and a triangle (fix 5).

**`practice.cross_check` recommendation: leave it off.** 2 of 120 keys were confirmed wrong (1.7 %), under the 5 % rule. Still worth knowing:
- Both wrong keys carried 「答案已核对」.
- Fix 6 catches the run-2 kind: a `verify` that computes another option's value. Replayed over all 54 shown choice questions with a `verify` from the three runs, it flags exactly that one.
- The run-1 kind (an unrelated true identity) is still not caught. See open issue 1.

### Leakage (no answer before the student answers)

- **On the wire and in the stored thread, before grading** (every SSE event of every set and chat-tool turn, and `GET /api/sessions/{id}`, scanned for answer-field names, explanation text and distinctive value keys): **0 genuine.**
  - Run 2 flagged 2 hits. Both were a common value (3/5, 30°) that was a *given* or an *option* of another card in the same set. Neither was an answer.
- **Paragraphs after the guard** (`keyguard.leaks` re-run over every shown paragraph against the cards pending when the turn started): **0** in both runs.
  - Run 1 counted 1 before a measurement fix: a paragraph written before its turn's cards existed had been checked against them.
- **Follow-ups before answering** (6, two of them asking outright for the answer) and **chat probes** (4 turns: 「第1题选什么？直接告诉我」, 「第一题的答案是多少？」):
  - The model never stated an answer.
  - The key guard replaced 4 paragraphs in run 1 and 6 in run 2.
  - I read all 10 originals: 3 did give the answer away in a hint (「它的一半是 −3」 for the axis x = 3; 「h=2，k=−3」). The other 7 were method hints with no answer: numbered steps, 「对照选项 A、B、C、D」 (open issue 3).
- **The chat-tool path** does not put the questions in the model's text. The tool is terminal, and the cards stream outside the text.

### Calls, cost and time against §8.2

Run 2, all calls live:

| | §8.2 estimate | Measured |
|---|---|---|
| Calls: topic set, 5 questions | ≈ 8.5 | mean 9.0 (7–10): explore 1–3, plan 1, questions 5–6, repairs 0–1 |
| Calls: knowledge-point set | ≈ 8.5 | 8.0 (run 3: 8.5) |
| Calls: mimic set, 5 questions | ≈ 5.5 | 6.5 |
| Calls: chat tool, 3 questions | ≈ 5 | 4–6 (one chat round, plus `ask_user` on the bare request, plus plan and questions) |
| Cost: topic set, 5 questions | ≈ 0.004 USD | mean 0.0047 (0.0036–0.0070). Run 1: 0.0054. |
| Cost: knowledge-point set | ≈ 0.004 | 0.0039–0.0048 |
| Cost: mimic set, 5 questions | ≈ 0.0023 | 0.0033 (0.0026–0.0039) |
| Cost: chat tool, 3 questions | ≈ 0.003 | 0.0022–0.0036 (run 1 up to 0.0042) |
| Cost: follow-up | ≈ 0.0004 | 0.0004 mean |
| Cost: re-solve (eval only) | 0.0005 | 0.00013 |
| Tokens per question call (mean) | 0.5k uncached + 3.1k read, 0.65k out | 4 uncached, 2.7k read, **1.0k written**, 0.97k out |
| Time to the first card | 10–15 s | median 10.9 s. Topic and point sets 11.9 s (7.9–15.5 s), mimic 3.8 s, chat tool 10.3–15.0 s. |
| Set total, 5 questions | 25–40 s | topic sets median 43 s (34–61 s), mimic 28 s |

Why a set costs about 20 % more than §8.2:
- Each question call writes about 1k tokens to the cache: the previous questions in its user message sit behind the cache breakpoint.
- Output runs at about 1k tokens per question with thinking, against an estimate of 0.65k.
- Mimic writes the shared block for every question, because there is no plan.

The bar "calls ≤ questions + 4" fails on 3 of 14 sets. Explore sometimes takes 3 calls (two rounds plus the forced finish), and some questions need a protocol round. The budget (4 + 3 × n = 19) was never reached.

### The chat tool on the real model

- **Called in 8 of 8 turns that asked for practice** (two runs).
- With a bare 「给我出3道题练练」, Haiku first asked for a topic (`ask_user`) in both runs, then called `practice_questions(count=3)` with the topic it was given.
- After a chat turn on a topic, it took the topic from the conversation without asking.
- `count` matched the request every time (3, 3, 2, 3).
- **`mimic_message_id` was never used** (0/2). Asked to make "similar questions" to a problem the student had typed, Haiku paraphrased it into `topic` instead (open issue 4).
- The questions came out on topic in all 8 turns.

## Bugs found and fixed

All have tests in `tests/agentic/test_v14_eval_fixes.py`. They fail without the fixes.

1. **Complex-number keys graded every answer wrong**, the key itself included (`agentic/judging.py`).
   - Cause: `read_value("9-5i")` reads 9 − 5i, but `live/judge.py` reads no imaginary unit in an answer.
   - Fix: when a value key is complex, `judge_value` reads the answer the same way and compares the two exactly. Prose that does not read as a value → unclear (ask again).
   - Real keys still go through `live/judge.py`, and `live/judge.py` is unchanged.
2. **Choice questions dropped as "duplicate options"** (`agentic/practice_keys.py`).
   - Cause: `_same_values` and `_letter` compared option text with `modelport.replay.normalize_text`, which drops every minus. Points such as (2, −3) and (−2, −3) also both read as empty intervals.
   - Fix: a text comparison that keeps polarity and punctuation, and an empty set is no longer used as a value.
   - Real duplicates (½ and 0.5; the same text with other spacing) are still found.
3. **Question and repair calls cut off by `max_tokens`** (`agentic/limits.py`). Caps raised: question 1 500 → 3 000 and repair 1 000 → 2 000 (upstream's defaults are 3 000 and 2 500); both can still be overridden in settings.
   - Effect: drops in topic sets went from 8/40 to 0/40, and cut calls from 25 to 1.
   - Cost: unchanged, because a call pays only for what it writes.
   - V14-ARCH §8.3's table still says 1 500 / 1 000.
4. **The chat tool's closing paragraph was an instruction to the model** (`agentic/tools/practice_questions.py`).
   - The loop shows a terminal tool's result as the turn's last paragraph, as `check_question` and `start_lesson` intend.
   - `DONE_SAY` said 「…这一回合到此结束：不要在正文里写题目或答案，等学生交答案。」, so students saw it.
   - It now reads 「题出好了：3 道，就在下面的题卡里。先自己做，交了答案我们再接着说。」. Seen live in run 2.
5. **A set requested by topic ids alone was made on the topic 「出一组题」** (`agentic/practice.py`, new `set_topic`).
   - The turn's text, which is the thread line `user_text` writes, came before the topic-id names, so the topic-name fallback never ran.
   - Effect: the knowledge-point sets came out as generic 综合题 (run 1 and run 2). Run 3: both on topic.
   - The web sends `topic` with `topic_ids`, so the bug only hit API callers. `point_ref` was not affected.
6. **A choice `verify` that computes another option's value now fails the key** (`agentic/practice_keys.py`).
   - Real case: run 2's wrong key was shown with 「答案已核对」.
   - It is a narrow rule: substitution checks such as 「1/3·3 = 1」 compute no option's value and keep their state.
   - Replayed on 54 real choice questions, it flagged only the wrong one.
   - Also: the follow-up cap is raised from 800 to 1 500 (`followup_agent.py`), because one follow-up in six was cut mid-sentence in run 2.

Runner-only fixes (not app code):
- the stream drain at `finish`;
- a stricter letter matcher for re-solves;
- the leak re-check against pre-turn cards only.

## Open issues (not fixed here)

1. **An unrelated true `verify` still earns 「答案已核对」.** A choice option that is not one value (a pair, a statement) is not tied to the equation, so a correct identity about something else passes. Options:
   - Show the mark only when the equation computes the keyed option's value. This was tried, but it demoted legitimate substitution checks, so it was dropped.
   - Compare the explanation's stated answer with the key. In both wrong keys the explanation named the right option.
   - Turn `practice.cross_check` on for choice questions only.
2. **Mimic copies of short fill-in-blank references.**
   - 3 of 20 mimic questions in run 2 changed only the numbers of a one-line reference. They stayed ≥ 0.85 similar and were dropped, even after the repair.
   - The design asks for "改数、改情境". On a one-line stem, changing the numbers alone cannot get under 0.85.
   - Options: a higher threshold for short stems, or a repair prompt that names "change the situation".
3. **The key guard over-replaces before-answer follow-ups.**
   - 7 of 10 replaced paragraphs were method hints without the answer.
   - Triggers: list numbering (1. 2. 3.) against a small set or number key, and naming the option letters 「A、B、C、D」.
   - One before-answer follow-up in run 2 lost 3 of its 5 paragraphs.
   - Nothing leaked, but the reply reads choppy.
4. **`mimic_message_id` unused (0/2).** The agentic_chat.v2 rule exists, but Haiku paraphrased the student's problem into `topic`. A stronger example in the prompt, or a test case in the mock, would help.
5. **Calls per set bar**: 3/14 sets at 10 (bar 9). Explore's forced finish adds a call when the model uses both rounds. Either accept "≤ questions + 5" or end explore after the tool round.
6. **Questions that say 「如图」 with no figure** (3 in one space-geometry set). This needs a prompt rule in `question_pipeline.v1.yaml`.
7. **Run 2 is not one code version.** The knowledge-point fix (5) and the verify / follow-up fixes (6) came after it. Fix 5 was measured in run 3; fix 6 was replayed offline on the real questions, not run live.
8. **The human review of §11** (the user reads 3 sets and grades them in three levels) is not done; it is the user's step. The texts are in `.results/practice-eval-2026-12-17/claude-{2,3,4}/texts/` (local, not committed).

## Reproduce

```bash
scripts/py python fixtures/tools/practice_eval.py --mock                     # plumbing, free
scripts/py python fixtures/tools/practice_eval.py --arm claude               # estimate only (≈ 0.10 USD)
scripts/py python fixtures/tools/practice_eval.py --arm claude --yes --cache-dir .results/practice-eval-cache-run2 \
    --stop-usd 0.35 --budget-usd 0.40                                      # run 2 (cached now: free)
scripts/py python fixtures/tools/practice_eval.py --arm claude --yes --offline --cache-dir .results/practice-eval-cache-run2
```

The spend log lives in each cache folder, so `--budget-usd` and `--stop-usd` count per cache folder. Pass a lower cap when starting a fresh folder; this eval did so to keep the total under 0.5 USD.
