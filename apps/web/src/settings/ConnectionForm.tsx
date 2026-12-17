// Add / edit one connection (docs/V04-ARCH.md §6.2 block 1): start from a vendor preset, fill the
// key (left empty = keep the stored one), check the endpoint without saving, save and detect once.
// Interaction follows DeepTutor's provider form and RegistryProbe (web/components/settings/); no code
// or styling dependency of it is used.
import { useId, useState, type FormEvent } from 'react';
import type { ConnectionView, DetectResult, Preset } from '@lt/contracts';
import { SettingsError, type SettingsApi } from './api';
import { draftFromPreset, draftFromView, movesSecrets, toConnectionIn, validate, type ConnDraft } from './form';
import { DetectLine } from './shared';
import { KIND_TEXT } from './text';

export function ConnectionForm({
  api,
  presets,
  editing,
  onDone,
  onCancel,
}: {
  api: SettingsApi;
  presets: Preset[];
  /** the stored connection when editing; absent when adding */
  editing?: ConnectionView;
  onDone: (saved: ConnectionView, detected: DetectResult | null) => void;
  onCancel: () => void;
}) {
  const [d, setD] = useState<ConnDraft>(() => (editing ? draftFromView(editing) : draftFromPreset(undefined)));
  const [busy, setBusy] = useState<'' | 'probe' | 'save'>('');
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [probe, setProbe] = useState<DetectResult | null>(null);
  const uid = useId();
  const f = (name: string): string => `${uid}-${name}`;
  const preset = presets.find((p) => p.id === d.preset);
  const set = (patch: Partial<ConnDraft>): void => {
    setD((x) => ({ ...x, ...patch }));
    setProbe(null);
  };

  const pickPreset = (id: string): void => {
    const p = presets.find((x) => x.id === id);
    const next = draftFromPreset(p);
    // keep what was typed into the key box; the rest is the preset's
    setD((x) => ({ ...next, api_key: x.api_key }));
    setProbe(null);
    setProblems([]);
  };

  const check = (): boolean => {
    const v = validate(d);
    setProblems(v);
    return v.length === 0;
  };

  const runProbe = async (): Promise<void> => {
    if (!check()) return;
    setBusy('probe');
    setError('');
    try {
      setProbe(await api.probe(toConnectionIn(d, editing), editing?.id));
    } catch (e) {
      setError(e instanceof SettingsError ? e.message : '没查到模型，再试一次。');
    } finally {
      setBusy('');
    }
  };

  const save = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (busy || !check()) return;
    setBusy('save');
    setError('');
    try {
      const body = toConnectionIn(d, editing);
      const saved = editing ? await api.update(editing.id, body) : await api.create(body);
      // the key box empties: the key is now only on the server
      setD((x) => ({ ...x, api_key: '', clearKey: false }));
      let detected: DetectResult | null = null;
      try {
        detected = await api.detect(saved.id);
      } catch {
        /* saved anyway; the card shows its own detect button */
      }
      onDone(saved, detected);
    } catch (err) {
      setError(err instanceof SettingsError ? err.message : '没保存上，再试一次。');
    } finally {
      setBusy('');
    }
  };

  const keyStored = !!editing?.key_set && editing.key_source === 'settings';

  return (
    <form className="st-form card" onSubmit={(e) => void save(e)} aria-label={editing ? '编辑连接' : '添加连接'}>
      <h3>{editing ? `编辑连接：${editing.name}` : '添加连接'}</h3>
      {!editing && (
        <div className="st-field">
          <label htmlFor={f('preset')}>服务商</label>
          <select id={f('preset')} value={d.preset ?? ''} onChange={(e) => pickPreset(e.target.value)}>
            <option value="">选一个预设（会填好接口类型和地址）</option>
            {presets.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </div>
      )}
      {preset?.hint && <p className="st-hint">{preset.hint}</p>}

      <div className="st-field">
        <label htmlFor={f('name')}>名称</label>
        <input id={f('name')} value={d.name} maxLength={60} onChange={(e) => set({ name: e.target.value })} placeholder="例如：DeepSeek" />
      </div>

      <fieldset className="st-field st-radios">
        <legend>接口类型</legend>
        {(['openai', 'anthropic'] as const).map((k) => (
          <label key={k}>
            <input type="radio" name={f('kind')} checked={d.kind === k} onChange={() => set({ kind: k })} />
            {KIND_TEXT[k]}
          </label>
        ))}
      </fieldset>

      <div className="st-field">
        <label htmlFor={f('url')}>接口地址</label>
        <input
          id={f('url')}
          value={d.base_url}
          onChange={(e) => set({ base_url: e.target.value })}
          placeholder={d.kind === 'anthropic' ? 'https://网关地址（不带 /v1）' : 'https://…/v1'}
          spellCheck={false}
          autoComplete="off"
        />
        <p className="st-hint">
          {d.kind === 'anthropic'
            ? '中国大陆连不上 api.anthropic.com，可以填兼容 Anthropic 接口的网关地址。'
            : '填到 /v1 为止；贴了完整的 …/chat/completions 也行，服务会去掉后缀。'}
        </p>
      </div>

      <fieldset className="st-field st-radios">
        <legend>密钥</legend>
        <label>
          <input type="radio" name={f('keymode')} checked={d.keyMode === 'direct'} onChange={() => set({ keyMode: 'direct' })} />
          直接填写
        </label>
        <label>
          <input type="radio" name={f('keymode')} checked={d.keyMode === 'env'} onChange={() => set({ keyMode: 'env' })} />
          从环境变量读取
        </label>
      </fieldset>
      {d.keyMode === 'direct' ? (
        <div className="st-field">
          <label htmlFor={f('key')}>API 密钥</label>
          <input
            id={f('key')}
            type="password"
            value={d.api_key}
            disabled={d.clearKey}
            autoComplete="new-password"
            spellCheck={false}
            onChange={(e) => set({ api_key: e.target.value })}
            placeholder={keyStored ? '已保存（留空表示不改）' : '没有密钥就留空（本机服务通常不需要）'}
          />
          {keyStored && (
            <label className="st-check">
              <input type="checkbox" checked={d.clearKey} onChange={(e) => set({ clearKey: e.target.checked, api_key: '' })} />
              清除已保存的密钥
            </label>
          )}
          <p className="st-hint">密钥只存在本机后台的设置文件里，页面上不会再显示。</p>
          {keyStored && movesSecrets(d, editing) && !d.api_key && (
            <p className="st-hint" role="status">接口地址换到了另一个主机：已保存的密钥不会发给新地址，请重新填写密钥。</p>
          )}
        </div>
      ) : (
        <div className="st-field">
          <label htmlFor={f('env')}>环境变量名</label>
          <input id={f('env')} value={d.key_env} onChange={(e) => set({ key_env: e.target.value })} placeholder="例如 DEEPSEEK_API_KEY" spellCheck={false} />
          <p className="st-hint">后台启动时的环境变量；改了要重启后台。</p>
        </div>
      )}

      <details className="st-more">
        <summary>更多选项</summary>
        <div className="st-field">
          <label htmlFor={f('headers')}>额外请求头（每行一个「名称: 值」；*** 表示保留已存的值）</label>
          <textarea id={f('headers')} rows={2} value={d.headers} onChange={(e) => set({ headers: e.target.value })} spellCheck={false} />
        </div>
        {d.kind === 'anthropic' && (
          <div className="st-field">
            <label htmlFor={f('ver')}>anthropic-version</label>
            <input id={f('ver')} value={d.api_version} onChange={(e) => set({ api_version: e.target.value })} placeholder="2023-06-01" />
          </div>
        )}
        <label className="st-check">
          <input type="checkbox" checked={d.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
          启用（停用的连接不参与自动选择）
        </label>
      </details>

      {problems.length > 0 && (
        <ul className="st-problems" role="alert">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <DetectLine result={probe} />
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}
      <div className="st-actions">
        <button type="button" onClick={() => void runProbe()} disabled={!!busy}>
          {busy === 'probe' ? '检测中…' : '检测（不保存）'}
        </button>
        <span className="st-grow" />
        <button type="button" onClick={onCancel} disabled={busy === 'save'}>
          取消
        </button>
        <button type="submit" className="primary" disabled={!!busy}>
          {busy === 'save' ? '保存中…' : '保存并查模型'}
        </button>
      </div>
    </form>
  );
}
