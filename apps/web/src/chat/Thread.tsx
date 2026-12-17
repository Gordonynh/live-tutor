// A session's thread (docs/handoff/CHAT.md): the problem the student sent, the lesson card (prep progress in the
// background → 「开始听课」), then the typed questions and answers. While the lesson is open its live chat lines are
// drawn at the end (the `live` slot, filled by LessonPage through a portal).
//
// v1.3 (WP13-8, docs/V13-ARCH.md §1.2, §7.2): agent sessions and lesson sessions with chat. The student's messages to
// the agent (`chat`), its answers (`reply`: rounds of Markdown, tool rows, vet marks, a footnote), the cards (`asku`
// the agent's question, `quiz` / `check` question cards with their grades, `offer` a lesson offer, `handoff` to
// guided learning) and any number of lesson cards, each opening its own lesson. The turn being followed is drawn
// after the stored messages from its events; the stored messages it already wrote are held back meanwhile.
//
// v1.4 (WP14-4, docs/V14-ARCH.md §1.2, §7.2): practice sessions. The student's request card (`practice_req`), the
// pipeline's preface (a `reply`), the status line 「出题中 · 第 i/n 题」 while the set comes, one `practice` card per
// question (each answered on its own, with 「问这道题」), the set card (`practice_set`), and follow-up messages
// marked with the card they ask about. A practice card stays where it was posed: its grade (which arrives as the same
// card in a later turn) is folded into it rather than drawing the card again at the end.
import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react';
import type { AgentAsk, AgentCard, AgentOffer, AgentQuiz, AskReply, ChatMessage, ChatSession, ChatStatus, LessonState } from '@lt/contracts';
import { failureText, materialImage } from '../lessonSource';
import { STEP_TEXT, prepLine, usePrep } from '../lesson/prepInfo';
import { Logo } from '../Logo';
import { isAsk } from '../agent/askUser';
import { handoffOf } from '../agent/handoff';
import { collectQuizResults, isQuiz, quizOfMessage, withResult } from '../agent/quiz';
import { collectPracticeResults, followupLabel, isPracticeCard, isPracticeSet, practiceIndex, practiceOfMessage, requestSummary } from '../agent/practice';
import { turnCards, type TurnItem, type TurnState } from '../agent/rounds';
import { AgentReply, AgentTurn } from './AgentTurn';
import { AskUserCard } from './AskUserCard';
import { FigCard } from './FigCard';
import { HandoffCard } from './HandoffCard';
import { OfferCard } from './OfferCard';
import { PracticeSetCard } from './PracticeSetCard';
import { QuizCard } from './QuizCard';

export function ProblemMessage({ msg }: { msg: ChatMessage }) {
  const [img, setImg] = useState<{ url: string; text: string } | null | undefined>(msg.material_id ? undefined : null);
  useEffect(() => {
    if (!msg.material_id) return;
    let dead = false;
    void materialImage(msg.material_id).then((m) => !dead && setImg(m));
    return () => {
      dead = true;
    };
  }, [msg.material_id]);
  if (!msg.text && !msg.material_id) return null; // a sample lesson opened as a session: nothing was sent
  return (
    <div className="bubble me problem" data-testid="problem-msg">
      {msg.text && <p className="problem-text">{msg.text}</p>}
      {msg.material_id && img?.url && <img className="problem-img" src={img.url} alt="上传的题目" />}
      {msg.material_id && !msg.text && img === null && <p className="problem-text muted">图片题目</p>}
      {msg.material_id && !msg.text && img === undefined && <p className="problem-text muted">图片加载中…</p>}
    </div>
  );
}

export interface LessonCardProps {
  session: ChatSession;
  lessonId: string | null;
  /** this session's lesson is open in the panel */
  open: boolean;
  onOpen: () => void;
  onClose: () => void;
}

/** Fixed sentences of the card. */
export const CARD_TEXT = {
  preparing: '正在备课',
  away: '备好了会在左边提醒你，可以先看别的。',
  ready: '课备好了',
  missing: '这节课的文件已经不在了，可能被自动清理了。',
} as const;

export function LessonCard({ session, lessonId, open, onOpen, onClose }: LessonCardProps) {
  const preparing = session.status === 'preparing';
  const prep = usePrep(lessonId ?? '', preparing && !!lessonId);
  const [failure, setFailure] = useState<{ title: string; body: string; reason: string } | null>(null);

  // a failed lesson: its message; a ready one: nothing to fetch (the session title is the lesson title unless renamed)
  useEffect(() => {
    if (session.status !== 'failed' || !lessonId) return setFailure(null);
    let dead = false;
    void fetch(`/api/lessons/${encodeURIComponent(lessonId)}`)
      .then((r) => (r.ok ? (r.json() as Promise<LessonState>) : null))
      .catch(() => null)
      .then((s) => {
        if (dead) return;
        const reason = s?.reason ?? session.reason ?? 'failed';
        setFailure({ ...failureText(reason, s?.message ?? ''), reason });
      });
    return () => {
      dead = true;
    };
  }, [session.status, session.reason, lessonId]);

  const seen = [...new Set(prep.seen.map((s) => STEP_TEXT[s]))];
  const line = prepLine(prep.progress, prep.model);
  return (
    <div className="bubble tutor lesson-card" data-testid="lesson-card" data-status={session.status} data-lesson={lessonId ?? ''}>
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>{session.status === 'ready' ? (session.title || CARD_TEXT.ready) : session.status === 'preparing' ? CARD_TEXT.preparing : failure?.title ?? '没讲成'}</strong>
      </div>
      {preparing && (
        <>
          <ol className="lc-steps" data-testid="prep-steps">
            {seen.length === 0 && <li className="on">准备中</li>}
            {seen.map((s, i) => (
              <li key={s} className={i === seen.length - 1 ? 'on' : 'done'}>
                {s}
              </li>
            ))}
          </ol>
          {line && <p className="lc-line">{line}</p>}
          <p className="lc-remark">{CARD_TEXT.away}</p>
        </>
      )}
      {session.status === 'ready' && (
        <div className="lc-actions">
          {open ? (
            <button type="button" className="lc-secondary" onClick={onClose} data-testid="close-lesson">
              收起课堂
            </button>
          ) : (
            <button type="button" className="lc-primary" onClick={onOpen} data-testid="start-lesson">
              <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                <path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z" fill="currentColor" />
              </svg>
              开始听课
            </button>
          )}
        </div>
      )}
      {session.status === 'failed' && failure && (
        <div className="failure lc-failure" data-testid="failure">
          <p>{failure.body}</p>
          {failure.reason.startsWith('model_') && (
            <a className="settings-link" href="/settings">
              {failure.reason === 'model_not_configured' ? '去接入大模型' : '检查模型设置'}
            </a>
          )}
        </div>
      )}
      {session.status === 'missing' && <p className="lc-remark">{CARD_TEXT.missing}</p>}
    </div>
  );
}

export interface ThreadProps {
  session: ChatSession;
  messages: ChatMessage[];
  open: boolean;
  onOpen: () => void;
  onClose: () => void;
  /** the end of the thread, where the open lesson draws its live chat lines */
  liveRef: (el: HTMLDivElement | null) => void;
  /** v1.3: the agent's part of the thread; absent = a lesson thread as before */
  agent?: ThreadAgent;
}

/** v1.3 (WP13-8): what the thread needs for agent messages, cards and several lessons. */
export interface ThreadAgent {
  /** the turn being followed (drawn after the stored messages) */
  live?: TurnState | null;
  /** what the student just sent, until the stored thread has it */
  pending?: string | null;
  /** a line after the thread (why a turn ended without an answer) */
  notice?: { text: string; settings?: boolean } | null;
  /** a turn is running: card answers wait */
  running?: boolean;
  /** the lesson open in the panel; each lesson card opens its own lesson */
  openLesson?: string | null;
  onOpenLesson?: (lessonId: string) => void;
  onQuiz?: (card: AgentQuiz, answer: string) => Promise<void>;
  /** v1.4: 「问这道题」 on a practice card: the student's question about it (a turn with `followup`) */
  onFollowup?: (card: AgentQuiz, text: string) => Promise<void>;
  /** v1.4: the set card's link to its library paper */
  onOpenPaper?: (paperId: string) => void;
  onAsk?: (card: AgentAsk, reply: AskReply) => Promise<void>;
  onOffer?: (messageId: number, card: AgentOffer) => Promise<void>;
  onDismissOffer?: (messageId: number | null) => void;
  /** offers closed in this page */
  dismissed?: ReadonlySet<number>;
  onHandoff?: (href: string) => void;
  /** 「到课堂里问」 under a reply: the student's question to the lesson (only when the session has a ready lesson) */
  onAskInLesson?: (text: string) => void;
}

const LESSON_STATUSES: ReadonlySet<ChatStatus> = new Set(['preparing', 'ready', 'failed', 'missing']);

/** The state of a lesson that is not the session's current one (a thread may hold several lesson cards). */
function useLessonStatus(lessonId: string, enabled: boolean): { status: ChatStatus; title: string; reason: string | null } {
  const [st, setSt] = useState<{ status: ChatStatus; title: string; reason: string | null }>({ status: 'preparing', title: '', reason: null });
  useEffect(() => {
    if (!enabled || !lessonId) return;
    let dead = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = (): void => {
      void fetch(`/api/lessons/${encodeURIComponent(lessonId)}`)
        .then(async (r) => (r.status === 404 ? 'missing' : r.ok ? ((await r.json()) as LessonState) : null))
        .catch(() => null)
        .then((s) => {
          if (dead) return;
          if (s === 'missing') return setSt({ status: 'missing', title: '', reason: null });
          const status: ChatStatus = s?.status === 'ready' ? 'ready' : s?.status === 'failed' ? 'failed' : 'preparing';
          setSt({ status, title: s?.lesson?.title ?? '', reason: s?.reason ?? null });
          if (status === 'preparing') timer = setTimeout(poll, 3000);
        });
    };
    poll();
    return () => {
      dead = true;
      if (timer) clearTimeout(timer);
    };
  }, [lessonId, enabled]);
  return st;
}

/** A lesson card of the thread: the session's current lesson reads its status from the session (as before); an
 * earlier lesson of the thread reads its own. */
function ThreadLessonCard({ session, lessonId, open, onOpen, onClose }: LessonCardProps & { lessonId: string }) {
  const own = lessonId === session.lesson_id && LESSON_STATUSES.has(session.status);
  const other = useLessonStatus(lessonId, !own);
  const shown: ChatSession = own ? session : { ...session, lesson_id: lessonId, status: other.status, title: other.title, reason: other.reason };
  return <LessonCard session={shown} lessonId={lessonId} open={open} onOpen={onOpen} onClose={onClose} />;
}

const NOOP_ASYNC = async (): Promise<void> => {};

export function Thread({ session, messages, open, onOpen, onClose, liveRef, agent }: ThreadProps) {
  const live = agent?.live ?? null;
  // the stored messages the followed turn already wrote are held back while it is drawn from its events
  const cutoff = live?.messageId ?? null;
  const shown = useMemo(() => (live && cutoff !== null ? messages.filter((m) => m.id <= cutoff) : messages), [messages, live, cutoff]);
  const liveCards = useMemo(() => (live ? turnCards(live) : []), [live]);
  const results = useMemo(() => collectQuizResults(messages, liveCards), [messages, liveCards]);
  const practiceResults = useMemo(() => collectPracticeResults(messages, liveCards), [messages, liveCards]);
  const practiceCards = useMemo(() => practiceIndex(messages, liveCards), [messages, liveCards]);
  // practice cards held by a stored message shown above: a live copy (its grade) is folded into that one
  const storedPractice = useMemo(() => new Set(shown.flatMap((m) => practiceOfMessage(m)?.question_id ?? [])), [shown]);
  const practiceAgent = session.status === 'practice';
  const lessonReady = !!session.lesson_id && session.status === 'ready';

  const lessonCard = (key: string | number, lessonId: string): ReactNode => {
    const many = agent?.onOpenLesson !== undefined;
    return (
      <ThreadLessonCard
        key={key}
        session={session}
        lessonId={lessonId}
        open={many ? agent!.openLesson === lessonId : open}
        onOpen={many ? () => agent!.onOpenLesson!(lessonId) : onOpen}
        onClose={onClose}
      />
    );
  };

  /** One card, stored or live. `messageId`: the thread message holding it. */
  const card = (key: string | number, c: AgentCard, messageId: number | null, waiting: boolean): ReactNode => {
    if (isQuiz(c)) return <QuizCard key={key} card={withResult(c, results)} busy={!!agent?.running} onAnswer={(a) => (agent?.onQuiz ?? NOOP_ASYNC)(c, a)} />;
    if (isPracticeCard(c))
      return (
        <QuizCard
          key={key}
          card={withResult(c, practiceResults)}
          busy={!!agent?.running}
          onAnswer={(a) => (agent?.onQuiz ?? NOOP_ASYNC)(c, a)}
          onFollowup={agent?.onFollowup ? (t) => agent.onFollowup!(c, t) : undefined}
        />
      );
    if (isPracticeSet(c)) return <PracticeSetCard key={key} card={c} onOpenPaper={agent?.onOpenPaper} />;
    if (isAsk(c)) return <AskUserCard key={key} card={c} waiting={waiting} busy={!!agent?.running} onSubmit={(r) => (agent?.onAsk ?? NOOP_ASYNC)(c, r)} />;
    if (c.kind === 'offer') {
      if (messageId !== null && agent?.dismissed?.has(messageId)) return null;
      return (
        <OfferCard
          key={key}
          card={c}
          messageId={messageId}
          onStart={() => (messageId === null ? NOOP_ASYNC() : (agent?.onOffer ?? NOOP_ASYNC)(messageId, c))}
          onDismiss={() => agent?.onDismissOffer?.(messageId)}
        />
      );
    }
    if (c.kind === 'handoff') {
      const h = handoffOf(c);
      return h ? <HandoffCard key={key} card={h} onOpen={(href) => (agent?.onHandoff ? agent.onHandoff(href) : location.assign(href))} /> : null;
    }
    if (c.kind === 'lesson') return lessonCard(key, c.lesson_id);
    return null;
  };

  // a question card shows once, where it was first posed, with the newest grade
  const seenQuiz = new Set<string>();
  const lastChat = (before: number): string | null => {
    for (let i = before - 1; i >= 0; i -= 1) {
      const m = shown[i]!;
      if (m.kind === 'chat') return m.text ?? '';
      if (m.kind === 'reply') return null;
    }
    return null;
  };
  const askInLesson = (text: string | null): (() => void) | undefined =>
    agent?.onAskInLesson && lessonReady && text ? () => agent.onAskInLesson!(text) : undefined;
  const liveQuestion = agent?.pending ?? (cutoff !== null ? (shown.find((m) => m.id === cutoff)?.text ?? null) : null);
  const lastStored = shown[shown.length - 1];
  const pendingShown =
    !!agent?.pending && !(cutoff !== null && shown.some((m) => m.id === cutoff)) && !(cutoff === null && lastStored?.kind === 'chat' && lastStored.text === agent.pending);

  return (
    <div className="thread-msgs" data-testid="thread">
      {shown.map((m, i) => {
        if (m.kind === 'problem') return <ProblemMessage key={m.id} msg={m} />;
        if (m.kind === 'lesson') return lessonCard(m.id, m.lesson_id ?? (m.extra?.card?.kind === 'lesson' ? m.extra.card.lesson_id : null) ?? session.lesson_id ?? '');
        if (m.kind === 'chat' && m.extra?.followup)
          return (
            <p key={m.id} className="bubble me agent-me followup" data-kind="chat" data-followup={m.extra.followup}>
              <span className="fu-label">{followupLabel(practiceCards.get(m.extra.followup))}</span>
              {m.text}
            </p>
          );
        if (m.kind === 'chat')
          return (
            <p key={m.id} className="bubble me agent-me" data-kind="chat">
              {m.text}
            </p>
          );
        if (m.kind === 'practice_req')
          return (
            <div key={m.id} className="bubble me agent-me practice-req" data-kind="practice_req" data-testid="practice-req">
              <span className="pr-tag">出一组题</span>
              {requestSummary(m.extra?.practice) || m.text}
            </div>
          );
        if (m.kind === 'practice') {
          const q = practiceOfMessage(m);
          if (!q || seenQuiz.has(q.question_id)) return null;
          seenQuiz.add(q.question_id);
          return card(m.id, q, m.id, false);
        }
        if (m.kind === 'practice_set') return m.extra?.card ? card(m.id, m.extra.card, m.id, false) : null;
        if (m.kind === 'reply')
          return (
            <AgentReply
              key={m.id}
              text={m.text ?? ''}
              tools={m.extra?.tools}
              marks={m.extra?.marks}
              cut={m.extra?.cut}
              foot={!practiceAgent}
              onAskInLesson={askInLesson(lastChat(i))}
            />
          );
        if (m.kind === 'quiz' || m.kind === 'check') {
          const q = quizOfMessage(m);
          if (!q || seenQuiz.has(q.question_id) || liveCards.some((c) => isQuiz(c) && c.question_id === q.question_id)) return null;
          seenQuiz.add(q.question_id);
          return card(m.id, q, m.id, false);
        }
        if (m.kind === 'offer' || m.kind === 'handoff' || m.kind === 'asku') return m.extra?.card ? card(m.id, m.extra.card, m.id, false) : null;
        const line = (
          <p key={m.id} className={`bubble ${m.role === 'user' ? 'me' : 'tutor'} qa`} data-kind={m.kind} data-spoken={m.spoken ? '1' : undefined}>
            {m.spoken && m.kind === 'ask' && (
              <span className="qa-spoken" title="语音提问（只存文字）">
                语音
              </span>
            )}
            {m.text}
          </p>
        );
        // v1.1 (docs/V11-ARCH.md §7): an answer that drew figures has its figure card right under it
        if (m.kind !== 'answer' || !m.board) return line;
        return (
          <Fragment key={m.id}>
            {line}
            <FigCard board={m.board} />
          </Fragment>
        );
      })}
      {pendingShown && (
        <p className="bubble me agent-me pending" data-kind="chat" data-pending="1">
          {agent!.pending}
        </p>
      )}
      {live && (
        <AgentTurn
          state={live}
          onAskInLesson={askInLesson(liveQuestion)}
          foot={!practiceAgent}
          card={(it: Extract<TurnItem, { kind: 'card' }>) =>
            isPracticeCard(it.card) && storedPractice.has(it.card.question_id)
              ? null
              : card(it.key, it.card, it.messageId, isAsk(it.card) && !live.done && (!live.waiting || live.waiting === it.card.call_id) && !it.card.answers?.length)
          }
        />
      )}
      {agent?.notice && (
        <p className="agent-notice" role="status" data-testid="agent-notice">
          {agent.notice.text}
          {agent.notice.settings && (
            <a className="settings-link" href="/settings">
              去设置
            </a>
          )}
        </p>
      )}
      <div className="thread-live" ref={liveRef} />
    </div>
  );
}

export interface ImportCardProps {
  /** 「正在导入…」 / 「导入完成」 */
  title: string;
  /** progress or result, in words */
  text: string;
  running: boolean;
  /** 「去题库看」 */
  onOpen: () => void;
  onDismiss: () => void;
}

/** The card a paper sent from the chat leaves behind (§7.6): its import progress and the way to the library. */
export function ImportCard({ title, text, running, onOpen, onDismiss }: ImportCardProps) {
  return (
    <div className="bubble tutor lesson-card import-card" data-testid="import-card" data-running={running ? '1' : '0'} role="status">
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>{title}</strong>
      </div>
      <p className="lc-remark">
        {running && <i className="spin" aria-hidden="true" />} {text}
      </p>
      <div className="lc-actions">
        <button type="button" className="lc-primary" onClick={onOpen} data-testid="import-open-library">
          去题库看
        </button>
        <button type="button" className="lc-secondary" onClick={onDismiss}>
          知道了
        </button>
      </div>
    </div>
  );
}

export interface PhotoPickerProps {
  /** the photo came out as these questions */
  questions: readonly PickerQuestion[];
  busy: boolean;
  error: string;
  onPick: (q: PickerQuestion) => void;
  /** 「都要」: keep all in the library and queue them */
  onAll: () => void;
  /** 「当作一道题」: the whole picture as one problem, as before */
  onWhole: () => void;
  onCancel: () => void;
}

export interface PickerQuestion {
  id: number;
  label: string;
  thumb?: string | null;
  excerpt: string;
}

/** 「这张图里有 3 道题，讲哪一道？」 (§7.6): the questions of one photo, each with its picture; a click explains that one. */
export function PhotoPicker({ questions, busy, error, onPick, onAll, onWhole, onCancel }: PhotoPickerProps) {
  const qs = questions;
  return (
    <div className="bubble tutor lesson-card photo-picker" data-testid="photo-picker" role="group" aria-label="选一道题">
      <div className="lc-head">
        <span className="lc-avatar" aria-hidden="true">
          <Logo size={14} />
        </span>
        <strong>这张图里有 {qs.length} 道题，讲哪一道？</strong>
      </div>
      <ul className="pp-list">
        {qs.map((q) => (
          <li key={q.id}>
            <button type="button" className="pp-q" disabled={busy} onClick={() => onPick(q)} data-testid="picker-q" data-question={q.id} data-label={q.label} aria-label={`讲第 ${q.label} 题`}>
              {q.thumb ? <img src={q.thumb} alt={`第 ${q.label} 题的题图`} loading="lazy" /> : <span className="pp-text">{q.excerpt || '图片题目'}</span>}
              <span className="pp-n">第 {q.label} 题</span>
            </button>
          </li>
        ))}
      </ul>
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
      <div className="lc-actions">
        <button type="button" className="lc-secondary" disabled={busy} onClick={onAll} data-testid="picker-all">
          都要（导入题库并排队）
        </button>
        <button type="button" className="lc-secondary" disabled={busy} onClick={onWhole} data-testid="picker-whole">
          当作一道题
        </button>
        <button type="button" className="lib-link" disabled={busy} onClick={onCancel}>
          取消
        </button>
      </div>
      {busy && (
        <p className="lc-remark" role="status">
          <i className="spin" aria-hidden="true" /> 处理中…
        </p>
      )}
    </div>
  );
}
