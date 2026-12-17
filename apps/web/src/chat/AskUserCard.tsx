// The `ask_user` card (WP13-8, docs/V13-ARCH.md §7.2 `AskUserCard`, rebuilt after DeepTutor's AskUserOptions without
// its draft syncing): one to four questions, each single- or multi-select with an optional free answer. The turn waits
// (10 minutes) until it is submitted; an answered card shows what was answered; a card nothing waits for any more is
// read-only.
import { useState } from 'react';
import type { AgentAsk, AskReply } from '@lt/contracts';
import { askReplyOf, canSubmitAsk, emptyDraft, setFree, toggleOption, type AskDraft } from '../agent/askUser';
import { Logo } from '../Logo';

export interface AskUserCardProps {
  card: AgentAsk;
  /** the running turn waits on this card */
  waiting: boolean;
  onSubmit: (reply: AskReply) => Promise<void>;
}

export const ASK_TEXT = {
  stale: '这个问题已经结束了，直接发消息接着聊。',
  submit: '回答',
  sending: '发送中…',
  answered: '你的回答',
  free: '也可以自己写',
} as const;

export function AskUserCard({ card, waiting, onSubmit }: AskUserCardProps) {
  const [draft, setDraft] = useState<AskDraft>(emptyDraft);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const answered = card.answers?.length ? card.answers : null;
  const open = waiting && !answered;

  const submit = async (): Promise<void> => {
    if (!open || busy || !canSubmitAsk(card, draft)) return;
    setBusy(true);
    setError('');
    try {
      await onSubmit(askReplyOf(card, draft));
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : ASK_TEXT.stale);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="bubble tutor lesson-card ask-card" data-testid="ask-card" data-state={answered ? 'answered' : open ? 'open' : 'stale'} role="group" aria-label="老师的问题">
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>{card.intro || '先问你一下'}</strong>
      </div>
      {card.questions.map((q) => {
        const answer = answered?.find((a) => a.question_id === q.id);
        const picked = draft.picked[q.id] ?? [];
        return (
          <fieldset key={q.id} className="ask-q" disabled={!open || busy}>
            <legend>
              {q.header && <span className="ask-h">{q.header}</span>}
              {q.prompt}
            </legend>
            {answer ? (
              <p className="ask-answer">
                <span className="at-muted">{ASK_TEXT.answered}：</span>
                {answer.text}
              </p>
            ) : (
              <>
                {(q.options ?? []).length > 0 && (
                  <div className="ask-opts" role={q.multi_select ? 'group' : 'radiogroup'}>
                    {(q.options ?? []).map((o) => (
                      <button
                        key={o.label}
                        type="button"
                        className="ask-opt"
                        role={q.multi_select ? 'checkbox' : 'radio'}
                        aria-checked={picked.includes(o.label)}
                        onClick={() => setDraft((d) => toggleOption(d, q, o.label))}
                        data-testid="ask-option"
                      >
                        <span className="ask-opt-label">{o.label}</span>
                        {o.description && <span className="ask-opt-desc">{o.description}</span>}
                      </button>
                    ))}
                  </div>
                )}
                {q.allow_free_text !== false && open && (
                  <input
                    className="ask-free"
                    value={draft.free[q.id] ?? ''}
                    maxLength={2000}
                    onChange={(e) => setDraft((d) => setFree(d, q, e.target.value))}
                    onKeyDown={(e) => e.key === 'Enter' && !e.nativeEvent.isComposing && (e.preventDefault(), void submit())}
                    placeholder={q.placeholder || ((q.options ?? []).length ? ASK_TEXT.free : '写下你的回答')}
                    aria-label={q.prompt}
                  />
                )}
              </>
            )}
          </fieldset>
        );
      })}
      {open && (
        <div className="lc-actions">
          <button type="button" className="lc-primary" disabled={busy || !canSubmitAsk(card, draft)} onClick={() => void submit()} data-testid="ask-submit">
            {busy ? ASK_TEXT.sending : ASK_TEXT.submit}
          </button>
        </div>
      )}
      {!open && !answered && <p className="lc-remark">{ASK_TEXT.stale}</p>}
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
