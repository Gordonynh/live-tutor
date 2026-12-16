// What the session thread keeps of the lesson's questions and answers (qaCapture.ts): typed ones as before, spoken ones
// once answered, nothing for a spoken turn without an answer.
import { describe, expect, it } from 'vitest';
import type { AnswerBoard } from '@lt/contracts';
import { qaCapture } from './qaCapture';

const make = () => {
  const saved: [string, string, boolean][] = [];
  return { saved, qa: qaCapture((kind, text, spoken) => void saved.push([kind, text, spoken])) };
};

describe('qaCapture', () => {
  it('a typed question is saved when taken up, its answer when the turn ends', () => {
    const { saved, qa } = make();
    qa.typed(' 为什么要移项 ');
    qa.commit('为什么要移项', null);
    expect(saved).toEqual([['ask', '为什么要移项', false]]);
    qa.utt('为了把未知数');
    qa.utt('放到一边。');
    qa.turnEnd();
    expect(saved).toEqual([
      ['ask', '为什么要移项', false],
      ['answer', '为了把未知数放到一边。', false],
    ]);
  });

  it('a typed question that is not taken up is not kept', () => {
    const { saved, qa } = make();
    qa.typed('这里没懂');
    qa.resume();
    qa.commit('', null);
    qa.utt('……');
    qa.turnEnd();
    expect(saved).toEqual([]);
  });

  it('a spoken question and its answer are saved together, marked spoken, once the answer is complete', () => {
    const { saved, qa } = make();
    qa.commit('这一步的 2 是哪来的', null);
    qa.utt('是两边同时乘以 2 ');
    expect(saved).toEqual([]);
    qa.turnEnd();
    expect(saved).toEqual([
      ['ask', '这一步的 2 是哪来的', true],
      ['answer', '是两边同时乘以 2', true],
    ]);
    qa.turnEnd(); // a second end of the same turn adds nothing
    expect(saved).toHaveLength(2);
  });

  it('a spoken turn without an answer saves nothing', () => {
    const { saved, qa } = make();
    // cancelled while listening: the bridge resumes, no commit
    qa.resume();
    // answered by the lesson's _fallback branch
    qa.commit('那个怎么算', '_fallback');
    qa.utt('这个问题我们课后再看。');
    qa.turnEnd();
    // the turn ended without a sentence
    qa.commit('再说一遍', null);
    qa.turnEnd();
    // nothing recognised
    qa.commit('  ', null);
    qa.utt('嗯？');
    qa.turnEnd();
    expect(saved).toEqual([]);
  });

  it('a spoken answer cut off by the next question is dropped; a typed one keeps what was said', () => {
    const { saved, qa } = make();
    qa.commit('第一问', null);
    qa.utt('先看');
    qa.typed('等一下');
    qa.commit('等一下', null);
    qa.utt('好的，');
    qa.commit('第三问', null); // spoken, cuts the typed answer off
    qa.utt('答案是三。');
    qa.turnEnd();
    expect(saved).toEqual([
      ['ask', '等一下', false],
      ['answer', '好的，', false],
      ['ask', '第三问', true],
      ['answer', '答案是三。', true],
    ]);
  });

  // v1.1 (docs/V11-ARCH.md §7): an answer that drew figures is saved with the player's board of its turn
  const BOARD = { v: 1, figs: {} } as unknown as AnswerBoard;
  const withBoards = (boards: Record<number, AnswerBoard>) => {
    const saved: unknown[][] = [];
    const asked: (number | null)[] = [];
    const qa = qaCapture(
      (...args) => void saved.push(args),
      (turn) => {
        asked.push(turn);
        return turn !== null ? (boards[turn] ?? null) : null;
      },
    );
    return { saved, asked, qa };
  };

  it('v1.1: the answer carries the board of its turn; the question and an answer without figures carry none', () => {
    const { saved, asked, qa } = withBoards({ 2: BOARD });
    qa.typed('为什么 PC 垂直于平面 BDE');
    qa.commit('为什么 PC 垂直于平面 BDE', null, 2);
    qa.utt('连接 OE。');
    qa.turnEnd();
    qa.commit('再说一遍', null, 3); // spoken, no figures
    qa.utt('好的。');
    qa.turnEnd();
    expect(saved).toEqual([
      ['ask', '为什么 PC 垂直于平面 BDE', false],
      ['answer', '连接 OE。', false, BOARD],
      ['ask', '再说一遍', true],
      ['answer', '好的。', true],
    ]);
    expect(asked).toEqual([2, 3]);
  });

  it('v1.1: a typed answer cut off by the next question takes its board then; a dropped spoken one asks for none', () => {
    const { saved, asked, qa } = withBoards({ 4: BOARD });
    qa.typed('甲');
    qa.commit('甲', null, 4);
    qa.utt('先看图。');
    qa.commit('乙', null, 5); // spoken, cuts the typed answer off: saved with turn 4's board
    qa.utt('嗯');
    qa.commit('丙', null, 6); // the spoken answer to 乙 is dropped: no board asked for
    qa.turnEnd(); // 丙 has no sentence
    expect(saved).toEqual([
      ['ask', '甲', false],
      ['answer', '先看图。', false, BOARD],
    ]);
    expect(asked).toEqual([4]);
  });

  it('v1.1: an unnumbered turn asks for the current board (null); a failing board keeps the text', () => {
    const saved: unknown[][] = [];
    const qa = qaCapture((...args) => void saved.push(args), () => {
      throw new Error('boom');
    });
    qa.typed('问');
    qa.commit('问', null);
    qa.utt('答。');
    qa.turnEnd();
    expect(saved).toEqual([
      ['ask', '问', false],
      ['answer', '答。', false],
    ]);
  });
});
