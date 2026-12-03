// The player engine: receives 20 ms PCM packets over the websocket, keeps a clock in step with the PC,
// and plays from a shared ring buffer so every device sounds at the same moment.
//
// It deliberately lives outside React, and the interface is only told what changed (store.patch), about once
// a second while playing.  The audio itself is rendered by the shared playback core (player.ts):
//  - on https pages on the browser's audio thread (AudioWorkletNode + player.worklet.ts): it cannot be delayed
//    by the page and knows the exact audio-clock time of every block;
//  - on plain http (the LAN page without a certificate) by a ScriptProcessorNode on the page's main thread,
//    the only audio path such a page gets.
import { APP_VERSION } from '../version';
import { prefs } from '../prefs';
import { tr, srv, onLang } from '../i18n';
import { BUFFER_SIZE, IS_DESKTOP_APP, IS_IOS, IS_MOBILE, OUT_MODE, deviceKind, deviceName } from '../platform';
import { PAIRS, RATE, ROLES, channelsFor, isPair, isRear, isRole, pairOf, roleLabel, roleName, roleShort,
         type Channel, type Role } from './roles';
import { appStore, patch, type CtlState, type FxLevel, type FxPref, type JoinItem, type NowPlaying, type Source,
         type Status } from './store';
import { Player } from './player';
import type { ToWorklet, WorkletStats } from './player.worklet';
import workletUrl from './player.worklet.ts?worker&url';

const PAGE_VER = APP_VERSION;

// ---- state ----
type Phase = 'idle' | 'connecting' | 'reconnecting' | 'live';
type AudioEvent = AudioProcessingEvent;
type Engine = 'script' | 'worklet';

const player = new Player();             // the ScriptProcessor path renders with this one; the worklet has its own
let engineMode: Engine = 'script', wnode: AudioWorkletNode | null = null, wstats: WorkletStats | null = null, wstatsAt = 0;
let clockTimer: ReturnType<typeof setInterval> | null = null, httpsPort = 0;
let capSink: ((m: {l: Float32Array; r: Float32Array; ctxTime: number; heads: (number | null)[]}) => void) | null = null;
let socket: WebSocket | null = null, ctx: AudioContext | null = null, node: ScriptProcessorNode | null = null;
let wakeLock: WakeLockSentinel | null = null;
let running = false, phase: Phase = 'idle', session: {role: Role} | null = null, everConnected = false;
let offsetMs: number | null = null, latestFrame = 0;
let syncId = 0, bestRtt = Infinity; const syncPending = new Map<number, number>();
let packets = 0, glitches = 0, lastGlitchAt = 0, lastPacketAt = 0;
let hello = false, playing = false, peak = 0, level = 0, retries = 0;
let delayMs = 450, swapLR = false, autoBuf = true, bassRedirect = true, source: Source | null = null, lastLabel = '', lastCode = 'idle';
const trims: Record<Channel, number> = {FL: 0, FR: 0, SL: 0, SR: 0, FC: 0, LFE: 0};
let trimShown = 0;
let syncTimer: ReturnType<typeof setInterval> | null = null, statsTimer: ReturnType<typeof setInterval> | null = null;
let retryTimer: ReturnType<typeof setTimeout> | null = null, rafId = 0;
let endMsg: {cls: Status['cls']; label: string; hint: string} | null = null, ctl: CtlState | null = null;
let latMs: number | null = null;   // smoothed time from "buffer filled" to "sound leaves the speaker" (ms)
let hpfOn = false, hpfNode: BiquadFilterNode | null = null, silentEl: HTMLAudioElement | null = null;
let resumeTimer: ReturnType<typeof setTimeout> | 0 = 0, meterTick = 0;
let duplicates: string[] = [], serverVersion: string | null = null;
const ctlLevel: Record<Channel, number> = {FL: 0, FR: 0, SL: 0, SR: 0, FC: 0, LFE: 0};
let selRole: Role = 'FL';          // the role chosen in the picker (a running session keeps its own)
let serverAddr: string | null = null;   // desktop client: "127.0.0.1:8765"; a browser uses the page's own host
let meterEl: HTMLElement | null = null;
let toastSeq = 0;

function idleHint(): string {
  return tr('选好角色后点击开始。请保持本页在前台，并把设备的自动锁屏时间调长。',
            'Choose a role and tap Start. Keep this page in the foreground and set a long auto-lock time on the device.');
}

// ---- helpers ----
function clamp(v: number, lo: number, hi: number): number { return Math.max(lo, Math.min(hi, v)); }
export function fmtTrim(v: number): string { return (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v) + ' ms'; }
// (the old page kept using a stopped session's role here, so the caption did not follow the picker after a stop)
function currentRole(): Role { return running && session ? session.role : selRole; }
export function hasLfe(src: Source | null | undefined): boolean { return !!src && (src.lfe === true || src.layout === '5.1' || src.layout === '7.1'); }
function audioCtor(): typeof AudioContext | undefined {
  return window.AudioContext || (window as unknown as {webkitAudioContext?: typeof AudioContext}).webkitAudioContext;
}

// ---- the playback core, wherever it runs ----
function toWorklet(m: ToWorklet, transfer?: Transferable[]): void {
  if(wnode) wnode.port.postMessage(m, transfer || []);
}
/** The settings the core plays with: delay, per-channel offsets, left/right swap, speaker ceiling. */
function pushCfg(): void {
  player.delayMs = delayMs; player.trims = {...trims}; player.swap = swapLR; player.ceil = speakerCeil();
  toWorklet({t: 'cfg', delayMs, trims: {...trims}, swap: swapLR, ceil: speakerCeil()});
}
function setChannels(chs: Channel[]): void { player.setChannels(chs); toWorklet({t: 'chs', chs}); }
/** Playheads jump to their target on the next buffer (all channels, or these). */
function jumpVoices(chs?: string[]): void { player.jump(chs); toWorklet({t: 'jump', chs}); }
function channelCount(): number { return session ? channelsFor(session.role).length : 0; }
function coreAhead(): number | null { return engineMode === 'worklet' ? (wstats ? wstats.ahead : null) : player.ahead(); }

function resetClock(): void {
  // latestFrame too: after the PC service restarts its frame counter starts again at 0, and a stale
  // (larger) value made the "buffer margin" read as 60000 ms on reconnected devices.
  offsetMs = null; latestFrame = 0;
  player.resetClock(); toWorklet({t: 'reset'});
  bestRtt = Infinity; syncPending.clear(); syncSamples = []; syncCount = 0; syncRef = null; hello = false; playing = false;
}
function resetAll(): void {
  setChannels(session ? channelsFor(session.role) : []);
  latestFrame = 0; player.glitches = 0; wstats = null;
  packets = glitches = 0; lastGlitchAt = lastPacketAt = 0; peak = level = 0; retries = 0;
  latMs = null; duplicates = [];
  endMsg = null; resetClock();
}

// When will the buffer being filled right now actually be heard?  Every phone/tablet has its own output
// path (Android audio stack, Bluetooth headphones: 100-300 ms).  Aiming the playhead at the moment the
// sound leaves the speaker lines devices up automatically, before any microphone calibration.
//
// The answer is expressed on the audio clock plus a smoothed map from the AudioContext's clock to
// performance.now().  It used to be "performance.now() + smoothed latency", which carried the callback's own
// timing jitter straight into the target: this callback runs on the page's main thread and is often several
// ms early or late, so the playhead was corrected on every block - an audible tick at every block boundary
// (a steady "tick-tick-tick") on the devices with the most jitter.
//
// The audio clock is NOT e.playbackTime as such: Chrome computes it from the context's frame counter when the
// event is dispatched, and that counter moves in the audio device's bursts - it jitters by +-10 ms and more
// (a whole device burst on phones).  Each callback does consume exactly one buffer, though, so the clock is
// that count, steered gently towards playbackTime; it only follows playbackTime at once after a real gap
// (an underrun or a suspended context: the jump is then most of a buffer or more).
let ctxMap: number | null = null, ctxMapMiss = 0, ctxMapN = 0;   // performance.now() time at which context time 0 is heard
let playClock: number | null = null;                // smoothed context time (s) at which this buffer is played
function playTime(e: AudioEvent): number {
  const step = e.outputBuffer.length / e.outputBuffer.sampleRate, measured = e.playbackTime;
  if(playClock === null || Math.abs(measured - (playClock + step)) > 0.8 * step) playClock = measured;
  else{ playClock += step; playClock += (measured - playClock) * 0.02; }
  return playClock;
}
// getOutputTimestamp() is the exact answer, and it is followed even when the device's real output latency
// changes (Bluetooth, a phone growing its output buffer): that is what keeps the device in sync.  Only an
// absurd reading (heard more than TS_MAX_MS after now, before now, or a stale timestamp) is ignored; if
// nothing but absurd readings come, the timestamp is switched off for this context and the device falls back
// to currentTime + the reported output latency.  (A 1 s limit once took a phone whose latency really was
// just over 1 s for broken, and moved it by almost a second.)
const TS_MAX_MS = 3000;
let tsBad = 0, tsOff = false;
const clockDiag = {ts: -1, fb: -1, tsage: -1, tslag: -1};     // ms, sent with the stats (diagnosis)
/** Update the smoothed map from the audio clock to performance.now() (when a sample is heard). */
function updateCtxMap(): void {
  if(!ctx) return;
  let m: number | null = null;
  try{
    const c = ctx, now = performance.now(), t = c.currentTime * 1000;
    const fbLat = (c.outputLatency || c.baseLatency || 0) * 1000;
    clockDiag.fb = Math.round(fbLat);
    if(c.getOutputTimestamp && !tsOff){
      const ts = c.getOutputTimestamp();
      if(ts && ts.performanceTime! > 0 && ts.contextTime! > 0){
        const tm = ts.performanceTime! - ts.contextTime! * 1000, lat = tm + t - now, age = now - ts.performanceTime!;
        clockDiag.ts = Math.round(lat); clockDiag.tsage = Math.round(age); clockDiag.tslag = Math.round(t - ts.contextTime! * 1000);
        if(lat > -20 && lat < TS_MAX_MS && age < 500){ m = tm; tsBad = 0; }
        else if(++tsBad >= 20) distrustTimestamps();
      }
    }
    if(m === null) m = now - t + fbLat;
  }catch{ m = null; }
  if(m !== null && isFinite(m)){
    // first, or the output path really changed (e.g. Bluetooth): start again
    if(ctxMap === null || (Math.abs(m - ctxMap) > 80 && ++ctxMapMiss >= 8)){ ctxMap = m; ctxMapMiss = 0; ctxMapN = 1; }
    // the first 50 readings are averaged (settled within seconds), then a slow average follows drift
    else if(Math.abs(m - ctxMap) <= 80){ ctxMapMiss = 0; ctxMap += (m - ctxMap) * Math.max(0.02, 1 / ++ctxMapN); }
  }
}
function distrustTimestamps(): void {
  tsOff = true; tsBad = 0;
  ctxMap = null; ctxMapMiss = 0; ctxMapN = 0;
  player.jump();
  if(engineMode === 'worklet') toWorklet({t: 'jump'});
}
function heardAt(e: AudioEvent): number | null {
  if(!ctx || typeof e.playbackTime !== 'number') return null;
  updateCtxMap();
  return ctxMap === null ? null : ctxMap + playTime(e) * 1000;
}
// The worklet's clock: every 100 ms it is told the PC time at which context time 0 is heard (the map above
// plus the clock offset to the PC); it adds its own exact currentTime.
function clockTick(): void {
  if(!ctx || engineMode !== 'worklet') return;
  updateCtxMap();
  const k = hello && offsetMs !== null && ctxMap !== null ? ctxMap + offsetMs : null;
  toWorklet({t: 'clock', k});
  pushCfg();
  if(ctxMap !== null) audibleDelay(ctxMap + ctx.currentTime * 1000);
}
function audibleDelay(heard: number | null): number {
  if(heard === null) return latMs === null ? 0 : latMs;
  const ms = clamp(heard - performance.now(), 0, 3000);
  latMs = latMs === null ? ms : latMs + (ms - latMs) * 0.05;   // for the display and the stats only
  return latMs;
}

// Output underruns: this callback runs on the page's main thread, so a long stall (animations, layout,
// garbage collection) makes it late and the sound card plays a gap (a click / crackle).  A late callback
// shows as playbackTime jumping by more than one buffer.  Several within 20 s: use a bigger buffer.
let lastPbt: number | null = null, underruns: number[] = [], outGrowAt = -Infinity, outUnderruns = 0;
function outBufSize(): number {
  const saved = Number(prefs.get('outbuf', '0')) || 0;
  return [2048, 4096, 8192].includes(saved) ? Math.max(BUFFER_SIZE, Math.min(saved, delayMs >= 400 ? 8192 : 4096)) : BUFFER_SIZE;
}
// Counted apart from `glitches` (missing network data, which the PC answers with a bigger shared buffer):
// a late callback is this device's own problem and only its own output buffer can absorb it.
function noteUnderrun(): void {
  const now = performance.now();
  outUnderruns++;
  underruns = underruns.filter(t => now - t < 20000); underruns.push(now);
  if(underruns.length >= 3 && now - outGrowAt > 15000) setTimeout(growOutput, 0);
}
function growOutput(): void {
  if(!ctx || !node || !running) return;
  const next = node.bufferSize * 2;
  if(next > (delayMs >= 400 ? 8192 : 4096)) return;
  const old = node;
  node = ctx.createScriptProcessor(next, 0, 2);
  node.onaudioprocess = audioHandler;
  old.onaudioprocess = null;
  try{ old.disconnect(); }catch{ /* already disconnected */ }
  connectOutput();
  // the playheads and the smoothed output latency carry on: the new node's first callbacks re-aim them
  // gently instead of a restart (which would briefly put this device out of step with the others)
  lastPbt = null; playClock = null; underruns = []; outGrowAt = performance.now();
  prefs.set('outbuf', String(next));                 // remembered: this device starts with it next time
  if(fxPref === 'auto' && fxAuto === 'full'){ fxAuto = 'lite'; applyFx(); }
}

// ---- output protection (Player.protect, inside the render) ----
let ceilPct = 100;
// "Speaker maximum" (30-100 %): the loudest this device's speaker plays cleanly, set by its user with the
// test sound.  100 % = just under full scale; phones and tablets start at 72 % (about -3 dB).
function speakerCeil(): number { return 0.97 * ceilPct / 100; }
// A loud test at exactly the ceiling: four bursts of a chord from 110 Hz to 3.5 kHz (what makes a small
// speaker buzz first), through the same high-pass as playback.  Crackle here = move the slider left.
export function testCeiling(): void {
  try{
    const AC = audioCtor()!;
    const ac = ctx || new AC({latencyHint: OUT_MODE}), sr = ac.sampleRate, n = Math.round(sr * 2.2);
    const buf = ac.createBuffer(2, n, sr), d = buf.getChannelData(0), freqs = [110, 220, 330, 440, 880, 1760, 3520];
    let pk = 0;
    for(let i = 0; i < n; i++){
      const t = i / sr, burst = Math.floor(t / 0.55), ph = t - burst * 0.55;
      const env = ph < 0.4 ? Math.min(1, ph / 0.01, (0.4 - ph) / 0.03) : 0;
      let v = 0;
      for(let k = 0; k < freqs.length; k++) v += Math.sin(2 * Math.PI * freqs[k] * t * (burst % 2 ? 1.122 : 1) + k) / (1 + k * 0.35);
      d[i] = v * env;
      const a = Math.abs(d[i]); if(a > pk) pk = a;
    }
    const g = speakerCeil() / (pk || 1);
    for(let i = 0; i < n; i++) d[i] *= g;
    buf.getChannelData(1).set(d);
    const src = ac.createBufferSource();
    src.buffer = buf;
    if(hpfOn && currentRole() !== 'LFE'){
      const f = ac.createBiquadFilter(); f.type = 'highpass'; f.frequency.value = 120; f.Q.value = 0.707;
      src.connect(f); f.connect(ac.destination);
    }else src.connect(ac.destination);
    if(ac.state !== 'running') ac.resume().catch(() => {});
    src.start();
    if(ac !== ctx) setTimeout(() => ac.close().catch(() => {}), 2800);
  }catch{ /* no audio on this device */ }
}
// The ScriptProcessor path (plain http): the core renders on the page's main thread.
function processAudio(e: AudioEvent): void {
  const o0 = e.outputBuffer.getChannelData(0);
  const o1 = e.outputBuffer.getChannelData(1);
  if(typeof e.playbackTime === 'number' && ctx && ctx.state === 'running'){
    // a gap of at least one whole extra buffer: a real dropout, not scheduling jitter
    if(lastPbt !== null && e.playbackTime - lastPbt > o0.length / ctx.sampleRate * 2) noteUnderrun();
    lastPbt = e.playbackTime;
  }
  let heardMs: number | null = null;
  if(hello && offsetMs !== null && ctx){
    const heard = heardAt(e), lat = audibleDelay(heard);
    // On the audio clock (no callback jitter) when it can be; otherwise the old estimate.
    heardMs = (heard !== null && heard - performance.now() > -50 && heard - performance.now() < 2000
      ? heard : performance.now() + lat) + offsetMs;
  }
  pushCfg();
  const missed = player.render(o0, o1, ctx ? ctx.sampleRate : RATE, heardMs);
  if(player.peak > peak) peak = player.peak;
  player.peak = 0;
  if(missed){ glitches = player.glitches; lastGlitchAt = performance.now(); }
  playing = player.playing;
}
// What the ScriptProcessor calls.  Kept in a variable so the end-to-end test can wrap it (see `debug`).
let audioHandler: (e: AudioEvent) => void = processAudio;

// The worklet path: its reports, ten times a second.
function onWorkletMessage(m: WorkletStats | {t: 'cap'; l: Float32Array; r: Float32Array; ctxTime: number; heads: (number | null)[]}): void {
  if(m.t === 'cap'){ if(capSink) capSink(m); return; }
  if(m.glitches > glitches){ glitches = m.glitches; lastGlitchAt = performance.now(); }
  if(m.peak > peak) peak = m.peak;
  playing = m.playing;
  wstats = m; wstatsAt = performance.now();
}

function receiveAudio(buffer: ArrayBuffer): void {
  const nch = channelCount() === 2 ? 2 : 1;
  if(buffer.byteLength < 12 + 2 * nch) return;
  const v = new DataView(buffer);
  const end = v.getUint32(0, true) + Math.floor((buffer.byteLength - 12) / (2 * nch));
  if(end > latestFrame) latestFrame = end;
  lastPacketAt = performance.now();
  packets++;
  if(engineMode === 'worklet') toWorklet({t: 'pkt', b: buffer}, [buffer]);
  else player.receive(buffer);
}

function openAudio(): void {
  const AC = audioCtor();
  if(!AC) throw new Error(tr('此浏览器不支持 Web Audio API。', 'This browser does not support the Web Audio API.'));
  // Create and resume inside a tap handler (required by iOS Safari).
  // Phones / tablets: 'playback' asks the system for its larger, power-saving output buffer.  'interactive'
  // takes Android's smallest (low-latency) path, which weaker devices cannot keep fed: crackle below the
  // page, where no counter sees it.  The extra latency is measured and compensated like any other.
  try{ ctx = new AC({latencyHint: OUT_MODE, sampleRate: RATE}); }
  catch{ ctx = new AC({latencyHint: OUT_MODE}); }
  lastPbt = null; underruns = []; outUnderruns = 0; player.limGain = 1; ctxMap = null; ctxMapMiss = 0; ctxMapN = 0; playClock = null;
  tsOff = false; tsBad = 0;
  engineMode = 'script'; wstats = null;
  const c = ctx;
  ctx.onstatechange = () => {
    refresh();
    // phone call, Siri, another app took the audio: keep trying to come back instead of staying silent
    if(running && ctx && ctx.state !== 'running' && ctx.state !== 'closed') scheduleResume();
  };
  ctx.resume().catch(() => {});                       // still inside the tap (iOS)
  if(workletPossible(c)) void openWorklet(c);
  else openScript(c);
}
// https pages (a "secure context") get the browser's audio thread; `?audio=legacy` forces the old path.
// Android Chrome stays on the old path: on a real phone its AudioWorklet output latency kept changing by
// hundreds of ms while playing (450 ms -> over 1 s), and every change moved that phone against the others.
// `?audio=worklet` still forces the audio thread there.
function workletPossible(c: AudioContext): boolean {
  if(/[?&]audio=legacy\b/.test(location.search)) return false;
  if(/Android/i.test(navigator.userAgent) && !/[?&]audio=worklet\b/.test(location.search)) return false;
  return !!(window.isSecureContext && c.audioWorklet && typeof AudioWorkletNode !== 'undefined');
}
function openScript(c: AudioContext): void {
  if(ctx !== c) return;
  engineMode = 'script';
  node = c.createScriptProcessor(outBufSize(), 0, 2);
  node.onaudioprocess = audioHandler;
  connectOutput();
  refresh();
}
async function openWorklet(c: AudioContext): Promise<void> {
  try{
    await c.audioWorklet.addModule(workletUrl);
    if(ctx !== c || !running) return;                  // stopped meanwhile
    const n = new AudioWorkletNode(c, 'sb-player', {numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [2]});
    n.port.onmessage = (e: MessageEvent) => onWorkletMessage(e.data);
    wnode = n; engineMode = 'worklet';
    setChannels(session ? channelsFor(session.role) : []);   // the worklet's own core starts empty
    pushCfg();
    connectOutput();
    if(clockTimer) clearInterval(clockTimer);
    clockTimer = setInterval(clockTick, 100);
    clockTick();
    refresh();
  }catch{
    openScript(c);                                      // no worklet after all: the old path still plays
  }
}
function outNode(): AudioNode | null { return engineMode === 'worklet' ? wnode : node; }
// Bass protection: phone/tablet speakers cannot reproduce deep bass; driving them with it only makes them
// distort.  A 120 Hz high-pass in front of the output removes what they cannot play anyway.
// Never on the subwoofer: its feed IS the bass below 120 Hz (low-passed on the PC).
function connectOutput(): void {
  const out = outNode();
  if(!ctx || !out) return;
  try{ out.disconnect(); }catch{ /* not connected yet */ }
  if(hpfNode){ try{ hpfNode.disconnect(); }catch{ /* not connected */ } hpfNode = null; }
  if(hpfOn && currentRole() !== 'LFE'){
    hpfNode = ctx.createBiquadFilter();
    hpfNode.type = 'highpass'; hpfNode.frequency.value = 120; hpfNode.Q.value = 0.707;
    out.connect(hpfNode); hpfNode.connect(ctx.destination);
  }else out.connect(ctx.destination);
}
function scheduleResume(): void {
  if(resumeTimer) return;
  resumeTimer = setTimeout(() => {
    resumeTimer = 0;
    if(!running || !ctx || ctx.state === 'running' || ctx.state === 'closed') return;
    resumeAudio();
    scheduleResume();
  }, 1000);
}
function resumeAudio(): void {
  if(ctx && ctx.state !== 'running') ctx.resume().catch(() => {});
  if(running && silentEl && silentEl.paused){ const p = silentEl.play(); if(p && p.catch) p.catch(() => {}); }
}

// ---- mobile audio session ----
// iPhone: Web Audio follows the ring/silent switch unless the page plays as media.  Safari 17 exposes
// navigator.audioSession; older iOS switches to the "playback" category when an <audio> element plays.
// The same looping (silent) element gives Android/iOS a lock-screen / notification control and makes the
// system treat the page as a media player rather than a background tab.
function silentWavUrl(): string {
  const n = 8000, buf = new ArrayBuffer(44 + n), v = new DataView(buf);
  const w = (o: number, s: string) => { for(let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + n, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, 8000, true); v.setUint32(28, 8000, true); v.setUint16(32, 1, true); v.setUint16(34, 8, true);
  w(36, 'data'); v.setUint32(40, n, true);
  for(let i = 0; i < n; i++) v.setUint8(44 + i, 128);               // 8-bit PCM silence
  return URL.createObjectURL(new Blob([buf], {type: 'audio/wav'}));
}
function mediaMetadata(role: Role): void {
  try{
    if('mediaSession' in navigator && window.MediaMetadata)
      navigator.mediaSession.metadata = new MediaMetadata({title: 'StereoBridge · ' + roleLabel(role),
                                                          artist: tr('多设备环绕声', 'Multi-device surround'),
                                                          album: 'StereoBridge ' + APP_VERSION});
  }catch{ /* no media session */ }
}
function holdAudioSession(role: Role): void {
  try{
    const nav = navigator as unknown as {audioSession?: {type: string}};
    if(nav.audioSession) nav.audioSession.type = 'playback';
  }catch{ /* not supported */ }
  if(!IS_MOBILE || role === 'CONTROL') return;
  try{
    if(!silentEl){
      silentEl = new Audio(silentWavUrl());
      silentEl.loop = true; silentEl.preload = 'auto'; silentEl.setAttribute('playsinline', '');
    }
    const p = silentEl.play(); if(p && p.catch) p.catch(() => {});
  }catch{ /* autoplay refused */ }
  try{
    if('mediaSession' in navigator && window.MediaMetadata){
      mediaMetadata(role);
      navigator.mediaSession.playbackState = 'playing';
      for(const a of ['pause', 'stop'] as const){
        try{ navigator.mediaSession.setActionHandler(a, () => { if(running) stop(); }); }catch{ /* action not supported */ }
      }
    }
  }catch{ /* no media session */ }
}
function releaseAudioSession(): void {
  if(silentEl){ try{ silentEl.pause(); }catch{ /* ignore */ } }
  try{ if('mediaSession' in navigator) navigator.mediaSession.playbackState = 'none'; }catch{ /* ignore */ }
}

async function lockScreen(): Promise<void> {
  try{
    if('wakeLock' in navigator && !wakeLock){
      wakeLock = await navigator.wakeLock.request('screen');
      wakeLock.addEventListener('release', () => { wakeLock = null; });
    }
  }catch{ /* not allowed over http */ }
}

// ---- network ----
export function send(obj: Record<string, unknown>): boolean {
  if(socket && socket.readyState === WebSocket.OPEN){ try{ socket.send(JSON.stringify(obj)); return true; }catch{ /* closing */ } }
  return false;
}
type SetPatch = Record<string, unknown>;
let pendingSet: SetPatch | null = null, setTimerId: ReturnType<typeof setTimeout> | 0 = 0;
function mergeSet(a: SetPatch | null, b: SetPatch): SetPatch {
  const o: SetPatch = Object.assign({}, a || {});
  for(const k in b){
    const v = b[k];
    if(v && typeof v === 'object') o[k] = Object.assign({}, (o[k] as object) || {}, v);
    else o[k] = v;
  }
  return o;
}
export function sendSet(p: SetPatch): void {            // coalesce slider drags into <= ~12 messages per second
  pendingSet = mergeSet(pendingSet, p);
  if(setTimerId) return;
  setTimerId = setTimeout(() => {
    setTimerId = 0;
    const q = pendingSet; pendingSet = null;
    send(Object.assign({type: 'set'}, q));
  }, 80);
}

/** The desktop client talks to the service it started; a browser page to the host it was loaded from. */
export function setServer(addr: string | null): void { serverAddr = addr; }
function wsUrl(): string {
  if(serverAddr) return `ws://${serverAddr}/ws`;
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${location.host}/ws`;
}

function openSocket(): void {
  if(retryTimer) clearTimeout(retryTimer);
  const ws = new WebSocket(wsUrl());
  ws.binaryType = 'arraybuffer';
  socket = ws;
  ws.onopen = () => {
    if(socket !== ws || !session) return;
    ws.send(JSON.stringify({type: 'join', role: session.role, device: deviceName(), kind: deviceKind()}));
  };
  ws.onmessage = (ev: MessageEvent) => {
    if(socket !== ws) return;
    if(typeof ev.data !== 'string'){ receiveAudio(ev.data as ArrayBuffer); return; }
    let m: Record<string, unknown>;
    try{ m = JSON.parse(ev.data); }catch{ return; }
    if(m.type === 'error'){
      cleanUp();
      const why = srv(m, 'message') || tr('服务拒绝了连接', 'The service refused the connection');
      showEnd('bad', tr('连接被拒绝', 'Connection refused'), why + tr('。', '.'));
    }else if(m.type === 'hello') onHello(m);
    else if(m.type === 'sync') receiveSync(m as unknown as {id: number; t1: number; t2: number});
    else if(m.type === 'config') applyConfig(m);
    else if(m.type === 'state') onState(m as unknown as CtlState);
    else if(m.type === 'device') onDeviceMsg(m);
    else if(m.type === 'join') setJoin(m.join);       // the PC's address changed (hotspot turned on...)
    else if(m.type === 'nowplaying') onNowPlaying(m as unknown as NowPlaying);
    else if(m.type === 'beat' && typeof m.ms === 'number') for(const cb of beatListeners) cb({ms: m.ms, s: Number(m.s) || 0.5});
  };
  ws.onclose = () => { if(socket === ws && running) scheduleRetry(); };
}
// "Scan to join" links: sent in the control panel's hello, and again whenever the PC's address changes.
function setJoin(v: unknown): void {
  if(Array.isArray(v)) patch({join: (v as JoinItem[]).filter(j => j && typeof j.url === 'string')});
}
function onHello(m: Record<string, unknown>): void {
  resetClock();                // PC clock and frame counter are re-learned on every (re)connect
  hello = true; everConnected = true; retries = 0; phase = 'live';
  httpsPort = typeof m.https_port === 'number' ? m.https_port : 0;
  duplicates = Array.isArray(m.duplicates) ? m.duplicates.filter((x): x is string => typeof x === 'string') : [];
  serverVersion = typeof m.version === 'string' ? m.version : null;
  setJoin(m.join);
  if(m.config) applyConfig(m.config as Record<string, unknown>);
  if(syncTimer) clearInterval(syncTimer);
  for(let i = 0; i < 5; i++) setTimeout(askSync, i * 120);
  syncTimer = setInterval(askSync, SYNC_EVERY_MS);
  refresh();
}
function scheduleRetry(): void {
  hello = false; playing = false;
  if(syncTimer) clearInterval(syncTimer);
  syncTimer = null;
  retries++;
  const limit = everConnected ? 60 : 3;
  if(retries > limit){
    cleanUp();
    showEnd('bad', tr('无法连接', 'Cannot connect'), everConnected
      ? tr('连接中断且多次重连失败。请确认电脑上的服务还在运行，然后重新开始。',
           'The connection dropped and reconnecting failed repeatedly. Check that the service is still running on the PC, then start again.')
      : tr('连不上电脑。请检查网址里的 IP、两边是否在同一网络，以及 Windows 防火墙是否放行。',
           'Cannot reach the PC. Check the IP in the address, that both are on the same network, and that Windows Firewall allows it.'));
    return;
  }
  phase = 'reconnecting';
  retryTimer = setTimeout(openSocket, Math.min(3000, 500 * retries));
  refresh();
}
function askSync(): void {
  if(!socket || socket.readyState !== WebSocket.OPEN || !hello) return;
  const id = ++syncId;
  syncPending.set(id, performance.now());
  socket.send(JSON.stringify({type: 'sync', id}));
  if(syncPending.size > 30) syncPending.clear();
}
// Clock offset to the PC.  A sample's error is at most half its round trip (the reply may have waited on one
// leg only) plus the drift since it was taken (this device's clock and the PC's run up to ~100 ppm apart).
// The reference is the sample of the last SYNC_WINDOW_MS with the smallest such bound: a quick round trip
// stays the reference for a while, and is only replaced once it has aged more than a fresh sample is worth.
// On Wi-Fi with power saving the PC -> phone leg often waits 100-300 ms for tens of seconds at a time:
//  - the old estimate kept the best round trip ever and almost never moved again (clocks drift: devices slowly
//    moved apart, ~20 ms per half hour);
//  - a short "best of the last 20 s" window (briefly used) then only held delayed samples and moved the offset
//    by 50-80 ms back and forth - devices kept going in and out of step.
// The offset moves by at most SYNC_SLEW_MS per sample, which the playhead follows by its rate, never a jump.
const SYNC_WINDOW_MS = 300000, SYNC_EVERY_MS = 1000, SYNC_DRIFT_MS_PER_S = 0.1, SYNC_SLEW_MS = 0.5;
let syncSamples: {at: number; rtt: number; off: number}[] = [], syncCount = 0;
let syncRef: {bound: number; at: number} | null = null;   // the sample the current offset is based on
function receiveSync(m: {id: number; t1: number; t2: number}): void {
  const start = syncPending.get(m.id);
  if(start === undefined) return;
  syncPending.delete(m.id);
  const end = performance.now();
  const rtt = Math.max(0, (end - start) - (m.t2 - m.t1));
  const candidate = ((m.t1 - start) + (m.t2 - end)) / 2;
  syncSamples.push({at: end, rtt, off: candidate});
  syncSamples = syncSamples.filter(s => end - s.at <= SYNC_WINDOW_MS);
  syncCount++;
  let best = syncSamples[0], bound = Infinity;
  for(const s of syncSamples){
    const b = s.rtt / 2 + SYNC_DRIFT_MS_PER_S * (end - s.at) / 1000;
    if(b <= bound){ bound = b; best = s; }
  }
  bestRtt = best.rtt;
  // Taken at once: the start-up burst, and a reference at least twice as accurate as the one the offset is
  // based on (e.g. the first samples all came during a power-save stretch).  Otherwise: slewed.
  const current = syncRef === null ? Infinity : syncRef.bound + SYNC_DRIFT_MS_PER_S * (end - syncRef.at) / 1000;
  if(offsetMs === null || syncCount <= 5 || bound < current / 2) offsetMs = best.off;
  else offsetMs += clamp(best.off - offsetMs, -SYNC_SLEW_MS, SYNC_SLEW_MS);
  syncRef = {bound: best.rtt / 2, at: best.at};
}
function bufferAhead(): number | null {
  return running && playing ? coreAhead() : null;
}
function outBufferFrames(): number { return engineMode === 'worklet' ? 128 : node ? node.bufferSize : 0; }
function sendStats(): void {
  if(!hello || !channelCount()) return;
  send({type: 'stats', rtt: offsetMs === null ? null : Math.round(bestRtt * 10) / 10,
        ahead: bufferAhead(), lat: latMs === null ? null : Math.round(latMs), glitches,
        state: lastLabel, code: lastCode, swap: channelCount() === 2 ? swapLR : null,
        diag: {sr: ctx ? ctx.sampleRate : 0, buf: outBufferFrames(), under: outUnderruns, fx: fxLevel(), ver: PAGE_VER,
              ceil: ceilPct, mode: OUT_MODE, eng: engineMode, ...clockDiag, clk: tsOff ? 'fallback' : 'timestamp'}});
}

// ---- shared configuration pushed by the server ----
function myTrim(): number {
  const chs = channelsFor(selRole);
  return chs.length ? Math.round(chs.reduce((s, c) => s + (trims[c] || 0), 0) / chs.length) : 0;
}
function showTrim(): void { trimShown = myTrim(); patch({trimShown}); }
function applyConfig(c: Record<string, unknown>): void {
  // The playhead normally drifts toward its target at <= 0.2 % speed (that is for clock drift).  A deliberate
  // change from the control panel / calibration must take effect at once, so any change of >= 5 ms to a
  // channel this device plays makes that voice jump to the new position.
  const mine = session ? channelsFor(session.role) : [];
  const jump = new Set<string>(c.snap ? mine : []);
  let glide = false;
  if(typeof c.delay === 'number'){
    if(Math.abs(c.delay - delayMs) >= 5){
      if(c.glide && !c.snap) glide = true;                    // automatic reduction: drift, no jump
      else mine.forEach(ch => jump.add(ch));
    }
    delayMs = c.delay; patch({delayMs});
  }
  if(typeof c.auto === 'boolean'){ autoBuf = c.auto; patch({autoBuf}); }
  if(typeof c.bass === 'boolean'){ bassRedirect = c.bass; patch({bassRedirect}); }
  if(c.trims && typeof c.trims === 'object'){
    const t = c.trims as Record<string, unknown>;
    for(const k of ROLES){
      const v = t[k];
      if(typeof v !== 'number') continue;
      if(Math.abs(v - (trims[k] || 0)) >= 5) jump.add(k);
      trims[k] = v;
    }
    showTrim();
  }
  if(c.source){ source = c.source as Source; patch({source}); }
  pushCfg();                                               // the new timing first, then the jump / glide
  if(glide){ player.glide(); toWorklet({t: 'glide'}); }
  const chs = mine.filter(ch => jump.has(ch));
  if(chs.length) jumpVoices(chs);
}

// ---- control panel: the service's state, four times a second ----
function onState(m: CtlState): void {
  ctl = m;
  const s = m.settings;
  const next: Parameters<typeof patch>[0] = {ctl: m};
  if(m.source){ source = m.source; next.source = source; }
  if(s){
    if(typeof s.delay_ms === 'number'){ delayMs = s.delay_ms; next.delayMs = delayMs; }
    if(typeof s.auto_buffer === 'boolean'){ autoBuf = s.auto_buffer; next.autoBuf = autoBuf; }
    if(typeof s.bass_redirect === 'boolean'){ bassRedirect = s.bass_redirect; next.bassRedirect = bassRedirect; }
  }
  for(const ch of ROLES){
    const lv = (m.levels && m.levels[ch]) || 0;
    ctlLevel[ch] = Math.max(lv, ctlLevel[ch] * 0.7);
  }
  next.levels = {...ctlLevel};
  patch(next);
}

// ---- status ----
function computeStatus(): Status {
  let cls: Status['cls'] = 'idle', label = tr('未连接', 'Not connected'), hint = idleHint(), code = 'idle';
  const now = performance.now();
  const role = currentRole();
  if(running){
    if(phase === 'connecting'){ cls = 'warn'; code = 'connecting'; label = tr('连接中…', 'Connecting…'); hint = tr('正在连接电脑…', 'Connecting to the PC…'); }
    else if(phase === 'reconnecting'){
      cls = 'warn'; code = 'reconnecting'; label = tr('重连中…', 'Reconnecting…');
      hint = tr(`网络中断，正在第 ${retries} 次重试，恢复后会自动继续${role === 'CONTROL' ? '' : '播放'}。`,
                `The network dropped - retry ${retries}. ${role === 'CONTROL' ? 'It' : 'Playback'} continues automatically once it is back.`);
    }
    else if(role === 'CONTROL'){ cls = 'ok'; code = 'panel'; label = tr('面板已连接', 'Panel connected'); hint = tr('控制面板已连接，调节会立即作用到所有设备。', 'The control panel is connected; changes apply to every device at once.'); }
    else if(ctx && ctx.state !== 'running'){
      cls = 'warn'; code = 'paused'; label = tr('音频已暂停', 'Audio paused');
      hint = tr('系统暂停了音频。点一下屏幕任意位置即可恢复。', 'The system paused the audio. Tap anywhere on the screen to resume.');
    }
    else if(offsetMs === null){ cls = 'warn'; code = 'clock'; label = tr('校准时钟…', 'Syncing clock…'); hint = tr('正在与电脑对时，通常不到一秒。', 'Syncing the clock with the PC, usually under a second.'); }
    else if(isRear(role) && source && !source.real_surround){
      cls = 'warn'; code = 'norear'; label = tr('无后置信号', 'No rear signal');
      hint = srv(source, 'note') || tr('电脑当前只输出普通立体声，后置声道没有信号。', 'The PC only outputs plain stereo, so the rear channels have no signal.');
    }
    else if(role === 'FC' && source && source.layout !== '5.1' && source.layout !== '7.1'){
      cls = 'warn'; code = 'nocenter'; label = tr('无中置信号', 'No centre signal');
      hint = tr('当前电脑输出里没有中置声道（只有 5.1 / 7.1 才有）。这里不会用左右声道去合成中置。',
                'The PC output has no centre channel (only 5.1 / 7.1 do). A centre is never synthesised from left and right.');
    }
    else if(role === 'LFE' && source && source.layout !== 'pending' && !hasLfe(source) && !bassRedirect){
      cls = 'warn'; code = 'nolfe'; label = tr('无低音信号', 'No bass signal');
      hint = tr('电脑输出里没有 LFE 声道（只有 5.1 / 7.1 才有），低音管理也已关闭，所以低音炮没有声音。可在控制面板的低音炮卡片里开启低音管理。',
                'The PC output has no LFE channel (only 5.1 / 7.1 do) and bass management is off, so the subwoofer is silent. Turn bass management on in the control panel\'s subwoofer card.');
    }
    else if(now - lastPacketAt > 1500){
      cls = 'warn'; code = 'waiting'; label = tr('等待音频…', 'Waiting for audio…');
      hint = tr('没有收到音频数据。请确认电脑正在播放声音；也可以先用“测试声音”模式验证。',
                'No audio is arriving. Make sure the PC is playing sound, or try the test-tone mode first.');
    }
    else if(!playing){ cls = 'warn'; code = 'buffering'; label = tr('缓冲中…', 'Buffering…'); hint = tr('正在填充缓冲，马上开始。', 'Filling the buffer, starting in a moment.'); }
    else {
      cls = 'ok'; code = 'playing'; label = tr('播放中', 'Playing');
      hint = (now - lastGlitchAt < 8000)
        ? tr('最近有卡顿。网络不稳时，请调大播放缓冲，或在控制面板里开启自动缓冲。',
             'There were dropouts recently. On an unstable network, raise the playback buffer or turn on the automatic buffer in the control panel.')
        : tr('运行正常。', 'Running normally.');
    }
  }else if(endMsg){ cls = endMsg.cls; label = endMsg.label; hint = endMsg.hint; code = endMsg.cls === 'bad' ? 'error' : 'idle'; }
  return {cls, label, hint, code};
}

// Situations that are specific to phones/tablets, explained where the user is looking.
function computeTips(role: Role): string[] {
  const tips: string[] = [];
  // The page reconnects by itself after the PC service restarts, but keeps running its old code until reloaded.
  if(running && serverVersion && serverVersion !== APP_VERSION)
    tips.push(tr(`电脑上的 StereoBridge 已更新到 ${serverVersion}，这个页面还是旧版（${APP_VERSION}）。请刷新本页面以使用新版。`,
                 `StereoBridge on the PC is now ${serverVersion} but this page is still ${APP_VERSION}. Reload this page to use the new version.`));
  if(running && role !== 'CONTROL'){
    // A plain-http page cannot use the browser's audio thread; the https address can (one certificate warning).
    if(engineMode === 'script' && httpsPort && !window.isSecureContext && !IS_DESKTOP_APP && location.protocol === 'http:'){
      const url = `https://${location.hostname}:${httpsPort}/`;
      tips.push(tr(`用 ${url} 打开本页，播放会改用浏览器的音频线程，和其他设备同步得更稳。第一次打开时浏览器会提示“不安全”，那是电脑自己生成的证书：点“高级 → 继续访问”即可。`,
                   `Open ${url} instead: playback then runs on the browser's audio thread and stays in step with the other devices more closely. The first visit warns "not secure" - the certificate was made by your PC: tap Advanced → Proceed.`));
    }
    if(duplicates.length)
      tips.push(tr(`另一台设备已经在播放 ${duplicates.join(' / ')}，两台会发出同样的声音。请确认每台设备选的是不同角色。`,
                   `Another device is already playing ${duplicates.join(' / ')}, so both make the same sound. Give every device a different role.`));
    // only the part beyond this page's own buffer says something about the device (e.g. Bluetooth)
    const own = ctx ? outBufferFrames() / ctx.sampleRate * 1000 : 0;
    if(latMs !== null && latMs - own > 120)
      tips.push(tr(`这台设备的音频输出延迟约 ${Math.round(latMs)} ms（连接蓝牙耳机/音箱时常见），已自动补偿，不影响其他设备同步。`,
                   `This device's audio output latency is about ${Math.round(latMs)} ms (common with Bluetooth headphones/speakers). It is compensated automatically and does not affect the other devices.`));
    if(role === 'LFE')
      tips.push(tr('低音炮只收到 120 Hz 以下的低频（电脑端已低通）。手机自带喇叭几乎放不出来，请接低音音箱、功放或大蓝牙音箱。',
                   'The subwoofer only receives bass below 120 Hz (low-passed on the PC). A phone\'s own speaker can hardly play it - connect a subwoofer, an amplifier or a big Bluetooth speaker.'));
    if(IS_IOS)
      tips.push(tr('iPhone / iPad：已切换为媒体播放模式，静音开关打开时也能出声。锁屏或切到其他 App 后 Safari 仍可能暂停，回到本页会自动恢复。',
                   'iPhone / iPad: switched to media playback, so it plays even with the silent switch on. Safari may still pause when locked or in another app; it resumes when you come back to this page.'));
    else if(IS_MOBILE)
      tips.push(tr('通知栏 / 锁屏会显示 StereoBridge 播放控制。若锁屏后被系统省电策略暂停，回到本页会自动恢复；也可在系统设置里允许浏览器后台运行。',
                   'The notification shade / lock screen shows a StereoBridge player control. If battery saving pauses it when locked, it resumes when you return to this page; you can also allow the browser to run in the background in system settings.'));
    if(hpfOn && role !== 'LFE')
      tips.push(tr('已开启小喇叭保护（高级设置里可关闭）：去掉重低音，小喇叭不再被推到破音；还有噼啪声时，在高级设置里调低「喇叭最大音量」。',
                   'Speaker protection is on (turn it off in Advanced settings): deep bass is removed so small speakers are not driven into distortion; if it still crackles, lower "Speaker maximum" in Advanced settings.'));
  }
  return tips;
}

/** Work out the status line, the numbers and the tips, and publish what changed. */
export function refresh(): void {
  const st = computeStatus();
  lastLabel = st.label; lastCode = st.code;
  const ahead = bufferAhead();
  patch({
    status: st,
    stats: {
      ch: running && session ? roleShort(session.role) : '—',
      rtt: running && offsetMs !== null ? Math.round(bestRtt) + ' ms' : '—',
      buf: ahead === null ? '—' : ahead + ' ms',
      lat: running && channelCount() && latMs !== null ? Math.round(latMs) + ' ms' : '—',
      glitch: running ? String(glitches) : '—',
    },
    tips: computeTips(currentRole()),
  });
}
function showEnd(cls: Status['cls'], label: string, hint: string): void { endMsg = {cls, label, hint}; refresh(); }

/** The level meter is written straight to the DOM: no render per frame while audio plays. */
export function attachMeter(el: HTMLElement | null): void { meterEl = el; }
function frameLoop(): void {
  if(!running) return;
  if((++meterTick & 1) === 0){            // ~30 fps is plenty for a meter; halves main-thread work on phones
    level = Math.max(peak, level * 0.77); peak = 0;
    if(meterEl) meterEl.style.transform = `scaleX(${Math.min(1, Math.sqrt(level))})`;
  }
  rafId = requestAnimationFrame(frameLoop);
}

function setControls(on: boolean): void {
  setTimeout(applyFx, 0);
  patch({running: on, sessionRole: on && session ? session.role : null});
  if(!on) showTrim();
}

function cleanUp(): void {
  running = false; phase = 'idle'; hello = false; playing = false;
  if(syncTimer) clearInterval(syncTimer);
  if(statsTimer) clearInterval(statsTimer);
  if(retryTimer) clearTimeout(retryTimer);
  if(resumeTimer) clearTimeout(resumeTimer);
  cancelAnimationFrame(rafId);
  if(clockTimer) clearInterval(clockTimer);
  syncTimer = statsTimer = retryTimer = clockTimer = null; resumeTimer = 0;
  if(socket){ const old = socket; socket = null; old.onclose = null; old.onmessage = null; try{ old.close(1000, 'bye'); }catch{ /* already closed */ } }
  if(node){ node.onaudioprocess = null; try{ node.disconnect(); }catch{ /* ignore */ } node = null; }
  if(wnode){ wnode.port.onmessage = null; try{ wnode.disconnect(); }catch{ /* ignore */ } wnode = null; }
  engineMode = 'script'; wstats = null;
  if(hpfNode){ try{ hpfNode.disconnect(); }catch{ /* ignore */ } hpfNode = null; }
  releaseAudioSession();
  if(ctx){ const old = ctx; ctx = null; old.onstatechange = null; old.close().catch(() => {}); }
  if(wakeLock){ Promise.resolve(wakeLock.release()).catch(() => {}); wakeLock = null; }
  ctl = null;
  patch({ctl: null});
  setControls(false);
  if(meterEl) meterEl.style.transform = 'scaleX(0)';
}

export function start(): void {
  const role = selRole;
  session = {role};
  resetAll();
  if(channelCount()){
    try{ openAudio(); }
    catch(err){ session = null; cleanUp(); showEnd('bad', tr('无法启动音频', 'Cannot start audio'), (err as Error).message); return; }
  }
  running = true; everConnected = false; phase = 'connecting';
  holdAudioSession(role);               // inside the tap: iOS only allows media playback from a gesture
  setControls(true);
  void lockScreen();
  statsTimer = setInterval(() => { refresh(); sendStats(); }, 1000);
  if(channelCount()) rafId = requestAnimationFrame(frameLoop);
  openSocket();
  refresh();
}
export function stop(): void {
  cleanUp();
  showEnd('idle', tr('已停止', 'Stopped'), tr('已停止播放。', 'Playback stopped.'));
}
export function toggle(): void { if(running) stop(); else start(); }

// ---- device settings ----
export function selectRole(role: Role): void {
  selRole = role;
  prefs.set('role', role);
  patch({role});
  showTrim();
  refresh();
}
export function setDelay(v: number, snap: boolean): void {
  delayMs = clamp(Math.round(v / 10) * 10, 220, 1200);
  patch({delayMs});
  prefs.set('delay', delayMs);
  sendSet({delay: delayMs});
  if(snap) jumpVoices();   // jump to the new target instead of slewing
}
/** The slider was released: jump to the new timing instead of creeping there. */
export function commitTiming(): void { jumpVoices(); }
export function setMyTrim(v: number): void {
  v = clamp(Math.round(v), -300, 300);
  const d = v - trimShown;
  const p: Record<string, number> = {};
  for(const ch of channelsFor(selRole)){
    trims[ch] = clamp((trims[ch] || 0) + d, -300, 300);
    p[ch] = trims[ch];
  }
  trimShown = v;
  patch({trimShown});
  if(Object.keys(p).length) sendSet({trim: p});
}
export function resetMyTrim(): void { setMyTrim(0); jumpVoices(); }

// ---- stereo-pair devices (rear tablet SL+SR, front FL+FR): left/right tests and channel swap ----
function pairMsg(t: string): void { patch({pairMsg: t}); }
export function speakerTest(side: 0 | 1): void {                // side 0 = physical left output, 1 = physical right output
  const AC = audioCtor();
  if(!AC){ pairMsg(tr('此浏览器不支持 Web Audio。', 'This browser does not support Web Audio.')); return; }
  let ac = ctx, temp = false;
  if(!ac){ try{ ac = new AC(); temp = true; }catch(err){ pairMsg(tr('无法启动音频：', 'Cannot start audio: ') + (err as Error).message); return; } }
  const a = ac;
  a.resume().catch(() => {});
  const osc = a.createOscillator(), g = a.createGain(), m = a.createChannelMerger(2);
  const t0 = a.currentTime;
  osc.frequency.value = side === 0 ? 523 : 784;       // different pitch per side
  g.gain.setValueAtTime(0, t0);
  g.gain.linearRampToValueAtTime(0.3, t0 + 0.03);
  g.gain.setValueAtTime(0.3, t0 + 0.7);
  g.gain.linearRampToValueAtTime(0, t0 + 0.8);
  osc.connect(g); g.connect(m, 0, side); m.connect(a.destination);
  osc.onended = () => { try{ m.disconnect(); }catch{ /* ignore */ } if(temp) a.close().catch(() => {}); };
  osc.start(t0); osc.stop(t0 + 0.85);
  pairMsg(side === 0
    ? tr('刚才应该从设备【左侧】喇叭发声（较低的音）。如果在右侧，请勾选“交换左右声道”。',
         'That should have come from the device\'s LEFT speaker (the lower note). If it was on the right, turn on "Swap left and right".')
    : tr('刚才应该从设备【右侧】喇叭发声（较高的音）。如果在左侧，请勾选“交换左右声道”。',
         'That should have come from the device\'s RIGHT speaker (the higher note). If it was on the left, turn on "Swap left and right".'));
}
export function systemTest(index: 0 | 1): void {
  const ch = pairOf(currentRole())[index];
  if(!running || !hello){ pairMsg(tr('请先点击“开始接收并播放”，再做系统声道测试。', 'Tap "Start playing" before the system channel test.')); return; }
  if(!send({type: 'test', role: ch})){ pairMsg(tr('连接已断开，无法发送测试。', 'The connection is down; the test could not be sent.')); return; }
  const left = (ch === pairOf(currentRole())[0]) !== swapLR;
  pairMsg(tr(`已发送 ${roleName(ch)} ${ch} 测试音：应当只从设备【${left ? '左' : '右'}侧】发声，另一侧安静。`,
             `${roleName(ch)} ${ch} test tone sent: it should only come from the device's ${left ? 'LEFT' : 'RIGHT'} side, the other side stays quiet.`));
}
// The left/right choice is remembered per screen orientation: turning the tablet round (landscape ->
// reverse landscape) swaps its physical speakers on many models, and the right setting comes back by itself.
function orientationKey(): string {
  try{ if(screen.orientation && screen.orientation.type) return screen.orientation.type; }catch{ /* ignore */ }
  const o = (window as unknown as {orientation?: number}).orientation;
  return typeof o === 'number' ? 'deg' + o : 'default';
}
function setSwap(v: boolean): string {
  swapLR = !!v; patch({swapLR});
  prefs.set('swap', swapLR ? 1 : 0); prefs.set('swap.' + orientationKey(), swapLR ? 1 : 0);
  const [a, b] = pairOf(currentRole());
  return swapLR ? tr(`已交换左右：现在 ${a} 从右侧、${b} 从左侧播放。`, `Left and right swapped: ${a} now plays on the right, ${b} on the left.`)
                : tr(`已恢复：${a} 从左侧、${b} 从右侧播放。`, `Restored: ${a} plays on the left, ${b} on the right.`);
}
export function toggleSwap(v: boolean): void { pairMsg(setSwap(v)); }
function onOrientation(): void {
  const saved = prefs.get('swap.' + orientationKey(), null);
  if(saved === null || (saved === '1') === swapLR) return;
  swapLR = saved === '1'; patch({swapLR});
  pairMsg(tr('屏幕方向变了：已自动换回这个方向上次使用的左右设置' + (swapLR ? '（已交换）。' : '（正常）。'),
             'The screen orientation changed: the left/right setting last used in this orientation is back' + (swapLR ? ' (swapped).' : ' (normal).')));
}
export function setHpf(on: boolean): void {
  hpfOn = on; prefs.set('hpf', hpfOn ? 1 : 0); patch({hpfOn}); connectOutput(); refresh();
}
export function setCeil(v: number): void {
  ceilPct = clamp(Number(v) || 100, 30, 100); patch({ceilPct}); prefs.set('ceil', ceilPct);
}

// ---- remote management (control panel -> this device) ----
export function toast(text: string): void { patch({toast: {text, seq: ++toastSeq}}); }
function onDeviceMsg(m: Record<string, unknown>): void {
  if(typeof m.swap === 'boolean' && channelCount() === 2){ const msg = setSwap(m.swap); pairMsg(msg); toast(tr('控制面板：', 'Control panel: ') + msg); }
  if(m.identify === true) identify();
  if(typeof m.role === 'string' && isRole(m.role) && m.role !== 'CONTROL') switchRole(m.role);
}
// A new role from the control panel: keep the running AudioContext (no new tap needed on iOS), rebuild
// the voices and re-join with the new role, which re-runs the role check, duplicate hints and routing.
function switchRole(role: Role): void {
  selRole = role; prefs.set('role', role); patch({role});
  if(!running || !session){ showTrim(); refresh(); return; }
  if(session.role === role) return;
  session.role = role;
  if(socket){ const old = socket; socket = null; old.onclose = null; old.onmessage = null; try{ old.close(1000, 'role'); }catch{ /* already closed */ } }
  if(syncTimer) clearInterval(syncTimer);
  syncTimer = null;
  if(retryTimer) clearTimeout(retryTimer);
  setChannels(channelsFor(role));
  resetClock(); duplicates = []; latestFrame = 0;
  connectOutput(); mediaMetadata(role);
  phase = 'connecting'; retries = 0;
  setControls(true); showTrim();
  toast(tr(`控制面板把这台设备设为 ${roleLabel(role)}`, `The control panel set this device to ${roleLabel(role)}`));
  openSocket();
  refresh();
}
// "Which one is it?": flash the screen, beep three times and vibrate.
function identify(): void {
  patch({flash: appStore.getState().flash + 1});
  toast(tr('控制面板正在定位这台设备', 'The control panel is locating this device'));
  try{ if(navigator.vibrate) navigator.vibrate([140, 90, 140, 90, 140]); }catch{ /* ignore */ }
  try{
    const AC = audioCtor()!;
    const ac = ctx || new AC(), t0 = ac.currentTime + 0.03;
    for(let k = 0; k < 3; k++){
      const o = ac.createOscillator(), g = ac.createGain(), t = t0 + k * 0.32;
      o.frequency.value = 988;
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(0.25, t + 0.02); g.gain.linearRampToValueAtTime(0, t + 0.2);
      o.connect(g); g.connect(ac.destination); o.start(t); o.stop(t + 0.22);
    }
    if(ac !== ctx) setTimeout(() => ac.close().catch(() => {}), 1600);
  }catch{ /* no audio */ }
}

// ---- adaptive effects ----
// full: everything.  lite: no blur / glow filters / moving background (slow devices, or when the frame
// rate drops).  off: no animation at all - automatic while this device plays audio, because the audio
// callback shares the main thread with the page and every stall there is an audible dropout.
let fxPref: FxPref = 'auto', fxAuto: FxLevel = 'full';
function fxStartLevel(): FxLevel {
  const cores = navigator.hardwareConcurrency || 8, mem = (navigator as unknown as {deviceMemory?: number}).deviceMemory || 8;
  return deviceKind() === 'tablet' || cores <= 4 || mem <= 3 ? 'lite' : 'full';
}
function fxLevel(): FxLevel {
  if(fxPref !== 'auto') return fxPref;
  if(running && session && session.role !== 'CONTROL') return 'off';
  return fxAuto;
}
function applyFx(): void {
  const lv = fxLevel(), el = document.documentElement;
  el.classList.toggle('fx-lite', lv !== 'full');
  el.classList.toggle('fx-off', lv === 'off');
  patch({fxPref, fxNow: lv});
}
export function setFxPref(p: FxPref): void { fxPref = p; prefs.set('fx', fxPref); applyFx(); }
// A burst of drawing the page does on purpose says nothing about how it runs at rest: the room's camera
// draws the whole scene again on every frame of a flight (room/camera.ts).  A probe that overlaps one does
// not count - or a few flights on a slower PC step the page down to "off", which stops every animation and
// the camera itself until the page is reloaded.
let fxBursts = 0, fxBursting = false;
/** A burst of heavy drawing begins (true) or is over (false). */
export function fxBurst(on: boolean): void { fxBursting = on; if(on) fxBursts++; }
// Frame-rate probe: about 2 s of animation frames; a slow page steps down one level (never back up on its own).
function fxProbe(): void {
  if(fxPref !== 'auto' || document.hidden || fxLevel() === 'off' || fxBursting) return;
  let n = 0, slow = 0, t0 = 0, last = 0;
  const bursts = fxBursts;
  const tick = (t: number): void => {
    if(fxBursts !== bursts) return;
    if(!t0){ t0 = last = t; requestAnimationFrame(tick); return; }
    const dt = t - last; last = t; n++;
    if(dt > 34) slow++;
    if(t - t0 < 2000){ requestAnimationFrame(tick); return; }
    if(document.hidden || fxLevel() === 'off') return;
    const fps = n * 1000 / (t - t0);
    if(fxAuto === 'full' && (fps < 45 || slow > n * .15)) fxAuto = 'lite';
    else if(fxAuto === 'lite' && (fps < 24 || slow > n * .3)) fxAuto = 'off';
    else return;
    applyFx();
  };
  requestAnimationFrame(tick);
}

// ---- init ----
let started = false;
/** Read this device's saved choices and hook the page-level events.  Called once, before the first render. */
export function initEngine(): void {
  if(started) return;
  started = true;
  let role = prefs.get('role', null);
  if(role === null){ const old = prefs.get('channel', 'FL'); role = old === 'R' ? 'FR' : old === 'L' ? 'FL' : old; }
  selRole = isRole(role) ? role : 'FL';
  delayMs = clamp(Number(prefs.get('delay', '450')) || 450, 220, 1200);
  swapLR = prefs.get('swap.' + orientationKey(), prefs.get('swap', '0')) === '1';
  hpfOn = prefs.get('hpf', IS_MOBILE ? '1' : '0') === '1';     // default: on for phones/tablets only
  ceilPct = clamp(Number(prefs.get('ceil', IS_MOBILE ? '72' : '100')) || 100, 30, 100);
  // There is no pairing code any more: tidy away the #pin=... of an old join link, and the code an old page saved.
  if(/(?:^#|&)pin=/.test(location.hash)){ try{ history.replaceState(null, '', location.pathname + location.search); }catch{ /* ignore */ } }
  if(prefs.get('pin', '')) prefs.set('pin', '');
  const saved = prefs.get('fx', 'auto');
  fxPref = saved === 'full' || saved === 'lite' || saved === 'off' ? saved : 'auto';
  fxAuto = fxStartLevel();
  patch({role: selRole, delayMs, swapLR, hpfOn, ceilPct});
  applyFx();
  setTimeout(fxProbe, 2500);
  setInterval(fxProbe, 15000);
  refresh();

  onLang(() => {
    if(endMsg && endMsg.cls === 'idle' && !running) endMsg = null;   // "stopped" is re-said in the new language on the next stop
    if(running && session) mediaMetadata(session.role);
    refresh();
  });
  try{
    if(screen.orientation && screen.orientation.addEventListener) screen.orientation.addEventListener('change', onOrientation);
    else window.addEventListener('orientationchange', onOrientation);
  }catch{ /* ignore */ }
  // iOS/Android may suspend audio when the page is hidden; try to recover when it returns.
  document.addEventListener('visibilitychange', () => {
    if(document.hidden || !running) return;
    void lockScreen(); resumeAudio();
  });
  window.addEventListener('pageshow', () => { if(running) resumeAudio(); });
  window.addEventListener('focus', () => { if(running) resumeAudio(); });
  for(const t of ['click', 'touchend']) document.addEventListener(t, () => { if(running) resumeAudio(); }, {passive: true});
}

export function isRunning(): boolean { return running; }
export function levelOf(role: string): number {
  return Math.min(1, Math.sqrt(Math.max(0, ...channelsFor(role).map(c => ctlLevel[c] || 0))));
}
export function wakeLockSupported(): boolean { return 'wakeLock' in navigator; }

// ---- lyrics and light ----
// The service stamps song positions and beats on its audio clock, the timeline of the audio packets.  This
// device's speaker plays the packet stamped S at local time S - offset + (shared buffer + this channel's
// offset), so the moment it is sounding right now is:
export function heardServerMs(): number | null {
  if(offsetMs === null) return null;
  const own = session && session.role !== 'CONTROL' ? delayMs + myTrim() : delayMs;
  return performance.now() + offsetMs - own;
}
function onNowPlaying(m: NowPlaying): void {
  const t = m.track;
  // The cover is served by the service: in the desktop client the page itself comes from elsewhere.
  if(t && t.art && serverAddr && t.art.startsWith('/')) t.art = `http://${serverAddr}${t.art}`;
  patch({np: {...m, recvAt: performance.now()}});
}
export interface Beat { ms: number; s: number }
const beatListeners = new Set<(b: Beat) => void>();
export function onBeat(cb: (b: Beat) => void): () => void { beatListeners.add(cb); return () => { beatListeners.delete(cb); }; }
/** Control panel: lyrics and light settings for every device. */
export function sendFx(p: Record<string, unknown>): void { send(Object.assign({type: 'fx'}, p)); }

// Internals for the end-to-end test (tests/e2e_browser.py) and for diagnosing a device from its console:
// `__sb.engine.voices`, `__sb.engine.ctx`, ...  Read-only except where the test has to reach in.
export const debug = {
  RATE, ROLES, PAIRS, isPair,
  get ctx(){ return ctx; }, get node(){ return node; }, get voices(){ return player.voices; }, get trims(){ return trims; },
  get engine(){ return engineMode; }, get clock(){ return {...clockDiag, off: tsOff}; }, get wnode(){ return wnode; }, get wstats(){ return wstats; }, get wstatsAt(){ return wstatsAt; },
  get delayMs(){ return delayMs; }, get glitches(){ return glitches; }, get hpfNode(){ return hpfNode; },
  get silentEl(){ return silentEl; }, get bassRedirect(){ return bassRedirect; }, get autoBuf(){ return autoBuf; },
  get session(){ return session; }, get swapLR(){ return swapLR; }, get packets(){ return packets; },
  get ceilPct(){ return ceilPct; }, get ctl(){ return ctl; }, get ctlLevel(){ return ctlLevel; },
  get latMs(){ return latMs; }, get offsetMs(){ return offsetMs; }, get bestRtt(){ return bestRtt; }, get outUnderruns(){ return outUnderruns; },
  get limGain(){ return player.limGain; }, set limGain(v: number){ player.limGain = v; },
  get processAudio(){ return audioHandler; }, set processAudio(f: (e: AudioEvent) => void){ audioHandler = f; },
  speakerCeil, testCeiling, fxLevel, fxProbe,
  get fxAuto(){ return fxAuto; }, set fxAuto(v: FxLevel){ fxAuto = v; applyFx(); },
  protectOutput(o0: Float32Array, o1: Float32Array, ceil: number, rate: number){ player.protect(o0, o1, ceil, rate); },
  /** Worklet path: every rendered 128-frame block (output and playheads) goes to `sink` while it is set. */
  capture(sink: typeof capSink){ capSink = sink; toWorklet({t: 'cap', on: !!sink}); },
};
