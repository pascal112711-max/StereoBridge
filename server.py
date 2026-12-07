"""StereoBridge 4.0: Windows system audio -> FL/FR phones + SL/SR rear tablet.

Run with:  python server.py                real system audio (WASAPI loopback)
Test:      python server.py --demo         stereo test tones (L=440 Hz, R=660 Hz) - rear stays silent
           python server.py --demo4        four independent tones: FL 440, FR 660, SL 880, SR 1320 Hz
           python server.py --probe        list audio devices and how many channels Windows exposes
           python server.py --play-test    play a per-channel test through the Windows default output

Receiver roles (chosen on each device's web page, or assigned from the control panel): FL, FR, SL, SR,
FRONT (= FL+FR stereo pair on one device), REAR (= SL+SR stereo pair on one device, e.g. a tablet),
FC (front centre), LFE (subwoofer) and CONTROL (the control panel).  Old clients that send "L"/"R" still work.

Language: every message for people exists in Chinese and English.  The web page picks its own language;
the console follows --lang, the STEREOBRIDGE_LANG environment variable, or the Windows display language.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import locale
import math
import os
import queue
import re
import socket
import struct
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from aiohttp import WSMsgType, web

import nowplaying as npx
import local_out
import player_sync
import qr
import surround as sr
from surround import ALL_INDEX, ALL_ROLES, ROLE_INDEX, ROLES

APP_VERSION = "4.4.1"           # keep in sync with APP_VERSION in web/index.html
RATE = sr.RATE
CHUNK = 960                     # 20 ms at 48 kHz
FROZEN = bool(getattr(sys, "frozen", False))              # running as the packaged StereoBridge.exe
# Bundled, read-only resources (web page) vs. files that must survive restarts (settings):
# a one-file executable unpacks itself to a temporary folder that is deleted on exit, so the
# persistent files live next to the .exe instead.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).parent
WEB_DIR = RESOURCE_DIR / "web"
SETTINGS_FILE = APP_DIR / "stereobridge-settings.json"
SETTINGS_VERSION = 2            # v2: devices compensate their own output latency (see web/index.html)

# ---------------------------------------------------------------------------- console language
CONSOLE_LANG = "zh"             # "zh" | "en"; main() sets it from --lang / STEREOBRIDGE_LANG / Windows


def detect_lang() -> str:
    """Chinese when the Windows display language (or the locale elsewhere) is Chinese, else English."""
    env = os.environ.get("STEREOBRIDGE_LANG", "").strip().lower()
    if env in ("zh", "en"):
        return env
    if sys.platform == "win32":
        try:
            import ctypes
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "zh" if (lang_id & 0x3FF) == 0x04 else "en"          # LANG_CHINESE = 0x04
        except Exception:                                               # noqa: BLE001
            pass
    try:
        name = locale.getlocale()[0] or ""
    except ValueError:
        name = ""
    name = name or os.environ.get("LANG", "")
    return "zh" if name.lower().startswith(("zh", "chinese")) else "en"


def T(zh: str, en: str) -> str:
    """Console text in the console language."""
    return en if CONSOLE_LANG == "en" else zh


def launch_main() -> str:
    """Launcher the console hints refer to: the release zip ships .cmd files, the source tree has scripts."""
    if FROZEN:
        return T("启动.cmd", "Start.cmd")
    return "启动-Windows.bat"


def launch_demo4() -> str:
    if FROZEN:
        return T("测试环绕声.cmd", "StereoBridge.exe --demo4")
    return "测试环绕声-Windows.ps1"

_HIRES_TIMER = False

# The clock behind everything the devices' timing depends on: block pacing, packet timestamps, clock-sync
# replies, calibration.  Not time.monotonic(): before Python 3.13 that is GetTickCount64() on Windows, which
# only advances every 15.6 ms - a 20 ms block then left up to 15 ms late and every sync reply was up to
# 15 ms stale.  perf_counter() is the sub-microsecond QueryPerformanceCounter on every Python version.
audio_clock = time.perf_counter


def enable_high_res_timer() -> None:
    """Windows rounds every sleep/Event.wait to the 15.6 ms system tick by default, which made the
    20 ms audio pacing jitter by up to a tick (packets arrived in bursts).  1 ms resolution is what
    every real-time audio application on Windows requests; it is process-wide and released at exit."""
    global _HIRES_TIMER
    if _HIRES_TIMER or sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.WinDLL("winmm").timeBeginPeriod(1)
        _HIRES_TIMER = True
    except Exception:                                   # noqa: BLE001 - best effort
        pass


def boost_audio_thread() -> None:
    """Best effort, Windows only: put the calling thread in the multimedia class scheduler's "Pro Audio"
    task (what DAWs and media players use), so a busy PC (games, browsers, builds) does not starve the
    loopback capture.  A late capture is a hole in the sound of every device: the crackle people hear."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        task = wintypes.DWORD(0)
        handle = ctypes.WinDLL("avrt").AvSetMmThreadCharacteristicsW("Pro Audio", ctypes.byref(task))
        if not handle:
            k32 = ctypes.windll.kernel32
            k32.SetThreadPriority(k32.GetCurrentThread(), 2)          # THREAD_PRIORITY_HIGHEST
    except Exception:                                   # noqa: BLE001 - best effort
        pass


def boost_process() -> None:
    """Above-normal priority for the whole service (still below real-time): the websocket fan-out and the
    capture both keep their 20 ms rhythm when the PC is busy."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00008000)    # ABOVE_NORMAL_PRIORITY_CLASS
    except Exception:                                   # noqa: BLE001 - best effort
        pass


def _dumps(obj) -> str:
    """Compact JSON for the websocket (Chinese stays UTF-8 instead of 6-byte \\u escapes)."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# Per-client send queue: 50 packets x 20 ms = 1 s of audio. The old 8 packets
# (160 ms) were shorter than the phone's 450 ms buffer, so any Wi-Fi hiccup
# longer than 160 ms dropped audio even though the phone had room to absorb it.
QUEUE_PACKETS = 50
# After a Wi-Fi stall the backlog of contiguous 20 ms packets is sent as one message (fewer frames,
# fewer wake-ups on the phone).  The web page already accepts any whole number of frames per packet.
MAX_COALESCE = 10

# Automatic buffer: raised after repeated underruns (+BUFFER_STEP_MS) or straight to what the slowest device's
# output latency needs - and never lowered automatically.  Every change of the buffer changes how far a media
# player must advance its audio (A/V sync); lowering it in steps, to save a little latency, kept moving that
# figure (and the devices against each other).  The latency is answered by advancing the player's audio
# instead (player_sync.py); a smaller buffer can still be chosen by hand.
LATENCY_MARGIN_MS = 120        # on top of a device's own output latency: network jitter, the PC's packet pacing
STUCK_S = 10                   # a device that has not played for this long does not steer the shared buffer
BUFFER_STEP_MS = 50
SAVE_DELAY_S = 0.8              # settings are written at most this often (slider drags send ~12 msg/s)

DELAY_MIN, DELAY_MAX = 220, 1200       # shared playback buffer, ms (same for every device)
TRIM_LIMIT = 300                       # per-channel compensation, +/- ms
METRO_BPM = 60                         # metronome: default tempo
METRO_MIN, METRO_MAX = 30, 240         # metronome: tempo range (beats per minute)
GAIN_MAX = 1.5
VALID_ROLES = ("FL", "FR", "FRONT", "FC", "LFE", "SL", "SR", "REAR", "CONTROL")
PAIRS = {"FRONT": ("FL", "FR"), "REAR": ("SL", "SR")}     # one device playing two channels as a stereo pair
DEVICE_KINDS = ("phone", "tablet", "desktop")
# Capture -> pacer elastic buffer (surround.ElasticBuffer).  Audio Windows has delivered waits this long in
# front of the pacer: enough to ride out the 10 ms packets and a few ms of scheduling jitter without waiting.
ELASTIC_TARGET_S = 0.03
# A late Windows packet is waited for up to this long past the block's deadline.  Waiting costs nothing
# audible: the block keeps its deadline timestamp and every device has >= 220 ms of buffer.  Inserting
# silence instead (the old 12 ms limit) put a 20 ms hole - a "tick" - into every device's sound.
LATE_WAIT_S = 0.05             # (> SoundCard's 40 ms before it fills a silent Windows with zeros)
STALL_S = 0.1                  # the pacer itself was this late: skip ahead instead of bursting to catch up
READER_REST_S = 0.008          # longest rest of the loopback reader after a packet that it had to wait for
# Glitches reported by a device in its first seconds (clock sync still converging) or right after the PC's
# own stream was interrupted (default device changed, capture reopened) say nothing about the network: they
# must not raise the shared buffer - and with it the latency - of every device.
JOIN_GRACE_S = 8.0
STREAM_GRACE_S = 5.0
REOPEN_WAIT_S = 0.3            # after the default device changed: silence for this long, then reopen
# A/V sync.  The PC's screen shows a frame at the moment its sound reaches Windows; the devices play that
# sound (shared buffer + channel offset + capture time) later.  Video players can play their audio that much
# earlier (VLC: J key, 50 ms per press), which puts picture and sound back together.
MIC_INPUT_MS = 10.0            # typical Windows shared-mode microphone latency, part of every calibration reading
AV_EXTRA_LIMIT = 500.0         # a calibration result beyond this is not believed
LYRICS_OFFSET_LIMIT = 2000     # ms: how far the lyrics may be moved by hand, either way
DIAG_KEYS = ("sr", "buf", "under", "fx", "ver", "ceil", "mode", "eng", "ts", "fb", "tsage", "tslag", "clk")
ROLE_ALIASES = {"L": "FL", "R": "FR"}  # protocol v1 clients (two-phone stereo)


def _num(v, lo: float, hi: float):
    """Clamp an untrusted JSON number; None when it is not a finite number."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return max(lo, min(hi, float(v)))


class Settings:
    """Everything the control panel can change; persisted so it survives restarts."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.delay_ms = 450
        self.delay_base = 450          # the buffer the user chose; every start begins from it
        self.auto_buffer = True
        self.gain = {r: 1.0 for r in ALL_ROLES}
        self.mute = {r: False for r in ALL_ROLES}
        self.trim = {r: 0 for r in ALL_ROLES}
        self.master = 1.0              # master volume: multiplies every channel, keeps their balance
        self.master_mute = False
        self.bass_redirect = True      # subwoofer also plays the main channels' bass below 120 Hz
        self.local_fc = False          # the PC itself plays the centre channel on one of its sound cards
        self.local_fc_device = ""      # ... on this one ("" = a real sound card that is not being captured)
        self.player_sync = True        # keep VLC's / mpv's audio advanced by the A/V figure (player_sync.py)
        self.vlc_port = player_sync.VLC_PORT
        self.vlc_password = ""         # VLC's web interface password (never sent to the control panels)
        self.mpv_pipe = player_sync.MPV_PIPE
        # Measured by the microphone calibration: how much later than their nominal moment (shared buffer +
        # channel offset) the devices really sound, on average.  None until a calibration has run.  Only the
        # server sets it (see run_calibration); it is not a setting the panel can send.
        self.av_extra_ms: float | None = None
        # Lyrics moved by hand (ms, + = later): for a lyrics file timed against another release of the song.
        self.lyrics_offset_ms = 0
        self.loaded_version: int | None = None     # None = no settings file was found
        self.load()

    def to_dict(self) -> dict:
        return {"version": SETTINGS_VERSION, "delay_ms": self.delay_ms, "delay_base_ms": self.delay_base,
                "auto_buffer": self.auto_buffer,
                "gain": dict(self.gain), "mute": dict(self.mute), "trim": dict(self.trim),
                "master": self.master, "master_mute": self.master_mute, "bass_redirect": self.bass_redirect,
                "av_extra_ms": self.av_extra_ms, "local_fc": self.local_fc, "local_fc_device": self.local_fc_device,
                "player_sync": self.player_sync, "vlc_port": self.vlc_port, "vlc_password": self.vlc_password,
                "mpv_pipe": self.mpv_pipe, "lyrics_offset_ms": self.lyrics_offset_ms}

    def load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            v = data.get("version", 1)
            self.loaded_version = v if isinstance(v, int) else 1
            self.apply(data)
            extra = _num(data.get("av_extra_ms"), -AV_EXTRA_LIMIT, AV_EXTRA_LIMIT)
            if extra is not None:
                self.av_extra_ms = round(extra, 1)
            lo = _num(data.get("lyrics_offset_ms"), -LYRICS_OFFSET_LIMIT, LYRICS_OFFSET_LIMIT)
            if lo is not None:
                self.lyrics_offset_ms = int(round(lo / 10) * 10)

    def save(self) -> None:
        self.write(self.to_dict())

    def write(self, data: dict) -> None:
        """Atomic write (temp file + rename): a crash or power cut mid-write can no longer leave a
        truncated JSON file behind (which used to reset every setting on the next start)."""
        if not self.path:
            return
        text = json.dumps(data, ensure_ascii=False, indent=2)
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            tmp.write_text(text, "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            try:                                        # e.g. a sync client briefly locks the file
                self.path.write_text(text, "utf-8")
            except OSError:
                pass

    def apply(self, obj: dict) -> set[str]:
        """Apply an untrusted update. Returns the changed groups: delay, auto, gain, mute, trim, bass."""
        changed: set[str] = set()
        d = _num(obj.get("delay", obj.get("delay_ms")), DELAY_MIN, DELAY_MAX)
        if d is not None:
            d = int(round(d))
            if d != self.delay_ms:
                self.delay_ms = d
                changed.add("delay")
            self.delay_base = d                         # a value set by hand is the new target
        b = _num(obj.get("delay_base_ms"), DELAY_MIN, DELAY_MAX)
        if b is not None:
            self.delay_base = int(round(b))
        a = obj.get("auto", obj.get("auto_buffer"))
        if isinstance(a, bool) and a != self.auto_buffer:
            self.auto_buffer = a
            changed.add("auto")
        gains = obj.get("gain")
        if isinstance(gains, dict):
            for ch, v in gains.items():
                n = _num(v, 0.0, GAIN_MAX)
                if ch in self.gain and n is not None and round(n, 3) != self.gain[ch]:
                    self.gain[ch] = round(n, 3)
                    changed.add("gain")
        m = _num(obj.get("master"), 0.0, GAIN_MAX)
        if m is not None and round(m, 3) != self.master:
            self.master = round(m, 3)
            changed.add("gain")
        mm = obj.get("master_mute")
        if isinstance(mm, bool) and mm != self.master_mute:
            self.master_mute = mm
            changed.add("mute")
        bass = obj.get("bass", obj.get("bass_redirect"))
        if isinstance(bass, bool) and bass != self.bass_redirect:
            self.bass_redirect = bass
            changed.add("bass")
        lf = obj.get("local_fc")
        if isinstance(lf, bool) and lf != self.local_fc:
            self.local_fc = lf
            changed.add("local")
        dev = obj.get("local_fc_device")
        if isinstance(dev, str) and len(dev) <= 200 and dev != self.local_fc_device:
            self.local_fc_device = dev
            changed.add("local")
        ps = obj.get("player_sync")
        if isinstance(ps, bool) and ps != self.player_sync:
            self.player_sync = ps
            changed.add("players")
        port = _num(obj.get("vlc_port"), 1, 65535)
        if port is not None and int(port) != self.vlc_port:
            self.vlc_port = int(port)
            changed.add("players")
        pw = obj.get("vlc_password")
        if isinstance(pw, str) and len(pw) <= 200 and pw != self.vlc_password:
            self.vlc_password = pw
            changed.add("players")
        pipe = obj.get("mpv_pipe")
        if isinstance(pipe, str) and 0 < len(pipe) <= 200 and pipe.startswith(player_sync.MPV_PIPE[:9]) and pipe != self.mpv_pipe:
            self.mpv_pipe = pipe
            changed.add("players")
        trims = obj.get("trim")
        if isinstance(trims, dict):
            for ch, v in trims.items():
                n = _num(v, -TRIM_LIMIT, TRIM_LIMIT)
                if ch in self.trim and n is not None and int(round(n)) != self.trim[ch]:
                    self.trim[ch] = int(round(n))
                    changed.add("trim")
        mutes = obj.get("mute")
        if isinstance(mutes, dict):
            for ch, v in mutes.items():
                if ch in self.mute and isinstance(v, bool) and v != self.mute[ch]:
                    self.mute[ch] = v
                    changed.add("mute")
        return changed


@dataclass(eq=False)
class Peer:
    ws: web.WebSocketResponse
    role: str
    outgoing: asyncio.Queue
    ident: int = 0
    ip: str = ""
    label: str = ""
    sending: asyncio.Task | None = None
    dropped: int = 0
    glitches: int = 0
    rtt: float | None = None
    ahead: float | None = None
    latency: float | None = None       # device's own audio output latency (ms), reported by the page
    state: str = ""                    # status label in the page's own language (for people)
    code: str = ""                     # language-independent status: playing, buffering, waiting, ...
    kind: str = ""                     # phone | tablet | desktop (from the page's user agent), for the room view
    swap: bool | None = None           # stereo-pair devices: left/right swapped on the device
    diag: dict | None = None           # the page's audio output: sample rate, buffer, underruns, effects level
    last_stats: float = 0.0
    last_playing: float = 0.0          # last stats report in which the device was playing (it reports `ahead`)
    joined: float = field(default_factory=time.monotonic)

    @property
    def is_control(self) -> bool:
        return self.role == "CONTROL"

    @property
    def channels(self) -> int:
        return 2 if self.role in PAIRS else 1


@dataclass
class Injection:
    """A short signal mixed into one routed channel (test tones, calibration clicks)."""
    col: int
    start: int            # absolute frame index
    samples: np.ndarray

    @property
    def end(self) -> int:
        return self.start + len(self.samples)


def _clean_label(text) -> str:
    return "".join(c for c in str(text or "") if c.isprintable())[:40]


def _channel_set(role: str) -> set[str]:
    if role in PAIRS:
        return set(PAIRS[role])
    return {role} if role in ALL_ROLES else set()


def join_qr(urls: list[str]) -> list[dict]:
    """[{url, rows}] for the control panel's "scan to join" card; rows are '0'/'1' strings."""
    out = []
    for url in urls:
        try:
            out.append({"url": url, "rows": qr.encode(url).rows()})
        except ValueError:
            out.append({"url": url, "rows": []})
    return out


class StereoBridge:
    def __init__(self, demo: bool, demo_kind: str = "stereo",
                 settings_path: Path | None = None, renderer: sr.SpatialRenderer | None = None,
                 join_urls: list[str] | None = None, join_source=None):
        self.demo = demo
        self.demo_kind = demo_kind
        self.settings = Settings(settings_path)
        self.renderer = renderer or sr.ChannelBedRenderer()
        self.source = sr.SourceInfo(0, "pending", False, "正在初始化音频捕获…", "Starting audio capture…")
        self.clients: set[Peer] = set()        # audio receivers (FL/FR/SL/SR/REAR/FC/LFE)
        self.controllers: set[Peer] = set()    # control panels
        self.stop_flag = threading.Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.capture_thread: threading.Thread | None = None
        self.tasks: list[asyncio.Task] = []
        self.error: str | None = None
        self.frames_sent = 0
        self.frame_cursor = 0
        self.next_id = 1
        self.clock = sr.ClockMap()
        self.timeline_end: float | None = None     # audio_clock() time of the next frame (frame_cursor) to send
        self.stream_down = False                   # the capture is being reopened: devices get no audio
        self.glitch_quiet_until = 0.0              # time.monotonic(): device glitches before this are ignored
        self.capture_lag_ms = 0.0                  # Windows played it -> its block is sent (0 for the demo tones)
        self.inj_lock = threading.Lock()
        self.injections: list[Injection] = []
        self.levels = np.zeros(len(ALL_ROLES), dtype=np.float64)
        self.fc_active = False         # a dedicated front-centre device is connected
        self.lfe_active = False        # a subwoofer device is connected
        self.listening: frozenset[str] = frozenset()     # roles with a device: only their packets are built
        self.sub_filter = sr.LowPass()  # 120 Hz Linkwitz-Riley low-pass for the subwoofer feed
        self.gain_vec = np.ones(len(ALL_ROLES), dtype=np.float32)
        self.refresh_gain_vec()
        # click / distortion protection on the routed 6-column stream (capture thread only)
        self.gain_ramp = sr.GainRamp(len(ALL_ROLES))
        self.limiter = sr.Limiter(len(ALL_ROLES))
        self.declicker = sr.Declicker(len(ALL_ROLES))
        self.glitch_events: deque[tuple[float, int]] = deque()
        self.last_raise = 0.0
        self.last_glitch_at = 0.0
        self.auto_raises = 0
        self.auto_note = ""
        self.auto_note_en = ""
        self.cal: dict = {"status": "idle", "message": "", "message_en": "", "detail": None}
        if self.settings.loaded_version == 1 and any(self.settings.trim.values()):
            self.cal["message"] = ("已升级：新版会自动补偿每台设备自身的音频输出延迟（包括蓝牙耳机/音箱）。"
                                   "原有的声道补偿是按旧版测得的，建议重新运行一次「自动校准」。")
            self.cal["message_en"] = ("Upgraded: devices now compensate their own audio output latency "
                                      "(including Bluetooth headphones/speakers). The saved channel compensation "
                                      "was measured by the old version - please run Auto calibrate once more.")
        s = self.settings
        if s.auto_buffer and s.delay_ms > s.delay_base:
            # Automatic raises answered the network of an earlier session.  They used to be saved and kept,
            # so the shared buffer (= the delay of every device) only ever grew from one start to the next.
            s.delay_ms = s.delay_base
        self.calibrating = False
        # Metronome: the same beat at the same frame on every channel, for fine-tuning the offsets by ear.
        # Set on the event loop, read by the capture thread (plain attribute reads).
        self.metro_on = False
        self.metro_bpm = METRO_BPM
        self.metro_anchor: int | None = None     # frame of beat 0; None: start at the next block
        self.metro_click = sr.metronome_click()
        self.metro_thump = sr.metronome_thump()
        # Lyrics and light on the devices: the song the PC plays (Windows' media session), its synced lyrics,
        # and the beats of the captured sound.  fx is changed from the control panel.
        self.watcher = npx.MediaWatcher()
        self.track: npx.Track | None = None
        self.lyrics: list[tuple[int, str]] | None = None
        self.lyrics_status = "none"            # none | loading | found | missing | off
        self.lyrics_cache: dict[str, list[tuple[int, str]] | None] = {}
        self.http: object = None               # aiohttp.ClientSession for the lyrics lookups (made on first use)
        self.beat_detector = npx.BeatDetector(RATE)
        self.fx = {"lyrics": True, "flash": True, "flash_level": 0.6, "bg": "auto", "online": True,
                   "lyrics_ms": self.settings.lyrics_offset_ms}
        self.join = join_qr(join_urls or [])
        self.join_source = join_source           # () -> [url]: checked again while running (join_loop)
        self.https_port = 0                        # the page is also served over https on this port (0: not)
        self.started_at = time.monotonic()
        self._save_handle: asyncio.TimerHandle | None = None
        self.capture_name: str | None = None       # the device being captured (never played on: echo)
        self.local = local_out.LocalCenter(self.local_frame, lambda: self.capture_name, self.local_changed)
        self.local.configure(self.settings.local_fc, self.settings.local_fc_device)
        self.av_ms: float | None = None            # the A/V figure, refreshed on the event loop for the player thread
        self.players = player_sync.PlayerSync(lambda: self.av_ms, self.player_config)

    # ------------------------------------------------------------------ audio pipeline (capture thread)
    def refresh_gain_vec(self) -> None:
        s = self.settings
        master = 0.0 if s.master_mute else s.master
        self.gain_vec = np.array([0.0 if s.mute[r] else s.gain[r] * master for r in ALL_ROLES], dtype=np.float32)

    def set_source(self, channels: int, note: str | None = None, note_en: str | None = None) -> None:
        self.source = sr.classify(channels, note, note_en)
        print(f"[AUDIO] Source: {self.source.layout} ({channels} ch), "
              f"real surround: {'yes' if self.source.real_surround else 'NO'}", flush=True)
        if self.loop is not None:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.broadcast_config()))

    def add_injection(self, col: int, start: int, samples: np.ndarray) -> None:
        with self.inj_lock:
            self.injections.append(Injection(col, start, samples))

    def mix_injections(self, four: np.ndarray, first_frame: int) -> bool:
        """Returns True when something was mixed into the block."""
        end = first_frame + len(four)
        with self.inj_lock:
            if not self.injections:
                return False
            self.injections = [i for i in self.injections if i.end > first_frame]
            active = list(self.injections)
        mixed = False
        for inj in active:
            lo, hi = max(inj.start, first_frame), min(inj.end, end)
            if lo < hi:
                four[lo - first_frame:hi - first_frame, inj.col] += inj.samples[lo - inj.start:hi - inj.start]
                mixed = True
        return mixed

    def metronome_beats(self, first_frame: int, n: int) -> None:
        """Queue the metronome beats that start in frames [first_frame, first_frame + n).

        Every channel gets its beat at the same frame of the stream, so each device plays it at the shared
        buffer plus its own offset: when the offsets are right, all the speakers tick as one.  A muted channel
        stays silent (to compare two channels, mute the others) and the beat follows the volume sliders.
        Paused during a microphone calibration, which must hear only its own clicks."""
        if not self.metro_on or self.calibrating:
            self.metro_anchor = None
            return
        # Read once: the event loop may restart the beat (anchor -> None) or change the tempo meanwhile.
        anchor, bpm = self.metro_anchor, self.metro_bpm
        if anchor is None:
            anchor = self.metro_anchor = first_frame
        period = RATE * 60.0 / bpm
        k = max(0, math.ceil((first_frame - anchor) / period))
        gains = self.gain_vec
        while (beat := anchor + round(k * period)) < first_frame + n:
            if beat >= first_frame:
                for col, ch in enumerate(ALL_ROLES):
                    g = float(gains[col])
                    if g > 0.0:
                        sound = self.metro_thump if ch == "LFE" else self.metro_click
                        self.add_injection(col, beat, sound * min(g, 1.5))
            k += 1

    def set_metronome(self, obj: dict) -> None:
        """Control panel: {"type": "metronome", "on": bool, "bpm": number} (either field may be left out)."""
        bpm = obj.get("bpm")
        if isinstance(bpm, (int, float)) and not isinstance(bpm, bool) and math.isfinite(bpm):
            bpm = int(round(max(METRO_MIN, min(METRO_MAX, bpm))))
            if bpm != self.metro_bpm:
                self.metro_bpm = bpm
                self.metro_anchor = None             # restart the beat on the new tempo
        on = obj.get("on")
        if isinstance(on, bool) and on != self.metro_on:
            self.metro_anchor = None
            self.metro_on = on

    # ------------------------------------------------------------------ lyrics and light (now playing)
    def heard_extra_ms(self) -> float:
        """How much later than their nominal moment (shared buffer + channel offset) the devices really sound:
        measured by the microphone calibration, 0 before one has run."""
        return self.settings.av_extra_ms or 0.0

    def publish_beat(self, ms: float, strength: float) -> None:
        """A beat at `ms` on the packets' timeline: each device flashes when its own speaker plays it."""
        peers = tuple(self.clients) + tuple(self.controllers)
        if peers:
            ms += self.heard_extra_ms()
            asyncio.ensure_future(self.broadcast(peers, {"type": "beat", "ms": round(ms, 1), "s": strength}))

    def nowplaying_payload(self) -> dict:
        t = self.track
        track = None
        if t is not None and t.title:
            # The devices place the song on the packets' timeline, at their nominal moment: also count how much
            # later they really sound, and the user's own correction of the lyrics.
            at = t.at_ms + self.heard_extra_ms() + self.fx["lyrics_ms"]
            track = {"app": t.app, "title": t.title, "artist": t.artist, "album": t.album,
                     "playing": t.playing, "rate": t.rate, "pos_ms": round(t.pos_ms, 1), "at_ms": round(at, 1),
                     "duration_ms": t.duration_ms,
                     "art": f"/nowplaying/art?k={t.art_key}" if t.art else None}
        return {"type": "nowplaying", "available": self.watcher.available, "reason": self.watcher.reason,
                "now_ms": round(audio_clock() * 1000, 1), "track": track,
                "lines": self.lyrics if (track and self.lyrics) else None,
                "lyrics": self.lyrics_status if track else "none", "fx": dict(self.fx)}

    async def broadcast_nowplaying(self) -> None:
        await self.broadcast(tuple(self.clients) + tuple(self.controllers), self.nowplaying_payload())

    async def nowplaying_tick(self) -> bool:
        """Poll the media session; tell everyone when the song, play/pause or the position changed.
        Returns True when something was broadcast."""
        clock = audio_clock() * 1000
        t = await self.watcher.poll(clock)
        if t is not None:
            t.at_ms += self.capture_lag_ms          # stamped like the packets that carry that moment of sound
        old = self.track
        new_song = t is not None and (old is None or t.key != old.key)
        changed = new_song or (t is None) != (old is None)
        if t is not None and old is not None and not new_song:
            changed = (t.playing != old.playing or t.art_key != old.art_key
                       or abs(t.position(clock) - old.position(clock)) > 700)   # a seek, or the anchor drifted
        if not changed:
            return False
        self.track = t
        if new_song:
            self.lyrics = None
            if not (self.fx["online"] and t.title):
                self.lyrics_status = "off"
            elif t.key in self.lyrics_cache:
                self.lyrics = self.lyrics_cache[t.key]
                self.lyrics_status = "found" if self.lyrics else "missing"
            else:
                self.lyrics_status = "loading"
                self.tasks.append(asyncio.create_task(self.load_lyrics(t)))
        await self.broadcast_nowplaying()
        return True

    async def load_lyrics(self, t: npx.Track) -> None:
        import aiohttp
        if self.http is None:
            self.http = aiohttp.ClientSession(headers={"User-Agent": npx.USER_AGENT},
                                              timeout=aiohttp.ClientTimeout(total=8))
        try:
            lines = await npx.find_lyrics(self.http, t.title, t.artist,
                                           t.duration_ms / 1000 if t.duration_ms else None)
        except Exception as exc:                          # noqa: BLE001 - no lyrics is not an error
            print(f"[LYRICS] {t.title}: {exc}", flush=True)
            lines = None
        if len(self.lyrics_cache) > 100:
            self.lyrics_cache.clear()
        self.lyrics_cache[t.key] = lines
        if self.track is not None and self.track.key == t.key:
            self.lyrics = lines
            self.lyrics_status = "found" if lines else "missing"
            print(f"[LYRICS] {t.artist} - {t.title}: {len(lines) if lines else 'none'}", flush=True)
            await self.broadcast_nowplaying()

    async def nowplaying_loop(self) -> None:
        warned = False
        while True:
            try:
                await self.nowplaying_tick()
            except Exception as exc:                      # noqa: BLE001 - keep polling (app closed, COM hiccup)
                if not warned:
                    print(f"[NOWPLAYING] {exc}", flush=True)
                    warned = True
            if not self.watcher.available:
                print(f"[NOWPLAYING] off: {self.watcher.reason}", flush=True)
                return
            await asyncio.sleep(0.5)

    async def set_fx(self, obj: dict) -> None:
        """Control panel: {"type": "fx", "lyrics": bool, "flash": bool (a ripple on each beat), "flash_level": 0..1,
        "bg": "auto" | "#rrggbb", "online": bool, "lyrics_ms": ms the lyrics are moved later (- = earlier)}
        (any subset)."""
        fx = self.fx
        for k in ("lyrics", "flash", "online"):
            if isinstance(obj.get(k), bool):
                fx[k] = obj[k]
        lvl = obj.get("flash_level")
        if isinstance(lvl, (int, float)) and not isinstance(lvl, bool) and math.isfinite(lvl):
            fx["flash_level"] = round(max(0.0, min(1.0, float(lvl))), 2)
        bg = obj.get("bg")
        if isinstance(bg, str) and (bg == "auto" or re.fullmatch(r"#[0-9a-fA-F]{6}", bg)):
            fx["bg"] = bg.lower()
        lo = _num(obj.get("lyrics_ms"), -LYRICS_OFFSET_LIMIT, LYRICS_OFFSET_LIMIT)
        if lo is not None and not isinstance(obj.get("lyrics_ms"), bool):
            fx["lyrics_ms"] = self.settings.lyrics_offset_ms = int(round(lo / 10) * 10)
            self.schedule_save()
        t = self.track
        if fx["online"] and t is not None and t.title and self.lyrics_status == "off":
            self.lyrics_status = "loading"               # switched back on: look up the song playing now
            self.tasks.append(asyncio.create_task(self.load_lyrics(t)))
        await self.broadcast_nowplaying()

    async def nowplaying_info(self, request: web.Request) -> web.Response:
        """GET /nowplaying, read-only, for the speaker apps (their notification and lock screen show the song):
        {"available", "playing", "title", "artist", "album", "app", "art": the cover's tag or null}.
        Without the WinRT packages: {"available": false, "error": why}."""
        w = self.watcher
        if not w.available:
            body = {"available": False, "error": w.reason}
        else:
            t = self.track
            body = {"available": True, "playing": bool(t and t.playing), "title": t.title if t else "",
                    "artist": t.artist if t else "", "album": t.album if t else "", "app": t.app if t else "",
                    "art": (t.art_key or None) if t and t.art else None}
        return web.json_response(body, headers={"Cache-Control": "no-store"})

    async def nowplaying_art(self, request: web.Request) -> web.Response:
        t = self.track
        if t is None or not t.art:
            raise web.HTTPNotFound()
        # The page asks with the image's hash (?k=), so that answer can be cached; the apps ask the bare address,
        # whose answer changes with the song, so it must not be.  CORS: the desktop client's page (another
        # origin) reads the cover's pixels for the background colour.
        keyed = request is not None and request.query.get("k") == t.art_key
        return web.Response(body=t.art, content_type=t.art_type or "image/jpeg",
                            headers={"Cache-Control": "max-age=3600" if keyed else "no-store",
                                     "ETag": f'"{t.art_key}"', "Access-Control-Allow-Origin": "*"})

    def push_samples(self, frames: np.ndarray, first_ms: float, gap: bool = False) -> None:
        """frames: (n, source_channels) float audio straight from Windows (or the demo generator).

        gap=True: this block does not follow the previous one seamlessly (silence was inserted, audio
        resumed, or late blocks were dropped) - the boundary is smoothed instead of clicking.
        """
        n = len(frames)
        if not n:
            return
        split = self.fc_active                  # a dedicated FC device plays the real centre channel
        sub_on = self.lfe_active                # a subwoofer device plays LFE (+ the mains' bass)
        listening = self.listening
        # Column-major: each channel is one contiguous run of memory, which is what every step below
        # (gain, limiter, level meters, packing) walks along.
        four = np.empty((n, len(ALL_ROLES)), dtype=np.float32, order="F")
        four[:, :4] = self.renderer.render(frames, self.source, split, sub_on)       # FL FR SL SR
        four[:, 4] = self.renderer.center(frames) if split else 0.0                  # + FC
        if sub_on:                                                                   # + LFE
            four[:, 5] = self.sub_filter.process(self.renderer.sub(frames, self.settings.bass_redirect))
        else:
            four[:, 5] = 0.0
        self.gain_ramp.process(four, self.gain_vec)          # volume / mute, ramped (no zipper clicks)
        self.limiter.process(four)                           # turn loud peaks down instead of clipping
        self.declicker.process(four, gap)                    # smooth pause/resume/drop boundaries
        first_frame = self.frame_cursor
        self.metronome_beats(first_frame, n)
        mixed = self.mix_injections(four, first_frame)       # tests, calibration clicks, metronome
        # The limiter has just measured every channel: measure again only if the block changed after it.
        peak = np.abs(four).max(axis=0) if (gap or mixed) else self.limiter.peak
        if float(peak.max()) > sr.SOFT_KNEE:
            sr.soft_clip(four)                               # last safety net before int16
            peak = np.abs(four).max(axis=0)
        np.maximum(self.levels, peak, out=self.levels)
        self.frames_sent += 1
        self.clock.update(first_frame, first_ms)
        self.frame_cursor += n
        if listening and self.fx["flash"] and self.loop is not None:
            beat = self.beat_detector.process(frames, first_ms)
            if beat is not None:
                self.loop.call_soon_threadsafe(self.publish_beat, *beat)
        if split and self.local.active:
            self.local.core.push(first_frame, four[:, 4].copy())
        if listening:                                        # nobody connected: nothing to pack or to send
            assert self.loop is not None
            self.loop.call_soon_threadsafe(self.publish, sr.pack_roles(four, first_frame, first_ms, listening))

    def generator(self) -> None:
        """Real-time simulated STEREO audio: L = 440 Hz, R = 660 Hz (rear channels have no signal)."""
        self.set_source(2, "演示模式：普通立体声测试音（L=440 Hz，R=660 Hz）。后置声道没有信号，"
                           "要测试四声道请用 --demo4。",
                        "Demo mode: plain stereo test tones (L = 440 Hz, R = 660 Hz). The rear channels have "
                        "no signal - use --demo4 to test four channels.")
        next_deadline = audio_clock()
        while not self.stop_flag.is_set():
            n = np.arange(self.frame_cursor, self.frame_cursor + CHUNK, dtype=np.float64)
            left = 0.18 * np.sin(2 * np.pi * 440 * n / RATE)
            right = 0.18 * np.sin(2 * np.pi * 660 * n / RATE)
            audio = np.column_stack((left, right)).astype(np.float32)
            next_deadline += CHUNK / RATE
            # This is the source clock for the first frame in the packet.
            self.push_samples(audio, (next_deadline - CHUNK / RATE) * 1000)
            self.stop_flag.wait(max(0, next_deadline - audio_clock()))

    def generator4(self) -> None:
        """Real-time simulated 4-channel audio: FL 440, FR 660, SL 880, SR 1320 Hz."""
        self.set_source(4, "演示模式：四个独立测试音（FL 440 / FR 660 / SL 880 / SR 1320 Hz）。",
                        "Demo mode: four independent test tones (FL 440 / FR 660 / SL 880 / SR 1320 Hz).")
        freqs = (440, 660, 880, 1320)
        next_deadline = audio_clock()
        while not self.stop_flag.is_set():
            n = np.arange(self.frame_cursor, self.frame_cursor + CHUNK, dtype=np.float64)
            audio = np.column_stack([0.18 * np.sin(2 * np.pi * f * n / RATE) for f in freqs]).astype(np.float32)
            next_deadline += CHUNK / RATE
            self.push_samples(audio, (next_deadline - CHUNK / RATE) * 1000)
            self.stop_flag.wait(max(0, next_deadline - audio_clock()))

    def capture(self) -> None:
        """Capture the Windows default speaker with WASAPI shared-mode loopback, all native channels."""
        enable_high_res_timer()
        try:
            import soundcard as sc
            speaker, mic = find_loopback(sc)
            native = native_channels(mic, speaker)
            print(f"[AUDIO] Capturing system output: {speaker.name} ({native} channels)", flush=True)
            self.capture_name = speaker.name
            ident = getattr(speaker, "id", None)
            speaker_ch = getattr(speaker, "channels", None)

            def default_changed() -> bool:
                """True when the default output is another device, or the same device was
                reconfigured to a different channel count (e.g. Quad -> Stereo)."""
                try:
                    cur = sc.default_speaker()
                except Exception:
                    return False
                if cur is None:
                    return False
                if ident is not None and getattr(cur, "id", None) != ident:
                    return True
                ch = getattr(cur, "channels", None)
                return isinstance(ch, int) and isinstance(speaker_ch, int) and ch != speaker_ch

            attempts = [native] + ([2] if native != 2 else [])
            last_exc: Exception | None = None
            for count in attempts:
                started = False
                try:
                    # Never ask WASAPI for MORE channels than the device really has: the audio
                    # engine would up-mix stereo into fake surround.  We open exactly `native`.
                    with mic.recorder(samplerate=RATE, channels=list(range(count)),
                                      blocksize=CHUNK * 4) as recorder:
                        started = True
                        note = note_en = None
                        if count != native:
                            note = (f"设备有 {native} 个声道但无法以多声道打开，已退回普通立体声。"
                                    "后置声道没有信号。")
                            note_en = (f"The device has {native} channels but could not be opened as "
                                       "multi-channel, so plain stereo is used. The rear channels have no signal.")
                        self.set_source(count, note, note_en)
                        self.paced_loop(recorder, count, default_changed)
                    return
                except Exception as exc:
                    if started:
                        raise
                    last_exc = exc
                    print(T(f"[WARN] 无法以 {count} 声道打开回环捕获：{exc}",
                            f"[WARN] Could not open the loopback capture with {count} channels: {exc}"), flush=True)
            raise last_exc or RuntimeError(T("无法打开回环捕获", "could not open the loopback capture"))
        except Exception as exc:
            self.error = T(f"音频捕获失败：{exc}", f"Audio capture failed: {exc}")
            print(f"[ERROR] {self.error}", flush=True)
            print(T("[TIP] 先执行 python server.py --demo4 验证设备连接。",
                    "[TIP] Run python server.py --demo4 first to check that the devices connect."), flush=True)

    def capture_forever(self) -> None:
        """Keep the system-sound capture alive.

        Windows invalidates a loopback stream whenever the output device changes: switching the
        default device, turning spatial sound / Dolby Atmos on or off, a driver restart.  Without
        this loop the capture would stop for good and every phone would show "waiting for audio"
        until the server was restarted.  Here it is reopened automatically instead.
        """
        last = None
        while not self.stop_flag.is_set():
            self.error = None
            self.capture()
            if self.stop_flag.is_set():
                break
            reason = self.error or T("默认播放设备已变化或音频设备被重置",
                                     "The default playback device changed or was reset")
            if reason != last:
                print(T(f"[AUDIO] {reason}；正在自动重新连接系统声音…",
                        f"[AUDIO] {reason}; reconnecting to the system sound…"), flush=True)
                last = reason
            if self.error is None:
                # Only the default device changed: the devices keep getting silence on the same timeline
                # and the new device is opened right away (it used to be 2 s without any audio at all).
                self.idle_stream(REOPEN_WAIT_S)
            else:
                self.stream_down = True
                self.stop_flag.wait(self.RETRY_S)

    RETRY_S = 2.0

    def timeline_start(self) -> float:
        """Start time (audio_clock) of the next block of a (re)started stream.

        Frame index and timestamp stay on one straight line across a reopened capture: the frame index
        advances by the time that passed.  The devices then simply see a gap of silence, instead of a jump
        of the timestamps against the frame index - which they only accept after half a second of
        "dropouts" (each of which pushed the shared buffer up) and a re-learned, re-aligned playhead."""
        now = audio_clock()
        end = self.timeline_end
        if end is None:
            return now
        if end >= now:
            return end
        self.frame_cursor += int(round((now - end) * RATE))
        self.timeline_end = now
        return now

    def idle_stream(self, seconds: float) -> None:
        """Silence on the stream's own timeline for `seconds` (while the capture is being reopened)."""
        silence = np.zeros((CHUNK, max(1, self.source.channels)), dtype=np.float32)
        start = self.timeline_start()
        next_deadline, end = start, start + seconds
        while not self.stop_flag.is_set() and next_deadline < end:
            next_deadline += CHUNK / RATE
            self.push_samples(silence, (next_deadline - CHUNK / RATE) * 1000, next_deadline - start < 0.03)
            self.timeline_end = next_deadline
            self.stop_flag.wait(max(0, next_deadline - audio_clock()))

    def paced_loop(self, recorder, count: int, device_changed=None) -> None:
        """Turn the recorder into a steady stream of exactly one 20 ms block per 20 ms.

        WASAPI loopback delivers audio on the sound card's clock, in ~10 ms packets that come a few ms early or
        late (more when the PC is busy), and nothing at all while Windows is silent (SoundCard then fills in
        zeros after ~40 ms).  The devices need one block per 20 ms on the PC's clock, with frame index and
        timestamp on one straight line.  A reader thread collects what Windows delivers; an elastic buffer
        (surround.ElasticBuffer) absorbs the jitter and the drift between the two clocks without ever
        inserting or dropping a block; this loop takes one block per tick and plays silence only while there
        really is no audio - which also keeps test tones and calibration clicks (mixed into this stream)
        audible while the PC is silent.
        """
        blocks: queue.Queue = queue.Queue(maxsize=512)
        failure: list[BaseException] = []
        quit_reader = threading.Event()
        rest = reader_rest(recorder)
        packet_ms = 1000.0 * device_period(recorder)

        def reader() -> None:
            boost_audio_thread()
            try:
                while not self.stop_flag.is_set() and not quit_reader.is_set():
                    asked = audio_clock()
                    # numframes=None: every packet as soon as Windows has it (~10 ms), instead of waiting
                    # until a whole 20 ms block is complete - less latency, steadier fill level.
                    audio = recorder.record(numframes=None)
                    waited = audio_clock() - asked
                    if audio is None or len(audio) == 0:
                        time.sleep(0.001)
                        continue
                    try:
                        blocks.put_nowait(np.asarray(audio, dtype=np.float32))
                    except queue.Full:
                        pass                                  # the pacer is seconds behind: drop
                    if waited > 0.002 and rest:
                        # record() polls the sound card about once per millisecond.  It had to wait, so we
                        # are level with the sound card and the next packet is a whole device period away:
                        # rest through half of it instead of polling.
                        time.sleep(rest)
            except BaseException as exc:                      # noqa: BLE001 - reported by the main loop
                failure.append(exc)

        thread = threading.Thread(target=reader, daemon=True, name="LoopbackReader")
        thread.start()
        elastic = sr.ElasticBuffer(count, int(ELASTIC_TARGET_S * RATE))
        silence = np.zeros((CHUNK, count), dtype=np.float32)
        # hiccups: audio that stopped mid-stream and came straight back (the PC stalled for longer than the
        # elastic buffer plus LATE_WAIT_S), and bursts that had to be cut back - both are audible
        hic = {"holes": 0, "skips": 0, "pending": None, "since": time.monotonic()}

        def take(timeout: float = 0.0) -> bool:
            """Move what the reader has collected into the elastic buffer; wait up to `timeout` for it."""
            try:
                elastic.push(blocks.get(timeout=timeout) if timeout > 0 else blocks.get_nowait())
            except queue.Empty:
                return False
            while True:
                try:
                    elastic.push(blocks.get_nowait())
                except queue.Empty:
                    return True

        def report_hiccups() -> None:
            if not (hic["holes"] or hic["skips"]) or time.monotonic() - hic["since"] < 10:
                return
            print(T(f"[AUDIO] 采集断续：最近 {time.monotonic() - hic['since']:.0f} 秒中断 {hic['holes']} 次、"
                    f"跳过 {hic['skips']} 次积压（电脑太忙），各设备可能听到噼啪声",
                    f"[AUDIO] Capture hiccups: {hic['holes']} interruption(s), {hic['skips']} backlog skip(s) in "
                    f"the last {time.monotonic() - hic['since']:.0f} s (PC too busy) - devices may crackle"),
                  flush=True)
            hic["holes"] = hic["skips"] = 0
            hic["since"] = time.monotonic()

        try:
            # Normally start with real audio: wait up to 1 s for Windows' first packet, then briefly for the
            # elastic buffer to fill (if Windows is silent the stream starts with silence instead).
            first_until = audio_clock() + 1.0
            while elastic.fill < elastic.target and not failure and not self.stop_flag.is_set():
                left = first_until - audio_clock()
                if left <= 0:
                    break
                if take(timeout=min(left, 0.05)):
                    first_until = min(first_until, audio_clock() + ELASTIC_TARGET_S + LATE_WAIT_S)
            boost_audio_thread()
            self.stream_down = False
            self.glitch_quiet_until = time.monotonic() + STREAM_GRACE_S
            live = False
            next_deadline = self.timeline_start()
            tick = 0
            while not self.stop_flag.is_set():
                if failure:
                    raise failure[0]
                tick += 1
                if device_changed is not None and tick % 50 == 0 and device_changed():
                    self.error = None
                    return                                    # capture_forever() reopens the new default device
                next_deadline += CHUNK / RATE
                late = audio_clock() - next_deadline
                if late > STALL_S:
                    # We were stalled: skip ahead instead of bursting to catch up - the frame index too, so the
                    # devices see a short gap rather than a timeline that suddenly runs ahead of its frames.
                    self.frame_cursor += int(round(late * RATE))
                    next_deadline += late
                take()
                gap = False
                if not live and elastic.fill >= elastic.target:
                    live = gap = True                         # audio (re)starts: smooth the seam
                    if hic["pending"] is not None and tick - hic["pending"] <= 10:
                        hic["holes"] += 1
                    hic["pending"] = None
                if live:
                    got = elastic.pull(CHUNK)
                    wait_until = next_deadline - CHUNK / RATE + LATE_WAIT_S
                    while got is None and not failure and not self.stop_flag.is_set():
                        left = wait_until - audio_clock()
                        if left <= 0:
                            break
                        if take(timeout=min(left, 0.005)):
                            got = elastic.pull(CHUNK)
                    if self.stop_flag.is_set():
                        break
                    if got is None:                           # nothing came: Windows went silent, or a stall
                        block, live = elastic.flush(CHUNK), False
                        hic["pending"] = tick
                    else:
                        block, skipped = got
                        if skipped:
                            hic["skips"] += 1
                            gap = True
                        # How old the block's first frame is as it is sent (and stamped): it waited in the
                        # elastic buffer, and Windows hands it over a packet period after it was played.
                        self.capture_lag_ms = elastic.level / RATE * 1000.0 + packet_ms
                else:
                    block = silence
                self.push_samples(block, (next_deadline - CHUNK / RATE) * 1000, gap)
                self.timeline_end = next_deadline
                report_hiccups()
                self.stop_flag.wait(max(0, next_deadline - audio_clock()))
        finally:
            quit_reader.set()
            thread.join(0.5)

    # ------------------------------------------------------------------ fan-out (asyncio thread)
    def publish(self, packets: dict[str, bytes]) -> None:
        """Runs on the asyncio thread. Never block the audio capture thread."""
        for peer in tuple(self.clients):
            pkt = packets.get(peer.role)
            if pkt is None:                      # joined after this block was packed: starts with the next one
                continue
            if peer.outgoing.full():
                try:
                    peer.outgoing.get_nowait()   # drop oldest audio, not newest
                    peer.dropped += 1
                except asyncio.QueueEmpty:
                    pass
            try:
                peer.outgoing.put_nowait(pkt)
            except asyncio.QueueFull:
                peer.dropped += 1

    @staticmethod
    def take_contiguous(first: bytes, q: asyncio.Queue, width: int,
                        limit: int = MAX_COALESCE) -> tuple[bytes, bytes | None]:
        """Join `first` with the packets queued right behind it while their frame indices continue
        seamlessly.  Returns (message, leftover packet that did not continue, or None)."""
        frame = struct.unpack_from("<I", first)[0]
        nxt = (frame + (len(first) - 12) // width) & 0xFFFFFFFF
        parts = [first]
        while len(parts) < limit:
            try:
                pkt = q.get_nowait()
            except asyncio.QueueEmpty:
                break
            if struct.unpack_from("<I", pkt)[0] != nxt:
                return b"".join(parts), pkt
            parts.append(pkt[12:])
            nxt = (nxt + (len(pkt) - 12) // width) & 0xFFFFFFFF
        return (first if len(parts) == 1 else b"".join(parts)), None

    async def sender(self, peer: Peer) -> None:
        width = 2 * peer.channels
        carry: bytes | None = None
        try:
            while not peer.ws.closed:
                pkt = carry if carry is not None else await peer.outgoing.get()
                carry = None
                if not peer.outgoing.empty():                 # a backlog after a stall: one message
                    pkt, carry = self.take_contiguous(pkt, peer.outgoing, width)
                await peer.ws.send_bytes(pkt)
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        except Exception as exc:
            print(f"[WARN] Sender stopped: {exc}", flush=True)

    async def tell_text(self, peer: Peer, text: str) -> None:
        try:
            await asyncio.wait_for(peer.ws.send_str(text), 2.0)
        except Exception:
            pass

    async def tell(self, peer: Peer, obj: dict) -> None:
        await self.tell_text(peer, _dumps(obj))

    async def broadcast(self, peers, obj: dict) -> None:
        peers = tuple(peers)
        if peers:
            text = _dumps(obj)                                # encode once, not once per device
            await asyncio.gather(*(self.tell_text(p, text) for p in peers))

    def config_payload(self, snap: bool = False, glide: bool = False) -> dict:
        """snap: devices jump to the new timing at once (a deliberate change).  glide: they drift to it
        at an inaudible rate instead (automatic buffer reduction)."""
        s = self.settings
        return {"type": "config", "delay": s.delay_ms, "auto": s.auto_buffer, "bass": s.bass_redirect,
                "trims": dict(s.trim), "snap": snap, "glide": glide, "source": self.source.to_dict()}

    async def broadcast_config(self, snap: bool = False, glide: bool = False) -> None:
        if glide:
            self.local.core.glide = True
        elif snap:
            self.local.core.jump()
        await self.broadcast(tuple(self.clients) + tuple(self.controllers), self.config_payload(snap, glide))

    # ------------------------------------------------------------------ settings persistence
    def schedule_save(self) -> None:
        """Write settings at most every SAVE_DELAY_S, off the event loop (a slider drag used to write
        the JSON file ~12 times per second on the loop thread - painful in a cloud-synced folder)."""
        if self.settings.path is None:
            return
        if self.loop is None or not self.loop.is_running():
            self.settings.save()
            return
        if self._save_handle is None:
            self._save_handle = self.loop.call_later(SAVE_DELAY_S, self._flush_save)

    def _flush_save(self) -> None:
        self._save_handle = None
        data = self.settings.to_dict()
        self.loop.run_in_executor(None, self.settings.write, data)

    def flush_save_now(self) -> None:
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
            self.settings.save()

    def av_sync(self) -> dict:
        """How much later than the PC's picture the devices sound - what a video player's audio must be
        advanced by.  Shared buffer + the average offset of the channels that have a device + the capture
        time, plus (after a microphone calibration) the measured extra delay of the devices themselves."""
        s = self.settings
        chans = self.present_channels() or list(ROLES)
        trim = sum(s.trim[c] for c in chans) / len(chans)
        extra = s.av_extra_ms or 0.0
        total = s.delay_ms + trim + self.capture_lag_ms + extra
        return {"ms": int(round(total)), "buffer": s.delay_ms, "trim": round(trim, 1),
                "capture": round(self.capture_lag_ms, 1), "measured": s.av_extra_ms,
                "calibrated": s.av_extra_ms is not None}

    def state_payload(self) -> dict:
        now = time.monotonic()
        lv = self.levels.copy()
        self.levels[:] = 0.0
        devices = [{"id": p.ident, "role": p.role, "label": p.label, "ip": p.ip,
                    "rtt": p.rtt, "ahead": p.ahead, "latency": p.latency, "glitches": p.glitches,
                    "state": p.state, "code": p.code, "kind": p.kind, "swap": p.swap, "diag": p.diag,
                    "age": round(now - p.last_stats, 1) if p.last_stats else None}
                   for p in sorted(self.clients, key=lambda p: p.ident)]
        lc = self.local
        if lc.active:
            devices.append({"id": 0, "role": "FC", "label": lc.device,
                            "ip": T("本机", "this PC"), "rtt": 0, "ahead": lc.core.ahead_ms(),
                            "latency": round(lc.latency_ms), "glitches": lc.core.glitches,
                            "state": "", "code": "playing" if lc.playing else "buffering", "kind": "desktop",
                            "swap": None, "diag": {"eng": "local", "gaps": lc.core.gaps}, "age": 0})
        red = self.limiter.reduction_db
        shown = self.settings.to_dict()
        shown["vlc_password_set"] = bool(shown.pop("vlc_password"))     # control pages never see the password
        return {"type": "state", "source": self.source.to_dict(), "settings": shown,
                "levels": {ch: round(float(lv[i]), 3) for i, ch in enumerate(ALL_ROLES)},
                "limit": {ch: round(float(red[i]), 1) for i, ch in enumerate(ALL_ROLES)},
                "devices": devices, "calibration": dict(self.cal), "demo": self.demo, "av": self.av_sync(),
                "metronome": {"on": self.metro_on, "bpm": self.metro_bpm},
                "local": {"available": not self.demo, "on": self.settings.local_fc, "device": lc.device,
                          "choice": self.settings.local_fc_device, "capture": self.capture_name,
                          "outputs": [n for n in lc.outputs if n != self.capture_name],
                          "error": lc.error, "error_en": lc.error_en},
                "players": {"on": self.settings.player_sync, "applied_ms": self.players.applied_ms,
                            **self.players.status},
                "auto": {"raises": self.auto_raises, "note": self.auto_note,
                         "note_en": self.auto_note_en}}

    # ------------------------------------------------------------------ websocket
    async def handle_join(self, ws, request, obj: dict) -> Peer | None:
        # No pairing code: the service is meant for the PC's own hotspot, and devices without a screen
        # (e.g. a phone left on a Bluetooth speaker) must be able to join.  Old pages still send "pin"; it is ignored.
        ip = request.remote or "?"
        raw_role = obj.get("role", obj.get("channel"))
        role = ROLE_ALIASES.get(raw_role, raw_role) if isinstance(raw_role, str) else None
        if role not in VALID_ROLES:
            await ws.send_json({"type": "error", "code": "role", "message": "声道无效",
                                "message_en": "Invalid role"})
            await ws.close()
            return None
        mine = _channel_set(role)
        # Another device already plays one of these channels: the page tells the user (a very common
        # mistake when several phones are set up at once).  Same IP = a reconnect of the same device.
        duplicates = sorted({ch for p in self.clients if p.ip != ip for ch in _channel_set(p.role) & mine})
        peer = Peer(ws, role, asyncio.Queue(maxsize=QUEUE_PACKETS), ident=self.next_id, ip=ip,
                    label=_clean_label(obj.get("device")),
                    kind=obj.get("kind") if obj.get("kind") in DEVICE_KINDS else "")
        self.next_id += 1
        (self.controllers if peer.is_control else self.clients).add(peer)
        self.refresh_optional_roles()
        hello = {"type": "hello", "v": 2, "rate": RATE, "role": role, "channel": role,
                 "channels": peer.channels, "demo": self.demo, "config": self.config_payload(),
                 "duplicates": duplicates, "version": APP_VERSION, "https_port": self.https_port}
        if peer.is_control:
            hello["join"] = self.join                 # the "scan to join" links, for the control panel
        await ws.send_json(hello)
        await self.tell(peer, self.nowplaying_payload())     # lyrics and light: the song playing right now
        if peer.is_control:
            await self.tell(peer, self.state_payload())
        else:
            peer.sending = asyncio.create_task(self.sender(peer))
        print(f"[JOIN] {ip}: {role} ({peer.label or '?'}); devices={len(self.clients)} "
              f"panels={len(self.controllers)}", flush=True)
        return peer

    def refresh_optional_roles(self) -> None:
        """FC / LFE are only split out of the main channels while such a device is connected, and only
        the packets that some device receives are built at all."""
        self.listening = frozenset(p.role for p in self.clients) | ({"FC"} if self.local.active else set())
        self.fc_active = "FC" in self.listening
        lfe = "LFE" in self.listening
        if lfe and not self.lfe_active:
            self.sub_filter.reset()                     # no stale filter tail from a previous session
        self.lfe_active = lfe

    def handle_stats(self, peer: Peer, obj: dict) -> None:
        peer.rtt = _num(obj.get("rtt"), 0, 60000)
        peer.ahead = _num(obj.get("ahead"), -60000, 60000)
        peer.latency = _num(obj.get("lat"), 0, 5000)
        peer.state = _clean_label(obj.get("state"))[:24]
        code = obj.get("code")
        peer.code = code if isinstance(code, str) and re.fullmatch(r"[a-z]{1,16}", code) else ""
        swap = obj.get("swap")
        peer.swap = swap if isinstance(swap, bool) and peer.role in PAIRS else None
        diag = obj.get("diag")
        if isinstance(diag, dict):
            clean = {k: v for k, v in diag.items() if k in DIAG_KEYS and isinstance(v, (int, float, str))
                     and not isinstance(v, bool) and len(str(v)) <= 24}
            old = peer.diag or {}
            if clean.get("buf") != old.get("buf") or clean.get("sr") != old.get("sr"):
                print(f"[DEVICE] {peer.ip} ({peer.label or '?'}, {peer.kind or '?'}): {peer.role} "
                      f"sample rate {clean.get('sr', '?')} Hz, output buffer {clean.get('buf', '?')}, "
                      f"page {clean.get('ver', '?')}, audio {clean.get('eng', 'script')}", flush=True)
            peer.diag = clean
        g = _num(obj.get("glitches"), 0, 1e9)
        now = time.monotonic()
        if g is not None:
            g = int(g)
            # first report only sets the baseline; warm-up and the PC's own stream interruptions do not count
            if peer.last_stats and g > peer.glitches and self.counts_glitches(peer, now):
                self.glitch_events.append((now, g - peer.glitches))
                self.last_glitch_at = now
            peer.glitches = g
        # after the glitches: a device coming back from a long stall reports them all at once, and those
        # belong to the stall (its own problem), not to the network
        if peer.ahead is not None:                     # the page only reports `ahead` while it is playing
            peer.last_playing = now
        peer.last_stats = now

    def local_frame(self, heard_ms: float) -> float | None:
        """The PC's own centre (local thread): the source frame that must sound at PC time heard_ms - the
        same moment every device plays it at (shared buffer + the centre's offset)."""
        off = self.clock.offset
        if off is None:
            return None
        target = max(60, self.settings.delay_ms + self.settings.trim.get("FC", 0))
        return (heard_ms - target - off) * RATE / 1000.0

    def local_changed(self) -> None:
        """The PC's own centre started or stopped (local thread): build the centre column for it or not."""
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.refresh_optional_roles)

    def counts_glitches(self, peer: Peer, now: float) -> bool:
        """Do this device's new glitches say something about the network (and so about the shared buffer)?
        Not in its first JOIN_GRACE_S (clock sync still converging, playhead settling), and not while or
        just after the PC's own stream was interrupted (the device simply had no audio to play), and not
        from a device that has not played at all for STUCK_S: one that misses audio in every block has a
        problem of its own (e.g. a wrong audio clock) that no shared buffer can fix - counting it would only
        push everybody's delay up to the maximum."""
        if now - peer.joined < JOIN_GRACE_S or self.stream_down or now < self.glitch_quiet_until:
            return False
        return now - peer.last_playing < STUCK_S or self.too_small_for(peer)

    def too_small_for(self, peer: Peer) -> bool:
        """Is the shared buffer shorter than this device's own output latency needs?"""
        return (peer.latency is not None
                and peer.latency + self.capture_lag_ms + LATENCY_MARGIN_MS >= self.settings.delay_ms)

    def latency_need(self, now: float) -> int:
        """The smallest shared buffer every device can play with.  A sample captured at t must be on the
        device by t + delay - its output latency (the time from "due" to "heard", which the page measures),
        after the PC's capture pipeline and the network: so delay >= latency + capture + margin.  A device
        whose latency is larger can never play, however long it waits - raising step by step on its
        dropouts took minutes (and with a Bluetooth speaker or a large Android output buffer that is
        several hundred ms)."""
        lats = [p.latency for p in self.clients if p.latency is not None and now - p.last_stats < 5.0]
        if self.local.active:
            lats.append(self.local.latency_ms)
        if not lats:
            return 0
        need = max(lats) + self.capture_lag_ms + LATENCY_MARGIN_MS
        return min(DELAY_MAX, int(math.ceil(need / BUFFER_STEP_MS) * BUFFER_STEP_MS))

    async def handle_set(self, obj: dict) -> None:
        changed = self.settings.apply(obj)
        if not changed:
            return
        self.schedule_save()
        self.refresh_gain_vec()
        if "local" in changed:
            self.local.configure(self.settings.local_fc, self.settings.local_fc_device)
        if "players" in changed:
            self.players.wake.set()
        if changed & {"delay", "trim", "bass"}:
            await self.broadcast_config()

    async def handle_reset(self) -> None:
        self.settings.apply({"gain": {r: 1.0 for r in ALL_ROLES}, "trim": {r: 0 for r in ALL_ROLES},
                             "master": 1.0, "master_mute": False})
        for r in ALL_ROLES:
            self.settings.mute[r] = False
        self.schedule_save()
        self.refresh_gain_vec()
        await self.broadcast_config(snap=True)

    async def handle_device(self, obj: dict) -> bool:
        """Control panel -> one playback device: change its role, swap its left/right, or make it identify
        itself.  The device applies the change itself (a new role means it re-joins with that role), so the
        role check, duplicate hints and audio routing all go through the normal paths."""
        ident = obj.get("id")
        if isinstance(ident, bool) or not isinstance(ident, int):
            return False
        target = next((p for p in self.clients if p.ident == ident), None)
        if target is None:
            return False
        msg: dict = {"type": "device"}
        role = obj.get("role")
        if isinstance(role, str):
            role = ROLE_ALIASES.get(role, role)
            if role in VALID_ROLES and role != "CONTROL" and role != target.role:
                msg["role"] = role
        if isinstance(obj.get("swap"), bool):
            msg["swap"] = obj["swap"]
        if obj.get("identify") is True:
            msg["identify"] = True
        if len(msg) == 1:
            return False
        await self.tell(target, msg)
        print(f"[PANEL] {target.ip} ({target.label or '?'}): {target.role} -> "
              f"{ {k: v for k, v in msg.items() if k != 'type'} }", flush=True)
        return True

    def schedule_test(self, which: str) -> bool:
        """Test tone(s) injected into the stream: one channel, or every channel clockwise (ALL).

        The subwoofer gets a low 80 Hz tone (a real subwoofer's own crossover would swallow 660 Hz)."""
        if which != "ALL" and which not in ALL_INDEX:
            return False
        order = (which,)
        if which == "ALL":
            order = ("FL", "FC", "FR", "SR", "SL") if self.fc_active else ("FL", "FR", "SR", "SL")
            if self.lfe_active:
                order += ("LFE",)
        base = self.frame_cursor + int(0.25 * RATE)
        burst = sr.tone(660, 0.8)
        bass = sr.tone(80, 0.8, 0.5)
        for k, ch in enumerate(order):
            self.add_injection(ALL_INDEX[ch], base + int(k * 1.1 * RATE), bass if ch == "LFE" else burst)
        return True

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        # compress=False: aiohttp negotiates permessage-deflate by default, i.e. zlib on every 20 ms
        # PCM packet on the PC and inflate on the phone's main thread - CPU for almost no size gain.
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=8192, compress=False)
        await ws.prepare(request)
        peer: Peer | None = None
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    obj = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                kind = obj.get("type")
                if kind == "join" and peer is None:
                    peer = await self.handle_join(ws, request, obj)
                    if peer is None:
                        break
                elif peer is None:
                    continue
                elif kind == "sync":
                    t1 = audio_clock() * 1000
                    await ws.send_json({"type": "sync", "id": obj.get("id"),
                                        "t1": t1, "t2": audio_clock() * 1000})
                elif kind == "stats" and not peer.is_control:
                    self.handle_stats(peer, obj)
                elif kind == "set":
                    await self.handle_set(obj)
                elif kind == "test" and isinstance(obj.get("role"), str):
                    self.schedule_test(obj["role"])
                elif kind == "reset" and peer.is_control:
                    await self.handle_reset()
                elif kind == "calibrate" and peer.is_control:
                    self.start_calibration()
                elif kind == "fx" and peer.is_control:
                    await self.set_fx(obj)
                elif kind == "metronome" and peer.is_control:
                    self.set_metronome(obj)
                    await self.broadcast(self.controllers, self.state_payload())
                elif kind == "device" and peer.is_control:
                    await self.handle_device(obj)
        finally:
            if peer is not None:
                self.clients.discard(peer)
                self.controllers.discard(peer)
                if peer.is_control and not self.controllers:
                    self.metro_on = False            # nobody left who could switch the metronome off
                self.refresh_optional_roles()
                if peer.sending:
                    peer.sending.cancel()
                    await asyncio.gather(peer.sending, return_exceptions=True)
                print(f"[LEAVE] {peer.ip}: {peer.role}", flush=True)
        return ws

    # ------------------------------------------------------------------ automatic buffer
    async def auto_buffer_tick(self, now: float | None = None) -> bool:
        """Adapt the shared buffer to the network. Returns True if it changed.

        The buffer is global (all devices share it), because every device must keep the same
        delay for the channels to stay in sync.  Repeated underruns raise it quickly (+50 ms); a device
        whose output latency is longer goes straight to what it needs.  It is never lowered here: a steady
        buffer is a steady A/V advance for the media player (see the module notes at BUFFER_STEP_MS).
        """
        now = time.monotonic() if now is None else now
        while self.glitch_events and now - self.glitch_events[0][0] > 5.0:
            self.glitch_events.popleft()
        recent = sum(n for _, n in self.glitch_events)
        s = self.settings
        need = self.latency_need(now) if s.auto_buffer else 0
        if s.auto_buffer and s.delay_ms < need:
            # a device's own output latency is longer than the buffer: straight to what it needs
            s.delay_ms = need
            self.last_raise = now
            self.auto_raises += 1
            self.auto_note = f"有设备的输出延迟较大，已自动把共享缓冲提高到 {s.delay_ms} ms"
            self.auto_note_en = f"A device has a long output latency: the shared buffer was raised to {s.delay_ms} ms"
            self.glitch_events.clear()
            self.schedule_save()
            await self.broadcast_config()
            print(f"[AUTO] {T(self.auto_note, self.auto_note_en)}", flush=True)
            return True
        if (s.auto_buffer and recent >= 3 and now - self.last_raise > 8.0 and s.delay_ms < DELAY_MAX):
            s.delay_ms = min(DELAY_MAX, s.delay_ms + BUFFER_STEP_MS)
            self.last_raise = now
            self.auto_raises += 1
            self.auto_note = f"检测到卡顿，已自动把共享缓冲提高到 {s.delay_ms} ms"
            self.auto_note_en = f"Dropouts detected: the shared buffer was raised to {s.delay_ms} ms"
            self.glitch_events.clear()
            self.schedule_save()
            await self.broadcast_config()
            print(f"[AUTO] {T(self.auto_note, self.auto_note_en)}", flush=True)
            return True
        return False

    async def auto_buffer_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            await self.auto_buffer_tick()
            self.av_ms = self.av_sync()["ms"] if self.clients or self.local.active else None

    def player_config(self) -> tuple[bool, int, str, str]:
        s = self.settings
        return s.player_sync, s.vlc_port, s.vlc_password, s.mpv_pipe

    async def join_loop(self) -> None:
        """The PC's addresses change while it runs: the hotspot is turned on after the service started, the
        Wi-Fi gets a new address, a VPN connects.  Keep the "scan to join" code on the right one."""
        while True:
            await asyncio.sleep(JOIN_REFRESH_S)
            try:
                urls = await asyncio.to_thread(self.join_source)
            except Exception:                          # a failed look-up keeps the last good links
                continue
            if not urls or urls == [j["url"] for j in self.join]:
                continue
            self.join = join_qr(urls)
            print(T(f"[NET] 网络变化，扫码地址改为 {urls[0]}", f"[NET] Network changed, the join address is now {urls[0]}"),
                  flush=True)
            if self.controllers:
                await self.broadcast(self.controllers, {"type": "join", "join": self.join})

    async def state_loop(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            if self.controllers:
                await self.broadcast(self.controllers, self.state_payload())

    # ------------------------------------------------------------------ microphone calibration
    def present_channels(self) -> list[str]:
        roles = {p.role for p in self.clients} | ({"FC"} if self.local.active else set())
        return [ch for ch in ALL_ROLES if any(ch in _channel_set(r) for r in roles)]

    def start_calibration(self) -> None:
        if not self.calibrating and self.loop is not None:
            self.tasks.append(self.loop.create_task(self.run_calibration()))

    async def set_cal(self, status: str, message: str, detail=None, message_en: str = "") -> None:
        self.cal = {"status": status, "message": message, "message_en": message_en or message, "detail": detail}

    def calibration_worker(self, present: list[str]):
        """Record the laptop microphone while a click is played through each connected channel.

        Returns (t0, start_frames, mono_signal).  t0 is the monotonic time of mic sample 0 (up to a
        constant that is the same for every click and is removed by compute_trims).
        """
        import soundcard as sc
        mic = sc.default_microphone()
        if mic is None:
            raise RuntimeError("找不到电脑麦克风。请在 Windows 隐私设置里允许桌面应用使用麦克风。"
                               " | No microphone found. Allow desktop apps to use the microphone in "
                               "Windows privacy settings.")
        lead, gap = 0.8, 1.2
        total = int((lead + gap * len(present) + 1.2) * RATE)
        click = sr.calibration_click()
        with mic.recorder(samplerate=RATE) as rec:
            t0 = audio_clock()
            base = self.frame_cursor + int(lead * RATE)
            starts = []
            for k, ch in enumerate(present):
                start = base + int(k * gap * RATE)
                self.add_injection(ALL_INDEX[ch], start, click)
                starts.append(start)
            data = rec.record(numframes=total)
        data = np.asarray(data, dtype=np.float64)
        return t0, starts, (data.mean(axis=1) if data.ndim == 2 else data)

    async def run_calibration(self) -> None:
        if self.calibrating:
            return
        self.calibrating = True
        try:
            present = self.present_channels()
            if not present:
                await self.set_cal("error", "没有已连接的播放设备。请先让手机/平板连接。",
                                   message_en="No playback device is connected. Connect the phones/tablets first.")
                return
            await self.set_cal("running", "校准中：请保持安静，约 10 秒。电脑麦克风需要能听到每个设备发出的“滴”声。",
                               message_en="Calibrating: please keep quiet for about 10 s. The PC microphone must "
                                          "hear the beep from every device.")
            delay_ms = self.settings.delay_ms
            trims_before = dict(self.settings.trim)
            t0, starts, mic = await asyncio.to_thread(self.calibration_worker, present)
            expected = {}
            for ch, start in zip(present, starts):
                ms = self.clock.ms_at(start)
                if ms is not None:
                    # Nominal time WITHOUT the per-channel trims: the measured residual then contains
                    # (current trim + real hardware latency), so compute_trims lands on the same answer
                    # every time instead of piling a new correction onto the old one.
                    expected[ch] = ms / 1000.0 + delay_ms / 1000.0
            # ~10 s of microphone audio is cross-correlated once per channel: not on the thread that
            # sends every device its audio.
            residuals, missing = await asyncio.to_thread(sr.measure_residuals, mic, RATE, t0, expected)
            if len(residuals) < 2:
                found = "只听到 1 个声道" if residuals else "没有听到任何测试声"
                found_en = "Only 1 channel was heard" if residuals else "No test sound was heard"
                await self.set_cal("error", f"{found}，无法对齐。请把电脑（麦克风）放在听音位置附近、"
                                            "调大各设备音量并保持安静后重试。",
                                   {"missing": missing},
                                   f"{found_en}, so nothing could be aligned. Put the PC (microphone) near the "
                                   "listening position, turn the devices up, keep quiet and try again.")
                return
            new_trims = sr.compute_trims(trims_before, residuals, TRIM_LIMIT)
            mean = sum(residuals.values()) / len(residuals)
            offsets = {ch: round((r - mean) * 1000, 1) for ch, r in residuals.items()}
            # A/V sync: a residual is (that channel's offset + how late the device really is + the microphone's
            # own latency).  What remains without the offsets is the devices' real extra delay, which the
            # A/V figure must include.  (The clicks are mixed into the stream, so no capture time is in it.)
            extra = sum(r * 1000.0 - trims_before[ch] for ch, r in residuals.items()) / len(residuals) - MIC_INPUT_MS
            self.settings.av_extra_ms = round(max(-AV_EXTRA_LIMIT, min(AV_EXTRA_LIMIT, extra)), 1)
            self.settings.apply({"trim": new_trims})
            self.schedule_save()
            await self.broadcast_config(snap=True)
            await self.broadcast_nowplaying()            # the lyrics and drops follow the measured delay
            av = self.av_sync()["ms"]
            msg = f"校准完成：各声道已按实测延迟对齐。影音同步：播放器音频请提前 {av} ms。"
            msg_en = (f"Calibration done: every channel is aligned to its measured delay. A/V sync: advance the "
                      f"player's audio by {av} ms.")
            if missing:
                msg += f" 未检测到：{'、'.join(missing)}（保持原补偿）。"
                msg_en += f" Not detected: {', '.join(missing)} (compensation unchanged)."
            await self.set_cal("done", msg, {"offsets_ms": offsets, "trim": new_trims, "missing": missing}, msg_en)
        except Exception as exc:
            await self.set_cal("error", f"校准失败：{exc}", message_en=f"Calibration failed: {exc}")
        finally:
            self.calibrating = False

    # ------------------------------------------------------------------ http
    async def homepage(self, request: web.Request) -> web.FileResponse:
        # no-store: after rebuilding the page (client/ -> web/) a phone refresh always gets the new one.
        # Its scripts, styles and fonts in /assets carry a content hash in their names.
        return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": self.error is None, "version": APP_VERSION,
                                  "mode": "demo" if self.demo else "wasapi",
                                  "audio_error": self.error, "clients": len(self.clients),
                                  "control_panels": len(self.controllers),
                                  "packets_captured": self.frames_sent, "sample_rate": RATE,
                                  "source": self.source.to_dict(),
                                  "renderer": self.renderer.describe(),
                                  "uptime_s": round(time.monotonic() - self.started_at),
                                  "delay_ms": self.settings.delay_ms, "av_sync_ms": self.av_sync()["ms"],
                                  "auto": {"raises": self.auto_raises},
                                  "devices": [{"role": p.role, "state": p.state, "rtt": p.rtt,
                                               "latency": p.latency, "glitches": p.glitches}
                                              for p in sorted(self.clients, key=lambda p: p.ident)]})

    async def startup(self, app: web.Application) -> None:
        self.loop = asyncio.get_running_loop()
        enable_high_res_timer()
        boost_process()
        target = self.capture_forever
        if self.demo:
            target = self.generator4 if self.demo_kind == "quad" else self.generator
        self.capture_thread = threading.Thread(target=target, daemon=True, name="AudioCapture")
        self.capture_thread.start()
        if not self.demo:
            self.local.start()
            self.players.start()
        self.tasks += [asyncio.create_task(self.auto_buffer_loop()), asyncio.create_task(self.state_loop())]
        if not self.demo:
            # Demo tones are not the song this PC plays: its lyrics would only cover the test pages.
            self.tasks.append(asyncio.create_task(self.nowplaying_loop()))
        if self.join_source is not None:
            self.tasks.append(asyncio.create_task(self.join_loop()))

    async def cleanup(self, app: web.Application) -> None:
        self.flush_save_now()                         # Ctrl+C never loses the last slider move
        self.stop_flag.set()
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.http is not None:
            await self.http.close()
        for peer in tuple(self.clients) + tuple(self.controllers):
            await peer.ws.close()
        if self.capture_thread:
            await asyncio.to_thread(self.capture_thread.join, 1.5)
        await asyncio.to_thread(self.local.close)
        await asyncio.to_thread(self.players.close)

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.homepage)
        if (WEB_DIR / "assets").is_dir():
            app.router.add_static("/assets", WEB_DIR / "assets")
        app.router.add_get("/health", self.health)
        app.router.add_get("/nowplaying", self.nowplaying_info)
        app.router.add_get("/nowplaying/art", self.nowplaying_art)
        app.router.add_get("/ws", self.handle_ws)
        app.on_startup.append(self.startup)
        app.on_cleanup.append(self.cleanup)
        return app


# ---------------------------------------------------------------------------- Windows helpers
def device_period(recorder) -> float:
    """The sound card's packet period in seconds (10 ms on most PCs)."""
    try:
        period = float(recorder.deviceperiod[0])
    except Exception:                                   # noqa: BLE001 - not a SoundCard recorder
        period = 0.01
    return period if 0.0 < period < 1.0 else 0.01


def reader_rest(recorder) -> float:
    """How long the loopback reader rests after a packet it had to wait for: the next packet is a whole
    device period away, so half of that, never more than READER_REST_S."""
    return min(READER_REST_S, 0.5 * device_period(recorder))


def find_loopback(sc):
    speaker = sc.default_speaker()
    if speaker is None:
        raise RuntimeError(T("Windows 没有默认播放设备。请先选择默认扬声器。",
                             "Windows has no default playback device. Choose a default speaker first."))
    try:
        mic = sc.get_microphone(speaker.id, include_loopback=True)
    except Exception:
        mic = None
    if mic is None or not mic.isloopback:
        loopbacks = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
        mic = next((m for m in loopbacks if m.name == speaker.name), None)
    if mic is None:
        raise RuntimeError(T(f"找不到回环录音设备：{speaker.name}", f"No loopback capture device for: {speaker.name}"))
    return speaker, mic


def native_channels(mic, speaker) -> int:
    """How many channels Windows really mixes for the default output (its shared-mode format)."""
    for dev in (mic, speaker):
        ch = getattr(dev, "channels", None)
        if isinstance(ch, int) and ch > 0:
            return ch
        if isinstance(ch, (list, tuple)) and ch:
            return len(ch)
    return 2


def probe() -> int:
    """Print every audio device and its channel count, and say whether real 4.0+ is available."""
    import soundcard as sc
    default = sc.default_speaker()
    ch = T("声道", "ch")
    print(T("\n=== 播放设备（扬声器）===", "\n=== Playback devices (speakers) ==="))
    for s in sc.all_speakers():
        mark = T("  <== 默认", "  <== default") if default is not None and s.id == default.id else ""
        print(f"  {s.name}  | {getattr(s, 'channels', '?')} {ch}{mark}")
    print(T("\n=== 回环捕获设备 ===", "\n=== Loopback capture devices ==="))
    for m in sc.all_microphones(include_loopback=True):
        if m.isloopback:
            print(f"  {m.name}  | {getattr(m, 'channels', '?')} {ch}")
    mic_default = sc.default_microphone()
    print(T("\n=== 麦克风（用于自动校准）===", "\n=== Microphone (for auto calibration) ==="))
    print(f"  {mic_default.name if mic_default else T('没有找到默认麦克风', 'no default microphone found')}")
    print()
    if default is None:
        print(T("[结果] 没有默认播放设备。", "[RESULT] There is no default playback device."))
        return 1
    n = native_channels(default, default)
    info = sr.classify(n)
    if info.real_surround:
        print(T(f"[结果] 默认播放设备「{default.name}」是 {n} 声道（{info.layout}）：可以提取真实的后置声道。",
                f"[RESULT] The default playback device \"{default.name}\" has {n} channels ({info.layout}): "
                "real rear channels are available."))
        if info.has_lfe:
            print(T("       其中包含 LFE（低音炮）声道，可以加一台设备作为低音炮。",
                    "       It includes the LFE (subwoofer) channel: one device can play it as a subwoofer."))
        print(T(f"       运行 {launch_demo4()} 听一遍每个声道，再运行 {launch_main()}。",
                f"       Run {launch_demo4()} to hear every channel once, then run {launch_main()}."))
    else:
        print(T(f"[结果] 默认播放设备「{default.name}」当前只有 {n} 声道：只能得到普通立体声。",
                f"[RESULT] The default playback device \"{default.name}\" has only {n} channels: plain stereo."))
        print(T("       后置声道不会有声音，程序不会伪造环绕声。可以这样处理：",
                "       The rear channels will be silent - surround is never faked. What you can do:"))
        print(T("       1) 声音设置 → 播放 → 选中设备 → 配置扬声器，选 4.0（四声道）/5.1/7.1；",
                "       1) Sound settings -> Playback -> select the device -> Configure: Quadraphonic / 5.1 / 7.1;"))
        print(T("          或 属性 → 高级 里把格式改为多声道（部分声卡不提供此选项）；",
                "          or Properties -> Advanced: pick a multi-channel format (not every sound card has one);"))
        print(T("       2) 笔记本自带的扬声器通常只有立体声，可改用支持多声道的虚拟声卡作为默认播放设备，",
                "       2) Laptop speakers are usually stereo only: make a multi-channel virtual sound card the"))
        print(T("          并在其设置里选择 4/6/8 声道（是否可行取决于虚拟声卡驱动）；",
                "          default playback device and set it to 4/6/8 channels (depends on its driver);"))
        print(T("       3) 播放器/游戏里把音频输出设为 4.0/5.1/7.1，而不是“立体声”。",
                "       3) In the player / game set the audio output to 4.0 / 5.1 / 7.1 instead of \"stereo\"."))
    return 0


def play_test() -> int:
    """Play one tone per REAL channel through the Windows default output (each ~1 s, twice)."""
    import soundcard as sc
    speaker = sc.default_speaker()
    if speaker is None:
        print(T("[ERROR] Windows 没有默认播放设备。", "[ERROR] Windows has no default playback device."))
        return 1
    n = native_channels(speaker, speaker)
    layout = sr.WINDOWS_LAYOUTS.get(n) or (("FL", "FR") if n == 2 else tuple(f"CH{i + 1}" for i in range(n)))
    print(T(f"默认播放设备：{speaker.name}，{n} 声道", f"Default playback device: {speaker.name}, {n} channels"))
    if n < 4:
        print(T("[提示] 只有普通立体声：没有后置声道可测试。请先在 Windows 里配置 4.0/5.1/7.1。",
                "[TIP] Plain stereo only: there are no rear channels to test. Configure 4.0/5.1/7.1 in Windows."))
    print(T(f"请先在另一个窗口运行 {launch_main()}（或带 --host 的版本），再在手机/平板上点“开始接收并播放”。",
            f"First run {launch_main()} in another window (or with --host), then tap \"Start\" on the phones/tablets."))
    print(T("每个声道会依次响约 1 秒，音高不同；FL=前左，FR=前右，BL/BR（或 SL/SR）=后左/后右，LFE=低音炮。\n",
            "Each channel plays for about 1 s with its own pitch; FL/FR = front left/right, BL/BR (or SL/SR) = "
            "rear left/right, LFE = subwoofer.\n"))
    freqs = (440, 554, 660, 740, 880, 990, 1100, 1320)
    silence = np.zeros((int(0.4 * RATE), n), dtype=np.float32)
    with speaker.player(samplerate=RATE, channels=n) as player:
        for _ in range(2):
            for i, name in enumerate(layout):
                data = np.zeros((int(1.0 * RATE), n), dtype=np.float32)
                freq = 60 if name == "LFE" else freqs[i % len(freqs)]       # a subwoofer cannot play 740 Hz
                data[:, i] = sr.tone(freq, 1.0, 0.3)
                print(f"  → {name}  ({freq} Hz)", flush=True)
                player.play(data)
                player.play(silence)
    return 0


# Adapters whose addresses a phone on the PC's hotspot or home Wi-Fi cannot reach: VPNs, virtual machines,
# proxy TUN devices, Bluetooth.  Matched against the adapter's description and name (lower case).
VIRTUAL_HINTS = ("vpn", "virtual", "hyper-v", "vethernet", "vmware", "virtualbox", "vbox", "radmin", "hamachi",
                 "zerotier", "tailscale", "wireguard", "wintun", "tap-windows", "tap adapter", "docker", "wsl",
                 "loopback", "bluetooth", "npcap", "openvpn", "clash", "sing-box", "v2ray", "anyconnect",
                 "fortinet", "sangfor", "easyconnect", "pangp", "global protect")
# Address ranges of the same kind, for when the adapter is not known: Radmin VPN (26/8), Hamachi (25/8),
# Tailscale and carrier NAT (100.64/10), proxy "fake IP" TUN modes (198.18/15), link-local (169.254/16).
VIRTUAL_NETS = tuple(ipaddress.ip_network(n) for n in
                     ("26.0.0.0/8", "25.0.0.0/8", "100.64.0.0/10", "198.18.0.0/15", "169.254.0.0/16"))
JOIN_REFRESH_S = 3.0          # how often the "scan to join" address is checked again (hotspot turned on later...)


def _windows_adapters() -> list[dict] | None:
    """IPv4 addresses with their adapter (GetAdaptersAddresses), or None when that is not available."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import POINTER, c_char_p, c_int, c_uint64, c_ulong, c_ubyte, c_ushort, c_void_p, c_wchar_p

        class SOCKADDR(ctypes.Structure):
            _fields_ = [("family", c_ushort), ("data", c_ubyte * 14)]

        class SOCKET_ADDRESS(ctypes.Structure):
            _fields_ = [("lpSockaddr", POINTER(SOCKADDR)), ("iSockaddrLength", c_int)]

        class UNICAST(ctypes.Structure):
            pass
        UNICAST._fields_ = [("Length", c_ulong), ("Flags", c_ulong), ("Next", POINTER(UNICAST)),
                            ("Address", SOCKET_ADDRESS)]

        class ADAPTER(ctypes.Structure):
            pass
        ADAPTER._fields_ = [
            ("Length", c_ulong), ("IfIndex", c_ulong), ("Next", POINTER(ADAPTER)), ("AdapterName", c_char_p),
            ("FirstUnicastAddress", POINTER(UNICAST)), ("FirstAnycastAddress", c_void_p),
            ("FirstMulticastAddress", c_void_p), ("FirstDnsServerAddress", c_void_p), ("DnsSuffix", c_wchar_p),
            ("Description", c_wchar_p), ("FriendlyName", c_wchar_p), ("PhysicalAddress", c_ubyte * 8),
            ("PhysicalAddressLength", c_ulong), ("Flags", c_ulong), ("Mtu", c_ulong), ("IfType", c_ulong),
            ("OperStatus", c_int), ("Ipv6IfIndex", c_ulong), ("ZoneIndices", c_ulong * 16),
            ("FirstPrefix", c_void_p), ("TransmitLinkSpeed", c_uint64), ("ReceiveLinkSpeed", c_uint64),
            ("FirstWinsServerAddress", c_void_p), ("FirstGatewayAddress", c_void_p)]

        get = ctypes.WinDLL("iphlpapi").GetAdaptersAddresses
        flags = 0x0002 | 0x0004 | 0x0008 | 0x0080   # skip anycast, multicast, DNS servers; include gateways
        size = c_ulong(32768)
        for _ in range(4):
            buf = ctypes.create_string_buffer(size.value)
            rc = get(socket.AF_INET, flags, None, buf, ctypes.byref(size))
            if rc == 0:
                break
            if rc != 111:                            # ERROR_BUFFER_OVERFLOW: try again with the size asked for
                return None
        else:
            return None
        out = []
        node = ctypes.cast(buf, POINTER(ADAPTER))
        while node:
            a = node.contents
            u = a.FirstUnicastAddress
            while u:
                sa = u.contents.Address.lpSockaddr
                if sa and sa.contents.family == socket.AF_INET:
                    out.append({"ip": socket.inet_ntoa(bytes(sa.contents.data[2:6])),
                                "name": a.FriendlyName or "", "desc": a.Description or "",
                                "iftype": int(a.IfType), "up": a.OperStatus == 1,
                                "gateway": bool(a.FirstGatewayAddress)})
                u = u.contents.Next
            node = a.Next
        return out
    except (OSError, AttributeError, ValueError):
        return None


def is_virtual(ip: str, name: str = "", desc: str = "") -> bool:
    """An address a phone on the same Wi-Fi cannot reach (VPN, virtual machine, proxy TUN...).  The Windows
    Mobile Hotspot sits on "Microsoft Wi-Fi Direct Virtual Adapter", so 192.168.137.x is never virtual."""
    if ip.startswith("192.168.137."):
        return False
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return True
    if a.is_loopback or any(a in n for n in VIRTUAL_NETS):
        return True
    text = f"{name} {desc}".lower()
    return any(h in text for h in VIRTUAL_HINTS) or re.search(r"\btun\b", text) is not None


def adapter_rank(ad: dict) -> tuple[int, str]:
    """Hotspot first, then the adapter that has a router (the Wi-Fi or cable the PC is really on), then other
    real adapters; private addresses before public ones within a tier."""
    ip = ad["ip"]
    if ip.startswith("192.168.137."):
        return (0, ip)
    private = ipaddress.ip_address(ip).is_private
    if ad.get("gateway"):
        return (1 if private else 2, ip)
    return (3 if private else 4, ip)


def private_ips() -> list[str]:
    """The PC's addresses a phone could open, most likely first.  Virtual adapters (VPN, Hyper-V, Radmin,
    proxy TUN...) are left out unless nothing else is there, so the QR code does not jump between them."""
    adapters = _windows_adapters()
    if adapters is not None:
        live = [ad for ad in adapters if ad["up"] and not ad["ip"].startswith(("127.", "169.254."))]
        real = [ad for ad in live if not is_virtual(ad["ip"], ad["name"], ad["desc"])]
        if real:
            return list(dict.fromkeys(ad["ip"] for ad in sorted(real, key=adapter_rank)))
        return sorted({ad["ip"] for ad in live}, key=ip_rank)
    addresses = set()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = item[4][0]
            if not ip.startswith(("127.", "169.254.")):
                addresses.add(ip)
    except OSError:
        pass
    real = [ip for ip in addresses if not is_virtual(ip)]
    return sorted(real or addresses, key=ip_rank)


def ip_rank(ip: str) -> tuple[int, str]:
    """Most likely phone-reachable address first: Windows Mobile Hotspot / ICS (192.168.137.x), then home
    routers (192.168.x), then 10.x, then 172.16/12 (often Hyper-V / VPN / Docker adapters), then public
    addresses, and VPN / proxy ranges last."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return (9, ip)
    if ip.startswith("192.168.137."):
        return (0, ip)
    if is_virtual(ip):
        return (8, ip)
    if ip.startswith("192.168."):
        return (1, ip)
    if ip.startswith("10."):
        return (2, ip)
    if a.is_private:
        return (3, ip)
    return (4, ip)


def join_urls(host: str, port: int, https_port: int | None = None) -> list[str]:
    """Links a phone can open directly: the https page when it is served (the browser's audio thread is
    only available there), otherwise the plain http one."""
    if host in ("127.0.0.1", "localhost", "::1"):
        return []
    ips = private_ips() if host in ("0.0.0.0", "") else [host]
    if https_port:
        return [f"https://{ip}:{https_port}/" for ip in ips]
    return [f"http://{ip}:{port}/" for ip in ips]


def https_context(host: str, persist: bool):
    """TLS context for the https page, with a self-signed certificate for this PC's addresses (made on first
    use, see tls.py).  None, with a note on the console, when that fails: the http page still works."""
    import tempfile
    import tls
    folder = APP_DIR if persist else Path(tempfile.mkdtemp(prefix="stereobridge-"))
    ips = sorted(set(private_ips() + ["127.0.0.1"])) if host in ("0.0.0.0", "") else [host]
    ips = [ip for ip in ips if _is_ip(ip)]
    try:
        cert, key = tls.ensure_certificate(folder, ips)
        return tls.server_context(cert, key)
    except Exception as exc:                            # noqa: BLE001 - https is an extra, not a requirement
        print(T(f"[WARN] 无法启用 https（{exc}），只提供 http 页面。",
                f"[WARN] Could not enable https ({exc}); only the http page is served."), flush=True)
        return None


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def serve(app: web.Application, host: str, port: int, https_port: int, ssl_ctx) -> None:
    """The page and websocket on http (`port`) and, with a certificate, on https (`https_port`) too."""
    async def go() -> None:
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.TCPSite(runner, host, port).start()
            if ssl_ctx is not None:
                try:
                    await web.TCPSite(runner, host, https_port, ssl_context=ssl_ctx).start()
                except OSError as exc:
                    print(T(f"[WARN] https 端口 {https_port} 无法使用（{exc}），只提供 http 页面。",
                            f"[WARN] https port {https_port} is not available ({exc}); only http is served."),
                          flush=True)
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()
    asyncio.run(go())


def print_join_qr(url: str) -> None:
    """Print a scannable QR code for `url` when the console can show block characters."""
    try:
        art = qr.encode(url).terminal()
    except ValueError:
        return
    enc = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        art.encode(enc)
    except (UnicodeEncodeError, LookupError):
        print(T("(这个控制台无法显示二维码；可在电脑浏览器打开控制面板，那里也有扫码加入。)",
                "(This console cannot show the QR code; open the control panel in the PC's browser - it shows "
                "the same code.)"))
        return
    print(T("用手机相机扫码直接打开：", "Scan with a phone camera to open the page:"))
    print(art)


def main():
    global CONSOLE_LANG
    parser = argparse.ArgumentParser(description="StereoBridge multi-device surround server")
    parser.add_argument("--demo", action="store_true", help="Stereo test tones: L=440 Hz / R=660 Hz")
    parser.add_argument("--demo4", action="store_true",
                        help="Four independent test tones: FL 440, FR 660, SL 880, SR 1320 Hz")
    parser.add_argument("--probe", action="store_true", help="List audio devices / channel counts and exit")
    parser.add_argument("--play-test", action="store_true",
                        help="Play a per-channel test through the Windows default output and exit")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--https-port", type=int, default=8766,
                        help="Also serve the page over https on this port (self-signed certificate; the phones' "
                             "browsers then play on their audio thread). 0 = http only")
    parser.add_argument("--host", default="0.0.0.0", help="Listen on all interfaces by default")
    parser.add_argument("--no-center-mix", action="store_true",
                        help="5.1/7.1: do not fold the centre channel into FL/FR")
    parser.add_argument("--lfe-mix", action="store_true",
                        help="5.1/7.1: fold LFE into FL/FR while no subwoofer device is connected (off by default)")
    parser.add_argument("--no-side-fold", action="store_true",
                        help="7.1: do not fold the side channels into SL/SR (use rear channels only)")
    parser.add_argument("--no-persist", action="store_true",
                        help="Do not load/save stereobridge-settings.json")
    # There is no pairing code any more; these are still accepted (and ignored) so old shortcuts keep working.
    parser.add_argument("--pin", help=argparse.SUPPRESS)
    parser.add_argument("--new-pin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--lang", choices=("auto", "zh", "en"), default="auto",
                        help="Console language (default: the Windows display language; the web page has its own switch)")
    parser.add_argument("--version", action="version", version=f"StereoBridge {APP_VERSION}")
    args = parser.parse_args()
    CONSOLE_LANG = detect_lang() if args.lang == "auto" else args.lang
    if args.probe:
        raise SystemExit(probe())
    if args.play_test:
        raise SystemExit(play_test())
    demo = args.demo or args.demo4
    renderer = sr.ChannelBedRenderer(center_mix=not args.no_center_mix, lfe_mix=args.lfe_mix,
                                     fold_side=not args.no_side_fold)
    ssl_ctx = https_context(args.host, not args.no_persist) if args.https_port else None
    https_port = args.https_port if ssl_ctx is not None else 0
    links = join_urls(args.host, args.port, https_port)
    bridge = StereoBridge(demo, "quad" if args.demo4 else "stereo",
                          None if args.no_persist else SETTINGS_FILE, renderer, join_urls=links,
                          join_source=(lambda: join_urls(args.host, args.port, https_port))
                          if args.host in ("0.0.0.0", "") else None)
    bridge.https_port = https_port
    print(f"\n========== StereoBridge {APP_VERSION} ==========")
    print(T("无需配对码：连上这台电脑的热点，打开下面的地址即可。",
            "No pairing code: join this PC's hotspot and open the address below."))
    if args.host in ("127.0.0.1", "localhost"):
        print(T(f"电脑: http://{args.host}:{args.port}", f"PC: http://{args.host}:{args.port}"))
        print(T("只在本机监听。要让手机连接，请用 --host 指定一个可信的网卡。",
                "Listening on this PC only. For phones, specify a trusted interface with --host."))
    elif args.host == "0.0.0.0":
        print(T(f"电脑: http://127.0.0.1:{args.port}", f"PC: http://127.0.0.1:{args.port}"))
        for ip in private_ips():
            print(T(f"手机: http://{ip}:{args.port}", f"Phone: http://{ip}:{args.port}"))
            if https_port:
                print(T(f"手机（推荐，同步更稳）: https://{ip}:{https_port}",
                        f"Phone (recommended, steadier sync): https://{ip}:{https_port}"))
        if https_port:
            print(T("https 页面第一次打开时浏览器会提示“不安全/不是私密连接”：这是本机自己生成的证书，"
                    "点“高级 → 继续访问”即可，每台设备只需一次。",
                    "The https page warns once per device (\"not private\"): the certificate was made by this PC. "
                    "Tap Advanced -> Proceed."))
    else:
        # Bound to one interface only: 127.0.0.1 would NOT work, the PC's browser must use this address too.
        print(T(f"电脑和手机: http://{args.host}:{args.port}", f"PC and phones: http://{args.host}:{args.port}"))
    if links:
        print_join_qr(links[0])
    if args.demo4:
        print(T("演示音频：4 个独立测试音（FL 440 / FR 660 / SL 880 / SR 1320 Hz）",
                "Demo audio mode: 4 independent test tones (FL 440 / FR 660 / SL 880 / SR 1320 Hz)"))
    elif args.demo:
        print(T("演示音频：立体声测试音（后置无声）", "Demo audio mode: stereo test tones (rear channels silent)"))
    else:
        print(T("捕获 Windows 系统声音（全部原生声道；立体声不会被伪造成环绕声）",
                "Windows system-output capture mode (all native channels; stereo is never faked into surround)"))
    print(T("请保持这个窗口打开。按 Ctrl+C 停止。\n", "Keep this window open. Ctrl+C to stop.\n"), flush=True)
    serve(bridge.make_app(), args.host, args.port, https_port, ssl_ctx)


def run() -> None:
    """Entry point.  Double-clicking StereoBridge.exe opens a console that would vanish together with
    any error message, so the packaged build waits for Enter before closing on failure."""
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit as exc:
        if FROZEN and exc.code not in (0, None):
            _pause()
        raise
    except Exception as exc:                            # noqa: BLE001
        print(f"\n[ERROR] {exc}", flush=True)
        if FROZEN:
            _pause()
        raise SystemExit(1)


def _pause() -> None:
    try:
        input(T("\n按回车键关闭窗口… (Press Enter to close)", "\nPress Enter to close…"))
    except (EOFError, OSError):
        pass


if __name__ == "__main__":
    run()
