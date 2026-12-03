// The control console: the room, the six channel strips, master volume, sync and tests, and the QR code
// that lets a phone join.  Shown in a browser tab that chose "Control panel" and in the Windows client.
import { useRef } from 'react';
import { srv, useTr } from '../i18n';
import { fmtTrim, hasLfe, send, sendSet, setDelay } from '../engine/engine';
import { OPTIONAL, ROLES, isPair, PAIRS, roleLabel, roleName, type Channel } from '../engine/roles';
import { useApp, type CtlState, type DeviceInfo, type LocalCentre } from '../engine/store';
import { RoomCard } from '../room/RoomCard';
import { Icon, Range, Switch, useLive } from './controls';
import { ConnectButton, SourceBanner, Tips, cls } from './shared';
import { NowPlayingCard } from './LyricsStage';

type Tr = (zh: string, en: string) => string;
const ms = (v: number | null | undefined): string => v == null ? '—' : Math.round(v) + ' ms';
function emptyStat(tr: Tr): string { return tr('往返 — · 余量 — · 卡顿 —', 'RTT — · buffer — · dropouts —'); }
function devicesOf(ctl: CtlState | null, ch: Channel): DeviceInfo[] {
  return ((ctl && ctl.devices) || []).filter(d => d.role === ch || (isPair(d.role) && PAIRS[d.role].includes(ch)));
}

/** One channel: who plays it, how loud, how late, and whether a signal for it exists at all. */
function ChannelCard({ch}: {ch: Channel}) {
  const tr = useTr();
  const ctl = useApp(s => s.ctl), level = useApp(s => s.levels[ch]), bassRedirect = useApp(s => s.bassRedirect);
  const s = ctl && ctl.settings;
  const devs = devicesOf(ctl, ch);
  const optional = OPTIONAL.includes(ch);
  let dot = !ctl || optional ? '' : 'bad', text = tr('未连接', 'Not connected');
  if(ctl){
    if(ch === 'FC') text = tr('未连接（可选，没有它时中置混进前左/前右）', 'Not connected (optional; without it the centre is mixed into FL/FR)');
    if(ch === 'LFE') text = tr('未连接（可选，接低音音箱的设备）', 'Not connected (optional; a device with a subwoofer)');
    const rearBlind = ctl.source && !ctl.source.real_surround;
    const multi = ctl.source && (ctl.source.layout === '5.1' || ctl.source.layout === '7.1');
    if(devs.length){
      const isPlaying = devs.some(d => d.code === 'playing' || d.state === '播放中');   // i18n-ok: protocol value of old pages
      dot = isPlaying ? 'ok' : 'warn';
      text = devs.map(d => (d.label || tr('设备', 'Device')) + (isPair(d.role) ? tr('（' + roleLabel(d.role) + '）', ' (' + roleLabel(d.role).toLowerCase() + ')') : '') + ' · ' + d.ip).join(tr('；', '; '));
    }
    if(rearBlind && (ch === 'SL' || ch === 'SR')){
      if(dot === 'ok') dot = 'warn';
      text += ' · ' + tr('无信号：电脑只输出立体声', 'no signal: the PC only outputs stereo');
    }
    if(ch === 'FC' && devs.length && ctl.source && !multi){
      if(dot === 'ok') dot = 'warn';
      text += tr(' · 无信号：输入里没有中置声道（需要 5.1/7.1）', ' · no signal: the input has no centre channel (needs 5.1/7.1)');
    }
    if(ch === 'LFE' && devs.length && ctl.source && !hasLfe(ctl.source) && !bassRedirect){
      if(dot === 'ok') dot = 'warn';
      text += tr(' · 无信号：输入里没有 LFE（需要 5.1/7.1，或开启低音管理）', ' · no signal: the input has no LFE (needs 5.1/7.1, or turn bass management on)');
    }
  }
  const gain = Math.round((s && s.gain[ch] !== undefined ? s.gain[ch] : 1) * 100);
  const trim = (s && s.trim[ch]) || 0;
  const muted = !!(s && s.mute && s.mute[ch]);
  const [volShown, volLive] = useLive(gain);
  const [trimShown, trimLive] = useLive(trim);
  const d = devs[0];
  const lim = ctl && ctl.limit && ctl.limit[ch] >= 1 ? tr(` · 限幅 −${Math.round(ctl.limit[ch])} dB`, ` · limiter −${Math.round(ctl.limit[ch])} dB`) : '';
  return (
    <div className={cls('ch', !devs.length && 'absent')} data-ch={ch}>
      <div className="ch-head"><b>{ch}</b><span>{roleName(ch)}</span><i className={'dot ' + dot} /></div>
      <div className="ch-dev">{text}</div>
      <div className="vu" aria-hidden="true"><i style={{transform: `scaleX(${Math.min(1, Math.sqrt(level))})`}} /></div>
      <div className="row"><label>{tr('音量', 'Volume')}</label><output>{volShown + '%'}</output></div>
      <Range min={0} max={150} step={1} value={gain} dataK="vol" ariaLabel={tr(roleName(ch) + '音量', roleName(ch) + ' volume')}
             onInput={(v) => { volLive(v); sendSet({gain: {[ch]: v / 100}}); }} />
      <div className="row"><label>{tr('补偿', 'Offset')}</label><output>{fmtTrim(trimShown)}</output></div>
      <Range min={-300} max={300} step={1} value={trim} bipolar dataK="trim" ariaLabel={tr(roleName(ch) + '延迟补偿', roleName(ch) + ' delay offset')}
             onInput={(v) => { trimLive(v); sendSet({trim: {[ch]: v}}); }} />
      {ch === 'LFE' && (
        <>
          <label className="sw-row"><span className="bass-label">{tr('低音管理', 'Bass management')}</span>
            <Switch dataK="bass" checked={bassRedirect} remote onChange={(v) => send({type: 'set', bass: v})} /></label>
          <p className="hint bass-hint">{tr('开启时，各声道 120 Hz 以下的低音也送到低音炮（AV 功放的标准做法），普通立体声也有低音；关闭时只播放 5.1 / 7.1 里的 LFE 声道。',
                                           'When on, the bass below 120 Hz of every channel also goes to the subwoofer (what an AV receiver does), so plain stereo has bass too; when off, it only plays the LFE channel of 5.1 / 7.1.')}</p>
        </>
      )}
      {ch === 'FC' && ctl && ctl.local && ctl.local.available && <LocalCentreRow local={ctl.local} />}
      <div className="ch-btns">
        <button type="button" className={cls('btn', muted && 'warn-on')} data-act="mute" aria-pressed={muted}
                onClick={() => send({type: 'set', mute: {[ch]: !muted}})}>{muted ? tr('已静音', 'Muted') : tr('静音', 'Mute')}</button>
        <button type="button" className="btn" data-act="test" onClick={() => send({type: 'test', role: ch})}>{tr('测试', 'Test')}</button>
      </div>
      <div className="ch-stat">{d
        ? tr(`往返 ${ms(d.rtt)} · 余量 ${ms(d.ahead)} · 输出 ${ms(d.latency)} · 卡顿 ${d.glitches}${lim}`,
             `RTT ${ms(d.rtt)} · buffer ${ms(d.ahead)} · output ${ms(d.latency)} · dropouts ${d.glitches}${lim}`)
        : emptyStat(tr)}</div>
    </div>
  );
}

/** The centre on this PC's own sound card, played by the service itself (no browser page needed). */
function LocalCentreRow({local}: {local: LocalCentre}) {
  const tr = useTr();
  const outputs = local.outputs || [];
  const choice = local.choice || '';
  const err = srv(local, 'error');
  return (
    <>
      <label className="sw-row"><span className="bass-label">{tr('电脑本机播放', 'Play on this PC')}</span>
        <Switch dataK="localfc" checked={!!local.on} remote onChange={(v) => send({type: 'set', local_fc: v})} /></label>
      {local.on && (
        <select className="local-out" data-k="localdev" value={outputs.includes(choice) ? choice : ''}
                aria-label={tr('本机播放中置用的声卡', 'Sound card for the centre on this PC')}
                onChange={(e) => send({type: 'set', local_fc_device: e.target.value})}>
          <option value="">{tr('自动（真实扬声器，不是被捕获的声卡）', 'Automatic (real speakers, not the captured card)')}</option>
          {outputs.map(n => <option key={n} value={n}>{n}</option>)}
        </select>
      )}
      <p className={cls('hint bass-hint', err && 'bad')}>{err
        ? err
        : local.on && local.device
          ? tr(`服务直接在“${local.device}”上播放中置，不用打开网页。`, `The service plays the centre on “${local.device}” itself, no page needed.`)
          : tr('由 exe 直接在电脑的声卡上播放中置，和手机一样同步、可校准。不会用正在被捕获的声卡（那会产生回声）。',
               'The exe plays the centre on a sound card of this PC itself, in sync and calibrated like the phones. Never on the card being captured (that would echo).')}</p>
    </>
  );
}

function MasterCard() {
  const tr = useTr();
  const s = useApp(st => st.ctl && st.ctl.settings);
  const master = Math.round((s && typeof s.master === 'number' ? s.master : 1) * 100);
  const allMuted = !!(s && s.master_mute);
  const [shown, live] = useLive(master);
  return (
    <div className="card ctl-shared ctl-master">
      <div className="card-head"><h2>{tr('总音量', 'Master volume')}</h2><span className="aux">{tr('同时控制所有声道', 'all channels')}</span></div>
      <div className="big-row">
        <output id="ctlMasterOut" className="big-value" htmlFor="ctlMasterVol">{shown + '%'}</output>
        <button type="button" className={cls('btn', allMuted && 'warn-on')} id="ctlMasterMute" aria-pressed={allMuted}
                onClick={() => send({type: 'set', master_mute: !allMuted})}>{allMuted ? tr('已全部静音（点击恢复）', 'All muted (click to restore)') : tr('全部静音', 'Mute all')}</button>
      </div>
      <Range id="ctlMasterVol" min={0} max={150} step={1} value={master} ariaLabel={tr('总音量', 'Master volume')}
             onInput={(v) => { live(v); sendSet({master: v / 100}); }} />
      <p className="hint">{tr('总音量会按比例同时调整所有声道，各声道之间调好的音量差别不变。每个声道的音量条仍可单独微调。',
                              'The master volume scales every channel together, so the balance you set between them stays the same. Each channel\'s own slider still fine-tunes it.')}</p>
    </div>
  );
}

/** VLC / mpv get their audio advanced by the A/V figure automatically (player_sync.py in the service). */
function PlayersRow() {
  const tr = useTr();
  const p = useApp(s => s.ctl && s.ctl.players);
  const set = useApp(s => !!(s.ctl && s.ctl.settings && s.ctl.settings.vlc_password_set));
  if(!p) return null;
  const word = (st: string | undefined, app: string): string => st === 'ok'
    ? tr(`${app}：已自动提前 ${p.applied_ms ?? 0} ms`, `${app}: audio advanced by ${p.applied_ms ?? 0} ms`)
    : st === 'auth' ? tr(`${app}：网页界面密码不对或没填`, `${app}: web interface password wrong or missing`)
    : tr(`${app}：未检测到（没打开，或没开启控制接口）`, `${app}: not found (not running, or its control interface is off)`);
  const savePw = (el: HTMLInputElement): void => {
    if(el.value){ send({type: 'set', vlc_password: el.value}); el.value = ''; }
  };
  return (
    <>
      <label className="sw-row">
        <span className="sw-text">{tr('自动设置播放器（VLC / mpv）', 'Set the player automatically (VLC / mpv)')}
          <span className="sw-state">{tr('把播放器的音频提前量自动设成上面的值，缓冲变化或换片时自动跟上', 'Keeps the player\'s audio advanced by the value above, also after a buffer change or a new file')}</span></span>
        <Switch dataK="players" checked={!!p.on} remote onChange={(v) => send({type: 'set', player_sync: v})} />
      </label>
      {p.on && (
        <>
          <p className="status-line" data-k="playerStatus">{word(p.vlc, 'VLC') + tr('；', '; ') + word(p.mpv, 'mpv')}</p>
          <input className="text-in" type="password" autoComplete="off" data-k="vlcpw"
                 placeholder={set ? tr('VLC 网页界面密码：已保存（输入可更换）', 'VLC web interface password: saved (type to change)') : tr('VLC 网页界面密码', 'VLC web interface password')}
                 aria-label={tr('VLC 网页界面密码', 'VLC web interface password')}
                 onBlur={(e) => savePw(e.currentTarget)} onKeyDown={(e) => { if(e.key === 'Enter') savePw(e.currentTarget); }} />
          <details className="hint setup">
            <summary>{tr('怎么开启', 'How to set it up')}</summary>
            <p>{tr('VLC：工具 → 偏好设置 → 左下角“显示设置”选“全部” → 界面 → 主界面，勾选“Web”；再到 主界面 → Lua，在“Lua HTTP 密码”里填一个密码，保存后重启 VLC，把同样的密码填在上面。',
                   'VLC: Tools → Preferences → "Show settings: All" (bottom left) → Interface → Main interfaces, tick "Web"; then Main interfaces → Lua, enter a "Lua HTTP password", save, restart VLC and enter the same password above.')}</p>
            <p>{tr('mpv：在 mpv.conf 里加一行 ' + MPV_LINE + '，重启 mpv 即可。', 'mpv: add the line ' + MPV_LINE + ' to mpv.conf and restart mpv.')}</p>
          </details>
        </>
      )}
    </>
  );
}
const MPV_LINE = String.raw`input-ipc-server=\\.\pipe\mpvsocket`;

function SyncCard() {
  const tr = useTr();
  const delayMs = useApp(s => s.delayMs), autoBuf = useApp(s => s.autoBuf);
  const auto = useApp(s => s.ctl && s.ctl.auto), cal = useApp(s => s.ctl && s.ctl.calibration);
  let calMsg = srv(cal, 'message');
  if(cal && cal.status === 'done' && cal.detail && cal.detail.offsets_ms){
    calMsg += tr(' 实测相对偏差：', ' Measured relative offsets: ') +
      Object.entries(cal.detail.offsets_ms).map(([k, v]) => `${k} ${v > 0 ? '+' : ''}${v} ms`).join(tr('，', ', ')) + tr('。', '.');
  }
  const busy = !!cal && cal.status === 'running';
  const av = useApp(s => s.ctl && s.ctl.av);
  const avMs = av && typeof av.ms === 'number' ? av.ms : null;
  const presses = avMs === null ? 0 : Math.round(avMs / 50);
  return (
    <div className="card ctl-shared">
      <div className="card-head"><h2>{tr('同步与测试', 'Sync and test')}</h2></div>
      <div className="row"><label htmlFor="ctlDelay">{tr('共享播放缓冲', 'Shared playback buffer')}</label><output id="ctlDelayValue" htmlFor="ctlDelay">{delayMs + ' ms'}</output></div>
      <Range id="ctlDelay" min={220} max={1200} step={10} value={delayMs} onInput={(v) => setDelay(v, false)} />
      <label className="sw-row">
        <span className="sw-text">{tr('自动缓冲', 'Automatic buffer')}
          <span className="sw-state">{tr('持续卡顿时自动加大，不会自动调小：缓冲不变，播放器的音频提前量就不变。想要更小的缓冲可以手动拖动。', 'Raised on repeated dropouts, never lowered automatically: a steady buffer keeps the player\'s audio advance steady. Drag it down by hand for a smaller one.')}</span></span>
        <Switch id="ctlAuto" checked={autoBuf} remote onChange={(v) => send({type: 'set', auto: v})} />
      </label>
      <p id="autoNote" className="status-line" role="status">{auto ? srv(auto, 'note') : ''}</p>
      <div className="sep" />
      <div className="row"><label htmlFor="ctlAv">{tr('影音同步：播放器音频提前', 'A/V sync: advance the player\'s audio by')}</label>
        <output id="ctlAv">{avMs === null ? '—' : avMs + ' ms'}</output></div>
      <p id="avHint" className="hint">
        {av && av.calibrated
          ? tr('已按麦克风校准实测。', 'Measured by the microphone calibration. ')
          : tr('估算值（未做麦克风校准）；运行一次“自动校准”会更准。', 'Estimate (no microphone calibration yet); run Auto calibrate once for a measured value. ')}
        {tr(`看电影时，设备比电脑画面晚这么多出声。在播放器里把音频提前这个值，声画就能对上：VLC 按 J 键约 ${presses} 次（每次提前 50 ms）；其他播放器在“音频延迟 / 音频同步”里填 −${avMs ?? 0} ms。打开下面的“自动设置播放器”后，VLC / mpv 会自动设好并跟着变化。网页视频无法调整，只能调小共享缓冲。`,
            `When watching a film, the devices sound this much later than the PC's picture. Advance the player's audio by this much and picture and sound line up: in VLC press J about ${presses} times (50 ms each); other players: enter −${avMs ?? 0} ms under "audio delay / audio sync". With "Set the player automatically" below, VLC / mpv are set and kept in step for you. Video in a web page cannot be adjusted - only a smaller shared buffer helps there.`)}
      </p>
      <PlayersRow />
      <div className="sep" />
      <div className="btns">
        <button type="button" className="btn" id="ctlTestAll" onClick={() => send({type: 'test', role: 'ALL'})}><Icon id="i-wave" />{tr('依次测试所有声道', 'Test every channel in turn')}</button>
        <button type="button" className={cls('btn', busy && 'busy')} id="ctlCal" disabled={busy} onClick={() => send({type: 'calibrate'})}><Icon id="i-mic" />{tr('自动校准（电脑麦克风）', 'Auto calibrate (PC microphone)')}</button>
        <button type="button" className="btn" id="ctlReset" onClick={() => send({type: 'reset'})}><Icon id="i-reset" />{tr('音量与补偿归零', 'Reset volume and compensation')}</button>
      </div>
      <p id="calMsg" className="status-line" role="status" aria-live="polite">{calMsg}</p>
      <p className="hint">{tr('自动校准：把电脑放在听音位置，程序会让每个声道依次发出“滴”声，用电脑麦克风测出各设备的实际延迟差并自动补偿。测试声顺序为 前左 → 前右 → 后右 → 后左（连接了前中 / 低音炮时也包括它们，低音炮的测试音是 80 Hz 低音）。',
                              'Auto calibrate: put the PC at the listening position. Each channel beeps in turn, the PC microphone measures how late each device really is and compensates. The order is front left → front right → rear right → rear left (plus centre / subwoofer when connected; the subwoofer test is an 80 Hz bass tone).')}</p>
      <div className="sep" />
      <Metronome />
    </div>
  );
}

/** Every channel ticks at the same moment: a speaker that sounds early or late is heard at once, and its
 *  offset slider is nudged until all the ticks merge into one. */
function Metronome() {
  const tr = useTr();
  const m = useApp(s => s.ctl && s.ctl.metronome);
  const on = !!(m && m.on);
  const bpm = m && typeof m.bpm === 'number' ? m.bpm : 60;
  const [bpmShown, bpmLive] = useLive(bpm);
  const picked = useRef(bpm);
  return (
    <>
      <label className="sw-row">
        <span className="sw-text">{tr('节拍器（所有声道同时）', 'Metronome (all channels at once)')}
          <span className="sw-state">{tr('校准后用耳朵微调各声道的补偿', 'Fine-tune each channel\'s offset by ear after calibrating')}</span></span>
        <Switch id="ctlMetro" checked={on} remote onChange={(v) => send({type: 'metronome', on: v})} />
      </label>
      <div className="row"><label htmlFor="ctlBpm">{tr('速度', 'Tempo')}</label><output id="ctlBpmValue" htmlFor="ctlBpm">{bpmShown + ' BPM'}</output></div>
      <Range id="ctlBpm" min={30} max={240} step={5} value={bpm} ariaLabel={tr('节拍器速度', 'Metronome tempo')}
             onInput={(v) => { bpmLive(v); picked.current = v; }}
             onCommit={() => send({type: 'metronome', bpm: picked.current})} />
      <p className="hint">{tr('所有声道在同一时刻发出“嗒”声。站在听音位置听：哪个音箱的“嗒”比别的晚，就把它的“补偿”往左调（减小）；比别的早，就往右调（加大），直到所有声音合成干脆的一声。把其他声道静音，可以只对比两个声道。节拍器的音量跟随总音量和各声道音量；自动校准时它会暂停。',
                              'Every channel ticks at the same moment. Listen from your seat: if a speaker\'s tick comes later than the others, move its Offset to the left (smaller); if earlier, to the right (larger), until all of them merge into one crisp tick. Mute the other channels to compare just two. The ticks follow the master and channel volumes, and pause during Auto calibrate.')}</p>
    </>
  );
}

// "Scan to join": QR codes come from the service (it knows the PC's LAN addresses; only the control
// panel receives them).  Drawn as SVG - no network needed.
export function JoinCard() {
  const tr = useTr();
  const join = useApp(s => s.join);
  if(!join.length) return <div id="joinCard" className="card join-card" hidden />;
  const rows = Array.isArray(join[0].rows) ? join[0].rows : [];
  const q = 4, size = rows.length + 2 * q;
  let d = '';
  rows.forEach((r, y) => { for(let x = 0; x < r.length; x++) if(r[x] === '1') d += `M${x + q} ${y + q}h1v1h-1z`; });
  return (
    <div id="joinCard" className="card join-card">
      <div className="card-head"><h2>{tr('扫码加入', 'Scan to join')}</h2></div>
      <div className="join-body">
        <svg id="joinQr" className="join-qr" role="img" viewBox={`0 0 ${size} ${size}`} aria-label={tr('加入链接的二维码', 'QR code of the join link')}>
          <rect width={size} height={size} fill="#fff" /><path d={d} fill="#111" />
        </svg>
        <p className="body">{tr('用手机相机扫描二维码，直接打开播放页面，选好角色点开始即可，不需要配对码。',
                                'Scan the QR code with a phone camera: it opens the player page - just pick a role and tap Start, no pairing code needed.')}</p>
      </div>
      <ul id="joinList" className="join-list">
        {join.map((j, i) => <li key={i}>{(i === 0 ? tr('二维码地址：', 'QR code address: ') : tr('其他网卡：', 'Other adapters: ')) + j.url.split('#')[0]}</li>)}
      </ul>
    </div>
  );
}

export function ConsoleHead({standalone}: {standalone: boolean}) {
  const tr = useTr();
  const status = useApp(s => s.status);
  return (
    <header className="console-head">
      <div>
        <h1 className="display">{tr('控制面板', 'Control panel')}</h1>
        <p id="msg" className="sub" role="status" aria-live="polite">{status.hint}</p>
      </div>
      <div className="acts">
        <span id="pill" className={'pill ' + status.cls}>{status.label}</span>
        {standalone && <ConnectButton compact />}
      </div>
    </header>
  );
}

export function Console() {
  const tr = useTr();
  return (
    <section id="ctl" aria-label={tr('环绕声控制面板', 'Surround control panel')}>
      <Tips />
      <div className="console">
        <div className="console-main">
          <RoomCard />
          <SourceBanner role="CONTROL" />
          <div className="ctl-grid" id="ctlGrid">{ROLES.map(ch => <ChannelCard key={ch} ch={ch} />)}</div>
        </div>
        <div className="console-side">
          <JoinCard />
          <div className="console-pair"><MasterCard /><SyncCard /></div>
          <NowPlayingCard />
        </div>
      </div>
    </section>
  );
}
