// 「我的学习 → 记忆」 (docs/V10-ARCH.md §4.3, §4.5, §6): the memory entries in their four sections, each with its
// source badge and its citations as superscripts (a click lists what is cited). The learner can write an entry, change
// the text or section of any (a changed entry becomes the learner's own), hide a rule or model entry (it stays hidden
// across refreshes, 「恢复」 brings it back) and delete the others.
//
// v1.0b (docs/handoff/V10-C.md §2): 「现在整理」 asks for the estimate (allowed, or disabled with the server's reason),
// starts one run, polls `/runs` until it is done / failed / cancelled (「取消」 while it runs) and reloads the entries;
// an entry whose evidence was deleted (`orphan`, 「依据已删」) offers 「保留」 (it becomes the learner's own) and 「删除」.
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import type { ConsolidateEstimate, ConsolidateRun, EntrySection, MemoryEntry } from '@lt/contracts';
import { ENTRY_TEXT_MAX } from '@lt/contracts';
import { costText } from '../library/search';
import { SECTIONS, SECTION_TEXT, SOURCE_TEXT, errorText, learnersApi, missing } from './api';

/** Why 「现在整理」 cannot run: the estimate's reason (docs/handoff/V10-C.md §2); null = the tutor has no such route. */
export function consolidateReason(est: ConsolidateEstimate | null): string {
  switch (est?.reason) {
    case 'no_model':
      return '先去模型设置接上一个模型。';
    case 'no_new_evidence':
      return '上次整理以后没有新的记录。';
    case 'budget':
      return '今天的整理花费到上限了。';
    case 'running':
      return '已经有一次整理在进行。';
    case 'paused':
      return '正在暂停记录，不整理。';
    case 'lesson_open':
      return '正在上课，下课后再整理。';
    case undefined:
    case null:
      return est ? '' : '自动整理还没开放；统计出的条目照常更新。';
    default:
      return '现在不能整理。';
  }
}

/** What the button's caption says when it can run: how much is new and what one call costs. */
export function estimateText(est: ConsolidateEstimate): string {
  return `有 ${est.new_evidence} 条新记录${est.cost ? `，约 ${costText(est.cost)}` : ''}`;
}

/** The line after a run ended (no reason codes on the page). */
export function runText(run: ConsolidateRun): string {
  if (run.status === 'done') return run.ops?.length ? `整理好了：${run.ops.length} 处改动。` : '整理好了：这次没有要改的。';
  if (run.status === 'cancelled') return '已取消，记忆没有改动。';
  return '这次整理没有成功，记忆没有改动。';
}

const ended = (r: ConsolidateRun): boolean => r.status === 'done' || r.status === 'failed' || r.status === 'cancelled';
export const POLL_MS = 1500;

/** Entries of one section: active and orphan first (newest first), hidden apart. */
export function bySection(list: readonly MemoryEntry[]): Record<EntrySection, { shown: MemoryEntry[]; hidden: MemoryEntry[] }> {
  const out = Object.fromEntries(SECTIONS.map((s) => [s, { shown: [] as MemoryEntry[], hidden: [] as MemoryEntry[] }])) as Record<EntrySection, { shown: MemoryEntry[]; hidden: MemoryEntry[] }>;
  for (const e of [...list].sort((a, b) => b.created_at - a.created_at)) (e.status === 'hidden' ? out[e.section].hidden : out[e.section].shown).push(e);
  return out;
}

export function MemoryTab({ learner, pollMs = POLL_MS }: { learner: string; pollMs?: number }) {
  const [entries, setEntries] = useState<MemoryEntry[] | null>(null);
  const [est, setEst] = useState<ConsolidateEstimate | null>(null);
  const [run, setRun] = useState<ConsolidateRun | null>(null);
  const [runRemark, setRunRemark] = useState('');
  const [error, setError] = useState('');
  /** the tutor has no entries routes yet (they come with the model pass): the tab says so instead of failing */
  const [noApi, setNoApi] = useState(false);
  const [section, setSection] = useState<EntrySection>('style');
  const [draft, setDraft] = useState('');
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const loadEntries = useCallback(
    (): Promise<void> =>
      learnersApi
        .entries(learner)
        .then((l) => void (alive.current && setEntries(l)))
        .catch((e) => {
          if (!alive.current) return;
          setEntries((l) => l ?? []);
          if (missing(e)) setNoApi(true);
          else setError(errorText(e));
        }),
    [learner],
  );
  const loadEstimate = useCallback(
    (): Promise<ConsolidateEstimate | null> =>
      learnersApi
        .estimate(learner)
        .then((e) => {
          if (alive.current) setEst(e);
          return e;
        })
        .catch(() => {
          if (alive.current) setEst(null);
          return null;
        }),
    [learner],
  );

  useEffect(() => {
    setEntries(null);
    setRun(null);
    setRunRemark('');
    void loadEntries();
    void loadEstimate().then((e) => {
      // a run started elsewhere (another tab, the automatic one): follow it
      if (e?.reason !== 'running') return;
      learnersApi
        .runs(learner)
        .then((l) => {
          const r = l.find((x) => !ended(x));
          if (r && alive.current) setRun(r);
        })
        .catch(() => {});
    });
  }, [learner, loadEntries, loadEstimate]);

  // poll the running run until it ends, then reload the entries and the estimate
  const runId = run && !ended(run) ? run.id : null;
  useEffect(() => {
    if (!runId) return;
    let dead = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = (): void => {
      learnersApi
        .runs(learner)
        .then((l) => {
          if (dead) return;
          const r = l.find((x) => x.id === runId);
          if (r && ended(r)) {
            setRun(r);
            setRunRemark(runText(r));
            void loadEntries();
            void loadEstimate();
          } else timer = setTimeout(tick, pollMs);
        })
        .catch(() => {
          if (!dead) timer = setTimeout(tick, pollMs);
        });
    };
    timer = setTimeout(tick, pollMs);
    return () => {
      dead = true;
      if (timer) clearTimeout(timer);
    };
  }, [runId, learner, pollMs, loadEntries, loadEstimate]);

  const startRun = (): void => {
    setError('');
    setRunRemark('');
    learnersApi
      .consolidate(learner)
      .then((r) => alive.current && setRun(r))
      .catch((e) => {
        if (!alive.current) return;
        setError(errorText(e));
        void loadEstimate();
      });
  };
  const cancelRun = (): void => {
    if (!runId) return;
    learnersApi
      .cancelRun(learner, runId)
      .then((r) => {
        if (!alive.current) return;
        setRun(r);
        if (ended(r)) {
          setRunRemark(runText(r));
          void loadEstimate();
        }
      })
      .catch((e) => alive.current && setError(errorText(e)));
  };

  const put = (e: MemoryEntry): void => setEntries((l) => (l ? (l.some((x) => x.id === e.id) ? l.map((x) => (x.id === e.id ? e : x)) : [e, ...l]) : [e]));
  const act = async (fn: () => Promise<void>): Promise<void> => {
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(errorText(e));
    }
  };
  const add = (ev: FormEvent): void => {
    ev.preventDefault();
    const text = draft.trim();
    if (!text) return;
    void act(async () => {
      put(await learnersApi.addEntry(learner, { section, text }));
      setDraft('');
    });
  };

  const groups = bySection(entries ?? []);
  return (
    <div className="lr-tab" data-testid="tab-memory">
      <div className="lr-tools">
        <p className="lib-remark lr-grow">每条记忆都写着来源；点上标看引用的记录。改过的条目算你自己写的，以后不会被自动改动。</p>
        <span className="lr-consolidate">
          {runId ? (
            <span className="lr-running" data-testid="consolidate-running">
              <span className="lib-remark">正在整理…</span>
              <button type="button" className="lc-secondary" onClick={cancelRun} data-testid="consolidate-cancel">
                取消
              </button>
            </span>
          ) : (
            <button type="button" className="lc-secondary" disabled={!est?.allowed} onClick={startRun} aria-describedby="lr-cons-why" data-testid="consolidate">
              现在整理
            </button>
          )}
          <small id="lr-cons-why" className="lr-why" data-testid="consolidate-why">
            {runRemark || (runId ? '整理在后台进行，可以离开这一页。' : est?.allowed ? estimateText(est) : consolidateReason(est))}
          </small>
        </span>
      </div>
      {noApi && <p className="lr-empty">后台版本太旧，还没有记忆条目；考点和记录照常可用。</p>}
      {!noApi && (
      <form className="lr-add" onSubmit={add}>
        <select value={section} onChange={(e) => setSection(e.target.value as EntrySection)} aria-label="小节">
          {SECTIONS.map((s) => (
            <option key={s} value={s}>
              {SECTION_TEXT[s]}
            </option>
          ))}
        </select>
        <input value={draft} maxLength={ENTRY_TEXT_MAX} onChange={(e) => setDraft(e.target.value)} placeholder="写一条关于自己的，例如「我想先听思路再算」" aria-label="新的记忆" />
        <button type="submit" className="lc-primary" disabled={!draft.trim()}>
          添加
        </button>
      </form>
      )}
      {error && <p className="lib-error">{error}</p>}
      {noApi ? null : entries === null ? (
        <p className="lib-remark">加载中…</p>
      ) : (
        SECTIONS.map((s) => (
          <section key={s} className="lr-section" data-section={s}>
            <h3>{SECTION_TEXT[s]}</h3>
            {groups[s].shown.length === 0 && <p className="lr-empty small">还没有。</p>}
            <ul className="lr-list">
              {groups[s].shown.map((e) => (
                <EntryRow
                  key={e.id}
                  entry={e}
                  onSave={(text, sec) => act(async () => put(await learnersApi.patchEntry(learner, e.id, { text, section: sec })))}
                  onHide={() => act(async () => put(await learnersApi.patchEntry(learner, e.id, { status: 'hidden' })))}
                  onKeep={() => act(async () => put(await learnersApi.patchEntry(learner, e.id, { status: 'active' })))}
                  onDelete={() =>
                    act(async () => {
                      await learnersApi.removeEntry(learner, e.id);
                      setEntries((l) => l?.filter((x) => x.id !== e.id) ?? l);
                    })
                  }
                />
              ))}
            </ul>
            {groups[s].hidden.length > 0 && (
              <details className="lr-hidden">
                <summary>已隐藏 {groups[s].hidden.length} 条</summary>
                <ul className="lr-list">
                  {groups[s].hidden.map((e) => (
                    <li key={e.id} className="lr-entry hidden">
                      <span className="lr-entry-text">{e.text}</span>
                      <button type="button" className="lib-link" onClick={() => void act(async () => put(await learnersApi.patchEntry(learner, e.id, { status: 'active' })))}>
                        恢复
                      </button>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
        ))
      )}
    </div>
  );
}

export interface EntryRowProps {
  entry: MemoryEntry;
  onSave: (text: string, section: EntrySection) => Promise<void>;
  onHide: () => Promise<void>;
  onDelete: () => Promise<void>;
  /** 「依据已删」 → 「保留」: the entry becomes the learner's own (PATCH status active) */
  onKeep?: () => Promise<void>;
}

export function EntryRow({ entry, onSave, onHide, onDelete, onKeep }: EntryRowProps) {
  const [open, setOpen] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(entry.text);
  const [section, setSection] = useState<EntrySection>(entry.section);
  const refs = entry.refs ?? [];
  const save = (ev: FormEvent): void => {
    ev.preventDefault();
    const t = text.trim();
    if (!t) return;
    void onSave(t, section).then(() => setEditing(false));
  };
  if (editing)
    return (
      <li className="lr-entry editing">
        <form className="lr-add" onSubmit={save}>
          <select value={section} onChange={(e) => setSection(e.target.value as EntrySection)} aria-label="小节">
            {SECTIONS.map((s) => (
              <option key={s} value={s}>
                {SECTION_TEXT[s]}
              </option>
            ))}
          </select>
          <input value={text} maxLength={ENTRY_TEXT_MAX} autoFocus onChange={(e) => setText(e.target.value)} aria-label="记忆内容" />
          <button type="submit" className="lc-primary" disabled={!text.trim()}>
            保存
          </button>
          <button type="button" className="lc-secondary" onClick={() => setEditing(false)}>
            取消
          </button>
        </form>
      </li>
    );
  return (
    <li className={`lr-entry ${entry.status ?? 'active'}`} data-entry={entry.id} data-source={entry.source}>
      <span className={`lr-source ${entry.source}`}>{SOURCE_TEXT[entry.source]}</span>
      <span className="lr-entry-text">
        {entry.text}
        {refs.map((r, i) => (
          <sup key={i}>
            <button type="button" className="lr-ref" aria-expanded={open === i} onClick={() => setOpen((o) => (o === i ? null : i))} title="看来源">
              {i + 1}
            </button>
          </sup>
        ))}
      </span>
      {entry.status === 'orphan' ? (
        <span className="lr-actions lr-orphan" data-testid="orphan">
          <small className="lr-why">来源记录已删：留着就算你自己写的</small>
          <button type="button" className="lib-link" onClick={() => void onKeep?.()}>
            保留
          </button>
          <button type="button" className="lib-link danger" onClick={() => void onDelete()}>
            删除
          </button>
        </span>
      ) : (
      <span className="lr-actions">
        <button
          type="button"
          className="lib-link"
          onClick={() => {
            setText(entry.text);
            setSection(entry.section);
            setEditing(true);
          }}
        >
          改
        </button>
        {entry.source !== 'user' && (
          <button type="button" className="lib-link" onClick={() => void onHide()}>
            隐藏
          </button>
        )}
        {entry.source !== 'rule' && (
          <button type="button" className="lib-link danger" onClick={() => void onDelete()}>
            删除
          </button>
        )}
      </span>
      )}
      {open !== null && refs[open] && (
        <div className="lr-refs">
          {refs.map((r, i) => (
            <p key={i} className={i === open ? 'on' : undefined}>
              <b>{i + 1}</b> {r.kind === 'user' ? '你自己写的' : r.label || r.id}
              {r.days_ago != null && <span className="lr-muted">（{r.days_ago === 0 ? '今天' : `${r.days_ago} 天前`}）</span>}
            </p>
          ))}
        </div>
      )}
    </li>
  );
}
