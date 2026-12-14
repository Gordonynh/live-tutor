// The composers of the chat client (docs/handoff/CHAT.md): the new-chat one (paste the problem or attach a photo /
// PDF, then send: the prep runs in the background) and the one under a session's thread while its lesson is closed
// (a question typed there opens the lesson and is asked once it is up).
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { isPdf, looksLikePaper, pdfPageCount } from './paperHint';

/** Enter sends, Shift+Enter is a new line; Enter that an IME uses to commit its composition does neither. */
export function sendKey(e: Pick<KeyboardEvent, 'key' | 'shiftKey' | 'keyCode'> & { nativeEvent: { isComposing?: boolean } }): boolean {
  return e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229;
}

const SEND_ICON = (
  <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
    <path d="M12 19V5M5.5 11.5L12 5l6.5 6.5" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" fill="none" />
  </svg>
);

export interface ProblemComposerProps {
  busy: boolean;
  error: string;
  onSend: (input: { text?: string; file?: File }) => void;
  /** v0.9b: several files, or a long PDF, as a paper into the library (§7.6) */
  onImport?: (files: File[]) => void;
  readFirst: boolean;
  onReadFirst: (on: boolean) => void;
}

export function ProblemComposer({ busy, error, onSend, onImport, readFirst, onReadFirst }: ProblemComposerProps) {
  const [text, setText] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [pages, setPages] = useState<number | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const file = files[0] ?? null;
  const can = !busy && (files.length > 0 || !!text.trim());

  // a single PDF: how many pages it has decides whether it looks like a paper
  useEffect(() => {
    setPages(null);
    if (files.length !== 1 || !isPdf(files[0]!)) return;
    let dead = false;
    void pdfPageCount(files[0]!).then((n) => !dead && setPages(n));
    return () => {
      dead = true;
    };
  }, [files]);
  const paper = !!onImport && looksLikePaper(files, pages);

  const reset = (): void => {
    setFiles([]);
    if (fileRef.current) fileRef.current.value = '';
  };
  const submit = (e?: FormEvent): void => {
    e?.preventDefault();
    if (!can) return;
    // a paper goes to the library unless 「只讲这一份」 was chosen (§7.6: the default)
    if (paper) onImport!(files);
    else onSend(file ? { file } : { text });
  };
  return (
    <form className="composer big" onSubmit={submit} data-testid="problem-composer">
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => sendKey(e) && (e.preventDefault(), submit())}
        placeholder={file ? '已附上文件，直接发送' : '把题目文字粘贴到这里，或者附上照片 / PDF'}
        aria-label="题目"
        rows={3}
        disabled={busy || !!file}
      />
      {file && (
        <div className="cp-file" data-testid="attached-file">
          <span>{files.length > 1 ? `${file.name} 等 ${files.length} 个文件` : file.name}</span>
          <button type="button" aria-label="去掉附件" onClick={reset} disabled={busy}>
            ×
          </button>
        </div>
      )}
      {paper && (
        <div className="cp-paper" role="group" aria-label="像是试卷" data-testid="paper-hint">
          <span>这像是试卷。导入题库，切成一道道题？</span>
          <button type="button" className="lc-primary" onClick={() => onImport!(files)} disabled={busy} data-testid="paper-import">
            导入题库
          </button>
          <button type="button" className="lc-secondary" onClick={() => onSend({ file: file! })} disabled={busy} data-testid="paper-only-one">
            {files.length > 1 ? '只讲第一个' : '只讲这一份'}
          </button>
        </div>
      )}
      <div className="cp-row">
        <label className="cp-attach" title="附上照片或 PDF">
          <input ref={fileRef} type="file" accept="image/*,application/pdf" multiple={!!onImport} onChange={(e) => setFiles([...(e.target.files ?? [])])} disabled={busy} />
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path d="M20 11.5l-7.8 7.8a5 5 0 0 1-7.1-7.1l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8" stroke="currentColor" strokeWidth="1.7" fill="none" strokeLinecap="round" />
          </svg>
          照片 / PDF
        </label>
        <label className="cp-check">
          <input type="checkbox" checked={readFirst} onChange={(e) => onReadFirst(e.target.checked)} data-testid="read-first" />
          先读一遍题目
        </label>
        <button type="submit" className="cp-send" disabled={!can} aria-label="开始备课" title="开始备课（回车）">
          {busy ? <i className="spin" aria-hidden="true" /> : SEND_ICON}
        </button>
      </div>
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

export interface AskComposerProps {
  /** the lesson is ready (a question opens it); otherwise the box waits */
  enabled: boolean;
  placeholder: string;
  onAsk: (text: string) => void;
}

export function AskComposer({ enabled, placeholder, onAsk }: AskComposerProps) {
  const [text, setText] = useState('');
  const submit = (e?: FormEvent): void => {
    e?.preventDefault();
    if (!enabled || !text.trim()) return;
    onAsk(text.trim());
    setText('');
  };
  return (
    <form className="composer" onSubmit={submit} data-testid="ask-composer">
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => sendKey(e) && (e.preventDefault(), submit())}
        placeholder={placeholder}
        aria-label="提问"
        rows={1}
        disabled={!enabled}
      />
      <button type="submit" className="cp-send" disabled={!enabled || !text.trim()} aria-label="发送">
        {SEND_ICON}
      </button>
    </form>
  );
}
