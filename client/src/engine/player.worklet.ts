// The player on the browser's audio thread (AudioWorklet; https pages only).  The page passes the received
// packets and its clock mapping through the port; this processor renders every 128 frames with the shared
// playback core (player.ts).  Nothing the page does - layout, animations, garbage collection - can make it
// late, and `currentTime` here is the exact audio-clock time of each block's first frame.
import { Player } from './player';
import type { Channel } from './roles';

declare const currentTime: number;
declare const sampleRate: number;
declare function registerProcessor(name: string, ctor: unknown): void;
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
}

export type ToWorklet =
  | {t: 'pkt'; b: ArrayBuffer}
  | {t: 'chs'; chs: Channel[]}
  | {t: 'reset'}
  | {t: 'jump'; chs?: string[]}
  | {t: 'glide'}
  | {t: 'cfg'; delayMs?: number; trims?: Record<string, number>; swap?: boolean; ceil?: number}
  | {t: 'clock'; k: number | null}
  | {t: 'cap'; on: boolean};

export interface WorkletStats {
  t: 'stats'; glitches: number; peak: number; playing: boolean; ahead: number | null; packets: number;
  latestFrame: number; ctxTime: number; heads: (number | null)[]; limGain: number;
}

const STATS_EVERY = 4800;                 // frames between reports to the page (~0.1 s)

class SBPlayer extends AudioWorkletProcessor {
  private player = new Player();
  private k: number | null = null;        // PC time (ms) at which context time 0 is heard: heard = k + t * 1000
  private sinceStats = 0;
  private capture = false;

  constructor(){
    super();
    this.port.onmessage = (e: MessageEvent<ToWorklet>) => this.onMessage(e.data);
  }

  private onMessage(m: ToWorklet): void {
    const p = this.player;
    switch(m.t){
      case 'pkt': p.receive(m.b); break;
      case 'chs': p.setChannels(m.chs); break;
      case 'reset': p.resetClock(); break;
      case 'jump': p.jump(m.chs); break;
      case 'glide': p.glide(); break;
      case 'cfg':
        if(typeof m.delayMs === 'number') p.delayMs = m.delayMs;
        if(m.trims) p.trims = m.trims;
        if(typeof m.swap === 'boolean') p.swap = m.swap;
        if(typeof m.ceil === 'number') p.ceil = m.ceil;
        break;
      case 'clock': this.k = m.k; break;
      case 'cap': this.capture = m.on; break;
    }
  }

  process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const out = outputs[0];
    if(!out || !out.length) return true;
    const o0 = out[0], o1 = out[1] || new Float32Array(o0.length);
    const p = this.player;
    const heads = this.capture ? p.voices.map(v => v.head) : null;
    p.render(o0, o1, sampleRate, this.k === null ? null : this.k + currentTime * 1000);
    if(this.capture) this.port.postMessage({t: 'cap', l: o0.slice(), r: o1.slice(), ctxTime: currentTime, heads});
    this.sinceStats += o0.length;
    if(this.sinceStats >= STATS_EVERY){
      this.sinceStats = 0;
      const s: WorkletStats = {t: 'stats', glitches: p.glitches, peak: p.peak, playing: p.playing, ahead: p.ahead(),
        packets: p.packets, latestFrame: p.latestFrame, ctxTime: currentTime, heads: p.voices.map(v => v.head), limGain: p.limGain};
      p.peak = 0;
      this.port.postMessage(s);
    }
    return true;
  }
}

registerProcessor('sb-player', SBPlayer);
