"""Coloured and highlighted text for the SimpleNet server.

Text anywhere on a site (page text.txt, and whatever visitors type: posts,
mail, chat, notes, profiles) can carry codes that start with the pound key
(the C64's £ key; "\\" counts too, which is what the £ key sends). They copy
the C64 keyboard:

    £1 - £8     black, white, red, cyan, purple, green, blue, yellow
                (like CTRL+1 to CTRL+8)
    £! £" £# £$ £% £& £' £(
                orange, brown, light red, dark grey, grey, light green,
                light blue, light grey (shift+1 to 8, like C=+1 to C=+8)
    £)          back to the normal text colour (shift+9)
    £9 / £0     reverse on / off (like CTRL+9 RVS ON and CTRL+0 RVS OFF)
    ££          a £ sign

Codes only last to the end of the line they're on. Reverse always shows;
colours show when the visitor's C64 runs the colour module (site.toml
[text] color_module); otherwise the text is in the box's colour.

For apps:

    import simplenet_text as text
    text.plain(s)            the text without its codes (for logs, lengths)
    text.length(s)           how many characters it takes on screen
    text.fit(s, width)       cut to width characters on screen (codes kept)
    text.wrap(s, width)      lines of at most width characters; a line that
                             carries on keeps its colour and reverse
    text.petscii(s)          a line of PETSCII art: block characters (█ ▄ ▀ ▌
                             ▐ ▖ ▗ ▘ ▝ ░ ▓ ▁ ▔ ▏ ▕) and lines (─ │ ┌ ┐ └ ┘ ├ ┤
                             ┬ ┴ ┼) become the C64's, and its spaces stay put
                             (wrapping leaves the line alone). Works on the
                             VIC-20 too: it's ordinary text
    text.raw(code)           one character that is that screen code (0-255;
                             128 and up reversed)
"""
CODE_CHARS = "£\\"
COLOR_CODES = {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "6": 5, "7": 6, "8": 7,
               "!": 8, '"': 9, "#": 10, "$": 11, "%": 12, "&": 13, "'": 14, "(": 15}
RESET, RVS_ON, RVS_OFF = ")", "9", "0"
COLOR_CHAR = {v: k for k, v in COLOR_CODES.items()}
REVERSE = "\x12"             # (simplenet_apps.REVERSE: a whole line in reverse)


def has_codes(s: str) -> bool:
    return any(c in s for c in CODE_CHARS)


def decode(s: str) -> list:
    """[(char, colour or None, reverse)] for the characters that show."""
    out, col, rvs, i = [], None, False, 0
    while i < len(s):
        ch = s[i]
        if ch in CODE_CHARS and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt in COLOR_CODES:
                col = COLOR_CODES[nxt]
            elif nxt == RESET:
                col = None
            elif nxt == RVS_ON:
                rvs = True
            elif nxt == RVS_OFF:
                rvs = False
            elif nxt in CODE_CHARS:
                out.append(("£", col, rvs))
            else:                                    # not a code: both show
                out.append(("£", col, rvs))
                i += 1
                continue
            i += 2
            continue
        out.append(("£" if ch in CODE_CHARS else ch, col, rvs))
        i += 1
    return out


def encode(chars: list) -> str:
    """decode() back to text with codes (starting from no colour, no reverse)."""
    out, col, rvs = [], None, False
    for ch, c, r in chars:
        if c != col:
            out.append("£" + (RESET if c is None else COLOR_CHAR[c]))
            col = c
        if r != rvs:
            out.append("£" + (RVS_ON if r else RVS_OFF))
            rvs = r
        out.append("££" if ch == "£" else ch)
    return "".join(out)


def plain(s: str) -> str:
    return "".join(ch for ch, _, _ in decode(s)) if has_codes(s) else s


def length(s: str) -> int:
    return len(decode(s)) if has_codes(s) else len(s)


def fit(s: str, width: int) -> str:
    if not has_codes(s):
        return s[:width]
    return encode(decode(s)[:width])


def _wrap_chars(chars: list, width: int) -> list:
    """Word-wrap one line of decoded characters."""
    indent = 0
    while indent < len(chars) and chars[indent][0] == " " and not chars[indent][2]:
        indent += 1
    indent = min(indent, width // 2)
    lead = [(" ", None, False)] * indent
    rest = chars[indent:] if indent else chars
    lines, line = [], list(lead)
    for c in rest:
        line.append(c)
        if len(line) > width:
            space = max((i for i in range(indent + 1, len(line)) if line[i][0] == " "),
                        default=-1)
            if space > indent:
                lines.append(line[:space])
                tail = line[space + 1:]
            else:
                lines.append(line[:width])
                tail = line[width:]
            while tail and tail[0][0] == " " and not tail[0][2]:
                tail = tail[1:]
            line = list(lead) + tail
    lines.append(line)
    out = []
    for l in lines:
        while l and l[-1][0] == " " and not l[-1][2]:
            l = l[:-1]
        out.append(l)
    return out


def wrap(s: str, width: int) -> list:
    """Lines of at most width characters on screen (codes kept, each line
    complete in itself), one or more per line of s; empty lines stay."""
    out = []
    for raw in s.split("\n"):
        if not has_codes(raw):
            out += _plain_wrap(raw, width)
            continue
        chars = decode(raw.rstrip())
        if not chars:
            out.append("")
            continue
        out += [encode(l) for l in _wrap_chars(chars, width)] or [""]
    return out


def _plain_wrap(raw: str, width: int) -> list:
    chars = [(c, None, False) for c in raw.rstrip()]
    if not chars:
        return [""]
    return ["".join(c for c, _, _ in l) for l in _wrap_chars(chars, width)] or [""]


# ---------------------------------------------------------------------------
# For the server: one line of the text box
# ---------------------------------------------------------------------------
RAW = 0xE000                 # U+E000-U+E0FF: that screen code, as is (text.raw)
# Block and line characters -> screen codes that are the same in both C64
# character sets (and the VIC-20's); +128 = reversed
BLOCKS = {
    "█": 0xA0, "▄": 0x62, "▀": 0xE2, "▌": 0x61, "▐": 0xE1, "░": 0x66, "▒": 0x66, "▓": 0xE6,
    "▁": 0x64, "▔": 0x63, "▏": 0x65, "▕": 0x67, "▖": 0x7B, "▗": 0x6C, "▘": 0x7E, "▝": 0x7C,
    "▙": 0xFC, "▛": 0xEC, "▜": 0xFB, "▟": 0xFE,
    "─": 0x40, "│": 0x5D, "┌": 0x70, "┐": 0x6E, "└": 0x6D, "┘": 0x7D,
    "├": 0x6B, "┤": 0x73, "┬": 0x72, "┴": 0x71, "┼": 0x5B,
}


def raw(code: int) -> str:
    """One character that shows as this screen code (128-255: reversed)."""
    return chr(RAW + (int(code) & 255))


def petscii(s: str) -> str:
    """A line of block art as text that shows as drawn (see the top)."""
    return "".join(raw(BLOCKS[ch]) if ch in BLOCKS else raw(32) if ch == " " else ch
                   for ch in s)


def screen_code(ch: str) -> int:
    """ASCII -> C64 screen code (lower/upper case character set)."""
    c = ord(ch)
    if RAW <= c <= RAW + 255:                        # (text.raw / text.petscii)
        return c - RAW
    if "a" <= ch <= "z":
        return c - 96
    if "A" <= ch <= "Z":
        return c
    if ch == "@":
        return 0
    if 32 <= c <= 63:
        return c
    return {"[": 0x1B, "£": 0x1C, "]": 0x1D, "^": 0x1E, "_": 0x64}.get(ch, 0x3F)


def render(line: str, width: int) -> tuple:
    """(screen codes, colours) for a line padded to width; colours is a list
    of colour-or-None, or None if the line has no colours."""
    whole = line.startswith(REVERSE)
    if whole:
        line = line[1:]
    chars = decode(line)[:width] if has_codes(line) else [(c, None, False) for c in line[:width]]
    chars += [(" ", None, False)] * (width - len(chars))
    codes = bytes(screen_code(ch) | (0x80 if (r or whole) else 0) for ch, _, r in chars)
    cols = [c for _, c, _ in chars]
    return codes, (cols if any(c is not None for c in cols) else None)
