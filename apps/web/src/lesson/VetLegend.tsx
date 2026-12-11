// The vet legend (v0.5, docs/V05-ARCH.md §2.4.5, §8): top right of the lesson page, general tier only.
// It says what the marks at the end of board lines mean and how many of each this lesson has. A block's
// mark sits on the op that writes it (`Op.vet`, figures on the first op that places them), so the
// counts are the ops of the lesson's stanzas that carry a mark. When the second, independent reading
// of the problem did not give the same answer (`CalcFig.dual` differ / skipped) one more line says so.
// The exact tier shows no marks and no legend: everything there is a kernel slot by construction.
import type { Lesson } from '@lt/contracts';

export interface VetTally {
  ok: number;
  open: number;
}

/** Marked blocks of the lesson's stanzas (qa branches and live answers are not counted). */
export function vetCounts(lesson: Lesson): VetTally {
  const n: VetTally = { ok: 0, open: 0 };
  for (const s of lesson.stanzas) for (const u of s.utts) for (const op of u.ops) if (op.vet === 'ok' || op.vet === 'open') n[op.vet] += 1;
  return n;
}

/** The answer was not confirmed by the second reading of the problem (dual@v1). */
export function answerUnconfirmed(lesson: Lesson): boolean {
  return Object.values(lesson.figs).some((f) => f.kind === 'calc' && (f.dual === 'differ' || f.dual === 'skipped'));
}

/** FIX5 #4: the answer was read twice and the readings agreed (some calc block says `dual: agree`, none differs). */
export function answerConfirmed(lesson: Lesson): boolean {
  return !answerUnconfirmed(lesson) && Object.values(lesson.figs).some((f) => f.kind === 'calc' && f.dual === 'agree');
}

export const VET_TEXT = {
  ok: '✓ 已核验：按对题目的理解，内核或符号计算核对过',
  okDual: '（答案另经两次独立理解对上）',
  open: '未核验：没能自动核对，请自己检查',
  dual: '这道题的答案没有被独立确认',
} as const;

const CSS = `
.vet-legend { flex: none; position: relative; font-size: 12.5px; color: var(--muted); }
.vet-legend summary { list-style: none; cursor: pointer; display: flex; flex-direction: column; align-items: flex-end; gap: 1px; padding: 3px 10px; border-radius: 10px; border: 1px solid var(--line); background: var(--card); white-space: nowrap; }
.vet-legend summary::-webkit-details-marker { display: none; }
.vet-legend summary:hover { border-color: #cfc8b8; }
.vet-legend .counts { display: flex; gap: 10px; }
.vet-legend .ok { color: #1b7a3d; }
.vet-legend .open { color: #8a909c; }
.vet-legend .dual { color: var(--warm); font-size: 12px; }
.vet-legend .explain { position: absolute; right: 0; top: calc(100% + 6px); z-index: 20; width: 300px; margin: 0; padding: 10px 12px; border-radius: 10px; background: var(--card); color: var(--ink); line-height: 1.55; box-shadow: 0 6px 24px rgba(31, 42, 68, 0.14); white-space: normal; }
.vet-legend .explain p { margin: 0 0 6px; }
.vet-legend .explain p:last-child { margin: 0; }
`;

export function VetLegend({ lesson }: { lesson: Lesson }) {
  if (lesson.tier !== 'general') return null;
  const n = vetCounts(lesson);
  const dual = answerUnconfirmed(lesson);
  return (
    <details className="vet-legend" data-testid="vet-legend" data-ok={n.ok} data-open={n.open}>
      <style href="lt-vet-legend" precedence="default">
        {CSS}
      </style>
      <summary aria-label={`核验标记：已核验 ${n.ok} 处，未核验 ${n.open} 处${dual ? `；${VET_TEXT.dual}` : ''}。点开看说明`}>
        <span className="counts">
          <span className="ok" data-testid="vet-ok">
            ✓ 已核验 {n.ok}
          </span>
          <span className="open" data-testid="vet-open">
            未核验 {n.open}
          </span>
        </span>
        {dual && (
          <span className="dual" data-testid="vet-dual">
            {VET_TEXT.dual}
          </span>
        )}
      </summary>
      <div className="explain">
        <p>
          {VET_TEXT.ok}
          {answerConfirmed(lesson) ? VET_TEXT.okDual : ''}
        </p>
        <p>{VET_TEXT.open}</p>
        {dual && <p>{VET_TEXT.dual}：两次独立理解题目得到的答案不一致，答案那一行标「未核验」。</p>}
      </div>
    </details>
  );
}
