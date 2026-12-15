// 「我的学习 → 记忆」 (docs/V10-ARCH.md §4.3, §4.5): the memory entries in their four sections, each with its source
// badge and its citations as superscripts (a click lists what is cited). The learner can write an entry, change the
// text or section of any (a changed entry becomes the learner's own), hide a rule entry (it stays hidden across
// refreshes) and delete the others. Hidden entries are listed folded, with 「恢复」.
//
// v1.0a: 「现在整理」 (the model pass, §6) is shown disabled with its reason; the run, its estimate and the
// 「依据已删」 choice of an orphan entry come with v1.0b. `EntryRow` keeps a place for both: the header's `consolidate`
// slot and the row's `status` (an orphan row gets the class `orphan` and, for now, only a remark).
import { useEffect, useState, type FormEvent } from 'react';
import type { ConsolidateEstimate, EntrySection, MemoryEntry } from '@lt/contracts';
import { ENTRY_TEXT_MAX } from '@lt/contracts';
import { SECTIONS, SECTION_TEXT, SOURCE_TEXT, errorText, learnersApi, missing } from './api';

/** Why 「现在整理」 cannot run (v1.0a: never; the reason the estimate gives when there is one). */
export function consolidateReason(est: ConsolidateEstimate | null): string {
  switch (est?.reason) {
    case 'no_model':
      return '需要在设置里配一个模型。';
    case 'no_new_evidence':
      return '上次整理以后没有新的记录。';
    case 'budget':
      return '今天的整理花费到上限了。';
    case 'running':
      return '正在整理。';
    case 'paused':
      return '「暂停记录」开着。';
    case 'lesson_open':
      return '正在上课，课后再整理。';
    default:
      return '模型整理还没有开放；统计生成的条目照常更新。';
  }
}

/** Entries of one section: active and orphan first (newest first), hidden apart. */
export function bySection(list: readonly MemoryEntry[]): Record<EntrySection, { shown: MemoryEntry[]; hidden: MemoryEntry[] }> {
  const out = Object.fromEntries(SECTIONS.map((s) => [s, { shown: [] as MemoryEntry[], hidden: [] as MemoryEntry[] }])) as Record<EntrySection, { shown: MemoryEntry[]; hidden: MemoryEntry[] }>;
  for (const e of [...list].sort((a, b) => b.created_at - a.created_at)) (e.status === 'hidden' ? out[e.section].hidden : out[e.section].shown).push(e);
  return out;
}

export function MemoryTab({ learner }: { learner: string }) {
  const [entries, setEntries] = useState<MemoryEntry[] | null>(null);
  const [est, setEst] = useState<ConsolidateEstimate | null>(null);
  const [error, setError] = useState('');
  /** the tutor has no entries routes yet (they come with the model pass): the tab says so instead of failing */
  const [noApi, setNoApi] = useState(false);
  const [section, setSection] = useState<EntrySection>('style');
  const [draft, setDraft] = useState('');
  useEffect(() => {
    let dead = false;
    learnersApi
      .entries(learner)
      .then((l) => !dead && setEntries(l))
      .catch((e) => {
        if (dead) return;
        setEntries([]);
        if (missing(e)) setNoApi(true);
        else setError(errorText(e));
      });
    learnersApi
      .estimate(learner)
      .then((e) => !dead && setEst(e))
      .catch((e) => !dead && !missing(e) && setEst(null));
    return () => {
      dead = true;
    };
  }, [learner]);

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
        <p className="lib-remark lr-grow">每条记忆都写着依据；点上标看引用的记录。改过的条目算你自己写的，以后不会被自动改动。</p>
        <span className="lr-consolidate">
          <button type="button" className="lc-secondary" disabled aria-describedby="lr-cons-why" data-testid="consolidate">
            现在整理
          </button>
          <small id="lr-cons-why" className="lr-why">
            {consolidateReason(est)}
          </small>
        </span>
      </div>
      {noApi && <p className="lr-empty">讲题服务还没有提供记忆条目；考点和记录照常可用。</p>}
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
}

export function EntryRow({ entry, onSave, onHide, onDelete }: EntryRowProps) {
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
            <button type="button" className="lr-ref" aria-expanded={open === i} onClick={() => setOpen((o) => (o === i ? null : i))} title="看依据">
              {i + 1}
            </button>
          </sup>
        ))}
        {entry.status === 'orphan' && <small className="lr-why">依据已删</small>}
      </span>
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
        {entry.source === 'rule' ? (
          <button type="button" className="lib-link" onClick={() => void onHide()}>
            隐藏
          </button>
        ) : (
          <button type="button" className="lib-link danger" onClick={() => void onDelete()}>
            删除
          </button>
        )}
      </span>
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
