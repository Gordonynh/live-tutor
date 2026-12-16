// solid3d: the v0.1 solid figure (projection, hidden edges, marks) behind the renderer interface.
import { figState, figSvg, parseEnt } from '../fig3d';
import type { FigRenderer } from './registry';

export const SOLID_H = 316;

export const solid3dRenderer: FigRenderer<'solid3d'> = {
  kind: 'solid3d',
  drag: 'rotate',
  height: () => SOLID_H,
  // v1.1: a lesson figure with a live answer's additions keeps the lesson figure's scale and placement (`fitFrom`)
  svg: (fig, ops, { fitFrom, ...box }) => figSvg(fig, figState(fig, ops), fitFrom?.kind === 'solid3d' ? { ...box, fitFrom } : box),
  // the solid itself, the points and segments named, and the points and arms of what a face or
  // an angle is made of (a flashed face is not tinted, a flashed angle gets no arc: those would stay)
  basis: (fig, ents) => {
    const out = new Set<string>(['body']);
    const pt = (p: string): void => void (fig.pts[p] && out.add(p));
    for (const s of ents) {
      const e = parseEnt(s);
      if (e?.t === 'pt') pt(e.p);
      else if (e?.t === 'seg' && fig.pts[e.a] && fig.pts[e.b]) [e.a, e.b, s].forEach((x) => out.add(x));
      else if (e?.t === 'face') e.pts.forEach(pt);
      else if (e?.t === 'net') e.faces.flat().forEach(pt);
      else if (e?.t === 'ang' && e.pts.length === 3 && e.pts.every((p) => fig.pts[p])) {
        e.pts.forEach(pt);
        out.add(e.pts[1]! + e.pts[0]!).add(e.pts[1]! + e.pts[2]!);
      }
    }
    return [...out];
  },
};
