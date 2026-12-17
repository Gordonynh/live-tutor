// 「接着学」 on the chat home (docs/V10-ARCH.md §5.5): only once there is evidence, at most 4 rows: topics due for review
// (≤ 2), recommended questions (§5.4; the rest of the 4, ≤ 3), the last lesson not listened to the end (≤ 1). A
// recommendation opens like a library question (`/open`); one without a lesson says what preparing it would cost.
// Nothing is queued by this card.
//
// The card also applies the adjustments of §5.3 the overview reports (prefs.ts): a longer poll wait by itself, and it
// asks once whether to skip the read stanza from now on.
import { useEffect, useRef, useState } from 'react';
import type { Adjustment, Learner, LearnerOverview, Recommendation, RecentStudy, TopicStat } from '@lt/contracts';
import { costText } from '../library/search';
import { dueText, errorText, learnersApi, openQuestion } from './api';
import { adjustmentToAsk, autoAdjustments, savePrefs, setDeclined, withAdjustment } from './prefs';

export const HOME_ROWS = 4;

export type HomeRow =
  | { kind: 'due'; topic: TopicStat }
  | { kind: 'unfinished'; recent: RecentStudy }
  | { kind: 'rec'; rec: Recommendation };

/** The rows of the card, in the order of §5.5; empty without evidence. */
export function homeRows(overview: LearnerOverview | null, recs: readonly Recommendation[]): HomeRow[] {
  if (!overview || !(overview.counts?.evidence ?? 0)) return [];
  const due: HomeRow[] = (overview.due ?? []).slice(0, 2).map((topic) => ({ kind: 'due', topic }));
  const last = (overview.recent ?? []).find((r) => !r.finished && (r.question_id != null || r.lesson_id));
  const unfinished: HomeRow[] = last ? [{ kind: 'unfinished', recent: last }] : [];
  const room = Math.max(0, Math.min(3, HOME_ROWS - due.length - unfinished.length));
  const rec: HomeRow[] = recs.slice(0, room).map((r) => ({ kind: 'rec', rec: r }));
  return [...due, ...rec, ...unfinished];
}

export interface HomeCardProps {
  learner: Learner;
  /** the learner after an adjustment changed its preferences */
  onLearner: (l: Learner) => void;
  /** a question's chat session (after `/open`) */
  onSession: (sessionId: string) => void;
  /** the 「考点」 tab of 「我的学习」 */
  onTopics: () => void;
}

export function HomeCard({ learner, onLearner, onSession, onTopics }: HomeCardProps) {
  const [rows, setRows] = useState<HomeRow[]>([]);
  const [ask, setAsk] = useState<Adjustment | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState('');
  const lid = learner.id;
  const me = useRef(learner);
  me.current = learner;
  const changed = useRef(onLearner);
  changed.current = onLearner;
  useEffect(() => {
    let dead = false;
    Promise.all([learnersApi.overview(lid), learnersApi.recommend(lid, 3).catch(() => [] as Recommendation[])])
      .then(([o, r]) => {
        if (dead) return;
        setRows(homeRows(o, r));
        setAsk(adjustmentToAsk(me.current, o.adjustments));
        const auto = autoAdjustments(me.current, o.adjustments);
        if (auto)
          savePrefs(me.current, auto)
            .then((l) => changed.current(l))
            .catch(() => {}); // tried again next time
      })
      .catch(() => !dead && setRows([]));
    return () => {
      dead = true;
    };
  }, [lid]);
  if (!rows.length && !ask) return null;

  const answer = (yes: boolean): void => {
    const a = ask!;
    setAsk(null);
    if (!yes) return setDeclined(lid, a.key, true);
    const prefs = withAdjustment(a.key, true, me.current.prefs);
    if (prefs)
      savePrefs(me.current, prefs)
        .then((l) => changed.current(l))
        .catch((err) => setError(errorText(err)));
  };

  const open = async (i: number, qid: number | null | undefined, lessonId: string | null | undefined): Promise<void> => {
    setError('');
    if (qid == null) {
      if (lessonId) location.assign(`/?lesson=${encodeURIComponent(lessonId)}`);
      return;
    }
    setBusy(i);
    try {
      const r = await openQuestion(qid);
      onSession(r.session_id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="lr-home" aria-label="接着学" data-testid="home-card">
      <h3 className="welcome-h lr-home-h">接着学</h3>
      {ask && (
        <p className="lr-ask" data-testid="adjust-ask">
          <span>
            {ask.because.replace(/^因为/, '')}。{ask.key === 'read_first' ? '以后缺省跳过读题？' : `${ask.text}？`}
          </span>
          <button type="button" className="lc-secondary" onClick={() => answer(true)}>
            好
          </button>
          <button type="button" className="lib-link" onClick={() => answer(false)}>
            不用
          </button>
        </p>
      )}
      <ul>
        {rows.map((row, i) => {
          if (row.kind === 'due')
            return (
              <li key={`d${row.topic.topic_id}`}>
                <button type="button" className="lr-home-row" onClick={onTopics}>
                  <span className="sb-mark prep">该复习</span>
                  <span className="lr-home-main">{row.topic.name}</span>
                  <span className="lr-home-why">{row.topic.last_ts ? `上次 ${dueText(row.topic.last_ts)}` : ''}</span>
                </button>
              </li>
            );
          if (row.kind === 'unfinished')
            return (
              <li key="u">
                <button type="button" className="lr-home-row" disabled={busy !== null} onClick={() => void open(i, row.recent.question_id, row.recent.lesson_id)}>
                  <span className="sb-mark bad">没听完</span>
                  <span className="lr-home-main">上次没听完的课</span>
                  <span className="lr-home-why">{dueText(row.recent.ts)}</span>
                </button>
              </li>
            );
          const q = row.rec.question;
          return (
            <li key={`r${q.id}`}>
              <button type="button" className="lr-home-row" disabled={busy !== null} onClick={() => void open(i, q.id, q.lesson_id)} data-question={q.id}>
                <span className="sb-mark ready">推荐</span>
                <span className="lr-home-main">
                  {q.paper_name ? `${q.paper_name} · ` : ''}第 {q.label} 题
                  <small>{row.rec.reasons.join('；')}</small>
                </span>
                <span className="lr-home-why">{row.rec.estimate ? `点开要先备课，约 ${costText(row.rec.estimate)}` : '课已备好'}</span>
                {busy === i && <i className="spin" aria-label="正在打开" />}
              </button>
            </li>
          );
        })}
      </ul>
      {error && <p className="lib-error">{error}</p>}
    </section>
  );
}
