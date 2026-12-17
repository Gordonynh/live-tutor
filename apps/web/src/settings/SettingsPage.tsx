// /settings (docs/V04-ARCH.md §6.2): connections, their models, and the model of each role.
// Everything goes through /api/settings/*; keys never come back to the page.
import { useCallback, useEffect, useState } from 'react';
import type { ConnectionView, DetectResult, ProviderSettings } from '@lt/contracts';
import { SettingsError, settingsApi, type SettingsApi } from './api';
import { ConnectionCard } from './ConnectionCard';
import { ConnectionForm } from './ConnectionForm';
import { PicturePanel, picsApi, type PicsApi } from './PicturePanel';
import { Logo } from '../Logo';
import { BackLink } from '../nav';
import { debugInUrl, debugStored, setDebugStored } from '../debug';
import { RolesPanel } from './RolesPanel';
import type { RecordOnce } from './VoicePanels';
import './settings.css';

type Editing = { mode: 'new' } | { mode: 'edit'; id: string } | null;

export function SettingsPage({ api = settingsApi, record, pics = picsApi }: { api?: SettingsApi; record?: RecordOnce; pics?: PicsApi }) {
  const [settings, setSettings] = useState<ProviderSettings | null>(null);
  const [loadError, setLoadError] = useState('');
  const [editing, setEditing] = useState<Editing>(null);
  const [detected, setDetected] = useState<Record<string, DetectResult | null>>({});

  const reload = useCallback(async (): Promise<void> => {
    try {
      setSettings(await api.load());
      setLoadError('');
    } catch (e) {
      setLoadError(e instanceof SettingsError ? e.message : '读取设置失败。');
    }
  }, [api]);

  useEffect(() => {
    document.title = '模型设置 · 巧课利';
    void reload();
  }, [reload]);

  const saved = (conn: ConnectionView, detect: DetectResult | null): void => {
    setEditing(null);
    setDetected((d) => ({ ...d, [conn.id]: detect }));
    void reload();
  };

  const conns = settings?.connections ?? [];
  const editingConn = editing?.mode === 'edit' ? conns.find((c) => c.id === editing.id) : undefined;

  return (
    <div className="st-page">
      <header className="st-top">
        <a className="brand" href="/">
          <Logo size={22} />
          巧课利
        </a>
        <h1>模型设置</h1>
        {/* back to where the student came from (the library, /learn, a lesson), else home */}
        <BackLink className="st-link" />
      </header>

      <p className="st-intro">
        接上大模型以后，样例之外的题也能备课，你问到课里没备的问题，老师也能现场回答；接上语音模型可以换老师的声音、由后台听你说话。
        一个模型都不接时，一切照旧：只讲样例题，用免费的 edge-tts 和浏览器的语音识别。
      </p>

      {loadError && (
        <div className="st-banner" role="alert">
          <p>{loadError}</p>
          <button onClick={() => void reload()}>重试</button>
        </div>
      )}
      {!settings && !loadError && <p className="st-muted">读取设置…</p>}

      {settings && (
        <>
          <section className="st-block" aria-labelledby="st-conns">
            <div className="st-block-head">
              <h2 id="st-conns">连接</h2>
              {editing?.mode !== 'new' && (
                <button className="primary" onClick={() => setEditing({ mode: 'new' })}>
                  ＋ 添加连接
                </button>
              )}
            </div>
            <p className="st-hint">
              两种接口：Anthropic Messages API，和 OpenAI 兼容接口（DeepSeek、百炼、硅基流动、Moonshot、智谱、火山方舟、本机 Ollama / vLLM 都算）。地址都可以改。
            </p>
            {editing?.mode === 'new' && <ConnectionForm api={api} presets={settings.presets} onDone={saved} onCancel={() => setEditing(null)} />}
            {conns.length === 0 && editing?.mode !== 'new' && <p className="st-empty">还没有连接。点「添加连接」，选一个服务商，填上密钥。</p>}
            {conns.map((c) =>
              editingConn?.id === c.id ? (
                <ConnectionForm key={c.id} api={api} presets={settings.presets} editing={c} onDone={saved} onCancel={() => setEditing(null)} />
              ) : (
                <ConnectionCard
                  key={c.id}
                  api={api}
                  conn={c}
                  lastDetect={detected[c.id]}
                  onEdit={() => setEditing({ mode: 'edit', id: c.id })}
                  onChanged={reload}
                />
              ),
            )}
          </section>

          <section className="st-block" aria-labelledby="st-roles">
            <div className="st-block-head">
              <h2 id="st-roles">每件事用哪个模型</h2>
            </div>
            <p className="st-hint">优先级：这里的设置 &gt; 环境变量 &gt; 自动选择。下拉里只列出有对应能力的模型。</p>
            <RolesPanel api={api} settings={settings} onSettings={setSettings} record={record} />
          </section>

          {/* v0.8 (WP8-G): generated illustrations, off by default */}
          <section className="st-block" aria-labelledby="st-pics" data-testid="st-pics">
            <div className="st-block-head">
              <h2 id="st-pics">示意插图</h2>
            </div>
            <PicturePanel api={pics} />
          </section>
        </>
      )}

      <DebugPanel />
    </div>
  );
}

/**
 * 「显示调试信息」 (docs/COPY-STYLE.md): voice and model ids under a lesson, prep diagnostics, the split editor's
 * confidence. Kept in this browser only (localStorage); `?debug=1` in any address turns it on for that page too.
 */
export function DebugPanel() {
  const [on, setOn] = useState(() => debugStored());
  return (
    <section className="st-block" aria-labelledby="st-debug" data-testid="st-debug">
      <div className="st-block-head">
        <h2 id="st-debug">调试</h2>
      </div>
      <label className="st-check">
        <input
          type="checkbox"
          checked={on || debugInUrl()}
          disabled={debugInUrl()}
          onChange={(e) => {
            setDebugStored(e.target.checked);
            setOn(e.target.checked);
          }}
          data-testid="debug-toggle"
        />
        显示调试信息
      </label>
      <p className="st-hint">排查问题时用：课页下方显示配音和模型，备课时显示每一步的检查结果。只存在这个浏览器里。</p>
    </section>
  );
}
