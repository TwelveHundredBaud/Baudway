#!/usr/bin/env python3
"""SimpleNet server for the C64 client (client/simplenet_client.asm).

Site settings come from site.toml; every subfolder of pages/ is one menu page.
Folders are listed in name order, so prefix them with numbers (10-welcome,
20-news, ...). Folders starting with "_" or "." are not pages; pages/_shared
holds music and sound effects that several pages use. Pages are re-read each
time a C64 sends HELLO, so edits show up on the next connection.

A page folder that contains page folders of its own is a sub-menu: choosing
it shows its pages instead (with "< Back" first) and its text.txt as an
introduction. Pages in a sub-menu use its layout and music unless they set
their own. type = "menu" in page.toml makes any folder a sub-menu.

A page can hide the menu and use the whole screen with  fullscreen = true  in
page.toml (and [fullscreen_box] / [fullscreen_screen] for its layout then).
The <- key on the C64 brings the menu back (MENU); apps can switch with
ctx.fullscreen(True/False).

A page folder can contain:
  page.toml   optional settings (see pages/_template/page.toml)
  text.txt    the page text (UTF-8). A line containing only "---" starts a new
              screenful. Long lines are word-wrapped, leading spaces are kept.
  music.sid   music for the page (or music_pal.sid / music_ntsc.sid)
  sound.sfx   sound effect played when the page opens (text format, see
              pages/_template/sound.sfx)
  background.png   320x200 picture behind the text box and menu
  picture.png full-screen picture shown when the page opens (160x200 or
              320x200 PNG, or a Koala .kla/.koa file); any key goes on to the page
  sprites     PNG files listed in page.toml ([[sprite]] entries)

App pages (type = "app" and an app.py in the folder) are explained in
simplenet_apps.py; their database settings go in database.toml.

Notices (new mail, game invites, notes): simplenet_notify.py. The server
pushes the badge between replies; F4 (NOTICES) opens pages/12-notices.

User names: visitors log in on the login page (pages/15-login). Groups
(owner, moderator, user, guest), permissions, bans and who may open which
page: see simplenet_admin.py and the Admin page (pages/95-admin).

Modules (machine code add-ons a page sends to the C64, [module] in page.toml)
are explained in simplenet_modules.py; module authors start from
modules/template/template.asm.

Protocol, C64 -> server: ASCII lines ending in LF: HELLO PAL|NTSC, GET n, QUIT,
  KEY n, LINE text, CANCEL, POLL (the last four for app pages), MENU (<- on a
  full-screen page), HELP (F1: the page's help.txt, else the site's
  help.txt, as an 'H' message), PING (keep-alive, no reply), ALLOW Y|N (the
  visitor's answer to "Allow?" for modules, no reply), MOD text (from a module;
  answered like KEY). A visitor who sends nothing
  for site.toml [server] idle_minutes (default 30) is disconnected.
Protocol, server -> C64: type (1 byte), length (2 bytes LE), payload
  'B' background, 'L' layout, 'M' music, 'X' sound effect, 'P' picture,
  'A' app settings, 'I' input request, 'G' game script (also carries a
  page's sprites), 'C' module code (empty: remove the module), 'D' module
  data, 'T' text (always last).
  'N' notification (3 bytes, sent on its own at any time): the C64 answers
  with POLL when it is ready, and gets the app's update.
  See simplenet_client.asm for the payloads. A plain "HELLO" (the step 1
  client) gets only 'L' and 'T' messages.

Run:  python3 simplenet_server.py [-n ADDRESS] [-p PORT]
  -n/--network  address to listen on (default: site.toml [server] host, 0.0.0.0)
  -p/--port     port to listen on    (default: site.toml [server] port, 6400)

Needs Python 3.11 or newer (for tomllib).
"""
import argparse
import asyncio
import base64
import binascii
import faulthandler
import ipaddress
import os
import re
import signal
import struct
import sys
import textwrap
import threading
import time
import traceback
from wave import Error as wave_error
from zlib import error as zlib_error
from pathlib import Path

if sys.version_info < (3, 11):
    raise SystemExit("SimpleNet needs Python 3.11 or newer")
import tomllib

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_gfx as gfx
import simplenet_modules as modules
import simplenet_transfer as transfer
import simplenet_websocket as websocket
import simplenet_notify as notify
import simplenet_social as social
import simplenet_text as rich

BASE = Path(__file__).resolve().parent
SITE_FILE = BASE / "site.toml"
HELP_FILE = BASE / "help.txt"
DEFAULT_HELP = """SimpleNet keys

  CRSR UP/DOWN   choose a page
  RETURN         open the page
  SPACE/CRSR RIGHT, CRSR LEFT   paging
  F1 help    F2 another site
  <- show a hidden menu

Press any key to go back."""
PAGES_DIR = BASE / "pages"
SHARED_DIR = PAGES_DIR / "_shared"

# Must match the memory map in client/simplenet_client.asm
LAYOUT_BUF = 768
TEXT_BUF = 0xFF00 - 0xE000     # $E000-$FEFF, in the RAM under the KERNAL
SFX_BUF = 256
MUSIC_START, MUSIC_END = 0x1000, 0x3000
MAX_LINES = 200          # keeps line numbers on the C64 within 8 bits

# Machine timing
CPU_HZ = {"pal": 985248, "ntsc": 1022727}
FRAME_CYCLES = {"pal": 312 * 63, "ntsc": 263 * 65}
KERNAL_TIMER = {"pal": 0x4025, "ntsc": 0x4295}      # the KERNAL's ~60 Hz interrupt

COLORS = {name: i for i, name in enumerate([
    "black", "white", "red", "cyan", "purple", "green", "blue", "yellow",
    "orange", "brown", "light_red", "dark_grey", "grey", "light_green",
    "light_blue", "light_grey",
])}
STYLES = {"none": 0, "lines": 1, "solid": 2, "checker": 3}
# Frame characters (screen codes): top-left, top-right, bottom-left, bottom-right,
# horizontal, vertical, divider left end, divider right end. [box]/[menu] style
# = one of these names, or a list of 8 screen codes of your own.
FRAME_STYLES = {
    "none":    [0x20] * 8,
    "lines":   [0x70, 0x6E, 0x6D, 0x7D, 0x40, 0x5D, 0x6B, 0x73],
    "solid":   [0xA0] * 8,
    "checker": [0x66] * 8,
}
LAYOUT_HEAD = 35             # the 'L' message before the menu items (see build_layout)

DEFAULT_SITE = {
    "server": {"host": "0.0.0.0", "port": 6400, "idle_minutes": 30},
    "screen": {"background": "black", "border": "dark_grey"},
    "box": {"x": 1, "y": 1, "w": 38, "h": 15, "style": "lines",
            "frame": "light_blue", "text": "white"},
    "menu": {"x": 1, "y": 17, "w": 38, "h": 7, "style": "solid",
             "frame": "blue", "text": "light_grey", "highlight": "yellow"},
    "sound": {},
    "intro": {"page": "", "pages": []},
    "notify": {"page": "12-notices", "sprite": 7, "slot": 15, "x": 0, "y": 0,
               "seconds": 4, "repeat_sound": 20},
    "text": {"color_module": "", "color_about": "It shows the coloured text on this site."},
    "vic20": {                     # the VIC-20 client's 22x23 screen (site.toml [vic20.box] etc.)
        "screen": {"background": "black", "border": "blue"},
        "box": {"x": 0, "y": 0, "w": 22, "h": 16, "style": "lines",
                "frame": "cyan", "text": "white"},
        "menu": {"x": 0, "y": 16, "w": 22, "h": 7, "style": "solid",
                 "frame": "blue", "text": "white", "highlight": "yellow"},
    },
}
VIC_W, VIC_H = 22, 23          # the VIC-20's screen (characters)
# The VIC-20 shows only colours 0-7 for characters (bit 3 of colour RAM
# means multicolour) and border; C64 colours 8-15 become the nearest of them.
VIC_FG = [0, 1, 2, 3, 4, 5, 6, 7, 7, 2, 2, 6, 1, 5, 3, 1]
# Its background can be 0-15, but 8-15 aren't the C64's (orange, light orange,
# pink, light cyan, light purple, light green, light blue, light yellow).
VIC_BG = [0, 1, 2, 3, 4, 5, 6, 7, 8, 8, 10, 0, 0, 13, 14, 1]
LAYOUT_SECTIONS = ("screen", "box", "menu")

# Typographic characters that often sneak into text files
UNICODE_FIXES = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", "…": "...", " ": " ", "\t": "    ",
})


# ---------------------------------------------------------------------------
# Loading the site and pages
# ---------------------------------------------------------------------------
class Page:
    def __init__(self, folder: Path, cfg: dict, error: str | None = None):
        self.folder = folder
        self.cfg = cfg
        self.title = str(cfg.get("title", title_from_folder(folder.name)))
        self.kind = str(cfg.get("type", "")).lower() or (
            "menu" if has_page_folders(folder) else "text")
        self.text_file = str(cfg.get("text", "text.txt"))
        self.error = error

    def text(self) -> str:
        if self.error:
            return f"This page has a problem:\n\n{self.error}"
        try:
            return (self.folder / self.text_file).read_text(encoding="utf-8")
        except FileNotFoundError:
            if self.kind == "menu":
                return "Choose a page from the menu."
            return f"No {self.text_file} in this page's folder."
        except (OSError, UnicodeDecodeError) as e:
            return f"Could not read {self.text_file}:\n\n{e}"


class OverflowPage(Page):
    """The "More >" entry a menu gets when its pages don't all fit: a
    sub-menu holding the rest (the C64 keeps the menu in a small buffer)."""
    def __init__(self, folder: Path, title: str, rest: list):
        super().__init__(folder, {"title": title, "type": "menu"})
        self.rest = rest

    def text(self) -> str:
        return "More pages: choose one from the menu."


def overflow_holds(over: "OverflowPage", name: str) -> bool:
    """Is page folder `name` behind this "More >" (or a "More >" inside it)?"""
    return any(p.folder.name == name if not isinstance(p, OverflowPage)
               else overflow_holds(p, name) for p in over.rest)


def has_page_folders(folder: Path) -> bool:
    try:
        return any(p.is_dir() and not p.name.startswith(("_", ".")) for p in folder.iterdir())
    except OSError:
        return False


def read_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def title_from_folder(name: str) -> str:
    name = re.sub(r"^\d+[-_ ]*", "", name)          # drop "10-" style prefixes
    return name.replace("-", " ").replace("_", " ").strip().capitalize() or "Untitled"


def merge(base: dict, extra: dict) -> dict:
    out = {k: dict(v) for k, v in base.items()}
    for section, values in extra.items():
        if isinstance(values, dict):
            out.setdefault(section, {}).update(values)
    return out


def load_site() -> dict:
    try:
        user = read_toml(SITE_FILE)
    except (tomllib.TOMLDecodeError, OSError) as e:
        print(f"site.toml: {e} (using defaults)")
        user = {}
    return merge(DEFAULT_SITE, user)


def load_pages(where: Path = PAGES_DIR) -> list[Page]:
    pages = []
    if not where.is_dir():
        print(f"no pages folder at {where}")
        return pages
    for folder in sorted(where.iterdir(), key=lambda p: p.name.lower()):
        if not folder.is_dir() or folder.name.startswith(("_", ".")):
            continue
        try:
            cfg = read_toml(folder / "page.toml")
        except (tomllib.TOMLDecodeError, OSError) as e:
            print(f"{folder.name}: page.toml: {e}")
            pages.append(Page(folder, {}, f"page.toml: {e}"))
            continue
        if not cfg.get("hidden", False):
            pages.append(Page(folder, cfg))
    return pages


def page_layout(site: dict, page: Page | None) -> dict:
    """The site's layout with the page's [screen]/[box]/[menu] changes applied."""
    if page is None:
        return site
    extra = {k: v for k, v in page.cfg.items() if k in LAYOUT_SECTIONS}
    if not extra:
        return site
    merged = merge(site, extra)
    try:
        check_geometry(merged)
    except ValueError as e:
        print(f"{page.folder.name}: {e} (using the site layout)")
        return site
    return merged


# ---------------------------------------------------------------------------
# Conversion to what the C64 expects
# ---------------------------------------------------------------------------
def color(value) -> int:
    if isinstance(value, int):
        return value & 15
    return COLORS.get(str(value).lower().replace(" ", "_"), 1)


def style(value) -> int:
    """The old style number (the step 1 client)."""
    if isinstance(value, int):
        return value & 3
    return STYLES.get(str(value).lower(), 1)


def frame_chars(value) -> bytes:
    """8 frame characters from a style name or a list of screen codes."""
    if isinstance(value, (list, tuple)):
        codes = [int(v) & 255 for v in value][:8]
        if len(codes) < 8:                           # (no divider ends given: use the sides)
            codes += [codes[5] if len(codes) > 5 else 0x20] * (8 - len(codes))
        return bytes(codes)
    if isinstance(value, int):
        value = {v: k for k, v in STYLES.items()}.get(value & 3, "lines")
    return bytes(FRAME_STYLES.get(str(value).lower(), FRAME_STYLES["lines"]))


def dividers(box: dict) -> bytes:
    """The box's dividing lines: up to 2 inner rows (0 = the first row inside
    the frame), as rows from the top of the frame (0 = none)."""
    rows = box.get("dividers", box.get("divider", []))
    if isinstance(rows, int):
        rows = [rows]
    out = [int(r) + 1 for r in list(rows)[:2] if 0 <= int(r) <= box["h"] - 3]
    return bytes((out + [0, 0])[:2])


HELP_ROWS = 23                 # lines on a help screen


def trim_blank(lines: list) -> list:
    """Without the empty lines at the start and the end."""
    while lines and not lines[0]:
        lines = lines[1:]
    while lines and not lines[-1]:
        lines = lines[:-1]
    return lines


def c64_ascii(s: str) -> bytes:
    """Text for the client's ASCII messages (help, "Allow?"): £ goes as "\\"
    (the byte the C64's £ key types, shown as £), anything else odd as "?"."""
    return bytes(0x5C if ch == "£" else ord(ch) if " " <= ch <= "~" else 63 for ch in s)


def screen_codes(s: str) -> bytes:
    """ASCII -> C64 screen codes for the lower/upper case character set."""
    out = bytearray()
    for ch in s:
        c = ord(ch)
        if "a" <= ch <= "z":
            out.append(c - 96)
        elif "A" <= ch <= "Z":
            out.append(c)
        elif ch == "@":
            out.append(0)
        elif 32 <= c <= 63:
            out.append(c)
        else:
            out.append({"[": 0x1B, "£": 0x1C, "]": 0x1D, "^": 0x1E,
                        "_": 0x64}.get(ch, 0x3F))     # "_": the C64's bottom-line character
    return bytes(out)


def check_geometry(site: dict) -> None:
    for name in ("box", "menu"):
        r = site[name]
        if name == "menu" and r["w"] == 0:            # no menu (full-screen page)
            continue
        if r["w"] < 3 or r["h"] < 3 or r["x"] + r["w"] > 40 or r["y"] + r["h"] > 25:
            raise ValueError(f"[{name}] does not fit on the 40x25 screen")


def full_layout(lay: dict, page: Page) -> dict:
    """The layout while a page hides the menu: [fullscreen_box] (default: the
    whole screen) and [fullscreen_screen] from its page.toml."""
    extra = {"box": {"x": 0, "y": 0, "w": 40, "h": 25, **page.cfg.get("fullscreen_box", {})},
             "menu": {"w": 0}}
    if isinstance(page.cfg.get("fullscreen_screen"), dict):
        extra["screen"] = page.cfg["fullscreen_screen"]
    merged = merge(lay, extra)
    try:
        check_geometry(merged)
    except ValueError as e:
        print(f"{page.folder.name}: fullscreen_box: {e} (using the whole screen)")
        merged = merge(lay, {"box": {"x": 0, "y": 0, "w": 40, "h": 25}, "menu": {"w": 0}})
    return merged


def vic_layout(site: dict, full: bool = False) -> dict:
    """The VIC-20's layout: site.toml [vic20] (page.toml layouts are for the
    C64's 40 columns and don't apply), colours it can show; full: the whole
    screen for the text box (a full-screen page)."""
    v = site.get("vic20", {})
    lay = dict(site)
    for k in LAYOUT_SECTIONS:
        lay[k] = {**DEFAULT_SITE["vic20"][k], **(v.get(k) or {})}
    lay["screen"]["background"] = VIC_BG[color(lay["screen"]["background"])]
    lay["screen"]["border"] = VIC_FG[color(lay["screen"]["border"])]
    for k in ("box", "menu"):
        for c in ("frame", "text", "highlight"):
            if c in lay[k]:
                lay[k][c] = VIC_FG[color(lay[k][c])]
    if full:
        lay["box"] = {**lay["box"], "x": 0, "y": 0, "w": VIC_W, "h": VIC_H}
        lay["menu"] = {**lay["menu"], "w": 0}
    try:
        check_geometry(lay)
    except ValueError as e:
        print(f"[vic20]: {e} (using the default VIC-20 layout)")
        return vic_layout({}, full)
    if lay["box"]["x"] + lay["box"]["w"] > VIC_W or lay["box"]["y"] + lay["box"]["h"] > VIC_H \
            or (lay["menu"]["w"] and (lay["menu"]["x"] + lay["menu"]["w"] > VIC_W
                                      or lay["menu"]["y"] + lay["menu"]["h"] > VIC_H)):
        if v:
            print("[vic20]: the box or menu doesn't fit on the 22x23 screen (using the default)")
            return vic_layout({}, full)
    return lay


def message(kind: bytes, payload: bytes) -> bytes:
    return kind + struct.pack("<H", len(payload)) + payload


def build_layout(lay: dict, titles: list[str], sel: int | None = None) -> bytes:
    """'L' message. sel = menu entry to highlight (None: the step 1 client's format)."""
    scr, b, m = lay["screen"], lay["box"], lay["menu"]
    if m["w"] == 0:                                  # no menu on this page
        titles, sel = [], (0 if sel is not None else None)
        m = {**m, "x": 0, "y": 0, "h": 0}
    miw = max(m["w"] - 2, 1)
    head = LAYOUT_HEAD if sel is not None else 18
    most = min((LAYOUT_BUF - head) // miw, 100)     # the menu scrolls; this is buffer space
    if len(titles) > most:
        print(f"menu: only the first {most} of {len(titles)} entries fit (make [menu] narrower)")
    titles = titles[:most]
    if sel is None:                                  # the step 1 client: style numbers
        payload = bytes([
            color(scr["background"]), color(scr["border"]),
            b["x"], b["y"], b["w"], b["h"], style(b["style"]), color(b["frame"]),
            color(b["text"]),
            m["x"], m["y"], m["w"], m["h"], style(m["style"]), color(m["frame"]),
            color(m["text"]), color(m["highlight"]), len(titles)])
    else:                                            # bytes 6 and 13: the box's dividers;
        div = dividers(b)                            # 19-34: the frame characters
        payload = bytes([
            color(scr["background"]), color(scr["border"]),
            b["x"], b["y"], b["w"], b["h"], div[0], color(b["frame"]), color(b["text"]),
            m["x"], m["y"], m["w"], m["h"], div[1], color(m["frame"]), color(m["text"]),
            color(m["highlight"]), len(titles), min(sel, max(len(titles) - 1, 0)),
        ]) + frame_chars(b["style"]) + frame_chars(m["style"])
    for t in titles:
        payload += screen_codes(" " + t.translate(UNICODE_FIXES))[:miw].ljust(miw, b" ")
    return message(b"L", payload)


REVERSE = "\x12"     # a page or app text line starting with this shows in reverse (a bar)


def wrap(text: str, width: int, height: int) -> list[str]:
    lines = []
    for raw in text.translate(UNICODE_FIXES).splitlines():
        raw = raw.rstrip()
        if raw.strip() == "---":                     # start a new screenful
            if lines and len(lines) % height:
                lines += [""] * (height - len(lines) % height)
            continue
        if not raw:
            lines.append("")
            continue
        if raw.startswith(REVERSE):                  # a highlighted line: one row, as is
            lines.append(REVERSE + rich.fit(raw[1:], width))
            continue
        if rich.has_codes(raw):                      # £ colour / reverse codes
            lines += rich.wrap(raw, width)
            continue
        indent = " " * min(len(raw) - len(raw.lstrip()), width // 2)
        lines += textwrap.wrap(raw.strip(), width, initial_indent=indent,
                               subsequent_indent=indent) or [""]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def build_text(lay: dict, page: Page | None, text: str | None = None) -> bytes:
    return build_text_rich(lay, page, text)[0]


RULE = "==="         # a text line that is just this: a line across the box


def build_text_rich(lay: dict, page: Page | None, text: str | None = None):
    """('T' message, colour runs [(screen offset, length, colour)]). Runs only
    when the text fits in the box (the C64 pages through longer text itself,
    and the colour module wouldn't know)."""
    b = lay["box"]
    iw, ih = b["w"] - 2, b["h"] - 2
    if text is None:
        text = page.text() if page else "Not found."
    lines = wrap(text, iw, ih)[:min(MAX_LINES, (TEXT_BUF - 1) // iw)]
    body, runs = bytearray(), []
    rules = [r for r, l in enumerate(lines) if l.strip() == RULE] if len(lines) <= ih else []
    for row, line in enumerate(lines):
        if line.strip() == RULE:                     # a line across the box
            body += bytes([0x40]) * iw
            continue
        codes, cols = rich.render(line.translate(UNICODE_FIXES), iw)
        body += codes
        if cols and len(lines) <= ih:
            base = (b["y"] + 1 + row) * 40 + b["x"] + 1
            x = 0
            while x < iw:
                if cols[x] is None:
                    x += 1
                    continue
                start = x
                while x < iw and cols[x] == cols[start]:
                    x += 1
                runs.append((base + start, x - start, cols[start]))
    return message(b"T", bytes([len(lines)]) + bytes(body)), runs, rules[:2]


# ---------------------------------------------------------------------------
# Music (.sid files)
# ---------------------------------------------------------------------------
class Tune:
    def __init__(self, path: Path):
        b = path.read_bytes()
        if b[:4] == b"RSID":
            raise ValueError("RSID tunes need a full C64 environment; save it as PSID")
        if b[:4] != b"PSID" or len(b) < 0x76:
            raise ValueError("not a PSID file")
        version, data_off, load, init, play, songs, start = struct.unpack(">7H", b[4:18])
        self.speed = struct.unpack(">I", b[18:22])[0]
        flags = struct.unpack(">H", b[0x76:0x78])[0] if version >= 2 else 0
        data = b[data_off:]
        if load == 0:                                # address is in the data
            load, data = data[0] | data[1] << 8, data[2:]
        if flags & 1:
            raise ValueError("Compute! Sidplayer (MUS) tunes are not supported")
        if play == 0:
            raise ValueError("tune installs its own interrupt (play address 0)")
        end = load + len(data)
        if load < MUSIC_START or end > MUSIC_END:
            raise ValueError(f"tune occupies ${load:04X}-${end - 1:04X}, "
                             f"it must fit in ${MUSIC_START:04X}-${MUSIC_END - 1:04X}")
        self.load, self.init, self.play = load, init or load, play
        self.songs, self.start = max(songs, 1), max(start, 1)
        self.clock = {1: "pal", 2: "ntsc", 3: "both"}.get((flags >> 2) & 3, "pal")
        self.data = data

    def uses_cia(self, song: int) -> bool:
        return bool(self.speed >> (min(song, 32) - 1) & 1)

    def timer(self, song: int, machine: str) -> int:
        """CIA timer value that plays the tune at its intended speed on `machine`."""
        if self.uses_cia(song):
            return KERNAL_TIMER[machine]             # the tune sets its own timer
        tune_clock = machine if self.clock == "both" else self.clock
        rate = CPU_HZ[tune_clock] / FRAME_CYCLES[tune_clock]
        return round(CPU_HZ[machine] / rate) - 1


def find_file(folder: Path, name: str, shared: bool = True) -> Path | None:
    """The file in the page's folder, else in pages/_shared (modules/, sfx/ and
    sid/ there for .prg, .sfx and .sid files, or _shared itself)."""
    for base in [folder] + (modules.shared_dirs(name) if shared else []):
        p = base / name
        if p.is_file():
            return p
    return None


def find_variant(folder: Path, name: str, machine: str, shared: bool = True) -> Path | None:
    """theme.sid -> theme_pal.sid / theme_ntsc.sid for this machine, else theme.sid,
    else the other machine's version."""
    stem, ext = Path(name).stem, Path(name).suffix
    other = "ntsc" if machine == "pal" else "pal"
    for cand in (f"{stem}_{machine}{ext}", name, f"{stem}_{other}{ext}"):
        p = find_file(folder, cand, shared)
        if p:
            return p
    return None


def music_message(path: Path, song: int | None, machine: str) -> bytes:
    tune = Tune(path)
    song = song or tune.start
    if not 1 <= song <= tune.songs:
        raise ValueError(f"song {song} requested, the tune has {tune.songs}")
    if tune.clock not in ("both", machine):
        print(f"{path.name}: written for {tune.clock.upper()}, speed corrected but "
              f"the pitch will be slightly off on {machine.upper()}")
    header = struct.pack("<HHHBH", tune.load, tune.init, tune.play, song - 1,
                         tune.timer(song, machine))
    return message(b"M", header + tune.data)


def stop_message(machine: str) -> bytes:
    return message(b"M", struct.pack("<HHHBH", 0, 0, 0, 0, KERNAL_TIMER[machine]))


# ---------------------------------------------------------------------------
# Sound effects (.sfx text files, compiled for the machine)
# ---------------------------------------------------------------------------
WAVES = {"triangle": 0x10, "saw": 0x20, "pulse": 0x40, "noise": 0x80,
         "gate": 0x01, "sync": 0x02, "ring": 0x04, "test": 0x08}


def number(text: str) -> int:
    text = text.strip().lower()
    if text.startswith("$"):
        return int(text[1:], 16)
    return int(float(text)) if "." in text else int(text, 0)


def compile_sfx(text: str, machine: str) -> bytes:
    """One line = one frame (1/50-1/60 s). See pages/_template/sound.sfx."""
    out = bytearray()
    base = 14                                        # voice 3 unless told otherwise
    voices = set()                                   # (the voices it uses: silenced at the end)
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        words = line.lower().split()
        if words[0] == "wait":
            out += bytes(number(words[1]) if len(words) > 1 else 1)
            continue
        writes = []
        for word in words:
            name, _, val = word.partition("=")
            try:
                if name == "voice":
                    base = (number(val) - 1) * 7
                    if not 0 <= base <= 14:
                        raise ValueError("voice must be 1, 2 or 3")
                elif name == "freq":
                    f = max(0, min(65535, round(float(val) * 16777216 / CPU_HZ[machine])))
                    writes += [(base, f & 255), (base + 1, f >> 8)]
                elif name == "pw":
                    v = number(val) & 4095
                    writes += [(base + 2, v & 255), (base + 3, v >> 8)]
                elif name == "wave":
                    v = 0
                    for part in val.split("+"):
                        v |= WAVES[part] if part in WAVES else number(part)
                    writes.append((base + 4, v & 255))
                    voices.add(base)
                elif name in ("ad", "sr"):
                    writes.append((base + (5 if name == "ad" else 6), number(val) & 255))
                elif name == "volume":
                    writes.append((24, number(val) & 15))
                elif re.fullmatch(r"r\d+", name) and int(name[1:]) <= 24:
                    writes.append((int(name[1:]), number(val) & 255))
                    if int(name[1:]) in (4, 11, 18):     # (a voice's control register)
                        voices.add(int(name[1:]) - 4)
                else:
                    raise ValueError(f"unknown setting {name!r}")
            except (ValueError, KeyError, IndexError) as e:
                raise ValueError(f"line {lineno}: {word}: {e}") from None
        out.append(len(writes))
        for reg, val in writes:
            out += bytes([reg, val])
    # The end: each voice it used gets no waveform and no frequency. With the
    # gate off a selected waveform still bleeds a faint tone on many SIDs
    # (and SID emulations), which would hum on until the next sound.
    end = [(b + r, 0) for b in sorted(voices) for r in (4, 0, 1)]
    if end:
        out.append(len(end))
        for reg, val in end:
            out += bytes([reg, val])
    out.append(0xFF)
    if len(out) > SFX_BUF:
        raise ValueError(f"effect is {len(out)} bytes, the limit is {SFX_BUF}")
    return bytes(out)


# The VIC-20's sound: voices at $900A-$900D (bass, alto, soprano, noise:
# bit 7 on, bits 0-6 the pitch, f = clock / (127 - pitch)) and the volume in
# the low 4 bits of $900E. Clocks per voice (VIC-20 Programmer's Reference).
VIC_SOUND_CLOCK = {"ntsc": (3995, 7990, 15980, 31960), "pal": (4329, 8659, 17320, 34640)}


def compile_sfx_vic(text: str, machine: str) -> bytes:
    """The same .sfx file for the VIC-20: frames of n, then n x (register
    0-4 = $900A-$900E, value), $FF at the end. Each SID voice becomes one of
    the VIC's tone voices (the highest whose range it's in: the most exact
    pitch), or the noise voice for the
    noise wave; gate on plays it, gate off stops it (the envelope is lost)."""
    clocks = VIC_SOUND_CLOCK.get(machine, VIC_SOUND_CLOCK["pal"])
    voices = [{"freq": 0.0, "wave": 0} for _ in range(3)]
    volume, sent, out = 15, {}, bytearray()
    base = 2                                         # SID voice 3 unless told otherwise

    def pitch(f, clock):
        n = round(clock / f) if f > 0 else 999
        return 128 | (127 - max(1, min(127, n))), n

    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        words = line.lower().split()
        if words[0] == "wait":
            out += bytes(number(words[1]) if len(words) > 1 else 1)
            continue
        for word in words:
            name, _, val = word.partition("=")
            try:
                if name == "voice":
                    base = number(val) - 1
                    if not 0 <= base <= 2:
                        raise ValueError("voice must be 1, 2 or 3")
                elif name == "freq":
                    voices[base]["freq"] = float(val)
                elif name == "wave":
                    v = 0
                    for part in val.split("+"):
                        v |= WAVES[part] if part in WAVES else number(part)
                    voices[base]["wave"] = v & 255
                elif name == "volume":
                    volume = number(val) & 15
                elif name in ("pw", "ad", "sr") or re.fullmatch(r"r\d+", name):
                    pass                             # (no such thing on the VIC)
                else:
                    raise ValueError(f"unknown setting {name!r}")
            except (ValueError, KeyError, IndexError) as e:
                raise ValueError(f"line {lineno}: {word}: {e}") from None
        want = {0: 0, 1: 0, 2: 0, 3: 0, 4: volume}  # (what the VIC should play now)
        for v in voices:
            if not v["wave"] & 1 or v["freq"] <= 0:  # gate off: silent
                continue
            if v["wave"] & 0x80:                     # noise
                want[3] = pitch(v["freq"], clocks[3])[0]
                continue
            for i in (2, 1, 0):                      # the highest free voice it fits:
                reg, n = pitch(v["freq"], clocks[i])  # its pitch is the most exact
                if want[i] == 0 and (n <= 127 or i == 0):
                    want[i] = reg
                    break
        writes = [(r, x) for r, x in want.items() if sent.get(r) != x]
        sent.update(want)
        out.append(len(writes))
        for r, x in writes:
            out += bytes([r, x])
    out.append(0xFF)
    if len(out) > SFX_BUF:
        raise ValueError(f"effect is {len(out)} bytes, the limit is {SFX_BUF}")
    return bytes(out)


def sfx_message(path: Path, machine: str, vic: bool = False) -> bytes:
    text = path.read_text(encoding="utf-8")
    return message(b"X", compile_sfx_vic(text, machine) if vic else compile_sfx(text, machine))


# ---------------------------------------------------------------------------
# Backgrounds and sprites (conversion is in simplenet_gfx.py)
# ---------------------------------------------------------------------------
_gfx_cache = {}


def cached(key, make):
    if key not in _gfx_cache:
        if len(_gfx_cache) > 64:
            _gfx_cache.clear()
        _gfx_cache[key] = make()
    return _gfx_cache[key]


def covered_cells(lay: dict) -> frozenset:
    cells = set()
    for name in ("box", "menu"):
        r = lay[name]
        cells |= {(c, w) for c in range(r["x"], r["x"] + r["w"])
                  for w in range(r["y"], r["y"] + r["h"])}
    return frozenset(cells)


def background_message(path: Path, lay: dict, layout_msg: bytes) -> tuple[bytes, str]:
    bg = color(lay["screen"]["background"])
    menu_codes = frozenset(layout_msg[3 + LAYOUT_HEAD:])   # every code used by the menu items
    frames = frozenset(layout_msg[3 + 19:3 + LAYOUT_HEAD])  # and by the frames
    key = ("bg", path, path.stat().st_mtime, bg, covered_cells(lay), menu_codes, frames)
    payload, info = cached(key, lambda: gfx.build_background(
        path, bg, covered_cells(lay), menu_codes, frames))
    return message(b"B", b"\1" + payload), info


GS_SPRITES, GS_SHAPE, GS_SPRITE, GS_HIDE = 15, 8, 5, 6   # game script steps (simplenet_apps.py)
PUSH_MAX = 200     # bytes pushed without a line from the C64 (its receive ring holds 255)


def sprites_script(page: Page) -> tuple[bytes, int, list[str]]:
    """A page's [[sprite]] entries as game script steps (no END): SPRITES
    (all off, shared colours), then SHAPE + SPRITE for each, in slots 0-7.
    Returns (steps, number of sprites, problems)."""
    entries = page.cfg.get("sprite", [])
    if isinstance(entries, dict):
        entries = [entries]
    mc1 = color(page.cfg.get("sprite_mc1", "black"))
    mc2 = color(page.cfg.get("sprite_mc2", "white"))
    steps, problems, n = bytes([GS_SPRITES, mc1, mc2]), [], 0
    for i, e in enumerate(entries[:8]):
        name = str(e.get("image", ""))
        path = find_file(page.folder, name) if name else None
        if path is None:
            problems.append(f"sprite {i + 1}: image {name!r} not found")
            continue
        multi = bool(e.get("multicolor", False))
        try:
            col, data = cached(("spr", path, path.stat().st_mtime, multi, mc1, mc2),
                               lambda: gfx.build_sprite(path, multi, mc1, mc2))
        except (ValueError, OSError) as err:
            problems.append(f"{name}: {err}")
            continue
        x = max(0, min(511, int(e.get("x", 0)) + 24))      # screen pixels -> VIC coordinates
        y = max(0, min(255, int(e.get("y", 0)) + 50))
        flags = (multi * 1 | bool(e.get("expand_x")) * 2 | bool(e.get("expand_y")) * 4
                 | bool(e.get("behind")) * 8)
        steps += bytes([GS_SHAPE, n]) + data
        steps += bytes([GS_SPRITE, n, n, x & 255, x >> 8, y, color(e.get("color", col)), flags])
        n += 1
    if len(entries) > 8:
        problems.append(f"{len(entries)} sprites listed, only the first 8 are used")
    return steps, n, problems


def describe(reply: bytes) -> str:
    """'B 2203, L 151, T 498': the messages in a reply and their sizes."""
    parts, i = [], 0
    while i + 3 <= len(reply):
        n = reply[i + 1] | reply[i + 2] << 8
        parts.append(f"{chr(reply[i])} {n}")
        i += 3 + n
    if i != len(reply):
        parts.append(f"(+{len(reply) - i} bytes that are not a whole message!)")
    return ", ".join(parts) or "(nothing)"


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Background apps: an app.py with tick(bg) that a member keeps running after
# leaving its page (ctx.keep_running). One thread ticks them all, with its
# own database connection; they stop at logout or hang-up.
# ---------------------------------------------------------------------------
BACKGROUND_LOCK = threading.Lock()
BACKGROUND_DB = apps.Database()      # (only the background thread uses it)
_background_thread = None


def background_settings() -> dict:
    """site.toml [background]: max_apps (per member, default 2)."""
    cfg = load_site().get("background", {})
    return {"max_apps": int(cfg.get("max_apps", 2))}


class BackgroundApp:
    """One app kept running for one visitor."""

    def __init__(self, session, page: Page, module):
        self.session, self.page, self.module = session, page, module
        self.key = admin.page_key(page.folder)
        self.title = page.title
        self.every = max(10.0, float(getattr(module, "TICK", 60)))
        self.due = time.monotonic() + self.every
        self.errors = 0
        self.ctx = apps.BackgroundContext(
            page.folder, self.key, session.user, lambda: session.role, BACKGROUND_DB,
            session.log, here=lambda: session.app is not None
            and session.page is not None and session.page.folder == page.folder,
            stopper=lambda: BackgroundControl(session).stop(self.key))

    def tick(self):
        self.module = apps.current(self.module, self.page.folder)   # (reload hook)
        try:
            self.module.tick(self.ctx)
            self.errors = 0
        except Exception:
            self.errors += 1
            self.ctx.log(f"error in tick():\n{traceback.format_exc()}")
            if self.errors >= 3:                     # (a broken app doesn't go on and on)
                self.ctx.log("stopped after three errors in a row")
                BackgroundControl(self.session).stop(self.key)

    def stopped(self, why: str):
        fn = getattr(self.module, "stopped", None)
        if fn:
            try:
                fn(self.ctx)
            except Exception:
                self.ctx.log(f"error in stopped():\n{traceback.format_exc()}")
        self.session.log(f"background: {self.title} stopped" + (f" ({why})" if why else ""))


class BackgroundControl:
    """ctx.keep_running() and friends, for one session."""

    def __init__(self, session):
        self.s = session

    def keep(self, folder: Path, on: bool) -> str | None:
        s, key = self.s, admin.page_key(folder)
        if not on:
            self.stop(key)
            return None
        if not s.user:
            return "Log in to keep apps running."
        if key in s.background:
            return None
        page = next((p for p in [s.page] if p is not None and p.folder == folder), None) \
            or Page(folder, read_toml(folder / "page.toml") if (folder / "page.toml").is_file()
                    else {})
        try:
            module = apps.load_app(folder)
        except Exception as e:
            return f"It can't run in the background: {e}"
        if not callable(getattr(module, "tick", None)):
            return "This app can't run in the background."
        most = background_settings()["max_apps"]
        with BACKGROUND_LOCK:
            if len(s.background) >= most:
                names = ", ".join(b.title for b in s.background.values())
                return f"You can keep {most} running at once ({names})."
            s.background[key] = BackgroundApp(s, page, module)
        start_background_thread()
        s.log(f"background: {page.title} kept running")
        return None

    def kept(self, folder: Path) -> bool:
        return admin.page_key(folder) in self.s.background

    def running(self) -> list:
        return [(b.key, b.title) for b in list(self.s.background.values())]

    def stop(self, key: str):
        with BACKGROUND_LOCK:
            b = self.s.background.pop(key, None)
        if b:
            b.stopped("")


def start_background_thread():
    global _background_thread
    with BACKGROUND_LOCK:
        if _background_thread is not None:
            return
        _background_thread = threading.Thread(target=_background_loop, daemon=True,
                                              name="background apps")
    _background_thread.start()


def _background_loop():
    while True:
        time.sleep(2)
        now = time.monotonic()
        due = []
        with BACKGROUND_LOCK:
            for s in admin.online():
                for b in list(getattr(s, "background", {}).values()):
                    if now >= b.due and not s.closed:
                        b.due = now + b.every
                        due.append(b)
        for b in due:
            b.tick()


class Session:
    def __init__(self, peer, writer=None, loop=None):
        self.peer = peer
        self.writer, self.loop = writer, loop
        self.web = False             # the web client (a WebSocket), not a modem
        self.notified = False        # an 'N' is on its way and not yet POLLed
        self.closed = False
        self.site = load_site()
        self.pages: list[Page] = []
        self.levels = []             # menu levels: {"page", "pages", "site"}; [0] = main menu
        self.machine = None          # "pal" / "ntsc"; None for the step 1 client
        self.vic = False             # the VIC-20 client (HELLO VIC20 PAL/NTSC): 22x23,
                                     # text only (no graphics, music, sprites, modules)
        self.sent_layout = None      # last 'L' sent, without its selection byte
        self.music = None            # (path, song) playing now, None = silent
        self.sent_bg = None          # last 'B' message sent (None = nothing yet)
        self.sent_sprites = None     # the sprite steps last sent (b"game": a game's)
        self.sprite_steps = b""      # page sprites to send with this reply's script
        self.page, self.lay = None, self.site   # the page being shown
        self.sel = 0                 # its menu entry
        self.full = False            # menu hidden (full-screen page)
        self.layout_changed = False  # an app switched full screen: send the layout
        self.app = None              # (module, ctx) while on an app page
        self.paused = {}             # page folder -> (module, ctx): resumable games left
        self.background = {}         # page key -> BackgroundApp: apps kept running (tick)
        self.app_flags = 0           # last 'A' flags sent
        self.db = apps.Database()
        self.module = None           # modules.Module loaded on the C64 now
        self.module_data = None      # the data blocks sent with it
        self.module_keep = False     # it stays on the following pages
        self.module_away = b""       # (an app's module) data for it on other pages
        self.vic_areas = {"main"}    # the VIC-20's module areas (from its HELLO)
        self.transfer = None         # a file transfer in frames (ctx.start_transfer)
        self.wake_after_transfer = False
        self.module_page = None      # (an app's module) the page that loaded it
        self.color_on = False        # that module is the colour module (simplenet_text.py)
        self.color_sent = None       # the colour runs it has now
        self.color_missing = False   # (logged once: the colour module file isn't there)
        self.color_room = 0          # [module] color_bytes: room for the colour runs
        self.help_page = 0           # the help page F1 shows next
        self.allow = None            # the visitor's "Allow?" answer (None: not asked)
        self.user = None             # the name logged in with (None: a guest)
        self.user_id = None          # their account id
        self.role = "guest"          # their group (simplenet_admin.py)
        self.access_stale = False    # their group or page settings changed: re-check
        self.kicked = False          # disconnected by a moderator (see kick)
        self.connected = time.time()
        self.hidden_input = False    # the C64 is typing a password: keep it out of the log
        # notices (simplenet_notify.py): the badge is pushed between replies
        self.busy = False            # a line is being answered: push after the reply
        self.covered = False         # help, a picture or "Allow?" is up: the C64 isn't reading
        self.pushed, self.push_time, self.push_retry = 0, 0.0, None
        self.badge_want = None       # (kind, play the sound) waiting to be pushed
        self.hide_want = False
        self.hide_timer = None
        self.badge_on = False        # shown (as far as we know)
        self.badge_until = 0.0       # time.monotonic() when it is hidden
        self.badge_shape = None      # the shape in the badge's slot now (None: unknown)
        self.last_sound = {}         # kind -> time.monotonic() its sound last played
        self.notice_sounds = True    # this account's choice (notices panel)
        self.page_sprite_n = 0       # sprites the page itself shows (0..n-1)
        self.ret = None              # where F4 came from: {"page", "sel", "full", "app"}
        self.app_push = []           # (ctx, game script steps) from ctx.push_text(), any thread
        self.app_push_lock = threading.Lock()
        self.arrival = None          # ctx.go(page, data): handed to that page's app (ctx.arrival)
        self.box_override = None     # ctx.box(): the app's own text box (full screen)
        self.div_rows = []           # the text's "===" lines joined to the frame (rows)
        self.intro_pending = False   # site.toml [intro]: shown at the first GET of a visit
        self.intro_on = False        # the intro is on the screen
        self.intro_at = 0            # which of its screens ([intro] pages)
        try:                         # site.toml [server] debug = true: log every reply
            self.debug = bool(load_site()["server"].get("debug", False))
        except Exception:
            self.debug = False

    def log(self, text):
        print(self.peer, text, flush=True)

    def dlog(self, text):
        """Only with  debug = true  in site.toml's [server] section."""
        if self.debug:
            self.log(f"debug: {text}")

    def wake(self):
        """Tell the C64 there is news. Safe to call from app threads."""
        if self.transfer is not None:                # (a module owns the line: later)
            self.wake_after_transfer = True
            return
        if self.notified or self.closed or self.loop is None:
            self.dlog("wake: not sent (" + ("already notified, no POLL yet" if self.notified
                                            else "connection closed") + ")")
            return
        self.notified = True
        self.loop.call_soon_threadsafe(self._send_notification)

    def _send_notification(self):
        if not self.closed:
            self.dlog("N sent")
            self.writer.write(message(b"N", b""))

    def kick(self, text: str, why: str = "by a moderator"):
        """Show text and disconnect (the Admin page; bans; the same account
        logging in elsewhere). Safe from app threads."""
        if self.kicked or self.closed or self.loop is None:
            return
        self.kicked = True
        msg = self.text_msg(self.lay, None, text)
        self.log(f"disconnected {why}: {text}")

        def go():
            if not self.closed:
                self.writer.write(msg)                 # (the C64 shows it like a reply)
                self.loop.call_later(3, self.writer.close)
        self.loop.call_soon_threadsafe(go)

    def role_changed(self):
        """Their group or the page settings changed (another visitor's thread):
        re-check at the next request; wake them so that comes soon."""
        self.access_stale = True
        self.wake()

    def refresh_role(self):
        self.access_stale = False
        if self.user_id is not None:
            try:
                self.role = admin.role_of(self.db.get(), self.user_id)
            except Exception as e:
                self.log(f"reading the group of {self.user}: {e}")
        self.refresh_menu()

    def visible(self, pages: list) -> list:
        """The pages this visitor may open (the others aren't in their menu)."""
        return [p for p in pages if admin.may_open(p.folder, self.role)]

    def menu_room(self, site: dict) -> int:
        """How many entries the C64's menu buffer holds with this menu's width."""
        m = vic_layout(site)["menu"] if self.vic else site["menu"]
        return max(2, min((LAYOUT_BUF - LAYOUT_HEAD) // max(m["w"] - 2, 1), 100))

    def level_pages(self, level: dict) -> list:
        """A menu level's pages for this visitor; if they don't all fit, the
        last row is "More >" with the rest (which can overflow again)."""
        pages = level["pages"] if isinstance(level["page"], OverflowPage) \
            else self.visible(level["pages"])
        back = 1 if level is not self.levels[0] else 0
        room = self.menu_room(level["site"]) - back
        if len(pages) <= room or level["site"]["menu"].get("w", 1) == 0:
            return pages
        title = str(level["site"]["menu"].get("more", "More"))
        return pages[:room - 1] + [OverflowPage(level["page"].folder, title, pages[room - 1:])]

    def refresh_menu(self):
        if not self.levels:
            return
        self.pages = self.level_pages(self.levels[-1])
        back = 1 if len(self.levels) > 1 else 0
        if self.page in self.pages:
            self.sel = self.pages.index(self.page) + back
        self.layout_changed = True

    def hello(self, args: list[str]) -> bytes:
        self.leave_app()
        self.drop_return()
        self.end_paused()
        self.badge_shape, self.badge_on = None, False
        self.app_flags = 0
        try:
            root_cfg = read_toml(PAGES_DIR / "page.toml")
        except (tomllib.TOMLDecodeError, OSError):
            root_cfg = {}
        self.levels = [{"page": Page(PAGES_DIR, {**root_cfg, "type": "menu"}),
                        "pages": load_pages(), "site": load_site()}]
        self.user, self.user_id, self.role, self.hidden_input = None, None, "guest", False
        try:
            admin.load_overrides(self.db.get())      # (the Admin page's page settings)
        except Exception:
            admin.load_overrides(None)
        self.vic = bool(args) and args[0].upper() == "VIC20"
        if self.vic:
            args = args[1:]
        self.site, self.pages = self.levels[0]["site"], self.level_pages(self.levels[0])
        # (the VIC-20's module areas: main always, the rest as it reports: "LOW BLK3 BLK5")
        self.vic_areas = {"main"} | {a.lower() for a in args[1:]
                                     if a.lower() in modules.AREAS_VIC}
        self.machine = args[0].lower() if args and args[0].lower() in CPU_HZ else None
        if self.vic and not self.machine:
            self.machine = "pal"
        # After a (re)connect the C64 may still have the last site's tiles and
        # sprites loaded (e.g. the line dropped on a page with a background):
        # b"?" = unknown, so the first page sends both, even if it has none.
        self.music = None
        self.sent_bg = self.sent_sprites = b"?"
        self.module, self.module_data, self.allow = None, None, None   # (new visit)
        self.web_samples = None                      # (the web client's keys 1-9: whose)
        self.web_away = None                         # (name, data, page): for leaving it
        self.color_on, self.color_sent = False, None
        first = self.pages[0] if self.pages else None
        self.intro_on = False
        self.intro_pending = bool(self.machine and self.intro_page())
        if not self.machine:
            return build_layout(self.site, self.titles(), None)
        lay = self.page_lay(first)
        intro = self.intro_page() if self.intro_pending else None
        if intro is not None:                        # the intro's layout from the start,
            lay = self.page_lay(intro)               # so the menu isn't drawn before it
            if intro.cfg.get("fullscreen"):
                lay = self.full_lay(lay, intro)
        layout = build_layout(lay, self.titles(), 0)
        self.sent_layout = layout[:21] + layout[22:]
        return layout                                # music starts with the first GET

    # --- menus ---
    def titles(self) -> list[str]:
        t = [p.title + (" >" if p.kind == "menu" else "") for p in self.pages]
        if len(self.levels) > 1:
            t.insert(0, str(self.site["menu"].get("back", "< Back")))
        return t

    def enter_menu(self, page: Page):
        """Make a sub-menu folder the current menu."""
        site = merge(self.site, {k: v for k, v in page.cfg.items() if k in LAYOUT_SECTIONS})
        try:
            check_geometry(site)
        except ValueError as e:
            self.log(f"{page.folder.name}: {e} (using the parent's layout)")
            site = self.site
        music = page.cfg.get("music")
        if music is None and find_variant(page.folder, "music.sid", self.machine, shared=False):
            music = "music.sid"
        if music is not None:                        # the sub-menu's pages inherit its music
            site = {**site, "sound": {"music": music, "song": page.cfg.get("song"),
                                      "folder": page.folder}}
        pages = page.rest if isinstance(page, OverflowPage) else load_pages(page.folder)
        self.levels.append({"page": page, "pages": pages, "site": site})
        self.site, self.pages = site, self.level_pages(self.levels[-1])

    def get(self, idx: int) -> bytes:
        if self.intro_pending:                       # the visit's first page: the intro
            self.intro_pending = False
            found = self.intro_from(0)
            if found is not None:
                self.intro_on = True
                self.intro_at, page = found
                return self.show(page, idx)
        self.intro_on = False
        self.leave_app(pausing=True)
        self.drop_return()                           # (F4's panel: the menu moves on)
        back = 1 if len(self.levels) > 1 else 0
        if not self.machine:                         # step 1 client: main menu text only
            page = self.pages[idx] if 0 <= idx < len(self.pages) else None
            return build_text(self.site, page)
        if back and idx == 0:                        # "< Back": up one level
            child = self.levels.pop()["page"]
            self.site, self.pages = self.levels[-1]["site"], self.level_pages(self.levels[-1])
            sel = next((i for i, p in enumerate(self.pages) if p.folder == child.folder
                        and isinstance(p, OverflowPage) == isinstance(child, OverflowPage)), 0)
            return self.show(self.levels[-1]["page"], sel + (1 if len(self.levels) > 1 else 0))
        page = self.pages[idx - back] if 0 <= idx - back < len(self.pages) else None
        if page and page.kind == "menu" and not page.error:
            self.enter_menu(page)
            return self.show(page, 1 if self.pages else 0)
        return self.show(page, idx)

    def page_lay(self, page: Page | None) -> dict:
        """The page's layout (the VIC-20: always the site's [vic20] one)."""
        return vic_layout(self.site) if self.vic else page_layout(self.site, page)

    def full_lay(self, lay: dict, page: Page) -> dict:
        return vic_layout(self.site, full=True) if self.vic else full_layout(lay, page)

    def layout_for(self, page: Page | None) -> dict:
        lay = self.page_lay(page)
        if self.full and page:
            lay = self.full_lay(lay, page)
            box = self.box_override                  # ctx.box(): the app moved the text box
            if box and self.vic and box.get("vic20"):   # (VIC-20 coordinates: vic20=True)
                box = {k: (VIC_FG[color(v)] if k in ("frame", "text") else v)
                       for k, v in box.items() if k != "vic20"}
                if box.get("x", 0) + box.get("w", VIC_W) > VIC_W or \
                        box.get("y", 0) + box.get("h", VIC_H) > VIC_H:
                    self.log("ctx.box: doesn't fit on the VIC-20's 22x23 screen")
                    box = None
            elif box and (self.vic or box.get("vic20")):
                box = None                           # (the other machine's box)
            if box:
                try:
                    merged = merge(lay, {"box": box})
                    check_geometry(merged)
                    lay = merged
                except ValueError as e:
                    self.log(f"ctx.box: {e}")
        if self.div_rows:                            # "===" lines in the text
            lay = merge(lay, {"box": {"dividers": list(self.div_rows)}})
        return lay

    def set_box(self, box: dict | None):
        """ctx.box(): move or resize the text box on a full-screen page."""
        if box == self.box_override:
            return
        self.box_override = box
        if self.full and self.page is not None:
            self.lay = self.layout_for(self.page)
            self.layout_changed = True
            if self.app:
                b = self.lay["box"]
                self.app[1].width, self.app[1].height = b["w"] - 2, b["h"] - 2

    def layout_messages(self) -> bytes:
        """'L' (and the background, which depends on the layout) if they changed."""
        out = b""
        layout = build_layout(self.lay, self.titles(), self.sel)
        if layout[:21] + layout[22:] != self.sent_layout:   # selection byte doesn't count
            out += layout
            self.sent_layout = layout[:21] + layout[22:]
        if self.page and not (self.app and self.sent_bg == b"game"):
            # (while a game is on its page, its screen and tiles stay put; a
            # background message would restore the font and wipe its tiles)
            out = self.page_background(self.page, self.lay, layout) + out
        return out

    def set_full(self, on: bool):
        """Hide or show the menu on the current page (apps: ctx.fullscreen)."""
        if bool(on) == self.full or self.page is None:
            return
        self.full = bool(on)
        self.lay = self.layout_for(self.page)
        self.layout_changed = True
        if self.app:
            b = self.lay["box"]
            self.app[1].width, self.app[1].height = b["w"] - 2, b["h"] - 2

    def menu(self) -> bytes:
        """<- on a full-screen page: bring the menu back."""
        if self.intro_on:                            # (the rest of the intro is skipped)
            return self.end_intro(skip=True)
        self.set_full(False)
        if self.app:
            module, ctx = self.app
            apps.call(module, "menu" if hasattr(module, "menu") else "update", ctx)
            return self.app_reply()
        out = self.module_check()                    # (before the menu needs its memory)
        out += self.layout_messages() if self.layout_changed else b""
        self.layout_changed = False
        return out + self.text_msg(self.lay, self.page)

    def show(self, page: Page | None, sel: int) -> bytes:
        self.page, self.sel = page, sel
        needs_c64 = bool(page and self.vic and (page.cfg.get("vic20") is False
                                                or self.picture_only(page)))
        self.full = bool(page and page.cfg.get("fullscreen")) and not needs_c64
        self.box_override = None                     # (each page starts with its own box)
        lay = self.lay = self.layout_for(page)
        out = self.layout_messages()
        self.layout_changed = False
        if page and not getattr(page, "intro", False) and \
                not admin.may_open(page.folder, self.role):   # (not in their menu)
            if self.machine:
                out += self.page_module(None, False)
            if self.role == "guest":
                text = str(page.cfg.get("login_text", "This page is for members.\n\n"
                                        "Please log in first: choose Login in the menu."))
            else:
                text = "This page isn't open to you."
            return out + self.app_settings(0) + self.text_msg(lay, page, text)
        if needs_c64:                                # (the VIC-20 on a C64-only page)
            text = str(page.cfg.get("vic20_text", "This page needs a Commodore 64.\n\n"
                                    "Choose another page from the menu."))
            return out + self.app_settings(0) + self.text_msg(lay, page, text)
        picture = b""
        if page:
            picture = self.page_picture(page)
            out += self.page_music(page) + self.page_sound(page) + picture
            self.sprite_steps = self.page_sprites(page)  # (sent with the game script)
        if self.machine:
            out += self.page_module(page, bool(picture))
        if page and page.kind == "app" and not page.error:
            return out + self.enter_app(page)
        out += self.app_settings(1 if self.intro_on else 0)   # (a text intro: keys go on)
        if self.sprite_steps:
            out += message(b"G", self.badge_fix() + self.sprite_steps + b"\0")
            self.sprite_steps = b""
        return out + self.text_msg(lay, page)

    # --- app pages ---
    def app_settings(self, flags: int) -> bytes:
        if flags == self.app_flags:
            return b""
        self.app_flags = flags
        return message(b"A", bytes([flags]))

    def enter_app(self, page: Page) -> bytes:
        try:
            module = apps.load_app(page.folder)
        except Exception as e:
            self.log(f"{page.folder.name}: could not load app.py: {e}")
            return self.app_settings(0) + self.text_msg(
                self.lay, page, f"This page's app could not be started.\n\n{e}")
        b = self.lay["box"]
        saved = self.paused.pop(page.folder, None)
        if saved and (saved[0] is module or apps.succeeds(module, saved[0])):
            # a paused game: carry on (with the new app.py if it took over)
            ctx = saved[1]
            ctx.width, ctx.height = b["w"] - 2, b["h"] - 2
            ctx._waker = self.wake
            if ctx.game:
                ctx.game.forget_screen()             # other pages replaced its graphics
            ctx.arrival, self.arrival = self.arrival, None
            self.app = (module, ctx)
            apps.call(module, "resume" if hasattr(module, "resume") else "enter", ctx)
            return self.app_reply()
        if saved:                                    # app.py was edited meanwhile
            apps.call(saved[0], "leave", saved[1])
        page_has_bg = bool(self.sent_bg and self.sent_bg[3:4] == b"\1")
        game = None if self.vic else apps.Game({
            "free_slots": self.free_tile_slots,
            "screen_codes": lambda t: screen_codes(t.translate(UNICODE_FIXES)),
            "sfx_bytes": lambda name: compile_sfx(self.find_or_fail(page.folder, name)
                                                  .read_text(encoding="utf-8"), self.machine),
            "find": lambda name: self.find_or_fail(page.folder, name),
            "has_background": lambda: page_has_bg,   # (as the page opened)
        })
        ctx = apps.AppContext(page.folder, self.machine, self.db, self.log,
                              waker=self.wake, width=b["w"] - 2, height=b["h"] - 2,
                              full=self.set_full, is_full=lambda: self.full, game=game,
                              module_allowed=lambda: self.allow,
                              module_name=self.module_name,
                              in_intro=lambda: self.intro_on,
                              user=lambda: self.user, set_user=self.set_user,
                              role=lambda: self.role, ip=lambda: self.peer[0],
                              came_from=self.came_from, pusher=self.queue_app_push,
                              set_box=self.set_box,
                              computer="vic20" if self.vic else "c64",
                              background=BackgroundControl(self), web=self.web)
        ctx.arrival, self.arrival = self.arrival, None
        self.app = (module, ctx)
        apps.call(module, "enter", ctx)
        return self.app_reply()

    def app_event(self, handler: str, *args) -> bytes:
        if self.intro_on and handler == "key" and str(args[0]).lower() == "q":
            return self.end_intro(skip=True)         # Q: the rest of the intro is skipped
        if self.intro_on and self.app is None:       # a text intro: any key goes on
            return self.end_intro() if handler == "key" else self.text_msg(self.lay, self.page)
        if self.app is None:                         # e.g. the server was restarted
            return self.text_msg(self.lay, self.page)
        module, ctx = self.app
        newer = apps.current(module, ctx.folder)     # (app.py edited and its reload
        if newer is not module:                      # hook took over: on to the new one)
            self.app = (newer, ctx)
            module = newer
        self.dlog(f"{module.__name__.split('_', 2)[-1]}: {handler}()"
                  f" full screen={self.full} typing={ctx.typing}")
        if handler in ("line", "cancel"):
            ctx.typing = False
            self.hidden_input = False
        apps.call(module, handler, ctx, *args)
        if handler == "update" and not (ctx.question and ctx.question[4:5] == (True,)):
            ctx.question = None                      # the C64 keeps any typing it has
        if ctx.nav is not None:                      # ctx.go_back() / ctx.go(page)
            where, ctx.nav = ctx.nav, None
            self.arrival, ctx.nav_data = ctx.nav_data, None
            return self.return_back() if where == "" else self.go_to(where)
        return self.app_reply()

    def poll(self) -> bytes:
        self.notified = False                        # news after this point wakes again
        if self.app is None and self.layout_changed: # (their menu changed)
            self.layout_changed = False
            return self.layout_messages() + self.text_msg(self.lay, self.page)
        return self.app_event("update")

    def app_reply(self) -> bytes:
        """After an app handler: sound, input request and the page text."""
        _, ctx = self.app
        out = self.app_settings(1)
        if self.layout_changed:                      # the app switched full screen
            out += self.module_check() + self.layout_messages()
            self.layout_changed = False
        if ctx.sound:
            path = find_file(ctx.folder, ctx.sound)
            if path is None:
                self.log(f"sound {ctx.sound!r} not found in {ctx.folder.name} or _shared")
            else:
                try:
                    out += sfx_message(path, self.machine, self.vic)
                except (ValueError, OSError) as e:
                    self.log(f"{path.name}: {e}")
        if ctx.question:
            out += self.input_request(*ctx.question[:4])
            ctx.typing = True
            self.hidden_input = bool(ctx.question[2:3] and ctx.question[2])
        if ctx.module_load is not None:              # ctx.load_module() / unload_module()
            out += self.app_module(ctx.module_load)
        if ctx.picture_req and not self.vic:         # ctx.picture(): full-screen, any key back
            try:
                path = Path(ctx.picture_req)
                payload = cached(("pic", path, path.stat().st_mtime, None),
                                 lambda: gfx.picture_payload(path, None))
                out += message(b"P", payload)
            except (ValueError, OSError, zlib_error, IndexError) as e:
                self.log(f"ctx.picture: {e}")
        if self.web:                                 # ctx.send_file() / ask_file()
            out += file_messages(ctx.files_out, ctx.file_ask)
            for name, data, away in ctx.web_out:     # ctx.web_send()
                out += web_message(name, data)
                if away is not None:
                    self.web_away = (name, away, ctx.folder)
            if ctx.sample_req:                       # ctx.play_sample()
                try:
                    out += wav_messages(0, Path(ctx.sample_req).read_bytes(), True)
                except OSError as e:
                    self.log(f"ctx.play_sample: {e}")
        if ctx.music_req is not None and not self.vic:   # ctx.music()
            path, song = ctx.music_req
            if path is None:
                if self.music is not None:
                    self.music = None
                    out += stop_message(self.machine)
            else:
                try:
                    out += music_message(Path(path), song, self.machine)
                    self.music = (Path(path), song)
                except (ValueError, OSError, struct.error) as e:
                    self.log(f"ctx.music: {e}")
        if ctx.transfer_start is not None:           # ctx.start_transfer(): frames from now
            self.transfer, self.wake_after_transfer = ctx.transfer_start, False
        for offset, data in ctx.module_out:          # ctx.module_send()
            if self.module is None:
                self.log("module_send: no module is running for this visitor")
                break
            try:
                out += self.module.data_message(message, offset, data)
            except ValueError as e:
                self.log(f"module_send: {e}")
        for name in ctx.overlay_out:                 # ctx.module_overlay()
            if self.module is None:
                self.log(f"module_overlay {name}: no module is running for this visitor")
                break
            try:
                out += self.module.overlay_message(message, self.find_or_fail(ctx.folder, name))
            except (OSError, ValueError) as e:
                self.log(f"module_overlay: {e}")
        script = ctx.game.take() if ctx.game else b""
        if self.sprite_steps:                        # the page's sprites go first
            if len(self.sprite_steps) + len(script or b"\0") > apps.SCRIPT_MAX:
                self.log(f"{self.page.folder.name}: the page's sprites and the app's "
                         "drawing don't fit in one reply: sprites left out")
                self.sent_sprites = b"?"             # (try again on the next page)
            else:
                script = self.sprite_steps + (script or b"\0")
            self.sprite_steps = b""
        if script:
            out += message(b"G", self.badge_fix() + script)
            if ctx.game.used_layer:                  # the next page must replace
                self.sent_bg = b"game"               # the game's screen and sprites
            if ctx.game.used_sprites:
                self.sent_sprites = b"game"
        ctx.reset_event()
        return out + self.text_msg(self.lay, self.page, ctx.text)

    def app_module(self, cfg) -> bytes:
        """An app's ctx.load_module(...) (cfg) or ctx.unload_module() (False)."""
        if cfg is False:
            return self.unload() if self.module else b""
        if self.web:                                 # the web client runs no modules
            return b""
        if self.allow is False or self.page is None:
            return b""
        try:
            want = modules.load_module(self.find_or_fail(self.page.folder, cfg["file"]))
            if want.computer != ("vic20" if self.vic else "c64"):
                raise ValueError(f"it's a {want.computer} module")
            want = modules.with_parts(want, [self.find_or_fail(self.page.folder, str(n))
                                             for n in cfg.get("parts") or []])
        except (OSError, ValueError, EOFError) as e:
            self.log(f"{self.page.folder.name}: module {cfg['file']}: {e}")
            return b""
        out = b""
        if self.module:
            if want.same_as(self.module):
                self.module_keep, self.module_away = cfg["keep"], cfg["away"]
                self.module_page = self.page.folder
                return out                           # (already there)
            out += self.unload()
        problem = self.module_problem(want, self.page, False)
        if problem:
            self.log(f"{self.page.folder.name}: module {want.name} not sent: {problem}")
            return out
        self.module, self.module_data = want, []
        self.module_keep, self.module_away = cfg["keep"], cfg["away"]
        self.module_page = self.page.folder
        self.color_on, self.color_sent = False, None
        if self.allow is None:
            out += self.module_about(cfg["about"])
        out += want.code_message(message)
        self.log(f"module {want.path.relative_to(BASE)} at ${want.load:04X} "
                 f"({', '.join(want.areas)} area, {len(out)} bytes), sent by the app")
        return out

    def input_request(self, prompt: str, max_len: int, hidden: bool = False,
                      row: int | None = None) -> bytes:
        """Typing field on the text box's bottom row, prompt on the row above
        (row: the prompt on that row of the box instead, the field under it).
        hidden: the C64 shows * (bit 7 of the max length)."""
        b = self.lay["box"]
        x, width = b["x"] + 1, b["w"] - 2
        y = b["y"] + b["h"] - 2
        if row is not None and b["h"] - 2 >= 2:
            y = b["y"] + 2 + max(0, min(int(row), b["h"] - 4))
        py = y - 1 if b["h"] - 2 >= 2 else y
        plen = width if py != y else 0
        codes = screen_codes(prompt.translate(UNICODE_FIXES))[:plen].ljust(plen, b" ")
        max_len = max(1, min(max_len, 120))          # (longer than the field: it scrolls)
        return message(b"I", bytes([x, y, width, max_len | (0x80 if hidden else 0), color(b["text"]),
                                    x, py, plen]) + codes)

    def free_tile_slots(self) -> list[int]:
        """Characters a game may redefine: not text (normal or reversed: an app's
        cursor bars), menu or background tiles."""
        used = gfx.reserved_codes(set(b"".join(
            screen_codes(" " + t.translate(UNICODE_FIXES)) for t in self.titles())),
            frame_chars(self.lay["box"]["style"]) + frame_chars(self.lay["menu"]["style"]),
            reversed_text=True)
        bg = self.sent_bg
        if bg and bg[3:4] == b"\1":                 # background tiles in use
            n = bg[3 + 2001]
            used |= {bg[3 + 2002 + i * 9] for i in range(n)}
        return [c for c in range(256) if c not in used]

    def help(self) -> bytes:
        """F1: the page's help.txt, else the site's, as lines for the C64.
        Longer than a screen (or with "---" lines), it comes a page at a time:
        F1 again while it shows asks for the next page, and after the last
        one the first comes again."""
        name = "help_vic20.txt" if self.vic else "help.txt"   # (the VIC-20's own, if
        path = HELP_FILE                                       # there's one)
        if self.vic and (BASE / name).is_file():
            path = BASE / name
        if self.page and (self.page.folder / "help.txt").is_file():
            path = self.page.folder / "help.txt"
        if self.vic and self.page and (self.page.folder / name).is_file():
            path = self.page.folder / name
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = DEFAULT_HELP
        pages, lines = [], []
        for raw in text.translate(UNICODE_FIXES).splitlines():
            if raw.lstrip().startswith("#"):
                continue
            raw = rich.plain(raw.rstrip())           # (££ is a £; no colours here)
            if raw.strip() == "---":                 # a new page
                pages.append(lines)
                lines = []
                continue
            width = VIC_W - 2 if self.vic else 38    # (the VIC-20: 22 columns)
            indent = " " * min(len(raw) - len(raw.lstrip()), width // 4)
            lines += textwrap.wrap(raw.strip(), width, initial_indent=indent,
                                   subsequent_indent=indent) or [""]
        pages.append(lines)
        pages = [trim_blank(p) for p in pages]
        pages = [p for p in pages if p] or [["(no help)"]]
        if len(pages) == 1 and len(pages[0]) <= HELP_ROWS:
            lines = pages[0]                         # (one screen: as it is)
        else:
            if pages[-1][-1].lower().startswith("press any key"):
                pages[-1] = trim_blank(pages[-1][:-1]) or [""]   # (the footer says it)
            split = []
            for p in pages:                          # (too long: more screens)
                split += [trim_blank(p[i:i + HELP_ROWS - 2])
                          for i in range(0, len(p), HELP_ROWS - 2)]
            split = [p for p in split if p]
            n = self.help_page % len(split)
            self.help_page = n + 1
            more = "F1 more" if n + 1 < len(split) else "F1 page 1"
            foot = f"{more} ({n + 1}/{len(split)})  Other keys: back"
            if self.vic:
                foot = f"{more} ({n + 1}/{len(split)})"
            lines = split[n] + [""] * (HELP_ROWS - 1 - len(split[n])) + [foot]
        payload = b"".join(c64_ascii(l) + b"\0" for l in lines) + b"\xff"
        return message(b"H", payload)

    # --- the intro (site.toml [intro]) ---
    def intro_keys(self) -> list[str]:
        """[intro] pages = [...] (the screens in order), or page = "..." (one)."""
        site = self.levels[0]["site"] if self.levels else self.site
        cfg = site.get("intro", {})
        keys = cfg.get("pages") or []
        if isinstance(keys, str):
            keys = [keys]
        if not keys and cfg.get("page"):
            keys = [cfg["page"]]
        return [str(k).strip("/") for k in keys if str(k).strip("/")]

    def intro_from(self, at: int = 0) -> tuple[int, Page] | None:
        """The first intro screen from number at on whose folder is there:
        (its number, the page), or None."""
        keys = self.intro_keys()
        for n in range(at, len(keys)):
            folder = PAGES_DIR / keys[n]
            if not folder.is_dir():
                self.log(f"site.toml [intro]: {keys[n]!r}: no such folder")
                continue
            try:
                page = Page(folder, read_toml(folder / "page.toml"))
            except (tomllib.TOMLDecodeError, OSError) as e:
                page = Page(folder, {}, f"page.toml: {e}")
            page.intro = True                        # (everyone may see it, guests too)
            return n, page
        return None

    def intro_page(self) -> Page | None:
        """The intro's first screen (None: no intro)."""
        found = self.intro_from(0)
        return found[1] if found else None

    def end_intro(self, skip: bool = False) -> bytes:
        """The next intro screen; after the last one (or skip: Q, <-, F4) on
        to the site: the first page of the menu."""
        self.leave_app()
        found = None if skip else self.intro_from(self.intro_at + 1)
        if found is not None:
            self.intro_at, page = found
            return self.show(page, self.sel)
        self.intro_on = False
        first = self.pages[0] if self.pages else None
        return self.show(first, 0)

    # --- the notices panel (F4) ---
    def notify_cfg(self) -> dict:
        site = self.levels[0]["site"] if self.levels else self.site
        return {**DEFAULT_SITE["notify"], **site.get("notify", {})}

    def notices_page(self) -> Page | None:
        key = str(self.notify_cfg().get("page", "")).strip("/")
        folder = PAGES_DIR / key
        if not key or not folder.is_dir():
            return None
        try:
            return Page(folder, read_toml(folder / "page.toml"))
        except (tomllib.TOMLDecodeError, OSError) as e:
            return Page(folder, {}, f"page.toml: {e}")

    def came_from(self) -> dict | None:
        """For the panel (ctx.came_from): the page F4 was pressed on."""
        r = self.ret
        if r is None or r["page"] is None:
            return None
        return {"title": r["page"].title, "app": r["app"] is not None,
                "page": admin.page_key(r["page"].folder)}

    def open_notices(self) -> bytes:
        """F4: the notices panel; F4 there goes back."""
        if self.intro_on:                            # (on the intro: on to the site)
            return self.end_intro(skip=True)
        page = self.notices_page()
        if page is None:
            self.log("NOTICES: no notices page (site.toml [notify] page)")
            return self.text_msg(self.lay, self.page, "This site has no notices page.")
        if self.page is not None and self.page.folder.resolve() == page.folder.resolve():
            if self.ret is not None:
                return self.return_back()
            return self.app_event("update") if self.app else self.text_msg(self.lay, self.page)
        r = {"page": self.page, "sel": self.sel, "full": self.full, "app": None,
             "box": self.box_override}
        if self.app:                                 # parked, not left: it carries on
            module, ctx = self.app                   # where it was when F4 goes back
            self.app = None
            ctx._waker = None
            r["app"] = (module, ctx)
        self.drop_return()
        self.ret = r
        return self.show(page, self.sel)

    def return_back(self) -> bytes:
        """Back from the panel to the page (and app) F4 was pressed on; on the
        intro, on to the site."""
        if self.intro_on:
            return self.end_intro()
        r, self.ret = self.ret, None
        self.leave_app()                             # the panel
        if r is None or r["page"] is None:
            first = self.pages[0] if self.pages else None
            return self.show(first, 1 if len(self.levels) > 1 else 0)
        page = r["page"]
        if r["app"] is None:
            return self.show(page, r["sel"])
        self.page, self.sel, self.full = page, r["sel"], r["full"]
        self.box_override = r.get("box")
        self.lay = self.layout_for(page)
        out = self.layout_messages()                 # (the panel's screen goes)
        self.layout_changed = False
        out += self.page_music(page)
        self.sprite_steps = self.page_sprites(page)
        out += self.page_module(page, False)
        module, ctx = r["app"]
        b = self.lay["box"]
        ctx.width, ctx.height = b["w"] - 2, b["h"] - 2
        ctx._waker = self.wake
        if ctx.game:
            ctx.game.forget_screen()                 # the panel replaced its graphics
        ctx.arrival, self.arrival = self.arrival, None
        self.app = (module, ctx)
        apps.call(module, "resume" if hasattr(module, "resume") else "update", ctx)
        return out + self.app_reply()

    def drop_return(self):
        """The visitor went elsewhere from the panel: the parked app ends (or
        pauses, if it is resumable) as if they had left its page."""
        r, self.ret = self.ret, None
        if r and r["app"]:
            self.end_app(*r["app"], r["page"], pausing=True)

    def go_to(self, key: str) -> bytes:
        """ctx.go(page): open a page by its folder path under pages/."""
        key = key.strip("/")
        self.intro_on = False
        r = self.ret
        if r and r["page"] is not None and admin.page_key(r["page"].folder) == key:
            return self.return_back()                # (the app F4 left, as it was)
        self.leave_app()                             # the panel
        self.drop_return()
        base = self.levels[0]
        self.levels = [base]
        self.site, self.pages = base["site"], self.level_pages(base)
        parts = [p for p in key.split("/") if p]
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            page = next((p for p in self.pages if p.folder.name == part
                         and not isinstance(p, OverflowPage)), None)
            while page is None and self.pages and isinstance(self.pages[-1], OverflowPage) \
                    and overflow_holds(self.pages[-1], part):
                self.enter_menu(self.pages[-1])      # (it's behind "More >")
                page = next((p for p in self.pages if p.folder.name == part
                             and not isinstance(p, OverflowPage)), None)
            back = 1 if len(self.levels) > 1 else 0
            if page is None:
                break
            if page.kind == "menu" and not page.error:
                self.enter_menu(page)
                if last:
                    return self.show(page, 1 if self.pages else 0)
                continue
            if last:
                return self.show(page, self.pages.index(page) + back)
            break
        self.log(f"go to {key!r}: no such page open to them")
        return self.show(self.pages[0] if self.pages else None, 0)

    # --- file transfers (simplenet_transfer: a module owns the line meanwhile) ---
    def transfer_frame(self, ftype: int, payload: bytes, check: bytes) -> bytes:
        """A frame from the C64's transfer module: the frame to answer with."""
        t = self.transfer
        if t is None:
            return b""
        if transfer.checksum(ftype, payload) != check:
            return transfer.frame("N")               # (garbled: send it again)
        reply = t.handle(chr(ftype), payload)
        if t.finished:
            self.end_transfer(t.result, t.message)
        return reply

    def end_transfer(self, result: str, message: str):
        t, self.transfer = self.transfer, None
        if t is not None:
            self.log(f"transfer {t.kind} {t.name!r}: {result} ({message})")
            if t.on_end:
                try:
                    t.on_end(result, message)
                except Exception:
                    self.log(f"transfer on_end:\n{traceback.format_exc()}")
        if self.wake_after_transfer:
            self.wake_after_transfer = False
            self.wake()
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.try_push)

    # --- notices: the badge (pushed between replies, never during one) ---
    def notice_arrived(self, notice, sound: bool):
        """A notice for this visitor (any thread): show the badge soon."""
        if self.closed or self.loop is None or not self.machine:
            return
        if self.app and getattr(self.app[0], "WAKE_ON_NOTICE", False):
            self.wake()                              # (the app shows notices itself)
        self.loop.call_soon_threadsafe(self._want_badge, notice.kind, bool(sound))

    def queue_app_push(self, ctx, steps: bytes):
        """ctx.push_text(): game script steps for this visitor's screen, sent
        between replies (any thread). Only while they are on that app's page."""
        if self.closed or self.loop is None or not self.machine or not steps or self.vic:
            return
        with self.app_push_lock:
            self.app_push.append((ctx, steps))
            while sum(len(b) for _, b in self.app_push) > 160 and len(self.app_push) > 1:
                self.app_push.pop(0)                 # (only the newest matter: a countdown)
        self.loop.call_soon_threadsafe(self.try_push)

    def _want_badge(self, kind: str, sound: bool):
        old = self.badge_want
        self.badge_want = (kind, sound or bool(old and old[1]))
        self.try_push()

    def _want_hide(self):
        self.hide_timer = None
        self.hide_want = True
        self.try_push()

    def _retry_push(self):
        self.push_retry = None
        self.try_push()

    def line_in(self):
        """A line from the C64: it is reading again (event loop)."""
        self.pushed, self.covered = 0, False

    def reply_out(self, reply: bytes | None):
        """After writing a reply (event loop): push what waited."""
        self.busy = False
        if reply:
            types, i = set(), 0
            while i + 3 <= len(reply):
                types.add(reply[i:i + 1])
                i += 3 + (reply[i + 1] | reply[i + 2] << 8)
            self.covered = bool(types & {b"H", b"P"}) or (b"C" in types and self.allow is None)
        self.try_push()

    def badge_blocked(self) -> bool:
        """The page or its game uses the badge's sprite."""
        sp = int(self.notify_cfg().get("sprite", 7))
        if not 0 <= sp <= 7 or self.page_sprite_n > sp:
            return True
        if self.app and getattr(self.app[0], "NOTICE_BADGE", True) is False:
            return True                              # (the app said no: sound only)
        game = self.app[1].game if self.app else None
        return bool(game and sp in game.sprites)

    def badge_fix(self) -> bytes:
        """Game script step hiding the badge, for a reply's script, in case its
        hide push was lost (it arrived just before a reply with a script)."""
        if self.badge_on and time.monotonic() > self.badge_until + 1:
            self.badge_on = False
            return bytes([GS_HIDE, int(self.notify_cfg().get("sprite", 7)) & 7])
        return b""

    def try_push(self):
        """Event loop only. Badge or hide, plus sound, ended by a quiet 'N'."""
        if self.closed or self.busy or self.covered or self.writer is None \
                or self.transfer is not None:        # (a module owns the line)
            return
        with self.app_push_lock:
            mine = self.app[1] if self.app else None
            self.app_push = [(c, b) for c, b in self.app_push if c is mine]   # (still on it)
            queued = list(self.app_push)
        if not (self.badge_want or self.hide_want or queued):
            return
        cfg = self.notify_cfg()
        sp, slot = int(cfg.get("sprite", 7)) & 7, int(cfg.get("slot", 15)) & 15
        steps, sound, shape, played = b"", b"", None, None
        vic_badge = None                             # the VIC-20's: two characters
        now = time.monotonic()
        if self.badge_want:
            kind, want_sound = self.badge_want
            waiting = notify.count(self.user)
            if waiting and self.vic:                 # (a letter and the count, in colour)
                vic_badge = bytes([2, notify.KINDS[kind]["color"],
                                   rich.screen_code(notify.letter(kind)) | 0x80,
                                   rich.screen_code(str(waiting) if waiting < 10 else "+")
                                   | 0x80])
            elif waiting and not self.badge_blocked():
                shape = notify.badge_shape(kind, waiting)
                if shape != self.badge_shape:
                    steps += bytes([GS_SHAPE, slot]) + shape
                x = max(0, min(511, int(cfg.get("x", 0)) + 24))
                y = max(0, min(255, int(cfg.get("y", 0)) + 50))
                steps += bytes([GS_SPRITE, sp, slot, x & 255, x >> 8, y,
                                notify.KINDS[kind]["color"], 2 | 4])   # double size
            if (want_sound and waiting and self.notice_sounds and
                    now - self.last_sound.get(kind, -1e9) > float(cfg.get("repeat_sound", 20))):
                path = find_file(PAGES_DIR / "_shared", notify.KINDS[kind]["sound"])
                if path:
                    try:
                        sound, played = sfx_message(path, self.machine, self.vic), kind
                    except (ValueError, OSError) as e:
                        self.log(f"{path.name}: {e}")
        elif self.hide_want and self.badge_on and self.vic:
            vic_badge = bytes([3])                   # (hide it: what was there comes back)
        elif self.hide_want and self.badge_on:
            steps = bytes([GS_HIDE, sp])
        app_steps = b"".join(b for _, b in queued)
        steps = app_steps + steps                    # (the app's first, the badge on top)
        out = sound + (message(b"G", steps + b"\0") if steps else b"")
        if not out and not vic_badge:
            self.badge_want, self.hide_want = None, False
            return
        out += message(b"N", vic_badge or b"\1")    # (with a payload: no POLL)
        if now - self.push_time > 2:
            self.pushed = 0                          # (the C64 has read the last one)
        if self.pushed and self.pushed + len(out) > PUSH_MAX:
            if self.push_retry is None:
                self.push_retry = self.loop.call_later(1, self._retry_push)
            return
        self.pushed += len(out)
        self.push_time = now
        with self.app_push_lock:
            self.app_push = self.app_push[len(queued):]
        if self.badge_want:
            self.badge_want = None
            if steps or (vic_badge and vic_badge[0] == 2):
                self.badge_shape = shape
                self.badge_on = True
                secs = max(1.0, float(cfg.get("seconds", 4)))
                self.badge_until = now + secs
                if self.hide_timer:
                    self.hide_timer.cancel()
                self.hide_timer = self.loop.call_later(secs, self._want_hide)
            if played:
                self.last_sound[played] = now
        elif self.hide_want and self.badge_on:
            self.badge_on = False
        self.hide_want = False
        self.dlog(f"push: {describe(out)}")
        self.writer.write(out)

    # --- user names ---
    def mark_seen(self):
        """A profile's "last on": when they log out or hang up."""
        try:
            social.seen(self.db.get(), self.user_id)
        except Exception as e:
            self.log(f"last on for {self.user}: {e}")

    def set_user(self, name: str | None):
        """ctx.login / ctx.register / ctx.logout (simplenet_users.py)."""
        if name != self.user:
            self.stop_background("logged out")       # (they run for one member)
            self.log(f"logged in as {name}" if name else f"{self.user} logged out")
            if self.user_id is not None:
                self.mark_seen()
        self.user, self.user_id, self.role = name, None, "guest"
        if name:
            try:
                db = self.db.get()
                acc = admin.account(db, name)
                if acc:
                    self.user_id, self.role = acc["id"], acc["role"]
                    admin.record_ip(db, acc["id"], self.peer[0])
                    for other in admin.sessions_of(uid=acc["id"]):   # one session per
                        if other is not self:                        # account: the
                            other.kick(f"{acc['name']} logged in somewhere else, so "
                                       "this connection was closed.",  # newest wins
                                       why="(logged in elsewhere)")
            except Exception as e:
                self.log(f"reading the account of {name}: {e}")
        self.refresh_menu()                          # (their menu may change)
        self.notice_sounds = True
        if name and self.user_id is not None:
            try:
                db = self.db.get()
                self.notice_sounds = notify.sounds_on(db, self.user_id)
                notify.at_login(db, self.user_id, name, self.log)   # (apps add theirs)
                if not [x for x in admin.sessions_of(name=name) if x is not self]:
                    social.logged_in(db, self.user_id, self.log)    # (friends: "is online")
            except Exception as e:
                self.log(f"notices for {name}: {e}")
            waiting = notify.pending(name)
            if waiting:                              # (shown after this reply)
                self.notice_arrived(waiting[0], True)

    # --- modules ---
    def set_allow(self, args: list[str]):
        """ALLOW Y / ALLOW N: the visitor's answer, asked once per visit."""
        self.allow = bool(args) and args[0].upper().startswith("Y")
        if not self.allow:
            self.module, self.module_data = None, None   # the C64 dropped it
            self.color_on, self.color_sent = False, None
        self.log(f"modules {'allowed' if self.allow else 'refused'} for this visit")
        if self.app:                                 # (an app that sent one carries on:
            self.wake()                              # with it, or without it)

    def module_name(self) -> str | None:
        """ctx.module_name: the file name of the module running on the C64
        (the visitor allowed it), or None."""
        if self.module is None or not self.allow:
            return None
        return self.module.path.name

    def module_text(self, text: str) -> bytes:
        """MOD text: from a module, for the page's app (module(ctx, text))."""
        if self.app:
            return self.app_event("module", text)
        return self.text_msg(self.lay, self.page)

    def area_problem(self, area: str, page: Page | None, picture: bool) -> str | None:
        """Why a module can't have its memory area on this page (None: it can)."""
        if self.vic:
            return None if area in self.vic_areas else \
                f"this VIC-20 has no RAM for the {area} area"
        if area == "picture" and picture:
            return "the page shows a full-screen picture (picture area)"
        if area == "background":
            if self.sent_bg and self.sent_bg[3:4] != b"\0":
                return "the page has a background picture or game screen (background area)"
            if page is not None and page.kind == "app":
                return "app pages can draw a game layer there (background area)"
        if area == "menu" and not self.full:
            return "the page is in menu mode; the menu area is free only in full-screen mode"
        return None

    def module_problem(self, mod, page: Page | None, picture: bool) -> str | None:
        """Why one of a module's areas (its own or a part's) isn't free here."""
        for area in mod.areas:
            problem = self.area_problem(area, page, picture)
            if problem:
                return problem
        return None

    def unload(self) -> bytes:
        self.module, self.module_data = None, None
        self.module_away, self.module_page = b"", None
        self.color_on, self.color_sent = False, None
        return modules.unload_message(message)

    def module_check(self) -> bytes:
        """The menu or the game layer is about to need the module's memory."""
        if self.module and self.module_problem(self.module, self.page, False):
            self.log(f"module {self.module.name} removed: "
                     f"{self.module_problem(self.module, self.page, False)}")
            return self.unload()
        return b""

    # --- coloured text (simplenet_text.py, modules/colortext) ---
    def color_module(self) -> dict | None:
        """site.toml [text] color_module: sent with every page that has no
        module of its own (and kept), if the file is there."""
        name = str(self.site.get("text", {}).get("color_module") or "")
        if not name:
            return None
        if modules.find_shared(name) is None:
            if not self.color_missing:
                self.color_missing = True
                self.log(f"[text] color_module {name!r} isn't in pages/_shared/modules "
                         "(build it from modules/colortext): no colours")
            return None
        return {"file": name, "keep": True, "color": True,
                "about": str(self.site.get("text", {}).get("color_about") or "")}

    def module_about(self, about: str) -> bytes:
        """What the module does, for the C64's "Allow?" screen: lines after
        the 'A' flags byte (the client shows them under its own question)."""
        if not about.strip():
            return b""
        lines = rich.wrap(rich.plain(" ".join(about.split())).translate(UNICODE_FIXES),
                          20 if self.vic else 38)[:6]
        body = b"".join(c64_ascii(l) + b"\0" for l in lines)
        return message(b"A", bytes([self.app_flags]) + body + b"\0\xff")

    def text_msg(self, lay: dict, page: Page | None, text: str | None = None) -> bytes:
        """The 'T' message, the colours for it if the colour module runs, and
        a new layout first if its "===" lines moved (they're joined to the frame)."""
        msg, runs, rules = build_text_rich(lay, page, text)
        if self.machine and page is not None and rules != self.div_rows:
            self.div_rows = rules
            self.lay = self.layout_for(page)
            msg = self.layout_messages() + msg
        if self.web:                                 # the web client colours the text
            return message(b"K", bytes([min(len(runs), 255)]) + b"".join(
                struct.pack("<HBB", off, n, c) for off, n, c in runs[:255])) + msg
        if not (self.module and self.color_on):
            return msg
        room = max(0, (min(self.module.data_size, self.color_room or 1 << 16) - 1) // 4)
        data = bytes([min(len(runs), room, 255)]) + b"".join(
            struct.pack("<HBB", off, n, c) for off, n, c in runs[:min(room, 255)])
        if data == self.color_sent:                  # (the module still has these)
            return msg
        self.color_sent = data
        return self.module.data_message(message, 0, data) + msg   # ('T' ends a reply)

    def page_module(self, page: Page | None, picture: bool) -> bytes:
        """'C' and 'D' messages for the page's [module], and removing the
        module of the page before (unless it has keep = true and its memory
        is still free)."""
        cfg = page.cfg.get("module") if page else None
        if isinstance(cfg, str):
            cfg = {"file": cfg}
        if self.web:                                 # the web client runs no modules:
            return self.web_page_samples(page, cfg)  # it plays a sample player's sounds
        if self.vic:                                 # the VIC-20: [module] vic20 = "x.prg"
            cfg = {**cfg, "file": cfg.get("vic20"), "parts": cfg.get("vic20_parts")} \
                if isinstance(cfg, dict) and cfg.get("vic20") else None
        elif cfg is None and page is not None:
            cfg = self.color_module()
        want, blocks = None, None
        if isinstance(cfg, dict) and cfg.get("file") and self.allow is not False:
            name = str(cfg["file"])
            try:
                path = self.find_or_fail(page.folder, name)
                want = modules.load_module(path)
                if want.computer != ("vic20" if self.vic else "c64"):
                    raise ValueError(f"it's a {want.computer} module")
                want = modules.with_parts(want, [self.find_or_fail(page.folder, str(n))
                                                 for n in cfg.get("parts") or []])
                blocks = modules.page_data(want, cfg, page.folder, self.machine,
                                           find_file, color)
            except (OSError, ValueError, EOFError, wave_error) as e:
                self.log(f"{page.folder.name}: module {name}: {e}")
                want = None
        out = b""
        if self.module:
            same = want is not None and want.same_as(self.module)
            problem = self.module_problem(self.module, page, picture)
            if problem or not (same or (self.module_keep and want is None)):
                if problem and (same or self.module_keep):
                    self.log(f"module {self.module.name} removed: {problem}")
                out += self.unload()
            elif same:                               # still loaded: new data only
                self.module_keep = bool(cfg.get("keep", False))
                if blocks != self.module_data:
                    out += b"".join(want.data_message(message, o, d) for o, d in blocks)
                    self.module_data = blocks
                return out
        if want is None:
            if self.module and self.module_away and (page is None or self.module_page is None
                                                      or page.folder != self.module_page):
                out += self.module.data_message(message, 0, self.module_away)
            return out
        problem = self.module_problem(want, page, picture)
        if problem:
            self.log(f"{page.folder.name}: module {want.name} not sent: {problem}")
            return out
        self.module, self.module_data = want, blocks
        self.module_keep = bool(cfg.get("keep", False))
        self.module_away, self.module_page = b"", None
        self.color_on, self.color_sent = bool(cfg.get("color")), None
        self.color_room = int(cfg.get("color_bytes") or 0)  # (0: the whole data area)
        if self.allow is None:                       # (the C64 is about to ask "Allow?")
            out += self.module_about(str(cfg.get("about") or cfg.get("description") or ""))
        out += want.code_message(message)
        out += b"".join(want.data_message(message, o, d) for o, d in blocks)
        self.log(f"module {want.path.relative_to(BASE)} at ${want.load:04X} "
                 f"({', '.join(want.areas)} area, {len(out)} bytes with its data)")
        return out

    def web_page_samples(self, page: Page | None, cfg) -> bytes:
        """The web client instead of the sample player: the page's
        [module.samples] WAV files for its keys 1-9 ('W' messages), sent once
        per page; leaving the page clears them."""
        out = b""
        if self.web_away and (page is None or page.folder != self.web_away[2]):
            out += web_message(*self.web_away[:2])   # (ctx.web_send's away: page left)
            self.web_away = None
        samples = cfg.get("samples") if isinstance(cfg, dict) else None
        key = page.folder if (samples and page is not None) else None
        if key == self.web_samples:
            return out
        if self.web_samples is not None:
            out += message(b"W", b"\0")
        self.web_samples = key
        if key is None:
            return out
        files = samples.get("files", [])
        for n, name in enumerate([files] if isinstance(files, str) else list(files)[:9]):
            path = find_file(page.folder, str(name))
            if path is None:
                self.log(f"{page.folder.name}: sample {name!r} not found")
                continue
            out += wav_messages(n + 1, path.read_bytes(), False)
        return out

    def find_or_fail(self, folder: Path, name: str) -> Path:
        path = find_file(folder, name)
        if path is None:
            raise FileNotFoundError(f"{name!r} not found in {folder.name} or _shared")
        return path

    def leave_app(self, pausing: bool = False):
        """Leaving an app page. Games that allow it (RESUME = True in app.py, or
        resume = true in page.toml) are kept for when the visitor comes back."""
        if self.app is None:
            return
        module, ctx = self.app
        self.app = None
        self.end_app(module, ctx, self.page, pausing)

    def end_app(self, module, ctx, page, pausing: bool):
        resumable = getattr(module, "RESUME", False) or (
            page is not None and page.cfg.get("resume", False))
        if pausing and resumable:
            ctx._waker = None                        # no wake-ups while away
            apps.call(module, "pause", ctx)
            self.paused[ctx.folder] = (module, ctx)
        else:
            apps.call(module, "leave", ctx)

    def stop_background(self, why: str = ""):
        """Stop every app this visitor keeps running (logout, hang-up)."""
        with BACKGROUND_LOCK:
            gone, self.background = list(self.background.values()), {}
        for b in gone:
            b.stopped(why)

    def end_paused(self):
        for module, ctx in self.paused.values():
            apps.call(module, "leave", ctx)
        self.paused.clear()

    def module_wants_background(self, page: Page) -> str | None:
        """The file name of the page's module if it lives in the background area
        (it gets the memory instead of the background picture)."""
        if self.vic:
            return None
        cfg = page.cfg.get("module")
        if isinstance(cfg, str):
            cfg = {"file": cfg}
        if not (isinstance(cfg, dict) and cfg.get("file")) or not self.machine \
                or self.allow is False or page.kind == "app":
            return None
        path = find_file(page.folder, str(cfg["file"]))
        try:
            if path and (modules.load_module(path).area == "background" or any(
                    modules.Part(p, "c64").area == "background" for p in
                    (find_file(page.folder, str(n)) for n in cfg.get("parts") or []) if p)):
                return path.name
        except (OSError, ValueError, EOFError):
            pass
        return None

    def page_background(self, page: Page, lay: dict, layout: bytes) -> bytes:
        """The page's background_image, else background.png in its folder, else the
        site's [screen] background_image, else none. A module in the background
        area takes priority: the page then has no picture."""
        if self.vic:                                 # (the VIC-20: text only)
            return b""
        name, folder = page.cfg.get("background_image"), page.folder
        mod = self.module_wants_background(page)
        if mod:
            if self.sent_bg not in (None, message(b"B", b"\0")):
                self.log(f"{page.folder.name}: no background picture "
                         f"(module {mod} uses the background area)")
            name = "none"
        if name is None:
            if find_file(page.folder, "background.png", shared=False):
                name = "background.png"
            else:
                name, folder = lay["screen"].get("background_image") or "none", BASE
        path = None
        if str(name).lower() not in ("", "none", "off"):
            path = find_file(folder, str(name))
            if path is None:
                self.log(f"background {name!r} not found in {folder.name} or _shared")
        if path is None:
            msg = message(b"B", b"\0")
        else:
            try:
                msg, info = background_message(path, lay, layout)
            except (ValueError, OSError, zlib_error) as e:
                self.log(f"{path.name}: {e}")
                msg = message(b"B", b"\0")
            else:
                if msg != self.sent_bg:
                    self.log(f"background {path.relative_to(BASE)}: {info}")
        if msg == self.sent_bg or (self.sent_bg is None and msg == message(b"B", b"\0")):
            return b""
        self.sent_bg = msg
        return msg

    def picture_only(self, page: Page) -> bool:
        """A picture page with no text of its own (nothing to show a VIC-20)."""
        if page.kind != "text" or (page.folder / page.text_file).is_file():
            return False
        name = page.cfg.get("picture")
        if name is not None:
            return str(name).lower() not in ("", "none", "off")
        return any(find_file(page.folder, n, shared=False)
                   for n in ("picture.png", "picture.kla", "picture.koa"))

    def page_picture(self, page: Page) -> bytes:
        """Full-screen picture: page.toml picture = "...", else picture.png/.kla here."""
        if self.vic:                                 # (the VIC-20: text only)
            return b""
        name = page.cfg.get("picture")
        if name is None:
            path = next((p for n in ("picture.png", "picture.kla", "picture.koa")
                         if (p := find_file(page.folder, n, shared=False))), None)
        elif str(name).lower() in ("", "none", "off"):
            return b""
        else:
            path = find_file(page.folder, str(name))
            if path is None:
                self.log(f"picture {name!r} not found in {page.folder.name} or _shared")
        if path is None:
            return b""
        bg = page.cfg.get("picture_background")
        bg = None if bg is None else color(bg)
        try:
            payload = cached(("pic", path, path.stat().st_mtime, bg),
                             lambda: gfx.picture_payload(path, bg))
        except (ValueError, OSError, zlib_error, IndexError) as e:
            self.log(f"{path.name}: {e}")
            return b""
        self.log(f"picture {path.relative_to(BASE)}")
        return message(b"P", payload)

    def page_sprites(self, page: Page) -> bytes:
        """Game script steps for the page's sprites, or b"" if the C64 shows
        them already (or there are none, and none were shown before)."""
        if self.vic:                                 # (the VIC-20: text only)
            return b""
        steps, n, problems = sprites_script(page)
        self.page_sprite_n = n
        for p in problems:
            self.log(f"{page.folder.name}: {p}")
        if steps == self.sent_sprites or (self.sent_sprites is None and n == 0):
            return b""
        self.sent_sprites = steps
        return steps

    def page_music(self, page: Page) -> bytes:
        """The page's own music, else the site music from site.toml, else silence."""
        if self.vic:                                 # (the VIC-20: text only)
            return b""
        folder, name, song = page.folder, page.cfg.get("music"), page.cfg.get("song")
        if name is None:
            if find_variant(page.folder, "music.sid", self.machine, shared=False):
                name = "music.sid"
            else:                                    # the menu's or the site's music
                snd = self.site["sound"]
                folder, name, song = snd.get("folder", BASE), snd.get("music") or "none", \
                    snd.get("song")
        name = str(name)
        if name.lower() in ("", "none", "off", "stop"):
            if self.music is None:
                return b""
            self.music = None
            return stop_message(self.machine)
        return self.change_music(folder, name, song)

    def change_music(self, folder: Path, name: str, song) -> bytes:
        path = find_variant(folder, name, self.machine)
        if path is None:
            self.log(f"music {name!r} not found in {folder.name} or _shared")
            return b""
        key = (path, song)
        if key == self.music:
            return b""                               # already playing
        try:
            msg = music_message(path, int(song) if song else None, self.machine)
        except (ValueError, OSError, struct.error) as e:
            self.log(f"{path.name}: {e}")
            return b""
        self.music = key
        self.log(f"music {path.relative_to(BASE)} ({len(msg)} bytes)")
        return msg

    def page_sound(self, page: Page) -> bytes:
        name = page.cfg.get("sound")
        if name is None:
            path = find_file(page.folder, "sound.sfx", shared=False)
        else:
            path = find_file(page.folder, str(name)) if str(name) else None
            if path is None and str(name):
                self.log(f"sound {name!r} not found in {page.folder.name} or _shared")
        if path is None:
            return b""
        try:
            return sfx_message(path, self.machine, self.vic)
        except (ValueError, OSError) as e:
            self.log(f"{path.name}: {e}")
            return b""


# ---------------------------------------------------------------------------
# Files for the web client ('F' messages)
# ---------------------------------------------------------------------------
FILE_CHUNK = 32768
MAX_WEB_FILE = 4 << 20             # the longest FILE line the web client may send


def web_message(name: str, data: bytes) -> bytes:
    """'Y': data for one of the web client's stand-ins for a module."""
    n = name.encode("ascii", "replace")[:32]
    return message(b"Y", bytes([len(n)]) + n + data)


def wav_messages(key: int, data: bytes, play: bool) -> bytes:
    """'W' messages: a WAV file for the web client, for key 1-9 (0: none,
    just play it): 1 + key + play + size, pieces (2 + data), the end (3).
    """
    out = message(b"W", bytes([1, key, int(play)]) + struct.pack("<I", len(data)))
    for i in range(0, len(data), FILE_CHUNK):
        out += message(b"W", b"\2" + data[i:i + FILE_CHUNK])
    return out + message(b"W", b"\3")


def file_messages(files: list, ask: int | None) -> bytes:
    """'F' messages: for each file a start (0, size, name), its pieces (1,
    data) and an end (2); then a file request (3, the most bytes) if asked."""
    out = b""
    for name, data in files:
        out += message(b"F", b"\0" + struct.pack("<I", len(data)) + name.encode("utf-8")[:100])
        for i in range(0, len(data), FILE_CHUNK):
            out += message(b"F", b"\1" + data[i:i + FILE_CHUNK])
        out += message(b"F", b"\2")
    if ask:
        out += message(b"F", b"\3" + struct.pack("<I", max(0, min(ask, MAX_WEB_FILE))))
    return out


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
PROXY_V2_SIG = b"\r\n\r\n\x00\r\nQUIT\n"


def plain_ip(text: str) -> str:
    """An address as one spelling: '::ffff:10.0.0.1' and '10.0.0.1' match."""
    try:
        ip = ipaddress.ip_address(str(text).strip())
    except ValueError:
        return str(text).strip()
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


async def read_proxy_header(reader) -> tuple | None:
    """The PROXY protocol header a proxy in front of the server (nginx with
    proxy_protocol on, HAProxy send-proxy / send-proxy-v2) puts before the
    visitor's bytes: the visitor's real (address, port). None for a proxy's
    own check (UNKNOWN / LOCAL). Raises ValueError if the header is bad."""
    first = await reader.readexactly(5)
    if first == b"PROXY":                                  # version 1: one text line
        rest = await reader.readuntil(b"\r\n")
        if len(rest) > 102:
            raise ValueError("PROXY line too long")
        words = rest.decode("ascii", "replace").split()
        if words and words[0] == "UNKNOWN":
            return None
        if len(words) != 5 or words[0] not in ("TCP4", "TCP6"):
            raise ValueError(f"bad PROXY line: {rest[:60]!r}")
        return plain_ip(words[1]), int(words[3])
    if first != PROXY_V2_SIG[:5]:
        raise ValueError(f"no PROXY header (it began {first!r})")
    if first + await reader.readexactly(7) != PROXY_V2_SIG:   # version 2: binary
        raise ValueError("no PROXY header")
    ver_cmd, family, size = struct.unpack(">BBH", await reader.readexactly(4))
    body = await reader.readexactly(size)
    if ver_cmd >> 4 != 2:
        raise ValueError("bad PROXY version")
    if ver_cmd & 15 == 0:                                  # LOCAL: the proxy's own check
        return None
    if family >> 4 == 1 and size >= 12:                    # IPv4
        return str(ipaddress.IPv4Address(body[0:4])), struct.unpack(">H", body[8:10])[0]
    if family >> 4 == 2 and size >= 36:                    # IPv6
        return (plain_ip(str(ipaddress.IPv6Address(body[0:16]))),
                struct.unpack(">H", body[32:34])[0])
    return None


def from_proxy(peer) -> bool:
    """Whether this connection comes from one of site.toml's proxy_from."""
    proxies = load_site()["server"].get("proxy_from") or []
    if isinstance(proxies, str):
        proxies = [proxies]
    return bool(peer) and plain_ip(peer[0]) in {plain_ip(a) for a in proxies}


async def handle_websocket(reader, writer):
    """A browser's connection (the web client), on websocket_port."""
    peer = writer.get_extra_info("peername")
    opened = await websocket.accept(reader, writer, lambda text: print(peer, text, flush=True))
    if opened is None:
        return
    ws_reader, ws_writer, headers = opened
    via = " (web)"
    if from_proxy(peer):
        # nginx in front: the visitor's real address is in X-Real-IP (or the
        # last X-Forwarded-For); only our own proxy is believed
        real = headers.get("x-real-ip") or \
            headers.get("x-forwarded-for", "").split(",")[-1].strip()
        if real:
            via = f" (web, via {peer[0]})"
            peer = (plain_ip(real), 0)
            ws_writer.peer = peer
    await serve(ws_reader, ws_writer, peer, via, web=True)


async def handle(reader, writer):
    peer = writer.get_extra_info("peername")
    via = ""
    if from_proxy(peer):
        # A connection from our own proxy: its first bytes say who the visitor is.
        try:
            real = await asyncio.wait_for(read_proxy_header(reader), 10)
        except (ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError, ConnectionError) as e:
            print(peer, f"proxy connection without a good PROXY header ({e or 'timed out'}): "
                  "closed (is proxy_protocol on in the proxy?)", flush=True)
            writer.close()
            return
        if real is None:                       # the proxy checking we're up: nothing to do
            writer.close()
            return
        via = f" (via {peer[0]})"
        peer = real
    await serve(reader, writer, peer, via)


async def serve(reader, writer, peer, via: str = "", web: bool = False):
    """One visitor, from connecting to hanging up (a C64 or VIC-20 on a
    modem, or the web client on a WebSocket: the same bytes either way)."""
    s = Session(peer, writer, asyncio.get_running_loop())
    s.web = web
    s.log("connect" + via)
    admin.online_add(s)
    idle = float(load_site()["server"].get("idle_minutes", 30)) * 60
    try:
        while True:
            try:
                first = await (asyncio.wait_for(reader.read(1), idle) if idle > 0
                               else reader.read(1))
            except asyncio.TimeoutError:
                s.log(f"idle for {idle / 60:g} minutes: disconnecting")
                break
            if not first:
                break
            if first == transfer.SOH and s.transfer is not None:
                # a file transfer's frame (a module owns the line: simplenet_transfer)
                try:
                    head = await asyncio.wait_for(reader.readexactly(3), 60)
                    size = head[1] | head[2] << 8
                    if size > transfer.MAX_FRAME:
                        s.log(f"transfer: a frame of {size} bytes: ending it")
                        s.end_transfer("error", "bad frame")
                        continue
                    body = await asyncio.wait_for(reader.readexactly(size + 2), 120)
                except asyncio.TimeoutError:
                    s.log("transfer: a frame stopped halfway (timed out)")
                    continue
                reply = await asyncio.to_thread(s.transfer_frame, head[0], body[:size],
                                                body[size:])
                if reply:
                    writer.write(reply)
                    await writer.drain()
                continue
            line = first + (await reader.readline() if first != b"\n" else b"")
            words = line.decode("ascii", "ignore").strip().split()
            s.line_in()
            if not words:
                continue
            cmd = words[0].upper()
            if cmd in ("PING",):                     # keep-alive: nothing to do
                s.try_push()
                continue
            if cmd == "QUIT" or s.kicked:
                break
            if cmd == "LINE" and s.hidden_input:    # a password: never in the log
                s.log("LINE (hidden)")
            elif cmd == "FILE":                      # (a web upload: not all of it)
                s.log(f"FILE ({len(line)} bytes)")
            elif cmd != "POLL":                      # (POLLs would flood the log)
                s.log(" ".join(words))
            else:
                s.dlog("POLL")
            s.busy = True                            # (no badge pushes in between)
            try:
                if s.access_stale and cmd != "HELLO":
                    await asyncio.to_thread(s.refresh_role)
                reply = await dispatch(s, cmd, words, line)
            except Exception:                        # a bug: log it in full, hang up
                s.log(f"server error while answering {cmd}:\n{traceback.format_exc()}")
                break
            if reply is None:
                s.reply_out(None)
                continue
            s.dlog(f"reply to {cmd}: {describe(reply)}")
            writer.write(reply)
            s.reply_out(reply)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        s.closed = True
        admin.online_remove(s)
        writer.close()
        await asyncio.to_thread(s.leave_app)
        await asyncio.to_thread(s.drop_return)
        await asyncio.to_thread(s.end_paused)
        s.stop_background("hung up")
        if s.user_id is not None:
            await asyncio.to_thread(s.mark_seen)
        s.db.close()
        s.log("disconnect")


async def dispatch(s, cmd: str, words: list[str], line: bytes):
    """The reply to one line from the C64, or None (no reply)."""
    if cmd not in ("HELP", "PING", "POLL"):          # (F1 again: the next help page)
        s.help_page = 0
    if cmd == "HELLO":
        return await asyncio.to_thread(s.hello, words[1:])
    if cmd == "FILE":                                # the web client: an upload
        if not s.web:                                # ("FILE name data", base64; data
            return None                              # "-": too big to send)
        name, data = "", b""
        try:
            name = base64.b64decode(words[1] if len(words) > 1 else "").decode("utf-8", "replace")[:100]
            data = None if words[2:3] == ["-"] else base64.b64decode(
                words[2] if len(words) > 2 else "", validate=True)
        except (ValueError, binascii.Error):
            s.log("FILE: not base64")
        return await asyncio.to_thread(s.app_event, "file", name, data)
    if cmd == "GET":
        try:
            idx = int(words[1])
        except (IndexError, ValueError):
            idx = -1
        return await asyncio.to_thread(s.get, idx)
    if cmd == "KEY":
        try:
            code = int(words[1]) & 255
        except (IndexError, ValueError):
            return None
        return await asyncio.to_thread(s.app_event, "key", apps.key_name(code))
    if cmd == "LINE":
        text = line.decode("ascii", "replace").rstrip("\r\n")[5:]
        return await asyncio.to_thread(s.app_event, "line", text)
    if cmd == "CANCEL":
        return await asyncio.to_thread(s.app_event, "cancel")
    if cmd == "POLL":
        return await asyncio.to_thread(s.poll)
    if cmd == "MENU":
        return await asyncio.to_thread(s.menu)
    if cmd == "HELP":
        return await asyncio.to_thread(s.help)
    if cmd == "NOTICES":
        return await asyncio.to_thread(s.open_notices)
    if cmd == "ALLOW":                               # no reply
        s.set_allow(words[1:])
        return None
    if cmd == "MOD":
        text = line.decode("ascii", "replace").rstrip("\r\n")[4:]
        return await asyncio.to_thread(s.module_text, text)
    return None


def parse_args(site: dict):
    p = argparse.ArgumentParser(description="SimpleNet server for the C64 client")
    p.add_argument("-n", "--network", default=str(site["server"]["host"]), metavar="ADDRESS",
                   help="address to listen on, e.g. 127.0.0.1 (default: %(default)s)")
    p.add_argument("-p", "--port", type=int, default=int(site["server"]["port"]),
                   help="port to listen on (default: %(default)s)")
    args = p.parse_args()
    if not 1 <= args.port <= 65535:
        p.error("the port must be between 1 and 65535")
    return args.network, args.port


async def main(host: str, port: int):
    site = load_site()
    try:
        check_geometry(site)
    except ValueError as e:
        raise SystemExit(f"site.toml: {e}")
    print(f"{len(load_pages())} pages in {PAGES_DIR}")
    try:
        server = await asyncio.start_server(handle, host, port)
    except OSError as e:
        raise SystemExit(f"cannot listen on {host}:{port}: {e.strerror or e}")
    print(f"SimpleNet listening on {host}:{port}")
    servers = [server]
    ws_port = int(site["server"].get("websocket_port", 0) or 0)
    if ws_port:
        try:
            servers.append(await asyncio.start_server(handle_websocket, host, ws_port))
        except OSError as e:
            raise SystemExit(f"cannot listen on {host}:{ws_port} (websocket_port): "
                             f"{e.strerror or e}")
        print(f"WebSockets (the web client) on {host}:{ws_port}")
    await asyncio.gather(*(sv.serve_forever() for sv in servers))


def check_database_file():
    """database.toml holds the database password: warn if other users on the
    machine can read it (Linux; Windows uses access lists, not checked)."""
    path = apps.DB_FILE
    if not path.is_file():
        return
    if os.name != "posix":
        print(f"Reminder: keep {path.name} readable by your account only "
              "(it holds the database password).")
        return
    try:
        st = path.stat()
    except OSError as e:
        print(f"Warning: can't check {path.name}: {e}")
        return
    if st.st_mode & 0o077:
        print(f"Warning: {path.name} can be read by other users on this machine "
              f"(permissions {st.st_mode & 0o777:o}). It holds the database password.\n"
              f"         Fix it with:  chmod 600 {path}")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        print(f"Warning: {path.name} belongs to another user (uid {st.st_uid}), not the "
              "one running the server.\n"
              f"         Fix it with:  sudo chown $USER {path}")


if __name__ == "__main__":
    host, port = parse_args(load_site())
    check_database_file()
    if hasattr(signal, "SIGUSR1"):                   # (Linux) "kill -USR1": print what every
        faulthandler.register(signal.SIGUSR1, all_threads=True)   # thread is doing right now
    try:
        asyncio.run(main(host, port))
    except KeyboardInterrupt:
        print("\nSimpleNet stopped")
