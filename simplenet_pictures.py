"""Profile pictures for the SimpleNet server.

A picture is built from parts chosen on the notices panel (Your profile,
Picture): a head, eyes, a mouth, hair, facial hair, a top and an accessory,
with a skin tone, a hair colour, a clothes colour and a background colour.
Or it is one of the ready-made pictures (a joystick, a cat...). Only the
choices are saved, so nothing can show that isn't in these files, and an
improved part improves every picture that uses it.

The parts are in pages/_shared/pictures, one file per group (head.toml,
eyes.toml, ...; ready.toml for the ready-made pictures), so a server owner
can change them or add more. settings.toml there lists the groups (a server
owner can add their own), the order they're drawn in and the order of the
lines on the picture screen. Each part is 21 rows of 12 characters, the
whole picture area; later groups are drawn over earlier ones:

    .   nothing (what is under it shows)
    S   the skin tone          (ready-made pictures: their S colour)
    H   the hair colour        (ready-made pictures: their H colour)
    C   the clothes colour     (ready-made pictures: their C colour)
    B   the dark colour        (settings.toml, the same for every picture)
    W   the light colour       (settings.toml, the same for every picture)

On the C64 a picture is three multicolour sprites in the same place (one
for each of S, H and C; each pixel is in only one of them) on a solid
fourth sprite in the background colour, all double size: 48x42 pixels.
Multicolour pixels are twice as wide as they are tall, so draw faces wide.
"""
import json
import re
import threading
import tomllib
from pathlib import Path

BASE = Path(__file__).resolve().parent
FOLDER = BASE / "pages" / "_shared" / "pictures"
# The groups when settings.toml doesn't list them: (name, label), in drawing order
DEFAULT_GROUPS = [("top", "Top"), ("head", "Head"), ("extras", "Extras"),
                  ("facial_hair", "Facial hair"), ("eyes", "Eyes"), ("eyebrows", "Eyebrows"),
                  ("mouth", "Mouth"), ("hair", "Hair"), ("glasses", "Glasses"), ("hat", "Hat")]
DEFAULT_SCREEN = ["skin", "head", "eyes", "eyebrows", "mouth", "hair", "hair_color",
                  "facial_hair", "top", "clothes", "hat", "glasses", "extras", "background"]
COLOR_KEYS = {"skin": "Skin", "hair_color": "Hair colour", "clothes": "Clothes colour",
              "background": "Background"}
GROUPS = [g for g, _ in DEFAULT_GROUPS]      # (the defaults; load()["groups"] has the real ones)
COLOR_NAMES = ["black", "white", "red", "cyan", "purple", "green", "blue", "yellow",
               "orange", "brown", "light_red", "dark_grey", "grey", "light_green",
               "light_blue", "light_grey"]
SETTINGS = {"dark": "black", "light": "white",
            "skin": ["light_red", "orange", "brown", "yellow", "light_grey"],
            "hair": COLOR_NAMES, "clothes": COLOR_NAMES,
            "background": ["blue", "dark_grey", "grey", "light_blue", "cyan", "purple",
                           "green", "red", "brown", "black"]}
W, H = 12, 21

_lock = threading.Lock()
_cache = None                 # (stamp, data)


class PictureError(ValueError):
    pass


def color_number(name) -> int:
    if isinstance(name, int):
        return name & 15
    name = str(name).lower().replace(" ", "_")
    if name not in COLOR_NAMES:
        raise PictureError(f"unknown colour {name!r}")
    return COLOR_NAMES.index(name)


def nice(name) -> str:
    return str(name).replace("_", " ")


def _rows(text, where) -> list:
    rows = [r.rstrip() for r in str(text).strip("\n").split("\n")]
    if len(rows) != H:
        raise PictureError(f"{where}: {len(rows)} rows (it needs {H})")
    out = []
    for i, r in enumerate(rows):
        r = r.strip()
        if len(r) != W or any(ch not in ".SHCBW" for ch in r):
            raise PictureError(f"{where}, row {i + 1}: needs {W} of . S H C B W")
        out.append(r)
    return out


def _stamp():
    try:
        return tuple(sorted((p.name, p.stat().st_mtime) for p in FOLDER.glob("*.toml")))
    except OSError:
        return ()


def load(log=print) -> dict:
    """{"settings": {...}, "parts": {group: [(name, rows)]}, "ready": [(name, colours, rows)]}
    (read again when a file changes; a part with a mistake is left out and logged)."""
    global _cache
    stamp = _stamp()
    with _lock:
        if _cache and _cache[0] == stamp:
            return _cache[1]
    data = {"settings": dict(SETTINGS), "parts": {}, "ready": [],
            "groups": list(DEFAULT_GROUPS), "screen": list(DEFAULT_SCREEN)}
    cfg = {}
    try:
        cfg = tomllib.loads((FOLDER / "settings.toml").read_text(encoding="utf-8"))
        for k in SETTINGS:
            if k in cfg:
                data["settings"][k] = cfg[k]
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"pictures/settings.toml: {e}")
    if cfg.get("group"):                         # the groups, in drawing order
        groups = []
        for g in cfg["group"]:
            name = str(g.get("name", "")).strip().lower()
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,19}", name) or name in COLOR_KEYS \
                    or name == "ready" or name in [n for n, _ in groups]:
                log(f"pictures/settings.toml: group {name!r} isn't a usable name")
                continue
            groups.append((name, str(g.get("label") or nice(name).capitalize())))
        if groups:
            data["groups"] = groups
    names = [n for n, _ in data["groups"]]
    screen = [k for k in cfg.get("screen", DEFAULT_SCREEN) if k in names or k in COLOR_KEYS]
    for n in names:                              # (a group left off the screen list)
        if n not in screen:
            screen.insert(screen.index("background") if "background" in screen
                          else len(screen), n)
    data["screen"] = screen
    data["parts"] = {g: [] for g in names}
    for group in names:
        path = FOLDER / f"{group}.toml"
        try:
            items = tomllib.loads(path.read_text(encoding="utf-8")).get("part", [])
        except FileNotFoundError:
            continue
        except Exception as e:
            log(f"pictures/{path.name}: {e}")
            continue
        for i, p in enumerate(items):
            try:
                data["parts"][group].append((str(p["name"]), _rows(p["rows"], f"{path.name} "
                                                                    f"part {i + 1}")))
            except (KeyError, PictureError) as e:
                log(f"pictures/{path.name}: {e}")
    try:
        items = tomllib.loads((FOLDER / "ready.toml").read_text(encoding="utf-8")).get(
            "picture", [])
    except FileNotFoundError:
        items = []
    except Exception as e:
        log(f"pictures/ready.toml: {e}")
        items = []
    for i, p in enumerate(items):
        try:
            cols = {k: color_number(v) for k, v in dict(p.get("colors", {})).items()
                    if k in ("S", "H", "C", "background")}
            data["ready"].append((str(p["name"]), cols, _rows(p["rows"], f"ready.toml "
                                                               f"picture {i + 1}")))
        except (KeyError, PictureError) as e:
            log(f"pictures/ready.toml: {e}")
    with _lock:
        _cache = (stamp, data)
    return data


# ---------------------------------------------------------------------------
# Choices
# ---------------------------------------------------------------------------
def default(data=None) -> dict:
    """A plain picture: "None" in every group that has it, else its first part."""
    data = data or load()
    s = data["settings"]
    out = {}
    for g in data["parts"]:
        names = [n for n, _ in data["parts"][g]]
        out[g] = "None" if "None" in names else (names[0] if names else "")
    out.update(skin=s["skin"][0], hair_color=_pick(s["hair"], "brown"),
               clothes=_pick(s["clothes"], "red"), background=s["background"][0], ready="")
    return out


def _pick(options, want):
    return want if want in options else (options[0] if options else want)


def parse(raw) -> dict | None:
    """The saved choices (bytes or str of JSON), or None."""
    if not raw:
        return None
    try:
        got = json.loads(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw)
        return got if isinstance(got, dict) else None
    except (ValueError, UnicodeDecodeError):
        return None


def dump(choices: dict) -> bytes:
    keep = {k: str(v)[:24] for k, v in choices.items()
            if re.fullmatch(r"[a-z][a-z0-9_]{0,19}", str(k)) and v}
    out = json.dumps(keep, separators=(",", ":")).encode()
    if len(out) > 500:                           # (the column holds 512)
        raise PictureError("too many choices to save")
    return out


def _part(data, group, name):
    items = data["parts"].get(group, [])
    for n, rows in items:
        if n == name:
            return rows
    for n, rows in items:                       # (a part that was removed: none, or the first)
        if n == "None":
            return rows
    return items[0][1] if items else None


def _migrate(choices, data):
    """A group that was split or renamed: a saved part name finds its new group
    (e.g. the old "accessory" Glasses -> glasses)."""
    out = dict(choices)
    for key, value in choices.items():
        if key in data["parts"] or key in COLOR_KEYS or key == "ready" or not value:
            continue
        for g in data["parts"]:
            if g not in choices and any(n == value for n, _ in data["parts"][g]):
                out[g] = value
                break
    return out


def _col(value, fallback):
    try:
        return color_number(value)
    except PictureError:
        return color_number(fallback)


# ---------------------------------------------------------------------------
# Building the sprites
# ---------------------------------------------------------------------------
def compose(choices: dict, data=None) -> dict:
    """{"grid": 21 rows of codes, "colors": {"S","H","C": n}, "background": n,
    "dark": n, "light": n, "shapes": [63 bytes x 3]} for the C64."""
    data = data or load()
    s = data["settings"]
    d = default(data)
    ready = choices.get("ready")
    pic = next((p for p in data["ready"] if p[0] == ready), None) if ready else None
    if pic is not None:
        grid = [list(r) for r in pic[2]]
        cols = {"S": pic[1].get("S", 1), "H": pic[1].get("H", 1), "C": pic[1].get("C", 1)}
        bg = _col(choices.get("background"), d["background"])
        if "background" in pic[1] and not choices.get("background"):
            bg = pic[1]["background"]
    else:
        choices = _migrate(choices, data)
        grid = [["."] * W for _ in range(H)]
        for g, _ in data["groups"]:
            rows = _part(data, g, choices.get(g, d.get(g)))
            if not rows:
                continue
            for y in range(H):
                for x in range(W):
                    if rows[y][x] != ".":
                        grid[y][x] = rows[y][x]
        cols = {"S": _col(choices.get("skin"), d["skin"]),
                "H": _col(choices.get("hair_color"), d["hair_color"]),
                "C": _col(choices.get("clothes"), d["clothes"])}
        bg = _col(choices.get("background"), d["background"])
    shapes = []
    for own in ("S", "H", "C"):                 # B and W go in the first sprite
        data_ = bytearray()
        for y in range(H):
            bits = 0
            for x in range(W):
                c = grid[y][x]
                v = 2 if c == own else 1 if (c == "B" and own == "S") else \
                    3 if (c == "W" and own == "S") else 0
                bits = bits << 2 | v
            data_ += bits.to_bytes(3, "big")
        shapes.append(bytes(data_))
    return {"grid": ["".join(r) for r in grid], "colors": cols, "background": bg,
            "dark": _col(s["dark"], "black"), "light": _col(s["light"], "white"),
            "shapes": shapes}


SOLID = b"\xff" * 63          # the background sprite (hi-res, every pixel on)


def draw(game, pic: dict, x: int, y: int, first: int = 0):
    """Show a composed picture with ctx.game at pixel x, y (top left; 48x42),
    using sprites first..first+3 and shapes "pic0".."pic3"."""
    if first not in game.sprites:               # (this also turns all sprites off)
        game.sprite_colors(pic["dark"], pic["light"])
    for i in range(3):
        name = f"pic{i}"
        if game.shape_data.get(name) != pic["shapes"][i] or ("shape", name) in game.stale:
            game.shape(name, data=pic["shapes"][i])
    if game.shape_data.get("pic3") != SOLID or ("shape", "pic3") in game.stale:
        game.shape("pic3", data=SOLID)
    for i, own in enumerate(("S", "H", "C")):
        game.sprite(first + i, f"pic{i}", x, y, pic["colors"][own], multicolor=True,
                    wide=True, tall=True)
    game.sprite(first + 3, "pic3", x, y, pic["background"], wide=True, tall=True)


def hide(game, first: int = 0):
    for i in range(4):
        game.hide(first + i)


def preview_png(pic: dict, path, scale: int = 4):
    """A PNG of the picture as the C64 shows it (for checking parts)."""
    from PIL import Image
    import simplenet_gfx as gfx
    img = Image.new("RGB", (W * 2 * 2 * scale, H * 2 * scale), gfx.PALETTE[pic["background"]])
    px = img.load()
    for y, row in enumerate(pic["grid"]):
        for x, c in enumerate(row):
            if c == ".":
                continue
            col = pic["colors"].get(c) if c in "SHC" else pic["dark"] if c == "B" else pic["light"]
            for dy in range(2 * scale):
                for dx in range(4 * scale):
                    px[x * 4 * scale + dx, y * 2 * scale + dy] = gfx.PALETTE[col]
    img.save(path)
