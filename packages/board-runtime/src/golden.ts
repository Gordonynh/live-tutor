// Test helper: reads a golden lesson from fixtures/ (Node only; not exported from the package).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { ChemFig, Fig, Lesson, MolFig, PedFig, PlotFig } from '@lt/contracts';

// p08 / p09: the v0.5 general-tier samples (compiled by fixtures/tools/build_golden_v05.py)
export function golden(id: 'p01' | 'p02' | 'p03' | 'p04' | 'p05' | 'p06' | 'p08' | 'p09'): Lesson {
  return JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../fixtures/golden', `${id}.lesson.json`), 'utf8')) as Lesson;
}

/** The solid figure F of a v0.1 golden lesson. */
export const goldenSolid = (id: 'p01' | 'p02'): Fig => golden(id).figs.F as Fig;
/** The function graph G of p03 and the reaction R of p04. */
export const goldenPlot = (): PlotFig => golden('p03').figs.G as PlotFig;
export const goldenChem = (): ChemFig => golden('p04').figs.R as ChemFig;
/** The pedigree chart G of p05 and the molecules M of p06 (v0.3). */
export const goldenPedigree = (): PedFig => golden('p05').figs.G as PedFig;
export const goldenMol = (): MolFig => golden('p06').figs.M as MolFig;
