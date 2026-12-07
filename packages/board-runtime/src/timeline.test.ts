import { describe, expect, it } from 'vitest';
import type { Utt } from '@lt/contracts';
import { golden } from './golden';
import { STANZA_GAP, UTT_GAP, appendEntry, buildMainTrack, emptyTrack, locate, opProgress, resumePoint, spokenChars } from './timeline';

const lesson = golden('p01');
const track = buildMainTrack(lesson);
const at = (id: string) => track.entries.find((e) => e.utt.id === id)!;

describe('timeline', () => {
  it('lays utterances end to end with gaps', () => {
    expect(track.entries.map((e) => e.utt.id)).toEqual(lesson.stanzas.flatMap((b) => b.utts.map((u) => u.id)));
    expect(at('b1.u1').start).toBe(0);
    expect(at('b1.u2').start).toBe(7630 + UTT_GAP);
    expect(at('b2.u1').start).toBe(at('b1.u2').end + STANZA_GAP);
    expect(track.dur).toBe(at('b4.u3').end);
    for (const e of track.entries) expect(e.end - e.start).toBe(e.utt.dur);
  });

  it('locates a time', () => {
    expect(locate(track, 0).entry?.utt.id).toBe('b1.u1');
    const mid = locate(track, at('b3.u1').start + 1234);
    expect([mid.entry?.utt.id, mid.inside, mid.ms]).toEqual(['b3.u1', true, 1234]);
    const gap = locate(track, at('b3.u1').end + 10);
    expect([gap.entry?.utt.id, gap.inside, gap.ms]).toEqual(['b3.u1', false, 9030]);
    expect(locate(emptyTrack(), 5).entry).toBeNull();
  });

  it('resumes at the start of the interrupted utterance, or the next one from a gap', () => {
    expect(resumePoint(track, at('b3.u1').start + 4000)).toBe(at('b3.u1').start);
    expect(resumePoint(track, at('b3.u1').end + 5)).toBe(at('b3.u2').start);
    expect(resumePoint(track, track.dur + 99)).toBe(track.dur);
  });

  it('op progress is clamp((now - t) / dur)', () => {
    const e = at('b3.u1');
    const op = e.utt.ops[1]!; // fig.show BE E at t=4130, dur=900
    expect(opProgress(e, op, e.start + 4130)).toBe(0);
    expect(opProgress(e, op, e.start + 4130 + 450)).toBeCloseTo(0.5);
    expect(opProgress(e, op, e.start + 9000)).toBe(1);
    expect(opProgress(e, op, track.dur)).toBe(1);
    expect(opProgress(e, { ...op, dur: 0 }, e.start + 4131)).toBe(1);
  });

  it('appends live utterances no earlier than now', () => {
    const t = emptyTrack();
    const u = { ...at('b1.u2').utt, dur: 1000 } as Utt;
    expect(appendEntry(t, u, null, undefined, 0).start).toBe(0);
    expect(appendEntry(t, u, null, undefined, 500).start).toBe(1000 + UTT_GAP);
    expect(appendEntry(t, u, null, undefined, 9000).start).toBe(9000);
    expect(t.dur).toBe(10000);
  });

  it('counts spoken characters from the word timings', () => {
    const u = at('b1.u1').utt;
    expect(spokenChars(u, 0)).toBe(0);
    expect(spokenChars(u, u.dur)).toBe(u.say.length);
    const half = spokenChars(u, u.dur / 2);
    expect(half).toBeGreaterThan(8);
    expect(half).toBeLessThan(u.say.length - 8);
    let prev = 0;
    for (let ms = 0; ms <= u.dur; ms += 100) {
      const n = spokenChars(u, ms);
      expect(n).toBeGreaterThanOrEqual(prev);
      prev = n;
    }
  });
});
