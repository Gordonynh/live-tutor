# Caching: provider prompt cache, model answers, lessons (2026-12-12)

Three layers, cheapest first. All of them store or log counts and hashes only, never problem or answer text in logs.

## 1. Lesson cache (`POST /api/lessons`)

* `prep.pipeline.lesson_key`: sha256 of the problem (whitespace-normalized text; for a photo / PDF the material's
  file sha256 from ingest, so a material id reused for other bytes does not hit), `prompt_digests()` (sha256 of the
  newest `fig / scheme / script / repair / dual / vision` prompt files and `prompts/__init__.py`, read from disk, so
  an in-place edit counts as well as a new version) and the models bound to lesson_writer and vision
  (`ReplayFirst.name`, `label("vision")`).
* A run that ends `ready` with a complete lesson writes `<lesson folder>/cache.json` `{"key": …}` (route's job
  done callback, `remember_lesson`). Not complete = a `prep_tail` lesson or one silent because the voice engine
  failed (a lesson silent by choice, `未配音`, is complete). `start()` deletes `cache.json` first, so a failed re-run
  never leaves a stale key; `job.json` carries the key for resumed jobs.
* `POST /api/lessons` with the same key and a ready package returns the lesson id at once: no job, no model call,
  the package untouched (`cache.json` is touched so the TTL prune counts it as used). The chat session links it as
  before (`POST /api/sessions`), its card is 可以听了 immediately.
* `{"force": true}` (`LessonCreate.force`, contracts regenerated) always runs the pipeline. Model answers still
  come from the answer cache for unchanged requests and TTS from the TTS cache; to get a fresh model answer for an
  unchanged request delete `data/cache/model/`. Compiler / kernel changes are not part of the key: use `force`.
* Already content-derived before this change: material ids (`m` + sha256[:12] of the file, ingest), lesson ids
  (hash of material id + normalized text), TTS (`CachedTts`, key engine + text). Reused, nothing parallel added.

## 2. Model-answer cache (`modelport.provider.ProviderModel`)

* `data/cache/model/<sha256(label + prompt id + system + messages + max_tokens + effort)>.txt`, as before. Stage
  reuse: a re-prep where only the script prompt changed replays fig, scheme and dual from this cache and asks only
  script (its system text changed). Two keys used to change needlessly and are fixed:
  * vision (photo reading) was never cached, so each re-prep of a photo got a new reading, a new `<photo_reading>` in
    every user turn and no hit anywhere downstream. It now keys on the sha256 of each image (the image is not stored);
  * streamed requests (`script@v2` while the lesson plays, the REST default) bypassed the cache. A hit now replays
    the stored answer line by line; a miss is stored once the stream ended normally (an error or a cancel stores
    nothing). Live answers are still never cached.

## 3. Provider prompt caching

* Prompt order was already stable-first: every prep step's `system` is the rendered prompt file (rules,
  cheatsheet, example lesson), the problem only in the user turn; no change to `generate.py` / `stream.py`.
* `ChatRequest.cache_prefix` (new, default 0) and `on_usage` (callback with `input_tokens / cache_read_tokens /
  cache_write_tokens / output_tokens`). `ProviderModel` sets `cache_prefix=1` for `script / model / repair`.
* Anthropic (`providers/anthropic.py`, SDK 2.19.0): `system` as one text block with `cache_control:
  {"type": "ephemeral"}`, and the last block of the first user turn marked too (a step's repair rounds resend it;
  the stream's unit repairs as well). 2 of 4 breakpoints; minimum prefix 512 tokens on Opus 5.5 / Sonnet 5.5.
  Usage from `message_start` / `message_delta`.
* DashScope compatible mode (`providers/openai_compat.py`): explicit `cache_control` in array content, same two
  places, only for the models the context-cache page lists (`DASHSCOPE_EXPLICIT_CACHE`: qwen4-max, qwen3.8-max,
  qwen3.7-plus, qwen-plus, qwen3.8-flash, qwen-flash, qwen3-coder-flash, qwen3-vl-plus, kimi-k3.1-pro, kimi-k3,
  glm-5.1; ≥ 1024 tokens, 5 min, write 1.25× / hit 0.1×). A 400 naming `cache_control` drops the markers for that
  model. Other models and other endpoints get no markers and rely on the implicit cache of the stable prefix
  (DashScope implicit: hit ≈ 0.2×). Usage from `prompt_tokens_details.cached_tokens` /
  `.cache_creation_input_tokens`.
* Each call logs `model <label> <prompt>: N chars, tokens input=… cache_read=… cache_write=… output=…`; `prepare`
  logs the prep's totals and writes them to `meta.json` as `usage` (plus `calls`, `answer_cache_hits`).

Rough size (chars → tokens, CJK ≈ 1, other ≈ 3.5 chars per token): system prompts fig ≈ 2.3 K, scheme ≈ 0.9 K,
script ≈ 6.6 K tokens; first user turns ≈ 0.5–3 K. A script repair round reads ≈ 9–10 K tokens from the cache
instead of paying them (saves ≈ 0.9 × that); marking costs 0.25 × ≈ 17 K tokens of writes per prep. Net: a gain
from the first script repair on; a prep with no repairs pays ≈ 4 K token-equivalents more. A second prep within
5 minutes also reads the fig / scheme / script system prompts (≈ 9.8 K tokens).

Not confirmed: the Bailian model actually bound (the keys file was not read), whether dated snapshot names of the
listed models take `cache_control` (they get none), whether DashScope counts `cache_creation_input_tokens` inside
`prompt_tokens` (assumed, as for `cached_tokens`), and whether a third-party Anthropic-compatible gateway honours
block-form `system` with `cache_control` (it is the standard Messages shape). The first real run's log line answers
all but the second.

Tests: `tests/providers/test_prompt_cache.py`, `tests/prep/test_lesson_cache.py`.
