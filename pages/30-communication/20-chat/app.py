"""Chat: IRC-style channels (the engine is simplenet_chat.py).

The page opens on the channel list: channels someone invited you to,
official channels, then channels visitors made. Choose one with the cursor
keys and RETURN, like the menu ("Go back a page" and "Go to next page" at
the ends of a long list), or J to join (or make) one by name. In a channel you are typing straight
away; RETURN sends, and lines starting with / are commands (/help lists
them). RUN/STOP (or RETURN on an empty line) stops typing: then T talks
again, L leaves, <- brings the menu back. A message can be up to 120
characters; the typing line scrolls. Game chat rooms never appear here; games show them themselves.

Settings are in config.toml in this folder.
"""
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_chat as chat


def _setup(ctx):
    c = ctx.config
    chat.configure(page=str(c.get("page") or admin.page_key(Path(__file__).parent)),
                   channels=list(c.get("channels", ["lobby"])),
                   max_channels=int(c.get("max_channels", 1)),
                   max_length=int(c.get("max_length", 120)),
                   min_gap=float(c.get("min_gap", 1.0)),
                   blocked_words=list(c.get("blocked_words", [])))


def _ask(ctx):
    ctx.ask("", int(ctx.config.get("max_length", 120)))


# ---------------------------------------------------------------------------
def enter(ctx):
    _setup(ctx)
    ctx.state.clear()
    show(ctx)


def leave(ctx):
    chat.leave(ctx)


def update(ctx):
    room = chat.current(ctx)
    if room and chat.new_lines(ctx, room) and ctx.config.get("message_sound", "click.sfx"):
        ctx.play(ctx.config.get("message_sound", "click.sfx"))
    show(ctx)


def key(ctx, key):
    st, k = ctx.state, key.lower()
    if k == "f" and not ctx.is_fullscreen:            # (after <-: full screen again)
        ctx.fullscreen(True)
        return show(ctx)
    room = chat.current(ctx)
    if room is not None:                              # in a channel, not typing
        if k in ("t", "return"):
            _ask(ctx)
        elif k == "l":
            chat.leave(ctx)
            st["note"] = f"You left {room.title}."
        return show(ctx)
    if st.get("joining"):
        return show(ctx)
    chosen = apps.cursor_key(ctx, "list", k)
    if chosen is not None:
        return _join(ctx, chosen)
    if k == "j":
        st["joining"] = True
        ctx.ask("Channel name (new name: make one):", 16)
    show(ctx)


def line(ctx, text):
    st = ctx.state
    if st.pop("joining", False):
        return _join(ctx, text.strip()) if text.strip() else show(ctx)
    room = chat.current(ctx)
    if room is None:
        return show(ctx)
    if not text.strip():                              # RETURN on an empty line: stop typing
        return show(ctx)
    note = chat.post(ctx, room, text)
    if note == chat.LEFT:
        return show(ctx)                              # (back to the list)
    if note:
        st["note"] = note
    if chat.current(ctx) is not None:                 # (keep typing)
        _ask(ctx)
    show(ctx)


def cancel(ctx):
    ctx.state.pop("joining", None)
    show(ctx)


def _join(ctx, name):
    room, problem = chat.join(ctx, name.lstrip("#"))
    if problem:
        ctx.state["note"] = problem
    else:
        _ask(ctx)
    show(ctx)


# ---------------------------------------------------------------------------
def show(ctx):
    st = ctx.state
    note = chat.take_note(ctx) or st.pop("note", None)
    room = chat.current(ctx)
    if room is None:
        return _show_list(ctx, note)
    typing = bool(ctx.question) or ctx.typing
    head = f"{room.title} ({len(room.names())})"
    if room.topic:
        head += f" {room.topic}"
    keys = apps.key_lines(ctx, ["T talk", "L leave", "<- menu", "/help"])
    rows = ctx.height - 2 - (2 if typing else len(keys)) - (1 if note else 0)
    lines = chat.view(ctx, room, max(1, rows), ctx.width)
    lines = [""] * (rows - len(lines)) + lines        # newest just above the bottom
    out = [head[:ctx.width], ""] + lines              # (row 1: page.toml's dividing line)
    if note:
        out.append(note[:ctx.width])
    if not typing:
        out += keys
    ctx.show("\n".join(out))


def _show_list(ctx, note):
    st, w = ctx.state, ctx.width
    if ctx.typing and not st.get("joining"):          # (put out of a channel mid-line:
        st["joining"] = True                          # the typing line now joins one)
        note = (note + " " if note else "") + "Type a channel, or RUN/STOP."
    invited = chat.invites_for(ctx.user)
    rooms = invited + [r for r in chat.channels(ctx.db) if r not in invited]
    keys = {r.key for r in invited}
    items = []
    for r in rooms:
        mark = "+" if r.key in keys else ("*" if r.kind == "official" else " ")
        items.append((r.name, f"{mark}#{r.name} ({len(r.names())})"
                      + (" locked" if r.locked else "") + (f" {r.topic}" if r.topic else "")))
    legend = apps.key_lines(ctx, ["* official", "+ invited you"]) + apps.key_lines(
        ctx, [("CRSR + RETURN" if ctx.is_fullscreen else "1-9") + " join", "J join by name"])
    room = ctx.height - 3 - len(legend) - (2 if note else 0)
    lines = apps.cursor_list(ctx, "list", items, room)
    pages = ctx.state["list"]["pages"]
    head = ctx.config.get("heading", "SimpleNet Chat") + f": {len(rooms)} channels"
    if len(head) > w:                                 # (a narrow screen: the VIC-20)
        head = f"Chat: {len(rooms)} channels"
    if pages > 1:
        head += f" ({ctx.state['list']['page'] + 1}/{pages})"
    out = [head[:w], ""] + lines                       # (row 1: page.toml's dividing line)
    if not rooms:
        out.append("No channels yet. J makes one.")
    out += [""] + legend
    if note:
        out += ["", note[:w]]
    ctx.show("\n".join(out))
