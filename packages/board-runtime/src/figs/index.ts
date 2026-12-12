// Registers the built-in figure renderers. Imported once by the board.
import { chemRenderer } from './chem';
import { diagramRenderer } from './diagram';
import { line1dRenderer } from './line1d';
import { mol3dRenderer } from './mol3d';
import { pedigreeRenderer } from './pedigree';
import { plot2dRenderer } from './plot2d';
import { picGenRenderer } from './pic';
import { plane2dRenderer } from './plane2d';
import { calcRenderer, registerFigRenderer, registerPicRenderer } from './registry';
import { solid3dRenderer } from './solid3d';

registerFigRenderer(solid3dRenderer);
registerFigRenderer(plot2dRenderer);
registerFigRenderer(chemRenderer);
registerFigRenderer(pedigreeRenderer);
registerFigRenderer(mol3dRenderer);
// v0.5 general blocks (docs/V05-ARCH.md §4.3)
registerFigRenderer(calcRenderer);
registerFigRenderer(line1dRenderer);
registerFigRenderer(diagramRenderer);
// v0.8 (docs/handoff/V08-0.md §6): stubs until WP8-D (plane2d.ts) and WP8-G (pic.ts) replace the files
registerFigRenderer(plane2dRenderer);
registerPicRenderer(picGenRenderer);

export { calcRenderer, chemRenderer, diagramRenderer, line1dRenderer, mol3dRenderer, pedigreeRenderer, picGenRenderer, plane2dRenderer, plot2dRenderer, solid3dRenderer };
export { MOL_COLORS, MOL_H, molCells, molSvg, parseMolEnt, type MolCell, type MolEnt } from './mol3d';
export { PED_COLORS, PED_PAD, PED_ROW, PED_UNIT_MAX, PED_UNIT_MIN, parsePedEnt, pedLayout, pedigreeHeight, pedigreeSvg, type PedEnt, type PedLayout } from './pedigree';
export { CHEM_COLORS, chemLayout, chemSvg, partMath, type ChemLayout } from './chem';
export { PLOT_COLORS, curvePolylines, cutPolylines, parsePlotEnt, plotFrame, plotSvg, type PlotEnt, type PlotFrame } from './plot2d';
export { FLASH_DRAW, figPlaced, figRenderer, flashBasis, isPicGen, picRenderer, registerFigRenderer, registerPicRenderer, type FigBox, type FigKind, type FigOf, type FigOp, type FigOps, type FigRenderer, type PicBox, type PicGenOp, type PicRenderer } from './registry';
export { cellProgress, tableHeight, tableSvg, type GridOp } from './table';
export { PAIR_COL, PAIR_GAP, POLL_CARD, TAB_CELL, TAB_MIN_ROW, TAB_PAD, TAB_W, cellWindows, pollCardGeom, pollCardHeight, pollCardSvg, tabColumnWidths, tabGeom, tabHeight, tabSvg, type CellGeom, type PollCardGeom, type TabGeom, type TabLike } from './tab';
export { LINE_H, LINE_X0, LINE_X1, SET_COLORS, SET_STEP, lineFrame, lineHeight, lineSvg, parseLineEnt, tickLabels, type LineEnt, type LineFrame } from './line1d';
export { DIAGRAM_MIN_H, DIAGRAM_PAD, LABEL_GAP, LABEL_SIZE, diagramFrame, diagramHeight, diagramSvg, itemPath, itemStrokes, labelBox, parseDiagramEnts, type DiagramEnt, type DiagramFrame } from './diagram';
// v0.6 (WP6-G): hand-drawn strokes shared by the renderers
export { BOWING, ROUGH, SKETCH, exactStroke, sketchArc, sketchArrow, sketchEllipse, sketchLine, sketchPolygon, sketchRect, sketchSvg, sketchTip, strokes, strokesLength, type SketchPen, type Stroke } from './sketch';
