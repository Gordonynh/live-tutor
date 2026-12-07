# GitHub 复用调研（2026-12-07，Fable 5.2）

## survey:board

# Whiteboard rendering + speech-synced animation: candidates and MVP stack

Licence, last push and stars come from `gh api` and `npm view` on 2026-12-07. Nothing was installed or run, so every behavioural claim is from READMEs or source listings.

## Candidates

| Name | Repo | Licence | Last push | Stars | Fit | Notes |
|---|---|---|---|---|---|---|
| **Timeline / animation** | | | | | | |
| Web Animations API | browser built-in | n/a | n/a | n/a | High | Paused animations can be driven by setting `currentTime` from the audio clock; no dependency. |
| anime.js | juliangarnier/anime | MIT | 2026-12-01 | 75.6k | High | Has timeline and SVG "drawable" modules in `src/`. npm 5.0.0 landed 2026-12-01; seek/manual-tick API not checked against v5. |
| Motion | motiondivision/motion | MIT | 2026-12-07 | 36.2k | Med | Viable alternative; OpenMAIC uses it. |
| GSAP | greensock/GSAP | Proprietary "no charge" licence | 2026-11-04 | 32.0k | Avoid | Free for commercial use, but not open source and bars no-code animation tools that compete with Webflow. |
| motion-canvas | motion-canvas/motion-canvas | MIT | 2026-07-02 | 20.8k | Low | Last stable release v3.17.2 (2024-12); the July commit was docs only. Editor-oriented, not built for runtime data streams. |
| Revideo | midrender/revideo | MIT | 2026-07-15 | 4.3k | Low | motion-canvas fork aimed at video rendering. |
| Remotion | remotion-dev/remotion | Custom; company licence above 3 employees | 2026-12-07 | 78.2k | Reject | Video framework; licence is not permissive. |
| manim-web | maloyan/manim-web | MIT | 2026-11-22 | 532 | Low | TypeScript Manim port on three.js + KaTeX + opentype.js. Created 2026-01, v0.42, 12 contributors. Reference for write/create effects only. |
| Theatre.js | theatre-js/theatre | Apache-2.0 | 2024-08-14 | 13.3k | Low | Stale. |
| **Whiteboard / hand-drawn** | | | | | | |
| rough.js | rough-stuff/rough | MIT | 2024-07-28 | 21.6k | High | v4.6.6, effectively frozen (last npm publish 2023-11). SVG and canvas output. |
| rough-notation | rough-stuff/rough-notation | MIT | 2024-03-18 | 9.8k | High | Animated underline, box, circle, highlight and bracket over a DOM rect; suits anchor annotations on PDF/photo. Frozen but small. |
| Excalidraw | excalidraw/excalidraw | MIT | 2026-12-07 | 137k | Low for tutor board | It is an editor: no LaTeX, no programmatic reveal. Possible student scratchpad later. Ships the Xiaolai CJK font. |
| excalidraw-animate | dai-shi/excalidraw-animate | MIT | 2026-10-22 | 2.1k | Reference | Replays an Excalidraw export as a drawing animation. |
| tldraw | tldraw/tldraw | Proprietary; production needs a licence key | 2026-12-07 | 51.8k | Reject | |
| perfect-freehand | steveruizok/perfect-freehand | MIT | 2026-04-13 | 5.9k | Med | Student ink strokes. |
| Konva / PixiJS | konvajs/konva, pixijs/pixijs | MIT | 2026-12 | 15.1k / 49.1k | Fallback | Only if SVG performance fails. |
| **Math / glyphs** | | | | | | |
| MathJax 4.1.3 | mathjax/MathJax-src | Apache-2.0 | 2026-12-04 | 2.4k (+11k dist repo) | High | SVG output gives per-glyph paths; runs in Node and browser. |
| KaTeX 0.19.1 | KaTeX/KaTeX | MIT | 2026-12-05 | 20.6k | Med | HTML/CSS spans, no paths, so wipe reveal only. Sia rasterises it to a bitmap. |
| opentype.js 2.0.0 | npm `opentype.js` | MIT | npm 2026-05 | n/c | Later | CJK glyph to path for server-side typesetting. |
| hanzi-writer | chanind/hanzi-writer | MIT code; data under Arphic Public License | 2025-12-31 | 5.1k | Skip | True stroke order, but licence and coverage complicate it; mask reveal is enough. |
| **Chinese handwriting fonts** | | | | | | |
| LXGW WenKai | lxgw/LxgwWenKai | OFL-1.1 | 2026-11-26 | 27.4k | High | npm `lxgw-wenkai-screen-web` 1.530.0 is the web-split Screen build. |
| Xiaolai / Kose | lxgw/kose-font | OFL-1.1 | 2026-11-26 | 2.4k | High | More handwritten look. |
| Yozai | lxgw/yozai-font | OFL-1.1 | 2026-11-26 | 1.3k | Alt | |
| **2D / 3D viz** | | | | | | |
| JSXGraph 1.14.4 | jsxgraph/jsxgraph | MIT OR LGPL-3.0 (take MIT) | 2026-12-07 | 1.5k | High as parts bin | SVG renderer with constructions, angle marks, conics, function graphs. Has a 3D module with polyhedra and depth ordering; no dashed hidden-edge feature found. |
| Mafs 0.21.0 | stevenpetryk/mafs | MIT | last code commit 2025-03 | 3.5k | Med | React; stale for 21 months. |
| function-plot | mauriciopoppe/function-plot | MIT | 2026-12-07 | 1.1k | Low | Function plots only. |
| three.js 0.187 | mrdoob/three.js | MIT | 2026-12-07 | 120.6k | High, second milestone | react-three-fiber (MIT, 34.2k) is optional. |
| three-edge-projection | gkjohnson/three-edge-projection | MIT | 2026-10-29 | 363 | Low | Mesh visible-edge flattening; overkill for polyhedra. |
| **Layout** | | | | | | |
| pretext 1.0.0 | chenglou/pretext | MIT | 2026-11-25 | 51.1k | High | DOM-free line layout with a `rich-inline` API for mixed fonts and chips. |
| linebreak | foliojs/linebreak | MIT | 2026-12-06 | 230 | Med | Unicode line-breaking; this is what Sia uses. |
| **Existing AI-tutor boards** | | | | | | |
| OpenMAIC | THU-MAIC/OpenMAIC | MIT (relicensed at v0.3.0, 2026-06) | 2026-12-07 | 46.0k | Learn | The model supplies x/y for `wb_draw_*`; speech and board are sequential awaited actions with fixed draw durations, no word-level sync. Its whiteboard layout eval harness is worth copying as an idea. |
| whiteboard-ai-tutor | molly554/whiteboard-ai-tutor | MIT | 2026-11-30 | 593 | Learn | JSON draw protocol, vanilla player, six-model benchmark. Replay only. |
| Chalk | NEER4J/ai-whiteboard-tutor | MIT | 2026-11-26 | 4 | Learn | SVG + rough.js + `stroke-dashoffset`, external player clock, cue-phrase sync. Closest to the stack below, but a tiny project. |
| ChatTutor | HugeCatLab/ChatTutor | AGPL-3.0 | 2026-01-09 | 1.3k | Do not use | |
| chat-paint | yongzhuo/chat-paint | Apache-2.0 | 2026-02-03 | 6 | Toy | Streamlit; the model writes raw SVG. |
| DeepTutor | HKUDS/DeepTutor | Apache-2.0 | 2026-12-06 | 66.2k | Not relevant | README shows no synced board. |

whiteboard-ai-tutor's own benchmark reports that 12 of 20 failed boards failed because the figure contradicted the text. That supports the decision that the model emits semantics and code computes coordinates.

## RECOMMENDATION

**Build the board as an SVG display-list player; reuse leaf libraries, not a framework.** No existing engine fits a streamed, audio-clocked board: motion-canvas, Remotion and manim-web are authoring-time tools; Excalidraw and tldraw are editors.

1. **Surface: one SVG layer per surface (board, figure, material overlay).** MathJax, rough.js and JSXGraph all emit SVG, reveal by `stroke-dashoffset` or clip is native, and click-to-ask hit-testing comes free. Freeze finished columns to bound node count.
2. **Formulas: MathJax 4 SVG.** Reveal glyph paths in tree order (numerator, bar, denominator). For precomputed lessons, typeset in Node at compile time and ship the paths.
3. **Text: LXGW WenKai Screen as primary, Xiaolai as fallback**, loaded via unicode-range web fonts. Render finished `<text>`, then reveal with a per-character clip wipe and a pen-tip sprite. This matches Sia's approach without stroke data.
4. **Layout:** pretext `rich-inline`, with formulas as atomic boxes sized from MathJax metrics. Fall back to `linebreak` plus a ~150-line greedy breaker with Chinese punctuation rules. Keep Sia's fixed logical column so layout does not depend on window size.
5. **Hand-drawn style:** rough.js with a seed of hash(session, element) for boxes, underlines and arrows; rough-notation for annotations over anchor rects. Keep geometry figures clean, with no jitter.
6. **2D figures:** the kernel outputs named entities with coordinates; draw them with a thin in-house SVG primitive set (segment, arc, angle mark, tick, label). Use JSXGraph (MIT option) for function graphs, conics and draggable points rather than as the source of truth.
7. **3D solid geometry: no WebGL in the first milestone.** The kernel projects in oblique or orthographic view and splits each edge into visible and hidden intervals analytically. Those go out as solid and dashed SVG lines in the same pipeline, so reveal, labels and annotations are identical to 2D. Drag-rotate just recomputes the projection. Add three.js later for curved surfaces and molecules.
8. **Clock and sync:**
   - The only time base is the audible clock: samples actually played, reported by the AudioWorklet, minus output latency.
   - Each element carries a cue of (utterance id, character offset), resolved to milliseconds when TTS character timings arrive.
   - A min-heap fires reveals. Duration runs to the next cue, clamped per element type; up to 600 ms late compresses, beyond that snaps to done.
   - Every reveal is a pure function of progress, evaluated each frame from the audio clock. Pause, barge-in cut, seek, replay and speed change are then all the same render call.
   - Tweening: Web Animations API or a pinned anime.js; no GSAP.
   - Without TTS timestamps, interpolate by character count within the sentence (punctuation weighted), then sentence end, then wall clock, and log which fallback was used.
   - Precomputed lessons have full audio up front, so timings can be baked into the lesson file.

## RISKS / UNVERIFIED

- **MathJax Chinese handling:** that CJK inside `\text{}` falls back to a browser-font `<text>` node, and the per-glyph path option, are from memory of MathJax docs. Test for baseline and width mismatch.
- **anime.js v5:** published six days ago; timeline seek and manual engine tick were not checked. Pin a version or use the Web Animations API.
- **pretext atomic boxes:** the README shows chips and images in `rich-inline`, but formula-sized atomic items and Chinese punctuation rules were not tested.
- **Analytic hidden-line code is ours to write.** No reusable permissive library was found for dashed hidden edges of labelled polyhedra.
- **three.js two-pass dashed edges** (solid pass plus a dashed pass with `GreaterDepth`) is a forum-documented trick; the dashed combination was not seen working.
- **SVG performance** on very long boards and low-end phones is unmeasured; Konva or PixiJS is the fallback.
- **Font payload:** full WenKai is tens of MB; depends on unicode-range splitting. `lxgw-wenkai-screen-web` is labelled MIT on npm while the font itself is OFL; ship the OFL notice. The cn-font-split repo was not checked.
- **GSAP and tldraw licence terms can change;** both are excluded regardless.
- **OpenMAIC** was AGPL before v0.3.0; only read MIT-era code.
- **Small projects** (Chalk, MathVoice, agathon, ai-live-tutor) are single-author with no or unclear licences; use for ideas only.
- **Mafs and rough.js are effectively unmaintained.** rough.js is small enough to vendor.

## survey:docs

# Document/photo ingestion and precise annotation: MVP candidates

Repo metadata is from `gh api` on 2026-12-07. "Tested" means I ran it on this M1 Max (CPU only) in a scratch venv.

## Candidates

| Name | Repo | License | Last push | Stars | Fit | Notes |
|---|---|---|---|---|---|---|
| **RapidOCR 3.10** | RapidAI/RapidOCR | Apache-2.0 | 2026-12-07 | 8.7k | **Pick: OCR + char boxes** | Tested. ONNX Runtime, no Paddle needed; defaults to PP-OCRv6 small. `return_word_box=True, return_single_char_box=True` gave per-character boxes for Chinese, letters, digits and `⊥ ∥ ∠ ° =`. |
| **PaddleOCR 3.8** | PaddlePaddle/PaddleOCR | Apache-2.0 | 2026-12-03 | 93.9k | **Pick: layout + formula** | Tested with the `paddlepaddle` 3.3.1 arm64 macOS wheel. PP-DocLayout_plus-L finds inline formula regions; PP-FormulaNet_plus-M returns LaTeX. Also ships PP-StructureV3 and PaddleOCR-VL-1.8 (not tested). |
| RapidDoc | RapidAI/RapidDoc | Apache-2.0 | 2026-12-06 | 250 | Alternative | PP-StructureV3 models as ONNX, has `use_word_box`. README says it is derived from MinerU, so licence provenance needs checking. |
| Apple Vision (ocrmac) | straussmaximilian/ocrmac | MIT | 2026-01-08 | 556 | Second reader only | Tested. `boundingBoxForRange` does give per-character boxes for Chinese, but it misread math: `⊥`→`L`, `∥`→`/|`, `∈`→`E`, `x²`→`x2`. First call took 29.8 s. macOS only. |
| docling | docling-project/docling | MIT (models per package) | 2026-12-07 | 71.6k | Skip | Document-conversion oriented; Chinese exam layout and char-level output not verified. |
| MinerU | opendatalab/MinerU | Custom: Apache-2.0 plus attribution and size-threshold terms | 2026-12-07 | 84.8k | Skip | LICENSE file is no longer AGPL, but it is not plain Apache. Block-level output, heavy. |
| marker / surya | datalab-to/marker, datalab-to/surya | Code Apache-2.0; weights modified OpenRAIL-M (free under $5M) | 2026-12-04 | 41.2k / 21.7k | Skip | Code is no longer GPL. Surya 2.5 is VLM-based with block-level HTML; no char boxes found in the README. |
| texify | VikParuchuri/texify | GPL-3.0, archived | 2025-01-29 | 1.1k | Avoid | |
| UniMERNet | opendatalab/UniMERNet | Apache-2.0 | 2025-09-28 | 517 | Formula fallback | Not tested. |
| pix2tex | lukas-blecher/LaTeX-OCR | MIT | 2025-01-18 | 16.6k | Skip | Stale. |
| Pix2Text | breezedeus/Pix2Text | MIT | 2026-08-23 | 3.3k | Caution | Integrates DocLayout-YOLO, which is AGPL-3.0. |
| **pypdfium2** | pypdfium2-team/pypdfium2 | Apache-2.0 / BSD-3 | 2026-12-01 | 877 | **Pick: render + PDF char boxes** | Tested. `get_charbox` works. |
| pdfplumber | jsvine/pdfplumber | MIT | 2026-11-21 | 11.0k | Alternative | |
| PyMuPDF | pymupdf/PyMuPDF | AGPL-3.0 | 2026-12-04 | 11.3k | Avoid | |
| **pdf.js** | mozilla/pdf.js | Apache-2.0 | 2026-12-07 | 54.3k | **Pick: client rendering** | `pdfjs-dist` 6.5.438. |
| react-pdf | wojtekmaj/react-pdf | MIT | 2026-12-07 | 11.2k | Optional wrapper | |
| EmbedPDF SDK | embedpdf/embed-pdf-viewer | Apache-2.0 for `@embedpdf/*`; server is FCL | 2026-12-07 | 4.7k | Alternative viewer | More than the MVP needs. |
| react-pdf-highlighter | agentcooper/react-pdf-highlighter | MIT | 2024-11-22 | 1.4k | Skip | Stale; built for user text selection. |
| recogito text/pdf-annotator | recogito/text-annotator-js | BSD-3 | 2026-12-04 | 109 | Later | For the student's own notes layer. |
| annotorious | annotorious/annotorious | BSD-3 | 2026-11-18 | 880 | Later | User-drawn image annotation. |
| **roughjs** / rough-notation | rough-stuff/rough, rough-stuff/rough-notation | MIT | 2024-07 / 2024-03 | 21.6k / 9.8k | **Pick: hand-drawn marks** | Small and stable, though not recently updated. |
| SoM | microsoft/SoM | MIT | 2024-08-19 | 1.6k | Idea only | Stale; we need only the numbered-overlay idea. |
| OmniParser | microsoft/OmniParser | CC-BY-4.0 | 2026-11-25 | 25.7k | Avoid | Not checked beyond the repo licence. |

## What the tests showed

- **Scanned exam page** (A3, two columns, rendered at 150 dpi, 2480×1753): RapidOCR took 4.2–4.7 s and returned 168 lines and 1,809 character boxes, 95 of them below 0.8 confidence.
- **Two weaknesses on that page:** reading order interleaves the two columns, and stacked fractions and roots come back as fragments (`9. 若(3x−`, `√x`, `1`, `2`).
- **Layout:** PP-DocLayout_plus-L took 3.3 s and found 47 formula regions and 59 text blocks.
- **Formula:** PP-FormulaNet_plus-M took 0.8–1.8 s per formula; the four I sampled gave plausible LaTeX (not compared against the source). Cold model load is 15–25 s.
- **PDF text layers are unreliable.** Of four real exam PDFs on this machine:
  - one is image-only;
  - one has a clean text layer;
  - one has text but every formula is an embedded image (42 image objects on page 1);
  - one has a broken font mapping, so Chinese comes back as `!"#$`.
- **Disk:** `df` shows 123 GB free, not 45 GB.

## Recommendation

**Rasterise every page and OCR it; treat the PDF text layer as an optional sharpening step.** The four local PDFs show the text layer cannot be the primary source, and one path gives PDFs and photos the same anchor model.

1. **Normalise.** PDFs: render each page with pypdfium2 at 150–200 dpi. Photos: apply EXIF rotation only (deskew and flattening later).
2. **Layout.** PP-DocLayout_plus-L gives text, formula, image and title blocks plus column order. Split questions by a question-number regex over the ordered lines.
3. **OCR.** RapidOCR with character boxes gives lines and tokens. Assign lines to blocks.
4. **Formulas.** A layout formula region becomes one formula node. Run PP-FormulaNet_plus lazily, per question being taught, because 47 formulas at about 1 s each is too slow per page. Issue no token IDs inside stacked formulas; they are addressable as a whole only.
5. **Native PDFs.** Use PDFium character boxes only when the text-layer string for that line matches OCR exactly on letters, digits and operators. Otherwise keep the OCR boxes.
6. **Anchor index.** JSON keyed by content SHA-256: page → block (`q17`) → line (`q17.L2`) → token (`q17.L2.t5`), with page-normalised quads, confidence and source. Ship it to the client.
7. **LLM interface.** Give the model a text-only anchor digest, e.g. `[q17.L2] PA⊥底面ABCD，…`. It emits `mark ref=q17.L2 ~"PA⊥底面ABCD" style=rule` attached to a speech cue. This needs no vision model, which matters with no API keys.
8. **Resolver.** Exact quote match within the line → token span → union of quads. On failure, fall back to a whole-line side bar and flag it as coarse. Never fuzzy-match letters or digits.
9. **Client.** pdf.js canvas (or the page image for photos) with an SVG overlay in the same page-normalised coordinates. Draw roughjs strokes animated by `stroke-dashoffset`, triggered by the audible clock. Skip the highlighter libraries; they solve user selection, not programmatic marks.

**How vision models pick marks.** Set-of-Mark overlays numbered labels on regions so the model answers with a number, not coordinates. For us that is a short PIL script drawing block and line IDs on the page image, used only at lesson-prep time when a vision model is available. No SAM and no SoM repo code is needed.

**Best paid option.** Mathpix `v3/text` with `include_word_data` / `include_line_data` returns per-word and per-line boxes with confidence. Chinese vendors (Baidu, Aliyun, Tencent education OCR) are the likely domestic equivalents.

## Risks / unverified

- **Handwriting.** No student handwriting sample was tested; PP-OCR's handwriting claims and PP-FormulaNet on handwritten math are unverified.
- **Formula tokens.** Symbol-level anchors inside fractions and roots are not solved by any candidate; the MVP stops at whole-formula granularity.
- **Reading order.** I confirmed the interleaving problem but did not test the layout-based fix end to end, nor PP-StructureV3 as a whole pipeline.
- **OCR accuracy.** No formula-level error rate was measured; high-confidence misreads (1/7, lost minus signs) remain possible.
- **Licences.** RapidDoc's Apache-2.0 claim over MinerU-derived code, the model-weight licences for docling, and OmniParser's weights were not checked.
- **Vision grounding.** Search confirmed only the original SoM paper. Claims about Gemini, Qwen or Claude coordinate output were not verified this session.
- **Paid APIs.** Mathpix box geometry format and pricing, and all Chinese vendor capabilities and prices, are unverified.
- **Latency.** All timings are CPU on this machine; cold model load of 15–25 s means the ingest service must stay warm.
- **Photos.** Perspective correction and the inverse mapping back to the original image were not evaluated.

## Left on disk

- Test venv (1.1 GB): `/private/tmp/claude-501/-Users-gordonyoung-Desktop-Projects/421de46a-3466-4bf0-866a-4f1aec43e085/scratchpad/ocrtest/venv`
- Test scripts and a rendered exam page are in the same `ocrtest` folder.
- New model downloads in `/Users/gordonyoung/.paddlex/official_models`: `PP-DocLayout_plus-L` (130 MB) and `PP-FormulaNet_plus-M` (600 MB).
- Nothing was written to the project folder.

## survey:voice

# Real-time voice pipeline: candidates and MVP recommendation

Metadata is from `gh api` on 2026-12-07. "Tested" means I ran it on this M1 Max today. GitHub now redirects `FunAudioLLM/*` to `QwenAudio/*` and `Blaizzy/mlx-audio` to `Neywa-Labs/mlx-audio`.

## Candidates

| Name | Repo | License | Last push | Stars | Fit | Notes |
|---|---|---|---|---|---|---|
| **Pipecat** 1.18.0 | pipecat-ai/pipecat | BSD-2 | 2026-12-07 | 17.6k | **Pick** | Built-in local services: FunASR/SenseVoice STT, MLX-Whisper, Kokoro, Silero VAD, smart-turn v3. SmallWebRTC transport (aiortc) needs no media server. Word-timestamp TTS base class pushes per-word frames timed to the output clock and sends them to the client as RTVI messages. |
| Pipecat web client | pipecat-ai/pipecat-client-web, -transports | BSD-2 | 2026-12-05 | 327 / 31 | **Pick** | `@pipecat-ai/client-js` 1.18.0, `small-webrtc-transport` 1.11.4. Mic via getUserMedia, so browser echo cancellation applies. |
| LiveKit Agents 1.9.1 | livekit/agents (+ livekit/livekit) | Apache-2.0 | 2026-12-07 | 15.5k / 22.6k | Production option | Needs livekit-server. No sherpa/FunASR/Kokoro plugin, so local Chinese means custom plugins. `use_tts_aligned_transcript` gives word timings only for Cartesia/ElevenLabs. |
| TEN framework | TEN-framework/ten-framework | Apache-2.0 plus Agora conditions | 2026-12-07 | 11.3k | **Reject** | Licence forbids hosting on end-user devices and competing with Agora. Best catalogue of China vendors (bytedance, aliyun, tencent, xfyun, minimax), useful as reference only. |
| sherpa-onnx 2.0.3 | k2-fsa/sherpa-onnx | Apache-2.0 | 2026-12-07 | 16.5k | **Pick (ASR)** | onnxruntime only, no torch; macOS arm64 and WASM. Its TTS returns samples only, no timestamps (checked `offline-tts.h`). |
| SenseVoice-small | QwenAudio/SenseVoice; modelscope/FunASR | MIT code; FunASR model licence (attribution required) | 2026-12-02 | 9.9k / 21.2k | **Pick** | Tested via sherpa int8 (237 MB): 7.2 s of Chinese in 280–580 ms, correct. Not streaming; run it per VAD segment. |
| X-ASR streaming zipformer zh-en (2026-06) | Gilgamesh-J/X-ASR | Apache-2.0 | 2026-07-29 | 239 | **Pick (partials)** | Tested: 160 ms chunks, punctuation, RTF 0.27 on 2 threads, first partial at 0.8 s, correct. Small project. |
| mlx-whisper / whisper.cpp | ml-explore/mlx-examples; ggml-org/whisper.cpp | MIT | 2026-04-06 / 2026-12-07 | 9.1k / 56k | Fallback | Pipecat has `WhisperSTTServiceMLX`. Not streaming; not benchmarked here. |
| **edge-tts** 7.4.2 | rany2/edge-tts | LGPL-3 (server-side) | 2026-12-05 | 12.7k | **Pick (dev, precompute)** | Tested: zh-CN-Xiaoxiao returns WordBoundary offsets per Chinese word and reads "A", "AC". First audio 2.2–3.0 s from this network. Unofficial Microsoft endpoint, so dev only. |
| **Kokoro v1.1-zh** + kokoro-onnx 0.6.1 | hexgrad/kokoro; thewh1teagle/kokoro-onnx | Apache-2.0 weights; MIT wrapper | 2025-08-06 / 2026-09-01 | 10.7k / 3.0k | **Pick (local live)** | Tested: `create_timed()` gives per-phoneme timings (syllables end in a tone digit, so they map to characters). RTF 0.29–0.39 on CPU, fp16 164 MB. Latin letters came out as "❓" and were not spoken. Pulls phonemizer and espeak-ng (GPL-3) as dependencies. |
| CosyVoice (open source) | QwenAudio/CosyVoice | Apache-2.0 | 2026-05-25 | 24.7k | Skip | Torch-heavy. No timestamp output found (unverified). The hosted DashScope version has `word_timestamp_enabled` (per-character, streaming only). |
| MeloTTS | myshell-ai/MeloTTS | MIT | 2024-12-24 | 7.7k | Skip | Stale; no timestamps. |
| fish-speech / IndexTTS / ChatTTS | fishaudio; index-tts; 2noise | Fish community licence / bilibili licence / AGPL-3 | 2026 | 34k / 25k / 40k | **Reject** | Fish: no hosted service without a paid licence. ChatTTS: AGPL. |
| Silero VAD v6.3 | snakers4/silero-vad | MIT | 2026-11-26 | 10.8k | **Pick** | Bundled in Pipecat. |
| @ricky0123/vad-web 0.0.31 | ricky0123/vad | ISC (model MIT) | 2026-09-12 | 2.1k | **Pick (client)** | In-browser Silero for local duck/pause. |
| **smart-turn v3.2** | pipecat-ai/smart-turn | BSD-2, code and weights | 2026-11-09 | 1.7k | **Pick** | Chinese is one of 23 languages; 8 MB ONNX bundled in Pipecat. Audio-based, so it does not wait for ASR. |
| LiveKit turn-detector | HF livekit/turn-detector | LiveKit Model License | n/a | n/a | Only with LiveKit | Supports Chinese, but the weights may only be used with LiveKit Agents. |
| TEN turn-detection / TEN VAD | TEN-framework/* | Apache-2.0 plus Agora conditions | 2026-11 / 12 | 628 / 2.3k | **Reject** | Same restrictions; turn model is a Qwen2.5-7B, too heavy anyway. |

Paid TTS with timestamps (none tested, no keys):
- **Azure:** Pipecat's `AzureTTSService` already handles CJK word boundaries (confirmed in code).
- **Volcengine Doubao:** `with_timestamp=1` gives character-level timestamps on the V1 HTTP endpoint; v3 streaming is unconfirmed.
- **DashScope CosyVoice v2/v3:** `word_timestamp_enabled`, streaming only.
- **MiniMax:** `subtitle_type` offers `word_streaming`, but Pipecat's MiniMax service has no timestamp handling and Vapi's docs call the timing coarse.
- **Cartesia Sonic-3:** supports `zh` and `add_timestamps`; Chinese granularity is unconfirmed.

## RECOMMENDATION

**MVP stack: zero keys, each component run or dependency-resolved on this Mac today.**

1. **Orchestration: Pipecat 1.18 with SmallWebRTCTransport**, browser side on `@pipecat-ai/client-js` and `small-webrtc-transport`. It is one Python process with no media server. It is the only framework that ships local Chinese ASR, local TTS, VAD and an openly licensed Chinese turn model. `uv pip install "pipecat-ai[webrtc,silero,kokoro,runner,websocket]" sherpa-onnx edge-tts` resolves on Python 3.12 arm64 to 111 packages with no torch.
2. **Echo cancellation and interruption:** use getUserMedia with `echoCancellation`, `noiseSuppression` and `autoGainControl` on. Server-side Silero plus smart-turn v3.2 decide turn start and end, and Pipecat's interruption cancels LLM and TTS. Add `@ricky0123/vad-web` in the page for the local, reversible duck-then-pause steps. Keep a spacebar/button interrupt and a half-duplex fallback.
3. **ASR:** write a small custom Pipecat STT service over sherpa-onnx. SenseVoice int8 produces the final transcript per VAD segment (about 0.3–0.6 s). The X-ASR streaming zipformer supplies partials for barge-in adjudication and echo-text matching. Pipecat's built-in `FunASRSTTService` is the no-code fallback, but it pulls torch (about 2 GB).
4. **TTS with timestamps, in two lanes:**
   - **Precomputed lessons:** edge-tts offline, producing audio plus a WordBoundary table cached with the lesson. The client plays this itself and drives the board from its own audio clock (`AudioContext` time minus output latency). That gives exact sync with no jitter buffer in the path. On a user-started-speaking event the client pauses the lesson player.
   - **Live answers:** Kokoro v1.1-zh through a custom Pipecat word-timestamp TTS service (about 100 lines) that calls `create_timed()` and groups phonemes into characters. A 2 s sentence synthesises in roughly 0.6–0.8 s by the measured RTF. edge-tts is the quality fallback where 2–3 s to first audio is acceptable.
5. **Sync protocol:** normalise every TTS to "character range → ms". Board frames travel as RTVI `server-message`. Use `tts-raw-text`; `bot-tts-text` is deprecated.

**Production upgrade path**
- **TTS:** Volcengine Doubao or DashScope CosyVoice-v3 for mainland; Azure or Cartesia overseas. Only the adapter changes; Azure is already built into Pipecat.
- **ASR:** Volcengine streaming, or self-hosted FunASR streaming paraformer with per-beat hotwords.
- **Transport:** stay on Pipecat. Move to Pipecat's LiveKit transport or a custom WebSocket/Opus path when mobile or weak networks matter.
- **Desktop shell:** native AEC3.
- **Turn detection:** keep smart-turn, and add an LLM classifier for backchannels.

## RISKS / UNVERIFIED

- **Not run end to end.** I tested edge-tts, Kokoro timings and both ASR models separately, and resolved the Pipecat dependencies. I did not run the assembled pipeline or a browser session.
- **Speaker-mode echo cancellation is the biggest risk.** Chrome's software canceller uses an internal playout loopback (Chrome blog), but whether locally played lesson audio (WebAudio or `<audio>`) is cancelled as well as WebRTC audio is unconfirmed, and so is Safari. Sia failed exactly here. Test in week 1; if it fails, route lesson audio through the WebRTC track or go half-duplex.
- **WebRTC timing offset.** Pipecat times word events to its server output clock. The client jitter buffer adds an unmeasured offset (my estimate 50–150 ms), so the live lane needs calibration.
- **Kokoro drops Latin letters** unless given an English G2P callable. Vertex names such as A, B, C need a deterministic reader ("A" → "诶") or misaki-en. Prosody and polyphone accuracy on maths terms were not evaluated.
- **GPL in the dependency tree.** kokoro-onnx installs phonemizer and espeak-ng (GPL-3) and edge-tts is LGPL-3, all server-side. For production, call the ONNX model directly with misaki-zh (Apache-2.0), or use paid TTS.
- **edge-tts** has no SLA, unclear terms of use and possible throttling. Dev only.
- **ASR was tested only on clean synthetic speech.** Real student microphones, accents and maths vocabulary (hotwords) are untested. SenseVoice weights require attribution; commercial terms should be read in full.
- **Paid APIs unconfirmed:** Volcengine v3 streaming timestamps, MiniMax WebSocket word timing, Cartesia Chinese granularity, and free quotas.
- **smart-turn on hesitant teenage Chinese speech** is unmeasured.
- **Test artefacts** (about 1 GB of models plus scripts) are in `/private/tmp/claude-501/-Users-gordonyoung-Desktop-Projects/421de46a-3466-4bf0-866a-4f1aec43e085/scratchpad/voice-test/`. The scratchpad can be cleared, so copy `models/` out if you want to reuse it.

## survey:kernel

# Deterministic science kernels and diagram DSLs: MVP reuse report

Metadata is from `gh api` and the npm/PyPI registries on 2026-12-07; "last" is the repo's `pushed_at`. Items I could not check are listed under RISKS/UNVERIFIED.

## Candidates

| Name | Repo | License | Last | Stars | Fit | Notes |
|---|---|---|---|---|---|---|
| **SymPy** 1.14 | sympy/sympy | BSD-3 | 2026-12 | 15.2k | **Core kernel** | Exact radicals and symbolic parameters; `sympy.geometry` has Point3D/Line3D/Plane. Tested locally, see below. |
| scikit-spatial | ajhynes7/scikit-spatial | BSD-3 | 2026-12 | 104 | Low | Float only; SymPy `lambdify` covers the float path. |
| Penrose 3.3.1 | penrose/penrose | MIT | 2026-11 | 8.0k | Reject as kernel | Layout by numerical optimisation, 2D only; coordinates are not exact. |
| AlphaGeometry DDAR | google-deepmind/alphageometry | Apache-2.0 | 2026-01 | 4.9k | Later | Plane-geometry olympiad proofs only; no 3D, no metric answers. |
| Newclid 3.0.1 | Newclid/Newclid | Apache-2.0 (PyPI and `newclid/LICENSE`) | 2026-02 | 100 | Later | Cleaner AlphaGeometry-style DSL and solver, with a C++ engine (`yuclid`). Useful for 2D proof checking after the MVP. |
| GeoGebra | geogebra/geogebra | Non-commercial; commercial embedding needs a paid agreement | 2026-12 | 2.4k | **Reject** | Do not emit its command language either, to avoid lock-in. |
| JSXGraph 1.14.4 | jsxgraph/jsxgraph | MIT or LGPL-3 (dual) | 2026-12 | 1.5k | Optional 2D renderer | Has `src/3d` (polyhedron3d, sphere3d, view3d). The standalone JessieCode DSL repo is LGPL-3 only. 75 MB unpacked on npm. |
| Mafs 0.21 | stevenpetryk/mafs | MIT | 2026-11 | 3.5k | Optional | React 2D maths components. |
| three.js / three-bvh-csg | mrdoob/three.js, gkjohnson/three-bvh-csg | MIT | 2026-12 / 2026-11 | 120.6k / 970 | 3D render | Display only; the kernel computes sections exactly. |
| TikZ + tkz-euclide | pgf-tikz/pgf, al-ma-dev/tkz-euclide | LPPL 1.3c | 2026-11 | 1.4k / 12 | Reject for runtime | Needs a TeX install; static output with no named, animatable entities. TikZJax (LPPL, 569 stars) is stale since 2024-07. |
| Asymptote | vectorgraphics/asymptote | GPL-3.0 | 2026-12 | 701 | Reject | Copyleft, static output. |
| CindyJS | CindyJS/CindyJS | Apache-2.0 | 2026-10 | 724 | Low | Its own scripting runtime; float. |
| Inter-GPS | lupantech/InterGPS | MIT | 2025-03 | 178 | Reference | Geometry3K data and a formal-language parser; English, 2D. |
| FormalGeo | FormalGeo/FormalGeo | **Conflict**: GitHub LICENSE is GPL-3.0 (changed 2026-07), PyPI 2.2.2 says MIT | 2026-07 | 45 | Avoid the code | The FormalGeo7K dataset repo (BitSecret/FormalGeo7K) is MIT. |
| GeoQA / GeoQA+ / UniGeo | chen-judge/GeoQA, SCNU203/GeoQA-Plus, chen-judge/UniGeo | **No license** | 2022–2024 | 77 / 20 / 34 | Internal eval only | Chinese plane geometry. |
| **RDKit** 2026.9.3 | rdkit/rdkit | BSD-3 | 2026-12 | 3.7k | **Chemistry kernel** | arm64 macOS wheel is 24.7 MB. Valence check, 2D coordinates, ETKDG, canonical SMILES. |
| RDKit.js | npm `@rdkit/rdkit` 2026.9.3 | BSD-3 (npm) | 2026-09 | 257 | Optional client | 7.6 MB WASM; the MVP can ship server-computed SVG or coordinates instead. |
| SmilesDrawer 2.4.2 | reymond-group/smilesDrawer | MIT | 2026-12 | 622 | Fallback | Light client-side 2D drawing. |
| OpenChemLib JS 9.26 | cheminfo/openchemlib-js | BSD-3 | 2026-12 | 93 | Fallback | Alternative to RDKit.js. |
| 3Dmol.js 3.0 | 3dmol/3Dmol.js | BSD-3 | 2026-12 | 1.0k | 3D molecules | Or draw ball-and-stick in the existing three.js scene to share the camera. |
| Ketcher | epam/ketcher | Apache-2.0 | 2026-12 | 957 | After MVP | Student structure input. |
| ChemPy 0.10.2 | bjodah/chempy | BSD-2 | 2026-10 | 659 | Reuse or copy the idea | `balance_stoichiometry` uses a SymPy nullspace. |
| chembalance | Ali-Marandi/chembalance | MIT | 2026-08 | 108 | Alternative | Exact rational balancing. |
| mhchem | bundled in KaTeX (KaTeX/KaTeX) | MIT | 2026-12 | 20.6k | Equation display | |
| OPSIN | dan2097/opsin | MIT | 2026-11 | 249 | Low | English IUPAC names only; Chinese names need our own dictionary. |
| MolScribe / DECIMER / MolGrapher | thomas0809/MolScribe, Kohulan/DECIMER-Image_Transformer, DS4SD/MolGrapher | MIT (code) | 2025-01 / 2026-10 / 2025-11 | 350 / 420 / 100 | After MVP | Structure-image recognition. |
| Open Babel / CDK | openbabel/openbabel, cdk/cdk | GPL-2 / LGPL-2.1 | 2026 | 1.4k / 614 | Reject | |
| pedigreejs | CCGE-BOADICEA/pedigreejs | GPL-3 | 2026-10 | 79 | **Reject** | |
| open-pedigree | phenotips/open-pedigree | LGPL-2.1 | 2024-01 | 61 | Reject | Stale. |
| kinship2 (R) | mayoverse/kinship2 | GPL-2 | 2024-06 | 19 | Reject | |
| ped_draw | mvelinder/ped_draw | MIT | 2022-02 | 24 | Reference only | Python + Graphviz, static. |
| Pedview | DKunLee/Pedview | MIT | 2026-09 | 1 | Unproven | |
| family-chart / relatives-tree / dTree | donatso/family-chart, SanichKotikov/relatives-tree, ErikGartner/dTree | MIT | 2026-04 / 2025-03 / 2024-05 | 806 / 57 / 558 | Layout reference | Genealogy trees without genetics symbols. |
| dagre | dagrejs/dagre | MIT | 2026-11 | 5.9k | Optional layout | elkjs is EPL-2.0, weak copyleft; avoid on the client. |
| Punnett/Mendel solvers | luetkemj/punnett-square and others | MIT or GPL | 2017–2021 | under 10 | **Write our own** | Nothing mature exists. |
| GAOKAO-Bench | OpenLMLab/GAOKAO-Bench | Apache-2.0 | 2025-01 | 818 | **Eval** | 2010–2022 national papers, 1781 objective + 1030 subjective, text only. The -Updates repo (2023+) has no license. |
| GAOKAO-MM | OpenMOSS/GAOKAO-MM | Apache-2.0 | 2024-03 | 84 | **Eval (with figures)** | Reported as 646 multiple-choice questions with 897 images, 8 subjects. |
| AGIEval | ruixiangcui/AGIEval | MIT | 2024-06 | 776 | Eval | |
| SolidGeo | HarryYancy/SolidGeo | **CC BY-NC 4.0** | 2025-11 | 13 | Internal eval only | 3,113 solid-geometry problems. |
| DynaSolidGeo | ChangtiWu/DynaSolidGeo | MIT | 2026-01 | 10 | Eval | Reportedly seeded from gaokao solid geometry. |
| MathVerse / MathVista | ZrrSkywalker/MathVerse, lupantech/MathVista | MIT / CC-BY-SA-4.0 | 2025 / 2026 | 183 / 367 | Secondary | English. |
| CMM-Math | ECNU-ICALK/EduChat-Math | none | 2024-10 | 62 | Internal only | Chinese multimodal maths. |

## Recommendation

**Use one Python kernel service built on SymPy and RDKit, with a thin operator layer we write ourselves, and our own JSON scene script.** No existing DSL fits: Penrose is inexact, AlphaGeometry and Newclid are 2D proof-only, GeoGebra is not licensable for free, and TikZ and Asymptote are static with unsuitable licenses or toolchains.

I tested SymPy 1.14 locally on the M1, in a scratch venv:

| Test | Result | Time |
|---|---|---|
| Pyramid with symbolic `a`: dihedral cosine, line-plane sine, point-plane distance, volume | Exact values, e.g. `2√19/19`, `2√57·a/19` | 189 ms with raw vectors and `simplify` |
| Same dihedral and distance through `sympy.geometry.Plane` | Same values | 23 ms |
| Cube section by a plane through three points | Exact hexagon, 6 named vertices | 119 ms |
| Rhombus with symbolic angle θ: AC ⟂ BD | Proven (dot product simplifies to 0) | 21 ms |
| Redox balancing by nullspace (KMnO₄ + HCl) | 2, 16, 2, 2, 8, 5 | under 1 ms |

That is fast enough for precomputed lessons and acceptable for live use.

**Reuse**
- **Maths:** SymPy for exact values, `lambdify` for the float evaluator sent to the client, three.js for 3D rendering, KaTeX for formulas. For 2D, render kernel coordinates with the board's own canvas/SVG; JSXGraph under its MIT option is the fallback.
- **Chemistry:** RDKit on the server (SMILES validation, 2D coordinates, ETKDG with a fixed seed), ChemPy or about 40 lines of SymPy nullspace for balancing, KaTeX mhchem for display, 3Dmol.js or three.js for 3D molecules.
- **Evaluation:** GAOKAO-Bench and GAOKAO-MM (both Apache-2.0) as the regression set, plus DynaSolidGeo (MIT) for solid geometry. Keep SolidGeo and GeoQA internal.

**Write ourselves** (roughly 1.5–2.5k lines of Python for the MVP)
1. Geometry operator layer over SymPy:
   - solid templates: cube, cuboid, right prism, regular pyramid, pyramid with a perpendicular lateral edge, cylinder, cone, sphere;
   - constructors: midpoint, ratio point, foot, intersection, parallel/perpendicular through a point, section;
   - measures: distance, line-line, line-plane and dihedral angles, area, volume;
   - predicates returning proved / refuted / undecided.
2. A whitelisted expression parser. SymPy's `parse_expr` uses `eval`, so do not feed it model output.
3. Oblique-projection and camera selection, and the float export.
4. Pedigree layout: generation layering with standard symbols, about 300 lines, borrowing ideas (not code) from relatives-tree.
5. A Mendel/Punnett enumerator with `Fraction` probabilities, about 200 lines.
6. A Chinese chemical name to SMILES dictionary.

**Defer:** structure-image recognition, Newclid proof checking, mechanism arrows, apparatus diagrams, Ketcher.

**Minimal script the model emits** (semantics only; numeric coordinates are a compile error unless quoted from the problem):

```json
{"scene":"g1","dim":3,"params":{"a":"a>0"},
 "solid":{"type":"pyramid","apex":"P","base":{"shape":"rect","verts":"ABCD","AB":"2*a","AD":"a"},
          "apex_rule":{"perp_to_base_at":"A","PA":"sqrt(3)*a"}},
 "build":[{"id":"E","op":"midpoint","of":["P","C"]},
          {"id":"pi1","op":"plane","through":["P","B","D"]},
          {"id":"H","op":"foot","from":"A","onto":"pi1"},
          {"id":"S","op":"section","plane":["E","B","D"]}],
 "ask":[{"id":"q1","op":"dihedral","edge":["B","D"],"sides":["P","A"]},
        {"id":"q2","op":"angle_line_plane","line":["A","E"],"plane":"pi1"},
        {"id":"q3","op":"dist","from":"C","to":"pi1"}],
 "claim":[{"id":"c1","op":"perp","a":["A","C"],"b":["B","D"]}]}
```

- 2D uses the same shape with `"dim":2` and ops such as `point`, `line`, `circle`, `conic` (`"eq":"x^2/4+y^2=1"`), `intersect`, `tangent`, `plot` (`"expr":"x^2-2*x"`).
- The kernel returns, per id: exact value, LaTeX, float coordinates, visibility (solid or dashed), and a three-valued verdict for each claim.
- The board script refers only to ids, for example `draw seg A-E`, `mark angle q1`, `write $q3.latex`. The model never types a number the kernel did not produce.
- A web search surfaced GeoGenBench (NeurIPS 2026), reported as finding that a typed intermediate representation beats raw TikZ for every model tested, by 2–25 points. That supports this design, but I only saw the search summary.

## Risks / unverified

- **FormalGeo license conflict** (GPL-3.0 on GitHub, MIT on PyPI): treat the code as GPL and do not vendor it.
- **Dataset rights:** GeoQA, GeoQA+, UniGeo, CMM-Math and GAOKAO-Bench-Updates carry no license; SolidGeo is non-commercial. The GAOKAO-MM authors assert gaokao questions are public domain in China; that is their position, not legal advice.
- **GeoGebra terms** came from a search summary of geogebra.org/license (Nov 2025), not a direct read.
- **Not verified:** Newclid/`yuclid` build on Apple Silicon; RDKit.js on WKWebView; licenses of MolScribe and DECIMER model weights; Pedview quality; GAOKAO-MM counts (search summary only).
- **Version numbers** for `@rdkit/rdkit`, smiles-drawer and 3dmol were read from npmmirror, not npmjs.org.
- **SymPy performance:** `simplify` can blow up on nested radicals with several parameters. It needs per-operator timeouts, a fallback to random-instance numeric checks, and a cache keyed by (operator, arguments, kernel version). My test covered easy cases only.
- **No Chinese-language support** exists in any of these kernels; names, readings and the chemical dictionary are our work.
- **Maintenance:** GAOKAO-Bench and GAOKAO-MM are unmaintained since 2025-01 and 2024-03, which is fine for static evaluation data.

Test files are in /private/tmp/claude-501/-Users-gordonyoung-Desktop-Projects/421de46a-3466-4bf0-866a-4f1aec43e085/scratchpad/kv (script `t.py`, venv `.venv`).