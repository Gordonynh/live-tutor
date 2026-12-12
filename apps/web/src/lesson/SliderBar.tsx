// SliderBar (v0.8, WP8-E; docs/V05-ARCH.md §9.4, docs/handoff/V08-0.md §3.3, docs/handoff/V08-E.md): the slider of
// a function graph whose `param` line gave its curves a `family`. A native <input type="range"> over the value
// indexes 0…n−1; moving it only calls `onSlide(i)`. The host switches the drawing locally (board runtime
// `slideTo(fig, i)` then `Player.render()`): no message goes up, nothing is recompiled, no request is made.
// Points, pieces, tables and the narration stay at the default value; "复位" goes back to it.
//
// This file imports no board runtime and no voice code on purpose: it cannot reach the network.
import type { AnyFig, PlotFamily, PlotFig } from '@lt/contracts';
import { useEffect, useState } from 'react';

const CSS = `
.slider-bar { display: flex; align-items: center; gap: 10px; padding: 6px 12px; border-radius: 10px; font-size: 14px;
  background: var(--lt-slider-bg, rgba(127,127,127,0.08)); border: 1px solid var(--line, rgba(127,127,127,0.3)); color: inherit; }
.slider-bar .name { flex: none; font-variant-numeric: tabular-nums; white-space: nowrap; }
.slider-bar .name i { font-family: 'Times New Roman', serif; font-size: 1.1em; }
.slider-bar input[type="range"] { flex: 1 1 auto; min-width: 120px; accent-color: var(--accent, #1c7ed6); }
.slider-bar .ends { flex: none; font-size: 12px; opacity: 0.7; font-variant-numeric: tabular-nums; }
.slider-bar button { flex: none; font: inherit; font-size: 12.5px; padding: 2px 8px; border-radius: 999px; cursor: pointer;
  border: 1px solid var(--line, rgba(127,127,127,0.4)); background: transparent; color: inherit; }
.slider-bar button[hidden] { display: none; }
`;

/** The slider of a figure: the family of its first curve that has one (one slider per figure); null = none. */
export function familyOf(fig: AnyFig | null | undefined): PlotFamily | null {
  if (!fig || fig.kind !== 'plot2d') return null;
  for (const c of Object.values(fig.curves)) if (c.family && c.family.values.length > 1) return c.family;
  return null;
}

/** Names of the lesson's figures that have a slider, in the lesson's order. */
export function sliderFigs(figs: Readonly<Record<string, AnyFig>>): string[] {
  return Object.keys(figs).filter((name) => familyOf(figs[name]) != null);
}

const SUB = '₀₁₂₃₄₅₆₇₈₉';

/**
 * Plain reading of the kernel's small LaTeX (a parameter name or an exact value) for the label and the screen
 * reader: `-\frac{3 \pi}{4}` → `−3π/4`, `a_{1}` → `a₁`, `\sqrt{2}` → `√2`.
 */
export function plainTex(tex: string): string {
  let s = tex.replace(/\\sqrt\{([^{}]*)\}/g, (_, a: string) => (/^\w+$/.test(a) ? `√${a}` : `√(${a})`));
  for (let k = 0; k < 4 && /\\d?frac\{/.test(s); k++) {
    s = s.replace(/\\d?frac\{([^{}]*)\}\{([^{}]*)\}/g, (_, a: string, b: string) => {
      const wrap = (t: string): string => (/^[\w\\π√.]+$/.test(t.replace(/\s+/g, '')) ? t : `(${t})`);
      return `${wrap(a)}/${wrap(b)}`;
    });
  }
  s = s
    .replace(/_\{(\d+)\}|_(\d)/g, (_, a?: string, b?: string) => [...(a ?? b ?? '')].map((d) => SUB[Number(d)]).join(''))
    .replace(/\\pi\b/g, 'π')
    .replace(/\\left|\\right/g, '')
    .replace(/\\cdot/g, '·')
    .replace(/\\,|\\ /g, ' ')
    .replace(/[{}]/g, '')
    .replace(/\\/g, '')
    .replace(/(\d)\s+π/g, '$1π')
    .replace(/\s+/g, ' ')
    .trim();
  return s.replace(/^-\s*/, '−').replace(/\(\s*-/g, '(−');
}

const clampIndex = (fam: PlotFamily, i: number): number => Math.min(fam.values.length - 1, Math.max(0, Math.round(i)));

export interface SliderBarProps {
  /** figure name (test id, aria label) */
  name: string;
  fig: PlotFig;
  /** value index to show; omitted = the bar keeps its own, starting at the default */
  value?: number;
  /** every move, with the new value index; the host switches the drawing locally and redraws */
  onSlide: (i: number) => void;
  /** caption before the parameter, default "调节" */
  caption?: string;
}

/** One figure's slider. Renders nothing when the figure has no family. */
export function SliderBar({ name, fig, value, onSlide, caption = '调节' }: SliderBarProps) {
  const fam = familyOf(fig);
  const [own, setOwn] = useState<number>(fam?.at ?? 0);
  // a new lesson (another figure object) starts again at its default
  useEffect(() => setOwn(familyOf(fig)?.at ?? 0), [fig]);
  if (!fam) return null;
  const i = clampIndex(fam, value ?? own);
  const param = plainTex(fam.tex);
  const say = (k: number): string => `${param} = ${plainTex(fam.labels[k] ?? String(fam.values[k]))}`;
  const move = (k: number): void => {
    const next = clampIndex(fam, k);
    setOwn(next);
    onSlide(next);
  };
  return (
    <div className="slider-bar" data-testid={`slider-${name}`} data-fig={name} data-index={i}>
      <style href="lt-slider-bar" precedence="default">
        {CSS}
      </style>
      <span className="name" aria-hidden="true">
        {caption} <i>{param}</i> = {plainTex(fam.labels[i] ?? String(fam.values[i]))}
      </span>
      <span className="ends" aria-hidden="true">{plainTex(fam.labels[0] ?? '')}</span>
      <input
        type="range"
        min={0}
        max={fam.values.length - 1}
        step={1}
        value={i}
        aria-label={`${caption} ${param}（图 ${name}）`}
        aria-valuetext={say(i)}
        onChange={(e) => move(Number(e.currentTarget.value))}
      />
      <span className="ends" aria-hidden="true">{plainTex(fam.labels[fam.labels.length - 1] ?? '')}</span>
      <button type="button" hidden={i === fam.at} onClick={() => move(fam.at)} title={`回到讲解用的值 ${say(fam.at)}`}>
        复位
      </button>
    </div>
  );
}

export interface SliderBarsProps {
  figs: Readonly<Record<string, AnyFig>>;
  /** only these figures (e.g. the ones on the board now); omitted = every figure with a slider */
  only?: ReadonlySet<string>;
  /** a slider moved: switch the figure locally (`slideTo(fig, i)`) and redraw (`Player.render()`) */
  onSlide: (name: string, fig: PlotFig, i: number) => void;
}

/** The sliders of a lesson, one row per figure that has one. Renders nothing when there are none. */
export function SliderBars({ figs, only, onSlide }: SliderBarsProps) {
  const names = sliderFigs(figs).filter((n) => !only || only.has(n));
  if (!names.length) return null;
  return (
    <div className="slider-bars" data-testid="slider-bars" data-lt-cover="" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {names.map((n) => (
        <SliderBar key={n} name={n} fig={figs[n] as PlotFig} onSlide={(i) => onSlide(n, figs[n] as PlotFig, i)} />
      ))}
    </div>
  );
}
