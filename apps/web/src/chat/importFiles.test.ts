// Papers and multi-question photos sent from the chat (paperHint.ts, importFiles.ts), against mocked /api/library.
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ImportBatch, ImportItem, ProbeResult } from '@lt/contracts';
import { batch, detail, mockFetch, question, type Call } from '../library/testkit';
import { confidentMulti, importAndPrep, importFiles, importSummary, probePhoto } from './importFiles';
import { looksLikePaper, pdfPagesIn } from './paperHint';

afterEach(() => vi.unstubAllGlobals());

const enc = (s: string): Uint8Array => new TextEncoder().encode(s);
const file = (name: string, type = '', size = 10): File => new File([new Uint8Array(size)], name, { type });

describe('「这像是试卷」', () => {
  it('counts the page objects of a PDF, else the largest /Count, else does not know', () => {
    expect(pdfPagesIn(enc('<< /Type /Pages /Count 3 /Kids [1 0 R] >> << /Type /Page /Parent 2 0 R >> << /Type/Page >> << /Type /Page >>'))).toBe(3);
    expect(pdfPagesIn(enc('<< /Type /Catalog >> << /Count 7 /Type /Pages >>'))).toBe(7);
    expect(pdfPagesIn(enc('%PDF-1.7 stream…'))).toBeNull();
  });
  it('several files, or a PDF of more than 2 pages, is a paper; one photo or a short PDF is not', () => {
    expect(looksLikePaper([file('a.png', 'image/png'), file('b.png', 'image/png')], null)).toBe(true);
    expect(looksLikePaper([file('a.png', 'image/png')], null)).toBe(false);
    expect(looksLikePaper([file('a.pdf', 'application/pdf')], 3)).toBe(true);
    expect(looksLikePaper([file('a.pdf', 'application/pdf')], 2)).toBe(false);
    // unknown page count: only a big file counts
    expect(looksLikePaper([file('a.pdf', 'application/pdf', 100)], null)).toBe(false);
    expect(looksLikePaper([file('a.pdf', 'application/pdf', 3 * 1024 * 1024)], null)).toBe(true);
    expect(looksLikePaper([], null)).toBe(false);
  });
});

const item = (over: Partial<ImportItem> = {}): ImportItem => ({ batch_id: 'ib000000000001', ord: 0, kind: 'photo', name: 'a.png', bytes: 1, file_sha: 'x', state: 'queued', ...over });

describe('importFiles', () => {
  it('one batch: each PDF a paper, the photos one paper in file-name order, started', async () => {
    const calls: Call[] = mockFetch([
      ['POST', /\/imports$/, () => ({ json: batch() })],
      ['POST', /\/imports\/ib000000000001\/files$/, () => ({ json: item() })],
      ['POST', /\/start$/, () => ({ json: batch({ status: 'running' }) })],
    ]);
    const r = await importFiles([file('第10页.jpg', 'image/jpeg'), file('卷.pdf', 'application/pdf'), file('第2页.jpg', 'image/jpeg'), file('a.docx')]);
    expect(calls[0]!.body).toEqual({ options: { redact_names: true, photos: 'one' } });
    const uploads = calls.filter((c) => c.url.endsWith('/files')).map((c) => [(c.body as FormData).get('file') instanceof File ? ((c.body as FormData).get('file') as File).name : '', (c.body as FormData).get('group')]);
    expect(uploads).toEqual([['卷.pdf', null], ['第2页.jpg', 'photos-ib000000000001'], ['第10页.jpg', 'photos-ib000000000001']]);
    expect(r.rejected).toEqual([{ name: 'a.docx', error: 'Word 试卷请另存为 PDF 再导入' }]);
    expect(r.batch.status).toBe('running');
  });

  it('nothing importable is an error; a failed upload cancels the batch', async () => {
    mockFetch([]);
    await expect(importFiles([file('a.docx')])).rejects.toThrow('Word');
    const calls = mockFetch([
      ['POST', /\/imports$/, () => ({ json: batch() })],
      ['POST', /\/files$/, () => ({ status: 413, json: { detail: 'too big' } })],
      ['POST', /\/cancel$/, () => ({ json: batch({ status: 'cancelled' }) })],
    ]);
    await expect(importFiles([file('a.pdf', 'application/pdf')])).rejects.toThrow();
    expect(calls.some((c) => c.url.endsWith('/cancel'))).toBe(true);
  });

  it('importSummary: running pages and questions, then papers, duplicates, failures', () => {
    const run: ImportBatch = batch({ items: [item({ state: 'running', paper_id: 'pp1', pages_done: 3, pages_total: 12, questions: 5 }), item({ ord: 1, state: 'queued' })] });
    expect(importSummary(run)).toMatchObject({ running: true, text: '已读 3/12 页，已切出 5 题' });
    const done: ImportBatch = batch({ status: 'done', items: [item({ state: 'done', paper_id: 'pp1', questions: 19 }), item({ ord: 1, state: 'duplicate', duplicate_of: 'pp9' }), item({ ord: 2, state: 'failed', reason: 'x' })] });
    expect(importSummary(done)).toMatchObject({ running: false, text: '1 份卷，共 19 题，1 份已在题库，1 份没导入成功', papers: 1, questions: 19 });
  });
});

describe('probePhoto', () => {
  const probe = (n: number, over: Partial<ProbeResult> = {}): ProbeResult => ({
    questions: Array.from({ length: n }, (_, i) => ({ label: String(i + 1), text: `第${i + 1}题`, material_id: `m00000000000${i}`, thumb: `/api/materials/m00000000000${i}/pages/0.png`, confidence: 0.95 })),
    pages: 1,
    confidence: 0.9,
    ...over,
  });
  const api = (r: ProbeResult | number): Call[] => mockFetch([['POST', /\/api\/library\/probe$/, () => (typeof r === 'number' ? { status: r, json: { detail: 'x' } } : { json: r })]]);

  it('3 confident questions: one call, no paper, the questions in order', async () => {
    const calls = api(probe(3));
    const r = await probePhoto(file('IMG.png', 'image/png'));
    expect(r.kind).toBe('multi');
    if (r.kind !== 'multi') return;
    expect(r.questions.map((q) => q.label)).toEqual(['1', '2', '3']);
    expect(calls).toHaveLength(1); // no import batch, nothing to delete afterwards
    expect(calls[0]!.url).toMatch(/\/api\/library\/probe$/);
    expect((calls[0]!.body as FormData).get('file')).toBeInstanceOf(File);
  });

  it('one question, a doubtful split, or a question that could not be cropped is just `single`', async () => {
    api(probe(1));
    expect((await probePhoto(file('IMG.png', 'image/png'))).kind).toBe('single');
    api(probe(3, { confidence: 0.5 }));
    expect((await probePhoto(file('IMG.png', 'image/png'))).kind).toBe('single');
    const bad = probe(3);
    bad.questions[1]!.material_id = null;
    api(bad);
    expect((await probePhoto(file('IMG.png', 'image/png'))).kind).toBe('single');
  });

  it('a failed probe, or no library API, is `single`', async () => {
    api(502);
    expect((await probePhoto(file('a.png', 'image/png'))).kind).toBe('single');
    mockFetch([]);
    expect((await probePhoto(file('a.png', 'image/png'))).kind).toBe('single');
  });

  it('confidentMulti wants 2+ questions, all cropped, and a split with ≥ 0.8', () => {
    expect(confidentMulti(probe(2))).toBe(true);
    expect(confidentMulti(probe(1))).toBe(false);
    expect(confidentMulti(probe(2, { confidence: 0.79 }))).toBe(false);
    expect(confidentMulti(probe(2, { confidence: null }))).toBe(false);
  });
});

describe('importAndPrep (「都要」)', () => {
  it('imports the photo as a paper, waits for it, queues its questions', async () => {
    const states: ImportItem['state'][] = ['running', 'done'];
    const calls = mockFetch([
      ['POST', /\/imports$/, () => ({ json: batch() })],
      ['POST', /\/files$/, () => ({ json: item() })],
      ['POST', /\/start$/, () => ({ json: batch({ status: 'running' }) })],
      ['GET', /\/imports\/ib000000000001$/, () => ({ json: batch({ items: [item({ state: states.length > 1 ? states.shift()! : states[0]!, paper_id: 'pp0000000000aa' })] }) })],
      ['GET', /\/papers\/pp0000000000aa$/, () => ({ json: detail({ questions: [question(1), question(2), question(3)] }) })],
      ['POST', /\/prep$/, () => ({ json: { batch_id: 'pb000000000001', queued: 3, reused: 0, skipped: 0, cap: null } })],
    ]);
    const r = await importAndPrep(file('IMG.png', 'image/png'));
    expect(r).toEqual({ questions: 3, queued: 3 });
    expect(calls.find((c) => c.url.endsWith('/prep'))!.body).toMatchObject({ paper_id: 'pp0000000000aa', only_missing: true });
  });

  it('too slow: null, and nothing is queued', async () => {
    const calls = mockFetch([
      ['POST', /\/imports$/, () => ({ json: batch() })],
      ['POST', /\/files$/, () => ({ json: item() })],
      ['POST', /\/start$/, () => ({ json: batch({ status: 'running' }) })],
      ['GET', /\/imports\/ib000000000001$/, () => ({ json: batch({ items: [item({ state: 'running' })] }) })],
    ]);
    let t = 0;
    expect(await importAndPrep(file('a.png', 'image/png'), 1000, () => (t += 600))).toBeNull();
    expect(calls.some((c) => c.url.endsWith('/prep'))).toBe(false);
  });
});
