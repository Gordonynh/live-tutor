// @vitest-environment jsdom
// v0.8 pages (WP8-F; V05-ARCH §4.2 「列流、翻页、两列并排」, RENDER §7, §8.4, §8.6, UI §18): the page arrangement of a board
// (`pageGeom`), the pages on screen (`pageWindow`), the golden lessons laid out in pages (snapshots), and the board as a
// canvas (docs/handoff/CANVAS.md): the pages are columns left to right, a pinned copy only where its figure is not beside
// it, the material card left of column 0, the camera following by column, the student's hand stopping it and new content
// bringing it back, 「全图」, a resize, and generated picture cards drawn by `picRenderer()`.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AnyFig, Lesson, Material, Op, Quad, Utt } from '@lt/contracts';
import { BoardView, MAT_CARD, sizeItems } from './board';
import { CAM, CANVAS, laneX } from './camera';
import { layoutDigest } from './digest';
import { quadsBox, textPage } from './material';
import { MaterialView } from './materialView';
import type { FigOp } from './figs';
import { picGenRenderer } from './figs/pic';
import { golden } from './golden';
import { COLUMN_W, PAGE_FOOT, PAGE_GAP, PAGE_MAX_W, TWO_PAGES_W, collectItems, continues, estimateMeasurer, layoutColumn, pageGeom, pageHeight, pageWindow, type BoardItem } from './layout';

// ---------- pure: arrangement and window ----------

describe('pageGeom', () => {
  it('shows two pages side by side from 2 × 560 + 48 px on, one below that', () => {
    expect(TWO_PAGES_W).toBe(2 * COLUMN_W + PAGE_GAP);
    expect(pageGeom(TWO_PAGES_W - 1, 900).cols).toBe(1);
    expect(pageGeom(TWO_PAGES_W, 900)).toMatchObject({ cols: 2, gap: PAGE_GAP, w: COLUMN_W, k: 1 });
    // one page fills the board up to the widest page; two share it
    expect(pageGeom(700, 900)).toMatchObject({ cols: 1, gap: 0, w: 700 });
    expect(pageGeom(1400, 900)).toMatchObject({ cols: 2, w: (1400 - PAGE_GAP) / 2 });
    expect(pageGeom(3000, 900).w).toBe(PAGE_MAX_W);
  });

  it('makes a page as tall as the board in column px, clamped to 560..1600 and rounded down to 8', () => {
    const g = pageGeom(560, 900);
    expect(g.k).toBe(1);
    expect(g.pageH).toBe(Math.floor(pageHeight(900) / 8) * 8);
    // a wider page is drawn larger: the same board height holds fewer column px
    const wide = pageGeom(800, 900);
    expect(wide.pageH).toBe(Math.floor(pageHeight(900 / (800 / 560)) / 8) * 8);
    expect(wide.pageH).toBeLessThan(g.pageH);
    expect(pageGeom(560, 200).pageH).toBe(560);
    expect(pageGeom(560, 5000).pageH).toBe(1600);
    expect(pageGeom(560, 900).pageH % 8).toBe(0);
  });

  it('gives an unmeasured board one page and no automatic page breaks', () => {
    expect(pageGeom(0, 0)).toEqual({ cols: 1, w: 0, gap: 0, k: 1, pageH: 0 });
    expect(pageGeom(Number.NaN, 900).pageH).toBe(0);
    expect(pageGeom(700, 0)).toMatchObject({ cols: 1, pageH: 0 });
  });
});

describe('pageWindow', () => {
  it('shows page n alone, or n − 1 and n side by side (page 0 alone at first)', () => {
    expect(pageWindow(0, 1, 1)).toEqual({ from: 0, to: 0, shift: 0, turn: 1 });
    expect(pageWindow(3, 1, 1)).toEqual({ from: 3, to: 3, shift: 0, turn: 1 });
    expect(pageWindow(0, 1, 2)).toEqual({ from: 0, to: 0, shift: 0, turn: 1 });
    expect(pageWindow(3, 1, 2)).toEqual({ from: 2, to: 3, shift: 0, turn: 1 });
  });

  it('keeps the leaving page in the window while a turn runs', () => {
    expect(pageWindow(1, 0.3, 1)).toEqual({ from: 0, to: 1, shift: 1, turn: 0.3 });
    expect(pageWindow(3, 0.5, 2)).toEqual({ from: 1, to: 3, shift: 1, turn: 0.5 });
    // two side by side, turning to page 1: page 0 stays, page 1 fills the empty place beside it
    expect(pageWindow(1, 0.5, 2)).toEqual({ from: 0, to: 1, shift: 0, turn: 0.5 });
    // nothing turns on page 0
    expect(pageWindow(0, 0.5, 1)).toEqual({ from: 0, to: 0, shift: 0, turn: 1 });
  });

  it('shows a page turned back to at rest, never past the current one', () => {
    expect(pageWindow(4, 0.5, 1, 1)).toEqual({ from: 1, to: 1, shift: 0, turn: 1 });
    expect(pageWindow(4, 1, 2, 2)).toEqual({ from: 1, to: 2, shift: 0, turn: 1 });
    expect(pageWindow(2, 1, 1, 9)).toEqual({ from: 2, to: 2, shift: 0, turn: 1 });
  });
});

// ---------- the golden lessons in pages ----------

const GOLDEN = ['p01', 'p02', 'p03', 'p04', 'p05', 'p06', 'p08', 'p09'] as const;
/** a laptop board (the e2e viewport's board), a wide screen, a short window */
const BOARDS = { narrow: [753, 776], wide: [1400, 900], short: [700, 420] } as const;

describe('golden lessons in pages (snapshots)', () => {
  const utts = (l: Lesson): Utt[] => l.stanzas.flatMap((s) => s.utts);
  for (const id of GOLDEN) {
    it(`pages ${id} for a narrow, a wide and a short board`, () => {
      const l = golden(id);
      const items = sizeItems(l, collectItems(utts(l)));
      const out: Record<string, unknown> = {};
      for (const [name, [w, h]] of Object.entries(BOARDS)) {
        const g = pageGeom(w, h);
        const lay = layoutColumn(items, estimateMeasurer, { pageH: g.pageH });
        const pages = lay.pages!;
        // every page holds what it was given: a block ends above the page foot unless it is alone and taller than a page
        for (const pg of pages) {
          const own = lay.blocks.filter((b) => b.page === pg.n);
          for (const b of own) if (own.filter((k) => !k.pin).length > 1 || b.pin) expect(b.y + b.h + PAGE_FOOT).toBeLessThanOrEqual(g.pageH + 1e-6);
          // a pinned figure stands at the top of its page and its first block is on an earlier page
          own.filter((b) => b.pin).forEach((b) => {
            const first = lay.blocks.find((k) => k.kind === 'fig' && k.fig === b.fig && !k.pin)!;
            expect(first.page!).toBeLessThan(pg.n);
            expect(pg.pins).toContain(b.fig);
          });
        }
        // v0.8 integration: no page (after the first) starts with a formula that continues one on the page before
        // (`= −1/2` without its left side): the chain moves along to the new page
        for (const pg of pages.slice(1)) {
          const first = lay.blocks.find((b) => b.page === pg.n && !b.pin);
          const it = items.find((x) => x.id === first?.id);
          expect(it?.kind === 'math' && continues(it.tex), `${id} ${name}: page ${pg.n} starts with ${first?.id}`).toBe(false);
        }
        out[name] = { cols: g.cols, pageH: g.pageH, digest: layoutDigest(lay), pages: pages.map((p) => [p.n, p.op, p.first, p.pins.join(','), p.h]) };
      }
      // without a page height (Node, tests, boardLint): the v0.6 layout, unchanged
      out.none = layoutDigest(layoutColumn(items, estimateMeasurer));
      expect(out).toMatchSnapshot();
    });
  }
});

// ---------- the board ----------

type OpIn = Op extends infer O ? (O extends Op ? Omit<O, 'id' | 'at' | 't' | 'dur'> & { dur?: number } : never) : never;
const utt = (id: string, ops: OpIn[]): Utt =>
  ({ id, say: '……', audio: null, dur: 9000, timing: 'interp', times: [], ops: ops.map((o, i) => ({ id: `${id}.${i + 1}`, at: 0, t: 1000 * i, dur: 800, ...o }) as Op) }) as unknown as Utt;
const lesson = (stanzas: Utt[][], figs: Record<string, AnyFig> = {}): Lesson =>
  ({ v: 1, id: 't', title: 't', column_w: 560, warnings: [], materials: {}, figs, stanzas: stanzas.map((utts, i) => ({ id: `b${i + 1}`, title: `段${i + 1}`, utts })), qas: [], tier: 'general' }) as unknown as Lesson;
const tx = (s: string) => ({ t: 'text' as const, s });
const N: AnyFig = { kind: 'line1d', window: [-2, 5], ticks: [-2, -1, 0, 1, 2, 3, 4, 5].map((v) => ({ v, tex: String(v) })), sets: { s: [{ lo: -1, hi: 4, lo_open: true, hi_open: true, lo_tex: '-1', hi_tex: '4' }] }, pts: {} } as unknown as AnyFig;

/** Three pages by `page` ops; the figure N is placed on page 0 and drawn on again on page 1 (pinned there). */
const L = lesson(
  [
    [utt('b1.u1', [{ k: 'fig.show', fig: 'N', ents: ['axis'] }, { k: 'text', role: 'derive', runs: [tx('第一页 第一行')] }, { k: 'text', role: 'derive', runs: [tx('第一页 第二行')] }])],
    [utt('b2.u1', [{ k: 'page', dur: 400 }, { k: 'text', role: 'derive', runs: [tx('第二页 第一行')] }, { k: 'fig.show', fig: 'N', ents: ['set(s)'] }, { k: 'text', role: 'derive', runs: [tx('第二页 第二行')] }])],
    [utt('b3.u1', [{ k: 'page', dur: 400 }, { k: 'text', role: 'derive', runs: [tx('第三页 第一行')] }, { k: 'text', role: 'derive', runs: [tx('第三页 第二行')] }])],
  ],
  { N },
);
const ids = L.stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops.map((o) => o.id)));
const allOps = (l: Lesson): Op[] => l.stanzas.flatMap((s) => s.utts.flatMap((u) => u.ops));
const uttsOf = (l: Lesson): Utt[] => l.stanzas.flatMap((s) => s.utts);
/** progress: the ops listed, every op before the first listed one done, the rest 0 */
const upTo = (set: Record<string, number>, l: Lesson = L) => {
  const order = allOps(l).map((o) => o.id);
  const first = Math.min(...Object.keys(set).map((k) => order.indexOf(k)));
  return (id: string): number => set[id] ?? (order.indexOf(id) < first ? 1 : 0);
};
/** fig ops with progress > 0 */
const figOpsAt = (prog: (id: string) => number, l: Lesson = L): Map<string, (readonly [FigOp, number])[]> => {
  const m = new Map<string, (readonly [FigOp, number])[]>();
  for (const op of allOps(l)) if ('fig' in op && prog(op.id) > 0) (m.get(op.fig) ?? m.set(op.fig, []).get(op.fig)!).push([op as FigOp, prog(op.id)]);
  return m;
};

let root: HTMLElement;
const size = (w: number, h: number): void => {
  Object.defineProperty(root, 'clientWidth', { value: w, configurable: true });
  Object.defineProperty(root, 'clientHeight', { value: h, configurable: true });
};
const view = (l: Lesson = L, opts: Partial<ConstructorParameters<typeof BoardView>[1]> = {}): BoardView => {
  const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: false, ...opts });
  v.setLesson(l, collectItems(uttsOf(l)));
  return v;
};
const draw = (v: BoardView, set: Record<string, number>, l: Lesson = L): void => {
  const p = upTo(set, l);
  v.render(p, figOpsAt(p, l), []);
};
const block = (id: string) => root.querySelector<HTMLElement>(`[data-id="${id}"]`)!;
const pageEl = (n: number) => root.querySelector<HTMLElement>(`.lt-page[data-page="${n}"]`)!;
const onScreen = () => [...root.querySelectorAll<HTMLElement>('.lt-page')].filter((e) => e.style.display !== 'none').map((e) => Number(e.dataset.page));

beforeEach(() => {
  document.body.innerHTML = '<div id="b"></div>';
  root = document.getElementById('b')!;
});
afterEach(() => vi.restoreAllMocks());

const settle = (v: BoardView) => {
  v.settleCamera();
  return v.camera();
};

describe('the board as a canvas', () => {
  it('puts every block into its column element, the columns left to right, the pinned figure at the top of column 1', () => {
    size(700, 900);
    view();
    const pages = [...root.querySelectorAll<HTMLElement>('.lt-world > .lt-col > .lt-page')];
    expect(pages.map((e) => e.dataset.page)).toEqual(['0', '1', '2']);
    expect(pages.map((e) => e.style.left)).toEqual(['0px', `${laneX(1)}px`, `${laneX(2)}px`]);
    expect(laneX(1)).toBe(COLUMN_W + 48);
    expect(pageEl(1).style.width).toBe(`${COLUMN_W}px`);
    expect([...pageEl(0).children].map((e) => (e as HTMLElement).dataset.id)).toEqual(['fig:N', 'b1.u1.2', 'b1.u1.3']);
    expect([...pageEl(1).children].map((e) => (e as HTMLElement).dataset.id)).toEqual(['pin:N:1', 'b2.u1.2', 'b2.u1.4']);
    // a pinned copy: `.lt-fig` still names the one figure of the lesson; nothing is sticky on a canvas
    expect(block('pin:N:1').className).toBe('lt-block lt-pin lt-pin-line1d');
    expect(root.querySelectorAll('.lt-fig')).toHaveLength(1);
    expect(block('pin:N:1').style.position).toBe('relative');
    // the column height is the view's height at the default zoom
    const cam = view().camera();
    expect(pageEl(0).style.height).toBe(`${cam.pageH}px`);
    expect(cam.pageH).toBe(Math.floor(Math.min(1600, Math.max(560, 900 / cam.z0 - 48)) / 8) * 8);
  });

  it('shows every column the lesson has reached and none after it; nothing slides', () => {
    size(1400, 900);
    const v = view();
    expect(v.camera().cols).toBe(2);
    draw(v, { 'b1.u1.3': 0.5 });
    expect(onScreen()).toEqual([0]);
    draw(v, { 'b2.u1.2': 0.5 });
    expect(onScreen()).toEqual([0, 1]);
    draw(v, { 'b3.u1.2': 0.5 });
    expect(onScreen()).toEqual([0, 1, 2]);
    expect(block('b1.u1.2').style.display).toBe('block');
    expect(block('b1.u1.2').style.transform).toBe('');
    expect(pageEl(2).style.transform).toBe('');
    // seeking back: the later columns leave the board
    draw(v, { 'b1.u1.3': 0.5 });
    expect(onScreen()).toEqual([0]);
    expect(v.camera()).toMatchObject({ column: 0, columns: 3 });
  });

  it('shows a pinned copy only when its figure is not beside it on screen', () => {
    size(1400, 900);
    const v = view();
    draw(v, { 'b2.u1.3': 0.5 });
    // two columns side by side: the figure itself is in column 0, right beside column 1
    expect(block('fig:N').style.display).toBe('block');
    expect(block('pin:N:1').style.display).toBe('none');
    expect(v.pen()).toMatchObject({ id: 'b2.u1.3', block: 'fig:N' });
    // one column at a time: the copy is the only one on screen
    size(700, 900);
    const w = view();
    draw(w, { 'b2.u1.3': 0.5 });
    expect(block('pin:N:1').style.display).toBe('block');
    expect(w.pen()).toMatchObject({ id: 'b2.u1.3', block: 'pin:N:1' });
  });

  it('breaks columns by the board height', () => {
    size(700, 420);
    const lines = Array.from({ length: 24 }, (_, i) => ({ k: 'text' as const, role: 'derive' as const, runs: [tx(`第 ${i + 1} 行：一段足够长的推导文字`)] }));
    const long = lesson([[utt('b1.u1', lines)]]);
    const v = view(long);
    const pages = [...root.querySelectorAll<HTMLElement>('.lt-page')];
    expect(pages.length).toBeGreaterThan(1);
    const first = pages[1]!.firstElementChild as HTMLElement;
    draw(v, { [first.dataset.id!]: 0.1 }, long);
    expect(onScreen()).toEqual([0, 1]);
    expect(v.camera().column).toBe(1);
  });

  it('lays out with no automatic column breaks while the board is not measured', () => {
    const lines = Array.from({ length: 40 }, (_, i) => ({ k: 'text' as const, role: 'derive' as const, runs: [tx(`第 ${i + 1} 行`)] }));
    view(lesson([[utt('b1.u1', lines)]]));
    expect(root.querySelectorAll('.lt-page')).toHaveLength(1);
  });
});

describe('the camera', () => {
  const now = (t: number) => vi.spyOn(performance, 'now').mockReturnValue(t);
  const wheel = (dx: number, dy: number, mods: Partial<WheelEvent> = {}) => {
    const e = new Event('wheel', { cancelable: true });
    for (const [k, val] of Object.entries({ deltaX: dx, deltaY: dy, deltaMode: 0, clientX: 300, clientY: 200, ...mods })) Object.defineProperty(e, k, { value: val });
    root.dispatchEvent(e);
  };
  const transform = () => root.querySelector<HTMLElement>('.lt-world')!.style.transform;

  it('starts with column 0 and the material card before it, centred at the default zoom', () => {
    size(1400, 900);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: false });
    v.setMaterialPage({ w: 1600, h: 900 });
    v.setLesson(L, collectItems(uttsOf(L)));
    const cam = v.camera();
    expect(cam.card).toEqual({ x: -(MAT_CARD.maxW + CANVAS.gap), y: MAT_CARD.top, w: MAT_CARD.maxW, h: (MAT_CARD.maxW * 900) / 1600 });
    const span = 2 * COLUMN_W + CANVAS.gap;
    expect(cam.z).toBeCloseTo(cam.z0, 6);
    expect(cam.x).toBeCloseTo((1400 - span * cam.z0) / 2 + (MAT_CARD.maxW + CANVAS.gap) * cam.z0, 4);
    expect(cam.y).toBe(CAM.topPx);
    const card = root.querySelector<HTMLElement>('.lt-world > .lt-matcard')!;
    expect(card.style.display).toBe('block');
    expect(card.style.left).toBe(`${-(MAT_CARD.maxW + CANVAS.gap)}px`);
    expect(transform()).toMatch(/^translate\([\d.]+px, ?16px\) scale\([\d.]+\)$/);
  });

  it('follows by column: the current column with the one before it, centred', () => {
    size(1400, 900);
    const v = view();
    draw(v, { 'b3.u1.2': 0.5 });
    const cam = settle(v);
    expect(cam.focus).toBe('block:b3.u1.2');
    const span = 2 * COLUMN_W + CANVAS.gap;
    expect(cam.x).toBeCloseTo((1400 - span * cam.z) / 2 - laneX(1) * cam.z, 4);
    expect(cam.y).toBe(CAM.topPx);
  });

  it('moves the camera onto the material card while a mat op is the newest one, and back to the column after', () => {
    size(1400, 900);
    const M = lesson([[utt('b1.u1', [{ k: 'mat.view', mat: 'D1', page: 0, quad: [0, 0, 1, 0, 1, 1, 0, 1] }, { k: 'mat.mark', mat: 'D1', page: 0, style: 'ring', quads: [[0.1, 0.1, 0.3, 0.1, 0.3, 0.2, 0.1, 0.2]], src: 'q1.L1[0:2]', coarse: false }, { k: 'text', role: 'derive', runs: [tx('第一行')] }])]]);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: true });
    v.setMaterialPage({ w: 1600, h: 900 });
    v.setLesson(M, collectItems(uttsOf(M)));
    const matOp = M.stanzas[0]!.utts[0]!.ops[0]! as Extract<Op, { k: 'mat.view' }>;
    v.render((id) => (id === 'b1.u1.1' ? 0.5 : 0), new Map(), [], [[matOp, 0.5]]);
    let cam = v.camera();
    expect(cam.focus).toBe('mat:b1.u1.1');
    // the card's whole width in view, larger than the reading zoom
    const card = cam.card!;
    expect(cam.z).toBeGreaterThan(cam.z0);
    expect(card.x * cam.z + cam.x).toBeGreaterThanOrEqual(0);
    expect((card.x + card.w) * cam.z + cam.x).toBeLessThanOrEqual(1400);
    // a mark while the card is in view does not move it
    const before = { x: cam.x, y: cam.y, z: cam.z };
    v.render((id) => (id === 'b1.u1.1' ? 1 : id === 'b1.u1.2' ? 0.5 : 0), new Map(), [], [[matOp, 1]]);
    cam = v.camera();
    expect(cam.focus).toBe('mat:b1.u1.2');
    expect({ x: cam.x, y: cam.y, z: cam.z }).toEqual(before);
    // the first line: back to the reading zoom, column 0 with the card before it
    v.render((id) => (id === 'b1.u1.3' ? 0.5 : 1), new Map(), [], [[matOp, 1]]);
    cam = v.camera();
    expect(cam.focus).toBe('block:b1.u1.3');
    expect(cam.z).toBeCloseTo(cam.z0, 6);
  });

  it('leaves the camera alone for a mark while the card is beside the column at the reading zoom', () => {
    size(1400, 900);
    const M = lesson([[utt('b1.u1', [{ k: 'text', role: 'derive', runs: [tx('第一行')] }, { k: 'mat.mark', mat: 'D1', page: 0, style: 'ring', quads: [[0.1, 0.1, 0.3, 0.1, 0.3, 0.2, 0.1, 0.2]], src: 'q1.L1[0:2]', coarse: false }])]]);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: true });
    v.setMaterialPage({ w: 1600, h: 900 });
    v.setLesson(M, collectItems(uttsOf(M)));
    const mark = M.stanzas[0]!.utts[0]!.ops[1]! as Extract<Op, { k: 'mat.mark' }>;
    v.render((id) => (id === 'b1.u1.1' ? 0.5 : 0), new Map(), [], []);
    const before = v.camera();
    expect(before.z).toBeCloseTo(before.z0, 6);
    v.render((id) => (id === 'b1.u1.1' ? 1 : id === 'b1.u1.2' ? 0.5 : 0), new Map(), [], [[mark, 0.5]]);
    const cam = v.camera();
    expect(cam.focus).toBe('mat:b1.u1.2');
    expect({ x: cam.x, y: cam.y, z: cam.z }).toEqual({ x: before.x, y: before.y, z: before.z });
  });

  it('brings the card up for a mark before anything is written, though it is beside column 0 at the reading zoom', () => {
    size(1400, 900);
    const M = lesson([[utt('b1.u1', [{ k: 'mat.mark', mat: 'D1', page: 0, style: 'ring', quads: [[0.1, 0.1, 0.3, 0.1, 0.3, 0.2, 0.1, 0.2]], src: 'q1.L1[0:2]', coarse: false }, { k: 'text', role: 'derive', runs: [tx('第一行')] }])]]);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: true });
    v.setMaterialPage({ w: 1600, h: 900 });
    v.setLesson(M, collectItems(uttsOf(M)));
    const mark = M.stanzas[0]!.utts[0]!.ops[0]! as Extract<Op, { k: 'mat.mark' }>;
    v.render(() => 0, new Map(), [], []);
    const home = v.camera();
    expect(home.z).toBeCloseTo(home.z0, 6);
    v.render((id) => (id === 'b1.u1.1' ? 0.5 : 0), new Map(), [], [[mark, 0.5]]);
    const cam = v.camera();
    expect(cam.focus).toBe('mat:b1.u1.1');
    expect(cam.z).toBeGreaterThan(home.z / MAT_CARD.readable);
  });

  it('aims a mat.view at the rows a typed problem wraps the quoted line onto', () => {
    size(1400, 900);
    const text = `${'甲'.repeat(60)}\n乙乙乙乙\n丙丙丙丙`;
    const q: Quad = [0, 2 / 3, 4 / 60, 2 / 3, 4 / 60, 1, 0, 1]; // the service's quad of line 3 (unwrapped layout)
    const M = lesson([[utt('b1.u1', [{ k: 'mat.view', mat: 'D1', page: 0, quad: q }])]]);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: true });
    const mv = new MaterialView(v.materialHost);
    void mv.setMaterial({ pages: [], text } as unknown as Material, () => '');
    v.setMaterialPage(mv.pageSize, (x) => mv.viewQuad(x));
    v.setLesson(M, collectItems(uttsOf(M)));
    const op = M.stanzas[0]!.utts[0]!.ops[0]! as Extract<Op, { k: 'mat.view' }>;
    v.render((id) => (id === 'b1.u1.1' ? 0.5 : 0), new Map(), [], [[op, 0.5]]);
    const cam = v.camera();
    const card = cam.card!;
    const tp = textPage(text);
    const band = quadsBox(tp.remap(q))!;
    expect(band[1]).not.toBeCloseTo(q[1], 2); // the wrapped rows are not where the service put the line
    const mid = (band[1] + band[5]) / 2;
    expect((card.y + mid * card.h) * cam.z + cam.y).toBeCloseTo(450, 0);
  });

  it('stops following when the student pans or zooms; the pill brings it back', () => {
    size(1400, 900);
    now(1000);
    const v = view();
    draw(v, { 'b2.u1.2': 0.5 });
    const z = settle(v).z;
    wheel(0, 50);
    expect(v.tracking).toBe(false);
    const pill = root.querySelector<HTMLButtonElement>('.lt-follow')!;
    expect(pill.style.display).toBe('inline-flex');
    expect(pill.textContent).toBe('回到书写处');
    expect(v.camera().y).toBe(CAM.topPx - 50);
    // ctrl + wheel zooms about the pointer: the world point under it stays put
    const c = v.camera();
    const wx = (300 - c.x) / c.z;
    wheel(0, -100, { ctrlKey: true });
    const d = v.camera();
    expect(d.z).toBeCloseTo(z * Math.exp(1), 6);
    expect((300 - d.x) / d.z).toBeCloseTo(wx, 6);
    pill.click();
    expect(v.tracking).toBe(true);
    expect(pill.style.display).toBe('none');
  });

  it('follows again when new content starts after the student has let go for 300 ms', () => {
    size(1400, 900);
    const t = now(1000);
    const v = view();
    draw(v, { 'b2.u1.2': 0.5 });
    wheel(0, 50);
    t.mockReturnValue(1100);
    draw(v, { 'b2.u1.4': 0.2 }); // new content, but only 100 ms after the wheel
    expect(v.tracking).toBe(false);
    t.mockReturnValue(1500);
    draw(v, { 'b2.u1.4': 0.6 }); // the same item: following resumes now that the student has let go
    expect(v.tracking).toBe(true);
    wheel(0, 50);
    t.mockReturnValue(2000);
    draw(v, { 'b2.u1.4': 0.7 }); // nothing new: stays where the student put it
    expect(v.tracking).toBe(false);
  });

  it('zooms with the keyboard, fits everything with 0 and 全图, pans with the arrows', () => {
    size(1400, 900);
    now(1000);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: true });
    v.setMaterialPage({ w: 1600, h: 900 });
    v.setLesson(L, collectItems(uttsOf(L)));
    draw(v, { 'b3.u1.2': 0.5 });
    const z = v.camera().z;
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '=', metaKey: true, cancelable: true }));
    expect(v.camera().z).toBeCloseTo(z * CAM.keyZoom, 6);
    expect(v.tracking).toBe(false);
    expect(v.camera().followZ).toBeCloseTo(z * CAM.keyZoom, 6);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '0', ctrlKey: true, cancelable: true }));
    const all = v.camera();
    // three columns and the card, side by side (jsdom has no layout: the columns are as tall as the card here)
    const w = laneX(2) + COLUMN_W + MAT_CARD.maxW + CANVAS.gap;
    const h = all.card!.y + all.card!.h;
    expect(all.z).toBeCloseTo(Math.max(CAM.fitMin, Math.min(1400 / (w + CAM.fitMargin), 900 / (h + CAM.fitMargin))), 6);
    const x = all.x;
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    expect(v.camera().x).toBeCloseTo(x - laneX(1) * all.z, 6);
    root.querySelector<HTMLButtonElement>('.lt-fit')!.click();
    expect(v.camera().x).toBeCloseTo(x, 6);
    // typing never moves the board
    const input = document.createElement('input');
    document.body.append(input);
    input.dispatchEvent(new KeyboardEvent('keydown', { key: '-', bubbles: true }));
    expect(v.camera().z).toBeCloseTo(all.z, 6);
  });

  it('keeps the item above what floats over the bottom of the board', () => {
    size(1400, 400);
    const v = new BoardView(root, { measurer: estimateMeasurer, reducedMotion: true });
    v.setLesson(L, collectItems(uttsOf(L)));
    const cover = document.createElement('div');
    cover.setAttribute('data-lt-cover', '');
    document.body.append(cover);
    const box = (top: number, h: number, left = 0, w = 1400) => ({ top, left, right: left + w, bottom: top + h, width: w, height: h, x: left, y: top, toJSON: () => ({}) }) as DOMRect;
    vi.spyOn(root, 'getBoundingClientRect').mockReturnValue(box(0, 400));
    vi.spyOn(cover, 'getBoundingClientRect').mockReturnValue(box(300, 100, 400, 600));
    // the item: 60 px tall, 240 world px down the column (the world's origin is where the camera puts it)
    const world = root.querySelector<HTMLElement>('.lt-world')!;
    const target = block('b2.u1.4');
    vi.spyOn(world, 'getBoundingClientRect').mockImplementation(() => {
      const c = v.camera();
      return box(c.y, 0, c.x, 0);
    });
    vi.spyOn(target, 'getBoundingClientRect').mockImplementation(() => {
      const c = v.camera();
      return box(c.y + 240 * c.z, 60 * c.z, c.x + laneX(1) * c.z, COLUMN_W * c.z);
    });
    draw(v, { 'b2.u1.4': 0.5 });
    const c = v.camera();
    // bottom of the item at most at min(85 %, 400 − cover 104 − 12)
    const bottom = Math.min(0.85 * 400, 400 - 104 - CAM.occGap);
    expect((240 + 60) * c.z + c.y).toBeLessThanOrEqual(bottom + 0.01);
    expect((240 + 60) * c.z + c.y).toBeGreaterThan(bottom - 1);
  });
});

describe('resize', () => {
  it('lays the lesson out again for a new column height and redraws the last frame', () => {
    size(1400, 900);
    const v = view();
    draw(v, { 'b2.u1.2': 0.5 });
    const h = v.camera().pageH;
    size(1400, 600);
    v.resize();
    expect(v.camera().pageH).toBeLessThan(h);
    expect(pageEl(0).style.height).toBe(`${v.camera().pageH}px`);
    expect(onScreen()).toEqual([0, 1]);
    expect(block('b2.u1.2').style.display).toBe('block');
    // the same column height: nothing is laid out again
    const before = pageEl(0);
    size(1404, 602);
    v.resize();
    expect(pageEl(0)).toBe(before);
  });
});

describe('generated pictures (pic gen)', () => {
  const gen = (state: 'pending' | 'ready' | 'failed', img: string | null = null): OpIn =>
    ({ k: 'pic', material: '', page: 0, quad: [0, 0, 1, 0, 1, 1, 0, 1], src: 'gen.1', gen: { caption: '一辆小车在光滑水平面上', n: 1, w: 1024, h: 768, state, img } }) as unknown as OpIn;
  const G = (state: 'pending' | 'ready' | 'failed', img: string | null = null) => lesson([[utt('b1.u1', [{ k: 'text', role: 'derive', runs: [tx('先看一张示意图')] }, gen(state, img)])]]);

  it('collects the card with its op and keeps the room its renderer asks for', () => {
    const l = G('pending');
    const items = collectItems(uttsOf(l));
    const pic = items.find((it) => it.kind === 'pic') as Extract<BoardItem, { kind: 'pic' }>;
    expect(pic.genOp?.gen.caption).toBe('一辆小车在光滑水平面上');
    const sized = sizeItems(l, items).find((it) => it.kind === 'pic') as Extract<BoardItem, { kind: 'pic' }>;
    expect(sized.h).toBe(picGenRenderer.height(pic.genOp!, COLUMN_W));
    // a crop without its material page is still dropped
    const crop = { ...pic, genOp: undefined };
    expect(sizeItems(l, [crop])).toEqual([]);
  });

  it('draws the placeholder while pending, the image once ready, and reads its caption', () => {
    const v = view(G('pending'));
    draw(v, { 'b1.u1.2': 0 }, G('pending'));
    expect(block('b1.u1.2').style.display).toBe('none');
    draw(v, { 'b1.u1.2': 1 }, G('pending'));
    expect(block('b1.u1.2').style.display).toBe('block');
    expect(block('b1.u1.2').querySelector('[data-pic-gen="1"]')).not.toBeNull();
    expect(block('b1.u1.2').querySelector('image')).toBeNull();
    expect([...root.querySelectorAll('ol.lt-sr li')].map((li) => li.textContent)).toContain('示意插图：一辆小车在光滑水平面上');

    const ready = G('ready', 'pics/gen.1.png');
    const w = view(ready, { picGenUrl: (img) => `/lessons/t/${img}` });
    draw(w, { 'b1.u1.2': 1 }, ready);
    expect(block('b1.u1.2').querySelector('image')!.getAttribute('href')).toBe('/lessons/t/pics/gen.1.png');
    // the card is as tall either way: nothing below moves when the image arrives
    const h = (l: Lesson) => layoutColumn(sizeItems(l, collectItems(uttsOf(l))), estimateMeasurer).blocks.find((b) => b.kind === 'pic')!.h;
    expect(h(ready)).toBe(h(G('pending')));
  });
});

describe('continues (v0.8 integration)', () => {
  it('knows a formula that goes on from the one above it', () => {
    for (const t of ['=-\\frac{1}{2}', ' = 3', '\\approx 1.73', '\\le 2', '\\geq 0', '< 1', '\\ne 0']) expect(continues(t), t).toBe(true);
    for (const t of ['x=1', '\\left(x\\right)', '\\lim_{x}', 'f(x)=x^2', '\\neg p', '\\leftarrow']) expect(continues(t), t).toBe(false);
  });
});
