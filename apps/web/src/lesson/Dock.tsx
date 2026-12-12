// The dock (v0.7, docs/V05-ARCH.md §8 "底部操作坞"; UI §6; WP7-E): the mic button (on / muted / unavailable /
// starting), the voice bars, the interrupt button and the floating hint line. It draws `dockModel`'s view and
// nothing else; the page decides what a click means (micClick) and the voice layer does it.
//
// Without a session (the lesson's own branches) or without a microphone (`?mic=0`) the dock is the v0.6
// interrupt button alone, same element, same texts, so the pages and screenshots of v0.6 are unchanged.
// The typing line stays in the chat card (`T` focuses it); the space bar is the voice layer's (IME-safe).
import { useRef } from 'react';
import { buttonGate, micClick, micTitle, type DockView, type MicFrame, type MicView } from './dockModel';
import { VoiceBars } from './VoiceBars';

export interface DockProps {
  view: DockView;
  mic: MicView;
  /** the voice layer's frame tap (DockVoice.onFrame), when it has one */
  frames?: ((fn: MicFrame) => () => void) | null;
  listening: boolean;
  onMic(action: 'retry' | 'mute' | 'unmute'): void;
  onInterrupt(): void;
  /** test seam: the clock of the interrupt button's debounce */
  now?: () => number;
}

const MicIcon = ({ slash }: { slash: boolean }) => (
  <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
    <rect x="9" y="3" width="6" height="11" rx="3" fill={slash ? 'none' : 'currentColor'} />
    <path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" />
    {slash && <path d="M4 4l16 16" />}
  </svg>
);

const Spinner = () => (
  <svg className="lt-dock-spin" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
    <path d="M12 3a9 9 0 1 1-9 9" />
  </svg>
);

export function Dock({ view, mic, frames, listening, onMic, onInterrupt, now = () => Date.now() }: DockProps) {
  const lastClick = useRef<number | null>(null);
  const interrupt = (
    <button
      className={`interrupt ${listening ? 'on' : ''}`}
      onClick={() => {
        const t = now();
        if (!buttonGate(lastClick.current, t)) return;
        lastClick.current = t;
        onInterrupt();
      }}
      disabled={!view.interruptEnabled}
      data-testid="interrupt"
    >
      {view.interruptText}
      <kbd>空格</kbd>
    </button>
  );
  if (view.mic === 'hidden') return interrupt;

  const action = micClick(view, mic);
  const title = micTitle(view, mic);
  return (
    <div className="lt-dock" data-testid="dock" data-mic={view.mic}>
      <div className="lt-dock-mic">
        <button
          type="button"
          className={`lt-mic ${view.mic}${view.yourTurn ? ' turn' : ''}${view.pulse ? ' pulse' : ''}`}
          aria-label={view.micLabel}
          aria-describedby="lt-mic-status"
          title={title}
          disabled={!view.micEnabled}
          onClick={() => action && onMic(action)}
          data-testid="mic"
          data-recording={view.recording ? '1' : '0'}
        >
          {view.mic === 'starting' ? <Spinner /> : <MicIcon slash={view.mic !== 'on'} />}
          {view.recording && <i className="lt-mic-dot" aria-hidden="true" />}
        </button>
        <span id="lt-mic-status" className="lt-mic-text" role="status" data-testid="mic-status">
          {view.micText}
        </span>
      </div>
      {view.bars && (
        <span className="lt-bars-pill">
          <VoiceBars subscribe={frames ?? null} live={view.barsLive} />
        </span>
      )}
      {interrupt}
      {view.hint && (
        <p className={`lt-dock-hint ${view.hint.kind}`} role="status" data-testid="mic-hint" data-kind={view.hint.kind}>
          {view.hint.text}
        </p>
      )}
    </div>
  );
}

/** Styles of the dock and the permission card (the page puts them in its <style>). */
export const DOCK_CSS = `
.lt-dock { flex: none; position: relative; display: flex; align-items: center; gap: 10px; }
.lt-dock-mic { display: flex; flex-direction: column; align-items: center; gap: 2px; }
.lt-mic { position: relative; width: 46px; height: 46px; border-radius: 50%; display: grid; place-items: center; border: 2px solid var(--line); background: #fff; color: var(--muted); padding: 0; }
.lt-mic.on { border-color: var(--accent); background: var(--accent); color: #fff; }
.lt-mic.muted { border-color: #d7d1c4; background: #faf8f3; }
.lt-mic.denied { border-color: #f1c4a6; background: #fff6f0; color: var(--warm); }
.lt-mic.turn { box-shadow: 0 0 0 3px #fff, 0 0 0 5px var(--accent); }
.lt-mic.pulse::after { content: ''; position: absolute; inset: -2px; border-radius: 50%; border: 2px solid var(--accent); animation: lt-mic-pulse 1.6s ease-out infinite; pointer-events: none; }
@keyframes lt-mic-pulse { from { opacity: 0.6; transform: scale(1); } to { opacity: 0; transform: scale(1.6); } }
.lt-mic-dot { position: absolute; top: 1px; right: 1px; width: 10px; height: 10px; border-radius: 50%; background: #e03131; border: 2px solid #fff; }
.lt-mic-text { font-size: 11px; color: var(--muted); white-space: nowrap; max-width: 9em; overflow: hidden; text-overflow: ellipsis; }
.lt-dock[data-mic='on'] .lt-mic-text { color: var(--accent); }
.lt-bars-pill { display: inline-flex; width: 64px; height: 36px; padding: 0 6px; border-radius: 999px; background: #f6f3ec; }
.lt-bars { width: 100%; height: 100%; display: block; }
.lt-dock-spin { animation: lt-dock-spin 0.9s linear infinite; }
@keyframes lt-dock-spin { to { transform: rotate(360deg); } }
.lt-dock-hint { position: absolute; left: 0; bottom: calc(100% + 10px); margin: 0; padding: 6px 12px; border-radius: 10px; background: var(--ink); color: #fff; font-size: 13px; white-space: nowrap; box-shadow: 0 6px 18px rgba(31, 42, 68, 0.18); z-index: 6; }
.lt-dock-hint.unheard { left: auto; right: 0; background: var(--warm); }
.lt-dock-hint::after { content: ''; position: absolute; left: 18px; top: 100%; border: 6px solid transparent; border-top-color: var(--ink); }
.lt-dock-hint.unheard::after { left: auto; right: 24px; border-top-color: var(--warm); }
.lt-mic-card { flex: none; padding: 12px 16px; border: 1px solid #f1c4a6; background: #fffaf6; }
.lt-mic-card h3 { margin: 0 0 6px; font-size: 15px; color: var(--warm); }
.lt-mic-card p { margin: 6px 0 0; font-size: 13px; color: var(--muted); line-height: 1.6; }
.lt-mic-card-pic { display: block; max-width: 100%; height: auto; }
.lt-mic-card-actions { display: flex; gap: 8px; }
.lt-mic-card-actions button { border: 0; border-radius: 8px; padding: 4px 14px; background: var(--ink); color: #fff; font-size: 13px; }
.lt-mic-card-actions button.plain { background: transparent; color: var(--muted); border: 1px solid var(--line); }
@media (prefers-reduced-motion: reduce) { .lt-mic.pulse::after, .lt-dock-spin { animation: none; } }
`;
