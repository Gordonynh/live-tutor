// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';
import type { Lesson, Op, Utt } from '@lt/contracts';
import { FakeClock } from './clock';
import { golden } from './golden';
import { ANSWER_TAIL_MS, Player, SPEEDS, type FrameCadencePort, type PlayerState, type Position } from './player';
import { STANZA_GAP, UTT_GAP } from './timeline';

const lesson = golden('p01');
let clock: FakeClock;
let player: Player;
let board: HTMLElement;
let material: HTMLElement;
const startOf = (id: string) => player.track.entries.find((e) => e.utt.id === id)!.start;
const visible = (sel: string) => [...board.querySelectorAll<HTMLElement>(sel)].filter((e) => e.style.display !== 'none');
const step = (ms: number) => {
  clock.advance(ms);
  player.render();
};

beforeEach(async () => {
  document.body.innerHTML = '<div id="b"></div><div id="m"></div>';
  board = document.getElementById('b')!;
  material = document.getElementById('m')!;
  clock = new FakeClock();
  player = new Player({ board, material, clock });
  const loaded = player.load(lesson, '/fixtures/golden/');
  material.querySelector('img')!.dispatchEvent(new Event('load'));
  await loaded;
});

describe('Player', () => {
  it('loads paused at 0 with an empty board', () => {
    expect(player.state).toBe('paused');
    expect(player.duration).toBe(74250);
    expect(visible('.lt-block')).toHaveLength(0);
    expect(material.querySelector('img')!.getAttribute('src')).toBe('/fixtures/golden/d1.png');
    expect(player.position()).toMatchObject({ stanza: 'b1', utt: 'b1.u1', ms: 0, chars: 0 });
  });

  it('draws the board as a function of time, forwards and backwards', () => {
    // halfway through the first mark on the photo (the underline); its cue comes from the fixture
    const mark = lesson.stanzas[0]!.utts[0]!.ops.find((op) => op.k === 'mat.mark')!;
    player.seek(startOf('b1.u1') + mark.t + mark.dur / 2);
    expect(material.querySelectorAll('svg path')).toHaveLength(1);
    expect(material.querySelector('svg path')!.getAttribute('stroke-dashoffset')).not.toBe('0');
    expect(visible('.lt-block')).toHaveLength(0);

    player.seek(startOf('b2.u2') + 2000); // body, AC, BD, O and the right angle
    expect(visible('.lt-fig')).toHaveLength(1);
    expect(board.querySelectorAll('.lt-fig line')).toHaveLength(10);
    expect(board.querySelectorAll('.lt-fig line[stroke-dasharray]')).toHaveLength(5);
    expect(board.querySelectorAll('.lt-fig text')).toHaveLength(6);
    expect(material.querySelectorAll('svg path')).toHaveLength(4);

    const mid = board.innerHTML;
    player.seek(player.duration); // everything written: one block per text / math op of the script
    const kinds = lesson.stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops.map((op) => op.k)));
    expect(visible('.lt-text')).toHaveLength(kinds.filter((k) => k === 'text').length);
    expect(visible('.lt-math')).toHaveLength(kinds.filter((k) => k === 'math').length);
    expect(board.querySelectorAll('.lt-role-conclusion tspan[fill-opacity="1"]').length).toBeGreaterThan(6);
    expect(player.state).toBe('ended');

    player.seek(startOf('b2.u2') + 2000); // seeking back restores the exact same DOM
    expect(board.innerHTML).toBe(mid);
    player.seek(0);
    expect(visible('.lt-block')).toHaveLength(0);
    expect(material.querySelectorAll('svg path')).toHaveLength(0);
  });

  it('reveals a line character by character', () => {
    const t = startOf('b2.u4') + 4190;
    const shown = () => board.querySelectorAll('[data-id="b2.u4.1"] tspan[fill-opacity="1"]').length;
    const clipW = () => Number(board.querySelector('[data-id="b2.u4.1"] clipPath rect')!.getAttribute('width'));
    player.seek(t + 100);
    expect(visible('[data-id="b2.u4.1"]')).toHaveLength(1);
    expect(shown()).toBe(0);
    const w0 = clipW();
    expect(w0).toBeGreaterThan(0);
    player.seek(t + 1800);
    expect(clipW()).toBeGreaterThan(w0);
    const half = shown();
    player.seek(t + 3600);
    expect(shown()).toBeGreaterThan(half);
    expect(board.querySelectorAll('[data-id="b2.u4.1"] tspan[fill-opacity="0"]')).toHaveLength(0);
  });

  it('plays, pauses and ends on the clock', () => {
    const states: PlayerState[] = [];
    player.on('state', (s) => states.push(s));
    player.play();
    step(3000);
    expect(player.position()).toMatchObject({ utt: 'b1.u1', ms: 3000, state: 'playing' });
    player.pause();
    step(5000); // a stopped clock does not move
    expect(player.time).toBe(3000);
    player.play();
    step(player.duration);
    expect(player.state).toBe('ended');
    expect(player.time).toBe(player.duration);
    expect(states).toEqual(['playing', 'paused', 'playing', 'ended']);
    player.play(); // replay from the top
    expect(player.time).toBe(0);
  });

  it('plays a qa branch over the frozen board, then replays the interrupted utterance from its start', () => {
    const utts: (string | null)[] = [];
    player.on('utt', (p) => p.utt && utts.push(p.utt));
    player.seek(startOf('b3.u2') + 5000);
    player.play();
    const before = board.querySelector('.lt-fig svg')!.innerHTML;

    expect(player.playQa('q1')).toBe(true);
    expect(player.state).toBe('answering');
    expect(player.time).toBe(startOf('b3.u2') + 5000); // the lesson is frozen
    step(700); // inside the first pulse of the answer (BE)
    expect(player.position()).toMatchObject({ utt: 'qa.q1.u1', stanza: 'b3', state: 'answering' });
    const during = board.querySelector('.lt-fig svg')!.innerHTML;
    expect(during).not.toBe(before);
    expect(during.length).toBeGreaterThan(before.length);

    step(8890 - 700 + ANSWER_TAIL_MS - 1);
    expect(player.state).toBe('answering'); // resting after the answer
    step(1);
    expect(player.state).toBe('playing');
    expect(player.time).toBe(startOf('b3.u2')); // from the start of the interrupted sentence
    expect(player.position()).toMatchObject({ utt: 'b3.u2', ms: 0 });
    step(5000);
    expect(board.querySelector('.lt-fig svg')!.innerHTML).toBe(before); // what the answer drew is gone
    expect(utts.slice(-3)).toEqual(['b3.u2', 'qa.q1.u1', 'b3.u2']);
    expect(player.playQa('nope')).toBe(false);
  });

  it('streams live utterances: waits between them and resumes on turn end', () => {
    const [u1, u2] = lesson.qas.find((q) => q.id === 'q2')!.utts as [Utt, Utt];
    player.seek(startOf('b2.u3') + 1000);
    player.play();
    player.beginAnswer({ filler: true });
    expect(player.position().utt).toBe('qa._filler.u1');
    step(1730 + 5000); // filler done, nothing else has arrived: the clock holds
    expect(clock.now()).toBe(1730);
    expect(player.state).toBe('answering');
    player.appendUtt(u1);
    player.appendUtt(u2);
    step(UTT_GAP + 10);
    expect(player.position().utt).toBe(u1.id);
    step(u1.dur + UTT_GAP + 100);
    expect(player.position().utt).toBe(u2.id);
    step(u2.dur + 5000); // still no turn.end
    expect(player.state).toBe('answering');
    player.endAnswer();
    step(ANSWER_TAIL_MS);
    expect(player.state).toBe('playing');
    expect(player.time).toBe(startOf('b2.u3'));
  });

  it('shows what a live answer writes and clears it afterwards', () => {
    const jot: Utt = { id: 'live.1', say: '看这里', audio: null, dur: 1000, timing: 'interp', times: [], ops: [{ id: 'live.1.1', at: 0, t: 0, dur: 500, k: 'text', role: 'remark', runs: [{ t: 'text', s: '注意 ' }, { t: 'math', s: 'BE\\perp PC' }] }] };
    player.seek(startOf('b3.u2'));
    player.play();
    expect(player.appendUtt(jot)).toBe(false); // v0.6: no answer has begun, the sentence is dropped
    expect(player.state).toBe('playing');
    player.beginAnswer();
    expect(player.appendUtt(jot)).toBe(true);
    player.endAnswer({ utt: 'b4.u1' });
    step(600);
    expect(board.querySelectorAll('.lt-live .lt-block')).toHaveLength(1);
    expect(board.querySelector<HTMLElement>('.lt-live')!.style.display).toBe('block');
    step(400 + ANSWER_TAIL_MS);
    expect(board.querySelectorAll('.lt-live .lt-block')).toHaveLength(0);
    expect(player.time).toBe(startOf('b4.u1')); // turn.end named a later utterance
  });

  it('ignores a resume point earlier than its own: a finished sentence is not replayed', () => {
    // between two sentences: b3.u1 is over, b3.u2 has not begun
    const gap = startOf('b3.u2') - 100;
    expect(gap).toBeGreaterThan(startOf('b3.u1') + player.track.entries.find((e) => e.utt.id === 'b3.u1')!.utt.dur);
    player.seek(gap);
    player.play();
    player.playQa('q1');
    player.endAnswer({ utt: 'b3.u1' }); // the server only knew the last sentence it had heard
    step(8890 + ANSWER_TAIL_MS);
    expect(player.state).toBe('playing');
    expect(player.time).toBe(startOf('b3.u2')); // on to the next sentence

    // cut off in the middle: the same utterance from the server changes nothing
    player.seek(startOf('b3.u2') + 3000);
    player.play();
    player.playQa('q1');
    player.endAnswer({ utt: 'b3.u2' });
    step(8890 + ANSWER_TAIL_MS);
    expect(player.time).toBe(startOf('b3.u2'));
  });

  it('answers a question after the lesson has ended and stays at the end', () => {
    const states: PlayerState[] = [];
    const utts: (string | null)[] = [];
    player.play();
    step(player.duration);
    expect(player.state).toBe('ended');
    player.on('state', (s) => states.push(s));
    player.on('utt', (p) => utts.push(p.utt));

    player.pause(); // what the page does when the question comes in
    player.beginAnswer();
    for (const u of lesson.qas.find((q) => q.id === 'q1')!.utts) player.appendUtt(u);
    player.endAnswer({ utt: 'b4.u3' }); // v0.1 servers named the last sentence here
    expect(player.state).toBe('answering');
    step(700);
    step(8890 - 700 + ANSWER_TAIL_MS);
    expect(player.state).toBe('ended');
    expect(player.time).toBe(player.duration);
    step(5000);
    expect(player.time).toBe(player.duration); // nothing replays
    expect(states).toEqual(['answering', 'ended']); // no frame of "playing" in between
    expect(utts).toEqual([null, 'qa.q1.u1', 'b4.u3']);
  });

  it('cancels an answer and can pause inside one', () => {
    player.seek(startOf('b4.u1') + 3000);
    player.play();
    player.playQa('q4');
    step(2000);
    player.pause();
    expect(player.state).toBe('paused');
    step(9000);
    expect(clock.now()).toBe(2000);
    player.play();
    expect(player.state).toBe('answering');
    player.cancelAnswer();
    expect(player.state).toBe('paused');
    expect(player.time).toBe(startOf('b4.u1'));
    player.playQa('_fallback');
    player.seek(100); // seeking drops the answer
    expect(player.position().utt).toBe('b1.u1');
  });

  it('places the figure for an answer that comes before it, with the lines the answer points at', () => {
    // review defect 4: asked during the first stanza, q1 flashes BE and DE, which are constructed in b3
    player.seek(startOf('b1.u2') + 500);
    expect(visible('.lt-fig')).toHaveLength(0);
    player.play();
    player.playQa('q1');
    step(8000);
    expect(visible('.lt-fig')).toHaveLength(1);
    expect(board.querySelectorAll('.lt-fig line')).toHaveLength(10); // the 8 edges of the pyramid, BE and DE
    expect([...board.querySelectorAll('.lt-fig text')].map((t) => t.textContent).sort().join('')).toBe('ABCDEP');
    step(890 + ANSWER_TAIL_MS);
    expect(player.state).toBe('playing');
    expect(player.time).toBe(startOf('b1.u2'));
    expect(visible('.lt-fig')).toHaveLength(0); // gone with the answer

    // once the lesson has drawn them, the same answer adds nothing but its flashes
    player.seek(player.duration);
    const done = board.querySelector('.lt-fig svg')!.innerHTML;
    player.playQa('q1');
    step(8890); // both flashes are over
    expect(board.querySelector('.lt-fig svg')!.innerHTML).toBe(done);
  });

  it('rotates the figure by dragging', () => {
    player.seek(startOf('b2.u2') + 2000);
    const fig = board.querySelector<HTMLElement>('.lt-fig')!;
    const before = fig.querySelector('svg')!.innerHTML;
    const ev = (type: string, x: number, y: number) => fig.dispatchEvent(new MouseEvent(type, { clientX: x, clientY: y, bubbles: true }));
    ev('pointerdown', 100, 100);
    ev('pointermove', 100, -100); // tilt until we look at the base from below
    ev('pointerup', 100, -100);
    const turned = fig.querySelector('svg')!.innerHTML;
    expect(turned).not.toBe(before);
    expect(fig.querySelectorAll('line[stroke-dasharray]')).toHaveLength(2); // hidden edges recomputed: only PC and PD
    ev('pointermove', 400, 100); // no drag in progress
    expect(fig.querySelector('svg')!.innerHTML).toBe(turned);
    fig.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(fig.querySelector('svg')!.innerHTML).toBe(before);
  });
});

// ---------- v0.6 ----------

const say = (id: string, dur: number, ops: Op[] = []): Utt => ({ id, say: id, audio: null, dur, timing: 'interp', times: [], ops });
const jotOp = (id: string, s: string, dur = 400): Op => ({ id, at: 0, t: 0, dur, k: 'text', role: 'remark', runs: [{ t: 'text', s }] });

/** p01 with an open poll after b2 and a choice poll after b3 (the page's copy: no right / reveal / key). */
function withPolls(): Lesson {
  const l = structuredClone(golden('p01'));
  l.polls = [
    { id: 'k1', after: 'b2', kind: 'open', wait_ms: 30000, ask: [say('poll.k1.ask.u1', 2000)], hint: [say('poll.k1.hint.u1', 1500, [jotOp('poll.k1.hint.u1.1', '把十代进去')])] },
    {
      id: 'k2', after: 'b3', kind: 'choice', wait_ms: 45000,
      ask: [say('poll.k2.ask.u1', 2400, [{ id: 'poll.k2.ask.u1.1', at: 0, t: 0, dur: 2400, k: 'poll', poll: 'k2', stem: [{ t: 'text', s: '解集是？' }], opts: [{ letter: 'A', tex: '(1,3)', spoken: 'A' }, { letter: 'B', tex: '(-1,4)', spoken: 'B' }] }])],
      hint: [say('poll.k2.hint.u1', 1000)],
      opts: [{ letter: 'A', tex: '(1,3)', spoken: 'A' }, { letter: 'B', tex: '(-1,4)', spoken: 'B' }],
    },
  ];
  return l;
}

/** The same lesson voiced at `x`: every duration and time divided by x, same ids. */
function faster(l: Lesson, x: number): Lesson {
  const c = structuredClone(l);
  c.speed = x;
  const scale = (u: Utt): void => {
    u.dur = Math.round(u.dur / x);
    u.times = u.times.map(([c0, c1, t0, t1]) => [c0, c1, Math.round(t0 / x), Math.round(t1 / x)]);
    for (const op of u.ops) {
      op.t = Math.round(op.t / x);
      op.dur = Math.round(op.dur / x);
    }
  };
  for (const st of c.stanzas) st.utts.forEach(scale);
  for (const p of c.polls ?? []) [...p.ask, ...p.hint].forEach(scale);
  return c;
}

describe('Player v0.6: polls', () => {
  let pl: Player;
  let polled: Position[];
  const entry = (id: string, nth = 0) => pl.track.entries.filter((e) => e.utt.id === id)[nth]!;
  const go = (ms: number) => {
    clock.advance(ms);
    pl.render();
  };
  const at = (id: string) => pl.track.polls.find((p) => p.id === id)!.at;

  beforeEach(async () => {
    pl = new Player({ board, clock });
    await pl.load(withPolls(), '/x/');
    polled = [];
    pl.on('polling', (p) => polled.push(p));
  });

  it('asks after the stanza, then waits: the clock holds and the state is polling', () => {
    const states: PlayerState[] = [];
    pl.on('state', (s) => states.push(s));
    pl.seek(entry('b2.u4').start + 7000);
    pl.play();
    go(UTT_GAP + 300);
    expect(pl.position()).toMatchObject({ utt: 'poll.k1.ask.u1', stanza: 'b2', state: 'playing', poll: null });
    go(5000); // past the end of the question
    expect(pl.time).toBe(at('k1'));
    expect(pl.position()).toMatchObject({ utt: 'poll.k1.ask.u1', stanza: 'b2', state: 'polling', poll: 'k1', ms: 2000 });
    go(60000);
    expect(pl.time).toBe(at('k1')); // waits as long as it takes; the page times out
    expect(polled.map((p) => p.poll)).toEqual(['k1']);
    expect(states).toEqual(['playing', 'polling']);
    pl.pause();
    expect(pl.state).toBe('paused');
    expect(pl.position().poll).toBe('k1');
    pl.play();
    expect(pl.state).toBe('polling');
    go(1000);
    expect(pl.time).toBe(at('k1'));
  });

  it('wrong -> hint (from the lesson) -> waits again -> right (sent with the result) -> goes on', () => {
    pl.seek(entry('poll.k1.ask.u1').start);
    pl.play();
    go(2500);
    const gate1 = at('k1');
    expect(pl.pollResult({ poll: 'k1', outcome: 'wrong', play: 'hint' })).toBe(true);
    expect(pl.state).toBe('playing');
    go(UTT_GAP + 100);
    expect(pl.position()).toMatchObject({ utt: 'poll.k1.hint.u1', stanza: 'b2' });
    expect(entry('poll.k1.hint.u1').start).toBe(gate1 + UTT_GAP);
    go(2000);
    expect(pl.state).toBe('polling');
    expect(pl.time).toBe(entry('poll.k1.hint.u1').end);
    expect(polled).toHaveLength(2);
    // the hint wrote on the board and stays there
    expect(visible('[data-id="poll.k1.hint.u1.1"]')).toHaveLength(1);

    const right = say('poll.k1.right.u1', 1200, [jotOp('poll.k1.right.u1.1', '对，二十九')]);
    expect(pl.pollResult({ poll: 'k1', outcome: 'right', play: 'right', utts: [right] })).toBe(true);
    go(UTT_GAP + 600);
    expect(pl.position().utt).toBe('poll.k1.right.u1');
    go(800 + STANZA_GAP + 100);
    expect(pl.position()).toMatchObject({ utt: 'b3.u1', stanza: 'b3', state: 'playing', poll: null });
    expect(visible('[data-id="poll.k1.right.u1.1"]')).toHaveLength(1);
    expect(pl.pollSteps('k1').map((s) => [s.play, s.done])).toEqual([['hint', false], ['right', true]]);
    // a closed poll ignores late results, and is not asked again on replay
    expect(pl.pollResult({ poll: 'k1', outcome: 'wrong', play: 'reveal', utts: [say('poll.k1.reveal.u1', 900)] })).toBe(false);
    pl.seek(entry('poll.k1.ask.u1').start - 100);
    expect(visible('[data-id="poll.k1.right.u1.1"]')).toHaveLength(0); // the board is a function of time
    pl.play();
    go(2000 + UTT_GAP + 1500 + UTT_GAP + 1200 + STANZA_GAP + 500);
    expect(pl.state).toBe('playing');
    expect(pl.position().utt).toBe('b3.u1');
    expect(visible('[data-id="poll.k1.right.u1.1"]')).toHaveLength(1);
  });

  it('timeout -> hint -> timeout -> reveal; unclear without a sentence only restarts the wait', () => {
    pl.seek(entry('poll.k1.ask.u1').start);
    pl.play();
    go(2500);
    pl.pollResult({ poll: 'k1', outcome: 'unclear', play: 'none' });
    pl.render();
    expect(pl.state).toBe('polling');
    expect(polled).toHaveLength(2); // the countdown starts over
    pl.pollResult({ poll: 'k1', outcome: 'timeout', play: 'hint' });
    go(UTT_GAP + 1500 + 10);
    expect(pl.state).toBe('polling');
    expect(polled).toHaveLength(3);
    const reveal = say('poll.k1.reveal.u1', 900);
    pl.pollResult({ poll: 'k1', outcome: 'timeout', play: 'reveal', utts: [reveal] });
    go(UTT_GAP + 500);
    expect(pl.position().utt).toBe('poll.k1.reveal.u1');
    go(400 + STANZA_GAP + 1);
    expect(pl.position()).toMatchObject({ utt: 'b3.u1', state: 'playing' });
    // the second poll: unclear with the fixed sentence plays it and waits again; skipped moves on at once
    go(pl.track.entries.find((e) => e.utt.id === 'poll.k2.ask.u1')!.end - pl.time + 5);
    expect(pl.position()).toMatchObject({ state: 'polling', poll: 'k2', utt: 'poll.k2.ask.u1' });
    pl.pollResult({ poll: 'k2', outcome: 'unclear', play: 'none', utts: [say('poll.k2.unclear.u1', 700)] });
    go(UTT_GAP + 700);
    expect(pl.position()).toMatchObject({ state: 'polling', utt: 'poll.k2.unclear.u1' });
    pl.pollResult({ poll: 'k2', outcome: 'skipped', play: 'none' }); // the page's own skip, nothing to play
    go(STANZA_GAP + 10);
    expect(pl.position()).toMatchObject({ utt: 'b4.u1', state: 'playing' });
  });

  it('play = ask repeats the question; an unknown poll is refused', () => {
    pl.seek(entry('poll.k1.ask.u1').start);
    pl.play();
    go(2500);
    expect(pl.pollResult({ poll: 'nope', outcome: 'wrong', play: 'hint' })).toBe(false);
    pl.pollResult({ poll: 'k1', outcome: 'skipped', play: 'ask' });
    go(UTT_GAP + 10);
    expect(pl.position().utt).toBe('poll.k1.ask.u1');
    expect(pl.track.entries.filter((e) => e.utt.id === 'poll.k1.ask.u1')).toHaveLength(2);
  });

  it('a question while polling: the answer plays, then the same poll waits again without asking again', () => {
    pl.seek(entry('poll.k1.ask.u1').start);
    pl.play();
    go(2500);
    const gate = at('k1');
    expect(pl.pollResult({ poll: 'k1', outcome: 'question', play: 'none' })).toBe(true);
    expect(polled).toHaveLength(1);
    expect(pl.beginAnswer({ turn: 3 })).toBe(true);
    expect(pl.state).toBe('answering');
    const u = say('live.a1', 1000);
    expect(pl.appendUtt(u, 3)).toBe(true);
    pl.endAnswer({ utt: 'b4.u1' }, 3); // resume is ignored for an answer given while polling
    go(1000 + ANSWER_TAIL_MS);
    expect(pl.state).toBe('polling');
    expect(pl.time).toBe(gate);
    expect(pl.position()).toMatchObject({ poll: 'k1', utt: 'poll.k1.ask.u1' });
    expect(polled).toHaveLength(2);
    expect(pl.appendUtt(say('live.late', 500), 3)).toBe(false); // the answer is over
    go(5000);
    expect(pl.time).toBe(gate);
  });

  it('cancelling an answer given while polling leaves the player paused in the poll', () => {
    pl.seek(entry('poll.k1.ask.u1').start);
    pl.play();
    go(2500);
    pl.beginAnswer();
    pl.appendUtt(say('live.a1', 1000));
    go(300);
    pl.cancelAnswer();
    expect(pl.state).toBe('paused');
    expect(pl.position().poll).toBe('k1');
    pl.play();
    pl.render();
    expect(pl.state).toBe('polling');
    expect(polled.length).toBe(2);
  });

  it('jumping past an open poll skips it; jumping back before it asks it again', () => {
    pl.seek(entry('b3.u1').start);
    pl.play();
    go(500);
    expect(pl.state).toBe('playing');
    pl.seek(entry('b2.u4').start);
    go(8000 + 2400);
    expect(pl.state).toBe('polling');
    pl.seekStanza('b4'); // the rail: jumping on stops the wait
    expect(pl.state).toBe('playing');
    expect(pl.position().poll).toBeNull();
  });

  it('a result that comes while the question is still playing is played after it', () => {
    pl.seek(entry('poll.k1.ask.u1').start);
    pl.play();
    go(1000);
    pl.pollResult({ poll: 'k1', outcome: 'skipped', play: 'reveal', utts: [say('poll.k1.reveal.u1', 900)] });
    expect(pl.position().utt).toBe('poll.k1.ask.u1');
    expect(pl.time).toBe(entry('poll.k1.ask.u1').start + 1000);
    go(1000 + UTT_GAP + 100);
    expect(pl.position().utt).toBe('poll.k1.reveal.u1');
    go(1000 + STANZA_GAP);
    expect(pl.position().utt).toBe('b3.u1');
  });
});

describe('Player v0.6: turns', () => {
  it('drops sentences of an older turn and a turn end of an older turn', () => {
    player.seek(startOf('b3.u2') + 1000);
    player.play();
    expect(player.beginAnswer({ turn: 2 })).toBe(true);
    expect(player.appendUtt(say('live.t2', 1000), 2)).toBe(true);
    // the student asks again: a new turn
    expect(player.beginAnswer({ turn: 3 })).toBe(true);
    expect(player.appendUtt(say('live.t2b', 1000), 2)).toBe(false); // late sentence of the interrupted answer
    player.endAnswer(null, 2); // late turn end of turn 2: ignored
    expect(player.appendUtt(say('live.t3', 1000), 3)).toBe(true);
    expect(player.beginAnswer({ turn: 1 })).toBe(false);
    step(UTT_GAP + 10);
    expect(player.position().utt).toBe('live.t3');
    step(1000 + ANSWER_TAIL_MS);
    expect(player.state).toBe('answering'); // turn 3 has not ended
    player.endAnswer(null, 3);
    step(ANSWER_TAIL_MS);
    expect(player.state).toBe('playing');
    expect(player.time).toBe(startOf('b3.u2'));
    expect(player.appendUtt(say('live.t3late', 1000), 3)).toBe(false); // no answer active: never starts one
    expect(player.state).toBe('playing');
  });

  it('a server without turns still works (turn absent)', () => {
    player.seek(startOf('b3.u2'));
    player.play();
    player.beginAnswer();
    expect(player.appendUtt(say('live.x', 500))).toBe(true);
    player.endAnswer(null);
    expect(player.appendUtt(say('live.y', 500))).toBe(false); // after turn.end
    step(500 + ANSWER_TAIL_MS);
    expect(player.state).toBe('playing');
  });
});

describe('Player v0.6: speed', () => {
  it('switches packages keeping the sentence and its share; refuses another lesson', async () => {
    expect(SPEEDS).toEqual([1, 1.25, 1.5]);
    const pl = new Player({ board, clock });
    const base = withPolls();
    await pl.load(base, '/x/');
    expect(pl.speed).toBe(1);
    const e1 = pl.track.entries.find((e) => e.utt.id === 'b2.u3')!;
    pl.seek(e1.start + 0.4 * e1.utt.dur);
    pl.play();
    const f = faster(base, 1.25);
    expect(pl.setSpeed(f)).toBe(true);
    expect(pl.speed).toBe(1.25);
    const e2 = pl.track.entries.find((e) => e.utt.id === 'b2.u3')!;
    expect(e2.utt.dur).toBe(Math.round(e1.utt.dur / 1.25));
    expect(pl.time).toBeCloseTo(e2.start + 0.4 * e2.utt.dur, 6);
    expect(pl.state).toBe('playing');
    expect(pl.setSpeed({ ...f, id: 'other' })).toBe(false);
  });

  it('keeps a poll being waited on, what it played, and a live answer', async () => {
    const pl = new Player({ board, clock });
    const base = withPolls();
    await pl.load(base, '/x/');
    const ask = pl.track.entries.find((e) => e.utt.id === 'poll.k1.ask.u1')!;
    pl.seek(ask.start);
    pl.play();
    clock.advance(2500);
    pl.render();
    pl.pollResult({ poll: 'k1', outcome: 'wrong', play: 'hint' });
    clock.advance(UTT_GAP + 1500 + 10);
    pl.render();
    expect(pl.state).toBe('polling');
    pl.setSpeed(faster(base, 1.5));
    expect(pl.state).toBe('polling');
    const hint = pl.track.entries.find((e) => e.utt.id === 'poll.k1.hint.u1')!;
    expect(hint.utt.dur).toBe(1000); // the 1.5x hint
    expect(pl.time).toBe(hint.end);
    expect(pl.track.polls[0]!.at).toBe(hint.end);
    // a live answer over the lesson: its resume point moves with the package
    pl.pollResult({ poll: 'k1', outcome: 'right', play: 'right', utts: [say('poll.k1.right.u1', 800)] });
    clock.advance(5000);
    pl.render();
    const b3 = pl.track.entries.find((e) => e.utt.id === 'b3.u1')!;
    pl.seek(b3.start + 3000);
    pl.play();
    pl.beginAnswer();
    pl.appendUtt(say('live.s', 600));
    pl.setSpeed(base);
    expect(pl.state).toBe('answering');
    pl.endAnswer();
    clock.advance(UTT_GAP + 600 + ANSWER_TAIL_MS);
    pl.render();
    expect(pl.time).toBe(pl.track.entries.find((e) => e.utt.id === 'b3.u1')!.start);
  });
});

describe('Player v0.6: stanzas arriving while playing', () => {
  it('waits at the end of what is ready, then goes on into the new stanzas', async () => {
    const full = withPolls();
    const part = structuredClone(full);
    part.stanzas = part.stanzas.slice(0, 1);
    const pl = new Player({ board, clock });
    await pl.load(part, '/x/', { more: true });
    pl.play();
    clock.advance(pl.duration + 3000);
    pl.render();
    expect(pl.time).toBe(pl.duration);
    expect(pl.state).toBe('playing'); // not ended: more is coming
    const end1 = pl.duration;
    const two = structuredClone(full);
    two.stanzas = two.stanzas.slice(0, 2);
    expect(pl.extend(two, { more: true })).toBe(true);
    expect(pl.track.entries.find((e) => e.utt.id === 'b1.u2')!.end).toBe(end1); // what was there keeps its times
    clock.advance(STANZA_GAP + 100);
    pl.render();
    expect(pl.position().utt).toBe('b2.u1');
    // the poll after b2 came with it and is asked
    clock.advance(40000);
    pl.render();
    expect(pl.position()).toMatchObject({ state: 'polling', poll: 'k1' });
    pl.pollResult({ poll: 'k1', outcome: 'skipped', play: 'none' });
    clock.advance(10);
    pl.render();
    expect(pl.time).toBe(pl.duration);
    expect(pl.state).toBe('playing');
    pl.extend(full, { more: false });
    clock.advance(pl.duration);
    pl.render();
    expect(pl.position()).toMatchObject({ state: 'polling', poll: 'k2' });
    pl.pollResult({ poll: 'k2', outcome: 'skipped', play: 'none' });
    clock.advance(pl.duration);
    pl.render();
    expect(pl.state).toBe('ended');
    expect(pl.extend({ ...full, id: 'x' })).toBe(false);
  });
});

describe('Player v0.6: FrameCadence', () => {
  it('draws the board for the moment the frame reaches the screen; positions never include the lead', async () => {
    let perf = 0;
    const samples: number[] = [];
    let restarts = 0;
    const cadence: FrameCadencePort = { period: 16, sample: (ts) => (samples.push(ts), 16), restart: () => restarts++ };
    const pl = new Player({ board, clock, cadence, perfNow: () => perf });
    await pl.load(lesson, '/x/');
    const t = startOf('b2.u4') + 4190 + 1800;
    pl.seek(t);
    pl.play();
    perf = 1004; // the frame began at 1000: it shows at 1016, 12 ms from now
    pl.render(1000);
    const ahead = board.innerHTML;
    expect(pl.position().time).toBe(t);
    pl.render(); // no frame timestamp: no lead
    const plain = board.innerHTML;
    expect(plain).not.toBe(ahead);
    pl.seek(t + 12);
    pl.play();
    pl.render();
    expect(board.innerHTML).toBe(ahead);
    // late frame: no negative lead; stopped clock: no lead
    pl.seek(t);
    pl.play();
    perf = 1100;
    pl.render(1000);
    expect(board.innerHTML).toBe(plain);
    pl.pause();
    perf = 1004;
    pl.render(1000);
    expect(board.innerHTML).toBe(plain);
    expect(restarts).toBeGreaterThan(0);
  });
});

describe('Player v0.6: sync offset (integration of WP6-E and WP6-J)', () => {
  it('draws the board syncMs ahead while playing; the position (pos.ms) never includes it', async () => {
    document.body.innerHTML = '<div id="own"></div>';
    board = document.getElementById('own')!;
    const pl = new Player({ board, clock, cadence: null });
    await pl.load(lesson, '/x/');
    const t = startOf('b2.u4') + 4190 + 1800;
    pl.seek(t);
    pl.play();
    clock.syncMs = 200;
    pl.render();
    const shifted = board.innerHTML;
    expect(pl.position().time).toBe(t);
    clock.syncMs = 0;
    pl.seek(t + 200);
    pl.play();
    pl.render();
    expect(board.innerHTML).toBe(shifted);
    // stopped: no offset
    pl.pause();
    pl.seek(t);
    pl.render();
    const still = board.innerHTML;
    clock.syncMs = 200;
    pl.render();
    expect(board.innerHTML).toBe(still);
  });

  it('uses a FrameCadence by default', () => {
    const pl = new Player({ board, clock });
    expect((pl as unknown as { cadence: unknown }).cadence).not.toBeNull();
  });
});
