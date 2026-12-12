// Offline replay of a WAV file through the v0.7 uplink (tap.worklet Decimator → frames.ts step()),
// printing the gate timeline: openings (with pre_ms), closings (end / max / abort), and how much
// audio would have gone up. Nothing is played, recorded, sent or written.
//
//   node src/voice/tools/replay-uplink.mjs <file.wav> [--noise -60] [--gain 1] [--force 40,120] [--json]
//
// Run from apps/web. The TypeScript modules are loaded through Vite's SSR module loader (no server
// is started, nothing listens on a port). WAV: PCM 16-bit, any rate (not 16 kHz → the worklet's
// decimation filter), first channel. Labelled test clips: ../../fixtures/audio/*.wav.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const args = process.argv.slice(2);
const file = args.find((a) => !a.startsWith('--') && !/^-?\d/.test(a));
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : dflt;
};
if (!file) {
  console.error('usage: replay-uplink.mjs <file.wav> [--noise dBFS] [--gain x] [--force f1,f2] [--json]');
  process.exit(2);
}

const root = fileURLToPath(new URL('../../..', import.meta.url));
const vite = await createServer({
  root,
  configFile: false,
  logLevel: 'error',
  appType: 'custom',
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true, include: [] },
});
try {
  const r = await vite.ssrLoadModule('/src/voice/tools/replay.ts');
  const wav = r.readWav(readFileSync(file));
  let frames = r.toFrames(wav);
  const noise = opt('noise', null);
  const gain = Number(opt('gain', '1'));
  if (noise !== null || gain !== 1) frames = r.withNoise(frames, noise === null ? -120 : Number(noise), 1, gain);
  const force = (opt('force', '') || '').split(',').filter(Boolean).map(Number);
  const res = r.replay(frames, { force });
  const summary = {
    file,
    rate: wav.rate,
    frames: res.frames,
    ms: res.frames * 32,
    detector: res.ctx.kind,
    floor: Number(res.ctx.level.floor.toExponential(2)),
    utterances: res.utterances.map((u) => ({
      openMs: u.open * 32, why: u.why, preMs: u.preMs, closeMs: u.close === null ? null : u.close * 32,
      reason: u.reason, firstSentMs: u.sent[0] * 32, sentMs: u.sent.length * 32,
    })),
  };
  if (args.includes('--json')) console.log(JSON.stringify(summary, null, 2));
  else {
    console.log(`${file}: ${wav.rate} Hz, ${summary.ms} ms, ${res.frames} frames, floor ${summary.floor}`);
    for (const line of r.timeline(res)) console.log(line);
    for (const u of summary.utterances) {
      console.log(`utterance ${u.openMs}–${u.closeMs ?? 'open'} ms (${u.why}, ${u.reason ?? '-'}): pre_ms ${u.preMs}, audio from ${u.firstSentMs} ms, ${u.sentMs} ms sent`);
    }
  }
} finally {
  await vite.close();
}
