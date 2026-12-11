// v0.6 acceptance 5 (docs/V05-ARCH.md §9.2): the handwritten reveal in a real browser. The board is a pure function
// of the clock (`?clock=fake`), so a block at 30 % / 60 % / 100 % of its op is one picture each: the sweep mask
// shows part of the line with the pen tip at its front, figure strokes are drawn twice (sketch) behind a pen that
// follows them, and a finished block has no mask and no pen. Baselines were recorded after looking at them.
import { expect, test, type Page } from '@playwright/test';
import type { FakeClock, Player } from '@lt/board-runtime';

type Hook = { player: Player; clock: FakeClock; ready: boolean };

async function open(page: Page, lesson: string): Promise<string[]> {
  const errors: string[] = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`/?lesson=${lesson}&clock=fake`);
  await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true);
  await page.evaluate(() => document.fonts.ready);
  return errors;
}

/** Main-track ms at which op `id` is at progress `p`, and the op's kind. */
const opAt = (page: Page, id: string, p: number) =>
  page.evaluate(
    ([opId, share]) => {
      const pl = (window as unknown as { __lt: Hook }).__lt.player;
      for (const e of pl.track.entries)
        for (const op of e.utt.ops) if (op.id === opId) return { ms: e.start + op.t + op.dur * share, k: op.k as string };
      throw new Error(`no op ${opId}`);
    },
    [id, p] as const,
  );

/** Seek, then render once more inside an animation frame (the page renders on frames too). */
async function showAt(page: Page, ms: number): Promise<void> {
  await page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
  await page.evaluate(() => new Promise<void>((r) => requestAnimationFrame(() => r())));
}

const pen = (page: Page) =>
  page.evaluate(() => {
    const el = document.querySelector<HTMLElement>('[data-testid="board"] .lt-pen');
    return el ? { shown: el.style.display !== 'none', x: el.style.transform || `${el.style.left},${el.style.top}` } : null;
  });

test.describe('v0.6 handwritten reveal at 30 / 60 / 100 %', () => {
  test('a derive line: sweep mask, the pen at the ink front, no mask once written', async ({ page }) => {
    const errors = await open(page, 'golden-p01');
    const id = 'b2.u4.1';
    const tips: string[] = [];
    for (const p of [0.3, 0.6, 1]) {
      const { ms, k } = await opAt(page, id, p);
      expect(k).toBe('text');
      await showAt(page, ms);
      const block = page.locator(`[data-testid="board"] [data-id="${id}"]`);
      await expect(block).toBeVisible();
      const masked = await block.locator('[data-ink][mask]').count(); // ink under the sweep mask
      const tip = await pen(page);
      if (p < 1) {
        expect(masked).toBeGreaterThan(0); // the sweep mask is still on
        expect(tip?.shown).toBe(true); // and the pen writes at its front
        tips.push(tip!.x);
      } else {
        expect(masked).toBe(0); // written: the ink is no longer masked
      }
      await expect(page.getByTestId('board')).toHaveScreenshot(`v06-p01-derive-${Math.round(p * 100)}.png`);
    }
    expect(tips[0]).not.toBe(tips[1]); // the pen moved between 30 % and 60 %
    expect(errors).toEqual([]);
  });

  test('a function graph: sketch strokes drawn in two passes behind a moving pen', async ({ page }) => {
    const errors = await open(page, 'golden-p03');
    // the first figure op that draws strokes
    const id = await page.evaluate(() => {
      const pl = (window as unknown as { __lt: Hook }).__lt.player;
      for (const e of pl.track.entries) for (const op of e.utt.ops) if (op.k === 'fig.show' && op.dur >= 800) return op.id;
      throw new Error('no fig.show');
    });
    const tips: string[] = [];
    for (const p of [0.3, 0.6, 1]) {
      const { ms } = await opAt(page, id, p);
      await showAt(page, ms);
      const tip = await pen(page);
      if (p < 1) {
        expect(tip?.shown).toBe(true);
        tips.push(tip!.x);
      }
      await expect(page.getByTestId('board')).toHaveScreenshot(`v06-p03-graph-${Math.round(p * 100)}.png`);
    }
    expect(tips[0]).not.toBe(tips[1]);
    // hand-drawn axes: every sketched stroke comes as a first pass and a lighter second pass (opacity × 0.65)
    const second = await page.evaluate(
      () => [...document.querySelectorAll('[data-testid="board"] .lt-fig path[stroke-opacity]')].filter((e) => Number(e.getAttribute('stroke-opacity')) <= 0.7).length,
    );
    expect(second).toBeGreaterThan(0);
    expect(errors).toEqual([]);
  });
});
