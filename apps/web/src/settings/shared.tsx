// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/components/settings/RegistryControls.tsx (DeepTutor 1.6.15): the probe result line
// (status class and role on one <p>). Changed: our own texts, trial results, capability tags.
// Small pieces shared by the settings panels: the result line of a test call, capability tags.
import type { Capability, CapEvidence, DetectResult, TrialResult } from '@lt/contracts';
import { CAP_TEXT, EVIDENCE_TEXT, errorText } from './text';

export function TrialLine({ result }: { result: TrialResult | null | undefined }) {
  if (!result) return null;
  if (result.ok)
    return (
      <p className="st-result ok" role="status">
        通过{result.latency_ms != null && ` · ${result.latency_ms} 毫秒`}
        {result.sample && ` · 「${result.sample}」`}
      </p>
    );
  return (
    <p className="st-result bad" role="alert">
      没通过：{result.message || errorText(result.code)}
      {result.http_status != null && ` · HTTP ${result.http_status}`}
    </p>
  );
}

export function detectText(r: DetectResult): string {
  if (r.status === 'ok') {
    const n = r.models?.length ?? 0;
    if (r.warning === 'empty' || n === 0) return '连通了，但没有列出任何模型。可以在下面手动添加模型。';
    return `连通了，找到 ${n} 个模型${r.warning === 'partial_models' ? '（列表没有取全，缺的可以手动添加）' : ''}。`;
  }
  return r.message || errorText(r.status);
}

export function DetectLine({ result }: { result: DetectResult | null | undefined }) {
  if (!result) return null;
  return (
    <p className={`st-result ${result.status === 'ok' ? 'ok' : 'bad'}`} role={result.status === 'ok' ? 'status' : 'alert'}>
      {detectText(result)}
      {result.http_status != null && result.status !== 'ok' && ` · HTTP ${result.http_status}`}
    </p>
  );
}

export function CapTags({ caps, evidence }: { caps: readonly Capability[] | undefined; evidence?: CapEvidence }) {
  const list = caps ?? [];
  if (!list.length) return <span className="st-muted">未知</span>;
  return (
    <span className="st-tags" title={evidence ? EVIDENCE_TEXT[evidence] : undefined}>
      {list.map((c) => (
        <span key={c} className={`st-tag cap-${c}${evidence === 'name' ? ' guessed' : ''}`}>
          {CAP_TEXT[c]}
        </span>
      ))}
    </span>
  );
}
