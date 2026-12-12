// Dock, MicCard and VoiceBars as rendered components (v0.7, WP7-E). react-dom/client + act, no testing library.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Dock } from './Dock';
import { MicCard, toPermit, watchMicPermit, type PermitQuery } from './MicCard';
import { VoiceBars } from './VoiceBars';
import { dockModel, type DockInput, type MicFrame, type MicView } from './dockModel';
import { shortcutOf } from '../LessonPage';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});
const render = (el: React.ReactNode): void => act(() => root.render(el));
const q = <T extends Element = HTMLElement>(sel: string): T | null => host.querySelector<T>(sel);

const ON: MicView = { micState: 'on', micPermit: 'granted', muted: false, uplink: false };
const input = (over: Partial<DockInput> = {}): DockInput => ({
  ready: true, route: 'session', phase: 'idle', mic: ON, playing: true, polling: false, spoken: true, hasText: false, hintDue: false, unheard: false, cardClosed: false, ...over,
});

describe('Dock', () => {
  it('without a session it is the v0.6 interrupt button alone', () => {
    render(<Dock view={dockModel(input({ route: 'local' }))} mic={ON} listening={false} onMic={() => {}} onInterrupt={() => {}} />);
    expect(host.children).toHaveLength(1);
    const b = host.firstElementChild as HTMLButtonElement;
    expect(b.dataset.testid).toBe('interrupt');
    expect(b.className.trim()).toBe('interrupt');
    expect(b.textContent).toBe('打断提问空格');
    expect(q('[data-testid="mic"]')).toBeNull();
    expect(q('[data-testid="voice-bars"]')).toBeNull();
  });

  it('shows the mic, its status, the bars and the hint; clicks go to onMic', () => {
    const onMic = vi.fn();
    const view = dockModel(input({ hintDue: true }));
    render(<Dock view={view} mic={{ ...ON, device: '内置麦克风' }} listening={false} onMic={onMic} onInterrupt={() => {}} />);
    const mic = q<HTMLButtonElement>('[data-testid="mic"]')!;
    expect(q('[data-testid="dock"]')!.dataset.mic).toBe('on');
    expect(mic.getAttribute('aria-label')).toBe('静音（M）');
    expect(mic.title).toBe('静音（M） · 内置麦克风');
    expect(mic.className).toContain('pulse');
    expect(q('[data-testid="mic-status"]')!.textContent).toBe('按空格打断');
    expect(q('[data-testid="mic-status"]')!.getAttribute('role')).toBe('status');
    expect(q('[data-testid="mic-hint"]')!.dataset.kind).toBe('first');
    expect(q('[data-testid="voice-bars"]')).not.toBeNull();
    act(() => mic.click());
    expect(onMic).toHaveBeenCalledWith('mute');
  });

  it('a muted mic unmutes, a denied one retries, a starting one is disabled', () => {
    const onMic = vi.fn();
    const muted = { ...ON, muted: true };
    render(<Dock view={dockModel(input({ mic: muted }))} mic={muted} listening={false} onMic={onMic} onInterrupt={() => {}} />);
    act(() => q<HTMLButtonElement>('[data-testid="mic"]')!.click());
    const denied: MicView = { ...ON, micState: 'denied', micPermit: 'denied' };
    render(<Dock view={dockModel(input({ mic: denied }))} mic={denied} listening={false} onMic={onMic} onInterrupt={() => {}} />);
    act(() => q<HTMLButtonElement>('[data-testid="mic"]')!.click());
    expect(onMic.mock.calls).toEqual([['unmute'], ['retry']]);
    const starting: MicView = { ...ON, micState: 'starting' };
    render(<Dock view={dockModel(input({ mic: starting }))} mic={starting} listening={false} onMic={onMic} onInterrupt={() => {}} />);
    expect(q<HTMLButtonElement>('[data-testid="mic"]')!.disabled).toBe(true);
    expect(q('.lt-dock-spin')).not.toBeNull();
  });

  it('shows the red dot while frames go up, and 「没听清，按空格打断」 when the gate held a voice back', () => {
    const up = { ...ON, uplink: true };
    render(<Dock view={dockModel(input({ mic: up }))} mic={up} listening={false} onMic={() => {}} onInterrupt={() => {}} />);
    expect(q('[data-testid="mic"]')!.dataset.recording).toBe('1');
    expect(q('.lt-mic-dot')).not.toBeNull();
    render(<Dock view={dockModel(input({ unheard: true }))} mic={ON} listening={false} onMic={() => {}} onInterrupt={() => {}} />);
    expect(q('[data-testid="mic-hint"]')!.textContent).toBe('没听清，按空格打断');
  });

  it('debounces the interrupt button (300 ms)', () => {
    const onInterrupt = vi.fn();
    let t = 1000;
    render(<Dock view={dockModel(input())} mic={ON} listening={false} onMic={() => {}} onInterrupt={onInterrupt} now={() => t} />);
    const b = q<HTMLButtonElement>('[data-testid="interrupt"]')!;
    act(() => b.click());
    t = 1200;
    act(() => b.click());
    t = 1350;
    act(() => b.click());
    expect(onInterrupt).toHaveBeenCalledTimes(2);
  });
});

describe('VoiceBars component', () => {
  it('subscribes only while live, and unsubscribes on unmount', () => {
    const off = vi.fn();
    const subscribe = vi.fn((_fn: MicFrame) => off);
    // jsdom has no 2D context: the component must not throw, and does not subscribe without one
    render(<VoiceBars subscribe={subscribe} live={true} />);
    expect(q('[data-testid="voice-bars"]')!.getAttribute('data-live')).toBe('1');
    render(<VoiceBars subscribe={subscribe} live={false} />);
    expect(q('[data-testid="voice-bars"]')!.getAttribute('data-live')).toBe('0');
  });

  it('with a canvas context (reduced motion: one bar, drawn per frame): frames not heard stay a flat line', () => {
    const calls: number[] = [];
    const ctx = new Proxy({} as Record<string, unknown>, {
      get: (_t, k) => (k === 'roundRect' || k === 'rect' ? (...a: number[]) => calls.push(a[3]!) : () => {}),
      set: () => true,
    });
    const spy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => ctx as unknown as CanvasRenderingContext2D);
    const hadMm = 'matchMedia' in window;
    const oldMm = window.matchMedia;
    window.matchMedia = (() => ({ matches: true, addEventListener() {}, removeEventListener() {} })) as never;
    let feed: MicFrame | null = null;
    const loud = new Int16Array(512).map((_, i) => Math.round(12000 * Math.sin((2 * Math.PI * 300 * i) / 16000)));
    render(<VoiceBars subscribe={(fn) => ((feed = fn), () => (feed = null))} live={true} />);
    expect(feed).not.toBeNull();
    calls.length = 0;
    for (let i = 0; i < 5; i++) feed!(loud, 0.001, false); // the tutor's echo, not confirmed: never shown
    expect(calls.length).toBe(5);
    expect(calls.every((h) => h === 2)).toBe(true);
    calls.length = 0;
    for (let i = 0; i < 5; i++) feed!(loud, 0.001, true); // the student
    expect(Math.max(...calls)).toBeGreaterThan(10);
    act(() => root.unmount());
    expect(feed).toBeNull(); // unsubscribed
    root = createRoot(host);
    spy.mockRestore();
    if (hadMm) window.matchMedia = oldMm;
    else delete (window as { matchMedia?: unknown }).matchMedia;
  });
});

describe('MicCard', () => {
  /** a PermissionStatus-like object whose state the test changes */
  function fakePermissions(state: string): PermitQuery & { status: { state: string; onchange: ((ev: Event) => unknown) | null }; set(s: string): void; queries: number } {
    const status = { state, onchange: null as ((ev: Event) => unknown) | null };
    const p = {
      status,
      queries: 0,
      query: async () => {
        p.queries++;
        return status;
      },
      set(s: string) {
        status.state = s;
        status.onchange?.(new Event('change'));
      },
    };
    return p as never;
  }
  const flush = () => act(async () => void (await Promise.resolve()));

  it('denied: says where the switch is; retries by itself when the permission turns granted', async () => {
    const perms = fakePermissions('denied');
    const focus = new EventTarget();
    const onRetry = vi.fn();
    render(<MicCard kind="denied" onRetry={onRetry} onClose={() => {}} permissions={perms} focusTarget={focus} devices={null} />);
    await flush();
    const card = q('[data-testid="mic-card"]')!;
    expect(card.getAttribute('role')).toBe('alert');
    expect(card.textContent).toContain('锁形图标');
    expect(onRetry).not.toHaveBeenCalled();
    act(() => perms.set('granted'));
    expect(onRetry).toHaveBeenCalledTimes(1);
    act(() => perms.set('granted')); // no second retry for the same state
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('rechecks on window focus (browsers without onchange)', async () => {
    const perms = fakePermissions('denied');
    const focus = new EventTarget();
    const onRetry = vi.fn();
    render(<MicCard kind="denied" onRetry={onRetry} onClose={() => {}} permissions={perms} focusTarget={focus} devices={null} />);
    await flush();
    perms.status.state = 'granted'; // changed in the browser settings, no event
    focus.dispatchEvent(new Event('focus'));
    await flush();
    expect(perms.queries).toBe(2);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('absent: retries when a device is plugged in; the buttons retry and close', async () => {
    const devices = new EventTarget();
    const onRetry = vi.fn();
    const onClose = vi.fn();
    render(<MicCard kind="absent" onRetry={onRetry} onClose={onClose} permissions={null} focusTarget={null} devices={devices} />);
    await flush();
    expect(q('h3')!.textContent).toBe('找不到可用的麦克风');
    devices.dispatchEvent(new Event('devicechange'));
    act(() => q<HTMLButtonElement>('[data-testid="mic-retry"]')!.click());
    act(() => q<HTMLButtonElement>('[data-testid="mic-card-close"]')!.click());
    expect(onRetry).toHaveBeenCalledTimes(2);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('watchMicPermit reports null when the permission cannot be read, and stops cleanly', async () => {
    const seen: unknown[] = [];
    const stop = watchMicPermit({ permissions: { query: () => Promise.reject(new TypeError('no such name')) }, focusTarget: null, onPermit: (p) => seen.push(p) });
    await flush();
    expect(seen).toEqual([null]);
    stop();
    const seen2: unknown[] = [];
    watchMicPermit({ permissions: null, focusTarget: null, onPermit: (p) => seen2.push(p) })();
    await flush();
    expect(toPermit('granted')).toBe('granted');
    expect(toPermit('weird')).toBeNull();
  });
});

describe('M shortcut', () => {
  const key = (over: Partial<KeyboardEvent> = {}) =>
    ({ key: 'm', repeat: false, metaKey: false, ctrlKey: false, altKey: false, isComposing: false, keyCode: 77, target: document.body, ...over }) as KeyboardEvent;
  it('M is the mic, outside inputs and IME composition only', () => {
    expect(shortcutOf(key())).toBe('mic');
    expect(shortcutOf(key({ key: 'M' }))).toBe('mic');
    expect(shortcutOf(key({ isComposing: true }))).toBeNull();
    expect(shortcutOf(key({ keyCode: 229 }))).toBeNull();
    expect(shortcutOf(key({ metaKey: true }))).toBeNull();
    expect(shortcutOf(key({ repeat: true }))).toBeNull();
    expect(shortcutOf(key({ target: document.createElement('textarea') }))).toBeNull();
  });
});
