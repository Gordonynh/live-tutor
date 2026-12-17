// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/mastery-mode.test.ts. Changes: rewritten for vitest; our stage names next to the engine's, our
// routes, Chinese opening messages; the admission rule (learning needs an outline) added; the start-turn wiring case
// dropped (the page sends `TurnCreate.stage`, covered in learn/LearnApp.test.tsx).
//
// WP13-9: mode.ts.
import { describe, expect, it } from 'vitest';
import { DEFAULT_STAGE, STAGES, STAGE_TEXT, initialStage, learnHref, normalizeStage, openingMessage, stageRefusal } from './mode';

describe('guided-learning modes (upstream mastery-mode)', () => {
  it('an unknown mode is shown as the ordinary learning mode; both namings are read', () => {
    expect(normalizeStage(undefined)).toBe(DEFAULT_STAGE);
    expect(normalizeStage('something_new')).toBe('learn');
    expect(normalizeStage('OUTLINE')).toBe('plan');
    expect(normalizeStage('study')).toBe('learn');
    expect(normalizeStage(' review ')).toBe('review');
    expect(normalizeStage('plan')).toBe('plan');
  });

  it('a plan conversation always knows what it was opened to say', () => {
    expect(openingMessage('plan', { topic: '空间角' })).toBe('帮我把「空间角」排成一份学习大纲。');
    expect(openingMessage('plan').length).toBeGreaterThan(0);
  });

  it('review opens by naming what is due, or generically when nothing is', () => {
    expect(openingMessage('review', { dueTitles: ['线面角', '', '二面角'] })).toBe('我们来复习今天到期的：线面角、二面角。');
    expect(openingMessage('review').length).toBeGreaterThan(0);
  });

  it('learning opens with nothing, because starting is the student’s choice', () => {
    expect(openingMessage('learn', { topic: '空间角' })).toBe('');
  });

  it('a route only sets the mode a NEW conversation starts in; ids are encoded', () => {
    expect(learnHref('p1')).toBe('/learn?path=p1');
    expect(learnHref('p1', { stage: 'learn' })).toBe('/learn?path=p1');
    expect(learnHref('p1', { stage: 'plan', session: 's1' })).toBe('/learn?path=p1&s=s1&mode=plan');
    expect(learnHref('p 1&x', { stage: 'review' })).toBe('/learn?path=p+1%26x&mode=review');
  });

  it('every mode has a label and a hint; learning needs an outline', () => {
    for (const s of STAGES) expect(STAGE_TEXT[s].label && STAGE_TEXT[s].hint).toBeTruthy();
    expect(stageRefusal('learn', false)).toMatch(/大纲/);
    expect(stageRefusal('learn', true)).toBeNull();
    expect(stageRefusal('plan', false)).toBeNull();
    expect(stageRefusal('review', false)).toBeNull();
    expect(initialStage(false)).toBe('plan');
    expect(initialStage(true)).toBe('learn');
  });
});
