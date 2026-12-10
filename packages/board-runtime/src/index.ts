// @lt/board-runtime — board display-list player. No React in this package.
export const RUNTIME_VERSION = '0.3.0';

export { AudioClock, ContextTime, FakeClock, PerfClock, type AudioContextLike, type AudioTimeSource, type Clock } from './clock';
export { STANZA_GAP, UTT_GAP, appendEntry, buildMainTrack, emptyTrack, locate, opProgress, resumePoint, spokenChars, type Located, type Track, type TrackEntry } from './timeline';
export { COLUMN_W, DEFAULT_LAYOUT, MATH_SIZE, ROLE_SIZE, collectItems, estimateMeasurer, fragProgress, layoutColumn, tableItemId, type Block, type BoardItem, type ColumnLayout, type Frag, type LayoutOptions, type Line, type MathBox, type Measurer } from './layout';
export { mathMarkup, typesetMath, type MathSvg } from './typeset';
export { FIG_COLORS, classifySegs, faceNormal, figExtent, figFit, figState, figSvg, frontFaces, parseEnt, project, pulseLevel, segKey, segVisible, solidEdges, splitPts, viewDir, type Edge, type Ent, type FigFit, type FigOp, type FigState, type FigView } from './fig3d';
export { CHEM_COLORS, PLOT_COLORS, chemLayout, chemSvg, parsePlotEnt, plotFrame, plotSvg, type ChemLayout, type PlotEnt, type PlotFrame } from './figs';
export { MOL_COLORS, PED_COLORS, molCells, molSvg, parseMolEnt, parsePedEnt, pedLayout, pedigreeSvg, type MolCell, type MolEnt, type PedEnt, type PedLayout } from './figs';
export { FLASH_DRAW, MOL_H, PED_PAD, PED_ROW, cellProgress, chemRenderer, figPlaced, figRenderer, flashBasis, mol3dRenderer, pedigreeHeight, pedigreeRenderer, plot2dRenderer, registerFigRenderer, solid3dRenderer, tableHeight, tableSvg, type FigBox, type FigKind, type FigOf, type FigOps, type FigRenderer, type GridOp } from './figs';
export { MARK_COLORS, fitPage, focusPage, lerpTransform, markPaths, markSvg, textPage, type MarkPath, type PageTransform } from './material';
export { BOARD_FONT, BoardView, ROLE_COLOR } from './board';
export { MaterialView, type MatOp } from './materialView';
export { AudioEngine } from './audio';
export { boardText, canvasMeasurer, loadBoardFont } from './measure';
export { ANSWER_TAIL_MS, Player, type LoadOptions, type PlayerEvents, type PlayerOptions, type PlayerState, type Position } from './player';
export { clamp, clamp01, easeInOut, easeOut, hashSeed, resolveUrl } from './util';
