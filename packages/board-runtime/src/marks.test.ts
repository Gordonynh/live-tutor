// v0.5 marks: inline emphasis geometry, character ranges of #tag blocks, line marks, vet marks.
import { describe, expect, it } from 'vitest';
import type { OpLineMark, Run } from '@lt/contracts';
import { DEFAULT_LAYOUT, VET_MARK_W, estimateMeasurer, layoutColumn, spanBoxes, texCutOk, vetSpot, type Block, type BoardItem } from './layout';
import { EMPHASIS_ALT, EMPHASIS_COLORS, VET_WHY_ZH, annotProgress, emphasisColor, inlineAnnots, lineMarkGeom, markBoxPaths, markPathsSvg, vetLabel, vetMarkSvg } from './marks';

const m = estimateMeasurer;
const block = (item: BoardItem): Block => layoutColumn([item], m).blocks[0]!;
const jot = (runs: Run[], extra: Partial<Extract<BoardItem, { kind: 'text' }>> = {}): Block => block({ id: 'b1.u1.1', kind: 'text', role: 'derive', runs, ...extra });
const r = (n: number): number => Math.round(n * 100) / 100;

// `@1 jot derive #k1 := 已知 $a_1=2$，**公差** $d=3$，[[首项]]为 2`
const RUNS: Run[] = [
  { t: 'text', s: '已知 ' },
  { t: 'math', s: 'a_1=2' },
  { t: 'text', s: '，' },
  { t: 'text', s: '公差', mark: 'stress' },
  { t: 'text', s: ' ' },
  { t: 'math', s: 'd=3' },
  { t: 'text', s: '，' },
  { t: 'text', s: '首项', mark: 'ring' },
  { t: 'text', s: '为 ' },
  { t: 'text', s: '2', mark: 'shade' },
];

describe('layout of emphasised runs', () => {
  it('keeps a run with emphasis in fragments of its own, with source offsets', () => {
    const b = jot(RUNS);
    const frags = b.lines.flatMap((l) => l.frags);
    expect(frags.map((f) => [f.kind, f.s, f.mark ?? null, f.c0, f.c1])).toEqual([
      ['text', '已知 ', null, 0, 3],
      ['math', 'a_1=2', null, 3, 8],
      ['text', '，', null, 8, 9],
      ['text', '公差', 'stress', 9, 11],
      ['text', ' ', null, 11, 12],
      ['math', 'd=3', null, 12, 15],
      ['text', '，', null, 15, 16],
      ['text', '首项', 'ring', 16, 18],
      ['text', '为 ', null, 18, 20],
      ['text', '2', 'shade', 20, 21],
    ]);
  });

  it('lays out a line without emphasis exactly as before (one fragment per run of text)', () => {
    const b = jot([{ t: 'text', s: '已知 ' }, { t: 'text', s: '首项' }, { t: 'math', s: 'x' }]);
    expect(b.lines[0]!.frags.map((f) => f.s)).toEqual(['已知 首项', 'x']);
    expect(b.lines[0]!.frags[0]!.offs).toBeUndefined();
  });

  it('records where folded white space came from', () => {
    const b = jot([{ t: 'text', s: '甲   乙' }]);
    const f = b.lines[0]!.frags[0]!;
    expect(f.s).toBe('甲 乙');
    expect([f.c0, f.c1, f.offs]).toEqual([0, 5, [0, 1, 4]]);
  });
});

describe('inline emphasis (OPS §5.8)', () => {
  const b = jot(RUNS);
  const annots = inlineAnnots(b);

  it('makes one stroke per shade / ring / rule run; stress has none (the characters change colour)', () => {
    expect(annots.map((a) => a.style)).toEqual(['ring', 'shade']);
    const ring = annots[0]!;
    const f = b.lines[0]!.frags[7]!;
    expect(r(ring.x)).toBe(r(f.x));
    expect(r(ring.w)).toBe(r(f.w));
    // 23 px line: ascent 0.88 em, descent 0.24 em; the ring is 8 px taller (rough.js, two passes in one path)
    expect(r(ring.h)).toBe(r(23 * 1.12));
    expect(ring.paths).toHaveLength(1);
    expect(ring.paths[0]!.d.match(/M/g)!.length).toBe(2);
    expect(ring.paths.every((p) => p.stroke === EMPHASIS_COLORS.ring && p.width === 2)).toBe(true);
    const shade = annots[1]!;
    expect(shade.paths).toHaveLength(1);
    expect(shade.paths[0]).toMatchObject({ stroke: EMPHASIS_COLORS.shade, opacity: 0.55, cap: 'butt' });
    expect(r(shade.paths[0]!.width)).toBe(r(23 * 1.12 + 2));
  });

  it('lets a ring eat into a neighbouring space, never into a word', () => {
    // before 首项 is "，" (no space): full 9 px; after it "为" (no space): 9 px
    expect([annots[0]!.padL, annots[0]!.padR]).toEqual([9, 9]);
    const spaced = inlineAnnots(jot([{ t: 'text', s: '设 ' }, { t: 'text', s: 'abc', mark: 'ring' }, { t: 'text', s: ' 为' }]))[0]!;
    const room = Math.min(9, Math.max(2, 23 * 0.3 - 2));
    expect([r(spaced.padL!), r(spaced.padR!)]).toEqual([r(room), r(room)]);
  });

  it('draws a mark in the time of one unit after the unit it ends on; with the last unit, together with it', () => {
    const ring = annots[0]!;
    const f = b.lines[0]!.frags[7]!;
    expect(ring.u0).toBeCloseTo(f.u1);
    expect(ring.u1 - ring.u0).toBeCloseTo((f.u1 - f.u0) / 2);
    const last = annots[1]!; // ends on the block's last unit
    expect(last.u1).toBeCloseTo(1);
    expect(annotProgress(ring, ring.u0)).toBe(0);
    expect(annotProgress(ring, 1)).toBe(1);
    expect(annotProgress(ring, (ring.u0 + ring.u1) / 2)).toBeCloseTo(0.5);
  });

  it('is deterministic (seeded by the block id) and merges neighbouring runs of one style', () => {
    expect(inlineAnnots(jot(RUNS))).toEqual(annots);
    const other = inlineAnnots({ ...b, id: 'b9.u9.9' });
    expect(other[0]!.paths[0]!.d).not.toBe(annots[0]!.paths[0]!.d);
    const merged = inlineAnnots(jot([{ t: 'text', s: '因为 ' }, { t: 'text', s: '首项', mark: 'rule' }, { t: 'math', s: 'a_1', mark: 'rule' }, { t: 'text', s: '确定' }]));
    expect(merged).toHaveLength(1);
    expect(merged[0]!.paths).toHaveLength(1);
  });

  it('turns stress amber on a blue line', () => {
    expect(emphasisColor('stress', '#1f2a44')).toBe(EMPHASIS_COLORS.stress);
    expect(emphasisColor('stress', EMPHASIS_COLORS.stress)).toBe(EMPHASIS_ALT);
    expect(markBoxPaths('stress', { x: 0, w: 10, top: 0, h: 10 }, 1)).toEqual([]);
  });

  it('reveals strokes from their start', () => {
    const paths = annots[0]!.paths;
    expect(markPathsSvg(paths, 0)).toBe('');
    expect(markPathsSvg(paths, 1)).toContain('stroke-dashoffset="0"');
    expect(markPathsSvg(paths, 0.5).match(/stroke-dashoffset="0\.13"/g)).toHaveLength(1);
  });
});

describe('character ranges of a #tag block (OpLineMark.c0 / c1)', () => {
  it('measures part of a text fragment', () => {
    const b = jot(RUNS);
    const [box] = spanBoxes(b, 9, 11, m); // 公差
    const f = b.lines[0]!.frags[3]!;
    expect(r(box!.x)).toBe(r(f.x));
    expect(r(box!.w)).toBe(r(2 * 23));
    const [half] = spanBoxes(b, 10, 11, m); // 差
    expect(r(half!.x)).toBe(r(f.x + 23));
    expect(r(half!.w)).toBe(23);
  });

  it('spans fragments and wrapped lines, one box per line', () => {
    const long = '因为底面是正方形，所以对角线互相垂直；又因为侧棱垂直于底面，所以它垂直于底面内的每一条直线。';
    const b = jot([{ t: 'text', s: long }]);
    expect(b.lines.length).toBeGreaterThan(1);
    const boxes = spanBoxes(b, 0, [...long].length, m);
    expect(boxes.map((x) => x.line)).toEqual(b.lines.map((_, i) => i));
    expect(boxes[1]!.top).toBeGreaterThan(boxes[0]!.top + 23);
    expect(spanBoxes(b, 5, 5, m)).toEqual([]);
    expect(spanBoxes(b, 999, 1000, m)).toEqual([]);
  });

  it('cuts a formula where its TeX can be cut, else takes the whole formula', () => {
    const tex = 'a_n=a_1+(n-1)d';
    const b = block({ id: 'm', kind: 'math', tex });
    const f = b.lines[0]!.frags[0]!;
    const i = tex.indexOf('(n-1)d');
    const [part] = spanBoxes(b, i, i + 6, m);
    expect(part!.x).toBeGreaterThan(f.x + f.w * 0.4);
    expect(r(part!.x + part!.w)).toBe(r(f.x + f.w));
    expect(part!.w).toBeLessThan(f.w * 0.6);
    const frac = block({ id: 'm2', kind: 'math', tex: 'S=\\frac{n(a_1+a_n)}{2}' });
    const g = frac.lines[0]!.frags[0]!;
    const k = 'S=\\frac{n('.length;
    const [whole] = spanBoxes(frac, k, k + 3, m); // inside a group: the whole formula
    expect([r(whole!.x), r(whole!.w)]).toEqual([r(g.x), r(g.w)]);
  });

  it('knows where TeX can be cut', () => {
    expect(texCutOk('a_n=3n-1', 4)).toBe(true);
    expect(texCutOk('a_{10}=29', 3)).toBe(false); // inside the group
    expect(texCutOk('a_{10}=29', 2)).toBe(false); // right after _
    expect(texCutOk('\\frac{1}{2}+x', 3)).toBe(false); // inside \frac
    expect(texCutOk('\\frac{1}{2}+x', 11)).toBe(true);
    expect(texCutOk('\\left(x+1\\right)^2', 7)).toBe(false);
    expect(texCutOk('\\{1,3\\}', 2)).toBe(true);
  });
});

describe('line marks', () => {
  const b = jot(RUNS, { tag: 'k1' });
  const op = (style: OpLineMark['style'], c0 = 9, c1 = 11, id = 'b1.u2.1'): OpLineMark => ({ id, at: 0, t: 0, dur: 300, k: 'line.mark', tag: 'k1', c0, c1, style });

  it('draws over the boxes of its range; the whole block when the range is empty', () => {
    const g = lineMarkGeom(b, op('ring'));
    expect(g.boxes).toHaveLength(1);
    expect(g.paths.length).toBe(1);
    expect(lineMarkGeom(b, op('ring', 4, 4)).boxes[0]!.w).toBeCloseTo(b.lines[0]!.frags.reduce((w, f) => w + f.w, 0), 5);
    expect(lineMarkGeom(b, op('stress')).paths).toEqual([]);
    expect(lineMarkGeom(b, op('ring'))).toEqual(g);
    expect(lineMarkGeom(b, op('ring', 9, 11, 'other')).paths[0]!.d).not.toBe(g.paths[0]!.d);
  });

  it('places a comment beside the line, or in a row under the block when there is no room', () => {
    const gloss: Run[] = [{ t: 'text', s: '注意是 n 减一' }];
    const items: BoardItem[] = [{ id: 'b1.u1.1', kind: 'text', role: 'derive', runs: [{ t: 'text', s: '公差' }], tag: 'k1', marks: [{ ...op('ring', 0, 2), gloss }] }];
    const short = layoutColumn(items, m).blocks[0]!;
    expect(short.glosses).toHaveLength(1);
    expect(short.glosses![0]!.y).toBe(short.lines[0]!.y);
    expect(short.glosses![0]!.x).toBeGreaterThan(short.right);
    const long = '因为底面是正方形，所以对角线互相垂直；又因为侧棱垂直于底面';
    const wide = layoutColumn([{ ...items[0]!, runs: [{ t: 'text', s: long }] } as BoardItem], m).blocks[0]!;
    const plain = layoutColumn([{ ...items[0]!, runs: [{ t: 'text', s: long }], marks: [] } as BoardItem], m).blocks[0]!;
    expect(wide.h).toBe(plain.h + 22);
    expect(wide.glosses![0]!.y).toBeGreaterThan(plain.h);
  });
});

describe('vet marks (V05 §2.4.5)', () => {
  it('writes a green tick for ok and a grey 未核验 with the reason for open', () => {
    const ok = vetMarkSvg('ok', null, 100, 40);
    expect(ok).toContain('data-vet="ok"');
    expect(ok).toContain('<title>已核验</title>');
    expect(ok).toContain('stroke="#2b8a3e"');
    const open = vetMarkSvg('open', 'premise', 100, 40);
    expect(open).toContain('>未核验</text>');
    expect(open).toContain(`<title>未核验：${VET_WHY_ZH.premise}</title>`);
    expect(vetMarkSvg('ok', null, 0, 0, 0)).toBe('');
    expect(vetLabel('open', null)).toBe('未核验');
    expect(Object.keys(VET_WHY_ZH).sort()).toEqual(['model', 'needs_check', 'parse', 'plot', 'premise', 'text', 'timeout', 'unbound', 'unit']);
  });

  it('keeps room for the mark at the end of the line', () => {
    const long = '因为底面是正方形，所以对角线互相垂直；又因为侧棱垂直于底面，所以它垂直于底面内的每一条直线。';
    const plain = jot([{ t: 'text', s: long }]);
    const open = jot([{ t: 'text', s: long }], { vet: 'open', vet_why: 'text' });
    const right = (b: Block): number => Math.max(...b.lines.flatMap((l) => l.frags.map((f) => f.x + f.w)));
    expect(right(open)).toBeLessThanOrEqual(DEFAULT_LAYOUT.w - DEFAULT_LAYOUT.padX - VET_MARK_W.open + 23 + 0.01);
    const spot = vetSpot(open)!;
    expect(spot.y).toBe(open.lines[open.lines.length - 1]!.y);
    expect(spot.x + 36).toBeLessThanOrEqual(DEFAULT_LAYOUT.w);
    expect(vetSpot(plain)).toBeNull();
    const eq = block({ id: 'm', kind: 'math', tex: 'a_{10}=a_1+9d=29', vet: 'ok' });
    const f = eq.lines[0]!.frags[0]!;
    expect(vetSpot(eq)).toEqual({ x: f.x + f.w + 8, y: eq.lines[0]!.y });
  });
});
