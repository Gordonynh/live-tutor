// The questions of a search (docs/V09-ARCH.md §7.2, 「按题」): result rows with the hit highlighted in the excerpt, the
// paper name, topic tags, difficulty and 「相似 n」, a checkbox each, and the next page loaded when the end scrolls
// into view (there is also a 「加载更多」 button, for keyboards and for browsers without IntersectionObserver).
// `useQuestionResults` is the page's search: one request per change of the query, stale answers dropped.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import type { QuestionPage, QuestionSummary, SearchMode } from '@lt/contracts';
import { errorText, libraryApi } from './api';
import { handleListKey } from './listKeys';
import { QuestionRow } from './QuestionRow';
import { toQuery, type FindState } from './search';

export interface Results {
  items: QuestionSummary[];
  total: number | null;
  mode: SearchMode | null;
  pieces: string[] | null;
  capped: boolean;
  more: boolean;
  /** the first page is on its way */
  loading: boolean;
  loadingMore: boolean;
  error: string;
  loadMore: () => void;
  reload: () => void;
  /** change one row in place (an event, a tag edit) */
  patch: (id: number, p: Partial<QuestionSummary>) => void;
}

const EMPTY: Omit<Results, 'loadMore' | 'reload' | 'patch'> = { items: [], total: null, mode: null, pieces: null, capped: false, more: false, loading: false, loadingMore: false, error: '' };

/** The results of a search state; `enabled` false = nothing is asked. */
export function useQuestionResults(f: FindState, enabled: boolean): Results {
  const [page, setPage] = useState<Omit<Results, 'loadMore' | 'reload' | 'patch'>>(EMPTY);
  const [cursor, setCursor] = useState<string | null>(null);
  const seq = useRef(0);
  const key = JSON.stringify(toQuery(f));
  const q = useMemo(() => toQuery(f), [key]); // eslint-disable-line react-hooks/exhaustive-deps -- `key` is f's content
  const [tick, setTick] = useState(0);

  const apply = (p: QuestionPage): Omit<Results, 'loadMore' | 'reload' | 'patch'> => ({
    items: [],
    total: p.total ?? null,
    mode: p.mode ?? null,
    pieces: p.pieces ?? null,
    capped: !!p.capped,
    more: !!p.next_cursor,
    loading: false,
    loadingMore: false,
    error: '',
  });

  useEffect(() => {
    if (!enabled) {
      seq.current++;
      setPage(EMPTY);
      setCursor(null);
      return;
    }
    const mine = ++seq.current;
    setPage((p) => ({ ...p, loading: true, error: '' }));
    libraryApi
      .questions(q)
      .then((p) => {
        if (mine !== seq.current) return;
        setCursor(p.next_cursor ?? null);
        setPage({ ...apply(p), items: p.items });
      })
      .catch((e) => {
        if (mine !== seq.current) return;
        setPage({ ...EMPTY, error: errorText(e) });
      });
  }, [enabled, q, tick]);

  const loadMore = useCallback((): void => {
    if (!cursor) return;
    const mine = seq.current;
    setPage((p) => (p.loadingMore ? p : { ...p, loadingMore: true }));
    libraryApi
      .questions({ ...q, cursor })
      .then((p) => {
        if (mine !== seq.current) return;
        setCursor(p.next_cursor ?? null);
        setPage((cur) => ({ ...apply(p), items: [...cur.items, ...p.items.filter((x) => !cur.items.some((y) => y.id === x.id))], pieces: cur.pieces ?? p.pieces ?? null }));
      })
      .catch((e) => {
        if (mine !== seq.current) return;
        setPage((cur) => ({ ...cur, loadingMore: false, error: errorText(e) }));
      });
  }, [cursor, q]);

  const reload = useCallback((): void => setTick((t) => t + 1), []);
  const patch = useCallback((id: number, p: Partial<QuestionSummary>): void => {
    setPage((cur) => (cur.items.some((x) => x.id === id) ? { ...cur, items: cur.items.map((x) => (x.id === id ? { ...x, ...p } : x)) } : cur));
  }, []);
  return { ...page, loadMore, reload, patch };
}

export interface ResultListProps {
  results: Results;
  find: string;
  openId: number | null;
  onOpen: (q: QuestionSummary) => void;
  onDetail: (q: QuestionSummary) => void;
  selected: ReadonlySet<number>;
  onToggle: (id: number, shift: boolean, order: readonly number[]) => void;
  onSelectAll: (ids: readonly number[]) => void;
  /** B on a row */
  onPrep: (q: QuestionSummary) => void;
}

export function ResultList({ results: r, find, openId, onOpen, onDetail, selected, onToggle, onSelectAll, onPrep }: ResultListProps) {
  const [focused, setFocused] = useState<number | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const ids = r.items.map((q) => q.id);
  const active = focused != null && ids.includes(focused) ? focused : (ids[0] ?? null);

  // the next page when the end of the list comes into view
  const loadMore = r.loadMore;
  useEffect(() => {
    const el = endRef.current;
    if (!el || !r.more || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && loadMore(), { rootMargin: '300px' });
    io.observe(el);
    return () => io.disconnect();
  }, [r.more, r.items.length, loadMore]);

  const focusAt = (i: number): void => listRef.current?.querySelectorAll<HTMLElement>('[role=option]')[i]?.focus();
  const onKey = (e: KeyboardEvent<HTMLDivElement>): void => {
    const at = ids.indexOf(Number(e.currentTarget.dataset.question));
    handleListKey(e, {
      items: r.items,
      at,
      focusAt,
      onOpen,
      onToggle: (q, shift) => onToggle(q.id, shift, ids),
      onSelectAll: () => onSelectAll(ids),
      onPrep,
      onDetail,
    });
  };

  return (
    <div className="lib-results" data-testid="results">
      {r.error && (
        <p className="lib-error" role="alert">
          {r.error}
        </p>
      )}
      {!r.error && !r.loading && (
        <p className="lib-remark lib-results-n" data-testid="results-total" role="status">
          {r.total != null ? `共 ${r.total} 题` : `${r.items.length} 题`}
          {r.mode === 'fts' && find.trim() ? '，按相关度' : ''}
        </p>
      )}
      {r.loading && !r.items.length && (
        <p className="lib-empty" role="status">
          <i className="spin" aria-hidden="true" /> 搜索中…
        </p>
      )}
      {!r.loading && !r.error && !r.items.length && (
        <div className="lib-empty" data-testid="results-empty">
          <p>没有找到符合的题。</p>
          <p>换个词，或者去掉一些筛选。</p>
        </div>
      )}
      {r.items.length > 0 && (
        <div className="lib-questions" role="listbox" aria-label="搜索结果" ref={listRef} data-testid="result-list">
          {r.items.map((q) => (
            <QuestionRow
              key={q.id}
              q={q}
              active={q.id === active}
              open={q.id === openId}
              onOpen={onOpen}
              onFocusRow={(x) => setFocused(x.id)}
              onKeyDown={onKey}
              selected={selected.has(q.id)}
              onToggle={(x, shift) => onToggle(x.id, shift, ids)}
              onDetail={onDetail}
              showPaper
            />
          ))}
        </div>
      )}
      <div ref={endRef} />
      {r.capped && (
        <p className="lib-remark" data-testid="results-capped">
          结果很多，只显示了前 1000 条，请加筛选条件。
        </p>
      )}
      {r.more && (
        <button type="button" className="lc-secondary lib-more" onClick={r.loadMore} disabled={r.loadingMore} data-testid="results-more">
          {r.loadingMore ? '加载中…' : '加载更多'}
        </button>
      )}
    </div>
  );
}
