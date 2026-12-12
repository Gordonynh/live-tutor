#!/usr/bin/env node
// Voice model files for the page's neural VAD (docs/V05-ARCH.md §6.2, §6.8): the Silero v5 model
// shipped inside the npm package @ricky0123/vad-web (MIT) and the onnxruntime-web wasm (MIT), both
// already installed in apps/web/node_modules. Nothing is downloaded: the files are only copied out
// of node_modules and checked against the SHA-256 pinned below, plus a manifest.json that the page's
// loader (apps/web/src/voice/uplink/silero.ts) reads for sizes and digests (its cache keys).
//
//   node scripts/fetch-voice-models.mjs [out dir]     # default apps/web/dist/voice-models
//   node scripts/fetch-voice-models.mjs --check       # only verify the installed files
//
// apps/web/vite.config.ts imports `resolveVoiceModels` / `voiceManifest`: the dev server serves the
// files from node_modules under /voice-models/, `vite build` emits them into dist/voice-models/.
// After upgrading either package, run --check and update the pins (the digest is printed).
import { createHash } from 'node:crypto';
import { copyFileSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const WEB = join(REPO, 'apps', 'web');

/** name served under /voice-models/ → package file and pinned SHA-256 */
export const VOICE_MODELS = [
  {
    name: 'silero_vad_v5.onnx',
    from: '@ricky0123/vad-web/dist/silero_vad_v5.onnx',
    pkg: '@ricky0123/vad-web',
    licence: 'MIT (model: Silero VAD, MIT)',
    sha256: '2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f',
  },
  {
    name: 'ort-wasm-simd-threaded.wasm',
    from: 'onnxruntime-web/ort-wasm-simd-threaded.wasm',
    pkg: 'onnxruntime-web',
    licence: 'MIT',
    sha256: '4b884c203b0fa48d057be3332c65513ff85aa3c5bddd6946acc0fab7ecda001d',
  },
];

export const MANIFEST_NAME = 'manifest.json';

/**
 * Locate and verify the files. Returns [{name, path, bytes, sha256}]; throws when a file is
 * missing or its digest differs from the pin.
 */
export function resolveVoiceModels(webDir = WEB) {
  const require = createRequire(join(webDir, 'package.json'));
  return VOICE_MODELS.map((m) => {
    let path;
    try {
      path = require.resolve(m.from);
    } catch {
      throw new Error(`voice model ${m.name}: ${m.from} not found; run pnpm install (China mirror) in apps/web`);
    }
    const data = readFileSync(path);
    const sha256 = createHash('sha256').update(data).digest('hex');
    if (sha256 !== m.sha256) {
      throw new Error(
        `voice model ${m.name}: SHA-256 ${sha256} does not match the pin ${m.sha256} ` +
          `(${m.pkg} upgraded? check the file, then update VOICE_MODELS in scripts/fetch-voice-models.mjs)`,
      );
    }
    return { name: m.name, path, bytes: statSync(path).size, sha256 };
  });
}

/** manifest.json content for resolved files */
export function voiceManifest(files) {
  return { files: Object.fromEntries(files.map((f) => [f.name, { bytes: f.bytes, sha256: f.sha256 }])) };
}

/** Copy the verified files and manifest.json into `outDir`. */
export function copyVoiceModels(outDir, webDir = WEB) {
  const files = resolveVoiceModels(webDir);
  mkdirSync(outDir, { recursive: true });
  for (const f of files) copyFileSync(f.path, join(outDir, f.name));
  writeFileSync(join(outDir, MANIFEST_NAME), JSON.stringify(voiceManifest(files), null, 2) + '\n');
  return files;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const arg = process.argv[2];
  try {
    if (arg === '--check') {
      for (const f of resolveVoiceModels()) console.log(`ok ${f.name} ${f.bytes} bytes ${f.sha256}`);
    } else {
      const out = resolve(arg ?? join(WEB, 'dist', 'voice-models'));
      for (const f of copyVoiceModels(out)) console.log(`copied ${f.name} (${f.bytes} bytes) → ${out}`);
    }
  } catch (e) {
    console.error(String(e instanceof Error ? e.message : e));
    process.exit(1);
  }
}
