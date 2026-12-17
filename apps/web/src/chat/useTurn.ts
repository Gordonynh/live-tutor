// The agent turn the open session is running (WP13-8, docs/V13-ARCH.md §4.4, §7.4): sends the student's message as a
// turn, folds its events into a `TurnState` for the thread, reads on after a broken stream or a reload, answers the
// waiting `ask_user` card, stops the turn. Once the turn is over the thread's stored messages take over: `reload`
// fetches them and only then is the live turn dropped, so nothing flickers away. One live turn per page, the open
// session's; leaving the session stops reading (the turn runs on in the server and is picked up on return).
import { useCallback, useEffect, useRef, useState } from 'react';
import type { AgentAsk, AskReply, DoneReason, TurnCreate } from '@lt/contracts';
import { AgentFailed, agentApi, currentTurn, forgetTurn, resumeTurn, startTurn, type TurnOutcome } from '../agent/api';
import { REPLY_NOT_DELIVERED, REPLY_SENT_AS_NEW_MESSAGE, askReplyText, pendingAsk } from '../agent/askUser';
import { answerAsk, emptyTurn, reduceTurn, turnCards, type TurnState } from '../agent/rounds';
import { PRACTICE_ERROR_TEXT } from '../agent/practice';

export interface LiveTurn {
  sid: string;
  state: TurnState;
  /** what the student sent, shown until the stored thread has it */
  pending: string | null;
}

/** A line under the thread after a turn (why it ended without an answer, a message folded into a running turn). */
export interface TurnNotice {
  sid: string;
  text: string;
  /** the settings page helps */
  settings?: boolean;
}

/** Fixed sentences for turns that end without a normal answer (`done.reason`, error codes, transport). */
export const TURN_TEXT = {
  cut: '已停止。',
  cap: '今天的辅导额度用完了。题库里已经备好的课不花钱，可以接着听。',
  budget: '',
  no_model: '先去模型设置接上一个模型，才能和老师聊。',
  timeout: '等太久了，这个问题先放下。直接发消息接着聊。',
  error: '刚才没答上来，再发一次试试。',
  gone: '',
  network: '连接断了，刷新页面看看老师答完没有。',
  unavailable: '现在还聊不了，这句话没发出去。去模型设置接上一个模型再试。',
  drained: '老师正在回答，这句话老师会接着看。',
  model_auth: '模型的密钥不对，去模型设置里检查一下。',
  model_rate_limited: '模型那边太忙了，过一会儿再试。',
} as const;

function doneNotice(reason: DoneReason, state: TurnState): Omit<TurnNotice, 'sid'> | null {
  // v1.4 (WP14-4): the practice pipeline's own reasons why no set came out (whether the turn ends in error or not)
  const practice = state.error ? PRACTICE_ERROR_TEXT[state.error] : undefined;
  if (practice && (reason === 'error' || reason === 'end')) return { text: practice };
  if (reason === 'error') {
    if (state.error === 'model_auth' || state.error === 'model_not_configured') return { text: state.error === 'model_auth' ? TURN_TEXT.model_auth : TURN_TEXT.no_model, settings: true };
    if (state.error === 'model_rate_limited') return { text: TURN_TEXT.model_rate_limited };
    return { text: TURN_TEXT.error };
  }
  if (reason === 'no_model') return { text: TURN_TEXT.no_model, settings: true };
  const t = TURN_TEXT[reason as keyof typeof TURN_TEXT];
  return reason !== 'end' && t ? { text: t } : null;
}

export interface UseTurn {
  live: LiveTurn | null;
  notice: TurnNotice | null;
  /** a turn of the open session is being followed */
  running: boolean;
  /** sends a message (or a card answer) as a turn; while an `ask_user` card waits, text answers it instead */
  send: (sid: string, body: TurnCreate) => Promise<void>;
  /** answers an `ask_user` card from the card itself; rejects with the sentence to show on failure */
  reply: (card: AgentAsk, body: AskReply) => Promise<void>;
  stop: () => void;
  /** reads on a turn this page left running in `sid` (after a reload or coming back to the session) */
  resume: (sid: string) => void;
  clearNotice: () => void;
}

export function useTurn(opts: { active: string | null; reload: (sid: string) => Promise<void>; onUnavailable?: (sid: string, body: TurnCreate) => void }): UseTurn {
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [notice, setNotice] = useState<TurnNotice | null>(null);
  const liveRef = useRef<LiveTurn | null>(null);
  liveRef.current = live;
  const ctrl = useRef<AbortController | null>(null);
  const optsRef = useRef(opts);
  optsRef.current = opts;
  // a message got 202 while this session's turn ran: once it ends, a follow-up turn may answer it (`/turns/current`)
  const queuedFor = useRef<string | null>(null);
  // the live state as the running follow sees it (patched when an ask card is answered)
  const stateRef = useRef<{ sid: string; state: TurnState } | null>(null);

  // leaving the session stops reading its turn (the server runs it on; `resume` picks it up)
  useEffect(() => {
    if (liveRef.current && liveRef.current.sid !== opts.active) {
      ctrl.current?.abort();
      ctrl.current = null;
      setLive(null);
    }
    setNotice((n) => (n && n.sid !== opts.active ? null : n));
  }, [opts.active]);
  useEffect(() => () => ctrl.current?.abort(), []);

  const follow = useCallback(async (sid: string, run: (onEvent: Parameters<typeof startTurn>[2], signal: AbortSignal) => Promise<TurnOutcome>, pending: string | null): Promise<void> => {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    let state = emptyTurn();
    stateRef.current = { sid, state };
    setLive({ sid, state, pending });
    setNotice(null);
    let outcome: TurnOutcome | null = null;
    let failed: AgentFailed | null = null;
    try {
      outcome = await run((e) => {
        if (stateRef.current?.sid === sid) state = stateRef.current.state; // keep local patches (answered ask cards)
        state = reduceTurn(state, e);
        stateRef.current = { sid, state };
        if (!c.signal.aborted) setLive({ sid, state, pending });
      }, c.signal);
    } catch (err) {
      failed = err instanceof AgentFailed ? err : new AgentFailed('network');
    }
    if (c.signal.aborted || outcome?.kind === 'aborted') return;
    if (ctrl.current === c) ctrl.current = null;
    if (failed?.code === 'unavailable') {
      setLive(null);
      optsRef.current.onUnavailable?.(sid, { text: pending ?? '' });
      setNotice({ sid, text: TURN_TEXT.unavailable });
      return;
    }
    if (outcome?.kind === 'drained') {
      // another page runs a turn in this session: read that one instead
      const tid = outcome.turnId;
      if (outcome.queued) queuedFor.current = sid;
      if (tid) {
        void follow(sid, (onEvent, signal) => resumeTurn(sid, tid, 0, onEvent, { signal }), null);
        return;
      }
      setLive(null);
      setNotice({ sid, text: TURN_TEXT.drained });
      return;
    }
    // the stored thread takes over; the live turn goes once it is there
    await optsRef.current.reload(sid).catch(() => {});
    if (ctrl.current !== null && ctrl.current !== c) return; // a newer turn started meanwhile
    // a message read in after the last round: the server answers it in a follow-up turn
    if (queuedFor.current === sid && outcome?.kind === 'done') {
      queuedFor.current = null;
      const next = await currentTurn(sid);
      if (next && optsRef.current.active === sid && (ctrl.current === null || ctrl.current === c)) {
        void follow(sid, (onEvent, signal) => resumeTurn(sid, next.turnId, 0, onEvent, { signal }), null);
        return;
      }
      // WP13-10: a quick follow-up turn may already be over (stored after the reload above): read the thread again
      if (!next) await optsRef.current.reload(sid).catch(() => {});
      setNotice((n) => (n?.sid === sid && n.text === TURN_TEXT.drained ? null : n));
    }
    setLive((l) => (l?.sid === sid && l.state === state ? null : l));
    if (failed) setNotice({ sid, text: TURN_TEXT.network });
    else if (outcome?.kind === 'done') {
      const n = doneNotice(outcome.reason, state);
      if (n) setNotice({ sid, ...n });
    }
  }, []);

  const patchAsk = useCallback((sid: string, callId: string, answers: { question_id: string; text: string }[]): void => {
    const cur = stateRef.current;
    if (!cur || cur.sid !== sid) return;
    const state = answerAsk(cur.state, callId, answers);
    stateRef.current = { sid, state };
    setLive((l) => (l && l.sid === sid ? { ...l, state } : l));
  }, []);

  const send = useCallback(
    async (sid: string, body: TurnCreate): Promise<void> => {
      const cur = liveRef.current;
      // a question waits in the running turn: what is typed answers it (upstream behaviour)
      const ask = cur && cur.sid === sid && cur.state.turnId && !body.quiz ? pendingAsk({ cards: turnCards(cur.state), waiting: cur.state.waiting, done: !!cur.state.done }) : null;
      const text = body.text ?? '';
      if (ask && cur?.state.turnId && text.trim()) {
        try {
          await agentApi.reply(sid, cur.state.turnId, askReplyText(ask, text));
          patchAsk(sid, ask.call_id, ask.questions[0] ? [{ question_id: ask.questions[0].id, text: text.slice(0, 2000) }] : []);
          return;
        } catch {
          setNotice({ sid, text: REPLY_SENT_AS_NEW_MESSAGE });
        }
      }
      if (cur && cur.sid === sid && !cur.state.done) {
        // a running turn: the message is read into it (the server answers 409 / 202), the live turn stays
        try {
          const out = await startTurn(sid, body, () => {});
          if (out.kind === 'drained') {
            if (out.queued) queuedFor.current = sid;
            setNotice({ sid, text: TURN_TEXT.drained });
          }
        } catch {
          setNotice({ sid, text: TURN_TEXT.network });
        }
        return;
      }
      await follow(sid, (onEvent, signal) => startTurn(sid, body, onEvent, { signal }), text.trim() || null);
    },
    [follow, patchAsk],
  );

  const reply = useCallback(
    async (card: AgentAsk, body: AskReply): Promise<void> => {
      const cur = liveRef.current;
      if (!cur?.state.turnId || cur.state.done) throw new Error(REPLY_NOT_DELIVERED);
      try {
        await agentApi.reply(cur.sid, cur.state.turnId, { ...body, call_id: card.call_id });
      } catch {
        throw new Error(REPLY_NOT_DELIVERED);
      }
      patchAsk(cur.sid, card.call_id, (body.answers ?? []).map((a) => ({ question_id: a.question_id, text: a.text })));
    },
    [patchAsk],
  );

  const stop = useCallback((): void => {
    const cur = liveRef.current;
    if (cur?.state.turnId && !cur.state.done) void agentApi.cancel(cur.sid, cur.state.turnId).catch(() => {});
  }, []);

  const resume = useCallback(
    (sid: string): void => {
      if (liveRef.current?.sid === sid) return;
      // the server knows the running turn (also one started by another page, or a follow-up turn)
      void currentTurn(sid).then((cur) => {
        if (!cur) return forgetTurn(sid);
        if (liveRef.current?.sid === sid || optsRef.current.active !== sid) return;
        void follow(sid, (onEvent, signal) => resumeTurn(sid, cur.turnId, 0, onEvent, { signal }), null).catch(() => forgetTurn(sid));
      });
    },
    [follow],
  );

  return {
    live: live && live.sid === opts.active ? live : null,
    notice: notice && notice.sid === opts.active ? notice : null,
    running: !!live && live.sid === opts.active && !live.state.done,
    send,
    reply,
    stop,
    resume,
    clearNotice: () => setNotice(null),
  };
}
