// The turn routes against a mocked fetch (WP13-8, docs/V13-ARCH.md §4.4, §7.4): the SSE parser, starting a turn,
// reading on after a broken stream without repeats or gaps, a reload picking the turn up, the refusals, reply /
// cancel / offer, the X-Learner header, whether chat can run.
import type { AgentEvent } from '@lt/contracts';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentFailed, LESSON_FAIL_TEXT, PRACTICE_FAIL_TEXT, TURN_KEEP_MS, agentApi, createPracticeSession, currentTurn, followupTurn, fetchAgentReady, forgetTurn, lessonIdOf, rememberTurn, resumeTurn, savedTurn, sseParser, startTurn, toAgentEvent, type SseMessage } from './api';

const sse = (events: readonly object[]): string => events.map((e) => `event: ${(e as { t: string }).t}\ndata: ${JSON.stringify(e)}\n\n`).join('');

/** A streamed response body: the chunks arrive one by one; `broken` ends with a network error instead of closing. */
function stream(chunks: readonly string[], opts: { broken?: boolean; status?: number } = {}): Response {
  const enc = new TextEncoder();
  let i = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(c) {
      if (i < chunks.length) c.enqueue(enc.encode(chunks[i++]!));
      else if (opts.broken) c.error(new TypeError('network'));
      else c.close();
    },
  });
  return new Response(body, { status: opts.status ?? 200, headers: { 'Content-Type': 'text/event-stream' } });
}

const EVENTS: AgentEvent[] = [
  { t: 'turn', seq: 0, turn_id: 't1', message_id: 3, mode: 'chat' },
  { t: 'para', seq: 1, round: 0, index: 0, text: '第一段' },
  { t: 'para', seq: 2, round: 0, index: 1, text: '第二段' },
  { t: 'result', seq: 3, message_id: 4 },
  { t: 'done', seq: 4, reason: 'end' },
];

class MemStore implements Storage {
  m = new Map<string, string>();
  get length(): number {
    return this.m.size;
  }
  clear(): void {
    this.m.clear();
  }
  getItem(k: string): string | null {
    return this.m.get(k) ?? null;
  }
  key(i: number): string | null {
    return [...this.m.keys()][i] ?? null;
  }
  removeItem(k: string): void {
    this.m.delete(k);
  }
  setItem(k: string, v: string): void {
    this.m.set(k, v);
  }
}

let store: MemStore;
beforeEach(() => {
  store = new MemStore();
  localStorage.setItem('lt.learner', 'lr0123456789ab');
});
afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe('sseParser', () => {
  it('handles chunks cut anywhere, CRLF and CR line ends, comments, several data lines, an event without a trailing blank line', () => {
    const got: SseMessage[] = [];
    const p = sseParser((m) => got.push(m));
    const text = ': keepalive\r\nevent: para\r\ndata: {"a":\r\ndata: 1}\r\n\r\nid: 7\rdata: x\r\rdata:no-space';
    for (const ch of text) p.push(ch);
    p.end();
    expect(got).toEqual([
      { event: 'para', data: '{"a":\n1}' },
      { event: 'message', data: 'x', id: '7' },
      { event: 'message', data: 'no-space', id: '7' },
    ]);
  });

  it('toAgentEvent: the name from `t` (or the SSE event), seq required, broken JSON and unknown names dropped', () => {
    expect(toAgentEvent({ event: 'para', data: '{"seq":1,"round":0,"index":0,"text":"a"}' })).toEqual({ t: 'para', seq: 1, round: 0, index: 0, text: 'a' });
    expect(toAgentEvent({ event: 'message', data: '{"t":"done","seq":2,"reason":"end"}' })?.t).toBe('done');
    expect(toAgentEvent({ event: 'thinking', data: '{"seq":1,"text":"x"}' })).toBeNull();
    expect(toAgentEvent({ event: 'para', data: '{"text":"x"}' })).toBeNull();
    expect(toAgentEvent({ event: 'para', data: 'not json' })).toBeNull();
  });
});

describe('startTurn', () => {
  it('posts the message with X-Learner and reads every event in order to done', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(stream([sse(EVENTS.slice(0, 2)), sse(EVENTS.slice(2))]));
    const seen: AgentEvent[] = [];
    const out = await startTurn('s1', { text: '什么是二面角' }, (e) => seen.push(e), { store });
    expect(out).toEqual({ kind: 'done', reason: 'end' });
    expect(seen.map((e) => e.seq)).toEqual([0, 1, 2, 3, 4]);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe('/api/sessions/s1/turns');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ text: '什么是二面角' });
    expect((init?.headers as Record<string, string>)['X-Learner']).toBe('lr0123456789ab');
    expect(savedTurn('s1', store)).toBeNull(); // forgotten once done
  });

  it('a broken stream is read on from the next seq; a replay that repeats events shows none twice', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(stream([sse(EVENTS.slice(0, 2))], { broken: true }))
      .mockResolvedValueOnce(stream([sse(EVENTS.slice(1))])); // the server sent one event too many
    const seen: AgentEvent[] = [];
    const remembered: (string | null)[] = [];
    const out = await startTurn('s1', { text: 'x' }, (e) => (seen.push(e), remembered.push(savedTurn('s1', store))), { store, backoff: () => 0 });
    expect(out.kind).toBe('done');
    expect(seen.map((e) => e.seq)).toEqual([0, 1, 2, 3, 4]);
    expect(fetchMock.mock.calls[1]![0]).toBe('/api/sessions/s1/turns/t1/events?from=2');
    expect(remembered[0]).toBe('t1'); // kept while running, so a reload can pick it up
  });

  it('gives up after the retries; a stream that breaks before the turn id is a network failure', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => (String(url).endsWith('/turns') ? stream([sse(EVENTS.slice(0, 1))], { broken: true }) : new Response(null, { status: 502 })));
    await expect(startTurn('s1', { text: 'x' }, () => {}, { store, retries: 2, backoff: () => 0 })).rejects.toMatchObject({ code: 'network' });
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(stream([], { broken: true }));
    await expect(startTurn('s1', { text: 'x' }, () => {}, { store, backoff: () => 0 })).rejects.toBeInstanceOf(AgentFailed);
  });

  it('events no longer kept (404 on the read-on): gone, the stored thread is the record', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(stream([sse(EVENTS.slice(0, 2))], { broken: true }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }));
    expect(await startTurn('s1', { text: 'x' }, () => {}, { store, backoff: () => 0 })).toEqual({ kind: 'gone' });
    expect(savedTurn('s1', store)).toBeNull();
  });

  it('refusals: 202 {turn_id, queued} = read into the running turn (a follow-up may come); 409 the same without it; no turn routes = unavailable; a missing session = not_found', async () => {
    const f = vi.spyOn(globalThis, 'fetch');
    f.mockResolvedValueOnce(new Response(JSON.stringify({ turn_id: 't000000000001', queued: true }), { status: 202 }));
    expect(await startTurn('s1', { text: 'x' }, () => {})).toEqual({ kind: 'drained', queued: true, turnId: 't000000000001' });
    f.mockResolvedValueOnce(new Response('{}', { status: 409 }));
    expect(await startTurn('s1', { text: 'x' }, () => {})).toEqual({ kind: 'drained', queued: false, turnId: null });
    f.mockResolvedValueOnce(new Response('{"detail":"Not Found"}', { status: 404 }));
    await expect(startTurn('s1', { text: 'x' }, () => {})).rejects.toMatchObject({ code: 'unavailable' });
    f.mockResolvedValueOnce(new Response(null, { status: 405 }));
    await expect(startTurn('s1', { text: 'x' }, () => {})).rejects.toMatchObject({ code: 'unavailable' });
    f.mockResolvedValueOnce(new Response('{"detail":"no such session"}', { status: 404 }));
    await expect(startTurn('s1', { text: 'x' }, () => {})).rejects.toMatchObject({ code: 'not_found' });
    f.mockResolvedValueOnce(new Response('{"detail":"empty"}', { status: 400 }));
    await expect(startTurn('s1', { text: 'x' }, () => {})).rejects.toMatchObject({ code: 'http_400' });
    f.mockRejectedValueOnce(new TypeError('offline'));
    await expect(startTurn('s1', { text: 'x' }, () => {})).rejects.toMatchObject({ code: 'network' });
  });

  it('currentTurn: the running turn and its seq; none (404) or unreadable = null', async () => {
    const f = vi.spyOn(globalThis, 'fetch');
    f.mockResolvedValueOnce(new Response(JSON.stringify({ turn_id: 't000000000002', seq: 5 })));
    expect(await currentTurn('s1')).toEqual({ turnId: 't000000000002', seq: 5 });
    expect(f.mock.calls[0]![0]).toBe('/api/sessions/s1/turns/current');
    expect((f.mock.calls[0]![1]?.headers as Record<string, string>)['X-Learner']).toBe('lr0123456789ab');
    f.mockResolvedValueOnce(new Response('{"detail":"no running turn"}', { status: 404 }));
    expect(await currentTurn('s1')).toBeNull();
    f.mockRejectedValueOnce(new TypeError('offline'));
    expect(await currentTurn('s1')).toBeNull();
  });

  it('an abort stops reading without an error', async () => {
    const c = new AbortController();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(stream([sse(EVENTS.slice(0, 2))], { broken: true }));
    const seen: number[] = [];
    const out = await startTurn('s1', { text: 'x' }, (e) => (seen.push(e.seq), e.seq === 1 && c.abort()), { store, signal: c.signal, backoff: () => 0 });
    expect(out).toEqual({ kind: 'aborted' });
    expect(seen).toEqual([0, 1]);
  });
});

describe('reload: the running turn is picked up', () => {
  it('rememberTurn / savedTurn / forgetTurn, expiring after the events are no longer kept', () => {
    rememberTurn('s1', 't9', store, 1000);
    expect(savedTurn('s1', store, 1000 + TURN_KEEP_MS - 1)).toBe('t9');
    expect(savedTurn('s2', store, 1000)).toBeNull();
    expect(savedTurn('s1', store, 1000 + TURN_KEEP_MS)).toBeNull();
    expect(store.length).toBe(0);
    rememberTurn('s1', 't9', store);
    forgetTurn('s1', store);
    expect(savedTurn('s1', store)).toBeNull();
    store.setItem('lt.agentTurn.s3', 'not json');
    expect(savedTurn('s3', store)).toBeNull();
  });

  it('resumeTurn replays from 0 and follows to done; a turn already gone answers gone', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(stream([sse(EVENTS)]));
    const seen: number[] = [];
    expect(await resumeTurn('s1', 't1', 0, (e) => seen.push(e.seq), { store })).toEqual({ kind: 'done', reason: 'end' });
    expect(f.mock.calls[0]![0]).toBe('/api/sessions/s1/turns/t1/events?from=0');
    expect(seen).toEqual([0, 1, 2, 3, 4]);
    rememberTurn('s1', 't1', store);
    f.mockResolvedValueOnce(new Response(null, { status: 410 }));
    expect(await resumeTurn('s1', 't1', 0, () => {}, { store })).toEqual({ kind: 'gone' });
    expect(savedTurn('s1', store)).toBeNull();
  });
});

describe('agentApi', () => {
  it('reply, cancel, an offer turned into a lesson, a new agent session', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) =>
      String(url).endsWith('/lessons')
        ? new Response(JSON.stringify({ id: 12, role: 'tutor', kind: 'lesson', lesson_id: 'l0123456789', created_at: 1 }), { status: 200 })
        : String(url) === '/api/sessions'
          ? new Response(JSON.stringify({ id: 's2', title: '', status: 'chat', created_at: 1, updated_at: 1 }), { status: 200 })
          : new Response(null, { status: 204 }),
    );
    await agentApi.reply('s1', 't1', { call_id: 'c1', answers: [{ question_id: 'q', text: '定义' }] });
    await agentApi.cancel('s1', 't1');
    const r = await agentApi.startLesson('s1', { offer: 9 });
    const s = await agentApi.createSession('chat', '什么是二面角');
    expect(f.mock.calls.map(([u, i]) => [u, i?.method, i?.body ?? null])).toEqual([
      ['/api/sessions/s1/turns/t1/reply', 'POST', JSON.stringify({ call_id: 'c1', answers: [{ question_id: 'q', text: '定义' }] })],
      ['/api/sessions/s1/turns/t1/cancel', 'POST', null],
      ['/api/sessions/s1/lessons', 'POST', JSON.stringify({ offer: 9 })],
      ['/api/sessions', 'POST', JSON.stringify({ mode: 'chat', title: '什么是二面角' })],
    ]);
    expect(f.mock.calls.every(([, i]) => (i?.headers as Record<string, string>)['X-Learner'] === 'lr0123456789ab')).toBe(true);
    expect(lessonIdOf(r)).toBe('l0123456789');
    expect(s.status).toBe('chat');
  });

  it('a reply nothing waits for is refused with a code', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 409 }));
    await expect(agentApi.reply('s1', 't1', { text: 'x' })).rejects.toMatchObject({ code: 'busy' });
  });

  it('「先不了」 posts the dismissal of the offer card', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ message_id: 9, card: { kind: 'offer', state: 'dismissed' } }), { status: 200 }));
    await agentApi.dismissOffer('s1', 9);
    expect(f.mock.calls.map(([u, i]) => [u, i?.method])).toEqual([['/api/sessions/s1/offers/9/dismiss', 'POST']]);
  });

  it('the lesson route\'s detail codes become the message the offer card shows', async () => {
    const cases: [number, string, string][] = [
      [409, 'preparing', 'busy'],
      [422, 'not_a_problem', 'http_422'],
      [429, 'cap', 'http_429'],
      [429, 'session_cap', 'http_429'],
      [503, 'no_prep', 'http_503'],
    ];
    for (const [status, detail, code] of cases) {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(JSON.stringify({ detail }), { status }));
      const err = await agentApi.startLesson('s1', { offer: 9 }).catch((e: unknown) => e);
      expect(err).toBeInstanceOf(AgentFailed);
      expect(err).toMatchObject({ code, detail, message: LESSON_FAIL_TEXT[detail] });
      expect((err as Error).message).not.toMatch(/^\d|http_/);
    }
    expect(LESSON_FAIL_TEXT.session_cap).toContain('3 节');
    // an unknown or missing detail keeps the status text
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response('oops', { status: 500, statusText: 'Internal Server Error' }));
    await expect(agentApi.startLesson('s1', { offer: 9 })).rejects.toMatchObject({ code: 'http_500', detail: null, message: '500 Internal Server Error' });
  });

  it('lessonIdOf finds the lesson in a card, a message extra or a session', () => {
    expect(lessonIdOf({ extra: { card: { kind: 'lesson', lesson_id: 'l1' } } })).toBe('l1');
    expect(lessonIdOf({ session: { lesson_id: 'l2' } })).toBe('l2');
    expect(lessonIdOf(null)).toBeNull();
    expect(lessonIdOf({ lesson_id: '' })).toBeNull();
  });

  it('fetchAgentReady: an answerer with a model; anything else (or no settings API) is false', async () => {
    const f = vi.spyOn(globalThis, 'fetch');
    f.mockResolvedValueOnce(new Response(JSON.stringify({ connections: [], presets: [], roles: [{ role: 'answerer', binding: { connection: 'c', model: 'm' }, source: 'auto' }] })));
    expect(await fetchAgentReady()).toBe(true);
    f.mockResolvedValueOnce(new Response(JSON.stringify({ connections: [], presets: [], roles: [{ role: 'answerer', binding: null, source: 'none' }] })));
    expect(await fetchAgentReady()).toBe(false);
    f.mockResolvedValueOnce(new Response(null, { status: 502 }));
    expect(await fetchAgentReady()).toBe(false);
    f.mockRejectedValueOnce(new TypeError('offline'));
    expect(await fetchAgentReady()).toBe(false);
  });
});

// v1.4 (WP14-4, docs/V14-ARCH.md §7.3): a practice session and its first turn; a follow-up about one card.
describe('practice (v1.4)', () => {
  const SESSION = { id: 's9', title: '等差数列 · 练习', status: 'practice', created_at: 1, updated_at: 1 };
  const PRACTICE_EVENTS: AgentEvent[] = [
    { t: 'turn', seq: 0, turn_id: 'tp1', message_id: 1, mode: 'practice' },
    { t: 'stage', seq: 1, stage: 'exploring', state: 'start' },
    { t: 'done', seq: 2, reason: 'end' },
  ];

  it('createPracticeSession: POST /api/sessions {mode: practice}, then POST …/turns {practice}; reads only the turn id and remembers it', async () => {
    let body: ReadableStream<Uint8Array> | null = null;
    const f = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      if (String(url) === '/api/sessions') return new Response(JSON.stringify(SESSION), { status: 200 });
      const res = stream([sse(PRACTICE_EVENTS.slice(0, 1)), sse(PRACTICE_EVENTS.slice(1))]);
      body = res.body;
      return res;
    });
    const req = { mode: 'custom' as const, topic: '等差数列', count: 3 };
    const out = await createPracticeSession(req, '等差数列 · 练习', { store });
    expect(out.session.id).toBe('s9');
    expect(out.turnId).toBe('tp1');
    expect(f.mock.calls.map(([u, i]) => [u, i?.method, JSON.parse(String(i?.body))])).toEqual([
      ['/api/sessions', 'POST', { mode: 'practice', title: '等差数列 · 练习' }],
      ['/api/sessions/s9/turns', 'POST', { practice: req }],
    ]);
    expect(f.mock.calls.every(([, i]) => (i?.headers as Record<string, string>)['X-Learner'] === 'lr0123456789ab')).toBe(true);
    expect(savedTurn('s9', store)).toBe('tp1'); // the chat page reads the turn on from here
    expect((body as ReadableStream<Uint8Array> | null)?.locked).toBe(true); // read, then cancelled (the turn runs on in the server)
  });

  it('a refused practice turn says why in Chinese (the route\'s detail, a cap, a busy session)', async () => {
    const reply = (status: number, detail?: string): Response => new Response(detail ? JSON.stringify({ detail }) : null, { status });
    for (const [res, text] of [
      [reply(429, 'cap'), PRACTICE_FAIL_TEXT.cap],
      [reply(429), PRACTICE_FAIL_TEXT.cap],
      [reply(422, 'topic_required'), PRACTICE_FAIL_TEXT.topic_required],
      [reply(500), '没有开始出题，稍后再试。'],
    ] as const) {
      vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => (String(url) === '/api/sessions' ? new Response(JSON.stringify(SESSION)) : res.clone()));
      const err = await createPracticeSession({ mode: 'custom', topic: 'x' }, undefined, { store }).catch((e: unknown) => e);
      expect(err).toBeInstanceOf(AgentFailed);
      expect((err as AgentFailed).message).toBe(text);
      vi.restoreAllMocks();
    }
    // a session already running a turn: the turn it runs is the one to read
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) =>
      String(url) === '/api/sessions' ? new Response(JSON.stringify(SESSION)) : new Response(JSON.stringify({ turn_id: 'tq', queued: false }), { status: 409 }),
    );
    expect((await createPracticeSession({ mode: 'custom', topic: 'x' }, undefined, { store })).turnId).toBe('tq');
  });

  it('followupTurn / agentApi.followup: the text and the card it asks about', async () => {
    expect(followupTurn('pq2', '  为什么公差是 2 ')).toEqual({ text: '为什么公差是 2', followup: 'pq2' });
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValue(stream([sse(EVENTS)]));
    const out = await agentApi.followup('s9', 'pq2', '为什么公差是 2', () => {}, { store });
    expect(out).toEqual({ kind: 'done', reason: 'end' });
    expect(JSON.parse(String(f.mock.calls[0]![1]?.body))).toEqual({ text: '为什么公差是 2', followup: 'pq2' });
  });

  it('createSession accepts the practice mode', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(SESSION)));
    await agentApi.createSession('practice');
    expect(JSON.parse(String(f.mock.calls[0]![1]?.body))).toEqual({ mode: 'practice' });
  });
});
