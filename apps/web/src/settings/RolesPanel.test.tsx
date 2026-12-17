// V13-FIX2 item 7: the settings page warns when the answerer role is bound to a model that does not call tools
// reliably (form.ts WEAK_TOOL_MODELS): the live answer still works, chat and guided learning need a stronger model.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it } from 'vitest';
import type { ProviderSettings, RoleState } from '@lt/contracts';
import type { SettingsApi } from './api';
import { weakToolModel } from './form';
import { RolesPanel } from './RolesPanel';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLDivElement | null = null;
afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = host = null;
});

function settings(model: string, source: RoleState['source'] = 'settings'): ProviderSettings {
  const models = ['qwen-flash', 'qwen-plus', 'claude-haiku-5-5'].map((id) => ({ id, caps: ['chat' as const] }));
  return {
    connections: [{ id: 'c1', origin: 'settings', name: '百炼', kind: 'openai', base_url: 'https://x.invalid', key_set: true, key_source: 'settings', models }],
    roles: [{ role: 'answerer', binding: { connection: 'c1', model }, source }],
    presets: [],
  };
}

function mount(s: ProviderSettings): HTMLDivElement {
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  act(() => root!.render(<RolesPanel api={{} as SettingsApi} settings={s} onSettings={() => undefined} />));
  return host;
}

describe('the answerer tool-use warning', () => {
  it('lists the small qwen models only', () => {
    for (const id of ['qwen-flash', 'qwen-turbo', 'qwen-turbo-latest', 'qwen3-flash', 'qwen2.5-7b-instruct', 'qwen3-4b', 'dashscope/qwen-flash', 'Qwen-Flash'])
      expect(weakToolModel(id), id).toBe(true);
    for (const id of ['qwen-plus', 'qwen-max', 'qwen3-235b-a22b', 'qwen2.5-72b-instruct', 'qwen-vl-max', 'claude-haiku-5-5', 'deepseek-chat', '', null])
      expect(weakToolModel(id), String(id)).toBe(false);
  });

  it('shows a hint when the answerer is bound to such a model, whether set or picked automatically', () => {
    const el = mount(settings('qwen-flash'));
    const hint = el.querySelector('[data-testid="answerer-weak-tools"]');
    expect(hint?.textContent).toContain('qwen-flash');
    expect(hint?.textContent).toContain('聊天和导学');
    act(() => root!.render(<RolesPanel api={{} as SettingsApi} settings={settings('qwen-turbo', 'auto')} onSettings={() => undefined} />));
    expect(el.querySelector('[data-testid="answerer-weak-tools"]')?.textContent).toContain('qwen-turbo');
  });

  it('says nothing for a model that passed the tool gates', () => {
    const el = mount(settings('claude-haiku-5-5'));
    expect(el.querySelector('[data-testid="answerer-weak-tools"]')).toBeNull();
  });
});
