import { describe, expect, it } from 'vitest';
import type { Run } from '@lt/contracts';
import { golden } from './golden';
import { COLUMN_W, DEFAULT_LAYOUT, collectItems, estimateMeasurer, fragProgress, layoutColumn, type BoardItem } from './layout';

const utts = (id: 'p01' | 'p02') => golden(id).stanzas.flatMap((b) => b.utts);
const text = (runs: Run[], role: 'derive' | 'headline' = 'derive'): BoardItem => ({ id: 't', kind: 'text', role, runs });

describe('collectItems', () => {
  it('lists board items in order of first appearance; a figure is placed by its first op', () => {
    const items = collectItems(utts('p01'));
    // the formula and its "= value" are two lines: the value waits for the word that says it
    expect(items.map((i) => i.kind)).toEqual(['fig', 'text', 'text', 'math', 'math', 'text']);
    expect(items[0]).toMatchObject({ id: 'fig:F', fig: 'F' });
    expect(items[1]!.id).toBe('b2.u4.1');
    expect(items[5]).toMatchObject({ kind: 'text', role: 'conclusion' });
  });
});

describe('layoutColumn', () => {
  const layout = layoutColumn(collectItems(utts('p01')), estimateMeasurer);

  it('is a pure function of its input', () => {
    expect(layoutColumn(collectItems(utts('p01')), estimateMeasurer)).toEqual(layout);
  });

  it('stacks blocks top to bottom inside the 560-px column', () => {
    expect(layout.w).toBe(COLUMN_W);
    let y = 0;
    for (const b of layout.blocks) {
      expect(b.y).toBeGreaterThanOrEqual(y);
      y = b.y + b.h;
      expect(b.right).toBeLessThanOrEqual(COLUMN_W);
      for (const line of b.lines) for (const f of line.frags) expect(f.x).toBeGreaterThanOrEqual(DEFAULT_LAYOUT.padX - 0.01);
    }
    expect(layout.h).toBeGreaterThanOrEqual(y);
    expect(layout.blocks[0]).toMatchObject({ kind: 'fig', h: DEFAULT_LAYOUT.figH });
  });

  it('wraps a long line and never starts a line with closing punctuation', () => {
    const long = '因为底面是正方形，所以对角线互相垂直；又因为侧棱垂直于底面，所以它垂直于底面内的每一条直线。';
    const b = layoutColumn([text([{ t: 'text', s: long }])], estimateMeasurer).blocks[0]!;
    expect(b.lines.length).toBeGreaterThan(1);
    for (const line of b.lines) {
      const first = line.frags[0]!.s[0]!;
      expect('，。；').not.toContain(first);
      const right = Math.max(...line.frags.map((f) => f.x + f.w));
      expect(right).toBeLessThanOrEqual(COLUMN_W - DEFAULT_LAYOUT.padX + 23 + 0.01); // at most one hanging punctuation mark
    }
    expect(b.lines.map((l) => l.frags.map((f) => f.s).join('')).join('')).toBe(long);
    expect(b.lines[1]!.y).toBeGreaterThan(b.lines[0]!.y + 23);
  });

  it('keeps Latin words and formulas unbroken and mixes them on one baseline', () => {
    const b = layoutColumn([text([{ t: 'math', s: '\\angle BED' }, { t: 'text', s: ' 是二面角 ' }, { t: 'math', s: 'B\\text{-}PC\\text{-}D' }, { t: 'text', s: ' 的平面角' }])], estimateMeasurer).blocks[0]!;
    expect(b.lines).toHaveLength(1);
    expect(b.lines[0]!.frags.map((f) => f.kind)).toEqual(['math', 'text', 'math', 'text']);
    const fr = b.lines[0]!.frags;
    for (let i = 1; i < fr.length; i++) expect(fr[i]!.x).toBeCloseTo(fr[i - 1]!.x + fr[i - 1]!.w, 5);
    const narrow = layoutColumn([text([{ t: 'text', s: '所以 perpendicular bisector 很长很长很长很长很长很长很长很长' }])], estimateMeasurer, { w: 200 }).blocks[0]!;
    expect(narrow.lines.some((l) => l.frags.some((f) => f.s.includes('perpendicular')))).toBe(true);
    expect(narrow.lines.every((l) => !/perpendicula$|^r/.test(l.frags.map((f) => f.s).join('')))).toBe(true);
  });

  it('gives fragments consecutive reveal windows covering 0..1', () => {
    const b = layout.blocks[1]!; // the long derive line of b2.u4
    const frags = b.lines.flatMap((l) => l.frags);
    expect(frags[0]!.u0).toBe(0);
    expect(frags[frags.length - 1]!.u1).toBeCloseTo(1);
    for (let i = 1; i < frags.length; i++) expect(frags[i]!.u0).toBeCloseTo(frags[i - 1]!.u1);
    expect(fragProgress(frags[0]!, 0)).toBe(0);
    expect(fragProgress(frags[0]!, 1)).toBe(1);
    expect(fragProgress(frags[1]!, (frags[1]!.u0 + frags[1]!.u1) / 2)).toBeCloseTo(0.5);
  });

  it('centres a display formula and shrinks one that is too wide', () => {
    const m = layout.blocks.find((b) => b.kind === 'math')!;
    const f = m.lines[0]!.frags[0]!;
    expect(f.x + f.w / 2).toBeCloseTo(COLUMN_W / 2, 0);
    const wide = layoutColumn([{ id: 'm', kind: 'math', tex: 'a+b+c+d+e+f+g+h+i+j+k+l+m+n+o+p+q+r+s+t+u+v+w+x+y+z+a+b+c+d+e+f+g+h+i+j+k+l+m+n' }], estimateMeasurer).blocks[0]!;
    expect(wide.scale).toBeLessThan(1);
    expect(wide.right).toBeLessThanOrEqual(COLUMN_W - DEFAULT_LAYOUT.padX + 0.01);
  });

  it('lays out p02 as well', () => {
    const l2 = layoutColumn(collectItems(utts('p02')), estimateMeasurer);
    expect(l2.blocks.map((b) => b.kind)).toEqual(['fig', 'text', 'text', 'math', 'math', 'text']);
  });
});
