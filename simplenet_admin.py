"""Admin controls for the SimpleNet server: groups, permissions, bans, the
action log, who may open which page, and who is online.

Groups, from the top:
    owner       everything, always. Made and removed only on the server
                machine (see "Command line" below), never from a C64.
    moderator   a user with extra permissions, given one by one by owners
    user        logged in: may open pages open to users
    guest       not logged in: may open only pages open to guests

Each group can do what the groups below it can. A moderator can only act on
users and guests; owners on everyone but other owners.

Permissions are names like "kick" or "chat.mute". Owners have all of them;
moderators have the ones owners gave them (on the Admin page). A new
moderator starts with MODERATOR_DEFAULTS (seeing the bans with their reasons,
and the action log); IP addresses are for owners unless an owner gives a
moderator "ips.view". The server's
own are in CORE_PERMISSIONS; an app adds its own with a PERMISSIONS dict in
its app.py, and checks them with ctx.can(name):

    PERMISSIONS = {"chat.mute": "Mute someone in the chat"}

Who may open a page: access = "guest", "user", "moderator" or "owner" in its
page.toml (the lowest group that may), or set on the Admin page (which wins).
Without either, a page takes its parent's setting; at the top, pages/page.toml
or else "user". Pages a visitor may not open are left out of their menu.

Reports: any logged-in visitor can report another (the notices panel, and
the chat's /report). Staff who may see it get a notice; they read and close
reports on the Admin page. A report about a moderator or owner only goes to
owners. See report(), reports(), close_report().

Everything is kept in MariaDB, in tables made automatically: user_roles,
user_permissions, user_ips, bans, registration_blocks, admin_log,
page_access, admin_settings and reports.

Command line (on the server machine, in the SimpleNet folder):
    python3 simplenet_admin.py roles                 owners and moderators
    python3 simplenet_admin.py role NAME owner       make NAME an owner
    python3 simplenet_admin.py role NAME moderator   (or user)
"""
import re
import sys
import threading
import time
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

GROUPS = ("guest", "user", "moderator", "owner")
RANK = {g: i for i, g in enumerate(GROUPS)}
DEFAULT_ACCESS = "user"

# The server's own permissions (apps add theirs with PERMISSIONS in app.py)
CORE_PERMISSIONS = {
    "kick": "Disconnect users and guests",
    "ban": "Ban and unban accounts",
    "bans.view": "See the bans and their reasons",
    "ips.view": "See IP addresses (online list, bans)",
    "log.view": "Read the action log (kicks, bans...)",
    "pages": "Change who may open each page",
    "registration": "Close new accounts, block an address",
    "reports": "See and close reports about users",
    "profiles": "Clear someone's profile (picture and text)",
    "chat.mod": "Moderate every chat room (kick, ban, mute...)",
    "chat.admin": "chat.mod, plus official channels",
}

# What a new moderator starts with (owners can take them away, person by person)
MODERATOR_DEFAULTS = ("bans.view", "log.view", "reports", "profiles")

TABLES = [
    """CREATE TABLE IF NOT EXISTS user_roles (
        user_id INT PRIMARY KEY,
        role    VARCHAR(10) NOT NULL
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS user_permissions (
        user_id    INT NOT NULL,
        permission VARCHAR(40) NOT NULL,
        PRIMARY KEY (user_id, permission)
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS user_ips (
        user_id INT PRIMARY KEY,
        ip      VARCHAR(45) NOT NULL,
        seen    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS bans (
        id        INT AUTO_INCREMENT PRIMARY KEY,
        user_id   INT NOT NULL,
        name      VARCHAR(16) NOT NULL,
        ip        VARCHAR(45) NOT NULL DEFAULT '',
        reason    VARCHAR(200) NOT NULL DEFAULT '',
        banned_by VARCHAR(16) NOT NULL,
        created   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        ends      DATETIME NULL,
        lifted    DATETIME NULL,
        lifted_by VARCHAR(16) NULL,
        INDEX by_user (user_id)
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS registration_blocks (
        ip         VARCHAR(45) PRIMARY KEY,
        reason     VARCHAR(200) NOT NULL DEFAULT '',
        blocked_by VARCHAR(16) NOT NULL,
        created    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS admin_log (
        id     INT AUTO_INCREMENT PRIMARY KEY,
        at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        actor  VARCHAR(16) NOT NULL,
        action VARCHAR(20) NOT NULL,
        target VARCHAR(60) NOT NULL DEFAULT '',
        reason VARCHAR(200) NOT NULL DEFAULT ''
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS page_access (
        page   VARCHAR(200) PRIMARY KEY,
        access VARCHAR(10) NOT NULL
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS admin_settings (
        name  VARCHAR(40) PRIMARY KEY,
        value VARCHAR(200) NOT NULL
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS reports (
        id          INT AUTO_INCREMENT PRIMARY KEY,
        created     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        reporter_id INT NOT NULL,
        reporter    VARCHAR(16) NOT NULL,
        target_id   INT NOT NULL,
        target      VARCHAR(16) NOT NULL,
        target_role VARCHAR(10) NOT NULL DEFAULT 'user',
        reason      VARCHAR(200) NOT NULL DEFAULT '',
        context     VARCHAR(300) NOT NULL DEFAULT '',
        place       VARCHAR(60) NOT NULL DEFAULT '',
        closed      DATETIME NULL,
        closed_by   VARCHAR(16) NULL,
        outcome     VARCHAR(200) NULL,
        INDEX open_first (closed, id),
        INDEX by_reporter (reporter_id, created)
    ) CHARACTER SET utf8mb4""",
]

ADMIN_PAGE = "95-admin"             # the Admin page's folder (notices about reports lead there)
REPORTS_PER_HOUR = 3                # one person's reports in an hour, at most

PAGES_DIR = Path(__file__).resolve().parent / "pages"

_lock = threading.Lock()
_ready = False
_overrides = None                   # page key -> group, from page_access (cached)
_toml_cache = {}                    # page.toml path -> (mtime, dict)
_online = set()                     # Sessions connected now


def now() -> str:
    """The time as stored (the server's clock, so MariaDB and Python agree)."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def when_ts(seconds: float) -> str:
    """when() for a time.time() value."""
    return when(datetime.fromtimestamp(seconds))


def title_of(folder_name: str) -> str:
    """A page's title from its folder name (like the server: '10-my-page' -> 'My page')."""
    name = re.sub(r"^\d+[-_ ]*", "", folder_name)
    return name.replace("-", " ").replace("_", " ").strip().capitalize() or "Untitled"


def when(value) -> str:
    """'19 Nov 15:58' (this year) or '19 Nov 2025'."""
    if value is None:
        return "-"
    if not hasattr(value, "strftime"):
        try:
            value = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return str(value)[:16]
    if value.year == datetime.now().year:
        return value.strftime("%d %b %H:%M")
    return value.strftime("%d %b %Y")


def ensure(db):
    """Make the tables (once per server run)."""
    global _ready
    if _ready:
        return
    import simplenet_users as users
    users._ready(db)
    with db.cursor() as cur:
        for sql in TABLES:
            cur.execute(sql)
    _ready = True


# ---------------------------------------------------------------------------
# Accounts and groups
# ---------------------------------------------------------------------------
def account(db, name: str = None, uid: int = None) -> dict | None:
    """{"id", "name", "role", "created", "last_login"} of an account, or None."""
    ensure(db)
    with db.cursor() as cur:
        if uid is not None:
            cur.execute("SELECT id, name, created, last_login FROM users WHERE id = %s", (uid,))
        else:
            cur.execute("SELECT id, name, created, last_login FROM users WHERE name_key = %s",
                        (name.strip().lower(),))
        rows = cur.fetchall()
    if not rows:
        return None
    uid, name, created, last = rows[0]
    return {"id": int(uid), "name": name, "role": role_of(db, int(uid)),
            "created": created, "last_login": last}


def accounts(db, part: str = "") -> list[dict]:
    """Every account ({"id", "name", "role", "last_login"}) by name; with
    part, only names that contain it (any case)."""
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT u.id, u.name, u.last_login, r.role FROM users u "
                    "LEFT JOIN user_roles r ON r.user_id = u.id ORDER BY u.name_key")
        rows = cur.fetchall()
    part = part.strip().lower()
    return [{"id": int(uid), "name": name, "last_login": last,
             "role": role if role in RANK else "user"}
            for uid, name, last, role in rows if part in name.lower()]


def role_of(db, uid: int) -> str:
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT role FROM user_roles WHERE user_id = %s", (uid,))
        rows = cur.fetchall()
    role = rows[0][0] if rows else "user"
    return role if role in RANK else "user"


def set_role(db, uid: int, role: str, from_command_line: bool = False):
    """Owners are made and removed only from the command line."""
    if role not in ("user", "moderator", "owner"):
        raise ValueError(f"no group called {role!r}")
    if not from_command_line and "owner" in (role, role_of(db, uid)):
        raise PermissionError("owners are set on the server machine only")
    was = role_of(db, uid)
    with db.cursor() as cur:
        if role == "user":
            cur.execute("DELETE FROM user_roles WHERE user_id = %s", (uid,))
            cur.execute("DELETE FROM user_permissions WHERE user_id = %s", (uid,))
        else:
            cur.execute("REPLACE INTO user_roles (user_id, role) VALUES (%s, %s)", (uid, role))
    if role == "moderator" and was == "user":       # a new moderator: the defaults
        for p in MODERATOR_DEFAULTS:
            set_permission(db, uid, p, True)
    for s in sessions_of(uid=uid):                  # online now: takes effect at once
        s.role_changed()


def staff(db) -> list[tuple[str, str]]:
    """(name, role) of every owner and moderator."""
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT users.name, user_roles.role FROM user_roles "
                    "JOIN users ON users.id = user_roles.user_id ORDER BY user_roles.role, users.name")
        return [(n, r) for n, r in cur.fetchall()]


def outranks(actor_role: str, target_role: str) -> bool:
    """May someone in actor_role act on (kick, ban...) someone in target_role?"""
    if target_role == "owner":
        return False
    return RANK[actor_role] > RANK[target_role]


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------
def permissions_of(db, uid: int) -> set[str]:
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT permission FROM user_permissions WHERE user_id = %s", (uid,))
        return {r[0] for r in cur.fetchall()}


def can(db, user: str | None, role: str, permission: str) -> bool:
    if role == "owner":
        return True
    if role != "moderator" or not user:
        return False
    acc = account(db, user)
    return bool(acc) and acc["role"] == "moderator" and permission in permissions_of(db, acc["id"])


def set_permission(db, uid: int, permission: str, on: bool):
    with db.cursor() as cur:
        if on:
            cur.execute("REPLACE INTO user_permissions (user_id, permission) VALUES (%s, %s)",
                        (uid, permission))
        else:
            cur.execute("DELETE FROM user_permissions WHERE user_id = %s AND permission = %s",
                        (uid, permission))


def all_permissions() -> dict[str, str]:
    """The server's permissions, then every app's PERMISSIONS (name -> description)."""
    import simplenet_apps as apps
    found = dict(CORE_PERMISSIONS)
    for app in sorted(PAGES_DIR.rglob("app.py")):
        if any(part.startswith(("_", ".")) for part in app.relative_to(PAGES_DIR).parts):
            continue
        try:
            extra = getattr(apps.load_app(app.parent), "PERMISSIONS", {}) or {}
        except Exception:
            continue
        for name, text in extra.items():
            found.setdefault(str(name), str(text))
    return found


# ---------------------------------------------------------------------------
# The action log
# ---------------------------------------------------------------------------
def log(db, actor: str, action: str, target: str = "", reason: str = ""):
    ensure(db)
    with db.cursor() as cur:
        cur.execute("INSERT INTO admin_log (at, actor, action, target, reason) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (now(), actor[:16], action[:20], target[:60], reason[:200]))


def read_log(db, first: int, count: int) -> tuple[int, list]:
    """(entries in all, [(at, actor, action, target, reason)]) newest first."""
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM admin_log")
        total = int(cur.fetchone()[0])
        cur.execute("SELECT at, actor, action, target, reason FROM admin_log "
                    "ORDER BY id DESC LIMIT %s OFFSET %s", (count, first))
        return total, list(cur.fetchall())


# ---------------------------------------------------------------------------
# Reports about users
# ---------------------------------------------------------------------------
REPORT_KEYS = ("id", "created", "reporter", "target", "target_role", "reason", "context",
               "place", "closed", "closed_by", "outcome", "reporter_id", "target_id")


def may_see_report(db, user: str | None, role: str, target_role: str) -> bool:
    """Owners see every report; moderators with "reports" those about users."""
    if role == "owner":
        return True
    return target_role not in ("moderator", "owner") and can(db, user, role, "reports")


def report(db, reporter: str, target: str, reason: str, context: str = "",
           place: str = "") -> str:
    """File a report: reporter (logged in) about target (an account name), why,
    what was said (context) and where (place, e.g. "a note", "chat #lobby").
    Returns a short message (fits a 36-column box) to show the reporter."""
    ensure(db)
    me, them = account(db, reporter), account(db, target)
    if me is None:
        return "Log in to report someone."
    if them is None:
        return f"No account called {target[:16]}."
    if me["id"] == them["id"]:
        return "You can't report yourself."
    reason = " ".join(reason.split())
    if not reason:
        return "A report needs a reason."
    hour_ago = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM reports WHERE reporter_id = %s AND created > %s",
                    (me["id"], hour_ago))
        if int(cur.fetchone()[0]) >= REPORTS_PER_HOUR:
            return "Too many reports. Try again later."
        cur.execute("SELECT COUNT(*) FROM reports WHERE reporter_id = %s AND target_id = %s "
                    "AND closed IS NULL", (me["id"], them["id"]))
        if int(cur.fetchone()[0]):
            return f"You already reported {them['name']}."
        cur.execute("INSERT INTO reports (created, reporter_id, reporter, target_id, target, "
                    "target_role, reason, context, place) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (now(), me["id"], me["name"], them["id"], them["name"], them["role"],
                     reason[:200], " ".join(context.split())[:300], place[:60]))
        rid = cur.lastrowid
    import simplenet_notify as notify
    told = set()
    for s in online():                               # staff online now: a notice
        if not s.user or s.user.lower() in told or s.user.lower() == them["name"].lower():
            continue
        if s.role in ("moderator", "owner") and may_see_report(db, s.user, s.role, them["role"]):
            told.add(s.user.lower())
            notify.send(s.user, "admin", f"New report about {them['name']}: {reason}",
                        page=ADMIN_PAGE, key=f"report:{rid}")
    return "Reported, thank you."


def reports(db, user: str | None, role: str, closed: bool = False) -> list[dict]:
    """The reports this person may see: open ones oldest first, or the last
    closed ones newest first."""
    ensure(db)
    with db.cursor() as cur:
        if closed:
            cur.execute(f"SELECT {', '.join(REPORT_KEYS)} FROM reports WHERE closed IS NOT NULL "
                        "ORDER BY id DESC LIMIT 50")
        else:
            cur.execute(f"SELECT {', '.join(REPORT_KEYS)} FROM reports WHERE closed IS NULL "
                        "ORDER BY id")
        rows = [dict(zip(REPORT_KEYS, r)) for r in cur.fetchall()]
    me = (user or "").lower()
    return [r for r in rows if r["target"].lower() != me      # (not reports about yourself)
            and may_see_report(db, user, role, r["target_role"])]


def get_report(db, rid: int) -> dict | None:
    ensure(db)
    with db.cursor() as cur:
        cur.execute(f"SELECT {', '.join(REPORT_KEYS)} FROM reports WHERE id = %s", (rid,))
        rows = cur.fetchall()
    return dict(zip(REPORT_KEYS, rows[0])) if rows else None


def close_report(db, rid: int, by: str, outcome: str):
    """Close a report with what was done; it goes into the action log, and
    the staff's notices about it go."""
    r = get_report(db, rid)
    if r is None or r["closed"] is not None:
        return
    with db.cursor() as cur:
        cur.execute("UPDATE reports SET closed = %s, closed_by = %s, outcome = %s WHERE id = %s",
                    (now(), by[:16], outcome[:200], rid))
    log(db, by, "report", f"#{rid} about {r['target']}", outcome)
    import simplenet_notify as notify
    for s in online():
        if s.user:
            notify.clear(s.user, key=f"report:{rid}")


# ---------------------------------------------------------------------------
# Bans, IP addresses, new accounts
# ---------------------------------------------------------------------------
def record_ip(db, uid: int, ip: str):
    ensure(db)
    with db.cursor() as cur:
        cur.execute("REPLACE INTO user_ips (user_id, ip, seen) VALUES (%s, %s, %s)",
                    (uid, ip, now()))


def last_ip(db, uid: int) -> str:
    with db.cursor() as cur:
        cur.execute("SELECT ip FROM user_ips WHERE user_id = %s", (uid,))
        rows = cur.fetchall()
    return rows[0][0] if rows else ""


def active_ban(db, uid: int) -> dict | None:
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT id, name, ip, reason, banned_by, created, ends FROM bans "
                    "WHERE user_id = %s AND lifted IS NULL AND (ends IS NULL OR ends > %s) "
                    "ORDER BY id DESC LIMIT 1", (uid, now()))
        rows = cur.fetchall()
    if not rows:
        return None
    keys = ("id", "name", "ip", "reason", "banned_by", "created", "ends")
    return dict(zip(keys, rows[0]))


def ban_message(ban: dict) -> str:
    text = "This account is banned"
    text += f" until {when(ban['ends'])}." if ban["ends"] else "."
    if ban["reason"]:
        text += f" Reason: {ban['reason']}"
    return text


def ban(db, acc: dict, by: str, reason: str, days: int = 0) -> dict:
    """Ban an account (days = 0: until lifted) and disconnect it if online."""
    ensure(db)
    ip = last_ip(db, acc["id"])
    for s in sessions_of(uid=acc["id"]):
        ip = s.peer[0]
    ends = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S") if days else None
    with db.cursor() as cur:
        cur.execute("INSERT INTO bans (user_id, name, ip, reason, banned_by, created, ends) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (acc["id"], acc["name"], ip, reason[:200], by, now(), ends))
    log(db, by, "ban", acc["name"] + (f" ({days} days)" if days else ""), reason)
    ban = active_ban(db, acc["id"])
    for s in sessions_of(uid=acc["id"]):
        s.kick(ban_message(ban) if ban else "You have been banned.")
    return ban


def unban(db, ban_id: int, name: str, by: str, reason: str = ""):
    with db.cursor() as cur:
        cur.execute("UPDATE bans SET lifted = %s, lifted_by = %s WHERE id = %s",
                    (now(), by, ban_id))
    log(db, by, "unban", name, reason)


def bans(db) -> list[dict]:
    """Bans in force, newest first."""
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT id, user_id, name, ip, reason, banned_by, created, ends FROM bans "
                    "WHERE lifted IS NULL AND (ends IS NULL OR ends > %s) ORDER BY id DESC",
                    (now(),))
        keys = ("id", "user_id", "name", "ip", "reason", "banned_by", "created", "ends")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


def setting(db, name: str, default: str = "") -> str:
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT value FROM admin_settings WHERE name = %s", (name,))
        rows = cur.fetchall()
    return rows[0][0] if rows else default


def set_setting(db, name: str, value: str):
    ensure(db)
    with db.cursor() as cur:
        cur.execute("REPLACE INTO admin_settings (name, value) VALUES (%s, %s)", (name, value))


def registration_open(db) -> bool:
    return setting(db, "registration", "open") == "open"


def registration_problem(db, ip: str) -> str | None:
    """Why no new account can be made from this address (None: it can)."""
    if not registration_open(db):
        return "New accounts can't be made right now. Please try again later."
    with db.cursor() as cur:
        cur.execute("SELECT 1 FROM registration_blocks WHERE ip = %s", (ip,))
        if cur.fetchall():
            return "New accounts can't be made from your connection."
    return None


def block_registration(db, ip: str, by: str, reason: str, label: str = ""):
    ensure(db)
    with db.cursor() as cur:
        cur.execute("REPLACE INTO registration_blocks (ip, reason, blocked_by, created) "
                    "VALUES (%s, %s, %s, %s)", (ip, reason[:200], by, now()))
    log(db, by, "block", f"new accounts: {label or 'an address'}", reason)


def unblock_registration(db, ip: str, by: str, label: str = ""):
    with db.cursor() as cur:
        cur.execute("DELETE FROM registration_blocks WHERE ip = %s", (ip,))
    log(db, by, "unblock", f"new accounts: {label or 'an address'}")


def registration_blocks(db) -> list[dict]:
    ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT ip, reason, blocked_by, created FROM registration_blocks "
                    "ORDER BY created DESC")
        return [dict(zip(("ip", "reason", "blocked_by", "created"), r)) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Who may open which page
# ---------------------------------------------------------------------------
def page_key(folder: Path) -> str:
    """'48-examples/50-more/20-tune': a page folder, relative to pages/."""
    try:
        return folder.resolve().relative_to(PAGES_DIR.resolve()).as_posix()
    except ValueError:
        return folder.name


def _page_cfg(folder: Path) -> dict:
    path = folder / "page.toml"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    cached = _toml_cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with path.open("rb") as f:
            cfg = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError):
        cfg = {}
    _toml_cache[path] = (mtime, cfg)
    return cfg


def _group(value) -> str | None:
    value = str(value).strip().lower().rstrip("s")       # ("guests" works too)
    return value if value in RANK else None


def load_overrides(db):
    """Read the Admin page's page settings (once; kept up to date after that)."""
    global _overrides
    if _overrides is not None:
        return
    try:
        ensure(db)
        with db.cursor() as cur:
            cur.execute("SELECT page, access FROM page_access")
            found = {p: a for p, a in cur.fetchall() if a in RANK}
    except Exception as e:                  # (no database: page.toml settings only)
        print(f"page access: no settings from the database ({e}); page.toml only")
        found = {}
    _overrides = found


def access_of(folder: Path, page_file_only: bool = False) -> tuple[str, str]:
    """(lowest group that may open the page, where that comes from)."""
    level, source = DEFAULT_ACCESS, "default"
    root = _group(_page_cfg(PAGES_DIR).get("access", ""))
    if root:
        level, source = root, "pages/page.toml"
    try:
        parts = folder.resolve().relative_to(PAGES_DIR.resolve()).parts
    except ValueError:
        return level, source
    here = PAGES_DIR
    for i, part in enumerate(parts):
        here = here / part
        last = i == len(parts) - 1
        cfg = _page_cfg(here)
        override = None if page_file_only and last else (_overrides or {}).get(page_key(here))
        if override:
            level, source = override, "Admin page"
        elif _group(cfg.get("access", "")):
            level, source = _group(cfg["access"]), "page.toml"
        elif cfg.get("login"):
            level, source = "user", "page.toml (login)"
        elif last and source != "default":
            source = "parent menu"
    return level, source


def may_open(folder: Path, role: str) -> bool:
    return role == "owner" or RANK.get(role, 0) >= RANK[access_of(folder)[0]]


def set_access(db, folder: Path, group: str | None, by: str):
    """The Admin page's setting for a page (None: back to page.toml)."""
    load_overrides(db)
    key = page_key(folder)
    with db.cursor() as cur:
        if group is None:
            cur.execute("DELETE FROM page_access WHERE page = %s", (key,))
            _overrides.pop(key, None)
        else:
            cur.execute("REPLACE INTO page_access (page, access) VALUES (%s, %s)", (key, group))
            _overrides[key] = group
    log(db, by, "pages", key, f"open to {group}" if group else "as page.toml")
    for s in online():
        s.role_changed()                    # (menus may change)


def page_tree() -> list[tuple[int, Path, str]]:
    """Every page folder as (depth, folder, title), in menu order."""
    out = []

    def walk(where: Path, depth: int):
        try:
            folders = sorted((p for p in where.iterdir() if p.is_dir()
                              and not p.name.startswith(("_", "."))), key=lambda p: p.name.lower())
        except OSError:
            return
        for f in folders:
            cfg = _page_cfg(f)
            out.append((depth, f, str(cfg.get("title", title_of(f.name)))))
            walk(f, depth + 1)
    walk(PAGES_DIR, 0)
    return out


# ---------------------------------------------------------------------------
# Who is online (the server adds and removes its Sessions)
# ---------------------------------------------------------------------------
def online_add(session):
    with _lock:
        _online.add(session)


def online_remove(session):
    with _lock:
        _online.discard(session)


def online() -> list:
    """Everyone connected, longest first."""
    with _lock:
        return sorted(_online, key=lambda s: s.connected)


def sessions_of(uid: int = None, name: str = None) -> list:
    out = []
    for s in online():
        if uid is not None and getattr(s, "user_id", None) == uid:
            out.append(s)
        elif name is not None and s.user and s.user.lower() == name.lower():
            out.append(s)
    return out


# ---------------------------------------------------------------------------
# Command line: owners are made here
# ---------------------------------------------------------------------------
def main(args: list[str]):
    import simplenet_apps as apps
    usage = ("usage: python3 simplenet_admin.py roles\n"
             "       python3 simplenet_admin.py role NAME owner|moderator|user")
    db = apps.Database().get()
    if args[:1] == ["roles"]:
        found = staff(db)
        for name, role in found:
            print(f"{role:10} {name}")
        if not found:
            print("No owners or moderators yet. Make one with:  role NAME owner")
        return
    if len(args) == 3 and args[0] == "role":
        acc = account(db, args[1])
        if acc is None:
            raise SystemExit(f"No account called {args[1]!r} (make it on the Login page first).")
        set_role(db, acc["id"], args[2].lower(), from_command_line=True)
        log(db, "(server)", "role", acc["name"], args[2].lower())
        print(f"{acc['name']} is now: {args[2].lower()}")
        return
    raise SystemExit(usage)


if __name__ == "__main__":
    main(sys.argv[1:])
