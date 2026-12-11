// Board colours (v0.6, docs/V05-ARCH.md §4.2 "主题"; RENDER §25): one immutable object instead of colour
// constants scattered over the renderers. Drawing code takes a `BoardTheme`; the page's CSS reads the same
// colours as custom properties (`themeVars`). Only the light theme ships in v0.6; the dark one is v0.8.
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

/** A theme with some keys replaced. */
export const makeTheme = (over: Partial<BoardTheme> = {}): BoardTheme => Object.freeze({ ...LIGHT_THEME, ...over });

/** The custom properties of a theme, as [name, value] pairs (set on the board root). */
export const themeVars = (theme: BoardTheme): [string, string][] => (Object.keys(THEME_VARS) as (keyof BoardTheme)[]).map((k) => [THEME_VARS[k], theme[k]]);

/** Ink of each text role. */
export function roleColors(theme: BoardTheme): Record<TextRole, string> {
  return { headline: theme.ink, derive: theme.ink, remark: theme.dim, conclusion: theme.red, term: theme.ink, quote: theme.dim };
}
