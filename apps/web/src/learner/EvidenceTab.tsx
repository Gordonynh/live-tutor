// 「我的学习 → 记录」 (docs/V10-ARCH.md §4.1, §4.5): the evidence, newest first, filtered by kind, topic or question;
// each row says which memory entries cite it. Deleting is real (one row, one question's rows, or a time range); the
// stats of the topics involved are recomputed on the server, so the other tabs reload when they are opened again.
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { Evidence, EvidenceDelete, EvidenceKind, MemoryEntry } from '@lt/contracts';
import { KIND_TEXT, errorText, evidenceText, learnersApi, timeText } from './api';

export interface EvidenceFilter {
  kind?: EvidenceKind | null;
  topic?: { id: string; name: string } | null;
  question?: number | null;
}

const PAGE = 50;
const RANGES: { key: string; text: string; body: (now: number) => EvidenceDelete }[] = [
  { key: 'hour', text: '最近 1 小时', body: (now) => ({ after: now - 3600 }) },
  { key: 'day', text: '最近 1 天', body: (now) => ({ after: now - 86400 }) },
  { key: 'week', text: '最近 7 天', body: (now) => ({ after: now - 7 * 86400 }) },
  { key: 'all', text: '全部', body: (now) => ({ before: now + 60 }) },
];

/** evidence id → the entries that cite it */
export function citedBy(entries: readonly MemoryEntry[]): Map<string, MemoryEntry[]> {
  const by = new Map<string, MemoryEntry[]>();
  for (const e of entries)
    for (const r of e.refs ?? [])
      if (r.kind === 'ev' && r.id) by.set(r.id, [...(by.get(r.id) ?? []), e]);
  return by;
}

export function EvidenceTab({ learner, filter, onFilter, onChanged }: { learner: string; filter: EvidenceFilter; onFilter: (f: EvidenceFilter) => void; onChanged?: () => void }) {
  const [items, setItems] = useState<Evidence[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [entries, setEntries] = useState<MemoryEntry[]>([]);
  const [error, setError] = useState('');
  const [asking, setAsking] = useState<string | null>(null);
  const [bulk, setBulk] = useState<{ text: string; body: EvidenceDelete } | null>(null);
  const [notice, setNotice] = useState('');

  const load = useCallback(
    async (cursor: string | null): Promise<void> => {
      setError('');
      try {
        const page = await learnersApi.evidence(learner, { kind: filter.kind, topic: filter.topic?.id, question: filter.question, cursor, limit: PAGE });
        setItems((old) => (cursor ? [...(old ?? []), ...page.items] : page.items));
        setNext(page.next ?? null);
      } catch (e) {
        setItems((old) => old ?? []);
        setError(errorText(e));
      }
    },
    [learner, filter.kind, filter.topic?.id, filter.question],
  );
  useEffect(() => {
    setItems(null);
    void load(null);
  }, [load]);
  useEffect(() => {
    learnersApi
      .entries(learner)
      .then(setEntries)
      .catch(() => setEntries([]));
  }, [learner]);
  const cites = useMemo(() => citedBy(entries), [entries]);

  const removeOne = async (id: string): Promise<void> => {
    setAsking(null);
    try {
      await learnersApi.removeEvidence(learner, id);
      setItems((l) => l?.filter((e) => e.id !== id) ?? l);
      setNotice('删掉了 1 条记录。');
      onChanged?.();
    } catch (e) {
      setError(errorText(e));
    }
  };
  const removeMany = async (body: EvidenceDelete): Promise<void> => {
    setBulk(null);
    try {
      const r = await learnersApi.removeEvidenceWhere(learner, body);
      setNotice(`删掉了 ${r.deleted} 条记录。`);
      onChanged?.();
      await load(null);
    } catch (e) {
      setError(errorText(e));
    }
  };

  const any = !!(filter.kind || filter.topic || filter.question != null);
  return (
    <div className="lr-tab" data-testid="tab-evidence">
      <div className="lr-tools">
        <label className="lr-filter">
          种类
          <select value={filter.kind ?? ''} onChange={(e) => onFilter({ ...filter, kind: (e.target.value || null) as EvidenceKind | null })} aria-label="按种类筛选">
            <option value="">全部</option>
            {(Object.keys(KIND_TEXT) as EvidenceKind[]).map((k) => (
              <option key={k} value={k}>
                {KIND_TEXT[k]}
              </option>
            ))}
          </select>
        </label>
        {filter.topic && (
          <span className="lr-chip">
            考点：{filter.topic.name}
            <button type="button" aria-label="去掉考点筛选" onClick={() => onFilter({ ...filter, topic: null })}>
              ×
            </button>
          </span>
        )}
        {filter.question != null && (
          <span className="lr-chip">
            题 #{filter.question}
            <button type="button" aria-label="去掉题目筛选" onClick={() => onFilter({ ...filter, question: null })}>
              ×
            </button>
          </span>
        )}
        <span className="lr-grow" />
        {filter.question != null && (
          <button type="button" className="lib-link danger" onClick={() => setBulk({ text: `题 #${filter.question} 的全部记录`, body: { question_id: filter.question } })}>
            删除这道题的全部记录
          </button>
        )}
        <label className="lr-filter">
          按时间删除
          <select
            value=""
            aria-label="按时间删除"
            onChange={(e) => {
              const r = RANGES.find((x) => x.key === e.target.value);
              if (r) setBulk({ text: `${r.text}的全部记录`, body: r.body(Date.now() / 1000) });
            }}
          >
            <option value="">选择…</option>
            {RANGES.map((r) => (
              <option key={r.key} value={r.key}>
                {r.text}
              </option>
            ))}
          </select>
        </label>
      </div>
      {notice && (
        <p className="lib-remark" role="status">
          {notice}
        </p>
      )}
      {error && <p className="lib-error">{error}</p>}
      {items === null ? (
        <p className="lib-remark">加载中…</p>
      ) : items.length === 0 ? (
        <p className="lr-empty">{any ? '没有符合条件的记录。' : '还没有记录。听课、提问、答检查题和课末自评会记在这里，只存在这台电脑上。'}</p>
      ) : (
        <ul className="lr-list">
          {items.map((e) => {
            const by = cites.get(e.id) ?? [];
            return (
              <li key={e.id} className="lr-ev" data-evidence={e.id} data-kind={e.kind}>
                <span className="lr-ev-time">{timeText(e.ts)}</span>
                <span className={`lr-kind ${e.kind}`}>{KIND_TEXT[e.kind]}</span>
                <span className="lr-ev-text">
                  {evidenceText(e)}
                  {e.question_id != null && (
                    <button type="button" className="lib-link lr-q" onClick={() => onFilter({ ...filter, question: e.question_id })} title="只看这道题的记录">
                      题 #{e.question_id}
                    </button>
                  )}
                  {by.length > 0 && (
                    <small className="lr-cited" title={by.map((x) => x.text).join('\n')}>
                      被 {by.length} 条记忆引用
                    </small>
                  )}
                </span>
                {asking === e.id ? (
                  <span className="lr-confirm">
                    <button type="button" className="lib-link danger" onClick={() => void removeOne(e.id)}>
                      确定删除
                    </button>
                    <button type="button" className="lib-link" onClick={() => setAsking(null)}>
                      取消
                    </button>
                  </span>
                ) : (
                  <button type="button" className="lib-link" onClick={() => setAsking(e.id)} aria-label="删除这条记录" data-testid="evidence-delete">
                    删除
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {next && (
        <button type="button" className="lc-secondary lib-more" onClick={() => void load(next)}>
          更多
        </button>
      )}
      {bulk && (
        <div className="modal-scrim" onPointerDown={(ev) => ev.target === ev.currentTarget && setBulk(null)}>
          <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="lr-bulk-h">
            <h2 id="lr-bulk-h">删除{bulk.text}？</h2>
            <p>删除后不能恢复，相关考点的掌握度会重新计算。</p>
            <div className="modal-actions">
              <button type="button" onClick={() => setBulk(null)}>
                取消
              </button>
              <button type="button" className="danger" onClick={() => void removeMany(bulk.body)}>
                删除
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
