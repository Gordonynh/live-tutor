// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';
import type { Utt } from '@lt/contracts';
import { FakeClock } from './clock';
import { golden } from './golden';
import { ANSWER_TAIL_MS, Player, type PlayerState } from './player';
import { UTT_GAP } from './timeline';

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
    player.appendUtt(jot); // starts an answer by itself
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
