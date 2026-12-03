"""The media player's audio is advanced by the A/V figure automatically (player_sync.py): VLC through its web
interface, mpv through its IPC pipe; the service keeps the password away from the control pages."""
import base64
import http.server
import json
import os
import sys
import threading
from urllib.parse import parse_qs, urlparse

import pytest

import player_sync as ps
import server as srv
from test_server_logic import connect, make, run


class FakeVlc:
    """VLC's web interface: /requests/status.xml with Basic auth (empty user, the password)."""

    def __init__(self, password="pw", delay=0.0):
        self.password, self.delay, self.commands = password, delay, []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                if auth != "Basic " + base64.b64encode(f":{fake.password}".encode()).decode():
                    self.send_response(401)
                    self.end_headers()
                    return
                q = parse_qs(urlparse(self.path).query)
                if q.get("command") == ["audiodelay"]:
                    fake.delay = float(q["val"][0])
                    fake.commands.append(fake.delay)
                body = f"<root><audiodelay>{fake.delay}</audiodelay><state>playing</state></root>".encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_vlc_gets_its_audio_advanced_and_is_left_alone_when_it_already_is():
    vlc = FakeVlc()
    try:
        assert ps.vlc_apply(vlc.port, "pw", -0.85) == "ok" and vlc.delay == -0.85   # audio 850 ms earlier
        assert ps.vlc_apply(vlc.port, "pw", -0.86) == "ok" and len(vlc.commands) == 1  # within 20 ms: no resync
        vlc.delay = 0.0                                                            # a new file: VLC reset it
        assert ps.vlc_apply(vlc.port, "pw", -0.86) == "ok" and vlc.delay == -0.86
        assert ps.vlc_apply(vlc.port, "wrong", -0.86) == "auth"
        assert ps.vlc_apply(vlc.port, "", -0.86) == "auth"
    finally:
        vlc.close()
    assert ps.vlc_apply(vlc.port, "pw", -0.86) == "off"                            # VLC not running


@pytest.mark.skipif(sys.platform != "win32", reason="mpv's IPC is a named pipe on Windows")
def test_mpv_gets_its_audio_delay_through_its_pipe():
    from multiprocessing.connection import Listener
    pipe = rf"\\.\pipe\sb-test-{os.getpid()}"
    got = []
    with Listener(pipe, family="AF_PIPE") as listener:
        def serve():
            with listener.accept() as conn:
                got.append(conn.recv_bytes())
        t = threading.Thread(target=serve, daemon=True)
        t.start()
        assert ps.mpv_apply(pipe, -0.85) == "ok"
        t.join(2)
    msg = json.loads(got[0].decode())
    assert msg == {"command": ["set_property", "audio-delay", -0.85]}
    assert ps.mpv_apply(pipe + "-none", -0.85) == "off"


def test_the_players_follow_the_figure_and_get_their_own_timing_back_when_switched_off():
    vlc = FakeVlc()
    cfg = {"on": True}
    figure = {"ms": 853.0}
    sync = ps.PlayerSync(lambda: figure["ms"], lambda: (cfg["on"], vlc.port, "pw", r"\\.\pipe\sb-none"))
    try:
        sync.tick()
        assert vlc.delay == -0.85 and sync.status == {"vlc": "ok", "mpv": "off"} and sync.applied_ms == 850
        figure["ms"] = 1003.0                                                      # the buffer was raised
        sync.tick()
        assert vlc.delay == -1.0
        cfg["on"] = False
        sync.tick()
        assert vlc.delay == 0.0 and sync.applied_ms is None
    finally:
        vlc.close()


def test_the_service_keeps_the_password_and_never_shows_it(tmp_path):
    async def go():
        b = make()
        ctl, _ = await connect(b, "10.0.60.1", "CONTROL")
        await b.handle_set({"vlc_password": "secret", "vlc_port": 8181, "player_sync": True})
        assert b.settings.vlc_password == "secret" and b.settings.vlc_port == 8181
        st = b.state_payload()
        assert "secret" not in json.dumps(st) and st["settings"]["vlc_password_set"] is True
        assert st["players"]["on"] is True and "vlc" in st["players"]
        await b.handle_set({"mpv_pipe": "C:/not/a/pipe"})                       # only a local named pipe
        assert b.settings.mpv_pipe == ps.MPV_PIPE
        again = srv.Settings()
        again.apply(b.settings.to_dict())
        assert again.vlc_password == "secret"                                     # kept in the settings file
    run(go())
