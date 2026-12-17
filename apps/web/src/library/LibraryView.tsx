// The question library inside the chat shell (docs/V09-ARCH.md §7, v0.9a): `/library` lists the papers, `/library/<id>`
// shows one paper's questions by section, `?q=<question id>` has a question open in the lesson panel beside the list.
// The session sidebar stays (ChatApp draws it); the lesson panel is the chat's own `LessonPage embed`.
//
// Opening a question (§9.1, v0.9a): start its lesson (`POST /api/lessons` with the question material), link it
// (`…/link`), get its chat session (`…/open`, made on the first open, so it shows in the sidebar as 「卷名 · 第 n 题」).
// A ready lesson plays at once; one still being prepared shows the chat's lesson card with the prep steps, and plays
// by itself only if it becomes ready within a few seconds of the click (a replayed sample does); later it waits for
// 「开始听课」. Questions typed or spoken in the panel are kept in that session, as in the chat.
//
// One SSE stream (`/api/library/events`) keeps the import progress, paper counts and badges fresh; while something is
// imported the lists are also polled (slowly when the stream is up), so the page works without the stream too.
//
// v0.9b: the home has a search bar and filters (`?find=…&subject=…`, §7.2): with a search or a filter it lists questions
// (按题: ResultList) instead of papers; rows have checkboxes (also in the paper view) and a bar at the bottom prepares
// the selection after a confirmation (PrepDialog); QueueBar shows the prep queue (events `queue`); QuestionDrawer
// edits a question's topics and difficulty and lists the similar ones.
//
// Keyboard (§7.5): in the lists ↓ ↑ / J K, Home / End, Enter, X select, B prepare, I details; `/` searches; Esc closes
// the drawer or dialog, then the panel, then clears the selection. No Space shortcut.
// Narrow screens (§7.6): under 900 px the panel covers the list and has a 「← 题目」 back button.
//
// v1.4 (WP14-4, docs/V14-ARCH.md §1.3, §7.2): practice. 「出一组题」 on the home and 「仿这份卷出题」 on a paper open
// the practice dialog; the drawer offers 「出几道类似的题」 (the dialog, mimicking the question) and, on a generated
// question not done yet, 「做这道题」 (straight to a practice session holding that card, no model call). A started
// set opens its practice session in the chat (`/?s=`), where the running turn is read on. Without a chat model the
// two set buttons are greyed out with the reason; 「做这道题」 stays.
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react';
import type { AnswerBoard, ChatMessage, ChatSession, ChatStatus, ImportBatch, ImportItem, ImportProgress, PaperDetail, PaperSummary, PrepRequest, QuestionSummary, QueueState, TopicNode } from '@lt/contracts';
import { LessonPage, type LessonEmbed } from '../LessonPage';
import { LessonFailed } from '../lessonSource';
import { sessionsApi } from '../chat/api';
import { LessonCard, ProblemMessage } from '../chat/Thread';
import { errorText, isLibraryPath, lessonStatus, libraryApi, openQuestion, prepOf, readRoute, routeUrl, type LibraryRoute } from './api';
import { createPracticeSession, fetchAgentReady, type PracticeStarted } from '../agent/api';
import { MIMIC_MAX, type PracticeForm } from '../agent/practice';
import { NOT_READY_TEXT, PracticeDialog } from './PracticeDialog';
import { useLibraryEvents } from './events';
import { Filters } from './Filters';
import { ImportDialog } from './ImportDialog';
import { PaperList } from './PaperList';
import { PaperView } from './PaperView';
import { SplitEditor } from './SplitEditor';
import { PrepDialog } from './PrepDialog';
import { QuestionDrawer } from './QuestionDrawer';
import { QueueBar, queueVisible } from './QueueBar';
import { ResultList, useQuestionResults } from './ResultList';
import { SearchBar } from './SearchBar';
import { EMPTY_FIND, byQuestion, hasQuery, sameFind, type FindState } from './search';
import { SelectionBar, useSelection } from './SelectionBar';
import '../chat/chat.css';
import './library.css';

export { errorText };

/** A lesson that becomes ready this soon after the click that opened it starts playing by itself. */
export const AUTOPLAY_WINDOW_MS = 15_000;
const POLL_LIVE_MS = 5000;
const POLL_DOWN_MS = 2000;
const LESSON_POLL_MS = 1500;

/** 「卷名 · 第 17 题」, the title of a question's session (§4.2). */
export const questionTitle = (paperTitle: string | null | undefined, label: string): string => (paperTitle ? `${paperTitle} · 第 ${label} 题` : `第 ${label} 题`);

interface Panel {
  q: QuestionSummary;
  title: string;
  phase: 'opening' | 'card' | 'lesson' | 'error';
  lessonId: string | null;
  sessionId: string | null;
  status: ChatStatus;
  reason: string | null;
  error: string;
  /** opened by a click / Enter (may play by itself) */
  gesture: boolean;
  autoplay: boolean;
  openedAt: number;
  key: number;
}

/** Import items to list above the papers: not a paper yet, failed, or duplicates; a photo group once. */
export function pendingItems(batches: readonly ImportBatch[]): ImportItem[] {
  const out: ImportItem[] = [];
  const groups = new Set<string>();
  for (const b of batches)
    for (const it of b.items) {
      if (it.paper_id && it.state !== 'duplicate' && it.state !== 'failed') continue;
      if (it.group && it.state !== 'duplicate') {
        const k = `${b.id}/${it.group}`;
        if (groups.has(k)) continue;
        groups.add(k);
        const n = b.items.filter((x) => x.group === it.group).length;
        out.push(n > 1 ? { ...it, name: `${it.name} 等 ${n} 张照片` } : it);
      } else out.push(it);
    }
  return out;
}

const runningBatch = (b: ImportBatch): boolean => b.status === 'running' || b.status === 'open';

export interface LibraryViewProps {
  /** the expand / new buttons when the sidebar is folded away */
  headStart?: ReactNode;
  /** the lesson panel opened / closed (the shell folds the sidebar like the chat does) */
  onPanel?: (open: boolean) => void;
  /** a session was made or written to: the sidebar should reload */
  onSessions?: () => void;
  /** the number of papers changed (the sidebar entry shows it) */
  onCount?: (n: number, more: boolean) => void;
  /** v1.4: a practice session was started: open it (default: the chat page's `/?s=` through history) */
  onPracticeSession?: (sid: string) => void;
}

/** v1.4: opens a chat session from the library inside the same shell (ChatApp follows `popstate`). */
export function openChatSession(sid: string): void {
  history.pushState(null, '', `/?s=${encodeURIComponent(sid)}`);
  window.dispatchEvent(new PopStateEvent('popstate'));
}

export function LibraryView({ headStart, onPanel, onSessions, onCount, onPracticeSession }: LibraryViewProps) {
  const [route, setRoute] = useState<LibraryRoute>(() => readRoute());
  const routeRef = useRef(route);
  routeRef.current = route;
  const [papers, setPapers] = useState<PaperSummary[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [listError, setListError] = useState('');
  const [detail, setDetail] = useState<PaperDetail | null>(null);
  const [detailError, setDetailError] = useState('');
  const [batches, setBatches] = useState<ImportBatch[]>([]);
  const [progress, setProgress] = useState<Map<string, ImportProgress>>(() => new Map());
  const [dialog, setDialog] = useState<{ files?: File[] } | null>(null);
  const [dragging, setDragging] = useState(false);
  const [queue, setQueue] = useState<QueueState | null>(null);
  const [topics, setTopics] = useState<TopicNode[] | null>(null);
  const [prepAsk, setPrepAsk] = useState<{ request: PrepRequest; title: string } | null>(null);
  const [drawer, setDrawer] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const [reviewing, setReviewing] = useState(false); // v0.9c: the split editor over the paper view
  // v1.4: the practice dialog, and whether a chat model is configured
  const [practice, setPractice] = useState<{ initial: Partial<PracticeForm>; mimicLabel?: string } | null>(null);
  const [agentReady, setAgentReady] = useState(false);
  useEffect(() => {
    const c = new AbortController();
    void fetchAgentReady(c.signal).then((ok) => !c.signal.aborted && setAgentReady(ok));
    return () => c.abort();
  }, []);
  const searchRef = useRef<HTMLInputElement>(null);
  const selection = useSelection();
  const [panel, setPanel] = useState<Panel | null>(null);
  const panelRef = useRef(panel);
  panelRef.current = panel;
  const [liveSlot, setLiveSlot] = useState<HTMLDivElement | null>(null);
  const [composerSlot, setComposerSlot] = useState<HTMLDivElement | null>(null);
  const openSeq = useRef(0);
  const onCountRef = useRef(onCount);
  onCountRef.current = onCount;
  const onPanelRef = useRef(onPanel);
  onPanelRef.current = onPanel;
  const onSessionsRef = useRef(onSessions);
  onSessionsRef.current = onSessions;

  const find: FindState = route.find ?? EMPTY_FIND;
  const questionView = !route.paper && byQuestion(route.find);
  const results = useQuestionResults(find, questionView);
  const resultsRef = useRef(results);
  resultsRef.current = results;

  // ---------------------------------------------------------------- loading
  const loadPapers = useCallback(async (): Promise<void> => {
    try {
      const list = await libraryApi.papers();
      setPapers(list.items);
      setCursor(list.next_cursor ?? null);
      setListError('');
      onCountRef.current?.(list.items.length, !!list.next_cursor);
    } catch (e) {
      setPapers((p) => p ?? []);
      setListError(errorText(e));
    }
  }, []);
  const loadMore = async (): Promise<void> => {
    if (!cursor) return;
    try {
      const list = await libraryApi.papers(cursor);
      setPapers((p) => [...(p ?? []), ...list.items.filter((x) => !p?.some((y) => y.id === x.id))]);
      setCursor(list.next_cursor ?? null);
    } catch (e) {
      setListError(errorText(e));
    }
  };
  const loadDetail = useCallback(async (pid: string): Promise<void> => {
    try {
      const d = await libraryApi.paper(pid);
      // the paper's card in the list follows (question count, 待校对 pages after a review: v0.9c)
      setPapers((ps) => (ps && ps.some((p) => p.id === pid) ? ps.map((p) => (p.id === pid ? d.paper : p)) : ps));
      if (routeRef.current.paper === pid) {
        setDetail(d);
        setDetailError('');
      }
    } catch (e) {
      if (routeRef.current.paper !== pid) return;
      setDetailError(e instanceof LessonFailed && e.reason === 'not_found' ? '没有这份卷，可能已经删除了。' : errorText(e));
    }
  }, []);

  useEffect(() => {
    void loadPapers();
  }, [loadPapers]);
  useEffect(() => {
    setDetail(null);
    setDetailError('');
    setReviewing(false);
    if (route.paper) void loadDetail(route.paper);
  }, [route.paper, loadDetail]);

  // a burst of events reloads once
  const timers = useRef<{ papers?: ReturnType<typeof setTimeout>; detail?: ReturnType<typeof setTimeout> }>({});
  const soonPapers = useCallback((): void => {
    clearTimeout(timers.current.papers);
    timers.current.papers = setTimeout(() => void loadPapers(), 300);
  }, [loadPapers]);
  const soonDetail = useCallback((): void => {
    const pid = routeRef.current.paper;
    if (!pid) return;
    clearTimeout(timers.current.detail);
    timers.current.detail = setTimeout(() => void loadDetail(pid), 300);
  }, [loadDetail]);
  useEffect(() => () => {
    clearTimeout(timers.current.papers);
    clearTimeout(timers.current.detail);
  }, []);

  // ---------------------------------------------------------------- the event stream
  const patchQuestion = useCallback((id: number, patch: Partial<QuestionSummary>): void => {
    resultsRef.current.patch(id, patch);
    setDetail((d) => (d && d.questions.some((q) => q.id === id) ? { ...d, questions: d.questions.map((q) => (q.id === id ? { ...q, ...patch } : q)) } : d));
  }, []);

  const live = useLibraryEvents({
    onImport: (p) => {
      if (p.paper_id) setProgress((m) => new Map(m).set(p.paper_id!, p));
      setBatches((bs) =>
        bs.map((b) => (b.id !== p.batch_id ? b : { ...b, items: b.items.map((it) => (it.ord !== p.ord ? it : { ...it, paper_id: p.paper_id ?? it.paper_id, state: p.state, pages_done: p.pages_done, pages_total: p.pages_total, questions: p.questions, reason: p.reason ?? it.reason })) })),
      );
      soonPapers();
      if (p.paper_id && p.paper_id === routeRef.current.paper) soonDetail();
    },
    onPaper: (c) => {
      setPapers((ps) => (ps && ps.some((p) => p.id === c.id) ? ps.map((p) => (p.id === c.id ? { ...p, status: c.status, counts: c.counts, split_rev: c.rev } : p)) : ps));
      if (!papers?.some((p) => p.id === c.id)) soonPapers();
      if (c.id === routeRef.current.paper) soonDetail();
    },
    onQueue: (s) => setQueue(s),
    onQuestion: (s) => {
      // a `question` event is a snapshot: no `answer_check` = not compared (any earlier mark goes)
      patchQuestion(s.id, { prep: s.prep, lesson_id: s.lesson_id ?? null, prep_reason: s.reason ?? null, answer_check: s.answer_check ?? null });
      const pn = panelRef.current;
      if (pn && pn.q.id === s.id && pn.phase === 'card' && (s.prep === 'failed' || s.prep === 'ready')) void checkLesson();
    },
  });

  // polling while something is imported (the stream may be down; a missed event must not leave 「导入中」 forever)
  const importing = !!papers?.some((p) => p.status === 'importing') || batches.some(runningBatch) || detail?.paper.status === 'importing';
  useEffect(() => {
    if (!importing) return;
    const timer = setInterval(() => {
      void loadPapers();
      if (routeRef.current.paper) void loadDetail(routeRef.current.paper);
      setBatches((bs) => {
        for (const b of bs.filter(runningBatch))
          void libraryApi
            .getImport(b.id)
            .then((nb) => setBatches((x) => x.map((y) => (y.id === nb.id ? nb : y))))
            .catch(() => {});
        return bs;
      });
    }, live ? POLL_LIVE_MS : POLL_DOWN_MS);
    return () => clearInterval(timer);
  }, [importing, live, loadPapers, loadDetail]);

  // ---------------------------------------------------------------- routing
  const navigate = useCallback((input: LibraryRoute, replace = false): void => {
    // the home keeps its search while a question opens and closes; a paper view has none
    const cur = routeRef.current;
    const r: LibraryRoute = input.find === undefined && !input.paper && !cur.paper && cur.find ? { ...input, find: cur.find } : input;
    const url = routeUrl(r);
    if (url !== location.pathname + location.search) history[replace ? 'replaceState' : 'pushState'](null, '', url);
    routeRef.current = r;
    setRoute(r);
  }, []);
  useEffect(() => {
    const onPop = (): void => {
      if (!isLibraryPath(location.pathname)) return;
      const r = readRoute();
      routeRef.current = r;
      setRoute(r);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  // ---------------------------------------------------------------- the lesson panel
  const checkLesson = useCallback(async (): Promise<void> => {
    const pn = panelRef.current;
    if (!pn || pn.phase !== 'card') return;
    const seq = openSeq.current;
    let lessonId = pn.lessonId;
    if (!lessonId) {
      // the queue held the lesson back (paused, daily cap): it is attached to the question once its job starts
      const d = await libraryApi.question(pn.q.id).catch(() => null);
      if (seq !== openSeq.current || !d) return;
      patchQuestion(pn.q.id, { prep: d.prep, lesson_id: d.lesson_id ?? null, prep_reason: d.prep_reason ?? null });
      if (!d.lesson_id) return;
      lessonId = d.lesson_id;
      setPanel((p) => (p && p.q.id === pn.q.id ? { ...p, lessonId } : p));
    }
    const s = await lessonStatus(lessonId);
    if (seq !== openSeq.current || !s) return;
    patchQuestion(pn.q.id, { prep: prepOf(s.status), lesson_id: lessonId, prep_reason: s.reason ?? null });
    if (s.status === 'ready') {
      const soon = pn.gesture && Date.now() - pn.openedAt < AUTOPLAY_WINDOW_MS;
      setPanel((p) => (p && p.q.id === pn.q.id ? (soon ? { ...p, phase: 'lesson', status: 'ready', autoplay: true } : { ...p, status: 'ready' }) : p));
    } else if (s.status === 'failed') setPanel((p) => (p && p.q.id === pn.q.id ? { ...p, status: 'failed', reason: s.reason ?? 'failed' } : p));
  }, [patchQuestion]);

  const preparing = panel?.phase === 'card' && panel.status === 'preparing';
  useEffect(() => {
    if (!preparing) return;
    const timer = setInterval(() => void checkLesson(), LESSON_POLL_MS);
    return () => clearInterval(timer);
  }, [preparing, checkLesson]);

  const paperTitleOf = (q: QuestionSummary): string | null => (detail?.paper.id === q.paper_id ? detail.paper.title : (papers?.find((p) => p.id === q.paper_id)?.title ?? q.paper_name ?? null));

  const openQ = useCallback(
    async (q: QuestionSummary, opts: { gesture: boolean; retry?: boolean; paperTitle?: string | null }): Promise<void> => {
      const seq = ++openSeq.current;
      const title = questionTitle(opts.paperTitle, q.label);
      setPanel({ q, title, phase: 'opening', lessonId: q.lesson_id ?? null, sessionId: null, status: 'preparing', reason: null, error: '', gesture: opts.gesture, autoplay: false, openedAt: Date.now(), key: Date.now() });
      onPanelRef.current?.(true);
      try {
        const o = await openQuestion(q, opts.retry);
        if (seq !== openSeq.current) return;
        const st = o.lesson?.status;
        patchQuestion(q.id, { lesson_id: o.lesson_id, prep: st ? prepOf(st) : o.lesson_id ? 'running' : 'queued', prep_reason: o.lesson?.reason ?? null });
        onSessionsRef.current?.();
        const base = { lessonId: o.lesson_id, sessionId: o.session_id };
        if (st === 'ready') setPanel((p) => p && { ...p, ...base, phase: 'lesson', status: 'ready', autoplay: opts.gesture });
        else if (st === 'failed') setPanel((p) => p && { ...p, ...base, phase: 'card', status: 'failed', reason: o.lesson?.reason ?? 'failed' });
        else setPanel((p) => p && { ...p, ...base, phase: 'card', status: 'preparing' });
      } catch (e) {
        if (seq !== openSeq.current) return;
        setPanel((p) => p && { ...p, phase: 'error', error: errorText(e) });
      }
    },
    [patchQuestion],
  );

  const open = (q: QuestionSummary): void => {
    if (panel?.q.id === q.id && panel.phase !== 'error') return;
    navigate({ paper: routeRef.current.paper, question: q.id });
    void openQ(q, { gesture: true, paperTitle: paperTitleOf(q) });
  };

  const closePanel = useCallback((): void => {
    const id = panelRef.current?.q.id;
    openSeq.current++;
    setPanel(null);
    onPanelRef.current?.(false);
    if (routeRef.current.question) navigate({ paper: routeRef.current.paper, question: null });
    // back to the row it came from
    if (id) setTimeout(() => document.getElementById(`lib-q-${id}`)?.focus(), 0);
  }, [navigate]);

  // `?q=` in the address (a reload, a bookmark, back / forward): open that question without playing by itself
  useEffect(() => {
    const id = route.question;
    if (!id) {
      if (panelRef.current) {
        openSeq.current++;
        setPanel(null);
        onPanelRef.current?.(false);
      }
      return;
    }
    if (panelRef.current?.q.id === id) return;
    const inPaper = detail?.questions.find((q) => q.id === id);
    if (route.paper && !detail && !detailError) return; // wait for the paper
    if (inPaper) void openQ(inPaper, { gesture: false, paperTitle: detail?.paper.title });
    else
      void libraryApi
        .question(id)
        .then((d) => {
          if (routeRef.current.question === id) void openQ(d, { gesture: false, paperTitle: d.paper_title });
        })
        .catch(() => navigate({ paper: routeRef.current.paper, question: null }, true));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- on route changes and once the paper is there
  }, [route.question, route.paper, !!detail, detailError]);

  // the panel leaves with the view
  useEffect(() => () => onPanelRef.current?.(false), []);

  /** one append at a time, so a question is stored before its answer */
  const qaChain = useRef<Promise<unknown>>(Promise.resolve());
  const onQa = useCallback(
    (kind: 'ask' | 'answer', text: string, spoken: boolean, board?: AnswerBoard): void => {
      const sid = panelRef.current?.sessionId;
      if (!sid) return;
      qaChain.current = qaChain.current
        .then(() => sessionsApi.append(sid, { role: kind === 'ask' ? 'user' : 'tutor', kind, text, ...(spoken ? { spoken } : {}), ...(board ? { board } : {}) }))
        .then(() => onSessionsRef.current?.())
        .catch(() => {});
    },
    [],
  );

  // ---------------------------------------------------------------- keys: Esc closes the panel, then clears the selection; `/` searches
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      const t = e.target as HTMLElement | null;
      if (e.key === '/' && !e.metaKey && !e.ctrlKey && !e.altKey) {
        if (dialog || prepAsk || practice || routeRef.current.paper || t?.closest?.('input, textarea, select, [contenteditable=true], .lesson-panel, .modal-scrim')) return;
        e.preventDefault();
        searchRef.current?.focus();
        return;
      }
      if (e.key !== 'Escape' || dialog || prepAsk || practice || drawer != null || reviewing) return;
      if (t?.closest?.('.lesson-panel, .modal-scrim, .sb')) return;
      if (panelRef.current) {
        e.preventDefault();
        closePanel();
      } else if (selection.ids.size) {
        e.preventDefault();
        selection.clear();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [dialog, prepAsk, practice, drawer, closePanel, selection, reviewing]);

  // ---------------------------------------------------------------- search, queue, prep (v0.9b)
  const setFind = useCallback(
    (next: FindState): void => {
      const cur = routeRef.current;
      if (cur.paper || sameFind(cur.find, next)) return;
      navigate({ paper: null, question: cur.question, find: next }, byQuestion(cur.find) && byQuestion(next));
    },
    [navigate],
  );

  useEffect(() => {
    let dead = false;
    libraryApi
      .queue()
      .then((s) => !dead && setQueue(s))
      .catch(() => !dead && setQueue(null));
    return () => {
      dead = true;
    };
  }, []);
  // topics for the 考点 filter (of the chosen subject)
  const subject = find.subject ?? null;
  const filtersShown = !route.paper;
  useEffect(() => {
    if (!filtersShown) return;
    let dead = false;
    libraryApi
      .topics(subject)
      .then((t) => !dead && setTopics(t))
      .catch(() => !dead && setTopics(null));
    return () => {
      dead = true;
    };
  }, [subject, filtersShown]);
  const exams = useMemo(() => [...new Set((papers ?? []).map((p) => p.meta?.exam).filter((x): x is string => !!x))], [papers]);

  const askPrep = (ids: readonly number[], force: boolean): void => {
    if (!ids.length) return;
    setNotice('');
    setPrepAsk({ request: { question_ids: [...ids], only_missing: !force, force }, title: `${ids.length} 道题` });
  };
  const askPrepRow = (q: QuestionSummary): void => askPrep(selection.ids.size ? [...selection.ids] : [q.id], false);
  const onQueued = (queued: { queued: number; reused: number; skipped: number }): void => {
    setPrepAsk(null);
    selection.clear();
    setNotice(`已加入队列：新备 ${queued.queued} 节${queued.reused ? `，复用 ${queued.reused} 道` : ''}${queued.skipped ? `，跳过 ${queued.skipped} 道` : ''}。`);
    void libraryApi.queue().then(setQueue, () => {});
    soonDetail();
    resultsRef.current.reload();
  };
  const removeFromQueue = (): void => {
    void libraryApi
      .cancelQueue({ question_ids: [...selection.ids] })
      .then((s) => {
        setQueue(s);
        setNotice('已把选中的题移出队列。');
        soonDetail();
        resultsRef.current.reload();
      })
      .catch((e) => setNotice(errorText(e)));
  };
  const openFromDrawer = (id: number): void => {
    setDrawer(null);
    navigate({ paper: routeRef.current.paper, question: id });
  };

  // ---------------------------------------------------------------- practice (v1.4)
  const practiceStarted = (s: PracticeStarted): void => {
    setPractice(null);
    setDrawer(null);
    onSessionsRef.current?.();
    (onPracticeSession ?? openChatSession)(s.session.id);
  };
  const practiceFromDrawer = (action: 'do' | 'similar', q: { id: number; label: string; paper_title: string }): void => {
    const label = questionTitle(q.paper_title, q.label);
    if (action === 'similar') {
      setDrawer(null);
      return setPractice({ initial: { source: 'mimic', questionIds: [q.id] }, mimicLabel: label });
    }
    // 「做这道题」: the generated question itself, as one card (the server places it without a model call)
    void createPracticeSession({ mode: 'mimic', question_ids: [q.id], count: 1 }, label)
      .then(practiceStarted)
      .catch((e: unknown) => setNotice(e instanceof Error && e.message ? e.message : '这道题没打开，再点一次试试。'));
  };
  const practicePaper = (): void => {
    const p = detail?.paper;
    if (p) setPractice({ initial: { source: 'mimic', paperId: p.id }, mimicLabel: `${p.title}（前 ${MIMIC_MAX} 道没有图的题）` });
  };

  // ---------------------------------------------------------------- imports
  const onStarted = (batch: ImportBatch, items: ImportItem[]): void => {
    setDialog(null);
    const merged = { ...batch, items: batch.items.length ? batch.items : items };
    setBatches((bs) => [...bs.filter((b) => b.id !== batch.id), merged]);
    if (routeRef.current.paper) navigate({ paper: null, question: null });
    void loadPapers();
  };
  const dismissPending = (): void => setBatches((bs) => bs.filter(runningBatch));

  const dragFiles = (e: DragEvent): boolean => [...e.dataTransfer.types].includes('Files');
  const onDragOver = (e: DragEvent): void => {
    if (!dragFiles(e) || dialog) return;
    e.preventDefault();
    setDragging(true);
  };
  const onDrop = (e: DragEvent): void => {
    if (!dragFiles(e) || dialog) return;
    e.preventDefault();
    setDragging(false);
    setDialog({ files: [...e.dataTransfer.files] });
  };

  // ---------------------------------------------------------------- paper actions
  const rename = (title: string): void => {
    const pid = route.paper;
    if (!pid) return;
    void libraryApi
      .patchPaper(pid, { title })
      .then((s) => {
        setDetail((d) => (d && d.paper.id === pid ? { ...d, paper: s } : d));
        setPapers((ps) => ps?.map((p) => (p.id === pid ? s : p)) ?? ps);
      })
      .catch((e) => setDetailError(errorText(e)));
  };
  const remove = (): void => {
    const pid = route.paper;
    if (!pid) return;
    void libraryApi
      .removePaper(pid)
      .then(() => {
        closePanel();
        setPapers((ps) => ps?.filter((p) => p.id !== pid) ?? ps);
        navigate({ paper: null, question: null });
        void loadPapers();
        onSessionsRef.current?.();
      })
      .catch((e) => setDetailError(errorText(e)));
  };

  // ---------------------------------------------------------------- render
  const pending = useMemo(() => pendingItems(batches), [batches]);
  const panelOpen = !!panel;
  const embed: LessonEmbed | undefined =
    panel?.phase === 'lesson' && panel.lessonId ? { thread: liveSlot, composer: composerSlot, onClose: closePanel, onQa, autoplay: panel.autoplay } : undefined;

  const cardSession: ChatSession | null = panel
    ? { id: panel.sessionId ?? '', title: panel.title, lesson_id: panel.lessonId, pinned: false, created_at: 0, updated_at: 0, status: panel.status, reason: panel.reason }
    : null;
  const problemMsg: ChatMessage | null = panel ? { id: 0, role: 'user', kind: 'problem', text: panel.q.material_id ? '' : panel.q.excerpt, material_id: panel.q.material_id ?? null, created_at: 0 } : null;

  return (
    <div
      className={`lib${panelOpen ? ' with-panel' : ''}${dragging ? ' dropping' : ''}`}
      data-view={route.paper ? 'paper' : 'home'}
      data-testid="library"
      onDragOver={onDragOver}
      onDragLeave={(e) => e.currentTarget === e.target && setDragging(false)}
      onDrop={onDrop}
    >
      <section className="lib-col" aria-label="题库">
        <header className="tc-head lib-head">
          {headStart}
          <h1 className="tc-title lib-title">题库</h1>
          {route.paper ? (
            <button
              type="button"
              className="lc-secondary lib-practice-btn"
              disabled={!agentReady || !detail || detail.paper.id !== route.paper}
              title={agentReady ? undefined : NOT_READY_TEXT}
              onClick={practicePaper}
              data-testid="practice-paper"
            >
              仿这份卷出题
            </button>
          ) : (
            <button
              type="button"
              className="lc-secondary lib-practice-btn"
              disabled={!agentReady}
              title={agentReady ? undefined : NOT_READY_TEXT}
              onClick={() => setPractice({ initial: {} })}
              data-testid="practice-open"
            >
              出一组题
            </button>
          )}
          <button type="button" className="lc-primary lib-import-btn" onClick={() => setDialog({})} data-testid="import-open">
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path d="M12 16V4M6.5 9.5L12 4l5.5 5.5M4 20h16" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" fill="none" />
            </svg>
            导入试卷
          </button>
        </header>
        {!route.paper && (
          <div className="lib-tools">
            <SearchBar value={find.find} onSearch={(t) => setFind({ ...(routeRef.current.find ?? EMPTY_FIND), find: t })} pieces={results.pieces} mode={results.mode} inputRef={searchRef} />
            <Filters
              state={find}
              onChange={setFind}
              topics={topics}
              exams={exams}
              questionView={questionView}
              onView={(q) => setFind(q ? { ...find, by: 'question' } : EMPTY_FIND)}
            />
          </div>
        )}
        {queueVisible(queue) && <QueueBar state={queue} onState={setQueue} />}
        {notice && (
          <p className="lib-notice" role="status" data-testid="lib-notice">
            {notice}
          </p>
        )}
        <div className="tc-scroll lib-scroll">
          {route.paper ? (
            <PaperView
              pid={route.paper}
              detail={detail}
              error={detailError}
              openId={panel?.q.id ?? null}
              onOpen={open}
              onBack={() => {
                closePanel();
                navigate({ paper: null, question: null });
              }}
              onRename={rename}
              onDelete={remove}
              selected={selection.ids}
              onToggle={selection.toggle}
              onSelectAll={selection.selectAll}
              onDetail={(q) => setDrawer(q.id)}
              onPrep={askPrepRow}
              onPrepPaper={(p) => setPrepAsk({ request: { paper_id: p.id, only_missing: true, force: false }, title: p.title })}
              onReview={() => setReviewing(true)}
            />
          ) : questionView ? (
            <ResultList
              results={results}
              find={find.find}
              openId={panel?.q.id ?? null}
              onOpen={open}
              onDetail={(q) => setDrawer(q.id)}
              selected={selection.ids}
              onToggle={selection.toggle}
              onSelectAll={selection.selectAll}
              onPrep={askPrepRow}
            />
          ) : (
            <PaperList
              papers={papers}
              pending={pending}
              progress={progress}
              error={listError}
              more={!!cursor}
              onMore={() => void loadMore()}
              onOpen={(pid) => navigate({ paper: pid, question: null })}
              onImport={() => setDialog({})}
              onDismissPending={dismissPending}
            />
          )}
        </div>
      </section>

      {panel && (
        <section className={`lesson-panel lib-panel${panel.phase === 'lesson' ? '' : ' card-mode'}`} aria-label="课堂" data-testid="library-panel" data-phase={panel.phase} data-question={panel.q.id}>
          <div className="lib-panel-bar">
            <button type="button" className="lib-link lib-back" onClick={closePanel} data-testid="panel-back">
              ← 题目
            </button>
            {panel.phase !== 'lesson' && (
              <>
                <h2 className="lib-panel-title">{panel.title}</h2>
                <button type="button" className="panel-close" onClick={closePanel} aria-label="收起课堂" title="收起课堂">
                  <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                    <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" fill="none" />
                  </svg>
                </button>
              </>
            )}
          </div>
          {panel.phase === 'lesson' && embed ? (
            <>
              <LessonPage key={panel.key} id={panel.lessonId!} embed={embed} />
              <div className="lib-qa">
                <div className="lib-qa-log" ref={setLiveSlot} />
                <div className="composer-slot" ref={setComposerSlot} />
              </div>
            </>
          ) : (
            <div className="lib-panel-body thread-msgs">
              {problemMsg && <ProblemMessage msg={problemMsg} />}
              {panel.phase === 'opening' && (
                <p className="lc-remark" role="status">
                  <i className="spin" aria-hidden="true" /> 正在打开…
                </p>
              )}
              {panel.phase === 'error' && (
                <div className="bubble tutor lesson-card" role="alert">
                  <strong>没有打开</strong>
                  <p className="lc-remark">{panel.error}</p>
                  <div className="lc-actions">
                    <button type="button" className="lc-secondary" onClick={() => void openQ(panel.q, { gesture: true, paperTitle: paperTitleOf(panel.q) })}>
                      再试一次
                    </button>
                  </div>
                </div>
              )}
              {panel.phase === 'card' && cardSession && (
                <>
                  <LessonCard
                    session={cardSession}
                    lessonId={panel.lessonId}
                    open={false}
                    onOpen={() => setPanel((p) => p && { ...p, phase: 'lesson', autoplay: true, key: Date.now() })}
                    onClose={closePanel}
                  />
                  {panel.status === 'failed' && (
                    <div className="lc-actions">
                      <button type="button" className="lc-secondary" onClick={() => void openQ(panel.q, { gesture: true, retry: true, paperTitle: paperTitleOf(panel.q) })} data-testid="prep-again">
                        重新备课
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </section>
      )}

      <SelectionBar ids={[...selection.ids]} onPrep={(force) => askPrep([...selection.ids], force)} onCancel={removeFromQueue} onClear={selection.clear} />
      {reviewing && route.paper && detail && detail.paper.id === route.paper && (
        <SplitEditor
          pid={route.paper}
          detail={detail}
          onClose={() => {
            setReviewing(false);
            if (routeRef.current.paper) void loadDetail(routeRef.current.paper);
          }}
          onChanged={() => {
            if (routeRef.current.paper) void loadDetail(routeRef.current.paper);
          }}
        />
      )}
      {drawer != null && (
        <QuestionDrawer
          id={drawer}
          topics={topics}
          onClose={() => setDrawer(null)}
          onOpenQuestion={openFromDrawer}
          onChanged={patchQuestion}
          onPractice={practiceFromDrawer}
          practiceReady={agentReady}
        />
      )}
      {practice && (
        <PracticeDialog initial={practice.initial} mimicLabel={practice.mimicLabel} topics={topics} ready={agentReady} onClose={() => setPractice(null)} onStarted={practiceStarted} />
      )}
      {prepAsk && <PrepDialog request={prepAsk.request} title={prepAsk.title} onClose={() => setPrepAsk(null)} onQueued={onQueued} />}
      {dialog && <ImportDialog initialFiles={dialog.files} onClose={() => setDialog(null)} onStarted={onStarted} />}
      {dragging && !dialog && (
        <div className="lib-dropmask" aria-hidden="true">
          <p>松开就导入</p>
        </div>
      )}
    </div>
  );
}
