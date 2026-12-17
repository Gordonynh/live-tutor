// v0.6 polls and preferences on the lesson page (docs/V05-ARCH.md §3.4, §8, §9.2 acceptance 10; WP6-F).
//
// Part 1 needs no service. golden-p03 gets two polls in the test (k1 open after b1, k2 choice after b3, the
// card op in k2's question) plus an aim and briefs so the scheme rail shows, and is served through
// page.route. The player (WP6-E) stops at each poll and says `polling`; the page shows the card, the
// countdown and the answer box. Two ways of judging:
//   - offline (the lesson's own LocalVoice, no session): an answer or the countdown gives the fixed sentence
//     「这道题我们连上以后再对答案」, the lesson goes on and the stanza is marked skipped (§3.4 item 6);
//   - judged: the test turns the page's bridge into one that speaks v0.6 (the PollVoice methods record what
//     the page would send; a `ready` from a non-local session; `poll.result` / `notice` events emitted the
//     way VoiceClient will emit them once it forwards them, see docs/handoff/V06-F.md §4). This checks the
//     page's half of acceptance 10 without the server.
//
// Part 2 is acceptance 10 itself against the real tutor (WP6-B compiler, WP6-C judge, WP6-D session and the
// VoiceClient wiring): the hand-written sample p03-poll, typed 「负一」 → right, the right sentence plays,
// the rail marks the stanza green; tap B on the choice card → a cross and the hint. It runs only when
// the tutor has a ready lesson made from fixtures/scripts/p03-poll.bs (id `p03-poll`, or LT_E2E_POLL_LESSON) and
// the page's bridge can judge polls; otherwise it is skipped with the reason.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
import type { Lesson, LessonState, OpPoll, Poll, PollResult, Utt } from '@lt/contracts';
import type { FakeClock, Player } from '@lt/board-runtime';

type Hook = { player: Player; clock: FakeClock | null; voice: unknown; ready: boolean };
type Sent = { open?: string; close?: true; reply?: { text?: string; pick?: string; via: string }; expired?: true };

const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const golden = (name: string): Lesson => JSON.parse(readFileSync(`${ROOT}fixtures/golden/${name}.lesson.json`, 'utf8')) as Lesson;

const utt = (id: string, say: string, ops: Utt['ops'] = [], dur = 1800): Utt => ({ id, say, audio: null, dur, timing: 'interp', times: [], ops });
const CARD: OpPoll = {
  id: 'poll.k2.ask.u1.1', at: 0, t: 0, dur: 1200, k: 'poll', poll: 'k2',
  stem: [{ t: 'text', s: '函数的单调减区间是哪一个？' }],
  opts: [
    { letter: 'A', tex: '(-1,1)', spoken: '负一到一的开区间' },
    { letter: 'B', tex: '(1,+\\infty)', spoken: '一到正无穷' },
    { letter: 'C', tex: '(-\\infty,-1)', spoken: '负无穷到负一' },
  ],
};
const K1: Poll = { id: 'k1', after: 'b1', kind: 'open', wait_ms: 30_000, ask: [utt('poll.k1.ask.u1', '那你来算一下：导数等于零时，较小的那个根是多少？')], hint: [utt('poll.k1.hint.u1', '提示一下：把导数因式分解。')] };
const K2: Poll = { id: 'k2', after: 'b3', kind: 'choice', wait_ms: 30_000, ask: [utt('poll.k2.ask.u1', '函数的单调减区间是哪一个？', [CARD], 2400)], hint: [utt('poll.k2.hint.u1', '再看看导数在哪一段小于零。')], opts: CARD.opts };
const RIGHT_K1 = utt('poll.k1.right.u1', '对，较小的根就是负一。', [], 1600);

/** golden-p03 with two polls and a scheme (aim, briefs), the way the v0.6 compiler hands a page its lesson. */
function pollLesson(waitMs = 30_000): Lesson {
  const l = golden('p03');
  l.aim = 'f(x)=x³−3x+1 在哪里增、哪里减？最值是多少？';
  l.stanzas.forEach((s, i) => (s.brief = `第 ${i + 1} 段的要点`));
  l.polls = [{ ...K1, wait_ms: waitMs }, { ...K2, wait_ms: waitMs }];
  return l;
}

const ready = (page: Page) => page.waitForFunction(() => (window as unknown as { __lt?: Hook }).__lt?.ready === true);

/** Seeks to the start of `uttId` on the main track, plays, and moves the fake clock `ms` on in small steps. */
async function playFrom(page: Page, uttId: string, ms: number): Promise<void> {
  await page.evaluate((id) => {
    const p = (window as unknown as { __lt: Hook }).__lt.player;
    const e = p.track.entries.find((x) => x.utt.id === id);
    if (!e) throw new Error(`no sentence ${id} on the main track`);
    p.seek(e.start);
    p.play();
  }, uttId);
  await advance(page, ms);
}
async function advance(page: Page, ms: number): Promise<void> {
  for (let left = ms; left > 0; left -= 100)
    await page.evaluate((d) => {
      const lt = (window as unknown as { __lt: Hook }).__lt;
      lt.clock!.advance(d);
      lt.player.render();
    }, Math.min(100, left));
}
const playerState = (page: Page): Promise<string> => page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.state);
const position = (page: Page) => page.evaluate(() => (window as unknown as { __lt: Hook }).__lt.player.position());

/** Makes the page's bridge one that can judge: records what the page sends, hands it events like VoiceClient. */
async function judgingBridge(page: Page): Promise<void> {
  await page.evaluate(() => {
    const w = window as unknown as { __lt: Hook; __sent: Sent[] };
    const v = w.__lt.voice as Record<string, unknown> & { emit(e: unknown): void };
    w.__sent = [];
    Object.assign(v, {
      pollOpen: (id: string) => w.__sent.push({ open: id }),
      pollClose: () => w.__sent.push({ close: true }),
      reply: (r: Sent['reply']) => w.__sent.push({ reply: r }),
      pollExpired: () => w.__sent.push({ expired: true }),
    });
    v.emit({ type: 'ready', session: 'e2e', asr: 'none', tts: 'none', model: 'e2e' });
  });
}
const sent = (page: Page): Promise<Sent[]> => page.evaluate(() => (window as unknown as { __sent: Sent[] }).__sent);
const emit = (page: Page, e: unknown): Promise<void> =>
  page.evaluate((ev) => ((window as unknown as { __lt: Hook }).__lt.voice as { emit(e: unknown): void }).emit(ev), e);
/** Sets a range input the way a drag would (React hears an `input` event). */
const setRange = (page: Page, testId: string, value: string): Promise<void> =>
  page.getByTestId(testId).evaluate((el, v) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, v);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }, value);
const result = (r: Partial<PollResult>): PollResult => ({ t: 'poll.result', poll: 'k1', outcome: 'right', play: 'right', tries: 0, ...r });

let errors: string[] = [];

test.describe('polls on the lesson page (stubbed lesson, no service)', () => {
  test.beforeEach(async ({ page }) => {
    errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.route('**/fixtures/golden/v06-poll.lesson.json', (r) => r.fulfill({ json: pollLesson() }));
    await page.route('**/fixtures/golden/v06-poll-short.lesson.json', (r) => r.fulfill({ json: pollLesson(2000) }));
  });
  test.afterEach(() => expect(errors).toEqual([]));

  test('the player waits at the open poll: card, countdown, answer box; offline gives the fixed sentence and goes on', async ({ page }) => {
    await page.goto('/?lesson=golden-v06-poll&clock=fake');
    await ready(page);
    await playFrom(page, 'poll.k1.ask.u1', 2000);
    expect(await playerState(page)).toBe('polling');
    await expect(page.getByTestId('status')).toHaveText('等你回答');
    await expect(page.getByTestId('poll-card')).toHaveAttribute('data-poll', 'k1');
    await expect(page.getByTestId('poll-timer')).toContainText('该你了：说出答案，或打字');
    await expect(page.getByTestId('ask-input')).toHaveAttribute('placeholder', '输入你的答案，回车发送');
    await expect(page.getByTestId('chat-log')).toHaveAttribute('role', 'log');
    await expect(page.getByTestId('chat-log')).toHaveAttribute('aria-live', 'polite');

    // typing freezes the countdown; clearing the box lets it go on
    await page.getByTestId('ask-input').fill('负');
    await expect(page.getByTestId('poll-timer')).toHaveAttribute('data-frozen', '1');
    await page.getByTestId('ask-input').fill('');
    await expect(page.getByTestId('poll-timer')).toHaveAttribute('data-frozen', '0');

    await page.getByTestId('ask-input').fill('负一');
    await page.getByTestId('ask-input').press('Enter');
    await expect(page.locator('.msg.sys').last()).toHaveText('这道题我们连上以后再对答案');
    await expect(page.locator('[data-testid="scheme-rail"] li[data-stanza="b1"]')).toHaveAttribute('data-poll', 'skipped');
    await expect.poll(() => playerState(page)).toBe('playing');
    await advance(page, 1500);
    await expect(page.getByTestId('poll-card')).toHaveCount(0);
    expect((await position(page)).stanza).toBe('b2');
  });

  test('judged: typed 「负一」 is a reply; right plays the right sentence and colours b1 green', async ({ page }) => {
    await page.goto('/?lesson=golden-v06-poll&clock=fake');
    await ready(page);
    await judgingBridge(page);
    await playFrom(page, 'poll.k1.ask.u1', 2000);
    await expect(page.getByTestId('poll-timer')).toBeVisible();
    expect(await sent(page)).toContainEqual({ open: 'k1' });

    await page.getByTestId('ask-input').fill('负一');
    await page.getByTestId('ask-input').press('Enter');
    expect(await sent(page)).toContainEqual({ reply: { text: '负一', via: 'typed' } });
    await expect(page.getByTestId('poll-timer')).toHaveCount(0); // a reply is out: no countdown
    await expect(page.getByTestId('ask-input')).toBeDisabled();

    await emit(page, { type: 'poll.result', result: result({ utts: [RIGHT_K1] }) });
    await expect.poll(() => playerState(page)).toBe('playing');
    await advance(page, 600);
    expect((await position(page)).utt).toBe('poll.k1.right.u1');
    await expect(page.getByTestId('caption')).toContainText('对，较小的根');
    await expect(page.getByTestId('poll-live')).toHaveText('回答正确');
    const b1 = page.locator('[data-testid="scheme-rail"] li[data-stanza="b1"]');
    await expect(b1).toHaveAttribute('data-poll', 'right');
    expect(await b1.locator('.dot').evaluate((d) => getComputedStyle(d).backgroundColor)).toBe('rgb(22, 163, 74)');
    await advance(page, 2600);
    expect((await position(page)).stanza).toBe('b2');
    await expect(page.getByTestId('poll-card')).toHaveCount(0);
  });

  test('judged: the choice card can be tapped only when written; B → a cross and the hint, then it waits again', async ({ page }) => {
    await page.goto('/?lesson=golden-v06-poll&clock=fake');
    await ready(page);
    await judgingBridge(page);
    await playFrom(page, 'poll.k2.ask.u1', 300);
    const card = page.getByTestId('poll-card');
    await expect(card).toHaveAttribute('data-kind', 'choice');
    await expect(card).toHaveAttribute('aria-label', '函数的单调减区间是哪一个？');
    await expect(card.locator('button[data-letter="B"]')).toBeDisabled(); // still being written
    await advance(page, 2400);
    expect(await playerState(page)).toBe('polling');
    await expect(card.locator('button[data-letter="B"]')).toBeEnabled();
    await expect(card.locator('button[data-letter="B"]')).toHaveAttribute('aria-label', 'B. 一到正无穷');
    await card.locator('button[data-letter="B"]').click();
    expect(await sent(page)).toContainEqual({ reply: { pick: 'B', via: 'tap' } });
    await expect(card.locator('button[data-letter="B"]')).toHaveAttribute('aria-pressed', 'true');

    await emit(page, { type: 'poll.result', result: result({ poll: 'k2', outcome: 'wrong', play: 'hint', tries: 1, pick: 'B' }) });
    await expect(card.locator('button[data-letter="B"]')).toHaveAttribute('data-mark', 'wrong');
    await expect(card.locator('button[data-letter="B"] svg.mark')).toBeVisible();
    await expect(page.getByTestId('poll-live')).toHaveText('回答错误，再想想');
    await advance(page, 600);
    expect((await position(page)).utt).toBe('poll.k2.hint.u1');
    await expect(page.getByTestId('caption')).toContainText('再看看导数');
    await advance(page, 2000);
    expect(await playerState(page)).toBe('polling'); // waits again after the hint, fresh countdown
    await expect(page.getByTestId('poll-timer')).toBeVisible();
    await expect(card.locator('button[data-letter="B"]')).toBeDisabled(); // crossed stays crossed
    await expect(card.locator('button[data-letter="A"]')).toBeEnabled();
    await page.screenshot({ path: test.info().outputPath('v06-choice-hint.png') });
  });

  test('the countdown runs out: judged → poll.timeout; offline → fixed sentence', async ({ page }) => {
    await page.goto('/?lesson=golden-v06-poll-short&clock=fake');
    await ready(page);
    await judgingBridge(page);
    await playFrom(page, 'poll.k1.ask.u1', 2000);
    await expect.poll(() => sent(page), { timeout: 5000 }).toContainEqual({ expired: true });
    await emit(page, { type: 'poll.result', result: result({ outcome: 'timeout', play: 'hint', tries: 1 }) });
    await advance(page, 2200);
    expect(await playerState(page)).toBe('polling');

    await page.goto('/?lesson=golden-v06-poll-short&clock=fake');
    await ready(page);
    await playFrom(page, 'poll.k1.ask.u1', 2000);
    await expect(page.locator('.msg.sys').last()).toHaveText('这道题我们连上以后再对答案', { timeout: 5000 });
    await expect.poll(() => playerState(page)).toBe('playing');
  });

  test('notices stack at the top right and close; tutor.state thinking shows in the status', async ({ page }) => {
    await page.goto('/?lesson=golden-v06-poll&clock=fake');
    await ready(page);
    await emit(page, { type: 'notice', code: 'model_fallback', text: '这个问题现场没答好，换成了课里备好的回答' });
    await emit(page, { type: 'notice', code: 'prep_tail', text: '后面几段没有备好，这节课先讲到这里' });
    const stack = page.getByTestId('notice-stack');
    await expect(stack.getByTestId('notice')).toHaveCount(2);
    await expect(stack.locator('[data-code="model_fallback"]')).toContainText('换成了备用回答');
    await stack.locator('[data-code="prep_tail"] button').click();
    await expect(stack.getByTestId('notice')).toHaveCount(1);
    await emit(page, { type: 'tutor.state', state: 'thinking' });
    await expect(page.getByTestId('status')).toHaveText('想一想…');
    await emit(page, { type: 'tutor.state', state: 'idle' });
    await expect(page.getByTestId('status')).not.toHaveText('想一想…');
  });
});

test.describe('preferences, shortcuts, IME (no service)', () => {
  test.beforeEach(async ({ page }) => {
    errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
  });
  test.afterEach(() => expect(errors).toEqual([]));

  test('volume and sync offset are kept as lt.pref.*; bad stored values fall back; only 1× without speed packages', async ({ page }) => {
    await page.addInitScript(() => {
      if (!sessionStorage.getItem('seeded')) {
        localStorage.setItem('lt.pref.speed', '3');
        localStorage.setItem('lt.pref.syncMs', 'abc');
        sessionStorage.setItem('seeded', '1');
      }
    });
    await page.goto('/?lesson=golden-p03&clock=fake');
    await ready(page);
    await page.getByTestId('menu-open').click();
    await expect(page.locator('button[data-speed="1"]')).toHaveAttribute('aria-checked', 'true');
    await expect(page.locator('button[data-speed="1.25"]')).toBeDisabled();
    await expect(page.getByTestId('menu')).toContainText('0 ms');
    await setRange(page, 'menu-volume', '0.35');
    await setRange(page, 'menu-sync', '120');
    await expect(page.getByTestId('menu')).toContainText('+120 ms');
    expect(await page.evaluate(() => [localStorage.getItem('lt.pref.volume'), localStorage.getItem('lt.pref.syncMs')])).toEqual(['0.35', '120']);
    await page.keyboard.press('Escape');
    await expect(page.locator('.lt-menu .panel')).toHaveCount(0);
    await page.reload();
    await ready(page);
    await page.getByTestId('menu-open').click();
    await expect(page.getByTestId('menu-volume')).toHaveValue('0.35');
    await expect(page.getByTestId('menu')).toContainText('+120 ms');
  });

  test('P plays and pauses, T goes to the input; neither acts inside the input; an IME Enter does not send', async ({ page }) => {
    await page.goto('/?lesson=golden-p03&clock=fake');
    await ready(page);
    await page.locator('body').press('p');
    await expect(page.getByTestId('status')).toHaveText('讲解中');
    await page.locator('body').press('p');
    await expect(page.getByTestId('status')).toHaveText('已暂停');
    await page.locator('body').press('t');
    await expect(page.getByTestId('ask-input')).toBeFocused();
    await expect(page.getByTestId('ask-input')).toHaveValue(''); // the key was not typed
    await page.getByTestId('ask-input').press('p');
    await expect(page.getByTestId('ask-input')).toHaveValue('p');
    await expect(page.getByTestId('status')).toHaveText('已暂停');
    // an Enter that commits an IME composition (isComposing / keyCode 229) is cancelled, a plain one is not
    const enter = (keyCode: number) =>
      page.getByTestId('ask-input').evaluate((el, kc) => {
        const e = new KeyboardEvent('keydown', { key: 'Enter', keyCode: kc, bubbles: true, cancelable: true } as KeyboardEventInit);
        el.dispatchEvent(e);
        return e.defaultPrevented;
      }, keyCode);
    expect(await enter(229)).toBe(true);
    expect(await enter(13)).toBe(false);
  });

  test('after the last sentence a tally card says what happened (page memory only)', async ({ page }) => {
    await page.goto('/?lesson=golden-p03&clock=fake');
    await ready(page);
    await page.evaluate(() => {
      const p = (window as unknown as { __lt: Hook }).__lt.player;
      p.seek(p.duration - 50);
      p.play();
    });
    await advance(page, 200);
    await expect(page.getByTestId('lesson-tally')).toContainText('这节课讲完了');
    await expect(page.getByTestId('lesson-tally')).toContainText('你问了 0 次');
  });
});

// ---------------------------------------------------------------------------------------------------
// acceptance 10 against the real tutor: the hand-written sample p03-poll

// `scripts/py tutor-prep p03-poll --tts silent` (also run by `pnpm bootstrap`) prepares it on the tutor
const POLL_LESSON = process.env.LT_E2E_POLL_LESSON ?? 'p03-poll';

test.describe('acceptance 10: p03-poll through the tutor', () => {
  test('typed 「负一」 → right, the rail goes green; tap B → a cross and the hint', async ({ page, request }) => {
    const res = await request.get(`/api/lessons/${POLL_LESSON}`).catch(() => null);
    test.skip(!res?.ok(), `no tutor lesson ${POLL_LESSON}: run scripts/py tutor-prep p03-poll --tts silent`);
    const state = (await res!.json()) as LessonState;
    test.skip(state.status !== 'ready' || !state.lesson?.polls?.length, `lesson ${POLL_LESSON} is not a ready lesson with polls`);
    const lesson = state.lesson!;
    // the page's copy carries no answers (§3.4, revision 10)
    // (the polls carry none of these fields; elsewhere `key` is a figure table's row name, e.g. tables.trend)
    const raw = JSON.stringify(lesson.polls);
    for (const k of ['"key"', '"right"', '"reveal"', '"expect"', '"slot"']) expect(raw).not.toContain(k);
    for (const p of lesson.polls!) for (const u of [...p.ask, ...p.hint]) expect(u.id).toMatch(/\.(ask|hint)\./);
    const open = lesson.polls!.find((p) => p.kind === 'open')!;
    const choice = lesson.polls!.find((p) => p.kind === 'choice')!;

    errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(`/?lesson=${POLL_LESSON}&clock=fake`);
    await ready(page);
    await expect
      .poll(() => page.evaluate(() => typeof ((window as unknown as { __lt: Hook }).__lt.voice as { reply?: unknown }).reply), { timeout: 8000 })
      .toBe('function');
    await expect(page.locator('.session')).toHaveText(/语音问答|打字问答/);

    // open poll: typed 「负一」
    await playFrom(page, open.ask[0]!.id, open.ask.reduce((n, u) => n + u.dur, 0) + 1500);
    await expect(page.getByTestId('poll-timer')).toBeVisible();
    await page.getByTestId('ask-input').fill('负一');
    await page.getByTestId('ask-input').press('Enter');
    await expect(page.getByTestId('poll-live')).toHaveText('回答正确', { timeout: 10_000 });
    await advance(page, 600);
    expect((await position(page)).utt).toMatch(new RegExp(`^poll\\.${open.id}\\.right\\.`));
    await expect(page.locator(`[data-testid="scheme-rail"] li[data-stanza="${open.after}"]`)).toHaveAttribute('data-poll', 'right');

    // choice poll: tap B
    await playFrom(page, choice.ask[0]!.id, choice.ask.reduce((n, u) => n + u.dur, 0) + 1500);
    const card = page.getByTestId('poll-card');
    await card.locator('button[data-letter="B"]').click();
    await expect(card.locator('button[data-letter="B"]')).toHaveAttribute('data-mark', 'wrong', { timeout: 10_000 });
    await advance(page, 600);
    expect((await position(page)).utt).toMatch(new RegExp(`^poll\\.${choice.id}\\.hint\\.`));
    expect(errors).toEqual([]);
  });
});
