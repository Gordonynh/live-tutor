// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/quiz-question-type.ts. Changes: the true/false type is `true_false` (`isTrueFalseQuizQuestion`), coding
// is cut (its aliases read as `written`); `resolveChoiceAnswerKey` / the true/false answer resolver are dropped (the
// answer is never on the page before the grade); Chinese labels, our cards (contracts.agent `AgentQuiz` kind
// practice, `AgentPracticeSet`), the practice request (`PracticeRequest`) and the turn's stage lines are ours.
//
// WP14-4 (docs/V14-ARCH.md §1.2, §4.3, §7.1): what the page needs to show a practice set. A practice card is an
// `AgentQuiz` with `kind = practice`: the stem and options only; its answer and explanation arrive with `result` once
// graded (§6.1). The set closes with an `AgentPracticeSet` card. Pure.
import type {
  AgentCard,
  AgentErrorCode,
  AgentPracticeSet,
  AgentQuiz,
  ChatMessage,
  PracticeDifficulty,
  PracticeQType,
  PracticeRequest,
  ProgressEv,
  QuizResult,
} from '@lt/contracts';

// ---------------------------------------------------------------- question types (upstream quiz-question-type)

export type NormalizedQuizQuestionType = PracticeQType;

export const QUIZ_QUESTION_TYPES: ReadonlyArray<NormalizedQuizQuestionType> = ['choice', 'true_false', 'fill_in_blank', 'short_answer', 'written'];

const QUESTION_TYPE_ALIASES: Record<string, NormalizedQuizQuestionType> = {
  choice: 'choice',
  multiple_choice: 'choice',
  'multiple-choice': 'choice',
  mcq: 'choice',
  true_false: 'true_false',
  'true-false': 'true_false',
  tf: 'true_false',
  judge: 'true_false',
  judgement: 'true_false',
  fill_in_blank: 'fill_in_blank',
  'fill-in-the-blank': 'fill_in_blank',
  fill_in_the_blank: 'fill_in_blank',
  cloze: 'fill_in_blank',
  blank: 'fill_in_blank',
  short_answer: 'short_answer',
  'short-answer': 'short_answer',
  written: 'written',
  open_ended: 'written',
  'open-ended': 'written',
  open_response: 'written',
  'open-response': 'written',
  essay: 'written',
  // coding questions are cut in this port (§1.1): anything coded is an open question
  coding: 'written',
  code: 'written',
  programming: 'written',
};

export function normalizeQuizQuestionType(value: unknown): NormalizedQuizQuestionType {
  const normalized = String(value || '')
    .trim()
    .toLowerCase()
    .replace(/\s+/g, '_');
  return QUESTION_TYPE_ALIASES[normalized] || 'short_answer';
}

export const isChoiceQuizQuestion = (value: unknown): boolean => normalizeQuizQuestionType(value) === 'choice';
export const isTrueFalseQuizQuestion = (value: unknown): boolean => normalizeQuizQuestionType(value) === 'true_false';
export const isFillInBlankQuizQuestion = (value: unknown): boolean => normalizeQuizQuestionType(value) === 'fill_in_blank';
export function isFreeTextQuizQuestion(value: unknown): boolean {
  const t = normalizeQuizQuestionType(value);
  return t === 'short_answer' || t === 'written';
}

/** The Chinese name of a question type (the dialog's checkboxes, the card's heading). */
export const QTYPE_LABEL: Readonly<Record<PracticeQType, string>> = {
  choice: '选择',
  true_false: '判断',
  fill_in_blank: '填空',
  short_answer: '简答',
  written: '解答',
};

export const DIFFICULTY_LABEL: Readonly<Record<PracticeDifficulty, string>> = { easy: '简单', medium: '中等', hard: '较难' };

/** A difficulty as the card shows it: the request's words, 1–3, or Chinese as written. */
export function difficultyText(v: unknown): string {
  const s = String(v ?? '').trim();
  if (!s) return '';
  const k = s.toLowerCase();
  if (k in DIFFICULTY_LABEL) return DIFFICULTY_LABEL[k as PracticeDifficulty];
  return { '1': '简单', '2': '中等', '3': '较难', 易: '简单', 中: '中等', 难: '较难' }[k] ?? s;
}

/** A blank to fill in the stem (`____`, at least three underscores, or a pair of brackets left empty). */
const BLANK = /_{3,}|（\s*）|\(\s*\)/;

/**
 * The upstream type a card stands for, read from what the card carries (the card has no upstream type: §4.3 maps
 * choice and true/false to choice cards, fill-in / short to short cards, written to open cards): a choice card whose
 * two options are 对 / 错 is true/false; a short card with a blank in the stem is fill-in.
 */
export function cardQuestionType(card: Pick<AgentQuiz, 'question_type' | 'options' | 'prompt'>): PracticeQType {
  if (card.question_type === 'choice') {
    const bodies = (card.options ?? []).map((o) => o.body.trim());
    return bodies.length === 2 && bodies[0] === '对' && bodies[1] === '错' ? 'true_false' : 'choice';
  }
  if (card.question_type === 'short') return BLANK.test(card.prompt) ? 'fill_in_blank' : 'short_answer';
  return 'written';
}

// ---------------------------------------------------------------- cards

export const isPracticeCard = (card: AgentCard | null | undefined): card is AgentQuiz => !!card && card.kind === 'practice';
export const isPracticeSet = (card: AgentCard | null | undefined): card is AgentPracticeSet => !!card && card.kind === 'practice_set';
/** Any question card (guided learning `quiz`, chat `check`, `practice`). */
export const isQuestionCard = (card: AgentCard | null | undefined): card is AgentQuiz =>
  !!card && (card.kind === 'quiz' || card.kind === 'check' || card.kind === 'practice');

/** The practice card a thread message holds, or null. */
export function practiceOfMessage(m: Pick<ChatMessage, 'kind' | 'extra'>): AgentQuiz | null {
  const card = m.extra?.card;
  return m.kind === 'practice' && isPracticeCard(card) && card.question_id ? card : null;
}

/** The set card a thread message holds, or null. */
export function practiceSetOfMessage(m: Pick<ChatMessage, 'kind' | 'extra'>): AgentPracticeSet | null {
  const card = m.extra?.card;
  return m.kind === 'practice_set' && isPracticeSet(card) ? card : null;
}

/** Every grade of a practice card, by question id (stored cards first, cards seen live since win). */
export function collectPracticeResults(messages: readonly Pick<ChatMessage, 'kind' | 'extra'>[], live: readonly AgentCard[] = []): Map<string, QuizResult> {
  const out = new Map<string, QuizResult>();
  const take = (card: AgentCard | null | undefined): void => {
    if (isPracticeCard(card) && card.result && card.result.question_id === card.question_id) out.set(card.question_id, card.result);
  };
  for (const m of messages) take(m.extra?.card);
  for (const c of live) take(c);
  return out;
}

/** 「第 2/5 题」, or 「第 2 题」 without a total. */
export function practiceNumber(card: Pick<AgentQuiz, 'index' | 'total'>): string {
  if (!card.index) return '';
  return card.total ? `第 ${card.index}/${card.total} 题` : `第 ${card.index} 题`;
}

/** The heading of a practice card: 「填空 · 中等」 (the number is a corner badge of its own). */
export function practiceTitle(card: AgentQuiz): string {
  return [QTYPE_LABEL[cardQuestionType(card)], difficultyText(card.difficulty)].filter(Boolean).join(' · ');
}

/** The practice cards of a thread by question id → their number (「问第 2 题」 above a follow-up message). */
export function practiceIndex(messages: readonly Pick<ChatMessage, 'kind' | 'extra'>[], live: readonly AgentCard[] = []): Map<string, AgentQuiz> {
  const out = new Map<string, AgentQuiz>();
  for (const m of messages) {
    const c = practiceOfMessage(m);
    if (c && !out.has(c.question_id)) out.set(c.question_id, c);
  }
  for (const c of live) if (isPracticeCard(c) && !out.has(c.question_id)) out.set(c.question_id, c);
  return out;
}

/** The line above a follow-up message: 「问第 2 题」, or 「问一道题」 when the card is not in the thread. */
export function followupLabel(card: Pick<AgentQuiz, 'index'> | null | undefined): string {
  return card?.index ? `问第 ${card.index} 题` : '问一道题';
}

// ---------------------------------------------------------------- the set card

/** The set card's lines (§1.2): 「等差数列 · 5 题」, 「已存进题库「…」」, 「出成 4 / 5」, 「跳过 1 道有图的题」. */
export function practiceSetLines(set: AgentPracticeSet): { title: string; stored: string; counts: string; skipped: string } {
  const topic = set.mode === 'mimic' ? set.topic?.trim() || '仿题' : set.topic?.trim() || '练习';
  const n = set.completed;
  const title = `${topic} · ${n} 题`;
  const stored = set.paper_id ? `已存进题库「${set.paper_title || '练习'}」` : n > 0 ? '没有存进题库' : '';
  const counts = set.completed < set.requested || (set.failed ?? 0) > 0 ? `出成 ${set.completed} / ${set.requested}` : '';
  const skipped = set.skipped ? `跳过 ${set.skipped} 道有图的题` : '';
  return { title, stored, counts, skipped };
}

// ---------------------------------------------------------------- the turn

/** The pipeline's stages (§4.3), as the status line under the thread says them. */
export const PRACTICE_STAGE_TEXT: Readonly<Record<string, string>> = {
  exploring: '看你的情况…',
  planning: '定题型…',
  quizzing: '出题中…',
  generation: '老师在想…',
};

/**
 * The status line of a running practice turn, or null when it has nothing of its own to say: 「出题中 · 第 2/5 题」
 * while the questions come (the `progress` event: its label 「第 i/n 题」, else `done` / `total`), the stage's words
 * otherwise.
 */
export function practiceStatus(stage: string | null, progress: ProgressEv | null): string | null {
  const label = progress?.label?.trim() ?? '';
  if (label) return label.includes('出题') ? label : `出题中 · ${label}`;
  if (progress?.total) {
    // without the server's words: the question being written is the one after those done
    const i = Math.max(1, Math.min(progress.total, (progress.done ?? 0) + 1));
    return `出题中 · 第 ${i}/${progress.total} 题`;
  }
  return stage ? (PRACTICE_STAGE_TEXT[stage] ?? null) : null;
}

/** What the pipeline's error codes (§4.3) mean to the student. */
export const PRACTICE_ERROR_TEXT: Readonly<Partial<Record<AgentErrorCode, string>>> = {
  plan_unusable: '这次没定出一组合适的题，换个说法再试一次。',
  quiz_failed: '这一组题没有出成（答案核对没有通过），换个主题或者再试一次。',
  topic_required: '先写一个想练的主题，比如「等差数列求和」。',
  mimic_empty: '选的题都带图或者读不出来，没法仿着出题。',
};

// ---------------------------------------------------------------- the request

/** The request card's line (§1.2): 「等差数列 · 5 题 · 选择 / 填空 · 中等」, 「仿 3 道题」, 「仿一份卷」. */
export function requestSummary(req: PracticeRequest | null | undefined): string {
  if (!req) return '';
  const types = (req.question_types ?? []).map((t) => QTYPE_LABEL[t]).filter(Boolean);
  const bits: string[] = [];
  if (req.mode === 'mimic') {
    if (req.paper_id) bits.push('仿一份卷');
    else bits.push(`仿 ${req.question_ids?.length ?? 0} 道题`);
  } else {
    bits.push(req.topic?.trim() || '自选主题');
    if (req.count) bits.push(`${req.count} 题`);
  }
  if (types.length) bits.push(types.join(' / '));
  if (req.difficulty) bits.push(DIFFICULTY_LABEL[req.difficulty]);
  return bits.join(' · ');
}

/** The title of a new practice session: 「等差数列 · 练习」. */
export function practiceSessionTitle(req: PracticeRequest, fallback = '练习'): string {
  const topic = req.mode === 'mimic' ? '' : (req.topic ?? '').trim();
  return `${topic ? Array.from(topic).slice(0, 16).join('') : req.mode === 'mimic' ? '仿题' : fallback} · 练习`;
}

export const COUNT_MIN = 1;
export const COUNT_MAX = 10;
export const COUNT_DEFAULT = 5;
/** A paper is mimicked by at most its first 10 questions without figures (§1.3, §5.1). */
export const MIMIC_MAX = 10;

/** What the dialog's form holds. */
export interface PracticeForm {
  source: 'topic' | 'point' | 'mimic';
  topic: string;
  /** source point: the library topic id and its name */
  topicId: string;
  topicName: string;
  /** source mimic: library questions or a paper */
  questionIds: number[];
  paperId: string | null;
  count: number;
  types: PracticeQType[];
  difficulty: PracticeDifficulty | null;
}

export const emptyForm = (over: Partial<PracticeForm> = {}): PracticeForm => ({
  source: 'topic',
  topic: '',
  topicId: '',
  topicName: '',
  questionIds: [],
  paperId: null,
  count: COUNT_DEFAULT,
  types: [],
  difficulty: null,
  ...over,
});

/** The request a filled form sends, or the sentence saying what is missing. */
export function requestOfForm(f: PracticeForm): { request: PracticeRequest } | { error: string } {
  const count = Math.max(COUNT_MIN, Math.min(COUNT_MAX, Math.round(Number(f.count) || COUNT_DEFAULT)));
  const extra: Pick<PracticeRequest, 'question_types' | 'difficulty'> = {};
  if (f.types.length) extra.question_types = QUIZ_QUESTION_TYPES.filter((t) => f.types.includes(t));
  if (f.difficulty) extra.difficulty = f.difficulty;
  if (f.source === 'mimic') {
    if (f.paperId) return { request: { mode: 'mimic', paper_id: f.paperId, count: MIMIC_MAX, ...extra } };
    const ids = [...new Set(f.questionIds.filter((n) => Number.isInteger(n) && n > 0))].slice(0, MIMIC_MAX);
    if (!ids.length) return { error: '先在题库里选要仿的题：卷视图的「仿这份卷出题」或题目详情里的「出几道类似的题」。' };
    return { request: { mode: 'mimic', question_ids: ids, count: ids.length, ...extra } };
  }
  if (f.source === 'point') {
    if (!f.topicId) return { error: '选一个考点。' };
    const topic = (f.topicName || f.topicId).trim().slice(0, 200);
    return { request: { mode: 'custom', topic, topic_ids: [f.topicId], count, ...extra } };
  }
  const topic = f.topic.trim().slice(0, 200);
  if (!topic) return { error: '写一个想练的主题，比如「等差数列求和」。' };
  return { request: { mode: 'custom', topic, count, ...extra } };
}
