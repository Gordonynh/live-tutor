// The microphone permission card (v0.7, docs/V05-ARCH.md §8 "左栏"; UI §3.8, PROTO §3.3; WP7-E).
//
// Shown in the left column while the microphone is denied (`micPermit = denied`) or missing (`absent`).
// A page cannot open the system settings, so the card shows where the switch is: the lock left of the
// address bar → allow the microphone. While it is up it watches the permission (`PermissionStatus.onchange`,
// and `window` focus as the fallback for browsers that never fire it): once the permission turns
// `granted` the microphone is opened again without another click. A missing microphone is retried when
// a device is plugged in (`devicechange`). "先打字" closes the card for this lesson; typing always works.
import { useEffect, useRef } from 'react';
import type { MicPermit } from './dockModel';

/** The part of `navigator.permissions` the card uses. */
export interface PermitQuery {
  query(d: { name: string }): Promise<{ state: string; onchange: ((this: unknown, ev: Event) => unknown) | null }>;
}

type Target = Pick<EventTarget, 'addEventListener' | 'removeEventListener'>;

export interface PermitWatch {
  /** navigator.permissions (absent in some browsers: then only focus rechecks are possible, and they report null) */
  permissions?: PermitQuery | null;
  /** where `focus` is listened for (window) */
  focusTarget?: Target | null;
  /** called with each state read (null = cannot be read) */
  onPermit(p: MicPermit | null): void;
}

export function toPermit(state: string | null | undefined): MicPermit | null {
  return state === 'granted' || state === 'denied' || state === 'prompt' ? state : null;
}

/**
 * Reads the microphone permission now, on every `change`, and on every focus of the window (one read at a
 * time). Returns the function that stops watching.
 */
export function watchMicPermit({ permissions, focusTarget, onPermit }: PermitWatch): () => void {
  let dead = false;
  let busy = false;
  let status: Awaited<ReturnType<PermitQuery['query']>> | null = null;
  const read = async (): Promise<void> => {
    if (busy || dead) return;
    busy = true;
    try {
      if (!permissions) return onPermit(null);
      const s = await permissions.query({ name: 'microphone' });
      if (dead) return;
      if (status !== s) {
        if (status) status.onchange = null;
        status = s;
        s.onchange = () => !dead && onPermit(toPermit(s.state));
      }
      onPermit(toPermit(s.state));
    } catch {
      if (!dead) onPermit(null); // Firefox before 2023, Safari: no "microphone" permission name
    } finally {
      busy = false;
    }
  };
  const onFocus = (): void => void read();
  focusTarget?.addEventListener('focus', onFocus);
  void read();
  return () => {
    dead = true;
    focusTarget?.removeEventListener('focus', onFocus);
    if (status) status.onchange = null;
  };
}

export interface MicCardProps {
  kind: 'denied' | 'absent';
  /** open the microphone again (also called by itself when the permission turns granted) */
  onRetry(): void;
  /** "先打字": close the card for this lesson */
  onClose(): void;
  /** test seams; default the browser's */
  permissions?: PermitQuery | null;
  focusTarget?: Target | null;
  devices?: Target | null;
}

const defaultPermissions = (): PermitQuery | null =>
  typeof navigator !== 'undefined' && navigator.permissions ? (navigator.permissions as unknown as PermitQuery) : null;

export function MicCard({ kind, onRetry, onClose, permissions, focusTarget, devices }: MicCardProps) {
  const retry = useRef(onRetry);
  retry.current = onRetry;
  useEffect(() => {
    let last: MicPermit | null = null;
    const stop = watchMicPermit({
      permissions: permissions === undefined ? defaultPermissions() : permissions,
      focusTarget: focusTarget === undefined ? (typeof window === 'undefined' ? null : window) : focusTarget,
      onPermit: (p) => {
        // retry once per turn to granted (the card goes away when the microphone opens)
        if (p === 'granted' && last !== 'granted') retry.current();
        last = p;
      },
    });
    const dev = devices === undefined ? (typeof navigator !== 'undefined' ? (navigator.mediaDevices ?? null) : null) : devices;
    const plugged = (): void => {
      if (kind === 'absent') retry.current();
    };
    dev?.addEventListener('devicechange', plugged);
    return () => {
      stop();
      dev?.removeEventListener('devicechange', plugged);
    };
  }, [kind, permissions, focusTarget, devices]);

  const denied = kind === 'denied';
  return (
    <div className="card lt-mic-card" role="alert" data-testid="mic-card" data-kind={kind}>
      <h3>{denied ? '麦克风被浏览器禁用了' : '找不到可用的麦克风'}</h3>
      {denied ? (
        <>
          <svg className="lt-mic-card-pic" viewBox="0 0 240 44" width="240" height="44" aria-hidden="true">
            <rect x="1" y="6" width="238" height="32" rx="16" fill="#f6f3ec" stroke="#e0dacd" />
            <g transform="translate(16 13)" stroke="#2563eb" strokeWidth="2" fill="none">
              <rect x="0" y="7" width="14" height="11" rx="2" fill="#e8efff" />
              <path d="M3 7V4.5a4 4 0 0 1 8 0V7" />
            </g>
            <text x="42" y="27" fontSize="12" fill="#6b7488">
              网站设置 → 麦克风 → 允许
            </text>
          </svg>
          <p>
            点地址栏左边的<strong>锁形图标</strong>，把「麦克风」改成<strong>允许</strong>。改好后回到这一页，麦克风会自己重新打开。
          </p>
        </>
      ) : (
        <p>插上耳机麦克风或外接麦克风后点「重试」。没有麦克风也能上课：打字提问、按空格打断都可以。</p>
      )}
      <p className="lt-mic-card-actions">
        <button type="button" onClick={() => onRetry()} data-testid="mic-retry">
          重试
        </button>
        <button type="button" className="plain" onClick={() => onClose()} data-testid="mic-card-close">
          先打字
        </button>
      </p>
    </div>
  );
}
