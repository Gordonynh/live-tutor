// The session socket's connection state as a pure function (docs/V05-ARCH.md §9.3 WP7-D; GLOSSARY
// §5 "连接状态": `linkStep(state, event)`). VoiceClient feeds it the socket's events and carries out
// the actions; nothing here touches a socket or a timer.
//
//   idle ─start─► dialing ─open─► greeted ─ready─► ready
//                   ▲  │fail/close     │close        │close
//                   │  ▼               ▼             ▼
//                   └─due── waiting ◄──────────────────     (any) ─stop─► stopped
//
// Retry delays follow `RETRY_MS`: the first retry is immediate, then 2 s, 3 s, 5 s, and 5 s for every
// retry after that (no deadline: the page keeps trying while it is open, and FailoverVoice answers from
// the lesson's own branches meanwhile). The count goes back to 0 only on `ready`, not on `open`: a
// server that accepts the socket and drops it at once would otherwise be dialled in a tight loop.

/** Wait before retry n (0-based); the last value holds for every later retry. */
export const RETRY_MS: readonly number[] = [0, 2000, 3000, 5000];

export function retryDelay(attempt: number): number {
  return RETRY_MS[Math.min(Math.max(0, attempt), RETRY_MS.length - 1)]!;
}

export type LinkPhase = 'idle' | 'dialing' | 'greeted' | 'ready' | 'waiting' | 'stopped';

export interface LinkState {
  phase: LinkPhase;
  /** retries since the last `ready` */
  attempt: number;
}

export const LINK_INITIAL: LinkState = { phase: 'idle', attempt: 0 };

export type LinkEvent =
  /** start() of the client */
  | { type: 'start' }
  /** the socket opened (greet goes out) */
  | { type: 'open' }
  /** `ready` arrived */
  | { type: 'ready' }
  /** the socket closed, or could not even be created */
  | { type: 'close' }
  /** the retry timer fired */
  | { type: 'due' }
  /** stop() of the client */
  | { type: 'stop' };

export type LinkAction =
  /** open a new socket */
  | { do: 'dial' }
  /** send greet on the open socket */
  | { do: 'greet' }
  /** start the retry timer */
  | { do: 'wait'; ms: number }
  /** cancel the retry timer (if any) and close the socket (if any) */
  | { do: 'hangup' };

/** Is the session usable for questions and audio right now? */
export function linkUp(s: LinkState): boolean {
  return s.phase === 'ready';
}

export function linkStep(s: LinkState, e: LinkEvent): { link: LinkState; actions: LinkAction[] } {
  const same = { link: s, actions: [] as LinkAction[] };
  if (e.type === 'stop') return s.phase === 'stopped' ? same : { link: { phase: 'stopped', attempt: 0 }, actions: [{ do: 'hangup' }] };
  switch (s.phase) {
    case 'idle':
    case 'stopped':
      return e.type === 'start' ? { link: { phase: 'dialing', attempt: 0 }, actions: [{ do: 'dial' }] } : same;
    case 'dialing':
      if (e.type === 'open') return { link: { ...s, phase: 'greeted' }, actions: [{ do: 'greet' }] };
      if (e.type === 'close') return retry(s);
      return same;
    case 'greeted':
      if (e.type === 'ready') return { link: { phase: 'ready', attempt: 0 }, actions: [] };
      if (e.type === 'close') return retry(s);
      return same;
    case 'ready':
      if (e.type === 'close') return retry(s);
      return same;
    case 'waiting':
      if (e.type === 'due') return { link: { ...s, phase: 'dialing' }, actions: [{ do: 'dial' }] };
      return same;
  }
}

function retry(s: LinkState): { link: LinkState; actions: LinkAction[] } {
  return { link: { phase: 'waiting', attempt: s.attempt + 1 }, actions: [{ do: 'wait', ms: retryDelay(s.attempt) }] };
}
