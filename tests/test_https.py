"""The https page: a self-signed certificate made with the standard library (tls.py), and what the service
tells the devices about it."""
import asyncio
import json
import socket
import ssl
import threading
import time

import server as srv
import tls
from test_server_logic import connect, make, run


def handshake(cert, key, server_hostname):
    """A real TLS handshake against the certificate, with full verification (as a browser that trusts it)."""
    ctx = tls.server_context(cert, key)
    lsock = socket.socket()
    lsock.bind(("127.0.0.1", 0))
    lsock.listen(1)

    def serve():
        c, _ = lsock.accept()
        try:
            with ctx.wrap_socket(c, server_side=True) as s:
                s.sendall(b"ok")
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    client = ssl.create_default_context()
    client.load_verify_locations(str(cert))
    try:
        with client.wrap_socket(socket.create_connection(lsock.getsockname()), server_hostname=server_hostname) as s:
            return s.recv(2)
    finally:
        lsock.close()


def test_certificate_is_valid_for_localhost_and_the_lan_addresses(tmp_path):
    cert, key = tls.ensure_certificate(tmp_path, ["192.168.137.1", "10.0.0.7"])
    assert handshake(cert, key, "localhost") == b"ok"
    assert handshake(cert, key, "192.168.137.1") == b"ok"          # the address the phones open
    try:
        handshake(cert, key, "192.168.1.99")                        # not in the certificate: refused
        raise AssertionError("a foreign address was accepted")
    except ssl.SSLCertVerificationError:
        pass


def test_certificate_is_kept_until_it_must_change(tmp_path):
    cert, _ = tls.ensure_certificate(tmp_path, ["192.168.137.1", "10.0.0.7"])
    first = cert.read_bytes()
    tls.ensure_certificate(tmp_path, ["10.0.0.7"])                  # fewer addresses: same certificate (no new warning)
    assert cert.read_bytes() == first
    tls.ensure_certificate(tmp_path, ["10.0.0.7", "192.168.50.2"])  # a new network address: a new certificate
    second = cert.read_bytes()
    assert second != first
    meta = tmp_path / "stereobridge-cert.json"
    info = json.loads(meta.read_text("utf-8"))
    info["created"] = time.time() - (tls.RENEW_DAYS + 1) * 86400     # about to expire: renewed
    meta.write_text(json.dumps(info), "utf-8")
    tls.ensure_certificate(tmp_path, ["10.0.0.7"])
    assert cert.read_bytes() != second


def test_join_links_open_the_https_page_when_it_is_served(monkeypatch):
    monkeypatch.setattr(srv, "private_ips", lambda: ["192.168.137.1"])
    assert srv.join_urls("0.0.0.0", 8765, 8766) == ["https://192.168.137.1:8766/"]
    assert srv.join_urls("0.0.0.0", 8765, 0) == ["http://192.168.137.1:8765/"]
    assert srv.join_urls("127.0.0.1", 8765, 8766) == []


def test_devices_learn_the_https_port_and_report_their_audio_path():
    async def go():
        b = make()
        b.https_port = 8766
        dev, _ = await connect(b, "10.0.30.1", "FL")
        assert dev.msgs("hello")[0]["https_port"] == 8766
        dev.say(type="stats", rtt=3, ahead=300, glitches=0, state="x",
                diag={"sr": 48000, "buf": 128, "eng": "worklet"})
        await asyncio.sleep(0.02)
        assert next(iter(b.clients)).diag["eng"] == "worklet"
    run(go())
