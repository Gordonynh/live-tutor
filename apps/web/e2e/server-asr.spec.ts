// Server speech recognition end to end in real Chrome (v0.4, docs/V04-ARCH.md §5.3): Chrome's fake
// microphone plays a fixture clip of synthetic speech, the page records it (v0.7: the always-on uplink,
// whole-utterance path because `ready` offers no stream), cuts it at the silence and sends `utter` + one
// binary WAV frame; the session service
// is played by the test (`page.routeWebSocket`) and answers `asr.final` like a mock STT model. No
// tutor process, no real recogniser, no network.
import { readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';

const QUESTION = '为什么角BED是平面角';
const ANSWER = '这是讲题服务的回答。';

/**
 * The fake microphone: WP7-A's fixture clip (fixtures/audio/ask-tingting.wav, a synthetic adult voice generated
 * locally with macOS say; 1.2 s of silence, 2.9 s of speech, 1.5 s of silence; Chrome loops it). v0.7: the
 * uplink's gate only keeps an utterance its voice detector hears as speech (sileroWorker does not take a pure
 * tone for a voice), so the old 440 Hz tone no longer stands in for a student.
 */
function fakeVoiceWav(): string {
  const file = join(tmpdir(), 'lt-e2e-fake-voice.wav');
  writeFileSync(file, readFileSync(fileURLToPath(new URL('../../../fixtures/audio/ask-tingting.wav', import.meta.url))));
  return file;
}

const WAV = fakeVoiceWav();

test.use({
  permissions: ['microphone'],
  launchOptions: {
    args: [
      '--disable-audio-output',
      '--use-fake-ui-for-media-stream',
      '--use-fake-device-for-media-stream',
      `--use-file-for-fake-audio-capture=${WAV}`,
    ],
  },
});

interface Utter {
  id: string;
  rate: number;
  ms: number;
  bytes: number;
}
interface Svc {
  utters: Utter[];
  frames: { bytes: number; riff: string; rate: number; channels: number; bits: number }[];
  asked: { text: string; via: string }[];
  greetAsr: string[];
}

async function service(page: Page, stt: string | null): Promise<Svc> {
  const svc: Svc = { utters: [], frames: [], asked: [], greetAsr: [] };
  await page.routeWebSocket(/\/ws\/session$/, (ws) => {
    const send = (msg: object): void => ws.send(JSON.stringify(msg));
    let pending: Utter | null = null;
    ws.onMessage((raw) => {
      if (typeof raw !== 'string') {
        const b = Buffer.from(raw);
        svc.frames.push({ bytes: b.length, riff: b.toString('ascii', 0, 4), rate: b.readUInt32LE(24),
                          channels: b.readUInt16LE(22), bits: b.readUInt16LE(34) });
        if (pending && b.length === pending.bytes) send({ t: 'asr.final', id: pending.id, text: QUESTION });
        else send({ t: 'error', code: 'bad_message', message: 'frame does not match utter' });
        pending = null;
        return;
      }
      const msg = JSON.parse(raw) as { t: string; text?: string; via?: string; caps?: { asr: string } } & Utter;
      if (msg.t === 'greet') {
        svc.greetAsr.push(msg.caps!.asr);
        send({ t: 'ready', session: 'e2e', asr: 'web-speech', tts: 'none', model: 'mock', ...(stt ? { stt } : {}) });
      }
      if (msg.t === 'utter') svc.utters.push((pending = msg));
      if (msg.t === 'ask') {
        svc.asked.push({ text: msg.text!, via: msg.via! });
        send({ t: 'ruling', verdict: 'commit', text: msg.text, reason: null, qa: null });
        send({ t: 'live.utt', seq: 0, utt: { id: 'qa.mock.u1', say: ANSWER, audio: null, dur: 1000, timing: 'interp', times: [], ops: [] } });
        send({ t: 'turn.end', resume: null });
      }
    });
  });
  return svc;
}

async function open(page: Page, query = ''): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`/?lesson=golden-p01&voice=session&clock=fake${query}`);
  await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true);
  return errors;
}

test('a spoken question goes to the server recogniser and comes back as the question', async ({ page }) => {
  const svc = await service(page, 'mock:whisper-1');
  const errors = await open(page);
  await expect(page.getByTestId('interrupt')).toBeEnabled();
  await page.getByTestId('interrupt').click();
  await expect.poll(() => svc.asked, { timeout: 15_000 }).toEqual([{ text: QUESTION, via: 'speech' }]);
  expect(svc.utters).toHaveLength(1);
  const [u] = svc.utters;
  expect(u!.rate).toBe(16000);
  expect(u!.ms).toBeGreaterThan(900);
  expect(u!.ms).toBeLessThan(15_000);
  expect(svc.frames).toEqual([{ bytes: u!.bytes, riff: 'RIFF', rate: 16000, channels: 1, bits: 16 }]);
  expect(u!.bytes).toBeLessThan(1_000_000);
  await expect(page.locator('.msg.me').last()).toContainText(QUESTION);
  await expect(page.locator('.msg.tutor').last()).toContainText(ANSWER);
  expect(errors).toEqual([]);
});

test('?asr=web keeps browser recognition even when the server offers one', async ({ page }) => {
  const svc = await service(page, 'mock:whisper-1');
  await open(page, '&asr=web');
  await page.getByTestId('interrupt').click();
  await expect(page.getByTestId('status')).toHaveText('在听…');
  await page.waitForTimeout(3000);
  expect(svc.utters).toEqual([]);
  expect(svc.greetAsr.every((a) => a !== 'server')).toBe(true);
});
