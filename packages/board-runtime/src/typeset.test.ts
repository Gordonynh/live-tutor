import { describe, expect, it } from 'vitest';
import { mathMarkup, typesetMath } from './typeset';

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
