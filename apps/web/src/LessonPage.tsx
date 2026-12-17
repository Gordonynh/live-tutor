import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import type { AnswerBoard, Lesson, LessonState, LessonStatus, Poll, PollResult, StanzaReady } from '@lt/contracts';
import { FakeClock, Player, applyPageTheme, boardText, canvasMeasurer, loadBoardFont, readThemeMode, slideTo, systemDark, themeOf, watchSystemTheme, writeThemeMode, type Clock, type PlayerState, type Position, type ThemeMode } from '@lt/board-runtime';
import { LessonFailed, SETTINGS_REASONS, STATUS_STEPS, failureText, loadLesson, materialImage, type LessonSource } from './lessonSource';
import { BackLink } from './nav';
import { debugOn } from './debug';
import { PrepLine, usePrep } from './lesson/prepInfo';
export { GENERAL_TIER_TEXT } from './lesson/prepInfo';
import { SchemeRail, hasScheme } from './lesson/SchemeRail';
import { VetLegend } from './lesson/VetLegend';
import { Menu } from './lesson/Menu';
import { SliderBars } from './lesson/SliderBar';
import { NoticeStack, dropNotice, pushNotice, type NoticeItem } from './lesson/NoticeStack';
import { PollCard, RAIL_CSS, RAIL_TEXT, cardWritten, pollOfUtt, railMark, type RailMark } from './lesson/PollCard';
import { POLL_PROMPT, PollTimer, freezeCountdown, remainingOf, startCountdown, thawCountdown, type Countdown } from './lesson/PollTimer';
import { canStart, readPrefs, readReadFirst, startStanza, writePref, writeReadFirst, type Prefs, type Speed } from './lesson/prefs';
import { openness, withOpened } from './lesson/opened';
import { Dock, DOCK_CSS } from './lesson/Dock';
import { MicCard, watchMicPermit, type PermitQuery } from './lesson/MicCard';
import { MIC_HINT_MS, UNHEARD_MS, dockModel, hasDockVoice, legacyMic, type DockVoice, type MicFrame, type MicPermit, type MicView } from './lesson/dockModel';
import { LocalVoice } from './localVoice';
import { qaCapture, type QaCapture } from './chat/qaCapture';
import { hasPollVoice, type PageEvent, type PollVoice } from './voice/machine';
import { readLearnerId } from './learner/api';
import { pushPrefs, scaledWait } from './learner/prefs';
import { PrimerCard, SelfRate, useLessonMastered } from './learner/Primer';
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from './voiceBridge';

type Load =
  | { phase: 'loading' }
  | { phase: 'preparing'; status: LessonStatus }
  | { phase: 'failed'; reason: string; message: string; detail?: string | undefined }
  | { phase: 'ready' };

interface Msg {
  who: 'me' | 'tutor' | 'sys';
  text: string;
}

interface Session {
  kind: 'local' | 'session';
  /** the microphone and speech recognition are available, so questions can be spoken */
  spoken: boolean;
  /** a voice interrupts the lesson by itself (`?vad=1`) */
  vad: boolean;
  tts: string;
  model: string;
}

declare global {
  interface Window {
    /** test and debugging hook: the page's player, its clock when `?clock=fake`, and the voice bridge */
    __lt?: { player: Player; clock: FakeClock | null; voice: VoiceBridge; ready: boolean; dock?: DockVoice | null };
  }
}

const RESUME_HINT: Record<string, string> = {
  echo: '听到的是讲解的回声，接着讲。',
  empty: '没有听清，接着讲。',
  noise: '没有听到问题，接着讲。',
  'no-question': '没有收到问题，接着讲。',
};

/** who answers changed (FailoverVoice): said in the chat, so a dead service is never silent */
const ROUTE_HINT = {
  unreachable: '连不上后台，先用这节课备好的回答；连上后自动切回来。',
  dropped: '和后台的连接断了，先用这节课备好的回答；连上后自动切回来。',
  restored: '又连上后台了。',
} as const;

// the faint dot after a caption whose sentence is open (Utt.vet): the text keeps its ellipsis, the dot stays visible
const CAPTION_FLEX = { display: 'flex', alignItems: 'center' } as const;
const CAPTION_TEXT = { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const;
const OPEN_DOT = { flex: 'none', width: 7, height: 7, marginLeft: 7, borderRadius: '50%', background: '#c4c9d3' } as const;

const fmtTime = (ms: number): string => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

const toPlayback = (p: Position, polling = false): PlaybackPos => ({
  stanza: p.stanza,
  utt: p.utt,
  ms: Math.round(p.ms),
  // v0.6: while the tutor waits for a poll answer the page reports `polling` (ms never includes syncMs)
  state: polling || (p.state as string) === 'polling' ? 'polling' : p.state === 'playing' || p.state === 'answering' ? p.state : 'paused',
});

const STATE_TEXT: Record<string, string> = { idle: '准备中', playing: '讲解中', paused: '已暂停', answering: '回答中', ended: '讲完了', polling: '等你回答' };

export function statusLabel(state: PlayerState, phase: VoicePhase, polling = false, thinking = false): string {
  if (phase === 'listening') return '在听…';
  if (phase === 'deciding' || thinking) return '想一想…';
  if (polling) return STATE_TEXT.polling!;
  return STATE_TEXT[state] ?? '';
}

// ---- v0.6 polls on the page (docs/V05-ARCH.md §3.4; docs/handoff/V06-A.md §3) ----

/** Said when the poll cannot be judged (no session: the page has neither the answer nor the reveal, §3.4 item 6). */
export const OFFLINE_POLL_LINE = '这道题我们连上以后再对答案';
/** Shown when the answer could not be read and the server sent no voiced sentence for it. */
export const UNCLEAR_LINE = '你能说一下算出来的数吗？';
/** Playback caught up with a lesson still being prepared (§3.5). */
export const CATCH_UP_LINE = '我们稍等一下，后面的内容还在准备。';

/** In-page memory for the card after the last sentence (§8: never stored, never sent). */
export interface Tally {
  /** questions the tutor took up (ruling commit) */
  asked: number;
  /** ... of them answered from a prepared branch */
  branches: number;
  /** polls finished, and right without / after a hint */
  polls: number;
  right: number;
  hinted: number;
}
export const EMPTY_TALLY: Tally = { asked: 0, branches: 0, polls: 0, right: 0, hinted: 0 };

export function tallyLines(t: Tally): string[] {
  const lines = [`你问了 ${t.asked} 次`];
  if (t.polls) lines.push(`检查题 ${t.polls} 道：答对 ${t.right + t.hinted} 道${t.hinted ? `（${t.hinted} 道是提示后答对）` : ''}`);
  return lines;
}

/** P / T / M shortcuts (§8; M = mute, v0.7): only outside inputs, without modifiers, and never while an IME is composing. */
export function shortcutOf(e: Pick<KeyboardEvent, 'key' | 'repeat' | 'metaKey' | 'ctrlKey' | 'altKey' | 'isComposing' | 'keyCode' | 'target'>): 'play' | 'type' | 'mic' | null {
  if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || e.isComposing || e.keyCode === 229 || isEditable(e.target)) return null;
  if (e.key === 'p' || e.key === 'P') return 'play';
  if (e.key === 't' || e.key === 'T') return 'type';
  if (e.key === 'm' || e.key === 'M') return 'mic';
  return null;
}

/** Lessons whose first-time microphone hint has been shown on this page (V05 §8 `micHint`: once per lesson). */
const hintedLessons = new Set<string>();

function isEditable(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el?.tagName && (/^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(el.tagName) || el.isContentEditable);
}

/** Enter that an IME uses to commit a composition must not send the line (isComposing and keyCode 229, §8). */
export const imeEnter = (e: Pick<KeyboardEvent, 'key' | 'isComposing' | 'keyCode'>): boolean => e.key === 'Enter' && (e.isComposing || e.keyCode === 229);

/** `ruling.turn` / `live.utt.turn` / `turn.end.turn` when the bridge passes them on (v0.6; absent = unnumbered). */
const turnOf = (e: object): number | null => {
  const t = (e as { turn?: unknown }).turn;
  return typeof t === 'number' ? t : null;
};

/** The board-vs-sound offset goes to the clock when it can take one (WP6-J `AudioClock.syncMs`). */
function applySync(clock: Clock, ms: number): void {
  const c = clock as Clock & { syncMs?: number; setSyncMs?: (ms: number) => void };
  if (typeof c.setSyncMs === 'function') c.setSyncMs(ms);
  else if ('syncMs' in c) c.syncMs = ms;
}

/** What the poll card shows. */
interface PollUi {
  poll: Poll;
  waiting: boolean;
  written: boolean;
  results: PollResult[];
  pending: string | null;
  remark: string | null;
  countdown: Countdown | null;
}

/** What the page's controls ask of the poll in progress (set up inside the lesson effect). */
interface PollControls {
  answer(text: string): void;
  pick(letter: string): void;
  typing(on: boolean): void;
  expire(): void;
}

/** Speeds that have a lesson package; the 1× one is the lesson itself. The lesson state names them
 *  (`LessonState.speeds`), so a lesson without packages costs no request (and no 404 in the console). */
async function probeSpeeds(id: string): Promise<Map<Speed, Lesson>> {
  const out = new Map<Speed, Lesson>();
  let listed: number[] = [];
  try {
    const r = await fetch(`/api/lessons/${encodeURIComponent(id)}`);
    if (r.ok && (r.headers.get('content-type') ?? '').includes('json')) listed = ((await r.json()) as LessonState).speeds ?? [];
  } catch {
    /* no state: no packages */
  }
  await Promise.all(
    ([1.25, 1.5] as const).filter((x) => listed.includes(x)).map(async (x) => {
      try {
        const r = await fetch(`/api/lessons/${encodeURIComponent(id)}/speed/${x}`);
        if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) return;
        const body = (await r.json()) as Lesson | { lesson?: Lesson };
        const lesson = 'stanzas' in body ? body : body.lesson;
        if (lesson?.stanzas) out.set(x, lesson);
      } catch {
        /* no such speed */
      }
    }),
  );
  return out;
}

/** The vet marks (✓ 已核验 / 未核验, the legend, the caption dot) are bookkeeping of preparation, not for the student:
 *  hidden unless the page is opened with `?vet=1` (for checking a lesson). */
export const SHOW_VET = typeof location !== 'undefined' && new URLSearchParams(location.search).get('vet') === '1';


/**
 * Lesson warnings said in the chat. Codes from the prep pipeline become a sentence: `fig_fallback`
 * (the template figure failed its repair rounds, so the lesson moved to the general tier), with the
 * reason category when one follows (`fig_fallback:<category>`); `vet_cut` (a step that failed vetting
 * was cut). Other warnings are already Chinese and are said as they are.
 */
export function warningText(w: string): string {
  const m = /^(fig_fallback|vet_cut|prep_tail|poll_dropped)(?:\s*[:：]\s*(\S.*))?$/.exec(w.trim());
  if (!m) return w;
  if (m[1] === 'vet_cut') return '有一步没能核对清楚，后面的计算先不讲。';
  // v0.6 streamed prep: the details name stanzas and rules, not for the student
  if (m[1] === 'prep_tail') return '这节课只备到这里：后面的步骤没能通过检查，先讲到这里。';
  if (m[1] === 'poll_dropped') return '有一道检查题没写好，这次先不问了。';
  // fig_fallback (with or without its category): how the template figure failed is prep detail
  return '这道题的图没画顺，这节课换成通用讲法。';
}

/**
 * The lesson inside the chat client (docs/handoff/CHAT.md): the board, the player controls, the stanza nav and the outline
 * stay in the lesson panel; the chat lines, the suggestion chips and the question box are drawn into the session's
 * thread and composer (portals), so the thread replaces the page's own chat column.
 */
export interface LessonEmbed {
  /** where the lesson's chat lines go (the end of the session thread) */
  thread: HTMLElement | null;
  /** where the chips and the question box go (the session composer) */
  composer: HTMLElement | null;
  /** the panel's close button */
  onClose: () => void;
  /** a question the tutor took up and its answer, to be kept in the thread (chat/qaCapture.ts decides which, in
   *  order): typed ones as they happen, a spoken one (`spoken`) once its answer is complete */
  onQa?: (kind: 'ask' | 'answer', text: string, spoken: boolean, board?: AnswerBoard) => void;
  /** start playing once loaded (the learner clicked 「开始听课」) */
  autoplay?: boolean;
  /** a question typed in the session composer before the lesson was open: asked once the voice layer is up */
  firstAsk?: string | null;
  /** v1.0: the chat session the lesson is opened from (`greet.chat`, docs/V10-ARCH.md §3.3) */
  chat?: string | null;
}

export function LessonPage({ id, embed }: { id: string; embed?: LessonEmbed }) {
  const embedRef = useRef(embed);
  embedRef.current = embed;
  /** the questions and answers the session thread keeps (typed and spoken; no audio) */
  const qaRef = useRef<QaCapture | null>(null);
  // v1.1 (docs/V11-ARCH.md §7): an answer that drew figures is kept with its static board (the player's snapshot)
  qaRef.current ??= qaCapture(
    (kind, text, spoken, board) => embedRef.current?.onQa?.(kind, text, spoken, board),
    (turn) => playerRef.current?.answerBoard(turn ?? undefined) ?? null,
  );
  /** chat client: 「先读一遍题目」 (`lt.pref.readFirst`, default off) */
  const [readFirst, setReadFirst] = useState(() => readReadFirst());
  const boardRef = useRef<HTMLDivElement>(null);
  const saidRef = useRef<HTMLSpanElement>(null);
  const restRef = useRef<HTMLSpanElement>(null);
  const fillRef = useRef<HTMLDivElement>(null);
  const timeRef = useRef<HTMLSpanElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const navRef = useRef<HTMLElement>(null);
  const playerRef = useRef<Player | null>(null);
  const voiceRef = useRef<VoiceBridge | null>(null);
  const pollRef = useRef<PollControls | null>(null);
  /** v0.6 speed packages: switches the lesson the player plays (set up inside the lesson effect) */
  const speedRef = useRef<((s: Speed) => Promise<boolean>) | null>(null);
  /** v0.6: applies the learner's volume again (on top of the voice layer's dip) */
  const volRef = useRef<(() => void) | null>(null);
  /** v1.0: the speed actually playing (a speed package adopted), reported in `pos.rate` */
  const rateRef = useRef<number>(1);

  const [load, setLoad] = useState<Load>({ phase: 'loading' });
  const [lesson, setLesson] = useState<Lesson | null>(null);
  /** v0.8: the learner's colour theme (`lt.pref.theme`): follow the system / light / dark */
  const [themeMode, setThemeMode] = useState<ThemeMode>(() => readThemeMode());
  const [state, setState] = useState<PlayerState>('idle');
  const [stanza, setStanza] = useState<string | null>(null);
  /** the main-track stanza last played: the scheme rail keeps it while an answer plays */
  const [railStanza, setRailStanza] = useState<string | null>(null);
  /** the sentence being spoken has `Utt.vet = open` (general tier): a faint dot after the caption */
  const [capOpen, setCapOpen] = useState(false);
  const [phase, setPhase] = useState<VoicePhase>('off');
  const [session, setSession] = useState<Session | null>(null);
  const [heard, setHeard] = useState('');
  /** paused for a question, but speech recognition has given up: ask for typing */
  const [typeIt, setTypeIt] = useState(false);
  const [log, setLog] = useState<Msg[]>([]);
  const [draft, setDraft] = useState('');
  const [failedMaterial, setFailedMaterial] = useState<{ url: string; text: string } | null>(null);
  // ---- v0.6
  const [prefs, setPrefs] = useState<Prefs>(() => readPrefs());
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const [speeds, setSpeeds] = useState<Speed[]>([1]);
  const [notices, setNotices] = useState<NoticeItem[]>([]);
  const [thinking, setThinking] = useState(false);
  const [pollUi, setPollUi] = useState<PollUi | null>(null);
  const [railMarks, setRailMarks] = useState<Record<string, RailMark>>({});
  const [tally, setTally] = useState<Tally>(EMPTY_TALLY);
  // ---- v0.7 dock (WP7-E): the microphone as the voice layer reports it (DockVoice), or as derived from a
  // v0.6 voice layer's caps / mic_unavailable (legacyMic)
  const dockRef = useRef<DockVoice | null>(null);
  const [dockMic, setDockMic] = useState<MicView | null>(null);
  const [frames, setFrames] = useState<((fn: MicFrame) => () => void) | null>(null);
  const [micWanted, setMicWanted] = useState(false);
  const [legacyCaps, setLegacyCaps] = useState<{ asr: boolean; vad: boolean } | null>(null);
  const [micError, setMicError] = useState<string | null>(null);
  const [permit, setPermit] = useState<MicPermit | null>(null);
  const [hintDue, setHintDue] = useState(false);
  const [unheard, setUnheard] = useState(false);
  const [cardClosed, setCardClosed] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    let dead = false;
    const cleanup: (() => void)[] = [];
    const say = (who: Msg['who'], text: string): void => setLog((l) => [...l.slice(-40), { who, text }]);
    let noticeId = 0;
    const notice = (code: string, text: string): void => setNotices((l) => pushNotice(l, { id: ++noticeId, code, text, at: Date.now() }));

    // v0.6 §3.5: a lesson still being prepared streams its stanzas (`stanza.ready`); the first one is enough to start
    let firstStanza: (r: StanzaReady) => void = () => {};
    const early = new Promise<StanzaReady>((r) => (firstStanza = r));
    let onStanza: ((r: StanzaReady) => void) | null = null;
    let streaming = false; // playing a lesson that is still being prepared
    const readFirstAtOpen = readReadFirst();
    if (!id.startsWith('golden-') && typeof EventSource !== 'undefined') {
      const es = new EventSource(`/api/lessons/${encodeURIComponent(id)}/events`);
      es.addEventListener('stanza.ready', (e) => {
        try {
          const r = JSON.parse((e as MessageEvent<string>).data) as StanzaReady;
          if (!r?.lesson?.stanzas) return;
          // 「先读一遍题目」 off: a streamed lesson starts once the stanza after the reading stanza b0 is ready
          if (canStart(r.lesson.stanzas, readFirstAtOpen)) firstStanza(r);
          onStanza?.(r);
        } catch {
          /* not a StanzaReady */
        }
      });
      // the prep side's notices (`prep_tail` when streaming stopped part way), fixed texts from the server
      es.addEventListener('notice', (e) => {
        try {
          const n = JSON.parse((e as MessageEvent<string>).data) as { code?: unknown; text?: unknown };
          if (typeof n.code === 'string' && typeof n.text === 'string') notice(n.code, n.text);
        } catch {
          /* not a Notice */
        }
      });
      es.onmessage = (e: MessageEvent<string>) => {
        try {
          const s = JSON.parse(e.data) as LessonState;
          if (s.status === 'ready' || s.status === 'failed') es.close();
        } catch {
          /* not a LessonState */
        }
      };
      es.onerror = () => es.close();
      cleanup.push(() => es.close());
    }

    void (async () => {
      try {
        const hostedSrc = (l: Lesson): LessonSource => ({
          lesson: l,
          baseUrl: `/api/lessons/${encodeURIComponent(id)}/`,
          materialUrl: (_alias, material, pg) => `/api/materials/${encodeURIComponent(material.id)}/${pg.img}`,
          hosted: true,
        });
        const full = loadLesson(id, (status) => !dead && !streaming && setLoad({ phase: 'preparing', status }), () => !dead);
        full.catch(() => {}); // handled below or, once streaming, ignored (the stanzas already played stay)
        const first = await Promise.race([full.then((src) => ({ src, early: false })), early.then((r) => ({ src: hostedSrc(r.lesson), early: true }))]);
        const src = first.src;
        streaming = first.early;
        await loadBoardFont(boardText(src.lesson));
        if (dead) return;

        const clock = params.get('clock') === 'fake' ? new FakeClock() : null;
        // v0.8: the ring worklet that plays streamed live answers (`?stream=0`: whole-sentence audio only)
        let ringUrl: string | null = null;
        if (params.get('stream') !== '0' && !clock) {
          try {
            ringUrl = (await import('../../../packages/board-runtime/src/ring.worklet.ts?worker&url')).default;
          } catch (e) {
            console.warn('[lesson] ring worklet unavailable', e);
          }
          if (dead) return;
        }
        const theme = themeOf(readThemeMode(), systemDark());
        // v0.8 canvas: no material container: the problem is the first card on the board's canvas
        const player = new Player({ board: boardRef.current!, clock: clock ?? undefined, measurer: canvasMeasurer(), ringUrl, theme, vetMarks: SHOW_VET });
        playerRef.current = player;
        cleanup.push(() => player.destroy());
        applySync(player.clock, prefsRef.current.syncMs);
        /** volume the voice layer asked for (dip), times the learner's own volume */
        let dipLevel = 1;
        const setVol = (v: number): void => {
          dipLevel = v;
          player.setVolume(v * prefsRef.current.volume);
        };
        setVol(1);
        volRef.current = () => setVol(dipLevel);
        cleanup.push(() => (volRef.current = null));

        // ---------------- v0.6 polls (docs/V05-ARCH.md §3.4; the player waits at each poll and says `polling`)
        interface Asking {
          poll: Poll;
          countdown: Countdown | null;
          timer: ReturnType<typeof setTimeout> | null;
          /** the answer box is not empty */
          typing: boolean;
          /** the student is speaking (the voice layer listens) */
          speaking: boolean;
          /** a reply or timeout is on its way: no second one until poll.result */
          deciding: boolean;
          /** the card has been written out */
          written: boolean;
          pending: string | null;
        }
        let asking: Asking | null = null;
        /** results by poll, kept while the page is open (the card shows its ticks again when replayed) */
        const resultsBy = new Map<string, PollResult[]>();
        const finished = new Set<string>();
        let routeKind: Session['kind'] = 'local';
        /** FIX6 #4: the voice session's id (its closed polls open the page copy again) and that copy */
        let sessionId: string | null = null;
        let opened: Lesson | null = null;
        const reopened = { fetch: async (): Promise<void> => {} };
        const pollVoice = (): PollVoice | null => (routeKind === 'session' && hasPollVoice(voiceRef.current) ? voiceRef.current : null);
        const report = (p: Position = player.position()): void => voiceRef.current?.setPosition(toPlayback(p));
        const pollById = (pid: string | null | undefined): Poll | null => (pid ? (player.lesson?.polls?.find((x) => x.id === pid) ?? null) : null);

        /** the player waits on this poll (also while paused in it) */
        const waitingOn = (a: Asking): boolean => player.position().poll === a.poll.id;
        const show = (): void => {
          const a = asking;
          if (!a) return setPollUi(null);
          const waiting = waitingOn(a) && !a.deciding;
          setPollUi({ poll: a.poll, waiting, written: a.written, results: [...(resultsBy.get(a.poll.id) ?? [])], pending: a.pending, remark: finished.has(a.poll.id) && !pollVoice() ? OFFLINE_POLL_LINE : null, countdown: waiting ? a.countdown : null });
        };
        const clearTimer = (): void => {
          if (asking?.timer) clearTimeout(asking.timer);
          if (asking) asking.timer = null;
        };
        /** the countdown runs only while the player waits, nothing is typed or said, and no reply is out */
        const pace = (): void => {
          const a = asking;
          if (!a?.countdown) return;
          const run = player.state === 'polling' && !a.typing && !a.speaking && !a.deciding;
          a.countdown = run ? thawCountdown(a.countdown, Date.now()) : freezeCountdown(a.countdown, Date.now());
          clearTimer();
          if (run) a.timer = setTimeout(() => pollRef.current?.expire(), Math.max(0, remainingOf(a.countdown, Date.now())));
        };
        const enter = (poll: Poll): Asking => {
          if (asking?.poll.id === poll.id) return asking;
          clearTimer();
          asking = { poll, countdown: null, timer: null, typing: false, speaking: false, deciding: false, written: false, pending: null };
          return asking;
        };
        /**
         * FIX6 #5 / #11: a (new) session opens a poll only once it has seen the player reach it. After the session is
         * (re)greeted while the player waits on a poll (a reconnect, the greet again once a streamed lesson is ready),
         * tell it where the lesson is: the end of the poll's stanza, then the wait, then open the poll again.
         */
        const reopen = (): void => {
          const a = asking;
          const v = pollVoice();
          if (!a || !v || finished.has(a.poll.id) || !waitingOn(a)) return;
          const st = player.lesson?.stanzas.find((x) => x.id === a.poll.after);
          const last = st?.utts[st.utts.length - 1];
          if (st && last) voiceRef.current?.setPosition({ stanza: st.id, utt: last.id, ms: last.dur, state: 'paused' });
          report();
          a.deciding = false;
          v.pollOpen(a.poll.id);
          pace();
          show();
        };
        const leave = (): void => {
          if (!asking) return;
          clearTimer();
          if (!finished.has(asking.poll.id)) pollVoice()?.pollClose();
          asking = null;
          setPollUi(null);
        };
        /** this poll is over: colour its stanza, count it */
        const settle = (poll: Poll, mark: RailMark): void => {
          if (finished.has(poll.id)) return;
          finished.add(poll.id);
          setRailMarks((m) => ({ ...m, [poll.after]: mark }));
          setTally((t) => ({ ...t, polls: t.polls + 1, right: t.right + (mark === 'right' ? 1 : 0), hinted: t.hinted + (mark === 'hinted' ? 1 : 0) }));
        };
        /** no session to judge (offline, §3.4 item 6): the fixed sentence, the lesson goes on, `skipped` */
        const offline = (a: Asking): void => {
          clearTimer();
          const r: PollResult = { t: 'poll.result', poll: a.poll.id, outcome: 'skipped', play: 'none', tries: 0 };
          resultsBy.set(a.poll.id, [...(resultsBy.get(a.poll.id) ?? []), r]);
          settle(a.poll, 'skipped');
          say('sys', OFFLINE_POLL_LINE);
          a.countdown = null;
          player.pollResult(r);
          // the student paused to answer (space, then typing): the lesson goes on now
          if (voiceRef.current?.phase === 'listening') voiceRef.current.resume();
          else if (player.state === 'paused') player.play();
          show();
        };
        const onPollResult = (r: PollResult): void => {
          const poll = pollById(r.poll);
          if (!poll) return;
          resultsBy.set(poll.id, [...(resultsBy.get(poll.id) ?? []), r]);
          const a = asking?.poll.id === poll.id ? asking : enter(poll);
          clearTimer();
          a.deciding = r.outcome === 'question'; // the answer turn follows; the player waits on the poll again after it
          a.pending = null;
          a.countdown = null;
          const mark = railMark(r);
          if (mark) settle(poll, mark);
          if (r.outcome === 'unclear' && !r.utts?.length) say('sys', UNCLEAR_LINE);
          player.pollResult(r);
          // FIX6 #4: the poll is over: what was trimmed for it (figure labels, options) comes back
          if (r.play === 'right' || r.play === 'reveal' || r.outcome === 'skipped') void reopened.fetch();
          show();
        };
        /** the player waits for the answer (after the question, a hint, a fixed sentence or an answer turn) */
        const onPolling = (p: Position): void => {
          const poll = pollById(p.poll);
          if (!poll) return;
          const a = enter(poll);
          a.written = true;
          a.deciding = false;
          a.pending = null;
          // v1.0 §5.3: the learner's factor on the wait (prefs.poll_wait_scale), capped at 90 s
          a.countdown = startCountdown(scaledWait(poll.wait_ms), Date.now());
          pollVoice()?.pollOpen(poll.id);
          pace();
          report(p);
          show();
        };

        pollRef.current = {
          answer: (text) => {
            const a = asking;
            if (!a || a.deciding || !waitingOn(a)) return;
            say('me', text);
            const v = pollVoice();
            if (!v) return offline(a);
            a.deciding = true;
            pace();
            v.reply({ text, via: 'typed' });
            show();
          },
          pick: (letter) => {
            const a = asking;
            if (!a || a.deciding || !waitingOn(a)) return;
            const v = pollVoice();
            if (!v) return offline(a);
            a.deciding = true;
            a.pending = letter;
            pace();
            v.reply({ pick: letter, via: 'tap' });
            show();
          },
          typing: (on) => {
            const a = asking;
            if (!a || a.typing === on) return;
            a.typing = on;
            pace();
            show();
          },
          expire: () => {
            const a = asking;
            if (!a || a.deciding || a.typing || player.state !== 'polling') return;
            const v = pollVoice();
            if (!v) return offline(a);
            a.deciding = true;
            pace();
            v.pollExpired();
            show();
          },
        };
        cleanup.push(() => {
          clearTimer();
          pollRef.current = null;
        });

        let lastChars = -1;
        let lastUtt: string | null = null;
        /** v0.7 micHint: the first sentence heard on this page; the hint is due once the tutor is past it */
        let firstUtt: string | null = null;
        const hintNow = (): void => {
          if (hintedLessons.has(id)) return;
          hintedLessons.add(id);
          setHintDue(true);
          const timer = setTimeout(() => !dead && setHintDue(false), MIC_HINT_MS);
          cleanup.push(() => clearTimeout(timer));
        };
        // sentences whose numbers or claims could not all be vetted (Utt.vet, general tier); live answers are added as they come
        const openUtts = new Set<string>();
        cleanup.push(
          player.on('state', (s) => {
            setState(s);
            if (firstUtt && (s === 'polling' || s === 'ended')) hintNow();
            pace();
            if (asking) show();
            if (s === 'ended' && streaming) say('sys', CATCH_UP_LINE);
            report();
          }),
          player.on('polling', onPolling),
          player.on('utt', (p) => {
            setStanza(p.stanza);
            if (p.state === 'playing' && p.utt) {
              if (!firstUtt) firstUtt = p.utt;
              else if (p.utt !== firstUtt) hintNow();
            }
            if (p.stanza) setRailStanza(p.stanza);
            setCapOpen(!!p.utt && openUtts.has(p.utt));
            // the card is up from the poll's first sentence until the lesson has moved past the poll
            const poll = pollById(pollOfUtt(p.utt) ?? p.poll);
            if (poll) {
              enter(poll);
              show();
            } else if (asking && p.state !== 'answering' && !p.poll) leave();
            report(p);
          }),
          player.on('frame', (p) => {
            // per-frame updates go straight to the DOM; React only hears about state changes
            if (p.chars !== lastChars || p.utt !== lastUtt) {
              [lastChars, lastUtt] = [p.chars, p.utt];
              if (saidRef.current) saidRef.current.textContent = p.say.slice(0, p.chars);
              if (restRef.current) restRef.current.textContent = p.say.slice(p.chars);
            }
            if (fillRef.current) fillRef.current.style.width = `${p.duration ? (p.time / p.duration) * 100 : 0}%`;
            if (timeRef.current) timeRef.current.textContent = `${fmtTime(p.time)} / ${fmtTime(p.duration)}`;
            const a = asking;
            if (a && !a.written && cardWritten(a.poll, p.utt, p.ms)) {
              a.written = true;
              show();
            }
          }),
        );
        const tick = setInterval(() => report(), 1000);
        cleanup.push(() => clearInterval(tick));

        const markOpen = (l: Lesson): void => {
          for (const u of [...l.stanzas, ...l.qas].flatMap((x) => x.utts)) if (SHOW_VET && u.vet === 'open') openUtts.add(u.id);
        };
        markOpen(src.lesson);
        await player.load(src.lesson, src.baseUrl, { materialUrl: src.materialUrl, more: streaming });
        if (dead) return;
        setLesson(src.lesson);
        const pos = player.position();
        if (pos.stanza) setRailStanza(pos.stanza);
        setCapOpen(!!pos.utt && openUtts.has(pos.utt));
        src.lesson.warnings.forEach((w) => say('sys', warningText(w)));
        // start after the reading stanza unless the learner wants the problem read first (chat panel and direct links,
        // finished or streamed; the lesson data is unchanged and the stanza nav still jumps back to it)
        {
          const first = startStanza(src.lesson.stanzas, readFirstAtOpen);
          if (first) player.seekStanza(first);
        }

        // ---- v0.6 §3.5 边备边播: more stanzas (and their polls) arrive while the first ones play
        const warned = new Set(src.lesson.warnings);
        const adopt = (next: Lesson): void => {
          markOpen(next);
          setLesson(next);
          for (const w of next.warnings) if (!warned.has(w)) (warned.add(w), say('sys', warningText(w)));
        };
        if (streaming) {
          onStanza = (r) => {
            const next = withOpened(r.lesson, opened);
            if (player.extend(next, { more: true })) adopt(next);
            if (finished.size) void reopened.fetch(); // labels of the new stanzas' figures for the polls already over
          };
          void full.then(
            (done) => {
              streaming = false;
              const next = withOpened(done.lesson, opened);
              if (player.extend(next, { more: false })) adopt(next);
              if (finished.size) void reopened.fetch();
              void offerSpeeds(done.lesson);
              // the session only knows a lesson once it is ready: until then the lesson's own branches answered
              // (FailoverVoice went local on lesson_not_found); greet the session again now
              const v = voiceRef.current as (VoiceBridge & { route?: 'session' | 'local' | null }) | null;
              if (v && 'route' in v && v.route !== 'session' && v.phase !== 'answering' && v.phase !== 'listening')
                void v.start(id).catch((err) => console.warn('[voice] restart failed', err));
            },
            () => {
              // preparation stopped: what has been played stays (the server says prep_tail as a notice)
              streaming = false;
              const l = player.lesson;
              if (l) player.extend(l, { more: false });
            },
          );
        }

        // ---- v0.6 §5.5 speed packages (hosted lessons only; a speed without a package is not offered)
        const base: Partial<Record<Speed, Lesson>> = { 1: src.lesson };
        const offerSpeeds = async (l: Lesson, tries = 4): Promise<void> => {
          if (!src.hosted) return;
          base[1] = l;
          const found = await probeSpeeds(id);
          if (dead) return;
          for (const [x, pkg] of found) base[x] = withOpened(pkg, opened);
          setSpeeds([1, ...([1.25, 1.5] as const).filter((x) => found.has(x))]);
          const want = prefsRef.current.speed;
          if (want !== 1 && base[want] && player.setSpeed(base[want]!)) {
            rateRef.current = want;
            adopt(base[want]!);
          }
          // the packages are voiced after the lesson is ready: look again a little later while some are missing
          if (found.size < 2 && tries > 1) {
            const timer = setTimeout(() => void offerSpeeds(base[1] ?? l, tries - 1), 15_000);
            cleanup.push(() => clearTimeout(timer));
          }
        };
        speedRef.current = async (x) => {
          const pkg = base[x];
          if (!pkg) return false;
          if (pkg === player.lesson) return true;
          const ok = player.setSpeed(pkg);
          if (ok) {
            rateRef.current = x;
            adopt(pkg);
          }
          return ok;
        };
        cleanup.push(() => (speedRef.current = null));
        if (!streaming) void offerSpeeds(src.lesson);
        reopened.fetch = async () => {
          const sid = sessionId;
          if (!sid || !src.hosted) return;
          try {
            const r = await fetch(`/api/lessons/${encodeURIComponent(id)}?session=${encodeURIComponent(sid)}`);
            if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) return;
            const state = (await r.json()) as LessonState;
            if (dead || !state.lesson) return;
            // a new session (after a reconnect) has closed nothing: its copy is trimmed more, never take it back
            if (opened && openness(state.lesson) < openness(opened)) return;
            opened = state.lesson;
          } catch {
            return; // the labels stay trimmed; the lesson plays on
          }
          const cur = player.lesson;
          if (!cur) return;
          const sp = (cur.speed ?? 1) as Speed;
          const wasBase = base[sp] === cur;
          for (const x of [1, 1.25, 1.5] as const) if (base[x]) base[x] = withOpened(base[x]!, opened);
          const next = wasBase ? base[sp]! : withOpened(cur, opened);
          if (next !== cur && player.extend(next, { more: streaming })) adopt(next);
        };

        // ---- voice: the page only maps bridge events onto the player ----
        // A hosted lesson asks the session service and falls back to the lesson's own branches
        // while that cannot be reached (FailoverVoice); fixtures only have the branches.
        let spoken = false;
        let vadOn = false;
        /** chat client: what the thread keeps of each question and answer */
        const qa = qaRef.current!;
        const onVoice = (e: PageEvent): void => {
          switch (e.type) {
            case 'phase':
              setPhase(e.phase);
              if (e.phase !== 'listening') setTypeIt(false);
              // paused for a question with nothing to listen with: type it. (Only then: after a chip
              // or a typed question the focus stays off the input, so the space bar still interrupts.)
              else if (!spoken) inputRef.current?.focus();
              if (e.phase !== 'listening' && e.phase !== 'dipped') setHeard('');
              // the student is giving a spoken answer: the countdown must not run out meanwhile
              if (asking) {
                asking.speaking = e.phase === 'listening' || e.phase === 'deciding';
                pace();
                show();
              }
              break;
            case 'ready': {
              const kind = e.session === 'local' ? 'local' : 'session';
              routeKind = kind;
              sessionId = kind === 'session' ? e.session : null;
              if (kind === 'local') spoken = vadOn = false;
              setSession({ kind, spoken, vad: vadOn, tts: e.tts, model: e.model });
              report();
              if (kind === 'session') reopen();
              break;
            }
            case 'caps': // the microphone settles after `ready`; it may also be lost later
              spoken = e.asr;
              vadOn = e.vad;
              setLegacyCaps({ asr: e.asr, vad: e.vad });
              setSession((s) => (s?.kind === 'session' ? { ...s, spoken, vad: vadOn } : s));
              break;
            case 'route':
              say('sys', ROUTE_HINT[e.reason]);
              break;
            case 'error':
              if (e.code === 'mic_unavailable') setMicError(e.message || 'mic_unavailable');
              if (e.code !== 'mic_unavailable' && e.code !== 'vad_unavailable') say('sys', e.message);
              break;
            case 'dip':
              setVol(e.volume);
              break;
            case 'pause':
              player.pause();
              break;
            case 'listen':
              setTypeIt(true);
              inputRef.current?.focus();
              break;
            case 'drop':
              player.dropPending();
              break;
            case 'resume':
              qa.resume(); // a typed question that was not taken up is not kept
              setVol(1);
              // after the last sentence there is nothing to go on with (play() would start over); a poll keeps waiting
              if (player.state !== 'ended') player.play();
              if (e.reason && RESUME_HINT[e.reason]) say('sys', RESUME_HINT[e.reason]!);
              break;
            case 'caption':
              setHeard(e.text);
              break;
            case 'commit':
              qa.commit(e.text, e.qa, turnOf(e));
              say('me', e.text);
              setTally((t) => ({ ...t, asked: t.asked + 1, branches: t.branches + (e.qa ? 1 : 0) }));
              setVol(1);
              // asked while a poll waits, the player waits on that poll again after the answer
              player.beginAnswer({ filler: true, turn: turnOf(e) });
              break;
            case 'live':
              if (SHOW_VET && e.utt.vet === 'open') openUtts.add(e.utt.id);
              say('tutor', e.utt.say);
              qa.utt(e.utt.say);
              // a late sentence of an older turn is dropped by the player (§5.4)
              player.appendUtt(e.utt, turnOf(e), e.stream ?? null);
              break;
            // v0.8 (§5.7): a streamed sentence's character timing and real length
            case 'live.times':
              player.liveTimes(e.utt, e.times);
              break;
            case 'live.sealed':
              player.liveSealed(e.utt, e.dur);
              break;
            // v1.1 (§6.3): a figure the answer draws, before the sentence that uses it (the player drops stale ones)
            case 'live.fig':
              player.addLiveFig(e.fig);
              break;
            case 'turn.end':
              qa.turnEnd();
              player.endAnswer(e.resume, turnOf(e));
              break;
            // ---- v0.6 (a bridge that speaks it; see voice/machine.ts PageEvent)
            case 'poll.result':
              onPollResult(e.result);
              break;
            case 'poll.wait':
              // a reply got no result: wait for an answer again, with a fresh countdown
              if (asking && asking.poll.id === e.poll && asking.deciding) onPolling({ ...player.position(), poll: e.poll });
              break;
            case 'notice':
              notice(e.code, e.text);
              break;
            case 'tutor.state':
              setThinking(e.state === 'thinking');
              break;
          }
        };
        const makeLocal = (): VoiceBridge => new LocalVoice(() => player.lesson);
        let voice: VoiceBridge;
        let client: unknown = null;
        if ((params.get('voice') ?? (src.hosted ? 'session' : 'local')) === 'session') {
          const { FailoverVoice, VoiceClient } = await import('./voice');
          // `vad=1`: a voice interrupts by itself. Opt-in until echo cancellation has been measured
          // on loudspeakers (docs/AEC-RESULT.md); the button, the space bar and typing always work.
          const wanted = params.get('mic') !== '0';
          // v0.7: the always-on uplink (`?uplink=0` keeps the v0.6 capture); the player's audio engine is the
          // echo gate's exact reference and takes its dip
          // v0.8: streamed answers play from the player's ring (the echo gate hears both through `player.playback`)
          client = new VoiceClient({
            mic: wanted,
            vad: params.get('vad') === '1',
            uplink: params.get('uplink') !== '0',
            playback: () => player.playback,
            stream: ringUrl ? { ready: player.streamReady, feed: (frame) => void player.feedStream(frame) } : null,
            // v1.0 (docs/V10-ARCH.md §8.2): whose lesson it is, from which chat session, at what speed
            learner: readLearnerId(),
            chat: embedRef.current?.chat ?? null,
            rate: () => rateRef.current,
            // v1.1 (docs/V11-ARCH.md §6.3): this board draws live figures (`player.addLiveFig`): greet claims `caps.draw`
            draw: true,
          });
          voice = new FailoverVoice(client as InstanceType<typeof VoiceClient>, makeLocal);
          setMicWanted(wanted);
        } else voice = makeLocal();
        if (dead) return;
        voiceRef.current = voice;
        // v0.7 dock: the microphone belongs to the session client whichever side answers (FailoverVoice)
        const dv = hasDockVoice(voice) ? voice : hasDockVoice(client) ? client : null;
        dockRef.current = dv;
        if (dv) {
          setDockMic({ ...dv.mic });
          cleanup.push(
            dv.onMic((m) => !dead && setDockMic({ ...m })),
            () => (dockRef.current = null),
          );
          setFrames(() => (fn: MicFrame) => dv.onFrame(fn));
        }
        const off = voice.on(onVoice as (e: VoiceEvent) => void);
        cleanup.push(() => {
          off();
          voice.stop();
        });
        window.__lt = { player, clock, voice, ready: false, dock: dv };
        // not awaited: the socket and the microphone prompt take their time, and the lesson is usable
        // meanwhile (a question asked before the bridge is up is kept and asked then)
        void voice.start(src.lesson.id).catch((err) => console.warn('[voice] start failed', err));
        if (dead) return;
        setLoad({ phase: 'ready' });
        window.__lt.ready = true;
        if (params.get('autoplay') === '1' || streaming || embedRef.current?.autoplay) player.play();
      } catch (e) {
        if (dead) return;
        const failure = e instanceof LessonFailed ? e : new LessonFailed('load_error', String(e));
        if (failure.reason === 'cancelled') return;
        console.warn('[lesson] failed to load', failure.reason, failure.message);
        setLoad({ phase: 'failed', reason: failure.reason, message: failure.message, detail: failure.detail });
        const mid = params.get('material');
        if (mid) void materialImage(mid).then((m) => !dead && setFailedMaterial(m));
      }
    })();

    return () => {
      dead = true;
      cleanup.forEach((fn) => fn());
      playerRef.current = null;
      voiceRef.current = null;
      delete window.__lt;
    };
  }, [id]);

  useEffect(() => {
    const el = logRef.current;
    if (!el) return;
    // in the chat client the thread scrolls (the log is part of it)
    if (embedRef.current) el.lastElementChild?.scrollIntoView?.({ block: 'nearest' });
    else el.scrollTo({ top: el.scrollHeight });
  }, [log, embed?.thread]);

  // v0.8: "follow the system" follows a change of the system's colour scheme while the page is open
  useEffect(() => {
    if (themeMode !== 'auto') return;
    return watchSystemTheme(() => {
      applyPageTheme('auto');
      playerRef.current?.setTheme(themeOf('auto', systemDark()));
    });
  }, [themeMode]);

  // on a narrow window the stanza buttons scroll sideways: keep the current one in view
  useEffect(() => {
    const nav = navRef.current;
    const on = nav?.querySelector<HTMLElement>('.stanza.on');
    if (!nav || !on) return;
    const [left, right] = [on.offsetLeft - nav.offsetLeft, on.offsetLeft - nav.offsetLeft + on.offsetWidth];
    if (left < nav.scrollLeft) nav.scrollLeft = Math.max(0, left - 8);
    else if (right > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = right - nav.clientWidth + 8;
  }, [stanza, lesson]);

  // v0.6: a non-empty answer box freezes the poll countdown (page-local, nothing goes up)
  const polling = !!pollUi?.waiting;
  useEffect(() => {
    pollRef.current?.typing(draft.trim() !== '');
  }, [draft, polling]);

  // v0.6: a finished poll colours its stanza in the scheme rail (the rail's items carry data-stanza)
  useEffect(() => {
    for (const li of document.querySelectorAll<HTMLElement>('[data-testid="scheme-rail"] li[data-stanza]')) {
      const m = railMarks[li.dataset.stanza ?? ''];
      if (m) {
        li.dataset.poll = m;
        li.querySelector<HTMLElement>('.title')?.setAttribute('data-poll-text', RAIL_TEXT[m]);
      } else delete li.dataset.poll;
    }
  });

  const ready = load.phase === 'ready';
  const listening = phase === 'listening';
  const playing = state === 'playing' || state === 'answering';
  const track = playerRef.current?.track;

  // ---- v0.7 dock (docs/V05-ARCH.md §8): one view model for the mic button, bars, interrupt and hints
  const route = session?.kind ?? null;
  const micView: MicView = dockMic ?? legacyMic({ route, wanted: micWanted, caps: legacyCaps, micError, permit, phase });
  const view = dockModel({
    ready,
    route,
    phase,
    mic: micView,
    playing,
    polling,
    spoken: !!session?.spoken,
    hasText: draft.trim() !== '',
    hintDue,
    unheard,
    cardClosed,
  });
  const viewRef = useRef(view);
  viewRef.current = view;
  const micRef = useRef(micView);
  micRef.current = micView;

  // a v0.6 voice layer does not report the permission: read it (and follow its changes) while a session wants the mic
  const legacyWatch = !dockMic && micWanted && route === 'session';
  useEffect(() => {
    if (!legacyWatch) return;
    return watchMicPermit({
      permissions: typeof navigator !== 'undefined' && navigator.permissions ? (navigator.permissions as unknown as PermitQuery) : null,
      focusTarget: window,
      onPermit: setPermit,
    });
  }, [legacyWatch]);

  // the echo gate held a voice back and nothing confirmed it: 「没听清，按空格打断」 for 6 s (V05 §6.4 item 9)
  const unheardCount = micView.unheard ?? 0;
  const unheardSeen = useRef(unheardCount);
  useEffect(() => {
    if (unheardCount <= unheardSeen.current) return void (unheardSeen.current = unheardCount);
    unheardSeen.current = unheardCount;
    setUnheard(true);
    const timer = setTimeout(() => setUnheard(false), UNHEARD_MS);
    return () => clearTimeout(timer);
  }, [unheardCount]);

  /** the microphone again: the voice layer's retry, or (v0.6 layer) a fresh start of the voice bridge */
  const reopenMic = useCallback((): void => {
    setCardClosed(false);
    const dv = dockRef.current;
    if (dv) return dv.reopenMic();
    const v = voiceRef.current;
    if (!v || v.phase === 'answering' || v.phase === 'listening' || !lesson) return;
    setMicError(null);
    setLegacyCaps(null);
    void v.start(lesson.id).catch((err) => console.warn('[voice] restart failed', err));
  }, [lesson]);
  const onMic = useCallback(
    (action: 'retry' | 'mute' | 'unmute'): void => {
      setHintDue(false);
      if (action === 'retry') return reopenMic();
      dockRef.current?.setMuted(action === 'mute');
    },
    [reopenMic],
  );

  const togglePlay = useCallback((): void => {
    if (voiceRef.current?.phase === 'listening') voiceRef.current.resume();
    else playerRef.current?.toggle();
  }, []);

  // Safari starts audio only inside a user gesture's own handler, and a lesson that autoplays after loading
  // (streamed prep, ?autoplay=1) has none: its AudioContext stays suspended and the lesson plays silently.
  // Any click / key / touch on the page unlocks it; meanwhile a button says the sound is blocked.
  const [soundBlocked, setSoundBlocked] = useState(false);
  useEffect(() => {
    const unlock = (): void => playerRef.current?.unlockAudio();
    const opts = { capture: true, passive: true } as const;
    for (const t of ['pointerdown', 'keydown', 'touchend'] as const) window.addEventListener(t, unlock, opts);
    let misses = 0;
    const timer = window.setInterval(() => {
      const p = playerRef.current;
      const blocked = !!p && p.state === 'playing' && !p.audioLive && !document.hidden;
      misses = blocked ? misses + 1 : 0;
      setSoundBlocked(misses >= 2);
    }, 500);
    return () => {
      for (const t of ['pointerdown', 'keydown', 'touchend'] as const) window.removeEventListener(t, unlock, opts);
      window.clearInterval(timer);
    };
  }, []);

  // v0.6 shortcuts (§8): P play / pause, T to the answer box; v0.7 M mutes; the space bar is the voice layer's
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      const k = shortcutOf(e);
      if (!k || !playerRef.current) return;
      if (k === 'mic') {
        // only when there is a microphone to switch (the key types nothing otherwise)
        if (!viewRef.current.muteKey || !dockRef.current) return;
        e.preventDefault();
        setHintDue(false);
        dockRef.current.setMuted(!(micRef.current.muted || micRef.current.micState === 'muted'));
        return;
      }
      e.preventDefault();
      if (k === 'play') togglePlay();
      else inputRef.current?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [togglePlay]);

  const ask = (text: string): void => {
    const voice = voiceRef.current;
    if (!text.trim() || !voice) return;
    // while the tutor waits for a poll answer the line is the answer (`reply`), not a question
    if (pollUi && pollRef.current) {
      if (pollUi.waiting) {
        pollRef.current.answer(text.trim());
        setDraft('');
      }
      return;
    }
    // the bridge is not up yet (first moments after loading): it keeps the question and asks it then
    if (voice.phase === 'off') setLog((l) => [...l.slice(-40), { who: 'sys', text: '正在连接，连上后马上回答这个问题。' }]);
    qaRef.current?.typed(text);
    voice.ask(text);
    setDraft('');
  };
  // chat client: a question typed before the panel opened is asked once the voice layer is up
  const firstAsked = useRef(false);
  useEffect(() => {
    const q = embedRef.current?.firstAsk;
    if (!q || firstAsked.current || load.phase !== 'ready' || !session) return;
    firstAsked.current = true;
    ask(q);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when the lesson and its voice layer are up
  }, [load.phase, session]);
  const onSubmit = (e: FormEvent): void => {
    e.preventDefault();
    ask(draft);
  };
  // an IME committing its composition with Enter must not send the half-typed line
  const onInputKey = (e: ReactKeyboardEvent<HTMLInputElement>): void => {
    if (imeEnter({ key: e.key, isComposing: e.nativeEvent.isComposing, keyCode: e.keyCode })) e.preventDefault();
  };
  const onSeek = (e: MouseEvent<HTMLDivElement>): void => {
    const box = e.currentTarget.getBoundingClientRect();
    const player = playerRef.current;
    if (player) player.seek(((e.clientX - box.left) / box.width) * player.duration);
  };
  const onPrefs = {
    speed: (s: Speed): void => {
      void speedRef.current?.(s).then((ok) => {
        if (!ok) return;
        setPrefs((p) => ({ ...p, speed: writePref('speed', s) }));
        void pushPrefs(); // v1.0: the learner's own copy (docs/V10-ARCH.md §5.3)
      });
    },
    volume: (v: number): void => {
      const vol = writePref('volume', v);
      void pushPrefs();
      prefsRef.current = { ...prefsRef.current, volume: vol };
      setPrefs((p) => ({ ...p, volume: vol }));
      volRef.current?.(); // the voice layer's dip stays applied on top
    },
    theme: (m: ThemeMode): void => {
      const mode = writeThemeMode(m);
      setThemeMode(mode);
      applyPageTheme(mode);
      playerRef.current?.setTheme(themeOf(mode, systemDark()));
    },
    syncMs: (ms: number): void => {
      const v = writePref('syncMs', ms);
      setPrefs((p) => ({ ...p, syncMs: v }));
      if (playerRef.current) applySync(playerRef.current.clock, v);
    },
  };
  const suggestions = (lesson?.qas ?? []).filter((q) => !q.id.startsWith('_') && q.triggers[0]).slice(0, 3);
  const failure = load.phase === 'failed' ? failureText(load.reason, load.message) : null;
  // v0.4: finer prep status (repair rounds, the model writing the script) from the lesson's SSE stream
  const prep = usePrep(id, load.phase === 'preparing');
  // a failure the model settings can fix gets a link to /settings
  const toSettings = load.phase === 'failed' && SETTINGS_REASONS.has(load.reason);
  const debug = debugOn();
  // v0.5: model-written lessons carry a scheme (aim, briefs); replayed hand-written ones do not
  const withRail = hasScheme(lesson);
  // v1.0 fix (§5.3): the learner has mastered the lesson's topics → the rail marks its recap stanzas (nothing skipped)
  const mastered = useLessonMastered(id);
  const ended = state === 'ended' && !pollUi;
  const speedLocked = !ready;

  const logLines: ReactNode = (
    <>
      {log.map((m, i) => (
        <p key={i} className={`msg ${m.who}`}>
          {m.text}
        </p>
      ))}
      {listening && (
        <p className="msg me heard" data-testid="heard">
          {heard || (typeIt ? (pollUi ? '没有听到声音。请输入答案。' : '没有听到声音。请输入问题，或者按空格接着讲。') : session?.spoken ? '在听，请说…' : pollUi ? '请输入你的答案…' : '请输入你的问题…')}
        </p>
      )}
      {ended && (
        <LessonTally tally={tally}>
          {/* v1.0 §5.5: 「听懂了」 / 「还不太懂」 (a self evidence); not asked again when left alone */}
          <SelfRate lessonId={id} />
        </LessonTally>
      )}
    </>
  );
  const chips: ReactNode = suggestions.length > 0 && !pollUi && (
    <div className="chips">
      {suggestions.map((q) => (
        <button key={q.id} disabled={!ready} onClick={() => ask(q.triggers[0]!)}>
          {q.triggers[0]}
        </button>
      ))}
    </div>
  );
  const askForm: ReactNode = (
    <form className="ask" onSubmit={onSubmit}>
      <input
        ref={inputRef}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={onInputKey}
        placeholder={polling ? '输入你的答案，回车发送' : embed ? '有听不懂的地方，在这里问' : '输入问题，回车发送'}
        disabled={!ready || (!!pollUi && !polling)}
        aria-label={polling ? '回答' : '提问'}
        data-testid="ask-input"
      />
      <button type="submit" disabled={!ready || !draft.trim() || (!!pollUi && !polling)}>
        {polling ? '回答' : '提问'}
      </button>
    </form>
  );

  return (
    // a clicked button must not keep the focus, or the next space bar would press it again instead of interrupting
    <div className={embed ? 'app embed' : 'app'} data-state={state} data-phase={phase} data-polling={polling ? '1' : undefined} onClick={(e) => (e.target as HTMLElement).closest('button')?.blur()}>
      <style href="lt-lesson-v06" precedence="default">
        {RAIL_CSS + PAGE_CSS + DOCK_CSS}
      </style>
      <header className="top">
        {/* the standalone page (`/?lesson=…`: samples, 「上次没听完的课」): back to where the student came from */}
        {!embed && <BackLink />}
        {!embed && (
          <a className="brand" href="/">
            巧课利
          </a>
        )}
        <h1 className="title">{lesson?.title ?? (load.phase === 'failed' ? '' : '正在准备…')}</h1>
        <nav className="stanzas" ref={navRef}>
          {lesson?.stanzas.map((b, i) => (
            <button key={b.id} className={b.id === stanza ? 'stanza on' : 'stanza'} onClick={() => playerRef.current?.seekStanza(b.id)} title="跳到这一段">
              <span className="n">{i + 1}</span>
              {b.title}
            </button>
          ))}
        </nav>
        {SHOW_VET && lesson && <VetLegend lesson={lesson} />}
        <span className={`pill ${listening ? 'listening' : polling ? 'polling' : state}`} data-testid="status" role="status">
          {statusLabel(state, phase, polling, thinking)}
        </span>
        <Menu
          prefs={prefs}
          speeds={speeds}
          speedLocked={speedLocked}
          onSpeed={onPrefs.speed}
          onVolume={onPrefs.volume}
          onSyncMs={onPrefs.syncMs}
          theme={themeMode}
          onTheme={onPrefs.theme}
          {...(embed
            ? {
                readFirst,
                onReadFirst: (on: boolean) => {
                  setReadFirst(writeReadFirst(on));
                  void pushPrefs();
                },
              }
            : {})}
        />
        {embed && (
          <button type="button" className="panel-close" onClick={embed.onClose} aria-label="收起课堂" title="收起课堂" data-testid="lesson-close">
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" fill="none" />
            </svg>
          </button>
        )}
      </header>
      <NoticeStack items={notices} onClose={(nid) => setNotices((l) => dropNotice(l, nid))} />
      {/* v1.0 §5.2: the pre-lesson card from the learner's stats (nothing without evidence; not voiced) */}
      <PrimerCard lessonId={id} />

      <main className={embed && !(lesson && withRail) && view.card === 'none' ? 'stage solo' : 'stage'}>
        {embed ? (
          (lesson && withRail) || view.card !== 'none' ? (
            <section className="left">
              {lesson && withRail && <SchemeRail lesson={lesson} current={railStanza} ended={state === 'ended'} onJump={(b) => playerRef.current?.seekStanza(b)} mastered={mastered} />}
              {view.card !== 'none' && <MicCard kind={view.card} onRetry={reopenMic} onClose={() => setCardClosed(true)} />}
            </section>
          ) : null
        ) : (
          <section className="left">
            {/* v0.8 canvas: the outline and the chat; the problem itself is the first card on the board */}
            {lesson && withRail && <SchemeRail lesson={lesson} current={railStanza} ended={state === 'ended'} onJump={(b) => playerRef.current?.seekStanza(b)} mastered={mastered} />}
            {view.card !== 'none' && <MicCard kind={view.card} onRetry={reopenMic} onClose={() => setCardClosed(true)} />}
            <div className="card chat">
              <div className="log" ref={logRef} role="log" aria-live="polite" aria-label="对话记录" data-testid="chat-log">
                {log.length === 0 && (
                  <p className="hint">
                    听不懂的地方随时问：按<kbd>空格</kbd>打断，或者直接在下面输入问题。
                  </p>
                )}
                {logLines}
              </div>
              {chips}
              {askForm}
            </div>
          </section>
        )}
        {embed?.thread &&
          createPortal(
            <div className="lesson-live" ref={logRef} role="log" aria-live="polite" aria-label="课堂对话" data-testid="chat-log">
              {logLines}
            </div>,
            embed.thread,
          )}
        {embed?.composer &&
          createPortal(
            <div className="lesson-ask">
              {chips}
              {askForm}
            </div>,
            embed.composer,
          )}

        <section className="card board-card">
          {/* v0.8 canvas: drag to move, wheel / pinch to zoom; BoardView adds 「回到书写处」 and 「全图」 */}
          <div className="board" ref={boardRef} data-testid="board" />
          {lesson && (
            // v0.8 (WP8-E): a figure's parameter slider switches the drawing locally: no request, no recompile. It floats
            // at the bottom of the board card (`.slider-dock`, empty when the lesson has no slider), like the poll card
            <SliderBars
              figs={lesson.figs}
              onSlide={(name, fig, i) => {
                const player = playerRef.current;
                const shown = player?.lesson?.figs[name] ?? fig;
                slideTo(shown as typeof fig, i);
                if (shown !== fig) slideTo(fig, i);
                player?.render();
              }}
            />
          )}
          {pollUi && (
            <PollCard
              poll={pollUi.poll}
              written={pollUi.written}
              waiting={pollUi.waiting}
              results={pollUi.results}
              pending={pollUi.pending}
              remark={pollUi.remark}
              onPick={(letter) => pollRef.current?.pick(letter)}
            />
          )}
          {!ready && (
            <div className="veil">
              {load.phase === 'loading' && <p className="spinner">加载课程…</p>}
              {load.phase === 'preparing' && (
                <ol className="steps">
                  {STATUS_STEPS.map((s, i) => {
                    const cur = STATUS_STEPS.findIndex((x) => x.status === load.status);
                    return (
                      <li key={s.status} className={i < cur ? 'done' : i === cur ? 'on' : ''}>
                        {s.label}
                      </li>
                    );
                  })}
                </ol>
              )}
              {load.phase === 'preparing' && <PrepLine info={prep} />}
              {failure && (
                <div className="failure" data-testid="failure">
                  <h2>{failure.title}</h2>
                  <p>{failure.body}</p>
                  {debug && load.phase === 'failed' && (
                    <pre className="debug" data-testid="failure-debug">
                      {[load.reason, load.message, load.detail].filter(Boolean).join('\n')}
                    </pre>
                  )}
                  {failedMaterial?.url && <img src={failedMaterial.url} alt="上传的题目" />}
                  {failedMaterial && !failedMaterial.url && <pre>{failedMaterial.text}</pre>}
                  <p>
                    {toSettings && (
                      <>
                        <a className="settings-link" href="/settings">
                          去模型设置
                        </a>
                        {' · '}
                      </>
                    )}
                    {load.phase === 'failed' && load.reason !== 'sample_not_found' && (
                      <>
                        <a href="/?lesson=golden-p01">先听一节样例课</a>
                        {' · '}
                      </>
                    )}
                    <BackLink className="back-text" />
                  </p>
                </div>
              )}
            </div>
          )}
        </section>
      </main>

      <footer className="bottom">
        {soundBlocked && (
          <button className="sound-blocked" onClick={() => playerRef.current?.unlockAudio()} data-testid="sound-blocked">
            🔇 浏览器暂停了声音，点这里开启
          </button>
        )}
        <button className="play" onClick={togglePlay} disabled={!ready} aria-label={playing ? '暂停' : '播放'} title={playing ? '暂停（P）' : '播放（P）'} data-testid="play">
          {playing ? (
            <svg viewBox="0 0 24 24" width="22" height="22"><rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" /></svg>
          ) : (
            <svg viewBox="0 0 24 24" width="22" height="22"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z" /></svg>
          )}
        </button>
        <div className="transport">
          <p className={`caption ${state === 'answering' ? 'answer' : ''}`} data-testid="caption" style={capOpen ? CAPTION_FLEX : undefined}>
            <span style={capOpen ? CAPTION_TEXT : undefined}>
              <span className="said" ref={saidRef} />
              <span className="rest" ref={restRef} />
            </span>
            {capOpen && <span style={OPEN_DOT} data-testid="caption-open" role="img" aria-label="这句里有没核对的内容" title="这句里有没能自动核对的内容，请自己检查" />}
          </p>
          <div className="bar" onClick={onSeek} role="slider" aria-label="进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={0} tabIndex={-1}>
            <div className="fill" ref={fillRef} />
            {track?.entries.filter((e, i) => i > 0 && e.stanza !== track.entries[i - 1]!.stanza).map((e) => <i key={e.utt.id} style={{ left: `${(e.start / track.dur) * 100}%` }} />)}
          </div>
        </div>
        {pollUi?.waiting && pollUi.countdown && <PollTimer countdown={pollUi.countdown} text={POLL_PROMPT} />}
        <span className="time" ref={timeRef}>
          0:00 / 0:00
        </span>
        <Dock view={view} mic={micView} frames={frames} listening={listening} onMic={onMic} onInterrupt={() => voiceRef.current?.interrupt()} />
        {session?.vad && (
          <span style={{ flex: 'none', color: 'var(--muted)', fontSize: 12 }} data-testid="vad-hint" title="外放时讲解声可能被当成你在说话而打断讲解。戴耳机最稳。">
            语音打断已开，建议戴耳机
          </span>
        )}
        {/* the voice and model ids are debug information (docs/COPY-STYLE.md) */}
        <span className="session" title={session && debug ? `配音 ${session.tts} · 模型 ${session.model}` : undefined}>
          {session ? (session.kind === 'local' ? '离线问答' : session.spoken ? '语音问答' : '打字问答') : ''}
        </span>
      </footer>
    </div>
  );
}

const PAGE_CSS = `
.pill.polling { background: #fff4e6; color: #b45309; }
.lesson-tally { align-self: stretch; margin: 6px 0 2px; padding: 10px 14px; border-radius: 12px; background: #f6f9ff; border: 1px solid #dbe6ff; }
.lesson-tally h3 { margin: 0 0 4px; font-size: 14px; color: var(--ink); }
.lesson-tally p { margin: 0; font-size: 13px; color: var(--muted); line-height: 1.6; }
`;

/** The card after the last sentence (§8): page memory only. */
function LessonTally({ tally, children }: { tally: Tally; children?: ReactNode }) {
  return (
    <section className="lesson-tally" aria-label="本课小结" data-testid="lesson-tally">
      <h3>这节课讲完了</h3>
      {tallyLines(tally).map((l) => (
        <p key={l}>{l}</p>
      ))}
      {children}
    </section>
  );
}
