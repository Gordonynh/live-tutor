import { lazy, Suspense } from 'react';
import { Home } from './Home';
import { LessonPage } from './LessonPage';

// WP5's speaker-echo test page lives with the voice code.
const AecTest = lazy(() => import('./voice/AecTest').then((m) => ({ default: m.AecTest })));

export function App() {
  if (location.pathname.replace(/\/$/, '') === '/aec-test') {
    return (
      <Suspense fallback={null}>
        <AecTest />
      </Suspense>
    );
  }
  const lesson = new URLSearchParams(location.search).get('lesson');
  return lesson ? <LessonPage id={lesson} /> : <Home />;
}
