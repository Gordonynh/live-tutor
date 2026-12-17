// Prep progress of a lesson (v0.4 finer status; v0.5 adds the scheme and vet steps and the general-tier sentence), read
// from the lesson's SSE stream. Used by the lesson page's veil and by the chat thread's lesson card.
import { useEffect, useState } from 'react';
import type { LessonState, PrepProgress } from '@lt/contracts';
import { debugOn } from '../debug';

// ---- prep progress (v0.4 finer status; v0.5 adds the scheme and vet steps and the general-tier sentence) ----

export const STEP_TEXT: Record<PrepProgress['step'], string> = {
  vision: '读题',
  analyze: '审题',
  fig: '画图',
  scheme: '排讲解顺序',
  script: '写讲稿',
  repair: '修改讲稿',
  compile: '检查讲稿',
  vet: '核对答案',
  tts: '配音',
  align: '对齐字幕',
};

/** Said while a general-tier lesson is prepared (docs/V05-ARCH.md §8). */
export const GENERAL_TIER_TEXT = '这道题不在模板里，用通用讲法。';
export interface PrepInfo {
  progress: PrepProgress | null;
  model: string | null;
  tier: LessonState['tier'];
  /** every step seen so far, in order (a quick prep step may show for a moment only) */
  seen: PrepProgress['step'][];
}

/** The lesson's SSE stream (`/api/lessons/{id}/events`, one LessonState per change) while it prepares. */
export function usePrep(id: string, active: boolean): PrepInfo {
  const [info, setInfo] = useState<PrepInfo>({ progress: null, model: null, tier: null, seen: [] });
  useEffect(() => {
    if (!active || id.startsWith('golden-') || typeof EventSource === 'undefined') return;
    const es = new EventSource(`/api/lessons/${encodeURIComponent(id)}/events`);
    es.onmessage = (e: MessageEvent<string>) => {
      try {
        const s = JSON.parse(e.data) as LessonState;
        const step = s.progress?.step;
        setInfo((old) => ({
          progress: s.progress ?? null,
          model: s.model ?? null,
          tier: s.tier ?? old.tier,
          seen: step && STEP_TEXT[step] && old.seen[old.seen.length - 1] !== step ? [...old.seen, step] : old.seen,
        }));
        if (s.status === 'ready' || s.status === 'failed') es.close();
      } catch {
        /* not a LessonState */
      }
    };
    // the page's own polling reports failures; the stream is only a nicety
    es.onerror = () => es.close();
    return () => es.close();
  }, [id, active]);
  return info;
}

/**
 * The step on screen: 「写讲稿（第 2 次）」. The compiler's first message (`detail`), the try count out of the maximum
 * and the model id are debug information (docs/COPY-STYLE.md): shown only with the debug switch on.
 */
export function prepLine(p: PrepProgress | null, model: string | null, debug: boolean = debugOn()): string {
  const parts: string[] = [];
  if (p) {
    const n = p.max_attempts ?? 1;
    const at = p.attempt ?? 1;
    const round = n > 1 ? (debug ? `（第 ${at}/${n} 次）` : at > 1 ? `（第 ${at} 次）` : '') : '';
    parts.push(`${STEP_TEXT[p.step] ?? '备课'}${round}`);
    if (debug && p.detail) parts.push(p.detail);
  }
  if (debug && model && model !== 'replay') parts.push(`模型：${model}`);
  return parts.join(' · ');
}

export function PrepLine({ info }: { info: PrepInfo }) {
  const text = prepLine(info.progress, info.model);
  const seen = [...new Set(info.seen.map((s) => STEP_TEXT[s]))].join(' ');
  return (
    <>
      {text && (
        <p className="prep-progress" data-testid="prep-progress" data-seen={seen}>
          {text}
        </p>
      )}
      {info.tier === 'general' && (
        <p className="prep-progress" data-testid="prep-general">
          {GENERAL_TIER_TEXT}
        </p>
      )}
    </>
  );
}

