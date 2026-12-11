// FailoverVoice with the real VoiceClient (on a fake socket) and the real LocalVoice (on the
// golden p01 lesson): what the page sees when the session service is slow, absent, or goes away.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DownMsg, Lesson, UpMsg } from '@lt/contracts';
import { LocalVoice } from '../localVoice';
import type { VoiceEvent } from '../voiceBridge';
import { FailoverVoice } from './failover';
import { VoiceClient, type SocketLike, type VoiceOptions } from './VoiceClient';
import type { AsrCallbacks } from './speech';

const lesson = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../fixtures/golden/p01.lesson.json'), 'utf8')) as Lesson;
const QUESTION = '为什么角BED是平面角'; // the first trigger of q1
const READY: DownMsg = { t: 'ready', session: 's1', asr: 'none', tts: 'edge', model: 'qa' };

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  sent: UpMsg[] = [];
  constructor() {
    FakeSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data) as UpMsg);
  }
  close() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.onclose?.();
  }
  /** the server accepts the connection and answers the greet */
  up() {
    this.readyState = 1;
    this.onopen?.();
    this.down(READY);
  }
  down(msg: DownMsg) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  take(): string[] {
    return this.sent.splice(0).map((m) => (m.t === 'ask' ? `ask:${m.text}` : m.t));
  }
}

function harness(opts: VoiceOptions = {}) {
  const keys = new EventTarget();
  const h = {
    keys,
    asr: null as AsrCallbacks | null,
    events: [] as VoiceEvent[],
    /** events since the last call as short strings */
    take: () =>
      h.events.splice(0).map((e) => {
        if (e.type === 'phase') return `phase:${e.phase}`;
        if (e.type === 'route') return `route:${e.route}:${e.reason}`;
        if (e.type === 'ready') return `ready:${e.session}`;
        if (e.type === 'resume') return `resume:${e.reason}`;
        if (e.type === 'commit') return `commit:${e.qa}`;
        if (e.type === 'error') return `error:${e.code}`;
        return e.type;
      }),
    get ws() {
      return FakeSocket.all.at(-1)!;
    },
    voice: null as unknown as FailoverVoice,
  };
  const client = new VoiceClient({
    url: 'ws://test/ws/session',
    mic: false,
    ...opts,
    deps: {
      socket: () => new FakeSocket(),
      mic: async () => {
        throw new Error('no microphone in this test');
      },
      asr: (cb) => {
        h.asr = cb;
        return { start: () => {}, abort: () => {} };
      },
      keys,
    },
  });
  h.voice = new FailoverVoice(client, () => new LocalVoice(() => lesson, keys));
  h.voice.on((e) => h.events.push(e));
  return h;
}

const space = () => {
  const e = new Event('keydown', { cancelable: true });
  Object.assign(e, { code: 'Space', repeat: false });
  return e;
};
const q1 = lesson.qas.find((q) => q.id === 'q1')!;
const localAnswer = ['pause', 'drop', 'caption', 'phase:answering', 'commit:q1', ...q1.utts.map(() => 'live'), 'phase:idle', 'turn.end'];

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
});
afterEach(() => vi.useRealTimers());

describe('FailoverVoice', () => {
  it('passes the session through while the socket is up', async () => {
    const h = harness();
    void h.voice.start('p01');
    expect(h.voice.phase).toBe('off');
    expect(h.voice.route).toBeNull();
    await vi.advanceTimersByTimeAsync(0);
    h.ws.up();
    expect(h.take()).toEqual(['caps', 'ready:s1', 'phase:idle']);
    expect(h.voice.route).toBe('session');

    h.voice.setPosition({ stanza: 'b3', utt: 'b3.u2', ms: 1200, state: 'playing' });
    h.voice.ask(QUESTION);
    expect(h.ws.take()).toEqual(['greet', 'pos', 'pos', 'halt', `ask:${QUESTION}`]);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: QUESTION, reason: null, qa: 'q1' });
    h.ws.down({ t: 'turn.end', resume: { stanza: 'b3', utt: 'b3.u2' } });
    expect(h.take()).toEqual(['pause', 'drop', 'phase:deciding', 'commit:q1', 'phase:answering', 'turn.end', 'phase:idle']);
    vi.advanceTimersByTime(60_000); // the take-over timer is gone
    expect(h.voice.route).toBe('session');
    expect(h.take()).toEqual([]);
  });

  it('keeps a question asked before the socket is up and asks it then (review defect 6)', async () => {
    const h = harness();
    void h.voice.start('p01');
    h.voice.ask('BE 怎么算');
    h.voice.ask(`  ${QUESTION} `); // the latest one wins
    h.voice.interrupt(); // nothing to interrupt yet
    expect(h.take()).toEqual(['caps']);
    expect(h.voice.phase).toBe('off');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.up();
    expect(h.ws.take()).toEqual(['greet', 'halt', `ask:${QUESTION}`, 'pos']);
    expect(h.take()).toEqual(['ready:s1', 'phase:idle', 'pause', 'drop', 'phase:deciding']);
    h.ws.down({ t: 'ruling', verdict: 'resume', text: null, reason: 'empty', qa: null });
    h.ws.close();
    vi.advanceTimersByTime(1000);
    h.ws.up(); // the next connection does not ask it again
    expect(h.ws.take()).toEqual(['greet', 'pos']);
  });

  it('answers locally when the service never comes up, and says so', async () => {
    const h = harness();
    void h.voice.start('p01');
    h.voice.ask(QUESTION);
    await vi.advanceTimersByTimeAsync(0);
    h.take();
    h.ws.close(); // connection refused
    expect(h.take()).toEqual(['closed', 'route:local:unreachable', 'ready:local', 'phase:idle', ...localAnswer]);
    expect(h.voice.route).toBe('local');
    expect(h.voice.phase).toBe('idle');

    // a socket that hangs without ever answering: the local side takes over after connectWaitMs
    const slow = harness();
    void slow.voice.start('p01');
    await vi.advanceTimersByTimeAsync(2999);
    expect(slow.voice.route).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
    expect(slow.take()).toEqual(['caps', 'route:local:unreachable', 'ready:local', 'phase:idle']);

    // the service does not know the lesson: no point in waiting
    const unknown = harness();
    void unknown.voice.start('nope');
    await vi.advanceTimersByTimeAsync(0);
    unknown.ws.readyState = 1;
    unknown.ws.onopen?.();
    unknown.ws.down({ t: 'error', code: 'lesson_not_found', message: 'unknown lesson' });
    expect(unknown.take()).toEqual(['caps', 'error:lesson_not_found', 'route:local:unreachable', 'ready:local', 'phase:idle']);
  });

  it('switches to local answers when the socket drops, and back when it reconnects (review defect 3)', async () => {
    const h = harness();
    void h.voice.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.up();
    h.take();
    const first = h.ws;

    first.close(); // the tutor process went away
    expect(h.take()).toEqual(['phase:off', 'closed', 'route:local:dropped', 'ready:local', 'phase:idle']);
    expect(h.voice.route).toBe('local');

    // questions and the space bar keep working
    h.voice.ask(QUESTION);
    expect(h.take()).toEqual(localAnswer);
    h.keys.dispatchEvent(space());
    expect(h.voice.phase).toBe('listening');
    h.keys.dispatchEvent(space());
    expect(h.take()).toEqual(['pause', 'drop', 'phase:listening', 'phase:idle', 'resume:null']);
    h.voice.ask('今天天气怎么样'); // no branch for that
    expect(h.take()).toEqual(['pause', 'drop', 'caption', 'phase:answering', 'commit:_fallback', 'live', 'phase:idle', 'turn.end']);

    // reconnect attempts that fail are silent: 1 s, then 2 s
    vi.advanceTimersByTime(1000);
    expect(FakeSocket.all).toHaveLength(2);
    h.ws.close();
    vi.advanceTimersByTime(1999);
    expect(FakeSocket.all).toHaveLength(2);
    expect(h.take()).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.all).toHaveLength(3);

    h.voice.setPosition({ stanza: 'b2', utt: 'b2.u1', ms: 300, state: 'playing' });
    h.ws.up(); // the service is back
    expect(h.take()).toEqual(['route:session:restored', 'ready:s1', 'caps', 'phase:idle']);
    expect(h.voice.route).toBe('session');
    expect(h.ws.take()).toEqual(['greet', 'pos']); // it is told where the lesson is
    h.keys.dispatchEvent(space()); // exactly one bridge hears the space bar
    expect(h.ws.take()).toEqual(['halt']);
    expect(h.take()).toEqual(['pause', 'drop', 'phase:listening']);
    h.voice.ask(QUESTION);
    expect(h.ws.take()).toEqual([`ask:${QUESTION}`]);
  });

  it('asks a question again locally when the socket drops before it was ruled on', async () => {
    const h = harness();
    void h.voice.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.up();
    h.voice.ask(QUESTION);
    h.take();
    h.ws.close();
    // no resume in between: the lesson stays paused and the answer follows
    expect(h.take()).toEqual(['phase:off', 'closed', 'route:local:dropped', 'ready:local', 'phase:idle', ...localAnswer]);

    // a question that was ruled on is not repeated
    vi.advanceTimersByTime(1000);
    h.ws.up();
    h.voice.ask(QUESTION);
    h.ws.down({ t: 'ruling', verdict: 'commit', text: QUESTION, reason: null, qa: 'q1' });
    h.take();
    h.ws.close();
    expect(h.take()).toEqual(['turn.end', 'phase:off', 'closed', 'route:local:dropped', 'ready:local', 'phase:idle']);
  });

  it('hands a pause for a question over to the session when it comes back', async () => {
    const h = harness();
    void h.voice.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.up();
    h.ws.close();
    h.voice.interrupt(); // paused, about to type
    expect(h.voice.phase).toBe('listening');
    h.take();
    vi.advanceTimersByTime(1000);
    h.ws.up();
    expect(h.take()).toEqual(['route:session:restored', 'ready:s1', 'caps', 'phase:idle', 'pause', 'drop', 'phase:listening']);
    expect(h.voice.phase).toBe('listening');
    h.voice.ask(QUESTION);
    expect(h.ws.take()).toEqual(['greet', 'halt', 'pos', `ask:${QUESTION}`]);
  });

  it('stop silences both sides', async () => {
    const h = harness();
    void h.voice.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.close();
    expect(h.voice.route).toBe('local');
    h.take();
    h.voice.stop();
    expect(h.voice.phase).toBe('off');
    h.voice.ask(QUESTION);
    h.keys.dispatchEvent(space());
    vi.advanceTimersByTime(60_000);
    expect(h.take()).toEqual([]);
    expect(FakeSocket.all).toHaveLength(1); // no reconnecting either
  });

  it('v0.6: forwards poll replies to the session only while it answers', async () => {
    const h = harness();
    void h.voice.start('p01');
    await vi.advanceTimersByTimeAsync(0);
    h.ws.up();
    h.ws.take();
    h.voice.pollOpen('k1');
    h.voice.reply({ text: '负一', via: 'typed' });
    expect(h.ws.take()).toEqual(['reply']);
    h.ws.down({ t: 'poll.result', poll: 'k1', outcome: 'right', play: 'right', tries: 1, utts: [] } as unknown as DownMsg);
    expect(h.take()).toContain('poll.result');
    h.ws.close();
    h.take();
    h.voice.pollOpen('k2');
    h.voice.reply({ pick: 'B', via: 'tap' });
    expect(h.voice.route).toBe('local');
    expect(FakeSocket.all.flatMap((s) => s.take())).not.toContain('reply');
  });
});
