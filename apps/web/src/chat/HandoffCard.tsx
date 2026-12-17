// The card from chat to guided learning (WP13-8, docs/V13-ARCH.md §1.3, §7.2 `HandoffCard`): where it leads and why,
// one button. Never followed by itself.
import type { AgentHandoff } from '@lt/contracts';
import { handoffHref, handoffText } from '../agent/handoff';
import { Logo } from '../Logo';

export function HandoffCard({ card, onOpen }: { card: AgentHandoff; onOpen: (href: string) => void }) {
  const t = handoffText(card);
  const href = handoffHref(card);
  return (
    <div className="bubble tutor lesson-card handoff-card" data-testid="handoff-card" data-handoff={card.handoff}>
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>{t.title}</strong>
      </div>
      {t.line && <p className="lc-remark">{t.line}</p>}
      {card.opening_message && <p className="hc-open">「{card.opening_message}」</p>}
      <div className="lc-actions">
        <a
          className="lc-primary"
          href={href}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
            e.preventDefault();
            onOpen(href);
          }}
          data-testid="handoff-open"
        >
          {t.action}
        </a>
      </div>
    </div>
  );
}
