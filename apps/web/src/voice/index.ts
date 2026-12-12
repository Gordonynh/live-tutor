export { VoiceClient, type SocketLike, type VoiceDeps, type VoiceOptions } from './VoiceClient';
export { FailoverVoice, type FailoverOptions } from './failover';
export { DEFAULTS as VOICE_DEFAULTS, type Tunables } from './machine';
export { speechSupported } from './speech';
export type { PlaybackPos, VoiceBridge, VoiceEvent, VoicePhase } from '../voiceBridge';
// v0.7 (docs/V05-ARCH.md §6, §9.3)
export type { UplinkAct, UplinkCtx, UplinkHandle } from './VoiceClient';
export { bargeVerdict, type BargeAct, type BargeFacts } from './bargeVerdict';
export { micPolicy, policyLine, type MicDecision, type MicPlay } from './micPolicy';
export { linkStep, type LinkEvent, type LinkState } from './link';
export { EchoGate, localEchoStore, memoryEchoStore, outputKey, type EchoVerdict, type PlaybackRef } from './echoGate';
export type { UplinkPlayback } from './uplink';
