import { createReadStream, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, extname, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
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

// --- /voice-models/ (WP7-B, docs/V05-ARCH.md §6.2, §6.8) -----------------------------------------
// The Silero model and the onnxruntime-web wasm come only out of node_modules, verified against the
// SHA-256 pins in scripts/fetch-voice-models.mjs. Dev: served from there by name (an allow-list of
// three names, outside Vite's fs serving, so the fs.allow / fs.deny hardening above is untouched).
// Build: emitted into dist/voice-models/ next to manifest.json.
interface VoiceFile {
  name: string;
  path: string;
  bytes: number;
  sha256: string;
}
interface VoiceModelsApi {
  resolveVoiceModels(): VoiceFile[];
  voiceManifest(files: VoiceFile[]): unknown;
  MANIFEST_NAME: string;
}
const voiceScript = pathToFileURL(resolve(repoRoot, 'scripts', 'fetch-voice-models.mjs')).href;

export function voiceModels(): Plugin {
  let ready: Promise<{ api: VoiceModelsApi; files: VoiceFile[] }> | null = null;
  const load = () =>
    (ready ??= (import(/* @vite-ignore */ voiceScript) as Promise<VoiceModelsApi>).then((api) => ({
      api,
      files: api.resolveVoiceModels(),
    })));
  const handler: Connect.NextHandleFunction = (req, res, next) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') return next();
    const name = (req.url ?? '').split('?')[0]!.replace(/^\//, '');
    if (!/^[\w.-]+$/.test(name)) return next();
    load().then(
      ({ api, files }) => {
        if (name === api.MANIFEST_NAME) {
          const body = JSON.stringify(api.voiceManifest(files));
          res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-cache' });
          return void res.end(req.method === 'HEAD' ? undefined : body);
        }
        const f = files.find((x) => x.name === name);
        if (!f) return next();
        res.writeHead(200, {
          'Content-Type': name.endsWith('.wasm') ? 'application/wasm' : 'application/octet-stream',
          'Content-Length': f.bytes,
          'Cache-Control': 'no-cache',
        });
        if (req.method === 'HEAD') res.end();
        else createReadStream(f.path).pipe(res);
      },
      (err: unknown) => {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(String(err));
      },
    );
  };
  return {
    name: 'lt-voice-models',
    configureServer: (server) => void server.middlewares.use('/voice-models', handler),
    async generateBundle() {
      const { api, files } = await load();
      for (const f of files) this.emitFile({ type: 'asset', fileName: `voice-models/${f.name}`, source: readFileSync(f.path) });
      this.emitFile({ type: 'asset', fileName: `voice-models/${api.MANIFEST_NAME}`, source: JSON.stringify(api.voiceManifest(files), null, 2) + '\n' });
    },
  };
}

// onnxruntime-web's bundle points at its wasm with new URL(..., import.meta.url), so the worker build
// would emit a second 14.8 MB copy under assets/. The worker hands ORT the bytes itself (wasmBinary,
// from /voice-models/ and Cache Storage); this aims that default at the same copy instead.
export function ortWasmUrl(): Plugin {
  return {
    name: 'lt-ort-wasm-url',
    enforce: 'pre',
    transform(code, id) {
      if (!/onnxruntime-web[\\/]dist[\\/]ort\.wasm\.bundle\.min\.mjs/.test(id)) return null;
      const out = code.replaceAll(
        'new URL("ort-wasm-simd-threaded.wasm",import.meta.url)',
        'new URL("/voice-models/ort-wasm-simd-threaded.wasm",self.location.href)',
      );
      return out === code ? null : { code: out, map: null };
    },
  };
}

// --- Content-Security-Policy (WP7-B): onnxruntime-web compiles wasm, so script-src needs 'wasm-unsafe-eval'.
// The built page carries it as a <meta> and `vite preview` sends it as a header (enforced). The dev
// server sends it Report-Only (plus 'unsafe-inline' for the React refresh preamble and the HMR socket):
// violations show in the console but never break a dev or e2e run.
export function contentSecurityPolicy(dev: boolean): string {
  const d: Record<string, string[]> = {
    'default-src': ["'self'"],
    'script-src': ["'self'", "'wasm-unsafe-eval'"],
    'worker-src': ["'self'"],
    'style-src': ["'self'", "'unsafe-inline'"],
    'img-src': ["'self'", 'data:', 'blob:'],
    'font-src': ["'self'", 'data:'],
    'media-src': ["'self'", 'data:', 'blob:'],
    'connect-src': ["'self'", 'data:', 'blob:'],
    'object-src': ["'none'"],
    'base-uri': ["'self'"],
  };
  if (dev) {
    d['script-src']!.push("'unsafe-inline'");
    d['connect-src']!.push('ws://127.0.0.1:5273', 'ws://localhost:5273');
  }
  return Object.entries(d)
    .map(([k, v]) => `${k} ${v.join(' ')}`)
    .join('; ');
}

function csp(): Plugin {
  const header =
    (name: string, value: string): Connect.NextHandleFunction =>
    (_req, res, next) => {
      res.setHeader(name, value);
      next();
    };
  return {
    name: 'lt-csp',
    configureServer: (server) =>
      void server.middlewares.use(header('Content-Security-Policy-Report-Only', contentSecurityPolicy(true))),
    configurePreviewServer: (server) =>
      void server.middlewares.use(header('Content-Security-Policy', contentSecurityPolicy(false))),
    transformIndexHtml: {
      order: 'post',
      handler: (_html, ctx) =>
        ctx.server
          ? []
          : [{ tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: contentSecurityPolicy(false) }, injectTo: 'head-prepend' }],
    },
  };
}

// web 5273; /api and /ws are proxied to the tutor service on 7860. A second, separate stack (e2e on its own data
// directory) sets LT_WEB_PORT and LT_TUTOR_URL (docs/DEVELOPMENT.md).
const tutorUrl = (process.env.LT_TUTOR_URL ?? 'http://127.0.0.1:7860').replace(/\/$/, '');
export default defineConfig({
  plugins: [react(), csp(), fixtures(), voiceModels()],
  // the Silero worker imports onnxruntime-web on demand: code-splitting inside a worker needs ES format
  worker: { format: 'es', plugins: () => [ortWasmUrl()] },
  // the dep scanner does not follow `new Worker(new URL(...))`: without this the first Silero load in
  // dev would optimise onnxruntime-web on the fly and reload the page
  optimizeDeps: { include: ['onnxruntime-web/wasm'] },
  resolve: { alias: [mathjaxFontAlias] },
  server: {
    host: '127.0.0.1',
    port: Number(process.env.LT_WEB_PORT ?? 5273),
    strictPort: true,
    // FIX6 #3: the dev server may read the web app, the workspace packages and node_modules only: never data/
    // (server lessons with poll keys, salted audio names), never a lesson script (`.bs`), never secrets
    fs: {
      allow: [webRoot, resolve(repoRoot, 'packages'), resolve(repoRoot, 'node_modules')],
      deny: ['.env', '.env.*', '*.{crt,pem,key}', '**/.git/**', '**/data/**', '**/*.bs', '**/fixtures/scripts/**'],
    },
    proxy: {
      '/api': { target: tutorUrl, changeOrigin: true },
      '/ws': { target: tutorUrl.replace(/^http/, 'ws'), ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    // the uplink test clips are generated locally (macOS say), not committed: fixtures/audio/README.md
    globalSetup: ['./test/ensureAudio.ts'],
  },
});
