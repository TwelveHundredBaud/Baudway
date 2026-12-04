"""Door games for the SimpleNet server (used by pages/35-games/15-doors).

A door is a separate program (a Linux program, or a DOS one under DOSEMU2)
that expects a terminal. The server is that terminal: the door runs in a
pseudo-terminal, a Terminal below keeps a copy of its screen (the ANSI codes
doors use: colours, cursor moves, clearing), and the page sends the C64 only
the characters that changed, as CELLS steps of a game script. Keys come
back as KEY lines and are turned into what the door expects.

    Terminal(w, h)       the door's screen; feed(text) applies its output
    Door(...)            one running door: start(), send_keys(), stop()
    load_catalog(cfg)    the doors listed in the page's config.toml, with
                         alpha / shortname / genre worked out when missing
    write_dropfiles()    DOOR.SYS and DORINFO1.DEF for a node

Linux only: pseudo-terminals don't exist on Windows (the page says so).
"""
import codecs
import collections
import os
import re
import signal
import threading
import time
from pathlib import Path

try:                                    # (Linux and macOS)
    import fcntl
    import pty
    import struct
    import termios
    HAVE_PTY = True
except ImportError:
    HAVE_PTY = False

BASE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Colours and characters
# ---------------------------------------------------------------------------
# ANSI colour 0-15 (normal, then bright) -> C64 colour
ANSI_TO_C64 = [0, 2, 5, 9, 6, 4, 3, 15,          # black red green brown blue magenta cyan grey
               11, 10, 13, 7, 14, 4, 3, 1]      # bright: dark grey, light red, light green,
                                                # yellow, light blue, purple, cyan, white

# Unicode (CP437 decoded) -> C64 screen code, lower/upper case set. +128 = reverse.
GRAPHICS = {
    "─": 0x40, "━": 0x40, "═": 0x40, "│": 0x5D, "┃": 0x5D, "║": 0x5D,
    "┌": 0x70, "╔": 0x70, "╓": 0x70, "╒": 0x70, "┐": 0x6E, "╗": 0x6E, "╖": 0x6E, "╕": 0x6E,
    "└": 0x6D, "╚": 0x6D, "╙": 0x6D, "╘": 0x6D, "┘": 0x7D, "╝": 0x7D, "╜": 0x7D, "╛": 0x7D,
    "├": 0x6B, "╠": 0x6B, "╟": 0x6B, "╞": 0x6B, "┤": 0x73, "╣": 0x73, "╢": 0x73, "╡": 0x73,
    "┬": 0x72, "╦": 0x72, "╤": 0x72, "╥": 0x72, "┴": 0x71, "╩": 0x71, "╧": 0x71, "╨": 0x71,
    "┼": 0x5B, "╬": 0x5B, "╪": 0x5B, "╫": 0x5B,
    "█": 0xA0, "▄": 0x62, "▀": 0xE2, "▌": 0x61, "▐": 0xE1,
    "░": 0x66, "▒": 0x66, "▓": 0xE6, "■": 0x51, "▪": 0x51, "●": 0x51, "•": 0x51,
    "○": 0x57, "♥": 0x53, "♦": 0x5A, "♣": 0x58, "♠": 0x41, "✓": 0x7A, "√": 0x7A,
    "▁": 0x64, "▔": 0x63, "▏": 0x65, "▕": 0x67, "▖": 0x7B, "▗": 0x6C, "▘": 0x7E, "▝": 0x7C,
    "π": 0x5E, "·": 0x2E, "∙": 0x2E, "°": 0x2A, "←": 0x1F, "↑": 0x1E,
    "→": 0x3E, "↓": 0x56, "►": 0x3E, "◄": 0x3C, "▲": 0x1E, "▼": 0x56,
    "£": 0x1C, "¢": 0x43, "±": 0x2B, "÷": 0x2F, "×": 0x58, "«": 0x3C, "»": 0x3E,
    "‘": 0x27, "’": 0x27, "“": 0x22, "”": 0x22, "–": 0x2D, "—": 0x2D, "…": 0x2E,
}
ACCENTS = {ord(k): v for k, v in zip(
    "áàâäãåāéèêëēíìîïóòôöõøúùûüçñýÿÁÀÂÄÃÅÉÈÊËÍÌÎÏÓÒÔÖÕØÚÙÛÜÇÑÝßæÆ",
    "aaaaaaaeeeeeiiiioooooouuuucnyyAAAAAAEEEEIIIIOOOOOOUUUUCNYsaA")}


def screen_code(ch: str) -> int:
    """One character -> a C64 screen code (lower/upper case set)."""
    if ch in GRAPHICS:
        return GRAPHICS[ch]
    ch = ch.translate(ACCENTS)
    c = ord(ch[:1] or " ")
    if 97 <= c <= 122:
        return c - 96
    if 65 <= c <= 90 or 32 <= c <= 63:
        return c
    return {64: 0, 91: 0x1B, 93: 0x1D, 94: 0x1E, 95: 0x64, 92: 0x4D, 124: 0x5D,
            123: 0x28, 125: 0x29, 126: 0x2D, 96: 0x27}.get(c, 0x20 if c < 32 else 0x3F)


def cell_for(ch: str, fg: int, bg: int, rev: bool) -> tuple[int, int]:
    """A terminal cell -> (screen code, C64 colour). The C64 has one
    background colour for the screen, so a coloured background becomes a
    reversed character in that colour."""
    if rev:
        fg, bg = bg, fg
    code = screen_code(ch)
    if bg % 8 == 0:                              # (black: the screen's own)
        return code, ANSI_TO_C64[fg]
    if code == 0x20:
        return 0xA0, ANSI_TO_C64[bg]             # a coloured block
    return code ^ 0x80, ANSI_TO_C64[bg]          # the text shows in the screen colour


# ---------------------------------------------------------------------------
# The terminal
# ---------------------------------------------------------------------------
class Terminal:
    """A w x h ANSI screen: what the door thinks it has drawn."""

    def __init__(self, w: int, h: int, wrap: bool = True, history: int = 500):
        self.w, self.h, self.autowrap = w, h, wrap
        self.answers = bytearray()               # replies the door asked for (ESC[6n)
        self.bell = False
        self.history = collections.deque(maxlen=history)   # lines gone off the top
        self.reset()

    def reset(self):
        self.fg, self.bg, self.bold, self.rev = 7, 0, False, False
        self.x = self.y = 0
        self.saved = (0, 0)
        self.top, self.bottom = 0, self.h - 1
        self.cursor_on = True
        self.pending_wrap = False
        self.cells = [[(" ", 7, 0, False)] * self.w for _ in range(self.h)]
        self._esc = None                         # None, "", "[...", "]..."
        self.changed = True

    def _blank(self):
        return (" ", 7, self.bg, False)

    def _keep(self, row):
        """A line leaving the screen: into the history (scrollback)."""
        if self.history.maxlen and any(c[0] != " " or c[2] % 8 for c in row):
            self.history.append(list(row))
        elif self.history.maxlen and self.history and any(
                c[0] != " " for c in self.history[-1]):
            self.history.append(list(row))       # (one blank line between paragraphs)

    def _keep_screen(self):
        """The screen is being cleared: its lines go into the history too, so
        a door that redraws whole screens can still be scrolled back."""
        rows = self.cells
        last = max((i for i, r in enumerate(rows) if any(c[0] != " " for c in r)), default=-1)
        for r in rows[:last + 1]:
            self._keep(r)

    def _scroll_up(self, n=1):
        for _ in range(n):
            if self.top == 0:
                self._keep(self.cells[0])
            del self.cells[self.top]
            self.cells.insert(self.bottom, [self._blank()] * self.w)

    def _scroll_down(self, n=1):
        for _ in range(n):
            del self.cells[self.bottom]
            self.cells.insert(self.top, [self._blank()] * self.w)

    def _newline(self):
        if self.y == self.bottom:
            self._scroll_up()
        elif self.y < self.h - 1:
            self.y += 1

    def _put(self, ch):
        if self.pending_wrap:
            self.pending_wrap = False
            self.x = 0
            self._newline()
        row = self.cells[self.y]
        fg = self.fg + 8 if self.bold and self.fg < 8 else self.fg
        row[self.x] = (ch, fg, self.bg, self.rev)
        if self.x == self.w - 1:
            self.pending_wrap = self.autowrap
        else:
            self.x += 1

    def feed(self, text: str):
        self.changed = True
        for ch in text:
            esc = self._esc
            if esc is not None:
                self._escape(ch)
                continue
            o = ord(ch)
            if o == 27:
                self._esc = ""
            elif o >= 32 and o != 127:
                self._put(ch)
            elif ch == "\r":
                self.x, self.pending_wrap = 0, False
            elif ch == "\n" or ch == "\x0b":
                self.pending_wrap = False
                self._newline()
            elif ch == "\x0c":                   # form feed: a clear screen (DOS doors)
                self._erase_display(2)
                self.x = self.y = 0
            elif ch == "\b":
                self.pending_wrap = False
                self.x = max(0, self.x - 1)
            elif ch == "\t":
                self.x = min(self.w - 1, (self.x // 8 + 1) * 8)
            elif ch == "\a":
                self.bell = True

    def _escape(self, ch):
        esc = self._esc
        if esc == "":
            if ch == "[":
                self._esc = "["
            elif ch == "]":
                self._esc = "]"
            elif ch in "()#%":
                self._esc = ch                   # charset choice: one more character
            else:
                self._esc = None
                if ch == "7":
                    self.saved = (self.x, self.y)
                elif ch == "8":
                    self.x, self.y = self.saved
                elif ch == "D":
                    self._newline()
                elif ch == "M":
                    if self.y == self.top:
                        self._scroll_down()
                    else:
                        self.y = max(0, self.y - 1)
                elif ch == "E":
                    self.x = 0
                    self._newline()
                elif ch == "c":
                    self._keep_screen()
                    self.reset()
            return
        if esc in "()#%":
            self._esc = None
            return
        if esc[0] == "]":                        # OSC (a window title): up to BEL or ST
            if ch == "\a" or ch == "\\" or len(esc) > 200:
                self._esc = None
            else:
                self._esc = esc + ch
            return
        if "@" <= ch <= "~":                     # the end of a CSI sequence
            self._esc = None
            self._csi(esc[1:], ch)
        elif len(esc) > 40:
            self._esc = None                     # (junk)
        else:
            self._esc = esc + ch

    def _erase_display(self, n):
        b = self._blank()
        if n == 0:
            self.cells[self.y][self.x:] = [b] * (self.w - self.x)
            for r in range(self.y + 1, self.h):
                self.cells[r] = [b] * self.w
        elif n == 1:
            self.cells[self.y][:self.x + 1] = [b] * (self.x + 1)
            for r in range(self.y):
                self.cells[r] = [b] * self.w
        else:
            self._keep_screen()
            self.cells = [[b] * self.w for _ in range(self.h)]

    def _csi(self, params: str, final: str):
        private = params[:1] in "?<=>" and params[:1] != ""
        if private:
            params = params[1:]
        try:
            args = [int(p) if p else 0 for p in params.split(";")] if params else []
        except ValueError:
            args = []
        a = args[0] if args else 0
        n = max(1, a)
        self.pending_wrap = False
        if private:
            if final in "hl" and a == 25:
                self.cursor_on = final == "h"
            return
        if final == "A":
            self.y = max(self.top if self.y >= self.top else 0, self.y - n)
        elif final == "B":
            self.y = min(self.bottom if self.y <= self.bottom else self.h - 1, self.y + n)
        elif final in "Ca":
            self.x = min(self.w - 1, self.x + n)
        elif final == "D":
            self.x = max(0, self.x - n)
        elif final == "E":
            self.x, self.y = 0, min(self.h - 1, self.y + n)
        elif final == "F":
            self.x, self.y = 0, max(0, self.y - n)
        elif final in "G`":
            self.x = min(self.w - 1, n - 1)
        elif final == "d":
            self.y = min(self.h - 1, n - 1)
        elif final in "Hf":
            row = args[0] if args else 1
            col = args[1] if len(args) > 1 else 1
            self.y = min(self.h - 1, max(1, row) - 1)
            self.x = min(self.w - 1, max(1, col) - 1)
        elif final == "J":
            self._erase_display(a)
            if a == 2 and not args[1:]:          # (ANSI.SYS also homes the cursor)
                self.x = self.y = 0
        elif final == "K":
            b, row = self._blank(), self.cells[self.y]
            if a == 0:
                row[self.x:] = [b] * (self.w - self.x)
            elif a == 1:
                row[:self.x + 1] = [b] * (self.x + 1)
            else:
                self.cells[self.y] = [b] * self.w
        elif final == "X":
            row = self.cells[self.y]
            for i in range(self.x, min(self.w, self.x + n)):
                row[i] = self._blank()
        elif final == "P":
            row = self.cells[self.y]
            del row[self.x:self.x + n]
            row += [self._blank()] * (self.w - len(row))
        elif final == "@":
            row = self.cells[self.y]
            for _ in range(n):
                row.insert(self.x, self._blank())
            del row[self.w:]
        elif final == "L" and self.top <= self.y <= self.bottom:
            for _ in range(n):
                del self.cells[self.bottom]
                self.cells.insert(self.y, [self._blank()] * self.w)
        elif final == "M" and self.top <= self.y <= self.bottom:
            for _ in range(n):
                del self.cells[self.y]
                self.cells.insert(self.bottom, [self._blank()] * self.w)
        elif final == "S":
            self._scroll_up(n)
        elif final == "T":
            self._scroll_down(n)
        elif final == "r":
            top = (args[0] if args else 1) or 1
            bottom = (args[1] if len(args) > 1 else self.h) or self.h
            if 1 <= top < bottom <= self.h:
                self.top, self.bottom = top - 1, bottom - 1
            else:
                self.top, self.bottom = 0, self.h - 1
            self.x = self.y = 0
        elif final == "s":
            self.saved = (self.x, self.y)
        elif final == "u":
            self.x, self.y = self.saved
        elif final == "n":
            if a == 6:                           # where is the cursor? (doors test for
                self.answers += f"\x1b[{self.y + 1};{self.x + 1}R".encode()   # ANSI this way)
            elif a == 5:
                self.answers += b"\x1b[0n"
        elif final == "c" and a == 0:            # what terminal is this?
            self.answers += b"\x1b[?1;0c"
        elif final == "m":
            self._sgr(args or [0])

    def _sgr(self, args):
        i = 0
        while i < len(args):
            a = args[i]
            if a == 0:
                self.fg, self.bg, self.bold, self.rev = 7, 0, False, False
            elif a == 1:
                self.bold = True
            elif a in (2, 22):
                self.bold = False
            elif a == 7:
                self.rev = True
            elif a == 27:
                self.rev = False
            elif 30 <= a <= 37:
                self.fg = a - 30
            elif a == 39:
                self.fg = 7
            elif 40 <= a <= 47:
                self.bg = a - 40
            elif a == 49:
                self.bg = 0
            elif 90 <= a <= 97:
                self.fg = a - 90 + 8
            elif 100 <= a <= 107:
                self.bg = a - 100 + 8            # (the wide screen shows them; 40 columns
                                                 # can't: a reversed character in that colour)
            elif a in (38, 48) and i + 1 < len(args):
                if args[i + 1] == 5 and i + 2 < len(args):
                    c = args[i + 2]
                    c = c if c < 16 else 7
                    if a == 38:
                        self.fg = c
                    else:
                        self.bg = c % 8
                    i += 2
                elif args[i + 1] == 2:
                    i += 4
            i += 1


# ---------------------------------------------------------------------------
# What the C64 sees: a 40 x rows window on the terminal
# ---------------------------------------------------------------------------
class View:
    """Turns the terminal into CELLS steps, sending only what changed since
    the last reply. Modes: "screen" (the door is 40 columns), "wrap" (the
    door writes 80 columns and long lines wrap: for doors that just print),
    "half" (an 80 x 25 screen, seen 40 columns at a time)."""

    def __init__(self, term: Terminal, cols=40, rows=22, half=False):
        self.term, self.cols, self.rows, self.half = term, cols, rows, half
        self.x0 = self.y0 = 0
        self.manual = False                      # F3 / F6 picked the window
        self.shadow = None                       # what the C64 has: [[(code, colour)]]
        self.back = 0                            # scrollback: lines back (0: live)

    def forget(self):
        self.shadow = None

    def follow(self):
        """Move the window to keep the cursor in sight (after a key)."""
        t = self.term
        if self.manual:
            return
        if self.half:
            self.x0 = 0 if t.x < self.cols else t.w - self.cols
        if t.y < self.y0:
            self.y0 = t.y
        elif t.y >= self.y0 + self.rows:
            self.y0 = t.y - self.rows + 1
        self.y0 = max(0, min(self.y0, t.h - self.rows))

    def flip_half(self):
        self.manual = True
        self.x0 = 0 if self.x0 else self.term.w - self.cols

    def flip_end(self):
        self.manual = True
        self.y0 = 0 if self.y0 else max(0, self.term.h - self.rows)

    def scroll_back(self, lines: int) -> bool:
        """Scrollback (F5): lines further back (negative: forward). False if
        there's nothing further that way."""
        most = len(self.term.history) + self.y0
        new = max(0, min(most, self.back + lines))
        if new == self.back:
            return False
        self.back = new
        return True

    def target(self):
        t = self.term
        out = []
        hist = list(t.history) if self.back else []
        top = len(hist) + self.y0 - self.back
        for r in range(self.rows):
            y = self.y0 + r
            row = t.cells[y] if y < t.h else []
            if self.back:
                i = top + r
                row = hist[i] if i < len(hist) else (t.cells[i - len(hist)]
                                                     if i - len(hist) < t.h else [])
            line = []
            for c in range(self.cols):
                x = self.x0 + c
                line.append(cell_for(*row[x]) if x < len(row) else (0x20, 1))
            out.append(line)
        cx, cy = t.x - self.x0, t.y - self.y0
        if t.cursor_on and not self.back and 0 <= cx < self.cols and 0 <= cy < self.rows:
            code, col = out[cy][cx]
            out[cy][cx] = (code ^ 0x80, col if code != 0x20 else 1)
        return out

    def steps(self, budget: int) -> tuple[list[tuple], bool]:
        """(steps, more): CELLS steps (x, y, colour, codes) within about
        budget bytes, and whether more is left for the next reply. A step
        ("clear",) first empties the screen (cheaper when most of it changed)."""
        want = self.target()
        blank = [[(0x20, 1)] * self.cols for _ in range(self.rows)]

        def same(have, line, i):
            return have[i] == line[i] or (have[i][0] == 0x20 and line[i][0] == 0x20)

        steps, used = [], 0
        if self.shadow is not None:
            changed = sum(not same(h, w, i) for h, w in zip(self.shadow, want)
                          for i in range(self.cols))
            filled = sum(c[0] != 0x20 for line in want for c in line)
        if self.shadow is None or (changed > self.rows * self.cols // 2
                                   and filled < changed // 2):
            steps.append(("clear",))
            used, self.shadow = 2, blank
        for y in range(self.rows):
            have, line = self.shadow[y], want[y]
            x = 0
            while x < self.cols:
                if same(have, line, x):
                    x += 1
                    continue
                col = line[x][1] if line[x][0] != 0x20 else None
                start, end, j = x, x + 1, x + 1
                while j < self.cols:
                    code, c = line[j]
                    if code != 0x20 and col is not None and c != col:
                        break                    # (one colour per step)
                    if not same(have, line, j):
                        end = j + 1
                    elif j - end >= 4:
                        break                    # (a long unchanged stretch: a new step)
                    if code != 0x20 and col is None:
                        col = c
                    j += 1
                codes = bytes(line[i][0] for i in range(start, end))
                cost = 5 + len(codes)
                if used + cost > budget:
                    return steps, True
                steps.append((start, y, 1 if col is None else col, codes))
                used += cost
                for i in range(start, end):
                    have[i] = line[i]
                x = end
        return steps, False


# ---------------------------------------------------------------------------
# The wide screen: 80 x 25 on the C64 (modules/wide80)
# ---------------------------------------------------------------------------
# Unicode -> the wide80 font's graphics (codes 0-31 and 127; 32-126 are ASCII)
WIDE_GRAPHICS = {}
for _code, _chars in enumerate([
        "─━═", "│┃║", "┌╔╓╒┏", "┐╗╖╕┓", "└╚╙╘┗", "┘╝╜╛┛", "├╠╟╞┣", "┤╣╢╡┫",
        "┬╦╤╥┳", "┴╩╧╨┻", "┼╬╪╫╋", "█", "▄", "▀", "▌", "▐", "░", "▒", "▓",
        "■▪", "•●·∙", "↑▲", "↓▼", "←◄", "→►", "♥", "♦", "♣", "♠", "£", "°", "✓√"]):
    for _ch in _chars:
        WIDE_GRAPHICS[_ch] = _code
WIDE_GRAPHICS["⌂"] = 127

CMD_END, CMD_SHOW, CMD_OFF, CMD_CLEAR, CMD_RUN, CMD_CURSOR, CMD_LINE, CMD_FILL = range(8)
WIDE_DATA = 1096                 # the module's data area (bytes)


def wide_code(ch: str) -> int:
    if ch in WIDE_GRAPHICS:
        return WIDE_GRAPHICS[ch]
    c = ord(ch.translate(ACCENTS)[:1] or " ")
    return c if 32 <= c <= 126 else (32 if c < 32 else 63)


def wide_pair(a, b) -> tuple[int, int, int]:
    """Two terminal cells sharing one 8x8 colour cell -> (code a, code b,
    colour byte: pixels << 4 | background). A space has no pixels, so the
    other character's colour wins; two characters that disagree: the left."""
    out = []
    for ch, fg, bg, rev in (a, b):
        if rev:
            fg, bg = bg, fg
        out.append((wide_code(ch), fg, bg))
    (ca, fa, ba), (cb, fb, bb) = out
    if ca == 32 and cb != 32:
        fg, bg = fb, bb
    elif cb == 32 and ca != 32:
        fg, bg = fa, ba
    else:
        fg, bg = fa, ba if ba or ca != 32 else bb
    return ca, cb, ANSI_TO_C64[fg] << 4 | ANSI_TO_C64[bg]


class WideView:
    """The terminal (80 x 25) as wide80 commands, only what changed."""

    def __init__(self, term: Terminal):
        self.term = term
        self.shadow = None                       # [[(code a, code b, colour)] x 40] x 25
        self.cursor = None
        self.base = None                         # history length when scrollback started

    def forget(self):
        self.shadow = None
        self.cursor = None

    def target(self):
        t = self.term
        blank = (" ", 7, 0, False)
        rows = []
        for y in range(25):
            row = t.cells[y] if y < t.h else []
            rows.append([wide_pair(row[2 * p] if 2 * p < len(row) else blank,
                                   row[2 * p + 1] if 2 * p + 1 < len(row) else blank)
                         for p in range(40)])
        return rows

    def block(self, budget: int = WIDE_DATA - 8, show: bool = False) -> tuple[bytes, bool]:
        """(commands, more): one data block for the module, within budget
        bytes; more = there's still something to send next time. show: start
        with SHOW (the module redraws from its own copy first)."""
        want = self.target()
        out = bytearray([CMD_SHOW]) if show else bytearray()
        if self.shadow is None:
            colours = collections.Counter(p[2] for r in want for p in r)
            col = colours.most_common(1)[0][0]
            out += bytes([CMD_CLEAR, col])
            self.shadow = [[(32, 32, col)] * 40 for _ in range(25)]
        more = False
        for y in range(25):
            have, line = self.shadow[y], want[y]
            p = 0
            while p < 40:
                if have[p] == line[p]:
                    p += 1
                    continue
                q = p + 1                        # the changed stretch (gaps of 1-2 pairs join)
                last = p
                while q < 40 and q - last <= 2:
                    if have[q] != line[q]:
                        last = q
                    q += 1
                pairs = line[p:last + 1]
                same = len(set(pairs)) == 1 and pairs[0][0] == pairs[0][1]
                if same and len(pairs) >= 4:
                    cmd = bytes([CMD_FILL, y, 2 * p, 2 * len(pairs), pairs[0][0], pairs[0][2]])
                else:
                    cmd = bytes([CMD_RUN, y, 2 * p, 2 * len(pairs)]) + \
                        bytes(c for a, b, _ in pairs for c in (a, b)) + bytes(c for *_, c in pairs)
                if len(out) + len(cmd) + 4 > budget:
                    more = True
                    break
                out += cmd
                have[p:last + 1] = pairs
                p = last + 1
            if more:
                break
        t = self.term
        cur = (t.x, t.y) if t.cursor_on else (255, 0)
        if cur != self.cursor and not more:
            out += bytes([CMD_CURSOR, *cur])
            self.cursor = cur
        out.append(CMD_END)
        return bytes(out), more

    def line(self, k: int, row: int) -> bytes | None:
        """History line k (1 = the newest when scrollback started) for the
        top (0) or bottom (24) row, as a LINE command; None if there's none."""
        hist = self.term.history
        if k == 1 and row == 0 or self.base is None:
            self.base = len(hist)                # (each scrollback starts here)
        i = self.base - k
        if not 0 <= i < len(hist):
            return None
        cells = list(hist[i])[:80]
        cells += [(" ", 7, 0, False)] * (80 - len(cells))
        pairs = [wide_pair(cells[2 * p], cells[2 * p + 1]) for p in range(40)]
        return bytes([CMD_LINE, row]) + bytes(c for a, b, _ in pairs for c in (a, b)) + \
            bytes(c for *_, c in pairs) + bytes([CMD_END])


# ---------------------------------------------------------------------------
# The VIC-20: 22 columns, the door's lines reflowed (modules/vicdoor)
# ---------------------------------------------------------------------------
ANSI_TO_VIC = [0, 2, 5, 7, 6, 4, 3, 1, 1, 2, 5, 7, 6, 4, 3, 1]   # (the VIC-20 has 8)
BLANK = (" ", 7, 0, False)
FRAME_SIDES = set("│║┃")                    # dropped at the ends of a line
FRAME_ONLY = set("─━═┌┐└┘├┤┬┴┼╔╗╚╝╠╣╦╩╬╒╕╘╛╓╖╙╜╞╡╤╧╪╟╢╥╨╫┏┓┗┛┣┫┳┻╋│║┃ ")


class VicView:
    """The door's screen for the VIC-20: each line word-wrapped to 22
    columns ("reflowed"), the bottom rows shown, so the cursor (where you
    type) is in view. Text adventures and doors that print read like a
    book; full-screen layouts get wrapped. With modules/vicdoor it sends
    only what changed (and scrolls); without, text() is the page text."""

    def __init__(self, term: Terminal, width: int = 22, rows: int = 19):
        self.term, self.w, self.rows = term, width, rows
        self.shadow = None                       # [[(code, colour)] x w] x rows
        self.cursor = None
        self.status = None
        self.back = 0                            # scrollback: lines back

    def forget(self):
        self.shadow = self.cursor = self.status = None

    def reflow(self, rows, cursor=None):
        """[[cell]] wrapped lines, and the cursor's (x, line) or None."""
        w, out, cur = self.w, [], None
        blank_before = False
        for r, row in enumerate(rows):
            cx = cursor[0] if cursor and cursor[1] == r else None
            # tidy for 22 columns: frame sides and leading spaces go, a row of
            # just lines is a blank line, blank lines don't repeat
            if all(c[0] in FRAME_ONLY and not c[2] % 8 for c in row) and cx is None:
                if blank_before or not out:
                    continue
                out.append([])
                blank_before = True
                continue
            s0 = 0
            while s0 < len(row) and (row[s0][0] in FRAME_SIDES or row[s0][0] == " ") \
                    and not row[s0][2] % 8 and (cx is None or s0 < cx):
                s0 += 1
            row = row[s0:]
            if cx is not None:
                cx -= s0
            n = len(row)
            while n and (row[n - 1][0] == " " or row[n - 1][0] in FRAME_SIDES) \
                    and not row[n - 1][2] % 8:
                n -= 1
            if cx is not None:
                n = max(n, min(len(row), cx))
            blank_before = n == 0
            segs, a = [], 0
            while a < n:
                if n - a <= w:
                    segs.append((a, n))
                    break
                cut = next((i for i in range(a + w, a, -1) if row[i][0] == " "), None)
                if cut is None:
                    segs.append((a, a + w))
                    a += w
                else:
                    segs.append((a, cut))
                    a = cut
                    while a < n and row[a][0] == " ":
                        a += 1
            if not segs:
                segs = [(0, 0)]
            first = len(out)
            out += [list(row[a:b]) for a, b in segs]
            if cx is not None:
                k = max(i for i, (a, b) in enumerate(segs) if a <= cx or i == 0)
                x = cx - segs[k][0]
                if x >= w:                       # (just past the end: the next line)
                    out.append([])
                    cur = (0, len(out) - 1)
                else:
                    cur = (max(0, x), first + k)
        return out, cur

    def lines(self):
        """All the lines to show: (history, if scrolled back, and) the screen
        down to the cursor or the last line with something on it."""
        t = self.term
        last = max([t.y] + [i for i, r in enumerate(t.cells)
                            if any(c[0] not in FRAME_ONLY for c in r)])
        live, cur = self.reflow(t.cells[:last + 1], (t.x, t.y) if t.cursor_on else None)
        if not self.back:
            return live, cur
        hist, _ = self.reflow(list(t.history))
        return hist + live, None

    def window(self):
        """The rows shown ([[cell]], exactly self.rows) and the cursor: the
        bottom lines, or (a full-screen door with more below the cursor)
        the cursor's line a quarter up from the bottom."""
        lines, cur = self.lines()
        end = max(0, len(lines) - self.back)
        if cur and not self.back:
            end = min(end, max(cur[1] + 1 + self.rows // 4, self.rows))
        top = max(0, end - self.rows)
        shown = lines[top:end]
        if cur:
            cur = (cur[0], cur[1] - top) if top <= cur[1] < end else None
        shown += [[]] * (self.rows - len(shown))
        return [r + [BLANK] * (self.w - len(r)) for r in shown], cur

    def scroll_back(self, lines: int) -> bool:
        lines_all = len(self.reflow(list(self.term.history))[0]) + self.rows
        new = max(0, min(lines_all, self.back + lines))
        changed, self.back = new != self.back, new
        return changed

    @staticmethod
    def vic_cell(cell):
        ch, fg, bg, rev = cell
        if rev:
            fg, bg = bg, fg
        code = screen_code(ch)
        if bg % 8:
            return (0xA0 if code == 0x20 else code ^ 0x80), ANSI_TO_VIC[bg]
        return code, ANSI_TO_VIC[fg]

    def text(self) -> str:
        """The window as plain text (no module: the page text)."""
        rows, _ = self.window()
        return "\n".join("".join(c[0] for c in r).rstrip() for r in rows)

    def block(self, status: str, budget: int = 270, show: bool = False) -> tuple[bytes, bool]:
        """(commands, more) for vicdoor: what changed, within budget bytes.
        The status line is the row under the window."""
        rows, cur = self.window()
        want = [[self.vic_cell(c) for c in r] for r in rows]
        blank = [(0x20, 1)] * self.w
        out = bytearray([1, self.rows + 1]) if show else bytearray()
        if self.shadow is None:
            out += bytes([3, 1])
            self.shadow = [list(blank) for _ in range(self.rows)]
            self.status = None
        n = self.rows
        for k in range(1, n):                    # text that scrolled up: scroll it there
            if want[:n - k] == self.shadow[k:] and any(c[0] != 0x20 for r in want[:n - k] for c in r):
                if k * 4 < sum(r != s for r, s in zip(want, self.shadow)) * 6:
                    out += bytes([6, 0, 0, n - 1]) * k
                    self.shadow = self.shadow[k:] + [list(blank) for _ in range(k)]
                break
        more = False
        for y in range(n):
            have, line = self.shadow[y], want[y]
            x = 0
            while x < self.w:
                if have[x] == line[x] or (have[x][0] == 0x20 and line[x][0] == 0x20):
                    x += 1
                    continue
                col, a = line[x][1], x
                b, j = x + 1, x + 1
                while j < self.w and (line[j][1] == col or line[j][0] == 0x20):
                    if have[j] != line[j] and not (have[j][0] == 0x20 and line[j][0] == 0x20):
                        b = j + 1
                    elif j - b >= 3:
                        break
                    j += 1
                cmd = bytes([4, y, a, b - a, col]) + bytes(c[0] for c in line[a:b])
                if len(out) + len(cmd) + 8 > budget:
                    more = True
                    break
                out += cmd
                have[a:b] = line[a:b]
                x = b
            if more:
                break
        status = status[:self.w].ljust(self.w)
        if not more and status != self.status and len(out) + self.w + 10 <= budget:
            out += bytes([4, n, 0, self.w, 3]) + bytes(screen_code(c) for c in status)
            self.status = status
        c = (cur[0], cur[1]) if cur else (255, 0)
        if not more and c != self.cursor:
            out += bytes([5, *c])
            self.cursor = c
        out.append(0)
        return bytes(out), more or status != self.status


# ---------------------------------------------------------------------------
# Nodes: one per door running anywhere on the site
# ---------------------------------------------------------------------------
_node_lock = threading.Lock()
_nodes = {}                     # node number -> (door shortname, user)


def take_node(limit: int, door: str, user: str, per_door: int = 0) -> int | None:
    """The lowest free node number (1..limit), or None if all are busy, or if
    per_door people are already in this door."""
    with _node_lock:
        if per_door and sum(1 for d, _ in _nodes.values() if d == door) >= per_door:
            return None
        for n in range(1, limit + 1):
            if n not in _nodes:
                _nodes[n] = (door, user)
                return n
    return None


def free_node(n: int | None):
    with _node_lock:
        _nodes.pop(n, None)


def players(door: str) -> list[str]:
    with _node_lock:
        return [u for d, u in _nodes.values() if d == door]


def door_of(user: str) -> str | None:
    """The shortname of the door user is in, or None (who's online)."""
    with _node_lock:
        return next((d for d, u in _nodes.values() if u.lower() == (user or "").lower()), None)


def busy_nodes() -> int:
    with _node_lock:
        return len(_nodes)


# ---------------------------------------------------------------------------
# Dropfiles
# ---------------------------------------------------------------------------
def write_dropfiles(folder: Path, node: int, user: str, user_id: int, level: int,
                    minutes: int, rows: int, baud: int, com: int,
                    location: str = "", dos: bool = False):
    """DOOR.SYS (the common 52-line one) and DORINFO1.DEF in folder."""
    folder.mkdir(parents=True, exist_ok=True)
    first, _, last = user.partition(" ")
    nl = "\r\n" if dos else "\n"
    today = time.strftime("%m/%d/%y")
    door_sys = [
        f"COM{com}:", str(baud), "8", str(node), str(baud), "Y", "Y", "Y", "Y",
        user, location or "SimpleNet", "000-000-0000", "000-000-0000", "",
        str(level), "1", today, str(minutes * 60), str(minutes), "GR", str(rows), "N",
        "", "", "01/01/99", str(user_id), "Z", "0", "0", "0", "999999", today,
        "", "", "", "", "Y", "N", "Y", "7", "0", "", today, "", "", "", "", "", "",
        "", user, "", "",
    ][:52]
    door_sys += [""] * (52 - len(door_sys))
    dorinfo = ["SimpleNet", "Sysop", "", f"COM{com}", f"{baud} BAUD,N,8,1", "0",
               first.upper() if dos else first, (last or "").upper() if dos else last,
               location or "SimpleNet", "1", str(level), str(minutes), "-1"]
    (folder / "DOOR.SYS").write_text(nl.join(door_sys) + nl, encoding="latin-1",
                                     errors="replace")
    (folder / "DORINFO1.DEF").write_text(nl.join(dorinfo) + nl, encoding="latin-1",
                                         errors="replace")


# ---------------------------------------------------------------------------
# A running door
# ---------------------------------------------------------------------------
KEYS = {"return": b"\r", "space": b" ", "up": b"\x1b[A", "down": b"\x1b[B",
        "right": b"\x1b[C", "left": b"\x1b[D", "home": b"\x1b[H", "stop": b"\x1b",
        "key64": b"@", "key91": b"[", "key92": b"\\", "key93": b"]", "key94": b"^",
        "key141": b"\r", "key160": b" "}


def key_bytes(name: str, backspace: bytes = b"\x7f") -> bytes:
    """A key name from the C64 (apps.key_name) -> bytes for the door."""
    if name == "del":
        return backspace
    if name in KEYS:
        return KEYS[name]
    if len(name) == 1:
        return name.encode("ascii", "ignore")
    m = re.fullmatch(r"key(\d+)", name)
    if m and int(m.group(1)) < 32:
        return bytes([int(m.group(1))])          # CTRL + letter
    return b""


SAFE_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "USER", "LOGNAME")


class Door:
    """One door program in a pseudo-terminal, with its Terminal."""

    def __init__(self, command: list[str], folder: Path, cols: int, rows: int,
                 encoding: str = "utf-8", env: dict | None = None, wrap_cols: int = 0,
                 on_output=None, log=print, max_rate: int = 20000):
        self.command, self.folder = command, folder
        self.term = Terminal(cols, rows)
        self.size = (wrap_cols or cols, rows)    # what the door is told
        self.encoding = encoding
        self.env = env or {}
        self.on_output, self.log = on_output, log
        self.max_rate = max_rate                 # bytes per second the door may write
        self.lock = threading.Lock()
        self.proc = None
        self.master = None
        self.last_output = 0.0
        self.alive = False
        self.exit_code = None
        self._decoder = codecs.getincrementaldecoder(encoding)("replace")

    def start(self):
        import subprocess
        if not HAVE_PTY:
            raise OSError("doors need a Linux server (no pseudo-terminals here)")
        master, slave = pty.openpty()
        cols, rows = self.size
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
        env.update({"TERM": "ansi", "COLUMNS": str(cols), "LINES": str(rows),
                    "HOME": os.environ.get("HOME") or str(self.folder)})
        env.update({k: str(v) for k, v in self.env.items()})

        def child_setup():                       # (in the child, before the door starts)
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        try:
            self.proc = subprocess.Popen(
                self.command, cwd=self.folder, env=env, stdin=slave, stdout=slave,
                stderr=slave, start_new_session=True, preexec_fn=child_setup, close_fds=True)
        finally:
            os.close(slave)
        self.master = master
        self.alive = True
        threading.Thread(target=self._reader, daemon=True, name="door-reader").start()

    def _reader(self):
        window, count = time.monotonic(), 0
        while True:
            try:
                data = os.read(self.master, 4096)
            except OSError:
                data = b""
            if not data:
                break
            count += len(data)
            now = time.monotonic()
            if now - window >= 1:
                window, count = now, len(data)
            elif count > self.max_rate:          # (a runaway door: slow it down)
                time.sleep(1 - (now - window))
            text = self._decoder.decode(data)
            with self.lock:
                self.term.feed(text)
                answers, self.term.answers = bytes(self.term.answers), bytearray()
                self.last_output = time.monotonic()
            if answers:
                self.write(answers)
            if self.on_output:
                self.on_output()
        self.alive = False
        try:
            self.exit_code = self.proc.wait(timeout=5)
        except Exception:
            pass
        if self.on_output:
            self.on_output()

    def write(self, data: bytes):
        if self.master is None or not self.alive:
            return
        try:
            os.write(self.master, data)
        except OSError:
            pass

    def settle(self, quiet=0.08, most=0.8, since=None):
        """Wait until the door has been quiet for a moment (after a key, so
        its answer goes out in the same reply)."""
        start = time.monotonic()
        since = start if since is None else since
        while time.monotonic() - start < most and self.alive:
            last = self.last_output
            if last > since and time.monotonic() - last >= quiet:
                return
            if last <= since and time.monotonic() - start >= quiet * 3:
                return                           # (no answer at all)
            time.sleep(0.02)

    def stop(self):
        """End the door and everything it started."""
        proc, self.alive = self.proc, False
        if proc and proc.poll() is None:
            for sig, wait in ((signal.SIGHUP, 1.0), (signal.SIGTERM, 1.5), (signal.SIGKILL, 1.0)):
                try:
                    os.killpg(proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    proc.wait(timeout=wait)
                    break
                except Exception:
                    continue
        if self.master is not None:
            try:
                os.close(self.master)
            except OSError:
                pass
            self.master = None


# ---------------------------------------------------------------------------
# The door list (config.toml [[door]] entries)
# ---------------------------------------------------------------------------
SMALL_WORDS = {"of", "the", "a", "an", "and", "in", "on", "at", "to", "for", "or", "de"}
LEADING = ("the ", "a ", "an ")


def derive_alpha(name: str) -> str:
    """The folder letters: the name's first two letters, after a leading
    'The', 'A' or 'An' ("The Pit" -> "Pi")."""
    n = name.strip()
    for w in LEADING:
        if n.lower().startswith(w) and len(n) > len(w):
            n = n[len(w):]
            break
    letters = "".join(ch for ch in n if ch.isalnum())[:2]
    return (letters[:1].upper() + letters[1:2].lower()) or "#"


def derive_short(name: str) -> str:
    """A short name for lists: the name if it's 8 letters or fewer, else the
    initials, small words in lower case ("Legend of the Red Dragon" -> LotRD)."""
    n = name.strip()
    if len(n) <= 8:
        return n
    words = re.findall(r"[A-Za-z0-9]+", n)
    out = "".join((w[0].lower() if w.lower() in SMALL_WORDS and i else w[0].upper())
                  if not w.isdigit() else w for i, w in enumerate(words))
    return out[:8] or n[:8]


def load_catalog(entries: list, log=print) -> list[dict]:
    """The [[door]] entries, checked, with alpha / shortname / genres filled
    in. Broken entries are left out (and logged)."""
    doors, shorts = [], set()
    for i, e in enumerate(entries or []):
        if not isinstance(e, dict) or not e.get("name") or not e.get("command"):
            log(f"doors: entry {i + 1} needs a name and a command: left out")
            continue
        d = dict(e)
        d["name"] = str(d["name"]).strip()
        cmd = d["command"]
        d["command"] = [str(c) for c in cmd] if isinstance(cmd, list) else str(cmd).split()
        auto = derive_alpha(d["name"])
        alpha = str(d.get("alpha") or auto)
        alpha = (alpha[:1].upper() + alpha[1:2].lower()) if alpha else auto
        if d.get("alpha") and alpha.lower() != auto.lower():
            log(f"doors: {d['name']!r} has alpha = {alpha!r} but its name starts "
                f"{auto!r}: check it")
        d["alpha"] = alpha
        g = d.get("genre") or "Unsorted"
        d["genres"] = [str(x).strip() for x in (g if isinstance(g, list) else [g])
                       if str(x).strip()] or ["Unsorted"]
        short = str(d.get("shortname") or derive_short(d["name"]))[:8]
        base, k = short, 2
        while short.lower() in shorts:
            if d.get("shortname"):
                log(f"doors: shortname {short!r} is used twice")
            short = f"{base[:6]}-{k}"
            k += 1
        shorts.add(short.lower())
        d["shortname"] = short
        d["type"] = str(d.get("type", "linux")).lower()
        d["mode"] = str(d.get("mode", "screen")).lower()
        if d["mode"] not in ("screen", "wrap", "half"):
            log(f"doors: {d['name']!r}: mode {d['mode']!r} unknown, using screen")
            d["mode"] = "screen"
        folder = Path(str(d.get("folder", ".")))
        d["folder"] = folder if folder.is_absolute() else BASE / folder
        d["console"] = bool(d.get("console", False))
        d["copy"] = bool(d.get("copy", False))
        dd = str(d.get("dos_dir") or re.sub(r"[^A-Za-z0-9]", "", d["shortname"])[:8] or "DOOR")
        d["dos_dir"] = dd.upper()
        doors.append(d)
    doors.sort(key=lambda d: (d["alpha"].lower(), d["name"].lower()))
    return doors


def search(doors: list[dict], text: str) -> list[dict]:
    """Doors whose name, shortname or a word of the name starts with text."""
    t = " ".join(text.lower().split())
    if not t:
        return []
    exact = [d for d in doors if t in (d["name"].lower(), d["shortname"].lower())]
    if exact:
        return exact
    out = []
    for d in doors:
        name = d["name"].lower()
        words = re.findall(r"[a-z0-9']+", name)
        if (name.startswith(t) or d["shortname"].lower().startswith(t)
                or any(" ".join(words[i:]).startswith(t) for i in range(len(words)))):
            out.append(d)
    return out
