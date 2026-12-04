"""Notices for the SimpleNet server: "new mail", game invites, chat mentions,
notes between users and admin notices.

A notice goes to an account name. Everyone logged in with that name sees a
small badge in the top left corner of their screen for a few seconds (a
sprite: an icon for the kind of notice and how many are waiting) and hears a
short sound, one per kind. The notices themselves are read on the notices
panel (pages/12-notices): F4 on any page, or its menu entry. Choosing a
notice there can take the visitor to the page it is about.

From an app:

    import simplenet_notify as notify
    notify.send("bob", "invite", "alice invites you to Blackjack",
                sender=ctx.user, page="35-games/10-blackjack", expires=300)

    send(name, kind, text, sender=None, page=None, key=None, expires=None,
         sound=True, data=None)
        kind     "mail", "invite", "chat", "note", "admin", "friend", "board",
                 "poll" or "page"
                 (see KINDS)
        page     the page it is about, as its folder path under pages/
                 ("35-games/10-blackjack", "48-examples/50-more/20-tune"); the panel offers to go there
        key      a name for this notice: a new one with the same key replaces
                 it (e.g. "mail-unread"), and clear(name, key=...) removes it
        expires  seconds until it disappears by itself (None: the kind's default)
        data     anything the app wants back later (notice.data)
    pending(name)          the waiting notices, newest first
    clear(name, kind=None, key=None, page=None, id=None)
                           remove notices (all of them, or those that match)

An app's leave/enter can clear its own notices, e.g. the Mail page clears
the mail notices when it is opened. Apps can also add notices when someone
logs in, with a function in app.py:

    def notices_at_login(db, user_id, name):
        ...  # e.g. notify.send(name, "mail", "3 new letters", key="mail-unread")

Notices are kept in the server's memory, so a restart forgets them; things
that must last (letters) live in their app's tables and come back through
notices_at_login. Notes between users only go to people who are online.
"""
import itertools
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

BASE = Path(__file__).resolve().parent
PAGES_DIR = BASE / "pages"

# kind -> label, badge colour (C64 colour number), sound file (pages/_shared/sfx),
#         icon (10x8, X = a hole in the badge), default lifetime (s, None: until cleared)
KINDS = {
    "mail":   {"label": "Mail",   "color": 7,  "sound": "notice-mail.sfx",   "expires": None},
    "invite": {"label": "Invite", "color": 13, "sound": "notice-invite.sfx", "expires": 300},
    "chat":   {"label": "Chat",   "color": 14, "sound": "notice-chat.sfx",   "expires": 3600},
    "note":   {"label": "Note",   "color": 3,  "sound": "notice-chat.sfx",   "expires": 86400},
    "admin":  {"label": "Admin",  "color": 10, "sound": "notice-admin.sfx",  "expires": 86400},
    "friend": {"label": "Friend", "color": 4,  "sound": "notice-friend.sfx", "expires": 86400},
    "board":  {"label": "Board",  "color": 15, "sound": "notice-board.sfx",  "expires": 86400},
    "poll":   {"label": "Poll",   "color": 5,  "sound": "notice-board.sfx",  "expires": 86400},
    "page":   {"label": "Page",   "color": 7,  "sound": "notice-admin.sfx",  "expires": 3600},
    "files":  {"label": "Files",  "color": 13, "sound": "notice-board.sfx",  "expires": 86400},
    "pet":    {"label": "Pet",    "color": 8,  "sound": "notice-friend.sfx", "expires": 3600},
}
# The VIC-20's badge (it has no sprites): this letter, then the count
LETTERS = {"mail": "M", "invite": "I", "chat": "C", "note": "N", "admin": "A",
           "friend": "F", "board": "B", "poll": "V", "page": "!", "files": "U",
           "pet": "P"}


def letter(kind: str) -> str:
    return LETTERS.get(kind) or (KINDS.get(kind, {}).get("label") or "?")[:1].upper()


ICONS = {
    "pet": ["..XX..XX..",                # a paw print
            "..XX..XX..",
            "X........X",
            "XX......XX",
            "...XXXX...",
            "..XXXXXX..",
            "..XXXXXX..",
            "...XXXX..."],
    "files": ["XXXXXXXXX.",              # a floppy disk
              "XX.XXX.XXX",
              "XX.XXX.XXX",
              "XXXXXXXXXX",
              "XX......XX",
              "XX......XX",
              "XX......XX",
              "XXXXXXXXXX"],
    "mail": ["XXXXXXXXXX",
             "XX......XX",
             "X.X....X.X",
             "X..X..X..X",
             "X...XX...X",
             "X........X",
             "X........X",
             "XXXXXXXXXX"],
    "invite": ["XXXXXXXXXX",          # a die
               "X........X",
               "X.XX..XX.X",
               "X.XX..XX.X",
               "X........X",
               "X.XX..XX.X",
               "X.XX..XX.X",
               "XXXXXXXXXX"],
    "chat": [".XXXXXXXX.",            # a speech bubble
             "X........X",
             "X.XXXXXX.X",
             "X........X",
             "X.XXXX...X",
             ".XXXXXXXX.",
             "..XX......",
             ".X........"],
    "admin": ["....XX....",           # !
              "...XXXX...",
              "...XXXX...",
              "....XX....",
              "....XX....",
              "..........",
              "....XX....",
              "....XX...."],
}
ICONS["friend"] = ["...XXXX...",       # a person
                   "..XXXXXX..",
                   "..XXXXXX..",
                   "...XXXX...",
                   "..........",
                   ".XXXXXXXX.",
                   "XXXXXXXXXX",
                   "XXXXXXXXXX"]
ICONS["board"] = ["XXXXXXXXXX",        # a page of writing
                  "X........X",
                  "X.XXXXXX.X",
                  "X........X",
                  "X.XXXXXX.X",
                  "X........X",
                  "X.XXXX...X",
                  "XXXXXXXXXX"]
ICONS["poll"] = ["XXXXXXXXXX",         # a bar chart
                 "X........X",
                 "X......X.X",
                 "X...X..X.X",
                 "X...X..X.X",
                 "X.X.X..X.X",
                 "X.X.X..X.X",
                 "XXXXXXXXXX"]
ICONS["page"] = ["....XX....",         # a bell
                 "..XXXXXX..",
                 ".XXXXXXXX.",
                 ".XXXXXXXX.",
                 ".XXXXXXXX.",
                 "XXXXXXXXXX",
                 "..........",
                 "....XX...."]
ICONS["note"] = ICONS["chat"]
DIGITS = {                            # 3x5
    "0": ["XXX", "X.X", "X.X", "X.X", "XXX"], "1": [".X.", "XX.", ".X.", ".X.", "XXX"],
    "2": ["XXX", "..X", "XXX", "X..", "XXX"], "3": ["XXX", "..X", ".XX", "..X", "XXX"],
    "4": ["X.X", "X.X", "XXX", "..X", "..X"], "5": ["XXX", "X..", "XXX", "..X", "XXX"],
    "6": ["XXX", "X..", "XXX", "X.X", "XXX"], "7": ["XXX", "..X", ".X.", ".X.", ".X."],
    "8": ["XXX", "X.X", "XXX", "X.X", "XXX"], "9": ["XXX", "X.X", "XXX", "..X", "XXX"],
    "+": ["...", ".X.", "XXX", ".X.", "..."],
}
MAX_PER_USER = 30                     # the oldest go first

TABLE = """CREATE TABLE IF NOT EXISTS notice_settings (
    user_id INT PRIMARY KEY,
    sounds  BOOLEAN NOT NULL DEFAULT TRUE
) CHARACTER SET utf8mb4"""


@dataclass
class Notice:
    id: int
    kind: str
    text: str
    sender: str | None = None
    page: str | None = None
    key: str | None = None
    created: float = field(default_factory=time.time)
    expires: float | None = None      # time.time() when it goes away
    data: object = None

    @property
    def label(self) -> str:
        return KINDS.get(self.kind, {}).get("label", self.kind.capitalize())


_lock = threading.Lock()
_notices = {}                         # name (lower case) -> [Notice], oldest first
_ids = itertools.count(1)
_table_ready = False
_hooks = None                         # (time, [(folder, function)]) login hooks


# ---------------------------------------------------------------------------
# Notices
# ---------------------------------------------------------------------------
def _prune(items: list) -> list:
    now = time.time()
    return [n for n in items if n.expires is None or n.expires > now]


def send(name: str, kind: str, text: str, sender: str | None = None, page: str | None = None,
         key: str | None = None, expires: float | None = None, sound: bool = True,
         data=None) -> Notice | None:
    """Add a notice for an account name and show the badge to everyone logged
    in with it. Returns the notice (None if name is empty)."""
    if not name:
        return None
    if kind not in KINDS:
        raise ValueError(f"unknown notice kind {kind!r} (one of {', '.join(KINDS)})")
    life = KINDS[kind]["expires"] if expires is None else expires
    n = Notice(next(_ids), kind, " ".join(str(text).split())[:200], sender, page, key,
               expires=time.time() + life if life else None, data=data)
    with _lock:
        items = _prune(_notices.get(name.lower(), []))
        if key is not None:
            items = [x for x in items if x.key != key]
        items.append(n)
        _notices[name.lower()] = items[-MAX_PER_USER:]
    import simplenet_admin as admin
    for s in admin.sessions_of(name=name):
        s.notice_arrived(n, sound)
    return n


def pending(name: str | None) -> list:
    """The waiting notices for a name, newest first."""
    if not name:
        return []
    with _lock:
        items = _prune(_notices.get(name.lower(), []))
        _notices[name.lower()] = items
        return list(reversed(items))


def count(name: str | None) -> int:
    return len(pending(name))


def clear(name: str | None, kind: str | None = None, key: str | None = None,
          page: str | None = None, id: int | None = None) -> int:
    """Remove a name's notices that match everything given (no filter: all).
    Returns how many went."""
    if not name:
        return 0
    with _lock:
        items = _notices.get(name.lower(), [])
        keep = [n for n in items if not ((kind is None or n.kind == kind)
                                         and (key is None or n.key == key)
                                         and (page is None or n.page == page)
                                         and (id is None or n.id == id))]
        _notices[name.lower()] = keep
        return len(items) - len(keep)


def find(name: str | None, id: int) -> Notice | None:
    return next((n for n in pending(name) if n.id == id), None)


def age(n: Notice) -> str:
    """'now', '5m', '2h', '3d'."""
    s = int(time.time() - n.created)
    if s < 60:
        return "now"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


# ---------------------------------------------------------------------------
# Logging in: apps' notices_at_login(db, user_id, name) and on_login(db,
# user_id, name) (the same, for apps that just want to know: last callers)
# ---------------------------------------------------------------------------
def at_login(db, user_id: int, name: str, log=print):
    global _hooks
    import simplenet_apps as apps
    if _hooks is None or time.time() - _hooks[0] > 60:     # (re-scan now and then)
        found = []
        for app in sorted(PAGES_DIR.rglob("app.py")):
            if any(p.startswith(("_", ".")) for p in app.relative_to(PAGES_DIR).parts):
                continue
            try:
                module = apps.load_app(app.parent)
            except Exception:
                continue
            for hook in ("on_login", "notices_at_login"):
                fn = getattr(module, hook, None)
                if fn:
                    found.append((f"{app.parent.name}: {hook}", fn))
        _hooks = (time.time(), found)
    for folder, fn in _hooks[1]:
        try:
            fn(db, user_id, name)
        except Exception as e:
            log(f"[{folder}]: {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# Per-account settings
# ---------------------------------------------------------------------------
def _ready(db):
    global _table_ready
    if not _table_ready:
        with db.cursor() as cur:
            cur.execute(TABLE)
        _table_ready = True


def sounds_on(db, user_id: int | None) -> bool:
    if user_id is None:
        return True
    _ready(db)
    with db.cursor() as cur:
        cur.execute("SELECT sounds FROM notice_settings WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
    return bool(row[0]) if row else True


def set_sounds(db, user_id: int, on: bool):
    _ready(db)
    with db.cursor() as cur:
        cur.execute("REPLACE INTO notice_settings (user_id, sounds) VALUES (%s, %s)",
                    (user_id, bool(on)))


# ---------------------------------------------------------------------------
# The badge: one 24x21 sprite shape (shown double size)
# ---------------------------------------------------------------------------
def badge_shape(kind: str, n: int) -> bytes:
    """A 24x14 box in the kind's colour with the icon and the number (1-9,
    then 9+) cut out of it, so the screen behind shows through. 63 bytes."""
    rows = [[True] * 24 for _ in range(14)] + [[False] * 24 for _ in range(7)]
    for x, y in ((0, 0), (23, 0), (0, 13), (23, 13)):      # rounded corners
        rows[y][x] = False

    def cut(pattern, x0, y0):
        for dy, line in enumerate(pattern):
            for dx, ch in enumerate(line):
                if ch == "X":
                    rows[y0 + dy][x0 + dx] = False

    cut(ICONS.get(kind, ICONS["admin"]), 2, 3)
    if n > 9:
        cut(DIGITS["9"], 14, 4)
        cut(DIGITS["+"], 18, 4)
    else:
        cut(DIGITS[str(max(1, n))], 16, 4)
    out = bytearray()
    for r in rows:
        v = 0
        for on in r:
            v = v << 1 | on
        out += v.to_bytes(3, "big")
    return bytes(out)
