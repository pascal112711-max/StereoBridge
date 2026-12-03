"""Now playing: what the PC's music app is playing, its synced lyrics, and the beats of the sound.

- MediaWatcher reads Windows' media session (the "now playing" overlay of the volume flyout: Apple Music,
  Spotify, QQ Music, browsers, ...): title, artist, playback position and the cover art.
- fetch_lyrics looks the song up on LRCLIB (https://lrclib.net, free, no account) for time-stamped lyrics.
- BeatDetector finds the strong beats in the captured sound, for the devices' flash effect.

Times are on the bridge's audio clock (milliseconds), the same timeline as the audio packets' timestamps,
so each device can show a lyric line or a flash exactly when its own speaker plays that moment.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import re
import sys
from dataclasses import dataclass, field

import numpy as np

LRCLIB = "https://lrclib.net/api"
USER_AGENT = "StereoBridge (https://lrclib.net client)"


# ---------------------------------------------------------------------------------------------- lyrics
_TAG = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(text: str) -> list[tuple[int, str]]:
    """LRC -> [(ms, line)] sorted by time.  A line may carry several time tags; metadata tags ([ar:...]) and
    word-level tags are skipped.  Empty lines are kept: they clear the screen in instrumental breaks."""
    out: list[tuple[int, str]] = []
    for raw in (text or "").splitlines():
        stamps = []
        pos = 0
        while (m := _TAG.match(raw, pos)) is not None:
            frac = m.group(3) or "0"
            ms = int(m.group(1)) * 60000 + int(m.group(2)) * 1000 + int(frac.ljust(3, "0")[:3])
            stamps.append(ms)
            pos = m.end()
        if not stamps:
            continue
        words = re.sub(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>", "", raw[pos:]).strip()
        out.extend((ms, words) for ms in stamps)
    out.sort(key=lambda x: x[0])
    return out


def split_artist(artist: str, album: str) -> tuple[str, str]:
    """Apple Music for Windows reports "Artist — Album" as the artist: split it."""
    for sep in (" — ", " – "):
        if sep in artist and not album:
            a, b = artist.split(sep, 1)
            return a.strip(), b.strip()
    return artist.strip(), album.strip()


def _clean_title(title: str) -> str:
    """Drop "(feat. ...)", "- Remastered 2011" and the like, which lyric databases rarely carry."""
    t = re.sub(r"\s*[\(\[](feat\.?|ft\.?|with|remaster|live|explicit)[^\)\]]*[\)\]]", "", title, flags=re.I)
    t = re.sub(r"\s+-\s+(.*remaster.*|live.*|mono|stereo)$", "", t, flags=re.I)
    return t.strip() or title


async def fetch_lyrics(session, title: str, artist: str, duration_s: float | None) -> list[tuple[int, str]] | None:
    """Synced lyrics from LRCLIB, or None.  `session` is an aiohttp.ClientSession."""
    import aiohttp
    names = [title] + ([_clean_title(title)] if _clean_title(title) != title else [])
    for name in names:
        q = {"track_name": name, "artist_name": artist}
        if duration_s:
            q["duration"] = str(int(round(duration_s)))
        try:
            async with session.get(f"{LRCLIB}/get", params=q) as r:
                if r.status == 200:
                    d = await r.json(content_type=None)
                    if d.get("syncedLyrics"):
                        return parse_lrc(d["syncedLyrics"])
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            pass
    async def search(params: dict) -> list:
        try:
            async with session.get(f"{LRCLIB}/search", params=params) as r:
                if r.status != 200:
                    return []
                found = await r.json(content_type=None)
                return found if isinstance(found, list) else []
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return []

    for d in await search({"q": f"{artist} {names[-1]}"}):
        if not d.get("syncedLyrics"):
            continue
        if duration_s and d.get("duration") and abs(float(d["duration"]) - duration_s) > 4:
            continue
        return parse_lrc(d["syncedLyrics"])
    # The player may give the artist in another language than the lyrics site (Apple Music: "Seven combination",
    # LRCLIB: 七朵组合).  Then the title alone, but only a version of the same length: the closest within 3 s.
    if not duration_s:
        return None
    best = None
    for d in await search({"track_name": names[-1]}):
        if not d.get("syncedLyrics") or not d.get("duration"):
            continue
        off = abs(float(d["duration"]) - duration_s)
        if off <= 3 and (best is None or off < best[0]):
            best = (off, d["syncedLyrics"])
    return parse_lrc(best[1]) if best else None


# ---------------------------------------------------------------------------------------------- media session
@dataclass
class Track:
    app: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    playing: bool = False
    rate: float = 1.0
    pos_ms: float = 0.0            # playback position ...
    at_ms: float = 0.0             # ... at this moment of the audio clock (ms)
    duration_ms: float | None = None
    art: bytes | None = None
    art_type: str = "image/jpeg"
    art_key: str = ""

    @property
    def key(self) -> str:
        return f"{self.app}\n{self.title}\n{self.artist}"

    def position(self, clock_ms: float) -> float:
        return self.pos_ms + ((clock_ms - self.at_ms) * self.rate if self.playing else 0.0)


@dataclass
class MediaWatcher:
    """Polls Windows' media session.  available=False (with `reason`) when it cannot be read."""
    available: bool = True
    reason: str = ""
    _mgr: object = None
    _art_cache: dict = field(default_factory=dict)

    async def _manager(self):
        if self._mgr is None:
            if sys.platform != "win32":
                self.available, self.reason = False, "not Windows"
                return None
            try:
                from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
            except ImportError as exc:                       # the winrt packages are missing
                self.available, self.reason = False, f"winrt: {exc}"
                return None
            self._mgr = await M.request_async()
        return self._mgr

    async def poll(self, clock_ms: float) -> Track | None:
        """The session that is playing (or Windows' current one), None when nothing is there."""
        mgr = await self._manager()
        if mgr is None:
            return None
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as St
        sessions = list(mgr.get_sessions())
        cur = mgr.get_current_session()
        playing = [s for s in sessions if s.get_playback_info().playback_status == St.PLAYING]
        # Windows' "current" session may be a paused one while another app plays: prefer what plays.
        cur_id = cur.source_app_user_model_id if cur is not None else None
        sess = next((s for s in playing if s.source_app_user_model_id == cur_id), playing[0] if playing else cur)
        if sess is None:
            return None
        props = await sess.try_get_media_properties_async()
        info = sess.get_playback_info()
        tl = sess.get_timeline_properties()
        artist, album = split_artist(props.artist or "", props.album_title or "")
        t = Track(app=sess.source_app_user_model_id or "", title=props.title or "", artist=artist, album=album,
                  playing=info.playback_status == St.PLAYING,
                  rate=float(info.playback_rate or 1.0) if info.playback_rate else 1.0)
        end = tl.end_time.total_seconds() if tl.end_time else 0.0
        t.duration_ms = end * 1000.0 if end > 0 else None
        # The position was reported at last_updated_time: carry it to the audio clock.
        age = 0.0
        if tl.last_updated_time:
            age = (dt.datetime.now(dt.timezone.utc) - tl.last_updated_time).total_seconds()
            age = max(0.0, min(age, 3600.0))
        t.pos_ms = tl.position.total_seconds() * 1000.0 if tl.position else 0.0
        t.at_ms = clock_ms - age * 1000.0
        if props.thumbnail is not None:
            key = t.key
            if key not in self._art_cache:
                self._art_cache.clear()
                self._art_cache[key] = await self._read_art(props.thumbnail)
            t.art, t.art_type = self._art_cache[key]
            if t.art:
                t.art_key = hashlib.sha1(t.art).hexdigest()[:12]
        return t

    @staticmethod
    async def _read_art(ref) -> tuple[bytes | None, str]:
        try:
            from winrt.windows.storage.streams import Buffer, InputStreamOptions
            stream = await ref.open_read_async()
            size = int(stream.size)
            if not 0 < size <= 8_000_000:
                return None, ""
            buf = Buffer(size)
            await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
            ctype = (stream.content_type or "image/jpeg").split(",")[0].strip()
            return bytes(buf), ctype
        except Exception:                                    # noqa: BLE001 - a missing cover is no error
            return None, ""


# ---------------------------------------------------------------------------------------------- beats
class BeatDetector:
    """Strong beats (kick drums, hits) in the captured sound: block energy, weighted to the bass, against its
    running average.  Runs on the capture thread, one FFT of a 20 ms block."""

    MIN_GAP_MS = 230.0             # at most ~4 flashes per second
    RATIO = 1.45                   # a beat is this much louder than the recent average ...
    FLOOR = 2e-7                   # ... and not near silence (about a 0.002 bass amplitude)

    def __init__(self, rate: int) -> None:
        self.rate = rate
        self.avg: float | None = None
        self.prev = 0.0
        self.last_ms = -1e9
        self._win: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}

    def _bands(self, n: int):
        if n not in self._win:
            f = np.fft.rfftfreq(n, 1.0 / self.rate)
            self._win[n] = (np.hanning(n).astype(np.float32), (f >= 40) & (f <= 160), (f > 160) & (f <= 4000))
        return self._win[n]

    def process(self, frames: np.ndarray, first_ms: float) -> tuple[float, float] | None:
        """frames: (n, channels).  Returns (ms, strength 0..1) of a beat in this block, or None."""
        n = len(frames)
        if n < 256:
            return None
        mono = frames.mean(axis=1) if frames.ndim == 2 else frames
        win, bass, rest = self._bands(n)
        spec = np.abs(np.fft.rfft(mono * win)) / n
        e = float((spec[bass] ** 2).sum() + 0.3 * (spec[rest] ** 2).sum())
        avg = self.avg if self.avg is not None else e
        rise = e - self.prev
        self.prev = e
        self.avg = 0.96 * avg + 0.04 * e                     # ~0.5 s memory at 20 ms blocks
        if (e > self.FLOOR and e > avg * self.RATIO and rise > 0.25 * avg
                and first_ms - self.last_ms >= self.MIN_GAP_MS):
            self.last_ms = first_ms
            strength = max(0.25, min(1.0, (e / max(avg, 1e-12) - 1.0) / 2.0))
            return first_ms, round(strength, 2)
        return None
