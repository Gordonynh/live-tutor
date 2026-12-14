// Papers and multi-question photos sent from the chat (paperHint.ts, importFiles.ts), against mocked /api/library.
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ImportBatch, ImportItem, PaperDetail } from '@lt/contracts';
import { batch, detail, mockFetch, question, type Call } from '../library/testkit';
import { confidentMulti, importFiles, importSummary, probePhoto } from './importFiles';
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
  const split = (n: number, conf = 0.9): PaperDetail =>
    detail({
      paper: { ...detail().paper, id: 'pp0000000000aa', title: 'IMG_2031' },
      questions: Array.from({ length: n }, (_, i) => question(i + 1, { paper_id: 'pp0000000000aa', ord: i })),
      pages: [{ n: 0, w: 1000, h: 1400, status: 'done', confidence: conf }],
    });
  function api(paperDetail: PaperDetail, over: { states?: ImportItem['state'][]; dup?: boolean } = {}): Call[] {
    const states = [...(over.states ?? ['running', 'done'])];
    return mockFetch([
      ['POST', /\/imports$/, () => ({ json: batch() })],
      ['POST', /\/files$/, () => ({ json: over.dup ? item({ state: 'duplicate', duplicate_of: 'pp0000000000aa' }) : item() })],
      ['POST', /\/start$/, () => ({ json: batch({ status: 'running' }) })],
      ['GET', /\/imports\/ib000000000001$/, () => ({ json: batch({ items: [item({ state: states.length > 1 ? states.shift()! : states[0]!, paper_id: 'pp0000000000aa' })] }) })],
      ['GET', /\/papers\/pp0000000000aa$/, () => ({ json: paperDetail })],
      ['DELETE', /\/papers\/pp0000000000aa$/, () => ({ status: 204 })],
      ['POST', /\/cancel$/, () => ({ json: batch({ status: 'cancelled' }) })],
    ]);
  }

  it('3 confident questions: the photo stays and the questions come back in paper order', async () => {
    const calls = api(split(3));
    const r = await probePhoto(file('IMG.png', 'image/png'));
    expect(r.kind).toBe('multi');
    if (r.kind !== 'multi') return;
    expect(r).toMatchObject({ paperId: 'pp0000000000aa', title: 'IMG_2031', created: true });
    expect(r.questions.map((q) => q.id)).toEqual([1, 2, 3]);
    expect(calls[0]!.body).toEqual({ options: { redact_names: true, photos: 'each' } });
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);
  });

  it('one question, or a doubtful split: the probe paper is deleted again and the chat goes on as before', async () => {
    let calls = api(split(1));
    expect((await probePhoto(file('IMG.png', 'image/png'))).kind).toBe('single');
    expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/papers/pp0000000000aa'))).toBe(true);
    calls = api(split(3, 0.5));
    expect((await probePhoto(file('IMG.png', 'image/png'))).kind).toBe('single');
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true);
  });

  it('a photo already in the library is probed without importing it again, and is never deleted', async () => {
    const calls = api(split(3), { dup: true });
    const r = await probePhoto(file('IMG.png', 'image/png'));
    expect(r).toMatchObject({ kind: 'multi', created: false });
    expect(calls.some((c) => c.url.endsWith('/start'))).toBe(false);
    api(split(1), { dup: true });
    const calls2 = api(split(1), { dup: true });
    expect((await probePhoto(file('IMG.png', 'image/png'))).kind).toBe('single');
    expect(calls2.some((c) => c.method === 'DELETE')).toBe(false);
  });

  it('a failed or too slow import, or no library API, is just `single`', async () => {
    api(split(3), { states: ['running', 'failed'] });
    expect((await probePhoto(file('a.png', 'image/png'))).kind).toBe('single');
    const calls = api(split(3), { states: ['running'] });
    let t = 0;
    expect((await probePhoto(file('a.png', 'image/png'), 1000, () => (t += 600))).kind).toBe('single');
    expect(calls.some((c) => c.url.endsWith('/cancel'))).toBe(true);
    mockFetch([]);
    expect((await probePhoto(file('a.png', 'image/png'))).kind).toBe('single');
  });

  it('confidentMulti wants 2+ questions and every page split with ≥ 0.8', () => {
    expect(confidentMulti(split(2))).toBe(true);
    expect(confidentMulti(split(1))).toBe(false);
    expect(confidentMulti(split(2, 0.79))).toBe(false);
    expect(confidentMulti({ ...split(2), pages: [{ n: 0, w: 1, h: 1, status: 'failed' }] })).toBe(false);
    expect(confidentMulti({ ...split(2), pages: [{ n: 0, w: 1, h: 1, status: 'done' }] })).toBe(false);
  });
});
