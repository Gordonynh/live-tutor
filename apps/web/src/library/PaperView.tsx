// One paper (docs/V09-ARCH.md §7.3, v0.9a part): the title (renamable), its metadata and status, and its questions
// grouped by section (「一、选择题」 …), each a QuestionRow. The questions form one listbox: ↓ ↑ or J K move, Home / End,
// Enter opens the question in the lesson panel; no Space shortcut (Space interrupts the lesson). The ⋯ menu deletes the
// paper (its lessons are left to the prune; their sessions stay).
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import type { PaperDetail, QuestionSummary, SectionInfo } from '@lt/contracts';
import { metaText } from './PaperList';
import { handleListKey } from './listKeys';
import { QuestionRow } from './QuestionRow';

export interface SectionGroup {
  key: string;
  section: SectionInfo | null;
  questions: QuestionSummary[];
}

/** The questions in paper order, cut where the section changes (questions before the first section get no heading). */
export function groupBySection(detail: Pick<PaperDetail, 'sections' | 'questions'>): SectionGroup[] {
  const by = new Map(detail.sections.map((s) => [s.ord, s]));
  const out: SectionGroup[] = [];
  for (const q of [...detail.questions].sort((a, b) => a.ord - b.ord)) {
    const ord = q.section_ord ?? null;
    const last = out[out.length - 1];
    if (last && (last.section?.ord ?? null) === ord) last.questions.push(q);
    else out.push({ key: `${ord ?? 'x'}-${out.length}`, section: ord == null ? null : (by.get(ord) ?? { ord, label: `第 ${ord + 1} 部分` }), questions: [q] });
  }
  return out;
}

/** A paper whose split can be reviewed (v0.9c): imported, split, not the chat's 「零散题目」. */
export const reviewable = (p: { status: string; source: string; split_rev?: number | null }): boolean =>
  p.source !== 'chat' && p.status !== 'importing' && (p.split_rev ?? 0) > 0;

const STATUS_TEXT: Record<string, string> = { importing: '导入中', review: '待校对', partial: '部分完成', failed: '导入失败', ready: '' };

export interface PaperViewProps {
  pid: string;
  detail: PaperDetail | null;
  error: string;
  /** the question open in the lesson panel */
  openId: number | null;
  onOpen: (q: QuestionSummary) => void;
  onBack: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
  /** v0.9b, all optional: multi-select (§7.3), the details drawer, batch prep */
  selected?: ReadonlySet<number>;
  onToggle?: (id: number, shift: boolean, order: readonly number[]) => void;
  onSelectAll?: (ids: readonly number[]) => void;
  onDetail?: (q: QuestionSummary) => void;
  /** B on a row */
  onPrep?: (q: QuestionSummary) => void;
  /** 「全部未备的题备课」 */
  onPrepPaper?: (paper: { id: string; title: string }) => void;
  /** v0.9c 「校对切分」 (SplitEditor) */
  onReview?: () => void;
}

export function PaperView({ pid, detail, error, openId, onOpen, onBack, onRename, onDelete, selected, onToggle, onSelectAll, onDetail, onPrep, onPrepPaper, onReview }: PaperViewProps) {
  const [focused, setFocused] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [menu, setMenu] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menu) return;
    const away = (e: Event): void => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenu(false);
    };
    const esc = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') setMenu(false);
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [menu]);

  const paper = detail?.paper;
  const groups = detail ? groupBySection(detail) : [];
  const flat = groups.flatMap((g) => g.questions);
  const ids = flat.map((q) => q.id);
  const active = focused != null && ids.includes(focused) ? focused : openId != null && ids.includes(openId) ? openId : (ids[0] ?? null);

  const focusAt = (i: number): void => {
    listRef.current?.querySelectorAll<HTMLElement>('[role=option]')[i]?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>): void => {
    const at = ids.indexOf(Number((e.currentTarget as HTMLElement).dataset.question));
    handleListKey(e, {
      items: flat,
      at,
      focusAt,
      onOpen,
      onToggle: onToggle && ((q, shift) => onToggle(q.id, shift, ids)),
      onSelectAll: onSelectAll && (() => onSelectAll(ids)),
      onPrep,
      onDetail,
    });
  };

  const commit = (): void => {
    const t = draft.trim();
    setEditing(false);
    if (t && paper && t !== paper.title) onRename(t);
  };

  const failedPages = detail?.pages.filter((p) => p.status === 'failed') ?? [];
  const meta = paper ? metaText(paper) : '';
  const status = paper ? STATUS_TEXT[paper.status] : '';
  return (
    <div className="lib-paper" data-paper={pid} data-testid="paper-view">
      <div className="lib-paper-head">
        <button type="button" className="lib-link lib-backlink" onClick={onBack}>
          ← 题库
        </button>
        <div className="lib-paper-title">
          {editing ? (
            <input
              className="sb-rename lib-rename"
              value={draft}
              autoFocus
              maxLength={120}
              aria-label="卷名"
              onChange={(e) => setDraft(e.target.value)}
              onBlur={commit}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229) commit();
                if (e.key === 'Escape') setEditing(false);
              }}
            />
          ) : (
            <h2 data-testid="paper-title">{paper?.title ?? (error ? '' : '加载中…')}</h2>
          )}
          {paper && !editing && (
            <div className="sb-more lib-paper-more" ref={menuRef}>
              <button type="button" className="sb-icon" aria-label="试卷操作" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu((m) => !m)} data-testid="paper-menu">
                <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                  <circle cx="5" cy="12" r="1.7" fill="currentColor" />
                  <circle cx="12" cy="12" r="1.7" fill="currentColor" />
                  <circle cx="19" cy="12" r="1.7" fill="currentColor" />
                </svg>
              </button>
              {menu && (
                <div className="sb-menu" role="menu" aria-label="试卷操作">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenu(false);
                      setDraft(paper.title);
                      setEditing(true);
                    }}
                  >
                    改卷名
                  </button>
                  <hr />
                  <button
                    type="button"
                    role="menuitem"
                    className="danger"
                    onClick={() => {
                      setMenu(false);
                      setConfirm(true);
                    }}
                  >
                    删除这份卷
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
        {paper && (
          <p className="lib-card-meta">
            {[meta, `${paper.question_count} 题`, paper.page_count ? `${paper.page_count} 页` : '', status, paper.review_pages ? `待校对 ${paper.review_pages} 页` : '']
              .filter(Boolean)
              .join(' · ')}
          </p>
        )}
        {paper && ((onPrepPaper && flat.length > 0) || (onReview && reviewable(paper))) && (
          <div className="lib-paper-actions">
            {onPrepPaper && flat.length > 0 && (
              <button type="button" className="lc-secondary" onClick={() => onPrepPaper({ id: paper.id, title: paper.title })} data-testid="prep-paper">
                全部未备的题备课
              </button>
            )}
            {onReview && reviewable(paper) && (
              <button type="button" className={paper.status === 'review' ? 'lc-primary' : 'lc-secondary'} onClick={onReview} data-testid="review-open">
                校对切分
              </button>
            )}
          </div>
        )}
        {failedPages.length > 0 && (
          <p className="lib-remark" data-testid="failed-pages">
            {failedPages.map((p) => `第 ${p.n + 1} 页`).join('、')}没有读出来，这几页上的题不在下面。
          </p>
        )}
      </div>

      {error && (
        <p className="lib-error" role="alert">
          {error}
        </p>
      )}
      {detail && flat.length === 0 && <p className="lib-empty">{paper?.status === 'importing' ? '正在切题…' : '这份卷没有切出题目。'}</p>}
      {flat.length > 0 && (
        <div className="lib-questions" role="listbox" aria-label="题目" ref={listRef} data-testid="question-list">
          {groups.map((g) => (
            <div key={g.key} role="group" aria-label={g.section?.label ?? '题目'} className="lib-section" data-section={g.section?.ord ?? ''}>
              {g.section && (
                <h3 className="lib-section-h" data-testid="section-heading">
                  {g.section.label}
                  {g.section.score_each != null && <span className="q-tag soft">每题 {g.section.score_each} 分</span>}
                </h3>
              )}
              {g.questions.map((q) => (
                <QuestionRow
                  key={q.id}
                  q={q}
                  active={q.id === active}
                  open={q.id === openId}
                  onOpen={onOpen}
                  onFocusRow={(x) => setFocused(x.id)}
                  onKeyDown={onKey}
                  selected={selected?.has(q.id)}
                  onToggle={onToggle && ((x, shift) => onToggle(x.id, shift, ids))}
                  onDetail={onDetail}
                />
              ))}
            </div>
          ))}
        </div>
      )}

      {confirm && paper && (
        <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && setConfirm(false)} onKeyDown={(e) => e.key === 'Escape' && setConfirm(false)}>
          <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="lib-del-h" aria-describedby="lib-del-p">
            <h2 id="lib-del-h">删除这份卷？</h2>
            <p id="lib-del-p">「{paper.title}」和它的 {paper.question_count} 道题会从题库里删除。已经打开过的会话留在左栏。</p>
            <div className="modal-actions">
              <button type="button" autoFocus onClick={() => setConfirm(false)}>
                取消
              </button>
              <button
                type="button"
                className="danger"
                onClick={() => {
                  setConfirm(false);
                  onDelete();
                }}
              >
                删除
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
