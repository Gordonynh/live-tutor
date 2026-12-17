// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/latex-normalize.test.ts. Changes: node:test → vitest; `hasMarkdownMath` (web/lib/latex.ts,
// not ported) rebuilt here from the two predicates it combines; cases added for WP13-4 (docs/V13-ARCH.md
// §9.2) and a check that the command table matches the MathJax packages typesetMath loads.
import { describe, expect, it } from 'vitest';
import { MapHandler } from '@mathjax/src/js/input/tex/MapHandler.js';
import { BaseConfiguration } from '@mathjax/src/js/input/tex/base/BaseConfiguration.js';
import { AmsConfiguration } from '@mathjax/src/js/input/tex/ams/AmsConfiguration.js';
import { MhchemConfiguration } from '@mathjax/src/js/input/tex/mhchem/MhchemConfiguration.js';
import {
  MATHJAX_COMMANDS,
  hasBareLatexTrigger,
  hasInlineMathCandidate,
  isKnownLatexCommand,
  isMathTriggerCommand,
  normalizeMathMarkup,
} from './mathNormalize';

/** upstream web/lib/latex.ts `hasMarkdownMath`: does the text need the maths renderer at all? */
function hasMarkdownMath(content: string): boolean {
  if (!content) return false;
  if (/(^|[^\\])\$\$/.test(content)) return true;
  if (/\\\(|\\\[/.test(content)) return true;
  if (hasInlineMathCandidate(content)) return true;
  return hasBareLatexTrigger(content);
}

// ---------------------------------------------------------------------------
// formulas the model did not delimit at all
// ---------------------------------------------------------------------------

describe('bare LaTeX', () => {
  it('bare LaTeX in Chinese prose is wrapped', () => {
    expect(normalizeMathMarkup('反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。')).toBe('反演律 $\\overline{A+B}=\\bar{A}\\bar{B}$ 必须熟练。');
    expect(normalizeMathMarkup('则 \\frac{a}{b} = c 成立。')).toBe('则 $\\frac{a}{b} = c$ 成立。');
    expect(normalizeMathMarkup('答案是 \\boxed{42}。')).toBe('答案是 $\\boxed{42}$。');
  });

  it('bare LaTeX stops at the first English word', () => {
    expect(normalizeMathMarkup('The value \\alpha is large here.')).toBe('The value $\\alpha$ is large here.');
  });

  it('a bare environment is promoted to display math exactly once', () => {
    const result = normalizeMathMarkup('\\begin{aligned}\na &= b \\\\\nc &= d\n\\end{aligned}');
    expect(result).toContain('$$\n\\begin{aligned}');
    expect(result, 'the environment must not also be wrapped as inline math').not.toContain('$\\begin{aligned}$');
  });

  it('bare LaTeX inside a table cell stays inside its cell', () => {
    expect(normalizeMathMarkup('| 公式 | 说明 |\n| --- | --- |\n| \\sqrt{x^2+1} | 模长 |')).toBe('| 公式 | 说明 |\n| --- | --- |\n| $\\sqrt{x^2+1}$ | 模长 |');
  });

  it('a command our MathJax does not load is not wrapped (\\color, \\cancel are not in base / ams / mhchem)', () => {
    for (const input of ['用 \\cancel{x} 约掉', '写成 \\color{red}{x}']) expect(normalizeMathMarkup(input)).toBe(input);
  });

  it('mhchem: a bare \\ce is wrapped', () => {
    expect(normalizeMathMarkup('反应 \\ce{2H2 + O2 = 2H2O} 放热')).toBe('反应 $\\ce{2H2 + O2 = 2H2O}$ 放热');
  });
});

// ---------------------------------------------------------------------------
// formulas the model put in a code span
// ---------------------------------------------------------------------------

describe('code spans', () => {
  it('a code span holding only LaTeX becomes maths', () => {
    expect(normalizeMathMarkup('反演律 `\\overline{A+B}=\\bar{A}\\bar{B}` 必须熟练。')).toBe('反演律 $\\overline{A+B}=\\bar{A}\\bar{B}$ 必须熟练。');
    expect(normalizeMathMarkup('公式 `$\\bar{A}$` 如上。')).toBe('公式 $\\bar{A}$ 如上。');
  });

  it('a code span holding code stays code', () => {
    for (const input of ['用 `$PATH` 变量。', '运行 `npm run dev` 启动。', '注意 `a[i] = b + 1` 这一行。']) {
      expect(normalizeMathMarkup(input)).toBe(input);
    }
  });
});

// ---------------------------------------------------------------------------
// backslashes that are not maths
// ---------------------------------------------------------------------------

describe('backslashes that are not maths', () => {
  it('paths, regexes and Markdown escapes are left alone', () => {
    for (const input of ['把文件放到 C:\\Users\\frank\\Desktop 目录。', '用 \\d+ 匹配数字。', '字面 \\*星号\\* 与 \\_下划线\\_。', '参考文献 \\[1\\] 指出该结论。']) {
      expect(normalizeMathMarkup(input)).toBe(input);
    }
  });

  it('fenced code is never rewritten', () => {
    const input = '```tex\n\\(x+y\\)\n```';
    expect(normalizeMathMarkup(input)).toBe(input);
  });
});

// ---------------------------------------------------------------------------
// delimiters the model chose instead of $
// ---------------------------------------------------------------------------

describe('other delimiters', () => {
  it('backslash delimiters become dollars without padding', () => {
    expect(normalizeMathMarkup('由此可得 \\( x + y = z \\) 成立。')).toBe('由此可得 $x + y = z$ 成立。');
    expect(normalizeMathMarkup('由 \\(a\\) 到 \\(b\\)，再到 \\(c\\)。')).toBe('由 $a$ 到 $b$，再到 $c$。');
  });

  it('a doubly-escaped delimiter is repaired', () => {
    expect(normalizeMathMarkup('由此可得 \\\\(x+y\\\\) 成立。')).toBe('由此可得 $x+y$ 成立。');
  });

  it('display brackets become a $$ block', () => {
    expect(normalizeMathMarkup('于是\n\\[ x^2 + y^2 = 1 \\]\n成立')).toBe('于是\n\n$$\nx^2 + y^2 = 1\n$$\n\n成立');
  });

  it('an inline paren formula never merges two table cells', () => {
    const input = '| \\(a | b\\) |\n| --- |\n| x |';
    expect(normalizeMathMarkup(input)).toBe(input);
  });

  it('a loose $ pair is tightened rather than dropped', () => {
    expect(normalizeMathMarkup('由此 $ x + y $ 成立。')).toBe('由此 $x + y$ 成立。');
  });
});

// ---------------------------------------------------------------------------
// dollars that are money
// ---------------------------------------------------------------------------

describe('dollars', () => {
  it('currency is escaped so remark-math cannot swallow it', () => {
    expect(normalizeMathMarkup('价格 $100 起，另加 $20 运费和 $5 税。')).toBe('价格 \\$100 起，另加 \\$20 运费和 $5 税。');
    expect(normalizeMathMarkup('It costs $5 and the value of $x$ is 2.')).toBe('It costs \\$5 and the value of $x$ is 2.');
  });

  it('WP13-4: "$5 和 $10" stays prose', () => {
    expect(normalizeMathMarkup('价格是 $5 和 $10。')).toBe('价格是 \\$5 和 $10。');
    expect(hasMarkdownMath('价格是 $5 和 $10。')).toBe(false);
  });

  it('real formulas survive the same pass', () => {
    for (const input of ['设 $x^2+y^2=z^2$ 成立。', '设 $x$ 为变量，$y$ 为常量。', '$\\text{速度} = \\frac{s}{t}$', '已知 $速度 = 路程/时间$ 求解。', '$$\n\\overline{A+B}=\\bar{A}\\bar{B}\n$$']) {
      expect(normalizeMathMarkup(input)).toBe(input);
    }
  });

  it('an unfinished formula is left alone while streaming', () => {
    expect(normalizeMathMarkup('设 $x^2')).toBe('设 $x^2');
  });
});

// ---------------------------------------------------------------------------
// letters-only maths (live-tutor: geometry and algebra lessons)
// ---------------------------------------------------------------------------

describe('letters-only maths', () => {
  const kept = (input: string): void => {
    expect(normalizeMathMarkup(input), input).toBe(input);
    expect(hasMarkdownMath(input), input).toBe(true);
  };

  it('point names made of capitals stay formulas', () => {
    kept('面 $ABCD$ 是正方形');
    kept('面 $ABCD$');
    kept('在 $ABC$ 中');
    kept('连接 $AB$ 与 $CD$');
    kept('四棱锥 $P$-$ABCD$ 的底面');
    kept("像 $A'B'C'$ 与原图全等");
    kept('In $ABC$ we have $AB = AC$.');
    kept('Let $ABCD$ be a square.');
  });

  it('single letters, subscripts, superscripts and \\triangle names stay formulas', () => {
    kept('设 $x$ 为实数');
    kept('令 $a$ 大于 0');
    kept('The point $P$ and $Q$');
    kept('棱 $A_1B_1$ 的中点');
    kept('$A_1B_1C_1D_1$ 是上底面');
    kept('$x^2$ 与 $a_n$');
    kept('在 $\\triangle ABC$ 中');
  });

  it('currency stays text', () => {
    expect(normalizeMathMarkup('价格是 $5 和 $10。')).toBe('价格是 \\$5 和 $10。');
    expect(normalizeMathMarkup('Costs $5 and $10 each')).toBe('Costs \\$5 and $10 each');
    expect(normalizeMathMarkup('Pay $5, get $10')).toBe('Pay \\$5, get $10');
    expect(normalizeMathMarkup('It was $5 at ABC$ yesterday')).toBe('It was \\$5 at ABC$ yesterday');
    expect(normalizeMathMarkup('Pay $5 USD now, $10 later')).toBe('Pay \\$5 USD now, $10 later');
  });

  it('English prose and shell variables stay text', () => {
    expect(normalizeMathMarkup('用 `$HOME` 目录')).toBe('用 `$HOME` 目录');
    expect(normalizeMathMarkup('Echo $HOME and $PATH now')).toBe('Echo \\$HOME and $PATH now');
    expect(normalizeMathMarkup('between $A and $B')).toBe('between \\$A and $B');
    expect(normalizeMathMarkup('the $Total$ price')).toBe('the \\$Total$ price');
    expect(normalizeMathMarkup('a $ABCDEFGHIJ$ code')).toBe('a \\$ABCDEFGHIJ$ code');
    expect(normalizeMathMarkup('loose $ ABCD $ pair')).toBe('loose \\$ ABCD $ pair');
  });
});

// ---------------------------------------------------------------------------
// invariants
// ---------------------------------------------------------------------------

describe('invariants', () => {
  it('normalisation is idempotent', () => {
    for (const input of ['反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。', '价格 $100 起，另加 $20 运费。', '由此可得 \\(x+y\\) 成立。', '\\begin{aligned}\na &= b\n\\end{aligned}', '反演律 `\\bar{A}` 如上。']) {
      const once = normalizeMathMarkup(input);
      expect(normalizeMathMarkup(once), input).toBe(once);
    }
  });

  it('routing agrees with what normalisation produces', () => {
    for (const input of ['反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。', '反演律 `\\overline{A+B}` 必须熟练。', '由此 $ x + y $ 成立。', '答案是 \\boxed{42}。']) {
      expect(hasMarkdownMath(input), input).toBe(true);
      expect(normalizeMathMarkup(input), input).not.toBe(input);
    }
    for (const input of ['价格是 $5 和 $10。', '把文件放到 C:\\Users\\frank\\Desktop 目录。', '运行 `npm run dev` 启动。']) {
      expect(hasMarkdownMath(input), input).toBe(false);
    }
  });

  it('the routing predicates answer on their own terms', () => {
    expect(hasInlineMathCandidate('设 $x=1$ 成立')).toBe(true);
    expect(hasInlineMathCandidate('Tickets cost $5 and $10.')).toBe(false);
    expect(hasInlineMathCandidate('no dollars here')).toBe(false);
    expect(hasBareLatexTrigger('用 \\overline{A} 表示')).toBe(true);
    expect(hasBareLatexTrigger('C:\\Users\\frank')).toBe(false);
    expect(hasBareLatexTrigger('no backslash')).toBe(false);
  });

  it('empty input passes through', () => {
    expect(normalizeMathMarkup('')).toBe('');
  });
});

// ---------------------------------------------------------------------------
// the command table
// ---------------------------------------------------------------------------

describe('command table', () => {
  it('equals the macro and delimiter maps of the MathJax packages typesetMath loads (base, ams, mhchem)', () => {
    const names = new Set<string>();
    for (const cfg of [BaseConfiguration, AmsConfiguration, MhchemConfiguration]) {
      const handler = (cfg as unknown as { handler: Record<string, string[] | undefined> }).handler;
      for (const type of ['macro', 'delimiter']) {
        for (const mapName of handler[type] ?? []) {
          const map = MapHandler.getMap(mapName) as unknown as { map?: Map<string, unknown> } | undefined;
          expect(map?.map, mapName).toBeInstanceOf(Map);
          for (const key of map!.map!.keys()) {
            const m = /^\\?([a-zA-Z]{3,})$/.exec(key);
            if (m) names.add(m[1]!);
          }
        }
      }
    }
    expect([...MATHJAX_COMMANDS].sort()).toEqual([...names].sort());
  });

  it('trigger and known-command rules', () => {
    expect(isMathTriggerCommand('frac')).toBe(true);
    expect(isMathTriggerCommand('ce')).toBe(true); // mhchem, a short trigger
    expect(isMathTriggerCommand('to')).toBe(false); // other two-letter commands never trigger on their own
    expect(isMathTriggerCommand('text')).toBe(false); // weak
    expect(isMathTriggerCommand('href')).toBe(false); // not loaded
    expect(isKnownLatexCommand('to')).toBe(true);
    expect(isKnownLatexCommand('Users')).toBe(false);
  });
});
