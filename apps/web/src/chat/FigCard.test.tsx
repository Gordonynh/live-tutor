// v1.1 WP11-7 (docs/V11-ARCH.md §7, §10.2): the figure card under an answer that drew figures — drawn by the board
// runtime's renderers with every op at progress 1 (snapshot), the lesson figure whole with the answer's additions, the
// new figure Y, a click opens it large (Esc / 关闭 close it), a solid turns when dragged there, unknown kinds are skipped.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { AnswerBoard, AnswerFig, AnyFig, PlaneFig, PlaneItem } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { FIG_CARD_TEXT, FigCard, figCardSvg } from './FigCard';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const p01 = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../fixtures/golden/p01.lesson.json'), 'utf8')) as { figs: Record<string, AnyFig> };
const F0 = p01.figs.F as Extract<AnyFig, { kind: 'solid3d' }>;
/** F with what the answer added (Q, the midpoint of PC, and OQ), as the player's snapshot has it */
const F = { ...F0, pts: { ...F0.pts, Q: [1, 1, 1] }, segs: { ...F0.segs, OQ: ['O', 'Q'] } } as AnyFig;
const item = (kind: PlaneItem['kind'], pts: string[]): PlaneItem => ({ kind, pts, path: [], r: null, right: false, label: null, at: null, side: null });
const Y: PlaneFig = {
  kind: 'plane2d', w: 300, h: 220, scale: 60, window: { x0: -0.5, x1: 4.5, y0: -0.5, y1: 3.17 }, axes: false, xticks: [], yticks: [],
  pts: {
    B: { x: 30, y: 30, tex: 'B', side: 'sw', xtex: '0', ytex: '0' },
    C: { x: 270, y: 30, tex: 'C', side: 'se', xtex: '4', ytex: '0' },
    P: { x: 150, y: 190, tex: 'P', side: 'n', xtex: '2', ytex: '\\frac{8}{3}' },
  },
  items: { PBC: item('poly', ['P', 'B', 'C']) },
};
const op = (id: string, k: string, fig: string, ents: string[]) => ({ id, at: 0, t: 0, dur: 400, k, fig, ents }) as unknown as AnswerFig['ops'][number];
const BOARD: AnswerBoard = {
  v: 1,
  figs: {
    Y: { fig: Y, base: null, ops: [op('live.1', 'fig.show', 'Y', ['all'])] },
    F: { fig: F, base: 'F', ops: [op('live.2', 'fig.show', 'F', ['Q', 'OQ']), op('live.3', 'fig.pulse', 'F', ['OQ'])] },
  },
};

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe('FigCard', () => {
  it('snapshot: the new figure and the lesson figure drawn on, in the board order', () => {
    act(() => root.render(<FigCard board={BOARD} />));
    const card = host.querySelector<HTMLElement>('[data-testid="fig-card"]')!;
    expect([...card.querySelectorAll<HTMLElement>('figure')].map((f) => [f.dataset.fig, f.className, f.querySelector('figcaption')?.textContent])).toEqual([
      ['Y', 'fig-card-fig lt-fig-plane2d', FIG_CARD_TEXT.newFig],
      ['F', 'fig-card-fig lt-fig-solid3d', FIG_CARD_TEXT.onFig('F')],
    ]);
    expect(card.querySelector('[data-testid="fig-card-zoom"]')).toBeNull();
    expect(host.innerHTML).toMatchSnapshot();
  });

  it('the lesson figure is drawn whole, with the answer additions; same render twice', () => {
    const withAdd = figCardSvg('F', BOARD.figs.F!)!;
    const lessonOnly = figCardSvg('F', { fig: F0, base: 'F', ops: [] })!;
    expect(withAdd.kind).toBe('solid3d');
    expect(withAdd.rotate).toBe(true);
    expect(withAdd.html.length).toBeGreaterThan(lessonOnly.html.length); // OQ and Q are there on top of the solid
    expect(lessonOnly.html.length).toBeGreaterThan(200); // the solid itself, though the answer's ops never showed it
    expect(figCardSvg('F', BOARD.figs.F!)).toEqual(withAdd);
    // only what the answer showed of the new figure; nothing at all shown → the whole figure
    const y = figCardSvg('Y', BOARD.figs.Y!)!;
    expect(figCardSvg('Y', { ...BOARD.figs.Y!, ops: [] })!.html).toBe(y.html);
  });

  it('a click opens it large; Esc and 关闭 close it; a solid turns when dragged there', () => {
    act(() => root.render(<FigCard board={BOARD} />));
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="fig-card-open"]')!.click());
    const zoom = host.querySelector<HTMLElement>('[data-testid="fig-card-zoom"]')!;
    expect(zoom.getAttribute('role')).toBe('dialog');
    const solid = zoom.querySelector<SVGSVGElement>('figure[data-fig="F"] svg')!;
    expect(solid.getAttribute('width')).toBe('560');
    const before = solid.innerHTML;
    act(() => {
      solid.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100 }));
      solid.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: 160, clientY: 120 }));
      solid.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
    });
    expect(solid.innerHTML).not.toBe(before);
    act(() => solid.dispatchEvent(new MouseEvent('dblclick', { bubbles: true })));
    expect(solid.innerHTML).toBe(before);
    act(() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })));
    expect(host.querySelector('[data-testid="fig-card-zoom"]')).toBeNull();
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="fig-card-open"]')!.click());
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="fig-card-close"]')!.click());
    expect(host.querySelector('[data-testid="fig-card-zoom"]')).toBeNull();
  });

  it('a figure of a kind this build cannot draw is skipped; nothing drawable, no card', () => {
    const odd = { v: 1, figs: { Z: { fig: { kind: 'nope' } as unknown as AnyFig, base: null, ops: [] } } } as AnswerBoard;
    act(() => root.render(<FigCard board={odd} />));
    expect(host.querySelector('[data-testid="fig-card"]')).toBeNull();
    act(() => root.render(<FigCard board={{ v: 1, figs: { ...odd.figs, ...BOARD.figs } }} />));
    expect([...host.querySelectorAll<HTMLElement>('figure')].map((f) => f.dataset.fig)).toEqual(['Y', 'F']);
  });
});
