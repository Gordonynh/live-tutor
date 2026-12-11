// v0.6 (V05-ARCH §4.2, OPS §4.6) `layoutDigest`: a 32-bit FNV-1a fingerprint of a column layout, for
// tests only (never sent, never stored). Lengths are quantised before hashing (y and heights to 1/4 px,
// x and widths to 1/100 px, reveal windows to 1/1000), so float noise does not change it but any real
// change of the layout does: a snapshot of the digest of every golden lesson fails when the layout moves.
import type { Block, ColumnLayout, InkUnit, Line } from './layout';

const KIND: Record<Block['kind'], number> = { text: 1, math: 2, fig: 3, table: 4, tab: 5, pic: 6, poll: 7 };

/** FNV-1a over little-endian 32-bit integers. */
class Fnv {
  h = 2166136261;
  int(v: number): this {
    const n = Number.isFinite(v) ? Math.round(v) | 0 : 0;
    for (let k = 0; k < 4; k++) {
      this.h ^= (n >>> (8 * k)) & 0xff;
      this.h = Math.imul(this.h, 16777619);
    }
    return this;
  }
  /** a length scaled by `k` (4: quarter pixels, 100: hundredths) */
  num(v: number | undefined, k: number): this {
    return this.int((v ?? 0) * k);
  }
  str(s: string | undefined): this {
    const t = s ?? '';
    this.int(t.length);
    for (let i = 0; i < t.length; i++) this.int(t.charCodeAt(i));
    return this;
  }
}

function lines(f: Fnv, ls: readonly Line[]): void {
  f.int(ls.length);
  for (const ln of ls) {
    f.num(ln.y, 4).num(ln.asc, 4).num(ln.desc, 4).num(ln.size, 4).str(ln.tone);
    f.int(ln.frags.length);
    for (const g of ln.frags) f.str(g.kind).str(g.s).num(g.x, 100).num(g.w, 100).num(g.u0, 1000).num(g.u1, 1000).int(g.c0).int(g.c1).str(g.mark);
  }
}

function units(f: Fnv, us: readonly InkUnit[] | undefined): void {
  f.int(us?.length ?? 0);
  for (const u of us ?? []) f.str(u.kind).int(u.line).int(u.frag).int(u.i0).int(u.i1).num(u.x0, 100).num(u.x1, 100).num(u.u0, 1000).num(u.u1, 1000);
}

/** The fingerprint of a layout as 8 hex digits. */
export function layoutDigest(layout: ColumnLayout): string {
  const f = new Fnv();
  f.num(layout.w, 4).num(layout.h, 4);
  f.int(layout.pages?.length ?? 1);
  for (const p of layout.pages ?? []) {
    f.int(p.n).str(p.op ?? '').str(p.first ?? '').num(p.h, 4).int(p.pins.length);
    for (const name of p.pins) f.str(name);
  }
  f.int(layout.blocks.length);
  for (const b of layout.blocks) {
    f.str(b.id).int(KIND[b.kind]).int(b.page ?? 0).num(b.y, 4).num(b.h, 4).num(b.above, 4).num(b.size, 4).num(b.scale, 1000).num(b.right, 4);
    f.str(b.role).str(b.fig).str(b.table).str(b.vet).str(b.vet_why).str(b.tag).str(b.row).int(b.pin ? 1 : 0);
    if (b.card) f.num(b.card.x, 4).num(b.card.w, 4);
    lines(f, b.lines);
    units(f, b.units);
    f.int(b.glosses?.length ?? 0);
    for (const g of b.glosses ?? []) f.str(g.op).num(g.x, 4).num(g.y, 4).num(g.size, 4);
    f.int(b.swaps?.length ?? 0);
    for (const s of b.swaps ?? []) {
      f.str(s.op).num(s.h, 4).num(s.size, 4).num(s.scale, 1000).num(s.right, 4).str(s.vet);
      lines(f, s.lines);
      units(f, s.units);
    }
    if (b.poll) {
      f.num(b.poll.card.x, 4).num(b.poll.card.w, 4).int(b.poll.opts.length);
      for (const o of b.poll.opts) f.str(o.letter).str(o.tex).num(o.x, 4).num(o.y, 4).num(o.w, 4).num(o.h, 4).num(o.mathX, 4).num(o.base, 4).num(o.u0, 1000).num(o.u1, 1000);
    }
  }
  return (f.h >>> 0).toString(16).padStart(8, '0');
}
