// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/components/settings/VoicePreviewPanel.tsx (DeepTutor 1.6.15): a keyed preview request that a
// new model / voice / speed invalidates, abort on unmount, object URL revoked when replaced. Changed: our
// REST (`VoicePreviewRequest` by connection + model, no draft catalog), Chinese text, no i18next /
// lucide / Tailwind; added the word-timing preview and the transcription trial.
import { useEffect, useId, useRef, useState } from 'react';
import type { TimingPreview } from '@lt/contracts';
import { SettingsError, type SettingsApi } from './api';

const SAMPLE = '你好，我是你的讲题老师。我们先看第一问：底面是边长为 2 的正方形。';
const MAX_CHARS = 200;

export interface VoiceTarget {
  connection: string;
  model: string;
  voice?: string | null;
  speed?: number | null;
}

/** "试听" and "时间轴预览" of the tts role. Any change of the target starts over (key). */
export function VoicePreview(props: { api: SettingsApi; target: VoiceTarget }) {
  const t = props.target;
  return <PreviewRequest key={`${t.connection}|${t.model}|${t.voice ?? ''}|${t.speed ?? ''}`} {...props} />;
}

function PreviewRequest({ api, target }: { api: SettingsApi; target: VoiceTarget }) {
  const [text, setText] = useState(SAMPLE);
  const [pending, setPending] = useState<'' | 'audio' | 'timing'>('');
  const [url, setUrl] = useState<string | null>(null);
  const [timing, setTiming] = useState<TimingPreview | null>(null);
  const [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null);
  const textId = useId();
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url);
    },
    [url],
  );
  const clear = (): void => {
    controller.current?.abort();
    controller.current = null;
    setPending('');
    setUrl(null);
    setTiming(null);
    setError('');
  };
  const request = { connection: target.connection, model: target.model, voice: target.voice ?? null, speed: target.speed ?? null, text: text.trim() };

  const go = async (what: 'audio' | 'timing'): Promise<void> => {
    clear();
    const req = new AbortController();
    controller.current = req;
    setPending(what);
    // the synthesis (and, for the timing, one transcription) may take a while; give up after 60 s
    const timeout = setTimeout(() => req.abort(), 60_000);
    try {
      if (what === 'audio') {
        const audio = await api.preview(request, req.signal);
        if (!req.signal.aborted) setUrl(URL.createObjectURL(audio));
      } else {
        const r = await api.timing(request, req.signal);
        if (!req.signal.aborted) setTiming(r);
      }
    } catch (e) {
      if (!req.signal.aborted) setError(e instanceof SettingsError ? e.message : '合成失败。');
      else if (controller.current === req) setError('等了 60 秒还没有结果，已经取消。');
    } finally {
      clearTimeout(timeout);
      if (controller.current === req) setPending('');
    }
  };

  return (
    <section className="st-sub" aria-label="试听">
      <label htmlFor={textId}>试听的句子</label>
      <textarea
        id={textId}
        rows={2}
        value={text}
        maxLength={MAX_CHARS}
        onChange={(e) => {
          clear();
          setText(e.target.value);
        }}
      />
      <p className="st-hint">用当前选的模型和音色合成，不保存；服务商可能按字数计费。</p>
      <div className="st-actions">
        <button onClick={() => void go('audio')} disabled={!!pending || !text.trim()}>
          {pending === 'audio' ? '合成中…' : '试听'}
        </button>
        <button onClick={() => void go('timing')} disabled={!!pending || !text.trim()} title="看每个字的时间从哪里来：引擎自带、识别对齐，还是按字数估计">
          {pending === 'timing' ? '计算中…' : '时间轴预览'}
        </button>
        {pending && <button onClick={clear}>取消</button>}
      </div>
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}
      {url && <audio aria-label="试听的声音" src={url} controls autoPlay />}
      {timing && <TimingView t={timing} />}
    </section>
  );
}

const TIMING_TEXT: Record<TimingPreview['timing'], string> = {
  engine: '语音引擎自带的字级时间',
  aligned: '用识别模型对齐的字级时间',
  interp: '按字数估计（没有字级时间）',
};

export function TimingView({ t }: { t: TimingPreview }) {
  return (
    <div className="st-timing" data-testid="timing">
      <p>
        {TIMING_TEXT[t.timing]} · 时长 {(t.dur / 1000).toFixed(1)} 秒 · 覆盖率 {Math.round(t.coverage * 100)}%
        {t.timing === 'aligned' && t.coverage < 0.85 && <span className="st-bad">（低于 85%，备课时不会用这份对齐）</span>}
      </p>
      {t.message && <p className="st-hint">{t.message}</p>}
      {(t.words?.length ?? 0) > 0 && (
        <ol className="st-words">
          {t.words!.map((w, i) => (
            <li key={i} title={`${(w.t0 / 1000).toFixed(2)}–${(w.t1 / 1000).toFixed(2)} 秒`}>
              <b>{w.text}</b>
              <small>{(w.t0 / 1000).toFixed(2)}</small>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** Records one utterance; resolves with a WAV (the voice package's capture module, when it exists). */
export type RecordOnce = (signal: AbortSignal) => Promise<Blob>;

const MAX_BYTES = 1024 * 1024;

/** "录一句试试" of the stt role: the transcript is only shown, nothing is stored. */
export function SttTrial({ api, connection, model, record }: { api: SettingsApi; connection: string; model: string; record?: RecordOnce }) {
  const [pending, setPending] = useState<'' | 'record' | 'send'>('');
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null);
  const fileId = useId();
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    // another model: the old transcript no longer says anything
    setText(null);
    setError('');
  }, [connection, model]);

  const send = async (audio: Blob, req: AbortController): Promise<void> => {
    if (audio.size > MAX_BYTES) throw new SettingsError(413, '录音太长了（超过 1 MB），请录短一点。');
    setPending('send');
    const r = await api.transcribe(audio, connection, model, req.signal);
    if (!req.signal.aborted) setText(r.text);
  };
  const go = async (get: (signal: AbortSignal) => Promise<Blob>): Promise<void> => {
    controller.current?.abort();
    const req = new AbortController();
    controller.current = req;
    setText(null);
    setError('');
    try {
      const audio = await get(req.signal);
      await send(audio, req);
    } catch (e) {
      if (!req.signal.aborted) setError(e instanceof SettingsError ? e.message : e instanceof Error && e.name === 'NotAllowedError' ? '没有拿到麦克风权限。' : '识别失败。');
    } finally {
      if (controller.current === req) setPending('');
    }
  };

  return (
    <section className="st-sub" aria-label="试试识别">
      <div className="st-actions">
        {record && (
          <button
            onClick={() => {
              setPending('record');
              void go(record);
            }}
            disabled={!!pending}
          >
            {pending === 'record' ? '在听，请说一句…' : '录一句试试'}
          </button>
        )}
        <label className="st-file" htmlFor={fileId}>
          选一段录音试试
          <input
            id={fileId}
            type="file"
            accept="audio/*"
            disabled={!!pending}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (f) void go(async () => f);
            }}
          />
        </label>
        {pending === 'send' && <span className="st-muted">识别中…</span>}
      </div>
      <p className="st-hint">录音只用来识别这一次，服务端不保存；识别结果只显示在这里。</p>
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}
      {text != null && (
        <p className="st-result ok" role="status">
          识别结果：{text ? `「${text}」` : '（没有听到说话）'}
        </p>
      )}
    </section>
  );
}
