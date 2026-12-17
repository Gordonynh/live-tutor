// v1.4 practice sets end to end (docs/V14-ARCH.md §10, WP14-5) in real Chrome against the real tutor and the protocol
// mock, whose `practice` scenario (services/tutor/tutor/testing/scenarios_v14.py) answers the question pipeline's
// requests by their fixed phrases (explore, plan, one question, repair, follow-up), chained before the v1.3 `agent`
// scenario (the chat and guided-learning loops). No real key: the mock accepts only "lt-mock-key". The answerer is a
// thinking Anthropic model on the mock (claude-haiku-5-5), so every round also carries a signed thinking block whose
// text must never reach the page or a network response.
//
//   scripts/py python -m tutor.testing.provider_mock --port 7971 --scenario cube,series,live_draw,agent,practice
//
// Run it on a stack of its own (docs/DEVELOPMENT.md, 「另起一套自己的栈」): a temporary LT_DATA_DIR, tutor / ingest / Vite
// on other ports, and
//   LT_E2E_BASE_URL=http://127.0.0.1:5373 LT_E2E_MOCK_URL=http://127.0.0.1:7971 LT_E2E_DATA_DIR=<that LT_DATA_DIR> \
//     pnpm --filter web exec playwright test v14-practice
// LT_E2E_DATA_DIR lets the mimic case mark one question of its seeded paper as having a figure (a pasted paper has
// none; the case is skipped without it). The spec adds its own connection, binds the answerer to it and puts both
// back when it ends; the generated papers, the seeded paper, the sessions and the evidence it made are deleted
// afterwards, so a second run on the same data dir does not meet its own questions as near duplicates.
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Locator, type Page, type Response } from '@playwright/test';
import { dropEvidenceSince, dropSessions, evidenceClock, remember } from './chat';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const DATA_DIR = process.env.LT_E2E_DATA_DIR ?? '';
const KEY = 'lt-mock-key';
const MODEL = 'claude-haiku-5-5';

// tutor.testing.scenarios_v14 / scenarios_v13 (what the scripted model says)
const THINK = 'THINK-7f3a';
const PREFACE = '好的，这组题练等差数列，侧重通项和求和。现在开始出这组题。';
const A1 = '前 9 项和';
const A2 = '则公差';
const A3 = '第 10 项';
// maths are typeset as SVG: match the plain words of a stem
const B1 = '已知等比数列';
const B2 = '则公比';
const B3 = '前 4 项和';
const D1 = '____';
const D2 = '等于多少';
const S1 = '自然数';
const EXPL = /EXPL-[A-Z]\d?/;
const FOLLOW_FIRST = '先回到题目给的条件：首项和公差都已经知道了。';
const FOLLOW_LEAK = '所以答案选 C';
const FOLLOW_LAST = '你先自己把通项公式代进去算一遍。';
const FOLLOW_GRADED = '你已经交了答案，我们对照参考答案再看一遍每一步。';
const KEY_LEAK_SAY = '这道题先自己做，交了答案我们再细说。';
const CHAT_TRIGGER = '出两道数列递推的题';
const M_POINT = '直线与平面所成的角';
const SEED_PAPER = [
  '数列练习',
  '1. 等差数列 $\\{a_n\\}$ 中，$a_2=4$，$a_6=12$，求公差 $d$ 的值。',
  '2. 如图，在长方体 $ABCD-A_1B_1C_1D_1$ 中，$AB=2$，$AA_1=3$，求异面直线所成角的余弦值。',
  '3. 等比数列 $\\{b_n\\}$ 中，$b_1=3$，公比 $q=2$，求第 5 项 $b_5$ 的值。',
].join('\n');

interface RoleState {
  role: string;
  binding: Record<string, unknown> | null;
  source: string;
}
interface Providers {
  connections: { id: string; name: string }[];
  roles: RoleState[];
}
interface PromptInfo {
  path: string;
  practice: { stage: string; graded?: boolean; key?: boolean } | null;
}

const providers = async (request: APIRequestContext): Promise<Providers> => (await (await request.get('/api/settings/providers')).json()) as Providers;
const prompts = async (request: APIRequestContext): Promise<PromptInfo[]> => (await (await request.get(`${MOCK}/_mock/prompts`)).json()) as PromptInfo[];
const modelCalls = async (request: APIRequestContext): Promise<number> => (await prompts(request)).length;
/** Pipeline requests since `from` (an index into the mock's request list), by stage. */
async function stagesSince(request: APIRequestContext, from: number): Promise<Record<string, number>> {
  const out: Record<string, number> = {};
  for (const p of (await prompts(request)).slice(from)) if (p.practice) out[p.practice.stage] = (out[p.practice.stage] ?? 0) + 1;
  return out;
}

const suffix = Date.now().toString(36);
const CONN_NAME = `v14 practice ${suffix}`;
let connId = '';
let answererBefore: Record<string, unknown> | null = null;
let ready = false;
let genBefore = new Set<string>();
const seededPapers: string[] = [];

async function bindAnswerer(request: APIRequestContext, on: boolean): Promise<void> {
  const r = await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: on ? { connection: connId, model: MODEL } : null }] } });
  expect(r.ok()).toBe(true);
}

async function putConn(request: APIRequestContext, enabled: boolean): Promise<void> {
  const body = { name: CONN_NAME, kind: 'anthropic', base_url: `${MOCK_FOR_TUTOR}/anthropic`, preset: 'custom_anthropic', models: [], enabled };
  const r = await request.put(`/api/settings/connections/${connId}`, { data: body });
  expect(r.ok(), await r.text()).toBe(true);
}

async function genPapers(request: APIRequestContext): Promise<string[]> {
  const r = await request.get('/api/library/papers?source=gen&limit=200');
  return r.ok() ? ((await r.json()) as { items: { id: string }[] }).items.map((p) => p.id) : [];
}

test.describe.configure({ mode: 'serial' });

let since = 0;
test.beforeAll(async ({ request }) => {
  since = evidenceClock();
  const api = await request.get('/api/settings/providers').then((r) => r.status(), () => 0);
  const scenarios = await request
    .get(`${MOCK}/_mock/info`)
    .then(async (r) => (r.ok() ? (((await r.json()) as { scenarios?: string[] }).scenarios ?? []) : []), () => [] as string[]);
  ready = api === 200 && scenarios.includes('practice') && scenarios.includes('agent');
  if (!ready) return;
  genBefore = new Set(await genPapers(request));
  answererBefore = (await providers(request)).roles.find((r) => r.role === 'answerer' && r.source === 'settings')?.binding ?? null;
  const made = await request.post('/api/settings/connections', {
    data: { name: CONN_NAME, kind: 'anthropic', base_url: `${MOCK_FOR_TUTOR}/anthropic`, api_key: KEY, preset: 'custom_anthropic' },
  });
  expect(made.ok(), await made.text()).toBe(true);
  connId = ((await made.json()) as { id: string }).id;
  expect((await request.post(`/api/settings/connections/${connId}/detect`)).ok()).toBe(true);
  await bindAnswerer(request, true);
});

test.afterAll(async ({ request }) => {
  if (!ready) return;
  await dropSessions(request);
  for (const id of await genPapers(request)) if (!genBefore.has(id)) await request.delete(`/api/library/papers/${id}`);
  for (const id of seededPapers.splice(0)) await request.delete(`/api/library/papers/${id}`);
  if (since) await dropEvidenceSince(request, since);
  if (!connId) return;
  await request.put('/api/settings/roles', { data: { assign: [{ role: 'answerer', binding: answererBefore }] } });
  await request.delete(`/api/settings/connections/${connId}`);
});

let errors: string[] = [];
let bodies: Promise<string>[] = [];
test.beforeEach(async ({ page }) => {
  test.skip(!ready, `needs the tutor's settings API and the protocol mock with --scenario ...,agent,practice at ${MOCK}`);
  errors = [];
  bodies = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  // every tutor API response the page gets (turn streams, read-ons, threads, library): the thinking text never
  page.on('response', (r: Response) => {
    // not the event streams that never end (library, prep); a body still open after a few seconds reads as empty
    if (/\/api\//.test(r.url()) && !/\/events(\?|$)/.test(r.url()))
      bodies.push(Promise.race([r.text().catch(() => ''), new Promise<string>((ok) => setTimeout(() => ok(''), 5_000))]));
  });
});
test.afterEach(async ({ page }) => {
  if (!ready) return;
  expect(errors).toEqual([]);
  for (const b of await Promise.all(bodies)) expect(b).not.toContain(THINK);
  expect(await page.content()).not.toContain(THINK);
});

// ---------------------------------------------------------------- helpers

const thread = (page: Page) => page.getByTestId('thread');
const composer = (page: Page) => page.getByTestId('chat-composer');
const cardsOf = (page: Page) => thread(page).locator('[data-testid=quiz-card][data-kind=practice]');
const cardN = (page: Page, n: number) => thread(page).locator(`[data-testid=quiz-card][data-kind=practice][data-index="${n}"]`);

async function idle(page: Page, timeout = 30_000): Promise<void> {
  await expect(composer(page)).toHaveAttribute('data-running', '0', { timeout });
}

async function allBodies(): Promise<string> {
  return (await Promise.all(bodies)).join('\n');
}

/** The library's 「出一组题」 dialog with a topic: starts the set and lands in its practice session; returns its id. */
async function startTopic(page: Page, topic: string, count: number): Promise<{ sid: string; startedAt: number }> {
  await page.goto('/library');
  await page.getByTestId('practice-open').click();
  const dialog = page.getByTestId('practice-dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByTestId('pd-topic').fill(topic);
  await dialog.getByTestId('pd-count').fill(String(count));
  const startedAt = Date.now();
  await dialog.getByTestId('pd-start').click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/, { timeout: 15_000 });
  const sid = new URL(page.url()).searchParams.get('s')!;
  remember(sid);
  return { sid, startedAt };
}

async function answerChoice(card: Locator, letter: string): Promise<void> {
  await card.getByTestId('quiz-option').filter({ hasText: new RegExp(`^${letter}`) }).click();
  await card.getByTestId('quiz-submit').click();
}

async function answerText(card: Locator, text: string): Promise<void> {
  await card.getByRole('textbox', { name: '你的答案' }).fill(text);
  await card.getByTestId('quiz-submit').click();
}

async function followup(page: Page, card: Locator, text: string): Promise<void> {
  await card.getByTestId('quiz-followup').click();
  const box = card.getByTestId('quiz-followup-box');
  await box.getByRole('textbox', { name: '问这道题' }).fill(text);
  await box.getByTestId('quiz-followup-send').click();
}

type Ev = { t: string; text?: string; card?: { kind: string; question_id: string; prompt?: string; library_question_id?: number; result?: { outcome: string; grader: string } } };
async function apiTurn(request: APIRequestContext, sid: string, body: Record<string, unknown>): Promise<{ events: Ev[]; raw: string }> {
  const r = await request.post(`/api/sessions/${sid}/turns`, { data: body });
  expect(r.ok(), await r.text().catch(() => '')).toBe(true);
  const raw = await r.text();
  return { events: raw.split('\n').filter((l) => l.startsWith('data:')).map((l) => JSON.parse(l.slice(5)) as Ev), raw };
}

interface Msg {
  kind: string;
  extra?: { card?: { kind: string; question_id?: string; prompt?: string; library_question_id?: number; paper_id?: string; result?: unknown } };
}
async function sessionCards(request: APIRequestContext, sid: string): Promise<NonNullable<NonNullable<Msg['extra']>['card']>[]> {
  const d = (await (await request.get(`/api/sessions/${sid}`)).json()) as { messages: Msg[] };
  return d.messages.map((m) => m.extra?.card).filter((c): c is NonNullable<typeof c> => !!c);
}

// what the serial cases hand on
let setA = { sid: '', libIds: [] as number[] };

// ---------------------------------------------------------------- §10.1–§10.4 one set from the library

test('§10.1–§10.4 「出一组题」 等差数列 × 3 → tool row, preface within 2 s, plan, 3 cards with 「第 i/3 题」, a repair, the set card; no answer before grading; choice ✓ and 「二分之一」 ✓ by the kernel; follow-up before grading is guarded, after it carries the key', async ({ page, request }) => {
  test.setTimeout(90_000);
  const from = await modelCalls(request);
  const { sid, startedAt } = await startTopic(page, '等差数列', 3);
  await expect(thread(page).getByText(PREFACE)).toBeVisible({ timeout: 10_000 });
  const prefaceMs = Date.now() - startedAt;
  expect(prefaceMs, `preface after ${prefaceMs} ms`).toBeLessThan(2_000);
  await expect(cardsOf(page)).toHaveCount(3, { timeout: 20_000 });
  await idle(page);
  for (const n of [1, 2, 3]) await expect(cardN(page, n).getByTestId('quiz-index')).toHaveText(`${n}/3`);
  await expect(cardN(page, 1)).toContainText(A1);
  await expect(cardN(page, 2)).toContainText(A2);
  await expect(cardN(page, 3)).toContainText(A3);
  const set = thread(page).getByTestId('practice-set');
  await expect(set).toHaveAttribute('data-completed', '3');
  await expect(set).toContainText('已存进题库');
  await expect(set.getByTestId('practice-set-counts')).toHaveCount(0); // all came out
  // the explore loop's tool row opens
  const rows = thread(page).getByTestId('tool-rows').first();
  await rows.locator('summary').click();
  await expect(rows.locator('li[data-tool="library_questions"]')).toBeVisible();
  // explore 2 + plan 1 + 3 questions + 1 repair (question 3's first JSON had no options)
  expect(await stagesSince(request, from)).toEqual({ explore: 2, plan: 1, question: 3, repair: 1 });

  // §10.2 no answer anywhere before grading: not in a response, not in the page
  expect(await allBodies()).not.toMatch(EXPL);
  expect(await page.content()).not.toMatch(EXPL);
  await expect(cardN(page, 2).getByTestId('quiz-badge')).toHaveText('答案已核对');

  // §10.4 follow-up on question 3 before answering: the paragraph naming the answer is replaced
  const before = await modelCalls(request);
  await followup(page, cardN(page, 3), '这道题怎么想？');
  await expect(thread(page).getByText(KEY_LEAK_SAY)).toBeVisible({ timeout: 10_000 });
  await expect(thread(page).getByText(FOLLOW_FIRST)).toBeVisible();
  await expect(thread(page).getByText(FOLLOW_LAST)).toBeVisible();
  await idle(page);
  expect(await page.content()).not.toContain(FOLLOW_LEAK);
  expect(await allBodies()).not.toContain(FOLLOW_LEAK);
  let asked = (await prompts(request)).slice(before).filter((p) => p.practice?.stage === 'followup');
  expect(asked.map((p) => p.practice)).toEqual([{ stage: 'followup', graded: false, key: false }]);

  // grading by code, no model call; the graded card shows the explanation
  const calls = await modelCalls(request);
  await answerChoice(cardN(page, 1), 'B');
  await expect(cardN(page, 1)).toHaveAttribute('data-outcome', 'right', { timeout: 10_000 });
  await expect(cardN(page, 1).getByTestId('quiz-result')).toContainText('EXPL-A1');
  await idle(page);
  await answerText(cardN(page, 2), '二分之一');
  await expect(cardN(page, 2)).toHaveAttribute('data-outcome', 'right', { timeout: 10_000 });
  await expect(cardN(page, 2).getByTestId('quiz-result')).toContainText('判分：内核');
  await idle(page);
  await answerChoice(cardN(page, 3), 'C');
  await expect(cardN(page, 3)).toHaveAttribute('data-outcome', 'right', { timeout: 10_000 });
  await idle(page);
  expect(await modelCalls(request)).toBe(calls);

  // follow-up after grading: the request carries the reference answer
  await followup(page, cardN(page, 3), '再讲讲');
  await expect(thread(page).getByText(FOLLOW_GRADED)).toBeVisible({ timeout: 10_000 });
  await idle(page);
  asked = (await prompts(request)).slice(calls).filter((p) => p.practice?.stage === 'followup');
  expect(asked.map((p) => p.practice)).toEqual([{ stage: 'followup', graded: true, key: true }]);

  const stored = (await sessionCards(request, sid)).filter((c) => c.kind === 'practice');
  setA = { sid, libIds: stored.map((c) => c.library_question_id ?? 0) };
  expect(setA.libIds.every((id) => id > 0)).toBe(true);
});

test('§10.3 a question whose verify fails twice does not come out: 2 cards, 「出成 2 / 3」', async ({ page, request }) => {
  const from = await modelCalls(request);
  await startTopic(page, '等比数列', 3);
  await expect(thread(page).getByTestId('practice-set')).toBeVisible({ timeout: 20_000 });
  await idle(page);
  await expect(cardsOf(page)).toHaveCount(2);
  await expect(cardN(page, 1)).toContainText(B1);
  await expect(cardN(page, 2)).toContainText(B2);
  await expect(thread(page)).not.toContainText(B3);
  await expect(thread(page).getByTestId('practice-set-counts')).toHaveText('出成 2 / 3');
  expect(await stagesSince(request, from)).toMatchObject({ question: 3, repair: 1 });
  expect(await allBodies()).not.toMatch(EXPL);
});

// ---------------------------------------------------------------- §10.5 the library: filter, answers, 「做这道题」

test('§10.5 「生成」 filter shows the stored questions (not the dropped one); answered ones show their key, others 「做过以后显示」; 「做这道题」 opens a card with no model call', async ({ page, request }) => {
  await page.goto('/library?gen=1');
  const list = page.getByTestId('question-row');
  await expect(list.filter({ hasText: A1 })).toHaveCount(1, { timeout: 10_000 });
  for (const t of [A2, A3, B1, B2]) await expect(list.filter({ hasText: t })).toHaveCount(1);
  await expect(list.filter({ hasText: B3 })).toHaveCount(0);
  await expect(list.filter({ hasText: A1 }).getByTestId('q-generated')).toBeVisible();
  await expect(page.getByTestId('f-source')).toHaveValue('gen');

  // answered in §10.1: the key and the explanation
  await list.filter({ hasText: A2 }).getByTestId('q-detail').click();
  const drawer = page.getByTestId('question-drawer');
  await expect(drawer.getByTestId('gen-answer-text')).toContainText('EXPL-A2', { timeout: 10_000 });
  // not answered yet: 「做过以后显示」, then 「做这道题」
  await drawer.getByTestId('drawer-close').click();
  await list.filter({ hasText: B1 }).getByTestId('q-detail').click();
  await expect(drawer.getByTestId('gen-answer-later')).toBeVisible({ timeout: 10_000 });
  expect(await page.content()).not.toContain('EXPL-B1');
  const calls = await modelCalls(request);
  await drawer.getByTestId('gen-do').click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/, { timeout: 15_000 });
  remember(new URL(page.url()).searchParams.get('s')!);
  await expect(cardsOf(page)).toHaveCount(1, { timeout: 10_000 });
  await expect(cardsOf(page).first()).toContainText(B1);
  await idle(page);
  await answerChoice(cardsOf(page).first(), 'A');
  await expect(cardsOf(page).first()).toHaveAttribute('data-outcome', 'right', { timeout: 10_000 });
  expect(await modelCalls(request)).toBe(calls);
});

// ---------------------------------------------------------------- §10.6 mimic a paper

test('§10.6 「仿这份卷出题」 on a pasted paper with one figure question: no explore or plan, 2 questions, 「跳过 1 道有图的题」', async ({ page, request }) => {
  test.skip(!DATA_DIR, 'needs LT_E2E_DATA_DIR (the stack\'s LT_DATA_DIR) to mark the seeded paper\'s figure question');
  const b = (await (await request.post('/api/library/imports', { data: { options: {} } })).json()) as { id: string };
  expect((await request.post(`/api/library/imports/${b.id}/text`, { data: { text: SEED_PAPER, title: `数列练习 ${suffix}` } })).ok()).toBe(true);
  expect((await request.post(`/api/library/imports/${b.id}/start`)).ok()).toBe(true);
  let pid = '';
  await expect
    .poll(async () => {
      const list = (await (await request.get('/api/library/papers?source=text&limit=200')).json()) as { items: { id: string; title: string; status: string }[] };
      const p = list.items.find((x) => x.title === `数列练习 ${suffix}`);
      pid = p?.id ?? '';
      return p?.status;
    }, { timeout: 20_000 })
    .toBe('ready');
  seededPapers.push(pid);
  const detail = (await (await request.get(`/api/library/papers/${pid}`)).json()) as { questions: { id: number; label: string }[] };
  expect(detail.questions).toHaveLength(3);
  const figure = detail.questions[1].id;
  execFileSync(`${ROOT}scripts/py`, ['python', '-c', 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute("UPDATE questions SET has_figure=1 WHERE id=?", (int(sys.argv[2]),)); c.commit()', `${DATA_DIR}/library.db`, String(figure)], { cwd: ROOT });

  const from = await modelCalls(request);
  await page.goto(`/library/${pid}`);
  await page.getByTestId('practice-paper').click();
  const dialog = page.getByTestId('practice-dialog');
  await expect(dialog.getByTestId('pd-mimic')).toBeVisible();
  await dialog.getByTestId('pd-start').click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/, { timeout: 15_000 });
  remember(new URL(page.url()).searchParams.get('s')!);
  const set = thread(page).getByTestId('practice-set');
  await expect(set).toBeVisible({ timeout: 20_000 });
  await idle(page);
  await expect(cardsOf(page)).toHaveCount(2);
  await expect(set).toContainText('跳过 1 道有图的题');
  const stages = await stagesSince(request, from);
  expect(stages).toEqual({ question: 2 });
});

// ---------------------------------------------------------------- §10.7 the chat tool

test('§10.7 a chat session: 「出两道数列递推的题」 → practice_questions(count=2) → two cards and the set card in the same turn', async ({ page, request }) => {
  const from = await modelCalls(request);
  await page.goto('/');
  await page.getByRole('textbox', { name: '题目' }).fill(CHAT_TRIGGER);
  const routes = page.getByTestId('route-buttons');
  if ((await routes.getAttribute('data-route')) !== 'chat') await page.getByTestId('route-chat').click();
  await page.getByTestId('problem-composer').getByRole('button', { name: '发送' }).click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/);
  remember(new URL(page.url()).searchParams.get('s')!);
  await expect(thread(page).getByTestId('practice-set')).toBeVisible({ timeout: 20_000 });
  await idle(page);
  await expect(cardsOf(page)).toHaveCount(2);
  await expect(cardN(page, 1)).toContainText(D1);
  await expect(cardN(page, 2)).toContainText(D2);
  expect(await stagesSince(request, from)).toEqual({ plan: 1, question: 2 });
  const body = await allBodies();
  expect((body.match(/"t":"turn"/g) ?? []).length).toBe(1);
  expect(body).not.toMatch(EXPL);
});

// ---------------------------------------------------------------- §10.8 guided learning on a library question

test('§10.8 guided learning: mastery_quiz(library_question_id) with a wrong expected_answer → graded right by the library key', async ({ request }) => {
  expect(setA.libIds).toHaveLength(3);
  const lid = setA.libIds[1]; // 1/2, graded by the kernel
  const made = (await (await request.post('/api/mastery/topics/from-library', { data: { topic_id: 'math.solid.line_plane' } })).json()) as { session_id: string; topic: { path_id: string } };
  remember(made.session_id);
  try {
    const plan = await apiTurn(request, made.session_id, { text: `帮我把「${M_POINT}」排成一份学习大纲。`, stage: 'plan' });
    expect(plan.events.at(-1)?.t).toBe('done');
    const quiz = await apiTurn(request, made.session_id, { text: `用题库第 ${lid} 题考我「${M_POINT}」。`, stage: 'learn' });
    const card = quiz.events.find((e) => e.t === 'card' && e.card?.kind === 'quiz')!.card!;
    expect(card.prompt).toContain(A2);
    expect(card.library_question_id).toBe(lid);
    expect(quiz.raw).not.toContain('MODEL-STEM');
    const graded = await apiTurn(request, made.session_id, { quiz: { question_id: card.question_id, answer: '二分之一' }, stage: 'learn' });
    const result = graded.events.find((e) => e.t === 'card' && e.card?.result)!.card!.result!;
    expect(result).toMatchObject({ outcome: 'right', grader: 'judge' });
    for (const t of [plan.raw, quiz.raw, graded.raw]) expect(t).not.toContain(THINK);
  } finally {
    await request.delete(`/api/mastery/topics/${encodeURIComponent(made.topic.path_id)}`);
  }
});

// ---------------------------------------------------------------- §10.9 reload, cancel

test('§10.9 a reload in the middle of a set reads it on: every card once; stop mid-set keeps the shown question in the thread and the library', async ({ page, request }) => {
  test.setTimeout(90_000);
  const { sid } = await startTopic(page, '数列求和', 3);
  await expect(cardN(page, 1)).toBeVisible({ timeout: 15_000 });
  await expect(cardN(page, 1)).toContainText(S1);
  await page.reload();
  await expect(thread(page).getByTestId('practice-set')).toBeVisible({ timeout: 30_000 });
  await idle(page);
  await expect(cardsOf(page)).toHaveCount(3);
  for (const n of [1, 2, 3]) await expect(cardN(page, n)).toHaveCount(1);
  expect((await sessionCards(request, sid)).filter((c) => c.kind === 'practice')).toHaveLength(3);

  // stop while question 2 is being written: question 1 stays, in the thread and in the library
  const second = await startTopic(page, '数列的应用', 3);
  await expect(cardN(page, 1)).toBeVisible({ timeout: 15_000 });
  await page.getByTestId('chat-stop').click();
  await expect(thread(page).getByText('（已停止）')).toBeVisible({ timeout: 10_000 });
  await idle(page);
  await page.waitForTimeout(3_500); // the mock's slow question would have answered by now
  await expect(cardsOf(page)).toHaveCount(1);
  const kept = (await sessionCards(request, second.sid)).filter((c) => c.kind === 'practice');
  expect(kept).toHaveLength(1);
  const lid = kept[0].library_question_id;
  expect(lid).toBeTruthy();
  const q = await request.get(`/api/library/questions/${lid}`);
  expect(q.ok()).toBe(true);
});

// ---------------------------------------------------------------- §10.10 no answerer

test('§10.10 no answerer: 「出一组题」 is greyed out; 「做这道题」 still works', async ({ page, request }) => {
  await bindAnswerer(request, false);
  await putConn(request, false);
  const answerer = (await providers(request)).roles.find((r) => r.role === 'answerer');
  test.skip(!!answerer?.binding, 'another connection on this tutor gives the answerer a model');
  try {
    await page.goto('/library');
    await expect(page.getByTestId('practice-open')).toBeDisabled();
    await page.goto('/library?gen=1');
    const row = page.getByTestId('question-row').filter({ hasText: B2 });
    await row.getByTestId('q-detail').click();
    const drawer = page.getByTestId('question-drawer');
    await expect(drawer.getByTestId('gen-do')).toBeEnabled({ timeout: 10_000 });
    const calls = await modelCalls(request);
    await drawer.getByTestId('gen-do').click();
    await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/, { timeout: 15_000 });
    remember(new URL(page.url()).searchParams.get('s')!);
    await expect(cardsOf(page)).toHaveCount(1, { timeout: 15_000 });
    await expect(cardsOf(page).first()).toContainText(B2);
    expect(await modelCalls(request)).toBe(calls);
  } finally {
    await putConn(request, true);
    await bindAnswerer(request, true);
  }
});
