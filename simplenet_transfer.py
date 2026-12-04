"""File transfers between the server and a C64 module (the Files page).

While a module moves a file (modules/download, diskwrite, upload) it owns
the modem: the C64 client steps aside, and the session answers frames
instead of lines, holding back every push meanwhile. The C64 always asks,
the server answers, so nothing arrives while the C64 is busy with its disk
drive.

A frame, both ways:  SOH, type, length (2 bytes, low first), payload,
check (2 bytes: the 16-bit sum of the type and payload bytes, low first).

From the C64                          The server answers
  G offset(3)      download: data      C offset(3) data   (Z: past the end)
  R index(2)       disk: sector batch  C index(2) records (Z: past the end)
                   records: track, sector, 256 bytes
  U offset(3) data upload: a chunk     A next offset(3)   (X text: refused)
  L offset(3) data upload: the last    A ...
  E text           the end ("00,OK" or the drive's error, "STOP")   Y
  any garbled frame                    N (send it again)

The app makes a Transfer and calls ctx.start_transfer(t) with the reply
that sends the module and its job; on_end(result, message) runs when the
module reports the end (result "ok", "error" or "stop").
"""
from pathlib import Path

SOH = b"\x01"
MAX_FRAME = 8192
CHUNK = 6000                    # data per frame (the modules' buffer is 6 KB)


def checksum(ftype: int, payload: bytes) -> bytes:
    s = (ftype + sum(payload)) & 0xFFFF
    return bytes([s & 255, s >> 8])


def frame(ftype: str, payload: bytes = b"") -> bytes:
    t = ord(ftype)
    return SOH + bytes([t, len(payload) & 255, len(payload) >> 8]) + payload + \
        checksum(t, payload)


def u24(b: bytes) -> int:
    return b[0] | b[1] << 8 | b[2] << 16


def p24(n: int) -> bytes:
    return bytes([n & 255, n >> 8 & 255, n >> 16 & 255])


class Transfer:
    kind = "transfer"

    def __init__(self, name: str, on_end=None, log=print):
        self.name, self.on_end, self.log = name, on_end, log
        self.finished = False
        self.result, self.message = "", ""
        self.done = 0                            # bytes so far (for the log)

    def handle(self, ftype: str, payload: bytes) -> bytes:
        if ftype == "E":                         # the module's last word
            self.finished = True
            text = payload.decode("ascii", "replace").strip()
            self.message = text
            code = text[:2]
            self.result = "stop" if text.upper().startswith("STOP") else \
                ("ok" if code in ("00", "OK") else "error")
            return frame("Y")
        return self.answer(ftype, payload)

    def answer(self, ftype: str, payload: bytes) -> bytes:
        return frame("N")


class Download(Transfer):
    """A file to a disk: the C64 asks for each chunk by its offset."""
    kind = "download"

    def __init__(self, name: str, data: bytes, **kw):
        super().__init__(name, **kw)
        self.data = data

    def answer(self, ftype, payload):
        if ftype != "G" or len(payload) < 3:
            return frame("N")
        off = u24(payload)
        if off >= len(self.data):
            return frame("Z")
        self.done = off
        return frame("C", payload[:3] + self.data[off:off + CHUNK])


class DiskWrite(Transfer):
    """A .d64 to a real disk: batches of (track, sector, 256 bytes)."""
    kind = "disk"

    def __init__(self, name: str, records: list[tuple[int, int, bytes]], **kw):
        super().__init__(name, **kw)
        per = CHUNK // 258
        self.batches = [records[i:i + per] for i in range(0, len(records), per)]

    def answer(self, ftype, payload):
        if ftype != "R" or len(payload) < 2:
            return frame("N")
        i = payload[0] | payload[1] << 8
        if i >= len(self.batches):
            return frame("Z")
        self.done = i
        return frame("C", payload[:2] + b"".join(bytes([t, s]) + d for t, s, d in self.batches[i]))


class Upload(Transfer):
    """A file from a disk: chunks in order, into a file on the server."""
    kind = "upload"

    def __init__(self, name: str, path: Path, max_size: int, **kw):
        super().__init__(name, **kw)
        self.path, self.max_size = Path(path), max_size
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"")
        self.size = 0
        self.complete = False

    def answer(self, ftype, payload):
        if ftype not in ("U", "L") or len(payload) < 3:
            return frame("N")
        off, data = u24(payload), payload[3:]
        if off == self.size:                     # (a repeat of the last chunk: skip it)
            if self.size + len(data) > self.max_size:
                return frame("X", f"over {self.max_size // 1024} KB".encode())
            with self.path.open("ab") as f:
                f.write(data)
            self.size += len(data)
            self.done = self.size
        if ftype == "L":
            self.complete = True
        return frame("A", p24(self.size))


# ---------------------------------------------------------------------------
# .d64 disk images
# ---------------------------------------------------------------------------
D64_SIZES = {174848: 35, 175531: 35, 196608: 40, 197376: 40}   # (with error bytes too)


def sectors_on(track: int) -> int:
    return 21 if track <= 17 else 19 if track <= 24 else 18 if track <= 30 else 17


def d64_records(data: bytes, used_only: bool = True) -> tuple[list, str, bytes]:
    """(records to write, the disk's name, its 2-byte ID) for a .d64. With
    used_only, sectors the BAM calls free are left out (track 18, the BAM
    and directory, always goes)."""
    tracks = D64_SIZES.get(len(data))
    if tracks is None:
        raise ValueError(f"{len(data)} bytes isn't a .d64 size")
    offsets, pos = {}, 0
    for t in range(1, tracks + 1):
        offsets[t] = pos
        pos += sectors_on(t) * 256
    bam = data[offsets[18]:offsets[18] + 256]
    name = bam[0x90:0xA0].rstrip(b"\xa0").decode("latin-1")
    disk_id = bam[0xA2:0xA4]
    records = []
    for t in range(1, tracks + 1):
        entry = bam[4 * t:4 * t + 4] if t <= 35 else b"\x00\xff\xff\xff"
        for sec in range(sectors_on(t)):
            free = t <= 35 and bool(entry[1 + sec // 8] >> (sec % 8) & 1)
            block = data[offsets[t] + sec * 256:offsets[t] + sec * 256 + 256]
            if used_only and free and t != 18:
                continue
            if used_only and not any(block) and t != 18:
                continue                         # (a fresh format is all zeros too)
            records.append((t, sec, block))
    return records, name, disk_id


def koala(path) -> bytes:
    """A picture as a Koala file ($6000), for downloading: Koala files as
    they are, PNGs converted (simplenet_gfx)."""
    import simplenet_gfx as gfx
    if str(path).lower().endswith((".kla", ".koa")):
        return Path(path).read_bytes()
    bitmap, screen, colram, bg = gfx.build_picture(path)
    return b"\x00\x60" + bitmap + screen + colram + bytes([bg])
