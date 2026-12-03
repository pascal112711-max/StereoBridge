"""Tests for the backend iteration: noise protection, network efficiency, automation and onboarding."""
import asyncio
import io
import json
import struct
import sys
import threading
import time

import numpy as np
import pytest

import qr
import server as srv
import surround as sr
from test_capture_logic import Loop, fake_soundcard
from test_server_logic import connect, decode, make, push, run

RATE = sr.RATE


def sine(freq, amp, n=960, start=0, channels=4):
    t = np.arange(start, start + n) / RATE
    s = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.repeat(s[:, None], channels, axis=1)


# ----------------------------------------------------------------------------- noise: clipping
def test_loud_audio_with_high_gain_is_limited_not_clipped():
    """FL gain 129 % x master 150 % (a real configuration) used to flat-top loud music: crackle."""
    async def go():
        b = make()
        b.set_source(4)
        b.settings.apply({"gain": {"FL": 1.29}, "master": 1.5})
        b.refresh_gain_vec()
        fl, _ = await connect(b, "10.20.0.1", "FL")
        for k in range(25):                                    # 0.5 s of a loud 220 Hz tone
            await asyncio.to_thread(b.push_samples, sine(220, 0.9, start=k * 960), 1000.0 + 20 * k)
        await asyncio.sleep(0.05)
        pcm = np.concatenate([decode(p)[2] for p in fl.audio()[-10:]]).astype(np.int32)
        assert np.abs(pcm).max() < 32767 * 0.995                # never pinned at full scale
        assert (np.abs(pcm) >= 32600).sum() == 0                # no flat tops
        assert np.abs(pcm).max() > 0.8 * 32767                  # ...but still loud: turned down, not muted
    run(go())


def test_limiter_is_transparent_below_the_ceiling():
    x = sine(440, 0.5, channels=5)
    y = sr.Limiter(5).process(x.copy())
    np.testing.assert_array_equal(x, y)


def reference_limiter(x, state, ceiling=0.89, release_s=0.25, attack=48):
    """The limiter written out one channel at a time: every channel glides linearly from its old gain to
    the new one, within `attack` samples when the gain drops and across the whole block when it recovers."""
    n = len(x)
    peak = np.abs(x).max(axis=0)
    need = np.where(peak > ceiling, ceiling / np.maximum(peak, 1e-9), 1.0).astype(np.float32)
    release = 1.0 - np.exp(-n / (release_s * RATE))
    new = np.where(need < state, need, state + (need - state) * release).astype(np.float32)
    new = np.minimum(new, 1.0)
    new[new > 1.0 - 1e-5] = 1.0                                 # fully released
    for c in range(x.shape[1]):
        g0, g1 = float(state[c]), float(new[c])
        if g1 < g0:
            r = min(n, attack)
            ramp = np.full(n, g1, dtype=np.float32)
            ramp[:r] = np.linspace(g0, g1, r + 1, dtype=np.float32)[1:]
        else:
            ramp = np.linspace(g0, g1, n + 1, dtype=np.float32)[1:]
        x[:, c] *= ramp
    return x, new


def test_limiter_ramps_every_channel_exactly_like_the_per_channel_definition():
    rng = np.random.default_rng(11)
    for order in ("C", "F"):                                    # row-major and column-major blocks
        lim, state = sr.Limiter(6), np.ones(6, dtype=np.float32)
        for k in range(60):
            n = int(rng.choice([960, 960, 480, 30]))            # 30 is shorter than the attack time
            amp = rng.choice([0.2, 0.7, 0.95, 1.4, 2.2], size=6) * (k < 45)      # loud, then silence: release
            x = (amp * rng.uniform(-1, 1, (n, 6))).astype(np.float32)
            want, state = reference_limiter(x.copy(), state)
            got = lim.process(np.array(x, order=order))
            np.testing.assert_array_equal(got, want)
            np.testing.assert_array_equal(lim.gain, state)
            np.testing.assert_array_equal(lim.peak, np.abs(want).max(axis=0))    # what the level meters show
            np.testing.assert_allclose(lim.reduction_db, -20 * np.log10(state), atol=1e-4)
        assert (lim.gain < 1.0).any(), "the release takes longer than the silence that was fed"


def test_limiter_lets_go_completely_once_the_loud_passage_is_over():
    """The release used to stop at a gain of 0.9999996 (float32 rounding) and never reach 1.0: after the first
    loud peak every block was scaled, by an inaudible amount, for as long as the server ran."""
    lim = sr.Limiter(2)
    lim.process(np.full((960, 2), 1.5, dtype=np.float32))
    assert (lim.gain < 0.7).all() and (lim.reduction_db > 3).all()
    quiet = sine(440, 0.5, channels=2)
    for _ in range(200):                                        # 4 s: sixteen times the release time
        out = lim.process(quiet.copy())
    assert (lim.gain == 1.0).all() and not lim.reduction_db.any()
    np.testing.assert_array_equal(out, quiet)                   # transparent again, bit for bit


def test_gain_ramp_scales_steadily_after_the_ramp_and_not_at_all_at_unity():
    ramp = sr.GainRamp(2, ramp=240)
    ones = np.ones((960, 2), dtype=np.float32)
    np.testing.assert_array_equal(ramp.process(ones.copy(), np.ones(2, dtype=np.float32)), ones)
    half = np.array([0.5, 1.0], dtype=np.float32)
    first = ramp.process(ones.copy(), half)
    assert first[0, 0] < 1.0 and first[239, 0] == 0.5 and (np.diff(first[:240, 0]) < 0).all()   # glides down
    assert (first[240:, 0] == 0.5).all() and (first[:, 1] == 1.0).all()
    np.testing.assert_array_equal(ramp.process(ones.copy(), half.copy()), ones * half)          # then just scales
    back = ramp.process(ones.copy(), np.ones(2, dtype=np.float32))
    assert back[0, 0] > 0.5 and back[-1, 0] == 1.0
    np.testing.assert_array_equal(ramp.process(ones.copy(), np.ones(2, dtype=np.float32)), ones)


def test_soft_clip_is_identity_below_knee_and_bounded_above():
    x = np.array([[0.2, -0.85, 0.9, 1.4, -3.0]], dtype=np.float32)
    y = sr.soft_clip(x.copy())
    assert y[0, 0] == pytest.approx(0.2) and y[0, 1] == pytest.approx(-0.85) and y[0, 2] == pytest.approx(0.9)
    assert 0.9 < y[0, 3] < 1.0 and -1.0 <= y[0, 4] < -0.9       # extreme input saturates at full scale


# ----------------------------------------------------------------------------- noise: zipper / clicks
def test_volume_and_mute_changes_are_ramped():
    async def go():
        b = make()
        b.set_source(4)
        fl, _ = await connect(b, "10.20.1.1", "FL")
        await push(b, np.full((960, 4), 0.5, dtype=np.float32))
        b.settings.apply({"mute": {"FL": True}})
        b.refresh_gain_vec()
        await push(b, np.full((960, 4), 0.5, dtype=np.float32))
        pcm = decode(fl.audio()[-1])[2].astype(np.int32)
        assert pcm[-1] == 0                                     # muted at the end of the block
        assert np.abs(np.diff(pcm)).max() < 0.01 * 32767        # ...reached without a step (click)
    run(go())


def test_declicker_smooths_only_marked_seams():
    d = sr.Declicker(1)
    d.process(np.full((960, 1), 0.4, dtype=np.float32), False)
    silent = d.process(np.zeros((960, 1), dtype=np.float32), True)
    assert silent[0, 0] == pytest.approx(0.4, abs=1e-3) and abs(silent[300, 0]) < 1e-6
    again = d.process(np.zeros((960, 1), dtype=np.float32), False)
    assert not again.any()
    unmarked = sr.Declicker(1)
    unmarked.process(np.full((10, 1), 0.4, dtype=np.float32), False)
    assert not unmarked.process(np.zeros((10, 1), dtype=np.float32), False).any()


def test_pause_and_resume_of_pc_audio_has_no_step(monkeypatch):
    """Windows stops delivering (nothing playing) and resumes: both seams are smoothed."""
    b = srv.StereoBridge(False, renderer=sr.ChannelBedRenderer(center_mix=False))
    b.loop = Loop()
    b.listening = frozenset({"SR"})                             # the role this test listens to
    sc, _ = fake_soundcard(b, 4, silent_after=8, silent_for=0.3)
    monkeypatch.setitem(sys.modules, "soundcard", sc)
    timer = threading.Timer(0.9, b.stop_flag.set)
    timer.start()
    b.capture()
    timer.cancel()
    stream = [np.frombuffer(p["SR"][12:], dtype="<i2").astype(np.int32) for p in b.loop.packets]
    assert any(not s.any() for s in stream), "silence was inserted"
    for a, c in zip(stream, stream[1:]):
        assert abs(int(c[0]) - int(a[-1])) < 0.02 * 32767     # constant 0.4 <-> silence: no jump at seams
        assert np.abs(np.diff(c)).max() < 0.02 * 32767


# ----------------------------------------------------------------------------- network efficiency
def test_websocket_compression_is_disabled():
    async def go():
        b = make()
        rec, _ = await connect(b, "10.20.2.1", "FL")
        assert rec.ws.compress is False                         # no zlib per 20 ms PCM packet
    run(go())


def pkt(first, frames, width=2, fill=1):
    return struct.pack("<Id", first & 0xFFFFFFFF, 1.0) + bytes([fill]) * (frames * width)


def test_backlog_of_contiguous_packets_is_sent_as_one_message():
    async def go():
        q = asyncio.Queue()
        for k in range(1, 4):
            q.put_nowait(pkt(960 * k, 960, fill=k))
        q.put_nowait(pkt(99999, 960))                            # not contiguous: stays for the next send
        msg, carry = srv.StereoBridge.take_contiguous(pkt(0, 960), q, 2)
        assert struct.unpack_from("<I", msg)[0] == 0 and len(msg) == 12 + 4 * 960 * 2
        assert msg[12 + 960 * 2] == 1 and msg[-1] == 3           # payloads in order
        assert struct.unpack_from("<I", carry)[0] == 99999 and q.empty()
        q2 = asyncio.Queue()
        q2.put_nowait(pkt(480, 960, width=4))                    # REAR packets: 4 bytes per frame
        q2.put_nowait(pkt(4000, 960, width=4))
        msg2, carry2 = srv.StereoBridge.take_contiguous(pkt(0, 480, width=4), q2, 4)
        assert len(msg2) == 12 + (480 + 960) * 4 and struct.unpack_from("<I", carry2)[0] == 4000
    run(go())


def test_sender_merges_a_backlog_and_keeps_every_frame():
    async def go():
        b = make()
        b.set_source(4)
        fl, _ = await connect(b, "10.20.3.1", "FL")
        peer = next(iter(b.clients))
        for k in range(6):                                       # published while the sender was busy
            b.push_samples(np.full((960, 4), 0.1, dtype=np.float32), 1000.0 + 20 * k)
        await asyncio.sleep(0.1)
        frames = []
        for p in fl.audio():
            first, _, pcm = decode(p)
            frames.extend(range(first, first + len(pcm)))
        assert frames == list(range(frames[0], frames[0] + 6 * 960)), "no frame lost or duplicated"
        assert len(fl.audio()) < 6 and peer.dropped == 0         # fewer, larger messages
    run(go())


def test_broadcast_encodes_json_once_and_keeps_utf8():
    async def go():
        b = make()
        ctl, _ = await connect(b, "10.20.4.1", "CONTROL")
        b.auto_note = "检测到卡顿"
        await b.broadcast(b.controllers, b.state_payload())
        raw = ctl.sent[-1]
        assert "检测到卡顿" in raw and "\\u68c0" not in raw        # compact UTF-8, not \u escapes
    run(go())


# ----------------------------------------------------------------------------- automation: buffer
def test_auto_buffer_glides_back_to_the_users_value_when_stable():
    async def go():
        b = make()
        dev, _ = await connect(b, "10.20.5.1", "FL")
        s = b.settings
        s.delay_ms, s.delay_base = 600, 450                      # after earlier automatic raises
        now = time.monotonic()
        b.last_glitch_at = b.last_raise = now - srv.STABLE_S - 1
        assert await b.auto_buffer_tick(now)
        cfg = dev.msgs("config")[-1]
        assert s.delay_ms == 550 and cfg["delay"] == 550 and cfg["glide"] is True and cfg["snap"] is False
        assert "降回" in b.auto_note and b.auto_lowers == 1
        assert not await b.auto_buffer_tick(now + 1)             # one step per LOWER_GAP_S
        assert await b.auto_buffer_tick(now + srv.LOWER_GAP_S + 1)
        assert await b.auto_buffer_tick(now + 2 * srv.LOWER_GAP_S + 2)
        assert s.delay_ms == 450                                 # reached the user's value...
        assert not await b.auto_buffer_tick(now + 4 * srv.LOWER_GAP_S)   # ...and never goes below it
    run(go())


def test_auto_buffer_does_not_lower_while_glitching_or_when_off():
    async def go():
        b = make()
        dev, _ = await connect(b, "10.20.6.1", "FL")
        s = b.settings
        s.delay_ms, s.delay_base = 600, 450
        now = time.monotonic()
        b.last_raise = now - 999
        b.last_glitch_at = now - 10                              # a glitch 10 s ago: not stable yet
        assert not await b.auto_buffer_tick(now)
        b.last_glitch_at = now - 999
        s.auto_buffer = False
        assert not await b.auto_buffer_tick(now)
        assert s.delay_ms == 600
    run(go())


def test_a_delay_set_by_hand_becomes_the_target():
    async def go():
        b = make()
        ctl, _ = await connect(b, "10.20.7.1", "CONTROL")
        ctl.say(type="set", delay=700)
        await asyncio.sleep(0.05)
        assert b.settings.delay_ms == 700 and b.settings.delay_base == 700
    run(go())


# ----------------------------------------------------------------------------- settings persistence
def test_settings_are_written_atomically_with_version_and_base(tmp_path):
    p = tmp_path / "s.json"
    a = srv.Settings(p)
    a.apply({"delay": 500})
    a.delay_ms = 650                                             # automatic raise on top
    a.save()
    data = json.loads(p.read_text("utf-8"))
    assert data["version"] == srv.SETTINGS_VERSION and data["delay_ms"] == 650 and data["delay_base_ms"] == 500
    assert not (tmp_path / "s.json.tmp").exists()
    b = srv.Settings(p)
    assert b.delay_ms == 650 and b.delay_base == 500 and b.loaded_version == srv.SETTINGS_VERSION


def test_upgrade_from_v1_settings_suggests_recalibration(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"delay_ms": 650, "trim": {"FL": -30}}), "utf-8")      # old file, no version
    b = srv.StereoBridge(True, settings_path=p)
    assert "重新运行一次「自动校准」" in b.cal["message"] and b.settings.delay_base == 650
    p.write_text(json.dumps({"delay_ms": 650}), "utf-8")                           # no trims: nothing to redo
    assert srv.StereoBridge(True, settings_path=p).cal["message"] == ""


def test_slider_drags_are_saved_once_off_the_event_loop(tmp_path):
    async def go():
        b = srv.StereoBridge(True, settings_path=tmp_path / "s.json")
        b.loop = asyncio.get_running_loop()
        writes = []
        b.settings.write = lambda data: writes.append(data)
        ctl, _ = await connect(b, "10.20.8.1", "CONTROL")
        for v in range(20):                                      # a fast drag: 20 messages
            ctl.say(type="set", gain={"FL": v / 20})
            await asyncio.sleep(0.01)
        assert writes == []                                      # nothing written while dragging
        await asyncio.sleep(srv.SAVE_DELAY_S + 0.3)
        assert len(writes) == 1 and writes[0]["gain"]["FL"] == 0.95
        ctl.say(type="set", gain={"FL": 0.5})
        await asyncio.sleep(0.05)
        b.flush_save_now()                                       # shutdown: pending change written at once
        assert b.settings.gain["FL"] == 0.5
    run(go())


# ----------------------------------------------------------------------------- devices: hints & stats
def test_duplicate_role_hint_and_rear_overlap():
    async def go():
        b = make()
        await connect(b, "10.20.9.1", "FL")
        await connect(b, "10.20.9.2", "SR")
        second, _ = await connect(b, "10.20.9.3", "FL")
        assert second.msgs("hello")[0]["duplicates"] == ["FL"]
        rear, _ = await connect(b, "10.20.9.4", "REAR")
        assert rear.msgs("hello")[0]["duplicates"] == ["SR"]     # REAR overlaps the SR phone
        again, _ = await connect(b, "10.20.9.1", "FL")           # same device reconnecting
        assert again.msgs("hello")[0]["duplicates"] == ["FL"]    # (other FL at .3 still counts)
        fresh, _ = await connect(b, "10.20.9.5", "FC")
        assert fresh.msgs("hello")[0]["duplicates"] == []
    run(go())


def test_output_latency_and_limiting_reach_the_control_panel():
    async def go():
        b = make(join_urls=["http://192.168.137.1:8765/"])
        b.set_source(4)
        dev, _ = await connect(b, "10.20.10.1", "FL")
        ctl, _ = await connect(b, "10.20.10.2", "CONTROL")
        dev.say(type="stats", rtt=3, ahead=300, lat=212, glitches=0, state="播放中")
        await asyncio.sleep(0.02)
        st = b.state_payload()
        assert st["devices"][0]["latency"] == 212 and set(st["limit"]) == set(sr.ALL_ROLES)
        hello = ctl.msgs("hello")[0]
        assert hello["join"][0]["url"] == "http://192.168.137.1:8765/" and len(hello["join"][0]["rows"]) >= 21
        assert "join" not in dev.msgs("hello")[0], "only the control panel gets the join links"
    run(go())


def test_page_and_server_versions_match_and_hello_carries_it():
    import re
    from pathlib import Path
    root = Path(srv.__file__).parent
    m = re.search(r"const APP_VERSION = '([^']+)'", (root / "client" / "src" / "version.ts").read_text("utf-8"))
    assert m and m.group(1) == srv.APP_VERSION       # a mismatch would tell every user to reload forever
    # ... and web/, which is what the server really sends, was built from that source
    built = "".join(f.read_text("utf-8") for f in (root / "web" / "assets").glob("*.js"))
    assert srv.APP_VERSION in built, "web/ is stale: run `pnpm --dir client build`"
    html = (root / "web" / "index.html").read_text("utf-8")
    refs = re.findall(r'(?:src|href)="/(assets/[^"]+)"', html)
    assert refs and all((root / "web" / r).is_file() for r in refs), "web/index.html points at files that are not there"

    async def go():
        b = make()
        dev, _ = await connect(b, "10.20.11.1", "FL")
        assert dev.msgs("hello")[0]["version"] == srv.APP_VERSION
    run(go())


# ----------------------------------------------------------------------------- scan to join
def _format_bits(code):
    m = code.modules
    bits = [m[i][8] for i in range(6)] + [m[7][8], m[8][8], m[8][7]] + [m[8][14 - i] for i in range(9, 15)]
    return sum(int(b) << i for i, b in enumerate(bits))


def test_qr_structure_and_format_information():
    for text in ("http://192.168.137.1:8765/", "A", "x" * 150):
        code = qr.encode(text)
        n = code.size
        assert n == 17 + 4 * code.version and len(code.rows()) == n and all(len(r) == n for r in code.rows())
        for ox, oy in ((0, 0), (n - 7, 0), (0, n - 7)):                  # three finder patterns
            ring = [code.modules[oy][ox + i] for i in range(7)]
            assert all(ring) and code.modules[oy + 3][ox + 3]
        assert all(code.modules[6][i] == (i % 2 == 0) for i in range(8, n - 8))   # timing pattern
        data = (0 << 3 | code.mask)
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        assert _format_bits(code) == ((data << 10 | rem) ^ 0x5412)        # level M + chosen mask
    with pytest.raises(ValueError):
        qr.encode("x" * 300)


def test_qr_decodes_with_an_independent_reader():
    zxingcpp = pytest.importorskip("zxingcpp")
    for text in ("http://192.168.137.1:8765/", "http://10.0.0.5:18765/"):
        m = np.pad(np.array(qr.encode(text).modules, dtype=bool), 4)
        img = np.kron(np.where(m, 0, 255).astype(np.uint8), np.ones((6, 6), dtype=np.uint8))
        assert zxingcpp.read_barcodes(img)[0].text == text


def test_join_urls_prefer_the_hotspot_address(monkeypatch):
    assert srv.join_urls("127.0.0.1", 8765) == []
    assert srv.join_urls("192.168.1.9", 8765) == ["http://192.168.1.9:8765/"]
    monkeypatch.setattr(srv, "private_ips", lambda: sorted(["172.20.0.1", "10.0.0.2", "192.168.137.1", "192.168.1.5"],
                                                           key=srv.ip_rank))
    urls = srv.join_urls("0.0.0.0", 9000)
    assert urls[0] == "http://192.168.137.1:9000/" and urls[-1].startswith("http://172.20.0.1")
    assert not any("pin" in u for u in urls)


def _ad(ip, name="Wi-Fi", desc="Realtek WiFi NIC", up=True, gateway=False):
    return {"ip": ip, "name": name, "desc": desc, "iftype": 71, "up": up, "gateway": gateway}


def test_join_address_skips_vpn_and_virtual_adapters(monkeypatch):
    """The QR code used to jump between the Wi-Fi, Radmin VPN and whatever getaddrinfo listed first."""
    assert srv.is_virtual("26.53.80.31", "Radmin VPN", "Famatech Radmin VPN Ethernet Adapter")
    assert srv.is_virtual("198.18.0.1") and srv.is_virtual("100.100.1.2") and srv.is_virtual("169.254.3.4")
    assert srv.is_virtual("172.25.48.1", "vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter")
    assert srv.is_virtual("10.8.0.2", "OpenVPN TAP", "TAP-Windows Adapter V9")
    # the Windows hotspot runs on a "virtual" Wi-Fi Direct adapter, and is the best address of all
    assert not srv.is_virtual("192.168.137.1", "Local Area Connection* 10", "Microsoft Wi-Fi Direct Virtual Adapter #2")
    assert not srv.is_virtual("142.231.71.228", "Wi-Fi", "Realtek 8922AE WiFi 7 PCI-E NIC")

    ads = [_ad("26.53.80.31", "Radmin VPN", "Famatech Radmin VPN Ethernet Adapter", gateway=True),
           _ad("169.254.156.95", "Wi-Fi 2", up=False),
           _ad("142.231.71.228", gateway=True),
           _ad("192.168.56.1", "Ethernet 3", "VirtualBox Host-Only Ethernet Adapter"),
           _ad("192.168.137.1", "Local Area Connection* 10", "Microsoft Wi-Fi Direct Virtual Adapter #2"),
           _ad("127.0.0.1", "Loopback Pseudo-Interface 1", "Software Loopback Interface 1")]
    monkeypatch.setattr(srv, "_windows_adapters", lambda: ads)
    assert srv.private_ips() == ["192.168.137.1", "142.231.71.228"]
    ads.pop(4)                                                    # hotspot turned off
    assert srv.private_ips() == ["142.231.71.228"]
    ads[:] = [_ad("192.168.1.20", "Ethernet 2"), _ad("192.168.0.8", gateway=True)]
    assert srv.private_ips() == ["192.168.0.8", "192.168.1.20"], "the adapter with a router comes first"
    ads[:] = [_ad("26.53.80.31", "Radmin VPN", "Famatech Radmin VPN Ethernet Adapter")]
    assert srv.private_ips() == ["26.53.80.31"], "nothing better: still offer something"
    # no adapter information (not Windows): ranges alone keep VPN addresses out of the first place
    monkeypatch.setattr(srv, "_windows_adapters", lambda: None)
    monkeypatch.setattr(srv.socket, "getaddrinfo",
                        lambda *a, **k: [(0, 0, 0, "", (ip, 0)) for ip in ("26.53.80.31", "192.168.1.5", "169.254.1.1")])
    assert srv.private_ips() == ["192.168.1.5"]


def test_join_address_follows_network_changes(monkeypatch):
    """Hotspot turned on after the service started: the control panel's QR code moves to it by itself."""
    monkeypatch.setattr(srv, "JOIN_REFRESH_S", 0.01)

    async def go():
        b = make(join_urls=["http://142.231.71.228:8765/"])
        current = ["http://142.231.71.228:8765/"]
        b.join_source = lambda: list(current)
        ctl, _ = await connect(b, "10.20.11.1", "CONTROL")
        task = asyncio.create_task(b.join_loop())
        try:
            await asyncio.sleep(0.05)
            assert ctl.msgs("join") == [], "nothing changed, nothing sent"
            current[:] = ["http://192.168.137.1:8765/", "http://142.231.71.228:8765/"]
            await asyncio.sleep(0.08)
            sent = ctl.msgs("join")
            assert len(sent) == 1 and sent[0]["join"][0]["url"] == "http://192.168.137.1:8765/"
            assert len(sent[0]["join"][0]["rows"]) >= 21
            assert b.join[0]["url"] == "http://192.168.137.1:8765/"
            later, _ = await connect(b, "10.20.11.2", "CONTROL")  # a panel opened later gets it in hello
            assert later.msgs("hello")[0]["join"][0]["url"] == "http://192.168.137.1:8765/"
            current[:] = []                                     # a failed look-up keeps the last good links
            await asyncio.sleep(0.05)
            assert b.join[0]["url"] == "http://192.168.137.1:8765/"
        finally:
            task.cancel()
    run(go())


def test_console_qr_falls_back_when_the_console_cannot_draw_it(monkeypatch, capsys):
    srv.print_join_qr("http://192.168.137.1:8765/")
    out = capsys.readouterr().out
    assert "扫码" in out or "无法显示二维码" in out
    # Chinese Windows with redirected output: cp936/GBK has no block characters
    raw = io.BytesIO()
    gbk = io.TextIOWrapper(raw, encoding="gbk")
    monkeypatch.setattr(sys, "stdout", gbk)
    srv.print_join_qr("http://192.168.137.1:8765/")        # must not raise UnicodeEncodeError
    gbk.flush()
    assert "无法显示二维码" in raw.getvalue().decode("gbk")
