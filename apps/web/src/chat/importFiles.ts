// What the chat does with files that are a paper or a photo of several questions, through the library's own APIs
// (docs/V09-ARCH.md §7.6; the import calls are the ones of the library's import dialog).
//
// `importFiles`: the files as one import batch (each PDF a paper, the photos one paper in file-name order), started.
// `probePhoto`: one photo as a throwaway paper of its own, to see how many questions the deterministic split finds in
// it (v0.9a ingest has no 「just count」 call: TODO backend, a `POST /api/library/probe` that splits without storing).
// With 2 or more questions on a confident split (every page ≥ 0.8) the photo stays in the library and the page asks
// which question to explain; with fewer, the probe paper is deleted again and the chat sends the photo as before.
import type { ImportBatch, ImportItem, PaperDetail, QuestionSummary } from '@lt/contracts';
import { classify, libraryApi, naturalCompare } from '../library/api';

export const MIN_SPLIT_CONFIDENCE = 0.8;
export const PROBE_TIMEOUT_MS = 20_000;
const POLL_MS = 600;

export interface Imported {
  batch: ImportBatch;
  items: ImportItem[];
  /** files that cannot be imported, with the reason */
  rejected: { name: string; error: string }[];
}

export async function importFiles(files: readonly File[]): Promise<Imported> {
  const rejected: Imported['rejected'] = [];
  const pdfs: File[] = [];
  const photos: File[] = [];
  for (const f of files) {
    const c = classify(f);
    if ('error' in c) rejected.push({ name: f.name, error: c.error });
    else (c.kind === 'pdf' ? pdfs : photos).push(f);
  }
  if (!pdfs.length && !photos.length) throw new Error(rejected[0]?.error ?? '没有可以导入的文件');
  photos.sort((a, b) => naturalCompare(a.name, b.name));
  const batch = await libraryApi.createImport({ redact_names: true, photos: 'one' });
  try {
    const group = photos.length > 1 ? `photos-${batch.id}` : null;
    const items: ImportItem[] = [];
    for (const f of pdfs) items.push(await libraryApi.uploadFile(batch.id, f));
    for (const f of photos) items.push(await libraryApi.uploadFile(batch.id, f, group));
    const started = await libraryApi.startImport(batch.id);
    return { batch: started, items, rejected };
  } catch (e) {
    void libraryApi.cancelImport(batch.id).catch(() => {});
    throw e;
  }
}

/** The progress of a batch in words: what the import card says. */
export function importSummary(b: ImportBatch): { running: boolean; text: string; papers: number; questions: number } {
  const real = b.items.filter((i) => i.state !== 'duplicate');
  const dups = b.items.length - real.length;
  const running = b.status === 'running' || b.status === 'open' || real.some((i) => i.state === 'queued' || i.state === 'running');
  const questions = real.reduce((n, i) => n + (i.questions ?? 0), 0);
  const papers = new Set(real.filter((i) => i.paper_id && i.state !== 'failed').map((i) => i.group ?? `${i.batch_id}/${i.ord}`)).size;
  const failed = real.filter((i) => i.state === 'failed' || i.state === 'cancelled').length;
  const done = real.reduce((n, i) => n + (i.pages_done ?? 0), 0);
  const total = real.reduce((n, i) => n + (i.pages_total ?? 0), 0);
  const parts: string[] = [];
  if (running) parts.push(total ? `已读 ${done}/${total} 页` : '正在读取', questions ? `已切出 ${questions} 题` : '');
  else {
    parts.push(papers ? `${papers} 份卷，共 ${questions} 题` : '没有导入新的卷');
    if (dups) parts.push(`${dups} 份已在题库`);
    if (failed) parts.push(`${failed} 份没导入成功`);
  }
  return { running, text: parts.filter(Boolean).join('，'), papers, questions };
}

export type Probe =
  | { kind: 'multi'; paperId: string; title: string; questions: QuestionSummary[]; created: boolean }
  | { kind: 'single' };

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

/** The probe's verdict on a split paper: several questions, all pages split with confidence. */
export function confidentMulti(d: Pick<PaperDetail, 'questions' | 'pages'>): boolean {
  return d.questions.length >= 2 && d.pages.length > 0 && d.pages.every((p) => p.status === 'done' && (p.confidence ?? 0) >= MIN_SPLIT_CONFIDENCE);
}

/** Imports one photo as a paper of its own and reads how it was split; never throws (any failure is `single`). */
export async function probePhoto(file: File, timeoutMs = PROBE_TIMEOUT_MS, now: () => number = Date.now): Promise<Probe> {
  let batchId: string | null = null;
  try {
    const batch = await libraryApi.createImport({ redact_names: true, photos: 'each' });
    batchId = batch.id;
    const item = await libraryApi.uploadFile(batch.id, file);
    let paperId = item.state === 'duplicate' ? (item.duplicate_of ?? null) : null;
    const created = !paperId;
    if (!paperId) {
      await libraryApi.startImport(batch.id);
      const until = now() + timeoutMs;
      for (;;) {
        const b = await libraryApi.getImport(batch.id);
        const it = b.items.find((x) => x.ord === item.ord);
        if (it && (it.state === 'done' || it.state === 'partial') && it.paper_id) {
          paperId = it.paper_id;
          break;
        }
        if (!it || it.state === 'failed' || it.state === 'cancelled' || it.state === 'duplicate' || now() > until) {
          void libraryApi.cancelImport(batch.id).catch(() => {});
          return { kind: 'single' };
        }
        await sleep(POLL_MS);
      }
    }
    const d = await libraryApi.paper(paperId);
    if (confidentMulti(d)) return { kind: 'multi', paperId, title: d.paper.title, questions: [...d.questions].sort((a, b) => a.ord - b.ord), created };
    if (created) void libraryApi.removePaper(paperId).catch(() => {});
    return { kind: 'single' };
  } catch {
    if (batchId) void libraryApi.cancelImport(batchId).catch(() => {});
    return { kind: 'single' };
  }
}
