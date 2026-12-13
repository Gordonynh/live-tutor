// Finer prep status on the lesson page (v0.4, contracts PrepProgress, docs/V04-ARCH.md §4.3): which
// step, which repair round, the first compiler message, and which model writes the script. Read from
// the lesson's SSE stream (`/api/lessons/{id}/events`, one LessonState per change) while it prepares.
import { useEffect, useState } from 'react';
import type { LessonState, PrepProgress } from '@lt/contracts';

export interface PrepInfo {
  progress: PrepProgress | null;
  model: string | null;
}

export function usePrepProgress(id: string, active: boolean): PrepInfo {
  const [info, setInfo] = useState<PrepInfo>({ progress: null, model: null });
  useEffect(() => {
    if (!active || id.startsWith('golden-') || typeof EventSource === 'undefined') return;
    const es = new EventSource(`/api/lessons/${encodeURIComponent(id)}/events`);
    es.onmessage = (e: MessageEvent<string>) => {
      try {
        const s = JSON.parse(e.data) as LessonState;
        setInfo({ progress: s.progress ?? null, model: s.model ?? null });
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

const STEP_TEXT: Record<PrepProgress['step'], string> = {
  vision: '读题图',
  analyze: '审题',
  fig: '建立图形',
  scheme: '写课纲',
  script: '写讲稿',
  repair: '修改讲稿',
  compile: '检查讲稿',
  tts: '配音',
  align: '字幕对时',
  vet: '核验',
};

export function prepText(p: PrepProgress | null, model: string | null): string {
  const parts: string[] = [];
  if (p) {
    const n = p.max_attempts ?? 1;
    parts.push(`${STEP_TEXT[p.step]}${n > 1 ? `（第 ${p.attempt ?? 1}/${n} 次）` : ''}`);
    if (p.detail) parts.push(p.detail);
  }
  if (model && model !== 'replay') parts.push(`模型：${model}`);
  return parts.join(' · ');
}

export function PrepProgressLine({ info }: { info: PrepInfo }) {
  const text = prepText(info.progress, info.model);
  if (!text) return null;
  return (
    <p className="prep-progress" data-testid="prep-progress">
      {text}
    </p>
  );
}
