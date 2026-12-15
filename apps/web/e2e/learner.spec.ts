// The learner profile v1.0a end to end (docs/V10-ARCH.md §9.2 acceptance 8), against a stack of its own:
//
//   fresh install → only the default learner, no switch in the sidebar → listen to a lesson of a library question and
//   rate it 「还不太懂」 → 「我的学习 → 考点」 lists the question's topic with 「依据 1 条，还说不准」 → 「记录」 deletes that
//   evidence, then the question's other records → the topic is gone → add a second learner and switch → the sidebar has
//   no sessions and the preferences are the defaults → switch back → the session and the preferences are there.
//
// Run it on a separate stack with a fresh data directory (docs/DEVELOPMENT.md, 「另起一套自己的栈」), never against the
// dev stack: it needs the learner API (WP10-A, WP10-B) and one library question with a ready lesson and topic tags
// (import a sample paper of fixtures/papers/.gen and prep one of its replay questions, as library-b.spec.ts does).
// Each missing piece skips with its reason. No model is called (the lesson is a replay, silent TTS).
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { Learner, QuestionDetail, QuestionPage, TopicStat } from '@lt/contracts';

const PARAMS = 'voice=local&mic=0';

interface Hook {
  ready: boolean;
  player: { state: string; duration: number; seek: (ms: number) => void };
}

async function stackReady(request: APIRequestContext): Promise<string | null> {
  const r = await request.get('/api/learners').catch(() => null);
  if (!r || r.status() !== 200) return `needs the learner API (GET /api/learners → ${r?.status() ?? 'no answer'}; WP10-A)`;
  const list = (await r.json()) as Learner[];
  if (list.length !== 1 || !list[0]!.default) return `needs a fresh data directory (found ${list.length} learners)`;
  const t = await request.get(`/api/learners/${list[0]!.id}/topics`).then((x) => x.status(), () => 0);
  if (t !== 200) return `needs the stats routes (GET …/topics → ${t}; WP10-B)`;
  return null;
}

/** A library question whose lesson is ready and that has topic tags. */
async function pickQuestion(request: APIRequestContext): Promise<QuestionDetail | string> {
  const page = (await request.get('/api/library/questions?prep=ready&limit=50').then((r) => (r.ok() ? r.json() : null), () => null)) as QuestionPage | null;
  for (const q of page?.items ?? []) {
    const d = (await (await request.get(`/api/library/questions/${q.id}`)).json()) as QuestionDetail;
    if (d.lesson_id && (d.topics ?? []).length) return d;
  }
  return 'needs a library question with a ready lesson and topic tags (import a sample paper and prep a replay question, see library-b.spec.ts)';
}

const topicsOf = async (request: APIRequestContext, lid: string): Promise<TopicStat[]> => (await (await request.get(`/api/learners/${lid}/topics`)).json()) as TopicStat[];

async function listenToEnd(page: Page): Promise<void> {
  await page.getByTestId('start-lesson').click();
  await expect(page.locator('.lesson-panel')).toBeVisible();
  await page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true, null, { timeout: 60_000 });
  await page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    p.seek(p.duration);
  });
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.state === 'ended', null, { timeout: 30_000 });
}

test('learner: evidence, topics, delete, a second learner with its own sessions and preferences', async ({ page, request }) => {
  test.setTimeout(180_000);
  const why = await stackReady(request);
  test.skip(!!why, why ?? '');
  const picked = await pickQuestion(request);
  test.skip(typeof picked === 'string', typeof picked === 'string' ? picked : '');
  const q = picked as QuestionDetail;
  const me = ((await (await request.get('/api/learners')).json()) as Learner[])[0]!;
  let other: string | null = null;
  let session: string | null = null;

  try {
    // ---- fresh install: only the default learner, nothing about learners in the sidebar
    await page.goto(`/?${PARAMS}`);
    await expect(page.getByTestId('me-entry')).toBeVisible();
    await expect(page.getByTestId('learner-switch')).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => localStorage.getItem('lt.learner'))).toBe(me.id);

    // ---- listen to the question's lesson and rate it 「还不太懂」
    const opened = (await (await request.post(`/api/library/questions/${q.id}/open`, { headers: { 'X-Learner': me.id } })).json()) as { session_id: string };
    session = opened.session_id;
    await page.goto(`/?s=${session}&${PARAMS}`);
    await listenToEnd(page);
    const rate = page.getByTestId('self-rate');
    await rate.getByRole('button', { name: '还不太懂' }).click();
    await expect(rate).toContainText('记下了：还不太懂');

    // ---- 「我的学习 → 考点」: the question's topic, one piece of graded evidence, 「还说不准」
    await page.getByTestId('lesson-close').click();
    await page.getByTestId('me-entry').click();
    await expect(page).toHaveURL(/\/me\?/);
    await page.locator('[data-tab="topics"]').click();
    const tags = new Set((q.topics ?? []).map((t) => t.id));
    const row = page.locator('[data-topic]').filter({ hasText: '依据 1 条，还说不准' }).first();
    await expect(row).toBeVisible({ timeout: 15_000 });
    const tid = (await row.getAttribute('data-topic'))!;
    expect(tags.has(tid)).toBe(true);

    // ---- 「记录」: delete the rating, then the question's other records; the topic is gone
    await row.locator('.lr-topic').click();
    await expect(page).toHaveURL(/tab=evidence/);
    const self = page.locator('[data-kind="self"]').first();
    await expect(self).toContainText('自评：还不太懂');
    await self.getByTestId('evidence-delete').click();
    await self.getByRole('button', { name: '确定删除' }).click();
    await expect(page.locator('[data-kind="self"]')).toHaveCount(0);
    await expect.poll(async () => (await topicsOf(request, me.id)).find((t) => t.topic_id === tid)?.graded ?? 0).toBe(0);
    const any = page.locator('[data-evidence]').first();
    if (await any.count()) {
      await any.locator('.lr-q').click();
      await page.getByRole('button', { name: '删除这道题的全部记录' }).click();
      await page.getByRole('alertdialog').getByRole('button', { name: '删除' }).click();
      await expect(page.locator('[data-evidence]')).toHaveCount(0);
    }
    await page.locator('[data-tab="topics"]').click();
    await expect(page.locator(`[data-topic="${tid}"]`)).toHaveCount(0);

    // ---- a preference of 「我」, then a second learner
    await page.locator('[data-tab="settings"]').click();
    await page.getByLabel('语速').selectOption('1.25');
    await expect.poll(async () => ((await (await request.get('/api/learners')).json()) as Learner[])[0]!.prefs?.speed).toBe(1.25);
    expect(await page.evaluate(() => localStorage.getItem('lt.pref.speed'))).toBe('1.25');
    await page.getByRole('textbox', { name: '新学习者的名字' }).fill('小明');
    await page.getByTestId('add-learner').click();
    const sw = page.getByTestId('learner-switch');
    await expect(sw).toBeVisible();
    other = ((await (await request.get('/api/learners')).json()) as Learner[]).find((l) => !l.default)!.id;

    // ---- switch: no sessions, default preferences
    await sw.click();
    await page.getByRole('menuitemradio', { name: /小明/ }).click();
    await expect(page).toHaveURL(/\/\?voice=local&mic=0$/);
    await expect(page.getByTestId('learner-switch')).toContainText('小明');
    await expect(page.getByTestId('session-list')).toContainText('还没有会话');
    expect(await page.evaluate(() => [localStorage.getItem('lt.learner'), localStorage.getItem('lt.pref.speed')])).toEqual([other, null]);

    // ---- switch back: the session and the preference are there
    await page.getByTestId('learner-switch').click();
    await page.getByRole('menuitemradio', { name: /我/ }).click();
    await expect(page.getByTestId('learner-switch')).toContainText('我');
    await expect(page.locator(`[data-session="${session}"]`)).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem('lt.pref.speed'))).toBe('1.25');
  } finally {
    if (other) await request.delete(`/api/learners/${other}?sessions=delete`);
    if (session) await request.delete(`/api/sessions/${session}`, { headers: { 'X-Learner': me.id } });
    await request.patch(`/api/learners/${me.id}`, { data: { prefs: {} } });
  }
});
