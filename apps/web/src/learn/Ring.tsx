// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/components/space/learning/ProgressRing.tsx. Changes: plain React and our CSS tokens (no Tailwind); the
// figure is 「掌握 n / m」 for screen readers; the accent colour only when the whole outline is mastered.
//
// WP13-9 (docs/V13-ARCH.md §1.2, §7.2 `Ring`): a path's (or a knowledge point's) mastery as a ring. A hairline arc in
// the page's ink with a small 「%」, so it reads as a quantity, not as an id or a button.
export interface RingProps {
  /** completion 0..1 */
  value: number;
  size?: number;
  stroke?: number;
  showLabel?: boolean;
  /** read aloud instead of the percentage */
  label?: string;
}

export function Ring({ value, size = 34, stroke = 2, showLabel = true, label }: RingProps) {
  const safe = Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const pct = Math.round(safe * 100);
  const done = safe >= 1;
  return (
    <span className={`ln-ring${done ? ' done' : ''}`} style={{ width: size, height: size }} role="img" aria-label={label ?? `掌握 ${pct}%`} data-testid="ring" data-value={pct}>
      <svg width={size} height={size} aria-hidden="true">
        <circle className="ln-ring-track" cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} />
        {safe > 0 && (
          <circle
            className="ln-ring-arc"
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={c}
            strokeDashoffset={c * (1 - safe)}
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
          />
        )}
      </svg>
      {showLabel && (
        <span className="ln-ring-n" aria-hidden="true">
          {pct}
          <small>%</small>
        </span>
      )}
    </span>
  );
}
