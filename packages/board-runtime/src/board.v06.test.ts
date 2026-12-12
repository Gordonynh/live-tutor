// @vitest-environment jsdom
// v0.6 handwriting on the board (WP6-G): the sweep mask and its front, the pen tip (stateless, flying between
// ops), swap / wipe / page, the screen-reader list, the theme, reduced motion, following, inline marks in
// unit time and the choice card.
import { beforeEach, describe, expect, it } from 'vitest';
import type { Lesson, Op, Utt } from '@lt/contracts';
import { BoardView } from './board';
import { collectItems, estimateMeasurer } from './layout';
import { PEN } from './pen';
import { LIGHT_THEME } from './theme';

type OpIn = Op extends infer O ? (O extends Op ? Omit<O, 'id' | 'at' | 't' | 'dur'> & { dur?: number } : never) : never;
const utt = (id: string, ops: OpIn[]): Utt =>
  ({ id, say: '……', audio: null, dur: 9000, timing: 'interp', times: [], ops: ops.map((o, i) => ({ id: `${id}.${i + 1}`, at: 0, t: 1000 * i, dur: 900, ...o }) as Op) }) as unknown as Utt;
const lesson = (stanzas: Utt[][]): Lesson =>
  ({ v: 1, id: 't', title: 't', column_w: 560, warnings: [], materials: {}, figs: {}, stanzas: stanzas.map((utts, i) => ({ id: `b${i + 1}`, title: `段${i + 1}`, utts })), qas: [], tier: 'general' }) as unknown as Lesson;
const tx = (s: string, mark?: 'ring') => ({ t: 'text' as const, s, ...(mark ? { mark } : {}) });
const mx = (s: string) => ({ t: 'math' as const, s });

const L = lesson([
  [
    utt('b1.u1', [
      { k: 'text', role: 'derive', tag: 'k1', runs: [tx('已知 a=1，求 b 的值')] },
      { k: 'math', tex: 'x^2-3x+2=0', tag: 'm1' },
      { k: 'text', role: 'conclusion', runs: [tx('所以 '), mx('x=1')] },
    ]),
  ],
  [
    utt('b2.u1', [
      { k: 'swap', tag: 'k1', runs: [tx('改写：已知 a=2')], dur: 800 },
      { k: 'wipe', tag: 'm1', dur: 300 },
      { k: 'page', dur: 400 },
      { k: 'text', role: 'derive', runs: [tx('新的一页')] },
    ]),
  ],
]);
const ids = L.stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops.map((o) => o.id)));
const utts = (l: Lesson): Utt[] => l.stanzas.flatMap((s) => s.utts);

let root: HTMLElement;
const view = (l: Lesson = L, opts: Partial<ConstructorParameters<typeof BoardView>[1]> = {}): BoardView => {
  const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: false, ...opts });
  v.setLesson(l, collectItems(utts(l)));
  return v;
};
/** Progress of every op: those listed, the ones before the first listed are done, the rest 0. */
const at = (set: Record<string, number>, done: string[] = []) => (id: string): number => set[id] ?? (done.includes(id) ? 1 : 0);
const block = (id: string) => root.querySelector<HTMLElement>(`[data-id="${id}"]`)!;
const sweep = (id: string) => block(id).querySelector<SVGPathElement>('[data-sweep="0"]')!;

beforeEach(() => {
  document.body.innerHTML = '<div id="b"></div><div data-lt-cover style="height:40px"></div>';
  root = document.getElementById('b')!;
});

describe('sweep mask', () => {
  it('masks a line while it is written and drops the mask once it is', () => {
    const v = view();
    v.render(at({ 'b1.u1.1': 0.4 }), new Map(), []);
    const ink = block('b1.u1.1').querySelector('[data-ink]')!;
    expect(ink.getAttribute('mask')).toMatch(/^url\(#ltc\d+-m\)$/);
    const off = Number(sweep('b1.u1.1').getAttribute('stroke-dashoffset'));
    const total = Number(sweep('b1.u1.1').getAttribute('stroke-dasharray')!.split(' ')[0]);
    expect(off).toBeGreaterThan(0);
    expect(off).toBeLessThan(total);
    expect(Number(block('b1.u1.1').querySelector('[data-front="0"]')!.getAttribute('width'))).toBeGreaterThan(0);
    v.render(at({ 'b1.u1.1': 1 }), new Map(), []);
    expect(ink.hasAttribute('mask')).toBe(false);
    expect(block('b1.u1.1').querySelectorAll(':scope > svg tspan[fill-opacity="0"]')).toHaveLength(0);
  });

  it('moves the front only to the right and uncovers characters unit by unit', () => {
    const v = view();
    let [front, off, shown] = [-Infinity, Infinity, -1];
    for (let k = 1; k < 20; k++) {
      v.render(at({ 'b1.u1.1': k / 20 }), new Map(), []);
      const f = Number(block('b1.u1.1').querySelector('[data-front="0"]')!.getAttribute('width'));
      const o = Number(sweep('b1.u1.1').getAttribute('stroke-dashoffset'));
      const n = block('b1.u1.1').querySelectorAll(':scope > svg tspan[fill-opacity="1"]').length;
      expect(f).toBeGreaterThanOrEqual(front);
      expect(o).toBeLessThanOrEqual(off);
      expect(n).toBeGreaterThanOrEqual(shown);
      [front, off, shown] = [f, o, n];
    }
    expect(shown).toBeGreaterThan(0);
  });

  it('is a function of progress: seeking back gives the same DOM', () => {
    const v = view();
    v.render(at({ 'b1.u1.2': 0.3 }, ['b1.u1.1']), new Map(), []);
    const mid = root.innerHTML;
    v.render(at({ 'b1.u1.3': 0.8 }, ['b1.u1.1', 'b1.u1.2']), new Map(), []);
    v.render(at({ 'b1.u1.2': 0.3 }, ['b1.u1.1']), new Map(), []);
    expect(root.innerHTML).toBe(mid);
  });

  it('writes a formula behind the same front (its clip grows)', () => {
    const v = view();
    const clip = () => Number(block('b1.u1.2').querySelector('clipPath rect[data-clip]')!.getAttribute('width'));
    v.render(at({ 'b1.u1.2': 0.2 }, ['b1.u1.1']), new Map(), []);
    const a = clip();
    v.render(at({ 'b1.u1.2': 0.7 }, ['b1.u1.1']), new Map(), []);
    expect(clip()).toBeGreaterThan(a);
  });
});

describe('pen tip', () => {
  it('rides on the line being written, the same for the same progress', () => {
    const v = view();
    v.render(at({ 'b1.u1.1': 0.4 }), new Map(), []);
    const pen = v.pen()!;
    expect(pen).toMatchObject({ id: 'b1.u1.1', block: 'b1.u1.1', phase: 'write', alpha: 1 });
    expect(root.querySelector<HTMLElement>('.lt-pen')!.style.display).toBe('block');
    v.render(at({ 'b1.u1.1': 0.7 }), new Map(), []);
    expect(v.pen()!.x).toBeGreaterThan(pen.x);
    v.render(at({ 'b1.u1.1': 0.4 }), new Map(), []);
    expect(v.pen()).toEqual(pen);
  });

  it('flies from the end of the previous op onto the next one, lifted and lighter', () => {
    const v = view();
    v.render(at({ 'b1.u1.2': 0.01 }, ['b1.u1.1']), new Map(), []);
    const fly = v.pen()!;
    expect(fly.phase).toBe('fly');
    expect(fly.alpha).toBe(PEN.flyAlpha);
    expect(root.querySelector<HTMLElement>('.lt-pen')!.style.opacity).toBe(String(PEN.flyAlpha));
    v.render(at({ 'b1.u1.2': 0.5 }, ['b1.u1.1']), new Map(), []);
    expect(v.pen()!.phase).toBe('write');
  });

  it('rests between two ops of a sentence and hides when nothing is being written', () => {
    const v = view();
    v.render(at({}, ['b1.u1.1']), new Map(), []);
    expect(v.pen()).toMatchObject({ id: 'b1.u1.1', phase: 'rest' });
    v.render(at({}, ids.slice(0, 3)), new Map(), []);
    expect(v.pen()).toBeNull();
    expect(root.querySelector<HTMLElement>('.lt-pen')!.style.display).toBe('none');
    v.render(() => 0, new Map(), []);
    expect(v.pen()).toBeNull();
  });
});

describe('reduced motion', () => {
  it('shows a started block whole, without mask or pen', () => {
    const v = view(L, { reducedMotion: true });
    v.render(at({ 'b1.u1.1': 0.1 }), new Map(), []);
    expect(block('b1.u1.1').querySelectorAll(':scope > svg tspan[fill-opacity="0"]')).toHaveLength(0);
    expect(block('b1.u1.1').querySelector('[data-ink]')!.hasAttribute('mask')).toBe(false);
    expect(v.pen()).toBeNull();
    expect(root.querySelector<HTMLElement>('.lt-pen')!.style.display).toBe('none');
  });
});

describe('swap, wipe and page', () => {
  const first = ids.slice(0, 3);

  it('rewrites a block: the old content fades in 120 ms while the new one is written over it', () => {
    const v = view();
    const old = () => block('b1.u1.1').querySelector<SVGSVGElement>(':scope > svg')!.style.opacity;
    const layer = () => root.querySelector<HTMLElement>('.lt-swap')!;
    v.render(at({ 'b2.u1.1': 0 }, first), new Map(), []);
    expect(old()).toBe('');
    expect(layer().style.display).toBe('none');
    v.render(at({ 'b2.u1.1': 0.05 }, first), new Map(), []); // 40 ms into 800
    expect(Number(old())).toBeCloseTo(1 - 40 / 120, 2);
    expect(layer().style.display).toBe('block');
    expect(v.pen()).toMatchObject({ id: 'b2.u1.1', block: 'b1.u1.1' });
    v.render(at({ 'b2.u1.1': 0.5 }, first), new Map(), []);
    expect(old()).toBe('0');
    // seeking back before the swap brings the old content back
    v.render(at({}, first), new Map(), []);
    expect(old()).toBe('');
    expect(layer().style.display).toBe('none');
  });

  it('wipes a block out and keeps its room', () => {
    const v = view();
    v.render(at({ 'b2.u1.2': 0.5 }, [...first, 'b2.u1.1']), new Map(), []);
    expect(block('b1.u1.2').style.opacity).toBe('0.5');
    v.render(at({ 'b2.u1.2': 1 }, [...first, 'b2.u1.1']), new Map(), []);
    expect(block('b1.u1.2').style.visibility).toBe('hidden');
    expect(block('b1.u1.2').style.display).toBe('block');
  });

  it('starts a new column at a page op: the old one stays on the canvas to its left; seeking back hides the new one', () => {
    const v = view();
    const done = [...first, 'b2.u1.1', 'b2.u1.2'];
    const col = (n: number) => root.querySelector<HTMLElement>(`.lt-page[data-page="${n}"]`)!;
    v.render(at({ 'b2.u1.3': 0.5 }, done), new Map(), []);
    // v0.8 canvas: nothing slides; both columns are on the board, column 1 one column to the right
    expect(block('b1.u1.1').style.transform).toBe('');
    expect(block('b1.u1.1').style.display).toBe('block');
    expect(col(1).style.display).toBe('block');
    expect(col(1).style.left).toBe('608px');
    v.render(at({ 'b2.u1.4': 0.5 }, [...done, 'b2.u1.3']), new Map(), []);
    expect(block('b1.u1.1').style.display).toBe('block');
    expect(block('b2.u1.4').style.display).toBe('block');
    expect(v.camera()).toMatchObject({ column: 1, columns: 2, focus: 'block:b2.u1.4' });
    v.render(at({}, first), new Map(), []);
    expect(col(1).style.display).toBe('none');
    expect(v.camera().column).toBe(0);
  });
});

describe('screen reader, theme, following', () => {
  it('lists every fully written block, formulas read as 公式 and their LaTeX', () => {
    const v = view();
    v.render(at({ 'b1.u1.2': 0.5 }, ['b1.u1.1']), new Map(), []);
    const sr = root.querySelector('ol.lt-sr')!;
    expect(sr.getAttribute('aria-live')).toBe('polite');
    expect([...sr.children].map((li) => li.textContent)).toEqual(['已知 a=1，求 b 的值']);
    v.render(at({}, ids.slice(0, 3)), new Map(), []);
    expect([...sr.children].map((li) => li.textContent)).toEqual(['已知 a=1，求 b 的值', '公式 x^2-3x+2=0', '所以 公式 x=1']);
  });

  it('sets the theme as CSS custom properties and draws in its colours', () => {
    view(L, { theme: { red: '#ff0000' } }).render(() => 1, new Map(), []);
    expect(root.style.getPropertyValue('--lt-ink')).toBe(LIGHT_THEME.ink);
    expect(root.style.getPropertyValue('--lt-red')).toBe('#ff0000');
    expect(block('b1.u1.3').querySelector('text')!.getAttribute('fill')).toBe('#ff0000');
  });

  it('stops following when the user scrolls and resumes on the button', () => {
    const v = view();
    expect(v.tracking).toBe(true);
    const wheel = new Event('wheel', { cancelable: true });
    Object.defineProperty(wheel, 'deltaY', { value: 40 });
    root.dispatchEvent(wheel);
    expect(v.tracking).toBe(false);
    const btn = root.querySelector<HTMLButtonElement>('.lt-follow')!;
    expect(btn.style.display).toBe('inline-flex');
    btn.click();
    expect(v.tracking).toBe(true);
    expect(btn.style.display).toBe('none');
  });
});

describe('inline marks and the choice card', () => {
  it('draws a ring one unit after the unit it ends on', () => {
    const l = lesson([[utt('b1.u1', [{ k: 'text', role: 'derive', runs: [tx('前面 '), tx('第十项', 'ring'), tx(' 后面还有很多字')] }])]]);
    const v = view(l);
    const ring = () => block('b1.u1.1').querySelector('[data-over] path');
    v.render(at({ 'b1.u1.1': 0.3 }), new Map(), []);
    expect(ring()).toBeNull();
    v.render(at({ 'b1.u1.1': 1 }), new Map(), []);
    expect(ring()).not.toBeNull();
  });

  it('writes the question of a choice card first, then its options one by one', () => {
    const l = lesson([[utt('poll.k1.ask.u1', [{ k: 'poll', poll: 'k1', stem: [tx('解集是？')], opts: [{ letter: 'A', tex: '(1,3)', spoken: '一到三' }, { letter: 'B', tex: '(-1,4)', spoken: '负一到四' }] }])]]);
    const v = view(l);
    const card = () => block('poll.k1.ask.u1.1');
    v.render(at({ 'poll.k1.ask.u1.1': 0.3 }), new Map(), []);
    expect(card().classList.contains('lt-poll')).toBe(true);
    expect(card().querySelector('[data-opt]')).toBeNull();
    v.render(at({ 'poll.k1.ask.u1.1': 0.8 }), new Map(), []);
    expect(card().querySelector('[data-opt="A"]')).not.toBeNull();
    expect(v.pen()).toMatchObject({ id: 'poll.k1.ask.u1.1' });
    v.render(at({ 'poll.k1.ask.u1.1': 1 }), new Map(), []);
    expect(card().querySelectorAll('[data-opt]')).toHaveLength(2);
  });
});
