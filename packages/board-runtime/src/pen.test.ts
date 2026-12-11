// v0.6 pen tip (pen.ts): a function of the clock only — same t, same pen; t back, pen back; the flight is continuous.
import { describe, expect, it } from 'vitest';
import { PEN, flightMs, pathArc, penAt, penPath, penSprite, type PenSeg } from './pen';

const segs: PenSeg[] = [
  { id: 'a', t0: 0, t1: 1000, path: penPath([[20, 30], [220, 30]]) },
  { id: 'b', t0: 1080, t1: 2080, path: penPath([[30, 90], [130, 90], [130, 140]]), size: 23 },
  // continues where b ends: no flight
  { id: 'c', t0: 2100, t1: 2600, path: penPath([[130, 140], [200, 140]]) },
  // a written line: progress → arc through a table
  { id: 'd', t0: 3000, t1: 4000, path: penPath([[40, 200], [140, 200], [240, 200]], { f: [0, 0.8, 1], a: [0, 100, 200] }) },
];

describe('pen', () => {
  it('gives the same pen for the same t, twice and in any order (no state)', () => {
    const ts = [0, 10, 499, 1000, 1050, 1100, 1150, 1700, 2090, 2350, 3500, 3999, 4100, 9000];
    const first = ts.map((t) => penAt(segs, t));
    const again = [...ts].reverse().map((t) => penAt(segs, t)).reverse();
    expect(again).toEqual(first);
    expect(JSON.stringify(penAt(segs, 1700))).toBe(JSON.stringify(penAt(segs, 1700)));
  });

  it('moves back when t moves back', () => {
    const fwd = [100, 300, 600, 900].map((t) => penAt(segs, t)!.x);
    for (let i = 1; i < fwd.length; i++) expect(fwd[i]!).toBeGreaterThan(fwd[i - 1]!);
    const back = [900, 600, 300, 100].map((t) => penAt(segs, t)!.x);
    expect(back).toEqual([...fwd].reverse());
  });

  it('flies from the end of the previous op onto the ink front, lifted, and lands continuously', () => {
    const b = segs[1]!;
    const fly = flightMs(b, { x: 220, y: 30 });
    const dist = Math.hypot(220 - 30, 30 - 90);
    expect(fly).toBeCloseTo(Math.min(Math.max(dist / PEN.flySpeed, PEN.flyMin), PEN.flyMax), 6);
    // starts on the previous end
    const start = penAt(segs, b.t0)!;
    expect(start.phase).toBe('fly');
    expect(start.x).toBeCloseTo(220, 6);
    expect(start.y).toBeCloseTo(30, 6);
    expect(start.alpha).toBe(PEN.flyAlpha);
    // lifted above the straight line in the middle of the flight
    const mid = penAt(segs, b.t0 + fly / 2)!;
    const target = penAt({ ...segs, length: 0 } as unknown as PenSeg[], 0); // nothing → null
    expect(target).toBeNull();
    const lineY = 30 + (90 - 30) * 0.5;
    expect(mid.y).toBeLessThan(lineY);
    // lands on the ink front: just before and just after the end of the flight meet
    const before = penAt(segs, b.t0 + fly - 1e-6)!;
    const after = penAt(segs, b.t0 + fly)!;
    expect(before.phase).toBe('fly');
    expect(after.phase).toBe('write');
    expect(before.x).toBeCloseTo(after.x, 3);
    expect(before.y).toBeCloseTo(after.y, 3);
  });

  it('does not fly onto a path that starts where the pen already is', () => {
    expect(flightMs(segs[2]!, { x: 130, y: 140 })).toBe(0);
    expect(penAt(segs, 2100)!.phase).toBe('write');
  });

  it('rests on the end for a moment, then hides; nothing before the first op', () => {
    expect(penAt(segs, -1)).toBeNull();
    const rest = penAt(segs, 1050)!;
    expect(rest).toMatchObject({ id: 'a', phase: 'rest', x: 220, y: 30, alpha: 1 });
    expect(penAt(segs, 2600 + PEN.idle + 1)).toBeNull();
    expect(penAt(segs, 9000)).toBeNull();
  });

  it('follows the progress table of a written line', () => {
    const d = segs[3]!;
    expect(pathArc(d.path, 0.4)).toBeCloseTo(50, 6);
    expect(penAt(segs, 3000 + 400)!.x).toBeCloseTo(90, 6);
    expect(penAt(segs, 3000 + 900)!.x).toBeCloseTo(190, 6);
  });

  it('gives the pen to the op that started last when two overlap', () => {
    const both: PenSeg[] = [
      { id: 'x', t0: 0, t1: 1000, path: penPath([[0, 0], [100, 0]]) },
      { id: 'y', t0: 500, t1: 1500, path: penPath([[0, 50], [100, 50]]) },
    ];
    expect(penAt(both, 700)!.id).toBe('y');
  });

  it('draws a 24 px sprite with the tip at (4, 20)', () => {
    const s = penSprite('#123456');
    expect(s).toContain('width="24"');
    expect(s).toContain('M4 20');
    expect(s).toContain('#123456');
  });
});
