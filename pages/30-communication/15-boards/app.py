"""Message boards: boards, threads and posts, read one post per screen.

The boards are listed in boards.toml in this folder (who may read and post
on each); settings are in config.toml. Threads and posts are kept in MariaDB
(tables board_threads, board_posts, board_reads, made automatically).

Reading: one post per screen. SPACE (or RETURN) reads on: the rest of a
long post a screenful at a time, then the next post; the server only sends
the part being read. Posts can use the £ colour and reverse codes
(simplenet_text.py).

Keys (also in help.txt; ? on a post lists them):
    boards, threads   CRSR up/down and RETURN (1-9 in menu mode);
                      N new thread, A mark all read, B back
    a post            SPACE/RETURN read on, N next post, P previous post,
                      CRSR up/down (or + and -) scroll, R reply, Q reply
                      quoting it, V the poster's profile, E edit (yours,
                      for a while), D delete (yours), X report, H show a
                      post by someone you blocked, B back
                      moderators (boards.mod): L lock, T pin, M move,
                      Z delete the thread
    writing           with the boards' module (boardedit.prg, page.toml
                      [module]): on the C64, word wrap as you type, the
                      cursor keys move anywhere, RETURN starts a paragraph,
                      F7 (or CTRL+S) sends, RUN/STOP throws it away.
                      Without the module: a line at a time; an empty line
                      (or RUN/STOP) ends; then S send, C carry on, U take
                      back the last line, X throw it away, L change a
                      line, D delete one, I insert one, CRSR up/down (or
                      + and -) scroll the post

Notices: someone replying in a thread you posted in (or @naming you) gets a
notice that opens the post, and logging in tells you about threads with new
replies. Posts by people you've blocked are folded away (H shows one).
"""
import threading
import time
import tomllib
from datetime import datetime
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_notify as notify
import simplenet_social as social
import simplenet_text as rich

RESUME = True                # V (a profile) and back: carry on where you were
PERMISSIONS = {"boards.mod": "Moderate the message boards (delete posts; lock, pin, "
                             "move and delete threads)"}
SUBJECT_MAX = 40
LINE_MAX = 120
TYPE_ROW = 1                 # writing: the prompt on row 1, the typing on row 2
EDITOR = "boardedit.prg"     # the module that writes posts on the C64
ED_BLOCK = 512               # where its edit block goes in its data area
CHARS_MOST = 4000            # (what fits in the module's memory)
PAGE = admin.page_key(Path(__file__).parent)

TABLES = [
    """CREATE TABLE IF NOT EXISTS board_threads (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    board        VARCHAR(24) NOT NULL,
    subject      VARCHAR(80) NOT NULL,
    author_id    INT NOT NULL,
    author       VARCHAR(16) NOT NULL,
    created      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_post    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_post_id INT NOT NULL DEFAULT 0,
    last_author  VARCHAR(16) NOT NULL DEFAULT '',
    posts        INT NOT NULL DEFAULT 0,
    pinned       BOOLEAN NOT NULL DEFAULT FALSE,
    locked       BOOLEAN NOT NULL DEFAULT FALSE,
    INDEX by_board (board, last_post)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS board_posts (
    id        INT AUTO_INCREMENT PRIMARY KEY,
    thread_id INT NOT NULL,
    author_id INT NOT NULL,
    author    VARCHAR(16) NOT NULL,
    body      TEXT NOT NULL,
    created   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    edited    DATETIME NULL,
    deleted   BOOLEAN NOT NULL DEFAULT FALSE,
    INDEX by_thread (thread_id, id)
) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS board_reads (
    user_id   INT NOT NULL,
    thread_id INT NOT NULL,
    last_read INT NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, thread_id)
) CHARACTER SET utf8mb4""",
]

_lock = threading.Lock()
_ready = False
_last_post = {}              # account id -> time.monotonic() of their last post
_boards_cache = None         # (mtime, boards)


# ---------------------------------------------------------------------------
# Settings, boards, the tables
# ---------------------------------------------------------------------------
def _setting(ctx, name, default):
    return type(default)(ctx.config.get(name, default))


def _boards(log=print) -> list:
    """[{"name", "title", "about", "read", "post"}] from boards.toml."""
    global _boards_cache
    path = Path(__file__).parent / "boards.toml"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    if _boards_cache and _boards_cache[0] == mtime:
        return _boards_cache[1]
    out = []
    try:
        for b in tomllib.loads(path.read_text(encoding="utf-8")).get("board", []):
            name = str(b.get("name", "")).strip().lower()[:24]
            if not name or any(not (c.isalnum() or c in "-_") for c in name):
                log(f"boards.toml: a board needs a name of letters, digits, - and _")
                continue
            group = lambda k, d: str(b.get(k, d)) if str(b.get(k, d)) in admin.RANK else d
            out.append({"name": name, "title": str(b.get("title", name))[:30],
                        "about": str(b.get("about", "")), "read": group("read", "guest"),
                        "post": group("post", "user")})
    except Exception as e:
        log(f"boards.toml: {e}")
    _boards_cache = (mtime, out)
    return out


def _board(ctx, name) -> dict | None:
    return next((b for b in _boards(ctx.log) if b["name"] == name), None)


def _may(ctx, board, what) -> bool:
    return board is not None and admin.RANK.get(ctx.role, 0) >= admin.RANK[board[what]]


def _mod(ctx) -> bool:
    return bool(ctx.user) and ctx.can("boards.mod")


def _ensure(db):
    global _ready
    if not _ready:
        with db.cursor() as cur:
            for sql in TABLES:
                cur.execute(sql)
        _ready = True


def _me(ctx):
    """(account id, name) of the visitor, or None for a guest."""
    if not ctx.user:
        return None
    acc = admin.account(ctx.db, ctx.user)
    return (acc["id"], acc["name"]) if acc else None


def _fit(text, width):
    return text if rich.length(text) <= width else rich.fit(text, width - 1) + "."


def _when(value) -> str:
    return admin.when(value)


# ---------------------------------------------------------------------------
# Reading from the database
# ---------------------------------------------------------------------------
def _threads(ctx, board) -> list:
    """Threads of a board, pinned first, newest activity first, with "unread"."""
    with ctx.db.cursor() as cur:
        cur.execute("SELECT id, subject, author, posts, last_post, last_post_id, pinned, "
                    "locked, last_author FROM board_threads WHERE board = %s "
                    "ORDER BY pinned DESC, last_post DESC, id DESC", (board,))
        rows = cur.fetchall()
    reads = _reads(ctx, [r[0] for r in rows])
    keys = ("id", "subject", "author", "posts", "last_post", "last_post_id", "pinned",
            "locked", "last_author")
    out = []
    for r in rows:
        t = dict(zip(keys, r))
        t["unread"] = bool(ctx.user) and t["last_post_id"] > reads.get(t["id"], 0)
        out.append(t)
    return out


def _reads(ctx, ids) -> dict:
    me = _me(ctx)
    if me is None or not ids:
        return {}
    with ctx.db.cursor() as cur:
        cur.execute("SELECT thread_id, last_read FROM board_reads WHERE user_id = %s",
                    (me[0],))
        return {int(t): int(n) for t, n in cur.fetchall() if int(t) in set(ids)}


def _thread(ctx, tid) -> dict | None:
    with ctx.db.cursor() as cur:
        cur.execute("SELECT id, board, subject, author, posts, pinned, locked, author_id "
                    "FROM board_threads WHERE id = %s", (tid,))
        r = cur.fetchone()
    if not r:
        return None
    return dict(zip(("id", "board", "subject", "author", "posts", "pinned", "locked",
                     "author_id"), r))


def _posts(ctx, tid) -> list:
    with ctx.db.cursor() as cur:
        cur.execute("SELECT id, author_id, author, body, created, edited, deleted "
                    "FROM board_posts WHERE thread_id = %s ORDER BY id", (tid,))
        return [dict(zip(("id", "author_id", "author", "body", "created", "edited",
                          "deleted"), r)) for r in cur.fetchall()]


def _mark_read(ctx, tid, post_id):
    me = _me(ctx)
    if me is None:
        return
    with ctx.db.cursor() as cur:
        cur.execute("SELECT last_read FROM board_reads WHERE user_id = %s AND thread_id = %s",
                    (me[0], tid))
        row = cur.fetchone()
        if row is None:
            cur.execute("INSERT INTO board_reads (user_id, thread_id, last_read) "
                        "VALUES (%s, %s, %s)", (me[0], tid, post_id))
        elif int(row[0]) < post_id:
            cur.execute("UPDATE board_reads SET last_read = %s WHERE user_id = %s "
                        "AND thread_id = %s", (post_id, me[0], tid))


def _mark_all_read(ctx, board=None):
    me = _me(ctx)
    if me is None:
        return 0
    with ctx.db.cursor() as cur:
        if board:
            cur.execute("SELECT id, last_post_id FROM board_threads WHERE board = %s", (board,))
        else:
            cur.execute("SELECT id, last_post_id FROM board_threads")
        rows = cur.fetchall()
    for tid, last in rows:
        _mark_read(ctx, int(tid), int(last))
    return len(rows)


def notices_at_login(db, user_id, name):
    """simplenet_notify.py: threads you posted in that have new replies."""
    with db.cursor() as cur:
        cur.execute("SHOW TABLES LIKE 'board_threads'")
        if not cur.fetchone():
            return
        cur.execute("SELECT COUNT(DISTINCT t.id) FROM board_threads t "
                    "JOIN board_posts p ON p.thread_id = t.id AND p.author_id = %s "
                    "LEFT JOIN board_reads r ON r.thread_id = t.id AND r.user_id = %s "
                    "WHERE t.last_post_id > COALESCE(r.last_read, 0) "
                    "AND t.last_author <> %s", (user_id, user_id, name))
        n = int(cur.fetchone()[0])
    if n:
        notify.send(name, "board", f"New replies in {n} thread{'' if n == 1 else 's'} "
                    "you posted in", page=PAGE, key="board-unread")


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"boards database: {e}")
        return ctx.show("The message boards need the database.\n\n" + str(e)[:200])
    ctx.state.update(view="boards")
    _arrive(ctx)
    show(ctx)


def resume(ctx):
    _arrive(ctx)
    st = ctx.state
    if st.get("view") == "write" and st.get("step") == "editor" and st.get("draft"):
        if _editor(ctx):                             # (the module's memory was cleared:
            return _open_editor(ctx)                 # start it again with the draft)
        st["step"] = "review"
    show(ctx)


def pause(ctx):
    pass


def update(ctx):
    show(ctx)


def _arrive(ctx):
    """A notice's "go there": {"thread": id, "post": id}."""
    a = ctx.arrival
    if not (isinstance(a, dict) and a.get("thread")):
        return
    t = _thread(ctx, int(a["thread"]))
    if t is None or not _may(ctx, _board(ctx, t["board"]), "read"):
        ctx.state["note"] = "That thread isn't there any more."
        return
    ids = [p["id"] for p in _posts(ctx, t["id"])]
    pos = ids.index(a["post"]) if a.get("post") in ids else 0
    ctx.state.update(view="post", board=t["board"], thread=t["id"], pos=pos, scroll=0)


def key(ctx, key):
    st, k = ctx.state, key.lower()
    view = st.get("view", "boards")
    if view == "keys":                               # (the key list: any key goes back)
        st["view"] = "post"
        return show(ctx)
    if st.get("confirm"):
        return _confirm_key(ctx, k)
    if view in ("boards", "threads", "move"):
        if k in apps.cursor_keys(ctx):
            v = apps.cursor_key(ctx, f"cur:{view}", k)
            if v is None:
                return show(ctx)
            if isinstance(v, tuple):
                return _chosen(ctx, v)
            k = v
        if view == "boards":
            return _boards_key(ctx, k)
        if view == "threads":
            return _threads_key(ctx, k)
        if k == "b":
            st["view"] = "post"
        return show(ctx)
    if view == "post":
        return _post_key(ctx, k)
    if view == "write" and not ctx.is_fullscreen:    # (<- at the send step: F carries on)
        if k == "f":
            ctx.fullscreen(True)
        return show(ctx)
    if view == "write" and st.get("step") == "review":
        return _review_key(ctx, k)
    show(ctx)


def _chosen(ctx, v):
    st = ctx.state
    what, arg = v
    if what == "board":
        st.update(view="threads", board=arg)
        apps.cursor_reset(ctx, "cur:threads")
    elif what == "thread":
        _open_thread(ctx, arg)
    elif what == "move":
        _move(ctx, arg)
    return show(ctx)


def _open_thread(ctx, tid):
    """Open a thread at its first unread post (or the first)."""
    st = ctx.state
    posts = _posts(ctx, tid)
    read = _reads(ctx, [tid]).get(tid, 0)
    pos = next((i for i, p in enumerate(posts) if p["id"] > read), 0) if ctx.user else 0
    st.update(view="post", thread=tid, pos=pos, scroll=0, shown=None)


def line(ctx, text):
    st = ctx.state
    step, st["step"] = st.get("step"), None
    if step == "report":
        r = st.pop("report", {})
        if not text.strip():
            return show(ctx, "Not reported.")
        try:
            note = admin.report(ctx.db, ctx.user, r.get("name", ""), text.strip(),
                                r.get("context", ""), r.get("place", ""))
        except Exception as e:
            ctx.log(f"report: {e}")
            note = "Sorry, the report couldn't be saved."
        return show(ctx, note)
    d = st.get("draft")
    if d is None:
        return show(ctx)
    if step == "subject":
        subject = " ".join(text.split())[:SUBJECT_MAX]
        if not subject:
            return _throw_away(ctx, "No subject: nothing posted.")
        d["subject"] = subject
        if _editor(ctx):
            return _open_editor(ctx)
        return _ask_line(ctx)
    if step in ("pick:l", "pick:d", "pick:i"):
        return _picked(ctx, step[-1], text)
    if step == "redo":                               # L: the line's new text
        i = d.pop("at", 0)
        st["step"] = "review"
        if text.strip() and i < len(d["lines"]):
            d["lines"][i] = text.rstrip()[:LINE_MAX]
            _scroll_to(ctx, i)
            return show(ctx, f"Line {i + 1} changed.")
        _scroll_to(ctx, i)
        return show(ctx, f"Line {i + 1} kept.")
    if step == "insert":                             # I: the new line
        i = d.pop("at", 0)
        st["step"] = "review"
        if not text.strip():
            return show(ctx, "Nothing inserted.")
        d["lines"].insert(i, text.rstrip()[:LINE_MAX])
        _scroll_to(ctx, i)
        return show(ctx, f"Line {i + 1} inserted.")
    if step == "line":
        if not text.strip():
            st["step"] = "review"
            _scroll_to(ctx, None)
            return show(ctx)
        d["lines"].append(text.rstrip()[:LINE_MAX])
        if len(d["lines"]) >= _setting(ctx, "max_lines", 40):
            st["step"] = "review"
            _scroll_to(ctx, None)
            return show(ctx, "That is as long as a post can be.")
        return _ask_line(ctx)
    show(ctx)


def cancel(ctx):
    st = ctx.state
    step, st["step"] = st.get("step"), None
    if step == "report":
        st.pop("report", None)
        return show(ctx, "Not reported.")
    if step == "subject":
        return _throw_away(ctx, "Nothing posted.")
    if step == "line":
        st["step"] = "review"
        _scroll_to(ctx, None)
    if step in ("pick:l", "pick:d", "pick:i", "redo", "insert"):
        st["step"] = "review"
        (st.get("draft") or {}).pop("at", None)
    show(ctx)


# ---------------------------------------------------------------------------
# The list of boards
# ---------------------------------------------------------------------------
def _boards_key(ctx, k):
    if k == "a" and ctx.user:
        n = _mark_all_read(ctx)
        return show(ctx, "Everything marked as read." if n else None)
    show(ctx)


def _show_boards(ctx, note=None):
    w = ctx.width if ctx.is_fullscreen else ctx.width - 2
    boards = [b for b in _boards(ctx.log) if _may(ctx, b, "read")]
    counts, new = {}, {}
    with ctx.db.cursor() as cur:
        cur.execute("SELECT board, COUNT(*) FROM board_threads GROUP BY board")
        counts = {b: int(n) for b, n in cur.fetchall()}
        me = _me(ctx)
        if me:
            cur.execute("SELECT t.board, COUNT(*) FROM board_threads t LEFT JOIN board_reads r "
                        "ON r.thread_id = t.id AND r.user_id = %s "
                        "WHERE t.last_post_id > COALESCE(r.last_read, 0) GROUP BY t.board",
                        (me[0],))
            new = {b: int(n) for b, n in cur.fetchall()}
    rows = []
    for b in boards:
        n, u = counts.get(b["name"], 0), new.get(b["name"], 0)
        right = f"{u} new" if u else f"{n} thread{'' if n == 1 else 's'}"
        rows.append((("board", b["name"]), " " + _fit(b["title"], w - len(right) - 2)
                     .ljust(w - len(right) - 1) + right))
    if ctx.user:
        rows.append((("a"), " Mark all read (A)"))
    head = ["MESSAGE BOARDS"]
    if not boards:
        head += ["", "No boards are open to you."]
    if not ctx.user:
        head.append("Log in to post.")
    _screen(ctx, head, rows, note)


def _screen(ctx, lines, items, note=None, top=None):
    w = ctx.width
    out = [_fit(l, w) for l in lines]
    room = max(3, ctx.height - len(out) - 1 - (2 if note else 0))
    out += [apps.RULE] + apps.cursor_list(ctx, top or f"cur:{ctx.state.get('view')}", items, room)
    if note:
        out += [""] * max(1, ctx.height - 1 - len(out)) + [_fit(note, w)]
    ctx.show("\n".join(out[:ctx.height]))


# ---------------------------------------------------------------------------
# The threads of a board
# ---------------------------------------------------------------------------
def _threads_key(ctx, k):
    st = ctx.state
    board = _board(ctx, st.get("board"))
    if k == "b":
        st["view"] = "boards"
        return show(ctx)
    if k == "n":
        return _start(ctx, "thread", board=board)
    if k == "a" and ctx.user and board:
        _mark_all_read(ctx, board["name"])
        return show(ctx, "Marked as read.")
    show(ctx)


def _show_threads(ctx, note=None):
    st = ctx.state
    board = _board(ctx, st.get("board"))
    if board is None or not _may(ctx, board, "read"):
        st["view"] = "boards"
        return _show_boards(ctx, "That board isn't open.")
    w = ctx.width if ctx.is_fullscreen else ctx.width - 2
    rows = []
    for t in _threads(ctx, board["name"]):
        mark = ("*" if t["unread"] else " ") + ("^" if t["pinned"] else " ")
        right = str(t["posts"]) + ("#" if t["locked"] else " ")
        rows.append((("thread", t["id"]), mark + _fit(rich.plain(t["subject"]),
                                                      w - len(right) - 3).ljust(w - len(right) - 2)
                     + right))
    if _may(ctx, board, "post") and ctx.user:
        rows.append(("n", " New thread (N)"))
    if ctx.user:
        rows.append(("a", " Mark all read (A)"))
    rows.append(("b", " Back (B)"))
    head = [board["title"].upper(), _fit(board["about"], ctx.width)]
    if len(rows) <= 3:
        head += ["", "No threads yet."]
    else:
        head += apps.key_lines(ctx, ["* new", "^ pinned", "# locked", "posts"])
    _screen(ctx, head, rows, note)


# ---------------------------------------------------------------------------
# Reading a post
# ---------------------------------------------------------------------------
def _body_lines(ctx, post, width) -> list:
    st = ctx.state
    if post["deleted"]:
        return ["(This post was deleted.)"]
    if ctx.user and post["author"].lower() != ctx.user.lower() and st.get("shown") != post["id"] \
            and social.has_blocked(ctx.db, ctx.user, post["author"]):
        return ["(A post by someone you've blocked.", "H shows it.)"]
    out = []
    for raw in str(post["body"]).split("\n"):
        out += rich.wrap(raw, width) if raw.strip() else [""]
    return out


POST_KEYS = ["R reply", "Q quote", "V who", "B back", "? keys"]


def _view_rows(ctx) -> int:
    """Rows for the post: 3 at the top, the status and the keys at the bottom."""
    return max(1, ctx.height - 4 - len(apps.key_lines(ctx, POST_KEYS)))


def _post_key(ctx, k):
    st = ctx.state
    t = _thread(ctx, st.get("thread"))
    if t is None:
        st["view"] = "threads"
        return show(ctx, "That thread has gone.")
    posts = _posts(ctx, t["id"])
    if not posts:
        st["view"] = "threads"
        return show(ctx)
    pos = min(st.get("pos", 0), len(posts) - 1)
    p = posts[pos]
    lines = _body_lines(ctx, p, ctx.width)
    rows = _view_rows(ctx)
    scroll = st.get("scroll", 0)
    more = scroll + rows < len(lines)
    if k in (" ", "return", "space") or (k == "n" and not ctx.is_fullscreen and more):
        if more:
            st["scroll"] = scroll + rows - 1
            return show(ctx)
        k = "n"
    if k in ("down", "+"):
        if more:
            st["scroll"] = scroll + 1 if ctx.is_fullscreen else scroll + rows - 1
        return show(ctx)
    if k in ("up", "-"):
        st["scroll"] = max(0, scroll - (1 if ctx.is_fullscreen else rows - 1))
        return show(ctx)
    if k == "n":
        if pos + 1 < len(posts):
            st.update(pos=pos + 1, scroll=0, shown=None)
            return show(ctx)
        return show(ctx, "That was the last post. B: back to the threads.")
    if k == "p":
        if pos > 0:
            st.update(pos=pos - 1, scroll=0, shown=None)
        return show(ctx)
    if k == "b":
        st["view"] = "threads"
        return show(ctx)
    if k == "?":
        st["view"] = "keys"
        return show(ctx)
    if k == "h":
        st.update(shown=p["id"], scroll=0)
        return show(ctx)
    if k in ("r", "q"):
        return _start(ctx, "reply", board=_board(ctx, t["board"]), thread=t,
                      quote=p if k == "q" else None)
    if k == "v":
        page = str(ctx.config.get("profile_page", "12-notices"))
        return ctx.go(page, {"profile": p["author"]})
    me = _me(ctx)
    mine = me is not None and p["author_id"] == me[0]
    if k == "e" and (mine or _mod(ctx)) and not p["deleted"]:
        limit = _setting(ctx, "edit_minutes", 60)
        if mine and not _mod(ctx) and limit and _age_minutes(p["created"]) > limit:
            return show(ctx, f"Posts can be edited for {limit} minutes.")
        return _start(ctx, "edit", board=_board(ctx, t["board"]), thread=t, post=p)
    if k == "d" and (mine or _mod(ctx)) and not p["deleted"]:
        return _ask_yes_no(ctx, ("delete", p["id"]), "Delete this post?")
    if k == "x" and ctx.user and not mine:
        st.update(step="report", report={"name": p["author"], "context": rich.plain(
            str(p["body"]))[:200], "place": f"board {t['board']}: {rich.plain(t['subject'])}"})
        ctx.ask(f"Why report {p['author']}?", LINE_MAX)
        return show(ctx)
    if _mod(ctx):
        if k == "l":
            _set_flag(ctx, t, "locked", not t["locked"])
            return show(ctx, "Thread locked." if not t["locked"] else "Thread unlocked.")
        if k == "t":
            _set_flag(ctx, t, "pinned", not t["pinned"])
            return show(ctx, "Thread pinned." if not t["pinned"] else "Thread unpinned.")
        if k == "m":
            st["view"] = "move"
            apps.cursor_reset(ctx, "cur:move")
            return show(ctx)
        if k == "z":
            return _ask_yes_no(ctx, ("zap", t["id"]), "Delete the whole thread?")
    show(ctx)


def _age_minutes(value) -> float:
    if not hasattr(value, "timestamp"):
        try:
            value = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return 0
    return (time.time() - value.timestamp()) / 60


def _show_post(ctx, note=None):
    st = ctx.state
    t = _thread(ctx, st.get("thread"))
    if t is None or not _may(ctx, _board(ctx, t["board"]), "read"):
        st["view"] = "threads"
        return _show_threads(ctx, "That thread has gone.")
    posts = _posts(ctx, t["id"])
    if not posts:
        st["view"] = "threads"
        return _show_threads(ctx, note)
    w = ctx.width
    pos = min(st.get("pos", 0), len(posts) - 1)
    st["pos"] = pos
    p = posts[pos]
    if not p["deleted"]:
        _mark_read(ctx, t["id"], p["id"])
    lines = _body_lines(ctx, p, w)
    rows = _view_rows(ctx)
    scroll = min(st.get("scroll", 0), max(0, len(lines) - rows))
    st["scroll"] = scroll
    shown = lines[scroll:scroll + rows]
    count = f"{pos + 1}/{len(posts)}"
    who = f"{p['author']}, {_when(p['created'])}" + (" (edited)" if p["edited"] else "")
    head = [_fit(t["subject"], w - (9 if t["locked"] else 0)) + (" (locked)" if t["locked"]
                                                                  else ""),
            _fit(who, w - len(count) - 1).ljust(w - len(count)) + count, apps.RULE]
    more = scroll + rows < len(lines)
    if note:
        status = note
    elif more:
        status = f"More below: SPACE ({min(99, (scroll + rows) * 100 // len(lines))}%)"
    elif pos + 1 < len(posts):
        status = "SPACE: next post"
    else:
        status = "Last post. B: back to the threads"
    if not ctx.is_fullscreen:
        status = status.replace("SPACE", "N")
    out = head + shown + [""] * (rows - len(shown)) + [_fit(status, w)] \
        + apps.key_lines(ctx, POST_KEYS)
    if st.get("confirm"):
        out = head + [""] + [st.get("question", "Are you sure?")] + [""] + apps.cursor_list(
            ctx, "cur:confirm", [("y", " Yes (Y)"), ("n", " No (N)")], 3)
    ctx.show("\n".join(out[:ctx.height]))


def _show_keys(ctx):
    lines = ["KEYS ON A POST", apps.RULE,
             "SPACE/RETURN read on (N in menu mode)", "N next post    P previous post",
             "CRSR up/down (or + -) scroll", "R reply        Q reply, quoting",
             "V the poster's profile", "E edit yours   D delete yours",
             "X report the post", "H show a post you hid by blocking", "B back to the threads"]
    if _mod(ctx):
        lines += ["", "Moderators:", "L lock/unlock  T pin/unpin", "M move the thread",
                  "Z delete the whole thread", "D delete any post  E edit any"]
    lines += ["", "Colours in posts: ££1-££8, shift ££1-8,", "££9/££0 reverse, ££) normal colour.",
              "", "Press any key."]
    ctx.show("\n".join(lines[:ctx.height]))


def _ask_yes_no(ctx, what, question):
    st = ctx.state
    st.update(confirm=what, question=question)
    st["cur:confirm"] = {"page": 0, "cur": 1}
    show(ctx)


def _confirm_key(ctx, k):
    st = ctx.state
    if k in apps.cursor_keys(ctx):
        v = apps.cursor_key(ctx, "cur:confirm", k)
        if v is None:
            return show(ctx)
        k = v
    if k not in ("y", "n"):
        return show(ctx)
    what = st.pop("confirm")
    if k != "y":
        return show(ctx, "OK, nothing changed.")
    if what[0] == "delete":
        _delete_post(ctx, what[1])
        return show(ctx, "Post deleted.")
    if what[0] == "zap":
        _delete_thread(ctx, what[1])
        st["view"] = "threads"
        return show(ctx, "Thread deleted.")
    show(ctx)


# ---------------------------------------------------------------------------
# Moderating
# ---------------------------------------------------------------------------
def _set_flag(ctx, t, flag, on):
    with ctx.db.cursor() as cur:
        cur.execute(f"UPDATE board_threads SET {flag} = %s WHERE id = %s", (bool(on), t["id"]))
    action = {"locked": ("lock", "unlock"), "pinned": ("pin", "unpin")}[flag][0 if on else 1]
    _log(ctx, f"board {action}", t)


def _log(ctx, action, t, reason=""):
    try:
        admin.log(ctx.db, ctx.user, action, f"{t['board']}: {rich.plain(t['subject'])}"[:60],
                  reason)
    except Exception as e:
        ctx.log(f"action log: {e}")


def _delete_post(ctx, pid):
    with ctx.db.cursor() as cur:
        cur.execute("SELECT thread_id, author_id FROM board_posts WHERE id = %s", (pid,))
        row = cur.fetchone()
        if not row:
            return
        cur.execute("UPDATE board_posts SET deleted = TRUE WHERE id = %s", (pid,))
    me = _me(ctx)
    t = _thread(ctx, int(row[0]))
    if t and (me is None or int(row[1]) != me[0]):          # a moderator's
        _log(ctx, "board delete post", t)


def _delete_thread(ctx, tid):
    t = _thread(ctx, tid)
    if t is None:
        return
    with ctx.db.cursor() as cur:
        cur.execute("DELETE FROM board_posts WHERE thread_id = %s", (tid,))
        cur.execute("DELETE FROM board_reads WHERE thread_id = %s", (tid,))
        cur.execute("DELETE FROM board_threads WHERE id = %s", (tid,))
    _log(ctx, "board delete thread", t)


def _show_move(ctx, note=None):
    st = ctx.state
    t = _thread(ctx, st.get("thread"))
    rows = [(("move", b["name"]), " " + b["title"]) for b in _boards(ctx.log)
            if t and b["name"] != t["board"]] + [("b", " Back (B)")]
    _screen(ctx, ["MOVE THE THREAD TO", ""], rows, note)


def _move(ctx, name):
    st = ctx.state
    t = _thread(ctx, st.get("thread"))
    st["view"] = "post"
    if t is None or _board(ctx, name) is None:
        return
    with ctx.db.cursor() as cur:
        cur.execute("UPDATE board_threads SET board = %s WHERE id = %s", (name, t["id"]))
    _log(ctx, "board move", t, f"to {name}")
    st.update(board=name, note=f"Moved to {_board(ctx, name)['title']}.")


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------
def _start(ctx, kind, board=None, thread=None, quote=None, post=None):
    st = ctx.state
    if _me(ctx) is None:
        return show(ctx, "Log in to post.")
    if kind != "edit" and not _may(ctx, board, "post"):
        return show(ctx, "You can't post on this board.")
    if thread and thread["locked"] and kind == "reply" and not _mod(ctx):
        return show(ctx, "This thread is locked.")
    if thread and kind == "reply":
        problem = _blocked_by_starter(ctx, thread)
        if problem:
            return show(ctx, problem)
    lines = []
    if quote is not None and not quote["deleted"]:
        lines.append(f"£(> {quote['author']} wrote:")
        for raw in str(quote["body"]).split("\n"):
            plain = rich.plain(raw).strip()
            if plain and not plain.startswith(">"):
                lines.append(f"£(> {plain}"[:LINE_MAX])
                if len(lines) > _setting(ctx, "quote_lines", 3):
                    break
    if kind == "edit":
        lines = str(post["body"]).split("\n")
    st["draft"] = {"kind": kind, "board": board["name"] if board else None,
                   "thread": thread["id"] if thread else None,
                   "subject": thread["subject"] if thread else None,
                   "post": post["id"] if post else None, "lines": lines,
                   "back": st.get("view")}
    st["view"] = "write"
    if not ctx.is_fullscreen:                        # (writing is always full screen)
        ctx.fullscreen(True)
    if kind == "thread":
        st["step"] = "subject"
        ctx.ask("Subject (RUN/STOP: never mind):", SUBJECT_MAX, row=TYPE_ROW)
        return show(ctx)
    if _editor(ctx):
        return _open_editor(ctx)
    if kind == "edit":
        st["step"] = "review"
        st["wscroll"] = 0
        return show(ctx)
    return _ask_line(ctx)


def _blocked_by_starter(ctx, thread) -> str | None:
    """Someone who blocked you can't be replied to in their own thread."""
    if social.has_blocked(ctx.db, thread["author"], ctx.user):
        return f"{thread['author']} has blocked you."
    return None


def _ask_line(ctx, note=None):
    st = ctx.state
    d = st["draft"]
    st["step"] = "line"
    if not ctx.is_fullscreen:
        ctx.fullscreen(True)
    n, most = len(d["lines"]) + 1, _setting(ctx, "max_lines", 40)
    ctx.ask(f"Line {n} of {most} (RETURN alone: done):", LINE_MAX, row=TYPE_ROW)
    show(ctx, note)


def _editor(ctx) -> bool:
    """The boards' module is running on the visitor's C64: posts are written there."""
    return ctx.module_name == EDITOR and ctx.game is not None


def _chars_most(ctx) -> int:
    return max(100, min(int(_setting(ctx, "max_chars", 2000)), CHARS_MOST))


def _to_module(text: str) -> bytes:
    """A post for the module's editor: ASCII, "\\" for £, "|" for RETURN."""
    out = []
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            out.append("|")
        elif ch == "£":
            out.append("\\")
        elif ch == "|":
            out.append("/")                          # ("|" means RETURN to the module)
        else:
            out.append(ch if " " <= ch <= "z" else "?")
    return "".join(out).encode("ascii")


def _editor_rows(ctx):
    """(first row, rows, the counter's row) of the writing screen: the title
    and a line, the writing, a line, the keys (the counter at their right)."""
    h = ctx.height
    return 2, max(1, h - 4), h - 1


def _open_editor(ctx, note=None):
    st = ctx.state
    d = st["draft"]
    st["step"] = "editor"
    st["incoming"] = ""
    if not ctx.is_fullscreen:
        ctx.fullscreen(True)
    first, rows, status = _editor_rows(ctx)
    most = _chars_most(ctx)
    text = _to_module("\n".join(d["lines"]))[:most]
    ctx.module_send(ED_BLOCK, bytes([1, first, rows, status, most & 255, most >> 8, 255])
                    + text + b"\0")
    show(ctx, note)


def _close_editor(ctx):
    ctx.module_send(ED_BLOCK, b"\0")
    ctx.state.pop("incoming", None)


def module(ctx, text):
    """From boardedit.prg: "P" + part of the post (more follows), "D" + the
    last part (send it), "X" (throw it away). RETURN comes as "|"."""
    st = ctx.state
    d = st.get("draft")
    if st.get("step") != "editor" or d is None:      # (not writing: stop the editor)
        _close_editor(ctx)
        return show(ctx)
    kind, part = text[:1], text[1:]
    if kind == "X":
        _close_editor(ctx)
        return _throw_away(ctx, "Thrown away." if d["kind"] != "edit" else "Not changed.")
    st["incoming"] = (st.get("incoming", "") + part)[:CHARS_MOST + 300]
    if kind == "P":
        return show(ctx)
    body, st["incoming"] = st["incoming"][:_chars_most(ctx)], ""
    d["lines"] = body.split("|")
    _send(ctx)
    if st.get("draft") is None:                      # (sent, or thrown away)
        _close_editor(ctx)


def _throw_away(ctx, note):
    st = ctx.state
    d = st.pop("draft", None) or {}
    st["view"] = d.get("back") if d.get("back") in ("threads", "post") else "threads"
    st["step"] = None
    show(ctx, note)


def _review_key(ctx, k):
    st = ctx.state
    d = st["draft"]
    if k == "s":
        return _send(ctx)
    if k == "c":
        if len(d["lines"]) >= _setting(ctx, "max_lines", 40):
            return show(ctx, "That is as long as a post can be.")
        return _ask_line(ctx)
    if k == "u" and d["lines"]:
        d["lines"].pop()
        _scroll_to(ctx, None)
        return show(ctx)
    if k in ("l", "d", "i"):
        if not d["lines"]:
            return show(ctx, "There are no lines yet: C to write.")
        if k == "i" and len(d["lines"]) >= _setting(ctx, "max_lines", 40):
            return show(ctx, "That is as long as a post can be.")
        st["step"] = "pick:" + k
        what = {"l": "change", "d": "delete", "i": "insert a line before"}[k]
        ctx.ask(f"Which line to {what}? (1-{len(d['lines'])})", 2, row=TYPE_ROW)
        return show(ctx)
    if k in ("down", "+", "up", "-"):
        st["wscroll"] = st.get("wscroll", 0) + (1 if k in ("down", "+") else -1)
        return show(ctx)                             # (_show_write keeps it in range)
    if k == "x":
        return _throw_away(ctx, "Thrown away." if d["kind"] != "edit" else "Not changed.")
    show(ctx)


def _picked(ctx, what, text):
    """L, D or I: the visitor typed a line number."""
    st = ctx.state
    d = st["draft"]
    st["step"] = "review"
    n = int(text) if text.strip().isdigit() else 0
    if not 1 <= n <= len(d["lines"]):
        return show(ctx, f"No line {text.strip()}." if text.strip() else None)
    i = n - 1
    _scroll_to(ctx, i)
    if what == "d":
        d["lines"].pop(i)
        return show(ctx, f"Line {n} deleted.")
    d["at"] = i
    if what == "l":
        st["step"] = "redo"
        ctx.ask(f"Line {n} (RETURN alone: keep it):", LINE_MAX, row=TYPE_ROW)
    else:
        st["step"] = "insert"
        ctx.ask(f"New line {n} (RETURN alone: none):", LINE_MAX, row=TYPE_ROW)
    show(ctx)


def _numbered(ctx, lines, width) -> tuple:
    """The post's lines numbered for the review screen: (rows, the row each
    line starts on)."""
    rows, starts = [], []
    for i, raw in enumerate(lines):
        starts.append(len(rows))
        label = f"{i + 1:>2} "
        wrapped = rich.wrap(raw, width - 3) if raw.strip() else [""]
        rows += [label + wrapped[0]] + ["   " + w for w in wrapped[1:]]
    return rows, starts


def _scroll_to(ctx, i):
    """Show typed line i (None: the end) in the review screen."""
    d = ctx.state.get("draft") or {}
    if i is None:
        ctx.state["wscroll"] = 1 << 20                # (_show_write keeps it in range)
        return
    _, starts = _numbered(ctx, d.get("lines", []), ctx.width)
    ctx.state["wscroll"] = starts[max(0, i - 1)] if i < len(starts) else 1 << 20   # (from the line before)


def _show_write(ctx, note=None):
    st = ctx.state
    d = st["draft"]
    w, h = ctx.width, ctx.height
    title = {"thread": "New thread", "reply": "Reply", "edit": "Editing"}[d["kind"]]
    head = _fit(f"{title}: {d['subject']}" if d["subject"] else title, w)
    if not ctx.is_fullscreen:                        # (<- at the send step)
        what = "a post" if d["kind"] != "edit" else "an edit"
        return ctx.show(f"{head}\n\nYou're writing {what}.\n\nF carries on (it's all still "
                        "there).")
    if st.get("step") == "editor":                   # (the module draws the writing)
        first, rows, status = _editor_rows(ctx)
        out = [head, apps.RULE] + [""] * rows
        out.append(_fit(note, w) if note else apps.RULE)
        out.append(_fit("F7 send  RUN/STOP throw away", max(1, w - 10)))
        return ctx.show("\n".join(out))
    body = []
    for raw in d["lines"]:
        body += rich.wrap(raw, w) if raw.strip() else [""]
    if st.get("step") == "review":
        keys = ["S send", "C more", "U undo", "X throw away"]
        if d["kind"] == "edit":
            keys = ["S save", "C more", "U undo", "X cancel"]
        numbered, _ = _numbered(ctx, d["lines"], w)
        more = ["L change", "D delete", "I insert"]

        def screen_top(scrolls):
            return [head] + apps.key_lines(ctx, keys) \
                + apps.key_lines(ctx, more + (["CRSR scroll"] if scrolls else [])) \
                + ([_fit(note, w)] if note else []) + [apps.RULE]
        out = screen_top(False)
        if len(numbered) > h - len(out):             # (it scrolls: say so)
            out = screen_top(True)
        rows = max(1, h - len(out))
        top = max(0, min(st.get("wscroll", 1 << 20), len(numbered) - rows))
        st["wscroll"] = top
        shown = numbered[top:top + rows] if numbered else ["(nothing written yet)"]
        return ctx.show("\n".join(out + shown))
    if st.get("step") in ("redo", "insert"):          # the line being changed, under the typing
        i = d.get("at", 0)
        out = [head] + [""] * (TYPE_ROW + 1)
        out.append(_fit(note, w) if note else apps.RULE)
        if st["step"] == "redo" and i < len(d["lines"]):
            out.append(f"Line {i + 1} now:")
            out += rich.wrap(d["lines"][i], w) or [""]
        elif st["step"] == "insert" and i < len(d["lines"]):
            out.append(f"It goes before line {i + 1}:")
            out += rich.wrap(d["lines"][i], w) or [""]
        return ctx.show("\n".join(out[:h]))
    # typing: the prompt and the typing under the title, the post so far below
    out = [head] + [""] * (TYPE_ROW + 1)              # (the prompt and the typing go here)
    out.append(_fit(note, w) if note else apps.RULE)
    rows = h - len(out)
    if str(st.get("step", "")).startswith("pick:"):  # (choosing a line: numbered,
        numbered, _ = _numbered(ctx, d["lines"], w)  # where the review screen was)
        top = max(0, min(st.get("wscroll", 0), len(numbered) - rows))
        out += numbered[top:top + rows] if rows > 0 else []
        return ctx.show("\n".join(out))
    out += body[-rows:] if rows > 0 else []
    ctx.show("\n".join(out))


def _send(ctx):
    st = ctx.state
    d = st["draft"]
    me = _me(ctx)
    if me is None:
        return show(ctx, "Log in to post.")
    lines = list(d["lines"])
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        if st.get("step") == "editor":
            return show(ctx, "There's nothing to send yet.")
        return show(ctx, "There's nothing to send yet: C to write.")
    body = "\n".join(lines)
    if d["kind"] == "edit":
        with ctx.db.cursor() as cur:
            cur.execute("UPDATE board_posts SET body = %s, edited = NOW() WHERE id = %s",
                        (body, d["post"]))
        st.pop("draft")
        st.update(view="post", step=None)
        return show(ctx, "Saved.")
    now = time.monotonic()
    gap = _setting(ctx, "min_gap", 30.0)
    with _lock:
        if now - _last_post.get(me[0], -1e9) < gap and not _mod(ctx):
            return show(ctx, "Wait a little, then send again.")
        _last_post[me[0]] = now
    with ctx.db.cursor() as cur:
        if d["kind"] == "thread":
            cur.execute("INSERT INTO board_threads (board, subject, author_id, author, "
                        "last_author) VALUES (%s, %s, %s, %s, %s)",
                        (d["board"], d["subject"], me[0], me[1], me[1]))
            tid = cur.lastrowid
        else:
            tid = d["thread"]
            t = _thread(ctx, tid)
            if t is None:
                return _throw_away(ctx, "That thread has gone.")
            if t["locked"] and not _mod(ctx):
                return show(ctx, "This thread was locked meanwhile.")
        cur.execute("INSERT INTO board_posts (thread_id, author_id, author, body) "
                    "VALUES (%s, %s, %s, %s)", (tid, me[0], me[1], body))
        pid = cur.lastrowid
        cur.execute("UPDATE board_threads SET posts = posts + 1, last_post = NOW(), "
                    "last_post_id = %s, last_author = %s WHERE id = %s", (pid, me[1], tid))
    _mark_read(ctx, tid, pid)
    ctx.log(f"board post by {me[1]} in thread {tid}")
    _tell(ctx, tid, pid, me[1], body, d["kind"] == "thread")
    st.pop("draft")
    count = len(_posts(ctx, tid))
    st.update(view="post", thread=tid, pos=count - 1, scroll=0, step=None, shown=None)
    show(ctx, "Posted.")


def _tell(ctx, tid, pid, me, body, new_thread):
    """Notices: everyone who posted in the thread, and @names in the post."""
    t = _thread(ctx, tid)
    if t is None:
        return
    subject = rich.plain(t["subject"])
    told = {me.lower()}
    if not new_thread:
        for name in {p["author"] for p in _posts(ctx, tid) if not p["deleted"]}:
            if name.lower() in told or social.between(ctx.db, me, name):
                continue
            told.add(name.lower())
            notify.send(name, "board", f"{me} replied: {subject}", sender=me, page=PAGE,
                        key=f"board:{tid}", data={"thread": tid, "post": pid})
    import re
    for name in re.findall(r"@([A-Za-z][A-Za-z0-9_.-]{2,15})", rich.plain(body)):
        if name.lower() in told:
            continue
        acc = admin.account(ctx.db, name)
        if acc is None or social.between(ctx.db, me, acc["name"]):
            continue
        told.add(name.lower())
        notify.send(acc["name"], "board", f"{me} named you: {subject}", sender=me, page=PAGE,
                    key=f"board-at:{tid}", data={"thread": tid, "post": pid})


# ---------------------------------------------------------------------------
def show(ctx, note=None):
    st = ctx.state
    note = note or st.pop("note", None)
    view = st.get("view", "boards")
    try:
        if view == "keys":
            return _show_keys(ctx)
        if view == "write" and st.get("draft"):
            return _show_write(ctx, note)
        if view == "post":
            return _show_post(ctx, note)
        if view == "move":
            return _show_move(ctx, note)
        if view == "threads":
            return _show_threads(ctx, note)
    except Exception as e:                           # (the database went away...)
        ctx.log(f"boards: {type(e).__name__}: {e}")
        st["view"] = "boards"
        note = "Sorry, that didn't work. Try again."
    try:
        _show_boards(ctx, note)
    except Exception as e:
        ctx.log(f"boards: {type(e).__name__}: {e}")
        ctx.show("The message boards need the database.\n\n" + str(e)[:200])
