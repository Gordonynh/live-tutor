// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Sources: web/features/chat/trace/model.ts, web/features/chat/trace/selectors.ts. Changes: a pure reducer over our
// SSE events (contracts.agent `AgentEvent`) instead of selectors over upstream stream events; the server already let
// text through paragraph by paragraph and dropped thinking, so a round is just its paragraphs plus its tool rows; the
// streaming mode keeps only the states our events can show (thinking / exploring / responding / waiting / done);
// cards are placed where they arrived and replaced in place when the same card comes back (a grade, the answers).
//
// WP13-8 (docs/V13-ARCH.md §4.4, §7.1, §7.2): one turn of the agent loop in the order the thread draws it — each
// round's text, its tool rows, the cards — and the turn's state (stage, the ask it waits on, why it ended). Events
// are applied once: a resumed stream that repeats a `seq` changes nothing.
import type { AgentCard, AgentErrorCode, AgentEvent, AgentMode, DoneReason, ParaEv, ProgressEv, VetMark } from '@lt/contracts';
import { applyToolEvent, type ToolState } from './toolEvent';
import { handoffKey, handoffOf } from './handoff';

export type TurnItem =
  | { kind: 'text'; round: number; paras: ParaEv[] }
  | { kind: 'tools'; round: number; calls: string[] }
  | { kind: 'card'; key: string; messageId: number | null; card: AgentCard };

export interface TurnState {
  turnId: string | null;
  /** the student's message that started the turn */
  messageId: number | null;
  mode: AgentMode | null;
  /** the last seq applied (-1 before the first event) */
  lastSeq: number;
  items: TurnItem[];
  tools: ToolState[];
  marks: VetMark[];
  /** the loop stage running now ("exploring", "responding"), null between stages */
  stage: string | null;
  progress: ProgressEv | null;
  /** call id of the ask card the turn waits on */
  waiting: string | null;
  /** the reply message, once stored */
  result: number | null;
  error: AgentErrorCode | null;
  done: DoneReason | null;
  /** the round of the latest paragraph (tool rows after it belong to it) */
  round: number;
}

export const emptyTurn = (): TurnState => ({
  turnId: null,
  messageId: null,
  mode: null,
  lastSeq: -1,
  items: [],
  tools: [],
  marks: [],
  stage: null,
  progress: null,
  waiting: null,
  result: null,
  error: null,
  done: null,
  round: 0,
});

/** What makes two cards "the same card" (a later copy replaces the earlier one in place). */
export function cardKey(card: AgentCard, messageId: number | null | undefined, seq: number): string {
  switch (card.kind) {
    case 'quiz':
    case 'check':
      return `q:${card.question_id}`;
    case 'ask':
      return `a:${card.call_id}`;
    case 'lesson':
      return `l:${card.lesson_id}`;
    case 'handoff': {
      const h = handoffOf(card);
      return h ? `h:${handoffKey(h)}` : `s:${seq}`;
    }
    default:
      return messageId != null ? `m:${messageId}` : `s:${seq}`;
  }
}

function addPara(items: TurnItem[], e: ParaEv): TurnItem[] {
  // a paragraph already shown (same index) never changes: a repeat is ignored
  if (items.some((it) => it.kind === 'text' && it.paras.some((p) => p.index === e.index))) return items;
  const last = items[items.length - 1];
  if (last?.kind === 'text' && last.round === e.round) return [...items.slice(0, -1), { ...last, paras: [...last.paras, e] }];
  return [...items, { kind: 'text', round: e.round, paras: [e] }];
}

/** Applies one event (pure). Events at or below `lastSeq` are ignored, so replays and resumed streams are safe. */
export function reduceTurn(s: TurnState, e: AgentEvent): TurnState {
  if (typeof e.seq !== 'number' || e.seq <= s.lastSeq) return s;
  const n: TurnState = { ...s, lastSeq: e.seq };
  switch (e.t) {
    case 'turn':
      return { ...n, turnId: e.turn_id, messageId: e.message_id ?? null, mode: e.mode };
    case 'stage':
      return { ...n, stage: e.state === 'start' ? e.stage : n.stage === e.stage ? null : n.stage };
    case 'para':
      return { ...n, items: addPara(n.items, e), round: e.round, waiting: null };
    case 'marks': {
      const seen = new Set(n.marks.map((m) => `${m.para}\u0000${m.tex}`));
      return { ...n, marks: [...n.marks, ...e.marks.filter((m) => !seen.has(`${m.para}\u0000${m.tex}`))] };
    }
    case 'tool': {
      const known = n.tools.some((r) => r.call_id === e.call_id);
      const tools = applyToolEvent(n.tools, e);
      if (known) return { ...n, tools };
      const last = n.items[n.items.length - 1];
      const items: TurnItem[] =
        last?.kind === 'tools' && last.round === n.round ? [...n.items.slice(0, -1), { ...last, calls: [...last.calls, e.call_id] }] : [...n.items, { kind: 'tools', round: n.round, calls: [e.call_id] }];
      return { ...n, tools, items };
    }
    case 'tool_done': {
      const known = n.tools.some((r) => r.call_id === e.call_id);
      const tools = applyToolEvent(n.tools, e);
      if (known) return { ...n, tools };
      return { ...n, tools, items: [...n.items, { kind: 'tools', round: n.round, calls: [e.call_id] }] };
    }
    case 'card': {
      const key = cardKey(e.card, e.message_id, e.seq);
      const at = n.items.findIndex((it) => it.kind === 'card' && it.key === key);
      const item: TurnItem = { kind: 'card', key, messageId: e.message_id ?? null, card: e.card };
      if (at < 0) return { ...n, items: [...n.items, item] };
      const items = n.items.slice();
      const old = items[at] as Extract<TurnItem, { kind: 'card' }>;
      items[at] = { ...item, messageId: item.messageId ?? old.messageId };
      return { ...n, items };
    }
    case 'progress':
      return { ...n, progress: e };
    case 'wait':
      return { ...n, waiting: e.call_id };
    case 'result':
      return { ...n, result: e.message_id };
    case 'error':
      return { ...n, error: e.code };
    case 'done':
      return { ...n, done: e.reason, stage: null, waiting: null, progress: null };
    default:
      return n;
  }
}

/** Marks an ask card answered (the server stores the answers but does not send the card again). */
export function answerAsk(s: TurnState, callId: string, answers: { question_id: string; text: string }[]): TurnState {
  let hit = false;
  const items = s.items.map((it) => {
    if (it.kind !== 'card' || it.card.kind !== 'ask' || it.card.call_id !== callId) return it;
    hit = true;
    return { ...it, card: { ...it.card, answers } };
  });
  return hit ? { ...s, items, waiting: s.waiting === callId ? null : s.waiting } : s;
}

export const turnOf = (events: readonly AgentEvent[], from: TurnState = emptyTurn()): TurnState => events.reduce(reduceTurn, from);

/** The cards of a turn, in place order. */
export const turnCards = (s: TurnState): AgentCard[] => s.items.flatMap((it) => (it.kind === 'card' ? [it.card] : []));

export interface Round {
  round: number;
  paras: ParaEv[];
  tools: ToolState[];
}

/** The turn split into rounds: each round's paragraphs and tool rows (cards left out). */
export function roundsOf(s: TurnState): Round[] {
  const by = new Map<number, Round>();
  const get = (r: number): Round => {
    let x = by.get(r);
    if (!x) by.set(r, (x = { round: r, paras: [], tools: [] }));
    return x;
  };
  for (const it of s.items) {
    if (it.kind === 'text') get(it.round).paras.push(...it.paras);
    else if (it.kind === 'tools') get(it.round).tools.push(...it.calls.map((c) => s.tools.find((t) => t.call_id === c)!).filter(Boolean));
  }
  return [...by.values()].sort((a, b) => a.round - b.round);
}

/** The text of the turn so far, paragraphs joined by blank lines. */
export const turnText = (s: TurnState): string =>
  s.items
    .flatMap((it) => (it.kind === 'text' ? it.paras.map((p) => p.text) : []))
    .join('\n\n');

/** The vet marks of one paragraph. */
export const marksFor = (marks: readonly VetMark[], para: number): VetMark[] => marks.filter((m) => m.para === para);

export type StreamingMode = 'thinking' | 'exploring' | 'responding' | 'waiting' | 'done';

/** What the turn is doing now (upstream detectStreamingMode, reduced to what our events show). */
export function streamingMode(s: TurnState): StreamingMode {
  if (s.done) return 'done';
  if (s.waiting) return 'waiting';
  if (s.tools.some((t) => t.ok === null)) return 'exploring';
  if (s.stage === 'exploring') return 'exploring';
  const last = s.items[s.items.length - 1];
  if (s.stage === 'responding' || last?.kind === 'text') return 'responding';
  return 'thinking';
}

export const MODE_TEXT: Readonly<Record<StreamingMode, string>> = {
  thinking: '老师在想…',
  exploring: '老师在查…',
  responding: '老师在写…',
  waiting: '等你回答上面的问题',
  done: '',
};
