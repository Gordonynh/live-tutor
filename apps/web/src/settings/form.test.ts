import { describe, expect, it } from 'vitest';
import type { ConnectionView, ProviderSettings } from '@lt/contracts';
import { errorMessage, settingsApi, SettingsError } from './api';
import { candidatesFor, draftFromPreset, draftFromView, keepAll, parseHeaders, toConnectionIn, trialRole, validate, withCaps, withHidden, withShown, hiddenOf, parsePrice, priceDraft, priceOf, priceText, withPrice } from './form';
import { prepText } from './prepProgress';
import { ERROR_TEXT, errorText } from './text';

const stored: ConnectionView = {
  id: 'conn-1',
  origin: 'settings',
  name: 'DeepSeek',
  kind: 'openai',
  base_url: 'https://api.deepseek.com',
  key_set: true,
  key_source: 'settings',
  headers: { 'X-Org': '***' },
  preset: 'deepseek',
  models: [
    { id: 'deepseek-chat', caps: ['chat'], evidence: 'name', source: 'listed' },
    { id: 'my-tts', caps: ['tts'], evidence: 'user', source: 'manual' },
    { id: 'whisper-1', caps: ['stt'], evidence: 'user', source: 'listed' },
  ],
};

describe('connection form: key masking (absent keeps, "" clears)', () => {
  it('a new connection sends the typed key', () => {
    const d = { ...draftFromPreset({ id: 'deepseek', label: 'DeepSeek', kind: 'openai', base_url: 'https://api.deepseek.com', key_env: 'DEEPSEEK_API_KEY' }), api_key: ' sk-typed ' };
    const body = toConnectionIn(d);
    expect(body.api_key).toBe('sk-typed');
    expect(body.key_env).toBeNull(); // the preset's variable name is only a suggestion until "从环境变量读取" is picked
    expect(body.preset).toBe('deepseek');
  });

  it('editing with an empty key box leaves api_key out, so the stored key stays', () => {
    const d = draftFromView(stored);
    expect(d.api_key).toBe('');
    const body = toConnectionIn(d, stored);
    expect('api_key' in body).toBe(false);
    // header values come back as *** and are sent as *** (keep)
    expect(body.headers).toEqual({ 'X-Org': '***' });
  });

  it('"清除已保存的密钥" sends ""; switching to an env variable also clears a stored key', () => {
    expect(toConnectionIn({ ...draftFromView(stored), clearKey: true }, stored).api_key).toBe('');
    const env = toConnectionIn({ ...draftFromView(stored), keyMode: 'env', key_env: 'DEEPSEEK_API_KEY' }, stored);
    expect(env.api_key).toBe('');
    expect(env.key_env).toBe('DEEPSEEK_API_KEY');
  });

  it('model corrections survive an edit of the connection', () => {
    expect(toConnectionIn(draftFromView(stored), stored).models).toEqual([
      { id: 'my-tts', caps: ['tts'] },
      { id: 'whisper-1', caps: ['stt'] },
    ]);
    expect(withCaps(stored, 'whisper-1', ['stt', 'stt_words'])).toContainEqual({ id: 'whisper-1', caps: ['stt', 'stt_words'] });
    expect(withHidden(stored, 'deepseek-chat')).toContainEqual({ id: 'deepseek-chat', hidden: true });
    expect('api_key' in keepAll(stored, [])).toBe(false);
  });

  it('hidden models round-trip through the stored overrides and can be shown again', () => {
    const v: ConnectionView = { ...stored, overrides: [{ id: 'my-tts', caps: ['tts'] }, { id: 'gpt-4o-transcribe', hidden: true }] };
    expect(toConnectionIn(draftFromView(v), v).models).toContainEqual({ id: 'gpt-4o-transcribe', hidden: true });
    expect(hiddenOf(v)).toEqual(['gpt-4o-transcribe']);
    expect(withShown(v, 'gpt-4o-transcribe')).toEqual([{ id: 'my-tts', caps: ['tts'] }]);
    const both: ConnectionView = { ...v, overrides: [{ id: 'my-tts', caps: ['tts'], hidden: true }] };
    expect(withShown(both, 'my-tts')).toEqual([{ id: 'my-tts', caps: ['tts'], hidden: false }]);
  });

  it('validates in Chinese', () => {
    const d = draftFromPreset(undefined);
    expect(validate(d)).toEqual(['请填写连接名称', '请填写接口地址']);
    expect(validate({ ...d, name: 'x', base_url: 'ftp://a' })).toEqual(['接口地址要以 http:// 或 https:// 开头']);
    expect(validate({ ...d, name: 'x', base_url: 'https://u:p@host/v1' })[0]).toContain('不能带用户名和密码');
    expect(validate({ ...d, name: 'x', base_url: 'http://127.0.0.1:7871/openai/v1', api_key: '***' })).toEqual(['密钥不能是 ***']);
    expect(validate({ ...d, name: 'x', base_url: 'http://h', keyMode: 'env', key_env: 'A-B' })[0]).toContain('环境变量名');
    expect(parseHeaders('X-A: 1\n\nbad line')).toEqual({ error: '第 3 行的请求头要写成「名称: 值」' });
    expect(parseHeaders('X-A: 1:2')).toEqual({ headers: { 'X-A': '1:2' } });
  });
});

describe('roles', () => {
  const s: ProviderSettings = {
    connections: [
      stored,
      { ...stored, id: 'conn-off', enabled: false, models: [{ id: 'off-chat', caps: ['chat'] }] },
      { id: 'env-openai', origin: 'env', name: 'env', kind: 'openai', base_url: 'x', key_set: true, key_source: 'env', models: [{ id: 'whisper-1', caps: ['stt', 'stt_words'] }] },
    ],
    roles: [],
    presets: [],
  };
  it('a role lists only models with its capability, from enabled connections', () => {
    const ids = (r: Parameters<typeof candidatesFor>[0]) => candidatesFor(r, s).map((c) => `${c.conn.id}/${c.model.id}`);
    expect(ids('answerer')).toEqual(['conn-1/deepseek-chat']);
    expect(ids('tts')).toEqual(['conn-1/my-tts']);
    expect(ids('stt')).toEqual(['conn-1/whisper-1', 'env-openai/whisper-1']);
    expect(ids('align')).toEqual(['env-openai/whisper-1']);
    expect(ids('vision')).toEqual([]);
  });
  it('the models table tries a model in the role its capabilities fit', () => {
    expect(trialRole(['chat', 'vision'])).toBe('answerer');
    expect(trialRole(['stt', 'stt_words'])).toBe('align');
    expect(trialRole(['stt'])).toBe('stt');
    expect(trialRole(['embedding'])).toBeNull();
  });
});

describe('model prices (v0.9b)', () => {
  const priced: ConnectionView = { ...stored, overrides: [{ id: 'deepseek-chat', price: { input: 2, output: 8 } }, { id: 'my-tts', caps: ['tts'] }] };
  it('reads, sets and clears a price; an override that carried nothing else is dropped', () => {
    expect(priceOf(priced, 'deepseek-chat')).toEqual({ input: 2, output: 8 });
    expect(priceOf(priced, 'my-tts')).toBeNull();
    expect(withPrice(stored, 'deepseek-chat', { input: 1, output: 2 }).find((o) => o.id === 'deepseek-chat')).toEqual({ id: 'deepseek-chat', price: { input: 1, output: 2 } });
    expect(withPrice(priced, 'deepseek-chat', null).some((o) => o.id === 'deepseek-chat')).toBe(false);
    // a manual model keeps its capabilities when only the price changes
    expect(withPrice(priced, 'my-tts', { input: 0, output: 0, tts_chars: 1 }).find((o) => o.id === 'my-tts')).toEqual({ id: 'my-tts', caps: ['tts'], price: { input: 0, output: 0, tts_chars: 1 } });
  });
  it('a capability fix or hiding keeps the price', () => {
    expect(withCaps(priced, 'deepseek-chat', ['chat', 'vision']).find((o) => o.id === 'deepseek-chat')).toEqual({ id: 'deepseek-chat', caps: ['chat', 'vision'], price: { input: 2, output: 8 } });
    expect(withHidden(priced, 'deepseek-chat').find((o) => o.id === 'deepseek-chat')).toMatchObject({ hidden: true, price: { input: 2, output: 8 } });
    expect(withShown({ ...priced, overrides: withHidden(priced, 'deepseek-chat') }, 'deepseek-chat').find((o) => o.id === 'deepseek-chat')).toMatchObject({ hidden: false, price: { input: 2, output: 8 } });
  });
  it('the boxes parse to a ModelPrice or say what is wrong', () => {
    expect(parsePrice({ ...priceDraft(null), input: '2', output: '8' })).toEqual({ price: { input: 2, output: 8 } });
    expect(parsePrice({ input: '2', output: '8', cache_read: '0.2', cache_write: '', tts_chars: '' })).toEqual({ price: { input: 2, output: 8, cache_read: 0.2 } });
    expect(parsePrice(priceDraft(null))).toHaveProperty('error');
    expect(parsePrice({ ...priceDraft(null), input: '-1', output: '1' })).toEqual({ error: '单价要是不小于 0 的数字' });
    expect(parsePrice({ ...priceDraft(null), input: 'abc', output: '1' })).toHaveProperty('error');
    expect(priceDraft({ input: 2, output: 8, cache_read: 0.2 })).toEqual({ input: '2', output: '8', cache_read: '0.2', cache_write: '', tts_chars: '' });
    expect(priceText({ input: 2, output: 8 })).toBe('输入 ¥2 · 输出 ¥8');
  });
});

describe('Chinese errors', () => {
  it('every provider error code has Chinese text', () => {
    for (const [code, text] of Object.entries(ERROR_TEXT)) {
      expect(errorText(code)).toBe(text);
      expect(text).toMatch(/[一-鿿]/);
    }
    expect(errorText('auth')).toBe('密钥无效或已过期');
    expect(errorText('something_new')).toBe('没成功，再试一次');
  });

  it('our own service errors become Chinese sentences', async () => {
    const r = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
    expect(await errorMessage(r(501, { detail: 'not_implemented' }))).toContain('后台版本太旧');
    expect(await errorMessage(r(422, { detail: [{ loc: ['body', 'base_url'] }, { loc: ['body', 'name'] }] }))).toBe('填写的内容不合格：base_url、name');
    expect(await errorMessage(r(400, { detail: '模型 x 没有这个角色需要的能力' }))).toBe('模型 x 没有这个角色需要的能力');
    expect(await errorMessage(r(409, {}))).toContain('环境变量');
    expect(await errorMessage(new Response('<html>', { status: 500 }))).toBe('后台出错了，稍后再试。');
  });

  it('a network failure is a SettingsError with status 0', async () => {
    const orig = globalThis.fetch;
    globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
    try {
      const e = await settingsApi.load().catch((x: unknown) => x);
      expect(e).toBeInstanceOf(SettingsError);
      expect((e as SettingsError).status).toBe(0);
      expect((e as SettingsError).message).toContain('连不上后台');
    } finally {
      globalThis.fetch = orig;
    }
  });
});

describe('prep progress line', () => {
  it('says the step and the repair round; the diagnostic and the model only with the debug switch', () => {
    const p = { step: 'repair', attempt: 2, max_attempts: 3, detail: '第 12 行：数字没有来源' } as const;
    expect(prepText(p, 'conn-1:deepseek-chat', false)).toBe('修改讲稿（第 2 次）');
    expect(prepText({ ...p, attempt: 1 }, 'conn-1:deepseek-chat', false)).toBe('修改讲稿');
    expect(prepText(p, 'conn-1:deepseek-chat', true)).toBe('修改讲稿（第 2/3 次） · 第 12 行：数字没有来源 · 模型：conn-1:deepseek-chat');
    expect(prepText({ step: 'tts' }, 'replay', true)).toBe('配音');
    expect(prepText(null, null, false)).toBe('');
  });
});
