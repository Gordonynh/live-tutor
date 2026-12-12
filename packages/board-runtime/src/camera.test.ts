// The board camera's math (docs/handoff/CANVAS.md; RENDER §8): zoom clamps, zoom about a point, the smoothing step,
// a fling, the follow goal by column (its four branches), the safe box with floating UI, fit-all, the canvas geometry.
import { describe, expect, it } from 'vitest';
import { CAM, CANVAS, Lens, canvasGeom, clampZoom, inView, laneX, overviewGoal, trackingGoal, unionRect, zoomAround, type Frame, type View } from './camera';

const F: Frame = { w: 1200, h: 800, left: 0, bottom: 0 };
const col = (n: number, h = 760) => ({ x: laneX(n), y: 0, w: CANVAS.colW, h });

describe('zoom', () => {
  it('clamps to [0.1, 8]; anything not a positive number is 0.1', () => {
    expect(clampZoom(0.05)).toBe(CAM.zoomMin);
    expect(clampZoom(12)).toBe(CAM.zoomMax);
    expect(clampZoom(1.5)).toBe(1.5);
    for (const bad of [0, -1, Number.NaN, Number.POSITIVE_INFINITY]) expect(clampZoom(bad)).toBe(0.1);
  });

  it('keeps the world point under the anchor where it is', () => {
    const v: View = { x: 100, y: -40, z: 0.8 };
    const [sx, sy] = [420, 310];
    const w = [(sx - v.x) / v.z, (sy - v.y) / v.z];
    const n = zoomAround(v, sx, sy, 2);
    expect(n.z).toBe(2);
    expect((sx - n.x) / n.z).toBeCloseTo(w[0]!, 9);
    expect((sy - n.y) / n.z).toBeCloseTo(w[1]!, 9);
    // clamped: the anchor still holds
    const far = zoomAround(v, sx, sy, 100);
    expect(far.z).toBe(8);
    expect((sx - far.x) / far.z).toBeCloseTo(w[0]!, 9);
  });

  it('zooms the lens about a point at once, or its goal smoothly', () => {
    const l = new Lens();
    l.setView(1200, 800);
    l.zoomAround(600, 400, 2, true);
    expect(l.z).toBe(1);
    expect(l.goal).toEqual({ x: -600, y: -400, z: 2 });
    l.scaleBy(0.5, 600, 400, false);
    expect(l.view).toEqual({ x: 300, y: 200, z: 0.5 });
  });
});

describe('the smoothing step', () => {
  it('moves α = 1 − e^(−dt/87) of the way, zoom in log space, and snaps at the end', () => {
    const l = new Lens();
    l.snapTo({ x: 0, y: 0, z: 1 });
    l.aimAt({ x: 100, y: -50, z: 4 });
    expect(l.step(16, 16)).toBe(true);
    const a = 1 - Math.exp(-16 / CAM.tau);
    expect(l.x).toBeCloseTo(100 * a, 9);
    expect(l.y).toBeCloseTo(-50 * a, 9);
    expect(l.z).toBeCloseTo(Math.exp(Math.log(4) * a), 9);
    expect(l.inMotion).toBe(true);
    let t = 16;
    while (l.stillMoving() && t < 5000) l.step(16, (t += 16));
    expect(l.view).toEqual({ x: 100, y: -50, z: 4 });
    expect(t).toBeLessThan(2000);
  });

  it('is frame-rate independent and integrates at most 100 ms at once', () => {
    const a = new Lens();
    const b = new Lens();
    for (const l of [a, b]) l.aimAt({ x: 1000, y: 0, z: 1 });
    a.step(50, 50);
    for (let i = 1; i <= 5; i++) b.step(10, i * 10);
    expect(a.x).toBeCloseTo(b.x, 6);
    const c = new Lens();
    c.aimAt({ x: 1000, y: 0, z: 1 });
    c.step(5000, 5000);
    expect(c.x).toBeCloseTo(1000 * (1 - Math.exp(-CAM.stepMax / CAM.tau)), 6);
  });

  it('pans by hand at once (view and goal), coasts after a fling and stops below 0.005 px/ms', () => {
    const l = new Lens();
    l.pan(30, -10);
    expect(l.view).toEqual({ x: 30, y: -10, z: 1 });
    expect(l.goal).toEqual({ x: 30, y: -10, z: 1 });
    l.coast(1, 0);
    l.step(16, 16);
    expect(l.x).toBeCloseTo(46, 9);
    expect(l.vx).toBeCloseTo(Math.exp(-16 / CAM.coastTau), 9);
    let t = 16;
    while (l.vx && t < 10000) l.step(16, (t += 16));
    expect(l.vx).toBe(0);
    // the whole glide is about v × τ
    expect(l.x - 30).toBeGreaterThan(CAM.coastTau * 0.8);
    expect(l.x - 30).toBeLessThan(CAM.coastTau * 1.2);
  });
});

describe('the follow goal', () => {
  const at = (z: number, x = 0, y: number = CAM.topPx): View => ({ x, y, z });

  it('does not move while the whole column is on screen and the item in the safe box', () => {
    const from = at(1, 20);
    const g = trackingGoal(from, { rect: { x: 26, y: 300, w: 500, h: 40 }, col: col(0), zoom: 1 }, F);
    expect(g).toEqual(from);
  });

  it('centres the column with the one before it when both fit, else the column alone', () => {
    // the item is in column 2, off screen to the right
    const g = trackingGoal(at(1), { rect: { x: laneX(2) + 26, y: 40, w: 500, h: 40 }, col: col(2), prev: col(1), zoom: 1 }, F);
    const span = 2 * CANVAS.colW + CANVAS.gap;
    expect(g.x).toBeCloseTo((1200 - span) / 2 - laneX(1), 9);
    expect(g.y).toBe(CAM.topPx);
    // a narrower view: one column, centred
    const n = trackingGoal(at(1), { rect: { x: laneX(2) + 26, y: 40, w: 500, h: 40 }, col: col(2), prev: col(1), zoom: 1 }, { ...F, w: 700 });
    expect(n.x).toBeCloseTo((700 - CANVAS.colW) / 2 - laneX(2), 9);
  });

  it('puts the column’s left edge (− margin) at the left of a view narrower than a column', () => {
    const g = trackingGoal(at(1), { rect: { x: laneX(1) + 26, y: 40, w: 300, h: 40 }, col: col(1), zoom: 1 }, { ...F, w: 400 });
    expect(g.x).toBeCloseTo(-(laneX(1) - CANVAS.margin), 9);
  });

  it('without a column keeps the item between 15 % and 85 % sideways, the left edge first', () => {
    const r = { x: 2000, y: 100, w: 200, h: 50 };
    const g = trackingGoal(at(1), { rect: r }, F);
    expect(r.x + r.w + g.x).toBeCloseTo(0.85 * 1200, 9);
    const wide = trackingGoal(at(1), { rect: { x: 2000, y: 100, w: 1000, h: 50 } }, F);
    expect(2000 + wide.x).toBeCloseTo(0.15 * 1200, 9);
  });

  it('nudges up when the item passes the safe bottom, and keeps it above what covers the view (+ 12 px)', () => {
    const from = at(1);
    const r = { x: 26, y: 700, w: 500, h: 60 };
    const g = trackingGoal(from, { rect: r, col: col(0), zoom: 1 }, F);
    expect(r.y + r.h + g.y).toBeCloseTo(0.85 * 800, 9);
    const covered = trackingGoal(from, { rect: r, col: col(0), zoom: 1 }, { ...F, bottom: 200 });
    expect(r.y + r.h + covered.y).toBeCloseTo(800 - 200 - CAM.occGap, 9);
    // back at the top of the column once the item fits that way again
    const top = trackingGoal(covered, { rect: { x: 26, y: 14, w: 500, h: 30 }, col: col(0), zoom: 1 }, F);
    expect(top.y).toBe(CAM.topPx);
  });

  it('brings an item above the view down to 15 % when it is not near the column top', () => {
    const from = at(1, 0, -900);
    const r = { x: 26, y: 700, w: 500, h: 40 };
    const g = trackingGoal(from, { rect: r, col: col(0, 1600), zoom: 1 }, F);
    expect(r.y + g.y).toBeCloseTo(0.15 * 800, 9);
  });

  it('follows at the reading zoom, and zooms out (not below 0.5) for an item wider than the view', () => {
    const g = trackingGoal(at(2), { rect: { x: 26, y: 40, w: 500, h: 40 }, col: col(0), zoom: 0.9 }, F);
    expect(g.z).toBe(0.9);
    const wide = trackingGoal(at(1), { rect: { x: 0, y: 40, w: 3000, h: 40 } }, F);
    expect(wide.z).toBe(Math.max(CAM.followMin, 1200 / (3000 + CAM.fitMargin)));
    const huge = trackingGoal(at(1), { rect: { x: 0, y: 40, w: 30000, h: 40 } }, F);
    expect(huge.z).toBe(CAM.followMin);
  });

  it('leaves the view alone while it has no size', () => {
    const from = at(1, 5, 6);
    expect(trackingGoal(from, { rect: { x: 0, y: 0, w: 10, h: 10 } }, { w: 0, h: 0, left: 0, bottom: 0 })).toEqual(from);
  });
});

describe('fit all', () => {
  it('centres the rect in the free view with a 48 margin, zoom in [0.25, 2]', () => {
    const r = { x: -608, y: 0, w: 1776, h: 760 };
    const g = overviewGoal(r, F);
    const z = Math.min(1200 / (r.w + 48), 800 / (r.h + 48));
    expect(g.z).toBeCloseTo(z, 9);
    expect(r.x * g.z + g.x).toBeCloseTo((1200 - r.w * z) / 2, 9);
    expect(r.y * g.z + g.y).toBeCloseTo((800 - r.h * z) / 2, 9);
    expect(overviewGoal({ x: 0, y: 0, w: 10, h: 10 }, F).z).toBe(CAM.fitMax);
    expect(overviewGoal({ x: 0, y: 0, w: 100000, h: 10 }, F).z).toBe(CAM.fitMin);
    // what covers the bottom is left out
    const c = overviewGoal({ x: 0, y: 0, w: 100, h: 1000 }, { ...F, bottom: 200 });
    expect(c.z).toBeCloseTo(600 / 1048, 9);
    expect(inView(c, { x: 0, y: 0, w: 100, h: 1000 }, { ...F, bottom: 200 })).toBe(true);
  });

  it('unions rects', () => {
    expect(unionRect([])).toBeNull();
    expect(unionRect([{ x: -10, y: 5, w: 20, h: 5 }, null, { x: 0, y: 0, w: 50, h: 2 }])).toEqual({ x: -10, y: 0, w: 60, h: 10 });
  });
});

describe('occlusion and geometry', () => {
  it('caps what covers the view at 45 % of it and reports a change', () => {
    const l = new Lens();
    l.setView(1000, 600);
    expect(l.setOcclusion(0, 400)).toBe(true);
    expect(l.frame).toEqual({ w: 1000, h: 600, left: 0, bottom: 600 * CAM.occMax });
    expect(l.setOcclusion(0, 400)).toBe(false);
    expect(l.setOcclusion(Number.NaN, -3)).toBe(true);
    expect(l.frame.bottom).toBe(0);
  });

  it('shows two columns across a wide board, one across a narrow one, the column as tall as the view', () => {
    const wide = canvasGeom(1100, 760);
    expect(wide.cols).toBe(2);
    expect(wide.z).toBeCloseTo(1100 / (2 * 560 + 48 + 48), 4);
    expect(wide.pageH).toBe(Math.floor(Math.min(1600, Math.max(560, 760 / wide.z - 48)) / 8) * 8);
    const narrow = canvasGeom(600, 760);
    expect(narrow.cols).toBe(1);
    expect(narrow.z).toBeCloseTo(600 / (560 + 48), 4);
    expect(canvasGeom(4000, 900).z).toBeCloseTo(800 / 560, 4);
    expect(canvasGeom(0, 0)).toEqual({ cols: 1, z: 1, pageH: 0 });
  });
});
