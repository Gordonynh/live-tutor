// End-to-end smoke test of VoiceClient in a real Chrome against a real session server, without a
// human: a WAV file is the microphone (nothing is played aloud, the real microphone is not used).
//
//   node src/voice/tools/session-smoke.mjs <mic.wav (48 kHz mono)> [page base url] [ws url] [lesson id]
//
// The WAV should be the lesson's own first sentence (b1.u1), so the server must rule it an echo.
// Chrome's speech recognition sends the microphone audio (here: the WAV) to Google's service.
//
// Needs a Vite dev server and a session server, e.g.
//   scripts/py python -m tutor.voice --lesson fixtures/golden/p01.lesson.json --port 7899
import { chromium } from '@playwright/test';

const [wav, base = 'http://127.0.0.1:5273', ws = 'ws://127.0.0.1:7860/ws/session', lesson = 'p01'] = process.argv.slice(2);
if (!wav) throw new Error('usage: session-smoke.mjs <mic.wav> [page base url] [ws url] [lesson id]');

const browser = await chromium.launch({
  channel: 'chrome',
  args: [
    '--use-fake-ui-for-media-stream',
    '--use-fake-device-for-media-stream',
    `--use-file-for-fake-audio-capture=${wav}`,
    '--disable-audio-output',
  ],
});
try {
  const page = await browser.newPage();
  page.on('pageerror', (e) => console.error('pageerror:', e.message));
  await page.goto(`${base}/src/voice/aec-test.html`);
  const result = await page.evaluate(
    async ({ ws, lesson }) => {
      const { VoiceClient } = await import('/src/voice/index.ts');
      const client = new VoiceClient({ url: ws, vad: true }); // voice interruption is opt-in
      const log = [];
      const waitFor = (type, ms = 15000) =>
        new Promise((resolve, reject) => {
          const timer = setTimeout(() => (off(), reject(new Error(`no ${type} event; got ${log.join(' ')}`))), ms);
          const off = client.on((e) => e.type === type && (clearTimeout(timer), off(), resolve(e)));
        });
      let heard = '';
      client.on((e) => {
        if (e.type === 'caption') heard = e.text;
        else log.push(e.type === 'phase' ? `[${e.phase}]` : e.type === 'resume' ? `resume:${e.reason}` : e.type);
      });
      const ready = waitFor('ready');
      await client.start(lesson);
      const { asr, model } = await ready;
      client.setPosition({ stanza: 'b1', utt: 'b1.u1', ms: 1200, state: 'playing' });

      // 1. the fake microphone is speaking: voice must dip and then pause playback
      await waitFor('pause');
      // 2. what was heard is the sentence being played (or nothing, without a recognition service):
      //    the lesson resumes
      const resumed = await waitFor('resume', 30000);
      // 3. a typed question is answered by the server
      const live = waitFor('live');
      const end = waitFor('turn.end');
      client.ask('为什么角BED是平面角');
      const answer = (await live).utt.say;
      const resume = (await end).resume;
      const caps = client.caps;
      client.stop();
      return { caps, asr, model, heard, resumed: resumed.reason, answer, resume, log: log.join(' ') };
    },
    { ws, lesson },
  );
  console.log(JSON.stringify(result, null, 2));
} finally {
  await browser.close();
}
