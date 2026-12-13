// Unfolding faces of a solid in the 3D view (2026-12, 展开图): the solid3d entity `net(EBC,ECD)`.
//
// A chain of two or more faces, each sharing an edge with the one before it (the compiler has checked it and writes
// each face in the solid's own vertex order, `boardscript/net.py`). The first face stays where it is; face k turns
// about the edge it shares with face k-1 by the angle that brings its outward normal onto face k-1's, so at t = 1 every
// face lies in the plane of the first one, on the far side of its hinge (for a convex solid that is the outside turn,
// π minus the dihedral angle). Turns compose: face k moves with face k-1 (T_k = R_1 ∘ … ∘ R_k, each R_j about hinge j
// in the solid's own coordinates).
//
// Names follow `boardscript/net.py` and the kernel's net figure: the first face keeps its names, every vertex a later
// face brings is a moved copy with a prime (D'), one more prime when the name is taken (A'').
//
// Pure functions of (fig, faces, t); the drawing is in fig3d.ts.
import type { Fig, Vec3 } from '@lt/contracts';

const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = (a: Vec3): Vec3 => mul(a, 1 / (Math.hypot(a[0], a[1], a[2]) || 1));

/** "ABB1A1" → ["A","B","B1","A1"]; "BD'" → ["B","D'"] (primes belong to the point before them). */
export const splitNetPts = (s: string): string[] => s.match(/[A-Z]\d*'*/g) ?? [];

const edges = (f: readonly string[]): Set<string> => new Set(f.map((a, i) => [a, f[(i + 1) % f.length]!].sort().join('|')));

/** The edge two neighbouring faces share, its ends in the order they come in `face`; null when there is none. */
export function netHinge(prev: readonly string[], face: readonly string[]): [string, string] | null {
  const shared = [...edges(prev)].filter((e) => edges(face).has(e));
  if (!shared.length) return null;
  const [x, y] = shared[0]!.split('|') as [string, string];
  const ends = face.filter((v) => v === x || v === y);
  return [ends[0]!, ends[1]!];
}

/** 2D names of every face of a chain: [[E,B,C],[E,C,D]] → [[E,B,C],[E,C,D']]. */
export function netNames(faces: readonly (readonly string[])[]): string[][] {
  if (!faces.length) return [];
  const out = [[...faces[0]!]];
  const taken = new Set(faces[0]);
  for (let k = 1; k < faces.length; k++) {
    const [prev, face] = [faces[k - 1]!, faces[k]!];
    const before = new Map(prev.map((v, i) => [v, out[k - 1]![i]!]));
    const ends = netHinge(prev, face) ?? ['', ''];
    out.push(face.map((v) => {
      if (v === ends[0] || v === ends[1]) return before.get(v)!;
      let name = `${v}'`;
      while (taken.has(name)) name += "'";
      taken.add(name);
      return name;
    }));
  }
  return out;
}

/** Outward normal of a face listed counter-clockwise from outside (Newell). */
function normal(fig: Fig, face: readonly string[]): Vec3 {
  let n: Vec3 = [0, 0, 0];
  for (let i = 0; i < face.length; i++) n = add(n, cross(fig.pts[face[i]!]!, fig.pts[face[(i + 1) % face.length]!]!));
  return unit(n);
}

/** Rotation of p about the line through o with unit direction u by θ (right hand). */
function turn(p: Vec3, o: Vec3, u: Vec3, th: number): Vec3 {
  const v = sub(p, o);
  const [c, s] = [Math.cos(th), Math.sin(th)];
  return add(o, add(add(mul(v, c), mul(cross(u, v), s)), mul(u, dot(u, v) * (1 - c))));
}

export interface NetPose {
  /** per face of the chain: its vertices at this moment (same order as the face) and their 2D names */
  faces: { pts: Vec3[]; names: string[] }[];
  /** the full turn of each face about its hinge, radians (0 for the first face) */
  angles: number[];
}

/** Faces of the chain at progress t (0 = folded as in the solid, 1 = flat in the first face's plane). */
export function netPose(fig: Fig, faces: readonly (readonly string[])[], t: number): NetPose {
  const names = netNames(faces);
  const turns: { o: Vec3; u: Vec3; th: number }[] = [];
  const angles = [0];
  for (let k = 1; k < faces.length; k++) {
    const h = netHinge(faces[k - 1]!, faces[k]!);
    if (!h || !fig.pts[h[0]] || !fig.pts[h[1]]) {
      turns.push({ o: [0, 0, 0], u: [0, 0, 1], th: 0 });
      angles.push(0);
      continue;
    }
    const [o, u] = [fig.pts[h[0]]!, unit(sub(fig.pts[h[1]]!, fig.pts[h[0]]!))];
    const [nk, np] = [normal(fig, faces[k]!), normal(fig, faces[k - 1]!)];
    const th = Math.atan2(dot(u, cross(nk, np)), dot(nk, np));
    turns.push({ o, u, th });
    angles.push(th);
  }
  const place = (p: Vec3, k: number): Vec3 => {
    let q = p;
    for (let j = k; j >= 1; j--) q = turn(q, turns[j - 1]!.o, turns[j - 1]!.u, turns[j - 1]!.th * t);
    return q;
  };
  return {
    faces: faces.map((f, k) => ({ pts: f.map((v) => place(fig.pts[v] ?? [0, 0, 0], k)), names: names[k]! })),
    angles,
  };
}

/** The moved copies of a pose (every vertex a later face brings), each once: name and position. */
export function netMoved(pose: NetPose): { name: string; at: Vec3 }[] {
  const first = new Set(pose.faces[0]?.names ?? []);
  const seen = new Set<string>();
  const out: { name: string; at: Vec3 }[] = [];
  pose.faces.forEach((f) => f.names.forEach((name, i) => {
    if (first.has(name) || seen.has(name)) return;
    seen.add(name);
    out.push({ name, at: f.pts[i]! });
  }));
  return out;
}
