// 「我的学习 → 考点」 (docs/V10-ARCH.md §4.2, §4.5): one row per topic with its mastery bar, 「依据 n 条」 (「还说不准」
// below 3), the next review and the state; a row opens the evidence counted for it (the 「记录」 tab filtered by topic).
import { useEffect, useState } from 'react';
import type { Subject, TopicStat } from '@lt/contracts';
import { SUBJECT_TEXT } from '../library/api';
import { STATE_TEXT, basisText, dueText, errorText, learnersApi } from './api';

/** Weak and due first, then by name. */
export function sortTopics(list: readonly TopicStat[]): TopicStat[] {
  const rank = { weak: 0, maybe_weak: 1, due: 2, ok: 3, mastered: 4 } as const;
  return [...list].sort((a, b) => rank[a.state] - rank[b.state] || a.name.localeCompare(b.name, 'zh'));
}

export function TopicsTab({ learner, onEvidence }: { learner: string; onEvidence: (topic: TopicStat) => void }) {
  const [topics, setTopics] = useState<TopicStat[] | null>(null);
  const [subject, setSubject] = useState<Subject | ''>('');
  const [error, setError] = useState('');
  useEffect(() => {
    let dead = false;
    setError('');
    learnersApi
      .topics(learner, subject || null)
      .then((t) => !dead && setTopics(sortTopics(t)))
      .catch((e) => {
        if (dead) return;
        setTopics([]);
        setError(errorText(e));
      });
    return () => {
      dead = true;
    };
  }, [learner, subject]);

  const subjects = [...new Set((topics ?? []).map((t) => t.subject).filter((s): s is Subject => !!s))];
  return (
    <div className="lr-tab" data-testid="tab-topics">
      {(subjects.length > 1 || subject) && (
        <label className="lr-filter">
          学科
          <select value={subject} onChange={(e) => setSubject(e.target.value as Subject | '')}>
            <option value="">全部</option>
            {(Object.keys(SUBJECT_TEXT) as Subject[]).map((s) => (
              <option key={s} value={s}>
                {SUBJECT_TEXT[s]}
              </option>
            ))}
          </select>
        </label>
      )}
      {error && <p className="lib-error">{error}</p>}
      {topics === null ? (
        <p className="lib-remark">加载中…</p>
      ) : topics.length === 0 ? (
        <p className="lr-empty">还没有考点。听完题库里的题、答检查题或者课末自评以后，这里按考点列出掌握情况。</p>
      ) : (
        <table className="lr-table">
          <thead>
            <tr>
              <th>考点</th>
              <th>掌握度</th>
              <th>根据</th>
              <th>下次复习</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {topics.map((t) => (
              <tr key={t.topic_id} data-topic={t.topic_id}>
                <td>
                  <button type="button" className="lib-link lr-topic" onClick={() => onEvidence(t)} title="看计入这个考点的记录">
                    {t.name}
                  </button>{' '}
                  <a className="lib-link lr-learn" href={`/learn?topic=${encodeURIComponent(t.topic_id)}`} data-testid="topic-learn">
                    带我学这个考点
                  </a>
                </td>
                <td>
                  <Mastery value={t.mastery ?? null} />
                </td>
                <td className="lr-basis">{basisText(t.graded)}</td>
                <td>{dueText(t.due_at)}</td>
                <td>
                  <span className={`lr-state ${t.state}`}>{STATE_TEXT[t.state]}</span>
                  {t.state === 'maybe_weak' && <small className="lr-why">只有提问记录</small>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function Mastery({ value }: { value: number | null }) {
  if (value === null) return <span className="lr-muted">—</span>;
  const pct = Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <span className="lr-mastery" title={`掌握度 ${pct}%`}>
      <span className="lib-progress">
        <span style={{ width: `${pct}%` }} />
      </span>
      <span className="lr-pct">{pct}%</span>
    </span>
  );
}
