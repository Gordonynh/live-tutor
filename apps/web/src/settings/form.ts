// Pure logic of the settings page: the connection form and its masking rules, model overrides, the
// models each role may use. Kept free of React so the rules are unit-tested on their own.
//
// Masking (contracts.settings, DeepTutor's mask-and-restore rule): the page never sees a stored key.
// On save, `api_key` absent keeps the stored key, "" clears it, anything else replaces it; a header
// value "***" keeps the stored value.
import type { Capability, ConnKind, ConnectionIn, ConnectionView, ModelInfo, ModelOverride, Preset, ProviderSettings, Role, RoleBinding } from '@lt/contracts';
import { ROLE_CAP } from './text';

export const MASK = '***';

export interface ConnDraft {
  name: string;
  kind: ConnKind;
  base_url: string;
  /** what the user typed; '' = leave the stored key alone */
  api_key: string;
  /** remove the stored key on save */
  clearKey: boolean;
  keyMode: 'direct' | 'env';
  key_env: string;
  /** one "Name: value" per line; stored values show as *** */
  headers: string;
  api_version: string;
  preset: string | null;
  enabled: boolean;
}

export function draftFromPreset(p: Preset | undefined): ConnDraft {
  return {
    name: p?.label ?? '',
    kind: p?.kind ?? 'openai',
    base_url: p?.base_url ?? '',
    api_key: '',
    clearKey: false,
    keyMode: 'direct',
    key_env: p?.key_env ?? '',
    headers: '',
    api_version: '',
    preset: p?.id ?? null,
    enabled: true,
  };
}

export function draftFromView(v: ConnectionView): ConnDraft {
  return {
    name: v.name,
    kind: v.kind,
    base_url: v.base_url,
    api_key: '',
    clearKey: false,
    keyMode: v.key_env ? 'env' : 'direct',
    key_env: v.key_env ?? '',
    headers: Object.keys(v.headers ?? {})
      .map((k) => `${k}: ${MASK}`)
      .join('\n'),
    api_version: v.api_version ?? '',
    preset: v.preset ?? null,
    enabled: v.enabled ?? true,
  };
}

const HEADER_NAME = /^[A-Za-z0-9!#$%&'*+.^_`|~-]+$/;

export function parseHeaders(text: string): { headers: Record<string, string> } | { error: string } {
  const headers: Record<string, string> = {};
  for (const [i, raw] of text.split('\n').entries()) {
    const line = raw.trim();
    if (!line) continue;
    const at = line.indexOf(':');
    const name = at > 0 ? line.slice(0, at).trim() : '';
    const value = at > 0 ? line.slice(at + 1).trim() : '';
    if (!name || !HEADER_NAME.test(name) || !value) return { error: `第 ${i + 1} 行的请求头要写成「名称: 值」` };
    headers[name] = value;
  }
  return { headers };
}

/** scheme://host:port of a URL, or null. The server keeps a stored key and header values only
 * while a connection's base URL stays on the same origin (FIX4 #3). */
export function urlOrigin(url: string): string | null {
  try {
    const u = new URL(url.trim());
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.origin.toLowerCase() : null;
  } catch {
    return null;
  }
}

/** True when an edit moves the connection to another host while leaving the stored secrets: the
 * server will drop them, so the page asks for the key again. */
export function movesSecrets(d: ConnDraft, stored: ConnectionView | undefined): boolean {
  if (!stored) return false;
  const a = urlOrigin(d.base_url);
  return a !== null && a !== urlOrigin(stored.base_url);
}

/** Problems that stop a save, in Chinese; empty when the form can be sent. */
export function validate(d: ConnDraft): string[] {
  const out: string[] = [];
  if (!d.name.trim()) out.push('请填写连接名称');
  const url = d.base_url.trim();
  if (!url) out.push('请填写接口地址');
  else if (!/^https?:\/\/[^\s/]+/i.test(url)) out.push('接口地址要以 http:// 或 https:// 开头');
  else if (/^https?:\/\/[^/]*@/i.test(url)) out.push('接口地址里不能带用户名和密码，密钥请填在下面');
  if (d.keyMode === 'env' && !/^[A-Z][A-Z0-9_]*_API_KEY$/.test(d.key_env.trim())) out.push('环境变量名要是大写的 XXX_API_KEY');
  if (d.keyMode === 'direct' && d.api_key.trim() === MASK) out.push('密钥不能是 ***');
  const h = parseHeaders(d.headers);
  if ('error' in h) out.push(h.error);
  return out;
}

/** The user's model corrections that a connection carries: the stored overrides (hidden models
 * included); older servers without `overrides` get them rebuilt from the merged view. */
export function overridesOf(v: ConnectionView | undefined): ModelOverride[] {
  if (v?.overrides) return v.overrides.map((o) => ({ ...o, caps: o.caps ? [...o.caps] : o.caps }));
  return (v?.models ?? []).filter((m) => m.evidence === 'user' || m.source === 'manual').map((m) => ({ id: m.id, caps: [...(m.caps ?? [])] }));
}

/** Ids of the models the user hid on this connection. */
export function hiddenOf(v: ConnectionView): string[] {
  return overridesOf(v).filter((o) => o.hidden).map((o) => o.id);
}

/** The request body of a save. `prev` is the stored connection when editing. */
export function toConnectionIn(d: ConnDraft, prev?: ConnectionView, models?: ModelOverride[]): ConnectionIn {
  const h = parseHeaders(d.headers);
  const body: ConnectionIn = {
    name: d.name.trim(),
    kind: d.kind,
    base_url: d.base_url.trim(),
    key_env: d.keyMode === 'env' ? d.key_env.trim() : null,
    headers: 'headers' in h ? h.headers : {},
    api_version: d.kind === 'anthropic' && d.api_version.trim() ? d.api_version.trim() : null,
    preset: d.preset,
    models: models ?? overridesOf(prev),
    enabled: d.enabled,
  };
  if (d.clearKey || d.keyMode === 'env') {
    // switching to an environment variable drops a key stored in the file
    if (prev?.key_source === 'settings' || d.clearKey) body.api_key = '';
  } else if (d.api_key.trim()) body.api_key = d.api_key.trim();
  // absent api_key: the stored key stays
  return body;
}

/** The ConnectionIn that keeps everything of a stored connection, for edits of its models only. */
export function keepAll(v: ConnectionView, models: ModelOverride[]): ConnectionIn {
  return toConnectionIn(draftFromView(v), v, models);
}

export function withCaps(v: ConnectionView, id: string, caps: Capability[]): ModelOverride[] {
  const rest = overridesOf(v).filter((o) => o.id !== id);
  return [...rest, { id, caps }];
}

export function withHidden(v: ConnectionView, id: string): ModelOverride[] {
  const prev = overridesOf(v).find((o) => o.id === id);
  return [...overridesOf(v).filter((o) => o.id !== id), { ...prev, id, hidden: true }];
}

/** Shows a hidden model again; an override that only hid the model is dropped. */
export function withShown(v: ConnectionView, id: string): ModelOverride[] {
  return overridesOf(v).flatMap((o) => {
    if (o.id !== id) return [o];
    return o.caps == null ? [] : [{ ...o, hidden: false }];
  });
}

export interface Candidate {
  conn: ConnectionView;
  model: ModelInfo;
}

/** Models of enabled connections that have the capability the role needs. */
export function candidatesFor(role: Role, s: ProviderSettings): Candidate[] {
  const cap = ROLE_CAP[role];
  return s.connections
    .filter((c) => c.enabled !== false)
    .flatMap((conn) => (conn.models ?? []).filter((m) => (m.caps ?? []).includes(cap)).map((model) => ({ conn, model })));
}

export const sameBinding = (a: RoleBinding | null | undefined, conn: string, model: string): boolean => !!a && a.connection === conn && a.model === model;

/** The role a model is tried as by the "试连" button of the models table. */
export function trialRole(caps: readonly Capability[] | undefined): Role | null {
  const c = caps ?? [];
  if (c.includes('chat')) return 'answerer';
  if (c.includes('vision')) return 'vision';
  if (c.includes('tts')) return 'tts';
  if (c.includes('stt_words')) return 'align';
  if (c.includes('stt')) return 'stt';
  return null;
}

export function bindingLabel(b: RoleBinding | null | undefined, s: ProviderSettings): string {
  if (!b) return '';
  const conn = s.connections.find((c) => c.id === b.connection);
  return `${conn?.name ?? b.connection} · ${b.model}${b.voice ? ` · ${b.voice}` : ''}`;
}
