// apps/web — owned by WP3 (src/voice/ is owned by WP5).
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import 'lxgw-wenkai-screen-web/lxgwwenkaiscreen/result.css';
import './app.css';
import { App } from './App';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
