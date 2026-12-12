// Global setup for Playwright: the e2e specs that need a model bind roles of the running tutor to their own mock
// connections and clear them afterwards. Against the developer's own tutor that would wipe the roles they chose in
// the settings page (it did once: tts / stt reset to nothing). This snapshot takes every role whose source is the
// settings page before the run and puts exactly those back after it; roles that had no settings entry are cleared.
const BASE = (process.env.LT_E2E_BASE_URL ?? 'http://127.0.0.1:5273').replace(/\/$/, '');

type RoleState = { role: string; binding: Record<string, unknown> | null; source: string };

async function roles(): Promise<RoleState[] | null> {
  try {
    const r = await fetch(`${BASE}/api/settings/providers`, { signal: AbortSignal.timeout(5000) });
    if (!r.ok) return null;
    return ((await r.json()) as { roles?: RoleState[] }).roles ?? null;
  } catch {
    return null; // no tutor running: nothing to keep
  }
}

export default async function keepRoles(): Promise<() => Promise<void>> {
  const before = await roles();
  return async () => {
    if (!before) return;
    const kept = new Map(before.filter((r) => r.source === 'settings' && r.binding).map((r) => [r.role, r.binding]));
    const now = (await roles()) ?? [];
    const assign = now
      .filter((r) => r.source === 'settings' || kept.has(r.role))
      .map((r) => ({ role: r.role, binding: kept.get(r.role) ?? null }));
    for (const [role, binding] of kept) if (!assign.some((a) => a.role === role)) assign.push({ role, binding });
    if (!assign.length) return;
    const r = await fetch(`${BASE}/api/settings/roles`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ assign }),
    }).catch(() => null);
    if (!r?.ok) console.warn('[keepRoles] could not restore the role bindings of the settings page');
  };
}
