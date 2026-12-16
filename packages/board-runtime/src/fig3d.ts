// 3D figures without WebGL: orthographic projection, analytic hidden-edge rule for convex solids,
// and a pure (fig, state) → SVG markup renderer. Camera convention: docs/handoff/WP0.md §4.
import type { Camera, Fig, MarkRel, Op, Vec3 } from '@lt/contracts';
import { netMoved, netPose, splitNetPts } from './net3d';
import { rimRuns, roundGeo, roundSamples, roundSegVisible, sideCut, sidePose, sidePoint, silhouettes, toViewer } from './round3d';
import { typesetMath, mathMarkup } from './typeset';
import { clamp, clamp01, easeInOut, easeOut, esc, f2 } from './util';

// ---------- vectors & projection ----------

const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const len = (a: Vec3): number => Math.hypot(a[0], a[1], a[2]);
const unit = (a: Vec3): Vec3 => mul(a, 1 / (len(a) || 1));
const RAD = Math.PI / 180;

export interface P2 {
  x: number;
  y: number;
}

/** Orthographic projection; `y` points up. */
export function project(p: Vec3, cam: Camera): P2 & { depth: number } {
  const [cy, sy, cp, sp] = [Math.cos(cam.yaw * RAD), Math.sin(cam.yaw * RAD), Math.cos(cam.pitch * RAD), Math.sin(cam.pitch * RAD)];
  const x1 = p[0] * cy - p[1] * sy;
  const y1 = p[0] * sy + p[1] * cy;
  return { x: x1, y: y1 * sp + p[2] * cp, depth: -y1 * cp + p[2] * sp };
}

/** Unit vector pointing from the scene to the viewer. */
export function viewDir(cam: Camera): Vec3 {
  const [cy, sy, cp, sp] = [Math.cos(cam.yaw * RAD), Math.sin(cam.yaw * RAD), Math.cos(cam.pitch * RAD), Math.sin(cam.pitch * RAD)];
  return [-sy * cp, -cy * cp, sp];
}

// ---------- topology ----------

/** "A1M" → ["A1","M"]; a point name is a capital letter plus optional digits (and primes on a moved net vertex). */
export const splitPts = splitNetPts;
export const segKey = (a: string, b: string): string => (a < b ? `${a}-${b}` : `${b}-${a}`);

export type Ent =
  | { t: 'pt'; p: string }
  | { t: 'seg'; a: string; b: string }
  | { t: 'face'; pts: string[] }
  | { t: 'ang'; pts: string[] }
  /** 2026-12: a chain of faces turning about their shared edges into the first face's plane (net3d.ts) */
  | { t: 'net'; faces: string[][] }
  | { t: 'body' };

export function parseEnt(s: string): Ent | null {
  if (s === 'body') return { t: 'body' };
  const net = /^net\((.*)\)$/.exec(s);
  if (net) return { t: 'net', faces: net[1]!.split(',').map((x) => splitPts(x.trim())) };
  const call = /^(face|ang)\((.*)\)$/.exec(s);
  if (call) return { t: call[1] as 'face' | 'ang', pts: call[2]!.split(',').map((x) => x.trim()) };
  const pts = splitPts(s);
  if (pts.join('') !== s) return null;
  if (pts.length === 1) return { t: 'pt', p: pts[0]! };
  if (pts.length === 2) return { t: 'seg', a: pts[0]!, b: pts[1]! };
  return null;
}

/** Outward normal of a face (Newell's method; vertices are CCW seen from outside). */
export function faceNormal(fig: Fig, face: string[]): Vec3 {
  let n: Vec3 = [0, 0, 0];
  for (let i = 0; i < face.length; i++) {
    const a = fig.pts[face[i]!]!;
    const b = fig.pts[face[(i + 1) % face.length]!]!;
    n = add(n, cross(a, b));
  }
  return unit(n);
}

/** A face is front-facing when its outward normal points toward the viewer. */
export function frontFaces(fig: Fig, cam: Camera): boolean[] {
  const d = viewDir(cam);
  return fig.faces.map((f) => dot(faceNormal(fig, f), d) > 1e-9);
}

export interface Edge {
  a: string;
  b: string;
  /** indices of the adjacent faces */
  faces: number[];
}

/** Edges of the solid, derived from the face list. */
export function solidEdges(fig: Fig): Map<string, Edge> {
  const edges = new Map<string, Edge>();
  fig.faces.forEach((face, fi) => {
    face.forEach((a, i) => {
      const b = face[(i + 1) % face.length]!;
      const key = segKey(a, b);
      const e = edges.get(key) ?? { a, b, faces: [] };
      e.faces.push(fi);
      edges.set(key, e);
    });
  });
  return edges;
}

function onFace(fig: Fig, face: string[], n: Vec3, p: Vec3, eps: number): boolean {
  const o = fig.pts[face[0]!]!;
  if (Math.abs(dot(sub(p, o), n)) > eps) return false;
  for (let i = 0; i < face.length; i++) {
    const a = fig.pts[face[i]!]!;
    const b = fig.pts[face[(i + 1) % face.length]!]!;
    const e = sub(b, a);
    if (dot(cross(e, sub(p, a)), n) < -eps * len(e)) return false; // outside this edge
  }
  return true;
}

/**
 * The dashed-line rule (MVP-ARCH §4.2), convex solids only. An edge of the solid is solid when at
 * least one adjacent face is front-facing; any other segment is solid only when both ends lie on
 * one front face. Everything else is hidden (dashed).
 */
export function segVisible(fig: Fig, a: string, b: string, front: boolean[], edges = solidEdges(fig)): boolean {
  const edge = edges.get(segKey(a, b));
  if (edge) return edge.faces.some((fi) => front[fi]);
  const [pa, pb] = [fig.pts[a], fig.pts[b]];
  if (!pa || !pb) return true;
  const eps = 1e-4 * figExtent(fig);
  return fig.faces.some((face, fi) => {
    if (!front[fi]) return false;
    const n = faceNormal(fig, face);
    return onFace(fig, face, n, pa, eps) && onFace(fig, face, n, pb, eps);
  });
}

/** Solid / dashed for every edge and auxiliary segment (used by tests and debugging). */
export function classifySegs(fig: Fig, cam: Camera = fig.camera): Record<string, 'solid' | 'dashed'> {
  const front = frontFaces(fig, cam);
  const edges = solidEdges(fig);
  const out: Record<string, 'solid' | 'dashed'> = {};
  const d = toViewer(cam);
  const put = (a: string, b: string): void => {
    const vis = fig.round ? roundSegVisible(fig, a, b, d) : segVisible(fig, a, b, front, edges);
    out[segKey(a, b)] = vis ? 'solid' : 'dashed';
  };
  for (const e of edges.values()) put(e.a, e.b);
  for (const [a, b] of Object.values(fig.segs)) put(a, b);
  return out;
}

export function figExtent(fig: Fig): number {
  const ps = [...Object.values(fig.pts), ...roundSamples(fig)];
  let m = 0;
  for (let i = 0; i < 3; i++) m = Math.max(m, Math.max(...ps.map((p) => p[i]!)) - Math.min(...ps.map((p) => p[i]!)));
  return m || 1;
}

// ---------- state: a pure function of (ops, progress) ----------

export type FigOp = Extract<Op, { fig: string }>;

export interface FigState {
  cam: Camera;
  /** reveal progress per shown point / segment key */
  pts: Map<string, number>;
  segs: Map<string, { a: string; b: string; p: number }>;
  faces: Map<string, { pts: string[]; p: number }>;
  marks: Map<string, { rel: MarkRel; pts: string[]; p: number }>;
  meas: Map<string, { a: string; b: string; tex: string; p: number }>;
  /** unfolding nets (`net(…)` entities) and their progress */
  nets: Map<string, { faces: string[][]; p: number }>;
  /** 2026-12: progress of `body` on a round solid (its rims and silhouettes; Fig.round) */
  body: number;
  /** entities being flashed, with intensity 0..1 */
  pulses: { ent: Ent; v: number }[];
}

/** Two blinks over the op's duration; 0 at both ends so a finished pulse leaves nothing behind. */
export const pulseLevel = (p: number): number => (p <= 0 || p >= 1 ? 0 : 0.5 - 0.5 * Math.cos(4 * Math.PI * p));

export function figState(fig: Fig, ops: Iterable<readonly [FigOp, number]>): FigState {
  const st: FigState = { cam: { ...fig.camera }, pts: new Map(), segs: new Map(), faces: new Map(), marks: new Map(), meas: new Map(), nets: new Map(), body: 0, pulses: [] };
  const showPt = (name: string, p: number): void => {
    if (fig.pts[name]) st.pts.set(name, Math.max(st.pts.get(name) ?? 0, p));
  };
  const showSeg = (a: string, b: string, p: number): void => {
    if (!fig.pts[a] || !fig.pts[b]) return;
    const key = segKey(a, b);
    const old = st.segs.get(key);
    if (!old || p > old.p) st.segs.set(key, { a: old?.a ?? a, b: old?.b ?? b, p });
  };
  const show = (ent: Ent, p: number): void => {
    if (ent.t === 'pt') showPt(ent.p, p);
    else if (ent.t === 'seg') showSeg(ent.a, ent.b, p);
    else if (ent.t === 'face') st.faces.set([...ent.pts].sort().join(','), { pts: ent.pts, p });
    else if (ent.t === 'ang') st.marks.set(`arc:${ent.pts.join(',')}`, { rel: 'arc', pts: ent.pts, p });
    else if (ent.t === 'net') {
      const key = ent.faces.map((f) => f.join('')).join(',');
      st.nets.set(key, { faces: ent.faces, p: Math.max(st.nets.get(key)?.p ?? 0, p) });
    }
    else {
      for (const e of solidEdges(fig).values()) showSeg(e.a, e.b, p);
      for (const f of fig.faces) for (const v of f) showPt(v, p);
      if (fig.round) {
        st.body = Math.max(st.body, p);
        for (const v of fig.round.pts) showPt(v, p);
      }
    }
  };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents) {
        const ent = parseEnt(s);
        if (ent) show(ent, p);
      }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0)
        for (const s of op.ents) {
          const ent = parseEnt(s);
          if (ent) st.pulses.push({ ent, v });
        }
    } else if (op.k === 'fig.mark') {
      const key = `${op.rel}:${op.pts.join(',')}`;
      st.marks.set(key, { rel: op.rel, pts: op.pts, p: Math.max(st.marks.get(key)?.p ?? 0, p) });
    } else if (op.k === 'fig.meas') {
      for (const s of op.ents) {
        const ent = parseEnt(s);
        if (ent?.t === 'seg' && fig.pts[ent.a] && fig.pts[ent.b]) st.meas.set(segKey(ent.a, ent.b), { a: ent.a, b: ent.b, tex: op.tex, p });
      }
    } else if (op.k === 'fig.view') {
      const e = easeInOut(p);
      if (op.yaw != null) st.cam.yaw += (op.yaw - st.cam.yaw) * e;
      if (op.pitch != null) st.cam.pitch += (op.pitch - st.cam.pitch) * e;
      if (op.spin != null) st.cam.yaw += op.spin * e;
    }
  }
  return st;
}

// ---------- drawing ----------

export interface FigView {
  w: number;
  h: number;
  /** user drag offset added to the camera, degrees */
  dyaw?: number;
  dpitch?: number;
  /** entities the lesson shows (FigBox.used): an unfolding net in it keeps room for its flat faces from the start */
  used?: ReadonlySet<string>;
  /**
   * v1.1 (V11-ARCH §6.4): the figure the scale, the placement and the mark sizes come from; default `fig`. A lesson
   * figure with what a live answer added merged in is drawn with `fitFrom` = the lesson's own figure, so what was
   * there does not move (the server keeps the new points near the old box).
   */
  fitFrom?: Fig;
}

export const FIG_COLORS = {
  ink: '#1f2a44',
  aux: '#1c6fd1',
  hidden: '#7c8799',
  mark: '#d9480f',
  pulse: '#f76707',
  face: '#4c6ef5',
  meas: '#0b7285',
  halo: '#fffefb',
};

export interface FigFit {
  /** px per world unit */
  scale: number;
  /** 3D point the figure turns about (centre of its bounding box) */
  center: Vec3;
  /** where `center` is drawn relative to the block centre, in world units of the projection */
  ox: number;
  oy: number;
}

/**
 * Scale and placement of a figure in a `w × h` block. Fixed per figure (computed for its default
 * camera, which is centred in the block), so dragging turns it about `center` without rescaling.
 */
export function figFit(fig: Fig, w: number, h: number, extra: readonly Vec3[] = []): FigFit {
  const ps = [...Object.values(fig.pts), ...roundSamples(fig), ...extra];
  const center = [0, 1, 2].map((i) => (Math.max(...ps.map((p) => p[i]!)) + Math.min(...ps.map((p) => p[i]!))) / 2) as Vec3;
  const qs = ps.map((p) => project(p, fig.camera));
  const [x0, x1, y0, y1] = [Math.min(...qs.map((q) => q.x)), Math.max(...qs.map((q) => q.x)), Math.min(...qs.map((q) => q.y)), Math.max(...qs.map((q) => q.y))];
  const c = project(center, fig.camera);
  const radius = Math.max(...ps.map((p) => len(sub(p, center)))) || 1;
  const scale = Math.min((w - 108) / (x1 - x0 || 1), (h - 64) / (y1 - y0 || 1), ((Math.min(w, h) / 2 - 8) / radius) * 1.45);
  return { scale, center, ox: c.x - (x0 + x1) / 2, oy: c.y - (y0 + y1) / 2 };
}

function distToSeg(p: P2, a: P2, b: P2): number {
  const [dx, dy] = [b.x - a.x, b.y - a.y];
  const t = clamp(((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy || 1), 0, 1);
  return Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy);
}

function labelMarkup(name: string, x: number, y: number, opacity: number, color: string = FIG_COLORS.ink): string {
  const m = /^([A-Z])(\d*)('*)$/.exec(name);
  const sub = m?.[2] ? `<tspan dy="5" font-size="11" font-style="normal">${m[2]}</tspan>` : '';
  const primes = m?.[3] ? `<tspan${m[2] ? ' dy="-5"' : ''} font-style="normal">${'′'.repeat(m[3].length)}</tspan>` : '';
  return `<text x="${f2(x)}" y="${f2(y)}" text-anchor="middle" dominant-baseline="central" font-family="'Times New Roman',Times,serif" font-size="17" font-style="italic" fill="${color}" stroke="${FIG_COLORS.halo}" stroke-width="3.5" stroke-linejoin="round" paint-order="stroke" opacity="${f2(opacity)}">${esc(m?.[1] ?? name)}${sub}${primes}</text>`;
}

/** A net entity at progress t: its pieces (polygons in 3D) and its named points that are not drawn by the solid
 * (moved copies; on a round solid every point of the lateral net). Null when the entity does not fit the figure. */
export function netShape(fig: Fig, faces: readonly (readonly string[])[], t: number): { polys: { pts: Vec3[]; name: string }[]; moved: { name: string; at: Vec3 }[] } | null {
  if (fig.round) {
    const cut = faces.length === 1 ? sideCut(fig, faces[0]!) : null;
    const pose = cut && sidePose(fig, cut, t);
    return pose ? { polys: [{ pts: pose.outline, name: cut!.join('') }], moved: pose.pts } : null;
  }
  if (!faces.every((f) => f.length >= 3 && f.every((v) => fig.pts[v]))) return null;
  const pose = netPose(fig, faces, t);
  return { polys: pose.faces.map((f) => ({ pts: f.pts, name: f.names.join('') })), moved: netMoved(pose) };
}

/** SVG markup of the figure in a `w × h` box. Pure: same (fig, state, view) → same string. */
export function figSvg(fig: Fig, st: FigState, view: FigView): string {
  const C = FIG_COLORS;
  const cam: Camera = { yaw: st.cam.yaw + (view.dyaw ?? 0), pitch: clamp(st.cam.pitch + (view.dpitch ?? 0), -89, 89) };
  const flat: Vec3[] = []; // where the nets the lesson unfolds end up: the fit keeps room for them all along
  for (const s of view.used ?? []) {
    const e = parseEnt(s);
    if (e?.t === 'net') flat.push(...(netShape(fig, e.faces, 1)?.polys.flatMap((f) => f.pts) ?? []));
  }
  for (const n of st.nets.values()) flat.push(...(netShape(fig, n.faces, 1)?.polys.flatMap((f) => f.pts) ?? []));
  const fitFig = view.fitFrom ?? fig;
  const { scale, center, ox, oy } = figFit(fitFig, view.w, view.h, flat);
  const c0 = project(center, cam);
  const toScreen = (p: Vec3): P2 => {
    const q = project(p, cam);
    return { x: view.w / 2 + (q.x - c0.x + ox) * scale, y: view.h / 2 - (q.y - c0.y + oy) * scale };
  };
  const S = (name: string): P2 => toScreen(fig.pts[name]!);
  const front = frontFaces(fig, cam);
  const edges = solidEdges(fig);
  const ext = figExtent(fitFig);
  const poly = (pts: string[]): string => pts.filter((n) => fig.pts[n]).map((n) => { const q = S(n); return `${f2(q.x)},${f2(q.y)}`; }).join(' ');
  const out: string[] = [];

  // faces
  for (const f of st.faces.values()) out.push(`<polygon points="${poly(f.pts)}" fill="${C.face}" fill-opacity="${f2(0.12 * f.p)}" stroke="none"/>`);
  for (const { ent, v } of st.pulses)
    if (ent.t === 'face') out.push(`<polygon points="${poly(ent.pts)}" fill="${C.pulse}" fill-opacity="${f2(0.3 * v)}" stroke="${C.pulse}" stroke-opacity="${f2(v)}" stroke-width="1.5" stroke-linejoin="round"/>`);

  // segments: hidden ones first so solid lines paint over them
  const drawn: { a: P2; b: P2 }[] = [];
  const solid: string[] = [];
  const toward = toViewer(cam);
  const geo = roundGeo(fig);
  if (geo && st.body > 0) {
    // a round solid: the rims (hidden stretches dashed) and the silhouette generatrices
    const e = easeOut(st.body);
    const polyline = (ps: Vec3[]): string => ps.map((q) => { const s2 = toScreen(q); return `${f2(s2.x)},${f2(s2.y)}`; }).join(' ');
    for (const rim of geo.kind === 'cone' ? [0] as const : [0, 1] as const) {
      for (const run of rimRuns(geo, rim, toward, e)) {
        const sp = run.pts.map(toScreen);
        for (let i = 0; i + 1 < sp.length; i += 4) drawn.push({ a: sp[i]!, b: sp[Math.min(i + 4, sp.length - 1)]! });
        if (run.vis) solid.push(`<polyline data-rim="${rim}" points="${polyline(run.pts)}" fill="none" stroke="${C.ink}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`);
        else out.push(`<polyline data-rim="${rim}" points="${polyline(run.pts)}" fill="none" stroke="${C.hidden}" stroke-width="1.4" stroke-dasharray="5 4.5"/>`);
      }
    }
    for (const th of silhouettes(geo, toward)) {
      const [a, b] = [toScreen(sidePoint(geo, th, 0)), toScreen(sidePoint(geo, th, 1))];
      const tip = { x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e };
      drawn.push({ a, b: tip });
      solid.push(`<line data-silhouette="1" x1="${f2(a.x)}" y1="${f2(a.y)}" x2="${f2(tip.x)}" y2="${f2(tip.y)}" stroke="${C.ink}" stroke-width="2" stroke-linecap="round"/>`);
    }
  }
  const visible = (a: string, b: string): boolean => (fig.round ? roundSegVisible(fig, a, b, toward) : segVisible(fig, a, b, front, edges));
  for (const [key, s] of st.segs) {
    const [a, b] = [S(s.a), S(s.b)];
    const e = easeOut(s.p);
    const tip = { x: a.x + (b.x - a.x) * e, y: a.y + (b.y - a.y) * e };
    drawn.push({ a, b: tip });
    const isEdge = edges.has(key);
    const line = `x1="${f2(a.x)}" y1="${f2(a.y)}" x2="${f2(tip.x)}" y2="${f2(tip.y)}" stroke-linecap="round"`;
    if (visible(s.a, s.b)) solid.push(`<line ${line} stroke="${isEdge ? C.ink : C.aux}" stroke-width="${isEdge ? 2 : 1.8}"/>`);
    else out.push(`<line ${line} stroke="${isEdge ? C.hidden : C.aux}" stroke-opacity="${isEdge ? 1 : 0.8}" stroke-width="1.4" stroke-dasharray="5 4.5"/>`);
  }
  out.push(...solid);

  // unfolding nets: the chain turning about its hinges into the first face's plane, outlined in the auxiliary colour;
  // the moved copies of vertices get their primed names as the turn ends
  const netDrawn: { moved: { name: string; at: Vec3 }[]; pts: Vec3[]; p: number }[] = [];
  for (const n of st.nets.values()) {
    const shape = netShape(fig, n.faces, easeInOut(n.p));
    if (!shape) continue;
    netDrawn.push({ moved: shape.moved, pts: shape.polys.flatMap((f) => f.pts), p: n.p });
    shape.polys.forEach((f, k) => {
      const pts = f.pts.map((q) => { const s2 = toScreen(q); return `${f2(s2.x)},${f2(s2.y)}`; }).join(' ');
      out.push(`<polygon data-net="${esc(f.name)}" points="${pts}" fill="${C.face}" fill-opacity="${f2((k || fig.round ? 0.16 : 0.1) * clamp01(n.p * 3))}" stroke="${C.aux}" stroke-width="1.8" stroke-linejoin="round" stroke-opacity="${f2(clamp01(n.p * 3))}"/>`);
      for (let i = 0; i < f.pts.length; i++) {
        const [a, b] = [toScreen(f.pts[i]!), toScreen(f.pts[(i + 1) % f.pts.length]!)];
        drawn.push({ a, b });
      }
    });
  }

  // relation marks
  const pathReveal = (d: string, p: number, extra = ''): string =>
    `<path d="${d}" fill="none" stroke="${C.mark}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="${f2(1 - easeOut(p))}"${extra}/>`;
  const arcPath = (pts: string[], r: number): string | null => {
    const [X, V, Y] = pts.map((n) => fig.pts[n]);
    if (!X || !V || !Y) return null;
    const [u, w] = [unit(sub(X, V)), unit(sub(Y, V))];
    const ang = Math.acos(clamp(dot(u, w), -1, 1));
    const perp = unit(sub(w, mul(u, dot(u, w))));
    const n = 18;
    let d = '';
    for (let i = 0; i <= n; i++) {
      const t = (ang * i) / n;
      const q = toScreen(add(V, add(mul(u, r * Math.cos(t)), mul(perp, r * Math.sin(t)))));
      d += `${i ? 'L' : 'M'}${f2(q.x)} ${f2(q.y)}`;
    }
    return d;
  };
  for (const m of st.marks.values()) {
    if (m.rel === 'right') {
      const [X, V, Y] = m.pts.map((n) => fig.pts[n]);
      if (!X || !V || !Y) continue;
      const s = 0.09 * ext;
      const [u, w] = [mul(unit(sub(X, V)), s), mul(unit(sub(Y, V)), s)];
      const [p1, p2, p3] = [toScreen(add(V, u)), toScreen(add(V, add(u, w))), toScreen(add(V, w))];
      out.push(pathReveal(`M${f2(p1.x)} ${f2(p1.y)}L${f2(p2.x)} ${f2(p2.y)}L${f2(p3.x)} ${f2(p3.y)}`, m.p));
    } else if (m.rel === 'arc') {
      const d = arcPath(m.pts, 0.15 * ext);
      const v = fig.pts[m.pts[1]!];
      if (!d || !v) continue;
      const q = toScreen(v);
      out.push(`<path d="${d}L${f2(q.x)} ${f2(q.y)}Z" fill="${C.mark}" fill-opacity="${f2(0.14 * m.p)}" stroke="none"/>`, pathReveal(d, m.p));
    } else if (m.pts.length === 4) {
      // equal: one tick across each segment; parallel: one chevron along each segment
      for (const [a, b] of [[m.pts[0]!, m.pts[1]!], [m.pts[2]!, m.pts[3]!]] as const) {
        if (!fig.pts[a] || !fig.pts[b]) continue;
        const [pa, pb] = [S(a), S(b)];
        const L = Math.hypot(pb.x - pa.x, pb.y - pa.y) || 1;
        const [tx, ty] = [(pb.x - pa.x) / L, (pb.y - pa.y) / L];
        const [mx, my] = [(pa.x + pb.x) / 2, (pa.y + pb.y) / 2];
        const d = m.rel === 'equal'
          ? `M${f2(mx - ty * 6)} ${f2(my + tx * 6)}L${f2(mx + ty * 6)} ${f2(my - tx * 6)}`
          : `M${f2(mx - tx * 5 - ty * 5)} ${f2(my - ty * 5 + tx * 5)}L${f2(mx + tx * 4)} ${f2(my + ty * 4)}L${f2(mx - tx * 5 + ty * 5)} ${f2(my - ty * 5 - tx * 5)}`;
        out.push(pathReveal(d, m.p));
      }
    }
  }

  // pulses on lines, points and angles
  for (const { ent, v } of st.pulses) {
    const glow = (a: string, b: string): void => {
      if (!fig.pts[a] || !fig.pts[b]) return;
      const [pa, pb] = [S(a), S(b)];
      const line = `x1="${f2(pa.x)}" y1="${f2(pa.y)}" x2="${f2(pb.x)}" y2="${f2(pb.y)}" stroke="${C.pulse}" stroke-linecap="round"`;
      out.push(`<line ${line} stroke-width="${f2(7 + 6 * v)}" stroke-opacity="${f2(0.28 * v)}"/>`, `<line ${line} stroke-width="${f2(2.2 + 1.6 * v)}" stroke-opacity="${f2(v)}"/>`);
    };
    if (ent.t === 'net') {
      const p = st.nets.get(ent.faces.map((f) => f.join('')).join(','))?.p ?? 1;
      for (const f of netShape(fig, ent.faces, easeInOut(p))?.polys ?? [])
        out.push(`<polygon points="${f.pts.map((q) => { const s2 = toScreen(q); return `${f2(s2.x)},${f2(s2.y)}`; }).join(' ')}" fill="${C.pulse}" fill-opacity="${f2(0.22 * v)}" stroke="${C.pulse}" stroke-opacity="${f2(v)}" stroke-width="2" stroke-linejoin="round"/>`);
    }
    if (ent.t === 'seg') glow(ent.a, ent.b);
    else if (ent.t === 'body' && geo) {
      const line = (ps: Vec3[]): void => {
        const d = ps.map((q, i) => { const s2 = toScreen(q); return `${i ? 'L' : 'M'}${f2(s2.x)} ${f2(s2.y)}`; }).join('');
        out.push(`<path d="${d}" fill="none" stroke="${C.pulse}" stroke-linecap="round" stroke-width="${f2(7 + 6 * v)}" stroke-opacity="${f2(0.28 * v)}"/>`, `<path d="${d}" fill="none" stroke="${C.pulse}" stroke-linecap="round" stroke-width="${f2(2.2 + 1.6 * v)}" stroke-opacity="${f2(v)}"/>`);
      };
      for (const rim of geo.kind === 'cone' ? [0] as const : [0, 1] as const) line(rimRuns(geo, rim, toward).flatMap((r) => r.pts));
      for (const th of silhouettes(geo, toward)) line([sidePoint(geo, th, 0), sidePoint(geo, th, 1)]);
    } else if (ent.t === 'body') for (const e of edges.values()) glow(e.a, e.b);
    else if (ent.t === 'pt' && fig.pts[ent.p]) {
      const q = S(ent.p);
      out.push(`<circle cx="${f2(q.x)}" cy="${f2(q.y)}" r="${f2(5 + 5 * v)}" fill="${C.pulse}" fill-opacity="${f2(0.25 * v)}" stroke="${C.pulse}" stroke-opacity="${f2(v)}" stroke-width="1.5"/>`);
    } else if (ent.t === 'ang') {
      const d = arcPath(ent.pts, 0.15 * ext);
      const vtx = fig.pts[ent.pts[1]!];
      if (d && vtx) {
        const q = toScreen(vtx);
        out.push(`<path d="${d}L${f2(q.x)} ${f2(q.y)}Z" fill="${C.pulse}" fill-opacity="${f2(0.35 * v)}" stroke="${C.pulse}" stroke-opacity="${f2(v)}" stroke-width="1.5"/>`);
      }
    }
  }

  // points and their labels: of 8 directions, take the one farthest from the drawn lines
  const cs = toScreen(center);
  const busy: (P2 & { r: number })[] = []; // discs that later labels keep clear of
  for (const [name, p] of st.pts) {
    const q = S(name);
    const r = 2.6 * easeOut(clamp01(p * 2));
    out.push(`<circle cx="${f2(q.x)}" cy="${f2(q.y)}" r="${f2(r)}" fill="${C.ink}"/>`);
    const away = Math.atan2(q.y - cs.y, q.x - cs.x);
    let best = { score: -Infinity, x: q.x, y: q.y };
    for (let k = 0; k < 8; k++) {
      const a = away + (k * Math.PI) / 4;
      const c = { x: q.x + Math.cos(a) * 15, y: q.y + Math.sin(a) * 15 };
      let score = Math.min(24, ...drawn.map((s) => distToSeg(c, s.a, s.b)));
      score -= Math.min(k, 8 - k) * 1.2; // prefer pointing away from the centre
      if (c.x < 10 || c.x > view.w - 10 || c.y < 10 || c.y > view.h - 10) score -= 30;
      if (score > best.score) best = { score, x: c.x, y: c.y };
    }
    busy.push({ x: q.x, y: q.y, r: 5 }, { x: best.x, y: best.y, r: 10 });
    out.push(labelMarkup(name, best.x, best.y, clamp01(p * 2 - 0.4)));
  }

  // the moved copies of an unfolding net: a dot and the primed name, away from the net's middle
  for (const { moved, pts, p } of netDrawn) {
    const all = pts.map(toScreen);
    const mid = { x: all.reduce((a, q) => a + q.x, 0) / (all.length || 1), y: all.reduce((a, q) => a + q.y, 0) / (all.length || 1) };
    const show = clamp01((p - 0.7) / 0.3);
    if (show <= 0) continue;
    for (const m of moved) {
      const q = toScreen(m.at);
      const d = Math.hypot(q.x - mid.x, q.y - mid.y) || 1;
      const [lx, ly] = [q.x + ((q.x - mid.x) / d) * 15, q.y + ((q.y - mid.y) / d) * 15];
      busy.push({ x: q.x, y: q.y, r: 5 }, { x: lx, y: ly, r: 10 });
      out.push(`<circle cx="${f2(q.x)}" cy="${f2(q.y)}" r="${f2(2.6 * show)}" fill="${C.aux}"/>`, labelMarkup(m.name, lx, ly, show, C.aux));
    }
  }

  // measurements beside their segment: try both sides and three places along it, keep clear of
  // points, labels and other lines; ties go to the middle, on the side away from the centre. The
  // place is worked out from the projected segment on every frame, so the value turns with the
  // camera (`fig.view`, a drag) and stays with its segment (`data-meas` names it)
  for (const [key, m] of st.meas) {
    const [pa, pb] = [S(m.a), S(m.b)];
    const L = Math.hypot(pb.x - pa.x, pb.y - pa.y) || 1;
    let [nx, ny] = [-(pb.y - pa.y) / L, (pb.x - pa.x) / L];
    if (nx * ((pa.x + pb.x) / 2 - cs.x) + ny * ((pa.y + pb.y) / 2 - cs.y) < 0) [nx, ny] = [-nx, -ny];
    const size = 14;
    const t = typesetMath(m.tex);
    const [bw, bh] = [t.w * size, (t.h + t.d) * size];
    const rad = Math.hypot(bw, bh) / 2;
    const off = 6 + (Math.abs(nx) * bw) / 2 + (Math.abs(ny) * bh) / 2;
    let best = { score: -Infinity, x: 0, y: 0 };
    for (const [side, along, cost] of [[1, 0.5, 0], [-1, 0.5, 2], [1, 0.34, 3], [1, 0.66, 3], [-1, 0.34, 5], [-1, 0.66, 5]] as const) {
      const c = { x: pa.x + (pb.x - pa.x) * along + nx * off * side, y: pa.y + (pb.y - pa.y) * along + ny * off * side };
      let clear = Math.min(14, ...busy.map((o) => Math.hypot(c.x - o.x, c.y - o.y) - o.r - rad));
      for (const [k2, s2] of st.segs) if (k2 !== key) clear = Math.min(clear, distToSeg(c, S(s2.a), S(s2.b)) - bh / 2 + 4);
      if (c.x < bw / 2 + 4 || c.x > view.w - bw / 2 - 4 || c.y < bh / 2 + 4 || c.y > view.h - bh / 2 - 4) clear -= 40;
      if (clear - cost > best.score) best = { score: clear - cost, x: c.x, y: c.y };
    }
    busy.push({ x: best.x, y: best.y, r: rad });
    const [cx, cy] = [best.x, best.y - (1 - easeOut(m.p)) * 4];
    out.push(
      `<g data-meas="${m.a}${m.b}" data-x="${f2(best.x)}" data-y="${f2(best.y)}" opacity="${f2(clamp01(m.p * 1.5))}"><rect x="${f2(cx - bw / 2 - 3)}" y="${f2(cy - bh / 2 - 2)}" width="${f2(bw + 6)}" height="${f2(bh + 4)}" rx="4" fill="${C.halo}" fill-opacity="0.88"/>` +
        mathMarkup(t, cx - bw / 2, cy - bh / 2 + t.h * size, size, C.meas) + '</g>',
    );
  }
  return out.join('');
}
