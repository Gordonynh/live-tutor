// FIX6 #4 (docs/handoff/FIX6.md): the page copy of a lesson is trimmed for every poll that is still open: a figure
// label, another poll's option or a qa sentence that states its answer is blanked or left out (the server's
// `boardscript.poll.trim_answers`). Once the session has closed a poll, the page fetches the copy again with its
// session id (`GET /api/lessons/{id}?session=…`): the labels and options come back. That copy is "opened"; every
// lesson the page hands to the player afterwards (a streamed stanza, a speed package) takes its figures and
// options from it, so nothing that came back is trimmed again.
import type { Lesson, Op, Poll } from '@lt/contracts';

/** `lesson` with the figures and poll options of `opened` (same lesson id); `lesson` itself when there is nothing to take. */
export function withOpened(lesson: Lesson, opened: Lesson | null): Lesson {
  if (!opened || opened.id !== lesson.id) return lesson;
  const figs = { ...lesson.figs };
  let changed = false;
  for (const [name, fig] of Object.entries(opened.figs)) {
    if (name in figs && JSON.stringify(figs[name]) !== JSON.stringify(fig)) {
      figs[name] = fig;
      changed = true;
    }
  }
  const polls = (lesson.polls ?? []).map((p): Poll => {
    const o = opened.polls?.find((x) => x.id === p.id);
    if (!o || JSON.stringify(o.opts ?? []) === JSON.stringify(p.opts ?? [])) return p;
    changed = true;
    const cards = new Map(o.ask.flatMap((u) => u.ops).filter((op) => op.k === 'poll').map((op) => [op.id, op]));
    const ask = p.ask.map((u) => ({
      ...u,
      ops: u.ops.map((op): Op => {
        const card = op.k === 'poll' ? cards.get(op.id) : undefined;
        return card && card.k === 'poll' && op.k === 'poll' ? { ...op, opts: card.opts } : op;
      }),
    }));
    return { ...p, opts: o.opts, ask };
  });
  if (!changed) return lesson;
  return { ...lesson, figs, ...(lesson.polls ? { polls } : {}) };
}

/** How much a copy shows of its figures and options (a trimmed label is an empty string): a later copy of the same
 * lesson that shows less was trimmed for more polls. */
export function openness(lesson: Lesson): number {
  return JSON.stringify(lesson.figs).length + JSON.stringify((lesson.polls ?? []).map((p) => p.opts ?? [])).length;
}
