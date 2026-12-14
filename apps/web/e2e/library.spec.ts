// The question library v0.9a end to end (docs/V09-ARCH.md §10.1 acceptance 10), against the running stack:
//
// drop 2 sample PDFs + a group of 3 photos into the import dialog → the list shows 3 papers, 「导入中」 → when done, each
// paper view has the questions, numbers and sections of the generated truth → open the question that quotes p01 → the
// lesson panel plays it (the sample replay, no model call) → the sidebar has the session 「卷名 · 第 n 题」 → at 700 px the
// panel covers the list and 「← 题目」 goes back.
//
// Needs: `pnpm dev` with the tutor's library API (WP9-B, `/api/library`), ingest's page-level paper API (WP9-A),
// `tutor-prep p01` (the replay, as chat.spec.ts), and the sample papers of WP9-D (`fixtures/papers/.gen/<name>/`:
// `<name>.pdf`, `<name>.truth.json`, `<name>-scan/page-<k>.jpg`, `<name>-scan.truth.json`; generated here once if
// missing). Each missing piece skips with its reason. Papers and sessions made here are deleted afterwards (the real
// data/library.db and data/sessions.db are used).
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { ImportBatch, ImportItem, PaperList, SplitPlan } from '@lt/contracts';
import type { Player } from '@lt/board-runtime';
import { dropSessions, remember } from './chat';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const GEN = process.env.LT_PAPERS_DIR ?? `${ROOT}fixtures/papers/.gen`;
const INGEST = (process.env.LT_INGEST_URL ?? 'http://127.0.0.1:7862').replace(/\/$/, '');
const HOME = '/library?voice=local&mic=0';

type Hook = { player: Player; ready: boolean };
interface Truth {
  name: string;
  acceptance?: boolean;
  paper: { title: string; pages: number };
  plan: SplitPlan;
  replay?: { key: string; label: string; fixture: string; text: string }[];
}
interface Sample {
  name: string;
  pdf: string;
  truth: Truth;
  photos: string[];
  scanTruth: Truth | null;
}

const readTruth = (path: string): Truth | null => (existsSync(path) ? (JSON.parse(readFileSync(path, 'utf8')) as Truth) : null);
const natural = new Intl.Collator('en', { numeric: true }).compare;

function samples(): Sample[] {
  if (!existsSync(GEN)) return [];
  const out: Sample[] = [];
  for (const name of readdirSync(GEN).sort()) {
    const dir = `${GEN}/${name}`;
    const truth = readTruth(`${dir}/${name}.truth.json`);
    if (!truth || truth.acceptance === false || !existsSync(`${dir}/${name}.pdf`)) continue;
    const scan = `${dir}/${name}-scan`;
    const photos = existsSync(scan) ? readdirSync(scan).filter((f) => /\.(jpe?g|png)$/i.test(f)).sort(natural).map((f) => `${scan}/${f}`) : [];
    out.push({ name, pdf: `${dir}/${name}.pdf`, truth, photos, scanTruth: readTruth(`${dir}/${name}-scan.truth.json`) });
  }
  return out;
}

/** The two PDFs (the first one quotes p01) and the photo group (3 pages if there is such a paper) of the test. */
function pick(): { a: Sample; b: Sample; photos: Sample } | string {
  let all = samples();
  if (all.length < 2 || !all.some((s) => s.truth.replay?.some((r) => r.fixture === 'p01'))) {
    try {
      execFileSync('bash', ['scripts/py-ingest', 'python', 'fixtures/tools/make_papers.py'], { cwd: ROOT, stdio: 'ignore', timeout: 240_000 });
    } catch {
      /* reported below */
    }
    all = samples();
  }
  const a = all.find((s) => s.truth.replay?.some((r) => r.fixture === 'p01'));
  if (!a) return `no sample paper quoting p01 in ${GEN}: run scripts/py-ingest python fixtures/tools/make_papers.py (WP9-D)`;
  const rest = all.filter((s) => s !== a);
  const b = rest[0];
  if (!b) return `only one sample paper in ${GEN}`;
  const photos = [...rest.slice(1), b, a].find((s) => s.photos.length === 3 && s.scanTruth) ?? [...rest.slice(1), b, a].find((s) => s.photos.length >= 2 && s.scanTruth);
  if (!photos) return `no scanned photo group (<name>-scan/page-<k>.jpg) in ${GEN}`;
  return { a, b, photos };
}

async function stackReady(request: APIRequestContext): Promise<string | null> {
  const lib = await request.get('/api/library/papers?limit=1').then((r) => r.status(), () => 0);
  if (lib !== 200) return `needs the tutor with the question library API (GET /api/library/papers → ${lib || 'no answer'}; WP9-B, pnpm dev)`;
  const paths = await request
    .get(`${INGEST}/openapi.json`)
    .then((r) => (r.ok() ? (r.json() as Promise<{ paths?: Record<string, unknown> }>) : null), () => null)
    .then((o) => Object.keys(o?.paths ?? {}));
  if (!paths.some((p) => /\/papers\/\{[^}]+\}\/split$/.test(p))) return `needs ingest with the paper API (POST /papers/{pid}/split at ${INGEST}; WP9-A)`;
  const lessons = await request.get('/api/lessons').then((r) => (r.ok() ? (r.json() as Promise<string[]>) : []), () => [] as string[]);
  if (!lessons.includes('p01')) return 'needs the p01 replay lesson (scripts/py tutor-prep p01)';
  return null;
}

const sha = (path: string): string => createHash('sha256').update(readFileSync(path)).digest('hex');

/** Papers left by an earlier run of these files would make this import a duplicate: find them (a throwaway batch) and delete them. */
async function dropLeftovers(request: APIRequestContext, files: string[]): Promise<void> {
  const b = (await (await request.post('/api/library/imports', { data: { options: {} } })).json()) as ImportBatch;
  for (const f of files) {
    const res = await request.post(`/api/library/imports/${b.id}/files`, { multipart: { file: { name: f.split('/').pop()!, mimeType: f.endsWith('.pdf') ? 'application/pdf' : 'image/jpeg', buffer: readFileSync(f) } } });
    const item = res.ok() ? ((await res.json()) as ImportItem) : null;
    if (item?.state === 'duplicate' && item.duplicate_of) await request.delete(`/api/library/papers/${item.duplicate_of}`);
  }
  await request.post(`/api/library/imports/${b.id}/cancel`);
}

const made = new Set<string>();
let errors: string[] = [];
let chosen: ReturnType<typeof pick> = 'not picked';

test.beforeEach(async ({ page, request }) => {
  const why = await stackReady(request);
  test.skip(!!why, why ?? '');
  chosen = pick();
  test.skip(typeof chosen === 'string', typeof chosen === 'string' ? chosen : '');
  errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
});
test.afterEach(async ({ request }) => {
  for (const pid of made) await request.delete(`/api/library/papers/${pid}`);
  made.clear();
  await dropSessions(request);
});

const card = (page: Page, pid: string) => page.locator(`[data-testid=paper-card][data-paper="${pid}"]`);

/** The question numbers and section names of a paper as the paper view shows them. */
async function shown(page: Page): Promise<{ labels: string[]; sections: string[] }> {
  const labels = await page.locator('[data-testid=question-row]').evaluateAll((els) => els.map((e) => e.getAttribute('data-label') ?? ''));
  const sections = await page.locator('.lib-section[data-section]:not([data-section=""])').evaluateAll((els) => els.map((e) => e.getAttribute('aria-label') ?? ''));
  return { labels, sections };
}
function expected(t: Truth): { labels: string[]; sections: string[] } {
  const used = [...new Set(t.plan.questions.map((q) => q.section).filter((s): s is number => s != null))];
  return { labels: t.plan.questions.map((q) => q.label), sections: used.map((i) => t.plan.sections[i]!.label) };
}

test('import 2 PDFs and a photo group → papers with the truth’s questions → open the p01 question → the panel plays → narrow back', async ({ page, request }) => {
  test.setTimeout(420_000);
  const { a, b, photos } = chosen as Exclude<typeof chosen, string>;
  const files = [a.pdf, b.pdf, ...photos.photos];
  await dropLeftovers(request, files);

  // ---- the import dialog: 2 PDFs and 3 photos (one paper, natural page order)
  await page.goto(HOME);
  await expect(page.getByTestId('library-entry')).toHaveAttribute('aria-current', 'page');
  await page.getByTestId('import-open').click();
  const dialog = page.getByTestId('import-dialog');
  await dialog.getByTestId('import-files').setInputFiles(files);
  await expect(dialog.locator('[data-kind=pdf]')).toHaveCount(2);
  await expect(dialog.locator('[data-kind=photo]')).toHaveCount(photos.photos.length);
  await expect(dialog.getByTestId('redact-names')).toBeChecked();
  const created = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/library/imports');
  await dialog.getByTestId('import-start').click();
  const bid = ((await (await created).json()) as ImportBatch).id;
  await expect(dialog).toHaveCount(0, { timeout: 60_000 });

  // ---- three papers-to-be, shown as being imported
  await expect(page.getByText(/导入中|排队导入/).first()).toBeVisible({ timeout: 10_000 });
  let batch: ImportBatch | null = null;
  await expect
    .poll(
      async () => {
        batch = (await (await request.get(`/api/library/imports/${bid}`)).json()) as ImportBatch;
        for (const it of batch.items) if (it.paper_id) made.add(it.paper_id);
        return batch.status;
      },
      { timeout: 300_000, intervals: [1000, 2000] },
    )
    .toBe('done');
  const items = batch!.items;
  expect(items.map((i) => i.state)).not.toContain('duplicate');
  const pidOf = (file: string): string => items.find((i) => i.name === file.split('/').pop() && i.file_sha === sha(file))!.paper_id!;
  const papers = [
    { pid: pidOf(a.pdf), truth: a.truth },
    { pid: pidOf(b.pdf), truth: b.truth },
    { pid: pidOf(photos.photos[0]!), truth: photos.scanTruth! },
  ];
  expect(new Set(papers.map((p) => p.pid)).size).toBe(3);
  for (const p of papers) await expect(card(page, p.pid)).toBeVisible({ timeout: 15_000 });
  for (const p of papers) await expect(card(page, p.pid)).not.toHaveAttribute('data-status', 'importing', { timeout: 30_000 });

  // ---- each paper view: questions, numbers and sections as in the truth
  for (const p of papers) {
    await card(page, p.pid).click();
    await expect(page).toHaveURL(new RegExp(`/library/${p.pid}\\?voice=local&mic=0$`));
    await expect(page.locator('[data-testid=question-row]').first()).toBeVisible();
    expect(await shown(page), `paper ${p.truth.name}`).toEqual(expected(p.truth));
    await page.getByRole('button', { name: '← 题库' }).click();
  }

  // ---- open the question quoting p01: the panel plays the replayed sample
  const p01 = a.truth.replay!.find((r) => r.fixture === 'p01')!;
  await card(page, papers[0]!.pid).click();
  await expect(page.getByTestId('paper-title')).not.toHaveText(/加载中/);
  const title = (await page.getByTestId('paper-title').textContent())!.trim();
  const row = page.locator(`[data-testid=question-row][data-label="${p01.label}"]`);
  const opened = page.waitForResponse((r) => r.request().method() === 'POST' && /\/api\/library\/questions\/\d+\/open$/.test(r.url()));
  await row.click();
  const session = ((await (await opened).json()) as { session_id: string }).session_id;
  remember(session);
  const panel = page.getByTestId('library-panel');
  await expect(panel).toBeVisible();
  await expect(page).toHaveURL(/[?&]q=\d+/);
  // a replay is ready at once and plays by itself; if the tutor was slower, 开始听课 starts it
  // (the card shows while the replay is being prepared; ready within 15 s of the click, it switches to the lesson and plays
  // without a button, so wait for either)
  await expect(panel).toHaveAttribute('data-phase', /lesson|card/, { timeout: 30_000 });
  const startButton = panel.getByTestId('start-lesson');
  await expect
    .poll(async () => (await panel.getAttribute('data-phase')) === 'lesson' || (await startButton.isVisible()), { timeout: 90_000 })
    .toBe(true);
  if ((await panel.getAttribute('data-phase')) !== 'lesson') await startButton.click();
  await page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true, null, { timeout: 60_000 });
  await page.waitForFunction(() => (window as unknown as { __lt: Hook }).__lt.player.state === 'playing');
  const t0 = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.time);
  await page.waitForFunction((t) => (window as unknown as { __lt: Hook }).__lt.player.time > t + 300, t0);
  await expect(row).toHaveAttribute('aria-selected', 'true');
  await expect(row.locator('.sb-mark')).toHaveText('可以听');

  // ---- the session 「卷名 · 第 n 题」: in the API at once, in the sidebar once the panel is closed
  const sessionTitle = `${title} · 第 ${p01.label} 题`;
  const list = (await (await request.get('/api/sessions')).json()) as { sessions: { id: string; title: string }[] };
  expect(list.sessions.find((s) => s.id === session)?.title).toBe(sessionTitle);
  await page.getByTestId('lesson-close').click();
  await expect(panel).toHaveCount(0);
  await expect(page).not.toHaveURL(/[?&]q=/);
  await expect(page.locator(`[data-session="${session}"] .sb-title`)).toHaveText(sessionTitle);

  // ---- 700 px: the panel covers the list; 「← 题目」 goes back to it; Enter on a row opens it again
  await page.setViewportSize({ width: 700, height: 900 });
  // the sidebar that came back at the desktop width is a drawer now: close it as a learner would (the scrim)
  if (await page.locator('.sb-scrim').isVisible()) await page.locator('.sb-scrim').click({ position: { x: 650, y: 450 } });
  await expect(page.locator('.sb')).toHaveCount(0);
  await row.focus();
  await page.keyboard.press('Enter');
  await expect(panel).toBeVisible();
  await expect(page.locator('.lib-col')).toBeHidden();
  await expect(page.getByTestId('panel-back')).toBeVisible();
  await page.getByTestId('panel-back').click();
  await expect(panel).toHaveCount(0);
  await expect(page.locator('.lib-col')).toBeVisible();
  await expect(row).toBeVisible();
  await expect(page.locator('.sb')).toHaveCount(0); // the drawer stays closed on a narrow screen

  // the library still lists the papers after a reload; the chat home still works
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(HOME);
  for (const p of papers) await expect(card(page, p.pid)).toBeVisible();
  await page.getByTestId('new-session').click();
  await expect(page.getByRole('heading', { name: '今天想弄懂哪道题？' })).toBeVisible();
  await expect(page).toHaveURL(/^[^?]*\/\?voice=local&mic=0$/);
  const after = (await (await request.get('/api/library/papers?limit=100')).json()) as PaperList;
  expect(after.items.filter((x) => made.has(x.id))).toHaveLength(3);
  expect(errors).toEqual([]);
});
