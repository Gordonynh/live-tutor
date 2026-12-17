// The card that closes a practice set (WP14-4, docs/V14-ARCH.md §1.2, §4.3, §7.2; drawn after the summary strip of
// DeepTutor's QuizViewer, rebuilt in our components): the topic and how many questions came out, where the set was
// stored in the library (「已存进题库「练习 · 等差数列 · 12-17」」, a link to that paper), how many were asked for when
// fewer came out, and the reference questions skipped for their figures. Never an answer: the card has none.
import type { AgentPracticeSet } from '@lt/contracts';
import { practiceSetLines } from '../agent/practice';
import { Logo } from '../Logo';

export interface PracticeSetCardProps {
  card: AgentPracticeSet;
  /** opens the set's paper in the library; absent = a plain link */
  onOpenPaper?: (paperId: string) => void;
}

export function PracticeSetCard({ card, onOpenPaper }: PracticeSetCardProps) {
  const l = practiceSetLines(card);
  const href = card.paper_id ? `/library/${encodeURIComponent(card.paper_id)}` : null;
  return (
    <div className="bubble tutor lesson-card practice-set" data-testid="practice-set" data-set={card.set_id} data-completed={card.completed} data-requested={card.requested} role="group" aria-label="题组">
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>{l.title}</strong>
        {l.counts && (
          <span className="ps-count" data-testid="practice-set-counts">
            {l.counts}
          </span>
        )}
      </div>
      {(l.stored || l.skipped) && (
        <p className="lc-remark">
          {l.stored && href ? (
            <a
              className="lib-link ps-paper"
              href={href}
              onClick={(e) => {
                if (!onOpenPaper || !card.paper_id) return;
                e.preventDefault();
                onOpenPaper(card.paper_id);
              }}
              data-testid="practice-set-paper"
            >
              {l.stored}
            </a>
          ) : (
            l.stored
          )}
          {l.stored && l.skipped ? '；' : ''}
          {l.skipped}
        </p>
      )}
      {card.completed === 0 && <p className="lc-remark">这一组没有出成，可以换个说法再试一次。</p>}
    </div>
  );
}
