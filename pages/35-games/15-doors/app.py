"""Doors: door games run on the server, shown on the C64.

The doors are listed one per file in doors/ (copy doors/_template.toml),
or as [[door]] entries in config.toml. The list opens with
Search, Alphabetic and Genre; picking a game shows its info screen, P plays.
While a door runs it gets the screen: the server keeps a copy of the door's
terminal (simplenet_doors.Terminal) and sends only what changed, keys go
straight to the door. <- brings the menu back with the door still running
(F returns to it); going to another page ends it.

The wide screen (80 columns) is the wide80 module on a C64; the web client
draws it itself from the same commands (ctx.web_send).

Door time is counted per member per day (minutes_per_day, all doors
together) in the door_time table.
"""
import shutil
import threading
import time
import tomllib
from datetime import date
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_doors as doors
import simplenet_modules as modules
import simplenet_social as social

FOLDER = Path(__file__).parent
GAMES = FOLDER / "doors"      # one .toml file per door game
ROWS = 22                     # door rows on the C64 (row 23: the status line)
WIDE = "wide80.prg"           # the 80-column module (modules/wide80)
WIDE_ABOUT = ("Shows 80-column door games on the C64's bitmap screen. F5 "
              "scrolls back; F7 switches between it and half view.")
PAGE_LINES = 11               # 40 columns: scrollback moves half a screen at a time
VICDOOR = "vicdoor.prg"       # the VIC-20's door window (modules/vicdoor)
VIC_ROWS = 19                 # VIC-20: door rows (then the status line, then typing)
LEVELS = {"guest": 10, "user": 30, "moderator": 80, "owner": 100}
ROLES = ["guest", "user", "moderator", "owner"]

TABLES = ["""CREATE TABLE IF NOT EXISTS door_time (
    user_id INT NOT NULL,
    day     VARCHAR(10) NOT NULL,
    seconds INT NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
)""", """CREATE TABLE IF NOT EXISTS door_prefs (
    user_id INT PRIMARY KEY,
    wide    BOOLEAN NOT NULL DEFAULT FALSE
)"""]

_lock = threading.Lock()
_ready = False
_catalog = (None, [])         # (the [[door]] entries it was made from, the doors)


# ---------------------------------------------------------------------------
# Settings, the door list, the time table
# ---------------------------------------------------------------------------
def _setting(ctx, name, default):
    try:
        return type(default)(ctx.config.get(name, default))
    except (TypeError, ValueError):
        return default


def _doors(ctx) -> list[dict]:
    """Every door: one .toml file each in doors/ (files starting with _ are
    left out: _template.toml), and any [[door]] entries in config.toml."""
    global _catalog
    files = sorted(p for p in GAMES.glob("*.toml") if not p.name.startswith("_"))
    key = (repr(ctx.config.get("door", [])), tuple((p.name, p.stat().st_mtime) for p in files))
    with _lock:
        if _catalog[0] == key:                   # (checked, and logged, once per change)
            return _catalog[1]
        entries = list(ctx.config.get("door", []))
        for p in files:
            try:
                with p.open("rb") as f:
                    entries.append(tomllib.load(f))
            except (OSError, tomllib.TOMLDecodeError) as e:
                ctx.log(f"doors: {p.name}: {e} (left out)")
        _catalog = (key, doors.load_catalog(entries, ctx.log))
        return _catalog[1]


def _visible(ctx) -> list[dict]:
    """The doors this visitor may play."""
    mine = ROLES.index(ctx.role) if ctx.role in ROLES else 0
    out = []
    for d in _doors(ctx):
        if ctx.computer == "vic20" and d.get("vic20") is False:
            continue                             # (vic20 = false: not on the VIC-20)
        need = str(d.get("access", "user"))
        if mine >= (ROLES.index(need) if need in ROLES else 1):
            out.append(d)
    return out


def _door(ctx, short):
    return next((d for d in _visible(ctx) if d["shortname"] == short), None)


def _ensure(db):
    global _ready
    if not _ready:
        with _lock, db.cursor() as cur:
            for sql in TABLES:
                cur.execute(sql)
            _ready = True


def _used_today(ctx) -> int:
    """Seconds of door time this visitor has had today."""
    acc = admin.account(ctx.db, ctx.user)
    if not acc:
        return 0
    _ensure(ctx.db)
    with ctx.db.cursor() as cur:
        cur.execute("SELECT seconds FROM door_time WHERE user_id = %s AND day = %s",
                    (acc["id"], date.today().isoformat()))
        row = cur.fetchone()
    return int(row[0]) if row else 0


def _add_time(ctx, seconds: int):
    acc = admin.account(ctx.db, ctx.user)
    if not acc or seconds <= 0:
        return
    _ensure(ctx.db)
    day = date.today().isoformat()
    with _lock, ctx.db.cursor() as cur:
        cur.execute("SELECT seconds FROM door_time WHERE user_id = %s AND day = %s",
                    (acc["id"], day))
        row = cur.fetchone()
        cur.execute("REPLACE INTO door_time (user_id, day, seconds) VALUES (%s, %s, %s)",
                    (acc["id"], day, (int(row[0]) if row else 0) + int(seconds)))


def _wide_on(ctx) -> bool:
    """The member's wide screen setting (W on an 80-column door's screen)."""
    acc = admin.account(ctx.db, ctx.user) if ctx.user else None
    if not acc:
        return False
    try:
        _ensure(ctx.db)
        with ctx.db.cursor() as cur:
            cur.execute("SELECT wide FROM door_prefs WHERE user_id = %s", (acc["id"],))
            row = cur.fetchone()
        return bool(row and row[0])
    except Exception as e:
        ctx.log(f"doors: door_prefs: {e}")
        return False


def _set_wide(ctx, on: bool):
    acc = admin.account(ctx.db, ctx.user)
    if acc:
        _ensure(ctx.db)
        with ctx.db.cursor() as cur:
            cur.execute("REPLACE INTO door_prefs (user_id, wide) VALUES (%s, %s)",
                        (acc["id"], bool(on)))


def _wide_ok(ctx, d) -> bool:
    """This door can use the wide screen here: an 80-column door, and the
    web client or a C64 with the module built (wide80.prg in this folder or
    pages/_shared)."""
    return (d["mode"] in ("half", "wrap") and ctx.computer == "c64"
            and (ctx.web or (FOLDER / WIDE).is_file() or modules.find_shared(WIDE) is not None))


def _wide_here(ctx) -> bool:
    """The wide screen is ready to draw: the web client, or wide80 running."""
    return ctx.web or ctx.module_name == WIDE


def _wide_send(ctx, data: bytes):
    """wide80 commands: to the module, or to the web client (which draws
    them itself; leaving the page turns its wide screen off)."""
    if ctx.web:
        ctx.web_send("wide80", data, away=bytes([doors.CMD_OFF, doors.CMD_END]))
    else:
        ctx.module_send(0, data)


def _minutes_left(ctx) -> int | None:
    """Door minutes left today, or None (no daily limit)."""
    per_day = _setting(ctx, "minutes_per_day", 60)
    if per_day <= 0:
        return None
    try:
        used = _used_today(ctx)
    except Exception as e:
        ctx.log(f"doors: door time: {e}")
        used = 0
    return max(0, per_day - used // 60)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    ctx.state.update(view="home", stack=[])
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"doors database: {e}")
    show(ctx)


def leave(ctx):
    _finish(ctx, None)


def resume(ctx):
    """Back from the notices panel (F4): draw everything again."""
    run = ctx.state.get("run")
    if run and ctx.is_fullscreen:
        return _redraw_door(ctx)
    show(ctx)


def update(ctx):
    run = ctx.state.get("run")
    if run is None:
        return show(ctx)
    why = _check(ctx, run)
    if why:
        return _finish(ctx, why)
    if ctx.is_fullscreen:
        _draw_door(ctx)


def menu(ctx):
    """<- : the menu is back. A running door carries on; F returns to it."""
    run = ctx.state.get("run")
    if run:
        if run["wide"] and _wide_here(ctx):
            _wide_send(ctx, bytes([doors.CMD_OFF, doors.CMD_END]))
        elif ctx.module_name == VICDOOR:
            ctx.module_send(0, bytes([doors.CMD_OFF, doors.CMD_END]))
        run["view"].forget()
        if ctx.game:
            ctx.game.clear("black")
        ctx.box()
    show(ctx)


def module(ctx, text):
    """From wide80: "SB k row" asks for history line k (scrollback)."""
    run = ctx.state.get("run")
    words = text.split()
    if run and run["wide"] and words[:1] == ["SB"] and len(words) == 3:
        try:
            k, row = int(words[1]), int(words[2])
        except ValueError:
            return
        with run["proc"].lock:
            data = run["wv"].line(k, row)
        if data:
            _wide_send(ctx, data)


def line(ctx, text):
    st = ctx.state
    run = st.get("run")
    if run and run.get("vic"):                   # VIC-20 line mode: the line to the door
        return _vic_line(ctx, run, text)
    if st.pop("step", None) == "search":
        text = " ".join(text.split())
        if not text:
            return show(ctx)
        found = doors.search(_visible(ctx), text)
        if len(found) == 1:
            return _open(ctx, "info", door=found[0]["shortname"])
        if not found:
            return show(ctx, f"No door starts with {text[:20]!r}.")
        return _open(ctx, "list", title=f"Search: {text[:20]}",
                     shorts=[d["shortname"] for d in found])
    show(ctx)


def cancel(ctx):
    run = ctx.state.get("run")
    if run and run.get("vic"):                   # RUN/STOP while typing: key mode
        run["line"] = False
        return _draw_door(ctx)
    ctx.state.pop("step", None)
    show(ctx)


def key(ctx, key):
    st = ctx.state
    run = st.get("run")
    if run:
        if not ctx.is_fullscreen:                # (the menu is showing)
            if key.lower() == "f":
                ctx.fullscreen(True)
                return _redraw_door(ctx)
            return show(ctx)
        return _door_key(ctx, run, key)
    k = key.lower()
    view = st.get("view", "home")
    if k in apps.cursor_keys(ctx):
        v = apps.cursor_key(ctx, f"cur:{view}:{st.get('title') or ''}", k)
        if v is not None:
            return _pick(ctx, v)
        return show(ctx)
    if k == "b" and st["stack"]:
        return _back(ctx)
    if view == "home" and k in ("s", "a", "g"):
        return _pick(ctx, {"s": ("search",), "a": ("letters",), "g": ("genres",)}[k])
    if view == "info" and k == "p":
        return _play(ctx)
    if view == "info" and k == "w":
        d = _door(ctx, st.get("door"))
        if d and _wide_ok(ctx, d) and ctx.user:
            try:
                _set_wide(ctx, not _wide_on(ctx))
            except Exception as e:
                ctx.log(f"doors: door_prefs: {e}")
        return show(ctx)
    if k == "s" and view != "info":
        return _pick(ctx, ("search",))
    show(ctx)


# ---------------------------------------------------------------------------
# Moving between the lists
# ---------------------------------------------------------------------------
def _open(ctx, view, **data):
    st = ctx.state
    st["stack"].append({k: st.get(k) for k in ("view", "title", "shorts", "door", "letter")})
    st.update(view=view, **data)
    apps.cursor_reset(ctx, f"cur:{view}:{st.get('title') or ''}")
    show(ctx)


def _back(ctx):
    st = ctx.state
    st.update(st["stack"].pop())
    show(ctx)


def _pick(ctx, v):
    kind = v[0]
    if kind == "search":
        ctx.state["step"] = "search"
        return ctx.ask("Door name, short name, or its first letters:", 30)
    if kind == "letters":
        letters = sorted({d["alpha"][:1].upper() for d in _visible(ctx)})
        if len(letters) == 1:                     # (one choice: skip the step)
            return _pick(ctx, ("letter", letters[0]))
        return _open(ctx, "letters", title="Alphabetic")
    if kind == "letter":
        pairs = sorted({d["alpha"] for d in _visible(ctx) if d["alpha"][:1].upper() == v[1]})
        if len(pairs) == 1:
            return _pick(ctx, ("pair", pairs[0]))
        return _open(ctx, "pairs", title=f"Alphabetic: {v[1]}", letter=v[1])
    if kind == "pair":
        found = [d for d in _visible(ctx) if d["alpha"] == v[1]]
        if len(found) == 1:
            return _open(ctx, "info", door=found[0]["shortname"])
        return _open(ctx, "list", title=f"Alphabetic: {v[1]}",
                     shorts=[d["shortname"] for d in found])
    if kind == "genres":
        return _open(ctx, "genres", title="Genres")
    if kind == "genre":
        found = [d for d in _visible(ctx) if v[1] in d["genres"]]
        if len(found) == 1:
            return _open(ctx, "info", door=found[0]["shortname"])
        return _open(ctx, "list", title=v[1], shorts=[d["shortname"] for d in found])
    if kind == "door":
        return _open(ctx, "info", door=v[1])
    show(ctx)


# ---------------------------------------------------------------------------
# Drawing the lists
# ---------------------------------------------------------------------------
def show(ctx, note=None):
    st = ctx.state
    note = note or st.pop("note", None)
    if st.get("run"):
        return _show_running(ctx, note)
    if not doors.HAVE_PTY:
        return ctx.show("DOORS\n\nDoors need a Linux server: this one can't run them.")
    view = st.get("view", "home")
    visible = _visible(ctx)
    title = st.get("title") or ""
    cur = f"cur:{view}:{title}"
    back = "B back" if st["stack"] else ""
    rw = ctx.width if ctx.is_fullscreen else ctx.width - 1
    if view == "info":
        return _show_info(ctx, note)
    if view == "home":
        n = len(visible)
        lines = [f"{n} door{'s' * (n != 1)}." if n else "No doors are set up yet.", ""]
        items = [(("search",), " Search (S)"), (("letters",), " Alphabetic (A)"),
                 (("genres",), " Genre (G)")] if n else []
        playing = doors.busy_nodes()
        if playing:
            lines.append(f"{playing} playing now.")
        return _screen(ctx, "DOORS", lines, items, cur, note,
                       [f"{apps.cursor_hint(ctx)} choose"])
    if view == "letters":
        counts = {}
        for d in visible:
            counts[d["alpha"][:1].upper()] = counts.get(d["alpha"][:1].upper(), 0) + 1
        items = [(("letter", l), f" {l}".ljust(rw - 8) + f"{c:>3} door{'s' * (c != 1)}"[-8:])
                 for l, c in sorted(counts.items())]
        return _screen(ctx, "DOORS: " + title, [], items, cur, note,
                       [f"{apps.cursor_hint(ctx)} open", "S search", back])
    if view == "pairs":
        counts = {}
        for d in visible:
            if d["alpha"][:1].upper() == st.get("letter"):
                counts[d["alpha"]] = counts.get(d["alpha"], 0) + 1
        items = [(("pair", p), f" {p}".ljust(rw - 8) + f"{c:>3} door{'s' * (c != 1)}"[-8:])
                 for p, c in sorted(counts.items())]
        return _screen(ctx, "DOORS: " + title, [], items, cur, note,
                       [f"{apps.cursor_hint(ctx)} open", "S search", back])
    if view == "genres":
        counts = {}
        for d in visible:
            for g in d["genres"]:
                counts[g] = counts.get(g, 0) + 1
        names = sorted(counts, key=lambda g: (g == "Unsorted", g.lower()))
        items = [(("genre", g), f" {g[:rw - 10]}".ljust(rw - 8) +
                  f"{counts[g]:>3} door{'s' * (counts[g] != 1)}"[-8:]) for g in names]
        return _screen(ctx, "DOORS: Genres", [], items, cur, note,
                       [f"{apps.cursor_hint(ctx)} open", "S search", back])
    shorts = st.get("shorts") or []
    by = {d["shortname"]: d for d in visible}
    items = []
    for s in shorts:
        d = by.get(s)
        if d:
            n = len(doors.players(s))
            right = f" {n} on" if n else ""
            items.append((("door", s), f" {d['name'][:rw - len(right) - 1]}".ljust(rw - len(right))
                          + right))
    return _screen(ctx, "DOORS: " + title, [] if items else ["Nothing here."], items, cur,
                   note, [f"{apps.cursor_hint(ctx)} open", "S search", back])


def _screen(ctx, head, lines, items, cur_name, note, keys):
    """The heading (row 0, a line under it), lines, the list, a note and the keys."""
    w, h = ctx.width, ctx.height
    keys = apps.key_lines(ctx, keys)
    out = [head[:w], ""] + [l[:w] for l in lines]
    room = max(3, h - len(out) - 1 - len(keys))
    if items:
        out += apps.cursor_list(ctx, cur_name, items, room)
    out += [""] * max(0, h - 1 - len(keys) - len(out)) + [(note or "")[:w]] + keys
    ctx.show("\n".join(out[:h]))


def _wrap(text, w):
    out, cur = [], ""
    for word in str(text).split():
        if cur and len(cur) + 1 + len(word) > w:
            out.append(cur)
            cur = word[:w]
        else:
            cur = f"{cur} {word}" if cur else word[:w]
    return out + ([cur] if cur else [])


def _show_info(ctx, note):
    st = ctx.state
    d = _door(ctx, st.get("door"))
    if d is None:
        st["view"] = "home"
        return show(ctx, note)
    w = ctx.width
    lines = [d["name"][:w], ""]
    lines.append(f"Genre: {', '.join(d['genres'])}"[:w])
    lines.append(f"Short name: {d['shortname']}   Letters: {d['alpha']}"[:w])
    if d.get("about"):
        lines += [""] + _wrap(d["about"], w)[:6]
    on = doors.players(d["shortname"])
    lines += ["", ("Playing now: " + ", ".join(on))[:w] if on else "Nobody is playing it now."]
    left = _minutes_left(ctx)
    if left is not None:
        lines.append(f"Your door time left today: {left} minute{'s' * (left != 1)}.")
    keys = ["P play", "S search", "B back" if st["stack"] else ""]
    if _wide_ok(ctx, d):
        on = _wide_on(ctx)
        lines += ["", f"Wide screen (80 columns): {'on' if on else 'off'}"]
        if on and not _wide_here(ctx):
            lines += _wrap("It loads in about half a minute, the first time in a visit.", w)
        keys.insert(1, "W wide")
    _screen(ctx, "DOORS: " + d["shortname"], lines, [], "cur:info", note, keys)


def _show_running(ctx, note):
    run = ctx.state["run"]
    w = ctx.width
    lines = [f"{run['door']['name']} is still running."[:w], "",
             "F goes back to it. Going to another", "page ends the game (it may not save).",
             "", (note or "")[:w]]
    ctx.show("\n".join(lines))


# ---------------------------------------------------------------------------
# Playing
# ---------------------------------------------------------------------------
def _play(ctx):
    st = ctx.state
    d = _door(ctx, st.get("door"))
    if d is None:
        return show(ctx)
    if not ctx.user:
        return show(ctx, "Log in to play doors.")
    left = _minutes_left(ctx)
    if left is not None and left < 1:
        return show(ctx, "Your door time is used up for today.")
    minutes = left if left is not None else 24 * 60
    if int(d.get("minutes", 0) or 0) > 0:
        minutes = min(minutes, int(d["minutes"]))
    node = doors.take_node(_setting(ctx, "nodes", 4), d["shortname"], ctx.user,
                           int(d.get("players", 0) or 0))
    if node is None:
        full = d.get("players") and len(doors.players(d["shortname"])) >= int(d["players"])
        return show(ctx, "That door is full: try later." if full
                    else "All the door nodes are busy: try later.")
    dos = d["type"] == "dos"
    wide = _wide_ok(ctx, d) and _wide_on(ctx)
    big = d["mode"] == "half" or wide              # an 80 x 25 terminal
    rows = 25 if big else ROWS
    dropdir = Path(_setting(ctx, "work_folder", "doors/nodes"))
    dropdir = (dropdir if dropdir.is_absolute() else doors.BASE / dropdir) / f"node{node}"
    try:
        acc = admin.account(ctx.db, ctx.user) or {"id": 0}
        try:
            where = social.profile(ctx.db, ctx.user).get("location") or ""
        except Exception:
            where = ""
        baud = _setting(ctx, "baud", 1200)
        com = int(d.get("com", 1 if dos and not d["console"] else 0))
        doors.write_dropfiles(dropdir, node, ctx.user, acc["id"], LEVELS.get(ctx.role, 30),
                              minutes, rows, baud, com, where, dos)
        folder, dos_dir = _own_copy(ctx, d, acc["id"])
        fill = {"node": node, "dropdir": dropdir, "dropfile": dropdir / "DOOR.SYS",
                "dorinfo": dropdir / "DORINFO1.DEF", "user": ctx.user, "minutes": minutes,
                "baud": baud, "folder": folder, "dos_dir": dos_dir}
        command = [str(c).format_map(fill) for c in d["command"]]
        cols, wrap_cols = (80, 0) if big else (40, 80 if d["mode"] == "wrap" else 0)
        env = {"SN_USER": ctx.user, "SN_NODE": node, "SN_MINUTES": minutes,
               "SN_DROPFILE": dropdir / "DOOR.SYS", "SN_DROPDIR": dropdir,
               "SN_COLUMNS": wrap_cols or cols, "SN_ROWS": rows}
        if d["console"]:
            env["SN_CONSOLE"] = 1                # (run_dos_door.sh: DOSEMU2's terminal mode)
        run = {"door": d, "node": node, "started": time.monotonic(), "minutes": minutes,
               "last_key": time.monotonic(), "status": None, "busy": False, "woke": False,
               "wide": wide, "loading": False, "vic": ctx.computer == "vic20",
               "line": True, "asked": False}
        # (a console program's screen comes through DOSEMU2 as UTF-8; a door's
        # COM port carries the DOS characters as they are)
        door = doors.Door(command, d["folder"] if dos else folder, cols, rows,
                          encoding=str(d.get("encoding", "cp437" if dos and not d["console"]
                                             else "utf-8")),
                          env=env, wrap_cols=wrap_cols, log=ctx.log,
                          on_output=lambda: _output(ctx, run))
        run["proc"] = door
        run["view"] = doors.View(door.term, 40, ROWS, half=big)
        run["wv"] = doors.WideView(door.term) if big and not run["vic"] else None
        run["vv"] = doors.VicView(door.term, 22, VIC_ROWS) if run["vic"] else None
        run["backspace"] = b"\x08" if str(d.get("backspace", "bs" if dos else "del")) == "bs" \
            else b"\x7f"
        door.start()
    except Exception as e:
        doors.free_node(node)
        ctx.log(f"doors: {d['name']}: could not start: {e}")
        return show(ctx, "That door couldn't be started.")
    st["run"] = run
    ctx.log(f"doors: {ctx.user} plays {d['name']} on node {node} ({minutes} min"
            f"{', wide screen' if wide else ''})")
    _tick(ctx, run)
    door.settle(quiet=0.15, most=1.5)
    _redraw_door(ctx)


def _own_copy(ctx, d, user_id) -> tuple[Path, str]:
    """(the folder to run in, the DOS folder under X:). With copy = true each
    member plays their own copy of the game (its saved games are theirs),
    made the first time they play: doors/copies/<shortname>/u<id> for a Linux
    door, X:\\COPIES\\U<id>\\<dos_dir> for a DOS one."""
    if not d["copy"]:
        return d["folder"], d["dos_dir"]
    if d["type"] == "dos":
        drive = d["folder"] / "drive_x"
        src, dst = drive / d["dos_dir"], drive / "COPIES" / f"U{user_id}" / d["dos_dir"]
        where = f"COPIES\\U{user_id}\\{d['dos_dir']}"
    else:
        src = d["folder"]
        dst = doors.BASE / "doors" / "copies" / d["shortname"] / f"u{user_id}"
        where = d["dos_dir"]
    if not dst.exists():
        if not src.is_dir():
            raise FileNotFoundError(f"{src} isn't there to copy")
        shutil.copytree(src, dst)
        ctx.log(f"doors: {d['name']}: a copy for {ctx.user} in {dst}")
    return (d["folder"] if d["type"] == "dos" else dst), where


def _tick(ctx, run):
    """Once a minute while the door runs: the clock on the status line, time
    and idle limits (checked in update)."""
    def fire():
        if ctx.state.get("run") is run:
            ctx.wake()
            _tick(ctx, run)
    t = threading.Timer(60, fire)
    t.daemon = True
    run["timer"] = t
    t.start()


def _output(ctx, run):
    """The door wrote something (its reader thread): wake the C64 soon,
    unless a key's reply is about to carry it anyway."""
    if run["busy"] or run["woke"] or ctx.state.get("run") is not run:
        return
    run["woke"] = True

    def later():
        run["woke"] = False
        if ctx.state.get("run") is run:
            ctx.wake()
    t = threading.Timer(0.15, later)
    t.daemon = True
    t.start()


def _check(ctx, run) -> str | None:
    """Why the door should end now, or None."""
    door = run["proc"]
    if not door.alive:
        return "ended"
    used = time.monotonic() - run["started"]
    if used >= run["minutes"] * 60:
        return "time"
    if time.monotonic() - run["last_key"] >= 60 * _setting(ctx, "idle_minutes", 5):
        return "idle"
    return None


def _door_key(ctx, run, key):
    view = run["view"]
    if run.get("vic"):
        return _vic_key(ctx, run, key)
    if key == "f7" and run["wv"] is not None and _wide_ok(ctx, run["door"]):
        return _flip_wide(ctx, run)
    if not run["wide"]:                          # (the wide screen does these itself)
        if view.back:                            # 40 columns, scrolled back
            if key in ("up", "down"):
                if view.scroll_back(PAGE_LINES if key == "up" else -PAGE_LINES):
                    return _draw_door(ctx)
                return _draw_door(ctx)
            view.back = 0                        # anything else: back to the game
            if key == "f5":
                return _draw_door(ctx)
        elif key == "f5":
            if view.scroll_back(PAGE_LINES):
                return _draw_door(ctx)
            return _draw_door(ctx)
        if key == "f3" and view.half:
            view.flip_half()
            return _draw_door(ctx)
        if key == "f6" and view.half:
            view.flip_end()
            return _draw_door(ctx)
    why = _check(ctx, run)
    if why:
        return _finish(ctx, why)
    data = doors.key_bytes(key, run["backspace"])
    if not data:
        return _draw_door(ctx)
    run["last_key"] = time.monotonic()
    run["busy"] = True
    try:
        since = time.monotonic()
        run["proc"].write(data)
        run["proc"].settle(since=since)
        view.manual = False
        with run["proc"].lock:
            view.follow()
    finally:
        run["busy"] = False
    if not run["proc"].alive:
        return _finish(ctx, "ended")
    _draw_door(ctx)


def _flip_wide(ctx, run):
    """F7: the wide screen on or off, for this game."""
    run["wide"] = not run["wide"]
    if run["wide"]:
        return _redraw_door(ctx)
    if _wide_here(ctx):
        _wide_send(ctx, bytes([doors.CMD_OFF, doors.CMD_END]))
    run["loading"] = False
    _redraw_door(ctx)


def _redraw_door(ctx):
    """The whole door screen again (starting, F back from the menu, F4 back)."""
    run = ctx.state["run"]
    if run.get("vic"):
        run["vv"].forget()
        run["asked"] = False
        return _draw_vic(ctx, run, show=True)
    ctx.box(x=37, y=22, w=3, h=3, style="none", text="black")
    ctx.show("")
    if run["wide"]:
        return _show_wide(ctx, run)
    run["view"].forget()
    run["status"] = None
    _draw_door(ctx)


def _show_wide(ctx, run):
    """The wide screen: shown from the module's own copy (plus what changed),
    or the module sent first."""
    if _wide_here(ctx):
        run["loading"] = False
        with run["proc"].lock:
            blk, more = run["wv"].block(show=True)
        _wide_send(ctx, blk)
        if more:
            ctx.wake()
        return
    if ctx.module_allowed is False:              # (they said N to "Allow?")
        run["wide"] = run["loading"] = False
        run["view"].forget()
        return _draw_door(ctx)
    if not run["loading"]:
        run["loading"] = True
        run["wv"].forget()                       # (a new module: an empty copy)
        ctx.load_module(WIDE, keep=True, about=WIDE_ABOUT,
                        away=bytes([doors.CMD_OFF, doors.CMD_END]))
        g = ctx.game
        g.clear("black")
        for y, text in ((10, "Loading the wide screen..."),
                        (12, "About half a minute, the first time"), (13, "in a visit.")):
            g.put_codes(2, y, bytes(doors.screen_code(c) for c in text), "light_grey")
        ctx.wake()                               # (update() shows it once it runs)


def _draw_door(ctx):
    """What changed since the last reply, as much as fits; the rest comes
    with the next (the C64 is woken for it)."""
    run = ctx.state["run"]
    door = run["proc"]
    if run.get("vic"):
        return _draw_vic(ctx, run)
    ctx.show("")
    if run["wide"]:
        if run["loading"] or not _wide_here(ctx):
            return _show_wide(ctx, run)
        with door.lock:
            blk, more = run["wv"].block()
            door.term.bell = False
        if len(blk) > 1:
            _wide_send(ctx, blk)
        if more:
            ctx.wake()
        return
    g = ctx.game
    view = run["view"]
    with door.lock:
        if view.half and not view.manual and not view.back:
            view.follow()
        steps, more = view.steps(g.room() - 60)
        bell, door.term.bell = door.term.bell, False
    for s in steps:
        if s[0] == "clear":
            g.clear("black")
            run["status"] = None
        else:
            g.put_codes(s[0], s[1], s[3], s[2])
    status = _status_line(ctx, run)
    if status != run["status"]:
        codes = bytes(doors.screen_code(c) for c in status.ljust(37))
        g.put_codes(0, 23, codes, "yellow" if view.back else "dark_grey")
        run["status"] = status
    if bell and (ctx.folder / "bell.sfx").is_file():
        ctx.play("bell.sfx")
    if more:
        ctx.wake()


def _status_line(ctx, run) -> str:
    view = run["view"]
    if view.back:
        return f"Back {view.back} lines  CRSR up/down  F5 live"[:37]
    left = max(0, -int(-(run["minutes"] - (time.monotonic() - run["started"]) / 60) // 1))
    parts = [run["door"]["shortname"], f"{left}m" if left < 600 else ""]
    if view.half:
        parts.append("F3 half")
    parts.append("F5 back")
    if run["wv"] is not None and _wide_ok(ctx, run["door"]):
        parts.append("F7 wide")
    out = "  ".join(p for p in parts if p)
    if len(out) + 9 <= 37:
        out += "  <- menu"
    return out[:37]


def _finish(ctx, why):
    """End the running door (if any): why is "ended", "time", "idle", or
    None (the visitor left the page)."""
    st = ctx.state
    run = st.pop("run", None)
    if run is None:
        return
    if run.get("timer"):
        run["timer"].cancel()
    run["proc"].stop()
    doors.free_node(run["node"])
    seconds = int(time.monotonic() - run["started"])
    try:
        _add_time(ctx, seconds)
    except Exception as e:
        ctx.log(f"doors: saving door time: {e}")
    ctx.log(f"doors: {ctx.user} left {run['door']['name']} after {seconds // 60} min "
            f"({why or 'left the page'})")
    if why is None:
        return
    if run["wide"] and _wide_here(ctx):
        _wide_send(ctx, bytes([doors.CMD_OFF, doors.CMD_END]))
    elif ctx.module_name == VICDOOR:
        ctx.module_send(0, bytes([doors.CMD_OFF, doors.CMD_END]))
    if ctx.game:
        ctx.game.clear("black")
    ctx.box()
    ctx.fullscreen(True)
    st["view"] = "info"
    st["door"] = run["door"]["shortname"]
    show(ctx, {"ended": f"{run['door']['shortname']} has ended.",
               "time": "Your door time is up for now.",
               "idle": "Closed: no keys for a while."}.get(why))


# ---------------------------------------------------------------------------
# The VIC-20: the door's lines reflowed to 22 columns
# ---------------------------------------------------------------------------
# Line mode (the start): the VIC-20 types a line itself, RETURN sends it to the
# door with a carriage return; RUN/STOP switches to key mode, where each key
# goes straight through (F7 back to typing, F5 scrollback). With vicdoor.prg
# the window keeps a copy and scrolls (only new lines come over); without it
# (no file, or N to "Allow?") the window is the page text.

def _vic_module_ok(ctx) -> bool:
    return (FOLDER / VICDOOR).is_file() or modules.find_shared(VICDOOR) is not None


def _vic_status(run) -> str:
    vv = run["vv"]
    if vv.back:
        return f"Back {vv.back}  F5 live"
    left = max(0, -int(-(run["minutes"] - (time.monotonic() - run["started"]) / 60) // 1))
    mode = "STOP=keys" if run["line"] else "F7=type F5=back"
    return f"{run['door']['shortname'][:6]} {left}m {mode}"


def _draw_vic(ctx, run, show=False):
    door, vv = run["proc"], run["vv"]
    module = ctx.module_name == VICDOOR
    if not module and _vic_module_ok(ctx) and ctx.module_allowed is not False \
            and not run.get("vic_loading"):
        run["vic_loading"] = True                # send it; update() draws when it runs
        vv.forget()
        ctx.box(x=0, y=20, w=22, h=3, style="none", text="white", vic20=True)
        ctx.load_module(VICDOOR, keep=True, about="A window for door games: "
                        "text scrolls without being sent again.",
                        away=bytes([doors.CMD_OFF, doors.CMD_END]))
        ctx.show("")
        ctx.wake()
        return
    if not module and run.get("vic_loading") and ctx.module_allowed is None:
        ctx.show("")                             # ("Allow?" is up: its answer wakes us)
        return
    if module:
        if run.pop("vic_loading", False):
            show = True
            vv.forget()
        ctx.box(x=0, y=20, w=22, h=3, style="none", text="white", vic20=True)
        with door.lock:
            blk, more = vv.block(_vic_status(run), show=show)
            door.term.bell = False
        if len(blk) > 1:
            ctx.module_send(0, blk)
        ctx.show("")
        if more:
            ctx.wake()
    else:                                        # no module: the page text
        if run.pop("vic_loading", False) or show:
            ctx.box()
        vt = run.get("vt")
        if vt is None or vt.w != ctx.width:
            vt = run["vt"] = doors.VicView(door.term, ctx.width, max(3, ctx.height - 3))
        vt.back = run["vv"].back
        with door.lock:
            text = vt.text()
            door.term.bell = False
        ctx.show(text + "\n" + _vic_status(run))
    if run["line"] and not run["asked"]:
        run["asked"] = True                      # (the VIC-20 keeps the field while
        ctx.ask("", 70, now=True)                # news arrives)


def _vic_line(ctx, run, text):
    run["asked"] = False
    why = _check(ctx, run)
    if why:
        return _finish(ctx, why)
    _send_door(ctx, run, text.encode("ascii", "replace") + b"\r")
    if not run["proc"].alive:
        return _finish(ctx, "ended")
    _draw_vic(ctx, run)


def _vic_key(ctx, run, key):
    vv = run["vv"]
    if vv.back:                                  # scrolled back
        if key in ("up", "down"):
            vv.scroll_back(9 if key == "up" else -9)
            return _draw_vic(ctx, run)
        vv.back = 0
        if key == "f5":
            return _draw_vic(ctx, run)
    elif key == "f5":
        vv.scroll_back(9)
        return _draw_vic(ctx, run)
    if key == "f7":                              # back to typing lines
        run["line"], run["asked"] = True, False
        return _draw_vic(ctx, run)
    why = _check(ctx, run)
    if why:
        return _finish(ctx, why)
    data = doors.key_bytes(key, run["backspace"])
    if data:
        _send_door(ctx, run, data)
        if not run["proc"].alive:
            return _finish(ctx, "ended")
    _draw_vic(ctx, run)


def _send_door(ctx, run, data: bytes):
    run["last_key"] = time.monotonic()
    run["busy"] = True
    try:
        since = time.monotonic()
        run["proc"].write(data)
        run["proc"].settle(since=since)
    finally:
        run["busy"] = False
