// The new-problem box with several files (Composer.tsx, v0.9b §7.6) and the cards the chat shows for a paper
// (Thread.tsx: ImportCard, PhotoPicker). v1.3 (WP13-8): the route guess and its buttons, the chat box under a thread.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { byTid, click } from '../library/testkit';
import { ChatComposer, ProblemComposer, ROUTE_TEXT, routeOf } from './Composer';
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

// ---------------------------------------------------------------- v1.3 (WP13-8, docs/V13-ARCH.md §1.3, §5.2)

describe('routeOf', () => {
  it('problems go to a lesson, questions about notions and methods to a chat', () => {
    const lesson = [
      '如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，PA⊥底面 ABCD，PA=2。\n(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。',
      '已知等差数列 a_1=2，公差 3，求 a_10，为什么这样求',
      '证明根号 2 是无理数',
      '下列函数中是奇函数的是 A. y=x² B. y=x³ C. y=|x| D. y=2^x',
      '设 f(x) 是二次函数 (1) 写出顶点 (2) 写出对称轴',
      '一个长方形长 12 厘米宽 8 厘米，它的面积和周长分别是多少？',
      '某常染色体隐性遗传病，I-1 与 I-2 表现正常，生有患病女儿 II-1 和正常儿子 II-2。II-2 与一个基因型为 aa 的患病女性结婚，求他们生一个患病孩子的概率。',
      '',
    ];
    const chat = ['什么是二面角，和线面角有什么区别？', '出一道题练练', '洛必达法则什么时候能用', '我总是记不住 3 个公式', 'A 和 B 有什么区别'];
    expect(lesson.map(routeOf)).toEqual(lesson.map(() => 'lesson'));
    expect(chat.map(routeOf)).toEqual(chat.map(() => 'chat'));
  });
});

describe('ProblemComposer: the route buttons', () => {
  const typeIn = (text: string): void => {
    const ta = host.querySelector<HTMLTextAreaElement>('textarea')!;
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(ta, text);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    });
  };
  const routeOn = (): string => byTid(host, 'route-buttons').dataset.route!;
  const mountChat = (available = true) => {
    const onSend = vi.fn();
    const onChat = vi.fn();
    act(() => root.render(<ProblemComposer busy={false} error="" onSend={onSend} onImport={() => {}} readFirst={false} onReadFirst={() => {}} chat={{ available, onChat }} />));
    return { onSend, onChat };
  };

  it('follow the text; the submit button says what will happen', () => {
    const { onChat, onSend } = mountChat();
    expect(routeOn()).toBe('lesson');
    typeIn('什么是二面角');
    expect(routeOn()).toBe('chat');
    expect(byTid(host, 'route-chat').getAttribute('aria-checked')).toBe('true');
    expect(host.querySelector('button[type=submit]')!.getAttribute('aria-label')).toBe('发送');
    typeIn('已知 a=2，求 a 的平方');
    expect(routeOn()).toBe('lesson');
    expect(host.querySelector('button[type=submit]')!.getAttribute('aria-label')).toBe('开始备课');
    send();
    expect(onSend).toHaveBeenCalledWith({ text: '已知 a=2，求 a 的平方' });
    typeIn('什么是二面角');
    send();
    expect(onChat).toHaveBeenCalledWith('什么是二面角');
  });

  it('a hand-picked route sticks while there is text, and is forgotten with it', () => {
    const { onSend, onChat } = mountChat();
    typeIn('什么是二面角');
    click(byTid(host, 'route-lesson'));
    typeIn('什么是二面角呢');
    expect(routeOn()).toBe('lesson');
    send();
    expect(onSend).toHaveBeenCalledWith({ text: '什么是二面角呢' });
    expect(onChat).not.toHaveBeenCalled();
    typeIn('');
    typeIn('什么是线面角');
    expect(routeOn()).toBe('chat');
  });

  it('a photo only goes to lesson prep', async () => {
    const { onSend, onChat } = mountChat();
    typeIn('什么是二面角');
    await choose([png('a.png')]);
    expect(routeOn()).toBe('lesson');
    expect(byTid<HTMLButtonElement>(host, 'route-chat').disabled).toBe(true);
    expect(byTid(host, 'route-chat').title).toBe(ROUTE_TEXT.fileOnly);
    send();
    expect(onSend).toHaveBeenCalledWith({ file: expect.objectContaining({ name: 'a.png' }) });
    expect(onChat).not.toHaveBeenCalled();
  });

  it('without a chat model 「先聊聊」 is greyed out and says why; everything typed is a problem', () => {
    const { onSend } = mountChat(false);
    typeIn('什么是二面角');
    expect(routeOn()).toBe('lesson');
    expect(byTid<HTMLButtonElement>(host, 'route-chat').disabled).toBe(true);
    expect(byTid(host, 'route-buttons').textContent).toContain(ROUTE_TEXT.noModel);
    send();
    expect(onSend).toHaveBeenCalledWith({ text: '什么是二面角' });
  });

  it('without the chat prop there are no route buttons (as before)', () => {
    mount();
    expect(host.querySelector('[data-testid=route-buttons]')).toBeNull();
    expect(host.querySelector('button[type=submit]')!.getAttribute('aria-label')).toBe('开始备课');
  });
});

describe('ChatComposer', () => {
  it('sends trimmed text; while a turn runs an empty box offers 停止', () => {
    const onSend = vi.fn();
    const onStop = vi.fn();
    act(() => root.render(<ChatComposer enabled running={false} placeholder="接着聊" onSend={onSend} onStop={onStop} />));
    const ta = host.querySelector<HTMLTextAreaElement>('textarea')!;
    expect(ta.getAttribute('aria-label')).toBe('提问');
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(ta, '  为什么  ');
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    });
    send();
    expect(onSend).toHaveBeenCalledWith('为什么');
    act(() => root.render(<ChatComposer enabled running placeholder="接着聊" onSend={onSend} onStop={onStop} />));
    click(byTid(host, 'chat-stop'));
    expect(onStop).toHaveBeenCalled();
  });
});
