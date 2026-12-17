# Third-party notices

Source code from other projects that is copied or adapted into this repository. Libraries used as
ordinary dependencies (installed by uv / pnpm, not copied) are listed with their licences in
[`README.md`](README.md) §「许可与第三方声明」.

## DeepTutor

- Project: [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor)
- Version used: 1.6.15 (a local checkout, commit `2f1cfecfc57e0d8ee8c9830a0d97ab815fa80dd3`)
- Licence: Apache License 2.0 — full text in [`licenses/DeepTutor-LICENSE.txt`](licenses/DeepTutor-LICENSE.txt)
  (a verbatim copy of DeepTutor's `LICENSE`), also at <https://www.apache.org/licenses/LICENSE-2.0>.
- Copyright: Copyright 2025 Data Intelligence Lab, The University of Hong Kong
- NOTICE file: DeepTutor ships none, so there is no NOTICE text to carry.

Every file that contains code copied or adapted from DeepTutor starts with the line

    Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.

followed by the DeepTutor source path(s) and a one-line description of the changes (Apache-2.0
§4(b): modified files carry a prominent notice that they were changed). The table lists those files;
rows are added whenever code is copied (v0.4: docs/handoff/V04.md §4).

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/providers/base.py` | `deeptutor/services/llm/provider_core/base.py`, `deeptutor/services/llm/exceptions.py` | provider interface, transient-error retry policy, error classes (reduced); v1.3 (WP13-1): tool calls, tool results and thinking blocks as message fields, the streamed-event type |
| `services/tutor/tutor/providers/presets.py` | `deeptutor/services/provider_registry.py` | vendor names and default base URLs |
| `services/tutor/tutor/providers/errors.py` | `deeptutor/services/llm/error_mapping.py`, `deeptutor/services/llm/provider_core/base.py` | error classification by SDK class name and status, Retry-After parsing, transient retry loop |
| `services/tutor/tutor/providers/discovery.py` | `deeptutor/services/settings/provider_probe.py`, `deeptutor/services/llm/utils.py`, `deeptutor/services/llm/capabilities.py` | model listing probe, discovery URLs, metadata classification, auth headers, vision name prefixes; v1.3 (WP13-1): tool support per vendor (`supports_tools`) |
| `services/tutor/tutor/providers/store.py` | `deeptutor/services/config/model_catalog.py` | atomic settings write, secret mask and restore, connection ids |
| `services/tutor/tutor/providers/anthropic.py` | `deeptutor/services/llm/provider_core/anthropic_provider.py` | client construction, message and image conversion, turn merging, streamed event loop with idle guard; v1.3 (WP13-1): tool definitions and choice, `tool_use` / `tool_result` blocks, thinking-block replay, tool cache marker |
| `services/tutor/tutor/providers/openai_compat.py` | `deeptutor/services/llm/provider_core/openai_compat_provider.py`, `deeptutor/services/provider_registry.py` | client construction, message sanitising, temperature and max_completion_tokens rules, stream chunk parsing; v1.3 (WP13-1): tools and tool choice, tool-call id normalising, `reasoning_content` replay, streamed `delta.tool_calls` accumulation, forced-choice fallback (also `deeptutor/services/llm/request_compat.py`) |
| `services/tutor/tutor/providers/api.py` | `deeptutor/api/routers/settings.py` | masked-key restore for unsaved forms, no upstream text in errors |
| `services/tutor/tutor/tts/openai_compat.py` | `deeptutor/services/voice/adapters/openai_compat.py`, `deeptutor/services/voice/config.py` | `/audio/speech` request, format table, JSON-labelled audio |
| `services/tutor/tutor/voice/stt.py` | `deeptutor/services/voice/adapters/openai_compat.py`, `deeptutor/services/voice/base.py` | `/audio/transcriptions` multipart upload, text / json / verbose_json parsing, content-type normalisation |
| `services/tutor/tutor/tts/speech_http.py` | `deeptutor/services/voice/base.py`, `deeptutor/services/llm/provider_core/base.py` | `join_audio_path`, never echoing upstream bodies, transient-error retry |
| `services/tutor/tutor/tts/wav.py` | `deeptutor/services/voice/audio.py` | `pcm_to_wav`, PCM content-type parsing |
| `services/tutor/tutor/tts/vendor_minimax.py` | `deeptutor/services/voice/adapters/minimax.py` | `t2a_v2` request and response checks |
| `services/tutor/tutor/tts/vendor_volcengine.py` | `deeptutor/services/voice/adapters/volcengine.py` | request headers, SSE loop, completion code |
| `services/tutor/tutor/tts/vendor_dashscope.py` | `deeptutor/services/voice/adapters/dashscope.py` | WebSocket URL, run-task / finish-task protocol, task-started check, framed audio upload, sentence parsing |
| `services/tutor/tutor/voice/api.py` | `deeptutor/services/voice/discovery.py` | MiniMax voice listing request and response groups, documented-voices-only rule |
| `apps/web/src/settings/VoicePanels.tsx` | `web/components/settings/VoicePreviewPanel.tsx` | keyed preview request invalidated by a new choice, abort on unmount, object-URL release |
| `apps/web/src/settings/shared.tsx` | `web/components/settings/RegistryControls.tsx` | the probe result line (status class and role on one element) |
| `services/tutor/tutor/sessions/store.py` | `deeptutor/services/session/sqlite_store.py`, `deeptutor/services/session/organization.py` | sessions / messages tables with `ON DELETE CASCADE`, commit-and-close connection wrapper, preferences JSON merge (pinning), literal `INSTR(LOWER(..))` search (reduced: no turns, events, workspaces, soft delete) |
| `services/tutor/tutor/sessions/search.py` | `deeptutor/services/session/search.py` | query normalisation and bounded excerpt around the match |
| `services/tutor/tutor/sessions/api.py` | `deeptutor/api/routers/sessions.py` | list / get / rename / delete route shape, 404 for unknown sessions |
| `apps/web/src/chat/groups.ts` | `web/lib/relative-time.ts`, `web/lib/session-organization.ts`, `web/components/SessionList.tsx` | local calendar-day buckets on a UTC axis (daylight-saving safe), pinned first then by recency |
| `apps/web/src/chat/groups.test.ts` | `web/tests/session-calendar-groups.test.ts` | the daylight-saving day-bucket cases |
| `apps/web/src/chat/Sidebar.tsx` | `web/components/SessionList.tsx`, `web/components/sessions/OrganizedSessionList.tsx`, `web/components/sessions/SessionActionsMenu.tsx` | day-bucket headings, inline rename (Enter / blur commits, Escape cancels), one row menu at a time, rename / pin / delete items, delete confirmation |
| `services/tutor/tutor/prep/harness/analyze.py` | `deeptutor/agents/math_animator/pipeline.py`, `deeptutor/services/model_selection/task_agent.py` | structure only: an analysis stage before design and code; small calls on a fast task model, the main model when none is configured |
| `services/tutor/tutor/prep/harness/pipeline.py` | `deeptutor/agents/math_animator/pipeline.py`, `deeptutor/agents/math_animator/retry_manager.py` | structure only: fixed stages driven by code, one prompt per stage, trace callback, record-only review; the repair model falls back to the main model |
| `services/tutor/tutor/prep/harness/review.py` | `deeptutor/agents/math_animator/pipeline.py`, `deeptutor/services/model_selection/task_agent.py` | structure only: a review stage whose findings are recorded and never acted on (`_record_only_review`); small calls on a fast task model |
| `services/tutor/tutor/prep/harness/retry.py` | `deeptutor/agents/math_animator/retry_manager.py` | structure only: bounded repair loop fed with the checker's errors, non-retryable failures told apart first |
| `services/tutor/tutor/prep/harness/session.py` | `deeptutor/capabilities/solve/session.py`, `deeptutor/capabilities/solve/tools.py` | structure only: committed plan, completion gate per step, replan budget given by code |
| `services/tutor/tutor/learner/ids.py` | `deeptutor/services/memory/ids.py` | ULID-style time-ordered ids and `m_` entry ids, copied unchanged (v1.0; learner, evidence and run ids added) |
| `services/tutor/tutor/learner/mastery.py` | `deeptutor/learning/mastery.py` | `compute_mastery`, copied unchanged (v1.0, WP10-B) |
| `services/tutor/tutor/learner/retention.py` | `deeptutor/learning/scheduler.py`, `deeptutor/learning/models.py` | `SpacedRepetitionScheduler` (`schedule_review`, `retrievability`, `forgetting_risk`, `replay`, `_resolved_quality`) and `RepetitionState`; one knowledge type with intervals 1, 3, 7, 14, 30 days, dataclasses instead of pydantic, no debug mode (v1.0, WP10-B) |
| `services/tutor/tutor/learner/ops.py` | `deeptutor/services/memory/ops.py` | add / edit / delete ops, whole-batch validation before applying, edit-delete conflicts rejecting the batch; citation syntax and length limits changed (v1.0, WP10-C) |
| `services/tutor/tutor/learner/document.py` | `deeptutor/services/memory/document.py` | Markdown export / import of entries with footnote citations and `<!--m_…-->` anchors (v1.0, WP10-C) |
| `services/tutor/tutor/learner/guards.py` | `deeptutor/services/memory/consolidator/guards.py` | the Chinese absolute-wording list and the per-run budget; words that judge the person added (v1.0, WP10-C) |
| `services/tutor/tutor/learner/runs.py` | `deeptutor/services/memory/consolidator/runs.py` | one run per learner at a time, cancellation; no event replay (v1.0, WP10-C) |
| `services/tutor/tutor/learner/recall.py` | `deeptutor/services/memory/recall.py` | read-only timestamps given as days ago, label length caps (v1.0, WP10-D) |
| `services/tutor/tutor/learner/profile.py` | `deeptutor/multi_user/learner_profile.py` | `normalize_profile` checks (length, control characters) and the untrusted-data opening line of `prompt_block`; other fields, no age (v1.0, WP10-C) |

DeepTutor's own `THIRD_PARTY_NOTICES.md` lists three third-party sources (CSSwitch, MIT —
Codex OAuth login; Hermes Agent, MIT — Feishu / WeCom bot registration; thinking-orbs, MIT —
`web/vendor/thinking-orbs/`). None of those parts is copied here, so none of their notices
applies; anyone copying from those DeepTutor files must add the matching MIT notice to this file.

### WP13-1 Provider tool calls (v1.3)

No new files from DeepTutor. The tool-calling code restored into `providers/base.py`, `anthropic.py`,
`openai_compat.py` and `discovery.py` (from `deeptutor/services/llm/provider_core/{base,anthropic_provider,openai_compat_provider}.py`,
`deeptutor/services/llm/capabilities.py`, `deeptutor/services/llm/request_compat.py`) is covered by those files' rows
above, which now say so.

### WP13-4 Markdown and maths (v1.3)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `apps/web/src/chat/mathNormalize.ts` | `web/lib/latex-normalize.ts`, `web/lib/latex-commands.ts` | the maths delimiter normaliser (code masking, backticked / bare LaTeX, `\(…\)` / `\[…\]`, stray-dollar escaping); the KaTeX command table replaced by the macro names of our MathJax packages (base, ams, mhchem), `\ce` / `\pu` added as triggers |
| `apps/web/src/chat/mathNormalize.test.ts` | `web/tests/latex-normalize.test.ts` | the normaliser cases, rewritten for vitest |
| `apps/web/src/chat/markdownFix.ts` | `web/lib/markdown-display.ts` | Chinese emphasis boundary repair (with the streaming variant), malformed bold labels, ATX headings, dense `\uXXXX` runs, invisible-control stripping, the URL transform (narrowed to http / https / mailto) |
| `apps/web/src/chat/markdownFix.test.ts` | `web/tests/markdown-display.test.ts` | the cases of the functions taken, rewritten for vitest |

### WP13-0 Contracts, storage, names (v1.3)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/learner/migrations/0002_mastery.sql` | `deeptutor/learning/storage.py` | the `mastery_*` table definitions and indexes, the one-open-question and one-path-per-conversation unique indexes; `learner_id` on every table, `owner_session_id` in the CREATE, `topic_id` / `rule_tags_json` added, no sources / reading / migration tables (v1.3, WP13-0) |

## Binary assets shipped with the web app (v0.7)

`scripts/fetch-voice-models.mjs` copies two files out of `node_modules` (never from the network), checks
them against pinned SHA-256 sums and the build emits them under `dist/voice-models/` (in dev they are
served from `node_modules`). They are not modified.

| Shipped file | Taken from | Licence |
|---|---|---|
| `voice-models/silero_vad_v5.onnx` | npm `@ricky0123/vad-web` 0.0.31 (`dist/silero_vad_v5.onnx`), which redistributes the Silero VAD v5 model ([snakers4/silero-vad](https://github.com/snakers4/silero-vad)) | Silero VAD: MIT, Copyright (c) 2020-present Silero Team — text in [`licenses/silero-vad-LICENSE.txt`](licenses/silero-vad-LICENSE.txt); the npm package: ISC — text in [`licenses/vad-web-LICENSE.txt`](licenses/vad-web-LICENSE.txt) (the package declares ISC but ships no LICENSE file, see the note there) |
| `voice-models/ort-wasm-simd-threaded.wasm` | npm `onnxruntime-web` 1.31.1 (`dist/`) | ONNX Runtime itself: MIT, Copyright (c) Microsoft Corporation — text in [`licenses/onnxruntime-LICENSE.txt`](licenses/onnxruntime-LICENSE.txt); plus the libraries statically linked into the wasm, see below |

**The ORT wasm is not "just MIT".** It is a static build of ONNX Runtime together with the third-party
libraries ONNX Runtime vendors, and their notices travel with the binary. The npm package ships no
`ThirdPartyNotices.txt`; the authoritative list is `ThirdPartyNotices.txt` in the ONNX Runtime source tree
at tag `v1.31.1` (<https://github.com/microsoft/onnxruntime/blob/v1.31.1/ThirdPartyNotices.txt>). It was
**not** copied here (no network fetches in this work): copy it verbatim to
`licenses/onnxruntime-ThirdPartyNotices.txt` before the web build is distributed outside this machine.
From that file and the ORT build, the wasm is expected to contain at least (unverified against the binary,
listed so nobody mistakes the build for MIT-only): Eigen (MPL-2.0), Abseil (Apache-2.0), FlatBuffers
(Apache-2.0), Protocol Buffers lite (BSD-3-Clause), ONNX (Apache-2.0), XNNPACK, pthreadpool, cpuinfo and
FP16 (BSD), SafeInt, GSL, date and nlohmann/json (MIT), Boost.Mp11 (BSL-1.0) and the Emscripten runtime
(MIT / University of Illinois NCSA). None of these is GPL or AGPL.

## Test material not in the repository (v0.7)

`fixtures/audio/*.wav` and `fixtures/audio/labels.json` are synthetic adult speech generated on each developer's
own Mac with the macOS `say` command (voices Tingting and Meijia) by `fixtures/audio/make_fixtures.py`. Apple's
macOS licence covers those system voices for personal use and does not allow redistributing their output, so
the clips are git-ignored and never committed or shipped; the test runners generate them locally
(`--ensure`). If shareable clips are ever needed, use AISHELL-1 (Apache-2.0) excerpts or an adult's own
recording made with written consent (V05-ARCH §10), and list them here.

## v0.8

Nothing new is copied, adapted or shipped, and no dependency was added (`pnpm-lock.yaml`, `uv.lock` and every
`package.json` / `pyproject.toml` are unchanged by v0.8). Streamed synthesis, the ring worklet and its Hermite
resampler, the plane-geometry kernel (marching squares included) and renderer, parameter sliders, units (SymPy's own
`sympy.physics.units`, BSD-3-Clause, part of the existing SymPy dependency), pages, the dark theme and generated
pictures are written for this repository. The DashScope / Volcengine streaming adapters extend the v0.4 files that
already carry the DeepTutor header above; their new streaming code and the wire-format mocks
(`tutor/testing/mock_dashscope.py`, `mock_volcengine.py`) follow the vendors' public protocol descriptions and are
not copied from DeepTutor. Generated pictures are off by default; images an image model returns belong to whoever
runs it and are never committed (they live under the git-ignored `data/lessons/<id>/pics/`).
