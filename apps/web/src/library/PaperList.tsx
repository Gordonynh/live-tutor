// The library home's paper list (docs/V09-ARCH.md §7.2): one card per paper, most recently changed first. A card says
// what the paper is (title, subject / year / exam, number of questions) and where it stands: 「导入中 5/12 页」 with a
// progress bar while it is imported (§3.1, from the `import` events), else a bar stacked from its question badges
// (PrepCounts) with the same numbers in words, 「待校对 n 页」, 「部分完成」 or 「导入失败」. Files of a running import that
// have no paper yet are listed on top. The list is a listbox: arrows / J K move, Enter opens. v1.4 (WP14-4): a paper
// written by the question pipeline (`source = gen`, one per practice set) says 「生成」.
import { useRef, useState, type KeyboardEvent } from 'react';
import type { ImportItem, ImportProgress, ImportStep, PaperSummary, PrepCounts } from '@lt/contracts';
import { SUBJECT_TEXT } from './api';

export const STEP_TEXT: Record<ImportStep, string> = { pages: '读取页面', layout: '识别版面', split: '切题', crop: '裁题图', store: '入库' };

/** The badge order of the stacked bar, with its words. */
const COUNT_PARTS: { key: keyof PrepCounts; label: string; cls: string }[] = [
  { key: 'ready', label: '可以听', cls: 'ready' },
  { key: 'running', label: '备课中', cls: 'prep' },
  { key: 'queued', label: '排队中', cls: 'queued' },
  { key: 'failed', label: '失败', cls: 'bad' },
  { key: 'none', label: '未备', cls: 'none' },
];

export function countsText(c: PrepCounts): string {
  return COUNT_PARTS.filter((p) => (c[p.key] ?? 0) > 0)
    .map((p) => `${p.label} ${c[p.key]}`)
    .join(' · ');
}

export function metaText(p: PaperSummary): string {
  const m = p.meta ?? {};
  return [m.subject ? SUBJECT_TEXT[m.subject] : null, m.year ? `${m.year}` : null, m.region, m.exam, m.grade].filter(Boolean).join(' · ');
}

/** 「导入中 5/12 页 · 识别版面」: the paper's own counts, or the latest import event for it when it is newer. */
export function importText(p: PaperSummary, ev?: ImportProgress | null): { done: number; total: number; text: string } {
  const done = Math.max(p.pages_done, ev?.pages_done ?? 0);
  const total = Math.max(p.page_count, ev?.pages_total ?? 0);
  const step = ev?.step ? ` · ${STEP_TEXT[ev.step]}` : '';
  return { done, total, text: total ? `导入中 ${done}/${total} 页${step}` : `导入中${step}` };
}

function StackBar({ counts, total }: { counts: PrepCounts; total: number }) {
  const sum = COUNT_PARTS.reduce((n, p) => n + (counts[p.key] ?? 0), 0) || total || 1;
  return (
    <div className="lib-stack" aria-hidden="true">
      {COUNT_PARTS.map((p) => {
        const n = counts[p.key] ?? 0;
        return n > 0 ? <span key={p.key} className={`lib-seg ${p.cls}`} style={{ flexGrow: n / sum }} /> : null;
      })}
    </div>
  );
}

export interface PaperCardProps {
  paper: PaperSummary;
  progress?: ImportProgress | null;
  active: boolean;
  onOpen: (pid: string) => void;
  onFocusCard: (pid: string) => void;
  onKeyDown: (e: KeyboardEvent<HTMLDivElement>) => void;
}

export function PaperCard({ paper: p, progress, active, onOpen, onFocusCard, onKeyDown }: PaperCardProps) {
  const meta = metaText(p);
  const importing = p.status === 'importing';
  const imp = importing ? importText(p, progress) : null;
  const counts = p.counts ?? {};
  return (
    <div
      role="option"
      aria-selected={false}
      tabIndex={active ? 0 : -1}
      className={`lib-card${importing ? ' importing' : ''}`}
      data-paper={p.id}
      data-status={p.status}
      data-source={p.source}
      data-testid="paper-card"
      onClick={() => onOpen(p.id)}
      onFocus={() => onFocusCard(p.id)}
      onKeyDown={onKeyDown}
    >
      <div className="lib-card-head">
        <strong className="lib-card-title">{p.title}</strong>
        {p.source === 'gen' && (
          <span className="q-tag gen" data-testid="paper-generated" title="练习时出题模型出的一组题">
            生成
          </span>
        )}
        <span className="lib-card-n">{p.question_count} 题</span>
      </div>
      {meta && <p className="lib-card-meta">{meta}</p>}
      {imp ? (
        <>
          <div className="lib-progress" role="progressbar" aria-label="导入进度" aria-valuemin={0} aria-valuemax={imp.total || 1} aria-valuenow={imp.done}>
            <span style={{ width: `${imp.total ? Math.round((imp.done / imp.total) * 100) : 4}%` }} />
          </div>
          <p className="lib-card-status" data-testid="paper-status">
            <i className="spin" aria-hidden="true" /> {imp.text}
            {progress?.questions ? ` · 已切出 ${progress.questions} 题` : ''}
          </p>
        </>
      ) : (
        <>
          {p.question_count > 0 && <StackBar counts={counts} total={p.question_count} />}
          <p className="lib-card-status" data-testid="paper-status">
            {[
              countsText(counts) || (p.question_count ? '' : '没有切出题目'),
              p.review_pages ? `待校对 ${p.review_pages} 页` : '',
              p.status === 'partial' ? '部分完成' : '',
              p.status === 'failed' ? '导入失败' : '',
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </>
      )}
    </div>
  );
}

/** An uploaded file of a running import that is not a paper yet (or a duplicate of one). */
export function PendingRow({ item, onOpen }: { item: ImportItem; onOpen: (pid: string) => void }) {
  if (item.state === 'duplicate')
    return (
      <div className="lib-pending dup" data-testid="import-row" data-state={item.state}>
        <span className="lib-fname">{item.name}</span>
        <span>已在题库</span>
        {item.duplicate_of && (
          <button type="button" className="lib-link" onClick={() => onOpen(item.duplicate_of!)}>
            去看看
          </button>
        )}
      </div>
    );
  const failed = item.state === 'failed' || item.state === 'cancelled';
  return (
    <div className={`lib-pending${failed ? ' bad' : ''}`} data-testid="import-row" data-state={item.state}>
      <span className="lib-fname">{item.name}</span>
      {failed ? <span>{item.state === 'cancelled' ? '已取消' : `没有导入（${item.reason ?? '失败'}）`}</span> : (
        <span>
          <i className="spin" aria-hidden="true" /> {item.state === 'queued' ? '排队导入' : '导入中'}
        </span>
      )}
    </div>
  );
}

export interface PaperListProps {
  papers: PaperSummary[] | null;
  /** import items without a paper yet, or duplicates, of the imports started in this page */
  pending: ImportItem[];
  /** latest import event per paper id */
  progress: ReadonlyMap<string, ImportProgress>;
  error: string;
  more: boolean;
  onMore: () => void;
  onOpen: (pid: string) => void;
  onImport: () => void;
  onDismissPending: () => void;
}

export function PaperList({ papers, pending, progress, error, more, onMore, onOpen, onImport, onDismissPending }: PaperListProps) {
  const listRef = useRef<HTMLDivElement>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const ids = papers?.map((p) => p.id) ?? [];
  const active = focused && ids.includes(focused) ? focused : (ids[0] ?? null);

  const focusAt = (i: number): void => {
    const el = listRef.current?.querySelectorAll<HTMLElement>('[role=option]')[i];
    el?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>): void => {
    if (e.altKey || e.metaKey || e.ctrlKey) return;
    const i = ids.indexOf((e.currentTarget as HTMLElement).dataset.paper ?? '');
    if (e.key === 'ArrowDown' || e.key === 'j') {
      e.preventDefault();
      focusAt(Math.min(i + 1, ids.length - 1));
    } else if (e.key === 'ArrowUp' || e.key === 'k') {
      e.preventDefault();
      focusAt(Math.max(i - 1, 0));
    } else if (e.key === 'Home') {
      e.preventDefault();
      focusAt(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      focusAt(ids.length - 1);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (ids[i]) onOpen(ids[i]!);
    }
  };

  const done = pending.length > 0 && pending.every((p) => p.state === 'duplicate' || p.state === 'failed' || p.state === 'cancelled');
  return (
    <div className="lib-papers">
      {pending.length > 0 && (
        <div className="lib-pendings" aria-label="正在导入的文件">
          {pending.map((it) => (
            <PendingRow key={`${it.batch_id}-${it.ord}`} item={it} onOpen={onOpen} />
          ))}
          {done && (
            <button type="button" className="lib-link" onClick={onDismissPending}>
              知道了
            </button>
          )}
        </div>
      )}
      {error && (
        <p className="lib-error" role="alert">
          {error}
        </p>
      )}
      {papers === null && !error && <p className="lib-empty">加载中…</p>}
      {papers?.length === 0 && pending.length === 0 && (
        <div className="lib-empty" data-testid="library-empty">
          <p>题库里还没有试卷。</p>
          <p>把 PDF、照片拖到这里，或者</p>
          <button type="button" className="lc-primary" onClick={onImport}>
            导入试卷
          </button>
        </div>
      )}
      {!!papers?.length && (
        <div className="lib-cards" role="listbox" aria-label="试卷" ref={listRef} data-testid="paper-list">
          {papers.map((p) => (
            <PaperCard
              key={p.id}
              paper={p}
              progress={progress.get(p.id)}
              active={p.id === active}
              onOpen={onOpen}
              onFocusCard={setFocused}
              onKeyDown={onKey}
            />
          ))}
        </div>
      )}
      {more && (
        <button type="button" className="lc-secondary lib-more" onClick={onMore}>
          更多试卷
        </button>
      )}
    </div>
  );
}
