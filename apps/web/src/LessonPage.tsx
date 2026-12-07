import { useEffect, useRef, useState, type FormEvent, type MouseEvent } from 'react';
import type { Lesson, LessonStatus } from '@lt/contracts';
import { FakeClock, Player, boardText, canvasMeasurer, loadBoardFont, type PlayerState, type Position } from '@lt/board-runtime';
import { LessonFailed, STATUS_STEPS, failureText, loadLesson, materialImage } from './lessonSource';
import { LocalVoice } from './localVoice';
import type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from './voiceBridge';

type Load =
  | { phase: 'loading' }
  | { phase: 'preparing'; status: LessonStatus }
  | { phase: 'failed'; reason: string; message: string }
  | { phase: 'ready' };

interface Msg {
  who: 'me' | 'tutor' | 'sys';
  text: string;
}

interface Session {
  kind: 'local' | 'session';
  /** the microphone and speech recognition are available, so questions can be spoken */
  spoken: boolean;
  tts: string;
  model: string;
}

declare global {
  interface Window {
    /** test and debugging hook: the page's player, its clock when `?clock=fake`, and the voice bridge */
    __lt?: { player: Player; clock: FakeClock | null; voice: VoiceBridge; ready: boolean };
  }
}

const RESUME_NOTE: Record<string, string> = {
  echo: '听到的是讲解的回声，接着讲。',
  empty: '没有听清，接着讲。',
  noise: '没有听到问题，接着讲。',
};

const fmtTime = (ms: number): string => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

const toPlayback = (p: Position): PlaybackPos => ({
  beat: p.beat,
  utt: p.utt,
  ms: Math.round(p.ms),
  state: p.state === 'playing' || p.state === 'answering' ? p.state : 'paused',
});

function statusLabel(state: PlayerState, phase: VoicePhase): string {
  if (phase === 'listening') return '在听…';
  if (phase === 'deciding') return '想一想…';
  return { idle: '准备中', playing: '讲解中', paused: '已暂停', answering: '回答中', ended: '讲完了' }[state];
}

export function LessonPage({ id }: { id: string }) {
  const boardRef = useRef<HTMLDivElement>(null);
  const matRef = useRef<HTMLDivElement>(null);
  const saidRef = useRef<HTMLSpanElement>(null);
  const restRef = useRef<HTMLSpanElement>(null);
  const fillRef = useRef<HTMLDivElement>(null);
  const timeRef = useRef<HTMLSpanElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const playerRef = useRef<Player | null>(null);
  const voiceRef = useRef<VoiceBridge | null>(null);

  const [load, setLoad] = useState<Load>({ phase: 'loading' });
  const [lesson, setLesson] = useState<Lesson | null>(null);
  const [state, setState] = useState<PlayerState>('idle');
  const [beat, setBeat] = useState<string | null>(null);
  const [phase, setPhase] = useState<VoicePhase>('off');
  const [session, setSession] = useState<Session | null>(null);
  const [heard, setHeard] = useState('');
  const [log, setLog] = useState<Msg[]>([]);
  const [draft, setDraft] = useState('');
  const [page, setPage] = useState<{ w: number; h: number } | null>(null);
  const [failedMaterial, setFailedMaterial] = useState<{ url: string; text: string } | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    let dead = false;
    const cleanup: (() => void)[] = [];
    const say = (who: Msg['who'], text: string): void => setLog((l) => [...l.slice(-40), { who, text }]);

    void (async () => {
      try {
        const src = await loadLesson(id, (status) => !dead && setLoad({ phase: 'preparing', status }), () => !dead);
        await loadBoardFont(boardText(src.lesson));
        if (dead) return;

        const clock = params.get('clock') === 'fake' ? new FakeClock() : null;
        const player = new Player({ board: boardRef.current!, material: matRef.current!, clock: clock ?? undefined, measurer: canvasMeasurer() });
        playerRef.current = player;
        cleanup.push(() => player.destroy());

        let lastChars = -1;
        let lastUtt: string | null = null;
        cleanup.push(
          player.on('state', (s) => {
            setState(s);
            voiceRef.current?.setPosition(toPlayback(player.position()));
          }),
          player.on('utt', (p) => {
            setBeat(p.beat);
            voiceRef.current?.setPosition(toPlayback(p));
          }),
          player.on('frame', (p) => {
            // per-frame updates go straight to the DOM; React only hears about state changes
            if (p.chars !== lastChars || p.utt !== lastUtt) {
              [lastChars, lastUtt] = [p.chars, p.utt];
              if (saidRef.current) saidRef.current.textContent = p.say.slice(0, p.chars);
              if (restRef.current) restRef.current.textContent = p.say.slice(p.chars);
            }
            if (fillRef.current) fillRef.current.style.width = `${p.duration ? (p.time / p.duration) * 100 : 0}%`;
            if (timeRef.current) timeRef.current.textContent = `${fmtTime(p.time)} / ${fmtTime(p.duration)}`;
          }),
        );
        const tick = setInterval(() => voiceRef.current?.setPosition(toPlayback(player.position())), 1000);
        cleanup.push(() => clearInterval(tick));

        await player.load(src.lesson, src.baseUrl, { materialUrl: src.materialUrl });
        if (dead) return;
        setLesson(src.lesson);
        setPage(player.pageSize);
        src.lesson.warnings.forEach((w) => say('sys', w));

        // ---- voice: the page only maps bridge events onto the player ----
        let kind: Session['kind'] = (params.get('voice') ?? (src.hosted ? 'session' : 'local')) === 'session' ? 'session' : 'local';
        let ready = false;
        let spoken = false;
        let detach = (): void => {};
        const attach = async (): Promise<void> => {
          let voice: VoiceBridge;
          if (kind === 'session') {
            const { VoiceClient } = await import('./voice');
            voice = new VoiceClient({ mic: params.get('mic') !== '0' });
          } else voice = new LocalVoice(() => player.lesson);
          if (dead) return;
          voiceRef.current = voice;
          if (window.__lt) window.__lt.voice = voice;
          const off = voice.on(onVoice);
          detach = () => {
            off();
            voice.stop();
          };
          // not awaited: a session waits for the microphone prompt, and the lesson is usable meanwhile
          void voice.start(src.lesson.id).catch((err) => console.warn('[voice] start failed', err));
        };
        const onVoice = (e: VoiceEvent): void => {
          switch (e.type) {
            case 'phase':
              setPhase(e.phase);
              if (e.phase !== 'listening' && e.phase !== 'ducked') setHeard('');
              break;
            case 'ready':
              ready = true;
              spoken = (voiceRef.current as { caps?: { asr?: string } } | null)?.caps?.asr === 'speech';
              setSession({ kind, spoken, tts: e.tts, model: e.model });
              voiceRef.current?.setPosition(toPlayback(player.position()));
              break;
            case 'closed':
              if (ready || kind === 'local') break;
              // the session socket never came up: answer from the lesson's own branches instead
              detach();
              kind = 'local';
              void attach();
              break;
            case 'error':
              if (e.code !== 'mic_unavailable' && e.code !== 'vad_unavailable') say('sys', e.message);
              break;
            case 'duck':
              player.setVolume(e.volume);
              break;
            case 'pause':
              player.pause();
              if (e.by === 'button' && !spoken) inputRef.current?.focus(); // nothing to listen with: type the question
              break;
            case 'drop':
              player.dropPending();
              break;
            case 'resume':
              player.setVolume(1);
              player.play();
              if (e.reason && RESUME_NOTE[e.reason]) say('sys', RESUME_NOTE[e.reason]!);
              break;
            case 'caption':
              setHeard(e.text);
              break;
            case 'commit':
              say('me', e.text);
              player.setVolume(1);
              player.beginAnswer({ filler: true });
              break;
            case 'live':
              say('tutor', e.utt.say);
              player.appendUtt(e.utt);
              break;
            case 'turn.end':
              player.endAnswer(e.resume);
              break;
          }
        };
        cleanup.push(() => detach());
        window.__lt = { player, clock, voice: null as unknown as VoiceBridge, ready: false };
        await attach();
        if (dead) return;
        setLoad({ phase: 'ready' });
        window.__lt.ready = true;
        if (params.get('autoplay') === '1') player.play();
      } catch (e) {
        if (dead) return;
        const failure = e instanceof LessonFailed ? e : new LessonFailed('load_error', String(e));
        if (failure.reason === 'cancelled') return;
        console.warn('[lesson] failed to load', failure.reason, failure.message);
        setLoad({ phase: 'failed', reason: failure.reason, message: failure.message });
        const mid = params.get('material');
        if (mid) void materialImage(mid).then((m) => !dead && setFailedMaterial(m));
      }
    })();

    return () => {
      dead = true;
      cleanup.forEach((fn) => fn());
      playerRef.current = null;
      voiceRef.current = null;
      delete window.__lt;
    };
  }, [id]);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
  }, [log]);

  const ready = load.phase === 'ready';
  const listening = phase === 'listening';
  const playing = state === 'playing' || state === 'answering';
  const track = playerRef.current?.track;

  const togglePlay = (): void => {
    if (listening) voiceRef.current?.resume();
    else playerRef.current?.toggle();
  };
  const ask = (text: string): void => {
    if (!text.trim()) return;
    voiceRef.current?.ask(text);
    setDraft('');
  };
  const onSubmit = (e: FormEvent): void => {
    e.preventDefault();
    ask(draft);
  };
  const onSeek = (e: MouseEvent<HTMLDivElement>): void => {
    const box = e.currentTarget.getBoundingClientRect();
    const player = playerRef.current;
    if (player) player.seek(((e.clientX - box.left) / box.width) * player.duration);
  };
  const suggestions = (lesson?.qas ?? []).filter((q) => !q.id.startsWith('_') && q.triggers[0]).slice(0, 3);
  const failure = load.phase === 'failed' ? failureText(load.reason, load.message) : null;

  return (
    // a clicked button must not keep the focus, or the next space bar would press it again instead of interrupting
    <div className="app" data-state={state} data-phase={phase} onClick={(e) => (e.target as HTMLElement).closest('button')?.blur()}>
      <header className="top">
        <a className="brand" href="/">
          讲题导师
        </a>
        <h1 className="title">{lesson?.title ?? (load.phase === 'failed' ? '' : '正在准备…')}</h1>
        <nav className="beats">
          {lesson?.beats.map((b, i) => (
            <button key={b.id} className={b.id === beat ? 'beat on' : 'beat'} onClick={() => playerRef.current?.seekBeat(b.id)} title="跳到这一段">
              <span className="n">{i + 1}</span>
              {b.title}
            </button>
          ))}
        </nav>
        <span className={`pill ${listening ? 'listening' : state}`} data-testid="status">
          {statusLabel(state, phase)}
        </span>
      </header>

      <main className="stage">
        <section className="left">
          <div className="card material-card" style={{ display: (ready && !page) || load.phase === 'failed' ? 'none' : undefined }}>
            <div className="material" ref={matRef} style={{ aspectRatio: page ? `${page.w} / ${page.h}` : '16 / 9' }} />
          </div>
          <div className="card chat">
            <div className="log" ref={logRef}>
              {log.length === 0 && (
                <p className="hint">
                  听不懂的地方随时问：按<kbd>空格</kbd>打断，或者直接在下面输入问题。
                </p>
              )}
              {log.map((m, i) => (
                <p key={i} className={`msg ${m.who}`}>
                  {m.text}
                </p>
              ))}
              {listening && <p className="msg me heard">{heard || (session?.spoken ? '在听，请说…' : '请输入你的问题…')}</p>}
            </div>
            {suggestions.length > 0 && (
              <div className="chips">
                {suggestions.map((q) => (
                  <button key={q.id} disabled={!ready} onClick={() => ask(q.triggers[0]!)}>
                    {q.triggers[0]}
                  </button>
                ))}
              </div>
            )}
            <form className="ask" onSubmit={onSubmit}>
              <input ref={inputRef} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="输入问题，回车发送" disabled={!ready} aria-label="提问" />
              <button type="submit" disabled={!ready || !draft.trim()}>
                提问
              </button>
            </form>
          </div>
        </section>

        <section className="card board-card">
          <div className="board" ref={boardRef} data-testid="board" />
          {!ready && (
            <div className="veil">
              {load.phase === 'loading' && <p className="spinner">加载课程…</p>}
              {load.phase === 'preparing' && (
                <ol className="steps">
                  {STATUS_STEPS.map((s, i) => {
                    const cur = STATUS_STEPS.findIndex((x) => x.status === load.status);
                    return (
                      <li key={s.status} className={i < cur ? 'done' : i === cur ? 'on' : ''}>
                        {s.label}
                      </li>
                    );
                  })}
                </ol>
              )}
              {failure && (
                <div className="failure" data-testid="failure">
                  <h2>{failure.title}</h2>
                  <p>{failure.body}</p>
                  {failedMaterial?.url && <img src={failedMaterial.url} alt="上传的题目" />}
                  {failedMaterial && !failedMaterial.url && <pre>{failedMaterial.text}</pre>}
                  <p>
                    <a href="/?lesson=golden-p01">看样例：四棱锥二面角</a> · <a href="/">返回首页</a>
                  </p>
                </div>
              )}
            </div>
          )}
        </section>
      </main>

      <footer className="bottom">
        <button className="play" onClick={togglePlay} disabled={!ready} aria-label={playing ? '暂停' : '播放'} data-testid="play">
          {playing ? (
            <svg viewBox="0 0 24 24" width="22" height="22"><rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" /></svg>
          ) : (
            <svg viewBox="0 0 24 24" width="22" height="22"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z" /></svg>
          )}
        </button>
        <div className="transport">
          <p className={`caption ${state === 'answering' ? 'answer' : ''}`} data-testid="caption">
            <span className="said" ref={saidRef} />
            <span className="rest" ref={restRef} />
          </p>
          <div className="bar" onClick={onSeek} role="slider" aria-label="进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={0} tabIndex={-1}>
            <div className="fill" ref={fillRef} />
            {track?.entries.filter((e, i) => i > 0 && e.beat !== track.entries[i - 1]!.beat).map((e) => <i key={e.utt.id} style={{ left: `${(e.start / track.dur) * 100}%` }} />)}
          </div>
        </div>
        <span className="time" ref={timeRef}>
          0:00 / 0:00
        </span>
        <button className={`interrupt ${listening ? 'on' : ''}`} onClick={() => voiceRef.current?.interrupt()} disabled={!ready} data-testid="interrupt">
          {listening ? '继续讲' : '打断提问'}
          <kbd>空格</kbd>
        </button>
        <span className="session" title={session ? `配音 ${session.tts} · 模型 ${session.model}` : ''}>
          {session ? (session.kind === 'local' ? '本地问答' : session.spoken ? '语音问答' : '文字问答') : ''}
        </span>
      </footer>
    </div>
  );
}
