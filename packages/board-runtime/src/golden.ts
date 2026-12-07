// Test helper: reads a golden lesson from fixtures/ (Node only; not exported from the package).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Lesson } from '@lt/contracts';

export function golden(id: 'p01' | 'p02'): Lesson {
  return JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../fixtures/golden', `${id}.lesson.json`), 'utf8')) as Lesson;
}
