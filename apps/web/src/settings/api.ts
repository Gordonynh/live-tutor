// REST client of the settings page: /api/settings/* (docs/V04-ARCH.md §6.1). Types come from
// @lt/contracts. Upstream failures arrive as 200 with a `status` / `code` inside DetectResult /
// TrialResult; only our own service's errors (400/404/409/422/501, network) throw SettingsError.
import type {
  ConnectionIn,
  ConnectionView,
  DetectResult,
  ProviderSettings,
  RolesUpdate,
  TimingPreview,
  TrialRequest,
  TrialResult,
  VoiceList,
  VoicePreviewRequest,
  WordTime,
} from '@lt/contracts';

export class SettingsError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const BASE = '/api/settings';

/** Chinese message for a failed response of our own service (never an upstream body). */
export async function errorMessage(res: Response): Promise<string> {
  let detail: unknown;
  try {
    detail = ((await res.json()) as { detail?: unknown }).detail;
  } catch {
    /* not JSON: a proxy page */
  }
  if (res.status === 501) return '设置接口还没有实现：讲题服务的版本太旧，或者这部分还在开发。';
  if (res.status === 422 && Array.isArray(detail)) {
    const fields = detail
      .map((d) => (d as { loc?: unknown[] }).loc?.filter((x) => typeof x === 'string' && x !== 'body').join('.'))
      .filter(Boolean);
    return `填写的内容不合格${fields.length ? `：${[...new Set(fields)].join('、')}` : ''}`;
  }
  if (typeof detail === 'string' && detail.trim() && detail !== 'not_implemented') return detail;
  if (res.status === 404) return '找不到这个连接，可能已经被删掉了。请刷新页面。';
  if (res.status === 409) return '这个连接来自环境变量，在页面上不能改或删。';
  if (res.status >= 500) return `讲题服务出错了（HTTP ${res.status}）。`;
  return `请求失败（HTTP ${res.status}）。`;
}

async function call(path: string, init?: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, init);
  } catch (err) {
    if ((err as Error)?.name === 'AbortError') throw err;
    throw new SettingsError(0, '连不上讲题服务。先运行 pnpm dev（或者 tutor 服务）再刷新。');
  }
  // the dev proxy answers 502/504 when nothing listens behind it
  if (res.status === 502 || res.status === 504) throw new SettingsError(res.status, '连不上讲题服务。先运行 pnpm dev（或者 tutor 服务）再刷新。');
  if (!res.ok) throw new SettingsError(res.status, await errorMessage(res));
  return res;
}

const json = (body: unknown, method = 'POST', signal?: AbortSignal): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
  signal,
});

async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  return (await (await call(path, init)).json()) as T;
}

export const settingsApi = {
  load: (): Promise<ProviderSettings> => getJson('/providers'),
  create: (c: ConnectionIn): Promise<ConnectionView> => getJson('/connections', json(c)),
  update: (id: string, c: ConnectionIn): Promise<ConnectionView> => getJson(`/connections/${encodeURIComponent(id)}`, json(c, 'PUT')),
  remove: async (id: string): Promise<void> => void (await call(`/connections/${encodeURIComponent(id)}`, { method: 'DELETE' })),
  detect: (id: string): Promise<DetectResult> => getJson(`/connections/${encodeURIComponent(id)}/detect`, { method: 'POST' }),
  test: (id: string, req: TrialRequest, signal?: AbortSignal): Promise<TrialResult> =>
    getJson(`/connections/${encodeURIComponent(id)}/test`, json(req, 'POST', signal)),
  /** Detect with the unsaved form; `connection` = the connection being edited, whose stored key and
   * header values stand in for the ones the form leaves out / sends as ***. Nothing is stored. */
  probe: (c: ConnectionIn, connection?: string): Promise<DetectResult> =>
    getJson(`/probe${connection ? `?${new URLSearchParams({ connection }).toString()}` : ''}`, json(c)),
  roles: (u: RolesUpdate): Promise<ProviderSettings> => getJson('/roles', json(u, 'PUT')),
  voices: (connection: string, model: string): Promise<VoiceList> =>
    getJson(`/voices?${new URLSearchParams({ connection, model }).toString()}`),
  /** Synthesised audio of a short text; nothing is stored on the server. */
  preview: async (req: VoicePreviewRequest, signal?: AbortSignal): Promise<Blob> => {
    const audio = await (await call('/voice/preview', json(req, 'POST', signal))).blob();
    if (!audio.size || !audio.type.startsWith('audio/')) throw new SettingsError(200, '服务没有返回可以播放的音频。');
    return audio;
  },
  timing: (req: VoicePreviewRequest, signal?: AbortSignal): Promise<TimingPreview> => getJson('/voice/timing', json(req, 'POST', signal)),
  /** Transcribe one clip (≤ 1 MB); the audio is discarded by the server. */
  transcribe: (audio: Blob, connection: string, model: string, signal?: AbortSignal): Promise<{ text: string; words?: WordTime[] }> => {
    const form = new FormData();
    form.append('file', audio, audio instanceof File ? audio.name : 'clip.wav');
    form.append('connection', connection);
    form.append('model', model);
    return getJson('/voice/transcribe', { method: 'POST', body: form, signal });
  },
};

export type SettingsApi = typeof settingsApi;
