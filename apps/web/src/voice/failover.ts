// FailoverVoice: one VoiceBridge made of two. Questions go to the session service (`primary`,
// a VoiceClient) while its socket is up, and to the lesson's own answer branches (`local`, a
// LocalVoice) while it is not, so that asking never silently does nothing:
//
//   start ──► primary ready ─────────────► route: session
//     │            │ socket closes                 ▲ primary ready again (it reconnects with
//     │            ▼                               │ backoff by itself)
//     └─ no ready within connectWaitMs ──► route: local
//
// A question asked while neither side is up yet (the first moments after the page loads) is
// kept and asked as soon as one is. A question the primary had not ruled on when its socket
// closed is asked again locally.
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from '../voiceBridge';
import { hasPollVoice, type PollVoice } from './machine';

type ReadyEvent = Extract<VoiceEvent, { type: 'ready' }>;
type CapsEvent = Extract<VoiceEvent, { type: 'caps' }>;

export interface FailoverOptions {
  /** how long the primary may take to become ready before the local side takes over (default 3000) */
  connectWaitMs?: number;
}

/** primary errors that mean it will not become ready on this connection */
const HOPELESS = /^(lesson_not_found|brain_failed)$/;

export class FailoverVoice implements VoiceBridge, PollVoice {
  private readonly listeners = new Set<(e: VoiceEvent) => void>();
  private readonly connectWaitMs: number;
  private started = false;
  private lessonId = '';
  private active: 'primary' | 'local' | null = null;
  private local: VoiceBridge | null = null;
  private offPrimary = (): void => {};
  private offLocal = (): void => {};
  private waitTimer: ReturnType<typeof setTimeout> | null = null;
  /** the primary's last `ready` while its socket is up */
  private primaryReady: ReadyEvent | null = null;
  private primaryCaps: CapsEvent | null = null;
  private pos: PlaybackPos | null = null;
  /** asked while nobody could answer; the latest one wins */
  private queued: string | null = null;
  /** sent to the primary and not ruled on yet */
  private pending: string | null = null;

  constructor(
    private readonly primary: VoiceBridge,
    private readonly makeLocal: () => VoiceBridge,
    opts: FailoverOptions = {},
  ) {
    this.connectWaitMs = opts.connectWaitMs ?? 3000;
  }

  get phase(): VoicePhase {
    return this.current()?.phase ?? 'off';
  }

  /** who answers right now; null until one side is up */
  get route(): 'session' | 'local' | null {
    return this.active === 'primary' ? 'session' : this.active;
  }

  on(listener: (e: VoiceEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  async start(lessonId: string): Promise<void> {
    this.stop();
    this.started = true;
    this.lessonId = lessonId;
    this.offPrimary = this.primary.on((e) => this.onPrimary(e));
    this.waitTimer = setTimeout(() => this.toLocal('unreachable'), this.connectWaitMs);
    await this.primary.start(lessonId);
  }

  stop(): void {
    this.started = false;
    if (this.waitTimer) clearTimeout(this.waitTimer);
    this.waitTimer = null;
    this.offPrimary();
    this.offPrimary = () => {};
    this.primary.stop();
    this.dropLocal();
    this.active = null;
    this.primaryReady = this.primaryCaps = null;
    this.queued = this.pending = null;
  }

  setPosition(pos: PlaybackPos): void {
    this.pos = pos;
    this.primary.setPosition(pos); // it keeps the latest one and reports it when it is (re)connected
    this.local?.setPosition(pos);
  }

  interrupt(): void {
    this.current()?.interrupt();
  }

  resume(): void {
    this.current()?.resume();
  }

  // v0.6 polls: only the session can judge an answer (the page has no expected answers). While the local side
  // answers these do nothing; the page checks `route` and treats the poll as unjudgeable (V05-ARCH §3.4 step 6).

  pollOpen(poll: string): void {
    this.pollTarget()?.pollOpen(poll);
  }

  pollClose(): void {
    this.pollTarget()?.pollClose();
  }

  reply(r: Parameters<PollVoice['reply']>[0]): void {
    this.pollTarget()?.reply(r);
  }

  pollExpired(): void {
    this.pollTarget()?.pollExpired();
  }

  private pollTarget(): PollVoice | null {
    return this.active === 'primary' && hasPollVoice(this.primary) ? this.primary : null;
  }

  ask(text: string): void {
    const question = text.trim();
    if (!question || !this.started) return;
    const to = this.current();
    if (!to || to.phase === 'off') {
      this.queued = question;
      return;
    }
    if (this.active === 'primary') this.pending = question;
    to.ask(question);
  }

  // ------------------------------------------------------------------ the two sides

  private current(): VoiceBridge | null {
    return this.active === 'primary' ? this.primary : this.active === 'local' ? this.local : null;
  }

  private onPrimary(e: VoiceEvent): void {
    if (!this.started) return;
    if (e.type === 'ready') this.primaryReady = e;
    if (e.type === 'caps') this.primaryCaps = e;
    if (e.type === 'closed') this.primaryReady = null;

    if (this.active === 'local') {
      // the local side has the page; the primary is reconnecting in the background
      if (e.type === 'phase' && e.phase !== 'off') this.restore();
      return;
    }
    switch (e.type) {
      case 'ready':
        if (this.waitTimer) clearTimeout(this.waitTimer);
        this.waitTimer = null;
        this.active = 'primary';
        break;
      case 'closed':
        this.emit(e);
        return this.toLocal(this.active === 'primary' ? 'dropped' : 'unreachable');
      case 'error':
        if (this.active === null && HOPELESS.test(e.code)) {
          this.emit(e);
          return this.toLocal('unreachable');
        }
        break;
      case 'caption':
        if (e.final) this.pending = e.text; // a spoken question is on its way to the server
        break;
      case 'commit':
        this.pending = null;
        break;
      case 'resume':
        // the socket closed before the question was ruled on: keep the pause, `closed` follows
        // and the question is asked again locally
        if (e.reason === 'closed' && this.pending) return;
        this.pending = null;
        break;
    }
    this.emit(e);
    this.flush();
  }

  private onLocal(e: VoiceEvent): void {
    if (this.active === 'local') this.emit(e);
  }

  private toLocal(reason: 'unreachable' | 'dropped'): void {
    if (!this.started || this.active === 'local') return;
    if (this.waitTimer) clearTimeout(this.waitTimer);
    this.waitTimer = null;
    this.active = 'local';
    const local = (this.local = this.makeLocal());
    this.offLocal = local.on((e) => this.onLocal(e));
    this.emit({ type: 'route', route: 'local', reason });
    void local.start(this.lessonId).catch((err) => console.warn('[voice] local start failed', err));
    if (this.pos) local.setPosition(this.pos);
    if (this.pending) this.queued = this.pending;
    this.pending = null;
    this.flush();
  }

  /**
   * Back to the primary as soon as it is ready again. The local side answers within one call, so
   * it is never in the middle of an answer here; it can only be paused for a question, and then
   * the primary takes that pause over (both listen for the space bar, so two bridges must never
   * be awake at once).
   */
  private restore(): void {
    if (!this.started || this.active !== 'local' || !this.primaryReady || this.primary.phase === 'off') return;
    const listening = this.local?.phase === 'listening';
    this.dropLocal();
    this.active = 'primary';
    this.emit({ type: 'route', route: 'session', reason: 'restored' });
    this.emit(this.primaryReady);
    if (this.primaryCaps) this.emit(this.primaryCaps);
    this.emit({ type: 'phase', phase: this.primary.phase });
    if (listening) this.primary.interrupt();
    this.flush();
  }

  private dropLocal(): void {
    this.offLocal();
    this.offLocal = () => {};
    this.local?.stop();
    this.local = null;
  }

  private flush(): void {
    const question = this.queued;
    if (!question || this.phase === 'off') return;
    this.queued = null;
    this.ask(question);
  }

  private emit(event: VoiceEvent): void {
    for (const fn of [...this.listeners]) {
      try {
        fn(event);
      } catch (e) {
        console.error('[voice] listener failed', e);
      }
    }
  }
}
