// Registers the built-in figure renderers. Imported once by the board.
import { chemRenderer } from './chem';
import { plot2dRenderer } from './plot2d';
import { registerFigRenderer } from './registry';
import { solid3dRenderer } from './solid3d';

registerFigRenderer(solid3dRenderer);
registerFigRenderer(plot2dRenderer);
registerFigRenderer(chemRenderer);

export { chemRenderer, plot2dRenderer, solid3dRenderer };
export { CHEM_COLORS, chemLayout, chemSvg, partMath, type ChemLayout } from './chem';
export { PLOT_COLORS, curvePolylines, cutPolylines, parsePlotEnt, plotFrame, plotSvg, type PlotEnt, type PlotFrame } from './plot2d';
export { FLASH_DRAW, figPlaced, figRenderer, flashBasis, registerFigRenderer, type FigBox, type FigKind, type FigOf, type FigOp, type FigOps, type FigRenderer } from './registry';
export { cellProgress, tableHeight, tableSvg, type GridOp } from './table';
