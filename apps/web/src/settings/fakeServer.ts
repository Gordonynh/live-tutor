// An in-memory stand-in for /api/settings/* (docs/V04-ARCH.md §6.1), for the unit tests (as `fetch`)
// and the e2e test (behind page.route) while the providers / voice handlers are not written. It keeps
// the contract's rules that the page depends on: keys never come back, "***" / absent keeps a key, ""
// clears it, env connections are read-only (409), roles accept only models with the capability (400).
// Detection answers like the protocol mock (tutor.testing.provider_mock): key "lt-mock-key".
// Not used by the app itself.
import type {
  Capability,
  ConnectionIn,
  ConnectionView,
  DetectResult,
  ModelInfo,
  ModelOverride,
  Preset,
  ProviderSettings,
  Role,
  RoleBinding,
  RoleState,
  RolesUpdate,
  TrialRequest,
} from '@lt/contracts';

export const MOCK_KEY = 'lt-mock-key';

const ROLE_CAP: Record<Role, Capability> = { lesson_writer: 'chat', task: 'chat', answerer: 'chat', vision: 'vision', tts: 'tts', stt: 'stt', align: 'stt_words' };
const ROLES = Object.keys(ROLE_CAP) as Role[];

export const PRESETS: Preset[] = [
  { id: 'anthropic', label: 'Anthropic', kind: 'anthropic', base_url: 'https://api.anthropic.com', key_env: 'ANTHROPIC_API_KEY', hint: '中国大陆无法直连；可改成兼容 Anthropic 接口的网关地址' },
  { id: 'deepseek', label: 'DeepSeek', kind: 'openai', base_url: 'https://api.deepseek.com', key_env: 'DEEPSEEK_API_KEY' },
  { id: 'custom', label: '其他 OpenAI 兼容地址', kind: 'openai', base_url: '' },
];

interface Stored {
  id: string;
  origin: 'settings' | 'env';
  input: ConnectionIn;
  key: string | null;
  headers: Record<string, string>;
  detected: ModelInfo[];
  detected_at: string | null;
  last_error: DetectResult['status'] | null;
}

export interface FakeRequest {
  method: string;
  path: string;
  body: unknown;
}

export interface FakeState {
  conns: Stored[];
  roles: Partial<Record<Role, RoleBinding>>;
  log: FakeRequest[];
  /** answer every route with this status (e.g. 501 before the handlers exist) */
  forceStatus?: number;
}

export function fakeState(): FakeState {
  return { conns: [], roles: {}, log: [] };
}

/** An env connection as the service would make from OPENAI_API_KEY (read-only on the page). */
export function addEnvConnection(s: FakeState, models: ModelInfo[]): void {
  s.conns.push({
    id: 'env-openai',
    origin: 'env',
    input: { name: '环境变量 OPENAI_API_KEY', kind: 'openai', base_url: 'https://api.openai.com/v1', key_env: 'OPENAI_API_KEY' },
    key: 'from-env',
    headers: {},
    detected: models,
    detected_at: '2026-12-10T08:00:00Z',
    last_error: null,
  });
}

const NAME_RULES: [RegExp, Capability[]][] = [
  [/whisper/i, ['stt', 'stt_words']],
  [/transcribe|asr|paraformer/i, ['stt']],
  [/tts|speech/i, ['tts']],
  [/embed/i, ['embedding']],
  [/-vl|vl-|vision|gpt-4o|claude-/i, ['chat', 'vision']],
];

/** What GET …/models of the protocol mock lists, classified like the providers package would. */
function listModels(c: ConnectionIn, key: string | null): DetectResult {
  const url = c.base_url;
  if (!/^https?:\/\/[^/@\s]+/.test(url)) return { status: 'invalid_url', models: [], message: '地址格式不对' };
  if (/unreachable|:1\//.test(url)) return { status: 'unreachable', models: [], message: '连不上这个地址' };
  if (/nolist/.test(url)) return { status: 'unsupported', http_status: 404, models: [], message: '这个地址不提供模型列表，请手动添加模型' };
  if (key !== MOCK_KEY) return { status: 'auth', http_status: 401, models: [], message: '密钥无效或已过期' };
  if (c.kind === 'anthropic')
    return {
      status: 'ok',
      http_status: 200,
      models: ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5'].map((id) => ({ id, caps: ['chat', 'vision'], evidence: 'metadata', source: 'listed', effort: true })),
    };
  const ids = ['deepseek-chat', 'qwen-vl-max', 'tts-1', 'gpt-4o-mini-tts', 'whisper-1', 'gpt-4o-transcribe', 'text-embedding-3-small'];
  return {
    status: 'ok',
    http_status: 200,
    models: ids.map((id) => ({ id, caps: NAME_RULES.find(([re]) => re.test(id))?.[1] ?? ['chat'], evidence: 'name', source: 'listed' })),
  };
}

function merged(c: Stored): ModelInfo[] {
  const over = new Map<string, ModelOverride>((c.input.models ?? []).map((o) => [o.id, o]));
  const out: ModelInfo[] = [];
  for (const m of c.detected) {
    const o = over.get(m.id);
    if (o?.hidden) continue;
    out.push(o?.caps ? { ...m, caps: o.caps, evidence: 'user' } : m);
  }
  for (const o of over.values())
    if (!o.hidden && !c.detected.some((m) => m.id === o.id)) out.push({ id: o.id, caps: o.caps ?? [], evidence: 'user', source: 'manual' });
  return out;
}

function view(c: Stored): ConnectionView {
  const i = c.input;
  return {
    id: c.id,
    origin: c.origin,
    name: i.name,
    kind: i.kind,
    base_url: i.base_url,
    key_set: !!c.key,
    key_source: c.origin === 'env' || i.key_env ? (c.key ? 'env' : 'none') : c.key ? 'settings' : 'none',
    key_env: i.key_env ?? null,
    headers: Object.fromEntries(Object.keys(c.headers).map((k) => [k, '***'])),
    api_version: i.api_version ?? null,
    preset: i.preset ?? null,
    enabled: i.enabled ?? true,
    models: merged(c),
    overrides: (i.models ?? []).map((o) => ({ ...o })),
    detected_at: c.detected_at,
    last_error: c.last_error === 'ok' ? null : (c.last_error as ConnectionView['last_error']),
  };
}

function roleStates(s: FakeState): RoleState[] {
  const views = s.conns.filter((c) => c.input.enabled !== false).map(view);
  const cands = (role: Role): RoleBinding[] =>
    views.flatMap((v) => (v.models ?? []).filter((m) => m.caps?.includes(ROLE_CAP[role])).map((m) => ({ connection: v.id, model: m.id })));
  return ROLES.map((role) => {
    const set = s.roles[role];
    if (set && s.conns.some((c) => c.id === set.connection)) return { role, binding: set, source: 'settings', candidates: cands(role) };
    const first = role === 'tts' || role === 'align' ? undefined : cands(role)[0];
    return first
      ? { role, binding: first, source: 'auto', reason: '自动：第一个有这个能力的模型', candidates: cands(role) }
      : { role, binding: null, source: 'none', reason: role === 'tts' ? '没有指定，用 edge-tts' : null, candidates: cands(role) };
  });
}

function settings(s: FakeState): ProviderSettings {
  return { version: 1, connections: s.conns.map(view), roles: roleStates(s), presets: PRESETS };
}

function keyFrom(input: ConnectionIn, old: string | null): string | null {
  if (input.api_key == null || input.api_key === '***') return old;
  return input.api_key === '' ? null : input.api_key;
}

function headersFrom(input: ConnectionIn, old: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(input.headers ?? {}).map(([k, v]) => [k, v === '***' ? (old[k] ?? '') : v]));
}

const res = (status: number, body?: unknown, type = 'application/json'): Response =>
  new Response(body === undefined ? null : type === 'application/json' ? JSON.stringify(body) : (body as BodyInit), {
    status,
    headers: { 'Content-Type': type },
  });

let seq = 0;

/** Handles one request; `path` is after /api/settings. */
export async function handle(s: FakeState, method: string, path: string, body: unknown): Promise<Response> {
  s.log.push({ method, path, body });
  if (s.forceStatus) return res(s.forceStatus, { detail: 'not_implemented' });
  const [route, query] = path.split('?') as [string, string | undefined];
  const m = route.match(/^\/connections\/([^/]+)(?:\/(detect|test))?$/);
  const conn = m ? s.conns.find((c) => c.id === decodeURIComponent(m[1]!)) : undefined;

  if (method === 'GET' && route === '/providers') return res(200, settings(s));
  if (method === 'POST' && route === '/probe') {
    const input = body as ConnectionIn;
    const editing = s.conns.find((c) => c.id === new URLSearchParams(query ?? '').get('connection'));
    return res(200, listModels(input, keyFrom(input, editing?.key ?? null)));
  }
  if (method === 'POST' && route === '/connections') {
    const input = body as ConnectionIn;
    if (!input?.name || !input.kind || typeof input.base_url !== 'string') return res(422, { detail: [{ loc: ['body', 'name'], msg: 'required' }] });
    const c: Stored = { id: `conn-${(++seq).toString(16).padStart(8, '0')}`, origin: 'settings', input: { ...input, api_key: undefined }, key: keyFrom(input, null), headers: headersFrom(input, {}), detected: [], detected_at: null, last_error: null };
    s.conns.push(c);
    return res(200, view(c));
  }
  if (m && !conn) return res(404, { detail: '没有这个连接' });
  if (conn && !m![2]) {
    if (conn.origin === 'env' && method !== 'GET') return res(409, { detail: '环境变量连接是只读的' });
    if (method === 'PUT') {
      const input = body as ConnectionIn;
      conn.key = keyFrom(input, conn.key);
      conn.headers = headersFrom(input, conn.headers);
      conn.input = { ...input, api_key: undefined };
      return res(200, view(conn));
    }
    if (method === 'DELETE') {
      s.conns = s.conns.filter((c) => c !== conn);
      return res(204);
    }
  }
  if (conn && m![2] === 'detect' && method === 'POST') {
    const r = listModels(conn.input, conn.key);
    conn.last_error = r.status;
    if (r.status === 'ok') {
      conn.detected = r.models ?? [];
      conn.detected_at = new Date().toISOString();
    }
    return res(200, r);
  }
  if (conn && m![2] === 'test' && method === 'POST') {
    const t = body as TrialRequest;
    if (conn.key !== MOCK_KEY) return res(200, { ok: false, code: 'auth', http_status: 401, message: '密钥无效或已过期' });
    const sample = t.role === 'tts' ? '时长 0.4 秒' : t.role === 'stt' || t.role === 'align' ? '今天天气很好' : '好';
    return res(200, { ok: true, latency_ms: 42, message: '通过', sample });
  }
  if (method === 'PUT' && route === '/roles') {
    for (const a of (body as RolesUpdate).assign) {
      if (!a.binding) {
        delete s.roles[a.role];
        continue;
      }
      const c = s.conns.find((x) => x.id === a.binding!.connection);
      const model = c && merged(c).find((x) => x.id === a.binding!.model);
      if (!model) return res(400, { detail: '连接上没有这个模型' });
      if (!model.caps?.includes(ROLE_CAP[a.role])) return res(400, { detail: `模型 ${model.id} 没有这个角色需要的能力` });
      s.roles[a.role] = a.binding;
    }
    return res(200, settings(s));
  }
  if (method === 'GET' && route === '/voices') {
    const q = new URLSearchParams(query ?? '');
    return res(200, q.get('model')?.includes('tts')
      ? { status: 'ok', scope: 'static', voices: [{ id: 'alloy', label: 'Alloy', langs: ['zh', 'en'] }, { id: 'nova', label: 'Nova', langs: ['zh'] }] }
      : { status: 'unsupported', voices: [], message: '这个模型没有音色列表' });
  }
  if (method === 'POST' && route === '/voice/preview') return res(200, new Uint8Array([0xff, 0xf3, 0x44, 0xc4, 0, 0, 0, 0]), 'audio/mpeg');
  if (method === 'POST' && route === '/voice/timing') {
    const text = [...((body as { text: string }).text ?? '')].filter((ch) => /\p{L}|\p{N}/u.test(ch));
    return res(200, { dur: text.length * 180, timing: 'aligned', coverage: 0.96, words: text.map((ch, i) => ({ text: ch, t0: i * 180, t1: i * 180 + 170 })) });
  }
  if (method === 'POST' && route === '/voice/transcribe') return res(200, { text: '今天天气很好', words: [] });
  return res(404, { detail: 'Not Found' });
}

/** A `fetch` for the unit tests: routes /api/settings/* to `handle`, everything else 404. */
export function fakeFetch(s: FakeState): typeof fetch {
  return async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const path = url.replace(/^https?:\/\/[^/]+/, '');
    if (!path.startsWith('/api/settings')) return res(404, { detail: 'Not Found' });
    let body: unknown = undefined;
    if (typeof init?.body === 'string') body = JSON.parse(init.body);
    else if (init?.body instanceof FormData) body = Object.fromEntries([...init.body.entries()].map(([k, v]) => [k, typeof v === 'string' ? v : `<${(v as Blob).size} bytes>`]));
    return handle(s, init?.method ?? 'GET', path.slice('/api/settings'.length), body);
  };
}
