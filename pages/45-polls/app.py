"""Polls: a question, up to 9 answers, one vote per account, results as bars.

Anyone may look; voting needs an account. Moderators given polls.make (and
owners) make polls; members too if config.toml has members_may = true, at
most one every member_wait_days days. Whoever makes a poll decides how long
it runs (0 days: until it's closed), whether people can change their vote,
and whether the results show before you vote. The maker, or anyone with
polls.mod, can close a poll early (C) or delete it (D).

Polls, answers and votes are kept in the MariaDB tables polls, poll_answers
and poll_votes, made automatically. A new poll sends a notice to everyone
online (notify_new), and logging in tells you about open polls you haven't
voted in (notify_at_login). Results are bars of reverse spaces, so they show
without any module.

Keys (also in help.txt):
    the list:   CRSR up/down and RETURN (1-9 in menu mode) open a poll,
                N new poll
    a poll:     CRSR up/down and RETURN (1-9) vote, C close, D delete, B back
    making:     type the question, then the answers (RETURN alone: done),
                then the days; then Y/N for changing votes and for results
                before voting; RUN/STOP stops
"""
import threading
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_notify as notify
import simplenet_social as social
import simplenet_text as rich

RESUME = True                # (a notice's profile and back: carry on)
PERMISSIONS = {"polls.make": "Make polls",
               "polls.mod": "Close and delete anyone's poll"}
FOLDER = Path(__file__).parent
PAGE = admin.page_key(FOLDER)
QUESTION_MAX = 60
ANSWER_MAX = 30
ANSWERS_MOST = 9
TYPE_ROW = 1                 # making: the prompt on row 1, the typing on row 2

TABLES = [
    """CREATE TABLE IF NOT EXISTS polls (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    author_id   INT NOT NULL,
    author      VARCHAR(16) NOT NULL,
    question    VARCHAR(255) NOT NULL,
    created     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    closes      DATETIME NULL,
    closed_at   DATETIME NULL,
    can_change  BOOLEAN NOT NULL DEFAULT FALSE,
    show_before BOOLEAN NOT NULL DEFAULT FALSE,
    INDEX by_author (author_id, created)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS poll_answers (
    id      INT AUTO_INCREMENT PRIMARY KEY,
    poll_id INT NOT NULL,
    pos     INT NOT NULL,
    text    VARCHAR(120) NOT NULL,
    INDEX by_poll (poll_id, pos)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id   INT NOT NULL,
    user_id   INT NOT NULL,
    answer_id INT NOT NULL,
    PRIMARY KEY (poll_id, user_id)
) CHARACTER SET utf8mb4""",
]

_lock = threading.Lock()
_ready = False


# ---------------------------------------------------------------------------
# Settings, the tables, polls
# ---------------------------------------------------------------------------
def _config() -> dict:
    try:
        with (FOLDER / "config.toml").open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _setting(name, default):
    return type(default)(_config().get(name, default))


def _ensure(db):
    global _ready
    if _ready:
        return
    with _lock, db.cursor() as cur:
        for sql in TABLES:
            cur.execute(sql)
        _ready = True


def _me(ctx):
    if not ctx.user:
        return None
    acc = admin.account(ctx.db, ctx.user)
    return (acc["id"], acc["name"]) if acc else None


def _when(value):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return value


POLL_KEYS = ("id", "author_id", "author", "question", "created", "closes", "closed_at",
             "can_change", "show_before")


def _poll_row(r) -> dict:
    p = dict(zip(POLL_KEYS, r))
    p["closes"], p["closed_at"] = _when(p["closes"]), _when(p["closed_at"])
    p["closed"] = bool(p["closed_at"]) or bool(p["closes"] and p["closes"] <= datetime.now())
    return p


def _polls(ctx) -> list:
    """Open polls (newest first), then closed ones (newest first)."""
    with ctx.db.cursor() as cur:
        cur.execute(f"SELECT {', '.join(POLL_KEYS)} FROM polls ORDER BY id DESC LIMIT 60")
        found = [_poll_row(r) for r in cur.fetchall()]
    return [p for p in found if not p["closed"]] + [p for p in found if p["closed"]]


def _poll(ctx, pid) -> dict | None:
    with ctx.db.cursor() as cur:
        cur.execute(f"SELECT {', '.join(POLL_KEYS)} FROM polls WHERE id = %s", (pid,))
        r = cur.fetchone()
    return _poll_row(r) if r else None


def _answers(ctx, pid) -> list:
    """[{"id", "text", "votes"}] in order."""
    with ctx.db.cursor() as cur:
        cur.execute("SELECT id, text FROM poll_answers WHERE poll_id = %s ORDER BY pos", (pid,))
        rows = cur.fetchall()
        cur.execute("SELECT answer_id, COUNT(*) FROM poll_votes WHERE poll_id = %s "
                    "GROUP BY answer_id", (pid,))
        counts = {a: int(n) for a, n in cur.fetchall()}
    return [{"id": i, "text": t, "votes": counts.get(i, 0)} for i, t in rows]


def _my_votes(ctx, ids) -> dict:
    """{poll id: answer id} for the visitor."""
    me = _me(ctx)
    if me is None or not ids:
        return {}
    with ctx.db.cursor() as cur:
        cur.execute("SELECT poll_id, answer_id FROM poll_votes WHERE user_id = %s AND poll_id IN ("
                    + ", ".join(["%s"] * len(ids)) + ")", (me[0], *ids))
        return {p: a for p, a in cur.fetchall()}


def _totals(ctx, ids) -> dict:
    if not ids:
        return {}
    with ctx.db.cursor() as cur:
        cur.execute("SELECT poll_id, COUNT(*) FROM poll_votes WHERE poll_id IN ("
                    + ", ".join(["%s"] * len(ids)) + ") GROUP BY poll_id", tuple(ids))
        return {p: int(n) for p, n in cur.fetchall()}


def _may_make(ctx) -> str | None:
    """None if the visitor may make a poll now, else why not."""
    me = _me(ctx)
    if me is None:
        return "Log in to make a poll."
    if ctx.can("polls.make"):
        return None
    if ctx.role != "user" or not _setting("members_may", False):
        return "Only moderators make polls here."
    days = _setting("member_wait_days", 7)
    with ctx.db.cursor() as cur:
        cur.execute("SELECT MAX(created) FROM polls WHERE author_id = %s", (me[0],))
        last = _when(cur.fetchone()[0])
    if last and days > 0 and datetime.now() < last + timedelta(days=days):
        left = last + timedelta(days=days) - datetime.now()
        n = max(1, left.days + (1 if left.seconds else 0))
        return f"You can make another poll in {n} day{'s' * (n != 1)}."
    return None


def _may_manage(ctx, p) -> bool:
    me = _me(ctx)
    return bool(me and (me[0] == p["author_id"] or ctx.can("polls.mod")))


# ---------------------------------------------------------------------------
# Notices
# ---------------------------------------------------------------------------
def notices_at_login(db, user_id, name):
    """simplenet_notify.py: one notice for open polls not voted in yet."""
    if not _config().get("notify_at_login", True):
        return
    with db.cursor() as cur:
        cur.execute("SHOW TABLES LIKE 'polls'")
        if not cur.fetchone():
            return
        cur.execute("SELECT id, closes FROM polls WHERE closed_at IS NULL AND author_id <> %s "
                    "AND id NOT IN (SELECT poll_id FROM poll_votes WHERE user_id = %s)",
                    (user_id, user_id))
        rows = cur.fetchall()
    n = sum(1 for _, closes in rows if not (_when(closes) and _when(closes) <= datetime.now()))
    if n:
        notify.send(name, "poll", f"{n} poll{'s' * (n != 1)} to vote in", page=PAGE,
                    key="polls-open")


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"polls database: {e}")
        return ctx.show("Polls need the database.\n\n" + str(e)[:200])
    ctx.state["view"] = "list"
    _arrive(ctx)
    show(ctx)


def resume(ctx):
    _arrive(ctx)
    show(ctx)


def update(ctx):
    show(ctx)


def _arrive(ctx):
    """A notice's "go there": {"poll": id}."""
    a = ctx.arrival
    if isinstance(a, dict) and a.get("poll"):
        if _poll(ctx, int(a["poll"])) is None:
            ctx.state["note"] = "That poll has gone."
            return
        ctx.state.update(view="poll", poll=int(a["poll"]))
        apps.cursor_reset(ctx, "cur:poll")
    elif ctx.user:                                   # (the login notice: it's read now)
        notify.clear(ctx.user, key="polls-open")


def key(ctx, key):
    st, k = ctx.state, key.lower()
    if ctx.in_intro:                                 # any key: the next intro screen
        return ctx.go_back()
    view = st.get("view", "list")
    if st.get("confirm"):
        return _confirm_key(ctx, k)
    if view == "make":
        return _make_key(ctx, k)
    if k in apps.cursor_keys(ctx):
        v = apps.cursor_key(ctx, f"cur:{view}", k)
        if v is None:
            return show(ctx)
        if isinstance(v, tuple):
            return _chosen(ctx, v)
        k = v
    if view == "poll":
        return _poll_key(ctx, k)
    if k == "n":
        return _start(ctx)
    show(ctx)


def _chosen(ctx, v):
    st = ctx.state
    what, arg = v
    if what == "poll":
        st.update(view="poll", poll=arg)
        apps.cursor_reset(ctx, "cur:poll")
        return show(ctx)
    if what == "new":
        return _start(ctx)
    if what == "vote":
        return _vote(ctx, arg)
    if what == "back":
        st["view"] = "list"
    show(ctx)


def _poll_key(ctx, k):
    st = ctx.state
    p = _poll(ctx, st.get("poll"))
    if p is None or k == "b":
        st["view"] = "list"
        return show(ctx, "That poll has gone." if p is None else None)
    if k == "c" and _may_manage(ctx, p) and not p["closed"]:
        st["confirm"] = "close"
        return show(ctx)
    if k == "d" and _may_manage(ctx, p):
        st["confirm"] = "delete"
        return show(ctx)
    show(ctx)


def _confirm_key(ctx, k):
    st = ctx.state
    what = st.pop("confirm")
    p = _poll(ctx, st.get("poll"))
    if k != "y" or p is None or not _may_manage(ctx, p):
        return show(ctx)
    me = _me(ctx)
    with ctx.db.cursor() as cur:
        if what == "close":
            cur.execute("UPDATE polls SET closed_at = %s WHERE id = %s", (datetime.now(), p["id"]))
        else:
            cur.execute("DELETE FROM poll_votes WHERE poll_id = %s", (p["id"],))
            cur.execute("DELETE FROM poll_answers WHERE poll_id = %s", (p["id"],))
            cur.execute("DELETE FROM polls WHERE id = %s", (p["id"],))
    if me and me[0] != p["author_id"]:               # (someone else's: in the action log)
        try:
            admin.log(ctx.db, ctx.user, f"poll {'closed' if what == 'close' else 'deleted'}",
                      f"{p['author']}: {rich.plain(p['question'])}"[:60])
        except Exception as e:
            ctx.log(f"action log: {e}")
    if what == "close":
        return show(ctx, "Closed.")
    st["view"] = "list"
    show(ctx, "Deleted.")


def _vote(ctx, answer_id):
    st = ctx.state
    p = _poll(ctx, st.get("poll"))
    me = _me(ctx)
    if p is None:
        st["view"] = "list"
        return show(ctx, "That poll has gone.")
    if me is None:
        return show(ctx, "Log in to vote.")
    if p["closed"]:
        return show(ctx, "This poll is closed.")
    mine = _my_votes(ctx, [p["id"]]).get(p["id"])
    if mine == answer_id:
        return show(ctx, "That's your vote already.")
    if mine is not None and not p["can_change"]:
        return show(ctx, "You've voted; it can't be changed.")
    if answer_id not in {a["id"] for a in _answers(ctx, p["id"])}:
        return show(ctx)
    with ctx.db.cursor() as cur:
        cur.execute("REPLACE INTO poll_votes (poll_id, user_id, answer_id) VALUES (%s, %s, %s)",
                    (p["id"], me[0], answer_id))
    show(ctx, "Vote changed." if mine is not None else "Thanks for voting!")


# ---------------------------------------------------------------------------
# Making a poll
# ---------------------------------------------------------------------------
def _start(ctx):
    problem = _may_make(ctx)
    if problem:
        return show(ctx, problem)
    st = ctx.state
    st["view"] = "make"
    st["draft"] = {"question": "", "answers": [], "days": 7, "change": False, "before": False}
    if not ctx.is_fullscreen:
        ctx.fullscreen(True)
    _ask(ctx, "question")


def _ask(ctx, step):
    st = ctx.state
    d = st["draft"]
    st["step"] = step
    if step == "question":
        ctx.ask("The question (RUN/STOP: never mind):", QUESTION_MAX, row=TYPE_ROW)
    elif step == "answer":
        n = len(d["answers"]) + 1
        done = " (RETURN alone: done)" if n > 2 else ""
        ctx.ask(f"Answer {n}{done}:", ANSWER_MAX, row=TYPE_ROW)
    elif step == "days":
        most = _setting("max_days", 30)
        ctx.ask(f"How many days? (1-{most}, 0: until closed)", 2, row=TYPE_ROW)
    show(ctx)


def line(ctx, text):
    st = ctx.state
    d = st.get("draft")
    step = st.get("step")
    if st.get("view") != "make" or d is None:
        return show(ctx)
    text = " ".join(text.split())
    if step == "question":
        if not rich.plain(text).strip():
            return _stop_making(ctx, "No poll made.")
        d["question"] = text[:QUESTION_MAX]
        return _ask(ctx, "answer")
    if step == "answer":
        if not rich.plain(text).strip():
            if len(d["answers"]) < 2:
                return _ask(ctx, "answer")           # (two at least)
            return _ask(ctx, "days")
        d["answers"].append(text[:ANSWER_MAX])
        if len(d["answers"]) >= ANSWERS_MOST:
            return _ask(ctx, "days")
        return _ask(ctx, "answer")
    if step == "days":
        most = _setting("max_days", 30)
        if not text.isdigit() or int(text) > most:
            return _ask(ctx, "days")
        d["days"] = int(text)
        st["step"] = "change"
        return show(ctx)
    show(ctx)


def cancel(ctx):
    st = ctx.state
    if st.get("view") == "make":
        return _stop_making(ctx, "No poll made.")
    show(ctx)


def _make_key(ctx, k):
    st = ctx.state
    d = st["draft"]
    step = st.get("step")
    if k not in ("y", "n"):
        if k in ("x", "stop"):
            return _stop_making(ctx, "No poll made.")
        return show(ctx)
    if step == "change":
        d["change"] = k == "y"
        st["step"] = "before"
        return show(ctx)
    if step == "before":
        d["before"] = k == "y"
        return _create(ctx)
    show(ctx)


def _stop_making(ctx, note):
    st = ctx.state
    st.pop("draft", None)
    st.update(view="list", step=None)
    show(ctx, note)


def _create(ctx):
    st = ctx.state
    d = st["draft"]
    problem = _may_make(ctx)
    if problem:
        return _stop_making(ctx, problem)
    me = _me(ctx)
    closes = datetime.now() + timedelta(days=d["days"]) if d["days"] else None
    with ctx.db.cursor() as cur:
        cur.execute("INSERT INTO polls (author_id, author, question, created, closes, "
                    "can_change, show_before) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (me[0], me[1], d["question"], datetime.now(), closes, d["change"],
                     d["before"]))
        pid = cur.lastrowid
        for i, text in enumerate(d["answers"]):
            cur.execute("INSERT INTO poll_answers (poll_id, pos, text) VALUES (%s, %s, %s)",
                        (pid, i, text))
    ctx.log(f"poll {pid} by {me[1]}")
    if _setting("notify_new", True):
        question = rich.plain(d["question"])
        for name in social.online_names(but=me[1]):
            if social.between(ctx.db, me[1], name):
                continue
            notify.send(name, "poll", f"New poll: {question}", sender=me[1], page=PAGE,
                        key=f"poll:{pid}", data={"poll": pid})
    st.pop("draft", None)
    st.update(view="poll", poll=pid, step=None)
    apps.cursor_reset(ctx, "cur:poll")
    show(ctx, "Your poll is up.")


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------
def show(ctx, note=None):
    st = ctx.state
    note = note or st.pop("note", None)
    try:
        if ctx.in_intro:
            return _show_intro(ctx)
        view = st.get("view", "list")
        if view == "make" and st.get("draft"):
            return _show_make(ctx, note)
        if view == "poll":
            p = _poll(ctx, st.get("poll"))
            if p is not None:
                return _show_poll(ctx, p, note)
            st["view"] = "list"
        _show_list(ctx, note)
    except Exception as e:
        ctx.log(f"polls: {type(e).__name__}: {e}")
        ctx.show("Polls need the database.\n\n" + str(e)[:200])


def _fit(text, w):
    return text if rich.length(text) <= w else rich.fit(text, w)


def _screen(ctx, head, lines, items, cur_name, note, keys):
    """The heading (row 0, a line under it), lines, the cursor list, then a
    note and the keys at the bottom."""
    w, h = ctx.width, ctx.height
    keys = apps.key_lines(ctx, keys)
    out = [_fit(head, w), ""] + [_fit(l, w) for l in lines]
    room = max(3, h - len(out) - 1 - len(keys))
    out += apps.cursor_list(ctx, cur_name, items, room)
    out += [""] * max(0, h - 1 - len(keys) - len(out)) + [_fit(note or "", w)] + keys
    ctx.show("\n".join(out[:h]))


def _row_width(ctx) -> int:
    """How wide a list row can be: in menu mode the list puts "1 " in front
    of each (in place of its first space)."""
    return ctx.width if ctx.is_fullscreen else ctx.width - 1


def _show_list(ctx, note):
    w = _row_width(ctx)
    polls = _polls(ctx)
    ids = [p["id"] for p in polls]
    mine, totals = _my_votes(ctx, ids), _totals(ctx, ids)
    items = []
    for p in polls:
        n = totals.get(p["id"], 0)
        right = "closed" if p["closed"] else f"{n} vote{'s' * (n != 1)}"
        star = "*" if ctx.user and not p["closed"] and p["id"] not in mine else " "
        left = f" {star}{_fit(rich.plain(p['question']), w - len(right) - 3)}"
        items.append((("poll", p["id"]), left.ljust(w - len(right)) + right))
    lines = [] if polls else ["No polls yet.", ""]
    if not _may_make(ctx):
        if items:
            items.append(apps.GAP)
        items.append((("new", 0), " New poll (N)"))
    keys = [f"{apps.cursor_hint(ctx)} open"] + (["N new poll"] if not _may_make(ctx) else [])
    if ctx.user and any(not p["closed"] and p["id"] not in mine for p in polls):
        keys.append("* not voted")
    _screen(ctx, "POLLS", lines, items, "cur:list", note, keys)


def _status(p) -> str:
    if p["closed"]:
        return "Closed."
    if not p["closes"]:
        return "Open until it's closed."
    left = p["closes"] - datetime.now()
    if left.days >= 1:
        return f"Open for {left.days + (1 if left.seconds > 3600 else 0)} more days."
    hours = max(1, left.seconds // 3600)
    return f"Closes in {hours} hour{'s' * (hours != 1)}."


def _show_poll(ctx, p, note):
    st = ctx.state
    w, h = ctx.width, ctx.height
    answers = _answers(ctx, p["id"])
    total = sum(a["votes"] for a in answers)
    me = _me(ctx)
    mine = _my_votes(ctx, [p["id"]]).get(p["id"])
    seen = mine is not None or p["closed"] or p["show_before"] or _may_manage(ctx, p)
    head = f"Poll by {p['author']}"
    votes = f"{total} vote{'s' * (total != 1)}"
    head = head + " " * max(1, w - len(head) - len(votes)) + votes
    lines = rich.wrap(p["question"], w) + [""]
    status = _status(p)
    if st.get("confirm") == "close":
        status = "Close this poll now? Y/N"
    elif st.get("confirm") == "delete":
        status = "Delete this poll? Y/N"
    elif mine is not None and not p["closed"]:
        status += " You voted" + ("; you can change it." if p["can_change"] else ".")
    elif not seen:
        status += " Results after you vote."
    lines += rich.wrap(status, w) + [""]
    room = h - 2 - len(lines) - 3
    bars = seen and 2 * len(answers) <= room         # (a bar under each answer if it fits)
    w = _row_width(ctx)
    items = []
    for a in answers:
        mark = "*" if a["id"] == mine else " "
        text = f" {mark} {rich.plain(a['text'])}"
        if seen:
            pct = round(100 * a["votes"] / total) if total else 0
            right = f"{pct:>3}% {a['votes']}"
            text = _fit(text, w - len(right) - 1).ljust(w - len(right)) + right
        items.append((("vote", a["id"]), text))
        if bars:
            n = round((w - 10) * a["votes"] / total) if total else 0
            items.append((None, "   " + (f"£9{' ' * n}£0" if n else "")))
    can_vote = me and not p["closed"] and (mine is None or p["can_change"])
    keys = []
    if can_vote:
        keys.append(f"{apps.cursor_hint(ctx)} vote")
    if _may_manage(ctx, p):
        keys += (["C close"] if not p["closed"] else []) + ["D delete"]
    keys.append("B back")
    _screen(ctx, head, lines, items, "cur:poll", note, keys)


def _show_intro(ctx):
    """As an intro screen: the newest open poll, read-only (results only if
    its maker lets them show before voting)."""
    w, h = ctx.width, ctx.height
    p = next((p for p in _polls(ctx) if not p["closed"]), None)
    keys = apps.key_lines(ctx, ["Any key: next", "Q: skip to the menu"])
    if p is None:
        out = ["POLLS", "", "No open polls right now."]
        return ctx.show("\n".join(out + [""] * (h - len(out) - len(keys)) + keys))
    answers = _answers(ctx, p["id"])
    total = sum(a["votes"] for a in answers)
    head = f"Poll by {p['author']}"
    votes = f"{total} vote{'s' * (total != 1)}"
    out = [head + " " * max(1, w - len(head) - len(votes)) + votes, ""]
    out += rich.wrap(p["question"], w) + [""] + rich.wrap(_status(p), w) + [""]
    seen = p["show_before"]
    bars = seen and len(out) + 2 * len(answers) <= h - 2 - len(keys)
    for a in answers:
        text = f"   {rich.plain(a['text'])}"
        if seen:
            pct = round(100 * a["votes"] / total) if total else 0
            right = f"{pct:>3}% {a['votes']}"
            text = _fit(text, w - len(right) - 1).ljust(w - len(right)) + right
        out.append(_fit(text, w))
        if bars:
            n = round((w - 10) * a["votes"] / total) if total else 0
            out.append("   " + (f"£9{' ' * n}£0" if n else ""))
    vote = rich.wrap("Vote on the Polls page from the menu.", w)
    out += [""] * max(0, h - len(vote) - len(keys) - len(out))
    out += vote + keys
    ctx.show("\n".join(out[:h]))


def _show_make(ctx, note):
    st = ctx.state
    d = st["draft"]
    w = ctx.width
    step = st.get("step")
    out = ["New poll", ""]
    if step in ("question", "answer", "days"):
        out += ["", ""]                              # (the prompt and the typing go here)
    elif step == "change":
        out += ["Can people change their vote?", "Y yes   N no (RUN/STOP: never mind)"]
    elif step == "before":
        out += ["Show the results before voting?", "Y yes   N no (only after voting)"]
    out.append(_fit(note, w) if note else apps.RULE)
    if d["question"]:
        out += rich.wrap(d["question"], w) + [""]
    out += [_fit(f" {i}. {a}", w) for i, a in enumerate(d["answers"], 1)]
    if step in ("change", "before"):
        days = f"{d['days']} days" if d["days"] else "until it's closed"
        out += ["", f"Open for {days}."]
    ctx.show("\n".join(out[:ctx.height]))
