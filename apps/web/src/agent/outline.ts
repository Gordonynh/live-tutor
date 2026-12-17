// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Sources: web/components/space/learning/route-draft.ts (reordering that keeps ids and positional fields coherent, the
// draft checks the API would refuse), web/components/space/learning/next-step-copy.ts (the next-step sentences and
// buttons), web/components/space/learning/format.ts (display name of an unnamed path, relative times, knowledge-type
// labels). Changes: Chinese only; our knowledge types (memory / notion / procedure / design); the outline is
// `GET /api/mastery/topics/{pid}/outline` (modules with cards) and the map edit is `PUT …/map`; the message a next-step
// button sends; which cards changed status between two reads (the 「掌握了」 highlight), the due filter of review mode.
//
// WP13-9 (docs/V13-ARCH.md §1.2, §7.1): the outline beside a guided-learning conversation: modules, their knowledge
// points with a status colour, the mastery ring, the next step the engine (not the model) chose.

// ---------------------------------------------------------------- the API's shapes (agentic/api/mastery.py)

export type PointStatus = 'new' | 'learning' | 'mastered';

export interface OutlineCard {
  id: string;
  name: string;
  type: string;
  module_id: string;
  module_name?: string;
  status: PointStatus;
  mastery_level: number;
  next_review_at?: number | null;
}

export interface OutlineModule {
  id: string;
  name: string;
  order: number;
  objective?: string;
  mastered: number;
  total: number;
  cards: OutlineCard[];
}

/** `next_objective(...).to_dict()`: the engine's next step. */
export interface NextStep {
  action: string;
  module_id?: string;
  module_name?: string;
  knowledge_point_id?: string;
  knowledge_point_name?: string;
  status?: string;
  mastery?: number;
  threshold?: number;
  pending_prompt?: string;
  session_id?: string;
}

export interface Outline {
  path_id: string;
  name: string;
  path_revision: number;
  next: NextStep;
  cards: OutlineCard[];
  modules: OutlineModule[];
}

/** One review of `GET …/reviews` (`due` and `upcoming`). */
export interface ReviewItem {
  id: string;
  knowledge_point_id: string;
  knowledge_point_name: string;
  due_at: number;
  due: boolean;
  forgetting_risk?: number;
  recent_failure?: boolean;
}

export const EMPTY_OUTLINE: Outline = { path_id: '', name: '', path_revision: 0, next: { action: 'complete' }, cards: [], modules: [] };

export const hasOutline = (o: Pick<Outline, 'cards'> | null | undefined): boolean => !!o && o.cards.length > 0;

/** Mastered and total knowledge points. */
export function outlineCounts(o: Pick<Outline, 'cards'>): { mastered: number; total: number } {
  return { mastered: o.cards.filter((c) => c.status === 'mastered').length, total: o.cards.length };
}

/** Knowledge points whose status moved to `mastered` between two reads of the outline (ids). */
export function newlyMastered(before: Pick<Outline, 'cards'> | null, after: Pick<Outline, 'cards'>): string[] {
  if (!before) return [];
  const was = new Map(before.cards.map((c) => [c.id, c.status]));
  return after.cards.filter((c) => c.status === 'mastered' && was.has(c.id) && was.get(c.id) !== 'mastered').map((c) => c.id);
}

/**
 * Review mode: only the modules and knowledge points with a review due now (the review queue's `due` items; a card
 * whose `next_review_at` has passed when the queue was not read). Modules left empty are dropped.
 */
export function dueOutline(o: Outline, due: readonly Pick<ReviewItem, 'knowledge_point_id'>[] | null, now = Date.now() / 1000): Outline {
  const ids = due ? new Set(due.map((d) => d.knowledge_point_id)) : null;
  const isDue = (c: OutlineCard): boolean => (ids ? ids.has(c.id) : typeof c.next_review_at === 'number' && c.next_review_at <= now);
  const modules = o.modules.map((m) => ({ ...m, cards: m.cards.filter(isDue) })).filter((m) => m.cards.length > 0);
  return { ...o, modules, cards: o.cards.filter(isDue) };
}

// ---------------------------------------------------------------- next step (upstream next-step-copy.ts)

export const NEXT_LABELS: Readonly<Record<string, string>> = {
  probe: '先用一道探查题看看你是否已经掌握',
  teach: '先讲解这个知识点，再检查你是否理解',
  practice: '继续练习，直到稳定越过掌握门槛',
  assess: '用自己的话讲清楚这个概念',
  review: '复习这个知识点',
  answer_pending: '老师出的题还在等你作答',
  complete: '整份大纲都掌握了',
};

export const NEXT_CTA_LABELS: Readonly<Record<string, string>> = {
  probe: '开始学习这个知识点',
  teach: '开始学习这个知识点',
  practice: '继续练习',
  assess: '讲给老师听',
  review: '开始本次复习',
  complete: '继续自由提问',
};

/** The next step as the page shows it: a line, the button (none for a question still waiting), what it sends.
 * V13-UX1: `started` = the point's start message was already sent in this conversation; a probe / teach step then has
 * no button (the quick replies under the tutor's message take over, and the start message is never sent twice). */
export function nextStepCopy(
  next: NextStep | null | undefined,
  opts: { started?: boolean } = {},
): { line: string; cta: string | null; message: string } | null {
  if (!next?.action) return null;
  const name = next.knowledge_point_name?.trim() ?? '';
  const line = NEXT_LABELS[next.action] ?? '';
  if (!line) return null;
  if (next.action === 'answer_pending') return { line, cta: null, message: '' };
  if (opts.started && (next.action === 'probe' || next.action === 'teach')) return { line: name ? `${name}：${line}` : line, cta: null, message: '' };
  const cta = NEXT_CTA_LABELS[next.action] ?? null;
  const message =
    next.action === 'complete'
      ? ''
      : next.action === 'review'
        ? `我们来复习「${name}」。`
        : next.action === 'assess'
          ? `我来讲讲我对「${name}」的理解。`
          : next.action === 'practice'
            ? `再练一道「${name}」。`
            : `开始学「${name}」。`;
  return { line: name ? `${name}：${line}` : line, cta: next.action === 'complete' ? null : cta, message };
}

// ---------------------------------------------------------------- the map edit (upstream route-draft.ts)

export interface PointInput {
  id?: string | null;
  name: string;
  type: string;
  module_id?: string;
}

export interface ModuleInput {
  id?: string | null;
  name: string;
  order: number;
  objective?: string;
  knowledge_points: PointInput[];
}

export type DraftIssue =
  | { code: 'no_regions' }
  | { code: 'blank_region'; moduleIndex: number }
  | { code: 'no_waypoints'; moduleIndex: number }
  | { code: 'blank_waypoint'; moduleIndex: number; waypointIndex: number };

export const ISSUE_TEXT: Readonly<Record<DraftIssue['code'], string>> = {
  no_regions: '大纲里还没有模块。',
  blank_region: '有一个模块没有名字。',
  no_waypoints: '有一个模块里没有知识点。',
  blank_waypoint: '有一个知识点没有名字。',
};

function move<T>(items: readonly T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= items.length || to >= items.length) return [...items];
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item!);
  return next;
}

/** Keep positional fields coherent while stable ids travel with rows. */
export function normalizeModules(modules: readonly ModuleInput[]): ModuleInput[] {
  return modules.map((m, order) => ({ ...m, order, knowledge_points: m.knowledge_points.map((p) => ({ ...p, module_id: m.id ?? undefined })) }));
}

export function moveModule(modules: readonly ModuleInput[], from: number, to: number): ModuleInput[] {
  return normalizeModules(move(modules, from, to));
}

export function movePoint(modules: readonly ModuleInput[], moduleIndex: number, from: number, to: number): ModuleInput[] {
  const m = modules[moduleIndex];
  if (!m) return [...modules];
  const next = [...modules];
  next[moduleIndex] = { ...m, knowledge_points: move(m.knowledge_points, from, to) };
  return normalizeModules(next);
}

export function draftIssues(modules: readonly ModuleInput[]): DraftIssue[] {
  if (modules.length === 0) return [{ code: 'no_regions' }];
  const issues: DraftIssue[] = [];
  modules.forEach((m, moduleIndex) => {
    if (!m.name.trim()) issues.push({ code: 'blank_region', moduleIndex });
    if (m.knowledge_points.length === 0) issues.push({ code: 'no_waypoints', moduleIndex });
    m.knowledge_points.forEach((p, waypointIndex) => {
      if (!p.name.trim()) issues.push({ code: 'blank_waypoint', moduleIndex, waypointIndex });
    });
  });
  return issues;
}

/** The outline as the body of `PUT …/map` (ids kept, so progress stays with its knowledge points). */
export function modulesOf(o: Pick<Outline, 'modules'>): ModuleInput[] {
  return normalizeModules(
    [...o.modules]
      .sort((a, b) => a.order - b.order)
      .map((m) => ({ id: m.id, name: m.name, order: m.order, objective: m.objective ?? '', knowledge_points: m.cards.map((c) => ({ id: c.id, name: c.name, type: c.type, module_id: m.id })) })),
  );
}

// ---------------------------------------------------------------- formatting (upstream format.ts)

const TYPE_TEXT: Readonly<Record<string, string>> = { memory: '记忆', notion: '概念', procedure: '方法', design: '综合' };

export const knowledgeTypeLabel = (type: string): string => TYPE_TEXT[type] ?? type;

export const STATUS_TEXT: Readonly<Record<PointStatus, string>> = { new: '没学', learning: '在学', mastered: '已掌握' };

/** A path's name; an unnamed one (or one named by its id) gets 「导学 · <id 尾巴>」 instead of a database-shaped id. */
export function topicDisplayName(topic: { name?: string | null; path_id: string }): string {
  const name = (topic.name ?? '').trim();
  if (name && name !== topic.path_id && !/^(topic|unified)_[0-9a-z_]+$/i.test(name)) return name;
  const tail = topic.path_id.split('_').at(-1)?.slice(-4) || '路径';
  return `导学 · ${tail}`;
}

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** 「3 分钟前」 / 「2 天后」: engine times are epoch seconds and may point either way (an attempt, a due review). */
export function formatRelative(epochSeconds: number, nowMs = Date.now()): string {
  const delta = epochSeconds - nowMs / 1000;
  const abs = Math.abs(delta);
  const [value, unit]: [number, Intl.RelativeTimeFormatUnit] =
    abs < MINUTE ? [Math.round(abs), 'second'] : abs < HOUR ? [Math.round(abs / MINUTE), 'minute'] : abs < DAY ? [Math.round(abs / HOUR), 'hour'] : [Math.round(abs / DAY), 'day'];
  return new Intl.RelativeTimeFormat('zh-CN', { numeric: 'auto' }).format(delta < 0 ? -value : value, unit);
}

/** Mastery as a whole percentage (0..1 in, clamped). */
export const percent = (v: number | null | undefined): number => Math.round(Math.max(0, Math.min(1, Number.isFinite(v) ? (v as number) : 0)) * 100);
