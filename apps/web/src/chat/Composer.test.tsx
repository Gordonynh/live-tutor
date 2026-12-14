// The new-problem box with several files (Composer.tsx, v0.9b §7.6) and the cards the chat shows for a paper
// (Thread.tsx: ImportCard, PhotoPicker).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { byTid, click } from '../library/testkit';
import { ProblemComposer } from './Composer';
import { ImportCard, PhotoPicker } from './Thread';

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
});

const flush = (): Promise<void> => act(async () => void (await new Promise((r) => setTimeout(r, 0))));
const pdf = (pages: number, name = 'paper.pdf'): File => {
  const body = `%PDF-1.4\n<< /Type /Pages /Count ${pages} >>\n${Array.from({ length: pages }, () => '<< /Type /Page >>').join('\n')}`;
  return new File([body], name, { type: 'application/pdf' });
};
const png = (name: string): File => new File([new Uint8Array(20)], name, { type: 'image/png' });

async function choose(files: File[]): Promise<void> {
  const input = host.querySelector<HTMLInputElement>('input[type=file]')!;
  Object.defineProperty(input, 'files', { value: files, configurable: true });
  await act(async () => void input.dispatchEvent(new Event('change', { bubbles: true })));
  await flush();
}

function mount(onSend = vi.fn(), onImport = vi.fn()): { onSend: typeof onSend; onImport: typeof onImport } {
  act(() => root.render(<ProblemComposer busy={false} error="" onSend={onSend} onImport={onImport} readFirst={false} onReadFirst={() => {}} />));
  return { onSend, onImport };
}
const send = (): void => click(host.querySelector<HTMLButtonElement>('button[type=submit]')!);

describe('ProblemComposer with several files', () => {
  it('the file input takes several files', () => {
    mount();
    expect(host.querySelector<HTMLInputElement>('input[type=file]')!.multiple).toBe(true);
  });

  it('one photo: no hint, it is sent as before', async () => {
    const { onSend, onImport } = mount();
    await choose([png('a.png')]);
    expect(host.querySelector('[data-testid=paper-hint]')).toBeNull();
    send();
    expect(onSend).toHaveBeenCalledWith({ file: expect.objectContaining({ name: 'a.png' }) });
    expect(onImport).not.toHaveBeenCalled();
  });

  it('two files: 「这像是试卷」; 导入题库 imports them all, and so does the send button (the default)', async () => {
    const { onSend, onImport } = mount();
    await choose([png('a.png'), png('b.png')]);
    expect(byTid(host, 'paper-hint').textContent).toContain('这像是试卷。导入题库，切成一道道题？');
    expect(byTid(host, 'attached-file').textContent).toContain('a.png 等 2 个文件');
    click(byTid(host, 'paper-import'));
    expect(onImport).toHaveBeenCalledWith([expect.objectContaining({ name: 'a.png' }), expect.objectContaining({ name: 'b.png' })]);
    send();
    expect(onImport).toHaveBeenCalledTimes(2);
    expect(onSend).not.toHaveBeenCalled();
  });

  it('a PDF of 3 pages is a paper, 只讲这一份 sends it as one problem; of 2 pages it is not', async () => {
    const { onSend } = mount();
    await choose([pdf(3)]);
    expect(host.querySelector('[data-testid=paper-hint]')).not.toBeNull();
    expect(byTid(host, 'paper-only-one').textContent).toBe('只讲这一份');
    click(byTid(host, 'paper-only-one'));
    expect(onSend).toHaveBeenCalledWith({ file: expect.objectContaining({ name: 'paper.pdf' }) });
    await choose([pdf(2, 'short.pdf')]);
    expect(host.querySelector('[data-testid=paper-hint]')).toBeNull();
  });

  it('removing the attachment takes the hint away', async () => {
    mount();
    await choose([png('a.png'), png('b.png')]);
    click(host.querySelector<HTMLButtonElement>('[aria-label=去掉附件]')!);
    expect(host.querySelector('[data-testid=paper-hint]')).toBeNull();
    expect(host.querySelector('[data-testid=attached-file]')).toBeNull();
  });

  it('without onImport it stays a single-file box', () => {
    act(() => root.render(<ProblemComposer busy={false} error="" onSend={() => {}} readFirst={false} onReadFirst={() => {}} />));
    expect(host.querySelector<HTMLInputElement>('input[type=file]')!.multiple).toBe(false);
  });
});

describe('ImportCard', () => {
  it('progress, the way to the library, dismiss', () => {
    const open = vi.fn();
    const dismiss = vi.fn();
    act(() => root.render(<ImportCard title="正在导入题库" text="已读 3/12 页，已切出 5 题" running onOpen={open} onDismiss={dismiss} />));
    const card = byTid(host, 'import-card');
    expect(card.dataset.running).toBe('1');
    expect(card.textContent).toContain('已读 3/12 页，已切出 5 题');
    expect(card.querySelector('.spin')).not.toBeNull();
    click(byTid(host, 'import-open-library'));
    expect(open).toHaveBeenCalled();
    click([...card.querySelectorAll('button')].find((b) => b.textContent === '知道了')!);
    expect(dismiss).toHaveBeenCalled();
  });
});

describe('PhotoPicker', () => {
  const qs = [1, 2, 3].map((n) => ({ id: n * 10, label: String(n), thumb: `/api/materials/m${n}/pages/0.png`, excerpt: `第 ${n} 题` }));
  it('「这张图里有 3 道题，讲哪一道？」: a click on a question picks it', () => {
    const on = { pick: vi.fn(), all: vi.fn(), whole: vi.fn(), cancel: vi.fn() };
    act(() => root.render(<PhotoPicker questions={qs} busy={false} error="" onPick={on.pick} onAll={on.all} onWhole={on.whole} onCancel={on.cancel} />));
    expect(host.querySelector('strong')!.textContent).toBe('这张图里有 3 道题，讲哪一道？');
    const items = [...host.querySelectorAll<HTMLElement>('[data-testid=picker-q]')];
    expect(items.map((i) => i.dataset.label)).toEqual(['1', '2', '3']);
    expect(items[1]!.querySelector('img')!.getAttribute('src')).toBe('/api/materials/m2/pages/0.png');
    click(items[1]!);
    expect(on.pick).toHaveBeenCalledWith(qs[1]);
    click(byTid(host, 'picker-all'));
    click(byTid(host, 'picker-whole'));
    expect([on.all, on.whole].map((f) => f.mock.calls.length)).toEqual([1, 1]);
  });
  it('busy disables everything, an error is shown, a question without a picture shows its text', () => {
    act(() => root.render(<PhotoPicker questions={[{ id: 1, label: '1', excerpt: '求二面角' }]} busy error="没有打开" onPick={() => {}} onAll={() => {}} onWhole={() => {}} onCancel={() => {}} />));
    expect(byTid<HTMLButtonElement>(host, 'picker-q').disabled).toBe(true);
    expect(byTid<HTMLButtonElement>(host, 'picker-all').disabled).toBe(true);
    expect(host.querySelector('[role=alert]')!.textContent).toBe('没有打开');
    expect(byTid(host, 'picker-q').textContent).toContain('求二面角');
  });
});
