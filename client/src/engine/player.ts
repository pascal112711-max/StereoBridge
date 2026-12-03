// The playback core: the received PCM, the PC's timeline, the playheads and the output protection.
//
// Pure computation with no DOM and no Web Audio objects, so the very same code runs in two places:
//  - in the page, called by a ScriptProcessorNode (the only audio path a plain-http page on the LAN gets);
//  - in an AudioWorklet (the browser's own audio thread; https pages), where nothing the page does can delay
//    it and where every 128-frame call knows its exact time on the audio clock.
// Whoever drives it says, for each output buffer, at what PC time (server clock, ms) its first sample will
// leave the speaker; the core plays the frames that belong to that moment.
import { CAPACITY, RATE } from './audio';
import type { Channel } from './roles';

export interface Voice {               // one per channel this device plays
  ch: Channel; ring: Float32Array; head: number | null; buf: Float32Array | null;
  glide?: boolean; corr?: number; last?: number; gone?: boolean;
}

// Playhead control.  A head more than JUMP_FRAMES off (a stall, a new clock offset) jumps to the target once
// (the seam is faded); a smaller error is closed by playing up to MAX_SPEED faster or slower, so the waveform
// stays continuous.  An automatic buffer reduction ("glide") is followed at MAX_SPEED without a jump.
const JUMP_FRAMES = 480, GLIDE_JUMP_FRAMES = 9600, MAX_SPEED = 0.002, CORRECT_S = 1.0;

function clamp(v: number, lo: number, hi: number): number { return Math.max(lo, Math.min(hi, v)); }

export class Player {
  readonly rings = [new Float32Array(CAPACITY), new Float32Array(CAPACITY)];
  readonly ids = new Uint32Array(CAPACITY);          // frame f is stored at f % CAPACITY with id f + 1
  voices: Voice[] = [];
  anchorFrame: number | null = null;                 // the PC's timeline: frame anchorFrame was captured at anchorMs
  anchorMs: number | null = null;
  latestFrame = 0;
  skewRun = 0;
  packets = 0;
  glitches = 0;                                      // output buffers in which audio that should be there was missing
  peak = 0;                                          // loudest sample since the owner last reset it
  playing = false;
  limGain = 1;
  // settings pushed by the page
  delayMs = 450;
  trims: Record<string, number> = {};
  swap = false;
  ceil = 0.97;

  setChannels(chs: Channel[]): void {
    this.rings[0].fill(0); this.rings[1].fill(0); this.ids.fill(0);
    this.voices = chs.map((ch, i) => ({ch, ring: this.rings[i], head: null, buf: null}));
    this.latestFrame = 0;
  }

  /** The PC's frame counter and clock are re-learned (after every (re)connect). */
  resetClock(): void {
    this.anchorFrame = this.anchorMs = null; this.skewRun = 0; this.latestFrame = 0;
    this.voices.forEach(v => { v.head = null; });
    this.playing = false;
  }

  /** Make these channels' playheads jump to their target on the next buffer (a deliberate timing change). */
  jump(chs?: string[]): void { this.voices.forEach(v => { if(!chs || chs.includes(v.ch)) v.head = null; }); }
  glide(): void { this.voices.forEach(v => { v.glide = true; }); }

  /** One websocket packet: u32 first frame | f64 PC time of that frame (ms) | int16 PCM (interleaved for pairs). */
  receive(buffer: ArrayBuffer): boolean {
    const nch = this.voices.length === 2 ? 2 : 1;
    if(buffer.byteLength < 12 + 2 * nch) return false;
    const v = new DataView(buffer);
    const first = v.getUint32(0, true);
    const firstMs = v.getFloat64(4, true);
    const count = Math.floor((buffer.byteLength - 12) / (2 * nch));
    if(this.anchorFrame === null || this.anchorMs === null){ this.anchorFrame = first; this.anchorMs = firstMs; }
    else {
      const predicted = this.anchorMs + (first - this.anchorFrame) * 1000 / RATE;
      const error = firstMs - predicted;
      if(Math.abs(error) < 100){ this.anchorMs += error * 0.004; this.skewRun = 0; }   // slowly track the PC's audio clock
      else if(++this.skewRun >= 25){      // the PC's clock jumped (sleep/resume, long stall): learn the new timeline
        this.anchorFrame = first; this.anchorMs = firstMs; this.skewRun = 0;
        this.jump();
      }
    }
    const pcm = new Int16Array(buffer, 12, count * nch);
    const {rings, ids} = this;
    for(let i = 0; i < count; i++){
      const f = first + i, at = f % CAPACITY;
      for(let c = 0; c < nch; c++) rings[c][at] = pcm[i * nch + c] / 32768;
      ids[at] = (f + 1) >>> 0;
    }
    if(first + count > this.latestFrame) this.latestFrame = first + count;
    this.packets++;
    return true;
  }

  // 4-point Catmull-Rom interpolation: phones often run at 44.1 kHz and the playhead is fractional.  (The
  // fourth point used to be read one frame too early, so the curve flattened between the last two points.)
  sampleAt(arr: Float32Array, frame: number): number | null {
    const ids = this.ids;
    const i = Math.floor(frame);
    if(i < 0) return null;
    const at = i % CAPACITY;
    if(ids[at] !== ((i + 1) >>> 0)) return null;
    const at2 = (i + 1) % CAPACITY;
    if(ids[at2] !== ((i + 2) >>> 0)) return arr[at];
    const t = frame - i, y1 = arr[at], y2 = arr[at2];
    if(t === 0) return y1;
    const at0 = (i + CAPACITY - 1) % CAPACITY, at3 = (i + 3) % CAPACITY;
    const y0 = (i >= 1 && ids[at0] === (i >>> 0)) ? arr[at0] : y1;
    const y3 = ids[at3] === ((i + 4) >>> 0) ? arr[at3] : y2;
    const c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
    return ((c3 * t + c2) * t + c1) * t + y1;
  }

  /** Fill one output buffer.  heardMs: PC time (ms) at which its first sample leaves the speaker; null while the
   *  clock is not known yet (silence).  Returns true when audio that should have been there was missing. */
  render(o0: Float32Array, o1: Float32Array, outRate: number, heardMs: number | null): boolean {
    o0.fill(0); o1.fill(0);
    this.playing = false;
    const anchorFrame = this.anchorFrame, anchorMs = this.anchorMs;
    if(heardMs === null || anchorFrame === null || anchorMs === null || !this.voices.length) return false;
    const n = o0.length, step = RATE / outRate;
    let missingAny = false, allLive = true, enough = true, pk = 0;
    for(const v of this.voices){
      if(!v.buf || v.buf.length !== n) v.buf = new Float32Array(n);
      const targetDelay = Math.max(60, this.delayMs + (this.trims[v.ch] || 0));   // each channel has its own offset
      const desired = anchorFrame + (heardMs - targetDelay - anchorMs) * RATE / 1000;
      let seam = false, speed = 1;
      const err = v.head === null ? Infinity : desired - v.head, ae = Math.abs(err);
      if(ae > (v.glide ? GLIDE_JUMP_FRAMES : JUMP_FRAMES)){ v.head = desired; v.glide = false; seam = true; }
      else{
        if(v.glide && ae < 48) v.glide = false;
        speed = 1 + clamp(err / (CORRECT_S * RATE), -MAX_SPEED, MAX_SPEED);   // the same in 128- and 8192-frame buffers
      }
      const head: number = v.head!, st = step * speed;
      const live = head >= anchorFrame;
      let missing = 0, corr = v.corr || 0, last = v.last || 0, gone = !!v.gone;
      const b = v.buf;
      for(let i = 0; i < n; i++){
        const pos = head + i * st;
        const s = this.sampleAt(v.ring, pos);
        const miss = s === null;
        if(miss && pos >= anchorFrame) missing++;
        const val = miss ? 0 : s;
        // De-click: at a seam (data gap starts or ends, playhead jumped) the step between the last sample
        // played and the new one decays over a few ms instead of being played as a click.
        if(miss !== gone || seam){ corr = last - val; gone = miss; seam = false; }
        const out = val + corr;
        corr *= 0.992;
        if(corr < 1e-7 && corr > -1e-7) corr = 0;
        b[i] = out; last = out;
        if(!miss){ const a = val < 0 ? -val : val; if(a > pk) pk = a; }
      }
      v.corr = corr; v.last = last; v.gone = gone;
      v.head = head + n * st;
      if(missing > 0) missingAny = true;
      if(!live) allLive = false;
      if(missing >= n / 2) enough = false;
    }
    if(this.voices.length === 1){ o0.set(this.voices[0].buf!); o1.set(this.voices[0].buf!); }
    else {                                   // stereo pair: the first channel on the left speaker, the second on the right
      const a = this.swap ? 1 : 0;
      o0.set(this.voices[a].buf!); o1.set(this.voices[1 - a].buf!);
    }
    this.protect(o0, o1, this.ceil, outRate);
    if(pk > this.peak) this.peak = pk;
    if(missingAny) this.glitches++;
    this.playing = allLive && enough;
    return missingAny;
  }

  /** How much audio is buffered ahead of the playhead (ms), or null. */
  ahead(): number | null {
    const v = this.voices[0];
    return v && v.head !== null ? Math.round((this.latestFrame - v.head) / RATE * 1000) : null;
  }

  // ---- output protection ----
  // The output must never reach full scale.  The playhead's cubic interpolation (44.1 kHz phones, sync
  // corrections) can overshoot loud passages past +-1, and the phone then flat-tops them: crackle.  With
  // speaker protection on (phones / tablets) peaks are held lower as well, so a small speaker and its
  // amplifier are not overdriven at high volume.  Part of the render (no extra node, no extra latency).
  protect(o0: Float32Array, o1: Float32Array, ceil: number, rate: number): void {
    const n = o0.length;
    let pk = 0;
    for(let i = 0; i < n; i++){
      const a = o0[i] < 0 ? -o0[i] : o0[i], b = o1[i] < 0 ? -o1[i] : o1[i];
      if(a > pk) pk = a;
      if(b > pk) pk = b;
    }
    const need = pk > ceil ? ceil / pk : 1, g0 = this.limGain;
    const g1 = need < g0 ? need : Math.min(1, g0 + (need - g0) * (1 - Math.exp(-n / (0.3 * rate))));   // release ~0.3 s
    if(g0 !== 1 || g1 !== 1){
      // the whole block is known: reach the lower gain just before the first sample that would be too loud
      let reach = n;
      if(g1 < g0){
        for(let i = 0; i < n; i++){
          const a = Math.max(o0[i] < 0 ? -o0[i] : o0[i], o1[i] < 0 ? -o1[i] : o1[i]);
          if(a * g0 > ceil){ reach = Math.min(n, Math.max(Math.min(24, n), i)); break; }
        }
      }
      for(let i = 0; i < n; i++){
        const g = i < reach ? g0 + (g1 - g0) * (i + 1) / reach : g1;
        o0[i] *= g; o1[i] *= g;
      }
    }
    this.limGain = g1;
    // soft knee: what is left above 90 % of the ceiling bends smoothly towards it instead of clipping
    const k = ceil * 0.9, room = ceil - k;
    for(const o of [o0, o1]){
      for(let i = 0; i < n; i++){
        const x = o[i], a = x < 0 ? -x : x;
        if(a > k){ const y = k + room * Math.tanh((a - k) / room); o[i] = x < 0 ? -y : y; }
      }
    }
  }
}
