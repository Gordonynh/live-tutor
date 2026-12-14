// One question in the paper view (docs/V09-ARCH.md §7.3): number, type, score, the start of its text (choice options
// inline), the figure thumbnail (the question material image, loaded lazily) and the prep badge. A row is an option of
// the paper's listbox: click or Enter opens it in the lesson panel; there is no button inside (Space is the lesson's
// interrupt key and must not press anything here).
import { useState, type KeyboardEvent, type MouseEvent } from 'react';
import type { QuestionPrep, QuestionSummary } from '@lt/contracts';
import { failureText } from '../lessonSource';
import { PREP_TEXT, QTYPE_TEXT } from './api';

const MARK: Record<QuestionPrep, string> = { none: 'none', queued: 'queued', paused: 'queued', running: 'prep', ready: 'ready', failed: 'bad' };

/** The badge of §6.1: 未备 / 排队中 / 已暂停 / 备课中 / 可以听 / 失败 (always with text, never colour alone). */
export function PrepBadge({ prep, reason }: { prep: QuestionPrep; reason?: string | null }) {
  const why = prep === 'failed' && reason ? failureText(reason, '').title : undefined;
  return (
    <span className={`sb-mark q-mark ${MARK[prep]}`} data-prep={prep} title={why}>
      {prep === 'running' && <i className="spin" aria-hidden="true" />}
      {PREP_TEXT[prep]}
    </span>
  );
}

export interface QuestionRowProps {
  q: QuestionSummary;
  /** the roving focus of the list (tabIndex 0) */
  active: boolean;
  /** open in the lesson panel */
  open: boolean;
  onOpen: (q: QuestionSummary) => void;
  onFocusRow: (q: QuestionSummary) => void;
  onKeyDown?: (e: KeyboardEvent<HTMLDivElement>) => void;
}

export function QuestionRow({ q, active, open, onOpen, onFocusRow, onKeyDown }: QuestionRowProps) {
  const choice = (q.qtype === 'choice' || q.qtype === 'multi') && !!q.options?.length;
  // a thumbnail that does not load is left out (the row still has its text or 「图片题目」)
  const [broken, setBroken] = useState<string | null>(null);
  const thumb = q.thumb && q.thumb !== broken ? q.thumb : null;
  return (
    <div
      role="option"
      id={`lib-q-${q.id}`}
      className={`q-row${open ? ' open' : ''}`}
      aria-selected={open}
      tabIndex={active ? 0 : -1}
      data-question={q.id}
      data-label={q.label}
      data-prep={q.prep}
      data-testid="question-row"
      onClick={(e: MouseEvent) => {
        e.preventDefault();
        onOpen(q);
      }}
      onFocus={() => onFocusRow(q)}
      onKeyDown={onKeyDown}
    >
      <span className="q-label" aria-label={`第 ${q.label} 题`}>
        {q.label}
      </span>
      <div className="q-body">
        <div className="q-tags">
          <span className="q-tag">{QTYPE_TEXT[q.qtype]}</span>
          {q.score != null && <span className="q-tag soft">{q.score} 分</span>}
          {q.answer_known && <span className="q-tag soft">有答案</span>}
          {!q.material_id && <span className="q-tag soft">文字</span>}
        </div>
        {q.excerpt.trim() ? <p className="q-excerpt">{q.excerpt}</p> : !thumb && <p className="q-excerpt muted">图片题目</p>}
        {choice && (
          <ul className="q-opts">
            {q.options!.map((o) => (
              <li key={o.label}>
                <b>{o.label}.</b> {o.text}
              </li>
            ))}
          </ul>
        )}
      </div>
      {(q.has_figure || !q.excerpt.trim()) && thumb && (
        <img className="q-thumb" src={thumb} alt={`第 ${q.label} 题的题图`} loading="lazy" decoding="async" onError={() => setBroken(thumb)} />
      )}
      <PrepBadge prep={q.prep} reason={q.prep_reason} />
    </div>
  );
}
