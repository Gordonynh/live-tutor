// The search state of the library home (search.ts): URL round trip, the query, highlight ranges, money text.
import { describe, expect, it } from 'vitest';
import { readRoute, routeUrl } from './api';
import { byQuestion, capAmount, capValue, costText, filterCount, hasQuery, hlSegments, queryString, readFind, sameFind, toQuery, writeFind } from './search';

describe('the URL of a search', () => {
  it('reads known values and drops the rest', () => {
    expect(readFind('?find=二面角%20单调&subject=math&year_from=2020&year_to=2025&qtype=answer&topic=math.solid&has_figure=1&sort=paper&prep=ready&exam=新课标Ⅰ卷')).toEqual({
      find: '二面角 单调',
      subject: 'math',
      year_from: 2020,
      year_to: 2025,
      exam: '新课标Ⅰ卷',
      qtype: 'answer',
      topic: 'math.solid',
      prep: 'ready',
      has_figure: true,
      sort: 'paper',
    });
    expect(readFind('?subject=cooking&year_from=1&qtype=x&sort=zzz&by=q')).toEqual({ find: '', by: 'question' });
    expect(readFind('?mic=0&q=3')).toEqual({ find: '' });
  });
  it('writes only its own keys and keeps the rest', () => {
    const p = new URLSearchParams('mic=0&find=old&subject=bio');
    writeFind(p, { find: ' x² ', qtype: 'answer', answer_known: true });
    expect(p.toString()).toBe('mic=0&find=x%C2%B2&qtype=answer&answer_known=1');
    writeFind(p, undefined);
    expect(p.toString()).toBe('mic=0');
  });
  it('the route carries it: /library?find=…, none inside a paper', () => {
    expect(readRoute({ pathname: '/library', search: '?find=二面角&subject=math&mic=0' })).toEqual({ paper: null, question: null, find: { find: '二面角', subject: 'math' } });
    expect(readRoute({ pathname: '/library', search: '?mic=0' })).toEqual({ paper: null, question: null });
    expect(readRoute({ pathname: '/library/pp1', search: '?find=x' })).toEqual({ paper: 'pp1', question: null });
    expect(routeUrl({ paper: null, question: 4, find: { find: '二面角', subject: 'math' } }, '?mic=0&s=s1')).toBe('/library?mic=0&q=4&find=%E4%BA%8C%E9%9D%A2%E8%A7%92&subject=math');
    expect(routeUrl({ paper: 'pp1', question: null, find: { find: 'x' } }, '?find=x&mic=0')).toBe('/library/pp1?mic=0');
  });
  it('knows when there is a query and which view', () => {
    expect([hasQuery(undefined), hasQuery({ find: '' }), hasQuery({ find: ' a ' }), hasQuery({ find: '', subject: 'math' })]).toEqual([false, false, true, true]);
    expect([byQuestion({ find: '' }), byQuestion({ find: '', by: 'question' }), byQuestion({ find: 'a' })]).toEqual([false, true, true]);
    expect(filterCount({ find: 'a', subject: 'math', has_figure: true, year_from: null })).toBe(2);
    expect(sameFind({ find: 'a ' }, { find: 'a' })).toBe(true);
    expect(sameFind({ find: 'a' }, { find: 'a', subject: 'math' })).toBe(false);
  });
  it('becomes the questions query', () => {
    const q = toQuery({ find: '二面角', subject: 'math', has_figure: true, year_from: 2020 }, 'c1', 20);
    expect(q).toEqual({ limit: 20, find: '二面角', subject: 'math', has_figure: true, year_from: 2020, cursor: 'c1' });
    expect(queryString(q)).toBe('limit=20&find=%E4%BA%8C%E9%9D%A2%E8%A7%92&subject=math&year_from=2020&has_figure=true&cursor=c1');
  });
});

describe('highlight ranges', () => {
  it('cut the excerpt at the code points of the original text', () => {
    expect(hlSegments('如图，求二面角 A-BC-D', [[3, 6]])).toEqual([
      { text: '如图，', mark: false },
      { text: '求二面', mark: true },
      { text: '角 A-BC-D', mark: false },
    ]);
    // an astral character counts once
    expect(hlSegments('𝑥²=4', [[0, 2]])).toEqual([
      { text: '𝑥²', mark: true },
      { text: '=4', mark: false },
    ]);
  });
  it('overlaps merge, bad ranges are ignored, no ranges is one plain piece', () => {
    expect(hlSegments('abcdef', [[1, 3], [2, 5], [9, 12], [4, 4]]).map((s) => [s.text, s.mark])).toEqual([['a', false], ['bcde', true], ['f', false]]);
    expect(hlSegments('abc', null)).toEqual([{ text: 'abc', mark: false }]);
    expect(hlSegments('abc', [[5, 9]])).toEqual([{ text: 'abc', mark: false }]);
  });
});

describe('money', () => {
  it('yuan, or weighted tokens that are not yuan', () => {
    expect(costText({ amount: 0.9, unit: 'cny' })).toBe('¥0.90');
    expect(costText({ amount: 120, unit: 'cny' })).toBe('¥120');
    expect(costText({ amount: 100_000, unit: 'wtok' })).toBe('10.0 万 token');
    expect(costText(null)).toBe('—');
  });
  it('the cap box shows yuan or 万 token and sends yuan or tokens', () => {
    expect([capValue({ amount: 30, unit: 'cny' }), capValue({ amount: 5_000_000, unit: 'wtok' })]).toEqual([30, 500]);
    expect([capAmount(50, 'cny'), capAmount(500, 'wtok')]).toEqual([50, 5_000_000]);
  });
});
