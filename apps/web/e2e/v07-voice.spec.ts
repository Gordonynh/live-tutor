// v0.7 acceptance 5 (docs/V05-ARCH.md §9.3) in real Chrome with a fake microphone, headphone mode, plus the
// dock and the permission card (WP7-E):
//
//   1. speaking while the tutor plays → `halt{by:"vad"}` within 400 ms of `barge.onset`;
//   2. the space bar interrupts (`halt{by:"button"}`), but not while an IME is composing
//      (`isComposing`, `keyCode === 229`);
//   3. speaking while the tutor waits for a poll answer → `reply{via:"speech"}`, no `halt`;
//   4. the dock shows the microphone (button, status, bars); `M` mutes and unmutes;
//   5. a denied microphone shows the permission card, and the card reopens the microphone by itself when the
//      permission turns granted.
//
// Audio: Chrome plays `--use-file-for-fake-audio-capture` as the microphone, in a loop. The clips are WP7-A's
// fixtures (fixtures/audio, generated locally with macOS `say`, adult synthetic voices, labels in
// labels.json); the test pads them with silence into the OS temp directory so the level detector learns its
// noise floor first. Nothing recorded from a person is used. Headphone mode: the page sees an output device
// named "Headphones" (enumerateDevices is faked before the page loads), which per §6.4 item 7 skips the
// acoustic echo gate. The session service is played by the test (`page.routeWebSocket`) and speaks both
// recognition paths: whole-utterance (`utter` + WAV) and streaming (`utter.open` … PCM … `utter.close`).
//
// Needs only the web dev server (LT_E2E_BASE_URL, or the config's own); no tutor process, no network.
// Voice interruption stays opt-in (`vad=1`, docs/AEC-RESULT.md), so every test that speaks passes it.
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Browser, type Page, type PlaywrightWorkerArgs } from '@playwright/test';
import type { Lesson, Poll, Utt } from '@lt/contracts';
import type { FakeClock, Player } from '@lt/board-runtime';
import { silentLesson } from './chat';

type Hook = { player: Player; clock: FakeClock | null; voice: unknown; ready: boolean; dock?: { mic: { muted: boolean; micState: string } } | null };
const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const AUDIO = join(ROOT, 'fixtures/audio');

// ---------------------------------------------------------------- audio

interface Clip {
  rate: number;
  speech: { text: string; start_ms: number; end_ms: number }[];
}
const labels = (): Record<string, Clip> | null => {
  try {
    return (JSON.parse(readFileSync(join(AUDIO, 'labels.json'), 'utf8')) as { clips: Record<string, Clip> }).clips;
  } catch {
    return null;
  }
};

/** PCM16 mono samples of a WAV file (the fmt / data chunks found by walking the RIFF chunks). */
function pcmOf(file: string): { rate: number; pcm: Buffer } {
  const b = readFileSync(file);
  let rate = 16000;
  for (let at = 12; at + 8 <= b.length; ) {
    const id = b.toString('ascii', at, at + 4);
    const size = b.readUInt32LE(at + 4);
    if (id === 'fmt ') rate = b.readUInt32LE(at + 12);
    if (id === 'data') return { rate, pcm: b.subarray(at + 8, at + 8 + size) };
    at += 8 + size + (size & 1);
  }
  throw new Error(`${file}: no data chunk`);
}

/** `lead` s of silence, the clip, `tail` s of silence, as a 16-bit mono WAV in the temp directory. */
function padded(name: string, lead: number, tail: number): { file: string; speechAt: number } | null {
  const src = join(AUDIO, name);
  const clip = labels()?.[name];
  if (!existsSync(src) || !clip) return null;
  const { rate, pcm } = pcmOf(src);
  const pad = (s: number): Buffer => Buffer.alloc(Math.round(s * rate) * 2);
  const data = Buffer.concat([pad(lead), pcm, pad(tail)]);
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
  const file = join(tmpdir(), `lt-e2e-v07-${name}`);
  writeFileSync(file, Buffer.concat([head, data]));
  return { file, speechAt: lead * 1000 + (clip.speech[0]?.start_ms ?? 0) };
}

const ASK = padded('ask-tingting.wav', 3, 3); // 「老师，为什么二面角是这个角？」
const ANSWER = padded('answer-tingting.wav', 5, 3); // 「负一」
const SILENT = (() => {
  const file = join(tmpdir(), 'lt-e2e-v07-silence.wav');
  const n = 16000 * 4;
  const b = Buffer.alloc(44 + n * 2);
  b.write('RIFF', 0);
  b.writeUInt32LE(36 + n * 2, 4);
  b.write('WAVEfmt ', 8);
  b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20);
  b.writeUInt16LE(1, 22);
  b.writeUInt32LE(16000, 24);
  b.writeUInt32LE(32000, 28);
  b.writeUInt16LE(2, 32);
  b.writeUInt16LE(16, 34);
  b.write('data', 36);
  b.writeUInt32LE(n * 2, 40);
  writeFileSync(file, b);
  return file;
})();

const micArgs = (wav: string): string[] => [
  '--disable-audio-output',
  '--use-fake-ui-for-media-stream',
  '--use-fake-device-for-media-stream',
  `--use-file-for-fake-audio-capture=${wav}`,
];

/**
 * A page in its own Chrome whose fake microphone plays `wav`. (Launch options cannot differ per describe
 * group in one worker, and every test here wants its own clip.) Closed after `fn`.
 */
async function withMic(pw: PlaywrightWorkerArgs['playwright'], baseURL: string | undefined, wav: string, fn: (page: Page) => Promise<void>): Promise<void> {
  const browser: Browser = await pw.chromium.launch({ channel: 'chrome', args: micArgs(wav) });
  try {
    const ctx = await browser.newContext({ baseURL, permissions: ['microphone'], viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    await fn(await ctx.newPage());
  } finally {
    await browser.close();
  }
}

/** Headphone mode (§6.4 item 7): an output device whose name says headphones. Runs before the page's scripts. */
async function headphones(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const md = navigator.mediaDevices;
    if (!md) return;
    const real = md.enumerateDevices.bind(md);
    md.enumerateDevices = async () => {
      const list = await real().catch(() => [] as MediaDeviceInfo[]);
      const fake = { deviceId: 'e2e-headphones', groupId: 'e2e', kind: 'audiooutput', label: 'Headphones (e2e)', toJSON: () => ({}) } as MediaDeviceInfo;
      return [...list.filter((d) => d.kind !== 'audiooutput'), fake];
    };
  });
}

// ---------------------------------------------------------------- the session service

interface Up {
  at: number;
  t: string;
  by?: string;
  text?: string;
  via?: string;
  poll?: string;
  id?: string;
  reason?: string;
  pre_ms?: number;
  /** `caps.vad` of greet / caps.update: the detector in charge */
  vad?: string;
}
interface Svc {
  up: Up[];
  /** binary frames: [bytes, at] */
  frames: [number, number][];
  /** what `asr.final` says */
  heard: string;
}

/**
 * A session service with server recognition: `ready` names a recogniser (`stt`) and offers streaming
 * (`stream.asr`); every whole utterance and every streamed utterance closed with `end` / `max` is
 * "recognised" as `svc.heard`. Questions get one answer sentence; replies get `poll.result` right.
 */
async function service(page: Page, heard: string): Promise<Svc> {
  const svc: Svc = { up: [], frames: [], heard };
  await page.routeWebSocket(/\/ws\/session$/, (ws) => {
    const send = (msg: object): void => ws.send(JSON.stringify(msg));
    let wav: { id: string; bytes: number } | null = null;
    ws.onMessage((raw) => {
      const at = Date.now();
      if (typeof raw !== 'string') {
        const b = Buffer.from(raw);
        svc.frames.push([b.length, at]);
        if (wav && b.length === wav.bytes) {
          send({ t: 'asr.final', id: wav.id, text: svc.heard });
          wav = null;
        }
        return;
      }
      const msg = JSON.parse(raw) as Up & { caps?: { vad?: string }; bytes?: number };
      svc.up.push({ at, t: msg.t, by: msg.by, text: msg.text, via: msg.via, poll: msg.poll, id: msg.id, reason: msg.reason, pre_ms: msg.pre_ms, vad: msg.caps?.vad });
      switch (msg.t) {
        case 'greet':
          send({ t: 'ready', session: 'e2e-v07', asr: 'mock-stt', tts: 'none', model: 'mock', stt: 'mock:whisper-1', stream: { asr: true, tts: false } });
          break;
        case 'utter':
          wav = { id: msg.id!, bytes: msg.bytes! };
          break;
        case 'utter.close':
          if (msg.reason !== 'abort') send({ t: 'asr.final', id: msg.id, text: svc.heard });
          break;
        case 'ask':
          send({ t: 'ruling', verdict: 'commit', text: msg.text, reason: null, qa: null, turn: 1 });
          send({ t: 'live.utt', seq: 0, turn: 1, utt: { id: 'qa.e2e.u1', say: '这是讲题服务的回答。', audio: null, dur: 1000, timing: 'interp', times: [], ops: [] } });
          send({ t: 'turn.end', resume: null, turn: 1 });
          break;
        case 'reply':
          send({ t: 'poll.result', poll: msg.poll, outcome: 'right', play: 'none', tries: 0 });
          break;
      }
    });
  });
  return svc;
}

const hook = (page: Page) => page.evaluate(() => {
  const lt = (window as unknown as { __lt: Hook }).__lt;
  return { state: lt.player.state, dock: lt.dock ? { muted: lt.dock.mic.muted, micState: lt.dock.mic.micState } : null };
});

async function open(page: Page, query: string): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`/?voice=session&clock=fake&${query}`);
  await page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true);
  return errors;
}

/** Puts the fake clock mid-sentence (past the AEC settling window of §6.5) and plays. */
async function playAt(page: Page, ms: number): Promise<void> {
  await page.evaluate((t) => {
    const lt = (window as unknown as { __lt: Hook }).__lt;
    lt.player.seek(t);
    lt.player.play();
  }, ms);
}

const halts = (svc: Svc): Up[] => svc.up.filter((m) => m.t === 'halt');

// ---------------------------------------------------------------- 1, 4: barge-in by voice, the dock

test.describe('speaking while the tutor plays (headphones)', () => {
  test.skip(!ASK, 'fixtures/audio/ask-tingting.wav (WP7-A) is missing');
  test('halt{by:"vad"} within 400 ms of the onset; the dock shows the microphone', async ({ playwright, baseURL }) =>
    withMic(playwright, baseURL, ASK!.file, async (page) => {
    await headphones(page);
    const svc = await service(page, '老师，为什么二面角是这个角？');
    const errors = await open(page, 'lesson=golden-p01&vad=1');
    // the dock: a session with a microphone shows the mic button, its status line and the bars
    await expect(page.getByTestId('dock')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', /^(on|starting)$/);
    await expect(page.getByTestId('mic-status')).not.toHaveText('');
    await expect(page.getByTestId('voice-bars')).toBeVisible();
    await expect(page.getByTestId('interrupt')).toBeEnabled();
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on', { timeout: 10_000 });

    await playAt(page, 5000);
    expect((await hook(page)).state).toBe('playing');
    await expect.poll(() => halts(svc).length, { timeout: 20_000, message: 'no halt after the fake microphone spoke' }).toBeGreaterThan(0);
    const halt = halts(svc)[0]!;
    expect(halt.by).toBe('vad');
    const onset = svc.up.filter((m) => m.t === 'barge.onset' && m.at <= halt.at).pop();
    expect(onset, 'barge.onset before the halt').toBeTruthy();
    const ms = halt.at - onset!.at;
    const detector = svc.up.filter((m) => (m.t === 'greet' || m.t === 'caps.update') && m.at <= halt.at).pop()?.vad;
    console.log(`[v07] barge.onset → halt{by:"vad"}: ${ms} ms (detector ${detector})`);
    expect(ms).toBeLessThanOrEqual(400);
    await expect(page.getByTestId('status')).toHaveText('在听…');
    // the question goes up as speech once recognised (whole-utterance or streamed)
    await expect.poll(() => svc.up.filter((m) => m.t === 'ask').map((m) => m.via), { timeout: 20_000 }).toContain('speech');
    const opened = svc.up.find((m) => m.t === 'utter.open');
    if (opened) {
      // streaming: the pre-roll comes first and covers at least 800 ms (§6.3), halt before utter.open (contracts §4.3)
      expect(opened.pre_ms ?? 0).toBeGreaterThanOrEqual(800);
      expect(opened.at).toBeGreaterThanOrEqual(halt.at);
    }
    expect(errors).toEqual([]);
  }));

  test('M mutes and unmutes when the voice layer has the switch', async ({ playwright, baseURL }) =>
    withMic(playwright, baseURL, SILENT, async (page) => {
    await headphones(page);
    await service(page, '');
    await open(page, 'lesson=golden-p01');
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on', { timeout: 10_000 });
    const before = await hook(page);
    expect(before.dock, 'the voice layer offers the mute switch (DockVoice)').not.toBeNull();
    await page.locator('body').press('m');
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'muted');
    await expect(page.getByTestId('mic')).toHaveAttribute('aria-label', '取消静音（M）');
    await page.locator('body').press('M');
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on');
    // typing an m in the answer box is typing, not muting
    await page.getByTestId('ask-input').fill('');
    await page.getByTestId('ask-input').press('m');
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on');
  }));
});

// ---------------------------------------------------------------- speakers: the echo gate with the exact reference

test.describe('speaking while the tutor plays on speakers (echo gate, real audio)', () => {
  test.skip(!ASK, 'fixtures/audio/ask-tingting.wav (WP7-A) is missing');
  test('the gate reads the AudioEngine reference, dips the tutor and lets the student halt it', async ({ playwright, baseURL }) =>
    withMic(playwright, baseURL, ASK!.file, async (page) => {
      // needs the tutor with lesson p01 (real audio, real clock): the reference is the decoded envelope
      const state = await page.request.get('/api/lessons/p01').then((r) => (r.ok() ? (r.json() as Promise<{ status: string }>) : null), () => null);
      test.skip(state?.status !== 'ready', 'tutor service or lesson p01 not available (scripts/py tutor-prep p01)');
      const silent = await silentLesson(page.request, 'p01');
      test.skip(!!silent, silent ?? '');
      const up: Up[] = [];
      page.on('websocket', (ws) =>
        ws.on('framesent', (f) => {
          if (typeof f.payload !== 'string') return;
          const m = JSON.parse(f.payload) as Up;
          if (m.t !== 'pos') up.push({ ...m, at: Date.now() });
        }),
      );
      const errors: string[] = [];
      page.on('pageerror', (e) => errors.push(String(e)));
      await page.goto('/?lesson=p01&vad=1'); // no headphones: the acoustic echo gate is in charge
      await page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true);
      await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on', { timeout: 10_000 });
      await page.getByTestId('play').click();
      const seen = { level: false, dipped: false };
      const probe = () =>
        page.evaluate(() => {
          const e = (window as unknown as { __lt: { player: { audioEngine: { level(ms: number): number | null; dipped: boolean } | null } } }).__lt.player.audioEngine;
          const l = e?.level(performance.now()) ?? null;
          return { level: l !== null && l > 0, dipped: !!e?.dipped };
        });
      for (let i = 0; i < 40 && !up.some((m) => m.t === 'halt'); i++) {
        const p = await probe();
        seen.level ||= p.level;
        seen.dipped ||= p.dipped;
        await page.waitForTimeout(250);
      }
      const halt = up.find((m) => m.t === 'halt');
      expect(halt, 'the student halted the tutor').toBeTruthy();
      expect(halt!.by).toBe('vad');
      expect(seen.level, 'AudioEngine.level() gave the playing envelope').toBe(true);
      const onsets = up.filter((m) => m.t === 'barge.onset' && m.at <= halt!.at);
      expect(onsets.length, 'a barge.onset went up before the halt').toBeGreaterThan(0);
      // FIX7 item 12: the latency that matters is from the FIRST onset of this interruption (the student had
      // started by then); the last onset only times the final confirmation. A device never seen before starts
      // with the conservative reference, so the first candidate may be dipped and given up before a second one
      // confirms: bounded at 2.5 s here, reported separately.
      const fromFirst = halt!.at - onsets[0]!.at;
      const fromLast = halt!.at - onsets.at(-1)!.at;
      console.log(`[v07] speakers: first barge.onset → halt ${fromFirst} ms (${onsets.length} onset(s); last onset → halt ${fromLast} ms), dip seen ${seen.dipped}`);
      expect(fromFirst, 'first onset → halt on speakers').toBeLessThanOrEqual(2500);
      expect(errors).toEqual([]);
    }));
});

// ---------------------------------------------------------------- 2: the space bar and IME composition

test.describe('the space bar', () => {
  test('interrupts with halt{by:"button"}, but never while an IME is composing', async ({ playwright, baseURL }) =>
    withMic(playwright, baseURL, SILENT, async (page) => {
    await headphones(page);
    const svc = await service(page, '');
    const errors = await open(page, 'lesson=golden-p01');
    await expect(page.getByTestId('interrupt')).toBeEnabled({ timeout: 10_000 });
    await playAt(page, 5000);
    await expect(page.getByTestId('status')).toHaveText('讲解中');

    // a composition in progress: isComposing, and the legacy keyCode 229 that some IMEs send instead
    await page.evaluate(() => {
      const fire = (init: KeyboardEventInit, code229 = false): void => {
        const e = new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true, cancelable: true, ...init });
        if (code229) Object.defineProperty(e, 'keyCode', { value: 229 });
        document.body.dispatchEvent(e);
      };
      fire({ isComposing: true });
      fire({}, true);
    });
    await page.waitForTimeout(600);
    expect(halts(svc)).toEqual([]);
    await expect(page.getByTestId('status')).toHaveText('讲解中');

    // a plain space outside any input does interrupt
    await page.locator('body').press('Space');
    await expect.poll(() => halts(svc).map((m) => m.by)).toEqual(['button']);
    await expect(page.getByTestId('status')).toHaveText('在听…');
    expect(errors).toEqual([]);
  }));
});

// ---------------------------------------------------------------- 3: a spoken poll answer

const utt = (id: string, say: string, dur = 1800): Utt => ({ id, say, audio: null, dur, timing: 'interp', times: [], ops: [] });
const K1: Poll = { id: 'k1', after: 'b1', kind: 'open', wait_ms: 30_000, ask: [utt('poll.k1.ask.u1', '那你来算一下：导数等于零时，较小的那个根是多少？')], hint: [utt('poll.k1.hint.u1', '提示一下：把导数因式分解。')] };
function pollLesson(): Lesson {
  const l = JSON.parse(readFileSync(join(ROOT, 'fixtures/golden/p03.lesson.json'), 'utf8')) as Lesson;
  l.polls = [K1];
  return l;
}

test.describe('answering a poll by voice (headphones)', () => {
  test.skip(!ANSWER, 'fixtures/audio/answer-tingting.wav (WP7-A) is missing');
  test('speaking while the tutor waits → reply{via:"speech"}, no halt', async ({ playwright, baseURL }) =>
    withMic(playwright, baseURL, ANSWER!.file, async (page) => {
    await headphones(page);
    await page.route('**/fixtures/golden/v07-poll.lesson.json', (r) => r.fulfill({ json: pollLesson() }));
    const svc = await service(page, '负一');
    const errors = await open(page, 'lesson=golden-v07-poll&vad=1');
    await expect(page.getByTestId('interrupt')).toBeEnabled({ timeout: 10_000 });
    // play into the poll on the fake clock: the player waits there and says `polling`
    await page.evaluate(() => {
      const p = (window as unknown as { __lt: Hook }).__lt.player;
      const e = p.track.entries.find((x) => x.utt.id === 'poll.k1.ask.u1')!;
      p.seek(e.start);
      p.play();
    });
    for (let i = 0; i < 25; i++)
      await page.evaluate(() => {
        const lt = (window as unknown as { __lt: Hook }).__lt;
        lt.clock!.advance(100);
        lt.player.render();
      });
    expect((await hook(page)).state).toBe('polling');
    await expect(page.getByTestId('status')).toHaveText(/等你回答|在听…/);
    // the dock asks for the answer (your-turn ring) unless the answer is already being taken
    await expect(page.getByTestId('interrupt')).toHaveText(/说答案|说完了/);

    await expect
      .poll(() => svc.up.filter((m) => m.t === 'reply').map((m) => ({ poll: m.poll, text: m.text, via: m.via })), { timeout: 25_000 })
      .toContainEqual({ poll: 'k1', text: '负一', via: 'speech' });
    expect(halts(svc)).toEqual([]);
    expect(svc.up.filter((m) => m.t === 'barge.onset')).toEqual([]);
    expect(errors).toEqual([]);
  }));
});

// ---------------------------------------------------------------- 5: the permission card

test.describe('a denied microphone', () => {
  test('shows the card, and reopens the microphone by itself once the permission is granted', async ({ playwright, baseURL }) =>
    withMic(playwright, baseURL, SILENT, async (page) => {
    // the browser says no until the test flips the permission; PermissionStatus fires `change` then
    await page.addInitScript(() => {
      const w = window as unknown as { __permit: string; __grant(): void };
      w.__permit = 'denied';
      const status = { state: 'denied', onchange: null as null | ((e: Event) => void) };
      const md = navigator.mediaDevices;
      const real = md.getUserMedia.bind(md);
      md.getUserMedia = (c) => (w.__permit === 'granted' ? real(c) : Promise.reject(new DOMException('Permission denied', 'NotAllowedError')));
      const perms = navigator.permissions;
      const query = perms.query.bind(perms);
      perms.query = ((d: PermissionDescriptor) => (d.name === ('microphone' as PermissionName) ? Promise.resolve(status as unknown as PermissionStatus) : query(d))) as typeof perms.query;
      w.__grant = () => {
        w.__permit = status.state = 'granted';
        status.onchange?.(new Event('change'));
      };
    });
    await service(page, '');
    const errors = await open(page, 'lesson=golden-p01');
    const card = page.getByTestId('mic-card');
    await expect(card).toBeVisible({ timeout: 10_000 });
    await expect(card).toHaveAttribute('data-kind', 'denied');
    await expect(card).toHaveAttribute('role', 'alert');
    await expect(card).toContainText('锁形图标');
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'denied');
    await expect(page.getByTestId('mic')).toHaveAttribute('aria-label', '重试麦克风');

    await page.evaluate(() => (window as unknown as { __grant(): void }).__grant());
    await expect(card).toHaveCount(0, { timeout: 10_000 });
    await expect(page.getByTestId('dock')).toHaveAttribute('data-mic', 'on', { timeout: 10_000 });
    expect(errors).toEqual([]);
  }));
});
