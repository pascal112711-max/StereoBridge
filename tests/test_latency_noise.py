"""Capture timing, latency and the automatic buffer: the fixes for ticking ("滴滴滴") and devices drifting
apart / the delay growing between sessions."""
import asyncio
import json
import sys
import threading
import time

import numpy as np

import server as srv
import surround as sr
from test_capture_logic import HEARD, FakeRecorder, Loop, fake_soundcard, frame_stream
from test_server_logic import connect, make, run

RATE = sr.RATE


# ----------------------------------------------------------------------------- elastic buffer
def sine(start, n, f=997.0, amp=0.5):
    i = np.arange(start, start + n, dtype=np.float64)
    return amp * np.sin(2 * np.pi * f * i / RATE)


def feed_with_drift(eb, ticks, drift, f=997.0, packet=480):
    """A sound card `drift` faster than the pacer: 10 ms packets in, one 20 ms block out per tick.
    Returns (outputs, the input position each output block started at, skips)."""
    made, acc, outs, starts, skips = 0, 0.0, [], [], 0
    for tick in range(ticks):
        for _ in range(2):
            acc += packet * (1 + drift)
            k = int(acc) - made
            s = sine(made, k, f)
            eb.push(np.column_stack((s, -s)))
            made += k
        if tick < 2:
            continue                                     # priming, like the pacer
        start = made - eb.fill                           # absolute input index of the read position
        got = eb.pull(960)
        assert got is not None, f"underrun at tick {tick}"
        out, skipped = got
        skips += skipped
        outs.append(out)
        starts.append((start, eb.ratio))
    return outs, starts, skips


def test_elastic_buffer_absorbs_clock_drift_without_a_seam():
    for drift in (3e-4, -3e-4):                          # far more than real sound cards (10-200 ppm)
        eb = sr.ElasticBuffer(2, target=1440)
        outs, starts, skips = feed_with_drift(eb, 2500, drift)    # 50 s
        assert skips == 0
        # every output sample is the input signal at the position it was read from: no holes, no jumps
        worst = 0.0
        for out, (start, ratio) in zip(outs[100:], starts[100:]):
            ref = 0.5 * np.sin(2 * np.pi * 997.0 * (start + ratio * np.arange(960)) / RATE)
            worst = max(worst, float(np.abs(out[:, 0] - ref).max()))
            assert np.allclose(out[:, 1], -out[:, 0], atol=1e-6)
        assert worst < 0.5 * 10 ** (-55 / 20), worst      # interpolation error below -55 dB (inaudible)
        # the rate correction stays tiny and the fill (= latency) settles near the target
        assert abs(eb.ratio - 1 - drift) < 1e-4
        assert abs((eb.fill + 960) - eb.target) < 0.01 * RATE


def test_elastic_buffer_copies_exactly_at_the_nominal_rate():
    eb = sr.ElasticBuffer(1, target=960, gain=0.0)       # no correction: ratio stays exactly 1
    x = np.random.default_rng(1).uniform(-1, 1, 9600).astype(np.float32)
    eb.push(x[:1920])
    outs, pos = [], 1920
    for _ in range(7):
        out, skipped = eb.pull(960)
        outs.append(out[:, 0])
        eb.push(x[pos:pos + 960])
        pos += 960
    assert np.array_equal(np.concatenate(outs), x[:7 * 960])


def test_elastic_buffer_cuts_a_burst_back_once_and_fades_out_on_underrun():
    eb = sr.ElasticBuffer(1, target=1440)
    eb.push(np.full((1440 + 960 + eb.max_excess + 2000, 1), 0.25, np.float32))    # backlog after a stall
    out, skipped = eb.pull(960)
    assert skipped and abs(eb.fill - (1440 - 960)) < 2 and np.allclose(out, 0.25)
    assert eb.pull(960) is None                          # not enough left: nothing consumed
    left = eb.fill
    tail = eb.flush(960)[:, 0]
    assert abs(tail[0] - 0.25) < 1e-6 and tail[int(left) - 1] < 0.01 and not tail[int(left) + 1:].any()
    assert np.abs(np.diff(tail)).max() < 0.01            # faded, not cut: no click
    assert eb.fill == 0


def test_elastic_buffer_is_cheap_enough_for_eight_channels():
    eb = sr.ElasticBuffer(8, target=1440)
    eb.push(np.zeros((1440, 8), np.float32))
    t = time.perf_counter()
    for _ in range(100):
        eb.push(np.zeros((960, 8), np.float32))
        assert eb.pull(960) is not None
    assert (time.perf_counter() - t) / 100 < 0.004       # per 20 ms block, with plenty of room


# ----------------------------------------------------------------------------- capture with jitter
class JitteryRecorder(FakeRecorder):
    """Every 7th packet arrives 30 ms late (a busy PC), the following ones catch up at once."""

    def record(self, numframes=None):
        n = numframes or self.PACKET
        self.n += 1
        self.due += n / 48000
        late = 0.03 if self.n % 7 == 0 else 0.0
        self.bridge.stop_flag.wait(max(0.0, self.due + late - time.perf_counter()))
        if self.bridge.stop_flag.is_set():
            return None
        return np.tile(0.1 * (np.arange(len(self.channels)) + 1), (n, 1))


def test_late_windows_packets_never_become_holes(monkeypatch):
    """The old pacer turned every Windows block more than 12 ms late into 20 ms of silence (a tick on every
    device) and piled the late blocks up as extra latency.  Now late packets are waited for."""
    b = srv.StereoBridge(False, renderer=sr.ChannelBedRenderer(center_mix=False))
    b.loop = Loop()
    b.listening = HEARD
    sc, mic = fake_soundcard(b, 4)
    mic.recorder = lambda samplerate, channels, blocksize: JitteryRecorder(b, channels)
    monkeypatch.setitem(sys.modules, "soundcard", sc)
    timer = threading.Timer(1.5, b.stop_flag.set)
    timer.start()
    b.capture()
    timer.cancel()
    stream = frame_stream(b)
    assert len(stream) > 50
    want = int(0.1 * 32767)
    for first, _, pcm in stream[1:]:                     # (the very first block fades in)
        assert np.abs(pcm.astype(int) - want).max() <= 1, "a hole or click in the stream"
    for (f0, _, d0), (f1, _, _) in zip(stream, stream[1:]):
        assert f1 == f0 + len(d0)


# ----------------------------------------------------------------------------- one timeline across reopen
def test_reopened_capture_continues_the_devices_timeline():
    b = srv.StereoBridge(True)
    b.loop = Loop()
    b.listening = HEARD
    b.set_source(2)
    b.idle_stream(0.1)                                   # a first stretch of stream
    t_end, f_end = b.timeline_end, b.frame_cursor
    time.sleep(0.25)                                     # the capture is being reopened
    start = b.timeline_start()
    # frame index advanced with the clock: the devices see a gap, not a jump of time against frames
    assert abs((b.frame_cursor - f_end) - (start - t_end) * RATE) <= 1
    b.idle_stream(0.06)
    stream = frame_stream(b)
    for (f0, t0, _), (f1, t1, _) in zip(stream, stream[1:]):
        assert abs((t1 - t0) - (f1 - f0) * 1000 / RATE) < 0.05      # one straight line (ms per frame)


def test_default_device_change_keeps_devices_fed_with_silence(monkeypatch):
    b = srv.StereoBridge(False)
    b.loop = Loop()
    b.listening = HEARD
    calls = []

    def capture():
        calls.append(time.perf_counter())
        b.error = None                                   # returned because the default device changed
        if len(calls) == 2:
            b.stop_flag.set()

    b.capture = capture
    b.set_source(2)
    b.capture_forever()
    assert len(calls) == 2 and calls[1] - calls[0] < 1.0         # reopened quickly (was 2 s of nothing)
    assert len(b.loop.packets) >= 10                     # devices kept getting (silent) blocks meanwhile


# ----------------------------------------------------------------------------- automatic buffer
def test_raised_buffer_starts_again_from_the_users_value(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"version": srv.SETTINGS_VERSION, "delay_ms": 650, "delay_base_ms": 300,
                             "auto_buffer": True}), "utf-8")
    assert srv.StereoBridge(True, settings_path=p).settings.delay_ms == 300
    p.write_text(json.dumps({"version": srv.SETTINGS_VERSION, "delay_ms": 650, "delay_base_ms": 300,
                             "auto_buffer": False}), "utf-8")
    assert srv.StereoBridge(True, settings_path=p).settings.delay_ms == 650   # manual mode: as saved


def test_warm_up_and_stream_interruptions_do_not_raise_the_buffer():
    async def go():
        b = make()
        a, _ = await connect(b, "10.0.9.1", "FL")
        a.say(type="stats", rtt=3, ahead=300, glitches=0, state="x")
        await asyncio.sleep(0.02)
        a.say(type="stats", rtt=3, ahead=300, glitches=10, state="x")       # still warming up
        await asyncio.sleep(0.02)
        assert not b.glitch_events and not await b.auto_buffer_tick(time.monotonic())
        next(iter(b.clients)).joined -= srv.JOIN_GRACE_S
        b.stream_down = True                                                 # PC capture being reopened
        a.say(type="stats", rtt=3, ahead=300, glitches=20, state="x")
        await asyncio.sleep(0.02)
        b.stream_down, b.glitch_quiet_until = False, time.monotonic() + 5    # ...and just back
        a.say(type="stats", rtt=3, ahead=300, glitches=30, state="x")
        await asyncio.sleep(0.02)
        assert not b.glitch_events and b.settings.delay_ms == 450
        b.glitch_quiet_until = 0.0                                           # real network trouble counts
        a.say(type="stats", rtt=3, ahead=300, glitches=35, state="x")
        await asyncio.sleep(0.02)
        assert await b.auto_buffer_tick(time.monotonic()) and b.settings.delay_ms == 500
    run(go())


def test_a_device_that_never_plays_does_not_push_everybodys_buffer_up():
    """A phone with a broken audio clock misses audio in every block, however big the buffer: it must not
    drive the shared buffer to the maximum (real case: an Android phone took it from 220 to 1170 ms)."""
    async def go():
        b = make()
        a, _ = await connect(b, "10.0.9.2", "FL")
        a.say(type="stats", rtt=3, ahead=None, glitches=0, state="x", code="buffering")
        await asyncio.sleep(0.02)
        peer = next(iter(b.clients))
        peer.joined -= srv.JOIN_GRACE_S
        for g in (400, 800, 1200):
            a.say(type="stats", rtt=3, ahead=None, glitches=g, state="x", code="buffering")
            await asyncio.sleep(0.02)
        assert not b.glitch_events and not await b.auto_buffer_tick(time.monotonic())
        a.say(type="stats", rtt=3, ahead=300, glitches=1205, state="x", code="playing")   # back: the stall's
        await asyncio.sleep(0.02)                                                           # glitches do not count
        assert not b.glitch_events
        a.say(type="stats", rtt=3, ahead=300, glitches=1205, state="x", code="playing")
        await asyncio.sleep(0.02)
        a.say(type="stats", rtt=3, ahead=None, glitches=1210, state="x", code="buffering")
        await asyncio.sleep(0.02)
        assert await b.auto_buffer_tick(time.monotonic()) and b.settings.delay_ms == 500
    run(go())


def test_buffer_covers_the_slowest_devices_output_latency_at_once():
    """An Android phone that hears its audio 516 ms after it is due cannot play from a 220 ms buffer, however
    long it waits: the buffer goes straight to what it needs, and does not glide below it."""
    async def go():
        b = make()
        s = b.settings
        s.delay_ms = s.delay_base = 220
        a, _ = await connect(b, "10.0.9.3", "FL")
        c, _ = await connect(b, "10.0.9.4", "FR")
        a.say(type="stats", rtt=3, ahead=None, lat=516, glitches=0, state="x", code="buffering")
        c.say(type="stats", rtt=3, ahead=200, lat=5, glitches=0, state="x", code="playing")
        await asyncio.sleep(0.02)
        now = time.monotonic()
        assert await b.auto_buffer_tick(now) and s.delay_ms == 650               # 516 + 120 -> 650
        for p in b.clients:
            p.joined -= 1000
        b.last_glitch_at = now - 1000
        far = now + 10000
        for p in b.clients:
            p.last_stats = far
        assert not await b.auto_buffer_tick(far) and s.delay_ms == 650            # not below what it needs
        b.clients = {p for p in b.clients if p.latency < 100}                     # the phone leaves
        assert await b.auto_buffer_tick(far + 100) and s.delay_ms == 600          # glides back towards 220
    run(go())


# ----------------------------------------------------------------------------- A/V sync figure
def test_av_sync_is_buffer_plus_offsets_plus_capture_until_calibrated():
    async def go():
        b = make()
        await connect(b, "10.0.20.1", "FL")
        await connect(b, "10.0.20.2", "FR")
        b.settings.trim.update({"FL": 40, "FR": 0, "SL": -300})            # SL has no device: not counted
        b.capture_lag_ms = 25.0
        av = b.state_payload()["av"]
        assert av["ms"] == 450 + 20 + 25 and av["calibrated"] is False
        b.settings.apply({"delay": 300})
        assert b.av_sync()["ms"] == 300 + 20 + 25                         # follows the buffer at once
    run(go())


def test_calibration_measures_the_devices_real_extra_delay_for_av_sync(tmp_path):
    from test_server_logic import const_block, push, simulated_worker

    async def go():
        b = srv.StereoBridge("123456", True, settings_path=tmp_path / "s.json")
        b.loop = asyncio.get_running_loop()
        b.set_source(4)
        for i, r in enumerate(("FL", "FR", "REAR")):
            await connect(b, f"10.0.21.{i}", r)
        for k in range(20):
            await push(b, const_block(4), 1000.0 + 20 * k)
        lat = {"FL": 0.020, "FR": 0.060, "SL": 0.100, "SR": 0.100}          # devices really this late
        common = 0.010 + srv.MIC_INPUT_MS / 1000                            # mic latency (+10 ms unexplained)
        b.calibration_worker = simulated_worker(b, lat, common=common)
        await b.run_calibration()
        assert b.cal["status"] == "done" and "影音同步" in b.cal["message"]
        # after calibration every channel sounds at delay + trim + its latency (all equal): that is the A/V delay
        t = b.settings.trim
        real = sum(b.settings.delay_ms + t[c] + lat[c] * 1000 for c in lat) / len(lat) + 10.0
        assert abs(b.av_sync()["ms"] - real) <= 2, (b.av_sync(), real)
        assert b.av_sync()["calibrated"] and str(b.av_sync()["ms"]) in b.cal["message"]
        b.flush_save_now()
        again = srv.Settings(tmp_path / "s.json")                           # remembered across restarts
        assert again.av_extra_ms == b.settings.av_extra_ms
    run(go())


# ----------------------------------------------------------------------------- automatic buffer: no see-saw
def test_buffer_does_not_glide_back_to_a_level_that_just_failed():
    """Dropouts at 750 ms raised the buffer to 800; it used to glide back to 750 half a minute later, fail,
    jump back up - every device's delay kept changing.  Now the raised level holds, longer after each raise."""
    async def go():
        b = make()
        a, _ = await connect(b, "10.0.40.1", "FL")
        next(iter(b.clients)).joined -= srv.JOIN_GRACE_S
        s = b.settings
        s.delay_ms = s.delay_base = 750
        now = time.monotonic()
        b.glitch_events.append((now, 5))
        assert await b.auto_buffer_tick(now) and s.delay_ms == 800                 # dropouts: raised
        b.last_glitch_at = now
        later = now + srv.STABLE_S + srv.LOWER_GAP_S + 5
        assert not await b.auto_buffer_tick(later) and s.delay_ms == 800           # stable, but holds the level
        after = now + srv.FLOOR_HOLD_S + 1
        assert await b.auto_buffer_tick(after) and s.delay_ms == 750               # held long enough: back down
        b.glitch_events.append((after + 1, 5))
        assert await b.auto_buffer_tick(after + 1) and s.delay_ms == 800           # failed again ...
        assert not await b.auto_buffer_tick(after + srv.FLOOR_HOLD_S + 60)         # ... now held twice as long
        assert await b.auto_buffer_tick(after + 2 * srv.FLOOR_HOLD_S + 60) and s.delay_ms == 750
        holds = []                                                                 # a burst of raises in a row:
        for k in range(3):                                                         # the hold grows once (it had
            b.glitch_events.append((after + 2000 + 10 * k, 5))                     # glided down), not per step
            assert await b.auto_buffer_tick(after + 2000 + 10 * k)
            holds.append(b.floor_hold)
        assert holds[0] == holds[1] == holds[2]
        ctl, _ = await connect(b, "10.0.40.2", "CONTROL")
        b.glitch_events.append((after + 3000, 5))
        await b.auto_buffer_tick(after + 3000)
        ctl.say(type="set", delay=900)                                             # chosen by hand: starts afresh
        await asyncio.sleep(0.05)
        assert b.floor_ms == 0 and s.delay_base == 900
    run(go())
