// v0.6 page pieces (WP6-F): prefs, NoticeStack, PollTimer, PollCard, Menu, and the lesson page's helpers.
// react-dom/client + act, no testing library (same as SettingsPage.test.tsx).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OpPoll, Poll, PollResult, Utt } from '@lt/contracts';
import { PREF_DEFAULTS, PREF_KEYS, readPref, readPrefs, syncLabel, toSpeed, toSyncMs, toVolume, writePref, type PrefStore } from './prefs';
import { NOTICE_MAX, NoticeStack, dropNotice, leftOf, noticeTitle, pausePausable, pushNotice, startPausable, type NoticeItem } from './NoticeStack';
import { PollTimer, elapsedOf, freezeCountdown, remainingOf, startCountdown, thawCountdown } from './PollTimer';
import { PollCard, cardOp, cardWritten, pickMarks, pollOfUtt, pollStem, pollsAfter, railMark, resultLine } from './PollCard';
import { Menu, SHORTCUTS } from './Menu';
import { EMPTY_TALLY, OFFLINE_POLL_LINE, imeEnter, shortcutOf, statusLabel, tallyLines } from '../LessonPage';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const store = (init: Record<string, string> = {}): PrefStore & { data: Map<string, string> } => {
  const data = new Map(Object.entries(init));
  return { data, getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, String(v)) };
};

describe('prefs (lt.pref.*)', () => {
  it('reads defaults when nothing or garbage is stored', () => {
    expect(readPrefs(store())).toEqual(PREF_DEFAULTS);
    expect(readPrefs(store({ 'lt.pref.speed': '2', 'lt.pref.volume': 'loud', 'lt.pref.syncMs': 'NaN' }))).toEqual(PREF_DEFAULTS);
    expect(readPrefs(null)).toEqual(PREF_DEFAULTS);
    const broken: PrefStore = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
    expect(readPrefs(broken)).toEqual(PREF_DEFAULTS);
    expect(writePref('volume', 0.5, broken)).toBe(0.5); // still applies to the page
  });

  it('speed must be exactly 1, 1.25 or 1.5', () => {
    expect(toSpeed('1.25')).toBe(1.25);
    expect(toSpeed(1.5)).toBe(1.5);
    for (const bad of ['1.2', 2, '', null, '1.5x', Infinity]) expect(toSpeed(bad)).toBe(1);
  });

  it('volume is clamped to [0, 1] in steps of 0.05', () => {
    expect(toVolume('0.42')).toBe(0.4);
    expect(toVolume(-3)).toBe(0);
    expect(toVolume(7)).toBe(1);
    expect(toVolume('0.975')).toBe(1);
    expect(toVolume(Infinity)).toBe(1);
  });

  it('syncMs is clamped to ±300 in steps of 10, never −0', () => {
    expect(toSyncMs('123')).toBe(120);
    expect(toSyncMs(-999)).toBe(-300);
    expect(toSyncMs(301)).toBe(300);
    expect(Object.is(toSyncMs(-4), 0)).toBe(true);
    expect(toSyncMs('x')).toBe(0);
    expect(syncLabel(40)).toBe('+40 ms');
    expect(syncLabel(-120)).toBe('−120 ms');
    expect(syncLabel(0)).toBe('0 ms');
  });

  it('writes the checked value under its key and reads it back', () => {
    const s = store();
    expect(writePref('syncMs', 47, s)).toBe(50);
    expect(s.data.get(PREF_KEYS.syncMs)).toBe('50');
    expect(writePref('speed', 1.3, s)).toBe(1);
    writePref('speed', 1.5, s);
    writePref('volume', 0.3, s);
    expect(readPrefs(s)).toEqual({ speed: 1.5, volume: 0.3, syncMs: 50 });
    expect(Object.values(PREF_KEYS).every((k) => k.startsWith('lt.pref.'))).toBe(true);
    expect(readPref('volume', store({ 'lt.pref.volume': ' ' }))).toBe(1);
  });
});

describe('NoticeStack', () => {
  const n = (id: number, code = 'model_fallback', text = 't', at = id * 20_000): NoticeItem => ({ id, code, text, at });

  it('keeps the newest five, drops a fresh duplicate, removes by id', () => {
    let l: NoticeItem[] = [];
    for (let i = 1; i <= 7; i++) l = pushNotice(l, n(i, 'vet_cut', `x${i}`));
    expect(l.map((x) => x.id)).toEqual([3, 4, 5, 6, 7]);
    expect(l).toHaveLength(NOTICE_MAX);
    const dup = pushNotice([n(1, 'tts_silent', 'a', 1000)], n(2, 'tts_silent', 'a', 5000));
    expect(dup.map((x) => x.id)).toEqual([2]);
    const late = pushNotice([n(1, 'tts_silent', 'a', 1000)], n(2, 'tts_silent', 'a', 30_000));
    expect(late.map((x) => x.id)).toEqual([1, 2]);
    expect(dropNotice(late, 1).map((x) => x.id)).toEqual([2]);
  });

  it('a pausable countdown only shrinks while it runs', () => {
    let p = startPausable({ remaining: 6000, since: null }, 1000);
    expect(leftOf(p, 3000)).toBe(4000);
    p = pausePausable(p, 3000);
    expect(leftOf(p, 99_000)).toBe(4000); // hovered: frozen
    p = startPausable(p, 100_000);
    expect(leftOf(p, 101_000)).toBe(3000);
  });

  it('titles come from the code; unknown codes still read', () => {
    expect(noticeTitle('prep_tail')).toBe('这节课只备到这里');
    expect(noticeTitle('something_new')).toBe('提示');
  });

  describe('rendered', () => {
    let host: HTMLDivElement;
    let root: Root;
    beforeEach(() => {
      vi.useFakeTimers();
      host = document.createElement('div');
      document.body.append(host);
      root = createRoot(host);
    });
    afterEach(() => {
      act(() => root.unmount());
      host.remove();
      vi.useRealTimers();
    });

    it('goes away by itself, stays while hovered, Esc and × remove it', () => {
      const closed: number[] = [];
      const items = [n(1, 'vet_cut', '有一步没能核对清楚'), n(2, 'model_fallback', '换成了预先准备的回答')];
      act(() => root.render(<NoticeStack items={items} onClose={(id) => closed.push(id)} ms={1000} />));
      const cards = host.querySelectorAll<HTMLElement>('[data-testid="notice"]');
      expect(cards).toHaveLength(2);
      expect(cards[0]!.getAttribute('role')).toBe('alert'); // a warning
      expect(cards[1]!.getAttribute('role')).toBe('status');
      act(() => void cards[0]!.dispatchEvent(new MouseEvent('mouseenter')));
      act(() => vi.advanceTimersByTime(1500));
      expect(closed).toEqual([2]); // the hovered one stayed
      act(() => void cards[0]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
      expect(closed).toEqual([2, 1]);
      act(() => cards[1]!.querySelector('button')!.click());
      expect(closed).toEqual([2, 1, 2]);
    });
  });
});

describe('PollTimer countdown', () => {
  it('freezes while typing and goes on from where it stopped', () => {
    let c = startCountdown(30_000, 1000);
    expect(remainingOf(c, 11_000)).toBe(20_000);
    c = freezeCountdown(c, 11_000);
    expect(remainingOf(c, 50_000)).toBe(20_000);
    expect(freezeCountdown(c, 60_000)).toBe(c);
    c = thawCountdown(c, 60_000);
    expect(remainingOf(c, 65_000)).toBe(15_000);
    expect(elapsedOf(c, 1e9)).toBe(30_000);
    expect(remainingOf(c, 1e9)).toBe(0);
    expect(startCountdown(0, 0).total).toBe(30_000); // no wait given: 30 s
    expect(startCountdown(1, 0).epoch).not.toBe(startCountdown(1, 0).epoch);
  });

  it('renders a ring with a negative delay, paused when frozen; reduced motion shows seconds', () => {
    const host = document.createElement('div');
    const root = createRoot(host);
    const now = Date.now();
    const c = { total: 30_000, used: 12_000, since: now, epoch: 991 };
    act(() => root.render(<PollTimer countdown={c} reduced={false} />));
    const ring = host.querySelector<SVGCircleElement>('.ring')!;
    expect(ring.style.animationDuration).toBe('30s');
    expect(parseFloat(ring.style.animationDelay)).toBeLessThanOrEqual(-12);
    expect(ring.style.animationPlayState).toBe('running');
    expect(host.querySelector('[role="timer"]')!.textContent).toContain('该你了：说出答案，或打字');
    act(() => root.render(<PollTimer countdown={{ ...c, since: null }} reduced={false} />));
    expect(host.querySelector<SVGCircleElement>('.ring')!.style.animationPlayState).toBe('paused');
    expect(host.querySelector('[data-testid="poll-timer"]')!.getAttribute('data-frozen')).toBe('1');
    act(() => root.render(<PollTimer countdown={{ ...c, epoch: 992 }} reduced />));
    expect(host.querySelector('.ring')).toBeNull();
    expect(host.textContent).toMatch(/还剩 1[78] 秒/);
    act(() => root.unmount());
  });
});

// ---------------------------------------------------------------- PollCard

const utt = (id: string, say: string, ops: Utt['ops'] = [], dur = 2000): Utt => ({ id, say, audio: null, dur, timing: 'interp', times: [], ops });
const card: OpPoll = {
  id: 'poll.k2.ask.u1.1', at: 0, t: 0, dur: 1200, k: 'poll', poll: 'k2',
  stem: [{ t: 'text', s: '单调减区间是哪一个？' }],
  opts: [
    { letter: 'A', tex: '(-1,1)', spoken: '负一到一的开区间' },
    { letter: 'B', tex: '(1,+\\infty)', spoken: '一到正无穷' },
    { letter: 'C', tex: '(-\\infty,-1)', spoken: '负无穷到负一' },
  ],
};
const open: Poll = { id: 'k1', after: 'b2', kind: 'open', wait_ms: 20_000, ask: [utt('poll.k1.ask.u1', '那你来算一下，极小值点是多少？')], hint: [utt('poll.k1.hint.u1', '提示一下：看导数的符号。')] };
const choice: Poll = { id: 'k2', after: 'b3', kind: 'choice', wait_ms: 30_000, ask: [utt('poll.k2.ask.u1', '单调减区间是哪一个？', [card])], hint: [utt('poll.k2.hint.u1', '再看看导数的符号。')], opts: card.opts };
const res = (r: Partial<PollResult>): PollResult => ({ t: 'poll.result', poll: 'k2', outcome: 'wrong', play: 'hint', tries: 1, ...r });

describe('poll helpers', () => {
  it('finds polls, the card op, the stem and the poll of a sentence', () => {
    const lesson = { polls: [open, choice] } as unknown as Parameters<typeof pollsAfter>[0];
    expect(pollsAfter(lesson, 'b3').map((p) => p.id)).toEqual(['k2']);
    expect(pollsAfter(lesson, 'b1')).toEqual([]);
    expect(pollsAfter(null, 'b3')).toEqual([]);
    expect(cardOp(choice)?.utt).toBe('poll.k2.ask.u1');
    expect(cardOp(open)).toBeNull();
    expect(pollStem(open)).toEqual([{ t: 'text', s: '那你来算一下，极小值点是多少？' }]);
    expect(pollOfUtt('poll.k2.reveal.u1')).toBe('k2');
    expect(pollOfUtt('b3.u1')).toBeNull();
    expect(pollOfUtt(null)).toBeNull();
  });

  it('the card can be pressed only once written out', () => {
    expect(cardWritten(choice, 'poll.k2.ask.u1', 600)).toBe(false);
    expect(cardWritten(choice, 'poll.k2.ask.u1', 1200)).toBe(true);
    expect(cardWritten(choice, 'poll.k2.hint.u1', 0)).toBe(true);
    expect(cardWritten(choice, 'b3.u4', 99_999)).toBe(false);
    expect(cardWritten(open, null, 0)).toBe(true);
  });

  it('rail marks, tick / cross by pick, announcements', () => {
    expect(railMark({ outcome: 'right', play: 'right', tries: 0 })).toBe('right');
    expect(railMark({ outcome: 'right', play: 'right', tries: 1 })).toBe('hinted');
    expect(railMark({ outcome: 'wrong', play: 'reveal', tries: 2 })).toBe('revealed');
    expect(railMark({ outcome: 'timeout', play: 'reveal', tries: 2 })).toBe('revealed');
    expect(railMark({ outcome: 'skipped', play: 'reveal', tries: 0 })).toBe('skipped');
    expect(railMark({ outcome: 'wrong', play: 'hint', tries: 1 })).toBeNull();
    expect(railMark({ outcome: 'question', play: 'none', tries: 0 })).toBeNull();
    expect(pickMarks([res({ pick: 'B' }), res({ outcome: 'right', play: 'right', pick: 'C' }), res({ outcome: 'unclear', play: 'none' })])).toEqual({ B: 'wrong', C: 'right' });
    expect(resultLine({ outcome: 'right', play: 'right' })).toBe('回答正确');
    expect(resultLine({ outcome: 'wrong', play: 'hint' })).toBe('回答错误，再想想');
  });

  describe('rendered card', () => {
    let host: HTMLDivElement;
    let root: Root;
    beforeEach(() => {
      host = document.createElement('div');
      document.body.append(host);
      root = createRoot(host);
    });
    afterEach(() => {
      act(() => root.unmount());
      host.remove();
    });
    const opt = (l: string) => host.querySelector<HTMLButtonElement>(`button[data-letter="${l}"]`)!;

    it('options are buttons, pressable only when written and waiting; a cross after a wrong pick', () => {
      const picks: string[] = [];
      const draw = (p: Partial<Parameters<typeof PollCard>[0]>) =>
        act(() => root.render(<PollCard poll={choice} written waiting results={[]} pending={null} onPick={(l) => picks.push(l)} {...p} />));
      draw({ written: false });
      const group = host.querySelector('[role="group"]')!;
      expect(group.getAttribute('aria-label')).toBe('单调减区间是哪一个？');
      expect(host.querySelectorAll('button.opt')).toHaveLength(3);
      expect(opt('A').disabled).toBe(true);
      expect(opt('B').getAttribute('aria-label')).toBe('B. 一到正无穷');
      draw({});
      expect(opt('B').disabled).toBe(false);
      act(() => opt('B').click());
      expect(picks).toEqual(['B']);
      draw({ pending: 'B', waiting: false });
      expect(opt('B').getAttribute('aria-pressed')).toBe('true');
      expect(opt('A').disabled).toBe(true);
      draw({ results: [res({ pick: 'B' })] });
      expect(opt('B').dataset.mark).toBe('wrong');
      expect(opt('B').disabled).toBe(true); // a judged wrong option stays crossed
      expect(opt('A').disabled).toBe(false); // the second try
      expect(opt('B').querySelector('svg.mark path')).not.toBeNull();
      expect(host.querySelector('[data-testid="poll-live"]')!.textContent).toBe('回答错误，再想想');
      draw({ results: [res({ pick: 'B' }), res({ outcome: 'right', play: 'right', tries: 1, pick: 'A' })] });
      expect(opt('A').dataset.mark).toBe('right');
      expect(opt('C').disabled).toBe(true); // over
      expect(host.querySelector('[data-testid="poll-live"]')!.textContent).toBe('回答正确');
    });

    it('an open poll shows its question and how to answer, and the offline remark', () => {
      act(() => root.render(<PollCard poll={open} written waiting results={[]} pending={null} onPick={() => {}} remark={OFFLINE_POLL_LINE} />));
      expect(host.textContent).toContain('极小值点是多少');
      expect(host.textContent).toContain('说出答案');
      expect(host.querySelector('[data-testid="poll-remark"]')!.textContent).toBe(OFFLINE_POLL_LINE);
      expect(host.querySelectorAll('button.opt')).toHaveLength(0);
    });
  });
});

// ---------------------------------------------------------------- Menu

describe('Menu', () => {
  let host: HTMLDivElement;
  let root: Root;
  beforeEach(() => {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
  });

  it('offers only the speeds that exist, and keeps the slider keys to itself', () => {
    const got: string[] = [];
    act(() =>
      root.render(
        <Menu prefs={{ speed: 1, volume: 0.8, syncMs: 40 }} speeds={[1, 1.5]} onSpeed={(s) => got.push(`speed ${s}`)} onVolume={(v) => got.push(`vol ${v}`)} onSyncMs={(ms) => got.push(`sync ${ms}`)} />,
      ),
    );
    expect(host.querySelector('.panel')).toBeNull();
    act(() => host.querySelector<HTMLButtonElement>('[data-testid="menu-open"]')!.click());
    const speed = (s: string) => host.querySelector<HTMLButtonElement>(`button[data-speed="${s}"]`)!;
    expect(speed('1').getAttribute('aria-checked')).toBe('true');
    expect(speed('1.25').disabled).toBe(true);
    act(() => speed('1.5').click());
    expect(got).toEqual(['speed 1.5']);
    expect(host.textContent).toContain('80%');
    expect(host.textContent).toContain('+40 ms');
    // reset is a button; a key in the slider does not reach the page
    const seen: string[] = [];
    const onWin = (e: KeyboardEvent) => seen.push(e.key);
    window.addEventListener('keydown', onWin); // the page's shortcut listener sits on window
    act(() => void host.querySelector('[data-testid="menu-sync"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })));
    expect(seen).toEqual([]);
    window.removeEventListener('keydown', onWin);
    act(() => [...host.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent === '重置')!.click());
    expect(got).toContain('sync 0');
    expect(SHORTCUTS.map((s) => s.key)).toEqual(['空格', 'P', 'T', 'Esc']);
    // Esc closes it
    act(() => void host.querySelector('.panel')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
    expect(host.querySelector('.panel')).toBeNull();
  });
});

// ---------------------------------------------------------------- lesson page helpers

describe('lesson page helpers', () => {
  const key = (k: Partial<KeyboardEvent> & { target?: EventTarget | null }) =>
    ({ key: 'p', repeat: false, metaKey: false, ctrlKey: false, altKey: false, isComposing: false, keyCode: 80, target: document.body, ...k }) as KeyboardEvent;

  it('P and T act outside inputs only, never with modifiers or during IME composition', () => {
    expect(shortcutOf(key({}))).toBe('play');
    expect(shortcutOf(key({ key: 'T' }))).toBe('type');
    expect(shortcutOf(key({ key: 'x' }))).toBeNull();
    expect(shortcutOf(key({ ctrlKey: true }))).toBeNull();
    expect(shortcutOf(key({ repeat: true }))).toBeNull();
    expect(shortcutOf(key({ isComposing: true }))).toBeNull();
    expect(shortcutOf(key({ keyCode: 229 }))).toBeNull();
    expect(shortcutOf(key({ target: document.createElement('input') }))).toBeNull();
    const ce = document.createElement('div');
    ce.contentEditable = 'true';
    Object.defineProperty(ce, 'isContentEditable', { value: true });
    expect(shortcutOf(key({ target: ce }))).toBeNull();
  });

  it('Enter that commits an IME composition is not a send', () => {
    expect(imeEnter({ key: 'Enter', isComposing: true, keyCode: 13 })).toBe(true);
    expect(imeEnter({ key: 'Enter', isComposing: false, keyCode: 229 })).toBe(true);
    expect(imeEnter({ key: 'Enter', isComposing: false, keyCode: 13 })).toBe(false);
    expect(imeEnter({ key: 'a', isComposing: true, keyCode: 229 })).toBe(false);
  });

  it('status words and the post-lesson tally', () => {
    expect(statusLabel('polling', 'idle', true)).toBe('等你回答');
    expect(statusLabel('playing', 'idle', false, true)).toBe('想一想…');
    expect(statusLabel('playing', 'listening', true)).toBe('在听…');
    expect(statusLabel('ended', 'idle')).toBe('讲完了');
    expect(tallyLines(EMPTY_TALLY)).toEqual(['提问 0 次']);
    expect(tallyLines({ asked: 3, branches: 2, polls: 2, right: 1, hinted: 1 })).toEqual(['提问 3 次，其中 2 次用了预先准备的回答', '课堂提问 2 道：答对 2 道（1 道是提示后答对）']);
  });
});
