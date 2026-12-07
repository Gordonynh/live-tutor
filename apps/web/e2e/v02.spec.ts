import { expect, test, type Page } from '@playwright/test';
import type { FakeClock, Player } from '@lt/board-runtime';

// v0.2 figures in the real page: the function graph of golden-p03 and the reaction of golden-p04,
// on a FakeClock (`?clock=fake`) so every picture is a pure function of the lesson and the time.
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

/** Seeks to `ms` after the start of sentence `utt` on the main track. */
const seekUtt = (page: Page, utt: string, ms = 0): Promise<void> =>
  page.evaluate(([id, d]) => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    p.seek(p.track.entries.find((e) => e.utt.id === id)!.start + (d as number));
  }, [utt, ms] as const);
const seekEnd = (page: Page): Promise<void> => page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.seek(1e9));
const step = (page: Page, ms: number): Promise<void> =>
  page.evaluate((d) => {
    const lt = (window as unknown as { __lt: Hook }).__lt;
    lt.clock.advance(d);
    lt.player.render();
  }, ms);

/** The block lies inside the visible part of the board (nothing of it is scrolled out of view). */
async function inView(page: Page, selector: string): Promise<boolean> {
  return page.evaluate((sel) => {
    const board = document.querySelector('[data-testid="board"]')!.getBoundingClientRect();
    const el = document.querySelector(sel)!.getBoundingClientRect();
    return el.height > 0 && el.top >= board.top - 1 && el.bottom <= board.bottom + 1;
  }, selector);
}

test.describe('golden-p03: function graph and trend table', () => {
  test('fills the table cell by cell, then draws the graph in view', async ({ page }) => {
    const errors = await open(page, 'golden-p03');
    const cells = page.locator('.lt-table [data-cell]');
    const plot = page.locator('.lt-fig-plot2d');

    await seekUtt(page, 'b3.u2'); // the x row is written, the rest is still empty
    await expect(cells).toHaveCount(6);
    await expect(plot).toBeHidden();
    await seekUtt(page, 'b4.u1'); // the whole table, nothing of the graph yet
    await expect(cells).toHaveCount(18);
    await expect(page.locator('.lt-table')).toContainText('极大值');
    await expect(plot).toBeHidden();

    // the graph is placed below everything written so far: the board scrolls it into view
    await seekUtt(page, 'b4.u1', 3000);
    await expect(plot).toBeVisible();
    expect(await inView(page, '.lt-fig-plot2d')).toBe(true);
    await expect(plot.locator('[data-ent="axes"]')).toHaveCount(1);
    await expect(plot.locator('[data-tick]')).toHaveCount(8);
    await expect(plot.locator('[data-ent="f"], [data-ent^="arc"]')).toHaveCount(0);

    // middle of the second arc: the curve has reached A and is on its way down to B
    await seekUtt(page, 'b4.u2', 3900);
    await expect(plot.locator('[data-ent^="arc"]')).toHaveCount(2);
    await expect(plot.locator('[data-ent="arc(f,3)"]')).toHaveCount(0);
    await expect(page).toHaveScreenshot('p03-1-drawing.png');
    const drawing = await plot.innerHTML();

    await seekEnd(page);
    for (const ent of ['axes', 'A', 'B', 'C', 'D', 'drop(A)', 'drop(B)', 'arc(f,1)', 'arc(f,2)', 'arc(f,3)', 'zone(f,1)', 'zone(f,2)', 'zone(f,3)', 'tan(A)', 'tan(B)', 'span', 'level(A)', 'level(B)'])
      await expect(plot.locator(`[data-ent="${ent}"]`), ent).toHaveCount(1);
    await expect(page.getByTestId('status')).toHaveText('讲完了');
    await expect(page).toHaveScreenshot('p03-2-done.png');
    // rendering has no memory: back in the middle of the arc the graph is the earlier picture again
    // (only the scroll position depends on where the board was scrolled from)
    await seekUtt(page, 'b4.u2', 3900);
    expect(await plot.innerHTML()).toBe(drawing);
    expect(errors).toEqual([]);
  });

  test('a typed question flashes the point it talks about', async ({ page }) => {
    const errors = await open(page, 'golden-p03');
    await seekUtt(page, 'b5.u6', 1000);
    await page.getByTestId('play').click();
    await page.locator('body').press('Space');
    await page.getByLabel('提问').fill('极值点怎么判断');
    await page.getByLabel('提问').press('Enter');
    await expect(page.getByTestId('status')).toHaveText('回答中');
    const flash = page.locator('.lt-fig-plot2d circle[stroke="#f76707"]');
    await expect(flash).toHaveCount(0);
    for (let i = 0; i < 40 && (await flash.count()) === 0; i++) await step(page, 250);
    await expect(flash).toHaveCount(1); // the pulse on A
    expect(errors).toEqual([]);
  });
});

test.describe('golden-p04: reaction equation', () => {
  test('writes the skeleton, labels the states, balances and bridges', async ({ page }) => {
    const errors = await open(page, 'golden-p04');
    const chem = page.locator('.lt-fig-chem');

    await seekUtt(page, 'b2.u2'); // skeleton only
    await expect(chem).toBeVisible();
    await expect(chem.locator('[data-term]')).toHaveCount(6);
    await expect(chem.locator('[data-coef], [data-ox], [data-bridge]')).toHaveCount(0);
    // mhchem typesets every piece: no monospace fallback anywhere on the board
    await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);

    await seekUtt(page, 'b3.u1'); // the four oxidation states of Mn and Cl
    await expect(chem.locator('[data-ox]')).toHaveCount(4);
    await expect(chem.locator('[data-coef]')).toHaveCount(0);

    await seekUtt(page, 'b4.u1'); // the coefficients found from the electron count
    await expect(chem.locator('[data-coef]')).toHaveCount(3);
    await expect(page).toHaveScreenshot('p04-1-balancing.png');

    await seekEnd(page);
    await expect(chem.locator('[data-coef]')).toHaveCount(6);
    await expect(chem.locator('[data-ent="eqsign"]')).toHaveCount(1);
    await expect(chem.locator('[data-bridge]')).toHaveCount(2);
    await expect(chem).toContainText('得到');
    await expect(chem).toContainText('失去');
    // nothing moved while coefficients and bridges were added: the term positions are those of the skeleton
    const xs = (): Promise<string[]> => chem.locator('[data-term]').evaluateAll((els) => els.map((e) => `${e.getAttribute('data-term')}@${e.getAttribute('data-x')}`));
    const done = await xs();
    await seekUtt(page, 'b2.u2');
    expect(await xs()).toEqual(done);
    await seekEnd(page);
    await expect(page).toHaveScreenshot('p04-2-done.png');
    expect(errors).toEqual([]);
  });

  test('a question about the single-line bridge draws it over the double one', async ({ page }) => {
    const errors = await open(page, 'golden-p04');
    await seekUtt(page, 'b5.u5', 4000);
    await page.getByTestId('play').click();
    await page.locator('body').press('Space');
    await page.getByLabel('提问').fill('单线桥怎么画');
    await page.getByLabel('提问').press('Enter');
    await expect(page.getByTestId('status')).toHaveText('回答中');
    const wire = page.locator('.lt-fig-chem [data-bridge="wire"]');
    for (let i = 0; i < 60 && (await wire.count()) === 0; i++) await step(page, 250);
    await expect(wire).toHaveCount(1);
    await expect(page.locator('.lt-fig-chem [data-bridge]')).toHaveCount(3);
    // the answer is an overlay: when the lesson resumes the wire is gone again
    for (let i = 0; i < 120 && (await wire.count()) > 0; i++) await step(page, 500);
    await expect(wire).toHaveCount(0);
    await expect(page.locator('.lt-fig-chem [data-bridge]')).toHaveCount(2);
    expect(errors).toEqual([]);
  });
});

test('the home page offers the two v0.2 lessons', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.demo')).toHaveCount(4);
  await expect(page.locator('.demo', { hasText: '函数的单调性与最值' })).toHaveAttribute('href', /lesson=(golden-)?p03$/);
  await expect(page.locator('.demo', { hasText: '氧化还原配平' })).toHaveAttribute('href', /lesson=(golden-)?p04$/);
});
