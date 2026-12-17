// V13-UX1 (docs/handoff/V13-UX1.md): the guided-learning conversation's answering tools in the page. An answer form
// (compact: one input per question, a one-tap 「不会」 / 「不确定」, maths typeset, sent once, then read-only), the quick
// replies under the tutor's latest message (each a visible message plus its intent), and the next-step button gone
// once the point was started.
import type { AgentAsk, ChatMessage, ChatSession, TurnIntent } from '@lt/contracts';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UseTurn } from '../chat/useTurn';
import { MasteryView } from './MasteryView';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});
const settle = async (): Promise<void> => {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => {
      await vi.dynamicImportSettled();
      await new Promise((r) => setTimeout(r, 0));
    });
  }
};

const SESSION: ChatSession = { id: 's000000000001', title: '线面角', lesson_id: null, created_at: 1, updated_at: 1, status: 'mastery', path_id: 'p1' };
const FORM: AgentAsk = {
  kind: 'ask',
  call_id: 'call_1',
  form: true,
  intro: '用自己的话答一答',
  questions: [
    { id: 'r1', prompt: '直线 $l$ 与平面 $\\alpha$ 所成的角怎么定义？' },
    { id: 'r2', prompt: '这个角的取值范围是多少？' },
  ],
};
const base: ChatMessage[] = [
  { id: 1, role: 'user', kind: 'chat', text: '开始学「线面角」。', created_at: 1 },
  { id: 2, role: 'tutor', kind: 'reply', text: '先说说你现在的理解。', created_at: 2, extra: { turn_id: 't1' } },
  { id: 3, role: 'tutor', kind: 'asku', text: '', created_at: 3, extra: { turn_id: 't1', card: FORM } },
];
const fakeTurn = (running = false): UseTurn => ({ live: null, notice: null, running, send: vi.fn(async () => {}), reply: vi.fn(async () => {}), stop: () => {}, resume: () => {}, clearNotice: () => {} });

interface Rendered {
  onSend: ReturnType<typeof vi.fn<(text: string, intent?: TurnIntent) => void>>;
  onAsk: ReturnType<typeof vi.fn>;
}
function render(messages: ChatMessage[], opts: { running?: boolean; stage?: 'plan' | 'learn' | 'review'; next?: unknown } = {}): Rendered {
  const onSend = vi.fn<(text: string, intent?: TurnIntent) => void>();
  const onAsk = vi.fn(async () => {});
  act(() =>
    root.render(
      <MasteryView
        session={SESSION}
        messages={messages}
        turn={fakeTurn(opts.running)}
        stage={opts.stage ?? 'learn'}
        next={(opts.next as never) ?? { action: 'probe', knowledge_point_id: 'kp1', knowledge_point_name: '线面角' }}
        ready
        onSend={onSend}
        onQuiz={async () => {}}
        onAsk={onAsk}
      />,
    ),
  );
  return { onSend, onAsk };
}
const q = <T extends Element = HTMLElement>(sel: string): T | null => host.querySelector<T>(sel);
const all = (sel: string): HTMLElement[] => [...host.querySelectorAll<HTMLElement>(sel)];
function type(el: HTMLInputElement, value: string): void {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  act(() => {
    set.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

describe('the answer form', () => {
  it('one input and 不会 / 不确定 per question; maths typeset; sent as one reply with its marks', async () => {
    const { onAsk } = render(base);
    await settle();
    const form = q('[data-testid="answer-form"]')!;
    expect(form.dataset.state).toBe('open');
    expect(q('[data-testid="ask-card"]')).toBeNull(); // not the ordinary question card
    expect(all('[data-testid="form-item"]')).toHaveLength(2);
    expect(all('[data-testid="form-input"]')).toHaveLength(2);
    expect(all('[data-testid="form-dont_know"]').map((b) => b.textContent)).toEqual(['不会', '不会']);
    expect(all('[data-testid="form-unsure"]').map((b) => b.textContent)).toEqual(['不确定', '不确定']);
    expect(form.querySelector('mjx-container, svg')).not.toBeNull(); // $l$, $\alpha$ through our MathJax
    const submit = q<HTMLButtonElement>('[data-testid="form-submit"]')!;
    expect(submit.disabled).toBe(true);

    act(() => all('[data-testid="form-dont_know"]')[0]!.click());
    expect(all('[data-testid="form-dont_know"]')[0]!.getAttribute('aria-pressed')).toBe('true');
    type(all('[data-testid="form-input"]')[1] as HTMLInputElement, '0 到 90 度');
    expect(submit.disabled).toBe(false);
    await act(async () => submit.click());
    expect(onAsk).toHaveBeenCalledTimes(1);
    expect(onAsk.mock.calls[0]![1]).toEqual({
      call_id: 'call_1',
      answers: [
        { question_id: 'r1', text: '不会', mark: 'dont_know' },
        { question_id: 'r2', text: '0 到 90 度' },
      ],
    });
  });

  it('waits while a turn runs; once answered it is read-only and shows the answers', async () => {
    render(base, { running: true });
    await settle();
    type(all('[data-testid="form-input"]')[0] as HTMLInputElement, '射影');
    expect(q<HTMLButtonElement>('[data-testid="form-submit"]')!.disabled).toBe(true);

    const answered = { ...FORM, answers: [{ question_id: 'r1', text: '不会', mark: 'dont_know' as const }, { question_id: 'r2', text: '0 到 90 度' }] };
    render([...base.slice(0, 2), { ...base[2]!, extra: { card: answered } }]);
    await settle();
    expect(q('[data-testid="answer-form"]')!.dataset.state).toBe('answered');
    expect(q('[data-testid="form-input"]')).toBeNull();
    expect(q('[data-testid="form-submit"]')).toBeNull();
    expect(q('[data-testid="answer-form"]')!.textContent).toContain('0 到 90 度');
  });
});

describe('quick replies and the next step', () => {
  it('under the tutor’s latest message: four buttons, each a visible message with its intent', async () => {
    const { onSend } = render(base);
    await settle();
    const quick = all('[data-testid="quick-replies"] button');
    expect(quick.map((b) => b.textContent)).toEqual(['不会，先讲给我听', '给个提示', '举个例子', '懂了，下一个']);
    act(() => quick[0]!.click());
    expect(onSend).toHaveBeenCalledWith('不会，先讲给我听', 'teach');
    act(() => quick[3]!.click());
    expect(onSend).toHaveBeenLastCalledWith('懂了，下一个', 'next');
  });

  it('not while a turn runs, not in plan mode, not after the student’s own message', async () => {
    render(base, { running: true });
    expect(q('[data-testid="quick-replies"]')).toBeNull();
    render(base, { stage: 'plan' });
    expect(q('[data-testid="quick-replies"]')).toBeNull();
    render([...base, { id: 4, role: 'user', kind: 'chat', text: '我想想', created_at: 4 }]);
    expect(q('[data-testid="quick-replies"]')).toBeNull();
  });

  it('a started point has no 开始学 button (it sent the start message twice); a fresh one has', async () => {
    render(base);
    expect(q('[data-testid="next-step"]')).not.toBeNull();
    expect(q('[data-testid="next-step-go"]')).toBeNull();
    const { onSend } = render([{ id: 9, role: 'tutor', kind: 'reply', text: '大纲定好了。', created_at: 9 }]);
    const go = q<HTMLButtonElement>('[data-testid="next-step-go"]')!;
    expect(go.textContent).toBe('开始学习这个知识点');
    act(() => go.click());
    expect(onSend).toHaveBeenCalledWith('开始学「线面角」。');
  });
});
