// 「出一组题」 (WP14-4, docs/V14-ARCH.md §1.3, §5.1, §7.2; drawn after DeepTutor's QuizConfigPanel, rebuilt in our
// components): where the questions come from — a topic in the student's words, a topic of the library's topic tree,
// or library questions to mimic (a paper's first questions without figures, or one question) — how many (1–10,
// default 5; mimic: one per reference question), which types (none ticked = the planner chooses) and the difficulty.
// 「开始出题」 makes a practice session and starts its first turn (`createPracticeSession`), then the page opens the
// session (`/?s=`). No PDF upload (papers come in through the library's import). Without a chat model the dialog
// says so and cannot start.
import { useEffect, useRef, useState } from 'react';
import type { PracticeDifficulty, PracticeQType, PracticeRequest, TopicNode } from '@lt/contracts';
import { AgentFailed, createPracticeSession, type PracticeStarted } from '../agent/api';
import { COUNT_MAX, COUNT_MIN, DIFFICULTY_LABEL, QTYPE_LABEL, QUIZ_QUESTION_TYPES, emptyForm, practiceSessionTitle, requestOfForm, type PracticeForm } from '../agent/practice';
import { topicOptions } from './Filters';

export interface PracticeDialogProps {
  /** the form as it opens (the mimic entries fill `source`, `questionIds` / `paperId`) */
  initial?: Partial<PracticeForm>;
  /** what is mimicked, in words (「某卷」, 「某卷 · 第 9 题」) */
  mimicLabel?: string;
  /** the topic tree for 「考点」; null = none */
  topics: readonly TopicNode[] | null;
  /** a chat model (`answerer`) is configured */
  ready: boolean;
  onClose: () => void;
  onStarted: (s: PracticeStarted) => void;
  /** starts the session (tests replace it) */
  start?: (req: PracticeRequest, title: string) => Promise<PracticeStarted>;
}

/** The name of topic `id` in the tree (「等差数列」), or ''. */
export function topicName(roots: readonly TopicNode[] | null | undefined, id: string): string {
  const walk = (ns: readonly TopicNode[]): string => {
    for (const n of ns) {
      if (n.id === id) return n.name;
      const hit = walk(n.children ?? []);
      if (hit) return hit;
    }
    return '';
  };
  return id ? walk(roots ?? []) : '';
}

export const NOT_READY_TEXT = '先去模型设置接上一个模型，才能出题。';

const SOURCES: { key: PracticeForm['source']; label: string }[] = [
  { key: 'topic', label: '主题' },
  { key: 'point', label: '考点' },
  { key: 'mimic', label: '仿题' },
];

export function PracticeDialog({ initial, mimicLabel, topics, ready, onClose, onStarted, start = createPracticeSession }: PracticeDialogProps) {
  const [f, setF] = useState<PracticeForm>(() => emptyForm(initial));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const firstRef = useRef<HTMLInputElement | HTMLSelectElement | null>(null);
  const canMimic = !!initial?.paperId || !!initial?.questionIds?.length;
  const opts = topicOptions(topics);
  const set = (patch: Partial<PracticeForm>): void => {
    setError('');
    setF((cur) => ({ ...cur, ...patch }));
  };
  useEffect(() => firstRef.current?.focus(), [f.source]);

  const submit = async (): Promise<void> => {
    if (busy || !ready) return;
    const r = requestOfForm(f);
    if ('error' in r) return setError(r.error);
    setBusy(true);
    setError('');
    try {
      onStarted(await start(r.request, practiceSessionTitle(r.request)));
    } catch (e) {
      setError(e instanceof AgentFailed || e instanceof Error ? e.message || '没有开始出题，稍后再试。' : '没有开始出题，稍后再试。');
      setBusy(false);
    }
  };

  const toggleType = (t: PracticeQType, on: boolean): void => set({ types: on ? [...f.types, t] : f.types.filter((x) => x !== t) });

  return (
    <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && !busy && onClose()} onKeyDown={(e) => e.key === 'Escape' && !busy && onClose()}>
      <form
        className="modal lib-prep practice-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="lib-practice-h"
        data-testid="practice-dialog"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h2 id="lib-practice-h">出一组题</h2>
        <div className="lib-view-switch pd-source" role="radiogroup" aria-label="从哪里出题">
          {SOURCES.map((s) => (
            <button
              key={s.key}
              type="button"
              role="radio"
              aria-checked={f.source === s.key}
              aria-pressed={f.source === s.key}
              disabled={busy || (s.key === 'mimic' && !canMimic)}
              title={s.key === 'mimic' && !canMimic ? '在卷视图点「仿这份卷出题」，或在题目详情里点「出几道类似的题」' : undefined}
              onClick={() => set({ source: s.key })}
              data-testid={`pd-source-${s.key}`}
            >
              {s.label}
            </button>
          ))}
        </div>

        {f.source === 'topic' && (
          <label className="pd-row">
            主题
            <input
              ref={(el) => {
                firstRef.current = el;
              }}
              value={f.topic}
              maxLength={200}
              disabled={busy}
              onChange={(e) => set({ topic: e.target.value })}
              placeholder="比如：等差数列求和、二次函数的最值"
              data-testid="pd-topic"
            />
          </label>
        )}
        {f.source === 'point' && (
          <label className="pd-row">
            考点
            <select
              ref={(el) => {
                firstRef.current = el;
              }}
              value={f.topicId}
              disabled={busy || !opts.length}
              onChange={(e) => {
                set({ topicId: e.target.value, topicName: topicName(topics, e.target.value) });
              }}
              data-testid="pd-point"
            >
              <option value="">{opts.length ? '选一个考点…' : '没有考点树'}</option>
              {opts.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {f.source === 'mimic' && (
          <p className="pd-row lib-prep-remark" data-testid="pd-mimic">
            仿：{mimicLabel || (f.paperId ? '这份卷' : `${f.questionIds.length} 道题`)}
            {f.paperId ? '（取前 10 道没有图的题，每道仿一道）' : '（每道仿一道，改数、改情境，考点和难度不变）'}
          </p>
        )}

        {f.source !== 'mimic' && (
          <label className="pd-row">
            题数
            <input
              type="number"
              min={COUNT_MIN}
              max={COUNT_MAX}
              value={f.count}
              disabled={busy}
              onChange={(e) => set({ count: Number(e.target.value) })}
              data-testid="pd-count"
            />
          </label>
        )}

        <fieldset className="pd-row pd-types" disabled={busy}>
          <legend>题型（不选 = 老师来定）</legend>
          {QUIZ_QUESTION_TYPES.map((t) => (
            <label key={t} className="lib-check">
              <input type="checkbox" checked={f.types.includes(t)} onChange={(e) => toggleType(t, e.target.checked)} data-testid={`pd-type-${t}`} />
              {QTYPE_LABEL[t]}
            </label>
          ))}
        </fieldset>

        <label className="pd-row">
          难度
          <select value={f.difficulty ?? ''} disabled={busy} onChange={(e) => set({ difficulty: (e.target.value || null) as PracticeDifficulty | null })} data-testid="pd-difficulty">
            <option value="">不限</option>
            {(Object.keys(DIFFICULTY_LABEL) as PracticeDifficulty[]).map((d) => (
              <option key={d} value={d}>
                {DIFFICULTY_LABEL[d]}
              </option>
            ))}
          </select>
        </label>

        {!ready && (
          <p className="lib-prep-warn" role="alert" data-testid="pd-not-ready">
            {NOT_READY_TEXT}
            <a className="settings-link" href="/settings">
              去模型设置
            </a>
          </p>
        )}
        {error && (
          <p className="lib-error" role="alert" data-testid="pd-error">
            {error}
          </p>
        )}
        <div className="modal-actions">
          <button type="button" onClick={onClose} disabled={busy} data-testid="pd-cancel">
            取消
          </button>
          <button type="submit" className="primary" disabled={!ready || busy} data-testid="pd-start">
            {busy ? '正在开始…' : '开始出题'}
          </button>
        </div>
      </form>
    </div>
  );
}
