"""App pages for Baudway Station.

A page becomes an app with  type = "app"  in its page.toml and an app.py in its
folder. app.py defines any of these functions; each gets a context `ctx`:

    def enter(ctx):          the visitor opened the page
    def key(ctx, key):       a key press: "a".."z", "A".."Z", "1", "?", "f3", ...
    def line(ctx, text):     the visitor typed a line after ctx.ask(...)
    def cancel(ctx):         the visitor pressed RUN/STOP instead of typing
    def update(ctx):         this visitor was woken with wake() (see below):
                             refresh ctx.show(...) with whatever is new
    def menu(ctx):           the visitor pressed <- to bring back the hidden menu
                             (optional; without it update(ctx) is called)
    def leave(ctx):          the visitor went to another page or disconnected
    def pause(ctx):          (resumable games only) the visitor went to another
                             page; the game is kept, ctx.state and all
    def resume(ctx):         (resumable games only) the visitor came back: draw
                             everything again (without resume, enter is called)
    def module(ctx, text):   the page's module sent "MOD text" (see
                             station_modules.py); answer like a key press

Resumable games: set RESUME = True in app.py (or resume = true in page.toml).
Leave it off for games other people depend on (multiplayer): then leaving the
page calls leave(ctx) and the visitor's place can go to someone else.

What an app can do with ctx:
    ctx.show(text)           set the page text (word-wrapped like text.txt)
    ctx.ask(prompt, max_len, hidden=False, row=None)
                             ask for a line of typing (prompt shown above it,
                             at the bottom of the box; row=1: the prompt on
                             row 1 of the box, the field on row 2);
                             hidden=True shows * on the C64 and keeps the typing
                             out of the server log (passwords)
    ctx.play("name.sfx")     play a sound effect from the page folder or _shared
    ctx.db                   a MariaDB connection (PyMySQL), see database.toml
    ctx.state                a dict kept for this visitor while they use the app
    ctx.config               the app's config.toml as a dict (empty if none)
    ctx.wake()               tell this visitor's C64 there is news; it asks for
                             an update soon and update(ctx) is called. Call it
                             on OTHER visitors' contexts (keep them in a
                             module-level list, guarded by a threading.Lock),
                             e.g. to deliver a chat message. Safe to call often.
    ctx.width, ctx.height    size of the text area in characters (they change
                             when the page goes full screen or back)
    ctx.fullscreen(on)       hide (True) or show (False) the menu; the text box
                             becomes the page's [fullscreen_box]. The visitor's
                             <- key always brings the menu back.
    ctx.is_fullscreen        True in full-screen mode (menu hidden)
    ctx.game                 drawing, animation and sound for games: see the
                             Game class at the end of this file
    ctx.typing               True while an ask() is on the visitor's screen
    ctx.folder               the page folder (a pathlib.Path)
    ctx.machine              "pal" or "ntsc"
    ctx.log(text)            write to the server's log
    apps.key_lines(ctx, items)  key hints ["R reply", "B back"] as one row, or
                             several on a narrow screen (the VIC-20)
    ctx.module_send(offset, data)   bytes for the page's module, into its data
                             area at offset (sent with the reply; see
                             station_modules.py)
    ctx.load_module("x.prg", keep, about, away), ctx.unload_module()
                             send a module when the app wants it (not
                             page.toml's); see AppContext.load_module
    ctx.module_allowed       True / False: the visitor's answer to "Allow?";
                             None if not asked yet this visit
    ctx.modules_state        "on", "off", "unasked" or "none" (the web client)
    ctx.modules_off()        modules off for the rest of the visit
    ctx.modules_on()         the client asks "Allow?" again; the answer wakes
                             the app (see the Modules page, pages/47-modules)
    ctx.computer             "c64", or "vic20" for the VIC-20 client: a 22x23
                             screen, text only (ctx.game is None)
    ctx.web                  True for the web client (a browser): computer
                             is "c64" and it shows everything a C64 does,
                             but runs no modules. Instead it can:
    ctx.send_file(name, data)    save a file on the visitor's computer
                             (sent with the reply; the browser downloads it)
    ctx.ask_file(max_bytes)  have the browser offer its file picker (on the
                             visitor's next RETURN); the chosen file arrives
                             as file(ctx, name, data) (data None: it was too
                             big to send), and any other key reaches key()
    ctx.play_sample(path)    play a WAV file in the browser (web client)
    ctx.web_send(name, data, away)  data for one of the web client's own
                             stand-ins for a module (e.g. "wide80": the
                             Doors page's 80-column screen); away: data it
                             gets when the visitor leaves the page
    ctx.in_intro             True while the page is one of the intro's
                             screens: ctx.go_back() goes on to the next
                             (Q skips the rest; the server handles it)
    ctx.module_name          the file name of the module running on the
                             visitor's C64 ("boardedit.prg"), or None (none,
                             or the visitor said no)
    ctx.user                 the name the visitor logged in with, or None
                             (see station_users.py and pages/15-login)
    ctx.role                 their group: "guest", "user", "moderator" or "owner"
    ctx.can("chat.mute")     True if they have that permission (owners have
                             all; moderators those given to them). Declare
                             your app's own with a dict in app.py, so owners
                             can hand them out on the Admin page:
                                 PERMISSIONS = {"chat.mute": "Mute someone"}
                             (see station_admin.py)
    ctx.login(name, password)     log in: None if it worked, else a message
                             (wrong password, banned...)
    ctx.register(name, password)  new account (and logged in): None if it
                             worked, else a message (name taken, too short,
                             new accounts closed...)
    ctx.can_register()       None, or why no new account can be made from
                             this visitor's connection right now
    ctx.logout()
    ctx.show(apps.REVERSE + "text")   a line starting with REVERSE shows in
                             reverse, as a bar across the box (a cursor);
                             best on pages without a background
    apps.cursor_list(ctx, "name", [(value, text)], rows)  lines for a list
                             chosen with CRSR up/down and RETURN, in pages;
                             apps.cursor_key(ctx, "name", key) moves it and
                             returns the value chosen with RETURN
    ctx.go("35-games/10-blackjack")   after this handler, open that page (folder path
                             under pages/); ctx.go_back(): back to where F4
                             was pressed (the notices panel)
    ctx.came_from            on the notices panel: {"title", "app", "page"} of
                             the page F4 was pressed on, or None
    ctx.arrival              data from ctx.go(page, data) (e.g. a notice's
                             "go there"): which table to join, say; or None
    ctx.push_text(x, y, text, color)   change a few game-screen characters
                             right away, from any thread (countdowns)
    ctx.box(x, y, w, h)      full screen: move/resize the text box (ctx.box()
                             puts page.toml's back; ctx.box(hidden=True): no box)
    ctx.badge_at(x, y)       the notice badge somewhere else on this page
                             (ctx.badge_at(): back to its usual place)
    apps.RULE ("===")        a line of text that is just this becomes a line
                             across the box, joined to its frame (the first
                             two; any more are plain lines)

Notices (the badge, F4's panel): see station_notify.py. Sprite 7 and shape
slot 15 are kept for the badge (site.toml [notify]): games get sprites 0-6
and 7 shapes. A game that shows sprite 7 anyway just gets no badge.

Handlers run in a worker thread, so a slow database query doesn't hold up
other visitors. App code is trusted: it runs with the server's permissions.
"""
import importlib.util
import sys
import threading

import station_admin as admin
import station_users as users
import tomllib
import traceback
from pathlib import Path

DB_FILE = Path(__file__).resolve().parent / "database.toml"

_modules = {}                       # app.py path -> (mtime, module)

REVERSE = "\x12"     # ctx.show(): a line starting with this shows in reverse
RULE = "==="         # ctx.show(): a line that is just this is a line across the box


# ---------------------------------------------------------------------------
# Cursor lists: choose with CRSR up/down and RETURN, like the menu
# ---------------------------------------------------------------------------
PREV, NEXT = "\x00prev", "\x00next"
GAP = (None, "")     # a cursor_list item: an empty row the cursor skips (not numbered;
                     # (None, text) is a row of text the cursor skips, e.g. a bar)


def cursor_list(ctx, name: str, items: list, rows: int) -> list[str]:
    """Lines for a list chosen like the menu. items: [(value, text)].

    Full-screen mode (the cursor keys and RETURN come to the app): a bar
    moved with CRSR up/down, RETURN chooses. Menu mode (the menu has the
    cursor keys): numbered entries, 1-9 chooses. A list longer than rows (or
    9, numbered) is split into pages, with "Go back a page" at the top and
    "Go to next page" at the bottom (+ and - with numbers). The cursor and
    page are kept in ctx.state[name]; see cursor_key. An item apps.GAP (value
    None) is an empty row between groups: not numbered, the cursor skips it;
    (None, text) is a row of text the cursor skips the same way."""
    st = ctx.state.setdefault(name, {"page": 0, "cur": 0})
    numbered = not ctx.is_fullscreen
    rows = max(3, rows)
    room = min(rows, 9) if numbered else rows
    if len(items) <= room:
        per, pages = room, 1
    else:
        per = min(rows - 2, 9) if numbered else rows - 2
        pages = (len(items) + per - 1) // per
    page = min(st["page"], pages - 1)
    shown = list(items[page * per:(page + 1) * per])
    w = ctx.width
    if numbered:
        lines, numbers = (["- Go back a page"] if page else []), []
        for v, text in shown:
            if v is None:                            # (a gap or a text row: no number)
                lines.append(text[:w])
            else:
                numbers.append(v)
                lines.append(f"{len(numbers)} {text[1:] if text[:1] == ' ' else text}"[:w])
        if page < pages - 1:
            lines.append("+ Go to next page")
        st.update(page=page, numbers=numbers, pages=pages, numbered=True, values=[])
        return lines
    entries = ([(PREV, " Go back a page")] if page else []) + shown
    if page < pages - 1:
        entries.append((NEXT, " Go to next page"))
    cur = min(st["cur"], len(entries) - 1) if entries else 0
    values = [v for v, _ in entries]
    cur = _skip_gaps(values, cur, 1 if cur < len(values) - 1 else -1)
    st.update(page=page, cur=cur, values=values, pages=pages, numbered=False)
    return [(REVERSE if i == cur else "") + text[:w] for i, (_, text) in enumerate(entries)]


def _skip_gaps(values, i, step, stay=None):
    """i, or the next entry that isn't a gap going step (-1 or 1); if there
    is none that way, stay (or the nearest the other way)."""
    j = i
    while 0 <= j < len(values) and values[j] is None:
        j += step
    if 0 <= j < len(values):
        return j
    if stay is not None:
        return stay
    j = i
    while 0 <= j < len(values) and values[j] is None:
        j -= step
    return j if 0 <= j < len(values) else 0


def cursor_key(ctx, name: str, key: str):
    """Handle a key for cursor_list(name): moves the cursor (CRSR up/down,
    HOME) or turns pages, and returns the chosen value (RETURN, or 1-9 when
    numbered); None otherwise. Call cursor_list again to redraw."""
    st = ctx.state.get(name)
    if not st:
        return None
    if st.get("numbered"):
        numbers = st.get("numbers", [])
        if key.isdigit() and 1 <= int(key) <= len(numbers):
            return numbers[int(key) - 1]
        if key == "+" and st["page"] < st.get("pages", 1) - 1:
            st["page"] += 1
        elif key == "-" and st["page"] > 0:
            st["page"] -= 1
        return None
    values = st.get("values")
    if not values:
        return None
    cur = st["cur"]
    if key == "down":
        st["cur"] = _skip_gaps(values, min(cur + 1, len(values) - 1), 1, cur)
    elif key == "up":
        st["cur"] = _skip_gaps(values, max(cur - 1, 0), -1, cur)
    elif key == "home":
        st["cur"] = _skip_gaps(values, 0, 1)
    elif key == "return":
        v = values[cur]
        if v == PREV:
            st["page"], st["cur"] = max(0, st["page"] - 1), 10 ** 6   # (its bottom)
        elif v == NEXT:
            st["page"], st["cur"] = st["page"] + 1, 0
        else:
            return v
    return None


def cursor_keys(ctx) -> tuple:
    """The keys cursor_key wants right now (send these to it)."""
    return ("up", "down", "home", "return") if ctx.is_fullscreen else \
        ("1", "2", "3", "4", "5", "6", "7", "8", "9", "+", "-")


def key_lines(ctx, items, sep: str = "  ") -> list[str]:
    """Key hints for the bottom of a screen: ["R reply", "Q quote", "B back"]
    as one row ("R reply  Q quote  B back") where they fit, else over as many
    rows as they need (a narrow screen: the VIC-20's 20 columns), never
    splitting a hint. Empty items are left out."""
    w = max(1, ctx.width)
    items = [str(i) for i in items if i]
    for gap in (sep, " "):                           # (one row if it can be)
        if len(gap.join(items)) <= w:
            return [gap.join(items)] if items else []
    lines, cur = [], ""
    for item in items:
        if cur and len(cur) + len(sep) + len(item) <= w:
            cur += sep + item
        else:
            if cur:
                lines.append(cur)
            cur = item[:w]
    return lines + ([cur] if cur else [])


def cursor_hint(ctx) -> str:
    """"RETURN" or "1-9", for a screen's key hints."""
    return "RETURN" if ctx.is_fullscreen else "1-9"


def cursor_reset(ctx, name: str):
    """Start a cursor list at the top again (e.g. when its contents change)."""
    ctx.state.pop(name, None)


_load_lock = threading.Lock()


def load_app(folder: Path):
    """The page's app.py as a module, loaded again when the file changes. A
    changed one can take over from the version before it (the reload hook):
    the new one's reload(old) takes over its tables, rooms..., then the old
    one's retire() stops its threads. The server moves everyone using the old
    one over (see current()). If reload() fails, the old one carries on for
    those already using it, and the new one starts fresh."""
    path = folder / "app.py"
    if not path.is_file():
        raise FileNotFoundError(f"no app.py in {folder.name}")
    with _load_lock:
        mtime = path.stat().st_mtime
        cached = _modules.get(path)
        if cached and cached[0] == mtime:
            return cached[1]
        name = f"station_app_{folder.name.replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)      # edits to app.py are picked up here
        old = cached[1] if cached else None
        if old is not None and callable(getattr(module, "reload", None)):
            try:
                module.reload(old)
                module._sn_replaced = old    # (so sessions on the old one move over)
                if callable(getattr(old, "retire", None)):
                    old.retire()             # (only once the new one has taken over)
                print(f"[{folder.name}] app.py changed: the new one took over "
                      "(reload hook)")
            except Exception:
                print(f"[{folder.name}] app.py changed, but reload() failed (a fresh "
                      f"start instead):\n{traceback.format_exc()}")
        _modules[path] = (mtime, module)
        return module


def succeeds(new, old) -> bool:
    """Did new take over from old (reload hook), perhaps over several edits?"""
    m = getattr(new, "_sn_replaced", None)
    while m is not None:
        if m is old:
            return True
        m = getattr(m, "_sn_replaced", None)
    return False


def current(module, folder: Path):
    """The version of an app a session should use now: a newer app.py that
    took over from this one, else this one (as before: no reload hook, or
    the new file doesn't load)."""
    try:
        new = load_app(folder)
    except Exception:
        return module
    return new if new is not module and succeeds(new, module) else module


# PETSCII key codes -> names the app sees
KEY_NAMES = {0x85: "f1", 0x86: "f3", 0x87: "f5", 0x88: "f7",
             0x89: "f2", 0x8A: "f4", 0x8B: "f6", 0x8C: "f8",
             0x0D: "return", 0x14: "del", 0x03: "stop", 0x20: "space",
             0x11: "down", 0x91: "up", 0x1D: "right", 0x9D: "left", 0x13: "home"}


def key_name(code: int) -> str:
    if code in KEY_NAMES:
        return KEY_NAMES[code]
    if 0x41 <= code <= 0x5A:                 # unshifted letters (lower case on screen)
        return chr(code + 0x20)
    if 0xC1 <= code <= 0xDA:                 # shifted letters
        return chr(code - 0x80)
    if 0x21 <= code <= 0x3F:
        return chr(code)
    return f"key{code}"


class Database:
    """One connection per visitor, made the first time an app uses ctx.db."""

    def __init__(self):
        self.conn = None

    def get(self):
        if self.conn is not None:
            try:
                self.conn.ping(reconnect=True)
                return self.conn
            except Exception:
                self.conn = None
        try:
            import pymysql
        except ImportError:
            raise RuntimeError("PyMySQL is not installed "
                               "(sudo apt install python3-pymysql)") from None
        if not DB_FILE.is_file():
            raise RuntimeError(f"no {DB_FILE.name} next to the server script")
        with DB_FILE.open("rb") as f:
            cfg = tomllib.load(f).get("database", {})
        self.conn = pymysql.connect(
            host=cfg.get("host", "localhost"), port=int(cfg.get("port", 3306)),
            # (the "simplenet" defaults: older database.toml files that leave
            # the names out; database.toml.example names them "baudway")
            user=cfg.get("user", "simplenet"), password=cfg.get("password", ""),
            database=cfg.get("database", "simplenet"), charset="utf8mb4",
            autocommit=True)
        return self.conn

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None


class AppContext:
    def __init__(self, folder: Path, machine: str, database: Database, logger,
                 waker=None, width=36, height=13, full=None, is_full=None, game=None,
                 module_allowed=None, module_name=None, in_intro=None, user=None, set_user=None, role=None, ip=None,
                 came_from=None, pusher=None, set_box=None, computer="c64", background=None,
                 web=False, set_modules=None, modules_state=None, badge_at=None):
        self.folder = folder
        self.machine = machine
        self.width, self.height = width, height
        self.typing = False
        self._waker = waker
        self._full, self._is_full = full, is_full
        self.game = game         # a Game (see below), or None for the step 1 client
        self.state = {}
        self._database = database
        self._logger = logger
        self._module_allowed = module_allowed
        self._module_name = module_name
        self.computer = computer   # "c64" or "vic20" (22 columns, no graphics)
        self.web = bool(web)       # the web client (a browser): no modules
        self._in_intro = in_intro
        self._user, self._set_user = user, set_user
        self._role, self._ip = role, ip
        self._came_from = came_from
        self._pusher = pusher
        self._set_box = set_box
        self._background = background   # the session's background apps (keep_running)
        self._set_modules, self._modules_state = set_modules, modules_state
        self._badge_at = badge_at
        self.arrival = None      # ctx.go(page, data) from elsewhere: the data (see enter)
        self.nav_data = None
        try:
            with (folder / "config.toml").open("rb") as f:
                self.config = tomllib.load(f)
        except FileNotFoundError:
            self.config = {}
        self.text = ""           # current page text (kept between events)
        self.reset_event()

    def reset_event(self):
        self.question = None     # (prompt, max_len, hidden) from ask()
        self.sound = None        # sound file name from play()
        self.module_out = []     # (offset, bytes) from module_send()
        self.overlay_out = []    # file names from module_overlay()
        self.module_load = None  # load_module(): its settings; unload_module(): False
        self.transfer_start = None   # start_transfer(): a station_transfer.Transfer
        self.picture_req = None  # picture(): a file to show full-screen
        self.music_req = None    # music(): (path or None, song)
        self.nav = None          # go(): page path; go_back(): ""
        self.files_out = []      # send_file(): (name, bytes) for the web client
        self.file_ask = None     # ask_file(): the most bytes the web client may send
        self.sample_req = None   # play_sample(): a WAV file for the web client
        self.web_out = []        # web_send(): (name, data, away) for the web client

    # --- for apps ---
    def show(self, text: str):
        self.text = str(text)

    def ask(self, prompt: str, max_len: int = 38, hidden: bool = False, row: int | None = None,
            now: bool = False):
        """(now=True: also from update(ctx), which otherwise leaves out a
        question, so typing that's going on isn't started again.)"""
        self.question = (str(prompt), int(max_len), bool(hidden),
                         None if row is None else int(row), bool(now))

    def play(self, name: str):
        self.sound = str(name)

    def fullscreen(self, on: bool = True):
        if self._full is not None:
            self._full(bool(on))

    @property
    def is_fullscreen(self) -> bool:
        return bool(self._is_full and self._is_full())

    def wake(self):
        if self._waker is not None:
            self._waker()

    # --- moving the visitor (the notices panel uses these) ---
    def go(self, page: str, data=None):
        """After this handler, open another page: its folder path under pages/
        ("35-games/10-blackjack", "48-examples/50-more/20-tune"). data reaches that page's app as
        ctx.arrival when it starts (or resumes), e.g. which table to sit at."""
        self.nav = str(page).strip("/") or None
        self.nav_data = data

    def box(self, x=None, y=None, w=None, h=None, hidden=False, **style):
        """On a full-screen page, move or resize the text box (characters:
        x 0-39, y 0-24, w and h including the frame), e.g. a big box for a
        lobby and a small one under a game table. Also frame=, text=,
        style= colours/styles as in page.toml. ctx.box() with nothing puts
        back page.toml's box. ctx.width and ctx.height follow. On the
        VIC-20 (22x23) a box only applies with vic20=True (its coordinates
        are the VIC-20's); C64 boxes are left out there, and vic20 ones on
        the C64.
        hidden=True: no text box at all (a module draws the whole screen,
        like wide80): the client draws no box and no text, ctx.width and
        ctx.height are 0 and ctx.ask() is refused until a box comes back.
        (style = "hidden" in [fullscreen_box] does the same from page.toml.)"""
        if not self._set_box:
            return
        box = {k: v for k, v in (("x", x), ("y", y), ("w", w), ("h", h)) if v is not None}
        box.update(style)
        if hidden:
            box["style"] = "hidden"
        self._set_box(box or None)

    def badge_at(self, x: int | None = None, y: int | None = None):
        """Put the notice badge somewhere else on this page while the app
        has sprites where it would go (a lower sprite number is always drawn
        in front of the badge's sprite 7, which would hide it): pixels from
        the top left of the text screen, e.g. ctx.badge_at(296, 0) for the
        top right corner. ctx.badge_at() puts it back (site.toml or the
        page's [notify] x / y); leaving the page does too."""
        if self._badge_at:
            self._badge_at(None if x is None else (x, 0 if y is None else y))

    def push_text(self, x: int, y: int, text: str, color="white"):
        """Change a few characters of the game screen right now, without a
        reply or a redraw of the text: for things that tick, like a countdown.
        Safe from any thread (e.g. your own timer). Keep it small: the newest
        pushes win if several pile up."""
        if not self._pusher or not self.game:
            return
        codes = self.game._hooks["screen_codes"](str(text))[:40]
        if codes:
            self._pusher(self, bytes([2, x & 63, y & 31, len(codes), _color(color)]) + codes)

    # --- background apps (an app.py with tick(bg), see docs/apps.md) ---
    def keep_running(self, on: bool = True) -> str | None:
        """Keep this app running after the visitor leaves its page (on=False:
        stop). Its tick(bg) is then called every TICK seconds until they log
        out or hang up. None if that worked, else why not (not logged in,
        too many running, no tick)."""
        if self._background is None:
            return "Apps can't keep running here."
        return self._background.keep(self.folder, bool(on))

    @property
    def kept_running(self) -> bool:
        """Is this app kept running in the background?"""
        return bool(self._background and self._background.kept(self.folder))

    def running_apps(self) -> list:
        """[(page, title)] of the apps this visitor keeps running."""
        return self._background.running() if self._background else []

    def stop_running(self, page: str):
        """Stop one of them (the notices panel offers this)."""
        if self._background:
            self._background.stop(page)

    def go_back(self):
        """After this handler, go back to the page F4 was pressed on (the
        notices panel). Its app carries on where it was."""
        self.nav = ""

    @property
    def came_from(self):
        """On the notices panel: {"title", "app", "page"} of the page F4 was
        pressed on, or None (opened from the menu)."""
        return self._came_from() if self._came_from else None

    def module_overlay(self, name: str):
        """Swap code (or data) into the running module's memory: a .prg (page
        folder or pages/_shared) goes to its own load address, which must be
        inside the module's area or one of its parts'. The module's data hook
        hears about it after the reply (X/Y = the address). The module must
        not be running code there meanwhile: see docs/modules.md, Swapping
        code."""
        self.overlay_out.append(str(name))

    def module_send(self, offset: int, data: bytes):
        self.module_out.append((int(offset), bytes(data)))

    def load_module(self, name: str, keep: bool = True, about: str = "", away: bytes = b"",
                    parts=()):
        """Send a module now (a .prg in the page folder or pages/_shared),
        instead of one named in page.toml: e.g. only when the visitor asks
        for it. It starts after this reply (after "Allow?", the first time
        in a visit); data sent with the same reply is in place, but its data
        hook only hears about the next reply's: call ctx.wake() and send
        what it needs from update(ctx). keep: it stays loaded on the next
        pages while they leave its memory free (e.g. the notices panel);
        away: bytes written at the start of its data area on each of those
        pages (to switch itself off there). parts: more of it in other areas
        (plain .prg files, at most two). See ctx.module_name."""
        self.module_load = {"file": str(name), "keep": bool(keep), "about": str(about),
                            "away": bytes(away), "parts": [str(p) for p in parts]}

    def unload_module(self):
        self.module_load = False

    def picture(self, path):
        """Show a picture full-screen with this reply (a Koala file, or a
        PNG of 160x200 or 320x200, as for a picture page); any key comes
        back to the page. Not on the VIC-20."""
        self.picture_req = str(path)

    def music(self, path, song: int | None = None):
        """Play a .sid tune (a full path) from this reply on, or None to stop.
        It must fit the client's player ($1000-$2FFF; see the server's Tune).
        The next page puts its own music back."""
        self.music_req = (None if path is None else str(path), song)

    def send_file(self, name: str, data: bytes):
        """The web client only: the browser saves this file (ctx.web)."""
        self.files_out.append((str(name), bytes(data)))

    def ask_file(self, max_bytes: int):
        """The web client only: offer the browser's file picker; the file
        comes to the app's file(ctx, name, data) handler."""
        self.file_ask = int(max_bytes)

    def web_send(self, name: str, data: bytes, away: bytes | None = None):
        """The web client only: data for its built-in stand-in for a module
        ("wide80"); away is sent to it when the visitor leaves the page."""
        self.web_out.append((str(name), bytes(data), None if away is None else bytes(away)))

    def play_sample(self, path):
        """The web client only: play a WAV file (the browser plays it)."""
        self.sample_req = str(path)

    def start_transfer(self, t):
        """A file transfer (station_transfer): from this reply on, the
        session answers the module's frames until it reports the end."""
        self.transfer_start = t

    @property
    def module_allowed(self):
        return self._module_allowed() if self._module_allowed else None

    # --- modules on or off for the visit (the Modules page) ---
    @property
    def modules_state(self) -> str:
        """This visit's modules: "on" (the visitor said Y), "off" (N, or turned
        off), "unasked" (not asked yet), "none" (the web client: it runs none)."""
        return self._modules_state() if self._modules_state else "none"

    def modules_off(self) -> str | None:
        """Turn modules off for the rest of the visit: the running one is
        removed with this reply, and the client forgets the visitor's Y.
        None if done, else why not."""
        return self._set_modules(False) if self._set_modules else "No modules here."

    def modules_on(self) -> str | None:
        """Ask the client to put its own "Allow?" question again (with this
        reply): only the visitor's Y turns modules back on, and their answer
        wakes the app (update(ctx)). None if it will ask, else why not."""
        return self._set_modules(True) if self._set_modules else "No modules here."

    @property
    def in_intro(self) -> bool:
        """True while the page is shown as one of the intro's screens (site.toml
        [intro]): any key should go on (ctx.go_back()); Q skips the rest
        (the server does that)."""
        return bool(self._in_intro and self._in_intro())

    @property
    def module_name(self):
        """The file name of the module running on the visitor's C64 (they
        allowed it), e.g. "boardedit.prg", or None."""
        return self._module_name() if self._module_name else None

    # --- user names (station_users.py) ---
    @property
    def user(self):
        return self._user() if self._user else None

    @property
    def role(self):
        return self._role() if self._role else ("user" if self.user else "guest")

    def can(self, permission: str) -> bool:
        return admin.can(self.db, self.user, self.role, permission)

    def login(self, name: str, password: str):
        found, problem = users.verify(self.db, name, password)
        if found:
            acc = admin.account(self.db, found)
            ban = admin.active_ban(self.db, acc["id"]) if acc else None
            if ban:
                self.log(f"{found} tried to log in: banned")
                return admin.ban_message(ban)
            if self._set_user:
                self._set_user(found)
        return problem

    def can_register(self) -> str | None:
        """Why no new account can be made from here right now (None: it can)."""
        return admin.registration_problem(self.db, self._ip() if self._ip else "")

    def register(self, name: str, password: str):
        problem = admin.registration_problem(self.db, self._ip() if self._ip else "")
        if problem:
            return problem
        problem = users.register(self.db, name, password)
        if problem is None and self._set_user:
            self._set_user(name.strip())
        return problem

    def logout(self):
        if self._set_user:
            self._set_user(None)

    @property
    def db(self):
        return self._database.get()

    def log(self, text):
        self._logger(f"[{self.folder.name}] {text}")


class BackgroundContext:
    """What an app's tick(bg) gets while it runs in the background: the
    visitor is elsewhere (or on its page: bg.here), so there's nothing to
    draw. It can use the database, keep things in bg.state, and send notices
    (station_notify) - with page=bg.page they lead straight back."""

    def __init__(self, folder: Path, page: str, user: str, role, database: Database, logger,
                 here, stopper):
        self.folder = folder
        self.page = page             # its page key, for a notice's "go there"
        self.user = user             # the member it runs for
        self._role = role
        self.state = {}              # kept while it runs (gone at logout)
        self._database = database    # (shared by the background thread)
        self._logger = logger
        self._here = here
        self._stopper = stopper
        try:
            with (folder / "config.toml").open("rb") as f:
                self.config = tomllib.load(f)
        except FileNotFoundError:
            self.config = {}

    @property
    def role(self) -> str:
        return self._role()

    @property
    def here(self) -> bool:
        """True while the visitor is on the app's own page (its normal
        handlers are running too): skip notices then."""
        return bool(self._here())

    @property
    def db(self):
        return self._database.get()

    def log(self, text):
        self._logger(f"[{self.folder.name}, background] {text}")

    def stop(self):
        """Stop running in the background (after this tick)."""
        self._stopper()


def call(module, handler: str, ctx: AppContext, *args):
    """Run one handler; problems are logged and shown instead of crashing."""
    fn = getattr(module, handler, None)
    if fn is None:
        return
    try:
        fn(ctx, *args)
    except Exception as e:
        ctx.log(f"error in {handler}():\n{traceback.format_exc()}")
        ctx.show(f"Sorry, this page had a problem.\n\n{type(e).__name__}: {e}")
        ctx.question = None


# ---------------------------------------------------------------------------
# Games: ctx.game builds a script the C64 runs step by step (a 'G' message).
# ---------------------------------------------------------------------------
GAME_COLORS = {name: i for i, name in enumerate([
    "black", "white", "red", "cyan", "purple", "green", "blue", "yellow",
    "orange", "brown", "light_red", "dark_grey", "grey", "light_green",
    "light_blue", "light_grey"])}
SCRIPT_MAX = 1024              # the client's script buffer ($CC00-$CFFF)


def _color(c) -> int:
    if isinstance(c, int):
        return c & 15
    return GAME_COLORS[str(c).lower().replace(" ", "_")]


class Game:
    """Drawing, animation and sound for game pages. Everything you call is
    collected and sent with the reply; the C64 plays it in order.

    Coordinates: characters (x 0-39, y 0-24) for tiles and text, pixels
    (x 0-319, y 0-199) for sprites. Colours are names ("red") or 0-15.

        g = ctx.game
        g.clear()                                  # start an empty game screen
        g.multicolor("white", "black")             # optional: 4-colour tiles
        g.tile("heart", ["........", ".XX..XX.", ...])     # 8 rows of 8 ('X' = on)
        g.tile("card", ["1111", "1331", ...])      # multicolour: 8 rows of 4,
                                                   #   '.' background, '1' and '2'
                                                   #   the multicolor() colours,
                                                   #   '3' the cell's own colour
        g.put(5, 3, ["card", "heart"], "red")      # tiles in a row
        g.text(1, 0, "Dealer", "white")            # text (colours 0-7 on
                                                   #   multicolour pages)
        g.fill(0, 0, 40, 2, " ", "white")          # rectangle of a tile/char
        g.shape("chip", rows_or_png)               # sprite shape: 21 rows of 24
        g.sprite(0, "chip", 100, 50, "yellow")     #   (or 12 for multicolour)
        g.move(0, 200, 120, frames=20)             # glide there (C64 does it)
        g.wait(20)                                 # pause (1/60 s per frame)
        g.hide(0)
        g.sprite_colors("black", "white")          # shared multicolour sprite colours
                                                   #   (also turns all sprites off)
        g.sound("deal", "deal.sfx")                # into the C64's sound bank
        g.play("deal")

    Redefining a tile with g.tile(same name, new rows) changes every place it
    is shown at once: that is how animations like a card turning over work.
    """

    def __init__(self, hooks):
        self._hooks = hooks        # free_slots, screen_codes, sfx_bytes, find, has_background
        self.script = bytearray()
        self.cleared = False
        self.tiles = {}            # name -> (char, multicolour, bytes)
        self.slots = None          # free characters, worked out on first use
        self.shapes = {}           # name -> slot (8-15)
        self.sounds = {}           # name -> id (0-15)
        self.sprites = {}          # n -> [x 1/256 px (17 bit), y 1/256 px (16 bit)]
        self.used_layer = self.used_sprites = False
        self.stale = set()         # tiles/shapes/sounds the C64 may no longer have
        self.shape_data, self.sound_data = {}, {}

    def forget_screen(self):
        """The visitor was on other pages: the C64's game screen, tiles, sprite
        shapes and sound bank may have been replaced. Everything is sent again
        when next used."""
        self.cleared = False
        self.sprites.clear()
        self.stale = ({("tile", n) for n in self.tiles} | {("shape", n) for n in self.shapes}
                      | {("sound", n) for n in self.sounds})

    def tiles_again(self) -> bytes:
        """The definitions of every tile the C64 should still have: for a reply
        that also brings a background ('B' puts the font back first, which
        wipes the tiles; the script runs after it)."""
        out = bytearray()
        for name, (char, multi, data) in self.tiles.items():
            if ("tile", name) not in self.stale:
                out += bytes([4, char]) + data
        return bytes(out)

    # --- low level ---
    def _add(self, *parts):
        out = bytearray()
        for p in parts:
            out += p if isinstance(p, (bytes, bytearray)) else bytes([p & 255])
        if len(self.script) + len(out) + 1 > SCRIPT_MAX:
            raise ValueError("too much for one reply: spread the drawing over "
                             "several steps (the C64 takes 1 KB of script at a time)")
        self.script += out

    def take(self) -> bytes:
        self.cleared_now = False
        if not self.script:
            return b""
        out = bytes(self.script) + b"\0"           # END
        self.script = bytearray()
        return out

    def _ensure_layer(self):
        if not self.cleared and not self._hooks["has_background"]():
            self.clear()
        self.used_layer = True

    # --- screen ---
    def clear(self, color="white"):
        """Empty game screen (spaces); also redraws the text box and menu."""
        self._add(13, _color(color))
        self.cleared = self.used_layer = True
        self.cleared_now = True                    # (in this reply's script)

    def colors(self, border=None, background=None):
        self._add(14, _color(border if border is not None else "black"),
                  _color(background if background is not None else "black"))

    def multicolor(self, c1="white", c2="black"):
        """Multicolour tiles on (pass False to switch off). Cells drawn with a
        multicolour tile get 4 colours: background, c1, c2 and their own colour
        (0-7). Text and hires tiles stay sharp but must use colours 0-7."""
        if c1 is False:
            self._add(12, 0, 0, 0)
        else:
            self._add(12, 1, _color(c1), _color(c2))

    def tile(self, name: str, rows):
        """Define or redefine a tile. Returns its character number."""
        rows = list(rows)
        if len(rows) != 8:
            raise ValueError(f"tile {name!r}: needs 8 rows")
        width = len(rows[0])
        if width == 8:
            data = bytes(sum(0x80 >> i for i, ch in enumerate(r) if ch not in ". ")
                         for r in rows)
            multi = False
        elif width == 4:
            code = {".": 0, " ": 0, "0": 0, "1": 1, "2": 2, "3": 3}
            data = bytes(sum(code[ch] << (6 - 2 * i) for i, ch in enumerate(r)) for r in rows)
            multi = True
        else:
            raise ValueError(f"tile {name!r}: rows must be 8 characters (or 4 for multicolour)")
        if name in self.tiles:
            char, _, old = self.tiles[name]
            if old == data and ("tile", name) not in self.stale:
                return char
            self.stale.discard(("tile", name))
        else:
            if self.slots is None:
                self.slots = self._hooks["free_slots"]()
            if not self.slots:
                raise ValueError("no free characters left for more tiles")
            char = self.slots.pop(0)
        self.tiles[name] = (char, multi, data)
        self._add(4, char, data)
        return char

    def _codes(self, items):
        """[(code, multicolour)] for a list of tile names / strings."""
        out = []
        if isinstance(items, str):
            items = [items]
        for item in items:
            if item in self.tiles:
                char, multi, data = self.tiles[item]
                if ("tile", item) in self.stale:     # send it again first
                    self.stale.discard(("tile", item))
                    self._add(4, char, data)
                out.append((char, multi))
            else:
                out += [(c, False) for c in self._hooks["screen_codes"](str(item))]
        return out

    def put(self, x: int, y: int, items, color="white"):
        """Tiles (by name) and/or text in a row, starting at character x, y."""
        self._ensure_layer()
        col = _color(color)
        codes = self._codes(items)
        i = 0
        while i < len(codes):                      # one CELLS step per run of
            multi = codes[i][1]                    # the same kind (hires/multi)
            run = []
            while i < len(codes) and codes[i][1] == multi and len(run) < 40:
                run.append(codes[i][0])
                i += 1
            c = (col & 7) | 8 if multi else col
            self._add(2, x, y, len(run), c, bytes(run))
            x += len(run)

    text = put

    def put_codes(self, x: int, y: int, codes: bytes, color="white"):
        """Raw screen codes in a row (no tiles; 128-255 reversed): what the
        door page draws a terminal with."""
        codes = bytes(codes)[:40]
        if codes:
            self._add(2, x, y, len(codes), _color(color), codes)
            self.used_layer = True

    def room(self) -> int:
        """Bytes still free in this reply's script."""
        return SCRIPT_MAX - len(self.script) - 1

    def fill(self, x: int, y: int, w: int, h: int, item=" ", color="white"):
        self._ensure_layer()
        char, multi = self._codes([item])[0]
        col = _color(color)
        self._add(3, x, y, w, h, char, (col & 7) | 8 if multi else col)

    # --- sprites ---
    def shape(self, name: str, rows=None, png=None, multicolor=False,
              mc1="black", mc2="white", data=None):
        """Define a sprite shape from 21 rows of text ('X' on; multicolour: 12
        wide with '.123'), from a PNG (24x21, or 12x21 multicolour), or from
        the 63 bytes themselves (data)."""
        if data is not None:
            data = bytes(data)
            if len(data) != 63:
                raise ValueError(f"shape {name!r}: data must be 63 bytes")
        elif png is not None:
            import station_gfx as gfx
            _, data = gfx.build_sprite(self._hooks["find"](png), multicolor,
                                       _color(mc1), _color(mc2))
        else:
            rows = list(rows)
            if len(rows) != 21:
                raise ValueError(f"shape {name!r}: needs 21 rows")
            data = bytearray()
            for r in rows:
                if multicolor:
                    code = {".": 0, " ": 0, "0": 0, "1": 1, "2": 2, "3": 3}
                    v = 0
                    for ch in r[:12].ljust(12, "."):
                        v = v << 2 | code[ch]
                else:
                    v = 0
                    for ch in r[:24].ljust(24, "."):
                        v = v << 1 | (ch not in ". ")
                data += v.to_bytes(3, "big")
        if name not in self.shapes:
            if len(self.shapes) >= 7:                  # (slot 15: the notice badge)
                raise ValueError("at most 7 sprite shapes per game")
            self.shapes[name] = 8 + len(self.shapes)
        self.shape_data[name] = bytes(data)
        self.stale.discard(("shape", name))
        self._add(8, self.shapes[name], bytes(data))

    def sprite(self, n: int, shape: str, x: int, y: int, color="white",
               multicolor=False, wide=False, tall=False, behind=False):
        """Show sprite n (0-7) with a shape at pixel x, y (top left)."""
        if ("shape", shape) in self.stale:           # send the shape again first
            self.stale.discard(("shape", shape))
            self._add(8, self.shapes[shape], self.shape_data[shape])
        vx, vy = max(0, min(511, x + 24)), max(0, min(255, y + 50))
        flags = multicolor * 1 | wide * 2 | tall * 4 | behind * 8
        self._add(5, n, self.shapes[shape], vx & 255, vx >> 8, vy, _color(color), flags)
        self.sprites[n] = [vx * 256 + 0x80, vy * 256 + 0x80]
        self.used_sprites = True

    def move(self, n: int, x: int, y: int, frames: int = 20):
        """Glide sprite n to pixel x, y in about `frames` frames (1/60 s each)."""
        if n not in self.sprites:
            raise ValueError(f"sprite {n} is not shown yet")
        px, py = self.sprites[n]
        tx, ty = (x + 24) * 256 + 0x80, (y + 50) * 256 + 0x80
        ddx, ddy = tx - px, ty - py
        frames = max(1, int(frames), -(-abs(ddx) // 32767), -(-abs(ddy) // 32767))
        frames = min(frames, 255)
        dx, dy = round(ddx / frames), round(ddy / frames)
        self._add(7, n, dx & 255, (dx >> 8) & 255, dy & 255, (dy >> 8) & 255, frames)
        # where the C64 will end up (same arithmetic: 17-bit x, 16-bit y)
        self.sprites[n] = [(px + dx * frames) % (1 << 17), (py + dy * frames) % (1 << 16)]

    def hide(self, n: int):
        self._add(6, n)
        self.sprites.pop(n, None)

    def sprite_colors(self, c1="black", c2="white"):
        """The two colours all multicolour sprites share ('1' and '3' in a
        shape). This also turns every sprite off, so call it before showing them."""
        self._add(15, _color(c1), _color(c2))
        self.sprites.clear()
        self.used_sprites = True

    # --- sound ---
    def sound(self, name: str, sfx: str):
        """Put a .sfx file (page folder or _shared) into the C64's sound bank."""
        if name in self.sounds:
            return                                   # (re-sent by play() if needed)
        if not self.sounds:
            self._add(9)                           # empty the bank first
        if len(self.sounds) >= 16:
            raise ValueError("at most 16 sounds per game")
        data = self._hooks["sfx_bytes"](sfx)
        self.sounds[name] = len(self.sounds)
        self.sound_data[name] = data
        self._add(10, self.sounds[name], len(data), data)

    def play(self, name: str):
        if ("sound", name) in self.stale:            # the bank may be another
            self._add(9)                             # game's now: rebuild it
            for n, i in sorted(self.sounds.items(), key=lambda kv: kv[1]):
                self._add(10, i, len(self.sound_data[n]), self.sound_data[n])
                self.stale.discard(("sound", n))
        self._add(11, self.sounds[name])

    def wait(self, frames: int):
        frames = int(frames)
        while frames > 0:
            self._add(1, min(frames, 255))
            frames -= 255
