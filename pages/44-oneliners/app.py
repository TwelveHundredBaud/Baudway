"""One-liners: a wall of short messages from the people who call, newest at
the bottom, like the one-liner screens of the old BBSes.

Anyone may read; writing needs an account. Lines are kept in the MariaDB
table `oneliners` (the newest `keep`, see config.toml), made automatically.
Someone looking at the wall when a line is posted sees it straight away.
Lines from people you've blocked don't show. Moderators with the
oneliners.mod permission can delete lines (with a reason, in the action log).

Keys (also in help.txt):
    W write a line, CRSR up/down (or + and -) scroll, X report a line,
    D delete a line (moderators), A be asked at login again, <- the menu

As one of the intro's screens (site.toml [intro] pages = [..., "44-oneliners"])
it only shows the wall: CRSR scrolls, any other key goes on, Q skips to the
menu (the server does that).

The login page asks "Leave a one-liner?" when someone logs in who hasn't left
one in ask_days days (config.toml), using should_ask() and never_ask() below.
Saying D there is kept in the table `oneliner_prefs`.
"""
import threading
import time
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_social as social
import simplenet_text as rich

PERMISSIONS = {"oneliners.mod": "Delete one-liners"}
FOLDER = Path(__file__).parent

TABLES = [
    """CREATE TABLE IF NOT EXISTS oneliners (
    id        INT AUTO_INCREMENT PRIMARY KEY,
    author_id INT NOT NULL,
    author    VARCHAR(16) NOT NULL,
    text      VARCHAR(255) NOT NULL,
    created   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX by_author (author_id, created)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS oneliner_prefs (
    user_id   INT PRIMARY KEY,
    never_ask BOOLEAN NOT NULL DEFAULT FALSE
) CHARACTER SET utf8mb4""",
]

_lock = threading.Lock()
_ready = False
_viewers = set()             # contexts looking at the wall (woken by a new line)
_last_line = {}              # account id -> time.monotonic() of their last line


# ---------------------------------------------------------------------------
# Settings and the tables
# ---------------------------------------------------------------------------
def _config() -> dict:
    try:
        with (FOLDER / "config.toml").open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _setting(name, default):
    value = _config().get(name, default)
    return type(default)(value) if not isinstance(default, list) else list(value)


def _ensure(db):
    global _ready
    if _ready:
        return
    with _lock, db.cursor() as cur:
        for sql in TABLES:
            cur.execute(sql)
        _ready = True


def _me(ctx):
    """(account id, name) of the visitor, or None (a guest)."""
    if not ctx.user:
        return None
    acc = admin.account(ctx.db, ctx.user)
    return (acc["id"], acc["name"]) if acc else None


# ---------------------------------------------------------------------------
# For the login page
# ---------------------------------------------------------------------------
def should_ask(db, user_id: int) -> bool:
    """Ask this account "Leave a one-liner?" now: they haven't said D, and
    haven't left one in ask_days days."""
    days = _setting("ask_days", 7)
    if days <= 0:
        return False
    _ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT never_ask FROM oneliner_prefs WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row and row[0]:
            return False
        cur.execute("SELECT COUNT(*) FROM oneliners WHERE author_id = %s AND created > %s",
                    (user_id, datetime.now() - timedelta(days=days)))
        return int(cur.fetchone()[0]) == 0


def never_ask(db, user_id: int, on: bool = True):
    """D at the login question (on), or A on the wall (off)."""
    _ensure(db)
    with db.cursor() as cur:
        cur.execute("REPLACE INTO oneliner_prefs (user_id, never_ask) VALUES (%s, %s)",
                    (user_id, bool(on)))


def _asks_never(db, user_id: int) -> bool:
    with db.cursor() as cur:
        cur.execute("SELECT never_ask FROM oneliner_prefs WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
    return bool(row and row[0])


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"one-liners database: {e}")
        return ctx.show("The one-liners need the database.\n\n" + str(e)[:200])
    with _lock:
        _viewers.add(ctx)
    a = ctx.arrival                                  # (the login page: "Y, leave one")
    if isinstance(a, dict) and a.get("write") and not ctx.in_intro:
        return _write(ctx)
    show(ctx)


def leave(ctx):
    with _lock:
        _viewers.discard(ctx)


def update(ctx):
    show(ctx)


def key(ctx, key):
    st, k = ctx.state, key.lower()
    if k in ("up", "-", "down", "+"):
        st["back"] = st.get("back", 0) + (1 if k in ("up", "-") else -1)
        return show(ctx)                             # (show keeps it in range)
    if ctx.in_intro:                                 # any other key: the next screen
        return ctx.go_back()
    if k == "w":
        return _write(ctx)
    if k in ("x", "d"):
        if k == "d" and not ctx.can("oneliners.mod"):
            return show(ctx)
        if _me(ctx) is None:
            return show(ctx, "Log in first.")
        st.update(step="pick:" + k, numbers=True)
        ctx.ask("Which line? (the numbers):", 2, row=ctx.height - 2)
        return show(ctx)
    if k == "a":
        me = _me(ctx)
        if me and _asks_never(ctx.db, me[0]):
            never_ask(ctx.db, me[0], False)
            return show(ctx, "You'll be asked at login again.")
    show(ctx)


def _write(ctx):
    if _me(ctx) is None:
        return show(ctx, "Log in to leave a one-liner.")
    ctx.state["step"] = "write"
    ctx.state["back"] = 0
    ctx.ask("Your one-liner (RETURN: post it):", _setting("max_length", 70),
            row=ctx.height - 2)
    show(ctx)


def line(ctx, text):
    st = ctx.state
    step, st["step"] = st.get("step"), None
    if step == "write":
        return _post(ctx, text)
    if step and step.startswith("pick:"):
        entry = _numbered(ctx).get(int(text) if text.strip().isdigit() else -1)
        if entry is None:
            st["numbers"] = False
            return show(ctx, f"No line {text.strip()}." if text.strip() else None)
        st.update(step="why:" + step[-1], line=entry)
        what = "report" if step[-1] == "x" else "delete"
        ctx.ask(f"Why {what} {entry['author']}'s line?", 60, row=ctx.height - 2)
        return show(ctx)
    if step and step.startswith("why:"):
        entry = st.pop("line", None)
        st["numbers"] = False
        if entry is None or not text.strip():
            return show(ctx, "Never mind.")
        if step[-1] == "x":
            try:
                note = admin.report(ctx.db, ctx.user, entry["author"], text.strip(),
                                    rich.plain(entry["text"]), "the one-liners")
            except Exception as e:
                ctx.log(f"report: {e}")
                note = "Sorry, the report couldn't be saved."
            return show(ctx, note)
        if ctx.can("oneliners.mod"):
            with ctx.db.cursor() as cur:
                cur.execute("DELETE FROM oneliners WHERE id = %s", (entry["id"],))
            try:
                admin.log(ctx.db, ctx.user, "one-liner deleted",
                          f"{entry['author']}: {rich.plain(entry['text'])}"[:60], text.strip())
            except Exception as e:
                ctx.log(f"action log: {e}")
            _wake_others(ctx)
            return show(ctx, "Deleted.")
    show(ctx)


def cancel(ctx):
    st = ctx.state
    st["step"] = None
    st.pop("line", None)
    st["numbers"] = False
    show(ctx)


def _post(ctx, text):
    me = _me(ctx)
    text = " ".join(text.split())[:_setting("max_length", 70)]
    if me is None:
        return show(ctx, "Log in to leave a one-liner.")
    if not rich.plain(text).strip():
        return show(ctx)
    low = rich.plain(text).lower()
    if any(str(w).lower() in low for w in _setting("blocked_words", []) if str(w)):
        return show(ctx, "Please leave out that word.")
    now = time.monotonic()
    with _lock:
        if now - _last_line.get(me[0], -1e9) < _setting("min_gap", 120.0) \
                and not ctx.can("oneliners.mod"):
            return show(ctx, "One at a time: try again in a while.")
        _last_line[me[0]] = now
    with ctx.db.cursor() as cur:
        cur.execute("INSERT INTO oneliners (author_id, author, text) VALUES (%s, %s, %s)",
                    (me[0], me[1], text))
        cur.execute("SELECT id FROM oneliners ORDER BY id DESC LIMIT 1 OFFSET %s",
                    (max(1, _setting("keep", 200)) - 1,))
        oldest = cur.fetchone()
        if oldest:
            cur.execute("DELETE FROM oneliners WHERE id < %s", (oldest[0],))
    ctx.log(f"one-liner by {me[1]}")
    ctx.state["back"] = 0
    _wake_others(ctx)
    show(ctx, "Thanks! It's on the wall.")


def _wake_others(ctx):
    with _lock:
        others = [v for v in _viewers if v is not ctx]
    for v in others:
        v.wake()


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------
def _lines(ctx) -> list:
    """The wall, oldest first, without the lines of people the visitor blocked."""
    with ctx.db.cursor() as cur:
        cur.execute("SELECT id, author, text FROM oneliners ORDER BY id DESC LIMIT %s",
                    (max(1, _setting("keep", 200)),))
        rows = cur.fetchall()
    hidden = set()
    if ctx.user:
        try:
            hidden = {n.lower() for n in social.blocked_names(ctx.db, ctx.user)}
        except Exception as e:
            ctx.log(f"blocked: {e}")
    return [{"id": r[0], "author": r[1], "text": r[2]} for r in reversed(rows)
            if r[1].lower() not in hidden]


def _window(ctx, entries, rows, numbers):
    """The rows of the wall that show (up to rows of them, st["back"] rows
    up from the bottom), and {number: entry} for the entries that start in
    them when numbers is on."""
    w = ctx.width - (3 if numbers else 0)            # (numbers: 3 columns in front)
    out, starts = [], []
    for e in entries:
        starts.append(len(out))
        wrapped = rich.wrap(f"{e['author']}: {e['text']}", w - 2) or [""]
        out += [wrapped[0]] + ["  " + r for r in wrapped[1:]]   # (more rows: indented)
    st = ctx.state
    back = max(0, min(st.get("back", 0), len(out) - rows))
    st["back"] = back
    top = max(0, len(out) - rows - back)
    shown = out[top:top + rows]
    picked = {}
    if numbers:
        labels = {}
        for e, start in zip(entries, starts):
            if top <= start < top + rows:
                n = len(picked) + 1
                picked[n] = e
                labels[start - top] = n
        shown = [(f"{labels[i]:>2} " if i in labels else "   ") + r for i, r in enumerate(shown)]
    return shown, picked, top > 0, back > 0


def _numbered(ctx) -> dict:
    rows = _wall_rows(ctx)
    _, picked, _, _ = _window(ctx, _lines(ctx), rows, True)
    return picked


def _keys(ctx) -> list:
    """The key hints under the wall."""
    if ctx.in_intro:
        return apps.key_lines(ctx, ["Any key: next", "Q: skip to the menu"])
    if _me(ctx) is None:
        return apps.key_lines(ctx, ["CRSR scroll", "(log in to write)"])
    keys = ["W write", "CRSR scroll", "X report"]
    if ctx.can("oneliners.mod"):
        keys.append("D del")
    return apps.key_lines(ctx, keys)


def _wall_rows(ctx) -> int:
    """Title, line | the wall | line, a note, the keys (the typing takes the
    last two rows)."""
    return max(1, ctx.height - 4 - len(_keys(ctx)))


def show(ctx, note=None):
    st = ctx.state
    w = ctx.width
    try:
        entries = _lines(ctx)
    except Exception as e:
        ctx.log(f"one-liners: {type(e).__name__}: {e}")
        return ctx.show("The one-liners need the database.\n\n" + str(e)[:200])
    rows = _wall_rows(ctx)
    shown, _, older, newer = _window(ctx, entries, rows, st.get("numbers", False))
    if not entries:
        shown = ["Nobody has left one yet.", "", "Be the first: W."
                 if not ctx.in_intro else ""]
    title = "ONE-LINERS"
    if older or newer:
        title += " " * max(1, w - len(title) - 9) + ("CRSR more" if older or newer else "")
    out = [title[:w], ""] + [""] * (rows - len(shown)) + shown + [apps.RULE]
    typing = str(st.get("step") or "") in ("write",) or str(st.get("step") or "").startswith(
        ("pick:", "why:"))
    keys = _keys(ctx)
    if typing:                                       # (the prompt and the typing go here)
        out += [""] * (len(keys) + 1)
    else:
        out += [_fit(note or "", w)] + keys
    ctx.show("\n".join(out))


def _fit(text, w):
    return text if rich.length(text) <= w else rich.fit(text, w)
