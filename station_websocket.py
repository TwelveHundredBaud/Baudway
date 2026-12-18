"""
Baudway Station - WebSockets, for clients running in a web browser.

Browsers can't open a plain TCP connection, only a WebSocket. When
site.toml's [server] websocket_port is set, the server also listens there:
a browser connects with ws:// (or wss:// through a proxy such as nginx),
and from then on the visitor is served exactly like a C64. The bytes the
C64 would send arrive in the WebSocket's messages; the bytes the server
sends go back as binary messages. Message boundaries mean nothing: both
sides treat it as one stream, as on a modem.

accept() does the WebSocket handshake (RFC 6455) and hands back a reader and
writer that look like asyncio's, so the server's connection code doesn't
care which kind of connection it has.
"""

import asyncio
import base64
import hashlib
import struct

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_HEAD = 8192                 # the HTTP request that opens a WebSocket
MAX_MESSAGE = 6 << 20           # a message from the browser (lines; an upload's is long)

CONT, TEXT, BINARY, CLOSE, PING, PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


def frame(opcode: int, payload: bytes = b"") -> bytes:
    """One unmasked frame (the server's frames are never masked)."""
    n = len(payload)
    if n < 126:
        head = struct.pack(">BB", 0x80 | opcode, n)
    elif n < 65536:
        head = struct.pack(">BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack(">BBQ", 0x80 | opcode, 127, n)
    return head + payload


class WebSocketWriter:
    """Looks like an asyncio StreamWriter: write() sends a binary message."""

    def __init__(self, writer, peer):
        self._w = writer
        self.peer = peer
        self.closed = False

    def write(self, data: bytes):
        if not self.closed and data:
            self._w.write(frame(BINARY, bytes(data)))

    def control(self, opcode: int, payload: bytes = b""):
        if not self.closed:
            self._w.write(frame(opcode, payload))

    async def drain(self):
        await self._w.drain()

    def is_closing(self) -> bool:
        return self.closed or self._w.is_closing()

    def close(self, code: int = 1000):
        if self.closed:
            return
        try:
            self._w.write(frame(CLOSE, struct.pack(">H", code)))
        except (ConnectionError, RuntimeError):
            pass
        self.closed = True
        self._w.close()

    def get_extra_info(self, name, default=None):
        if name == "peername":
            return self.peer
        return self._w.get_extra_info(name, default)


async def _read_frames(reader, ws_reader: asyncio.StreamReader, ws: WebSocketWriter, log):
    """Pump the browser's frames into ws_reader until the WebSocket closes."""
    message_size = 0
    try:
        while True:
            b0, b1 = await reader.readexactly(2)
            opcode, masked, size = b0 & 15, b1 & 0x80, b1 & 0x7F
            if size == 126:
                size = struct.unpack(">H", await reader.readexactly(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", await reader.readexactly(8))[0]
            if not masked:                       # browsers always mask (RFC 6455 5.1)
                log("websocket: an unmasked frame: closing")
                ws.close(1002)
                break
            if size > MAX_MESSAGE or (opcode in (CLOSE, PING, PONG) and size > 125):
                log(f"websocket: a frame of {size} bytes: closing")
                ws.close(1009)
                break
            mask = await reader.readexactly(4)
            data = bytearray(await reader.readexactly(size))
            for i in range(size):
                data[i] ^= mask[i & 3]
            if opcode in (TEXT, BINARY, CONT):
                message_size = size if opcode != CONT else message_size + size
                if message_size > MAX_MESSAGE:
                    log("websocket: a message too long: closing")
                    ws.close(1009)
                    break
                ws_reader.feed_data(bytes(data))
            elif opcode == PING:
                ws.control(PONG, bytes(data))
            elif opcode == CLOSE:
                ws.close(1000)
                break
            elif opcode != PONG:
                log(f"websocket: unknown frame type {opcode}: closing")
                ws.close(1002)
                break
    except (asyncio.IncompleteReadError, ConnectionError, asyncio.CancelledError):
        pass
    finally:
        ws_reader.feed_eof()


def _http_reply(writer, status: str, text: str):
    body = text.encode()
    writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\n"
                 f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    writer.close()


async def accept(reader, writer, log=print, timeout: float = 10):
    """The WebSocket handshake. Returns (reader, writer, headers): a reader
    and writer like asyncio's for the visitor's bytes, and the request's
    headers (lower-case names), or None if this wasn't a WebSocket (the
    connection is answered and closed)."""
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
            ConnectionError):
        writer.close()
        return None
    if len(head) > MAX_HEAD:
        _http_reply(writer, "431 Request Header Fields Too Large", "Too long.\n")
        return None
    lines = head.decode("latin-1").split("\r\n")
    request = lines[0].split()
    headers = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    if (len(request) < 3 or request[0] != "GET"
            or headers.get("upgrade", "").lower() != "websocket"
            or "upgrade" not in headers.get("connection", "").lower()
            or "sec-websocket-key" not in headers):
        _http_reply(writer, "400 Bad Request",
                    "This is a Baudway server's WebSocket port, for its web client.\n")
        return None
    if headers.get("sec-websocket-version") != "13":
        writer.write(b"HTTP/1.1 426 Upgrade Required\r\nSec-WebSocket-Version: 13\r\n"
                     b"Content-Length: 0\r\nConnection: close\r\n\r\n")
        writer.close()
        return None
    key = headers["sec-websocket-key"].encode()
    accept_key = base64.b64encode(hashlib.sha1(key + GUID).digest()).decode()
    writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept_key}\r\n\r\n").encode())
    ws = WebSocketWriter(writer, writer.get_extra_info("peername"))
    ws_reader = asyncio.StreamReader(limit=6 << 20)   # (an upload is one long line)
    pump = asyncio.ensure_future(_read_frames(reader, ws_reader, ws, log))
    ws.pump = pump                              # (kept, so it isn't collected)
    return ws_reader, ws, headers
