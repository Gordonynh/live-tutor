// @vitest-environment jsdom
// v0.8 pages (WP8-F; V05-ARCH §4.2 「列流、翻页、两列并排」, RENDER §7, §8.4, §8.6, UI §18): the page arrangement of a board
// (`pageGeom`), the pages on screen (`pageWindow`), the golden lessons laid out in pages (snapshots), and the board:
// two pages side by side, one page turned sideways, figures pinned again on every page, the pen on the newest copy,
// turning back and following again, a resize, and generated picture cards drawn by `picRenderer()`.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AnyFig, Lesson, Op, Utt } from '@lt/contracts';
import { BoardView, PAGE_TURN, sizeItems } from './board';
import { layoutDigest } from './digest';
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

describe('the board in pages', () => {
  it('puts every block into its page element, the pinned figure at the top of page 1', () => {
    size(700, 900);
    view();
    const pages = [...root.querySelectorAll<HTMLElement>('.lt-col > .lt-page')];
    expect(pages.map((e) => e.dataset.page)).toEqual(['0', '1', '2']);
    expect([...pageEl(0).children].map((e) => (e as HTMLElement).dataset.id)).toEqual(['fig:N', 'b1.u1.2', 'b1.u1.3']);
    expect([...pageEl(1).children].map((e) => (e as HTMLElement).dataset.id)).toEqual(['pin:N:1', 'b2.u1.2', 'b2.u1.4']);
    // a pinned copy: `.lt-fig` still names the one figure of the lesson
    expect(block('pin:N:1').className).toBe('lt-block lt-pin lt-pin-line1d');
    expect(root.querySelectorAll('.lt-fig')).toHaveLength(1);
    expect(block('pin:N:1').style.position).toBe('sticky');
    expect(root.dataset.ltCols).toBe('1');
  });

  it('shows two pages side by side on a wide board: n − 1 and n', () => {
    size(1400, 900);
    const v = view();
    expect(root.dataset.ltCols).toBe('2');
    const col = root.querySelector<HTMLElement>('.lt-col')!;
    expect(col.style.maxWidth).toBe(`${2 * PAGE_MAX_W + PAGE_GAP}px`);
    expect(pageEl(0).style.width).toContain('calc(');
    draw(v, { 'b1.u1.3': 0.5 });
    expect(onScreen()).toEqual([0]);
    draw(v, { 'b2.u1.2': 0.5 });
    expect(onScreen()).toEqual([0, 1]);
    expect(block('b1.u1.2').style.display).toBe('block');
    expect(block('b2.u1.2').style.display).toBe('block');
    // the figure is on both pages: where it was placed, and pinned at the top of page 1
    expect(block('fig:N').style.display).toBe('block');
    expect(block('pin:N:1').style.display).toBe('block');
    expect(pageEl(1).style.transform).toBe('');
    expect(v.pageInfo()).toMatchObject({ cols: 2, count: 3, n: 1, from: 0, to: 1, browse: null });
  });

  it('turns two pages: the left one slides out, the others move one place, then the left one goes', () => {
    size(1400, 900);
    const v = view();
    draw(v, { 'b3.u1.1': 0.5 });
    expect(onScreen()).toEqual([0, 1, 2]);
    expect(pageEl(0).style.position).toBe('absolute');
    expect(block('b1.u1.2').style.transform).toMatch(/^translateX\(-\d/);
    expect(Number(block('b1.u1.2').style.opacity)).toBeLessThan(1);
    expect(pageEl(1).style.transform).toMatch(/^translateX\(calc\([\d.]+% \+ [\d.]+px\)\)$/);
    expect(pageEl(2).style.transform).toBe(pageEl(1).style.transform);
    draw(v, { 'b3.u1.2': 0.5 });
    expect(onScreen()).toEqual([1, 2]);
    expect(pageEl(0).style.position).toBe('');
    expect(pageEl(1).style.transform).toBe('');
    expect(block('b1.u1.2').style.display).toBe('none');
    // seeking back brings page 0 back
    draw(v, { 'b2.u1.4': 0.5 });
    expect(onScreen()).toEqual([0, 1]);
    expect(block('b1.u1.2').style.display).toBe('block');
    expect(block('b1.u1.2').style.transform).toBe('');
  });

  it('turns one page sideways on a narrow board: the old one out to the left, the new one in from the right', () => {
    size(700, 900);
    const v = view();
    draw(v, { 'b2.u1.1': 0.5 });
    expect(onScreen()).toEqual([0, 1]);
    expect(pageEl(0).style.position).toBe('absolute');
    expect(block('b1.u1.2').style.transform).toMatch(/^translateX\(-\d/);
    expect(pageEl(1).style.transform).toMatch(/^translateX\(calc\([\d.]+% \+ 0px\)\)$/);
    // the pinned figure comes in with its page
    expect(block('pin:N:1').style.display).toBe('block');
    draw(v, { 'b2.u1.2': 0.5 });
    expect(onScreen()).toEqual([1]);
    expect(v.pageInfo()).toMatchObject({ cols: 1, n: 1, from: 1, to: 1 });
  });

  it('breaks pages by the board height and turns a page without a page op in 400 ms of its first block', () => {
    size(700, 420);
    const lines = Array.from({ length: 24 }, (_, i) => ({ k: 'text' as const, role: 'derive' as const, runs: [tx(`第 ${i + 1} 行：一段足够长的推导文字`)] }));
    const long = lesson([[utt('b1.u1', lines)]]);
    const v = view(long);
    const pages = [...root.querySelectorAll<HTMLElement>('.lt-page')];
    expect(pages.length).toBeGreaterThan(1);
    const first = pages[1]!.firstElementChild as HTMLElement;
    const id = first.dataset.id!;
    const dur = allOps(long).find((o) => o.id === id)!.dur;
    // 200 ms into the first block of page 1: half way through the turn
    draw(v, { [id]: 200 / dur }, long);
    expect(onScreen()).toEqual([0, 1]);
    expect(pages[1]!.style.transform).toMatch(/^translateX\(calc\([\d.]+% \+ 0px\)\)$/);
    draw(v, { [id]: PAGE_TURN.ms / dur }, long);
    expect(onScreen()).toEqual([1]);
    expect(pages[1]!.style.transform).toBe('');
  });

  it('lays out with no automatic page breaks while the board is not measured', () => {
    const lines = Array.from({ length: 40 }, (_, i) => ({ k: 'text' as const, role: 'derive' as const, runs: [tx(`第 ${i + 1} 行`)] }));
    view(lesson([[utt('b1.u1', lines)]]));
    expect(root.querySelectorAll('.lt-page')).toHaveLength(1);
  });

  it('puts the pen on the copy of a figure on the newest page on screen', () => {
    size(1400, 900);
    const v = view();
    draw(v, { 'b2.u1.3': 0.5 });
    expect(v.pen()).toMatchObject({ id: 'b2.u1.3', block: 'pin:N:1' });
  });
});

describe('turning back and following again', () => {
  const now = (t: number) => vi.spyOn(performance, 'now').mockReturnValue(t);
  const key = (k: string) => root.dispatchEvent(new KeyboardEvent('keydown', { key: k }));

  it('shows the page before on ←, stops following, and comes back on → or the button', () => {
    size(700, 900);
    now(1000);
    const v = view();
    draw(v, { 'b3.u1.2': 0.5 });
    expect(onScreen()).toEqual([2]);
    key('ArrowLeft');
    expect(onScreen()).toEqual([1]);
    expect(v.tracking).toBe(false);
    expect(v.pageInfo().browse).toBe(1);
    const btn = root.querySelector<HTMLButtonElement>('.lt-follow')!;
    expect(btn.style.display).toBe('block');
    key('ArrowLeft');
    expect(onScreen()).toEqual([0]);
    key('ArrowLeft');
    expect(onScreen()).toEqual([0]);
    key('ArrowRight');
    expect(onScreen()).toEqual([1]);
    key('ArrowRight');
    expect(onScreen()).toEqual([2]);
    expect(v.tracking).toBe(true);
    key('ArrowLeft');
    btn.click();
    expect(onScreen()).toEqual([2]);
    expect(v.pageInfo().browse).toBeNull();
    expect(btn.style.display).toBe('none');
  });

  it('never shows a page the lesson has not reached; two pages side by side turn back by one', () => {
    size(1400, 900);
    now(1000);
    const v = view();
    draw(v, { 'b2.u1.2': 0.5 });
    key('ArrowRight');
    key('ArrowLeft'); // pages 0 and 1 are both on screen already
    expect(onScreen()).toEqual([0, 1]);
    expect(v.tracking).toBe(true);
    draw(v, { 'b3.u1.2': 0.5 });
    expect(onScreen()).toEqual([1, 2]);
    key('ArrowLeft');
    expect(onScreen()).toEqual([0, 1]);
  });

  it('follows again when new content appears after the student has let go for 300 ms', () => {
    size(700, 900);
    const t = now(1000);
    const v = view();
    draw(v, { 'b3.u1.2': 0.5 });
    key('ArrowLeft');
    t.mockReturnValue(1100);
    draw(v, { 'b3.u1.3': 0.2 }); // new content, but only 100 ms after the key
    expect(onScreen()).toEqual([1]);
    expect(v.tracking).toBe(false);
    t.mockReturnValue(1500);
    draw(v, { 'b3.u1.3': 0.6 }); // same block: nothing new
    expect(onScreen()).toEqual([1]);
    draw(v, { 'b3.u1.2': 0.5 }); // seeking back changes the active block: new content for the board
    expect(onScreen()).toEqual([2]);
    expect(v.tracking).toBe(true);
  });

  it('turns pages with a sideways swipe or wheel, one per gesture', () => {
    size(700, 900);
    const t = now(1000);
    const v = view();
    draw(v, { 'b3.u1.2': 0.5 });
    const touch = (type: string, x: number, y: number) => {
      const e = new Event(type);
      Object.defineProperty(e, type === 'touchend' ? 'changedTouches' : 'touches', { value: [{ clientX: x, clientY: y }] });
      root.dispatchEvent(e);
    };
    touch('touchstart', 100, 100);
    touch('touchend', 260, 110); // to the right: the page before
    expect(onScreen()).toEqual([1]);
    touch('touchstart', 100, 100);
    touch('touchend', 120, 300); // mostly down: a scroll, not a turn
    expect(onScreen()).toEqual([1]);
    t.mockReturnValue(2000);
    const wheel = (dx: number) => {
      const e = new Event('wheel');
      Object.defineProperty(e, 'deltaX', { value: dx });
      Object.defineProperty(e, 'deltaY', { value: 0 });
      root.dispatchEvent(e);
    };
    wheel(-30);
    expect(onScreen()).toEqual([1]);
    wheel(-40); // 70 px to the left in all: the page before
    expect(onScreen()).toEqual([0]);
    wheel(80); // within the same gesture: no second turn
    expect(onScreen()).toEqual([0]);
    t.mockReturnValue(3000);
    wheel(80);
    expect(onScreen()).toEqual([1]);
  });

  it('keeps the active block of the right page in view when two pages stand side by side', () => {
    size(1400, 400);
    const v = view();
    const target = block('b2.u1.4');
    vi.spyOn(root, 'getBoundingClientRect').mockReturnValue({ top: 0, left: 0, right: 1400, bottom: 400, width: 1400, height: 400, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
    vi.spyOn(target, 'getBoundingClientRect').mockReturnValue({ top: 700, left: 724, right: 1400, bottom: 760, width: 676, height: 60, x: 724, y: 700, toJSON: () => ({}) } as DOMRect);
    draw(v, { 'b2.u1.4': 0.5 });
    // bottom 760 must come above 85 % of the 400 px view
    expect(root.scrollTop).toBeGreaterThan(0);
    expect(root.scrollTop).toBeCloseTo(760 - 400 * 0.85, 0);
  });
});

describe('resize', () => {
  it('lays the lesson out again for a new arrangement and redraws the last frame', () => {
    size(700, 900);
    const v = view();
    draw(v, { 'b2.u1.2': 0.5 });
    expect(onScreen()).toEqual([1]);
    size(1400, 900);
    v.resize();
    expect(root.dataset.ltCols).toBe('2');
    expect(onScreen()).toEqual([0, 1]);
    expect(block('b2.u1.2').style.display).toBe('block');
    // the same arrangement and page height: nothing is laid out again
    const before = pageEl(0);
    size(1404, 902);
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
