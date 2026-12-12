// WP8-G settings switch for generated pictures: default off, the caveats on cost / content / minors, saving through the
// injected api, the REST client against a stubbed fetch. react-dom/client + act, no testing library.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PicturePanel, picsApi, type PicSettings, type PicsApi } from './PicturePanel';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root;
let host: HTMLDivElement;
beforeEach(() => {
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

const OFF: PicSettings = {
  on: false, model: null, using: 'conn-a:mock-image-1', reason: '自动：生图 上第一个能生成图片的模型',
  candidates: ['conn-a:mock-image-1', 'conn-a:mock-image-2'], timeout_s: 15, max_per_lesson: 4,
};

function fakeApi(initial: PicSettings = OFF) {
  let cur = { ...initial };
  const saves: [boolean, string | null][] = [];
  const api: PicsApi = {
    load: async () => ({ ...cur }),
    save: async (on, model) => {
      saves.push([on, model]);
      cur = { ...cur, on, model };
      return { ...cur };
    },
  };
  return { api, saves };
}

async function mount(api: PicsApi): Promise<void> {
  root = createRoot(host);
  await act(async () => root.render(<PicturePanel api={api} />));
  await settle();
}
const sw = (): HTMLInputElement => host.querySelector<HTMLInputElement>('input[role="switch"]')!;

describe('PicturePanel', () => {
  it('starts off and explains cost, content and minors before anything is switched on', async () => {
    const { api, saves } = fakeApi();
    await mount(api);
    expect(sw().checked).toBe(false);
    expect(sw().disabled).toBe(false);
    expect(host.textContent).toContain('默认关闭');
    expect(host.querySelector('[data-caveat="cost"]')!.textContent).toMatch(/计费.*4 张|4 张.*计费/s);
    expect(host.querySelector('[data-caveat="cost"]')!.textContent).toContain('15 秒');
    expect(host.querySelector('[data-caveat="content"]')!.textContent).toContain('不会带上学生说的话');
    expect(host.querySelector('[data-caveat="minors"]')!.textContent).toContain('未成年人');
    expect(host.textContent).toContain('打开后会用');
    expect(saves).toEqual([]);
  });

  it('switches on and off through the api, and picks a model', async () => {
    const { api, saves } = fakeApi();
    await mount(api);
    await act(async () => sw().click());
    await settle();
    expect(sw().checked).toBe(true);
    expect(host.textContent).toContain('会用');
    const select = host.querySelector('select')!;
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(select, 'conn-a:mock-image-2');
    await act(async () => void select.dispatchEvent(new Event('change', { bubbles: true })));
    await settle();
    await act(async () => sw().click());
    await settle();
    expect(saves).toEqual([[true, null], [true, 'conn-a:mock-image-2'], [false, 'conn-a:mock-image-2']]);
    expect(sw().checked).toBe(false);
  });

  it('says when no model can draw', async () => {
    const { api } = fakeApi({ ...OFF, using: null, candidates: [], reason: '没有能生成图片的模型' });
    await mount(api);
    expect(host.textContent).toContain('现在打开也不会生成：没有能生成图片的模型');
    expect(host.querySelector('select')).toBeNull();
  });

  it('keeps the switch disabled when the service has no such setting', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Not Found"}', { status: 404 })));
    await mount(picsApi);
    expect(sw().disabled).toBe(true);
    expect(sw().checked).toBe(false);
    expect(host.querySelector('[role="alert"]')!.textContent).toContain('还没有这个设置');
  });

  it('the REST client sends only the switch and the model', async () => {
    const calls: [string, RequestInit | undefined][] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      calls.push([url, init]);
      return new Response(JSON.stringify({ ...OFF, on: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }));
    expect((await picsApi.save(true, null)).on).toBe(true);
    expect(calls[0]![0]).toBe('/api/settings/pictures');
    expect(calls[0]![1]!.method).toBe('PUT');
    expect(JSON.parse(String(calls[0]![1]!.body))).toEqual({ on: true, model: null });
  });
});
