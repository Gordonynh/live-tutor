// @vitest-environment node
// /voice-models/: scripts/fetch-voice-models.mjs (copy from node_modules, SHA-256 pins, manifest) and
// the vite.config.ts plugins that serve / emit the files and set the Content-Security-Policy.
import { mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import config, { contentSecurityPolicy, voiceModels } from '../../../vite.config';
import { MANIFEST_FILE, MODEL_FILE, WASM_FILE, type VoiceManifest } from './silero';

const REPO = resolve(__dirname, '../../../../..');

interface VoiceFile {
  name: string;
  path: string;
  bytes: number;
  sha256: string;
}
interface Script {
  VOICE_MODELS: { name: string; sha256: string }[];
  MANIFEST_NAME: string;
  resolveVoiceModels(): VoiceFile[];
  voiceManifest(files: VoiceFile[]): VoiceManifest;
  copyVoiceModels(out: string): VoiceFile[];
}
const script = (): Promise<Script> => import(/* @vite-ignore */ pathToFileURL(join(REPO, 'scripts', 'fetch-voice-models.mjs')).href);

describe('scripts/fetch-voice-models.mjs', () => {
  it('finds the two files in node_modules and they match the pinned SHA-256', async () => {
    const s = await script();
    const files = s.resolveVoiceModels();
    expect(files.map((f) => f.name)).toEqual([MODEL_FILE, WASM_FILE]);
    for (const f of files) {
      expect(f.path).toContain('node_modules');
      expect(f.sha256).toBe(s.VOICE_MODELS.find((m) => m.name === f.name)!.sha256);
    }
    expect(files[0]!.bytes).toBe(2327524); // Silero v5, ~2.3 MB
    expect(s.MANIFEST_NAME).toBe(MANIFEST_FILE);
  });

  it('copies the files and a manifest the page loader understands', async () => {
    const s = await script();
    const out = mkdtempSync(join(tmpdir(), 'lt-voice-models-'));
    try {
      s.copyVoiceModels(out);
      expect(readdirSync(out).sort()).toEqual([MANIFEST_FILE, MODEL_FILE, WASM_FILE].sort());
      const m = JSON.parse(readFileSync(join(out, MANIFEST_FILE), 'utf8')) as VoiceManifest;
      expect(Object.keys(m.files).sort()).toEqual([MODEL_FILE, WASM_FILE].sort());
      expect(m.files[MODEL_FILE]!.bytes).toBe(readFileSync(join(out, MODEL_FILE)).length);
    } finally {
      rmSync(out, { recursive: true, force: true });
    }
  });
});

type Handler = (req: { method: string; url: string }, res: FakeRes, next: () => void) => void;

class FakeRes {
  status = 0;
  headers: Record<string, unknown> = {};
  body: Buffer[] = [];
  done: Promise<void>;
  private finish!: () => void;
  constructor() {
    this.done = new Promise((r) => (this.finish = r));
  }
  writeHead(status: number, headers: Record<string, unknown>) {
    this.status = status;
    this.headers = headers;
  }
  setHeader(k: string, v: unknown) {
    this.headers[k] = v;
  }
  // stream.pipe() target
  write(chunk: Buffer) {
    this.body.push(Buffer.from(chunk));
    return true;
  }
  end(chunk?: string | Buffer) {
    if (chunk) this.body.push(Buffer.from(chunk));
    this.finish();
  }
  on() {
    return this;
  }
  once() {
    return this;
  }
  emit() {
    return true;
  }
  removeListener() {
    return this;
  }
}

function devHandler(): Handler {
  let mounted: { path: string; fn: Handler } | null = null;
  const plugin = voiceModels();
  (plugin.configureServer as (s: unknown) => void)({ middlewares: { use: (path: string, fn: Handler) => (mounted = { path, fn }) } });
  expect(mounted!.path).toBe('/voice-models');
  return mounted!.fn;
}

async function get(h: Handler, url: string, method = 'GET') {
  const res = new FakeRes();
  let nexted = false;
  h({ method, url }, res, () => {
    nexted = true;
    res.end();
  });
  await res.done;
  return { res, nexted, body: Buffer.concat(res.body) };
}

describe('vite.config.ts: /voice-models/ in dev', () => {
  it('serves the manifest and the two files by name, from node_modules', async () => {
    const h = devHandler();
    const m = await get(h, `/${MANIFEST_FILE}`);
    expect(m.res.status).toBe(200);
    const manifest = JSON.parse(m.body.toString()) as VoiceManifest;
    expect(manifest.files[MODEL_FILE]!.bytes).toBe(2327524);
    const model = await get(h, `/${MODEL_FILE}?v=1`);
    expect(model.res.headers['Content-Type']).toBe('application/octet-stream');
    expect(model.body.length).toBe(2327524);
    const wasm = await get(h, `/${WASM_FILE}`, 'HEAD');
    expect(wasm.res.headers).toMatchObject({ 'Content-Type': 'application/wasm', 'Content-Length': manifest.files[WASM_FILE]!.bytes });
    expect(wasm.body.length).toBe(0);
  });

  it('anything else falls through (no other file under node_modules, no path tricks)', async () => {
    const h = devHandler();
    for (const url of ['/package.json', '/../package.json', '/%2e%2e/vite.config.ts', '/sub/silero_vad_v5.onnx', '/silero_vad_legacy.onnx']) {
      expect((await get(h, url)).nexted, url).toBe(true);
    }
    expect((await get(h, `/${MODEL_FILE}`, 'POST')).nexted).toBe(true);
  });
});

describe('vite.config.ts: build and security', () => {
  it('vite build emits voice-models/ with the files and the manifest', async () => {
    const emitted: { fileName: string; source: Uint8Array | string }[] = [];
    const plugin = voiceModels();
    await (plugin.generateBundle as (this: unknown) => Promise<void>).call({ emitFile: (f: { fileName: string; source: Uint8Array | string }) => emitted.push(f) });
    expect(emitted.map((f) => f.fileName).sort()).toEqual([`voice-models/${MANIFEST_FILE}`, `voice-models/${MODEL_FILE}`, `voice-models/${WASM_FILE}`].sort());
    const model = emitted.find((f) => f.fileName.endsWith(MODEL_FILE))!;
    expect((model.source as Uint8Array).length).toBe(2327524);
  });

  it("CSP: 'wasm-unsafe-eval' in script-src, no inline script outside dev, no eval", () => {
    const prod = contentSecurityPolicy(false);
    const script = prod.split('; ').find((d) => d.startsWith('script-src '))!;
    expect(script).toContain("'wasm-unsafe-eval'");
    expect(script).not.toContain("'unsafe-inline'");
    expect(prod).not.toContain("'unsafe-eval'");
    expect(prod).toContain("worker-src 'self'");
    expect(prod).toContain("object-src 'none'");
    const dev = contentSecurityPolicy(true);
    expect(dev).toContain("'unsafe-inline'");
    expect(dev).toContain('ws://127.0.0.1:5273');
  });

  it('keeps the FIX6 dev-server fs hardening and builds the worker as an ES module', () => {
    const c = config as unknown as {
      server: { fs: { allow: string[]; deny: string[] } };
      worker: { format: string };
      plugins: { name: string }[];
    };
    expect(c.server.fs.allow).toHaveLength(3);
    expect(c.server.fs.allow.some((p) => p.endsWith('data'))).toBe(false);
    expect(c.server.fs.deny).toEqual(expect.arrayContaining(['.env', '**/data/**', '**/*.bs', '**/fixtures/scripts/**']));
    expect(c.worker.format).toBe('es');
    expect(c.plugins.flat().map((p) => p.name)).toEqual(expect.arrayContaining(['lt-fixtures', 'lt-voice-models', 'lt-csp']));
  });
});
