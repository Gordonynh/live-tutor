// The library's one event stream (`GET /api/library/events`, docs/V09-ARCH.md §9.2): named SSE events `import`
// (ImportProgress), `paper` (PaperChanged), `question` (QuestionState) and, from v0.9b, `queue` (QueueState). The page opens one stream while the library
// view is shown; a single lesson's prep steps still come from `/api/lessons/{id}/events` (the lesson card).
//
// EventSource reconnects by itself after a dropped connection; a stream the server refuses (no library API: 404) ends
// in CLOSED and is reported as not live, so the views fall back to polling.
import { useEffect, useRef, useState } from 'react';
import type { ImportProgress, PaperChanged, QuestionState, QueueState } from '@lt/contracts';

export const EVENTS_URL = '/api/library/events';

export interface LibraryHandlers {
  onImport?: (p: ImportProgress) => void;
  onPaper?: (p: PaperChanged) => void;
  onQuestion?: (q: QuestionState) => void;
  /** v0.9b: the prep queue changed (at most once a second) */
  onQueue?: (q: QueueState) => void;
}

/** Opens the stream; `onLive(true)` once it is open, `onLive(false)` while it is down. Returns the close function. */
export function subscribeLibrary(handlers: LibraryHandlers, onLive: (live: boolean) => void = () => {}): () => void {
  if (typeof EventSource === 'undefined') {
    onLive(false);
    return () => {};
  }
  const es = new EventSource(EVENTS_URL);
  const on = <T>(name: string, fn: ((v: T) => void) | undefined): void => {
    es.addEventListener(name, (e) => {
      if (!fn) return;
      try {
        fn(JSON.parse((e as MessageEvent<string>).data) as T);
      } catch {
        /* not the documented shape */
      }
    });
  };
  on<ImportProgress>('import', handlers.onImport);
  on<PaperChanged>('paper', handlers.onPaper);
  on<QuestionState>('question', handlers.onQuestion);
  on<QueueState>('queue', handlers.onQueue);
  es.onopen = () => onLive(true);
  es.onerror = () => onLive(false);
  return () => es.close();
}

/** The stream for a component: the latest handlers are called (no reconnect when they change). Returns whether it is live. */
export function useLibraryEvents(handlers: LibraryHandlers, enabled = true): boolean {
  const ref = useRef(handlers);
  ref.current = handlers;
  const [live, setLive] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    const close = subscribeLibrary(
      {
        onImport: (p) => ref.current.onImport?.(p),
        onPaper: (p) => ref.current.onPaper?.(p),
        onQuestion: (q) => ref.current.onQuestion?.(q),
        onQueue: (q) => ref.current.onQueue?.(q),
      },
      setLive,
    );
    return () => {
      close();
      setLive(false);
    };
  }, [enabled]);
  return live;
}
