// The scheme rail's 「已掌握，可跳过」 (v1.0 fix, docs/V10-ARCH.md §5.3): the recap stanzas get a quiet marker when the
// learner has mastered every topic of the lesson's question; clicking still jumps there; no data, no marker.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Lesson } from '@lt/contracts';
import { byTid, click, flush, mockFetch } from '../library/testkit';
import { LEARNER_KEY } from '../learner/api';
import { useLessonMastered } from '../learner/Primer';
import { SchemeRail, recapStanzas } from './SchemeRail';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const golden = (name: string): Lesson => JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../../fixtures/golden/${name}.lesson.json`), 'utf8')) as Lesson;
const LID = 'lr0000000000aa';

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  localStorage.clear();
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

describe('recapStanzas', () => {
  it('reads the recap stanzas off the titles like the tutor does (stanza_kinds in learner/evidence.py)', () => {
    // the same table as services/tutor/tests/learner/test_evidence.py::test_recap_stanzas_of_the_golden_lessons
    const want: Record<string, string[]> = { p01: [], p03: [], p06: [], p08: ['b6'], p09: ['b6'], p10: ['b5'], p11: ['b6'], s08: [] };
    for (const [name, ids] of Object.entries(want)) expect([...recapStanzas(golden(name))], name).toEqual(ids);
    const odd = { ...golden('p08'), stanzas: [{ id: 'b0', title: '读题小结', utts: [] }, { id: 'b1', title: '思路回顾', utts: [] }, { id: 'b2', title: '全题总结', utts: [] }] } as Lesson;
    expect([...recapStanzas(odd)]).toEqual(['b2']); // b0 is the reading; an idea word comes first
  });
});

describe('SchemeRail marker', () => {
  it('marks only the recap stanza when mastered, and the stanza still plays', () => {
    const lesson = golden('p11');
    const jumps: string[] = [];
    act(() => root.render(<SchemeRail lesson={lesson} current={lesson.stanzas[1]!.id} ended={false} onJump={(b) => jumps.push(b)} mastered />));
    const marks = host.querySelectorAll('[data-testid="scheme-mastered"]');
    expect(marks).toHaveLength(1);
    expect(marks[0]!.textContent).toBe('已掌握，可跳过');
    const li = marks[0]!.closest('li')!;
    expect(li.getAttribute('data-stanza')).toBe('b6');
    expect(li.querySelector('button')!.title).toContain('这一段可以跳过');
    click(li.querySelector('button')!);
    expect(jumps).toEqual(['b6']);
    expect(byTid(host, 'scheme-progress').textContent).toBe(`第 2 / 共 ${lesson.stanzas.length} 段`); // nothing else changes
  });
  it('no marker when not mastered', () => {
    act(() => root.render(<SchemeRail lesson={golden('p11')} current={null} ended={false} onJump={() => {}} />));
    expect(host.querySelectorAll('[data-testid="scheme-mastered"]')).toHaveLength(0);
  });
});

function Rail({ id }: { id: string }) {
  const mastered = useLessonMastered(id);
  return <SchemeRail lesson={golden('p11')} current={null} ended={false} onJump={() => {}} mastered={mastered} />;
}

describe('useLessonMastered', () => {
  it('asks the learner service once per lesson and marks when every topic is mastered', async () => {
    localStorage.setItem(LEARNER_KEY, LID);
    const calls = mockFetch([['GET', /\/lesson-mastery\?lesson_id=l0123456789/, () => ({ json: { question_id: 7, topics: ['math.a', 'math.b'], mastered: ['math.a', 'math.b'], all_mastered: true } })]]);
    act(() => root.render(<Rail id="l0123456789" />));
    await flush();
    expect(calls.map((c) => c.url)).toEqual([`/api/learners/${LID}/lesson-mastery?lesson_id=l0123456789`]);
    expect(host.querySelectorAll('[data-testid="scheme-mastered"]')).toHaveLength(1);
  });
  it('no marker: some topic not mastered, no data, an error, no learner, a golden sample', async () => {
    localStorage.setItem(LEARNER_KEY, LID);
    const calls = mockFetch([
      ['GET', /lesson_id=lpart/, () => ({ json: { question_id: 7, topics: ['math.a', 'math.b'], mastered: ['math.a'], all_mastered: false } })],
      ['GET', /lesson_id=lnone/, () => ({ json: { question_id: null, topics: [], mastered: [], all_mastered: false } })],
      ['GET', /lesson_id=lfail/, () => ({ status: 500 })],
    ]);
    for (const id of ['lpart', 'lnone', 'lfail', 'golden-p11']) {
      act(() => root.render(<Rail id={id} />));
      await flush();
      expect(host.querySelectorAll('[data-testid="scheme-mastered"]'), id).toHaveLength(0);
    }
    expect(calls).toHaveLength(3);
    localStorage.removeItem(LEARNER_KEY);
    act(() => root.render(<Rail id="lother" />));
    await flush();
    expect(calls).toHaveLength(3);
    expect(host.querySelectorAll('[data-testid="scheme-mastered"]')).toHaveLength(0);
  });
});
