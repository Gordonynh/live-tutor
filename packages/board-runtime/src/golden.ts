// Test helper: reads a golden lesson from fixtures/ (Node only; not exported from the package).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { ChemFig, Fig, Lesson, PlotFig } from '@lt/contracts';

export function golden(id: 'p01' | 'p02' | 'p03' | 'p04'): Lesson {
  return JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../fixtures/golden', `${id}.lesson.json`), 'utf8')) as Lesson;
}

/** The solid figure F of a v0.1 golden lesson. */
export const goldenSolid = (id: 'p01' | 'p02'): Fig => golden(id).figs.F as Fig;
/** The function graph G of p03 and the reaction R of p04. */
export const goldenPlot = (): PlotFig => golden('p03').figs.G as PlotFig;
export const goldenChem = (): ChemFig => golden('p04').figs.R as ChemFig;
