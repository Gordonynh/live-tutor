// 「这像是试卷」 (docs/V09-ARCH.md §7.6): the chat's new-problem box takes several files now; more than one file, or a
// PDF of more than two pages, is probably a whole paper rather than one problem. The page count of a PDF is read from
// the file itself (no PDF library): the number of page objects, else the largest /Count; PDFs that keep their page tree
// in compressed object streams give null, and then only a big file counts as a paper.
import { classify } from '../library/api';

export const PAPER_PAGES = 2;
const UNKNOWN_PDF_BIG = 2 * 1024 * 1024;
const READ_MAX = 40 * 1024 * 1024;

export const isPdf = (f: Pick<File, 'name' | 'type'>): boolean => f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf');

/** Pages of a PDF from its bytes, or null when they cannot be told. */
export function pdfPagesIn(bytes: Uint8Array): number | null {
  const text = new TextDecoder('latin1').decode(bytes);
  const objects = text.match(/\/Type\s*\/Page(?![s\w])/g)?.length ?? 0;
  if (objects > 0) return objects;
  let max = 0;
  for (const m of text.matchAll(/\/Count\s+(\d+)/g)) max = Math.max(max, Number(m[1]));
  return max > 0 ? max : null;
}

export async function pdfPageCount(file: Blob): Promise<number | null> {
  if (file.size > READ_MAX) return null;
  try {
    return pdfPagesIn(new Uint8Array(await file.arrayBuffer()));
  } catch {
    return null;
  }
}

/** Do these files look like a paper? `pages` is the page count of a single PDF (null: unknown). */
export function looksLikePaper(files: readonly Pick<File, 'name' | 'type' | 'size'>[], pages: number | null): boolean {
  if (files.length > 1) return true;
  const f = files[0];
  if (!f || !isPdf(f)) return false;
  if ('error' in classify(f)) return false;
  return pages != null ? pages > PAPER_PAGES : f.size > UNKNOWN_PDF_BIG;
}
