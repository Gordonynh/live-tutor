// COPY-2 (docs/COPY-STYLE.md): what a refused or failed mastery request says. Never a status code, a path id, 「回合」
// or 「导学路径」; every sentence says what to do next.
import { describe, expect, it } from 'vitest';
import { LEARN_FAIL_TEXT, LearnFailed } from './api';

describe('LearnFailed', () => {
  it('a known refusal reads its sentence', () => {
    expect(new LearnFailed(409, 'path_busy').message).toBe('老师正在讲，等这段说完再改。');
    expect(new LearnFailed(404, 'no_path').message).toBe('这个导学打不开了，回「我的导学」重新选一个。');
    expect(new LearnFailed(503, 'no_model').message).toBe('先去模型设置接上一个模型，才能开始导学。');
  });

  it('no connection, or an unknown refusal: a sentence, no status code', () => {
    expect(new LearnFailed(0, null).message).toBe('连不上后台，稍后刷新再试。');
    expect(new LearnFailed(500, null).message).toBe('没成功，再试一次。');
    expect(new LearnFailed(422, 'module 2 has no knowledge points').message).toBe('没成功，再试一次。');
  });

  it('no internal words', () => {
    for (const t of Object.values(LEARN_FAIL_TEXT)) expect(t).not.toMatch(/回合|路径|会话|模块|门槛|设置里/);
  });
});
