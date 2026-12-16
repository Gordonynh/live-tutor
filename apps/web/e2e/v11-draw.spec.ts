// v1.1: drawing in live answers, end to end (docs/V11-ARCH.md §10.3), against a real tutor whose `answerer` role is the
// protocol mock with the scripted scenario `live_draw` (services/tutor/tutor/testing/scenarios_v11.py):
//
//   1. chat → the p01 sample → play b3 → type 「为什么PC垂直于平面BDE」 → the mock answers §3.7 (on F: seg EO and a
//      proof; a new figure Y: `flat F BDE O`): the acknowledgement comes first (wire and caption), `live.fig` F and Y come
//      before the sentence that cites them, the answer box gets the `lt-fig-plane2d` block, the lesson figure F gets
//      the new segment EO (more strokes in its SVG), the camera follows the answer's op on F; when the answer is over
//      the block is gone, F's SVG is what it was before the question and the lesson goes on from the start of the
//      interrupted sentence;
//   2. the chat thread keeps the answer with its board: GET /api/sessions/<id> has `board` (F with EO, Y), the thread
//      shows a figure card, opened it has Y (plane2d) and F;
//   3. 「截面BDE是什么形状」: the `%` block's `flat` is not coplanar → continue re-ask → the second answer goes on without
//      drawing: the acknowledgement is said once, no figure block, no `model_fallback` notice;
//   4. while poll k1 of `p01-drawpoll` (p01 + an open poll on BE after b3) waits, a question whose answer measures BE on
//      F: the answerer re-asks once, the mock leaks again, the answer falls back; the page never shows the value
//      (watched on every DOM mutation);
//   5. an old page (greet without `caps.draw`): the same question is asked with live@v3 (the mock's request log) and
//      the answer has no `live.fig`.
//
// Needs the tutor (settings and sessions API), the prepared lessons p01 and p01-drawpoll
// (`scripts/py python -m tutor.testing.scenarios_v11 prep`, with the tutor's LT_DATA_DIR) and the mock serving
// `live_draw` (`scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario cube,series,live_draw`);
// LT_E2E_MOCK_URL / LT_E2E_MOCK_FROM_TUTOR as in v08.spec.ts. Each missing piece skips with its reason. The test binds
// `answerer` to its own mock connection (key lt-mock-key) and removes both afterwards.
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { AnswerBoard } from '@lt/contracts';
import type { Player } from '@lt/board-runtime';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';
const P01_TEXT = '如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。';
const POLL_LESSON = 'p01-drawpoll';
// tutor.testing.scenarios_v11
const Q_DRAW = '为什么PC垂直于平面BDE';
const Q_FLAT = '截面BDE是什么形状';
const Q_POLL = '为什么要先算PB和PC';
const ACK = '好问题，我们把截面单独画出来看。';
const PLAIN_FIRST = '好问题，我们看一下。';
const NEUTRAL_FALLBACK = '这个问题我先记下，我们接着往下讲。';
const VALUE = ['\\sqrt{6}', '\\sqrt6', '√6', '√{6}', '根号六', '根号6'];

type Wire = { t: string; at: number; m?: Record<string, unknown> };
type Hook = { player: Player & { board: { camera(): { focus: string | null } } }; ready: boolean };
type Seen = { figBlock: boolean; leak: string | null; eo: boolean; paths: number };
type Win = Window & { __lt: Hook; __wire: Wire[]; __caps: string[]; __focus: string[]; __seen: Seen };

/** Logs every session message (both ways) and every caption; `old`: the greet goes out without `caps.draw` (a v1.0 page). */
async function instrument(page: Page, old = false): Promise<void> {
  await page.addInitScript((stripDraw) => {
    const w = window as unknown as Win;
    w.__wire = [];
    w.__caps = [];
    w.__focus = [];
    w.__seen = { figBlock: false, leak: null, eo: false, paths: 0 };
    const Real = window.WebSocket;
    class Logged extends Real {
      constructor(url: string | URL, p?: string | string[]) {
        super(url, p);
        if (!String(url).endsWith('/ws/session')) return;
        this.addEventListener('message', (e: MessageEvent) => {
          if (typeof e.data === 'string') w.__wire.push({ t: String((JSON.parse(e.data) as { t: string }).t), at: performance.now(), m: JSON.parse(e.data) as Record<string, unknown> });
        });
        const send = this.send.bind(this);
        this.send = (d) => {
          if (typeof d === 'string') {
            const m = JSON.parse(d) as { t: string; caps?: Record<string, unknown> };
            if (stripDraw && (m.t === 'greet' || m.t === 'caps.update') && m.caps) {
              delete m.caps.draw;
              d = JSON.stringify(m);
            }
            w.__wire.push({ t: `up:${m.t}`, at: performance.now(), m: m as unknown as Record<string, unknown> });
          }
          send(d);
        };
      }
    }
    window.WebSocket = Logged as typeof WebSocket;
    const watch = () => {
      const cap = document.querySelector('[data-testid="caption"]');
      if (!cap) return void setTimeout(watch, 100);
      new MutationObserver(() => {
        const s = (cap.textContent ?? '').trim();
        if (s && w.__caps[w.__caps.length - 1] !== s) w.__caps.push(s);
      }).observe(cap, { childList: true, characterData: true, subtree: true });
    };
    document.addEventListener('DOMContentLoaded', watch);
  }, old);
}

const wire = (page: Page) => page.evaluate(() => (window as unknown as Win).__wire);
const since = (all: Wire[], at: number) => all.filter((x) => x.at >= at);
const utts = (all: Wire[]) => all.filter((x) => x.t === 'live.utt').map((x) => x.m!.utt as { id: string; say: string; ops: { k: string }[] });

const tutorUp = (r: APIRequestContext) => r.get('/api/settings/providers').then((x) => x.status() === 200, () => false);
const lessonReady = (r: APIRequestContext, id: string) =>
  r.get(`/api/lessons/${id}`).then(async (x) => (x.ok() ? ((await x.json()) as { status: string }).status === 'ready' : false), () => false);
const mockServes = (r: APIRequestContext) =>
  r.get(`${MOCK}/_mock/info`).then(async (x) => (x.ok() ? ((await x.json()) as { scenarios?: string[] }).scenarios?.includes('live_draw') === true : false), () => false);
const prompts = (r: APIRequestContext) => r.get(`${MOCK}/_mock/prompts`).then((x) => x.json() as Promise<{ prompt: string | null; messages: number }[]>);

const made: string[] = [];
let sessionId = '';

test.describe.serial('drawing in live answers (V11-ARCH §10.3)', () => {
  test.beforeAll(async ({ request }) => {
    const ok = (await tutorUp(request)) && (await mockServes(request)) && (await lessonReady(request, 'p01'));
    if (!ok) return;
    await request.post(`${MOCK}/_mock/reply`, { data: {} }); // the scenario's answers, not a scripted text left behind
    const r = await request.post('/api/settings/connections', {
      data: { api_key: KEY, name: `v11 draw ${Date.now().toString(36)}`, kind: 'anthropic', base_url: `${MOCK_FOR_TUTOR}/anthropic`, preset: 'custom_anthropic' },
    });
    expect(r.ok(), await r.text()).toBe(true);
    const { id } = (await r.json()) as { id: string };
    made.push(id);
    expect((await request.post(`/api/settings/connections/${id}/detect`)).ok()).toBe(true);
    const roles = await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: { connection: id, model: 'claude-opus-5-5' } }] } });
    expect(roles.ok(), await roles.text()).toBe(true);
  });

  test.afterAll(async ({ request }) => {
    await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: null }] } }).catch(() => null);
    while (made.length) await request.delete(`/api/settings/connections/${made.pop()}`).catch(() => null);
    if (sessionId) await request.delete(`/api/sessions/${sessionId}`).catch(() => null);
  });

  test.beforeEach(async ({ request }) => {
    const ok = (await tutorUp(request)) && (await lessonReady(request, 'p01'));
    test.skip(!ok, 'needs the tutor with the settings and sessions API and the prepared lesson p01');
    test.skip(!(await mockServes(request)), `needs the protocol mock at ${MOCK} with --scenario …,live_draw`);
  });

  // ------------------------------------------------------------------------------------------------ 1 + 2

  test('1. p01: the §3.7 answer draws on F and a new Y in the answer box; cleared after the answer, the lesson resumes', async ({ page, request }) => {
    test.setTimeout(120_000);
    const errors: string[] = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await instrument(page);
    await page.goto('/?mic=0');
    await page.getByRole('textbox', { name: '题目' }).fill(P01_TEXT);
    await page.getByRole('button', { name: '开始备课' }).click();
    await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/, { timeout: 30_000 });
    sessionId = new URL(page.url()).searchParams.get('s')!;
    await expect(page.getByTestId('lesson-card')).toHaveAttribute('data-status', 'ready', { timeout: 60_000 });
    await page.getByTestId('start-lesson').click();
    await page.waitForFunction(() => (window as unknown as Win).__lt?.ready === true, null, { timeout: 60_000 });
    await expect.poll(async () => (await wire(page)).some((x) => x.t === 'ready'), { timeout: 20_000 }).toBe(true);
    const greet = (await wire(page)).find((x) => x.t === 'up:greet')?.m as { caps?: { draw?: boolean } } | undefined;
    expect(greet?.caps?.draw).toBe(true);

    // play from the start of b3.u2 (b3: the plane angle BED) and ask right away
    await page.evaluate(() => {
      const p = (window as unknown as Win).__lt.player;
      const e = p.track.entries.find((x) => x.utt.id === 'b3.u2')!;
      p.seek(e.start + 150);
      p.play();
    });
    await page.waitForFunction(() => (window as unknown as Win).__lt.player.state === 'playing');
    const before = (await prompts(request)).length;
    const t0 = await page.evaluate(() => performance.now());
    await page.getByTestId('ask-input').fill(Q_DRAW);
    await page.getByTestId('ask-input').press('Enter');
    await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'ruling' && x.m?.verdict === 'commit'), { timeout: 15_000 }).toBe(true);
    // the lesson as it stood when the question cut in: F's SVG, the main-track time; then watch the camera
    const snap = await page.evaluate(() => {
      const w = window as unknown as Win;
      const svg = document.querySelector('.lt-world .lt-fig.lt-fig-solid3d svg')?.innerHTML ?? '';
      const tick = () => {
        const f = w.__lt.player.board.camera().focus;
        if (f && w.__focus[w.__focus.length - 1] !== f) w.__focus.push(f);
        if (document.querySelector('.lt-live [data-id^="live-fig:"]')) w.__seen.figBlock = true;
        const merged = w.__lt.player.figOf('F') as { segs?: Record<string, unknown> } | undefined;
        if (merged?.segs && 'EO' in merged.segs) w.__seen.eo = true;
        const n = (document.querySelector('.lt-world .lt-fig.lt-fig-solid3d svg')?.innerHTML.match(/<path /g) ?? []).length;
        w.__seen.paths = Math.max(w.__seen.paths, n);
        requestAnimationFrame(tick);
      };
      tick();
      return { svg, mainT: w.__lt.player.time, paths: (svg.match(/<path /g) ?? []).length };
    });
    expect(snap.svg).not.toBe('');

    // the new figure shows up in the answer box; the lesson figure F gets EO
    await expect(page.locator('.lt-live [data-id="live-fig:Y"].lt-fig-plane2d')).toBeVisible({ timeout: 30_000 });
    await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'turn.end'), { timeout: 30_000 }).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as unknown as Win).__seen.eo), { timeout: 20_000 }).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as unknown as Win).__seen.paths), { timeout: 20_000 }).toBeGreaterThan(snap.paths);

    // order on the wire: the acknowledgement, then F and Y, then the sentence citing them
    const got = since(await wire(page), t0);
    const seq = got.filter((x) => x.t === 'live.utt' || x.t === 'live.fig').map((x) => (x.t === 'live.fig' ? `fig:${String(x.m!.name)}` : (x.m!.utt as { say: string }).say));
    const ack = seq.indexOf(ACK);
    expect(ack).toBeGreaterThanOrEqual(0);
    expect(seq.slice(ack + 1, ack + 3).sort()).toEqual(['fig:F', 'fig:Y']);
    expect(seq[ack + 3]).toContain('截面画在旁边');
    const figF = got.find((x) => x.t === 'live.fig' && x.m!.name === 'F')!.m as { add: { segs: Record<string, unknown> }; fig?: unknown };
    expect(Object.keys(figF.add.segs)).toEqual(['EO']);
    expect(figF.fig ?? null).toBeNull();
    // the acknowledgement was the first caption of the model's answer
    const caps = await page.evaluate(() => (window as unknown as Win).__caps);
    expect(caps.indexOf(ACK)).toBeGreaterThanOrEqual(0);
    expect(caps.indexOf(ACK)).toBeLessThan(caps.findIndex((c) => c.includes('截面画在旁边')));
    const asked = (await prompts(request)).slice(before);
    expect(asked.map((p) => p.prompt)).toEqual(['live@v4']);

    // when the answer is over (its track + 600 ms) the figures go; the lesson resumes at the start of b3.u2
    await expect(page.locator('[data-id^="live-fig:"]')).toHaveCount(0, { timeout: 30_000 });
    await expect.poll(() => page.evaluate(() => Object.keys(((window as unknown as Win).__lt.player.figOf('F') as { segs?: object }).segs ?? {}).includes('EO')), { timeout: 5_000 }).toBe(false);
    const after = await page.evaluate(() => {
      const w = window as unknown as Win;
      return { focus: w.__focus, pos: w.__lt.player.position() };
    });
    expect(after.focus.some((f) => f.startsWith('livefig:'))).toBe(true); // the camera went to F during its op
    expect(after.focus.some((f) => f.startsWith('live:'))).toBe(true);
    expect(after.pos.utt).toBe('b3.u2');
    const resumed = await page.evaluate((mainT) => {
      const p = (window as unknown as Win).__lt.player;
      const e = p.track.entries.find((x) => x.utt.id === 'b3.u2')!;
      return { start: e.start, now: p.time, mainT };
    }, snap.mainT);
    expect(resumed.now).toBeGreaterThanOrEqual(resumed.start);
    expect(resumed.mainT).toBeGreaterThanOrEqual(resumed.start);
    // F at the moment of the question, once more: byte for byte what it was before the answer
    const again = await page.evaluate(async (mainT) => {
      const p = (window as unknown as Win).__lt.player;
      p.pause();
      p.seek(mainT);
      await new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())));
      return document.querySelector('.lt-world .lt-fig.lt-fig-solid3d svg')?.innerHTML ?? '';
    }, snap.mainT);
    expect(again).toBe(snap.svg);

    // the answer is kept in the session with its board (qaCapture → POST messages)
    await expect
      .poll(async () => {
        const d = (await (await request.get(`/api/sessions/${sessionId}`)).json()) as { messages: { kind: string; board?: AnswerBoard }[] };
        return d.messages.filter((m) => m.kind === 'answer' && m.board).length;
      }, { timeout: 20_000 })
      .toBe(1);
    expect(errors).toEqual([]);
  });

  test('2. the chat thread: the kept answer has a figure card with Y (plane2d) and F with its new segment', async ({ page, request }) => {
    test.skip(!sessionId, 'needs test 1');
    const d = (await (await request.get(`/api/sessions/${sessionId}`)).json()) as { messages: { kind: string; board?: AnswerBoard }[] };
    const board = d.messages.find((m) => m.kind === 'answer' && m.board)!.board!;
    expect(Object.keys(board.figs).sort()).toEqual(['F', 'Y']);
    expect(board.figs.F!.base).toBe('F');
    expect(Object.keys((board.figs.F!.fig as { segs: object }).segs)).toContain('EO');
    expect(board.figs.F!.ops.some((o) => o.k === 'fig.show' && (o as { ents: string[] }).ents.includes('EO'))).toBe(true);
    expect(board.figs.Y!.base).toBeNull();
    expect(board.figs.Y!.fig.kind).toBe('plane2d');

    await page.goto(`/?s=${sessionId}&voice=local&mic=0`);
    const card = page.getByTestId('fig-card');
    await expect(card).toBeVisible({ timeout: 15_000 });
    await expect(card.locator('figure[data-fig="Y"].lt-fig-plane2d svg')).toBeVisible();
    await expect(card.locator('figure[data-fig="F"].lt-fig-solid3d svg')).toBeVisible();
    await page.getByTestId('fig-card-open').click();
    const zoom = page.getByTestId('fig-card-zoom');
    await expect(zoom).toBeVisible();
    await expect(zoom.locator('figure[data-fig="Y"].lt-fig-plane2d svg')).toBeVisible();
    await expect(zoom.locator('figure[data-fig="F"] svg')).toBeVisible();
    // Y is the section BDE with O: its points are drawn
    for (const name of ['B', 'D', 'E', 'O']) await expect(zoom.locator(`figure[data-fig="Y"] [data-ent="${name}"]`).first()).toBeAttached();
    await page.getByTestId('fig-card-close').click();
    await expect(zoom).toHaveCount(0);
  });

  // ------------------------------------------------------------------------------------------------ 3

  test('3. a flat that is not coplanar: continue re-ask, the acknowledgement said once, no figure, no fallback notice', async ({ page, request }) => {
    test.setTimeout(90_000);
    await instrument(page);
    const before = (await prompts(request)).length;
    const t0 = await openAndAsk(page, request, 'p01', 'b3.u1', Q_FLAT);
    await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'turn.end'), { timeout: 30_000 }).toBe(true);
    await answerOver(page);
    const got = since(await wire(page), t0);
    const said = utts(got).filter((u) => !u.id.startsWith('qa._filler')).map((u) => u.say);
    expect(said.filter((s) => s === ACK)).toHaveLength(1);
    expect(said).toHaveLength(2);
    expect(said[1]).toContain('PC 就垂直于截面里两条相交的直线');
    expect(got.some((x) => x.t === 'live.fig')).toBe(false);
    expect(got.some((x) => x.t === 'notice' && x.m?.code === 'model_fallback')).toBe(false);
    expect(await page.evaluate(() => (window as unknown as Win).__seen.figBlock)).toBe(false);
    expect((await page.evaluate(() => (window as unknown as Win).__caps)).filter((c) => c === ACK)).toHaveLength(1);
    // two requests: the answer, then the continue re-ask (request + what was written + the diagnostics)
    const asked = (await prompts(request)).slice(before);
    expect(asked.map((p) => [p.prompt, p.messages])).toEqual([['live@v4', 1], ['live@v4', 3]]);
  });

  // ------------------------------------------------------------------------------------------------ 4

  test('4. during a poll: an answer that measures the pending length falls back, the value never shows', async ({ page, request }) => {
    test.setTimeout(90_000);
    test.skip(!(await lessonReady(request, POLL_LESSON)), `needs the lesson ${POLL_LESSON} (scripts/py python -m tutor.testing.scenarios_v11 prep)`);
    await instrument(page);
    await page.addInitScript((spellings) => {
      const w = window as unknown as Win;
      const look = () => {
        if (w.__seen.leak || !document.body) return;
        const text = (document.body.textContent ?? '').replace(/\s+/g, '');
        const html = document.body.innerHTML;
        w.__seen.leak = spellings.find((s) => text.includes(s.replace(/\s+/g, '')) || html.includes(s)) ?? null;
      };
      document.addEventListener('DOMContentLoaded', () => {
        new MutationObserver(look).observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true });
        look();
      });
    }, VALUE);
    await openLesson(page, POLL_LESSON);
    // to the end of b3: the player stops at poll k1 and asks it
    await page.evaluate(() => {
      const p = (window as unknown as Win).__lt.player;
      const last = [...p.track.entries].reverse().find((x) => x.stanza === 'b3')!;
      p.seek(last.start + last.utt.dur - 300);
      p.play();
    });
    await expect(page.locator('.app[data-polling="1"]')).toBeAttached({ timeout: 20_000 });
    await expect(page.getByTestId('ask-input')).toBeEnabled({ timeout: 10_000 });
    const t0 = await page.evaluate(() => performance.now());
    const before = (await prompts(request)).length;
    await page.getByTestId('ask-input').fill(Q_POLL);
    await page.getByTestId('ask-input').press('Enter');
    await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'poll.result' && x.m?.outcome === 'question'), { timeout: 15_000 }).toBe(true);
    await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'turn.end'), { timeout: 30_000 }).toBe(true);
    await answerOver(page);
    const got = since(await wire(page), t0);
    // the whole re-ask happened (two live@v4 requests) and the answer was replaced by the fallback line
    expect((await prompts(request)).slice(before).map((p) => [p.prompt, p.messages])).toEqual([['live@v4', 1], ['live@v4', 3]]);
    const said = utts(got).filter((u) => !u.id.startsWith('qa._filler'));
    expect(said.map((u) => u.id)).toEqual(['qa._fallback.u1']);
    expect(said[0]!.say).toBe(NEUTRAL_FALLBACK);
    expect(said.some((u) => u.ops.some((o) => o.k === 'fig.meas'))).toBe(false);
    expect(got.some((x) => x.t === 'live.fig')).toBe(false);
    expect(got.some((x) => x.t === 'notice' && x.m?.code === 'model_fallback')).toBe(true);
    expect(JSON.stringify(got)).not.toMatch(/sqrt\{?6|√6|根号六/);
    expect(await page.evaluate(() => (window as unknown as Win).__seen.leak)).toBeNull();
    // the watch is not blind: where the lesson itself writes BE (b4.u1, after the poll) it sees the value
    await page.evaluate(() => {
      const p = (window as unknown as Win).__lt.player;
      const e = p.track.entries.find((x) => x.utt.id === 'b4.u1')!;
      p.pause();
      p.seek(e.start + e.utt.dur - 10);
    });
    await expect.poll(() => page.evaluate(() => (window as unknown as Win).__seen.leak), { timeout: 10_000 }).not.toBeNull();
  });

  // ------------------------------------------------------------------------------------------------ 5

  test('5. an old page (greet without caps.draw): the question goes out with live@v3 and the answer draws nothing', async ({ page, request }) => {
    test.setTimeout(90_000);
    await instrument(page, true);
    const before = (await prompts(request)).length;
    const t0 = await openAndAsk(page, request, 'p01', 'b3.u1', Q_DRAW);
    const greet = (await wire(page)).find((x) => x.t === 'up:greet')?.m as { caps?: Record<string, unknown> } | undefined;
    expect(greet?.caps && 'draw' in greet.caps).toBe(false);
    await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'turn.end'), { timeout: 30_000 }).toBe(true);
    await answerOver(page);
    const got = since(await wire(page), t0);
    expect((await prompts(request)).slice(before).map((p) => p.prompt)).toEqual(['live@v3']);
    expect(got.some((x) => x.t === 'live.fig')).toBe(false);
    const said = utts(got).filter((u) => !u.id.startsWith('qa._filler')).map((u) => u.say);
    expect(said[0]).toBe(PLAIN_FIRST);
    expect(said).toHaveLength(2);
    expect(await page.evaluate(() => (window as unknown as Win).__seen.figBlock)).toBe(false);
  });
});

/** The answer has played to its end (after `turn.end` the page still plays it, then clears it 600 ms later). */
async function answerOver(page: Page): Promise<void> {
  await expect.poll(() => page.evaluate(() => (window as unknown as Win).__lt.player.state), { timeout: 45_000 }).not.toBe('answering');
  await page.waitForTimeout(700);
}

/** The standalone lesson page with the session (no microphone); a real click on play so audio may start. */
async function openLesson(page: Page, lesson: string): Promise<void> {
  await page.goto(`/?lesson=${lesson}&mic=0`);
  await page.waitForFunction(() => (window as unknown as Win).__lt?.ready === true, null, { timeout: 30_000 });
  await page.getByTestId('play').click();
  await expect.poll(async () => (await wire(page)).some((x) => x.t === 'ready'), { timeout: 20_000 }).toBe(true);
  // a figure block that ever shows up in the answer box is remembered (the box is cleared after the answer)
  await page.evaluate(() => {
    const w = window as unknown as Win;
    const tick = () => {
      if (document.querySelector('.lt-live [data-id^="live-fig:"]')) w.__seen.figBlock = true;
      requestAnimationFrame(tick);
    };
    tick();
  });
}

/** Opens `lesson`, plays from the start of `utt` and types `question`; returns the page time of the question. */
async function openAndAsk(page: Page, _request: APIRequestContext, lesson: string, utt: string, question: string): Promise<number> {
  await openLesson(page, lesson);
  await page.evaluate((id) => {
    const p = (window as unknown as Win).__lt.player;
    const e = p.track.entries.find((x) => x.utt.id === id)!;
    p.seek(e.start + 150);
    p.play();
  }, utt);
  await page.waitForFunction(() => (window as unknown as Win).__lt.player.state === 'playing');
  const t0 = await page.evaluate(() => performance.now());
  await page.getByTestId('ask-input').fill(question);
  await page.getByTestId('ask-input').press('Enter');
  await expect.poll(async () => since(await wire(page), t0).some((x) => x.t === 'ruling' && x.m?.verdict === 'commit'), { timeout: 15_000 }).toBe(true);
  return t0;
}
