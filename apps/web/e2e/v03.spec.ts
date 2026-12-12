import { expect, test, type Locator, type Page } from '@playwright/test';
import type { FakeClock, Player } from '@lt/board-runtime';

// v0.3 figures in the real page: the pedigree chart of golden-p05 and the molecules of golden-p06,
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
/** Seeks to the end of sentence `utt`: everything it does is done. */
const afterUtt = (page: Page, utt: string): Promise<void> =>
  page.evaluate((id) => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    p.seek(p.track.entries.find((e) => e.utt.id === id)!.end - 1);
  }, utt);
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

async function ask(page: Page, question: string): Promise<void> {
  await page.getByTestId('play').click();
  await page.locator('body').press('Space');
  await page.getByLabel('提问').fill(question);
  await page.getByLabel('提问').press('Enter');
  await expect(page.getByTestId('status')).toHaveText('回答中');
}

/** Bounding boxes of the elements, in page pixels. */
const boxes = (loc: Locator): Promise<{ x: number; y: number; w: number; h: number }[]> =>
  loc.evaluateAll((els) => els.map((e) => { const r = e.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; }));
const apart = (a: { x: number; y: number; w: number; h: number }, b: { x: number; y: number; w: number; h: number }): boolean =>
  a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;

const PEOPLE = ['I1', 'I2', 'II1', 'II2', 'II3', 'III1'];
const people = (chart: Locator): Locator => chart.locator(PEOPLE.map((id) => `[data-ent="${id}"]`).join(', '));

test.describe('golden-p05: pedigree chart', () => {
  test('draws the chart as it is read out, tags the genotypes and fills the cross table', async ({ page }) => {
    const errors = await open(page, 'golden-p05');
    const chart = page.locator('.lt-fig-pedigree');

    await seekUtt(page, 'b1.u2');
    await expect(chart).toBeHidden();
    await afterUtt(page, 'b2.u1'); // 「第一代…」: the first couple and the legend
    await expect(chart).toBeVisible();
    await expect(chart).not.toHaveAttribute('title', /.+/); // a chart is not turned
    await expect(people(chart)).toHaveCount(2);
    await expect(chart.locator('[data-ent="pair(I1,I2)"]')).toHaveCount(1);
    await expect(chart.locator('[data-ent^="kids("]')).toHaveCount(0);
    await expect(chart.locator('[data-ent="legend"]')).toContainText('患病女性');
    await expect(chart.locator('[data-gen]')).toHaveCount(1);

    await afterUtt(page, 'b2.u3'); // all three generations
    await expect(people(chart)).toHaveCount(6);
    await expect(chart.locator('[data-gen]')).toHaveCount(3);
    await expect(chart.locator('[data-ent^="pair("]')).toHaveCount(2);
    await expect(chart.locator('[data-ent^="kids("]')).toHaveCount(2);
    await expect(chart.locator('[data-ent="II1"]')).toHaveAttribute('data-pheno', 'affected');
    await expect(chart.locator('[data-ent="III1"]')).toHaveAttribute('data-sex', 'unknown');
    await expect(chart.locator('[data-ent="III1"]')).toContainText('?');
    await expect(chart.locator('[data-meas]')).toHaveCount(0);
    // nothing sits on anything else: symbols, their numbers and the numerals
    const parts = [...(await boxes(people(chart))), ...(await boxes(chart.locator('[data-gen]')))];
    for (let i = 0; i < parts.length; i++) for (let j = i + 1; j < parts.length; j++) expect(apart(parts[i]!, parts[j]!), `${i} / ${j}`).toBe(true);

    await afterUtt(page, 'b3.u4'); // 「…都是 Aa」: four genotypes under their symbols
    await expect(chart.locator('[data-meas]')).toHaveCount(4);
    await expect(page).toHaveScreenshot('p05-1-genotypes.png');
    const tagged = await chart.innerHTML();

    await seekEnd(page);
    await expect(chart.locator('[data-ent="ring(II2)"]')).toHaveCount(1);
    await expect(chart.locator('[data-meas]')).toHaveCount(6);
    await expect(page.locator('.lt-table [data-cell]')).toHaveCount(9);
    // every formula is typeset: no monospace fallback anywhere on the board
    await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
    // the tags are clear of each other, and each is under its own symbol (logical px of the block)
    const tags = await boxes(chart.locator('[data-meas]'));
    for (let i = 0; i < tags.length; i++) for (let j = i + 1; j < tags.length; j++) expect(apart(tags[i]!, tags[j]!), `tag ${i} / tag ${j}`).toBe(true);
    for (const id of PEOPLE) {
      const at = (sel: string): Promise<number[]> => chart.locator(sel).evaluate((e) => [Number(e.getAttribute('data-x')), Number(e.getAttribute('data-y'))]);
      const [[sx, sy], [tx, ty]] = [await at(`[data-ent="${id}"]`), await at(`[data-meas="${id}"]`)];
      expect(ty! - sy!, id).toBeGreaterThan(20);
      expect(Math.abs(tx! - sx!), id).toBeLessThan(30);
    }
    await expect(page.getByTestId('status')).toHaveText('讲完了');
    await expect(page).toHaveScreenshot('p05-2-done.png');
    // rendering has no memory
    await afterUtt(page, 'b3.u4');
    expect(await chart.innerHTML()).toBe(tagged);
    expect(errors).toEqual([]);
  });

  test('an answer that comes before the chart draws it, flashes the parents, and takes it away again', async ({ page }) => {
    const errors = await open(page, 'golden-p05');
    const chart = page.locator('.lt-fig-pedigree');
    await seekUtt(page, 'b1.u2', 800);
    await expect(chart).toBeHidden();
    await ask(page, '父母为什么都是Aa'); // q3: show G.chart, then flashes II-1, I-1, I-2
    const flash = chart.locator('circle[stroke="#f76707"]');
    for (let i = 0; i < 80 && (await flash.count()) === 0; i++) await step(page, 250);
    await expect(flash).not.toHaveCount(0); // II-1 is flashed while the chart is still being drawn
    await expect(chart).toBeVisible();
    for (let i = 0; i < 20 && (await people(chart).count()) < 6; i++) await step(page, 250);
    await expect(people(chart)).toHaveCount(6);
    await expect(chart.locator('[data-ent^="kids("]')).toHaveCount(2);
    for (let i = 0; i < 80 && (await page.getByTestId('status').textContent()) === '回答中'; i++) await step(page, 500);
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    await expect(chart).toBeHidden();
    expect(errors).toEqual([]);
  });
});

test.describe('golden-p06: molecules', () => {
  /** depth of every atom of a molecule, in document order */
  const depths = (mol: Locator): Promise<number[]> => mol.locator('[data-atom]').evaluateAll((els) => els.map((e) => Number(e.getAttribute('data-z'))));
  const sorted = (zs: number[]): boolean => zs.every((z, i) => i === 0 || zs[i - 1]! <= z);

  test('builds the models, shows lone pairs and outlines, turns them and marks the angles', async ({ page }) => {
    const errors = await open(page, 'golden-p06');
    const fig = page.locator('.lt-fig-mol3d');
    const mol = (id: string): Locator => fig.locator(`[data-mol="${id}"]`);

    await seekUtt(page, 'b2.u1');
    await expect(fig).toBeHidden();
    await afterUtt(page, 'b2.u2'); // methane on its own
    await expect(fig).toBeVisible();
    await expect(fig).toHaveAttribute('title', '拖动旋转，双击复位');
    await expect(fig.locator('[data-mol]')).toHaveCount(1);
    await expect(mol('CH4').locator('[data-atom]')).toHaveCount(5);
    await expect(mol('CH4').locator('[data-bond]')).toHaveCount(4);
    const cx = Number(await mol('CH4').getAttribute('data-cx'));

    await afterUtt(page, 'b3.u5'); // three molecules, two with lone pairs, each with its name
    await expect(fig.locator('[data-mol]')).toHaveCount(3);
    expect(Number(await mol('CH4').getAttribute('data-cx'))).toBe(cx); // a cell does not move when the others appear
    await expect(fig.locator('[data-lobe]')).toHaveCount(3);
    await expect(fig.locator('[data-ent="cage(CH4)"], [data-ent="cage(NH3)"]')).toHaveCount(2);
    await expect(fig.locator('[data-shape]')).toHaveText(['正四面体形', '三角锥形', 'V 形']);
    for (const id of ['CH4', 'NH3', 'H2O']) expect(sorted(await depths(mol(id))), id).toBe(true);
    await expect(page).toHaveScreenshot('p06-1-shapes.png');
    const before = await depths(mol('NH3'));

    await afterUtt(page, 'b3.u6'); // `view M spin=25 pitch=30`: all of them turn, in place
    expect(await depths(mol('NH3'))).not.toEqual(before);
    for (const id of ['CH4', 'NH3', 'H2O']) expect(sorted(await depths(mol(id))), id).toBe(true);
    expect(Number(await mol('CH4').getAttribute('data-cx'))).toBe(cx);

    await seekEnd(page);
    await expect(fig.locator('[data-mol]')).toHaveCount(4);
    await expect(fig.locator('[data-bond^="CO2"][data-order="2"]')).toHaveCount(2);
    await expect(fig.locator('[data-ent^="ang("]')).toHaveCount(4);
    await expect(fig.locator('[data-meas]')).toHaveCount(4);
    await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
    // each value is written beside its own model, clear of the other values and of the formulas (v0.8: measured on
    // the last page that shows the models, the original or the copy pinned at its top)
    expect(await seekFigShown(page, ':is(.lt-fig-mol3d, .lt-pin-mol3d)')).toBe(true);
    const shown = page.locator(':is(.lt-fig-mol3d, .lt-pin-mol3d):visible').first();
    const [vals, forms] = [await boxes(shown.locator('[data-meas]')), await boxes(shown.locator('[data-formula]'))];
    for (let i = 0; i < vals.length; i++) {
      for (let j = i + 1; j < vals.length; j++) expect(apart(vals[i]!, vals[j]!), `value ${i} / value ${j}`).toBe(true);
      for (const f of forms) expect(apart(vals[i]!, f), `value ${i}`).toBe(true);
      expect(Math.abs(vals[i]!.x + vals[i]!.w / 2 - (forms[i]!.x + forms[i]!.w / 2))).toBeLessThan(forms[1]!.x - forms[0]!.x);
    }
    await seekEnd(page);
    await expect(page.getByTestId('status')).toHaveText('讲完了');
    await expect(page).toHaveScreenshot('p06-2-done.png');
    expect(errors).toEqual([]);
  });

  test('a drag turns every molecule and a double click puts them back', async ({ page }) => {
    const errors = await open(page, 'golden-p06');
    // v0.8: the last page with the molecules on it (the original or the copy pinned at its top; the copy turns too)
    expect(await seekFigShown(page, ':is(.lt-fig-mol3d, .lt-pin-mol3d)')).toBe(true);
    const fig = page.locator(':is(.lt-fig-mol3d, .lt-pin-mol3d):visible').first();
    // v0.8 canvas: the molecules may be in a column the camera has left; bring them into view
    await fig.evaluate((el) => {
      const board = (window as unknown as { __lt: { player: { board: { lookAt(el: HTMLElement, animate?: boolean): void } } } }).__lt.player.board;
      board.lookAt(el as HTMLElement, false);
    });
    const still = await fig.innerHTML();
    const z0 = await depths(fig.locator('[data-mol="CO2"]'));
    const box = (await fig.boundingBox())!;
    const [x, y] = [box.x + box.width / 2, box.y + box.height / 3];
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + 160, y + 50, { steps: 8 });
    await page.mouse.up();
    expect(await fig.innerHTML()).not.toBe(still);
    expect(await depths(fig.locator('[data-mol="CO2"]'))).not.toEqual(z0);
    for (const id of ['CH4', 'NH3', 'H2O', 'CO2']) expect(sorted(await depths(fig.locator(`[data-mol="${id}"]`))), id).toBe(true);
    expect(await fig.innerHTML()).not.toContain('NaN');
    await expect(page).toHaveScreenshot('p06-3-turned.png');
    await fig.dblclick({ position: { x: box.width / 2, y: box.height / 3 } });
    expect(await fig.innerHTML()).toBe(still);
    expect(errors).toEqual([]);
  });

  test('an answer that comes before the models draws the one it talks about', async ({ page }) => {
    const errors = await open(page, 'golden-p06');
    const fig = page.locator('.lt-fig-mol3d');
    await seekUtt(page, 'b1.u2', 800);
    await expect(fig).toBeHidden();
    await ask(page, '二氧化碳为什么是直线形'); // q14: show M.mol(CO2), later its shape
    const shape = fig.locator('[data-shape="CO2"]');
    for (let i = 0; i < 120 && (await shape.count()) === 0; i++) await step(page, 250);
    await expect(shape).toHaveText('直线形');
    await expect(fig.locator('[data-mol]')).toHaveCount(1);
    await expect(fig.locator('[data-atom]')).toHaveCount(3);
    for (let i = 0; i < 80 && (await page.getByTestId('status').textContent()) === '回答中'; i++) await step(page, 500);
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    await expect(fig).toBeHidden();
    expect(errors).toEqual([]);
  });
});

for (const [w, h] of [[1024, 768], [1280, 800]] as const) {
  test.describe(`at ${w} × ${h}`, () => {
    test.use({ viewport: { width: w, height: h } });
    for (const lesson of ['golden-p05', 'golden-p06']) {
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

test('the home page offers the two v0.3 lessons', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.demo')).toHaveCount(10); // p01–p06, the v0.5 general-tier samples p08, p09, the v0.8 demos p10, p11
  await expect(page.locator('.demo', { hasText: '等差数列' })).toHaveAttribute('href', /lesson=(golden-)?p08$/);
  await expect(page.locator('.demo', { hasText: '遗传系谱与患病概率' })).toHaveAttribute('href', /lesson=(golden-)?p05$/);
  await expect(page.locator('.demo', { hasText: '分子的空间结构与键角' })).toHaveAttribute('href', /lesson=(golden-)?p06$/);
});
