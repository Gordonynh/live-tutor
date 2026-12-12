// v0.7 acceptance 6 in real Chrome against the real tutor and the protocol mock (docs/V05-ARCH.md §9.3):
// the page streams the student's voice (`utter.open` → PCM frames → `utter.close`), the tutor feeds it to
// the OpenAI-compatible realtime transcription session of the mock (`WS /openai/v1/realtime`), and
//
//   1. the page shows `asr.partial` as a caption before `asr.final`, then asks with `ask{via:"speech"}`;
//   2. with an error frame injected into the realtime stream, the tutor falls back to whole-utterance
//      recognition (the mock's `/audio/transcriptions`) with one `notice{stt_degraded}`, and the question
//      still goes up as speech.
//
// Needs `pnpm dev` (5273 / 7860 / 7862), the mock (`scripts/py python -m tutor.testing.provider_mock --port
// 7871 --scenario cube,series`) and the tutor lesson p03-poll (`scripts/py tutor-prep p03-poll --tts silent`).
// The test adds one connection to the mock (key lt-mock-key, never a real key) bound to the `stt` role and
// removes both again. The microphone is Chrome's fake device playing WP7-A's fixture clip (synthetic adult
// voice generated locally with macOS say), padded with silence in the OS temp directory; headphone mode and
// `vad=1` so the voice interrupts by itself. LT_E2E_MOCK_URL / LT_E2E_MOCK_FROM_TUTOR as in v04-flow.spec.ts.
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type APIRequestContext, type Page, type PlaywrightWorkerArgs } from '@playwright/test';

const MOCK = (process.env.LT_E2E_MOCK_URL ?? 'http://127.0.0.1:7871').replace(/\/$/, '');
const MOCK_FOR_TUTOR = (process.env.LT_E2E_MOCK_FROM_TUTOR ?? MOCK).replace(/\/$/, '');
const KEY = 'lt-mock-key';
const LESSON = process.env.LT_E2E_POLL_LESSON ?? 'p03-poll';
const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const SAID = '老师，为什么二面角是这个角？';
// server-VAD segments of the mock: (ms of audio received, text); the final commit transcribes the rest
const SEGMENTS: [number, string][] = [[900, '老师，'], [2100, '为什么二面角']];

/** ask-tingting.wav with `lead` s of silence before and `tail` s after, as a 16-bit mono WAV in the temp dir. */
function padded(lead: number, tail: number): string | null {
  const src = join(ROOT, 'fixtures/audio/ask-tingting.wav');
  if (!existsSync(src)) return null;
  const b = readFileSync(src);
  let rate = 16000;
  let pcm: Buffer | null = null;
  for (let at = 12; at + 8 <= b.length; ) {
    const id = b.toString('ascii', at, at + 4);
    const size = b.readUInt32LE(at + 4);
    if (id === 'fmt ') rate = b.readUInt32LE(at + 12);
    if (id === 'data') pcm = b.subarray(at + 8, at + 8 + size);
    at += 8 + size + (size & 1);
  }
  if (!pcm) return null;
  const data = Buffer.concat([Buffer.alloc(Math.round(lead * rate) * 2), pcm, Buffer.alloc(Math.round(tail * rate) * 2)]);
  const head = Buffer.alloc(44);
  head.write('RIFF', 0);
  head.writeUInt32LE(36 + data.length, 4);
  head.write('WAVEfmt ', 8);
  head.writeUInt32LE(16, 16);
  head.writeUInt16LE(1, 20);
  head.writeUInt16LE(1, 22);
  head.writeUInt32LE(rate, 24);
  head.writeUInt32LE(rate * 2, 28);
  head.writeUInt16LE(2, 32);
  head.writeUInt16LE(16, 34);
  head.write('data', 36);
  head.writeUInt32LE(data.length, 40);
  const file = join(tmpdir(), 'lt-e2e-v07-stream.wav');
  writeFileSync(file, Buffer.concat([head, data]));
  return file;
}
const WAV = padded(3, 4);

interface Msg {
  t: string;
  [k: string]: unknown;
}
interface Wire {
  up: Msg[];
  down: Msg[];
  binary: number;
}

/** Records the session socket's JSON frames both ways (the page talks to the real tutor here). */
function wire(page: Page): Wire {
  const w: Wire = { up: [], down: [], binary: 0 };
  page.on('websocket', (ws) => {
    if (!ws.url().endsWith('/ws/session')) return;
    ws.on('framesent', (f) => {
      if (typeof f.payload === 'string') w.up.push(JSON.parse(f.payload) as Msg);
      else w.binary++;
    });
    ws.on('framereceived', (f) => {
      if (typeof f.payload === 'string') w.down.push(JSON.parse(f.payload) as Msg);
    });
  });
  return w;
}

async function rt(request: APIRequestContext, body: object): Promise<void> {
  expect((await request.post(`${MOCK}/_mock/rt`, { data: body })).ok()).toBe(true);
}

async function withMic(pw: PlaywrightWorkerArgs['playwright'], baseURL: string | undefined, fn: (page: Page) => Promise<void>): Promise<void> {
  const b = await pw.chromium.launch({
    channel: 'chrome',
    args: ['--disable-audio-output', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${WAV}`],
  });
  try {
    const ctx = await b.newContext({ baseURL, permissions: ['microphone'], viewport: { width: 1440, height: 900 } });
    const page = await ctx.newPage();
    // headphone mode (§6.4 item 7): an output device named so
    await page.addInitScript(() => {
      const md = navigator.mediaDevices;
      const real = md.enumerateDevices.bind(md);
      md.enumerateDevices = async () => {
        const list = await real().catch(() => [] as MediaDeviceInfo[]);
        const fake = { deviceId: 'e2e-headphones', groupId: 'e2e', kind: 'audiooutput', label: 'Headphones (e2e)', toJSON: () => ({}) } as MediaDeviceInfo;
        return [...list.filter((d) => d.kind !== 'audiooutput'), fake];
      };
      // every caption the page shows, in order (the partial is replaced within milliseconds by the final)
      const w = window as unknown as { __heard: string[] };
      w.__heard = [];
      new MutationObserver(() => {
        const t = document.querySelector('[data-testid="heard"]')?.textContent ?? '';
        if (t && w.__heard[w.__heard.length - 1] !== t) w.__heard.push(t);
      }).observe(document, { subtree: true, childList: true, characterData: true });
    });
    await fn(page);
  } finally {
    await b.close();
  }
}

test.describe('streaming recognition through the tutor (acceptance 6)', () => {
  const made: string[] = [];
  let errors: string[] = [];

  test.beforeEach(async ({ request }) => {
    const api = await request.get('/api/settings/providers').then((r) => r.status(), () => 0);
    const mock = await request.get(`${MOCK}/_mock/info`).then((r) => r.ok(), () => false);
    const lesson = await request.get(`/api/lessons/${LESSON}`).then(async (r) => (r.ok() ? ((await r.json()) as { status: string }).status : null), () => null);
    test.skip(api !== 200 || !mock || lesson !== 'ready' || !WAV, `needs the tutor (settings API → ${api || 'no answer'}), the protocol mock at ${MOCK} and the ready tutor lesson ${LESSON}`);
    errors = [];
    const r = await request.post('/api/settings/connections', {
      data: { api_key: KEY, name: `v07 realtime ${Date.now().toString(36)}`, kind: 'openai', base_url: `${MOCK_FOR_TUTOR}/openai/v1`, preset: 'custom' },
    });
    expect(r.ok()).toBe(true);
    const { id } = (await r.json()) as { id: string };
    made.push(id);
    expect((await request.post(`/api/settings/connections/${id}/detect`)).ok()).toBe(true);
    expect((await request.put('/api/settings/roles', { data: { assign: [{ role: 'stt', binding: { connection: id, model: 'whisper-1' } }] } })).ok()).toBe(true);
  });

  test.afterEach(async ({ request }) => {
    await request.post(`${MOCK}/_mock/rt`, { data: {} }).catch(() => null);
    await request.put('/api/settings/roles', { data: { assign: [{ role: 'stt', binding: null }] } }).catch(() => null);
    while (made.length) await request.delete(`/api/settings/connections/${made.pop()}`).catch(() => null);
    expect(errors).toEqual([]);
  });

  async function speak(page: Page): Promise<Wire> {
    page.on('pageerror', (e) => errors.push(String(e)));
    const w = wire(page);
    await page.goto(`/?lesson=${LESSON}&vad=1`);
    await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true, null, { timeout: 30_000 });
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on', { timeout: 15_000 });
    await expect.poll(() => w.down.find((m) => m.t === 'ready'), { timeout: 15_000 }).toMatchObject({ stream: { asr: true } });
    expect(w.up.find((m) => m.t === 'greet')).toMatchObject({ caps: { asr: 'stream' } });
    // play mid-sentence (past the AEC settling window of §6.5); the fake microphone speaks within one loop
    await page.evaluate(() => {
      const lt = (window as unknown as { __lt: { player: { seek(ms: number): void; play(): void } } }).__lt;
      lt.player.seek(5000);
      lt.player.play();
    });
    await expect.poll(() => w.up.filter((m) => m.t === 'halt').map((m) => m.by), { timeout: 25_000 }).toContain('vad');
    await expect.poll(() => w.up.some((m) => m.t === 'utter.open'), { timeout: 5_000 }).toBe(true);
    return w;
  }

  test('the caption shows asr.partial from the realtime mock, then the question goes up as speech', async ({ playwright, baseURL, request }) => {
    test.setTimeout(90_000);
    await rt(request, { segments: SEGMENTS, transcript: SAID });
    await withMic(playwright, baseURL, async (page) => {
      const w = await speak(page);
      const open = w.up.find((m) => m.t === 'utter.open')!;
      expect(open.rate).toBe(16000);
      expect(Number(open.pre_ms)).toBeGreaterThanOrEqual(800);
      await expect.poll(() => w.down.find((m) => m.t === 'asr.final'), { timeout: 20_000 }).toMatchObject({ id: open.id, text: SAID });
      const partials = w.down.filter((m) => m.t === 'asr.partial');
      expect(partials.length).toBeGreaterThan(0);
      expect(partials.every((m) => m.id === open.id)).toBe(true);
      expect(String(partials[0]!.text)).toBe('老师，');
      // the page showed a partial as its caption before the final text
      const heard = await page.evaluate(() => (window as unknown as { __heard: string[] }).__heard);
      const iPartial = heard.findIndex((t) => t === '老师，' || t === '老师，为什么二面角');
      const iFinal = heard.indexOf(SAID);
      expect(iPartial, `captions seen: ${JSON.stringify(heard)}`).toBeGreaterThanOrEqual(0);
      expect(iFinal === -1 || iPartial < iFinal).toBe(true);
      await expect.poll(() => w.up.filter((m) => m.t === 'ask').map((m) => ({ text: m.text, via: m.via })), { timeout: 10_000 }).toContainEqual({ text: SAID, via: 'speech' });
      expect(w.up.find((m) => m.t === 'utter.close')).toMatchObject({ id: open.id, reason: 'end' });
      expect(w.binary).toBeGreaterThan(25); // pre-roll (27 frames) plus live frames, 1024 bytes each
      expect(w.down.some((m) => m.t === 'notice' && m.code === 'stt_degraded')).toBe(false);
    });
    // the mock heard the audio through the realtime session (event types and byte counts only)
    const log = (await (await request.get(`${MOCK}/_mock/rt`)).json()) as { dir: string; type: string; bytes?: number }[];
    expect(log.filter((e) => e.type === 'input_audio_buffer.append').reduce((s, e) => s + (e.bytes ?? 0), 0)).toBeGreaterThan(48_000);
    expect(log.some((e) => e.type === 'conversation.item.input_audio_transcription.delta')).toBe(true);
  });

  test('an error frame in the realtime stream falls back to whole-utterance recognition', async ({ playwright, baseURL, request }) => {
    test.setTimeout(90_000);
    await rt(request, { segments: SEGMENTS, transcript: SAID, error_after: 24_000 }); // ≈ 0.5 s of 24 kHz audio
    await withMic(playwright, baseURL, async (page) => {
      const w = await speak(page);
      const open = w.up.find((m) => m.t === 'utter.open')!;
      await expect.poll(() => w.down.find((m) => m.t === 'asr.final'), { timeout: 25_000 }).toMatchObject({ id: open.id, text: SAID });
      expect(w.down.filter((m) => m.t === 'notice' && m.code === 'stt_degraded')).toHaveLength(1);
      expect(w.down.some((m) => m.t === 'error')).toBe(false);
      await expect.poll(() => w.up.filter((m) => m.t === 'ask').map((m) => ({ text: m.text, via: m.via })), { timeout: 10_000 }).toContainEqual({ text: SAID, via: 'speech' });
    });
    const log = (await (await request.get(`${MOCK}/_mock/rt`)).json()) as { dir: string; type: string }[];
    expect(log.some((e) => e.dir === 'out' && e.type === 'error')).toBe(true);
    const calls = (await (await request.get(`${MOCK}/_mock/log`)).json()) as { path: string }[];
    expect(calls.some((c) => c.path.endsWith('/audio/transcriptions'))).toBe(true);
  });
});
