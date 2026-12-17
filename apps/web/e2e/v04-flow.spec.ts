// v0.4 end to end in real Chrome against the real tutor service and the protocol mock acting as both
// vendors (docs/V04-ARCH.md §8.3). No real key anywhere: the mock accepts only "lt-mock-key".
//
//   scripts/py python -m tutor.testing.provider_mock --port 7871 --scenario cube,series
//
// The "cube" scenario scripts the model (tutor.testing.scenarios): a new problem (not one of the six
// hand-written lessons) whose first fig and script answers are broken and repaired (v0.5: the scheme
// step between them passes at once), a grounded one-sentence live answer, and what the mock STT
// "hears" from the fake microphone. The mock may serve other scenarios too (v05-general.spec.ts).
//
// 1. With no model configured, the same problem fails with "model_not_configured" and links to /settings.
// 2. Settings: add an OpenAI-compatible and an Anthropic connection, detect, pick a model per role,
//    try the recogniser with 「录一句试试」 (fake microphone → mock STT).
//    Home: paste the problem → the lesson is written by the model, voiced by the mock TTS, played.
//    A typed question no qa branch has is answered by the model; a spoken one goes fake mic → server
//    STT (mock /audio/transcriptions) → the model.
// The test restores the tutor's settings file (roles reset, its connections deleted) when it ends.
// Skipped unless the tutor's settings API answers 200 and the mock serves the cube scenario.
// LT_E2E_MOCK_URL: the mock as the test reaches it; LT_E2E_MOCK_FROM_TUTOR: as the tutor reaches it.
import { readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { dropSessions, lessonUrl, sendProblem } from './chat';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';

// tutor.testing.scenarios (cube)
const PROBLEM = '在正方体 ABCD-A1B1C1D1 中，棱长为 2。\n求直线 A1C 与平面 ABCD 所成角的正切值。';
const TYPED_QUESTION = '为什么正切值要用AA1除以AC';
const SPOKEN_QUESTION = '正切值为什么是对边比邻边';
const LIVE_ANSWER = '正切值是对边比邻边，AA1 比 AC，结果是二分之根号二。';
const ROLES = ['lesson_writer', 'answerer', 'tts', 'stt'] as const;

/**
 * The fake microphone: WP7-A's fixture clip (fixtures/audio/ask-tingting.wav, a synthetic adult voice generated
 * locally with macOS say; 1.2 s of silence, 2.9 s of speech, 1.5 s of silence; Chrome loops it). v0.7: the
 * uplink's gate only keeps an utterance its voice detector hears as speech (sileroWorker does not take a pure
 * tone for a voice), so the old 440 Hz tone no longer stands in for a student.
 */
function fakeVoiceWav(): string {
  const file = join(tmpdir(), 'lt-e2e-v04-voice.wav');
  writeFileSync(file, readFileSync(fileURLToPath(new URL('../../../fixtures/audio/ask-tingting.wav', import.meta.url))));
  return file;
}

test.use({
  permissions: ['microphone'],
  launchOptions: {
    args: [
      '--disable-audio-output',
      '--use-fake-ui-for-media-stream',
      '--use-fake-device-for-media-stream',
      `--use-file-for-fake-audio-capture=${fakeVoiceWav()}`,
    ],
  },
});

interface RoleState {
  role: string;
  binding: { connection: string; model: string } | null;
}
interface Providers {
  connections: { id: string; name: string }[];
  roles: RoleState[];
}

const providers = async (request: APIRequestContext): Promise<Providers> =>
  (await (await request.get('/api/settings/providers')).json()) as Providers;
const mockCalls = async (request: APIRequestContext, suffix: string): Promise<number> =>
  ((await (await request.get(`${MOCK}/_mock/log`)).json()) as { path: string }[]).filter((c) => c.path.endsWith(suffix)).length;
/** The mock's chat requests, each with the prep step it belongs to (provider_mock.prep_step) and its message count. */
interface Asked {
  path: string;
  step: string | null;
  messages: number;
}
const mockPrompts = async (request: APIRequestContext): Promise<Asked[]> => (await (await request.get(`${MOCK}/_mock/prompts`)).json()) as Asked[];

let errors: string[] = [];
test.beforeEach(async ({ page, request }) => {
  const api = await request.get('/api/settings/providers').then((r) => r.status(), () => 0);
  const scenarios = await request
    .get(`${MOCK}/_mock/info`)
    .then(
      async (r) => {
        if (!r.ok()) return [];
        const info = (await r.json()) as { scenario: string | null; scenarios?: string[] };
        return info.scenarios ?? (info.scenario ? [info.scenario] : []);
      },
      () => [] as string[],
    );
  test.skip(api !== 200 || !scenarios.includes('cube'), `needs the tutor (settings API → ${api || 'no answer'}) and the protocol mock with --scenario cube at ${MOCK}`);
  errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
});
test.afterEach(() => expect(errors).toEqual([]));

async function paste(page: Page, text: string): Promise<string> {
  // the chat home makes a session; the lesson page is opened as the home page used to open it
  const s = await sendProblem(page, { text });
  await page.goto(lessonUrl(s));
  await expect(page).toHaveURL(/\?lesson=l[0-9a-f]{10}/);
  return s.lesson;
}

async function addConnection(page: Page, opts: { preset: string; name: string; url: string }): Promise<void> {
  await page.getByRole('button', { name: '＋ 添加连接' }).click();
  const form = page.getByRole('form', { name: '添加连接' });
  await form.getByLabel('服务商', { exact: true }).selectOption(opts.preset);
  await form.getByLabel('名称', { exact: true }).fill(opts.name);
  await form.getByLabel('接口地址', { exact: true }).fill(opts.url);
  await form.getByLabel('API 密钥', { exact: true }).fill(KEY);
  await form.getByRole('button', { name: '保存并探测模型' }).click();
  await expect(form).toBeHidden();
}

const role = (page: Page, r: string) => page.locator(`[data-role="${r}"]`);
const conn = (page: Page, name: string) => page.getByRole('article', { name: `连接 ${name}` });

test('with no model, a new problem says a model must be configured and links to the settings', async ({ page, request }) => {
  const writer = (await providers(request)).roles.find((r) => r.role === 'lesson_writer');
  test.skip(!!writer?.binding, 'a lesson_writer model is configured on this tutor');
  await paste(page, PROBLEM);
  await expect(page.getByTestId('failure')).toContainText('还没有接入大模型', { timeout: 20_000 });
  await page.getByRole('link', { name: '去接入大模型' }).click();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByRole('heading', { name: '模型设置' })).toBeVisible();
});

test('settings → detect → roles → a new problem is written, voiced and played; typed and spoken questions reach the model', async ({ page, request }) => {
  test.setTimeout(180_000);
  const suffix = Date.now().toString(36);
  const openaiName = `flow OpenAI ${suffix}`;
  const anthropicName = `flow Anthropic ${suffix}`;
  try {
    // ---- settings: two protocols, detection, one model per role
    await page.goto('/settings');
    await addConnection(page, { preset: 'custom', name: openaiName, url: `${MOCK_FOR_TUTOR}/openai/v1` });
    await addConnection(page, { preset: 'custom_anthropic', name: anthropicName, url: `${MOCK_FOR_TUTOR}/anthropic` });
    await expect(conn(page, openaiName).locator('tr[data-model="whisper-1"]')).toContainText('语音识别');
    await expect(conn(page, anthropicName).locator('tr[data-model="claude-opus-5-5"]')).toContainText('看图');

    await role(page, 'lesson_writer').locator('select').first().selectOption({ label: 'claude-opus-5-5' });
    await expect(page.getByTestId('role-lesson_writer-now')).toContainText('claude-opus-5-5');
    await role(page, 'answerer').locator('select').first().selectOption({ label: 'deepseek-chat' });
    await expect(page.getByTestId('role-answerer-now')).toContainText('deepseek-chat');
    await role(page, 'tts').locator('select').first().selectOption({ label: 'tts-1' });
    await role(page, 'tts').getByLabel('音色', { exact: true }).fill('alloy');
    await role(page, 'tts').getByRole('button', { name: '保存音色和语速' }).click();
    await expect(page.getByTestId('role-tts-now')).toContainText('tts-1 · alloy');
    await role(page, 'stt').locator('select').first().selectOption({ label: 'whisper-1' });
    await expect(page.getByTestId('role-stt-now')).toContainText('whisper-1');
    // 「录一句试试」: the fake microphone, cut at the end of speech, transcribed by the mock
    const sttTrialBefore = await mockCalls(request, '/audio/transcriptions');
    await role(page, 'stt').getByRole('button', { name: '录一句试试' }).click();
    await expect(role(page, 'stt').getByRole('status')).toContainText(SPOKEN_QUESTION, { timeout: 20_000 });
    expect(await mockCalls(request, '/audio/transcriptions')).toBe(sttTrialBefore + 1);
    expect(await page.content()).not.toContain(KEY);

    // ---- a new problem: written by the model (with repair rounds), voiced by the mock TTS
    const askedBefore = (await mockPrompts(request)).length;
    const speechBefore = await mockCalls(request, '/audio/speech');
    const lessonId = await paste(page, PROBLEM);
    await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true, null, { timeout: 90_000 });
    // v0.6 (§3.5): the page starts playing at the first stanza.ready, while the rest is still prepared
    await expect
      .poll(async () => ((await (await request.get(`/api/lessons/${lessonId}`)).json()) as { status: string }).status, { timeout: 60_000 })
      .toBe('ready');
    const state = (await (await request.get(`/api/lessons/${lessonId}`)).json()) as {
      status: string;
      model: string | null;
      lesson: { stanzas: { id: string; utts: { audio: string | null }[] }[] };
    };
    expect(state.status).toBe('ready');
    expect(state.model).toMatch(/:claude-opus-5-5$/);
    const utts = state.lesson.stanzas.flatMap((s) => s.utts);
    expect(utts.length).toBeGreaterThan(3);
    expect(utts.every((u) => u.audio?.startsWith('audio/'))).toBe(true);
    // The calls follow the prep pipeline, counted per step from the mock's log rather than as one total. Since
    // 2154fdb (2026-12-12) the default engine is the prep harness (docs/PREP-HARNESS.md): one request per stanza and
    // one for the qa branches instead of one script request; with a task model of its own (here claude-haiku-5-5 on
    // the same connection) step A reads the problem (fa3382d) and step F reviews each pushed stanza (d41ec14).
    const asked = (await mockPrompts(request)).slice(askedBefore);
    const of = (step: string, repair?: boolean): number =>
      asked.filter((a) => a.step === step && (repair === undefined || (a.messages > 1) === repair)).length;
    const written = state.lesson.stanzas.filter((s) => s.id !== 'b0').length; // b0, the reading stanza, is not asked
    expect(asked.every((a) => a.path.endsWith('/anthropic/v1/messages'))).toBe(true);
    expect(asked.filter((a) => a.step === null)).toEqual([]); // every call is a prep step
    expect(of('fig', false)).toBe(1);
    expect(of('fig', true)).toBeGreaterThanOrEqual(1); // the cube scenario's first model layer is broken on purpose
    expect(of('scheme')).toBe(1);
    expect(of('stanza', false)).toBe(written); // one request per stanza
    expect(of('stanza', true)).toBeGreaterThanOrEqual(1); // and the scenario's broken stanza is repaired
    expect(of('qa')).toBe(1);
    expect(of('analyze')).toBeLessThanOrEqual(2); // a draft and at most one repair (no card is fine)
    expect([0, written]).toContain(of('review')); // one per stanza when a task model is bound
    expect(asked.length).toBe(of('analyze') + of('fig') + of('scheme') + of('stanza') + of('qa') + of('review'));
    expect(await mockCalls(request, '/audio/speech')).toBeGreaterThanOrEqual(speechBefore + utts.length);

    // v0.6 (§3.5): a lesson that started at its first stanza.ready is already playing
    if ((await page.getByTestId('status').textContent()) !== '讲解中') await page.getByTestId('play').click();
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    await expect(page.getByTestId('caption')).toContainText('先看题目', { timeout: 15_000 });

    // ---- a typed question no qa branch has: answered by the answerer model (streamed chat)
    const chatsBefore = await mockCalls(request, '/chat/completions');
    await page.getByLabel('提问').fill(TYPED_QUESTION);
    await page.getByLabel('提问').press('Enter');
    await expect(page.locator('.msg.tutor').last()).toHaveText(LIVE_ANSWER, { timeout: 30_000 });
    expect(await mockCalls(request, '/chat/completions')).toBeGreaterThan(chatsBefore);

    // ---- a spoken question: fake microphone → server STT (mock) → the model. v0.7: the page streams
    // (utter.open + PCM) and the tutor uses the realtime transcription session of the same connection;
    // a whole utterance (utter + WAV → /audio/transcriptions) is the fallback. Either reaches the mock.
    const heardBy = async (): Promise<number> => (await mockCalls(request, '/audio/transcriptions')) + (await mockCalls(request, '/realtime'));
    const sttBefore = await heardBy();
    const tutorBefore = await page.locator('.msg.tutor').count();
    await expect(page.getByTestId('interrupt')).toBeEnabled();
    await page.getByTestId('interrupt').click();
    await expect(page.locator('.msg.me').last()).toContainText(SPOKEN_QUESTION, { timeout: 30_000 });
    await expect.poll(() => page.locator('.msg.tutor').count(), { timeout: 30_000 }).toBeGreaterThan(tutorBefore);
    await expect(page.locator('.msg.tutor').last()).toHaveText(LIVE_ANSWER);
    expect(await heardBy()).toBeGreaterThan(sttBefore);
    await page.screenshot({ path: test.info().outputPath('v04-flow.png'), fullPage: true });
  } finally {
    // leave the tutor's settings file as it was
    await request.put('/api/settings/roles', { data: { assign: ROLES.map((r) => ({ role: r, binding: null })) } });
    for (const c of (await providers(request)).connections.filter((x) => x.name.endsWith(suffix))) {
      await request.delete(`/api/settings/connections/${c.id}`);
    }
  }
});

test.afterEach(({ request }) => dropSessions(request));
