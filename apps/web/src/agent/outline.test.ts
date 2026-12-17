// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/mastery-route-draft.test.ts. Changes: rewritten for vitest against our map-edit shapes; next-step
// copy, status changes, the review-mode filter and formatting cases added.
//
// WP13-9: outline.ts.
import { describe, expect, it } from 'vitest';
import {
  dueOutline,
  draftIssues,
  formatRelative,
  knowledgeTypeLabel,
  modulesOf,
  moveModule,
  movePoint,
  newlyMastered,
  nextStepCopy,
  outlineCounts,
  percent,
  topicDisplayName,
  type ModuleInput,
  type Outline,
} from './outline';

const draft = (): ModuleInput[] => [
  { id: 'm1', name: 'First', order: 0, knowledge_points: [{ id: 'kp1', name: 'One', type: 'notion', module_id: 'm1' }, { id: 'kp2', name: 'Two', type: 'procedure', module_id: 'm1' }] },
  { id: 'm2', name: 'Second', order: 1, knowledge_points: [{ id: 'kp3', name: 'Three', type: 'memory', module_id: 'm2' }] },
];

const OUTLINE: Outline = {
  path_id: 'topic_1',
  name: '空间角',
  path_revision: 3,
  next: { action: 'probe', knowledge_point_id: 'kp1', knowledge_point_name: '线面角' },
  cards: [
    { id: 'kp1', name: '线面角', type: 'notion', module_id: 'm1', status: 'learning', mastery_level: 0.4, next_review_at: null },
    { id: 'kp2', name: '二面角', type: 'procedure', module_id: 'm2', status: 'new', mastery_level: 0, next_review_at: 100 },
  ],
  modules: [],
};
OUTLINE.modules = [
  { id: 'm2', name: '二面角', order: 1, mastered: 0, total: 1, cards: [OUTLINE.cards[1]!] },
  { id: 'm1', name: '线面角', order: 0, mastered: 0, total: 1, cards: [OUTLINE.cards[0]!] },
];

describe('the map edit (upstream route-draft)', () => {
  it('reordering carries stable ids while normalizing positional fields', () => {
    expect(moveModule(draft(), 1, 0).map((m) => [m.id, m.order])).toEqual([
      ['m2', 0],
      ['m1', 1],
    ]);
    const moved = movePoint(draft(), 0, 1, 0);
    expect(moved[0]!.knowledge_points.map((p) => p.id)).toEqual(['kp2', 'kp1']);
    expect(moved[0]!.knowledge_points.every((p) => p.module_id === 'm1')).toBe(true);
    expect(moveModule(draft(), 0, 5).map((m) => m.id)).toEqual(['m1', 'm2']);
  });

  it('validation catches every draft shape the API would refuse', () => {
    const bad = draft();
    bad[0]!.name = '  ';
    bad[0]!.knowledge_points[0]!.name = '';
    bad[1]!.knowledge_points = [];
    expect(draftIssues(bad).map((i) => i.code)).toEqual(['blank_region', 'blank_waypoint', 'no_waypoints']);
    expect(draftIssues(draft())).toEqual([]);
    expect(draftIssues([])).toEqual([{ code: 'no_regions' }]);
  });

  it('the outline becomes the PUT body in module order, ids kept', () => {
    const body = modulesOf(OUTLINE);
    expect(body.map((m) => [m.id, m.order])).toEqual([
      ['m1', 0],
      ['m2', 1],
    ]);
    expect(body[1]!.knowledge_points).toEqual([{ id: 'kp2', name: '二面角', type: 'procedure', module_id: 'm2' }]);
  });
});

describe('the outline as the page reads it', () => {
  it('counts and status changes (the 「掌握了」 highlight)', () => {
    expect(outlineCounts(OUTLINE)).toEqual({ mastered: 0, total: 2 });
    const after: Outline = { ...OUTLINE, cards: OUTLINE.cards.map((c) => (c.id === 'kp1' ? { ...c, status: 'mastered' } : c)) };
    expect(newlyMastered(OUTLINE, after)).toEqual(['kp1']);
    expect(newlyMastered(after, after)).toEqual([]);
    expect(newlyMastered(null, after)).toEqual([]);
  });

  it('review mode keeps only what is due (the queue, else the cards’ due times)', () => {
    const due = dueOutline(OUTLINE, [{ knowledge_point_id: 'kp1' }]);
    expect(due.cards.map((c) => c.id)).toEqual(['kp1']);
    expect(due.modules.map((m) => m.id)).toEqual(['m1']);
    expect(dueOutline(OUTLINE, null, 200).cards.map((c) => c.id)).toEqual(['kp2']);
    expect(dueOutline(OUTLINE, []).modules).toEqual([]);
  });

  it('the next step: a line, a button and what it sends; a waiting question has no button', () => {
    expect(nextStepCopy(OUTLINE.next)).toEqual({ line: '线面角：先用一道探查题看看你是否已经掌握', cta: '开始学习这个知识点', message: '开始学「线面角」。' });
    expect(nextStepCopy({ action: 'review', knowledge_point_name: '二面角' })?.message).toBe('我们来复习「二面角」。');
    expect(nextStepCopy({ action: 'answer_pending', knowledge_point_name: '线面角' })).toMatchObject({ cta: null, message: '' });
    expect(nextStepCopy({ action: 'complete' })).toMatchObject({ cta: null, message: '' });
    expect(nextStepCopy({ action: 'unknown' })).toBeNull();
    expect(nextStepCopy(null)).toBeNull();
  });

  it('formatting', () => {
    expect(topicDisplayName({ name: '空间角', path_id: 'topic_1' })).toBe('空间角');
    expect(topicDisplayName({ name: 'topic_abcdef12', path_id: 'topic_abcdef12' })).toBe('导学 · ef12');
    expect(topicDisplayName({ name: '', path_id: 'topic_9f00' })).toBe('导学 · 9f00');
    expect(knowledgeTypeLabel('notion')).toBe('概念');
    expect(knowledgeTypeLabel('odd')).toBe('odd');
    expect(formatRelative(1000 + 3 * 86400, 1000_000)).toBe('3天后');
    expect(formatRelative(1000 - 120, 1000_000)).toBe('2分钟前');
    expect(percent(0.456)).toBe(46);
    expect(percent(7)).toBe(100);
    expect(percent(Number.NaN)).toBe(0);
  });
});
