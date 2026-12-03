"""Advance the media player's audio by the A/V figure, automatically.

The devices sound a fixed time after the PC plays a sample (shared buffer + offsets + capture): the picture on
the PC screen is that much early.  Nothing can make the captured sound earlier, so the player has to play its
audio that much ahead - what VLC's J key (or mpv's Ctrl+-) does by hand.  Here it is set directly and kept
there while the figure changes, every couple of seconds (a player resets it for a new file or a restart):

- VLC through its own web interface (Lua HTTP), which must be switched on in VLC with a password once;
- mpv through its JSON IPC pipe (`input-ipc-server=\\\\.\\pipe\\mpvsocket` in mpv.conf).

Only players on this PC (127.0.0.1) are touched.  Browser videos cannot be reached this way.
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Callable

MPV_PIPE = r"\\.\pipe\mpvsocket"
VLC_PORT = 8080
TOLERANCE_S = 0.02                     # a player already within 20 ms is left alone (each change resyncs it)
EVERY_S = 2.0


def vlc_request(port: int, password: str, query: str = "", timeout: float = 0.5) -> str:
    """One request to VLC's web interface (status.xml), returning the body.  Raises PermissionError on a
    wrong / missing password and OSError when VLC (or its web interface) is not running."""
    url = f"http://127.0.0.1:{port}/requests/status.xml" + (f"?{query}" if query else "")
    req = urllib.request.Request(url)
    req.add_header("Authorization", "Basic " + base64.b64encode(f":{password}".encode("utf-8")).decode("ascii"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise PermissionError("wrong password") from exc
        raise OSError(str(exc)) from exc


def vlc_delay(body: str) -> float | None:
    m = re.search(r"<audiodelay>\s*([-0-9.eE]+)\s*</audiodelay>", body)
    return float(m.group(1)) if m else None


def vlc_apply(port: int, password: str, seconds: float) -> str:
    """Make VLC's audio delay `seconds` (negative = audio earlier).  Returns ok | auth | off."""
    if not password:
        return "auth"                               # VLC refuses its web interface without one
    try:
        cur = vlc_delay(vlc_request(port, password))
        if cur is None or abs(cur - seconds) > TOLERANCE_S:
            vlc_request(port, password, f"command=audiodelay&val={seconds:.3f}")
        return "ok"
    except PermissionError:
        return "auth"
    except OSError:
        return "off"


def mpv_apply(pipe: str, seconds: float) -> str:
    """Set mpv's audio-delay through its IPC pipe.  Returns ok | off."""
    try:
        with open(pipe, "r+b", buffering=0) as f:
            f.write((json.dumps({"command": ["set_property", "audio-delay", round(seconds, 3)]}) + "\n").encode())
        return "ok"
    except OSError:
        return "off"


class PlayerSync:
    """figure(): the A/V figure in ms (how far the players must advance their audio), or None.
    config(): (on, vlc_port, vlc_password, mpv_pipe)."""

    def __init__(self, figure: Callable[[], float | None], config: Callable[[], tuple[bool, int, str, str]]):
        self.figure, self.config = figure, config
        self.status = {"vlc": "off", "mpv": "off"}
        self.applied_ms: float | None = None
        self.was_on = False
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, daemon=True, name="PlayerSync")
            self.thread.start()

    def close(self) -> None:
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(1.5)

    def tick(self) -> None:
        on, port, password, pipe = self.config()
        if not on:
            if self.was_on:                         # switched off: hand the players back their own timing
                vlc_apply(port, password, 0.0)
                mpv_apply(pipe, 0.0)
                self.was_on, self.applied_ms = False, None
            self.status = {"vlc": "off", "mpv": "off"}
            return
        ms = self.figure()
        if ms is None:
            return
        ms = round(ms / 10.0) * 10.0                # 10 ms steps: capture jitter does not resync the player
        seconds = -ms / 1000.0
        self.status = {"vlc": vlc_apply(port, password, seconds), "mpv": mpv_apply(pipe, seconds)}
        self.applied_ms, self.was_on = ms, True

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception as exc:                # never let a player take the service down
                print(f"[WARN] player sync: {exc}", flush=True)
            self.wake.wait(EVERY_S)
            self.wake.clear()
