import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Lesson } from '@lt/contracts';
import { buildLexicon, matchQa, normalizeText, QA_THRESHOLD, readPhrase, triggerScore, zhNumber } from './qaMatch';

const fixtures = resolve(import.meta.dirname, '../../../fixtures');
const load = <T,>(path: string): T => JSON.parse(readFileSync(resolve(fixtures, path), 'utf8')) as T;

// the vectors the Python matcher (services/tutor/tutor/live/brain.py) is held to as well
interface Row {
  q: string;
  qa: string;
  score: number;
  via: string;
}
interface Vectors {
  threshold: number;
  pairs: { q: string; t: string; score: number }[];
  lessons: Record<string, Row[]>;
}
// what the Python matcher answers to the held-out questions, and to every vector on lessons cut down
// to `keep` triggers per branch (fixtures/tools/build_qa_vectors.py writes it)
interface Parity {
  keep: number;
  heldout: Record<string, Row[]>;
  stripped: Record<string, Row[]>;
}
const vectors = load<Vectors>('qa_vectors.json');
const parity = load<Parity>('qa_parity.json');

function differences(of: Lesson, rows: Row[]): string[] {
  const wrong: string[] = [];
  for (const row of rows) {
    const m = matchQa(of, row.q);
    if (m.qa?.id !== row.qa || m.hit !== (row.qa !== '_fallback') || m.via !== row.via || Math.abs(m.score - row.score) > 1e-6) {
      wrong.push(`${JSON.stringify(row.q)} -> ${m.qa?.id} ${m.score.toFixed(6)} ${m.via}, want ${row.qa} ${row.score} ${row.via}`);
    }
  }
  return wrong;
}
const lessons = Object.fromEntries(Object.keys(vectors.lessons).map((pid) => [pid, load<Lesson>(`golden/${pid}.lesson.json`)]));
const lesson = lessons.p01!;

describe('qa matcher', () => {
  it('uses the threshold of the Python matcher', () => {
    expect(QA_THRESHOLD).toBe(vectors.threshold);
  });

  for (const [pid, rows] of Object.entries(vectors.lessons)) {
    it(`sends the ${rows.length} shared questions on ${pid} to the same branch with the same score, by the same rule`, () => {
      expect(differences(lessons[pid]!, rows)).toEqual([]);
      expect(rows.length).toBeGreaterThanOrEqual(80);
    });

    it(`answers the held-out questions on ${pid} like the Python matcher`, () => {
      expect(differences(lessons[pid]!, parity.heldout[pid]!)).toEqual([]);
      expect(parity.heldout[pid]!.length).toBe(40);
    });

    it(`answers like the Python matcher on ${pid} with ${parity.keep} triggers per branch (the notion stage)`, () => {
      const cut = { ...lessons[pid]!, qas: lessons[pid]!.qas.map((qa) => ({ ...qa, triggers: qa.triggers.slice(0, parity.keep) })) };
      expect(differences(cut, parity.stripped[pid]!)).toEqual([]);
      expect(parity.stripped[pid]!.filter((r) => r.via === 'notion').length).toBeGreaterThanOrEqual(5);
    });
  }

  it('scores the shared question / trigger pairs like the Python matcher', () => {
    const wrong = vectors.pairs.filter((p) => Math.abs(triggerScore(p.q, p.t) - p.score) > 1e-6);
    expect(wrong.map((p) => `${p.q} / ${p.t}: ${triggerScore(p.q, p.t)} != ${p.score}`)).toEqual([]);
    expect(vectors.pairs.length).toBeGreaterThanOrEqual(20);
  });

  it('normalizes width, case and punctuation', () => {
    expect(normalizeText('为什么 ＢＥ⊥PC？ ')).toBe('为什么bepc');
  });

  it('reads names as point sets and the rest as bigrams between names', () => {
    const r = readPhrase('老师，为什么 ＢＤ⊥平面 pac 啊？');
    expect([...r.names].sort()).toEqual(['ACP', 'BD']);
    expect([...r.grams].sort()).toEqual(['为什', '什么', '垂直', '直平', '平面'].sort());
    expect([...readPhrase('二面角b pc d').names]).toEqual(['BCDP']);
    expect(['第一问', '第(2)问', '第二小题', '（1）'].map((s) => [...readPhrase(s).names][0])).toEqual(['#1', '#2', '#2', '#1']);
    expect(readPhrase('BE 和 DE').grams.size).toBe(0);
    expect(readPhrase('我不太明白啊').grams.size).toBe(0);
  });

  it('does not let a question about one line reach a trigger about another', () => {
    expect(triggerScore('为什么AM垂直于BB1', '为什么AM垂直于BC')).toBeLessThan(QA_THRESHOLD);
    expect(triggerScore('BD等于多少', 'BE等于多少')).toBeLessThan(QA_THRESHOLD);
    expect(triggerScore('第二问没听懂', '第一问没听懂')).toBeLessThan(QA_THRESHOLD);
    expect(triggerScore('DB为什么垂直于面APC', '为什么BD垂直于平面PAC')).toBeGreaterThan(QA_THRESHOLD);
    expect(triggerScore('老师，为什么角BED是平面角？', '平面角')).toBeGreaterThan(0.6);
    expect(triggerScore('今天天气怎么样', '平面角')).toBe(0);
  });

  it('picks the branch for typical questions on p01', () => {
    expect(matchQa(lesson, '为什么角 BED 就是平面角？').qa?.id).toBe('q1');
    expect(matchQa(lesson, 'BD为什么垂直PAC').qa?.id).toBe('q2');
    expect(matchQa(lesson, 'be 怎么算的').qa?.id).toBe('q4');
    expect(matchQa(lesson, '能不能建系做').qa?.id).toBe('q6');
    expect(matchQa(lesson, '第二问没听懂').qa?.id).toBe('q7');
  });

  it('falls back when nothing matches, and copes with a lesson without branches', () => {
    const miss = matchQa(lesson, '今天晚饭吃什么');
    expect([miss.qa?.id, miss.hit, miss.via]).toEqual(['_fallback', false, '']);
    expect(matchQa({ qas: [] }, '为什么')).toEqual({ qa: null, score: 0, hit: false, via: '' });
  });

  // v0.2 review, defects 1 to 3
  it('reads digits out, so 16 is 十六', () => {
    expect(['0', '10', '16', '105', '120', '1010', '007', '12345'].map(zhNumber)).toEqual(
      ['零', '十', '十六', '一百零五', '一百二十', '一千零一十', '零零七', '一二三四五']);
    expect([...readPhrase('盐酸为什么配16').grams].sort()).toEqual([...readPhrase('盐酸为什么配十六').grams].sort());
    expect([...readPhrase('锰为什么是+7价').grams].sort()).toEqual([...readPhrase('锰为什么是正七价').grams].sort());
    expect([...readPhrase('A1M多长').names]).toEqual(['A1M']);
    expect(matchQa(lessons.p04!, '盐酸为什么配16').qa?.id).toBe('q4');
    expect(matchQa(lessons.p04!, '为什么氯气是0价').qa?.id).toBe('q2');
  });

  it('reads f(2) as a function value, not as part (2)', () => {
    expect([...readPhrase('f(2)怎么做').names]).toEqual(['F(2)']);
    expect([...readPhrase('f(负二)怎么算').names]).toEqual(['F(-2)']);
    expect([...readPhrase('(2)怎么做').names]).toEqual(['#2']);
    const p03 = lessons.p03!;
    expect(['f(2)怎么做', 'f(2)没看懂', 'f(1)怎么做', 'f(0)是多少', '(2)怎么做'].map((q) => matchQa(p03, q).qa?.id)).toEqual(
      ['q10', 'q10', 'q11', '_fallback', 'q8']);
  });

  it('builds the lexicon of a chem lesson: formulas and names are the same entities', () => {
    const p04 = lessons.p04!;
    const lex = buildLexicon(p04);
    expect([...lex.entities.words.entries()].filter(([, name]) => name === 'HCL').map(([w]) => w).sort()).toEqual(['氯化氢', '盐酸']);
    expect(lex.entities.words.get('稀盐酸')).toBe('稀HCL');
    expect(lex.entities.formulas.get('KMNO4')).toBe('KMNO4');
    expect(lex.entities.formulas.get('MNO2')).toBe('?MNO2'); // a substance, but not in this lesson
    const q4 = lex.branches.find((b) => b.qa.id === 'q4')!;
    expect([...q4.names]).toEqual(['HCL']);
    expect(q4.nums.has('十六')).toBe(true);
    const ids = (qs: string[]): (string | undefined)[] => qs.map((q) => matchQa(p04, q).qa?.id);
    expect(ids(['Cl2为什么配5', 'KMnO4为什么配2', 'H2O前面为什么是8', 'HCl是还原剂吗'])).toEqual(['q3', 'q3', 'q10', 'q8']);
    expect(ids(['ClH为什么配16', '二氧化锰是氧化剂吗', '盐酸', '浓盐酸'])).toEqual(['_fallback', '_fallback', '_fallback', '_fallback']);
    expect(ids(['稀盐酸', '用稀盐酸能反应吗'])).toEqual(['q12', 'q12']);
  });

  it('falls through to the notion stage, and says which rule answered', () => {
    const via = (pid: string, q: string): [string | undefined, string] => {
      const m = matchQa(lessons[pid]!, q);
      return [m.qa?.id, m.via];
    };
    expect(via('p04', '氧是负二价吗')).toEqual(['q1', 'notion']);
    expect(via('p04', '钾为什么是正一价')).toEqual(['_fallback', '']);
    expect(via('p04', '氯化锰配几')).toEqual(['q17', 'notion']);
    expect(via('p01', 'BE没听懂')).toEqual(['q4', 'notion']);
    expect(via('p01', 'PC没懂')).toEqual(['_fallback', '']);
    expect(via('p01', 'AC等于多少')).toEqual(['_fallback', '']);
    expect(via('p03', '第二问答案是多少')).toEqual(['q8', 'part']);
    expect(via('p01', '第二问没听懂')).toEqual(['q7', 'trigger']);
  });
});
