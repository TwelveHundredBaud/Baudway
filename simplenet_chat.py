"""The SimpleNet chat engine: IRC-style channels for the Chat page, and chat
rooms inside games.

Rooms
    official   always there, listed first; kept in MariaDB with their recent
               history. Made official with /official by owners and chat admins.
    user       made by anyone with /join newname; gone when the last person
               leaves. The person who made it moderates it, with anyone they /op.
               Can be locked (invite-only) with /lock.
    game       made by a game for one table or match (game_room()); never in
               the channel list, reached only from inside the game. The
               player who started the room moderates it.

Who moderates
    owners, and moderators with chat.mod     every room
    chat.admin (includes chat.mod)           every room, plus /official
    a user or game room's creator and ops    that room

Commands (typed like a message; /help lists them):
    /help [command]   /list   /join name   /leave   /who   /me does something
    /msg name text    /report name reason   /topic text
    ops:   /op /deop /kick /ban /unban /mute /unmute /invite /lock /unlock
           /clear /close
    staff: /official /unofficial

From an app (the Chat page and games use these):

    import simplenet_chat as chat
    room, problem = chat.join(ctx, "lobby")        # join a channel (or make one)
    room = chat.game_room("blackjack:3", "Blackjack table 3", host=ctx.user,
                          page="35-games/10-blackjack", on_kick=kicked)
    chat.enter(ctx, room)                          # into a game room
    note = chat.post(ctx, room, text)              # a message or a /command
    lines = chat.view(ctx, room, rows, width)      # what to show this visitor
    chat.leave(ctx)                                # out of whatever room
    chat.take_note(ctx)                            # "You were kicked from ..." etc.
    chat.system(room, "Dealer wins.")              # a line from the game
    chat.close(room, "The game is over.")          # end a game room

post() returns chat.LEFT when the visitor left the room (/leave, /list,
/close): show your channel list, or the game without chat.
on_kick(name, by, reason) is called when someone is kicked from a game room;
the game can take them out of the game too (or not). Every room's members
are woken (ctx.wake()) when something new is said; call view() in update().
Everyone must be logged in to talk; anyone can read a room they are in.
"""
import re
import threading
import time
from collections import deque

import simplenet_admin as admin
import simplenet_notify as notify
import simplenet_social as social
import simplenet_text as rich

HISTORY = 100                 # lines kept per room (and loaded for official rooms)
LEFT = "\x00left"              # post()'s answer when the visitor left the room (/leave, /list)
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,15}$")

TABLES = [
    """CREATE TABLE IF NOT EXISTS chat_channels (
        name        VARCHAR(16) PRIMARY KEY,
        topic       VARCHAR(100) NOT NULL DEFAULT '',
        flagged_by  VARCHAR(16) NOT NULL DEFAULT '',
        flagged_as  VARCHAR(10) NOT NULL DEFAULT 'owner',
        created     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS chat_lines (
        id      INT AUTO_INCREMENT PRIMARY KEY,
        channel VARCHAR(16) NOT NULL,
        at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        kind    VARCHAR(4) NOT NULL DEFAULT 'say',
        name    VARCHAR(16) NOT NULL,
        text    VARCHAR(200) NOT NULL,
        INDEX by_channel (channel, id)
    ) CHARACTER SET utf8mb4""",
]

# Settings the Chat page sets from its config.toml (configure())
SETTINGS = {"page": "30-communication/20-chat", "channels": ["lobby"], "max_channels": 1, "max_length": 120,
            "min_gap": 1.0, "blocked_words": []}


class Room:
    def __init__(self, name, kind, creator=None, title=None, page=None):
        self.name, self.key, self.kind = name, name.lower(), kind
        self.creator = creator.lower() if creator else None
        self.title = title or f"#{name}"
        self.page = page
        self.topic = ""
        self.ops = set()              # lower-case names
        self.locked = False           # invite-only
        self.invited = set()
        self.muted = set()
        self.bans = {}                # lower name -> time.time() it ends, or None
        self.flagged_as = None        # official: "owner" or "moderator" (who made it official)
        self.lines = deque(maxlen=HISTORY)   # (id, kind, name, text, to)
        self.members = {}             # ctx -> name
        self.on_kick = None           # game rooms

    def names(self):
        return sorted(set(self.members.values()), key=str.lower)


_lock = threading.Lock()
_rooms = {}                           # key -> Room
_where = {}                           # ctx -> Room
_seen = {}                            # ctx -> id of the last line shown
_notes = {}                           # ctx -> a message for them (kicked, closed)
_invites = {}                         # lower name -> {room key}
_last_said = {}                       # lower name -> time.monotonic()
_ids = iter(range(1, 1 << 62))
_loaded = False


def configure(**settings):
    """The Chat page's settings (config.toml): page, channels, max_channels,
    max_length, min_gap, blocked_words."""
    for k, v in settings.items():
        if k in SETTINGS and v is not None:
            SETTINGS[k] = v


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------
def load(db):
    """Official channels from the database (once per server run)."""
    global _loaded
    if _loaded:
        return
    admin.ensure(db)
    with db.cursor() as cur:
        for sql in TABLES:
            cur.execute(sql)
        cur.execute("SELECT name, topic, flagged_as FROM chat_channels")
        rows = cur.fetchall()
        if not rows:                                   # first run: the default channels
            for name in SETTINGS["channels"]:
                cur.execute("INSERT INTO chat_channels (name, flagged_by, flagged_as) "
                            "VALUES (%s, 'server', 'owner')", (name,))
            rows = [(n, "", "owner") for n in SETTINGS["channels"]]
        history = {}
        for name, _, _ in rows:
            cur.execute("SELECT kind, name, text FROM chat_lines WHERE channel = %s "
                        "ORDER BY id DESC LIMIT %s", (name, HISTORY))
            history[name] = list(reversed(cur.fetchall()))
    with _lock:
        if _loaded:
            return
        for name, topic, flagged in rows:
            r = Room(name, "official", page=SETTINGS["page"])
            r.topic, r.flagged_as = topic, flagged
            for kind, who, text in history[name]:
                r.lines.append((next(_ids), kind, who, text, None))
            _rooms[r.key] = r
        _loaded = True


def channels(db) -> list:
    """The channel list: official channels, then user channels (game rooms
    never appear)."""
    load(db)
    with _lock:
        rooms = [r for r in _rooms.values() if r.kind != "game"]
    return sorted(rooms, key=lambda r: (r.kind != "official", r.key))


def find(name: str):
    with _lock:
        return _rooms.get(name.lstrip("#").lower())


def current(ctx):
    with _lock:
        return _where.get(ctx)


def invites_for(name: str | None) -> list:
    if not name:
        return []
    with _lock:
        keys = _invites.get(name.lower(), set())
        return [_rooms[k] for k in sorted(keys) if k in _rooms]


def game_room(key: str, title: str, host: str | None, page: str | None = None,
              on_kick=None):
    """A game's own chat room (made on first call, the same room after that).
    host moderates it; on_kick(name, by, reason) runs when someone is kicked."""
    k = f"game:{key}".lower()
    with _lock:
        r = _rooms.get(k)
        if r is None:
            r = Room(f"game:{key}", "game", creator=host, title=title, page=page)
            _rooms[k] = r
        r.on_kick = on_kick
        return r


def close(room, reason: str = ""):
    """End a room: everyone in it is taken out (with reason as their note)."""
    with _lock:
        _rooms.pop(room.key, None)
        out = list(room.members)
        for ctx in out:
            _where.pop(ctx, None)
            _notes[ctx] = reason or f"{room.title} was closed."
        room.members.clear()
        for keys in _invites.values():
            keys.discard(room.key)
    for ctx in out:
        ctx.wake()


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------
def _add(room, kind, name, text, to=None, db=None, exclude=None):
    """Add a line and wake the room (all but exclude). to: lower-case names
    it is for (None: everyone)."""
    with _lock:
        room.lines.append((next(_ids), kind, name, text, to))
        wake = [c for c, n in room.members.items()
                if c is not exclude and (to is None or n.lower() in to)]
    if db is not None and room.kind == "official" and kind in ("say", "me"):
        try:
            with db.cursor() as cur:
                cur.execute("INSERT INTO chat_lines (channel, kind, name, text) "
                            "VALUES (%s, %s, %s, %s)", (room.name, kind, name, text[:200]))
                if cur.lastrowid and cur.lastrowid % 50 == 0:      # (trim now and then)
                    cur.execute("DELETE FROM chat_lines WHERE channel = %s AND id < %s",
                                (room.name, cur.lastrowid - 5 * HISTORY))
        except Exception:
            pass
    for c in wake:
        c.wake()


def system(room, text: str):
    """A line from the game or the server, for everyone in the room."""
    _add(room, "sys", "", text)


def _info(ctx, room, text):
    """A line only this visitor sees (command answers)."""
    if room is not None and ctx.user:
        _add(room, "info", "", text, to={ctx.user.lower()}, exclude=ctx)
    else:
        with _lock:
            _notes[ctx] = text


def view(ctx, room, rows: int, width: int) -> list:
    """The newest lines this visitor may see, wrapped to width, at most rows."""
    me = (ctx.user or "").lower()
    hidden = _hidden(ctx)
    with _lock:
        lines = [l for l in room.lines if (l[4] is None or me in l[4])
                 and not (l[1] in ("say", "me", "msg") and l[2].lower() in hidden)]
        if lines:
            _seen[ctx] = lines[-1][0]
    out = []
    for _, kind, name, text, to in lines[-rows:]:
        if kind == "say":
            first = f"{name}: {text}"
        elif kind == "me":
            first = f"* {name} {text}"
        elif kind == "msg":
            first = f"*{name}* {text}"
        else:
            first = f"* {text}" if kind == "sys" else f"- {text}"
        out += _wrap(first, width)
    return out[-rows:]


def new_lines(ctx, room) -> int:
    """How many lines from others arrived since view() last ran for ctx."""
    me = (ctx.user or "").lower()
    hidden = _hidden(ctx)
    with _lock:
        last = _seen.get(ctx, 0)
        return sum(1 for l in room.lines if l[0] > last and l[1] in ("say", "me", "msg")
                   and l[2].lower() != me and l[2].lower() not in hidden
                   and (l[4] is None or me in l[4]))


def _hidden(ctx) -> set:
    """Names whose lines this visitor doesn't see (people they blocked)."""
    try:
        return social.blocked_names(ctx.db, ctx.user) if ctx.user else set()
    except Exception:
        return set()


def take_note(ctx) -> str | None:
    """A message for this visitor from the engine (kicked, room closed...)."""
    with _lock:
        return _notes.pop(ctx, None)


def _wrap(text, width):
    if rich.has_codes(text):                         # (£ colour codes: they carry on)
        return rich.wrap(text, width)
    words, lines, line = text.split(" "), [], ""
    for w in words:
        while len(w) > width:
            if line:
                lines.append(line)
                line = ""
            lines.append(w[:width])
            w = w[width:]
        if line and len(line) + 1 + len(w) > width:
            lines.append(line)
            line = "  " + w
        else:
            line = f"{line} {w}" if line else w
    return lines + ([line] if line else [])


# ---------------------------------------------------------------------------
# Joining and leaving
# ---------------------------------------------------------------------------
def _staff(ctx) -> str | None:
    """"owner", "admin" (chat.admin) or "mod" (chat.mod), or None."""
    if ctx.role == "owner":
        return "owner"
    if ctx.role != "moderator":
        return None
    if ctx.can("chat.admin"):
        return "admin"
    return "mod" if ctx.can("chat.mod") else None


def _is_op(ctx, room) -> bool:
    if _staff(ctx):
        return True
    me = (ctx.user or "").lower()
    return room.kind in ("user", "game") and bool(me) and (me == room.creator or me in room.ops)


def _banned(room, name) -> bool:
    until = room.bans.get(name.lower(), 0)
    if until == 0:
        return False
    if until is not None and until < time.time():
        room.bans.pop(name.lower(), None)
        return False
    return True


def _bad_name(name):
    if not NAME_RE.match(name):
        return "Channel names: 2-16 letters, digits, - or _."
    low = name.lower()
    if low.startswith("game") or any(w.lower() in low for w in SETTINGS["blocked_words"]):
        return "That name isn't allowed."
    return None


def join(ctx, name: str):
    """Join a channel, making a user channel if there is none by that name.
    Returns (room, None) or (None, why not)."""
    if not ctx.user:
        return None, "Log in to chat."
    name = name.strip().lstrip("#")
    load(ctx.db)
    me = ctx.user.lower()
    with _lock:
        room = _rooms.get(name.lower())
    if room is None:
        problem = _bad_name(name)
        if problem:
            return None, problem
        with _lock:
            mine = sum(1 for r in _rooms.values() if r.kind == "user" and r.creator == me)
        if mine >= int(SETTINGS["max_channels"]) and not _staff(ctx):
            return None, "You already have a channel open."
        with _lock:
            room = _rooms.get(name.lower())
            if room is None:
                room = Room(name, "user", creator=me, page=SETTINGS["page"])
                _rooms[room.key] = room
    elif room.kind == "game":
        return None, "No channel by that name."
    if room.locked and me not in room.invited and me != room.creator and not _staff(ctx):
        return None, f"#{room.name} is invite-only."
    problem = enter(ctx, room)
    return (None, problem) if problem else (room, None)


def enter(ctx, room) -> str | None:
    """Put a visitor into a room (a game room, or after join's checks). They
    leave any room they were in. Returns why not (banned from it), or None."""
    if ctx.user and _banned(room, ctx.user) and not _staff(ctx):
        return f"You are banned from {room.title}."
    leave(ctx)
    with _lock:
        room.members[ctx] = ctx.user or "(guest)"
        _where[ctx] = room
        if ctx.user:
            _invites.get(ctx.user.lower(), set()).discard(room.key)
        _seen[ctx] = room.lines[-1][0] if room.lines else 0
    if ctx.user:
        _add(room, "sys", "", f"{ctx.user} joined", exclude=ctx)
    return None


def leave(ctx, quiet: bool = False):
    """Take a visitor out of their room. An empty user channel goes."""
    with _lock:
        room = _where.pop(ctx, None)
        if room is None:
            return
        name = room.members.pop(ctx, None)
        _seen.pop(ctx, None)
        gone = room.kind == "user" and not room.members
        if gone:
            _rooms.pop(room.key, None)
            for keys in _invites.values():
                keys.discard(room.key)
    if not gone and name and ctx.user and not quiet:
        _add(room, "sys", "", f"{name} left")


# ---------------------------------------------------------------------------
# Talking
# ---------------------------------------------------------------------------
def post(ctx, room, text: str) -> str | None:
    """A line typed in a room: a message, or a /command. Returns a short note
    for the visitor (or None)."""
    text = " ".join(text.split())
    if not text:
        return None
    if room is None or current(ctx) is not room:
        return "You're not in that room."
    if text.startswith("/"):
        return command(ctx, room, text)
    if not ctx.user:
        return "Log in to talk."
    me = ctx.user.lower()
    if me in room.muted:
        return "You are muted here."
    now = time.monotonic()
    with _lock:
        if now - _last_said.get(me, -1e9) < float(SETTINGS["min_gap"]):
            return "Slow down a little!"
        _last_said[me] = now
    text = text[:int(SETTINGS["max_length"])]
    _add(room, "say", ctx.user, text, db=ctx.db, exclude=ctx)
    _mentions(ctx, room, text)
    return None


def _mentions(ctx, room, text):
    """@name: a chat notice for someone online who isn't in this room."""
    names = {m.lower() for m in re.findall(r"@([A-Za-z][A-Za-z0-9_.-]{2,15})", text)}
    if not names:
        return
    here = {n.lower() for n in room.names()}
    for s in admin.online():
        if s.user and s.user.lower() in names and s.user.lower() not in here:
            names.discard(s.user.lower())
            if social.may_contact(ctx.db, ctx.user, s.user):
                continue
            notify.send(s.user, "chat", f"{ctx.user} in {room.title}: {text}",
                        sender=ctx.user, page=room.page)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
HELP = {
    "help": ("/help [command]", "the commands, or one in detail"),
    "list": ("/list", "back to the channel list"),
    "join": ("/join name", "join a channel (new name: make one)"),
    "leave": ("/leave", "leave this room"),
    "who": ("/who", "who is here (@ = moderator)"),
    "me": ("/me text", "an action: * you text"),
    "msg": ("/msg name text", "a private message"),
    "report": ("/report name reason", "report someone to the staff"),
    "topic": ("/topic text", "set the topic (ops)"),
    "op": ("/op name", "make someone a moderator here"),
    "deop": ("/deop name", "take that away"),
    "kick": ("/kick name reason", "put someone out of the room"),
    "ban": ("/ban name minutes", "kick and keep out (0: for good)"),
    "unban": ("/unban name", "let them back in"),
    "mute": ("/mute name", "stop someone talking here"),
    "unmute": ("/unmute name", "let them talk again"),
    "invite": ("/invite name", "invite someone (a notice)"),
    "lock": ("/lock", "invite-only"),
    "unlock": ("/unlock", "open to everyone again"),
    "clear": ("/clear", "clear the room's history"),
    "close": ("/close", "close this channel"),
    "official": ("/official", "make this channel official"),
    "unofficial": ("/unofficial", "make it a user channel again"),
}
EVERYONE = ("help", "list", "join", "leave", "who", "me", "msg", "report")
OPS = ("topic", "op", "deop", "kick", "ban", "unban", "mute", "unmute", "invite", "lock",
       "unlock", "clear", "close")
STAFF = ("official", "unofficial")


def _available(ctx, room) -> list:
    out = list(EVERYONE)
    if _is_op(ctx, room):
        out += [c for c in OPS if not (room.kind == "game" and c in ("close", "lock", "unlock",
                                                                    "invite"))]
    if _staff(ctx) in ("owner", "admin") and room.kind != "game":
        out += STAFF
    return out


def command(ctx, room, text: str) -> str | None:
    word, _, rest = text[1:].partition(" ")
    cmd, rest = word.lower(), rest.strip()
    if cmd not in HELP:
        return f"No command /{cmd[:12]}. Try /help."
    if cmd not in _available(ctx, room):
        if room.kind == "game" and cmd in ("close", "lock", "unlock", "invite", "official",
                                           "unofficial"):
            return f"/{cmd} isn't used in game rooms."
        return f"/{cmd} is for moderators here."
    return COMMANDS[cmd](ctx, room, rest)


def _c_help(ctx, room, rest):
    if rest.lstrip("/").lower() in HELP:
        usage, what = HELP[rest.lstrip("/").lower()]
        _info(ctx, room, f"{usage}: {what}")
        return None
    names = " ".join("/" + c for c in _available(ctx, room))
    _info(ctx, room, names + " (/help name for one)")
    return None


def _c_list(ctx, room, rest):
    leave(ctx)
    return LEFT                                     # (the Chat page shows the list)


def _c_join(ctx, room, rest):
    if room.kind == "game":
        return "Use the Chat page for channels."
    if not rest:
        return "Which channel? /join name"
    new, problem = join(ctx, rest.split()[0])
    return problem


def _c_leave(ctx, room, rest):
    leave(ctx)
    return LEFT


def _c_who(ctx, room, rest):
    names = []
    for n in room.names():
        op = n.lower() == room.creator or n.lower() in room.ops
        names.append(("@" if op else "") + n)
    _info(ctx, room, f"{len(names)} here: " + ", ".join(names))
    return None


def _c_me(ctx, room, rest):
    if not rest or not ctx.user:
        return None
    if ctx.user.lower() in room.muted:
        return "You are muted here."
    _add(room, "me", ctx.user, rest[:int(SETTINGS["max_length"])], db=ctx.db, exclude=ctx)
    return None


def _target(rest):
    name, _, more = rest.partition(" ")
    return name.strip().lstrip("@"), more.strip()


def _c_msg(ctx, room, rest):
    name, text = _target(rest)
    if not ctx.user:
        return "Log in to send messages."
    if not name or not text:
        return "/msg name text"
    if name.lower() == ctx.user.lower():
        return "That's you!"
    problem = social.may_contact(ctx.db, ctx.user, name)
    if problem:
        return problem
    with _lock:
        theirs = [(c, r) for c, r in _where.items() if (c.user or "").lower() == name.lower()]
    who = {name.lower(), ctx.user.lower()}
    if theirs:                                        # in a room: there, privately
        seen = set()
        for c, r in theirs:
            if r.key not in seen:
                seen.add(r.key)
                _add(r, "msg", ctx.user, text, to={name.lower()})
        _add(room, "info", "", f"-> {theirs[0][0].user}: {text}", to={ctx.user.lower()},
             exclude=ctx)
        return None
    if not any(s.user and s.user.lower() == name.lower() for s in admin.online()):
        return f"{name} isn't online."
    notify.send(name, "note", f"{ctx.user}: {text}", sender=ctx.user)   # (elsewhere: a note)
    _info(ctx, room, f"-> {name} (as a note): {text}")
    return None


def _c_report(ctx, room, rest):
    name, reason = _target(rest)
    if not name or not reason:
        return "/report name reason"
    said = [l for l in room.lines if l[1] in ("say", "me") and l[2].lower() == name.lower()]
    context = f"{said[-1][2]}: {said[-1][3]}" if said else ""
    return admin.report(ctx.db, ctx.user or "", name, reason, context, f"chat {room.title}")


def _c_topic(ctx, room, rest):
    room.topic = rest[:100]
    if room.kind == "official":
        with ctx.db.cursor() as cur:
            cur.execute("UPDATE chat_channels SET topic = %s WHERE name = %s",
                        (room.topic, room.name))
    system(room, f"{ctx.user} set the topic: {room.topic or '(none)'}")
    return None


def _protected(ctx, room, name) -> str | None:
    """Why ctx may not act on name in room (None: may)."""
    acc = admin.account(ctx.db, name)
    if acc is None:
        return f"No account called {name[:16]}."
    if ctx.user and acc["name"].lower() == ctx.user.lower():
        return "That's you!"
    me_staff = _staff(ctx)
    if acc["role"] in ("moderator", "owner"):
        if not me_staff or not admin.outranks(ctx.role, acc["role"]):
            return f"You can't do that to {acc['name']}."
    return None


def _c_op(ctx, room, rest):
    name = _target(rest)[0]
    if not name:
        return "/op name"
    if room.kind == "official":
        return "Official channels are moderated by the staff."
    room.ops.add(name.lower())
    system(room, f"{ctx.user} made {name} a moderator here")
    return None


def _c_deop(ctx, room, rest):
    name = _target(rest)[0]
    if name.lower() == room.creator:
        return "They made the room."
    room.ops.discard(name.lower())
    system(room, f"{ctx.user} took {name}'s moderator rights here")
    return None


def _kick(ctx, room, name, reason, verb="kicked"):
    with _lock:
        out = [c for c, n in room.members.items() if n.lower() == name.lower()]
        for c in out:
            room.members.pop(c, None)
            _where.pop(c, None)
            _notes[c] = f"You were {verb} from {room.title} by {ctx.user}" + (
                f": {reason}" if reason else ".")
    for c in out:
        c.wake()
    system(room, f"{ctx.user} {verb} {name}" + (f": {reason}" if reason else ""))
    if _staff(ctx) and room.kind == "official":
        admin.log(ctx.db, ctx.user, f"chat {verb}", f"{name} in {room.title}", reason)
    if room.kind == "game" and room.on_kick:
        try:
            room.on_kick(name, ctx.user, reason)
        except Exception as e:
            ctx.log(f"on_kick: {e}")
    return out


def _c_kick(ctx, room, rest):
    name, reason = _target(rest)
    if not name:
        return "/kick name reason"
    problem = _protected(ctx, room, name)
    if problem:
        return problem
    if not _kick(ctx, room, name, reason):
        return f"{name} isn't here."
    return None


def _c_ban(ctx, room, rest):
    name, more = _target(rest)
    if not name:
        return "/ban name minutes"
    problem = _protected(ctx, room, name)
    if problem:
        return problem
    try:
        minutes = int(more.split()[0]) if more else 0
    except ValueError:
        return "/ban name minutes (0: for good)"
    room.bans[name.lower()] = time.time() + minutes * 60 if minutes > 0 else None
    _kick(ctx, room, name, f"banned {f'for {minutes} min' if minutes else 'for good'}",
          verb="banned")
    return None


def _c_unban(ctx, room, rest):
    name = _target(rest)[0]
    if room.bans.pop(name.lower(), 0) == 0:
        return f"{name} isn't banned here."
    _info(ctx, room, f"{name} may come back.")
    return None


def _c_mute(ctx, room, rest):
    name = _target(rest)[0]
    problem = _protected(ctx, room, name) if name else "/mute name"
    if problem:
        return problem
    room.muted.add(name.lower())
    system(room, f"{ctx.user} muted {name}")
    return None


def _c_unmute(ctx, room, rest):
    name = _target(rest)[0]
    room.muted.discard(name.lower())
    system(room, f"{ctx.user} let {name} talk again")
    return None


def _c_invite(ctx, room, rest):
    name = _target(rest)[0]
    if not name:
        return "/invite name"
    acc = admin.account(ctx.db, name)
    if acc is None:
        return f"No account called {name[:16]}."
    problem = social.may_contact(ctx.db, ctx.user, acc["name"])
    if problem:
        return problem
    room.invited.add(acc["name"].lower())
    with _lock:
        _invites.setdefault(acc["name"].lower(), set()).add(room.key)
    notify.send(acc["name"], "chat", f"{ctx.user} invites you to #{room.name}",
                sender=ctx.user, page=room.page, key=f"chat-invite:{room.key}")
    _info(ctx, room, f"Invited {acc['name']}.")
    return None


def _c_lock(ctx, room, rest):
    if room.kind != "user":
        return "Only user channels can be invite-only."
    room.locked = True
    system(room, f"{ctx.user} made #{room.name} invite-only")
    return None


def _c_unlock(ctx, room, rest):
    room.locked = False
    system(room, f"{ctx.user} opened #{room.name} to everyone")
    return None


def _c_clear(ctx, room, rest):
    with _lock:
        room.lines.clear()
    if room.kind == "official":
        with ctx.db.cursor() as cur:
            cur.execute("DELETE FROM chat_lines WHERE channel = %s", (room.name,))
        if _staff(ctx):
            admin.log(ctx.db, ctx.user, "chat clear", room.title, "")
    system(room, f"{ctx.user} cleared the history")
    return None


def _c_close(ctx, room, rest):
    staff = _staff(ctx)
    if room.kind == "official":
        if staff == "owner" or (staff == "admin" and room.flagged_as != "owner"):
            with ctx.db.cursor() as cur:
                cur.execute("DELETE FROM chat_channels WHERE name = %s", (room.name,))
                cur.execute("DELETE FROM chat_lines WHERE channel = %s", (room.name,))
            admin.log(ctx.db, ctx.user, "chat close", room.title, rest)
        else:
            return "Only owners (or chat admins) can close this one."
    elif room.kind == "user" and staff:
        admin.log(ctx.db, ctx.user, "chat close", room.title, rest)
    close(room, f"{room.title} was closed by {ctx.user}." + (f" {rest}" if rest else ""))
    return LEFT


def _c_official(ctx, room, rest):
    if room.kind == "official":
        return "It is already official."
    room.kind = "official"
    room.flagged_as = "owner" if ctx.role == "owner" else "moderator"
    room.creator, room.ops, room.locked = None, set(), False
    with ctx.db.cursor() as cur:
        cur.execute("REPLACE INTO chat_channels (name, topic, flagged_by, flagged_as) "
                    "VALUES (%s, %s, %s, %s)", (room.name, room.topic, ctx.user, room.flagged_as))
    admin.log(ctx.db, ctx.user, "chat official", room.title, "")
    system(room, f"{ctx.user} made #{room.name} an official channel")
    return None


def _c_unofficial(ctx, room, rest):
    if room.kind != "official":
        return "It isn't official."
    if _staff(ctx) != "owner" and room.flagged_as == "owner":
        return "An owner made it official: only owners can change that."
    room.kind, room.flagged_as, room.creator = "user", None, ctx.user.lower()
    with ctx.db.cursor() as cur:
        cur.execute("DELETE FROM chat_channels WHERE name = %s", (room.name,))
    admin.log(ctx.db, ctx.user, "chat unofficial", room.title, "")
    system(room, f"{ctx.user} made #{room.name} a user channel")
    return None


COMMANDS = {"help": _c_help, "list": _c_list, "join": _c_join, "leave": _c_leave,
            "who": _c_who, "me": _c_me, "msg": _c_msg, "report": _c_report,
            "topic": _c_topic, "op": _c_op, "deop": _c_deop, "kick": _c_kick,
            "ban": _c_ban, "unban": _c_unban, "mute": _c_mute, "unmute": _c_unmute,
            "invite": _c_invite, "lock": _c_lock, "unlock": _c_unlock, "clear": _c_clear,
            "close": _c_close, "official": _c_official, "unofficial": _c_unofficial}
