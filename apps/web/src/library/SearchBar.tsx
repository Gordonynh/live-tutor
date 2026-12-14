// The search box of the library home (docs/V09-ARCH.md §7.2, §7.5): typing searches after a short pause (Enter at
// once, the IME's own Enter does not), 「/」 anywhere on the page focuses it, Esc empties it. Under it the pieces the
// server really searched (「已搜：二面角」 chips, `QuestionPage.pieces`) and, for a one-character query, the scan remark.
import { useEffect, useRef, useState, type RefObject } from 'react';
import type { SearchMode } from '@lt/contracts';

export const SEARCH_DELAY_MS = 280;

export interface SearchBarProps {
  /** the committed search text (the URL's) */
  value: string;
  onSearch: (text: string) => void;
  pieces?: readonly string[] | null;
  mode?: SearchMode | null;
  inputRef?: RefObject<HTMLInputElement | null>;
}

export function SearchBar({ value, onSearch, pieces, mode, inputRef }: SearchBarProps) {
  const [text, setText] = useState(value);
  const own = useRef<HTMLInputElement>(null);
  const ref = inputRef ?? own;
  const last = useRef(value);

  // the URL changed from elsewhere (back button, 「清除」): follow it
  useEffect(() => {
    if (value !== last.current) {
      last.current = value;
      setText(value);
    }
  }, [value]);

  // typing: commit after a pause
  useEffect(() => {
    if (text.trim() === last.current.trim()) return;
    const timer = setTimeout(() => {
      if (text.trim() === last.current.trim()) return; // Enter was quicker
      last.current = text.trim();
      onSearch(text.trim());
    }, SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onSearch is the page's, not a trigger
  }, [text]);

  const commit = (): void => {
    if (text.trim() === last.current.trim()) return;
    last.current = text.trim();
    onSearch(text.trim());
  };

  return (
    <div className="lib-search" role="search">
      <div className="lib-search-box">
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
          <circle cx="11" cy="11" r="6.5" stroke="currentColor" strokeWidth="2" fill="none" />
          <path d="M16 16l4.5 4.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
        <input
          ref={ref}
          type="search"
          className="lib-search-input"
          value={text}
          placeholder="搜索题目、卷名、考点…（按 / 开始）"
          aria-label="搜索题库"
          data-testid="search-input"
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229) {
              e.preventDefault();
              commit();
            } else if (e.key === 'Escape' && text) {
              e.preventDefault();
              e.stopPropagation();
              setText('');
            }
          }}
        />
      </div>
      {!!pieces?.length && value.trim() && (
        <p className="lib-pieces" data-testid="search-pieces">
          已搜：
          {pieces.map((p) => (
            <span key={p} className="q-tag">
              {p}
            </span>
          ))}
          {mode === 'scan' && <span className="lib-remark">单字查询，逐题扫描，可能较慢</span>}
        </p>
      )}
    </div>
  );
}
