// The board's camera on the canvas (docs/handoff/CANVAS.md; RENDER §8, UI §18): pure math, no DOM.
//
// The board is one world surface: the material card on the left, then the layout's pages as columns, left to right.
// screen = world × z + (x, y). The camera has a current view and a goal view; the current one approaches the goal
// with an exponential time constant (zoom in log space, so zooming in and out feel the same), pans that come from the
// user's hand move both at once, and a fling coasts with its own decay.
//
// Following: the item being written is kept in view, by column — the current column (with the one before it, or the
// material card before column 0, when both fit) fully on screen; the camera moves only when the item leaves the safe
// box (15 % – 85 % of the view, less what floating UI covers + 12 px).
import { clamp } from './util';

/** Every number the camera uses (RENDER §4 constants table, §8.2, §9.1). */
export const CAM = {
  /** zoom range */
  zoomMin: 0.1,
  zoomMax: 8,
  /** ms: smoothing time constant (α = 1 − e^(−dt/τ)) */
  tau: 87,
  /** ms: decay of a fling; px/ms below which it stops */
  coastTau: 140,
  coastStop: 0.005,
  /** ms: the camera counts as moving this long after its last change */
  motionMs: 64,
  /** ms: longest step integrated at once (a stalled frame does not jump far) */
  stepMax: 100,
  /** follow safe box, share of the view */
  safeLo: 0.15,
  safeHi: 0.85,
  /** px on screen above a column whose top is in view while following */
  topPx: 16,
  /** fit all: margin (world units, both sides together) and zoom range */
  fitMargin: 48,
  fitMin: 0.25,
  fitMax: 2,
  /** px kept free above / beside floating UI; most of the view an occlusion may take */
  occGap: 12,
  occMax: 0.45,
  /** smallest zoom following uses for an item wider than the view; the reading zoom range */
  followMin: 0.5,
  followMax: 2,
  /** snapping: px, log zoom */
  snapPx: 0.01,
  snapLog: 0.0001,
  /** user input: quiet period after any input, momentum period after a wheel / pinch (ms) */
  quietMs: 300,
  momentumMs: 250,
  /** keyboard zoom step; wheel zoom factor e^(−k × deltaY × unit); wheel units by deltaMode (pixel, line, page) */
  keyZoom: 1.25,
  wheelZoom: 0.01,
  wheelUnit: [1, 8, 24] as readonly number[],
  /** a fling: the last move less than this many ms before the release, faster than this px/ms */
  flingMs: 80,
  flingSpeed: 0.05,
  /** px/ms: a fling never starts faster than this (coasts at most ≈ flingMax × coastTau px) */
  flingMax: 1.5,
  /** pointer velocity filter: v ← a × (d/Δt) + (1 − a) × v */
  velAlpha: 0.6,
  /** ms the camera shows everything before it follows again from far away */
  overviewHoldMs: 450,
} as const;

/** The canvas: column width (= layout COLUMN_W), gap between columns, margin around them (world units). */
export const CANVAS = { colW: 560, gap: 48, margin: 24, minTwoZoom: 0.72, maxZoom: 800 / 560 } as const;

/** World x of the left edge of column `n`. */
export const laneX = (n: number): number => n * (CANVAS.colW + CANVAS.gap);

export interface View {
  /** pan: screen px of the world origin */
  x: number;
  y: number;
  /** zoom: screen px per world unit */
  z: number;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** The viewport (CSS px) and what floating UI covers of it at the left and the bottom (effective, already capped). */
export interface Frame {
  w: number;
  h: number;
  left: number;
  bottom: number;
}

export const clampZoom = (z: number): number => (Number.isFinite(z) && z > 0 ? clamp(z, CAM.zoomMin, CAM.zoomMax) : CAM.zoomMin);

/** The view zoomed to `z` with the world point under screen point (sx, sy) kept where it is. */
export function zoomAround(v: View, sx: number, sy: number, z: number): View {
  const nz = clampZoom(z);
  const k = nz / v.z;
  return { x: sx - (sx - v.x) * k, y: sy - (sy - v.y) * k, z: nz };
}

/** Centre of the part of the view that nothing covers. */
const centre = (f: Frame): [number, number] => [f.left + (f.w - f.left) / 2, (f.h - f.bottom) / 2];

/**
 * v0.8 canvas: the default zoom of a board `viewW × viewH` CSS px, whether two columns fit side by side at it, and the
 * column height (world units) for the layout — the view's height at that zoom, as `pageHeight` (clamp(H − 48, 560,
 * 1600)), rounded down to 8. Two columns (+ margins) across the view when that leaves the text at least
 * `minTwoZoom`; else one column across it; never larger than a page was before (800 px wide). An unmeasured board
 * gets zoom 1, one column and no automatic column breaks (pageH 0).
 */
export function canvasGeom(viewW: number, viewH: number): { cols: 1 | 2; z: number; pageH: number } {
  if (!(viewW > 0) || !Number.isFinite(viewW)) return { cols: 1, z: 1, pageH: 0 };
  const two = viewW / (2 * CANVAS.colW + CANVAS.gap + 2 * CANVAS.margin);
  const cols: 1 | 2 = two >= CANVAS.minTwoZoom ? 2 : 1;
  const z = Math.min(CANVAS.maxZoom, cols === 2 ? two : viewW / (CANVAS.colW + 2 * CANVAS.margin));
  const worldH = viewH / z;
  const pageH = viewH > 0 && Number.isFinite(viewH) ? Math.floor(Math.min(1600, Math.max(560, worldH - 48)) / 8) * 8 : 0;
  return { cols, z: Math.round(z * 1e4) / 1e4, pageH };
}

/** Where the camera wants an item being written to be: lane-aware follow (RENDER §8.4). */
export interface FollowTarget {
  /** the item (world) */
  rect: Rect;
  /** its column (world rect, the column's full height); absent for an item outside the columns */
  col?: Rect;
  /** what stands before the column: the column before it, or the material card before column 0 */
  prev?: Rect;
  /** zoom to follow at (the reading zoom); absent: keep the goal's */
  zoom?: number;
}

/**
 * The view that keeps `t.rect` in view, starting from the goal view `from`. Does not move when the item is already
 * where it should be. Steps:
 *  1. the reading zoom (zoomed about the centre of the free view); an item wider than the free view zooms out to fit,
 *     not below `followMin`;
 *  2. by column: nothing moves sideways while the whole column is on screen (unless the zoom changed); else the column
 *     with the one before it, centred, when both fit; else the column alone, centred; else (a column wider than the
 *     view) its left edge (− margin) at the left of the view.
 *     Without a column: the item's right edge at most at 85 %, its left edge at least at 15 % (left wins);
 *  3. up and down: a column in view from its top (16 px from the screen top) when the item fits that way; else the
 *     item's bottom at most at the safe bottom (85 %, or above what covers the view − 12 px), then its top at least at
 *     15 % when it fits between (an item taller than that keeps its bottom in view: the pen writes downwards).
 */
export function trackingGoal(from: View, t: FollowTarget, f: Frame): View {
  if (!(f.w > 0) || !(f.h > 0)) return { ...from };
  let v: View = { ...from };
  const [cx, cy] = centre(f);
  if (t.zoom !== undefined && Number.isFinite(t.zoom) && Math.abs(Math.log(t.zoom / v.z)) > CAM.snapLog) v = zoomAround(v, cx, cy, t.zoom);
  const availW = Math.max(1, f.w - f.left);
  if (t.rect.w * v.z > availW) v = zoomAround(v, cx, cy, clampZoom(Math.max(CAM.followMin, availW / (t.rect.w + CAM.fitMargin))));
  const zoomed = Math.abs(v.z - from.z) > 1e-9;
  const { rect } = t;
  if (t.col) {
    const col = t.col;
    const s0 = col.x * v.z + v.x;
    const s1 = (col.x + col.w) * v.z + v.x;
    if (zoomed || s0 < f.left - 0.5 || s1 > f.w + 0.5) {
      const a = t.prev ? Math.min(t.prev.x, col.x) : col.x;
      const b = t.prev ? Math.max(t.prev.x + t.prev.w, col.x + col.w) : col.x + col.w;
      if (t.prev && (b - a) * v.z <= availW) v.x = f.left + (availW - (b - a) * v.z) / 2 - a * v.z;
      else if (col.w * v.z <= availW) v.x = f.left + (availW - col.w * v.z) / 2 - col.x * v.z;
      else v.x = f.left - (col.x - CANVAS.margin) * v.z;
      // a column wider than the view: keep the item's right edge in it
      const r = (rect.x + rect.w) * v.z + v.x;
      if (r > f.w) v.x -= r - f.w;
    }
  } else {
    const lo = Math.max(CAM.safeLo * f.w, f.left > 0 ? f.left + CAM.occGap : 0);
    const hi = CAM.safeHi * f.w;
    const r = (rect.x + rect.w) * v.z + v.x;
    if (r > hi) v.x -= r - hi;
    const l = rect.x * v.z + v.x;
    if (l < lo) v.x += lo - l;
  }
  const top = CAM.safeLo * f.h;
  const bottom = Math.min(CAM.safeHi * f.h, f.bottom > 0 ? f.h - f.bottom - CAM.occGap : f.h);
  if (t.col) {
    // the column from its top, when the item is in view that way
    const y = CAM.topPx - t.col.y * v.z;
    if (rect.y * v.z + y >= 0 && (rect.y + rect.h) * v.z + y <= bottom) {
      v.y = y;
      return v;
    }
  }
  const sb = (rect.y + rect.h) * v.z + v.y;
  if (sb > bottom) v.y -= sb - bottom;
  const st = rect.y * v.z + v.y;
  if (st < top && rect.h * v.z <= bottom - top) v.y += top - st;
  return v;
}

/**
 * The view that shows `r` whole in the free part of the view, centred (RENDER §8.5): zoom = min(free w / (w +
 * margin), free h / (h + margin)), clamped to `range`.
 */
export function overviewGoal(r: Rect, f: Frame, margin: number = CAM.fitMargin, range: readonly [number, number] = [CAM.fitMin, CAM.fitMax]): View {
  const aw = Math.max(1, f.w - f.left);
  const ah = Math.max(1, f.h - f.bottom);
  const w = Math.max(1, r.w);
  const h = Math.max(1, r.h);
  const z = clampZoom(clamp(Math.min(aw / (w + margin), ah / (h + margin)), range[0], range[1]));
  return { x: f.left + (aw - w * z) / 2 - r.x * z, y: (ah - h * z) / 2 - r.y * z, z };
}

/** Whether `r` is wholly inside the free part of the view at `v`. */
export function inView(v: View, r: Rect, f: Frame, slack = 0.5): boolean {
  const x0 = r.x * v.z + v.x;
  const y0 = r.y * v.z + v.y;
  return x0 >= f.left - slack && y0 >= -slack && x0 + r.w * v.z <= f.w + slack && y0 + r.h * v.z <= f.h - f.bottom + slack;
}

/** The union of rects (null for none). */
export function unionRect(rs: readonly (Rect | null | undefined)[]): Rect | null {
  let out: Rect | null = null;
  for (const r of rs) {
    if (!r || !(r.w >= 0) || !(r.h >= 0)) continue;
    if (!out) out = { ...r };
    else {
      const x = Math.min(out.x, r.x);
      const y = Math.min(out.y, r.y);
      out = { x, y, w: Math.max(out.x + out.w, r.x + r.w) - x, h: Math.max(out.y + out.h, r.y + r.h) - y };
    }
  }
  return out;
}

/** Whether two views are the same within the snapping distances. */
export const sameView = (a: View, b: View): boolean => Math.abs(a.x - b.x) < CAM.snapPx && Math.abs(a.y - b.y) < CAM.snapPx && Math.abs(Math.log(a.z / b.z)) < CAM.snapLog;

/** The camera state: current and goal views, a fling, the viewport and its occlusion (RENDER §8.1 – §8.3, §8.8). */
export class Lens {
  x = 0;
  y = 0;
  z = 1;
  private gx = 0;
  private gy = 0;
  private gz = 1;
  /** fling velocity, px/ms */
  vx = 0;
  vy = 0;
  private movedAt = -Infinity;
  inMotion = false;
  w = 0;
  h = 0;
  private occL = 0;
  private occB = 0;

  get view(): View {
    return { x: this.x, y: this.y, z: this.z };
  }

  get goal(): View {
    return { x: this.gx, y: this.gy, z: this.gz };
  }

  setView(w: number, h: number): void {
    this.w = Number.isFinite(w) && w > 0 ? w : 0;
    this.h = Number.isFinite(h) && h > 0 ? h : 0;
  }

  /** Occlusion at the left and the bottom (px); non-finite or negative is 0, at most 45 % of the view. @returns whether it changed */
  setOcclusion(left: number, bottom: number): boolean {
    const l = Number.isFinite(left) && left > 0 ? left : 0;
    const b = Number.isFinite(bottom) && bottom > 0 ? bottom : 0;
    const changed = l !== this.occL || b !== this.occB;
    this.occL = l;
    this.occB = b;
    return changed;
  }

  get frame(): Frame {
    return { w: this.w, h: this.h, left: Math.min(this.occL, this.w * CAM.occMax), bottom: Math.min(this.occB, this.h * CAM.occMax) };
  }

  /** Move there smoothly (only the goal changes). */
  aimAt(v: View): void {
    this.gx = v.x;
    this.gy = v.y;
    this.gz = clampZoom(v.z);
  }

  /** Be there now. */
  snapTo(v: View): void {
    this.aimAt(v);
    this.x = this.gx;
    this.y = this.gy;
    this.z = this.gz;
  }

  /** A pan by the hand: the view and its goal at once. */
  pan(dx: number, dy: number): void {
    this.x += dx;
    this.y += dy;
    this.gx += dx;
    this.gy += dy;
  }

  /**
   * Zoom to `z` about screen point (sx, sy). Smooth: from the goal, only the goal changes (keyboard); else from the
   * current view, at once (wheel, pinch).
   */
  zoomAround(sx: number, sy: number, z: number, smooth: boolean): void {
    if (smooth) this.aimAt(zoomAround(this.goal, sx, sy, z));
    else this.snapTo(zoomAround(this.view, sx, sy, z));
  }

  scaleBy(k: number, sx: number, sy: number, smooth: boolean): void {
    this.zoomAround(sx, sy, (smooth ? this.gz : this.z) * k, smooth);
  }

  coast(vx: number, vy: number): void {
    this.vx = Number.isFinite(vx) ? vx : 0;
    this.vy = Number.isFinite(vy) ? vy : 0;
  }

  haltCoast(): void {
    this.vx = this.vy = 0;
  }

  /** One frame: `dt` ms (capped at `stepMax`). @returns whether the view changed */
  step(dt: number, now: number): boolean {
    const d = Math.min(CAM.stepMax, Math.max(0, Number.isFinite(dt) ? dt : 0));
    const before = this.view;
    if (this.vx || this.vy) {
      this.pan(this.vx * d, this.vy * d);
      const k = Math.exp(-d / CAM.coastTau);
      this.vx *= k;
      this.vy *= k;
      if (Math.abs(this.vx) < CAM.coastStop && Math.abs(this.vy) < CAM.coastStop) this.haltCoast();
    }
    const a = 1 - Math.exp(-d / CAM.tau);
    this.x = Math.abs(this.gx - this.x) < CAM.snapPx ? this.gx : this.x + (this.gx - this.x) * a;
    this.y = Math.abs(this.gy - this.y) < CAM.snapPx ? this.gy : this.y + (this.gy - this.y) * a;
    const lz = Math.log(this.z);
    const glz = Math.log(this.gz);
    if (Math.abs(glz - lz) < CAM.snapLog) this.z = this.gz;
    else {
      const nz = Math.exp(lz + (glz - lz) * a);
      this.z = Math.abs(Math.log(this.gz) - Math.log(nz)) < CAM.snapLog ? this.gz : nz;
    }
    const changed = before.x !== this.x || before.y !== this.y || before.z !== this.z;
    if (changed) this.movedAt = now;
    this.inMotion = now - this.movedAt < CAM.motionMs;
    return changed;
  }

  /** Whether more frames are needed: moving, coasting, or not at the goal yet. */
  stillMoving(): boolean {
    return this.inMotion || !!this.vx || !!this.vy || this.x !== this.gx || this.y !== this.gy || this.z !== this.gz;
  }

  toWorld(sx: number, sy: number): [number, number] {
    return [(sx - this.x) / this.z, (sy - this.y) / this.z];
  }

  toScreen(wx: number, wy: number): [number, number] {
    return [wx * this.z + this.x, wy * this.z + this.y];
  }

  /** The world rect on screen. */
  visibleWorld(): Rect {
    return { x: -this.x / this.z, y: -this.y / this.z, w: this.w / this.z, h: this.h / this.z };
  }
}
