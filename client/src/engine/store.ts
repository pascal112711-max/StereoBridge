// What the interface shows.  The engine (audio, network, clock sync) lives outside React and publishes
// here: about once a second while playing, four times a second on the control panel.  Nothing in the
// audio path reads this store.
import { createStore } from 'zustand/vanilla';
import { useStore } from 'zustand';
import type { Channel, Role } from './roles';

export interface Source {
  channels?: number; layout: string; real_surround: boolean;
  note?: string; note_en?: string; lfe?: boolean; format?: string; atmos?: boolean;
}
export interface DeviceInfo {
  id: number; role: string; label?: string; ip: string;
  rtt: number | null; ahead: number | null; latency: number | null; glitches: number;
  state?: string; code?: string; kind?: string; swap?: boolean | null;
  diag?: Record<string, number | string>; age?: number;
}
export interface CtlSettings {
  delay_ms?: number; auto_buffer?: boolean; bass_redirect?: boolean; master?: number; master_mute?: boolean;
  gain: Record<string, number>; mute: Record<string, boolean>; trim: Record<string, number>;
  vlc_password_set?: boolean;
}
export interface CtlState {
  type: 'state';
  source?: Source; settings?: CtlSettings;
  levels?: Record<string, number>; limit?: Record<string, number>;
  devices?: DeviceInfo[];
  calibration?: {status?: string; message?: string; message_en?: string; detail?: {offsets_ms?: Record<string, number>}};
  demo?: boolean;
  auto?: {raises?: number; note?: string; note_en?: string};
  /** A/V sync: how much later than the PC's picture the devices sound (= how far a player must advance its audio). */
  av?: {ms?: number; buffer?: number; trim?: number; capture?: number; measured?: number | null; calibrated?: boolean};
  /** The same beat on every channel at once, for fine-tuning the offsets by ear. */
  metronome?: {on?: boolean; bpm?: number};
  /** The PC itself playing the centre channel on one of its sound cards (never the captured one). */
  local?: LocalCentre;
  /** VLC / mpv kept advanced by the A/V figure: ok | auth | off for each. */
  players?: {on?: boolean; applied_ms?: number | null; vlc?: string; mpv?: string};
}
export interface LocalCentre {
  available?: boolean; on?: boolean; device?: string | null; choice?: string; capture?: string | null;
  outputs?: string[]; error?: string | null; error_en?: string | null;
}
/** The song the PC plays (Windows' media session), its synced lyrics and the lyrics-and-light settings. */
export interface NpTrack {
  app: string; title: string; artist: string; album: string;
  playing: boolean; rate: number;
  pos_ms: number; at_ms: number;          // the song was at pos_ms at the service's audio-clock time at_ms
  duration_ms: number | null;
  art: string | null;                     // cover image URL on the service
}
/** flash / flash_level: a drop on the water on every beat, and how strong.  lyrics_ms: the lyrics moved by hand
 *  (ms, + = later), already counted in the track's at_ms. */
export interface NpFx { lyrics: boolean; flash: boolean; flash_level: number; bg: string; online: boolean; lyrics_ms?: number }
export interface NowPlaying {
  available: boolean; reason?: string;
  now_ms: number; recvAt: number;         // the service's clock when sent / performance.now() when received
  track: NpTrack | null;
  lines: [number, string][] | null;
  lyrics: 'none' | 'loading' | 'found' | 'missing' | 'off';
  fx: NpFx;
}
export interface JoinItem { url: string; rows?: string[] }
export interface Status { cls: 'idle' | 'ok' | 'warn' | 'bad'; label: string; hint: string; code: string }
export interface Stats { ch: string; rtt: string; buf: string; lat: string; glitch: string }
export type FxPref = 'auto' | 'full' | 'lite' | 'off';
export type FxLevel = 'full' | 'lite' | 'off';
export type Theme = 'auto' | 'light' | 'dark';

/** The Windows desktop client only: the audio service it starts and looks after. */
export interface DesktopState {
  phase: 'starting' | 'running' | 'failed' | 'stopped';
  managed: boolean;            // false: a service that was already running, not started by this app
  port: number;
  error: string | null;
  log: string[];
}

export interface AppState {
  theme: Theme;
  role: Role;                  // chosen in the picker
  running: boolean;
  sessionRole: Role | null;    // the role of the running session (the picker is locked meanwhile)
  status: Status;
  stats: Stats;
  tips: string[];
  source: Source | null;
  delayMs: number;
  trimShown: number;
  swapLR: boolean;
  hpfOn: boolean;
  ceilPct: number;
  fxPref: FxPref;
  fxNow: FxLevel;
  autoBuf: boolean;
  bassRedirect: boolean;
  ctl: CtlState | null;
  levels: Record<Channel, number>;
  join: JoinItem[];
  pairMsg: string;
  toast: {text: string; seq: number} | null;
  flash: number;               // bumped by "locate this device"
  desktop: DesktopState | null;
  np: NowPlaying | null;
}

export const appStore = createStore<AppState>(() => ({
  theme: 'auto',
  role: 'FL',
  running: false,
  sessionRole: null,
  status: {cls: 'idle', label: '', hint: '', code: 'idle'},
  stats: {ch: '—', rtt: '—', buf: '—', lat: '—', glitch: '—'},
  tips: [],
  source: null,
  delayMs: 450,
  trimShown: 0,
  swapLR: false,
  hpfOn: false,
  ceilPct: 100,
  fxPref: 'auto',
  fxNow: 'full',
  autoBuf: true,
  bassRedirect: true,
  ctl: null,
  levels: {FL: 0, FR: 0, SL: 0, SR: 0, FC: 0, LFE: 0},
  join: [],
  pairMsg: '',
  toast: null,
  flash: 0,
  desktop: null,
  np: null,
}));

function same(a: unknown, b: unknown): boolean {
  if(Object.is(a, b)) return true;
  if(!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  if(Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a), kb = Object.keys(b);
  if(ka.length !== kb.length) return false;
  for(const k of ka) if(!Object.is((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k])) return false;
  return true;
}

/** Publish only what really changed, so a once-a-second refresh does not re-render the page. */
export function patch(next: Partial<AppState>): void {
  const cur = appStore.getState() as unknown as Record<string, unknown>;
  let out: Record<string, unknown> | null = null;
  for(const k in next){
    const v = (next as Record<string, unknown>)[k];
    if(!same(cur[k], v)) (out ??= {})[k] = v;
  }
  if(out) appStore.setState(out as Partial<AppState>);
}

export function useApp<T>(selector: (s: AppState) => T): T {
  return useStore(appStore, selector);
}
