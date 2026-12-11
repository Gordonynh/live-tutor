import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Lesson, Op, Poll, Run, Utt } from '@lt/contracts';
import { golden } from './golden';
import { COLUMN_W, DEFAULT_LAYOUT, MATH_SIZE } from './layout';
import { LINT_LIMITS, LINT_WHAT, boardLint, lintTracks, opTex } from './lint';
import { typesetMath } from './typeset';

const INNER = COLUMN_W - 2 * DEFAULT_LAYOUT.padX;
const base = { at: 0, t: 0, dur: 1000 };
const utt = (id: string, ops: Op[]): Utt => ({ id, say: '', audio: null, dur: 1000, timing: 'interp', times: [], ops });
const lesson = (utts: Utt[], extra: Partial<Lesson> = {}): Lesson => ({
  v: 1, id: 'x', title: 't', column_w: COLUMN_W, warnings: [], materials: {}, figs: {},
  stanzas: [{ id: 'b1', title: 's', utts }], qas: [], ...extra,
});
const eq = (id: string, tex: string): Op => ({ ...base, id, k: 'math', tex });
const jot = (id: string, runs: Run[], tag?: string): Op => ({ ...base, id, k: 'text', role: 'derive', runs, ...(tag ? { tag } : {}) });
const T = (s: string): Run => ({ t: 'text', s });
const M = (s: string): Run => ({ t: 'math', s });
/** a sum of n terms: a_1+a_2+…+a_n */
const sum = (n: number): string => Array.from({ length: n }, (_, i) => `a_{${i + 1}}`).join('+');

describe('boardLint on the golden lessons', () => {
  for (const id of ['p01', 'p02', 'p03', 'p04', 'p05', 'p06', 'p08', 'p09'] as const)
    it(`${id} has no problem`, () => {
      const r = boardLint(golden(id));
      expect(r.problems).toEqual([]);
      expect(r.lesson).toBe(id);
      expect(r.blocks).toBeGreaterThan(5);
      expect(r.pages).toBe(1);
    });
});

describe('math_scale', () => {
  it('reports a display formula that must shrink below 0.6, with its scale', () => {
    const tex = sum(30);
    const want = INNER / (typesetMath(tex, true).w * MATH_SIZE);
    expect(want).toBeLessThan(0.6);
    const r = boardLint(lesson([utt('b1.u1', [eq('b1.u1.1', tex)])]));
    expect(r.problems).toEqual([{ op: 'b1.u1.1', code: 'math_scale', value: Math.round(want * 1000) / 1000, limit: 0.6, what: expect.any(String) }]);
    expect([...r.problems[0]!.what].length).toBeLessThanOrEqual(LINT_WHAT);
    expect(r.problems[0]!.what.endsWith('…')).toBe(true);
  });

  it('lets a formula that shrinks a little pass (0.6 ≤ scale < 1)', () => {
    let n = 1;
    while (INNER / (typesetMath(sum(n), true).w * MATH_SIZE) >= 1) n++;
    const scale = INNER / (typesetMath(sum(n), true).w * MATH_SIZE);
    expect(scale).toBeGreaterThan(LINT_LIMITS.mathScale);
    expect(boardLint(lesson([utt('b1.u1', [eq('b1.u1.1', sum(n))])])).problems).toEqual([]);
  });

  it('reports the new formula of a swap under the swap op id', () => {
    const r = boardLint(lesson([utt('b1.u1', [{ ...eq('b1.u1.1', 'x=1'), tag: 'c1' } as Op]), utt('b1.u2', [{ ...base, id: 'b1.u2.1', k: 'swap', tag: 'c1', tex: sum(30) }])]));
    expect(r.problems.map((p) => [p.op, p.code])).toEqual([['b1.u2.1', 'math_scale']]);
  });

  it('reports a choice option too long for its box, with its letter', () => {
    const card: Op = { ...base, id: 'poll.k1.ask.u1.1', k: 'poll', poll: 'k1', stem: [T('哪个对？')], opts: [{ letter: 'A', tex: '1', spoken: '一' }, { letter: 'B', tex: sum(30), spoken: '和' }] };
    const poll: Poll = { id: 'k1', after: 'b1', kind: 'choice', wait_ms: 30000, ask: [utt('poll.k1.ask.u1', [card])], hint: [] };
    const r = boardLint(lesson([utt('b1.u1', [eq('b1.u1.1', 'x')])], { polls: [poll] }));
    expect(r.problems).toEqual([expect.objectContaining({ op: 'poll.k1.ask.u1.1', code: 'math_scale', letter: 'B' })]);
  });
});

describe('math_failed', () => {
  it('reports TeX MathJax cannot typeset, in a formula, an inline run and a tab cell', () => {
    const r = boardLint(lesson([
      utt('b1.u1', [eq('b1.u1.1', '\\frac{1}{'), jot('b1.u1.2', [T('设 '), M('\\notamacro x'), T(' 为')])]),
      utt('b1.u2', [{ ...base, id: 'b1.u2.1', k: 'tab', style: 'table', rows: [[[T('n')], [M('a_{')]]] }]),
    ]));
    expect(r.problems.filter((p) => p.code === 'math_failed').map((p) => [p.op, p.what])).toEqual([
      ['b1.u1.1', '\\frac{1}{'],
      ['b1.u1.2', '\\notamacro x'],
      ['b1.u2.1', 'a_{'],
    ]);
  });

  it('accepts what the board writes every day: \\text{中文}, \\dfrac, mhchem', () => {
    expect(boardLint(lesson([utt('b1.u1', [eq('b1.u1.1', '\\text{面积}=\\dfrac{1}{2}ab'), eq('b1.u1.2', '\\ce{2H2 + O2 -> 2H2O}')])])).problems).toEqual([]);
  });
});

describe('unit_wide', () => {
  it('reports an inline formula wider than the column (line breaking keeps it whole)', () => {
    const r = boardLint(lesson([utt('b1.u1', [jot('b1.u1.1', [T('所以 '), M(sum(30)), T('。')])])]));
    expect(r.problems).toHaveLength(1);
    expect(r.problems[0]).toMatchObject({ op: 'b1.u1.1', code: 'unit_wide', limit: INNER });
    expect(r.problems[0]!.value).toBeGreaterThan(INNER);
  });

  it('reports a Latin word wider than the column, and only that word', () => {
    const word = 'x'.repeat(50);
    const r = boardLint(lesson([utt('b1.u1', [jot('b1.u1.1', [T(`短的 ab ${word} cd`)])])]));
    expect(r.problems.map((p) => [p.code, p.what])).toEqual([['unit_wide', word]]);
  });

  it('lets long text that breaks into lines pass', () => {
    expect(boardLint(lesson([utt('b1.u1', [jot('b1.u1.1', [T('等差数列的每一项与它前一项的差都等于同一个常数，这个常数叫做公差，'.repeat(4))])])])).problems).toEqual([]);
  });

  it('checks the new text of a swap on a text line', () => {
    const r = boardLint(lesson([utt('b1.u1', [jot('b1.u1.1', [T('先写')], 'k1')]), utt('b1.u2', [{ ...base, id: 'b1.u2.1', k: 'swap', tag: 'k1', runs: [T('改成 '), M(sum(30))] }])]));
    expect(r.problems.map((p) => [p.op, p.code])).toEqual([['b1.u2.1', 'unit_wide']]);
  });
});

describe('tab_shrink', () => {
  it('reports a cell whose text must shrink below 0.8, with its row and column', () => {
    const rows: Run[][][] = [[[T('n')], [T('1')], [T('2')], [T('3')], [T('4')], [T('5')]], [[T('值')], [T('1')], [M(sum(14))], [T("3")], [T("4")], [T("5")]]];
    const r = boardLint(lesson([utt('b1.u1', [{ ...base, id: 'b1.u1.1', k: 'tab', style: 'table', rows }])]));
    expect(r.problems).toEqual([expect.objectContaining({ op: 'b1.u1.1', code: 'tab_shrink', cell: [1, 2], limit: 0.8, what: expect.stringContaining("a_{1}+a_{2}") })]);
    expect(r.problems[0]!.value).toBeLessThan(0.8);
  });

  it('lets an ordinary table pass', () => {
    const rows: Run[][][] = [[[T('n')], [T('1')], [T('2')]], [[M('a_n')], [T('2')], [T('5')]]];
    expect(boardLint(lesson([utt('b1.u1', [{ ...base, id: 'b1.u1.1', k: 'tab', style: 'table', rows }])])).problems).toEqual([]);
  });
});

describe('tracks and order', () => {
  const poll: Poll = { id: 'k1', after: 'b1', kind: 'open', wait_ms: 30000, ask: [utt('poll.k1.ask.u1', [])], hint: [utt('poll.k1.hint.u1', [])], right: [utt('poll.k1.right.u1', [])], reveal: [utt('poll.k1.reveal.u1', [eq('poll.k1.reveal.u1.1', sum(30))])] };
  const l = lesson([utt('b1.u1', [])], {
    stanzas: [{ id: 'b1', title: 'a', utts: [utt('b1.u1', [])] }, { id: 'b2', title: 'b', utts: [utt('b2.u1', [eq('b2.u1.1', '\\frac{')])] }],
    polls: [poll],
    qas: [{ id: 'q1', triggers: ['为什么'], utts: [utt('qa.q1.u1', [eq('qa.q1.u1.1', sum(30))])] }],
  });

  it('puts a poll right after its stanza and keeps qa branches apart', () => {
    const { main, qas } = lintTracks(l);
    expect(main.map((u) => u.id)).toEqual(['b1.u1', 'poll.k1.ask.u1', 'poll.k1.hint.u1', 'poll.k1.right.u1', 'poll.k1.reveal.u1', 'b2.u1']);
    expect(qas.map((q) => q.map((u) => u.id))).toEqual([['qa.q1.u1']]);
  });

  it('checks reveal sentences and qa answers too, and lists problems in board order', () => {
    expect(boardLint(l).problems.map((p) => [p.op, p.code])).toEqual([
      ['poll.k1.reveal.u1.1', 'math_scale'],
      ['b2.u1.1', 'math_failed'],
      ['qa.q1.u1.1', 'math_scale'],
    ]);
  });

  it('is deterministic', () => {
    expect(JSON.stringify(boardLint(l))).toBe(JSON.stringify(boardLint(l)));
  });

  it('opTex finds every TeX field of an op', () => {
    const meas: Op = { ...base, id: 'm', k: 'fig.meas', fig: 'F', ents: ['A'], tex: '\\sqrt{2}' };
    expect(opTex(meas)).toEqual([{ tex: '\\sqrt{2}', display: false }]);
    expect(opTex(eq('e', 'x^2'))).toEqual([{ tex: 'x^2', display: true }]);
    expect(opTex(jot('j', [T('a'), M('b'), T('c')]))).toEqual([{ tex: 'b', display: false }]);
  });
});

describe('scripts/board-lint.mjs', () => {
  const script = resolve(import.meta.dirname, '../../../scripts/board-lint.mjs');
  const run = (input: string, args = ['-']) => spawnSync(process.execPath, [script, ...args], { input, encoding: 'utf8', timeout: 30000 });

  it('reads a lesson on stdin, prints the report and exits 1 when there are problems', () => {
    const out = run(JSON.stringify(lesson([utt('b1.u1', [eq('b1.u1.1', sum(30))])])));
    expect(out.status).toBe(1);
    const report = JSON.parse(out.stdout);
    expect(report.problems.map((p: { op: string; code: string }) => [p.op, p.code])).toEqual([['b1.u1.1', 'math_scale']]);
    expect(report.ms).toBeGreaterThanOrEqual(0);
  });

  it('exits 0 on a clean lesson file', () => {
    const out = spawnSync(process.execPath, [script, resolve(import.meta.dirname, '../../../fixtures/golden/p03.lesson.json')], { encoding: 'utf8', timeout: 30000 });
    expect(out.status).toBe(0);
    expect(JSON.parse(out.stdout).problems).toEqual([]);
  });

  it('exits 2 on input that is not a lesson', () => {
    expect(run('not json').status).toBe(2);
    expect(run('{"id": 1}').status).toBe(2);
    expect(run('', []).status).toBe(2);
  });
});
