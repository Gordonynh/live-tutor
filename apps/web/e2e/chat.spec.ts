// The chat client (docs/handoff/CHAT.md), end to end against the running tutor.
//
// Send the p01 problem → its session is in the sidebar at once, 备课中, and the student is not taken into the lesson →
// start a second session meanwhile → the first becomes ready: 可以听了 in the sidebar, "(1) …" in the tab title →
// open it → 开始听课 opens the lesson panel beside the thread, which plays from the stanza after the reading stanza b0
// (先读一遍题目 is off by default) → a typed question is answered in the thread and kept → rename, pin, delete.
//
// The p01 text replays its fixture (no model call). The tutor prepares it in well under a second, so the test holds the
// first session at 'preparing' in the session API answers until it lets it go; everything else is the real API. The
// sessions made here are deleted at the end (the tutor's real data/sessions.db is used).
import { expect, test, type APIRequestContext, type Page, type Route } from '@playwright/test';
import type { ChatSession, Learner, LessonState } from '@lt/contracts';
import type { Player } from '@lt/board-runtime';
import { dropSessions, remember } from './chat';

const P01_TEXT = '如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。';
const HOME = '/?voice=local&mic=0';
const APP_TITLE = '巧课利 Chalkwise';

type Hook = { player: Player & { position(): { stanza: string | null } }; ready: boolean };

let errors: string[] = [];
test.beforeEach(async ({ page, request }) => {
  const lessons = await request.get('/api/lessons').then((r) => (r.ok() ? (r.json() as Promise<string[]>) : []), () => [] as string[]);
  const sessions = await request.get('/api/sessions').then((r) => r.ok(), () => false);
  test.skip(!lessons.includes('p01') || !sessions, 'needs `pnpm dev` (the tutor with the sessions API) and `tutor-prep p01`');
  errors = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
});
test.afterEach(async ({ page, request }) => {
  await dropSessions(request);
  // 「先读一遍题目」 lives in the default learner's server prefs too (learner/prefs.ts): put them back, or the next run's
  // first test starts at b0. The page goes first, so no debounced prefs push lands after the restore.
  await page.close();
  if (learner) await request.patch(`/api/learners/${learner.id}`, { data: { prefs: learner.prefs ?? {} } });
  learner = null;
});

let learner: Learner | null = null;
/** Sets read_first in the default learner's server prefs (the page writes the server copy to its keys at start). */
async function readFirstOnServer(request: APIRequestContext, on: boolean | null): Promise<void> {
  const list = await request.get('/api/learners').then((r) => (r.ok() ? (r.json() as Promise<Learner[]>) : []), () => [] as Learner[]);
  learner = list.find((l) => l.default) ?? null;
  if (learner) await request.patch(`/api/learners/${learner.id}`, { data: { prefs: { ...(learner.prefs ?? {}), read_first: on } } });
}

/** Holds the sessions created while `holding` at 'preparing' in every session API answer, until released. */
async function holdSessions(page: Page): Promise<{ held: Set<string>; stop: () => void }> {
  const held = new Set<string>();
  let holding = true;
  const fix = (s: ChatSession, made: boolean): void => {
    if (made && holding) held.add(s.id);
    if (held.has(s.id)) {
      s.status = 'preparing';
      s.reason = null;
    }
  };
  await page.route(/\/api\/sessions(\?[^/]*)?$|\/api\/sessions\/s[0-9a-f]{12}$/, async (route: Route) => {
    const method = route.request().method();
    if (method !== 'GET' && method !== 'POST') return route.fallback();
    const res = await route.fetch();
    if (!res.ok()) return route.fulfill({ response: res });
    const body = (await res.json()) as { sessions?: ChatSession[]; session?: ChatSession } & Partial<ChatSession>;
    if (body.sessions) body.sessions.forEach((s) => fix(s, false));
    else if (body.session) fix(body.session, false);
    else if (body.id) fix(body as ChatSession, method === 'POST');
    await route.fulfill({ response: res, json: body });
  });
  return { held, stop: () => void (holding = false) };
}

/** The p01 lesson as if it began with a reading stanza: its first stanza is served as b0. */
async function withReadingStanza(page: Page): Promise<void> {
  await page.route(/\/api\/lessons\/(l[0-9a-f]{10}|p\d\d)$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const res = await route.fetch();
    const state = (await res.json()) as LessonState;
    if (state.status === 'ready' && state.lesson) state.lesson.stanzas[0]!.id = 'b0';
    await route.fulfill({ response: res, json: state });
  });
}

const row = (page: Page, id: string) => page.locator(`[data-session="${id}"]`);

async function send(page: Page, text: string): Promise<string> {
  await page.getByRole('textbox', { name: '题目' }).fill(text);
  await page.getByRole('button', { name: '开始备课' }).click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/);
  const id = new URL(page.url()).searchParams.get('s')!;
  remember(id);
  return id;
}

test('send a problem → 备课中 → a second session meanwhile → the first becomes ready → open → the lesson panel plays', async ({ page, request }) => {
  test.setTimeout(90_000);
  await readFirstOnServer(request, null);
  await page.addInitScript(() => localStorage.removeItem('lt.pref.readFirst'));
  const hold = await holdSessions(page);
  await withReadingStanza(page);

  // ---- the new-chat screen: the composer in the middle, the samples under it
  await page.goto(HOME);
  await expect(page.getByRole('heading', { name: '今天想弄懂哪道题？' })).toBeVisible();
  await expect(page.locator('.demo')).toHaveCount(10);
  await expect(page.getByTestId('read-first')).not.toBeChecked();
  await expect(page).toHaveTitle(APP_TITLE);

  // ---- send: the session appears at once and the thread stays (no lesson page, no autoplay)
  const first = await send(page, P01_TEXT);
  hold.stop();
  await expect(row(page, first)).toHaveClass(/\bon\b/);
  await expect(row(page, first).locator('.sb-mark')).toHaveText('备课中');
  await expect(page.getByTestId('problem-msg')).toContainText('求二面角 B-PC-D 的大小');
  const card = page.getByTestId('lesson-card');
  await expect(card).toHaveAttribute('data-status', 'preparing');
  await expect(card).toContainText('正在备课');
  await expect(page.locator('.lesson-panel')).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('lesson')).toBeNull();

  // ---- start a second session while the first is still being prepared
  await page.getByTestId('new-session').click();
  await expect(page).not.toHaveURL(/[?&]s=/);
  await expect(page).toHaveURL(/voice=local&mic=0/); // the page's other parameters are kept
  const second = await send(page, P01_TEXT);
  expect(second).not.toBe(first);
  await expect(row(page, first).locator('.sb-mark')).toHaveText('备课中');
  await expect(page.getByTestId('lesson-card')).toHaveAttribute('data-status', 'ready', { timeout: 30_000 });

  // ---- the first one becomes ready while it is not open: the mark and the tab title say so
  hold.held.delete(first);
  await expect(row(page, first).locator('.sb-mark')).toHaveText('可以听了', { timeout: 10_000 });
  await expect(page).toHaveTitle(`(1) ${APP_TITLE}`);
  await expect(row(page, first).locator('.sb-title')).toHaveText('四棱锥二面角'); // titled from the lesson

  // ---- open it: the mark and the count go away; nothing plays until 开始听课
  await row(page, first).locator('.sb-open').click();
  await expect(page).toHaveURL(new RegExp(`[?&]s=${first}`));
  await expect(row(page, first).locator('.sb-mark')).toHaveCount(0);
  await expect(page).toHaveTitle(APP_TITLE);
  await expect(page.getByTestId('lesson-card')).toHaveAttribute('data-status', 'ready');
  await expect(page.locator('.lesson-panel')).toHaveCount(0);

  await page.getByTestId('start-lesson').click();
  const panel = page.locator('.lesson-panel');
  await expect(panel).toBeVisible();
  await page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true, null, { timeout: 60_000 });
  // the reading stanza is skipped: it starts at the next one, and plays
  expect(await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.position().stanza)).toBe('b2');
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.state === 'playing');
  const t0 = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.time);
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t + 300, t0);
  // the thread stays beside the lesson; the sidebar folded away; the reading stanza can still be reached
  await expect(page.getByTestId('lesson-card')).toBeVisible();
  await expect(page.locator('.sb')).toHaveCount(0);
  await expect(panel.locator('.stanza', { hasText: '审题' })).toBeVisible();

  // ---- a typed question (a chip) goes to the lesson's Q&A; question and answer show in the thread and are kept
  const chip = page.locator('.composer-slot .chips button').first();
  const asked = (await chip.textContent())!.trim();
  await chip.click();
  const live = page.getByTestId('chat-log');
  await expect(live.locator('.msg.me', { hasText: asked })).toBeVisible();
  await expect(live.locator('.msg.tutor').last()).not.toBeEmpty({ timeout: 20_000 });
  await expect
    .poll(async () => {
      const d = (await (await request.get(`/api/sessions/${first}`)).json()) as { messages: { kind: string; text: string }[] };
      return d.messages.map((m) => m.kind);
    }, { timeout: 30_000 })
    .toEqual(['problem', 'lesson', 'ask', 'answer']);

  // ---- close the lesson: the thread shows the kept Q&A; the sidebar comes back
  await page.getByTestId('lesson-close').click();
  await expect(panel).toHaveCount(0);
  await expect(page.locator('.qa[data-kind="ask"]')).toHaveText(asked);
  await expect(page.locator('.qa[data-kind="answer"]')).not.toBeEmpty();
  await expect(page.locator('.sb')).toBeVisible();

  // ---- rename, pin, search, delete (with a confirmation)
  await row(page, first).hover();
  await row(page, first).getByTestId('session-menu').click();
  await page.getByRole('menuitem', { name: '重命名' }).click();
  await row(page, first).getByRole('textbox', { name: '会话名称' }).fill('我的二面角');
  await row(page, first).getByRole('textbox', { name: '会话名称' }).press('Enter');
  await expect(row(page, first).locator('.sb-title')).toHaveText('我的二面角');

  await row(page, first).getByTestId('session-menu').click();
  await page.getByRole('menuitem', { name: '置顶' }).click();
  await expect(page.locator('.sb-group[data-group="pinned"]').locator(`[data-session="${first}"]`)).toBeVisible();

  await page.getByRole('searchbox', { name: '搜索会话' }).fill('我的二面');
  await expect(page.locator('.sb-item')).toHaveCount(1);
  await page.getByRole('searchbox', { name: '搜索会话' }).fill('');

  await row(page, second).hover();
  await row(page, second).getByTestId('session-menu').click();
  await page.getByRole('menuitem', { name: '删除' }).click();
  const dialog = page.getByRole('alertdialog', { name: '删除这个会话？' });
  await dialog.getByRole('button', { name: '删除' }).click();
  await expect(row(page, second)).toHaveCount(0);
  expect((await request.get(`/api/sessions/${second}`)).status()).toBe(404);
  // the persisted state survives a reload
  await page.reload();
  await expect(row(page, first).locator('.sb-title')).toHaveText('我的二面角');
  await expect(page.locator('.qa[data-kind="ask"]')).toHaveText(asked);
  expect(errors).toEqual([]);
});

test('先读一遍题目 on: the lesson panel starts at the reading stanza', async ({ page, request }) => {
  await readFirstOnServer(request, true);
  await page.addInitScript(() => localStorage.setItem('lt.pref.readFirst', '1'));
  await withReadingStanza(page);
  const made = (await (await page.request.post('/api/sessions', { data: { lesson_id: 'p01' } })).json()) as ChatSession;
  remember(made.id);
  await page.goto(`${HOME}&s=${made.id}`);
  await expect(page.getByTestId('problem-msg')).toHaveCount(0); // a sample opened as a session: nothing was sent
  await page.getByTestId('start-lesson').click();
  await page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true, null, { timeout: 60_000 });
  expect(await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.position().stanza)).toBe('b0');
  // the lesson's ⋯ menu has the same switch
  await page.locator('.lesson-panel').getByTestId('menu-open').click();
  await expect(page.getByTestId('menu-read-first')).toBeChecked();
  expect(errors).toEqual([]);
});
