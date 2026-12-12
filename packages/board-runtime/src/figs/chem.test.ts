// chem renderer: layout from separately typeset pieces (one line, or broken when too long), labels
// over atoms, bridges, and the room the block keeps for them.
import { describe, expect, it } from 'vitest';
import type { ChemFig, ChemPart, ChemTerm } from '@lt/contracts';
import { goldenChem } from '../golden';
import { typesetMath } from '../typeset';
import { bridgePath, chemLayout, chemRenderer, partMath } from './chem';
import type { FigOp, FigOps } from './registry';

const fig = goldenChem();
const op = (o: Record<string, unknown>): FigOp => ({ id: 'x.1', at: 0, t: 0, dur: 500, fig: 'R', ...o }) as unknown as FigOp;
const show = (...ents: string[]): FigOp => op({ k: 'fig.show', ents });
const svg = (ops: FigOps, f: ChemFig = fig): string => chemRenderer.svg(f, ops, { w: 560, h: chemRenderer.height(f), dyaw: 0, dpitch: 0 });
const part = (s: string, el: string | null = null, ox: string | null = null): ChemPart => ({ s, el, ox });
const term = (id: string, side: 'l' | 'r', coef: number, parts: ChemPart[], tag: string | null = null, state: ChemTerm['state'] = null): ChemTerm => ({ id, side, coef, parts, tag, state });

describe('chem layout', () => {
  const L = chemLayout(fig);

  it('puts the equation on one line inside the column, left to right', () => {
    expect(L.size).toBeGreaterThan(15);
    expect(L.size).toBeLessThanOrEqual(22);
    let x = 14;
    L.terms.forEach((t, i) => {
      if (t.coef) {
        expect(t.coef.x).toBeGreaterThanOrEqual(x - 0.01);
        expect(t.coef.x + t.coef.w).toBeLessThanOrEqual(t.x);
      }
      expect(t.x, fig.terms[i]!.id).toBeGreaterThanOrEqual(x - 0.01);
      t.parts.forEach((p, k) => {
        expect(p.x).toBeCloseTo(k ? t.parts[k - 1]!.x + t.parts[k - 1]!.w : t.x, 6); // pieces touch
      });
      x = t.x + t.w;
    });
    expect(x).toBeLessThanOrEqual(560 - 14 + 0.01);
    expect(L.lines).toHaveLength(1);
    expect(L.terms.every((t) => t.line === 0)).toBe(true);
    // the arrow / equals stroke has the same clear space on both sides (review defect 13): the tag
    // `(浓)` before it is measured glyph by glyph, not estimated
    const before = L.arrow!.x - (L.terms[1]!.x + L.terms[1]!.w);
    const after = L.terms[2]!.coef!.x - (L.arrow!.x + L.arrow!.w);
    expect(before).toBeCloseTo(0.5 * L.size, 6);
    expect(after).toBeCloseTo(before, 6);
    expect(chemLayout(fig)).toBe(L); // cached: the same figure is laid out once
    expect(chemRenderer.height(fig)).toBe(L.h);
  });

  it('reserves the coefficient slots, so nothing moves when one appears', () => {
    const pos = (s: string): string[] => [...s.matchAll(/data-term="[^"]+" data-x="[\d.]+" data-w="[\d.]+"/g)].map((m) => m[0]);
    expect(pos(svg([[show('eqn'), 1]]))).toEqual(pos(svg([[show('eqn', 'coefs', 'eqsign', 'bridge(Mn)'), 1]])));
    // a coefficient 1 has no slot and draws nothing
    const one: ChemFig = { ...fig, terms: fig.terms.map((t) => (t.id === 'KCl' ? { ...t, coef: 1 } : t)) };
    expect(chemLayout(one).terms[2]!.coef).toBeNull();
    expect(svg([[show('eqn', 'coefs', 'coef(KCl)'), 1]], one).match(/data-coef=/g)).toHaveLength(5);
  });

  it('centres an oxidation state over the element symbol, not over its subscript', () => {
    const s = svg([[show('eqn', 'ox(O)', 'ox(Cl,MnCl2)'), 1]]);
    const at = (key: string): number => {
      const m = new RegExp(`<svg x="([\\d.]+)" y="[\\d.]+" width="([\\d.]+)"[^>]*data-ox="${key}"`).exec(s)!;
      return Number(m[1]) + Number(m[2]) / 2;
    };
    const o4 = L.terms[0]!.parts[2]!; // "O4"
    expect(at('KMnO4:2')).toBeCloseTo(o4.x + (typesetMath('\\ce{O}').w * L.size) / 2, 1);
    expect(at('KMnO4:2')).toBeLessThan(o4.x + o4.w / 2 - 2);
    const cl2 = L.terms[3]!.parts[1]!; // "Cl2" in MnCl2
    expect(at('MnCl2:1')).toBeCloseTo(cl2.cx, 1);
    expect(s.match(/data-ox=/g)).toHaveLength(3); // O in KMnO4 and H2O, Cl in MnCl2
    // above the formula, below the bridges
    expect(L.oxBase).toBeLessThan(L.base - 0.7 * L.size);
    expect(L.oxBase).toBeGreaterThan(Math.max(...L.bridges.filter((b) => b.b.above).map((b) => b.y0)));
  });

  it('typesets lone charges as superscripts', () => {
    expect(partMath('^3+').w).toBeCloseTo(partMath('^2-').w, 3);
    expect(partMath('^3+').body).not.toContain('<text');
    expect(partMath('^+').w).toBeLessThan(partMath('^2+').w);
    expect(partMath('O4').body).toContain('\\mathrm{O}');
    const ion: ChemFig = { kind: 'chem', arrow: '->', bridges: [], terms: [term('Fe_3p', 'l', 2, [part('Fe', 'Fe', '+3'), part('^3+')]), term('Fe', 'l', 1, [part('Fe', 'Fe', '0')]), term('Fe_2p', 'r', 3, [part('Fe', 'Fe', '+2'), part('^2+')])] };
    const s = svg([[show('eqn', 'coefs', 'ox(Fe)'), 1]], ion);
    expect(s.match(/data-term=/g)).toHaveLength(3);
    expect(s.match(/data-ox=/g)).toHaveLength(3);
    expect(chemRenderer.height(ion)).toBeLessThan(chemRenderer.height(fig)); // no bridge levels to reserve
  });
});

describe('chem bridges', () => {
  const L = chemLayout(fig);
  const [gain, loss, wire] = [L.bridges[0]!, L.bridges[1]!, L.bridges[2]!];

  it('runs the gain bridge above, the loss bridge below and the wire one level higher', () => {
    expect(gain.y1).toBeLessThan(gain.y0);
    expect(gain.y0).toBeLessThan(L.base - L.size);
    expect(loss.y1).toBeGreaterThan(loss.y0);
    expect(loss.y0).toBeGreaterThan(L.base);
    expect(wire.y1).toBeLessThan(gain.ly - 13); // clear of the gain label
    expect(wire.ly).toBeGreaterThan(12);
    expect(loss.ly).toBeLessThan(L.h - 4);
    // from Mn of KMnO4 to Mn of MnCl2, from Cl of HCl to Cl2
    expect(gain.xd).toBeCloseTo(L.terms[3]!.parts[0]!.cx, 6);
    expect(loss.xs).toBeCloseTo(L.terms[1]!.parts[1]!.cx, 6);
    expect(loss.xd).toBeCloseTo(L.terms[4]!.parts[0]!.cx, 6);
  });

  it('separates legs that share an atom and keeps a label off the legs that cross its line', () => {
    const mn = L.terms[0]!.parts[1]!.cx;
    expect(wire.xd).toBeCloseTo(mn - 6, 6); // the higher bridge on the outside
    expect(gain.xs).toBeCloseTo(mn + 6, 6);
    // the two legs stand on either side of the middle of the "+7" over Mn, and end clear above it
    const ox = typesetMath('+7');
    expect(L.oxBase - ox.h * L.size * 0.62 - wire.yd).toBeGreaterThanOrEqual(6);
    expect(wire.head).toBe(1);
    expect(loss.head).toBe(-1);
    expect(wire.xs).toBeCloseTo(L.terms[1]!.parts[1]!.cx, 6); // alone above this atom
    const w = 13 * (2 + 0.3 + typesetMath('2\\times 5e^-').w);
    expect(gain.lx > wire.xs + 4 || gain.lx + w < wire.xs - 4).toBe(true);
    expect(gain.lx).toBeGreaterThan(gain.xs);
    expect(gain.lx + w).toBeLessThan(gain.xd);
  });

  it('draws the wire and its head in one stroke first, then the label', () => {
    const early = svg([[show('bridge(Mn)'), 0.35]]);
    expect(early).toMatch(/data-wire data-tip=/); // half drawn: the pen is on it
    expect(early).not.toContain('得到');
    const late = svg([[show('bridge(Mn)'), 0.85]]);
    expect(late).not.toMatch(/data-wire data-tip=/);
    expect(late).toContain('<g opacity="0.5">');
    expect(late).toContain('得到');
    // one continuous stroke: every width band starts where the one before it ended
    const bands = [...late.matchAll(/<path d="([^"]+)"[^>]*data-wire/g)].map((m) => m[1]!);
    expect(bands.length).toBeGreaterThan(0);
    for (let i = 1; i < bands.length; i++) {
      const prevEnd = bands[i - 1]!.match(/[ML]([\d.-]+ [\d.-]+)$/)![1];
      expect(bands[i]!.startsWith(`M${prevEnd}`)).toBe(true);
    }
  });
});

describe('chem reveal', () => {
  it('writes the skeleton left to right and single terms on their own', () => {
    const half = svg([[show('eqn'), 0.5]]);
    expect(half).toContain('data-term="KMnO4"');
    expect(half).not.toContain('data-term="H2O"');
    expect(half).not.toContain('data-coef=');
    const two = svg([[show('KMnO4', 'HCl'), 1]]);
    expect(two.match(/data-term=/g)).toHaveLength(2);
    expect(two).toContain('data-latex="+"'); // the plus between two terms that are both there
    expect(svg([[show('KMnO4', 'KCl'), 1]])).not.toContain('data-latex="+"');
    const hcl = svg([[show('HCl'), 1]]);
    expect(hcl).toContain('>浓</text>');
    expect(hcl).toContain('data-latex="("');
    expect(hcl).toContain('data-latex=")"');
    const aq: ChemFig = { kind: 'chem', arrow: '->', bridges: [], terms: [term('NaCl', 'l', 1, [part('Na', 'Na'), part('Cl', 'Cl')], 'aq'), term('Na', 'r', 1, [part('Na', 'Na')])] };
    expect(svg([[show('eqn'), 1]], aq)).toContain('data-latex="(\\mathrm{aq})"'); // a Latin tag is one formula
    expect(svg([[show('Cl2'), 1]])).toContain('\\uparrow');
  });

  it('replaces the arrow by the long equals', () => {
    const arrow = svg([[show('eqn'), 1]]);
    const eq = svg([[show('eqn'), 1], [show('eqsign'), 1]]);
    expect(arrow).not.toContain('data-ent="eqsign"');
    expect(eq).toContain('data-ent="eqsign"');
    // two bars, drawn one after the other: at a third, the first is being drawn and the second not yet
    const third = svg([[show('eqn'), 1], [show('eqsign'), 0.45]]);
    expect(third).toContain('data-tip');
    expect(eq.slice(eq.indexOf('data-ent="eqsign"'))).not.toContain('data-tip');
    expect(eq.length).not.toBe(arrow.length);
    // a reaction written with = from the start has no arrow at all
    expect(svg([[show('eqn'), 1]], { ...fig, arrow: '=' })).toContain('data-ent="eqsign"');
  });

  it('flashes terms, coefficients, states and bridges without leaving a trace', () => {
    const base: FigOps = [[show('eqn', 'coefs', 'ox(Mn)', 'bridge(Mn)', 'bridge(Cl)'), 1]];
    const still = svg(base);
    for (const ent of ['Cl2', 'coef(HCl)', 'coefs', 'ox(Mn)', 'ox(Cl,HCl)', 'bridge(Cl)', 'wire', 'eqn', 'eqsign']) {
      const mid = svg([...base, [op({ k: 'fig.pulse', ents: [ent] }), 0.3]]);
      expect(mid.length, ent).toBeGreaterThan(still.length);
      expect(mid.match(/data-coef=/g), ent).toHaveLength(6); // a flash adds no second coefficient
      expect(svg([...base, [op({ k: 'fig.pulse', ents: [ent] }), 1]]), ent).toBe(still);
    }
    expect(svg([...base, [op({ k: 'fig.pulse', ents: ['Xe', 'coef(Xe)', 'ox(Xe)'] }), 0.3]])).toBe(still); // unknown names are ignored
  });
});

// 2KMnO4 + 10FeSO4 + 8H2SO4 = K2SO4 + 2MnSO4 + 5Fe2(SO4)3 + 8H2O: too long for one line
const long: ChemFig = {
  kind: 'chem',
  arrow: '->',
  terms: [
    term('KMnO4', 'l', 2, [part('K', 'K', '+1'), part('Mn', 'Mn', '+7'), part('O4', 'O', '-2')]),
    term('FeSO4', 'l', 10, [part('Fe', 'Fe', '+2'), part('S', 'S', '+6'), part('O4', 'O', '-2')]),
    term('H2SO4', 'l', 8, [part('H2', 'H', '+1'), part('S', 'S', '+6'), part('O4', 'O', '-2')]),
    term('K2SO4', 'r', 1, [part('K2', 'K', '+1'), part('S', 'S', '+6'), part('O4', 'O', '-2')]),
    term('MnSO4', 'r', 2, [part('Mn', 'Mn', '+2'), part('S', 'S', '+6'), part('O4', 'O', '-2')]),
    term('Fe2SO43', 'r', 5, [part('Fe2', 'Fe', '+3'), part('('), part('S', 'S', '+6'), part('O4', 'O', '-2'), part(')3')]),
    term('H2O', 'r', 8, [part('H2', 'H', '+1'), part('O', 'O', '-2')]),
  ],
  bridges: [
    { id: 'bridge(Mn)', style: 'double', src: [0, 1], dst: [4, 0], above: true, label: [{ t: 'text', s: '得到 ' }, { t: 'math', s: '2\\times 5e^-' }] },
    { id: 'bridge(Fe)', style: 'double', src: [1, 0], dst: [5, 0], above: false, label: [{ t: 'text', s: '失去 ' }, { t: 'math', s: '10\\times e^-' }] },
    { id: 'wire', style: 'single', src: [1, 0], dst: [0, 1], above: true, label: [{ t: 'math', s: '10e^-' }] },
  ],
};

describe('a long equation', () => {
  const L = chemLayout(long);
  const [gain, loss, wire] = [L.bridges[0]!, L.bridges[1]!, L.bridges[2]!];

  it('is broken at the arrow instead of being shrunk', () => {
    expect(L.lines).toHaveLength(2);
    expect(L.terms.map((t) => t.line)).toEqual([0, 0, 0, 1, 1, 1, 1]);
    expect(L.arrow!.line).toBe(1);
    expect(L.size).toBeGreaterThanOrEqual(17); // on one line it would have to be smaller than that
    expect(L.size).toBeLessThanOrEqual(22);
    for (const t of L.terms) {
      expect(t.coef?.x ?? t.x).toBeGreaterThanOrEqual(14 - 0.01);
      expect(t.x + t.w).toBeLessThanOrEqual(560 - 14 + 0.01);
    }
    // the second line starts with the arrow, set in from the left end of the first
    expect(L.arrow!.x).toBeGreaterThan(L.terms[0]!.coef!.x + L.size);
    expect(L.arrow!.x + L.arrow!.w).toBeLessThan(L.terms[3]!.x);
    expect(L.lines[1]!.base).toBeGreaterThan(L.lines[0]!.legBottom);
    expect(L.h).toBeGreaterThan(L.lines[1]!.legBottom);
    // short equations are untouched
    expect(chemLayout(fig).lines).toHaveLength(1);
  });

  it('runs a bridge between two lines around the outside, not through the gap', () => {
    const gap: [number, number] = [L.lines[0]!.legBottom, L.lines[1]!.legTop];
    for (const bx of [gain, loss]) {
      expect(bx.zones.map((z) => [z.line, z.side])).toEqual([[0, 'up'], [1, 'down']]);
      expect(bx.y0).toBe(L.lines[0]!.legTop); // up out of the reactant line
      expect(bx.yd).toBe(L.lines[1]!.legBottom); // and up into the product line from below
      expect(bx.head).toBe(-1);
      expect(bx.y1).toBeLessThan(bx.y0);
      expect(bx.y2).toBeGreaterThan(bx.yd);
      expect(bx.over).toBe(0);
      // down the side of the equation, clear of every line, inside the block
      expect(bx.xm).not.toBeNull();
      const [lo, hi] = [Math.min(...L.terms.map((t) => t.coef?.x ?? t.x)), Math.max(...L.terms.map((t) => t.x + t.w))];
      expect(bx.xm! < lo - 4 || bx.xm! > hi + 4).toBe(true);
      expect(bx.xm!).toBeGreaterThan(0);
      expect(bx.xm!).toBeLessThan(560);
      // no horizontal stroke in the gap between the lines
      const path = bridgePath(bx);
      path.slice(1).forEach((q, j) => {
        if (q[1] === path[j]![1]) expect(q[1] < gap[0] || q[1] > gap[1]).toBe(true);
      });
    }
    // the gain runs down the left, the loss down the right: neither has to cross the other
    expect(gain.xm!).toBeLessThan(L.terms[0]!.coef!.x);
    expect(loss.xm!).toBeGreaterThan(L.terms[6]!.x + L.terms[6]!.w);
    expect([gain.level, loss.level]).toEqual([1, 1]); // so they share their levels
    expect(L.lines[0]!.up).toBe(2);
    expect(L.lines[1]!.down).toBe(1);
    expect(L.lines[0]!.down).toBe(0); // nothing is kept between the lines
    expect(L.lines[1]!.up).toBe(0);
    expect(L.lines[1]!.legTop - L.lines[0]!.legBottom).toBeLessThan(20);
    // the single-line bridge runs beyond the gain over the reactants
    expect([wire.line, wire.side, wire.level]).toEqual([0, 'up', 2]);
    expect(wire.y1).toBeLessThan(gain.y1);
    // a label never sits on a leg or on a run down the side
    const s = svg([[show('eqn', 'coefs', 'eqsign', 'bridge(Mn)', 'bridge(Fe)', 'wire'), 1]], long);
    expect(s.match(/data-bridge=/g)).toHaveLength(3);
    expect(s.match(/data-term=/g)).toHaveLength(7);
  });
});

// the golden p04 equation (2KMnO4 + 16HCl(浓) = 2KCl + 2MnCl2 + 5Cl2↑ + 8H2O with a double bridge)
// in narrower columns
describe('an equation with bridges in a narrow column', () => {
  it('is written smaller rather than broken while it stays legible', () => {
    const one = chemLayout(fig, 480);
    expect(one.lines).toHaveLength(1);
    expect(one.size).toBeLessThan(17); // a bridgeless equation would be broken here
    expect(one.size).toBeGreaterThanOrEqual(15);
    expect(one.bridges.every((bx) => bx.xm === null && bx.zones.length === 1)).toBe(true);
  });

  for (const w of [400, 340]) {
    it(`broken at ${w} px, draws both bridges outside the two lines`, () => {
      const L = chemLayout(fig, w);
      expect(L.lines).toHaveLength(2);
      expect(L.size).toBeGreaterThanOrEqual(15);
      const [top, bottom] = [L.lines[0]!.legBottom, L.lines[1]!.legTop];
      const [gain, loss] = [L.bridges[0]!, L.bridges[1]!];
      for (const bx of [gain, loss]) {
        const path = bridgePath(bx);
        // every point of the stroke is over the first line, under the second, or beside both
        const [lo, hi] = [Math.min(...L.terms.map((t) => t.coef?.x ?? t.x)), Math.max(...L.terms.map((t) => t.x + t.w))];
        path.slice(1).forEach((q, j) => {
          const p = path[j]!;
          const inGap = Math.max(p[1], q[1]) > top && Math.min(p[1], q[1]) < bottom;
          if (inGap) expect(p[0] === q[0] && (p[0] < lo || p[0] > hi), `${bx.b.id} ${j}`).toBe(true);
          expect(Math.min(p[0], q[0])).toBeGreaterThanOrEqual(0);
          expect(Math.max(p[0], q[0])).toBeLessThanOrEqual(w);
        });
        expect(Math.min(...path.map((q) => q[1]))).toBeGreaterThanOrEqual(0); // inside the block
        expect(Math.max(...path.map((q) => q[1]))).toBeLessThanOrEqual(L.h);
      }
      // the gain label over the first line or under the second, the loss label under the second
      expect(loss.ly).toBeGreaterThan(L.lines[1]!.base);
      expect(gain.ly < L.lines[0]!.oxBase - 10 || gain.ly > L.lines[1]!.base).toBe(true);
      // the block keeps the room: its height covers the strokes and nothing is drawn outside
      expect(chemRenderer.extra!(fig, [[show('eqn', 'bridge(Mn)', 'bridge(Cl)', 'wire'), 1]], { w, h: L.h, dyaw: 0, dpitch: 0 })).toEqual({ top: 0, bottom: 0 });
      const s = chemRenderer.svg(fig, [[show('eqn', 'coefs', 'eqsign', 'bridge(Mn)', 'bridge(Cl)'), 1]], { w, h: L.h, dyaw: 0, dpitch: 0 });
      expect(s.match(/data-bridge=/g)).toHaveLength(2);
    });
  }

  it('keeps no room above the first line for a bridge between the lines the lesson never shows there', () => {
    const used = new Set(['eqn', 'bridge(Mn)', 'bridge(Cl)']);
    const L = chemLayout(fig, 340, used);
    const all = chemLayout(fig, 340);
    expect(all.h - L.h).toBe(37); // the single-line bridge's level only
    expect(L.bridges[2]!.overUp).toBe(37);
    expect(L.bridges[0]!.over).toBe(0);
    expect(L.bridges[1]!.over).toBe(0);
  });
});

describe('room for bridges', () => {
  const used = new Set(['eqn', 'bridge(Mn)', 'bridge(Cl)']); // what p04 shows on its main track
  const L = chemLayout(fig, 560, used);
  const all = chemLayout(fig);
  const box = { w: 560, h: L.h, dyaw: 0, dpitch: 0, used };

  it('keeps no empty level for a bridge the lesson never shows', () => {
    expect(all.h - L.h).toBe(37); // one level
    expect(chemRenderer.height(fig, used)).toBe(L.h);
    expect(L.lines[0]!.up).toBe(1);
    expect(all.lines[0]!.up).toBe(2);
    const [gain, loss, wire] = [L.bridges[0]!, L.bridges[1]!, L.bridges[2]!];
    expect([gain.over, loss.over, wire.over]).toEqual([0, 0, 37]);
    expect(wire.y1).toBeLessThan(0); // it would run above the block
    expect(chemLayout(fig, 560, new Set(['eqn'])).h).toBe(L.h - 37 - 41); // no bridge at all: neither level, nor the gap under the lower one
    expect(L.terms.map((t) => t.x)).toEqual(all.terms.map((t) => t.x)); // only the height differs
  });

  it('opens the block while an answer draws that bridge', () => {
    const base: FigOps = [[show('eqn', 'coefs', 'bridge(Mn)', 'bridge(Cl)'), 1]];
    expect(chemRenderer.extra!(fig, base, box)).toEqual({ top: 0, bottom: 0 });
    expect(chemRenderer.extra!(fig, [...base, [show('wire'), 1]], box)).toEqual({ top: 37, bottom: 0 });
    const mid = chemRenderer.extra!(fig, [...base, [show('wire'), 0.05]], box).top;
    expect(mid).toBeGreaterThan(0);
    expect(mid).toBeLessThan(37); // it slides open
    expect(chemRenderer.extra!(fig, [...base, [show('wire'), 1]], { ...box, h: all.h, used: undefined })).toEqual({ top: 0, bottom: 0 });
    // a flash alone does not draw outside the block
    const still = chemRenderer.svg(fig, base, box);
    expect(chemRenderer.svg(fig, [...base, [op({ k: 'fig.pulse', ents: ['wire'] }), 0.3]], box)).toBe(still);
    expect(chemRenderer.svg(fig, [...base, [show('wire'), 1]], box)).toContain('data-bridge="wire"');
  });
});

describe('neighbouring state labels', () => {
  const L = chemLayout(fig);
  const spans = (s: string): Map<string, [number, number]> =>
    new Map([...s.matchAll(/<svg x="([\d.-]+)" y="[\d.-]+" width="([\d.]+)"[^>]*data-ox="([^"]+)"/g)].map((m) => [m[3]!, [Number(m[1]), Number(m[1]) + Number(m[2])]]));

  it('move apart instead of running into each other', () => {
    const [h, cl] = [L.terms[1]!.parts[0]!.cx, L.terms[1]!.parts[1]!.cx]; // H and Cl of HCl: narrow neighbours
    const mid = (r: [number, number]): number => (r[0] + r[1]) / 2;
    const one = spans(svg([[show('eqn', 'ox(Cl,HCl)'), 1]]));
    expect(mid(one.get('HCl:1')!)).toBeCloseTo(cl, 1); // alone: over its symbol
    const two = spans(svg([[show('eqn', 'ox(H,HCl)', 'ox(Cl,HCl)'), 1]]));
    const [a, b] = [two.get('HCl:0')!, two.get('HCl:1')!];
    expect(cl - (b[1] - b[0]) / 2 - (h + (a[1] - a[0]) / 2)).toBeLessThan(2); // centred on their symbols they would all but touch
    expect(b[0] - a[1]).toBeCloseTo(3, 1); // now they stand 3 px apart
    expect(mid(a) + mid(b)).toBeCloseTo(h + cl, 1); // pushed apart by the same amount
    expect(Math.abs(mid(a) - h)).toBeLessThan(4); // and still over their own symbols
    // labels with room between them are not touched: K, Mn and O of KMnO4
    const three = spans(svg([[show('eqn', 'ox(K,KMnO4)', 'ox(Mn,KMnO4)', 'ox(O,KMnO4)'), 1]]));
    L.terms[0]!.parts.forEach((part, i) => expect(mid(three.get(`KMnO4:${i}`)!), `KMnO4:${i}`).toBeCloseTo(part.cx, 1));
  });

  it('slide aside as a neighbour fades in, and leave far labels alone', () => {
    const at = (p: number): number => spans(svg([[show('eqn', 'ox(Mn)', 'ox(Cl)'), 1], [show('ox(H,HCl)'), p]])).get('HCl:1')![0];
    const alone = spans(svg([[show('eqn', 'ox(Mn)', 'ox(Cl)'), 1]]));
    expect(at(0.02)).toBeCloseTo(alone.get('HCl:1')![0], 0);
    expect(at(0.3)).toBeGreaterThan(at(0.02));
    expect(at(1)).toBeGreaterThan(at(0.3));
    expect(at(1)).toBe(at(0.5)); // settled once the newcomer is half in
    const withH = spans(svg([[show('eqn', 'ox(Mn)', 'ox(Cl)', 'ox(H,HCl)'), 1]]));
    for (const key of ['KMnO4:1', 'MnCl2:0', 'Cl2:0']) expect(withH.get(key), key).toEqual(alone.get(key));
    // a flash of a label follows it to where it stands now
    const flash = (ops: FigOps): number => Number(/<rect x="([\d.]+)"/.exec(svg([...ops, [op({ k: 'fig.pulse', ents: ['ox(Cl,HCl)'] }), 0.3]]))![1]);
    expect(flash([[show('eqn', 'ox(Cl)', 'ox(H,HCl)'), 1]])).toBeGreaterThan(flash([[show('eqn', 'ox(Cl)'), 1]]));
  });
});
