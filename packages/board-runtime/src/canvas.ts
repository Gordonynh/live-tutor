// The DOM side of the board's camera (docs/handoff/CANVAS.md; RENDER §8.6 – §8.8, §9; UI §18): applies the `Lens` to
// the world element, runs its frames, takes the student's hand (drag to pan, wheel / pinch to zoom about the pointer,
// two-finger scroll to pan, keyboard + − 0 and the arrows), probes what floating UI covers of the board, and shows the
// 「回到书写处」 pill and the 「全图」 button. What to follow is the board's business (`follow` callback).
import { CAM, CANVAS, Lens, overviewGoal, sameView, type Rect, type View } from './camera';

export interface CanvasCameraOptions {
  now: () => number;
  /** reduced motion: no smoothing, no fling — every move is set at once */
  reduced: () => boolean;
  /** world rect of everything on the board (for 「全图」); null when there is nothing */
  bounds: () => Rect | null;
  /** world rect of the item being followed; null for none */
  focus: () => Rect | null;
  /** compute the follow goal and `aim` at it (called when following starts again, the view or its cover changes) */
  follow: () => void;
  /** the view was applied to the world element */
  onApply?: (v: View) => void;
}

const EDITABLE = /^(INPUT|TEXTAREA|SELECT)$/;
/** Elements that take a pointer themselves: the canvas does not pan from them. */
const OWN_POINTER = 'button, input, select, textarea, a, [contenteditable], [data-lt-drag]';

function editable(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  return !!el?.tagName && (EDITABLE.test(el.tagName) || !!el.isContentEditable);
}

const ceil8 = (v: number): number => (v > 0 ? Math.ceil(v / 8) * 8 : 0);

/** A locate mark (circle with a dot and four ticks) for the pill. */
const LOCATE_SVG = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg>';
const FIT_SVG = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>';

export class CanvasCamera {
  readonly lens = new Lens();
  /** the pill 「回到书写处」, shown while the board does not follow */
  readonly followBtn: HTMLButtonElement;
  /** 「全图」: the whole board in view */
  readonly fitBtn: HTMLButtonElement;
  /** the reading zoom following uses (the default zoom, or the one the student zoomed to) */
  followZ = 1;
  private trackingOn = true;
  /** new content appeared while the student had the board: follow again once they let go */
  private pending = false;
  private holdUntil = -Infinity;
  private holdTimer: ReturnType<typeof setTimeout> | null = null;
  private quietUntil = -Infinity;
  private momentumUntil = -Infinity;
  private readonly pointers = new Map<number, { x: number; y: number }>();
  private drag: { id: number; x: number; y: number; t: number; vx: number; vy: number } | null = null;
  private pinch: { d0: number; mx: number; my: number; from: View } | null = null;
  private gesture: { z0: number } | null = null;
  private raf = 0;
  private lastTs = 0;
  private applied = '';
  private appliedView: View = { x: 0, y: 0, z: 1 };
  private readonly probeTimer: ReturnType<typeof setInterval> | null = null;
  private readonly offs: (() => void)[] = [];

  constructor(private readonly root: HTMLElement, private readonly world: HTMLElement, private readonly opts: CanvasCameraOptions) {
    this.followBtn = document.createElement('button');
    this.followBtn.type = 'button';
    this.followBtn.className = 'lt-follow';
    this.followBtn.innerHTML = `${LOCATE_SVG}<span>回到书写处</span>`;
    this.followBtn.title = '回到导师正在写的地方，并跟着写';
    this.followBtn.style.cssText = 'position:absolute;left:50%;top:12px;transform:translateX(-50%);z-index:7;display:none;align-items:center;gap:6px';
    this.followBtn.addEventListener('click', () => this.setTracking(true));
    this.fitBtn = document.createElement('button');
    this.fitBtn.type = 'button';
    this.fitBtn.className = 'lt-fit';
    this.fitBtn.innerHTML = `${FIT_SVG}<span>全图</span>`;
    this.fitBtn.title = '看整块板（⌘0）';
    this.fitBtn.setAttribute('aria-label', '全图');
    this.fitBtn.style.cssText = 'position:absolute;right:12px;top:12px;z-index:7;display:inline-flex;align-items:center;gap:5px';
    this.fitBtn.addEventListener('click', () => {
      this.user();
      this.fitAll(true);
    });
    const on = <K extends keyof HTMLElementEventMap>(el: HTMLElement | Window, type: K, fn: (e: HTMLElementEventMap[K]) => void, o?: AddEventListenerOptions): void => {
      el.addEventListener(type, fn as EventListener, o);
      this.offs.push(() => el.removeEventListener(type, fn as EventListener, o));
    };
    on(root, 'pointerdown', (e) => this.down(e));
    on(root, 'pointermove', (e) => this.move(e));
    on(root, 'pointerup', (e) => this.up(e));
    on(root, 'pointercancel', (e) => this.up(e, true));
    on(root, 'lostpointercapture', (e) => this.pointers.has(e.pointerId) && this.up(e, true));
    on(root, 'wheel', (e) => this.wheel(e), { passive: false });
    // WebKit pinch (Safari): about the fingers' centre; ctrl+wheel is ignored meanwhile, so nothing zooms twice
    for (const type of ['gesturestart', 'gesturechange', 'gestureend'] as const) {
      const fn = (e: Event): void => this.webkitGesture(type, e as Event & { scale?: number; clientX?: number; clientY?: number });
      root.addEventListener(type, fn, { passive: false });
      this.offs.push(() => root.removeEventListener(type, fn));
    }
    if (typeof window !== 'undefined') on(window, 'keydown', (e) => this.key(e as KeyboardEvent));
    // what floats over the board (the poll card, the slider bar): polled, as its place changes with animations
    if (typeof setInterval === 'function') this.probeTimer = setInterval(() => this.probe() && this.trackingOn && this.opts.follow(), 250);
  }

  // ---------- state ----------

  get tracking(): boolean {
    return this.trackingOn;
  }

  /** The view as last applied to the world element. */
  get view(): View {
    return this.appliedView;
  }

  /** Whether the camera is showing everything before it follows again (see `setTracking`). */
  get holding(): boolean {
    return this.opts.now() < this.holdUntil;
  }

  /** The student is handling the board: a pointer down, a pinch, or within the quiet / momentum period. */
  userBusy(now = this.opts.now()): boolean {
    return this.pointers.size > 0 || !!this.gesture || now < this.quietUntil || now < this.momentumUntil;
  }

  /** The viewport size from the root. */
  measure(): void {
    this.lens.setView(this.root.clientWidth, this.root.clientHeight);
  }

  /**
   * Follow on / off. On: from far away (the item more than a view's width or height from the centre) the camera first
   * shows everything for a moment, then follows; a fling stops.
   */
  setTracking(on: boolean): void {
    if (!on) {
      this.trackingOn = false;
      this.showPill(true);
      return;
    }
    this.lens.haltCoast();
    this.trackingOn = true;
    this.pending = false;
    this.showPill(false);
    const r = this.opts.focus();
    const f = this.lens.frame;
    if (r && f.w > 0 && f.h > 0 && !this.opts.reduced()) {
      const g = this.lens.goal;
      const dx = (r.x + r.w / 2) * g.z + g.x - f.w / 2;
      const dy = (r.y + r.h / 2) * g.z + g.y - f.h / 2;
      if (Math.abs(dx) > f.w || Math.abs(dy) > f.h) {
        this.fitAll(true);
        this.holdUntil = this.opts.now() + CAM.overviewHoldMs;
        if (this.holdTimer) clearTimeout(this.holdTimer);
        this.holdTimer = setTimeout(() => {
          this.holdTimer = null;
          if (this.trackingOn) this.opts.follow();
        }, CAM.overviewHoldMs + 10);
        return;
      }
    }
    this.holdUntil = -Infinity;
    this.opts.follow();
  }

  /** A new item started being written: follow again now if the student has let go, else once they do. */
  freshItem(): void {
    if (!this.trackingOn) this.pending = true;
  }

  /** Called every frame the board draws: resumes following when it is due. */
  maybeResume(): void {
    if (this.pending && !this.trackingOn && !this.userBusy()) this.setTracking(true);
  }

  private showPill(on: boolean): void {
    const d = on ? 'inline-flex' : 'none';
    if (this.followBtn.style.display !== d) this.followBtn.style.display = d;
  }

  /** Any input of the student's: following stops (the pill shows), a quiet period starts. */
  private user(): void {
    this.quietUntil = this.opts.now() + CAM.quietMs;
    this.pending = false;
    if (this.trackingOn) this.setTracking(false);
  }

  // ---------- moving ----------

  /** Move to `v` (smoothly unless reduced motion). */
  aim(v: View): void {
    if (this.opts.reduced()) {
      this.lens.haltCoast();
      this.lens.snapTo(v);
      this.apply();
      return;
    }
    if (sameView(v, this.lens.goal)) return;
    this.lens.aimAt(v);
    this.kick();
  }

  /** Be at `v` now. */
  snap(v: View): void {
    this.lens.haltCoast();
    this.lens.snapTo(v);
    this.apply();
  }

  /** Everything on the board in view (48 margin, zoom in [0.25, 2]). */
  fitAll(animate: boolean): void {
    const b = this.opts.bounds();
    if (!b) return;
    const g = overviewGoal(b, this.lens.frame);
    if (animate) this.aim(g);
    else this.snap(g);
  }

  /** The current view straight to the goal (tests, screenshots). */
  settle(): void {
    this.snap(this.lens.goal);
  }

  private kick(): void {
    if (this.raf) return;
    if (typeof requestAnimationFrame !== 'function') {
      this.settle();
      return;
    }
    this.raf = requestAnimationFrame((ts) => this.tick(ts));
  }

  private tick(ts: number): void {
    const dt = this.lastTs ? ts - this.lastTs : 16;
    this.lastTs = ts;
    this.lens.step(dt, this.opts.now());
    this.apply();
    if (this.lens.stillMoving()) this.raf = requestAnimationFrame((t) => this.tick(t));
    else {
      this.raf = 0;
      this.lastTs = 0;
      this.apply();
    }
  }

  /** Writes the view to the world element (rasterised as a layer only while it moves, so text is sharp at rest). */
  apply(): void {
    const v = this.lens.view;
    const css = `translate(${Math.round(v.x * 100) / 100}px,${Math.round(v.y * 100) / 100}px) scale(${Math.round(v.z * 1e5) / 1e5})`;
    const moving = !!this.raf && this.lens.stillMoving();
    const wc = moving ? 'transform' : '';
    if (this.world.style.willChange !== wc) this.world.style.willChange = wc;
    if (css === this.applied) return;
    this.applied = css;
    this.appliedView = v;
    this.world.style.transform = css;
    this.root.dataset.ltZoom = (Math.round(v.z * 1000) / 1000).toString();
    this.opts.onApply?.(v);
  }

  // ---------- occlusion ----------

  private probedAt = -Infinity;

  /** `probe` at most every 250 ms (called by every frame the board draws); a change re-aims while following. */
  probeSoon(): void {
    const now = this.opts.now();
    if (now - this.probedAt < 250) return;
    this.probedAt = now;
    this.probe();
  }

  /** px of the board's bottom covered by `[data-lt-cover]` elements (rounded up to 8). @returns whether it changed */
  probe(): boolean {
    if (typeof document === 'undefined' || !this.root.isConnected) return false;
    const r = this.root.getBoundingClientRect();
    let bottom = 0;
    for (const el of Array.from(document.querySelectorAll<HTMLElement>('[data-lt-cover]'))) {
      if (this.root.contains(el)) continue;
      const c = el.getBoundingClientRect();
      if (c.width <= 0 || c.height <= 0 || c.right <= r.left || c.left >= r.right || c.top >= r.bottom || c.bottom <= r.top) continue;
      bottom = Math.max(bottom, r.bottom - c.top);
    }
    return this.lens.setOcclusion(0, ceil8(bottom));
  }

  // ---------- input ----------

  private local(e: { clientX: number; clientY: number }): [number, number] {
    const r = this.root.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }

  private down(e: PointerEvent): void {
    if ((e.button !== 0 && e.button !== 1) || (e.target as HTMLElement | null)?.closest?.(OWN_POINTER)) return;
    this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try {
      this.root.setPointerCapture?.(e.pointerId);
    } catch {
      /* some pointer ids cannot be captured */
    }
    this.lens.haltCoast();
    this.user();
    if (this.pointers.size === 2) {
      const [a, b] = [...this.pointers.values()] as [{ x: number; y: number }, { x: number; y: number }];
      const [mx, my] = this.local({ clientX: (a.x + b.x) / 2, clientY: (a.y + b.y) / 2 });
      this.pinch = { d0: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), mx, my, from: this.lens.view };
      this.drag = null;
    } else if (this.pointers.size === 1) {
      this.drag = { id: e.pointerId, x: e.clientX, y: e.clientY, t: this.opts.now(), vx: 0, vy: 0 };
      this.root.style.cursor = 'grabbing';
    }
    if (e.pointerType === 'mouse') e.preventDefault();
  }

  private move(e: PointerEvent): void {
    if (!this.pointers.has(e.pointerId)) return;
    this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const now = this.opts.now();
    if (this.pinch && this.pointers.size >= 2) {
      const [a, b] = [...this.pointers.values()] as [{ x: number; y: number }, { x: number; y: number }];
      const [mx, my] = this.local({ clientX: (a.x + b.x) / 2, clientY: (a.y + b.y) / 2 });
      const k = Math.hypot(a.x - b.x, a.y - b.y) / this.pinch.d0;
      const p = this.pinch;
      const z = p.from.z * k;
      const zk = Math.max(CAM.zoomMin, Math.min(CAM.zoomMax, z)) / p.from.z;
      this.lens.snapTo({ x: p.mx - (p.mx - p.from.x) * zk + (mx - p.mx), y: p.my - (p.my - p.from.y) * zk + (my - p.my), z: p.from.z * zk });
      this.followZ = Math.max(CAM.followMin, Math.min(CAM.followMax, this.lens.z));
      this.quietUntil = now + CAM.quietMs;
      this.momentumUntil = now + CAM.momentumMs;
      this.apply();
      return;
    }
    const d = this.drag;
    if (!d || d.id !== e.pointerId) return;
    const [dx, dy] = [e.clientX - d.x, e.clientY - d.y];
    const dt = Math.max(1, now - d.t);
    d.vx = CAM.velAlpha * (dx / dt) + (1 - CAM.velAlpha) * d.vx;
    d.vy = CAM.velAlpha * (dy / dt) + (1 - CAM.velAlpha) * d.vy;
    [d.x, d.y, d.t] = [e.clientX, e.clientY, now];
    this.lens.pan(dx, dy);
    this.quietUntil = now + CAM.quietMs;
    this.apply();
  }

  private up(e: PointerEvent, cancel = false): void {
    if (!this.pointers.delete(e.pointerId)) return;
    const now = this.opts.now();
    this.quietUntil = now + CAM.quietMs;
    if (this.pinch) {
      if (this.pointers.size < 2) {
        this.pinch = null;
        this.momentumUntil = now + CAM.momentumMs;
      }
      return;
    }
    const d = this.drag;
    if (d && d.id === e.pointerId) {
      this.drag = null;
      this.root.style.cursor = '';
      if (!cancel && !this.opts.reduced() && now - d.t < CAM.flingMs && Math.hypot(d.vx, d.vy) > CAM.flingSpeed) {
        const k = Math.min(1, CAM.flingMax / Math.hypot(d.vx, d.vy));
        this.lens.coast(d.vx * k, d.vy * k);
        this.kick();
      }
    }
  }

  private wheel(e: WheelEvent): void {
    const dx = e.deltaX ?? 0;
    const dy = e.deltaY ?? 0;
    if (!dx && !dy) return;
    e.preventDefault?.();
    const unit = CAM.wheelUnit[e.deltaMode ?? 0] ?? 1;
    const now = this.opts.now();
    this.user();
    this.lens.haltCoast();
    if (e.ctrlKey || e.metaKey) {
      // a trackpad pinch in Chromium comes as ctrl+wheel; Safari's own gesture events win while they run
      if (this.gesture) return;
      const [sx, sy] = this.local(e);
      this.lens.zoomAround(sx, sy, this.lens.z * Math.exp(-CAM.wheelZoom * dy * unit), false);
      this.followZ = Math.max(CAM.followMin, Math.min(CAM.followMax, this.lens.z));
      this.momentumUntil = now + CAM.momentumMs;
    } else this.lens.pan(-dx * unit, -dy * unit);
    this.apply();
  }

  private webkitGesture(type: 'gesturestart' | 'gesturechange' | 'gestureend', e: Event & { scale?: number; clientX?: number; clientY?: number }): void {
    e.preventDefault?.();
    if (type === 'gesturestart') {
      this.user();
      this.gesture = { z0: this.lens.z };
      return;
    }
    if (!this.gesture) return;
    if (type === 'gestureend') {
      this.gesture = null;
      this.momentumUntil = this.opts.now() + CAM.momentumMs;
      return;
    }
    const s = Number.isFinite(e.scale) && (e.scale as number) > 0 ? (e.scale as number) : 1;
    const [sx, sy] = e.clientX !== undefined ? this.local({ clientX: e.clientX, clientY: e.clientY ?? 0 }) : [this.lens.w / 2, this.lens.h / 2];
    this.lens.zoomAround(sx, sy, this.gesture.z0 * s, false);
    this.followZ = Math.max(CAM.followMin, Math.min(CAM.followMax, this.lens.z));
    this.quietUntil = this.opts.now() + CAM.quietMs;
    this.apply();
  }

  /**
   * ⌘/Ctrl + `=` `+` zooms in 1.25 about the centre, `-` `_` out, `0` shows everything (the browser's page zoom is
   * kept out); the same keys without a modifier too, and the arrows pan (a column sideways, 30 % up / down) — never
   * while typing, never with Alt, only while the board is on screen.
   */
  private key(e: KeyboardEvent): void {
    if (e.altKey || e.defaultPrevented || editable(e.target) || !this.root.isConnected || !(this.lens.w > 0)) return;
    const mod = e.metaKey || e.ctrlKey;
    const k = e.key;
    const f = this.lens.frame;
    const [cx, cy] = [f.left + (f.w - f.left) / 2, (f.h - f.bottom) / 2];
    if (k === '=' || k === '+' || k === '-' || k === '_') {
      e.preventDefault();
      this.user();
      this.lens.scaleBy(k === '-' || k === '_' ? 1 / CAM.keyZoom : CAM.keyZoom, cx, cy, true);
      this.followZ = Math.max(CAM.followMin, Math.min(CAM.followMax, this.lens.goal.z));
      if (this.opts.reduced()) this.settle();
      else this.kick();
      return;
    }
    if (k === '0') {
      e.preventDefault();
      this.user();
      this.fitAll(true);
      return;
    }
    if (mod || e.shiftKey) return;
    const target = e.target;
    if (typeof Node !== 'undefined' && target instanceof Node && target !== document.body && target !== document.documentElement && !this.root.contains(target)) return;
    const g = this.lens.goal;
    const step: Record<string, [number, number]> = {
      ArrowLeft: [(CANVAS.colW + CANVAS.gap) * g.z, 0],
      ArrowRight: [-(CANVAS.colW + CANVAS.gap) * g.z, 0],
      ArrowUp: [0, f.h * 0.3],
      ArrowDown: [0, -f.h * 0.3],
    };
    const s = step[k];
    if (!s) return;
    e.preventDefault();
    this.user();
    this.aim({ x: g.x + s[0], y: g.y + s[1], z: g.z });
  }

  dispose(): void {
    for (const off of this.offs.splice(0)) off();
    if (this.probeTimer) clearInterval(this.probeTimer);
    if (this.holdTimer) clearTimeout(this.holdTimer);
    if (this.raf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.raf);
    this.raf = 0;
  }
}
