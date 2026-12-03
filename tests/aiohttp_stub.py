"""A tiny stand-in for aiohttp used ONLY when the real package is not installed (test machines
without network).  It exposes just what server.py touches, and lets tests attach a fake
WebSocket transport (a Playwright WebSocketRoute, or an in-memory fake) to the real handle_ws."""
from __future__ import annotations

import asyncio
import contextvars
import json
import sys
import types


class WSMsgType:
    TEXT = 1
    BINARY = 2
    CLOSE = 8
    ERROR = 258


class _Msg:
    def __init__(self, type_, data):
        self.type = type_
        self.data = data


NEXT_TRANSPORT: contextvars.ContextVar = contextvars.ContextVar("sb_transport", default=None)


class WebSocketResponse:
    """transport must provide: send(str|bytes) coroutine/func and close() coroutine/func."""

    def __init__(self, heartbeat=None, max_msg_size=None, compress=True, **_ignored):
        self.closed = False
        self.transport = NEXT_TRANSPORT.get()
        if self.transport is not None:
            self.transport.ws = self          # lets a test feed messages into this socket
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.max_msg_size = max_msg_size
        self.compress = compress

    async def prepare(self, request):
        return self

    def feed_text(self, text: str) -> None:
        if len(text) <= (self.max_msg_size or 1 << 30):
            self.inbox.put_nowait(_Msg(WSMsgType.TEXT, text))

    def feed_close(self) -> None:
        self.closed = True
        self.inbox.put_nowait(None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.inbox.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def _send(self, payload):
        if self.closed:
            raise ConnectionResetError("closed")
        res = self.transport.send(payload)
        if asyncio.iscoroutine(res):
            await res

    async def send_json(self, obj):
        await self._send(json.dumps(obj))

    async def send_str(self, text):
        await self._send(str(text))

    async def send_bytes(self, data):
        await self._send(bytes(data))

    async def close(self):
        if not self.closed:
            self.closed = True
            self.inbox.put_nowait(None)
            res = self.transport.close() if self.transport else None
            if asyncio.iscoroutine(res):
                await res


class _Anything:
    def __init__(self, *a, **k):
        self.router = types.SimpleNamespace(add_get=lambda *a, **k: None, add_static=lambda *a, **k: None)
        self.on_startup, self.on_cleanup = [], []


class FileResponse(_Anything):
    pass


class Response:
    def __init__(self, body=None, content_type=None, headers=None, **_ignored):
        self.body, self.content_type, self.headers = body, content_type, headers or {}


def json_response(data, headers=None, **_ignored):
    r = Response(body=json.dumps(data).encode(), content_type="application/json", headers=headers)
    r.data = data
    return r


class HTTPNotFound(Exception):
    pass


def install() -> bool:
    """Replace aiohttp by this stub for the test run (tests exercise the bridge logic, not HTTP).

    Using the stub even when the real package is installed keeps the tests identical on every machine.
    """
    for name in [n for n in sys.modules if n == "aiohttp" or n.startswith("aiohttp.")]:
        del sys.modules[name]
    for name in ("server",):
        sys.modules.pop(name, None)
    web = types.ModuleType("aiohttp.web")
    web.WebSocketResponse = WebSocketResponse
    web.Request = type("Request", (), {})
    web.Response = Response
    web.json_response = json_response
    web.HTTPNotFound = HTTPNotFound
    web.FileResponse = FileResponse
    web.Application = _Anything
    web.run_app = lambda *a, **k: None
    mod = types.ModuleType("aiohttp")
    mod.WSMsgType = WSMsgType
    mod.web = web
    sys.modules["aiohttp"] = mod
    sys.modules["aiohttp.web"] = web
    return True
