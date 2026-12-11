// NoticeStack (v0.6, docs/V05-ARCH.md §7.2, §8; glossary §7): short messages from the session (`notice{code,
// text}`) at the top right of the lesson page. At most five are kept, newest last. Each one goes away by itself
// after a while; the countdown pauses while the pointer is over it or the focus is inside it, and Esc or ×
// removes it at once. The text is the server's (≤ 80 characters, never a student's or model's words); the title
// comes from the code, so an unknown code still reads sensibly.
import { useEffect, useRef, type KeyboardEvent } from 'react';
import type { NoticeCode } from '@lt/contracts';

export interface NoticeItem {
  /** page-local id */
  id: number;
  code: NoticeCode | string;
  text: string;
  /** Date.now() when it arrived */
  at: number;
}

export const NOTICE_MAX = 5;
/** how long a notice stays when nobody looks at it */
export const NOTICE_MS = 6000;
/** the same code and text again within this window replaces the old one instead of stacking */
export const NOTICE_DEDUP_MS = 10_000;

const TITLES: Record<NoticeCode, string> = {
  model_fallback: '换成了备用回答',
  vet_cut: '有一步没有讲',
  tts_silent: '配音暂时不可用',
  stt_degraded: '语音识别换成了浏览器自带的',
  prep_tail: '这节课只备到这里',
};

const WARN: ReadonlySet<string> = new Set(['vet_cut', 'tts_silent', 'prep_tail']);

export function noticeTitle(code: string): string {
  return (TITLES as Record<string, string>)[code] ?? '提示';
}

/** Adds a notice: drops an equal one that is still fresh, keeps the newest NOTICE_MAX. */
export function pushNotice(list: NoticeItem[], n: NoticeItem): NoticeItem[] {
  const rest = list.filter((x) => !(x.code === n.code && x.text === n.text && n.at - x.at < NOTICE_DEDUP_MS));
  return [...rest, n].slice(-NOTICE_MAX);
}

export function dropNotice(list: NoticeItem[], id: number): NoticeItem[] {
  return list.filter((x) => x.id !== id);
}

/**
 * A countdown that can pause: `remaining` shrinks only while running. Pure, so the rule "hover pauses,
 * leaving resumes with what was left" is testable without timers.
 */
export interface Pausable {
  remaining: number;
  /** when it was last (re)started; null = paused */
  since: number | null;
}

export const startPausable = (p: Pausable, now: number): Pausable => (p.since === null ? { ...p, since: now } : p);
export const pausePausable = (p: Pausable, now: number): Pausable =>
  p.since === null ? p : { remaining: Math.max(0, p.remaining - (now - p.since)), since: null };
export const leftOf = (p: Pausable, now: number): number => (p.since === null ? p.remaining : Math.max(0, p.remaining - (now - p.since)));

const CSS = `
.notice-stack { position: fixed; top: 64px; right: 16px; z-index: 30; width: min(340px, calc(100vw - 24px)); max-height: calc(100vh - 180px);
  display: flex; flex-direction: column; gap: 8px; overflow-y: auto; pointer-events: none; }
.notice { pointer-events: auto; display: grid; grid-template-columns: 18px minmax(0, 1fr) 22px; gap: 8px; align-items: start;
  padding: 10px 10px 10px 12px; border-radius: 12px; background: var(--card); border: 1px solid var(--line);
  box-shadow: 0 6px 20px rgba(31, 42, 68, 0.12); animation: notice-in 160ms ease-out; }
.notice:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.notice .icon { width: 18px; height: 18px; border-radius: 50%; display: grid; place-items: center; font-size: 12px; font-weight: 700; color: #fff; background: var(--accent); margin-top: 1px; }
.notice.warn .icon { background: var(--warm); }
.notice h3 { margin: 0; font-size: 13.5px; font-weight: 600; color: var(--ink); }
.notice p { margin: 2px 0 0; font-size: 13px; line-height: 1.45; color: var(--muted); }
.notice button { border: 0; background: transparent; color: var(--muted); font-size: 16px; line-height: 1; padding: 2px; border-radius: 6px; }
.notice button:hover { background: rgba(31, 42, 68, 0.06); color: var(--ink); }
@keyframes notice-in { from { opacity: 0; transform: translateX(8px); } }
@media (prefers-reduced-motion: reduce) { .notice { animation: none; } }
`;

function Notice({ item, onClose, ms }: { item: NoticeItem; onClose: (id: number) => void; ms: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const clock = useRef<Pausable>({ remaining: ms, since: null });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const el = ref.current;
    const stop = (): void => {
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
      clock.current = pausePausable(clock.current, Date.now());
    };
    const go = (): void => {
      if (timer.current || el?.matches(':hover') || el?.contains(document.activeElement)) return;
      clock.current = startPausable(clock.current, Date.now());
      timer.current = setTimeout(() => onClose(item.id), leftOf(clock.current, Date.now()));
    };
    const blur = (e: FocusEvent): void => {
      if (!el?.contains(e.relatedTarget as Node | null)) {
        // the focus left the card: count down again even if the old focus check would still see it
        if (!timer.current && !el?.matches(':hover')) {
          clock.current = startPausable(clock.current, Date.now());
          timer.current = setTimeout(() => onClose(item.id), leftOf(clock.current, Date.now()));
        }
      }
    };
    go();
    el?.addEventListener('mouseenter', stop);
    el?.addEventListener('focusin', stop);
    el?.addEventListener('mouseleave', go);
    el?.addEventListener('focusout', blur);
    return () => {
      stop();
      el?.removeEventListener('mouseenter', stop);
      el?.removeEventListener('focusin', stop);
      el?.removeEventListener('mouseleave', go);
      el?.removeEventListener('focusout', blur);
    };
  }, [item.id, ms, onClose]);

  const onKey = (e: KeyboardEvent): void => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onClose(item.id);
    }
  };
  const warn = WARN.has(item.code);
  return (
    <div ref={ref} className={`notice${warn ? ' warn' : ''}`} role={warn ? 'alert' : 'status'} tabIndex={0} onKeyDown={onKey} data-code={item.code} data-testid="notice">
      <span className="icon" aria-hidden="true">
        {warn ? '!' : 'i'}
      </span>
      <div>
        <h3>{noticeTitle(item.code)}</h3>
        <p>{item.text}</p>
      </div>
      <button type="button" aria-label="关闭这条提示" title="关闭（Esc）" onClick={() => onClose(item.id)}>
        ×
      </button>
    </div>
  );
}

export function NoticeStack({ items, onClose, ms = NOTICE_MS }: { items: NoticeItem[]; onClose: (id: number) => void; ms?: number }) {
  return (
    <div className="notice-stack" aria-label="提示" data-testid="notice-stack">
      <style href="lt-notice-stack" precedence="default">
        {CSS}
      </style>
      {items.map((n) => (
        <Notice key={n.id} item={n} onClose={onClose} ms={ms} />
      ))}
    </div>
  );
}
