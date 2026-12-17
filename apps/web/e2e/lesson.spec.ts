import { expect, test, type Page } from '@playwright/test';
import type { FakeClock, Player } from '@lt/board-runtime';

// The page runs on a FakeClock (`?clock=fake`): time only moves when the test moves it, so every
// screenshot is a pure function of the lesson and the time.
type Hook = { player: Player; clock: FakeClock; ready: boolean };
const hook = (): Hook => (window as unknown as { __lt: Hook }).__lt;

async function open(page: Page, lesson: string): Promise<string[]> {
  const errors: string[] = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`/?lesson=${lesson}&clock=fake`);
  await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true);
  await page.evaluate(() => document.fonts.ready);
  return errors;
}

const seek = (page: Page, ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
const step = (page: Page, ms: number): Promise<void> =>
  page.evaluate((d) => {
    const lt = (window as unknown as { __lt: Hook }).__lt;
    lt.clock.advance(d);
    lt.player.render();
  }, ms);

test.describe('golden-p01 on a fake clock', () => {
  // five moments of the lesson (ms on the main track)
  const shots: [name: string, ms: number, what: string][] = [
    ['p01-1-marking', 4300, 'underline done, ring and highlight half drawn on the photo'],
    ['p01-2-figure', 20000, 'pyramid with hidden edges dashed, diagonals and right angle'],
    ['p01-3-writing', 35700, 'first derivation line being written, face PAC flashing'],
    ['p01-4-construct', 46800, 'BE with its right angle, DE half drawn'],
    ['p01-5-done', 74250, 'everything written, conclusion boxed, figure turned'],
  ];

  test('renders the same picture at five times', async ({ page }) => {
    const errors = await open(page, 'golden-p01');
    await expect(page.getByTestId('status')).toHaveText('已暂停');
    for (const [name, ms] of shots) {
      await seek(page, ms);
      await expect(page).toHaveScreenshot(`${name}.png`);
    }
    // seeking back gives the earlier picture again: rendering has no memory
    await seek(page, shots[1]![1]);
    await expect(page).toHaveScreenshot(`${shots[1]![0]}.png`);
    expect(errors).toEqual([]);
  });

  test('plays and pauses with the button and follows the clock', async ({ page }) => {
    const errors = await open(page, 'golden-p01');
    await page.getByTestId('play').click();
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    await step(page, 3000);
    await expect(page.getByTestId('caption')).toContainText('先看题目。底面是边长为 2 的正方形');
    expect(await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.position().utt)).toBe('b1.u1');
    await page.getByTestId('play').click();
    await expect(page.getByTestId('status')).toHaveText('已暂停');
    await step(page, 5000);
    expect(await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.time)).toBe(3000);
    expect(errors).toEqual([]);
  });

  test('space interrupts, a typed question is answered, then the sentence replays from its start', async ({ page }) => {
    const errors = await open(page, 'golden-p01');
    const start = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.track.entries.find((e) => e.utt.id === 'b3.u2')!.start);
    await seek(page, start + 5000);
    await page.getByTestId('play').click();
    await page.locator('body').press('Space');
    await expect(page.getByTestId('status')).toHaveText('在听…');
    await expect(page.getByLabel('提问')).toBeFocused();

    await page.getByLabel('提问').fill('为什么角 BED 是平面角？');
    await page.getByLabel('提问').press('Enter');
    await expect(page.getByTestId('status')).toHaveText('回答中');
    await expect(page.locator('.msg.me')).toHaveText('为什么角 BED 是平面角？');
    await expect(page.locator('.msg.tutor')).toContainText('BE 和 DE 分别在两个半平面里');

    await step(page, 1730 + 350 + 700); // filler, gap, then into the answer: BE is flashing
    await expect(page.getByTestId('caption')).toContainText('因为 BE 和 DE');
    await expect(page).toHaveScreenshot('p01-6-answer.png');

    await step(page, 8890 + 600); // rest of the answer and the pause after it
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    const pos = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.position());
    expect([pos.utt, pos.time]).toEqual(['b3.u2', start]);
    expect(errors).toEqual([]);
  });

  test('the figure rotates when dragged and hidden edges are recomputed', async ({ page }) => {
    const errors = await open(page, 'golden-p01');
    await seek(page, 20000);
    const fig = page.locator('.lt-fig');
    const dashed = fig.locator('line[stroke-dasharray]');
    await expect(dashed).toHaveCount(5);
    const box = (await fig.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2 - 220, { steps: 6 });
    await page.mouse.up();
    await expect(dashed).toHaveCount(2); // seen from below only PC and PD are hidden
    await fig.dblclick();
    await expect(dashed).toHaveCount(5);
    expect(errors).toEqual([]);
  });
});

test('golden-p02 loads and draws the prism', async ({ page }) => {
  const errors = await open(page, 'golden-p02');
  const dashed = page.locator('.lt-fig line[stroke-dasharray]');
  await seek(page, 70000); // everything drawn, before the final turn
  await expect(page.locator('.lt-fig line')).toHaveCount(11);
  await expect(dashed).toHaveCount(3); // AC, AM, A1M
  await seek(page, 1e9); // turned by −12°: face BCC1B1 still faces the viewer, the same three edges are hidden
  await expect(dashed).toHaveCount(3);
  await expect(page).toHaveScreenshot('p02-done.png');
  expect(errors).toEqual([]);
});

test('a lesson of the tutor service plays its audio and answers through the session socket', async ({ page }) => {
  // needs `pnpm dev` (tutor on 7860) and `scripts/py tutor-prep p01`; skipped otherwise
  const state = await page.request.get('/api/lessons/p01').then((r) => (r.ok() ? r.json() : null), () => null);
  test.skip(state?.status !== 'ready', 'tutor service or lesson p01 not available');
  const errors: string[] = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto('/?lesson=p01&mic=0'); // real audible clock; no microphone in the test browser
  await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true);
  await expect(page.locator('.session')).toHaveText(/^(语音|打字)问答$/); // a session, not the local fallback

  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('讲解中');
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.time > 1500);
  // Sound can only be checked where the browser's AudioContext actually runs; on a machine where
  // it is stalled the player falls back to the wall clock and the lesson plays silently.
  const audio = await page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    return { live: p.audioLive, active: p.audioActive };
  });
  if (audio.live && state.lesson.stanzas[0].utts[0].audio !== null) expect(audio.active).toBeGreaterThan(0);
  else console.warn('[e2e] AudioContext is not live here: audio output not checked');
  await expect(page.locator('.lt-material svg path').first()).toBeVisible(); // marks follow the voice

  await page.getByLabel('提问').fill('为什么角BED是平面角');
  await page.getByLabel('提问').press('Enter');
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor')).toContainText('BE 和 DE 分别在两个半平面里');
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.position().utt === 'qa.q1.u1', null, { timeout: 15_000 });
  await page.getByTestId('interrupt').click(); // stop the answer; the lesson stays where it was interrupted
  await expect(page.getByTestId('status')).toHaveText('在听…');
  await page.waitForTimeout(350); // v0.7 §6.5: presses closer than 300 ms are one press (debounce)
  await page.getByTestId('interrupt').click(); // never mind, go on
  await expect(page.getByTestId('status')).not.toHaveText('在听…');
  expect(errors).toEqual([]);
});

test('an unknown lesson shows a clear message instead of crashing', async ({ page }) => {
  await page.goto('/?lesson=golden-nope');
  await expect(page.getByTestId('failure')).toContainText('没有这节样例课');
  await expect(page.getByTestId('failure')).toContainText('回首页从「样例课」里挑一节。');
  await expect(page.getByTestId('failure')).not.toContainText('golden'); // no internal ids on screen
});

// COPY-1: the standalone lesson page has 「← 返回」 at the top left: back where the student came from, else home
test('「← 返回」 goes back to the page the lesson was opened from', async ({ page }) => {
  await page.goto('/library');
  await page.evaluate(() => location.assign('/?lesson=golden-p01'));
  await expect(page).toHaveURL(/\?lesson=golden-p01/);
  const back = page.locator('header.top').getByTestId('back-link');
  await expect(back).toHaveText('← 返回');
  await back.click();
  await expect(page).toHaveURL(/\/library$/);
});

test('「← 返回」 without history (a bookmark, a new tab) opens the home page', async ({ page }) => {
  await page.goto('/?lesson=golden-p01');
  await page.locator('header.top').getByTestId('back-link').click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId('back-link')).toHaveCount(0);
});

test('the home page lists the demo lessons', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('link', { name: /四棱锥二面角/ })).toHaveAttribute('href', /^\/\?lesson=(golden-)?p01$/);
});
