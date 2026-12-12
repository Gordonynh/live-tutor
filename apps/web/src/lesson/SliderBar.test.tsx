// SliderBar (v0.8, WP8-E): a native range over the family's values; moving it switches the drawing locally and
// makes no request of any kind (fetch, XHR, WebSocket, beacon, EventSource), sends nothing up, recompiles nothing.
// react-dom/client + act, no testing library (as Dock.test.tsx).
import type { PlotFig } from '@lt/contracts';
import { plotSvg } from '@lt/board-runtime';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
// the host side of the wiring (LessonPage at integration): the board runtime's local switch
import { slideAt, slideTo } from '../../../../packages/board-runtime/src/figs/plot2d';
import { SliderBar, SliderBars, familyOf, plainTex, sliderFigs } from './SliderBar';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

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
  vi.restoreAllMocks();
});
const render = (el: React.ReactNode): void => act(() => root.render(el));

const line = (k: number): [number, number][][] => [[[-2, -2 * k], [0, 0], [2, 2 * k]]];
const LABELS = ['-1', '-\\frac{1}{2}', '0', '\\frac{1}{2}', '1'];
function fig(): PlotFig {
  return {
    kind: 'plot2d',
    window: { x0: -3, x1: 3, y0: -5, y1: 5 },
    xticks: [],
    yticks: [],
    curves: {
      f: { tex: 'f(x)', paths: line(0.5), family: { param: 'a', tex: 'a', values: [-1, -0.5, 0, 0.5, 1], labels: LABELS, at: 3, paths: [-1, -0.5, 0, 0.5, 1].map(line) } },
    },
    pts: {},
    pieces: {},
    span: null,
    tables: {},
  };
}
const plain = (): PlotFig => ({ ...fig(), curves: { f: { tex: 'f(x)', paths: line(1) } } });

function range(): HTMLInputElement {
  const el = host.querySelector<HTMLInputElement>('input[type="range"]');
  expect(el).not.toBeNull();
  return el!;
}
/** what a drag does: the browser sets the value and fires `input` */
function drag(el: HTMLInputElement, v: number): void {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  act(() => {
    set.call(el, String(v));
    el.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

/** Every way the page could talk to anything: all spied, none may be called. */
function watchNetwork() {
  const calls: string[] = [];
  const jot = (what: string) => () => {
    calls.push(what);
    throw new Error(`network: ${what}`);
  };
  vi.spyOn(globalThis, 'fetch').mockImplementation(jot('fetch'));
  vi.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(jot('xhr.open'));
  vi.spyOn(XMLHttpRequest.prototype, 'send').mockImplementation(jot('xhr.send'));
  if (typeof WebSocket !== 'undefined') vi.spyOn(WebSocket.prototype, 'send').mockImplementation(jot('ws.send'));
  const nav = navigator as Navigator & { sendBeacon?: (u: string, d?: unknown) => boolean };
  const beacon = nav.sendBeacon;
  nav.sendBeacon = jot('beacon') as never;
  const ES = (globalThis as { EventSource?: unknown }).EventSource;
  (globalThis as { EventSource?: unknown }).EventSource = function () {
    jot('eventsource')();
  };
  return {
    calls,
    restore() {
      nav.sendBeacon = beacon;
      (globalThis as { EventSource?: unknown }).EventSource = ES;
    },
  };
}

describe('SliderBar', () => {
  it('is a native range over the value indexes, at the default, labelled with the exact value', () => {
    render(<SliderBar name="G" fig={fig()} onSlide={() => {}} />);
    const el = range();
    expect([el.min, el.max, el.step, el.value]).toEqual(['0', '4', '1', '3']);
    expect(el.getAttribute('aria-valuetext')).toBe('a = 1/2');
    expect(el.getAttribute('aria-label')).toContain('图 G');
    expect(host.querySelector('.name')!.textContent).toBe('调节 a = 1/2');
    expect(host.querySelector<HTMLButtonElement>('button')!.hidden).toBe(true); // at the default: no reset
  });

  it('a drag switches the drawing locally: no request, nothing sent, no recompile', () => {
    const net = watchNetwork();
    try {
      const f = fig();
      const ops = [[{ id: 'b1.u1.o1', at: 0, t: 0, dur: 500, k: 'fig.show', fig: 'G', ents: ['axes', 'f'] }, 1] as const] as never;
      const box = { w: 560, h: 316, dyaw: 0, dpitch: 0 };
      const before = plotSvg(f, ops, box);
      const seen: number[] = [];
      let redraws = 0;
      let drawn = before;
      // the host wiring: switch locally, redraw (Player.render() → the plot2d renderer)
      const onSlide = (i: number): void => {
        seen.push(i);
        slideTo(f, i);
        redraws++;
        drawn = plotSvg(f, ops, box);
      };
      render(<SliderBar name="G" fig={f} onSlide={onSlide} />);
      drag(range(), 0);
      expect(seen).toEqual([0]);
      expect(slideAt(f)).toBe(0);
      expect(redraws).toBe(1);
      expect(drawn).not.toBe(before);
      expect(range().getAttribute('aria-valuetext')).toBe('a = −1');
      expect(host.querySelector<HTMLButtonElement>('button')!.hidden).toBe(false);
      drag(range(), 4);
      drag(range(), 2);
      expect(seen).toEqual([0, 4, 2]);
      // reset goes back to the default and the drawing is the lesson's again
      act(() => host.querySelector<HTMLButtonElement>('button')!.click());
      expect(seen).toEqual([0, 4, 2, 3]);
      expect(drawn).toBe(before);
      expect(net.calls).toEqual([]);
    } finally {
      net.restore();
    }
  });

  it('controlled: shows the host value, clamped', () => {
    render(<SliderBar name="G" fig={fig()} value={9} onSlide={() => {}} />);
    expect(range().value).toBe('4');
  });

  it('renders nothing without a family', () => {
    render(<SliderBar name="G" fig={plain()} onSlide={() => {}} />);
    expect(host.innerHTML).toBe('');
  });

  it('SliderBars lists the figures that have a slider, optionally only the ones on the board', () => {
    const figs = { G: fig(), H: plain(), K: fig() };
    expect(sliderFigs(figs)).toEqual(['G', 'K']);
    expect(familyOf(figs.H)).toBeNull();
    const got: [string, number][] = [];
    render(<SliderBars figs={figs} only={new Set(['K'])} onSlide={(n, _f, i) => got.push([n, i])} />);
    expect(host.querySelectorAll('input[type="range"]')).toHaveLength(1);
    expect(host.querySelector('[data-testid="slider-K"]')).not.toBeNull();
    drag(range(), 1);
    expect(got).toEqual([['K', 1]]);
    render(<SliderBars figs={{ H: plain() }} onSlide={() => {}} />);
    expect(host.innerHTML).toBe('');
  });
});

describe('plainTex', () => {
  it.each([
    ['-\\frac{3}{2}', '−3/2'],
    ['\\frac{1}{2}', '1/2'],
    ['-\\frac{3 \\pi}{4}', '−3π/4'],
    ['\\pi', 'π'],
    ['-\\pi', '−π'],
    ['\\frac{\\sqrt{2}}{2}', '√2/2'],
    ['a_{1}', 'a₁'],
    ['2', '2'],
    ['\\frac{1 + \\sqrt{5}}{2}', '(1 + √5)/2'],
  ])('%s → %s', (tex, want) => expect(plainTex(tex)).toBe(want));
});
