// One question in the paper view (docs/V09-ARCH.md §7.3): number, type, score, the start of its text (choice options
// inline), the figure thumbnail (the question material image, loaded lazily) and the prep badge. A row is an option of
// the paper's listbox: click or Enter opens it in the lesson panel; there is no button that Space could press (Space is
// the lesson's interrupt key): the checkbox and 「详情」 are out of the tab order, the keys are X (select) and I (details).
// v0.9b adds, all optional: the selection checkbox, the highlighted search excerpt, the paper name (a result list mixes
// papers), topic tags, difficulty and 「相似 n」. v0.9c: the printed-answer check (§5.3) as a small mark. v1.4 (WP14-4,
// docs/V14-ARCH.md §7.2): a generated question says 「生成」, and 「答案已核对」 when the vet layer checked its key.
import { useState, type KeyboardEvent, type MouseEvent } from 'react';
import type { AnswerCheck, QuestionPrep, QuestionSummary } from '@lt/contracts';
import { failureText } from '../lessonSource';
import { PREP_TEXT, QTYPE_TEXT } from './api';
import { hlSegments } from './search';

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

/** v0.9c (§5.3): the lesson against the printed answer, in the library only (never in a lesson). `agree` is a quiet
 *  tick, `differ` says so in words; `unknown` and not compared (absent) show nothing. */
export function AnswerCheckMark({ check }: { check?: AnswerCheck | null }) {
  if (check === 'agree')
    return (
      <span className="q-tag soft q-check-mark ok" data-testid="answer-check" data-check="agree" title="与卷面答案一致" aria-label="与卷面答案一致">
        ✓
      </span>
    );
  if (check === 'differ')
    return (
      <span className="q-tag q-check-mark differ" data-testid="answer-check" data-check="differ" title="课的结论与卷面答案不一致；卷面答案也可能印错">
        与卷面答案不一致
      </span>
    );
  return null;
}

/** v1.4: 「生成」 and, when its key was checked, 「答案已核对」 (never the key itself). */
export function GeneratedTags({ q }: { q: Pick<QuestionSummary, 'generated' | 'key_status'> }) {
  if (!q.generated) return null;
  return (
    <>
      <span className="q-tag gen" data-testid="q-generated" title="出题模型按主题或参考题出的题">
        生成
      </span>
      {q.key_status === 'ok' && (
        <span className="q-tag soft" data-testid="q-key-ok">
          答案已核对
        </span>
      )}
    </>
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
  /** with it the row has a checkbox; `shift` = extend the selection to here */
  onToggle?: (q: QuestionSummary, shift: boolean) => void;
  selected?: boolean;
  /** open the details drawer */
  onDetail?: (q: QuestionSummary) => void;
  /** write the paper name (results of a search) */
  showPaper?: boolean;
}

const DIFF_TEXT = ['', '易', '中', '难'];

export function QuestionRow({ q, active, open, onOpen, onFocusRow, onKeyDown, onToggle, selected, onDetail, showPaper }: QuestionRowProps) {
  const choice = (q.qtype === 'choice' || q.qtype === 'multi') && !!q.options?.length;
  // a thumbnail that does not load is left out (the row still has its text or 「图片题目」)
  const [broken, setBroken] = useState<string | null>(null);
  const thumb = q.thumb && q.thumb !== broken ? q.thumb : null;
  return (
    <div
      role="option"
      id={`lib-q-${q.id}`}
      className={`q-row${open ? ' open' : ''}${selected ? ' picked' : ''}`}
      aria-selected={open}
      aria-checked={onToggle ? !!selected : undefined}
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
      {onToggle && (
        <input
          type="checkbox"
          className="q-check"
          checked={!!selected}
          tabIndex={-1}
          aria-label={`选中第 ${q.label} 题`}
          data-testid="q-check"
          onClick={(e) => {
            e.stopPropagation();
            onToggle(q, e.shiftKey);
          }}
          onChange={() => {}}
        />
      )}
      <span className="q-label" aria-label={`第 ${q.label} 题`}>
        {q.label}
      </span>
      <div className="q-body">
        <div className="q-tags">
          <span className="q-tag">{QTYPE_TEXT[q.qtype]}</span>
          <GeneratedTags q={q} />
          {q.score != null && <span className="q-tag soft">{q.score} 分</span>}
          {q.answer_known && <span className="q-tag soft">有答案</span>}
          <AnswerCheckMark check={q.answer_check} />
          {!q.material_id && <span className="q-tag soft">文字</span>}
          {q.difficulty != null && DIFF_TEXT[q.difficulty] && (
            <span className="q-tag soft" data-testid="q-diff">
              {DIFF_TEXT[q.difficulty]}
              {q.difficulty_set === false ? '（估计）' : ''}
            </span>
          )}
          {q.topics?.slice(0, 3).map((t) => (
            <span key={t.id} className="q-tag topic" data-testid="q-topic">
              {t.name}
            </span>
          ))}
          {!!q.similar && <span className="q-tag soft" data-testid="q-similar">相似 {q.similar}</span>}
        </div>
        {showPaper && q.paper_name && (
          <p className="q-paper" data-testid="q-paper">
            {q.paper_name} · 第 {q.label} 题
          </p>
        )}
        {q.excerpt.trim() ? (
          <p className="q-excerpt">
            {hlSegments(q.excerpt, q.hl).map((s, i) => (s.mark ? <mark key={i}>{s.text}</mark> : s.text))}
          </p>
        ) : (
          !thumb && <p className="q-excerpt muted">图片题目</p>
        )}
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
      <div className="q-side">
        <PrepBadge prep={q.prep} reason={q.prep_reason} />
        {onDetail && (
          <button
            type="button"
            className="q-detail"
            tabIndex={-1}
            aria-label={`第 ${q.label} 题的详情`}
            data-testid="q-detail"
            onClick={(e) => {
              e.stopPropagation();
              onDetail(q);
            }}
          >
            详情
          </button>
        )}
      </div>
    </div>
  );
}
