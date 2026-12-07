import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Lesson } from '@lt/contracts';
import { matchQa, normalizeText, QA_THRESHOLD, readPhrase, triggerScore } from './qaMatch';

const fixtures = resolve(import.meta.dirname, '../../../fixtures');
const load = <T,>(path: string): T => JSON.parse(readFileSync(resolve(fixtures, path), 'utf8')) as T;

// the vectors the Python matcher (services/tutor/tutor/live/brain.py) is held to as well
interface Vectors {
  threshold: number;
  pairs: { q: string; t: string; score: number }[];
  lessons: Record<string, { q: string; qa: string; score: number }[]>;
}
const vectors = load<Vectors>('qa_vectors.json');
const lessons = Object.fromEntries(Object.keys(vectors.lessons).map((pid) => [pid, load<Lesson>(`golden/${pid}.lesson.json`)]));
const lesson = lessons.p01!;

describe('qa matcher', () => {
  it('uses the threshold of the Python matcher', () => {
    expect(QA_THRESHOLD).toBe(vectors.threshold);
  });

  for (const [pid, rows] of Object.entries(vectors.lessons)) {
    it(`sends the ${rows.length} shared questions on ${pid} to the same branch with the same score`, () => {
      const wrong: string[] = [];
      for (const row of rows) {
        const m = matchQa(lessons[pid]!, row.q);
        if (m.qa?.id !== row.qa || m.hit !== (row.qa !== '_fallback') || Math.abs(m.score - row.score) > 1e-6) {
          wrong.push(`${JSON.stringify(row.q)} -> ${m.qa?.id} ${m.score.toFixed(6)}, want ${row.qa} ${row.score}`);
        }
      }
      expect(wrong).toEqual([]);
      expect(rows.length).toBeGreaterThanOrEqual(80);
    });
  }

  it('scores the shared question / trigger pairs like the Python matcher', () => {
    const wrong = vectors.pairs.filter((p) => Math.abs(triggerScore(p.q, p.t) - p.score) > 1e-6);
    expect(wrong.map((p) => `${p.q} / ${p.t}: ${triggerScore(p.q, p.t)} != ${p.score}`)).toEqual([]);
    expect(vectors.pairs.length).toBeGreaterThanOrEqual(20);
  });

  it('normalizes width, case and punctuation', () => {
    expect(normalizeText('为什么 ＢＥ⊥PC？ ')).toBe('为什么bepc');
  });

  it('reads names as point sets and the rest as bigrams between names', () => {
    const r = readPhrase('老师，为什么 ＢＤ⊥平面 pac 啊？');
    expect([...r.names].sort()).toEqual(['ACP', 'BD']);
    expect([...r.grams].sort()).toEqual(['为什', '什么', '垂直', '直平', '平面'].sort());
    expect([...readPhrase('二面角b pc d').names]).toEqual(['BCDP']);
    expect(['第一问', '第(2)问', '第二小题', '（1）'].map((s) => [...readPhrase(s).names][0])).toEqual(['#1', '#2', '#2', '#1']);
    expect(readPhrase('BE 和 DE').grams.size).toBe(0);
    expect(readPhrase('我不太明白啊').grams.size).toBe(0);
  });

  it('does not let a question about one line reach a trigger about another', () => {
    expect(triggerScore('为什么AM垂直于BB1', '为什么AM垂直于BC')).toBeLessThan(QA_THRESHOLD);
    expect(triggerScore('BD等于多少', 'BE等于多少')).toBeLessThan(QA_THRESHOLD);
    expect(triggerScore('第二问没听懂', '第一问没听懂')).toBeLessThan(QA_THRESHOLD);
    expect(triggerScore('DB为什么垂直于面APC', '为什么BD垂直于平面PAC')).toBeGreaterThan(QA_THRESHOLD);
    expect(triggerScore('老师，为什么角BED是平面角？', '平面角')).toBeGreaterThan(0.6);
    expect(triggerScore('今天天气怎么样', '平面角')).toBe(0);
  });

  it('picks the branch for typical questions on p01', () => {
    expect(matchQa(lesson, '为什么角 BED 就是平面角？').qa?.id).toBe('q1');
    expect(matchQa(lesson, 'BD为什么垂直PAC').qa?.id).toBe('q2');
    expect(matchQa(lesson, 'be 怎么算的').qa?.id).toBe('q4');
    expect(matchQa(lesson, '能不能建系做').qa?.id).toBe('q6');
    expect(matchQa(lesson, '第二问没听懂').qa?.id).toBe('q7');
  });

  it('falls back when nothing matches, and copes with a lesson without branches', () => {
    const miss = matchQa(lesson, '今天晚饭吃什么');
    expect([miss.qa?.id, miss.hit]).toEqual(['_fallback', false]);
    expect(matchQa({ qas: [] }, '为什么')).toEqual({ qa: null, score: 0, hit: false });
  });
});
