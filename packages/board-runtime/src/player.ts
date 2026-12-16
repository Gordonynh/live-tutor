// One player, one clock (MVP-ARCH decision 1). The main lesson track and the live-answer track
// share the clock; the board is redrawn from (main time, answer time) on every frame, so pause,
// seek, interrupt and replay never touch the renderers.
//
// v0.8 (docs/V05-ARCH.md §5.7, §6.6): a sentence of a live answer may be streamed (`live.utt` with
// `stream`): its audio arrives as binary frames (`feedStream`), plays from the ring worklet
// (`StreamClip`), and while it plays the clock follows the frames the ring has played (`Clock.follow`), so
// the board waits through the pre-buffer and any underrun. `liveTimes` re-times the ops that have not
// started (one being written only gets longer), `liveSealed` gives the real length. The main track and
// whole-sentence answers are unchanged.
import type { AnswerBoard, AnswerFig, AnyFig, Lesson, LiveFig, Material, Op, Page, PlaneAdd, PollResult, SolidAdd, TimeSpan, Utt } from '@lt/contracts';
import { AudioEngine } from './audio';
import { BoardView, type AnswerFigView } from './board';
import { FrameCadence } from './cadence';
import { AudioClock, ContextTime, PerfClock, boardTime, type Clock } from './clock';
import { StreamClip, ringPort } from './streamClip';
import type { FigOp } from './fig3d';
import { figRenderer, flashBasis } from './figs';
import { mergeFig } from './figs/registry';
import { collectItems, estimateMeasurer, type Measurer } from './layout';
import { MaterialView, type MatOp } from './materialView';
import type { BoardTheme } from './theme';
import {
  appendEntry,
  buildMainTrack,
  emptyTrack,
  locate,
  mapTime,
  opProgress,
  pollAhead,
  pollStepUtts,
  resumePoint,
  spokenChars,
  UTT_GAP,
  type PollStep,
  type Track,
  type TrackEntry,
} from './timeline';
import { clamp, resolveUrl } from './util';

/** v0.6 `polling`: the question of a poll has been asked and the player waits for the student's answer. */
export type PlayerState = 'idle' | 'playing' | 'paused' | 'answering' | 'polling' | 'ended';

/** v0.6: the playback speeds a lesson can be prepared in (V05-ARCH §5.5); 1 is the lesson itself. */
export const SPEEDS = [1, 1.25, 1.5] as const;

/**
 * v0.6: what the player needs from `FrameCadence` (cadence.ts, WP6-J): the median frame period. With it
 * the board is drawn for the moment the frame reaches the screen, `clock.now() + (rafTs + period − now)`;
 * audio scheduling and the reported position never include this lead.
 */
export interface FrameCadencePort {
  /** called with every animation-frame timestamp */
  sample(rafTs: number): number;
  /** median frame period, ms */
  readonly period: number;
  /** forget the samples (the loop went idle) */
  restart(): void;
}

export interface PlayerOptions {
  /** v0.8 canvas: the board's viewport (the camera moves the canvas inside it) */
  board: HTMLElement;
  /**
   * container for the material page outside the board; omitted (v0.8 canvas): the material is the first card on the
   * board's canvas; null: no material at all
   */
  material?: HTMLElement | null;
  /** default: an AudioContext clock with audio; it follows the wall clock while the context is suspended, stalled or missing */
  clock?: Clock;
  /** default: canvas text metrics with the board font, falling back to an estimate */
  measurer?: Measurer;
  /** v0.6: frame period source for drawing the board ahead to the next screen refresh; default `FrameCadence`,
   *  `null` = no lead */
  cadence?: FrameCadencePort | null;
  /** performance.now (tests pass their own) */
  perfNow?: () => number;
  /**
   * v0.8: URL of the `ring.worklet.ts` module (the host bundles it: `…/ring.worklet.ts?worker&url`). With it
   * and an AudioContext, the player can play streamed answers (`canStream`); without it, a streamed
   * sentence plays silently on its estimated timing.
   */
  ringUrl?: string | null;
  /** v0.8: the stream player to use instead (tests: a `StreamClip` over an `OfflineRing`); null = none */
  stream?: StreamClip | null;
  /** v0.8: board colours (`themeOf(readThemeMode(), systemDark())` for the dark theme); default light */
  theme?: Partial<BoardTheme>;
  /**
   * Draw the vet marks (已核验 tick / 未核验) on the board; default true. False strips `vet` / `vet_why` from
   * every lesson and utterance the player is given: the checks still ran in preparation, the student just
   * does not see their bookkeeping.
   */
  vetMarks?: boolean;
}

/** A copy of `v` without the `vet` / `vet_why` keys at any depth (lesson ops, utterances, live answers). */
export function withoutVet<T>(v: T): T {
  if (Array.isArray(v)) return v.map(withoutVet) as T;
  if (v && typeof v === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(v as Record<string, unknown>)) if (k !== 'vet' && k !== 'vet_why') out[k] = withoutVet(x);
    return out as T;
  }
  return v;
}

/** v0.8: the playback the echo gate measures and dips (main-track audio and streamed answers together). */
export interface PlaybackPort {
  /** RMS level the speaker emitted at `perfMs` (performance.now base); null when unknown */
  level(perfMs: number): number | null;
  dip(level?: number): void;
  undip(): void;
}

/** v0.8: ops that take the one pen (§5.2): written one after another, 80 ms apart. */
export const PEN_KINDS: ReadonlySet<Op['k']> = new Set<Op['k']>(['text', 'math', 'tab', 'poll', 'fig.show', 'fig.mark', 'line.mark', 'swap']);
/** v0.8: the pen's flight between two blocks, ms (bake.py PEN_FLY_MS). */
export const PEN_FLY_MS = 80;

/** v0.8: when an op cued at character `at` starts: the first span reaching past `at`, else the end. */
export function cueTime(times: readonly TimeSpan[], at: number, total: number): number {
  for (const [, c1, t0] of times) if (c1 > at) return t0;
  return total;
}

/**
 * v0.8 (§5.7, PROTO §7.2): `utt` with the engine's character timing `times` (live.times) at `localMs` into
 * the sentence. An op that has not started (`t ≥ localMs`) moves to its cue on the new times, the writing
 * ops queued on one pen again (each after the previous one's end + 80 ms) and never before `localMs`; an op
 * being written keeps its start and only gets longer (to where the new timing would end it); a finished op
 * stays. Durations of ops that have not started are kept. Pure.
 */
export function retimeOps(utt: Utt, times: readonly TimeSpan[], localMs: number): Utt {
  const newTotal = Math.max(utt.dur, times.length ? times[times.length - 1]![3] : 0);
  const ops = utt.ops.slice();
  const cue = ops.map((op) => cueTime(times, op.at, newTotal));
  let free = -Infinity;
  const waiting: number[] = [];
  ops.forEach((op, i) => {
    if (op.t >= localMs) {
      waiting.push(i);
      return;
    }
    let dur = op.dur;
    if (op.t + op.dur > localMs) {
      // being written: to where the new timing would end it (its new cue + its duration), if later
      dur = Math.max(op.dur, cue[i]! + op.dur - op.t);
      if (dur !== op.dur) ops[i] = { ...op, dur };
    }
    if (PEN_KINDS.has(op.k)) free = Math.max(free, op.t + dur);
  });
  waiting.sort((a, b) => cue[a]! - cue[b]! || a - b);
  for (const i of waiting) {
    const op = ops[i]!;
    let t = Math.max(cue[i]!, localMs);
    if (PEN_KINDS.has(op.k)) {
      if (free > -Infinity) t = Math.max(t, free + PEN_FLY_MS);
      free = t + op.dur;
    }
    if (t !== op.t) ops[i] = { ...op, t };
  }
  return { ...utt, times: times.map((s) => [...s] as TimeSpan), ops };
}

export interface LoadOptions {
  /** URL of a material page image; default `baseUrl + page.img` */
  materialUrl?: (alias: string, material: Material, page: Page) => string;
  /** v0.6: more stanzas are still being prepared (stanza.ready); at the end of the track the player waits for `extend` */
  more?: boolean;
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
  /** v0.6: the poll whose answer the player is waiting for (also while paused in it); null otherwise */
  poll: string | null;
}

export interface PlayerEvents {
  state: PlayerState;
  /** the utterance being spoken changed (main or answer track) */
  utt: Position;
  /** every rendered frame */
  frame: Position;
  /** a live answer finished and the lesson resumed */
  answered: Position;
  /** v0.6: a wait for a poll's answer begins: after its question, its hint, the fixed sentence, an answer to a question asked meanwhile, or an unclear result with nothing to play. The page (re)starts the countdown */
  polling: Position;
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
  /** v0.6: the turn this answer belongs to (ruling.turn); 0 = a server that does not number turns */
  turn: number;
  /** v0.6: the answer was asked for while waiting on this poll; afterwards the player waits on it again */
  poll: string | null;
  /**
   * v1.1 (V11-ARCH §6.3): the figures the answer drew (`live.fig`), by name: a new one (`fig`) or what it added to a
   * lesson figure (`add`); a second `live.fig` of the same name replaces the first. Gone with the answer.
   */
  figs: Map<string, { fig: AnyFig } | { add: SolidAdd | PlaneAdd }>;
}

/** v1.1: the board shows no figure of an answer. */
const NO_ANSWER_FIGS: ReadonlyMap<string, AnswerFigView> = new Map();
/** v1.1: the fig ops an `AnswerBoard` keeps (V11-ARCH §7). */
const BOARD_OPS: ReadonlySet<Op['k']> = new Set<Op['k']>(['fig.show', 'fig.pulse', 'fig.mark', 'fig.meas']);

/** v0.8: one streamed sentence of the current answer. */
interface Streamed {
  stream: number;
  entry: TrackEntry;
  /** its audio has played to the end */
  drained: boolean;
  /** played without sound on its estimated timing (no live audio output when it was due) */
  silent: boolean;
}

export class Player {
  lesson: Lesson | null = null;
  readonly clock: Clock;
  private readonly boardView: BoardView;
  private readonly matView: MaterialView | null;
  /** v0.8 canvas: the material is drawn on the board (not in a container of the host's) */
  private readonly matOnBoard: boolean;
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
  /** v0.6: what each poll has played after its question; the main track is rebuilt from the lesson and these */
  private steps = new Map<string, PollStep[]>();
  /** v0.6: id of the poll being waited on */
  private polling: string | null = null;
  /** v0.6: emit `polling` at the next frame in the polling state */
  private repoll = false;
  /** v0.6: main-track time of the previous frame, to notice a poll being reached */
  private lastMainT = 0;
  /** v0.6: the highest turn seen; sentences of lower turns are dropped */
  private turn = 0;
  /** v0.6: more stanzas are coming (stanza.ready) */
  private preparing = false;
  private itemKey = '';
  private readonly cadence: FrameCadencePort | null;
  private readonly perfNow: () => number;
  /** v0.8: plays streamed answers (null: none) */
  private readonly clip: StreamClip | null = null;
  private streamOk = false;
  /** v0.8: resolves to true once streamed answers can be played (the ring worklet is loaded) */
  readonly streamReady: Promise<boolean>;
  /** v0.8: streamed sentences of the current answer, by utterance id and by track entry */
  private streamed = new Map<string, Streamed>();
  private streamedAt = new WeakMap<TrackEntry, Streamed>();
  /** v0.8: the streamed sentence the clock follows */
  private playing: Streamed | null = null;
  private listeners: { [K in keyof PlayerEvents]?: Set<(e: PlayerEvents[K]) => void> } = {};
  private readonly vetMarks: boolean;
  /** v1.1: the board's view of the current answer's figures, made again when `answer.figs` changes */
  private figViews: { of: Answer | null; ver: number; map: ReadonlyMap<string, AnswerFigView> } = { of: null, ver: -1, map: NO_ANSWER_FIGS };
  private figVer = 0;
  /** v1.1: the static board of the last answer that is over (ended, cancelled, replaced), with its turn */
  private lastBoard: { turn: number; board: AnswerBoard | null } | null = null;
  private plain<T>(v: T): T {
    return this.vetMarks ? v : withoutVet(v);
  }

  constructor(opts: PlayerOptions) {
    this.vetMarks = opts.vetMarks ?? true;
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
    this.boardView = new BoardView(opts.board, { measurer: opts.measurer ?? estimateMeasurer, onChange: () => this.render(), ...(opts.theme ? { theme: opts.theme } : {}) });
    // v0.8 canvas: without a container of its own the material page is a card on the board's canvas
    this.matOnBoard = opts.material === undefined;
    this.matView = opts.material === undefined ? new MaterialView(this.boardView.materialHost) : opts.material ? new MaterialView(opts.material) : null;
    this.cadence = opts.cadence === undefined ? new FrameCadence() : opts.cadence;
    this.perfNow = opts.perfNow ?? (() => performance.now());
    if (opts.stream !== undefined) {
      this.clip = opts.stream;
      this.streamOk = !!opts.stream;
      this.streamReady = Promise.resolve(this.streamOk);
    } else if (this.ctx && opts.ringUrl && typeof AudioWorkletNode !== 'undefined') {
      const ctx = this.ctx;
      const { port, ready } = ringPort(ctx, opts.ringUrl);
      this.clip = new StreamClip(port, { rate: ctx.sampleRate, ctxTime: () => ctx.currentTime });
      this.streamReady = ready.then((ok) => (this.streamOk = ok));
    } else this.streamReady = Promise.resolve(false);
  }

  // ---------- loading ----------

  /** Lays the lesson out and shows its first frame. Audio is fetched in the background. */
  async load(lesson: Lesson, baseUrl: string, opts: LoadOptions = {}): Promise<void> {
    lesson = this.plain(lesson);
    this.stopLoop();
    this.clock.stop();
    this.clock.set(0);
    this.audio?.stop();
    this.lesson = lesson;
    this.baseUrl = baseUrl;
    this.steps = new Map();
    this.polling = null;
    this.repoll = false;
    this.lastMainT = 0;
    this.turn = 0;
    this.preparing = !!opts.more;
    this.main = buildMainTrack(lesson);
    this.mainOps = this.main.entries.flatMap((entry) => entry.utt.ops.map((op) => ({ op, entry })));
    this.answer = null;
    this.lastBoard = null;
    this.forgetStreams();
    this.mainT = 0;
    this.wantPlay = false;
    const urlOf = opts.materialUrl ?? ((_a: string, _m: Material, page: Page) => resolveUrl(page.img, baseUrl));
    // picture cards (v0.5 `pic`) crop a material page: same URLs as the material panel
    this.boardView.setPicUrl(urlOf);
    // v0.8: generated pictures (`pic gen`, ready) live in the lesson package: `pics/gen.<n>.png` next to lesson.json
    this.boardView.setPicGenUrl((img) => resolveUrl(img, baseUrl));
    this.itemKey = '';
    const [alias, mat] = Object.entries(lesson.materials)[0] ?? [];
    const shown = this.matView?.setMaterial(mat ?? null, (page) => urlOf(alias!, mat!, page));
    // v0.8 canvas: the card's size comes from the page (known before the image arrives); the board does not wait for it
    if (this.matOnBoard) {
      const mv = this.matView;
      this.boardView.setMaterialPage(mv?.pageSize ?? null, mv ? (q) => mv.viewQuad(q) : undefined);
    }
    this.layout(lesson);
    if (!this.matOnBoard) await shown;
    this.preloadLesson(lesson);
    this.render();
  }

  /**
   * v0.6 边备边播: the same lesson with more stanzas (and their polls) prepared (`stanza.ready`). Stanzas
   * already on the track keep their times; the new ones go after them. A player waiting at the end of
   * the track goes on. `more = false` once the lesson is complete. False when `lesson` is another lesson.
   */
  extend(lesson: Lesson, opts: { more?: boolean } = {}): boolean {
    lesson = this.plain(lesson);
    if (!this.lesson || lesson.id !== this.lesson.id) return false;
    const held = this.wantPlay && !this.answer && !this.polling && !this.clock.running;
    this.preparing = !!opts.more;
    this.lesson = lesson;
    this.retrack();
    this.preloadLesson(lesson);
    if (held && this.clock.now() < this.main.dur) {
      void this.ctx?.resume();
      this.clock.start();
      this.startLoop();
    }
    this.render();
    return true;
  }

  /**
   * v0.6 倍速: switches to the package of another speed (`GET /api/lessons/{id}/speed/{x}`; same utterance
   * and op ids, other audio and times). The position keeps its sentence and its share of the sentence;
   * a live answer, a poll being waited on and what the polls have played stay. False for another lesson.
   */
  setSpeed(lesson: Lesson): boolean {
    lesson = this.plain(lesson);
    if (!this.lesson || lesson.id !== this.lesson.id) return false;
    this.lesson = lesson;
    this.audio?.stop();
    this.retrack();
    this.preloadLesson(lesson);
    this.render();
    return true;
  }

  /** v0.6: speed of the loaded package (1 for the lesson itself). */
  get speed(): number {
    return this.lesson?.speed ?? 1;
  }

  /** Rebuilds the main track from the lesson and the poll steps, carrying every main-track time over. */
  private retrack(): void {
    const lesson = this.lesson!;
    const old = this.main;
    const next = buildMainTrack(lesson, this.steps);
    const a = this.answer;
    if (a) {
      this.mainT = mapTime(old, next, this.mainT);
      a.resumeAt = mapTime(old, next, a.resumeAt);
    } else this.clock.set(mapTime(old, next, this.clock.now()));
    this.lastMainT = mapTime(old, next, this.lastMainT);
    this.main = next;
    this.mainOps = next.entries.flatMap((entry) => entry.utt.ops.map((op) => ({ op, entry })));
    if (this.polling) {
      const p = next.polls.find((x) => x.id === this.polling);
      if (!p || !p.open) this.polling = null;
      else if (!a) {
        this.clock.set(p.at);
        this.lastMainT = p.at;
      }
    }
    this.layout(lesson);
  }

  /** Lays the board out again when the blocks of the main track changed. */
  /** v0.8: switch the board colours (light / dark theme) and draw the lesson again in them, where it was. */
  setTheme(theme: Partial<BoardTheme>): void {
    this.boardView.setTheme(theme);
    if (!this.lesson) return;
    this.itemKey = '';
    this.layout(this.lesson);
    this.render();
  }

  private layout(lesson: Lesson): void {
    const items = collectItems(this.main.entries.map((e) => e.utt));
    const key = JSON.stringify(items.map((it) => it.id));
    const ops = this.mainOps.map((m) => m.op);
    if (key === this.itemKey) return this.boardView.setOpOrder(ops);
    this.itemKey = key;
    this.boardView.setLesson(lesson, items, ops);
  }

  private preloadLesson(lesson: Lesson): void {
    if (!this.audio) return;
    const load = (u: Utt): void => {
      if (u.audio) void this.audio!.preload(resolveUrl(u.audio, this.baseUrl));
    };
    for (const e of this.main.entries) load(e.utt);
    for (const qa of lesson.qas) qa.utts.forEach(load);
    for (const poll of lesson.polls ?? []) [...poll.ask, ...poll.hint].forEach(load);
  }

  // ---------- transport ----------

  get state(): PlayerState {
    if (!this.lesson) return 'idle';
    if (this.answer) return this.wantPlay ? 'answering' : 'paused';
    if (this.polling) return this.wantPlay ? 'polling' : 'paused';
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
  /** v0.7: the audio engine (exact echo reference `level()`, `dip()` / `undip()` for the uplink); null without audio. */
  get audioEngine(): AudioEngine | null {
    return this.audio;
  }
  /**
   * v0.8: streamed answers can be played (ring worklet loaded): the page then greets with `caps.tts = "stream"`.
   */
  get canStream(): boolean {
    return this.streamOk && !!this.clip;
  }
  /** v0.8: the stream player (diagnostics: `starves`, `dropped`, `bufferedMs`); null without one. */
  get streamClip(): StreamClip | null {
    return this.clip;
  }
  /**
   * v0.8: the echo gate's playback: the level is the main-track engine's exact envelope combined with the
   * ring's reported output level; `dip` / `undip` act on both. Null without audio.
   */
  get playback(): PlaybackPort | null {
    const audio = this.audio;
    if (!audio) return null;
    const clip = this.clip;
    return {
      level: (perfMs) => {
        const a = audio.level(perfMs);
        if (a === null || !clip) return a;
        const b = clip.levelAt(audio.speakerTime(perfMs));
        return b > 0 ? Math.sqrt(a * a + b * b) : a;
      },
      dip: (level) => {
        audio.dip(level);
        clip?.dip(level);
      },
      undip: () => {
        audio.undip();
        clip?.undip();
      },
    };
  }
  /** Utterance audio sources scheduled or sounding right now; 0 for silent lessons (diagnostics). */
  get audioActive(): number {
    return this.audio?.active ?? 0;
  }
  /** False when there is no working audio output: the context is missing, suspended or stalled. */
  get audioLive(): boolean {
    return this.audio?.live ?? false;
  }
  /** v0.8 canvas: the board view (its camera: `board.camera()`, `board.fitAll()`, `board.setTracking(true)`). */
  get board(): BoardView {
    return this.boardView;
  }

  /** Size of the material page on screen, for the host's layout; null without a material. */
  get pageSize(): { w: number; h: number } | null {
    return this.matView?.pageSize ?? null;
  }

  /**
   * Resume a suspended or interrupted AudioContext. Call it from a user gesture: Safari starts audio only
   * inside the gesture's own handler, so a lesson that autoplays after loading stays silent until then.
   */
  unlockAudio(): void {
    if (this.ctx && this.ctx.state !== 'running' && this.ctx.state !== 'closed') void this.ctx.resume().catch(() => {});
  }

  play(): void {
    if (!this.lesson) return;
    void this.ctx?.resume();
    if (!this.answer && !this.polling && !this.preparing && this.time >= this.main.dur) {
      this.clock.set(0);
      this.lastMainT = 0;
    }
    this.wantPlay = true;
    // waiting on a poll: the clock stays where the question ended
    if (this.answer ? this.answerHasWork() : !this.polling) this.clock.start();
    this.startLoop();
    this.render();
  }

  pause(): void {
    this.wantPlay = false;
    this.clock.stop();
    this.audio?.stop();
    // v0.8: a streamed sentence fades out; it plays on from what was heard when the answer goes on
    if (this.playing) {
      this.clip?.fadeOut();
      this.playing = null;
    }
    this.stopLoop();
    this.render();
  }

  toggle(): void {
    if (this.wantPlay) this.pause();
    else this.play();
  }

  /**
   * Jumps on the main track. Drops a live answer in progress and stops waiting on a poll; a poll still
   * open is asked again when playback reaches it (jumping past it skips it).
   */
  seek(ms: number): void {
    this.closeAnswer();
    this.forgetStreams();
    this.polling = null;
    const t = Math.min(Math.max(0, ms), this.main.dur);
    this.lastMainT = t;
    this.clock.set(t);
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

  /** 1 = normal, 0.2 = dipped (page VAD heard a voice). v0.8: streamed answers too. */
  setVolume(v: number): void {
    this.audio?.setVolume(v);
    this.clip?.setVolume(Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 1);
  }

  // ---------- live answers ----------

  /**
   * Enters answer mode: the lesson freezes where it is and remembers the start of the interrupted
   * utterance. With `filler`, one of the lesson's `_filler` lines plays first. v0.6: `turn` is the
   * `ruling.turn` of the question (a lower turn than one already seen is refused: false); asked while
   * waiting on a poll, the player waits on that poll again after the answer.
   */
  beginAnswer(opts: { filler?: boolean; baseUrl?: string; turn?: number | null } = {}): boolean {
    if (!this.lesson) return false;
    if (opts.turn != null) {
      if (opts.turn < this.turn) return false;
      this.turn = opts.turn;
    }
    const poll = this.answer ? this.answer.poll : this.polling;
    const gate = poll ? this.main.polls.find((p) => p.id === poll) : undefined;
    const resumeAt = this.answer ? this.answer.resumeAt : gate ? gate.at : resumePoint(this.main, this.time);
    if (!this.answer) this.mainT = this.time;
    this.polling = null;
    this.forgetStreams();
    this.closeAnswer();
    this.answer = { track: emptyTrack(), ended: false, resumeAt, baseUrl: opts.baseUrl ?? this.baseUrl, turn: this.turn, poll, figs: new Map() };
    this.clock.stop();
    this.clock.set(0);
    this.audio?.stop();
    this.wantPlay = true;
    const fillers = this.lesson.qas.find((q) => q.id === '_filler')?.utts ?? [];
    if (opts.filler && fillers.length) this.appendUtt(fillers[this.fillerTurn++ % fillers.length]!);
    this.startLoop();
    this.render();
    return true;
  }

  /**
   * Queues one utterance of a live answer (`live.utt`). v0.6: accepted only inside an answer begun with
   * `beginAnswer` and not yet ended, and only when `turn` is not lower than the highest turn seen; false
   * when dropped (a late sentence of an interrupted answer must not join the next one, GAP-B §3.17).
   *
   * v0.8: `stream` (`live.utt.stream`): the sentence's audio comes as binary frames of that stream
   * (`feedStream`); `utt.dur` / `times` / op times are the server's estimate until `liveTimes` /
   * `liveSealed`. Without a stream player it plays silently on that estimate. The same sentence sent again
   * without a stream before any of its audio arrived (the server fell back to a whole-sentence file)
   * replaces the streamed one.
   */
  appendUtt(utt: Utt, turn?: number | null, stream?: number | null): boolean {
    utt = this.plain(utt);
    const a = this.answer;
    if (!a || a.ended) return false;
    if (turn != null) {
      if (turn < this.turn || turn < a.turn) return false;
      this.turn = a.turn = turn;
    }
    const prev = this.streamed.get(utt.id);
    if (prev && !stream && !prev.drained && !this.clip?.heard(prev.stream)) {
      this.unstream(prev);
      prev.entry.utt = utt;
      this.setEnd(prev.entry, prev.entry.start + utt.dur);
    } else if (stream && stream > 0 && this.clip?.open(stream)) {
      // the player's own copy: liveTimes / liveSealed change it
      const own: Utt = { ...utt, times: utt.times.map((s) => [...s] as TimeSpan), ops: utt.ops.slice() };
      const entry = appendEntry(a.track, own, null, undefined, this.clock.now());
      const item: Streamed = { stream, entry, drained: false, silent: false };
      this.streamed.set(utt.id, item);
      this.streamedAt.set(entry, item);
    } else appendEntry(a.track, utt, null, undefined, this.clock.now());
    if (utt.audio) void this.audio?.preload(resolveUrl(utt.audio, a.baseUrl));
    if (this.wantPlay) {
      void this.ctx?.resume();
      this.clock.start();
      this.startLoop();
      // a streamed sentence due now arms the ring at once, not at the next frame (first sound ≤ 300 ms)
      this.streamStep();
    }
    return true;
  }

  /**
   * v0.8: one binary frame of `/ws/session` (a streamed sentence's audio). False when it is malformed or
   * belongs to no sentence of the current answer (audio of an interrupted answer still in flight: dropped).
   */
  feedStream(data: ArrayBuffer | ArrayBufferView): boolean {
    return this.answer ? (this.clip?.feedFrame(data) ?? false) : false;
  }

  /**
   * v0.8 `live.times`: the engine's character timing of a streamed sentence replaces the estimate; ops that
   * have not started (on the board's time) are re-timed, one being written only gets longer. False for a
   * sentence that is not a streamed one of the current answer.
   */
  liveTimes(uttId: string, times: TimeSpan[]): boolean {
    const it = this.streamed.get(uttId);
    if (!it || !this.answer || !Array.isArray(times)) return false;
    const e = it.entry;
    // what the board may already show: the clock, plus the learner's offset and a frame of lead
    const local = Math.max(this.clock.now(), boardTime(this.clock, 20)) - e.start;
    e.utt = retimeOps(e.utt, times, local);
    return true;
  }

  /**
   * v0.8 `live.sealed`: the streamed sentence has all its audio (`dur` ms). The ring plays out what is
   * left; the sentence ends where its audio ends. False for an unknown sentence.
   */
  liveSealed(uttId: string, dur: number): boolean {
    const it = this.streamed.get(uttId);
    if (!it || !this.answer) return false;
    if (Number.isFinite(dur) && dur >= 0) {
      it.entry.utt.dur = dur;
      // not playing yet (or silent): its slot on the track takes the real length now
      if (it !== this.playing && !it.drained && it.entry.start > this.clock.now()) this.setEnd(it.entry, it.entry.start + dur);
      else if (it.silent) this.setEnd(it.entry, it.entry.start + dur);
    }
    this.clip?.seal(it.stream);
    return true;
  }

  /**
   * No more utterances will come (`turn.end`). After the last one has played and a short rest, the
   * lesson resumes from the player's own resume point: the start of the utterance that was cut
   * off, or where it stopped when nothing was (between two utterances, or after the last one).
   * `resume.utt` can only move that point forward. One that starts earlier is ignored: the sender
   * knows the position from reports up to a second old, and following it would replay a sentence
   * that had already finished. v0.6: a `turn` lower than the answer's is ignored; an answer given while
   * waiting on a poll goes back to waiting on it, whatever `resume` says.
   */
  endAnswer(resume?: { utt: string } | null, turn?: number | null): void {
    const a = this.answer;
    if (!a || (turn != null && turn < a.turn)) return;
    a.ended = true;
    this.sealOpenStreams();
    const e = !a.poll && resume && this.main.entries.find((x) => x.utt.id === resume.utt);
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
    for (const e of a.track.entries) {
      const it = e.start > t ? this.streamedAt.get(e) : undefined;
      if (it) {
        this.unstream(it);
        this.streamed.delete(it.entry.utt.id);
      }
    }
    a.track.entries = a.track.entries.filter((e) => e.start <= t);
    a.track.dur = a.track.entries.length ? a.track.entries[a.track.entries.length - 1]!.end : 0;
  }

  /** Drops the answer at once (the student interrupted it); stays paused at the resume point. */
  cancelAnswer(): void {
    const a = this.answer;
    if (!a) return;
    this.closeAnswer();
    this.forgetStreams();
    this.wantPlay = false;
    this.clock.stop();
    this.clock.set(a.resumeAt);
    this.lastMainT = a.resumeAt;
    const gate = a.poll ? this.main.polls.find((p) => p.id === a.poll && p.open) : undefined;
    if (gate) {
      this.polling = gate.id;
      this.repoll = true;
      this.clock.set(gate.at);
      this.lastMainT = gate.at;
    }
    this.audio?.stop();
    this.stopLoop();
    this.render();
  }

  // ---------- figures of live answers (v1.1) ----------

  /**
   * v1.1 `live.fig` (V11-ARCH §6.2, §6.3): a figure of the live answer, before the sentence that draws it. Accepted only
   * inside an answer begun with `beginAnswer` and not yet ended, and only when `turn` is not lower than the highest turn
   * seen (as `appendUtt`); a second one of the same name replaces the first whole. `fig`: a new figure (not a lesson
   * figure's name, a kind this build draws), placed in the answer box at its first op; `add`: new points and segments
   * (items) for the lesson figure `name`, merged into the page's copy of it for as long as the answer lasts. Exactly one
   * of the two. False when dropped.
   */
  addLiveFig(msg: Pick<LiveFig, 'name'> & Partial<Omit<LiveFig, 'name'>>): boolean {
    const a = this.answer;
    if (!a || a.ended || !this.lesson || typeof msg?.name !== 'string' || !msg.name) return false;
    if (!msg.fig === !msg.add) return false;
    const own = this.lesson.figs[msg.name];
    if (msg.fig) {
      if (own || !figRenderer(msg.fig.kind)) return false;
    } else if (!own || own.kind !== msg.add!.kind || !mergeFig(own, msg.add!)) return false;
    if (msg.turn != null) {
      if (msg.turn < this.turn || msg.turn < a.turn) return false;
      this.turn = a.turn = msg.turn;
    }
    a.figs.set(msg.name, msg.fig ? { fig: msg.fig } : { add: msg.add! });
    this.figVer++;
    this.render();
    return true;
  }

  /**
   * v1.1 (§6.3): the figure `name` as the board draws it now: the lesson's (the page's copy) with what the current
   * answer added to it merged in, or a new figure of the answer (only while it lasts); undefined for neither.
   */
  figOf(name: string): AnyFig | undefined {
    const own = this.lesson?.figs[name];
    const e = this.answer?.figs.get(name);
    if (!e) return own;
    if ('fig' in e) return own ? own : e.fig;
    return own ? (mergeFig(own, e.add) ?? own) : undefined;
  }

  /** The board's view of the current answer's figures (one map per change of them). */
  private answerFigViews(): ReadonlyMap<string, AnswerFigView> {
    const a = this.answer;
    if (!a || !a.figs.size) return NO_ANSWER_FIGS;
    const c = this.figViews;
    if (c.of === a && c.ver === this.figVer) return c.map;
    const map = new Map<string, AnswerFigView>();
    for (const name of a.figs.keys()) {
      const fig = this.figOf(name);
      const own = this.lesson?.figs[name] ?? null;
      if (fig) map.set(name, { fig, base: own });
    }
    this.figViews = { of: a, ver: this.figVer, map };
    return map;
  }

  /** The static board of an answer (§7): each figure it drew, as drawn, with its fig ops in order; null for none. */
  private boardOf(a: Answer): AnswerBoard | null {
    if (!a.figs.size || !this.lesson) return null;
    const figs: Record<string, AnswerFig> = {};
    for (const [name, e] of a.figs) {
      const own = this.lesson.figs[name];
      const fig = 'fig' in e ? e.fig : own && mergeFig(own, e.add);
      if (!fig) continue;
      const ops = a.track.entries.flatMap((en) => en.utt.ops.filter((op): op is AnswerFig['ops'][number] => BOARD_OPS.has(op.k) && 'fig' in op && op.fig === name));
      figs[name] = { fig, base: 'fig' in e ? null : name, ops };
    }
    return Object.keys(figs).length ? { v: 1, figs } : null;
  }

  /**
   * v1.1 (§7): the static board of the answer of `turn` (default: the current answer, else the last one), for the chat
   * record: `{v: 1, figs: {name: {fig, base, ops}}}` — the new figure whole (`base` null) or the page's copy of the
   * lesson figure with the answer's additions (`base` = its name), and every `fig.show / pulse / mark / meas` of the
   * answer on it, in order. Null when that answer drew no figure. Kept after the answer is over (ended, cancelled, a
   * new question) until the next answer is over or another lesson is loaded.
   */
  answerBoard(turn?: number): AnswerBoard | null {
    const a = this.answer;
    if (a && (turn === undefined || turn === a.turn)) return this.boardOf(a);
    const last = this.lastBoard;
    return last && (turn === undefined || turn === last.turn) ? last.board : null;
  }

  /** The answer is over (ended, cancelled, replaced, a seek): keep its static board; what it drew goes with it. */
  private closeAnswer(): void {
    const a = this.answer;
    if (!a) return;
    this.lastBoard = { turn: a.turn, board: this.boardOf(a) };
    this.answer = null;
  }

  // ---------- polls (v0.6) ----------

  /**
   * Applies `poll.result` (V06-A §3.2): plays `utts` when the result has them, else the lesson's hint
   * (play = hint) or question (play = ask). After right / reveal (and a skipped poll) the lesson goes
   * on; after anything else the player waits on the poll again. `question` changes nothing (the answer
   * comes through beginAnswer / appendUtt / endAnswer). An unclear result with nothing to play only
   * restarts the wait. What is played becomes part of the main track, so it stays on the board and
   * seeking back and forth shows it as it was. False for an unknown poll or one that is over.
   */
  pollResult(r: Pick<PollResult, 'poll' | 'outcome' | 'play'> & { utts?: Utt[] | null }): boolean {
    r = this.plain(r);
    const poll = this.lesson?.polls?.find((p) => p.id === r.poll);
    const gate = this.main.polls.find((p) => p.id === r.poll);
    if (!poll || !gate || !gate.open) return false;
    if (r.outcome === 'question') return true;
    const done = r.play === 'right' || r.play === 'reveal' || r.outcome === 'skipped';
    const step: PollStep = { play: r.play, done, ...(r.utts?.length ? { utts: r.utts } : {}) };
    const utts = pollStepUtts(poll, step);
    if (!done && !utts.length) {
      if (this.polling === r.poll) this.repoll = true;
      this.render();
      return true;
    }
    this.steps.set(r.poll, [...(this.steps.get(r.poll) ?? []), step]);
    const waiting = this.polling === r.poll;
    if (waiting) this.polling = null;
    this.retrack();
    if (this.audio) for (const u of utts) if (u.audio) void this.audio.preload(resolveUrl(u.audio, this.baseUrl));
    if (waiting && this.wantPlay && !this.answer) {
      void this.ctx?.resume();
      this.clock.start();
      this.startLoop();
    }
    this.render();
    return true;
  }

  /** v0.6: what the polls have played after their questions so far (session state, by poll id). */
  pollSteps(poll: string): readonly PollStep[] {
    return this.steps.get(poll) ?? [];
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

  // ---------- streamed answers (v0.8) ----------

  /**
   * Drives the streamed sentence of the answer track (called every frame and when a sentence arrives):
   * while one plays, its slot lasts at least until now and ends where its audio ends once drained (the
   * clock then goes back to its own time base); when the clock reaches one that has not played to its
   * end, the ring is armed from that point in the sentence and the clock follows it.
   */
  private streamStep(): void {
    const a = this.answer;
    const clip = this.clip;
    if (!a || !clip || !this.streamed.size) return;
    const p = this.playing;
    if (p) {
      const e = p.entry;
      if (clip.drained(p.stream)) {
        p.drained = true;
        this.playing = null;
        this.clock.unfollow?.();
        this.setEnd(e, e.start + Math.max(0, clip.drainedMs(p.stream) ?? e.utt.dur));
      } else {
        const end = e.start + Math.max(e.utt.dur, this.clock.now() - e.start + 1);
        if (end !== e.end) this.setEnd(e, end);
      }
      return;
    }
    if (!this.clock.running) return;
    const t = this.clock.now();
    const { entry } = locate(a.track, t);
    const it = entry ? this.streamedAt.get(entry) : undefined;
    if (!entry || !it || it.drained || it.silent) return;
    if (this.audio && !this.audio.live) {
      // no sound can be made (suspended / stalled context): the sentence plays silently on its estimate
      it.silent = true;
      this.setEnd(entry, entry.start + entry.utt.dur);
      return;
    }
    const from = Math.max(0, t - entry.start);
    clip.play(it.stream, from);
    this.clock.follow?.(clip, entry.start + from);
    this.playing = it;
  }

  /**
   * FIX8 #1: the answer is over (`turn.end`), so no frame of it will come any more. A streamed sentence the
   * server cancelled (halt then resume, an echo false alarm, a dropped socket) never gets `live.sealed`
   * (V08-0 §7 item 6); without this its ring would wait for frames for ever and the answer would never end.
   * Each one still open is sealed at the length of the audio that did arrive.
   */
  private sealOpenStreams(): void {
    const clip = this.clip;
    if (!clip) return;
    for (const [id, it] of this.streamed) {
      if (!clip.has(it.stream) || clip.sealed(it.stream)) continue;
      this.liveSealed(id, Math.round(clip.receivedMs(it.stream)));
    }
  }

  /** Sets where an answer entry ends; the entries after it (not started) move to keep their gaps. */
  private setEnd(entry: TrackEntry, end: number): void {
    const tr = this.answer?.track;
    if (!tr) return;
    entry.end = end;
    const now = this.clock.now();
    for (let i = entry.index + 1; i < tr.entries.length; i++) {
      const e = tr.entries[i]!;
      if (e.start <= now) continue; // started: stays where it is
      const len = e.end - e.start;
      e.start = Math.max(tr.entries[i - 1]!.end + UTT_GAP, now);
      e.end = e.start + len;
    }
    tr.dur = tr.entries.length ? tr.entries[tr.entries.length - 1]!.end : 0;
  }

  /** Stops a streamed sentence's audio and forgets its stream (the entry stays). */
  private unstream(it: Streamed): void {
    if (this.playing === it) {
      this.clock.unfollow?.();
      this.playing = null;
    }
    this.clip?.drop(it.stream);
    this.streamedAt.delete(it.entry);
  }

  /** Fades out and forgets every streamed sentence (the answer is over, dropped or replaced). */
  private forgetStreams(): void {
    if (this.playing) this.clock.unfollow?.();
    this.playing = null;
    if (this.streamed.size) this.clip?.stop();
    this.streamed = new Map();
    this.streamedAt = new WeakMap();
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
      poll: this.polling,
    };
  }

  /** ms the board is drawn ahead of the clock: until the frame of `rafTs` reaches the screen (FrameCadence). */
  private leadMs(rafTs?: number): number {
    const c = this.cadence;
    if (rafTs === undefined || !c || !this.clock.running) return 0;
    return clamp(rafTs + c.period - this.perfNow(), 0, c.period);
  }

  /**
   * Advances the state machine to the clock's time and redraws. Safe to call at any time. `rafTs`: the
   * animation-frame timestamp, for the FrameCadence lead (absent = no lead).
   */
  render(rafTs?: number): void {
    if (!this.lesson) return;
    let finished = false;
    const a = this.answer;
    if (a) {
      this.streamStep();
      const t = this.clock.now();
      if (a.ended && t >= a.track.dur + (a.track.entries.length ? ANSWER_TAIL_MS : 0)) {
        // answer over: clear what it drew and replay the interrupted utterance from its start,
        // or wait on the poll again when the question came while waiting on one
        this.closeAnswer();
        this.forgetStreams();
        this.audio?.stop();
        finished = true;
        const gate = a.poll ? this.main.polls.find((p) => p.id === a.poll && p.open) : undefined;
        if (gate) {
          this.clock.stop();
          this.clock.set(gate.at);
          this.polling = gate.id;
          this.repoll = true;
          this.lastMainT = gate.at;
        } else {
          this.clock.set(a.resumeAt);
          this.lastMainT = a.resumeAt;
        }
      } else if (!a.ended && t >= a.track.dur && this.clock.running) {
        this.clock.stop(); // wait for the next live.utt or turn.end
        this.clock.set(a.track.dur);
      }
    }
    // v0.6: playback reached a poll's question end: stop and wait for the answer
    if (!this.answer && !this.polling && this.wantPlay) {
      const gate = pollAhead(this.main, this.lastMainT, this.clock.now());
      if (gate) {
        this.clock.stop();
        this.clock.set(gate.at);
        this.polling = gate.id;
        this.repoll = true;
      }
    }
    // not `else`: an answer given after the last sentence returns to the end of the lesson
    if (!this.answer && !this.polling && this.wantPlay && this.clock.now() >= this.main.dur) {
      if (this.preparing) {
        // v0.6: the rest is still being prepared: hold at the end until `extend`
        if (this.clock.running) {
          this.clock.stop();
          this.clock.set(this.main.dur);
        }
      } else {
        this.wantPlay = false;
        this.clock.stop();
        this.clock.set(this.main.dur);
      }
    }

    // v0.6 (§5.3): the board reads the clock plus the frame lead plus the learner's sync offset (`boardTime`);
    // `position()`, the state machine and audio keep `clock.now()`, so pos.ms / halt.ms never include them
    const lead = this.leadMs(rafTs);
    const shift = boardTime(this.clock, lead) - this.clock.now();
    const mainT = this.answer ? this.time : Math.min(Math.max(0, this.time + shift), this.main.dur);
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
      const t = boardTime(this.clock, lead);
      for (const entry of this.answer.track.entries)
        for (const op of entry.utt.ops) {
          const p = opProgress(entry, op, t);
          live.push([op, p]);
          // an answer may point at something the lesson has not drawn yet: its flash shows it,
          // and places the figure, until the answer is over
          const basis = op.k === 'fig.pulse' ? flashBasis(this.figOf(op.fig), op, p) : null;
          if (basis) collect(basis[0], basis[1]);
          collect(op, p);
        }
    }
    this.boardView.setAnswerFigs(this.answerFigViews());
    this.boardView.render((id) => prog.get(id) ?? 0, figOps, live, matOps);
    this.matView?.render(matOps);

    // v0.8: while a streamed sentence drives the clock there is no file audio to schedule
    if (this.audio && this.clock instanceof AudioClock && !this.clock.following) {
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
    if (this.repoll && pos.state === 'polling') {
      this.repoll = false;
      this.emit('polling', pos);
    }
    this.emit('frame', pos);
    if (finished) this.emit('answered', pos);
    if (!this.answer) this.lastMainT = this.time;
    if (!this.wantPlay) this.stopLoop();
  }

  private startLoop(): void {
    if (this.raf || typeof requestAnimationFrame === 'undefined') return;
    const tick = (ts: number): void => {
      this.raf = requestAnimationFrame(tick);
      this.cadence?.sample(ts);
      this.render(ts);
    };
    this.raf = requestAnimationFrame(tick);
  }

  private stopLoop(): void {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
    this.cadence?.restart();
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
    this.forgetStreams();
    this.matView?.destroy();
    this.boardView.dispose();
    void this.ctx?.close();
    this.lesson = null;
  }
}
