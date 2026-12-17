// The conversation of a guided-learning path (WP13-9, docs/V13-ARCH.md §1.2, §7.2 `MasteryView`; drawn after
// DeepTutor's MasteryStudy, rebuilt in our components): the thread (WP13-8's `Thread` with `AgentTurn`, `QuizCard`,
// `AskUserCard`, `HandoffCard`), the engine's next step as a strip with one button, and the box. Everything the
// student sends carries the page's mode (`TurnCreate.stage`), so the tutor's tools match the mode shown above.
// No panel switching, no materials column, no lesson panel (a lesson offered here is started and opens on the chat
// page).
//
// V13-UX1: in learn / review, quick replies sit under the tutor's latest message (「不会，先讲给我听」…: a short visible
// message plus `TurnCreate.intent`), and once a point was started its next-step button is gone (it used to send the
// start message again).
import { useEffect, useRef } from 'react';
import type { AgentAsk, AgentQuiz, AskReply, ChatMessage, ChatSession, MasteryStage, TurnIntent } from '@lt/contracts';
import { agentApi } from '../agent/api';
import { ANSWER_TEXT, QUICK_REPLIES, pointStarted, quickRepliesDue } from '../agent/answering';
import { nextStepCopy, type NextStep } from '../agent/outline';
import { STAGE_TEXT } from '../agent/mode';
import type { UseTurn } from '../chat/useTurn';
import { Thread } from '../chat/Thread';
import { ChatComposer } from '../chat/Composer';
import { NO_MODEL_TEXT } from './api';

export interface MasteryViewProps {
  session: ChatSession;
  messages: ChatMessage[] | null;
  turn: UseTurn;
  stage: MasteryStage;
  next: NextStep | null;
  /** chat can run (an answerer is configured) */
  ready: boolean;
  onSend: (text: string, intent?: TurnIntent) => void;
  onQuiz: (card: AgentQuiz, answer: string) => Promise<void>;
  onAsk: (card: AgentAsk, reply: AskReply) => Promise<void>;
}

const PLACEHOLDER: Readonly<Record<MasteryStage, string>> = {
  plan: '说说想怎么学，比如「先复习线面角再学二面角」',
  learn: '有不懂的就问，或者让老师出一道题',
  review: '说「开始复习」，老师只出到期的知识点',
};

export function MasteryView({ session, messages, turn, stage, next, ready, onSend, onQuiz, onAsk }: MasteryViewProps) {
  const scroller = useRef<HTMLDivElement>(null);
  const copy = stage === 'plan' ? null : nextStepCopy(next, { started: pointStarted(messages, next?.knowledge_point_name) });
  const quick = stage !== 'plan' && ready && !turn.running && !turn.live?.state.items.length && quickRepliesDue(messages);
  const count = messages?.length ?? 0;
  const liveSize = turn.live?.state.items.length ?? 0;
  // follow the newest message while the student is near the bottom
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 240) el.scrollTop = el.scrollHeight;
  }, [count, liveSize]);

  return (
    <section className="thread-col ln-thread" aria-label="导学对话">
      <div className="tc-scroll" ref={scroller}>
        {messages === null ? (
          <p className="tc-loading">加载中…</p>
        ) : (
          <>
            {messages.length === 0 && !turn.live && (
              <p className="ln-hint" data-testid="mastery-hint">
                {STAGE_TEXT[stage].hint}
              </p>
            )}
            <Thread
              session={session}
              messages={messages}
              open={false}
              onOpen={() => {}}
              onClose={() => {}}
              liveRef={() => {}}
              agent={{
                live: turn.live?.state ?? null,
                pending: turn.live?.pending ?? null,
                notice: turn.notice,
                running: turn.running,
                onQuiz,
                onAsk,
                onHandoff: (href) => location.assign(href),
                // a lesson offered here is started, then opened on the chat page (it has the lesson panel)
                onOffer: async (messageId) => {
                  await agentApi.startLesson(session.id, { offer: messageId });
                  location.assign(`/?s=${encodeURIComponent(session.id)}`);
                },
              }}
            />
            {quick && (
              <div className="ln-quick" role="group" aria-label={ANSWER_TEXT.quickLabel} data-testid="quick-replies">
                {QUICK_REPLIES.map((q) => (
                  <button key={q.intent} type="button" onClick={() => onSend(q.text, q.intent)} data-testid={`quick-${q.intent}`}>
                    {q.text}
                  </button>
                ))}
              </div>
            )}
          </>
        )}
      </div>
      <div className="tc-composer">
        {copy && !turn.running && (
          <div className="ln-nextstep" data-testid="next-step" data-action={next?.action}>
            <span>{copy.line}</span>
            {copy.cta && copy.message && (
              <button type="button" className="lc-primary" disabled={!ready} onClick={() => onSend(copy.message)} data-testid="next-step-go">
                {copy.cta}
              </button>
            )}
          </div>
        )}
        {!ready && (
          <p className="agent-notice" role="status" data-testid="learn-no-model">
            {NO_MODEL_TEXT}。
            <a className="settings-link" href="/settings">
              去模型设置
            </a>
          </p>
        )}
        <ChatComposer enabled={ready} placeholder={ready ? PLACEHOLDER[stage] : NO_MODEL_TEXT} running={turn.running} onSend={onSend} onStop={turn.stop} />
      </div>
    </section>
  );
}
