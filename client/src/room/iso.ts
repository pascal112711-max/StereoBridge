// The isometric room: constants and drawing code moved here from the single-file page (web/index.html up to
// v4.2.0).  The drawing is what it was.  New: every piece also says where it stands in the room (data-box,
// data-face, data-at), so that isoPose() can show the same room from another angle for the camera
// (camera.ts), and the pieces are put in an order that is back-to-front from all of those angles.
import { roleCode } from '../engine/roles';

/** A view of the room: the point looked at (floor coordinates, height in px) and the direction looked from, in
 *  degrees.  Yaw 45 / pitch 30 is the drawing's own view; yaw 0 faces the TV wall, yaw 90 looks along it. */
export interface View { a: number; b: number; h: number; yaw: number; pitch: number; zoom?: number }
export const ISO_HOME: View = {a: .5, b: .5, h: 0, yaw: 45, pitch: 30};
/** A box in the room: from a0 to a1, b0 to b1, h0 to h1. */
export type Box3 = [number, number, number, number, number, number];
/** The screen of a device: the corner its face is measured from, which way the face runs ('b': along a,
 *  'a': along b), and the screen's rectangle on that face in px (y is negative upwards, as in isoFace). */
export interface Screen { a: number; b: number; h: number; face: 'a' | 'b'; x: number; y: number; w: number; hh: number; r: number }
/** One piece of the drawing that follows the view. */
interface Geo { pose(p: Proj): void; home(): void }
export interface Proj {
  P(a: number, b: number, h?: number): [number, number];
  ax: number; ay: number; bx: number; by: number;      // one px along a face, running with a / with b
  hz: number;                                          // one px of height
  flat: number;                                        // how flat a circle on the floor looks (1 = from above)
  zoom: number;                                        // how much larger than in the drawing (lines keep their width)
}

export interface IsoStage {
  el: HTMLElement; scene: SVGSVGElement; leads: SVGSVGElement;
  spk: Record<string, SVGGElement>; kind: Record<string, string | null>; top: Record<string, number>;
  ios: Record<string, boolean>;                        // a phone there is drawn as an iPhone
  tags: Record<string, HTMLElement>;
  lines: Record<string, {line: SVGElement; ping: SVGElement; dot: SVGElement; knee: SVGElement}>;
  world: SVGGElement;                                  // everything that stands in the room (not the waves behind it)
  view: View | null;                                   // null: the drawing's own view
  box: Record<string, Box3>;                           // the model at each position (with its stand)
  body: Record<string, Box3>;                          // the speaker or device itself
  screen: Record<string, Screen | null>;               // a device's screen
  solids: Box3[]; marks: Box3[];                       // the furniture; the listener's marker
  geo: Geo[]; spkGeo: Record<string, Geo[]>;
  destroy(): void;
}

// A small isometric living room drawn in SVG: the TV wall at the back, a sofa in the middle, and a speaker
// model at each channel position.  The model follows what is connected there (phone, tablet, laptop, or the
// default speaker when nothing is), and a leader line joins it to its name tag.
// Floor coordinates: a runs along the TV wall (0 = left of the listener), b from the wall towards the
// viewer; h is the height in px.  The scene is drawn in a 1200 x 720 viewBox.
const SVGNS = 'http://www.w3.org/2000/svg';
export interface Spot { a: number; b: number; h: number; face: 'a' | 'b'; model: string }
export const ISO_SPOTS: Record<string, Spot> = {
  FRONT: {a: .5,  b: .035, h: 208, face: 'b', model: 'wallbar'},
  FL:    {a: .15, b: .08,  h: 0,   face: 'b', model: 'tower'},
  FR:    {a: .85, b: .08,  h: 0,   face: 'b', model: 'tower'},
  FC:    {a: .5,  b: .055, h: 34,  face: 'b', model: 'bar'},
  LFE:   {a: .92, b: .34,  h: 0,   face: 'b', model: 'sub'},
  SL:    {a: .1,  b: .9,   h: 0,   face: 'a', model: 'pole'},
  SR:    {a: .9,  b: .9,   h: 0,   face: 'a', model: 'pole'},
  REAR:  {a: .5,  b: .96,  h: 0,   face: 'b', model: 'pole2'}
};
// Name tags: (ax, ay) = the end of the tag's underline nearest the speaker, in scene units; side = which
// way the tag extends from there.  On narrow screens the tags sit in a grid above and below the scene.
export interface Slot { role: string; ax: number; ay: number; side: 'L' | 'R'; opt?: boolean }
export const SLOTS: Slot[] = [
  {role: 'FRONT', ax: 560, ay: 100, side: 'L', opt: true},
  {role: 'FL',    ax: 450, ay: 222, side: 'L'},
  {role: 'FC',    ax: 965, ay: 150, side: 'R', opt: true},
  {role: 'FR',    ax: 965, ay: 300, side: 'R'},
  {role: 'LFE',   ax: 965, ay: 474, side: 'R', opt: true},
  {role: 'SL',    ax: 236, ay: 336, side: 'L'},
  {role: 'SR',    ax: 730, ay: 652, side: 'R'},
  {role: 'REAR',  ax: 310, ay: 640, side: 'L', opt: true}
];

export function wavePath(w: number, h: number, amp: number, period: number, phase: number, harm: number): string {
  let d = '';
  for(let x = 0; x <= w; x += 8){
    const t = x / period * 2 * Math.PI + phase;
    const y = h / 2 + amp * (Math.sin(t) * 0.75 + Math.sin(t * harm) * 0.25);
    d += (x ? 'L' : 'M') + x + ' ' + y.toFixed(1);
  }
  return d;
}
export function isoP(a: number, b: number, h?: number): [number, number] { return [600 + 400 * (a - b), 262 + 200 * (a + b) - (h || 0)]; }
// The same projection from any direction (it is isoP for ISO_HOME).  It stays a parallel projection, so a
// face of a box is still an affine picture of itself and the details drawn on faces only need a matrix.
// zoom makes the room larger about the point looked at without making its lines thicker (a transform on the
// whole drawing would: fine up to a point, but a close-up of a screen would be all outline).
const ISO_S = 400 * Math.SQRT2, ISO_Z = 2 / Math.sqrt(3);
export function isoProj(v: View): Proj {
  const y = v.yaw * Math.PI / 180, t = v.pitch * Math.PI / 180, sp = Math.sin(t), z = v.zoom || 1;
  const ax = z * ISO_S * Math.cos(y), ay = z * ISO_S * Math.sin(y) * sp, bx = -z * ISO_S * Math.sin(y), by = z * ISO_S * Math.cos(y) * sp;
  const hz = z * ISO_Z * Math.cos(t);
  return {
    P: (a, b, h) => [600 + (a - v.a) * ax + (b - v.b) * bx, 462 + (a - v.a) * ay + (b - v.b) * by - ((h || 0) - v.h) * hz],
    ax: ax / 447, ay: ay / 447, bx: bx / 447, by: by / 447, hz, flat: sp, zoom: z,
  };
}
function isoPts(list: [number, number][]): string { return list.map(q => q[0].toFixed(1) + ',' + q[1].toFixed(1)).join(' '); }
function isoBox(a: number, b: number, h: number, w: number, d: number, H: number, cls?: string): string {
  const P = isoP;
  return `<g class="${cls || ''}" data-box="${a} ${b} ${h} ${w} ${d} ${H}">` +
    `<polygon class="fl" points="${isoPts([P(a, b + d, h), P(a + w, b + d, h), P(a + w, b + d, h + H), P(a, b + d, h + H)])}"/>` +
    `<polygon class="fr" points="${isoPts([P(a + w, b, h), P(a + w, b + d, h), P(a + w, b + d, h + H), P(a + w, b, h + H)])}"/>` +
    `<polygon class="ft" points="${isoPts([P(a, b, h + H), P(a + w, b, h + H), P(a + w, b + d, h + H), P(a, b + d, h + H)])}"/></g>`;
}
// Detail on a visible vertical face: face 'b' runs along a (front-left face), face 'a' along b (front-right).
// Inside, u is px along the face and v px downwards (the face's top edge is at v = -height).
function isoFace(a: number, b: number, h: number, face: string, inner: string): string {
  const [x, y] = isoP(a, b, h);
  return `<g data-face="${face === 'a' ? 'a' : 'b'} ${a} ${b} ${h}" transform="matrix(${face === 'a' ? '-.894' : '.894'} .447 0 1 ${x.toFixed(1)} ${y.toFixed(1)})">${inner}</g>`;
}
// A box centred on spot s whose face toward the listener carries some detail (cones, a screen).
type Detail = (W: number, H: number) => string;
function isoPiece(s: Pick<Spot, 'a' | 'b' | 'face'>, w: number, d: number, h: number, H: number, cls: string, detail?: Detail): string {
  const f = s.face, bw = f === 'a' ? d : w, bd = f === 'a' ? w : d;
  const a0 = s.a - bw / 2, b0 = s.b - bd / 2;
  let out = isoBox(a0, b0, h, bw, bd, H, cls);
  if(detail) out += f === 'a' ? isoFace(a0 + bw, b0, h, 'a', detail(447 * w, H)) : isoFace(a0, b0 + bd, h, 'b', detail(447 * w, H));
  return out;
}
function isoCone(x: number, y: number, r: number): string { return `<circle class="cone" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r}"/><circle class="cone-i" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${(r * .38).toFixed(1)}"/>`; }
// Equaliser bars on a device screen; they dance while the device plays.
function isoEq(x0: number, W: number, base: number, H: number, n: number): string {
  const step = W / n, bw = step * .55;
  let out = '<g class="eq">';
  for(let i = 0; i < n; i++)
    out += `<rect x="${(x0 + i * step + (step - bw) / 2).toFixed(1)}" y="${(base - H).toFixed(1)}" width="${bw.toFixed(1)}" height="${H}" rx="${(bw / 2).toFixed(1)}" style="animation-delay:-${((i * .37) % 1.1).toFixed(2)}s"/>`;
  return out + '</g>';
}
// Detail on a horizontal top face (u along the face's width, v towards the front), e.g. a laptop keyboard.
function isoTop(a: number, b: number, h: number, face: string, inner: string): string {
  const [x, y] = isoP(a, b, h);
  return `<g data-top="${face === 'a' ? 'a' : 'b'} ${a} ${b} ${h}" transform="matrix(${face === 'a' ? '-.894 .447 .894 .447' : '.894 .447 -.894 .447'} ${x.toFixed(1)} ${y.toFixed(1)})">${inner}</g>`;
}
// Phones and tablets are slabs with rounded corners.  On a face 1 px up looks 1.1 times shorter than 1 px along
// it (1.155 against 1.266), so a corner rx along and rx * RY up comes out round.
const RY = 1.096;
/** A button on a device's left or right side or its top edge, from .. to = where along that edge (0 = its top
 *  end, or its left end on the top edge, as one sees the device from the front). */
interface Btn { side: 'L' | 'R' | 'T'; from: number; to: number }
/** A speaker hole on a side. */
interface Dot { side: 'L' | 'R'; at: number }
// A rounded rectangle W x H as a list of points (u along the face, v downwards with the top at v = -H).
function rrOutline(W: number, H: number, rx: number, ry: number, n = 5): [number, number][] {
  const out: [number, number][] = [];
  for(const [cx, cy, a0] of [[W - rx, ry - H, -Math.PI / 2], [W - rx, -ry, 0], [rx, -ry, Math.PI / 2], [rx, ry - H, Math.PI]])
    for(let i = 0; i <= n; i++){ const t = a0 + i / n * Math.PI / 2; out.push([cx + rx * Math.cos(t), cy + ry * Math.sin(t)]); }
  return out;
}
// The convex hull of some points (monotone chain), in order round it.
function hull2(p: [number, number][]): [number, number][] {
  const s = p.slice().sort((x, y) => x[0] - y[0] || x[1] - y[1]), lo: [number, number][] = [], up: [number, number][] = [];
  const turn = (o: [number, number], a: [number, number], b: [number, number]): number => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  for(const q of s){ while(lo.length >= 2 && turn(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); }
  for(let i = s.length - 1; i >= 0; i--){ const q = s[i]; while(up.length >= 2 && turn(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}
// A phone or tablet centred on spot s: a slab W wide (in units), D deep and H high with rounded corners (rx, ry
// in px), standing on h, its front facing the listener with `front` drawn on it (u, v as in isoFace).  Its rim
// is the outline of the front and the back together (data-hull: isoIndex redraws it for every view); buttons
// stand .7 px out of it.  Only the side that faces the viewer (+a or +b) gets its buttons: from every view the
// camera takes the other one is behind the slab.
function isoSlab(s: Pick<Spot, 'a' | 'b' | 'face'>, W: number, D: number, h: number, H: number, rx: number, ry: number,
                 btn: Btn[], front: string, dots: Dot[]): string {
  const fa = s.face === 'a', Wp = 447 * W, Dp = 447 * D, bump = .7 / 447, f = (x: number): string => x.toFixed(2);
  const a0 = s.a - (fa ? D : W) / 2, b0 = s.b - (fa ? W : D) / 2;
  // a point (u, v) of the front's outline, t behind the front
  const at = (u: number, v: number, t: number): number[] => fa ? [a0 + D - t, b0 + u / 447, h - v] : [a0 + u / 447, b0 + D - t, h - v];
  const rim: number[] = [];
  for(const [u, v] of rrOutline(Wp, H, rx, ry)) for(const t of [0, D]) rim.push(...at(u, v, t));
  const seen: [number, number][] = [];
  for(let i = 0; i < rim.length; i += 3) seen.push(isoP(rim[i], rim[i + 1], rim[i + 2]));
  let svg = `<g class="m-dev"><polygon class="edge" data-hull="${rim.map(x => +x.toFixed(5)).join(' ')}" points="${isoPts(hull2(seen))}"/>`;
  // the side facing the viewer: the device's right one where it faces along b, its left one where it faces along a
  // (on a face along a, u runs to the device's left)
  const vis = fa ? 'L' : 'R';
  let side = '', top = '';
  for(const b of btn){
    if(b.side === vis) side += `<rect class="btn" x="${f(Dp * .2)}" y="${f((b.from - 1) * H)}" width="${f(Dp * .6)}" height="${f((b.to - b.from) * H)}" rx="${f(Dp * .3)}"/>`;
    else if(b.side === 'T') top += `<rect class="btn" x="${f((fa ? 1 - b.to : b.from) * Wp)}" y="${f(Dp * .2)}" width="${f((b.to - b.from) * Wp)}" height="${f(Dp * .6)}" rx="${f(Dp * .3)}"/>`;
  }
  for(const d of dots) if(d.side === vis) side += `<circle class="dev-hole" cx="${f(Dp / 2)}" cy="${f((d.at - 1) * H)}" r=".4"/>`;
  // a side runs from the back (u = 0) to the front (u = Dp)
  if(side) svg += fa ? isoFace(a0, b0 + W + bump, h, 'b', side) : isoFace(a0 + W + bump, b0, h, 'a', side);
  if(top) svg += isoTop(a0, b0, h + H + .7, s.face, top);
  svg += isoFace(fa ? a0 + D : a0, fa ? b0 : b0 + D, h, s.face, `<rect class="glass" y="${-H}" width="${Wp.toFixed(1)}" height="${H}" rx="${rx}" ry="${f(ry)}"/>` + front);
  return svg + '</g>';
}
// The model at one position: kind = 'phone' | 'tablet' | 'desktop' for a connected device, else the speaker.
// box: the space it takes up (every piece is centred on the spot, so the widest and the tallest say it all).
// body: the same for the device without what it stands on.  screen: where a device's screen is.
// The devices have the proportions of real ones seen from the front (the camera does look at them from there):
// a phone about 9 : 16, a tablet 4 : 3 on its side, a laptop with a 16 : 10 lid.  Along a face 1 unit is
// 565.7 px and 1 px of height is 1.155 px, both before the view foreshortens them.
function isoModel(s: Spot, kind: string | null, ios = false): {svg: string; top: number; box: Box3; body: Box3; screen: Screen | null} {
  const out: string[] = [];
  let h = s.h, top = 0, wide = 0, deep = 0, screen: Screen | null = null, dev: [number, number, number] | null = null;
  const add = (w: number, d: number, H: number, cls: string, detail?: Detail) => {
    out.push(isoPiece(s, w, d, h, H, cls, detail));
    wide = Math.max(wide, s.face === 'a' ? d : w); deep = Math.max(deep, s.face === 'a' ? w : d);
  };
  // the corner the front face of a piece is measured from (as isoPiece has it): w wide, d deep, centred on (ca, cb)
  const face = (w: number, d: number, x: number, y: number, sw: number, sh: number, r: number, ca = s.a, cb = s.b): Screen =>
    ({a: s.face === 'a' ? ca + d / 2 : ca - w / 2, b: s.face === 'a' ? cb - w / 2 : cb + d / 2, h, face: s.face, x, y, w: sw, hh: sh, r});
  // speaker stand: base plate, column, top plate
  const stand = (H: number) => { add(.06, .06, 4, 'm-stand'); h += 4; add(.016, .016, H - 10, 'm-stand'); h += H - 10; add(.05, .05, 6, 'm-stand'); h += 6; };
  if(kind === 'phone' || kind === 'tablet' || kind === 'desktop'){
    if(s.h === 0) stand(s.model === 'sub' ? 30 : 84);
    else if(s.model === 'wallbar'){ add(.17, .07, 5, 'm-shelf'); h += 5; }
    const foot = h;
    if(kind === 'desktop'){
      const W = .13, D = .07, LID = 44, Wp = 447 * W, Dp = 447 * D;
      add(W, D, 3, 'm-dev');
      const a0 = s.face === 'a' ? s.a - D / 2 : s.a - W / 2, b0 = s.face === 'a' ? s.b - W / 2 : s.b - D / 2;
      let keys = '';
      for(let r = 0; r < 3; r++) for(let c = 0; c < 10; c++)
        keys += `<rect class="key" x="${(3 + c * (Wp - 6) / 10).toFixed(1)}" y="${(Dp * .34 + r * 4.2).toFixed(1)}" width="${((Wp - 6) / 10 - 1.2).toFixed(1)}" height="3.2" rx=".6"/>`;
      keys += `<rect class="key pad" x="${(Wp * .36).toFixed(1)}" y="${(Dp * .34 + 13.6).toFixed(1)}" width="${(Wp * .28).toFixed(1)}" height="${(Dp * .2).toFixed(1)}" rx="1"/>`;
      out.push(isoTop(a0, b0, h + 3, s.face, keys));
      h += 3;
      const back = {a: s.face === 'a' ? s.a - D / 2 + .0035 : s.a, b: s.face === 'a' ? s.b : s.b - D / 2 + .0035, face: s.face};
      out.push(isoPiece(back, W, .007, h, LID, 'm-dev', (Wd, H) => `<rect class="scr" x="3" y="${3 - H}" width="${(Wd - 6).toFixed(1)}" height="${H - 7}" rx="2"/>` +
        `<path class="scr-wave" d="${wavePath(Math.round(Wd - 12), 16, 5, 14, 0, 3)}" transform="translate(6 ${-H / 2 - 10})"/>`));
      screen = face(W, .007, 3, 3 - LID, Wp - 6, LID - 7, 2, back.a, back.b);
      top = h + LID; dev = [W, D, foot];
    }else if(kind === 'tablet'){
      // every tablet is drawn as an iPad, on its side: even bezels, the front camera in the middle of the long
      // edge, the volume buttons on the top edge near the left and the top button on the left edge
      const W = .13, D = .007, H = 46, Wp = 447 * W, bx = 3.2, by = 3, r = 2.2;
      out.push(isoSlab(s, W, D, h, H, 4, 4.4, [{side: 'T', from: .07, to: .15}, {side: 'T', from: .17, to: .25}, {side: 'L', from: .12, to: .34}],
        `<rect class="scr" x="${bx}" y="${by - H}" width="${(Wp - 2 * bx).toFixed(1)}" height="${H - 2 * by}" rx="${r}" ry="${r * RY}"/>` +
        `<circle class="cam" cx="${(Wp / 2).toFixed(1)}" cy="${(1.5 - H).toFixed(1)}" r=".75"/>` + isoEq(9, Wp - 18, -9, 24, 8),
        // the speakers at both short ends
        (['L', 'R'] as const).flatMap(side => [.14, .2, .26, .74, .8, .86].map(at => ({side, at})))));
      wide = Math.max(wide, s.face === 'a' ? D : W); deep = Math.max(deep, s.face === 'a' ? W : D);
      screen = face(W, D, bx, by - H, Wp - 2 * bx, H - 2 * by, r);
      top = h + H; dev = [W, D, foot];
    }else{
      // an iPhone: the action button and two volume buttons on the left, the side button on the right, the
      // Dynamic Island; any other phone is drawn as an Android one: a volume rocker over the power key on the
      // right, a punch-hole camera, a little less rounded
      const W = .05, D = .009, H = 44, Wp = 447 * W;
      const [rx, bx, by, r] = ios ? [4.4, 1.5, 1.6, 3.2] : [3.4, 1.3, 1.5, 2.4];
      const btn: Btn[] = ios ? [{side: 'L', from: .19, to: .25}, {side: 'L', from: .3, to: .39}, {side: 'L', from: .42, to: .51}, {side: 'R', from: .3, to: .46}]
                             : [{side: 'R', from: .2, to: .38}, {side: 'R', from: .43, to: .51}];
      const cam = ios ? `<rect class="notch" x="${(Wp / 2 - 3.3).toFixed(1)}" y="${(by + 1.1 - H).toFixed(1)}" width="6.6" height="2" rx="1" ry="1"/>`
                      : `<circle class="cam" cx="${(Wp / 2).toFixed(1)}" cy="${(by + 2 - H).toFixed(1)}" r="1.05"/>`;
      out.push(isoSlab(s, W, D, h, H, rx, rx * RY, btn,
        `<rect class="dev-slit" x="${(Wp / 2 - 2.6).toFixed(1)}" y="${(.45 - H).toFixed(1)}" width="5.2" height=".5" rx=".25"/>` +
        `<rect class="scr" x="${bx}" y="${by - H}" width="${(Wp - 2 * bx).toFixed(1)}" height="${H - 2 * by}" rx="${r}" ry="${(r * RY).toFixed(2)}"/>` +
        cam + isoEq(3.5, Wp - 7, -9, 20, 4) +
        `<rect class="dev-bar" x="${(Wp / 2 - 3.6).toFixed(1)}" y="${(-by - 1.5).toFixed(1)}" width="7.2" height=".7" rx=".35"/>`, []));
      wide = Math.max(wide, s.face === 'a' ? D : W); deep = Math.max(deep, s.face === 'a' ? W : D);
      screen = face(W, D, bx, by - H, Wp - 2 * bx, H - 2 * by, r);
      top = h + H; dev = [W, D, foot];
    }
  }else if(s.model === 'tower'){
    add(.045, .045, 128, 'm-spk', (W, H) => isoCone(W / 2, -H * .86, 3.2) + isoCone(W / 2, -H * .62, 6) + isoCone(W / 2, -H * .32, 7.5)); top = 128;
  }else if(s.model === 'bar'){
    add(.2, .035, 16, 'm-spk', (W, H) => [.18, .39, .61, .82].map(x => isoCone(W * x, -H / 2, 4)).join('')); top = h + 16;
  }else if(s.model === 'wallbar'){
    add(.26, .03, 20, 'm-spk', (W, H) => isoCone(W * .13, -H / 2, 5.5) + isoCone(W * .87, -H / 2, 5.5) + `<path class="grille" d="M${(W * .27).toFixed(1)} ${-H / 2}H${(W * .73).toFixed(1)}"/>`); top = h + 20;
  }else if(s.model === 'sub'){
    add(.085, .085, 62, 'm-spk', (W, H) => isoCone(W / 2, -H * .48, 13)); top = 62;
  }else if(s.model === 'pole'){
    stand(88); add(.04, .04, 46, 'm-spk', (W, H) => isoCone(W / 2, -H * .62, 6.5) + isoCone(W / 2, -H * .24, 3)); top = h + 46;
  }else{
    stand(70); add(.12, .04, 34, 'm-spk', (W, H) => isoCone(W * .25, -H / 2, 7) + isoCone(W * .75, -H / 2, 7)); top = h + 34;
  }
  const box: Box3 = [s.a - wide / 2, s.a + wide / 2, s.b - deep / 2, s.b + deep / 2, s.h, top];
  // (a device w wide and d deep takes d along a and w along b where it faces along a)
  const ea = dev ? (s.face === 'a' ? dev[1] : dev[0]) : 0, eb = dev ? (s.face === 'a' ? dev[0] : dev[1]) : 0;
  return {svg: out.join(''), top, box, screen, body: dev ? [s.a - ea / 2, s.a + ea / 2, s.b - eb / 2, s.b + eb / 2, dev[2], top] : box};
}
function isoTv(W: number, H: number): string {
  return `<rect class="tv-scr" x="5" y="${5 - H}" width="${(W - 10).toFixed(1)}" height="${H - 10}" rx="3"/>` +
         `<path class="tv-wave" d="${wavePath(Math.round(W - 30), 44, 15, 56, 0, 3)}" transform="translate(15 ${-H / 2 - 30})"/>` +
         `<text class="tv-txt" x="${(W / 2).toFixed(1)}" y="-16">PC · SCREEN</text>`;
}
// The things in the room, each with the space it takes up, in the order the old page drew them.
// solid: furniture that can stand between the camera and a speaker.  mark: something bright that should not
// sit right behind (or before) the speaker the camera is looking at.
interface Unit { svg: string; box: Box3; solid?: boolean; mark?: boolean }
function isoUnits(): Unit[] {
  const B = isoBox, P = isoP, units: Unit[] = [];
  // a position: whatever stands there (the speaker, or a device on its stand) fits in this
  const spk = (role: string): Unit => {
    const all = [null, 'phone', 'tablet', 'desktop'].map(k => isoModel(ISO_SPOTS[role], k).box);
    return {svg: `<g class="spk" data-role="${role}"></g>`,
            box: [0, 1, 2, 3, 4, 5].map(i => (i % 2 ? Math.max : Math.min)(...all.map(b => b[i]))) as Box3};
  };
  let s = B(0, 0, -18, 1, 1, 18, 'm-floor'), g = '', at: number[] = [];
  for(let i = 1; i < 10; i++){
    const t = i / 10;
    g += 'M' + isoPts([P(t, 0, 0)]) + 'L' + isoPts([P(t, 1, 0)]) + 'M' + isoPts([P(0, t, 0)]) + 'L' + isoPts([P(1, t, 0)]);
    at = at.concat([t, 0, 0, t, 1, 0, 0, t, 0, 1, t, 0]);
  }
  s += `<path class="iso-tiles" data-pts="${at.join(' ')}" d="${g}"/>`;
  s += `<polygon class="iso-rug" data-pts=".3 .3 0 .72 .3 0 .72 .92 0 .3 .92 0" points="${isoPts([P(.3, .3, 0), P(.72, .3, 0), P(.72, .92, 0), P(.3, .92, 0)])}"/>`;
  units.push({svg: s, box: [0, 1, 0, 1, -18, 0]});
  s = B(0, -.03, 0, 1, .03, 240, 'm-wall');
  // bias light behind the TV and a neon strip along the foot of the wall
  s += isoFace(.25, 0, 50, 'b', `<rect class="tv-glow" x="0" y="-180" width="${(447 * .5).toFixed(1)}" height="180" rx="60" filter="url(#isoBlur)"/>`);
  s += `<path class="led-strip" data-pts="0 .004 3 1 .004 3" d="M${isoPts([P(0, .004, 3)])}L${isoPts([P(1, .004, 3)])}"/>`;
  units.push({svg: s, box: [0, 1, -.03, .004, 0, 240]});
  units.push({svg: B(.3, 0, 70, .4, .014, 130, 'm-tv') + isoFace(.3, .014, 70, 'b', isoTv(447 * .4, 130)), box: [.3, .7, 0, .014, 70, 200]});
  units.push(spk('FRONT'), spk('FL'));
  units.push({svg: B(.28, 0, 0, .44, .1, 34, 'm-wood'), box: [.28, .72, 0, .1, 0, 34], solid: true});
  units.push(spk('FC'), spk('FR'), spk('LFE'));
  // coffee table with the laptop (the PC that plays the sound)
  s = B(.4, .4, 0, .2, .1, 22, 'm-wood');
  s += B(.45, .43, 22, .09, .05, 2.5, 'm-dev pc') + B(.45, .43, 24.5, .09, .006, 32, 'm-dev pc') +
       isoFace(.45, .436, 24.5, 'b', `<rect class="scr" x="3" y="-29" width="${(447 * .09 - 6).toFixed(1)}" height="26" rx="2"/>`);
  units.push({svg: s, box: [.4, .6, .4, .5, 0, 56.5], solid: true});
  // a plant in the corner (its leaves always face the viewer)
  s = B(.94, .6, 0, .04, .04, 24, 'm-pot');
  const [px, py] = P(.96, .62, 24);
  s += `<g class="plant" data-at=".96 .62 24" transform="translate(${px.toFixed(1)} ${py.toFixed(1)})"><path d="M0 0C-4 -18 -16 -30 -28 -34C-18 -22 -10 -10 0 0"/>` +
       '<path d="M0 0C2 -22 0 -42 -5 -56C5 -42 7 -20 0 0"/><path d="M0 0C6 -16 18 -28 30 -30C20 -18 9 -8 0 0"/><path d="M0 0C-1 -12 -10 -22 -20 -22C-12 -14 -6 -6 0 0"/></g>';
  units.push({svg: s, box: [.9, 1.02, .56, .68, 0, 90], solid: true});
  units.push(spk('SL'));
  // sofa facing the screen, and you on it
  s = B(.2, .6, 0, .05, .25, 34, 'm-sofa') + B(.25, .6, 0, .5, .22, 20, 'm-sofa') +
      B(.27, .6, 20, .225, .18, 8, 'm-sofa') + B(.505, .6, 20, .225, .18, 8, 'm-sofa') +
      B(.75, .6, 0, .05, .25, 34, 'm-sofa') + B(.2, .8, 0, .6, .05, 48, 'm-sofa');
  units.push({svg: s, box: [.2, .8, .6, .85, 0, 48], solid: true});
  const [yx, yy] = P(.5, .68, 62);
  s = `<g class="you" data-at=".5 .68 62" transform="translate(${yx.toFixed(1)} ${yy.toFixed(1)})"><g class="you-rings" transform="scale(1 .5)"><circle r="44"/><circle r="44"/><circle r="44"/></g>` +
      `<circle class="you-dot" r="15"/><text class="you-txt" y="4">YOU</text></g>`;
  units.push({svg: s, box: [.47, .53, .65, .71, 48, 80], mark: true});
  units.push(spk('REAR'), spk('SR'));
  return units;
}
// Back to front, for every view from the viewer's side of the room (yaw 0..90, looking down), not only the
// drawing's own.  Of two boxes that are apart along an axis, the one further along it stands nearer such a
// viewer and is drawn later; apart both ways round, neither can hide the other.  Where that leaves a choice
// the old page's order is kept, so the drawing's own view comes out as it always did.
function isoOrder(units: Unit[]): number[] {
  const n = units.length, EPS = 1e-6, first: boolean[][] = units.map(() => new Array<boolean>(n).fill(false));   // first[i][j]: i before j
  const nearer = (x: Box3, y: Box3): boolean => y[0] >= x[1] - EPS || y[2] >= x[3] - EPS || y[4] >= x[5] - EPS;
  for(let i = 0; i < n; i++) for(let j = i + 1; j < n; j++){
    const f = nearer(units[i].box, units[j].box), g = nearer(units[j].box, units[i].box);
    if(g && !f) first[j][i] = true;
    else if(f !== g || !f) first[i][j] = true;        // j is nearer, or they share space: as drawn
  }
  const out: number[] = [], done = new Array<boolean>(n).fill(false);
  while(out.length < n){
    let pick = done.indexOf(false);                   // (were there a cycle: as drawn)
    for(let j = pick; j < n; j++){
      if(done[j] || first.some((row, i) => !done[i] && row[j])) continue;
      pick = j; break;
    }
    done[pick] = true; out.push(pick);
  }
  return out;
}
function isoScene(): {svg: string; solids: Box3[]; marks: Box3[]} {
  const units = isoUnits();
  const waves = '<g class="iso-waves">' + [[600, 26, 600, 0], [560, 18, 400, 1.3], [640, 14, 300, 2.2]]
    .map(([y, amp, per, ph], i) => `<path class="w${i}" transform="translate(0 ${y - 60})" d="${wavePath(2400, 120, amp, per, ph, 3)}"/>`).join('') + '</g>';
  return {svg: waves + '<g class="iso-world">' + isoOrder(units).map(i => units[i].svg).join('') + '</g>',
          solids: units.filter(u => u.solid).map(u => u.box), marks: units.filter(u => u.mark).map(u => u.box)};
}
// The pieces under `root` that follow the view: boxes, the details on their faces, things that stand at a point.
function isoIndex(root: Element): Geo[] {
  const out: Geo[] = [], num = (s: string): number[] => s.split(' ').map(Number);
  const pts = (list: [number, number][]): string => list.map(q => q[0].toFixed(2) + ',' + q[1].toFixed(2)).join(' ');
  for(const g of root.querySelectorAll<SVGElement>('[data-box]')){
    const [a, b, h, w, d, H] = num(g.dataset.box!), f = [...g.children], o = f.map(e => e.getAttribute('points')!);
    out.push({
      pose({P}){
        const p = [P(a, b + d, h), P(a + w, b + d, h), P(a + w, b + d, h + H), P(a, b + d, h + H), P(a + w, b, h), P(a + w, b, h + H), P(a, b, h + H)];
        f[0].setAttribute('points', pts([p[0], p[1], p[2], p[3]]));
        f[1].setAttribute('points', pts([p[4], p[1], p[2], p[5]]));
        f[2].setAttribute('points', pts([p[6], p[5], p[2], p[3]]));
      },
      home(){ f.forEach((e, i) => e.setAttribute('points', o[i])); },
    });
  }
  for(const g of root.querySelectorAll<SVGElement>('[data-face],[data-top]')){
    const top = g.hasAttribute('data-top'), v = (top ? g.dataset.top! : g.dataset.face!).split(' '), along = v[0], o = g.getAttribute('transform')!;
    const a = Number(v[1]), b = Number(v[2]), h = Number(v[3]);
    out.push({
      pose(p){
        const [x, y] = p.P(a, b, h), u = along === 'a' ? [p.bx, p.by] : [p.ax, p.ay], w = !top ? [0, p.hz] : along === 'a' ? [p.ax, p.ay] : [p.bx, p.by];
        g.setAttribute('transform', `matrix(${u[0].toFixed(4)} ${u[1].toFixed(4)} ${w[0].toFixed(4)} ${w[1].toFixed(4)} ${x.toFixed(2)} ${y.toFixed(2)})`);
      },
      home(){ g.setAttribute('transform', o); },
    });
  }
  for(const e of root.querySelectorAll<SVGElement>('[data-at]')){
    const [a, b, h] = num(e.dataset.at!), halo = e.classList.contains('halo'), ring = e.classList.contains('rings');
    // things in the room grow with the zoom; the "+" and the channel code are signs, and keep their size
    const thing = e.classList.contains('plant') || e.classList.contains('you');
    const inner = e.querySelector<SVGElement>('.you-rings'), keep = ['cx', 'cy', 'rx', 'ry', 'transform'], o = keep.map(k => e.getAttribute(k));
    out.push({
      pose(p){
        const [x, y] = p.P(a, b, h), z = p.zoom.toFixed(4), flat = `scale(${z} ${(p.zoom * p.flat).toFixed(4)})`;
        if(halo){
          e.setAttribute('cx', x.toFixed(2)); e.setAttribute('cy', y.toFixed(2));
          e.setAttribute('rx', (46 * p.zoom).toFixed(2)); e.setAttribute('ry', (46 * p.zoom * p.flat).toFixed(2));
        }else e.setAttribute('transform', `translate(${x.toFixed(2)} ${y.toFixed(2)})` + (ring ? ' ' + flat : thing ? ` scale(${z})` : ''));
        if(inner) inner.setAttribute('transform', `scale(1 ${p.flat.toFixed(4)})`);
      },
      home(){
        keep.forEach((k, i) => { if(o[i] !== null) e.setAttribute(k, o[i]!); });
        if(inner) inner.setAttribute('transform', 'scale(1 .5)');
      },
    });
  }
  // the rim of a phone or tablet: the outline of all its corner points as this view sees them
  for(const e of root.querySelectorAll<SVGElement>('[data-hull]')){
    const v = num(e.dataset.hull!), o = e.getAttribute('points')!;
    out.push({
      pose({P}){
        const q: [number, number][] = [];
        for(let i = 0; i < v.length; i += 3) q.push(P(v[i], v[i + 1], v[i + 2]));
        e.setAttribute('points', pts(hull2(q)));
      },
      home(){ e.setAttribute('points', o); },
    });
  }
  for(const e of root.querySelectorAll<SVGElement>('[data-pts]')){
    const v = num(e.dataset.pts!), attr = e.tagName === 'polygon' ? 'points' : 'd', o = e.getAttribute(attr)!;
    out.push({
      pose({P}){
        let d = '';
        for(let i = 0; i < v.length; i += 3){
          const [x, y] = P(v[i], v[i + 1], v[i + 2]);
          d += (attr === 'points' ? ' ' : i % 6 ? 'L' : 'M') + x.toFixed(2) + ',' + y.toFixed(2);     // a path: one line per pair of points
        }
        e.setAttribute(attr, d);
      },
      home(){ e.setAttribute(attr, o); },
    });
  }
  return out;
}
/** Show the room from another direction (null: as drawn).  A position given another model later follows. */
export function isoPose(st: IsoStage, view: View | null): void {
  st.view = view;
  const p = view && isoProj(view);
  for(const list of [st.geo, ...Object.values(st.spkGeo)]) for(const g of list){ if(p) g.pose(p); else g.home(); }
}
/** Draw the scene into `el` and tie each speaker to its name tag (tagFor).  destroy() undoes all of it. */
export function isoMount(el: HTMLElement, tagFor: (role: string) => HTMLElement): IsoStage {
  const room = isoScene();
  el.insertAdjacentHTML('afterbegin', `<svg class="iso" viewBox="0 0 1200 720" preserveAspectRatio="xMidYMid meet" aria-hidden="true">${room.svg}</svg>` +
                                      '<svg class="leads" aria-hidden="true"></svg>');
  const scene = el.querySelector<SVGSVGElement>('.iso')!, leads = el.querySelector<SVGSVGElement>('.leads')!;
  const world = scene.querySelector<SVGGElement>('.iso-world')!;
  // the room itself is indexed now, while the positions are still empty: each brings its own pieces (isoSetModel)
  const st: IsoStage = {el, scene, leads, spk: {}, kind: {}, ios: {}, top: {}, tags: {}, lines: {}, world, view: null, box: {}, body: {}, screen: {},
                        solids: room.solids, marks: room.marks, geo: isoIndex(world), spkGeo: {}, destroy: () => {}};
  for(const g of scene.querySelectorAll<SVGGElement>('.spk')){
    const role = g.dataset.role!, sl = SLOTS.find(x => x.role === role)!, tag = tagFor(role);
    st.spk[role] = g; st.tags[role] = tag;
    tag.classList.add('side-' + sl.side);
    tag.style.setProperty('--ax', (sl.ax / 12).toFixed(2) + '%');
    tag.style.setProperty('--ay', (sl.ay / 7.2).toFixed(2) + '%');
    tag.style.gridArea = role;
    const mk = (name: string, cls: string, r?: string): SVGElement => {
      const e = document.createElementNS(SVGNS, name) as SVGElement;
      if(cls) e.setAttribute('class', cls);
      if(r) e.setAttribute('r', r);
      leads.appendChild(e);
      return e;
    };
    st.lines[role] = {line: mk('path', 'lead'), ping: mk('circle', 'ping', '4'), dot: mk('circle', 'dot', '3'), knee: mk('circle', 'knee', '3.5')};
    isoSetModel(st, role, null);
  }
  const relayout = (): void => isoLayout(st);
  const ro = 'ResizeObserver' in window ? new ResizeObserver(relayout) : null;
  if(ro) ro.observe(el);
  const io = 'IntersectionObserver' in window
    ? new IntersectionObserver((es) => { for(const e of es) el.classList.toggle('offscreen', !e.isIntersecting); }) : null;
  if(io) io.observe(el);
  try{ LAND_MQ.addEventListener('change', relayout); }catch{ /* old Safari */ }
  window.addEventListener('resize', relayout);
  st.destroy = () => {
    if(ro) ro.disconnect();
    if(io) io.disconnect();
    try{ LAND_MQ.removeEventListener('change', relayout); }catch{ /* old Safari */ }
    window.removeEventListener('resize', relayout);
    scene.remove(); leads.remove();
    el.classList.remove('narrow', 'land', 'offscreen');
  };
  return st;
}
/** Put the model of `kind` at a position (null: the speaker); ios: a phone is an iPhone (else an Android one). */
export function isoSetModel(st: IsoStage, role: string, kind: string | null, ios = false): boolean {
  ios = ios && kind === 'phone';
  if(st.kind[role] === kind && st.ios[role] === ios && st.top[role] !== undefined) return false;
  const s = ISO_SPOTS[role], m = isoModel(s, kind, ios), [x, y] = isoP(s.a, s.b, s.h), at = `data-at="${s.a} ${s.b} ${s.h}"`;
  st.spk[role].innerHTML = `<ellipse class="halo" ${at} cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" rx="46" ry="23"/>` +
    `<g class="rings" ${at} transform="translate(${x.toFixed(1)} ${y.toFixed(1)}) scale(1 .5)"><circle r="48"/><circle r="48"/><circle r="48"/></g>` + m.svg +
    isoCode(role, s, m.top) + isoPlus(s, m.top);
  st.kind[role] = kind; st.ios[role] = ios; st.top[role] = m.top; st.box[role] = m.box; st.body[role] = m.body; st.screen[role] = m.screen;
  st.spkGeo[role] = isoIndex(st.spk[role]);
  if(st.view){ const p = isoProj(st.view); for(const g of st.spkGeo[role]) g.pose(p); }      // the camera is somewhere else just now
  return true;
}
// The channel code floating above a speaker (shown on narrow stages, where there are no leader lines).
// "+" hovering over an empty position in the room view: drop a device here.
function isoPlus(s: Spot, top: number): string {
  const [x, y] = isoP(s.a, s.b, top + 28);
  return `<g class="plus" data-at="${s.a} ${s.b} ${top + 28}" transform="translate(${x.toFixed(1)} ${y.toFixed(1)})"><circle r="12"/><path d="M-5 0H5M0 -5V5"/></g>`;
}
// Mark one position's leader: hot = playing / this device, empty = nothing connected, lv = level 0..1.
export function isoMark(st: IsoStage, role: string, hot: boolean, empty: boolean, lv: number): void {
  const L = st.lines[role];
  for(const e of [L.line, L.knee, L.ping]){ e.classList.toggle('hot', hot); e.classList.toggle('void', !!empty); }
  L.line.style.setProperty('--lv', String(lv || 0));
}
function isoCode(role: string, s: Spot, top: number): string {
  const text = roleCode(role), w = 22 + text.length * 15.5;
  const [x, y] = isoP(s.a, s.b, top + 30);
  return `<g class="spk-code" data-at="${s.a} ${s.b} ${top + 30}" transform="translate(${x.toFixed(1)} ${y.toFixed(1)})"><rect x="${(-w / 2).toFixed(1)}" y="-19" width="${w.toFixed(1)}" height="34" rx="17"/><text y="7">${text}</text></g>`;
}
const LAND_MQ = window.matchMedia('(orientation: landscape) and (max-height: 520px)');
export function isoLayout(st: IsoStage): void {
  const land = LAND_MQ.matches, narrow = land || st.el.clientWidth < 600;
  st.el.classList.toggle('land', land);
  if(st.el.classList.contains('narrow') !== narrow){
    st.el.classList.toggle('narrow', narrow);
    st.scene.setAttribute('viewBox', narrow ? '175 6 850 680' : '0 0 1200 720');
  }
  isoLeads(st);
}
// Leader lines: from the top of each speaker to the near end of its tag's underline.
export function isoLeads(st: IsoStage | null): void {
  if(!st) return;
  const sr = st.el.getBoundingClientRect();
  if(!sr.width || !sr.height) return;
  const m = st.scene.getScreenCTM();
  if(!m) return;
  st.leads.setAttribute('viewBox', `0 0 ${sr.width.toFixed(1)} ${sr.height.toFixed(1)}`);
  if(st.el.classList.contains('narrow')) return;      // narrow: codes on the speakers instead of lines
  // (always for the drawing's own view: while the camera is elsewhere the lines and the tags are hidden)
  for(const role in st.lines){
    const tag = st.tags[role], s = ISO_SPOTS[role];
    const q = new DOMPoint(...isoP(s.a, s.b, (st.top[role] || 0) + 7)).matrixTransform(m);
    const sx = q.x - sr.left, sy = q.y - sr.top;
    // speaker -> elbow at the near end of the tag -> along the tag as its underline
    const r = tag.getBoundingClientRect(), left = r.left - sr.left, right = r.right - sr.left, by = r.bottom - sr.top;
    const near = left + r.width / 2 > sx ? left : right, far = near === left ? right : left;
    const {line, dot, ping, knee} = st.lines[role];
    line.setAttribute('d', `M${sx.toFixed(1)} ${sy.toFixed(1)}L${near.toFixed(1)} ${by.toFixed(1)}L${far.toFixed(1)} ${by.toFixed(1)}`);
    for(const c of [dot, ping]){ c.setAttribute('cx', sx.toFixed(1)); c.setAttribute('cy', sy.toFixed(1)); }
    knee.setAttribute('cx', near.toFixed(1)); knee.setAttribute('cy', by.toFixed(1));
  }
}
