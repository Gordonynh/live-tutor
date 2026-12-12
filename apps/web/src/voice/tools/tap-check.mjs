// Checks tap.worklet.ts in a real AudioWorklet without a microphone, a speaker or a server: bundles
// it the way the app will (`?worker&url`), loads it into a headless Chrome OfflineAudioContext at
// 48 kHz, 44.1 kHz and 16 kHz, renders 2 s of a 440 Hz tone (plus a 12 kHz tone that must be filtered
// out) and checks the frames that come back: count, 512 samples each, level.
//
//   node src/voice/tools/tap-check.mjs        (from apps/web; needs Playwright's Chrome)
//
// The bundle goes to a temporary directory that is removed afterwards. No audio is written.
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { build } from 'vite';

const tap = fileURLToPath(new URL('../uplink/tap.worklet.ts', import.meta.url));
const dir = mkdtempSync(join(tmpdir(), 'lt-tap-'));
let browser;
try {
  writeFileSync(join(dir, 'entry.js'), `import u from ${JSON.stringify(tap + '?worker&url')}; export default u;\n`);
  await build({
    root: dir, configFile: false, logLevel: 'warn',
    build: { outDir: 'out', lib: { entry: 'entry.js', formats: ['es'], fileName: 'entry' } },
  });
  const assets = join(dir, 'out', 'assets');
  const file = readdirSync(assets).find((f) => f.startsWith('tap.worklet'));
  const code = readFileSync(join(assets, file), 'utf8');
  console.log(`bundle ${file}: ${code.length} bytes`);

  browser = await chromium.launch({ channel: 'chrome', args: ['--autoplay-policy=no-user-gesture-required'] });
  const page = await browser.newPage();
  // AudioWorklet needs a secure context; serve an empty page for http://localhost from Playwright
  // itself (request interception: nothing listens on a port)
  await page.route('http://localhost/tap-check', (r) => r.fulfill({ contentType: 'text/html', body: '<!doctype html><title>tap</title>' }));
  await page.goto('http://localhost/tap-check');
  const results = await page.evaluate(async (src) => {
    const url = URL.createObjectURL(new Blob([src], { type: 'text/javascript' }));
    const out = [];
    for (const rate of [48000, 44100, 16000]) {
      for (const hz of [440, 12000]) {
        if (hz >= rate / 2) continue;
        const ctx = new OfflineAudioContext(1, rate * 2, rate);
        await ctx.audioWorklet.addModule(url);
        const node = new AudioWorkletNode(ctx, 'lt-tap', {
          numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], channelCount: 1, channelCountMode: 'explicit',
        });
        const frames = [];
        node.port.onmessage = (e) => frames.push(new Int16Array(e.data instanceof ArrayBuffer ? e.data : e.data.b));
        const osc = new OscillatorNode(ctx, { frequency: hz });
        const amp = new GainNode(ctx, { gain: 0.5 });
        const mute = new GainNode(ctx, { gain: 0 });
        osc.connect(amp).connect(node).connect(mute).connect(ctx.destination);
        osc.start();
        await ctx.startRendering();
        await new Promise((r) => setTimeout(r, 200)); // let the last port messages arrive
        let s = 0;
        let n = 0;
        for (const f of frames.slice(2)) for (const v of f) { s += (v / 32768) ** 2; n++; }
        const rms = n ? Math.sqrt(s / n) : 0;
        out.push({ rate, hz, frames: frames.length, sizes: [...new Set(frames.map((f) => f.length))], db: Math.round(20 * Math.log10(rms / (0.5 / Math.SQRT2) + 1e-12) * 10) / 10 });
      }
    }
    return out;
  }, code);
  let ok = true;
  for (const r of results) {
    const want = r.hz === 440 ? r.db > -1 && r.db < 0.5 : r.db < -40;
    const count = Math.abs(r.frames - 62) <= 1; // 2 s = 32 000 samples = 62.5 frames
    const pass = want && count && r.sizes.length === 1 && r.sizes[0] === 512;
    ok &&= pass;
    console.log(`${pass ? 'ok  ' : 'FAIL'} ${r.rate} Hz context, ${r.hz} Hz tone: ${r.frames} frames of ${r.sizes.join('/')} samples, ${r.db} dB`);
  }
  process.exitCode = ok ? 0 : 1;
} finally {
  await browser?.close();
  rmSync(dir, { recursive: true, force: true });
}
