// A water surface for the lyrics stage, drawn by the GPU.
//
// The surface is a height field: rings travelling outward from a point just beyond each end of the screen
// (left and right on a wide screen, top and bottom on a tall one), a faint ruffle all over, and the drops a
// beat lets fall.  Each pixel takes the slope of that field as its normal and is lit like water: the floor
// colours seen through it are bent by the slope (refraction), slopes facing the light are brighter and those
// facing away darker, and the light's reflection gives thin glints on the crests.
//
// Cost on the page's main thread, which this device's audio callback shares: one draw call 30 times a second.
// The picture is drawn at about 40 % of the screen's resolution and scaled up (water is soft, so it does not
// show); phases and drop ages are worked out here, so the GPU never sees a large time value.
import type { Palette } from './lyrics';

const VERT = `attribute vec2 a; varying vec2 v; void main(){ v = a * .5 + .5; gl_Position = vec4(a, 0., 1.); }`;

const FRAG = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying vec2 v;
uniform vec2 uSize;        // the surface in units of its shorter side (one of them is 1)
uniform float uTall;       // 1: rings come from the top and bottom
uniform vec4 uPh;          // phases: rings, ruffle a, ruffle b, the rings' slow swell
uniform float uAmp;        // the rings' height
uniform vec4 uDrop[8];     // x, y, age (s), strength
uniform vec3 uC1, uC2, uC3;
uniform float uSeed;

const float K = 46.;       // rings: wave number (wavelength ~ 0.14)
const float KD = 58.;      // drops

float h(vec2 p){
  float L = uTall > .5 ? uSize.y : uSize.x;
  vec2 q = uTall > .5 ? p.yx : p;                    // along the long side
  vec2 sa = vec2(-.12, .5 * (uTall > .5 ? uSize.x : uSize.y));
  vec2 sb = vec2(L + .12, sa.y);
  float swell = .8 + .2 * sin(uPh.w);
  float ra = length(q - sa), rb = length(q - sb);
  // a sharper crest than a sine, dying out with distance
  float wa = sin(ra * K - uPh.x); wa = wa + .28 * sin(2. * (ra * K - uPh.x) + .6);
  float wb = sin(rb * K - uPh.x * .93 + 1.7); wb = wb + .28 * sin(2. * (rb * K - uPh.x * .93 + 1.7) + .6);
  float H = uAmp * swell * (wa * exp(-ra * 2.6) + wb * exp(-rb * 2.6));
  // a light ruffle everywhere, so the still middle is not a flat sheet
  H += .05 * sin(dot(p, vec2(11.3, 6.1)) + uPh.y) + .04 * sin(dot(p, vec2(-5.2, 13.7)) + uPh.z)
     + .02 * sin(dot(p, vec2(21., -9.)) - uPh.y * 1.7);
  for(int i = 0; i < 8; i++){
    vec4 d = uDrop[i];
    if(d.w <= 0.) continue;
    float r = length(p - d.xy);
    float x = r - .13 * d.z - .02;                  // the ring's front moves out at 0.13 per second
    float pk = exp(-x * x / .006) * exp(-d.z * .8) * smoothstep(0., .08, r) / (1. + 2.5 * r);
    H += d.w * .9 * pk * sin(x * KD);
  }
  return H;
}

float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233)) + uSeed) * 43758.5453); }

vec3 floorAt(vec2 p){
  // the colours under the water: dark at one end, light at the other, as across the reference stage
  float L = uTall > .5 ? uSize.y : uSize.x;
  float s = uTall > .5 ? 1. - p.y / L : p.x / L;
  vec3 dark = mix(uC3, uC1, .45), mid = uC1, light = mix(uC1, uC2, .55) * 1.08;
  vec3 c = s < .5 ? mix(dark, mid, smoothstep(0., .5, s)) : mix(mid, light, smoothstep(.5, 1., s));
  return c;
}

void main(){
  vec2 p = v * uSize;
  float e = .0045;
  float h0 = h(p);
  float hx = h(p + vec2(e, 0.)) - h0, hy = h(p + vec2(0., e)) - h0;
  vec3 n = normalize(vec3(-hx / e * .0075, -hy / e * .0075, 1.));
  vec3 c = floorAt(p + n.xy * .09);                  // refraction
  vec3 Ld = normalize(vec3(-.55, .6, .6));
  float lit = dot(n, Ld) - Ld.z;                      // relative to a flat surface
  c *= 1. + lit * 1.5;
  c = mix(c, c * c * 1.4, clamp(-lit * 2., 0., .45)); // deeper, richer colour in the troughs
  vec3 Hh = normalize(Ld + vec3(0., 0., 1.));
  float sp = pow(max(dot(n, Hh), 0.), 70.);
  c += vec3(1., .96, .9) * sp * .3;
  float fres = pow(1. - n.z, 2.) * 6.;
  c += mix(uC2, vec3(1.), .5) * fres * .15;           // the sky's sheen on the steep sides
  c += (hash(v * 997.) - .5) / 128.;                  // dither: no banding in the gradients
  gl_FragColor = vec4(c, 1.);
}`;

function rgbOf(css: string): [number, number, number] {
  const c = document.createElement('canvas'); c.width = c.height = 1;
  const g = c.getContext('2d', {willReadFrequently: true});
  if(!g) return [.3, .4, .6];
  g.fillStyle = '#000'; g.fillStyle = css; g.fillRect(0, 0, 1, 1);
  const d = g.getImageData(0, 0, 1, 1).data;
  // the shader mixes in linear-ish space; plain sRGB values look right here and keep it simple
  return [d[0] / 255, d[1] / 255, d[2] / 255];
}

export interface Water {
  setPalette(p: Palette): void;
  /** A drop falls near one end: `s` 0..1. */
  drop(s: number): void;
  setStill(still: boolean): void;
  destroy(): void;
}

const SCALE = 0.4, MAX_W = 760, FRAME_MS = 1000 / 30;

/** Starts the water on `canvas`; null when the browser has no WebGL (the stage then shows its CSS rings). */
export function startWater(canvas: HTMLCanvasElement, pal: Palette, still: boolean, onLost: () => void): Water | null {
  const gl = canvas.getContext('webgl', {alpha: false, antialias: false, depth: false, stencil: false,
                                         premultipliedAlpha: false, preserveDrawingBuffer: false, powerPreference: 'low-power'});
  if(!gl) return null;
  const sh = (type: number, src: string): WebGLShader | null => {
    const s = gl.createShader(type)!;
    gl.shaderSource(s, src); gl.compileShader(s);
    if(!gl.getShaderParameter(s, gl.COMPILE_STATUS)){ console.warn('water shader:', gl.getShaderInfoLog(s)); return null; }
    return s;
  };
  const vs = sh(gl.VERTEX_SHADER, VERT), fs = sh(gl.FRAGMENT_SHADER, FRAG);
  if(!vs || !fs) return null;
  const prog = gl.createProgram()!;
  gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog);
  if(!gl.getProgramParameter(prog, gl.LINK_STATUS)){ console.warn('water program:', gl.getProgramInfoLog(prog)); return null; }
  gl.useProgram(prog);
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, 'a');
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  const U = (n: string): WebGLUniformLocation | null => gl.getUniformLocation(prog, n);
  const uSize = U('uSize'), uTall = U('uTall'), uPh = U('uPh'), uAmp = U('uAmp'), uDrop = U('uDrop[0]');
  const uC = [U('uC1'), U('uC2'), U('uC3')], uSeed = U('uSeed');

  const TAU = Math.PI * 2;
  let raf = 0, last = 0, stillNow = still, dead = false;
  let size = [1, 1], tall = false;
  // the colours glide to a new palette over about a second
  let cur = [rgbOf(pal.c1), rgbOf(pal.c2), rgbOf(pal.c3)], target = cur.map(c => c.slice() as [number, number, number]);
  const ph = [0, 0, 0, 0], RATES = [2.4, 0.9, 0.7, 0.33];
  const drops: {x: number; y: number; age: number; s: number}[] = [];
  const dropArr = new Float32Array(32);
  let side = 0;

  const resize = (): boolean => {
    const w = canvas.clientWidth, hgt = canvas.clientHeight;
    if(!w || !hgt) return false;
    const k = Math.min(SCALE * Math.min(window.devicePixelRatio || 1, 2), MAX_W / Math.max(w, hgt));
    const W = Math.max(2, Math.round(w * k)), Hh = Math.max(2, Math.round(hgt * k));
    if(canvas.width !== W || canvas.height !== Hh){ canvas.width = W; canvas.height = Hh; }
    const m = Math.min(w, hgt);
    size = [w / m, hgt / m]; tall = hgt > w * 1.05;
    return true;
  };

  const draw = (dt: number): void => {
    if(!resize()) return;
    for(let i = 0; i < 4; i++) ph[i] = (ph[i] + RATES[i] * dt) % TAU;
    const g = Math.min(1, dt * 2.5);
    for(let k = 0; k < 3; k++) for(let j = 0; j < 3; j++) cur[k][j] += (target[k][j] - cur[k][j]) * g;
    for(let i = drops.length - 1; i >= 0; i--){ drops[i].age += dt; if(drops[i].age > 5) drops.splice(i, 1); }
    dropArr.fill(0);
    drops.forEach((d, i) => { dropArr.set([d.x, d.y, d.age, d.s], i * 4); });
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.uniform2f(uSize, size[0], size[1]);
    gl.uniform1f(uTall, tall ? 1 : 0);
    gl.uniform4f(uPh, ph[0], ph[1], ph[2], ph[3]);
    gl.uniform1f(uAmp, 1);
    gl.uniform4fv(uDrop, dropArr);
    uC.forEach((u, k) => gl.uniform3f(u, cur[k][0], cur[k][1], cur[k][2]));
    gl.uniform1f(uSeed, (ph[1] * 7.3) % 10);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };

  const frame = (now: number): void => {
    raf = 0;
    if(dead || stillNow) return;
    raf = requestAnimationFrame(frame);
    if(document.hidden) return;
    if(last && now - last < FRAME_MS - 2) return;
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
    last = now;
    draw(dt);
  };
  const kick = (): void => {
    if(dead) return;
    if(stillNow){ draw(0); return; }
    if(!raf){ last = 0; raf = requestAnimationFrame(frame); }
  };
  const lost = (e: Event): void => { e.preventDefault(); dead = true; cancelAnimationFrame(raf); onLost(); };
  canvas.addEventListener('webglcontextlost', lost);
  const ro = new ResizeObserver(() => { if(stillNow) draw(0); });
  ro.observe(canvas);
  ph[0] = 1.3; ph[1] = 0.4; ph[2] = 2.2;
  kick();

  return {
    setPalette(p) { target = [rgbOf(p.c1), rgbOf(p.c2), rgbOf(p.c3)]; if(stillNow){ cur = target.map(c => c.slice() as [number, number, number]); draw(0); } },
    drop(s) {
      if(dead || stillNow) return;
      // alternate ends, somewhere in the band of rings there, never under the middle of the lyrics
      const L = tall ? size[1] : size[0], across = tall ? size[0] : size[1];
      side ^= 1;
      const along = side ? 0.08 + Math.random() * 0.28 : L - 0.08 - Math.random() * 0.28;
      const off = across * (0.15 + Math.random() * 0.7);
      const x = tall ? off : along, y = tall ? along : off;
      if(drops.length >= 8) drops.shift();
      drops.push({x, y, age: 0, s: Math.max(0, Math.min(1, s))});
    },
    setStill(v) { stillNow = v; if(v){ cancelAnimationFrame(raf); raf = 0; draw(0); } else kick(); },
    destroy() { dead = true; cancelAnimationFrame(raf); ro.disconnect(); canvas.removeEventListener('webglcontextlost', lost);
                gl.getExtension('WEBGL_lose_context')?.loseContext(); },
  };
}
