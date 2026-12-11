// One player, one clock (MVP-ARCH decision 1). The main lesson track and the live-answer track
// share the clock; the board is redrawn from (main time, answer time) on every frame, so pause,
// seek, interrupt and replay never touch the renderers.
import type { Lesson, Material, Op, Page, Utt } from '@lt/contracts';
import { AudioEngine } from './audio';
import { BoardView } from './board';
import { AudioClock, ContextTime, PerfClock, type Clock } from './clock';
import type { FigOp } from './fig3d';
import { flashBasis } from './figs';
import { collectItems, estimateMeasurer, type Measurer } from './layout';
import { MaterialView, type MatOp } from './materialView';
import { appendEntry, buildMainTrack, emptyTrack, locate, opProgress, resumePoint, spokenChars, type Track, type TrackEntry } from './timeline';
import { resolveUrl } from './util';

export type PlayerState = 'idle' | 'playing' | 'paused' | 'answering' | 'ended';

export interface PlayerOptions {
  /** scroll container for the board column */
  board: HTMLElement;
  /** container for the material page; omit when the lesson has none */
  material?: HTMLElement | null;
  /** default: an AudioContext clock with audio; it follows the wall clock while the context is suspended, stalled or missing */
  clock?: Clock;
  /** default: canvas text metrics with the board font, falling back to an estimate */
  measurer?: Measurer;
}

export interface LoadOptions {
  /** URL of a material page image; default `baseUrl + page.img` */
  materialUrl?: (alias: string, material: Material, page: Page) => string;
}

export interface Position {
  stanza: string | null;
  utt: string | null;
  /** audible ms inside `utt` */
  ms: number;
  /** characters of the utterance already spoken */
  chars: number;
  say: string;
  state: PlayerState;
  /** ms on the main track, and its total */
  time: number;
  duration: number;
}

export interface PlayerEvents {
  state: PlayerState;
  /** the utterance being spoken changed (main or answer track) */
  utt: Position;
  /** every rendered frame */
  frame: Position;
  /** a live answer finished and the lesson resumed */
  answered: Position;
}

/** How long the board rests after an answer before the lesson resumes (§5). */
export const ANSWER_TAIL_MS = 600;

interface Answer {
  track: Track;
  /** no more utterances will arrive */
  ended: boolean;
  /** main-track time to resume at */
  resumeAt: number;
  /** base URL for audio of live utterances */
  baseUrl: string;
}

export class Player {
  lesson: Lesson | null = null;
  readonly clock: Clock;
  private readonly boardView: BoardView;
  private readonly matView: MaterialView | null;
  private readonly audio: AudioEngine | null = null;
  private readonly ctx: AudioContext | null = null;
  private baseUrl = '';
  private main: Track = emptyTrack();
  private mainOps: { op: Op; entry: TrackEntry }[] = [];
  private mainT = 0;
  private answer: Answer | null = null;
  private wantPlay = false;
  private raf = 0;
  private lastState: PlayerState = 'idle';
  private lastUtt: string | null = null;
  private fillerTurn = 0;
  private listeners: { [K in keyof PlayerEvents]?: Set<(e: PlayerEvents[K]) => void> } = {};

  constructor(opts: PlayerOptions) {
    if (opts.clock) this.clock = opts.clock;
    else {
      const Ctx = typeof AudioContext !== 'undefined' ? AudioContext : null;
      if (Ctx) {
        this.ctx = new Ctx({ latencyHint: 'interactive' });
        const time = new ContextTime(this.ctx);
        this.audio = new AudioEngine(this.ctx, time);
        this.clock = new AudioClock(time);
      } else this.clock = new PerfClock();
    }
    this.boardView = new BoardView(opts.board, { measurer: opts.measurer ?? estimateMeasurer, onChange: () => this.render() });
    this.matView = opts.material ? new MaterialView(opts.material) : null;
  }

  // ---------- loading ----------

  /** Lays the lesson out and shows its first frame. Audio is fetched in the background. */
  async load(lesson: Lesson, baseUrl: string, opts: LoadOptions = {}): Promise<void> {
    this.stopLoop();
    this.clock.stop();
    this.clock.set(0);
    this.audio?.stop();
    this.lesson = lesson;
    this.baseUrl = baseUrl;
    this.main = buildMainTrack(lesson);
    this.mainOps = this.main.entries.flatMap((entry) => entry.utt.ops.map((op) => ({ op, entry })));
    this.answer = null;
    this.mainT = 0;
    this.wantPlay = false;
    const urlOf = opts.materialUrl ?? ((_a: string, _m: Material, page: Page) => resolveUrl(page.img, baseUrl));
    // picture cards (v0.5 `pic`) crop a material page: same URLs as the material panel
    this.boardView.setPicUrl(urlOf);
    this.boardView.setLesson(lesson, collectItems(this.main.entries.map((e) => e.utt)));
    const [alias, mat] = Object.entries(lesson.materials)[0] ?? [];
    await this.matView?.setMaterial(mat ?? null, (page) => urlOf(alias!, mat!, page));
    if (this.audio) {
      for (const e of this.main.entries) if (e.utt.audio) void this.audio.preload(resolveUrl(e.utt.audio, baseUrl));
      for (const qa of lesson.qas) for (const u of qa.utts) if (u.audio) void this.audio.preload(resolveUrl(u.audio, baseUrl));
    }
    this.render();
  }

  // ---------- transport ----------

  get state(): PlayerState {
    if (!this.lesson) return 'idle';
    if (this.answer) return this.wantPlay ? 'answering' : 'paused';
    if (this.wantPlay) return 'playing';
    return this.main.dur > 0 && this.time >= this.main.dur ? 'ended' : 'paused';
  }
  /** ms on the main track */
  get time(): number {
    return this.answer ? this.mainT : this.clock.now();
  }
  get duration(): number {
    return this.main.dur;
  }
  get track(): Track {
    return this.main;
  }
  /** Utterance audio sources scheduled or sounding right now; 0 for silent lessons (diagnostics). */
  get audioActive(): number {
    return this.audio?.active ?? 0;
  }
  /** False when there is no working audio output: the context is missing, suspended or stalled. */
  get audioLive(): boolean {
    return this.audio?.live ?? false;
  }
  /** Size of the material page on screen, for the host's layout; null without a material. */
  get pageSize(): { w: number; h: number } | null {
    return this.matView?.pageSize ?? null;
  }

  play(): void {
    if (!this.lesson) return;
    void this.ctx?.resume();
    if (!this.answer && this.time >= this.main.dur) this.clock.set(0);
    this.wantPlay = true;
    if (!this.answer || this.answerHasWork()) this.clock.start();
    this.startLoop();
    this.render();
  }

  pause(): void {
    this.wantPlay = false;
    this.clock.stop();
    this.audio?.stop();
    this.stopLoop();
    this.render();
  }

  toggle(): void {
    if (this.wantPlay) this.pause();
    else this.play();
  }

  /** Jumps on the main track. Drops a live answer in progress. */
  seek(ms: number): void {
    this.answer = null;
    this.clock.set(Math.min(Math.max(0, ms), this.main.dur));
    this.audio?.stop();
    this.render();
  }

  seekUtt(uttId: string): boolean {
    const e = this.main.entries.find((x) => x.utt.id === uttId);
    if (e) this.seek(e.start);
    return !!e;
  }

  seekStanza(stanzaId: string): boolean {
    const e = this.main.entries.find((x) => x.stanza === stanzaId);
    if (e) this.seek(e.start);
    return !!e;
  }

  /** 1 = normal, 0.2 = dipped (page VAD heard a voice). */
  setVolume(v: number): void {
    this.audio?.setVolume(v);
  }

  // ---------- live answers ----------

  /**
   * Enters answer mode: the lesson freezes where it is and remembers the start of the interrupted
   * utterance. With `filler`, one of the lesson's `_filler` lines plays first.
   */
  beginAnswer(opts: { filler?: boolean; baseUrl?: string } = {}): void {
    if (!this.lesson) return;
    const resumeAt = this.answer ? this.answer.resumeAt : resumePoint(this.main, this.time);
    if (!this.answer) this.mainT = this.time;
    this.answer = { track: emptyTrack(), ended: false, resumeAt, baseUrl: opts.baseUrl ?? this.baseUrl };
    this.clock.stop();
    this.clock.set(0);
    this.audio?.stop();
    this.wantPlay = true;
    const fillers = this.lesson.qas.find((q) => q.id === '_filler')?.utts ?? [];
    if (opts.filler && fillers.length) this.appendUtt(fillers[this.fillerTurn++ % fillers.length]!);
    this.startLoop();
    this.render();
  }

  /** Queues one utterance of a live answer (`live.utt`). Starts an answer if none is active. */
  appendUtt(utt: Utt): void {
    if (!this.answer) this.beginAnswer();
    const a = this.answer;
    if (!a) return;
    appendEntry(a.track, utt, null, undefined, this.clock.now());
    if (utt.audio) void this.audio?.preload(resolveUrl(utt.audio, a.baseUrl));
    if (this.wantPlay) {
      void this.ctx?.resume();
      this.clock.start();
      this.startLoop();
    }
  }

  /**
   * No more utterances will come (`turn.end`). After the last one has played and a short rest, the
   * lesson resumes from the player's own resume point: the start of the utterance that was cut
   * off, or where it stopped when nothing was (between two utterances, or after the last one).
   * `resume.utt` can only move that point forward. One that starts earlier is ignored: the sender
   * knows the position from reports up to a second old, and following it would replay a sentence
   * that had already finished.
   */
  endAnswer(resume?: { utt: string } | null): void {
    const a = this.answer;
    if (!a) return;
    a.ended = true;
    const e = resume && this.main.entries.find((x) => x.utt.id === resume.utt);
    if (e && e.start > a.resumeAt) a.resumeAt = e.start;
    if (this.wantPlay) {
      this.clock.start();
      this.startLoop();
    }
  }

  /** Discards live utterances that have not started playing (the student interrupted the answer). */
  dropPending(): void {
    const a = this.answer;
    if (!a) return;
    const t = this.clock.now();
    a.track.entries = a.track.entries.filter((e) => e.start <= t);
    a.track.dur = a.track.entries.length ? a.track.entries[a.track.entries.length - 1]!.end : 0;
  }

  /** Drops the answer at once (the student interrupted it); stays paused at the resume point. */
  cancelAnswer(): void {
    const a = this.answer;
    if (!a) return;
    this.answer = null;
    this.wantPlay = false;
    this.clock.stop();
    this.clock.set(a.resumeAt);
    this.audio?.stop();
    this.stopLoop();
    this.render();
  }

  /** Plays a pre-authored answer branch of the lesson, then resumes. False when `qaId` does not exist. */
  playQa(qaId: string, opts: { filler?: boolean } = {}): boolean {
    const qa = this.lesson?.qas.find((q) => q.id === qaId);
    if (!qa || !qa.utts.length) return false;
    this.beginAnswer(opts);
    for (const u of qa.utts) this.appendUtt(u);
    this.endAnswer();
    return true;
  }

  private answerHasWork(): boolean {
    const a = this.answer;
    return !!a && (a.ended || this.clock.now() < a.track.dur);
  }

  // ---------- frame ----------

  position(): Position {
    const track = this.answer ? this.answer.track : this.main;
    const t = this.clock.now();
    const { entry, inside, ms } = locate(track, t);
    const cur = entry ?? (this.answer ? null : track.entries[0]) ?? null;
    return {
      stanza: (this.answer ? locate(this.main, this.mainT).entry?.stanza : cur?.stanza) ?? null,
      utt: cur?.utt.id ?? null,
      ms: entry ? ms : 0,
      chars: entry ? (inside ? spokenChars(entry.utt, ms) : entry.utt.say.length) : 0,
      say: cur?.utt.say ?? '',
      state: this.state,
      time: this.time,
      duration: this.main.dur,
    };
  }

  /** Advances the state machine to the clock's time and redraws. Safe to call at any time. */
  render(): void {
    if (!this.lesson) return;
    let finished = false;
    const a = this.answer;
    if (a) {
      const t = this.clock.now();
      if (a.ended && t >= a.track.dur + (a.track.entries.length ? ANSWER_TAIL_MS : 0)) {
        // answer over: clear what it drew and replay the interrupted utterance from its start
        this.answer = null;
        this.clock.set(a.resumeAt);
        this.audio?.stop();
        finished = true;
      } else if (!a.ended && t >= a.track.dur && this.clock.running) {
        this.clock.stop(); // wait for the next live.utt or turn.end
        this.clock.set(a.track.dur);
      }
    }
    // not `else`: an answer given after the last sentence returns to the end of the lesson
    if (!this.answer && this.wantPlay && this.clock.now() >= this.main.dur) {
      this.wantPlay = false;
      this.clock.stop();
      this.clock.set(this.main.dur);
    }

    const mainT = this.time;
    const figOps = new Map<string, (readonly [FigOp, number])[]>();
    const matOps: (readonly [MatOp, number])[] = [];
    const prog = new Map<string, number>();
    const collect = (op: Op, p: number): void => {
      if (p <= 0) return;
      if ('fig' in op) {
        let list = figOps.get(op.fig);
        if (!list) figOps.set(op.fig, (list = []));
        list.push([op, p]);
      } else if ('mat' in op) matOps.push([op, p]);
    };
    for (const { op, entry } of this.mainOps) {
      if (entry.start > mainT) break;
      const p = opProgress(entry, op, mainT);
      prog.set(op.id, p);
      collect(op, p);
    }
    const live: (readonly [Op, number])[] = [];
    if (this.answer) {
      const t = this.clock.now();
      for (const entry of this.answer.track.entries)
        for (const op of entry.utt.ops) {
          const p = opProgress(entry, op, t);
          live.push([op, p]);
          // an answer may point at something the lesson has not drawn yet: its flash shows it,
          // and places the figure, until the answer is over
          const basis = op.k === 'fig.pulse' ? flashBasis(this.lesson.figs[op.fig], op, p) : null;
          if (basis) collect(basis[0], basis[1]);
          collect(op, p);
        }
    }
    this.boardView.render((id) => prog.get(id) ?? 0, figOps, live);
    this.matView?.render(matOps);

    if (this.audio && this.clock instanceof AudioClock) {
      const an = this.answer;
      const base = an ? an.baseUrl : this.baseUrl;
      this.audio.sync((an ? an.track : this.main).entries, (e) => (e.utt.audio ? resolveUrl(e.utt.audio, base) : null), this.clock);
    }

    const pos = this.position();
    if (pos.state !== this.lastState) {
      this.lastState = pos.state;
      this.emit('state', pos.state);
    }
    if (pos.utt !== this.lastUtt) {
      this.lastUtt = pos.utt;
      this.emit('utt', pos);
    }
    this.emit('frame', pos);
    if (finished) this.emit('answered', pos);
    if (!this.wantPlay) this.stopLoop();
  }

  private startLoop(): void {
    if (this.raf || typeof requestAnimationFrame === 'undefined') return;
    const tick = (): void => {
      this.raf = requestAnimationFrame(tick);
      this.render();
    };
    this.raf = requestAnimationFrame(tick);
  }

  private stopLoop(): void {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  // ---------- events ----------

  on<K extends keyof PlayerEvents>(type: K, fn: (e: PlayerEvents[K]) => void): () => void {
    const set = ((this.listeners[type] as Set<(e: PlayerEvents[K]) => void> | undefined) ??= new Set()) as Set<(e: PlayerEvents[K]) => void>;
    (this.listeners as Record<string, unknown>)[type] = set;
    set.add(fn);
    return () => set.delete(fn);
  }

  private emit<K extends keyof PlayerEvents>(type: K, e: PlayerEvents[K]): void {
    (this.listeners[type] as Set<(e: PlayerEvents[K]) => void> | undefined)?.forEach((fn) => fn(e));
  }

  destroy(): void {
    this.stopLoop();
    this.clock.stop();
    this.audio?.stop();
    this.matView?.destroy();
    void this.ctx?.close();
    this.lesson = null;
  }
}
