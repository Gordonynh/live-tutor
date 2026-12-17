// Markdown (WP13-4, docs/V13-ARCH.md §7.3): the agent's replies in the chat thread. react-markdown with
// remark-gfm and remark-math; the text first goes through `prepareMarkdown` (display repairs and maths
// delimiters, markdownFix.ts / mathNormalize.ts, ported from DeepTutor). Formulas are typeset by the
// MathJax we already ship (`typesetMath`: SVG, the board's font, `\ce{}` works); a formula MathJax cannot
// typeset is shown as its source. No KaTeX, no rehype-raw.
//
// Only paragraphs, bold, italic, inline code, lists, tables, quotes and maths are rendered as such:
// headings become a bold line, an image becomes a link with its alt text, other elements (rules,
// strikethrough, footnote wrappers) are unwrapped to their text. Raw HTML is never parsed into elements:
// `<script>` or `<img onerror>` reach the reader as the characters the model wrote. Links work only
// for http(s) and mailto; anything else (javascript:, data:) is plain text. A rendering error falls back
// to the plain text, so a bad reply never takes the thread down.
import { Component, memo, useMemo, type ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import { typesetMath } from '@lt/board-runtime';
import { markdownUrlTransform, prepareMarkdown } from './markdownFix';

const CSS = `
.lt-md { line-height: 1.7; overflow-wrap: anywhere; }
.lt-md > :first-child { margin-top: 0; }
.lt-md > :last-child { margin-bottom: 0; }
.lt-md p, .lt-md ul, .lt-md ol, .lt-md blockquote, .lt-md pre, .lt-md table, .lt-md .md-math-block { margin: 0.5em 0; }
.lt-md ul, .lt-md ol { padding-left: 1.5em; }
.lt-md blockquote { padding-left: 0.8em; border-left: 3px solid var(--line, #e5e0d4); color: var(--muted, #6b6457); }
.lt-md code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.9em; padding: 0.05em 0.3em; border-radius: 4px; background: rgba(0, 0, 0, 0.05); }
.lt-md pre { white-space: pre-wrap; padding: 0.6em 0.8em; border-radius: 6px; background: rgba(0, 0, 0, 0.05); }
.lt-md pre code { padding: 0; background: none; }
.lt-md table { border-collapse: collapse; display: block; max-width: 100%; overflow-x: auto; }
.lt-md th, .lt-md td { border: 1px solid var(--line, #e5e0d4); padding: 0.25em 0.6em; }
.lt-md .md-math svg { display: inline-block; overflow: visible; }
.lt-md .md-math-block { overflow-x: auto; text-align: center; }
.lt-md .md-math-src { white-space: pre-wrap; }
.lt-md .md-fallback { white-space: pre-wrap; margin: 0; }
`;

const ALLOWED = [
  'p', 'br', 'strong', 'em', 'code', 'pre', 'ul', 'ol', 'li', 'blockquote',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'a', 'input',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'img',
];

// ---------------------------------------------------------------- raw HTML as text

interface MdNode {
  type: string;
  value?: string;
  children?: MdNode[];
}
// parents whose children are blocks: an HTML block there becomes a paragraph of text
const FLOW_PARENTS = new Set(['root', 'blockquote', 'listItem', 'footnoteDefinition']);

function htmlToText(node: MdNode): void {
  if (!node.children) return;
  node.children = node.children.map((child) => {
    if (child.type !== 'html') {
      htmlToText(child);
      return child;
    }
    const text: MdNode = { type: 'text', value: child.value ?? '' };
    return FLOW_PARENTS.has(node.type) ? { type: 'paragraph', children: [text] } : text;
  });
}

/** remark plugin: every raw-HTML node (block or inline) becomes literal text. */
function remarkHtmlAsText() {
  return (tree: MdNode): void => htmlToText(tree);
}

// ---------------------------------------------------------------- maths

const em = (v: number): string => `${v.toFixed(3)}em`;

/** One formula as an SVG string sized in em (so it follows the text size), or null when MathJax failed. */
export function mathSvg(tex: string, display: boolean): string | null {
  try {
    const m = typesetMath(tex, display);
    if (m.failed || !m.body) return null;
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${em(m.w)}" height="${em(m.h + m.d)}" viewBox="${m.viewBox}" style="vertical-align:${em(-m.d)}" focusable="false" aria-hidden="true">${m.body}</svg>`;
  } catch {
    return null;
  }
}

function MathTex({ tex, display }: { tex: string; display: boolean }) {
  const svg = useMemo(() => mathSvg(tex, display), [tex, display]);
  if (!svg) return <code className="md-math-src" data-math="failed">{display ? `$$${tex}$$` : `$${tex}$`}</code>;
  return <span className="md-math" data-math={display ? 'display' : 'inline'} role="img" aria-label={tex} dangerouslySetInnerHTML={{ __html: svg }} />;
}

const textOf = (children: ReactNode): string => (Array.isArray(children) ? children.join('') : String(children ?? ''));

function mathKind(className: unknown): 'inline' | 'display' | null {
  const cls = typeof className === 'string' ? className.split(/\s+/) : [];
  if (cls.includes('math-display')) return 'display';
  if (cls.includes('math-inline')) return 'inline';
  return null;
}

// ---------------------------------------------------------------- components

const SAFE_HREF = /^(?:https?:|mailto:)/i;

const COMPONENTS: Components = {
  code: ({ className, children }) => {
    const kind = mathKind(className);
    if (kind) return <MathTex tex={textOf(children)} display={kind === 'display'} />;
    return <code>{children}</code>;
  },
  pre: ({ node, children }) => {
    const first = node?.children?.[0];
    const math = first && first.type === 'element' && first.tagName === 'code' && mathKind((first.properties?.className as string[] | undefined)?.join(' '));
    if (math) return <div className="md-math-block">{children}</div>;
    return <pre>{children}</pre>;
  },
  a: ({ href, children }) =>
    typeof href === 'string' && SAFE_HREF.test(href) ? (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow">
        {children}
      </a>
    ) : (
      <span className="md-link-off">{children}</span>
    ),
  img: ({ src, alt }) => {
    const href = typeof src === 'string' ? src : '';
    const label = alt || href || '图片';
    return SAFE_HREF.test(href) ? (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow">
        {label}
      </a>
    ) : (
      <span className="md-link-off">{label}</span>
    );
  },
  input: ({ checked }) => <span className="md-task">{checked ? '☑' : '☐'}</span>,
  h1: ({ children }) => <p className="md-h"><strong>{children}</strong></p>,
  h2: ({ children }) => <p className="md-h"><strong>{children}</strong></p>,
  h3: ({ children }) => <p className="md-h"><strong>{children}</strong></p>,
  h4: ({ children }) => <p className="md-h"><strong>{children}</strong></p>,
  h5: ({ children }) => <p className="md-h"><strong>{children}</strong></p>,
  h6: ({ children }) => <p className="md-h"><strong>{children}</strong></p>,
};

const REMARK = [remarkGfm, remarkMath, remarkHtmlAsText];

// ---------------------------------------------------------------- error boundary

class Fallback extends Component<{ text: string; children: ReactNode }, { failed: string | null }> {
  state = { failed: null as string | null };
  static getDerivedStateFromError(): Partial<{ failed: string | null }> {
    return { failed: '' };
  }
  componentDidCatch(): void {
    // remember which text failed, so a later (streamed) text gets a fresh try
    this.setState({ failed: this.props.text });
  }
  componentDidUpdate(prev: { text: string }): void {
    if (this.state.failed !== null && prev.text !== this.props.text && this.state.failed !== this.props.text) this.setState({ failed: null });
  }
  render(): ReactNode {
    if (this.state.failed !== null) return <p className="md-fallback">{this.props.text}</p>;
    return this.props.children;
  }
}

// ---------------------------------------------------------------- the component

export interface MarkdownProps {
  /** the reply as the model wrote it */
  text: string;
  /** BCP 47 language of the reply; Chinese emphasis repairs run for `zh*` (default `zh`) */
  lang?: string;
  className?: string;
}

function MarkdownImpl({ text, lang = 'zh', className }: MarkdownProps) {
  const source = useMemo(() => prepareMarkdown(text, lang), [text, lang]);
  return (
    <div className={className ? `lt-md ${className}` : 'lt-md'} data-testid="markdown">
      <style href="lt-markdown" precedence="default">
        {CSS}
      </style>
      <Fallback text={text}>
        <ReactMarkdown
          remarkPlugins={REMARK}
          allowedElements={ALLOWED}
          unwrapDisallowed
          urlTransform={markdownUrlTransform}
          components={COMPONENTS}
        >
          {source}
        </ReactMarkdown>
      </Fallback>
    </div>
  );
}

export const Markdown = memo(MarkdownImpl);
