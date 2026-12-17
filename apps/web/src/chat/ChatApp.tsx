// The chat client (docs/handoff/CHAT.md): the session sidebar, the thread of the open session (or the new-chat
// composer), and the lesson panel beside the thread. Routing stays `location`-based: `/?s=<session id>`; the other
// query parameters of the page (mic=0, clock=fake, …) are kept, the lesson panel reads them as the lesson page does.
//
// A problem is sent, its session appears at once and the prep runs on the server; the student is not taken into the
// lesson and can open other sessions or start new ones meanwhile. The list is polled while something is being prepared;
// a session that becomes ready while it is not open gets the 可以听了 mark and counts in the tab title. Nothing plays by
// itself: the lesson starts when the student clicks 「开始听课」.
//
// v1.3 (WP13-8, docs/V13-ARCH.md §1.3, §7): with a chat model (`answerer`) configured, the home box can also start an
// agent chat (「先聊聊」), and inside a session the box under the thread talks to the agent while the lesson panel is
// closed (the panel's own box still asks the lesson, as before). Offer cards become lessons in the session; each lesson
// card opens its own lesson. Without a chat model, or while the server has no turn routes, everything is as before.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { AnswerBoard, ChatSession, ChatSessionDetail, ChatStatus, ImportBatch, ProbeQuestion } from '@lt/contracts';
import { LessonPage, type LessonEmbed } from '../LessonPage';
import { LessonFailed, studentText } from '../lessonSource';
import { Logo } from '../Logo';
import { readReadFirst, writeReadFirst } from '../lesson/prefs';
import { sendProblem, sessionsApi } from './api';
import { AskComposer, ChatComposer, ProblemComposer } from './Composer';
import { agentApi, fetchAgentReady, followupTurn, lessonIdOf } from '../agent/api';
import { sessionRoute } from '../agent/session';
import { useTurn } from './useTurn';
import { Sidebar } from './Sidebar';
import { ImportCard, PhotoPicker, Thread } from './Thread';
import { importAndPrep, importFiles, importSummary, probePhoto } from './importFiles';
import { GENERAL_HINT, SAMPLES } from './samples';
import { LibraryView } from '../library/LibraryView';
import { errorText, isLibraryPath, libraryApi, routeUrl } from '../library/api';
import { HomeCard } from '../learner/HomeCard';
import { LearnerSwitch, useLearners } from '../learner/LearnerSwitch';
import { MeView, PausedBar, isMePath, meUrl } from '../learner/MeView';
import { pushPrefs } from '../learner/prefs';
import './chat.css';
import '../library/library.css';
import '../learner/learner.css';

export const APP_TITLE = '巧课利 Chalkwise';
/** The tab title: the number of sessions that became ready while not open, then the product name. */
export const tabTitle = (unread: number): string => (unread > 0 ? `(${unread}) ${APP_TITLE}` : APP_TITLE);

const NARROW = '(max-width: 760px)';
const narrow = (): boolean => typeof matchMedia !== 'undefined' && matchMedia(NARROW).matches;
const POLL_BUSY_MS = 2000;
const POLL_IDLE_MS = 30_000;

/** Statuses that will still change by themselves. */
const moving = (s: ChatStatus): boolean => s === 'preparing';
/** v1.3: a session driven by the agent with no lesson (yet). */
const agentOnly = (s: ChatStatus): boolean => s === 'chat' || s === 'mastery' || s === 'practice';

/**
 * The ids that went from preparing to ready between two lists, other than the open one. A session that was ready before
 * in this page and is prepared again (another session sent the same problem: they share the lesson) is not news.
 */
export function newlyReady(before: ReadonlyMap<string, ChatStatus>, after: readonly ChatSession[], open: string | null, wasReady: ReadonlySet<string> = new Set()): string[] {
  return after.filter((s) => s.status === 'ready' && s.id !== open && before.get(s.id) === 'preparing' && !wasReady.has(s.id)).map((s) => s.id);
}

function urlFor(id: string | null): string {
  const p = new URLSearchParams(location.search);
  p.delete('lesson');
  p.delete('tab'); // 「我的学习」's tab (v1.0)
  if (id) p.set('s', id);
  else p.delete('s');
  const q = p.toString();
  return q ? `/?${q}` : '/';
}

interface Panel {
  session: string;
  /** v1.3: the lesson open in the panel (a thread may hold several) */
  lessonId: string;
  ask: string | null;
  key: number;
}

/** a photo that came out as several questions (§7.6) */
interface PickerState {
  questions: ProbeQuestion[];
  file: File;
}
/** what a paper sent from the chat leaves on the home page */
type Card = { kind: 'import'; batch: ImportBatch; skipped: string[] } | { kind: 'queued'; text: string };

type View = 'chat' | 'library' | 'me';
const viewOf = (path: string): View => (isLibraryPath(path) ? 'library' : isMePath(path) ? 'me' : 'chat');

export function ChatApp() {
  // v0.9: `/library…` is the question library in the same shell (docs/V09-ARCH.md §7.1)
  const [view, setView] = useState<View>(() => viewOf(location.pathname));
  const [papers, setPapers] = useState<{ count: number; more: boolean } | null>(null);
  const [active, setActive] = useState<string | null>(() => (viewOf(location.pathname) === 'chat' ? new URLSearchParams(location.search).get('s') : null));
  const activeRef = useRef(active);
  activeRef.current = active;
  const [all, setAll] = useState<ChatSession[] | null>(null);
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<ChatSession[] | null>(null);
  const [detail, setDetail] = useState<ChatSessionDetail | null>(null);
  const [panel, setPanel] = useState<Panel | null>(null);
  const [unread, setUnread] = useState<Set<string>>(() => new Set());
  const [sending, setSending] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [readFirst, setReadFirst] = useState(() => readReadFirst());
  const [sbOpen, setSbOpen] = useState(() => !narrow());
  const sbBefore = useRef<boolean | null>(null);
  const [threadSlot, setThreadSlot] = useState<HTMLDivElement | null>(null);
  const [composerSlot, setComposerSlot] = useState<HTMLDivElement | null>(null);
  const [hosted, setHosted] = useState<string[]>([]);
  const [card, setCard] = useState<Card | null>(null);
  const [picker, setPicker] = useState<PickerState | null>(null);
  const [pickerBusy, setPickerBusy] = useState(false);
  const [probing, setProbing] = useState(false);
  const [pickerError, setPickerError] = useState('');
  const statuses = useRef(new Map<string, ChatStatus>());
  const wasReady = useRef(new Set<string>());
  // v1.3: chat needs an `answerer` model; `agentDown` = the server refused a turn (no turn routes yet)
  const [agentReady, setAgentReady] = useState(false);
  const [agentDown, setAgentDown] = useState(false);
  const chatOn = agentReady && !agentDown;
  const [dismissed, setDismissed] = useState<Set<number>>(() => new Set());
  useEffect(() => {
    const c = new AbortController();
    void fetchAgentReady(c.signal).then((ok) => !c.signal.aborted && setAgentReady(ok));
    return () => c.abort();
  }, []);
  // v1.0 (docs/V10-ARCH.md §7.4): the page's learner; switching reloads the page at the home (sessions and preferences
  // are the new learner's)
  const learners = useLearners(() => location.assign(urlFor(null)));
  const learnerId = learners.current?.id ?? null;
  // the preferences of the learner settled at start may differ from what the keys held when the page opened
  const learnerReadFirst = learners.current?.prefs?.read_first;
  useEffect(() => {
    if (learnerId) setReadFirst(readReadFirst());
  }, [learnerId, learnerReadFirst]);

  // ---------------------------------------------------------------- the list, polled while something prepares
  const refresh = useCallback(async (): Promise<void> => {
    let list: ChatSession[];
    try {
      list = await sessionsApi.list();
    } catch {
      setAll((a) => a ?? []);
      return;
    }
    const fresh = newlyReady(statuses.current, list, document.hidden ? null : activeRef.current, wasReady.current);
    statuses.current = new Map(list.map((s) => [s.id, s.status]));
    for (const s of list) if (s.status === 'ready') wasReady.current.add(s.id);
    if (fresh.length) setUnread((u) => new Set([...u, ...fresh]));
    setAll(list);
  }, []);

  useEffect(() => {
    void refresh();
    const onFocus = (): void => void refresh();
    window.addEventListener('focus', onFocus);
    fetch('/api/lessons')
      .then((r) => (r.ok ? r.json() : []))
      .then((ids: unknown) => Array.isArray(ids) && setHosted(ids as string[]))
      .catch(() => {});
    return () => window.removeEventListener('focus', onFocus);
  }, [refresh]);

  const busy = !!sending || !!all?.some((s) => moving(s.status));
  useEffect(() => {
    const timer = setInterval(() => void refresh(), busy ? POLL_BUSY_MS : POLL_IDLE_MS);
    return () => clearInterval(timer);
  }, [busy, refresh]);

  // search: titles and thread text, on the server
  useEffect(() => {
    const q = query.trim();
    if (!q) return setFound(null);
    let dead = false;
    const timer = setTimeout(() => {
      sessionsApi
        .list(q)
        .then((r) => !dead && setFound(r))
        .catch(() => !dead && setFound([]));
    }, 220);
    return () => {
      dead = true;
      clearTimeout(timer);
    };
  }, [query]);

  // the tab title counts what became ready meanwhile
  useEffect(() => {
    document.title = tabTitle(unread.size);
  }, [unread]);

  // ---------------------------------------------------------------- routing
  const go = useCallback((id: string | null, replace = false): void => {
    const url = urlFor(id);
    if (url !== location.pathname + location.search) history[replace ? 'replaceState' : 'pushState'](null, '', url);
    activeRef.current = id;
    setActive(id);
    setView('chat');
    setPanel(null);
    if (id)
      setUnread((u) => {
        if (!u.has(id)) return u;
        const n = new Set(u);
        n.delete(id);
        return n;
      });
    if (narrow()) setSbOpen(false);
  }, []);

  useEffect(() => {
    const onPop = (): void => {
      const v = viewOf(location.pathname);
      setView(v);
      activeRef.current = v === 'chat' ? new URLSearchParams(location.search).get('s') : null;
      setActive(activeRef.current);
      setPanel(null);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const loadDetail = useCallback(
    async (id: string): Promise<void> => {
      try {
        const d = await sessionsApi.get(id);
        if (activeRef.current === id) setDetail(d);
      } catch (e) {
        if (activeRef.current !== id) return;
        if (e instanceof LessonFailed && e.reason === 'not_found') go(null, true);
      }
    },
    [go],
  );
  useEffect(() => {
    setDetail(null);
    if (active) void loadDetail(active);
  }, [active, loadDetail]);

  // ---------------------------------------------------------------- the agent turn (v1.3)
  const openLessonRef = useRef<(ask: string | null, lessonId?: string | null) => void>(() => {});
  const turn = useTurn({
    active,
    reload: async (sid: string): Promise<void> => {
      await loadDetail(sid);
      void refresh();
    },
    onUnavailable: (sid, body) => {
      setAgentDown(true);
      // the lesson answers instead, as before v1.3
      if (activeRef.current === sid && body.text) openLessonRef.current(body.text);
    },
  });
  const { resume } = turn;
  useEffect(() => {
    if (active && chatOn) resume(active);
  }, [active, chatOn, resume]);

  // the panel closes on narrow screens' drawer etc.; restoring the sidebar the panel folded away
  const closePanel = useCallback((): void => {
    setPanel(null);
    if (sbBefore.current !== null) setSbOpen(sbBefore.current);
    sbBefore.current = null;
    const id = activeRef.current;
    if (id) void loadDetail(id);
  }, [loadDetail]);

  // ---------------------------------------------------------------- the library (v0.9)
  const openLibrary = useCallback((): void => {
    const url = routeUrl({ paper: null, question: null });
    if (url !== location.pathname + location.search) history.pushState(null, '', url);
    activeRef.current = null;
    setActive(null);
    setPanel(null);
    setView('library');
    if (narrow()) setSbOpen(false);
  }, []);
  // the paper count of the sidebar entry; null without a library API
  useEffect(() => {
    if (view === 'library') return; // the view reports it itself
    let dead = false;
    libraryApi
      .papers(null, 100)
      .then((l) => !dead && setPapers({ count: l.items.length, more: !!l.next_cursor }))
      .catch(() => !dead && setPapers(null));
    return () => {
      dead = true;
    };
  }, [view]);
  const onLibCount = useCallback((count: number, more: boolean): void => setPapers({ count, more }), []);
  // a question opened in the library folds the sidebar away like the chat's lesson panel
  const onLibPanel = useCallback((open: boolean): void => {
    if (open) {
      if (!narrow() && sbBefore.current === null) {
        setSbOpen((was) => {
          sbBefore.current = was;
          return false;
        });
      }
    } else if (sbBefore.current !== null) {
      // on a narrow screen the sidebar is a drawer over the list: it does not come back by itself
      if (!narrow()) setSbOpen(sbBefore.current);
      sbBefore.current = null;
    }
  }, []);
  const onLibSessions = useCallback((): void => void refresh(), [refresh]);

  // ---------------------------------------------------------------- 「我的学习」 (v1.0, `/me`)
  const openMe = useCallback((tab: 'overview' | 'topics' | 'settings' = 'overview'): void => {
    const url = meUrl(tab);
    if (url !== location.pathname + location.search) history.pushState(null, '', url);
    activeRef.current = null;
    setActive(null);
    setPanel(null);
    setView('me');
    if (narrow()) setSbOpen(false);
  }, []);

  // ---------------------------------------------------------------- actions
  const sendNow = async (input: { text?: string; file?: File }): Promise<void> => {
    const s = await sendProblem(input);
    statuses.current.set(s.id, s.status);
    setAll((a) => [s, ...(a ?? []).filter((x) => x.id !== s.id)]);
    go(s.id);
    void refresh();
  };
  // the server's own sentence (an upload too large …) when it is one; never a status line or an address
  const sendError = (err: unknown): string =>
    err instanceof LessonFailed && studentText(err.message) ? err.message : '连不上后台，稍后刷新再试；也可以先看下面的样例课。';

  const send = async (input: { text?: string; file?: File }): Promise<void> => {
    setError('');
    setPicker(null);
    setSending(input.file ? input.file.name : (input.text ?? '').trim().slice(0, 20) || '新的题目');
    try {
      // a photo may hold several questions (§7.6): the library splits it first; with only one the chat goes on as before
      if (input.file && papers !== null && input.file.type.startsWith('image/')) {
        setProbing(true);
        const probe = await probePhoto(input.file).finally(() => setProbing(false));
        if (probe.kind === 'multi') {
          setPickerError('');
          setPicker({ questions: probe.questions, file: input.file });
          return;
        }
      }
      await sendNow(input);
    } catch (err) {
      setError(sendError(err));
    } finally {
      setSending(null);
    }
  };

  const pickQuestion = async (q: ProbeQuestion): Promise<void> => {
    setPickerBusy(true);
    setPickerError('');
    try {
      // only that question's crop is prepared, as a chat problem of its own (nothing of the photo's paper is stored)
      const s = await sendProblem({ materialId: q.material_id! });
      statuses.current.set(s.id, s.status);
      setAll((a) => [s, ...(a ?? []).filter((x) => x.id !== s.id)]);
      setPicker(null);
      go(s.id);
      void refresh();
    } catch (err) {
      setPickerError(sendError(err));
    } finally {
      setPickerBusy(false);
    }
  };
  const pickAll = async (): Promise<void> => {
    if (!picker) return;
    setPickerBusy(true);
    setPickerError('');
    try {
      const r = await importAndPrep(picker.file);
      const n = picker.questions.length;
      setCard({
        kind: 'queued',
        text: r
          ? `已把这 ${r.questions || n} 道题放进题库${r.queued ? `，${r.queued} 节课排队备课` : '，它们都已经有课了'}。`
          : `已把这张图放进题库（${n} 道题），还在读；读完去题库选题备课。`,
      });
      setPicker(null);
    } catch (err) {
      setPickerError(errorText(err));
    } finally {
      setPickerBusy(false);
    }
  };
  const pickWhole = async (): Promise<void> => {
    if (!picker) return;
    const p = picker;
    setPickerBusy(true);
    setPickerError('');
    try {
      setPicker(null);
      await sendNow({ file: p.file });
    } catch (err) {
      setPickerError(sendError(err));
    } finally {
      setPickerBusy(false);
    }
  };
  const cancelPicker = (): void => setPicker(null);

  // a paper (several files, a long PDF): into the library, with a card for its progress (§7.6)
  const importPaper = async (files: File[]): Promise<void> => {
    setError('');
    setSending('导入试卷');
    try {
      const r = await importFiles(files);
      setCard({ kind: 'import', batch: r.batch, skipped: r.rejected.map((x) => x.name) });
    } catch (err) {
      setError(err instanceof LessonFailed ? errorText(err) : err instanceof Error && err.message ? err.message : '导入没有开始。');
    } finally {
      setSending(null);
    }
  };
  const importing = card?.kind === 'import' && importSummary(card.batch).running;
  const importId = card?.kind === 'import' ? card.batch.id : null;
  useEffect(() => {
    if (!importing || !importId) return;
    const timer = setInterval(() => {
      libraryApi
        .getImport(importId)
        .then((b) => setCard((c) => (c?.kind === 'import' && c.batch.id === b.id ? { ...c, batch: b } : c)))
        .catch(() => {});
    }, 1500);
    return () => clearInterval(timer);
  }, [importing, importId]);

  const session = useMemo(() => all?.find((s) => s.id === active) ?? detail?.session ?? null, [all, active, detail]);
  const lessonId = session?.lesson_id ?? null;

  const openLesson = (ask: string | null = null, which: string | null = lessonId): void => {
    if (!active || !which) return;
    setPanel({ session: active, lessonId: which, ask, key: Date.now() });
    // like an artifact: the lesson takes the room, the sidebar folds away (it comes back when the lesson closes)
    if (!narrow() && sbOpen) {
      sbBefore.current = true;
      setSbOpen(false);
    }
  };

  openLessonRef.current = openLesson;

  // v1.3: a chat from the home box: an agent session, then the first message as its first turn
  const startChat = async (text: string): Promise<void> => {
    setError('');
    setSending(text.slice(0, 20) || '新的对话');
    try {
      const s = await agentApi.createSession('chat'); // titled by the server from the first message
      statuses.current.set(s.id, s.status);
      setAll((a) => [s, ...(a ?? []).filter((x) => x.id !== s.id)]);
      go(s.id);
      void turn.send(s.id, { text });
    } catch (err) {
      setError(err instanceof Error && err.message && !/^(http_|network|busy)/.test(err.message) ? err.message : '没聊起来：连不上后台，稍后再试。');
    } finally {
      setSending(null);
    }
  };
  const startOffer = async (messageId: number): Promise<void> => {
    if (!active) return;
    const sid = active;
    const r = await agentApi.startLesson(sid, { offer: messageId });
    await loadDetail(sid);
    void refresh();
    const id = lessonIdOf(r);
    // a ready lesson opens at once; one being prepared shows its card (开始听课 once ready)
    if (id && activeRef.current === sid) {
      const st = await fetch(`/api/lessons/${encodeURIComponent(id)}`)
        .then((x) => (x.ok ? (x.json() as Promise<{ status?: string }>) : null))
        .catch(() => null);
      if (st?.status === 'ready') openLesson(null, id);
    }
  };
  // 「先不了」: hidden here at once; the server marks the card dismissed (the 3-turn cooldown of new offers)
  const dismissOffer = (messageId: number): void => {
    setDismissed((d) => new Set([...d, messageId]));
    if (!active) return;
    const sid = active;
    void agentApi
      .dismissOffer(sid, messageId)
      .then(() => loadDetail(sid))
      .catch(() => {});
  };
  const followHandoff = (href: string): void => {
    const m = /^\/\?s=([^&]+)$/.exec(href);
    if (m) go(decodeURIComponent(m[1]!));
    else location.assign(href);
  };

  /** one append at a time, so a question is stored before its answer */
  const qaChain = useRef<Promise<unknown>>(Promise.resolve());
  const onQa = useCallback(
    (kind: 'ask' | 'answer', text: string, spoken: boolean, board?: AnswerBoard): void => {
      const sid = panel?.session;
      if (!sid) return;
      qaChain.current = qaChain.current
        .then(() => sessionsApi.append(sid, { role: kind === 'ask' ? 'user' : 'tutor', kind, text, ...(spoken ? { spoken } : {}), ...(board ? { board } : {}) }))
        .then(() => void refresh())
        .catch(() => {});
    },
    [panel?.session, refresh],
  );

  const rename = (id: string, title: string): void =>
    void sessionsApi
      .patch(id, { title })
      .then(() => refresh())
      .catch(() => {});
  const pin = (id: string, pinned: boolean): void =>
    void sessionsApi
      .patch(id, { pinned })
      .then(() => refresh())
      .catch(() => {});
  const remove = (id: string): void =>
    void sessionsApi
      .remove(id)
      .catch(() => {})
      .then(() => {
        if (activeRef.current === id) go(null, true);
        setAll((a) => a?.filter((s) => s.id !== id) ?? a);
        setFound((f) => f?.filter((s) => s.id !== id) ?? f);
        void refresh();
      });

  const onReadFirst = (on: boolean): void => {
    setReadFirst(writeReadFirst(on));
    void pushPrefs(); // v1.0: one copy per learner (docs/V10-ARCH.md §5.3)
  };

  // search results carry the statuses of the latest list
  const shown = useMemo(() => {
    if (!found) return all;
    const by = new Map((all ?? []).map((s) => [s.id, s]));
    return found.map((f) => ({ ...f, status: by.get(f.id)?.status ?? f.status }));
  }, [all, found]);

  const panelOpen = !!panel && panel.session === active;
  const embed: LessonEmbed | undefined = panelOpen
    ? { thread: threadSlot, composer: composerSlot, onClose: closePanel, onQa, autoplay: true, firstAsk: panel.ask, chat: panel.session }
    : undefined;

  const expand = (
    <>
      <button type="button" className="sb-icon" onClick={() => setSbOpen(true)} aria-label="展开侧栏" title="展开侧栏">
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
          <rect x="3.5" y="4.5" width="17" height="15" rx="3" fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d="M9.5 4.5v15" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      </button>
      <button type="button" className="sb-icon" onClick={() => go(null)} aria-label="新建" title="新建">
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
          <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      </button>
    </>
  );

  return (
    <div className={`chat-app${sbOpen ? '' : ' sb-closed'}${panelOpen ? ' with-lesson' : ''}`}>
      {sbOpen && (
        <>
          <Sidebar
            sessions={shown}
            activeId={active}
            unread={unread}
            sending={sending}
            query={query}
            onQuery={setQuery}
            onSelect={(id) => {
              // a guided-learning session opens on its path page (/learn), not in the chat thread
              const row = (shown ?? []).find((x) => x.id === id);
              const route = row ? sessionRoute(row) : '';
              if (route.startsWith('/learn')) window.location.assign(route);
              else go(id);
            }}
            onNew={() => go(null)}
            onRename={rename}
            onPin={pin}
            onDelete={remove}
            onCollapse={() => setSbOpen(false)}
            library={{ active: view === 'library', count: papers?.count ?? null, more: papers?.more, onOpen: openLibrary }}
            learner={learners.list && learners.current && <LearnerSwitch list={learners.list} current={learners.current} onSwitch={learners.switchTo} onManage={() => openMe('settings')} />}
            me={learners.available ? { active: view === 'me', onOpen: () => openMe() } : undefined}
          />
          <div className="sb-scrim" onClick={() => setSbOpen(false)} aria-hidden="true" />
        </>
      )}
      {view === 'library' ? (
        <main className="chat-main">
          <LibraryView headStart={!sbOpen && expand} onPanel={onLibPanel} onSessions={onLibSessions} onCount={onLibCount} />
        </main>
      ) : view === 'me' ? (
        <main className="chat-main">
          <MeView learners={learners} headStart={!sbOpen && expand} />
        </main>
      ) : (
      <main className="chat-main">
        <section className="thread-col">
          {learners.current?.settings?.paused && <PausedBar onSettings={() => openMe('settings')} />}
          <header className="tc-head">
            {!sbOpen && expand}
            <h1 className="tc-title">{active ? (session?.title ?? '') : ''}</h1>
          </header>
          <div className="tc-scroll">
            {active ? (
              detail && session ? (
                <Thread
                  session={session}
                  messages={detail.messages}
                  open={panelOpen}
                  onOpen={() => openLesson()}
                  onClose={closePanel}
                  liveRef={setThreadSlot}
                  agent={{
                    live: turn.live?.state ?? null,
                    pending: turn.live?.pending ?? null,
                    notice: turn.notice,
                    running: turn.running,
                    openLesson: panelOpen ? panel.lessonId : null,
                    onOpenLesson: (id) => openLesson(null, id),
                    onQuiz: (card, answer) => turn.send(session.id, { text: '', quiz: { question_id: card.question_id, answer } }),
                    onFollowup: (card, text) => turn.send(session.id, followupTurn(card.question_id, text)), // v1.4 「问这道题」
                    onAsk: (card, reply) => turn.reply(card, reply),
                    onOffer: (messageId) => startOffer(messageId),
                    onDismissOffer: (messageId) => messageId !== null && dismissOffer(messageId),
                    dismissed,
                    onHandoff: followHandoff,
                    onAskInLesson: (text) => openLesson(text),
                  }}
                />
              ) : (
                <p className="tc-loading">加载中…</p>
              )
            ) : (
              <div className="welcome">
                <Logo size={48} />
                <h2>今天想弄懂哪道题？</h2>
                <p className="welcome-sub">发来题目，老师在后台备课；备好了再听，不用干等。</p>
                <ProblemComposer
                  busy={!!sending}
                  error={error}
                  onSend={(i) => void send(i)}
                  onImport={(f) => void importPaper(f)}
                  readFirst={readFirst}
                  onReadFirst={onReadFirst}
                  chat={{ available: chatOn, onChat: (t) => void startChat(t) }}
                />
                {probing && (
                  <p className="welcome-hint" role="status" data-testid="probing">
                    正在看这张图里有几道题…
                  </p>
                )}
                {picker && (
                  <PhotoPicker
                    questions={picker.questions.map((q, i) => ({ id: i, label: q.label, thumb: q.thumb, excerpt: q.text.slice(0, 60) }))}
                    busy={pickerBusy}
                    error={pickerError}
                    onPick={(pq) => {
                      const q = picker.questions[pq.id];
                      if (q) void pickQuestion(q);
                    }}
                    onAll={() => void pickAll()}
                    onWhole={() => void pickWhole()}
                    onCancel={cancelPicker}
                  />
                )}
                {card?.kind === 'import' && (
                  <ImportCard
                    title={importSummary(card.batch).running ? '正在导入题库' : '导入完成'}
                    text={`${importSummary(card.batch).text}${card.skipped.length ? `；没导入：${card.skipped.join('、')}` : ''}`}
                    running={importSummary(card.batch).running}
                    onOpen={openLibrary}
                    onDismiss={() => setCard(null)}
                  />
                )}
                {card?.kind === 'queued' && <ImportCard title="已放进题库" text={card.text} running={false} onOpen={openLibrary} onDismiss={() => setCard(null)} />}
                <p className="welcome-hint" data-testid="general-hint">
                  {GENERAL_HINT}
                </p>
                {learners.current && (
                  <HomeCard
                    key={learners.current.id}
                    learner={learners.current}
                    onLearner={learners.update}
                    onSession={(sid) => {
                      go(sid);
                      void refresh();
                    }}
                    onTopics={() => openMe('topics')}
                  />
                )}
                <h3 className="welcome-h">样例课</h3>
                <div className="demos">
                  {SAMPLES.map((d) => (
                    <a key={d.id} className="demo" href={`/?lesson=${hosted.includes(d.id) ? d.id : `golden-${d.id}`}`}>
                      <strong>{d.title}</strong>
                      <span>{d.blurb}</span>
                      <span className="tag">{hosted.includes(d.id) ? '有配音 · 可打断提问' : '无声样例（后台没连上）'}</span>
                    </a>
                  ))}
                </div>
              </div>
            )}
          </div>
          {active && session && (
            <div className="tc-composer">
              {panelOpen ? (
                <div className="composer-slot" ref={setComposerSlot} />
              ) : chatOn ? (
                <ChatComposer
                  enabled
                  running={turn.running}
                  placeholder={turn.running ? '老师在回答；可以接着说，或者点停止' : session.status === 'practice' ? '写个主题再出一组；想问哪道题，点它的「问这道题」' : session.lesson_id ? '有问题直接问老师；想听白板讲解，点上面的「开始听课」' : '接着聊，或者发一道题让老师讲一节课'}
                  onSend={(text) => void turn.send(session.id, { text })}
                  onStop={turn.stop}
                />
              ) : agentOnly(session.status) ? (
                <AskComposer enabled={false} placeholder="先去模型设置接上一个模型，才能和老师聊" onAsk={() => {}} />
              ) : (
                <AskComposer
                  enabled={session.status === 'ready'}
                  placeholder={session.status === 'ready' ? '有问题直接问，会打开课堂来回答' : session.status === 'preparing' ? '备好课以后可以在这里提问' : '这节课没讲成'}
                  onAsk={(q) => openLesson(q)}
                />
              )}
            </div>
          )}
        </section>
        {panelOpen && embed && (
          <section className="lesson-panel" aria-label="课堂">
            <LessonPage key={panel.key} id={panel.lessonId} embed={embed} />
          </section>
        )}
      </main>
      )}
    </div>
  );
}
