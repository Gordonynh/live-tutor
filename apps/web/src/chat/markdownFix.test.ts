// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/tests/markdown-display.test.ts. Changes: node:test → vitest; only the cases of the functions
// ported to markdownFix.ts (citation, raw-HTML allow-list and empty-block cases dropped with their code);
// URL cases follow the stricter policy (no data: images); `prepareMarkdown` cases added for WP13-4.
import { describe, expect, it } from 'vitest';
import {
  appendWithEmphasisRepair,
  decodeEscapedUnicodeForDisplay,
  markdownUrlTransform,
  normalizeAtxHeadings,
  prepareMarkdown,
  repairChineseEmphasis,
  repairMalformedStrongEmphasis,
} from './markdownFix';

describe('repairChineseEmphasis', () => {
  it('repairs punctuation boundaries only for Chinese', () => {
    expect(repairChineseEmphasis('中文*，重点*', 'zh-CN')).toBe('中文 *，重点*');
    expect(repairChineseEmphasis('中文**，重点**', 'zh')).toBe('中文 **，重点**');
    expect(repairChineseEmphasis('中文*，重点*', 'en')).toBe('中文*，重点*');
    expect(repairChineseEmphasis('中文*，重点*')).toBe('中文*，重点*');
  });

  it('balances the opposite delimiter when exactly one boundary is repaired', () => {
    expect(repairChineseEmphasis('中文*，重点*内容', 'zh')).toBe('中文 *，重点* 内容');
  });

  it('is fed the complete raw stream, not prior display output', () => {
    const chunks = ['中文*，重', '点*', '内容'];
    expect(repairChineseEmphasis(chunks.join(''), 'zh')).toBe('中文 *，重点* 内容');
    expect(repairChineseEmphasis(repairChineseEmphasis(chunks.slice(0, 2).join(''), 'zh') + chunks[2], 'zh')).toBe('中文 *，重点*内容');
  });

  it('leaves inner whitespace and literal stars unchanged', () => {
    for (const input of ['* 重点 *', '** 重点 **', '*重点 内容*', '前言 * 第一项 * 与 * 第二项 * 后记', 'Use * as multiplication *', String.raw`\* 重点 \*`]) {
      expect(repairChineseEmphasis(input, 'zh')).toBe(input);
    }
  });

  it('leaves code, math, escaped, and triple-star spans untouched', () => {
    const input = ['`中文*，重点*`', '```md', '中文**，重点**', '```', '$中文*，重点*$', '\\中文\\*，重点\\*', '中文***，重点***内容'].join('\n');
    expect(repairChineseEmphasis(input, 'zh')).toBe(input);
  });
});

describe('repairMalformedStrongEmphasis', () => {
  it('moves label whitespace outside the closing marker', () => {
    expect(repairMalformedStrongEmphasis('**發布日期： **2026 年 7 月 30 日')).toBe('**發布日期：** 2026 年 7 月 30 日');
  });

  it('preserves valid and incomplete Markdown', () => {
    for (const input of ['**發布日期：** 2026 年 7 月 30 日', 'Use **bold text** normally.', '**發布日期： 2026 年 7 月 30 日', '**發布日期： **']) {
      expect(repairMalformedStrongEmphasis(input)).toBe(input);
    }
  });

  it('leaves code and math spans untouched', () => {
    const input = ['`**label: **value`', '', '```md', '**label: **value', '```', '', '$\\text{**label: **value}$', '', '\\[', '**label: **value', '\\]'].join('\n');
    expect(repairMalformedStrongEmphasis(input)).toBe(input);
  });

  it("leaves lines whose ** markers don't pair off", () => {
    for (const input of ['In Markdown, use ** to make text **bold**.', '**Tip: **Important**', '**重點 **必讀** 內容**']) {
      expect(repairMalformedStrongEmphasis(input)).toBe(input);
    }
  });

  it('leaves indented code blocks verbatim', () => {
    const input = 'Example:\n\n    **label: **value';
    expect(repairMalformedStrongEmphasis(input)).toBe(input);
  });

  it('repairs multiple occurrences idempotently', () => {
    const repaired = repairMalformedStrongEmphasis('**Date: **2026 and **Source: **Official');
    expect(repaired).toBe('**Date:** 2026 and **Source:** Official');
    expect(repairMalformedStrongEmphasis(repaired)).toBe(repaired);
  });
});

describe('normalizeAtxHeadings', () => {
  it('repairs missing ATX heading separators', () => {
    const input = ['##Title', '###第一部分', '# Already spaced', '#######'].join('\n');
    const expected = ['## Title', '### 第一部分', '# Already spaced', '#######'].join('\n');
    expect(normalizeAtxHeadings(input)).toBe(expected);
    expect(normalizeAtxHeadings(expected)).toBe(expected);
  });

  it('leaves heading-like fenced code verbatim', () => {
    const input = ['```c', '##define FEATURE', '```', '', '~~~text', '###literal', '~~~', '', '```python', '##unfinished'].join('\n');
    expect(normalizeAtxHeadings(input)).toBe(input);
  });

  it('leaves raw HTML code blocks verbatim', () => {
    const input = ['<pre', '  class="example">', '###literal', '</pre>', '', '<code>', '##define FEATURE', '</code>', '', '###Heading'].join('\n');
    expect(normalizeAtxHeadings(input)).toBe(input.replace('###Heading', '### Heading'));
  });

  it('does not mistake code-like prose for HTML blocks', () => {
    for (const input of ['`<pre>`\n###Heading', String.raw`\<pre>` + '\n###Heading', '<!-- example: <pre> -->\n###Heading', '<code@example.com>\n###Heading']) {
      expect(normalizeAtxHeadings(input)).toBe(input.replace('###Heading', '### Heading'));
    }
  });
});

describe('escaped unicode', () => {
  it('decodes dense non-ASCII JSON escapes', () => {
    const input = '\\u300c\\u6570\\u5236\\u8f6c\\u6362\\u300d';
    expect(decodeEscapedUnicodeForDisplay(input)).toBe('「数制转换」');
    expect(prepareMarkdown(input)).toBe('「数制转换」');
  });

  it('decoded unicode cannot reintroduce invisible or bidi controls', () => {
    expect(prepareMarkdown('\\u200b\\u4e2d\\u6587')).toBe('中文');
    expect(prepareMarkdown('\\u202e\\u0061\\u0062')).toBe('ab');
  });

  it('keeps isolated and ASCII unicode escape examples', () => {
    for (const input of ['A JSON string can encode A as \\u0041.', 'Three ASCII escapes: \\u0041\\u0042\\u0043.']) {
      expect(decodeEscapedUnicodeForDisplay(input)).toBe(input);
    }
  });

  it('keeps unicode escapes inside code verbatim', () => {
    const input = ['Escaped text: `\\u300c\\u6570\\u5236\\u8f6c\\u6362\\u300d`', '', '```json', '"label": "\\u300c\\u6570\\u5236\\u8f6c\\u6362\\u300d"', '```'].join('\n');
    expect(decodeEscapedUnicodeForDisplay(input)).toBe(input);
  });

  it('keeps unicode escapes in indented code verbatim', () => {
    const input = 'Example:\n\n    "label": "\\u300c\\u6570\\u5236\\u8f6c\\u6362\\u300d"';
    expect(decodeEscapedUnicodeForDisplay(input)).toBe(input);
  });
});

describe('markdownUrlTransform', () => {
  it('keeps http, https, mailto and scheme-less values', () => {
    for (const url of ['https://example.com/a?b=1#c', 'http://example.com', 'mailto:a@example.com', '#section', 'docs/a.md', 'a/b:c']) {
      expect(markdownUrlTransform(url), url).toBe(url);
    }
  });

  it('rejects script and data URLs, however they are spelled', () => {
    for (const url of ['javascript:alert(1)', 'JaVaScRiPt:alert(1)', ' javascript:alert(1)', 'java\tscript:alert(1)', 'java\nscript:alert(1)', 'vbscript:x', 'data:text/html;base64,PHNjcmlwdD4=', 'data:image/png;base64,iVBORw0KGgo=', 'data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9YWxlcnQoMSk+', '//evil.example/x']) {
      expect(markdownUrlTransform(url), JSON.stringify(url)).toBe('');
    }
  });
});

describe('appendWithEmphasisRepair', () => {
  /** Replay a reply arriving in chunks the way the chat reducer does. */
  function streamThrough(chunks: string[], language: string): string {
    let raw = '';
    let display = '';
    for (const chunk of chunks) {
      raw += chunk;
      display = appendWithEmphasisRepair(display, chunk, raw, language);
    }
    return repairChineseEmphasis(raw, language);
  }

  it('lands on the same text as repairing every chunk', () => {
    const chunks = ['第一行', '**，重点**', '\n', '第二行也有', '**，重点**', '\n\n', '```\n', 'code**，not touched**\n', '```\n', '结尾', '**，重点**'];
    expect(streamThrough(chunks, 'zh-CN')).toBe(repairChineseEmphasis(chunks.join(''), 'zh-CN'));
  });

  it('repairs a line as soon as its newline arrives', () => {
    expect(appendWithEmphasisRepair('中文', '**，重点**', '中文**，重点**', 'zh')).toBe('中文**，重点**');
    expect(appendWithEmphasisRepair('中文**，重点**', '\n', '中文**，重点**\n', 'zh')).toBe('中文 **，重点**\n');
  });

  it('leaves non-Chinese replies untouched', () => {
    expect(appendWithEmphasisRepair('ignored', '**bold**', 'text**bold**', 'en')).toBe('text**bold**');
  });
});

describe('prepareMarkdown (WP13-4)', () => {
  it('runs the display repairs and then the maths pass', () => {
    expect(prepareMarkdown('##结论\r\n由 \\(x^2=4\\) 得**，x=±2**。价格 $5 和 $10。')).toBe('## 结论\n由 $x^2=4$ 得 **，x=±2**。价格 \\$5 和 $10。');
  });

  it('collapses the blank lines a promoted display formula leaves', () => {
    expect(prepareMarkdown('于是\n\n\\[ x^2 + y^2 = 1 \\]\n\n成立')).toBe('于是\n\n$$\nx^2 + y^2 = 1\n$$\n\n成立');
  });

  it('is idempotent', () => {
    for (const input of ['##结论\n由 \\(x\\) 得', '中文*，重点*内容', '价格 $5 和 $10', '\\begin{aligned}a&=b\\end{aligned}', '**Date: **2026']) {
      const once = prepareMarkdown(input);
      expect(prepareMarkdown(once), input).toBe(once);
    }
  });

  it('empty in, empty out', () => {
    expect(prepareMarkdown('')).toBe('');
  });
});
