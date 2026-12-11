// PollTimer (v0.6, docs/V05-ARCH.md §3.4, §8; glossary §7): the countdown pill at the bottom of the lesson
// page while the tutor waits for an answer. The ring is a CSS animation whose negative `animation-delay` is
// the time already gone, so a re-mount or re-render shows the true progress without per-frame JavaScript.
// The countdown freezes while the answer box is not empty (the student is typing; nothing is sent up) and
// goes on from where it stopped. With reduced motion the ring is replaced by "还剩 N 秒".
//
// The countdown itself is a pure value (`Countdown`): the page owns the expiry timer and asks
// `remainingOf()` how long to wait.
import { useEffect, useMemo, useState } from 'react';

export interface Countdown {
  /** full wait, ms (Poll.wait_ms) */
  total: number;
  /** ms already gone before the current run */
  used: number;
  /** Date.now() when the current run started; null = frozen */
  since: number | null;
  /** bumped on every fresh start, so the pill restarts its animation */
  epoch: number;
}

/** what the pill says while waiting (§8) */
export const POLL_PROMPT = '该你了：说出答案，或打字';

let epochs = 0;

export function startCountdown(total: number, now: number): Countdown {
  return { total: Math.max(1000, total || 30_000), used: 0, since: now, epoch: ++epochs };
}

export function freezeCountdown(c: Countdown, now: number): Countdown {
  return c.since === null ? c : { ...c, used: Math.min(c.total, c.used + Math.max(0, now - c.since)), since: null };
}

export function thawCountdown(c: Countdown, now: number): Countdown {
  return c.since === null ? { ...c, since: now } : c;
}

export function elapsedOf(c: Countdown, now: number): number {
  return Math.min(c.total, c.used + (c.since === null ? 0 : Math.max(0, now - c.since)));
}

export function remainingOf(c: Countdown, now: number): number {
  return c.total - elapsedOf(c, now);
}

export function reducedMotion(): boolean {
  try {
    return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
}

const R = 9;
const LEN = 2 * Math.PI * R;

const CSS = `
.poll-timer { flex: none; display: inline-flex; align-items: center; gap: 8px; max-width: min(360px, 40vw); padding: 6px 12px 6px 8px;
  border-radius: 999px; background: #fff4e6; color: #b45309; border: 1px solid #fed7aa; font-size: 13.5px; }
.poll-timer svg { flex: none; display: block; transform: rotate(-90deg); }
.poll-timer .track { stroke: #fed7aa; }
.poll-timer .ring { stroke: #ea580c; stroke-dasharray: var(--ring-len); stroke-dashoffset: 0; animation-name: poll-ring; animation-timing-function: linear; animation-fill-mode: forwards; }
.poll-timer.frozen { background: #f3f4f6; color: var(--muted); border-color: var(--line); }
.poll-timer.frozen .ring { stroke: #9ca3af; }
.poll-timer .text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.poll-timer .left { flex: none; font-variant-numeric: tabular-nums; opacity: 0.8; }
@keyframes poll-ring { to { stroke-dashoffset: var(--ring-len); } }
`;

export function PollTimer({ countdown, text = POLL_PROMPT, reduced }: { countdown: Countdown; text?: string; reduced?: boolean }) {
  const still = reduced ?? reducedMotion();
  const frozen = countdown.since === null;
  // the delay is fixed when this countdown is first shown (key = epoch): freezing only pauses the animation
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const delay = useMemo(() => elapsedOf(countdown, Date.now()), [countdown.epoch]);
  const [, tick] = useState(0);
  useEffect(() => {
    if (!still || frozen) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [still, frozen, countdown.epoch]);
  const left = Math.ceil(remainingOf(countdown, Date.now()) / 1000);

  return (
    <span className={`poll-timer${frozen ? ' frozen' : ''}`} role="timer" aria-label={`${text}，还剩 ${left} 秒${frozen ? '（正在输入，已暂停）' : ''}`} data-testid="poll-timer" data-frozen={frozen ? '1' : '0'}>
      <style href="lt-poll-timer" precedence="default">
        {CSS}
      </style>
      {!still && (
        <svg key={countdown.epoch} viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
          <circle className="track" cx="12" cy="12" r={R} fill="none" strokeWidth="2.5" />
          <circle
            className="ring"
            cx="12"
            cy="12"
            r={R}
            fill="none"
            strokeWidth="2.5"
            strokeLinecap="round"
            style={{
              ['--ring-len' as string]: LEN.toFixed(2),
              animationDuration: `${countdown.total / 1000}s`,
              animationDelay: `${-delay / 1000}s`,
              animationPlayState: frozen ? 'paused' : 'running',
            }}
          />
        </svg>
      )}
      <span className="text">{frozen ? '在输入，倒计时暂停' : text}</span>
      {still && <span className="left">还剩 {left} 秒</span>}
    </span>
  );
}
