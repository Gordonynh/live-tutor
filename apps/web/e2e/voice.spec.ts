// The lesson page against a session service that misbehaves. The service is played by the test
// (`page.routeWebSocket`), the lesson is the golden fixture on a FakeClock, so nothing here needs
// the tutor process, a microphone or the network.
import { expect, test, type Page, type WebSocketRoute } from '@playwright/test';
import type { FakeClock, Player } from '@lt/board-runtime';

type Hook = { player: Player; clock: FakeClock; ready: boolean };
const QUESTION = '为什么角BED是平面角'; // the first suggestion chip of p01
const LOCAL_ANSWER = 'BE 和 DE 分别在两个半平面里'; // from the lesson's own q1 branch
const SERVICE_ANSWER = '这是讲题服务的回答。';

interface Service {
  /** refuse new connections (the tutor process is down) */
  down: boolean;
  /** ms between `greet` and `ready` */
  readyAfter: number;
  /** what turn.end names; v0.1 servers always named the last sentence they had heard */
  resume: { stanza: string; utt: string } | null;
  sockets: WebSocketRoute[];
  asked: string[];
}

async function service(page: Page, over: Partial<Service> = {}): Promise<Service> {
  const svc: Service = { down: false, readyAfter: 0, resume: null, sockets: [], asked: [], ...over };
  await page.routeWebSocket(/\/ws\/session$/, (ws) => {
    if (svc.down) return void ws.close();
    svc.sockets.push(ws);
    const send = (msg: object): void => ws.send(JSON.stringify(msg));
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw)) as { t: string; text?: string };
      if (msg.t === 'greet') setTimeout(() => send({ t: 'ready', session: 'e2e', asr: 'none', tts: 'none', model: 'mock' }), svc.readyAfter);
      if (msg.t === 'ask') {
        svc.asked.push(msg.text!);
        send({ t: 'ruling', verdict: 'commit', text: msg.text, reason: null, qa: null });
        send({ t: 'live.utt', seq: 0, utt: { id: `qa.mock.u${svc.asked.length}`, say: SERVICE_ANSWER, audio: null, dur: 1000, timing: 'interp', times: [], ops: [] } });
        send({ t: 'turn.end', resume: svc.resume });
      }
    });
  });
  return svc;
}

async function open(page: Page, query: string): Promise<string[]> {
  const errors: string[] = [];
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`/?lesson=golden-p01&voice=session&clock=fake&${query}`);
  await page.waitForFunction(() => (window as unknown as { __lt?: { ready: boolean } }).__lt?.ready === true);
  return errors;
}

const step = (page: Page, ms: number): Promise<void> =>
  page.evaluate((d) => {
    const lt = (window as unknown as { __lt: Hook }).__lt;
    lt.clock.advance(d);
    lt.player.render();
  }, ms);
test('the session socket drops: the page says so, answers from the lesson itself, and switches back on reconnect', async ({ page }) => {
  const svc = await service(page);
  const errors = await open(page, 'mic=0');
  await expect(page.locator('.session')).toHaveText('文字问答');
  await page.getByTestId('play').click();

  svc.down = true;
  await svc.sockets[0]!.close(); // the tutor process went away
  await expect(page.locator('.msg.sys')).toContainText('和讲题服务的连接断了');
  await expect(page.locator('.session')).toHaveText('本地问答');
  await expect(page.getByTestId('interrupt')).toBeEnabled();

  // a chip, the space bar and a typed question all still do something
  await page.getByRole('button', { name: QUESTION }).click();
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor').first()).toContainText(LOCAL_ANSWER);
  expect(svc.asked).toEqual([]);
  await page.locator('body').press('Space');
  await expect(page.getByTestId('status')).toHaveText('在听…');
  await page.getByTestId('interrupt').click(); // never mind (the focus is in the input now)
  await expect(page.getByTestId('status')).not.toHaveText('在听…');

  svc.down = false; // the service is back; the page reconnects by itself (1 s, 2 s, 4 s … apart)
  await expect(page.locator('.msg.sys').last()).toHaveText('已经重新连上讲题服务。', { timeout: 15_000 });
  await expect(page.locator('.session')).toHaveText('文字问答');
  await page.getByLabel('提问').fill('BE 怎么算');
  await page.getByLabel('提问').press('Enter');
  await expect(page.locator('.msg.tutor').last()).toHaveText(SERVICE_ANSWER);
  expect(svc.asked).toEqual(['BE 怎么算']);
  expect(errors).toEqual([]);
});

test('the session service cannot be reached at all: local answers, with a visible line', async ({ page }) => {
  const svc = await service(page, { down: true });
  const errors = await open(page, 'mic=0');
  await expect(page.locator('.msg.sys')).toContainText('连不上讲题服务');
  await expect(page.locator('.session')).toHaveText('本地问答');
  await page.getByRole('button', { name: QUESTION }).click();
  await expect(page.locator('.msg.tutor').first()).toContainText(LOCAL_ANSWER);
  expect(svc.asked).toEqual([]);
  expect(errors).toEqual([]);
});

test('a question asked before the session is up is kept and answered, not dropped', async ({ page }) => {
  const svc = await service(page, { readyAfter: 1500 });
  const errors = await open(page, 'mic=0');
  // the page is usable, the session is not ready yet
  await expect(page.locator('.app')).toHaveAttribute('data-phase', 'off');
  await expect(page.getByTestId('interrupt')).toBeDisabled(); // nothing could listen yet
  await page.getByRole('button', { name: QUESTION }).click();
  await expect(page.locator('.msg.sys')).toContainText('正在连接');
  expect(svc.asked).toEqual([]);

  await expect(page.locator('.msg.me')).toHaveText(QUESTION, { timeout: 5000 });
  await expect(page.locator('.msg.tutor')).toHaveText(SERVICE_ANSWER);
  await expect(page.getByTestId('interrupt')).toBeEnabled();
  expect(svc.asked).toEqual([QUESTION]);
  expect(errors).toEqual([]);
});

test('a question after the last sentence is answered and the lesson stays finished', async ({ page }) => {
  const svc = await service(page, { resume: { stanza: 'b4', utt: 'b4.u3' } }); // a server that still names the last sentence
  const errors = await open(page, 'mic=0');
  await expect(page.locator('.session')).toHaveText('文字问答');
  const duration = await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.duration);
  await page.getByTestId('play').click();
  await step(page, duration + 1000);
  await expect(page.getByTestId('status')).toHaveText('讲完了');

  // the space bar, then never mind: the lesson must not start over
  await page.locator('body').press('Space');
  await expect(page.getByTestId('status')).toHaveText('在听…');
  await page.waitForTimeout(350); // §6.5: button and Space share one 300 ms debounce (FIX7 item 13)
  await page.getByTestId('interrupt').click();
  await expect(page.getByTestId('status')).toHaveText('讲完了');
  expect(await page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.time)).toBe(duration);

  await page.getByRole('button', { name: QUESTION }).click();
  await expect(page.getByTestId('status')).toHaveText('回答中');
  await expect(page.locator('.msg.tutor')).toHaveText(SERVICE_ANSWER);
  expect(svc.asked).toEqual([QUESTION]);
  await step(page, 1730 + 350 + 1000 + 600 + 50); // filler, gap, the answer, the rest after it
  await expect(page.getByTestId('status')).toHaveText('讲完了');
  await step(page, 3000);
  const end = await page.evaluate(() => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    return [p.state, p.time];
  });
  expect(end).toEqual(['ended', duration]); // b4.u3 did not replay
  expect(errors).toEqual([]);
});

test.describe('with a microphone', () => {
  // A silent stream stands in for the microphone and a recogniser that never hears anything for
  // Web Speech: no permission prompt, and no audio leaves the machine.
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      const w = window as unknown as Record<string, unknown>;
      let ctx: AudioContext | null = null;
      navigator.mediaDevices.getUserMedia = async () => (ctx ??= new AudioContext()).createMediaStreamDestination().stream;
      w.__recognitions = 0;
      class Deaf {
        onresult: unknown = null;
        onerror: ((e: { error: string }) => void) | null = null;
        onend: (() => void) | null = null;
        start(): void {
          (w.__recognitions as number)++;
          setTimeout(() => {
            this.onerror?.({ error: 'no-speech' }); // what Chrome reports after a few silent seconds
            this.onend?.();
          }, 150);
        }
        abort(): void {
          this.onend = null;
        }
      }
      w.SpeechRecognition = w.webkitSpeechRecognition = Deaf;
    });
  });

  test('voice interruption is off unless ?vad=1 asks for it, and then the page recommends headphones', async ({ page }) => {
    await service(page);
    await open(page, '');
    await expect(page.locator('.session')).toHaveText('语音问答'); // the microphone is there: questions can be spoken
    await expect(page.getByTestId('vad-hint')).toHaveCount(0);

    await open(page, 'vad=1');
    await expect(page.getByTestId('vad-hint')).toHaveText('语音打断已开，建议戴耳机', { timeout: 20_000 }); // the detector loads first
    await expect(page.locator('.session')).toHaveText('语音问答');
  });

  test('button listening does not go deaf silently: it listens again, then asks for typing', async ({ page }) => {
    await service(page);
    const errors = await open(page, '');
    await expect(page.locator('.session')).toHaveText('语音问答');
    await page.getByTestId('play').click();
    await page.getByTestId('interrupt').click();
    await expect(page.getByTestId('heard')).toHaveText('在听，请说…');
    // the recogniser gives up three times (the first start and two restarts)
    await expect(page.getByTestId('heard')).toHaveText('没有听到声音。请输入问题，或者按空格接着讲。');
    expect(await page.evaluate(() => (window as unknown as { __recognitions: number }).__recognitions)).toBe(3);
    await expect(page.getByLabel('提问')).toBeFocused();
    await expect(page.getByTestId('status')).toHaveText('在听…'); // still paused: typing works
    await page.getByLabel('提问').fill('BE 怎么算');
    await page.getByLabel('提问').press('Enter');
    await expect(page.locator('.msg.tutor')).toHaveText(SERVICE_ANSWER);
    expect(errors).toEqual([]);
  });
});
