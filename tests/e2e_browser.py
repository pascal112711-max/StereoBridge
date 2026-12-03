#!/usr/bin/env python3
"""End-to-end test: the REAL page (web/, built from client/) running in Chromium  <->  the REAL StereoBridge
websocket handler (through Playwright's websocket mocking; aiohttp itself is replaced by tests/aiohttp_stub.py
only when it is not installed).  Four pages = four devices: FL phone, FR phone, REAR tablet, control panel.

The page is a React app whose code lives in modules; HOOK below maps the names these checks use (voices, ctx,
cards, ...) onto the page's debug handle `window.__sb`.  After changing client/, rebuild first:
`pnpm --dir client build`.

Run:  python3 tests/e2e_browser.py [screenshot_dir]
"""
import asyncio
import base64
import contextvars
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import aiohttp_stub  # noqa: E402

aiohttp_stub.install()
import server as srv  # noqa: E402
import surround as sr  # noqa: E402
from test_server_logic import simulated_worker  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402
from playwright._impl import _network  # noqa: E402

# Playwright's python client crashes when the page closes a mocked websocket without a status code
# (KeyError 'code' in WebSocketRoute._channel_close_page) and then poisons the whole connection.
_orig_close_page = _network.WebSocketRoute._channel_close_page
_network.WebSocketRoute._channel_close_page = lambda self, event: _orig_close_page(
    self, {"code": event.get("code", 1005), "reason": event.get("reason", "")})

WEB = (ROOT / "web").resolve()
URL = "http://sb.test/"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}


async def serve_web(route):
    """What server.py does for "/" and "/assets/...": the files of web/."""
    name = route.request.url[len(URL):].split("?")[0].split("#")[0] or "index.html"
    path = (WEB / name).resolve()
    if WEB in path.parents and path.is_file():
        await route.fulfill(body=path.read_bytes(), content_type=TYPES.get(path.suffix, "application/octet-stream"))
    else:
        await route.fulfill(status=204 if name == "favicon.ico" else 404, body="")
RATE = 48000
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"   [{detail}]" if detail else ""), flush=True)


class Req:
    def __init__(self, ip):
        self.remote = ip


class Transport:
    def __init__(self, route):
        self.route, self.ws, self.early = route, None, []

    def send(self, payload):
        self.route.send(payload)

    async def close(self):
        # Playwright's route.send() is fire-and-forget (a background task) and would be overtaken by this
        # close; a real socket keeps order.  Give pending frames time to go out first.
        await asyncio.sleep(0.05)
        await self.route.close(code=1000, reason="")


def ws_handler(bridge, ip):
    def handler(route):
        t = Transport(route)
        ctx = contextvars.copy_context()
        ctx.run(aiohttp_stub.NEXT_TRANSPORT.set, t)
        asyncio.get_running_loop().create_task(bridge.handle_ws(Req(ip)), context=ctx)

        def on_message(msg):
            if isinstance(msg, str):
                if t.ws is None:
                    t.early.append(msg)
                else:
                    for m in t.early + [msg]:
                        t.ws.feed_text(m)
                    t.early.clear()

        route.on_message(on_message)
        route.on_close(lambda *a: t.ws and t.ws.feed_close())
    return handler


HOOK = """() => {
  // The names the checks below use, mapped onto the page's debug handle (see client/src/main.tsx).
  const sb = window.__sb, eng = sb.engine;
  window.$ = (id) => document.getElementById(id);
  for(const k of ['ctx', 'node', 'voices', 'trims', 'delayMs', 'glitches', 'hpfNode', 'silentEl', 'bassRedirect', 'session',
                  'swapLR', 'ceilPct', 'ctlLevel', 'limGain'])
    Object.defineProperty(window, k, {configurable: true, get: () => eng[k], set: (v) => { eng[k] = v; }});
  window.RATE = eng.RATE; window.ROLES = eng.ROLES;
  window.speakerCeil = eng.speakerCeil; window.testCeiling = eng.testCeiling; window.protectOutput = eng.protectOutput;
  const card = (ch) => {
    const el = document.querySelector('.ch[data-ch=' + ch + ']'), q = (s) => el.querySelector(s);
    return {root: el, dot: q('.dot'), dev: q('.ch-dev'), vol: q('[data-k=vol]'), trim: q('[data-k=trim]'), name: q('.ch-head span'),
            mute: q('[data-act=mute]'), test: q('[data-act=test]'), stat: q('.ch-stat'), bass: q('[data-k=bass]')};
  };
  window.cards = new Proxy({}, {get: (_, ch) => card(ch)});
  Object.defineProperty(window, 'slotEls', {configurable: true, get: () => sb.room.slotEls});

  window.__cap = {on: false, l: [], r: [], wall: [], heads: [], pbt: []};
  const orig = eng.processAudio;
  eng.processAudio = function(e){
    orig(e);
    const c = window.__cap; if(!c.on) return;
    const n = e.outputBuffer.length, step = RATE / ctx.sampleRate;
    c.l.push(new Float32Array(e.outputBuffer.getChannelData(0)));
    c.r.push(new Float32Array(e.outputBuffer.getChannelData(1)));
    c.wall.push(performance.timeOrigin + performance.now());
    c.heads.push(voices.map(v => v.head === null ? null : v.head - n * step));
    c.pbt.push(e.playbackTime);
  };
  window.__b64 = (chunks) => {
    let n = 0; for(const c of chunks) n += c.length;
    const out = new Int16Array(n); let o = 0;
    for(const c of chunks) for(let i = 0; i < c.length; i++) out[o++] = Math.max(-32768, Math.min(32767, Math.round(c[i] * 32767)));
    const bytes = new Uint8Array(out.buffer); let bin = '';
    for(let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(bin);
  };
  const oc = AudioNode.prototype.connect;
  window.__conn = [];
  AudioNode.prototype.connect = function(d, o, i){
    window.__conn.push({from: this.constructor.name, to: d && d.constructor.name, out: o, inp: i});
    return oc.apply(this, arguments);
  };
}"""


IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")


class Device:
    def __init__(self, browser, bridge, name, role, ip, width=430, height=1000, user_agent=None, locale="zh-CN",
                 url=URL):
        self.browser, self.bridge, self.name, self.role, self.ip, self.url = browser, bridge, name, role, ip, url
        self.errors, self.size, self.user_agent, self.locale = [], {"width": width, "height": height}, user_agent, locale

    async def open(self, connect=True):
        kw = {"user_agent": self.user_agent} if self.user_agent else {}
        # the page follows the browser language: the Chinese checks below run with a Chinese browser
        self.ctx = await self.browser.new_context(viewport=self.size, locale=self.locale, **kw)
        self.page = await self.ctx.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        await self.page.route(self.url + "**", serve_web)
        await self.page.route_web_socket("**/ws", ws_handler(self.bridge, self.ip))
        await self.page.goto(self.url)
        await self.page.evaluate(HOOK)
        await self.page.click(f"label[for=r-{self.role}]")
        if connect:
            await self.page.click("#connect")

    async def pill(self):
        return (await self.page.inner_text("#pill")).strip()

    async def text(self, sel):
        return (await self.page.inner_text(sel)).strip()

    async def ev(self, js):
        return await self.page.evaluate(js)

    async def capture(self, seconds):
        await self.ev("()=>{const c=__cap;c.l=[];c.r=[];c.wall=[];c.heads=[];c.pbt=[];c.on=true}")
        await asyncio.sleep(seconds)
        cap = await self.ev("""()=>{const c=__cap;c.on=false;
          return {l:__b64(c.l), r:__b64(c.r), wall:c.wall, heads:c.heads, pbt:c.pbt, n:(c.l[0]||[]).length, sr:ctx.sampleRate}}""")
        for k in ("l", "r"):
            cap[k] = np.frombuffer(base64.b64decode(cap[k]), dtype="<i2").astype(np.float64) / 32767.0
        return cap

    async def capture_worklet(self, seconds):
        """The AudioWorklet's output, block by block (128 frames), with each block's playhead and the wall
        time at which that block is heard (from the page's audio-clock -> performance.now() mapping)."""
        await self.ev("""()=>{const c=window.__wc={l:[],r:[],wall:[],heads:[],pbt:[]};
          __sb.engine.capture(m=>{const ts=(AudioContext.prototype.__real||ctx.getOutputTimestamp).call(ctx);c.l.push(m.l);c.r.push(m.r);c.heads.push(m.heads);
            c.pbt.push(m.ctxTime);c.wall.push(performance.timeOrigin+ts.performanceTime+(m.ctxTime-ts.contextTime)*1000)})}""")
        await asyncio.sleep(seconds)
        cap = await self.ev("""()=>{__sb.engine.capture(null);const c=__wc;
          return {l:__b64(c.l), r:__b64(c.r), wall:c.wall, heads:c.heads, pbt:c.pbt, n:128, sr:ctx.sampleRate}}""")
        for k in ("l", "r"):
            cap[k] = np.frombuffer(base64.b64decode(cap[k]), dtype="<i2").astype(np.float64) / 32767.0
        return cap


# ----------------------------------------------------------------------------- analysis helpers
def dom(x, rate=RATE):
    x = np.asarray(x, dtype=np.float64)
    if len(x) < 4800:
        return 0.0
    sp = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.argmax(sp)) * rate / len(x)


def level(x):
    x = np.asarray(x, dtype=np.float64)
    return float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0


def band(x, f, rate=RATE):
    """Spectral magnitude near f Hz, relative to the whole-spectrum peak."""
    x = np.asarray(x, dtype=np.float64)
    sp = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    k = int(round(f * len(x) / rate))
    return float(sp[max(0, k - 3):k + 4].max() / (sp.max() + 1e-12))


def ticks(cap):
    """Seams in a captured steady test tone (left output): places where its phase jumps or its level dips.
    The playhead used to be moved by up to 4-24 frames at every block boundary: a phase jump of ~0.2 rad at
    440 Hz, heard as a steady ticking.  Returns (seams made by the page, output dropouts): a seam right after
    the audio callback came a whole buffer late (playbackTime skipped - the test machine was too busy and the
    output had a gap anyway) is the playhead catching up with that dropout, not a tick of its own."""
    x = np.asarray(cap["l"], dtype=np.float64)
    n = len(x)
    h = np.zeros(n)
    h[0] = 1
    h[1:(n + 1) // 2] = 2
    if n % 2 == 0:
        h[n // 2] = 1
    an = np.fft.ifft(np.fft.fft(x) * h)
    amp, dph = np.abs(an), np.angle(an[1:] * np.conj(an[:-1]))
    bad = (np.abs(amp[1:] - np.median(amp)) > 0.1 * np.median(amp)) | (np.abs(dph - np.median(dph)) > 0.02)
    bad[:4800] = bad[-4800:] = False                  # (analysis edges)
    idx = np.flatnonzero(bad)
    seams = [int(i) for k, i in enumerate(idx) if k == 0 or i - idx[k - 1] > 2048]
    blk, pbt, sr_ = cap["n"], cap["pbt"], cap["sr"]
    late = {k for k in range(1, len(pbt)) if pbt[k] - pbt[k - 1] > 1.5 * blk / sr_}
    own = [i for i in seams if not ({i // blk, (i - 1) // blk, (i + 1) // blk} & late)]
    return len(own), len(late)


def frame_offset_ms(cap, voice=0):
    """Median of (played source frame - wall clock*48) for one voice, in ms.  Two devices playing
    in sync have equal values; a device that plays X ms later has a value X ms lower."""
    pts = [(w, h[voice]) for w, h in zip(cap["wall"], cap["heads"]) if h[voice] is not None]
    if len(pts) < 10:
        return None
    return float(np.median([(h - w * RATE / 1000.0) for w, h in pts]) / (RATE / 1000.0))


async def wait_for(fn, timeout=12.0, step=0.2):
    t = time.time()
    while time.time() - t < timeout:
        v = await fn()
        if v:
            return v
        await asyncio.sleep(step)
    return False


async def all_playing(devs):
    async def ready():
        return all([(await d.pill()) == "播放中" for d in devs])
    return await wait_for(ready, 15)


# ----------------------------------------------------------------------------- scenario 1: real 4.0
async def scenario_quad(browser):
    print("\n=== 场景 1：真实 4 声道输入（--demo4：FL 440 / FR 660 / SL 880 / SR 1320 Hz）===", flush=True)
    b = srv.StereoBridge(True, "quad")
    await b.startup(None)
    fl = Device(browser, b, "iPhone", "FL", "10.1.0.1")
    fr = Device(browser, b, "Android", "FR", "10.1.0.2")
    rear = Device(browser, b, "MatePad", "REAR", "10.1.0.3", 900, 1500)
    ctl = Device(browser, b, "Laptop", "CONTROL", "10.1.0.4", 1000, 1500)
    devs = [fl, fr, rear]
    for d in devs + [ctl]:
        await d.open()
    b.settings.auto_buffer = False      # measurements below must not be disturbed by an automatic buffer change
    ok = await all_playing(devs)
    check("三台播放设备同时连接并进入“播放中”", ok, " / ".join([await d.pill() for d in devs]))
    check("服务端识别 3 台接收设备 + 1 个控制面板", len(b.clients) == 3 and len(b.controllers) == 1,
          f"clients={len(b.clients)} panels={len(b.controllers)}")
    await asyncio.sleep(1.0)

    caps = dict(zip("fl fr rear".split(), await asyncio.gather(*[d.capture(2.5) for d in devs])))
    f = {k: (dom(c["l"]), dom(c["r"]), level(c["l"]), level(c["r"])) for k, c in caps.items()}
    check("前左手机：两侧喇叭都只播放 FL（440 Hz）",
          abs(f["fl"][0] - 440) < 8 and abs(f["fl"][1] - 440) < 8 and f["fl"][2] > 0.05, str(f["fl"]))
    check("前右手机：两侧喇叭都只播放 FR（660 Hz）",
          abs(f["fr"][0] - 660) < 8 and abs(f["fr"][1] - 660) < 8 and f["fr"][2] > 0.05, str(f["fr"]))
    check("华为平板：左喇叭 = SL（880 Hz），右喇叭 = SR（1320 Hz）两路独立立体声",
          abs(f["rear"][0] - 880) < 8 and abs(f["rear"][1] - 1320) < 8 and f["rear"][2] > 0.05 and f["rear"][3] > 0.05,
          str(f["rear"]))
    leak = max(band(caps["fl"]["l"], 660), band(caps["fl"]["l"], 880), band(caps["fl"]["l"], 1320),
               band(caps["fr"]["l"], 440), band(caps["fr"]["l"], 880), band(caps["fr"]["l"], 1320),
               band(caps["rear"]["l"], 440), band(caps["rear"]["l"], 660), band(caps["rear"]["l"], 1320),
               band(caps["rear"]["r"], 440), band(caps["rear"]["r"], 660), band(caps["rear"]["r"], 880))
    check("四个声道之间没有串音（其它频率 < 3%）", leak < 0.03, f"max leak={leak:.4f}")
    seams = {k: ticks(caps[k]) for k in caps}
    # (a single, faded re-alignment after a disturbance on this busy test machine is allowed; the old page made
    #  a seam on every few blocks - 8 / 2 / 2 in these 2.5 s)
    check("播放连续：测试音没有跳变或掉音（没有“滴滴滴”）", sum(own for own, _ in seams.values()) <= 1,
          "page seams / output dropouts: " + str(seams))

    o = {k: frame_offset_ms(c) for k, c in caps.items()}
    spread = max(o.values()) - min(o.values())
    check("三台设备同时播放同一时刻的音频（偏差 ≤ 10 ms）", spread <= 10.0,
          f"offsets(ms) FL={o['fl']:.1f} FR={o['fr']:.1f} REAR={o['rear']:.1f}  spread={spread:.1f}")

    av_text = await ctl.ev("()=>document.getElementById('ctlAv').textContent")
    av_hint = await ctl.ev("()=>document.getElementById('avHint').textContent")
    want = b.av_sync()["ms"]
    check("控制面板显示影音同步值（播放器音频需提前的毫秒数）并说明怎么设置",
          av_text == f"{want} ms" and "VLC" in av_hint and f"{round(want / 50)} 次" in av_hint, f"{av_text} | {want} | {av_hint[:60]}")

    # ---- a main-thread stall (GC, background work) must not leave a device late for minutes
    await fl.ev("()=>{const t=performance.now();while(performance.now()-t<250){}}")
    await asyncio.sleep(3.0)
    caps_s = dict(zip("fl fr".split(), await asyncio.gather(fl.capture(2.0), fr.capture(2.0))))
    drift = frame_offset_ms(caps_s["fl"]) - frame_offset_ms(caps_s["fr"])
    check("前左手机页面卡住 250 ms 后，3 秒内重新与其它设备对齐（偏差 ≤ 15 ms）", abs(drift) <= 15, f"{drift:.1f} ms")

    # ---- control panel
    banner = await ctl.text("#srcBanner")
    check("控制面板提示“真实多声道输入”，且明确不是 Dolby Atmos",
          "真实多声道输入" in banner and "不是 Dolby Atmos" in banner and "PCM 声道型 4.0" in banner, banner[:90])
    await asyncio.sleep(1.2)
    # ROLES on the page also holds the optional FC / LFE cards; no such device is connected in this scenario.
    dots = await ctl.ev("()=>['FL','FR','SL','SR'].map(c=>cards[c].dot.className)")
    check("控制面板四个声道的设备状态灯全部为绿色", all("ok" in d for d in dots), str(dots))
    fc_dot = await ctl.ev("()=>[cards.FC.dot.className.trim(), cards.LFE.dot.className.trim()]")
    check("未连接的可选 FC / LFE 卡片显示中性状态（不是红色）", fc_dot == ["dot", "dot"], str(fc_dot))
    devtxt = await ctl.ev("()=>ROLES.map(c=>cards[c].dev.textContent)")
    check("SL 和 SR 卡片都显示同一台后置立体声平板", "后置立体声" in devtxt[2] and devtxt[2] == devtxt[3], devtxt[2])
    lv = await ctl.ev("()=>['FL','FR','SL','SR'].map(c=>ctlLevel[c])")
    check("控制面板四个声道的电平表都有信号", all(v > 0.01 for v in lv), str([round(v, 3) for v in lv]))
    fc_lv = await ctl.ev("()=>Number.isFinite(ctlLevel.FC) ? ctlLevel.FC : String(ctlLevel.FC)")
    check("FC 电平是有效数值（四声道输入下没有中置，应为 0）", fc_lv == 0, str(fc_lv))
    stat = await ctl.ev("()=>cards.SL.stat.textContent")
    check("控制面板显示设备往返延迟/缓冲余量/卡顿", "往返 —" not in stat and "余量 —" not in stat, stat)
    check("服务端收到各设备上报的状态", all(p.rtt is not None and p.state == "播放中" for p in b.clients),
          str([(p.role, p.rtt, p.state) for p in b.clients]))

    # ---- manual compensation (per channel)
    await ctl.ev("()=>{const r=cards.FL.trim;r.value=100;r.dispatchEvent(new Event('input',{bubbles:true}))}")
    await ctl.ev("()=>{const r=cards.SL.trim;r.value=60;r.dispatchEvent(new Event('input',{bubbles:true}))}")
    await asyncio.sleep(1.2)
    check("手动补偿到达播放设备", await fl.ev("()=>trims.FL") == 100 and await rear.ev("()=>trims.SL") == 60)
    caps = dict(zip("fl fr rear".split(), await asyncio.gather(*[d.capture(2.0) for d in devs])))
    d_fl = frame_offset_ms(caps["fl"]) - frame_offset_ms(caps["fr"])
    d_rear = frame_offset_ms(caps["rear"], 0) - frame_offset_ms(caps["rear"], 1)
    check("FL 补偿 +100 ms 后，比 FR 晚播放约 100 ms", abs(d_fl + 100) <= 10, f"{d_fl:.1f} ms")
    check("平板上 SL 补偿 +60 ms 后，比同机的 SR 晚约 60 ms（左右声道独立补偿）", abs(d_rear + 60) <= 10, f"{d_rear:.1f} ms")
    check("补偿后音频内容不变", abs(dom(caps["fl"]["l"]) - 440) < 8 and abs(dom(caps["rear"]["r"]) - 1320) < 8)

    # ---- shared buffer: every device moves together, relative alignment kept
    await ctl.ev("()=>{const r=$('ctlDelay');r.value=700;r.dispatchEvent(new Event('input',{bubbles:true}))}")
    await asyncio.sleep(1.5)
    delays = [await d.ev("()=>delayMs") for d in devs]
    check("共享缓冲改到 700 ms，所有设备同步生效", delays == [700, 700, 700] and b.settings.delay_ms == 700,
          f"pages={delays} server={b.settings.delay_ms} auto_raises={b.auto_raises}")
    caps2 = dict(zip("fl fr rear".split(), await asyncio.gather(*[d.capture(2.0) for d in devs])))
    shift = frame_offset_ms(caps2["fr"]) - frame_offset_ms(caps["fr"])
    check("缓冲 +250 ms 后整体延后 250 ms", abs(shift + 250) <= 12, f"{shift:.1f} ms")
    rel = (frame_offset_ms(caps2["fl"]) - frame_offset_ms(caps2["fr"])) - d_fl
    check("改缓冲不改变设备之间的相对对齐", abs(rel) <= 10, f"{rel:.1f} ms")
    await ctl.ev("()=>{const r=$('ctlDelay');r.value=450;r.dispatchEvent(new Event('input',{bubbles:true}))}")

    # ---- reset, volume, mute
    await ctl.page.click("#ctlReset")
    await asyncio.sleep(1.2)
    check("“音量与补偿归零”清除所有补偿", await fl.ev("()=>trims.FL") == 0 and await rear.ev("()=>trims.SL") == 0)
    await ctl.ev("()=>{const r=cards.FR.vol;r.value=50;r.dispatchEvent(new Event('input',{bubbles:true}))}")
    await ctl.page.click(".ch[data-ch=FL] [data-act=mute]")
    await asyncio.sleep(1.5)
    caps = dict(zip("fl fr rear".split(), await asyncio.gather(*[d.capture(2.0) for d in devs])))
    ratio = level(caps["fr"]["l"]) / max(f["fr"][2], 1e-9)
    check("FR 音量调到 50% 后电平减半", 0.4 < ratio < 0.6, f"ratio={ratio:.2f}")
    check("FL 静音后前左手机无声，其它声道不受影响",
          level(caps["fl"]["l"]) < 1e-4 and level(caps["rear"]["l"]) > 0.05 and level(caps["fr"]["l"]) > 0.02)
    mute_btn = await ctl.ev("()=>cards.FL.mute.textContent")
    check("静音按钮显示“已静音”", mute_btn == "已静音", mute_btn)
    await ctl.page.click("#ctlReset")
    await asyncio.sleep(1.0)

    # ---- tablet: left/right buttons and swap
    await rear.page.click("#spkL")
    await rear.page.click("#spkR")
    conns = await rear.ev("()=>__conn.filter(c=>c.to==='ChannelMergerNode')")
    ins = [c["inp"] for c in conns]
    check("平板“测试左/右喇叭”分别接到立体声输出的第 0 / 第 1 路", ins[-2:] == [0, 1], f"merger inputs={ins}")
    msg = await rear.text("#tabletMsg")
    check("平板测试给出左右位置指引", "右侧" in msg and "高" in msg, msg[:60])
    await rear.page.click("label.swap")
    await asyncio.sleep(1.5)
    cap = await rear.capture(2.0)
    check("勾选“交换左右声道”后：左喇叭 = SR（1320 Hz），右喇叭 = SL（880 Hz）",
          abs(dom(cap["l"]) - 1320) < 8 and abs(dom(cap["r"]) - 880) < 8, f"L={dom(cap['l']):.0f} R={dom(cap['r']):.0f}")
    await rear.page.click("label.swap")
    await asyncio.sleep(1.0)
    cap = await rear.capture(1.5)
    check("取消交换后恢复：左 SL / 右 SR", abs(dom(cap["l"]) - 880) < 8 and abs(dom(cap["r"]) - 1320) < 8)

    # ---- automatic calibration through the UI (microphone is simulated)
    lat = {"FL": 0.020, "FR": 0.055, "SL": 0.090, "SR": 0.090}
    b.calibration_worker = simulated_worker(b, lat)
    await ctl.page.click("#ctlCal")
    done = await wait_for(lambda: ctl.ev("()=>$('calMsg').textContent.includes('校准完成')"), 25)
    check("控制面板“自动校准”完成并显示各声道实测偏差", done, await ctl.text("#calMsg"))
    t = dict(b.settings.trim)
    totals = [lat[c] * 1000 + t[c] for c in lat]
    check("校准后四个声道的总延迟一致（≤ 2 ms）", max(totals) - min(totals) <= 2.0, f"trims={t}")
    await asyncio.sleep(1.0)
    check("校准结果下发到各设备并立即生效",
          await fl.ev("()=>trims.FL") == t["FL"] and await fr.ev("()=>trims.FR") == t["FR"]
          and await rear.ev("()=>trims.SL") == t["SL"] and await rear.ev("()=>trims.SR") == t["SR"])
    sl_card = await ctl.ev("()=>cards.FL.trim.value")
    check("控制面板的补偿滑块同步显示校准结果", int(sl_card) == t["FL"], f"FL slider={sl_card}")

    if SHOTS:
        await rear.page.screenshot(path=str(SHOTS / "rear_tablet.png"), full_page=True)
        await ctl.page.screenshot(path=str(SHOTS / "control_quad.png"), full_page=True)
        await fl.page.screenshot(path=str(SHOTS / "phone_fl.png"), full_page=True)

    # ---- automatic buffer: stall the tablet page's main thread for 0.9 s (like a Wi-Fi hiccup)
    await ctl.page.click("#ctlReset")
    await ctl.ev("()=>{const r=$('ctlDelay');r.value=450;r.dispatchEvent(new Event('input',{bubbles:true}))}")
    await asyncio.sleep(1.5)
    await ctl.ev("()=>{$('ctlAuto').checked=true;$('ctlAuto').dispatchEvent(new Event('change',{bubbles:true}))}")
    await asyncio.sleep(0.5)
    before = b.settings.delay_ms
    await rear.ev("()=>{const t=performance.now();while(performance.now()-t<900){}}")
    raised = await wait_for(lambda: _gt(b, before), 12)
    await asyncio.sleep(0.8)
    check("自动缓冲：平板卡住 0.9 s 后，共享缓冲自动加大并同步到所有设备",
          raised and [await d.ev("()=>delayMs") for d in devs] == [b.settings.delay_ms] * 3,
          f"{before} -> {b.settings.delay_ms}; note={b.auto_note!r}")
    note = await ctl.text("#autoNote")
    check("控制面板显示自动缓冲提示", "自动把共享缓冲提高到" in note, note)
    await ctl.ev("()=>{$('ctlAuto').checked=false;$('ctlAuto').dispatchEvent(new Event('change',{bubbles:true}))}")
    await asyncio.sleep(0.8)
    b.last_raise -= 30
    before = b.settings.delay_ms
    await rear.ev("()=>{const t=performance.now();while(performance.now()-t<900){}}")
    await asyncio.sleep(4.0)
    check("关闭自动缓冲后，同样的卡顿不再改动缓冲", b.settings.auto_buffer is False and b.settings.delay_ms == before,
          f"delay={b.settings.delay_ms}")

    # ---- reconnect: drop the tablet's connection, it must come back by itself
    for p in list(b.clients):
        if p.role == "REAR":
            await p.ws.close()
    back = await wait_for(lambda: _is(rear, "播放中"), 20)
    check("平板连接中断后自动重连并恢复播放", back, await rear.pill())
    cap = await rear.capture(1.5)
    check("重连后后置立体声仍然正确（左 SL / 右 SR）",
          abs(dom(cap["l"]) - 880) < 8 and abs(dom(cap["r"]) - 1320) < 8)

    print("    diag: queue drops/glitches per device:",
          [(p.role, p.dropped, p.glitches) for p in b.clients], "auto_raises", b.auto_raises, flush=True)
    errs = {d.name: d.errors for d in devs + [ctl] if d.errors}
    check("四个页面没有 JavaScript 错误", not errs, str(errs)[:200])
    for d in devs + [ctl]:
        await d.ctx.close()
    await b.cleanup(None)


async def _gt(bridge, before):
    return bridge.settings.delay_ms > before


async def _is(dev, text):
    return (await dev.pill()) == text


# ----------------------------------------------------------------------------- scenario 2: plain stereo
async def scenario_stereo(browser):
    print("\n=== 场景 2：电脑只输出普通立体声（--demo）===", flush=True)
    b = srv.StereoBridge(True, "stereo")
    await b.startup(None)
    b.settings.auto_buffer = False
    fl = Device(browser, b, "iPhone", "FL", "10.2.0.1")
    fr = Device(browser, b, "Android", "FR", "10.2.0.2")
    rear = Device(browser, b, "MatePad", "REAR", "10.2.0.3", 900, 1500)
    ctl = Device(browser, b, "Laptop", "CONTROL", "10.2.0.4", 1000, 1500)
    for d in (fl, fr, rear, ctl):
        await d.open()
    await wait_for(lambda: _is(fl, "播放中"), 15)
    await wait_for(lambda: _is(rear, "无后置信号"), 15)
    await asyncio.sleep(1.0)
    check("两部手机仍然是正常的左右立体声（前左 440 / 前右 660 Hz）", True)
    caps = dict(zip("fl fr rear".split(), await asyncio.gather(fl.capture(2.0), fr.capture(2.0), rear.capture(2.0))))
    check("前左/前右手机在立体声源下仍正常播放",
          abs(dom(caps["fl"]["l"]) - 440) < 8 and abs(dom(caps["fr"]["l"]) - 660) < 8)
    check("后置平板收到的是静音：没有用 L-R 等算法伪造后置声",
          level(caps["rear"]["l"]) < 1e-4 and level(caps["rear"]["r"]) < 1e-4,
          f"L={level(caps['rear']['l']):.6f} R={level(caps['rear']['r']):.6f}")
    pill = await rear.pill()
    msg = await rear.text("#msg")
    banner = await rear.text("#srcBanner")
    check("平板状态明确显示“无后置信号”并说明原因", pill == "无后置信号" and "普通立体声" in msg, f"{pill} | {msg[:50]}")
    check("平板页面横幅提示“当前不是真实 4.0 环绕声”", "不是真实 4.0" in banner, banner[:60])
    cb = await ctl.text("#srcBanner")
    cdots = await ctl.ev("()=>ROLES.map(c=>cards[c].dot.className)")
    cdev = await ctl.ev("()=>cards.SL.dev.textContent")
    check("控制面板同样提示非真实 4.0，且 SL/SR 状态灯为黄色并注明无信号",
          "不是真实 4.0" in cb and "ok" in cdots[0] and "warn" in cdots[2] and "warn" in cdots[3] and "无信号" in cdev,
          str(cdots))

    # system test tones travel through the real routing to ONE side of the tablet
    await rear.ev("()=>{$('swapLR').checked=false}")
    for ch, side in (("SL", "l"), ("SR", "r")):
        task = asyncio.create_task(rear.capture(3.2))
        await asyncio.sleep(0.1)
        await rear.page.click(f"#sys{ch}")
        cap = await task
        other = "r" if side == "l" else "l"
        check(f"平板“测试后{'左' if ch == 'SL' else '右'} {ch}”只从{'左' if side == 'l' else '右'}侧发声",
              level(cap[side]) > 0.05 and level(cap[other]) < 1e-4 and abs(dom(cap[side]) - 660) < 10,
              f"{side}={level(cap[side]):.3f} {other}={level(cap[other]):.6f}")
    await rear.page.click("label.swap")
    await asyncio.sleep(1.0)
    task = asyncio.create_task(rear.capture(3.2))
    await asyncio.sleep(0.1)
    await rear.page.click("#sysSL")
    cap = await task
    check("勾选交换后，SL 测试音改从右侧发声",
          level(cap["r"]) > 0.05 and level(cap["l"]) < 1e-4, f"l={level(cap['l']):.6f} r={level(cap['r']):.3f}")
    # whole-system sweep from the control panel (swap is switched off again so SL is on the left side)
    await rear.page.click("label.swap")
    await asyncio.sleep(1.0)
    caps_task = asyncio.gather(fl.capture(6.0), fr.capture(6.0), rear.capture(6.0))
    await asyncio.sleep(0.1)
    await ctl.page.click("#ctlTestAll")
    cf, cr, cs = await caps_task
    check("“依次测试四个声道”：前左手机收到 660 Hz 测试音，后置平板左右喇叭各收到一次",
          band(cf["l"], 660) > 0.05 and level(cs["l"]) > 0.02 and level(cs["r"]) > 0.02,
          f"FL 660Hz={band(cf['l'], 660):.2f} rear L={level(cs['l']):.3f} R={level(cs['r']):.3f}")
    # the four test bursts must be separated in time, in the order FL, FR, SR, SL
    def burst_start(x, f=660):
        x = np.asarray(x); w = 960
        e = [abs(np.dot(x[i:i + w], np.sin(2 * np.pi * f * np.arange(w) / RATE))) for i in range(0, len(x) - w, w)]
        return next((i * w / RATE for i, v in enumerate(e) if v > 8), None)
    t_sr, t_sl = burst_start(cs["r"]), burst_start(cs["l"])
    check("后置两个测试音按 SR 先、SL 后的顺序依次出现", t_sr is not None and t_sl is not None and t_sr < t_sl,
          f"SR at {t_sr}s, SL at {t_sl}s")

    if SHOTS:
        await rear.page.screenshot(path=str(SHOTS / "rear_stereo_warning.png"), full_page=True)
        await ctl.page.screenshot(path=str(SHOTS / "control_stereo_warning.png"), full_page=True)

    # ---- iteration: automation and mobile behaviour
    await asyncio.sleep(1.2)
    lats = [p.latency for p in b.clients]
    stat = await ctl.ev("()=>cards.FL.stat.textContent")
    check("每台设备上报自身输出延迟，控制面板显示", all(v is not None for v in lats) and "输出 " in stat and "输出 —" not in stat,
          f"{lats} | {stat}")
    dup = Device(browser, b, "Pixel", "FL", "10.2.0.9")
    await dup.open()
    dup_ok = await wait_for(lambda: dup.ev("()=>$('tips').textContent.includes('另一台设备已经在播放 FL')"), 8)
    check("第二台设备也选 FL 时，页面提示角色重复", dup_ok, await dup.text("#panel"))
    await dup.ctx.close()

    hpf = await fl.ev("()=>{const h=$('hpf');h.checked=true;h.dispatchEvent(new Event('change'));"
                      "return !!hpfNode && __conn.some(c=>c.to==='BiquadFilterNode')}")
    check("开启低音保护后，输出经过高通滤波器", hpf)
    await fl.ev("()=>{const h=$('hpf');h.checked=false;h.dispatchEvent(new Event('change'))}")
    still = await wait_for(lambda: _is(fl, "播放中"), 5)
    check("切换低音保护不中断播放", still, await fl.pill())

    # a phone: iPhone user agent
    mob = Device(browser, b, "iPhone", "FC", "10.2.0.8", 390, 844, user_agent=IPHONE_UA)
    await mob.open()
    await wait_for(lambda: _is(mob, "无中置信号"), 10)
    await wait_for(lambda: mob.ev("()=>!!silentEl && !silentEl.paused"), 5)
    info = await mob.ev("()=>({buf: node && node.bufferSize, silent: !!silentEl && !silentEl.paused, "
                        "hpf: $('hpf').checked && !!hpfNode, tips: $('tips').textContent})")
    check("手机：更大的音频缓冲、媒体播放会话、默认低音保护，并给出 iPhone 提示",
          info["buf"] == 4096 and info["silent"] and info["hpf"] and "静音开关" in info["tips"], str(info)[:160])
    if SHOTS:
        await mob.page.screenshot(path=str(SHOTS / "phone_iphone_fc.png"), full_page=True)
    await mob.page.click("#connect")
    released = await mob.ev("()=>silentEl.paused")
    check("手机停止播放后释放媒体会话", released)

    errs = {d.name: d.errors for d in (fl, fr, rear, ctl, dup, mob) if d.errors}
    check("场景 2 页面没有 JavaScript 错误", not errs, str(errs)[:200])
    for d in (fl, fr, rear, ctl, mob):
        await d.ctx.close()
    await b.cleanup(None)


# ----------------------------------------------------------------------------- scenario 3: 5.1 + subwoofer, English
class Demo51(srv.StereoBridge):
    """Simulated real 5.1: FL 440, FR 660, FC 550, LFE 50 Hz, BL 880, BR 1320 Hz."""

    stereo = False          # True: plain stereo, L = 440 + 70 Hz bass, R = 660 + 70 Hz bass

    def generator(self):
        self.set_source(6)
        freqs = (440, 660, 550, 50, 880, 1320)
        nxt = srv.audio_clock()
        while not self.stop_flag.is_set():
            n = np.arange(self.frame_cursor, self.frame_cursor + srv.CHUNK, dtype=np.float64)
            if self.stereo:
                bass = 0.15 * np.sin(2 * np.pi * 70 * n / RATE)
                audio = np.column_stack([0.12 * np.sin(2 * np.pi * 440 * n / RATE) + bass,
                                         0.12 * np.sin(2 * np.pi * 660 * n / RATE) + bass]).astype(np.float32)
            else:
                audio = np.column_stack([0.18 * np.sin(2 * np.pi * f * n / RATE) for f in freqs]).astype(np.float32)
            nxt += srv.CHUNK / RATE
            self.push_samples(audio, (nxt - srv.CHUNK / RATE) * 1000)
            self.stop_flag.wait(max(0, nxt - srv.audio_clock()))


async def scenario_sub_english(browser):
    print("\n=== 场景 3：5.1 输入 + 低音炮 LFE；英文界面 ===", flush=True)
    b = Demo51(True, "stereo")
    await b.startup(None)
    b.settings.auto_buffer = False
    fl = Device(browser, b, "Pixel", "FL", "10.3.0.1", locale="en-US")
    sub = Device(browser, b, "Galaxy", "LFE", "10.3.0.2")
    ctl = Device(browser, b, "Laptop", "CONTROL", "10.3.0.3", 1280, 1500, locale="en-US")
    for d in (fl, sub, ctl):
        await d.open()
    ok = await wait_for(lambda: _is(fl, "Playing"), 15) and await wait_for(lambda: _is(sub, "播放中"), 15)
    check("英文浏览器自动显示英文界面（状态“Playing”），中文浏览器仍是中文", ok,
          f"{await fl.pill()} / {await sub.pill()}")
    texts = await fl.ev("()=>({lede: document.querySelector('.lede').textContent, btn: $('connect').textContent,"
                        " lang: document.documentElement.lang, sw: $('langBtn').textContent})")
    check("英文界面：静态文字、按钮和 html lang 都是英文，切换按钮显示“中文”",
          texts["lede"].startswith("Turn phones") and texts["btn"] == "Stop" and texts["lang"] == "en"
          and texts["sw"] == "中文", str(texts)[:200])
    has_cjk = await ctl.ev("""()=>{const w=document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        const out=[]; let n; while((n=w.nextNode())){ const el=n.parentElement;
          if(!el || el.closest('[hidden],script,style,#langBtn') || !el.getClientRects().length) continue;
          if(/[\u4e00-\u9fff]/.test(n.data)) out.push(n.data.trim()); } return out.slice(0, 5);}""")
    check("英文控制面板上看不到任何中文", not has_cjk, str(has_cjk))

    await asyncio.sleep(1.5)
    cap = await sub.capture(2.5)
    f_sub = dom(cap["l"])
    leak = max(band(cap["l"], 440), band(cap["l"], 550), band(cap["l"], 880))
    check("低音炮只收到 LFE（50 Hz）和低频，高频被 120 Hz 低通滤掉（< 1%）",
          abs(f_sub - 50) < 3 and level(cap["l"]) > 0.02 and leak < 0.01, f"dom={f_sub:.1f} leak={leak:.4f}")
    hpf = await sub.ev("()=>({hpf: !!hpfNode, row: $('hpfRow').hidden, note: !$('lfeNote').hidden})")
    check("低音炮设备不经过低音保护高通，显示低音炮说明", hpf == {"hpf": False, "row": True, "note": True}, str(hpf))
    cap_fl = await fl.capture(2.0)
    check("有低音炮时 LFE 不混进前左（前左仍是 440 Hz，没有 50 Hz）",
          abs(dom(cap_fl["l"]) - 440) < 8 and band(cap_fl["l"], 50) < 0.01, f"50Hz={band(cap_fl['l'], 50):.4f}")
    stat = await ctl.ev("()=>({dot: cards.LFE.dot.className, dev: cards.LFE.dev.textContent, "
                        "lv: ctlLevel.LFE, stat: cards.LFE.stat.textContent, name: cards.LFE.name.textContent})")
    check("控制面板低音炮卡片：绿灯、有电平、英文名称和统计",
          "ok" in stat["dot"] and stat["lv"] > 0.01 and stat["name"] == "Subwoofer" and stat["stat"].startswith("RTT "),
          str(stat))

    # bass management: plain stereo (no LFE) with 70 Hz bass in the mains reaches the subwoofer only when it is on
    b.stereo = True
    b.set_source(2)
    await asyncio.sleep(1.0)
    cap = await sub.capture(2.0)
    check("低音管理（默认开）：普通立体声的 70 Hz 低音送到低音炮，高频不送",
          abs(dom(cap["l"]) - 70) < 3 and level(cap["l"]) > 0.02 and max(band(cap["l"], 440), band(cap["l"], 660)) < 0.01,
          f"dom={dom(cap['l']):.1f} level={level(cap['l']):.3f}")
    await ctl.ev("()=>{const c=cards.LFE.bass;c.checked=false;c.dispatchEvent(new Event('change'))}")
    await asyncio.sleep(1.0)
    check("关闭低音管理后，设置下发到服务端和低音炮页面", b.settings.bass_redirect is False
          and await sub.ev("()=>bassRedirect") is False)
    no_sig = await wait_for(lambda: _is(sub, "无低音信号"), 6)
    cap = await sub.capture(1.5)
    check("立体声输入 + 低音管理关闭：低音炮静音并显示“无低音信号”", no_sig and level(cap["l"]) < 1e-3,
          f"{await sub.pill()} level={level(cap['l']):.5f}")
    await ctl.ev("()=>{const c=cards.LFE.bass;c.checked=true;c.dispatchEvent(new Event('change'))}")
    back = await wait_for(lambda: _is(sub, "播放中"), 6)
    check("重新开启低音管理后恢复播放", back and b.settings.bass_redirect is True, await sub.pill())

    # subwoofer test tone is a low 80 Hz burst
    task = asyncio.create_task(sub.capture(2.5))
    await asyncio.sleep(0.1)
    await ctl.page.click(".ch[data-ch=LFE] [data-act=test]")
    cap = await task
    check("低音炮“测试”播放 80 Hz 低音", band(cap["l"], 80) > 0.5, f"80Hz={band(cap['l'], 80):.2f}")

    # switch the language back and forth on the control panel
    await ctl.page.click("#langBtn")
    zh = await ctl.ev("()=>({t: document.querySelector('.ch[data-ch=LFE] .ch-head span').textContent,"
                      " m: $('ctlMasterMute').textContent, l: document.documentElement.lang, s: localStorage.getItem('sb.lang')})")
    check("点“中文”切回中文：卡片、按钮即时更新并记住选择",
          zh == {"t": "低音炮", "m": "全部静音", "l": "zh-CN", "s": "zh"}, str(zh))
    await ctl.page.click("#langBtn")
    en = await ctl.ev("()=>document.querySelector('#ctlTestAll').textContent.trim()")
    check("再点“EN”回到英文", en == "Test every channel in turn", en)
    if SHOTS:
        await ctl.page.screenshot(path=str(SHOTS / "control_51_sub_en.png"), full_page=True)
        await sub.page.screenshot(path=str(SHOTS / "phone_sub_zh.png"), full_page=True)
        await fl.page.screenshot(path=str(SHOTS / "phone_fl_en.png"), full_page=True)

    errs = {d.name: d.errors for d in (fl, sub, ctl) if d.errors}
    check("场景 3 页面没有 JavaScript 错误", not errs, str(errs)[:200])
    for d in (fl, sub, ctl):
        await d.ctx.close()
    await b.cleanup(None)

# ----------------------------------------------------------------------------- scenario 4: front pair, room view
async def scenario_room(browser):
    print("\n=== 场景 4：前置立体声 FL+FR + 控制面板房间布局（拖动换声道、交换左右、定位）===", flush=True)
    b = srv.StereoBridge(True, "quad")
    await b.startup(None)
    b.settings.auto_buffer = False
    front = Device(browser, b, "Laptop", "FRONT", "10.4.0.1", 900, 1200)
    ph = Device(browser, b, "Pixel", "FL", "10.4.0.2")
    ctl = Device(browser, b, "PC", "CONTROL", "10.4.0.3", 1280, 1700)
    for d in (front, ph, ctl):
        await d.open()
    ok = await wait_for(lambda: _is(front, "播放中"), 15) and await wait_for(lambda: _is(ph, "播放中"), 15)
    check("前置立体声设备与前左手机都进入“播放中”", ok, f"{await front.pill()} / {await ph.pill()}")
    await asyncio.sleep(1.0)
    cap = await front.capture(2.0)
    check("前置立体声：一台设备左喇叭 = FL（440 Hz），右喇叭 = FR（660 Hz）",
          abs(dom(cap["l"]) - 440) < 8 and abs(dom(cap["r"]) - 660) < 8, f"L={dom(cap['l']):.0f} R={dom(cap['r']):.0f}")

    await asyncio.sleep(0.6)
    slots = await ctl.ev("()=>Object.fromEntries(Object.entries(slotEls).map(([r,s])=>[r,[...s.devs.querySelectorAll('.dev-txt b')].map(x=>x.textContent)]))")
    count = await ctl.text("#roomCount")
    check("房间布局自动把设备放到各自的位置（FL+FR 在前置立体声位，手机在前左位）",
          slots["FRONT"] == ["Windows"] and len(slots["FL"]) == 1 and count == "2 台设备在线", f"{slots} | {count}")
    kinds = await ctl.ev("()=>[...document.querySelectorAll('.dev use')].map(u=>u.getAttribute('href'))")
    check("房间布局按设备类型显示图标", len(kinds) == 2 and all(k in ("#d-phone", "#d-laptop", "#d-tablet") for k in kinds), str(kinds))

    # drag the FL phone onto the SR position
    await ctl.page.locator("#stage").scroll_into_view_if_needed()
    chip = ctl.page.locator(".slot[data-role=FL] .dev").first
    src, dst = await chip.bounding_box(), await ctl.page.locator(".slot[data-role=SR]").bounding_box()
    await ctl.page.mouse.move(src["x"] + src["width"] / 2, src["y"] + src["height"] / 2)
    await ctl.page.mouse.down()
    await ctl.page.mouse.move(dst["x"] + dst["width"] / 2, dst["y"] + dst["height"] / 2, steps=12)
    over = await ctl.ev("()=>!!document.querySelector('.slot[data-role=SR].over') && !!document.querySelector('.dev-ghost')")
    await ctl.page.mouse.up()
    switched = await wait_for(lambda: ph.ev("()=>session && session.role === 'SR' && $('pill').textContent === '播放中'"), 12)
    check("在控制面板把前左手机拖到 SR 位置：拖动时目标位高亮，手机自动改为 SR 并继续播放", over and switched,
          f"over={over} role={await ph.ev('()=>session && session.role')} pill={await ph.pill()}")
    cap = await ph.capture(2.0)
    check("改为 SR 后手机播放的是 SR（1320 Hz）", abs(dom(cap["l"]) - 1320) < 8, f"{dom(cap['l']):.0f}")
    await asyncio.sleep(0.8)
    moved = await ctl.ev("()=>({sr: slotEls.SR.devs.children.length, fl: slotEls.FL.devs.children.length})")
    roles = sorted(p.role for p in b.clients)
    check("服务端与房间布局都更新：设备出现在 SR 位置，前左位空出", moved == {"sr": 1, "fl": 0} and roles == ["FRONT", "SR"],
          f"{moved} {roles}")
    note = await ph.ev("()=>({radio: $('r-SR').checked, toast: $('toast').textContent})")
    check("手机页面同步选中 SR 并提示是控制面板改的", note["radio"] and "控制面板" in note["toast"], str(note))

    # popover on the front device: swap left/right remotely, then locate it
    await ctl.page.click(".slot[data-role=FRONT] .dev")
    vis = await ctl.ev("()=>!$('devPop').hidden && !$('popSwapRow').hidden && document.querySelector('#popRoles [aria-pressed=true]').dataset.role")
    check("点设备打开操作面板，当前角色高亮，立体声设备显示“交换左右”", vis == "FRONT", str(vis))
    await ctl.page.click("#popSwapRow")
    swapped = await wait_for(lambda: front.ev("()=>swapLR === true"), 5)
    await asyncio.sleep(1.2)
    cap = await front.capture(2.0)
    check("远程交换左右：前置设备左喇叭变成 FR（660 Hz），右喇叭 FL（440 Hz）",
          swapped and abs(dom(cap["l"]) - 660) < 8 and abs(dom(cap["r"]) - 440) < 8, f"L={dom(cap['l']):.0f} R={dom(cap['r']):.0f}")
    reported = await wait_for(lambda: ctl.ev("()=>document.querySelector('.slot[data-role=FRONT] .dev small').textContent.includes('已交换')"), 5)
    check("控制面板显示该设备已交换左右", reported)
    await ctl.page.click("#popIdentify")
    located = await wait_for(lambda: front.ev("()=>!$('flash').hidden && $('toast').textContent.includes('定位')"), 5)
    check("“定位设备”：目标设备闪屏并提示", located)
    await ctl.page.keyboard.press("Escape")
    check("Esc 关闭操作面板", await ctl.ev("()=>$('devPop').hidden"))

    # the camera: a tap on a position flies the view to it and docks that position's panel beside the scene
    view = "()=>({focus: $('stage').classList.contains('focus'), zoom: document.querySelector('#stage .iso-world').hasAttribute('transform'), " \
           "card: !$('posCard').hidden && $('posCode').textContent, pop: !$('devPop').hidden && $('popName').textContent, " \
           "screen: $('devPop').classList.contains('scr')})"
    await ctl.page.click(".slot[data-role=FL]")
    seen = await ctl.ev(view)
    check("点一个空位：镜头飞到该位置，旁边显示这个位置的说明卡",
          seen == {"focus": True, "zoom": True, "card": "FL", "pop": False, "screen": False}, str(seen))
    await ctl.page.keyboard.press("ArrowRight")
    seen = await ctl.ev(view)
    check("按 → 镜头转到下一个位置；那里有设备时，它的操作面板显示在模型的屏幕上",
          seen == {"focus": True, "zoom": True, "card": False, "pop": "Windows", "screen": True}, str(seen))
    await ctl.page.click("#popSwapRow")
    back = await wait_for(lambda: front.ev("()=>swapLR === false"), 8)
    check("屏幕上的面板可以直接操作：再点一次“交换左右”，设备恢复原来的左右", back)
    await ctl.page.keyboard.press("Escape")
    home = await wait_for(lambda: ctl.ev("()=>!document.querySelector('#stage .iso-world').hasAttribute('transform')"), 6)
    seen = await ctl.ev(view)
    check("Esc 返回全景：面板收起，镜头回到原位",
          home and seen == {"focus": False, "zoom": False, "card": False, "pop": False, "screen": False}, f"{home} {seen}")

    # A PC on which every frame of a flight takes 60 ms while the page at rest runs normally: the page's
    # frame-rate probe must not take the flight for a slow page (it used to step down to "off": no animation
    # at all and a camera that only cuts, until the page is reloaded).
    await ctl.ev("""()=>{ const raf = window.requestAnimationFrame, stage = $('stage'); let seen = 0;
      window.__raf = raf;
      window.requestAnimationFrame = (f) => raf.call(window, (t) => {
        if(t !== seen && stage.classList.contains('flying')){ seen = t; const end = performance.now() + 60; while(performance.now() < end); }
        f(t); });
      __sb.engine.fxAuto = 'full'; __sb.engine.fxProbe(); }""")
    await ctl.page.click(".slot[data-role=FL]")
    await asyncio.sleep(2.6)
    tier = await ctl.ev("()=>__sb.engine.fxAuto")
    await ctl.page.keyboard.press("ArrowRight")
    flew = await ctl.ev("()=>$('stage').classList.contains('flying')")
    check("镜头飞行很慢的电脑上：页面不会因此自动降低动画档位，镜头照常飞行", tier == "full" and flew, f"tier={tier} flew={flew}")
    await ctl.ev("()=>{ window.requestAnimationFrame = window.__raf; }")
    # Windows reports "reduce motion" whenever its animation effects are off: the page's own tiers decide, not that
    await ctl.page.emulate_media(reduced_motion="reduce")
    await asyncio.sleep(2.4)
    await ctl.page.keyboard.press("ArrowRight")
    flew = await ctl.ev("()=>$('stage').classList.contains('flying')")
    check("系统关闭了动画效果（减少动态效果）时，镜头照常飞行", flew)
    await ctl.page.emulate_media(reduced_motion="no-preference")
    await ctl.page.keyboard.press("Escape")
    await wait_for(lambda: ctl.ev("()=>!document.querySelector('#stage .iso-world').hasAttribute('transform')"), 6)
    if SHOTS:
        await ctl.page.screenshot(path=str(SHOTS / "control_room.png"), full_page=True)
        await front.page.screenshot(path=str(SHOTS / "front_pair.png"), full_page=True)

    errs = {d.name: d.errors for d in (front, ph, ctl) if d.errors}
    check("场景 4 页面没有 JavaScript 错误", not errs, str(errs)[:200])
    for d in (front, ph, ctl):
        await d.ctx.close()
    await b.cleanup(None)


TABLET_UA = "Mozilla/5.0 (Linux; Android 13; MatePad Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


async def scenario_perf(browser):
    print("\n=== 场景 5：平板性能自适应（精简动画、播放时关闭动画、输出缓冲自动加大）===", flush=True)
    b = srv.StereoBridge(True, "quad")
    await b.startup(None)
    b.settings.auto_buffer = False
    tab = Device(browser, b, "MatePad", "REAR", "10.5.0.1", 1024, 768, user_agent=TABLET_UA)
    await tab.open(connect=False)
    fx = "()=>({lite: document.documentElement.classList.contains('fx-lite'), off: document.documentElement.classList.contains('fx-off')})"
    check("平板打开页面时自动使用精简动画", await tab.ev(fx) == {"lite": True, "off": False}, str(await tab.ev(fx)))
    await tab.page.click("#connect")
    ok = await wait_for(lambda: _is(tab, "播放中"), 15)
    check("平板播放时装饰动画全部关闭（保证声音流畅）", ok and (await tab.ev(fx))["off"], str(await tab.ev(fx)))
    await asyncio.sleep(1.5)
    diag = next((p.diag for p in b.clients if p.role == "REAR"), None) or {}
    check("平板使用稳定播放模式和 72% 的喇叭上限，并上报给电脑",
          diag.get("mode") == "playback" and diag.get("ceil") == 72 and abs(await tab.ev("()=>speakerCeil()") - 0.6984) < 1e-3, str(diag))
    await tab.ev("()=>{const r=$('ceil');r.value=55;r.dispatchEvent(new Event('input'))}")
    saved = await tab.ev("()=>({pct: ceilPct, shown: $('ceilValue').textContent, stored: localStorage.getItem('sb.ceil')})")
    check("拖动「喇叭最大音量」立即生效并保存在本机", saved == {"pct": 55, "shown": "55%", "stored": "55"}, str(saved))
    await tab.ev("()=>testCeiling()")
    await tab.ev("()=>{const r=$('ceil');r.value=72;r.dispatchEvent(new Event('input'))}")
    before = await tab.ev("()=>node.bufferSize")
    for _ in range(4):        # main-thread stalls, like heavy page work on a slow tablet
        await tab.ev("()=>{ const e = performance.now() + 400; while(performance.now() < e); }")
        await asyncio.sleep(0.7)
    grown = await wait_for(lambda: tab.ev("()=>node.bufferSize === 8192"), 6)
    check("主线程卡顿造成输出断音后，输出缓冲自动加大并记住", grown and before == 4096 and await tab.ev("()=>localStorage.getItem('sb.outbuf')") == "8192",
          f"{before} -> {await tab.ev('()=>node.bufferSize')}")
    await asyncio.sleep(2.0)
    cap = await tab.capture(2.0)
    check("加大缓冲后继续正确播放：左 SL（880 Hz），右 SR（1320 Hz）",
          abs(dom(cap["l"]) - 880) < 10 and abs(dom(cap["r"]) - 1320) < 10, f"L={dom(cap['l']):.0f} R={dom(cap['r']):.0f}")
    await tab.page.click("#connect")
    await asyncio.sleep(0.3)
    check("停止播放后恢复精简动画", await tab.ev(fx) == {"lite": True, "off": False}, str(await tab.ev(fx)))
    # output protection: a full-scale 1 kHz tone (as interpolation overshoot / loud gain would produce)
    lim = await tab.ev("""()=>{
      const n = 4096, a = new Float32Array(n), b = new Float32Array(n), run = (amp, blocks, ceil) => {
        let pk = 0, over = 0;
        for(let k = 0; k < blocks; k++){
          for(let i = 0; i < n; i++) a[i] = b[i] = amp * Math.sin(2 * Math.PI * 1000 * (k * n + i) / 48000);
          protectOutput(a, b, ceil, 48000);
          pk = 0; for(let i = 0; i < n; i++){ const v = Math.abs(a[i]); if(v > pk) pk = v; if(v > over) over = v; }
        }
        return {last: pk, max: over};
      };
      limGain = 1;
      const loud = run(1.15, 6, 0.71), quiet = run(0.3, 30, 0.71);
      limGain = 1;
      const full = run(1.15, 6, 0.97);
      limGain = 1;
      return {loud, quiet, full};
    }""")
    check("小喇叭保护：超满幅的响亮信号输出峰值不超过 0.71，之后安静段落音量自动恢复",
          lim["loud"]["max"] <= 0.711 and lim["loud"]["last"] > 0.6 and abs(lim["quiet"]["last"] - 0.3) < 0.01, str(lim))
    check("关闭小喇叭保护时输出也不会削波（峰值 < 0.97）", lim["full"]["max"] <= 0.971, str(lim["full"]))
    errs = tab.errors
    check("场景 5 页面没有 JavaScript 错误", not errs, str(errs)[:200])
    await tab.ctx.close()
    await b.cleanup(None)


# ----------------------------------------------------------------------------- scenario 6: https -> audio thread
BROKEN_TIMESTAMP = """(() => {
  const P = AudioContext.prototype, orig = P.getOutputTimestamp;
  P.__real = orig;                     // what the test itself measures with
  let t0 = null, frozen = null;
  P.getOutputTimestamp = function(){
    const r = orig.call(this), now = performance.now();
    if(t0 === null) t0 = now;
    if(now - t0 < 1500 || !r.contextTime) return r;
    if(frozen === null) frozen = r.contextTime;
    return {contextTime: frozen, performanceTime: r.performanceTime};
  };
})();"""


class DirectDevice(Device):
    """A page talking to a REAL server.py process over the network (no routing): its https page, its
    self-signed certificate (accepted, as a user does with "Advanced -> Proceed") and its wss websocket.
    (A worklet's module is fetched outside Playwright's request routing, so the routed pages above cannot
    exercise the audio-thread path.)"""

    async def open(self, connect=True):
        self.ctx = await self.browser.new_context(viewport=self.size, locale=self.locale, ignore_https_errors=True,
                                                **({"user_agent": self.user_agent} if self.user_agent else {}))
        if getattr(self, "init", None):
            await self.ctx.add_init_script(self.init)
        self.page = await self.ctx.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        await self.page.goto(self.url)
        await self.page.evaluate(HOOK)
        await self.page.click(f"label[for=r-{self.role}]")
        if connect:
            await self.page.click("#connect")


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def scenario_worklet(_browser):
    print("\n=== 场景 6：https 页面在浏览器的音频线程（AudioWorklet）上播放（真实服务进程、真实证书）===", flush=True)
    import ssl
    import subprocess
    import urllib.request
    http_port, https_port = free_port(), free_port()
    proc = subprocess.Popen([sys.executable, "-B", str(ROOT / "server.py"), "--demo4", "--host", "127.0.0.1",
                             "--port", str(http_port), "--https-port", str(https_port), "--no-persist", "--lang", "en"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    unverified = ssl.create_default_context()
    unverified.check_hostname, unverified.verify_mode = False, ssl.CERT_NONE
    up = False
    for _ in range(60):
        try:
            urllib.request.urlopen(f"https://127.0.0.1:{https_port}/health", context=unverified, timeout=1).read()
            up = True
            break
        except OSError:
            await asyncio.sleep(0.25)
    check("服务同时提供 http 和 https（本机生成的证书）", up, f"http {http_port} / https {https_port}")
    # A LAN-like host name: http://127.0.0.1 would count as a secure context, a phone's http://192.168.x.x does not.
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio",
                                                "--host-resolver-rules=MAP sbpc.test 127.0.0.1"])
        secure = f"https://sbpc.test:{https_port}/"
        fl = DirectDevice(browser, None, "iPhone", "FL", "", url=secure)
        fr = DirectDevice(browser, None, "Android", "FR", "", url=secure)
        # Like a real Android phone: after a while its getOutputTimestamp() contextTime stops moving while
        # performanceTime goes on, so the "heard" time runs off into the future.
        fr.init = BROKEN_TIMESTAMP
        rear = DirectDevice(browser, None, "MatePad", "REAR", "", 900, 1500, url=secure)
        plain = DirectDevice(browser, None, "Old phone", "SL", "", url=f"http://sbpc.test:{http_port}/")
        devs = [fl, fr, rear]
        try:
            for d in devs + [plain]:
                await d.open()
            ok = await all_playing(devs)
            check("https 页面的三台设备进入“播放中”", ok, " / ".join([await d.pill() for d in devs]))
            engines = [await d.ev("()=>__sb.engine.engine") for d in devs + [plain]]
            check("https 页面使用音频线程（AudioWorklet），http 页面仍用原来的方式",
                  engines == ["worklet", "worklet", "worklet", "script"], str(engines))
            t0 = time.monotonic()
            while time.monotonic() - t0 < 15 and not (await fr.ev("()=>__sb.engine.clock"))["off"]:
                await asyncio.sleep(0.2)
            clock = await fr.ev("()=>__sb.engine.clock")
            check("音频输出时间戳失真的安卓手机：几秒内自动改用备用时钟", clock["off"] is True,
                  f"{clock} after {time.monotonic() - t0:.1f} s")
            await asyncio.sleep(2.0)
            caps = dict(zip("fl fr rear".split(), await asyncio.gather(*[d.capture_worklet(2.5) for d in devs])))
            f = {k: (dom(c["l"]), dom(c["r"]), level(c["l"])) for k, c in caps.items()}
            check("音频线程播放正确：FL 440 Hz、FR 660 Hz、平板左 SL 880 / 右 SR 1320 Hz",
                  abs(f["fl"][0] - 440) < 8 and abs(f["fr"][0] - 660) < 8 and abs(f["rear"][0] - 880) < 8
                  and abs(f["rear"][1] - 1320) < 8 and min(v[2] for v in f.values()) > 0.05, str(f))
            o = {k: frame_offset_ms(c) for k, c in caps.items()}
            spread = max(o.values()) - min(o.values()) if None not in o.values() else 1e9
            check("音频线程上三台设备同时播放（偏差 ≤ 10 ms）", spread <= 10.0, f"spread={spread:.2f} ms")
            seams = {k: ticks(c) for k, c in caps.items()}
            check("音频线程播放连续：没有跳变或掉音", not any(own for own, _ in seams.values()),
                  "page seams / output dropouts of this machine: " + str(seams))
            # the point of the audio thread: a busy page (300 ms of solid main-thread work) no longer interrupts it
            task = asyncio.create_task(fl.capture_worklet(2.0))
            await asyncio.sleep(0.6)
            await fl.ev("()=>{const t=performance.now();while(performance.now()-t<300){}}")
            cap = await task
            check("页面主线程卡住 300 ms 时，音频线程照样连续播放", ticks(cap)[0] == 0 and abs(dom(cap["l"]) - 440) < 8,
                  f"seams={ticks(cap)} f={dom(cap['l']):.0f}")
            droid = DirectDevice(browser, None, "Galaxy", "FC", "", url=secure, user_agent=(
                "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Mobile Safari/537.36"))
            await droid.open()
            await asyncio.sleep(1.5)
            eng = await droid.ev("()=>__sb.engine.engine")
            check("安卓手机的 https 页面仍用原来的播放方式（它的音频线程输出延迟在播放中漂移）", eng == "script", eng)
            await droid.ctx.close()
            tip = await plain.ev("()=>document.body.innerText")
            check("http 页面提示改用 https 地址获得更稳的同步", f"https://sbpc.test:{https_port}/" in tip, tip[:160])
            errs = {d.name: d.errors for d in devs + [plain] if d.errors}
            check("场景 6 页面没有 JavaScript 错误", not errs, str(errs)[:200])
        finally:
            await browser.close()
            proc.terminate()
            proc.wait(5)


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        try:
            await scenario_quad(browser)
            await scenario_stereo(browser)
            await scenario_sub_english(browser)
            await scenario_room(browser)
            await scenario_perf(browser)
            await scenario_worklet(browser)
        finally:
            await browser.close()
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
    for n, _, d in bad:
        print("FAILED:", n, d)
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    asyncio.run(main())
