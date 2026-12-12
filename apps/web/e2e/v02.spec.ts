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
/** v0.8 pages: the last moment (going back sentence by sentence from the end) at which the page shown has the figure
 *  `sel` on it, as the original or as the copy pinned at its top; the player is left there. */
const seekFigShown = (page: Page, sel: string): Promise<boolean> =>
  page.evaluate(async (s) => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    const shown = () => [...document.querySelectorAll<HTMLElement>(s)].some((el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden');
    p.seek(1e9);
    await new Promise((r) => requestAnimationFrame(r));
    for (const e of [...p.track.entries].reverse()) {
      if (shown()) return true;
      p.seek(e.end - 1);
      await new Promise((r) => requestAnimationFrame(r));
    }
    return shown();
  }, sel);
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

  test('the tangents are drawn when they are mentioned, not with the last band', async ({ page }) => {
    await open(page, 'golden-p03');
    const plot = page.locator('.lt-fig-plot2d');
    // 「这三段正好对应增、减、增三个区间，在 A 点和 B 点，切线是水平的。」
    const cue = await page.evaluate(() => {
      const u = (window as unknown as { __lt: Hook }).__lt.player.track.entries.find((e) => e.utt.id === 'b4.u3')!.utt;
      const of = (ent: string) => u.ops.find((op) => op.k === 'fig.show' && op.ents.includes(ent))!;
      return { band: of('zone(f,3)').t, tan: of('tan(A)').t, said: u.times.find(([c0, c1]) => c0 <= u.say.indexOf('切线') && u.say.indexOf('切线') < c1)![2] };
    });
    expect(cue.tan).toBeGreaterThan(cue.band + 1500);
    expect(cue.tan).toBe(cue.said);
    await seekUtt(page, 'b4.u3', cue.tan - 50);
    await expect(plot.locator('[data-ent="zone(f,3)"]')).toHaveCount(1);
    await expect(plot.locator('[data-ent^="tan"]')).toHaveCount(0);
    await seekUtt(page, 'b4.u3', cue.tan + 200);
    await expect(plot.locator('[data-ent^="tan"]')).toHaveCount(2);
  });

  test('an answer that comes before the graph draws what it talks about', async ({ page }) => {
    const errors = await open(page, 'golden-p03');
    const plot = page.locator('.lt-fig-plot2d');
    await seekUtt(page, 'b3.u6', 3000); // 「所以第一问的答案：增区间是…」; the graph is drawn in the next stanza
    await expect(plot).toBeHidden();
    await page.getByTestId('play').click();
    await page.locator('body').press('Space');
    await page.getByLabel('提问').fill('能不能用并集'); // q5: 「比如 A 点在 D 点的左边，可这两点的函数值都是三」
    await page.getByLabel('提问').press('Enter');
    await expect(page.getByTestId('status')).toHaveText('回答中');
    const level = plot.locator('[data-ent="level(A)"]');
    for (let i = 0; i < 80 && (await level.count()) === 0; i++) await step(page, 250);
    for (const ent of ['axes', 'f', 'A', 'D', 'level(A)']) await expect(plot.locator(`[data-ent="${ent}"]`), ent).toHaveCount(1);
    await expect(plot).toBeVisible();
    expect(await inView(page, '.lt-fig-plot2d')).toBe(true); // the board has scrolled it into view
    // the answer is an overlay: when the lesson resumes, the graph is gone until its own stanza
    for (let i = 0; i < 60 && (await page.getByTestId('status').textContent()) === '回答中'; i++) await step(page, 500);
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    await expect(plot).toBeHidden();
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
    // the block keeps no empty level for the wire (only this answer draws it): it opens for it
    const height = (): Promise<number> => page.locator('.lt-fig-chem').evaluate((el) => el.getBoundingClientRect().height);
    const closed = await height();
    await page.getByTestId('play').click();
    await page.locator('body').press('Space');
    await page.getByLabel('提问').fill('单线桥怎么画');
    await page.getByLabel('提问').press('Enter');
    await expect(page.getByTestId('status')).toHaveText('回答中');
    const wire = page.locator('.lt-fig-chem [data-bridge="wire"]');
    for (let i = 0; i < 60 && (await wire.count()) === 0; i++) await step(page, 250);
    await expect(wire).toHaveCount(1);
    await expect(page.locator('.lt-fig-chem [data-bridge]')).toHaveCount(3);
    await step(page, 2000);
    expect(await height()).toBeGreaterThan(closed + 30);
    // the wire and its label are inside the block, above the double bridge
    const box = await page.locator('.lt-fig-chem').boundingBox();
    const top = await wire.evaluate((el) => el.getBoundingClientRect().top);
    expect(top).toBeGreaterThanOrEqual(box!.y);
    // the answer is an overlay: when the lesson resumes the wire is gone again and the block is as before
    for (let i = 0; i < 120 && (await wire.count()) > 0; i++) await step(page, 500);
    await expect(wire).toHaveCount(0);
    await expect(page.locator('.lt-fig-chem [data-bridge]')).toHaveCount(2);
    expect(await height()).toBe(closed);
    expect(errors).toEqual([]);
  });

  test('a question about the bridges before they are drawn writes the equation and draws them', async ({ page }) => {
    const errors = await open(page, 'golden-p04');
    const chem = page.locator('.lt-fig-chem');
    await seekUtt(page, 'b1.u2', 1000); // nothing on the board yet
    await expect(chem).toBeHidden();
    await page.getByTestId('play').click();
    await page.locator('body').press('Space');
    await page.getByLabel('提问').fill('双线桥怎么画');
    await page.getByLabel('提问').press('Enter');
    await expect(page.getByTestId('status')).toHaveText('回答中');
    const bridges = chem.locator('[data-bridge]');
    for (let i = 0; i < 80 && (await bridges.count()) < 2; i++) await step(page, 250);
    await expect(bridges).toHaveCount(2);
    await expect(chem.locator('[data-term]')).toHaveCount(6);
    await expect(chem.locator('[data-coef]')).toHaveCount(6);
    await expect(chem).toContainText('得到');
    for (let i = 0; i < 60 && (await page.getByTestId('status').textContent()) === '回答中'; i++) await step(page, 500);
    await expect(chem).toBeHidden(); // back in the first stanza, the board is empty again
    expect(errors).toEqual([]);
  });
});

// review defect 6: the header and the caption (both nowrap) used to widen the page at 1024 and 1280
for (const [w, h] of [[1024, 768], [1280, 800]] as const) {
  test.describe(`at ${w} × ${h}`, () => {
    test.use({ viewport: { width: w, height: h } });
    for (const lesson of ['golden-p03', 'golden-p04']) {
      test(`${lesson} never scrolls sideways`, async ({ page }) => {
        await open(page, lesson);
        const worst = await page.evaluate(async () => {
          const p = (window as unknown as { __lt: Hook }).__lt.player;
          let over = 0;
          for (const e of p.track.entries) {
            p.seek((e.start + e.end) / 2);
            await new Promise((r) => requestAnimationFrame(r));
            over = Math.max(over, document.documentElement.scrollWidth - document.documentElement.clientWidth);
            // v0.8 canvas: the board is a viewport the camera moves; it never scrolls itself (overflow: clip)
            const board = document.querySelector('[data-testid="board"]')!;
            over = Math.max(over, board.scrollLeft, board.scrollTop);
          }
          return over;
        });
        expect(worst).toBe(0);
        // the stanza buttons scroll inside the header and the current one is in view
        await seekEnd(page);
        const inside = await page.evaluate(() => {
          const [on, nav] = [document.querySelector('.stanza.on')!.getBoundingClientRect(), document.querySelector('.stanzas')!.getBoundingClientRect()];
          return on.left >= nav.left - 1 && on.right <= nav.right + 1;
        });
        expect(inside).toBe(true);
        // the whole figure is inside the board card while it is drawn (v0.8 canvas: the camera follows the figure's
        // first `fig.show`, and settles there)
        await page.evaluate(() => {
          const p = (window as unknown as { __lt: Hook }).__lt.player;
          const e = p.track.entries.find((x) => x.utt.ops.some((o) => o.k === 'fig.show'))!;
          const op = e.utt.ops.find((o) => o.k === 'fig.show')!;
          p.seek(e.start + op.t + Math.min(300, op.dur / 2));
          (p as unknown as { board: { settleCamera(): void } }).board.settleCamera();
        });
        const fig = await page.locator(':is(.lt-fig, .lt-pin):visible').first().boundingBox();
        const card = await page.locator('.board-card').boundingBox();
        expect(fig!.x).toBeGreaterThanOrEqual(card!.x);
        expect(fig!.x + fig!.width).toBeLessThanOrEqual(card!.x + card!.width + 0.5);
      });
    }
  });
}

test('the home page offers the two v0.2 lessons', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.demo')).toHaveCount(10); // four of v0.1 and v0.2, two of v0.3, two of v0.5, two of v0.8
  await expect(page.locator('.demo', { hasText: '函数的单调性与最值' })).toHaveAttribute('href', /lesson=(golden-)?p03$/);
  await expect(page.locator('.demo', { hasText: '氧化还原配平' })).toHaveAttribute('href', /lesson=(golden-)?p04$/);
});
