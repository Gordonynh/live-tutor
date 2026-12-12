import { describe, expect, it } from 'vitest';
import { FRAME_MS, PRE_ECHO_FRAMES, PRE_FRAMES, PRE_GAP, PRE_LEAD, PreRoll } from './preRoll';

const frame = (v: number, n = 512) => new Int16Array(n).fill(v);

describe('preRoll', () => {
  it('sends 27 frames = 864 ms (≥ 800 ms) in allow mode and holds at most 47 (1504 ms)', () => {
    expect(PRE_FRAMES).toBe(27);
    expect(PRE_ECHO_FRAMES).toBe(47);
    expect(FRAME_MS).toBe(32);
    const p = new PreRoll();
    for (let i = 0; i < 60; i++) p.push(frame(i));
    expect(p.size).toBe(47);
    expect(p.ms).toBe(1504);
    expect(p.count('all')).toBe(27);
    expect(p.count('all') * FRAME_MS).toBeGreaterThanOrEqual(800);
  });

  it('drains oldest first, as independent copies, and empties itself', () => {
    const p = new PreRoll();
    for (let i = 0; i < 30; i++) p.push(frame(i));
    const out = p.drain();
    expect(out.map((f) => f[0])).toEqual(Array.from({ length: 27 }, (_, i) => i + 3)); // the newest 27
    expect(out[0]!.length).toBe(512);
    expect(out[0]!.buffer).not.toBe(out[1]!.buffer);
    expect(p.size).toBe(0);
    out[0]![0] = 999;
    p.push(frame(5));
    expect(p.drain()[0]![0]).toBe(5);
  });

  it('copies on push (the caller may reuse its frame) and pads / cuts odd lengths', () => {
    const p = new PreRoll(3);
    const f = frame(7);
    p.push(f);
    f.fill(1);
    p.push(frame(2, 100));
    p.push(frame(3, 600));
    const [a, b, c] = p.drain();
    expect(a![511]).toBe(7);
    expect(b![99]).toBe(2);
    expect(b![100]).toBe(0);
    expect(c!.length).toBe(512);
  });

  it('works below capacity and clear zeroes the memory', () => {
    const p = new PreRoll();
    p.push(frame(1));
    p.push(frame(2));
    expect(p.drain().map((f) => f[0])).toEqual([1, 2]);
    p.push(frame(9));
    p.clear();
    expect(p.size).toBe(0);
    expect(p.drain()).toEqual([]);
    expect((p as unknown as { ring: Int16Array }).ring.every((v) => v === 0)).toBe(true);
  });

  it('allow mode never reaches back over a frame taken for echo', () => {
    const p = new PreRoll();
    for (let i = 0; i < 10; i++) p.push(frame(i), false, true); // echo
    for (let i = 10; i < 15; i++) p.push(frame(i)); // idle after playback
    expect(p.drain('all').map((f) => f[0])).toEqual([10, 11, 12, 13, 14]);
  });

  it('voice mode: the newest voice-like run with its lead-in, contiguous, never stale (review item 6)', () => {
    const p = new PreRoll();
    p.push(frame(1), true, true); // a cough over the playback, long ago
    p.push(frame(2), true, true);
    for (let i = 0; i < 1875; i++) p.push(frame(1000 + i), false, true); // 60 s of echo only
    for (let i = 0; i < 3; i++) p.push(frame(5000 + i), false, true); // quiet onset under the echo threshold
    for (let i = 0; i < 12; i++) p.push(frame(6000 + i), true, true); // the student, above it
    const tags = p.drain('voice').map((f) => f[0]);
    expect(PRE_LEAD).toBe(3);
    expect(tags).toEqual([5000, 5001, 5002, ...Array.from({ length: 12 }, (_, i) => 6000 + i)]);
  });

  it('voice mode bridges short pauses inside a run, stops at a long one, caps at 47 frames, and needs a recent voice', () => {
    const p = new PreRoll();
    for (let i = 0; i < 5; i++) p.push(frame(100 + i), true, true); // earlier run
    for (let i = 0; i < PRE_GAP + 1; i++) p.push(frame(200 + i), false, true); // pause longer than PRE_GAP
    for (let i = 0; i < 4; i++) p.push(frame(300 + i), true, true);
    for (let i = 0; i < PRE_GAP; i++) p.push(frame(400 + i), false, true); // short pause: same run
    for (let i = 0; i < 4; i++) p.push(frame(500 + i), true, true);
    const tags = p.drain('voice').map((f) => f[0]);
    expect(tags[0]).toBe(200 + PRE_GAP + 1 - PRE_LEAD); // 3 frames of the long pause as lead-in
    expect(tags.at(-1)).toBe(503);
    expect(tags).toHaveLength(PRE_LEAD + 4 + PRE_GAP + 4);
    for (let i = 0; i < 60; i++) p.push(frame(i), true, true);
    expect(p.drain('voice')).toHaveLength(PRE_ECHO_FRAMES);
    for (let i = 0; i < 5; i++) p.push(frame(i), true, true);
    for (let i = 0; i < PRE_GAP + 1; i++) p.push(frame(i), false, true);
    expect(p.drain('voice')).toEqual([]); // the last voice is too old to be this utterance
    for (let i = 0; i < 10; i++) p.push(frame(i)); // heard while idle: lead-in at most, never a run
    expect(p.drain('voice')).toEqual([]);
  });

  it('gap() empties the ring (skipped frames would make it non-contiguous)', () => {
    const p = new PreRoll();
    p.push(frame(1));
    p.gap();
    p.push(frame(2));
    expect(p.drain().map((f) => f[0])).toEqual([2]);
  });
});
