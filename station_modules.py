"""Modules for Baudway Station: machine code add-ons for the C64 client.

A module is a small program (KickAssembler .prg, see modules/template/template.asm)
that a page sends to the C64. The client asks the visitor "Allow?" once per
visit, as it starts (its own question: the server can ask for it and can turn
modules off, but only the visitor's Y turns them on); after Y the module runs
until the visitor leaves the page (or the site), with hooks for every frame,
for key presses and for data from the server. catalog() below lists them
for the Modules page (pages/47-modules).

page.toml:

    [module]
    file = "player.prg"      # in the page folder or pages/_shared
    about = "..."            # what it does, and who made it (the Modules page)
    author = "Sysop"
    clean_font = true        # it reads the font: no background picture on the page
    keep = false             # true: stay loaded on the following pages, as
                             # long as they leave its memory area free

    [module.samples]         # a sample bank (WAV files) for sampleplayer.prg
    files = ["boom.wav", "hello.wav"]
    rate = 5000              # samples per second
    meter = { x = 12, y = 16, color = "light_green" }

    [[module.data]]          # raw bytes for the module's data area
    file = "table.bin"
    offset = 0               # from the start of the data area

Memory: a module runs at a fixed address inside one of the client's loan
areas (AREAS below) and owns the rest of that area. The server only sends it
to pages that leave the area free:
    low         always ($0400-$07FF, 1 KB)
    high        always ($8000-$9FFF, 8 KB)
    vic         always ($5000-$57FF, 2 KB, inside the VIC bank)
    picture     pages without a full-screen picture
    background  pages without a background picture, and not app pages
                (games draw their layer there)
    menu        full-screen pages (menu hidden)
If a page can't have its module, the server log says why and the page is
shown without it.

App pages can talk to their module:
    def module(ctx, text):   the module sent "MOD text" (REQUEST service)
    ctx.module_send(offset, data)   bytes into the module's data area
    ctx.module_allowed       True / False / None (not asked yet)
"""
import copy
import struct
import wave
from pathlib import Path

MAGIC = b"SNM1"                     # a C64 module
MAGIC_VIC = b"SNV1"                 # a VIC-20 module (modules/station_module_vic20.asm)
HEADER_LEN = 26                     # magic, 6 jumps, data start, data end

# name -> (first address, end address), as in client/commuter_c64.asm
AREAS = {
    "low": (0x0400, 0x0800),
    "picture": (0x5800, 0x8000),
    "background": (0xA000, 0xB800),
    "menu": (0xC200, 0xC400),
    "high": (0x8000, 0xA000),
    "vic": (0x5000, 0x5800),
}

# The VIC-20 client's areas (client/commuter_vic20.asm): main is always
# there; the others when the client reports the RAM in its HELLO line.
AREAS_VIC = {
    "low": (0x0400, 0x1000),
    "main": (0x2800, 0x3000),
    "blk3": (0x6000, 0x8000),
    "blk5": (0xA000, 0xC000),
}

CPU_HZ = {"pal": 985248, "ntsc": 1022727}


class Module:
    """A checked module file."""

    def __init__(self, path: Path):
        raw = path.read_bytes()
        if len(raw) < 2 + HEADER_LEN:
            raise ValueError("too short to be a module")
        self.path = path
        self.load = raw[0] | raw[1] << 8
        self.code = raw[2:]
        if self.code[:4] not in (MAGIC, MAGIC_VIC):
            raise ValueError('no "SNM1" (C64) or "SNV1" (VIC-20) header (build it from '
                             'modules/template/)')
        self.computer = "vic20" if self.code[:4] == MAGIC_VIC else "c64"
        areas = AREAS_VIC if self.computer == "vic20" else AREAS
        for i in range(6):
            if self.code[4 + i * 3] != 0x4C:
                raise ValueError(f"header entry {i + 1} is not a jmp")
        self.data_start, self.data_end = struct.unpack("<HH", self.code[22:26])
        end = self.load + len(self.code)
        self.area = next((name for name, (a, b) in areas.items()
                          if a <= self.load and end <= b), None)
        if self.area is None:
            raise ValueError(f"it occupies ${self.load:04X}-${end - 1:04X}, which is not "
                             f"inside one {self.computer} area: " + ", ".join(
                                 f"{n} ${a:04X}-${b - 1:04X}" for n, (a, b) in areas.items()))
        a, b = areas[self.area]
        if self.data_end:
            if not (self.load <= self.data_start <= self.data_end <= b):
                raise ValueError(f"its data area ${self.data_start:04X}-${self.data_end:04X} "
                                 f"is outside its memory (${self.load:04X}-${b - 1:04X})")

        self.parts = []          # Part: more of it in other areas (with_parts)

    @property
    def data_size(self) -> int:
        return self.data_end - self.data_start if self.data_end else 0

    @property
    def areas(self) -> list[str]:
        """Every area it needs: its own, then its parts'."""
        return [self.area] + [p.area for p in self.parts]

    @property
    def name(self) -> str:
        return " + ".join([self.path.name] + [p.path.name for p in self.parts])

    def same_as(self, other) -> bool:
        """The same module, parts and all (already on the C64: not sent again)."""
        return other is not None and self.path == other.path and self.code == other.code \
            and [(p.load, p.code) for p in self.parts] == [(p.load, p.code) for p in other.parts]

    def owned(self) -> list[tuple[int, int]]:
        """The memory it owns on the C64: from its load address (and each
        part's) to the end of that area."""
        areas = AREAS_VIC if self.computer == "vic20" else AREAS
        return [(self.load, areas[self.area][1])] + [(p.load, areas[p.area][1])
                                                     for p in self.parts]

    def overlay_message(self, message, path: Path) -> bytes:
        """A 'D' with a .prg of code (or data) swapped into memory the module
        owns (an overlay): at its own load address, which must lie, whole,
        inside the module's area or a part's, and not over the header."""
        raw = path.read_bytes()
        if len(raw) < 3:
            raise ValueError(f"{path.name} is empty")
        load, body = raw[0] | raw[1] << 8, raw[2:]
        end = load + len(body)
        if not any(a <= load and end <= b for a, b in self.owned()):
            raise ValueError(f"{path.name} (${load:04X}-${end - 1:04X}) isn't inside the "
                             "memory the module owns: " + ", ".join(
                                 f"${a:04X}-${b - 1:04X}" for a, b in self.owned()))
        if load < self.load + HEADER_LEN and end > self.load:
            raise ValueError(f"{path.name} would overwrite the module's header")
        return message(b"D", struct.pack("<H", load) + body)

    def code_message(self, message) -> bytes:
        """'C' with the module, then an 'E' for each part (the client takes
        parts only straight after their module, in the same reply)."""
        return message(b"C", struct.pack("<H", self.load) + self.code) + b"".join(
            message(b"E", struct.pack("<H", p.load) + p.code) for p in self.parts)

    def data_message(self, message, offset: int, data: bytes) -> bytes:
        if not self.data_end:
            raise ValueError("the module has no data area")
        if offset < 0 or offset + len(data) > self.data_size:
            raise ValueError(f"{len(data)} bytes at offset {offset} don't fit in the "
                             f"{self.data_size}-byte data area")
        return message(b"D", struct.pack("<H", self.data_start + offset) + data)


class Part:
    """More of a module, in another area: a plain .prg (the load address,
    then the bytes: code, tables, sprite shapes, a character set...)."""

    def __init__(self, path: Path, computer: str):
        raw = path.read_bytes()
        if len(raw) < 3:
            raise ValueError(f"part {path.name} is empty")
        self.path = path
        self.load = raw[0] | raw[1] << 8
        self.code = raw[2:]
        end = self.load + len(self.code)
        areas = AREAS_VIC if computer == "vic20" else AREAS
        self.area = next((name for name, (a, b) in areas.items()
                          if a <= self.load and end <= b), None)
        if self.area is None:
            raise ValueError(f"part {path.name} occupies ${self.load:04X}-${end - 1:04X}, which "
                             f"is not inside one {computer} area")


MAX_PARTS = 2                    # (the clients keep track of the module and two parts)


def with_parts(mod: Module, part_paths) -> Module:
    """The module with its parts (each in an area of its own), checked."""
    part_paths = list(part_paths or [])
    if not part_paths:
        return mod
    if len(part_paths) > MAX_PARTS:
        raise ValueError(f"at most {MAX_PARTS} parts")
    out = copy.copy(mod)
    out.parts = [Part(p, mod.computer) for p in part_paths]
    seen = {mod.area}
    for part in out.parts:
        if part.area in seen:
            raise ValueError(f"part {part.path.name} is in the {part.area} area, which "
                             "the module or another part already uses")
        seen.add(part.area)
    return out


_cache = {}


SHARED_DIR = Path(__file__).resolve().parent / "pages" / "_shared"
# pages/_shared keeps each kind of file in its own folder (files right in
# _shared are still found, so either place works)
SHARED_SUBFOLDERS = {".prg": "modules", ".sfx": "sfx", ".sid": "sid"}


def shared_dirs(name: str) -> list[Path]:
    """Where in pages/_shared a file of this kind is looked for."""
    sub = SHARED_SUBFOLDERS.get(Path(name).suffix.lower())
    return ([SHARED_DIR / sub] if sub else []) + [SHARED_DIR]


def find_shared(name: str) -> Path | None:
    """A file in pages/_shared (or its folder for that kind), or None."""
    return next((d / name for d in shared_dirs(name) if (d / name).is_file()), None)


def load_module(path: Path) -> Module:
    key = (path, path.stat().st_mtime)
    if key not in _cache:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = Module(path)
    return _cache[key]


def unload_message(message) -> bytes:
    return message(b"C", b"")


# ---------------------------------------------------------------------------
# Data for a page's module
# ---------------------------------------------------------------------------
def page_data(mod: Module, cfg: dict, folder: Path, machine: str, find, color) -> list[tuple[int, bytes]]:
    """(offset, bytes) blocks for the module's data area from [module.samples]
    and [[module.data]]. find(folder, name) finds a file; color() a colour."""
    blocks = []
    samples = cfg.get("samples")
    if samples:
        blocks.append((0, sample_bank(samples, folder, machine, mod.data_start,
                                      mod.data_size, find, color)))
    extra = cfg.get("data", [])
    if isinstance(extra, dict):
        extra = [extra]
    for e in extra:
        name = str(e.get("file", ""))
        path = find(folder, name) if name else None
        if path is None:
            raise ValueError(f"data file {name!r} not found")
        blocks.append((int(e.get("offset", 0)), path.read_bytes()))
    for offset, data in blocks:
        if offset < 0 or offset + len(data) > mod.data_size:
            raise ValueError(f"{len(data)} bytes of data at offset {offset} don't fit "
                             f"(the data area is {mod.data_size} bytes)")
    return blocks


# ---------------------------------------------------------------------------
# Sample banks (the format modules/sampleplayer/sampleplayer.asm reads)
#   +0 count, +1 meter x, +2 meter y, +3 meter on, +4 meter colour,
#   then per sample: start, end, CIA timer value (2 bytes each, LE),
#   then the samples: 4 bits each, two per byte, high nibble first.
# ---------------------------------------------------------------------------
def sample_bank(cfg: dict, folder: Path, machine: str, base: int, room: int,
                find, color) -> bytes:
    files = cfg.get("files", [])
    if isinstance(files, str):
        files = [files]
    files = [str(f) for f in files][:9]
    # At least 4500: while a sound plays, the player looks at the modem once
    # per sample, and must do so faster than bytes arrive at 38400 baud
    # (see sampleplayer.asm).
    rate = max(4500, min(int(cfg.get("rate", 5000)), 11000))
    meter = cfg.get("meter")
    head = bytearray([len(files), 0, 0, 0, 1])
    if isinstance(meter, dict):
        x, y = int(meter.get("x", 0)), int(meter.get("y", 24))
        if not (0 <= x <= 24 and 0 <= y <= 24):
            raise ValueError("meter: x must be 0-24 (it is 16 wide), y 0-24")
        head[1:5] = bytes([x, y, 1, color(meter.get("color", "light_green"))])
    timer = round(CPU_HZ[machine] / rate) - 1
    table, body = bytearray(), bytearray()
    first = base + len(head) + 6 * len(files)
    sizes = []
    for name in files:
        path = find(folder, name)
        if path is None:
            raise ValueError(f"sample {name!r} not found")
        packed = pack_nibbles(to_4bit(resample(*read_wav(path), rate),
                                      float(cfg.get("volume", 1.0))))
        start = first + len(body)
        body += packed
        table += struct.pack("<HHH", start, start + len(packed), timer)
        sizes.append(f"{name} {len(packed)}")
    bank = bytes(head + table + body)
    if len(bank) > room:
        raise ValueError(f"the samples need {len(bank)} bytes, the module has room for "
                         f"{room} ({', '.join(sizes)}): shorten them or lower the rate")
    return bank


def read_wav(path: Path) -> tuple[list[float], int]:
    """Mono samples from -1 to 1, and the file's rate. 8/16/24/32-bit PCM WAV."""
    with wave.open(str(path), "rb") as w:
        channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    step = channels * width
    out = []
    for i in range(0, len(raw) - step + 1, step):
        total = 0.0
        for c in range(channels):
            b = raw[i + c * width:i + (c + 1) * width]
            if width == 1:
                total += (b[0] - 128) / 128
            else:
                total += int.from_bytes(b, "little", signed=True) / (1 << (8 * width - 1))
        out.append(total / channels)
    return out, rate


def resample(samples: list[float], src: int, dst: int) -> list[float]:
    if not samples or src == dst:
        return samples
    if dst < src:                    # a little smoothing against harsh aliasing
        k = max(1, round(src / dst / 2))
        acc, smooth = 0.0, []
        for i, s in enumerate(samples):
            acc += s
            if i >= k:
                acc -= samples[i - k]
            smooth.append(acc / min(i + 1, k))
        samples = smooth
    n = int(len(samples) * dst / src)
    out = []
    for j in range(n):
        pos = j * src / dst
        i = int(pos)
        f = pos - i
        a = samples[i]
        b = samples[i + 1] if i + 1 < len(samples) else a
        out.append(a + (b - a) * f)
    return out


def to_4bit(samples: list[float], volume: float = 1.0) -> list[int]:
    """Scaled to use the whole range, then 0-15 (8 = silence)."""
    peak = max((abs(s) for s in samples), default=0) or 1.0
    gain = volume / peak
    return [max(0, min(15, round(7.5 + s * gain * 7.5))) for s in samples]


def pack_nibbles(values: list[int]) -> bytes:
    if len(values) % 2:
        values = values + [8]
    return bytes((values[i] << 4) | values[i + 1] for i in range(0, len(values), 2))


# ---------------------------------------------------------------------------
# The list of modules for the Modules page (pages/47-modules)
# ---------------------------------------------------------------------------
CATALOG_FILE = "modules.toml"     # in pages/_shared/modules: about and author per file


def catalog(pages_dir: Path, site: dict, title_of=None) -> list[dict]:
    """Every module this site's pages can send, with what it does, who made
    it and the pages that use it: [{"file", "about", "author", "computer",
    "pages": [title, ...]}], C64 ones first, then by name. From:
      - each page.toml's [module] (file, vic20, parts; about, author)
      - each page.toml's uses_modules = ["x.prg", ...] (modules its app.py
        loads itself with ctx.load_module), and "x.prg" names in app.py
      - site.toml [text] color_module (every page without its own module)
      - pages/_shared/modules/modules.toml: [\"x.prg\"] about, author
        (for modules several pages share; a page's own words come first)
    title_of(folder) gives a page's title (default: from page.toml)."""
    import re
    import tomllib

    def read(path: Path) -> dict:
        try:
            with path.open("rb") as f:
                return tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError):
            return {}

    info = {}
    shared = read(SHARED_DIR / "modules" / CATALOG_FILE)

    def entry(name: str) -> dict:
        name = Path(str(name)).name
        if name not in info:
            extra = shared.get(name, {}) if isinstance(shared.get(name), dict) else {}
            info[name] = {"file": name, "about": str(extra.get("about", "")),
                          "author": str(extra.get("author", "")),
                          "computer": str(extra.get("computer", "")), "pages": []}
        return info[name]

    def note(name, title, about="", author="", computer=""):
        e = entry(name)
        if title and title not in e["pages"]:
            e["pages"].append(title)
        if about and not e["about"]:
            e["about"] = " ".join(str(about).split())
        if author and not e["author"]:
            e["author"] = str(author)
        if computer and not e["computer"]:
            e["computer"] = computer

    def walk(folder: Path):
        for sub in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if not sub.is_dir() or sub.name.startswith(("_", ".")):
                continue
            cfg = read(sub / "page.toml")
            title = title_of(sub) if title_of else str(cfg.get("title") or re.sub(
                r"^\d+[-_ ]*", "", sub.name).replace("-", " ").capitalize())
            mod = cfg.get("module")
            if isinstance(mod, str):
                mod = {"file": mod}
            if isinstance(mod, dict):
                about = mod.get("about") or mod.get("description") or ""
                if mod.get("file"):
                    note(mod["file"], title, about, mod.get("author", ""), "c64")
                if mod.get("vic20"):
                    note(mod["vic20"], title, about, mod.get("author", ""), "vic20")
            for name in cfg.get("uses_modules", []) or []:
                note(name, title)
            app = sub / "app.py"
            if app.is_file():
                try:
                    for name in re.findall(r"[\"']([\w.-]+\.prg)[\"']", app.read_text("utf-8")):
                        path = sub / name if (sub / name).is_file() else find_shared(name)
                        try:                         # (only modules: not parts, overlays
                            if path and Module(path):    # or files to download)
                                note(name, title)
                        except (OSError, ValueError):
                            pass
                except (OSError, UnicodeDecodeError):
                    pass
            walk(sub)

    walk(pages_dir)
    import station_saver                           # the screen savers' modules
    for sv in station_saver.savers(SHARED_DIR):
        note(sv["module"], "the screen saver " + repr(sv["title"]).replace("'", '"'),
             "" if sv["module"] == station_saver.MODULE else sv["about"], sv["author"], "c64")
        note(sv["vic20"], "the screen saver " + repr(sv["title"]).replace("'", '"'),
             "" if sv["vic20"] == station_saver.VIC_MODULE else sv["about"], sv["author"],
             "vic20")
    cm = str(site.get("text", {}).get("color_module") or "")
    if cm:
        note(cm, "every page without its own module", site.get("text", {}).get("color_about", ""))
    for e in info.values():                          # which computer: from the file itself
        if not e["computer"]:
            path = find_shared(e["file"])
            try:
                e["computer"] = Module(path).computer if path else "c64"
            except (OSError, ValueError):
                e["computer"] = "c64"
    return sorted(info.values(), key=lambda e: (e["computer"] != "c64", e["file"].lower()))
