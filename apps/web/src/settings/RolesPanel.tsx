// The six roles (docs/V04-ARCH.md §2.5, §6.2 block 3): the model in use and where it came from, a
// picker that lists only models with the needed capability, "恢复自动", and per-role extras
// (effort of chat roles, voice / speed / preview of tts, a transcription trial of stt).
import { useEffect, useId, useState } from 'react';
import type { ProviderSettings, Role, RoleBinding, RoleState, TrialResult, VoiceList } from '@lt/contracts';
import { SettingsError, type SettingsApi } from './api';
import { bindingLabel, candidatesFor, sameBinding, weakToolModel, type Candidate } from './form';
import { TrialLine } from './shared';
import { CAP_TEXT, ROLES, ROLE_CAP, ROLE_TEXT, SOURCE_TEXT, errorText } from './text';
import { SttTrial, VoicePreview, type RecordOnce } from './VoicePanels';

const AUTO = '__auto';

/** What the role does when it has no model (v0.3 behaviour). */
const NONE_TEXT: Partial<Record<Role, string>> = {
  tts: '免费的 edge-tts 语音',
  stt: '浏览器自带的语音识别（Web Speech）',
  align: '按字数估计每个字的时间',
  lesson_writer: '只能讲备好脚本的样例题',
  task: '用备课模型',
  answerer: '只回答预备好的问答',
  vision: '不读题图',
};

export function RolesPanel({
  api,
  settings,
  onSettings,
  record,
}: {
  api: SettingsApi;
  settings: ProviderSettings;
  onSettings: (s: ProviderSettings) => void;
  record?: RecordOnce;
}) {
  const [busy, setBusy] = useState<Role | null>(null);
  const [error, setError] = useState<{ role: Role; text: string } | null>(null);

  const assign = async (role: Role, binding: RoleBinding | null): Promise<void> => {
    setBusy(role);
    setError(null);
    try {
      onSettings(await api.roles({ assign: [{ role, binding }] }));
    } catch (e) {
      setError({ role, text: e instanceof SettingsError ? e.message : '没保存上，再试一次。' });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="st-roles">
      {ROLES.map((role) => {
        const state = settings.roles.find((r) => r.role === role) ?? { role, binding: null, source: 'none' as const };
        return (
          <RoleRow
            key={role}
            api={api}
            settings={settings}
            state={state}
            busy={busy === role}
            error={error?.role === role ? error.text : ''}
            assign={(b) => assign(role, b)}
            record={record}
          />
        );
      })}
    </div>
  );
}

function RoleRow({
  api,
  settings,
  state,
  busy,
  error,
  assign,
  record,
}: {
  api: SettingsApi;
  settings: ProviderSettings;
  state: RoleState;
  busy: boolean;
  error: string;
  assign: (b: RoleBinding | null) => Promise<void>;
  record?: RecordOnce;
}) {
  const role = state.role;
  const selectId = useId();
  const list = candidatesFor(role, settings);
  const b = state.binding;
  const chosen = state.source === 'settings' && b ? list.findIndex((c) => sameBinding(b, c.conn.id, c.model.id)) : -1;
  const [trial, setTrial] = useState<TrialResult | null>(null);
  const [trying, setTrying] = useState(false);
  useEffect(() => setTrial(null), [b?.connection, b?.model, b?.voice]);
  const model = b ? settings.connections.find((c) => c.id === b.connection)?.models?.find((m) => m.id === b.model) : undefined;
  const chat = role === 'lesson_writer' || role === 'task' || role === 'answerer';

  const pick = (value: string): void => {
    if (value === AUTO) return void assign(null);
    const c = list[Number(value)];
    if (c) void assign({ connection: c.conn.id, model: c.model.id });
  };
  const tryIt = async (): Promise<void> => {
    if (!b) return;
    setTrying(true);
    try {
      setTrial(await api.test(b.connection, { role, model: b.model, voice: b.voice ?? null }));
    } catch (e) {
      setTrial({ ok: false, message: e instanceof SettingsError ? e.message : '没连上，检查地址和密钥再试一次。' });
    } finally {
      setTrying(false);
    }
  };

  return (
    <section className="st-role card" data-role={role} aria-label={`角色 ${ROLE_TEXT[role].label}`}>
      <div className="st-role-head">
        <div>
          <h3>{ROLE_TEXT[role].label}</h3>
          <p className="st-hint">{ROLE_TEXT[role].hint}</p>
        </div>
        <div className="st-role-now">
          <span className={`st-tag src-${state.source}`}>{SOURCE_TEXT[state.source]}</span>
          <span data-testid={`role-${role}-now`}>{b ? bindingLabel(b, settings) : NONE_TEXT[role]}</span>
        </div>
      </div>
      {state.reason && <p className="st-hint">{state.reason}</p>}
      {role === 'answerer' && b && weakToolModel(b.model) && (
        <p className="st-hint" data-testid="answerer-weak-tools">
          {b.model} 做不好开课、出题、排大纲这些事：课堂里现场回答可以用它，聊天和导学请换一个更强的模型。
        </p>
      )}
      <div className="st-role-pick">
        <label htmlFor={selectId}>指定模型</label>
        <select id={selectId} value={chosen >= 0 ? String(chosen) : AUTO} onChange={(e) => pick(e.target.value)} disabled={busy}>
          <option value={AUTO}>{role === 'tts' ? '不指定（用免费的 edge-tts）' : '自动选择（或用环境变量的设置）'}</option>
          {groupByConn(list).map(([name, items]) => (
            <optgroup key={name} label={name}>
              {items.map(({ c, i }) => (
                <option key={i} value={String(i)}>
                  {c.model.id}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        {state.source === 'settings' && (
          <button onClick={() => void assign(null)} disabled={busy}>
            恢复自动
          </button>
        )}
        {b && (
          <button onClick={() => void tryIt()} disabled={busy || trying} title="发一次很小的请求，确认这个模型能用（可能计费）">
            {trying ? '试连中…' : '试连'}
          </button>
        )}
      </div>
      {list.length === 0 && <p className="st-hint">还没有能「{ROLE_TEXT[role].label}」的模型（需要能力：{capName(role)}）。先在上面添加连接并查模型，或者手动改模型的能力。</p>}
      {busy && <p className="st-muted">保存中…</p>}
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}
      <TrialLine result={trial} />

      {chat && b && state.source === 'settings' && model?.effort && (
        <div className="st-role-pick">
          <label htmlFor={`${selectId}-effort`}>思考强度</label>
          <select
            id={`${selectId}-effort`}
            value={b.effort ?? ''}
            onChange={(e) => void assign({ ...b, effort: (e.target.value || null) as RoleBinding['effort'] })}
            disabled={busy}
          >
            <option value="">默认{role === 'answerer' ? '（低，回答要快）' : ''}</option>
            <option value="low">低</option>
            <option value="medium">中</option>
            <option value="high">高</option>
          </select>
        </div>
      )}
      {role === 'tts' && b && <TtsExtras api={api} binding={b} editable={!busy} assign={assign} />}
      {role === 'stt' && b && <SttTrial api={api} connection={b.connection} model={b.model} record={record} />}
    </section>
  );
}

const capName = (role: Role): string => CAP_TEXT[ROLE_CAP[role]];

function groupByConn(list: Candidate[]): [string, { c: Candidate; i: number }[]][] {
  const out = new Map<string, { c: Candidate; i: number }[]>();
  list.forEach((c, i) => {
    const name = `${c.conn.name}${c.conn.origin === 'env' ? '（环境变量）' : ''}`;
    out.set(name, [...(out.get(name) ?? []), { c, i }]);
  });
  return [...out.entries()];
}

/** Voice and speed of the tts role, then the preview. Voices come from the server; typed by hand when it has no list. */
function TtsExtras({ api, binding, editable, assign }: { api: SettingsApi; binding: RoleBinding; editable: boolean; assign: (b: RoleBinding) => Promise<void> }) {
  const [voices, setVoices] = useState<VoiceList | null>(null);
  const [voiceError, setVoiceError] = useState('');
  const [voice, setVoice] = useState(binding.voice ?? '');
  const [speed, setSpeed] = useState(binding.speed ?? 1);
  const vid = useId();
  useEffect(() => {
    setVoice(binding.voice ?? '');
    setSpeed(binding.speed ?? 1);
  }, [binding.voice, binding.speed]);
  useEffect(() => {
    let dead = false;
    setVoices(null);
    setVoiceError('');
    api
      .voices(binding.connection, binding.model)
      .then((v) => !dead && setVoices(v))
      .catch((e: unknown) => !dead && setVoiceError(e instanceof SettingsError ? e.message : '拿不到音色列表。'));
    return () => {
      dead = true;
    };
  }, [api, binding.connection, binding.model]);
  const list = voices?.status === 'ok' ? (voices.voices ?? []) : [];
  const dirty = voice !== (binding.voice ?? '') || speed !== (binding.speed ?? 1);
  const speedOk = speed >= 0.5 && speed <= 2;

  return (
    <div className="st-tts">
      <div className="st-role-pick">
        <label htmlFor={vid}>音色</label>
        {list.length > 0 ? (
          <select id={vid} value={voice} onChange={(e) => setVoice(e.target.value)}>
            <option value="">默认音色</option>
            {!list.some((v) => v.id === voice) && voice && <option value={voice}>{voice}</option>}
            {list.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
                {v.langs?.length ? `（${v.langs.join('、')}）` : ''}
              </option>
            ))}
          </select>
        ) : (
          <input id={vid} value={voice} onChange={(e) => setVoice(e.target.value)} placeholder="音色 id，例如 alloy" spellCheck={false} />
        )}
        <label htmlFor={`${vid}-speed`}>语速</label>
        <input
          id={`${vid}-speed`}
          type="number"
          min={0.5}
          max={2}
          step={0.1}
          value={speed}
          onChange={(e) => setSpeed(Number(e.target.value))}
          className="st-num"
        />
        <button className="primary" disabled={!editable || !dirty || !speedOk} onClick={() => void assign({ ...binding, voice: voice || null, speed: speed === 1 ? null : speed })}>
          保存音色和语速
        </button>
      </div>
      {voices && voices.status !== 'ok' && <p className="st-hint">拿不到音色列表（{voices.message || errorText(voices.status)}），请手动填写音色 id。</p>}
      {voiceError && <p className="st-hint">{voiceError} 可以手动填写音色 id。</p>}
      {!speedOk && <p className="st-result bad">语速要在 0.5 到 2 之间。</p>}
      <VoicePreview api={api} target={{ connection: binding.connection, model: binding.model, voice: voice || null, speed }} />
    </div>
  );
}
