// Figure renderers by kind (v0.2, docs/V02-ARCH.md §5). The board never looks inside a figure:
// it asks the renderer of `fig.kind` for the block height and for the SVG markup at the current
// op progress. One file per kind under src/figs/, so the kinds can be worked on independently:
//
//   solid3d.ts   v0.1 solids (wraps ../fig3d.ts)
//   plot2d.ts    function graphs: axes, sampled curves, zones, points, guides, tangents
//   chem.ts      reaction equations: mhchem pieces, oxidation states, coefficients, bridges
//   table.ts     kernel-made tables revealed by `fig.grid` (not a figure kind: its own board block)
//   draw.ts      helpers shared by the three: seeded rough.js strokes, text / math runs, halos
//
// A renderer is a pure function of (fig, ops with progress, box): rendering the same time twice
// gives the same string, and nothing is kept between frames.
import type { AnyFig, Op } from '@lt/contracts';

export type FigOp = Extract<Op, { fig: string }>;
export type FigKind = AnyFig['kind'];
export type FigOf<K extends FigKind> = Extract<AnyFig, { kind: K }>;
/** ops of one figure with progress > 0, in timeline order (main track first, then the live answer) */
export type FigOps = readonly (readonly [FigOp, number])[];

export interface FigBox {
  w: number;
  h: number;
  /** user drag offset in degrees; only renderers with `drag: 'rotate'` receive non-zero values */
  dyaw: number;
  dpitch: number;
}

export interface FigRenderer<K extends FigKind = FigKind> {
  kind: K;
  /** 'rotate': dragging the block turns the figure, double click resets it */
  drag: 'rotate' | null;
  /** logical height of the block in the 560-wide column */
  height(fig: FigOf<K>): number;
  /** whether the block is on the board yet (default: after the first `fig.show`) */
  placed?(ops: FigOps): boolean;
  /** inner SVG markup for a `box.w × box.h` viewBox */
  svg(fig: FigOf<K>, ops: FigOps, box: FigBox): string;
}

const renderers = new Map<FigKind, FigRenderer>();

export function registerFigRenderer<K extends FigKind>(r: FigRenderer<K>): void {
  renderers.set(r.kind, r as unknown as FigRenderer);
}

/** The renderer of a figure kind; undefined for a kind this build does not know (the block is skipped). */
export function figRenderer(kind: string): FigRenderer | undefined {
  return renderers.get(kind as FigKind);
}

export const figPlaced = <K extends FigKind>(r: FigRenderer<K>, ops: FigOps): boolean => (r.placed ? r.placed(ops) : ops.some(([op]) => op.k === 'fig.show'));
