import { describe, expect, it } from 'vitest';
import type { Lesson, Op, Utt } from '@lt/contracts';
import { golden } from './golden';
import { STANZA_GAP, UTT_GAP, appendEntry, buildMainTrack, emptyTrack, locate, mapTime, opProgress, pollAhead, pollStepUtts, resumePoint, spokenChars, type PollStep, type Track } from './timeline';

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
    const op = e.utt.ops[1]!; // fig.show BE E at t=4130 (v0.6 bake: dur 400, one pen)
    expect(op.t).toBe(4130);
    expect(opProgress(e, op, e.start + 4130)).toBe(0);
    expect(opProgress(e, op, e.start + 4130 + op.dur / 2)).toBeCloseTo(0.5);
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

// ---------- v0.6 ----------

const say = (id: string, dur: number, ops: Op[] = []): Utt => ({ id, say: id, audio: null, dur, timing: 'interp', times: [], ops });

/** p01 with an open poll after b2 and a choice poll after b3 (the page's copy: no right / reveal / key). */
function withPolls(): Lesson {
  const l = structuredClone(golden('p01'));
  l.polls = [
    { id: 'k1', after: 'b2', kind: 'open', wait_ms: 30000, ask: [say('poll.k1.ask.u1', 2000)], hint: [say('poll.k1.hint.u1', 1500)] },
    {
      id: 'k2', after: 'b3', kind: 'choice', wait_ms: 45000,
      ask: [say('poll.k2.ask.u1', 2400), say('poll.k2.ask.u2', 1000)], hint: [say('poll.k2.hint.u1', 1000)],
      opts: [{ letter: 'A', tex: '(1,3)', spoken: 'A' }, { letter: 'B', tex: '(-1,4)', spoken: 'B' }],
    },
  ];
  return l;
}

/** The same lesson voiced at `x`: every duration and time divided by x, same ids. */
function faster(l: Lesson, x: number): Lesson {
  const c = structuredClone(l);
  c.speed = x;
  const scale = (u: Utt): void => {
    u.dur = Math.round(u.dur / x);
    u.times = u.times.map(([c0, c1, t0, t1]) => [c0, c1, Math.round(t0 / x), Math.round(t1 / x)]);
    for (const op of u.ops) {
      op.t = Math.round(op.t / x);
      op.dur = Math.round(op.dur / x);
    }
  };
  for (const s of c.stanzas) s.utts.forEach(scale);
  for (const p of c.polls ?? []) [...p.ask, ...p.hint].forEach(scale);
  return c;
}

describe('timeline v0.6: polls', () => {
  const l = withPolls();
  const t = buildMainTrack(l);
  const e = (tr: Track, id: string, nth = 0) => tr.entries.filter((x) => x.utt.id === id)[nth]!;

  it('puts each poll question after its stanza and waits at its end', () => {
    expect(t.entries.map((x) => x.utt.id).slice(4, 8)).toEqual(['b2.u3', 'b2.u4', 'poll.k1.ask.u1', 'b3.u1']);
    const ask = e(t, 'poll.k1.ask.u1');
    expect(ask.start).toBe(e(t, 'b2.u4').end + UTT_GAP);
    expect([ask.stanza, ask.poll]).toEqual(['b2', 'k1']);
    expect(e(t, 'b3.u1').start).toBe(ask.end + STANZA_GAP);
    expect(t.polls).toEqual([
      { id: 'k1', after: 'b2', at: ask.end, open: true },
      { id: 'k2', after: 'b3', at: e(t, 'poll.k2.ask.u2').end, open: true },
    ]);
    expect(e(t, 'b2.u1').poll).toBeUndefined();
    // without polls the track is the v0.5 one
    expect(buildMainTrack(golden('p01')).polls).toEqual([]);
  });

  it('adds what the poll results played, and closes a poll that moved on', () => {
    const right = say('poll.k1.right.u1', 1200);
    const steps = new Map<string, PollStep[]>([['k1', [{ play: 'hint', done: false }, { play: 'right', utts: [right], done: true }, { play: 'hint', done: false }]]]);
    const t2 = buildMainTrack(l, steps);
    expect(t2.entries.map((x) => x.utt.id).slice(6, 10)).toEqual(['poll.k1.ask.u1', 'poll.k1.hint.u1', 'poll.k1.right.u1', 'b3.u1']); // nothing after a done step
    expect(t2.polls[0]).toEqual({ id: 'k1', after: 'b2', at: e(t2, 'poll.k1.right.u1').end, open: false });
    expect(e(t2, 'poll.k1.hint.u1').poll).toBe('k1');
    // everything before the poll keeps its time; what follows moves by what was added
    expect(e(t2, 'b2.u4').start).toBe(e(t, 'b2.u4').start);
    expect(e(t2, 'b3.u1').start - e(t, 'b3.u1').start).toBe(2 * UTT_GAP + 1500 + 1200);
    // play = ask repeats the question
    const t3 = buildMainTrack(l, new Map([['k1', [{ play: 'ask', done: false }]]]));
    expect(t3.entries.filter((x) => x.utt.id === 'poll.k1.ask.u1')).toHaveLength(2);
    expect(t3.polls[0]!.at).toBe(e(t3, 'poll.k1.ask.u1', 1).end);
  });

  it('leaves out a poll without its stanza or its question', () => {
    const c = structuredClone(l);
    c.stanzas = c.stanzas.slice(0, 2); // b3 not prepared yet
    expect(buildMainTrack(c).polls.map((p) => p.id)).toEqual(['k1']);
    c.polls![0]!.ask = [];
    expect(buildMainTrack(c).polls).toEqual([]);
  });

  it('step sentences: those sent with the result, else the lesson\'s', () => {
    const p = l.polls![0]!;
    const fixed = say('poll.k1.unclear.u1', 900);
    expect(pollStepUtts(p, { play: 'hint', done: false })).toBe(p.hint);
    expect(pollStepUtts(p, { play: 'ask', done: false })).toBe(p.ask);
    expect(pollStepUtts(p, { play: 'none', done: false })).toEqual([]);
    expect(pollStepUtts(p, { play: 'none', utts: [fixed], done: false })).toEqual([fixed]);
    expect(pollStepUtts(p, { play: 'reveal', utts: [], done: true })).toEqual([]);
  });

  it('finds the open poll the playback reaches', () => {
    const at = t.polls[0]!.at;
    expect(pollAhead(t, at - 100, at + 5)?.id).toBe('k1');
    expect(pollAhead(t, at, at)?.id).toBe('k1');
    expect(pollAhead(t, at + 1, at + 100)).toBeNull();
    expect(pollAhead(t, 0, at - 1)).toBeNull();
    const closed = buildMainTrack(l, new Map([['k1', [{ play: 'reveal', utts: [say('poll.k1.reveal.u1', 500)], done: true }]]]));
    expect(pollAhead(closed, 0, closed.polls[1]!.at - 1)).toBeNull();
  });
});

describe('timeline v0.6: mapTime', () => {
  const l = withPolls();
  const t1 = buildMainTrack(l);
  const t15 = buildMainTrack(faster(l, 1.5));
  const e = (tr: Track, id: string) => tr.entries.find((x) => x.utt.id === id)!;

  it('keeps the sentence and its share across speeds, both ways', () => {
    const a = e(t1, 'b2.u3');
    const b = e(t15, 'b2.u3');
    expect(mapTime(t1, t15, a.start + 0.4 * a.utt.dur)).toBeCloseTo(b.start + 0.4 * b.utt.dur, 6);
    expect(mapTime(t15, t1, b.start)).toBe(a.start);
    for (const x of t1.entries) {
      expect(mapTime(t1, t15, x.start)).toBe(e(t15, x.utt.id).start);
      const back = mapTime(t15, t1, mapTime(t1, t15, x.start + x.utt.dur / 3));
      expect(Math.abs(back - (x.start + x.utt.dur / 3))).toBeLessThan(2);
    }
  });

  it('in a silence: same distance past the end, never beyond the next sentence', () => {
    const a = e(t1, 'b2.u4');
    const b = e(t15, 'b2.u4');
    expect(mapTime(t1, t15, a.end + 100)).toBe(b.end + 100);
    expect(mapTime(t1, t15, a.end)).toBe(b.end);
    // the poll's waiting point maps onto the waiting point
    expect(mapTime(t1, t15, t1.polls[0]!.at)).toBe(t15.polls[0]!.at);
    // a gap longer on the source than on the target is clamped at the next sentence
    const from = emptyTrack();
    appendEntry(from, say('a', 1000));
    appendEntry(from, say('b', 1000), null, 1000);
    const to = emptyTrack();
    appendEntry(to, say('a', 500));
    appendEntry(to, say('b', 500), null, 300);
    expect(mapTime(from, to, 1600)).toBe(800);
    expect(mapTime(from, to, 1200)).toBe(700);
    expect(mapTime(t1, t15, t1.dur)).toBe(t15.dur);
    expect(mapTime(t1, t15, -5)).toBe(0);
  });

  it('carries a time over entries added by a poll result and by new stanzas', () => {
    const t2 = buildMainTrack(l, new Map([['k1', [{ play: 'hint', done: false }]]]));
    const at = t1.polls[0]!.at;
    expect(mapTime(t1, t2, at)).toBe(at); // still where the question ended: the hint plays next
    expect(mapTime(t1, t2, e(t1, 'b4.u1').start + 10)).toBe(e(t2, 'b4.u1').start + 10);
    const partial = structuredClone(l);
    partial.stanzas = partial.stanzas.slice(0, 2);
    const tp = buildMainTrack(partial);
    expect(mapTime(tp, t1, tp.dur)).toBe(tp.dur); // the end of what was ready
    expect(mapTime(tp, t1, 1234)).toBe(1234);
  });

  it('matches repeated sentences by occurrence and clamps a missing one', () => {
    const twice = buildMainTrack(l, new Map([['k1', [{ play: 'ask', done: false }]]]));
    const second = twice.entries.filter((x) => x.utt.id === 'poll.k1.ask.u1')[1]!;
    const twice15 = buildMainTrack(faster(l, 1.5), new Map([['k1', [{ play: 'ask', done: false }]]]));
    const second15 = twice15.entries.filter((x) => x.utt.id === 'poll.k1.ask.u1')[1]!;
    expect(mapTime(twice, twice15, second.start + 1000)).toBeCloseTo(second15.start + 1000 / 1.5, 0);
    const lone: Track = emptyTrack();
    appendEntry(lone, say('x.u1', 1000));
    expect(mapTime(lone, t1, 500)).toBe(500);
    expect(mapTime(lone, emptyTrack(), 500)).toBe(0);
  });
});
