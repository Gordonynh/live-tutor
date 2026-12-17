// The agent's answer in the thread (WP13-8, docs/V13-ARCH.md §1.2, §7.2 `AgentTurn`): each round's text as Markdown
// (maths typeset, vet marks under the paragraph: ✓ checked, red with the kernel's counterexample), the round's tool
// rows folded under it, the cards where they arrived, a footnote. A live turn (`AgentTurn`) is drawn from its events;
// a stored one (`AgentReply`) from its `reply` message. No citations, attachments or sub-agent panels.
//
// The Markdown renderer (react-markdown + remark, about 64 KB gzipped) is loaded on first use: the thread shows the
// plain text meanwhile, so the home page and lesson-only threads never fetch it.
//
// v1.4 (WP14-4, docs/V14-ARCH.md §1.2, §4.3): a practice turn says what the pipeline is doing (「看你的情况…」,
// 「定题型…」, 「出题中 · 第 2/5 题」) and, when it ends with one of the pipeline's error codes, why no set came out.
// The footnote about unchecked explanations is left out in practice sessions (`foot={false}`).
import { Fragment, Suspense, lazy, type ReactNode } from 'react';
import type { ToolRow, VetMark } from '@lt/contracts';
import { MODE_TEXT, marksFor, streamingMode, type TurnState } from '../agent/rounds';
import { PRACTICE_ERROR_TEXT, practiceStatus } from '../agent/practice';
import { isToolPending, toolLabel, toolsSummary } from '../agent/toolEvent';
import { Logo } from '../Logo';

const LazyMarkdown = lazy(() => import('./Markdown').then((m) => ({ default: m.Markdown })));

/** Markdown once the renderer is loaded; the plain text until then. */
export function MdText({ text, className }: { text: string; className?: string }) {
  return (
    <Suspense
      fallback={
        <div className={`lt-md md-pending${className ? ` ${className}` : ''}`}>
          <p>{text}</p>
        </div>
      }
    >
      <LazyMarkdown text={text} className={className} />
    </Suspense>
  );
}

export const AGENT_TEXT = {
  footnote: '聊天里的讲解没有逐步核对：带 ✓ 的式子核对过，标红的算错了。想完整讲一道题，就讲成一节课。',
  cut: '（已停止）',
  askInLesson: '到课堂里问',
} as const;

/** Splits a stored reply into the paragraphs the turn let through (blank lines; a `$$…$$` block is never cut). */
export function splitParas(text: string): string[] {
  const out: string[] = [];
  let cur: string[] = [];
  let inMath = false;
  for (const line of text.split('\n')) {
    const dollars = (line.match(/\$\$/g) ?? []).length;
    if (!inMath && line.trim() === '') {
      if (cur.length) out.push(cur.join('\n'));
      cur = [];
      continue;
    }
    cur.push(line);
    if (dollars % 2 === 1) inMath = !inMath;
  }
  if (cur.length) out.push(cur.join('\n'));
  return out;
}

function Marks({ marks }: { marks: readonly VetMark[] }) {
  if (!marks.length) return null;
  return (
    <ul className="at-marks" data-testid="vet-marks">
      {marks.map((m, i) => (
        <li key={`${m.tex}:${i}`} className={`at-mark ${m.state}`} data-state={m.state}>
          <span className="at-mark-polarity" aria-label={m.state === 'ok' ? '核对过' : '算错了'}>
            {m.state === 'ok' ? '✓' : '✗'}
          </span>
          <MdText text={`$${m.tex}$`} className="at-mark-tex" />
          {m.state === 'bad' && m.why && <span className="at-mark-why">{m.why}</span>}
        </li>
      ))}
    </ul>
  );
}

function Para({ text, index, marks }: { text: string; index: number; marks: readonly VetMark[] }) {
  return (
    <div className="at-para" data-para={index}>
      <MdText text={text} />
      <Marks marks={marksFor(marks, index)} />
    </div>
  );
}

/** A round's tool rows, folded: one line (「老师做了：查题库」 / 「正在查题库…」), the rows when opened. Never arguments; a
 *  failed row says 「没成功」 only (its summary is meant for the model, not for the student). */
export function ToolRows({ rows }: { rows: readonly ToolRow[] }) {
  if (!rows.length) return null;
  const running = rows.some(isToolPending);
  return (
    <details className="at-tools" data-testid="tool-rows" data-running={running ? '1' : '0'}>
      <summary>
        {running && <i className="spin" aria-hidden="true" />} {toolsSummary(rows)}
      </summary>
      <ul>
        {rows.map((r) => (
          <li key={r.call_id} data-tool={r.name} data-ok={r.ok === null || r.ok === undefined ? 'running' : r.ok ? '1' : '0'}>
            <span className="at-tool-label">{toolLabel(r.name, r.label, (r as { show?: Record<string, string> }).show)}</span>
            {r.summary && r.ok !== false && <span className="at-tool-sum">{r.summary}</span>}
            {r.ok === false && <span className="at-tool-bad">没成功</span>}
          </li>
        ))}
      </ul>
    </details>
  );
}

function Shell({ children, testid, extra }: { children: ReactNode; testid: string; extra?: Record<string, string | undefined> }) {
  return (
    <div className="bubble tutor agent-turn" data-testid={testid} {...extra}>
      <span className="lc-avatar at-avatar" aria-hidden="true">
        <Logo size={14} />
      </span>
      <div className="at-body">{children}</div>
    </div>
  );
}

function Foot({ cut, onAskInLesson }: { cut?: boolean; onAskInLesson?: () => void }) {
  return (
    <p className="at-foot" data-testid="agent-foot">
      {cut && <span className="at-cut">{AGENT_TEXT.cut}</span>}
      <span>{AGENT_TEXT.footnote}</span>
      {onAskInLesson && (
        <button type="button" className="lib-link at-ask-lesson" onClick={onAskInLesson} data-testid="ask-in-lesson">
          {AGENT_TEXT.askInLesson}
        </button>
      )}
    </p>
  );
}

export interface AgentReplyProps {
  text: string;
  tools?: readonly ToolRow[] | null;
  marks?: readonly VetMark[] | null;
  cut?: boolean | null;
  onAskInLesson?: () => void;
  /** the footnote under the text (default true; a practice session's preface has none) */
  foot?: boolean;
}

/** A stored `reply` message: its paragraphs, their marks, the tool rows it used. */
export function AgentReply({ text, tools, marks, cut, onAskInLesson, foot = true }: AgentReplyProps) {
  const paras = splitParas(text);
  return (
    <Shell testid="agent-reply" extra={{ 'data-kind': 'reply', 'data-cut': cut ? '1' : undefined }}>
      {paras.map((p, i) => (
        <Para key={i} text={p} index={i} marks={marks ?? []} />
      ))}
      {tools && tools.length > 0 && <ToolRows rows={tools} />}
      {foot && (paras.length > 0 || cut) && <Foot cut={!!cut} onAskInLesson={onAskInLesson} />}
      {!foot && cut && (
        <p className="at-foot" data-testid="agent-foot">
          <span className="at-cut">{AGENT_TEXT.cut}</span>
        </p>
      )}
    </Shell>
  );
}

export interface AgentTurnProps {
  state: TurnState;
  /** draws a card the turn produced (shared with the stored thread's cards) */
  card: (item: Extract<TurnState['items'][number], { kind: 'card' }>) => ReactNode;
  onAskInLesson?: () => void;
  /** the footnote under the text once the turn is over (default true) */
  foot?: boolean;
}

/** A turn being followed: its rounds' text and tool rows, its cards, what it is doing now. */
export function AgentTurn({ state, card, onAskInLesson, foot = true }: AgentTurnProps) {
  const mode = streamingMode(state);
  // the reply bubbles hold the text and tool rows; cards are drawn between them as thread entries of their own
  type Group = { shell: true; text: boolean; nodes: ReactNode[] } | { shell: false; node: ReactNode };
  const groups: Group[] = [];
  const shell = (): Extract<Group, { shell: true }> => {
    const last = groups[groups.length - 1];
    if (last?.shell) return last;
    const g: Group = { shell: true, text: false, nodes: [] };
    groups.push(g);
    return g;
  };
  state.items.forEach((it, i) => {
    if (it.kind === 'text') {
      const g = shell();
      g.text = true;
      for (const p of it.paras) g.nodes.push(<Para key={`p${p.index}`} text={p.text} index={p.index} marks={state.marks} />);
    } else if (it.kind === 'tools') shell().nodes.push(<ToolRows key={`t${i}`} rows={it.calls.map((c) => state.tools.find((t) => t.call_id === c)!).filter(Boolean)} />);
    else {
      const node = card(it);
      if (node !== null && node !== undefined) groups.push({ shell: false, node: <Fragment key={`c${it.key}`}>{node}</Fragment> });
    }
  });
  const practice = state.mode === 'practice';
  const failed = state.error ? PRACTICE_ERROR_TEXT[state.error] : undefined;
  if (failed)
    shell().nodes.push(
      <p key="perr" className="at-mode at-error" role="alert" data-testid="practice-error" data-code={state.error}>
        {failed}
      </p>,
    );
  if (mode !== 'done') {
    const line = (practice || state.stage === 'quizzing' || state.stage === 'planning' ? practiceStatus(state.stage, state.progress) : null) ?? (state.progress?.label || MODE_TEXT[mode]);
    shell().nodes.push(
      <p key="mode" className="at-mode" role="status" data-testid="agent-mode" data-mode={mode}>
        {mode !== 'waiting' && <i className="spin" aria-hidden="true" />} {line}
      </p>,
    );
  } else if (foot) {
    // the footnote goes under the last bubble that has text
    const last = [...groups].reverse().find((g): g is Extract<Group, { shell: true }> => g.shell && g.text);
    if (last) last.nodes.push(<Foot key="foot" cut={state.done === 'cut'} onAskInLesson={onAskInLesson} />);
  }
  const blocks = groups.map((g, i) =>
    g.shell ? (
      <Shell key={`b${i}`} testid="agent-turn" extra={{ 'data-kind': 'reply', 'data-live': '1' }}>
        {g.nodes}
      </Shell>
    ) : (
      <Fragment key={`g${i}`}>{g.node}</Fragment>
    ),
  );
  return <>{blocks}</>;
}
