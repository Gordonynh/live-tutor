# Canvas board (v0.8 follow-up): a movable board with a camera

User request: 「题图太小，整个页面是死板分块」 — the problem picture was a small card in the sidebar and the board paged
through two fixed columns. The board is now one canvas the camera pans and zooms; the problem is the first card on it.

Specs followed: `UI-FLOW.md` §18, `BOARD-RENDER.md` §7, §8, §9 and the constants table
(§4). No new dependencies.

## What changed

| File | Change |
|---|---|
| `packages/board-runtime/src/camera.ts` (new) | Pure camera math: `Lens` (current + goal view, log-space zoom smoothing, fling), `trackingGoal` (follow by column), `overviewGoal` (fit all), `zoomAround`, `clampZoom`, `canvasGeom` (default zoom, columns side by side, column height), `CAM` / `CANVAS` constants. |
| `packages/board-runtime/src/canvas.ts` (new) | `CanvasCamera`: applies the lens to the world element (rAF loop, `will-change` only while moving), input (pointer drag + fling, two-pointer pinch, ctrl/⌘ + wheel or Chromium trackpad pinch zooms about the pointer, plain wheel / two-finger scroll pans, Safari `gesture*`, keys), the follow pill 「回到书写处」, the 「全图」 button, the occlusion probe (`[data-lt-cover]`, 250 ms, rounded up to 8). |
| `packages/board-runtime/src/board.ts` | `BoardView` rebuilt as a canvas: `.lt-world` (transformed) holds `.lt-matcard` and `.lt-col` with one `.lt-page` per layout page, placed as columns at x = n × 608. No page window, no turning, no browsing, no sticky figures, no scroll snapping. Picks what the camera follows each frame; live answers are written in the current column; the pen sprite lives in a screen-space layer (24 px at any zoom); the dot grid moves with the camera. New API: `materialHost`, `setMaterialPage`, `camera()`, `fitAll()`, `lookAt(el)`, `settleCamera()`, `setOpOrder()`, `render(…, mat)`. Removed: `browse`, `pageInfo`, `PAGE_TURN`, `BoardPages`. |
| `packages/board-runtime/src/player.ts` | Without a `material` element the material page is drawn on the board's card (`material: null` = none; an element = the old external panel, still supported). The card's size comes from the page size, so `load()` no longer waits for the image in that mode. Passes the mat ops and the main track's op order to the board; `player.board` getter; `destroy()` disposes the board. |
| `packages/board-runtime/src/materialView.ts` | Inner page element is `.lt-matpage` (was `.lt-page`, which now names columns). |
| `apps/web/src/LessonPage.tsx` | Material card removed from the sidebar; the Player gets no material element. Sidebar = outline + mic card + chat. |
| `apps/web/src/app.css` | Slim sidebar (250–300 px); board is a clipped viewport with a moving dot grid; columns are paper, the material card is a framed photo; pill / 全图 styles; dark-theme rules moved from `.material` to `.lt-matcard`. New tokens `--lt-grid-dot`, `--lt-card-edge` (light + dark). |
| Tests | `camera.test.ts` (new, 18 tests: clamps, zoom about a point, smoothing step, frame-rate independence, step cap, fling, the follow-goal branches, occlusion, fit all, geometry). `pages.v08.test.ts` board part rewritten for the canvas (columns, pins, card, camera follow, mat focus, pan / zoom / keys / pill / resume, occlusion, resize). `board.v06.test.ts` page and follow tests updated. `theme.v08.test.ts`: the `.lt-fig::after` check replaced by the card's dark rules. e2e: the "never scrolls sideways" checks now check the board never scrolls itself and that the figure is in view while it is drawn; the molecule drag test brings the molecules into view first (`board.lookAt`). All 22 screenshot baselines re-recorded after review (12 of them were already failing before this change). |

## How the camera behaves

* **World**: screen = world × z + (x, y). Column n at x = n × (560 + 48); the material card at x = −(w + 48), y = 16, one
  column wide at most (portrait pages: as tall as a column), the page's own aspect ratio. A typed problem (a `kind:
  "text"` material, no page image) is drawn by `textPage` (`material.ts`): a line longer than the wrap width (about
  2.4 : 1 for the whole text, at least 20 cells) wraps onto further rows, closing punctuation never starts a row and a
  short letter / digit token (`II-1`, `aa`) is not split; so a one-line problem is a block, not a long thin strip. The
  tutor service still places quotes in the unwrapped layout (line i of n in the i-th band); `TextPage.remap` maps each
  quad onto the wrapped rows it runs over (`MaterialView`: underlines and rings follow each row, a frame stays one box
  round them, a `mat.view` focuses the box round the mapped quads).
* **Default zoom** (`canvasGeom`): two columns + margins across the board when that leaves z ≥ 0.72, else one column
  across; never above 800/560. Column height (layout `pageH`) = the view's height at that zoom, as `pageHeight`
  (clamp(H − 48, 560, 1600), rounded down to 8).
* **Start**: column 0 with the card before it, centred, at the default zoom (the card alone, fitted, when both do not fit).
* **Following** (`trackingGoal`): the newest started op decides. A `mat.view` fits the card's band of the quad at the
  card's full width (never cuts the stem left / right) — the problem shows large while it is read. A `mat.mark` leaves the
  camera alone while the card is in view and large enough, else fits the card. "Large enough" has two levels
  (`MAT_CARD`): before anything is written on the board, ≥ 60 % of the card's fit zoom (`readable`), so the first marks
  zoom the problem up to be read; once the board has content, ≥ 45 % (`beside`). The card beside column 0 at the
  default zoom is about half its fit zoom, so a later mark is drawn where the card is: the camera does not zoom onto
  the card and back out a few seconds later (with one 0.6 level it did, for every mark, and the board kept lurching).
  A `mat.view` on a typed problem whose lines wrap aims at the wrapped rows (`MaterialView.viewQuad`: remap, then box). Anything else follows the block
  being written (or the live answer box) by column: no sideways move while the column is fully on screen; else the column
  with the one before it (or the card before column 0) centred when both fit; else the column alone; vertically the
  column from its top when the item fits that way, else the item's bottom kept above min(85 %, view − cover − 12 px) and
  its top below 15 %. An item wider than the view zooms out (not below 0.5). Moves are smoothed (τ = 87 ms, zoom in log
  space); reduced motion sets them at once.
* **Reading zoom**: following uses the default zoom, or the zoom the student chose with wheel / pinch / keys (clamped to
  [0.5, 2]). 全图 does not change it.
* **The student's hand**: drag pans (immediate; a fling coasts with a 140 ms decay); ctrl/⌘ + wheel and trackpad pinch
  zoom about the pointer (e^(−0.01 × deltaY)); plain wheel / two-finger scroll pans; ⌘/Ctrl or plain `+ = − _` zoom
  1.25× about the centre, `0` fits all, arrows pan a column / 30 % (never while typing). Any of these stops following
  and shows the pill; a 300 ms quiet period (250 ms momentum after wheel / pinch). Rotatable figures (`data-lt-drag`)
  and buttons keep their own pointer.
* **Back to following**: the pill (from more than a view away: fit all for 450 ms, then follow); or automatically when a
  new item starts and the student is not interacting.
* **全图**: everything reached so far (card + columns to the current one, as far down as written), 48 margin, zoom in
  [0.25, 2]; following stops.
* **Floating UI**: `[data-lt-cover]` elements outside the board (poll card, slider bars) overlapping it from below are
  subtracted from the free view (+ 12 px; at most 45 %).
* **Pinned figure copies**: shown only when the original is not beside them — with two columns side by side the copy in
  column n shows only if the figure itself is in column n − 2 or earlier; with one column at a time always (as before).

## Constants (camera.ts `CAM`, `CANVAS`; board.ts `MAT_CARD`)

zoom [0.1, 8] · τ 87 ms · fling decay 140 ms, stop 0.005 px/ms · step cap 100 ms · safe box 15 % / 85 % · column top
16 px · fit margin 48, zoom [0.25, 2] · cover gap 12 px, max 45 % · follow min zoom 0.5, reading zoom [0.5, 2] · quiet
300 ms, momentum 250 ms · key zoom 1.25 · wheel zoom 0.01, units 1 / 8 / 24 · fling < 80 ms and > 0.05 px/ms · overview
hold 450 ms · column 560, gap 48, margin 24, two-column min zoom 0.72, max default zoom 800/560 · card top 16, max width
560, mark readable 0.6 before the board has content, 0.45 after (`beside`).

## Not done / known gaps

* No "only gestures" probe persisted for Safari (spec §9.2): ctrl+wheel is simply ignored while a WebKit gesture runs.
* Left occlusion (`[data-occlude="left"]`-style panels) is supported by the math but nothing on the page reports it.
* The camera is not deterministic in time like the board (it animates on rAF, independent of `FakeClock`);
  screenshot tests rely on Playwright waiting for a stable frame, or call `player.board.settleCamera()`.
* Live answers are appended below the current column's last line; a long answer can run past the column's bottom
  (the camera follows it there). After the answer the main-track layout is unchanged, as before.
* The pen of a live answer: unchanged behaviour (once the answer's ops are written the pen may rest on the paused
  main-track op).
* The camera's `mat.view` band (`BoardView.followGoal`) takes the op's quad as the service sent it, not remapped: on a
  typed problem with several source lines that wrap, the band is the unwrapped line's share of the card's height, so it
  can be off by a row or two (the card's own focus inside `MaterialView` does use the remapped box). A one-line typed
  problem is unaffected (its quad spans the whole height).
* Pre-existing e2e failures not touched: `demo.spec.ts` p02 (expects 「接入大模型」 in the fallback answer) and the three
  `v05-general.spec.ts` stubbed-lesson tests (texts changed earlier); they failed before this change too.
