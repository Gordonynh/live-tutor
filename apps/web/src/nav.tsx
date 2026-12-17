// 「← 返回」 (docs/COPY-STYLE.md): back to the page the student came from. When the previous page was this site's
// (a same-origin referrer and something to go back to), the browser history goes one step back, so the library, the
// chat thread or the settings page come back as they were; otherwise (a bookmark, a new tab, another site) the link
// opens its fallback, the home page by default.
import type { MouseEvent, ReactNode } from 'react';

/** True when going back in the history lands on a page of this site. */
export function cameFromHere(
  referrer: string = typeof document === 'undefined' ? '' : document.referrer,
  origin: string = typeof location === 'undefined' ? '' : location.origin,
  depth: number = typeof history === 'undefined' ? 0 : history.length,
): boolean {
  if (!referrer || depth < 2) return false;
  try {
    return new URL(referrer).origin === origin;
  } catch {
    return false;
  }
}

/** Click handler of a back link: steps back in the history when that stays on this site, else lets the link open. */
export function goBack(e: Pick<MouseEvent, 'preventDefault'> | null, here: boolean = cameFromHere()): boolean {
  if (!here) return false;
  e?.preventDefault();
  history.back();
  return true;
}

export function BackLink({ fallback = '/', className = 'back', children = '← 返回' }: { fallback?: string; className?: string; children?: ReactNode }) {
  return (
    <a className={className} href={fallback} onClick={(e) => goBack(e)} data-testid="back-link">
      {children}
    </a>
  );
}
