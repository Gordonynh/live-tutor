// A session's thread (docs/handoff/CHAT.md): the problem the student sent, the lesson card (prep progress in the
// background → 「开始听课」), then the typed questions and answers. While the lesson is open its live chat lines are
// drawn at the end (the `live` slot, filled by LessonPage through a portal).
import { Fragment, useEffect, useState } from 'react';
import type { ChatMessage, ChatSession, LessonState } from '@lt/contracts';
import { failureText, materialImage } from '../lessonSource';
import { STEP_TEXT, prepLine, usePrep } from '../lesson/prepInfo';
import { Logo } from '../Logo';
import { FigCard } from './FigCard';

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
}

export function Thread({ session, messages, open, onOpen, onClose, liveRef }: ThreadProps) {
  return (
    <div className="thread-msgs" data-testid="thread">
      {messages.map((m) => {
        if (m.kind === 'problem') return <ProblemMessage key={m.id} msg={m} />;
        if (m.kind === 'lesson') return <LessonCard key={m.id} session={session} lessonId={m.lesson_id ?? session.lesson_id ?? null} open={open} onOpen={onOpen} onClose={onClose} />;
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
