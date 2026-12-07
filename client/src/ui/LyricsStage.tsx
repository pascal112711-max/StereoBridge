// Lyrics on water.  A playing device fills its screen with the song: a water surface in the colours of the
// cover (or one picked in the control panel), rings spreading in from both ends, and the lyrics two lines at a
// time - the pair's first line, then the second as it is sung, with its last word large and blurred behind them.
// Each beat lets a drop fall on the water, at the moment this device's own speaker plays it.
//
// The water is drawn by the GPU (water.ts: one draw call 30 times a second).  The words move by CSS animations
// of transform / opacity, run by the compositor; the main thread, where this device's audio callback runs, does
// no other per-frame work.
import { useEffect, useMemo, useRef, useState, type CSSProperties, type MutableRefObject, type ReactElement } from 'react';
import { useTr } from '../i18n';
import { heardServerMs, onBeat, sendFx } from '../engine/engine';
import { useApp, type NowPlaying } from '../engine/store';
import { Icon, Range, Segmented, Switch, useLive } from './controls';
import { FALLBACK_PALETTE, appName, artPalette, keyWord, lineAt, paletteOfHex, songPos, textWidth, tokens, type Palette } from './lyrics';
import { startWater, type Water } from './water';

/** The stage's colours: from the control panel's choice, else from the cover, else a deep blue. */
export function usePalette(np: NowPlaying | null): {pal: Palette; fromCover: boolean} {
  const art = (np && np.track && np.track.art) || null;
  const bg = (np && np.fx && np.fx.bg) || 'auto';
  const [cover, setCover] = useState<Palette | null>(null);
  useEffect(() => {
    let live = true;
    setCover(null);
    if(art) artPalette(art).then(p => { if(live) setCover(p); });
    return () => { live = false; };
  }, [art]);
  if(bg !== 'auto') return {pal: paletteOfHex(bg), fromCover: false};
  return {pal: cover || FALLBACK_PALETTE, fromCover: !!cover};
}
const palVars = (p: Palette): CSSProperties =>
  ({['--c1' as string]: p.c1, ['--c2' as string]: p.c2, ['--c3' as string]: p.c3, ['--ly-bg' as string]: p.c1});

function useLatest<T>(v: T): MutableRefObject<T> { const r = useRef(v); r.current = v; return r; }

/** The index of the line this device is hearing, re-checked 8 times a second (a render only when it changes). */
function useLineIndex(np: NowPlaying | null, delayMs: number): number {
  const lines = np && np.lines;
  const npRef = useLatest(np), delayRef = useLatest(delayMs);
  const [idx, setIdx] = useState(-1);
  useEffect(() => {
    if(!lines || !lines.length){ setIdx(-1); return; }
    const tick = (): void => {
      const p = songPos(npRef.current, delayRef.current);
      setIdx(p === null ? -1 : lineAt(lines, p));
    };
    tick();
    const id = setInterval(tick, 120);
    return () => clearInterval(id);
  }, [lines, npRef, delayRef]);
  return idx;
}

/** One lyric line: its characters gather in from wider spacing, then light up one after another as it is sung. */
function Line({text, start, end, np, delayMs}: {text: string; start: number; end: number; np: NowPlaying; delayMs: number}) {
  const toks = useMemo(() => tokens(text), [text]);
  const [on, setOn] = useState(false);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const elapsed = useMemo(() => Math.max(0, (songPos(np, delayMs) ?? start) - start), [text, start]);
  useEffect(() => {
    let b = 0;
    const a = requestAnimationFrame(() => { b = requestAnimationFrame(() => setOn(true)); });
    return () => { cancelAnimationFrame(a); cancelAnimationFrame(b); };
  }, []);
  const words = toks.filter(t => t !== ' ').length;
  const span = Math.max(400, Math.min((end - start) * 0.8, words * 420));
  const step = words > 1 ? span / words : 0;
  const mid = (toks.length - 1) / 2;
  let k = 0;
  const word = (t: string, i: number): ReactElement =>
    <span key={i} className="ly-w" style={{transitionDelay: Math.round(Math.max(0, (k++) * step - elapsed)) + 'ms'}}>
      <span className="ly-g" style={{['--o' as string]: ((i - mid) * 0.34).toFixed(2) + 'em'}}>{t}</span>
    </span>;
  // Chinese / Japanese / Korean lines are split by spaces into phrases: a long line wraps between phrases, not
  // in the middle of one (every character is its own box, so the browser would break anywhere)
  const phrases: {i: number; t: string}[][] = [[]];
  toks.forEach((t, i) => { if(t === ' ') phrases.push([]); else phrases[phrases.length - 1].push({i, t}); });
  const byPhrase = phrases.length > 1 && toks.some(t => textWidth(t) > 1);
  return (
    <p className={'ly-line' + (on ? ' ly-on' : '')}>
      {byPhrase
        ? phrases.map((ph, j) => <span key={'ph' + j}>{j > 0 && ' '}
            <span className={textWidth(ph.map(x => x.t).join('')) <= 24 ? 'ly-ph' : undefined}>{ph.map(x => word(x.t, x.i))}</span></span>)
        : toks.map((t, i) => (t === ' ' ? <span key={i}> </span> : word(t, i)))}
    </p>
  );
}

/** Lines that are sung (not blank), and each one's place among them: the pairs are formed from these. */
function useSung(lines: [number, string][] | null): {sung: number[]; rank: Map<number, number>} {
  return useMemo(() => {
    const sung: number[] = [], rank = new Map<number, number>();
    (lines || []).forEach((l, i) => { if(l[1].trim()){ rank.set(i, sung.length); sung.push(i); } });
    return {sung, rank};
  }, [lines]);
}

function Lyrics({np, delayMs}: {np: NowPlaying; delayMs: number}) {
  const tr = useTr();
  const idx = useLineIndex(np, delayMs);
  const t = np.track!;
  const lines = np.lines;
  const {sung, rank} = useSung(lines);
  // the pair on screen, and the one before it, which sinks away while the new one surfaces
  const shown = useRef<{key: string; texts: string[]; long: boolean} | null>(null);
  const leaving = useRef<{key: string; texts: string[]; long: boolean} | null>(null);
  const show = (key: string, texts: string[], node: ReactElement, long = false): ReactElement => {
    if(shown.current && shown.current.key !== key) leaving.current = shown.current;
    shown.current = {key, texts, long};
    const out = leaving.current && leaving.current.key !== key ? leaving.current : null;
    return (
      <div className="ly-text">
        {out && <div className={'ly-pair ly-out' + (out.long ? ' ly-long' : '')} key={'out' + out.key} aria-hidden="true">
          {out.texts.map((x, i) => <p key={i} className="ly-line">{x}</p>)}</div>}
        {node}
      </div>
    );
  };
  if(!lines || !lines.length || idx < 0){
    const sub = !lines || !lines.length
      ? (np.lyrics === 'loading' ? tr('正在查找歌词…', 'Looking for the lyrics…')
        : np.lyrics === 'missing' ? tr('没有找到同步歌词', 'No synced lyrics found') : t.artist)
      : t.artist;
    return show('title', [], <div className="ly-pair" key="title"><p className="ly-title">{t.title}</p><p className="ly-sub">{sub}</p></div>);
  }
  const r = rank.get(idx);
  if(r === undefined){
    // a blank line: the music between verses
    return show('rest' + idx, [], <div className="ly-pair" key={'rest' + idx}><p className="ly-note">♪</p></div>);
  }
  const a = sung[r - (r % 2)], b = sung[r - (r % 2) + 1] as number | undefined;
  // a second line that comes much later belongs to the next part of the song: show the first one alone
  const pairB = b !== undefined && lines[b][0] - lines[a][0] < 12000 ? b : null;
  const endOf = (i: number): number => (i + 1 < lines.length ? lines[i + 1][0] : lines[i][0] + 6000);
  const ghost = keyWord(lines[pairB ?? a][1]);
  const bOn = pairB !== null && idx >= pairB;
  // long lines (most languages written with spaces) get a smaller size, so a pair keeps to two or three rows
  const long = Math.max(textWidth(lines[a][1]), pairB !== null ? textWidth(lines[pairB][1]) : 0) > 30;
  return show('p' + a, bOn ? [lines[a][1], lines[pairB!][1]] : [lines[a][1]], (
    <div className={'ly-pair' + (long ? ' ly-long' : '')} key={'p' + a}>
      {ghost && <p className="ly-ghost" aria-hidden="true">{ghost}</p>}
      <Line text={lines[a][1]} start={lines[a][0]} end={endOf(a)} np={np} delayMs={delayMs} />
      {bOn ? <Line key={'b' + pairB} text={lines[pairB!][1]} start={lines[pairB!][0]} end={endOf(pairB!)} np={np} delayMs={delayMs} />
        // the second line's place is kept from the start, so the first one does not move when it comes
        : pairB !== null && <p className="ly-line ly-wait" aria-hidden="true">{lines[pairB][1]}</p>}
    </div>
  ), long);
}

/** Rings drawn by CSS, for a browser without WebGL. */
function CssRings() {
  return (
    <>
      {['left', 'right'].map(side => (
        <div key={side} className={'ly-rings ' + side} aria-hidden="true">
          {[0, 1, 2, 3, 4, 5].map(i => <i key={i} className="ly-ring" style={{['--i' as string]: i}} />)}
        </div>))}
    </>
  );
}

export function LyricsStage() {
  const tr = useTr();
  const np = useApp(s => s.np);
  const running = useApp(s => s.running), sessionRole = useApp(s => s.sessionRole);
  const delayMs = useApp(s => s.delayMs), fxPref = useApp(s => s.fxPref);
  const [closedFor, setClosedFor] = useState<string | null>(null);
  const [noGl, setNoGl] = useState(false);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const waterRef = useRef<Water | null>(null);
  const {pal} = usePalette(np);
  const palRef = useLatest(pal);
  const t = np && np.track, fx = np && np.fx;
  const key = t ? t.app + '\n' + t.title + '\n' + t.artist : '';
  const playingDevice = running && !!sessionRole && sessionRole !== 'CONTROL';
  const wanted = playingDevice && !!t && !!fx && (fx.lyrics || fx.flash);
  const show = wanted && closedFor !== key;
  const still = fxPref === 'off';                  // the user asked for a still page
  const stillRef = useLatest(still);
  const dropsOn = show && !!fx && fx.flash && !still;
  const level = useLatest(fx ? fx.flash_level : 0.6);

  useEffect(() => {
    if(!show || noGl || !canvasRef.current) return;
    const w = startWater(canvasRef.current, palRef.current, stillRef.current, () => setNoGl(true));
    if(!w){ setNoGl(true); return; }
    waterRef.current = w;
    return () => { w.destroy(); waterRef.current = null; };
  }, [show, noGl, palRef, stillRef]);
  useEffect(() => { waterRef.current?.setPalette(pal); }, [pal]);
  useEffect(() => { waterRef.current?.setStill(still); }, [still]);

  useEffect(() => {
    if(!dropsOn) return;
    const timers = new Set<number>();
    const off = onBeat(b => {
      const heard = heardServerMs();
      if(heard === null) return;
      const wait = b.ms - heard;                 // when this device's speaker plays that beat
      if(wait < -120 || wait > 4000) return;
      const id = window.setTimeout(() => {
        timers.delete(id);
        const s = level.current * (0.35 + 0.65 * b.s);
        if(s > 0.01) waterRef.current?.drop(s);
      }, Math.max(0, wait));
      timers.add(id);
    });
    return () => { off(); timers.forEach(id => clearTimeout(id)); };
  }, [dropsOn, level]);

  if(!wanted || !np || !t || !fx) return null;
  if(!show){
    return <button type="button" className="ly-reopen" style={palVars(pal)} onClick={() => setClosedFor(null)}>
      ♪ {tr('歌词', 'Lyrics')}</button>;
  }
  return (
    <div className={'ly-stage' + (still ? ' ly-still' : '')} style={palVars(pal)} role="dialog"
         aria-label={tr('歌词与水波', 'Lyrics on water')}>
      {noGl ? <CssRings /> : <canvas ref={canvasRef} className="ly-canvas" aria-hidden="true" />}
      <div className="ly-meta">
        {t.art && <img src={t.art} alt="" />}
        <span>{t.title}{t.artist ? ' · ' + t.artist : ''}</span>
      </div>
      <div className="ly-textwrap">{fx.lyrics && <Lyrics np={np} delayMs={delayMs} />}</div>
      <button type="button" className="ly-close" aria-label={tr('关闭歌词', 'Close the lyrics')}
              onClick={() => setClosedFor(key)}>×</button>
    </div>
  );
}

/** Control panel: what is playing, a preview, and the lyrics-on-water settings for every device. */
export function NowPlayingCard() {
  const tr = useTr();
  const np = useApp(s => s.np), delayMs = useApp(s => s.delayMs);
  const {pal, fromCover} = usePalette(np);
  const idx = useLineIndex(np, delayMs);
  const fx = np && np.fx;
  const t = np && np.track;
  const level = Math.round((fx ? fx.flash_level : 0.6) * 100);
  const [levelShown, levelLive] = useLive(level);
  const picked = useRef(level);
  const shift = fx ? fx.lyrics_ms || 0 : 0;
  const [shiftShown, shiftLive] = useLive(shift);
  const pickedShift = useRef(shift);
  const [custom, setCustom] = useState('#1d6fd8');
  if(!np || !fx) return null;
  const mode = fx.bg === 'auto' ? 'auto' : 'custom';
  const status = !np.available
    ? tr('无法读取电脑正在播放的歌曲：', 'Cannot read what the PC plays: ') + (np.reason || '')
    : !t ? tr('电脑现在没有在放音乐（支持 Apple Music、Spotify、QQ 音乐、网易云音乐、浏览器等会在 Windows 音量浮窗里显示歌名的播放器）。',
              'The PC is not playing music (Apple Music, Spotify, browsers and other players that show the song in the Windows volume flyout work).')
    : np.lyrics === 'loading' ? tr('正在查找歌词…', 'Looking for the lyrics…')
    : np.lyrics === 'found' ? tr(`已找到同步歌词（${np.lines ? np.lines.length : 0} 行）`, `Synced lyrics found (${np.lines ? np.lines.length : 0} lines)`)
    : np.lyrics === 'missing' ? tr('没有找到这首歌的同步歌词，设备上只显示歌名', 'No synced lyrics for this song: devices show the title')
    : np.lyrics === 'off' ? tr('在线查找歌词已关闭', 'Online lyrics lookup is off') : '';
  const line = np.lines && idx >= 0 ? np.lines[idx][1] : '';
  return (
    <div className="card np-card ctl-shared">
      <div className="card-head"><h2>{tr('歌词与水波', 'Lyrics on water')}</h2><span className="aux">{tr('测试功能', 'experimental')}</span></div>
      <div className="np-now">
        {t && t.art ? <img className="np-art" src={t.art} alt="" /> : <span className="np-art empty">♪</span>}
        <div className="np-t">
          <b>{t ? t.title : tr('没有正在播放的歌曲', 'Nothing playing')}</b>
          <span>{t ? [t.artist, appName(t.app), t.playing ? '' : tr('已暂停', 'paused')].filter(Boolean).join(' · ') : ''}</span>
        </div>
      </div>
      <p className="hint" role="status">{status}</p>
      {t && <p className="np-preview" style={palVars(pal)}>{line.trim() || t.title}</p>}
      <div className="sep" />
      <label className="sw-row"><span className="sw-text">{tr('在设备上显示歌词', 'Show lyrics on the devices')}
        <span className="sw-state">{tr('正在播放的设备会全屏显示，逐字亮起', 'Playing devices go full screen, word by word')}</span></span>
        <Switch id="fxLyrics" checked={fx.lyrics} remote onChange={(v) => sendFx({lyrics: v})} /></label>
      <div className="row"><label htmlFor="fxShift">{tr('歌词时间微调', 'Lyrics timing')}</label>
        <output htmlFor="fxShift">{shiftShown === 0 ? tr('不调整', 'as timed')
          : (shiftShown > 0 ? '+' : '') + (shiftShown / 1000).toFixed(2) + tr(' 秒', ' s')}</output></div>
      <Range id="fxShift" min={-2000} max={2000} step={50} value={shift} bipolar ariaLabel={tr('歌词时间微调', 'Lyrics timing')}
             onInput={(v) => { shiftLive(v); pickedShift.current = v; }}
             onCommit={() => sendFx({lyrics_ms: pickedShift.current})} />
      <div className="btns"><button type="button" className="btn" id="fxShiftReset" disabled={shift === 0}
        onClick={() => { shiftLive(0); pickedShift.current = 0; sendFx({lyrics_ms: 0}); }}><Icon id="i-reset" />{tr('归零', 'Reset')}</button></div>
      <p className="hint">{tr('歌词比歌声早就往右拖（推后），晚就往左拖（提前），所有设备一起生效。做过麦克风「自动校准」后，设备的实际播放延迟已自动算进去。',
        "Lyrics ahead of the singing: drag right (later); behind it: drag left (earlier). Applies to every device. After a microphone Auto calibrate, the devices' measured delay is already counted.")}</p>
      <div className="sep" />
      <label className="sw-row"><span className="sw-text">{tr('跟着节拍落下水滴', 'A drop on every beat')}
        <span className="sw-state">{tr('每个节拍都在水面上荡开一圈涟漪', 'Each beat sends a ring across the water')}</span></span>
        <Switch id="fxFlash" checked={fx.flash} remote onChange={(v) => sendFx({flash: v})} /></label>
      <div className="row"><label htmlFor="fxLevel">{tr('涟漪强度', 'Ripple strength')}</label><output>{levelShown + '%'}</output></div>
      <Range id="fxLevel" min={0} max={100} step={5} value={level} ariaLabel={tr('涟漪强度', 'Ripple strength')}
             onInput={(v) => { levelLive(v); picked.current = v; }}
             onCommit={() => sendFx({flash_level: picked.current / 100})} />
      <div className="row"><label>{tr('背景颜色', 'Background')}</label></div>
      <div className="np-bg">
        <Segmented id="fxBg" value={mode} onChange={(v) => sendFx({bg: v === 'auto' ? 'auto' : custom})}
                   options={[{value: 'auto', label: tr('跟随歌曲封面', 'From the cover')}, {value: 'custom', label: tr('自选', 'Custom')}]} />
        <input type="color" aria-label={tr('自选背景颜色', 'Custom background colour')}
               value={mode === 'custom' ? fx.bg : custom}
               onChange={(e) => { setCustom(e.target.value); sendFx({bg: e.target.value}); }} />
      </div>
      {mode === 'auto' && fromCover && <p className="hint">{tr('从封面取的颜色见上方预览。', 'The colours taken from the cover are shown in the preview above.')}</p>}
      <label className="sw-row"><span className="sw-text">{tr('在线查找歌词', 'Look up lyrics online')}
        <span className="sw-state">{tr('会把歌名和歌手发给 lrclib.net，查不到时再发给网易云音乐、QQ 音乐和酷狗', 'Sends the title and artist to lrclib.net, and when it has nothing, to NetEase Cloud Music, QQ Music and Kugou')}</span></span>
        <Switch id="fxOnline" checked={fx.online} remote onChange={(v) => sendFx({online: v})} /></label>
    </div>
  );
}
