// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/trace-selectors.test.ts (grouping and pending cases). Changes: rewritten for vitest against our
// `tool` / `tool_done` events; labels and the folded summary are ours.
//
// WP13-8: toolEvent.ts.
import { describe, expect, it } from 'vitest';
import { applyToolEvent, isToolPending, toolLabel, toolRowsOf, toolsSummary } from './toolEvent';

describe('tool rows (upstream tool-event / trace selectors)', () => {
  it('rows keep first-seen call order; a done event finishes its own call only', () => {
    const rows = toolRowsOf([
      { t: 'tool', seq: 1, call_id: 'a', name: 'library_questions', label: '', show: { q: '二面角' } },
      { t: 'tool', seq: 2, call_id: 'b', name: 'start_lesson', label: '准备一节课' },
      { t: 'tool_done', seq: 3, call_id: 'a', ok: true, summary: '3 道，2 道已备好课' },
      { t: 'para', seq: 4 },
    ] as never);
    expect(rows.map((r) => [r.call_id, r.ok, r.summary])).toEqual([
      ['a', true, '3 道，2 道已备好课'],
      ['b', null, ''],
    ]);
    expect(isToolPending(rows[1]!)).toBe(true);
    expect(toolsSummary(rows)).toBe('正在准备一节课…');
    expect(toolsSummary([rows[0]!])).toBe('用了 1 个工具');
    expect(toolsSummary([{ ...rows[0]!, ok: false }, rows[0]!])).toBe('用了 2 个工具（1 个没成功）');
  });

  it('labels: the server label, else the Chinese name, then the display fields; unknown tools by name', () => {
    expect(toolLabel('library_questions', '', { q: '二面角' })).toBe('查题库 · 二面角');
    expect(toolLabel('library_questions', '查题库 · 二面角', { q: '二面角' })).toBe('查题库 · 二面角');
    expect(toolLabel('some_tool', null)).toBe('some_tool');
  });

  it('a done event whose start never arrived still makes a row (a stream resumed mid-call)', () => {
    expect(applyToolEvent([], { t: 'tool_done', seq: 5, call_id: 'z', ok: false, summary: '' })).toEqual([{ call_id: 'z', name: '', label: '', ok: false, summary: '', seq: 5 }]);
  });
});
