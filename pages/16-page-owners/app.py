"""Page the owners: a member asks the people who run the site to come and talk.

P asks why (one line), then every owner (and the moderators, with
also_moderators in config.toml) gets a "Page" notice with a bell: R in the
notices panel answers with a note, G goes to wherever the member is when the
owner presses it (the chat if that's nowhere useful). The notices panel (F4)
pages too, with send_page() below. The screen shows which
of them are online; a page waits keep_minutes for an owner who isn't. One
page every min_gap seconds per member. Someone who blocked the member (or
whom the member blocked) isn't paged.

Keys: P page them, <- the menu.
"""
import threading
import time
import tomllib
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_notify as notify
import simplenet_social as social

FOLDER = Path(__file__).parent
PAGE = admin.page_key(FOLDER)
REASON_MAX = 60

_lock = threading.Lock()
_last_page = {}              # account name (lower case) -> time.monotonic()


def _setting(name, default):
    try:
        with (FOLDER / "config.toml").open("rb") as f:
            value = tomllib.load(f).get(name, default)
    except (OSError, tomllib.TOMLDecodeError):
        value = default
    return type(default)(value)


def targets(db, user) -> list[tuple[str, str]]:
    """(name, role) of the people a page goes to, not the member paging."""
    roles = ("owner", "moderator") if _setting("also_moderators", False) else ("owner",)
    return [(n, r) for n, r in admin.staff(db)
            if r in roles and n.lower() != (user or "").lower()]


def _who(ctx):
    return targets(ctx.db, ctx.user)


def _online(names) -> list[str]:
    on = {(s.user or "").lower() for s in admin.online() if s.user}
    return [n for n in names if n.lower() in on]


def enter(ctx):
    ctx.state.clear()
    show(ctx)


def update(ctx):
    show(ctx)


def key(ctx, key):
    if key.lower() == "p":
        wait = wait_for(ctx.user)
        if wait:
            return show(ctx, f"You paged a moment ago: try again in {wait}.")
        if not _who(ctx):
            return show(ctx, "There's nobody to page.")
        ctx.state["asking"] = True
        ctx.ask("Why are you paging?", REASON_MAX)
        return show(ctx)
    show(ctx)


def cancel(ctx):
    ctx.state["asking"] = False
    show(ctx, "Not paged.")


def line(ctx, text):
    ctx.state["asking"] = False
    show(ctx, send_page(ctx.db, ctx.user, text, ctx.log))


def send_page(db, user, text, log=print) -> str:
    """Page the owners for user with the reason text; returns what to tell
    them. (Also the notices panel's "Page the owners".)"""
    why = " ".join(str(text).split())[:REASON_MAX]
    if not why:
        return "Not paged."
    wait = wait_for(user)
    if wait:
        return f"You paged a moment ago: try again in {wait}."
    sent = []
    for name, _ in targets(db, user):
        try:
            if social.between(db, user, name):
                continue                             # (a block either way)
        except Exception as e:
            log(f"blocks: {e}")
        notify.send(name, "page", f"{user} is paging you: {why}", sender=user,
                    page=str(_setting("chat_page", "30-communication/20-chat")) or None,
                    key=f"page:{user.lower()}", data={"pager": user, "from": PAGE},
                    expires=60 * _setting("keep_minutes", 60))
        sent.append(name)
    if not sent:
        return "There's nobody to page."
    with _lock:
        _last_page[user.lower()] = time.monotonic()
    log(f"paged {', '.join(sent)}: {why}")
    online = _online(sent)                           # (short: the notices panel
    if online:                                       # shows one line)
        names = ", ".join(online)
        note = f"Paged: {names} online."
        return note if len(note) <= 38 else f"Paged: {len(online)} owners online."
    return "Paged. No owner is online now."


def wait_for(user) -> str:
    """'' if user may page now, else how long to wait ('3 minutes')."""
    with _lock:
        last = _last_page.get((user or "").lower())
    left = (last + _setting("min_gap", 300.0) - time.monotonic()) if last else 0
    if left <= 0:
        return ""
    mins = int(left // 60) + 1
    return f"{mins} minute{'s' * (mins != 1)}"


def show(ctx, note=None):
    who = _who(ctx)
    online = _online([n for n, _ in who])
    title = "Page the owners"
    out = [title, ""]
    if online:
        out.append("Online now: " + ", ".join(online))
    elif who:
        out.append("No owner is online right now; a page waits an hour for one.")
    else:
        out.append("There's nobody to page.")
    out += ["", "P sends them a page: a line saying why. They answer with a note, "
                "or come to where you are."]
    if note:
        out += ["", note]
    if not ctx.state.get("asking"):
        out += [""] + apps.key_lines(ctx, ["P page", "<- menu"] if ctx.is_fullscreen
                                     else ["P page"])
    ctx.show("\n".join(out))
