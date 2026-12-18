"""Notices: the panel F4 opens on any page (and this page in the menu).

Shows the notices waiting for the visitor (new mail, game invites, chat
mentions, notes, friends, admin notices; see station_notify.py), who is
online, profiles, friends and blocked people (station_social.py), and
sends notes to people who are online. F4 here goes back to the page you came
from; its app carries on where it was.

The page opens in full-screen mode: everything is chosen with CRSR up/down
and RETURN, like the menu (in menu mode the entries are numbered and 1-9
chooses). The letters shown in brackets work too:
    the list:    P people online, S send a note, F friends, Y your
                 profile, L look someone up, C clear all, M sounds on/off,
                 A notice to everyone (notices.all), B back (or F4)
    a notice:    G go to its page, R reply with a note, V their profile,
                 D delete, X report the sender (notes); friend requests:
                 A accept, N decline
    people:      choose someone for their profile
    friends:     requests and friends (choose for their profile),
                 A add a friend, K blocked people
    a profile:   S note, M mail, A add friend / accept / take back,
                 D decline, U remove friend, K block / unblock, R report
    your own:    P picture, E about you, W where you are, O friend
                 online notices
    picture:     CRSR left/right (or RETURN) changes the line, S save,
                 D no picture, X cancel

A profile shows its picture in the top left corner (full-screen mode only;
station_pictures.py, sprites 0-3), or a placeholder if there's none. Reports go to the moderators and owners
(station_admin.report), who read them on the Admin page. The person
reported or blocked isn't told.
"""
import threading
import time
import tomllib
from datetime import datetime
from pathlib import Path

import station_admin as admin
import station_apps as apps
import station_notify as notify
import station_pictures as pictures
import station_doors as doors
import station_saver as saver
import station_social as social
import station_text as rich


PERMISSIONS = {"notices.all": "Send an admin notice to everyone online"}
WAKE_ON_NOTICE = True        # a notice arriving while the panel is open: refresh it
NOTE_MAX = 120               # longest note, in characters (the typing line scrolls)
PIC_W, PIC_H = 6, 6          # the picture's space on a profile, in characters
PIC_EMPTY = ["+----+", "!    !", "! no !", "!pic !", "+----+"]   # (when there's no picture)
BADGE_WITH_PICTURE = (296, 0)   # the notice badge while a picture shows: top right
PIC_X, PIC_Y = 8, 8          # where the picture goes, in pixels: the first character
                             # inside the box ([fullscreen_box] x = 0, y = 0 in page.toml)

_lock = threading.Lock()
_last_note = {}              # sender name (lower case) -> time.monotonic() of their last note
PAGES = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _setting(ctx, name, default):
    return type(default)(ctx.config.get(name, default))


def _fit(text: str, width: int) -> str:
    if rich.has_codes(text):                         # (£ colour codes don't take room)
        return text if rich.length(text) <= width else rich.fit(text, width - 1) + "."
    return text if len(text) <= width else text[:width - 1] + "."


def _wrap(text: str, width: int) -> list:
    if rich.has_codes(text):
        return rich.wrap(" ".join(text.split()), width)
    words, lines, line = text.split(), [], ""
    for w in words:
        while len(w) > width:                        # (a very long word)
            if line:
                lines.append(line)
                line = ""
            lines.append(w[:width])
            w = w[width:]
        if line and len(line) + 1 + len(w) > width:
            lines.append(line)
            line = w
        else:
            line = f"{line} {w}" if line else w
    return lines + ([line] if line else [])


def _screen(ctx, lines, items, note=None, top=None):
    """Lines at the top, then the cursor list of items [(value, text)] under
    them, an optional note at the bottom. top: the list's cursor name."""
    w = ctx.width
    out = [_fit(l, w) for l in lines]
    room = max(3, ctx.height - len(out) - 1 - (2 if note else 0))
    out += [apps.RULE] + apps.cursor_list(ctx, top or f"cur:{ctx.state.get('view')}", items, room)
    if note:
        out += [""] * max(1, ctx.height - 1 - len(out)) + [_fit(note, w)]
    ctx.show("\n".join(out[:ctx.height]))


def _act(letter, label):
    return (letter, f" {label} ({letter.upper()})")


def _people():
    """Logged-in names online now: [(name, role, since)], one per name."""
    seen = {}
    for s in admin.online():
        if s.user and s.user.lower() not in seen:
            seen[s.user.lower()] = (s.user, s.role, s.connected)
    return sorted(seen.values(), key=lambda p: p[0].lower())


def _online(name: str):
    return next((p for p in _people() if p[0].lower() == name.lower()), None)


def _ago(value) -> str:
    """'5m ago', '3h ago', '2d ago', or a date."""
    if value is None:
        return "never"
    if not hasattr(value, "timestamp"):
        try:
            value = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return str(value)[:10]
    s = max(0, int(time.time() - value.timestamp()))
    if s < 3600:
        return f"{max(1, s // 60)}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    if s < 30 * 86400:
        return f"{s // 86400}d ago"
    return value.strftime("%d %b %Y")


def _joined(value) -> str:
    if value is None:
        return "?"
    if not hasattr(value, "strftime"):
        try:
            value = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return str(value)[:10]
    return value.strftime("%b %Y")


def _owners_app(ctx):
    """The "Page the owners" page's app (config.toml page_owners), or None."""
    key = str(ctx.config.get("page_owners", "16-page-owners") or "")
    if not key or not (PAGES / key / "app.py").is_file():
        return None
    try:
        app = apps.load_app(PAGES / key)
    except Exception as e:
        ctx.log(f"page_owners {key!r}: {e}")
        return None
    return app if hasattr(app, "send_page") else None


def _where_now(ctx, n) -> str | None:
    """A page notice's "go there": the page the member who paged is on now
    (the one behind their notices panel if they're in it); None: nowhere
    useful (offline, or still on the paging page)."""
    data = n.data if isinstance(n.data, dict) else {}
    name, skip = data.get("pager"), {data.get("from"), admin.page_key(Path(__file__).parent)}
    for s in admin.sessions_of(name=name) if name else []:
        r = getattr(s, "ret", None)
        page = r["page"] if r and r.get("page") else getattr(s, "page", None)
        if page is not None:
            key = admin.page_key(page.folder)
            if key not in skip:
                return key
    return None


def _mail_page(ctx) -> str | None:
    """The mail page's key if this site has it (config.toml mail_page)."""
    page = str(ctx.config.get("mail_page", "30-communication/10-mail"))
    return page if page and (PAGES / page / "app.py").is_file() else None


def _me(ctx):
    return ctx.user or ""


def _row_width(ctx) -> int:
    """Room for a list entry's text (numbered entries start with "1 ")."""
    return ctx.width if ctx.is_fullscreen else ctx.width - 2


def _is_me(ctx, name):
    return bool(name) and name.lower() == _me(ctx).lower()


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    ctx.state.update(view="list")
    if ctx.game:
        ctx.game.forget_screen()                     # (the page before had its own sprites)
    arrived = ctx.arrival
    if isinstance(arrived, dict) and arrived.get("profile"):    # ctx.go(panel, {"profile": n})
        _open_profile(ctx, str(arrived["profile"]), back="list")
    show(ctx)


def update(ctx):
    show(ctx)


def notices_at_login(db, user_id, name):
    """station_notify.py: friend requests still waiting (notices don't
    survive a restart; the requests do)."""
    for _, who, _ in social.requests_to(db, user_id):
        notify.send(name, "friend", f"{who} wants to be friends", sender=who,
                    key=f"friend-req:{who.lower()}", expires=0, sound=False)


def key(ctx, key):
    if not ctx.user:
        return show(ctx)
    st, k = ctx.state, key.lower()
    view = st.get("view")
    if view == "picture" and k == "f" and not ctx.is_fullscreen:
        ctx.fullscreen(True)                         # (the picture needs full-screen mode)
        return show(ctx)
    if view == "picture" and k in ("left", "right"):  # change the line the cursor is on
        cur = st.get("cur:picture", {})
        vals = cur.get("values") or []
        v = vals[cur.get("cur", 0)] if vals and not cur.get("numbered") else None
        if isinstance(v, tuple) and v[0] == "opt":
            _step(ctx, v[1], 1 if k == "right" else -1)
        return show(ctx)
    if k in apps.cursor_keys(ctx):                   # the list on screen (CRSR or 1-9)
        v = apps.cursor_key(ctx, "cur:confirm" if st.get("confirm") else f"cur:{view}", k)
        if v is None:
            return show(ctx)
        if isinstance(v, tuple) and v[0] == "opt":   # a picture line: its next choice
            _step(ctx, v[1], 1)
            return show(ctx)
        if isinstance(v, tuple) and v[0] == "stoprun":   # an app kept running: stop it
            ctx.stop_running(v[1])
            return show(ctx, f"{v[2]} stopped.")
        if isinstance(v, tuple):                     # a notice or a person
            if v[0] == "notice" and notify.find(ctx.user, v[1]):
                _view(ctx, "notice", notice=v[1])
            elif v[0] == "person":
                if st.get("pick_note"):              # (S: who the note is for)
                    st.pop("pick_note")
                    _view(ctx, "list")
                    return _ask_note(ctx, v[1])
                _open_profile(ctx, v[1], back=view)
            return show(ctx)
        k = v                                        # an action: its letter
    if st.get("confirm"):                            # a yes/no question
        what = st.pop("confirm")
        if what[0] == "notelink":                    # (the note goes either way)
            return _send_note(ctx, what[1], what[2], what[3] if k == "y" else None)
        if k == "y":
            return _confirmed(ctx, what)
        return show(ctx, "OK, nothing changed." if what[0] != "go" else "Staying here.")
    if k == "b":
        return _back(ctx)
    if view == "list":
        return _list_key(ctx, k)
    if view == "notice":
        return _notice_key(ctx, k)
    if view == "person":
        return _profile_key(ctx, k)
    if view == "friends":
        return _friends_key(ctx, k)
    if view == "picture":
        return _picture_key(ctx, k)
    show(ctx)


def _back(ctx):
    st = ctx.state
    view = st.get("view")
    if view == "picture":
        return _picture_key(ctx, "x")
    if view == "person":
        _view(ctx, st.pop("back", None) or "list")
        return show(ctx)
    if view == "blocked":
        _view(ctx, "friends")
        return show(ctx)
    if view in ("notice", "people", "friends"):
        st.pop("pick_note", None)
        _view(ctx, "list")
        return show(ctx)
    if ctx.came_from:
        return ctx.go_back()
    show(ctx)


def _view(ctx, view, **extra):
    """Go to another screen; its action cursor starts at the top (lists keep theirs)."""
    if view in ("notice", "person"):
        apps.cursor_reset(ctx, f"cur:{view}")
    ctx.state.update(view=view, **extra)


def _ask_yes_no(ctx, what, question):
    """A yes/no question under the screen; the cursor starts on "No"."""
    ctx.state["confirm"] = what
    ctx.state["question"] = question
    ctx.state["cur:confirm"] = {"page": 0, "cur": 1}
    show(ctx)


def _confirmed(ctx, what):
    if what[0] == "go":
        return _go(ctx, what[1])
    name = what[1]
    if what[0] == "block":
        return show(ctx, social.block(ctx.db, ctx.user, name))
    if what[0] == "unfriend":
        return show(ctx, social.unfriend(ctx.db, ctx.user, name))
    show(ctx)


def line(ctx, text):
    st = ctx.state
    step, st["step"] = st.get("step"), None
    raw = text
    text = " ".join(text.split())
    if step == "note":
        to = st.pop("to", "")
        here = _link_here(ctx)
        if text and here and _online(to) is not None:
            if st.get("view") not in ("list", "notice", "person"):
                _view(ctx, "list")                   # (where the question can show)
            return _ask_yes_no(ctx, ("notelink", to, text, here[0]), f"Add a link to {here[1]}?")
        return _send_note(ctx, to, text)
    if step == "all":
        return _send_all(ctx, text)
    if step == "page":
        owners = _owners_app(ctx)
        return show(ctx, owners.send_page(ctx.db, ctx.user, text, ctx.log) if owners
                    else "Paging isn't set up on this site.")
    if step == "report":
        r = st.pop("report", {})
        if not text:
            return show(ctx, "Not reported.")
        try:
            note = admin.report(ctx.db, ctx.user, r.get("name", ""), text,
                                r.get("context", ""), r.get("place", ""))
        except Exception as e:
            ctx.log(f"report: {e}")
            note = "Sorry, the report couldn't be saved."
        return show(ctx, note)
    if step in ("about", "where"):
        if step == "about":
            social.set_profile(ctx.db, ctx.user, about=raw)
        else:
            social.set_profile(ctx.db, ctx.user, location=raw)
        return show(ctx, "Saved.")
    if step in ("lookup", "add"):
        if not text:
            return show(ctx)
        acc = admin.account(ctx.db, text)
        if acc is None:
            return show(ctx, f"No account called {text[:16]}.")
        if step == "add":
            return show(ctx, social.request(ctx.db, ctx.user, acc))
        _open_profile(ctx, acc["name"], back=st.get("view"))
        return show(ctx)
    show(ctx)


def cancel(ctx):
    st = ctx.state
    was = st.get("step")
    st["step"] = None
    st.pop("report", None)
    show(ctx, {"report": "Not reported.", "note": "Not sent.", "all": "Not sent.",
               "about": "Not changed.", "where": "Not changed."}.get(was))


# ---------------------------------------------------------------------------
# The list of notices
# ---------------------------------------------------------------------------
def _list_key(ctx, k):
    st = ctx.state
    if k == "p":
        _view(ctx, "people")
    elif k == "s":
        _view(ctx, "people", pick_note=True)
    elif k == "f":
        _view(ctx, "friends")
    elif k == "y":
        _open_profile(ctx, ctx.user, back="list")
    elif k == "l":
        st["step"] = "lookup"
        ctx.ask("Whose profile? (a name)", 16)
    elif k == "o" and _owners_app(ctx):
        wait = _owners_app(ctx).wait_for(ctx.user)
        if wait:
            return show(ctx, f"You paged a moment ago: try again in {wait}.")
        st["step"] = "page"
        ctx.ask("Why are you paging the owners?", 60)
    elif k == "c":
        n = notify.clear(ctx.user)
        return show(ctx, f"{n} notice{'' if n == 1 else 's'} cleared." if n else None)
    elif k == "m":
        on = not _sounds(ctx)
        try:
            notify.set_sounds(ctx.db, admin.account(ctx.db, ctx.user)["id"], on)
        except Exception as e:
            ctx.log(f"saving the sound setting: {e}")
        for s in admin.sessions_of(name=ctx.user):
            s.notice_sounds = on
        return show(ctx, "Notice sounds on." if on else "Notice sounds off.")
    elif k == "a" and ctx.can("notices.all"):
        st["step"] = "all"
        ctx.ask("Notice to everyone online:", NOTE_MAX)
    show(ctx)


SHARED = Path(__file__).resolve().parent.parent / "_shared"


def _saver_pick(ctx) -> dict | None:
    """The saver this member gets now (theirs, else the site's default)."""
    found = admin.sessions_of(name=ctx.user)
    return found[0].saver_choice() if found else None


def _saver_minutes(ctx) -> int:
    """This member's screen saver time (their sessions know it)."""
    found = admin.sessions_of(name=ctx.user)
    return int(found[0].saver_minutes) if found else 0


def _sounds(ctx) -> bool:
    found = admin.sessions_of(name=ctx.user)
    return found[0].notice_sounds if found else True


def _show_list(ctx, note=None):
    w = _row_width(ctx)
    items = notify.pending(ctx.user)
    lines = [f"Notices for {ctx.user}" + (f": {len(items)}" if items else "")]
    rows = []
    for n in items:
        when = notify.age(n)
        left = f"{n.label:<6} {_fit(rich.plain(n.text), w - 8 - len(when))}"
        rows.append((("notice", n.id), left.ljust(w - len(when)) + when))
    if not items:
        lines += ["", "Nothing waiting."]
    else:
        rows.append(apps.GAP)                        # (a space before the menu)
    rows += [_act("p", "People online"), _act("s", "Send a note"), _act("f", "Friends"),
             _act("y", "Your profile"), _act("l", "Look someone up")]
    owners = _owners_app(ctx)
    if owners and owners.targets(ctx.db, ctx.user):
        rows.append(_act("o", "Page the owners"))
    if items:
        rows.append(_act("c", "Clear all"))
    rows.append(_act("m", "Sounds: on, turn off" if _sounds(ctx) else "Sounds: off, turn on"))
    if ctx.can("notices.all"):
        rows.append(_act("a", "Notice to everyone"))
    for key, title in ctx.running_apps():           # apps kept running (RETURN stops one)
        rows.append((("stoprun", key, title), f" Running: {title[:w - 24]} (RETURN stops)"))
    if ctx.came_from:
        rows.append(_act("b", f"Back to {ctx.came_from['title']}"))
    _screen(ctx, lines, rows, note)


# ---------------------------------------------------------------------------
# One notice
# ---------------------------------------------------------------------------
def _is_request(ctx, n) -> bool:
    return n.kind == "friend" and (n.key or "").startswith("friend-req:") and bool(n.sender)


def _files_app(ctx):
    """The Files page's app (config.toml files_page), or None."""
    key = str(ctx.config.get("files_page", "36-files") or "")
    if not key or not (PAGES / key / "app.py").is_file():
        return None
    try:
        app = apps.load_app(PAGES / key)
    except Exception as e:
        ctx.log(f"files_page {key!r}: {e}")
        return None
    return app if hasattr(app, "decide_rights") else None


def _is_rights(ctx, n) -> bool:
    """A request for upload rights this visitor can answer."""
    return (n.kind == "files" and isinstance(n.data, dict) and n.data.get("files") == "rights"
            and ctx.can("files.approve"))


def _notice_key(ctx, k):
    st = ctx.state
    n = notify.find(ctx.user, st.get("notice", -1))
    if n is None:
        st["view"] = "list"
        return show(ctx, "That notice has gone.")
    if k == "g" and n.page and (n.kind == "page" or _may_go(ctx, n.page)):
        where = (_where_now(ctx, n) if n.kind == "page" else None) or n.page
        here = ctx.came_from
        if here and here["app"] and here["page"] != where:
            return _ask_yes_no(ctx, ("go", where), f"Leave {here['title']}?")
        return _go(ctx, where)
    if _is_request(ctx, n) and k in ("a", "n"):
        st["view"] = "list"
        if k == "a":
            return show(ctx, social.accept(ctx.db, ctx.user, n.sender))
        return show(ctx, social.decline(ctx.db, ctx.user, n.sender))
    if _is_rights(ctx, n) and k in ("a", "n") and _files_app(ctx):
        st["view"] = "list"
        notify.clear(ctx.user, id=n.id)
        return show(ctx, _files_app(ctx).decide_rights(ctx.db, ctx.user, n.data["user"],
                                                       k == "a", ctx.log))
    if k == "v" and n.sender:
        _open_profile(ctx, n.sender, back="notice")
        return show(ctx)
    if k == "r" and n.sender and not _is_request(ctx, n):
        return _ask_note(ctx, n.sender)
    if k == "x" and n.kind == "note" and n.sender:
        return _ask_report(ctx, n.sender, n.text, "a note")
    if k == "d":
        notify.clear(ctx.user, id=n.id)
        st["view"] = "list"
        return show(ctx, "Deleted.")
    show(ctx)


def _go(ctx, page):
    n = notify.find(ctx.user, ctx.state.get("notice", -1))
    data = n.data if n is not None else None
    if n is not None and n.kind != "mail":           # (mail notices go when the mail is read)
        notify.clear(ctx.user, id=n.id)
    ctx.go(page, data)                               # (data: e.g. which table, for a game)


def _question(ctx, lines, note):
    """The yes/no question under lines."""
    st = ctx.state
    lines = lines + ["", st.get("question", "Are you sure?")]
    yes = "Yes, go there" if st["confirm"][0] == "go" else "Yes"
    return _screen(ctx, lines, [_act("y", yes), _act("n", "No")], note, top="cur:confirm")


def _show_notice(ctx, n, note=None):
    w = ctx.width
    lines = [f"{n.label}" + (f" from {n.sender}" if n.sender else "") + f", {notify.age(n)}", ""]
    lines += _wrap(n.text, w)
    can_go = bool(n.page) and (n.kind == "page" or _may_go(ctx, n.page))
    if n.kind == "note" and can_go:
        lines += ["", f"Link: {_page_title(n.page)}"[:w]]
    if ctx.state.get("confirm"):
        return _question(ctx, lines, note)
    acts = []
    if _is_request(ctx, n):
        acts += [_act("a", "Accept"), _act("n", "Decline")]
    if _is_rights(ctx, n):
        acts += [_act("a", "Allow uploads"), _act("n", "Decline")]
    if can_go:
        acts.append(_act("g", "Go to where they are" if n.kind == "page" else "Go there"))
    if n.sender and not _is_request(ctx, n):
        acts.append(_act("r", "Reply with a note" if n.kind != "friend" else "Send a note"))
    if n.sender:
        acts.append(_act("v", f"{n.sender}'s profile"))
    acts.append(_act("d", "Delete"))
    if n.kind == "note" and n.sender:
        acts.append(_act("x", "Report the sender"))
    acts.append(_act("b", "Back"))
    _screen(ctx, lines, acts, note)


# ---------------------------------------------------------------------------
# People online
# ---------------------------------------------------------------------------
def _role_tag(role):
    return {"owner": " (owner)", "moderator": " (mod)"}.get(role, "")


def _show_people(ctx, note=None):
    people = _people()
    st = ctx.state
    mine = social.friend_names(ctx.db, ctx.user)
    picking = st.get("pick_note")
    if picking:                                      # (not me, no one blocked either way)
        people = [p for p in people if not _is_me(ctx, p[0])
                  and not social.between(ctx.db, ctx.user, p[0])]
    people.sort(key=lambda p: (p[0].lower() not in mine, p[0].lower()))
    rows = []
    for name, role, since in people:
        left = f"{name}{_role_tag(role)}" + (" *" if name.lower() in mine else "")
        door = doors.door_of(name)                   # (in a door game: its short name)
        right = f"in {door}" if door else ""
        rows.append((("person", name), (left.ljust(ctx.width - 2 - len(right)) + right)
                     if right else left))
    rows.append(_act("b", "Back"))
    head = "Send a note to:" if picking else f"Online: {len(people)}"
    if mine & {p[0].lower() for p in people}:
        head += "  (* friend)"
    if picking and not people:
        return _screen(ctx, [head, "", "No one else is online."], rows, note)
    _screen(ctx, [head], rows, note)


# ---------------------------------------------------------------------------
# Friends and blocked people
# ---------------------------------------------------------------------------
def _friends_key(ctx, k):
    st = ctx.state
    if k == "a":
        st["step"] = "add"
        ctx.ask("Ask who to be friends? (a name)", 16)
    elif k == "k":
        _view(ctx, "blocked")
    show(ctx)


def _show_friends(ctx, note=None):
    w = _row_width(ctx)
    db, me = ctx.db, ctx.user
    on = {n.lower() for n in social.online_names()}
    asking = social.requests_to(db, me)
    asked = social.requests_from(db, me)
    mine = social.friends(db, me)
    mine.sort(key=lambda f: (f[1].lower() not in on, f[1].lower()))
    rows = [(("person", who), f"{who}: wants to be friends") for _, who, _ in asking]
    for _, who, since, last in mine:
        right = "online" if who.lower() in on else _ago(last)
        rows.append((("person", who), who.ljust(w - len(right)) + right))
    rows += [(("person", who), f"{who}: asked, waiting") for _, who, _ in asked]
    rows += [_act("a", "Add a friend"), _act("k", "Blocked people"), _act("b", "Back")]
    n_on = sum(1 for f in mine if f[1].lower() in on)
    head = [f"Friends: {len(mine)}" + (f", {n_on} online" if n_on else "")]
    if not mine and not asking and not asked:
        head += ["", "No friends yet. Choose someone in", "People online, or add a name."]
    _screen(ctx, head, rows, note)


def _show_blocked(ctx, note=None):
    gone = social.blocked(ctx.db, ctx.user)
    rows = [(("person", who), who) for _, who, _ in gone] + [_act("b", "Back")]
    head = [f"Blocked: {len(gone)}"]
    if not gone:
        head += ["", "No one. Block someone from their", "profile."]
    _screen(ctx, head, rows, note)


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------
def _open_profile(ctx, name, back=None):
    _view(ctx, "person", person=name, back=back)


def _profile_key(ctx, k):
    st = ctx.state
    name = st.get("person", "")
    db, me = ctx.db, ctx.user
    if _is_me(ctx, name):
        if k == "e":
            st["step"] = "about"
            ctx.ask("About you (empty: none):", social.ABOUT_MAX)
        elif k == "w":
            st["step"] = "where"
            ctx.ask("Where you are (empty: none):", social.LOCATION_MAX)
        elif k == "p":
            ctx.state["pic_back"] = st.get("back") or "list"
            problem = _open_picture(ctx)
            if problem:
                return show(ctx, problem)
        elif k == "o":
            on = not social.profile(db, me)["friend_notices"]
            social.set_profile(db, me, friend_notices=on)
            return show(ctx, "Friend online notices on." if on else "Friend online notices off.")
        elif k == "t":                               # the screen saver's time: the next one
            now = _saver_minutes(ctx)
            later = [m for m in saver.CHOICES if m > now]
            new = later[0] if later else saver.CHOICES[0]
            try:
                social.set_saver_settings(db, me, minutes=new)
            except Exception as e:
                ctx.log(f"saving the screen saver setting: {e}")
            for s in admin.sessions_of(name=me):
                s.set_saver_minutes(new)
            return show(ctx, "Screen saver " + saver.minutes_label(new) + ".")
        elif k == "s":                               # which saver: the next one
            found = saver.savers(SHARED)
            if not found:
                return show(ctx, "This site has no screen savers.")
            names = [e["name"] for e in found]
            now = _saver_pick(ctx)
            new = found[(names.index(now["name"]) + 1) % len(found) if now else 0]
            try:
                social.set_saver_settings(db, me, saver=new["name"])
            except Exception as e:
                ctx.log(f"saving the screen saver setting: {e}")
            for s in admin.sessions_of(name=me):
                s.saver_name = new["name"]
            return show(ctx, (new["title"] + ": " + new["about"]) if new["about"]
                        else new["title"] + ".")
        return show(ctx)
    acc = admin.account(db, name)
    if acc is None:
        return show(ctx)
    name = acc["name"]
    if k == "s":
        return _ask_note(ctx, name)
    if k == "m" and _mail_page(ctx):
        problem = social.may_contact(db, me, name)
        if problem:
            return show(ctx, problem)
        return ctx.go(_mail_page(ctx), {"to": name})
    if k == "a":
        if social.asked(db, name, me):
            return show(ctx, social.accept(db, me, name))
        if social.asked(db, me, name):
            return show(ctx, social.cancel_request(db, me, name))
        if not social.is_friend(db, me, name):
            return show(ctx, social.request(db, me, name))
    if k == "d" and social.asked(db, name, me):
        return show(ctx, social.decline(db, me, name))
    if k == "u" and social.is_friend(db, me, name):
        return _ask_yes_no(ctx, ("unfriend", name), f"Remove {name} from your friends?")
    if k == "k":
        if social.has_blocked(db, me, name):
            return show(ctx, social.unblock(db, me, name))
        return _ask_yes_no(ctx, ("block", name), f"Block {name}?")
    if k == "r":
        return _ask_report(ctx, name, "", "their profile")
    show(ctx)


def _profile_lines(ctx, acc, prof):
    """The profile's text: the picture's space and the name at the top left
    (full-screen mode), details beside it, then "about"."""
    w, db, me = ctx.width, ctx.db, ctx.user
    name = acc["name"]
    on = _online(name)
    details = []
    role = {"owner": "Owner", "moderator": "Moderator"}.get(acc["role"])
    if role:
        details.append(role)
    details.append("Online now" if on else
                   f"Last on {_ago(prof['last_seen'] or acc['last_login'])}")
    details.append(f"Joined {_joined(acc['created'])}")
    if prof["location"]:
        details.append(f"From {prof['location']}")
    n = len(social.friends(db, acc))
    details.append(f"{n} friend{'' if n == 1 else 's'}")
    if not _is_me(ctx, name):
        if social.has_blocked(db, me, name):
            details.append("You've blocked them")
        elif social.is_friend(db, me, name):
            details.append("Your friend")
        elif social.asked(db, name, me):
            details.append("Wants to be friends")
        elif social.asked(db, me, name):
            details.append("You asked: waiting")
    about = _wrap(prof["about"], w) if prof["about"] else []
    if ctx.is_fullscreen:                            # picture, name under it, details beside
        gap = PIC_W + 2
        empty = [] if _draw_picture(ctx, social.picture(db, acc)) else PIC_EMPTY
        top = [empty[i] if i < len(empty) else "" for i in range(PIC_H + 1)]
        top[PIC_H] = name
        for i, d in enumerate(details[:PIC_H]):
            top[i] = top[i].ljust(gap) + _fit(d, w - gap)
        for d in details[PIC_H:]:                    # (more than fit beside the picture)
            top.append(" " * gap + _fit(d, w - gap))
        return top + ([""] + about if about else [])
    lines = [name + (f": {details[0]}" if role else "")]
    rest = details[1:] if role else details
    row = ""
    for d in rest:                                   # details two to a line where they fit
        if row and len(row) + 3 + len(d) <= w:
            lines.append(f"{row} - {d}")
            row = ""
        else:
            if row:
                lines.append(row)
            row = d
    if row:
        lines.append(row)
    return lines + about


def _show_profile(ctx, note=None):
    st = ctx.state
    db, me = ctx.db, ctx.user
    acc = admin.account(db, st.get("person", ""))
    if acc is None:
        return _screen(ctx, [st.get("person", ""), "", "There's no such account any more."],
                       [_act("b", "Back")], note)
    prof = social.profile(db, acc)
    lines = _profile_lines(ctx, acc, prof)
    if st.get("confirm"):
        return _question(ctx, lines, note)
    name = acc["name"]
    if _is_me(ctx, name):
        if not prof["about"] and not prof["location"]:
            lines += ["", "Tell people about yourself: E."]
        acts = [_act("p", "Picture"), _act("e", "Edit about you"),
                _act("w", "Edit where you are"),
                _act("o", "Friend online notices: " +
                     ("on" if prof["friend_notices"] else "off")),
                _act("t", "Screen saver: " + saver.minutes_label(_saver_minutes(ctx))),
                _act("s", "Saver: " + ((_saver_pick(ctx) or {}).get("title") or "none")),
                _act("b", "Back")]
        return _screen(ctx, lines, acts, note)
    acts = []
    if social.has_blocked(db, me, name):
        acts.append(_act("k", "Unblock"))
    else:
        if _online(name):
            acts.append(_act("s", "Send a note"))
        if _mail_page(ctx):
            acts.append(_act("m", "Send mail"))
        if social.is_friend(db, me, name):
            acts.append(_act("u", "Remove friend"))
        elif social.asked(db, name, me):
            acts += [_act("a", "Accept friend request"), _act("d", "Decline")]
        elif social.asked(db, me, name):
            acts.append(_act("a", "Take back friend request"))
        else:
            acts.append(_act("a", "Add friend"))
        acts.append(_act("k", "Block"))
    acts += [_act("r", "Report"), _act("b", "Back")]
    _screen(ctx, lines, acts, note)


# ---------------------------------------------------------------------------
# Profile pictures (station_pictures.py): sprites 0-3 in the top left corner
# ---------------------------------------------------------------------------
def _draw_picture(ctx, choices) -> bool:
    """Show a picture in the corner (full-screen mode). False: nothing drawn
    (no picture, or no sprites here), so the text placeholder shows instead."""
    if not choices or not ctx.game or not ctx.is_fullscreen:
        return False
    try:
        pic = pictures.compose(choices, pictures.load(ctx.log))
        sig = (tuple(pic["shapes"]), tuple(sorted(pic["colors"].items())), pic["background"])
        if not (ctx.state.get("pic_sig") == sig and 0 in ctx.game.sprites):   # (already up)
            pictures.draw(ctx.game, pic, PIC_X, PIC_Y)
            ctx.state["pic_sig"] = sig
    except Exception as e:
        ctx.log(f"picture: {type(e).__name__}: {e}")
        return False
    ctx.state["pic_on"] = ctx.state["pic_want"] = True
    ctx.badge_at(*BADGE_WITH_PICTURE)            # (sprite 7 would be under the picture)
    return True


def _options(data) -> list:
    """The picture screen's lines: [(choice, label)] (pictures/settings.toml)."""
    labels = dict(pictures.COLOR_KEYS)
    labels.update(dict(data["groups"]))
    return [(k, labels[k]) for k in data["screen"] if k in labels]


def _choices_for(key, data) -> list:
    s = data["settings"]
    if key in data["parts"]:
        return [n for n, _ in data["parts"][key]]
    if key == "ready":
        return [n for n, _, _ in data["ready"]]
    return list(s.get({"hair_color": "hair"}.get(key, key), []))


def _open_picture(ctx):
    if ctx.game is None:                             # (the VIC-20: no sprites)
        return "Pictures need a Commodore 64."
    data = pictures.load(ctx.log)
    have = social.picture(ctx.db, ctx.user)
    edit = dict(pictures.default(data))
    if have:
        edit.update(pictures._migrate(have, data))
    ctx.state.update(pic_edit=edit, pic_saved=bool(have))
    _view(ctx, "picture")
    apps.cursor_reset(ctx, "cur:picture")
    if not ctx.is_fullscreen:
        ctx.fullscreen(True)


def _step(ctx, key, by):
    """Change one line of the picture screen to its next/previous choice."""
    st = ctx.state
    data = pictures.load(ctx.log)
    edit = st["pic_edit"]
    if key == "kind":
        if edit.get("ready"):
            edit["ready"] = ""
            edit["background"] = pictures.default(data)["background"]
        elif data["ready"]:
            edit["ready"] = data["ready"][0][0]
            edit["background"] = ""                   # (the picture's own)
        return
    opts = _choices_for(key, data)
    if not opts:
        return
    now = edit.get(key)
    if key == "background" and not now and edit.get("ready"):
        pic = next((p for p in data["ready"] if p[0] == edit["ready"]), None)
        if pic and "background" in pic[1]:
            now = pictures.COLOR_NAMES[pic[1]["background"]]
    if now not in opts:                              # (what the screen shows for it)
        now = pictures.default(data).get(key)
    i = opts.index(now) if now in opts else -by
    edit[key] = opts[(i + by) % len(opts)]
    if key == "ready":
        edit["background"] = ""


def _picture_key(ctx, k):
    st = ctx.state
    if k == "s":
        try:
            social.set_picture(ctx.db, ctx.user, st["pic_edit"])
        except pictures.PictureError as e:
            return show(ctx, str(e))
        _view(ctx, "person", person=ctx.user, back=st.get("pic_back", "list"))
        return show(ctx, "Picture saved.")
    if k == "d" and st.get("pic_saved"):
        social.set_picture(ctx.db, ctx.user, None)
        _view(ctx, "person", person=ctx.user, back=st.get("pic_back", "list"))
        return show(ctx, "Picture removed.")
    if k == "x":
        _view(ctx, "person", person=ctx.user, back=st.get("pic_back", "list"))
        return show(ctx, "Not changed.")
    show(ctx)


def _show_picture(ctx, note=None):
    st = ctx.state
    w = ctx.width
    edit = st["pic_edit"]
    data = pictures.load(ctx.log)
    drawn = _draw_picture(ctx, edit)
    gap = PIC_W + 2
    beside = ["Your picture", "CRSR up/down: a line,", "left/right changes it",
              "", "S save  X cancel", "D no picture" if st.get("pic_saved") else ""]
    if not ctx.is_fullscreen:
        beside = ["Your picture (it shows in", "full-screen mode: F)",
                  "S save  X cancel" + ("  D none" if st.get("pic_saved") else ""), "", "", ""]
        gap = 0
    lines = [(("" if drawn or not ctx.is_fullscreen else PIC_EMPTY[i] if i < 5 else "")
              .ljust(gap) + _fit(beside[i], w - gap)).rstrip() for i in range(PIC_H)]
    rows = []
    ready = edit.get("ready")
    kind = "ready-made" if ready else "build your own"
    rows.append((("opt", "kind"), f" {'Kind':<15}< {kind} >"))
    if ready:
        rows.append((("opt", "ready"), f" {'Picture':<15}< {ready} >"))
        bg = edit.get("background") or "its own"
        rows.append((("opt", "background"), f" {'Background':<15}< {pictures.nice(bg)} >"))
    else:
        d = pictures.default(data)
        for key, label in _options(data):
            value = edit.get(key) if edit.get(key) in _choices_for(key, data) else d.get(key, "")
            rows.append((("opt", key), _fit(f" {label[:14]:<15}< {pictures.nice(value)} >", w)))
    _screen(ctx, lines, rows, note)


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------
def _ask_note(ctx, to):
    p = _online(to)
    if p is None:
        return show(ctx, f"{to} isn't online.")
    if p[0].lower() == ctx.user.lower():
        return show(ctx, "That's you!")
    problem = social.may_contact(ctx.db, ctx.user, p[0])
    if problem:
        return show(ctx, problem)
    ctx.state.update(step="note", to=p[0])
    ctx.ask(f"Note to {p[0]}:", NOTE_MAX)
    show(ctx)


def _link_here(ctx):
    """(page, title) of the page F4 was pressed on, for a note's link; None if
    the panel wasn't opened from a page (or from itself)."""
    here = ctx.came_from
    if not here or not here.get("page") or here["page"] == admin.page_key(Path(__file__).parent):
        return None
    return here["page"], here.get("title") or _page_title(here["page"])


def _page_title(key):
    """A page's menu title, from its page.toml (else its folder name)."""
    folder = PAGES / key
    try:
        with (folder / "page.toml").open("rb") as f:
            title = tomllib.load(f).get("title")
        if title:
            return str(title)
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return folder.name.split("-", 1)[-1].replace("-", " ").title()


def _may_go(ctx, page) -> bool:
    """Can this visitor open that page? (A link they can't follow isn't shown.)"""
    folder = PAGES / page
    try:
        return folder.is_dir() and admin.may_open(folder, ctx.role)
    except Exception:
        return False


def _send_note(ctx, to, text, link=None):
    if not text:
        return show(ctx, "Not sent.")
    me = ctx.user
    gap = _setting(ctx, "min_gap", 10.0)
    now = time.monotonic()
    with _lock:
        if now - _last_note.get(me.lower(), -1e9) < gap:
            return show(ctx, "Wait a few seconds, then send.")
    if _online(to) is None:
        return show(ctx, f"{to} has gone offline.")
    problem = social.may_contact(ctx.db, me, to)
    if problem:
        return show(ctx, problem)
    waiting = [n for n in notify.pending(to) if n.kind == "note" and n.sender == me]
    if len(waiting) >= _setting(ctx, "max_waiting", 3):
        return show(ctx, f"{to} hasn't read your last notes yet.")
    with _lock:
        _last_note[me.lower()] = now
    notify.send(to, "note", f"{me}: {text[:NOTE_MAX]}", sender=me, page=link)
    ctx.log(f"note from {me} to {to}" + (f" (link: {link})" if link else ""))
    show(ctx, f"Sent to {to}" + (" with the link." if link else "."))


def _send_all(ctx, text):
    if not text or not ctx.can("notices.all"):
        return show(ctx, "Not sent.")
    names = [p[0] for p in _people() if p[0].lower() != ctx.user.lower()]
    for name in names:
        notify.send(name, "admin", text, sender=ctx.user)
    try:
        admin.log(ctx.db, ctx.user, "notice", "everyone online", text)
    except Exception as e:
        ctx.log(f"action log: {e}")
    show(ctx, f"Sent to {len(names)} {'person' if len(names) == 1 else 'people'}.")


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _ask_report(ctx, name, context, place):
    ctx.state.update(step="report", report={"name": name, "context": context, "place": place})
    ctx.ask(f"Why report {name}?", NOTE_MAX)
    show(ctx)


# ---------------------------------------------------------------------------
def show(ctx, note=None):
    if not ctx.user:
        return ctx.show("Notices are for members.\n\nPlease log in first: choose Login "
                        "in the menu.")
    st = ctx.state
    st["pic_want"] = False
    _render(ctx, note)
    if not st.pop("pic_want", False) and st.get("pic_on") and ctx.game:
        pictures.hide(ctx.game)                      # (left the profile, or menu mode)
        st["pic_on"] = False
        ctx.badge_at()                               # (the badge's usual place again)


def _render(ctx, note):
    st = ctx.state
    view = st.get("view", "list")
    try:
        if view == "notice":
            n = notify.find(ctx.user, st.get("notice", -1))
            if n is not None:
                return _show_notice(ctx, n, note)
            st["view"] = "list"
        if view == "people":
            return _show_people(ctx, note)
        if view == "friends":
            return _show_friends(ctx, note)
        if view == "blocked":
            return _show_blocked(ctx, note)
        if view == "person":
            return _show_profile(ctx, note)
        if view == "picture":
            return _show_picture(ctx, note)
    except Exception as e:                           # (the database went away...)
        ctx.log(f"notices: {type(e).__name__}: {e}")
        st["view"] = "list"
        note = "Sorry, that didn't work. Try again."
    if st.get("confirm"):
        return _question(ctx, [f"Notices for {ctx.user}"], note)
    _show_list(ctx, note)
