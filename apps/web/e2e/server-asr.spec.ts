// Server speech recognition end to end in real Chrome (v0.4, docs/V04-ARCH.md §5.3): Chrome's fake
// microphone plays a generated tone (1.2 s "speech", then silence), the page records it with the
// AudioWorklet, cuts it at the silence and sends `utter` + one binary WAV frame; the session service
// is played by the test (`page.routeWebSocket`) and answers `asr.final` like a mock STT model. No
// tutor process, no real recogniser, no network.
import { writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

const QUESTION = '为什么角BED是平面角';
const ANSWER = '这是讲题服务的回答。';

/** 16-bit mono WAV: 0.5 s silence, 1.2 s of a 440 Hz tone, 2.5 s silence (Chrome loops it). */
function fakeVoiceWav(): string {
  const rate = 16000;
  const parts: [number, number][] = [[0.5, 0], [1.2, 0.4], [2.5, 0]];
  const n = parts.reduce((s, [sec]) => s + Math.round(sec * rate), 0);
  const buf = Buffer.alloc(44 + n * 2);
  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + n * 2, 4);
  buf.write('WAVEfmt ', 8);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28);
  buf.writeUInt16LE(2, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(n * 2, 40);
  let i = 0;
  for (const [sec, amp] of parts) {
    for (let k = 0; k < Math.round(sec * rate); k++, i++) {
      buf.writeInt16LE(Math.round(amp * 32767 * Math.sin((2 * Math.PI * 440 * k) / rate)), 44 + i * 2);
    }
  }
  const file = join(tmpdir(), 'lt-e2e-fake-voice.wav');
  writeFileSync(file, buf);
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
