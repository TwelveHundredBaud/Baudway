"""Mail: letters between account names.

Only for logged-in visitors (login = true in page.toml). Letters are kept in
the MariaDB table `mail` (made automatically the first time), addressed by
account number, so a name that is removed and later registered again by
someone else doesn't get the old letters. Someone reading their mail when a
letter arrives sees it straight away (ctx.wake); anyone else who is online
gets a notice (the badge, see simplenet_notify.py), and logging in adds a
notice for unread letters. Opening this page clears the mail notices. Settings are in config.toml in this folder.

Keys (also in help.txt):
    the list:    1-9 read a letter, W write, S sent letters, I inbox,
                 N / P next / previous letters
    a letter:    R reply, D delete, B back to the list
    writing:     an empty line (just RETURN) or RUN/STOP ends the letter;
                 then S send, C carry on writing, X throw it away
"""
import threading
import time
from datetime import datetime
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_notify as notify
import simplenet_social as social
import simplenet_text as rich

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS mail (
    id                INT AUTO_INCREMENT PRIMARY KEY,
    sender_id         INT NOT NULL,
    sender            VARCHAR(16) NOT NULL,
    recipient_id      INT NOT NULL,
    recipient         VARCHAR(16) NOT NULL,
    subject           VARCHAR(40) NOT NULL,
    body              TEXT NOT NULL,
    sent              DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    read_at           DATETIME NULL,
    sender_deleted    BOOLEAN NOT NULL DEFAULT FALSE,
    recipient_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    INDEX inbox (recipient_id, recipient_deleted),
    INDEX outbox (sender_id, sender_deleted)
) CHARACTER SET utf8mb4
"""
SUBJECT_MAX = 30
LINE_MAX = 120                # typed lines (the field scrolls; letters are word-wrapped)
TYPE_ROW = 1                  # writing: the prompt on row 1, the typing on row 2
NOT_LOGGED_IN = "Mail is for members.\n\nPlease log in first: choose Login in the menu."

_lock = threading.Lock()
_readers = {}                 # account id -> contexts of that account on this page
_last_sent = {}               # account id -> time of its last letter
_table_ready = False


# ---------------------------------------------------------------------------
# Settings, accounts, the table
# ---------------------------------------------------------------------------
def _setting(ctx, name, default):
    return type(default)(ctx.config.get(name, default))


def _per_screen(ctx):
    """Letters per screenful of the list (digits 1-9 pick them)."""
    rows = ctx.height - 4 - len(apps.key_lines(ctx, ["1-9 read", "W write", "S sent",
                                                     "N/P more"]))
    return max(1, min(9, _setting(ctx, "per_screen", 9), rows))


def _account(ctx, name=None, uid=None):
    """(id, name as registered) of an account, or None."""
    with ctx.db.cursor() as cur:
        if uid is not None:
            cur.execute("SELECT id, name FROM users WHERE id = %s", (uid,))
        else:
            cur.execute("SELECT id, name FROM users WHERE name_key = %s",
                        (name.strip().lower(),))
        rows = cur.fetchall()
    return (int(rows[0][0]), rows[0][1]) if rows else None


def _me(ctx):
    """(id, name) of the logged-in visitor, or None for a guest."""
    user = ctx.user
    if not user:
        return None
    me = ctx.state.get("me")
    if not me or me[1].lower() != user.lower():
        me = ctx.state["me"] = _account(ctx, user)
    return me


def _ready(ctx):
    global _table_ready
    if not _table_ready:
        with ctx.db.cursor() as cur:
            cur.execute(CREATE_TABLE)
        _table_ready = True


def _when(value):
    if not hasattr(value, "strftime"):
        return str(value)[:16]
    if value.year == datetime.now().year:
        return value.strftime("%d %b %H:%M")
    return value.strftime("%d %b %Y")


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    me = _me(ctx)
    if me is None:
        return ctx.show(NOT_LOGGED_IN)
    _ready(ctx)
    with _lock:
        _readers.setdefault(me[0], set()).add(ctx)
    notify.clear(ctx.user, kind="mail")              # (they are reading it now)
    ctx.state.update(view="list", box="in", first=0)
    arrived = ctx.arrival                            # ctx.go(mail, {"to": name}): write to them
    if isinstance(arrived, dict) and arrived.get("to"):
        found = _account(ctx, str(arrived["to"]))
        if found is not None and not social.may_contact(ctx.db, ctx.user, found[1]):
            return _start_writing(ctx, to=found)
    show(ctx)


def notices_at_login(db, user_id, name):
    """simplenet_notify.py: a notice for letters not read yet."""
    with db.cursor() as cur:
        cur.execute("SHOW TABLES LIKE 'mail'")
        if not cur.fetchone():
            return
        cur.execute("SELECT COUNT(*) FROM mail WHERE recipient_id = %s AND read_at IS NULL "
                    "AND NOT recipient_deleted", (user_id,))
        n = int(cur.fetchone()[0])
    if n:
        notify.send(name, "mail", f"{n} new letter{'' if n == 1 else 's'} waiting",
                    page=admin.page_key(Path(__file__).parent), key="mail-unread")


def leave(ctx):
    me = ctx.state.get("me")
    if me:
        with _lock:
            here = _readers.get(me[0], set())
            here.discard(ctx)
            if not here:
                _readers.pop(me[0], None)


def update(ctx):
    note = None
    if ctx.state.pop("news", False):
        note = "New mail has arrived!"
        sound = ctx.config.get("new_mail_sound", "click.sfx")
        if sound:
            ctx.play(sound)
    show(ctx, note)


def key(ctx, key):
    if _me(ctx) is None:
        return ctx.show(NOT_LOGGED_IN)
    st, k = ctx.state, key.lower()
    view = st.get("view")
    if view == "read":
        return _letter_key(ctx, k)
    if view == "write":
        if not ctx.is_fullscreen:                     # (<- at the send step: F carries on)
            if k == "f":
                ctx.fullscreen(True)
            return show(ctx)
        if st.get("step") == "review":
            return _review_key(ctx, k)
        return show(ctx)                              # (typing: keys don't come here)
    # the list
    ids = st.get("ids", [])
    if k.isdigit() and 1 <= int(k) <= len(ids):
        return _open(ctx, ids[int(k) - 1])
    if k == "w":
        return _start_writing(ctx)
    if k in ("s", "i"):
        st.update(box="sent" if k == "s" else "in", first=0)
    elif k == "n" and st["first"] + _per_screen(ctx) < st.get("total", 0):
        st["first"] += _per_screen(ctx)
    elif k == "p":
        st["first"] = max(0, st["first"] - _per_screen(ctx))
    show(ctx)


def line(ctx, text):
    if _me(ctx) is None:
        return ctx.show(NOT_LOGGED_IN)
    st = ctx.state
    draft, step = st.get("draft"), st.get("step")
    if st.get("view") != "write" or draft is None:
        return show(ctx)
    if step == "to":
        name = social.pick(st.get("friends", []), text)      # (a number: a listed friend)
        if not name:
            return _back_to_list(ctx)
        found = _account(ctx, name)
        if found is None:
            _ask_to(ctx)
            return show(ctx, f"No one here is called {name[:16]}.")
        problem = social.may_contact(ctx.db, ctx.user, found[1])
        if problem:
            _ask_to(ctx)
            return show(ctx, problem)
        draft["to"] = found
        return _ask_next(ctx)
    if step == "subject":
        draft["subject"] = " ".join(text.split())[:SUBJECT_MAX] or "(no subject)"
        return _ask_next(ctx)
    if step == "body":
        text = text.rstrip()
        if not text:                                  # an empty line: done
            st["step"] = "review"
            return show(ctx)
        draft["lines"].append(text[:LINE_MAX])
        return _ask_next(ctx)
    show(ctx)


def cancel(ctx):
    st = ctx.state
    if st.get("view") == "write" and st.get("step") == "body":
        st["step"] = "review"                         # keep what is written
        return show(ctx)
    if st.get("view") == "write":
        return _back_to_list(ctx, "No letter written.")
    show(ctx)


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------
def _show_list(ctx, note=None):
    st = ctx.state
    uid = _me(ctx)[0]
    inbox = st.get("box") == "in"
    per = _per_screen(ctx)
    side = "recipient" if inbox else "sender"
    with ctx.db.cursor() as cur:
        cur.execute(f"SELECT COUNT(*), COALESCE(SUM(read_at IS NULL), 0) FROM mail "
                    f"WHERE {side}_id = %s AND NOT {side}_deleted", (uid,))
        total, unread = (int(n) for n in cur.fetchone())
        st["total"] = total
        if st["first"] >= total:                      # (letters were deleted)
            st["first"] = max(0, (total - 1) // per * per)
        other = "sender" if inbox else "recipient"
        cur.execute(f"SELECT id, {other}, subject, read_at IS NULL FROM mail "
                    f"WHERE {side}_id = %s AND NOT {side}_deleted "
                    f"ORDER BY id DESC LIMIT %s OFFSET %s", (uid, per, st["first"]))
        rows = cur.fetchall()
    st["ids"] = [r[0] for r in rows]

    w = ctx.width
    if total > per:                                   # "Inbox 10-18 of 23, 4 new"
        head = (f"{'Inbox' if inbox else 'Sent'} {st['first'] + 1}-"
                f"{st['first'] + len(rows)} of {total}")
    else:                                             # "Inbox: 5 letters, 4 new"
        head = f"{'Inbox' if inbox else 'Sent'}: {total} letter{'s' * (total != 1)}"
    if unread:
        head += f", {unread} new" if inbox else f", {unread} not read yet"
    out = [head[:w], apps.RULE]
    for n, (_, who, subject, new) in enumerate(rows, 1):
        out.append(f"{n}{'*' if new else ' '} {who[:10]:<10} {subject}"[:w])
    if not rows:
        out += ["", "No letters yet." if inbox else "You haven't sent any letters."]
    out += [""] * (per + 2 - len(out))                # keys stay on the same row
    keys = ([f"1-{len(rows)} read"] if len(rows) > 1 else ["1 read"] if rows else [])
    keys += ["W write", "S sent" if inbox else "I inbox"]
    if total > per:
        keys.append("N/P more")
    out += [""] + apps.key_lines(ctx, keys)
    if note:
        out.append(note)
    ctx.show("\n".join(out))


def _back_to_list(ctx, note=None):
    st = ctx.state
    if st.get("view") == "write" and st.pop("was_full", True) is False:
        ctx.fullscreen(False)                         # (back to how it was before writing)
    for k in ("letter", "draft", "step", "confirm"):
        st.pop(k, None)
    st["view"] = "list"
    show(ctx, note)


# ---------------------------------------------------------------------------
# Reading a letter
# ---------------------------------------------------------------------------
def _open(ctx, letter_id):
    st = ctx.state
    uid = _me(ctx)[0]
    side = "recipient" if st.get("box") == "in" else "sender"
    with ctx.db.cursor() as cur:
        cur.execute(f"SELECT id, sender_id, sender, recipient, subject, body, sent, read_at "
                    f"FROM mail WHERE id = %s AND {side}_id = %s AND NOT {side}_deleted",
                    (letter_id, uid))
        rows = cur.fetchall()
        if rows and side == "recipient" and rows[0][7] is None:
            cur.execute("UPDATE mail SET read_at = CURRENT_TIMESTAMP WHERE id = %s",
                        (letter_id,))
    if not rows:
        return _back_to_list(ctx, "That letter is gone.")
    keys = ("id", "sender_id", "sender", "recipient", "subject", "body", "sent", "read_at")
    st.update(view="read", letter=dict(zip(keys, rows[0])), confirm=False)
    show(ctx)


def _show_letter(ctx, note=None):
    st = ctx.state
    m = st["letter"]
    inbox = st.get("box") == "in"
    out = [f"From {m['sender']}, {_when(m['sent'])}" if inbox
           else f"To {m['recipient']}, {_when(m['sent'])}",
           f"Subject: {m['subject']}"]
    if not inbox:
        out.append(f"Read {_when(m['read_at'])}" if m["read_at"] else "Not read yet")
    if note:
        out.append(note)
    if st.get("confirm"):
        out.append("Delete this letter? Y = yes, N = no")
    else:
        out += apps.key_lines(ctx, (["R reply"] if inbox else []) + ["D delete", "B back"])
    out.append("")
    out += m["body"].split("\n")
    ctx.show("\n".join(out))


def _letter_key(ctx, k):
    st = ctx.state
    m = st["letter"]
    inbox = st.get("box") == "in"
    if st.get("confirm"):
        st["confirm"] = False
        if k == "y":
            uid = _me(ctx)[0]
            side = "recipient" if inbox else "sender"
            with ctx.db.cursor() as cur:
                cur.execute(f"UPDATE mail SET {side}_deleted = TRUE "
                            f"WHERE id = %s AND {side}_id = %s", (m["id"], uid))
                cur.execute("DELETE FROM mail WHERE id = %s AND sender_deleted "
                            "AND recipient_deleted", (m["id"],))
            return _back_to_list(ctx, "Letter deleted.")
        return show(ctx)
    if k == "b":
        return _back_to_list(ctx)
    if k == "d":
        st["confirm"] = True
    elif k == "r" and inbox:
        to = _account(ctx, uid=m["sender_id"])
        if to is None:
            return show(ctx, f"{m['sender']} has no account here any more.")
        subject = m["subject"]
        if not subject.lower().startswith("re:"):
            subject = "Re: " + subject
        return _start_writing(ctx, to, subject[:SUBJECT_MAX])
    show(ctx)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------
def _start_writing(ctx, to=None, subject=None):
    """Writing is always full screen (the typing goes under the title)."""
    ctx.state.update(view="write", draft={"to": to, "subject": subject, "lines": []},
                     was_full=ctx.is_fullscreen)
    if not ctx.is_fullscreen:
        ctx.fullscreen(True)
    _ask_next(ctx)


def _ask_next(ctx, note=None):
    """Ask for whatever the draft is missing next."""
    st = ctx.state
    d = st["draft"]
    if d["to"] is None:
        st["step"] = "to"
        _ask_to(ctx)
    elif d["subject"] is None:
        st["step"] = "subject"
        ctx.ask("Subject:", SUBJECT_MAX, row=TYPE_ROW)
    elif len(d["lines"]) >= _setting(ctx, "max_lines", 20):
        st["step"] = "review"
        note = note or "That is as long as a letter can be."
    else:
        st["step"] = "body"
        if not ctx.is_fullscreen:
            ctx.fullscreen(True)
        ctx.ask(f"Line {len(d['lines']) + 1} of {_setting(ctx, 'max_lines', 20)} "
                "(RETURN alone: done):", LINE_MAX, row=TYPE_ROW)
    show(ctx, note)


def _ask_to(ctx):
    """Who the letter is for: a name, or the number of a friend listed."""
    try:
        ctx.state["friends"] = social.suggestions(ctx.db, ctx.user, online_only=False,
                                                  others=False)
    except Exception as e:
        ctx.log(f"friends: {e}")
        ctx.state["friends"] = []
    ctx.ask("Send to (a name" + (" or number" if ctx.state["friends"] else "") +
            ", RUN/STOP to stop):", 16, row=TYPE_ROW)


def _show_draft(ctx, note=None):
    st = ctx.state
    d = st["draft"]
    step = st.get("step")
    w, h = ctx.width, ctx.height
    if d["to"]:
        head = f"To {d['to'][1]}" + (f": {d['subject']}" if d["subject"] else "")
    else:
        head = "A new letter"
    head = rich.fit(head, w)
    if not ctx.is_fullscreen:                         # (<- at the send step)
        return ctx.show(f"{head}\n\nYou're writing a letter.\n\nF carries on (it's all "
                        "still there).")
    body = []
    for raw in d["lines"]:
        body += rich.wrap(raw, w) if raw.strip() else [""]
    if step == "review":
        out = [head] + apps.key_lines(ctx, ["S send", "C carry on", "X throw away"]) \
            + ([rich.fit(note, w)] if note else [])
        out.append(apps.RULE)
        rows = h - len(out)
        return ctx.show("\n".join(out + (body[-rows:] if body else ["(nothing written yet)"])))
    # typing: the prompt and the typing under the title, the letter so far below
    out = [head] + [""] * (TYPE_ROW + 1)
    out.append(rich.fit(note, w) if note else apps.RULE)
    if step == "to" and st.get("friends"):           # friends to choose by number
        out += ["Friends:"] + _wrap_names(social.numbered(st["friends"]), w)
    if step == "body":
        rows = h - len(out)
        out += body[-rows:] if rows > 0 else []
    ctx.show("\n".join(out))


def _wrap_names(text, width):
    """'1 alice  2 bob ...' over as many lines as it needs (not mid-name)."""
    lines, line = [], ""
    for part in text.split("  "):
        if line and len(line) + 2 + len(part) > width:
            lines.append(line)
            line = part
        else:
            line = f"{line}  {part}" if line else part
    return lines + ([line] if line else [])


def _review_key(ctx, k):
    if k == "s":
        return _send(ctx)
    if k == "c":
        return _ask_next(ctx)
    if k == "x":
        return _back_to_list(ctx, "Letter thrown away.")
    show(ctx)


def _send(ctx):
    st = ctx.state
    d = st["draft"]
    me = _me(ctx)
    if not d["lines"]:
        return show(ctx, "The letter is empty. C to write.")
    now = time.monotonic()
    with _lock:
        waited = now - _last_sent.get(me[0], -1e9)
    if waited < _setting(ctx, "min_gap", 10.0):
        return show(ctx, "Wait a few seconds, then send.")
    to = _account(ctx, uid=d["to"][0])
    if to is None:
        return show(ctx, f"{d['to'][1]} has no account here any more.")
    problem = social.may_contact(ctx.db, me[1], to[1])
    if problem:
        return show(ctx, problem)
    with ctx.db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM mail WHERE recipient_id = %s "
                    "AND NOT recipient_deleted", (to[0],))
        if int(cur.fetchone()[0]) >= _setting(ctx, "max_letters", 200):
            return show(ctx, f"{to[1]}'s mailbox is full.")
        cur.execute("INSERT INTO mail (sender_id, sender, recipient_id, recipient, subject, body) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (me[0], me[1], to[0], to[1], d["subject"], "\n".join(d["lines"])))
        letter = cur.lastrowid
    with _lock:
        _last_sent[me[0]] = now
        readers = [v for v in _readers.get(to[0], ()) if v is not ctx]
    for v in readers:                                 # reading their mail right now
        v.state["news"] = True
        v.wake()
    if not readers:                                   # anywhere else: a notice
        notify.send(to[1], "mail", f"Mail from {me[1]}: {d['subject']}", sender=me[1],
                    page=admin.page_key(ctx.folder), key=f"mail:{letter}")
    ctx.log(f"letter from {me[1]} to {to[1]}")
    sound = ctx.config.get("sent_sound", "")
    if sound:
        ctx.play(sound)
    _back_to_list(ctx, f"Letter sent to {to[1]}.")


def show(ctx, note=None):
    if _me(ctx) is None:
        return ctx.show(NOT_LOGGED_IN)
    view = ctx.state.get("view")
    if view == "read":
        _show_letter(ctx, note)
    elif view == "write":
        _show_draft(ctx, note)
    else:
        _show_list(ctx, note)
