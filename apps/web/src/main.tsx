// apps/web — owned by WP3 (src/voice/ is owned by WP5).
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import 'lxgw-wenkai-screen-web/lxgwwenkaiscreen/result.css';
import './app.css';
import { applyPageTheme, readThemeMode } from '@lt/board-runtime';
import { App } from './App';

// v0.8: the learner's colour theme (lt.pref.theme; default: follow the system) before the first paint
applyPageTheme(readThemeMode());

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
