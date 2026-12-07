// Local stand-in for the tutor service's qa matcher (MVP-ARCH §9.2, docs/handoff/WP6.md §6), so a
// lesson can answer questions with no server: golden fixtures, or the session socket is down.
//
// This is a line-by-line mirror of services/tutor/tutor/live/brain.py; the rules are described
// there. Both are held to fixtures/qa_vectors.json (branch and score of every vector), so change
// them together and re-run `scripts/py python fixtures/tools/build_qa_vectors.py`.
import type { Lesson, Qa } from '@lt/contracts';

export const QA_THRESHOLD = 0.57;

/** NFKC, lower case, letters and digits only. */
export function normalizeText(s: string): string {
  return s.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
}

// ---- reading a phrase (keep in step with brain.py) ----

// applied in order to the NFKC, upper-cased phrase
const FOLDS: readonly (readonly [string, string])[] = [
  ['⊥', '垂直'], ['⟂', '垂直'], ['∥', '平行'], ['//', '平行'], ['∠', '角'], ['△', '三角形'], ['√', '根号'],
  ['°', '度'], ['=', '等于'],
  ['SIN', '正弦'], ['COS', '余弦'], ['TAN', '正切'],
  ['互相垂直', '垂直'], ['相互垂直', '垂直'], ['垂直于', '垂直'], ['平行于', '平行'],
  ['为什么会', '为什么'], ['为啥', '为什么'], ['为何', '为什么'], ['凭什么', '为什么'], ['怎么会', '为什么'],
  ['怎么样', '怎么'], ['怎样', '怎么'], ['如何', '怎么'], ['咋', '怎么'], ['是怎么', '怎么'],
  // longer wordings first: each is replaced in turn
  ['没有听懂', '不懂'], ['没太听懂', '不懂'], ['没听明白', '不懂'], ['听不太懂', '不懂'], ['不太明白', '不懂'],
  ['没太明白', '不懂'], ['没听懂', '不懂'], ['听不懂', '不懂'], ['没看懂', '不懂'], ['看不懂', '不懂'],
  ['不太懂', '不懂'], ['没太懂', '不懂'], ['不明白', '不懂'], ['不理解', '不懂'], ['没明白', '不懂'],
  ['没搞懂', '不懂'], ['搞不懂', '不懂'], ['没弄懂', '不懂'], ['弄不懂', '不懂'], ['没懂', '不懂'],
  ['再说一遍', '再讲一遍'], ['再讲一次', '再讲一遍'], ['再说一次', '再讲一遍'],
  ['等于多少', '多少'], ['是多少', '多少'], ['等于几', '多少'], ['有多长', '多少'], ['多长', '多少'], ['多大', '多少'],
];
const FILLERS: readonly string[] = [
  '不懂', '老师', '请问', '我想问', '想问', '那个', '这个', '一下', '就是', '到底', '究竟',
  '啊', '呢', '吗', '呀', '吧', '嘛', '哦', '嗯', '呃', '的', '了', '我',
];
const CN_PART: Record<string, string> = { 一: '1', 二: '2', 三: '3' };
const PART_RE = /第\(?([一二三123])\)?(?:个)?(?:小)?(?:问题|问|题)|\(([123])\)(?:小)?(?:问题|问|题)?/g;
const NAME_RE = /([A-Z][0-9]*(?:[ \-_]*[A-Z][0-9]*)*)|#([123])/g;
const POINT_RE = /[A-Z][0-9]*/g;
const NOT_TEXT_RE = /[^一-鿿0-9]/g;

export interface Reading {
  /** what the phrase points at: point-name runs as sorted point sets (`BD` = `DB`), parts as `#1` */
  names: Set<string>;
  /** character bigrams of the rest, taken inside each stretch between two names */
  grams: Set<string>;
}

export function readPhrase(phrase: string): Reading {
  let s = phrase.normalize('NFKC').toUpperCase();
  s = s.replace(PART_RE, (_m, a: string | undefined, b: string | undefined) => '#' + (a ? (CN_PART[a] ?? a) : b));
  for (const [from, to] of FOLDS) s = s.split(from).join(to);
  for (const word of FILLERS) s = s.split(word).join('');
  const names = new Set<string>();
  const grams = new Set<string>();
  const stretch = (text: string): void => {
    const seg = text.replace(NOT_TEXT_RE, '');
    for (let i = 0; i + 1 < seg.length; i++) grams.add(seg.slice(i, i + 2));
  };
  let pos = 0;
  for (const m of s.matchAll(NAME_RE)) {
    const at = m.index ?? 0;
    stretch(s.slice(pos, at));
    pos = at + m[0].length;
    if (m[1]) names.add([...new Set(m[1].match(POINT_RE))].sort().join(''));
    else names.add('#' + m[2]);
  }
  stretch(s.slice(pos));
  return { names, grams };
}

function shared<T>(a: Set<T>, b: Set<T>): number {
  let n = 0;
  for (const x of a) if (b.has(x)) n++;
  return n;
}

function readingScore(q: Reading, t: Reading): number {
  const [qSize, tSize] = [q.names.size + q.grams.size, t.names.size + t.grams.size];
  if (!qSize || !tSize) return 0;
  const common = shared(q.grams, t.grams);
  const union = q.grams.size + t.grams.size - common;
  const j = union ? common / union : q.names.size && t.names.size ? 1 : 0;
  const inside = t.grams.size > 0 && common === t.grams.size; // every trigger gram is in the question
  const keyword = 0.6 + (0.4 * tSize) / qSize;
  if (!t.names.size) {
    if (inside) return keyword;
    return q.names.size ? 0.8 * j : j;
  }
  if (!q.names.size) return 0.45 * j;
  const same = shared(q.names, t.names);
  const [extra, missing] = [q.names.size - same, t.names.size - same];
  let s = (0.4 * same) / (same + 3 * extra + missing) + 0.6 * j;
  if (!extra && !missing && inside) s = Math.max(s, keyword);
  if (extra && missing) s *= 0.3;
  return s;
}

/** Score of one trigger phrase against the question, 0..1. */
export function triggerScore(question: string, trigger: string): number {
  return readingScore(readPhrase(question), readPhrase(trigger));
}

export interface QaMatch {
  /** the branch to play: the best match, `_fallback` when nothing matches, null when the lesson has neither */
  qa: Qa | null;
  score: number;
  hit: boolean;
}

export function matchQa(lesson: Pick<Lesson, 'qas'>, text: string): QaMatch {
  const q = readPhrase(text);
  let best: Qa | null = null;
  let score = 0;
  for (const qa of lesson.qas) {
    if (qa.id.startsWith('_') || !qa.utts.length) continue;
    let s = 0;
    for (const trigger of qa.triggers) s = Math.max(s, readingScore(q, readPhrase(trigger)));
    if (s > score) [best, score] = [qa, s];
  }
  if (best && score >= QA_THRESHOLD) return { qa: best, score, hit: true };
  const fallback = lesson.qas.find((x) => x.id === '_fallback' && x.utts.length) ?? null;
  return { qa: fallback, score, hit: false };
}
