// Browser speech recognition (Web Speech API, Chrome's webkitSpeechRecognition), zh-CN, one
// question per start(). Interim results are the live caption; the final result is the question.

export interface AsrCallbacks {
  onInterim(text: string): void;
  onFinal(text: string): void;
  /** recognition is over: after the final result, on silence, or on an error */
  onEnd(error?: string): void;
}

export interface AsrHandle {
  start(): void;
  /** stop without a result; no callbacks follow */
  abort(): void;
}

interface RecResult {
  isFinal: boolean;
  [index: number]: { transcript: string };
}
interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((e: { results: ArrayLike<RecResult> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(track?: MediaStreamTrack): void;
  abort(): void;
}
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  const g = globalThis as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return g.SpeechRecognition ?? g.webkitSpeechRecognition ?? null;
}

export function speechSupported(): boolean {
  return recognitionCtor() !== null;
}

/** null when the browser has no speech recognition: only typed questions remain. */
export function createSpeech(cb: AsrCallbacks, opts: { lang?: string; track?: MediaStreamTrack | null } = {}): AsrHandle | null {
  const Ctor = recognitionCtor();
  if (!Ctor) return null;
  let rec: Recognition | null = null;

  return {
    start() {
      if (rec) return;
      const r = (rec = new Ctor());
      let error: string | undefined;
      r.lang = opts.lang ?? 'zh-CN';
      r.continuous = false;
      r.interimResults = true;
      r.maxAlternatives = 1;
      r.onresult = (e) => {
        if (rec !== r) return;
        const all = Array.from(e.results);
        const text = all.map((x) => x[0]?.transcript ?? '').join('');
        if (all.length && all.every((x) => x.isFinal)) cb.onFinal(text);
        else cb.onInterim(text);
      };
      r.onerror = (e) => (error = e.error);
      r.onend = () => {
        if (rec !== r) return;
        rec = null;
        cb.onEnd(error);
      };
      try {
        // Chrome ≥ 135 can recognise from our echo-cancelled track; older ones open the mic themselves.
        if (opts.track && opts.track.readyState === 'live') {
          try {
            r.start(opts.track);
          } catch {
            r.start();
          }
        } else r.start();
      } catch (e) {
        rec = null;
        cb.onEnd(String(e));
      }
    },
    abort() {
      const r = rec;
      rec = null;
      try {
        r?.abort();
      } catch {
        /* already stopped */
      }
    },
  };
}
