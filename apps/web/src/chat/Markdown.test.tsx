// Markdown.tsx (WP13-4, docs/V13-ARCH.md §7.3, §9.2): what the chat renderer puts on the page.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Markdown, mathSvg } from './Markdown';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.doUnmock('@lt/board-runtime');
  vi.doUnmock('react-markdown');
  vi.resetModules();
});

const md = (): HTMLElement => host.querySelector<HTMLElement>('[data-testid="markdown"]')!;
const show = (text: string): HTMLElement => {
  act(() => root.render(<Markdown text={text} />));
  return md();
};

describe('Markdown', () => {
  it('paragraphs, bold, italic, inline code, lists, tables and quotes', () => {
    const el = show('第一段 **加粗** 和 *斜体*，`code`。\n\n- 甲\n- 乙\n\n1. 一\n2. 二\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n> 引用');
    expect(el.querySelectorAll('p').length).toBeGreaterThanOrEqual(1);
    expect(el.querySelector('strong')?.textContent).toBe('加粗');
    expect(el.querySelector('em')?.textContent).toBe('斜体');
    expect(el.querySelector('code')?.textContent).toBe('code');
    expect(el.querySelectorAll('ul > li')).toHaveLength(2);
    expect(el.querySelectorAll('ol > li')).toHaveLength(2);
    expect(el.querySelectorAll('table td')).toHaveLength(2);
    expect(el.querySelector('blockquote')?.textContent?.trim()).toBe('引用');
  });

  it('inline and display maths are typeset by MathJax as SVG', () => {
    const el = show('由 $x^2=4$ 得\n\n$$\n\\frac{a}{b}\n$$');
    const inline = el.querySelector<HTMLElement>('[data-math="inline"]')!;
    expect(inline.querySelector('svg path')).not.toBeNull();
    expect(inline.getAttribute('aria-label')).toBe('x^2=4');
    const block = el.querySelector('.md-math-block [data-math="display"] svg');
    expect(block).not.toBeNull();
    expect(el.textContent).not.toContain('$');
  });

  it('model-style delimiters render too: \\( \\), \\[ \\], bare LaTeX, \\ce', () => {
    const el = show('由 \\(a+b\\) 和\n\\[ x^2 + y^2 = 1 \\]\n反演律 \\overline{A+B} 与 \\ce{2H2 + O2 = 2H2O}');
    expect(el.querySelectorAll('[data-math]:not([data-math="failed"])').length).toBe(4);
    expect(el.textContent).not.toMatch(/\\\(|\\\[|overline|\\ce/);
  });

  it('"$5 和 $10" is not a formula', () => {
    const el = show('价格是 $5 和 $10。');
    expect(el.querySelector('[data-math]')).toBeNull();
    expect(el.textContent).toBe('价格是 $5 和 $10。');
  });

  it('letters-only maths renders: point names, single letters, subscripts, \\triangle', () => {
    const el = show('面 $ABCD$ 中，连接 $AB$，设 $x$ 与 $a$，棱 $A_1B_1$，在 $\\triangle ABC$ 中');
    const labels = [...el.querySelectorAll('[data-math="inline"]')].map((n) => n.getAttribute('aria-label'));
    expect(labels).toEqual(['ABCD', 'AB', 'x', 'a', 'A_1B_1', '\\triangle ABC']);
    expect(el.textContent).not.toContain('$');
  });

  it('<script> and <img onerror> are shown as text, never as elements', () => {
    const el = show('<script>alert(1)</script>\n\n前 <img src=x onerror="alert(1)"> 后\n\n<div onclick="x()">块</div>');
    expect(el.querySelector('script, img, div[onclick]')).toBeNull();
    expect(el.querySelector('[onerror], [onclick]')).toBeNull();
    expect(el.textContent).toContain('<script>alert(1)</script>');
    expect(el.textContent).toContain('<img src=x onerror="alert(1)">');
    expect(el.textContent).toContain('<div onclick="x()">块</div>');
  });

  it('maths cannot smuggle markup either', () => {
    const el = show('$\\text{<img src=x onerror=alert(1)>}$');
    expect(el.querySelector('img, [onerror]')).toBeNull();
  });

  it('javascript: and data: links are not clickable; http(s) links open in a new tab', () => {
    const el = show('[点我](javascript:alert(1)) [再点](JAVASCRIPT:alert(1)) <javascript:alert(1)> [图](data:text/html;base64,PHNjcmlwdD4=) [好](https://example.com/a)');
    const links = el.querySelectorAll('a');
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute('href')).toBe('https://example.com/a');
    expect(links[0]!.getAttribute('target')).toBe('_blank');
    expect(links[0]!.getAttribute('rel')).toContain('noopener');
    expect(el.textContent).toContain('点我');
    expect(el.textContent).toContain('再点');
    expect(el.querySelector('[href^="javascript" i], [href^="data" i]')).toBeNull();
  });

  it('headings become a bold line, images become link text', () => {
    const el = show('## 结论\n\n![示意图](https://example.com/a.png) ![坏图](javascript:alert(1))');
    expect(el.querySelector('h1, h2, h3, h4, h5, h6, img')).toBeNull();
    expect(el.querySelector('p.md-h > strong')?.textContent).toBe('结论');
    const a = el.querySelector('a')!;
    expect(a.textContent).toBe('示意图');
    expect(a.getAttribute('href')).toBe('https://example.com/a.png');
    expect(el.textContent).toContain('坏图');
    expect(el.querySelectorAll('a')).toHaveLength(1);
  });

  it('a formula MathJax cannot typeset is shown as its source', () => {
    expect(mathSvg('\\frac{1', false)).toBeNull();
    const el = show('错的 $\\frac{1$ 公式');
    const src = el.querySelector('[data-math="failed"]');
    expect(src?.textContent).toBe('$\\frac{1$');
    expect(el.textContent).toContain('错的');
  });

  it('a typesetter that throws does not crash the thread', async () => {
    vi.resetModules();
    vi.doMock('@lt/board-runtime', () => ({
      typesetMath: () => {
        throw new Error('boom');
      },
    }));
    const { Markdown: M } = await import('./Markdown');
    act(() => root.render(<M text={'设 $x^2$ 与\n\n$$\ny=1\n$$'} />));
    expect(md().querySelectorAll('[data-math="failed"]')).toHaveLength(2);
    expect(md().textContent).toContain('$x^2$');
  });

  it('a renderer error falls back to the plain text', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.resetModules();
    vi.doMock('react-markdown', () => ({
      default: () => {
        throw new Error('boom');
      },
    }));
    const { Markdown: M } = await import('./Markdown');
    act(() => root.render(<M text="**原文** 还在" />));
    expect(md().querySelector('.md-fallback')?.textContent).toBe('**原文** 还在');
  });

  it('GFM extras degrade to text (strikethrough, rules, task lists)', () => {
    const el = show('~~删~~ 留\n\n---\n\n- [x] 完成\n- [ ] 未完');
    expect(el.querySelector('del, hr, input')).toBeNull();
    expect(el.textContent).toContain('删 留');
    expect(el.textContent).toContain('☑ 完成');
  });
});
