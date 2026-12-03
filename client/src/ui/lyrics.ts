// Lyrics and light: where the song is for this device's ears, which line that is, how a line splits into the
// words that light up one after another, and the colour of the cover art.
import { heardServerMs } from '../engine/engine';
import { tr } from '../i18n';
import type { NowPlaying } from '../engine/store';

/** The song position (ms) this device's speaker is playing right now, or null without a song. */
export function songPos(np: NowPlaying | null, delayMs: number): number | null {
  const t = np && np.track;
  if(!np || !t) return null;
  if(!t.playing) return t.pos_ms;
  // Before the clock is synced: the service's clock as of the message, minus the shared buffer.
  const heard = heardServerMs() ?? (np.now_ms + (performance.now() - np.recvAt) - delayMs);
  const pos = t.pos_ms + (heard - t.at_ms) * (t.rate || 1);
  return t.duration_ms ? Math.min(pos, t.duration_ms) : pos;
}

/** Index of the line being sung at `pos`, -1 before the first. */
export function lineAt(lines: [number, string][], pos: number): number {
  let lo = 0, hi = lines.length - 1, ans = -1;
  while(lo <= hi){
    const mid = (lo + hi) >> 1;
    if(lines[mid][0] <= pos){ ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}

const CJK = /[぀-ヿ㐀-鿿가-힯豈-﫿]/;   // i18n-ok: Unicode script ranges, not text
/** Words for Latin scripts, single characters for Chinese / Japanese / Korean (spaces kept as their own token). */
export function tokens(line: string): string[] {
  if(CJK.test(line)) return Array.from(line).reduce<string[]>((out, ch) => {
    if(/\s/.test(ch)){ out.push(' '); return out; }
    if(!CJK.test(ch) && out.length && !CJK.test(out[out.length - 1]) && out[out.length - 1] !== ' '){ out[out.length - 1] += ch; return out; }
    out.push(ch); return out;
  }, []);
  return line.split(/(\s+)/).filter(w => w.length).map(w => (/^\s+$/.test(w) ? ' ' : w));
}

/** A line's width in Latin letters: a Chinese / Japanese / Korean character is about two. */
export function textWidth(line: string): number {
  let w = 0;
  for(const ch of line) w += CJK.test(ch) ? 2 : 1;
  return w;
}

/** The word shown large behind a pair of lines: the last two characters of a Chinese / Japanese / Korean line,
 *  the last word of any other (punctuation dropped). */
export function keyWord(line: string): string {
  const words = tokens(line).map(t => t.replace(/[\p{P}\p{S}]/gu, '')).filter(t => t && t !== ' ');
  if(!words.length) return '';
  const last = words[words.length - 1];
  if(CJK.test(last)) return words.filter(w => CJK.test(w)).slice(-2).join('');
  return last.length > 8 ? '' : last;              // a long word would fill the screen
}

const APPS:[RegExp, string, string][] = [
  [/applemusic/i, 'Apple Music', 'Apple Music'], [/spotify/i, 'Spotify', 'Spotify'],
  [/qqmusic/i, 'QQ音乐', 'QQ Music'], [/cloudmusic|netease/i, '网易云音乐', 'NetEase Cloud Music'],   // i18n-ok: [zh, en] for tr() below
  [/kugou/i, '酷狗音乐', 'Kugou Music'], [/kuwo/i, '酷我音乐', 'Kuwo Music'],                           // i18n-ok: [zh, en] for tr() below
  [/msedge/i, 'Edge', 'Edge'], [/chrome/i, 'Chrome', 'Chrome'], [/brave/i, 'Brave', 'Brave'], [/firefox/i, 'Firefox', 'Firefox'],
  [/zunemusic|media\.player/i, '媒体播放器', 'Media Player'], [/foobar/i, 'foobar2000', 'foobar2000'], [/vlc/i, 'VLC', 'VLC'],   // i18n-ok: [zh, en] for tr() below
];
export function appName(id: string): string {
  for(const [re, zh, en] of APPS) if(re.test(id)) return tr(zh, en);
  return id.replace(/!.*$/, '').replace(/\.exe$/i, '').replace(/_[a-z0-9]{13}$/i, '').split('.').pop() || id;
}

// ---- cover colours ----
/** The stage's colours: c1 the main colour, c2 a second one for the moving light, c3 a deep shade for depth. */
export interface Palette { c1: string; c2: string; c3: string }
const paletteCache = new Map<string, Palette>();
function hsl(r: number, g: number, b: number): [number, number, number] {
  r /= 255; g /= 255; b /= 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
  if(mx === mn) return [0, 0, l];
  const d = mx - mn, s = l > .5 ? d / (2 - mx - mn) : d / (mx + mn);
  const h = mx === r ? (g - b) / d + (g < b ? 6 : 0) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, s, l];
}
const css = (h: number, s: number, l: number): string =>
  `hsl(${Math.round(((h % 360) + 360) % 360)} ${Math.round(s * 100)}% ${Math.round(l * 100)}%)`;
/** A palette around one hue: white lyrics read well on c1; c2 is a lighter neighbour, c3 a deep shade. */
export function paletteOf(h: number, s: number, h2: number | null = null, s2: number | null = null): Palette {
  return {c1: css(h, s, .42), c2: css(h2 ?? h + 32, Math.min(.95, (s2 ?? s) * 1.05), .58), c3: css(h - 12, Math.min(.9, s * .95), .13)};
}
export function paletteOfHex(hex: string): Palette {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if(!m) return FALLBACK_PALETTE;
  const [h, s] = hsl(parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16));
  return paletteOf(h, Math.max(.15, s));
}
export const FALLBACK_PALETTE: Palette = paletteOf(212, .76);
/** The cover's colours.  Hues are counted on a small copy of the image, weighted by saturation, so a big grey
 *  area does not win over the colour that stands out; the second colour is the strongest hue at least 40°
 *  away from the first (or a neighbour of it).  A black-and-white cover gives a steel blue. */
export function artPalette(url: string): Promise<Palette | null> {
  const hit = paletteCache.get(url);
  if(hit) return Promise.resolve(hit);
  return new Promise(resolve => {
    const img = new Image();
    img.onload = () => {
      try{
        const c = document.createElement('canvas'); c.width = c.height = 32;
        const g = c.getContext('2d', {willReadFrequently: true})!;
        g.drawImage(img, 0, 0, 32, 32);
        const px = g.getImageData(0, 0, 32, 32).data;
        const bins = new Float64Array(36), sat = new Float64Array(36);
        for(let i = 0; i < px.length; i += 4){
          const [h, s, l] = hsl(px[i], px[i + 1], px[i + 2]);
          const w = s * (1 - Math.abs(l - .5) * 1.6);
          if(w <= .08) continue;
          const k = Math.floor(h / 10) % 36;
          bins[k] += w; sat[k] += s * w;
        }
        const score = (k: number): number => bins[k] + .5 * (bins[(k + 35) % 36] + bins[(k + 1) % 36]);
        let best = -1, bw = 0;
        for(let k = 0; k < 36; k++) if(score(k) > bw){ bw = score(k); best = k; }
        let out: Palette;
        if(best < 0 || bw < 3){
          out = paletteOf(220, .2, 200, .28);
        }else{
          let second = -1, sw = 0;
          for(let k = 0; k < 36; k++){
            const apart = Math.min(Math.abs(k - best), 36 - Math.abs(k - best));
            if(apart >= 4 && score(k) > sw){ sw = score(k); second = k; }
          }
          const s1 = Math.min(.85, Math.max(.5, sat[best] / bins[best]));
          const useSecond = second >= 0 && sw >= bw * .2;
          out = paletteOf(best * 10 + 5, s1, useSecond ? second * 10 + 5 : null,
                          useSecond ? Math.min(.85, Math.max(.45, sat[second] / Math.max(bins[second], 1e-9))) : null);
        }
        paletteCache.set(url, out);
        resolve(out);
      }catch{ resolve(null); }
    };
    img.onerror = () => resolve(null);
    img.crossOrigin = 'anonymous';             // the desktop client's page reads pixels of the service's image
    img.src = url;
  });
}
