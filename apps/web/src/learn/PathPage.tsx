// One guided-learning path (WP13-9, docs/V13-ARCH.md §1.2, §1.3, §7.2 `PathPage`; drawn after DeepTutor's
// learning/mastery/[pathId] page, rebuilt in our components): the header (name, mastery ring, the three modes), the
// conversation (`MasteryView`) and beside it the outline, the knowledge point open in detail, or in review mode only
// what is due. `/learn?path=<id>[&s=<session>][&mode=<stage>]`.
//
// - The conversation: the asked one, else the path's newest, else a new mastery session on the path (bound to it on
//   its first turn). The address is rewritten to name it, so a reload comes back to it.
// - The mode: the address's (`mode`, once), else the one this tab last showed for the session, else plan while there
//   is no outline and learn after. A switch goes through `PUT …/sessions/{sid}/mode` (the server refuses learning
//   without an outline, or a path a turn is holding); every turn carries it as `TurnCreate.stage` as well.
// - A plan conversation that has said nothing yet sends its opening message by itself (the student pressed 「开始导学」,
//   that was the request); so does review when opened from a due list (`mode=review`). Once per session.
// - After every turn (and a quiz grade is a turn) the outline, the next step and the reviews are read again; points that
//   became mastered flash.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ChatMessage, ChatSession, MasteryStage, TurnIntent } from '@lt/contracts';
import { initialStage, learnHref, normalizeStage, openingMessage, stageRefusal, STAGE_TEXT } from '../agent/mode';
import { dueOutline, hasOutline, newlyMastered, outlineCounts, topicDisplayName, type ModuleInput, type Outline as OutlineData, type ReviewItem } from '../agent/outline';
import { pickPathSession } from '../agent/session';
import { formIntent } from '../agent/answering';
import { useTurn } from '../chat/useTurn';
import { learnApi, LearnFailed, NO_PATH_TEXT, type TopicPayload } from './api';
import { MasteryView } from './MasteryView';
import { ModeSwitch } from './ModeSwitch';
import { Objective } from './Objective';
import { Outline } from './Outline';
import { Ring } from './Ring';

export interface PathPageProps {
  pathId: string;
  session: string | null;
  mode: string | null;
  /** chat can run (an answerer is configured) */
  ready: boolean;
  onBack: () => void;
}

const STAGE_KEY = 'lt.learnStage.';
const OPENED_KEY = 'lt.learnOpened.';

function tabStore(): Storage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    return null;
  }
}
const readTab = (k: string): string | null => {
  try {
    return tabStore()?.getItem(k) ?? null;
  } catch {
    return null;
  }
};
const writeTab = (k: string, v: string): void => {
  try {
    tabStore()?.setItem(k, v);
  } catch {
    /* storage off */
  }
};

export function PathPage({ pathId, session: askedSession, mode: askedMode, ready, onBack }: PathPageProps) {
  const [topic, setTopic] = useState<TopicPayload | null>(null);
  const [outline, setOutline] = useState<OutlineData | null>(null);
  const [reviews, setReviews] = useState<{ due: ReviewItem[]; upcoming: ReviewItem[] } | null>(null);
  const [sid, setSid] = useState<string | null>(null);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [messages, setMessages] = useState<ChatMessage[] | null>(null);
  const [stage, setStage] = useState<MasteryStage | null>(null);
  const [openKp, setOpenKp] = useState<string | null>(null);
  const [fresh, setFresh] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState('');
  const [modeRemark, setModeRemark] = useState('');
  const [revision, setRevision] = useState(0);
  const prevOutline = useRef<OutlineData | null>(null);
  const freshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const opened = useRef(new Set<string>());

  const refreshPath = useCallback(async (): Promise<OutlineData | null> => {
    const [t, o, r] = await Promise.all([learnApi.topic(pathId), learnApi.outline(pathId), learnApi.reviews(pathId).catch(() => null)]);
    const gained = newlyMastered(prevOutline.current, o);
    prevOutline.current = o;
    setTopic(t);
    setOutline(o);
    setReviews(r);
    setRevision((n) => n + 1);
    if (gained.length) {
      setFresh(new Set(gained));
      clearTimeout(freshTimer.current);
      freshTimer.current = setTimeout(() => setFresh(new Set()), 2600);
    }
    return o;
  }, [pathId]);
  useEffect(() => () => clearTimeout(freshTimer.current), []);

  const loadThread = useCallback(async (s: string): Promise<void> => {
    const d = await learnApi.session(s);
    setSession(d.session);
    setMessages(d.messages);
  }, []);

  const reload = useCallback(
    async (s: string): Promise<void> => {
      await Promise.all([loadThread(s), refreshPath().catch(() => null)]);
    },
    [loadThread, refreshPath],
  );

  const turn = useTurn({ active: sid, reload });

  // the path, then its conversation, then the mode
  useEffect(() => {
    let dead = false;
    prevOutline.current = null;
    setTopic(null);
    setOutline(null);
    setSid(null);
    setSession(null);
    setMessages(null);
    setStage(null);
    setError('');
    void (async () => {
      try {
        const o = await refreshPath();
        if (dead) return;
        let s = askedSession;
        if (!s) {
          const rows = await learnApi.sessions(pathId).catch(() => []);
          s = pickPathSession(rows);
        }
        if (!s) s = (await learnApi.newSession(pathId)).id;
        if (dead) return;
        const has = hasOutline(o);
        const fromUrl = askedMode ? normalizeStage(askedMode) : null;
        const saved = readTab(STAGE_KEY + s);
        let st = fromUrl ?? (saved ? normalizeStage(saved) : initialStage(has));
        if (stageRefusal(st, has)) st = 'plan';
        await loadThread(s);
        if (dead) return;
        setSid(s);
        setStage(st);
        // the address names the conversation (a reload comes back to it); the opening mode is used once
        const href = learnHref(pathId, { session: s });
        if (location.pathname + location.search !== href) history.replaceState(history.state, '', href);
        turn.resume(s);
        if (fromUrl === 'review') opened.current.add(`${s}:review-asked`);
      } catch (e) {
        if (!dead) setError(e instanceof LearnFailed ? e.message : NO_PATH_TEXT);
      }
    })();
    return () => {
      dead = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per path / asked session
  }, [pathId, askedSession]);

  const send = useCallback(
    (text: string, intent?: TurnIntent): void => {
      if (!sid || !stage) return;
      void turn.send(sid, intent ? { text, stage, intent } : { text, stage });
    },
    [sid, stage, turn],
  );

  // the opening message of a new plan conversation (once per session), or of a review opened from the due list
  // (once per visit with `mode=review`)
  useEffect(() => {
    if (!sid || !stage || !ready || messages === null || turn.live || turn.running || !outline) return;
    let key: string;
    if (stage === 'plan') {
      if (messages.length > 0 || hasOutline(outline)) return;
      key = OPENED_KEY + sid;
      if (readTab(key)) return;
      writeTab(key, '1');
    } else if (stage === 'review' && opened.current.has(`${sid}:review-asked`)) {
      key = `${sid}:review-sent`;
    } else return;
    if (opened.current.has(key)) return;
    opened.current.add(key);
    const text = openingMessage(stage, { topic: topic ? topicDisplayName(topic) : '', dueTitles: reviews?.due.map((r) => r.knowledge_point_name) });
    if (text) void turn.send(sid, { text, stage });
  }, [sid, stage, ready, messages, outline, topic, reviews, turn]);

  const selectStage = async (next: MasteryStage): Promise<void> => {
    if (!sid || turn.running) return;
    setModeRemark('');
    try {
      const r = await learnApi.setMode(pathId, sid, next);
      const st = normalizeStage(r.stage || r.mode);
      setStage(st);
      writeTab(STAGE_KEY + sid, st);
      if (st === 'review') void learnApi.reviews(pathId).then(setReviews, () => {});
    } catch (e) {
      setModeRemark(e instanceof LearnFailed ? e.message : '没切换成，再试一次。');
    }
  };

  const reorder = async (modules: ModuleInput[]): Promise<void> => {
    try {
      await learnApi.editMap(pathId, modules);
      await refreshPath();
    } catch (e) {
      setModeRemark(e instanceof LearnFailed ? e.message : '大纲没改成，再试一次。');
    }
  };

  const shown = useMemo(() => (outline && stage === 'review' ? dueOutline(outline, reviews?.due ?? null) : outline), [outline, stage, reviews]);
  const counts = outline ? outlineCounts(outline) : { mastered: 0, total: 0 };
  const name = topic ? topicDisplayName(topic) : '';

  if (error)
    return (
      <div className="ln-page">
        <p className="cp-error" role="alert" data-testid="learn-error">
          {error}
        </p>
        <button type="button" className="lc-secondary" onClick={onBack}>
          回到我的导学
        </button>
      </div>
    );

  return (
    <div className="ln-path" data-testid="path-page" data-path={pathId} data-stage={stage ?? ''}>
      <header className="ln-path-head">
        <button type="button" className="ln-back" onClick={onBack}>
          ← 我的导学
        </button>
        <h1 className="ln-path-name">{name || '导学'}</h1>
        {counts.total > 0 && <Ring value={counts.mastered / counts.total} label={`掌握 ${counts.mastered} / ${counts.total} 个知识点`} />}
        {stage && <ModeSwitch mode={stage} hasOutline={!!outline && hasOutline(outline)} disabled={turn.running} onSelect={(s) => void selectStage(s)} />}
      </header>
      {modeRemark && (
        <p className="ln-remark" role="status" data-testid="mode-remark">
          {modeRemark}
        </p>
      )}
      <div className="ln-path-body">
        {session && stage ? (
          <MasteryView
            session={session}
            messages={messages}
            turn={turn}
            stage={stage}
            next={outline?.next ?? null}
            ready={ready}
            onSend={send}
            onQuiz={(card, answer) => turn.send(session.id, { text: '', quiz: { question_id: card.question_id, answer }, stage })}
            onAsk={(card, r) => {
              if (!card.form) return turn.reply(card, r);
              // V13-UX1: an answer form ended its turn; its answers are the next message
              const intent = formIntent(r);
              return turn.send(session.id, { text: '', stage, form: r, ...(intent ? { intent } : {}) });
            }}
          />
        ) : (
          <section className="thread-col">
            <p className="tc-loading">加载中…</p>
          </section>
        )}
        <aside className="ln-side" aria-label={stage === 'review' ? '到期复习' : '大纲'}>
          {openKp ? (
            <Objective pathId={pathId} kpId={openKp} revision={revision} busy={turn.running} onClose={() => setOpenKp(null)} onChanged={() => void refreshPath()} />
          ) : (
            <>
              <h2 className="ln-side-h">
                {stage === 'review' ? `到期复习 · ${reviews?.due.length ?? 0}` : '大纲'}
                {stage && <span>{STAGE_TEXT[stage].label}模式</span>}
              </h2>
              {shown ? (
                <Outline outline={shown} stage={stage ?? 'learn'} fresh={fresh} openId={openKp} onOpen={setOpenKp} onReorder={stage === 'plan' ? (m) => void reorder(m) : undefined} busy={turn.running} />
              ) : (
                <p className="at-muted">加载中…</p>
              )}
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
