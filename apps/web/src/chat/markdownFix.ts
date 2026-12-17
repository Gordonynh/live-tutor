// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/lib/markdown-display.ts. Changes: only the display repairs the chat needs (Chinese emphasis
// boundaries, malformed bold labels, ATX headings, dense \uXXXX runs, invisible controls) and a stricter
// URL policy (http / https / mailto / in-page anchors only, no data: images, no attachment: scheme); the
// raw-HTML allow-list, citation links and empty-block cleanup are dropped (raw HTML is shown as text).
//
// WP13-4 (docs/V13-ARCH.md §7.1, §7.3): Markdown display fixes for the chat thread, run before the parser.

import { normalizeMathMarkup } from './mathNormalize';

const INVISIBLE_CONTROL_REGEX =
  /[\u200B-\u200F\u202A-\u202E\u2060\u2066-\u2069\uFEFF]/g;

function stripInvisibleCharacters(value: string): string {
  return value.replace(INVISIBLE_CONTROL_REGEX, "");
}


const FENCED_CODE_BLOCK_REGEX = /```[\s\S]*?```/g;
const INLINE_CODE_SPAN_REGEX = /`[^`\n]*`/g;
// Display math (\[…\], \(…\), $$…$$) plus single-dollar inline math ($…$).
// The inline form mirrors remark-math's "tight" rule — no space just inside the
// delimiters — so prose currency like "$5 and $10" is not swallowed, while real
// inline math ($x = [1, 5, 9]$) is protected from citation linkification.
const MATH_SPAN_REGEX =
  /\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$\$[\s\S]*?\$\$|\$(?!\s)(?:\\.|[^$\n])*?(?<!\s)\$/g;
// ``**Label: **value`` — a label whose closing marker has whitespace just
// inside it, which CommonMark does not read as strong emphasis, so the raw
// asterisks stay on screen. Deliberately narrow: the capture must start at a
// non-space and end at a colon, because this rewrite has no notion of which
// two delimiters the author meant to pair (see repairStrongEmphasisLine).
const MALFORMED_STRONG_EMPHASIS_REGEX =
  /(?<!\S)\*\*(?=\S)([^*\n]*?[:：])[ \t]+\*\*(?=\S)/g;
const ESCAPED_UNICODE_RUN_REGEX = /(?:\\u[0-9a-fA-F]{4}){3,}/g;
const INDENTED_CODE_LINE_REGEX = /^(?: {4}|\t)/;
const FENCE_LINE_REGEX = /^ {0,3}(`{3,}|~{3,})(.*)$/;
const MALFORMED_ATX_HEADING_REGEX = /^(#{1,6})([^#\s])/;
const RAW_HTML_CODE_BLOCK_OPEN_REGEX = /^ {0,3}<(pre|code)(?=[\s/>]|$)/i;
const RAW_HTML_CODE_SELF_CLOSING_REGEX =
  /^ {0,3}<(?:pre|code)(?=[\s/>]|$)[^>]*\/\s*>/i;
const RAW_HTML_CODE_BLOCK_CLOSE_REGEX = {
  pre: /<\/pre\s*>/i,
  code: /<\/code\s*>/i,
} as const;

function maskProtectedSpans(
  content: string,
  regex: RegExp,
  label: string,
): { masked: string; restore: (value: string) => string } {
  const protectedSpans: string[] = [];
  const masked = content.replace(regex, (match) => {
    protectedSpans.push(match);
    return `\u0000${label}_${protectedSpans.length - 1}\u0000`;
  });
  const placeholderRegex = new RegExp(`\\u0000${label}_(\\d+)\\u0000`, "g");
  return {
    masked,
    restore: (value: string) =>
      value.replace(
        placeholderRegex,
        (_match, idx: string) => protectedSpans[Number(idx)] ?? "",
      ),
  };
}

export function repairMalformedStrongEmphasis(content: string): string {
  if (!content.includes("**")) return content;

  const fenced = maskProtectedSpans(
    content,
    FENCED_CODE_BLOCK_REGEX,
    "STRONG_FENCED_CODE",
  );
  const math = maskProtectedSpans(
    fenced.masked,
    MATH_SPAN_REGEX,
    "STRONG_MATH",
  );
  const inline = maskProtectedSpans(
    math.masked,
    INLINE_CODE_SPAN_REGEX,
    "STRONG_INLINE_CODE",
  );

  const repaired = inline.masked
    .split("\n")
    .map(repairStrongEmphasisLine)
    .join("\n");

  return fenced.restore(math.restore(inline.restore(repaired)));
}

// Handle only standalone italic/strong runs. Triple-star runs can represent nested
// emphasis and require full delimiter-run parsing, so leave them untouched.
const EMPHASIS_DELIMITER_REGEX = /(?<!\*)\*\*(?!\*)|(?<!\*)\*(?!\*)/g;

function isNormalEmphasisCharacter(value: string | undefined): boolean {
  return Boolean(value && /[\p{L}\p{N}]/u.test(value));
}

function isPunctuationOrSymbol(value: string | undefined): boolean {
  return Boolean(value && /[\p{P}\p{S}]/u.test(value));
}

function isCjkCharacter(value: string | undefined): boolean {
  return Boolean(value && value >= "\u4e00" && value <= "\u9fff");
}

function firstNonWhitespaceAfter(
  line: string,
  index: number,
): string | undefined {
  return Array.from(line.slice(index)).find((value) => !/\s/u.test(value));
}

function lastNonWhitespaceBefore(
  line: string,
  index: number,
): string | undefined {
  return Array.from(line.slice(0, index))
    .reverse()
    .find((value) => !/\s/u.test(value));
}

function canOpenEmphasis(line: string, index: number, marker: string): boolean {
  const before = Array.from(line.slice(0, index)).pop();
  const afterIndex = index + marker.length;
  const after = Array.from(line.slice(afterIndex))[0];
  if (!after || /\s/u.test(after)) return false;
  if (isPunctuationOrSymbol(after)) {
    return (
      !before ||
      /\s/u.test(before) ||
      isPunctuationOrSymbol(before) ||
      isNormalEmphasisCharacter(before)
    );
  }
  return true;
}

function canCloseEmphasis(
  line: string,
  index: number,
  marker: string,
): boolean {
  const before = Array.from(line.slice(0, index)).pop();
  const afterIndex = index + marker.length;
  const after = Array.from(line.slice(afterIndex))[0];
  if (!before || /\s/u.test(before)) return false;
  if (isPunctuationOrSymbol(before)) {
    return (
      !after ||
      /\s/u.test(after) ||
      isPunctuationOrSymbol(after) ||
      isNormalEmphasisCharacter(after)
    );
  }
  return true;
}

function pairedEmphasisDelimiters(
  line: string,
): Array<{ marker: string; leftOpener: number; rightCloser: number }> {
  const openers = new Map<string, number[]>([
    ["*", []],
    ["**", []],
  ]);
  const pairs: Array<{
    marker: string;
    leftOpener: number;
    rightCloser: number;
  }> = [];
  let cursor = 0;
  while (cursor < line.length) {
    if (line[cursor] !== "*") {
      cursor += 1;
      continue;
    }
    let slashCount = 0;
    for (
      let previous = cursor - 1;
      previous >= 0 && line[previous] === "\\";
      previous -= 1
    ) {
      slashCount += 1;
    }
    if (slashCount % 2 !== 0) {
      cursor += 1;
      continue;
    }
    let runEnd = cursor;
    while (line[runEnd] === "*") runEnd += 1;
    const marker = line.slice(cursor, runEnd);
    if (openers.has(marker)) {
      const canOpen = canOpenEmphasis(line, cursor, marker);
      const canClose = canCloseEmphasis(line, cursor, marker);
      const candidates = openers.get(marker)!;
      if (canClose && candidates.length) {
        pairs.push({
          marker,
          leftOpener: candidates.pop()!,
          rightCloser: cursor,
        });
      } else if (canOpen) {
        candidates.push(cursor);
      }
    }
    cursor = runEnd;
  }
  return pairs;
}

function repairChineseEmphasisLine(line: string): string {
  const insertions: number[] = [];
  for (const { marker, leftOpener, rightCloser } of pairedEmphasisDelimiters(
    line,
  )) {
    const leftBefore = Array.from(line.slice(0, leftOpener)).pop();
    const leftInside = Array.from(line.slice(leftOpener + marker.length))[0];
    const rightInside = Array.from(line.slice(0, rightCloser)).pop();
    const rightAfterIndex = rightCloser + marker.length;
    const rightAfter = Array.from(line.slice(rightAfterIndex))[0];
    const leftNeedsSpace =
      isNormalEmphasisCharacter(leftBefore) &&
      isPunctuationOrSymbol(leftInside);
    const rightNeedsSpace =
      isPunctuationOrSymbol(rightInside) &&
      isNormalEmphasisCharacter(rightAfter);
    if (leftNeedsSpace) insertions.push(leftOpener);
    if (rightNeedsSpace) insertions.push(rightAfterIndex);
    if (leftNeedsSpace !== rightNeedsSpace) {
      if (
        isNormalEmphasisCharacter(rightInside) &&
        isNormalEmphasisCharacter(rightAfter)
      ) {
        insertions.push(rightAfterIndex);
      } else if (
        isNormalEmphasisCharacter(leftBefore) &&
        isNormalEmphasisCharacter(leftInside)
      ) {
        insertions.push(leftOpener);
      }
    }
  }

  return [...new Set(insertions)]
    .sort((a, b) => b - a)
    .reduce(
      (value, index) => `${value.slice(0, index)} ${value.slice(index)}`,
      line,
    );
}

/** Repair CJK emphasis delimiter boundaries for display without mutating source content. */
export function repairChineseEmphasis(
  content: string,
  language?: string,
): string {
  if (!content || !language?.toLowerCase().startsWith("zh")) return content;
  const fenced = maskProtectedSpans(
    content,
    FENCED_CODE_BLOCK_REGEX,
    "CJK_FENCED",
  );
  const math = maskProtectedSpans(fenced.masked, MATH_SPAN_REGEX, "CJK_MATH");
  const inline = maskProtectedSpans(
    math.masked,
    INLINE_CODE_SPAN_REGEX,
    "CJK_INLINE",
  );
  const repaired = inline.masked
    .split("\n")
    .map(repairChineseEmphasisLine)
    .join("\n");
  return fenced.restore(math.restore(inline.restore(repaired)));
}

/**
 * Extend an already-repaired string with a streamed delta.
 *
 * ``repairChineseEmphasis`` works a line at a time, so a line that is still
 * arriving cannot be repaired meaningfully yet — and re-running the whole
 * repair on every streamed chunk is quadratic in the reply's length. A long
 * Chinese answer arriving in several hundred chunks meant several hundred
 * full-text passes (three masking regexes, a per-line rewrite, three restores)
 * over an ever-growing string, which is felt as the stream stuttering and
 * falling behind the model late in a long answer.
 *
 * So the repair runs when a newline completes a line, which is the earliest
 * point its result can differ from the raw text, and the partial trailing line
 * is shown as it came. The final line has no newline to trigger it: callers
 * run ``repairChineseEmphasis`` once when the turn ends. The end state is
 * identical to repairing on every chunk.
 */
export function appendWithEmphasisRepair(
  repairedSoFar: string,
  delta: string,
  rawContent: string,
  language?: string,
): string {
  if (!language?.toLowerCase().startsWith("zh")) return rawContent;
  if (delta.includes("\n")) return repairChineseEmphasis(rawContent, language);
  return repairedSoFar + delta;
}

/**
 * Repair one line, or leave it exactly as it was.
 *
 * The regex pairs an opening ``**`` with the next one on the line, which is
 * only the author's intent when every marker on that line is paired off. With
 * an odd count at least one is literal or unclosed, and rewriting then breaks
 * emphasis the renderer gets right today — ``In Markdown, use ** to make text
 * **bold**.`` would lose its bold, and ``**Tip: **Important**`` would end up
 * with a stray ``**``. Bailing out costs nothing: the line renders exactly as
 * it does on a build without this repair.
 */
function repairStrongEmphasisLine(line: string): string {
  // Indented code blocks are displayed verbatim and are not masked above.
  if (INDENTED_CODE_LINE_REGEX.test(line)) return line;
  if ((line.split("**").length - 1) % 2 !== 0) return line;
  return line.replace(MALFORMED_STRONG_EMPHASIS_REGEX, "**$1** ");
}


function decodeEscapedUnicodeRuns(content: string): string {
  const fenced = maskProtectedSpans(
    content,
    FENCED_CODE_BLOCK_REGEX,
    "UNICODE_FENCED_CODE",
  );
  const math = maskProtectedSpans(
    fenced.masked,
    MATH_SPAN_REGEX,
    "UNICODE_MATH",
  );
  const inline = maskProtectedSpans(
    math.masked,
    INLINE_CODE_SPAN_REGEX,
    "UNICODE_INLINE_CODE",
  );
  const decoded = inline.masked
    .split("\n")
    .map((line) =>
      INDENTED_CODE_LINE_REGEX.test(line)
        ? line
        : line.replace(ESCAPED_UNICODE_RUN_REGEX, decodeEscapedUnicodeRun),
    )
    .join("\n");
  return fenced.restore(math.restore(inline.restore(decoded)));
}

/**
 * Decode dense ``\\uXXXX`` runs that represent non-ASCII text.
 *
 * Shared by Markdown rendering and plain-text surfaces (``ask_user`` card
 * prompts) so escaped Chinese that leaked through a JSON round-trip is
 * repaired before it reaches the learner (#973).
 */
export function decodeEscapedUnicodeForDisplay(content: string): string {
  if (!content) return "";
  return decodeEscapedUnicodeRuns(String(content));
}

function decodeEscapedUnicodeRun(escaped: string): string {
  try {
    const value = JSON.parse(`"${escaped}"`) as string;
    const containsNonAscii = Array.from(value).some(
      (character) => character.charCodeAt(0) > 0x7f,
    );
    return containsNonAscii ? value : escaped;
  } catch {
    return escaped;
  }
}

/** Insert a separator after column-zero ATX hashes outside code blocks. */
export function normalizeAtxHeadings(content: string): string {
  let fenceMarker = "";
  let fenceLength = 0;
  let htmlCodeTag: keyof typeof RAW_HTML_CODE_BLOCK_CLOSE_REGEX | "" = "";

  return content
    .split("\n")
    .map((line) => {
      const fence = FENCE_LINE_REGEX.exec(line);

      if (fenceMarker) {
        if (
          fence &&
          fence[1][0] === fenceMarker &&
          fence[1].length >= fenceLength &&
          fence[2].trim() === ""
        ) {
          fenceMarker = "";
          fenceLength = 0;
        }
        return line;
      }

      if (htmlCodeTag) {
        if (RAW_HTML_CODE_BLOCK_CLOSE_REGEX[htmlCodeTag].test(line)) {
          htmlCodeTag = "";
        }
        return line;
      }

      if (fence) {
        fenceMarker = fence[1][0];
        fenceLength = fence[1].length;
        return line;
      }

      const htmlCodeBlock = RAW_HTML_CODE_BLOCK_OPEN_REGEX.exec(line);
      if (htmlCodeBlock) {
        const tag = htmlCodeBlock[1].toLowerCase() as "pre" | "code";
        if (
          !RAW_HTML_CODE_SELF_CLOSING_REGEX.test(line) &&
          !RAW_HTML_CODE_BLOCK_CLOSE_REGEX[tag].test(line)
        ) {
          htmlCodeTag = tag;
        }
        return line;
      }

      return line.replace(MALFORMED_ATX_HEADING_REGEX, "$1 $2");
    })
    .join("\n");
}


// ---------------------------------------------------------------------------
// links
// ---------------------------------------------------------------------------

const SAFE_MARKDOWN_PROTOCOL_REGEX = /^(?:https?|mailto)$/i;

/**
 * react-markdown `urlTransform`: keep `http:`, `https:`, `mailto:` and scheme-less values (an in-page `#x`,
 * a relative path); everything else — `javascript:`, `vbscript:`, any `data:` — becomes `''`, and the
 * renderer then shows the link as plain text. Like upstream, a colon after the first `/`, `?` or `#` is
 * not a scheme. Control characters and spaces are stripped before the scheme is read, as browsers do.
 */
export function markdownUrlTransform(value: string): string {
  const url = String(value ?? '').replace(/[\u0000-\u0020\u007f-\u009f]/g, '');
  const colon = url.indexOf(':');
  const questionMark = url.indexOf('?');
  const hashIndex = url.indexOf('#');
  const slash = url.indexOf('/');

  if (
    colon === -1 ||
    (slash !== -1 && colon > slash) ||
    (questionMark !== -1 && colon > questionMark) ||
    (hashIndex !== -1 && colon > hashIndex)
  ) {
    // no scheme; still refuse protocol-relative `//host` (it leaves the page like an absolute URL)
    return url.startsWith('//') ? '' : url;
  }
  return SAFE_MARKDOWN_PROTOCOL_REGEX.test(url.slice(0, colon)) ? url : '';
}

// ---------------------------------------------------------------------------
// the whole pass
// ---------------------------------------------------------------------------

/**
 * Text as the chat renderer parses it: line endings, dense `\uXXXX` runs, invisible / bidi controls,
 * ATX headings, malformed bold labels, Chinese emphasis boundaries (when `language` starts with `zh`),
 * then the maths delimiters (`normalizeMathMarkup`), collapsing the blank-line runs a promoted display
 * formula leaves behind. Pure; idempotent on its own output.
 */
export function prepareMarkdown(content: string, language = 'zh'): string {
  if (!content) return '';
  let text = String(content).replace(/\r\n?/g, '\n');
  text = stripInvisibleCharacters(decodeEscapedUnicodeRuns(text));
  text = normalizeAtxHeadings(text);
  text = repairMalformedStrongEmphasis(text);
  text = repairChineseEmphasis(text, language);
  return normalizeMathMarkup(text).replace(/\n{3,}/g, '\n\n');
}
