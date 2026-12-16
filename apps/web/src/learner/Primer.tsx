// The two learner pieces of the lesson panel (docs/V10-ARCH.md §5.2, §5.5):
//  - `PrimerCard`: the pre-lesson card at the top of the panel, from the learner's stats (`GET …/primer`, a fixed
//    template on the server); not voiced; shown only when the server has something to say; can be closed.
//  - `SelfRate`: at the end of the lesson, 「听懂了」 / 「还不太懂」 write a `self` evidence; nothing asks again when the
//    learner does not click.
//  - `useLessonMastered`: v1.0 fix (§5.3), whether every topic of the lesson's question is mastered (`GET
//    …/lesson-mastery`), for the scheme rail's 「已掌握，可跳过」; false without a learner, data or a single question.
import { useEffect, useState } from 'react';
import type { SelfValue } from '@lt/contracts';
import { learnersApi, readLearnerId } from './api';
import './learner.css';

export function PrimerCard({ lessonId, questionId = null }: { lessonId: string; questionId?: number | null }) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [closed, setClosed] = useState(false);
  useEffect(() => {
    const lid = readLearnerId();
    if (!lid || lessonId.startsWith('golden-')) return;
    let dead = false;
    learnersApi
      .primer(lid, { lesson_id: lessonId, question_id: questionId })
      .then((p) => !dead && setLines(p?.lines ?? null))
      .catch(() => !dead && setLines(null));
    return () => {
      dead = true;
    };
  }, [lessonId, questionId]);
  if (!lines || closed) return null;
  return (
    <aside className="lr-primer" aria-label="课前提示" data-testid="primer">
      <div className="lr-primer-text">
        {lines.map((l) => (
          <p key={l}>{l}</p>
        ))}
      </div>
      <button type="button" className="lr-x" onClick={() => setClosed(true)} aria-label="关闭课前提示" title="关闭">
        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
          <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" fill="none" />
        </svg>
      </button>
    </aside>
  );
}

/** True when the learner has mastered every graded topic of the lesson's question; false until known, on any error,
 * without a learner id and for the golden demo lessons. Asked once per lesson id. */
export function useLessonMastered(lessonId: string, questionId: number | null = null): boolean {
  const [mastered, setMastered] = useState(false);
  useEffect(() => {
    setMastered(false);
    const lid = readLearnerId();
    if (!lid || !lessonId || lessonId.startsWith('golden-')) return;
    let dead = false;
    learnersApi
      .lessonMastery(lid, { lesson_id: lessonId, question_id: questionId })
      .then((m) => !dead && setMastered(m.all_mastered === true && (m.topics?.length ?? 0) > 0))
      .catch(() => !dead && setMastered(false));
    return () => {
      dead = true;
    };
  }, [lessonId, questionId]);
  return mastered;
}

const CHOICES: [SelfValue, string][] = [
  ['understood', '听懂了'],
  ['unsure', '还不太懂'],
];

export function SelfRate({ lessonId, questionId = null }: { lessonId: string; questionId?: number | null }) {
  const [sent, setSent] = useState<SelfValue | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const lid = readLearnerId();
  if (!lid || lessonId.startsWith('golden-')) return null;
  const rate = async (value: SelfValue): Promise<void> => {
    setBusy(true);
    setFailed(false);
    try {
      await learnersApi.selfReport(lid, { lesson_id: lessonId, ...(questionId != null ? { question_id: questionId } : {}), value });
      setSent(value);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="lr-self" data-testid="self-rate">
      {sent ? (
        <p className="lr-self-done" role="status">
          记下了：{sent === 'understood' ? '听懂了' : '还不太懂'}。可以在「我的学习 → 记录」里看到和删掉。
        </p>
      ) : (
        <>
          <span>这道题你觉得：</span>
          {CHOICES.map(([v, text]) => (
            <button key={v} type="button" className="lc-secondary" disabled={busy} onClick={() => void rate(v)}>
              {text}
            </button>
          ))}
          {failed && <span className="lib-error">没记上，再点一次试试。</span>}
        </>
      )}
    </div>
  );
}
