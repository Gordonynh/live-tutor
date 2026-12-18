// v1.3 guided learning end to end (docs/V13-ARCH.md §10 item 7, §9.2 WP13-9) in real Chrome against the real tutor and
// the protocol mock's `agent` scenario. Written by WP13-9; the guided-learning script is V13-FIX1's (scenarios_v13.py,
// mirrored by services/tutor/tests/agentic/test_e2e_mastery_mock.py).
//
//   scripts/py python -m tutor.testing.provider_mock --port 7971 --scenario cube,series,live_draw,agent
//   LT_E2E_BASE_URL=http://127.0.0.1:5373 LT_E2E_MOCK_URL=http://127.0.0.1:7971 pnpm --filter web exec playwright test v13-learn
//
// Skipped unless the tutor's settings API answers and the mock serves the `agent` scenario. What the scenario has to
// answer for guided-learning requests (system prompt with 「这一步是导学」), by a phrase in the current turn's student
// message (the constants below; the page writes the first two itself):
//   - Q_PLAN 「排成一份学习大纲」 (the plan opening): round 1 `mastery_build` with at least one module holding the point
//     「直线与平面所成的角」, round 2 a text containing PLAN_DONE;
//   - Q_LEARN 「开始学」 / 「再练一道」 (the next step's button in learn mode): round 1 `mastery_quiz` on that point, a
//     short answer √2/2 with `verify` (terminal: the card ends the turn);
//   - the quiz answer 「二分之根号二」 arrives as `TurnCreate.quiz`: round 1 `mastery_grade`, round 2 a short text. The
//     kernel grades it right (grader `judge`); the engine masters a procedure point after three right answers
//     (PRACTICE), so the test practises until then.
// Every round may carry the scenario's THINK reasoning; it must never reach the page or a turn response.
import { expect, test, type APIRequestContext, type Page, type Response } from '@playwright/test';
import { dropEvidenceSince, dropSessions, evidenceClock, remember } from './chat';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';
const MODEL = 'claude-haiku-5-5';
const THINK = 'THINK-7f3a';

// what the page sends and what the scripted tutor answers (tutor.testing.scenarios_v13, guided-learning part)
const TOPIC_SEARCH = '线面角'; // an alias of math.solid.line_plane in the library topic tree
const TOPIC_NAME = '直线与平面所成的角';
const Q_PLAN = '排成一份学习大纲';
const PLAN_OPENING = `帮我把「${TOPIC_NAME}」排成一份学习大纲。`;
const PLAN_DONE = '大纲排好了';
const Q_LEARN = '开始学';
const ANSWER = '二分之根号二';
const KEY_FORMS = ['\\frac{\\sqrt{2}}{2}', '\\frac{\\sqrt2}{2}', '√2/2'];
const PRACTICE = 3; // right answers the engine needs before a procedure point is mastered

interface RoleState {
  role: string;
  binding: Record<string, unknown> | null;
  source: string;
}

const suffix = Date.now().toString(36);
const CONN_NAME = `v13 learn ${suffix}`;
let connId = '';
let answererBefore: Record<string, unknown> | null = null;
let ready = false;
const paths: string[] = [];

async function bindAnswerer(request: APIRequestContext, on: boolean): Promise<void> {
  const r = await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: on ? { connection: connId, model: MODEL } : null }] } });
  expect(r.ok()).toBe(true);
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
  const roles = ((await (await request.get('/api/settings/providers')).json()) as { roles: RoleState[] }).roles;
  answererBefore = roles.find((r) => r.role === 'answerer' && r.source === 'settings')?.binding ?? null;
  const made = await request.post('/api/settings/connections', {
    data: { name: CONN_NAME, kind: 'anthropic', base_url: `${MOCK_FOR_TUTOR}/anthropic`, api_key: KEY, preset: 'custom_anthropic' },
  });
  expect(made.ok(), await made.text()).toBe(true);
  connId = ((await made.json()) as { id: string }).id;
  expect((await request.post(`/api/settings/connections/${connId}/detect`)).ok()).toBe(true);
  await bindAnswerer(request, true);
});

test.afterAll(async ({ request }) => {
  if (since) await dropEvidenceSince(request, since); // the graded answers of these tests
  if (!ready) return;
  for (const p of paths) await request.delete(`/api/mastery/topics/${encodeURIComponent(p)}`).catch(() => {});
  if (!connId) return;
  await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: answererBefore }] } });
  await request.delete(`/api/settings/connections/${connId}`);
});

let errors: string[] = [];
let bodies: Promise<string>[] = [];
test.beforeEach(async ({ page }) => {
  test.skip(!ready, `needs the tutor's settings API and the protocol mock with --scenario ...,agent at ${MOCK}`);
  errors = [];
  bodies = [];
  page.on('pageerror', (e) => errors.push(String(e)));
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

const composer = (page: Page) => page.getByTestId('chat-composer');
async function idle(page: Page, timeout = 20_000): Promise<void> {
  await expect(composer(page)).toHaveAttribute('data-running', '0', { timeout });
}

/** Records every text the page ever showed (a MutationObserver from the first paint), to prove the answer key never
 * appeared before grading. */
async function watchDom(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { __seen: string[] }).__seen = seen;
    new MutationObserver(() => seen.push(document.body?.innerText ?? '')).observe(document, { subtree: true, childList: true, characterData: true });
  });
}
const domSeen = (page: Page): Promise<string[]> => page.evaluate(() => (window as unknown as { __seen: string[] }).__seen.slice());

test('§10.7 pick a topic → mastery_build → outline → learn → mastery_quiz (答案已核对) → 二分之根号二 graded by the kernel → the point turns mastered', async ({ page }) => {
  await watchDom(page);
  await page.goto('/');
  await page.getByTestId('learn-entry').click();
  await expect(page).toHaveURL(/\/learn$/);
  await page.getByTestId('new-path').click();

  // the library topic tree: search by alias, pick the point
  await page.getByRole('searchbox', { name: '搜索考点' }).fill(TOPIC_SEARCH);
  await page.getByTestId('topic-node').filter({ hasText: TOPIC_NAME }).first().click();
  await expect(page.getByTestId('topic-picked')).toContainText(TOPIC_NAME);
  await page.getByTestId('start-path').click();

  // plan mode: the opening message goes out by itself, the tutor builds the outline
  await expect(page).toHaveURL(/\/learn\?path=[A-Za-z0-9_-]+&s=s[0-9a-f]{12}$/);
  const url = new URL(page.url());
  paths.push(url.searchParams.get('path')!);
  remember(url.searchParams.get('s')!);
  await expect(page.getByTestId('path-page')).toHaveAttribute('data-stage', 'plan');
  await expect(page.getByTestId('thread').getByText(PLAN_OPENING)).toBeVisible();
  expect(PLAN_OPENING).toContain(Q_PLAN);
  await expect(page.getByTestId('thread').getByText(PLAN_DONE)).toBeVisible({ timeout: 20_000 });
  await idle(page);
  const point = page.getByTestId('outline-point').filter({ hasText: TOPIC_NAME }).first();
  await expect(point).toBeVisible();
  await expect(point).not.toHaveAttribute('data-status', 'mastered');

  // learn mode, then the engine's next step
  await page.getByTestId('mode-switch').locator('[data-stage="learn"]').click();
  await expect(page.getByTestId('path-page')).toHaveAttribute('data-stage', 'learn');
  const go = page.getByTestId('next-step-go');
  await expect(go).toBeVisible();
  await go.click();
  await expect(page.getByTestId('thread').getByText(Q_LEARN, { exact: false }).first()).toBeVisible();

  // the question card: checked key, no answer on the page
  const card = page.getByTestId('quiz-card').last();
  await expect(card).toBeVisible({ timeout: 20_000 });
  await expect(card.getByTestId('quiz-badge')).toHaveText('答案已核对');
  await idle(page);
  for (const text of await domSeen(page)) for (const k of KEY_FORMS) expect(text).not.toContain(k);
  for (const b of await Promise.all(bodies)) for (const k of KEY_FORMS) expect(b).not.toContain(k);

  // answer in words: graded by the kernel, right
  await card.getByRole('textbox', { name: '你的答案' }).fill(ANSWER);
  await card.getByTestId('quiz-submit').click();
  await expect(card).toHaveAttribute('data-outcome', 'right', { timeout: 20_000 });
  await expect(card.getByTestId('quiz-result')).toContainText('按算式判分');
  await idle(page);

  // one right answer cannot master a point (learner/mastery.py caps it until three answers): practise twice more
  // through the next-step button (「再练一道」), each a new checked question, each answered in words
  await expect(point).not.toHaveAttribute('data-status', 'mastered');
  for (let k = 2; k <= PRACTICE; k++) {
    await expect(go).toBeVisible();
    await go.click();
    const next = page.getByTestId('quiz-card').nth(k - 1);
    await expect(next).toBeVisible({ timeout: 20_000 });
    await expect(next.getByTestId('quiz-badge')).toHaveText('答案已核对');
    await idle(page);
    await next.getByRole('textbox', { name: '你的答案' }).fill(ANSWER);
    await next.getByTestId('quiz-submit').click();
    await expect(next).toHaveAttribute('data-outcome', 'right', { timeout: 20_000 });
    await idle(page);
  }
  for (const text of await domSeen(page)) for (const k of KEY_FORMS) expect(text.split('按算式判分')[0]).not.toContain(k);

  // the outline is read again after the turn: the point is mastered (its colour)
  await expect(point).toHaveAttribute('data-status', 'mastered', { timeout: 10_000 });
});

test('review mode lists only what is due; a mode switched to by hand sends nothing', async ({ page, request }) => {
  test.skip(paths.length === 0, 'needs the path of the first test');
  const pid = paths[0]!;
  const due = ((await (await request.get(`/api/mastery/topics/${pid}/reviews`)).json()) as { due: { knowledge_point_id: string }[] }).due;
  let posts = 0;
  page.on('request', (r) => void (r.method() === 'POST' && /\/turns$/.test(new URL(r.url()).pathname) && (posts += 1)));
  await page.goto(`/learn?path=${pid}`);
  await expect(page.getByTestId('path-page')).toHaveAttribute('data-stage', /learn|plan/);
  await page.getByTestId('mode-switch').locator('[data-stage="review"]').click();
  await expect(page.getByTestId('path-page')).toHaveAttribute('data-stage', 'review');
  const shown = await page.getByTestId('outline-point').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.kp));
  expect(shown.sort()).toEqual(due.map((d) => d.knowledge_point_id).sort());
  if (due.length === 0) await expect(page.getByTestId('outline-empty')).toBeVisible();
  expect(posts).toBe(0);
});

// V13-UX1 (docs/handoff/V13-UX1.md): the answering tools. The scenario's V13-UX1 rows: 「考考我的理解」 makes the tutor
// write a quoted numbered list of questions (the runtime posts them as an answer form); a 「不会」 (a form item, or the
// quick reply) brings the runtime's teach seed, on which the tutor first tries a question (turned away by the teach
// gate), then teaches (TEACH) and checks with one choice card. V13-UX2: its first check asks about the example it
// just taught (A_1C → AC); the echo guard sends it back once and the card is the rewrite on a new line (correct body
// $BD$).
const Q_PROSE = '考考我的理解';
const PROSE_QS = ['什么是直线在平面内的射影', '斜线与平面所成的角怎么找', '直线与平面垂直时这个角是多少'];
const TEACH = '没关系，我们从头讲';

test('V13-UX1 prose questions arrive as an answer form; 不会 → the tutor teaches first, then checks on a card; quick replies', async ({ page, request }) => {
  const made = await request.post('/api/mastery/topics/from-library', { data: { topic_id: 'math.solid.line_plane', fresh: true } });
  expect(made.ok(), await made.text()).toBe(true);
  const { topic, session_id: sid } = (await made.json()) as { topic: { path_id: string }; session_id: string };
  paths.push(topic.path_id);
  remember(sid);
  const turns: string[] = [];
  page.on('request', (r) => void (r.method() === 'POST' && /\/turns$/.test(new URL(r.url()).pathname) && turns.push(r.postData() ?? '')));

  // plan by itself, then learning
  await page.goto(`/learn?path=${topic.path_id}&s=${sid}`);
  await expect(page.getByTestId('thread').getByText(PLAN_DONE)).toBeVisible({ timeout: 20_000 });
  await idle(page);
  await page.getByTestId('mode-switch').locator('[data-stage="learn"]').click();
  await expect(page.getByTestId('path-page')).toHaveAttribute('data-stage', 'learn');
  await expect(page.getByTestId('next-step-go')).toBeVisible();

  // the tutor writes its questions as prose: they leave the reply and arrive as a form
  await composer(page).getByRole('textbox').first().fill(Q_PROSE);
  await composer(page).getByRole('button', { name: '发送' }).click();
  const form = page.getByTestId('answer-form').last();
  await expect(form).toBeVisible({ timeout: 20_000 });
  await idle(page);
  await expect(form.getByTestId('form-item')).toHaveCount(3);
  const replyText = (await page.getByTestId('thread').innerText()).split(Q_PROSE).pop() ?? '';
  for (const q of PROSE_QS) expect(replyText.split(q).length - 1).toBe(1); // once: on the form, not in the reply too

  // 不会 on the first item, words on the second, 不确定 on the third: one message
  await form.getByTestId('form-dont_know').first().click();
  await form.getByTestId('form-input').nth(1).fill('垂线和斜线连起来');
  await form.getByTestId('form-unsure').nth(2).click();
  await form.getByTestId('form-submit').click();
  await expect(page.getByTestId('thread').getByText('我的回答：', { exact: false })).toBeVisible();
  await expect(form).toHaveAttribute('data-state', 'answered');

  // the tutor teaches first (no question before it), then one choice card on what it taught
  const check = page.getByTestId('quiz-card').last();
  await expect(check).toBeVisible({ timeout: 20_000 });
  await idle(page);
  await expect(page.getByTestId('thread').getByText(TEACH, { exact: false }).first()).toBeVisible();
  const teachBox = await page.getByTestId('thread').getByText(TEACH, { exact: false }).first().boundingBox();
  const checkBox = await check.boundingBox();
  expect(teachBox!.y).toBeLessThan(checkBox!.y);
  await expect(check.getByRole('radio')).toHaveCount(4);
  expect(JSON.parse(turns[turns.length - 1]!)).toMatchObject({ intent: 'teach', form: { answers: [{ mark: 'dont_know' }, { text: '垂线和斜线连起来' }, { mark: 'unsure' }] } });
  // the right option by its body (maths are SVG on the page): read from the stored card, which has no key
  const detail = (await (await request.get(`/api/sessions/${sid}`)).json()) as { messages: { extra?: { card?: { kind: string; options?: { label: string; body: string }[] } } }[] };
  const stored = detail.messages.map((m) => m.extra?.card).filter((c) => c?.kind === 'quiz').pop()!;
  expect(detail.messages.filter((m) => m.extra?.card?.kind === 'quiz')).toHaveLength(1); // the echo never reached the page
  const label = stored.options!.find((o) => o.body === '$BD$')!.label;
  await check.getByTestId('quiz-option').filter({ has: page.locator('.qc-letter', { hasText: label }) }).click();
  await check.getByTestId('quiz-submit').click();
  await expect(check).toHaveAttribute('data-outcome', 'right', { timeout: 20_000 });
  await idle(page);

  // quick replies under the tutor's latest message; 「不会，先讲给我听」 is a visible message with its intent
  const quick = page.getByTestId('quick-replies');
  await expect(quick.getByRole('button')).toHaveText(['不会，先讲给我听', '给个提示', '举个例子', '懂了，下一个']);
  await quick.getByRole('button', { name: '不会，先讲给我听' }).click();
  await expect(page.getByTestId('thread').getByText('不会，先讲给我听')).toBeVisible();
  await expect(page.getByTestId('quiz-card')).toHaveCount(2, { timeout: 20_000 });
  await idle(page);
  expect(JSON.parse(turns[turns.length - 1]!)).toMatchObject({ text: '不会，先讲给我听', intent: 'teach' });
  // the point was never started with 「开始学」, and no start message was sent twice
  expect(turns.filter((b) => b.includes('开始学「')).length).toBe(0);
});
