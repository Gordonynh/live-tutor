// Voice activity detection on the microphone (docs/V05-ARCH.md §6.1–6.2).
//
// v0.7 shape: detectors take the uplink's 512-sample Int16 frames (32 ms at 16 kHz) and report
// three edges: `onset` (maybe speech), `voiced` (confirmed speech) and `quiet` (speech over, or an
// onset that never got confirmed). Two kinds, named as in ClientCaps.vad: `rms` (levelVad,
// uplink/levelVad.ts: energy with an adaptive floor, always available, run inside the uplink's
// pure `step()`) and `silero` (sileroWorker: Silero v5 on onnxruntime-web in a Dedicated Worker,
// loaded by uplink/silero.ts). The hot upgrade itself is decided in uplink/frames.ts (only while
// the gate is closed and nobody talks); `FrameVad` below is what the page wires between the two:
//
//   preloadSilero()                                    lesson page opens
//   loadSilero().then(engine => {                      worker ready
//     vad = engine.detector()
//     vad.onEdge = (edge, gen) => neural.push({ edge, gen })   → UplinkEnv.neural of the next step()
//     vad.onFail = () => run(fallback(ctx))            back to levelVad
//     upgrade(ctx)                                     takes over at the next quiet frame
//   })
//   action {k:'vad', pcm, gen}  → vad.push(pcm, gen)   (the frame is copied, never transferred)
//   action {k:'reset'}          → vad.reset()
//   playback starts / stops     → vad.setPlaying(on)   (0.5 / 9 frames while playing, 0.35 / 4 idle)
//
// `createVad` is the v0.4–v0.6 entry point (a detector on a MediaStream, callbacks onOnset / onEnd).
// It stays for VoiceClient and the AEC test page until they move to the uplink (WP7-D / WP7-G); its
// Silero path now runs through the same worker instead of @ricky0123/vad-web's MicVAD.
import { createRmsVad } from './rms';

export type VadEdge = 'onset' | 'voiced' | 'quiet';
export type VadKind = 'silero' | 'rms';

/**
 * A detector fed one uplink frame at a time. Edges arrive asynchronously (the model runs in a
 * worker) and carry the tag their frame was pushed with (the uplink's `gen`), so the uplink can
 * drop edges that belong to an older generation.
 */
export interface FrameVad {
  readonly kind: VadKind;
  onEdge: ((edge: VadEdge, tag: number) => void) | null;
  /** the detector broke (inference failed, worker died); go back to levelVad */
  onFail: ((err: unknown) => void) | null;
  /** one 512-sample Int16 frame at 16 kHz; it is copied, the caller keeps it */
  push(frame: Int16Array, tag?: number): void;
  /** the tutor is playing: stricter thresholds */
  setPlaying(on: boolean): void;
  /** forget the current segment, the queue and the model state */
  reset(): void;
  dispose(): void;
}

// --- v0.4–v0.6 entry point ---------------------------------------------------------------------

export interface VadCallbacks {
  onOnset(): void;
  /** the voice stopped, or the onset was too short to count */
  onEnd(): void;
}

export interface VadHandle {
  kind: VadKind;
  /** is there voice right now (within the last ~150 ms)? */
  voiced(): boolean;
  /** the tutor is playing (stricter Silero thresholds); absent on the RMS gate */
  setPlaying?(on: boolean): void;
  stop(): void;
}

export interface VadOptions {
  /** false skips Silero and uses the RMS gate */
  silero?: boolean;
}

export async function createVad(stream: MediaStream, cb: VadCallbacks, opts: VadOptions = {}): Promise<VadHandle> {
  if (opts.silero !== false) {
    try {
      return await createStreamSilero(stream, cb);
    } catch (e) {
      console.warn('[voice] Silero VAD unavailable, using the RMS gate:', e);
    }
  }
  return createRmsVad(stream, cb);
}

/**
 * Silero on a MediaStream, for the entry point above: a 16 kHz AudioContext cuts the stream into
 * 512-sample frames (ScriptProcessor: no extra worklet file; the uplink's tap.worklet replaces
 * this). Throws when SIMD is missing, the model cannot load or the browser refuses a 16 kHz
 * context with a microphone source (Firefox); the caller then uses the RMS gate.
 */
async function createStreamSilero(stream: MediaStream, cb: VadCallbacks): Promise<VadHandle> {
  const { loadSilero, simdSupported } = await import('./uplink/silero');
  if (!simdSupported()) throw new Error('WebAssembly SIMD is not available');
  const engine = await loadSilero();
  const ctx = new AudioContext({ sampleRate: 16000 });
  try {
    const src = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(512, 1, 1);
    const vad = engine.detector();
    vad.onEdge = (e) => {
      if (e === 'onset') cb.onOnset();
      else if (e === 'quiet') cb.onEnd();
    };
    vad.onFail = () => cb.onEnd();
    const frame = new Int16Array(512);
    node.onaudioprocess = (ev) => {
      const f = ev.inputBuffer.getChannelData(0);
      for (let i = 0; i < 512; i++) frame[i] = Math.max(-32768, Math.min(32767, Math.round((f[i] ?? 0) * 32768)));
      vad.push(frame);
    };
    src.connect(node);
    node.connect(ctx.destination); // a ScriptProcessor only runs when connected; its output stays silent
    if (ctx.state === 'suspended') await ctx.resume().catch(() => {});
    return {
      kind: 'silero',
      voiced: () => vad.voicedWithin(150),
      setPlaying: (on) => vad.setPlaying(on),
      stop() {
        node.onaudioprocess = null;
        node.disconnect();
        src.disconnect();
        void ctx.close();
        vad.dispose();
      },
    };
  } catch (e) {
    void ctx.close();
    throw e;
  }
}
