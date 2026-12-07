export const clamp = (x: number, lo: number, hi: number): number => (x < lo ? lo : x > hi ? hi : x);
export const clamp01 = (x: number): number => clamp(x, 0, 1);
export const easeInOut = (p: number): number => (p < 0.5 ? 2 * p * p : 1 - (-2 * p + 2) ** 2 / 2);
export const easeOut = (p: number): number => 1 - (1 - p) ** 3;

/** Round to 2 decimals for compact, stable SVG attributes. */
export const f2 = (n: number): string => String(Math.round(n * 100) / 100);

export function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/** Deterministic positive 31-bit seed from a string (rough.js strokes must not change between frames). */
export function hashSeed(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 2147483646) + 1;
}

/** Join a possibly relative path onto a base URL; absolute URLs and root paths pass through. */
export function resolveUrl(path: string, base: string): string {
  if (/^([a-z]+:)?\/\//i.test(path) || path.startsWith('/') || path.startsWith('data:') || path.startsWith('blob:')) return path;
  return base.endsWith('/') || base === '' ? base + path : `${base}/${path}`;
}
