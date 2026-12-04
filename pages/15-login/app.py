"""Login: log in, make an account, log out.

Once logged in, every app sees the name as ctx.user for the rest of the visit
(the chat uses it, for example), and pages open to users appear in the menu
(see simplenet_admin.py). Banned accounts can't log in. Accounts
are kept in the MariaDB table `users` (see simplenet_users.py). After logging
in, the visitor is told how many new letters wait for them on the Mail page.

Now and then (see pages/44-oneliners/config.toml ask_days) logging in asks
"Leave a one-liner?": Y opens the one-liners page ready to write, N goes on,
D means don't ask again. config.toml oneliners_page names that page (empty:
never asks).
"""
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_users as users

PAGES = Path(__file__).resolve().parent.parent
ONELINER_QUESTION = "Leave a one-liner?\nY yes  N not now  D don't ask again"

RULES = (f"Names: {users.NAME_MIN}-{users.NAME_MAX} letters, digits or - _ . "
         f"Passwords: at least {users.PASSWORD_MIN} characters.\n"
         "The line to the server isn't encrypted, so please don't use a "
         "password you use anywhere else.")


def enter(ctx):
    ctx.state.clear()
    show(ctx)


def key(ctx, key):
    k = key.lower()
    st = ctx.state
    if st.get("step") == "oneliner":                # "Leave a one-liner?"
        welcome = st.pop("welcome", "")
        st.clear()
        if k == "y":
            return ctx.go(_oneliners_key(ctx), {"write": True})
        if k == "d":
            app, me = _oneliners_app(ctx), admin.account(ctx.db, ctx.user)
            if app and me:
                app.never_ask(ctx.db, me["id"])
            return show(ctx, welcome + " You won't be asked again about one-liners.")
        return show(ctx, welcome)
    if ctx.user:
        if k == "o":
            name = ctx.user
            ctx.logout()
            return show(ctx, f"Goodbye, {name}. You are logged out.")
    elif k == "l":
        ctx.state.update(step="login-name")
        ctx.ask("Your name (RUN/STOP to cancel):", users.NAME_MAX)
    elif k == "r":
        problem = ctx.can_register()          # (closed, or blocked: say so first)
        if problem:
            return show(ctx, problem)
        ctx.state.update(step="new-name")
        ctx.ask("Choose a name (RUN/STOP to cancel):", users.NAME_MAX)
    show(ctx)


def line(ctx, text):
    st = ctx.state
    step = st.get("step")
    if step == "login-name":
        if not text.strip():
            return cancel(ctx)
        st.update(step="login-password", name=text.strip())
        ctx.ask("Password:", users.PASSWORD_MAX, hidden=True)
        return show(ctx)
    if step == "login-password":
        problem = ctx.login(st.pop("name", ""), text)
        st.clear()
        if problem:
            return show(ctx, problem)
        return _welcome(ctx, f"Welcome back, {ctx.user}!" + new_mail(ctx))
    if step == "new-name":
        name = text.strip()
        if not name:
            return cancel(ctx)
        problem = users.name_problem(name)
        if problem:
            ctx.ask("Choose a name (RUN/STOP to cancel):", users.NAME_MAX)
            return show(ctx, problem)
        st.update(step="new-password", name=name)
        ctx.ask("Choose a password:", users.PASSWORD_MAX, hidden=True)
        return show(ctx)
    if step == "new-password":
        problem = users.password_problem(text, st.get("name", ""))
        if problem:
            ctx.ask("Choose a password:", users.PASSWORD_MAX, hidden=True)
            return show(ctx, problem)
        st.update(step="new-again", password=text)
        ctx.ask("The same password again:", users.PASSWORD_MAX, hidden=True)
        return show(ctx)
    if step == "new-again":
        if text != st.get("password"):
            st.update(step="new-password", password=None)
            ctx.ask("Choose a password:", users.PASSWORD_MAX, hidden=True)
            return show(ctx, "The two passwords were different. Try again.")
        problem = ctx.register(st["name"], text)
        name = st["name"]
        st.clear()
        if problem:
            return show(ctx, problem)
        ctx.log(f"new account: {name}")
        return _welcome(ctx, f"Welcome, {name}! Your account is ready and you are logged in.")
    show(ctx)


def _oneliners_key(ctx) -> str:
    return str(ctx.config.get("oneliners_page", "") or "").strip("/")


def _oneliners_app(ctx):
    """The one-liners page's app (for should_ask / never_ask), or None."""
    key = _oneliners_key(ctx)
    if not key or not (PAGES / key / "app.py").is_file():
        return None
    try:
        app = apps.load_app(PAGES / key)
    except Exception as e:
        ctx.log(f"oneliners_page {key!r}: {e}")
        return None
    return app if hasattr(app, "should_ask") else None


def _welcome(ctx, note):
    """Logged in: the welcome, and "Leave a one-liner?" when it's time."""
    app, me = _oneliners_app(ctx), admin.account(ctx.db, ctx.user)
    try:
        ask = bool(app and me and app.should_ask(ctx.db, me["id"]))
    except Exception as e:
        ctx.log(f"one-liners: {e}")
        ask = False
    if ask:
        ctx.state.update(step="oneliner", welcome=note)
        return show(ctx, note + "\n\n" + ONELINER_QUESTION)
    show(ctx, note)


def new_mail(ctx) -> str:
    """' You have 2 new letters in Mail.', or '' (none, or no Mail page)."""
    try:
        with ctx.db.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM mail JOIN users ON users.id = mail.recipient_id "
                        "WHERE users.name_key = %s AND mail.read_at IS NULL "
                        "AND NOT mail.recipient_deleted", (ctx.user.lower(),))
            n = int(cur.fetchone()[0])
    except Exception:                         # (no mail table yet: the Mail page makes it)
        return ""
    if not n:
        return ""
    return f" You have {n} new letter{'s' * (n != 1)} in Mail."


def cancel(ctx):
    ctx.state.clear()
    show(ctx)


def show(ctx, note=None):
    out = ["Login", ""]                              # (row 1: page.toml's dividing line)
    if note:
        out += [note, ""]
    if ctx.user and ctx.state.get("step") == "oneliner":
        pass                                         # (just the question)
    elif ctx.user:
        role = f" ({ctx.role})" if ctx.role in ("moderator", "owner") else ""
        out += [f"You are logged in as {ctx.user}{role}.", "", "O = log out"]
    elif not ctx.typing and not ctx.question:
        out += ["You are visiting as a guest.", "",
                "L = log in", "R = make a new account", "", RULES]
    ctx.show("\n".join(out))
