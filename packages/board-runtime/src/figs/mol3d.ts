// mol3d: ball-and-stick models of small molecules (v0.3, docs/V03-ARCH.md §5.3). Entities:
// mol(id), lp(id), ang(id), cage(id), shape(id); `fig.meas` on ang(id) writes the value at the arc;
// `fig.view` and a drag turn every molecule together.
//
// Everything comes from `MolFig` (atom positions of the ideal VSEPR geometry, bond orders, lone-pair
// directions, the angle to mark, the outline of the electron-pair polyhedron, the name of the
// shape): no chemistry here. This file projects with the camera convention of ../fig3d.ts
// (`project`), paints the atoms and bonds of a molecule back to front, and lays the cells out.
// No WebGL: SVG only, like the solids.
import type { Camera, Mol, MolFig, Vec3 } from '@lt/contracts';
import { project, pulseLevel } from '../fig3d';
import { BOARD_FONT } from '../font';
import { mathMarkup, typesetMath } from '../typeset';
import { clamp, clamp01, easeInOut, easeOut, esc, f2 } from '../util';
import { INK, PULSE, haloMath, polyD, type Pt } from './draw';
import { exactStroke, sketchSvg } from './sketch';
import type { FigBox, FigOps, FigRenderer } from './registry';

export const MOL_H = 300;

export const MOL_COLORS = {
  bond: '#343a40',
  lobe: '#7048e8',
  dots: '#5f3dc4',
  arc: '#d9480f',
  cage: '#7c8799',
  shape: '#1c6fd1',
};

/** Ball colours by element (the usual model-kit colours, toned down for a white board). */
const ELEMENT: Record<string, string> = {
  H: '#f1f3f5', C: '#5c636e', N: '#4c6ef5', O: '#f03e3e', F: '#94d82d', Cl: '#40c057', Br: '#a0522d', I: '#9c36b5',
  S: '#fcc419', P: '#fd7e14', B: '#f4a9a0', Be: '#b2f2bb', Al: '#adb5bd', Si: '#c9a36b', As: '#b197fc', Se: '#ffa94d', Xe: '#3bc9db',
};
const OTHER = '#ced4da';

/** px: from the lowest point a model can reach down to the baseline of the formula, and on to the name of the shape */
const FORMULA_DROP = 34;
const SHAPE_DROP = 32;
const SCALE_MAX = 64;
/** in bond lengths: radius of the angle arc, how far a lone-pair lobe reaches, half its width */
const ARC_R = 0.52;
const LOBE_LEN = 0.9;
const LOBE_W = 0.22;

/**
 * Five or six atoms round a centre (PCl₅, SF₆): at the kernel's ball sizes the balls in front cover
 * the ones behind them whichever way the model is turned. Such a model is drawn with every ball this
 * much smaller (the centre too, so the elements keep their sizes relative to each other); then the
 * usual camera sees each ball clear of the others. Smaller molecules keep their sizes.
 */
const CROWDED = 5;
const CROWDED_BALL = 0.6;
const sizedMols = new WeakMap<Mol, Mol>();
/** The molecule with the ball radii it is drawn at. */
export function drawnMol(mol: Mol): Mol {
  if (mol.atoms.length - 1 < CROWDED) return mol;
  let out = sizedMols.get(mol);
  if (!out) sizedMols.set(mol, (out = { ...mol, atoms: mol.atoms.map((a) => ({ ...a, r: a.r * CROWDED_BALL })) }));
  return out;
}

export type MolEnt = { t: 'mol' | 'lp' | 'ang' | 'cage' | 'shape'; m: number };

/** Parses an entity string against the figure; null for a molecule it does not have, and for the lobes of one that has none. */
export function parseMolEnt(fig: MolFig, s: string): MolEnt | null {
  const x = /^(mol|lp|ang|cage|shape)\((\w+)\)$/.exec(s);
  if (!x) return null;
  const m = fig.mols.findIndex((mol) => mol.id === x[2]);
  if (m < 0 || (x[1] === 'lp' && !fig.mols[m]!.lobes.length)) return null;
  return { t: x[1] as MolEnt['t'], m };
}

export interface MolCell {
  /** centre of the model */
  cx: number;
  cy: number;
  /** px per bond length */
  scale: number;
  /** px: how far a model can reach from its centre, whichever way it is turned */
  reach: number;
  /** baselines of the formula and of the name of the shape */
  formulaY: number;
  shapeY: number;
}

/**
 * One cell per molecule, left to right, all at one scale: the largest at which the widest model
 * (its balls, lobes and outline, turned any way) stays inside its cell. Model, formula and name
 * are centred in the height of the block. Fixed by the figure and the block: a cell never moves.
 */
export function molCells(fig: MolFig, box: { w: number; h: number }): MolCell[] {
  const n = Math.max(1, fig.mols.length);
  const cw = box.w / n;
  const far = Math.max(1, ...fig.mols.map(drawnMol).flatMap((m) => [...m.atoms.map((a) => Math.hypot(...a.pos) + a.r), ...m.cage.pts.map((q) => Math.hypot(...q)), ...m.lobes.map((l) => Math.hypot(...(m.atoms[l.at]?.pos ?? [0, 0, 0])) + LOBE_LEN)]));
  const below = FORMULA_DROP + SHAPE_DROP + 10;
  const scale = Math.min(SCALE_MAX, (cw / 2 - 7) / far, (box.h - below - 12) / 2 / far);
  const reach = far * scale;
  const cy = (box.h - 2 * reach - below) / 2 + reach;
  return fig.mols.map((_, i) => ({ cx: cw * (i + 0.5), cy, scale, reach, formulaY: cy + reach + FORMULA_DROP, shapeY: cy + reach + FORMULA_DROP + SHAPE_DROP }));
}

/** Distance from a point to an axis-parallel box given by its centre and half sizes (0 inside). */
const boxDist = (px: number, py: number, cx: number, cy: number, hw: number, hh: number): number => Math.hypot(Math.max(0, Math.abs(px - cx) - hw), Math.max(0, Math.abs(py - cy) - hh));

// ---------- state: a pure function of (ops, progress) ----------

interface MolShown {
  mol: number;
  lp: number;
  ang: number;
  cage: number;
  shape: number;
  meas?: { tex: string; p: number };
}

interface MolState {
  cam: Camera;
  shown: MolShown[];
  pulses: { ent: MolEnt; v: number }[];
}

function molState(fig: MolFig, ops: FigOps): MolState {
  const st: MolState = { cam: { ...fig.camera }, shown: fig.mols.map(() => ({ mol: 0, lp: 0, ang: 0, cage: 0, shape: 0 })), pulses: [] };
  for (const [op, p] of ops) {
    if (p <= 0) continue;
    if (op.k === 'fig.show') {
      for (const s of op.ents) {
        const e = parseMolEnt(fig, s);
        if (e) st.shown[e.m]![e.t] = Math.max(st.shown[e.m]![e.t], p);
      }
    } else if (op.k === 'fig.pulse') {
      const v = pulseLevel(p);
      if (v > 0)
        for (const s of op.ents) {
          const e = parseMolEnt(fig, s);
          if (e) st.pulses.push({ ent: e, v });
        }
    } else if (op.k === 'fig.meas') {
      for (const s of op.ents) {
        const e = parseMolEnt(fig, s);
        if (e?.t === 'ang') st.shown[e.m]!.meas = { tex: op.tex, p };
      }
    } else if (op.k === 'fig.view') {
      // as for solids: yaw / pitch are targets, spin is a relative turn, eased over the op
      const e = easeInOut(p);
      if (op.yaw != null) st.cam.yaw += (op.yaw - st.cam.yaw) * e;
      if (op.pitch != null) st.cam.pitch += (op.pitch - st.cam.pitch) * e;
      if (op.spin != null) st.cam.yaw += op.spin * e;
    }
  }
  return st;
}

// ---------- drawing ----------

const add = (a: Vec3, b: Vec3, k = 1): Vec3 => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a: Vec3): Vec3 => {
  const n = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / n, a[1] / n, a[2] / n];
};

function mix(hex: string, to: number, k: number): string {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  return '#' + c.map((v) => Math.round(v + (to - v) * k).toString(16).padStart(2, '0')).join('');
}
const colorOf = (el: string): string => ELEMENT[el] ?? OTHER;
/** dark ink on a light ball, light ink on a dark one */
function inkOn(hex: string): string {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  return 0.299 * r! + 0.587 * g! + 0.114 * b! > 150 ? INK : '#ffffff';
}

/**
 * The outline of a ball of radius `r` px about the origin. v0.6: exact — a molecule's balls and bonds are
 * kernel data and never wobble (V05 §4.2); the seed is kept so callers need not change.
 */
function rim(seed: string, r: number): string {
  void seed;
  const R = f2(r);
  return `M${R} 0A${R} ${R} 0 1 1 -${R} 0A${R} ${R} 0 1 1 ${R} 0Z`;
}

/** The two bonds of the angle and the direction the arc bulges to (for a straight angle: upwards). */
function angleFrame(mol: Mol): { v: Vec3; u: Vec3; perp: Vec3; ang: number } | null {
  const [A, V, B] = [mol.atoms[mol.angle.a], mol.atoms[mol.angle.v], mol.atoms[mol.angle.b]];
  if (!A || !V || !B) return null;
  const [u, w] = [unit(sub(A.pos, V.pos)), unit(sub(B.pos, V.pos))];
  const ang = Math.acos(clamp(dot(u, w), -1, 1));
  let perp = sub(w, [u[0] * dot(u, w), u[1] * dot(u, w), u[2] * dot(u, w)]);
  if (Math.hypot(...perp) < 1e-6) {
    // the two bonds are in line (180°): any plane through the axis would do; take the one that goes up
    const up: Vec3 = Math.abs(u[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
    perp = sub(up, [u[0] * dot(u, up), u[1] * dot(u, up), u[2] * dot(u, up)]);
  }
  return { v: V.pos, u, perp: unit(perp), ang };
}

/** SVG markup of the molecules in a `box.w × box.h` box. Pure: same (fig, ops, box) → same string. */
export function molSvg(fig: MolFig, ops: FigOps, box: FigBox): string {
  const C = MOL_COLORS;
  const st = molState(fig, ops);
  const cam: Camera = { yaw: st.cam.yaw + box.dyaw, pitch: clamp(st.cam.pitch + box.dpitch, -89, 89) };
  const cells = molCells(fig, box);
  const used = new Set<string>();
  const out: string[] = [];

  fig.mols.forEach((kmol, mi) => {
    const mol = drawnMol(kmol);
    const sh = st.shown[mi]!;
    const pulses = st.pulses.filter((x) => x.ent.m === mi);
    if (sh.mol <= 0 && sh.lp <= 0 && sh.ang <= 0 && sh.cage <= 0 && sh.shape <= 0 && !pulses.length) return;
    const { cx, cy, scale, reach, formulaY, shapeY } = cells[mi]!;
    const P = (p: Vec3): Pt => {
      const q = project(p, cam);
      return [cx + q.x * scale, cy - q.y * scale];
    };
    const depth = (p: Vec3): number => project(p, cam).depth;
    const flash = (t: MolEnt['t']): number => Math.max(0, ...pulses.filter((x) => x.ent.t === t).map((x) => x.v));
    const body: string[] = [];

    // the outline of the electron-pair polyhedron: the far edges go behind the model, the near ones in front.
    // A near edge stops at the rim of the ball that sits on its corner, so it does not cross the element letter
    const ballAt = (q: Vec3): number => {
      if (sh.mol <= 0) return 0;
      const atom = mol.atoms.find((a) => Math.hypot(a.pos[0] - q[0], a.pos[1] - q[1], a.pos[2] - q[2]) < 1e-6);
      return atom ? atom.r * scale + 1.5 : 0;
    };
    const cageLines = (near: boolean, color: string, width: number, dash: string, p: number): string => {
      let s = '';
      mol.cage.edges.forEach(([i, j], k) => {
        const [a, b] = [mol.cage.pts[i], mol.cage.pts[j]];
        if (!a || !b || depth(add(a, b)) > 1e-9 !== near) return;
        const e = easeOut(clamp01(p * 1.6 - (0.6 * k) / mol.cage.edges.length));
        if (e <= 0) return;
        let [pa, pb] = [P(a), P(b)];
        if (near) {
          const len = Math.hypot(pb[0] - pa[0], pb[1] - pa[1]);
          const [ra, rb] = [ballAt(a), ballAt(b)];
          if (len <= ra + rb + 1) return; // seen end-on: the edge is behind the two balls
          const [ux, uy] = [(pb[0] - pa[0]) / len, (pb[1] - pa[1]) / len];
          [pa, pb] = [[pa[0] + ux * ra, pa[1] + uy * ra], [pb[0] - ux * rb, pb[1] - uy * rb]];
        }
        s += `<line x1="${f2(pa[0])}" y1="${f2(pa[1])}" x2="${f2(pa[0] + (pb[0] - pa[0]) * e)}" y2="${f2(pa[1] + (pb[1] - pa[1]) * e)}" stroke="${color}" stroke-width="${f2(width)}" stroke-linecap="round"${dash}/>`;
      });
      return s;
    };
    const DASH = ' stroke-dasharray="4 4"';
    if (sh.cage > 0) body.push(`<g data-ent="cage(${mol.id})">${cageLines(false, C.cage, 1.3, DASH, sh.cage)}</g>`);

    // a flashed molecule glows behind its balls and sticks
    const vm = flash('mol');
    if (vm > 0) {
      let s = '';
      for (const b of mol.bonds) {
        const [a, c] = [mol.atoms[b.a], mol.atoms[b.b]];
        if (a && c) s += `<path d="${polyD([P(a.pos), P(c.pos)])}" fill="none" stroke="${PULSE}" stroke-width="${f2(0.22 * scale + 4 * vm)}" stroke-opacity="${f2(0.45 * vm)}" stroke-linecap="round"/>`;
      }
      for (const a of mol.atoms) {
        const [x, y] = P(a.pos);
        s += `<circle cx="${f2(x)}" cy="${f2(y)}" r="${f2(a.r * scale + 3 + 3 * vm)}" fill="${PULSE}" fill-opacity="${f2(0.5 * vm)}"/>`;
      }
      body.push(s);
    }

    // lone pairs: a translucent lobe with two dots, from the surface of its atom. A lobe that
    // points away starts where it comes out from behind the ball. Lobes are painted in depth order
    // with the balls and sticks (FIX3 §7): one that points away goes under its own atom and under
    // whatever is nearer, one that points at the viewer over its atom but under a ball in front of it
    const items: { z: number; tie: number; html: string }[] = [];
    const vl = flash('lp');
    if (sh.lp > 0 || vl > 0)
      mol.lobes.forEach((lobe, k) => {
        const atom = mol.atoms[lobe.at];
        if (!atom) return;
        const e = easeOut(sh.lp > 0 ? sh.lp : 1);
        const dir = unit(lobe.dir);
        const away = depth(dir) < 0;
        const c0 = P(atom.pos);
        const tip = P(add(atom.pos, dir, atom.r + (LOBE_LEN - atom.r) * e));
        const [tx, ty] = [tip[0] - c0[0], tip[1] - c0[1]];
        const far = Math.hypot(tx, ty);
        const [ax, ay] = far > 1e-6 ? [tx / far, ty / far] : [0, -1];
        const W = LOBE_W * scale * (0.5 + 0.5 * e);
        const rpx = atom.r * scale;
        const base: Pt = away ? [c0[0] + ax * rpx, c0[1] + ay * rpx] : P(add(atom.pos, dir, atom.r));
        let len = (tip[0] - base[0]) * ax + (tip[1] - base[1]) * ay;
        let inner = '';
        if (!away) len = Math.max(len, W * 1.1); // seen end-on, a lobe is a disc
        if (len > 1.5) {
          const at = (t: number, side: number): Pt => [base[0] + ax * len * t - ay * W * side, base[1] + ay * len * t + ax * W * side];
          const end = at(1, 0);
          const d = `M${f2(base[0])} ${f2(base[1])}` + [1, -1].map((sd) => {
            const [c1, c2, to] = sd === 1 ? [at(0.22, 1.3), at(1.2, 1), end] : [at(1.2, -1), at(0.22, -1.3), base];
            return `C${f2(c1[0])} ${f2(c1[1])} ${f2(c2[0])} ${f2(c2[1])} ${f2(to[0])} ${f2(to[1])}`;
          }).join('') + 'Z';
          const dim = away ? 0.7 : 1;
          if (sh.lp > 0) {
            inner += `<path d="${d}" fill="${C.lobe}" fill-opacity="${f2(0.24 * e * dim)}" stroke="${C.lobe}" stroke-opacity="${f2(0.8 * e * dim)}" stroke-width="1.3" stroke-linejoin="round"/>`;
            const dotAt = at(0.62, 0);
            const w2 = Math.min(W * 0.42, len * 0.3);
            for (const sd of [-1, 1]) inner += `<circle cx="${f2(dotAt[0] - ay * w2 * sd)}" cy="${f2(dotAt[1] + ax * w2 * sd)}" r="${f2(0.045 * scale)}" fill="${C.dots}" fill-opacity="${f2(clamp01(sh.lp * 2 - 1) * dim)}"/>`;
          }
          if (vl > 0) inner += `<path d="${d}" fill="${PULSE}" fill-opacity="${f2(0.25 * vl)}" stroke="${PULSE}" stroke-opacity="${f2(vl)}" stroke-width="${f2(1.6 + 1.6 * vl)}" stroke-linejoin="round"/>`;
        }
        const html = sh.lp > 0 ? `<g data-lobe="${mol.id}:${k}" data-z="${Math.round(depth(add(atom.pos, dir, (atom.r + LOBE_LEN) / 2)) * 1000) / 1000 || 0}">${inner}</g>` : inner;
        // in depth it sits at its middle; at a tie it goes over the atoms
        if (html) items.push({ z: depth(add(atom.pos, dir, (atom.r + LOBE_LEN) / 2)), tie: 100 + k, html });
      });


    // balls and sticks, the far ones first. The centre comes first, then the bonds grow out of it,
    // then the atoms at their ends
    if (sh.mol > 0) {
      const n = mol.atoms.length;
      const grown = (k: number): number => (k === 0 ? easeOut(clamp01(sh.mol / 0.3)) : easeOut(clamp01((sh.mol - 0.55 - (0.15 * (k - 1)) / Math.max(1, n - 1)) / 0.3)));
      mol.bonds.forEach((b, k) => {
        const [a, c] = [mol.atoms[b.a], mol.atoms[b.b]];
        const e = easeOut(clamp01((sh.mol - 0.25 - (0.1 * k) / mol.bonds.length) / 0.4));
        if (!a || !c || e <= 0) return;
        // from just inside one ball to just inside the other; each half in the colour of its atom
        const d = unit(sub(c.pos, a.pos));
        const [from, to] = [add(a.pos, d, a.r * 0.85), add(c.pos, d, -c.r * 0.85)];
        const [s0, s1, half] = [P(from), P(add(from, sub(to, from), e)), P(add(from, sub(to, from), Math.min(e, 0.5)))];
        const len = Math.hypot(s1[0] - s0[0], s1[1] - s0[1]);
        const [nx, ny] = len > 0.5 ? [-(s1[1] - s0[1]) / len, (s1[0] - s0[0]) / len] : [0, 1];
        const [w, gap] = b.order === 1 ? [0.13 * scale, 0] : b.order === 2 ? [0.085 * scale, 0.165 * scale] : [0.065 * scale, 0.14 * scale];
        let s = '';
        for (let i = 0; i < b.order; i++) {
          const off = (i - (b.order - 1) / 2) * gap;
          const mv = (q: Pt): Pt => [q[0] + nx * off, q[1] + ny * off];
          s += `<path d="${polyD([mv(s0), mv(s1)])}" fill="none" stroke="${C.bond}" stroke-width="${f2(w + 2)}"/>` +
            `<path d="${polyD([mv(s0), mv(half)])}" fill="none" stroke="${mix(colorOf(a.el), 0, 0.12)}" stroke-width="${f2(w)}"/>` +
            (e > 0.5 ? `<path d="${polyD([mv(half), mv(s1)])}" fill="none" stroke="${mix(colorOf(c.el), 0, 0.12)}" stroke-width="${f2(w)}"/>` : '');
        }
        items.push({ z: depth(add(a.pos, c.pos)) / 2, tie: 0, html: `<g data-bond="${mol.id}:${b.a}-${b.b}" data-order="${b.order}">${s}</g>` });
      });
      mol.atoms.forEach((a, k) => {
        const g = grown(k);
        if (g <= 0) return;
        const [x, y] = P(a.pos);
        const z = depth(a.pos);
        const r = a.r * scale * g;
        const fill = colorOf(a.el);
        used.add(a.el);
        const size = clamp(r * 1.05, 7, 15);
        items.push({
          z, tie: 1 + k,
          html: `<g data-atom="${mol.id}:${k}" data-el="${esc(a.el)}" data-z="${Math.round(z * 1000) / 1000 || 0}" transform="translate(${f2(x)} ${f2(y)})">` +
            `<circle r="${f2(r)}" fill="url(#lt-ball-${esc(a.el)})"/><path d="${rim(`mol-${mol.id}-${k}`, r)}" fill="none" stroke="${mix(fill, 0, 0.55)}" stroke-width="1.4" stroke-linecap="round"/>` +
            (g >= 1 ? `<text text-anchor="middle" dominant-baseline="central" font-family="Helvetica,Arial,sans-serif" font-size="${f2(size)}" font-weight="600" fill="${inkOn(fill)}" fill-opacity="0.85">${esc(a.el)}</text>` : '') + '</g>',
        });
      });
    }
    // a bond lies between its two atoms in depth; at a tie it goes under the atoms
    items.sort((p, q) => p.z - q.z || p.tie - q.tie);
    body.push(...items.map((it) => it.html));
    if (sh.cage > 0) {
      const near = cageLines(true, C.cage, 1.3, DASH, sh.cage);
      if (near) body.push(`<g data-near="cage(${mol.id})">${near}</g>`);
    }
    const vc = flash('cage');
    if (vc > 0) body.push(`<g stroke-opacity="${f2(vc)}">${cageLines(false, PULSE, 1.4 + 1.6 * vc, '', 1)}${cageLines(true, PULSE, 1.4 + 1.6 * vc, '', 1)}</g>`);

    // the bond angle: an arc in the plane of the two bonds, and the value outside it
    const fr = angleFrame(mol);
    const va = flash('ang');
    if (fr && (sh.ang > 0 || va > 0 || sh.meas)) {
      const pt = (t: number, r: number): Vec3 => add(add(fr.v, fr.u, r * Math.cos(t)), fr.perp, r * Math.sin(t));
      const N = 24;
      const arcPts = Array.from({ length: N + 1 }, (_, i) => P(pt((fr.ang * i) / N, ARC_R)));
      const arc = polyD(arcPts);
      // the angle is kernel data: an exact arc (no wobble), drawn from one bond to the other
      if (sh.ang > 0) body.push(`<g data-ent="ang(${mol.id})">${sketchSvg(exactStroke(arcPts, 1.9), easeOut(sh.ang), C.arc)}</g>`);
      if (va > 0)
        body.push(`<path d="${arc}" fill="none" stroke="${PULSE}" stroke-width="${f2(6 + 5 * va)}" stroke-opacity="${f2(0.28 * va)}" stroke-linecap="round"/>` +
          `<path d="${arc}" fill="none" stroke="${PULSE}" stroke-width="${f2(2 + 1.6 * va)}" stroke-opacity="${f2(va)}" stroke-linecap="round"/>`);
      if (sh.meas) {
        const m = typesetMath(sh.meas.tex);
        const size = 13;
        const [hw, hh] = [(m.w * size) / 2, ((m.h + m.d) * size) / 2];
        const [v0, mid] = [P(fr.v), P(pt(fr.ang / 2, ARC_R))];
        const far = Math.hypot(mid[0] - v0[0], mid[1] - v0[1]);
        const turn = far > 2 ? Math.atan2(mid[1] - v0[1], mid[0] - v0[0]) : -Math.PI / 2;
        // outside the arc, on the bisector; when a ball or a stick is in the way there, a little
        // further out or to one side: of these places, the one that covers least and is nearest
        const balls = sh.mol > 0 ? mol.atoms.map((a) => [...P(a.pos), a.r * scale] as const) : [];
        const sticks = sh.mol > 0 ? mol.bonds.flatMap((b) => (mol.atoms[b.a] && mol.atoms[b.b] ? [[P(mol.atoms[b.a]!.pos), P(mol.atoms[b.b]!.pos)] as const] : [])) : [];
        let best = { cost: Infinity, x: mid[0], y: mid[1] };
        for (const side of [0, 28, -28, 56, -56]) {
          const [ux, uy] = [Math.cos(turn + (side * Math.PI) / 180), Math.sin(turn + (side * Math.PI) / 180)];
          for (const out of [0, 7, 14, 23, 34]) {
            const d = Math.max(far, 0.3 * scale) + 5 + Math.abs(ux) * hw + Math.abs(uy) * hh + out;
            const [x, y] = [v0[0] + ux * d, v0[1] + uy * d];
            let cost = out * 0.3 + Math.abs(side) * 0.12;
            for (const [bx, by, br] of balls) cost += Math.max(0, br + 2 - boxDist(bx, by, x, y, hw, hh)) * 3;
            for (const [a, b] of sticks) for (const t of [0.3, 0.5, 0.7]) cost += Math.max(0, 5 - boxDist(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, x, y, hw, hh));
            if (x - hw < 3 || x + hw > box.w - 3 || y - hh < 3 || y + hh > cy + reach + 14) cost += 60;
            if (cost < best.cost) best = { cost, x, y };
          }
        }
        const ly = best.y - (1 - easeOut(sh.meas.p)) * 4;
        body.push(`<g data-meas="ang(${mol.id})" data-x="${f2(best.x)}" data-y="${f2(best.y)}" opacity="${f2(clamp01(sh.meas.p * 1.5))}">${haloMath(m, best.x - hw, ly - hh + m.h * size, size, C.arc)}</g>`);
      }
    }

    // under the model: the formula, then the name of the shape
    if (sh.mol > 0) {
      const m = typesetMath(mol.tex);
      const size = 17;
      body.push(`<g opacity="${f2(clamp01((sh.mol - 0.6) / 0.4))}">${mathMarkup(m, cx - (m.w * size) / 2, formulaY, size, INK, ` data-formula="${mol.id}"`)}</g>`);
    }
    const vs = flash('shape');
    if (sh.shape > 0 || vs > 0) {
      const text = (color: string, opacity: number, extra = ''): string =>
        `<text x="${f2(cx)}" y="${f2(shapeY - (1 - easeOut(sh.shape > 0 ? sh.shape : 1)) * 4)}" text-anchor="middle" font-size="15.5" fill="${color}" opacity="${f2(opacity)}" style="font-family:${esc(BOARD_FONT)};white-space:pre"${extra}>${esc(mol.shape)}</text>`;
      if (sh.shape > 0) body.push(text(C.shape, clamp01(sh.shape * 1.5), ` data-shape="${mol.id}"`));
      if (vs > 0) body.push(text(PULSE, vs));
    }

    out.push(`<g data-mol="${mol.id}" data-cx="${f2(cx)}" data-cy="${f2(cy)}">${body.join('')}</g>`);
  });

  // one shaded fill per element on the board: lit from the upper left
  const defs = [...used].sort().map((el) => {
    const c = colorOf(el);
    return `<radialGradient id="lt-ball-${esc(el)}" cx="0.36" cy="0.32" r="0.78"><stop offset="0" stop-color="${mix(c, 255, 0.72)}"/><stop offset="0.45" stop-color="${c}"/><stop offset="1" stop-color="${mix(c, 0, 0.38)}"/></radialGradient>`;
  }).join('');
  return (defs ? `<defs>${defs}</defs>` : '') + out.join('');
}

export const mol3dRenderer: FigRenderer<'mol3d'> = {
  kind: 'mol3d',
  drag: 'rotate',
  height: () => MOL_H,
  svg: molSvg,
  // whatever of a molecule is flashed, the molecule itself comes first
  basis: (fig, ents) => {
    const out = new Set<string>();
    for (const s of ents) {
      const e = parseMolEnt(fig, s);
      if (e) out.add(`mol(${fig.mols[e.m]!.id})`).add(s);
    }
    return [...out];
  },
};
