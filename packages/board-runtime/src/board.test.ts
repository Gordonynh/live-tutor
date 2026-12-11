// @vitest-environment jsdom
// v0.5 general blocks on the board: term cards side by side, emphasis, line marks, vet marks, tab,
// pic, line1d / diagram / calc figures, and the layout of two general-tier lessons (p08 / p09 shapes).
import { beforeEach, describe, expect, it } from 'vitest';
import type { AnyFig, Lesson, Op, Utt } from '@lt/contracts';
import { BoardView, sizeItems } from './board';
import type { FigOp } from './figs';
import { golden } from './golden';
import { collectItems, estimateMeasurer, layoutColumn } from './layout';

type OpIn = Op extends infer O ? (O extends Op ? Omit<O, 'id' | 'at' | 't' | 'dur'> : never) : never;
let n = 0;
const utt = (id: string, ops: OpIn[]): Utt => ({ id, say: '……', audio: null, dur: 4000, timing: 'interp', times: [], ops: ops.map((o, i) => ({ id: `${id}.${i + 1}`, at: 0, t: 400 * i, dur: 300, ...o }) as Op) } as unknown as Utt);
const lesson = (id: string, figs: Record<string, AnyFig>, stanzas: Utt[][], materials: Lesson['materials'] = {}): Lesson =>
  ({ v: 1, id, title: id, column_w: 560, warnings: [], materials, figs, stanzas: stanzas.map((utts, i) => ({ id: `b${i + 1}`, title: `段${i + 1}`, utts })), qas: [], tier: 'general' }) as unknown as Lesson;
const tx = (s: string, mark?: 'stress' | 'shade' | 'rule' | 'ring') => ({ t: 'text' as const, s, ...(mark ? { mark } : {}) });
const mx = (s: string) => ({ t: 'math' as const, s });

/** The shape of p08 (等差数列: calc + tab) with term cards and a line mark the sample does not use. */
const P08 = lesson('p08', { W: { kind: 'calc' } }, [
  [
    utt('b1.u1', [
      { k: 'text', role: 'headline', runs: [tx('等差数列的通项')] },
      { k: 'text', role: 'derive', tag: 'k1', runs: [tx('已知 '), mx('a_1=2'), tx('，'), tx('公差', 'stress'), tx(' '), mx('d=3')], vet: 'ok' },
      { k: 'text', role: 'term', runs: [tx('公差')], gloss: [tx('相邻两项的差')] },
      { k: 'text', role: 'term', runs: [tx('首项')], gloss: [tx('数列的第一项')] },
    ]),
  ],
  [
    utt('b2.u1', [
      { k: 'tab', style: 'table', tag: 't', rows: [[[mx('n')], [mx('1')], [mx('2')], [mx('3')]], [[mx('a_n')], [mx('2')], [mx('5')], [mx('8')]]], vet: 'ok' },
      { k: 'math', tex: 'a_n=a_1+(n-1)d', tag: 'c1', vet: 'ok' },
      { k: 'math', tex: '=3n-1', vet: 'ok' },
    ]),
    utt('b2.u2', [
      { k: 'line.mark', tag: 'c1', c0: 8, c1: 14, style: 'shade', gloss: [tx('注意是 n 减一')] },
      { k: 'text', role: 'derive', runs: [tx('前十项中 '), tx('第十项', 'ring'), tx(' 最大')], vet: 'open', vet_why: 'text' },
      { k: 'text', role: 'conclusion', runs: [tx('所以 '), mx('a_{10}=29')], vet: 'ok' },
    ]),
  ],
]);

/** The shape of p09 (一元二次不等式: calc + line1d, one open line, the problem's figure as a card). */
const P09 = lesson(
  'p09',
  {
    W: { kind: 'calc' },
    N: { kind: 'line1d', window: [-2, 5], ticks: [-2, -1, 0, 1, 2, 3, 4, 5].map((v) => ({ v, tex: String(v) })), sets: { s: [{ lo: -1, hi: 4, lo_open: true, hi_open: true, lo_tex: '-1', hi_tex: '4' }] }, pts: {} },
  },
  [
    [utt('b1.u1', [{ k: 'pic', material: 'D1', page: 0, quad: [0.1, 0.5, 0.6, 0.5, 0.6, 0.8, 0.1, 0.8], src: 'q1.fig1' }])],
    [
      utt('b2.u1', [
        { k: 'math', tex: 'x^2-3x-4<0', tag: 'c1', vet: 'ok' },
        { k: 'math', tex: '(x+1)(x-4)<0', vet: 'ok' },
        { k: 'fig.show', fig: 'N', ents: ['axis', 'set(s)'], vet: 'ok' },
        { k: 'text', role: 'remark', runs: [tx('两根之间的部分小于零')], vet: 'open', vet_why: 'text' },
        { k: 'text', role: 'conclusion', runs: [tx('解集为 '), mx('(-1,4)')], vet: 'ok' },
      ]),
    ],
  ],
  { D1: { id: 'd9', kind: 'photo', pages: [{ n: 0, w: 1600, h: 900, img: 'd9.png' }], text: '解不等式' } },
);

const utts = (l: Lesson): Utt[] => l.stanzas.flatMap((s) => s.utts);
const allOps = (l: Lesson): Op[] => utts(l).flatMap((u) => u.ops);
const figOps = (l: Lesson, p = 1): Map<string, (readonly [FigOp, number])[]> => {
  const m = new Map<string, (readonly [FigOp, number])[]>();
  for (const op of allOps(l)) if ('fig' in op) (m.get(op.fig) ?? m.set(op.fig, []).get(op.fig)!).push([op as FigOp, p]);
  return m;
};

let root: HTMLElement;
const view = (l: Lesson): BoardView => {
  const v = new BoardView(root, { measurer: estimateMeasurer, picUrl: (alias, mat, page) => `/m/${mat.id}/${page.img}` });
  v.setLesson(l, collectItems(utts(l)));
  return v;
};
const shown = (sel: string) => [...root.querySelectorAll<HTMLElement>(sel)].filter((e) => e.style.display !== 'none');

beforeEach(() => {
  document.body.innerHTML = '<div id="b"></div>';
  root = document.getElementById('b')!;
  n = 0;
  void n;
});

describe('the compiled general-tier samples p08 / p09', () => {
  // the compiled samples (fixtures/tools/build_golden_v05.py: real compiler, kernel and vet, silent bake)
  for (const id of ['p08', 'p09'] as const) {
    it(`lays out ${id} (snapshot) and draws every vet mark it carries`, () => {
      const l = golden(id);
      expect(l.tier).toBe('general');
      const layout = layoutColumn(sizeItems(l, collectItems(utts(l))), estimateMeasurer);
      expect(layout.blocks.some((b) => b.fig === 'W')).toBe(false); // calc takes no block
      const digest = layout.blocks.map((b) => ({
        id: b.id, kind: b.kind, role: b.role, y: Math.round(b.y * 10) / 10, h: Math.round(b.h * 10) / 10, vet: b.vet,
        frags: b.lines.map((ln) => ln.frags.map((f) => `${f.kind}:${f.s}${f.mark ? `[${f.mark}]` : ''}@${Math.round(f.x)}+${Math.round(f.w)}`).join(' ')),
      }));
      expect(digest).toMatchSnapshot(`compiled ${id}`);
      view(l).render(() => 1, figOps(l), []);
      const marked = allOps(l).filter((op) => 'vet' in op && op.vet);
      const want = { ok: marked.filter((op) => op.vet === 'ok').length, open: marked.filter((op) => op.vet === 'open').length };
      expect(want.ok).toBeGreaterThan(0);
      expect(shown('[data-vet="ok"]')).toHaveLength(want.ok);
      expect(shown('[data-vet="open"]')).toHaveLength(want.open);
    });
  }
  it('p09 has exactly one open line, the deliberate one, and its number line', () => {
    const l = golden('p09');
    const open = allOps(l).filter((op) => 'vet' in op && op.vet === 'open');
    expect(open).toHaveLength(1);
    expect(Object.values(l.figs).some((f) => f.kind === 'line1d')).toBe(true);
  });
});

describe('general blocks on the board', () => {
  it('lays out p08 / p09 (snapshot): calc takes no block, term cards share a row', () => {
    for (const l of [P08, P09]) {
      const layout = layoutColumn(sizeItems(l, collectItems(utts(l))), estimateMeasurer);
      expect(layout.blocks.some((b) => b.fig === 'W')).toBe(false);
      const digest = layout.blocks.map((b) => ({
        id: b.id, kind: b.kind, role: b.role, y: Math.round(b.y * 10) / 10, h: Math.round(b.h * 10) / 10, vet: b.vet, row: b.row, card: b.card,
        glosses: b.glosses?.map((x) => [x.op, Math.round(x.x), Math.round(x.y)]),
        frags: b.lines.map((ln) => ln.frags.map((f) => `${f.kind}:${f.s}${f.mark ? `[${f.mark}]` : ''}@${Math.round(f.x)}+${Math.round(f.w)}`).join(' ')),
      }));
      expect(digest).toMatchSnapshot(l.id);
    }
    const p08 = layoutColumn(sizeItems(P08, collectItems(utts(P08))), estimateMeasurer).blocks;
    const cards = p08.filter((b) => b.role === 'term');
    expect(cards).toHaveLength(2);
    expect(cards[0]!.y).toBe(cards[1]!.y);
    expect(cards[1]!.card!.x).toBeGreaterThan(cards[0]!.card!.x + cards[0]!.card!.w);
    expect(cards[1]!.row).toBe(cards[0]!.id);
  });

  it('draws the whole of p08: cards in one row, a tab, emphasis, the mark with its comment, vet marks', () => {
    view(P08).render(() => 1, figOps(P08), []);
    expect(shown('.lt-row')).toHaveLength(1);
    expect(root.querySelector('.lt-row')!.children).toHaveLength(2);
    expect(root.querySelectorAll('.lt-role-term [data-card]')).toHaveLength(2);
    expect(shown('.lt-tab')).toHaveLength(1);
    expect(root.querySelectorAll('.lt-tab [data-cell]')).toHaveLength(8);
    // stress: 公差 in the accent colour
    expect(root.querySelector('[data-id="b1.u1.2"] text[fill="#1c6fd1"]')!.textContent).toBe('公差');
    // the ring of 第十项 and the shade of the mark on #c1, with its comment
    expect(root.querySelector('[data-id="b2.u2.2"] [data-over] path')).not.toBeNull();
    const c1 = root.querySelector('[data-id="b2.u1.2"]')!;
    expect(c1.querySelector('[data-under] path[stroke="#ffd43b"]')).not.toBeNull();
    expect(c1.querySelector('[data-gloss]')!.textContent).toBe('注意是 n 减一');
    // vet marks: ok on every checked block, one open with its reason
    expect(root.querySelectorAll('[data-vet="ok"]')).toHaveLength(5);
    const open = root.querySelectorAll('[data-vet="open"]');
    expect(open).toHaveLength(1);
    expect(open[0]!.querySelector('title')!.textContent).toBe('未核验：文字推理，无法机检');
  });

  it('shows vet marks only once a block is written, and a line mark only in its own time', () => {
    const v = view(P08);
    const markId = 'b2.u2.1';
    v.render((id) => (id === 'b2.u1.2' ? 0.5 : id === markId ? 0 : 0), figOps(P08), []);
    const c1 = root.querySelector('[data-id="b2.u1.2"]')!;
    expect(c1.querySelector('[data-vet]')).toBeNull();
    expect(c1.querySelector('[data-under] path')).toBeNull();
    v.render((id) => (id === 'b2.u1.2' ? 1 : id === markId ? 0.5 : 0), figOps(P08), []);
    expect(c1.querySelector('[data-vet="ok"]')).not.toBeNull();
    expect(c1.querySelector('[data-under] path')!.getAttribute('stroke-dashoffset')).not.toBe('0');
    v.render(() => 0, new Map(), []);
    expect(shown('.lt-block')).toHaveLength(0);
    expect(shown('.lt-row')).toHaveLength(0);
  });

  it('draws p09: the picture card from the material page, the number line with its vet mark', () => {
    view(P09).render(() => 1, figOps(P09), []);
    const img = root.querySelector('.lt-pic image')!;
    expect(img.getAttribute('href')).toBe('/m/d9/d9.png');
    expect(root.querySelector('.lt-pic svg svg')!.getAttribute('viewBox')).toBe('160 450 800 270');
    expect(shown('.lt-fig-line1d')).toHaveLength(1);
    expect(root.querySelector('.lt-fig-line1d [data-vet="ok"]')).not.toBeNull();
    expect(root.querySelectorAll('.lt-fig-line1d [data-end="open"]')).toHaveLength(2);
    expect(root.querySelectorAll('.lt-fig-calc')).toHaveLength(0);
  });

  it('skips a picture whose material page is missing', () => {
    const broken = { ...P09, materials: {} } as Lesson;
    view(broken).render(() => 1, figOps(broken), []);
    expect(root.querySelectorAll('.lt-pic')).toHaveLength(0);
  });

  it('lets a live answer mark a block of the lesson and write a quoted question and a tab', () => {
    const v = view(P08);
    const live: (readonly [Op, number])[] = [
      [{ id: 'live1.u1.1', at: 0, t: 0, dur: 300, k: 'text', role: 'quote', runs: [tx('为什么是 n 减一？')] } as Op, 1],
      [{ id: 'live1.u1.2', at: 0, t: 0, dur: 300, k: 'line.mark', tag: 'k1', c0: 9, c1: 11, style: 'ring' } as Op, 0.6],
      [{ id: 'live1.u1.3', at: 0, t: 0, dur: 300, k: 'tab', style: 'pair', rows: [[[tx('甲')], [tx('乙')]]] } as Op, 1],
    ];
    v.render(() => 1, figOps(P08), live);
    const k1 = root.querySelector('[data-id="b1.u1.2"]')!;
    expect(k1.querySelectorAll('[data-over] > path').length).toBeGreaterThan(0);
    expect(root.querySelector('.lt-live .lt-role-quote [data-quote]')).not.toBeNull();
    expect(root.querySelector('.lt-live .lt-tab-pair')).not.toBeNull();
    // the answer is over: its mark goes
    v.render(() => 1, figOps(P08), []);
    expect(k1.querySelectorAll('[data-over] > path')).toHaveLength(0);
  });
});
