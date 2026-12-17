// The composers of the chat client (docs/handoff/CHAT.md): the new-chat one (paste the problem or attach a photo /
// PDF, then send: the prep runs in the background) and the one under a session's thread while its lesson is closed
// (a question typed there opens the lesson and is asked once it is up).
//
// v1.3 (WP13-8, docs/V13-ARCH.md §1.3): the new-chat box guesses a route from the text (`routeOf`): a problem →
// 「讲成一节课」 (the prep, as before), anything else → 「先聊聊」 (an agent chat); the pair of buttons under the box
// shows the guess and can be changed before sending. A photo or PDF only goes to lesson prep. Without a chat model
// 「先聊聊」 is greyed out and everything typed is a problem, as before. Under a thread with the lesson panel closed,
// `ChatComposer` sends to the agent (with a stop button while a turn runs).
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { isPdf, looksLikePaper, pdfPageCount } from './paperHint';

export type Route = 'lesson' | 'chat';

const PROBLEM_WORDS = /已知|求|证明|如图/;
const OPTION_RE = /(?:^|[\s（(])([A-D])\s*[.．、:：)）]/g;
const PART_RE = /[（(]\s*(?:[1-9]|[ⅠⅡⅢⅣ]|i{1,3}|iv)\s*[)）]|[①②③④⑤]/gi;

/**
 * The route a typed text most likely wants (docs/V13-ARCH.md §5.2's test for "is a problem"): problem words
 * (已知 / 求 / 证明 / 如图), options A–D, numbered sub-questions, or at least two numbers in 25 characters or more →
 * lesson; anything else → chat. Empty text → lesson (today's default).
 */
export function routeOf(text: string): Route {
  const t = text.trim();
  if (!t) return 'lesson';
  if (PROBLEM_WORDS.test(t)) return 'lesson';
  const letters = new Set([...t.matchAll(OPTION_RE)].map((m) => m[1]));
  if (letters.size >= 3) return 'lesson';
  if ((t.match(PART_RE) ?? []).length >= 2) return 'lesson';
  const numbers = t.match(/\d+(?:\.\d+)?/g) ?? [];
  if (numbers.length >= 2 && [...t].length >= 25) return 'lesson';
  return 'chat';
}

export const ROUTE_TEXT = {
  lesson: '讲成一节课',
  chat: '先聊聊',
  noModel: '先去模型设置接上一个模型',
  fileOnly: '照片和 PDF 只能讲成一节课',
} as const;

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
  /** v1.3: 「先聊聊」; absent = the box only prepares lessons (as before) */
  chat?: { available: boolean; onChat: (text: string) => void };
}

export function ProblemComposer({ busy, error, onSend, onImport, readFirst, onReadFirst, chat }: ProblemComposerProps) {
  const [text, setText] = useState('');
  // the route the student picked by hand; null = follow the guess (cleared with the text)
  const [picked, setPicked] = useState<Route | null>(null);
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
  const chatOn = !!chat?.available && files.length === 0;
  const route: Route = chatOn ? (picked ?? routeOf(text)) : 'lesson';
  useEffect(() => {
    if (!text.trim()) setPicked(null);
  }, [text]);

  const reset = (): void => {
    setFiles([]);
    if (fileRef.current) fileRef.current.value = '';
  };
  const submit = (e?: FormEvent): void => {
    e?.preventDefault();
    if (!can) return;
    // a paper goes to the library unless 「只讲这一份」 was chosen (§7.6: the default)
    if (paper) onImport!(files);
    else if (!file && route === 'chat' && chat) {
      chat.onChat(text.trim());
      setText('');
    } else onSend(file ? { file } : { text });
  };
  return (
    <form className="composer big" onSubmit={submit} data-testid="problem-composer">
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => sendKey(e) && (e.preventDefault(), submit())}
        placeholder={file ? '已附上文件，直接发送' : chat?.available ? '粘贴一道题，或者问一个概念、一种方法；也可以附上照片 / PDF' : '把题目文字粘贴到这里，或者附上照片 / PDF'}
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
        {chat && (
          <div className="cp-route" role="radiogroup" aria-label="怎么讲" data-testid="route-buttons" data-route={route}>
            {(['lesson', 'chat'] as const).map((r) => {
              const off = r === 'chat' && !chatOn;
              return (
                <button
                  key={r}
                  type="button"
                  role="radio"
                  className={`cp-route-btn${route === r ? ' on' : ''}`}
                  aria-checked={route === r}
                  disabled={busy || off}
                  title={off ? (files.length ? ROUTE_TEXT.fileOnly : ROUTE_TEXT.noModel) : undefined}
                  onClick={() => setPicked(r)}
                  data-testid={`route-${r}`}
                >
                  {ROUTE_TEXT[r]}
                </button>
              );
            })}
            {!chat.available && <span className="cp-route-remark">{ROUTE_TEXT.noModel}</span>}
          </div>
        )}
        <button
          type="submit"
          className="cp-send"
          disabled={!can}
          aria-label={route === 'chat' ? '发送' : '开始备课'}
          title={route === 'chat' ? '发送（回车）' : '开始备课（回车）'}
        >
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

export interface ChatComposerProps {
  enabled: boolean;
  placeholder: string;
  /** a turn is running: the stop button shows (a message sent meanwhile is read into the turn) */
  running: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}

/** v1.3: the box under a thread while the lesson panel is closed: messages go to the agent. */
export function ChatComposer({ enabled, placeholder, running, onSend, onStop }: ChatComposerProps) {
  const [text, setText] = useState('');
  const submit = (e?: FormEvent): void => {
    e?.preventDefault();
    if (!enabled || !text.trim()) return;
    onSend(text.trim());
    setText('');
  };
  return (
    <form className="composer" onSubmit={submit} data-testid="chat-composer" data-running={running ? '1' : '0'}>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => sendKey(e) && (e.preventDefault(), submit())}
        placeholder={placeholder}
        aria-label="提问"
        rows={1}
        maxLength={4000}
        disabled={!enabled}
      />
      {running && !text.trim() ? (
        <button type="button" className="cp-send cp-stop" onClick={onStop} aria-label="停止" title="停止" data-testid="chat-stop">
          <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
            <rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor" />
          </svg>
        </button>
      ) : (
        <button type="submit" className="cp-send" disabled={!enabled || !text.trim()} aria-label="发送">
          {SEND_ICON}
        </button>
      )}
    </form>
  );
}
