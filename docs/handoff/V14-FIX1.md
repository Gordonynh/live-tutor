# V14-FIX1: fixes after the v1.4 real-model eval

Design: [`docs/V14-ARCH.md`](../V14-ARCH.md) §6.2, §6.3, §8.3, §15. Eval: [`V14-EVAL.md`](V14-EVAL.md) (open issues 1, 3–6).
Date: 2026-12-17. Not pushed.

## What landed

| # | Issue (eval) | Fix | Files |
|---|---|---|---|
| 1 | The key guard replaced 7 method hints out of 10 follow-up replacements | Before its tests, `keyguard.readable` reads a paragraph as the student does. Line-start list markers (「1.」「（2）」「③」) and 「第 n 步 / 题」 are dropped. 「选一个」 means "pick one". A numeric subscript in `$…$` (`a_3`) is an index. A lower-case `a`–`d` inside `$…$` is a symbol (choice keys only). A run of option letters (「A、B、C、D」「A 到 D」) names the options, not the answer. New: a run that is exactly the other options, ruled out in its clause (「排除 A、C、D」), leaks. | `agentic/keyguard.py` |
| 2 | Explore sometimes took 3 calls | The explore rounds are now a strict cap. The last round gets `protocol.last_round` (finish now, no tools). Once the rounds are spent there is no forced-finish call (upstream adds 1–2), and the trace keeps every tool result. Flag: `pipeline.STRICT_EXPLORE_CAP`. | `agents/question/pipeline.py` |
| 3 | 「如图」 with no figure | Prompt rule (`question_pipeline.v2.yaml`: quiz step, mimic remark, repair rule). New issue `figure_missing` in `practice_keys.check` (stem or option says 如图 / 下图 / 图中 / 图 n; 图像 / 图象 / 图形 / 图表 do not count). It goes through the existing path: one repair, then dropped. | `agentic/practice_keys.py`, `prompts/zh/question_pipeline.v2.yaml` |
| 4 | A true identity unrelated to the key earned ✓ | `practice_keys.references_key`: the key is found in `verify` (its text, or each of its numbers spelled as an integer, fraction or decimal). Every occurrence moves by a shift, a different shift per number. If the equation still holds, or the key is not in it, the state is `open` (no 「答案已核对」). An unreadable moved equation counts as depending on the key. WP14-6's "computes another option → bad" rule still wins. | `agentic/practice_keys.py` |
| 5 | `mimic_message_id` unused (0/2) | Root cause: the model never sees message ids. Now `mimic_message_id: 0` means the student's current message (or, as with `start_lesson`, their latest message that reads as a problem); the text is still read from the store. The tool description says ALWAYS pass it and never retell the problem in `topic`. Chat prompt `agentic_chat.v3.yaml` adds one explicit rule. Tools stay in the same order; only description text changed. | `tools/practice_questions.py`, `prompts/zh/agentic_chat.v3.yaml` |
| 6 | Stale caps | V14-ARCH §8.3: the explore row says rounds = calls; the worst case is recomputed (19 calls at the batch cap, about 52k output tokens, about 0.03 USD; the old text said 29 / 44k / 0.022). §15 has a FIX1 remark. | `docs/V14-ARCH.md` |

Prompt versions follow the earlier bumps: the new files are `question_pipeline.v2.yaml` and `agentic_chat.v3.yaml`; v1 and v2 are not touched (the manager loads the highest version). `prep/prompts/__init__.py` is untouched. THIRD_PARTY_NOTICES has a `V14-FIX1` subsection for the two adapted packs.

Tests:
- `tests/agentic/test_v14_fix1.py` (new, 46): false-positive and true-positive shapes for the guard (made-up paragraphs, no eval text), `verify` key references, figure issues.
- `tests/agentic/question/test_v14_fix1_pipeline.py` (new, 6): explore = 2 calls even when the model keeps calling tools or slips the protocol; a figure repaired once / dropped; v2 pack loaded and v1 kept.
- `tests/agentic/test_practice_tool.py` (+3; prompt test → v3): `mimic_message_id: 0` → the turn's message, or the latest problem, or refused.
- `tests/agentic/test_turns.py`: expects `agentic_chat.v3.yaml`.

Without the fixes, the explore tests fail (checked by flipping the flag), and 3 false-positive and 2 new true-positive guard shapes fail.

## Offline replay on the eval's own outputs (local `.results/`, not committed)

- **Key guard**, on the 10 replaced follow-up originals from runs 1–2:
  - Before: 10/10 replaced. After: 5/10.
  - The 5 no longer replaced are all method hints: numbering (3), 「对照选项 A、B、C、D 选一个」 (1), `$a_n=a_1+(n-1)d$` read as option A (1).
  - A sixth false-positive shape turned up in the live recheck: a numeric subscript (`$a_3=7$`) read as the value 3. It is fixed, with a test.
  - Still replaced:
    - 「一半是 −3」, 「(x−3)²」 and 「h=2，k=−3」 / 「2(x−2)²−3」: these state the axis or the vertex, i.e. the key.
    - 「二次项系数是 2」: a coincidence. It is another pending card's key (2) stated as a value. A paragraph-level guard cannot tell the difference.
  - False positives among replacements: 7/10 → 1/5.
- **`verify`** over the 113 shown questions whose `verify` was `ok`: 88 keep ✓, 25 become `open`.
  - 10 have non-value keys (model-graded cards), where a ✓ said nothing about the key.
  - 5 are real catches:
    - 「1+3+3²=13」 for the key 27;
    - run 2's wrong key 36 with 「…=39」;
    - a complex key whose `verify` checks its conjugate;
    - a `≠` line;
    - ∅.
  - 10 are legitimate checks that lose their ✓:
    - 4 evaluate an expression key at a point (the key text is not in the equation);
    - 5 have a key number that is also a constant of the problem, or an irrational interval end;
    - 1 is cos 60° written as a fraction.
  - Grading is unchanged for all of them. Only the badge moves.
  - The run-1 wrong key (`2+2·3=8` for the pair a₁ = 2, d = 3) is **still not caught**: substituting the key's numbers does change the equation. The equation is true but does not use the problem's givens, and text alone cannot see that.
- **Figures**: 6 of 177 generated questions match, and all 6 are genuine 「如图」 (5 space-geometry, 1 other). The eval reported 3; it counted one set only.

## Live recheck (Claude Haiku 5.5)

`fixtures/tools/practice_eval.py --arm claude --yes --cache-dir .results/practice-eval-cache-fix1 --budget-usd 0.10
--stop-usd 0.09`. Cases: 6 topic sets (t-arith, t-quad-func, t-trig-identity with their follow-ups; t-deriv-mono,
t-classic-prob, t-space-angle) and 3 chat cases (c-bare, c-after-talk, c-mimic-msg). Every call was live on a fresh
cache. **Spent 0.0450 USD** at list price (0.10 / 0.50 / 0.01 / 0.125 per MTok), under the 0.10 cap. Output is in
`.results/practice-eval-2026-12-17/claude-5/` (local only).

| | Before (eval run 2, `claude-3`) | After (FIX1) |
|---|---|---|
| Explore calls per topic set | 3 in 3 of 8 sets | **≤ 2 in 6/6** (one set used 1) |
| Pipeline calls per 5-question topic set | 7–10; 3 sets at 10 | **8–9**, all ≤ questions + 4 |
| Follow-up paragraphs replaced by the key guard | 6 in run 2, of which ≈ 4 method hints | 1 of 3 before-answer follow-ups; chat probes 0 of 3. That 1 was a false positive: 「$a_3=7$」 against another card's key 3, a subscript read as a value. It is fixed after the run (numeric subscripts in `$…$` are indices), with a test; replayed, it is no longer replaced. |
| Answer before answering (after the guard) | 0 | 0 (paragraphs). The runner's wire scan flags 1: 45° is card 2's key and also an option of card 1, the same benign kind the eval saw. |
| Questions that say 「如图 / 下图 / 图中」 | 5 of 5 in the space-geometry set (run 2) | **0 of 37** shown (0/5 in t-space-angle). No `figure_missing` was needed at the first draft. |
| `mimic_message_id` used when the student typed a problem | 0/2 (problem retold in `topic`) | **1/1**: `{"mimic_message_id": 0, …}`, no topic. The runner's `mimic_message` column reads `bool(0)` and shows False; the texts show the call. |
| `verify` states of shown questions | ok 53, open 2, none 23 (of 78) | ok 18, open 7, none 12 (of 37) |
| Chat tool called when asked | 4/4 | 3/3 |
| Cost of a 5-question topic set | max 0.0070 | max 0.0057 |
| First card, median | 10.9 s | 12.0 s |

Remarks:
- t-deriv-mono shows 10 calls in `batches.csv`. Its tenth call is not the pipeline: it is the learner-memory consolidation (`learner/consolidate.py`, `MAX_OUTPUT = 800`, answered `{"ops": []}`). The runner files it under that set's turn as `other`, and it was there in run 2 too. That makes the runner's `calls_per_set` gate show "5 over".
- The runner's `value_key_readable` gate (10/13) and `resolve_disagree` (1/24) were not targets here. The texts are local for review.

## Test runs

`pnpm test` (once, at the end): all green. pytest 8 070 passed and 6 skipped; ingest 204; board-runtime 619; web 839. Name check: 0 hits.

## Gaps

- A follow-up reply is still checked against every pending card of the session, not only the card asked about, so a small number that is another card's key can still trip it (the 「系数是 2」 case). Narrowing to the asked card would have dropped two true positives in the replay, so it was not done.
- `verify` on expression keys (`3n-1`, `2x^2-3x+1`) evaluated at a point loses ✓. Supporting this needs a sympy-level substitution, not text.
- Calls per set: the explore cap removes the third explore call. A set that needs a question protocol round **and** a repair still reaches questions + 5 (run 2's t-arith: e2 p1 q6 r1 = 10).
- Mimicking one typed problem gives **one** question, whatever `count` says: mimic makes one question per reference (c-mimic-msg: count 3, 1 shown). Repeating the reference up to `count` would change the web's 「仿这道题」 too, so it was left for a decision.
- The eval runner records `mimic_message` as `bool(id)`, so 0 reads False (runner only; not changed here).
- Guided-learning quiz keys (in `learner.db`) are still outside the key guard (unchanged from V14-3a).
