// Review of a paper's split end to end (docs/V09-ARCH.md §3.7, §7.4; §10.3 acceptance 4), against a running stack:
// a 「待校对」 paper → 校对切分 → with the keyboard, merge the question cut at the page break (← to page 1, J to its first
// half, M) and mark a line as the answer (click it, A; ⌘Z undoes it, A again) → 保存 → the paper has one question less,
// the two changed questions have new pictures, the others keep theirs, and 「待校对」 is gone.
//
// The paper is made here: fixtures/tools/make_papers.py renders a two-page PDF whose question 3 runs onto page 2, where a
// stray 「4．」 starts it (so the splitter cuts it in two), numbers 5 7 9 follow (gaps: page 2 is 「待校对」) and question 5
// has a 「提示」 line and a figure (so its row shows the question picture). Needs local Chrome / node (the generator; else the test skips), the tutor with the v0.9c split routes
// and ingest with `POST /papers/{pid}/edit`. No model is called (the split is the rule one; 「让模型再切一次」 is not
// pressed). Run it on a stack of its own (docs/DEVELOPMENT.md: LT_DATA_DIR on a temporary directory, other ports,
// LT_E2E_BASE_URL); the paper it imports is deleted afterwards.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { ImportBatch, PaperDetail } from '@lt/contracts';

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const OUT = process.env.LT_REVIEW_PAPER_DIR ?? join(tmpdir(), 'lt-e2e-review-paper');

const SPEC = {
  name: 'e2e-review',
  acceptance: false,
  covers: ['e2e 校对：跨页题被「4．」切开、缺号 6 8、题里的「提示」行'],
  subject: 'physics',
  page: { size: 'A4', columns: 1, font: 16, lead: 1.9 },
  title: '物理校对练习卷',
  answers: 'none',
  sections: [
    {
      questions: [
        { n: 1, stem: '一物体从静止开始做匀加速直线运动，加速度为2 m/s^2，求它在3 s末的速度．', space: 220 },
        { n: 2, stem: '质量为2 kg的物体放在水平地面上，用10 N的水平拉力拉它，物体与地面间的动摩擦因数为0.2，g取10 m/s^2，求物体的加速度．', space: 220 },
        { n: 3, stem: '小球从离地面高20 m处以10 m/s的速度水平抛出，不计空气阻力，g取10 m/s^2．求小球在空中运动的时间，', space: 120 },
        { n: 4, break: 'page', stem: '以及小球落地点与抛出点之间的水平距离．', space: 120 },
        { n: 5, stem: '一辆汽车以20 m/s的速度匀速行驶，刹车后做匀减速直线运动，加速度大小为5 m/s^2，求刹车后6 s内的位移．\n提示：先求出汽车停下所用的时间．', figure: { kind: 'incline', w: 200, h: 90, angle: 20 }, space: 120 },
        { n: 7, stem: '把一个物体以20 m/s的速度竖直上抛，g取10 m/s^2，求物体上升的最大高度．', space: 120 },
        { n: 9, stem: '一根轻弹簧的劲度系数为200 N/m，用10 N的力拉它，求弹簧的伸长量．', space: 120 },
      ],
    },
  ],
};

const MAKE = `
import importlib.util, json, sys
from pathlib import Path
root, out, spec = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])
s = importlib.util.spec_from_file_location("make_papers", root / "fixtures" / "tools" / "make_papers.py")
mp = importlib.util.module_from_spec(s)
sys.modules["make_papers"] = mp
s.loader.exec_module(mp)
pdf = out / spec["name"] / (spec["name"] + ".pdf")
if not pdf.is_file():
    out.mkdir(parents=True, exist_ok=True)
    mp._render_all([(spec["name"], spec, "e2e")], out, ("pdf",), lambda *a: None)
print(pdf)
`;

/** The PDF of the review paper (made once into OUT), or why it cannot be made. */
function makePaper(): string | { skip: string } {
  const pdf = join(OUT, SPEC.name, `${SPEC.name}.pdf`);
  if (existsSync(pdf)) return pdf;
  try {
    execFileSync('bash', ['scripts/py-ingest', 'python', '-c', MAKE, ROOT, OUT, JSON.stringify(SPEC)], { cwd: ROOT, stdio: 'pipe', timeout: 180_000 });
  } catch (e) {
    return { skip: `cannot render the review paper with fixtures/tools/make_papers.py (needs Chrome, node, playwright-core): ${String(e).slice(0, 200)}` };
  }
  return existsSync(pdf) ? pdf : { skip: 'make_papers.py wrote no PDF' };
}

async function stackReady(request: APIRequestContext): Promise<string | null> {
  const lib = await request.get('/api/library/papers?limit=1').then((r) => r.status(), () => 0);
  if (lib !== 200) return `needs the tutor with the question library API (GET /api/library/papers → ${lib || 'no answer'})`;
  const split = await request.get('/api/library/papers/pp000000000000/split').then((r) => r.status(), () => 0);
  if (split !== 404 && split !== 200) return `needs the v0.9c split routes (GET …/split → ${split})`;
  const body = await request.get('/api/library/papers/pp0000000000ff/split').then((r) => r.json().catch(() => null), () => null);
  if ((body as { detail?: { reason?: string } } | null)?.detail?.reason !== 'no_paper') return 'needs the v0.9c split routes (GET …/split answers no reason)';
  return null;
}

async function importPdf(request: APIRequestContext, pdf: string): Promise<string> {
  for (let attempt = 0; attempt < 2; attempt++) {
    const b = (await (await request.post('/api/library/imports', { data: { options: { redact_names: true } } })).json()) as ImportBatch;
    const item = await (await request.post(`/api/library/imports/${b.id}/files`, { multipart: { file: { name: 'review.pdf', mimeType: 'application/pdf', buffer: readFileSync(pdf) } } })).json();
    if (item.state === 'duplicate' && item.duplicate_of) {
      // an earlier run left it (already reviewed): drop it and import it fresh
      await request.post(`/api/library/imports/${b.id}/cancel`);
      await request.delete(`/api/library/papers/${item.duplicate_of}`);
      continue;
    }
    await request.post(`/api/library/imports/${b.id}/start`);
    for (let i = 0; i < 240; i++) {
      const now = (await (await request.get(`/api/library/imports/${b.id}`)).json()) as ImportBatch;
      if (now.status === 'done') {
        const pid = now.items[0]?.paper_id;
        if (!pid) throw new Error(`import ended without a paper (${now.items[0]?.state} ${now.items[0]?.reason ?? ''})`);
        return pid;
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    throw new Error('the import did not finish in 2 minutes');
  }
  throw new Error('could not import the review paper');
}

const thumbOf = (page: Page, label: string) => page.locator(`[data-testid=question-row][data-label="${label}"] img`);
const materials = (d: PaperDetail): Map<string, string> => new Map(d.questions.map((q) => [q.label, q.material_id ?? '']));

test.describe.serial('library review (v0.9c)', () => {
  let pid = '';

  test.beforeAll(async ({ request }) => {
    const why = await stackReady(request);
    test.skip(!!why, why ?? '');
    const pdf = makePaper();
    test.skip(typeof pdf !== 'string', typeof pdf === 'string' ? '' : pdf.skip);
    pid = await importPdf(request, pdf as string);
  });

  test.afterAll(async ({ request }) => {
    if (pid) await request.delete(`/api/library/papers/${pid}`);
  });

  test('merge the cut question and mark an answer line with the keyboard, then save', async ({ page, request }) => {
    test.setTimeout(90_000);
    const before = (await (await request.get(`/api/library/papers/${pid}`)).json()) as PaperDetail;
    expect(before.paper.status).toBe('review');
    expect(before.questions.map((q) => q.label)).toEqual(['1', '2', '3', '4', '5', '7', '9']);

    await page.goto(`/library/${pid}?voice=local&mic=0`);
    const meta = page.getByTestId('paper-view').locator('.lib-card-meta');
    await expect(meta).toContainText('待校对');
    await expect(page.getByTestId('question-row')).toHaveCount(7);
    await expect(thumbOf(page, '5')).toBeVisible(); // the question with a figure shows its picture
    const thumbBefore = await thumbOf(page, '5').getAttribute('src');

    await page.getByTestId('review-open').click();
    const editor = page.getByTestId('split-editor');
    await expect(editor).toBeVisible();
    await expect(page.getByTestId('rv-sheet')).toHaveAttribute('data-page', '1'); // opens on the 待校对 page
    await expect(page.getByTestId('rv-status')).toContainText('缺号');
    await expect(editor).toHaveAttribute('data-rev', '1');
    await editor.focus();

    // ← to page 1, J to its last question (the first half of question 3), M merges it with 「4」
    await page.keyboard.press('ArrowLeft');
    await expect(page.getByTestId('rv-sheet')).toHaveAttribute('data-page', '0');
    for (let i = 0; i < 4; i++) await page.keyboard.press('j');
    await expect(page.locator('[data-rv-question="q3"]')).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('m');
    await expect(editor).toHaveAttribute('data-rev', '2');
    await expect(page.locator('[data-box="q3"]')).toHaveCount(1);

    // → back to page 2: the merged question's second part is there; mark the 「提示」 line as question 5's answer
    await page.keyboard.press('ArrowRight');
    await expect(page.getByTestId('rv-sheet')).toHaveAttribute('data-page', '1');
    await expect(page.locator('[data-box="q3"]')).toHaveCount(1);
    await expect(page.locator('[data-box="q4"]')).toHaveCount(0);
    const tip = page.locator('[data-line][aria-label^="提示"]');
    await tip.click();
    await page.keyboard.press('a');
    await expect(editor).toHaveAttribute('data-rev', '3');
    await expect(tip).toHaveClass(/answer/);
    // ⌘Z / Ctrl+Z undoes it (back to revision 2), A again
    await page.keyboard.press('ControlOrMeta+z');
    await expect(editor).toHaveAttribute('data-rev', '2');
    await expect(tip).not.toHaveClass(/answer/);
    await tip.click();
    await page.keyboard.press('a');
    await expect(editor).toHaveAttribute('data-rev', '4'); // MAX(rev) + 1: revision 3 stays on file

    await page.getByTestId('rv-save').click();
    await expect(editor).toBeHidden();

    // the paper: one question less, new pictures for 3 and 5, the badge gone
    await expect(page.getByTestId('question-row')).toHaveCount(6);
    await expect(meta).not.toContainText('待校对');
    await expect(meta).toContainText('6 题');
    await expect(page.locator('[data-testid=question-row]')).toHaveCount(6);
    const five = thumbOf(page, '5');
    await expect(five).not.toHaveAttribute('src', thumbBefore ?? '');
    await expect(five).toBeVisible();
    expect(await five.evaluate((img: HTMLImageElement) => img.naturalHeight)).toBeGreaterThan(0);

    const after = (await (await request.get(`/api/library/papers/${pid}`)).json()) as PaperDetail;
    const was = materials(before);
    const now = materials(after);
    expect([...now.keys()]).toEqual(['1', '2', '3', '5', '7', '9']);
    expect(now.get('3')).not.toBe(was.get('3')); // the merged question and question 5 were cropped again
    expect(now.get('5')).not.toBe(was.get('5'));
    for (const l of ['1', '2', '7', '9']) expect(now.get(l)).toBe(was.get(l)); // the others kept their material
    expect(after.paper.status).toBe('ready');
    expect(after.paper.split_rev).toBe(5);
    expect(after.paper.review_pages ?? 0).toBe(0);
    const merged = await (await request.get(`/api/library/questions/${after.questions[2].id}`)).json();
    expect(merged.text).toContain('水平距离');
    const q5 = await (await request.get(`/api/library/questions/${after.questions[3].id}`)).json();
    expect(q5.text).not.toContain('提示');

    // the paper list has no 待校对 on it either
    await page.getByRole('button', { name: '← 题库' }).click();
    const card = page.locator(`[data-paper="${pid}"]`).first();
    await expect(card).toBeVisible();
    await expect(card).not.toContainText('待校对');
  });
});
