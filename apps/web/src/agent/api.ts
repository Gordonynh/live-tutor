// The agent turn routes (docs/V13-ARCH.md §4.4, §7.4; contracts.agent; the routes are WP13-5's
// `agentic/api/turns.py`). One student message starts a turn: `POST /api/sessions/{sid}/turns` (`TurnCreate`)
// answers with `text/event-stream`, every event named by `t` with an `AgentEvent` as its data and a `seq` counting
// from 0 within the turn. The stream is read with `fetch` (an EventSource cannot send `X-Learner` nor POST); when it
// breaks before `done` it is read on with `GET …/turns/{tid}/events?from=<next seq>`, and events already seen are
// dropped, so nothing is shown twice or lost. The turn id is kept in sessionStorage while the turn runs, so a reload
// picks it up again (`savedTurn` + `resumeTurn`). `reply` answers an `ask_user` card, `cancel` stops the turn.
//
// v1.4 (WP14-4, docs/V14-ARCH.md §7.3): `createPracticeSession` makes a practice session and starts its first turn
// (`TurnCreate.practice`) from wherever the request was made (the library, a topic page); the chat page then reads
// the running turn on (`currentTurn` + `resumeTurn`). `followupTurn` asks about one practice card.
import type { AgentEvent, AskReply, ChatSession, DoneReason, PracticeRequest, ProviderSettings, SessionLessonCreate, TurnCreate } from '@lt/contracts';
import { learnerHeaders } from '../learner/api';
import { studentText } from '../lessonSource';

export type AgentFailCode = 'busy' | 'unavailable' | 'not_found' | 'gone' | 'network' | `http_${number}`;

export class AgentFailed extends Error {
  constructor(
    readonly code: AgentFailCode,
    message: string = code,
    /** the route's own reason code (`detail`), when it sent one */
    readonly detail: string | null = null,
  ) {
    super(message);
    this.name = 'AgentFailed';
  }
}

/** What the lesson routes' `detail` codes mean to the student (`POST /api/sessions/{sid}/lessons`, `…/offers/{mid}/
 * dismiss`; WP13-6): shown on the offer card instead of a status number. */
export const LESSON_FAIL_TEXT: Readonly<Record<string, string>> = {
  preparing: '这个对话里已经有一节课在备，等它备好再开下一节。',
  not_a_problem: '这条消息读不成一道完整的题，没法讲成一节课。',
  bad_offer: '这张卡读不出要讲的题，换一道再试。',
  cap: '今天备课的额度用完了，新课明天再备；题库里已经备好的课可以直接听。',
  session_cap: '这个对话今天已经新备了 3 节课，先把它们听完；已经备好的课不受限制。',
  no_prep: '后台现在备不了课，稍后再试。',
  no_offer: '这张卡找不到了，刷新一下再试。',
  no_message: '这张卡对应的题找不到了。',
  no_question: '题库里找不到这道题了。',
  no_session: '这个对话已经不在了。',
};

/** How a followed turn ended for this page. `drained`: the session was running a turn already and the message was
 * read into it — 202 `{turn_id, queued}` from WP13-5 (`queued`: a message that came after the turn's last round starts
 * a follow-up turn once it ends: ask `currentTurn` after `done`), or 409 (treated the same, without the follow-up);
 * `gone`: the turn's events are no longer kept (read the thread's messages). */
export type TurnOutcome =
  | { kind: 'done'; reason: DoneReason }
  | { kind: 'drained'; queued: boolean; turnId: string | null }
  | { kind: 'gone' }
  | { kind: 'aborted' };

export interface FollowOptions {
  signal?: AbortSignal;
  /** reconnects after a broken stream before giving up (default 5) */
  retries?: number;
  /** wait before reconnect n (1-based), ms */
  backoff?: (n: number) => number;
  /** storage for the running turn's id (default sessionStorage; null = none) */
  store?: Storage | null;
}

// ---------------------------------------------------------------- SSE parsing

export interface SseMessage {
  event: string;
  data: string;
  id?: string;
}

/** An incremental parser for `text/event-stream` (WHATWG rules: `\n`, `\r\n` or `\r` line ends, `:` comments,
 * several `data:` lines joined by `\n`, one optional space after the colon, a blank line dispatches). */
export function sseParser(onMessage: (m: SseMessage) => void): { push(chunk: string): void; end(): void } {
  let buf = '';
  let event = '';
  let data: string[] = [];
  let id: string | undefined;
  const dispatch = (): void => {
    if (data.length) onMessage({ event: event || 'message', data: data.join('\n'), ...(id !== undefined ? { id } : {}) });
    event = '';
    data = [];
  };
  const line = (l: string): void => {
    if (l === '') return dispatch();
    if (l.startsWith(':')) return;
    const c = l.indexOf(':');
    const field = c < 0 ? l : l.slice(0, c);
    let value = c < 0 ? '' : l.slice(c + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
    else if (field === 'id') id = value;
  };
  return {
    push(chunk: string): void {
      buf += chunk;
      for (;;) {
        const m = /\r\n|\r|\n/.exec(buf);
        if (!m) break;
        // a lone \r at the very end may be the first half of \r\n: wait for the next chunk
        if (m[0] === '\r' && m.index === buf.length - 1) break;
        line(buf.slice(0, m.index));
        buf = buf.slice(m.index + m[0].length);
      }
    },
    end(): void {
      if (buf) line(buf);
      buf = '';
      dispatch();
    },
  };
}

const EVENT_NAMES = new Set(['turn', 'stage', 'para', 'marks', 'tool', 'tool_done', 'card', 'progress', 'wait', 'result', 'error', 'done']);

/** The `AgentEvent` an SSE message carries, or null (unknown names, broken JSON, no seq). */
export function toAgentEvent(m: SseMessage): AgentEvent | null {
  let body: unknown;
  try {
    body = JSON.parse(m.data);
  } catch {
    return null;
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) return null;
  const o = body as Record<string, unknown>;
  const t = typeof o.t === 'string' ? o.t : m.event;
  if (!EVENT_NAMES.has(t) || typeof o.seq !== 'number') return null;
  return { ...o, t } as AgentEvent;
}

// ---------------------------------------------------------------- the running turn, across reloads

const TURN_KEY = 'lt.agentTurn.';
/** A turn's events are kept 10 minutes after it ends; a turn runs at most 90 s. */
export const TURN_KEEP_MS = 12 * 60_000;

const pageStore = (): Storage | null => {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    return null;
  }
};

export function rememberTurn(sid: string, tid: string, store: Storage | null = pageStore(), now = Date.now()): void {
  try {
    store?.setItem(TURN_KEY + sid, JSON.stringify({ tid, at: now }));
  } catch {
    /* storage full or off */
  }
}

export function forgetTurn(sid: string, store: Storage | null = pageStore()): void {
  try {
    store?.removeItem(TURN_KEY + sid);
  } catch {
    /* off */
  }
}

/** The turn this page was following in session `sid` when it was left, if recent enough to read on. */
export function savedTurn(sid: string, store: Storage | null = pageStore(), now = Date.now()): string | null {
  try {
    const raw = store?.getItem(TURN_KEY + sid);
    if (!raw) return null;
    const v = JSON.parse(raw) as { tid?: unknown; at?: unknown };
    if (typeof v.tid === 'string' && typeof v.at === 'number' && now - v.at < TURN_KEEP_MS) return v.tid;
    store?.removeItem(TURN_KEY + sid);
  } catch {
    /* broken entry */
  }
  return null;
}

// ---------------------------------------------------------------- requests

const at = (sid: string): string => `/api/sessions/${encodeURIComponent(sid)}`;
const turnAt = (sid: string, tid: string): string => `${at(sid)}/turns/${encodeURIComponent(tid)}`;

function headers(extra: Record<string, string> = {}): Record<string, string> {
  return { ...learnerHeaders(), ...extra };
}

const post = (url: string, body: unknown, signal?: AbortSignal): Promise<Response> =>
  fetch(url, { method: 'POST', headers: headers({ 'Content-Type': 'application/json', Accept: 'text/event-stream' }), body: JSON.stringify(body), signal });

/** The failure a refused request stands for. `detail`: the route's reason code; a known one (`LESSON_FAIL_TEXT`)
 * becomes the message the page shows. */
function failOf(res: Response, detail: string | null = null): AgentFailed {
  const text = detail ? LESSON_FAIL_TEXT[detail] : undefined;
  if (res.status === 409) return new AgentFailed('busy', text, detail);
  if (res.status === 404) return new AgentFailed('not_found', text, detail);
  if (res.status === 410) return new AgentFailed('gone', text, detail);
  return new AgentFailed(`http_${res.status}`, text ?? `${res.status} ${res.statusText}`, detail);
}

/** The `detail` string of an error body (FastAPI's `{"detail": "…"}`), or null. */
async function detailOf(res: Response): Promise<string | null> {
  const b = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  return typeof b?.detail === 'string' ? b.detail : null;
}

const sleep = (ms: number, signal?: AbortSignal): Promise<void> =>
  new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => (clearTimeout(timer), resolve()), { once: true });
  });

/** Reads one response's events; returns the done reason, or null when the stream ended (or broke) before `done`. */
async function readEvents(res: Response, take: (e: AgentEvent) => boolean, stop?: () => boolean): Promise<DoneReason | null> {
  if (!res.body) return null;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let done: DoneReason | null = null;
  const parser = sseParser((m) => {
    if (done) return;
    const e = toAgentEvent(m);
    if (e && take(e) && e.t === 'done') done = e.reason;
  });
  try {
    for (;;) {
      const r = await reader.read();
      if (r.done) break;
      parser.push(decoder.decode(r.value, { stream: true }));
      if (done || stop?.()) break;
    }
    if (!done && !stop?.()) parser.end();
  } catch {
    /* the connection broke: the caller reads on */
  } finally {
    if (done || stop?.()) void reader.cancel().catch(() => {});
  }
  return done;
}

async function follow(sid: string, first: Response, tid0: string | null, from: number, onEvent: (e: AgentEvent) => void, o: FollowOptions): Promise<TurnOutcome> {
  const store = o.store === undefined ? pageStore() : o.store;
  const retries = o.retries ?? 5;
  const backoff = o.backoff ?? ((n: number) => Math.min(8000, 500 * 2 ** (n - 1)));
  let tid = tid0;
  let last = from - 1;
  let res = first;
  let tries = 0;
  const take = (e: AgentEvent): boolean => {
    if (e.seq <= last) return false; // seen already (a resumed stream starts where we asked, or a little before)
    last = e.seq;
    if (e.t === 'turn') tid = e.turn_id;
    if (tid) rememberTurn(sid, tid, store);
    onEvent(e);
    if (e.t === 'done') forgetTurn(sid, store);
    return true;
  };
  for (;;) {
    const reason = await readEvents(res, take);
    if (reason) return { kind: 'done', reason };
    if (o.signal?.aborted) return { kind: 'aborted' };
    if (!tid) throw new AgentFailed('network', '连接断了');
    tries += 1;
    if (tries > retries) throw new AgentFailed('network', '连接断了，没能重新连上');
    await sleep(backoff(tries), o.signal);
    if (o.signal?.aborted) return { kind: 'aborted' };
    try {
      res = await fetch(`${turnAt(sid, tid)}/events?from=${last + 1}`, { headers: headers({ Accept: 'text/event-stream' }), signal: o.signal });
    } catch {
      if (o.signal?.aborted) return { kind: 'aborted' };
      res = new Response(null, { status: 599 });
      continue;
    }
    if (res.status === 404 || res.status === 410) {
      forgetTurn(sid, store);
      return { kind: 'gone' };
    }
    if (!res.ok) res = new Response(null, { status: 599 });
  }
}

/**
 * Starts a turn and follows it to `done`, calling `onEvent` once per event in seq order. Throws `AgentFailed`:
 * `unavailable` when the server has no turn routes (404 / 405 / 501 on the POST), `http_<n>` for other refusals,
 * `network` when the stream broke and could not be read on.
 */
export async function startTurn(sid: string, body: TurnCreate, onEvent: (e: AgentEvent) => void, o: FollowOptions = {}): Promise<TurnOutcome> {
  let res: Response;
  try {
    res = await post(`${at(sid)}/turns`, body, o.signal);
  } catch (err) {
    if (o.signal?.aborted) return { kind: 'aborted' };
    throw new AgentFailed('network', err instanceof Error ? err.message : 'network');
  }
  if (res.status === 202 || res.status === 409) {
    const b = (await res.json().catch(() => null)) as { turn_id?: unknown } | null;
    return { kind: 'drained', queued: res.status === 202, turnId: typeof b?.turn_id === 'string' ? b.turn_id : null };
  }
  if (res.status === 405 || res.status === 501) throw new AgentFailed('unavailable');
  // the turn routes answer 404 with their own detail (no such session); a server without them gives the default
  if (res.status === 404) throw (await routeMissing(res)) ? new AgentFailed('unavailable') : new AgentFailed('not_found');
  if (!res.ok) throw failOf(res);
  return follow(sid, res, null, 0, onEvent, o);
}

/** A 404 from a server that has no such route at all (FastAPI's default body), not one the turn routes sent. */
async function routeMissing(res: Response): Promise<boolean> {
  const b = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  return !b || b.detail === 'Not Found';
}

/** The session's running turn (`GET …/turns/current`): after a reload, or after a 202 for a follow-up turn. Null when
 * none runs (404) or it cannot be read. `seq` = the events so far. */
export async function currentTurn(sid: string, signal?: AbortSignal): Promise<{ turnId: string; seq: number } | null> {
  try {
    const res = await fetch(`${at(sid)}/turns/current`, { headers: headers(), signal });
    if (!res.ok) return null;
    const b = (await res.json()) as { turn_id?: unknown; seq?: unknown };
    return typeof b.turn_id === 'string' ? { turnId: b.turn_id, seq: typeof b.seq === 'number' ? b.seq : 0 } : null;
  } catch {
    return null;
  }
}

/** Reads a turn on from event `from` (0 after a reload: the whole turn is replayed and rebuilt). */
export async function resumeTurn(sid: string, tid: string, from: number, onEvent: (e: AgentEvent) => void, o: FollowOptions = {}): Promise<TurnOutcome> {
  let res: Response;
  try {
    res = await fetch(`${turnAt(sid, tid)}/events?from=${from}`, { headers: headers({ Accept: 'text/event-stream' }), signal: o.signal });
  } catch (err) {
    if (o.signal?.aborted) return { kind: 'aborted' };
    throw new AgentFailed('network', err instanceof Error ? err.message : 'network');
  }
  if (res.status === 404 || res.status === 410) {
    forgetTurn(sid, o.store === undefined ? pageStore() : o.store);
    return { kind: 'gone' };
  }
  if (!res.ok) throw failOf(res);
  return follow(sid, res, tid, from, onEvent, o);
}

async function call<T>(url: string, init: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { ...init, headers: headers((init.headers as Record<string, string> | undefined) ?? {}) });
  } catch (err) {
    throw new AgentFailed('network', err instanceof Error ? err.message : 'network');
  }
  if (!res.ok) throw failOf(res, await detailOf(res));
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

const json = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const agentApi = {
  /** Answers the waiting `ask_user` card. `not_found` / `busy` / `gone`: nothing waits for it any more. */
  reply: (sid: string, tid: string, body: AskReply): Promise<void> => call<void>(`${turnAt(sid, tid)}/reply`, json(body)),
  /** Stops the turn; it ends with `done.reason = cut`, the text so far is kept. */
  cancel: (sid: string, tid: string): Promise<void> => call<void>(`${turnAt(sid, tid)}/cancel`, { method: 'POST' }),
  /** Starts the lesson an offer card proposed; answers the lesson message (or anything carrying its lesson id).
   * Refusals carry the route's `detail` and a message from `LESSON_FAIL_TEXT`. */
  startLesson: (sid: string, body: SessionLessonCreate): Promise<unknown> => call<unknown>(`${at(sid)}/lessons`, json(body)),
  /** 「先不了」: closes an offer card on the server (state `dismissed`); `start_lesson` then holds back new offers in
   * this session for 3 turns. Answers `{message_id, card}`. */
  dismissOffer: (sid: string, messageId: number): Promise<unknown> =>
    call<unknown>(`${at(sid)}/offers/${encodeURIComponent(String(messageId))}/dismiss`, { method: 'POST' }),
  /** A new agent session (no lesson); the first message is then sent as a turn (the server titles the session from
   * it unless a title is given). */
  createSession: (mode: 'chat' | 'mastery' | 'practice', title?: string): Promise<ChatSession> =>
    call<ChatSession>('/api/sessions', json({ mode, ...(title ? { title } : {}) })),
  /** v1.4: asks about one practice card (`TurnCreate.followup`), followed like any turn. */
  followup: (sid: string, questionId: string, text: string, onEvent: (e: AgentEvent) => void, o: FollowOptions = {}): Promise<TurnOutcome> =>
    startTurn(sid, followupTurn(questionId, text), onEvent, o),
};

/** v1.4: the turn that asks about practice card `questionId` (§5.4); the text is what the student wrote. */
export function followupTurn(questionId: string, text: string): TurnCreate {
  return { text: text.trim().slice(0, 2000), followup: questionId };
}

/** v1.4: what a refused practice request means (the turn route's `detail`, else the status). */
export const PRACTICE_FAIL_TEXT: Readonly<Record<string, string>> = {
  cap: '今天的辅导额度用完了，明天再出题；题库里出好的题可以直接做。',
  busy: '这个对话正在出题，等这一组出完。',
  no_model: '先去模型设置接上一个模型，才能出题。',
  model_not_configured: '先去模型设置接上一个模型，才能出题。',
  topic_required: '先写一个想练的主题。',
  mimic_empty: '选的题都带图或者读不出来，没法仿着出题。',
};

export interface PracticeStarted {
  session: ChatSession;
  /** the running turn (remembered for the chat page), or null when the server did not name it */
  turnId: string | null;
}

/**
 * v1.4 (§7.3): a new practice session (`POST /api/sessions {mode: practice}`), then its first turn
 * (`POST …/turns {practice}`). Only the turn's first event is read here (its id, remembered so the chat page reads
 * the turn on after it opens the session); the turn runs on in the server either way. Throws `AgentFailed` with a
 * Chinese message; the session may then exist without a turn (it shows as an empty practice session).
 */
export async function createPracticeSession(req: PracticeRequest, title?: string, o: { signal?: AbortSignal; store?: Storage | null } = {}): Promise<PracticeStarted> {
  const session = await call<ChatSession>('/api/sessions', json({ mode: 'practice', ...(title ? { title } : {}) }));
  let res: Response;
  try {
    res = await post(`${at(session.id)}/turns`, { practice: req } satisfies TurnCreate, o.signal);
  } catch (err) {
    throw new AgentFailed('network', err instanceof Error && studentText(err.message) ? err.message : '连不上后台，稍后再试。');
  }
  if (res.status === 202 || res.status === 409) {
    const b = (await res.json().catch(() => null)) as { turn_id?: unknown } | null;
    return { session, turnId: typeof b?.turn_id === 'string' ? b.turn_id : null };
  }
  if (!res.ok) {
    const detail = await detailOf(res);
    const text = (detail && PRACTICE_FAIL_TEXT[detail]) ?? (res.status === 429 ? PRACTICE_FAIL_TEXT.cap : undefined);
    const f = failOf(res, detail);
    throw new AgentFailed(f.code, text ?? '没有开始出题，稍后再试。', detail);
  }
  const seen: { turnId: string | null } = { turnId: null };
  await readEvents(
    res,
    (e) => {
      if (seen.turnId) return false;
      if (e.t === 'turn') seen.turnId = e.turn_id;
      return true;
    },
    () => seen.turnId !== null,
  ).catch(() => {});
  if (seen.turnId) rememberTurn(session.id, seen.turnId, o.store === undefined ? pageStore() : o.store);
  return { session, turnId: seen.turnId };
}

/** The lesson id in whatever `startLesson` answered (a lesson message, a card, a session). */
export function lessonIdOf(v: unknown): string | null {
  const o = v && typeof v === 'object' ? (v as Record<string, unknown>) : null;
  if (!o) return null;
  if (typeof o.lesson_id === 'string' && o.lesson_id) return o.lesson_id;
  for (const k of ['card', 'extra', 'message', 'session']) {
    const id = lessonIdOf(o[k]);
    if (id) return id;
  }
  return null;
}

/** Whether chat can run: an `answerer` model is configured (docs/V13-ARCH.md §1.3). False when it cannot be read. */
export async function fetchAgentReady(signal?: AbortSignal): Promise<boolean> {
  try {
    const res = await fetch('/api/settings/providers', { signal });
    if (!res.ok) return false;
    const s = (await res.json()) as Partial<ProviderSettings>;
    return !!s.roles?.some((r) => r.role === 'answerer' && !!r.binding);
  } catch {
    return false;
  }
}
