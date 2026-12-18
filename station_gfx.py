"""Graphics for Baudway Station: PNG reading and conversion to C64 data.

No extra packages needed: PNG files are decoded here with zlib.
Supported PNGs: 8-bit greyscale, RGB, RGBA, greyscale+alpha, and palette
images (1/2/4/8 bit), not interlaced. Every paint program can save these.
"""
import struct
import zlib
from collections import Counter

# C64 palette ("Colodore"), used to match PNG colours to the 16 C64 colours
PALETTE = [
    (0x00, 0x00, 0x00), (0xFF, 0xFF, 0xFF), (0x81, 0x33, 0x38), (0x75, 0xCE, 0xC8),
    (0x8E, 0x3C, 0x97), (0x56, 0xAC, 0x4D), (0x2E, 0x2C, 0x9B), (0xED, 0xF1, 0x71),
    (0x8E, 0x50, 0x29), (0x55, 0x38, 0x00), (0xC4, 0x6C, 0x71), (0x4A, 0x4A, 0x4A),
    (0x7B, 0x7B, 0x7B), (0xA9, 0xFF, 0x9F), (0x70, 0x6D, 0xEB), (0xB2, 0xB2, 0xB2),
]
TRANSPARENT = -1

# Other common C64 palettes. A colour that is (almost) exactly one of theirs
# is that colour number, before any nearest-colour guessing (pictures drawn
# with another palette would otherwise get some colours wrong: Pepto's
# yellow is closer to Colodore's light grey, for one).
OTHER_PALETTES = {
    "pepto": ["000000", "FFFFFF", "68372B", "70A4B2", "6F3D86", "588D43", "352879", "B8C76F",
              "6F4F25", "433900", "9A6759", "444444", "6C6C6C", "9AD284", "6C5EB5", "959595"],
    "vice": ["000000", "FDFEFC", "BE1A24", "30E6C6", "B41AE2", "1FD21E", "211BAE", "DFF60A",
             "B84104", "6A3304", "FE4A57", "424540", "70746F", "59FE59", "5F53FE", "A4A7A2"],
    "ccs64": ["101010", "FFFFFF", "E04040", "60FFFF", "E060E0", "40E040", "4040E0", "FFFF40",
              "E0A040", "9C7448", "FFA0A0", "545454", "888888", "A0FFA0", "A0A0FF", "C0C0C0"],
    "community": ["000000", "FFFFFF", "AF2A29", "62D8CC", "B03FB6", "4AC64A", "3739C4", "E4ED4E",
                  "B6591C", "683808", "EA746C", "4D4D4D", "848484", "A6FA9E", "707CE6", "B6B6B5"],
}
EXACT_SLACK = 3                  # (per channel: exporters round a little differently)
_exact = [(PALETTE[i], i) for i in range(16)] + [
    (tuple(int(h[k:k + 2], 16) for k in (0, 2, 4)), i)
    for pal in OTHER_PALETTES.values() for i, h in enumerate(pal)]


def exact(rgb):
    """The colour number if rgb is one of a known palette's colours, else None."""
    r, g, b = rgb
    for (pr, pg, pb), i in _exact:
        if abs(pr - r) <= EXACT_SLACK and abs(pg - g) <= EXACT_SLACK and abs(pb - b) <= EXACT_SLACK:
            return i
    return None


# ---------------------------------------------------------------------------
# PNG reading
# ---------------------------------------------------------------------------
def read_png(path):
    """Returns (width, height, rows) where rows[y][x] = (r, g, b, a)."""
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos, idat, palette, trns = 8, bytearray(), [], b""
    width = height = depth = ctype = interlace = None
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
        elif kind == b"PLTE":
            palette = [tuple(chunk[i:i + 3]) for i in range(0, len(chunk), 3)]
        elif kind == b"tRNS":
            trns = chunk
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
    if interlace:
        raise ValueError("interlaced PNGs are not supported; save without interlacing")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None or (ctype != 3 and depth != 8) or depth not in (1, 2, 4, 8):
        raise ValueError(f"unsupported PNG type (colour type {ctype}, {depth}-bit); "
                         "save as 8-bit RGB/RGBA or as a palette image")
    raw = zlib.decompress(bytes(idat))
    stride = (width * channels * depth + 7) // 8
    bpp = max(1, channels * depth // 8)
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(height):
        ftype, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            if ftype == 1:
                line[x] = (line[x] + a) & 255
            elif ftype == 2:
                line[x] = (line[x] + b) & 255
            elif ftype == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif ftype == 4:
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        rows.append(_pixels(line, width, ctype, depth, palette, trns))
    return width, height, rows


def _pixels(line, width, ctype, depth, palette, trns):
    if ctype == 3:
        per_byte, mask = 8 // depth, (1 << depth) - 1
        out = []
        for x in range(width):
            idx = (line[x // per_byte] >> (8 - depth * (x % per_byte + 1))) & mask
            r, g, b = palette[idx] if idx < len(palette) else (0, 0, 0)
            out.append((r, g, b, trns[idx] if idx < len(trns) else 255))
        return out
    if ctype == 0:
        key = struct.unpack(">H", trns)[0] if len(trns) == 2 else None
        return [(v, v, v, 0 if v == key else 255) for v in line[:width]]
    if ctype == 4:
        return [(line[2 * x],) * 3 + (line[2 * x + 1],) for x in range(width)]
    if ctype == 2:
        key = struct.unpack(">HHH", trns) if len(trns) == 6 else None
        return [tuple(line[3 * x:3 * x + 3]) + (0 if tuple(line[3 * x:3 * x + 3]) == key else 255,)
                for x in range(width)]
    return [tuple(line[4 * x:4 * x + 4]) for x in range(width)]


_nearest_cache = {}


def nearest(rgb):
    """Nearest C64 colour (0-15) to an (r, g, b) value."""
    c = _nearest_cache.get(rgb)
    if c is None:
        c = exact(rgb)                               # (Colodore, Pepto, VICE, CCS64...)
    if c is None:
        r, g, b = rgb
        c = min(range(16), key=lambda i: (PALETTE[i][0] - r) ** 2 * 3
                + (PALETTE[i][1] - g) ** 2 * 4 + (PALETTE[i][2] - b) ** 2 * 2)
    _nearest_cache[rgb] = c
    return c


def to_c64(path):
    """PNG -> (width, height, grid of C64 colour numbers, TRANSPARENT where alpha < 128)."""
    w, h, rows = read_png(path)
    return w, h, [[TRANSPARENT if p[3] < 128 else nearest(p[:3]) for p in row] for row in rows]


# ---------------------------------------------------------------------------
# Backgrounds: 320x200 PNG -> character tiles
# ---------------------------------------------------------------------------
FRAME_CODES = {0x20, 0x70, 0x6E, 0x6D, 0x7D, 0x40, 0x5D, 0xA0, 0x66, 0x6B, 0x73}


TEXT_CODES = set(range(0, 64)) | set(range(65, 91)) | {0x64}   # font letters... 0x64: "_"


def reserved_codes(menu_codes, frame_codes=(), reversed_text=False):
    """Screen codes the client needs for text: font letters, digits, punctuation,
    frame characters (the built-in styles' and frame_codes), and the reversed
    letters of the menu highlight. reversed_text: every text character's
    reversed version too (an app's text can change any time, and its cursor
    bars and reversed lines use them)."""
    res = TEXT_CODES | FRAME_CODES
    res |= set(frame_codes)
    res |= {c | 0x80 for c in menu_codes}
    if reversed_text:
        res |= {c | 0x80 for c in TEXT_CODES}
    return res


def build_background(path, bg_color, covered, menu_codes, frame_codes=()):
    """Returns the 'B' payload: 1000 screen codes, 1000 colours, tile count,
    then (slot, 8 glyph bytes) per tile.
    covered: set of (col, row) cells hidden by the text box and menu."""
    w, h, grid = to_c64(path)
    if (w, h) != (320, 200):
        raise ValueError(f"background is {w}x{h}, it must be 320x200")
    cells = {}                                   # (col,row) -> (glyph, colour)
    for row in range(25):
        for col in range(40):
            if (col, row) in covered:
                continue
            px = [grid[row * 8 + y][col * 8 + x] for y in range(8) for x in range(8)]
            fg_counts = Counter(c for c in px if c not in (bg_color, TRANSPARENT))
            if not fg_counts:
                continue
            fg = fg_counts.most_common(1)[0][0]
            glyph = bytes(sum(0x80 >> x for x in range(8)
                              if px[y * 8 + x] not in (bg_color, TRANSPARENT))
                          for y in range(8))
            cells[(col, row)] = (glyph, fg)

    slots = [c for c in range(256) if c not in reserved_codes(menu_codes, frame_codes)]
    counts = Counter(g for g, _ in cells.values() if g != b"\xff" * 8)
    keep = [g for g, _ in counts.most_common(len(slots))]
    slot_of = {g: slots[i] for i, g in enumerate(keep)}
    slot_of[b"\xff" * 8] = 0xA0                  # solid block: reverse space
    merged = len(counts) - len(keep)

    def closest(g):                              # for tiles that didn't get a slot
        bits = int.from_bytes(g, "big")
        best = min(keep, key=lambda k: bin(bits ^ int.from_bytes(k, "big")).count("1"),
                   default=None)
        if best is None or bin(bits).count("1") < bin(bits ^ int.from_bytes(best, "big")).count("1"):
            return 0x20
        return slot_of[best]

    screen, colors = bytearray([0x20] * 1000), bytearray([bg_color] * 1000)
    for (col, row), (g, fg) in cells.items():
        screen[row * 40 + col] = slot_of.get(g) if g in slot_of else closest(g)
        colors[row * 40 + col] = fg
    tiles = b"".join(bytes([slot_of[g]]) + g for g in keep)
    info = f"{len(keep)} tiles" + (f", {merged} more merged into similar ones" if merged else "")
    return bytes(screen) + bytes(colors) + bytes([len(keep)]) + tiles, info


# ---------------------------------------------------------------------------
# Sprites: 24x21 PNG (hires) or 12x21 / 24x21 PNG (multicolour)
# ---------------------------------------------------------------------------
def build_sprite(path, multicolor, mc1, mc2):
    """Returns (colour, 63 data bytes). Transparent pixels (alpha < 128, or the
    top-left pixel's colour if the PNG has no transparency) are left empty."""
    w, h, grid = to_c64(path)
    _, _, rows = read_png(path)
    if all(p[3] >= 128 for row in rows for p in row):    # no alpha: top-left = see-through
        key = grid[0][0]
        grid = [[TRANSPARENT if c == key else c for c in row] for row in grid]
    if multicolor and w == 24:
        grid = [row[::2] for row in grid]                # wide pixels: every other column
        w = 12
    want = (12 if multicolor else 24, 21)
    if (w, h) != want:
        raise ValueError(f"sprite is {w}x{h}, it must be {want[0]}x{want[1]}"
                         + (" (or 24x21 with double-wide pixels)" if multicolor else ""))
    opaque = Counter(c for row in grid for c in row if c != TRANSPARENT)
    if multicolor:
        own = Counter({c: n for c, n in opaque.items() if c not in (mc1, mc2)})
        color = own.most_common(1)[0][0] if own else 1
        choices = {color: 0b10, mc1: 0b01, mc2: 0b11}
    else:
        color = opaque.most_common(1)[0][0] if opaque else 1
    data = bytearray()
    for row in grid:
        bits = 0
        for c in row:
            if multicolor:
                if c == TRANSPARENT:
                    v = 0
                elif c in choices:
                    v = choices[c]
                else:                                    # nearest of the three colours
                    r, g, b = PALETTE[c]
                    v = choices[min(choices, key=lambda k: sum(
                        (p - q) ** 2 for p, q in zip(PALETTE[k], (r, g, b))))]
                bits = bits << 2 | v
            else:
                bits = bits << 1 | (c != TRANSPARENT)
        data += bits.to_bytes(3, "big")
    return color, bytes(data)


# ---------------------------------------------------------------------------
# Picture pages: multicolour bitmap (Koala layout), 160x200 with wide pixels
# ---------------------------------------------------------------------------
def build_picture(path, background=None):
    """Returns (bitmap 8000 bytes, screen 1000, colour RAM 1000, background colour).
    Accepts a Koala file (.kla/.koa) as is, or a PNG that is 160x200 or 320x200
    (pixel pairs are averaged). Each 4x8 block can use the background colour plus
    3 others; extra colours in a block become the nearest of those."""
    if str(path).lower().endswith((".kla", ".koa")):
        data = open(path, "rb").read()
        if len(data) < 10003:
            raise ValueError("Koala file is too short")
        d = data[2:]
        return d[:8000], d[8000:9000], d[9000:10000], d[10000] & 15

    w, h, rows = read_png(path)
    if (w, h) not in ((160, 200), (320, 200)):
        raise ValueError(f"picture is {w}x{h}, it must be 160x200 or 320x200")
    if w == 320:                                        # average each pixel pair
        rows = [[tuple((a + b) // 2 for a, b in zip(row[x][:3], row[x + 1][:3]))
                 for x in range(0, 320, 2)] for row in rows]
    else:
        rows = [[p[:3] for p in row] for row in rows]
    grid = [[nearest(p) for p in row] for row in rows]
    if background is None:
        background = Counter(c for row in grid for c in row).most_common(1)[0][0]

    bitmap, screen, colram = bytearray(8000), bytearray(1000), bytearray(1000)
    for cy in range(25):
        for cx in range(40):
            px = [grid[cy * 8 + y][cx * 4 + x] for y in range(8) for x in range(4)]
            others = [c for c, _ in Counter(c for c in px if c != background).most_common(3)]
            others += [background] * (3 - len(others))          # unused slots
            c1, c2, c3 = others
            code = {background: 0, c1: 1, c2: 2, c3: 3}
            code[background] = 0
            choices = [background, c1, c2, c3]
            for y in range(8):
                byte = 0
                for x in range(4):
                    c = px[y * 4 + x]
                    if c in code:
                        v = code[c]
                    else:                                       # nearest of the four
                        r, g, b = PALETTE[c]
                        v = min(range(4), key=lambda i: sum(
                            (p - q) ** 2 for p, q in zip(PALETTE[choices[i]], (r, g, b))))
                    byte = byte << 2 | v
                bitmap[(cy * 40 + cx) * 8 + y] = byte
            screen[cy * 40 + cx] = c1 << 4 | c2
            colram[cy * 40 + cx] = c3
    return bytes(bitmap), bytes(screen), bytes(colram), background


def picture_payload(path, background=None):
    """'P' payload, laid out to land exactly where the client shows it:
    colour RAM data at $5800, screen at $5C00, bitmap at $6000, background at $7F40."""
    bitmap, screen, colram, bg = build_picture(path, background)
    pad = bytes(24)
    return colram + pad + screen + pad + bitmap + bytes([bg])
