// The lesson offer (WP13-8, docs/V13-ARCH.md §5): what `start_lesson` leaves by default. The problem is the student's
// own message, a library question or a checked practice problem; 「开始听课」 turns it into a lesson in this session
// (`POST /api/sessions/{sid}/lessons`), 「已备好，不花钱」 when a ready lesson is reused.
import { useState } from 'react';
import type { AgentOffer } from '@lt/contracts';
import { Logo } from '../Logo';

export interface OfferCardProps {
  card: AgentOffer;
  /** the thread message holding the card (the offer id the server takes) */
  messageId: number | null;
  onStart: () => Promise<void>;
  onDismiss: () => void;
}

export const OFFER_TEXT = {
  prepared: '已备好，不花钱',
  start: '开始听课',
  dismiss: '先不了',
  taken: '已经开课了，见下面的课卡',
  dismissed: '这节课先不上',
  source: { user_message: '你发的题', library: '题库', practice: '练习题' } as Record<AgentOffer['source'], string>,
} as const;

export function OfferCard({ card, messageId, onStart, onDismiss }: OfferCardProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const state = card.state ?? 'open';
  const start = async (): Promise<void> => {
    if (busy || messageId === null) return;
    setBusy(true);
    setError('');
    try {
      await onStart();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : '没开成，再试一次。');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="bubble tutor lesson-card offer-card" data-testid="offer-card" data-state={state} data-source={card.source} data-prepared={card.prepared ? '1' : '0'}>
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>
          {OFFER_TEXT.source[card.source]} · {card.title}
        </strong>
        {card.prepared && <span className="oc-prepared">{OFFER_TEXT.prepared}</span>}
      </div>
      {card.excerpt && <p className="oc-excerpt" data-testid="offer-excerpt">{card.excerpt}</p>}
      {card.reason && <p className="lc-remark">{card.reason}</p>}
      {state === 'open' && (
        <div className="lc-actions">
          <button type="button" className="lc-primary" disabled={busy || messageId === null} onClick={() => void start()} data-testid="offer-start">
            {busy ? <i className="spin" aria-hidden="true" /> : null}
            {OFFER_TEXT.start}
          </button>
          <button type="button" className="lc-secondary" disabled={busy} onClick={onDismiss} data-testid="offer-dismiss">
            {OFFER_TEXT.dismiss}
          </button>
        </div>
      )}
      {state === 'taken' && <p className="lc-remark">{OFFER_TEXT.taken}</p>}
      {state === 'dismissed' && <p className="lc-remark">{OFFER_TEXT.dismissed}</p>}
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
