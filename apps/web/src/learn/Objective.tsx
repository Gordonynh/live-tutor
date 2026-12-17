// One knowledge point in detail (WP13-9, docs/V13-ARCH.md §7.2 `Objective`; drawn after DeepTutor's ObjectiveDetail,
// rebuilt in our components): its status and mastery against the gate, the questions tried on it (prompts without
// answer keys: `GET …/objectives/{kp}`), its next review, and the student's own mark (「我已经会了」 / 「还没掌握」,
// `POST …/override`), which the engine keeps apart from what it measured.
//
// v1.4 (WP14-4, docs/V14-ARCH.md §1.3, §5.3): 「给这个知识点出几道题」 starts a practice session on this knowledge point
// (`PracticeRequest.point_ref`; the topic is its name) and opens it in the chat. Answers there are practice: they do
// not move the path's gate.
import { useEffect, useState } from 'react';
import { createPracticeSession } from '../agent/api';
import { COUNT_DEFAULT, practiceSessionTitle } from '../agent/practice';
import { MdText } from '../chat/AgentTurn';
import { STATUS_TEXT, formatRelative, knowledgeTypeLabel, percent, type PointStatus } from '../agent/outline';
import { learnApi, type LearnFailed, type ObjectiveReport } from './api';
import { Ring } from './Ring';

export interface ObjectiveProps {
  pathId: string;
  kpId: string;
  /** bumps when the path changed (re-read) */
  revision: number;
  busy: boolean;
  onClose: () => void;
  /** the student's own mark was saved: the outline is read again */
  onChanged: () => void;
  /** v1.4: opens the practice session just started (default: the chat page) */
  openSession?: (sid: string) => void;
}

export function Objective({ pathId, kpId, revision, busy, onClose, onChanged, openSession }: ObjectiveProps) {
  const [rep, setRep] = useState<ObjectiveReport | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [starting, setStarting] = useState(false);

  const practise = async (name: string): Promise<void> => {
    setStarting(true);
    setError('');
    try {
      const req = { mode: 'custom' as const, topic: name, point_ref: { path_id: pathId, point_id: kpId }, count: COUNT_DEFAULT };
      const { session } = await createPracticeSession(req, practiceSessionTitle(req));
      (openSession ?? ((sid: string) => location.assign(`/?s=${encodeURIComponent(sid)}`)))(session.id);
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : '没有开始出题，稍后再试。');
    } finally {
      setStarting(false);
    }
  };
  useEffect(() => {
    let dead = false;
    setError('');
    learnApi.objective(pathId, kpId).then(
      (r) => !dead && setRep(r),
      (e: LearnFailed) => !dead && setError(e.message),
    );
    return () => {
      dead = true;
    };
  }, [pathId, kpId, revision]);

  const mark = async (mastered: boolean): Promise<void> => {
    setSaving(true);
    setError('');
    try {
      await learnApi.override(pathId, kpId, mastered);
      onChanged();
    } catch (e) {
      setError((e as LearnFailed).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="ln-objective" aria-label="知识点详情" data-testid="objective" data-kp={kpId}>
      <div className="ln-obj-head">
        <strong>{rep?.name ?? '知识点'}</strong>
        <button type="button" className="sb-icon" onClick={onClose} aria-label="关闭详情">
          ×
        </button>
      </div>
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
      {!rep && !error && <p className="at-muted">加载中…</p>}
      {rep && (
        <>
          <div className="ln-obj-sum">
            <Ring value={rep.mastery} size={44} />
            <div>
              <p>
                {rep.module_name} · {knowledgeTypeLabel(rep.type)} · <span data-status={rep.status}>{STATUS_TEXT[rep.status as PointStatus] ?? rep.status}</span>
              </p>
              <p className="at-muted">
                掌握 {percent(rep.mastery)}%，门槛 {percent(rep.threshold)}%{rep.attempts.length ? ` · 做过 ${rep.attempts.length} 题，对 ${rep.correct_count} 题` : ''}
              </p>
              {rep.review?.due_at && <p className="at-muted">下次复习：{formatRelative(rep.review.due_at)}</p>}
              {rep.mastery_source === 'learner' && <p className="at-muted">这是你自己标的「已经会了」。</p>}
            </div>
          </div>
          {rep.attempts.length > 0 && (
            <ol className="ln-attempts">
              {rep.attempts.map((a) => (
                <li key={`${a.question_id}:${a.at}`} data-correct={a.is_correct === null ? '' : a.is_correct ? '1' : '0'}>
                  <span className="ln-att-mark">{a.is_correct === null ? '·' : a.is_correct ? '✓' : '✗'}</span>
                  {a.prompt ? <MdText text={a.prompt} className="ln-att-q" /> : <span className="at-muted">（题目没有记下）</span>}
                </li>
              ))}
            </ol>
          )}
          <div className="lc-actions">
            {rep.mastered ? (
              <button type="button" className="lc-secondary" disabled={busy || saving} onClick={() => void mark(false)}>
                还没掌握
              </button>
            ) : (
              <button type="button" className="lc-secondary" disabled={busy || saving} onClick={() => void mark(true)} data-testid="objective-mark">
                我已经会了
              </button>
            )}
            <button type="button" className="lc-secondary" disabled={busy || starting} onClick={() => void practise(rep.name)} data-testid="objective-practice">
              {starting ? '正在开始…' : '给这个知识点出几道题'}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
