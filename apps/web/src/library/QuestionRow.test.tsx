// A question row and its badge (QuestionRow.tsx); the section grouping of the paper view (PaperView.tsx).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { QuestionPrep } from '@lt/contracts';
import { AnswerCheckMark, PrepBadge, QuestionRow } from './QuestionRow';
import { groupBySection } from './PaperView';
import { detail, question } from './testkit';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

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
});

describe('PrepBadge', () => {
  it.each<[QuestionPrep, string]>([
    ['none', '未备'],
    ['queued', '排队中'],
    ['paused', '已暂停'],
    ['running', '备课中'],
    ['ready', '可以听'],
    ['failed', '失败'],
  ])('%s says %s in words', (prep, text) => {
    act(() => root.render(<PrepBadge prep={prep} reason={prep === 'failed' ? 'model_not_configured' : null} />));
    const mark = host.querySelector('.sb-mark')!;
    expect(mark.textContent).toBe(text);
    expect(mark.getAttribute('data-prep')).toBe(prep);
    expect(!!mark.querySelector('.spin')).toBe(prep === 'running');
    if (prep === 'failed') expect(mark.getAttribute('title')).toContain('还没接上大模型');
  });
});

describe('AnswerCheckMark (v0.9c, §5.3)', () => {
  it('agree is a quiet tick, differ says so in words, unknown and not compared show nothing', () => {
    act(() => root.render(<AnswerCheckMark check="agree" />));
    let mark = host.querySelector('[data-testid=answer-check]')!;
    expect(mark.textContent).toBe('✓');
    expect(mark.getAttribute('aria-label')).toBe('与卷面答案一致');
    expect(mark.classList.contains('soft')).toBe(true);
    act(() => root.render(<AnswerCheckMark check="differ" />));
    mark = host.querySelector('[data-testid=answer-check]')!;
    expect(mark.textContent).toBe('与卷面答案不一致');
    expect(mark.getAttribute('data-check')).toBe('differ');
    for (const check of ['unknown', null, undefined] as const) {
      act(() => root.render(<AnswerCheckMark check={check} />));
      expect(host.querySelector('[data-testid=answer-check]')).toBeNull();
    }
  });

  it('sits with the tags of a question row', () => {
    act(() => root.render(<QuestionRow q={question(1, { answer_known: true, answer_check: 'differ' })} active open={false} onOpen={vi.fn()} onFocusRow={vi.fn()} />));
    expect([...host.querySelectorAll('.q-tag')].map((t) => t.textContent)).toEqual(['选择', '有答案', '与卷面答案不一致']);
    act(() => root.render(<QuestionRow q={question(1, { answer_known: true, answer_check: 'unknown' })} active open={false} onOpen={vi.fn()} onFocusRow={vi.fn()} />));
    expect([...host.querySelectorAll('.q-tag')].map((t) => t.textContent)).toEqual(['选择', '有答案']);
  });
});

describe('QuestionRow', () => {
  it('shows number, type, score, excerpt, options, thumbnail and badge; click opens', () => {
    const onOpen = vi.fn();
    const q = question(1, { score: 5, options: [{ label: 'A', text: '(1,2)' }, { label: 'B', text: '(0,2)' }], has_figure: true, answer_known: true });
    act(() => root.render(<QuestionRow q={q} active open={false} onOpen={onOpen} onFocusRow={vi.fn()} />));
    const row = host.querySelector<HTMLElement>('[role=option]')!;
    expect(row.tabIndex).toBe(0);
    expect(row.getAttribute('aria-selected')).toBe('false');
    expect(row.querySelector('.q-label')!.getAttribute('aria-label')).toBe('第 1 题');
    expect([...row.querySelectorAll('.q-tag')].map((t) => t.textContent)).toEqual(['选择', '5 分', '有答案']);
    expect(row.querySelector('.q-excerpt')!.textContent).toBe('第 1 题的题目文字');
    expect(row.querySelectorAll('.q-opts li')).toHaveLength(2);
    const img = row.querySelector('img')!;
    expect(img.getAttribute('src')).toBe('/api/materials/m000000000001/pages/0.png');
    expect(img.getAttribute('loading')).toBe('lazy');
    expect(row.querySelector('.sb-mark')!.textContent).toBe('未备');
    expect(row.querySelector('button')).toBeNull(); // nothing for Space to press
    act(() => row.click());
    expect(onOpen).toHaveBeenCalledWith(q);
  });

  it('no thumbnail without a figure; a pasted question says so', () => {
    act(() => root.render(<QuestionRow q={question(4, { has_figure: false, material_id: null, thumb: null })} active={false} open onOpen={vi.fn()} onFocusRow={vi.fn()} />));
    const row = host.querySelector<HTMLElement>('[role=option]')!;
    expect(row.querySelector('img')).toBeNull();
    expect(row.tabIndex).toBe(-1);
    expect(row.getAttribute('aria-selected')).toBe('true');
    expect(row.textContent).toContain('文字');
  });
});

describe('groupBySection', () => {
  it('cuts the questions where the section changes, in paper order', () => {
    const d = detail();
    const g = groupBySection({ ...d, questions: [...d.questions].reverse() });
    expect(g.map((x) => [x.section?.label ?? null, x.questions.map((q) => q.label)])).toEqual([
      ['一、选择题', ['1', '2']],
      ['三、解答题', ['17']],
    ]);
  });
  it('questions without a section get no heading; an unknown section ord still groups', () => {
    const g = groupBySection({ sections: [], questions: [question(1, { section_ord: null }), question(2, { section_ord: 3 })] });
    expect(g.map((x) => x.section?.label ?? null)).toEqual([null, '第 4 部分']);
  });
});
