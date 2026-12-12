// Menu (v0.6, docs/V05-ARCH.md §5.3, §5.5, §8; glossary §7): the lesson page's top-right menu. Playback speed
// (1 / 1.25 / 1.5, only the speeds this lesson was voiced for), tutor volume, and the board-vs-sound offset
// for Bluetooth headphones; every value is stored as `lt.pref.*` (prefs.ts) by the page. It also lists the
// keyboard shortcuts. v0.8: the colour theme (follow the system / light / dark, `lt.pref.theme`). Closes on Esc (focus back to the button), on a click outside, or when the focus leaves.
// Arrow keys inside the sliders change the value and are not passed on to the page.
import { useEffect, useId, useRef, useState, type FocusEvent, type KeyboardEvent } from 'react';
import type { ThemeMode } from '@lt/board-runtime';
import { SPEEDS, SYNC_MAX, SYNC_MIN, SYNC_STEP, VOLUME_STEP, speedLabel, syncLabel, type Prefs, type Speed } from './prefs';

export interface MenuProps {
  prefs: Prefs;
  /** speeds this lesson has a package for (always contains 1) */
  speeds: readonly Speed[];
  /** speed cannot change right now (an answer or a poll is on, or the lesson is not loaded) */
  speedLocked?: boolean;
  onSpeed: (s: Speed) => void;
  onVolume: (v: number) => void;
  onSyncMs: (ms: number) => void;
  /** v0.8: the colour theme the learner chose (`lt.pref.theme`); omitted = no theme section */
  theme?: ThemeMode;
  onTheme?: (m: ThemeMode) => void;
  /** chat client: 「先读一遍题目」 (`lt.pref.readFirst`); omitted = no such row */
  readFirst?: boolean;
  onReadFirst?: (on: boolean) => void;
}

/** v0.8 (WP8-I): the three theme choices of the menu, in order */
export const THEME_CHOICES: { mode: ThemeMode; label: string }[] = [
  { mode: 'auto', label: '跟随系统' },
  { mode: 'light', label: '浅色' },
  { mode: 'dark', label: '深色' },
];

/** Keys of the lesson page (§8; UI §19): none acts inside an input box or while an IME is composing. */
export const SHORTCUTS: { key: string; what: string }[] = [
  { key: '空格', what: '打断提问 / 继续讲' },
  { key: 'P', what: '播放 / 暂停' },
  { key: 'T', what: '到输入框打字' },
  { key: 'Esc', what: '关闭菜单或提示' },
];

const CSS = `
.lt-menu { position: relative; flex: none; }
.lt-menu > .open { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 10px; border: 1px solid var(--line); background: var(--card); color: var(--muted); }
.lt-menu > .open:hover, .lt-menu > .open[aria-expanded="true"] { color: var(--ink); border-color: #cfc8b8; }
.lt-menu .panel { position: absolute; right: 0; top: calc(100% + 8px); z-index: 40; width: min(300px, calc(100vw - 24px)); padding: 12px 14px 10px;
  border-radius: 14px; background: var(--card); border: 1px solid var(--line); box-shadow: 0 12px 34px rgba(31, 42, 68, 0.16); animation: menu-in 120ms ease-out; }
.lt-menu h4 { margin: 0 0 6px; font-size: 12.5px; font-weight: 600; color: var(--muted); display: flex; justify-content: space-between; align-items: baseline; }
.lt-menu h4 output { font-weight: 500; font-variant-numeric: tabular-nums; color: var(--ink); }
.lt-menu section + section { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--line); }
.lt-menu .speeds { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.lt-menu .speeds button { border: 1px solid var(--line); background: #fff; border-radius: 9px; padding: 5px 0; font-variant-numeric: tabular-nums; }
.lt-menu .speeds button[aria-checked="true"] { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.lt-menu input[type=range] { width: 100%; accent-color: var(--accent); }
.lt-menu .row { display: flex; align-items: center; gap: 8px; }
.lt-menu .row button { flex: none; border: 1px solid var(--line); background: #fff; border-radius: 8px; padding: 2px 10px; font-size: 12.5px; }
.lt-menu .help { margin: 4px 0 0; font-size: 12px; color: var(--muted); line-height: 1.45; }
.lt-menu dl { margin: 0; display: grid; grid-template-columns: auto 1fr; gap: 4px 10px; font-size: 12.5px; color: var(--muted); }
.lt-menu dt { text-align: right; }
@keyframes menu-in { from { opacity: 0; transform: translateY(-4px); } }
@media (prefers-reduced-motion: reduce) { .lt-menu .panel { animation: none; } }
`;

const SLIDER_KEYS = new Set(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown', ' ']);
/** the sliders keep their keys: the page's shortcuts (space, P, T) must not fire while one has the focus */
const keepKeys = (e: KeyboardEvent): void => {
  if (SLIDER_KEYS.has(e.key) || e.key.length === 1) e.stopPropagation();
};

export function Menu({ prefs, speeds, speedLocked, onSpeed, onVolume, onSyncMs, theme, onTheme, readFirst, onReadFirst }: MenuProps) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const away = (e: Event): void => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    // Esc closes it wherever the focus is (the page blurs clicked buttons, so the focus is often on the body)
    const esc = (e: globalThis.KeyboardEvent): void => {
      if (e.key !== 'Escape') return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);

  const onKey = (e: KeyboardEvent): void => {
    if (e.key === 'Escape' && open) {
      e.stopPropagation();
      setOpen(false);
      button.current?.focus();
    }
  };
  const onBlur = (e: FocusEvent): void => {
    if (open && box.current && !box.current.contains(e.relatedTarget as Node | null)) setOpen(false);
  };

  const pct = Math.round(prefs.volume * 100);
  return (
    <div className="lt-menu" ref={box} onKeyDown={onKey} onBlur={onBlur} data-testid="menu">
      <style href="lt-menu" precedence="default">
        {CSS}
      </style>
      <button ref={button} type="button" className="open" aria-haspopup="true" aria-expanded={open} aria-controls={id} aria-label="设置：倍速、音量、同步" title="倍速、音量、同步" onClick={() => setOpen((o) => !o)} data-testid="menu-open">
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
          <circle cx="5" cy="12" r="1.8" fill="currentColor" />
          <circle cx="12" cy="12" r="1.8" fill="currentColor" />
          <circle cx="19" cy="12" r="1.8" fill="currentColor" />
        </svg>
      </button>
      {open && (
        <div className="panel" id={id} role="dialog" aria-label="播放设置">
          <section>
            <h4 id={`${id}-speed`}>倍速</h4>
            <div className="speeds" role="radiogroup" aria-labelledby={`${id}-speed`}>
              {SPEEDS.map((s) => {
                const has = speeds.includes(s);
                return (
                  <button
                    key={s}
                    type="button"
                    role="radio"
                    aria-checked={prefs.speed === s}
                    disabled={!has || (speedLocked && prefs.speed !== s)}
                    title={has ? undefined : '这节课没有这一档的配音'}
                    onClick={() => prefs.speed !== s && onSpeed(s)}
                    data-speed={s}
                  >
                    {speedLabel(s)}
                  </button>
                );
              })}
            </div>
            {speeds.length < SPEEDS.length && <p className="help">没有配音的档位不能选。</p>}
          </section>
          <section>
            <h4>
              <label htmlFor={`${id}-vol`}>音量</label>
              <output htmlFor={`${id}-vol`}>{pct}%</output>
            </h4>
            <input
              id={`${id}-vol`}
              type="range"
              min={0}
              max={1}
              step={VOLUME_STEP}
              value={prefs.volume}
              onChange={(e) => onVolume(Number(e.target.value))}
              onKeyDown={keepKeys}
              aria-valuetext={`${pct}%`}
              data-testid="menu-volume"
            />
          </section>
          <section>
            <h4>
              <label htmlFor={`${id}-sync`}>板书与声音的同步</label>
              <output htmlFor={`${id}-sync`}>{syncLabel(prefs.syncMs)}</output>
            </h4>
            <div className="row">
              <input
                id={`${id}-sync`}
                type="range"
                min={SYNC_MIN}
                max={SYNC_MAX}
                step={SYNC_STEP}
                value={prefs.syncMs}
                onChange={(e) => onSyncMs(Number(e.target.value))}
                onKeyDown={keepKeys}
                aria-valuetext={syncLabel(prefs.syncMs)}
                data-testid="menu-sync"
              />
              <button type="button" disabled={prefs.syncMs === 0} onClick={() => onSyncMs(0)}>
                重置
              </button>
            </div>
            <p className="help">戴蓝牙耳机时板书可能比声音早：板书早就往右调。</p>
          </section>
          {theme && onTheme && (
            <section>
              <h4 id={`${id}-theme`}>颜色</h4>
              <div className="speeds" role="radiogroup" aria-labelledby={`${id}-theme`}>
                {THEME_CHOICES.map((c) => (
                  <button key={c.mode} type="button" role="radio" aria-checked={theme === c.mode} onClick={() => theme !== c.mode && onTheme(c.mode)} data-theme-mode={c.mode}>
                    {c.label}
                  </button>
                ))}
              </div>
            </section>
          )}
          {readFirst !== undefined && onReadFirst && (
            <section>
              <label className="row" style={{ fontSize: 13 }}>
                <input type="checkbox" checked={readFirst} onChange={(e) => onReadFirst(e.target.checked)} data-testid="menu-read-first" />
                先读一遍题目
              </label>
              <p className="help">下次打开课时生效；也可以随时点第 1 段回去听。</p>
            </section>
          )}
          <section>
            <h4>快捷键</h4>
            <dl>
              {SHORTCUTS.map((k) => (
                <div key={k.key} style={{ display: 'contents' }}>
                  <dt>
                    <kbd>{k.key}</kbd>
                  </dt>
                  <dd style={{ margin: 0 }}>{k.what}</dd>
                </div>
              ))}
            </dl>
          </section>
        </div>
      )}
    </div>
  );
}
