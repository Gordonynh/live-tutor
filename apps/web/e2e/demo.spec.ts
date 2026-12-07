// End-to-end demo against the real stack (`pnpm dev`: web 5273, tutor 7860, ingest 7862) with the
// lessons built by `scripts/py tutor-prep p01` / `p02`. Skipped when the stack is not running.
// The screenshots are documentation, not baselines (nothing is compared). They are written to
// docs/demo/ only with LT_DEMO_SHOTS=1; a normal run puts them in the test's output folder
// (e2e/.results/) and leaves docs/demo/ alone.
//   LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts     refresh docs/demo/*.png
//   LT_E2E_INGEST_URL=http://127.0.0.1:17862       an ingest that is not on the default port
import { expect, test, type Page } from '@playwright/test';
import { existsSync, mkdirSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { FakeClock, Player } from '@lt/board-runtime';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const DEMO = `${ROOT}docs/demo/`;
const DEMO_SHOTS = process.env.LT_DEMO_SHOTS === '1';
const INGEST = (process.env.LT_E2E_INGEST_URL ?? 'http://127.0.0.1:7862').replace(/\/$/, '');
const P01_TEXT = '如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。';
const P03_TEXT = '已知函数 f(x)=x^3-3x+1。\n(1) 求 f(x) 的单调区间；\n(2) 求 f(x) 在区间 [-2,2] 上的最大值和最小值。';

type Hook = { player: Player; clock: FakeClock | null; ready: boolean };
const lt = (): Hook => (window as unknown as { __lt: Hook }).__lt;

test.describe.configure({ mode: 'serial' });
test.setTimeout(120_000);

let errors: string[] = [];
test.beforeEach(async ({ page, request }) => {
  const lessons = await request.get('/api/lessons').then((r) => (r.ok() ? (r.json() as Promise<string[]>) : []), () => [] as string[]);
  const ingest = await request.get(`${INGEST}/health`).then((r) => r.ok(), () => false);
  test.skip(!lessons.includes('p01') || !lessons.includes('p02') || !ingest, 'needs `pnpm dev` and `tutor-prep p01` / `p02`');
  if (DEMO_SHOTS) mkdirSync(DEMO, { recursive: true });
  errors = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
});

const shot = (page: Page, name: string): Promise<Buffer> =>
  page.screenshot({ path: DEMO_SHOTS ? `${DEMO}${name}.png` : test.info().outputPath(`${name}.png`) });
const ready = (page: Page): Promise<unknown> => page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true, null, { timeout: 90_000 });
const startOf = (page: Page, utt: string): Promise<number> =>
  page.evaluate((id) => (window as unknown as { __lt: Hook }).__lt.player.track.entries.find((e) => e.utt.id === id)!.start, utt);
const pos = (page: Page): Promise<{ utt: string | null; time: number; state: string }> =>
  page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player.position();
    return { utt: p.utt, time: p.time, state: p.state };
  });
const dashed = (page: Page) => page.locator('.lt-fig line[stroke-dasharray]');
const marks = (page: Page) => page.locator('.lt-material svg path');

async function ask(page: Page, text: string): Promise<void> {
  await page.getByLabel('提问').fill(text);
  await page.getByLabel('提问').press('Enter');
}

test('p01: real audio clock, marks on the photo, dashed hidden edges, a typed question is answered and the sentence replays', async ({ page }) => {
  await page.goto('/?lesson=p01&mic=0');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答'); // a live session (not the local fallback); mic=0, so questions are typed
  await expect(page.locator('.lt-material img')).toHaveJSProperty('complete', true);
  expect(await page.locator('.lt-material img').evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600);

  // 1. plays on the audible clock; the underline / ring / highlight follow the voice
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('讲解中');
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.time > 6500);
  const audio = await page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    return { live: p.audioLive, active: p.audioActive };
  });
  expect(audio.live).toBe(true); // --disable-audio-output keeps the AudioContext running
  expect(audio.active).toBeGreaterThan(0); // a decoded MP3 is scheduled right now
  await expect.poll(() => marks(page).count()).toBeGreaterThanOrEqual(3); // rule + ring + shade (the shade comes with "PA 等于 2")
  await shot(page, 'p01-1-material-marks');

  // 2. the pyramid with its diagonals: hidden edges are dashed
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('已暂停');
  await page.evaluate(async (t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), (await startOf(page, 'b3.u1')) - 50);
  await expect(page.locator('.lt-fig line')).toHaveCount(10); // 8 edges + AC + BD
  await expect(dashed(page)).toHaveCount(5); // AD, CD, PD are behind; AC and BD lie on the hidden base
  await shot(page, 'p01-2-pyramid-dashed-edges');

  // 3. interrupt in the middle of b3.u2 with a typed question
  const start = await startOf(page, 'b3.u2');
  await page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), start + 3000);
  await page.getByTestId('play').click();
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, start + 3400);
  await shot(page, 'p01-3-before-question');
  await ask(page, '为什么角BED是平面角');
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.me')).toHaveText('为什么角BED是平面角');
  await expect(page.locator('.msg.tutor')).toContainText('BE 和 DE 分别在两个半平面里');
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.position().utt === 'qa.q1.u1', null, { timeout: 15_000 });
  await page.waitForTimeout(1500); // into the answer: BE is flashing
  await expect(page.getByTestId('caption')).toContainText('因为 BE 和 DE');
  await shot(page, 'p01-4-answering');

  // 4. after the answer: back at the start of the interrupted sentence
  await page.waitForFunction(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player.position();
    return p.state === 'playing' && p.utt === 'b3.u2';
  }, null, { timeout: 30_000, polling: 50 });
  const back = await pos(page);
  expect(back.time).toBeGreaterThanOrEqual(start);
  expect(back.time).toBeLessThan(start + 1500); // it was interrupted at start + 3400 or later
  await shot(page, 'p01-5-resumed-at-sentence-start');

  // 5. the end of the lesson
  await page.getByTestId('play').click();
  await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.seek(1e9));
  await expect(page.locator('.stanza.on')).toContainText('计算');
  await shot(page, 'p01-6-done');
  expect(errors).toEqual([]);
});

test('p02: fake clock, the prism, a matched answer and the fallback answer both return to the sentence start', async ({ page }) => {
  await page.goto('/?lesson=p02&mic=0&clock=fake');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答');
  const seek = (ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
  const step = (ms: number): Promise<void> =>
    page.evaluate((d) => {
      const h = (window as unknown as { __lt: Hook }).__lt;
      h.clock!.advance(d);
      h.player.render();
    }, ms);

  await seek((await startOf(page, 'b2.u1')) - 50); // b1 done: the givens are marked on the photo
  expect(await marks(page).count()).toBeGreaterThanOrEqual(3);
  await shot(page, 'p02-1-material-marks');

  const start = await startOf(page, 'b3.u2');
  await seek(start + 2000); // the prism with AM and A1M
  expect(await page.locator('.lt-fig line').count()).toBeGreaterThanOrEqual(11);
  expect(await dashed(page).count()).toBeGreaterThanOrEqual(3); // AC, AM, A1M at least
  await shot(page, 'p02-2-prism-dashed-edges');

  /** Asks while b3.u2 is playing; steps the clock through the answer; returns where the lesson resumed. */
  const round = async (question: string, expectSay: string, name: string): Promise<void> => {
    await seek(start + 2000);
    await page.getByTestId('play').click();
    await ask(page, question);
    await expect(page.getByTestId('status')).toHaveText('回答中');
    await expect(page.locator('.msg.tutor').last()).toContainText(expectSay);
    let answering = false;
    for (let i = 0; i < 600; i++) {
      await step(100);
      const p = await pos(page);
      if (p.state === 'answering' && p.utt?.startsWith('qa.') && !p.utt.startsWith('qa._filler') && !answering) {
        answering = true;
        await step(1500);
        await shot(page, name);
      }
      if (p.state === 'playing') break;
    }
    expect(answering).toBe(true);
    const back = await pos(page);
    expect(back.utt).toBe('b3.u2');
    expect(back.time).toBeGreaterThanOrEqual(start);
    expect(back.time).toBeLessThan(start + 200);
    await page.getByTestId('play').click();
    await expect(page.getByTestId('status')).toHaveText('已暂停');
  };
  await round('为什么角A1MA是线面角', '射影', 'p02-3-answering');
  await round('今天天气怎么样', '接入大模型', 'p02-4-fallback-answer');

  await seek(1e9);
  await expect(page.locator('.stanza.on')).toContainText('计算');
  await shot(page, 'p02-5-done');
  expect(errors).toEqual([]);
});

test('upload d1.png on the home page: ingest, ReplayModel, compile, TTS, then a playable lesson', async ({ page }) => {
  // LT_DEMO_COLD=1 empties the TTS cache first, so the preparation takes its real time (edge-tts)
  if (process.env.LT_DEMO_COLD === '1') rmSync(`${ROOT}data/cache/tts`, { recursive: true, force: true });
  await page.goto('/');
  await page.locator('input[type=file]').setInputFiles(`${ROOT}fixtures/golden/d1.png`);
  await shot(page, 'upload-1-home');
  const t0 = Date.now();
  await page.getByRole('button', { name: '开始备课' }).click();
  await page.waitForURL(/lesson=l[0-9a-f]+&material=m[0-9a-f]+/);
  // the progress list is only on screen while the TTS runs (a warm cache makes it too short to catch)
  const done = ready(page);
  await Promise.race([done, page.locator('.steps li.on', { hasText: '配音' }).waitFor({ timeout: 5000 }).then(() => shot(page, 'upload-2-preparing'), () => {})]);
  await done;
  console.log(`[demo] upload → ready in ${((Date.now() - t0) / 1000).toFixed(1)} s`);
  await expect(page.locator('.title')).toHaveText('四棱锥二面角');
  expect(await page.locator('.lt-material img').getAttribute('src')).toMatch(/^\/api\/materials\/m[0-9a-f]+\/pages\/0\.png$/);
  expect(await page.locator('.lt-material img').evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600);
  await page.getByTestId('play').click();
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.time > 6500);
  await expect.poll(() => marks(page).count()).toBeGreaterThanOrEqual(3); // quotes resolved on the uploaded photo
  await page.getByTestId('play').click();
  await shot(page, 'upload-3-ready-playing');
  expect(errors).toEqual([]);
});

test('typing the p01 problem text finds the same lesson', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('textbox').fill(P01_TEXT);
  await page.getByRole('button', { name: '开始备课' }).click();
  await page.waitForURL(/lesson=l[0-9a-f]+/);
  await ready(page);
  await expect(page.locator('.title')).toHaveText('四棱锥二面角');
  expect(errors).toEqual([]);
});

test('an unknown problem (photo or text) is stored and reported as model_not_configured', async ({ page }) => {
  expect(existsSync(fileURLToPath(new URL('./assets/unknown-p03.png', import.meta.url)))).toBe(true);
  await page.goto('/');
  await page.locator('input[type=file]').setInputFiles(fileURLToPath(new URL('./assets/unknown-p03.png', import.meta.url)));
  await page.getByRole('button', { name: '开始备课' }).click();
  await expect(page.getByTestId('failure')).toContainText('这道题暂时讲不了', { timeout: 30_000 });
  await expect(page.getByTestId('failure')).toContainText('还没有接入大模型');
  const img = page.getByAltText('上传的题目');
  await expect(img).toBeVisible();
  await expect.poll(() => img.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600);
  const id = new URL(page.url()).searchParams.get('lesson')!;
  const state = (await (await page.request.get(`/api/lessons/${id}`)).json()) as { status: string; reason: string };
  expect([state.status, state.reason]).toEqual(['failed', 'model_not_configured']);
  await shot(page, 'upload-4-unknown-photo-model-not-configured');

  await page.goto('/');
  await page.getByRole('textbox').fill(P03_TEXT);
  await page.getByRole('button', { name: '开始备课' }).click();
  await expect(page.getByTestId('failure')).toContainText('这道题暂时讲不了', { timeout: 30_000 });
  await shot(page, 'upload-5-unknown-text-model-not-configured');
  // the only console errors allowed are none: a failed lesson is a normal state, not a crash
  expect(errors).toEqual([]);
});
