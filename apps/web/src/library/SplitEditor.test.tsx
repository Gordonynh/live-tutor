// The split editor (SplitEditor.tsx; docs/V09-ARCH.md §7.4) against a mocked /api/library: it opens on the first
// 「待校对」 page with the question boxes and the status line, every key operation sends one SplitEditRequest with the
// plan's revision as base_rev (M merge, S split, A answer, I ignore, R + drag redact, handle drag recrop, 改号), ⌘Z
// undoes, a 409 re-reads the plan, 「保存」 confirms the pages looked at and leaves, the model button is grey without a
// model, and a pasted paper is a list that only merges.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SplitPlan, SplitQuestion } from '@lt/contracts';
import { PaperView, reviewable } from './PaperView';
import { SplitEditor, changedKeys, dragRect, firstPage, normRect, ownerOf, questionsOn } from './SplitEditor';
import { byTid, click, detail, flush, mockFetch, paper, press, setValue, type Call } from './testkit';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PID = 'pp000000000001';

const q = (key: string, label: string, page: number, lines: string[], y: number, over: Partial<SplitQuestion> = {}): SplitQuestion => ({
  key,
  label,
  qtype: 'answer',
  text: `第 ${label} 题的文字`,
  regions: [{ page, rect: [0.1, y, 0.8, y + 0.1], lines }],
  confidence: 0.62,
  ...over,
});

const plan = (rev = 3, over: Partial<SplitPlan> = {}): SplitPlan => ({
  paper_id: PID,
  rev,
  author: 'rule',
  pages: [
    { n: 0, confidence: 1, flags: [] },
    { n: 1, confidence: 0.62, flags: ['gap'] },
  ],
  sections: [{ ord: 0, label: '一、解答题', qtype: 'answer' }],
  questions: [q('q1', '1', 0, ['p0.L1'], 0.1), q('q2', '2', 0, ['p0.L2'], 0.3), q('q3', '3', 1, ['p1.L1', 'p1.L2'], 0.1), q('q4', '5', 1, ['p1.L3'], 0.4)],
  ...over,
});

const lines = (n: number) => ({
  page: n,
  w: 1000,
  h: 1400,
  figures: [],
  lines:
    n === 0
      ? [
          { id: 'p0.L1', rect: [0.1, 0.1, 0.8, 0.13], kind: 'qstart', text: '1．甲' },
          { id: 'p0.L2', rect: [0.1, 0.3, 0.8, 0.33], kind: 'qstart', text: '2．乙' },
        ]
      : [
          { id: 'p1.L1', rect: [0.1, 0.1, 0.8, 0.13], kind: 'qstart', text: '3．丙' },
          { id: 'p1.L2', rect: [0.1, 0.15, 0.8, 0.18], kind: 'text', text: '提示：丁' },
          { id: 'p1.L3', rect: [0.1, 0.4, 0.8, 0.43], kind: 'qstart', text: '5．戊' },
        ],
});

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

interface Opts {
  start?: SplitPlan;
  answer?: (body: { base_rev: number; edits: { op: string }[] }) => { status?: number; json?: unknown };
  assist?: boolean;
  text?: boolean;
}

function api(o: Opts = {}): Call[] {
  let current = o.start ?? plan();
  return mockFetch([
    ['GET', /\/split$/, () => ({ json: current })],
    ['GET', /\/pages\/(\d+)\/lines$/, (_b, url) => ({ json: lines(Number(/pages\/(\d+)\/lines/.exec(url)![1])) })],
    ['GET', /\/split\/assist$/, () => ({ json: { available: !!o.assist } })],
    [
      'PUT',
      /\/split$/,
      (b) => {
        const body = b as { base_rev: number; edits: { op: string }[] };
        const a = o.answer?.(body);
        if (a && a.status && a.status >= 400) return a;
        current = (a?.json as SplitPlan) ?? { ...current, rev: current.rev + 1, base_rev: current.rev, author: 'user' };
        return { json: current };
      },
    ],
    [
      'POST',
      /\/split\/undo$/,
      () => {
        if (!current.base_rev) return { status: 422, json: { detail: { reason: 'nothing_to_undo', message: '没有可以撤销的修订' } } };
        current = plan(current.base_rev);
        return { json: current };
      },
    ],
  ]);
}

async function mount(o: Opts = {}, cb: { onClose?: () => void; onChanged?: () => void } = {}): Promise<{ calls: Call[]; onClose: ReturnType<typeof vi.fn>; onChanged: ReturnType<typeof vi.fn> }> {
  const calls = api(o);
  const onClose = vi.fn(cb.onClose);
  const onChanged = vi.fn(cb.onChanged);
  const d = detail({ paper: paper(PID, { status: 'review', split_rev: 3, source: o.text ? 'text' : 'upload' }) });
  await act(async () => root.render(<SplitEditor pid={PID} detail={d} onClose={onClose} onChanged={onChanged} />));
  await flush();
  await flush();
  return { calls, onClose, onChanged };
}

const ed = (): HTMLElement => byTid(host, 'split-editor');
const puts = (calls: Call[]) => calls.filter((c) => c.method === 'PUT').map((c) => c.body as { base_rev: number; edits: unknown[] });

describe('helpers', () => {
  it('normalises rects and drags handles', () => {
    expect(normRect([0.5, 0.6], [0.1, 0.2])).toEqual([0.1, 0.2, 0.5, 0.6]);
    expect(normRect([0.5, 0.5], [0.501, 0.9])).toBeNull();
    expect(normRect([-1, 0.2], [2, 0.4])).toEqual([0, 0.2, 1, 0.4]);
    expect(dragRect([0.1, 0.1, 0.5, 0.5], 'se', [0.7, 0.8])).toEqual([0.1, 0.1, 0.7, 0.8]);
    expect(dragRect([0.1, 0.1, 0.5, 0.5], 'n', [0.9, 0.3])).toEqual([0.1, 0.3, 0.5, 0.5]);
    expect(dragRect([0.1, 0.1, 0.5, 0.5], 'w', [0.6, 0.3])).toEqual([0.5, 0.1, 0.6, 0.5]); // dragged past the other edge
  });
  it('knows owners, pages and what changed', () => {
    const p = plan();
    expect(ownerOf(p, 'p1.L2')).toEqual({ key: 'q3', answer: false });
    expect(ownerOf(p, 'p9.L1')).toBeNull();
    expect(questionsOn(p, 1).map((x) => x.key)).toEqual(['q3', 'q4']);
    expect(firstPage(p)).toBe(1);
    expect(firstPage({ ...p, pages: [] })).toBeNull();
    const next = { ...p, rev: 4, questions: [p.questions[0], { ...p.questions[1], label: '二', confidence: 1 }, p.questions[2]] };
    expect(changedKeys(p, next)).toEqual(['q2']);
    expect(changedKeys(p, { ...p, questions: p.questions.map((x) => ({ ...x, confidence: 1 })) })).toEqual([]);
  });
});

describe('SplitEditor', () => {
  it('opens on the first 待校对 page with boxes, lines and the status line', async () => {
    await mount();
    expect(byTid(host, 'rv-sheet').dataset.page).toBe('1');
    expect(byTid(host, 'rv-status').textContent).toBe('本页置信度 0.62 · 缺号');
    expect([...host.querySelectorAll('[data-box]')].map((b) => (b as HTMLElement).dataset.box)).toEqual(['q3', 'q4']);
    expect(host.querySelectorAll('[data-line]').length).toBe(3);
    expect([...host.querySelectorAll('[data-testid=rv-question]')].map((x) => x.getAttribute('aria-selected'))).toEqual(['true', 'false']);
    expect(host.querySelectorAll('[data-testid=rv-thumb] .rv-low').length).toBe(1);
    expect(byTid<HTMLButtonElement>(host, 'rv-assist').disabled).toBe(true);
    expect(byTid<HTMLButtonElement>(host, 'rv-undo').disabled).toBe(true); // revision 3 of the rule split: no base
  });

  it('merges with M on the selected question and flashes what changed', async () => {
    const merged = plan(4, { base_rev: 3, author: 'user', questions: [plan().questions[0], plan().questions[1], { ...plan().questions[2], text: '合在一起', regions: [...plan().questions[2].regions, ...plan().questions[3].regions] }] });
    const { calls, onChanged } = await mount({ answer: () => ({ json: merged }) });
    press(ed(), 'j');
    press(ed(), 'k');
    press(ed(), 'm');
    await flush();
    expect(puts(calls)).toEqual([{ base_rev: 3, edits: [{ op: 'merge', question: 'q3', next: 'q4' }] }]);
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(ed().dataset.rev).toBe('4');
    expect([...host.querySelectorAll('[data-testid=rv-question]')].map((x) => (x as HTMLElement).dataset.rvQuestion)).toEqual(['q3']);
    expect(host.querySelector('[data-rv-question=q3]')!.className).toContain('flash');
    expect(byTid(host, 'rv-remark').textContent).toContain('合并');
  });

  it('marks the clicked line as the answer of its question (A), ignores (I), splits before it (S)', async () => {
    const { calls } = await mount();
    click(host.querySelector('[data-line="p1.L2"]')!);
    press(ed(), 'a');
    await flush();
    click(host.querySelector('[data-line="p1.L2"]')!);
    press(ed(), 'i');
    await flush();
    click(host.querySelector('[data-line="p1.L2"]')!);
    press(ed(), 's');
    await flush();
    expect(puts(calls)).toEqual([
      { base_rev: 3, edits: [{ op: 'mark', lines: ['p1.L2'], to: 'answer', question: 'q3' }] },
      { base_rev: 4, edits: [{ op: 'mark', lines: ['p1.L2'], to: 'ignore' }] },
      { base_rev: 5, edits: [{ op: 'split', question: 'q3', before: 'p1.L2' }] },
    ]);
  });

  it('selects lines with the arrow keys (Shift extends) and refuses S on an answer line', async () => {
    const withAnswer = plan(3, { questions: plan().questions.map((x) => (x.key === 'q3' ? { ...x, answer_lines: ['p1.L2'] } : x)) });
    const { calls } = await mount({ start: withAnswer });
    press(ed(), 'ArrowDown');
    press(ed(), 'ArrowDown', { shiftKey: true });
    expect([...host.querySelectorAll('.rv-line.sel')].map((l) => (l as HTMLElement).dataset.line)).toEqual(['p1.L1', 'p1.L2']);
    expect(host.querySelector('[data-line="p1.L2"]')!.className).toContain('answer');
    press(ed(), 'ArrowUp');
    press(ed(), 'ArrowDown');
    press(ed(), 's');
    expect(puts(calls)).toEqual([]);
    expect(byTid(host, 'rv-remark').textContent).toContain('不是题目行');
  });

  it('draws a redaction with R and recrops by dragging a handle', async () => {
    const { calls } = await mount();
    const sheet = byTid(host, 'rv-sheet');
    sheet.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 1400, right: 1000, bottom: 1400, x: 0, y: 0, toJSON: () => ({}) });
    const ptr = (el: Element, type: string, x: number, y: number) =>
      act(() => void el.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 }) as unknown as PointerEvent));
    press(ed(), 'r');
    ptr(sheet, 'pointerdown', 100, 140);
    ptr(sheet, 'pointermove', 500, 280);
    ptr(sheet, 'pointerup', 500, 280);
    await flush();
    const handle = host.querySelector('[data-box=q3] [data-handle=se]')!;
    ptr(handle, 'pointerdown', 800, 280);
    ptr(sheet, 'pointermove', 900, 420);
    ptr(sheet, 'pointerup', 900, 420);
    await flush();
    expect(puts(calls)).toEqual([
      { base_rev: 3, edits: [{ op: 'redact', page: 1, rect: [0.1, 0.1, 0.5, 0.2] }] },
      { base_rev: 4, edits: [{ op: 'recrop', question: 'q3', region: 0, page: 1, rect: [0.1, 0.1, 0.9, 0.3] }] },
    ]);
  });

  it('relabels the selected question', async () => {
    const { calls } = await mount();
    const input = host.querySelector<HTMLInputElement>('[data-testid=rv-relabel] input')!;
    setValue(input, '4');
    act(() => void input.dispatchEvent(new FocusEvent('focusout', { bubbles: true })));
    await flush();
    const sel = host.querySelectorAll<HTMLSelectElement>('[data-testid=rv-relabel] select');
    setValue(sel[0], 'blank');
    act(() => void sel[0].dispatchEvent(new FocusEvent('focusout', { bubbles: true })));
    await flush();
    expect(puts(calls)).toEqual([
      { base_rev: 3, edits: [{ op: 'relabel', question: 'q3', label: '4' }] },
      { base_rev: 4, edits: [{ op: 'relabel', question: 'q3', qtype: 'blank' }] },
    ]);
  });

  it('undoes with ⌘Z and says when there is nothing left', async () => {
    const { calls } = await mount();
    press(ed(), 'm');
    await flush();
    press(ed(), 'z', { metaKey: true });
    await flush();
    expect(calls.filter((c) => c.method === 'POST' && c.url.endsWith('/split/undo')).map((c) => c.body)).toEqual([{ base_rev: 4 }]);
    expect(ed().dataset.rev).toBe('3');
    press(ed(), 'z', { ctrlKey: true });
    await flush();
    expect(byTid(host, 'rv-remark').textContent).toBe('没有可以撤销的了。');
  });

  it('re-reads the plan after a 409', async () => {
    let first = true;
    const { calls } = await mount({
      answer: () => {
        if (!first) return {};
        first = false;
        return { status: 409, json: { detail: { reason: 'split_rev_changed', message: '切分已经被改过了' } } };
      },
    });
    press(ed(), 'm');
    await flush();
    expect(host.querySelector('.rv-error')!.textContent).toContain('已重新读取');
    expect(calls.filter((c) => c.method === 'GET' && c.url.endsWith('/split')).length).toBe(2);
  });

  it('saves by confirming the pages looked at, then leaves; Esc leaves without saving', async () => {
    const { calls, onClose } = await mount();
    press(ed(), 'ArrowLeft');
    await flush();
    expect(byTid(host, 'rv-sheet').dataset.page).toBe('0');
    click(byTid(host, 'rv-save'));
    await flush();
    expect(puts(calls)).toEqual([{ base_rev: 3, edits: [{ op: 'confirm', pages: [0, 1] }] }]);
    expect(onClose).toHaveBeenCalledTimes(1);
    act(() => root.unmount());
    root = createRoot(host);
    const second = await mount();
    press(ed(), 'Escape');
    expect(second.onClose).toHaveBeenCalledTimes(1);
    expect(puts(second.calls)).toEqual([]);
  });

  it('turns the model button on when a model can split, and sends the current page', async () => {
    const { calls } = await mount({ assist: true });
    const calls2 = calls;
    expect(byTid<HTMLButtonElement>(host, 'rv-assist').disabled).toBe(false);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        calls2.push({ method: init?.method ?? 'GET', url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
        return new Response(JSON.stringify(plan(4, { author: 'model', base_rev: 3 })), { status: 200 });
      }),
    );
    click(byTid(host, 'rv-assist'));
    await flush();
    expect(calls2.at(-1)).toMatchObject({ method: 'POST', body: { pages: [1] } });
    expect(byTid(host, 'rv-remark').textContent).toContain('模型重新切了这一页');
  });

  it('shows a pasted paper as a list that merges', async () => {
    const text = plan(1, { pages: [], questions: [{ ...q('q1', '1', 0, [], 0), regions: [] }, { ...q('q2', '2', 0, [], 0), regions: [] }] });
    const { calls } = await mount({ text: true, start: text });
    expect(host.querySelector('[data-testid=rv-sheet]')).toBeNull();
    expect(host.querySelectorAll('[data-testid=rv-question]').length).toBe(2);
    press(ed(), 'a'); // nothing to mark on a pasted paper
    press(ed(), 'm');
    await flush();
    expect(puts(calls)).toEqual([{ base_rev: 1, edits: [{ op: 'merge', question: 'q1', next: 'q2' }] }]);
  });
});

describe('「校对切分」 in the paper view', () => {
  it('is offered on a split paper (primary while 待校对), never on the chat paper or while importing', async () => {
    expect(reviewable({ status: 'review', source: 'upload', split_rev: 2 })).toBe(true);
    expect(reviewable({ status: 'ready', source: 'text', split_rev: 1 })).toBe(true);
    expect(reviewable({ status: 'ready', source: 'chat', split_rev: 1 })).toBe(false);
    expect(reviewable({ status: 'importing', source: 'upload', split_rev: 1 })).toBe(false);
    expect(reviewable({ status: 'ready', source: 'upload' })).toBe(false);
    const onReview = vi.fn();
    const d = detail({ paper: paper(PID, { status: 'review', split_rev: 2, review_pages: 1 }) });
    await act(async () =>
      root.render(<PaperView pid={PID} detail={d} error="" openId={null} onOpen={() => {}} onBack={() => {}} onRename={() => {}} onDelete={() => {}} onReview={onReview} />),
    );
    const btn = byTid(host, 'review-open');
    expect(btn.className).toBe('lc-primary');
    click(btn);
    expect(onReview).toHaveBeenCalledTimes(1);
  });
});
