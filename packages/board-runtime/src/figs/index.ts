// Registers the built-in figure renderers. Imported once by the board.
import { chemRenderer } from './chem';
import { mol3dRenderer } from './mol3d';
import { pedigreeRenderer } from './pedigree';
import { plot2dRenderer } from './plot2d';
import { registerFigRenderer } from './registry';
import { solid3dRenderer } from './solid3d';

registerFigRenderer(solid3dRenderer);
registerFigRenderer(plot2dRenderer);
registerFigRenderer(chemRenderer);
registerFigRenderer(pedigreeRenderer);
registerFigRenderer(mol3dRenderer);

export { chemRenderer, mol3dRenderer, pedigreeRenderer, plot2dRenderer, solid3dRenderer };
export { MOL_COLORS, MOL_H, molCells, molSvg, parseMolEnt, type MolCell, type MolEnt } from './mol3d';
export { PED_COLORS, PED_PAD, PED_ROW, PED_UNIT_MAX, PED_UNIT_MIN, parsePedEnt, pedLayout, pedigreeHeight, pedigreeSvg, type PedEnt, type PedLayout } from './pedigree';
export { CHEM_COLORS, chemLayout, chemSvg, partMath, type ChemLayout } from './chem';
export { PLOT_COLORS, curvePolylines, cutPolylines, parsePlotEnt, plotFrame, plotSvg, type PlotEnt, type PlotFrame } from './plot2d';
export { FLASH_DRAW, figPlaced, figRenderer, flashBasis, registerFigRenderer, type FigBox, type FigKind, type FigOf, type FigOp, type FigOps, type FigRenderer } from './registry';
export { cellProgress, tableHeight, tableSvg, type GridOp } from './table';
