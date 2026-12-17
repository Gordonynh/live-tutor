// A question card in the thread (WP13-8, docs/V13-ARCH.md §6.3, §7.2 `QuizCard`): a check question from chat
// (`check_question`) or a guided-learning question (`mastery_quiz`). Looks like the lesson's PollCard: the stem, the
// options as buttons (or a box for a short answer), one submit; the badge says who grades (「答案已核对」 /
// 「模型判分」). Answering starts the next turn; the grade comes back as the same card with `result`, and only then is
// the right answer on the page.
import { useMemo, useState } from 'react';
import type { AgentQuiz } from '@lt/contracts';
import { GRADER_TEXT, OUTCOME_TEXT, quizBadge, quizOpen, quizReplyOf, quizTitle } from '../agent/quiz';
import { MdText } from './AgentTurn';

export interface QuizCardProps {
  card: AgentQuiz;
  /** a turn is running (answers wait until it is over) */
  busy: boolean;
  onAnswer: (answer: string) => Promise<void>;
}

export function QuizCard({ card, busy, onAnswer }: QuizCardProps) {
  const [pick, setPick] = useState<string>('');
  const [text, setText] = useState('');
  const [sent, setSent] = useState<string | null>(null);
  const [error, setError] = useState('');
  const open = quizOpen(card);
  const choice = card.question_type === 'choice' && (card.options?.length ?? 0) > 0;
  const answer = choice ? pick : text;
  const badge = quizBadge(card);
  const r = card.result ?? null;
  // a sent answer waits for its grade; an `unclear` grade opens the card again
  const waiting = sent !== null && open && !(r && r.outcome === 'unclear' && r.learner_answer === sent);
  const can = open && !busy && !waiting && !!quizReplyOf(card, answer);
  const marks = useMemo(() => {
    const m: Record<string, 'right' | 'wrong'> = {};
    if (!r || !choice) return m;
    if (r.correct_label) m[r.correct_label] = 'right';
    const mine = (r.learner_answer ?? '').trim();
    if (mine && mine !== r.correct_label && card.options?.some((o) => o.label === mine)) m[mine] = 'wrong';
    return m;
  }, [r, choice, card.options]);

  const submit = async (): Promise<void> => {
    if (!can) return;
    setError('');
    setSent(answer.trim());
    try {
      await onAnswer(answer.trim());
    } catch (err) {
      setSent(null);
      setError(err instanceof Error && err.message ? err.message : '没有发出去，再试一次。');
    }
  };

  return (
    <div className="bubble tutor lesson-card quiz-card" data-testid="quiz-card" data-kind={card.kind} data-question={card.question_id} data-outcome={r?.outcome ?? ''} role="group" aria-label={quizTitle(card)}>
      <div className="qc-head">
        <span className="qc-tag">{quizTitle(card)}</span>
        {card.objective && <span className="qc-obj">{card.objective}</span>}
        {badge && (
          <span className="qc-badge" data-testid="quiz-badge">
            {badge}
          </span>
        )}
      </div>
      <MdText text={card.prompt} className="qc-stem" />
      {choice ? (
        <div className="qc-opts" role="radiogroup">
          {card.options!.map((o) => (
            <button
              key={o.label}
              type="button"
              className="qc-opt"
              role="radio"
              aria-checked={pick === o.label}
              data-mark={marks[o.label]}
              disabled={!open || busy || waiting}
              onClick={() => setPick(o.label)}
              data-testid="quiz-option"
            >
              <span className="qc-letter">{o.label}</span>
              <MdText text={o.body} className="qc-val" />
              {marks[o.label] && <span className="qc-mark">{marks[o.label] === 'right' ? '✓' : '✗'}</span>}
            </button>
          ))}
        </div>
      ) : (
        open && (
          <input
            className="qc-input"
            value={text}
            maxLength={2000}
            disabled={busy || waiting}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && !e.nativeEvent.isComposing && (e.preventDefault(), void submit())}
            placeholder={card.question_type === 'open' ? '写下你的想法' : '写下答案（可以写分数、根号）'}
            aria-label="你的答案"
          />
        )
      )}
      {open && (
        <div className="lc-actions">
          <button type="button" className="lc-primary" disabled={!can} onClick={() => void submit()} data-testid="quiz-submit">
            {waiting ? '判分中…' : '提交'}
          </button>
        </div>
      )}
      {r && (
        <div className="qc-result" data-testid="quiz-result" role="status">
          <p>
            <strong className={`qc-outcome ${r.outcome}`}>{OUTCOME_TEXT[r.outcome]}</strong>
            <span className="qc-grader">{GRADER_TEXT[r.grader]}</span>
          </p>
          {r.learner_answer && !choice && <p className="at-muted">你的答案：{r.learner_answer}</p>}
          {r.outcome !== 'right' && r.outcome !== 'unclear' && (r.correct_body || r.correct_label) && (
            <MdText text={`答案：${r.correct_label ? `${r.correct_label} ` : ''}${r.correct_body ?? ''}`} className="qc-answer" />
          )}
          {r.explanation && <MdText text={r.explanation} className="qc-explain" />}
        </div>
      )}
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
