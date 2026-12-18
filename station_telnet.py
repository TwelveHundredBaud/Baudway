"""Telnet on the line: some modem emulators (tcpser, many WiFi modems) call
the server as a telnet client. They open with option requests (bytes starting
with $FF, "IAC") and from then on treat every $FF from the server as the
start of a command, so the binary replies would arrive with bytes missing.

When a caller's very first byte is IAC, the session speaks telnet: incoming
commands are answered (binary mode and suppress-go-ahead yes, the rest no) and
removed, a doubled $FF in from the caller is one data byte, and every $FF the
server sends is doubled. A caller whose first byte is anything else (a real
modem, the C64 starting with HELLO) gets the bytes exactly as before.
"""
import asyncio

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
BINARY, SGA = 0, 3
AGREE = {BINARY, SGA}
LIMIT = 65536                       # (like asyncio's readline limit)


class TelnetReader:
    """A StreamReader in front of another: read, readline and readexactly,
    with telnet commands taken out once the caller turned out to use them."""

    def __init__(self, raw, send):
        self.raw, self.send = raw, send          # send(bytes): straight to the line
        self.buf = bytearray()
        self.eof = False
        self.decided = False                     # (the first byte decides)
        self.telnet = False
        self.state, self.cmd = "data", 0
        self.answered = set()

    async def _fill(self):
        data = await self.raw.read(4096)
        if not data:
            self.eof = True
            return
        if not self.decided:
            self.decided = True
            self.telnet = data[0] == IAC
        if self.telnet:
            self._feed(data)
        else:
            self.buf += data

    def _feed(self, data):
        for b in data:
            st = self.state
            if st == "data":
                if b == IAC:
                    self.state = "iac"
                else:
                    self.buf.append(b)
            elif st == "iac":
                if b == IAC:                     # a doubled $FF: one data byte
                    self.buf.append(IAC)
                    self.state = "data"
                elif b in (DO, DONT, WILL, WONT):
                    self.cmd, self.state = b, "opt"
                elif b == SB:
                    self.state = "sb"
                else:                            # (NOP, GA and the like)
                    self.state = "data"
            elif st == "opt":
                self._answer(self.cmd, b)
                self.state = "data"
            elif st == "sb":                     # a sub-negotiation: skip it
                if b == IAC:
                    self.state = "sb_iac"
            elif st == "sb_iac":
                self.state = "data" if b == SE else "sb"

    def _answer(self, cmd, opt):
        if (cmd, opt) in self.answered:          # (once each: no loops)
            return
        self.answered.add((cmd, opt))
        if cmd == DO:
            self.send(bytes([IAC, WILL if opt in AGREE else WONT, opt]))
        elif cmd == WILL:
            self.send(bytes([IAC, DO if opt in AGREE else DONT, opt]))

    def _take(self, n):
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    async def read(self, n=-1):
        while not self.buf and not self.eof:
            await self._fill()
        return self._take(len(self.buf) if n < 0 else n)

    async def readexactly(self, n):
        while len(self.buf) < n:
            if self.eof:
                partial = self._take(len(self.buf))
                raise asyncio.IncompleteReadError(partial, n)
            await self._fill()
        return self._take(n)

    async def readline(self):
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                return self._take(i + 1)
            if self.eof or len(self.buf) >= LIMIT:
                return self._take(len(self.buf))
            await self._fill()


class TelnetWriter:
    """The StreamWriter, doubling every $FF while the caller speaks telnet."""

    def __init__(self, raw, reader: TelnetReader):
        self.raw, self.reader = raw, reader

    def write(self, data):
        if self.reader.telnet:
            data = bytes(data).replace(b"\xff", b"\xff\xff")
        self.raw.write(data)

    def __getattr__(self, name):                 # drain, close, get_extra_info...
        return getattr(self.raw, name)
