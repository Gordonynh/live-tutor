// Renders /settings against the in-memory stand-in of /api/settings/* (fakeServer.ts) through a stubbed
// fetch. No testing library: react-dom/client + act, and DOM events the way React listens for them.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { addEnvConnection, fakeFetch, fakeState, MOCK_KEY, type FakeState } from './fakeServer';
import { SettingsPage } from './SettingsPage';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let state: FakeState;
let root: Root;
let host: HTMLDivElement;

beforeEach(() => {
  state = fakeState();
  vi.stubGlobal('fetch', fakeFetch(state));
  host = document.createElement('div');
  document.body.append(host);
});
afterEach(() => {
  act(() => root?.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const settle = async (): Promise<void> => {
  for (let i = 0; i < 5; i++) await act(async () => void (await new Promise((r) => setTimeout(r, 0))));
};

async function mount(): Promise<void> {
  root = createRoot(host);
  await act(async () => root.render(<SettingsPage />));
  await settle();
}

const $ = <T extends Element = HTMLElement>(sel: string, from: ParentNode = host): T => {
  const el = from.querySelector<T>(sel);
  if (!el) throw new Error(`no ${sel}`);
  return el;
};
const byText = (text: string, sel = 'button', from: ParentNode = host): HTMLElement => {
  const el = [...from.querySelectorAll<HTMLElement>(sel)].find((e) => e.textContent?.includes(text));
  if (!el) throw new Error(`no ${sel} with ${text}`);
  return el;
};
const field = (label: string, from: ParentNode = host): HTMLInputElement => {
  const l = byText(label, 'label', from) as HTMLLabelElement;
  return (l.htmlFor ? from.querySelector(`[id="${l.htmlFor}"]`) : l.querySelector('input')) as HTMLInputElement;
};
async function type(el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string): Promise<void> {
  const proto = Object.getPrototypeOf(el) as object;
  Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(el, value);
  await act(async () => void el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true })));
}
async function click(el: HTMLElement): Promise<void> {
  await act(async () => el.click());
  await settle();
}
const roleRow = (role: string): HTMLElement => $(`[data-role="${role}"]`);
const options = (sel: HTMLSelectElement): string[] => [...sel.options].slice(1).map((o) => o.textContent ?? '');

async function addMockConnection(url = 'http://127.0.0.1:7871/openai/v1', key = MOCK_KEY): Promise<void> {
  await click(byText('添加连接'));
  const form = $('form[aria-label="添加连接"]');
  await type(field('服务商', form) as unknown as HTMLSelectElement, 'custom');
  await type(field('名称', form), '本机模拟');
  await type(field('接口地址', form), url);
  await type(field('API 密钥', form), key);
  await click(byText('保存并查模型', 'button', form));
}

describe('settings page', () => {
  it('starts empty and explains what to do', async () => {
    await mount();
    expect(host.textContent).toContain('还没有连接');
    expect(roleRow('tts').textContent).toContain('免费的 edge-tts');
    expect(roleRow('stt').textContent).toContain('浏览器自带的语音识别');
  });

  it('adds a connection from a preset, detects its models, and never shows the key again', async () => {
    await mount();
    await addMockConnection();
    const create = state.log.find((r) => r.method === 'POST' && r.path === '/connections')!;
    expect((create.body as { api_key: string }).api_key).toBe(MOCK_KEY);
    expect(state.log.some((r) => r.path.endsWith('/detect'))).toBe(true);

    const card = $('[data-testid^="conn-conn-"]');
    expect(card.textContent).toContain('密钥：已保存');
    expect(card.textContent).toContain('找到 7 个模型');
    expect($('tr[data-model="tts-1"]', card).textContent).toContain('语音合成');
    expect($('tr[data-model="whisper-1"]', card).textContent).toContain('字级时间戳');
    // guessed from the name: the tag says so
    expect($('tr[data-model="deepseek-chat"] .st-tag', card).classList.contains('guessed')).toBe(true);
    expect(host.innerHTML).not.toContain(MOCK_KEY);
    expect(document.querySelectorAll('input[type="password"]').length).toBe(0);
  });

  it('editing keeps the stored key when the key box stays empty', async () => {
    await mount();
    await addMockConnection();
    await click(byText('编辑'));
    const form = $('form[aria-label="编辑连接"]');
    const key = field('API 密钥', form);
    expect(key.value).toBe('');
    expect(key.placeholder).toBe('已保存（留空表示不改）');
    // checking the unsaved form uses the stored key of the connection being edited
    await click(byText('检测（不保存）', 'button', form));
    expect(state.log.at(-1)!.path).toBe(`/probe?connection=${state.conns[0]!.id}`);
    expect(form.textContent).toContain('找到 7 个模型');
    await type(field('名称', form), '改了名字');
    await click(byText('保存并查模型', 'button', form));
    const put = state.log.find((r) => r.method === 'PUT' && r.path.startsWith('/connections/'))!;
    expect(put.body).not.toHaveProperty('api_key');
    expect(state.conns[0]!.key).toBe(MOCK_KEY);
    expect(host.textContent).toContain('改了名字');
  });

  it('clearing the key sends "" and the card says the key is not set', async () => {
    await mount();
    await addMockConnection();
    await click(byText('编辑'));
    const form = $('form[aria-label="编辑连接"]');
    await click(field('清除已保存的密钥', form));
    await click(byText('保存并查模型', 'button', form));
    const put = state.log.find((r) => r.method === 'PUT')!;
    expect((put.body as { api_key: string }).api_key).toBe('');
    expect(host.textContent).toContain('密钥：未设置');
    // detection now fails with a Chinese message
    expect(host.textContent).toContain('密钥无效或已过期');
  });

  it('role pickers list only models with the needed capability', async () => {
    await mount();
    await addMockConnection();
    const sel = (role: string) => $<HTMLSelectElement>('select', roleRow(role));
    expect(options(sel('tts'))).toEqual(['tts-1', 'gpt-4o-mini-tts']);
    expect(options(sel('stt'))).toEqual(['whisper-1', 'gpt-4o-transcribe']);
    expect(options(sel('align'))).toEqual(['whisper-1']);
    expect(options(sel('vision'))).toEqual(['qwen-vl-max']);
    expect(options(sel('answerer'))).toEqual(['deepseek-chat', 'qwen-vl-max']);
    // auto picked a chat model; tts is never auto
    const tag = (r: string) => $('.st-role-now .st-tag', roleRow(r)).textContent;
    expect(tag('answerer')).toBe('自动');
    expect(tag('tts')).toBe('未设置');
  });

  it('assigns a role, then "恢复自动" clears it', async () => {
    await mount();
    await addMockConnection();
    const sel = $<HTMLSelectElement>('select', roleRow('answerer'));
    await type(sel, '1'); // qwen-vl-max
    await settle();
    expect(state.roles.answerer).toEqual({ connection: state.conns[0]!.id, model: 'qwen-vl-max' });
    expect($('[data-testid="role-answerer-now"]').textContent).toContain('qwen-vl-max');
    expect($('.st-role-now .st-tag', roleRow('answerer')).textContent).toBe('已设置');
    await click(byText('恢复自动', 'button', roleRow('answerer')));
    expect($('.st-role-now .st-tag', roleRow('answerer')).textContent).toBe('自动');
    expect(state.roles.answerer).toBeUndefined();
    const last = state.log.filter((r) => r.path === '/roles').at(-1)!;
    expect(last.body).toEqual({ assign: [{ role: 'answerer', binding: null }] });
  });

  it('tts: voices from the server, preview audio, word timing; settings show Chinese errors', async () => {
    const created: string[] = [];
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => (created.push('blob:1'), 'blob:1'), revokeObjectURL: () => {} }));
    await mount();
    await addMockConnection();
    await type($<HTMLSelectElement>('select', roleRow('tts')), '0'); // tts-1
    await settle();
    const row = roleRow('tts');
    const voice = field('音色', row) as unknown as HTMLSelectElement;
    expect([...voice.options].map((o) => o.value)).toEqual(['', 'alloy', 'nova']);
    await type(voice, 'nova');
    await click(byText('保存音色和语速', 'button', row));
    expect(state.roles.tts).toMatchObject({ model: 'tts-1', voice: 'nova' });

    await click(byText('试听', 'button', roleRow('tts')));
    expect(created).toEqual(['blob:1']);
    expect(roleRow('tts').querySelector('audio')).not.toBeNull();
    await click(byText('时间轴预览', 'button', roleRow('tts')));
    expect($('[data-testid="timing"]').textContent).toContain('用识别模型对齐的字级时间');
    expect($('[data-testid="timing"]').textContent).toContain('覆盖率 96%');

    await click(byText('试连', 'button', roleRow('tts')));
    expect(roleRow('tts').textContent).toContain('通过 · 42 毫秒');
  });

  it('stt: the record button is hidden until a recorder is given; a picked file is transcribed', async () => {
    await mount();
    await addMockConnection();
    await type($<HTMLSelectElement>('select', roleRow('stt')), '0');
    await settle();
    expect(roleRow('stt').textContent).not.toContain('录一句试试');
    const file = roleRow('stt').querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(file, 'files', { value: [new File([new Uint8Array(100)], 'a.wav', { type: 'audio/wav' })], configurable: true });
    await act(async () => void file.dispatchEvent(new Event('change', { bubbles: true })));
    await settle();
    expect(roleRow('stt').textContent).toContain('识别结果：「今天天气很好」');
    expect(state.log.find((r) => r.path === '/voice/transcribe')!.body).toMatchObject({ model: 'whisper-1' });
  });

  it('env connections are read-only', async () => {
    addEnvConnection(state, [{ id: 'gpt-5', caps: ['chat', 'vision'], evidence: 'name' }]);
    await mount();
    const card = $('[data-testid="conn-env-openai"]');
    expect(card.textContent).toContain('来自环境变量（只读）');
    expect(card.textContent).toContain('密钥：来自环境变量');
    expect(() => byText('编辑', 'button', card)).toThrow();
    expect(() => byText('删除', 'button', card)).toThrow();
    expect(() => byText('改能力', 'button', card)).toThrow();
    expect(byText('试连', 'button', card)).toBeTruthy();
  });

  it('manual model and capability fix go out as overrides, without touching the key', async () => {
    await mount();
    await addMockConnection('http://127.0.0.1:7871/nolist/v1');
    expect(host.textContent).toContain('这个地址不提供模型列表，请手动添加模型');
    await click(byText('手动添加模型'));
    await type(host.querySelector<HTMLInputElement>('input[aria-label="模型 id"]')!, 'cosyvoice-v2');
    // default caps: chat → swap for tts
    await click(byText('对话', 'label', $('.st-add-model')).querySelector('input')!);
    await click(byText('语音合成', 'label', $('.st-add-model')).querySelector('input')!);
    await click(byText('添加', 'button', $('.st-add-model')));
    const put = state.log.filter((r) => r.method === 'PUT').at(-1)!;
    expect(put.body).toMatchObject({ models: [{ id: 'cosyvoice-v2', caps: ['tts'] }] });
    expect(put.body).not.toHaveProperty('api_key');
    expect($('tr[data-model="cosyvoice-v2"]').textContent).toContain('手动添加');
    expect(options($<HTMLSelectElement>('select', roleRow('tts')))).toEqual(['cosyvoice-v2']);
  });

  it('a model price goes out in the overrides, shows in the table and keeps through a capability fix', async () => {
    await mount();
    await addMockConnection();
    const row = (): HTMLElement => $('tr[data-model="deepseek-chat"]');
    expect(row().querySelector('[data-testid=price-text]')).toBeNull();
    await click(byText('填单价', 'button', row()));
    await click(byText('保存', 'button', row())); // nothing typed: refused in Chinese, nothing sent
    expect(row().textContent).toContain('输入和输出的单价都要填');
    await type(field('输入', row()), '2');
    await type(field('输出', row()), '8');
    await type(field('缓存读', row()), '0.2');
    await click(byText('保存', 'button', row()));
    const put = state.log.filter((r) => r.method === 'PUT').at(-1)!;
    expect(put.body).toMatchObject({ models: [{ id: 'deepseek-chat', price: { input: 2, output: 8, cache_read: 0.2 } }] });
    expect((put.body as { models: { caps?: unknown }[] }).models[0]).not.toHaveProperty('caps');
    expect(put.body).not.toHaveProperty('api_key');
    expect(row().querySelector('[data-testid=price-text]')!.textContent).toBe('输入 ¥2 · 输出 ¥8');
    // fixing the capabilities keeps the price
    await click(byText('改能力', 'button', row()));
    await click(byText('保存', 'button', row()));
    expect((state.log.filter((r) => r.method === 'PUT').at(-1)!.body as { models: { price?: unknown }[] }).models[0]!.price).toMatchObject({ input: 2, output: 8 });
    // clearing it drops the override that carried nothing else
    await click(byText('改单价', 'button', row()));
    await click(byText('清除单价', 'button', row()));
    expect((state.log.filter((r) => r.method === 'PUT').at(-1)!.body as { models: unknown[] }).models.some((m) => (m as { id: string }).id === 'deepseek-chat' && (m as { price?: unknown }).price)).toBe(false);
    expect(row().querySelector('[data-testid=price-text]')).toBeNull();
  });

  it('shows a Chinese banner when the settings API is not there yet', async () => {
    state.forceStatus = 501;
    await mount();
    expect($('.st-banner').textContent).toContain('后台版本太旧，还没有这个设置');
  });

  it('a role the model cannot serve is refused with the server message', async () => {
    await mount();
    await addMockConnection();
    // the server re-checks: make the fake disagree with the page by removing the capability behind its back
    state.conns[0]!.detected = state.conns[0]!.detected.map((m) => (m.id === 'tts-1' ? { ...m, caps: ['chat'] } : m));
    await type($<HTMLSelectElement>('select', roleRow('tts')), '0');
    await settle();
    expect(roleRow('tts').textContent).toContain('模型 tts-1 没有这个角色需要的能力');
  });
});
