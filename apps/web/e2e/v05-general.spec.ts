// v0.5 general tier on the lesson page (docs/V05-ARCH.md §8, §9.1 acceptance 10).
//
// Part 1 needs no service: a general-tier lesson is made from golden-p03 in the test (tier, aim,
// briefs, vet marks, one open sentence, a calc figure whose second reading differed) and served through
// page.route in place of a fixture or of the tutor's lesson API. It checks the scheme rail, the vet
// legend, the faint dot after an open caption, the prep steps 写课纲 / 核验 with the general-tier sentence,
// the fig_fallback warning, and that exact lessons show none of it.
//
// Part 2 is acceptance 10, against the real tutor service and the protocol mock acting as the model:
//
//   scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario series   (or cube,series)
//
// Home: paste the arithmetic-series problem → the prep progress shows 写课纲 and 核验 → play → the rail
// shows the aim and every brief → the board has at least one ✓ and one 未核验 → the legend counts equal
// lesson.json. Skipped unless the tutor's settings API answers 200 and the mock serves the series
// scenario. The problem is the mock's (`/_mock/info` `problems.series`) when it says one, else
// LT_E2E_SERIES_PROBLEM, else PROBLEM below. The test removes the connections it added and resets
// the roles it set. LT_E2E_MOCK_URL: the mock as the test reaches it; LT_E2E_MOCK_FROM_TUTOR: as the tutor does.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { Lesson, LessonState, Op } from '@lt/contracts';
import type { FakeClock, Player } from '@lt/board-runtime';
import { dropSessions, lessonUrl, sendProblem } from './chat';

type Hook = { player: Player; clock: FakeClock | null; ready: boolean };

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const golden = (name: string): Lesson => JSON.parse(readFileSync(`${ROOT}fixtures/golden/${name}.lesson.json`, 'utf8')) as Lesson;

// ---- the legend's counting rule, written out again (VetLegend.vetCounts): marked ops of the stanzas
function countMarks(lesson: Lesson): { ok: number; open: number } {
  const n = { ok: 0, open: 0 };
  for (const s of lesson.stanzas) for (const u of s.utts) for (const op of u.ops) if (op.vet === 'ok' || op.vet === 'open') n[op.vet] += 1;
  return n;
}

const AIM = 'f(x)=x³−3x+1 在哪里增、哪里减？在 [−2,2] 上最大、最小各是多少？';
const BRIEFS = ['读题：找出要求的两件事', '求导数，令导数为零找临界点', '列表看导数的符号，定单调区间', '按单调性画出函数的大致图像', '比较端点和极值，得出最值'];
const OPEN_UTT = 'b2.u2';

/** golden-p03 turned into a general-tier lesson the way the v0.5 compiler marks one. */
function generalLesson(): Lesson {
  const l = golden('p03');
  l.tier = 'general';
  l.aim = AIM;
  l.warnings = ['fig_fallback:fig_failed'];
  l.stanzas.forEach((s, i) => (s.brief = BRIEFS[i] ?? `第 ${i + 1} 段`));
  l.figs.W = { kind: 'calc', dual: 'differ' };
  let k = 0;
  for (const s of l.stanzas)
    for (const u of s.utts) {
      if (u.id === OPEN_UTT) u.vet = 'open';
      for (const op of u.ops as Op[]) {
        if (op.k !== 'math' && op.k !== 'text') continue;
        // two of every three blocks checked, the third open
        if (k++ % 3 === 2) Object.assign(op, { vet: 'open', vet_why: 'parse' });
        else Object.assign(op, { vet: 'ok' });
      }
    }
  return l;
}

/** Records every text the prep progress showed and every step it saw (a quick step may be on screen for a moment only). */
async function recordPrep(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __prepSeen: string[] };
    w.__prepSeen = [];
    const record = (): void => {
      for (const el of document.querySelectorAll('[data-testid="prep-progress"], [data-testid="prep-general"]')) {
        // the text on screen, and the steps the page has seen (React may batch quick states into one render)
        for (const t of [el.textContent ?? '', (el as HTMLElement).dataset.seen ?? '']) if (t && !w.__prepSeen.includes(t)) w.__prepSeen.push(t);
      }
    };
    new MutationObserver(record).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['data-seen'] });
  });
}
const prepSeen = (page: Page): Promise<string> => page.evaluate(() => (window as unknown as { __prepSeen: string[] }).__prepSeen.join('\n'));

const ready = (page: Page, timeout = 30_000) => page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true, null, { timeout });
const seek = (page: Page, ms: number): Promise<void> => page.evaluate((t) => (window as unknown as { __lt: Hook }).__lt.player.seek(t), ms);
const startOf = (page: Page, pick: { stanza?: string; utt?: string }): Promise<number> =>
  page.evaluate((p) => (window as unknown as { __lt: Hook }).__lt.player.track.entries.find((e) => (p.utt ? e.utt.id === p.utt : e.stanza === p.stanza))!.start, pick);

let errors: string[] = [];
const watch = (page: Page): void => {
  errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
};

test.describe('general-tier lesson page (stubbed lesson, no service)', () => {
  const lesson = generalLesson();
  const marks = countMarks(lesson);

  test.beforeEach(async ({ page }) => {
    watch(page);
    await page.route('**/fixtures/golden/v05-general.lesson.json', (r) => r.fulfill({ json: lesson }));
  });
  test.afterEach(() => expect(errors).toEqual([]));

  test('the scheme rail shows the aim and every brief, follows the playing stanza and jumps on click', async ({ page }) => {
    await page.goto('/?lesson=golden-v05-general&clock=fake');
    await ready(page);
    const rail = page.getByTestId('scheme-rail');
    await expect(rail).toBeVisible();
    await expect(page.getByTestId('scheme-aim')).toHaveText(AIM);
    for (const [i, s] of lesson.stanzas.entries()) {
      const item = rail.locator(`li[data-stanza="${s.id}"]`);
      await expect(item).toContainText(s.title);
      await expect(item).toContainText(BRIEFS[i]!);
    }
    await expect(rail.locator('li[data-state="on"]')).toHaveAttribute('data-stanza', 'b1');
    await expect(page.getByTestId('scheme-progress')).toHaveText('第 1 / 共 5 段');

    await seek(page, (await startOf(page, { stanza: 'b3' })) + 200);
    await expect(rail.locator('li[data-stanza="b3"]')).toHaveAttribute('data-state', 'on');
    await expect(rail.locator('li[data-stanza="b3"] button')).toHaveAttribute('aria-current', 'step');
    for (const b of ['b1', 'b2']) await expect(rail.locator(`li[data-stanza="${b}"]`)).toHaveAttribute('data-state', 'done');
    for (const b of ['b4', 'b5']) await expect(rail.locator(`li[data-stanza="${b}"]`)).toHaveAttribute('data-state', 'todo');
    await expect(page.getByTestId('scheme-progress')).toHaveText('第 3 / 共 5 段');

    await rail.locator('li[data-stanza="b5"] button').click();
    expect(await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.position().stanza)).toBe('b5');
    await expect(rail.locator('li[data-stanza="b5"]')).toHaveAttribute('data-state', 'on');
    await expect(rail.locator('li[data-state="done"]')).toHaveCount(4);

    // the template fallback is said as a sentence, not as its code
    await expect(page.locator('.msg.sys').first()).toContainText('图形模板没能讲好这道题');
    await expect(page.locator('.msg.sys').first()).not.toContainText('fig_fallback');
    await page.screenshot({ path: test.info().outputPath('v05-rail.png') });
  });

  test('students see no vet marks: no legend, no dot (the marks are a teacher view, ?vet=1)', async ({ page }) => {
    await page.goto('/?lesson=golden-v05-general&clock=fake');
    await ready(page);
    await expect(page.getByTestId('scheme-rail')).toBeVisible();
    await expect(page.getByTestId('vet-legend')).toHaveCount(0);
    await seek(page, (await startOf(page, { utt: OPEN_UTT })) + 300);
    await expect(page.getByTestId('caption-open')).toHaveCount(0);
  });

  test('the vet legend (?vet=1) counts the marks of lesson.json and says the answer was not confirmed', async ({ page }) => {
    expect(marks.ok).toBeGreaterThan(0);
    expect(marks.open).toBeGreaterThan(0);
    await page.goto('/?lesson=golden-v05-general&clock=fake&vet=1');
    await ready(page);
    const legend = page.getByTestId('vet-legend');
    await expect(legend).toHaveAttribute('data-ok', String(marks.ok));
    await expect(legend).toHaveAttribute('data-open', String(marks.open));
    await expect(page.getByTestId('vet-ok')).toHaveText(`✓ 已核验 ${marks.ok}`);
    await expect(page.getByTestId('vet-open')).toHaveText(`未核验 ${marks.open}`);
    await expect(page.getByTestId('vet-dual')).toHaveText('这道题的答案没有被独立确认');
    // the explanation opens on click
    await expect(legend.locator('.explain')).toBeHidden();
    await legend.locator('summary').click();
    await expect(legend.locator('.explain')).toContainText('按对题目的理解，内核或符号计算核对过');
    await expect(legend.locator('.explain')).toContainText('没能自动核对，请自己检查');
  });

  test('with ?vet=1 a sentence marked open gets a faint dot after its caption, the others do not', async ({ page }) => {
    await page.goto('/?lesson=golden-v05-general&clock=fake&vet=1');
    await ready(page);
    await seek(page, (await startOf(page, { utt: OPEN_UTT })) + 300);
    await expect(page.getByTestId('caption-open')).toBeVisible();
    await expect(page.getByTestId('caption-open')).toHaveAttribute('aria-label', '这句里有未核验的内容');
    await seek(page, (await startOf(page, { utt: 'b2.u1' })) + 300);
    await expect(page.getByTestId('caption-open')).toHaveCount(0);
    await seek(page, (await startOf(page, { utt: 'b3.u1' })) + 300);
    await expect(page.getByTestId('caption-open')).toHaveCount(0);
  });

  test('exact lessons show no rail, no legend and no dot', async ({ page }) => {
    await page.goto('/?lesson=golden-p03&clock=fake');
    await ready(page);
    await expect(page.getByTestId('board')).toBeVisible();
    await expect(page.getByTestId('scheme-rail')).toHaveCount(0);
    await expect(page.getByTestId('vet-legend')).toHaveCount(0);
    await expect(page.getByTestId('caption-open')).toHaveCount(0);
    await expect(page.locator('.stanza')).toHaveCount(5); // the header buttons stay
  });

  test('prep progress names 写课纲 and 核验 and says the general tier, then the lesson opens', async ({ page }) => {
    await recordPrep(page);
    const id = 'lv05stub01';
    const progress = (step: string, extra: Partial<LessonState> = {}): LessonState => ({ id, status: 'script', progress: { step } as LessonState['progress'], ...extra });
    const stream = [
      progress('fig'),
      progress('scheme', { tier: 'general' }),
      progress('script', { tier: 'general', model: 'mock:claude-opus-5-5' }),
      progress('vet', { tier: 'general', model: 'mock:claude-opus-5-5' }),
      progress('tts', { status: 'tts', tier: 'general', model: 'mock:claude-opus-5-5' }),
    ];
    let open = false; // the lesson stays "preparing" until the test has seen the progress
    await page.route(`**/api/lessons/${id}/events`, (r) =>
      r.fulfill({ status: 200, headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' }, body: stream.map((s) => `data: ${JSON.stringify(s)}\n\n`).join('') }),
    );
    await page.route(`**/api/lessons/${id}`, (r) =>
      r.fulfill({ json: open ? { id, status: 'ready', tier: 'general', lesson: { ...lesson, id } } : { id, status: 'tts', tier: 'general' } }),
    );
    await page.route('**/api/materials/**', (r) => r.fulfill({ path: `${ROOT}fixtures/golden/${new URL(r.request().url()).pathname.split('/').pop()}` }));

    await page.goto(`/?lesson=${id}&voice=local&clock=fake`);
    await expect(page.getByTestId('prep-general')).toHaveText('这道题不在模板里，用通用讲法。');
    await expect(page.getByTestId('prep-progress')).toContainText('配音');
    await expect(page.getByTestId('prep-progress')).toHaveAttribute('data-seen', /建立图形 写课纲 写讲稿 核验 配音/);
    const seen = await prepSeen(page);
    expect(seen).toContain('写课纲');
    expect(seen).toContain('核验');
    open = true;
    await ready(page);
    await expect(page.getByTestId('scheme-aim')).toHaveText(AIM);
    // students see no vet legend (a teacher view, ?vet=1)
    await expect(page.getByTestId('vet-legend')).toHaveCount(0);
  });
});

// ---------------------------------------------------------------------------------------------------
// acceptance 10: the series scenario through the real tutor and the protocol mock

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';
// the series scenario's problem (tutor.testing.scenarios_v05) unless the mock or the environment says another
const PROBLEM = process.env.LT_E2E_SERIES_PROBLEM ?? '已知等差数列 {a_n} 中，a_1=2，公差 d=3。\n求 a_10 及前 10 项和 S_10。';

interface MockInfo {
  scenario: string | null;
  scenarios?: string[];
  problem?: string;
  problems?: Record<string, string>;
}
const mockPrompts = async (request: APIRequestContext): Promise<{ step: string | null }[]> =>
  (await (await request.get(`${MOCK}/_mock/prompts`)).json()) as { step: string | null }[];
const mockInfo = async (request: APIRequestContext): Promise<MockInfo | null> =>
  request.get(`${MOCK}/_mock/info`).then(async (r) => (r.ok() ? ((await r.json()) as MockInfo) : null), () => null);

/** Block marks on the board: the runtime's mark elements, or failing that the mark texts. */
const boardMarks = (page: Page): Promise<{ ok: number; open: number }> =>
  page.evaluate(() => {
    const b = document.querySelector('[data-testid="board"]')!;
    const by = (v: string, label: string): number => b.querySelectorAll(`[data-vet="${v}"], [aria-label="${label}"], [title="${label}"]`).length;
    const text = b.textContent ?? '';
    return { ok: by('ok', '已核验') || (text.includes('✓') ? 1 : 0), open: by('open', '未核验') || text.split('未核验').length - 1 };
  });

test.describe('acceptance 10: a pasted series problem is taught in the general tier', () => {
  let problem = PROBLEM;
  test.beforeEach(async ({ page, request }) => {
    const api = await request.get('/api/settings/providers').then((r) => r.status(), () => 0);
    const info = await mockInfo(request);
    const served = info?.scenarios ?? (info?.scenario ? [info.scenario] : []);
    test.skip(api !== 200 || !served.includes('series'), `needs the tutor (settings API → ${api || 'no answer'}) and the protocol mock with --scenario series at ${MOCK}`);
    problem = info?.problems?.series ?? (info?.scenario === 'series' ? info.problem : undefined) ?? PROBLEM;
    watch(page);
  });
  test.afterEach(() => expect(errors).toEqual([]));

  test('paste → 写课纲 / 核验 → play → rail, marks and legend match lesson.json', async ({ page, request }) => {
    test.setTimeout(180_000);
    const suffix = Date.now().toString(36);
    const made: string[] = [];
    const connect = async (body: Record<string, unknown>): Promise<string> => {
      const r = await request.post('/api/settings/connections', { data: { api_key: KEY, ...body } });
      expect(r.ok()).toBe(true);
      const { id } = (await r.json()) as { id: string };
      made.push(id);
      expect((await request.post(`/api/settings/connections/${id}/detect`)).ok()).toBe(true);
      return id;
    };
    try {
      const anthropic = await connect({ name: `v05 Anthropic ${suffix}`, kind: 'anthropic', base_url: `${MOCK_FOR_TUTOR}/anthropic`, preset: 'custom_anthropic' });
      const openai = await connect({ name: `v05 OpenAI ${suffix}`, kind: 'openai', base_url: `${MOCK_FOR_TUTOR}/openai/v1`, preset: 'custom' });
      const roles = await request.put('/api/settings/roles', {
        data: {
          assign: [
            { role: 'lesson_writer', binding: { connection: anthropic, model: 'claude-opus-5-5' } },
            { role: 'tts', binding: { connection: openai, model: 'tts-1', voice: 'alloy' } },
          ],
        },
      });
      expect(roles.ok()).toBe(true);

      // ---- home: paste the problem; the prep progress names the two new steps
      // acceptance 7 times the reading stanza b0: with 「先读一遍题目」 off a streamed lesson waits for b1 instead
      await page.addInitScript(() => localStorage.setItem('lt.pref.readFirst', '1'));
      await recordPrep(page);
      const askedBefore = await mockPrompts(request).then((a) => a.length);
      const asked = Date.now();
      // the chat home makes a session and does not open the lesson; open it as the home page used to (first playable).
      // vet marks and the legend are a teacher view since 5914f39 (2026-12-12): ?vet=1
      await page.goto(lessonUrl(await sendProblem(page, { text: problem }), '&vet=1'));
      await expect(page).toHaveURL(/\?lesson=l[0-9a-f]{10}/);
      const lessonId = new URL(page.url()).searchParams.get('lesson')!;
      await ready(page, 120_000);
      // v0.6 acceptance 7: with the mock TTS the lesson can be played (b0, the reading stanza, first) within 10 s
      const firstPlay = Date.now() - asked;
      test.info().annotations.push({ type: 'first playable', description: `${firstPlay} ms` });
      console.log(`[v06] first playable after ${firstPlay} ms`);
      expect(firstPlay).toBeLessThan(10_000);
      expect(await page.evaluate(() => (window as unknown as { __lt: { player: { lesson: { stanzas: { id: string }[] } } } }).__lt.player.lesson.stanzas[0]!.id)).toBe('b0');
      // The steps on screen depend on timing: against the instant mock the prep harness is past 写课纲 before the page
      // opens (the stubbed test above checks the progress line itself). The scheme step is read from the mock's log
      // instead; 核验 shows in the vet marks and the legend below.
      test.info().annotations.push({ type: 'prep steps on screen', description: (await prepSeen(page)) || '(none)' });
      const steps = (await mockPrompts(request)).slice(askedBefore).map((a) => a.step);
      expect(steps).toContain('scheme');

      // v0.6 (§3.5): the page starts playing at the first stanza.ready, while the rest is still prepared
      await expect
        .poll(async () => ((await (await request.get(`/api/lessons/${lessonId}`)).json()) as LessonState).status, { timeout: 60_000 })
        .toBe('ready');
      const state = (await (await request.get(`/api/lessons/${lessonId}`)).json()) as LessonState;
      expect(state.status).toBe('ready');
      const lesson = state.lesson!;
      expect(lesson.tier).toBe('general');
      expect(lesson.aim).toBeTruthy();

      // ---- play; the rail shows the aim and every brief
      // v0.6 (§3.5): a lesson that started at its first stanza.ready is already playing
      if ((await page.getByTestId('status').textContent()) !== '讲解中') await page.getByTestId('play').click();
      await expect(page.getByTestId('status')).toHaveText('讲解中');
      await expect(page.getByTestId('scheme-aim')).toHaveText(lesson.aim!);
      const rail = page.getByTestId('scheme-rail');
      for (const s of lesson.stanzas) {
        await expect(rail.locator(`li[data-stanza="${s.id}"]`)).toContainText(s.title);
        if (s.brief) await expect(rail.locator(`li[data-stanza="${s.id}"]`)).toContainText(s.brief);
      }
      expect(lesson.stanzas.filter((s) => s.brief).length).toBe(lesson.stanzas.length);

      // ---- everything written: at least one ✓ and one 未核验 on the board
      const end = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.duration);
      await seek(page, end - 1);
      await expect.poll(() => boardMarks(page).then((m) => m.ok)).toBeGreaterThan(0);
      await expect.poll(() => boardMarks(page).then((m) => m.open)).toBeGreaterThan(0);

      // ---- the legend counts what lesson.json marks
      const n = countMarks(lesson);
      await expect(page.getByTestId('vet-legend')).toHaveAttribute('data-ok', String(n.ok));
      await expect(page.getByTestId('vet-legend')).toHaveAttribute('data-open', String(n.open));
      await expect(page.getByTestId('vet-ok')).toHaveText(`✓ 已核验 ${n.ok}`);
      await expect(page.getByTestId('vet-open')).toHaveText(`未核验 ${n.open}`);
      await page.screenshot({ path: test.info().outputPath('v05-general.png'), fullPage: true });
    } finally {
      // leave the tutor's settings as they were
      await request.put('/api/settings/roles', { data: { assign: ['lesson_writer', 'tts'].map((r) => ({ role: r, binding: null })) } });
      for (const id of made) await request.delete(`/api/settings/connections/${id}`);
    }
  });
});

test.afterEach(({ request }) => dropSessions(request));
