// boardText: every character the board writes, for loading the font subsets (v0.5: term
// explanations, tab cells, line-mark comments, diagram labels, the vet and 示意 glosses).
import { describe, expect, it } from 'vitest';
import { golden } from './golden';
import { boardText } from './measure';

describe('boardText', () => {
  it('collects the v0.5 texts too', () => {
    const t = (s: string) => [{ t: 'text', s }];
    const text = boardText({
      stanzas: [{ utts: [{ ops: [
        { k: 'text', runs: t('公'), gloss: t('差'), vet: 'ok' },
        { k: 'tab', rows: [[t('甲'), [{ t: 'math', s: 'x' }]]] },
        { k: 'line.mark', gloss: t('注') },
      ] }] }],
      qas: [],
      figs: { S: { kind: 'diagram', items: { car: { label: t('车') } } } },
    });
    for (const ch of '公差甲注车已核验未示意') expect(text).toContain(ch);
    expect(text).not.toContain('x');
  });

  it('is unchanged for an exact-tier lesson', () => {
    const text = boardText(golden('p01'));
    expect(text).not.toContain('核');
    expect(text).not.toContain('示');
  });
});
