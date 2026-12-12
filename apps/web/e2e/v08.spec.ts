// v0.8 acceptance in real Chrome (docs/V05-ARCH.md §9.4, docs/handoff/V08.md):
//
//   1. a streamed live answer (real tutor, protocol mock as the answerer model and as the OpenAI-compatible `pcm`
//      voice): the page greets with `caps.tts = "stream"`, gets `live.utt{stream}` + binary frames + `live.sealed`,
//      and the ring worklet sounds the first sample ≤ 300 ms after the sentence was compiled. The page cannot see
//      the compile, so two upper bounds are measured on the page clock: from the `ruling` (before the model was even
//      asked) and from `live.utt` (sent with the first audio chunk, ≈ the compile + the first chunk) to the first
//      sample the ring plays (its report: context time of the stream's first sample, mapped to performance.now);
//   2. p10 (plane2d) and p11 (units) play with the handwritten reveal: silent goldens on the fake clock, and the
//      prepared lessons through the tutor (`/?lesson=p10`), no console errors;
//   3. a parameter slider switches the drawing with no network request at all (fetch / XHR / WebSocket / beacon
//      counted by Playwright and on the page) — the golden test sample s08;
//   4. generated pictures: the settings switch reads OFF on a fresh tutor; a picture that ran out of time is the
//      failed placeholder card with the 「示意插图」 badge, the same size as the pending card (s08);
//   5. the dark theme: menu → 深色 marks the page, the board text keeps WCAG contrast; screenshots of p10 / p11 /
//      s08 / p01 in dark go to the test output (LT_V08_SHOTS=<dir> also copies them there).
//
// Real-stack parts need `pnpm dev` (5273 / 7860 / 7862), the mock (`scripts/py python -m tutor.testing.provider_mock
// --port 7871 --scenario cube,series`) and the prepared lessons p01, p10, p11; they skip with a reason otherwise. The
// tests add two connections to the mock (key lt-mock-key, never a real key), bind `answerer` and `tts`, and remove
// both again; the mock's reply and speech pacing are reset afterwards.
import { copyFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { FakeClock, Player } from '@lt/board-runtime';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';
const SHOTS = process.env.LT_V08_SHOTS ?? '';

type Hook = { player: Player; clock: FakeClock | null; ready: boolean };
type Win = Window & { __lt: Hook };

async function open(page: Page, url: string): Promise<string[]> {
  const errors: string[] = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(url);
  await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true, null, { timeout: 30_000 });
  await page.evaluate(() => document.fonts.ready);
  return errors;
}

/** Main-track ms at which op `id` is at progress `p`. */
const opAt = (page: Page, id: string, p: number) =>
  page.evaluate(
    ([opId, share]) => {
      const pl = (window as unknown as Win).__lt.player;
      for (const e of pl.track.entries) for (const op of e.utt.ops) if (op.id === opId) return e.start + op.t + op.dur * share;
      throw new Error(`no op ${opId}`);
    },
    [id, p] as const,
  );

async function showAt(page: Page, ms: number): Promise<void> {
  await page.evaluate((t) => (window as unknown as Win).__lt.player.seek(t), ms);
  await page.evaluate(() => new Promise<void>((r) => requestAnimationFrame(() => r())));
}

async function shot(page: Page, name: string, testInfo: { outputPath: (n: string) => string }): Promise<void> {
  const file = testInfo.outputPath(name);
  await page.screenshot({ path: file });
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    copyFileSync(file, join(SHOTS, name));
  }
}

const tutorUp = (request: APIRequestContext) => request.get('/api/settings/providers').then((r) => r.status() === 200, () => false);
const lessonReady = (request: APIRequestContext, id: string) =>
  request.get(`/api/lessons/${id}`).then(async (r) => (r.ok() ? ((await r.json()) as { status: string }).status === 'ready' : false), () => false);
const mockUp = (request: APIRequestContext) => request.get(`${MOCK}/_mock/info`).then((r) => r.ok(), () => false);

// ------------------------------------------------------------------------------------------------ 0. the ring in Chrome

// The ring worklet's per-sample tests (src/ring.worklet.test.ts) run its core in Node; this one loads the real module
// (bundled by Vite the way the page does) into Chrome's OfflineAudioContext and checks the rendered samples: silent
// until 60 ms are buffered, a 15 ms start ramp, a 50 ms gap filled with silence at its position, the overlapping head of
// a chunk dropped, silence after the drained end; then a second stream starts on 60 ms again.
test('ring.worklet in a real OfflineAudioContext: pre-buffer, ramp, gap, overlap, drain, per stream', async ({ page }) => {
  await page.goto('/');
  const root = new URL('../../../', import.meta.url).pathname;
  const r = await page.evaluate(async (url) => {
    const { default: ring } = (await import(/* @vite-ignore */ url)) as { default: string };
    const rate = 48000;
    const ctx = new OfflineAudioContext(1, rate, rate);
    await ctx.audioWorklet.addModule(ring);
    const node = new AudioWorkletNode(ctx, 'lt-ring', { numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [1] });
    node.connect(ctx.destination);
    const tick = () => new Promise((res) => setTimeout(res, 40));
    const feed = (stream: number, pos: number, n: number, v: number) => {
      const pcm = new Float32Array(n).fill(v);
      node.port.postMessage({ t: 'feed', stream, pos, pcm }, [pcm.buffer]);
    };
    const ms = (t: number) => Math.round((t * rate) / 1000);
    node.port.postMessage({ t: 'arm', stream: 1, gen: 1 });
    feed(1, 0, ms(30), 0.5); // half the pre-buffer
    await tick();
    // at 100 ms: the rest of the pre-buffer, then (after a 50 ms gap) 100 ms more whose first 20 ms overlap
    void ctx.suspend(0.1).then(async () => {
      feed(1, ms(30), ms(30), 0.5);
      feed(1, ms(110), ms(100), 0.25);
      feed(1, ms(110), ms(20), 0.9); // already there: dropped as an overlap
      node.port.postMessage({ t: 'seal', stream: 1 });
      await tick();
      void ctx.resume();
    });
    // at 500 ms: a second stream, fed 40 ms only (under the pre-buffer) and then 40 ms more at 600 ms
    void ctx.suspend(0.5).then(async () => {
      node.port.postMessage({ t: 'arm', stream: 2, gen: 2 });
      feed(2, 0, ms(40), 0.5);
      await tick();
      void ctx.resume();
    });
    void ctx.suspend(0.6).then(async () => {
      feed(2, ms(40), ms(40), 0.5);
      node.port.postMessage({ t: 'seal', stream: 2 });
      await tick();
      void ctx.resume();
    });
    const out = (await ctx.startRendering()).getChannelData(0);
    const firstNonZero = (from: number) => {
      for (let i = from; i < out.length; i++) if (Math.abs(out[i]!) > 1e-6) return i;
      return -1;
    };
    const s1 = firstNonZero(0);
    const at = (t: number) => out[s1 + ms(t)]!;
    const s2 = firstNonZero(ms(500));
    return {
      s1ms: (s1 / rate) * 1000,
      silentBefore: out.slice(0, s1).every((v) => v === 0),
      ramp: [at(0), at(7.5), at(15), at(20)].map((v) => Math.round(v * 1000) / 1000),
      steady: at(40),
      gap: [at(65), at(100)].map((v) => Math.round(v * 1e4) / 1e4), // 60–110 ms of the stream is the filled gap
      afterGap: at(115),
      overlapDropped: Math.abs(at(120) - 0.25) < 1e-6,
      drained: out.slice(s1 + ms(215), ms(495)).every((v) => v === 0),
      s2ms: (s2 / rate) * 1000,
    };
  }, `/@fs${root}packages/board-runtime/src/ring.worklet.ts?worker&url`);
  console.log(`[v08] ring in OfflineAudioContext: ${JSON.stringify(r)}`);
  // stream 1 starts sounding at the first quantum after its 60 ms were there (fed at 100 ms), not before
  expect(r.silentBefore).toBe(true);
  expect(r.s1ms).toBeGreaterThanOrEqual(100);
  expect(r.s1ms).toBeLessThan(100 + (2 * 128 * 1000) / 48000);
  // the 15 ms start ramp, per sample: 0 → 0.25 (half way) → 0.5
  expect(r.ramp[0]).toBeLessThan(0.01);
  expect(r.ramp[1]).toBeGreaterThan(0.2);
  expect(r.ramp[1]).toBeLessThan(0.3);
  expect(r.ramp[2]).toBeGreaterThan(0.49);
  expect(r.steady).toBeCloseTo(0.5, 5);
  expect(r.gap).toEqual([0, 0]); // the 50 ms gap is silence, so what follows keeps its position
  expect(r.afterGap).toBeCloseTo(0.25, 5);
  expect(r.overlapDropped).toBe(true);
  expect(r.drained).toBe(true);
  // the second stream waits for its own 60 ms again (it has only 40 ms until 600 ms): the pre-buffer is per stream
  expect(r.s2ms).toBeGreaterThanOrEqual(600);
  expect(r.s2ms).toBeLessThan(600 + (2 * 128 * 1000) / 48000);
});

// ------------------------------------------------------------------------------------------------ 2. p10 / p11

test.describe('v0.8 demos: p10 plane2d and p11 units, handwritten reveal', () => {
  test('p10: the plane figure is drawn stroke by stroke (sweep, pen) and complete at 100 %', async ({ page }, testInfo) => {
    const errors = await open(page, '/?lesson=golden-p10&clock=fake');
    const fig = page.locator('[data-testid="board"] .lt-fig-plane2d');
    // the triangle (first fig.show) at 40 %: partly drawn, the pen on the board
    await showAt(page, await opAt(page, 'b2.u1.1', 0.4));
    await expect(fig).toBeVisible();
    const partial = await fig.locator(':scope > svg').innerHTML();
    const pen = await page.evaluate(() => {
      const el = document.querySelector<HTMLElement>('[data-testid="board"] .lt-pen');
      return !!el && el.style.display !== 'none';
    });
    expect(pen).toBe(true);
    // the end of the lesson: every item there, the right-angle / equal / parallel marks too
    const end = await page.evaluate(() => (window as unknown as Win).__lt.player.duration);
    await showAt(page, end - 1);
    const full = await fig.locator(':scope > svg').innerHTML();
    expect(full.length).toBeGreaterThan(partial.length);
    expect(await fig.locator('path').count()).toBeGreaterThan(10);
    // the points A B C D M N and the equal-length / parallel marks are on the figure
    for (const name of ['A', 'B', 'C', 'D', 'M', 'N']) expect(full).toContain(`data-ent="${name}"`);
    expect(full).toContain('data-mark="equal"');
    expect(full).toContain('data-mark="parallel"');
    await shot(page, 'v08-p10-light.png', testInfo);
    expect(errors).toEqual([]);
  });

  test('p11: the derivation with units is written out (sweep at 50 %, no mask at 100 %)', async ({ page }) => {
    const errors = await open(page, '/?lesson=golden-p11&clock=fake');
    const id = 'b2.u2.1';
    await showAt(page, await opAt(page, id, 0.5));
    const block = page.locator(`[data-testid="board"] [data-id="${id}"]`);
    await expect(block).toBeVisible();
    expect(await block.locator('[mask]').count()).toBeGreaterThan(0);
    await showAt(page, await opAt(page, id, 1));
    expect(await block.locator('[mask]').count()).toBe(0);
    expect(errors).toEqual([]);
  });

  for (const id of ['p10', 'p11']) {
    test(`${id} plays through the tutor (prepared lesson, session voice)`, async ({ page, request }) => {
      test.skip(!(await tutorUp(request)) || !(await lessonReady(request, id)), `needs the tutor and the prepared lesson ${id} (scripts/py tutor-prep ${id} --tts silent)`);
      const errors = await open(page, `/?lesson=${id}&clock=fake`);
      const n = await page.evaluate(() => (window as unknown as Win).__lt.player.track.entries.length);
      expect(n).toBeGreaterThan(10);
      const end = await page.evaluate(() => (window as unknown as Win).__lt.player.duration);
      for (const share of [0.25, 0.5, 0.75, 1]) await showAt(page, end * share - 1);
      // at the end the board has turned pages: the figure is pinned again on the page shown (`.lt-pin-plane2d`)
      if (id === 'p10') await expect(page.locator('[data-testid="board"] :is(.lt-fig-plane2d, .lt-pin-plane2d):visible').first()).toBeVisible();
      else await expect(page.locator('[data-testid="board"] .lt-block:visible').first()).toBeVisible();
      expect(errors).toEqual([]);
    });
  }
});

// ------------------------------------------------------------------------------------------------ 3. sliders

test('a parameter slider switches the curve locally: no request of any kind', async ({ page }) => {
  const errors = await open(page, '/?lesson=golden-s08&clock=fake');
  await showAt(page, await opAt(page, 'b1.u1.2', 1));
  const curve = () => page.locator('[data-testid="board"] .lt-fig-plot2d > svg').innerHTML();
  const before = await curve();
  const bar = page.getByTestId('slider-bars');
  await expect(bar).toBeVisible();
  const range = bar.locator('input[type="range"]');
  await expect(range).toHaveValue('6'); // a = 1, the default (values −2 … 2 step ½)

  // from here on, nothing may leave the page
  const seen: string[] = [];
  page.on('request', (r) => seen.push(`${r.method()} ${r.url()}`));
  page.on('websocket', (ws) => seen.push(`ws ${ws.url()}`));
  await page.evaluate(() => {
    const w = window as unknown as { __net: string[] };
    w.__net = [];
    const of = window.fetch;
    window.fetch = (...a: Parameters<typeof fetch>) => (w.__net.push(`fetch ${String(a[0])}`), of(...a));
    const xo = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function (this: XMLHttpRequest, ...a: unknown[]) {
      w.__net.push(`xhr ${String(a[1])}`);
      return (xo as (...x: unknown[]) => void).apply(this, a);
    } as typeof XMLHttpRequest.prototype.open;
    const ws = WebSocket.prototype.send;
    WebSocket.prototype.send = function (this: WebSocket, d: Parameters<WebSocket['send']>[0]) {
      w.__net.push('ws.send');
      return ws.call(this, d);
    };
    const beacon = navigator.sendBeacon?.bind(navigator);
    if (beacon) navigator.sendBeacon = (u: string | URL, d?: BodyInit | null) => (w.__net.push(`beacon ${String(u)}`), beacon(u, d));
  });

  await range.focus();
  await page.keyboard.press('ArrowLeft'); // a = 1/2
  await expect(range).toHaveValue('5');
  const half = await curve();
  expect(half).not.toBe(before);
  await range.fill('0'); // a = −2: opens downwards
  const down = await curve();
  expect(down).not.toBe(half);
  await range.fill('6');
  expect(await curve()).toBe(before); // back to the default: the same drawing as the lesson's
  await page.waitForTimeout(300);
  const net = await page.evaluate(() => (window as unknown as { __net: string[] }).__net);
  expect(seen).toEqual([]);
  expect(net).toEqual([]);
  expect(errors).toEqual([]);
});

// ------------------------------------------------------------------------------------------------ 4. pictures

test.describe('generated pictures (optional, off by default)', () => {
  test('a picture that ran out of time is the failed placeholder card, as tall as the pending one', async ({ page }) => {
    const errors = await open(page, '/?lesson=golden-s08&clock=fake');
    await showAt(page, await opAt(page, 'b1.u3.1', 1));
    const card = page.locator('[data-testid="board"] .lt-pic-gen');
    await expect(card).toBeVisible();
    const html = await card.locator(':scope > svg').innerHTML();
    expect(html).toContain('示意插图');
    expect(html).toContain('插图没有生成出来');
    expect(html).not.toContain('<image');
    const h = await card.evaluate((el) => el.getBoundingClientRect().height);
    // the same op pending: the card keeps its height (nothing moves when the picture arrives or fails)
    const pendingH = await page.evaluate(async () => {
      const pl = (window as unknown as Win).__lt.player;
      const lesson = structuredClone(pl.lesson!);
      for (const st of lesson.stanzas) for (const u of st.utts) for (const op of u.ops) if (op.k === 'pic' && op.gen) op.gen.state = 'pending';
      await pl.load(lesson, '/fixtures/golden/');
      return null;
    });
    expect(pendingH).toBeNull();
    await showAt(page, await opAt(page, 'b1.u3.1', 1));
    await expect(card).toBeVisible();
    expect(await card.locator(':scope > svg').innerHTML()).toContain('插图生成中');
    expect(Math.abs((await card.evaluate((el) => el.getBoundingClientRect().height)) - h)).toBeLessThan(1);
    expect(errors).toEqual([]);
  });

  test('the settings switch reads OFF on a fresh tutor and says what it costs', async ({ page, request }) => {
    test.skip(!(await tutorUp(request)), 'needs the tutor (pnpm dev)');
    const api = (await (await request.get('/api/settings/pictures')).json()) as { on: boolean; timeout_s: number; max_per_lesson: number };
    expect(api).toMatchObject({ on: false, timeout_s: 15, max_per_lesson: 4 });
    await page.goto('/settings');
    const box = page.getByTestId('st-pics');
    await expect(box).toBeVisible();
    await expect(box.getByRole('switch')).not.toBeChecked();
    await expect(box).toContainText('15');
  });
});

// ------------------------------------------------------------------------------------------------ 5. dark theme

test.describe('dark theme', () => {
  test('menu → 深色: the page and the board turn dark, board text keeps its contrast; screenshots', async ({ page }, testInfo) => {
    const errors = await open(page, '/?lesson=golden-p10&clock=fake');
    await page.getByTestId('menu-open').click();
    await page.locator('[data-theme-mode="dark"]').click();
    await expect(page.locator('html')).toHaveAttribute('data-lt-theme', 'dark');
    expect(await page.evaluate(() => localStorage.getItem('lt.pref.theme'))).toBe('dark');
    await page.keyboard.press('Escape');
    const end = await page.evaluate(() => (window as unknown as Win).__lt.player.duration);
    await showAt(page, end - 1);
    const look = await page.evaluate(() => {
      const rgb = (s: string) => (s.match(/\d+(\.\d+)?/g) ?? []).slice(0, 3).map(Number);
      const lum = ([r, g, b]: number[]) => {
        const f = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
        return 0.2126 * f(r!) + 0.7152 * f(g!) + 0.0722 * f(b!);
      };
      const ratio = (a: number[], b: number[]) => {
        const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
        return (x! + 0.05) / (y! + 0.05);
      };
      const board = document.querySelector<HTMLElement>('[data-testid="board"]')!;
      const bg = rgb(getComputedStyle(board).backgroundColor);
      const ink = rgb(getComputedStyle(board).getPropertyValue('--lt-ink').trim() ? getComputedStyle(board).color : getComputedStyle(board).color);
      const body = rgb(getComputedStyle(document.body).backgroundColor);
      return { bg, ink, body, ratio: ratio(bg, ink), bodyLum: lum(body), bgLum: lum(bg) };
    });
    expect(look.bgLum).toBeLessThan(0.05); // the board paper is dark
    expect(look.bodyLum).toBeLessThan(0.05);
    expect(look.ratio).toBeGreaterThanOrEqual(4.5);
    await shot(page, 'v08-p10-dark.png', testInfo);
    // back to light through the same menu
    await page.getByTestId('menu-open').click();
    await page.locator('[data-theme-mode="light"]').click();
    await expect(page.locator('html')).toHaveAttribute('data-lt-theme', 'light');
    expect(errors).toEqual([]);
  });

  for (const [id, at] of [['golden-p11', 1], ['golden-s08', 1], ['golden-p01', 0.55], ['golden-p08', 1]] as const) {
    test(`${id} in dark (screenshot)`, async ({ page }, testInfo) => {
      await page.addInitScript(() => localStorage.setItem('lt.pref.theme', 'dark'));
      const errors = await open(page, `/?lesson=${id}&clock=fake`);
      await expect(page.locator('html')).toHaveAttribute('data-lt-theme', 'dark');
      const end = await page.evaluate(() => (window as unknown as Win).__lt.player.duration);
      await showAt(page, end * at - 1);
      await shot(page, `v08-${id.replace('golden-', '')}-dark.png`, testInfo);
      expect(errors).toEqual([]);
    });
  }
});

// ------------------------------------------------------------------------------------------------ 1. streamed answer

// live@v2: a short first sentence (≤ 20 characters), then the answer; no numbers and no relation claim, so nothing
// needs a slot
const LIVE_REPLY = '> 好问题，这一步是这样来的。\n> 先在图上找到这条棱，再看两条射线分别落在哪个面上。\n';
const QUESTION = '这个方法和画三视图有关系吗';

test.describe('streamed live answer through the tutor (acceptance: compiled sentence → first audible ≤ 300 ms)', () => {
  const made: string[] = [];

  test.beforeEach(async ({ request }) => {
    const ok = (await tutorUp(request)) && (await mockUp(request)) && (await lessonReady(request, 'p01'));
    test.skip(!ok, `needs the tutor, the protocol mock at ${MOCK} and the prepared lesson p01`);
    const add = async (kind: 'anthropic' | 'openai', base: string): Promise<string> => {
      const r = await request.post('/api/settings/connections', {
        data: { api_key: KEY, name: `v08 ${kind} ${Date.now().toString(36)}`, kind, base_url: `${MOCK_FOR_TUTOR}${base}`, preset: 'custom' },
      });
      expect(r.ok()).toBe(true);
      const { id } = (await r.json()) as { id: string };
      made.push(id);
      expect((await request.post(`/api/settings/connections/${id}/detect`)).ok()).toBe(true);
      return id;
    };
    const llm = await add('anthropic', '/anthropic');
    const voice = await add('openai', '/openai/v1');
    const roles = await request.put('/api/settings/roles', {
      data: {
        assign: [
          { role: 'answerer', binding: { connection: llm, model: 'claude-opus-5-5' } },
          { role: 'tts', binding: { connection: voice, model: 'gpt-4o-mini-tts', voice: 'alloy' } },
        ],
      },
    });
    expect(roles.ok(), await roles.text()).toBe(true);
    expect((await request.post(`${MOCK}/_mock/reply`, { data: { text: LIVE_REPLY } })).ok()).toBe(true);
    // 40 ms chunks in real time, a 220 Hz tone so the ring has audible samples
    expect((await request.post(`${MOCK}/_mock/speech`, { data: { chunk_bytes: 1920, chunk_delay_s: 0.04, tone: true } })).ok()).toBe(true);
  });

  test.afterEach(async ({ request }) => {
    await request.post(`${MOCK}/_mock/reply`, { data: {} }).catch(() => null);
    await request.post(`${MOCK}/_mock/speech`, { data: {} }).catch(() => null);
    await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: null }, { role: 'tts', binding: null }] } }).catch(() => null);
    while (made.length) await request.delete(`/api/settings/connections/${made.pop()}`).catch(() => null);
  });

  test('greet caps.tts=stream → live.utt{stream} + frames + live.sealed; first audible sample within 300 ms', async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    // the page clock for every session message, and the ring's reports (first sounding sample) on the same clock
    await page.addInitScript(() => {
      const w = window as unknown as { __wire: { t: string; at: number; m?: Record<string, unknown>; bytes?: number }[] };
      w.__wire = [];
      const Real = window.WebSocket;
      class Logged extends Real {
        constructor(url: string | URL, p?: string | string[]) {
          super(url, p);
          if (!String(url).endsWith('/ws/session')) return;
          this.addEventListener('message', (e: MessageEvent) => {
            const at = performance.now();
            if (typeof e.data === 'string') {
              const m = JSON.parse(e.data) as Record<string, unknown>;
              w.__wire.push({ t: String(m.t), at, m });
            } else w.__wire.push({ t: 'binary', at, bytes: (e.data as ArrayBuffer).byteLength });
          });
          const send = this.send.bind(this);
          this.send = (d) => {
            if (typeof d === 'string') w.__wire.push({ t: `up:${(JSON.parse(d) as { t: string }).t}`, at: performance.now(), m: JSON.parse(d) as Record<string, unknown> });
            send(d);
          };
        }
      }
      window.WebSocket = Logged as typeof WebSocket;
    });
    const errors = await open(page, '/?lesson=p01&mic=0');
    // a real click: the AudioContext may start (autoplay policy), then pause to ask
    await page.getByTestId('play').click();
    await expect.poll(() => page.evaluate(() => (window as unknown as { __wire: { t: string }[] }).__wire.some((x) => x.t === 'ready')), { timeout: 15_000 }).toBe(true);
    const greet = await page.evaluate(() => (window as unknown as { __wire: { t: string; m?: { caps?: unknown } }[] }).__wire.find((x) => x.t === 'up:greet')?.m);
    expect(greet).toMatchObject({ caps: { tts: 'stream' } });
    const ready = await page.evaluate(() => (window as unknown as { __wire: { t: string; m?: unknown }[] }).__wire.find((x) => x.t === 'ready')?.m);
    expect(ready).toMatchObject({ stream: { tts: true } });
    await page.waitForTimeout(800);
    // watch the ring: the first report with frames consumed = the first sample sounding
    await page.evaluate(() => {
      const w = window as unknown as Win & { __ring: { first: number | null; reports: number } };
      w.__ring = { first: null, reports: 0 };
      const pl = w.__lt.player as unknown as { streamClip: { report(r: { consumed: number; startAt: number | null; level: number; ctxAt: number }): void } | null; ctx: AudioContext | null };
      const clip = pl.streamClip!;
      const ctx = pl.ctx!;
      const orig = clip.report.bind(clip);
      clip.report = (r) => {
        w.__ring.reports++;
        if (w.__ring.first === null && r.consumed > 0 && r.startAt != null) {
          // context seconds → performance.now ms, plus what the device adds after the context
          const lag = (ctx.baseLatency ?? 0) + (ctx.outputLatency ?? 0);
          w.__ring.first = performance.now() - (ctx.currentTime - r.startAt) * 1000 + lag * 1000;
        }
        orig(r);
      };
    });
    // the lesson's `_filler` sentence would play first and hold the streamed one back by its length; without it the
    // streamed sentence is the first of the answer and starts the moment its audio can (what is measured here)
    await page.evaluate(() => {
      const pl = (window as unknown as Win).__lt.player;
      pl.lesson!.qas = pl.lesson!.qas.filter((q) => q.id !== '_filler');
    });
    const t0 = await page.evaluate(() => performance.now());
    await page.getByTestId('ask-input').fill(QUESTION).catch(async () => {
      await page.keyboard.press('Space');
      await page.locator('input[type="text"]').first().fill(QUESTION);
    });
    await page.keyboard.press('Enter');
    await expect.poll(() => page.evaluate(() => (window as unknown as { __wire: { t: string }[] }).__wire.filter((x) => x.t === 'live.sealed').length), { timeout: 20_000 }).toBeGreaterThanOrEqual(1);
    await expect.poll(() => page.evaluate(() => (window as unknown as { __ring: { first: number | null } }).__ring.first), { timeout: 10_000 }).not.toBeNull();
    const m = await page.evaluate((since) => {
      const w = window as unknown as { __wire: { t: string; at: number; m?: Record<string, unknown>; bytes?: number }[]; __ring: { first: number; reports: number } };
      const after = w.__wire.filter((x) => x.at >= since);
      const ruling = after.find((x) => x.t === 'ruling' && x.m?.verdict === 'commit');
      const utt = after.find((x) => x.t === 'live.utt' && typeof x.m?.stream === 'number');
      const frame = after.find((x) => x.t === 'binary');
      const sealed = after.find((x) => x.t === 'live.sealed');
      return {
        stream: utt?.m?.stream ?? null,
        frames: after.filter((x) => x.t === 'binary').length,
        times: after.some((x) => x.t === 'live.times'),
        rulingToAudible: ruling ? w.__ring.first - ruling.at : null,
        uttToAudible: utt ? w.__ring.first - utt.at : null,
        uttToFrame: utt && frame ? frame.at - utt.at : null,
        sealedDur: sealed?.m?.dur ?? null,
        reports: w.__ring.reports,
        wholeAudio: after.filter((x) => x.t === 'live.utt' && (x.m?.utt as { audio?: string | null } | undefined)?.audio).length,
        seq: after.filter((x) => x.t !== 'binary').map((x) => `${x.t}${x.t === 'live.utt' ? `:${String((x.m?.utt as { id: string }).id)}:${x.m?.stream ?? 'whole'}` : ''}@${Math.round(x.at - since)}`),
      };
    }, t0);
    console.log(`[v08] streamed answer: ${JSON.stringify(m)}`);
    await testInfo.attach('stream-timing.json', { body: JSON.stringify(m, null, 2), contentType: 'application/json' });
    expect(m.stream).toBeGreaterThan(0);
    expect(m.frames).toBeGreaterThan(5);
    expect(m.wholeAudio).toBe(0);
    expect(m.sealedDur).toBeGreaterThan(500);
    expect(m.uttToAudible).not.toBeNull();
    expect(m.uttToAudible!).toBeLessThanOrEqual(300);
    // ruling → first audible also holds the (mock) model round trip and the compile, which the acceptance leaves out;
    // only reported: the first live answer after the tutor starts pays a cold compile (≈ 1.6 s measured), later ones ≈ 100 ms
    expect(m.rulingToAudible).not.toBeNull();
    expect(errors).toEqual([]);
  });
});
