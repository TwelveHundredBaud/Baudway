"""User names and passwords for Baudway Station.

Visitors register a name and a password on the login page (an app page,
pages/15-login) and log in there; once logged in, every app sees their name
as ctx.user for the rest of the visit. Groups, permissions, bans and who may
open which page are in station_admin.py.

Accounts live in the MariaDB table `users` (made automatically). Passwords
are never stored: only a salted scrypt hash, which is slow to compute on
purpose so a stolen table can't be cracked quickly. The server log never
shows typed passwords.

Note: the line between the C64 and the server is not encrypted, the same as
telnet and the old BBSes. Tell visitors not to reuse a password from
anywhere else.

Apps use these through ctx (see station_apps.py):
    ctx.user                         the logged-in name, or None
    ctx.login(name, password)        None on success, else a message
    ctx.register(name, password)     None on success (and logged in), else a message
    ctx.logout()
"""
import hashlib
import hmac
import secrets
import threading
import time

NAME_MIN, NAME_MAX = 3, 16
PASSWORD_MIN, PASSWORD_MAX = 6, 38            # 38: the longest line a C64 can type
NAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")
RESERVED = {"admin", "administrator", "guest", "root", "server", "simplenet", "baudway", "station", "commuter",
            "sysop", "system"}

# scrypt settings: about 16 MB and a few hundredths of a second per hash
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1

# Wrong passwords: after this many for one name within LOCK_SECONDS, that
# name can't log in until the time is up
MAX_FAILURES, LOCK_SECONDS = 5, 600

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS users (
    id         INT AUTO_INCREMENT PRIMARY KEY,
    name       VARCHAR(16) NOT NULL,
    name_key   VARCHAR(16) NOT NULL UNIQUE,
    password   VARCHAR(255) NOT NULL,
    created    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login DATETIME NULL
) CHARACTER SET utf8mb4
"""

_lock = threading.Lock()
_failures = {}                      # name key -> times of recent wrong passwords
_table_ready = False


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
def name_problem(name: str) -> str | None:
    """Why a name can't be registered (None: it can)."""
    if not NAME_MIN <= len(name) <= NAME_MAX:
        return f"A name must be {NAME_MIN} to {NAME_MAX} characters long."
    if not set(name) <= NAME_CHARS:
        return "A name can only have letters, digits and - _ ."
    if not name[0].isalpha():
        return "A name must start with a letter."
    if name.lower() in RESERVED:
        return "That name is reserved. Please choose another."
    return None


def password_problem(password: str, name: str = "") -> str | None:
    if len(password) < PASSWORD_MIN:
        return f"A password needs at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"A password can have at most {PASSWORD_MAX} characters."
    if name and password.lower() == name.lower():
        return "The password can't be the same as the name."
    return None


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N,
                            r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        test = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                              n=int(n), r=int(r), p=int(p), dklen=len(digest) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(test.hex(), digest)


_DUMMY = hash_password(secrets.token_hex(8))  # for unknown names: same time as a real check


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
def _ready(db):
    global _table_ready
    if not _table_ready:
        with db.cursor() as cur:
            cur.execute(CREATE_TABLE)
        _table_ready = True


def register(db, name: str, password: str) -> str | None:
    """Make an account. None on success, else a message for the visitor."""
    name = name.strip()
    problem = name_problem(name) or password_problem(password, name)
    if problem:
        return problem
    _ready(db)
    hashed = hash_password(password)
    with db.cursor() as cur:
        cur.execute("SELECT 1 FROM users WHERE name_key = %s", (name.lower(),))
        if cur.fetchall():
            return "That name is taken. Please choose another."
        try:
            cur.execute("INSERT INTO users (name, name_key, password) VALUES (%s, %s, %s)",
                        (name, name.lower(), hashed))
        except Exception as e:                # (taken a moment ago by someone else)
            if type(e).__name__ == "IntegrityError":
                return "That name is taken. Please choose another."
            raise
    return None


def verify(db, name: str, password: str) -> tuple[str | None, str | None]:
    """(the name as registered, None) if the password is right, else (None, message)."""
    key = name.strip().lower()
    now = time.monotonic()
    with _lock:
        recent = [t for t in _failures.get(key, []) if now - t < LOCK_SECONDS]
        _failures[key] = recent
        locked = len(recent) >= MAX_FAILURES
    if locked:
        return None, "Too many wrong passwords. Try again in a few minutes."
    _ready(db)
    with db.cursor() as cur:
        cur.execute("SELECT name, password FROM users WHERE name_key = %s", (key,))
        rows = cur.fetchall()
    stored = rows[0][1] if rows else _DUMMY
    if rows and password_matches(password, stored):
        with _lock:
            _failures.pop(key, None)
        with db.cursor() as cur:
            cur.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE name_key = %s",
                        (key,))
        return rows[0][0], None
    if not rows:
        password_matches(password, stored)    # (takes as long as a real check)
    with _lock:
        _failures.setdefault(key, []).append(now)
    time.sleep(1)                             # slows down guessing (only this visitor waits)
    return None, "Wrong name or password."
