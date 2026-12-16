// Which questions and answers of a lesson the session thread keeps (docs/handoff/CHAT.md). The lesson page feeds it
// the voice bridge's events; it calls `save` with what is to be appended. Only text: never audio, and nothing is logged.
//
// * A typed question (or a chip) is saved when the tutor takes it up (`commit`), its answer when the turn ends or the
//   next question cuts in (as before).
// * A spoken question is held until its answer is complete (`turn.end`), then both are saved, marked `spoken`. A spoken
//   turn that gets no answer saves nothing: cancelled (no commit), answered by the lesson's `_fallback` branch, cut off
//   by the next question, or ended with no sentence.
// * v1.1 (docs/V11-ARCH.md §7): an answer that drew figures is saved with its static board (`AnswerBoard`, from
//   `player.answerBoard(turn)`), taken when the answer is saved: at `turn.end`, or when the next question cuts in (the
//   player still has that answer then). Questions never carry one; an answer without figures has none.
import type { AnswerBoard } from '@lt/contracts';

export type QaKind = 'ask' | 'answer';
/** `board`: only on an answer that drew figures */
export type QaSave = (kind: QaKind, text: string, spoken: boolean, board?: AnswerBoard) => void;
/** the static board of the answer to turn `turn` (null: unnumbered, the current answer); null when it drew nothing */
export type QaBoard = (turn: number | null) => AnswerBoard | null;

export interface QaCapture {
  /** the text box (or a chip) sent this question; kept until the tutor takes it up */
  typed(text: string): void;
  /** the bridge resumed the lesson without taking a question up */
  resume(): void;
  /** the tutor took a question up: `text` is what was typed or recognised, `qa` the lesson branch answering it,
   *  `turn` the answer's number (`ruling.turn`; v1.1: finds its board) */
  commit(text: string, qa: string | null, turn?: number | null): void;
  /** a sentence of the answer */
  utt(say: string): void;
  /** the answer turn ended */
  turnEnd(): void;
}

export function qaCapture(save: QaSave, boardOf?: QaBoard): QaCapture {
  let typed: string | null = null;
  /** the turn being answered: its question (spoken ones only, typed ones are saved at once), the answer so far and
   *  its number */
  let turn: { spoken: string | null; answer: string[]; n: number | null } | null = null;

  const answer = (text: string, spoken: boolean, n: number | null): void => {
    let board: AnswerBoard | null = null;
    try {
      board = boardOf?.(n) ?? null;
    } catch {
      board = null; // the text is kept whatever happens to the drawing
    }
    if (board) save('answer', text, spoken, board);
    else save('answer', text, spoken);
  };

  /** `done`: the turn ran to its end (not cut off by the next question) */
  const close = (done: boolean): void => {
    const t = turn;
    turn = null;
    if (!t) return;
    const text = t.answer.join('').trim();
    if (!text) return;
    if (t.spoken === null) answer(text, false, t.n);
    else if (done) {
      save('ask', t.spoken, true);
      answer(text, true, t.n);
    }
  };

  return {
    typed(text) {
      typed = text.trim() || null;
    },
    resume() {
      typed = null; // a typed question that was not taken up is not kept
    },
    commit(text, qa, n = null) {
      close(false);
      if (typed) {
        save('ask', typed, false);
        turn = { spoken: null, answer: [], n };
      } else {
        const said = text.trim();
        if (said && qa !== '_fallback') turn = { spoken: said, answer: [], n };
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
