// The `ask_user` card (WP13-8, docs/V13-ARCH.md §7.2 `AskUserCard`, rebuilt after DeepTutor's AskUserOptions without
// its draft syncing): one to four questions, each single- or multi-select with an optional free answer. The turn waits
// (10 minutes) until it is submitted; an answered card shows what was answered; a card nothing waits for any more is
// read-only.
//
// V13-UX1: an answer form (`card.form`, a learn / review turn's question) is drawn compact — each question with one
// short input and the one-tap 「不会」 / 「不确定」 — and nothing waits on it: it stays open until answered, and its
// answers go out as one message (the page sends `TurnCreate.form`). Questions may hold maths ($…$).
import { useState } from 'react';
import type { AgentAsk, AskReply } from '@lt/contracts';
import { ANSWER_TEXT, MARKS, canSubmitForm, emptyForm, formReplyOf, tapItem, typeItem, type FormDraft } from '../agent/answering';
import { askReplyOf, canSubmitAsk, emptyDraft, setFree, toggleOption, type AskDraft } from '../agent/askUser';
import { Logo } from '../Logo';
import { MdText } from './AgentTurn';

export interface AskUserCardProps {
  card: AgentAsk;
  /** the running turn waits on this card */
  waiting: boolean;
  onSubmit: (reply: AskReply) => Promise<void>;
  /** a turn is running (an answer form waits until it is over) */
  busy?: boolean;
}

export const ASK_TEXT = {
  stale: '这个问题已经结束了，直接发消息接着聊。',
  submit: '回答',
  sending: '发送中…',
  answered: '你的回答',
  free: '也可以自己写',
} as const;

export function AskUserCard(props: AskUserCardProps) {
  return props.card.form ? <AnswerForm {...props} /> : <AskCard {...props} />;
}

function AskCard({ card, waiting, onSubmit }: AskUserCardProps) {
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

/** V13-UX1: the compact answer form. */
function AnswerForm({ card, onSubmit, busy = false }: AskUserCardProps) {
  const [draft, setDraft] = useState<FormDraft>(emptyForm);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const answered = card.answers?.length ? card.answers : null;
  const open = !answered;
  const ok = canSubmitForm(card, draft);

  const submit = async (): Promise<void> => {
    if (!open || busy || sending || !ok) return;
    setSending(true);
    setError('');
    try {
      await onSubmit(formReplyOf(card, draft));
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : ASK_TEXT.stale);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="bubble tutor lesson-card ask-card ask-form" data-testid="answer-form" data-state={answered ? 'answered' : 'open'} role="group" aria-label={card.intro || ANSWER_TEXT.formIntro}>
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>{card.intro || ANSWER_TEXT.formIntro}</strong>
      </div>
      {open && <p className="af-hint at-muted">{ANSWER_TEXT.formHint}</p>}
      <ol className="af-list">
        {card.questions.map((q) => {
          const answer = answered?.find((a) => a.question_id === q.id);
          const mark = draft.mark[q.id];
          return (
            <li key={q.id} className="af-item" data-testid="form-item">
              <MdText text={q.prompt} className="af-q" />
              {answer ? (
                <p className="ask-answer" data-mark={answer.mark ?? ''}>
                  <span className="at-muted">{ANSWER_TEXT.formDone}：</span>
                  {answer.text}
                </p>
              ) : (
                <div className="af-row">
                  <input
                    className="ask-free af-input"
                    value={draft.text[q.id] ?? ''}
                    maxLength={2000}
                    disabled={sending}
                    onChange={(e) => setDraft((d) => typeItem(d, q.id, e.target.value))}
                    onKeyDown={(e) => e.key === 'Enter' && !e.nativeEvent.isComposing && (e.preventDefault(), void submit())}
                    placeholder={q.placeholder || ANSWER_TEXT.formPlaceholder}
                    aria-label={q.prompt}
                    data-testid="form-input"
                  />
                  {MARKS.map((m) => (
                    <button
                      key={m}
                      type="button"
                      className="af-mark"
                      aria-pressed={mark === m}
                      disabled={sending}
                      onClick={() => setDraft((d) => tapItem(d, q.id, m))}
                      data-testid={`form-${m}`}
                    >
                      {ANSWER_TEXT.marks[m]}
                    </button>
                  ))}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {open && (
        <div className="lc-actions">
          <button type="button" className="lc-primary" disabled={busy || sending || !ok} onClick={() => void submit()} data-testid="form-submit">
            {sending ? ANSWER_TEXT.formSending : ANSWER_TEXT.formSubmit}
          </button>
          {busy && <span className="lc-remark">{ANSWER_TEXT.formBusy}</span>}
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
