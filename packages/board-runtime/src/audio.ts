// Utterance audio through one AudioContext, scheduled against the clock's emit time so that what
// is heard matches clock.now() (see AudioClock).
import type { AudioClock, ContextTime } from './clock';
import type { TrackEntry } from './timeline';

export class AudioEngine {
  private readonly gain: GainNode;
  private readonly buffers = new Map<string, Promise<AudioBuffer | null>>();
  private readonly ready = new Map<string, AudioBuffer>();
  private sources: AudioBufferSourceNode[] = [];
  /** `${epoch}:${utt id}` of what is scheduled */
  private scheduled = new Set<string>();
  private epoch = '';

  /** `time` is the clock's time base; it says whether the context is live and maps back to context time. */
  constructor(readonly ctx: AudioContext, private readonly time: ContextTime) {
    this.gain = ctx.createGain();
    this.gain.connect(ctx.destination);
  }

  /** The AudioContext is producing sound; false while it is suspended or stalled (the lesson then plays silently). */
  get live(): boolean {
    return this.time.live;
  }

  /** Number of utterance sources scheduled or sounding (for tests and diagnostics). */
  get active(): number {
    return this.sources.length;
  }

  /** Fetches and decodes `url` once; resolves to null when it cannot be loaded (playback stays silent). */
  preload(url: string): Promise<AudioBuffer | null> {
    let p = this.buffers.get(url);
    if (!p) {
      p = fetch(url)
        .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(`${r.status} ${url}`))))
        .then((data) => this.ctx.decodeAudioData(data))
        .then((buf) => (this.ready.set(url, buf), buf))
        .catch(() => null);
      this.buffers.set(url, p);
    }
    return p;
  }

  /** Call every frame while the clock runs: starts the current utterance's audio and pre-schedules the next. */
  sync(entries: TrackEntry[], urlOf: (e: TrackEntry) => string | null, clock: AudioClock): void {
    const live = this.time.live;
    const epoch = `${clock.epoch}/${this.time.generation}`;
    if (epoch !== this.epoch) {
      this.stop();
      this.epoch = epoch;
    }
    if (!clock.running || !live) return;
    const emit = clock.emitNow();
    for (const e of entries) {
      if (e.end <= emit) continue;
      if (e.start > emit + 400) break;
      const url = urlOf(e);
      const key = `${this.epoch}:${e.utt.id}`;
      if (!url || this.scheduled.has(key)) continue;
      const buf = this.ready.get(url);
      if (!buf) {
        void this.preload(url);
        continue;
      }
      const offset = (emit - e.start) / 1000;
      if (offset >= buf.duration) continue;
      const src = this.ctx.createBufferSource();
      src.buffer = buf;
      src.connect(this.gain);
      if (offset >= 0) src.start(0, offset);
      else src.start(this.time.toContext(clock.ctxTimeAt(e.start)));
      this.sources.push(src);
      this.scheduled.add(key);
      src.onended = () => {
        this.sources = this.sources.filter((s) => s !== src);
      };
    }
  }

  stop(): void {
    for (const s of this.sources) {
      s.onended = null;
      try {
        s.stop();
      } catch {
        /* not started yet */
      }
      s.disconnect();
    }
    this.sources = [];
    this.scheduled.clear();
  }

  /** 1 = full, 0.2 = dipped while the student may be speaking. */
  setVolume(v: number): void {
    const t = this.ctx.currentTime;
    this.gain.gain.cancelScheduledValues(t);
    this.gain.gain.setTargetAtTime(v, t, 0.03);
  }
}
