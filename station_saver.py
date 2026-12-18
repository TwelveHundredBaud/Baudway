"""The screen saver: a logo bouncing round a black screen.

The server keeps the time: a visitor who sends nothing but keep-alives for
their saver time (their profile's choice; site.toml [saver] minutes for
guests and anyone who hasn't chosen) gets the saver with the next update.
On a C64 it's a module (modules/saver, pages/_shared/modules/saver.prg), so
it only runs for visitors who allowed modules; the web client has its own
(sent as 'Y' "saver"). Anything from the C64 takes it away again.

The savers: a folder each in pages/_shared/savers, with a saver.toml:

    title = "Baudway logo"       # what members see on their profile
    about = "The Baudway logo, a new colour at each edge."
    author = "Baudway"
    logo = "logo.png"            # in this folder: any PNG (see below)
    colours = "edge"             # a new colour at each edge, or "moving"
    # module = "mysaver.prg"     # a saver module of your own (this folder or
    #                            # pages/_shared/modules; default saver.prg, the
    #                            # bouncing logo); it gets the logo as its data
    # vic20 = "myvicsaver.prg"   # the VIC-20's (default saver_vic20.prg: the logo
    #                            # as up to 23 characters, a character at a time)

site.toml:

    [saver]
    minutes = 5                  # 0: no saver unless a member turns it on
    default = "baudway"          # the saver guests (and members who haven't
                                 # chosen) get: a folder in pages/_shared/savers

Members choose the time and the saver on their profile.

The logo: its shape is what isn't background (with transparency, the
opaque pixels; without, every pixel that isn't the corners' colour), cut
to that shape and, if it's bigger than eight sprites hold (96 x 42, 48 x 84
or 192 x 21 pixels), scaled down to fit. One colour at a time (the saver
changes it), so the PNG's colours don't matter. Small and bold works best.
"""
from pathlib import Path

import station_gfx as gfx

MODULE = "saver.prg"                     # the bouncing logo (modules/saver)
VIC_MODULE = "saver_vic20.prg"           # the VIC-20's (a character at a time)
VIC_CELLS = 23                           # characters the VIC-20's logo can have
VIC_ASPECT = 1.6                         # a VIC-20 pixel is this much wider than tall
FOLDER = "savers"                        # pages/_shared/savers/<name>/saver.toml
CHOICES = [0, 2, 5, 10, 15, 30]          # minutes a member can pick (0: off)
LAYOUTS = [(4, 2), (2, 4), (8, 1), (3, 2), (2, 3), (1, 8)]   # sprites across, down
_cache = {}


def shape_of(path: Path) -> list:
    w, h, rows = gfx.read_png(path)
    if any(p[3] < 255 for row in rows for p in row):
        on = [[p[3] >= 128 for p in row] for row in rows]
    else:
        corners = [rows[0][0][:3], rows[0][w - 1][:3], rows[h - 1][0][:3], rows[h - 1][w - 1][:3]]
        bg = max(set(corners), key=corners.count)
        on = [[sum(abs(a - b) for a, b in zip(p[:3], bg)) > 96 for p in row] for row in rows]
    ys = [y for y in range(h) if any(on[y])]
    xs = [x for x in range(w) if any(on[y][x] for y in range(h))]
    if not ys:
        raise ValueError("the picture is empty (all background)")
    return [row[xs[0]:xs[-1] + 1] for row in on[ys[0]:ys[-1] + 1]]


def scaled(on: list, w: int, h: int) -> list:
    """Down to w x h: a pixel is on if at least a third of what it covers is."""
    sh, sw = len(on), len(on[0])
    out = []
    for y in range(h):
        y0, y1 = y * sh // h, max((y + 1) * sh // h, y * sh // h + 1)
        row = []
        for x in range(w):
            x0, x1 = x * sw // w, max((x + 1) * sw // w, x * sw // w + 1)
            n = sum(on[yy][xx] for yy in range(y0, y1) for xx in range(x0, x1))
            row.append(n * 3 >= (y1 - y0) * (x1 - x0))
        out.append(row)
    return out


def fit(on: list):
    """(sprites across, down, the shape) in the layout that shows it biggest."""
    h, w = len(on), len(on[0])
    best = None
    for cols, rows in LAYOUTS:
        s = min(1.0, cols * 24 / w, rows * 21 / h)
        need_c, need_r = -(-round(w * s) // 24), -(-round(h * s) // 21)
        if need_c * need_r <= 8 and (best is None or s > best[0] + 1e-9):
            best = (s, need_c, need_r)
    s, cols, rows = best
    nw, nh = max(1, round(w * s)), max(1, round(h * s))
    return cols, rows, (on if (nw, nh) == (w, h) else scaled(on, nw, nh))


def logo(path: Path):
    """(cols, rows, shape) for a PNG, kept while the file doesn't change."""
    key = (path, path.stat().st_mtime)
    if key not in _cache:
        _cache.clear()
        _cache[key] = fit(shape_of(path))
    return _cache[key]


def module_data(path: Path, moving: bool) -> bytes:
    """The saver module's data area: the layout (64 bytes) and the shapes."""
    cols, rows, shape = logo(path)
    h, w = len(shape), len(shape[0])
    xs, ys, shapes = [], [], b""
    for r in range(rows):
        for c in range(cols):
            block = bytearray(64)
            for y in range(21):
                for x in range(24):
                    px, py = c * 24 + x, r * 21 + y
                    if py < h and px < w and shape[py][px]:
                        block[y * 3 + x // 8] |= 0x80 >> (x % 8)
            xs.append(c * 24)
            ys.append(r * 21)
            shapes += bytes(block)
    n = len(xs)
    head = bytes([n, 1 if moving else 0, (cols * 24) & 255, (cols * 24) >> 8, rows * 21])
    head += bytes((xs + [0] * 8)[:8]) + bytes((ys + [0] * 8)[:8])
    return head.ljust(64, b"\0") + shapes


def vic_fit(on: list):
    """(characters across, down, the shape) for the VIC-20: at most
    VIC_CELLS characters, the shape squeezed sideways for its wide pixels,
    as big as fits (never bigger than the PNG)."""
    h, w = len(on), len(on[0])
    best = None
    for cols in range(1, 23):
        for rows in range(1, 24):
            if cols * rows > VIC_CELLS:
                break
            s = min(1.0, cols * 8 * VIC_ASPECT / w, rows * 8 / h)
            if best is None or s > best[0] + 1e-9 or \
                    (abs(s - best[0]) <= 1e-9 and cols * rows < best[1] * best[2]):
                best = (s, cols, rows)
    s = best[0]
    nw, nh = max(1, min(best[1] * 8, round(w * s / VIC_ASPECT))), max(1, min(best[2] * 8, round(h * s)))
    cols, rows = -(-nw // 8), -(-nh // 8)
    return cols, rows, (on if (nw, nh) == (w, h) else scaled(on, nw, nh))


def vic_data(path: Path, moving: bool) -> bytes:
    """The VIC-20 saver module's data: width and height in characters, the
    colour mode, then the characters (8 bytes each, row by row), the shape
    in the middle of them."""
    key = ("vic", path, path.stat().st_mtime)
    if key not in _cache:
        _cache[key] = vic_fit(shape_of(path))
    cols, rows, shape = _cache[key]
    h, w = len(shape), len(shape[0])
    ox, oy = (cols * 8 - w) // 2, (rows * 8 - h) // 2
    out = bytearray([cols, rows, 1 if moving else 0])
    for r in range(rows):
        for c in range(cols):
            for y in range(8):
                py = r * 8 + y - oy
                b = 0
                for x in range(8):
                    px = c * 8 + x - ox
                    if 0 <= py < h and 0 <= px < w and shape[py][px]:
                        b |= 0x80 >> x
                out.append(b)
    return bytes(out)


def web_data(path: Path, moving: bool) -> bytes:
    """For the web client's saver ('Y' "saver"): width (2 bytes), height,
    moving, then the rows, a bit a pixel (high bit first)."""
    _, _, shape = logo(path)
    h, w = len(shape), len(shape[0])
    out = bytearray([w & 255, w >> 8, h, 1 if moving else 0])
    for row in shape:
        for x in range(0, w, 8):
            out.append(sum(0x80 >> b for b in range(8) if x + b < w and row[x + b]))
    return bytes(out)


def minutes_label(m: int) -> str:
    return "off" if not m else f"after {m} minute{'' if m == 1 else 's'}"


def savers(shared: Path) -> list[dict]:
    """Every saver in pages/_shared/savers, by title: {"name" (its folder),
    "title", "about", "author", "module" (file name), "vic20" (the VIC-20's
    module), "logo" (Path or None),
    "moving"}. A folder without a usable saver.toml is left out."""
    import tomllib
    out = []
    root = shared / FOLDER
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        cfg_path = d / "saver.toml"
        if not d.is_dir() or d.name.startswith(("_", ".")) or not cfg_path.is_file():
            continue
        try:
            with cfg_path.open("rb") as f:
                cfg = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError):
            continue
        logo_name = str(cfg.get("logo", "") or "")
        logo_path = d / logo_name if logo_name and (d / logo_name).is_file() else None
        out.append({"name": d.name, "title": str(cfg.get("title") or d.name),
                    "about": " ".join(str(cfg.get("about", "")).split()),
                    "author": str(cfg.get("author", "")),
                    "module": str(cfg.get("module") or MODULE),
                    "vic20": str(cfg.get("vic20") or VIC_MODULE), "folder": d, "logo": logo_path,
                    "moving": str(cfg.get("colours", cfg.get("colors", "edge"))).lower()
                    .startswith("mov")})
    return sorted(out, key=lambda e: e["title"].lower())


RENAMED = {"simplenet": "baudway", "simplenet-rainbow": "baudway-rainbow"}   # (2026-12)


def pick(shared: Path, wanted: str, default: str) -> dict | None:
    """The saver a visitor gets: theirs, else the site's default, else the first.
    Names from before the rename to Baudway find the new folders."""
    found = savers(shared)
    for name in (wanted, default):
        name = RENAMED.get(name, name) if name and not (shared / FOLDER / name).is_dir() \
            else name
        for e in found:
            if name and e["name"] == name:
                return e
    return found[0] if found else None
