// A practice session's thread (WP14-4, docs/V14-ARCH.md §1.2, §4.3, §6.1, §9.2): snapshots of the sequence 请求卡 →
// 前言 → 「出题中 · 第 i/n 题」 → 题卡 × n → 题组卡 → 判分结果 → 追问, live (from the SSE events of the doc's table) and
// stored; the answer of a practice card is nowhere in the DOM before its grade and is there after; the maths of the
// cards is MathJax SVG; the cards' actions (answer, 「问这道题」); a grade arriving in a later turn is folded into the
// card where it was posed.
import type { AgentEvent, AgentPracticeSet, AgentQuiz, ChatMessage, ChatSession } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { turnOf } from '../agent/rounds';
import { StatusMark } from './Sidebar';
import { Thread, type ThreadAgent } from './Thread';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 404 }));
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

const settle = async (): Promise<void> => {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => {
      await vi.dynamicImportSettled();
      await new Promise((r) => setTimeout(r, 0));
    });
  }
};

const session = (over: Partial<ChatSession> = {}): ChatSession => ({ id: 'sp0000000001', title: '等差数列 · 练习', lesson_id: null, created_at: 1, updated_at: 1, status: 'practice', ...over });

// The server's secret part of each card (§6.1): never sent before the grade. The test checks none of it reaches the DOM.
const SECRETS = [
  { answer: 'B', body: '$81$', explanation: '由 a_3+a_7=18 得 a_5=9，所以和为九倍中项。' },
  { answer: '\\frac12', body: '\\frac12', explanation: '两式相减得公差的二倍等于一。' },
  { answer: 'A', body: '对', explanation: '常数列的公差是零，仍是等差数列。' },
];

const Q1: AgentQuiz = {
  kind: 'practice',
  question_id: 'pq1',
  prompt: '已知等差数列 $\\{a_n\\}$ 中 $a_3=5$，$a_7=13$，则 $S_9=$？',
  question_type: 'choice',
  options: [
    { label: 'A', body: '$72$' },
    { label: 'B', body: '$81$' },
    { label: 'C', body: '$90$' },
    { label: 'D', body: '$99$' },
  ],
  difficulty: 'medium',
  grader: 'choice',
  set_id: 'gb0123456789ab',
  index: 1,
  total: 3,
  library_question_id: 301,
};
const Q2: AgentQuiz = {
  kind: 'practice',
  question_id: 'pq2',
  prompt: '等差数列中 $a_1=1$，$a_3=2$，则公差 $d=$ ____。',
  question_type: 'short',
  difficulty: 'easy',
  grader: 'judge',
  verified: true,
  set_id: 'gb0123456789ab',
  index: 2,
  total: 3,
  library_question_id: 302,
};
const Q3: AgentQuiz = {
  kind: 'practice',
  question_id: 'pq3',
  prompt: '判断：常数列一定是等差数列。',
  question_type: 'choice',
  options: [
    { label: 'A', body: '对' },
    { label: 'B', body: '错' },
  ],
  difficulty: 'easy',
  grader: 'choice',
  set_id: 'gb0123456789ab',
  index: 3,
  total: 3,
  library_question_id: 303,
};
const SET: AgentPracticeSet = {
  kind: 'practice_set',
  set_id: 'gb0123456789ab',
  mode: 'custom',
  topic: '等差数列',
  requested: 3,
  completed: 3,
  failed: 0,
  question_ids: ['pq1', 'pq2', 'pq3'],
  paper_id: 'pgen00000001',
  paper_title: '练习 · 等差数列 · 12-17',
};
const graded = (q: AgentQuiz, i: number, learner: string, outcome: 'right' | 'wrong' = 'right'): AgentQuiz => ({
  ...q,
  result: {
    question_id: q.question_id,
    outcome,
    grader: q.grader,
    learner_answer: learner,
    ...(q.question_type === 'choice' ? { correct_label: SECRETS[i]!.answer } : {}),
    correct_body: SECRETS[i]!.body,
    explanation: SECRETS[i]!.explanation,
  },
});

const REQ: ChatMessage = {
  id: 1,
  role: 'user',
  kind: 'practice_req',
  text: '等差数列',
  created_at: 1,
  extra: { practice: { mode: 'custom', topic: '等差数列', count: 3, question_types: ['choice', 'fill_in_blank'], difficulty: 'medium' } },
};
const PREFACE = '我看了你最近两次等差数列都错在求和公式，这组侧重 $S_n$。';

/** The practice turn, in the order of the doc's §4.3 table (3a's acceptance order). */
const EVENTS: AgentEvent[] = [
  { t: 'turn', seq: 0, turn_id: 'tp1', message_id: 1, mode: 'practice' },
  { t: 'stage', seq: 1, stage: 'exploring', state: 'start' },
  { t: 'tool', seq: 2, call_id: 'c1', name: 'library_questions', label: '查题库', show: { q: '等差数列' } },
  { t: 'tool_done', seq: 3, call_id: 'c1', ok: true, summary: '5 道' },
  { t: 'para', seq: 4, round: 1, index: 0, text: PREFACE },
  { t: 'stage', seq: 5, stage: 'exploring', state: 'end' },
  { t: 'stage', seq: 6, stage: 'planning', state: 'start' },
  { t: 'stage', seq: 7, stage: 'planning', state: 'end' },
  { t: 'stage', seq: 8, stage: 'quizzing', state: 'start' },
  { t: 'progress', seq: 9, label: '第 1/3 题', done: 0, total: 3 },
  { t: 'card', seq: 10, message_id: 3, card: Q1 },
  { t: 'progress', seq: 11, label: '第 2/3 题', done: 1, total: 3 },
  { t: 'card', seq: 12, message_id: 4, card: Q2 },
  { t: 'progress', seq: 13, label: '第 3/3 题', done: 2, total: 3 },
  { t: 'card', seq: 14, message_id: 5, card: Q3 },
  { t: 'stage', seq: 15, stage: 'quizzing', state: 'end' },
  { t: 'card', seq: 16, message_id: 6, card: SET },
  { t: 'result', seq: 17, message_id: 2 },
  { t: 'done', seq: 18, reason: 'end' },
];

/** The same set, stored; then card 1 answered (graded in place), then a follow-up about card 2 and its answer. */
const STORED: ChatMessage[] = [
  REQ,
  { id: 2, role: 'tutor', kind: 'reply', text: PREFACE, created_at: 2, extra: { turn_id: 'tp1', tools: [{ call_id: 'c1', name: 'library_questions', label: '查题库', ok: true, summary: '5 道' }] } },
  { id: 3, role: 'tutor', kind: 'practice', text: '', created_at: 3, extra: { card: graded(Q1, 0, 'B') } },
  { id: 4, role: 'tutor', kind: 'practice', text: '', created_at: 4, extra: { card: Q2 } },
  { id: 5, role: 'tutor', kind: 'practice', text: '', created_at: 5, extra: { card: Q3 } },
  { id: 6, role: 'tutor', kind: 'practice_set', text: '', created_at: 6, extra: { card: SET } },
  { id: 7, role: 'user', kind: 'chat', text: '为什么公差不是 1', created_at: 7, extra: { followup: 'pq2' } },
  { id: 8, role: 'tutor', kind: 'reply', text: '这道题先自己做，交了答案我们再细说。', created_at: 8 },
];

/** One line per thread entry: what it is, then the text a reader sees (whitespace folded). */
function outline(): string[] {
  const kids = [...host.querySelector('[data-testid="thread"]')!.children] as HTMLElement[];
  return kids.map((el) => {
    const what = el.dataset.testid ?? `${el.className.split(' ').slice(-1)[0]}:${el.dataset.kind ?? ''}`;
    const attrs = ['kind', 'index', 'outcome', 'live', 'followup', 'completed']
      .map((k) => (el.dataset[k] !== undefined && el.dataset[k] !== '' ? `${k}=${el.dataset[k]}` : ''))
      .filter(Boolean)
      .join(' ');
    const text = (el.textContent ?? '').replace(/\s+/g, ' ').trim();
    return `${what}${attrs ? ` [${attrs}]` : ''} | ${text}`;
  });
}

function render(agent: ThreadAgent, messages: ChatMessage[], s = session()): void {
  act(() => root.render(<Thread session={s} messages={messages} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} agent={agent} />));
}

/** Nothing of any card's secret part is in the page (the stems and options legitimately hold some numbers, so the
 * explanations, which only the grade carries, and the fill-in answer's TeX are what is looked for). */
function noSecrets(except: number[] = []): void {
  const html = host.innerHTML;
  SECRETS.forEach((s, i) => {
    if (except.includes(i)) return;
    expect(html).not.toContain(s.explanation);
  });
  if (!except.includes(1)) expect(html).not.toContain('frac12');
  expect(html).not.toContain('答案：');
}

const typeInto = (input: HTMLInputElement, value: string): void =>
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });

describe('the practice thread', () => {
  it('live: 请求卡 → 前言 (tool row) → 「出题中 · 第 i/n 题」 → 题卡 × n, no answer anywhere; then the set card', async () => {
    // midway: the second card is out, the third being written
    render({ live: turnOf(EVENTS.slice(0, 14)), running: true }, [REQ]);
    await settle();
    expect(outline()).toMatchSnapshot();
    expect(host.querySelector('[data-testid="agent-mode"]')?.textContent?.trim()).toBe('出题中 · 第 3/3 题');
    noSecrets();
    // done
    render({ live: turnOf(EVENTS), running: false }, [REQ]);
    await settle();
    expect(outline()).toMatchSnapshot();
    expect(host.querySelectorAll('[data-testid="quiz-card"][data-kind="practice"]')).toHaveLength(3);
    expect(host.querySelector('[data-testid="practice-set"]')?.textContent).toContain('已存进题库「练习 · 等差数列 · 12-17」');
    expect(host.querySelector('[data-testid="agent-foot"]')).toBeNull(); // no chat footnote under a practice preface
    noSecrets();
  });

  it('the stages say what the pipeline does', async () => {
    const at = (n: number): string | undefined => {
      render({ live: turnOf(EVENTS.slice(0, n)), running: true }, [REQ]);
      return host.querySelector('[data-testid="agent-mode"]')?.textContent?.trim();
    };
    expect(at(2)).toBe('看你的情况…');
    expect(at(7)).toBe('定题型…');
    expect(at(9)).toBe('出题中…');
    expect(at(10)).toBe('出题中 · 第 1/3 题');
  });

  it('stored: 请求卡 → 前言 → 题卡 (one graded) → 题组卡 → 追问 marked with its card', async () => {
    render({ onQuiz: async () => {}, onFollowup: async () => {} }, STORED);
    await settle();
    expect(outline()).toMatchSnapshot();
    // the graded card shows its answer and explanation; the others none of theirs
    const first = host.querySelector<HTMLElement>('[data-question="pq1"]')!;
    expect(first.dataset.outcome).toBe('right');
    expect(first.querySelector('[data-testid="quiz-result"]')?.textContent).toContain(SECRETS[0]!.explanation);
    expect(first.querySelector('[data-mark="right"]')?.textContent).toContain('B');
    noSecrets([0]);
    // 「答案已核对」 on the checked one; the number badge
    expect(host.querySelector('[data-question="pq2"] [data-testid="quiz-badge"]')?.textContent).toBe('答案已核对');
    expect(host.querySelector('[data-question="pq2"] [data-testid="quiz-index"]')?.textContent).toBe('2/3');
    expect(host.querySelector('[data-followup="pq2"]')?.textContent).toBe('问第 2 题为什么公差不是 1');
  });

  it('maths on the cards is MathJax SVG (no KaTeX)', async () => {
    render({}, STORED);
    await settle();
    const card = host.querySelector('[data-question="pq2"]')!;
    expect(card.querySelector('.qc-stem svg')).not.toBeNull();
    expect(host.querySelector('[data-question="pq1"] .qc-opt svg')).not.toBeNull();
    expect(host.querySelector('.katex')).toBeNull();
  });

  it('a grade from a later turn is folded into the card where it was posed (no second card); the answer appears only then', async () => {
    const messages = [...STORED.slice(0, 6), { id: 9, role: 'user' as const, kind: 'chat' as const, text: '', created_at: 9 }];
    const before = [{ t: 'turn', seq: 0, turn_id: 'tp2', message_id: 9, mode: 'practice' }] as AgentEvent[];
    render({ live: turnOf(before), running: true }, messages);
    await settle();
    noSecrets([0]);
    const after: AgentEvent[] = [...before, { t: 'card', seq: 1, message_id: 4, card: graded(Q2, 1, '二分之一') }, { t: 'done', seq: 2, reason: 'end' }];
    render({ live: turnOf(after) }, messages);
    await settle();
    expect(host.querySelectorAll('[data-question="pq2"]')).toHaveLength(1);
    const card = host.querySelector<HTMLElement>('[data-question="pq2"]')!;
    expect(card.dataset.outcome).toBe('right');
    expect(card.querySelector('[data-testid="quiz-result"]')?.textContent).toContain('判分：内核');
    expect(card.querySelector('[data-testid="quiz-result"]')?.textContent).toContain(SECRETS[1]!.explanation);
    // the order of the thread is unchanged: card 2 is still between card 1 and card 3
    const order = [...host.querySelectorAll<HTMLElement>('[data-testid="quiz-card"]')].map((c) => c.dataset.question);
    expect(order).toEqual(['pq1', 'pq2', 'pq3']);
  });

  it('answering a card and 「问这道题」 go to the page; a running turn holds the answer back', async () => {
    const onQuiz = vi.fn(async () => {});
    const onFollowup = vi.fn(async () => {});
    render({ onQuiz, onFollowup }, STORED);
    await settle();
    const q3 = host.querySelector<HTMLElement>('[data-question="pq3"]')!;
    act(() => q3.querySelectorAll<HTMLButtonElement>('[data-testid="quiz-option"]')[0]!.click());
    await act(async () => q3.querySelector<HTMLButtonElement>('[data-testid="quiz-submit"]')!.click());
    expect(onQuiz).toHaveBeenCalledWith(expect.objectContaining({ question_id: 'pq3', kind: 'practice' }), 'A');

    const q2 = host.querySelector<HTMLElement>('[data-question="pq2"]')!;
    act(() => q2.querySelector<HTMLButtonElement>('[data-testid="quiz-followup"]')!.click());
    const box = q2.querySelector<HTMLInputElement>('[data-testid="quiz-followup-box"] input')!;
    typeInto(box, '为什么公差是 1/2');
    await act(async () => q2.querySelector<HTMLButtonElement>('[data-testid="quiz-followup-send"]')!.click());
    expect(onFollowup).toHaveBeenCalledWith(expect.objectContaining({ question_id: 'pq2' }), '为什么公差是 1/2');
    expect(q2.querySelector('[data-testid="quiz-followup-box"]')).toBeNull(); // closed once sent

    // while a turn runs, the cards wait
    render({ onQuiz, onFollowup, running: true }, STORED);
    expect(host.querySelector<HTMLButtonElement>('[data-question="pq2"] [data-testid="quiz-submit"]')?.disabled).toBe(true);
  });

  it('a set that fell short, and a pipeline error', async () => {
    const short: AgentPracticeSet = { ...SET, requested: 3, completed: 2, failed: 1, question_ids: ['pq1', 'pq2'] };
    const events: AgentEvent[] = [...EVENTS.slice(0, 13), { t: 'card', seq: 13, message_id: 6, card: short }, { t: 'done', seq: 14, reason: 'end' }];
    render({ live: turnOf(events) }, [REQ]);
    await settle();
    expect(host.querySelector('[data-testid="practice-set-counts"]')?.textContent).toBe('出成 2 / 3');
    const failed: AgentEvent[] = [EVENTS[0]!, { t: 'error', seq: 1, code: 'topic_required' }, { t: 'done', seq: 2, reason: 'error' }];
    render({ live: turnOf(failed) }, [REQ]);
    expect(host.querySelector('[data-testid="practice-error"]')?.textContent).toContain('先写一个想练的主题');
  });
});

describe('the sidebar', () => {
  it('a practice session says 练习', () => {
    act(() => root.render(<StatusMark session={session()} unread={false} />));
    expect(host.querySelector('[data-mark="practice"]')?.textContent).toBe('练习');
  });
});
