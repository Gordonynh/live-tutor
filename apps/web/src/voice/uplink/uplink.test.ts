// The uplink runner (uplink/index.ts, integration of WP7-A/B/C): the frame logic VoiceClient drives,
// fed with the labelled fixture clips (synthetic adult speech generated locally with macOS say) and
// synthetic signals. No audio objects: the playback reference and the detector are scripted.
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { EchoGate, memoryEchoStore, type EchoTunables } from '../echoGate';
import type { FrameVad, VadEdge } from '../vad';
import type { UplinkAct, UplinkCtx } from '../VoiceClient';
import { quietFrames, readWav, toFrames, withNoise } from '../tools/replay';
import { Uplink, type UplinkPlayback } from './index';

const DIR = resolve(import.meta.dirname, '../../../../../fixtures/audio');
/** the clips are generated locally (macOS say, fixtures/audio/README.md); without them those tests skip */
const HAVE_AUDIO = existsSync(resolve(DIR, 'ask-tingting.wav'));
const clip = (name: string): Int16Array[] => withNoise(toFrames(readWav(readFileSync(resolve(DIR, name)))), -60, 3);

function rig(opts: { playback?: UplinkPlayback | null } = {}) {
  const acts: UplinkAct[] = [];
  const up = new Uplink({ act: (a) => acts.push(a), playback: () => opts.playback ?? null, echo: new EchoGate({ store: memoryEchoStore() }), aec: true });
  let t = 0;
  const feed = (frames: Int16Array[]): void => {
    for (const f of frames) up.frame(f, (t += 32));
  };
  const kinds = () => acts.filter((a) => a.k !== 'frame' && a.k !== 'send').map((a) => (a.k === 'open' ? `open:${a.why}` : a.k === 'close' ? `close:${a.reason}` : a.k));
  return { up, acts, feed, kinds, now: () => t };
}

const ctx = (c: Partial<UplinkCtx>): UplinkCtx => ({ uplink: true, playing: false, verdict: () => 'allow', ...c });

describe('uplink runner', () => {
  it.skipIf(!HAVE_AUDIO)('idle, voice allowed: opens on the clip with ≥ 800 ms of pre-roll and closes with end', () => {
    const r = rig();
    r.up.set(ctx({}));
    r.feed(quietFrames(40, -60));
    r.feed(clip('ask-tingting.wav'));
    r.feed(quietFrames(40, -60));
    expect(r.kinds()).toEqual(['open:voice', 'close:end']);
    const open = r.acts.find((a) => a.k === 'open') as Extract<UplinkAct, { k: 'open' }>;
    expect(open.preMs).toBeGreaterThanOrEqual(800);
    const sends = r.acts.filter((a) => a.k === 'send') as Extract<UplinkAct, { k: 'send' }>[];
    expect(sends.filter((s) => s.pre).length * 32).toBe(open.preMs);
    // every frame reaches the voice bars; the student's voice is shown
    const frames = r.acts.filter((a) => a.k === 'frame') as Extract<UplinkAct, { k: 'frame' }>[];
    expect(frames.length).toBe(40 + clip('ask-tingting.wav').length + 40);
    expect(frames.some((f) => f.heard)).toBe(true);
  });

  it.skipIf(!HAVE_AUDIO)('held (voice interruption off): no candidate, no hint; a manual interrupt then opens with the pre-roll', () => {
    const r = rig();
    r.up.set(ctx({ uplink: false, playing: false, verdict: () => 'allow' }));
    const speech = clip('ask-tingting.wav');
    r.feed(quietFrames(40, -60));
    r.feed(speech.slice(0, 60)); // the student is talking, the gate is held
    expect(r.kinds()).toEqual([]);
    // Space: VoiceClient halts, the machine listens → micPolicy turns the uplink on, then force()
    r.up.set(ctx({ uplink: true, playing: false }));
    r.up.force();
    r.feed(speech.slice(60));
    r.feed(quietFrames(40, -60));
    expect(r.kinds()).toEqual(['open:force', 'close:end']);
    const open = r.acts.find((a) => a.k === 'open') as Extract<UplinkAct, { k: 'open' }>;
    expect(open.preMs).toBeGreaterThanOrEqual(800);
  });

  it.skipIf(!HAVE_AUDIO)('held during playback: the candidate that ends when the tutor stops is not reported', () => {
    const r = rig();
    r.up.set(ctx({ uplink: false, playing: true, verdict: () => 'allow' }));
    const speech = clip('ask-tingting.wav');
    r.feed(quietFrames(40, -60));
    r.feed(speech.slice(0, 60));
    r.up.set(ctx({ uplink: true, playing: false }));
    r.up.force();
    r.feed(speech.slice(60));
    r.feed(quietFrames(40, -60));
    // the playback echo tail (frames.ts) forgets the held voice; the forced utterance hears the rest
    expect(r.kinds()).toEqual(['open:force', 'close:end']);
  });

  it.skipIf(!HAVE_AUDIO)('muted: frames are dropped, nothing opens, nothing is kept', () => {
    const r = rig();
    r.up.set(ctx({ uplink: false, muted: true }));
    r.feed(quietFrames(20, -60));
    r.feed(clip('ask-tingting.wav'));
    expect(r.kinds()).toEqual([]);
    expect(r.up.frames.gate.pre.size).toBe(0);
  });

  it.skipIf(!HAVE_AUDIO)('speakers: the tutor alone never opens the gate; the student over the tutor does, dips first, and arms the recheck', () => {
    const dips: number[] = [];
    let undips = 0;
    const tutor = 0.05; // tutor RMS at the speaker
    const playback: UplinkPlayback = { level: () => tutor, dip: (l = 0.2) => dips.push(l), undip: () => undips++ };
    const r = rig({ playback });
    r.up.set(ctx({ playing: false }));
    r.feed(quietFrames(30, -60));
    r.up.set(ctx({ playing: true, verdict: () => 'echo' }));
    // echo: coupling 0.3, a steady noise-like signal at k × ref
    const echo = (n: number): Int16Array[] => withNoise(quietFrames(n, null), 20 * Math.log10(0.3 * tutor), 11);
    r.feed(echo(200));
    expect(r.kinds().filter((k) => k.startsWith('open'))).toEqual([]);
    // the student at normal volume over the echo
    const speech = withNoise(clip('ask-tingting.wav').map((f) => f.map((x) => x * 2) as unknown as Int16Array), 20 * Math.log10(0.3 * tutor), 12);
    r.feed(speech);
    const kinds = r.kinds();
    expect(kinds).toContain('open:voice');
    expect(dips.length).toBeGreaterThan(0);
    expect(r.up.echo.counts.confirms).toBeGreaterThan(0);
    // VoiceClient halted the tutor on `open`: the page stops playing
    r.up.set(ctx({ playing: false }));
    r.feed(quietFrames(40, -60));
    expect(undips).toBeGreaterThan(0);
  });

  it('sileroWorker: takes over at a quiet moment, its edges drive the gate, a failure falls back to levelVad', () => {
    const r = rig();
    let det!: FrameVad & { fire(e: VadEdge): void; pushed: number; tag: number };
    det = {
      kind: 'silero', onEdge: null, onFail: null, pushed: 0, tag: 0,
      push(_f: Int16Array, tag = 0) { det.pushed++; det.tag = tag; },
      setPlaying() {}, reset() {}, dispose() {},
      fire(e: VadEdge) { det.onEdge?.(e, det.tag); },
    };
    r.up.set(ctx({}));
    r.feed(quietFrames(20, -60));
    r.up.attach(det);
    r.feed(quietFrames(2, -60));
    expect(r.up.kind).toBe('silero');
    expect(r.acts.some((a) => a.k === 'detector' && a.kind === 'silero')).toBe(true);
    expect(det.pushed).toBeGreaterThan(0);
    det.fire('onset');
    r.feed(quietFrames(1, -60));
    det.fire('voiced');
    r.feed(quietFrames(1, -60));
    expect(r.kinds()).toContain('open:voice');
    det.onFail?.(new Error('worker died'));
    expect(r.up.kind).toBe('rms');
    expect(r.acts.some((a) => a.k === 'detector' && a.kind === 'rms')).toBe(true);
  });

  it('a new input device clears the pre-roll and the detectors', () => {
    const r = rig();
    r.up.set(ctx({ uplink: false }));
    r.feed(quietFrames(40, -50));
    expect(r.up.frames.gate.pre.size).toBeGreaterThan(0);
    r.up.swapped();
    expect(r.up.frames.gate.pre.size).toBe(0);
    expect(r.up.frames.level.floor).toBe(0);
  });

  /** A rig on speakers with a calibrated echo gate (k 0.3, d 64) and a scripted sileroWorker. */
  function speakerRig(tunables: Partial<EchoTunables> = {}) {
    const store = memoryEchoStore();
    store.save('dev', { q: 0.3, d: 64, at: 0 });
    const acts: UplinkAct[] = [];
    const dips: number[] = [];
    const pb: UplinkPlayback = { level: () => 0.1, dip: (l = 0.2) => dips.push(l), undip: () => {} };
    const up = new Uplink({ act: (a) => acts.push(a), playback: () => pb, echo: new EchoGate({ store, device: 'dev', tunables }), aec: true });
    let pending: VadEdge[] = [];
    const det: FrameVad = {
      kind: 'silero', onEdge: null, onFail: null,
      push() {
        const e = pending.shift();
        if (e) det.onEdge?.(e, up.frames.gen);
      },
      setPlaying() {}, reset() {}, dispose() {},
    };
    up.set(ctx({ playing: true, verdict: () => 'echo' }));
    up.attach(det);
    const sine = (rms: number): Int16Array => {
      const f = new Int16Array(512);
      const amp = Math.round(rms * 32768 * Math.SQRT2);
      for (let i = 0; i < 512; i++) f[i] = Math.round(amp * Math.sin(i / 3));
      return f;
    };
    let t = 0;
    const feed = (rms: number, n: number): void => {
      for (let i = 0; i < n; i++) up.frame(sine(rms), (t += 32));
    };
    const kinds = () => acts.filter((a) => a.k !== 'frame' && a.k !== 'send').map((a) => a.k);
    return { up, acts, dips, feed, kinds, edges: (e: VadEdge[]) => (pending = e) };
  }

  it('speakers: a Silero onset on the tutor\'s own echo does not reach VoiceClient (no machine dip, no barge.onset) (review item 3)', () => {
    const r = speakerRig();
    r.feed(0.03, 100); // echo exactly at the expected level (0.3 × 0.1)
    r.edges(['onset']); // Silero fires on one frame of residual tutor speech
    r.feed(0.03, 40);
    expect(r.up.last?.dipOk).toBe(false);
    expect(r.kinds()).not.toContain('onset');
    expect(r.dips).toEqual([]);
    // the student then speaks over it: the echo gate suspects a voice, and only now the held onset goes out
    r.feed(0.12, 3);
    expect(r.up.last?.dipOk).toBe(true);
    expect(r.kinds().filter((k) => k === 'onset')).toHaveLength(1);
    expect(r.dips.length).toBeGreaterThan(0);
  });

  it('speakers: a held onset that ends before the echo gate suspects anything is dropped silently', () => {
    const r = speakerRig();
    r.feed(0.03, 60);
    r.edges(['onset']);
    r.feed(0.03, 3);
    r.edges(['quiet']);
    r.feed(0.03, 3);
    r.feed(0.12, 3); // a later loud frame: no stale onset is sent for the ended candidate
    expect(r.kinds()).not.toContain('onset');
    expect(r.kinds()).not.toContain('drop');
  });

  it('the recheck never drops an utterance while sileroWorker still hears a voice (review item 4)', () => {
    const r = speakerRig({ dipMargin: 1.2, softMargin: 1.2 });
    r.feed(0.03, 60);
    r.edges(['onset', 'voiced']);
    for (let i = 0; i < 20 && !r.kinds().includes('open'); i++) r.feed(0.05, 1); // a quiet student, within 2× the echo
    expect(r.kinds()).toContain('open');
    expect(r.up.echo.rechecking).toBe(true);
    r.up.set(ctx({ playing: false })); // VoiceClient halted the tutor
    r.feed(0.004, 30); // very quiet now, but sileroWorker is still inside the voice (no `quiet` edge)
    expect(r.kinds()).not.toContain('echo');
    expect(r.up.echo.counts.echoes).toBe(0);
    // the same with sileroWorker's segment ended: that was the tutor's echo, the utterance is dropped
    const q = speakerRig({ dipMargin: 1.2, softMargin: 1.2 });
    q.feed(0.03, 60);
    q.edges(['onset', 'voiced']);
    for (let i = 0; i < 20 && !q.kinds().includes('open'); i++) q.feed(0.05, 1);
    q.up.set(ctx({ playing: false }));
    q.edges(['quiet']);
    q.feed(0.004, 30);
    expect(q.kinds()).toContain('echo');
  });
});
