// v1.1 (docs/V11-ARCH.md §7, WP11-7): the figure card under an answer that drew figures. The answer's static board
// (`AnswerBoard`, kept with the message) is drawn by the board runtime's own figure renderers, every op at progress 1:
// the figure drawn on in the lesson (its whole figure with the answer's additions) and the new figure `Y`. A click opens
// it larger; there a solid can be turned by dragging (double click resets). Nothing is fetched, nothing is logged.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import type { AnswerBoard, AnswerFig } from '@lt/contracts';
import { COLUMN_W, figRenderer, type FigOp, type FigOps } from '@lt/board-runtime';

/** Fixed words of the card. */
export const FIG_CARD_TEXT = {
  title: '回答里画的图',
  open: '点开看大图',
  close: '关闭',
  rotate: '拖动旋转，双击复位',
  newFig: '另画的图',
  onFig: (name: string) => `在图 ${name} 上接着画`,
} as const;

const f2 = (n: number): string => String(Math.round(n * 100) / 100);

/** Every entity of a figure, as a `fig.show` would name them (`body` / `all` and the parts). */
function wholeEnts(af: AnswerFig): string[] {
  const fig = af.fig;
  if (fig.kind === 'solid3d') return ['body', ...Object.values(fig.segs).map(([a, b]) => `${a}${b}`), ...Object.keys(fig.pts)];
  if (fig.kind === 'plane2d') return ['all'];
  return [];
}

/**
 * The static markup of one figure of an answer board: its renderer's SVG with every op at progress 1, and in front of
 * them a `fig.show` of the whole figure when it is a lesson figure drawn on (the answer's ops only name what it added
 * or pointed at) or when the answer never showed anything of it. Null for a kind this build cannot draw. Pure.
 */
export function figCardSvg(name: string, af: AnswerFig, turn: { dyaw: number; dpitch: number } = { dyaw: 0, dpitch: 0 }): { viewBox: string; html: string; kind: string; rotate: boolean } | null {
  const r = figRenderer(af.fig.kind);
  if (!r) return null;
  const ops: [FigOp, number][] = af.ops.map((op) => [{ ...op, fig: name } as FigOp, 1]);
  if (af.base != null || !ops.some(([op]) => op.k === 'fig.show')) {
    const ents = wholeEnts(af);
    if (ents.length) ops.unshift([{ id: `card:${name}`, at: 0, t: 0, dur: 1, k: 'fig.show', fig: name, ents } as FigOp, 1]);
  }
  const h = r.height(af.fig as never);
  if (!(h > 0)) return null;
  const box = { w: COLUMN_W, h, dyaw: turn.dyaw, dpitch: turn.dpitch };
  const done = ops as FigOps;
  const extra = r.extra?.(af.fig as never, done, box) ?? { top: 0, bottom: 0 };
  return {
    viewBox: `0 ${f2(-extra.top)} ${COLUMN_W} ${f2(h + extra.top + extra.bottom)}`,
    html: r.svg(af.fig as never, done, box),
    kind: af.fig.kind,
    rotate: r.drag === 'rotate',
  };
}

/** One figure: an SVG; `turnable` lets a solid be turned by dragging. */
function FigView({ name, af, turnable, width }: { name: string; af: AnswerFig; turnable: boolean; width: string }) {
  const [turn, setTurn] = useState({ dyaw: 0, dpitch: 0 });
  const drag = useRef<{ x: number; y: number; yaw: number; pitch: number } | null>(null);
  const out = figCardSvg(name, af, turn);
  if (!out) return null;
  const rotate = turnable && out.rotate;
  const down = (e: ReactPointerEvent<SVGSVGElement>): void => {
    drag.current = { x: e.clientX, y: e.clientY, yaw: turn.dyaw, pitch: turn.dpitch };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const move = (e: ReactPointerEvent<SVGSVGElement>): void => {
    const d = drag.current;
    if (!d) return;
    setTurn({ dyaw: d.yaw + (e.clientX - d.x) * 0.45, dpitch: Math.max(-80, Math.min(80, d.pitch + (e.clientY - d.y) * 0.35)) });
  };
  const up = (): void => void (drag.current = null);
  return (
    <figure className={`fig-card-fig lt-fig-${out.kind}`} data-fig={name} style={{ margin: 0 }}>
      <svg
        viewBox={out.viewBox}
        width={width}
        role="img"
        aria-label={af.base != null ? FIG_CARD_TEXT.onFig(name) : FIG_CARD_TEXT.newFig}
        style={{ display: 'block', overflow: 'visible', background: 'var(--lt-board-bg, #fffefb)', borderRadius: 8, ...(rotate ? { cursor: 'grab', touchAction: 'none' } : {}) }}
        dangerouslySetInnerHTML={{ __html: out.html }}
        {...(rotate
          ? { onPointerDown: down, onPointerMove: move, onPointerUp: up, onPointerCancel: up, onDoubleClick: () => setTurn({ dyaw: 0, dpitch: 0 }) }
          : {})}
      />
      <figcaption className="fig-card-cap" style={{ fontSize: 12, color: 'var(--muted, #6b7280)', marginTop: 2 }}>
        {af.base != null ? FIG_CARD_TEXT.onFig(name) : FIG_CARD_TEXT.newFig}
        {rotate ? `（${FIG_CARD_TEXT.rotate}）` : ''}
      </figcaption>
    </figure>
  );
}

/** The card under an answer: its figures small; a click shows them large. */
export function FigCard({ board }: { board: AnswerBoard }) {
  const [open, setOpen] = useState(false);
  const figs = Object.entries(board.figs).filter(([name, af]) => figCardSvg(name, af) !== null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  if (!figs.length) return null;
  return (
    <div className="bubble tutor fig-card" data-testid="fig-card" style={{ whiteSpace: 'normal', width: 'min(520px, 100%)' }}>
      <button
        type="button"
        className="fig-card-open"
        data-testid="fig-card-open"
        title={FIG_CARD_TEXT.open}
        aria-label={`${FIG_CARD_TEXT.title}，${FIG_CARD_TEXT.open}`}
        onClick={() => setOpen(true)}
        style={{ background: 'none', border: 0, padding: 0, margin: 0, font: 'inherit', color: 'inherit', textAlign: 'inherit', cursor: 'zoom-in', display: 'flex', flexWrap: 'wrap', gap: 8, width: '100%' }}
      >
        {figs.map(([name, af]) => (
          <FigView key={name} name={name} af={af} turnable={false} width="220" />
        ))}
      </button>
      {open && (
        <div
          className="fig-card-zoom"
          data-testid="fig-card-zoom"
          role="dialog"
          aria-modal="true"
          aria-label={FIG_CARD_TEXT.title}
          onClick={(e) => e.target === e.currentTarget && setOpen(false)}
          style={{ position: 'fixed', inset: 0, zIndex: 50, background: 'rgba(15, 23, 42, 0.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}
        >
          <div style={{ background: 'var(--card, #fff)', borderRadius: 14, padding: 16, maxWidth: 'min(1200px, 96vw)', maxHeight: '92vh', overflow: 'auto' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <strong>{FIG_CARD_TEXT.title}</strong>
              <button type="button" className="lc-secondary" data-testid="fig-card-close" onClick={() => setOpen(false)}>
                {FIG_CARD_TEXT.close}
              </button>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16 }}>
              {figs.map(([name, af]) => (
                <FigView key={name} name={name} af={af} turnable width="560" />
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
