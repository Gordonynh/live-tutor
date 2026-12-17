// The search and filter state of the library home (docs/V09-ARCH.md §7.1, §7.2): what `?find=…&subject=…` carries,
// how it becomes a `QuestionQuery`, and the helpers the result rows use (highlight ranges, money text). Pure.
import type { Cost, Pair, QType, QuestionPrep, QuestionQuery, QuestionSort, Subject } from '@lt/contracts';

/** The state of the search bar and the filter strip. Every field is optional; the empty state is `{ find: '' }`. */
export interface FindState {
  find: string;
  subject?: Subject | null;
  year_from?: number | null;
  year_to?: number | null;
  exam?: string | null;
  qtype?: QType | null;
  topic?: string | null;
  prep?: QuestionPrep | null;
  has_figure?: boolean;
  answer_known?: boolean;
  /** v1.4 (WP14-4): true = only generated questions (「生成」), false = none of them; absent = all */
  generated?: boolean | null;
  sort?: QuestionSort | null;
  /** 「按题」 chosen by hand without any search or filter */
  by?: 'question' | null;
}

export const EMPTY_FIND: FindState = { find: '' };

const KEYS = ['find', 'subject', 'year_from', 'year_to', 'exam', 'qtype', 'topic', 'prep', 'has_figure', 'answer_known', 'gen', 'sort', 'by'] as const;

const SUBJECTS = ['math', 'physics', 'chem', 'bio', 'chinese', 'english', 'history', 'geo', 'politics', 'other'];
const QTYPES = ['choice', 'multi', 'blank', 'answer', 'judge', 'other'];
const PREPS = ['none', 'queued', 'paused', 'running', 'ready', 'failed'];
const SORTS = ['relevance', 'paper', 'recent'];

const year = (v: string | null): number | null => {
  const n = Number(v);
  return v && Number.isInteger(n) && n >= 1900 && n <= 2100 ? n : null;
};
const oneOf = <T extends string>(v: string | null, set: string[]): T | null => (v && set.includes(v) ? (v as T) : null);

/** Reads the search part of a URL; anything that is not a known value is dropped. */
export function readFind(search: string): FindState {
  const p = new URLSearchParams(search);
  const f: FindState = { find: (p.get('find') ?? '').trim() };
  const subject = oneOf<Subject>(p.get('subject'), SUBJECTS);
  if (subject) f.subject = subject;
  const yf = year(p.get('year_from'));
  if (yf) f.year_from = yf;
  const yt = year(p.get('year_to'));
  if (yt) f.year_to = yt;
  const exam = p.get('exam')?.trim();
  if (exam) f.exam = exam;
  const qtype = oneOf<QType>(p.get('qtype'), QTYPES);
  if (qtype) f.qtype = qtype;
  const topic = p.get('topic')?.trim();
  if (topic && /^[\w.:一-鿿-]+$/.test(topic)) f.topic = topic;
  const prep = oneOf<QuestionPrep>(p.get('prep'), PREPS);
  if (prep) f.prep = prep;
  if (p.get('has_figure') === '1') f.has_figure = true;
  if (p.get('answer_known') === '1') f.answer_known = true;
  if (p.get('gen') === '1') f.generated = true;
  else if (p.get('gen') === '0') f.generated = false;
  const sort = oneOf<QuestionSort>(p.get('sort'), SORTS);
  if (sort) f.sort = sort;
  if (p.get('by') === 'q') f.by = 'question';
  return f;
}

/** Writes the state into `p` (the keys it owns are replaced; every other parameter stays). */
export function writeFind(p: URLSearchParams, f: FindState | undefined): void {
  for (const k of KEYS) p.delete(k);
  if (!f) return;
  if (f.find.trim()) p.set('find', f.find.trim());
  if (f.subject) p.set('subject', f.subject);
  if (f.year_from) p.set('year_from', String(f.year_from));
  if (f.year_to) p.set('year_to', String(f.year_to));
  if (f.exam) p.set('exam', f.exam);
  if (f.qtype) p.set('qtype', f.qtype);
  if (f.topic) p.set('topic', f.topic);
  if (f.prep) p.set('prep', f.prep);
  if (f.has_figure) p.set('has_figure', '1');
  if (f.answer_known) p.set('answer_known', '1');
  if (f.generated === true || f.generated === false) p.set('gen', f.generated ? '1' : '0');
  if (f.sort) p.set('sort', f.sort);
  if (f.by === 'question') p.set('by', 'q');
}

/** Some search text or filter is set (the home then shows questions, not papers). */
export function hasQuery(f: FindState | undefined): boolean {
  return !!f && (!!f.find.trim() || !!filterCount(f));
}

/** The filters set, not counting the search text (the number on the narrow screen's 「筛选」 button). */
export function filterCount(f: FindState): number {
  const gen = f.generated === true || f.generated === false ? 'gen' : null;
  return [f.subject, f.year_from, f.year_to, f.exam, f.qtype, f.topic, f.prep, f.has_figure || null, f.answer_known || null, gen].filter(Boolean).length;
}

/** 按题 view: a search, a filter, or the user's own choice. */
export const byQuestion = (f: FindState | undefined): boolean => hasQuery(f) || f?.by === 'question';

/** The `GET /questions` parameters of a state. */
export function toQuery(f: FindState, cursor?: string | null, limit = 50): QuestionQuery {
  const q: QuestionQuery = { limit };
  if (f.find.trim()) q.find = f.find.trim();
  if (f.subject) q.subject = f.subject;
  if (f.year_from) q.year_from = f.year_from;
  if (f.year_to) q.year_to = f.year_to;
  if (f.exam) q.exam = f.exam;
  if (f.qtype) q.qtype = f.qtype;
  if (f.topic) q.topic = f.topic;
  if (f.prep) q.prep = f.prep;
  if (f.has_figure) q.has_figure = true;
  if (f.answer_known) q.answer_known = true;
  if (f.generated === true || f.generated === false) q.generated = f.generated;
  if (f.sort) q.sort = f.sort;
  if (cursor) q.cursor = cursor;
  return q;
}

/** A `QuestionQuery` as a query string. */
export function queryString(q: QuestionQuery): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== null && v !== undefined && v !== '') p.set(k, String(v));
  return p.toString();
}

/** The same search with a different state? (`find` is compared trimmed.) */
export function sameFind(a: FindState | undefined, b: FindState | undefined): boolean {
  const x = new URLSearchParams();
  const y = new URLSearchParams();
  writeFind(x, a);
  writeFind(y, b);
  x.sort();
  y.sort();
  return x.toString() === y.toString();
}

// ---------------------------------------------------------------- the highlight of a result row

export interface Seg {
  text: string;
  mark: boolean;
}

/**
 * `excerpt` cut at the `hl` ranges: `[start, end)` in code points of the original text (docs/handoff/V09-E0.md). Ranges
 * outside the text are clipped, overlapping ones merged, malformed ones dropped.
 */
export function hlSegments(text: string, hl: readonly Pair[] | null | undefined): Seg[] {
  if (!hl?.length) return [{ text, mark: false }];
  const chars = Array.from(text);
  const ranges = hl
    .filter((r) => Array.isArray(r) && Number.isFinite(r[0]) && Number.isFinite(r[1]))
    .map(([s, e]) => [Math.max(0, Math.min(s, chars.length)), Math.max(0, Math.min(e, chars.length))] as [number, number])
    .filter(([s, e]) => e > s)
    .sort((a, b) => a[0] - b[0]);
  const merged: [number, number][] = [];
  for (const r of ranges) {
    const last = merged[merged.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([r[0], r[1]]);
  }
  if (!merged.length) return [{ text, mark: false }];
  const out: Seg[] = [];
  let at = 0;
  for (const [s, e] of merged) {
    if (s > at) out.push({ text: chars.slice(at, s).join(''), mark: false });
    out.push({ text: chars.slice(s, e).join(''), mark: true });
    at = e;
  }
  if (at < chars.length) out.push({ text: chars.slice(at).join(''), mark: false });
  return out;
}

// ---------------------------------------------------------------- money

/** 「¥0.90」 or 「9.0 万 token」: an amount with its unit (yuan, or weighted tokens, which are not yuan). */
export function costText(c: Cost | null | undefined): string {
  if (!c) return '—';
  if (c.unit === 'cny') return `¥${c.amount >= 100 ? c.amount.toFixed(0) : c.amount.toFixed(2)}`;
  const wan = c.amount / 10_000;
  return `${wan >= 100 ? wan.toFixed(0) : wan.toFixed(1)} 万 token`;
}

/** The daily cap as a bare number in the display unit (yuan, or 万 token), for the input box. */
export const capValue = (c: Cost): number => (c.unit === 'cny' ? c.amount : c.amount / 10_000);
/** …and back to what `PATCH /queue` takes (yuan, or weighted tokens). */
export const capAmount = (v: number, unit: Cost['unit']): number => (unit === 'cny' ? v : Math.round(v * 10_000));
export const capUnitText = (unit: Cost['unit']): string => (unit === 'cny' ? '元' : '万 token');
