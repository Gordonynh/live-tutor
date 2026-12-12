// v0.8 slider (WP8-E): the plot2d renderer draws `family.paths[i]` locally; everything else stays at the default.
import { describe, expect, it } from 'vitest';
import type { PlotFig } from '@lt/contracts';
import { goldenPlot } from '../golden';
import { familyFig, plot2dRenderer, plotFamily, plotSvg, slideAt, slideTo } from './plot2d';
import type { FigOp, FigOps } from './registry';

const line = (k: number): number[][][] => [[[-2, -2 * k], [0, 0], [2, 2 * k]]];
/** y = a·x for a in {-1, 0, 1, 2}, default a = 1; g does not use the parameter */
function slidFig(): PlotFig {
  return {
    kind: 'plot2d',
    window: { x0: -3, x1: 3, y0: -5, y1: 5 },
    xticks: [{ v: 1, tex: '1' }],
    yticks: [{ v: 1, tex: '1' }],
    curves: {
      f: { tex: 'f(x)', paths: line(1) as PlotFig['curves'][string]['paths'], family: { param: 'a', tex: 'a', values: [-1, 0, 1, 2], labels: ['-1', '0', '1', '2'], at: 2, paths: [line(-1), line(0), line(1), line(2)] as never } },
      g: { tex: 'g(x)', paths: [[[-2, 3], [2, 3]]] },
    },
    pts: { A: { x: 1, y: 1, on: 'f', xtex: '1', ytex: '1', slope: 1 } },
    pieces: { f: [{ x0: null, x1: null, dir: 'up', tex: '(-\\infty,+\\infty)' }] },
    span: null,
    tables: {},
  };
}
const box = { w: 560, h: 316, dyaw: 0, dpitch: 0 };
const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, fig: 'G', ...o }) as unknown as FigOp;
const done: FigOps = [[op({ k: 'fig.show', ents: ['axes', 'f', 'g', 'A'] }), 1]];
const curveD = (s: string, ent: string): string => {
  const at = s.indexOf(`<g data-ent="${ent}">`);
  return /d="([^"]+)"/.exec(s.slice(at))![1]!;
};

describe('plot2d slider', () => {
  it('finds the family and starts at the default', () => {
    const fig = slidFig();
    expect(plotFamily(fig)?.param).toBe('a');
    expect(slideAt(fig)).toBe(2);
    expect(plotFamily(goldenPlot())).toBeNull();
    expect(slideAt(goldenPlot())).toBe(0);
    expect(slideTo(goldenPlot(), 3)).toBe(0); // no slider: nothing to move
  });

  it('switches only the curves with a family, and only their paths', () => {
    const fig = slidFig();
    expect(familyFig(fig, 2)).toBe(fig); // the default is the figure itself
    const at0 = familyFig(fig, 0);
    expect(at0.curves.f!.paths).toEqual(line(-1));
    expect(at0.curves.g).toBe(fig.curves.g);
    expect(at0.pts).toBe(fig.pts);
    expect(at0.pieces).toBe(fig.pieces);
    expect(at0.window).toBe(fig.window);
    expect(familyFig(fig, 0)).toBe(at0); // built once per index
    expect(familyFig(fig, 99).curves.f!.paths).toEqual(line(2)); // clamped
    expect(familyFig(fig, -5).curves.f!.paths).toEqual(line(-1));
  });

  it('slideTo rounds and clamps, and the next render draws that value', () => {
    const fig = slidFig();
    const before = plotSvg(fig, done, box);
    expect(slideTo(fig, 3.4)).toBe(3);
    expect(slideAt(fig)).toBe(3);
    const after = plotSvg(fig, done, box);
    expect(curveD(after, 'f')).not.toBe(curveD(before, 'f'));
    expect(curveD(after, 'g')).toBe(curveD(before, 'g'));
    // the steeper line: y = 2x at x = 2 is at the top of the window band, block y smaller than for y = x
    const ys = (d: string): number[] => d.split(/[ML ,]+/).filter(Boolean).map(Number).filter((_, k) => k % 2 === 1);
    expect(Math.min(...ys(curveD(after, 'f')))).toBeLessThan(Math.min(...ys(curveD(before, 'f'))));
    // the point and its name stay where they are at the default value
    const point = (s: string): string => {
      const at = s.indexOf('<g data-ent="A">');
      return s.slice(at, s.indexOf('</g>', at));
    };
    expect(point(after)).toBe(point(before));
    expect(slideTo(fig, -7)).toBe(0);
    expect(slideTo(fig, Number.NaN)).toBe(2); // garbage = back to the default
    expect(plotSvg(fig, done, box)).toBe(before);
  });

  it('is per figure object: another lesson starts at its default', () => {
    const a = slidFig();
    const b = slidFig();
    slideTo(a, 0);
    expect(slideAt(a)).toBe(0);
    expect(slideAt(b)).toBe(2);
    expect(plot2dRenderer.svg(b, done, box)).toBe(plotSvg(slidFig(), done, box));
  });

  it('a figure without family renders as before', () => {
    const g = goldenPlot();
    const ops: FigOps = [[op({ k: 'fig.show', ents: ['axes', 'f'] }), 1]];
    expect(plotSvg(g, ops, box)).toBe(plot2dRenderer.svg(g, ops, box));
    expect(familyFig(g, 4)).toBe(g);
  });
});
