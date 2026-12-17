// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Sources: web/lib/tool-event.ts, web/features/chat/trace/selectors.ts (groupTraceEvents, isTracePending).
// Changes: reads our SSE `tool` / `tool_done` events (contracts.agent) instead of upstream stream events with nested
// `tool_metadata` (the server already unwrapped them); one row per call id; Chinese labels; never tool arguments.
//
// WP13-8 (docs/V13-ARCH.md §4.4, §7.1): the tool rows of a turn as the thread shows them (folded): name, label, a
// short summary, running / done / failed. The server sends only whitelisted display fields (`show`), never arguments.
import type { ToolDoneEv, ToolEv, ToolRow } from '@lt/contracts';

/** One tool call of a turn: the contract's row, plus the display fields and the order it started in. */
export interface ToolState extends ToolRow {
  show?: Record<string, string>;
  /** seq of the `tool` event (its place in the turn) */
  seq: number;
}

/** Chinese names of the tools a turn may call, for a label the server left empty. */
export const TOOL_NAMES: Readonly<Record<string, string>> = {
  library_questions: '查题库',
  start_lesson: '准备一节课',
  check_question: '出一道检查题',
  ask_user: '问你一个问题',
  read_memory: '看你的学习记录',
  mastery_status: '看导学进度',
  mastery_quiz: '出一道题',
  mastery_grade: '判分',
  mastery_build: '建大纲',
  mastery_revise: '改大纲',
  mastery_open_session: '打开导学',
  mastery_new_session: '新建导学',
};

/** Said for a call that has no Chinese name (never the raw tool id, docs/COPY-STYLE.md). */
export const UNNAMED_TOOL = '老师在准备';

/** The label of a call: the server's, else the tool's Chinese name, followed by the display fields (「查题库 · 二面角」). */
export function toolLabel(name: string, label?: string | null, show?: Record<string, string> | null): string {
  const own = (label ?? '').trim();
  const base = (own && own !== name ? own : '') || TOOL_NAMES[name] || UNNAMED_TOOL;
  if (label?.includes('·')) return base; // the server already wrote the detail into the label
  const extra = Object.values(show ?? {})
    .map((v) => String(v).trim())
    .filter(Boolean)
    .slice(0, 2);
  return extra.length ? `${base} · ${extra.join(' · ')}` : base;
}

/** Folds one `tool` / `tool_done` event into the rows (pure; rows stay in start order). A late `tool_done` whose
 * `tool` never arrived still gets a row, so a resumed stream that started mid-call shows the outcome. */
export function applyToolEvent(rows: readonly ToolState[], e: ToolEv | ToolDoneEv): ToolState[] {
  const at = rows.findIndex((r) => r.call_id === e.call_id);
  if (e.t === 'tool') {
    const row: ToolState = { call_id: e.call_id, name: e.name, label: e.label, ok: null, summary: '', seq: e.seq, ...(e.show ? { show: e.show } : {}) };
    if (at < 0) return [...rows, row];
    const next = rows.slice();
    next[at] = { ...rows[at]!, name: e.name, label: e.label, ...(e.show ? { show: e.show } : {}) };
    return next;
  }
  if (at < 0) return [...rows, { call_id: e.call_id, name: '', label: '', ok: e.ok, summary: e.summary ?? '', seq: e.seq }];
  const next = rows.slice();
  next[at] = { ...rows[at]!, ok: e.ok, summary: e.summary ?? '' };
  return next;
}

/** The rows of a run of events (upstream groupTraceEvents: grouped by call id). */
export function toolRowsOf(events: readonly { t: string }[]): ToolState[] {
  let rows: ToolState[] = [];
  for (const e of events) if (e.t === 'tool' || e.t === 'tool_done') rows = applyToolEvent(rows, e as ToolEv | ToolDoneEv);
  return rows;
}

/** Started and not finished (upstream isTracePending). */
export const isToolPending = (row: Pick<ToolRow, 'ok'>): boolean => row.ok === null || row.ok === undefined;

/** The folded line over a turn's rows: what the tutor did, by name (「老师做了：查题库、出一道检查题」, the first three
 *  different ones), 「，有一步没成功」 when one failed; 「正在查题库…」 while one runs. Never a count of tools. */
export function toolsSummary(rows: readonly ToolRow[]): string {
  const running = rows.find(isToolPending);
  if (running) return `正在${toolLabel(running.name, running.label).split(' · ')[0]}…`;
  const names = [...new Set(rows.map((r) => toolLabel(r.name, r.label).split(' · ')[0]!))];
  const failed = rows.some((r) => r.ok === false);
  return `老师做了：${names.slice(0, 3).join('、')}${names.length > 3 ? ' 等' : ''}${failed ? '，有一步没成功' : ''}`;
}
