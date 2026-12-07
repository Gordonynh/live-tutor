// Fallback voice detector when the Silero assets cannot be loaded: an energy gate with an
// adaptive noise floor. RmsGate is pure (feed it one level per frame); createRmsVad wires it to
// the microphone.
import type { VadCallbacks, VadHandle } from './vad';

export interface RmsOptions {
  /** a frame is voiced when its level is above floor × ratio … */
  ratio: number;
  /** … and above this absolute level (full scale = 1) */
  minRms: number;
  /** voiced this long → onset */
  onsetMs: number;
  /** unvoiced this long → end */
  hangMs: number;
}

export const RMS_DEFAULTS: RmsOptions = { ratio: 3.5, minRms: 0.02, onsetMs: 80, hangMs: 500 };

export class RmsGate {
  speaking = false;
  floor = 0.005;
  private opts: RmsOptions;
  private voicedSince: number | null = null;
  private lastVoiced = -Infinity;

  constructor(private cb: VadCallbacks, opts: Partial<RmsOptions> = {}) {
    this.opts = { ...RMS_DEFAULTS, ...opts };
  }

  /** one frame: its RMS level and its time in ms */
  push(rms: number, t: number): void {
    const { ratio, minRms, onsetMs, hangMs } = this.opts;
    const voiced = rms > Math.max(minRms, this.floor * ratio);
    // The floor follows quiet quickly and loudness slowly, so a steady sound (playback leaking
    // into the microphone) stops counting as voice after a second or two.
    this.floor += (rms - this.floor) * (rms < this.floor ? 0.2 : 0.002);
    if (voiced) {
      this.lastVoiced = t;
      this.voicedSince ??= t;
      if (!this.speaking && t - this.voicedSince >= onsetMs) {
        this.speaking = true;
        this.cb.onOnset();
      }
    } else {
      this.voicedSince = null;
      if (this.speaking && t - this.lastVoiced >= hangMs) {
        this.speaking = false;
        this.cb.onEnd();
      }
    }
  }

  /** was there voice in the last `withinMs`? */
  voiced(t: number, withinMs = 150): boolean {
    return t - this.lastVoiced <= withinMs;
  }
}

export function createRmsVad(stream: MediaStream, cb: VadCallbacks, opts: Partial<RmsOptions> = {}): VadHandle {
  const ctx = new AudioContext();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  const gate = new RmsGate(cb, opts);
  const timer = setInterval(() => {
    analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += v * v;
    gate.push(Math.sqrt(sum / buf.length), performance.now());
  }, 20);
  return {
    kind: 'rms',
    voiced: () => gate.voiced(performance.now()),
    stop() {
      clearInterval(timer);
      void ctx.close();
    },
  };
}
