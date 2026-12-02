"""Metronome: the same beat at the same frame on every channel, so the offsets can be fine-tuned by ear."""
import asyncio
import math

import numpy as np

import server as srv
import surround as sr
from test_server_logic import connect, decode, make, push, run

RATE = sr.RATE
BLOCK = 960


def beats_of(b, blocks, bpm=120, **kw):
    """Run `blocks` silent stereo blocks with the metronome on; returns {column: [beat frames]}."""
    b.set_metronome({"on": True, "bpm": bpm, **kw})
    got: dict[int, list[int]] = {}
    sounds: dict[int, np.ndarray] = {}
    real = b.add_injection

    def spy(col, start, samples):
        got.setdefault(col, []).append(start)
        sounds[col] = samples
        real(col, start, samples)
    b.add_injection = spy
    for k in range(blocks):
        b.push_samples(np.zeros((BLOCK, 2), dtype=np.float32), 1000.0 + 20 * k)
    return got, sounds


def test_every_channel_gets_each_beat_at_the_same_frame():
    async def go():
        b = make()
        first = b.frame_cursor
        got, sounds = beats_of(b, 105)                    # 2.1 s at 120 BPM: beats at 0, 0.5, ... 2.0 s
        period = RATE * 60 // 120
        want = [first + k * period for k in range(5)]
        assert set(got) == set(range(len(sr.ALL_ROLES)))
        assert all(frames == want for frames in got.values()), got
        lfe = sr.ALL_INDEX["LFE"]
        assert len(sounds[lfe]) > len(sounds[0])          # the subwoofer gets the 80 Hz thump, not the tick
        spectrum = np.abs(np.fft.rfft(sounds[0]))
        assert 1500 < np.argmax(spectrum) * RATE / len(sounds[0]) < 2100      # the tick sits near 1.8 kHz
    run(go())


def test_tempo_is_clamped_and_a_new_tempo_restarts_the_beat():
    async def go():
        b = make()
        b.set_metronome({"on": True, "bpm": 1000})
        assert b.metro_bpm == srv.METRO_MAX
        b.set_metronome({"bpm": 1})
        assert b.metro_bpm == srv.METRO_MIN
        for bad in (True, "90", float("nan"), None):
            b.set_metronome({"bpm": bad, "on": "yes"})
            assert b.metro_bpm == srv.METRO_MIN and b.metro_on is True
        got, _ = beats_of(b, 60, bpm=60)                  # 1.2 s at 60 BPM: beats at 0 and 1.0 s
        start = got[0][0]
        assert got[0] == [start, start + RATE]
        cursor = b.frame_cursor
        b.set_metronome({"bpm": 240})                     # the beat restarts at the next block
        for k in range(20):
            b.push_samples(np.zeros((BLOCK, 2), dtype=np.float32), 3000.0 + 20 * k)
        assert got[0][2:] == [cursor, cursor + RATE // 4]
    run(go())


def test_muted_channels_stay_silent_and_the_beat_follows_the_volume():
    async def go():
        b = make()
        b.settings.apply({"mute": {"FL": True}, "gain": {"FR": 0.5}})
        b.refresh_gain_vec()
        got, sounds = beats_of(b, 30)
        assert sr.ALL_INDEX["FL"] not in got and sr.ALL_INDEX["FR"] in got
        fr, sl = sounds[sr.ALL_INDEX["FR"]], sounds[sr.ALL_INDEX["SL"]]
        assert np.abs(fr).max() == np.abs(sl).max() * 0.5
        b.settings.apply({"master_mute": True})
        b.refresh_gain_vec()
        b.injections.clear()
        for k in range(60):
            b.push_samples(np.zeros((BLOCK, 2), dtype=np.float32), 5000.0 + 20 * k)
        assert not b.injections                           # everything muted: no beat anywhere
    run(go())


def test_the_metronome_pauses_during_a_calibration():
    async def go():
        b = make()
        b.calibrating = True
        got, _ = beats_of(b, 60)
        assert not got
        b.calibrating = False
        for k in range(5):
            b.push_samples(np.zeros((BLOCK, 2), dtype=np.float32), 9000.0 + 20 * k)
        assert got                                        # and starts again straight after it
    run(go())


def test_devices_receive_the_tick_on_the_same_frame():
    async def go():
        b = make()
        b.set_source(4)
        fl, _ = await connect(b, "10.0.40.1", "FL")
        sr_dev, _ = await connect(b, "10.0.40.2", "SR")
        ctl, _ = await connect(b, "10.0.40.3", "CONTROL")
        ctl.say(type="metronome", on=True, bpm=100)
        await asyncio.sleep(0.05)
        assert ctl.msgs("state")[-1]["metronome"] == {"on": True, "bpm": 100}
        quiet = np.zeros((BLOCK, 4), dtype=np.float32)
        for k in range(10):
            await push(b, quiet, 1000.0 + 20 * k)

        def onset(rec):
            for pkt in rec.audio():
                first, _, pcm = decode(pkt)
                hit = np.flatnonzero(pcm)
                if hit.size:
                    return first + int(hit[0])
            return None
        a, c = onset(fl), onset(sr_dev)
        assert a is not None and a == c
    run(go())


def test_only_a_control_panel_can_switch_it_and_it_stops_when_the_last_one_leaves():
    async def go():
        b = make()
        dev, _ = await connect(b, "10.0.41.1", "FL")
        dev.say(type="metronome", on=True)
        await asyncio.sleep(0.02)
        assert b.metro_on is False
        ctl, task = await connect(b, "10.0.41.2", "CONTROL")
        ctl.say(type="metronome", on=True)
        await asyncio.sleep(0.02)
        assert b.metro_on is True
        ctl.ws.feed_close()
        await asyncio.gather(task, return_exceptions=True)
        assert b.metro_on is False
    run(go())


def test_beat_frames_do_not_drift_over_a_long_run():
    """round(k * period), not a running sum: after an hour at a tempo whose period is not a whole number of
    frames, the beat is still on the grid."""
    b = srv.StereoBridge(True)
    b.metro_on, b.metro_bpm, b.metro_anchor = True, 70, 0
    seen = []
    b.add_injection = lambda col, start, samples: seen.append(start) if col == 0 else None
    hour = 3600 * RATE
    b.metronome_beats(hour, RATE * 2)
    period = RATE * 60 / 70
    k = math.ceil(hour / period)
    assert seen[0] == round(k * period)
