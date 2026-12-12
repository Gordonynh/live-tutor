// 巧课利 / CHALKWISE drawn by hand as stroke skeletons (no font). Every glyph is a list of strokes in writing
// order; each stroke is an SVG path in the glyph's own box. They are drawn with one even pen (monoline, round
// joins) like the mark, so the wordmark can be written stroke by stroke.
//   zh: 100 × 100 box, pen 9      en: cap height 100, pen 15, box width per letter
window.WORDMARK = {
  zh: {
    pen: 9,
    advance: 108,
    glyphs: [
      { ch: '巧', strokes: [
        'M 6 27 L 33 27', //            工 横
        'M 19.5 27 L 19.5 71', //       工 竖
        'M 4 82 L 37 69', //            工 提
        'M 43 17 L 96 17', //           丂 横
        'M 58 17 L 54 45 L 86 45 L 82.5 84 Q 81.5 93 73 93 L 65 90', // 丂 竖折折钩
      ] },
      { ch: '课', strokes: [
        'M 9 11 L 18 22', //            讠 点
        'M 3 40 L 18.5 40 L 18.5 81 L 30 70', // 讠 横折提
        'M 39 12 L 39 52', //           田 竖
        'M 39 12 L 90 12 L 90 52', //   田 横折
        'M 39 32 L 90 32', //           田 横
        'M 64.5 12 L 64.5 52', //       田 竖
        'M 39 52 L 90 52', //           田 横
        'M 34 66 L 96 66', //           木 横
        'M 64.5 52 L 64.5 97', //       木 竖
        'M 62 69 Q 53 82 36 91', //     木 撇
        'M 67 69 Q 78 82 96 91', //     木 捺
      ] },
      { ch: '利', strokes: [
        'M 51 9 Q 38 15 20 18', //      禾 撇
        'M 11 37 L 57 37', //           禾 横
        'M 34 17 L 34 97', //           禾 竖
        'M 32 42 Q 25 60 9 75', //      禾 撇
        'M 37 47 L 53 62', //           禾 点
        'M 69 22 L 69 72', //           刂 竖
        'M 89 7 L 89 87 Q 89 94 82 94 L 75 90', // 刂 竖钩
      ] },
    ],
  },
  en: {
    pen: 15,
    gap: 24,
    glyphs: [
      { ch: 'C', w: 88, strokes: ['M 86 7.5 L 50 7.5 A 42.5 42.5 0 0 0 50 92.5 L 80 92.5'] }, // like the mark: a flat top, then round
      { ch: 'H', w: 80, strokes: ['M 7.5 0 L 7.5 100', 'M 72.5 0 L 72.5 100', 'M 7.5 50 L 72.5 50'] },
      { ch: 'A', w: 84, strokes: ['M 3 100 L 42 6 L 81 100', 'M 18 66 L 66 66'] },
      { ch: 'L', w: 66, strokes: ['M 7.5 0 L 7.5 92.5 L 64 92.5'] },
      { ch: 'K', w: 78, strokes: ['M 7.5 0 L 7.5 100', 'M 72 0 L 9 60', 'M 31 42 L 77 100'] },
      { ch: 'W', w: 116, strokes: ['M 2 0 L 30 100 L 58 14 L 86 100 L 114 0'] },
      { ch: 'I', w: 15, strokes: ['M 7.5 0 L 7.5 100'] },
      { ch: 'S', w: 76, strokes: ['M 69 17 C 59 5 14 2 12 27 C 10 51 69 46 69 73 C 69 99 21 101 7 84'] },
      { ch: 'E', w: 70, strokes: ['M 67 7.5 L 7.5 7.5 L 7.5 92.5 L 67 92.5', 'M 7.5 50 L 60 50'] },
    ],
  },
};

/** Lays the glyphs out in a <g> (one <path> per stroke, in order); returns the paths and the total width. */
window.layWord = function layWord(g, set, { x = 0, y = 0, scale = 1 } = {}) {
  const NS = 'http://www.w3.org/2000/svg';
  const paths = [];
  let cx = x;
  set.glyphs.forEach((glyph) => {
    const gg = document.createElementNS(NS, 'g');
    gg.setAttribute('transform', `translate(${cx} ${y}) scale(${scale})`);
    gg.setAttribute('aria-hidden', 'true');
    for (const d of glyph.strokes) {
      const p = document.createElementNS(NS, 'path');
      p.setAttribute('d', d);
      p.setAttribute('fill', 'none');
      p.setAttribute('stroke', 'currentColor');
      p.setAttribute('stroke-width', String(set.pen));
      p.setAttribute('stroke-linejoin', 'round');
      p.setAttribute('stroke-linecap', 'butt');
      gg.appendChild(p);
      paths.push(p);
    }
    g.appendChild(gg);
    cx += ((glyph.w ?? set.advance) + (set.gap ?? 0)) * scale;
  });
  return { paths, width: cx - x - (set.gap ?? 0) * scale };
};
