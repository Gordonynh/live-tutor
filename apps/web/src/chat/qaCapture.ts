// Which questions and answers of a lesson the session thread keeps (docs/handoff/CHAT.md). The lesson page feeds it
// the voice bridge's events; it calls `save` with what is to be appended. Only text: never audio, and nothing is logged.
//
// * A typed question (or a chip) is saved when the tutor takes it up (`commit`), its answer when the turn ends or the
//   next question cuts in (as before).
// * A spoken question is held until its answer is complete (`turn.end`), then both are saved, marked `spoken`. A spoken
//   turn that gets no answer saves nothing: cancelled (no commit), answered by the lesson's `_fallback` branch, cut off
//   by the next question, or ended with no sentence.

export type QaKind = 'ask' | 'answer';
export type QaSave = (kind: QaKind, text: string, spoken: boolean) => void;

export interface QaCapture {
  /** the text box (or a chip) sent this question; kept until the tutor takes it up */
  typed(text: string): void;
  /** the bridge resumed the lesson without taking a question up */
  resume(): void;
  /** the tutor took a question up: `text` is what was typed or recognised, `qa` the lesson branch answering it */
  commit(text: string, qa: string | null): void;
  /** a sentence of the answer */
  utt(say: string): void;
  /** the answer turn ended */
  turnEnd(): void;
}

export function qaCapture(save: QaSave): QaCapture {
  let typed: string | null = null;
  /** the turn being answered: its question (spoken ones only, typed ones are saved at once) and the answer so far */
  let turn: { spoken: string | null; answer: string[] } | null = null;

  /** `done`: the turn ran to its end (not cut off by the next question) */
  const close = (done: boolean): void => {
    const t = turn;
    turn = null;
    if (!t) return;
    const answer = t.answer.join('').trim();
    if (!answer) return;
    if (t.spoken === null) save('answer', answer, false);
    else if (done) {
      save('ask', t.spoken, true);
      save('answer', answer, true);
    }
  };

  return {
    typed(text) {
      typed = text.trim() || null;
    },
    resume() {
      typed = null; // a typed question that was not taken up is not kept
    },
    commit(text, qa) {
      close(false);
      if (typed) {
        save('ask', typed, false);
        turn = { spoken: null, answer: [] };
      } else {
        const said = text.trim();
        if (said && qa !== '_fallback') turn = { spoken: said, answer: [] };
      }
      typed = null;
    },
    utt(say) {
      turn?.answer.push(say);
    },
    turnEnd() {
      close(true);
    },
  };
}
