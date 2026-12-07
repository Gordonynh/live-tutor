// Voice activity on the microphone stream: Silero (bundled with @ricky0123/vad-web) when its
// assets load, otherwise the RMS gate (§9.3).
import { createRmsVad } from './rms';

export interface VadCallbacks {
  onOnset(): void;
  /** the voice stopped, or the onset was too short to count */
  onEnd(): void;
}

export interface VadHandle {
  kind: 'silero' | 'rms';
  /** is there voice right now (within the last ~150 ms)? */
  voiced(): boolean;
  stop(): void;
}

export interface VadOptions {
  /** false skips Silero and uses the RMS gate */
  silero?: boolean;
  /** Silero speech probability that starts a segment (default 0.6) */
  threshold?: number;
}

export async function createVad(stream: MediaStream, cb: VadCallbacks, opts: VadOptions = {}): Promise<VadHandle> {
  if (opts.silero !== false) {
    try {
      const { createSileroVad } = await import('./silero');
      return await createSileroVad(stream, cb, opts.threshold);
    } catch (e) {
      console.warn('[voice] Silero VAD unavailable, using the RMS gate:', e);
    }
  }
  return createRmsVad(stream, cb);
}
