// /aec-test: does the tutor's own voice, played through the speakers, trigger the interruption?
// Step 1 plays speech for 60 s and counts false triggers; step 2 keeps playing and asks the
// tester to speak 10 times, counting hits. The result is printed as Markdown for docs/AEC-RESULT.md.
//
// Query parameters (all optional): audio=<url> quiet=<seconds> cues=<n> gap=<seconds> vad=rms
import { useEffect, useRef, useState } from 'react';
import { DEFAULTS } from './machine';
import { createVad, type VadHandle } from './vad';

const samples = import.meta.glob<string>('./assets/aec-sample.mp3', { eager: true, query: '?url', import: 'default' });
const query = new URLSearchParams(typeof location === 'undefined' ? '' : location.search);
const num = (key: string, fallback: number) => Number(query.get(key) ?? '') || fallback;
const QUIET_S = num('quiet', 60);
const CUES = num('cues', 10);
const GAP_S = num('gap', 6);
const CUE_WINDOW_MS = 3500; // a confirmed trigger this soon after a cue is a hit

type Route = 'context' | 'element';
type Stage = 'setup' | 'starting' | 'quiet' | 'talk' | 'done' | 'failed';

interface Tally {
  onsets: number; // step 1: the volume would dip
  falseTriggers: number; // step 1: voice "confirmed" after 300 ms, playback would pause
  hits: number; // step 2: cues answered by a confirmed trigger
  strays: number; // step 2: confirmed triggers outside a cue window
  talkOnsets: number;
}

interface Setup {
  aec: boolean;
  route: Route;
  duck: boolean;
  silero: boolean;
}

/** Speech through the same path the lesson player uses (AudioContext), or a plain <audio> element. */
async function openPlayback(url: string, route: Route): Promise<{ volume(v: number): void; stop(): void }> {
  if (route === 'element') {
    const el = new Audio(url);
    el.loop = true;
    await el.play();
    return { volume: (v) => (el.volume = v), stop: () => el.pause() };
  }
  const ctx = new AudioContext();
  const buffer = await ctx.decodeAudioData(await (await fetch(url)).arrayBuffer());
  const src = ctx.createBufferSource();
  const gain = ctx.createGain();
  src.buffer = buffer;
  src.loop = true;
  src.connect(gain).connect(ctx.destination);
  await ctx.resume();
  src.start();
  return { volume: (v) => gain.gain.setTargetAtTime(v, ctx.currentTime, 0.02), stop: () => void ctx.close() };
}

function report(setup: Setup, t: Tally, info: { aecActual: boolean; vad: string }): string {
  const perMin = (t.falseTriggers * 60) / QUIET_S;
  const ok = perMin <= 1 && t.hits >= Math.ceil(CUES * 0.8);
  return [
    `## 外放回声实测 ${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
    '',
    `- 浏览器：${navigator.userAgent}`,
    `- 麦克风回声消除：请求 ${setup.aec ? '开' : '关'}，实际 ${info.aecActual ? '开' : '关'}`,
    `- 播放通路：${setup.route === 'context' ? 'AudioContext（与播放器相同）' : '<audio> 元素'}；检出人声时压低到 20%：${setup.duck ? '是' : '否'}`,
    `- VAD：${info.vad}；确认时长 ${DEFAULTS.confirmMs} ms`,
    `- 外放 ${QUIET_S} 秒不说话：压低 ${t.onsets} 次，其中误触发（会暂停）**${t.falseTriggers}** 次`,
    `- 外放时插话 ${CUES} 次：命中 **${t.hits}** 次；提示窗口之外的触发 ${t.strays} 次`,
    `- 结论：${ok ? '默认路由 local，语音打断可默认开启' : '语音打断不宜默认开启（保留空格/按钮），或改用 rtc 路由后重测'}`,
    '',
  ].join('\n');
}

export function AecTest() {
  const [setup, setSetup] = useState<Setup>({ aec: true, route: 'context', duck: true, silero: query.get('vad') !== 'rms' });
  const [audioUrl, setAudioUrl] = useState(query.get('audio') ?? Object.values(samples)[0] ?? '');
  const [stage, setStage] = useState<Stage>('setup');
  const [tally, setTally] = useState<Tally>({ onsets: 0, falseTriggers: 0, hits: 0, strays: 0, talkOnsets: 0 });
  const [info, setInfo] = useState({ aecActual: false, vad: '—' });
  const [left, setLeft] = useState(0);
  const [cue, setCue] = useState(0); // 1-based number of the cue on screen, 0 = none
  const [message, setMessage] = useState('');
  const cleanup = useRef<() => void>(() => {});

  useEffect(() => () => cleanup.current(), []);

  async function run() {
    setStage('starting');
    setMessage('');
    const t: Tally = { onsets: 0, falseTriggers: 0, hits: 0, strays: 0, talkOnsets: 0 };
    setTally({ ...t });
    const timers: ReturnType<typeof setTimeout>[] = [];
    let stream: MediaStream | null = null;
    let vad: VadHandle | null = null;
    let playback: Awaited<ReturnType<typeof openPlayback>> | null = null;
    let phase: 'quiet' | 'talk' | 'over' = 'quiet';
    let cueAt = -Infinity; // when the current cue appeared
    let cueHit = true;
    let confirmTimer: ReturnType<typeof setTimeout> | null = null;
    const stop = () => {
      phase = 'over';
      timers.forEach(clearTimeout);
      if (confirmTimer) clearTimeout(confirmTimer);
      vad?.stop();
      playback?.stop();
      stream?.getTracks().forEach((x) => x.stop());
    };
    cleanup.current = stop;

    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: setup.aec, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      vad = await createVad(
        stream,
        {
          onOnset: () => {
            if (phase === 'over') return;
            if (phase === 'quiet') t.onsets++;
            else t.talkOnsets++;
            if (setup.duck) playback?.volume(DEFAULTS.duck);
            confirmTimer = setTimeout(() => {
              if (phase === 'over' || !vad?.voiced()) return;
              if (phase === 'quiet') t.falseTriggers++;
              else if (!cueHit && performance.now() - cueAt <= CUE_WINDOW_MS) {
                cueHit = true;
                t.hits++;
              } else t.strays++;
              setTally({ ...t });
            }, DEFAULTS.confirmMs);
            setTally({ ...t });
          },
          onEnd: () => playback?.volume(1),
        },
        { silero: setup.silero },
      );
      setInfo({ aecActual: stream.getAudioTracks()[0]?.getSettings().echoCancellation === true, vad: vad.kind });
      playback = await openPlayback(audioUrl, setup.route);
    } catch (e) {
      stop();
      setMessage(`启动失败：${String(e)}`);
      setStage('failed');
      return;
    }

    setStage('quiet');
    const total = QUIET_S + CUES * GAP_S;
    for (let s = 0; s <= total; s++) timers.push(setTimeout(() => setLeft(total - s), s * 1000));
    timers.push(
      setTimeout(() => {
        phase = 'talk';
        setStage('talk');
      }, QUIET_S * 1000),
    );
    for (let i = 0; i < CUES; i++) {
      const at = (QUIET_S + i * GAP_S + 1.5) * 1000;
      timers.push(
        setTimeout(() => {
          cueAt = performance.now();
          cueHit = false;
          setCue(i + 1);
        }, at),
        setTimeout(() => setCue(0), at + 2500),
      );
    }
    timers.push(
      setTimeout(() => {
        stop();
        setStage('done');
      }, total * 1000),
    );
  }

  const busy = stage === 'starting' || stage === 'quiet' || stage === 'talk';
  const toggle = (key: 'aec' | 'duck' | 'silero', label: string) => (
    <label style={{ display: 'block' }}>
      <input type="checkbox" checked={setup[key]} disabled={busy} onChange={(e) => setSetup({ ...setup, [key]: e.target.checked })} />{' '}
      {label}
    </label>
  );

  return (
    <main style={{ maxWidth: 720, margin: '32px auto', padding: '0 16px', font: '16px/1.6 system-ui, sans-serif' }}>
      <h1 style={{ fontSize: 22 }}>外放回声测试</h1>
      <p>
        用<strong>扬声器外放</strong>（不要戴耳机），音量调到平时听课的大小。第一步外放讲解 {QUIET_S} 秒，请保持安静；第二步屏幕提示
        {CUES} 次「现在说话」，每次说一句短话，比如「等一下，这里没听懂」。
      </p>
      <fieldset disabled={busy} style={{ border: '1px solid #ccc', borderRadius: 8, padding: 12 }}>
        {toggle('aec', '麦克风开启回声消除（echoCancellation）')}
        {toggle('duck', '检出人声时把播放音量压到 20%（与正式流程一致）')}
        {toggle('silero', '用 Silero VAD（取消则用 RMS 能量门限）')}
        <label style={{ display: 'block' }}>
          播放通路{' '}
          <select value={setup.route} onChange={(e) => setSetup({ ...setup, route: e.target.value as Route })}>
            <option value="context">AudioContext（与播放器相同）</option>
            <option value="element">&lt;audio&gt; 元素</option>
          </select>
        </label>
        <label style={{ display: 'block' }}>
          讲解音频{' '}
          <input type="file" accept="audio/*" onChange={(e) => e.target.files?.[0] && setAudioUrl(URL.createObjectURL(e.target.files[0]))} />
          <small> {audioUrl ? (audioUrl.startsWith('blob:') ? '已选文件' : '内置样例') : '没有内置样例，请选一个文件'}</small>
        </label>
      </fieldset>
      <p>
        <button onClick={busy ? () => (cleanup.current(), setStage('setup')) : run} disabled={!audioUrl && !busy} style={{ fontSize: 18, padding: '6px 20px' }}>
          {busy ? '停止' : '开始测试'}
        </button>{' '}
        <span data-testid="stage">
          {stage === 'starting' && '正在打开麦克风与 VAD…'}
          {stage === 'quiet' && `第一步：保持安静（剩 ${left} 秒，VAD：${info.vad}）`}
          {stage === 'talk' && `第二步：看到提示就说话（剩 ${left} 秒）`}
          {stage === 'done' && '完成'}
          {message}
        </span>
      </p>
      {stage === 'talk' && (
        <p style={{ fontSize: 36, textAlign: 'center', minHeight: 60, color: '#c2410c' }}>{cue ? `现在说话！（${cue}/${CUES}）` : ''}</p>
      )}
      <table style={{ borderCollapse: 'collapse' }}>
        <tbody>
          {(
            [
              ['第一步：压低次数', tally.onsets],
              ['第一步：误触发（会暂停）', tally.falseTriggers],
              [`第二步：命中 / ${CUES}`, tally.hits],
              ['第二步：窗口外触发', tally.strays],
            ] as const
          ).map(([label, value]) => (
            <tr key={label}>
              <td style={{ padding: '2px 16px 2px 0' }}>{label}</td>
              <td data-testid={label} style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 600 }}>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {stage === 'done' && (
        <>
          <p>把下面这段贴进 <code>docs/AEC-RESULT.md</code>：</p>
          <textarea readOnly data-testid="report" value={report(setup, tally, info)} style={{ width: '100%', height: 220, font: '13px/1.5 ui-monospace, monospace' }} />
        </>
      )}
    </main>
  );
}
