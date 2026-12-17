// The thread with agent messages (WP13-8, docs/V13-ARCH.md §1.2, §9.2): snapshots of the sequence 各轮文字 → 工具行 →
// 提问卡 → 题卡 → 提议卡 → 课卡 → 课堂问答, stored and live; two lesson cards open their own lessons; the cards'
// actions; a running turn holds back what it already stored; the answer of a question card is not on the page before
// its grade.
import type { AgentEvent, AgentQuiz, ChatMessage, ChatSession } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { turnOf } from '../agent/rounds';
import { Thread, type ThreadAgent } from './Thread';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
    const u = String(url);
    if (u === '/api/lessons/lB000000000') return new Response(JSON.stringify({ id: 'lB000000000', status: 'ready', lesson: { title: '等差数列求项' } }));
    return new Response(null, { status: 404 });
  });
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

const session = (over: Partial<ChatSession> = {}): ChatSession => ({ id: 's000000000001', title: '什么是二面角', lesson_id: 'lA000000000', created_at: 1, updated_at: 1, status: 'ready', ...over });

const CHECK: AgentQuiz = {
  kind: 'check',
  question_id: 'cq1',
  prompt: '正方体中，底面与面 $A_1B_1C_1D_1$ 所成的二面角是多少度？',
  question_type: 'choice',
  options: [
    { label: 'A', body: '0°' },
    { label: 'B', body: '90°' },
  ],
  grader: 'choice',
  verified: true,
};
const GRADED: AgentQuiz = { ...CHECK, result: { question_id: 'cq1', outcome: 'right', grader: 'choice', learner_answer: 'A', correct_label: 'A', correct_body: '0°', explanation: '两个面平行。' } };

/** the §1.2 thread, stored: the student's message, the reply (two paragraphs, tool rows, marks), the agent's question
 * (answered), the check card and its grade, the offer (taken), two lesson cards, the lesson's typed Q&A */
const STORED: ChatMessage[] = [
  { id: 1, role: 'user', kind: 'chat', text: '什么是二面角，和线面角有什么区别？', created_at: 1 },
  {
    id: 2,
    role: 'tutor',
    kind: 'reply',
    text: '**二面角**是从一条直线出发的两个半平面组成的图形。\n\n线面角在 $0$ 到 $90$ 度之间。',
    created_at: 2,
    extra: {
      turn_id: 't1',
      tools: [{ call_id: 'c1', name: 'library_questions', label: '查题库 · 二面角', ok: true, summary: '3 道，2 道已备好课' }],
      marks: [
        { para: 1, tex: '1+1=2', state: 'ok' },
        { para: 1, tex: '2+2=5', state: 'bad', why: '左边等于 4' },
      ],
    },
  },
  {
    id: 3,
    role: 'tutor',
    kind: 'asku',
    text: '',
    created_at: 3,
    extra: { card: { kind: 'ask', call_id: 'a1', intro: '先确认一下', questions: [{ id: 'q', prompt: '想弄懂哪一部分？', options: [{ label: '定义' }, { label: '求法' }] }], answers: [{ question_id: 'q', text: '求法' }] } },
  },
  { id: 4, role: 'tutor', kind: 'check', text: '', created_at: 4, extra: { card: CHECK } },
  { id: 5, role: 'user', kind: 'chat', text: 'A', created_at: 5 },
  { id: 6, role: 'tutor', kind: 'check', text: '', created_at: 6, extra: { card: GRADED } },
  {
    id: 7,
    role: 'tutor',
    kind: 'offer',
    text: '',
    created_at: 7,
    extra: { card: { kind: 'offer', source: 'library', question_id: 42, title: '某卷 · 第 9 题', excerpt: '如图，在四棱锥 P-ABCD 中……', prepared: true, reason: '这道题正好练二面角。', state: 'taken', lesson_id: 'lB000000000' } },
  },
  { id: 8, role: 'tutor', kind: 'lesson', text: '', lesson_id: 'lB000000000', created_at: 8, extra: { card: { kind: 'lesson', lesson_id: 'lB000000000', prepared: true } } },
  { id: 9, role: 'tutor', kind: 'lesson', text: '', lesson_id: 'lA000000000', created_at: 9 },
  { id: 10, role: 'user', kind: 'ask', text: '为什么 PC 垂直于平面 BDE', created_at: 10 },
  { id: 11, role: 'tutor', kind: 'answer', text: '因为 PC 垂直于平面内两条相交直线。', created_at: 11 },
];

/** One line per thread entry: what it is, then the text a reader sees (whitespace folded). */
function outline(): string[] {
  const kids = [...host.querySelector('[data-testid="thread"]')!.children] as HTMLElement[];
  return kids.map((el) => {
    const what = el.dataset.testid ?? `${el.className.split(' ').slice(-1)[0]}:${el.dataset.kind ?? ''}`;
    const attrs = ['status', 'lesson', 'state', 'outcome', 'live', 'mode']
      .map((k) => (el.dataset[k] !== undefined ? `${k}=${el.dataset[k]}` : ''))
      .filter(Boolean)
      .join(' ');
    const text = (el.textContent ?? '').replace(/\s+/g, ' ').trim();
    return `${what}${attrs ? ` [${attrs}]` : ''} | ${text}`;
  });
}

function render(agent: ThreadAgent, messages = STORED, s = session()): void {
  act(() => root.render(<Thread session={s} messages={messages} open={false} onOpen={() => {}} onClose={() => {}} liveRef={() => {}} agent={agent} />));
}

describe('the agent thread', () => {
  it('stored: rounds of text → tool rows → the question card → the check card → the offer → lesson cards → the lesson Q&A', async () => {
    render({ openLesson: null, onOpenLesson: () => {}, onAskInLesson: () => {} });
    await settle();
    expect(host.querySelector('.md-pending')).toBeNull(); // the Markdown renderer was loaded on demand
    expect(outline()).toMatchSnapshot();
    // the check card shows once (where it was posed) with its grade; the answer only with the grade
    expect(host.querySelectorAll('[data-testid="quiz-card"]')).toHaveLength(1);
    expect(host.querySelector('[data-testid="quiz-result"]')?.textContent).toContain('答对了');
    // vet marks under their paragraph
    const marks = host.querySelectorAll('[data-para="1"] [data-testid="vet-marks"] li');
    expect([...marks].map((m) => (m as HTMLElement).dataset.state)).toEqual(['ok', 'bad']);
    expect(host.querySelector('[data-testid="vet-marks"] .bad')?.textContent).toContain('左边等于 4');
    expect(host.querySelector('[data-testid="vet-marks"] svg')).not.toBeNull(); // the formula is typeset
  });

  it('two lesson cards open their own lessons; the one open says 收起课堂', async () => {
    const onOpenLesson = vi.fn();
    render({ openLesson: 'lA000000000', onOpenLesson });
    await settle();
    const cards = [...host.querySelectorAll<HTMLElement>('[data-testid="lesson-card"]')];
    expect(cards.map((c) => [c.dataset.lesson, c.dataset.status])).toEqual([
      ['lB000000000', 'ready'],
      ['lA000000000', 'ready'],
    ]);
    expect(cards[0]!.textContent).toContain('等差数列求项'); // an earlier lesson reads its own title
    expect(cards[1]!.querySelector('[data-testid="close-lesson"]')).not.toBeNull();
    act(() => cards[0]!.querySelector<HTMLButtonElement>('[data-testid="start-lesson"]')!.click());
    expect(onOpenLesson).toHaveBeenCalledWith('lB000000000');
    expect(globalThis.fetch).toHaveBeenCalledWith('/api/lessons/lB000000000');
    expect(globalThis.fetch).not.toHaveBeenCalledWith('/api/lessons/lA000000000');
  });

  it('live: the turn is drawn from its events after the stored messages it started from', async () => {
    const events: AgentEvent[] = [
      { t: 'turn', seq: 0, turn_id: 't2', message_id: 12, mode: 'chat' },
      { t: 'para', seq: 1, round: 0, index: 0, text: '我先查一下题库。' },
      { t: 'tool', seq: 2, call_id: 'c2', name: 'library_questions', label: '查题库', show: { q: '二面角' } },
      { t: 'tool_done', seq: 3, call_id: 'c2', ok: true, summary: '3 道' },
      { t: 'card', seq: 4, message_id: 14, card: { kind: 'ask', call_id: 'a2', questions: [{ id: 'x', prompt: '要难一点的吗？', options: [{ label: '要' }, { label: '不要' }] }] } },
      { t: 'wait', seq: 5, call_id: 'a2' },
    ];
    const messages: ChatMessage[] = [
      ...STORED,
      { id: 12, role: 'user', kind: 'chat', text: '出一道题练练', created_at: 12 },
      { id: 13, role: 'tutor', kind: 'reply', text: '这是上一回合存下的，不该出现两次。', created_at: 13 },
    ];
    const onAsk = vi.fn(async () => {});
    render({ live: turnOf(events), running: true, onAsk, openLesson: null, onOpenLesson: () => {} }, messages);
    await settle();
    expect(outline().slice(-4)).toMatchSnapshot();
    expect(host.textContent).not.toContain('不该出现两次');
    // the waiting ask card answers into the turn
    const opt = host.querySelectorAll<HTMLButtonElement>('[data-testid="ask-card"][data-state="open"] [data-testid="ask-option"]')[0]!;
    act(() => opt.click());
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="ask-submit"]')!.click());
    expect(onAsk).toHaveBeenCalledWith(expect.objectContaining({ call_id: 'a2' }), { call_id: 'a2', answers: [{ question_id: 'x', text: '要' }] });
  });

  it('live, finishing: round text → tools → the next round → a check card → an offer, then the footnote', async () => {
    const events: AgentEvent[] = [
      { t: 'turn', seq: 0, turn_id: 't3', message_id: 1, mode: 'chat' },
      { t: 'para', seq: 1, round: 0, index: 0, text: '先看定义。' },
      { t: 'tool', seq: 2, call_id: 'c3', name: 'check_question', label: '' },
      { t: 'tool_done', seq: 3, call_id: 'c3', ok: true, summary: '' },
      { t: 'card', seq: 4, message_id: 20, card: { ...CHECK, question_id: 'cq9' } },
      { t: 'para', seq: 5, round: 1, index: 1, text: '想听完整的讲解，可以上一节课。' },
      { t: 'card', seq: 6, message_id: 21, card: { kind: 'offer', source: 'user_message', message_id: 1, title: '你发的题', excerpt: '已知等差数列 a_1=2', prepared: false } },
      { t: 'done', seq: 7, reason: 'end' },
    ];
    render({ live: turnOf(events), pending: null, openLesson: null, onOpenLesson: () => {} }, STORED.slice(0, 1), session({ lesson_id: null, status: 'chat' }));
    await settle();
    expect(outline()).toMatchSnapshot();
  });

  it('a check card before its grade: options, no answer on the page; answering calls onQuiz', async () => {
    const onQuiz = vi.fn(async () => {});
    render({ onQuiz, openLesson: null, onOpenLesson: () => {} }, [STORED[3]!], session({ lesson_id: null, status: 'chat' }));
    await settle();
    const card = host.querySelector<HTMLElement>('[data-testid="quiz-card"]')!;
    expect(card.querySelector('[data-testid="quiz-badge"]')?.textContent).toBe('答案已核对');
    expect(card.querySelector('[data-testid="quiz-result"]')).toBeNull();
    expect(card.querySelector('[data-mark]')).toBeNull();
    const submit = card.querySelector<HTMLButtonElement>('[data-testid="quiz-submit"]')!;
    expect(submit.disabled).toBe(true);
    act(() => card.querySelectorAll<HTMLButtonElement>('[data-testid="quiz-option"]')[1]!.click());
    await act(async () => submit.click());
    expect(onQuiz).toHaveBeenCalledWith(CHECK, 'B');
    expect(card.querySelector<HTMLButtonElement>('[data-testid="quiz-submit"]')!.textContent).toBe('判分中…');
  });

  it('an open offer starts its lesson or is put away; a hand-off is a link, never followed by itself', async () => {
    const onOffer = vi.fn(async () => {});
    const onDismissOffer = vi.fn();
    const onHandoff = vi.fn();
    const offer: ChatMessage = { ...STORED[6]!, extra: { card: { kind: 'offer', source: 'library', question_id: 42, title: '某卷 · 第 9 题', prepared: true } } };
    const handoff: ChatMessage = { id: 30, role: 'tutor', kind: 'handoff', text: '', created_at: 30, extra: { card: { kind: 'handoff', handoff: 'new', path_id: 'p1', path_name: '空间角' } } };
    render({ onOffer, onDismissOffer, onHandoff, openLesson: null, onOpenLesson: () => {} }, [offer, handoff], session({ lesson_id: null, status: 'chat' }));
    await settle();
    const card = host.querySelector<HTMLElement>('[data-testid="offer-card"]')!;
    expect(card.textContent).toContain('已备好，不花钱');
    await act(async () => card.querySelector<HTMLButtonElement>('[data-testid="offer-start"]')!.click());
    expect(onOffer).toHaveBeenCalledWith(7, expect.objectContaining({ kind: 'offer' }));
    act(() => card.querySelector<HTMLButtonElement>('[data-testid="offer-dismiss"]')!.click());
    expect(onDismissOffer).toHaveBeenCalledWith(7);
    render({ dismissed: new Set([7]), onHandoff, openLesson: null, onOpenLesson: () => {} }, [offer, handoff], session({ lesson_id: null, status: 'chat' }));
    expect(host.querySelector('[data-testid="offer-card"]')).toBeNull();
    const link = host.querySelector<HTMLAnchorElement>('[data-testid="handoff-open"]')!;
    expect(link.getAttribute('href')).toBe('/learn?path=p1');
    act(() => link.click());
    expect(onHandoff).toHaveBeenCalledWith('/learn?path=p1');
  });

  it('「到课堂里问」 under a reply asks the lesson the student question (only with a ready lesson)', async () => {
    const onAskInLesson = vi.fn();
    render({ onAskInLesson, openLesson: null, onOpenLesson: () => {} }, STORED.slice(0, 2));
    await settle();
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="ask-in-lesson"]')!.click());
    expect(onAskInLesson).toHaveBeenCalledWith('什么是二面角，和线面角有什么区别？');
    render({ onAskInLesson, openLesson: null, onOpenLesson: () => {} }, STORED.slice(0, 2), session({ status: 'preparing' }));
    expect(host.querySelector('[data-testid="ask-in-lesson"]')).toBeNull();
  });

  it('the pending message shows until the stored thread has it; a notice explains a turn that ended without an answer', async () => {
    render({ pending: '什么是二面角', notice: { text: '先去模型设置接上一个模型，才能和老师聊。', settings: true }, openLesson: null, onOpenLesson: () => {} }, [], session({ lesson_id: null, status: 'chat' }));
    expect(host.querySelector('[data-pending="1"]')?.textContent).toBe('什么是二面角');
    expect(host.querySelector('[data-testid="agent-notice"] a')?.getAttribute('href')).toBe('/settings');
    render({ pending: '什么是二面角', openLesson: null, onOpenLesson: () => {} }, [{ id: 1, role: 'user', kind: 'chat', text: '什么是二面角', created_at: 1 }], session({ lesson_id: null, status: 'chat' }));
    expect(host.querySelector('[data-pending="1"]')).toBeNull();
    expect(host.querySelectorAll('[data-kind="chat"]')).toHaveLength(1);
  });
});
