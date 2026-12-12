// One player, one clock (MVP-ARCH decision 1). The main lesson track and the live-answer track
// share the clock; the board is redrawn from (main time, answer time) on every frame, so pause,
// seek, interrupt and replay never touch the renderers.
import type { Lesson, Material, Op, Page, PollResult, Utt } from '@lt/contracts';
import { AudioEngine } from './audio';
import { BoardView } from './board';
import { FrameCadence } from './cadence';
import { AudioClock, ContextTime, PerfClock, boardTime, type Clock } from './clock';
import type { FigOp } from './fig3d';
import { flashBasis } from './figs';
import { collectItems, estimateMeasurer, type Measurer } from './layout';
import { MaterialView, type MatOp } from './materialView';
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
  /** scroll container for the board column */
  board: HTMLElement;
  /** container for the material page; omit when the lesson has none */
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
    this.cadence = opts.cadence === undefined ? new FrameCadence() : opts.cadence;
    this.perfNow = opts.perfNow ?? (() => performance.now());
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
    this.steps = new Map();
    this.polling = null;
    this.repoll = false;
    this.lastMainT = 0;
    this.turn = 0;
    this.preparing = !!opts.more;
    this.main = buildMainTrack(lesson);
    this.mainOps = this.main.entries.flatMap((entry) => entry.utt.ops.map((op) => ({ op, entry })));
    this.answer = null;
    this.mainT = 0;
    this.wantPlay = false;
    const urlOf = opts.materialUrl ?? ((_a: string, _m: Material, page: Page) => resolveUrl(page.img, baseUrl));
    // picture cards (v0.5 `pic`) crop a material page: same URLs as the material panel
    this.boardView.setPicUrl(urlOf);
    this.itemKey = '';
    this.layout(lesson);
    const [alias, mat] = Object.entries(lesson.materials)[0] ?? [];
    await this.matView?.setMaterial(mat ?? null, (page) => urlOf(alias!, mat!, page));
    this.preloadLesson(lesson);
    this.render();
  }

  /**
   * v0.6 边备边播: the same lesson with more stanzas (and their polls) prepared (`stanza.ready`). Stanzas
   * already on the track keep their times; the new ones go after them. A player waiting at the end of
   * the track goes on. `more = false` once the lesson is complete. False when `lesson` is another lesson.
   */
  extend(lesson: Lesson, opts: { more?: boolean } = {}): boolean {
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
  private layout(lesson: Lesson): void {
    const items = collectItems(this.main.entries.map((e) => e.utt));
    const key = JSON.stringify(items.map((it) => it.id));
    if (key === this.itemKey) return;
    this.itemKey = key;
    this.boardView.setLesson(lesson, items);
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
    this.answer = null;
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

  /** 1 = normal, 0.2 = dipped (page VAD heard a voice). */
  setVolume(v: number): void {
    this.audio?.setVolume(v);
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
    this.answer = { track: emptyTrack(), ended: false, resumeAt, baseUrl: opts.baseUrl ?? this.baseUrl, turn: this.turn, poll };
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
   */
  appendUtt(utt: Utt, turn?: number | null): boolean {
    const a = this.answer;
    if (!a || a.ended) return false;
    if (turn != null) {
      if (turn < this.turn || turn < a.turn) return false;
      this.turn = a.turn = turn;
    }
    appendEntry(a.track, utt, null, undefined, this.clock.now());
    if (utt.audio) void this.audio?.preload(resolveUrl(utt.audio, a.baseUrl));
    if (this.wantPlay) {
      void this.ctx?.resume();
      this.clock.start();
      this.startLoop();
    }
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
      const t = this.clock.now();
      if (a.ended && t >= a.track.dur + (a.track.entries.length ? ANSWER_TAIL_MS : 0)) {
        // answer over: clear what it drew and replay the interrupted utterance from its start,
        // or wait on the poll again when the question came while waiting on one
        this.answer = null;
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
    this.matView?.destroy();
    void this.ctx?.close();
    this.lesson = null;
  }
}
