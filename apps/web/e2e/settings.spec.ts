// /settings in Chrome (docs/V04-ARCH.md §6.2, §8.3).
//
// 1. "stand-in API": /api/settings/* is answered inside the test by src/settings/fakeServer.ts (the
//    contract's masking and capability rules, detection shaped like the protocol mock). Needs only the
//    web server, so it runs on every `pnpm test:e2e`.
// 2. "tutor + protocol mock": the real settings routes of the tutor service, with the protocol mock
//    (`scripts/py python -m tutor.testing.provider_mock --port 7871`) as the vendor. Skipped unless the
//    tutor answers GET /api/settings/providers with 200 (it is 501 until the providers package lands)
//    and the mock answers. LT_E2E_MOCK_URL points at a mock on another port; LT_E2E_MOCK_FROM_TUTOR is
//    the same mock as the tutor reaches it (default: the same URL).
// No real key anywhere: the mock accepts only "lt-mock-key".
import { expect, test, type Page, type Route } from '@playwright/test';
import { fakeState, handle, MOCK_KEY, type FakeState } from '../src/settings/fakeServer';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');

let errors: string[] = [];
test.beforeEach(({ page }) => {
  errors = [];
  page.on('console', (m) => m.type() === 'error' && !/Failed to load resource/.test(m.text()) && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
});
test.afterEach(() => expect(errors).toEqual([]));

async function standIn(page: Page): Promise<FakeState> {
  const state = fakeState();
  await page.route(/\/api\/settings\//, async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const ct = req.headers()['content-type'] ?? '';
    const body = ct.includes('application/json') ? req.postDataJSON() : null;
    const res = await handle(state, req.method(), url.pathname.slice('/api/settings'.length) + url.search, body);
    await route.fulfill({ status: res.status, headers: Object.fromEntries(res.headers), body: Buffer.from(await res.arrayBuffer()) });
  });
  return state;
}

async function addConnection(page: Page, opts: { preset: string; name: string; url: string; key: string }): Promise<void> {
  await page.getByRole('button', { name: '＋ 添加连接' }).click();
  const form = page.getByRole('form', { name: '添加连接' });
  await form.getByLabel('服务商', { exact: true }).selectOption(opts.preset);
  await form.getByLabel('名称', { exact: true }).fill(opts.name);
  await form.getByLabel('接口地址', { exact: true }).fill(opts.url);
  await form.getByLabel('API 密钥', { exact: true }).fill(opts.key);
  await form.getByRole('button', { name: '保存并查模型' }).click();
  await expect(form).toBeHidden();
}

const role = (page: Page, r: string) => page.locator(`[data-role="${r}"]`);
const conn = (page: Page, name: string) => page.getByRole('article', { name: `连接 ${name}` });

test.describe('settings page (stand-in API)', () => {
  test('home → settings: add a connection, detect, pick models per role, preview the voice; the key never comes back', async ({ page }) => {
    const state = await standIn(page);
    await page.goto('/');
    await page.getByRole('link', { name: '模型设置' }).click();
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByRole('heading', { name: '模型设置' })).toBeVisible();
    await expect(page.getByText('还没有连接')).toBeVisible();

    // a wrong key: saved, but detection says why in Chinese
    await addConnection(page, { preset: 'custom', name: '模拟 OpenAI', url: `${MOCK}/openai/v1`, key: 'wrong-key' });
    await expect(conn(page, '模拟 OpenAI').getByRole('alert')).toContainText('密钥无效或已过期');

    // fix the key in the edit form: the box is empty, the placeholder says a key is stored
    await conn(page, '模拟 OpenAI').getByRole('button', { name: '编辑' }).click();
    const edit = page.getByRole('form', { name: '编辑连接' });
    await expect(edit.getByLabel('API 密钥', { exact: true })).toHaveValue('');
    await expect(edit.getByLabel('API 密钥', { exact: true })).toHaveAttribute('placeholder', '已保存（留空表示不改）');
    await edit.getByLabel('API 密钥', { exact: true }).fill(MOCK_KEY);
    await edit.getByRole('button', { name: '保存并查模型' }).click();
    const card = conn(page, '模拟 OpenAI');
    await expect(card.getByRole('status')).toContainText('找到 7 个模型');
    await expect(card.locator('tr[data-model="whisper-1"]')).toContainText('字级时间戳');
    await expect(card.locator('tr[data-model="tts-1"]')).toContainText('语音合成');

    // an Anthropic-protocol gateway
    await addConnection(page, { preset: 'anthropic', name: '模拟 Anthropic', url: `${MOCK}/anthropic`, key: MOCK_KEY });
    await expect(conn(page, '模拟 Anthropic').locator('tr[data-model="claude-opus-5-5"]')).toContainText('看图');

    // roles: only capable models are offered
    await expect(role(page, 'align').locator('select option')).toHaveText(['自动选择（或用环境变量的设置）', 'whisper-1']);
    await role(page, 'answerer').locator('select').selectOption({ label: 'claude-opus-5-5' });
    await expect(page.getByTestId('role-answerer-now')).toContainText('模拟 Anthropic · claude-opus-5-5');
    await expect(role(page, 'answerer').locator('.st-role-now .st-tag')).toHaveText('已设置');
    await role(page, 'answerer').getByRole('button', { name: '试连' }).click();
    await expect(role(page, 'answerer')).toContainText('通过 · 42 毫秒');

    await role(page, 'tts').locator('select').first().selectOption({ label: 'tts-1' });
    // the voice field is a text box until the voice list arrives, then a list: wait for the list (FIX7 nit:
    // selecting too early raced the fetch and flaked)
    await expect(role(page, 'tts').getByLabel('音色', { exact: true })).toHaveJSProperty('tagName', 'SELECT');
    await role(page, 'tts').getByLabel('音色', { exact: true }).selectOption('nova');
    await role(page, 'tts').getByRole('button', { name: '保存音色和语速' }).click();
    await expect(page.getByTestId('role-tts-now')).toContainText('tts-1 · nova');
    await role(page, 'tts').getByRole('button', { name: '试听' }).click();
    await expect(role(page, 'tts').locator('audio')).toHaveAttribute('src', /^blob:/);
    await role(page, 'tts').getByRole('button', { name: '时间轴预览' }).click();
    await expect(page.getByTestId('timing')).toContainText('覆盖率 96%');

    await role(page, 'answerer').getByRole('button', { name: '恢复自动' }).click();
    await expect(role(page, 'answerer').locator('.st-role-now .st-tag')).toHaveText('自动');

    // after a reload nothing on the page carries the key
    await page.reload();
    await expect(conn(page, '模拟 OpenAI')).toContainText('密钥：已保存');
    expect(await page.content()).not.toContain(MOCK_KEY);
    const views = JSON.stringify((await (await handle(state, 'GET', '/providers', null)).json()) as unknown);
    expect(views).not.toContain(MOCK_KEY);
    await page.screenshot({ path: test.info().outputPath('settings.png'), fullPage: true });
  });

  test('a failed lesson that needs a model links to the settings page', async ({ page }) => {
    await page.route(/\/api\/lessons\/nomodel$/, (r) =>
      r.fulfill({ json: { id: 'nomodel', status: 'failed', reason: 'model_not_configured', message: '未配置大模型' } }),
    );
    await page.goto('/?lesson=nomodel&mic=0');
    await expect(page.getByTestId('failure')).toBeVisible();
    await page.getByRole('link', { name: '去模型设置' }).click();
    await expect(page).toHaveURL(/\/settings$/);
  });

  test('the settings API not being there yet is said in Chinese', async ({ page }) => {
    const state = await standIn(page);
    state.forceStatus = 501;
    await page.goto('/settings');
    await expect(page.getByRole('alert')).toContainText('后台版本太旧，还没有这个设置');
  });
});

test.describe('settings page (tutor + protocol mock)', () => {
  test.beforeEach(async ({ request }) => {
    const api = await request.get('/api/settings/providers').then((r) => r.status(), () => 0);
    const mock = await request
      .get(`${MOCK}/openai/v1/models`, { headers: { Authorization: `Bearer ${MOCK_KEY}` } })
      .then((r) => r.ok(), () => false);
    test.skip(api !== 200 || !mock, `needs the tutor's settings API (GET /api/settings/providers → ${api || 'no answer'}) and the protocol mock at ${MOCK}`);
  });

  test('detect both protocols, assign roles, the key is masked in every response', async ({ page, request }) => {
    const suffix = Date.now().toString(36);
    const openaiName = `e2e OpenAI ${suffix}`;
    const anthropicName = `e2e Anthropic ${suffix}`;
    await page.goto('/settings');
    await addConnection(page, { preset: 'custom', name: openaiName, url: `${MOCK_FOR_TUTOR}/openai/v1`, key: MOCK_KEY });
    await addConnection(page, { preset: 'custom_anthropic', name: anthropicName, url: `${MOCK_FOR_TUTOR}/anthropic`, key: MOCK_KEY });
    try {
      await expect(conn(page, openaiName).locator('tr[data-model="whisper-1"]')).toContainText('语音识别');
      await expect(conn(page, openaiName).locator('tr[data-model="tts-1"]')).toContainText('语音合成');
      await expect(conn(page, anthropicName).locator('tr[data-model="claude-opus-5-5"]')).toContainText('看图');

      // edit form: the empty key box keeps the stored key, also for "检测（不保存）"
      await conn(page, openaiName).getByRole('button', { name: '编辑' }).click();
      const edit = page.getByRole('form', { name: '编辑连接' });
      await expect(edit.getByLabel('API 密钥', { exact: true })).toHaveValue('');
      await edit.getByRole('button', { name: '检测（不保存）' }).click();
      await expect(edit.getByRole('status')).toContainText('找到 7 个模型');
      await edit.getByRole('button', { name: '取消' }).click();

      await conn(page, anthropicName).locator('tr[data-model="claude-opus-5-5"]').getByRole('button', { name: '试连' }).click();
      await expect(conn(page, anthropicName).locator('tr[data-model="claude-opus-5-5"]')).toContainText('通过');

      await role(page, 'answerer').locator('select').selectOption({ label: 'claude-opus-5-5' });
      await expect(page.getByTestId('role-answerer-now')).toContainText('claude-opus-5-5');
      await expect(role(page, 'stt').locator('select option')).toContainText(['whisper-1']);

      // tts: no voice list from an OpenAI-compatible endpoint → typed by hand; preview and word timing
      await role(page, 'tts').locator('select').first().selectOption({ label: 'tts-1' });
      await expect(role(page, 'tts')).toContainText('请手动填写音色 id');
      await role(page, 'tts').getByLabel('音色', { exact: true }).fill('alloy');
      await role(page, 'tts').getByRole('button', { name: '保存音色和语速' }).click();
      await expect(page.getByTestId('role-tts-now')).toContainText('tts-1 · alloy');
      await role(page, 'tts').getByRole('button', { name: '试听' }).click();
      await expect(role(page, 'tts').locator('audio')).toHaveAttribute('src', /^blob:/);
      await role(page, 'tts').getByRole('button', { name: '时间轴预览' }).click();
      await expect(page.getByTestId('timing')).toBeVisible();

      const raw = await (await request.get('/api/settings/providers')).text();
      expect(raw).not.toContain(MOCK_KEY);
      expect(await page.content()).not.toContain(MOCK_KEY);
    } finally {
      // leave the tutor's settings file as it was
      await request.put('/api/settings/roles', { data: { assign: ['answerer', 'tts'].map((r) => ({ role: r, binding: null })) } });
      const s = (await (await request.get('/api/settings/providers')).json()) as { connections: { id: string; name: string }[] };
      for (const c of s.connections.filter((x) => x.name.endsWith(suffix))) await request.delete(`/api/settings/connections/${c.id}`);
    }
  });
});
