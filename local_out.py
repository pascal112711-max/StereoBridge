"""The PC itself as the centre speaker: the service plays the FC channel on one of this PC's own sound cards.

No browser page is needed for it.  The channel is played on the same timeline as every phone: the sample
captured at PC time t sounds at t + shared buffer + the channel's offset, so volume, mute, offset, the
automatic buffer and the microphone calibration all work as for any device.

The sound card must not be the one the service captures: what is played there would be captured again and
sent to every device a moment later (an echo).  Such a device is refused.  The usual set-up is a virtual
5.1 card (e.g. VB-Audio CABLE) as the Windows default output, which the service captures, and the PC's real
speakers for the centre.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

RATE = 48000
CAPACITY = 1 << 18                     # ~5.5 s of received centre audio
BLOCK = 480                            # 10 ms written at a time
TARGET_PAD = 960                       # frames kept queued in the sound card (20 ms): a steady, small latency
JUMP_FRAMES, GLIDE_JUMP_FRAMES, MAX_SPEED = 480, 9600, 0.002
DECLICK = (0.5 + 0.5 * np.cos(np.pi * np.arange(240) / 240)).astype(np.float32)   # 5 ms, 1 -> 0 smoothly
VIRTUAL = ("cable", "vb-audio", "voicemeeter", "virtual")


def pick_output(names: list[str], captured: str | None) -> str | None:
    """The sound card to use when none was chosen: a real one that is not being captured."""
    free = [n for n in names if n != captured]
    real = [n for n in free if not any(v in n.lower() for v in VIRTUAL)]
    return (real or free or [None])[0]


def write_block(player, block: np.ndarray, channels: int) -> None:
    """Queue exactly these frames on the sound card.  soundcard's own play() hands the sound card its whole
    free buffer each time, however few frames it was given (0.4.x: it releases `available`, not
    `len(data)`): 10 ms of sound, then ~70 ms of whatever was in that memory.  So the WASAPI render buffer
    is filled here directly; other players (tests) get play()."""
    if not hasattr(player, "_render_buffer"):
        player.play(block)
        return
    from soundcard.mediafoundation import _ffi
    data = np.ascontiguousarray(np.repeat(block[:, None], channels, axis=1), dtype=np.float32)
    raw = data.tobytes()
    buf = player._render_buffer(len(data))
    _ffi.memmove(buf[0], raw, len(raw))
    player._render_release(len(data))


class CenterCore:
    """Received centre audio and the playhead that follows the shared timeline (pure computation)."""

    def __init__(self) -> None:
        self.ring = np.zeros(CAPACITY, np.float32)
        self.ids = np.full(CAPACITY, -1, np.int64)
        self.first: int | None = None          # first frame ever received (no dropouts counted before it)
        self.latest = 0
        self.head: float | None = None
        self.glide = False
        self.last = 0.0
        self.last_ok = False
        self.glitches = 0
        self.gaps = 0

    def push(self, first: int, samples: np.ndarray) -> None:
        """Called by the capture thread with every block's centre channel."""
        n = len(samples)
        if not n:
            return
        frames = first + np.arange(n, dtype=np.int64)
        at = frames % CAPACITY
        self.ring[at] = samples                 # the sample before its id: a reader that sees the id sees it
        self.ids[at] = frames
        if self.first is None:
            self.first = first
        elif first != self.latest:
            self.gaps += 1                      # the service's own timeline skipped (a capture stall)
        self.latest = max(self.latest, first + n)

    def jump(self) -> None:
        self.head = None

    def render(self, n: int, desired: float | None) -> np.ndarray:
        """n output samples whose first one should be source frame `desired` (None: silence)."""
        out = np.zeros(n, np.float32)
        if desired is None or self.first is None:
            self.head = None
            return self._fade(out, np.zeros(n, bool))
        err = np.inf if self.head is None else desired - self.head
        seam, speed = False, 1.0
        if abs(err) > (GLIDE_JUMP_FRAMES if self.glide else JUMP_FRAMES):
            self.head, self.glide, seam = float(desired), False, True
        else:
            if self.glide and abs(err) < 48:
                self.glide = False
            speed = 1.0 + float(np.clip(err / RATE, -MAX_SPEED, MAX_SPEED))
        pos = self.head + np.arange(n) * speed
        i = np.floor(pos).astype(np.int64)
        frac = (pos - i).astype(np.float32)
        a, b = i % CAPACITY, (i + 1) % CAPACITY
        ok = self.ids[a] == i
        y1 = np.where(ok, self.ring[a], 0.0).astype(np.float32)
        y2 = np.where(self.ids[b] == i + 1, self.ring[b], y1)
        out = (y1 + (y2 - y1) * frac) * ok
        if np.any(~ok & (i >= self.first)):
            self.glitches += 1
        self.head += n * speed
        return self._fade(out, ok, seam)

    def _fade(self, out: np.ndarray, ok: np.ndarray, seam: bool = False) -> np.ndarray:
        """Where the sound jumps (a new playhead position, audio starting or stopping), the step from the
        last sample played fades out over 5 ms (a raised cosine, so it ends without a step) instead of
        being a click."""
        prev_ok = np.concatenate(([self.last_ok], ok[:-1]))
        edges = list(np.flatnonzero(ok != prev_ok))
        if seam and (not edges or edges[0] != 0):
            edges.insert(0, 0)
        for e in edges:
            before = self.last if e == 0 else float(out[e - 1])
            k = min(len(DECLICK), len(out) - e)
            out[e:e + k] += (before - float(out[e])) * DECLICK[:k]
        if len(out):
            self.last, self.last_ok = float(out[-1]), bool(ok[-1])
        return out

    def ahead_ms(self) -> float | None:
        return None if self.head is None else round((self.latest - self.head) / RATE * 1000.0)


class LocalCenter:
    """Owns the sound card and the thread that keeps it fed.

    timeline(heard_ms): the source frame that must sound at PC time heard_ms (None while unknown).
    captured(): the name of the device the service captures (never played on).
    """

    def __init__(self, timeline: Callable[[float], float | None], captured: Callable[[], str | None],
                 changed: Callable[[], None] = lambda: None, clock: Callable[[], float] = time.perf_counter):
        self.core = CenterCore()
        self.timeline, self.captured, self.changed, self.clock = timeline, captured, changed, clock
        self.on = False
        self.choice = ""                       # chosen device name ("" = automatic)
        self.device: str | None = None         # the device being played on
        self.outputs: list[str] = []
        self.error: str | None = None
        self.error_en: str | None = None
        self.playing = False
        self.latency_ms = (TARGET_PAD + BLOCK) / RATE * 1000.0
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self.on and self.device is not None

    def configure(self, on: bool, choice: str) -> None:
        if (on, choice) != (self.on, self.choice):
            self.on, self.choice = on, choice
            self.wake.set()

    def start(self) -> None:
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, daemon=True, name="LocalCentre")
            self.thread.start()

    def close(self) -> None:
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(1.5)

    def _set(self, device: str | None, error: tuple[str, str] | None = None) -> None:
        was = (self.device, self.error)
        self.device = device
        self.error, self.error_en = error if error else (None, None)
        self.playing = False
        if (self.device, self.error) != was:
            self.changed()

    def run(self) -> None:
        try:
            import soundcard as sc
        except Exception as exc:                # no sound system (or not Windows): nothing to play on
            self._set(None, (f"无法使用本机声卡：{exc}", f"The PC's sound cards cannot be used: {exc}"))
            return
        listed = 0.0
        while not self.stop.is_set():
            if time.monotonic() - listed > 3.0:
                try:
                    self.outputs = [s.name for s in sc.all_speakers()]
                except Exception:
                    pass
                listed = time.monotonic()
            if not self.on:
                self._set(None)
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            captured = self.captured()
            name = self.choice if self.choice in self.outputs else pick_output(self.outputs, captured)
            if name is None:
                self._set(None, ("没有可用的本机声卡", "No sound card of this PC is available"))
                self.wake.wait(2.0)
                self.wake.clear()
                continue
            if name == captured:
                self._set(None, (f"“{name}”正在被捕获：在它上面播放会产生回声。请选别的声卡，或把 Windows 默认"
                                 "输出改为虚拟声卡（如 CABLE）。",
                                 f"“{name}” is the device being captured: playing on it would echo. Choose another "
                                 "sound card, or make a virtual card (e.g. CABLE) the Windows default output."))
                self.wake.wait(2.0)
                self.wake.clear()
                continue
            try:
                speaker = next(s for s in sc.all_speakers() if s.name == name)
                self._play(speaker, name)
            except Exception as exc:
                self._set(None, (f"本机中置无法播放：{exc}", f"The PC's centre could not play: {exc}"))
                self.wake.wait(2.0)
                self.wake.clear()

    def _play(self, speaker, name: str) -> None:
        channels = max(1, int(getattr(speaker, "channels", 2) or 2))
        with speaker.player(samplerate=RATE, channels=channels, blocksize=BLOCK * 8) as player:
            self._set(name)
            print(f"[LOCAL] 本机中置：在 {name} 上播放 / the PC's centre plays on {name}", flush=True)
            self.core.jump()
            while not self.stop.is_set():
                if self.wake.is_set():           # switched off, or another device chosen
                    self.wake.clear()
                    if not self.on or (self.choice and self.choice != name):
                        break
                if self.captured() == name:      # Windows now captures this very device: echo
                    break
                pad = player.currentpadding
                if pad > TARGET_PAD:
                    time.sleep(min(0.02, (pad - TARGET_PAD) / RATE))
                    continue
                heard_ms = self.clock() * 1000.0 + pad * 1000.0 / RATE
                block = self.core.render(BLOCK, self.timeline(heard_ms))
                self.playing = self.core.head is not None
                write_block(player, block, channels)
        self._set(None)
