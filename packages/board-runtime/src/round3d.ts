// Solids of revolution in the 3D view (2026-12): `solid cylinder|cone|frustum` (Fig.round) and the solid3d entity
// `net(PA)`, the lateral surface unrolling.
//
// The axis is vertical. `body` is drawn as the two rims (the base circle and, but for a cone, the top circle) and the
// two silhouette generatrices, the lines where the lateral surface turns away from the viewer; a stretch of a rim is
// hidden (dashed) when the lateral surface there faces away and the disc it bounds faces away too. A segment is
// classified by its midpoint: on the lateral surface it is visible where the surface faces the viewer, on a disc where
// the disc does; inside the solid (the axis, a chord through the body) it is hidden; outside it is visible.
//
// Unrolling (`net(PA)`: the cut generatrix; cone [apex, base point], cylinder / frustum [base point, top point]): the
// generatrix opposite the cut stays put while the surface flattens into the tangent plane along it, isometrically at
// every moment (a cylinder rolls out on a growing radius r / (1 - t); a cone keeps its slant height l while its base
// radius grows from r to l, when it is a flat disc and the surface a sector), and the whole piece turns to face the
// default camera and slides to the right of the solid. At t = 1 it is the plane net of `net F side PA`
// (`kernel/plane.py` unfold_round): the cut's two copies at the two ends, going counter-clockwise round the solid
// (seen from above) is going right, a cone's sector hangs from its apex. Names follow `boardscript/net.py`
// side_names: every named point on the lateral surface, a point on the cut twice (A, A').
//
// Pure functions of (fig, cam, t); the drawing is in fig3d.ts.
import type { Camera, Fig, RoundBody, Vec3 } from '@lt/contracts';

const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = (a: Vec3): Vec3 => mul(a, 1 / (Math.hypot(a[0], a[1], a[2]) || 1));
const TAU = 2 * Math.PI;
const RAD = Math.PI / 180;
/** samples per full turn of a rim */
export const RIM_N = 96;

export interface RoundGeo {
  kind: RoundBody['kind'];
  /** base centre, top centre (or apex) */
  o: Vec3;
  top: Vec3;
  h: number;
  r: number;
  r2: number;
}

export function roundGeo(fig: Fig): RoundGeo | null {
  const b = fig.round;
  const [o, top] = [b && fig.pts[b.bottom], b && fig.pts[b.top]];
  if (!b || !o || !top) return null;
  return { kind: b.kind, o, top, h: top[2] - o[2] || 1e-9, r: b.r, r2: b.r2 };
}

/** The point at angle th (radians, counter-clockwise from +x seen from above) and height share s (0 base, 1 top). */
export const sidePoint = (g: RoundGeo, th: number, s: number): Vec3 => {
  const rho = g.r + (g.r2 - g.r) * s;
  return [g.o[0] + rho * Math.cos(th), g.o[1] + rho * Math.sin(th), g.o[2] + g.h * s];
};

/** Outward normal of the lateral surface along the generatrix at angle th. */
export const sideNormal = (g: RoundGeo, th: number): Vec3 => unit([g.h * Math.cos(th), g.h * Math.sin(th), g.r - g.r2]);

/** Unit vector from the scene to the viewer (fig3d.viewDir; repeated to keep this module free of fig3d). */
export function toViewer(cam: Camera): Vec3 {
  const [cy, sy, cp, sp] = [Math.cos(cam.yaw * RAD), Math.sin(cam.yaw * RAD), Math.cos(cam.pitch * RAD), Math.sin(cam.pitch * RAD)];
  return [-sy * cp, -cy * cp, sp];
}

/** Points on both rims, for the fit and the extent of the figure. */
export function roundSamples(fig: Fig): Vec3[] {
  const g = roundGeo(fig);
  if (!g) return [];
  const out: Vec3[] = [];
  for (let k = 0; k < 24; k++) {
    const th = (k * TAU) / 24;
    out.push(sidePoint(g, th, 0));
    if (g.kind !== 'cone') out.push(sidePoint(g, th, 1));
  }
  return out;
}

/** The angles of the silhouette generatrices for a view direction (none when the viewer looks into a cone from above or below it). */
export function silhouettes(g: RoundGeo, d: Vec3): number[] {
  const rho = Math.hypot(d[0], d[1]);
  if (rho < 1e-9) return [];
  const c = (-(g.r - g.r2) * d[2]) / (g.h * rho);
  if (Math.abs(c) > 1) return [];
  const phi = Math.atan2(d[1], d[0]);
  const a = Math.acos(c);
  return [phi + a, phi - a];
}

/** Whether a stretch of rim at angle th is drawn solid. */
export function rimVisible(g: RoundGeo, rim: 0 | 1, th: number, d: Vec3): boolean {
  if (dot(sideNormal(g, th), d) > 1e-9) return true;
  return rim === 0 ? d[2] < -1e-9 : d[2] > 1e-9;
}

/** A rim as runs of solid / hidden samples; `upto` (0..1) draws only the first part of the sweep (the reveal). */
export function rimRuns(g: RoundGeo, rim: 0 | 1, d: Vec3, upto = 1, start = -Math.PI / 2): { pts: Vec3[]; vis: boolean }[] {
  const n = Math.max(1, Math.round(RIM_N * upto));
  const runs: { pts: Vec3[]; vis: boolean }[] = [];
  for (let k = 0; k <= n; k++) {
    const th = start + (TAU * upto * k) / n;
    const p = sidePoint(g, th, rim);
    const vis = rimVisible(g, rim, th, d);
    const last = runs[runs.length - 1];
    if (last && last.vis === vis) last.pts.push(p);
    else {
      if (last) last.pts.push(p); // runs meet: no gap at the change
      runs.push({ pts: [p], vis });
    }
  }
  return runs.filter((r) => r.pts.length >= 2);
}

/** Visibility of a point in or on the solid (outside it counts as visible). */
export function roundPointVisible(g: RoundGeo, p: Vec3, d: Vec3): boolean {
  const size = Math.max(g.r, g.r2, Math.abs(g.h));
  const eps = 1e-4 * size;
  const s = (p[2] - g.o[2]) / g.h;
  const rho = Math.hypot(p[0] - g.o[0], p[1] - g.o[1]);
  const R = g.r + (g.r2 - g.r) * s;
  if (s < -eps / size || s > 1 + eps / size) return true;
  if (Math.abs(rho - R) <= eps) {
    const th = Math.atan2(p[1] - g.o[1], p[0] - g.o[0]);
    if (rho > eps && dot(sideNormal(g, th), d) > 1e-9) return true;
    if (Math.abs(s) * size <= eps) return d[2] < -1e-9;
    if (Math.abs(s - 1) * size <= eps) return g.kind !== 'cone' && d[2] > 1e-9;
    return false;
  }
  if (rho > R) return true;
  if (Math.abs(s) * size <= eps) return d[2] < -1e-9; // on the base disc
  if (Math.abs(s - 1) * size <= eps) return d[2] > 1e-9; // on the top disc
  return false; // inside
}

/** Solid / dashed for a segment of a round figure: by its midpoint. */
export function roundSegVisible(fig: Fig, a: string, b: string, d: Vec3): boolean {
  const g = roundGeo(fig);
  const [pa, pb] = [fig.pts[a], fig.pts[b]];
  if (!g || !pa || !pb) return true;
  return roundPointVisible(g, mul(add(pa, pb), 0.5), d);
}

// ---------- the lateral net in 3D ----------

/** (angle round the axis, height share) of a named point on the lateral surface; null when it is not on it. */
export function onSide(g: RoundGeo, p: Vec3): { th: number; s: number } | null {
  const size = Math.max(g.r, g.r2, Math.abs(g.h), 1);
  const s = (p[2] - g.o[2]) / g.h;
  if (s < -1e-6 || s > 1 + 1e-6) return null;
  const rho = Math.hypot(p[0] - g.o[0], p[1] - g.o[1]);
  if (Math.abs(rho - (g.r + (g.r2 - g.r) * s)) > 1e-6 * size) return null;
  if (rho < 1e-6 * size) return g.kind === 'cone' ? { th: 0, s: 1 } : null;
  return { th: Math.atan2(p[1] - g.o[1], p[0] - g.o[0]), s: Math.min(1, Math.max(0, s)) };
}

/** The cut in the kernel's order (cone [apex, base point], else [base point, top point]); null when it is not a generatrix. */
export function sideCut(fig: Fig, run: readonly string[]): [string, string] | null {
  const g = roundGeo(fig);
  const b = fig.round;
  if (!g || !b || run.length !== 2 || !run.every((v) => fig.pts[v])) return null;
  if (g.kind === 'cone') {
    const rim = run.find((v) => v !== b.top);
    const w = rim ? onSide(g, fig.pts[rim]!) : null;
    return run.includes(b.top) && rim && w && w.s < 1e-6 ? [b.top, rim] : null;
  }
  const w = run.map((v) => onSide(g, fig.pts[v]!));
  const lo = run.findIndex((_, i) => w[i] && w[i]!.s < 1e-6);
  const hi = run.findIndex((_, i) => w[i] && w[i]!.s > 1 - 1e-6);
  if (lo < 0 || hi < 0 || lo === hi) return null;
  const dth = Math.abs(((w[lo]!.th - w[hi]!.th) % TAU + TAU) % TAU);
  return Math.min(dth, TAU - dth) < 1e-6 ? [run[lo]!, run[hi]!] : null;
}

/** Every 2D name of the lateral net with its (u, s): u the angle walked from the cut, 0..2π (boardscript/net.py side_names, one lap). */
export function sideNames(fig: Fig, cut: readonly [string, string]): { name: string; u: number; s: number }[] {
  const g = roundGeo(fig);
  if (!g) return [];
  const base = g.kind === 'cone' ? cut[1] : cut[0];
  const t0 = onSide(g, fig.pts[base]!)?.th ?? 0;
  const rows: { name: string; u: number; s: number; k: number }[] = [];
  for (const [name, p] of Object.entries(fig.pts)) {
    const w = onSide(g, p);
    if (!w) continue;
    if (g.kind === 'cone' && name === fig.round!.top) {
      rows.push({ name, u: -1, s: 1, k: 0 });
      continue;
    }
    let d = (((w.th - t0) % TAU) + TAU) % TAU;
    const cutHere = d < 1e-6 || TAU - d < 1e-6;
    if (cutHere) d = 0;
    rows.push({ name, u: d, s: w.s, k: 0 });
    if (cutHere) rows.push({ name: `${name}'`, u: TAU, s: w.s, k: 1 });
  }
  rows.sort((a, b) => a.u - b.u || a.s - b.s);
  return rows.map(({ name, u, s }) => ({ name, u: Math.max(0, u), s }));
}

export interface SidePose {
  /** outline of the surface: base rim, far cut edge, top rim (or apex) back, near cut edge */
  outline: Vec3[];
  /** the named points of the net at this moment */
  pts: { name: string; at: Vec3 }[];
}

/** Rotation of v about the unit axis k by angle a. */
const rot = (v: Vec3, k: Vec3, a: number): Vec3 => add(add(mul(v, Math.cos(a)), mul(cross(k, v), Math.sin(a))), mul(k, dot(k, v) * (1 - Math.cos(a))));

/** Axis and angle of the rotation taking the orthonormal frame (x1, y1, z1) onto (x2, y2, z2). */
function frameTurn(f1: [Vec3, Vec3, Vec3], f2: [Vec3, Vec3, Vec3]): { k: Vec3; a: number } {
  // R = Σ f2_i f1_iᵀ; axis from the antisymmetric part, angle from the trace
  const R = [0, 1, 2].map((r) => [0, 1, 2].map((c) => f2.reduce((acc, v, i) => acc + v[r]! * f1[i]![c]!, 0)));
  const tr = R[0]![0]! + R[1]![1]! + R[2]![2]!;
  const a = Math.acos(Math.max(-1, Math.min(1, (tr - 1) / 2)));
  let k: Vec3 = [R[2]![1]! - R[1]![2]!, R[0]![2]! - R[2]![0]!, R[1]![0]! - R[0]![1]!];
  if (Math.hypot(...k) < 1e-9) {
    if (a < 1e-6) return { k: [0, 0, 1], a: 0 };
    // a half turn: the axis is the column of R + I with the largest norm
    const cols = [0, 1, 2].map((c) => [R[0]![c]! + (c === 0 ? 1 : 0), R[1]![c]! + (c === 1 ? 1 : 0), R[2]![c]! + (c === 2 ? 1 : 0)] as Vec3);
    k = cols.reduce((best, v) => (Math.hypot(...v) > Math.hypot(...best) ? v : best));
  }
  return { k: unit(k), a };
}

/** The lateral surface cut along `cut` at progress t (0 = the solid's surface, 1 = flat, facing the camera, beside the solid). */
export function sidePose(fig: Fig, cut: readonly [string, string], t: number, n = 48): SidePose | null {
  const g = roundGeo(fig);
  if (!g) return null;
  const base = g.kind === 'cone' ? cut[1] : cut[0];
  const wc = fig.pts[base] && onSide(g, fig.pts[base]!);
  if (!wc) return null;
  const thm = wc.th + Math.PI; // the generatrix that stays put
  const et: Vec3 = [-Math.sin(thm), Math.cos(thm), 0]; // counter-clockwise along the surface there
  const cam = fig.camera;
  const right: Vec3 = [Math.cos(cam.yaw * RAD), -Math.sin(cam.yaw * RAD), 0];
  const facing: Vec3 = [-Math.sin(cam.yaw * RAD), -Math.cos(cam.yaw * RAD), 0];
  const up: Vec3 = [0, 0, 1];
  const rmax = Math.max(g.r, g.r2);
  let local: (u: number, s: number) => Vec3; // the surface at progress t, before the final turn and slide
  let origin: Vec3;
  let frame: [Vec3, Vec3, Vec3];
  let half: number; // half the width of the flat net
  let lift = 0; // height of the flat net's origin above the base plane
  if (g.kind === 'cylinder') {
    const en: Vec3 = [Math.cos(thm), Math.sin(thm), 0];
    origin = add(g.o, mul(en, g.r));
    frame = [et, up, en];
    half = Math.PI * g.r;
    const k = 1 - t; // curvature times r
    local = (u, s) => {
      const sig = g.r * (u - Math.PI);
      const z: Vec3 = [0, 0, g.h * s];
      if (k < 1e-6) return add(add(origin, mul(et, sig)), z);
      const R = g.r / k;
      const phi = sig / R;
      return add(add(origin, add(mul(et, R * Math.sin(phi)), mul(sub(mul(en, Math.cos(phi)), en), R))), z);
    };
  } else {
    // the cone (for a frustum, the cone it was cut from): apex V, slant l to the base rim
    const big = g.r > g.r2;
    const H = (g.h * g.r) / (g.r - g.r2);
    const V: Vec3 = g.kind === 'cone' ? g.top : [g.o[0], g.o[1], g.o[2] + H];
    const rimM = sidePoint(g, thm, big ? 0 : 1);
    const g0 = unit(sub(rimM, V));
    const nh = sideNormal(g, thm); // outward, at right angles to every generatrix
    const L0 = Math.hypot(...sub(sidePoint(g, thm, 0), V));
    const L1 = Math.hypot(...sub(sidePoint(g, thm, 1), V));
    const lMax = Math.max(L0, L1);
    const rFar = big ? g.r : g.r2; // radius of the circle at distance lMax
    const sweep = (TAU * rFar) / lMax; // angle of the flat sector
    origin = V;
    frame = [et, cross(nh, et), nh]; // y: towards the apex when it is above (the sector hangs from it), else away
    half = lMax * Math.sin(Math.min(sweep / 2, Math.PI / 2));
    lift = g.kind === 'cone' ? g.h : H;
    const rho = rFar + (lMax - rFar) * t; // base radius of the cone the surface wraps at this moment (same slant)
    const gam = Math.asin(Math.min(1, rho / lMax));
    const axis = sub(mul(g0, Math.cos(gam)), mul(nh, Math.sin(gam)));
    const wv = add(mul(g0, Math.sin(gam)), mul(nh, Math.cos(gam)));
    local = (u, s) => {
      const d = L0 + (L1 - L0) * s;
      const psi = ((u - Math.PI) * rFar) / lMax; // angle in the flat sector from the fixed generatrix
      const phi = (psi * lMax) / rho;
      return add(V, mul(add(mul(axis, Math.cos(gam)), mul(add(mul(wv, Math.cos(phi)), mul(et, Math.sin(phi))), Math.sin(gam))), d));
    };
  }
  // turn to face the default camera and slide to the right of the solid
  const { k, a } = frameTurn(frame, [right, up, facing]);
  const target: Vec3 = add([g.o[0], g.o[1], g.o[2] + lift], mul(right, rmax + 0.35 * rmax + half));
  const shift = sub(target, origin);
  const place = (p: Vec3): Vec3 => add(add(origin, rot(sub(p, origin), k, a * t)), mul(shift, t));
  const outline: Vec3[] = [];
  for (let i = 0; i <= n; i++) outline.push(place(local((TAU * i) / n, 0)));
  for (let i = 1; i <= 8; i++) outline.push(place(local(TAU, i / 8)));
  if (g.kind === 'cone') outline.push(place(local(0, 1)));
  else for (let i = n - 1; i >= 0; i--) outline.push(place(local((TAU * i) / n, 1)));
  for (let i = 7; i >= 1; i--) outline.push(place(local(0, i / 8)));
  const pts = sideNames(fig, cut).map(({ name, u, s }) => ({ name, at: place(u < 0 ? local(0, 1) : local(u, s)) }));
  return { outline, pts };
}
