// Smoke test of the browser voice path without a human: Chrome gets a WAV file as its
// microphone, opens the AEC test page and we read the counters. Checks that the VAD assets load
// and that speech triggers (and silence does not). Nothing is played aloud, the real microphone
// is not used.
//
//   node src/voice/tools/vad-smoke.mjs <mic.wav (48 kHz mono)> [base url] [extra query]
//
// Needs a Vite dev server (default http://127.0.0.1:5273).
import { chromium } from '@playwright/test';

const [wav, base = 'http://127.0.0.1:5273', extra = ''] = process.argv.slice(2);
if (!wav) throw new Error('usage: vad-smoke.mjs <mic.wav> [base url] [extra query]');

const browser = await chromium.launch({
  channel: 'chrome',
  args: [
    '--use-fake-ui-for-media-stream',
    '--use-fake-device-for-media-stream',
    `--use-file-for-fake-audio-capture=${wav}`,
    '--disable-audio-output', // a null sink that still pulls audio, so AudioContext runs headless
    '--autoplay-policy=no-user-gesture-required',
  ],
});
try {
  const page = await browser.newPage();
  const logs = [];
  page.on('console', (m) => logs.push(`${m.type()}: ${m.text()}`));
  page.on('pageerror', (e) => logs.push(`pageerror: ${e.message}`));
  page.on('response', (r) => r.status() >= 400 && logs.push(`error: HTTP ${r.status()} ${r.url()}`));
  await page.goto(`${base}/src/voice/aec-test.html?quiet=8&cues=1&gap=2${extra}`);
  await page.getByRole('button', { name: '开始测试' }).click();
  await page.getByTestId('report').waitFor({ timeout: 40_000 }).catch(async (e) => {
    console.error('stage:', await page.getByTestId('stage').innerText(), '\n' + logs.join('\n'));
    throw e;
  });
  const cell = (label) => page.getByTestId(label).innerText();
  const result = {
    onsets: Number(await cell('第一步：压低次数')),
    confirmed: Number(await cell('第一步：误触发（会暂停）')),
    vad: /VAD：(\w+)/.exec(await page.getByTestId('report').inputValue())?.[1],
    warnings: logs.filter((l) => /^(warning|error|pageerror)/.test(l)),
  };
  console.log(JSON.stringify(result, null, 2));
} finally {
  await browser.close();
}
