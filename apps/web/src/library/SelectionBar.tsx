// Multi-select of questions and the action bar that floats up at the bottom while some are selected (docs/V09-ARCH.md
// §7.3): 「备课 n 道（预计 ¥x，其中 k 道直接复用）」, 「移出队列」, 「重新备课」, 「清除」. The estimate is asked of the
// server for the selected ids (`POST /prep/estimate`, debounced); the bar works without it (the backend may not have
// the queue yet) and says 「备课 n 题」.
// 「加标签」 of the design is not here: tags are added one question at a time in the details drawer.
import { useCallback, useEffect, useRef, useState } from 'react';
import type { PrepEstimate } from '@lt/contracts';
import { libraryApi } from './api';
import { costText } from './search';

export const MAX_PREP_IDS = 2000;

export interface Selection {
  ids: ReadonlySet<number>;
  /** click on a checkbox / X; `shift` extends from the last toggled row over `order` */
  toggle: (id: number, shift: boolean, order: readonly number[]) => void;
  /** ⌘/Ctrl+A: these ids (the visible ones) */
  selectAll: (ids: readonly number[]) => void;
  clear: () => void;
}

/** The selection of the question rows on the page; rows that left the list are dropped by `prune`. */
export function useSelection(): Selection & { prune: (keep: readonly number[]) => void } {
  const [ids, setIds] = useState<ReadonlySet<number>>(() => new Set());
  const anchor = useRef<number | null>(null);
  const toggle = useCallback((id: number, shift: boolean, order: readonly number[]): void => {
    const a = anchor.current; // read now: the updater may run after the anchor moved on
    setIds((cur) => {
      const next = new Set(cur);
      if (shift && a != null && a !== id && order.includes(a) && order.includes(id)) {
        const [i, j] = [order.indexOf(a), order.indexOf(id)].sort((x, y) => x - y) as [number, number];
        const on = !cur.has(id);
        for (const x of order.slice(i, j + 1)) on ? next.add(x) : next.delete(x);
      } else if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    anchor.current = id;
  }, []);
  const selectAll = useCallback((all: readonly number[]): void => setIds(new Set(all)), []);
  const clear = useCallback((): void => {
    anchor.current = null;
    setIds((cur) => (cur.size ? new Set() : cur));
  }, []);
  const prune = useCallback((keep: readonly number[]): void => {
    const k = new Set(keep);
    setIds((cur) => (!cur.size || [...cur].every((x) => k.has(x)) ? cur : new Set([...cur].filter((x) => k.has(x)))));
  }, []);
  return { ids, toggle, selectAll, clear, prune };
}

export interface SelectionBarProps {
  ids: readonly number[];
  /** open the batch dialog (`force`: redo even lessons that exist) */
  onPrep: (force: boolean) => void;
  /** take the selected out of the queue */
  onCancel: () => void;
  onClear: () => void;
}

type Est = { state: 'loading' } | { state: 'ok'; est: PrepEstimate } | { state: 'none' };

export function SelectionBar({ ids, onPrep, onCancel, onClear }: SelectionBarProps) {
  const [est, setEst] = useState<Est>({ state: 'loading' });
  const key = ids.join(',');
  useEffect(() => {
    if (!ids.length || ids.length > MAX_PREP_IDS) return setEst({ state: 'none' });
    setEst({ state: 'loading' });
    let dead = false;
    const timer = setTimeout(() => {
      libraryApi
        .estimate({ question_ids: [...ids], only_missing: true })
        .then((e) => !dead && setEst({ state: 'ok', est: e }))
        .catch(() => !dead && setEst({ state: 'none' }));
    }, 250);
    return () => {
      dead = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` stands for the ids
  }, [key]);

  if (!ids.length) return null;
  const n = ids.length;
  const e = est.state === 'ok' ? est.est : null;
  const tooMany = n > MAX_PREP_IDS;
  const nothing = !!e && e.to_prep === 0;
  const detail = e && e.to_prep > 0 ? `（预计 ${costText(e.total)}${e.reused ? `，其中 ${e.reused} 道直接复用` : ''}）` : nothing ? '（都已备好或在队列里）' : '';
  return (
    <div className="lib-selbar" role="toolbar" aria-label="批量操作" data-testid="selection-bar">
      <span className="lib-sel-n" data-testid="sel-count">
        已选 {n} 题
      </span>
      <button type="button" className="lc-primary" disabled={tooMany || nothing} onClick={() => onPrep(false)} data-testid="sel-prep" title="快捷键 B">
        {e ? `备课 ${e.to_prep} 道` : `备课 ${n} 题`}
        {detail && <span className="lib-sel-est" data-testid="sel-est">{detail}</span>}
      </button>
      <button type="button" className="lc-secondary" onClick={onCancel} data-testid="sel-cancel">
        移出队列
      </button>
      <button type="button" className="lc-secondary" disabled={tooMany} onClick={() => onPrep(true)} data-testid="sel-redo" title="已经有课的也重新备">
        重新备课
      </button>
      <button type="button" className="lib-link" onClick={onClear} data-testid="sel-clear">
        清除
      </button>
      {tooMany && <span className="lib-sel-warn">一次最多备 {MAX_PREP_IDS} 题</span>}
    </div>
  );
}
