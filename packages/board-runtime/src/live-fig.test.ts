// @vitest-environment jsdom
// v1.1 WP11-6 (docs/V11-ARCH.md §6.2–§6.5, §7, §10.2): figures drawn in a live answer — `live.fig` on the player
// (per turn, replaced whole, gone with the answer), additions merged into a lesson figure without moving what was there,
// a new figure placed in the answer box in op order, the camera on the lesson figure the answer draws on, reduced
// motion, the board as never answered once the answer is over, and the static board the chat keeps.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AnyFig, Fig, Op, PlaneAdd, PlaneFig, PlaneItem, SolidAdd, Utt } from '@lt/contracts';
import { FakeClock } from './clock';
import { figState, figSvg, type FigOp } from './fig3d';
import { figRenderer } from './figs';
import { plane2dSvg } from './figs/plane2d';
import { mergeFig } from './figs/registry';
import { golden, goldenSolid } from './golden';
import { ANSWER_TAIL_MS, Player } from './player';

const lesson = golden('p01');
const F = goldenSolid('p01');
const item = (kind: PlaneItem['kind'], pts: string[], extra: Partial<PlaneItem> = {}): PlaneItem => ({ kind, pts, path: [], r: null, right: false, label: null, at: null, side: null, ...extra });
/** the new figure of the answers below: the face PBC laid flat (a plane2d of three points) */
const Y: PlaneFig = {
  kind: 'plane2d',
  w: 300,
  h: 220,
  scale: 60,
  window: { x0: -0.5, x1: 4.5, y0: -0.5, y1: 3.17 },
  axes: false,
  xticks: [],
  yticks: [],
  pts: {
    B: { x: 30, y: 30, tex: 'B', side: 'sw', xtex: '0', ytex: '0' },
    C: { x: 270, y: 30, tex: 'C', side: 'se', xtex: '4', ytex: '0' },
    P: { x: 150, y: 190, tex: 'P', side: 'n', xtex: '2', ytex: '\\frac{8}{3}' },
  },
  items: { PBC: item('poly', ['P', 'B', 'C']), PB: item('seg', ['P', 'B']) },
};
/** what an answer adds to F: Q, the midpoint of PC, and the segment OQ */
const ADD: SolidAdd = { kind: 'solid3d', pts: { Q: [1, 1, 1] }, segs: { OQ: ['O', 'Q'] } };

let n = 0;
const op = (k: string, extra: Record<string, unknown>, t = 0, dur = 400): Op => ({ id: `live.${++n}`, at: 0, t, dur, k, ...extra }) as unknown as Op;
const text = (s: string, t = 0): Op => op('text', { role: 'remark', runs: [{ t: 'text', s }] }, t);
const utt = (id: string, ops: Op[], dur = 2000): Utt => ({ id, say: '看图', audio: null, dur, timing: 'interp', times: [], ops: ops.map((o) => ({ ...o, id: `${id}.${o.id}` })) });
const box = { w: 560, h: 316, dyaw: 0, dpitch: 0 };
const mainFigOps = (fig: string): [FigOp, number][] =>
  lesson.stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops.filter((o): o is FigOp => 'fig' in o && o.fig === fig && o.k !== 'fig.grid').map((o) => [o, 1] as [FigOp, number])));

describe('merging what an answer added into a lesson figure', () => {
  it('solid3d: with the lesson figure as fitFrom, what was there draws byte for byte as before', () => {
    const merged = mergeFig(F, ADD) as Fig;
    expect(Object.keys(merged.pts)).toEqual([...Object.keys(F.pts), 'Q']);
    expect(merged.camera).toBe(F.camera);
    const ops = mainFigOps('F'); // the whole lesson: body, segments, marks, measurements
    const before = figSvg(F, figState(F, ops), box);
    expect(figSvg(merged, figState(merged, ops), { ...box, fitFrom: F })).toBe(before);
    // without fitFrom the extra point would rescale the figure: the reason for fitFrom
    const drift = figSvg({ ...merged, pts: { ...merged.pts, Q: [1, 1, 1.9] } }, figState(merged, ops), box);
    expect(drift).not.toBe(before);
    // with the new point and segment shown, every line and dot of the lesson is still where it was
    const shown: [FigOp, number][] = [...ops, [op('fig.show', { fig: 'F', ents: ['Q', 'OQ'] }) as FigOp, 1]];
    const after = figSvg(merged, figState(merged, shown), { ...box, fitFrom: F });
    for (const el of before.match(/<line [^>]*>|<circle [^>]*>/g)!) expect(after).toContain(el);
    expect(after.match(/<circle /g)!.length).toBe(before.match(/<circle /g)!.length + 1);
    // the renderer passes fitFrom through
    expect(figRenderer('solid3d')!.svg(merged, ops, { ...box, fitFrom: F })).toBe(before);
  });

  it('plane2d: new points and items after the old ones; values keep their places', () => {
    const add: PlaneAdd = { kind: 'plane2d', pts: { M: { x: 210, y: 110, tex: 'M', side: 'ne', xtex: '3', ytex: '\\frac{4}{3}' }, B: { x: 0, y: 0, tex: 'X', side: 'n', xtex: '0', ytex: '0' } }, items: { BM: item('seg', ['B', 'M']) } };
    const merged = mergeFig(Y, add) as PlaneFig;
    expect(Object.keys(merged.pts)).toEqual(['B', 'C', 'P', 'M']);
    expect(merged.pts.B).toBe(Y.pts.B); // a name the figure has keeps the lesson's value
    expect(Object.keys(merged.items)).toEqual(['PBC', 'PB', 'BM']);
    expect(mergeFig(merged, add)).toEqual(merged); // merging twice changes nothing
    expect(mergeFig(Y, ADD)).toBeNull();
    const ops: [FigOp, number][] = [[op('fig.show', { fig: 'Y', ents: ['all'] }) as FigOp, 1], [op('fig.meas', { fig: 'Y', ents: ['PB'], tex: '2' }) as FigOp, 1]];
    // without merging, plain; merged with fitFrom: the same string (the value beside PB does not move)
    const only = ops.map(([o, p]) => [o.k === 'fig.show' ? { ...o, ents: ['PBC', 'PB', 'B', 'C', 'P'] } : o, p] as [FigOp, number]);
    const before = plane2dSvg(Y, only, { w: 560, h: 220 });
    expect(plane2dSvg(merged, only, { w: 560, h: 220, fitFrom: Y })).toBe(before);
  });
});

describe('Player.addLiveFig', () => {
  let clock: FakeClock;
  let player: Player;
  let board: HTMLElement;
  const startOf = (id: string) => player.track.entries.find((e) => e.utt.id === id)!.start;
  const step = (ms: number) => {
    clock.advance(ms);
    player.render();
  };
  const figSvgOf = () => board.querySelector('.lt-page .lt-fig svg')!.innerHTML;
  const liveIds = () => [...board.querySelectorAll<HTMLElement>('.lt-live > .lt-block')].map((e) => e.dataset.id);
  const snap = () => board.querySelector('.lt-world')!.innerHTML + board.querySelector('.lt-sr')!.innerHTML;

  beforeEach(async () => {
    document.body.innerHTML = '<div id="b"></div><div id="m"></div>';
    board = document.getElementById('b')!;
    const material = document.getElementById('m')!;
    clock = new FakeClock();
    player = new Player({ board, material, clock, cadence: null });
    const loaded = player.load(lesson, '/fixtures/golden/');
    material.querySelector('img')!.dispatchEvent(new Event('load'));
    await loaded;
  });
  afterEach(() => vi.unstubAllGlobals());

  it('takes figures only inside an answer, of its turn or later; drops stale ones; a resend replaces the whole', () => {
    expect(player.addLiveFig({ t: 'live.fig', name: 'Y', fig: Y })).toBe(false); // no answer
    player.seek(startOf('b3.u2'));
    player.play();
    expect(player.beginAnswer({ turn: 3 })).toBe(true);
    expect(player.addLiveFig({ t: 'live.fig', turn: 2, name: 'Y', fig: Y })).toBe(false); // an older turn
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'Y', fig: Y, add: ADD })).toBe(false); // both
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'Y' })).toBe(false); // neither
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'F', fig: Y })).toBe(false); // a new figure with a lesson figure's name
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'G', add: ADD })).toBe(false); // no lesson figure G
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'F', add: { kind: 'plane2d', pts: {}, items: {} } })).toBe(false); // kind
    expect(player.figOf('Y')).toBeUndefined();
    expect(player.figOf('F')).toBe(lesson.figs.F);

    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'Y', fig: Y })).toBe(true);
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'F', add: ADD })).toBe(true);
    expect(player.figOf('Y')).toBe(Y);
    expect(Object.keys((player.figOf('F') as Fig).pts)).toContain('Q');
    // the same (turn, name) again: replaced whole
    const Y2: PlaneFig = { ...Y, h: 200 };
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'Y', fig: Y2 })).toBe(true);
    expect(player.figOf('Y')).toBe(Y2);
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'F', add: { kind: 'solid3d', pts: { R: [1, 0, 1] }, segs: {} } })).toBe(true);
    expect(Object.keys((player.figOf('F') as Fig).pts)).toEqual([...Object.keys(F.pts), 'R']);
    // a later turn's figure moves the turn on; this turn's are stale after that
    expect(player.addLiveFig({ t: 'live.fig', turn: 4, name: 'Y', fig: Y })).toBe(true);
    expect(player.addLiveFig({ t: 'live.fig', turn: 3, name: 'Y', fig: Y2 })).toBe(false);
    // a new question drops them with the answer
    expect(player.beginAnswer({ turn: 5 })).toBe(true);
    expect(player.figOf('Y')).toBeUndefined();
    expect(player.figOf('F')).toBe(lesson.figs.F);
    player.endAnswer(null, 5);
    expect(player.addLiveFig({ t: 'live.fig', turn: 5, name: 'Y', fig: Y })).toBe(false); // the answer has ended
    player.cancelAnswer();
    expect(player.addLiveFig({ t: 'live.fig', turn: 5, name: 'Y', fig: Y })).toBe(false);
  });

  it('draws on the lesson figure and a new figure in the answer box, follows them, then leaves the board as never answered', () => {
    player.seek(startOf('b3.u2'));
    const never = snap();
    const plain = figSvgOf();
    player.play();
    player.beginAnswer({ turn: 1 });
    player.addLiveFig({ t: 'live.fig', turn: 1, name: 'F', add: ADD });
    player.addLiveFig({ t: 'live.fig', turn: 1, name: 'Y', fig: Y });
    // merged but nothing new shown yet: F is drawn exactly as before (its scale does not jump)
    expect(figSvgOf()).toBe(plain);
    const t1 = text('先看这个面', 0);
    const showY = op('fig.show', { fig: 'Y', ents: ['all'] }, 500);
    const t2 = text('再看 OQ', 1000);
    const showF = op('fig.show', { fig: 'F', ents: ['Q', 'OQ'] }, 1500);
    const u1 = utt('live.a', [t1, showY, t2, showF]);
    player.appendUtt(u1, 1);
    const id = (o: Op) => `live.a.${o.id}`;
    step(200); // the first line
    expect(liveIds()).toEqual([id(t1)]);
    expect(player.board.camera().focus).toBe(`live:${id(t1)}`);
    step(500); // Y's first stroke: its block after the line, in op order
    expect(liveIds()).toEqual([id(t1), 'live-fig:Y']);
    const yBlock = board.querySelector<HTMLElement>('[data-id="live-fig:Y"]')!;
    expect(yBlock.className).toBe('lt-block lt-fig lt-fig-plane2d');
    expect(yBlock.style.display).toBe('block');
    expect(player.board.camera().focus).toBe(`live:${id(showY)}`);
    step(500); // the second line goes below the figure
    expect(liveIds()).toEqual([id(t1), 'live-fig:Y', id(t2)]);
    step(700); // OQ on F: the camera goes to F's block
    expect(player.board.camera().focus).toBe(`livefig:fig:F:${id(showF)}`);
    expect(figSvgOf()).not.toBe(plain);
    expect(figSvgOf().match(/<circle /g)!.length).toBe(plain.match(/<circle /g)!.length + 1);
    // the static board for the chat, while the answer lasts
    const b = player.answerBoard(1)!;
    expect(Object.keys(b.figs)).toEqual(['F', 'Y']);
    expect(b.figs.Y).toEqual({ fig: Y, base: null, ops: [u1.ops[1]] });
    expect(b.figs.F!.base).toBe('F');
    expect(Object.keys((b.figs.F!.fig as Fig).pts)).toContain('Q');
    expect(b.figs.F!.ops).toEqual([u1.ops[3]]);
    expect(player.answerBoard(2)).toBeNull();

    player.endAnswer(null, 1);
    step(2000 - 1900 + ANSWER_TAIL_MS); // the answer is over: back to the start of b3.u2
    expect(player.time).toBe(startOf('b3.u2'));
    player.pause();
    expect(snap()).toBe(never);
    expect(liveIds()).toEqual([]);
    expect(player.figOf('F')).toBe(lesson.figs.F);
    // kept after the answer for the chat record (qaCapture reads it at turn.end or after)
    expect(player.answerBoard()).toEqual(b);
    expect(player.answerBoard(1)).toEqual(b);
  });

  it('a new figure placed before the first line goes first; an answer without figures has no board', () => {
    player.seek(startOf('b3.u2'));
    player.play();
    player.beginAnswer({ turn: 1 });
    player.addLiveFig({ t: 'live.fig', turn: 1, name: 'Y', fig: Y });
    const showY = op('fig.show', { fig: 'Y', ents: ['PB'] }, 0);
    const pulse = op('fig.pulse', { fig: 'Y', ents: ['PB'] }, 300);
    const t1 = text('这条边', 600);
    player.appendUtt(utt('live.b', [showY, pulse, t1]), 1);
    step(800);
    expect(liveIds()).toEqual(['live-fig:Y', `live.b.${t1.id}`]);
    player.cancelAnswer();
    expect(liveIds()).toEqual([]);
    expect(player.answerBoard(1)!.figs.Y!.ops.map((o) => o.k)).toEqual(['fig.show', 'fig.pulse']);

    player.play();
    player.beginAnswer({ turn: 2 });
    expect(player.answerBoard()).toBeNull(); // the new answer has drawn nothing
    expect(player.answerBoard(1)!.figs.Y).toBeTruthy(); // the last one's board stays until this one is over
    player.appendUtt(utt('live.c', [text('没有图')]), 2);
    player.endAnswer(null, 2);
    step(5000);
    expect(player.answerBoard()).toBeNull();
    expect(player.answerBoard(1)).toBeNull();
  });

  it('the camera follows an answer op on a lesson figure to the copy of it on the board', () => {
    player.seek(startOf('b3.u2'));
    player.play();
    player.beginAnswer({ turn: 1 });
    const t1 = text('看 BE', 0);
    const pulse = op('fig.pulse', { fig: 'F', ents: ['BE'] }, 600, 800);
    const t2 = text('它垂直于 PC', 1600);
    player.appendUtt(utt('live.d', [t1, pulse, t2]), 1);
    step(300);
    expect(player.board.camera().focus).toBe(`live:live.d.${t1.id}`);
    step(500); // the pulse on F, a lesson figure: no live.fig needed to point at it
    expect(player.board.camera().focus).toBe(`livefig:fig:F:live.d.${pulse.id}`);
    step(1000); // new writing in the answer box: back to the box
    expect(player.board.camera().focus).toBe(`live:live.d.${t2.id}`);
  });

  it('on a board of columns, the camera goes to the copy of the figure on screen (a pinned one when it shows); additions draw in every copy', async () => {
    const run = async (w: number, h: number) => {
      document.body.innerHTML = '<div id="b"></div>';
      board = document.getElementById('b')!;
      Object.defineProperty(board, 'clientWidth', { value: w, configurable: true });
      Object.defineProperty(board, 'clientHeight', { value: h, configurable: true });
      player = new Player({ board, material: null, clock, cadence: null });
      await player.load(lesson, '/fixtures/golden/');
      player.seek(startOf('b4.u2') + 100);
      const copies = () => [...board.querySelectorAll<HTMLElement>('[data-id="fig:F"], [data-id="pin:F:1"]')].map((e) => e.querySelector('svg')!.innerHTML);
      const before = copies();
      player.play();
      player.beginAnswer({ turn: 1 });
      player.addLiveFig({ t: 'live.fig', turn: 1, name: 'F', add: ADD });
      const show = op('fig.show', { fig: 'F', ents: ['Q', 'OQ'] }, 0, 600);
      player.appendUtt(utt('live.f', [text('连接 OQ'), show]), 1);
      step(300);
      const focus = player.board.camera().focus;
      const after = copies();
      player.destroy();
      return { focus, before, after, id: `live.f.${show.id}` };
    };
    const one = await run(700, 600); // one column on screen: the pinned copy at the top of column 1 shows
    expect(one.focus).toBe(`livefig:pin:F:1:${one.id}`);
    expect(one.after).toHaveLength(2);
    one.after.forEach((svg, i) => expect(svg.match(/<circle /g)!.length).toBe(one.before[i]!.match(/<circle /g)!.length + 1));
    const two = await run(1400, 600); // two columns side by side: the copy waits, the camera goes to the figure itself
    expect(two.focus).toBe(`livefig:fig:F:${two.id}`);
  });

  it('under reduced motion a new figure appears whole', async () => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('reduce'), media: q, addEventListener() {}, removeEventListener() {} }));
    document.body.innerHTML = '<div id="b"></div>';
    board = document.getElementById('b')!;
    player = new Player({ board, material: null, clock, cadence: null });
    await player.load(lesson, '/fixtures/golden/');
    const yAt = (ms: number) => {
      step(ms);
      return board.querySelector('[data-id="live-fig:Y"] svg')?.innerHTML ?? '';
    };
    player.seek(startOf('b3.u2'));
    player.play();
    player.beginAnswer({ turn: 1 });
    player.addLiveFig({ t: 'live.fig', turn: 1, name: 'Y', fig: Y });
    const ops = [op('fig.show', { fig: 'Y', ents: ['PB'] }, 0, 600), op('fig.show', { fig: 'Y', ents: ['PBC', 'C'] }, 1200, 600)];
    player.appendUtt(utt('live.e', ops, 2500), 1);
    const early = yAt(100); // a sixth into the first stroke, the second not begun
    expect(early).toContain('data-ent="PBC"'); // the second stroke's entities are there already
    expect(early).toContain('data-ent="C"');
    expect(yAt(2000)).toBe(early); // and nothing more is drawn later
    expect(board.querySelector('.lt-pen')!.getAttribute('style')).toContain('display: none');
  });
});

describe('what the merge must not touch', () => {
  it('kinds that cannot take additions are left alone', () => {
    const plot = golden('p03').figs.G as AnyFig;
    expect(mergeFig(plot, ADD)).toBeNull();
  });
});
