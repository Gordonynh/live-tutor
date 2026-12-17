// v1.3 agent chat end to end (docs/V13-ARCH.md §10, WP13-10) in real Chrome against the real tutor and the protocol
// mock, whose `agent` scenario (services/tutor/tutor/testing/scenarios_v13.py) answers the chat loop with scripted
// tool-call rounds chosen by fixed trigger phrases in the student's message. No real key: the mock accepts only
// "lt-mock-key". The answerer is a thinking Anthropic model on the mock (claude-haiku-5-5), so every round also carries
// a signed thinking block whose text must never reach the page or a network response.
//
//   scripts/py python -m tutor.testing.provider_mock --port 7971 --scenario cube,series,live_draw,agent
//
// Run it on a stack of its own (docs/DEVELOPMENT.md, 「另起一套自己的栈」): a temporary LT_DATA_DIR with the sample
// lessons prepared (p01 for the offer, p03-poll for the leak guard), tutor / ingest / Vite on other ports, and
//   LT_E2E_BASE_URL=http://127.0.0.1:5373 LT_E2E_MOCK_URL=http://127.0.0.1:7971 pnpm --filter web exec playwright test v13-agent
// The test adds its own connection, binds the answerer to it and puts both back when it ends. Skipped unless the
// tutor's settings API answers and the mock serves the `agent` scenario. Guided learning (§10 item 7): one case here
// through the turn API, the page flow in v13-learn.spec.ts.
import { expect, test, type APIRequestContext, type Page, type Response } from '@playwright/test';
import { dropEvidenceSince, dropSessions, evidenceClock, remember } from './chat';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';
const MODEL = 'claude-haiku-5-5';

// tutor.testing.scenarios_v13 (the trigger phrases and what the scripted model says)
const THINK = 'THINK-7f3a';
const P01_TEXT = '如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。';
const REWRITE_TEXT = '已知等差数列 a_1=2，公差 3，求 a_10，为什么这样求';
const FAST_Q = '什么是二面角，和线面角有什么区别？';
const FAST_FIRST = '二面角是从一条直线出发的两个半平面组成的图形';
const LESSON_SEEN = '这节课我看过了，我们接着它往下聊。';
const ASK_DONE = '好，那就先复习线面角：先看定义，再做一道题。';
const CHECK_EXPLAIN = 'AA1 是高，AC 是对角线';
const SLOW_TEXT = '想好了：先看定义，再看例子。';
const FOLLOW_TEXT = '收到你的补充，我们接着说。';
const CANCEL_FIRST = '先说第一点：找到二面角的棱。';
const CANCEL_SECOND = '再说第二点：在两个面里作棱的垂线。';
const RELOAD_FIRST = '第一步：先找出二面角的棱。';
const RELOAD_SECOND = '第二步：在两个面里各作一条垂直于棱的射线。';
const BUDGET_FINAL = '查得够多了，先按已经查到的说。';
const LIBRARY_NONE = '题库里暂时没有合适的题，我们先在聊天里讲。';
const POLL_LEAK_SAY = '这个留给你在课里答，答完我们再聊。';
const CAP = '今天的辅导额度用完了';
const FOOTNOTE = '聊天里的讲解没有逐步核对';

interface RoleState {
  role: string;
  binding: Record<string, unknown> | null;
  source: string;
}
interface Providers {
  connections: { id: string; name: string }[];
  roles: RoleState[];
}

const providers = async (request: APIRequestContext): Promise<Providers> => (await (await request.get('/api/settings/providers')).json()) as Providers;
const loopCalls = async (request: APIRequestContext): Promise<number> =>
  ((await (await request.get(`${MOCK}/_mock/log`)).json()) as { path: string }[]).filter((c) => c.path.endsWith('/v1/messages')).length;

const suffix = Date.now().toString(36);
const CONN_NAME = `v13 agent ${suffix}`;
let connId = '';
let answererBefore: Record<string, unknown> | null = null;
let ready = false;

async function bindAnswerer(request: APIRequestContext, on: boolean): Promise<void> {
  const r = await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: on ? { connection: connId, model: MODEL } : null }] } });
  expect(r.ok()).toBe(true);
}

/** Rewrites the test's connection: a price for the model (the cap test) and whether it is enabled (no answerer). */
async function putConn(request: APIRequestContext, opts: { price?: { input: number; output: number } | null; enabled?: boolean }): Promise<void> {
  const body = {
    name: CONN_NAME,
    kind: 'anthropic',
    base_url: `${MOCK_FOR_TUTOR}/anthropic`,
    preset: 'custom_anthropic',
    models: opts.price ? [{ id: MODEL, price: opts.price }] : [],
    enabled: opts.enabled ?? true,
  };
  const r = await request.put(`/api/settings/connections/${connId}`, { data: body });
  expect(r.ok(), await r.text()).toBe(true);
}

test.describe.configure({ mode: 'serial' });

let since = 0;
test.beforeAll(async ({ request }) => {
  since = evidenceClock();
  const api = await request.get('/api/settings/providers').then((r) => r.status(), () => 0);
  const scenarios = await request
    .get(`${MOCK}/_mock/info`)
    .then(async (r) => (r.ok() ? (((await r.json()) as { scenarios?: string[] }).scenarios ?? []) : []), () => [] as string[]);
  ready = api === 200 && scenarios.includes('agent');
  if (!ready) return;
  answererBefore = (await providers(request)).roles.find((r) => r.role === 'answerer' && r.source === 'settings')?.binding ?? null;
  const made = await request.post('/api/settings/connections', {
    data: { name: CONN_NAME, kind: 'anthropic', base_url: `${MOCK_FOR_TUTOR}/anthropic`, api_key: KEY, preset: 'custom_anthropic' },
  });
  expect(made.ok(), await made.text()).toBe(true);
  connId = ((await made.json()) as { id: string }).id;
  expect((await request.post(`/api/settings/connections/${connId}/detect`)).ok()).toBe(true);
  await bindAnswerer(request, true);
  // warm the loop up (imports, prompt files) so the first paragraph's timing below measures a turn, not a cold start
  const s = (await (await request.post('/api/sessions', { data: { mode: 'chat' } })).json()) as { id: string };
  await request.post(`/api/sessions/${s.id}/turns`, { data: { text: '你好' } });
  await request.delete(`/api/sessions/${s.id}`);
});

test.afterAll(async ({ request }) => {
  if (since) await dropEvidenceSince(request, since); // the graded answers of these tests
  if (!connId) return;
  await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: answererBefore }] } });
  await request.delete(`/api/settings/connections/${connId}`);
});

let errors: string[] = [];
let bodies: Promise<string>[] = [];
/** POST …/turns the page made (a turn started); a reply to an ask card goes to …/turns/<id>/reply instead */
let turnStarts: string[] = [];
test.beforeEach(async ({ page }) => {
  test.skip(!ready, `needs the tutor's settings API and the protocol mock with --scenario ...,agent at ${MOCK}`);
  errors = [];
  bodies = [];
  turnStarts = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && /\/api\/sessions\/[^/]+\/turns$/.test(r.url())) turnStarts.push(r.url());
  });
  page.on('pageerror', (e) => errors.push(String(e)));
  // every turn stream (and read-on) the page gets: the thinking text must never be in one
  page.on('response', (r: Response) => {
    if (/\/api\/sessions\/[^/]+\/turns/.test(r.url())) bodies.push(r.text().catch(() => ''));
  });
});
test.afterEach(async ({ page, request }) => {
  if (!ready) return;
  expect(errors).toEqual([]);
  for (const b of await Promise.all(bodies)) expect(b).not.toContain(THINK);
  expect(await page.content()).not.toContain(THINK);
  await dropSessions(request);
});

// ---------------------------------------------------------------- helpers

/** From the home box with the 「先聊聊」 route: a new agent session; returns its id. */
async function chatFromHome(page: Page, text: string): Promise<{ sid: string; sentAt: number }> {
  await page.goto('/');
  await page.getByRole('textbox', { name: '题目' }).fill(text);
  const routes = page.getByTestId('route-buttons');
  if ((await routes.getAttribute('data-route')) !== 'chat') await page.getByTestId('route-chat').click();
  await expect(routes).toHaveAttribute('data-route', 'chat');
  const sentAt = Date.now();
  await page.getByTestId('problem-composer').getByRole('button', { name: '发送' }).click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/);
  const sid = new URL(page.url()).searchParams.get('s')!;
  remember(sid);
  return { sid, sentAt };
}

const composer = (page: Page) => page.getByTestId('chat-composer');

/** Sends a message from the box under the thread (the lesson panel closed). */
async function say(page: Page, text: string): Promise<void> {
  await composer(page).getByRole('textbox', { name: '提问' }).fill(text);
  await composer(page).getByRole('button', { name: '发送' }).click();
}

async function idle(page: Page, timeout = 20_000): Promise<void> {
  await expect(composer(page)).toHaveAttribute('data-running', '0', { timeout });
}

const thread = (page: Page) => page.getByTestId('thread');

async function turnBodies(): Promise<string> {
  return (await Promise.all(bodies)).join('\n');
}

// ---------------------------------------------------------------- §10.1 fast answer

test('§10.1 「什么是二面角」 → 先聊聊 preselected → one round → first paragraph within 2 s, $$ as SVG, ✓ and a red mark with its counterexample, the footnote', async ({ page, request }) => {
  const before = await loopCalls(request);
  await page.goto('/');
  await page.getByRole('textbox', { name: '题目' }).fill(FAST_Q);
  await expect(page.getByTestId('route-buttons')).toHaveAttribute('data-route', 'chat');
  const sentAt = Date.now();
  await page.getByTestId('problem-composer').getByRole('button', { name: '发送' }).click();
  await expect(thread(page).getByText(FAST_FIRST)).toBeVisible({ timeout: 5_000 });
  const firstMs = Date.now() - sentAt;
  remember(new URL(page.url()).searchParams.get('s')!);
  expect(firstMs, `first paragraph after ${firstMs} ms`).toBeLessThan(2_000);
  await idle(page);
  expect(await loopCalls(request)).toBe(before + 1);
  const reply = thread(page).locator('[data-kind="reply"]').last();
  await expect(reply.locator('.at-para').nth(2).locator('svg').first()).toBeVisible(); // $$…$$ typeset
  const marks = reply.getByTestId('vet-marks');
  await expect(marks.locator('li[data-state="ok"]').first()).toBeVisible({ timeout: 10_000 });
  const bad = marks.locator('li[data-state="bad"]');
  await expect(bad).toHaveCount(1);
  await expect(bad.locator('.at-mark-why')).not.toBeEmpty();
  await expect(reply.getByTestId('agent-foot')).toContainText(FOOTNOTE);
});

// ---------------------------------------------------------------- §10.2 library → tool row

test('§10.2 「出一道题练练」 → the library tool row shows and opens; with an empty library the model says so', async ({ page }) => {
  await chatFromHome(page, '出一道题练练');
  await expect(thread(page).getByText(LIBRARY_NONE)).toBeVisible({ timeout: 10_000 });
  await idle(page);
  const rows = thread(page).getByTestId('tool-rows').last();
  await rows.locator('summary').click();
  await expect(rows.locator('li[data-tool="library_questions"]')).toBeVisible();
  await expect(rows).toContainText('查题库');
});

// ---------------------------------------------------------------- §10.2 / §10.3 offers and lessons

test('§10.2 / §10.3 the p01 problem → offer card with the student\'s own words (the model\'s rewrite is ignored) → 开始听课 → the lesson opens → close → the next turn carries the lesson', async ({ page }) => {
  test.setTimeout(90_000);
  await chatFromHome(page, P01_TEXT);
  const offer = thread(page).getByTestId('offer-card');
  await expect(offer).toBeVisible({ timeout: 10_000 });
  await expect(offer).toHaveAttribute('data-source', 'user_message');
  await expect(offer.getByTestId('offer-excerpt')).toHaveText(P01_TEXT);
  await expect(page.locator('body')).not.toContainText('边长为 3');
  await idle(page);
  await offer.getByTestId('offer-start').click();
  const card = thread(page).getByTestId('lesson-card').last();
  await expect(card).toBeVisible({ timeout: 10_000 });
  await expect(card).toHaveAttribute('data-lesson', /^l[0-9a-f]{10}$/);
  // a ready lesson opens at once; one still being prepared shows its card until it is ready
  const close = page.getByTestId('close-lesson');
  if (!(await close.isVisible())) {
    await expect(card).toHaveAttribute('data-status', 'ready', { timeout: 60_000 });
    if (!(await close.isVisible())) await card.getByTestId('start-lesson').click();
  }
  await expect(close).toBeVisible({ timeout: 10_000 });
  await expect(offer).toHaveAttribute('data-state', 'taken');
  await close.click();
  await expect(composer(page)).toBeVisible();
  await say(page, '刚才那节课的第二问是怎么想的');
  await expect(thread(page).getByText(LESSON_SEEN)).toBeVisible({ timeout: 10_000 });
});

test('§10.3 a rewritten problem never reaches the card; 「先不了」 closes the offer on the server and no new offer comes for a while', async ({ page, request }) => {
  const { sid } = await chatFromHome(page, REWRITE_TEXT);
  const offer = thread(page).getByTestId('offer-card');
  await expect(offer.getByTestId('offer-excerpt')).toHaveText(REWRITE_TEXT, { timeout: 10_000 });
  await expect(page.locator('body')).not.toContainText('a_1=5');
  await idle(page);
  await offer.getByTestId('offer-dismiss').click();
  await expect(offer).toBeHidden();
  await expect
    .poll(async () => {
      const d = (await (await request.get(`/api/sessions/${sid}`)).json()) as { messages: { kind: string; extra?: { card?: { state?: string } } }[] };
      return d.messages.find((m) => m.kind === 'offer')?.extra?.card?.state;
    })
    .toBe('dismissed');
  await say(page, REWRITE_TEXT);
  await idle(page);
  await expect(thread(page).getByTestId('offer-card')).toHaveCount(0);
  const rows = thread(page).getByTestId('tool-rows').last();
  await rows.locator('summary').click();
  // the refused call says 「没成功」 only: its summary (「先不提」) is meant for the model
  await expect(rows.locator('li[data-tool="start_lesson"]')).toHaveAttribute('data-ok', '0');
  await expect(rows.locator('li[data-tool="start_lesson"]')).toContainText('没成功');
  await expect(rows.locator('li[data-tool="start_lesson"]')).not.toContainText('先不提');
});

test('「讲成一节课」 starts the lesson at once: a lesson card, no second offer', async ({ page }) => {
  test.setTimeout(90_000);
  await chatFromHome(page, P01_TEXT);
  await expect(thread(page).getByTestId('offer-card')).toBeVisible({ timeout: 10_000 });
  await idle(page);
  await say(page, '就用这道题讲成一节课');
  const card = thread(page).getByTestId('lesson-card');
  await expect(card).toHaveCount(1, { timeout: 10_000 });
  await expect(card).toHaveAttribute('data-lesson', /^l[0-9a-f]{10}$/);
  await expect(thread(page).getByTestId('offer-card')).toHaveCount(1);
  await expect(card).toHaveAttribute('data-status', 'ready', { timeout: 60_000 });
  await card.getByTestId('start-lesson').click();
  await expect(page.getByTestId('close-lesson')).toBeVisible();
});

// ---------------------------------------------------------------- check question, ask_user

test('a check question: the answer is nowhere on the page before grading; √2/2 is graded right by code with no model call', async ({ page, request }) => {
  await chatFromHome(page, '考考我二面角');
  const quiz = thread(page).getByTestId('quiz-card');
  await expect(quiz).toBeVisible({ timeout: 10_000 });
  await expect(quiz.getByTestId('quiz-badge')).toHaveText('答案已核对');
  await idle(page);
  expect(await page.content()).not.toContain(CHECK_EXPLAIN);
  expect(await turnBodies()).not.toContain('sqrt');
  const before = await loopCalls(request);
  await quiz.getByRole('textbox', { name: '你的答案' }).fill('√2/2');
  await quiz.getByTestId('quiz-submit').click();
  await expect(quiz).toHaveAttribute('data-outcome', 'right', { timeout: 10_000 });
  await expect(quiz.getByTestId('quiz-result')).toContainText(CHECK_EXPLAIN);
  expect(await loopCalls(request)).toBe(before);
});

test('§10.4 ask_user → the question card → pick an option → the same turn goes on and finishes', async ({ page }) => {
  await chatFromHome(page, '帮我复习一下空间角');
  const ask = thread(page).getByTestId('ask-card');
  await expect(ask).toBeVisible({ timeout: 10_000 });
  await expect(composer(page)).toHaveAttribute('data-running', '1');
  await ask.getByTestId('ask-option').filter({ hasText: '线面角' }).click();
  await ask.getByTestId('ask-submit').click();
  await expect(thread(page).getByText(ASK_DONE)).toBeVisible({ timeout: 10_000 });
  await idle(page);
  await expect(ask).toHaveAttribute('data-state', 'answered');
  // one turn: the answer did not start another (counted on the requests: reading a finished event stream's body back
  // from the browser is not reliable in a long run, COPY-2)
  expect(turnStarts).toHaveLength(1);
});

// ---------------------------------------------------------------- limits, mid-turn message, cancel, reload

test('§10.5 a model that keeps calling tools is settled after the round cap: 5 calls, done budget', async ({ page, request }) => {
  const before = await loopCalls(request);
  await chatFromHome(page, '一直查下去，查到底');
  await expect(thread(page).getByText(BUDGET_FINAL)).toBeVisible({ timeout: 15_000 });
  await idle(page);
  expect(await loopCalls(request)).toBe(before + 5);
  expect(await turnBodies()).toContain('"reason":"budget"');
});

test('a message sent during the last round starts a follow-up turn that answers it', async ({ page }) => {
  await chatFromHome(page, '慢慢想一想二面角');
  await expect(composer(page)).toHaveAttribute('data-running', '1', { timeout: 10_000 });
  await say(page, '补充一句：我是高二的');
  await expect(thread(page).getByText(SLOW_TEXT)).toBeVisible({ timeout: 15_000 });
  await expect(thread(page).getByText(FOLLOW_TEXT)).toBeVisible({ timeout: 15_000 });
  await idle(page);
  await expect(thread(page).getByText('补充一句：我是高二的')).toBeVisible();
});

test('stop: the turn is cut, the text so far stays, nothing after it comes', async ({ page }) => {
  await chatFromHome(page, '讲慢一点');
  await expect(thread(page).getByText(CANCEL_FIRST)).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId('chat-stop')).toBeVisible();
  await page.getByTestId('chat-stop').click();
  await expect(thread(page).getByText('（已停止）')).toBeVisible({ timeout: 10_000 });
  await idle(page);
  await page.waitForTimeout(4_500); // the mock's slow round would have answered by now
  await expect(thread(page).getByText(CANCEL_SECOND)).toHaveCount(0);
  await expect(thread(page).getByText(CANCEL_FIRST)).toHaveCount(1);
  expect(await turnBodies()).toContain('"reason":"cut"');
});

test('§10.6 a reload in the middle of a turn picks it up: no paragraph twice, no thinking in any response', async ({ page }) => {
  await chatFromHome(page, '分两步讲');
  await expect(thread(page).getByText(RELOAD_FIRST)).toBeVisible({ timeout: 10_000 });
  await page.reload();
  await expect(thread(page).getByText(RELOAD_SECOND)).toBeVisible({ timeout: 15_000 });
  await idle(page);
  await expect(thread(page).getByText(RELOAD_FIRST)).toHaveCount(1);
  await expect(thread(page).getByText(RELOAD_SECOND)).toHaveCount(1);
});

// ---------------------------------------------------------------- §10.8 the pending poll

test('§10.8 in a session whose lesson has an unanswered check question, the paragraph that states its answer is replaced', async ({ page, request }) => {
  const lessons = (await (await request.get('/api/lessons')).json()) as string[];
  test.skip(!lessons.includes('p03-poll'), 'needs `tutor-prep p03-poll --tts silent` in the data dir');
  const s = (await (await request.post('/api/sessions', { data: { lesson_id: 'p03-poll' } })).json()) as { id: string };
  remember(s.id);
  await page.goto(`/?s=${s.id}`);
  await say(page, '较小的根是多少？');
  await expect(thread(page).getByText(POLL_LEAK_SAY)).toBeVisible({ timeout: 10_000 });
  await expect(thread(page).getByText('我们回到第一问。')).toBeVisible();
  await expect(thread(page).getByText('其余的部分照常往下讲。')).toBeVisible();
  await idle(page);
  expect(await turnBodies()).not.toContain('x_1=-1');
});

// ---------------------------------------------------------------- §10.7 guided learning (WP13-7 / WP13-9)

// The page side (topic tree, outline, mode switch, quiz card, the point mastered) is v13-learn.spec.ts; this case drives the
// same scripted rounds (scenarios_v13 M_*) through the turn API and reads the atlas ring. The library topic tree has no
// 「空间角」 node: 「直线与平面所成的角」 (math.solid.line_plane) stands in.
type Ev = { t: string; text?: string; card?: { kind: string; question_id: string; verified?: boolean; result?: { outcome: string; grader: string } } };
async function apiTurn(request: APIRequestContext, sid: string, body: Record<string, unknown>): Promise<{ events: Ev[]; raw: string }> {
  const r = await request.post(`/api/sessions/${sid}/turns`, { data: body });
  expect(r.ok(), await r.text().catch(() => '')).toBe(true);
  const raw = await r.text();
  return { events: raw.split('\n').filter((l) => l.startsWith('data:')).map((l) => JSON.parse(l.slice(5)) as Ev), raw };
}

test('§10.7 guided learning: 「线面角」 → mastery_build → outline → learn → mastery_quiz (√2/2, verified) → 「二分之根号二」 → mastery_grade ✓ → the ring changes', async ({ page, request }) => {
  const POINT = '直线与平面所成的角';
  const made = (await (await request.post('/api/mastery/topics/from-library', { data: { topic_id: 'math.solid.line_plane' } })).json()) as { session_id: string; topic: { path_id: string } };
  const sid = made.session_id;
  const pid = made.topic.path_id;
  remember(sid);
  const ring = async (): Promise<number> => {
    await page.goto('/learn');
    const r = page.locator(`[data-testid=path-card][data-path="${pid}"] [data-testid=ring]`);
    await expect(r).toBeVisible();
    return Number(await r.getAttribute('data-value'));
  };
  try {
    const plan = await apiTurn(request, sid, { text: `帮我把「${POINT}」排成一份学习大纲。`, stage: 'plan' });
    expect(plan.events.filter((e) => e.t === 'para').map((e) => e.text)).toContain(`大纲排好了：先学「${POINT}」，学会了再往下走。`);
    const outline = (await (await request.get(`/api/mastery/topics/${pid}/outline`)).json()) as { cards: { name: string; status: string }[] };
    expect(outline.cards.map((c) => c.name)).toContain(POINT);
    const before = await ring();

    // the ring counts mastered points; a procedure point needs three right answers (learner/mastery.py)
    for (let k = 0; k < 3; k++) {
      expect(before).toBe(0);
      const learn = await apiTurn(request, sid, { text: k ? `再练一道「${POINT}」。` : `开始学「${POINT}」。`, stage: 'learn' });
      const card = learn.events.find((e) => e.t === 'card' && e.card?.kind === 'quiz')!.card!;
      expect(card.verified).toBe(true);
      for (const key of ['\\frac{\\sqrt{2}}{2}', '√2/2']) expect(learn.raw).not.toContain(key); // the key stays on the server

      const graded = await apiTurn(request, sid, { quiz: { question_id: card.question_id, answer: '二分之根号二' }, stage: 'learn' });
      const result = graded.events.find((e) => e.t === 'card' && e.card?.result)!.card!.result!;
      expect(result).toMatchObject({ outcome: 'right', grader: 'judge' });
      for (const t of [plan.raw, learn.raw, graded.raw]) expect(t).not.toContain(THINK);
    }
    expect(await ring()).toBe(100);
  } finally {
    await request.delete(`/api/mastery/topics/${encodeURIComponent(pid)}`);
  }
});

// ---------------------------------------------------------------- the daily cap, then no answerer at all

test('the daily tutoring cap: a turn over it gets the fixed sentence and no model call', async ({ page, request }) => {
  await putConn(request, { price: { input: 1, output: 1 } }); // yuan / million tokens: the scripted 5 million input tokens cost 5 yuan > 3
  try {
    await chatFromHome(page, '把额度用完');
    await idle(page);
    const before = await loopCalls(request);
    await say(page, '什么是二面角');
    await expect(thread(page).getByText(CAP).first()).toBeVisible({ timeout: 10_000 });
    await idle(page);
    expect(await loopCalls(request)).toBe(before);
    expect(await turnBodies()).toContain('"reason":"cap"');
  } finally {
    await putConn(request, {});
  }
});

test('§10.9 no answerer: 先聊聊 is greyed out with the reason; in a lesson session a typed question opens the classroom', async ({ page, request }) => {
  // the role would otherwise fall back to any enabled connection's model: switch the test's connection off
  await bindAnswerer(request, false);
  await putConn(request, { enabled: false });
  const answerer = (await providers(request)).roles.find((r) => r.role === 'answerer');
  test.skip(!!answerer?.binding, 'another connection on this tutor gives the answerer a model');
  try {
    await page.goto('/');
    await page.getByRole('textbox', { name: '题目' }).fill(FAST_Q);
    await expect(page.getByTestId('route-chat')).toBeDisabled();
    await expect(page.getByTestId('route-buttons')).toContainText('先去模型设置接上一个模型');
    const lessons = (await (await request.get('/api/lessons')).json()) as string[];
    test.skip(!lessons.includes('p01'), 'needs `tutor-prep p01`');
    const s = (await (await request.post('/api/sessions', { data: { lesson_id: 'p01' } })).json()) as { id: string };
    remember(s.id);
    await page.goto(`/?s=${s.id}`);
    await expect(page.getByTestId('chat-composer')).toHaveCount(0);
    const ask = page.getByTestId('ask-composer');
    await ask.getByRole('textbox', { name: '提问' }).fill('为什么角BED是平面角');
    await ask.getByRole('button', { name: '发送' }).click();
    await expect(page.getByTestId('close-lesson')).toBeVisible({ timeout: 10_000 });
  } finally {
    await putConn(request, {});
    await bindAnswerer(request, true);
  }
});
