"""Last callers: who has logged in lately, newest first, like a BBS.

Each login is a call, numbered from the first one this server ever had
(calling back within merge_minutes isn't a new call). The list shows the
call number, the name, the "where you are" line from the caller's profile
(show_location) and when. Calls are kept in the MariaDB table `callers`
(the newest `keep`; the numbers carry on), made automatically.

on_login() below is called by the server when someone logs in (see
simplenet_notify.at_login): that's where calls are counted.

Keys: CRSR up/down (or + and -) scroll, <- the menu. As one of the intro's
screens (site.toml [intro] pages) any key goes on and Q skips to the menu.
"""
import threading
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import simplenet_apps as apps
import simplenet_social as social
import simplenet_text as rich

FOLDER = Path(__file__).parent

TABLE = """CREATE TABLE IF NOT EXISTS callers (
    id      INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    name    VARCHAR(16) NOT NULL,
    at      DATETIME NOT NULL,
    INDEX by_user (user_id, at)
) CHARACTER SET utf8mb4"""

_lock = threading.Lock()
_ready = False


def _setting(name, default):
    try:
        with (FOLDER / "config.toml").open("rb") as f:
            value = tomllib.load(f).get(name, default)
    except (OSError, tomllib.TOMLDecodeError):
        value = default
    return type(default)(value)


def _ensure(db):
    global _ready
    if _ready:
        return
    with _lock, db.cursor() as cur:
        cur.execute(TABLE)
        _ready = True


def _when(value):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return value


# ---------------------------------------------------------------------------
# Counting calls
# ---------------------------------------------------------------------------
def on_login(db, user_id, name):
    """The server: someone logged in. A call, unless they called within
    merge_minutes (then that call's time moves on instead)."""
    _ensure(db)
    now = datetime.now()
    with db.cursor() as cur:
        cur.execute("SELECT id, at FROM callers WHERE user_id = %s ORDER BY id DESC LIMIT 1",
                    (user_id,))
        last = cur.fetchone()
        gap = timedelta(minutes=_setting("merge_minutes", 10))
        if last and _when(last[1]) and now - _when(last[1]) < gap:
            cur.execute("UPDATE callers SET at = %s WHERE id = %s", (now, last[0]))
            return
        cur.execute("INSERT INTO callers (user_id, name, at) VALUES (%s, %s, %s)",
                    (user_id, name, now))
        keep = max(1, _setting("keep", 500))
        cur.execute("SELECT id FROM callers ORDER BY id DESC LIMIT 1 OFFSET %s", (keep - 1,))
        oldest = cur.fetchone()
        if oldest:
            cur.execute("DELETE FROM callers WHERE id < %s", (oldest[0],))


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"last callers database: {e}")
        return ctx.show("Last callers need the database.\n\n" + str(e)[:200])
    show(ctx)


def update(ctx):
    show(ctx)


def key(ctx, key):
    k = key.lower()
    if k in ("up", "-", "down", "+"):
        ctx.state["top"] = ctx.state.get("top", 0) + (-1 if k in ("up", "-") else 1)
        return show(ctx)                             # (show keeps it in range)
    if ctx.in_intro:                                 # any other key: the next screen
        return ctx.go_back()
    show(ctx)


def _keys(ctx, more) -> list:
    if ctx.in_intro:
        return apps.key_lines(ctx, (["CRSR scroll"] if more else [])
                              + ["Any key: next", "Q: skip" if more else "Q: skip to the menu"])
    return apps.key_lines(ctx, (["CRSR scroll"] if more else []) + ["<- menu"])


def _ago(at) -> str:
    """'22:40' today, 'yesterday', 'Sat' this week, else 'Nov 20'."""
    if not at:
        return ""
    now = datetime.now()
    if at.date() == now.date():
        return at.strftime("%H:%M")
    if at.date() == (now - timedelta(days=1)).date():
        return "yesterday"
    if now - at < timedelta(days=6):
        return at.strftime("%a %H:%M")
    return at.strftime("%b %d").replace(" 0", " ")


def _calls(ctx) -> list:
    with ctx.db.cursor() as cur:
        cur.execute("SELECT id, user_id, name, at FROM callers ORDER BY id DESC LIMIT %s",
                    (max(1, _setting("show", 50)),))
        return [{"n": r[0], "uid": r[1], "name": r[2], "at": _when(r[3])}
                for r in cur.fetchall()]


def show(ctx):
    w, h = ctx.width, ctx.height
    try:
        calls = _calls(ctx)
    except Exception as e:
        ctx.log(f"last callers: {type(e).__name__}: {e}")
        return ctx.show("Last callers need the database.\n\n" + str(e)[:200])
    where = {}
    if _setting("show_location", True):
        for c in calls:
            if c["name"] not in where:
                try:
                    where[c["name"]] = rich.plain(social.profile(ctx.db, c["name"])["location"])
                except Exception:
                    where[c["name"]] = ""
    total = calls[0]["n"] if calls else 0
    head = "LAST CALLERS"
    count = f"{total:,} calls"
    out = [head + " " * max(1, w - len(head) - len(count)) + count, ""]
    keys = _keys(ctx, len(calls) > h - 5)
    rows = h - 3 - len(keys)                         # title, line | calls | a row, keys
    lines = []
    num_w = len(f"#{total}")
    for c in calls:
        when = _ago(c["at"])
        loc_w = max(0, w - num_w - 1 - 12 - 1 - 9 - 1)
        line = f"{'#' + str(c['n']):<{num_w}} {c['name'][:12]:<12}"
        if loc_w:
            line += f" {where.get(c['name'], '')[:loc_w]:<{loc_w}}"
        line = line[:w - len(when) - 1]
        lines.append(line.ljust(w - len(when)) + when)
    st = ctx.state
    top = max(0, min(st.get("top", 0), len(lines) - rows))
    st["top"] = top
    shown = lines[top:top + rows] if lines else ["Nobody has called yet."]
    out += shown + [""] * (rows - len(shown))
    out += [""] + keys
    ctx.show("\n".join(out[:h]))
