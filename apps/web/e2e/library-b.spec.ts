// The question library v0.9b end to end (docs/V09-ARCH.md §10.2 acceptance 7), against the running stack:
//
//  A  search 「二面角」 → the hit is marked → filter 数学 / 解答题 → select 5 → the batch dialog shows the estimate and
//     「其中 n 道直接复用」 → the queue (paused first) holds them → 继续 → every selected question is 「可以听」 → the
//     details drawer edits a topic and the difficulty.
//  B  the chat box takes 2 files → 「这像是试卷」 → 导入题库 → the import card → 去题库看 lists the papers.
//  C  a photo with several questions → 「这张图里有 n 道题，讲哪一道？」 → the 2nd → a session on that question's own
//     material (not the whole picture).
//
// Needs the stack of library.spec.ts (`pnpm dev`: tutor with /api/library incl. WP9-E/F/G routes, ingest with the paper
// API, the p01 replay lesson, the sample papers of fixtures/papers/.gen) — each missing piece skips with its reason. The
// questions prepared here are replays (the samples' q7–q9 quote p01–p03), so no model is called. Papers, sessions and the
// queue settings made here are put back afterwards (the real data/*.db are used).
import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { ImportBatch, ImportItem, PaperDetail, PaperList, PrepEstimate, ProbeResult, QueueState } from '@lt/contracts';
import { dropSessions, remember } from './chat';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const GEN = process.env.LT_PAPERS_DIR ?? `${ROOT}fixtures/papers/.gen`;
const INGEST = (process.env.LT_INGEST_URL ?? 'http://127.0.0.1:7862').replace(/\/$/, '');
const HOME = '/library?voice=local&mic=0';

interface Sample {
  name: string;
  pdf: string;
  scanPdf: string | null;
  photos: string[];
  replayLabels: string[];
}

const natural = new Intl.Collator('en', { numeric: true }).compare;

function samples(): Sample[] {
  if (!existsSync(GEN)) return [];
  const out: Sample[] = [];
  for (const name of readdirSync(GEN).sort()) {
    const dir = `${GEN}/${name}`;
    const truthFile = `${dir}/${name}.truth.json`;
    if (!existsSync(truthFile) || !existsSync(`${dir}/${name}.pdf`)) continue;
    const truth = JSON.parse(readFileSync(truthFile, 'utf8')) as { acceptance?: boolean; replay?: { label: string }[] };
    if (truth.acceptance === false) continue;
    const scan = `${dir}/${name}-scan`;
    out.push({
      name,
      pdf: `${dir}/${name}.pdf`,
      scanPdf: existsSync(`${dir}/${name}-scan.pdf`) ? `${dir}/${name}-scan.pdf` : null,
      photos: existsSync(scan) ? readdirSync(scan).filter((f) => /\.(jpe?g|png)$/i.test(f)).sort(natural).map((f) => `${scan}/${f}`) : [],
      replayLabels: (truth.replay ?? []).map((r) => r.label),
    });
  }
  return out;
}

/** The replay paper (its questions 7–9 quote p01–p03: prepared without a model) with its scan PDF and photos. */
function pick(): Sample | string {
  let all = samples();
  if (!all.some((s) => s.replayLabels.length && s.scanPdf && s.photos.length)) {
    try {
      execFileSync('bash', ['scripts/py-ingest', 'python', 'fixtures/tools/make_papers.py'], { cwd: ROOT, stdio: 'ignore', timeout: 240_000 });
    } catch {
      /* reported below */
    }
    all = samples();
  }
  return all.find((s) => s.replayLabels.length && s.scanPdf && s.photos.length) ?? `no replay sample paper (with a scan PDF and photos) in ${GEN}: run scripts/py-ingest python fixtures/tools/make_papers.py`;
}

async function stackReady(request: APIRequestContext): Promise<string | null> {
  const get = (path: string): Promise<number> => request.get(path).then((r) => r.status(), () => 0);
  const lib = await get('/api/library/papers?limit=1');
  if (lib !== 200) return `needs the tutor with the question library API (GET /api/library/papers → ${lib || 'no answer'}; pnpm dev)`;
  for (const [path, who] of [['/api/library/queue', 'WP9-G queue'], ['/api/library/topics', 'WP9-F topics']] as const) {
    const s = await get(path);
    if (s !== 200) return `needs the ${who} route (GET ${path} → ${s})`;
  }
  const page = (await request.get('/api/library/questions?find=x&limit=1').then((r) => (r.ok() ? r.json() : null), () => null)) as { mode?: string } | null;
  if (!page?.mode) return 'needs the WP9-E search (GET /api/library/questions?find= answers no `mode`)';
  const paths = await request
    .get(`${INGEST}/openapi.json`)
    .then((r) => (r.ok() ? (r.json() as Promise<{ paths?: Record<string, unknown> }>) : null), () => null)
    .then((o) => Object.keys(o?.paths ?? {}));
  if (!paths.some((p) => /\/papers\/\{[^}]+\}\/split$/.test(p))) return `needs ingest with the paper API (${INGEST}; WP9-A)`;
  const lessons = await request.get('/api/lessons').then((r) => (r.ok() ? (r.json() as Promise<string[]>) : []), () => [] as string[]);
  if (!lessons.includes('p01')) return 'needs the p01 replay lesson (scripts/py tutor-prep p01)';
  return null;
}

const made = new Set<string>();
let chosen: Sample | string = 'not picked';
let errors: string[] = [];
let queueBefore: QueueState | null = null;
const batches: string[] = []; // prep batches queued here, cancelled afterwards (a failed run leaves none queued)

/** Imports files through the API (each PDF a paper), waits until done, returns the paper ids; duplicates are removed first. */
async function importViaApi(request: APIRequestContext, files: string[]): Promise<string[]> {
  const mime = (f: string): string => (f.endsWith('.pdf') ? 'application/pdf' : 'image/jpeg');
  const upload = (bid: string, f: string) => request.post(`/api/library/imports/${bid}/files`, { multipart: { file: { name: f.split('/').pop()!, mimeType: mime(f), buffer: readFileSync(f) } } });
  // leftovers of an earlier run would make these duplicates
  const probe = (await (await request.post('/api/library/imports', { data: { options: {} } })).json()) as ImportBatch;
  for (const f of files) {
    const item = (await (await upload(probe.id, f)).json()) as ImportItem;
    if (item.state === 'duplicate' && item.duplicate_of) await request.delete(`/api/library/papers/${item.duplicate_of}`);
  }
  await request.post(`/api/library/imports/${probe.id}/cancel`);
  const b = (await (await request.post('/api/library/imports', { data: { options: { redact_names: true } } })).json()) as ImportBatch;
  for (const f of files) expect((await upload(b.id, f)).ok()).toBe(true);
  await request.post(`/api/library/imports/${b.id}/start`);
  let last: ImportBatch | null = null;
  await expect
    .poll(
      async () => {
        last = (await (await request.get(`/api/library/imports/${b.id}`)).json()) as ImportBatch;
        for (const it of last.items) if (it.paper_id) made.add(it.paper_id);
        return last.status;
      },
      { timeout: 300_000, intervals: [1000, 2000] },
    )
    .toBe('done');
  return last!.items.map((i) => i.paper_id!).filter(Boolean);
}

test.beforeEach(async ({ page, request }) => {
  const why = await stackReady(request);
  test.skip(!!why, why ?? '');
  chosen = pick();
  test.skip(typeof chosen === 'string', typeof chosen === 'string' ? chosen : '');
  queueBefore = (await (await request.get('/api/library/queue')).json()) as QueueState;
  errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
});
test.afterEach(async ({ request }) => {
  for (const b of batches.splice(0)) await request.post('/api/library/queue/cancel', { data: { batch_id: b } });
  // the queue as it was: not paused, the same concurrency
  if (queueBefore) await request.patch('/api/library/queue', { data: { paused: !!queueBefore.paused, concurrency: queueBefore.concurrency ?? 2 } });
  for (const pid of made) await request.delete(`/api/library/papers/${pid}`);
  made.clear();
  await dropSessions(request);
});

const rows = (page: Page) => page.getByTestId('question-row');

test('A: search 二面角 → filter 数学 / 解答 → select 5 → estimate dialog → paused queue → resume → all 可以听 → drawer', async ({ page, request }) => {
  test.setTimeout(480_000);
  const s = chosen as Sample;
  const [text, scan] = await importViaApi(request, [s.pdf, s.scanPdf!]);
  // the sample papers are mathematics; say so in case the guesser did not
  for (const pid of [text!, scan!]) await request.patch(`/api/library/papers/${pid}`, { data: { subject: 'math' } });

  // A chat lesson an earlier test asked for without a model (C below, v04-flow's first test) stays parked in the queue
  // (model_not_configured) and pauses it again whenever it is resumed (library/queue.py §6.3): count it, and resume
  // until this batch is through.
  const before = ((await (await request.get('/api/library/queue')).json()) as QueueState).jobs ?? [];
  // batch jobs whose paper an earlier, failed run deleted have no question any more: cancel those batches
  for (const b of new Set(before.filter((j) => j.question_id == null && j.batch_id).map((j) => j.batch_id!))) {
    await request.post('/api/library/queue/cancel', { data: { batch_id: b } });
  }
  const strays = before.filter((j) => j.question_id == null && !j.batch_id && j.state === 'queued').length;
  await page.goto(HOME);
  // the queue bar is there even when idle; pause it first (unless it is paused already), so the batch below waits
  const bar = page.getByTestId('queue-bar');
  await expect(bar).toBeVisible();
  if ((await bar.getAttribute('data-paused')) !== '1') await page.getByTestId('queue-toggle').click();
  await expect(bar).toHaveAttribute('data-paused', '1');

  // ---- search: the hit is marked, the address carries the query
  await page.getByTestId('search-input').fill('二面角');
  await expect(page).toHaveURL(/[?&]find=%E4%BA%8C%E9%9D%A2%E8%A7%92/);
  await expect(rows(page).first()).toBeVisible();
  await expect(page.getByTestId('search-pieces')).toContainText('二面角');
  await expect(rows(page).first().locator('mark').first()).toHaveText('二面角');
  const marks = await rows(page).locator('mark').allTextContents();
  expect(marks.length).toBeGreaterThan(0);
  expect(new Set(marks)).toEqual(new Set(['二面角']));

  // ---- filters 数学 / 解答题 (also in the address)
  await page.getByTestId('f-subject').selectOption('math');
  await page.getByTestId('f-qtype').selectOption('answer');
  await expect(page).toHaveURL(/subject=math/);
  await expect(page).toHaveURL(/qtype=answer/);
  await expect.poll(async () => (await rows(page).count()) > 0).toBe(true);
  const tags = await rows(page).locator('.q-tags .q-tag:first-child').allTextContents();
  expect(new Set(tags)).toEqual(new Set(['解答']));

  // ---- empty the search box: every 数学 解答 question of the two papers (text and scan) is listed; take 5
  await page.getByTestId('search-input').fill('');
  await expect(page).not.toHaveURL(/[?&]find=/);
  await expect.poll(async () => await rows(page).count(), { timeout: 20_000 }).toBeGreaterThanOrEqual(5);
  const ids: string[] = [];
  for (let i = 0; i < 5; i++) {
    const row = rows(page).nth(i);
    ids.push((await row.getAttribute('data-question'))!);
    await row.getByTestId('q-check').click();
  }
  await expect(page.getByTestId('sel-count')).toHaveText('已选 5 题');

  // ---- the bar's estimate and the dialog's numbers are the server's
  const estimated = () => page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/api/library/prep/estimate') && (r.request().postDataJSON() as { question_ids?: number[] }).question_ids?.length === 5);
  const est = estimated();
  await expect(page.getByTestId('sel-prep')).toContainText(/备课 \d+ 道/, { timeout: 10_000 });
  const barEstimate = (await (await est).json()) as PrepEstimate;
  expect(barEstimate.selected).toBe(5);
  // A rerun on the same data dir re-imports the same papers, whose questions already have the earlier run's lessons
  // (「备课 0 道（都已备好或在队列里）」): 重新备课 then, which sends them through the same dialog and queue.
  const redo = barEstimate.to_prep === 0;
  const dialogEst = estimated();
  await page.getByTestId(redo ? 'sel-redo' : 'sel-prep').click();
  const estimate = (await (await dialogEst).json()) as PrepEstimate;
  expect(estimate.selected).toBe(5);
  if (!redo) expect(estimate.to_prep).toBe(barEstimate.to_prep);
  const dialog = page.getByTestId('prep-dialog');
  await expect(dialog).toBeVisible();
  await expect(page.getByTestId('est-selected')).toHaveText('5 道');
  await expect(page.getByTestId('est-reused')).toHaveText(new RegExp(`其中 ${estimate.reused} 道与已备好的题相同，直接复用`));
  await expect(page.getByTestId('est-to-prep')).toHaveText(`${estimate.to_prep} 节`);
  await expect(page.getByTestId('est-total')).toContainText(/¥|token/);
  await expect(page.getByTestId('est-cap')).toContainText(/¥|token/);
  expect(estimate.to_prep).toBeGreaterThan(0);
  const queued = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/library/prep');
  await page.getByTestId('prep-confirm').click();
  const out = (await (await queued).json()) as { queued: number; batch_id: string | null; cap: { amount: number } | null };
  if (out.batch_id) batches.push(out.batch_id);
  expect(out.queued).toBe(estimate.to_prep);
  expect(out.cap?.amount).toBeCloseTo(estimate.cap.amount, 6);
  await expect(dialog).toHaveCount(0);
  await expect(page.getByTestId('lib-notice')).toContainText('已加入队列');

  // ---- the queue is paused: they wait (「已暂停」 / 「排队中」), the bar says how many
  await expect(bar).toHaveAttribute('data-paused', '1');
  await expect(page.getByTestId('queue-counts')).toContainText(/排队 [1-9]/);
  for (const id of ids) await expect(page.locator(`[data-testid=question-row][data-question="${id}"]`)).toHaveAttribute('data-prep', /^(paused|queued|ready)$/, { timeout: 15_000 });

  // ---- details: the batch and its cap
  await page.getByTestId('queue-details').click();
  await expect(page.getByTestId('queue-batch').first()).toContainText(/一批 \d+ 题/);
  await page.getByTestId('queue-details').click();

  // ---- resume: every selected question becomes 可以听
  await page.getByTestId('queue-toggle').click();
  if (!strays) await expect(bar).toHaveAttribute('data-paused', '0');
  const resumeOverStrays = async (): Promise<void> => {
    const q = (await (await request.get('/api/library/queue')).json()) as QueueState;
    if (strays && q.paused && (q.pause_reason === 'model_not_configured' || q.pause_reason === 'model_auth')) await request.patch('/api/library/queue', { data: { paused: false } });
  };
  await expect
    .poll(
      async () => {
        await resumeOverStrays();
        const live = ((await (await request.get('/api/library/queue')).json()) as QueueState).jobs?.filter((j) => j.batch_id === out.batch_id) ?? [];
        const states = await Promise.all(ids.map((id) => page.locator(`[data-testid=question-row][data-question="${id}"]`).getAttribute('data-prep')));
        return live.length === 0 && states.every((x) => x === 'ready');
      },
      { timeout: 240_000, intervals: [1000] },
    )
    .toBe(true);
  await expect(page.getByTestId('queue-counts')).toHaveText(new RegExp(`备课中 0 · 排队 ${strays}$`), { timeout: 30_000 });

  // ---- the details drawer: a topic, the difficulty, the similar questions
  const row = rows(page).first();
  await row.hover();
  await row.getByTestId('q-detail').click();
  const drawer = page.getByTestId('question-drawer');
  await expect(drawer).toBeVisible();
  await expect(page.getByTestId('drawer-text')).not.toBeEmpty();
  const pickTopic = page.getByTestId('topic-pick');
  const options = await pickTopic.locator('option').evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value).filter(Boolean));
  expect(options.length, 'the topic tree has nodes').toBeGreaterThan(0);
  const topic = options.find((o) => o.includes('.')) ?? options[0]!;
  await pickTopic.selectOption(topic);
  await page.getByTestId('topic-add').click();
  await expect(drawer.locator(`[data-topic="${topic}"]`)).toBeVisible();
  await drawer.locator(`[data-topic="${topic}"] [data-testid=topic-remove]`).click();
  await expect(drawer.locator(`[data-topic="${topic}"]`)).toHaveCount(0);
  await page.getByTestId('diff-3').click();
  await expect(page.getByTestId('diff-text')).toHaveText('难（手动设的）');
  await page.getByTestId('diff-clear').click();
  await expect(page.getByTestId('diff-text')).toContainText('估计');
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('B: the chat box takes 2 files → 这像是试卷 → 导入题库 → the import card → 去题库看', async ({ page, request }) => {
  test.setTimeout(420_000);
  const s = chosen as Sample;
  const all = samples();
  // two files: the replay paper and one more (small if there is one)
  const other = all.find((x) => x !== s && /single|basic/.test(x.name)) ?? all.find((x) => x !== s);
  test.skip(!other, 'needs a second sample paper');
  const files = [s.pdf, other!.pdf];
  // earlier leftovers would make these duplicates: clear them
  const probe = (await (await request.post('/api/library/imports', { data: { options: {} } })).json()) as ImportBatch;
  for (const f of files) {
    const res = await request.post(`/api/library/imports/${probe.id}/files`, { multipart: { file: { name: f.split('/').pop()!, mimeType: 'application/pdf', buffer: readFileSync(f) } } });
    const item = res.ok() ? ((await res.json()) as ImportItem) : null;
    if (item?.state === 'duplicate' && item.duplicate_of) await request.delete(`/api/library/papers/${item.duplicate_of}`);
  }
  await request.post(`/api/library/imports/${probe.id}/cancel`);

  await page.goto('/?voice=local&mic=0');
  await expect(page.locator('input[type=file]')).toHaveAttribute('multiple', '');
  await page.locator('input[type=file]').setInputFiles(files);
  const hint = page.getByTestId('paper-hint');
  await expect(hint).toContainText('这像是试卷。导入题库，切成一道道题？');
  await expect(page.getByTestId('attached-file')).toContainText('等 2 个文件');
  const created = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/library/imports');
  await hint.getByTestId('paper-import').click();
  const bid = ((await (await created).json()) as ImportBatch).id;
  const card = page.getByTestId('import-card');
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card).toContainText(/正在导入题库|导入完成/);
  await expect
    .poll(
      async () => {
        const b = (await (await request.get(`/api/library/imports/${bid}`)).json()) as ImportBatch;
        for (const it of b.items) if (it.paper_id) made.add(it.paper_id);
        return b.status;
      },
      { timeout: 300_000, intervals: [1000, 2000] },
    )
    .toBe('done');
  await expect(card).toContainText('导入完成', { timeout: 30_000 });
  await expect(card).toContainText(/2 份卷，共 \d+ 题/);
  expect(made.size).toBe(2);

  await card.getByTestId('import-open-library').click();
  await expect(page).toHaveURL(/\/library(\?|$)/);
  await expect(page.getByTestId('library-entry')).toHaveAttribute('aria-current', 'page');
  for (const pid of made) await expect(page.locator(`[data-testid=paper-card][data-paper="${pid}"]`)).toBeVisible({ timeout: 15_000 });
  expect(errors).toEqual([]);
});

test('C: a photo with several questions → 讲哪一道 → the 2nd → a session on that question’s own material (no paper stored)', async ({ page, request }) => {
  test.setTimeout(420_000);
  const s = chosen as Sample;
  const photo = s.photos[0]!;
  const papersBefore = ((await (await request.get('/api/library/papers?limit=100')).json()) as PaperList).items.length;
  await page.goto('/?voice=local&mic=0');
  await page.locator('input[type=file]').setInputFiles(photo);
  await expect(page.getByTestId('paper-hint')).toHaveCount(0); // one photo is not 「一份试卷」
  const imports: string[] = [];
  const probes: string[] = [];
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname;
    if (r.method() === 'POST' && path === '/api/library/imports') imports.push(path);
    if (r.method() === 'POST' && path === '/api/library/probe') probes.push(path);
  });
  const probed = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/library/probe');
  await page.getByRole('button', { name: '开始备课' }).click();
  await expect(page.getByTestId('probing')).toBeVisible();
  const found = (await (await probed).json()) as ProbeResult;
  const picker = page.getByTestId('photo-picker');
  await expect(picker).toBeVisible({ timeout: 120_000 });
  await expect(picker.locator('strong')).toHaveText(/这张图里有 \d+ 道题，讲哪一道？/);
  const items = picker.getByTestId('picker-q');
  const n = await items.count();
  expect(n).toBeGreaterThanOrEqual(2);
  expect(n).toBe(found.questions.length);
  await expect(items.first().locator('img')).toBeVisible();
  expect(probes).toHaveLength(1);
  expect(imports).toEqual([]); // the probe stores no paper: no import batch was made for it
  const papersAfter = ((await (await request.get('/api/library/papers?limit=100')).json()) as PaperList).items.length;
  expect(papersAfter).toBe(papersBefore);
  const second = found.questions[1]!;
  expect(second.material_id).toBeTruthy();

  const lessonsStarted: string[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/lessons') lessonsStarted.push(r.postData() ?? '');
  });
  const created = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/sessions');
  await items.nth(1).click();
  const session = ((await (await created).json()) as { id: string }).id;
  remember(session);
  await expect(page).toHaveURL(new RegExp(`[?&]s=${session}`));

  // only that question's material was prepared (not the whole picture), and it is the thread's problem
  expect(lessonsStarted.length).toBeLessThanOrEqual(1);
  for (const body of lessonsStarted) expect(JSON.parse(body)).toEqual({ material_id: second.material_id });
  const thread = (await (await request.get(`/api/sessions/${session}`)).json()) as { messages: { kind: string; material_id?: string | null }[] };
  expect(thread.messages.find((m) => m.kind === 'problem')?.material_id).toBe(second.material_id);
  await expect(page.getByTestId('lesson-card')).toBeVisible();
  expect(errors).toEqual([]);
});
