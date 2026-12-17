import { lazy, Suspense } from 'react';
import { ChatApp } from './chat/ChatApp';
import { LessonPage } from './LessonPage';
import { installLearnerHeader } from './learner/api';

// v1.0 (docs/V10-ARCH.md §3.3): every same-origin /api request names the page's learner (`X-Learner`)
installLearnerHeader();

// WP5's speaker-echo test page lives with the voice code.
const AecTest = lazy(() => import('./voice/AecTest').then((m) => ({ default: m.AecTest })));
// v0.4 model settings (docs/V04-ARCH.md §6.2)
// v1.3 guided learning (docs/V13-ARCH.md §1.3, WP13-9): `/learn` (the atlas, a new path, one path)
const LearnApp = lazy(() => import('./learn/LearnApp').then((m) => ({ default: m.LearnApp })));
const SettingsPage = lazy(() => import('./settings/SettingsPage').then((m) => ({ default: m.SettingsPage })));
// 「录一句试试」 on the settings page: one question recorded like the session recogniser does it
const recordOnce = (signal: AbortSignal) => import('./voice/capture').then((m) => m.recordOnce(signal));

export function App() {
  const path = location.pathname.replace(/\/$/, '');
  if (path === '/settings') {
    return (
      <Suspense fallback={null}>
        <SettingsPage record={recordOnce} />
      </Suspense>
    );
  }
  if (path === '/learn') {
    return (
      <Suspense fallback={null}>
        <LearnApp />
      </Suspense>
    );
  }
  if (path === '/aec-test') {
    return (
      <Suspense fallback={null}>
        <AecTest />
      </Suspense>
    );
  }
  // v0.9: the question library is a view of the chat shell (`/library`, `/library/<paper id>`, docs/V09-ARCH.md §7.1)
  if (path === '/library' || path.startsWith('/library/')) return <ChatApp />;
  // v1.0: 「我的学习」 is a view of the chat shell too (docs/V10-ARCH.md §5.5)
  if (path === '/me') return <ChatApp />;
  const lesson = new URLSearchParams(location.search).get('lesson');
  // the chat client (docs/handoff/CHAT.md); `?lesson=<id>` stays the standalone lesson page
  return lesson ? <LessonPage id={lesson} /> : <ChatApp />;
}
