// dockModel, legacyMic and the small helpers (v0.7 acceptance 4: the dock's view model, table-driven).
import { describe, expect, it } from 'vitest';
import {
  MIC_NONE,
  UNHEARD_TEXT,
  buttonGate,
  dockModel,
  hasDockVoice,
  legacyMic,
  micClick,
  micTitle,
  type DockInput,
  type DockView,
  type LegacyMicInput,
  type MicView,
} from './dockModel';

const ON: MicView = { micState: 'on', micPermit: 'granted', muted: false, uplink: false };
const base: DockInput = {
  ready: true,
  route: 'session',
  phase: 'idle',
  mic: ON,
  playing: true,
  polling: false,
  spoken: true,
  hasText: false,
  hintDue: false,
  unheard: false,
  cardClosed: false,
};
const dock = (over: Partial<DockInput> = {}, mic: Partial<MicView> = {}): DockView => dockModel({ ...base, ...over, mic: { ...ON, ...(over.mic ?? {}), ...mic } });

describe('dockModel', () => {
  // [case, input overrides, mic overrides, expected subset]
  const rows: [string, Partial<DockInput>, Partial<MicView>, Partial<DockView>][] = [
    // ---- the v0.6 dock: no mic button at all
    ['not ready', { ready: false }, {}, { mic: 'hidden', interruptEnabled: false, bars: false, card: 'none', muteKey: false }],
    ['local route', { route: 'local' }, {}, { mic: 'hidden', interruptEnabled: true, interruptText: '打断提问' }],
    ['not connected yet', { route: null, phase: 'off' }, {}, { mic: 'hidden', interruptEnabled: false }],
    ['no microphone wanted', {}, { micState: 'off' }, { mic: 'hidden', bars: false, muteKey: false }],
    // ---- denied / absent
    ['denied', {}, { micState: 'denied', micPermit: 'denied' }, { mic: 'denied', micEnabled: true, micLabel: '重试麦克风', micText: '麦克风不可用', card: 'denied', bars: false, muteKey: false, recording: false }],
    ['absent', {}, { micState: 'denied', micPermit: 'absent' }, { mic: 'denied', card: 'absent' }],
    ['denied, card closed', { cardClosed: true }, { micState: 'denied', micPermit: 'denied' }, { mic: 'denied', card: 'none' }],
    ['denied while polling: no your-turn ring', { polling: true, playing: false }, { micState: 'denied', micPermit: 'denied' }, { yourTurn: false, interruptText: '说答案' }],
    // ---- starting
    ['starting', {}, { micState: 'starting', micPermit: 'prompt' }, { mic: 'starting', micEnabled: false, micLabel: '麦克风启动中', micText: '麦克风启动中', bars: true, barsLive: false, muteKey: false }],
    // ---- on
    ['on, playing, not uplinking', {}, {}, { mic: 'on', micEnabled: true, micLabel: '静音（M）', micText: '按空格打断', recording: false, bars: true, barsLive: true, muteKey: true }],
    ['on, paused', { playing: false }, {}, { micText: '有问题直接说' }],
    ['on, uplinking', {}, { uplink: true }, { recording: true, micText: '在听' }],
    ['on, nothing recognises speech', { spoken: false }, {}, { micText: '只能打字提问' }],
    ['on, polling', { polling: true, playing: false }, {}, { yourTurn: true, micText: '轮到你了，直接说', interruptText: '说答案' }],
    ['on, polling, answer being taken', { polling: true, playing: false }, { uplink: true }, { yourTurn: false, recording: true, micText: '在听' }],
    ['on, polling, listening', { polling: true, playing: false, phase: 'listening' }, {}, { yourTurn: false, interruptText: '说完了' }],
    ['on, listening to a question', { phase: 'listening' }, {}, { interruptText: '继续讲' }],
    ['on, voice layer off', { phase: 'off' }, {}, { micEnabled: false, muteKey: false, interruptEnabled: false }],
    // ---- muted
    ['muted (state)', {}, { micState: 'muted', muted: true }, { mic: 'muted', micLabel: '取消静音（M）', micText: '麦克风已关', barsLive: false, recording: false }],
    ['muted flag on an on state', {}, { muted: true }, { mic: 'muted' }],
    ['muted uplink is never shown as recording', {}, { muted: true, uplink: true }, { recording: false }],
    ['muted while polling', { polling: true, playing: false }, { micState: 'muted', muted: true }, { yourTurn: true, micText: '轮到你了，按 M 打开麦克风' }],
    // ---- hints
    ['first-time hint', { hintDue: true }, {}, { hint: { kind: 'first', text: '有问题直接说，或按空格打断' }, pulse: true }],
    ['first-time hint, muted', { hintDue: true }, { muted: true }, { hint: { kind: 'first', text: '点这里打开麦克风' }, pulse: true }],
    ['first-time hint not while recording', { hintDue: true }, { uplink: true }, { hint: null, pulse: false }],
    ['first-time hint not while typing', { hintDue: true, hasText: true }, {}, { hint: null }],
    ['first-time hint not without a session', { hintDue: true, route: 'local' }, {}, { hint: null, pulse: false }],
    ['unheard while playing', { unheard: true }, {}, { hint: { kind: 'unheard', text: UNHEARD_TEXT }, pulse: false }],
    ['unheard wins over the first-time hint', { unheard: true, hintDue: true }, {}, { hint: { kind: 'unheard', text: UNHEARD_TEXT } }],
    ['unheard only while the tutor plays', { unheard: true, playing: false }, {}, { hint: null }],
    ['unheard not when muted', { unheard: true }, { muted: true }, { hint: null }],
    ['unheard not when the interrupt cannot work', { unheard: true, phase: 'off' }, {}, { hint: null }],
  ];
  it.each(rows)('%s', (_name, over, mic, want) => {
    expect(dock(over, mic)).toMatchObject(want);
  });

  it('interrupt texts are the v0.6 ones', () => {
    expect(dock({ phase: 'idle', polling: false }).interruptText).toBe('打断提问');
    expect(dock({ phase: 'idle', polling: true }).interruptText).toBe('说答案');
    expect(dock({ phase: 'listening', polling: false }).interruptText).toBe('继续讲');
    expect(dock({ phase: 'listening', polling: true }).interruptText).toBe('说完了');
    expect(dock({ route: 'local', phase: 'listening' }).interruptText).toBe('继续讲');
  });
});

describe('micClick / micTitle / buttonGate', () => {
  it('maps the button to retry / mute / unmute', () => {
    expect(micClick(dock({}, { micState: 'denied', micPermit: 'denied' }), { ...ON, micState: 'denied' })).toBe('retry');
    expect(micClick(dock(), ON)).toBe('mute');
    expect(micClick(dock({}, { muted: true }), { ...ON, muted: true })).toBe('unmute');
    expect(micClick(dock({}, { micState: 'muted' }), { ...ON, micState: 'muted' })).toBe('unmute');
    expect(micClick(dock({}, { micState: 'starting' }), ON)).toBeNull();
    expect(micClick(dock({ phase: 'off' }), ON)).toBeNull();
    expect(micClick(dock({ route: 'local' }), ON)).toBeNull();
  });
  it('adds the device to the title, never on a denied button', () => {
    expect(micTitle(dock(), { ...ON, device: '内置麦克风' })).toBe('静音（M） · 内置麦克风');
    expect(micTitle(dock(), ON)).toBe('静音（M）');
    expect(micTitle(dock({}, { micState: 'denied' }), { ...ON, micState: 'denied', device: 'x' })).toBe('重试麦克风');
  });
  it('debounces clicks 300 ms apart', () => {
    expect(buttonGate(null, 1000)).toBe(true);
    expect(buttonGate(1000, 1299)).toBe(false);
    expect(buttonGate(1000, 1300)).toBe(true);
  });
});

describe('legacyMic (a v0.6 voice layer)', () => {
  const li: LegacyMicInput = { route: 'session', wanted: true, caps: null, micError: null, permit: null, phase: 'idle' };
  const rows: [string, Partial<LegacyMicInput>, Partial<MicView>][] = [
    ['local route', { route: 'local' }, { micState: 'off' }],
    ['no route yet', { route: null }, { micState: 'off' }],
    ['?mic=0', { wanted: false, caps: { asr: true, vad: false } }, { micState: 'off' }],
    ['waiting for the microphone', {}, { micState: 'starting', micPermit: 'prompt' }],
    ['granted, recogniser there', { caps: { asr: true, vad: false } }, { micState: 'on', micPermit: 'granted', uplink: false }],
    ['listening = uplink', { caps: { asr: true, vad: false }, phase: 'listening' }, { micState: 'on', uplink: true }],
    ['no recogniser', { caps: { asr: false, vad: false } }, { micState: 'off' }],
    ['refused', { micError: 'NotAllowedError: Permission denied' }, { micState: 'denied', micPermit: 'denied' }],
    ['no device', { micError: 'NotFoundError: Requested device not found' }, { micState: 'denied', micPermit: 'absent' }],
    ['browser says denied', { micError: 'whatever', permit: 'denied' }, { micState: 'denied', micPermit: 'denied' }],
    ['granted but the device failed', { micError: 'NotReadableError: busy', permit: 'granted' }, { micState: 'denied', micPermit: 'absent' }],
    ['permission known before the prompt', { permit: 'prompt' }, { micState: 'starting', micPermit: 'prompt' }],
  ];
  it.each(rows)('%s', (_n, over, want) => expect(legacyMic({ ...li, ...over })).toMatchObject(want));
  it('starts from MIC_NONE when there is nothing to show', () => {
    expect(legacyMic({ ...li, route: 'local' })).toEqual({ ...MIC_NONE, micPermit: 'prompt' });
  });
});

describe('hasDockVoice', () => {
  it('needs every member', () => {
    const v = { mic: ON, setMuted() {}, reopenMic() {}, onMic: () => () => {}, onFrame: () => () => {} };
    expect(hasDockVoice(v)).toBe(true);
    expect(hasDockVoice({ ...v, onFrame: undefined })).toBe(false);
    expect(hasDockVoice({ ...v, mic: null })).toBe(false);
    expect(hasDockVoice(null)).toBe(false);
    expect(hasDockVoice('voice')).toBe(false);
  });
});
