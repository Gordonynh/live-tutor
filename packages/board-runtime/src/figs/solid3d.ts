// solid3d: the v0.1 solid figure (projection, hidden edges, marks) behind the renderer interface.
import { figState, figSvg } from '../fig3d';
import type { FigRenderer } from './registry';

export const SOLID_H = 316;

export const solid3dRenderer: FigRenderer<'solid3d'> = {
  kind: 'solid3d',
  drag: 'rotate',
  height: () => SOLID_H,
  svg: (fig, ops, box) => figSvg(fig, figState(fig, ops), box),
};
