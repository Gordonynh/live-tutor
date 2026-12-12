// What the session thread keeps of the lesson's questions and answers (qaCapture.ts): typed ones as before, spoken ones
// once answered, nothing for a spoken turn without an answer.
import { describe, expect, it } from 'vitest';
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
});
