"""Lyrics and light: LRC parsing, the media-session bookkeeping, the beats, and the control panel's settings."""
import asyncio

import numpy as np

import nowplaying as npx
import server as srv
import surround as sr
from test_server_logic import connect, make, run

RATE = sr.RATE


def test_parse_lrc_handles_several_tags_metadata_and_word_tags():
    text = ("[ar:Someone]\n[ti:Song]\n[00:01.50]First line\n[00:10.00][01:00.25]Chorus\n"
            "[00:05.123]<00:05.10>Word <00:05.60>tags\n[00:20.00]\nnot a lyric line\n[02:03]晴天")
    assert npx.parse_lrc(text) == [(1500, "First line"), (5123, "Word tags"), (10000, "Chorus"), (20000, ""),
                                   (60250, "Chorus"), (123000, "晴天")]
    assert npx.parse_lrc("") == []


def test_apple_music_artist_and_album_are_split():
    assert npx.split_artist("Enya — Shepherd Moons", "") == ("Enya", "Shepherd Moons")
    assert npx.split_artist("Enya", "Shepherd Moons") == ("Enya", "Shepherd Moons")
    assert npx.split_artist("A — B", "Album") == ("A — B", "Album")      # a real album: leave the artist alone


class FakeLrclib:
    """Answers LRCLIB's /get and /search from a list of songs, recording what was asked."""

    def __init__(self, songs):
        self.songs, self.asked = songs, []

    def get(self, url, params=None, headers=None):
        self.asked.append((url.rsplit("/", 1)[-1], dict(params or {})))
        if not url.startswith(npx.LRCLIB):                  # the other lyrics sites: nothing there
            return _Reply(404, {})
        if url.endswith("/get"):
            hit = [s for s in self.songs if s["trackName"] == params.get("track_name")
                   and s["artistName"] == params.get("artist_name")]
            return _Reply(200 if hit else 404, hit[0] if hit else {})
        if "q" in params:                                   # free text: the artist and the title must both match
            return _Reply(200, [s for s in self.songs if s["trackName"] in params["q"] and s["artistName"] in params["q"]])
        return _Reply(200, [s for s in self.songs if s["trackName"] == params["track_name"]])


class _Reply:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return self.body


def test_lyrics_are_found_by_title_and_length_when_the_artist_is_named_differently():
    songs = [dict(trackName="咏春", artistName="七朵组合", duration=506.0, syncedLyrics="[00:01.00]long version"),
             dict(trackName="咏春", artistName="七朵组合", duration=271.0, syncedLyrics="[00:01.00]花踌躇柳"),
             dict(trackName="咏春", artistName="七朵组合", duration=268.0, syncedLyrics="[00:01.00]another cut")]
    site = FakeLrclib(songs)
    assert run(npx.fetch_lyrics(site, "咏春", "Seven combination", 270.4)) == [(1000, "花踌躇柳")]
    assert ("search", {"track_name": "咏春"}) in site.asked
    # no version of that length (or no length known): nothing, rather than another song of the same name
    assert run(npx.fetch_lyrics(FakeLrclib(songs), "咏春", "Seven combination", 300.0)) is None
    assert run(npx.fetch_lyrics(FakeLrclib(songs), "咏春", "Seven combination", None)) is None


class FakeStores:
    """NetEase, QQ Music and Kugou answering searches and lyrics from fixed tables; LRCLIB has nothing."""

    def __init__(self, netease=(), qq=(), lyrics=None):
        self.netease, self.qq, self.lyrics, self.asked = list(netease), list(qq), lyrics or {}, []

    def get(self, url, params=None, headers=None):
        params = dict(params or {})
        self.asked.append(url)
        if url.startswith(npx.NETEASE + "/cloudsearch"):
            return _Reply(200, {"result": {"songs": [dict(id=i, name=n, ar=[{"name": a}], dt=int(sec * 1000))
                                                     for i, n, a, sec in self.netease]}})
        if url.startswith(npx.NETEASE + "/song/lyric"):
            return _Reply(200, {"lrc": {"lyric": self.lyrics.get(params["id"], "")}})
        if url.startswith(npx.QQ + "/soso"):
            return _Reply(200, {"data": {"song": {"list": [dict(songmid=i, songname=n, singer=[{"name": a}], interval=sec)
                                                           for i, n, a, sec in self.qq]}}})
        if url.startswith(npx.QQ + "/lyric"):
            return _Reply(200, {"lyric": self.lyrics.get(params["songmid"], "")})
        if url.startswith(npx.LRCLIB):
            return _Reply(200, [] if url.endswith("/search") else {})
        return _Reply(404, {})


LRC = "[00:01.00]第一句\n[00:05.00]第二句\n[00:09.00]第三句\n[00:13.00]第四句"


def test_lyrics_lrclib_lacks_are_found_on_the_chinese_stores_by_title_and_length():
    # Apple Music: "静音恋人 (两颗缠绕的心)" by "Li Yue"; the stores: 礼越, a sped-up cut and another singer's song
    songs = [(1, "静音恋人 (1.2x)", "礼越", 172.2), (2, "静音恋人 (两颗缠绕的心版)", "流云", 114.3),
             (3, "静音恋人", "邹沛沛", 210.2), (4, "静音恋人 (两颗缠绕的心)", "礼越", 206.6)]
    site = FakeStores(netease=songs, lyrics={"1": LRC.replace("第", "快"), "3": LRC.replace("第", "邹"), "4": LRC})
    lines = run(npx.find_lyrics(site, "静音恋人 (两颗缠绕的心)", "Li Yue", 206.0))
    assert lines == [(1000, "第一句"), (5000, "第二句"), (9000, "第三句"), (13000, "第四句")]
    assert not any("/song/lyric" in u for u in site.asked[:-1])         # straight to the right one
    # nothing of that length: nothing, rather than another version of the song
    assert run(npx.find_lyrics(FakeStores(netease=songs[:3], lyrics={"1": LRC, "3": LRC}), "静音恋人", "Li Yue", 190.0)) is None


def test_lyrics_fall_through_to_qq_music_and_skip_instrumental_notices():
    site = FakeStores(netease=[(7, "晴天", "周杰伦", 269.0)], qq=[("m1", "晴天", "周杰伦", 269)],
                      lyrics={"7": "[00:00.00]纯音乐，请欣赏\n[00:01.00]作曲 : 周杰伦\n[00:02.00]编曲 : x\n[00:03.00]y", "m1": LRC})
    assert run(npx.find_lyrics(site, "晴天", "Jay Chou", 269.4))[0] == (1000, "第一句")
    # no length known: the artist has to be the same
    assert run(npx.find_lyrics(FakeStores(qq=[("m1", "晴天", "周杰伦", 269)], lyrics={"m1": LRC}), "晴天", "Jay Chou", None)) is None
    assert run(npx.find_lyrics(FakeStores(qq=[("m1", "晴天", "周杰伦", 269)], lyrics={"m1": LRC}), "晴天", "周杰伦", None))


def test_names_are_compared_without_brackets_widths_or_case():
    assert npx._base("静音恋人（两颗缠绕的心）") == npx._base("静音恋人 - Live") == "静音恋人"
    assert npx._norm("Ｈｅｌｌｏ， World!") == "helloworld"
    assert npx._pick([(1, "Hello (Remix)", ["X"], 200), (2, "hello", ["X"], 201)], "Hello", "Y", 200.5) == [2, 1]


def test_track_position_runs_only_while_playing():
    t = npx.Track(title="x", playing=True, pos_ms=10000, at_ms=500.0)
    assert t.position(1500.0) == 11000
    t.playing = False
    assert t.position(99999.0) == 10000


def test_beats_are_found_in_a_kick_pattern_and_not_in_a_steady_tone():
    det = npx.BeatDetector(RATE)
    n, t = 960, np.arange(960) / RATE
    hits = []
    for k in range(150):                                  # 3 s: a 60 Hz kick every 0.5 s over quiet noise
        block = 0.01 * np.random.default_rng(k).standard_normal(n)
        if k % 25 == 0:
            block += 0.8 * np.sin(2 * np.pi * 60 * t) * np.exp(-t / 0.05)
        beat = det.process(np.stack([block, block], axis=1).astype(np.float32), 1000.0 + 20 * k)
        if beat:
            hits.append(beat)
    # the very first kick has no average to stand out from yet; every later one is found
    assert [round(ms) for ms, _ in hits] == [1500, 2000, 2500, 3000, 3500]
    assert all(0.25 <= s <= 1.0 for _, s in hits)
    steady = npx.BeatDetector(RATE)
    tone = (0.5 * np.sin(2 * np.pi * 100 * np.arange(960 * 100) / RATE)).astype(np.float32)
    found = [steady.process(tone[i:i + 960, None], 20.0 * k) for k, i in enumerate(range(0, len(tone), 960))]
    assert sum(1 for f in found if f) <= 1
    silent = npx.BeatDetector(RATE)
    assert not any(silent.process(np.zeros((960, 2), np.float32), 20.0 * k) for k in range(50))


class FakeWatcher:
    available, reason = True, ""

    def __init__(self):
        self.track = None

    async def poll(self, clock_ms):
        if self.track is None:
            return None
        t = npx.Track(**self.track)
        t.at_ms = clock_ms if "at_ms" not in self.track else self.track["at_ms"]
        return t


def test_nowplaying_reaches_devices_and_panels_and_changes_are_broadcast():
    async def go():
        b = make()
        w = b.watcher = FakeWatcher()
        b.http = object()                         # the lookup below is replaced: no real HTTP session needed
        found = []

        async def lookup(session, title, artist, duration):
            found.append((title, artist, duration))
            return [(0, "one"), (2000, "two")]
        real, npx.find_lyrics = npx.find_lyrics, lookup
        try:
            dev, _ = await connect(b, "10.0.50.1", "FL")
            ctl, _ = await connect(b, "10.0.50.2", "CONTROL")
            first = dev.msgs("nowplaying")[-1]
            assert first["track"] is None and first["fx"]["lyrics"] and ctl.msgs("nowplaying")
            assert not await b.nowplaying_tick()                        # nothing playing, nothing changed
            w.track = dict(app="Apple", title="Song", artist="Band", playing=True, pos_ms=1000.0, duration_ms=200000.0)
            assert await b.nowplaying_tick()
            await asyncio.sleep(0.05)                                    # the lyrics lookup
            assert found == [("Song", "Band", 200.0)]
            last = dev.msgs("nowplaying")[-1]
            assert last["track"]["title"] == "Song" and last["lyrics"] == "found" and last["lines"] == [[0, "one"], [2000, "two"]]
            n = len(dev.msgs("nowplaying"))
            assert not await b.nowplaying_tick()                        # same song, on time: quiet
            w.track["pos_ms"] = 90000.0                                  # a seek
            assert await b.nowplaying_tick()
            w.track["playing"] = False
            assert await b.nowplaying_tick()
            assert len(dev.msgs("nowplaying")) == n + 2 and dev.msgs("nowplaying")[-1]["track"]["playing"] is False
            w.track = dict(w.track, title="Song")                       # back to the same song: from the cache
            w.track = None
            assert await b.nowplaying_tick() and dev.msgs("nowplaying")[-1]["track"] is None
            w.track = dict(app="Apple", title="Song", artist="Band", playing=True, pos_ms=0.0)
            await b.nowplaying_tick()
            assert len(found) == 1 and b.lyrics_status == "found"
        finally:
            npx.find_lyrics = real
    run(go())


def test_the_panel_sets_lyrics_and_light_and_bad_values_are_ignored():
    async def go():
        b = make()
        dev, _ = await connect(b, "10.0.51.1", "SL")
        ctl, _ = await connect(b, "10.0.51.2", "CONTROL")
        dev.say(type="fx", flash=False)                                  # only a control panel may
        await asyncio.sleep(0.02)
        assert b.fx["flash"] is True
        ctl.say(type="fx", flash=False, flash_level=7, bg="#A0B0C0", lyrics="no", style="disco")
        await asyncio.sleep(0.02)
        assert b.fx == {"lyrics": True, "flash": False, "flash_level": 1.0, "bg": "#a0b0c0", "online": True,
                        "lyrics_ms": 0}
        assert dev.msgs("nowplaying")[-1]["fx"]["bg"] == "#a0b0c0"
        ctl.say(type="fx", bg="red", flash_level=float("nan"))
        await asyncio.sleep(0.02)
        assert b.fx["bg"] == "#a0b0c0" and b.fx["flash_level"] == 1.0
        ctl.say(type="fx", bg="auto")
        await asyncio.sleep(0.02)
        assert b.fx["bg"] == "auto"
    run(go())


def test_lyrics_follow_the_measured_device_delay_and_the_hand_set_shift(tmp_path):
    async def go():
        b = make(settings_path=tmp_path / "s.json")
        w = b.watcher = FakeWatcher()
        b.fx["online"] = False
        ctl, _ = await connect(b, "10.0.53.2", "CONTROL")
        w.track = dict(app="Apple", title="Song", artist="Band", playing=True, pos_ms=1000.0, at_ms=50000.0)
        assert await b.nowplaying_tick()
        assert ctl.msgs("nowplaying")[-1]["track"]["at_ms"] == 50000.0          # nothing measured, nothing set
        b.settings.av_extra_ms = 120.0                                          # devices sound 120 ms late
        ctl.say(type="fx", lyrics_ms=-333)                                     # lyrics 330 ms earlier
        await asyncio.sleep(0.02)
        last = ctl.msgs("nowplaying")[-1]
        assert last["fx"]["lyrics_ms"] == -330 and last["track"]["at_ms"] == 50000.0 + 120 - 330
        ctl.say(type="fx", lyrics_ms=99999)
        await asyncio.sleep(0.02)
        assert b.fx["lyrics_ms"] == srv.LYRICS_OFFSET_LIMIT
        for bad in (True, "500", float("nan")):
            ctl.say(type="fx", lyrics_ms=bad)
            await asyncio.sleep(0.02)
            assert b.fx["lyrics_ms"] == srv.LYRICS_OFFSET_LIMIT
        b.flush_save_now()
        b.settings.save()
        again = make(settings_path=tmp_path / "s.json")                          # kept across restarts
        assert again.fx["lyrics_ms"] == srv.LYRICS_OFFSET_LIMIT
    run(go())


def test_beats_go_out_on_the_packet_timeline_only_while_flash_is_on():
    async def go():
        b = make()
        dev, _ = await connect(b, "10.0.52.1", "FL")
        t = np.arange(960) / RATE
        kick = (0.8 * np.sin(2 * np.pi * 60 * t) * np.exp(-t / 0.05)).astype(np.float32)
        quiet = np.zeros(960, np.float32) + 1e-4
        for k in range(30):
            mono = kick if k in (10, 25) else quiet
            await asyncio.to_thread(b.push_samples, np.stack([mono, mono], axis=1), 5000.0 + 20 * k)
        await asyncio.sleep(0.05)
        beats = dev.msgs("beat")
        assert [m["ms"] for m in beats] == [5200.0, 5500.0] and all(0 < m["s"] <= 1 for m in beats)
        b.settings.av_extra_ms = 80.0                                           # devices sound 80 ms late
        for k in range(60, 80):
            mono = kick if k == 70 else quiet
            await asyncio.to_thread(b.push_samples, np.stack([mono, mono], axis=1), 5000.0 + 20 * k)
        await asyncio.sleep(0.05)
        assert dev.msgs("beat")[-1]["ms"] == 5000.0 + 20 * 70 + 80
        assert len(dev.msgs("beat")) == 3
        b.fx["flash"] = False
        for k in range(30, 60):
            mono = kick if k == 45 else quiet
            await asyncio.to_thread(b.push_samples, np.stack([mono, mono], axis=1), 5000.0 + 20 * k)
        await asyncio.sleep(0.05)
        assert len(dev.msgs("beat")) == 3
    run(go())


def test_cover_art_is_served_and_missing_art_is_404():
    async def go():
        b = make()
        try:
            await b.nowplaying_art(None)
            raise AssertionError("expected 404")
        except srv.web.HTTPNotFound:
            pass
        b.track = npx.Track(title="x", art=b"\xff\xd8\xff", art_type="image/jpeg", art_key="abc")
        resp = await b.nowplaying_art(None)
        assert resp.body == b"\xff\xd8\xff"
        assert resp.headers["Access-Control-Allow-Origin"] == "*"     # the desktop client reads its pixels
        assert b.nowplaying_payload()["track"]["art"] == "/nowplaying/art?k=abc"
    run(go())


class _Req:
    def __init__(self, **query):
        self.query = query


def test_the_apps_read_the_song_and_the_cover_at_their_own_addresses():
    async def go():
        b = make()
        info = (await b.nowplaying_info(None)).data
        assert info == {"available": True, "playing": False, "title": "", "artist": "", "album": "", "app": "",
                        "art": None}
        b.track = npx.Track(app="Music.exe", title="Song A", artist="Singer", album="Album", playing=True,
                            art=b"\xff\xd8a", art_type="image/jpeg", art_key="t1")
        resp = await b.nowplaying_info(None)
        assert resp.data == {"available": True, "playing": True, "title": "Song A", "artist": "Singer",
                             "album": "Album", "app": "Music.exe", "art": "t1"}
        assert resp.headers["Cache-Control"] == "no-store"
        # the apps ask the bare address, whose cover changes with the song: never cached; the page's keyed one is
        bare = await b.nowplaying_art(_Req())
        assert bare.body == b"\xff\xd8a" and bare.headers["Cache-Control"] == "no-store" and bare.headers["ETag"] == '"t1"'
        assert (await b.nowplaying_art(_Req(k="t1"))).headers["Cache-Control"] == "max-age=3600"
        assert (await b.nowplaying_art(_Req(k="old"))).headers["Cache-Control"] == "no-store"
        b.watcher.available, b.watcher.reason = False, "winrt: missing"
        assert (await b.nowplaying_info(None)).data == {"available": False, "error": "winrt: missing"}
    run(go())
