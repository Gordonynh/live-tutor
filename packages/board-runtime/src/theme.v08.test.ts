// v0.8 (WP8-I) dark theme: DARK_THEME, the learner's choice, the page attribute, and the contrast of every colour the
// dark page shows — board inks, vet marks, emphasis, poll cards and the page chrome — read from app.css's dark block.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { EMPHASIS_ALT, EMPHASIS_COLORS, VET_COLORS } from './marks';
import {
  DARK_THEME, LIGHT_THEME, MIN_MARK_CONTRAST, MIN_TEXT_CONTRAST, THEME_PREF, THEME_VARS, THEMES, applyPageTheme, blend, contrastRatio,
  hexRgb, makeTheme, readThemeMode, roleColors, systemDark, themeNameOf, themeOf, themeVars, toThemeMode, watchSystemTheme, writeThemeMode,
  type BoardTheme,
} from './theme';

const CSS = readFileSync(resolve(import.meta.dirname, '../../../apps/web/src/app.css'), 'utf8');

/** Custom properties declared in the first rule whose selector is exactly `selector`. */
function vars(selector: string): Record<string, string> {
  const at = CSS.indexOf(`${selector} {`);
  if (at < 0) throw new Error(`no rule ${selector}`);
  const body = CSS.slice(CSS.indexOf('{', at) + 1, CSS.indexOf('}', at));
  const out: Record<string, string> = {};
  for (const m of body.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]!] = m[2]!.trim();
  return out;
}

const LIGHT = vars(':root');
const DARK = vars(':root[data-lt-theme="dark"]');
const CARD = vars(':root[data-lt-theme="dark"] .board :is(.lt-fig, .lt-pin, .lt-pic, .lt-table, .lt-tab, .lt-poll:has([data-stem]))');
const KEYS = Object.keys(LIGHT_THEME) as (keyof BoardTheme)[];
const TEXT_KEYS = KEYS.filter((k) => k !== 'paper');
/** a CSS value as #rrggbb (all the tokens checked here are opaque hex) */
const hex = (v: string | undefined): string => {
  if (!v || !/^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$/.test(v)) throw new Error(`not an opaque hex colour: ${v}`);
  return v;
};
const dark = (name: string): string => hex(DARK[name]);

describe('DARK_THEME', () => {
  it('has every key of the light theme and is frozen', () => {
    expect(Object.keys(DARK_THEME).sort()).toEqual(Object.keys(LIGHT_THEME).sort());
    expect(Object.isFrozen(DARK_THEME)).toBe(true);
    expect(THEMES).toEqual({ light: LIGHT_THEME, dark: DARK_THEME });
    for (const k of KEYS) expect(() => hexRgb(DARK_THEME[k])).not.toThrow();
  });

  it('keeps every ink at least 4.5:1 on its paper', () => {
    const got = Object.fromEntries(TEXT_KEYS.map((k) => [k, Number(contrastRatio(DARK_THEME[k], DARK_THEME.paper).toFixed(2))]));
    for (const k of TEXT_KEYS) expect(got[k], k).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    // the numbers the handoff reports
    expect(got).toEqual({ ink: 12.94, accent: 6.94, red: 7.31, blue: 6.94, green: 8.84, amber: 9.09, dim: 6.43 });
  });

  it('keeps the hierarchy: dim below ink, the paper a dark grey rather than black', () => {
    expect(contrastRatio(DARK_THEME.dim, DARK_THEME.paper)).toBeLessThan(contrastRatio(DARK_THEME.ink, DARK_THEME.paper) * 0.6);
    expect(DARK_THEME.paper.toLowerCase()).not.toBe('#000000');
    expect(DARK_THEME.ink.toLowerCase()).not.toBe('#ffffff');
    // a live answer (blue) still differs from ordinary ink, and its emphasis (amber) from blue
    expect(contrastRatio(DARK_THEME.blue, DARK_THEME.ink)).toBeGreaterThan(1.5);
    expect(contrastRatio(DARK_THEME.amber, DARK_THEME.blue)).toBeGreaterThan(1.2);
  });

  it('builds a theme on either base and gives role colours from it', () => {
    expect(makeTheme({ red: '#ff0000' }, DARK_THEME)).toEqual({ ...DARK_THEME, red: '#ff0000' });
    expect(makeTheme({})).toEqual(LIGHT_THEME); // the light base by default, as before
    expect(roleColors(DARK_THEME)).toMatchObject({ derive: DARK_THEME.ink, remark: DARK_THEME.dim, conclusion: DARK_THEME.red });
    expect(new Map(themeVars(DARK_THEME)).get('--lt-board-bg')).toBe(DARK_THEME.paper);
  });
});

describe('the board in the dark page (app.css)', () => {
  it('uses the dark paper for the board and the light theme on the light cards', () => {
    expect(dark('--lt-board-bg')).toBe(DARK_THEME.paper);
    expect(LIGHT['--lt-board-bg']).toBe(LIGHT_THEME.paper);
    for (const k of KEYS) expect(CARD[THEME_VARS[k]], k).toBe(LIGHT_THEME[k]);
    // v0.8 canvas: the problem card keeps its photo a photo (a little dimmer) and a typed problem on light paper
    expect(CSS).toContain(':root[data-lt-theme="dark"] .lt-matcard img { filter: brightness(0.9); }');
    expect(CSS).toContain(`:root[data-lt-theme="dark"] .lt-matcard .lt-typed { background: ${LIGHT_THEME.paper}; }`);
  });

  it('re-colours the vet marks: tick ≥ 3:1, 「未核验」 ≥ 4.5:1', () => {
    expect(CSS).toContain(':root[data-lt-theme="dark"] .board [data-vet="ok"] path { stroke: var(--lt-green); }');
    expect(CSS).toContain(':root[data-lt-theme="dark"] .board [data-vet="open"] text { fill: var(--lt-dim); }');
    expect(contrastRatio(DARK_THEME.green, DARK_THEME.paper)).toBeGreaterThanOrEqual(MIN_MARK_CONTRAST);
    expect(contrastRatio(DARK_THEME.dim, DARK_THEME.paper)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    // inside a light card the marks are the light theme's (tick 4.33, 「未核验」 in dim 5.64)
    expect(contrastRatio(LIGHT_THEME.green, LIGHT_THEME.paper)).toBeGreaterThanOrEqual(MIN_MARK_CONTRAST);
    expect(contrastRatio(LIGHT_THEME.dim, LIGHT_THEME.paper)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    // without the override the fixed colours would be: tick 3.69, 「未核验」 4.86 on the dark paper
    expect(VET_COLORS).toEqual({ ok: '#2b8a3e', open: '#868e96' });
  });

  it('re-colours emphasis by the constants marks.ts writes into the SVG', () => {
    expect(CSS).toContain(`.board [fill="${EMPHASIS_COLORS.stress}"] { fill: var(--lt-accent); }`);
    expect(CSS).toContain(`.board [stroke="${EMPHASIS_COLORS.rule}"] { stroke: var(--lt-accent); }`);
    const shade = CSS.match(new RegExp(`\\.board path\\[stroke="${EMPHASIS_COLORS.shade}"\\] \\{ stroke-opacity: ([\\d.]+); \\}`));
    expect(shade).not.toBeNull();
    const band = blend(EMPHASIS_COLORS.shade, DARK_THEME.paper, Number(shade![1]));
    // ink on the highlighter band, and the stressed / alternative emphasis inks on the paper
    expect(contrastRatio(DARK_THEME.ink, band)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    expect(contrastRatio(DARK_THEME.accent, DARK_THEME.paper)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    expect(contrastRatio(EMPHASIS_ALT, DARK_THEME.paper)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    expect(contrastRatio(EMPHASIS_COLORS.ring, DARK_THEME.paper)).toBeGreaterThanOrEqual(MIN_MARK_CONTRAST);
    // the light band at its own opacity (0.55) would leave ink at < 3:1
    expect(contrastRatio(DARK_THEME.ink, blend(EMPHASIS_COLORS.shade, DARK_THEME.paper, 0.55))).toBeLessThan(MIN_MARK_CONTRAST);
  });

  it('gives the on-board poll card letters a dark disc', () => {
    const m = CSS.match(/\.board \.lt-poll circle\[fill="#f1f3f7"\] \{ fill: (#[0-9a-f]{6}); \}/);
    expect(m).not.toBeNull();
    expect(contrastRatio(DARK_THEME.ink, m![1]!)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
  });

  it('keeps a live answer readable on the live box', () => {
    expect(contrastRatio(DARK_THEME.blue, dark('--lt-live-bg'))).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
    expect(contrastRatio(DARK_THEME.ink, dark('--lt-live-bg'))).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
  });
});

describe('the dark page chrome (app.css)', () => {
  it('redefines every colour token of the light page, nothing else', () => {
    const light = Object.keys(LIGHT).sort();
    const darkKeys = Object.keys(DARK).filter((k) => !k.startsWith('--poll-') && k !== '--edge-strong').sort();
    expect(darkKeys).toEqual(light);
  });

  it('defines every token the dark rules use', () => {
    const block = CSS.slice(CSS.indexOf(':root[data-lt-theme="dark"] {'));
    const used = new Set([...block.matchAll(/var\((--[\w-]+)\)/g)].map((m) => m[1]!));
    const boardVars = new Set(Object.values(THEME_VARS));
    for (const v of used) expect(v in DARK || boardVars.has(v), v).toBe(true);
  });

  it('keeps the light values these rules had before (no visual change in light)', () => {
    expect(LIGHT).toMatchObject({
      '--bg': '#f2efe8', '--card': '#ffffff', '--ink': '#1f2a44', '--muted': '#6b7488', '--accent': '#2563eb', '--warm': '#e8590c',
      '--on-accent': '#ffffff', '--on-ink': '#ffffff', '--warm-soft': '#ffe8d9', '--ok-ink': '#1b7a3d', '--ok-soft': '#dcf5e4',
      '--field': '#fcfbf8', '--sunk': '#f6f3ec', '--tutor-msg': '#f3f0e8', '--pill-bg': '#e9e5db', '--chip-bg': '#e4dfd3',
      '--track': '#e2ddd1', '--rest': '#a7adba', '--lt-live-bg': '#f3f7ff', '--lt-veil': 'rgba(255, 254, 251, 0.94)',
    });
    // outside the dark block the stylesheet names no colour but in token definitions (and one neutral shadow)
    const head = CSS.slice(0, CSS.indexOf('/* ---------- v0.8 dark theme'));
    const rules = head.replace(/:root \{[\s\S]*?\n\}/, '');
    expect(rules.match(/#[0-9a-fA-F]{3,8}\b/g)).toEqual(['#0002']);
  });

  // [foreground token, background token, minimum]
  const PAIRS: [string, string, number][] = [
    ['--ink', '--bg', 4.5], ['--ink', '--card', 4.5], ['--muted', '--card', 4.5], ['--muted', '--bg', 4.5], ['--accent', '--card', 4.5],
    ['--accent', '--bg', 4.5], ['--on-accent', '--accent', 4.5], ['--on-ink', '--ink', 4.5], ['--warm', '--warm-soft', 4.5],
    ['--warm', '--card', 4.5], ['--ok-ink', '--ok-soft', 4.5], ['--accent', '--accent-soft', 4.5], ['--muted', '--pill-bg', 4.5],
    ['--bad', '--card', 4.5], ['--ink', '--tutor-msg', 4.5], ['--ink', '--sunk', 4.5], ['--muted', '--step-bg', 4.5],
    ['--chip-ink', '--chip-bg', 4.5], ['--ink', '--field', 4.5], ['--ink', '--lt-board-bg', 4.5], ['--muted', '--lt-board-bg', 4.5],
    ['--rest', '--bg', 4.5], ['--rest', '--card', 4.5], // the unsaid rest of the caption: fainter than ink, still text (FIX8 #10)
    // poll card and its marks
    ['--ink', '--poll-bg', 4.5], ['--ink', '--poll-opt-bg', 4.5], ['--poll-tag-ink', '--poll-tag-bg', 4.5],
    ['--poll-badge-ink', '--poll-badge-bg', 4.5], ['--poll-right', '--poll-right-bg', 3], ['--poll-wrong', '--poll-wrong-bg', 3],
    ['--ink', '--poll-right-bg', 4.5], ['--ink', '--poll-wrong-bg', 4.5], ['--poll-right', '--poll-opt-bg', 3], ['--poll-wrong', '--poll-opt-bg', 3],
    ['--poll-hint', '--poll-hint-bg', 4.5], ['--muted', '--poll-off-bg', 4.5], ['--poll-off', '--card', 3], ['--poll-right', '--card', 3],
    ['--poll-hint', '--card', 3], ['--poll-edge', '--poll-bg', 1.2],
  ];

  it.each(PAIRS)('%s on %s ≥ %s:1', (fg, bg, min) => {
    expect(contrastRatio(dark(fg), dark(bg))).toBeGreaterThanOrEqual(min);
  });

  it('checks the fixed dark colours of the widgets too', () => {
    const fixed: [string, string, number][] = [
      ['#e6e3dc', '#3a2817', 4.5], // poll timer / polling pill text is --poll-tag-ink #ffb357; ink check for the frozen text
      ['#ffb357', '#3a2817', 4.5], // poll timer, polling pill, settings banner
      ['#8a92a1', '#1f2228', 4.5], // scheme rail: a finished part's title
      ['#7a8291', '#1f2228', 3], // … its brief (faint on purpose)
      ['#b8a4ff', '#2d2546', 4.5], ['#8cc3ff', '#1a2a3d', 4.5], ['#ff8fb8', '#3a1c29', 4.5], // settings tags
      ['#1f2a44', '#cfd5e0', 4.5], // settings primary button on hover (text --on-ink is #14161a, stricter)
      ['#14161a', '#cfd5e0', 4.5],
    ];
    for (const [fg, bg, min] of fixed) {
      expect(CSS.includes(fg) && CSS.includes(bg), `${fg} ${bg} in app.css`).toBe(true);
      expect(contrastRatio(fg, bg), `${fg} on ${bg}`).toBeGreaterThanOrEqual(min);
    }
  });
});

describe('the learner\'s choice and the page', () => {
  const store = (init: Record<string, string> = {}) => {
    const m = new Map(Object.entries(init));
    return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), m };
  };

  it('reads only auto / light / dark', () => {
    expect(THEME_PREF).toBe('lt.pref.theme');
    expect(toThemeMode('dark')).toBe('dark');
    expect(toThemeMode(' light ')).toBe('light');
    for (const v of ['Dark', '', 'night', 1, null, undefined, {}]) expect(toThemeMode(v)).toBe('auto');
    expect(readThemeMode(store())).toBe('auto');
    expect(readThemeMode(store({ 'lt.pref.theme': 'dark' }))).toBe('dark');
    expect(readThemeMode(store({ 'lt.pref.theme': 'purple' }))).toBe('auto');
    expect(readThemeMode(null)).toBe('auto');
    expect(readThemeMode({ getItem: () => { throw new Error('blocked'); } })).toBe('auto');
  });

  it('stores the checked choice and survives a failing store', () => {
    const s = store();
    expect(writeThemeMode('light', s)).toBe('light');
    expect(s.m.get('lt.pref.theme')).toBe('light');
    expect(writeThemeMode('sepia', s)).toBe('auto');
    expect(s.m.get('lt.pref.theme')).toBe('auto');
    expect(writeThemeMode('dark', { setItem: () => { throw new Error('quota'); } })).toBe('dark');
  });

  it('resolves auto by the system setting', () => {
    expect(themeNameOf('auto', true)).toBe('dark');
    expect(themeNameOf('auto', false)).toBe('light');
    expect(themeNameOf('light', true)).toBe('light');
    expect(themeNameOf('dark', false)).toBe('dark');
    expect(themeOf('auto', true)).toBe(DARK_THEME);
    expect(themeOf('light', true)).toBe(LIGHT_THEME);
  });

  const media = (dark: boolean) => {
    const listeners = new Set<(e: { matches: boolean }) => void>();
    const mq = {
      matches: dark,
      addEventListener: (_t: string, f: (e: { matches: boolean }) => void) => listeners.add(f),
      removeEventListener: (_t: string, f: (e: { matches: boolean }) => void) => listeners.delete(f),
    };
    const queries: string[] = [];
    return {
      win: { matchMedia: (q: string) => (queries.push(q), mq as unknown as MediaQueryList) },
      fire: (v: boolean) => { mq.matches = v; for (const f of listeners) f({ matches: v }); },
      listeners, queries,
    };
  };

  it('marks the page root with the theme name and colour scheme', () => {
    const root = { dataset: {} as Record<string, string>, style: {} as Record<string, string> } as unknown as HTMLElement;
    const m = media(true);
    expect(applyPageTheme('auto', { root, win: m.win })).toBe('dark');
    expect(root.dataset.ltTheme).toBe('dark');
    expect(root.style.colorScheme).toBe('dark');
    expect(m.queries).toEqual(['(prefers-color-scheme: dark)']);
    expect(applyPageTheme('light', { root, win: m.win })).toBe('light');
    expect(root.dataset.ltTheme).toBe('light');
    expect(applyPageTheme('auto', { root: null, win: null })).toBe('light'); // no document, no matchMedia
    expect(systemDark(null)).toBe(false);
    expect(systemDark({ matchMedia: () => { throw new Error('nope'); } })).toBe(false);
  });

  it('follows the system setting until unsubscribed', () => {
    const m = media(false);
    const seen: boolean[] = [];
    const stop = watchSystemTheme((d) => seen.push(d), m.win);
    m.fire(true);
    m.fire(false);
    stop();
    m.fire(true);
    expect(seen).toEqual([true, false]);
    expect(m.listeners.size).toBe(0);
    expect(watchSystemTheme(() => {}, null)()).toBeUndefined();
  });
});

describe('contrast helpers', () => {
  it('follow WCAG', () => {
    expect(contrastRatio('#000000', '#ffffff')).toBeCloseTo(21, 5);
    expect(contrastRatio('#777', '#777777')).toBeCloseTo(1, 5);
    expect(contrastRatio('#ffffff', '#000')).toBe(contrastRatio('#000', '#fff'));
    expect(hexRgb('#abc')).toEqual([0xaa, 0xbb, 0xcc]);
    expect(() => hexRgb('rgba(0,0,0,1)')).toThrow();
    expect(blend('#ffffff', '#000000', 0.5)).toBe('#808080');
    expect(blend('#123456', '#abcdef', 1)).toBe('#123456');
  });
});
