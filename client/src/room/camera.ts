// The room's camera.  Tap a position and the camera flies to it: it swings round the room, comes down from
// the drawing's bird's-eye view to just above eye level, and closes in until it stands in front of the
// speaker - an orbit, not a zoom into a flat picture.
//
// The room is a parallel projection of boxes (iso.ts), so another direction is the same drawing with other
// numbers: each frame of a flight iso.ts re-projects the pieces (isoPose) and one transform on the group
// around them zooms and pans.  Nothing is drawn twice, and at rest the drawing is the original, attribute for
// attribute.  Around the flight: letterbox bars, a spotlight, a lock-on frame that tracks the speaker, a
// callout to the panel that describes the position, and the smaller touches (linked hover, a light under
// the cursor, a burst where a device arrives).
//
// Where a device stands, the camera goes on until that device's screen fills the frame, and the device's
// panel (channel, swap, locate, test) is shown on the screen itself: it is an ordinary element, laid over
// the screen with the matrix that maps its rectangle onto the screen's parallelogram, on every frame.
//
// All of it follows the effect tiers (engine.ts): fx-off cuts instead of flying, fx-lite flies faster and
// without the parallax and the looping decoration.  The tiers alone decide, not the system's "reduce motion":
// Windows reports that whenever its animation effects are turned off (see app.css).  Narrow stages (phones)
// have no camera: the scene is small there and the tags are a list below it.
import { tr } from '../i18n';
import { roleCode, roleLabel } from '../engine/roles';
import { ISO_HOME, ISO_SPOTS, isoLeads, isoPose, isoProj, type Box3, type IsoStage, type Proj, type Screen, type View } from './iso';

/** A shot: the view (what is looked at, and from where), the zoom, and where on the scene (1200 x 720) the point looked at sits. */
export interface Shot extends View { k: number; x: number; y: number }
/** Where the panel beside the scene takes the callout line, in stage px. */
export interface Anchor { x: number; y: number }
/** The panel that goes with a position.  `panel` is shown on the screen of the device standing there, when it
 *  has one and the screen comes out large enough to use; otherwise `dock` puts a panel beside the scene. */
export interface Panel { panel?: HTMLElement | null; dock?: (() => Anchor) | null }
export interface RoomCamera {
  /** The position in view, or null when the whole room is. */
  readonly role: string | null;
  /** False on narrow stages, where the view never moves. */
  enabled(): boolean;
  /** Fly to a position (null: back to the whole room).  `cut` goes there without a flight. */
  focus(role: string | null, panel?: Panel | null, cut?: boolean): void;
  /** A device has just appeared at this position. */
  burst(role: string): void;
  /** The language changed. */
  label(): void;
  destroy(): void;
}
interface Hooks {
  vars: HTMLElement;                 // gets --cam-ms, the length of the flight under way (the panels time themselves by it)
  step(dir: 1 | -1): void;           // the next / previous position was asked for
  home(): void;                      // the whole room was asked for
  relayout(): void;                  // the stage changed size while a position is in view
  busy(on: boolean): void;           // a flight begins / is over: heavy drawing on purpose, not a slow page
}
interface Flight { from: Shot; to: Shot; dur: number; t0: number; moving: boolean; via: number; dip: number; last: number; n: number; late: number }

const SVGNS = 'http://www.w3.org/2000/svg';
const HOME: Shot = {...ISO_HOME, k: 1, x: 600, y: 462};
/** The order the camera steps through the positions: once round the room, clockwise from the front left. */
export const TOUR = ['FL', 'FRONT', 'FC', 'FR', 'LFE', 'SR', 'REAR', 'SL'];
// How long a flight takes, ms: from the whole room to a position, back, and between two positions (near .. far).
const PACE = {there: 2100, back: 1800, across: [1250, 2000]};
// Where the camera likes to stand: nearly in front of the speaker and low.  When furniture or another speaker
// would be in the way from there, it moves round towards the drawing's own direction and higher (see frame()).
const FRONT_OFF = 16, LOW = 15;
// For a screen it stands straighter still (what is on it has to be read), and comes close: up to CLOSE times
// the drawing.  Only the first THICK of that makes the drawing's lines thicker; the rest enlarges the room
// under them (isoProj's zoom).  A panel shown smaller than SMALLEST of its own size is not usable on a screen.
const SCREEN_OFF = 11, SCREEN_LOW = 11, CLOSE = 16, THICK = 3, SMALLEST = .85;

const FX =
  '<div class="cam-fx" aria-hidden="true">' +
    '<i class="cam-glow"></i><i class="cam-shade"></i><i class="cam-flare"></i>' +
    '<svg class="cam-link"><path pathLength="1"/><circle class="a" r="3"/><circle class="b" r="3.5"/></svg>' +
    '<i class="cam-bar t"></i><i class="cam-bar b"></i>' +
  '</div>' +
  '<div class="cam-screen"></div>' +
  '<div class="cam-hud">' +
    '<div class="cam-title" aria-live="polite"><i></i><b></b><span></span><em></em></div>' +
    '<div class="cam-nav">' +
      '<span><button type="button" class="cam-prev">‹</button><button type="button" class="cam-next">›</button></span>' +
      '<button type="button" class="cam-home"><span></span><kbd>Esc</kbd></button>' +
    '</div>' +
  '</div>';

function motion(): 'full' | 'lite' | 'off' {
  const c = document.documentElement.classList;
  return c.contains('fx-off') ? 'off' : c.contains('fx-lite') ? 'lite' : 'full';
}
const clamp = (v: number, lo = 0, hi = 1): number => Math.min(hi, Math.max(lo, v));
// From rest to rest with no jolt at either end (speed and acceleration both start and finish at zero).
const glide = (t: number): number => t * t * t * (t * (6 * t - 15) + 10);
// Already moving (the target changed mid-flight): carry on at speed and settle.
const carry = (t: number): number => 1 - Math.pow(1 - t, 3.2);

// One moment of a flight.  The camera turns for the whole of it; the point it looks at slides to its place in
// the frame first, and the zoom comes in behind (leaving for a position it even eases back a touch before it
// closes in), so the eye is led to the target before the target fills the frame.  Leaving a position it is
// the other way round: back out first, and finish the turn over the whole room.
// Between two positions (f.via: the zoom to pass through) it backs off first, crosses the room while it can be
// seen, and only then closes in: from one close-up straight to the next it would sweep across walls and
// furniture at full zoom.
function sample(f: Flight, t: number): Shot {
  const a = f.from, b = f.to, out = b.k < a.k, la = Math.log(a.k), lb = Math.log(b.k);
  const turn = f.moving ? carry(t) : glide(t);
  let k: number, pan: number;
  if(f.via){
    const lv = Math.log(f.via);
    k = Math.exp(la + (lv - la) * glide(clamp(t / .4)) + (lb - lv) * glide(clamp((t - .52) / .48)));
    pan = glide(clamp((t - .1) / .78));
  }else{
    const zoom = f.moving ? carry(t) : out ? glide(clamp(t / .84)) : glide(clamp((t - .14) / .86));
    k = Math.exp(la + (lb - la) * zoom) * (1 - f.dip * Math.pow(Math.sin(Math.PI * clamp(t / .5)), 2));
    pan = f.moving ? carry(t) : glide(clamp(t / .84));
  }
  // the point looked at travels through the room from the one to the other (and with it its place in the frame)
  const go = (u: number, v: number): number => u + (v - u) * pan;
  return {
    a: go(a.a, b.a), b: go(a.b, b.b), h: go(a.h, b.h),
    yaw: a.yaw + (b.yaw - a.yaw) * turn, pitch: a.pitch + (b.pitch - a.pitch) * turn,
    k, x: go(a.x, b.x), y: go(a.y, b.y),
  };
}

// What a box covers on the scene: left, top, right, bottom.
function cover(p: Proj, b: Box3): [number, number, number, number] {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for(let i = 0; i < 8; i++){
    const [x, y] = p.P(b[i & 1], b[2 + (i >> 1 & 1)], b[4 + (i >> 2)]);
    x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
  }
  return [x0, y0, x1, y1];
}
// Can `o` come between the viewer and `t`?  Not if `t` is the nearer of the two along some axis (see isoOrder).
function mayHide(t: Box3, o: Box3): boolean {
  return !(t[0] >= o[1] - 1e-6 || t[2] >= o[3] - 1e-6 || t[4] >= o[5] - 1e-6);
}

export function mountCamera(st: IsoStage, hooks: Hooks): RoomCamera {
  const stage = st.el, world = st.world;
  stage.insertAdjacentHTML('beforeend', FX);
  const q = <T extends Element = HTMLElement>(sel: string): T => stage.querySelector<T>(sel)!;
  const fx = q('.cam-fx'), glow = q('.cam-glow'), link = q<SVGSVGElement>('.cam-link'), title = q('.cam-title');
  const linkPath = link.querySelector('path')!, linkA = link.querySelector('.a')!, linkB = link.querySelector('.b')!;
  const prev = q<HTMLButtonElement>('.cam-prev'), next = q<HTMLButtonElement>('.cam-next'), back = q<HTMLButtonElement>('.cam-home');
  // the lock-on frame lives in the room, on top of everything, so that it travels (and grows) with the speaker
  const lock = document.createElementNS(SVGNS, 'g');
  lock.setAttribute('class', 'lock');
  lock.innerHTML = '<ellipse class="lock-ring" rx="58"/><rect class="lock-scan" height="1.6"/><g class="lock-box"><path/></g>';
  world.appendChild(lock);
  const lockRing = lock.children[0], lockScan = lock.children[1] as SVGElement, lockPath = lock.querySelector('path')!;
  const waves = st.scene.querySelector<SVGGElement>('.iso-waves');

  const layer = q('.cam-screen');
  let cur: string | null = null, live: Shot = HOME, raf = 0, flight: Flight | null = null;
  // the panel shown on a device's screen just now (and its size, and stage px per unit of the scene)
  let shown: HTMLElement | null = null, pw = 1, ph = 1, unit = 1;

  const enabled = (): boolean => !stage.classList.contains('narrow');
  const n = (v: number): string => v.toFixed(2);
  // a point of a screen, given on its face (see Screen), as a place in the room
  const onFace = (p: Proj, c: Screen, x: number, y: number): [number, number] =>
    c.face === 'a' ? p.P(c.a, c.b + x / 447, c.h - y) : p.P(c.a + x / 447, c.b, c.h - y);

  function drawLock(p: Proj): void {
    const s = ISO_SPOTS[cur!], [x0, y0, x1, y1] = cover(p, (shown ? st.body : st.box)[cur!]), [fx0, fy0] = p.P(s.a, s.b, s.h);
    const pad = 9, L = 13, l = x0 - pad, t = y0 - pad, r = x1 + pad, b = y1 + pad;
    lockRing.setAttribute('cx', n(fx0)); lockRing.setAttribute('cy', n(fy0));
    lockRing.setAttribute('rx', n(58 * p.zoom)); lockRing.setAttribute('ry', n(58 * p.zoom * p.flat));
    lockScan.setAttribute('x', n(l + 3)); lockScan.setAttribute('y', n(t)); lockScan.setAttribute('width', n(r - l - 6));
    lockScan.style.setProperty('--scan', n(b - t) + 'px');
    lockPath.setAttribute('d', `M${n(l)} ${n(t + L)}V${n(t)}H${n(l + L)}M${n(r - L)} ${n(t)}H${n(r)}V${n(t + L)}M${n(r)} ${n(b - L)}V${n(b)}H${n(r - L)}M${n(l + L)} ${n(b)}H${n(l)}V${n(b - L)}`);
  }
  /** Show a shot. */
  function render(s: Shot): void {
    live = s;
    // the zoom: up to THICK of it as a transform on the drawing (its lines grow too), the rest in the projection
    const home = s === HOME, ks = Math.min(s.k, THICK), view: View = {...s, zoom: s.k / ks}, p = isoProj(view);
    isoPose(st, home ? null : view);
    if(home) world.removeAttribute('transform');
    else world.setAttribute('transform', `translate(${n(s.x)} ${n(s.y)}) scale(${ks.toFixed(4)}) translate(-600 -462)`);
    // The waves behind the room are far away: they grow less than the room does, follow it at half the
    // distance, and slide sideways as the camera turns - which is what makes the room come forward.
    if(waves){
      if(home || motion() !== 'full'){ waves.style.removeProperty('translate'); waves.style.removeProperty('scale'); }
      else{
        const c = p.P(.5, .5, 0), f = 1 + (ks - 1) * .42;
        const dx = clamp(s.x + ks * (c[0] - 600) - 600, -900, 900), dy = clamp(s.y + ks * (c[1] - 462) - 462, -600, 600);      // how far the middle of the room has moved
        waves.style.setProperty('translate', `${n(600 * (1 - f) + dx * .5 + (s.yaw - 45) * 3)}px ${n(462 * (1 - f) + dy * .5)}px`);
        waves.style.setProperty('scale', f.toFixed(4));
      }
    }
    if(cur) drawLock(p);
    // the panel on the device's screen: its own rectangle onto the screen's parallelogram
    const c = shown && cur ? st.screen[cur] : null;
    if(c){
      const at = (x: number, y: number): [number, number] => {
        const [X, Y] = onFace(p, c, x, y);
        return [(s.x + ks * (X - 600)) * unit, (s.y + ks * (Y - 462)) * unit];
      };
      // (a face that runs along b is drawn right to left: the panel starts at its far end, or it would be mirrored)
      const far = c.face === 'a' ? c.w : 0, o = at(c.x + far, c.y), r = at(c.x + c.w - far, c.y), d = at(c.x + far, c.y + c.hh);
      shown!.style.transform = `matrix(${((r[0] - o[0]) / pw).toFixed(5)},${((r[1] - o[1]) / pw).toFixed(5)},` +
        `${((d[0] - o[0]) / ph).toFixed(5)},${((d[1] - o[1]) / ph).toFixed(5)},${n(o[0])},${n(o[1])})`;
    }
  }
  // Take a panel off the screen it was on (back to where its owner keeps it).
  function release(): void {
    if(!shown) return;
    shown.classList.remove('scr', 'scr-phone', 'scr-tablet', 'scr-desktop');
    for(const k of ['transform', 'height', 'border-radius']) shown.style.removeProperty(k);
    hooks.vars.appendChild(shown);
    for(const r in st.spk) st.spk[r].classList.remove('scr-on');
    shown = null;
  }
  // Pacing.  Drawing the room again takes some milliseconds, and a fast display (120 Hz: 8 ms a frame) may
  // ask for it more often than that: the flight then comes out uneven, some frames one refresh apart and
  // some two, which looks rougher than an even pace at half the rate.  So when frames keep arriving late on
  // such a display, this flight and the ones after it are drawn on every second refresh.
  let refresh = Infinity, everyOther = false;
  function tick(now: number): void {
    raf = 0;
    const f = flight;
    if(!f) return;
    if(!f.t0) f.t0 = now;
    const gap = f.last ? now - f.last : 0;
    f.last = now; f.n++;
    if(gap){
      refresh = Math.min(refresh, gap);
      // (the first frames of a flight pay for what the tap itself set off, so they do not count)
      if(!everyOther && refresh < 11 && f.n > 4 && gap > refresh * 1.5 && ++f.late >= 4) everyOther = true;
    }
    const t = (now - f.t0) / f.dur;
    if(t >= 1){ land(f.to); return; }
    if(!everyOther || f.n % 2) render(sample(f, t));
    raf = requestAnimationFrame(tick);
  }
  /** Stand still on a shot. */
  function land(s: Shot): void {
    flight = null;
    hooks.busy(false);
    stage.classList.remove('flying');
    render(s);
    if(s === HOME) isoLeads(st);
  }
  /** Go to a shot; returns how long the flight takes (0: it was a cut). */
  function fly(to: Shot, cut: boolean): number {
    const m = motion(), moving = !!flight;
    if(raf) cancelAnimationFrame(raf);
    raf = 0; flight = null;
    const from = live;
    // how far apart in the room the two points looked at are (px of the drawing), and how far the camera turns
    const far = Math.hypot((to.a - from.a) * 566, (to.b - from.b) * 566, (to.h - from.h) * 1.15);
    const turn = Math.abs(to.yaw - from.yaw) + Math.abs(to.pitch - from.pitch);
    if(cut || m === 'off' || (far < .5 && turn < .2 && Math.abs(to.k - from.k) < .005 && Math.hypot(to.x - from.x, to.y - from.y) < .5)){ land(to); return 0; }
    const there = live === HOME, homing = to === HOME, span = clamp(far / 500 + turn / 70);
    const dur = Math.round((homing ? PACE.back : there ? PACE.there : PACE.across[0] + (PACE.across[1] - PACE.across[0]) * span) *
                           (m === 'lite' ? .7 : 1) * (moving ? .8 : 1));
    // Between two positions the camera backs off on the way: the further it has to go, the nearer to a view of
    // most of the room.  Leaving the whole room it only eases back a touch before it closes in.
    const even = Math.sqrt(from.k * to.k), wide = even + (Math.min(even, 1.5) - even) * span;
    const across = !moving && !homing && !there;
    flight = {from, to, dur, t0: 0, moving, via: across ? Math.min(wide * .9, from.k, to.k) : 0, dip: there && !moving ? .07 : 0, last: 0, n: 0, late: 0};
    stage.classList.add('flying');           // the costly glows wait until it has arrived (room.css)
    hooks.busy(true);                        // ... and the page's frame-rate probe does not take the flight for a slow page
    raf = requestAnimationFrame(tick);
    return dur;
  }

  // Where to stand for a position.  From nearly straight in front and low is the best look at a speaker, but
  // the sofa, the table or another speaker may be in the way from there; so a few places are tried, round
  // towards the drawing's own direction and higher, and the one that leaves the speaker clearest wins.
  // With `screen` it is that screen the shot is of (it should fill the frame), the device behind it that must
  // not be hidden; without, the whole model, kept clear of the panel docked at `anchor`.
  function frame(role: string, anchor: Anchor | null, screen: Screen | null): {shot: Shot; cx: number; cy: number; w: number; h: number} {
    const W = stage.clientWidth, H = stage.clientHeight, u = W / 1200, bar = Math.min(46, Math.max(30, H * .075));
    unit = u;
    const x0 = 26, x1 = anchor ? anchor.x - 34 : W - 26, y0 = bar + (screen ? 12 : 18), y1 = H - bar - (screen ? 12 : 18);
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2 + (screen ? 0 : 6);
    const box = screen ? st.body[role] : st.box[role], off = screen ? SCREEN_OFF : FRONT_OFF, low = screen ? SCREEN_LOW : LOW;
    const best = ISO_SPOTS[role].face === 'a' ? 90 - off : off;
    const others = st.solids.concat(Object.keys(st.box).filter(r => r !== role).map(r => st.box[r])).filter(o => mayHide(box, o));
    let mid = {a: (box[0] + box[1]) / 2, b: (box[2] + box[3]) / 2, h: (box[4] + box[5]) / 2};
    if(screen){            // the middle of the screen, as a place in the room
      const x = (screen.x + screen.w / 2) / 447;
      mid = {a: screen.a + (screen.face === 'a' ? 0 : x), b: screen.b + (screen.face === 'a' ? x : 0), h: screen.h - (screen.y + screen.hh / 2)};
    }
    let pick: {cost: number; view: View; w: number; h: number} | null = null;
    for(let i = 0; i <= 6; i++) for(let j = 0; j <= 3; j++){
      const view: View = {...mid, yaw: best + (ISO_HOME.yaw - best) * i / 6, pitch: low + 5 * j}, p = isoProj(view), t = cover(p, box);
      const shared = (o: Box3): number => {
        const c = cover(p, o);
        return Math.max(0, Math.min(t[2], c[2]) - Math.max(t[0], c[0])) * Math.max(0, Math.min(t[3], c[3]) - Math.max(t[1], c[1]));
      };
      let hidden = 0, busy = 0;
      for(const o of others) hidden += shared(o);
      for(const o of st.marks) busy += shared(o);       // the listener's bright marker right behind the speaker
      const area = (t[2] - t[0]) * (t[3] - t[1]);
      let w = t[2] - t[0], h = t[3] - t[1];
      if(screen){          // what has to fit is the screen
        const q = [[0, 0], [1, 0], [0, 1], [1, 1]].map(([i2, j2]) => onFace(p, screen, screen.x + screen.w * i2, screen.y + screen.hh * j2));
        w = Math.max(...q.map(v => v[0])) - Math.min(...q.map(v => v[0])); h = Math.max(...q.map(v => v[1])) - Math.min(...q.map(v => v[1]));
      }
      const cost = Math.min(1, hidden / area) * 10 + Math.min(1, busy / area) * (screen ? 0 : 12) + i * .2 + j * .15;
      if(!pick || cost < pick.cost) pick = {cost, view, w, h};
    }
    const k = screen ? clamp(Math.min((x1 - x0) * .84 / (pick!.w * u), (y1 - y0) * .94 / (pick!.h * u)), 1.35, CLOSE)
                     : clamp(Math.min((x1 - x0) * .5 / (pick!.w * u), (y1 - y0) * .74 / (pick!.h * u)), 1.35, THICK);
    return {shot: {...pick!.view, k, x: cx / u, y: cy / u}, cx, cy, w: pick!.w * k * u, h: pick!.h * k * u};
  }
  // Put `el` on the screen of the device at `role`, if it has one and the panel stays usable at the size the
  // screen comes out; returns the shot of that screen.
  function onScreen(role: string, el: HTMLElement): ReturnType<typeof frame> | null {
    const c = st.screen[role], kind = st.kind[role];
    if(!c || !kind) return null;
    if(shown && shown !== el) release();
    el.classList.remove('docked', 'scr-phone', 'scr-tablet', 'scr-desktop');
    el.classList.add('scr', 'scr-' + kind);
    el.style.removeProperty('height');
    if(el.parentElement !== layer) layer.appendChild(el);
    // as wide as its style makes it for this kind of device, and the shape of the screen (1 px along the face
    // is 565.7 / 447 px seen square on, 1 px up it 1.155 px)
    const w = el.offsetWidth, h = w * (c.hh * 2 / Math.sqrt(3)) / (c.w * 400 * Math.SQRT2 / 447);
    el.style.height = n(h) + 'px';
    el.style.borderRadius = n(c.r * w / c.w) + 'px';
    shown = el; pw = w; ph = h;
    const f = frame(role, null, c);
    if(f.w / w >= SMALLEST){ st.spk[role].classList.add('scr-on'); return f; }
    release();
    return null;
  }

  function focus(role: string | null, panel: Panel | null = null, cut = false): void {
    if(role !== null && (!enabled() || !st.spk[role])) role = null;
    if(role === null && cur === null) return;
    const was = cur;
    cur = role;
    if(was && was !== role) st.spk[was].classList.remove('foc', 'scr-on');
    stage.classList.toggle('focus', role !== null);
    // --cam-ms times what goes with a flight (bars, panel, lock-on); a view that does not move leaves it alone
    const timed = (ms: number): void => { if(ms) hooks.vars.style.setProperty('--cam-ms', ms + 'ms'); };
    if(role === null){
      release();
      stage.classList.remove('on-screen');
      timed(fly(HOME, cut || !enabled()));
      for(const k of ['--sky-x', '--sky-y', '--sky-k']) stage.style.removeProperty(k);
      fx.classList.remove('go'); lock.classList.remove('go');
      return;
    }
    // on the device's screen if that works out, else beside the scene
    let f = panel && panel.panel ? onScreen(role, panel.panel) : null, anchor: Anchor | null = null;
    if(!f){
      release();
      anchor = panel && panel.dock ? panel.dock() : null;
      f = frame(role, anchor, null);
    }
    const W = stage.clientWidth, H = stage.clientHeight;
    stage.classList.toggle('on-screen', !!shown);
    timed(fly(f.shot, cut));

    st.spk[role].classList.add('foc');
    const empty = st.spk[role].classList.contains('empty');
    lock.classList.toggle('void', empty);
    stage.style.setProperty('--fx', (f.cx / W * 100).toFixed(2) + '%');
    stage.style.setProperty('--fy', (f.cy / H * 100).toFixed(2) + '%');
    // the stars are further away still: they barely move
    stage.style.setProperty('--sky-x', ((f.shot.yaw - ISO_HOME.yaw) * .7).toFixed(1) + 'px');
    stage.style.setProperty('--sky-y', ((ISO_HOME.pitch - f.shot.pitch) * .5).toFixed(1) + 'px');
    stage.style.setProperty('--sky-k', (1 + (Math.min(f.shot.k, THICK) - 1) * .05).toFixed(3));

    // the callout: from where the model will stand, across to the panel
    const sx = f.cx + f.w / 2 + 12, sy = f.cy - f.h * .22;
    if(anchor){
      const ex = anchor.x, ey = anchor.y, kx = Math.max(sx + 12, ex - 30);
      linkPath.setAttribute('d', `M${n(sx)} ${n(sy)}L${n(kx)} ${n(ey)}L${n(ex)} ${n(ey)}`);
      linkA.setAttribute('cx', n(sx)); linkA.setAttribute('cy', n(sy));
      linkB.setAttribute('cx', n(kx)); linkB.setAttribute('cy', n(ey));
    }
    link.style.display = anchor ? '' : 'none';
    fx.classList.toggle('void', empty);

    title.children[1].textContent = roleCode(role);
    title.children[2].textContent = roleLabel(role).replace(/ [A-Z]+$/, '');
    title.children[3].textContent = `${TOUR.indexOf(role) + 1} / ${TOUR.length}`;
    if(cut || was === role) return;
    // play the arrival again: the frame snaps on, a streak of light crosses the lens, the callout draws itself
    fx.classList.remove('go'); lock.classList.remove('go');
    void stage.offsetWidth;
    fx.classList.add('go'); lock.classList.add('go');
  }

  function burst(role: string): void {
    if(motion() === 'off' || stage.classList.contains('offscreen')) return;
    const s = ISO_SPOTS[role], p = isoProj({...live, zoom: live.k / Math.min(live.k, THICK)}), [x, y] = p.P(s.a, s.b, s.h), g = document.createElementNS(SVGNS, 'g');
    g.setAttribute('class', 'burst');
    g.setAttribute('transform', `translate(${n(x)} ${n(y)})`);
    g.innerHTML = `<g transform="scale(${p.zoom.toFixed(3)} ${(p.zoom * p.flat).toFixed(3)})"><circle r="52"/><circle r="52"/></g>` +
                  `<path pathLength="1" d="M0 0V${n(-((st.top[role] || 80) - s.h + 70) * p.hz)}"/>`;
    world.appendChild(g);
    setTimeout(() => g.remove(), 1200);
  }

  // Linked hover: pointing at a speaker lights up its tag and its line, and the other way round.
  let hot: string | null = null;
  function hover(role: string | null): void {
    if(hot === role) return;
    for(const [r, on] of [[hot, false], [role, true]] as const){
      if(!r || !st.spk[r]) continue;
      const l = st.lines[r];
      for(const e of [st.spk[r], st.tags[r], l.line, l.knee, l.dot]) e.classList.toggle('hl', on);
    }
    hot = role;
  }
  const onOver = (e: PointerEvent): void => {
    const t = e.target as Element, h = e.pointerType === 'touch' || !t.closest ? null : t.closest<HTMLElement | SVGGElement>('.spk, .slot');
    hover(h && enabled() ? h.dataset.role || null : null);
  };
  // A soft light under the cursor.
  let seen = 0, mx = 0, my = 0;
  const onMove = (e: PointerEvent): void => {
    if(e.pointerType === 'touch') return;
    mx = e.clientX; my = e.clientY;
    if(seen) return;
    seen = requestAnimationFrame(() => {
      seen = 0;
      if(motion() !== 'full' || !enabled()) return;
      const r = stage.getBoundingClientRect();
      glow.style.transform = `translate(${(mx - r.left).toFixed(1)}px,${(my - r.top).toFixed(1)}px)`;
      stage.classList.add('lit');
    });
  };
  const onLeave = (): void => { hover(null); stage.classList.remove('lit'); };
  stage.addEventListener('pointerover', onOver);
  stage.addEventListener('pointermove', onMove);
  stage.addEventListener('pointerleave', onLeave);

  prev.addEventListener('click', () => hooks.step(-1));
  next.addEventListener('click', () => hooks.step(1));
  back.addEventListener('click', () => hooks.home());

  // A different size: a position in view is framed again; a stage that has become narrow has no camera.
  const ro = 'ResizeObserver' in window ? new ResizeObserver(() => {
    if(cur === null) return;
    if(enabled()) hooks.relayout(); else hooks.home();
  }) : null;
  if(ro) ro.observe(stage);

  function label(): void {
    prev.setAttribute('aria-label', tr('上一个位置', 'Previous position'));
    next.setAttribute('aria-label', tr('下一个位置', 'Next position'));
    prev.title = next.title = tr('也可以按 ← →', 'Or press ← →');
    back.firstElementChild!.textContent = tr('返回全景', 'Whole room');
    if(cur) title.children[2].textContent = roleLabel(cur).replace(/ [A-Z]+$/, '');
  }
  label();

  return {
    get role(){ return cur; },
    enabled, focus, burst, label,
    destroy(): void {
      if(raf) cancelAnimationFrame(raf);
      if(seen) cancelAnimationFrame(seen);
      if(ro) ro.disconnect();
      if(flight) hooks.busy(false);
      flight = null;
      release();
      stage.removeEventListener('pointerover', onOver);
      stage.removeEventListener('pointermove', onMove);
      stage.removeEventListener('pointerleave', onLeave);
      stage.classList.remove('focus', 'lit', 'flying', 'on-screen');
    },
  };
}
