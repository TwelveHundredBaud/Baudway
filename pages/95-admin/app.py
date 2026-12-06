"""Admin: moderators and owners look after the site from a C64.

Only moderators and owners see this page (access = "moderator" in page.toml).
Each part needs a permission (see simplenet_admin.py); owners have them all,
moderators the ones owners gave them. Everything done here goes into the
action log with who did it and the reason.

    1 Who's online     kick (kick), ban (ban), stop new accounts from their
                       address (registration); addresses need ips.view
    2 Bans             the bans in force, with reasons (bans.view); unban (ban)
    3 Accounts         every account by name, or find one by part of its
                       name: ban / unban (ban), clear their profile
                       picture and text (profiles); owners also make
                       moderators and give them permissions
    4 Pages            who may open each page (pages)
    5 Action log       (log.view)
    6 New accounts     close or open them, blocked addresses (registration)
    7 Reports          reports from visitors about others: read, look up
                       the account, close with what was done (reports;
                       reports about moderators and owners: owners only)

The page opens in full-screen mode: choose with CRSR up/down and RETURN,
like the menu (in menu mode the entries are numbered: 1-9). The letter
keys shown in brackets work too, and X goes back.

Owners themselves are made on the server machine:
    python3 simplenet_admin.py role NAME owner
"""
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_social as social
import simplenet_notify as notify

BACK, TOGGLE, CLOSED = "\x00back", "\x00toggle", "\x00closed"   # special list entries
FIND, ALL = "\x00find", "\x00all"

GROUP_KEYS = {"g": "guest", "u": "user", "m": "moderator", "o": "owner"}
REASON_MAX = 35


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _staff(ctx) -> bool:
    return ctx.role in ("moderator", "owner")


def _rows(ctx, head, rows, keys="", note=None):
    """A list screen: head, the rows as a cursor list (with Back at the end,
    except on the main menu), keys, note."""
    view = ctx.state.get("view", "main")
    if view != "main":
        rows = list(rows) + [(BACK, "Back")]
    room = ctx.height - 4 - (2 if note else 0)
    out = [head[:ctx.width], apps.RULE] + apps.cursor_list(ctx, f"list:{view}", rows, room)
    out += [""] * (room + 2 - len(out))
    out += ["", (f"{apps.cursor_hint(ctx)} choose  " + keys).rstrip()]
    if note:
        out += ["", note]
    ctx.show("\n".join(out))


def _actions(ctx, acts) -> list[str]:
    """A detail screen's actions ("K kick", ...) as a cursor list: RETURN on
    one does what its letter does."""
    items = []
    for a in acts:
        letter, _, label = a.partition(" ")
        items.append((letter.lower(), f" {label[:1].upper()}{label[1:]} ({letter.upper()})"))
    return apps.cursor_list(ctx, f"acts:{ctx.state.get('view')}", items, len(items))


def _go(ctx, view, note=None, **extra):
    st = ctx.state
    if view != st.get("view"):
        apps.cursor_reset(ctx, f"acts:{view}")
    st.update(view=view, **extra)
    show(ctx, note)


def _ask(ctx, what, prompt, max_len=REASON_MAX):
    ctx.state["asking"] = what
    ctx.ask(prompt, max_len)
    show(ctx)


def _session_name(s) -> str:
    return s.user or "(guest)"


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    ctx.state["view"] = "main"
    show(ctx)


def notices_at_login(db, user_id, name):
    """simplenet_notify.py: staff who may see reports hear about open ones."""
    acc = admin.account(db, uid=user_id)
    if acc is None or acc["role"] not in ("moderator", "owner"):
        return
    n = len(admin.reports(db, acc["name"], acc["role"]))
    if n:
        notify.send(name, "admin", f"{n} open report{'' if n == 1 else 's'} to look at",
                    page=admin.page_key(Path(__file__).parent), key="reports-open")


def update(ctx):
    show(ctx)


def key(ctx, key):
    if not _staff(ctx):
        return show(ctx)
    st, k = ctx.state, key.lower()
    view = st.get("view", "main")
    nav = apps.cursor_keys(ctx)                # CRSR + RETURN, or 1-9 + - in menu mode
    if st.get("confirm"):                      # a Y / N question on screen
        if k in nav:
            k = apps.cursor_key(ctx, "acts:confirm", k)
            if k is None:
                return show(ctx)
        return _confirm_key(ctx, k)
    pick = None
    if view == "log" and k in ("up", "down", "return", "+", "-"):
        k = {"up": "p", "down": "n", "return": "x", "+": "n", "-": "p"}[k]
    elif k in nav and (view == "main" or view in LISTS):
        pick = apps.cursor_key(ctx, f"list:{view}", k)
        if pick is None:
            return show(ctx)
        if pick == BACK:
            k, pick = "x", None
    elif k in nav:                             # a detail screen's actions
        k = apps.cursor_key(ctx, f"acts:{view}", k)
        if k is None:
            return show(ctx)

    if view == "main":
        if pick:
            for k in ("account", "target", "pending", "report", "find"):
                st.pop(k, None)                # (each part starts fresh)
            return _go(ctx, pick)
        return show(ctx)
    if k == "x":                               # back
        parent = {"person": "online", "ban": "bans", "perms": "account", "account": "accounts",
                  "page": "pages", "block": "registration", "report": "reports",
                  "closed": "reports"}.get(view, "main")
        if view == "account" and st.get("report"):
            parent = "report"                  # (looked up from a report)
        return _go(ctx, parent)
    handler = KEYS.get(view)
    if handler:
        return handler(ctx, k, pick)
    show(ctx)


def line(ctx, text):
    st = ctx.state
    what = st.pop("asking", None)
    text = " ".join(text.split())
    if what and _staff(ctx):
        return ANSWERS[what](ctx, text)
    show(ctx)


def cancel(ctx):
    st = ctx.state
    st.pop("asking", None)
    st.pop("pending", None)
    if st.get("view") == "account" and not st.get("account"):
        return _go(ctx, "accounts")            # (RUN/STOP at "Name, or part of it")
    show(ctx, "Stopped.")


# The permission each screen needs (see PARTS and _may)
NEEDS = {"online": None, "person": None, "bans": "bans.view", "ban": "bans.view",
         "accounts": "accounts", "account": "accounts", "perms": "accounts", "pages": "pages", "page": "pages",
         "log": "log.view", "registration": "registration", "block": "registration",
         "reports": "reports", "report": "reports", "closed": "reports"}


def show(ctx, note=None):
    st = ctx.state
    if not _staff(ctx):
        return ctx.show("This page is for moderators and owners.")
    view = st.get("view", "main")
    if view != "main" and not _may(ctx, NEEDS.get(view)):
        st.clear()                             # (a permission was taken away meanwhile)
        st["view"] = "main"
        note = "You don't have that permission."
        view = "main"
    if ctx.question:                           # (typing: keep the screen short)
        return ctx.show(st.get("asking_title", "Admin") + ("\n\n" + note if note else ""))
    if st.get("confirm") == "ban-block":
        name = st["pending"]["account"]["name"]
        items = [("y", " Yes, block the address too (Y)"), ("n", " No, just the ban (N)")]
        return ctx.show(f"Ban {name}\n\nAlso stop new accounts from their address?\n\n"
                        + "\n".join(apps.cursor_list(ctx, "acts:confirm", items, 2)))
    VIEWS.get(view, _main)(ctx, note)


# ---------------------------------------------------------------------------
# Main menu
# ---------------------------------------------------------------------------
PARTS = [("online", "Who's online", None),
         ("bans", "Bans", "bans.view"),
         ("accounts", "Accounts", "accounts"),
         ("pages", "Pages", "pages"),
         ("log", "Action log", "log.view"),
         ("registration", "New accounts", "registration"),
         ("reports", "Reports", "reports")]


def _may(ctx, permission) -> bool:
    if permission is None:
        return True
    if permission == "reports":                # (owners see reports about anyone)
        return ctx.role == "owner" or ctx.can("reports")
    if permission == "accounts":               # (looking up accounts: owners, or to ban)
        return ctx.role == "owner" or ctx.can("ban")
    return ctx.can(permission)


def _main(ctx, note):
    rows = []
    for view, title, permission in PARTS:
        if not _may(ctx, permission):
            continue
        if view == "online":
            title += f" ({len(admin.online())})"
        elif view == "registration":
            title += ": open" if admin.registration_open(ctx.db) else ": closed"
        elif view == "reports":
            title += f" ({len(admin.reports(ctx.db, ctx.user, ctx.role))} open)"
        rows.append((view, title))
    _rows(ctx, f"Admin - {ctx.user} ({ctx.role})", rows, "", note)


# ---------------------------------------------------------------------------
# Who's online
# ---------------------------------------------------------------------------
def _online(ctx, note):
    rows = []
    for s in admin.online():
        where = s.page.title if s.page else "-"
        rows.append((s, f"{_session_name(s)[:11]:<11} {s.role[:5]:<5} {where}"))
    _rows(ctx, f"Online: {len(rows)}", rows, "X back", note)


def _online_key(ctx, k, pick):
    if pick is not None:
        return _go(ctx, "person", target=pick)
    show(ctx)


def _person_actions(ctx, s) -> list[str]:
    acts = []
    me_role = ctx.role
    is_me = s.user and ctx.user and s.user.lower() == ctx.user.lower()
    if not is_me and admin.outranks(me_role, s.role):
        if ctx.can("kick"):
            acts.append("K kick")
        if s.user and ctx.can("ban"):
            acts.append("B ban")
    if not is_me and ctx.can("registration") and s.role != "owner":
        acts.append("N no new accounts")
    return acts


def _person(ctx, note):
    s = ctx.state.get("target")
    if s not in admin.online():
        return _go(ctx, "online", "They have disconnected.")
    out = [f"{s.user} ({s.role})" if s.user else "A guest",
           f"On {s.page.title if s.page else '-'}, connected {admin.when_ts(s.connected)}"]
    if ctx.can("ips.view"):
        out.append(f"Address: {s.peer[0]}")
    if note:
        out += ["", note]
    out += [""] + _actions(ctx, _person_actions(ctx, s) + ["X back"])
    ctx.show("\n".join(out))


def _person_key(ctx, k, pick):
    s = ctx.state.get("target")
    acts = [a[0].lower() for a in _person_actions(ctx, s)] if s in admin.online() else []
    if k not in acts:
        return show(ctx)
    name = _session_name(s)
    st = ctx.state
    if k == "k":
        st["asking_title"] = f"Disconnect {name}"
        return _ask(ctx, "kick", "Reason (they will see it):")
    if k == "b":
        acc = admin.account(ctx.db, s.user)
        if acc is None:
            return show(ctx, "No account by that name any more.")
        st["pending"] = {"account": acc, "back": "online"}
        st["asking_title"] = f"Ban {acc['name']}"
        return _ask(ctx, "ban-reason", "Reason for the ban:")
    if k == "n":
        st["pending"] = {"ip": s.peer[0], "label": name, "back": "person"}
        st["asking_title"] = f"No new accounts from {name}'s address"
        return _ask(ctx, "block-reason", "Reason:")


def _answer_kick(ctx, reason):
    s = ctx.state.get("target")
    if s not in admin.online():
        return _go(ctx, "online", "They had already disconnected.")
    name = _session_name(s)
    text = "You have been disconnected by a moderator."
    if reason:
        text += f"\n\nReason: {reason}"
    s.kick(text)
    target = name if s.user else f"a guest on {s.page.title if s.page else '-'}"
    admin.log(ctx.db, ctx.user, "kick", target, reason)
    _go(ctx, "online", f"{name} disconnected.")


# ---------------------------------------------------------------------------
# Banning (from Who's online or Accounts)
# ---------------------------------------------------------------------------
def _answer_ban_reason(ctx, reason):
    ctx.state["pending"]["reason"] = reason
    _ask(ctx, "ban-days", "Days (just RETURN: until lifted):", 4)


def _answer_ban_days(ctx, text):
    st = ctx.state
    p = st["pending"]
    try:
        p["days"] = max(0, int(text or "0"))
    except ValueError:
        return _ask(ctx, "ban-days", "Days, as a number (RETURN: until lifted):", 4)
    if ctx.can("registration"):
        st["confirm"] = "ban-block"
        return show(ctx)
    _do_ban(ctx, False)


def _do_ban(ctx, block_too: bool):
    st = ctx.state
    p = st.pop("pending")
    acc = admin.account(ctx.db, uid=p["account"]["id"])
    if acc is None or not admin.outranks(ctx.role, acc["role"]):
        return _go(ctx, p["back"], "You can't ban that account.")
    ban = admin.ban(ctx.db, acc, ctx.user, p["reason"], p["days"])
    note = f"{acc['name']} is banned" + (f" for {p['days']} days." if p["days"] else ".")
    if block_too and ban and ban["ip"]:
        admin.block_registration(ctx.db, ban["ip"], ctx.user, p["reason"], label=acc["name"])
        note += " No new accounts from their address."
    elif block_too:
        note += " (No address known to block.)"
    if p["back"] == "account":
        return _go(ctx, "account", note, account=acc)
    _go(ctx, p["back"], note)


def _confirm_key(ctx, k):
    st = ctx.state
    what = st.pop("confirm")
    if what == "ban-block":
        return _do_ban(ctx, k == "y")
    show(ctx)


# ---------------------------------------------------------------------------
# Bans
# ---------------------------------------------------------------------------
def _bans(ctx, note):
    rows = []
    for b in admin.bans(ctx.db):
        until = f"until {admin.when(b['ends'])}" if b["ends"] else "until lifted"
        rows.append((b, f"{b['name'][:12]:<12} {until}"))
    _rows(ctx, f"Bans in force: {len(rows)}", rows, "X back", note)


def _bans_key(ctx, k, pick):
    if pick is not None:
        return _go(ctx, "ban", target=pick)
    show(ctx)


def _ban_actions(ctx, b) -> list[str]:
    acc = admin.account(ctx.db, uid=b["user_id"])
    if ctx.can("ban") and (acc is None or admin.outranks(ctx.role, acc["role"])):
        return ["U unban"]
    return []


def _ban(ctx, note):
    b = ctx.state["target"]
    out = [f"{b['name']}, banned {admin.when(b['created'])} by {b['banned_by']}",
           f"Until {admin.when(b['ends'])}" if b["ends"] else "Until lifted"]
    if ctx.can("ips.view"):
        out.append(f"Address: {b['ip'] or 'not known'}")
    out.append(f"Reason: {b['reason'] or '(none given)'}")
    if note:
        out += ["", note]
    out += [""] + _actions(ctx, _ban_actions(ctx, b) + ["X back"])
    ctx.show("\n".join(out))


def _ban_key(ctx, k, pick):
    if k == "u" and _ban_actions(ctx, ctx.state["target"]):
        ctx.state["asking_title"] = f"Unban {ctx.state['target']['name']}"
        return _ask(ctx, "unban-reason", "Reason (RETURN: none):")
    show(ctx)


def _answer_unban(ctx, reason):
    b = ctx.state["target"]
    admin.unban(ctx.db, b["id"], b["name"], ctx.user, reason)
    _go(ctx, "bans", f"{b['name']} is no longer banned.")


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
def _accounts(ctx, note):
    """Every account by name (or those whose names contain the part
    searched for), with their group and last login."""
    st = ctx.state
    part = st.get("find", "")
    found = admin.accounts(ctx.db, part)
    banned = {b["user_id"] for b in admin.bans(ctx.db)}
    rows = [(FIND, " Find a name..."), (ALL, " Show everyone")] if part else [(FIND, " Find a name...")]
    rows.append(apps.GAP)
    for a in found:
        mark = "B" if a["id"] in banned else {"owner": "O", "moderator": "M"}.get(a["role"], " ")
        last = admin.when(a["last_login"]) if a["last_login"] else "never"
        rows.append((a["id"], f"{mark} {a['name'][:16]:<16} {last}" if ctx.width >= 32
                     else f"{mark} {a['name']}"))      # (VIC-20: no room for the date)
    if not found:
        rows.append((None, "  No account has that in its name."))
    head = (f"Accounts with \"{part[:12]}\": {len(found)}" if part
            else f"Accounts: {len(found)}  O owner M mod B banned")
    _rows(ctx, head, rows, "X back", note)


def _accounts_key(ctx, k, pick):
    st = ctx.state
    if pick == FIND:
        st["asking_title"] = "Accounts"
        return _ask(ctx, "account-name", "Name, or part of it:", 16)
    if pick == ALL:
        st.pop("find", None)
        apps.cursor_reset(ctx, "list:accounts")
        return show(ctx)
    if isinstance(pick, int):
        acc = admin.account(ctx.db, uid=pick)
        if acc is None:
            return show(ctx, "That account has been removed.")
        return _go(ctx, "account", account=acc)
    show(ctx)


def _account(ctx, note):
    st = ctx.state
    acc = st.get("account")
    if acc is None:
        return _go(ctx, "accounts", note)
    acc = admin.account(ctx.db, uid=acc["id"]) or acc      # (fresh)
    st["account"] = acc
    out = [f"{acc['name']} ({acc['role']})",
           f"Made {admin.when(acc['created'])}, last login {admin.when(acc['last_login'])}"]
    ban = admin.active_ban(ctx.db, acc["id"])
    if ban:
        out.append(admin.ban_message(ban).replace("This account is banned", "Banned"))
    if acc["role"] == "moderator":
        perms = sorted(admin.permissions_of(ctx.db, acc["id"]))
        out.append("Permissions: " + (", ".join(perms) or "none"))
    if note:
        out += ["", note]
    out += [""] + _actions(ctx, _account_actions(ctx, acc, ban) + ["X back"])
    ctx.show("\n".join(out))


def _account_actions(ctx, acc, ban) -> list[str]:
    acts = []
    mine = ctx.user and acc["name"].lower() == ctx.user.lower()
    if not mine and ctx.can("ban") and admin.outranks(ctx.role, acc["role"]):
        acts.append("U unban" if ban else "B ban")
    if ctx.role == "owner" and not mine:
        if acc["role"] == "user":
            acts.append("M moderator")
        elif acc["role"] == "moderator":
            acts += ["D make user", "P permissions"]
    if not mine and ctx.can("profiles") and admin.outranks(ctx.role, acc["role"]):
        acts.append("C clear profile")
    if ctx.state.get("find"):                 # (Back returns to the search)
        acts.append("A all accounts")
    return acts


def _answer_account_name(ctx, name):
    """Find: a whole name opens that account; part of one lists the
    accounts that have it in their names."""
    st = ctx.state
    if not name:
        return _go(ctx, "accounts")
    acc = admin.account(ctx.db, name)
    if acc is not None:
        return _go(ctx, "account", account=acc)
    st["find"] = name
    apps.cursor_reset(ctx, "list:accounts")
    _go(ctx, "accounts")


def _account_key(ctx, k, pick):
    st = ctx.state
    acc = st.get("account")
    if acc is None:
        return show(ctx)
    ban = admin.active_ban(ctx.db, acc["id"])
    acts = [a[0].lower() for a in _account_actions(ctx, acc, ban)]
    if k not in acts:
        return show(ctx)
    if k == "a" and st.get("find"):
        st.pop("account", None)
        st.pop("find", None)
        apps.cursor_reset(ctx, "acts:account")
        apps.cursor_reset(ctx, "list:accounts")
        return _go(ctx, "accounts")
    if k == "b":
        st["pending"] = {"account": acc, "back": "account"}
        st["asking_title"] = f"Ban {acc['name']}"
        return _ask(ctx, "ban-reason", "Reason for the ban:")
    if k == "u":
        st["target"] = {"id": ban["id"], "name": acc["name"]}
        st["asking_title"] = f"Unban {acc['name']}"
        return _ask(ctx, "account-unban", "Reason (RETURN: none):")
    if k in ("m", "d"):
        role = "moderator" if k == "m" else "user"
        admin.set_role(ctx.db, acc["id"], role)
        admin.log(ctx.db, ctx.user, "role", acc["name"], role)
        return show(ctx, f"{acc['name']} is now a {role}.")
    if k == "p":
        return _go(ctx, "perms")
    if k == "c":
        return show(ctx, social.clear_profile(ctx.db, acc, ctx.user))


def _answer_account_unban(ctx, reason):
    t = ctx.state["target"]
    admin.unban(ctx.db, t["id"], t["name"], ctx.user, reason)
    _go(ctx, "account", f"{t['name']} is no longer banned.")


# ---------------------------------------------------------------------------
# A moderator's permissions (owners)
# ---------------------------------------------------------------------------
def _perms(ctx, note):
    acc = ctx.state["account"]
    have = admin.permissions_of(ctx.db, acc["id"])
    rows = [(name, f"{'*' if name in have else ' '} {name}  {text}")
            for name, text in admin.all_permissions().items()]
    _rows(ctx, f"{acc['name']} (* = has it)", rows, "gives/takes", note)


def _perms_key(ctx, k, pick):
    acc = ctx.state["account"]
    if pick is None or ctx.role != "owner" or admin.role_of(ctx.db, acc["id"]) != "moderator":
        return show(ctx)
    on = pick not in admin.permissions_of(ctx.db, acc["id"])
    admin.set_permission(ctx.db, acc["id"], pick, on)
    admin.log(ctx.db, ctx.user, "give" if on else "take", acc["name"], pick)
    show(ctx, f"{pick}: {'given' if on else 'taken away'}.")


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def _pages(ctx, note):
    rows = []
    for depth, folder, title in admin.page_tree():
        level, source = admin.access_of(folder)
        mark = level[0].upper() + ("*" if source == "Admin page" else " ")
        rows.append((folder, f"{mark} {'  ' * depth}{title}"))
    _rows(ctx, "Pages (* = set here)", rows, "X back", note)


def _pages_key(ctx, k, pick):
    if pick is not None:
        return _go(ctx, "page", target=pick)
    show(ctx)


def _page(ctx, note):
    folder = ctx.state["target"]
    level, source = admin.access_of(folder)
    file_level, file_source = admin.access_of(folder, page_file_only=True)
    names = {"guest": "guests", "user": "users", "moderator": "moderators", "owner": "owners"}
    out = [admin.page_key(folder),
           f"Open to: {names[level]}" + (" and up" if level != "owner" else ""),
           f"Set by: {source}"]
    if source == "Admin page":
        out.append(f"(without it: {names[file_level]}, from {file_source})")
    if note:
        out += ["", note]
    out += [""] + _actions(ctx, ["G guests and up", "U users and up", "M moderators and up",
                                 "O owners only", "R as page.toml says", "X back"])
    ctx.show("\n".join(out))


def _page_key(ctx, k, pick):
    folder = ctx.state["target"]
    if k in GROUP_KEYS:
        admin.set_access(ctx.db, folder, GROUP_KEYS[k], ctx.user)
        return show(ctx, "Changed.")
    if k == "r":
        admin.set_access(ctx.db, folder, None, ctx.user)
        return show(ctx, "Back to the page.toml setting.")
    show(ctx)


# ---------------------------------------------------------------------------
# Action log
# ---------------------------------------------------------------------------
def _log(ctx, note):
    st, w = ctx.state, ctx.width
    per = max(1, (ctx.height - 3) // 2)
    total, rows = admin.read_log(ctx.db, st.get("first", 0), per)
    st["total"] = total
    head = "Action log" + (f" [{st.get('first', 0) + 1}-{st.get('first', 0) + len(rows)}"
                           f" of {total}]" if total > per else "")
    out = [head]
    for at, actor, action, target, reason in rows:
        out.append(f"{admin.when(at)} {actor}: {action}"[:w])
        out.append(f"  {target}" + (f" - {reason}" if reason else ""))
    if not rows:
        out += ["", "Nothing yet."]
    out += [""] * (2 * per + 1 - len(out))
    more = "CRSR up/down" if ctx.is_fullscreen else "+ / -"
    out.append((f"{more}: more  " if total > per else "") +
               ("RETURN back" if ctx.is_fullscreen else "X back"))
    if note:
        out.append(note)
    ctx.show("\n".join(line[:w] for line in out))


def _log_key(ctx, k, pick):
    per = max(1, (ctx.height - 3) // 2)
    st = ctx.state
    if k == "n" and st.get("first", 0) + per < st.get("total", 0):
        st["first"] = st.get("first", 0) + per
    elif k == "p":
        st["first"] = max(0, st.get("first", 0) - per)
    show(ctx)


# ---------------------------------------------------------------------------
# New accounts
# ---------------------------------------------------------------------------
def _registration(ctx, note):
    is_open = admin.registration_open(ctx.db)
    see_ip = ctx.can("ips.view")
    rows = []
    for b in admin.registration_blocks(ctx.db):
        who = b["ip"] if see_ip else f"by {b['blocked_by']}"
        rows.append((b, f"{who} {admin.when(b['created'])}"))
    head = f"New accounts: {'open' if is_open else 'CLOSED'}, {len(rows)} blocked"
    rows.insert(0, (TOGGLE, "Close new accounts (C)" if is_open else "Open new accounts (O)"))
    _rows(ctx, head, rows, "X back", note)


def _registration_key(ctx, k, pick):
    if pick == TOGGLE:
        k, pick = ("c" if admin.registration_open(ctx.db) else "o"), None
    if pick is not None:
        return _go(ctx, "block", target=pick)
    if k in ("c", "o"):
        admin.set_setting(ctx.db, "registration", "open" if k == "o" else "closed")
        admin.log(ctx.db, ctx.user, "new accounts", "", "opened" if k == "o" else "closed")
        return show(ctx, "New accounts are " + ("open." if k == "o" else "closed."))
    show(ctx)


def _block(ctx, note):
    b = ctx.state["target"]
    out = [f"Blocked {admin.when(b['created'])} by {b['blocked_by']}"]
    if ctx.can("ips.view"):
        out.append(f"Address: {b['ip']}")
    out.append(f"Reason: {b['reason'] or '(none given)'}")
    if note:
        out += ["", note]
    out += [""] + _actions(ctx, ["U unblock", "X back"])
    ctx.show("\n".join(out))


def _block_key(ctx, k, pick):
    if k == "u":
        b = ctx.state["target"]
        admin.unblock_registration(ctx.db, b["ip"], ctx.user)
        return _go(ctx, "registration", "Unblocked.")
    show(ctx)


def _answer_block(ctx, reason):
    st = ctx.state
    p = st.pop("pending")
    admin.block_registration(ctx.db, p["ip"], ctx.user, reason, label=p["label"])
    _go(ctx, p["back"], f"No new accounts from {p['label']}'s address.")


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _reports(ctx, note):
    rows = [(r["id"], f"{r['target'][:10]:<10} {r['reporter'][:10]:<10} "
                      f"{admin.when(r['created'])}")
            for r in admin.reports(ctx.db, ctx.user, ctx.role)]
    rows.append((CLOSED, "Closed reports (H)"))
    _rows(ctx, f"Open reports: {len(rows) - 1}", rows, "X back", note)


def _reports_key(ctx, k, pick):
    if pick == CLOSED:
        k, pick = "h", None
    if pick is not None:
        return _go(ctx, "report", report=pick)
    if k == "h":
        return _go(ctx, "closed")
    show(ctx)


def _closed(ctx, note):
    rows = [(r["id"], f"{r['target'][:10]:<10} {r['closed_by'] or '':<10} "
                      f"{admin.when(r['closed'])}")
            for r in admin.reports(ctx.db, ctx.user, ctx.role, closed=True)]
    _rows(ctx, "Closed reports", rows, "X back", note)


def _closed_key(ctx, k, pick):
    if pick is not None:
        return _go(ctx, "report", report=pick)
    show(ctx)


def _visible_report(ctx):
    r = admin.get_report(ctx.db, ctx.state.get("report", -1))
    if r and admin.may_see_report(ctx.db, ctx.user, ctx.role, r["target_role"]):
        return r
    return None


def _report(ctx, note):
    r = _visible_report(ctx)
    if r is None:
        return _go(ctx, "reports", "That report isn't there.")
    out = [f"Report #{r['id']} about {r['target']} ({r['target_role']})",
           f"From {r['reporter']}, {admin.when(r['created'])}"
           + (f", in {r['place']}" if r["place"] else ""),
           f"Reason: {r['reason']}"]
    if r["context"]:
        out.append(f"What was said: {r['context']}")
    if r["closed"]:
        out.append(f"Closed {admin.when(r['closed'])} by {r['closed_by']}: {r['outcome'] or '-'}")
    if note:
        out += ["", note]
    keys = ["A account"] + ([] if r["closed"] else ["C close"]) + ["X back"]
    out += [""] + _actions(ctx, keys)
    ctx.show("\n".join(out))


def _report_key(ctx, k, pick):
    r = _visible_report(ctx)
    if r is None:
        return _go(ctx, "reports")
    st = ctx.state
    if k == "a":
        acc = admin.account(ctx.db, uid=r["target_id"])
        if acc is None:
            return show(ctx, "That account has been removed.")
        if not _may(ctx, "accounts"):
            return show(ctx, "Looking up accounts needs the ban permission.")
        return _go(ctx, "account", account=acc)
    if k == "c" and not r["closed"]:
        st["asking_title"] = f"Close report #{r['id']} about {r['target']}"
        return _ask(ctx, "report-close", "What was done (e.g. warned):")
    show(ctx)


def _answer_report_close(ctx, outcome):
    r = _visible_report(ctx)
    if r is None or r["closed"]:
        return _go(ctx, "reports")
    admin.close_report(ctx.db, r["id"], ctx.user, outcome or "closed")
    notify.clear(ctx.user, key="reports-open")
    _go(ctx, "reports", f"Report #{r['id']} closed.")


# ---------------------------------------------------------------------------
LISTS = ("online", "bans", "accounts", "perms", "pages", "registration", "reports",
         "closed")                             # cursor lists
VIEWS = {"main": _main, "online": _online, "person": _person, "bans": _bans,
         "ban": _ban, "accounts": _accounts, "account": _account, "perms": _perms, "pages": _pages,
         "page": _page, "log": _log, "registration": _registration, "block": _block,
         "reports": _reports, "closed": _closed, "report": _report}
KEYS = {"online": _online_key, "person": _person_key, "bans": _bans_key, "ban": _ban_key,
        "accounts": _accounts_key, "account": _account_key, "perms": _perms_key, "pages": _pages_key,
        "page": _page_key, "log": _log_key, "registration": _registration_key,
        "block": _block_key, "reports": _reports_key, "closed": _closed_key,
        "report": _report_key}
ANSWERS = {"kick": _answer_kick, "ban-reason": _answer_ban_reason,
           "ban-days": _answer_ban_days, "unban-reason": _answer_unban,
           "account-name": _answer_account_name, "account-unban": _answer_account_unban,
           "block-reason": _answer_block, "report-close": _answer_report_close}
