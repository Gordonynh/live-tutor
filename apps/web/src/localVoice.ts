// A VoiceBridge with no server and no microphone: typed questions are answered from the lesson's
// own qa branches (qaMatch.ts). The page uses it for golden fixtures and whenever the session
// socket cannot be reached, so every lesson works standalone.
import type { Lesson } from '@lt/contracts';
import { matchQa, normalizeText } from './qaMatch';
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from './voiceBridge';

type Keys = Pick<EventTarget, 'addEventListener' | 'removeEventListener'>;

function isEditable(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el?.tagName && (/^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(el.tagName) || el.isContentEditable);
}

export class LocalVoice implements VoiceBridge {
  phase: VoicePhase = 'off';
  private readonly listeners = new Set<(e: VoiceEvent) => void>();

  constructor(
    private readonly lesson: () => Lesson | null,
    private readonly keys: Keys | null = typeof window === 'undefined' ? null : window,
  ) {}

  on(listener: (e: VoiceEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  async start(_lessonId: string): Promise<void> {
    this.keys?.addEventListener('keydown', this.onKey);
    this.emit({ type: 'ready', session: 'local', asr: 'none', tts: 'none', model: 'local-qa' });
    this.setPhase('idle');
  }

  stop(): void {
    this.keys?.removeEventListener('keydown', this.onKey);
    this.setPhase('off');
  }

  setPosition(_pos: PlaybackPos): void {}

  interrupt(): void {
    if (this.phase === 'off') return;
    if (this.phase === 'listening') return this.resume();
    this.emit({ type: 'pause', by: 'button' });
    this.emit({ type: 'drop' });
    this.setPhase('listening');
  }

  resume(): void {
    if (this.phase === 'off') return;
    this.setPhase('idle');
    this.emit({ type: 'resume', reason: null });
  }

  ask(text: string): void {
    const question = text.trim();
    if (this.phase === 'off' || !question) return;
    if (this.phase !== 'listening') {
      this.emit({ type: 'pause', by: 'button' });
      this.emit({ type: 'drop' });
    }
    this.emit({ type: 'caption', text: question, final: true });
    const lesson = this.lesson();
    const match = lesson && normalizeText(question).length >= 2 ? matchQa(lesson, question) : null;
    if (!match?.qa) {
      if (match) this.emit({ type: 'error', code: 'no_qa', message: '这节课没备这个问题的回答，接上大模型后老师才能现场答。' });
      this.setPhase('idle');
      this.emit({ type: 'resume', reason: match ? 'no_qa' : 'empty' });
      return;
    }
    this.setPhase('answering');
    this.emit({ type: 'commit', text: question, qa: match.qa.id });
    match.qa.utts.forEach((utt, seq) => this.emit({ type: 'live', seq, utt }));
    this.setPhase('idle');
    this.emit({ type: 'turn.end', resume: null });
  }

  private readonly onKey = (e: Event): void => {
    const k = e as KeyboardEvent;
    if (k.code !== 'Space' || k.repeat || k.metaKey || k.ctrlKey || k.altKey || isEditable(k.target)) return;
    k.preventDefault();
    this.interrupt();
  };

  private setPhase(phase: VoicePhase): void {
    if (phase === this.phase) return;
    this.phase = phase;
    this.emit({ type: 'phase', phase });
  }

  private emit(event: VoiceEvent): void {
    for (const fn of [...this.listeners]) fn(event);
  }
}
