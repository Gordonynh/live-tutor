// 「导学」 (WP13-9, docs/V13-ARCH.md §1.3, §7.2): the page at `/learn`. `/learn` is the atlas (my paths), `/learn?new=1`
// a new path (`&topic=<library topic id>` preselects one), `/learn?path=<id>[&s=<session>][&mode=<stage>]` one path
// with its conversation; WP13-8's hand-off card links here. Moving between them is history.pushState, back / forward
// work. Without an `answerer` model the new-path entry and the box are greyed out with the reason (§1.3).
import { useCallback, useEffect, useState } from 'react';
import { fetchAgentReady } from '../agent/api';
import { learnRouteOf, type LearnRoute } from '../agent/session';
import { Logo } from '../Logo';
import { BackLink } from '../nav';
import { Atlas } from './Atlas';
import { NewPath } from './NewPath';
import { PathPage } from './PathPage';
import '../chat/chat.css';
import './learn.css';

export function LearnApp() {
  const [route, setRoute] = useState<LearnRoute>(() => learnRouteOf(location.search));
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const c = new AbortController();
    void fetchAgentReady(c.signal).then((r) => !c.signal.aborted && setReady(r));
    return () => c.abort();
  }, []);
  useEffect(() => {
    const onPop = (): void => setRoute(learnRouteOf(location.search));
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  useEffect(() => {
    document.title = '导学 · 巧课利';
  }, []);

  const go = useCallback((href: string): void => {
    const url = new URL(href, location.href);
    if (url.pathname.replace(/\/$/, '') !== '/learn') return location.assign(href);
    if (url.pathname + url.search !== location.pathname + location.search) history.pushState(null, '', url.pathname + url.search);
    setRoute(learnRouteOf(url.search));
    document.querySelector('.ln-main')?.scrollTo?.(0, 0);
  }, []);

  return (
    <div className="learn-app" data-testid="learn-app">
      <header className="ln-top">
        <a className="brand" href="/">
          <Logo size={22} />
          巧课利 <span className="brand-en">Chalkwise</span>
        </a>
        {/* COPY-2: the way back (the page the student came from, else home) and the sidebar's entries */}
        <BackLink className="ln-backlink" />
        <nav className="ln-nav" aria-label="导航" data-testid="learn-nav">
          <a href="/">首页</a>
          <a href="/library">题库</a>
          <a
            href="/learn"
            className="on"
            aria-current="page"
            onClick={(e) => {
              e.preventDefault();
              go('/learn');
            }}
          >
            导学
          </a>
          <a href="/me">我的学习</a>
          <a href="/settings">模型设置</a>
        </nav>
      </header>
      <main className="ln-main">
        {route.view === 'atlas' && <Atlas ready={ready} onOpen={go} onNew={() => go('/learn?new=1')} />}
        {route.view === 'new' && <NewPath ready={ready} topic={route.topic} onOpen={go} onBack={() => go('/learn')} />}
        {route.view === 'path' && <PathPage key={route.pathId} pathId={route.pathId} session={route.session} mode={route.mode} ready={ready} onBack={() => go('/learn')} />}
      </main>
    </div>
  );
}
