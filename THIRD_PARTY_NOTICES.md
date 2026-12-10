# Third-party notices

Source code from other projects that is copied or adapted into this repository. Libraries used as
ordinary dependencies (installed by uv / pnpm, not copied) are listed with their licences in
[`README.md`](README.md) §「许可与第三方」.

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
| `services/tutor/tutor/providers/base.py` | `deeptutor/services/llm/provider_core/base.py`, `deeptutor/services/llm/exceptions.py` | provider interface, transient-error retry policy, error classes (reduced) |
| `services/tutor/tutor/providers/presets.py` | `deeptutor/services/provider_registry.py` | vendor names and default base URLs |
| `services/tutor/tutor/providers/errors.py` | `deeptutor/services/llm/error_mapping.py`, `deeptutor/services/llm/provider_core/base.py` | error classification by SDK class name and status, Retry-After parsing, transient retry loop |
| `services/tutor/tutor/providers/discovery.py` | `deeptutor/services/settings/provider_probe.py`, `deeptutor/services/llm/utils.py`, `deeptutor/services/llm/capabilities.py` | model listing probe, discovery URLs, metadata classification, auth headers, vision name prefixes |
| `services/tutor/tutor/providers/store.py` | `deeptutor/services/config/model_catalog.py` | atomic settings write, secret mask and restore, connection ids |
| `services/tutor/tutor/providers/anthropic.py` | `deeptutor/services/llm/provider_core/anthropic_provider.py` | client construction, message and image conversion, turn merging, streamed event loop with idle guard |
| `services/tutor/tutor/providers/openai_compat.py` | `deeptutor/services/llm/provider_core/openai_compat_provider.py`, `deeptutor/services/provider_registry.py` | client construction, message sanitising, temperature and max_completion_tokens rules, stream chunk parsing |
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

DeepTutor's own `THIRD_PARTY_NOTICES.md` lists three third-party sources (CSSwitch, MIT —
Codex OAuth login; Hermes Agent, MIT — Feishu / WeCom bot registration; thinking-orbs, MIT —
`web/vendor/thinking-orbs/`). None of those parts is copied here, so none of their notices
applies; anyone copying from those DeepTutor files must add the matching MIT notice to this file.
