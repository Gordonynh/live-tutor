// What the chat does with files that are a paper or a photo of several questions, through the library's own APIs
// (docs/V09-ARCH.md §7.6; the import calls are the ones of the library's import dialog).
//
// `importFiles`: the files as one import batch (each PDF a paper, the photos one paper in file-name order), started.
// `probePhoto`: `POST /api/library/probe` splits one photo and answers with its questions (a crop each) without storing
// a paper. With 2 or more questions on a confident split (≥ 0.8) the page asks which question to explain; with fewer
// the chat sends the photo as before. `importAndPrep` is 「都要」: the photo becomes a paper and is queued.
import type { ImportBatch, ImportItem, ProbeQuestion, ProbeResult } from '@lt/contracts';
import { classify, libraryApi, naturalCompare } from '../library/api';

export const MIN_SPLIT_CONFIDENCE = 0.8;
export const IMPORT_TIMEOUT_MS = 90_000;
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
  if (!pdfs.length && !photos.length) throw new Error(rejected[0]?.error ?? '这些文件导入不了：只收 PDF 和照片。');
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

export type Probe = { kind: 'multi'; questions: ProbeQuestion[] } | { kind: 'single' };

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

/** The probe's verdict on a split picture: several questions, each with its crop, the split sure of itself. */
export function confidentMulti(r: Pick<ProbeResult, 'questions' | 'confidence'>): boolean {
  return r.questions.length >= 2 && r.questions.every((q) => !!q.material_id) && (r.confidence ?? 0) >= MIN_SPLIT_CONFIDENCE;
}

/** Asks `POST /api/library/probe` how many questions one photo holds (nothing is stored but the question crops); never
 * throws (any failure, or a single question, is `single`: the chat sends the photo as before). */
export async function probePhoto(file: File): Promise<Probe> {
  try {
    const r = await libraryApi.probe(file);
    return confidentMulti(r) ? { kind: 'multi', questions: r.questions } : { kind: 'single' };
  } catch {
    return { kind: 'single' };
  }
}

/** 「都要」: the photo into the library as a paper of its own, then its questions queued for prep. Returns how many
 * lessons were queued (null: the import did not finish in time; the paper is in the library and can be prepared there). */
export async function importAndPrep(file: File, timeoutMs = IMPORT_TIMEOUT_MS, now: () => number = Date.now): Promise<{ questions: number; queued: number } | null> {
  const batch = await libraryApi.createImport({ redact_names: true, photos: 'each' });
  const item = await libraryApi.uploadFile(batch.id, file);
  let paperId = item.state === 'duplicate' ? (item.duplicate_of ?? null) : null;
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
      if (!it || it.state === 'failed' || it.state === 'cancelled' || now() > until) return null;
      await sleep(POLL_MS);
    }
  }
  const detail = await libraryApi.paper(paperId);
  const queued = await libraryApi.prep({ paper_id: paperId, only_missing: true, force: false }).catch(() => null);
  return { questions: detail.questions.length, queued: queued?.queued ?? 0 };
}
