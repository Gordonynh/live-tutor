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

### WP13-2 Agent loop (v1.3)

The chat part of DeepTutor's agent loop (1.6.15), ported into `services/tutor/tutor/agentic/` under the same relative
paths with `deeptutor.` renamed to `tutor.agentic.`; each file's header names its source and changes. Cut modules
(knowledge bases, workspaces, sandbox, MCP, partners, notebooks, the TypeScript engine, guided learning) are not copied.

| live-tutor file | DeepTutor source | What was changed |
|---|---|---|
| `services/tutor/tests/agentic/loop/agentic_loop_fakes.py` | `tests/agents/chat/test_agent_loop.py (_llm_chunk, _usage_only_chunk, _ScriptedChatClient)` `tests/capabilities/test_loop_registry.py (_DemoLoop)` | Turn/Call round builder added. |
| `services/tutor/tests/agentic/loop/test_agent_loop.py` | `tests/agents/chat/test_agent_loop.py` | Cases for cut features removed (listed in docs/handoff/V13-2.md); the fixture uses upstream budgets; nudge and notice strings asserted in zh (one zh pack). |
| `services/tutor/tests/agentic/loop/test_agentic_labels.py` | `tests/core/test_agentic_labels.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_agentic_loop_intermediate.py` | `tests/core/test_agentic_loop_intermediate.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_agentic_messages.py` | `tests/core/test_agentic_messages.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_ask_user.py` | `tests/tools/test_ask_user.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_ask_user_drafts.py` | `tests/agents/chat/test_ask_user_drafts.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_builtin_tools.py` | `tests/core/test_builtin_tools.py` | Only the registry-alias case is kept (rewritten for an empty alias table); every other case tests a cut tool. ReadMemoryTool and the §3.3 catalog cases are new. |
| `services/tutor/tests/agentic/loop/test_context.py` | `tests/core/test_context.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_context_budget.py` | `tests/agents/chat/test_context_budget.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_context_builder.py` | `tests/services/session/test_context_builder.py` | The summary tests inject the summarizer instead of patching BaseAgent; two message sizes adjusted to the character-based token estimate. |
| `services/tutor/tests/agentic/loop/test_context_window.py` | `tests/services/llm/test_context_window.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_context_window_guard.py` | `tests/agents/chat/test_context_window_guard.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_deferred_tools.py` | `tests/runtime/registry/test_deferred_tools.py` | The MCP persistence stub removed (loaded names are not persisted here). |
| `services/tutor/tests/agentic/loop/test_dsml_tool_calls.py` | `tests/agents/chat/test_dsml_tool_calls.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_image_replay.py` | `tests/services/llm/test_image_replay.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_json_parser.py` | `tests/utils/test_json_parser.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_labeled_step_finish_usage.py` | `tests/core/test_labeled_step_finish_usage.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_labeled_step_image_fallback.py` | `tests/core/test_labeled_step_image_fallback.py` | The known-vision case declares the capability through set_capability_overrides (no upstream vision table). |
| `services/tutor/tests/agentic/loop/test_labeled_step_think_prelude.py` | `tests/core/test_labeled_step_think_prelude.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_labeled_step_tool_fallback.py` | `tests/core/test_labeled_step_tool_fallback.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_language_directive.py` | `tests/services/prompt/test_language_directive.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_language_prompts.py` | `tests/agents/chat/test_language_prompts.py` | Mastery, ask-questions and workspace cases removed (cut or WP13-3); the persona check reads live-tutor's zh pack. |
| `services/tutor/tests/agentic/loop/test_loop_reasoning_replay.py` | `tests/core/agentic/test_loop_reasoning_replay.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_loop_registry.py` | `tests/capabilities/test_loop_registry.py` | Entry-point plugin cases removed (no plugins); the built-in roster, activation and tool-owner cases kept against a demo spec. |
| `services/tutor/tests/agentic/loop/test_message_build.py` | `tests/agents/chat/test_message_build.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_model_history.py` | `tests/services/session/test_model_history.py` | Summaries injected instead of patching BaseAgent; the SQLite branch case and the Anthropic-provider conversion leg removed (upstream store and provider not ported). |
| `services/tutor/tests/agentic/loop/test_multimodal.py` | `tests/services/llm/test_multimodal.py` | Image-injection cases removed (no images in this version); the vision cases declare the capability instead of reading upstream's table. |
| `services/tutor/tests/agentic/loop/test_parse_language.py` | `tests/services/test_parse_language.py` | The prompt-file fallback-chain cases removed (live-tutor ships one zh pack per name). |
| `services/tutor/tests/agentic/loop/test_private_tool_projection.py` | `tests/core/agentic/test_private_tool_projection.py` | The SQLite replay leg and the read_source case removed (upstream store and tool not ported); the public events are checked directly. |
| `services/tutor/tests/agentic/loop/test_prompt_identity.py` | `tests/agents/chat/test_prompt_identity.py` | The partner-identity cases removed (cut feature); a fixed-phrase case for live-tutor's pack added. |
| `services/tutor/tests/agentic/loop/test_prompt_manager.py` | `tests/core/test_prompt_manager.py` `tests/services/test_prompt_manager.py` | The singleton, get_prompt and cache cases kept; module/language path cases replaced by the versioned zh layout. |
| `services/tutor/tests/agentic/loop/test_provider_response_state.py` | `tests/services/session/test_provider_response_state.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_provider_state_thinking_blocks.py` | `tests/core/test_provider_state_thinking_blocks.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_record_streamed_usage.py` | `tests/core/test_record_streamed_usage.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_request_compat.py` | `tests/services/llm/test_request_compat.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_runtime_context.py` | `tests/agents/chat/test_runtime_context.py` | The shipped-pack cases read live-tutor's zh pack. |
| `services/tutor/tests/agentic/loop/test_shared_json_output.py` | `tests/agents/test_shared_json_output.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_stream_bus.py` | `tests/core/test_stream_bus.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_text_display.py` | `tests/utils/test_text_display.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_tool_arg_guard.py` | `tests/core/agentic/test_tool_arg_guard.py` | Import prefix changed; name-table renames in test fixtures (greet, remark, vault). |
| `services/tutor/tests/agentic/loop/test_tool_call_stream.py` | `tests/core/agentic/test_tool_call_stream.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_tool_dispatch_events.py` | `tests/core/agentic/test_tool_dispatch_events.py` | The sandbox Mount is a local stand-in (sandbox not ported). |
| `services/tutor/tests/agentic/loop/test_tool_dispatch_pause_ordering.py` | `tests/core/agentic/test_tool_dispatch_pause_ordering.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_tool_failure_reaches_the_model.py` | `tests/core/agentic/test_tool_failure_reaches_the_model.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_tool_provider_trace.py` | `tests/core/agentic/test_tool_provider_trace.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_tool_registry_execute.py` | `tests/runtime/registry/test_tool_registry_execute.py` | Only the import prefix changed. |
| `services/tutor/tests/agentic/loop/test_usage_frame.py` | `tests/services/llm/test_usage_frame.py` | Only the import prefix changed. |
| `services/tutor/tutor/agentic/agents/__init__.py` | `deeptutor/agents/__init__.py` | BaseAgent export removed (not ported). |
| `services/tutor/tutor/agentic/agents/_shared/__init__.py` | `deeptutor/agents/_shared/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/_shared/capability_result.py` | `deeptutor/agents/_shared/capability_result.py` | The process-wide usage collector branch removed (live-tutor records spend through the per-call usage callback). |
| `services/tutor/tutor/agentic/agents/_shared/json_output.py` | `deeptutor/agents/_shared/json_output.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/_shared/tool_composition.py` | `deeptutor/agents/_shared/tool_composition.py` | Cut to live-tutor's surface (docs/V13-ARCH.md §3.3): memory, check question and mastery hand-off gates plus always-on tools; workspace, knowledge-base, notebook, sandbox, partner and plugin composition removed; gates read the turn context instead of global stores. |
| `services/tutor/tutor/agentic/agents/chat/__init__.py` | `deeptutor/agents/chat/__init__.py` | Copied unchanged apart from this header and the docstring. |
| `services/tutor/tutor/agentic/agents/chat/agentic_pipeline.py` | `deeptutor/agents/chat/agentic_pipeline.py` | Knowledge-base seed constants removed. |
| `services/tutor/tutor/agentic/agents/chat/capability.py` | `deeptutor/agents/chat/capability.py` | Request-schema registration removed (no upstream request contracts here). |
| `services/tutor/tutor/agentic/agents/loop/__init__.py` | `deeptutor/agents/loop/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/loop/agent_loop.py` | `deeptutor/agents/loop/agent_loop.py` | Knowledge-base seed, the TypeScript engine switch, request-cache fingerprints, image dedupe on replay, session-id threading and the local-endpoint hint removed. |
| `services/tutor/tutor/agentic/agents/loop/ask_user_drafts.py` | `deeptutor/agents/loop/ask_user_drafts.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/loop/context_budget.py` | `deeptutor/agents/loop/context_budget.py` | The knowledge-base block mapping removed; otherwise copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/loop/dsml_tool_calls.py` | `deeptutor/agents/loop/dsml_tool_calls.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/loop/loop_host.py` | `deeptutor/agents/loop/loop_host.py` | The TypeScript scheduler branch removed; the Python scheduler always runs. |
| `services/tutor/tutor/agentic/agents/loop/loop_state.py` | `deeptutor/agents/loop/loop_state.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/loop/pipeline.py` | `deeptutor/agents/loop/pipeline.py` | Knowledge-base seed and manifests, PageIndex, MCP/CLI provider views, workspace and sandbox binding, notebooks, partners, the TypeScript engine and per-tool kwargs of cut tools removed; tool surface per docs/V13-ARCH.md §3.3; settlement budget read from the chat params. |
| `services/tutor/tutor/agentic/agents/loop/prompt_blocks.py` | `deeptutor/agents/loop/prompt_blocks.py` | Knowledge-base, notebook, workspace and partner blocks removed; the rest copied unchanged. |
| `services/tutor/tutor/agentic/agents/loop/python_scheduler.py` | `deeptutor/agents/loop/python_scheduler.py` | The only scheduler here (the TypeScript engine is not ported); copied unchanged apart from this header and the docstring. |
| `services/tutor/tutor/agentic/capabilities/__init__.py` | `deeptutor/capabilities/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/capabilities/protocol.py` | `deeptutor/capabilities/protocol.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/capabilities/registry.py` | `deeptutor/capabilities/registry.py` | Built-in list cut to the mastery loop; no entry-point plugins and no capability catalog (extensions are created per call). |
| `services/tutor/tutor/agentic/core/__init__.py` | `deeptutor/core/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/core/capability_protocol.py` | `deeptutor/core/capability_protocol.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/core/context.py` | `deeptutor/core/context.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/core/errors.py` | `deeptutor/core/errors.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/core/stream.py` | `deeptutor/core/stream.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/core/tool_protocol.py` | `deeptutor/core/tool_protocol.py` | Import prefix renamed; the hint field for a trailing remark is renamed `remark` (name table). |
| `services/tutor/tutor/agentic/core/trace.py` | `deeptutor/core/trace.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/prompts/zh/agentic_chat.v1.yaml` | `deeptutor/agents/chat/prompts/zh/agentic_chat.yaml` | Identity changed to this product's tutor; knowledge-base, web, skill, notebook, workspace and partner text removed; live-tutor's rules added (math, start_lesson instead of full solutions, verified lesson facts, <learner>); fixed phrase for mocks. 单 loop 驱动的聊天辅导提示词（docs/V13-ARCH.md §4.6）：一个代理循环；停止调用工具的那一轮就是正式答案。 |
| `services/tutor/tutor/agentic/runtime/__init__.py` | `deeptutor/runtime/__init__.py` | Run-mode and orchestrator exports removed. |
| `services/tutor/tutor/agentic/runtime/agentic/__init__.py` | `deeptutor/runtime/agentic/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/client.py` | `deeptutor/runtime/agentic/client.py` | Reduced to the seam the loop imports (LLMClientConfig, build_completion_kwargs, can_use_native_tool_calling, build_openai_client); the provider adapter over live-tutor's ChatClient is installed by the turn runtime (docs/V13-ARCH.md §4.1). |
| `services/tutor/tutor/agentic/runtime/agentic/labeled_step.py` | `deeptutor/runtime/agentic/labeled_step.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/labels.py` | `deeptutor/runtime/agentic/labels.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/loop.py` | `deeptutor/runtime/agentic/loop.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/messages.py` | `deeptutor/runtime/agentic/messages.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/think_stream.py` | `deeptutor/runtime/agentic/think_stream.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/tool_arg_guard.py` | `deeptutor/runtime/agentic/tool_arg_guard.py` | Import prefix renamed; docstring examples reworded (name table). |
| `services/tutor/tutor/agentic/runtime/agentic/tool_call_stream.py` | `deeptutor/runtime/agentic/tool_call_stream.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/tool_dispatch.py` | `deeptutor/runtime/agentic/tool_dispatch.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/runtime/agentic/usage.py` | `deeptutor/runtime/agentic/usage.py` | The upstream pricing table is replaced by an optional cost callback; the BaseAgent adapter (add_usage) removed. |
| `services/tutor/tutor/agentic/runtime/providers/__init__.py` | `deeptutor/runtime/providers/__init__.py` | Only the text helpers are ported; external tool providers (MCP, CLI apps, allowlists, scoped views) are not. |
| `services/tutor/tutor/agentic/runtime/providers/text.py` | `deeptutor/runtime/providers/text.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/runtime/registry/__init__.py` | `deeptutor/runtime/registry/__init__.py` | Capability registry export removed (not ported). |
| `services/tutor/tutor/agentic/runtime/registry/deferred_tools.py` | `deeptutor/runtime/registry/deferred_tools.py` | Loaded names are no longer persisted through the MCP session state (live-tutor registers no deferred tools by default). |
| `services/tutor/tutor/agentic/runtime/registry/tool_registry.py` | `deeptutor/runtime/registry/tool_registry.py` | Plugin and entry-point loading removed; the registry holds the built-in descriptors and tools registered by live-tutor code. |
| `services/tutor/tutor/agentic/runtime/stream_bus.py` | `deeptutor/runtime/stream_bus.py` | Import prefix renamed; docstring example reworded (name table). |
| `services/tutor/tutor/agentic/services/__init__.py` | `deeptutor/services/__init__.py` | Only the services the loop needs are ported; lazy exports of the rest removed. |
| `services/tutor/tutor/agentic/services/config/__init__.py` | `deeptutor/services/config/loader.py` | Replaces the YAML settings loader with a shim: parse_language copied; get_chat_params returns the chat loop budget from docs/V13-ARCH.md §8.2. |
| `services/tutor/tutor/agentic/services/llm/__init__.py` | `deeptutor/services/llm/__init__.py` | Replaces the LLM service facade with a shim that re-exports only what the agent loop imports; the provider factory and clients are live-tutor's providers/. |
| `services/tutor/tutor/agentic/services/llm/capabilities.py` | `deeptutor/services/llm/capabilities.py` | Replaces the provider capability tables with a shim over live-tutor: defaults plus per-(binding, model) overrides set by the turn runtime from model discovery. |
| `services/tutor/tutor/agentic/services/llm/config.py` | `deeptutor/services/llm/config.py` | Replaces the settings resolver with a shim: the turn runtime scopes an LLMConfig (binding = live-tutor provider id, model, limits) for the turn; token-limit rule kept. |
| `services/tutor/tutor/agentic/services/llm/context_window.py` | `deeptutor/services/llm/context_window.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/llm/exceptions.py` | `deeptutor/services/llm/exceptions.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/llm/image_replay.py` | `deeptutor/services/llm/image_replay.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/llm/multimodal.py` | `deeptutor/services/llm/multimodal.py` | Image injection from attachments removed (no images in this version); image detection, stripping and the text-degrade decision copied unchanged. |
| `services/tutor/tutor/agentic/services/llm/request_compat.py` | `deeptutor/services/llm/request_compat.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/llm/types.py` | `deeptutor/services/llm/types.py` | Only the finish-reason helpers are kept; response models removed. |
| `services/tutor/tutor/agentic/services/llm/usage_frame.py` | `deeptutor/services/llm/usage_frame.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/llm/utils.py` | `deeptutor/services/llm/utils.py` | Only clean_thinking_tags is kept (copied unchanged). |
| `services/tutor/tutor/agentic/services/prompt/__init__.py` | `deeptutor/services/prompt/__init__.py` | Copied unchanged apart from this header and the docstring. |
| `services/tutor/tutor/agentic/services/prompt/language.py` | `deeptutor/services/prompt/language.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/prompt/lookup.py` | `deeptutor/services/prompt/lookup.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/prompt/manager.py` | `deeptutor/services/prompt/manager.py` | Reads only tutor/agentic/prompts/zh/ with versioned file names (<agent>.v<N>.yaml, highest N wins) and reports each pack's sha256 prefix. |
| `services/tutor/tutor/agentic/services/session/__init__.py` | `deeptutor/services/session/__init__.py` | Store backends and the turn runtime manager removed: live-tutor implements SessionStoreProtocol over sessions.db (agentic/session_store.py). |
| `services/tutor/tutor/agentic/services/session/ask_user_trace.py` | `deeptutor/services/session/ask_user_trace.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/session/context_builder.py` | `deeptutor/services/session/context_builder.py` | The summary model call goes through an injected summarizer (the turn runtime binds it to the `task` role) instead of BaseAgent; token counts are a character estimate (one CJK character = one token, else four characters); the TypeScript history branch removed. |
| `services/tutor/tutor/agentic/services/session/model_history.py` | `deeptutor/services/session/model_history.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/session/protocol.py` | `deeptutor/services/session/protocol.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/services/session/provider_response_state.py` | `deeptutor/services/session/provider_response_state.py` | Copied unchanged apart from this header. |
| `services/tutor/tutor/agentic/tools/__init__.py` | `deeptutor/tools/__init__.py` | Lazy exports of tools that are not ported removed. |
| `services/tutor/tutor/agentic/tools/ask_user.py` | `deeptutor/tools/ask_user.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/tools/builtin/__init__.py` | `deeptutor/tools/builtin/__init__.py` | Only AskUserTool (unchanged) and ReadMemoryTool (reads live-tutor's learner memory entries through a reader the turn runtime injects; read-only) are kept. |
| `services/tutor/tutor/agentic/tools/builtin_specs.py` | `deeptutor/tools/builtin_specs.py` | Catalog cut to the tool surface of docs/V13-ARCH.md §3.3 (ask_user, read_memory, live-tutor's own tools, mastery tools); upstream's tool named for marking an explanation done is renamed mastery_mark_explained; no aliases. |
| `services/tutor/tutor/agentic/tools/prompting/__init__.py` | `deeptutor/tools/prompting/__init__.py` | Hints ship in Chinese only (hints/zh); other languages fall back to zh instead of en; the trailing hint field is `remark` (name table). |
| `services/tutor/tutor/agentic/tools/prompting/hints/zh/ask_user.yaml` | `deeptutor/tools/prompting/hints/zh/ask_user.yaml` | Its last key is renamed `remark` (name table). |
| `services/tutor/tutor/agentic/tools/prompting/hints/zh/mastery_new_session.yaml` | `deeptutor/tools/prompting/hints/zh/mastery_new_session.yaml` | Its last key is renamed `remark` (name table). |
| `services/tutor/tutor/agentic/tools/prompting/hints/zh/mastery_open_session.yaml` | `deeptutor/tools/prompting/hints/zh/mastery_open_session.yaml` | Its last key is renamed `remark` (name table). |
| `services/tutor/tutor/agentic/tools/prompting/hints/zh/read_memory.yaml` | `deeptutor/tools/prompting/hints/zh/read_memory.yaml` | Reworded for live-tutor's read-only learner memory entries; last key renamed `remark`. |
| `services/tutor/tutor/agentic/utils/json_parser.py` | `deeptutor/utils/json_parser.py` | Copied unchanged apart from the import prefix. !/usr/bin/env python |
| `services/tutor/tutor/agentic/utils/text_display.py` | `deeptutor/utils/text_display.py` | Copied unchanged apart from the import prefix. |

### WP13-5 Turn runtime (v1.3)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/agentic/runtime/agentic/client.py` | `deeptutor/runtime/agentic/client.py` | Extends the WP13-2 row above: the provider adapter (`_ProviderOpenAIAdapter`, `_ProviderOpenAIStream`, `_openai_stream_chunk`) rewritten over live-tutor's `ToolChatClient.stream_events` (thinking / reasoning carried back, tools sorted by name, a per-turn client in a context variable). |

The turn runtime, session store, SSE bridge, limits and routes (`agentic/{turns,session_store,sse,limits}.py`,
`agentic/api/turns.py`) are written for live-tutor; they call the ported loop but copy no DeepTutor code.

### WP13-8 Thread and chat UI (v1.3)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `apps/web/src/agent/rounds.ts` | `web/features/chat/trace/model.ts`, `web/features/chat/trace/selectors.ts` | the idea of one turn as rounds of text plus grouped tool calls and the streaming-mode reading; rewritten as a pure reducer over our SSE events (seq dedupe, cards replaced in place) |
| `apps/web/src/agent/rounds.test.ts` | `web/tests/trace-selectors.test.ts` | the grouping / pending / streaming-mode cases, rewritten for vitest against the reducer |
| `apps/web/src/agent/toolEvent.ts` | `web/lib/tool-event.ts`, `web/features/chat/trace/selectors.ts` | one row per call id, pending until its own terminal event; reads our `tool` / `tool_done` events; Chinese labels |
| `apps/web/src/agent/toolEvent.test.ts` | `web/tests/trace-selectors.test.ts` | the call-order and pending cases, rewritten for vitest |
| `apps/web/src/agent/quiz.ts` | `web/lib/mastery-question.ts` | question card and grade arriving apart, matched by question id across the conversation; our cards, no grouped / visual questions; grader badge ours |
| `apps/web/src/agent/quiz.test.ts` | `web/tests/mastery-question.test.ts` | the posed / generic / graded-later / ungraded cases, rewritten for vitest |
| `apps/web/src/agent/handoff.ts` | `web/lib/mastery-handoff.ts` | hand-off validation (path required, open needs a session), dedupe by destination, percent-encoded routes; our routes and fewer fields |
| `apps/web/src/agent/handoff.test.ts` | `web/tests/mastery-handoff.test.ts` | the validation, counts, dedupe and route cases, rewritten for vitest |
| `apps/web/src/agent/askUser.ts` | `web/lib/ask-user-state.ts` | the pending-pause rule (unanswered ask card of this turn; question cards never count) and the two not-delivered sentences (in Chinese); draft helpers ours |
| `apps/web/src/agent/askUser.test.ts` | `web/tests/ask-user-state.test.ts` | the pending / resolved / other-turn / question-card cases, rewritten for vitest |

### WP13-3 Guided learning (v1.3)

DeepTutor's guided learning (1.6.15: `deeptutor/learning`, `deeptutor/capabilities/mastery`, the mastery tools and
their two zh prompt packs), ported into `services/tutor/tutor/agentic/` under the same relative paths with
`deeptutor.` renamed to `tutor.agentic.`; storage moved onto the `mastery_*` tables of `data/learner.db`. Each file's
header names its source and changes. `learning/seams.py`, `tests/agentic/mastery/conftest.py`, `mastery_fakes.py` and
`test_wp13_3_acceptance.py` are live-tutor's own. Topic materials, topic generation from sources, visual practice,
source lessons (`mastery_prepare_lesson`), reading records and the v2 JSON migration are not copied.

| live-tutor file | DeepTutor source | What was changed |
|---|---|---|
| `services/tutor/tutor/agentic/learning/__init__.py` | `deeptutor/learning/__init__.py` | Reading-record models removed (no reading); otherwise copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/learning/assessment.py` | `deeptutor/learning/assessment.py` `deeptutor/core/assessment.py` | The assessment values of core/assessment.py inlined; record_assessment hands the record to the assessment sink (learning/seams.py, WP13-6: our learner evidence) instead of upstream's question notebook; cross-surface linked retention and its reconciliation removed (v1.3: lesson checks do not move path gates, docs/V13-ARCH.md §5.3). |
| `services/tutor/tutor/agentic/learning/event_hub.py` | `deeptutor/learning/event_hub.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/learning/grading.py` | `deeptutor/learning/grading.py` | Copied; the value-answer judge hook added (the seam where WP13-6 installs live/judge.py, docs/V13-ARCH.md §6.3). |
| `services/tutor/tutor/agentic/learning/identity.py` | `deeptutor/learning/identity.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/learning/lesson_evidence.py` | `deeptutor/learning/lesson_evidence.py` | Replaces the PDF-page lesson preparation with a shim: no topic sources exist in live-tutor, so every objective's source scope is empty; objective_fingerprint and _json_response copied; preparation, page images and source packets raise LessonUnavailable. |
| `services/tutor/tutor/agentic/learning/mastery.py` | `deeptutor/learning/mastery.py` | Re-exports tutor.learner.mastery, which is the same file copied in v1.0 (docs/V13-ARCH.md §3.2), so there is one copy of the scoring policy. |
| `services/tutor/tutor/agentic/learning/models.py` | `deeptutor/learning/models.py` | Reading-record models removed; notion / remark renames (name table); TopicMetadata gains topic_id and rule_tags, PendingQuestion gains verify and answer_check (docs/V13-ARCH.md §4.3, §6.3). |
| `services/tutor/tutor/agentic/learning/navigation.py` | `deeptutor/learning/navigation.py` | Session summaries read through the session-store seam (learning/seams.py); notion / outranks renames (name table). |
| `services/tutor/tutor/agentic/learning/objective_relations.py` | `deeptutor/learning/objective_relations.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/learning/outline_revision.py` | `deeptutor/learning/outline_revision.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/learning/pending.py` | `deeptutor/learning/pending.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/learning/policy.py` | `deeptutor/learning/policy.py` | Import prefix renamed; name-table renames (notion for the knowledge type, remark). |
| `services/tutor/tutor/agentic/learning/prompts.py` | `deeptutor/learning/prompts.py` | The pack is agentic/prompts/zh/learning.v1.yaml, read through the prompt manager (one zh pack for every language); the notebook prompts removed (no notebooks); the topic prompt takes library example questions instead of learning sources (docs/V13-ARCH.md §4.7). |
| `services/tutor/tutor/agentic/learning/question_card.py` | `deeptutor/learning/question_card.py` | Import prefix renamed; the card says whether the answer key was checked, the grade result who graded (docs/V13-ARCH.md §6.3). |
| `services/tutor/tutor/agentic/learning/scheduler.py` | `deeptutor/learning/scheduler.py` | Import prefix renamed; notion for the knowledge type (name table). |
| `services/tutor/tutor/agentic/learning/semantic_assessment.py` | `deeptutor/learning/semantic_assessment.py` | exact_verdict asks the value-answer judge (grading.judge_value, WP13-6) before the model; receipts say who graded (rule / kernel / model); the model call goes through the auxiliary-model seam (task role); no source pages or images. |
| `services/tutor/tutor/agentic/learning/service.py` | `deeptutor/learning/service.py` | Source-page presentation (present_sources) removed; the lesson-evidence and visual-practice branches stay and resolve against the shims (no sources, no visual tasks). |
| `services/tutor/tutor/agentic/learning/storage.py` | `deeptutor/learning/storage.py` | The per-workspace mastery.sqlite3 is replaced by the mastery_* tables of data/learner.db (migration 0002_mastery.sql), every row scoped by learner_id; compare-and-swap, leases, membership and the evidence projection kept; legacy JSON import, topic sources and reading records removed. |
| `services/tutor/tutor/agentic/learning/teaching.py` | `deeptutor/learning/teaching.py` | Import prefix renamed; name-table renames (remark for the trailing hint field, notion). |
| `services/tutor/tutor/agentic/learning/topic_naming.py` | `deeptutor/learning/topic_naming.py` | The naming call goes through the auxiliary-model seam (task role, request name agent_aux); the language defaults to zh instead of the interface setting. |
| `services/tutor/tutor/agentic/learning/visual_practice.py` | `deeptutor/learning/visual_practice.py` | Replaces source-bound visual practice with a shim: visual_hint_count and public_visual copied; everything that reads source images raises ValueError. |
| `services/tutor/tutor/agentic/prompts/zh/learning.v1.yaml` | `deeptutor/learning/prompts/zh.yaml` | Notebook prompts removed (no notebooks); the topic prompt drafts a route from a library topic and its example questions instead of learning sources (docs/V13-ARCH.md §4.7); the knowledge type named for understanding is `notion` (name table); default_module_name moved to the top level. |
| `services/tutor/tutor/agentic/capabilities/mastery/__init__.py` | `deeptutor/capabilities/mastery/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/capabilities/mastery/binding.py` | `deeptutor/capabilities/mastery/binding.py` | Session preferences are written through the session-store seam (learning/seams.py, installed by the turn runtime); no store means nothing to remember. |
| `services/tutor/tutor/agentic/capabilities/mastery/capability.py` | `deeptutor/capabilities/mastery/capability.py` | Tools list without rag / read_source; otherwise copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/capabilities/mastery/choices.py` | `deeptutor/capabilities/mastery/choices.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/capabilities/mastery/history.py` | `deeptutor/capabilities/mastery/history.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/capabilities/mastery/loop.py` | `deeptutor/capabilities/mastery/loop.py` | read_source and rag mounts, knowledge-base and image kwargs, mastery_prepare_lesson binding, its settlement recovery and the knowledge-base seed skip removed. |
| `services/tutor/tutor/agentic/capabilities/mastery/memory.py` | `deeptutor/capabilities/mastery/memory.py` | No read_source tool here: the memory notice and the over-budget pointer no longer offer archive recall; archive ids stay as references inside the memory. |
| `services/tutor/tutor/agentic/capabilities/mastery/mode.py` | `deeptutor/capabilities/mastery/mode.py` | Import prefix renamed; mastery_mark_explained for the tool that records an explanation (name table). |
| `services/tutor/tutor/agentic/capabilities/mastery/pipeline.py` | `deeptutor/capabilities/mastery/pipeline.py` | Source-lesson packets, the knowledge-base seed, deferred outline tools (no deferred tools here) and source access around the run removed. |
| `services/tutor/tutor/agentic/capabilities/mastery/tools.py` | `deeptutor/capabilities/mastery/tools.py` | mastery_prepare_lesson removed; mastery_quiz without the visual task, with an optional verify equation checked through grading.verify_question (§6.3); the upstream question-notebook sync hands graded attempts (with who graded them) to the assessment sink; session data through the session-store seam; no materials, rag or read_source in tool texts; name-table renames (mastery_mark_explained, notion, remark). |
| `services/tutor/tutor/agentic/tools/mastery_nav.py` | `deeptutor/tools/mastery_nav.py` | Copied unchanged apart from the import prefix; the hand-off is the `mastery_handoff` tool metadata, which the SSE bridge turns into a handoff card (V13-ARCH §4.4). |
| `services/tutor/tutor/agentic/tools/mastery_tool.py` | `deeptutor/tools/mastery_tool.py` | Import prefix renamed; mastery_mark_explained (name table). |
| `services/tutor/tutor/agentic/prompts/zh/mastery_loop.v1.yaml` | `deeptutor/capabilities/mastery/prompts/zh/mastery_loop.yaml` | Identity changed to this product's tutor (high-school maths) with the fixed phrase for mocks; source-lesson, materials, rag / read_source, visual-practice and knowledge-base text removed; live-tutor's rules added (checked equations, answer keys with verify, start_lesson for a worked problem, the library topic instead of materials, <learner>); name-table renames (mastery_mark_explained, notion). |
| `services/tutor/tutor/agentic/prompts/zh/mastery_loop.v2.yaml` | `deeptutor/capabilities/mastery/prompts/zh/mastery_loop.yaml` | As mastery_loop.v1.yaml, plus V13-FIX2 rules: a first round that calls tools opens with one short sentence to the learner (fast first paragraph); choice questions use the card's shuffled labels (options_on_card / learner_picked). |
| `services/tutor/tests/agentic/mastery/test_assessment.py` | `deeptutor/learning/tests/test_assessment.py` | Notebook-persistence and linked-retention tests replaced by tests of the assessment-sink hand-off. |
| `services/tutor/tests/agentic/mastery/test_event_hub.py` | `deeptutor/learning/tests/test_event_hub.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_grading.py` | `deeptutor/learning/tests/test_grading.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_guided_mastery_updates.py` | `deeptutor/learning/tests/test_guided_mastery_updates.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_bounded_memory.py` | `tests/capabilities/test_mastery_bounded_memory.py` | The summary model is injected through ContextBuilder's summarizer; deferred-discovery / knowledge-base and read_source recall tests cut. |
| `services/tutor/tests/agentic/mastery/test_mastery_build_shapes.py` | `deeptutor/learning/tests/test_mastery_build_shapes.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_capability.py` | `tests/capabilities/test_mastery_capability.py` | Tests of prepare_lesson settlement, source presentation, read_source and the knowledge-base seed cut; question-bank sync goes to the fake sink. |
| `services/tutor/tests/agentic/mastery/test_mastery_choice_shuffle.py` | `tests/capabilities/test_mastery_choice_shuffle.py` | Store root set through learning.seams. |
| `services/tutor/tests/agentic/mastery/test_mastery_choices.py` | `deeptutor/learning/tests/test_mastery_choices.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_echoed_options.py` | `tests/capabilities/test_mastery_echoed_options.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_group_delivery.py` | `tests/capabilities/test_mastery_group_delivery.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_group_source_bridge.py` | `tests/capabilities/test_mastery_group_source_bridge.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_history_sharing.py` | `tests/capabilities/test_mastery_history_sharing.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_loop_pipeline.py` | `tests/capabilities/test_mastery_loop_pipeline.py` | Expectations moved to the zh pack and live-tutor's chat identity; no setup capability, no read_source. |
| `services/tutor/tests/agentic/mastery/test_mastery_memory_route.py` | `tests/capabilities/test_mastery_memory_route.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_mode.py` | `deeptutor/learning/tests/test_mastery_mode.py` | Reads the zh mastery_loop pack through the prompt manager (zh only). |
| `services/tutor/tests/agentic/mastery/test_mastery_navigation.py` | `deeptutor/learning/tests/test_mastery_navigation.py` | SQLite session store replaced by the fake session store (mastery_fakes.py). |
| `services/tutor/tests/agentic/mastery/test_mastery_notion_card_contract.py` | `tests/capabilities/test_mastery_concept_card_contract.py` | Renamed (name table); the shared fixture comes from test_mastery_question_groups. |
| `services/tutor/tests/agentic/mastery/test_mastery_profile_continuity.py` | `tests/capabilities/test_mastery_profile_continuity.py` | Notice expectations moved to the zh pack. |
| `services/tutor/tests/agentic/mastery/test_mastery_question_groups.py` | `tests/capabilities/test_mastery_question_groups.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_reviewed_revision.py` | `tests/capabilities/test_mastery_reviewed_revision.py` | Fixture stores no topic sources. |
| `services/tutor/tests/agentic/mastery/test_mastery_revise_batch.py` | `deeptutor/learning/tests/test_mastery_revise_batch.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_semantic_assessment.py` | `tests/capabilities/test_mastery_semantic_assessment.py` | Source-pixel and visual assessment tests cut; the shared fixtures come from test_mastery_question_groups. |
| `services/tutor/tests/agentic/mastery/test_mastery_state_integrity.py` | `deeptutor/learning/tests/test_mastery_state_integrity.py` | SQLite session store replaced by the fake session store / assessment sink (mastery_fakes.py). |
| `services/tutor/tests/agentic/mastery/test_mastery_status_snapshot.py` | `tests/capabilities/test_mastery_status_snapshot.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_teaching_compass.py` | `tests/capabilities/test_mastery_teaching_compass.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_teaching_delivery.py` | `tests/capabilities/test_mastery_teaching_delivery.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_teaching_focus.py` | `tests/capabilities/test_mastery_teaching_focus.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_mastery_tools.py` | `deeptutor/learning/tests/test_mastery_tools.py` | SQLite session store replaced by the fake session store / assessment sink (mastery_fakes.py). |
| `services/tutor/tests/agentic/mastery/test_mastery_working_brief.py` | `tests/capabilities/test_mastery_working_brief.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_models.py` | `deeptutor/learning/tests/test_models.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_objective_relations.py` | `deeptutor/learning/tests/test_objective_relations.py` | The append test resolves prerequisite refs only (no topic sources stored). |
| `services/tutor/tests/agentic/mastery/test_policy.py` | `deeptutor/learning/tests/test_policy.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_prompt_language_fallback.py` | `deeptutor/learning/tests/test_prompt_language_fallback.py` | Rewritten for the zh-only pack: every language lands on it; the notebook prompt tests became topic-prompt tests. |
| `services/tutor/tests/agentic/mastery/test_read_snapshots.py` | `deeptutor/learning/tests/test_read_snapshots.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_scheduler.py` | `deeptutor/learning/tests/test_scheduler.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_service_replace_merge.py` | `deeptutor/learning/tests/test_service_replace_merge.py` | Import prefix renamed; name-table renames (notion, remark); each test gets its own learner.db through the conftest. |
| `services/tutor/tests/agentic/mastery/test_storage.py` | `deeptutor/learning/tests/test_storage.py` | Legacy JSON import, reading records and atomic-write tests cut; topic tests assert sources are not kept and topic_id / rule_tags are. |
| `services/tutor/tests/agentic/mastery/test_topic_naming.py` | `deeptutor/learning/tests/test_topic_naming.py` | The failing model call goes through the auxiliary-model seam. |

### WP13-7 Guided-learning API (v1.3)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/agentic/api/mastery.py` | `deeptutor/api/routers/mastery_path.py`, `deeptutor/learning/topic_generation.py` | The topic routes (list, index, draft, create, detail, rename, delete, review settings, map edit, learner override, objective report, progress, events, sessions, mode switch, skip question, redo, the board as the outline) under `/api/mastery/topics`, `materialize_modules` and the draft call; books, reading, notebooks, the websocket, the ask hint and topic sources cut; per-learner scope, library topics and the path lease as a 409 added. |
| `services/tutor/tests/agentic/test_mastery_api.py` | `deeptutor/learning/tests/test_api_endpoints.py` | The cases of the kept routes, moved to `/api/mastery/topics/{pid}`; source, book, notebook, reading and websocket cases cut; library-topic, learner, export / delete / reset and scripted-turn tests added. |

The seam wiring and the turn hook (`agentic/mastery_wiring.py`) are written for live-tutor and copy no DeepTutor code.

### WP13-9 Guided-learning UI (v1.3)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `apps/web/src/agent/mode.ts` | `web/lib/mastery-mode.ts` | The three modes, unknown → the ordinary learning mode, one route builder that only sets a new conversation's mode, the opening message a mode sends (plan asks for the outline, review names what is due, learning sends nothing); our stage names next to the engine's, Chinese text, our routes, the server's admission rule mirrored. |
| `apps/web/src/agent/mode.test.ts` | `web/tests/mastery-mode.test.ts` | The normalisation, opening-message and route cases, rewritten for vitest; the start-turn wiring case moved to `learn/LearnApp.test.tsx`. |
| `apps/web/src/agent/session.ts` | `web/lib/mastery-session.ts` | One place decides which surface a conversation belongs to (both signals needed) and where opening it lands; reads our `ChatSession`; no reading, book or watching surfaces; picking a path's conversation and reading the `/learn` address added. |
| `apps/web/src/agent/session.test.ts` | `web/tests/mastery-session.test.ts` | The ownership and stale-id cases, rewritten for vitest against our sessions. |
| `apps/web/src/agent/outline.ts` | `web/components/space/learning/route-draft.ts`, `next-step-copy.ts`, `format.ts` | Reordering that keeps ids and positional fields coherent, the draft checks, the next-step sentences and buttons, the unnamed-path display name, relative times, knowledge-type labels; Chinese only, our outline and map-edit shapes; status changes and the review filter added. |
| `apps/web/src/agent/outline.test.ts` | `web/tests/mastery-route-draft.test.ts` | The reorder and validation cases, rewritten for vitest; next-step, status-change, review-filter and formatting cases added. |
| `apps/web/src/learn/Ring.tsx` | `web/components/space/learning/ProgressRing.tsx` | The hairline ring in the page's ink with a small 「%」, accent colour only when complete; plain React and our CSS tokens. |
| `apps/web/src/learn/ModeSwitch.tsx` | `web/components/space/learning/ModeSwitch.tsx` | All three modes shown with the live one marked, disabled while a turn runs; plain React, our labels, a refused mode disabled with its reason. |

The other screens under `apps/web/src/learn/` (atlas, new path, path page, outline, objective, conversation) were rebuilt in
live-tutor's components after looking at DeepTutor's learning pages and copy no DeepTutor code.

### WP14-1 Question generation pipeline (v1.4)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/agentic/agents/question/pipeline.py` | `deeptutor/agents/question/pipeline.py` | The explore → plan → per-question pipeline: label protocols, plan parsing and its reasoning-only retry, payload parsing / normalising / issue checks, the one repair, exploration-trace rendering, summarizer, forced finish, loop hosts. Changed: tool surface `library_questions` only; no knowledge-base, PageIndex, workspace, sandbox or image branches; no coding type, true/false type renamed `true_false`; byte-stable plan and per-question system prompts (shared batch block); answer-free question events and envelope, answers to an `on_question` sink; `verify`, length checks, injectable key check, batch budget, `explore=False`; reason codes instead of exception text. |
| `services/tutor/tutor/agentic/agents/question/capability.py` | `deeptutor/agents/question/capability.py` | Routing between follow-up, custom and mimic, and the trace bridge. Changed: PracticeRequest overrides, mimic from library questions (no MinerU, temp files or uploads), hooks from the turn context, reason codes, default key check over `practice_keys`. |
| `services/tutor/tutor/agentic/agents/question/mimic_source.py` | `deeptutor/agents/question/mimic_source.py` | The type / difficulty coercion and the template shape. Changed: templates come from library rows (text with options, printed answer, qtype and difficulty mapping, figures skipped and counted) instead of a parsed PDF. |
| `services/tutor/tutor/agentic/agents/question/history.py` | `deeptutor/agents/question/history.py` | The history loader contract (chronological, unanswered → unknown, fail closed). Changed: reads graded practice / check cards in sessions.db instead of notebook entries; cap 12. |
| `services/tutor/tutor/agentic/agents/question/request_config.py` | `deeptutor/agents/question/request_config.py` | Copied unchanged apart from the header and one docstring reference. |
| `services/tutor/tutor/agentic/agents/question/__init__.py` | `deeptutor/agents/question/__init__.py` | The lazy exports, without AgentCoordinator (cut with the WebSocket routes); the capability added. |
| `services/tutor/tutor/agentic/agents/question/agents/__init__.py` | `deeptutor/agents/question/agents/__init__.py` | Copied unchanged apart from the import prefix. |
| `services/tutor/tutor/agentic/agents/question/agents/followup_agent.py` | `deeptutor/agents/question/agents/followup_agent.py` | The one-call follow-up and its question-context rendering. Changed: no BaseAgent (one streamed call through the turn client, trace callback kept); no reference answer or explanation before the question is graded. |
| `services/tutor/tutor/agentic/agents/_shared/tool_runtime.py` | `deeptutor/agents/_shared/tool_runtime.py` | Shim: the three names the pipeline imports; no workspace binding, generation tools always dropped. |
| `services/tutor/tutor/agentic/i18n/__init__.py` | `deeptutor/i18n/__init__.py`, `deeptutor/i18n/status_i18n.py` | Shim: StatusI18n reading a pack's `status` section. |
| `services/tutor/tutor/agentic/runtime/request_contracts.py` | `deeptutor/runtime/request_contracts.py` | Shim: the question request schema from `contracts.PracticeRequest` (local stand-in while it is missing) and tolerant validation. |
| `services/tutor/tutor/agentic/services/config/loader.py` | `deeptutor/services/config/loader.py` | Shim: `DEFAULT_QUESTION_PARAMS` and `get_capability_params` with docs/V14-ARCH.md §8.3 budgets and batch limits; the base config for the runtime-config builder. |
| `services/tutor/tutor/agentic/services/llm/reasoning_params.py` | `deeptutor/services/llm/reasoning_params.py` | Shim: `RETRY_REASONING_EFFORT = "low"` only. |
| `services/tutor/tutor/agentic/prompts/zh/question_pipeline.v1.yaml` | `deeptutor/agents/question/prompts/zh/pipeline.yaml` | Key structure and protocol text. Changed: knowledge-base, retrieval, coding and citation parts removed; static plan and per-question system prompts plus a shared block; maths, exact-value, `verify`, learner-level and mimic rules; fixed phrases for the mock. |
| `services/tutor/tutor/agentic/prompts/zh/question_followup.v1.yaml` | `deeptutor/agents/question/prompts/zh/followup_agent.yaml` | The follow-up prompt. Changed: answer in Chinese (upstream typo), no answer before grading, fixed phrase. |
| `services/tutor/tutor/agentic/prompts/zh/question_status.v1.yaml` | `deeptutor/agents/question/prompts/zh/deep_question.yaml` | The status section; PDF strings removed, live-tutor's reason codes added. |
| `services/tutor/tests/agentic/question/test_pipeline.py` | `tests/agents/question/test_pipeline.py` | The pipeline cases, rewritten for the port (Chinese pack, library tool surface, sessions.db history, answer-free emission); knowledge-base and MinerU cases replaced. |
| `services/tutor/tests/agentic/question/test_mimic_source.py` | `tests/agents/question/test_mimic_source.py` | The coercion cases; the parsed-paper cases rewritten against library rows; the upload case cut. |
| `services/tutor/tests/agentic/question/test_language_prompts.py` | `tests/agents/question/test_language_prompts.py` | The language-directive case on the ported agent; the before-answering case added. |

`services/tutor/tests/agentic/question/conftest.py` and `test_v14_pipeline_acceptance.py` are written for this repository.

### WP14-4 Practice web UI (v1.4)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `apps/web/src/agent/practice.ts` | `web/lib/quiz-question-type.ts` | The question-type aliases and the four type checks (true/false as `true_false`, coding read as written); the answer-key resolvers dropped (no answer on the page before the grade); card, set, request and status helpers ours. |
| `apps/web/src/agent/practice.test.ts` | `web/tests/quiz-question-type.test.ts` | The alias and canonical-type cases, rewritten for vitest; the answer-key and payload-extraction cases cut. |

`chat/PracticeSetCard.tsx`, `library/PracticeDialog.tsx` and the practice parts of `chat/QuizCard.tsx` are
live-tutor's components drawn after looking at DeepTutor's `web/components/quiz/QuizViewer.tsx` and
`QuizConfigPanel.tsx`; they copy no code. The other WP14-4 files and tests are written for this repository.

### WP14-3b Chat practice tool and guided learning (v1.4)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/agentic/prompts/zh/agentic_chat.v2.yaml` | `deeptutor/agents/chat/prompts/zh/agentic_chat.yaml` | As agentic_chat.v1.yaml, plus when and how to use practice_questions (one rule). |
| `services/tutor/tutor/agentic/prompts/zh/mastery_loop.v3.yaml` | `deeptutor/capabilities/mastery/prompts/zh/mastery_loop.yaml` | As mastery_loop.v2.yaml, plus posing a library question with mastery_quiz library_question_id (one rule). |

`tools/builtin_specs.py` (one catalog entry) and `capabilities/mastery/tools.py` (`mastery_quiz` takes
`library_question_id`) keep their rows above; their headers name the v1.4 change. `tools/practice_questions.py`,
`tools/library_questions.py` and `tests/agentic/test_practice_tool.py` are written for this repository.

### V14-FIX1 Fixes after the real-model eval (v1.4)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/agentic/prompts/zh/question_pipeline.v2.yaml` | `deeptutor/agents/question/prompts/zh/pipeline.yaml` | As question_pipeline.v1.yaml, plus no figure references (`figure_missing` in the repair rules) and the explore loop's last-round notice. |
| `services/tutor/tutor/agentic/prompts/zh/agentic_chat.v3.yaml` | `deeptutor/agents/chat/prompts/zh/agentic_chat.yaml` | As agentic_chat.v2.yaml, with the mimic rule made explicit (a problem the student typed is passed as mimic_message_id). |

`agents/question/pipeline.py` keeps its WP14-1 row; its header names the FIX1 change (a strict explore cap). The
other FIX1 files and tests are written for this repository.

### V13-UX1 Answering tools in guided learning (v1.4)

| live-tutor file | DeepTutor source | What was taken |
|---|---|---|
| `services/tutor/tutor/agentic/prompts/zh/mastery_loop.v4.yaml` | `deeptutor/capabilities/mastery/prompts/zh/mastery_loop.yaml` | As mastery_loop.v3.yaml, plus: every question on a card (an ask_user answer form ends a learn / review turn), 「不会」 means teach now, a pretest of one question on prerequisites or intuition, a check of only what was taught, and the `intents` seeds. |

`capabilities/mastery/loop.py` keeps its WP13-3 row; its header names the V13-UX1 change (the intent seed). The other
V13-UX1 files (`agentic/answering.py`, the web answer form and quick replies) and tests are written for this repository.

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
