"""StereoBridge 4.0 core: channel routing, packing, clock mapping and calibration math.

Everything here is pure NumPy (no Windows, no network), so it can be unit-tested anywhere.

Roles / logical output channels
-------------------------------
FL, FR  front left / front right     (e.g. iPhone, Android phone)
SL, SR  surround (rear) left / right (e.g. one tablet playing both, role "REAR")
FL+FR   one device playing both front channels as a stereo pair (role "FRONT", e.g. a laptop or TV speaker)
FC      optional front centre        (the real centre channel of 5.1 / 7.1)
LFE     optional subwoofer           (the real LFE channel of 5.1 / 7.1, plus - with bass management -
                                      the bass below 120 Hz of the main channels; low-passed at 120 Hz)

What counts as "real" surround
------------------------------
Only channels that Windows itself delivers.  A 4-channel (quadraphonic), 6-channel (5.1) or
8-channel (7.1) loopback is real.  A plain stereo loopback is NOT: the rear channels stay
silent and the UI says so.  Nothing in this module derives rear channels from L-R,
phase tricks or reverb.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

RATE = 48_000
ROLES = ("FL", "FR", "SL", "SR")                 # column order of the routed 4-channel block
ROLE_INDEX = {name: i for i, name in enumerate(ROLES)}
CENTER = "FC"                                    # optional 5th output: the real front-centre channel
SUB = "LFE"                                      # optional 6th output: the subwoofer
ALL_ROLES = ROLES + (CENTER, SUB)                # column order of the routed 6-column block
ALL_INDEX = {name: i for i, name in enumerate(ALL_ROLES)}
SQRT_HALF = 0.70710678                           # -3 dB, the standard downmix coefficient
CROSSOVER_HZ = 120.0                             # subwoofer low-pass / bass-management crossover

# Windows interleaves WASAPI channels in ascending speaker-mask-bit order.
WINDOWS_LAYOUTS = {
    4: ("FL", "FR", "BL", "BR"),                                   # Quadraphonic
    6: ("FL", "FR", "FC", "LFE", "BL", "BR"),                      # 5.1 (back or side surrounds)
    8: ("FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"),          # 7.1
}


# --------------------------------------------------------------------------------------
# Source description
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceInfo:
    channels: int
    layout: str          # mono | stereo | quad | 5.1 | 7.1 | unsupported
    real_surround: bool  # True only for 4 / 6 / 8 channel input from Windows
    note: str            # Chinese (the original UI language)
    note_en: str = ""    # English; the page shows it when its language is English

    @property
    def has_lfe(self) -> bool:
        return self.channels in (6, 8)

    def to_dict(self) -> dict:
        return {
            "channels": self.channels,
            "layout": self.layout,
            "real_surround": self.real_surround,
            "note": self.note,
            "note_en": self.note_en or self.note,
            "lfe": self.has_lfe,
            # Always spelled out, so the UI can never mislabel a plain 4.0 bed as Dolby Atmos.
            "format": "PCM 声道型 4.0",
            "atmos": False,
        }


_STEREO_NOTE = ("电脑当前输出的只是普通立体声，没有真实的后置声道：前左/前右正常播放，"
                "后左/后右不会有声音（这里不会用 L-R 之类的算法伪造环绕声）。"
                "请在 Windows「声音 → 播放设备 → 配置扬声器」选择 4.0（四声道）/5.1/7.1，"
                "并让游戏或播放器输出多声道。")


_STEREO_NOTE_EN = ("The PC is only playing plain stereo, so there are no real rear channels: front left/right "
                   "play normally, rear left/right stay silent (nothing is faked from L-R or similar tricks). "
                   "In Windows Sound settings, configure the playback device as Quadraphonic / 5.1 / 7.1 and "
                   "let the game or player output multi-channel audio.")

_NOTES = {
    4: ("Windows 提供真实 4.0（四声道）输入。", "Windows delivers real 4.0 (quadraphonic) audio."),
    6: ("Windows 提供真实 5.1 输入，已提取环绕声道作为 SL/SR，LFE 可送往低音炮。",
        "Windows delivers real 5.1 audio: the surround channels play as SL/SR, LFE can go to a subwoofer."),
    8: ("Windows 提供真实 7.1 输入，已提取后置/侧环绕作为 SL/SR，LFE 可送往低音炮。",
        "Windows delivers real 7.1 audio: back/side surrounds play as SL/SR, LFE can go to a subwoofer."),
    2: (_STEREO_NOTE, _STEREO_NOTE_EN),
    1: ("电脑输出是单声道，没有后置声道。", "The PC output is mono: there are no rear channels."),
}


def classify(channels: int, note: str | None = None, note_en: str | None = None) -> SourceInfo:
    layout = {4: "quad", 6: "5.1", 8: "7.1", 2: "stereo", 1: "mono"}.get(channels, "unsupported")
    zh, en = _NOTES.get(channels, (f"不支持的 {channels} 声道布局，只使用前两个声道作为 FL/FR，后置无声。",
                                   f"Unsupported {channels}-channel layout: only the first two channels are "
                                   "used as FL/FR, the rear stays silent."))
    if note is not None:                        # a caller-supplied note replaces both languages
        zh, en = note, (note_en or note)
    return SourceInfo(channels, layout, channels in (4, 6, 8), zh, en)


# --------------------------------------------------------------------------------------
# Routing:  N captured channels  ->  FL, FR, SL, SR
# --------------------------------------------------------------------------------------
def mixing_matrix(channels: int, *, center_mix: bool = True, lfe_mix: bool = False,
                  fold_side: bool = True, normalize: bool = True) -> np.ndarray:
    """Return a (channels x 4) matrix; routed = frames @ matrix.

    * 4 ch (FL FR BL BR): straight copy.
    * 6 ch (FL FR FC LFE BL BR): BL/BR -> SL/SR directly.  The centre is folded into FL/FR at
      -3 dB (otherwise movie dialogue would vanish in a 4.0 system); LFE is dropped by default
      (phones cannot reproduce it).
    * 8 ch (... BL BR SL SR): BL/BR -> SL/SR directly, the side channels are folded in at -3 dB.
    * Everything is scaled together when a row would exceed full scale, so the balance between
      the four outputs is never changed.
    """
    m = np.zeros((channels, 4), dtype=np.float64)
    if channels == 1:
        m[0, 0] = m[0, 1] = 1.0                      # mono -> both fronts, rear stays silent
    elif channels == 2:
        m[0, 0] = 1.0
        m[1, 1] = 1.0                                # rear stays silent: NOT synthesised
    elif channels == 4:
        for i in range(4):
            m[i, i] = 1.0
    elif channels in (6, 8):
        m[0, 0] = 1.0
        m[1, 1] = 1.0
        if center_mix:
            m[2, 0] = m[2, 1] = SQRT_HALF
        if lfe_mix:
            m[3, 0] = m[3, 1] = SQRT_HALF
        m[4, 2] = 1.0
        m[5, 3] = 1.0
        if channels == 8 and fold_side:
            m[6, 2] = SQRT_HALF
            m[7, 3] = SQRT_HALF
    elif channels > 2:
        m[0, 0] = 1.0
        m[1, 1] = 1.0
    if normalize:
        norm = float(np.abs(m).sum(axis=0).max())
        if norm > 1.0:
            m /= norm
    return m


def route(frames: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """frames: (n, channels) float -> (n, 4) float32 in ROLES order."""
    if frames.ndim != 2 or frames.shape[1] != matrix.shape[0]:
        raise ValueError(f"expected frames x {matrix.shape[0]}, got {frames.shape}")
    return (frames @ matrix).astype(np.float32)


def lfe_channel(frames: np.ndarray) -> np.ndarray:
    """The real LFE (subwoofer) channel of a 5.1 / 7.1 capture (column 3); silence for every other layout."""
    if frames.ndim == 2 and frames.shape[1] in (6, 8):
        return frames[:, 3].astype(np.float32)
    return np.zeros(len(frames), dtype=np.float32)


_MAINS = {n: [i for i, name in enumerate(layout) if name != "LFE"]      # every column except the LFE
          for n, layout in WINDOWS_LAYOUTS.items() if "LFE" in layout}


def main_bass(frames: np.ndarray) -> np.ndarray:
    """Bass management input: the average of every main (non-LFE) channel Windows delivers.

    Low-passed afterwards, this is the part of the music small speakers cannot reproduce - what an AV
    receiver sends to the subwoofer ("bass redirection").  It only re-routes frequencies that really are in
    the source; nothing is synthesised.  An average never exceeds the loudest channel, so it cannot overload."""
    if frames.ndim != 2 or not frames.shape[1]:
        return np.zeros(len(frames), dtype=np.float32)
    mains = frames[:, _MAINS[frames.shape[1]]] if frames.shape[1] in _MAINS else frames
    return mains.mean(axis=1).astype(np.float32)


def _butter2_lowpass(cutoff: float, rate: int) -> tuple[tuple[float, float, float], tuple[float, float]]:
    """2nd-order Butterworth low-pass (RBJ cookbook, Q = 1/sqrt(2)): (b0, b1, b2), (a1, a2)."""
    w0 = 2.0 * np.pi * cutoff / rate
    alpha = np.sin(w0) / (2.0 * SQRT_HALF)
    cw = np.cos(w0)
    a0 = 1.0 + alpha
    b = ((1.0 - cw) / 2.0 / a0, (1.0 - cw) / a0, (1.0 - cw) / 2.0 / a0)
    a = (-2.0 * cw / a0, (1.0 - alpha) / a0)
    return b, a


class LowPass:
    """Linkwitz-Riley 4th-order low-pass (two cascaded Butterworth stages) for the subwoofer channel.

    A per-sample IIR loop in Python would cost ~2 ms per 20 ms block, so the filter's impulse response is
    computed once (it has decayed below -200 dB within the 2048 taps used) and applied by FFT overlap-add:
    exact to float precision, vectorised, a few tens of microseconds per block."""

    def __init__(self, cutoff: float = CROSSOVER_HZ, rate: int = RATE, taps: int = 2048):
        b, a = _butter2_lowpass(cutoff, rate)
        ir = np.zeros(taps)
        ir[0] = 1.0
        for _ in range(2):                                  # cascade two identical biquads
            y = np.zeros(taps)
            x1 = x2 = y1 = y2 = 0.0
            for i, x0 in enumerate(ir):
                y0 = b[0] * x0 + b[1] * x1 + b[2] * x2 - a[0] * y1 - a[1] * y2
                y[i] = y0
                x2, x1, y2, y1 = x1, x0, y1, y0
            ir = y
        self.ir = ir
        self.taps = taps
        self.tail = np.zeros(taps - 1)
        self._spectra: dict[int, np.ndarray] = {}

    def reset(self) -> None:
        self.tail[:] = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        if not n:
            return np.zeros(0, dtype=np.float32)
        full = n + self.taps - 1
        size = 1 << (full - 1).bit_length()
        spec = self._spectra.get(size)
        if spec is None:
            spec = self._spectra[size] = np.fft.rfft(self.ir, size)
        y = np.fft.irfft(np.fft.rfft(np.asarray(x, dtype=np.float64), size) * spec, size)[:full]
        y[:self.taps - 1] += self.tail
        self.tail = y[n:].copy()
        return y[:n].astype(np.float32)


def center_channel(frames: np.ndarray) -> np.ndarray:
    """The real front-centre channel of a 5.1 / 7.1 capture (column 2); silence for every other layout.

    Nothing is synthesised: with a stereo or quad source there is no centre, so the FC device is silent
    (it is NOT fed from L+R)."""
    if frames.ndim == 2 and frames.shape[1] in (6, 8):
        return frames[:, 2].astype(np.float32)
    return np.zeros(len(frames), dtype=np.float32)


# --------------------------------------------------------------------------------------
# Extension point for future spatial formats (Dolby Atmos etc.)
# --------------------------------------------------------------------------------------
class SpatialRenderer:
    """Turns captured audio into the four routed channels.

    A future renderer for object-based audio (for example Dolby Atmos) can subclass this and be
    passed to StereoBridge.  Nothing here decodes Atmos: Windows loopback only exposes the
    already-rendered speaker bed, and Atmos decoding/rendering needs licensed components.
    Therefore `is_dolby_atmos` is False for every renderer in this file and the UI shows
    "PCM 声道型 4.0".
    """
    name = "base"
    is_dolby_atmos = False

    def render(self, frames: np.ndarray, source: SourceInfo,
               split_center: bool = False, split_lfe: bool = False) -> np.ndarray:  # pragma: no cover
        raise NotImplementedError

    def center(self, frames: np.ndarray) -> np.ndarray:
        """Front-centre channel for a dedicated FC device (silence when the source has none)."""
        return center_channel(frames)

    def sub(self, frames: np.ndarray, bass_redirect: bool = True) -> np.ndarray:
        """Subwoofer feed BEFORE the low-pass: the real LFE channel, plus the main channels' bass when
        bass management is on."""
        out = lfe_channel(frames)
        if bass_redirect:
            out = out + main_bass(frames)
        return out

    def describe(self) -> dict:
        return {"renderer": self.name, "dolby_atmos": self.is_dolby_atmos}


class ChannelBedRenderer(SpatialRenderer):
    """Plain channel-bed 4.0 renderer: real Windows channels in, FL/FR/SL/SR out."""
    name = "channel-bed-4.0"

    def __init__(self, **mix_options):
        self.mix_options = mix_options
        self._cache: dict[tuple[int, bool], np.ndarray] = {}

    def matrix(self, channels: int, split_center: bool = False, split_lfe: bool = False) -> np.ndarray:
        """split_center=True: a dedicated FC device plays the centre, so it is NOT folded into FL/FR.
        split_lfe=True: a subwoofer device plays the LFE, so it is not folded in either (--lfe-mix)."""
        key = (channels, split_center, split_lfe)
        if key not in self._cache:
            opts = dict(self.mix_options)
            if split_center:
                opts["center_mix"] = False
            if split_lfe:
                opts["lfe_mix"] = False
            self._cache[key] = mixing_matrix(channels, **opts)
        return self._cache[key]

    def render(self, frames: np.ndarray, source: SourceInfo, split_center: bool = False,
               split_lfe: bool = False) -> np.ndarray:
        return route(frames, self.matrix(frames.shape[1], split_center, split_lfe))


# --------------------------------------------------------------------------------------
# Click / distortion protection (runs on every 20 ms block, vectorised over the 6 outputs)
# --------------------------------------------------------------------------------------
SOFT_KNEE = 0.9


def soft_clip(x: np.ndarray, knee: float = SOFT_KNEE) -> np.ndarray:
    """In place: identity below `knee`, smooth tanh saturation above it, never reaching full scale.

    Replaces the hard clip that used to happen in pack_roles(): with per-channel gain and master up to
    150 % each (x2.25), loud content was flat-topped, which phones play back as crackle."""
    a = np.abs(x)
    if float(a.max(initial=0.0)) <= knee:
        return x
    over = a > knee
    room = 1.0 - knee
    x[over] = np.sign(x[over]) * (knee + room * np.tanh((a[over] - knee) / room))
    return x


class GainRamp:
    """Per-channel gain that moves linearly over `ramp` samples when it changes (volume slider, mute),
    instead of jumping at a block boundary - a jump is an audible click ("zipper noise")."""

    def __init__(self, channels: int, ramp: int = 240):
        self.ramp = ramp
        self.current = np.ones(channels, dtype=np.float32)
        self._unity = True                                      # `current` is 1.0 everywhere: nothing to scale

    def process(self, x: np.ndarray, target: np.ndarray) -> np.ndarray:
        if (self.current == target).all():
            if not self._unity:
                x *= target
            return x
        n = len(x)
        r = min(n, self.ramp)
        curve = np.empty((n, len(target)), dtype=np.float32)
        t = (np.arange(1, r + 1, dtype=np.float32) / r)[:, None]
        curve[:r] = self.current + (target - self.current) * t
        curve[r:] = target
        x *= curve
        self.current = np.array(target, dtype=np.float32)
        self._unity = bool((self.current == 1.0).all())
        return x


class Limiter:
    """Peak limiter per channel: transparent below `ceiling`, otherwise lowers that channel's gain
    smoothly (attack ~1 ms, release ~`release_s`) so loud passages are turned down instead of
    being clipped.  soft_clip() remains as the last safety net."""

    def __init__(self, channels: int, ceiling: float = 0.89, release_s: float = 0.25,
                 attack: int = 48, rate: int = RATE):
        self.ceiling = ceiling
        self.release_s = release_s
        self.attack = attack
        self.rate = rate
        self.gain = np.ones(channels, dtype=np.float32)
        self.reduction_db = np.zeros(channels, dtype=np.float32)   # for diagnostics
        self.peak = np.zeros(channels, dtype=np.float32)           # per-channel peak of the block just returned
        self._idle = True                                          # every gain is back at 1.0

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        if not n:
            return x
        peak = np.abs(x).max(axis=0)
        if self._idle and peak.max() <= self.ceiling:
            self.peak = peak
            return x                                            # fast path: nothing to do
        need = np.where(peak > self.ceiling, self.ceiling / np.maximum(peak, 1e-9), 1.0).astype(np.float32)
        release = 1.0 - np.exp(-n / (self.release_s * self.rate))
        new = np.where(need < self.gain, need, self.gain + (need - self.gain) * release).astype(np.float32)
        new = np.minimum(new, 1.0)
        # float32 rounding stops the release a hair below 1.0 (0.9999996), which kept the limiter working on
        # every block for ever after the first loud peak.  Within a third of an int16 step: call it released.
        new[new > 1.0 - 1e-5] = 1.0
        # Every channel moves linearly from its old gain to the new one - within ~1 ms when the gain has
        # to drop (attack), across the whole block when it recovers (release) - all channels in one go.
        g0, g1 = self.gain.astype(np.float64), new.astype(np.float64)
        length = np.where(g1 < g0, min(n, self.attack), n)
        ramp = np.minimum(np.arange(1, n + 1, dtype=np.float64)[:, None], length)
        ramp *= (g1 - g0) / length
        ramp += g0
        x *= ramp.astype(np.float32)
        self.gain = new
        self._idle = bool((new >= 1.0).all())
        if self._idle:
            self.reduction_db = np.zeros(len(new), dtype=np.float32)
        else:
            self.reduction_db = (-20.0 * np.log10(np.maximum(new, 1e-6))).astype(np.float32)
        self.peak = np.abs(x).max(axis=0)
        return x


class Declicker:
    """Removes the step at a block boundary that is known to be discontinuous (Windows delivered nothing
    and silence was inserted, audio resumed, or late blocks were dropped).  The jump between the last
    sample sent and the new first sample is spread over a short raised-cosine, so the waveform stays
    continuous: no "tick" on every pause/resume of the PC's sound."""

    def __init__(self, channels: int, length: int = 192):
        self.last = np.zeros(channels, dtype=np.float32)
        self.fade = (0.5 * (1.0 + np.cos(np.pi * np.arange(length) / length))).astype(np.float32)[:, None]

    def process(self, x: np.ndarray, discontinuous: bool) -> np.ndarray:
        if not len(x):
            return x
        if discontinuous:
            step = self.last - x[0]
            if float(np.abs(step).max()) > 1e-4:
                k = min(len(x), len(self.fade))
                x[:k] += self.fade[:k] * step
        self.last = x[-1].copy()
        return x


# --------------------------------------------------------------------------------------
# Elastic capture buffer:  sound-card clock  ->  PC clock, without holes or drops
# --------------------------------------------------------------------------------------
def _sinc_table(half: int, phases: int, beta: float) -> tuple[np.ndarray, np.ndarray]:
    """Kaiser-windowed sinc interpolation weights, one row per fractional offset p / phases.

    Returns (table (phases + 1, 2 * half), tap offsets -half+1 .. half relative to the sample at or before the
    wanted point).  Row 0 is exactly [0 .. 1 .. 0]: an integer position is copied bit for bit.  With half = 8
    and beta = 6 the response is flat within 0.01 dB up to 18 kHz at every offset, so the tiny, slowly moving
    rate corrections below leave the sound untouched."""
    taps = np.arange(-half + 1, half + 1, dtype=np.float64)
    mu = np.arange(phases + 1, dtype=np.float64)[:, None] / phases
    x = taps[None, :] - mu
    window = np.i0(beta * np.sqrt(np.clip(1.0 - (x / half) ** 2, 0.0, None))) / np.i0(beta)
    w = np.sinc(x) * window
    w /= w.sum(axis=1, keepdims=True)                   # unity gain at DC for every offset
    return w, taps.astype(np.int64)


class ElasticBuffer:
    """Sample FIFO between the loopback reader (paced by the sound card's crystal) and the 20 ms block pacer
    (paced by the PC's clock).

    The two clocks never run at exactly the same speed (typically 10-200 ppm apart) and Windows hands audio
    over with a few ms of jitter, more when the PC is busy.  The old pacer bridged that with whole 20 ms
    blocks: a block that was 12 ms late was replaced by silence, and once 5 blocks had piled up the oldest
    was thrown away.  Every one of those is an audible "tick" on every device, and the pile-up added up to
    80 ms of latency that never went away.

    Here the reader's audio goes into one continuous FIFO.  The pacer takes exactly `n` frames per block,
    reading the FIFO at a rate that is nudged by at most `max_adjust` (0.2 % = 3.5 cents, inaudible) so that
    the fill level stays at `target`: drift is absorbed smoothly, and the latency stays small and constant.
    Only a burst far above the target (after the PC stalled) is cut back at once, as a single seam."""

    def __init__(self, channels: int, target: int, rate: int = RATE, max_adjust: float = 0.002,
                 gain: float = 0.1, smooth: float = 0.05, max_excess: int | None = None,
                 half: int = 8, phases: int = 1024, beta: float = 6.0):
        self.channels = channels
        self.target = int(target)                   # frames buffered ahead of the read position before a pull
        self.rate = rate
        self.max_adjust = max_adjust
        self.gain = gain                            # rate change per second of fill error (0.1: 10 ms -> 0.1 %)
        self.smooth = smooth                        # per-block smoothing of the measured fill level
        self.max_excess = int(max_excess if max_excess is not None else 0.1 * rate)
        self.half = half
        self.phases = phases
        self.table, self.taps = _sinc_table(half, phases, beta)
        self.reset()

    def reset(self) -> None:
        """Empty, with `half - 1` frames of silence as the interpolator's history."""
        self.buf = np.zeros((self.half - 1, self.channels), dtype=np.float32)
        self.pos = float(self.half - 1)             # read position, an index into buf (fractional)
        self.ratio = 1.0
        self.level: float | None = None             # smoothed fill level, frames

    @property
    def fill(self) -> float:
        """Frames buffered ahead of the read position."""
        return len(self.buf) - self.pos

    def push(self, block: np.ndarray) -> None:
        block = np.asarray(block, dtype=np.float32).reshape(-1, self.channels)
        if len(block):
            self.buf = np.concatenate((self.buf, block))

    def pull(self, n: int) -> tuple[np.ndarray, bool] | None:
        """(n frames, skipped) or None when not enough audio is buffered yet (nothing is consumed then).
        skipped: a burst far above the target was cut back, so this block does not continue the last one."""
        skipped = False
        if self.fill - self.target > self.max_excess:
            self.pos += float(int(self.fill - self.target))
            self.level = None
            skipped = True
        fill = self.fill
        level = fill if self.level is None else self.level + (fill - self.level) * self.smooth
        error_s = (level - self.target) / self.rate
        ratio = 1.0 + max(-self.max_adjust, min(self.max_adjust, error_s * self.gain))
        last = self.pos + ratio * (n - 1)
        if int(last) + self.half >= len(self.buf):
            return None
        self.level, self.ratio = level, ratio
        p = self.pos + ratio * np.arange(n, dtype=np.float64)
        base = np.floor(p)
        phase = np.rint((p - base) * self.phases).astype(np.int64)
        idx = base.astype(np.int64)[:, None] + self.taps[None, :]
        out = np.einsum("nt,ntc->nc", self.table[phase], self.buf[idx], dtype=np.float64).astype(np.float32)
        self.pos += ratio * n
        drop = int(self.pos) - (self.half - 1)      # keep `half - 1` frames of history for the next block
        if drop > 0:
            self.buf = self.buf[drop:]
            self.pos -= drop
        return out, skipped

    def flush(self, n: int, fade: int = 192) -> np.ndarray:
        """Underrun: whatever is left, faded out (no click), padded with silence to n frames.  Then empty."""
        out = np.zeros((n, self.channels), dtype=np.float32)
        rest = self.buf[int(round(self.pos)):][:n]
        k = len(rest)
        if k:
            out[:k] = rest
            f = min(k, fade)
            out[k - f:k] *= (0.5 * (1.0 + np.cos(np.pi * (np.arange(1, f + 1) / f))))[:, None].astype(np.float32)
        self.reset()
        return out


# --------------------------------------------------------------------------------------
# Packing
# --------------------------------------------------------------------------------------
def pack_roles(four: np.ndarray, first_frame: int, first_ms: float, roles=None) -> dict[str, bytes]:
    """One packet per receiver role.

    Header (12 bytes, little endian): u32 frame index | f64 source-clock ms.
    FL/FR/SL/SR (and FC / LFE, when the block has a 5th / 6th column) packets carry mono int16.  "REAR" carries
    interleaved int16 [SL0 SR0 SL1 SR1 ...] so one tablet can play both rear channels as a real stereo pair;
    "FRONT" does the same with [FL0 FR0 FL1 FR1 ...] for one device in front.

    roles: build only these packets (the roles that have a listener); None builds every one.
    """
    header = struct.pack("<Id", first_frame & 0xFFFFFFFF, first_ms)
    pcm = np.minimum(four, 1.0)                 # = np.clip(four, -1, 1), which costs twice as much per call
    np.maximum(pcm, -1.0, out=pcm)
    pcm *= 32767
    pcm = pcm.astype("<i2")
    out = {name: header + pcm[:, i].tobytes() for name, i in ALL_INDEX.items()
           if i < pcm.shape[1] and (roles is None or name in roles)}
    for name, left in (("REAR", ROLE_INDEX["SL"]), ("FRONT", ROLE_INDEX["FL"])):
        if roles is None or name in roles:
            out[name] = header + pcm[:, left:left + 2].tobytes()    # two neighbouring columns, row by row
    return out


# --------------------------------------------------------------------------------------
# Source clock:  frame index  ->  server time (ms)
# --------------------------------------------------------------------------------------
class ClockMap:
    """Smoothed mapping from absolute frame index to the server's monotonic clock.

    Individual capture timestamps jitter by a few ms (the OS hands over audio in chunks);
    an exponential average of (ms - frame/rate) removes that jitter.
    """

    def __init__(self, alpha: float = 0.02, rate: int = RATE):
        self.alpha = alpha
        self.rate = rate
        self.offset: float | None = None

    def update(self, frame: int, ms: float) -> None:
        o = ms - frame * 1000.0 / self.rate
        if self.offset is None or abs(o - self.offset) > 50.0:   # first sample, or a real jump: restart
            self.offset = o
        else:
            self.offset += (o - self.offset) * self.alpha

    def ms_at(self, frame: int) -> float | None:
        return None if self.offset is None else self.offset + frame * 1000.0 / self.rate


# --------------------------------------------------------------------------------------
# Test signals
# --------------------------------------------------------------------------------------
def tone(freq: float, seconds: float, amp: float = 0.25, rate: int = RATE) -> np.ndarray:
    n = int(seconds * rate)
    t = np.arange(n) / rate
    sig = amp * np.sin(2 * np.pi * freq * t)
    ramp = min(int(0.01 * rate), n // 2)
    if ramp:
        env = np.ones(n)
        env[:ramp] = np.linspace(0, 1, ramp)
        env[-ramp:] = np.linspace(1, 0, ramp)
        sig *= env
    return sig.astype(np.float32)


def metronome_click(rate: int = RATE, amp: float = 0.45) -> np.ndarray:
    """Metronome tick: 1.8 kHz + 3.6 kHz, 1 ms attack, 12 ms decay.  The sharp onset is what the ear lines
    up across speakers; 1.8 kHz sits where phone speakers are loud."""
    n = int(0.05 * rate)
    t = np.arange(n) / rate
    env = np.exp(-t / 0.012)
    attack = int(0.001 * rate)
    env[:attack] *= np.linspace(0.0, 1.0, attack)
    sig = (np.sin(2 * np.pi * 1800 * t) + 0.4 * np.sin(2 * np.pi * 3600 * t)) / 1.4
    return (amp * sig * env).astype(np.float32)


def metronome_thump(rate: int = RATE, amp: float = 0.6) -> np.ndarray:
    """The subwoofer's metronome beat: a short 80 Hz thump (a tick at 1.8 kHz would not get through)."""
    n = int(0.15 * rate)
    t = np.arange(n) / rate
    env = np.exp(-t / 0.04)
    attack = int(0.002 * rate)
    env[:attack] *= np.linspace(0.0, 1.0, attack)
    return (amp * np.sin(2 * np.pi * 80 * t) * env).astype(np.float32)


def calibration_click(rate: int = RATE, amp: float = 0.6) -> np.ndarray:
    """40 ms Hann-windowed chirp 1.5 -> 6 kHz: sharp correlation peak, audible on phone speakers."""
    dur = 0.040
    n = int(dur * rate)
    t = np.arange(n) / rate
    f0, f1 = 1500.0, 6000.0
    phase = 2 * np.pi * (f0 * t + (f1 - f0) * t * t / (2 * dur))
    return (amp * np.sin(phase) * np.hanning(n)).astype(np.float32)


# --------------------------------------------------------------------------------------
# Calibration math
# --------------------------------------------------------------------------------------
def find_click(mic: np.ndarray, click: np.ndarray, start: int, end: int,
               min_score: float = 8.0) -> tuple[int, float] | None:
    """Locate `click` inside mic[start:end] by cross-correlation.

    Returns (sample index of the click start in `mic`, score) or None when no clear peak
    (score = correlation peak / RMS of the correlation).
    """
    start = max(0, int(start))
    end = min(len(mic), int(end))
    seg = np.asarray(mic[start:end], dtype=np.float64)
    if len(seg) <= len(click):
        return None
    size = 1 << int(np.ceil(np.log2(len(seg) + len(click))))
    corr = np.fft.irfft(np.fft.rfft(seg, size) * np.conj(np.fft.rfft(click.astype(np.float64), size)), size)
    valid = np.abs(corr[: len(seg) - len(click) + 1])
    peak_at = int(np.argmax(valid))
    rms = float(np.sqrt(np.mean(valid ** 2))) + 1e-12
    score = float(valid[peak_at]) / rms
    if score < min_score:
        return None
    return start + peak_at, score


def measure_residuals(mic: np.ndarray, rate: int, t0: float, expected_s: dict[str, float],
                      click: np.ndarray | None = None) -> tuple[dict[str, float], list[str]]:
    """expected_s: channel -> time (server monotonic seconds) at which the click should be heard.

    Returns ({channel: residual seconds}, [channels not detected]).  The residual is how much
    LATER than the nominal time the click arrived (nominal = without any per-channel trim, so the
    residual already contains the trim currently applied).  A constant added by the microphone path
    is common to all channels and is removed by `compute_trims`.
    """
    click = calibration_click(rate) if click is None else click
    residuals: dict[str, float] = {}
    missing: list[str] = []
    for ch, exp in expected_s.items():
        centre = (exp - t0) * rate
        hit = find_click(mic, click, centre - 0.25 * rate, centre + 0.85 * rate)
        if hit is None:
            missing.append(ch)
        else:
            residuals[ch] = hit[0] / rate + t0 - exp
    return residuals, missing


def compute_trims(current_ms: dict[str, float], residual_s: dict[str, float],
                  limit_ms: float = 300.0) -> dict[str, int]:
    """New per-channel trims (ms, integer) that align every measured channel to the group mean.

    A channel that played later than average gets a smaller effective delay (plays earlier).
    Channels that were not measured keep their current trim.
    """
    if not residual_s:
        return {k: int(round(v)) for k, v in current_ms.items()}
    mean = sum(residual_s.values()) / len(residual_s)
    out = {}
    for ch, cur in current_ms.items():
        if ch in residual_s:
            new = cur - (residual_s[ch] - mean) * 1000.0
        else:
            new = cur
        out[ch] = int(round(max(-limit_ms, min(limit_ms, new))))
    return out
