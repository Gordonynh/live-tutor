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
});
