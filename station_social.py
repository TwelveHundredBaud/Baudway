"""Profiles, friends and blocking for Baudway Station.

Every account has a profile: a few lines about themselves and where they
are, shown with when they joined and when they were last on. Profiles are
seen on the notices panel (F4): choose someone in the people list, or look
anyone up by name. A space in the top left corner is kept for a profile
picture (full-screen mode only); pictures come later.

Friends are mutual: one asks, the other accepts (both get a notice). Friends
get a notice when the other logs in (each can turn that off), and come first
wherever an app lists people to choose from.

Blocking someone ends any friendship and requests between you. Neither of
you can then send the other notes, mail, invites, friend requests or chat
/msg, and their chat lines are hidden from you. Staff actions (admin notices,
moderation) aren't affected.

From an app:

    import station_social as social
    problem = social.may_contact(ctx.db, ctx.user, name)   # None, or why not
    names = social.friends_first(ctx.db, ctx.user, names)  # friends first
    social.is_friend(ctx.db, ctx.user, name)
"""
import threading
import time

import station_admin as admin
import station_notify as notify

ABOUT_MAX = 120              # characters (one typed line)
LOCATION_MAX = 24
MAX_FRIENDS = 200
MAX_REQUESTS = 20            # requests one person can have waiting for answers
ONLINE_GAP = 600             # seconds before the same friend's "is online" sounds again

TABLES = [
    """CREATE TABLE IF NOT EXISTS profiles (
    user_id        INT PRIMARY KEY,
    about          VARCHAR(160) NOT NULL DEFAULT '',
    location       VARCHAR(32) NOT NULL DEFAULT '',
    friend_notices BOOLEAN NOT NULL DEFAULT TRUE,
    pic            VARBINARY(512) NULL,
    last_seen      DATETIME NULL,
    updated        DATETIME NULL
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS friends (
    user_id   INT NOT NULL,
    friend_id INT NOT NULL,
    since     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, friend_id)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS friend_requests (
    from_id INT NOT NULL,
    to_id   INT NOT NULL,
    created DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (from_id, to_id)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS saver_settings (
    user_id INT PRIMARY KEY,
    minutes SMALLINT NOT NULL,          -- -1: the site's default; 0: off
    saver VARCHAR(64) NOT NULL DEFAULT ''   -- a folder in pages/_shared/savers ('': the site's)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS blocks (
    user_id    INT NOT NULL,
    blocked_id INT NOT NULL,
    created    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, blocked_id)
) CHARACTER SET utf8mb4""",
]

_lock = threading.Lock()
_ready = False
_blocks = {}                 # name (lower) -> set of names (lower) they blocked
_friends = {}                # name (lower) -> set of friends' names (lower)
_online_said = {}            # (to, who) lower names -> time.time() of the last online notice


def ensure(db):
    global _ready
    if _ready:
        return
    admin.ensure(db)
    with db.cursor() as cur:
        for sql in TABLES:
            cur.execute(sql)
    _ready = True


def _acc(db, who) -> dict | None:
    """An account dict from a name, an id or an account dict."""
    if isinstance(who, dict):
        return who
    if isinstance(who, int):
        return admin.account(db, uid=who)
    return admin.account(db, str(who)) if who else None


def _forget(*names):
    with _lock:
        for n in names:
            _blocks.pop(n.lower(), None)
            _friends.pop(n.lower(), None)


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------
def profile(db, who) -> dict:
    """{"about", "location", "friend_notices", "last_seen"} (empty ones for a
    new account; last_seen: when they last left, None if never)."""
    ensure(db)
    acc = _acc(db, who)
    out = {"about": "", "location": "", "friend_notices": True, "last_seen": None}
    if acc is None:
        return out
    with db.cursor() as cur:
        cur.execute("SELECT about, location, friend_notices, last_seen FROM profiles "
                    "WHERE user_id = %s", (acc["id"],))
        row = cur.fetchone()
    if row:
        out.update(about=row[0] or "", location=row[1] or "", friend_notices=bool(row[2]),
                   last_seen=row[3])
    return out


def _row(db, uid: int):
    """Make sure the account has a profiles row."""
    with db.cursor() as cur:
        cur.execute("SELECT 1 FROM profiles WHERE user_id = %s", (uid,))
        if cur.fetchone() is None:
            cur.execute("INSERT INTO profiles (user_id) VALUES (%s)", (uid,))


def set_profile(db, who, about=None, location=None, friend_notices=None):
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return
    _row(db, acc["id"])
    with db.cursor() as cur:
        if about is not None:
            cur.execute("UPDATE profiles SET about = %s, updated = NOW() WHERE user_id = %s",
                        (" ".join(str(about).split())[:ABOUT_MAX].strip(), acc["id"]))
        if location is not None:
            cur.execute("UPDATE profiles SET location = %s, updated = NOW() WHERE user_id = %s",
                        (" ".join(str(location).split())[:LOCATION_MAX].strip(), acc["id"]))
        if friend_notices is not None:
            cur.execute("UPDATE profiles SET friend_notices = %s WHERE user_id = %s",
                        (bool(friend_notices), acc["id"]))


def saver_settings(db, who) -> tuple[int | None, str]:
    """The member's screen saver: (minutes, 0 = off; the saver's folder name
    in pages/_shared/savers). None / "": not chosen (site.toml [saver] counts)."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return None, ""
    with db.cursor() as cur:
        cur.execute("SELECT minutes, saver FROM saver_settings WHERE user_id = %s", (acc["id"],))
        row = cur.fetchone()
    if not row:
        return None, ""
    return (None if row[0] < 0 else int(row[0])), str(row[1] or "")


def set_saver_settings(db, who, minutes: int | None = None, saver: str | None = None):
    """Change either or both (the other stays as it was)."""
    old_min, old_name = saver_settings(db, who)
    acc = _acc(db, who)
    if acc is None:
        return
    m = old_min if minutes is None else max(0, min(int(minutes), 240))
    n = old_name if saver is None else str(saver)[:64]
    with db.cursor() as cur:
        cur.execute("REPLACE INTO saver_settings (user_id, minutes, saver) VALUES (%s, %s, %s)",
                    (acc["id"], -1 if m is None else m, n))


def picture(db, who) -> dict | None:
    """Someone's picture choices (see station_pictures.py), or None."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return None
    with db.cursor() as cur:
        cur.execute("SELECT pic FROM profiles WHERE user_id = %s", (acc["id"],))
        row = cur.fetchone()
    import station_pictures as pictures
    return pictures.parse(row[0]) if row else None


def set_picture(db, who, choices: dict | None):
    """Save picture choices (None: no picture)."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return
    import station_pictures as pictures
    _row(db, acc["id"])
    with db.cursor() as cur:
        cur.execute("UPDATE profiles SET pic = %s, updated = NOW() WHERE user_id = %s",
                    (pictures.dump(choices) if choices else None, acc["id"]))


def clear_profile(db, who, by: str) -> str:
    """Staff: remove someone's picture, "about" and "where" (logged)."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return "No account by that name."
    _row(db, acc["id"])
    with db.cursor() as cur:
        cur.execute("UPDATE profiles SET pic = NULL, about = '', location = '', "
                    "updated = NOW() WHERE user_id = %s", (acc["id"],))
    admin.log(db, by, "clear profile", acc["name"])
    return f"{acc['name']}'s profile is cleared."


def seen(db, uid: int | None):
    """Someone left (logged out or hung up): their "last on" time."""
    if uid is None:
        return
    ensure(db)
    _row(db, uid)
    with db.cursor() as cur:
        cur.execute("UPDATE profiles SET last_seen = NOW() WHERE user_id = %s", (uid,))


# ---------------------------------------------------------------------------
# Friends
# ---------------------------------------------------------------------------
def friend_names(db, name: str | None) -> set:
    """Lower-case names of someone's friends (kept in memory once read)."""
    if not name:
        return set()
    key = name.lower()
    with _lock:
        if key in _friends:
            return set(_friends[key])
    ensure(db)
    acc = _acc(db, name)
    found = set()
    if acc is not None:
        with db.cursor() as cur:
            cur.execute("SELECT u.name FROM friends f JOIN users u ON u.id = f.friend_id "
                        "WHERE f.user_id = %s", (acc["id"],))
            found = {r[0].lower() for r in cur.fetchall()}
    with _lock:
        _friends[key] = found
    return set(found)


def is_friend(db, a: str | None, b: str | None) -> bool:
    return bool(a and b) and b.lower() in friend_names(db, a)


def friends(db, who) -> list:
    """[(id, name, since, last on)] of someone's friends, by name."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return []
    with db.cursor() as cur:
        cur.execute("SELECT u.id, u.name, f.since, COALESCE(p.last_seen, u.last_login) "
                    "FROM friends f JOIN users u ON u.id = f.friend_id "
                    "LEFT JOIN profiles p ON p.user_id = u.id WHERE f.user_id = %s", (acc["id"],))
        rows = cur.fetchall()
    return sorted(((int(i), n, s, last) for i, n, s, last in rows), key=lambda r: r[1].lower())


def requests_to(db, who) -> list:
    """[(id, name, created)] of people asking to be friends, oldest first."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return []
    with db.cursor() as cur:
        cur.execute("SELECT u.id, u.name, r.created FROM friend_requests r JOIN users u "
                    "ON u.id = r.from_id WHERE r.to_id = %s ORDER BY r.created", (acc["id"],))
        return [(int(i), n, c) for i, n, c in cur.fetchall()]


def requests_from(db, who) -> list:
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return []
    with db.cursor() as cur:
        cur.execute("SELECT u.id, u.name, r.created FROM friend_requests r JOIN users u "
                    "ON u.id = r.to_id WHERE r.from_id = %s ORDER BY r.created", (acc["id"],))
        return [(int(i), n, c) for i, n, c in cur.fetchall()]


def asked(db, a, b) -> bool:
    """Has a asked b to be friends (still waiting)?"""
    ensure(db)
    a, b = _acc(db, a), _acc(db, b)
    if a is None or b is None:
        return False
    with db.cursor() as cur:
        cur.execute("SELECT 1 FROM friend_requests WHERE from_id = %s AND to_id = %s",
                    (a["id"], b["id"]))
        return cur.fetchone() is not None


def _count(db, sql, arg) -> int:
    with db.cursor() as cur:
        cur.execute(sql, (arg,))
        return int(cur.fetchone()[0])


def request(db, me, other, page: str | None = None) -> str:
    """me asks other to be friends. If other already asked me, we're friends.
    Returns a short message for the screen. page: the notices panel's page key."""
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    if me["id"] == other["id"]:
        return "That's you!"
    if is_friend(db, me["name"], other["name"]):
        return "You're friends already."
    problem = may_contact(db, me["name"], other["name"])
    if problem:
        return problem
    if asked(db, other, me):
        return accept(db, me, other)
    if asked(db, me, other):
        return f"Already asked {other['name']}."
    if _count(db, "SELECT COUNT(*) FROM friend_requests WHERE from_id = %s",
              me["id"]) >= MAX_REQUESTS:
        return "Too many requests waiting."
    if _count(db, "SELECT COUNT(*) FROM friends WHERE user_id = %s", me["id"]) >= MAX_FRIENDS:
        return "Your friends list is full."
    with db.cursor() as cur:
        cur.execute("REPLACE INTO friend_requests (from_id, to_id) VALUES (%s, %s)",
                    (me["id"], other["id"]))
    notify.send(other["name"], "friend", f"{me['name']} wants to be friends",
                sender=me["name"], page=page, key=f"friend-req:{me['name'].lower()}",
                expires=0)
    return f"Asked {other['name']} to be friends."


def accept(db, me, other) -> str:
    """me accepts other's request."""
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    if not asked(db, other, me):
        return f"No request from {other['name']}."
    if _count(db, "SELECT COUNT(*) FROM friends WHERE user_id = %s", me["id"]) >= MAX_FRIENDS:
        return "Your friends list is full."
    with db.cursor() as cur:
        cur.execute("DELETE FROM friend_requests WHERE (from_id = %s AND to_id = %s) "
                    "OR (from_id = %s AND to_id = %s)",
                    (me["id"], other["id"], other["id"], me["id"]))
        cur.execute("REPLACE INTO friends (user_id, friend_id) VALUES (%s, %s)",
                    (me["id"], other["id"]))
        cur.execute("REPLACE INTO friends (user_id, friend_id) VALUES (%s, %s)",
                    (other["id"], me["id"]))
    _forget(me["name"], other["name"])
    notify.clear(me["name"], key=f"friend-req:{other['name'].lower()}")
    notify.send(other["name"], "friend", f"{me['name']} is your friend now",
                sender=me["name"], key=f"friend-ok:{me['name'].lower()}")
    return f"Friends with {other['name']} now!"


def decline(db, me, other) -> str:
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    with db.cursor() as cur:
        cur.execute("DELETE FROM friend_requests WHERE from_id = %s AND to_id = %s",
                    (other["id"], me["id"]))
    notify.clear(me["name"], key=f"friend-req:{other['name'].lower()}")
    return "Request declined."                       # (they aren't told)


def cancel_request(db, me, other) -> str:
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    with db.cursor() as cur:
        cur.execute("DELETE FROM friend_requests WHERE from_id = %s AND to_id = %s",
                    (me["id"], other["id"]))
    notify.clear(other["name"], key=f"friend-req:{me['name'].lower()}")
    return "Request taken back."


def unfriend(db, me, other) -> str:
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    _unfriend(db, me, other)
    return f"{other['name']} isn't a friend now."


def _unfriend(db, a, b):
    with db.cursor() as cur:
        cur.execute("DELETE FROM friends WHERE (user_id = %s AND friend_id = %s) "
                    "OR (user_id = %s AND friend_id = %s)", (a["id"], b["id"], b["id"], a["id"]))
        cur.execute("DELETE FROM friend_requests WHERE (from_id = %s AND to_id = %s) "
                    "OR (from_id = %s AND to_id = %s)", (a["id"], b["id"], b["id"], a["id"]))
    _forget(a["name"], b["name"])
    for x, y in ((a, b), (b, a)):
        for k in ("friend-req", "friend-ok", "online"):
            notify.clear(x["name"], key=f"{k}:{y['name'].lower()}")


def friends_first(db, me: str | None, names) -> list:
    """names with my friends first (each group in its order)."""
    names = list(names)
    mine = friend_names(db, me)
    return [n for n in names if n.lower() in mine] + [n for n in names if n.lower() not in mine]


def online_names(but: str | None = None) -> list:
    """Logged-in names online now, one each, by name (without but)."""
    seen = {}
    for s in admin.online():
        if s.user and s.user.lower() not in seen and s.user.lower() != (but or "").lower():
            seen[s.user.lower()] = s.user
    return sorted(seen.values(), key=str.lower)


def suggestions(db, me: str | None, online_only: bool = True, others: bool = True,
                limit: int = 9) -> list:
    """Names to offer when choosing someone: my friends who are online, then
    (online_only=False) my other friends, then (others) everyone else online.
    Never me, and no one blocked either way. At most limit."""
    if not me:
        return []
    on = online_names(but=me)
    on_keys = {n.lower() for n in on}
    mine = [f[1] for f in friends(db, me)]
    out = [n for n in mine if n.lower() in on_keys]
    if not online_only:
        out += [n for n in mine if n.lower() not in on_keys]
    if others:
        keys = {n.lower() for n in mine}
        out += [n for n in on if n.lower() not in keys]
    return [n for n in out if not between(db, me, n)][:limit]


def numbered(names: list) -> str:
    """'1 alice  2 bob  3 carol' (for a hint above a typed name)."""
    return "  ".join(f"{i} {n}" for i, n in enumerate(names, 1))


def pick(names: list, text: str) -> str:
    """A typed name, or the name for a typed number from numbered(names)."""
    text = text.strip()
    if text.isdigit() and 1 <= int(text) <= len(names):
        return names[int(text) - 1]
    return text


def logged_in(db, who, log=print):
    """Someone logged in: an "is online" notice for each friend who is online,
    unless they turned those off. Called by the server (not for a second
    connection with the same name)."""
    try:
        acc = _acc(db, who)
        if acc is None:
            return
        name, now = acc["name"], time.time()
        for f in friend_names(db, name):
            if not admin.sessions_of(name=f) or not profile(db, f)["friend_notices"]:
                continue
            with _lock:
                if now - _online_said.get((f, name.lower()), -1e9) < ONLINE_GAP:
                    continue
                _online_said[(f, name.lower())] = now
            notify.send(f, "friend", f"{name} is online", sender=name,
                        key=f"online:{name.lower()}", expires=ONLINE_GAP)
    except Exception as e:
        log(f"friend notices for {who}: {e}")


# ---------------------------------------------------------------------------
# Blocking
# ---------------------------------------------------------------------------
def blocked_names(db, name: str | None) -> set:
    """Lower-case names someone has blocked (kept in memory once read)."""
    if not name:
        return set()
    key = name.lower()
    with _lock:
        if key in _blocks:
            return set(_blocks[key])
    ensure(db)
    acc = _acc(db, name)
    found = set()
    if acc is not None:
        with db.cursor() as cur:
            cur.execute("SELECT u.name FROM blocks b JOIN users u ON u.id = b.blocked_id "
                        "WHERE b.user_id = %s", (acc["id"],))
            found = {r[0].lower() for r in cur.fetchall()}
    with _lock:
        _blocks[key] = found
    return set(found)


def has_blocked(db, a: str | None, b: str | None) -> bool:
    """Has a blocked b?"""
    return bool(a and b) and b.lower() in blocked_names(db, a)


def between(db, a: str | None, b: str | None) -> bool:
    """Has either blocked the other?"""
    return has_blocked(db, a, b) or has_blocked(db, b, a)


def may_contact(db, sender: str | None, recipient: str | None) -> str | None:
    """None if sender may send recipient notes, mail, invites, requests;
    otherwise a short message for the sender's screen."""
    if not sender or not recipient:
        return None
    try:
        if has_blocked(db, sender, recipient):
            return f"Unblock {recipient} first."
        if has_blocked(db, recipient, sender):
            return f"{recipient} has blocked you."
    except Exception:
        return None
    return None


def blocked(db, who) -> list:
    """[(id, name, created)] of the people someone has blocked, by name."""
    ensure(db)
    acc = _acc(db, who)
    if acc is None:
        return []
    with db.cursor() as cur:
        cur.execute("SELECT u.id, u.name, b.created FROM blocks b JOIN users u "
                    "ON u.id = b.blocked_id WHERE b.user_id = %s", (acc["id"],))
        rows = cur.fetchall()
    return sorted(((int(i), n, c) for i, n, c in rows), key=lambda r: r[1].lower())


def block(db, me, other) -> str:
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    if me["id"] == other["id"]:
        return "That's you!"
    _unfriend(db, me, other)
    with db.cursor() as cur:
        cur.execute("REPLACE INTO blocks (user_id, blocked_id) VALUES (%s, %s)",
                    (me["id"], other["id"]))
    _forget(me["name"], other["name"])
    for k in ("note", "invite", "chat", "mail", "friend"):     # what they sent goes
        for n in notify.pending(me["name"]):
            if n.kind == k and (n.sender or "").lower() == other["name"].lower():
                notify.clear(me["name"], id=n.id)
    return f"{other['name']} is blocked."


def unblock(db, me, other) -> str:
    ensure(db)
    me, other = _acc(db, me), _acc(db, other)
    if me is None or other is None:
        return "No account by that name."
    with db.cursor() as cur:
        cur.execute("DELETE FROM blocks WHERE user_id = %s AND blocked_id = %s",
                    (me["id"], other["id"]))
    _forget(me["name"], other["name"])
    return f"Unblocked {other['name']}."
