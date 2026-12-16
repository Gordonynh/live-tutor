// Figure renderers by kind (v0.2, docs/V02-ARCH.md §5; v0.3 kinds: docs/V03-ARCH.md §5). The board never looks inside a figure:
// it asks the renderer of `fig.kind` for the block height and for the SVG markup at the current
// op progress. One file per kind under src/figs/, so the kinds can be worked on independently:
//
//   solid3d.ts   v0.1 solids (wraps ../fig3d.ts)
//   plot2d.ts    function graphs: axes, sampled curves, zones, points, guides, tangents
//   chem.ts      reaction equations: mhchem pieces, oxidation states, coefficients, bridges
//   pedigree.ts  pedigree charts: standard symbols, marriage and descent lines, genotype tags (v0.3)
//   mol3d.ts     ball-and-stick molecules: depth-sorted orthographic projection, lobes, angle arcs (v0.3)
//   table.ts     kernel-made tables revealed by `fig.grid` (not a figure kind: its own board block)
//   calc         v0.5 worked values (`fig W calc`): takes no room on the board (height 0, never placed)
//   line1d.ts    v0.5 number lines: axis, ticks with numbers, sets with open / closed ends, points
//   diagram.ts   v0.5 sketches: one normalised coordinate system, labels on kernel-chosen sides, 示意
//   tab.ts       v0.5 tables the script writes (`tab`; not a figure kind: its own board block)
//   plane2d.ts   v0.8 exact plane constructions: points, segments, polygons, circles, curves, angle marks
//                (stub by WP8-0; WP8-D replaces it)
//   pic.ts       v0.8 generated illustrations (`pic gen`): a card at the image's aspect, placeholder until the
//                image is there (not a figure kind: `PicRenderer` below; stub by WP8-0, WP8-G replaces it)
//   draw.ts      helpers shared by the renderers: seeded rough.js strokes, text / math runs, halos
//
// A renderer is a pure function of (fig, ops with progress, box): rendering the same time twice
// gives the same string, and nothing is kept between frames.
import type { AnyFig, Op, OpPic, PlaneAdd, SolidAdd } from '@lt/contracts';
import { clamp01 } from '../util';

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
  /**
   * Entity strings the lesson shows on its main track. A renderer may keep room in the block only
   * for these and let a live answer that draws something else grow the block (`extra`).
   * Undefined: room for everything the figure has.
   */
  used?: ReadonlySet<string>;
  /**
   * v1.1 (V11-ARCH §6.4): the lesson's own figure when `fig` is that figure with a live answer's additions merged in
   * (`mergeFig`). A renderer takes the scale, the placement and anything else it works out from the whole figure from
   * this one, so the entities that were there draw byte for byte as before. Undefined: from `fig`.
   */
  fitFrom?: AnyFig;
}

export interface FigRenderer<K extends FigKind = FigKind> {
  kind: K;
  /** 'rotate': dragging the block turns the figure, double click resets it */
  drag: 'rotate' | null;
  /** logical height of the block in the 560-wide column; `used` as in `FigBox` */
  height(fig: FigOf<K>, used?: ReadonlySet<string>): number;
  /** whether the block is on the board yet (default: after the first `fig.show`) */
  placed?(ops: FigOps): boolean;
  /**
   * Room the block needs right now beyond its height, in logical px above and below (default:
   * none). The board grows the block by it; the renderer draws there at y < 0 or y > box.h.
   */
  extra?(fig: FigOf<K>, ops: FigOps, box: FigBox): { top: number; bottom: number };
  /**
   * What must be on the board for a flash of `ents` to be seen: the entities themselves and what
   * they stand on (the axes under a point, the equation under a bridge). Default: the entities.
   * Used for live answers, which may point at things the lesson has not drawn yet (`flashBasis`).
   */
  basis?(fig: FigOf<K>, ents: readonly string[]): string[];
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

/**
 * `calc` (v0.5, docs/V05-ARCH.md §2.3.1): its values are facts for the script, tables, number lines
 * and polls; the figure itself takes no room and is never drawn. The board skips blocks of height 0.
 */
export const calcRenderer: FigRenderer<'calc'> = {
  kind: 'calc',
  drag: null,
  height: () => 0,
  placed: () => false,
  svg: () => '',
};

/**
 * v0.8 generated pictures (`OpPic.gen`, docs/handoff/V08-0.md §3.3). A picture card is a board block of its own, not a
 * figure, so it has its own one-slot registry: the board asks `picRenderer()` for the height and the markup of a card
 * whose op has `gen` (a crop, `gen` absent, stays with the board's own code). Pure like a `FigRenderer`.
 */
export type PicGenOp = OpPic & { gen: NonNullable<OpPic['gen']> };

export interface PicBox {
  w: number;
  h: number;
  /** absolute URL of the image (the lesson base resolved against `gen.img`); null while pending, failed or off */
  url: string | null;
}

export interface PicRenderer {
  /** logical height of the card in a column `w` wide: room at the image's `gen.w : gen.h` aspect plus the caption
   *  line, the same before and after the image arrives (nothing below moves) */
  height(op: PicGenOp, w: number): number;
  /** inner SVG markup for a `box.w × box.h` viewBox at reveal progress `p` (0..1) */
  svg(op: PicGenOp, p: number, box: PicBox): string;
}

let picRenderer_: PicRenderer | undefined;

export function registerPicRenderer(r: PicRenderer): void {
  picRenderer_ = r;
}

/** The renderer of generated picture cards; undefined until one is registered (figs/index.ts registers it). */
export function picRenderer(): PicRenderer | undefined {
  return picRenderer_;
}

/** Narrows a `pic` op to a generated picture. */
export const isPicGen = (op: OpPic): op is PicGenOp => op.gen != null;

export const figPlaced = <K extends FigKind>(r: FigRenderer<K>, ops: FigOps): boolean => (r.placed ? r.placed(ops) : ops.some(([op]) => op.k === 'fig.show'));

/** Share of a flash's duration in which the things it needs are drawn. */
export const FLASH_DRAW = 0.4;

/**
 * A live answer may flash something the lesson has not drawn yet (the question came early). Its
 * `fig.pulse` then also shows what it points at, for as long as the answer lasts: this returns
 * that `fig.show` with its progress, to go in front of the pulse. Showing is idempotent (a
 * renderer keeps the largest progress of an entity), so nothing changes for what is already
 * there; and being a `fig.show`, it places a figure that is not on the board yet.
 */
export function flashBasis(fig: AnyFig | undefined, op: FigOp, p: number): readonly [FigOp, number] | null {
  if (!fig || op.k !== 'fig.pulse' || p <= 0) return null;
  const r = renderers.get(fig.kind);
  if (!r) return null;
  const ents = r.basis ? r.basis(fig, op.ents) : [...op.ents];
  if (!ents.length) return null;
  return [{ id: `${op.id}+`, at: op.at, t: op.t, dur: op.dur * FLASH_DRAW, k: 'fig.show', fig: op.fig, ents }, clamp01(p / FLASH_DRAW)];
}

/**
 * v1.1 (V11-ARCH §4.4, §6.3): the page's copy of a lesson figure with what a live answer added to it (`live.fig` `add`):
 * the new points and segments (`solid3d`) or the new points and items (`plane2d`) after the lesson's own, in the order
 * sent. A name the figure already has keeps the lesson's value (the server sends only new ones; merging twice changes
 * nothing). The camera, faces, window and everything else are the lesson's. Null when the kinds differ. Pure.
 */
export function mergeFig(base: AnyFig, add: SolidAdd | PlaneAdd): AnyFig | null {
  const keep = <V>(old: Record<string, V>, more: Record<string, V> | undefined): Record<string, V> => {
    const out: Record<string, V> = { ...old };
    for (const [k, v] of Object.entries(more ?? {})) if (!Object.hasOwn(out, k)) out[k] = v;
    return out;
  };
  if (base.kind === 'solid3d' && add.kind === 'solid3d') return { ...base, pts: keep(base.pts, add.pts), segs: keep(base.segs, add.segs) };
  if (base.kind === 'plane2d' && add.kind === 'plane2d') return { ...base, pts: keep(base.pts, add.pts), items: keep(base.items, add.items) };
  return null;
}
