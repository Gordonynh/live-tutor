// @lt/board-runtime — board display-list player. No React in this package.
export const RUNTIME_VERSION = '0.8.0';

export { AudioClock, ContextTime, FakeClock, PerfClock, type AudioContextLike, type AudioTimeSource, type Clock } from './clock';
// v0.6 (WP6-J): audible-clock correction, sync offset, frame cadence
export { LATENCY_ASSUMED_S, LATENCY_CAP_S, OutputLatency, SYNC_LIMIT_MS, boardTime, clampSyncMs, isPlaceholderLatency, type LatencyEstimate, type LatencyFrom } from './clock';
export { CADENCE_SEED_MS, FrameCadence } from './cadence';
export { STANZA_GAP, UTT_GAP, appendEntry, buildMainTrack, emptyTrack, locate, mapTime, opProgress, pollAhead, pollStepUtts, resumePoint, spokenChars, type Located, type PollStep, type Track, type TrackEntry, type TrackPoll } from './timeline';
export { COLUMN_W, DEFAULT_LAYOUT, MATH_SIZE, GLOSS_ROW, GLOSS_SIZE, PIC, ROLE_SIZE, TERM, VET_MARK_W, VET_ROW, collectItems, estimateMeasurer, fragProgress, layoutColumn, lineMetrics, glossSpot, picBox, spanBoxes, tableItemId, texCutOk, vetSpot, type Block, type BoardItem, type ColumnLayout, type Frag, type LayoutOptions, type Line, type MathBox, type Measurer, type GlossSpot, type PicBox, type SpanBox, type Tagged, type VetMark } from './layout';
export { EMPHASIS_ALT, EMPHASIS_COLORS, VET_COLORS, VET_SIZE, VET_TEXT, VET_WHY_ZH, annotProgress, emphasisColor, inlineAnnots, lineMarkGeom, markBoxPaths, markPathsSvg, vetLabel, vetMarkSvg, type Annot, type LineMarkGeom, type MarkBox } from './marks';
// v0.6 (WP6-H): line breaking, reveal units, spacing, pages, swap room, choice card, layout digest
export { FONT_METRICS, MEASURE_CACHE, OBJ, PAGE_FOOT, POLL, REVEAL_COST, SPACING, breakLines, breakPoints, graphemeEnds, inkUnits, lineBox, pageHeight, prefixWidths, q100, q4, spacingKey, type InkUnit, type LineSpan, type Page, type PollBox, type Refs, type SpacingKey, type SwapLayout, type UnitSpan } from './layout';
export { layoutDigest } from './digest';
export { GLYPH_GAP, glyphRuns, mathMarkup, typesetMath, type GlyphRun, type MathSvg } from './typeset';
export { FIG_COLORS, classifySegs, faceNormal, figExtent, figFit, figState, figSvg, frontFaces, parseEnt, project, pulseLevel, segKey, segVisible, solidEdges, splitPts, viewDir, type Edge, type Ent, type FigFit, type FigOp, type FigState, type FigView } from './fig3d';
export { CHEM_COLORS, PLOT_COLORS, chemLayout, chemSvg, parsePlotEnt, plotFrame, plotSvg, type ChemLayout, type PlotEnt, type PlotFrame } from './figs';
// v0.8: sliders (WP8-E), plane2d (WP8-D), generated pictures (WP8-G)
export { familyFig, plotFamily, slideAt, slideTo } from './figs/plot2d';
export { PLANE_COLORS, parsePlaneEnts, plane2dHeight, plane2dRenderer, plane2dSvg, planeFrame, type PlaneEnt, type PlaneFrame } from './figs/plane2d';
export { PIC_LOAD, PIC_TAG, PicLoader } from './figs/pic';
export { isPicGen, picGenRenderer, picRenderer, registerPicRenderer, type PicGenOp, type PicRenderer } from './figs';
export { MOL_COLORS, PED_COLORS, molCells, molSvg, parseMolEnt, parsePedEnt, pedLayout, pedigreeSvg, type MolCell, type MolEnt, type PedEnt, type PedLayout } from './figs';
export { DIAGRAM_MIN_H, DIAGRAM_PAD, LABEL_GAP, LABEL_SIZE, LINE_H, PAIR_COL, PAIR_GAP, SET_COLORS, TAB_CELL, TAB_PAD, TAB_W, calcRenderer, cellWindows, diagramFrame, diagramHeight, diagramRenderer, diagramSvg, labelBox, line1dRenderer, lineFrame, lineHeight, lineSvg, parseDiagramEnts, parseLineEnt, tabColumnWidths, tabGeom, tabHeight, tabSvg, tickLabels, type DiagramEnt, type LineEnt, type TabGeom, type TabLike } from './figs';
export { FLASH_DRAW, MOL_H, PED_PAD, PED_ROW, cellProgress, chemRenderer, figPlaced, figRenderer, flashBasis, mol3dRenderer, pedigreeHeight, pedigreeRenderer, plot2dRenderer, registerFigRenderer, solid3dRenderer, tableHeight, tableSvg, type FigBox, type FigKind, type FigOf, type FigOps, type FigRenderer, type GridOp } from './figs';
export { MARK_COLORS, fitPage, focusPage, lerpTransform, markPaths, markSvg, quadsBox, textPage, wrapCols, type MarkPath, type PageTransform, type TextPage } from './material';
export { BOARD_FONT, BoardView, FOLLOW, ROLE_COLOR, sizeItems, type BoardPen, type BoardViewOptions, type PicUrl } from './board';
// v0.8 canvas (docs/handoff/CANVAS.md): the board as a movable canvas with a camera
export { MAT_CARD, type BoardCamera, type PicGenUrl } from './board';
export { CAM, CANVAS, Lens, canvasGeom, clampZoom, inView, laneX, overviewGoal, sameView, trackingGoal, unionRect, zoomAround, type FollowTarget, type Frame, type Rect, type View } from './camera';
export { CanvasCamera, type CanvasCameraOptions } from './canvas';
export { PAGE_GAP, PAGE_H_STEP, PAGE_MAX_W, TWO_PAGES_W, pageGeom, pageWindow, type PageGeom, type PageWindow } from './layout';
// v0.6 (WP6-G): handwritten reveal — sweep masks, the pen tip, theme, sketch strokes
export { SWEEP, cjkJitter, letterPeak, sweepArc, sweepD, sweepFront, sweepPlan, sweepPoint, sweepRow, sweepState, textUnits, type Sweep, type SweepPlan, type SweepRow, type SweepState, type SweepUnit } from './sweep';
export { PEN, flightMs, pathArc, pathPoint, penAt, penEase, penPath, penSprite, type PenPath, type PenSeg, type PenTip } from './pen';
export { LIGHT_THEME, THEME_VARS, makeTheme, roleColors, themeVars, type BoardTheme } from './theme';
// v0.8 (WP8-I): dark theme, the learner's choice (lt.pref.theme), WCAG helpers
export { DARK_THEME, MIN_MARK_CONTRAST, MIN_TEXT_CONTRAST, THEMES, THEME_MODES, THEME_PREF, applyPageTheme, blend, contrastRatio, readThemeMode, systemDark, themeNameOf, themeOf, toThemeMode, watchSystemTheme, writeThemeMode, type ThemeMode, type ThemeName } from './theme';
export { BOWING, ROUGH, SKETCH, exactStroke, itemStrokes, pollCardGeom, pollCardHeight, pollCardSvg, POLL_CARD, sketchArc, sketchArrow, sketchEllipse, sketchLine, sketchPolygon, sketchRect, sketchSvg, sketchTip, strokes, strokesLength, type PollCardGeom, type SketchPen, type Stroke } from './figs';
export { MaterialView, type MatOp } from './materialView';
export { AudioEngine, DIP_HOLD_S, DIP_LEVEL, ENVELOPE_MS, FADE_S, GainLine, VOLUME_RAMP_S, envelopeAt, rmsEnvelope, type AudioEngineOptions } from './audio';
export { boardText, canvasMeasurer, contextMeasurer, fontsReady, loadBoardFont, type TextContext } from './measure';
export { ANSWER_TAIL_MS, Player, SPEEDS, withoutVet, type FrameCadencePort, type LoadOptions, type PlayerEvents, type PlayerOptions, type PlayerState, type Position } from './player';
// v0.8 (WP8-B): streamed live answers — frames, the ring, the resampler, re-timing on live.times
export { PEN_FLY_MS, PEN_KINDS, cueTime, retimeOps, type PlaybackPort } from './player';
export { OfflineRing, STREAM_HEADER_BYTES, STREAM_MAX_PAYLOAD, STREAM_RATE, StreamClip, packStreamFrame, ringPort, unpackStreamFrame, type PlayedSource, type RingPort, type StreamClipOptions, type StreamFrame } from './streamClip';
export { RING_NAME, RING_START_S, RingCore, type RingIn, type RingReport } from './ring.worklet';
export { resample4, resampleAll, type Resample4State } from './resample';
export { clamp, clamp01, easeInOut, easeOut, hashSeed, resolveUrl } from './util';
