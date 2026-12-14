// The keys of a question list (docs/V09-ARCH.md §7.5), shared by the paper view and the search results: ↓ ↑ / J K move,
// Home / End, Enter opens, X selects (Shift+X extends), ⌘/Ctrl+A selects what is shown, B asks to prepare the selected
// (or the focused one), I opens the details drawer. Never Space: in the lesson panel Space interrupts the teacher.
import type { KeyboardEvent } from 'react';
import type { QuestionSummary } from '@lt/contracts';

export interface ListKeyCtx {
  items: readonly QuestionSummary[];
  /** the row the key was pressed on (index into `items`) */
  at: number;
  focusAt: (i: number) => void;
  onOpen: (q: QuestionSummary) => void;
  onToggle?: (q: QuestionSummary, shift: boolean) => void;
  onSelectAll?: () => void;
  /** B: prepare the selection (or, with nothing selected, this question) */
  onPrep?: (q: QuestionSummary) => void;
  onDetail?: (q: QuestionSummary) => void;
}

/** Handles one key of a row; returns true when it was one of the list's. */
export function handleListKey(e: KeyboardEvent<HTMLElement>, c: ListKeyCtx): boolean {
  const last = c.items.length - 1;
  const q = c.items[c.at];
  if (e.altKey) return false;
  if (e.metaKey || e.ctrlKey) {
    if (e.key.toLowerCase() === 'a' && c.onSelectAll) {
      e.preventDefault();
      c.onSelectAll();
      return true;
    }
    return false;
  }
  const k = e.key;
  if (k === 'ArrowDown' || k === 'j') c.focusAt(Math.min(c.at + 1, last));
  else if (k === 'ArrowUp' || k === 'k') c.focusAt(Math.max(c.at - 1, 0));
  else if (k === 'Home') c.focusAt(0);
  else if (k === 'End') c.focusAt(last);
  else if (k === 'Enter') q && c.onOpen(q);
  else if ((k === 'x' || k === 'X') && c.onToggle) q && c.onToggle(q, k === 'X' || e.shiftKey);
  else if ((k === 'b' || k === 'B') && c.onPrep) q && c.onPrep(q);
  else if ((k === 'i' || k === 'I') && c.onDetail) q && c.onDetail(q);
  else return false;
  e.preventDefault();
  return true;
}
