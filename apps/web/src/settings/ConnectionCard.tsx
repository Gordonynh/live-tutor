// One connection and its models (docs/V04-ARCH.md §6.2 blocks 1–2): key status, detect, the model
// table with capability tags, test call per model, capability corrections, manual models, hiding.
import { useState, type ReactElement } from 'react';
import type { Capability, ConnectionView, DetectResult, ModelInfo, ModelOverride, TrialResult } from '@lt/contracts';
import { SettingsError, type SettingsApi } from './api';
import { hiddenOf, keepAll, parsePrice, priceDraft, priceOf, priceText, trialRole, withCaps, withHidden, withPrice, withShown, type PriceDraft } from './form';
import { CapTags, DetectLine, TrialLine } from './shared';
import { CAPS, CAP_TEXT, KIND_TEXT, ROLE_TEXT, errorText, timeText } from './text';

export function ConnectionCard({
  api,
  conn,
  onEdit,
  onChanged,
  lastDetect,
}: {
  api: SettingsApi;
  conn: ConnectionView;
  onEdit: () => void;
  /** reload the settings after a change on the server */
  onChanged: () => Promise<void>;
  lastDetect?: DetectResult | null;
}) {
  const [detect, setDetect] = useState<DetectResult | null>(lastDetect ?? null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [trials, setTrials] = useState<Record<string, TrialResult>>({});
  const [editCaps, setEditCaps] = useState<{ id: string; caps: Capability[] } | null>(null);
  const [adding, setAdding] = useState<{ id: string; caps: Capability[] } | null>(null);
  const [editPrice, setEditPrice] = useState<{ id: string; draft: PriceDraft; error: string } | null>(null);
  const [filter, setFilter] = useState('');
  const readOnly = conn.origin === 'env';
  const models = conn.models ?? [];
  const shown = filter.trim() ? models.filter((m) => `${m.id} ${m.label ?? ''}`.toLowerCase().includes(filter.trim().toLowerCase())) : models;

  const run = async (what: string, fn: () => Promise<void>): Promise<void> => {
    setBusy(what);
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(e instanceof SettingsError ? e.message : '没成功，再试一次。');
    } finally {
      setBusy('');
    }
  };

  const saveModels = (models: ModelOverride[]): Promise<void> =>
    run('models', async () => {
      await api.update(conn.id, keepAll(conn, models));
      setEditCaps(null);
      setAdding(null);
      setEditPrice(null);
      await onChanged();
    });

  const runDetect = (): Promise<void> =>
    run('detect', async () => {
      setDetect(await api.detect(conn.id));
      await onChanged();
    });

  const remove = (): Promise<void> => {
    if (!window.confirm(`删除连接「${conn.name}」？保存的密钥会一起删掉，用到它的角色会退回自动选择。`)) return Promise.resolve();
    return run('delete', async () => {
      await api.remove(conn.id);
      await onChanged();
    });
  };

  const trial = (m: ModelInfo): Promise<void> => {
    const role = trialRole(m.caps);
    if (!role) return Promise.resolve();
    return run(`trial:${m.id}`, async () => {
      const r = await api.test(conn.id, { role, model: m.id });
      setTrials((t) => ({ ...t, [m.id]: r }));
    });
  };

  const keyText = conn.key_set
    ? conn.key_source === 'env'
      ? `来自环境变量${conn.key_env ? ` ${conn.key_env}` : ''}`
      : '已保存'
    : conn.key_env
      ? `环境变量 ${conn.key_env} 没有设置`
      : '未设置';

  return (
    <article className={`st-conn card${conn.enabled === false ? ' off' : ''}`} data-testid={`conn-${conn.id}`} aria-label={`连接 ${conn.name}`}>
      <header className="st-conn-head">
        <div>
          <h3>
            {conn.name}
            <span className="st-tag kind">{KIND_TEXT[conn.kind]}</span>
            {readOnly && <span className="st-tag env">来自环境变量（只读）</span>}
            {conn.enabled === false && <span className="st-tag">已停用</span>}
          </h3>
          <p className="st-meta">
            <code>{conn.base_url || '（没有地址）'}</code>
          </p>
          <p className="st-meta">
            密钥：{keyText} · 模型 {models.length} 个{conn.detected_at && ` · 上次查询 ${timeText(conn.detected_at)}`}
            {conn.last_error && <span className="st-bad"> · 上次出错：{errorText(conn.last_error)}</span>}
          </p>
        </div>
        <div className="st-actions">
          <button onClick={() => void runDetect()} disabled={!!busy}>
            {busy === 'detect' ? '查询中…' : '查模型'}
          </button>
          {!readOnly && (
            <>
              <button onClick={onEdit} disabled={!!busy}>
                编辑
              </button>
              <button className="danger" onClick={() => void remove()} disabled={!!busy}>
                删除
              </button>
            </>
          )}
        </div>
      </header>
      <DetectLine result={detect} />
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}

      {models.length > 12 && (
        <input className="st-filter" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={`在 ${models.length} 个模型里查找`} aria-label="查找模型" />
      )}
      {models.length > 0 && (
        <div className="st-table-wrap">
          <table className="st-models">
            <thead>
              <tr>
                <th>模型</th>
                <th>能力</th>
                <th title="元 / 百万 token；没填的模型按加权 token 记账">单价</th>
                <th aria-label="操作" />
              </tr>
            </thead>
            <tbody>
              {shown.map((m) => {
                const role = trialRole(m.caps);
                const editing = editCaps?.id === m.id;
                return (
                  <tr key={m.id} data-model={m.id}>
                    <td>
                      <code>{m.id}</code>
                      {m.label && m.label !== m.id && <span className="st-muted"> {m.label}</span>}
                      {m.source === 'manual' && <span className="st-tag">手动添加</span>}
                      <TrialLine result={trials[m.id]} />
                    </td>
                    <td>
                      {editing ? (
                        <CapPicker caps={editCaps.caps} onChange={(caps) => setEditCaps({ id: m.id, caps })} />
                      ) : (
                        <CapTags caps={m.caps} evidence={m.evidence} />
                      )}
                    </td>
                    <td className="st-price" data-testid="price-cell">
                      {editPrice?.id === m.id ? (
                        <PriceEditor
                          draft={editPrice.draft}
                          tts={!!m.caps?.includes('tts')}
                          error={editPrice.error}
                          busy={!!busy}
                          onChange={(draft) => setEditPrice({ ...editPrice, draft, error: '' })}
                          onSave={() => {
                            const r = parsePrice(editPrice.draft);
                            if ('error' in r) return setEditPrice({ ...editPrice, error: r.error });
                            void saveModels(withPrice(conn, m.id, r.price));
                          }}
                          onClear={() => void saveModels(withPrice(conn, m.id, null))}
                          onCancel={() => setEditPrice(null)}
                          hasPrice={!!priceOf(conn, m.id)}
                        />
                      ) : (
                        <>
                          {priceOf(conn, m.id) ? <span data-testid="price-text">{priceText(priceOf(conn, m.id))}</span> : <span className="st-muted">未填</span>}
                          {!readOnly && (
                            <button className="st-link" onClick={() => setEditPrice({ id: m.id, draft: priceDraft(priceOf(conn, m.id)), error: '' })} disabled={!!busy} data-testid="price-edit">
                              {priceOf(conn, m.id) ? '改单价' : '填单价'}
                            </button>
                          )}
                        </>
                      )}
                    </td>
                    <td className="st-row-actions">
                      {editing ? (
                        <>
                          <button onClick={() => void saveModels(withCaps(conn, m.id, editCaps.caps))} disabled={!!busy}>
                            保存
                          </button>
                          <button onClick={() => setEditCaps(null)}>取消</button>
                        </>
                      ) : (
                        <>
                          {role && (
                            <button onClick={() => void trial(m)} disabled={!!busy} title={`按「${ROLE_TEXT[role].label}」的用法发一次很小的请求（可能计费）`}>
                              {busy === `trial:${m.id}` ? '试连中…' : '试连'}
                            </button>
                          )}
                          {!readOnly && (
                            <>
                              <button onClick={() => setEditCaps({ id: m.id, caps: [...(m.caps ?? [])] })} disabled={!!busy}>
                                改能力
                              </button>
                              <button onClick={() => void saveModels(withHidden(conn, m.id))} disabled={!!busy} title="不在列表和角色里出现">
                                隐藏
                              </button>
                            </>
                          )}
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {!readOnly && hiddenOf(conn).length > 0 && (
        <p className="st-muted st-hidden-models">
          已隐藏：
          {hiddenOf(conn).map((id) => (
            <span key={id} className="st-tag">
              <code>{id}</code>{' '}
              <button className="st-link" onClick={() => void saveModels(withShown(conn, id))} disabled={!!busy}>
                取消隐藏
              </button>
            </span>
          ))}
        </p>
      )}

      {!readOnly &&
        (adding ? (
          <div className="st-add-model">
            <input
              value={adding.id}
              onChange={(e) => setAdding({ ...adding, id: e.target.value })}
              placeholder="模型 id，例如 deepseek-chat"
              aria-label="模型 id"
              spellCheck={false}
            />
            <CapPicker caps={adding.caps} onChange={(caps) => setAdding({ ...adding, caps })} />
            <button
              className="primary"
              disabled={!!busy || !adding.id.trim() || !adding.caps.length || models.some((m) => m.id === adding.id.trim())}
              onClick={() => void saveModels(withCaps(conn, adding.id.trim(), adding.caps))}
            >
              添加
            </button>
            <button onClick={() => setAdding(null)}>取消</button>
          </div>
        ) : (
          <button className="st-link" onClick={() => setAdding({ id: '', caps: ['chat'] })}>
            ＋ 手动添加模型（列表里没有的）
          </button>
        ))}
    </article>
  );
}

function PriceEditor({
  draft,
  tts,
  error,
  busy,
  hasPrice,
  onChange,
  onSave,
  onClear,
  onCancel,
}: {
  draft: PriceDraft;
  tts: boolean;
  error: string;
  busy: boolean;
  hasPrice: boolean;
  onChange: (d: PriceDraft) => void;
  onSave: () => void;
  onClear: () => void;
  onCancel: () => void;
}) {
  const field = (key: keyof PriceDraft, label: string, placeholder = ''): ReactElement => (
    <label>
      {label}
      <input
        inputMode="decimal"
        value={draft[key]}
        placeholder={placeholder}
        aria-label={label}
        onChange={(e) => onChange({ ...draft, [key]: e.target.value })}
        onKeyDown={(e) => e.key === 'Enter' && onSave()}
      />
    </label>
  );
  return (
    <div className="st-price-edit">
      <p className="st-hint">元 / 百万 token。不内置价格表，请按服务商的价目填。</p>
      {field('input', '输入')}
      {field('output', '输出')}
      {field('cache_read', '缓存读', '缺省 0.1×输入')}
      {field('cache_write', '缓存写', '缺省 1.25×输入')}
      {tts && field('tts_chars', '语音（元/百万字）')}
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}
      <span className="st-row-actions">
        <button onClick={onSave} disabled={busy} data-testid="price-save">
          保存
        </button>
        {hasPrice && (
          <button onClick={onClear} disabled={busy} data-testid="price-clear">
            清除单价
          </button>
        )}
        <button onClick={onCancel}>取消</button>
      </span>
    </div>
  );
}

function CapPicker({ caps, onChange }: { caps: Capability[]; onChange: (caps: Capability[]) => void }) {
  return (
    <span className="st-cap-picker" role="group" aria-label="能力">
      {CAPS.map((c) => (
        <label key={c}>
          <input type="checkbox" checked={caps.includes(c)} onChange={(e) => onChange(e.target.checked ? [...caps, c] : caps.filter((x) => x !== c))} />
          {CAP_TEXT[c]}
        </label>
      ))}
    </span>
  );
}
