import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Lesson } from '@lt/contracts';
import { matchQa, normalizeText, triggerScore } from './qaMatch';

const lesson = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../fixtures/golden/p01.lesson.json'), 'utf8')) as Lesson;

describe('qa matcher', () => {
  it('normalizes width, case and punctuation', () => {
    expect(normalizeText('为什么 ＢＥ⊥PC？ ')).toBe('为什么bepc');
  });

  it('scores substring hits above bigram overlap', () => {
    expect(triggerScore('老师，为什么角BED是平面角？', '平面角')).toBeGreaterThan(0.6);
    expect(triggerScore('平面', '平面角')).toBeCloseTo(2 / 3);
    expect(triggerScore('今天天气怎么样', '平面角')).toBe(0);
  });

  it('picks the branch for typical questions on p01', () => {
    expect(matchQa(lesson, '为什么角 BED 就是平面角？').qa?.id).toBe('q1');
    expect(matchQa(lesson, 'BD为什么垂直PAC').qa?.id).toBe('q2');
    expect(matchQa(lesson, 'be 怎么算的').qa?.id).toBe('q4');
    expect(matchQa(lesson, '能不能建系做').qa?.id).toBe('q6');
  });

  it('falls back when nothing matches, and copes with a lesson without branches', () => {
    const miss = matchQa(lesson, '今天晚饭吃什么');
    expect([miss.qa?.id, miss.hit]).toEqual(['_fallback', false]);
    expect(matchQa({ qas: [] }, '为什么')).toEqual({ qa: null, score: 0, hit: false });
  });
});
