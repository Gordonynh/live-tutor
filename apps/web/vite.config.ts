import { createReadStream, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Connect, Plugin } from 'vite';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const repoRoot = fileURLToPath(new URL('../..', import.meta.url));
const webRoot = fileURLToPath(new URL('.', import.meta.url));
// FIX6 #3: only the golden lessons (exact tier, no polls) and their pictures are served from fixtures/;
// scripts (`.bs`, they hold the poll answers) and everything else under fixtures/ stay off the dev server
const fixturesDir = resolve(repoRoot, 'fixtures', 'golden');

// @mathjax/mathjax-newcm-font is installed next to @mathjax/src (its dependency); the board
// runtime imports a few of its dynamic font ranges statically (packages/board-runtime/src/typeset.ts).
const mathjaxSrc = dirname(createRequire(import.meta.url).resolve('@mathjax/src/package.json'));
const mathjaxFontAlias = {
  find: /^@mathjax\/mathjax-newcm-font\/js\//,
  replacement: resolve(mathjaxSrc, '../mathjax-newcm-font/mjs') + '/',
};

const MIME: Record<string, string> = {
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.mp3': 'audio/mpeg',
};

/** Serves the repo's fixtures/golden read-only under /fixtures/golden (golden lessons for `?lesson=golden-p01`). */
function fixtures(): Plugin {
  const handler: Connect.NextHandleFunction = (req, res, next) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') return next();
    let rel: string;
    try {
      rel = decodeURIComponent((req.url ?? '').split('?')[0]!);
    } catch {
      return next();
    }
    if (!rel.startsWith('/golden/')) return next();
    const file = resolve(fixturesDir, '.' + rel.slice('/golden'.length));
    const type = MIME[extname(file)];
    if (!type || !file.startsWith(fixturesDir + sep)) return next();
    try {
      const st = statSync(file);
      if (!st.isFile()) return next();
      res.writeHead(200, { 'Content-Type': type, 'Content-Length': st.size, 'Cache-Control': 'no-cache' });
      if (req.method === 'HEAD') res.end();
      else createReadStream(file).pipe(res);
    } catch {
      next();
    }
  };
  return {
    name: 'lt-fixtures',
    configureServer: (server) => void server.middlewares.use('/fixtures', handler),
    configurePreviewServer: (server) => void server.middlewares.use('/fixtures', handler),
  };
}

// web 5273; /api and /ws are proxied to the tutor service on 7860.
export default defineConfig({
  plugins: [react(), fixtures()],
  resolve: { alias: [mathjaxFontAlias] },
  server: {
    host: '127.0.0.1',
    port: 5273,
    strictPort: true,
    // FIX6 #3: the dev server may read the web app, the workspace packages and node_modules only: never data/
    // (server lessons with poll keys, salted audio names), never a lesson script (`.bs`), never secrets
    fs: {
      allow: [webRoot, resolve(repoRoot, 'packages'), resolve(repoRoot, 'node_modules')],
      deny: ['.env', '.env.*', '*.{crt,pem,key}', '**/.git/**', '**/data/**', '**/*.bs', '**/fixtures/scripts/**'],
    },
    proxy: {
      '/api': { target: 'http://127.0.0.1:7860', changeOrigin: true },
      '/ws': { target: 'ws://127.0.0.1:7860', ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
