// WP13-6 (docs/V13-ARCH.md §1.3, §5.2, §9.2): the page's `routeOf` and the server's `route_of`
// (services/tutor/tutor/agentic/tools/start_lesson.py) read the same cases, fixtures/agent/route_cases.json; the
// Python side runs them in services/tutor/tests/agentic/test_tools.py.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { routeOf, type Route } from './Composer';

interface RouteCase {
  text: string;
  route: Route;
  remark: string;
}

const file = resolve(import.meta.dirname, '../../../../fixtures/agent/route_cases.json');
const { cases } = JSON.parse(readFileSync(file, 'utf8')) as { cases: RouteCase[] };

describe('routeOf agrees with fixtures/agent/route_cases.json', () => {
  it('has at least 60 cases of both routes', () => {
    expect(cases.length).toBeGreaterThanOrEqual(60);
    expect(cases.some((c) => c.route === 'lesson')).toBe(true);
    expect(cases.some((c) => c.route === 'chat')).toBe(true);
  });

  it.each(cases.map((c) => [c.remark, c.text, c.route] as const))('%s', (_remark, text, route) => {
    expect(routeOf(text)).toBe(route);
  });
});
