// chem renderer: one-line layout from separately typeset pieces, labels over atoms, bridges.
import { describe, expect, it } from 'vitest';
import type { ChemFig, ChemPart, ChemTerm } from '@lt/contracts';
import { goldenChem } from '../golden';
import { typesetMath } from '../typeset';
import { chemLayout, chemRenderer, partMath } from './chem';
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
    expect(L.arrow!.x).toBeGreaterThan(L.terms[1]!.x + L.terms[1]!.w - 0.01);
    expect(L.arrow!.x + L.arrow!.w).toBeLessThanOrEqual(L.terms[2]!.coef!.x + 0.01);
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
    expect(wire.xd).toBeCloseTo(mn - 4.5, 6); // the higher bridge on the outside
    expect(gain.xs).toBeCloseTo(mn + 4.5, 6);
    expect(wire.xs).toBeCloseTo(L.terms[1]!.parts[1]!.cx, 6); // alone above this atom
    const w = 13 * (2 + 0.3 + typesetMath('2\\times 5e^-').w);
    expect(gain.lx > wire.xs + 4 || gain.lx + w < wire.xs - 4).toBe(true);
    expect(gain.lx).toBeGreaterThan(gain.xs);
    expect(gain.lx + w).toBeLessThan(gain.xd);
  });

  it('draws the line first, then the head, then the label', () => {
    const early = svg([[show('bridge(Mn)'), 0.35]]);
    expect(early).toContain('stroke-dashoffset="0.5"');
    expect(early).not.toContain('得到');
    const late = svg([[show('bridge(Mn)'), 0.85]]);
    expect(late).toContain('stroke-dashoffset="0"');
    expect(late).toContain('<g opacity="0.5">');
    expect(late).toContain('得到');
    expect(late.match(/<path/g)!.length).toBeGreaterThan(early.match(/<path/g)!.length); // the arrow head
    // one continuous stroke: a dash pattern would restart on every sub-path
    const d = / d="([^"]+)" fill="none" stroke="[^"]+" stroke-width="1.6"/.exec(late)![1]!;
    expect(d.match(/M/g)).toHaveLength(1);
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
    expect(svg([[show('HCl'), 1]])).toContain('(浓)');
    expect(svg([[show('Cl2'), 1]])).toContain('\\uparrow');
  });

  it('replaces the arrow by the long equals', () => {
    const arrow = svg([[show('eqn'), 1]]);
    const eq = svg([[show('eqn'), 1], [show('eqsign'), 1]]);
    expect(arrow).not.toContain('data-ent="eqsign"');
    expect(eq).toContain('data-ent="eqsign"');
    expect(eq.match(/stroke-dashoffset="0"/g)).toHaveLength(2); // two strokes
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
