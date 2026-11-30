"""A self-signed TLS certificate for the page on the LAN, made with the standard library only.

Why https at all: phones only give a page the browser's audio thread (AudioWorklet) in a "secure context",
and a page from http://192.168.x.x is not one.  On that thread playback no longer stalls when the page is
busy, and its clock is exact - so devices stay in step more closely.

The certificate is not signed by anyone a phone trusts, so the browser warns once per device ("not private"
-> Advanced -> Proceed).  It is made here, with RSA arithmetic and hand-written DER, so the program needs no
extra package (and no OpenSSL) on the PC.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import ipaddress
import json
import secrets
import ssl
import time
from pathlib import Path

VALID_DAYS = 397                # browsers reject server certificates valid for longer than 398 days
RENEW_DAYS = 360                # make a new one before it runs out
_SMALL_PRIMES = [p for p in range(3, 2000, 2) if all(p % d for d in range(3, int(p ** 0.5) + 1, 2))]


# ---------------------------------------------------------------------------- DER
def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _len(len(body)) + body


def _int(v: int) -> bytes:
    return _tlv(0x02, v.to_bytes(v.bit_length() // 8 + 1, "big"))     # always room for a 0 sign byte


def _seq(*parts: bytes) -> bytes:
    return _tlv(0x30, b"".join(parts))


def _oid(dotted: str) -> bytes:
    nums = [int(x) for x in dotted.split(".")]
    body = bytes([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.append(0x80 | (n & 0x7F))
            n >>= 7
        body += bytes(reversed(chunk))
    return _tlv(0x06, body)


def _time(t: datetime.datetime) -> bytes:
    if t.year < 2050:
        return _tlv(0x17, t.strftime("%y%m%d%H%M%SZ").encode())      # UTCTime
    return _tlv(0x18, t.strftime("%Y%m%d%H%M%SZ").encode())          # GeneralizedTime


def _name(cn: str) -> bytes:
    return _seq(_tlv(0x31, _seq(_oid("2.5.4.3"), _tlv(0x0C, cn.encode()))))


def _pem(kind: str, der: bytes) -> str:
    b64 = base64.b64encode(der).decode()
    return f"-----BEGIN {kind}-----\n" + "\n".join(b64[i:i + 64] for i in range(0, len(b64), 64)) + \
           f"\n-----END {kind}-----\n"


# ---------------------------------------------------------------------------- RSA
def _probable_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int, e: int) -> int:
    while True:
        c = secrets.randbits(bits) | (3 << (bits - 2)) | 1                # top two bits set: n has exactly 2*bits
        if (c - 1) % e and _probable_prime(c):
            return c


def rsa_key(bits: int = 2048) -> dict[str, int]:
    e = 65537
    while True:
        p, q = _prime(bits // 2, e), _prime(bits // 2, e)
        if p != q:
            break
    n, phi = p * q, (p - 1) * (q - 1)
    d = pow(e, -1, phi)
    return {"n": n, "e": e, "d": d, "p": p, "q": q}


def _sign(key: dict[str, int], data: bytes) -> bytes:
    """RSASSA-PKCS1-v1_5 with SHA-256."""
    digest_info = _seq(_seq(_oid("2.16.840.1.101.3.4.2.1"), b"\x05\x00"), _tlv(0x04, hashlib.sha256(data).digest()))
    k = (key["n"].bit_length() + 7) // 8
    em = b"\x00\x01" + b"\xff" * (k - 3 - len(digest_info)) + b"\x00" + digest_info
    return pow(int.from_bytes(em, "big"), key["d"], key["n"]).to_bytes(k, "big")


def _private_key_der(key: dict[str, int]) -> bytes:
    n, e, d, p, q = key["n"], key["e"], key["d"], key["p"], key["q"]
    return _seq(_int(0), _int(n), _int(e), _int(d), _int(p), _int(q),
                _int(d % (p - 1)), _int(d % (q - 1)), _int(pow(q, -1, p)))


# ---------------------------------------------------------------------------- certificate
def make_certificate(ips: list[str], key: dict[str, int] | None = None,
                     now: datetime.datetime | None = None) -> tuple[str, str]:
    """(certificate PEM, private key PEM) for "localhost" and the given IP addresses."""
    key = key or rsa_key()
    now = now or datetime.datetime.now(datetime.timezone.utc)
    sha256_rsa = _seq(_oid("1.2.840.113549.1.1.11"), b"\x05\x00")
    spki = _seq(_seq(_oid("1.2.840.113549.1.1.1"), b"\x05\x00"),
                _tlv(0x03, b"\x00" + _seq(_int(key["n"]), _int(key["e"]))))
    names = _tlv(0x82, b"localhost")
    for ip in ips:
        names += _tlv(0x87, ipaddress.ip_address(ip).packed)
    extensions = _tlv(0xA3, _seq(
        _seq(_oid("2.5.29.17"), _tlv(0x04, _seq(names))),                                  # subjectAltName
        _seq(_oid("2.5.29.19"), b"\x01\x01\xff", _tlv(0x04, _seq())),                      # basicConstraints CA:FALSE
        _seq(_oid("2.5.29.37"), _tlv(0x04, _seq(_oid("1.3.6.1.5.5.7.3.1")))),              # extKeyUsage serverAuth
    ))
    tbs = _seq(_tlv(0xA0, _int(2)), _int(secrets.randbits(63) | 1), sha256_rsa,
               _name("StereoBridge (this PC)"),
               _seq(_time(now - datetime.timedelta(days=1)), _time(now + datetime.timedelta(days=VALID_DAYS))),
               _name("StereoBridge (this PC)"), spki, extensions)
    cert = _seq(tbs, sha256_rsa, _tlv(0x03, b"\x00" + _sign(key, tbs)))
    return _pem("CERTIFICATE", cert), _pem("RSA PRIVATE KEY", _private_key_der(key))


def ensure_certificate(folder: Path, ips: list[str]) -> tuple[Path, Path]:
    """The certificate and key files in `folder`, made (again) when missing, about to expire, or not
    covering the PC's current addresses.  A new certificate means one more browser warning per device, so
    an existing one is kept as long as it is good."""
    cert, key = folder / "stereobridge-cert.pem", folder / "stereobridge-key.pem"
    meta = folder / "stereobridge-cert.json"
    try:
        info = json.loads(meta.read_text("utf-8"))
        fresh = time.time() - float(info["created"]) < RENEW_DAYS * 86400
        if fresh and set(ips) <= set(info["ips"]) and cert.is_file() and key.is_file():
            return cert, key
    except (OSError, ValueError, KeyError, TypeError):
        pass
    cert_pem, key_pem = make_certificate(ips)
    key.write_text(key_pem, "utf-8")
    cert.write_text(cert_pem, "utf-8")
    meta.write_text(json.dumps({"created": time.time(), "ips": sorted(set(ips))}), "utf-8")
    return cert, key


def server_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(str(cert), str(key))
    return ctx
