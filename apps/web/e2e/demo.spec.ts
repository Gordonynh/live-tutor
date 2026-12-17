// End-to-end demo against the real stack (`pnpm dev`: web 5273, tutor 7860, ingest 7862) with the
// lessons built by `scripts/py tutor-prep p01` … `p06`. Skipped when the stack is not running.
// The screenshots are documentation, not baselines (nothing is compared). They are written to
// docs/demo/ only with LT_DEMO_SHOTS=1; a normal run puts them in the test's output folder
// (e2e/.results/) and leaves docs/demo/ alone.
//   LT_DEMO_SHOTS=1 pnpm test:e2e demo.spec.ts     refresh docs/demo/*.png
//   LT_E2E_INGEST_URL=http://127.0.0.1:17862       an ingest that is not on the default port
import { expect, test, type Page } from '@playwright/test';
import { existsSync, mkdirSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { FakeClock, Player } from '@lt/board-runtime';
import { dropSessions, lessonUrl, remember, sendAndOpen, sendProblem, silentLesson } from './chat';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const DEMO = `${ROOT}docs/demo/`;
const DEMO_SHOTS = process.env.LT_DEMO_SHOTS === '1';
const INGEST = (process.env.LT_E2E_INGEST_URL ?? 'http://127.0.0.1:7862').replace(/\/$/, '');
const P01_TEXT = '如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。';
// a fixture problem that has no hand-written script (p03 and p04 got theirs in v0.2, p05 and p06 in v0.3)
// FIX3 §1: p05 with one letter changed (Aa → aa, the answer is then 1/3, not 1/6)
const P05_NEAR_TEXT = '某常染色体隐性遗传病，I-1 与 I-2 表现正常，生有患病女儿 II-1 和正常儿子 II-2。II-2 与一个基因型为 aa 的患病女性结婚，求他们生一个患病孩子的概率。';
const P07_TEXT = '豌豆的黄色（Y）对绿色（y）为显性，圆粒（R）对皱粒（r）为显性，两对基因独立遗传。基因型为 YyRr 的植株自交，求子代中绿色皱粒所占的比例。';

type Hook = { player: Player; clock: FakeClock | null; ready: boolean };
const lt = (): Hook => (window as unknown as { __lt: Hook }).__lt;

test.describe.configure({ mode: 'serial' });
test.setTimeout(120_000);

let errors: string[] = [];
test.afterEach(({ request }) => dropSessions(request));
test.beforeEach(async ({ page, request }) => {
  const lessons = await request.get('/api/lessons').then((r) => (r.ok() ? (r.json() as Promise<string[]>) : []), () => [] as string[]);
  const ingest = await request.get(`${INGEST}/health`).then((r) => r.ok(), () => false);
  test.skip(['p01', 'p02', 'p03', 'p04', 'p05', 'p06'].some((id) => !lessons.includes(id)) || !ingest, 'needs `pnpm dev` and `tutor-prep p01` … `p06`');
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

/** True when the running tutor has a model for the role (the developer's own settings): the tests that expect
 *  「还没有接入大模型」 then skip instead of preparing a real lesson on that model (and spending its quota). */
const bound = async (page: Page, role: string): Promise<boolean> => {
  const r = await page.request.get('/api/settings/providers').catch(() => null);
  if (!r?.ok()) return false;
  const roles = ((await r.json()) as { roles?: { role: string; binding: unknown }[] }).roles ?? [];
  return !!roles.find((x) => x.role === role)?.binding;
};

test('p01: real audio clock, marks on the photo, dashed hidden edges, a typed question is answered and the sentence replays', async ({ page, request }) => {
  const silent = await silentLesson(request, 'p01');
  test.skip(!!silent, silent ?? '');
  await page.goto('/?lesson=p01&mic=0');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答'); // a live session (not the local fallback); mic=0, so questions are typed
  await expect(page.locator('.lt-material img')).toHaveJSProperty('complete', true);
  // the canvas card does not wait for the photo before the lesson is ready: wait for it to decode
  await expect.poll(() => page.locator('.lt-material img').evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600);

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
  // with a model bound to the answerer role (the developer's own settings) the off-topic question is answered by
  // that model; only without one the fixed fallback says the model is not connected
  const providers = await page.request.get('/api/settings/providers').then((r) => (r.ok() ? r.json() : null), () => null);
  const answerer = (providers as { roles?: { role: string; binding: unknown }[] } | null)?.roles?.find((r) => r.role === 'answerer');
  const fallbackSay: string | RegExp = answerer?.binding ? /\S/ : '接入大模型';
  if (answerer?.binding) test.setTimeout(180_000);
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
  const round = async (question: string, expectSay: string | RegExp, name: string): Promise<void> => {
    await seek(start + 2000);
    await page.getByTestId('play').click();
    await ask(page, question);
    await expect(page.getByTestId('status')).toHaveText('回答中');
    await expect(page.locator('.msg.tutor').last()).toContainText(expectSay);
    let answering = false;
    // a real answerer takes real seconds to reply: step the lesson clock until it has (the filler plays meanwhile)
    const until = Date.now() + (answerer?.binding ? 90_000 : 0);
    for (let i = 0; i < 600 || Date.now() < until; i++) {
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
  await round('今天天气怎么样', fallbackSay, 'p02-4-fallback-answer');

  await seek(1e9);
  await expect(page.locator('.stanza.on')).toContainText('计算');
  await shot(page, 'p02-5-done');
  expect(errors).toEqual([]);
});

test('p03: fake clock, trend table, function graph, a matched answer flashes the graph and the sentence replays', async ({ page }) => {
  await page.goto('/?lesson=p03&mic=0&clock=fake');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答');
  await expect(page.locator('.title')).toHaveText('函数的单调性与最值');
  const seek = (ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
  const step = (ms: number): Promise<void> =>
    page.evaluate((d) => {
      const h = (window as unknown as { __lt: Hook }).__lt;
      h.clock!.advance(d);
      h.player.render();
    }, ms);
  const plot = page.locator('.lt-fig-plot2d');
  const cells = page.locator('.lt-table [data-cell]');

  await seek((await startOf(page, 'b2.u1')) - 50); // b1 done: the function, the two questions and [-2,2] are marked on the photo
  expect(await marks(page).count()).toBeGreaterThanOrEqual(4);
  await shot(page, 'p03-1-material-marks');

  // the table: the extremum cells wait for their values to be said
  await seek((await startOf(page, 'b3.u5')) + 1500);
  await expect(cells).toHaveCount(16);
  await seek((await startOf(page, 'b4.u1')) - 50);
  await expect(cells).toHaveCount(18);
  await expect(page.locator('.lt-table')).toContainText('极大值');
  await expect(plot).toBeHidden();
  await shot(page, 'p03-2-trend-table');

  await seek((await startOf(page, 'b4.u2')) + 4200); // the curve is on its way from A down to B
  await expect(plot.locator('[data-ent^="arc"]')).toHaveCount(2);
  await shot(page, 'p03-3-graph-drawing');

  await seek((await startOf(page, 'b5.u1')) - 50); // the three monotonic intervals shaded, horizontal tangents at A and B
  for (const ent of ['zone(f,1)', 'zone(f,2)', 'zone(f,3)', 'tan(A)', 'tan(B)', 'A', 'B']) await expect(plot.locator(`[data-ent="${ent}"]`), ent).toHaveCount(1);
  await shot(page, 'p03-4-monotonic-intervals-and-extrema');

  // interrupt b5.u3 with a question no trigger spells out literally
  const start = await startOf(page, 'b5.u3');
  await seek(start + 2000);
  await page.getByTestId('play').click();
  await ask(page, '极大值和最大值不是一个东西吗');
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor', { hasText: '极值只和它附近的点比' })).toHaveCount(1);
  let answering = false;
  for (let i = 0; i < 600; i++) {
    await step(100);
    const p = await pos(page);
    if (p.state === 'answering' && p.utt === 'qa.q9.u2' && !answering) {
      answering = true;
      // "右端点 D 的函数值也是三": D (the right-most point) and the level line through A flash
      const flashing = (): Promise<boolean> =>
        plot.locator('circle[stroke="#f76707"]').evaluateAll((els) => els.some((e) => Number(e.getAttribute('cx')) > 400 && Number(e.getAttribute('r')) > 9));
      for (let k = 0; k < 160 && !(await flashing()); k++) await step(50);
      expect(await flashing()).toBe(true);
      await shot(page, 'p03-5-answering');
    }
    if (p.state === 'playing') break;
  }
  expect(answering).toBe(true);
  const back = await pos(page);
  expect(back.utt).toBe('b5.u3');
  expect(back.time).toBeGreaterThanOrEqual(start);
  expect(back.time).toBeLessThan(start + 200);
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('已暂停');

  await seek(1e9);
  await expect(page.locator('.stanza.on')).toContainText('闭区间上的最值');
  for (const ent of ['span', 'C', 'D', 'level(A)', 'level(B)']) await expect(plot.locator(`[data-ent="${ent}"]`), ent).toHaveCount(1);
  await shot(page, 'p03-6-done');
  expect(errors).toEqual([]);
});

test('p04: real audio clock, oxidation states, coefficients, a question draws the single-line bridge and the sentence replays', async ({ page, request }) => {
  const silent = await silentLesson(request, 'p04');
  test.skip(!!silent, silent ?? '');
  await page.goto('/?lesson=p04&mic=0');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答');
  await expect(page.locator('.title')).toHaveText('氧化还原方程式配平');
  const seek = (ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
  const chem = page.locator('.lt-fig-chem');

  // 1. plays on the audible clock; the equation and the two tasks are marked on the photo
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('讲解中');
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, (await startOf(page, 'b1.u3')) + 500);
  const audio = await page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    return { live: p.audioLive, active: p.audioActive };
  });
  expect(audio.live).toBe(true);
  expect(audio.active).toBeGreaterThan(0);
  await expect.poll(() => marks(page).count()).toBeGreaterThanOrEqual(3); // rule under the equation, ring on 配平, rule under 双线桥…
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, (await startOf(page, 'b2.u1')) - 300); // the plan is on the board
  await shot(page, 'p04-1-material-marks');
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('已暂停');

  // 2. the skeleton with the oxidation states of Mn and Cl; mhchem typesets every formula
  await seek((await startOf(page, 'b3.u1')) - 50);
  await expect(chem.locator('[data-term]')).toHaveCount(6);
  await expect(chem.locator('[data-ox]')).toHaveCount(4);
  await expect(chem.locator('[data-coef]')).toHaveCount(0);
  await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
  await shot(page, 'p04-2-oxidation-states');

  // 3. coefficients from the electron count, the rest still open
  await seek((await startOf(page, 'b4.u2')) + 9000);
  await expect(chem.locator('[data-coef]')).toHaveCount(4);
  await shot(page, 'p04-3-coefficients');

  // 4. interrupt b5.u5 (both bridges are drawn) and ask for the other notation
  const start = await startOf(page, 'b5.u5');
  await seek(start + 1500);
  await expect(chem.locator('[data-bridge]')).toHaveCount(2);
  await page.getByTestId('play').click();
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, start + 1900);
  await ask(page, '那单线桥呢');
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor', { hasText: '单线桥只画一条' })).toHaveCount(1);
  const wire = chem.locator('[data-bridge="wire"]');
  await expect(wire).toHaveCount(1, { timeout: 20_000 });
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.position().utt === 'qa.q7.u2', null, { timeout: 20_000 });
  await page.waitForTimeout(1200); // the wire is complete, with the total above it
  await expect(chem.locator('[data-bridge]')).toHaveCount(3);
  await shot(page, 'p04-4-answering-single-line-bridge');

  // 5. after the answer: the wire is gone, the interrupted sentence starts again
  await page.waitForFunction(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player.position();
    return p.state === 'playing' && p.utt === 'b5.u5';
  }, null, { timeout: 30_000, polling: 50 });
  const back = await pos(page);
  expect(back.time).toBeGreaterThanOrEqual(start);
  expect(back.time).toBeLessThan(start + 1500);
  await expect(wire).toHaveCount(0);
  await shot(page, 'p04-5-resumed-at-sentence-start');

  // 6. the end: six coefficients, the arrow replaced by the long equals, both bridges with their electron counts
  await page.getByTestId('play').click();
  await seek(1e9);
  await expect(page.locator('.stanza.on')).toContainText('画双线桥');
  await expect(chem.locator('[data-coef]')).toHaveCount(6);
  await expect(chem.locator('[data-ent="eqsign"]')).toHaveCount(1);
  await expect(chem.locator('[data-bridge]')).toHaveCount(2);
  await shot(page, 'p04-6-done');
  expect(errors).toEqual([]);
});

test('p05: fake clock, the chart drawn generation by generation, genotype tags, the cross table, a matched answer and the sentence replays', async ({ page, request }) => {
  await page.goto('/?lesson=p05&mic=0&clock=fake');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答');
  await expect(page.locator('.title')).toHaveText('遗传系谱与患病概率');
  const seek = (ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
  const step = (ms: number): Promise<void> =>
    page.evaluate((d) => {
      const h = (window as unknown as { __lt: Hook }).__lt;
      h.clock!.advance(d);
      h.player.render();
    }, ms);
  const chart = page.locator('.lt-fig-pedigree');
  const cells = page.locator('.lt-table [data-cell]');
  const people = chart.locator(['I1', 'I2', 'II1', 'II2', 'II3', 'III1'].map((id) => `[data-ent="${id}"]`).join(', '));
  // the lesson is voiced from start to end (edge-tts), although this test runs it on the fake clock
  const voiced = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.track.entries.map((e) => Boolean(e.utt.audio)));
  expect(voiced.length).toBe(24);
  // a silent stack (tutor-prep --tts silent) has no audio files; the rest of this test runs on the fake clock anyway
  if (!(await silentLesson(request, 'p05'))) expect(voiced.every(Boolean)).toBe(true);

  await seek((await startOf(page, 'b2.u1')) - 50); // b1 done: the givens, the question and the frame round the printed chart
  expect(await marks(page).count()).toBeGreaterThanOrEqual(6);
  await expect(chart).toBeHidden();
  await shot(page, 'p05-1-material-marks');

  await seek((await startOf(page, 'b2.u4')) - 50); // three generations, the legend
  await expect(people).toHaveCount(6);
  await expect(chart.locator('[data-gen]')).toHaveCount(3);
  await expect(chart.locator('[data-ent="legend"]')).toContainText('患病女性');
  await expect(chart.locator('[data-meas]')).toHaveCount(0);
  await shot(page, 'p05-2-pedigree-chart');

  await seek((await startOf(page, 'b4.u1')) - 50); // the mode of inheritance is on the board, four genotypes under their symbols
  await expect(chart.locator('[data-meas]')).toHaveCount(4);
  await expect(page.locator('.lt-board')).toContainText('无中生有为隐性');
  await shot(page, 'p05-3-genotypes');

  await seek((await startOf(page, 'b4.u3')) - 50); // the ring round II-2 and the 2 × 2 cross table
  await expect(chart.locator('[data-ent="ring(II2)"]')).toHaveCount(1);
  await expect(cells).toHaveCount(9);
  await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
  await shot(page, 'p05-4-cross-table');

  // interrupt b5.u2 with a typed question
  const start = await startOf(page, 'b5.u2');
  await seek(start + 1500);
  await page.getByTestId('play').click();
  await ask(page, '三分之二是怎么来的');
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor', { hasText: '比例是一比二比一' })).toHaveCount(1);
  let answering = false;
  for (let i = 0; i < 600; i++) {
    await step(100);
    const p = await pos(page);
    if (p.state === 'answering' && p.utt === 'qa.q5.u2' && !answering) {
      answering = true;
      // "二代二号已经知道是正常的": II-2 flashes
      const flashing = (): Promise<boolean> => chart.locator('circle[stroke="#f76707"]').count().then((n) => n > 0);
      for (let k = 0; k < 200 && !(await flashing()); k++) await step(50);
      expect(await flashing()).toBe(true);
      await step(150);
      await shot(page, 'p05-5-answering');
    }
    if (p.state === 'playing') break;
  }
  expect(answering).toBe(true);
  const back = await pos(page);
  expect(back.utt).toBe('b5.u2');
  expect(back.time).toBeGreaterThanOrEqual(start);
  expect(back.time).toBeLessThan(start + 200);
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('已暂停');

  await seek(1e9);
  await expect(page.locator('.stanza.on')).toContainText('算孩子患病的概率');
  await expect(chart.locator('[data-meas]')).toHaveCount(6);
  // v0.8: the last page shows the chart again as the copy pinned at its top (the original is on an earlier page)
  await expect(page.locator(':is(.lt-fig-pedigree, .lt-pin-pedigree):visible').first().locator('[data-meas="III1"]')).toBeVisible();
  await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
  await shot(page, 'p05-6-done');
  expect(errors).toEqual([]);
});

test('p06: real audio clock, four molecules, lone pairs, bond angles, an early question draws the molecule it is about and the sentence replays', async ({ page, request }) => {
  const silent = await silentLesson(request, 'p06');
  test.skip(!!silent, silent ?? '');
  await page.goto('/?lesson=p06&mic=0');
  await ready(page);
  await expect(page.locator('.session')).toHaveText('文字问答');
  await expect(page.locator('.title')).toHaveText('分子的空间结构与键角');
  const seek = (ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
  const fig = page.locator('.lt-fig-mol3d');
  const voiced = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.track.entries.map((e) => Boolean(e.utt.audio)));
  expect(voiced.length).toBe(27);
  expect(voiced.every(Boolean)).toBe(true);

  // 1. plays on the audible clock; the three bond angles and the tasks are marked on the photo
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('讲解中');
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, (await startOf(page, 'b1.u2')) + 500);
  const audio = await page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    return { live: p.audioLive, active: p.audioActive };
  });
  expect(audio.live).toBe(true);
  expect(audio.active).toBeGreaterThan(0);
  await expect.poll(() => marks(page).count()).toBeGreaterThanOrEqual(2);
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('已暂停');
  await seek((await startOf(page, 'b2.u1')) - 50); // b1 done
  expect(await marks(page).count()).toBeGreaterThanOrEqual(5);
  await expect(fig).toBeHidden();
  await shot(page, 'p06-1-material-marks');

  // 2. an early question: ammonia is not on the board yet, the answer draws it with its outline, lone pair and name
  const start = await startOf(page, 'b2.u4');
  await seek(start + 1500);
  await expect(fig.locator('[data-mol]')).toHaveCount(1); // methane only
  await shot(page, 'p06-2-counting-electron-pairs');
  await page.getByTestId('play').click();
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, start + 1900);
  await ask(page, '氨气为什么是三角锥形');
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor', { hasText: '四个顶点里有一个被孤电子对占着' })).toHaveCount(1);
  await expect(fig.locator('[data-shape="NH3"]')).toHaveText('三角锥形', { timeout: 40_000 });
  await expect(fig.locator('[data-lobe^="NH3"]')).toHaveCount(1);
  await expect(fig.locator('[data-ent="cage(NH3)"]')).toHaveCount(1);
  await page.waitForTimeout(600);
  await shot(page, 'p06-3-answering-ammonia');

  // 3. after the answer: ammonia is gone again, the interrupted sentence starts over
  await page.waitForFunction(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player.position();
    return p.state === 'playing' && p.utt === 'b2.u4';
  }, null, { timeout: 40_000, polling: 50 });
  const back = await pos(page);
  expect(back.time).toBeGreaterThanOrEqual(start);
  expect(back.time).toBeLessThan(start + 1500);
  await expect(fig.locator('[data-mol]')).toHaveCount(1);
  await page.getByTestId('play').click();
  await expect(page.getByTestId('status')).toHaveText('已暂停');

  // 4. three molecules on the tetrahedral arrangement, before they are turned
  await seek((await startOf(page, 'b3.u6')) - 50);
  await expect(fig.locator('[data-mol]')).toHaveCount(3);
  await expect(fig.locator('[data-lobe]')).toHaveCount(3);
  await expect(fig.locator('[data-shape]')).toHaveText(['正四面体形', '三角锥形', 'V 形']);
  await shot(page, 'p06-4-shapes-and-lone-pairs');

  // 5. turned, with the three bond angles
  await seek((await startOf(page, 'b5.u1')) - 50);
  await expect(fig.locator('[data-meas]')).toHaveCount(3);
  await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
  await shot(page, 'p06-5-bond-angles');

  // 6. the end: carbon dioxide with its double bonds and 180°
  await seek(1e9);
  await expect(page.locator('.stanza.on')).toContainText('二氧化碳');
  await expect(fig.locator('[data-mol]')).toHaveCount(4);
  await expect(fig.locator('[data-bond^="CO2"][data-order="2"]')).toHaveCount(2);
  await expect(fig.locator('[data-meas]')).toHaveCount(4);
  await expect(page.locator('.lt-board text[font-family="monospace"]')).toHaveCount(0);
  await shot(page, 'p06-6-done');
  expect(errors).toEqual([]);
});

for (const [photo, title, fig, name] of [
  ['d3.png', '函数的单调性与最值', '.lt-fig-plot2d', 'upload-6-function-photo-ready'],
  ['d4.png', '氧化还原方程式配平', '.lt-fig-chem', 'upload-7-redox-photo-ready'],
  ['d5.png', '遗传系谱与患病概率', '.lt-fig-pedigree', 'upload-8-pedigree-photo-ready'],
  ['d6.png', '分子的空间结构与键角', '.lt-fig-mol3d', 'upload-9-molecule-photo-ready'],
] as const) {
  test(`upload ${photo} on the home page: the lesson is prepared from the photo`, async ({ page }) => {
    await sendAndOpen(page, { file: `${ROOT}fixtures/golden/${photo}` });
    await page.waitForURL(/lesson=l[0-9a-f]+&material=m[0-9a-f]+/);
    await ready(page);
    await expect(page.locator('.title')).toHaveText(title);
    expect(await page.locator('.lt-material img').getAttribute('src')).toMatch(/^\/api\/materials\/m[0-9a-f]+\/pages\/0\.png$/);
    await page.getByTestId('play').click();
    await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t, (await startOf(page, 'b1.u2')) + 500);
    await expect.poll(() => marks(page).count()).toBeGreaterThanOrEqual(1); // quotes resolved on the uploaded photo
    await page.getByTestId('play').click();
    // v0.8 pages: the last page that shows the figure (the original or the copy pinned at its top)
    const both = `:is(${fig}, ${fig.replace('lt-fig-', 'lt-pin-')})`;
    const shown = await page.evaluate(async (sel) => {
      const p = (window as unknown as { __lt: Hook }).__lt.player;
      const vis = () => [...document.querySelectorAll<HTMLElement>(sel)].some((el) => el.getClientRects().length > 0);
      p.seek(1e9);
      await new Promise((r) => requestAnimationFrame(r));
      for (const e of [...p.track.entries].reverse()) {
        if (vis()) return true;
        p.seek(e.end - 1);
        await new Promise((r) => requestAnimationFrame(r));
      }
      return vis();
    }, both);
    expect(shown).toBe(true);
    await expect(page.locator(`${both}:visible`).first()).toBeVisible();
    await shot(page, name);
    expect(errors).toEqual([]);
  });
}

test('upload d1.png on the home page: ingest, ReplayModel, compile, TTS, then a playable lesson', async ({ page }) => {
  // LT_DEMO_COLD=1 empties the TTS cache first, so the preparation takes its real time (edge-tts)
  if (process.env.LT_DEMO_COLD === '1') rmSync(`${ROOT}data/cache/tts`, { recursive: true, force: true });
  await page.goto('/');
  await page.locator('input[type=file]').setInputFiles(`${ROOT}fixtures/golden/d1.png`);
  await shot(page, 'upload-1-home');
  const t0 = Date.now();
  await page.getByRole('button', { name: '开始备课' }).click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/);
  remember(new URL(page.url()).searchParams.get('s')!);
  const card = page.getByTestId('lesson-card');
  await expect(card).toHaveAttribute('data-lesson', /^l[0-9a-f]{10}$/);
  const sid = new URL(page.url()).searchParams.get('s')!;
  const detail = (await (await page.request.get(`/api/sessions/${sid}`)).json()) as { messages: { kind: string; material_id?: string | null }[] };
  await page.goto(lessonUrl({ session: sid, lesson: (await card.getAttribute('data-lesson'))!, material: detail.messages[0]!.material_id ?? null }));
  await page.waitForURL(/lesson=l[0-9a-f]+&material=m[0-9a-f]+/);
  // the progress list is only on screen while the TTS runs (a warm cache makes it too short to catch)
  const done = ready(page);
  await Promise.race([done, page.locator('.steps li.on', { hasText: '配音' }).waitFor({ timeout: 5000 }).then(() => shot(page, 'upload-2-preparing'), () => {})]);
  await done;
  console.log(`[demo] upload → ready in ${((Date.now() - t0) / 1000).toFixed(1)} s`);
  await expect(page.locator('.title')).toHaveText('四棱锥二面角');
  expect(await page.locator('.lt-material img').getAttribute('src')).toMatch(/^\/api\/materials\/m[0-9a-f]+\/pages\/0\.png$/);
  await expect.poll(() => page.locator('.lt-material img').evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600);
  await page.getByTestId('play').click();
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.time > 6500);
  await expect.poll(() => marks(page).count()).toBeGreaterThanOrEqual(3); // quotes resolved on the uploaded photo
  await page.getByTestId('play').click();
  await shot(page, 'upload-3-ready-playing');
  expect(errors).toEqual([]);
});

test('typing the p01 problem text finds the same lesson', async ({ page }) => {
  await sendAndOpen(page, { text: P01_TEXT });
  await page.waitForURL(/lesson=l[0-9a-f]+/);
  await ready(page);
  await expect(page.locator('.title')).toHaveText('四棱锥二面角');
  expect(errors).toEqual([]);
});

test('a problem one letter away from a sample is refused, not given the sample\'s lecture', async ({ page }) => {
  test.skip(await bound(page, 'lesson_writer'), 'a lesson_writer model is configured: this problem would really be prepared');
  const { lesson: id } = await sendProblem(page, { text: P05_NEAR_TEXT });
  // the chat card says why; the sidebar marks the session 没讲成
  await expect(page.getByTestId('lesson-card')).toContainText('这道题暂时讲不了', { timeout: 30_000 });
  await expect(page.getByTestId('failure')).toContainText('和样例 p05 很像，但不是同一道题');
  await expect(page.getByTestId('failure')).toContainText('还没有接入大模型');
  await expect(page.locator('.sb-item.on .sb-mark')).toHaveText('没讲成');
  const state = (await (await page.request.get(`/api/lessons/${id}`)).json()) as { status: string; reason: string; message: string };
  expect([state.status, state.reason]).toEqual(['failed', 'model_not_configured']);
  expect(state.message).toContain('aa');
  // what was typed is what is shown: not the photo of p05
  await expect(page.getByText('六分之一')).toHaveCount(0);
  await shot(page, 'upload-10-near-duplicate-refused');
  expect(errors).toEqual([]);
});

test('an unknown problem (photo or text) is stored and reported as model_not_configured', async ({ page }) => {
  test.skip(await bound(page, 'lesson_writer'), 'a lesson_writer model is configured: this problem would really be prepared');
  expect(existsSync(fileURLToPath(new URL('./assets/unknown-p07.png', import.meta.url)))).toBe(true);
  const { lesson: id } = await sendProblem(page, { file: fileURLToPath(new URL('./assets/unknown-p07.png', import.meta.url)) });
  await expect(page.getByTestId('lesson-card')).toContainText('这道题暂时讲不了', { timeout: 30_000 });
  await expect(page.getByTestId('failure')).toContainText('还没有接入大模型');
  const img = page.getByAltText('上传的题目');
  await expect(img).toBeVisible();
  await expect.poll(() => img.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1600);
  const state = (await (await page.request.get(`/api/lessons/${id}`)).json()) as { status: string; reason: string };
  expect([state.status, state.reason]).toEqual(['failed', 'model_not_configured']);
  await shot(page, 'upload-4-unknown-photo-model-not-configured');

  await sendProblem(page, { text: P07_TEXT });
  await expect(page.getByTestId('lesson-card')).toContainText('这道题暂时讲不了', { timeout: 30_000 });
  await shot(page, 'upload-5-unknown-text-model-not-configured');
  // the only console errors allowed are none: a failed lesson is a normal state, not a crash
  expect(errors).toEqual([]);
});
