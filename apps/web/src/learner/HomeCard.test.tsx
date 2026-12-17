// 「接着学」 (HomeCard.tsx): nothing without evidence; at most 4 rows in the order of §5.5; a recommendation opens like a
// library question and says what preparing it would cost.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Learner, LearnerOverview, Recommendation, TopicStat } from '@lt/contracts';
import { byTid, click, flush, mockFetch, question } from '../library/testkit';
import { HomeCard, homeRows } from './HomeCard';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LID = 'lr0000000000aa';
const ME: Learner = { id: LID, name: '我', default: true, created_at: 1, updated_at: 1, prefs: {} };
const t = (id: string): TopicStat => ({ topic_id: id, name: id, state: 'due', last_ts: Date.now() / 1000 - 6 * 86400 });
const rec = (id: number, ready: boolean): Recommendation => ({
  question: question(id, { label: String(id), paper_name: '期中', lesson_id: ready ? `l${id}` : null }),
  score: 1,
  reasons: ['「二面角」检查题 3 次对 1 次'],
  estimate: ready ? null : { amount: 0.3, unit: 'cny' },
});
const overview = (over: Partial<LearnerOverview> = {}): LearnerOverview => ({ counts: { evidence: 5 }, due: [t('a'), t('b'), t('c')], recent: [{ question_id: 9, ts: 1, finished: false }], ...over });

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

describe('homeRows', () => {
  it('none without evidence', () => {
    expect(homeRows(overview({ counts: { evidence: 0 } }), [rec(1, true)])).toEqual([]);
    expect(homeRows(null, [])).toEqual([]);
  });
  it('due ≤ 2, recommendations fill up to 4 with the unfinished lesson last', () => {
    const rows = homeRows(overview(), [rec(1, true), rec(2, false), rec(3, true)]);
    expect(rows.map((r) => r.kind)).toEqual(['due', 'due', 'rec', 'unfinished']);
    expect(homeRows(overview({ due: [], recent: [] }), [rec(1, true), rec(2, false), rec(3, true), rec(4, true)]).map((r) => r.kind)).toEqual(['rec', 'rec', 'rec']);
  });
});

describe('HomeCard', () => {
  it('renders the rows; a recommendation opens its session', async () => {
    const calls = mockFetch([
      ['GET', /\/overview$/, () => ({ json: overview({ due: [t('二面角')], recent: [] }) })],
      ['GET', /\/recommend\?limit=3$/, () => ({ json: [rec(17, false)] })],
      ['POST', /\/api\/library\/questions\/17\/open$/, () => ({ json: { session_id: 's00000000017', lesson_id: null } })],
    ]);
    const onSession = vi.fn();
    act(() => root.render(<HomeCard learner={ME} onLearner={() => {}} onSession={onSession} onTopics={() => {}} />));
    await flush();
    const card = byTid(host, 'home-card');
    expect(card.textContent).toContain('该复习二面角上次 6 天前');
    const row = card.querySelector('[data-question="17"]')!;
    expect(row.textContent).toContain('期中 · 第 17 题');
    expect(row.textContent).toContain('点开要先备课，约 ¥0.30');
    click(row);
    await flush();
    expect(calls.at(-1)!.method).toBe('POST');
    expect(onSession).toHaveBeenCalledWith('s00000000017');
  });
  it('nothing on a fresh install', async () => {
    mockFetch([
      ['GET', /\/overview$/, () => ({ json: { counts: {} } })],
      ['GET', /\/recommend/, () => ({ json: [] })],
    ]);
    act(() => root.render(<HomeCard learner={ME} onLearner={() => {}} onSession={() => {}} onTopics={() => {}} />));
    await flush();
    expect(host.innerHTML).toBe('');
  });
  it('applies a longer poll wait by itself and asks once about the read stanza', async () => {
    localStorage.clear();
    localStorage.setItem('lt.learner', LID);
    const adjustments = [
      { key: 'poll_wait', text: '检查题的等待时间放长到 1.5 倍', because: '近 10 次检查题 6 次没来得及作答', on: false },
      { key: 'read_first', text: '以后缺省跳过读题段', because: '近 5 节课 3 次跳过读题段', on: false },
    ];
    const calls = mockFetch([
      ['GET', /\/overview$/, () => ({ json: { counts: { evidence: 9 }, adjustments } })],
      ['GET', /\/recommend/, () => ({ json: [] })],
      ['PATCH', new RegExp(`/api/learners/${LID}$`), (body) => ({ json: { ...ME, prefs: (body as { prefs: object }).prefs } })],
    ]);
    const onLearner = vi.fn();
    act(() => root.render(<HomeCard learner={{ ...ME, prefs: { read_first: true } }} onLearner={onLearner} onSession={() => {}} onTopics={() => {}} />));
    await flush();
    const patches = () => calls.filter((c) => c.method === 'PATCH').map((c) => c.body);
    expect(patches()).toEqual([{ prefs: { read_first: true, poll_wait_scale: 1.5 } }]);
    expect(localStorage.getItem('lt.pref.pollWaitScale')).toBe('1.5');
    const ask = byTid(host, 'adjust-ask');
    expect(ask.textContent).toContain('近 5 节课 3 次跳过读题段。以后缺省跳过读题？');
    click([...ask.querySelectorAll('button')].find((b) => b.textContent === '不用')!);
    await flush();
    expect(host.querySelector('[data-testid="adjust-ask"]')).toBeNull();
    expect(localStorage.getItem('lt.learner.declined.lr0000000000aa')).toBe('read_first');
    expect(patches()).toHaveLength(1);
  });
});
