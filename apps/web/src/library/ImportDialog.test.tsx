// The import dialog (ImportDialog.tsx): sorting the added files, the photo group order, rejected files, the upload
// sequence (batch → files in order, the photo group under one group key → text → start) and errors.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ImportItem } from '@lt/contracts';
import { ImportDialog, sortAdded } from './ImportDialog';
import { batch, flush, mockFetch } from './testkit';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const file = (name: string, type: string, size = 10): File => {
  const f = new File(['x'], name, { type });
  Object.defineProperty(f, 'size', { value: size });
  return f;
};
const button = (text: string): HTMLButtonElement => [...host.querySelectorAll('button')].find((b) => b.textContent?.startsWith(text))!;
const names = (sel: string): string[] => [...host.querySelectorAll(`${sel} .lib-fname`)].map((n) => n.textContent!);

describe('sortAdded', () => {
  it('PDFs, photos in natural order, and the rejected ones with a reason', () => {
    const s = sortAdded([
      file('第10页.jpg', 'image/jpeg'),
      file('卷.pdf', 'application/pdf'),
      file('第2页.jpg', 'image/jpeg'),
      file('试卷.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
      file('大.pdf', 'application/pdf', 101 * 1024 * 1024),
      file('笔记.txt', 'text/plain'),
    ]);
    expect(s.pdfs.map((e) => e.file.name)).toEqual(['卷.pdf']);
    expect(s.photos.map((e) => e.file.name)).toEqual(['第2页.jpg', '第10页.jpg']);
    expect(s.rejected.map((r) => [r.name, r.error])).toEqual([
      ['试卷.docx', 'Word 试卷请另存为 PDF 再导入'],
      ['大.pdf', '超过 100 MB'],
      ['笔记.txt', '只能导入 PDF 和照片'],
    ]);
  });
});

describe('ImportDialog', () => {
  it('dropped files are listed; photos can be reordered; 开始导入 uploads in that order and starts', async () => {
    const uploads: string[] = [];
    let ord = 0;
    const calls = mockFetch([
      ['POST', /\/api\/library\/imports$/, () => ({ json: batch({ status: 'open' }) })],
      [
        'POST',
        /\/imports\/ib000000000001\/files$/,
        (body) => {
          const f = (body as FormData).get('file') as File;
          uploads.push(`${f.name}|${(body as FormData).get('group') ?? ''}`);
          const item: ImportItem = { batch_id: 'ib000000000001', ord: ord++, kind: f.name.endsWith('.pdf') ? 'pdf' : 'photo', name: f.name, bytes: 1, file_sha: 'aa', state: 'queued' };
          return { json: item };
        },
      ],
      ['POST', /\/imports\/ib000000000001\/start$/, () => ({ json: batch() })],
    ]);
    const onStarted = vi.fn();
    const files = [file('b.pdf', 'application/pdf'), file('p3.png', 'image/png'), file('p1.png', 'image/png'), file('a.pdf', 'application/pdf'), file('p2.png', 'image/png')];
    act(() => root.render(<ImportDialog initialFiles={files} onClose={vi.fn()} onStarted={onStarted} />));
    expect(host.querySelector('[role=dialog]')!.getAttribute('aria-modal')).toBe('true');
    expect(names('[data-kind=pdf]')).toEqual(['b.pdf', 'a.pdf']);
    expect(names('[data-kind=photo]')).toEqual(['p1.png', 'p2.png', 'p3.png']);
    expect([...host.querySelectorAll('.lib-page')].map((p) => p.textContent)).toEqual(['第 1 页', '第 2 页', '第 3 页']);
    expect(button('开始导入').textContent).toBe('开始导入（3 份卷）');
    // move p3 up: p1 p3 p2
    act(() => host.querySelector<HTMLButtonElement>('[aria-label="p3.png 上移"]')!.click());
    expect(names('[data-kind=photo]')).toEqual(['p1.png', 'p3.png', 'p2.png']);
    expect((host.querySelector('[data-testid=redact-names]') as HTMLInputElement).checked).toBe(true);

    act(() => button('开始导入').click());
    await flush();
    await flush();
    expect(calls[0]).toMatchObject({ method: 'POST', url: '/api/library/imports', body: { options: { redact_names: true, photos: 'one' } } });
    expect(uploads).toEqual(['b.pdf|', 'a.pdf|', 'p1.png|photos-ib000000000001', 'p3.png|photos-ib000000000001', 'p2.png|photos-ib000000000001']);
    expect(calls.at(-1)!.url).toBe('/api/library/imports/ib000000000001/start');
    expect(onStarted).toHaveBeenCalledTimes(1);
    expect(onStarted.mock.calls[0]![1]).toHaveLength(5);
  });

  it('每张一份: no group, photos=each; the redaction switch can be turned off; pasted text goes along', async () => {
    const groups: (string | null)[] = [];
    const calls = mockFetch([
      ['POST', /\/api\/library\/imports$/, () => ({ json: batch({ status: 'open' }) })],
      ['POST', /\/files$/, (body) => (groups.push((body as FormData).get('group') as string | null), { json: { batch_id: 'ib000000000001', ord: 0, kind: 'photo', name: 'x', bytes: 1, file_sha: 'a', state: 'queued' } })],
      ['POST', /\/text$/, () => ({ json: { batch_id: 'ib000000000001', ord: 2, kind: 'text', name: '月考', bytes: 1, file_sha: 'b', state: 'queued' } })],
      ['POST', /\/start$/, () => ({ json: batch() })],
    ]);
    act(() => root.render(<ImportDialog initialFiles={[file('1.jpg', 'image/jpeg'), file('2.jpg', 'image/jpeg')]} onClose={vi.fn()} onStarted={vi.fn()} />));
    act(() => [...host.querySelectorAll<HTMLInputElement>('input[type=radio]')][1]!.click());
    expect(button('开始导入').textContent).toBe('开始导入（2 份卷）');
    act(() => host.querySelector<HTMLInputElement>('[data-testid=redact-names]')!.click());
    act(() => [...host.querySelectorAll<HTMLButtonElement>('[role=tab]')][1]!.click());
    const area = host.querySelector('textarea')!;
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!;
    act(() => {
      setValue.call(area, '1. 已知集合 A={1,2}\n2. 求函数的定义域');
      area.dispatchEvent(new Event('input', { bubbles: true }));
    });
    expect(button('开始导入').textContent).toBe('开始导入（3 份卷）');
    act(() => button('开始导入').click());
    await flush();
    await flush();
    expect(calls[0]!.body).toEqual({ options: { redact_names: false, photos: 'each' } });
    expect(groups).toEqual([null, null]);
    expect(calls.find((c) => c.url.endsWith('/text'))!.body).toEqual({ text: '1. 已知集合 A={1,2}\n2. 求函数的定义域', title: null });
  });

  it('a refused upload says why, cancels the batch and keeps the dialog', async () => {
    const calls = mockFetch([
      ['POST', /\/api\/library\/imports$/, () => ({ json: batch({ status: 'open' }) })],
      ['POST', /\/files$/, () => ({ status: 413, json: { detail: { reason: 'too_large', message: 'too large' } } })],
      ['POST', /\/cancel$/, () => ({ json: batch({ status: 'cancelled' }) })],
    ]);
    const onStarted = vi.fn();
    act(() => root.render(<ImportDialog initialFiles={[file('a.pdf', 'application/pdf')]} onClose={vi.fn()} onStarted={onStarted} />));
    act(() => button('开始导入').click());
    await flush();
    await flush();
    expect(host.querySelector('[role=alert]')!.textContent).toContain('PDF 最多 100 MB');
    expect(calls.some((c) => c.url.endsWith('/cancel'))).toBe(true);
    expect(onStarted).not.toHaveBeenCalled();
    expect(button('开始导入').disabled).toBe(false);
  });

  it('Escape and 取消 close it; nothing to import keeps 开始导入 off', () => {
    const onClose = vi.fn();
    act(() => root.render(<ImportDialog onClose={onClose} onStarted={vi.fn()} />));
    expect(button('开始导入').disabled).toBe(true);
    act(() => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })));
    expect(onClose).toHaveBeenCalledTimes(1);
    act(() => button('取消').click());
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
