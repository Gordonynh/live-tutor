// COPY-1: one debug switch, off by default: `?debug=1` or 「显示调试信息」 (localStorage `lt.debug`). Behind it: the
// prep diagnostics and the model id, the split editor's confidence number, a failed lesson's raw reason.
import { describe, expect, it } from 'vitest';
import { DEBUG_KEY, debugInUrl, debugOn, debugStored, setDebugStored } from './debug';
import { prepLine } from './lesson/prepInfo';
import { confidenceText } from './library/SplitEditor';
import { SETTINGS_REASONS, failureText, studentText } from './lessonSource';

const store = () => {
  const data = new Map<string, string>();
  return { data, getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), removeItem: (k: string) => void data.delete(k) };
};

describe('debug switch', () => {
  it('is off by default, on with ?debug=1 or the stored choice', () => {
    const s = store();
    expect(debugOn('', s)).toBe(false);
    expect(debugOn('?debug=1', s)).toBe(true);
    expect(debugOn('?debug=0', s)).toBe(false);
    setDebugStored(true, s);
    expect(s.data.get(DEBUG_KEY)).toBe('1');
    expect(debugStored(s)).toBe(true);
    expect(debugOn('', s)).toBe(true);
    setDebugStored(false, s);
    expect(s.data.has(DEBUG_KEY)).toBe(false);
    expect(debugOn('', s)).toBe(false);
    expect(debugInUrl('?lesson=x&debug=1')).toBe(true);
  });

  it('survives a storage that throws', () => {
    const bad = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); }, removeItem: () => {} };
    expect(debugStored(bad)).toBe(false);
    expect(() => setDebugStored(true, bad)).not.toThrow();
    expect(debugOn('', null)).toBe(false);
  });

  it('gates the prep diagnostic and the model id', () => {
    const p = { step: 'compile', attempt: 3, max_attempts: 4, detail: '第 12 行 [规则3] 图 F 里没有点 Z' } as const;
    expect(prepLine(p, 'conn-1:claude-x', false)).toBe('检查讲稿（第 3 次）');
    expect(prepLine(p, 'conn-1:claude-x', true)).toBe('检查讲稿（第 3/4 次） · 第 12 行 [规则3] 图 F 里没有点 Z · 模型：conn-1:claude-x');
  });

  it('gates the split confidence number', () => {
    expect(confidenceText(0.62, false)).toEqual(['这页切得不太确定']);
    expect(confidenceText(0.95, false)).toEqual([]);
    expect(confidenceText(0.62, true)).toEqual(['本页置信度 0.62']);
  });
});

describe('failure sentences', () => {
  const LEAK = /stanza|qa|poll|规则|行|conn-|127\.0\.0\.1|pnpm|\?lesson=|golden-|HTTP|Error|\/api\//;
  it('every reason says what happened and what to do, never the server text', () => {
    for (const reason of ['script_error', 'model_error', 'model_auth', 'model_unreachable', 'model_timeout', 'model_rate_limited', 'model_truncated', 'ingest_unavailable', 'ingest_error', 'material_not_found', 'internal_error', 'not_found', 'sample_not_found', 'service_unavailable', 'cancelled', 'model_not_configured', 'http_500', 'whatever']) {
      const t = failureText(reason, '讲稿（stanza 和 qa）修复 3 次后仍未通过编译：\n第12行 [规则3] 图 F 里没有点 Z');
      expect(t.title).not.toMatch(LEAK);
      expect(t.body).not.toMatch(LEAK);
      expect(t.body.endsWith('。')).toBe(true);
    }
    expect(failureText('script_error', '').title).toBe('这道题没备成');
  });

  it('a near sample keeps its own sentence; the settings link only where the settings help', () => {
    const near = '这道题和样例 p01 很像，但不是同一道题（数字不同）：改一个数，答案就不一样，预制的讲解不能照搬；未配置大模型。';
    expect(failureText('model_not_configured', near).body).toMatch(/^这道题和样例 p01 很像.*不能照搬。还没接上大模型/);
    expect(SETTINGS_REASONS.has('model_auth')).toBe(true);
    expect(SETTINGS_REASONS.has('model_timeout')).toBe(false);
  });

  it('a server message goes on screen only when it is a plain sentence', () => {
    expect(studentText('文件太大了：照片最多 40 MB。')).toBe(true);
    expect(studentText('404 Not Found')).toBe(false);
    expect(studentText('连不上讲题服务（127.0.0.1:7860）')).toBe(false);
    expect(studentText('请求失败（HTTP 500）')).toBe(false);
    expect(studentText('')).toBe(false);
  });
});
