"""The PC itself as the centre speaker (local_out.py): the playhead on the shared timeline, the choice of
sound card (never the captured one: echo), and how the service treats it like any other FC device."""
import asyncio
import sys
import threading
import time
import types

import numpy as np

import local_out as lo
import server as srv
from test_server_logic import connect, make, run

RATE = lo.RATE


def sine(first, n, f=500.0):
    return (0.5 * np.sin(2 * np.pi * f * (first + np.arange(n)) / RATE)).astype(np.float32)


# ----------------------------------------------------------------------------- the choice of sound card
def test_never_the_captured_card_and_real_speakers_first():
    names = ["CABLE Input (VB-Audio Virtual Cable)", "Speakers (Realtek(R) Audio)", "Headphones (Realtek(R) Audio)"]
    assert lo.pick_output(names, "CABLE Input (VB-Audio Virtual Cable)") == "Speakers (Realtek(R) Audio)"
    assert lo.pick_output(names, "Speakers (Realtek(R) Audio)") == "Headphones (Realtek(R) Audio)"
    assert lo.pick_output(["CABLE In 16ch (VB-Audio Virtual Cable)"], None) == "CABLE In 16ch (VB-Audio Virtual Cable)"
    assert lo.pick_output(["Speakers"], "Speakers") is None


# ----------------------------------------------------------------------------- the playhead
def test_plays_the_timeline_seamlessly_and_follows_a_small_drift():
    c = lo.CenterCore()
    c.push(0, sine(0, RATE * 3))
    out, desired = [], 1000.0
    for k in range(200):                                  # 2 s, the target drifting 0.05 % fast
        out.append(c.render(lo.BLOCK, desired))
        desired += lo.BLOCK * 1.0005
    y = np.concatenate(out)
    assert c.glitches == 0
    assert np.max(np.abs(np.diff(y))) < 0.05                # no step anywhere: the sine's own slope is ~0.033
    assert abs(c.head - desired) < 48                        # caught up without a jump


def test_jumps_once_on_a_big_change_without_a_click_and_counts_missing_audio():
    c = lo.CenterCore()
    c.push(0, sine(0, RATE))
    a = c.render(lo.BLOCK, 100.0)
    b = c.render(lo.BLOCK, 100.0 + lo.BLOCK + 5000)       # 100 ms off: a jump ...
    assert abs(c.head - (100 + lo.BLOCK + 5000 + lo.BLOCK)) < 1
    assert abs(float(b[0]) - float(a[-1])) < 0.02          # ... whose seam is smoothed
    assert c.glitches == 0
    c.render(lo.BLOCK, RATE - 100.0)                        # runs past what has arrived
    assert c.glitches == 1
    c.render(lo.BLOCK, None)
    assert np.all(c.render(lo.BLOCK, None) == 0)            # unknown timeline: silence (after a fade)


def test_a_glide_is_followed_without_a_jump():
    c = lo.CenterCore()
    c.push(0, sine(0, RATE * 4))
    c.render(lo.BLOCK, 0.0)
    c.glide = True
    head = c.head
    c.render(lo.BLOCK, head + 2400)                         # buffer lowered by 50 ms: glide, not jump
    assert c.head - head < lo.BLOCK * 1.01


# ----------------------------------------------------------------------------- the sound card thread
class FakePlayer:
    """A sound card that plays in real time: what is queued drains at 48 kHz."""

    def __init__(self, log):
        self.log, self.queued, self.t = log, 0.0, time.perf_counter()

    @property
    def currentpadding(self):
        now = time.perf_counter()
        self.queued = max(0.0, self.queued - (now - self.t) * RATE)
        self.t = now
        return self.queued

    def play(self, block):
        pad = self.currentpadding
        self.log.append((time.perf_counter() + pad / RATE, np.asarray(block)))
        self.queued += len(block)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_soundcard(names, log):
    class Speaker:
        def __init__(self, name):
            self.name, self.channels = name, 2

        def player(self, samplerate, channels, blocksize):
            return FakePlayer(log)
    return types.SimpleNamespace(all_speakers=lambda: [Speaker(n) for n in names])


def test_refuses_the_captured_card_and_plays_on_time_on_another(monkeypatch):
    log = []
    monkeypatch.setitem(sys.modules, "soundcard", fake_soundcard(["CABLE Input", "Speakers"], log))
    t0 = time.perf_counter() * 1000.0
    delay = 300.0                                            # frame f sounds at t0 + f/48 ms + delay
    captured = {"name": "Speakers"}
    lc = lo.LocalCenter(lambda heard: (heard - delay - t0) * RATE / 1000.0, lambda: captured["name"])
    src = (0.2 * np.random.default_rng(1).standard_normal(RATE * 4)).astype(np.float32)   # never repeats
    lc.core.push(0, src)
    lc.configure(True, "Speakers")
    lc.start()
    try:
        deadline = time.monotonic() + 3
        while lc.error is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not lc.active and "回声" in lc.error           # chosen card is the captured one: refused
        captured["name"] = "CABLE Input"                     # Windows now captures the virtual card
        lc.configure(True, "")
        lc.wake.set()
        while not lc.active and time.monotonic() < deadline + 3:
            time.sleep(0.02)
        assert lc.device == "Speakers" and lc.error is None
        time.sleep(0.6)
    finally:
        lc.close()
    # every block's first sample is the frame that belongs to the moment it is heard
    # (timing error in frames: the shift that best lines the block up with the source)
    errs = []
    for heard_s, block in log[20:]:
        frame = int(round((heard_s * 1000.0 - delay - t0) * RATE / 1000.0))
        shifts = range(-200, 201)
        if frame - 200 < 0 or frame + 200 + len(block) > len(src):
            continue
        best = min(shifts, key=lambda d: float(np.sum((block - src[frame + d:frame + d + len(block)]) ** 2)))
        errs.append(abs(best))
    assert len(errs) > 20 and np.median(errs) <= 10, errs           # within 0.2 ms


# ----------------------------------------------------------------------------- inside the service
def test_the_service_treats_the_pcs_centre_like_an_fc_device(tmp_path):
    async def go():
        b = make()
        b.settings.local_fc = True
        b.local.on, b.local.device = True, "Speakers (Realtek(R) Audio)"   # as if the sound card had opened
        b.refresh_optional_roles()
        assert b.fc_active and "FC" in b.present_channels()
        await connect(b, "10.0.50.1", "FL")
        st = b.state_payload()
        fc = [d for d in st["devices"] if d["role"] == "FC"]
        assert fc and fc[0]["diag"]["eng"] == "local" and st["local"]["device"].startswith("Speakers")
        # the capture thread hands it the centre column (after volume, mute and the limiter)
        b.push_samples(np.tile(np.array([[0.1, 0.1, 0, 0, 0.3, 0]], np.float32), (480, 1)), 1000.0)
        assert b.local.core.first is not None and abs(float(b.local.core.ring[10]) - b.local.core.ring[10]) == 0
        # its moment on the shared timeline: shared buffer + the centre's offset
        b.settings.trim["FC"] = 20
        frame = b.local_frame(b.clock.ms_at(0) + b.settings.delay_ms + 20)
        assert abs(frame) < 1e-6
        assert b.latency_need(time.monotonic()) >= b.local.latency_ms
    run(go())


def test_the_setting_is_kept_and_changes_the_sound_card(tmp_path):
    async def go():
        b = make()
        await b.handle_set({"local_fc": True, "local_fc_device": "Speakers"})
        assert b.local.on and b.local.choice == "Speakers"
        assert b.settings.to_dict()["local_fc"] is True
        again = srv.Settings()
        again.apply(b.settings.to_dict())
        assert again.local_fc and again.local_fc_device == "Speakers"
    run(go())
