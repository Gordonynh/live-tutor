import { describe, expect, it } from 'vitest';
import { GLYPH_GAP, glyphRuns, mathMarkup, typesetMath } from './typeset';

describe('typesetMath', () => {
  it('typesets every formula shape used by the lessons synchronously', () => {
    for (const tex of [
      'BD\\perp AC', '\\angle BED', 'B\\text{-}PC\\text{-}D', 'AC\\cap PA=A', '\\Rightarrow', '120^\\circ',
      '\\cos\\angle BED=\\dfrac{BE^2+DE^2-BD^2}{2\\cdot BE\\cdot DE}=- \\dfrac{1}{2}', '\\approx 54.7^\\circ',
      '\\arcsin{\\left(\\dfrac{\\sqrt{6}}{3} \\right)}', 'BCC_1B_1', '\\parallel\\triangle\\pi\\alpha\\theta\\because\\therefore\\subset\\in',
    ]) {
      const m = typesetMath(tex);
      expect(m.body, tex).toContain('<path');
      expect(m.body, tex).not.toContain('merror');
      expect(m.w, tex).toBeGreaterThan(0.5);
    }
  });

  it('reports sizes in em and is cached', () => {
    const frac = typesetMath('\\dfrac{2 \\sqrt{6}}{3}');
    expect(frac.h + frac.d).toBeGreaterThan(2);
    expect(frac.d).toBeGreaterThan(0.5);
    expect(typesetMath('BD\\perp AC').w).toBeGreaterThan(typesetMath('BD').w);
    expect(typesetMath('\\dfrac{2 \\sqrt{6}}{3}')).toBe(frac);
  });

  it('falls back instead of throwing on a TeX error', () => {
    const m = typesetMath('\\frac{1');
    expect(m.body).toContain('<text');
    expect(mathMarkup(m, 10, 20, 24, '#000')).toContain('<svg x="10"');
  });

  it('typesets chemical formulas with mhchem', () => {
    const whole = typesetMath('\\ce{2KMnO4 + 16HCl = 2KCl + 2MnCl2 + 5Cl2 ^ + 8H2O}');
    expect(whole.body).not.toContain('<text');
    expect(whole.body).toContain('\\mathrm{KMnO}');
    expect(whole.w).toBeGreaterThan(20);
    // pieces typeset one by one add up to the formula typeset whole (the chem figure relies on it)
    const sum = ['K', 'Mn', 'O4'].reduce((w, s) => w + typesetMath(`\\ce{${s}}`).w, 0);
    expect(sum).toBeCloseTo(typesetMath('\\ce{KMnO4}').w, 3);
    expect(typesetMath('\\ce{O4}').d).toBeGreaterThan(typesetMath('\\ce{O}').d); // the subscript hangs below
    for (const s of ['(', ')2', 'Cl2', 'SO4^2-', 'Fe^3+']) expect(typesetMath(`\\ce{${s}}`).body, s).not.toContain('<text');
  });
});

describe('MathSvg.glyphRuns (v0.6)', () => {
  it('splits a formula into runs left to right, inside its box', () => {
    const m = typesetMath('x^2-3x-4<0');
    const runs = m.glyphRuns;
    // x² | − | 3x | − | 4 | < | 0: the superscript stays with its base, 3 and x touch
    expect(runs).toHaveLength(7);
    for (let i = 1; i < runs.length; i++) expect(runs[i]!.x0 - runs[i - 1]!.x1).toBeGreaterThan(GLYPH_GAP);
    expect(runs[0]!.x0).toBeGreaterThanOrEqual(0);
    expect(runs[runs.length - 1]!.x1).toBeLessThanOrEqual(m.w + 1e-6);
    for (const r of runs) {
      expect(r.y0).toBeGreaterThanOrEqual(-0.05);
      expect(r.y1).toBeLessThanOrEqual(m.h + m.d + 0.05);
      expect(r.x1).toBeGreaterThan(r.x0);
    }
    // the superscript 2 reaches higher than the minus
    expect(runs[0]!.y0).toBeLessThan(runs[1]!.y0);
  });

  it('keeps a subscript with its base and a fraction as one run (numerator over denominator)', () => {
    expect(typesetMath('a_{10}=29').glyphRuns).toHaveLength(3);
    const frac = typesetMath('\\dfrac{2\\sqrt{6}}{3}');
    expect(frac.glyphRuns.length).toBeGreaterThanOrEqual(1);
    const all = frac.glyphRuns;
    expect(all[0]!.y1 - all[0]!.y0).toBeGreaterThan(1); // spans both lines of the fraction
  });

  it('is deterministic and cached with the formula', () => {
    expect(typesetMath('a_n=3n-1').glyphRuns).toBe(typesetMath('a_n=3n-1').glyphRuns);
    const m = typesetMath('a_n=3n-1');
    const [, minY] = m.viewBox.split(' ').map(Number);
    expect(glyphRuns(m.body, Number(m.viewBox.split(' ')[0]), minY!)).toEqual(m.glyphRuns);
  });

  it('follows nested translate / scale and relative path commands', () => {
    const body = '<g transform="scale(1,-1)"><g transform="translate(1000,0) scale(0.5)"><path d="M0 0l200 0l0 200z"></path></g><path d="M3000-100H3200V-300Z"></path></g>';
    expect(glyphRuns(body, 0, -1000)).toEqual([
      { x0: 1, x1: 1.1, y0: 0.9, y1: 1 },
      { x0: 3, x1: 3.2, y0: 1.1, y1: 1.3 },
    ]);
    // only rules (no glyph path): the rules count
    expect(glyphRuns('<rect x="0" y="0" width="500" height="60"></rect>', 0, -1000)).toEqual([{ x0: 0, x1: 0.5, y0: 1, y1: 1.06 }]);
  });

  it('gives a formula that fails to typeset one run over its whole box', () => {
    const m = typesetMath('\\frac{1');
    expect(m.glyphRuns).toEqual([{ x0: 0, x1: m.w, y0: 0, y1: 1 }]);
    expect(m.failed).toBe(true);
    expect(typesetMath('x').failed).toBeUndefined();
  });
});
