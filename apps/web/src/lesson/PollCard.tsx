// PollCard (v0.6, docs/V05-ARCH.md §3.4, §8; glossary §7; docs/handoff/V06-A.md §2.2): the question the tutor
// is asking, at the bottom of the board while the poll is on. For a choice poll it holds the options as
// `<button aria-pressed>`; they can be pressed only once the card (`OpPoll` in the first question sentence)
// has been written out, and only while the tutor waits for an answer. A judged pick gets a tick or a cross
// (shape as well as colour), and the result is announced through an `aria-live` line. Which option is right
// is never on the page: ticks and crosses come only from `poll.result` (its `pick`).
//
// The module also holds the pure poll helpers the lesson page uses (which poll follows a stanza, when the
// card is written, how a finished poll colours its stanza in the scheme rail).
import { useMemo } from 'react';
import type { Lesson, OpPoll, Poll, PollResult, Run } from '@lt/contracts';
import { typesetMath } from '@lt/board-runtime';

// ---------------------------------------------------------------- helpers

/** The polls asked after `stanza`, in lesson order (normally one). */
export function pollsAfter(lesson: Lesson | null, stanza: string | null): Poll[] {
  if (!lesson || !stanza) return [];
  return (lesson.polls ?? []).filter((p) => p.after === stanza);
}

/** The poll a sentence belongs to, by its id (`poll.<id>.<group>.u<n>`, V06-A §2.1); null for other sentences. */
export function pollOfUtt(utt: string | null | undefined): string | null {
  const m = utt ? /^poll\.([^.]+)\./.exec(utt) : null;
  return m ? m[1]! : null;
}

/** The choice card op and the question sentence that writes it. */
export function cardOp(poll: Poll): { utt: string; op: OpPoll } | null {
  for (const u of poll.ask) for (const op of u.ops) if (op.k === 'poll') return { utt: u.id, op };
  return null;
}

/**
 * The card is written out when the playing sentence is past the card op's end (`at` ms into `utt`), or
 * the sentence playing is a later one of the poll. Open polls have no card: always "written".
 */
export function cardWritten(poll: Poll, utt: string | null, ms: number): boolean {
  const card = cardOp(poll);
  if (!card) return true;
  const ids = [...poll.ask, ...poll.hint].map((u) => u.id);
  const at = utt ? ids.indexOf(utt) : -1;
  const cardAt = ids.indexOf(card.utt);
  if (at < 0) return false;
  if (at > cardAt) return true;
  return at === cardAt && ms >= card.op.t + card.op.dur;
}

/** The question as a line of runs: the card's stem, or the first question sentence. */
export function pollStem(poll: Poll): Run[] {
  const card = cardOp(poll);
  if (card && card.op.stem.length) return card.op.stem;
  return [{ t: 'text', s: poll.ask[0]?.say ?? '' }];
}

export const stemText = (runs: Run[]): string => runs.map((r) => r.s).join('');

/** How a finished poll colours its stanza in the scheme rail (§8: right / right after a hint / revealed). */
export type RailMark = 'right' | 'hinted' | 'revealed' | 'skipped';

/** The rail mark once a result ends the poll; null while the poll goes on. */
export function railMark(r: Pick<PollResult, 'outcome' | 'play' | 'tries'>): RailMark | null {
  if (r.outcome === 'skipped') return 'skipped';
  if (r.play === 'right') return r.tries > 0 ? 'hinted' : 'right';
  if (r.play === 'reveal') return 'revealed';
  return null;
}

export const RAIL_TEXT: Record<RailMark, string> = {
  right: '答对了',
  hinted: '提示后答对',
  revealed: '看了答案',
  skipped: '没有作答',
};

/** CSS for the scheme rail's poll colours (the rail marks its items with `data-poll`). */
export const RAIL_CSS = `
.scheme-rail li[data-poll] .title::after { content: attr(data-poll-text); margin-left: 6px; font-size: 11.5px; font-weight: 500; padding: 0 6px; border-radius: 999px; }
.scheme-rail li[data-poll="right"] .dot { background: #16a34a; border-color: #16a34a; box-shadow: none; }
.scheme-rail li[data-poll="right"] .title::after { background: #dcfce7; color: #15803d; }
.scheme-rail li[data-poll="hinted"] .dot { background: #d97706; border-color: #d97706; box-shadow: none; }
.scheme-rail li[data-poll="hinted"] .title::after { background: #fef3c7; color: #b45309; }
.scheme-rail li[data-poll="revealed"] .dot, .scheme-rail li[data-poll="skipped"] .dot { background: #9ca3af; border-color: #9ca3af; box-shadow: none; }
.scheme-rail li[data-poll="revealed"] .title::after, .scheme-rail li[data-poll="skipped"] .title::after { background: #f3f4f6; color: #6b7280; }
`;

/** Ticks and crosses so far, by letter, from the results of this poll that named a pick. */
export function pickMarks(results: PollResult[]): Record<string, 'right' | 'wrong'> {
  const out: Record<string, 'right' | 'wrong'> = {};
  for (const r of results) {
    if (!r.pick) continue;
    if (r.outcome === 'right') out[r.pick] = 'right';
    else if (r.outcome === 'wrong') out[r.pick] = 'wrong';
  }
  return out;
}

/** What the live region says after a result (§8; UI §28-9: the outcome must be announced, not only drawn). */
export function resultLine(r: Pick<PollResult, 'outcome' | 'play'>): string {
  switch (r.outcome) {
    case 'right':
      return '回答正确';
    case 'wrong':
      return r.play === 'reveal' ? '回答错误，听一下答案' : '回答错误，再想想';
    case 'timeout':
      return r.play === 'reveal' ? '时间到了，听一下答案' : '时间到了，给你一个提示';
    case 'unclear':
      return '没有听清答案';
    case 'question':
      return '先回答你的问题';
    case 'skipped':
      return '这道题先不作答';
    default:
      return '';
  }
}

// ---------------------------------------------------------------- component

const CSS = `
.poll-card { position: absolute; left: 50%; bottom: 14px; transform: translateX(-50%); z-index: 4; width: min(560px, calc(100% - 28px));
  padding: 12px 14px 12px; border-radius: 14px; background: #fffdf7; border: 1.5px solid #e9dfc7; box-shadow: 0 8px 26px rgba(31, 42, 68, 0.14); }
.poll-card .stem { margin: 0 0 8px; font-size: 16px; line-height: 1.5; color: var(--ink); }
.poll-card .stem .tag { display: inline-block; margin-right: 8px; padding: 0 8px; border-radius: 999px; background: #fff1dc; color: #b45309; font-size: 12px; vertical-align: 2px; }
.poll-card .opts { display: grid; gap: 8px; }
.poll-card .opt { position: relative; display: flex; align-items: center; gap: 12px; min-height: 42px; width: 100%; text-align: left; padding: 6px 44px 6px 8px;
  border-radius: 10px; border: 1.5px solid #ddd3bd; background: #fff; color: var(--ink); }
.poll-card .opt:hover:not(:disabled) { border-color: var(--accent); }
.poll-card .opt:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.poll-card .opt[aria-pressed="true"] { border-color: var(--accent); background: var(--accent-soft); }
.poll-card .opt:disabled { opacity: 1; cursor: default; }
.poll-card .opt.waiting:disabled { opacity: 0.55; }
.poll-card .badge { flex: none; width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center; background: #f1ead9; font-size: 13px; font-weight: 700; color: #6b5b3a; }
.poll-card .val { min-width: 0; font-size: 17px; }
.poll-card .val svg { vertical-align: middle; }
.poll-card .mark { position: absolute; right: 12px; top: 50%; margin-top: -10px; }
.poll-card .opt[data-mark="right"] { border-color: #16a34a; background: #f0fdf4; }
.poll-card .opt[data-mark="wrong"] { border-color: #dc2626; background: #fef2f2; }
.poll-card .remark { margin: 8px 0 0; font-size: 12.5px; color: var(--muted); }
.poll-card .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
`;

function MathRun({ tex, size = 17 }: { tex: string; size?: number }) {
  const svg = useMemo(() => {
    try {
      const m = typesetMath(tex);
      if (!m.body) return null;
      return `<svg width="${(m.w * size).toFixed(2)}" height="${((m.h + m.d) * size).toFixed(2)}" viewBox="${m.viewBox}" style="vertical-align:${(-m.d * size).toFixed(2)}px" aria-hidden="true">${m.body}</svg>`;
    } catch {
      return null;
    }
  }, [tex, size]);
  return svg ? <span dangerouslySetInnerHTML={{ __html: svg }} /> : <span>{tex}</span>;
}

const TICK = (
  <svg className="mark" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
    <path d="M3 10.5l4.5 4.5L17 5" fill="none" stroke="#16a34a" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);
const CROSS = (
  <svg className="mark" viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
    <path d="M4.5 4.5l11 11M15.5 4.5l-11 11" fill="none" stroke="#dc2626" strokeWidth="2.5" strokeLinecap="round" />
  </svg>
);

export interface PollCardProps {
  poll: Poll;
  /** the card op has been written out (choice) */
  written: boolean;
  /** the tutor waits for an answer now (no reply in flight, nothing playing) */
  waiting: boolean;
  /** results of this poll so far, oldest first */
  results: PollResult[];
  /** the letter tapped and not judged yet */
  pending: string | null;
  onPick: (letter: string) => void;
  /** shown under the options (e.g. the offline sentence) */
  remark?: string | null;
}

export function PollCard({ poll, written, waiting, results, pending, onPick, remark }: PollCardProps) {
  const stem = pollStem(poll);
  const marks = pickMarks(results);
  const last = results[results.length - 1];
  const done = !!last && railMark(last) !== null;
  const opts = poll.kind === 'choice' ? (poll.opts ?? cardOp(poll)?.op.opts ?? []) : [];
  const label = stemText(stem) || '课堂提问';
  return (
    <div className="poll-card" role="group" aria-label={label} data-lt-cover="" data-testid="poll-card" data-poll={poll.id} data-kind={poll.kind} data-written={written ? '1' : '0'}>
      <style href="lt-poll-card" precedence="default">
        {CSS}
      </style>
      <p className="stem">
        <span className="tag">{poll.kind === 'choice' ? '选一选' : '想一想'}</span>
        {stem.map((r, i) => (r.t === 'math' ? <MathRun key={i} tex={r.s} size={16} /> : <span key={i}>{r.s}</span>))}
      </p>
      {opts.length > 0 && (
        <div className="opts">
          {opts.map((o) => {
            const mark = marks[o.letter];
            const can = written && waiting && !done && pending === null && mark !== 'wrong';
            return (
              <button
                key={o.letter}
                type="button"
                className={`opt${can ? '' : ' waiting'}`}
                aria-pressed={pending === o.letter || !!mark}
                aria-label={`${o.letter}. ${o.spoken || o.tex}${mark === 'right' ? '，回答正确' : mark === 'wrong' ? '，回答错误' : ''}`}
                title={can ? `选 ${o.letter}` : written ? undefined : '题目写完才能选'}
                disabled={!can}
                data-letter={o.letter}
                data-mark={mark ?? undefined}
                onClick={() => can && onPick(o.letter)}
              >
                <span className="badge">{o.letter}</span>
                <span className="val">{o.tex ? <MathRun tex={o.tex} /> : o.spoken}</span>
                {mark === 'right' ? TICK : mark === 'wrong' ? CROSS : null}
              </button>
            );
          })}
        </div>
      )}
      {poll.kind === 'open' && waiting && <p className="remark">说出答案，或者在左下的输入框里打字。</p>}
      {remark && <p className="remark" data-testid="poll-remark">{remark}</p>}
      <p className="sr" aria-live="polite" data-testid="poll-live">
        {last ? resultLine(last) : ''}
      </p>
    </div>
  );
}
