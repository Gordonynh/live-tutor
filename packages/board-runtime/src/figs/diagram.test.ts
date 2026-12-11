// diagram renderer (v0.5): the kernel's normalised drawing, flipped and centred; labels on their sides.
import { describe, expect, it } from 'vitest';
import type { DiagramFig, DiagramItem, LabelSide } from '@lt/contracts';
import { figRenderer } from './index';
import { DIAGRAM_MIN_H, DIAGRAM_PAD, LABEL_GAP, diagramFrame, diagramHeight, diagramRenderer, diagramSvg, itemPath, labelBox, parseDiagramEnts } from './diagram';
import type { FigOp } from './registry';

const item = (kind: DiagramItem['kind'], pts: [number, number][], extra: Partial<DiagramItem> = {}): DiagramItem => ({ kind, pts, right: false, label: null, at: null, side: null, ...extra });
// `box car (0,0) (4,2) "小车"`, `arrow f (4,1) (7,1) "$F$"`, `line ground (-1,0) (9,0)`, the kernel's scale 49.6
const CART: DiagramFig = {
  kind: 'diagram',
  w: 496,
  h: 99.2,
  scale: 49.6,
  pts: { A: [49.6, 49.6] },
  items: {
    car: item('box', [[49.6, 0], [248, 99.2]], { label: [{ t: 'text', s: '小车' }], at: [148.8, 49.6], side: 'c' }),
    f: item('arrow', [[248, 49.6], [396.8, 49.6]], { label: [{ t: 'math', s: 'F' }], at: [322.4, 49.6], side: 'n' }),
    ground: item('line', [[0, 0], [496, 0]]),
    label1: item('label', [[248, -29.8]], { label: [{ t: 'text', s: '光滑水平面' }], at: [248, -29.8], side: 's' }),
  },
};
const show = (ents: string[], p = 1): [FigOp, number] => [{ id: 'b1.u1.1', at: 0, t: 0, dur: 1000, k: 'fig.show', fig: 'S', ents }, p];
const box = (fig: DiagramFig) => ({ w: 560, h: diagramHeight(fig), dyaw: 0, dpitch: 0 });

describe('diagram', () => {
  it('is registered; the block holds the drawing plus room above and below', () => {
    expect(figRenderer('diagram')).toBe(diagramRenderer);
    expect(diagramHeight(CART)).toBe(Math.ceil(99.2 + 2 * DIAGRAM_PAD));
    expect(parseDiagramEnts(CART, 'all').map((e) => e.name)).toEqual(['car', 'f', 'ground', 'label1', 'A']);
    expect(parseDiagramEnts(CART, 'A')).toEqual([{ t: 'pt', name: 'A' }]);
    expect(parseDiagramEnts(CART, 'nope')).toEqual([]);
  });

  it('flips y and centres the drawing (one coordinate system for every item)', () => {
    const fr = diagramFrame(CART, box(CART));
    expect(fr.map([0, 0])).toEqual([32, (diagramHeight(CART) + 99.2) / 2]);
    expect(fr.map([496, 99.2])[1]).toBeCloseTo((diagramHeight(CART) - 99.2) / 2);
    // the arrow starts on the car's right side: same scale, same origin
    const car = itemPath(CART.items.car!, fr, 'a')!;
    const arrow = itemPath(CART.items.f!, fr, 'b')!;
    expect(car).toMatch(/^M/);
    expect(arrow).toMatch(/^M280(\.\d+)? /);
  });

  it('copes with degenerate drawings: a single point, a flat line, an extreme aspect ratio', () => {
    const dot: DiagramFig = { kind: 'diagram', w: 0, h: 0, scale: 1, pts: { O: [0, 0] }, items: {} };
    expect(diagramHeight(dot)).toBe(DIAGRAM_MIN_H);
    const svg = diagramSvg(dot, [show(['all'])], box(dot));
    expect(svg).toContain('cx="280" cy="48"');
    const flat: DiagramFig = { kind: 'diagram', w: 496, h: 0, scale: 49.6, pts: {}, items: { l: item('line', [[0, 0], [496, 0]]) } };
    expect(diagramHeight(flat)).toBe(DIAGRAM_MIN_H);
    expect(diagramSvg(flat, [show(['l'])], box(flat))).toContain('data-ent="l"');
    const tall: DiagramFig = { kind: 'diagram', w: 2.4, h: 240, scale: 24, pts: {}, items: { pole: item('line', [[1.2, 0], [1.2, 240]]) } };
    expect(diagramHeight(tall)).toBe(240 + 2 * DIAGRAM_PAD);
  });

  it('puts a label box on the side the kernel chose, 8 directions and the centre', () => {
    const at: [number, number] = [100, 100];
    const [w, h] = [40, 20];
    const g = LABEL_GAP;
    const want: Record<LabelSide, { x: number; y: number }> = {
      c: { x: 80, y: 90 },
      n: { x: 80, y: 100 - g - h },
      ne: { x: 100 + g, y: 100 - g - h },
      e: { x: 100 + g, y: 90 },
      se: { x: 100 + g, y: 100 + g },
      s: { x: 80, y: 100 + g },
      sw: { x: 100 - g - w, y: 100 + g },
      w: { x: 100 - g - w, y: 90 },
      nw: { x: 100 - g - w, y: 100 - g - h },
    };
    for (const side of Object.keys(want) as LabelSide[]) expect(labelBox(side, at, w, h)).toEqual(want[side]);
  });

  it('writes 示意 from the first op, shapes in the first 70 % and their labels in the last 30 %', () => {
    const b = box(CART);
    const early = diagramSvg(CART, [show(['car'], 0.5)], b);
    expect(early).toContain('>示意</text>');
    expect(early).toContain('data-ent="car"');
    expect(early).not.toContain('data-ent-label="car"');
    const late = diagramSvg(CART, [show(['car'], 0.85)], b);
    expect(late).toMatch(/data-ent-label="car"><g data-label opacity="0\.5"/);
    // a label item is its label: it shows from the start
    expect(diagramSvg(CART, [show(['label1'], 0.4)], b)).toMatch(/data-ent-label="label1"><g data-label opacity="0\.4"/);
    // declaration order whatever the op order
    const order = [...diagramSvg(CART, [show(['ground', 'car'])], b).matchAll(/data-ent="(\w+)"/g)].map((m) => m[1]);
    expect(order).toEqual(['car', 'ground']);
  });

  it('draws a right angle as a square and other angles as an arc at the vertex', () => {
    const fig: DiagramFig = { kind: 'diagram', w: 100, h: 100, scale: 1, pts: { A: [0, 0], B: [100, 0], C: [0, 100] }, items: { r: item('angle', [[100, 0], [0, 0], [0, 100]], { right: true }), t: item('angle', [[100, 0], [0, 0], [70, 70]]) } };
    const fr = diagramFrame(fig, box(fig));
    expect(itemPath(fig.items.r!, fr, 'r')!.match(/L/g)).toHaveLength(2);
    expect(itemPath(fig.items.t!, fr, 't')!.match(/L/g)).toHaveLength(12);
  });

  it('is deterministic and matches the snapshot', () => {
    const svg = diagramSvg(CART, [show(['all'])], box(CART));
    expect(diagramSvg(CART, [show(['all'])], box(CART))).toBe(svg);
    expect(svg).toMatchSnapshot();
  });
});
