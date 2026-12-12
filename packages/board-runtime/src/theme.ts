// Board colours (v0.6, docs/V05-ARCH.md §4.2 "主题"; RENDER §25): one immutable object instead of colour
// constants scattered over the renderers. Drawing code takes a `BoardTheme`; the page's CSS reads the same
// colours as custom properties (`themeVars`).
//
// v0.8 (WP8-I): the dark theme. `DARK_THEME` has the same keys; every text colour keeps a WCAG contrast of at least
// 4.5:1 on its paper (`contrastRatio`, checked by theme.v08.test.ts together with the dark rules of app.css). The page
// picks a theme from the learner's choice `lt.pref.theme` (auto | light | dark; auto follows the system's
// `prefers-color-scheme`) and marks <html data-lt-theme="light|dark"> (`applyPageTheme`); app.css keys every dark rule
// on that attribute, so the page chrome and the board change together. Wiring (not in this file): the page calls
// `applyPageTheme(readThemeMode())` before its first render, gives `BoardView` the same theme (`themeOf`), follows
// `watchSystemTheme` while the choice is auto, and the menu writes the choice with `writeThemeMode`.
import type { TextRole } from '@lt/contracts';

export interface BoardTheme {
  /** default ink: derivations, headings, figure lines */
  ink: string;
  /** emphasis in a line (stress), the vet tick's neighbour colour, links */
  accent: string;
  /** conclusions, rings */
  red: string;
  /** a live answer's ink */
  blue: string;
  green: string;
  /** emphasis on a line that is itself blue */
  amber: string;
  /** remarks, quoted questions, frames of cards and tables */
  dim: string;
  /** the board's paper (a pinned figure covers the lines with it) */
  paper: string;
}

export const LIGHT_THEME: BoardTheme = Object.freeze({
  ink: '#1f2a44',
  accent: '#1c6fd1',
  red: '#c92a2a',
  blue: '#1c6fd1',
  green: '#2b8a3e',
  amber: '#f08c00',
  dim: '#5c677d',
  paper: '#fffefb',
});

/**
 * v0.8: chalk on a dark slate. The paper is a blue-grey, not black, and the ink a warm off-white, so a long lesson
 * does not glare; `dim` stays clearly below `ink`. Contrast on the paper (WCAG): ink 12.9, accent / blue 6.9,
 * red 7.3, green 8.8, amber 9.1, dim 6.4 (theme.v08.test.ts).
 */
export const DARK_THEME: BoardTheme = Object.freeze({
  ink: '#e9e6df',
  accent: '#79acf5',
  red: '#ff8f85',
  blue: '#79acf5',
  green: '#72d48c',
  amber: '#ffb357',
  dim: '#9ca4b3',
  paper: '#1e2127',
});

export type ThemeName = 'light' | 'dark';
/** The learner's choice: `auto` follows the system setting. */
export type ThemeMode = 'auto' | ThemeName;
export const THEME_MODES: readonly ThemeMode[] = Object.freeze(['auto', 'light', 'dark'] as const);
export const THEMES: Readonly<Record<ThemeName, BoardTheme>> = Object.freeze({ light: LIGHT_THEME, dark: DARK_THEME });

/** CSS custom property of every theme key. */
export const THEME_VARS: Readonly<Record<keyof BoardTheme, string>> = Object.freeze({
  ink: '--lt-ink',
  accent: '--lt-accent',
  red: '--lt-red',
  blue: '--lt-blue',
  green: '--lt-green',
  amber: '--lt-amber',
  dim: '--lt-dim',
  paper: '--lt-board-bg',
});

/** A theme with some keys replaced (`base`: light unless given). */
export const makeTheme = (over: Partial<BoardTheme> = {}, base: BoardTheme = LIGHT_THEME): BoardTheme => Object.freeze({ ...base, ...over });

/** The custom properties of a theme, as [name, value] pairs (set on the board root). */
export const themeVars = (theme: BoardTheme): [string, string][] => (Object.keys(THEME_VARS) as (keyof BoardTheme)[]).map((k) => [THEME_VARS[k], theme[k]]);

/** Ink of each text role. */
export function roleColors(theme: BoardTheme): Record<TextRole, string> {
  return { headline: theme.ink, derive: theme.ink, remark: theme.dim, conclusion: theme.red, term: theme.ink, quote: theme.dim };
}

// ---------- the learner's choice (lt.pref.theme) ----------

/** localStorage key of the choice, next to the other `lt.pref.*` (apps/web/src/lesson/prefs.ts). Local only. */
export const THEME_PREF = 'lt.pref.theme';

/** Only exactly one of THEME_MODES (trimmed); anything else is `auto`. */
export function toThemeMode(v: unknown): ThemeMode {
  const s = typeof v === 'string' ? v.trim() : '';
  return (THEME_MODES as readonly string[]).includes(s) ? (s as ThemeMode) : 'auto';
}

type ThemeStore = Pick<Storage, 'getItem' | 'setItem'>;

function defaultStore(): ThemeStore | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null; // storage blocked (privacy mode, sandboxed frame)
  }
}

/** The stored choice; missing, unreadable or unknown values give `auto`. */
export function readThemeMode(store: Pick<Storage, 'getItem'> | null = defaultStore()): ThemeMode {
  try {
    return toThemeMode(store?.getItem(THEME_PREF) ?? null);
  } catch {
    return 'auto';
  }
}

/** Stores the checked choice and returns it (it still applies to this page when storage fails). */
export function writeThemeMode(mode: unknown, store: Pick<Storage, 'setItem'> | null = defaultStore()): ThemeMode {
  const m = toThemeMode(mode);
  try {
    store?.setItem(THEME_PREF, m);
  } catch {
    /* quota or blocked storage */
  }
  return m;
}

// ---------- system setting and the page ----------

type MediaHost = { matchMedia?: (q: string) => MediaQueryList };
const DARK_QUERY = '(prefers-color-scheme: dark)';

function host(): MediaHost | null {
  return typeof window === 'undefined' ? null : (window as MediaHost);
}

/** Whether the system asks for dark colours (false where it cannot be read). */
export function systemDark(win: MediaHost | null = host()): boolean {
  try {
    return typeof win?.matchMedia === 'function' ? win.matchMedia(DARK_QUERY).matches : false;
  } catch {
    return false;
  }
}

/** The theme a choice gives, `dark` being the system setting. */
export const themeNameOf = (mode: ThemeMode, dark: boolean): ThemeName => (mode === 'auto' ? (dark ? 'dark' : 'light') : mode);
export const themeOf = (mode: ThemeMode, dark: boolean): BoardTheme => THEMES[themeNameOf(mode, dark)];

/**
 * Marks the page with the theme of `mode`: `data-lt-theme` and `color-scheme` on `root` (default <html>), which the
 * dark rules of app.css key on. Returns the theme name (also when there is no document, e.g. in Node).
 */
export function applyPageTheme(mode: ThemeMode, opts: { root?: HTMLElement | null; win?: MediaHost | null } = {}): ThemeName {
  const name = themeNameOf(toThemeMode(mode), systemDark(opts.win === undefined ? host() : opts.win));
  const root = opts.root === undefined ? (typeof document === 'undefined' ? null : document.documentElement) : opts.root;
  if (root) {
    root.dataset.ltTheme = name;
    root.style.colorScheme = name;
  }
  return name;
}

/** Calls `onChange(dark)` whenever the system setting changes; returns the unsubscribe function. */
export function watchSystemTheme(onChange: (dark: boolean) => void, win: MediaHost | null = host()): () => void {
  let mq: MediaQueryList | null = null;
  try {
    mq = typeof win?.matchMedia === 'function' ? win.matchMedia(DARK_QUERY) : null;
  } catch {
    mq = null;
  }
  if (!mq || typeof mq.addEventListener !== 'function') return () => {};
  const on = (e: MediaQueryListEvent): void => onChange(e.matches);
  mq.addEventListener('change', on);
  return () => mq!.removeEventListener('change', on);
}

// ---------- contrast (WCAG 2.x) ----------

/** Text needs this much contrast on its background; marks and other graphics need `MIN_MARK_CONTRAST`. */
export const MIN_TEXT_CONTRAST = 4.5;
export const MIN_MARK_CONTRAST = 3;

/** [r, g, b] 0–255 of `#rgb` / `#rrggbb`. */
export function hexRgb(hex: string): [number, number, number] {
  let h = hex.trim().replace(/^#/, '');
  if (h.length === 3) h = [...h].map((c) => c + c).join('');
  if (!/^[0-9a-fA-F]{6}$/.test(h)) throw new Error(`not a #rrggbb colour: ${hex}`);
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as [number, number, number];
}

/** `fg` at `alpha` over `bg`, as #rrggbb (a translucent stroke as the eye sees it on its paper). */
export function blend(fg: string, bg: string, alpha: number): string {
  const [a, b] = [hexRgb(fg), hexRgb(bg)];
  const t = Math.min(1, Math.max(0, alpha));
  return '#' + a.map((v, i) => Math.round(v * t + b[i]! * (1 - t)).toString(16).padStart(2, '0')).join('');
}

/** Relative luminance of a colour. */
export function luminance(hex: string): number {
  const lin = hexRgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * lin[0]! + 0.7152 * lin[1]! + 0.0722 * lin[2]!;
}

/** Contrast ratio of two colours, 1 … 21. */
export function contrastRatio(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}
