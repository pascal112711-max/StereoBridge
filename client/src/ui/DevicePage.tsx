// What a phone, tablet or browser tab sees: choose where this device stands and
// start.  While it plays, the same page shows the status and the per-device settings.
import { useTr } from '../i18n';
import { attachMeter, commitTiming, fmtTrim, resetMyTrim, selectRole, setCeil, setDelay, setFxPref, setHpf, setMyTrim,
         speakerTest, systemTest, testCeiling, toggleSwap, wakeLockSupported } from '../engine/engine';
import { isPair, pairOf, roleCode, roleDesc, roleLabel, roleName, type Role } from '../engine/roles';
import { useApp, type FxPref } from '../engine/store';
import { PickStage } from '../room/PickStage';
import { Icon, Range, Rich, Segmented, Switch } from './controls';
import { ConnectButton, SourceBanner, Tips, cls } from './shared';
import { LyricsStage } from './LyricsStage';

function useRole(): {cur: Role; running: boolean} {
  const running = useApp(s => s.running), role = useApp(s => s.role), sessionRole = useApp(s => s.sessionRole);
  return {cur: running && sessionRole ? sessionRole : role, running};
}

function Hero() {
  const tr = useTr();
  return (
    <header className="hero">
      <p className="eyebrow">{tr('多设备环绕声 · 局域网多声道', 'Multi-device surround · LAN multi-channel')}</p>
      <h1 className="display">StereoBridge</h1>
      <p className="lede">{tr('把手机和平板变成 Windows 电脑的环绕声扬声器：前面两部手机播放前左/前右，后面一台平板播放后左+后右，还可以加前中和低音炮。只用两部手机时，仍是左右立体声。',
                              'Turn phones and tablets into surround speakers for your Windows PC: two phones in front play front left / right, a tablet behind you plays rear left + right, and a centre and a subwoofer can join too. With just two phones it is still plain stereo.')}</p>
    </header>
  );
}

function RoleCard() {
  const tr = useTr();
  const {cur, running} = useRole();
  return (
    <fieldset id="roleGroup" className="card">
      <legend className="sr-only">{tr('这台设备的角色', 'Role of this device')}</legend>
      <div className="card-head" aria-hidden="true">
        <h2>{tr('这台设备的角色', 'Role of this device')}</h2>
        <span className="aux">{tr('每台设备选不同的角色', 'Give every device a different role')}</span>
      </div>
      <PickStage role={cur} disabled={running} />
      <input className="vh" type="radio" name="role" id="r-CONTROL" value="CONTROL" checked={cur === 'CONTROL'} disabled={running}
             onChange={() => selectRole('CONTROL')} />
      <label className="spot-ctl" htmlFor="r-CONTROL">
        <span className="ctl-glyph"><Icon id="i-sliders" /></span>
        <span className="tile-text">
          <b>{tr('控制面板', 'Control panel')}</b>
          <span className="tile-desc">{tr('查看各声道的音量、状态，并统一调节', 'See every channel\'s level and status, manage every device in one place')}</span>
        </span>
        <Icon id="a-check" className="ctl-check" />
      </label>
      <p id="pickCaption" className="pick-caption" aria-live="polite">
        <b>{cur === 'CONTROL' ? tr('面板', 'PANEL') : roleCode(cur)}</b>
        {roleLabel(cur).replace(/ [A-Z]+$/, '') + ' — ' + roleDesc(cur)}
      </p>
    </fieldset>
  );
}

/** Stereo-pair devices (FL+FR in front, SL+SR behind): check that left and right are the right way round. */
function PairTools() {
  const tr = useTr();
  const {cur} = useRole();
  const swapLR = useApp(s => s.swapLR), msg = useApp(s => s.pairMsg);
  const [a, b] = pairOf(cur);
  return (
    <section id="tablet" className="card" hidden={!isPair(cur)} aria-label={tr('立体声设备工具', 'Stereo device tools')}>
      <div className="card-head with-icon"><Icon id="i-tablet" /><h2 id="pairTitle">{cur === 'FRONT' ? tr('前置立体声', 'Front stereo') : tr('平板后置立体声', 'Tablet rear stereo')}</h2></div>
      <p id="pairDesc" className="body">{cur === 'FRONT'
        ? tr('一台设备（例如笔记本、电视音箱、横放的平板）放在正前方，左侧喇叭播放前左 FL，右侧喇叭播放前右 FR。先用下面的测试确认左右没有反。',
             'Put one device in front of you (a laptop, a TV speaker, a tablet in landscape): its left speaker plays front left FL, its right speaker front right FR. Use the tests below to check left and right are not swapped.')
        : tr('平板横放在头部后方，左侧喇叭播放后左 SL，右侧喇叭播放后右 SR。先用下面的测试确认左右没有反。',
             'Place the tablet in landscape behind your head: its left speaker plays rear left SL, its right speaker rear right SR. Use the tests below to check left and right are not swapped.')}</p>
      <div className="sep" />
      <p className="body"><Rich text={tr('<b>① 本机喇叭测试</b>（不需要连接电脑）：应分别从设备的左侧、右侧发声。',
                                         '<b>① Speaker test</b> (no PC needed): the sound should come from the device\'s left side, then its right side.')} /></p>
      <div className="btns">
        <button type="button" className="btn" id="spkL" onClick={() => speakerTest(0)}><Icon id="i-speaker" />{tr('测试左喇叭', 'Test left speaker')}</button>
        <button type="button" className="btn" id="spkR" onClick={() => speakerTest(1)}><Icon id="i-speaker" />{tr('测试右喇叭', 'Test right speaker')}</button>
      </div>
      <div className="sep" />
      <p className="body"><Rich text={tr('<b>② 系统声道测试</b>（需要先连接）：经电脑路由播放，验证左右两个声道真的是两路独立声音。',
                                         '<b>② System channel test</b> (connect first): played through the PC\'s routing, proving left and right are two independent channels.')} /></p>
      <div className="btns">
        <button type="button" className="btn" id="sysSL" onClick={() => systemTest(0)}><Icon id="i-wave" /><span id="sysSLText">{tr(`测试${roleName(a)} ${a}`, `Test ${roleName(a).toLowerCase()} ${a}`)}</span></button>
        <button type="button" className="btn" id="sysSR" onClick={() => systemTest(1)}><Icon id="i-wave" /><span id="sysSRText">{tr(`测试${roleName(b)} ${b}`, `Test ${roleName(b).toLowerCase()} ${b}`)}</span></button>
      </div>
      <div className="sep" />
      <label className="swap sw-row">
        <span className="sw-text">{tr('交换左右声道', 'Swap left and right')}
          <span id="swapState" className="sw-state">{swapLR
            ? tr(`（已交换：${a} 从右侧、${b} 从左侧播放）`, `(swapped: ${a} plays on the right, ${b} on the left)`)
            : tr(`（正常：${a} 从左侧、${b} 从右侧播放）`, `(normal: ${a} plays on the left, ${b} on the right)`)}</span>
        </span>
        <Switch id="swapLR" checked={swapLR} onChange={toggleSwap} />
      </label>
      <p id="tabletMsg" className="status-line" role="status" aria-live="polite">{msg}</p>
      <p className="hint" id="swapHint">{tr(`如果「左喇叭」测试听起来在右边（有些设备横放后喇叭方向会随屏幕旋转），或者 ${a} 测试从右边响，就勾选「交换左右声道」。`,
                                           `If the "left speaker" test sounds on the right (on some devices the speakers follow the screen rotation), or the ${a} test plays on the right, turn on "Swap left and right".`)}</p>
    </section>
  );
}

function Advanced() {
  const tr = useTr();
  const {cur} = useRole();
  const delayMs = useApp(s => s.delayMs), trimShown = useApp(s => s.trimShown), hpfOn = useApp(s => s.hpfOn);
  const ceilPct = useApp(s => s.ceilPct), fxPref = useApp(s => s.fxPref), fxNow = useApp(s => s.fxNow);
  return (
    <details id="adv" className="card" hidden={cur === 'CONTROL'}>
      <summary><Icon id="i-sliders" />{tr('高级设置', 'Advanced settings')}<Icon id="a-chevron" className="chev" /></summary>
      <div className="adv-body">
        <div className="field">
          <div className="row"><label htmlFor="delay">{tr('播放缓冲（所有设备共用）', 'Playback buffer (shared by all devices)')}</label><output id="delayValue" htmlFor="delay">{delayMs + ' ms'}</output></div>
          <Range id="delay" min={220} max={1200} step={10} value={delayMs} onInput={(v) => setDelay(v, false)} onCommit={commitTiming} />
          <Segmented id="presets" value={String(delayMs)} onChange={(v) => setDelay(Number(v), true)}
                     options={[{value: '300', label: tr('低延迟', 'Low latency')}, {value: '450', label: tr('均衡', 'Balanced')}, {value: '800', label: tr('更稳', 'More stable')}]} />
          <p className="hint">{tr('缓冲越大越不容易卡顿，但声音出得越晚。所有设备使用同一个缓冲，这样才能保持同步；网络差、经常卡顿就调大（控制面板里可开启自动缓冲）。',
                                  'A bigger buffer means fewer dropouts but later sound. Every device uses the same buffer so they stay in sync; raise it on a poor network (the control panel can do it automatically).')}</p>
        </div>
        <div className="field">
          <div className="row"><label htmlFor="trim">{tr('同步微调（仅本设备）', 'Sync trim (this device only)')}</label><output id="trimValue" htmlFor="trim">{fmtTrim(trimShown)}</output></div>
          <Range id="trim" min={-300} max={300} step={1} value={trimShown} bipolar onInput={setMyTrim} onCommit={commitTiming} />
          <div className="btns"><button type="button" className="btn" id="trimReset" onClick={resetMyTrim}><Icon id="i-reset" />{tr('归零', 'Reset')}</button></div>
          <p className="hint">{tr('两台设备听起来对不齐时，把声音偏早的那一台调大（更晚播放），每次 20–50 ms。更方便的是在控制面板里点「自动校准」，或为每个声道单独调整。每台设备自身的输出延迟（包括蓝牙）已自动补偿。',
                                  'If two devices sound out of step, raise the one that plays early (it then plays later), 20–50 ms at a time. Easier: Auto calibrate in the control panel, or adjust each channel there. Each device\'s own output latency (Bluetooth included) is already compensated.')}</p>
        </div>
        <div className="field" id="hpfRow" hidden={cur === 'LFE'}>
          <label className="sw-row">
            <span className="sw-text">{tr('小喇叭保护（去掉喇叭放不出的重低音，减少破音）', 'Speaker protection (removes the deep bass small speakers cannot play)')}</span>
            <Switch id="hpf" checked={hpfOn} onChange={setHpf} />
          </label>
          <p className="hint">{tr('滤掉手机 / 平板喇叭放不出来的重低音（120 Hz 以下），避免喇叭被推到失真。手机和平板默认开启；接了蓝牙音箱或耳机想保留低音时可以关掉。',
                                  'Removes the deep bass (below 120 Hz) that phone / tablet speakers cannot play, so they are not driven into distortion. On by default on phones and tablets; turn it off when a Bluetooth speaker or headphones should keep the bass.')}</p>
        </div>
        <div className="field" id="ceilRow">
          <div className="row"><label htmlFor="ceil">{tr('喇叭最大音量', 'Speaker maximum')}</label><output id="ceilValue" htmlFor="ceil">{ceilPct + '%'}</output></div>
          <Range id="ceil" min={30} max={100} step={1} value={ceilPct} onInput={setCeil} />
          <div className="btns"><button type="button" className="btn" id="ceilTest" onClick={testCeiling}><Icon id="i-wave" /><span>{tr('试听最大音量', 'Test the maximum')}</span></button></div>
          <p className="hint">{tr('先把这台设备的系统音量调到平时用的大小，再点「试听最大音量」：听到破音、沙沙或噼啪声，就把滑块往左调，直到试听干净为止。播放时最响的部分不会超过这个上限，小声的部分不受影响；输出永远不会削波。',
                                  'Set this device\'s system volume to where you normally use it, then tap "Test the maximum": if you hear distortion, fizz or crackle, move the slider left until the test sounds clean. The loudest moments of playback never go above this limit; quieter sound is not affected, and the output never clips.')}</p>
        </div>
        <div className="field" id="fxRow">
          <div className="row"><span className="row-label">{tr('动画效果', 'Animation effects')}</span>
            <output id="fxNow">{fxNow === 'full' ? tr('当前：完整', 'now: full') : fxNow === 'lite' ? tr('当前：精简', 'now: lite') : tr('当前：关闭', 'now: off')}</output></div>
          <Segmented<FxPref> id="fxChips" value={fxPref} onChange={setFxPref}
                     options={[{value: 'auto', label: tr('自动', 'Auto')}, {value: 'full', label: tr('完整', 'Full')}, {value: 'lite', label: tr('精简', 'Lite')}, {value: 'off', label: tr('关闭', 'Off')}]} />
          <p className="hint">{tr('自动：设备性能不够时自动减少动画；本机播放时暂停装饰动画，优先保证声音流畅。平板卡顿或有杂音时可以选「关闭」。',
                                  'Auto: fewer animations when the device is slow, and decorative animations pause while this device plays so the sound stays smooth. Choose Off if a tablet stutters or crackles.')}</p>
        </div>
      </div>
    </details>
  );
}

function StatusCard() {
  const tr = useTr();
  const {cur, running} = useRole();
  const status = useApp(s => s.status), stats = useApp(s => s.stats);
  const speaker = running && cur !== 'CONTROL';
  return (
    <section id="panel" className="card" aria-label={tr('连接状态', 'Connection status')}>
      <div className="card-head"><h2>{tr('连接状态', 'Connection status')}</h2></div>
      <div className="panel-head">
        <span id="pill" className={'pill ' + status.cls}>{status.label}</span>
        <div className="meter" id="meterWrap" aria-hidden="true" hidden={!speaker}><i id="meterBar" ref={attachMeter} /></div>
      </div>
      <p id="msg" role="status" aria-live="polite">{status.hint}</p>
      <dl className="stats" id="statsBox" hidden={!speaker}>
        <div><dt>{tr('声道', 'Channel')}</dt><dd id="stCh">{stats.ch}</dd></div>
        <div><dt>{tr('往返延迟', 'Round trip')}</dt><dd id="stRtt">{stats.rtt}</dd></div>
        <div><dt>{tr('缓冲余量', 'Buffer left')}</dt><dd id="stBuf">{stats.buf}</dd></div>
        <div><dt>{tr('输出延迟', 'Output')}</dt><dd id="stLat">{stats.lat}</dd></div>
        <div><dt>{tr('卡顿', 'Dropouts')}</dt><dd id="stGlitch">{stats.glitch}</dd></div>
      </dl>
      <Tips />
    </section>
  );
}

function Notes() {
  const tr = useTr();
  const {cur} = useRole();
  return (
    <>
      <section id="fcNote" className="card" hidden={cur !== 'FC'} aria-label={tr('前中 FC 设备说明', 'About the centre FC device')}>
        <div className="card-head with-icon"><Icon id="i-speaker" /><h2>{tr('前中 FC', 'Centre FC')}</h2></div>
        <p className="body"><Rich text={tr('FC 播放 5.1 / 7.1 里<b>真正的中置声道</b>（对白、人声）。有 FC 设备连接时，中置不再混进前左 / 前右；没有时仍然混进去，对白不会丢。',
                                           'FC plays the <b>real centre channel</b> of 5.1 / 7.1 (dialogue, vocals). While an FC device is connected the centre is no longer mixed into front left / right; without one it still is, so dialogue is never lost.')} /></p>
        <p className="hint"><Rich text={tr('<b>如果这台设备就是运行服务的电脑本身：</b>必须先在 Windows「设置 → 系统 → 声音 → 音量合成器」里，把这个浏览器的输出设备改成电脑自带的扬声器（例如 Speakers (Realtek)），<b>不能是 CABLE Input</b>，否则声音会被重新捕获，形成回声并越来越响。',
                                           '<b>If this device is the PC running the service:</b> first set this browser\'s output in Windows Settings → System → Sound → Volume mixer to the PC\'s own speakers (e.g. Speakers (Realtek)), <b>not CABLE Input</b> - otherwise the sound is captured again and builds up into a loud echo.')} /></p>
      </section>
      <section id="lfeNote" className="card" hidden={cur !== 'LFE'} aria-label={tr('低音炮 LFE 设备说明', 'About the subwoofer LFE device')}>
        <div className="card-head with-icon"><Icon id="i-sub" /><h2>{tr('低音炮 LFE', 'Subwoofer LFE')}</h2></div>
        <p className="body"><Rich text={tr('低音炮播放 5.1 / 7.1 里的<b>低频效果声道（LFE）</b>；开启低音管理（默认）时，还会加上各声道 120 Hz 以下的重低音，这样普通立体声音乐也有低音。电脑已做 120 Hz 低通，这台设备只会收到低频。',
                                           'The subwoofer plays the <b>low-frequency effects channel (LFE)</b> of 5.1 / 7.1. With bass management on (the default) it also gets the bass below 120 Hz of every channel, so plain stereo music has bass too. The PC applies a 120 Hz low-pass, so this device only receives bass.')} /></p>
        <p className="hint"><Rich text={tr('<b>手机自带喇叭放不出低音：</b>请把这台设备连到有源低音音箱、功放或大尺寸蓝牙音箱上（蓝牙延迟会自动补偿），放在地面或墙角效果最好。这台设备上的「小喇叭保护」会自动关闭。',
                                           '<b>A phone\'s own speaker cannot play bass:</b> connect this device to a powered subwoofer, an amplifier or a big Bluetooth speaker (Bluetooth latency is compensated automatically); on the floor or in a corner sounds best. "Speaker protection" is switched off on this device automatically.')} /></p>
      </section>
    </>
  );
}

/** Fixed to the bottom edge on phones and tablets, in the page flow on wide screens. */
function ActionBar() {
  const {cur, running} = useRole();
  const status = useApp(s => s.status);
  return (
    <div id="ctaBlock" className="actionbar">
      <div className="actionbar-in">
        {running && (
          <div className="np" aria-hidden="true">
            <span className="np-role">{roleLabel(cur)}</span>
            <span className={cls('np-state', status.cls)}>{status.label}</span>
          </div>
        )}
        <ConnectButton />
      </div>
    </div>
  );
}

export function DevicePage() {
  const tr = useTr();
  const {cur} = useRole();
  return (
    <>
      <Hero />
      <div className="workspace">
        <section className="setup" aria-labelledby="setupTitle">
          <h2 id="setupTitle" className="sr-only">{tr('连接设置', 'Connection setup')}</h2>
          <RoleCard />
          <PairTools />
          <Advanced />
          <ActionBar />
        </section>
        <aside className="aside" aria-label={tr('状态与提示', 'Status and tips')}>
          <StatusCard />
          <SourceBanner role={cur} />
          <Notes />
        </aside>
      </div>
      <footer className="foot">
        <Icon id="i-info" />
        <p className="note">
          <span>{tr('手机播放的是单声道：所选声道会同时从手机两侧扬声器输出，请给每台设备选不同的角色。同步是近似对齐，不是毫秒级。切到后台或锁屏后音频可能被系统暂停。',
                    'A phone plays one channel: the chosen channel comes out of both of its speakers, so give every device a different role. Sync is close alignment, not sample-accurate. In the background or with the screen locked the system may pause audio.')}</span>
          <span id="wakeNote">{wakeLockSupported()
            ? tr(' 播放期间会自动保持屏幕常亮。', ' The screen stays on automatically while playing.')
            : tr(' 当前浏览器在 http 下无法自动保持常亮，请把系统自动锁屏时间调长。', ' This browser cannot keep the screen on over http - set a long auto-lock time.')}</span>
        </p>
      </footer>
      <LyricsStage />
    </>
  );
}
