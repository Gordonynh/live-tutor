// Review of a paper's split (docs/V09-ARCH.md §3.7, §7.4; WP9-I; contracts SplitPlan / SplitEdit / SplitEditRequest /
// SplitUndo / SplitAssist, handoff docs/handoff/V09-I0.md and V09-I.md).
//
// Left: the page thumbnails (「待校对」 on the low ones). Middle: the current page with a box per question region
// (numbered, colours alternating), answer lines hatched grey, redactions solid; the selected question's boxes have
// handles on their edges and corners (drag = recrop). Lines are buttons over the picture: click selects, Shift extends.
// Right: the questions of this page (listbox) with 改号 for the selected one. Bottom: 「本页置信度 0.62 · 缺号」.
//
// Every operation is saved at once as one revision (`PUT …/split` with `base_rev`), so ⌘Z (`POST …/split/undo`) steps
// back one operation; the questions whose picture changed are recropped by the server and flash in the list.
// 「保存」 confirms the pages looked at (`confirm`): they leave 「待校对」. Keys: ← → page, J K question, ↑ ↓ line (Shift
// extends), M merge with the next question, S split before the selected line, A selected lines → answer, I → ignored,
// R draw a redaction, ⌘Z / Ctrl+Z undo, Esc cancels a mode / the selection, then leaves. A pasted paper has no pages:
// only merge, 改号 and confirm apply, so the editor shows its questions as a list.
import { debugOn } from '../debug';
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react';
import type { PaperDetail, QType, SplitEdit, SplitPlan, SplitQuestion, SplitRelabel } from '@lt/contracts';
import './review.css';

type Rect = [number, number, number, number];

export interface PageLine {
  id: string;
  rect: Rect;
  kind: string;
  text: string;
}
export interface PageLines {
  page: number;
  w: number;
  h: number;
  lines: PageLine[];
  figures: { id: string; rect: Rect }[];
}

export class ReviewFailed extends Error {
  constructor(
    readonly status: number,
    readonly reason: string,
    message: string,
  ) {
    super(message);
  }
}

const paperAt = (pid: string): string => `/api/library/papers/${encodeURIComponent(pid)}`;

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    throw new ReviewFailed(0, 'service_unavailable', '连不上后台，稍后刷新再试。');
  }
  if (!res.ok) {
    let reason = `http_${res.status}`;
    let message = `${res.status} ${res.statusText}`;
    try {
      const d = ((await res.json()) as { detail?: { reason?: string; message?: string } | string }).detail;
      if (d && typeof d === 'object') {
        reason = d.reason ?? reason;
        message = d.message ?? message;
      }
    } catch {
      /* not JSON */
    }
    throw new ReviewFailed(res.status, reason, message);
  }
  return (await res.json()) as T;
}

const post = (body: unknown, method = 'POST'): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const reviewApi = {
  plan: (pid: string): Promise<SplitPlan> => call<SplitPlan>(`${paperAt(pid)}/split`),
  lines: (pid: string, n: number): Promise<PageLines> => call<PageLines>(`${paperAt(pid)}/pages/${n}/lines`),
  edit: (pid: string, baseRev: number, edits: SplitEdit[]): Promise<SplitPlan> => call<SplitPlan>(`${paperAt(pid)}/split`, post({ base_rev: baseRev, edits }, 'PUT')),
  undo: (pid: string, baseRev: number): Promise<SplitPlan> => call<SplitPlan>(`${paperAt(pid)}/split/undo`, post({ base_rev: baseRev })),
  assistAvailable: (pid: string): Promise<{ available: boolean }> => call<{ available: boolean }>(`${paperAt(pid)}/split/assist`),
  assist: (pid: string, pages: number[]): Promise<SplitPlan> => call<SplitPlan>(`${paperAt(pid)}/split/assist`, post({ pages })),
};

export const REVIEW_BELOW = 0.8;

const FLAG_TEXT: Record<string, string> = {
  gap: '缺号',
  tall: '一道题占了大半页',
  figure_unassigned: '有图没归到题',
  mid_column: '题号在栏中间',
  unassigned_lines: '有文字没归到题',
  no_questions: '这页没切出题',
  assist_rejected: '自动重切没采用',
  failed: '这页没读出来',
};

/** Below this the page's split is called unsure; the number itself is debug information (docs/COPY-STYLE.md). */
export const UNSURE_BELOW = 0.8;

export function confidenceText(confidence: number, debug: boolean = debugOn()): string[] {
  if (debug) return [`本页置信度 ${confidence.toFixed(2)}`];
  return confidence < UNSURE_BELOW ? ['这页切得不太确定'] : [];
}

const QTYPE_TEXT: Record<QType, string> = { choice: '单选', multi: '多选', blank: '填空', answer: '解答', judge: '判断', other: '其他' };

const OP_TEXT: Record<string, string> = { merge: '合并', split: '拆开', recrop: '改框', mark: '标记', redact: '涂掉', relabel: '改号', confirm: '确认' };

/** Keys of the questions that differ between two plans (new or changed): they flash after a save. */
export function changedKeys(before: SplitPlan | null, after: SplitPlan): string[] {
  const old = new Map((before?.questions ?? []).map((q) => [q.key, JSON.stringify({ ...q, confidence: 0 })]));
  return after.questions.filter((q) => old.get(q.key) !== JSON.stringify({ ...q, confidence: 0 })).map((q) => q.key);
}

/** The questions with a region on page `n`, in paper order. */
export function questionsOn(plan: SplitPlan, n: number): SplitQuestion[] {
  return plan.questions.filter((q) => q.regions.some((r) => r.page === n));
}

/** Who holds line `id`: the question key and whether it is an answer line; null = nobody (ignored, heading…). */
export function ownerOf(plan: SplitPlan, id: string): { key: string; answer: boolean } | null {
  for (const q of plan.questions) {
    if (q.regions.some((r) => r.lines.includes(id))) return { key: q.key, answer: (q.answer_lines ?? []).includes(id) };
  }
  return null;
}

/** The first page to show: the first one below REVIEW_BELOW, else the first. */
export function firstPage(plan: SplitPlan): number | null {
  if (!plan.pages.length) return null;
  return (plan.pages.find((p) => p.confidence < REVIEW_BELOW) ?? plan.pages[0]).n;
}

const clamp01 = (v: number): number => Math.min(1, Math.max(0, v));
const r5 = (v: number): number => Math.round(v * 1e5) / 1e5;

/** A rect fixed up for the contract: ordered, inside 0..1, at least a sliver wide and high. */
export function normRect(a: [number, number], b: [number, number]): Rect | null {
  const x0 = clamp01(Math.min(a[0], b[0]));
  const x1 = clamp01(Math.max(a[0], b[0]));
  const y0 = clamp01(Math.min(a[1], b[1]));
  const y1 = clamp01(Math.max(a[1], b[1]));
  if (x1 - x0 < 0.005 || y1 - y0 < 0.003) return null;
  return [r5(x0), r5(y0), r5(x1), r5(y1)];
}

type Handle = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw';
const HANDLES: Handle[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];

/** The rect after dragging handle `h` to point `p`. */
export function dragRect(r: Rect, h: Handle, p: [number, number]): Rect | null {
  let [x0, y0, x1, y1] = r;
  if (h.includes('w')) x0 = p[0];
  if (h.includes('e')) x1 = p[0];
  if (h.includes('n')) y0 = p[1];
  if (h.includes('s')) y1 = p[1];
  return normRect([x0, y0], [x1, y1]);
}

interface Drag {
  kind: 'handle' | 'redact' | 'add';
  key?: string;
  region?: number;
  handle?: Handle;
  start: [number, number];
  rect: Rect | null;
}

export interface SplitEditorProps {
  pid: string;
  detail: PaperDetail;
  onClose: () => void;
  /** after every saved operation (the paper view reloads its questions) */
  onChanged: () => void;
}

export function SplitEditor({ pid, detail, onClose, onChanged }: SplitEditorProps) {
  const [plan, setPlan] = useState<SplitPlan | null>(null);
  const [page, setPage] = useState<number | null>(null);
  const [lines, setLines] = useState<Map<number, PageLines>>(() => new Map());
  const [selQ, setSelQ] = useState<string | null>(null);
  const [selLines, setSelLines] = useState<string[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [mode, setMode] = useState<'idle' | 'redact' | 'add'>('idle');
  const [drag, setDrag] = useState<Drag | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [remark, setRemark] = useState('');
  const [flash, setFlash] = useState<Set<string>>(() => new Set());
  const [visited, setVisited] = useState<Set<number>>(() => new Set());
  const [assistOk, setAssistOk] = useState<boolean | null>(null);
  const [relabel, setRelabel] = useState<{ label: string; qtype: QType; section: string } | null>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const planRef = useRef<SplitPlan | null>(null);
  planRef.current = plan;
  const textPaper = detail.paper.source !== 'upload';

  // ---------------------------------------------------------------- loading
  useEffect(() => {
    let dead = false;
    reviewApi
      .plan(pid)
      .then((p) => {
        if (dead) return;
        setPlan(p);
        const n = firstPage(p);
        setPage(n);
        setSelQ((n != null ? questionsOn(p, n)[0]?.key : p.questions[0]?.key) ?? null);
      })
      .catch((e: unknown) => !dead && setError(e instanceof Error ? e.message : String(e)));
    reviewApi
      .assistAvailable(pid)
      .then((a) => !dead && setAssistOk(a.available))
      .catch(() => !dead && setAssistOk(false));
    rootRef.current?.focus();
    return () => {
      dead = true;
    };
  }, [pid]);

  useEffect(() => {
    if (page == null || lines.has(page)) return;
    let dead = false;
    reviewApi
      .lines(pid, page)
      .then((l) => !dead && setLines((m) => new Map(m).set(page, l)))
      .catch(() => !dead && setLines((m) => new Map(m).set(page, { page, w: 0, h: 0, lines: [], figures: [] })));
    return () => {
      dead = true;
    };
  }, [pid, page, lines]);

  useEffect(() => {
    if (page != null) setVisited((v) => (v.has(page) ? v : new Set(v).add(page)));
  }, [page]);

  const onPage = useMemo(() => (plan && page != null ? questionsOn(plan, page) : (plan?.questions ?? [])), [plan, page]);
  const pageInfo = plan?.pages.find((p) => p.n === page) ?? null;
  const pageLines = page != null ? lines.get(page) : undefined;
  const selected = plan?.questions.find((q) => q.key === selQ) ?? null;

  useEffect(() => {
    setRelabel(selected ? { label: selected.label, qtype: selected.qtype, section: selected.section == null ? '' : String(selected.section) } : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when another question or revision is selected
  }, [selected?.key, plan?.rev]);

  // ---------------------------------------------------------------- saving
  const take = useCallback(
    (next: SplitPlan, what: string): void => {
      const keys = changedKeys(planRef.current, next);
      setPlan(next);
      setFlash(new Set(keys));
      setTimeout(() => setFlash(new Set()), 1400);
      setRemark(what);
      setError('');
      setSelLines([]);
      setSelQ((k) => (k && next.questions.some((q) => q.key === k) ? k : (questionsOn(next, page ?? -1)[0]?.key ?? next.questions[0]?.key ?? null)));
      onChanged();
    },
    [onChanged, page],
  );

  const failed = useCallback(async (e: unknown): Promise<void> => {
    if (e instanceof ReviewFailed && e.reason === 'split_rev_changed') {
      setError('切分已经被改过了，已重新读取。');
      try {
        setPlan(await reviewApi.plan(pid));
      } catch {
        /* keep the message */
      }
      return;
    }
    setError(e instanceof Error ? e.message : String(e));
  }, [pid]);

  const send = useCallback(
    async (edits: SplitEdit[]): Promise<SplitPlan | null> => {
      const p = planRef.current;
      if (!p || busy) return null;
      setBusy(true);
      try {
        const next = await reviewApi.edit(pid, p.rev, edits);
        take(next, `已保存：${edits.map((e) => OP_TEXT[e.op] ?? e.op).join('、')}（第 ${next.rev} 版）`);
        return next;
      } catch (e) {
        await failed(e);
        return null;
      } finally {
        setBusy(false);
      }
    },
    [pid, busy, take, failed],
  );

  const undo = useCallback(async (): Promise<void> => {
    const p = planRef.current;
    if (!p || busy) return;
    setBusy(true);
    try {
      const next = await reviewApi.undo(pid, p.rev);
      take(next, `已撤销，回到第 ${next.rev} 版`);
    } catch (e) {
      if (e instanceof ReviewFailed && e.reason === 'nothing_to_undo') setRemark('没有可以撤销的了。');
      else await failed(e);
    } finally {
      setBusy(false);
    }
  }, [pid, busy, take, failed]);

  const save = useCallback(async (): Promise<void> => {
    const pages = [...visited].filter((n) => plan?.pages.some((p) => p.n === n)).sort((a, b) => a - b);
    if (pages.length) {
      const next = await send([{ op: 'confirm', pages }]);
      if (!next) return;
    }
    onClose();
  }, [visited, plan, send, onClose]);

  const assist = useCallback(async (): Promise<void> => {
    if (page == null || busy) return;
    setBusy(true);
    try {
      const next = await reviewApi.assist(pid, [page]);
      take(next, next.author === 'model' ? `已自动重切这一页（第 ${next.rev} 版）` : '自动重切没采用，这页保持原样。');
    } catch (e) {
      await failed(e);
    } finally {
      setBusy(false);
    }
  }, [pid, page, busy, take, failed]);

  // ---------------------------------------------------------------- operations
  const merge = (): void => {
    if (!plan || !selected) return;
    const i = plan.questions.findIndex((q) => q.key === selected.key);
    const next = plan.questions[i + 1];
    if (!next) return setRemark('这是最后一道题，后面没有可以合并的。');
    void send([{ op: 'merge', question: selected.key, next: next.key }]);
  };
  const orderedSel = (): string[] => {
    const order = new Map((pageLines?.lines ?? []).map((l, i) => [l.id, i]));
    return [...selLines].sort((a, b) => (order.get(a) ?? 0) - (order.get(b) ?? 0));
  };
  const split = (): void => {
    if (!plan) return;
    const first = orderedSel()[0];
    if (!first) return setRemark('先选中新题开头的那一行，再按 S。');
    const own = ownerOf(plan, first);
    if (!own || own.answer) return setRemark('选中的行不是题目行，不能从这里拆。');
    void send([{ op: 'split', question: own.key, before: first }]);
  };
  const mark = (to: 'answer' | 'ignore' | 'question'): void => {
    if (!plan) return;
    const ids = orderedSel();
    if (!ids.length) return setRemark('先点选要标记的行。');
    if (to === 'ignore') return void send([{ op: 'mark', lines: ids, to: 'ignore' }]);
    const own = ownerOf(plan, ids[0]);
    const key = to === 'answer' ? (own?.key ?? selected?.key) : (selected?.key ?? own?.key);
    if (!key) return setRemark('先选中一道题。');
    void send([{ op: 'mark', lines: ids, to, question: key }]);
  };
  const commitRelabel = (): void => {
    if (!selected || !relabel) return;
    const e: SplitRelabel = { op: 'relabel', question: selected.key };
    let any = false;
    if (relabel.label.trim() && relabel.label.trim() !== selected.label) {
      e.label = relabel.label.trim();
      any = true;
    }
    if (relabel.qtype !== selected.qtype) {
      e.qtype = relabel.qtype;
      any = true;
    }
    const sec = relabel.section === '' ? null : Number(relabel.section);
    if (sec !== (selected.section ?? null)) {
      e.section = sec;
      any = true;
    }
    if (any) void send([e]);
  };

  // ---------------------------------------------------------------- keys
  const pageIdx = plan && page != null ? plan.pages.findIndex((p) => p.n === page) : -1;
  const goPage = (d: number): void => {
    if (!plan || pageIdx < 0) return;
    const p = plan.pages[pageIdx + d];
    if (!p) return;
    setPage(p.n);
    setSelLines([]);
    setCursor(null);
    setSelQ(questionsOn(plan, p.n)[0]?.key ?? selQ);
  };
  const goQuestion = (d: number): void => {
    const list = onPage;
    if (!list.length) return;
    const i = list.findIndex((q) => q.key === selQ);
    const next = list[Math.min(list.length - 1, Math.max(0, i < 0 ? 0 : i + d))];
    setSelQ(next.key);
    [...document.querySelectorAll<HTMLElement>('[data-rv-question]')].find((el) => el.dataset.rvQuestion === next.key)?.scrollIntoView?.({ block: 'nearest' });
  };
  const goLine = (d: number, extend: boolean): void => {
    const all = pageLines?.lines ?? [];
    if (!all.length) return;
    const i = all.findIndex((l) => l.id === cursor);
    const next = all[Math.min(all.length - 1, Math.max(0, i < 0 ? (d > 0 ? 0 : all.length - 1) : i + d))];
    setCursor(next.id);
    setSelLines((s) => (extend ? [...new Set([...s, next.id])] : [next.id]));
    const own = plan ? ownerOf(plan, next.id) : null;
    if (own && !extend) setSelQ(own.key);
  };

  const onKey = (e: ReactKeyboardEvent<HTMLDivElement>): void => {
    const t = e.target as HTMLElement;
    if (t.closest('input, select, textarea')) {
      if (e.key === 'Escape') (t as HTMLElement).blur();
      return;
    }
    const k = e.key;
    if ((e.metaKey || e.ctrlKey) && k.toLowerCase() === 'z') {
      e.preventDefault();
      void undo();
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const act: Record<string, () => void> = {
      ArrowLeft: () => goPage(-1),
      ArrowRight: () => goPage(1),
      ArrowDown: () => goLine(1, e.shiftKey),
      ArrowUp: () => goLine(-1, e.shiftKey),
      j: () => goQuestion(1),
      k: () => goQuestion(-1),
      m: merge,
      s: split,
      a: () => mark('answer'),
      i: () => mark('ignore'),
      r: () => setMode((m) => (m === 'redact' ? 'idle' : 'redact')),
      Escape: () => {
        if (drag) setDrag(null);
        else if (mode !== 'idle') setMode('idle');
        else if (selLines.length) setSelLines([]);
        else onClose();
      },
    };
    const fn = act[k.length === 1 ? k.toLowerCase() : k];
    if (!fn || (textPaper && !['j', 'k', 'm', 'Escape'].includes(k.length === 1 ? k.toLowerCase() : k))) return;
    e.preventDefault();
    fn();
  };

  // ---------------------------------------------------------------- pointer (handles, redaction, a new region)
  const at = (e: { clientX: number; clientY: number }): [number, number] => {
    const b = sheetRef.current?.getBoundingClientRect();
    if (!b || !b.width || !b.height) return [0, 0];
    return [clamp01((e.clientX - b.left) / b.width), clamp01((e.clientY - b.top) / b.height)];
  };
  const startHandle = (e: ReactPointerEvent, key: string, region: number, handle: Handle, rect: Rect): void => {
    e.stopPropagation();
    e.preventDefault();
    (e.target as Element).setPointerCapture?.(e.pointerId);
    setDrag({ kind: 'handle', key, region, handle, start: at(e), rect });
  };
  const onSheetDown = (e: ReactPointerEvent<HTMLDivElement>): void => {
    if (mode === 'idle' || e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const p = at(e);
    setDrag({ kind: mode, start: p, rect: null });
  };
  const onSheetMove = (e: ReactPointerEvent<HTMLDivElement>): void => {
    if (!drag) return;
    const p = at(e);
    if (drag.kind === 'handle' && plan && drag.key != null && drag.region != null && drag.handle) {
      const q = plan.questions.find((x) => x.key === drag.key);
      const base = q?.regions[drag.region]?.rect as Rect | undefined;
      if (base) setDrag({ ...drag, rect: dragRect(base, drag.handle, p) });
    } else {
      setDrag({ ...drag, rect: normRect(drag.start, p) });
    }
  };
  const onSheetUp = (): void => {
    const d = drag;
    setDrag(null);
    if (!d || !d.rect || page == null) return;
    if (d.kind === 'handle' && d.key != null && d.region != null) void send([{ op: 'recrop', question: d.key, region: d.region, page, rect: d.rect }]);
    else if (d.kind === 'redact') {
      setMode('idle');
      void send([{ op: 'redact', page, rect: d.rect }]);
    } else if (d.kind === 'add' && selected) {
      setMode('idle');
      void send([{ op: 'recrop', question: selected.key, region: null, page, rect: d.rect }]);
    }
  };

  const clickLine = (id: string, shift: boolean): void => {
    setCursor(id);
    if (shift && selLines.length) {
      const all = (pageLines?.lines ?? []).map((l) => l.id);
      const a = all.indexOf(cursor ?? selLines[selLines.length - 1]);
      const b = all.indexOf(id);
      const [lo, hi] = a < b ? [a, b] : [b, a];
      setSelLines([...new Set([...selLines, ...all.slice(lo, hi + 1)])]);
    } else {
      setSelLines((s) => (s.length === 1 && s[0] === id ? [] : [id]));
      const own = plan ? ownerOf(plan, id) : null;
      if (own) setSelQ(own.key);
    }
  };

  // ---------------------------------------------------------------- render
  const colour = new Map((plan?.questions ?? []).map((q, i) => [q.key, i % 3]));
  const answerSet = new Set((plan?.questions ?? []).flatMap((q) => q.answer_lines ?? []));
  const ignoredSet = new Set(plan?.ignored ?? []);
  const flags = (pageInfo?.flags ?? []).map((f) => FLAG_TEXT[f] ?? f);
  const pct = (v: number): string => `${(v * 100).toFixed(3)}%`;
  const boxStyle = (r: readonly number[]) => ({ left: pct(r[0]), top: pct(r[1]), width: pct(r[2] - r[0]), height: pct(r[3] - r[1]) });

  return (
    <div className="rv" role="dialog" aria-modal="true" aria-label="校对切分" data-testid="split-editor" data-rev={plan?.rev ?? ''} tabIndex={-1} ref={rootRef} onKeyDown={onKey}>
      <header className="rv-head">
        <h2>校对切分</h2>
        <span className="rv-sub">
          {detail.paper.title}
          {plan ? ` · 第 ${plan.rev} 版` : ''}
        </span>
        <div className="rv-actions">
          {!textPaper && (
            <button
              type="button"
              className="lc-secondary"
              disabled={!assistOk || busy || page == null}
              title={assistOk ? '把这一页自动再切一次' : '还没接能看图的模型，去模型设置里接一个才能用'}
              onClick={() => void assist()}
              data-testid="rv-assist"
            >
              自动重切
            </button>
          )}
          <button type="button" className="lc-secondary" disabled={busy || !plan?.base_rev} onClick={() => void undo()} title="撤销到上一版（⌘Z）" data-testid="rv-undo">
            撤销
          </button>
          <button type="button" className="lc-primary" disabled={busy || !plan} onClick={() => void save()} title="确认看过的页，离开「待校对」" data-testid="rv-save">
            保存
          </button>
          <button type="button" className="lc-secondary" onClick={onClose} title="不确认，直接退出（Esc）" data-testid="rv-close">
            退出
          </button>
        </div>
      </header>

      <div className={`rv-body${textPaper ? ' text' : ''}`}>
        {!textPaper && plan && (
          <nav className="rv-pages" aria-label="页">
            {plan.pages.map((p) => (
              <button
                key={p.n}
                type="button"
                className={`rv-thumb${p.n === page ? ' on' : ''}`}
                aria-current={p.n === page ? 'page' : undefined}
                onClick={() => {
                  setPage(p.n);
                  setSelLines([]);
                  setSelQ(questionsOn(plan, p.n)[0]?.key ?? selQ);
                }}
                data-testid="rv-thumb"
                data-page={p.n}
              >
                <img src={`${paperAt(pid)}/pages/${p.n}`} alt="" loading="lazy" />
                <span>
                  第 {p.n + 1} 页{p.confidence < REVIEW_BELOW ? <b className="rv-low"> 待校对</b> : null}
                </span>
              </button>
            ))}
          </nav>
        )}

        {!textPaper && (
          <div className="rv-stage">
            {plan && page != null && (
              <div
                className={`rv-sheet${mode !== 'idle' ? ' drawing' : ''}`}
                ref={sheetRef}
                style={pageLines && pageLines.w ? { aspectRatio: `${pageLines.w} / ${pageLines.h}` } : undefined}
                onPointerDown={onSheetDown}
                onPointerMove={onSheetMove}
                onPointerUp={onSheetUp}
                data-testid="rv-sheet"
                data-page={page}
              >
                <img src={`${paperAt(pid)}/pages/${page}`} alt={`第 ${page + 1} 页`} draggable={false} />
                {plan.questions.flatMap((q) =>
                  (q.masks ?? []).filter((m) => m.page === page).map((m, i) => <div key={`m-${q.key}-${i}`} className="rv-mask" style={boxStyle(m.rect)} aria-hidden="true" />),
                )}
                {(pageLines?.lines ?? []).map((l) => {
                  const own = ownerOf(plan, l.id);
                  const cls = ['rv-line', answerSet.has(l.id) ? 'answer' : '', ignoredSet.has(l.id) ? 'ignored' : '', selLines.includes(l.id) ? 'sel' : '', cursor === l.id ? 'cursor' : '', own ? `c${colour.get(own.key)}` : 'free']
                    .filter(Boolean)
                    .join(' ');
                  return (
                    <button
                      key={l.id}
                      type="button"
                      tabIndex={-1}
                      className={cls}
                      style={boxStyle(l.rect)}
                      aria-pressed={selLines.includes(l.id)}
                      aria-label={`${l.text}${answerSet.has(l.id) ? '（答案）' : ignoredSet.has(l.id) ? '（忽略）' : ''}`}
                      onPointerDown={(e) => mode === 'idle' && e.stopPropagation()}
                      onClick={(e) => mode === 'idle' && clickLine(l.id, e.shiftKey)}
                      data-line={l.id}
                    />
                  );
                })}
                {plan.questions.flatMap((q) =>
                  q.regions.map((r, i) => {
                    if (r.page !== page) return null;
                    const sel = q.key === selQ;
                    const rect = drag?.kind === 'handle' && drag.key === q.key && drag.region === i && drag.rect ? drag.rect : (r.rect as Rect);
                    return (
                      <div key={`r-${q.key}-${i}`} className={`rv-box c${colour.get(q.key)}${sel ? ' sel' : ''}${flash.has(q.key) ? ' flash' : ''}`} style={boxStyle(rect)} data-box={q.key} data-region={i}>
                        <span className="rv-tag">{q.label}</span>
                        {sel &&
                          HANDLES.map((h) => (
                            <span key={h} className={`rv-h ${h}`} onPointerDown={(e) => startHandle(e, q.key, i, h, r.rect as Rect)} aria-hidden="true" data-handle={h} />
                          ))}
                      </div>
                    );
                  }),
                )}
                {drag && drag.kind !== 'handle' && drag.rect && <div className={`rv-draft ${drag.kind}`} style={boxStyle(drag.rect)} aria-hidden="true" />}
              </div>
            )}
          </div>
        )}

        <aside className="rv-list" aria-label="这一页的题">
          <div role="listbox" aria-label="题目" aria-activedescendant={selQ ? `rvq-${selQ}` : undefined} data-testid="rv-questions">
            {onPage.map((q) => (
              <div
                key={q.key}
                id={`rvq-${q.key}`}
                role="option"
                aria-selected={q.key === selQ}
                className={`rv-q${q.key === selQ ? ' sel' : ''}${flash.has(q.key) ? ' flash' : ''}`}
                onClick={() => setSelQ(q.key)}
                data-rv-question={q.key}
                data-testid="rv-question"
              >
                <span className={`rv-dot c${colour.get(q.key)}`} aria-hidden="true" />
                <strong>第 {q.label} 题</strong>
                <span className="q-tag soft">{QTYPE_TEXT[q.qtype]}</span>
                {(q.answer_lines?.length ?? 0) > 0 && <span className="q-tag soft">有答案行</span>}
                <p>{q.text ? q.text.slice(0, 60) : '（没有文字，只有图）'}</p>
              </div>
            ))}
            {plan && onPage.length === 0 && <p className="rv-empty">这一页没有题。</p>}
          </div>
          {selected && relabel && (
            <div className="rv-relabel" data-testid="rv-relabel">
              <label>
                题号
                <input value={relabel.label} maxLength={20} onChange={(e) => setRelabel({ ...relabel, label: e.target.value })} onBlur={commitRelabel} onKeyDown={(e) => e.key === 'Enter' && commitRelabel()} />
              </label>
              <label>
                题型
                <select value={relabel.qtype} onChange={(e) => setRelabel({ ...relabel, qtype: e.target.value as QType })} onBlur={commitRelabel}>
                  {Object.entries(QTYPE_TEXT).map(([v, t]) => (
                    <option key={v} value={v}>
                      {t}
                    </option>
                  ))}
                </select>
              </label>
              {plan && plan.sections.length > 0 && (
                <label>
                  大题
                  <select value={relabel.section} onChange={(e) => setRelabel({ ...relabel, section: e.target.value })} onBlur={commitRelabel}>
                    <option value="">不属于大题</option>
                    {plan.sections.map((s) => (
                      <option key={s.ord} value={String(s.ord)}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <div className="rv-tools">
                <button type="button" onClick={merge} disabled={busy} title="M">
                  与下一题合并
                </button>
                {!textPaper && (
                  <>
                    <button type="button" onClick={split} disabled={busy || !selLines.length} title="S">
                      从选中行拆开
                    </button>
                    <button type="button" onClick={() => mark('answer')} disabled={busy || !selLines.length} title="A">
                      标为答案
                    </button>
                    <button type="button" onClick={() => mark('question')} disabled={busy || !selLines.length}>
                      标为题目
                    </button>
                    <button type="button" onClick={() => mark('ignore')} disabled={busy || !selLines.length} title="I">
                      忽略
                    </button>
                    <button type="button" className={mode === 'redact' ? 'on' : ''} onClick={() => setMode((m) => (m === 'redact' ? 'idle' : 'redact'))} title="R">
                      涂掉一块
                    </button>
                    <button type="button" className={mode === 'add' ? 'on' : ''} onClick={() => setMode((m) => (m === 'add' ? 'idle' : 'add'))}>
                      给这题加一段
                    </button>
                  </>
                )}
              </div>
            </div>
          )}
        </aside>
      </div>

      <footer className="rv-foot">
        <span data-testid="rv-status">
          {textPaper
            ? '粘贴的卷没有页面：可以合并（M）、改号'
            : pageInfo
              ? [...confidenceText(pageInfo.confidence), ...flags].join(' · ')
              : plan
                ? ''
                : '加载中…'}
        </span>
        {mode === 'redact' && <span className="rv-mode">在页面上拖出要涂掉的范围（Esc 取消）</span>}
        {mode === 'add' && <span className="rv-mode">拖出这道题漏掉的那一段（Esc 取消）</span>}
        {busy && (
          <span role="status">
            <i className="spin" aria-hidden="true" /> 保存中…
          </span>
        )}
        {error ? (
          <span className="rv-error" role="alert">
            {error}
          </span>
        ) : (
          remark && (
            <span className="rv-remark" role="status" data-testid="rv-remark">
              {remark}
            </span>
          )
        )}
        <span className="rv-keys" aria-hidden="true">
          ← → 换页 · J K 换题 · ↑ ↓ 选行 · M 合并 · S 拆开 · A 答案 · I 忽略 · R 涂掉 · ⌘Z 撤销 · Esc 退出
        </span>
      </footer>
    </div>
  );
}
