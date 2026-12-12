import { describe, expect, it } from 'vitest';
import { LINK_INITIAL, RETRY_MS, linkStep, linkUp, retryDelay, type LinkEvent, type LinkPhase, type LinkState } from './link';

const PHASES: LinkPhase[] = ['idle', 'dialing', 'greeted', 'ready', 'waiting', 'stopped'];
const EVENTS: LinkEvent['type'][] = ['start', 'open', 'ready', 'close', 'due', 'stop'];

/** Every phase × event: the expected next phase and actions (attempt 1 everywhere, so retry delays show). */
const TABLE: Record<LinkPhase, Record<LinkEvent['type'], [LinkPhase, string[]]>> = {
  idle: { start: ['dialing', ['dial']], open: ['idle', []], ready: ['idle', []], close: ['idle', []], due: ['idle', []], stop: ['stopped', ['hangup']] },
  dialing: { start: ['dialing', []], open: ['greeted', ['greet']], ready: ['dialing', []], close: ['waiting', ['wait:2000']], due: ['dialing', []], stop: ['stopped', ['hangup']] },
  greeted: { start: ['greeted', []], open: ['greeted', []], ready: ['ready', []], close: ['waiting', ['wait:2000']], due: ['greeted', []], stop: ['stopped', ['hangup']] },
  ready: { start: ['ready', []], open: ['ready', []], ready: ['ready', []], close: ['waiting', ['wait:2000']], due: ['ready', []], stop: ['stopped', ['hangup']] },
  waiting: { start: ['waiting', []], open: ['waiting', []], ready: ['waiting', []], close: ['waiting', []], due: ['dialing', ['dial']], stop: ['stopped', ['hangup']] },
  stopped: { start: ['dialing', ['dial']], open: ['stopped', []], ready: ['stopped', []], close: ['stopped', []], due: ['stopped', []], stop: ['stopped', []] },
};

const show = (a: { do: string; ms?: number }) => (a.do === 'wait' ? `wait:${a.ms}` : a.do);

describe('linkStep (table)', () => {
  for (const phase of PHASES) {
    for (const type of EVENTS) {
      const [next, actions] = TABLE[phase][type];
      it(`${phase} + ${type} → ${next} ${actions.join(',') || '(nothing)'}`, () => {
        const r = linkStep({ phase, attempt: 1 }, { type } as LinkEvent);
        expect(r.link.phase).toBe(next);
        expect(r.actions.map(show)).toEqual(actions);
      });
    }
  }
});

describe('linkStep (sequences)', () => {
  it('retries after 0, 2, 3, 5 s, then keeps 5 s', () => {
    let s: LinkState = linkStep(LINK_INITIAL, { type: 'start' }).link;
    const waits: number[] = [];
    for (let i = 0; i < 7; i++) {
      const closed = linkStep(s, { type: 'close' });
      waits.push((closed.actions[0] as { ms: number }).ms);
      s = linkStep(closed.link, { type: 'due' }).link;
      expect(s.phase).toBe('dialing');
    }
    expect(waits).toEqual([0, 2000, 3000, 5000, 5000, 5000, 5000]);
    expect(RETRY_MS).toEqual([0, 2000, 3000, 5000]);
  });

  it('ready resets the count; a socket that opens and drops before ready does not', () => {
    let s = linkStep(LINK_INITIAL, { type: 'start' }).link;
    s = linkStep(s, { type: 'open' }).link;
    let r = linkStep(s, { type: 'close' }); // opened, dropped before ready
    expect(r.actions).toEqual([{ do: 'wait', ms: 0 }]);
    s = linkStep(linkStep(r.link, { type: 'due' }).link, { type: 'open' }).link;
    r = linkStep(s, { type: 'close' });
    expect(r.actions).toEqual([{ do: 'wait', ms: 2000 }]); // still counting
    s = linkStep(linkStep(linkStep(r.link, { type: 'due' }).link, { type: 'open' }).link, { type: 'ready' }).link;
    expect(s).toEqual({ phase: 'ready', attempt: 0 });
    expect(linkUp(s)).toBe(true);
    expect(linkStep(s, { type: 'close' }).actions).toEqual([{ do: 'wait', ms: 0 }]);
  });

  it('retryDelay clamps its argument', () => {
    expect([-1, 0, 1, 2, 3, 4, 99].map(retryDelay)).toEqual([0, 0, 2000, 3000, 5000, 5000, 5000]);
  });

  it('only ready is up', () => {
    expect(PHASES.filter((phase) => linkUp({ phase, attempt: 0 }))).toEqual(['ready']);
  });
});
