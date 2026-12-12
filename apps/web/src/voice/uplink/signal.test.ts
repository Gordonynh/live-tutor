// v0.7 acceptance 1 (docs/V05-ARCH.md §9.3): signal tests on the labelled clips in fixtures/audio/
// (synthetic adult speech generated locally with macOS say, see fixtures/audio/README.md) and on
// synthetic signals: levelVad start / end frame numbers against the labels, ≥ 800 ms of pre-roll on
// opening (the first syllable is never lost), and the gate state sequence silence → speech → silence.
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { LevelVad, frameRms, type VadEdge } from './levelVad';
import { FRAME_SAMPLES } from './tap.worklet';
import { quietFrames, readWav, replay, toFrames, toneFrames, withNoise, type ReplayResult } from '../tools/replay';

const DIR = resolve(import.meta.dirname, '../../../../../fixtures/audio');

interface Seg { text: string; start: number; end: number }
interface Clip { rate: number; samples: number; speech: Seg[] }
/** the clips are generated locally (macOS say, fixtures/audio/README.md); without them these tests skip */
const HAVE_AUDIO = existsSync(resolve(DIR, 'labels.json'));
const labels = (HAVE_AUDIO ? JSON.parse(readFileSync(resolve(DIR, 'labels.json'), 'utf8')) : { source: '', licence: '', clips: {} }) as {
  source: string; licence: string; clips: Record<string, Clip>;
};

/** label sample (at the clip's rate) → 16 kHz frame index containing it */
const frameOf = (clip: Clip, sample: number) => Math.floor((sample * 16000) / clip.rate / FRAME_SAMPLES);

const VARIANTS: Array<{ name: string; noise: number; gain: number }> = [
  { name: 'noise −60 dBFS', noise: -60, gain: 1 },
  { name: 'noise −50 dBFS', noise: -50, gain: 1 },
  { name: 'speech −12 dB, noise −55 dBFS', noise: -55, gain: 0.25 },
];

function load(name: string, noise: number, gain: number): Int16Array[] {
  const wav = readWav(readFileSync(resolve(DIR, name)));
  return withNoise(toFrames(wav), noise, name.length, gain);
}

const measured: Record<string, unknown>[] = [];

describe.skipIf(!HAVE_AUDIO)('fixtures/audio provenance', () => {
  it('is locally generated synthetic adult speech, small, with labels for every clip', () => {
    expect(labels.source).toMatch(/macOS say/);
    expect(labels.licence).toMatch(/no minors/);
    const names = Object.keys(labels.clips);
    expect(names.length).toBeGreaterThanOrEqual(4);
    let bytes = 0;
    for (const n of names) {
      const buf = readFileSync(resolve(DIR, n));
      bytes += buf.length;
      const wav = readWav(buf);
      expect(wav.rate).toBe(labels.clips[n]!.rate);
      expect(wav.samples.length).toBe(labels.clips[n]!.samples);
    }
    expect(bytes).toBeLessThan(3 * 1024 * 1024);
  });
});

describe.each(Object.entries(labels.clips))('%s', (name, clip) => {
  it.each(VARIANTS)('levelVad: voiced ≤ 5 frames after the labelled start, quiet 13 ± 3 frames after the labelled end ($name)', ({ name: v, noise, gain }) => {
    const frames = load(name, noise, gain);
    const vad = new LevelVad();
    const edges: Array<[number, VadEdge]> = [];
    frames.forEach((f, i) => {
      const e = vad.push(frameRms(f));
      if (e && e !== 'onset') edges.push([i, e]);
    });
    expect(edges.map(([, e]) => e)).toEqual(clip.speech.flatMap(() => ['voiced', 'quiet']));
    clip.speech.forEach((seg, k) => {
      const start = frameOf(clip, seg.start);
      const end = frameOf(clip, seg.end);
      const voiced = edges[2 * k]![0];
      const quiet = edges[2 * k + 1]![0];
      measured.push({ clip: name, variant: v, seg: k, startFrame: start, voiced, endFrame: end, quiet });
      expect(voiced - start).toBeGreaterThanOrEqual(0);
      // the labels start at −54 dBFS; a soft initial (the fricative of 负) under −50 dBFS noise is heard ~4 frames late
      expect(voiced - start).toBeLessThanOrEqual(5);
      expect(Math.abs(quiet - end - 13)).toBeLessThanOrEqual(3);
    });
  });

  it.each(VARIANTS)('uplink: one utterance per phrase, opened with ≥ 800 ms of pre-roll, first syllable and its lead-in sent, closed with end ($name)', ({ name: v, noise, gain }) => {
    const frames = load(name, noise, gain);
    const res: ReplayResult = replay(frames);
    expect(res.utterances).toHaveLength(clip.speech.length);
    clip.speech.forEach((seg, k) => {
      const u = res.utterances[k]!;
      const start = frameOf(clip, seg.start);
      const end = frameOf(clip, seg.end);
      expect(u.reason).toBe('end');
      // the full ring (864 ms) whenever that much audio was heard before the opening frame
      const heard = k === 0 ? u.open : u.open - res.utterances[k - 1]!.close! - 1;
      expect(u.preMs).toBe(Math.min(864, heard * 32));
      if (heard * 32 >= 864) expect(u.preMs).toBeGreaterThanOrEqual(800);
      // contiguous: pre-roll then live frames, no gap, no repeat
      expect(u.sent).toEqual(Array.from({ length: u.sent.length }, (_, i) => u.sent[0]! + i));
      const leadMs = (start - u.sent[0]!) * 32;
      // the first syllable went up, with at least half a second of lead-in before it
      expect(leadMs).toBeGreaterThanOrEqual(Math.min(500, start * 32));
      expect(u.sent.at(-1)!).toBeGreaterThanOrEqual(end); // and the last one
      measured.push({ clip: name, variant: v, seg: k, open: u.open, preMs: u.preMs, leadMs, close: u.close, sentMs: u.sent.length * 32 });
    });
    const seq = res.states.filter((s, i) => i === 0 || s !== res.states[i - 1]);
    expect(seq).toEqual(['closed', ...clip.speech.flatMap(() => ['open', 'closed'])]);
  });
});

describe('synthetic signals', () => {
  it('pure silence and steady noise never open the gate', () => {
    expect(replay(quietFrames(300)).utterances).toEqual([]);
    expect(replay(quietFrames(300, -40)).utterances).toEqual([]);
  });

  it('a tone switched on in the middle of noise is one utterance; the floor then adapts to a steady hum after the 20 s cap', () => {
    const hum = toneFrames(700, 120, 0.05);
    const res = replay([...quietFrames(40, -60), ...hum]);
    expect(res.utterances[0]).toMatchObject({ reason: 'max', preMs: 864 });
    expect(res.utterances[0]!.sent).toHaveLength(625); // 20 s = 640 000 bytes, pre-roll included
    expect(res.utterances).toHaveLength(1); // the hum became the floor: no second utterance
  });

  it('a 32 ms click opens nothing (levelVad needs 2 frames)', () => {
    const click = toneFrames(1, 1000, 0.5);
    expect(replay([...quietFrames(30, -60), ...click, ...quietFrames(30, -60, 4)]).utterances).toEqual([]);
  });

  it('prints the measured numbers (for the handoff)', () => {
    console.info('[signal]', JSON.stringify(measured));
    expect(measured.length).toBeGreaterThan(0);
  });
});
