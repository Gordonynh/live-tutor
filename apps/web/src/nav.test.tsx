// COPY-1: 「← 返回」 goes back in the history when the previous page is this site's, else opens its fallback (home).
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BackLink, cameFromHere, goBack } from './nav';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('cameFromHere', () => {
  it('needs a same-origin referrer and a page to go back to', () => {
    expect(cameFromHere('http://127.0.0.1:5273/library', 'http://127.0.0.1:5273', 3)).toBe(true);
    expect(cameFromHere('http://127.0.0.1:5273/', 'http://127.0.0.1:5273', 1)).toBe(false); // a new tab: nothing behind
    expect(cameFromHere('', 'http://127.0.0.1:5273', 4)).toBe(false); // typed or bookmarked
    expect(cameFromHere('https://example.org/x', 'http://127.0.0.1:5273', 4)).toBe(false); // another site
    expect(cameFromHere('not a url', 'http://127.0.0.1:5273', 4)).toBe(false);
  });
});

describe('goBack', () => {
  it('steps back in the history (and keeps the link from opening) when that stays on this site', () => {
    const back = vi.spyOn(history, 'back').mockImplementation(() => {});
    const e = { preventDefault: vi.fn() };
    expect(goBack(e, true)).toBe(true);
    expect(back).toHaveBeenCalledTimes(1);
    expect(e.preventDefault).toHaveBeenCalled();
    back.mockRestore();
  });

  it('otherwise lets the link open its fallback', () => {
    const back = vi.spyOn(history, 'back').mockImplementation(() => {});
    const e = { preventDefault: vi.fn() };
    expect(goBack(e, false)).toBe(false);
    expect(back).not.toHaveBeenCalled();
    expect(e.preventDefault).not.toHaveBeenCalled();
    back.mockRestore();
  });
});

describe('BackLink', () => {
  let host: HTMLDivElement;
  let root: Root;
  beforeEach(() => {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
  });

  /** Clicks the link; reports whether the page's handler stopped it opening (jsdom cannot navigate, so stop it after). */
  const click = (a: HTMLAnchorElement): { defaultPrevented: boolean } => {
    let prevented = false;
    const after = (ev: Event): void => {
      prevented = ev.defaultPrevented;
      ev.preventDefault();
    };
    window.addEventListener('click', after);
    act(() => void a.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true })));
    window.removeEventListener('click', after);
    return { defaultPrevented: prevented };
  };

  it('with history from this site: history.back(), the link does not open', () => {
    vi.spyOn(document, 'referrer', 'get').mockReturnValue(`${location.origin}/library`);
    vi.spyOn(history, 'length', 'get').mockReturnValue(3);
    const back = vi.spyOn(history, 'back').mockImplementation(() => {});
    act(() => root.render(<BackLink />));
    const a = host.querySelector<HTMLAnchorElement>('[data-testid="back-link"]')!;
    expect(a.textContent).toBe('← 返回');
    expect(a.getAttribute('href')).toBe('/');
    expect(click(a).defaultPrevented).toBe(true);
    expect(back).toHaveBeenCalledTimes(1);
  });

  it('without history (a new tab, a bookmark): the link opens home', () => {
    vi.spyOn(document, 'referrer', 'get').mockReturnValue('');
    vi.spyOn(history, 'length', 'get').mockReturnValue(1);
    const back = vi.spyOn(history, 'back').mockImplementation(() => {});
    act(() => root.render(<BackLink fallback="/library" />));
    const a = host.querySelector<HTMLAnchorElement>('[data-testid="back-link"]')!;
    expect(a.getAttribute('href')).toBe('/library');
    const ev = click(a);
    expect(back).not.toHaveBeenCalled();
    expect(ev.defaultPrevented).toBe(false);
  });
});
