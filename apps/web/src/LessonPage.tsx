import { useEffect, useRef, useState, type FormEvent, type MouseEvent } from 'react';
import type { Lesson, LessonState, LessonStatus, PrepProgress } from '@lt/contracts';
import { FakeClock, Player, boardText, canvasMeasurer, loadBoardFont, type PlayerState, type Position } from '@lt/board-runtime';
import { LessonFailed, STATUS_STEPS, failureText, loadLesson, materialImage } from './lessonSource';
import { SchemeRail, hasScheme } from './lesson/SchemeRail';
import { VetLegend } from './lesson/VetLegend';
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
  /** a voice interrupts the lesson by itself (`?vad=1`) */
  vad: boolean;
  tts: string;
  model: string;
}

declare global {
  interface Window {
    /** test and debugging hook: the page's player, its clock when `?clock=fake`, and the voice bridge */
    __lt?: { player: Player; clock: FakeClock | null; voice: VoiceBridge; ready: boolean };
  }
}

const RESUME_HINT: Record<string, string> = {
  echo: '听到的是讲解的回声，接着讲。',
  empty: '没有听清，接着讲。',
  noise: '没有听到问题，接着讲。',
  'no-question': '没有收到问题，接着讲。',
};

/** who answers changed (FailoverVoice): said in the chat, so a dead service is never silent */
const ROUTE_HINT = {
  unreachable: '连不上讲题服务，先用这节课自带的问答来回答；连上后自动切回。',
  dropped: '和讲题服务的连接断了，先用这节课自带的问答来回答；连上后自动切回。',
  restored: '已经重新连上讲题服务。',
} as const;

// the faint dot after a caption whose sentence is open (Utt.vet): the text keeps its ellipsis, the dot stays visible
const CAPTION_FLEX = { display: 'flex', alignItems: 'center' } as const;
const CAPTION_TEXT = { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const;
const OPEN_DOT = { flex: 'none', width: 7, height: 7, marginLeft: 7, borderRadius: '50%', background: '#c4c9d3' } as const;

const fmtTime = (ms: number): string => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

const toPlayback = (p: Position): PlaybackPos => ({
  stanza: p.stanza,
  utt: p.utt,
  ms: Math.round(p.ms),
  state: p.state === 'playing' || p.state === 'answering' ? p.state : 'paused',
});

function statusLabel(state: PlayerState, phase: VoicePhase): string {
  if (phase === 'listening') return '在听…';
  if (phase === 'deciding') return '想一想…';
  return { idle: '准备中', playing: '讲解中', paused: '已暂停', answering: '回答中', ended: '讲完了' }[state];
}

// ---- prep progress (v0.4 finer status; v0.5 adds the scheme and vet steps and the general-tier sentence) ----

const STEP_TEXT: Record<PrepProgress['step'], string> = {
  vision: '读题图',
  fig: '建立图形',
  scheme: '写课纲',
  script: '写讲稿',
  repair: '修改讲稿',
  compile: '检查讲稿',
  vet: '核验',
  tts: '配音',
  align: '字幕对时',
};

/** Said while a general-tier lesson is prepared (docs/V05-ARCH.md §8). */
export const GENERAL_TIER_TEXT = '这道题不在模板里，用通用讲法：能核验的步骤会标 ✓，其余标『未核验』';

interface PrepInfo {
  progress: PrepProgress | null;
  model: string | null;
  tier: LessonState['tier'];
  /** every step seen so far, in order (a quick prep step may show for a moment only) */
  seen: PrepProgress['step'][];
}

/** The lesson's SSE stream (`/api/lessons/{id}/events`, one LessonState per change) while it prepares. */
function usePrep(id: string, active: boolean): PrepInfo {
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

function prepLine(p: PrepProgress | null, model: string | null): string {
  const parts: string[] = [];
  if (p) {
    const n = p.max_attempts ?? 1;
    parts.push(`${STEP_TEXT[p.step] ?? '备课'}${n > 1 ? `（第 ${p.attempt ?? 1}/${n} 次）` : ''}`);
    if (p.detail) parts.push(p.detail);
  }
  if (model && model !== 'replay') parts.push(`模型：${model}`);
  return parts.join(' · ');
}

function PrepLine({ info }: { info: PrepInfo }) {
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

/**
 * Lesson warnings said in the chat. Codes from the prep pipeline become a sentence: `fig_fallback`
 * (the template figure failed its repair rounds, so the lesson moved to the general tier), with the
 * reason category when one follows (`fig_fallback:<category>`); `vet_cut` (a step that failed vetting
 * was cut). Other warnings are already Chinese and are said as they are.
 */
export function warningText(w: string): string {
  const m = /^(fig_fallback|vet_cut)(?:\s*[:：]\s*(\S.*))?$/.exec(w.trim());
  if (!m) return w;
  if (m[1] === 'vet_cut') return '有一步没能核对清楚，后面的计算先不讲。';
  const why = m[2] ? (FALLBACK_WHY[m[2]] ?? '') : '';
  return `图形模板没能讲好这道题${why ? `（${why}）` : ''}，这节课改用通用讲法：能核验的步骤标 ✓，其余标「未核验」。`;
}

const FALLBACK_WHY: Record<string, string> = {
  fig_failed: '模板图修改几轮仍没有通过检查',
  unsupported: '模板表达不了这道题',
};

export function LessonPage({ id }: { id: string }) {
  const boardRef = useRef<HTMLDivElement>(null);
  const matRef = useRef<HTMLDivElement>(null);
  const saidRef = useRef<HTMLSpanElement>(null);
  const restRef = useRef<HTMLSpanElement>(null);
  const fillRef = useRef<HTMLDivElement>(null);
  const timeRef = useRef<HTMLSpanElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const navRef = useRef<HTMLElement>(null);
  const playerRef = useRef<Player | null>(null);
  const voiceRef = useRef<VoiceBridge | null>(null);

  const [load, setLoad] = useState<Load>({ phase: 'loading' });
  const [lesson, setLesson] = useState<Lesson | null>(null);
  const [state, setState] = useState<PlayerState>('idle');
  const [stanza, setStanza] = useState<string | null>(null);
  /** the main-track stanza last played: the scheme rail keeps it while an answer plays */
  const [railStanza, setRailStanza] = useState<string | null>(null);
  /** the sentence being spoken has `Utt.vet = open` (general tier): a faint dot after the caption */
  const [capOpen, setCapOpen] = useState(false);
  const [phase, setPhase] = useState<VoicePhase>('off');
  const [session, setSession] = useState<Session | null>(null);
  const [heard, setHeard] = useState('');
  /** paused for a question, but speech recognition has given up: ask for typing */
  const [typeIt, setTypeIt] = useState(false);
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
        // sentences whose numbers or claims could not all be vetted (Utt.vet, general tier); live answers are added as they come
        const openUtts = new Set<string>();
        cleanup.push(
          player.on('state', (s) => {
            setState(s);
            voiceRef.current?.setPosition(toPlayback(player.position()));
          }),
          player.on('utt', (p) => {
            setStanza(p.stanza);
            if (p.stanza) setRailStanza(p.stanza);
            setCapOpen(!!p.utt && openUtts.has(p.utt));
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

        for (const u of [...src.lesson.stanzas, ...src.lesson.qas].flatMap((x) => x.utts)) if (u.vet === 'open') openUtts.add(u.id);
        await player.load(src.lesson, src.baseUrl, { materialUrl: src.materialUrl });
        if (dead) return;
        setLesson(src.lesson);
        setPage(player.pageSize);
        const pos = player.position();
        if (pos.stanza) setRailStanza(pos.stanza);
        setCapOpen(!!pos.utt && openUtts.has(pos.utt));
        src.lesson.warnings.forEach((w) => say('sys', warningText(w)));

        // ---- voice: the page only maps bridge events onto the player ----
        // A hosted lesson asks the session service and falls back to the lesson's own branches
        // while that cannot be reached (FailoverVoice); fixtures only have the branches.
        let spoken = false;
        let vadOn = false;
        const onVoice = (e: VoiceEvent): void => {
          switch (e.type) {
            case 'phase':
              setPhase(e.phase);
              if (e.phase !== 'listening') setTypeIt(false);
              // paused for a question with nothing to listen with: type it. (Only then: after a chip
              // or a typed question the focus stays off the input, so the space bar still interrupts.)
              else if (!spoken) inputRef.current?.focus();
              if (e.phase !== 'listening' && e.phase !== 'dipped') setHeard('');
              break;
            case 'ready': {
              const kind = e.session === 'local' ? 'local' : 'session';
              if (kind === 'local') spoken = vadOn = false;
              setSession({ kind, spoken, vad: vadOn, tts: e.tts, model: e.model });
              voiceRef.current?.setPosition(toPlayback(player.position()));
              break;
            }
            case 'caps': // the microphone settles after `ready`; it may also be lost later
              spoken = e.asr;
              vadOn = e.vad;
              setSession((s) => (s?.kind === 'session' ? { ...s, spoken, vad: vadOn } : s));
              break;
            case 'route':
              say('sys', ROUTE_HINT[e.reason]);
              break;
            case 'error':
              if (e.code !== 'mic_unavailable' && e.code !== 'vad_unavailable') say('sys', e.message);
              break;
            case 'dip':
              player.setVolume(e.volume);
              break;
            case 'pause':
              player.pause();
              break;
            case 'listen':
              setTypeIt(true);
              inputRef.current?.focus();
              break;
            case 'drop':
              player.dropPending();
              break;
            case 'resume':
              player.setVolume(1);
              // after the last sentence there is nothing to go on with (play() would start over)
              if (player.state !== 'ended') player.play();
              if (e.reason && RESUME_HINT[e.reason]) say('sys', RESUME_HINT[e.reason]!);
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
              if (e.utt.vet === 'open') openUtts.add(e.utt.id);
              say('tutor', e.utt.say);
              player.appendUtt(e.utt);
              break;
            case 'turn.end':
              player.endAnswer(e.resume);
              break;
          }
        };
        const makeLocal = (): VoiceBridge => new LocalVoice(() => player.lesson);
        let voice: VoiceBridge;
        if ((params.get('voice') ?? (src.hosted ? 'session' : 'local')) === 'session') {
          const { FailoverVoice, VoiceClient } = await import('./voice');
          // `vad=1`: a voice interrupts by itself. Opt-in until echo cancellation has been measured
          // on loudspeakers (docs/AEC-RESULT.md); the button, the space bar and typing always work.
          voice = new FailoverVoice(new VoiceClient({ mic: params.get('mic') !== '0', vad: params.get('vad') === '1' }), makeLocal);
        } else voice = makeLocal();
        if (dead) return;
        voiceRef.current = voice;
        const off = voice.on(onVoice);
        cleanup.push(() => {
          off();
          voice.stop();
        });
        window.__lt = { player, clock, voice, ready: false };
        // not awaited: the socket and the microphone prompt take their time, and the lesson is usable
        // meanwhile (a question asked before the bridge is up is kept and asked then)
        void voice.start(src.lesson.id).catch((err) => console.warn('[voice] start failed', err));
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

  // on a narrow window the stanza buttons scroll sideways: keep the current one in view
  useEffect(() => {
    const nav = navRef.current;
    const on = nav?.querySelector<HTMLElement>('.stanza.on');
    if (!nav || !on) return;
    const [left, right] = [on.offsetLeft - nav.offsetLeft, on.offsetLeft - nav.offsetLeft + on.offsetWidth];
    if (left < nav.scrollLeft) nav.scrollLeft = Math.max(0, left - 8);
    else if (right > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = right - nav.clientWidth + 8;
  }, [stanza, lesson]);

  const ready = load.phase === 'ready';
  const listening = phase === 'listening';
  const playing = state === 'playing' || state === 'answering';
  const track = playerRef.current?.track;

  const togglePlay = (): void => {
    if (listening) voiceRef.current?.resume();
    else playerRef.current?.toggle();
  };
  const ask = (text: string): void => {
    const voice = voiceRef.current;
    if (!text.trim() || !voice) return;
    // the bridge is not up yet (first moments after loading): it keeps the question and asks it then
    if (voice.phase === 'off') setLog((l) => [...l.slice(-40), { who: 'sys', text: '正在连接，连上后马上回答这个问题。' }]);
    voice.ask(text);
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
  // v0.4: finer prep status (repair rounds, the model writing the script) from the lesson's SSE stream
  const prep = usePrep(id, load.phase === 'preparing');
  // a failure the model settings can fix gets a link to /settings
  const toSettings = load.phase === 'failed' && load.reason.startsWith('model_');
  // v0.5: model-written lessons carry a scheme (aim, briefs); replayed hand-written ones do not
  const withRail = hasScheme(lesson);

  return (
    // a clicked button must not keep the focus, or the next space bar would press it again instead of interrupting
    <div className="app" data-state={state} data-phase={phase} onClick={(e) => (e.target as HTMLElement).closest('button')?.blur()}>
      <header className="top">
        <a className="brand" href="/">
          讲题导师
        </a>
        <h1 className="title">{lesson?.title ?? (load.phase === 'failed' ? '' : '正在准备…')}</h1>
        <nav className="stanzas" ref={navRef}>
          {lesson?.stanzas.map((b, i) => (
            <button key={b.id} className={b.id === stanza ? 'stanza on' : 'stanza'} onClick={() => playerRef.current?.seekStanza(b.id)} title="跳到这一段">
              <span className="n">{i + 1}</span>
              {b.title}
            </button>
          ))}
        </nav>
        {lesson && <VetLegend lesson={lesson} />}
        <span className={`pill ${listening ? 'listening' : state}`} data-testid="status">
          {statusLabel(state, phase)}
        </span>
      </header>

      <main className="stage">
        <section className="left">
          {lesson && withRail && <SchemeRail lesson={lesson} current={railStanza} ended={state === 'ended'} onJump={(b) => playerRef.current?.seekStanza(b)} />}
          <div className="card material-card" style={{ display: (ready && !page) || load.phase === 'failed' ? 'none' : undefined }}>
            {/* with the scheme rail above it the problem gets less height, so the chat keeps its room */}
            <div className="material" ref={matRef} style={{ aspectRatio: page ? `${page.w} / ${page.h}` : '16 / 9', maxHeight: withRail ? '27vh' : undefined }} />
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
              {listening && (
                <p className="msg me heard" data-testid="heard">
                  {heard || (typeIt ? '没有听到声音。请输入问题，或者按空格接着讲。' : session?.spoken ? '在听，请说…' : '请输入你的问题…')}
                </p>
              )}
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
              {load.phase === 'preparing' && <PrepLine info={prep} />}
              {failure && (
                <div className="failure" data-testid="failure">
                  <h2>{failure.title}</h2>
                  <p>{failure.body}</p>
                  {failedMaterial?.url && <img src={failedMaterial.url} alt="上传的题目" />}
                  {failedMaterial && !failedMaterial.url && <pre>{failedMaterial.text}</pre>}
                  <p>
                    {toSettings && (
                      <>
                        <a className="settings-link" href="/settings">
                          {load.reason === 'model_not_configured' ? '去接入大模型' : '检查模型设置'}
                        </a>
                        {' · '}
                      </>
                    )}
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
          <p className={`caption ${state === 'answering' ? 'answer' : ''}`} data-testid="caption" style={capOpen ? CAPTION_FLEX : undefined}>
            <span style={capOpen ? CAPTION_TEXT : undefined}>
              <span className="said" ref={saidRef} />
              <span className="rest" ref={restRef} />
            </span>
            {capOpen && <span style={OPEN_DOT} data-testid="caption-open" role="img" aria-label="这句里有未核验的内容" title="这句里有没能自动核对的内容，请自己检查" />}
          </p>
          <div className="bar" onClick={onSeek} role="slider" aria-label="进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={0} tabIndex={-1}>
            <div className="fill" ref={fillRef} />
            {track?.entries.filter((e, i) => i > 0 && e.stanza !== track.entries[i - 1]!.stanza).map((e) => <i key={e.utt.id} style={{ left: `${(e.start / track.dur) * 100}%` }} />)}
          </div>
        </div>
        <span className="time" ref={timeRef}>
          0:00 / 0:00
        </span>
        <button className={`interrupt ${listening ? 'on' : ''}`} onClick={() => voiceRef.current?.interrupt()} disabled={!ready || phase === 'off'} data-testid="interrupt">
          {listening ? '继续讲' : '打断提问'}
          <kbd>空格</kbd>
        </button>
        {session?.vad && (
          <span style={{ flex: 'none', color: 'var(--muted)', fontSize: 12 }} data-testid="vad-hint" title="外放时讲解声可能被当成你在说话而打断讲解。戴耳机最稳；去掉地址里的 vad=1 就只用按钮和空格打断。">
            语音打断已开，建议戴耳机
          </span>
        )}
        <span className="session" title={session ? `配音 ${session.tts} · 模型 ${session.model}` : ''}>
          {session ? (session.kind === 'local' ? '本地问答' : session.spoken ? '语音问答' : '文字问答') : ''}
        </span>
      </footer>
    </div>
  );
}
