// The debug switch (docs/COPY-STYLE.md, 「不上屏的词」): voice and model ids, prep diagnostics, split confidence and
// revision numbers, and raw failure reasons are shown only when it is on. On: the address has `?debug=1`, or the
// 「显示调试信息」 box on the model settings page was ticked (kept in localStorage under `lt.debug`). Off by default.

export const DEBUG_KEY = 'lt.debug';

type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function defaultStore(): Store | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null; // storage blocked (privacy mode, sandboxed frame)
  }
}

/** `?debug=1` in the address (only this page load; never stored). */
export function debugInUrl(search: string = typeof location === 'undefined' ? '' : location.search): boolean {
  return new URLSearchParams(search).get('debug') === '1';
}

/** The stored choice from the model settings page. */
export function debugStored(store: Store | null = defaultStore()): boolean {
  try {
    return store?.getItem(DEBUG_KEY) === '1';
  } catch {
    return false;
  }
}

export function setDebugStored(on: boolean, store: Store | null = defaultStore()): void {
  try {
    if (on) store?.setItem(DEBUG_KEY, '1');
    else store?.removeItem(DEBUG_KEY);
  } catch {
    /* storage blocked: the switch just stays off */
  }
}

/** Whether debug information may be shown on this page. */
export function debugOn(search?: string, store?: Store | null): boolean {
  return debugInUrl(search) || debugStored(store === undefined ? defaultStore() : store);
}
