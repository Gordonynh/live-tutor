// Silero VAD through @ricky0123/vad-web's MicVAD, on a stream we own. Loaded lazily by vad.ts so
// the model, worklet and wasm are only fetched when voice is on.
import { MicVAD } from '@ricky0123/vad-web';
import modelUrl from '@ricky0123/vad-web/dist/silero_vad_v5.onnx?url';
import workletUrl from '@ricky0123/vad-web/dist/vad.worklet.bundle.min.js?url';
import ortMjsUrl from 'onnxruntime-web/ort-wasm-simd-threaded.mjs?url';
import ortWasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.wasm?url';
import type { VadCallbacks, VadHandle } from './vad';

export async function createSileroVad(stream: MediaStream, cb: VadCallbacks, threshold = 0.6): Promise<VadHandle> {
  let lastVoiced = -Infinity;
  const vad = await MicVAD.new({
    model: 'v5',
    startOnLoad: false,
    // MicVAD builds asset URLs as baseAssetPath + file name. The bundler gives each asset its own
    // (hashed) URL, so the whole URL goes in front and the file name ends up in the fragment.
    baseAssetPath: `${modelUrl}#`,
    ortConfig: (ort) => {
      ort.env.logLevel = 'error';
      ort.env.wasm.wasmPaths = { mjs: ortMjsUrl, wasm: ortWasmUrl };
    },
    getStream: async () => stream,
    pauseStream: async () => {}, // the stream belongs to VoiceClient
    resumeStream: async () => stream,
    positiveSpeechThreshold: threshold,
    negativeSpeechThreshold: threshold - 0.2,
    redemptionMs: 500,
    minSpeechMs: 150,
    onFrameProcessed: (p) => {
      if (p.isSpeech >= threshold - 0.2) lastVoiced = performance.now();
    },
    onSpeechStart: () => cb.onOnset(),
    onVADMisfire: () => cb.onEnd(),
    onSpeechEnd: () => cb.onEnd(),
  });
  vad.options.baseAssetPath = `${workletUrl}#`; // same trick for the worklet, which start() loads
  await vad.start();
  if (vad.errored) throw new Error(vad.errored);
  return {
    kind: 'silero',
    voiced: () => performance.now() - lastVoiced <= 150,
    stop: () => void vad.destroy(),
  };
}
