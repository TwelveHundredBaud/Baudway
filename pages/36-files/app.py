"""Files: downloads to a disk, previews, and members' uploads.

The files are listed one per .toml in files/ (copy files/_template.toml),
with the files themselves beside them. The list opens with Search,
Alphabetic and Category; a file's screen offers D download, and V view or
L listen for pictures, SID tunes and sampled sounds. Disk images (.d64)
can be written to a real disk (W) or saved as a .d64 file (F).

Moving a file is a module's job (modules/files): download.prg, diskwrite.prg
and upload.prg take over the modem while they work and talk to the server
in checked frames (simplenet_transfer). Each is sent when first needed;
its job goes with the next reply (update), and it reports "XF END" when done.

The web client (ctx.web) has no disk drive and runs no modules: a download
is saved by the browser (ctx.send_file), and an upload comes from the
browser's file picker (ctx.ask_file, then file()).

Uploads: a member asks for upload rights (U); the moderators with
files.approve get a notice and allow or decline it in the notices panel.
An uploaded file waits in pending/ until one of them approves it (R review
on this page); files.delete lets a moderator remove files.
"""
import re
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
import simplenet_notify as notify
import simplenet_transfer as xfer

FOLDER = Path(__file__).parent
FILES = FOLDER / "files"
PENDING = FOLDER / "pending"
PAGE = admin.page_key(FOLDER)

PERMISSIONS = {
    "files.approve": "Files: allow upload rights and approve uploaded files",
    "files.delete": "Files: delete files",
}
ROLES = ["guest", "user", "moderator", "owner"]

BAR = (2, 5, 30)                # the progress bar: column, row, cells (row 5 of the box)

TABLES = ["""CREATE TABLE IF NOT EXISTS file_downloads (
    user_id INT NOT NULL,
    day     VARCHAR(10) NOT NULL,
    count   INT NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
)""", """CREATE TABLE IF NOT EXISTS file_uploaders (
    user_id    INT PRIMARY KEY,
    granted_by VARCHAR(32) NOT NULL DEFAULT '',
    granted    VARCHAR(19) NOT NULL DEFAULT ''
)""", """CREATE TABLE IF NOT EXISTS file_requests (
    user_id INT PRIMARY KEY,
    asked   VARCHAR(19) NOT NULL DEFAULT ''
)""", """CREATE TABLE IF NOT EXISTS file_prefs (
    user_id INT PRIMARY KEY,
    drive   INT NOT NULL DEFAULT 8
)"""]

KINDS = {".prg": "prg", ".seq": "seq", ".sid": "sid", ".kla": "picture", ".koa": "picture",
         ".png": "picture", ".d64": "d64", ".wav": "sample"}
KIND_NAMES = {"prg": "Program", "seq": "Sequential file", "sid": "SID music",
              "picture": "Picture", "sample": "Sampled sound", "d64": "Disk image"}

_lock = threading.Lock()
_ready = False
_catalog = (None, [])


# ---------------------------------------------------------------------------
# Settings and tables
# ---------------------------------------------------------------------------
def _setting(ctx, name, default):
    try:
        return type(default)(ctx.config.get(name, default))
    except (TypeError, ValueError):
        return default


def _ensure(db):
    global _ready
    if not _ready:
        with _lock, db.cursor() as cur:
            for sql in TABLES:
                cur.execute(sql)
            _ready = True


def _uid(ctx):
    acc = admin.account(ctx.db, ctx.user) if ctx.user else None
    return acc["id"] if acc else None


def _role_at_least(ctx, role: str) -> bool:
    if role not in ROLES:
        return False
    return (ROLES.index(ctx.role) if ctx.role in ROLES else 0) >= ROLES.index(role)


def _downloads_left(ctx) -> int | None:
    """Downloads left today, or None (no limit for this visitor)."""
    per_day = _setting(ctx, "downloads_per_day", 2)
    if per_day <= 0 or _role_at_least(ctx, str(ctx.config.get("unlimited_role", "moderator"))):
        return None
    uid = _uid(ctx)
    if uid is None:
        return 0
    _ensure(ctx.db)
    with ctx.db.cursor() as cur:
        cur.execute("SELECT count FROM file_downloads WHERE user_id = %s AND day = %s",
                    (uid, date.today().isoformat()))
        row = cur.fetchone()
    return max(0, per_day - (int(row[0]) if row else 0))


def _count_download(ctx):
    uid = _uid(ctx)
    if uid is None:
        return
    _ensure(ctx.db)
    day = date.today().isoformat()
    with _lock, ctx.db.cursor() as cur:
        cur.execute("SELECT count FROM file_downloads WHERE user_id = %s AND day = %s",
                    (uid, day))
        row = cur.fetchone()
        cur.execute("REPLACE INTO file_downloads (user_id, day, count) VALUES (%s, %s, %s)",
                    (uid, day, (int(row[0]) if row else 0) + 1))


def _drive(ctx) -> int:
    uid = _uid(ctx)
    if uid is not None:
        _ensure(ctx.db)
        with ctx.db.cursor() as cur:
            cur.execute("SELECT drive FROM file_prefs WHERE user_id = %s", (uid,))
            row = cur.fetchone()
        if row:
            return int(row[0])
    return _setting(ctx, "default_drive", 8)


def _set_drive(ctx, n: int):
    uid = _uid(ctx)
    if uid is not None:
        _ensure(ctx.db)
        with ctx.db.cursor() as cur:
            cur.execute("REPLACE INTO file_prefs (user_id, drive) VALUES (%s, %s)", (uid, n))


def may_upload(db, user, role) -> bool:
    if role == "owner" or admin.can(db, user, role, "files.approve"):
        return True
    acc = admin.account(db, user) if user else None
    if not acc:
        return False
    _ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT user_id FROM file_uploaders WHERE user_id = %s", (acc["id"],))
        return cur.fetchone() is not None


def approvers(db) -> list[str]:
    """Who gets upload requests and review notices: owners, and moderators
    with files.approve."""
    return [n for n, r in admin.staff(db)
            if r == "owner" or (r == "moderator" and admin.can(db, n, r, "files.approve"))]


# ---------------------------------------------------------------------------
# The catalog
# ---------------------------------------------------------------------------
def disk_name(text: str) -> str:
    """A name for the C64's disk: upper case, up to 16 characters."""
    t = re.sub(r"[^A-Z0-9 .\-!#$%&'()+]", "", str(text).upper().replace("_", " "))
    return t[:16] or "FILE"


def _entry(raw: dict, folder: Path, log, source: str) -> dict | None:
    if not raw.get("name") or not raw.get("file"):
        log(f"files: {source} needs a name and a file: left out")
        return None
    e = dict(raw)
    e["name"] = str(e["name"]).strip()
    path = folder / str(e["file"])
    if not path.is_file():
        log(f"files: {source}: {path.name} isn't there: left out")
        return None
    e["path"] = path
    e["kind"] = str(e.get("type") or KINDS.get(path.suffix.lower(), "prg")).lower()
    e["size"] = path.stat().st_size
    e["disk_name"] = disk_name(e.get("disk_name") or path.stem)
    g = e.get("category") or "Unsorted"
    e["cats"] = [str(x).strip() for x in (g if isinstance(g, list) else [g]) if str(x).strip()] \
        or ["Unsorted"]
    e["alpha"] = doors.derive_alpha(str(e.get("alpha") or e["name"]))
    pv = e.get("preview")
    e["preview_path"] = (folder / str(pv)) if pv and (folder / str(pv)).is_file() else None
    e["id"] = source
    return e


def catalog(ctx) -> list[dict]:
    """The files: files/*.toml (not _template), checked once per change."""
    global _catalog
    tomls = sorted(p for p in FILES.glob("*.toml") if not p.name.startswith("_"))
    key = tuple((p.name, p.stat().st_mtime) for p in tomls)
    with _lock:
        if _catalog[0] == key:
            return _catalog[1]
    out = []
    for p in tomls:
        try:
            with p.open("rb") as f:
                e = _entry(tomllib.load(f), FILES, ctx.log, p.stem)
        except (OSError, tomllib.TOMLDecodeError) as ex:
            ctx.log(f"files: {p.name}: {ex} (left out)")
            continue
        if e:
            out.append(e)
    out.sort(key=lambda e: (e["alpha"].lower(), e["name"].lower()))
    with _lock:
        _catalog = (key, out)
    return out


def _file(ctx, fid):
    return next((e for e in catalog(ctx) if e["id"] == fid), None)


def search(entries, text):
    t = " ".join(text.lower().split())
    if not t:
        return []
    out = []
    for e in entries:
        name = e["name"].lower()
        words = re.findall(r"[a-z0-9']+", name)
        if name.startswith(t) or e["disk_name"].lower().startswith(t) or \
                any(" ".join(words[i:]).startswith(t) for i in range(len(words))):
            out.append(e)
    return out


def sid_fits(path: Path) -> bool:
    """A PSID tune the client's player can play ($1000-$2FFF)."""
    try:
        b = path.read_bytes()
        if b[:4] != b"PSID" or len(b) < 0x76:
            return False
        version = b[5]
        data_off, load = b[6] << 8 | b[7], b[8] << 8 | b[9]
        play = b[12] << 8 | b[13]
        flags = (b[0x76] << 8 | b[0x77]) if version >= 2 and len(b) > 0x77 else 0
        data = b[data_off:]
        if load == 0:
            load, data = data[0] | data[1] << 8, data[2:]
        return play != 0 and not flags & 1 and 0x1000 <= load and load + len(data) <= 0x3000
    except (OSError, IndexError):
        return False


def preview_kind(e) -> str | None:
    """"picture", "sid", "sample" or None: what L / V can do for a file."""
    if e["kind"] == "picture":
        return "picture"
    if e["kind"] == "sid" and sid_fits(e["path"]):
        return "sid"
    pv = e.get("preview_path")
    if pv is not None and pv.suffix.lower() == ".wav":
        return "sample"
    if e["kind"] == "sample" and e["path"].suffix.lower() == ".wav":
        return "sample"
    return None


def download_bytes(e) -> bytes:
    """What goes onto the disk: the file, or a picture as a Koala file."""
    if e["kind"] == "picture":
        return xfer.koala(e["path"])
    return e["path"].read_bytes()


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    ctx.state.update(view="home", stack=[])
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"files database: {e}")
    a = ctx.arrival                              # (a review notice: straight to it)
    if isinstance(a, dict) and a.get("review") and ctx.can("files.approve"):
        ctx.state.update(view="review", pending=str(a["review"]))
    show(ctx)


def leave(ctx):
    pass


def resume(ctx):
    show(ctx)


def update(ctx):
    st = ctx.state
    job = st.get("job")
    if job and not job.get("sent"):
        return _send_job(ctx)
    if not job:
        show(ctx)


def menu(ctx):
    show(ctx)


def module(ctx, text):
    """"XF END" from a transfer module: how it went is in the job."""
    st = ctx.state
    if text.strip().upper() == "XF END" and st.get("job"):
        return _job_done(ctx)
    show(ctx)


def line(ctx, text):
    st = ctx.state
    step = st.pop("step", None)
    text = " ".join(text.split())
    if step == "search":
        if not text:
            return show(ctx)
        found = search(catalog(ctx), text)
        if len(found) == 1:
            return _open(ctx, "info", fid=found[0]["id"])
        if not found:
            return show(ctx, f"Nothing starts with {text[:20]!r}.")
        return _open(ctx, "list", title=f"Search: {text[:20]}", ids=[e["id"] for e in found])
    if step == "drive":
        n = _setting(ctx, "default_drive", 8) if not text else (int(text) if text.isdigit() else 0)
        if not 8 <= n <= 30:
            st["step"] = "drive"
            ctx.ask(f"Drive number (8-30, RETURN: {_drive(ctx)}):", 2)
            return show(ctx, "That isn't a drive number.")
        _set_drive(ctx, n)
        return _start(ctx, n)
    if step == "up_name":
        if not text:
            return show(ctx, "Not uploaded.")
        st["up"] = {"disk": disk_name(text)}
        st["step"] = "up_drive"
        ctx.ask(f"From drive (RETURN: {_drive(ctx)}):", 2)
        return show(ctx)
    if step == "up_drive":
        n = _drive(ctx) if not text else (int(text) if text.isdigit() else 0)
        if not 8 <= n <= 30:
            return show(ctx, "That isn't a drive number.")
        _set_drive(ctx, n)
        return _start_upload(ctx, n)
    if step in ("up_title", "up_cat", "up_about"):
        return _upload_details(ctx, step, text)
    show(ctx)


def cancel(ctx):
    st = ctx.state
    if st.pop("step", None) in ("up_title", "up_cat", "up_about"):
        _discard_upload(st.get("up", {}))
        st.pop("up", None)
        return show(ctx, "Upload thrown away.")
    show(ctx)


def key(ctx, key):
    st = ctx.state
    k = key.lower()
    view = st.get("view", "home")
    if st.get("job"):                            # (a transfer is under way)
        return show(ctx)
    if st.pop("web_up", None):                   # (the web client: no file after all)
        return show(ctx, "Not uploaded.")
    if st.get("confirm"):
        what = st.pop("confirm")
        if k == "y":
            return _confirmed(ctx, what)
        return show(ctx, "Left as it was.")
    if k in apps.cursor_keys(ctx):
        v = apps.cursor_key(ctx, f"cur:{view}:{st.get('title') or ''}", k)
        if v is not None:
            return _pick(ctx, v)
        return show(ctx)
    if k == "b" and st["stack"]:
        st.pop("note", None)
        return _back(ctx)
    if view == "home":
        acts = {"s": ("search",), "a": ("letters",), "c": ("cats",), "u": ("upload",),
                "r": ("reviews",)}
        if k in acts:
            return _pick(ctx, acts[k])
    if view == "info":
        return _info_key(ctx, k)
    if view == "review":
        return _review_key(ctx, k)
    if k == "s":
        return _pick(ctx, ("search",))
    show(ctx)


# ---------------------------------------------------------------------------
# Moving between the lists
# ---------------------------------------------------------------------------
def _open(ctx, view, **data):
    st = ctx.state
    st["stack"].append({k: st.get(k) for k in ("view", "title", "ids", "fid", "letter",
                                                "pending")})
    st.update(view=view, **data)
    apps.cursor_reset(ctx, f"cur:{view}:{st.get('title') or ''}")
    show(ctx)


def _back(ctx):
    st = ctx.state
    st.update(st["stack"].pop())
    show(ctx)


def _pick(ctx, v):
    kind = v[0]
    entries = catalog(ctx)
    if kind == "search":
        ctx.state["step"] = "search"
        return ctx.ask("A file's name, or its first letters:", 30)
    if kind == "letters":
        letters = sorted({e["alpha"][:1].upper() for e in entries})
        if len(letters) == 1:
            return _pick(ctx, ("letter", letters[0]))
        return _open(ctx, "letters", title="Alphabetic")
    if kind == "letter":
        pairs = sorted({e["alpha"] for e in entries if e["alpha"][:1].upper() == v[1]})
        if len(pairs) == 1:
            return _pick(ctx, ("pair", pairs[0]))
        return _open(ctx, "pairs", title=f"Alphabetic: {v[1]}", letter=v[1])
    if kind == "pair":
        found = [e for e in entries if e["alpha"] == v[1]]
        if len(found) == 1:
            return _open(ctx, "info", fid=found[0]["id"])
        return _open(ctx, "list", title=f"Alphabetic: {v[1]}", ids=[e["id"] for e in found])
    if kind == "cats":
        return _open(ctx, "cats", title="Categories")
    if kind == "cat":
        found = [e for e in entries if v[1] in e["cats"]]
        if len(found) == 1:
            return _open(ctx, "info", fid=found[0]["id"])
        return _open(ctx, "list", title=v[1], ids=[e["id"] for e in found])
    if kind == "file":
        return _open(ctx, "info", fid=v[1])
    if kind == "upload":
        return _upload_start(ctx)
    if kind == "reviews":
        if not ctx.can("files.approve"):
            return show(ctx)
        return _open(ctx, "reviews", title="Waiting")
    if kind == "pending":
        return _open(ctx, "review", pending=v[1])
    show(ctx)


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------
def show(ctx, note=None):
    st = ctx.state
    note = note or st.pop("note", None)
    view = st.get("view", "home")
    if st.get("job"):
        return _show_job(ctx, note)
    if view == "info":
        return _show_info(ctx, note)
    if view == "review":
        return _show_review(ctx, note)
    entries = catalog(ctx)
    title = st.get("title") or ""
    cur = f"cur:{view}:{title}"
    back = "B back" if st["stack"] else ""
    rw = ctx.width if ctx.is_fullscreen else ctx.width - 1

    def counted(label, n):
        right = f"{n:>3} file{'s' * (n != 1)}"[-9:]
        return f" {label[:rw - 11]}".ljust(rw - len(right)) + right

    if view == "home":
        n = len(entries)
        lines = [f"{n} file{'s' * (n != 1)}." if n else "No files yet.", ""]
        items = [(("search",), " Search (S)"), (("letters",), " Alphabetic (A)"),
                 (("cats",), " Category (C)")] if n else []
        if _setting(ctx, "uploads", True) and ctx.user:
            items.append((("upload",), " Upload a file (U)"))
        if ctx.can("files.approve"):
            waiting = len(_pending_list())
            items.append((("reviews",), f" Review uploads (R): {waiting} waiting"))
        left = _downloads_left(ctx) if ctx.user else None
        keys = [f"{apps.cursor_hint(ctx)} choose"]
        if left is not None:
            note = note or f"Downloads left today: {left}"
        return _screen(ctx, "FILES", lines, items, cur, note, keys)
    if view == "letters":
        counts = {}
        for e in entries:
            counts[e["alpha"][:1].upper()] = counts.get(e["alpha"][:1].upper(), 0) + 1
        items = [(("letter", l), counted(l, c)) for l, c in sorted(counts.items())]
        return _screen(ctx, "FILES: " + title, [], items, cur, note,
                       [f"{apps.cursor_hint(ctx)} open", "S search", back])
    if view == "pairs":
        counts = {}
        for e in entries:
            if e["alpha"][:1].upper() == st.get("letter"):
                counts[e["alpha"]] = counts.get(e["alpha"], 0) + 1
        items = [(("pair", p), counted(p, c)) for p, c in sorted(counts.items())]
        return _screen(ctx, "FILES: " + title, [], items, cur, note,
                       [f"{apps.cursor_hint(ctx)} open", "S search", back])
    if view == "cats":
        counts = {}
        for e in entries:
            for c in e["cats"]:
                counts[c] = counts.get(c, 0) + 1
        names = sorted(counts, key=lambda c: (c == "Unsorted", c.lower()))
        items = [(("cat", c), counted(c, counts[c])) for c in names]
        return _screen(ctx, "FILES: Categories", [], items, cur, note,
                       [f"{apps.cursor_hint(ctx)} open", "S search", back])
    if view == "reviews":
        items = []
        for p in _pending_list():
            right = f" {p['by'][:10]}"
            items.append((("pending", p["id"]),
                          f" {p['name'][:rw - len(right) - 1]}".ljust(rw - len(right)) + right))
        return _screen(ctx, "FILES: Waiting for review", [] if items else ["Nothing waiting."],
                       items, cur, note, [f"{apps.cursor_hint(ctx)} open", back])
    by = {e["id"]: e for e in entries}
    items = []
    for i in st.get("ids") or []:
        e = by.get(i)
        if e:
            right = f" {_size(e['size'])}"
            items.append((("file", i), f" {e['name'][:rw - len(right) - 1]}".ljust(rw - len(right))
                          + right))
    return _screen(ctx, "FILES: " + title, [] if items else ["Nothing here."], items, cur, note,
                   [f"{apps.cursor_hint(ctx)} open", "S search", back])


def _size(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{(n + 512) // 1024} KB"


def _blocks(n: int) -> int:
    return (n + 253) // 254


def _screen(ctx, head, lines, items, cur_name, note, keys):
    w, h = ctx.width, ctx.height
    keys = apps.key_lines(ctx, keys)
    out = [head[:w], ""]
    for l in lines:                              # (wrapped for the VIC-20's 22 columns)
        out += _wrap(l, w) or [""] if len(l) > w else [l]
    notes = _wrap(note or "", w)[:2] or [""]
    room = max(3, h - len(out) - len(notes) - len(keys))
    if items:
        out += apps.cursor_list(ctx, cur_name, items, room)
    out = out[:h - len(notes) - len(keys)]
    out += [""] * max(0, h - len(notes) - len(keys) - len(out)) + notes + keys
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
    e = _file(ctx, st.get("fid"))
    if e is None:
        st["view"] = "home"
        return show(ctx, note)
    w = ctx.width
    lines = [e["name"], ""]
    lines.append(f"{KIND_NAMES.get(e['kind'], 'File')}, {_size(e['size'])} "
                 f"({_blocks(e['size'])} blocks)")
    lines.append(f"Category: {', '.join(e['cats'])}")
    lines.append(f"On the disk as: {e['disk_name']}")
    if e.get("uploaded_by"):
        lines.append(f"Uploaded by {e['uploaded_by']}")
    if e.get("about"):
        lines += [""] + _wrap(e["about"], w)[:7 if w >= 30 else 5]
    pk = preview_kind(e)
    keys = []
    if e["kind"] == "d64":
        keys += ["W write to a disk", "F save as a .d64 file"]
        lines += ["", "F needs a hard drive, SD2IEC or Ultimate: a disk image is bigger "
                  "than a floppy holds."]
    else:
        keys.append("D download")
    if pk == "picture":
        keys.append("V view")
    elif pk in ("sid", "sample"):
        keys.append("L listen" + (" (a clip)" if pk == "sample" else ""))
    if ctx.can("files.delete"):
        keys.append("X delete")
    keys += ["B back" if st["stack"] else ""]
    left = _downloads_left(ctx) if ctx.user else None
    if left is not None and not note:
        note = f"Downloads left today: {left}"
    _screen(ctx, "FILES: " + e["name"], lines, [], "cur:info", note, keys)


def _info_key(ctx, k):
    st = ctx.state
    e = _file(ctx, st.get("fid"))
    if e is None:
        return show(ctx)
    pk = preview_kind(e)
    if k == "d" and e["kind"] != "d64":
        return _ask_drive(ctx, "file")
    if k == "w" and e["kind"] == "d64":
        return _ask_drive(ctx, "disk")
    if k == "f" and e["kind"] == "d64":
        return _ask_drive(ctx, "image")
    if k == "v" and pk == "picture":
        if ctx.computer != "c64":
            return show(ctx, "Pictures need a Commodore 64.")
        ctx.picture(e["path"])
        return show(ctx)
    if k == "l" and pk:
        return _listen(ctx, e, pk)
    if k == "0":                                 # (the sample player: stop)
        return show(ctx)
    if k == "x" and ctx.can("files.delete"):
        st["confirm"] = ("delete", e["id"])
        return show(ctx, f"Delete {e['name'][:20]}? (Y/N)")
    show(ctx)


def _listen(ctx, e, pk):
    if ctx.computer != "c64":
        return show(ctx, "Listening needs a Commodore 64.")
    if ctx.web and pk == "sample":               # (the browser plays it itself)
        ctx.play_sample(e["path"])
        return show(ctx, "Playing.")
    if pk == "sid":
        ctx.music(e["path"])
        return show(ctx, "Playing. Leaving the page stops it.")
    wav = e.get("preview_path") or e["path"]
    try:
        mod = modules.load_module(modules.find_shared("sampleplayer.prg")
                                  or FOLDER / "sampleplayer.prg")
        room = mod.data_size() if callable(mod.data_size) else mod.data_size
        clip = _clip(wav, room, 5000)
        bank = modules.sample_bank({"files": [clip.name], "rate": 5000}, clip.parent,
                                   getattr(ctx, "machine", "pal"), mod.data_start, room,
                                   lambda folder, name: folder / name, lambda c: 1)
    except Exception as ex:
        ctx.log(f"files: preview {wav.name}: {ex}")
        return show(ctx, "That clip can't be played.")
    ctx.music(None)                              # (the player uses the SID's volume)
    ctx.load_module("sampleplayer.prg", keep=False,
                    about="It plays the start of this file: 1 plays, 0 stops.")
    ctx.module_send(0, bank)
    show(ctx, "1 plays the clip, 0 stops it.")


def _clip(wav: Path, room: int, rate: int) -> Path:
    """The start of a WAV, as much as the sample player holds (4 bits a
    sample at rate), as a mono 16-bit WAV in the system's temp folder."""
    import tempfile
    import wave
    samples, src_rate = modules.read_wav(wav)
    seconds = max(0.5, (room - 16) * 2 / rate - 0.05)
    samples = samples[:int(seconds * src_rate)]
    out = Path(tempfile.gettempdir()) / f"sn-preview-{wav.stem[:40]}.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(src_rate)
        w.writeframes(b"".join(int(max(-1, min(1, x)) * 32767).to_bytes(2, "little", signed=True)
                               for x in samples))
    return out


def _confirmed(ctx, what):
    kind, ident = what
    if kind == "request":
        request_rights(ctx)
        return show(ctx, "Asked. You'll get a notice when they answer.")
    if kind == "reject" and ctx.can("files.approve"):
        p = next((d for d in _pending_list() if d["id"] == ident), None)
        if p:
            reject(ctx.db, p, ctx.user, ctx.log)
        ctx.state["view"], ctx.state["stack"] = "reviews", [{"view": "home"}]
        return show(ctx, "Deleted.")
    if kind == "delete" and ctx.can("files.delete"):
        e = _file(ctx, ident)
        if e:
            remove_file(e, ctx.log, ctx.user)
            ctx.state["view"] = "home"
            ctx.state["stack"] = []
            return show(ctx, "Deleted.")
    if kind == "disk":
        return _start(ctx, ident, confirmed=True)
    if kind == "replace":
        return _start(ctx, ident, replace=True)
    show(ctx)


def remove_file(e, log=print, by=""):
    """Delete a file and its .toml (and a preview of its own)."""
    toml = FILES / f"{e['id']}.toml"
    for p in (toml, e["path"]):
        try:
            p.unlink()
        except OSError:
            pass
    log(f"files: {e['name']!r} deleted by {by}")


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------
def _ask_drive(ctx, what):
    st = ctx.state
    if ctx.computer != "c64":
        return show(ctx, "Downloads need a Commodore 64 (for now).")
    if not ctx.user:
        return show(ctx, "Log in to download.")
    left = _downloads_left(ctx)
    if left == 0:
        return show(ctx, "That's all your downloads for today.")
    if ctx.web:                                  # (a browser: it saves the file)
        return _web_download(ctx)
    st["want"] = what
    st["step"] = "drive"
    ctx.ask(f"Drive number (RETURN: {_drive(ctx)}):", 2)
    show(ctx)


def _web_download(ctx):
    """The web client: the file goes to the browser, which saves it."""
    e = _file(ctx, ctx.state.get("fid"))
    if e is None:
        return show(ctx)
    try:
        data = download_bytes(e)
    except (OSError, ValueError) as ex:
        ctx.log(f"files: {e['name']}: {ex}")
        return show(ctx, "That file can't be sent.")
    ext = ".koa" if e["kind"] == "picture" else e["path"].suffix.lower()
    stem = str(e.get("disk_name") or e["path"].stem).lower()
    if stem.endswith(ext):
        stem = stem[:-len(ext)]
    name = (re.sub(r"[^a-z0-9 ._\-]", "", stem).strip() or e["path"].stem) + ext
    ctx.send_file(name, data)
    try:
        _count_download(ctx)
    except Exception as ex:
        ctx.log(f"files: counting a download: {ex}")
    ctx.log(f"files: {ctx.user} downloaded {e['name']!r} (web)")
    return show(ctx, f"Sent to your browser: {name}"[:ctx.width])


def _start(ctx, drive, confirmed=False, replace=False):
    st = ctx.state
    e = _file(ctx, st.get("fid"))
    what = st.get("want", "file")
    if e is None:
        return show(ctx)
    if what == "disk" and not confirmed:
        st["confirm"] = ("disk", drive)
        return show(ctx, f"This erases the disk in drive {drive}. Go on? (Y/N)")
    if what == "disk":
        try:
            records, dname, did = xfer.d64_records(e["path"].read_bytes())
        except (OSError, ValueError) as ex:
            ctx.log(f"files: {e['name']}: {ex}")
            return show(ctx, "That disk image can't be written.")
        name = disk_name(dname or e["disk_name"])
        fmt = f"N0:{name},{did.decode('latin-1', 'replace')[:2] or '00'}"
        t = xfer.DiskWrite(e["name"], records, log=ctx.log)
        job = bytearray(64)
        job[0], job[1] = 2, drive
        job[2:5] = bytes(BAR)
        job[5], job[6] = len(t.batches) & 255, len(t.batches) >> 8
        job[7] = 1
        f = fmt.encode("latin-1")[:31]
        job[8] = len(f)
        job[9:9 + len(f)] = f
        mod, about = "diskwrite.prg", "It writes a disk image to a disk in your drive."
        label = f"Writing {e['name']} to drive {drive}"
    else:
        data = download_bytes(e)
        dname = e["disk_name"] + (".D64" if what == "image" and not
                                  e["disk_name"].endswith(".D64") else "")
        dname = dname[:16]
        ftype = "S" if e["kind"] == "seq" else "P"
        t = xfer.Download(e["name"], data, log=ctx.log)
        chunks = max(1, (len(data) + xfer.CHUNK - 1) // xfer.CHUNK)
        job = bytearray(64)
        job[0], job[1] = 1, drive
        job[2:5] = bytes(BAR)
        job[5], job[6] = chunks & 255, chunks >> 8
        job[7:10] = xfer.p24(len(data))
        job[10] = int(replace)
        o = f"0:{dname},{ftype},W".encode("latin-1")[:24]
        sc = f"S0:{dname}".encode("latin-1")[:24]
        job[11] = len(o)
        job[12:12 + len(o)] = o
        job[36] = len(sc)
        job[37:37 + len(sc)] = sc
        mod, about = "download.prg", "It saves files from this page to your disk drive."
        label = f"Saving {dname} to drive {drive}"
    st["job"] = {"mod": mod, "data": bytes(job), "transfer": t, "label": label, "sent": False,
                 "what": what, "fid": e["id"], "drive": drive, "count": True}
    if ctx.module_name == mod:                   # (already here: the job goes now)
        return _send_job(ctx)
    ctx.load_module(mod, keep=True, about=about)
    ctx.wake()                                   # (update() sends the job once it runs)
    show(ctx)


def _send_job(ctx):
    st = ctx.state
    job = st["job"]
    if ctx.module_name != job["mod"]:
        if ctx.module_allowed is False:
            st.pop("job")
            return show(ctx, "Transfers need the module (you said N).")
        return show(ctx)                         # ("Allow?" is up: its answer wakes us)
    job["sent"] = True
    t = job["transfer"]
    t.on_end = lambda result, message: job.update(result=result, message=message)
    ctx.module_send(0, job["data"])
    ctx.start_transfer(t)
    show(ctx)


def _show_job(ctx, note):
    st = ctx.state
    job = st["job"]
    w = ctx.width
    track = "." * BAR[2]
    lines = [job["label"][:w], "", "[" + track + "]",
             "", "RUN/STOP stops." if job.get("sent") else "Getting ready..."]
    if not job.get("sent") and ctx.module_name != job["mod"]:
        lines[4] = "Loading the transfer module..."
    out = ["FILES"[:w], ""] + lines
    out += [""] * max(0, ctx.height - len(out) - 1) + [(note or "")[:w]]
    ctx.show("\n".join(out[:ctx.height]))


def _job_done(ctx):
    st = ctx.state
    job = st.pop("job")
    result, message = job.get("result", "error"), job.get("message", "")
    code = message[:2]
    what = job["what"]
    if job["mod"] == "upload.prg":
        return _upload_received(ctx, job, result, message)
    if result == "ok":
        if job.get("count"):
            try:
                _count_download(ctx)
            except Exception as ex:
                ctx.log(f"files: counting a download: {ex}")
        return show(ctx, "Written to the disk." if what == "disk" else "Saved to the disk.")
    if code == "63" and what != "disk":
        st["confirm"] = ("replace", job["drive"])
        return show(ctx, "It's on that disk already. Replace it? (Y/N)")
    if result == "stop":
        return show(ctx, "Stopped.")
    return show(ctx, f"Not saved: {_drive_text(message)}")


def _drive_text(message: str) -> str:
    """"72,DISK FULL,00,00" -> "disk full"."""
    parts = message.split(",")
    text = parts[1].strip() if len(parts) > 1 else message
    return text.lower() or "it went wrong"


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------
def _upload_start(ctx):
    st = ctx.state
    if not _setting(ctx, "uploads", True):
        return show(ctx)
    if not ctx.user:
        return show(ctx, "Log in to upload.")
    if ctx.computer != "c64":
        return show(ctx, "Uploads need a Commodore 64 (for now).")
    if not may_upload(ctx.db, ctx.user, ctx.role):
        uid = _uid(ctx)
        with ctx.db.cursor() as cur:
            cur.execute("SELECT asked FROM file_requests WHERE user_id = %s", (uid,))
            asked = cur.fetchone()
        if asked:
            return show(ctx, "Your request for upload rights is waiting.")
        st["confirm"] = ("request", None)
        return show(ctx, "Ask the moderators for upload rights? (Y/N)")
    if ctx.web:                                  # (a browser: its file picker)
        kb = _setting(ctx, "max_upload_kb", 100)
        st["web_up"] = True
        ctx.ask_file(kb * 1024)
        return show(ctx, f"RETURN: choose a file (up to {kb} KB)."[:ctx.width])
    st["step"] = "up_name"
    ctx.ask("The file's name on your disk:", 16)
    show(ctx)


def file(ctx, name, data):
    """The web client: the file picked for an upload."""
    st = ctx.state
    if not st.pop("web_up", None) or not ctx.user or not may_upload(ctx.db, ctx.user, ctx.role):
        return show(ctx)
    if data is not None and not data:
        return show(ctx, "That file is empty.")
    if data is None or len(data) > _setting(ctx, "max_upload_kb", 100) * 1024:
        return show(ctx, "That file is too big.")
    ident = f"{int(time.time())}-{ctx.user.lower()}"
    PENDING.mkdir(exist_ok=True)
    path = PENDING / f"{ident}.bin"
    path.write_bytes(data)
    stem, _, ext = str(name).rpartition(".")
    disk = disk_name(stem if stem and ext.lower() in ("prg", "seq") else name)
    st["up"] = {"disk": disk, "id": ident, "path": str(path), "size": len(data),
                "orig": str(name)}
    st["step"] = "up_title"
    ctx.ask("Its name for the list:", 30)
    show(ctx, f"Received: {_size(len(data))}.")


def request_rights(ctx):
    uid = _uid(ctx)
    with ctx.db.cursor() as cur:
        cur.execute("REPLACE INTO file_requests (user_id, asked) VALUES (%s, %s)",
                    (uid, time.strftime("%Y-%m-%d %H:%M:%S")))
    for name in approvers(ctx.db):
        notify.send(name, "files", f"{ctx.user} asks for upload rights.", sender=ctx.user,
                    key=f"files-rights:{ctx.user.lower()}", expires=14 * 86400,
                    data={"files": "rights", "user": ctx.user})
    ctx.log(f"files: {ctx.user} asked for upload rights")


def decide_rights(db, approver: str, user: str, allow: bool, log=print) -> str:
    """From the notices panel: allow or decline a request. Returns what to say."""
    acc = admin.account(db, user)
    if acc is None:
        return "That member has gone."
    _ensure(db)
    with db.cursor() as cur:
        cur.execute("DELETE FROM file_requests WHERE user_id = %s", (acc["id"],))
        if allow:
            cur.execute("REPLACE INTO file_uploaders (user_id, granted_by, granted) "
                        "VALUES (%s, %s, %s)", (acc["id"], approver,
                                                time.strftime("%Y-%m-%d %H:%M:%S")))
    for name in approvers(db):                   # (the others' copies of the request go)
        for n in notify.pending(name):
            if n.key == f"files-rights:{acc['name'].lower()}":
                notify.clear(name, id=n.id)
    notify.send(acc["name"], "files", "You can upload files now." if allow
                else "Your request for upload rights was declined.", sender=approver,
                page=PAGE if allow else None)
    log(f"files: {approver} {'allowed' if allow else 'declined'} upload rights for {user}")
    return f"{acc['name']} can upload now." if allow else "Declined."


def _start_upload(ctx, drive):
    st = ctx.state
    up = st.get("up") or {}
    name = up.get("disk") or "FILE"
    ident = f"{int(time.time())}-{(ctx.user or 'x').lower()}"
    PENDING.mkdir(exist_ok=True)
    path = PENDING / f"{ident}.bin"
    up.update(id=ident, path=str(path))
    st["up"] = up
    t = xfer.Upload(name, path, _setting(ctx, "max_upload_kb", 100) * 1024, log=ctx.log)
    job = bytearray(64)
    job[0], job[1] = 3, drive
    job[2:5] = bytes(BAR)
    job[5], job[6] = BAR[2], 0                   # (a cell per piece)
    p, s = f"0:{name},P,R".encode("latin-1")[:24], f"0:{name},S,R".encode("latin-1")[:24]
    job[7] = len(p)
    job[8:8 + len(p)] = p
    job[32] = len(s)
    job[33:33 + len(s)] = s
    st["job"] = {"mod": "upload.prg", "data": bytes(job), "transfer": t, "sent": False,
                 "label": f"Sending {name} from drive {drive}", "what": "upload",
                 "drive": drive}
    if ctx.module_name == "upload.prg":
        return _send_job(ctx)
    ctx.load_module("upload.prg", keep=True, about="It sends a file from your disk drive.")
    ctx.wake()
    show(ctx)


def _upload_received(ctx, job, result, message):
    st = ctx.state
    t = job["transfer"]
    up = st.get("up") or {}
    if result != "ok" or not t.complete or t.size == 0:
        _discard_upload(up)
        st.pop("up", None)
        if result == "stop":
            return show(ctx, "Stopped.")
        return show(ctx, f"Not sent: {_drive_text(message)}")
    up["size"] = t.size
    st["step"] = "up_title"
    ctx.ask("Its name for the list:", 30)
    show(ctx, f"Received: {_size(t.size)}.")


def _upload_details(ctx, step, text):
    st = ctx.state
    up = st.get("up") or {}
    if step == "up_title":
        up["name"] = text or up.get("disk", "File").title()
        st["step"] = "up_cat"
        cats = sorted({c for e in catalog(ctx) for c in e["cats"]})
        ctx.ask("Category:", 20)
        return show(ctx, ("Categories: " + ", ".join(cats))[:ctx.width] if cats else None)
    if step == "up_cat":
        up["category"] = text or "Unsorted"
        st["step"] = "up_about"
        ctx.ask("A line about it:", 70)
        return show(ctx)
    up["about"] = text
    _save_pending(ctx, up)
    st.pop("up", None)
    return show(ctx, "Thanks! A moderator will look at it.")


def _guess(path: Path, disk: str, orig: str = "") -> tuple[str, str]:
    """(kind, file ending) of an uploaded file (orig: its name on the web
    client's computer)."""
    data = path.read_bytes()[:4]
    d = (orig or disk).upper()
    if d.endswith(".D64") or (orig and path.stat().st_size in (174848, 175531)):
        return "d64", ".d64"
    if orig and d.endswith(".WAV") and data[:4] == b"RIFF":
        return "sample", ".wav"
    if data[:4] == b"PSID" or d.endswith(".SID"):
        return "sid", ".sid"
    if d.endswith((".KOA", ".KLA")):
        return "picture", ".koa"
    if len(data) >= 2:
        return "prg", ".prg"
    return "seq", ".seq"


def _save_pending(ctx, up):
    path = Path(up["path"])
    kind, ext = _guess(path, up.get("disk", ""), up.get("orig", ""))
    meta = {"name": up.get("name", "File"), "category": up.get("category", "Unsorted"),
            "about": up.get("about", ""), "disk_name": up.get("disk", "FILE"), "type": kind,
            "file": path.name, "uploaded_by": ctx.user, "ext": ext,
            "date": time.strftime("%Y-%m-%d %H:%M")}
    (PENDING / f"{up['id']}.toml").write_text(_toml(meta), encoding="utf-8")
    for name in approvers(ctx.db):
        notify.send(name, "files", f"{ctx.user} uploaded {meta['name']}: it needs a look.",
                    sender=ctx.user, page=PAGE, expires=14 * 86400,
                    key=f"files-review:{up['id']}", data={"review": up["id"]})
    ctx.log(f"files: {ctx.user} uploaded {meta['name']!r} ({up.get('size', 0)} bytes): waiting")


def _discard_upload(up):
    for p in (up.get("path"), str(PENDING / f"{up.get('id')}.toml") if up.get("id") else None):
        if p:
            try:
                Path(p).unlink()
            except OSError:
                pass


def _toml(d: dict) -> str:
    def q(v):
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'
    return "".join(f"{k} = {q(v)}\n" for k, v in d.items())


def _pending_list() -> list[dict]:
    out = []
    for p in sorted(PENDING.glob("*.toml")) if PENDING.is_dir() else []:
        try:
            with p.open("rb") as f:
                d = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError):
            continue
        d["id"], d["by"] = p.stem, d.get("uploaded_by", "?")
        d["path"] = PENDING / d.get("file", "")
        out.append(d)
    return out


def _show_review(ctx, note):
    st = ctx.state
    p = next((d for d in _pending_list() if d["id"] == st.get("pending")), None)
    if p is None or not ctx.can("files.approve"):
        st["view"] = "home"
        st["stack"] = []
        return show(ctx, note or "That upload has gone.")
    w = ctx.width
    size = p["path"].stat().st_size if p["path"].is_file() else 0
    lines = [p["name"], "", f"Uploaded by {p['by']}, {p.get('date', '')}",
             f"{KIND_NAMES.get(p.get('type'), 'File')}, {_size(size)}",
             f"Category: {p.get('category', '')}", f"On the disk as: {p.get('disk_name', '')}"]
    if p.get("about"):
        lines += [""] + _wrap(p["about"], w)[:6]
    keys = ["A approve", "X delete"]
    e = {"kind": p.get("type", "prg"), "path": p["path"], "preview_path": None}
    if preview_kind(e) == "picture":
        keys.append("V view")
    elif preview_kind(e) == "sid":
        keys.append("L listen")
    keys.append("B back")
    _screen(ctx, "FILES: Review", lines, [], "cur:review", note, keys)


def _review_key(ctx, k):
    st = ctx.state
    p = next((d for d in _pending_list() if d["id"] == st.get("pending")), None)
    if p is None or not ctx.can("files.approve"):
        return show(ctx)
    e = {"kind": p.get("type", "prg"), "path": p["path"], "preview_path": None}
    if k == "v" and preview_kind(e) == "picture":
        ctx.picture(p["path"])
        return show(ctx)
    if k == "l" and preview_kind(e) == "sid":
        ctx.music(p["path"])
        return show(ctx, "Playing.")
    if k == "a":
        name = approve(ctx.db, p, ctx.user, ctx.log)
        st["view"], st["stack"] = "reviews", [{"view": "home"}]
        return show(ctx, f"{name} is in the Files list now.")
    if k == "x":
        st["confirm"] = ("reject", p["id"])
        return show(ctx, "Delete this upload? (Y/N)")
    show(ctx)


def approve(db, p: dict, approver: str, log=print) -> str:
    """A waiting upload into the Files list (files/up-<id>.*)."""
    FILES.mkdir(exist_ok=True)
    stem = f"up-{p['id']}"
    data = FILES / f"{stem}{p.get('ext', '.prg')}"
    shutil.move(str(p["path"]), data)
    meta = {k: p[k] for k in ("name", "category", "about", "disk_name", "type", "uploaded_by")
            if p.get(k)}
    meta["file"] = data.name
    (FILES / f"{stem}.toml").write_text(_toml(meta), encoding="utf-8")
    try:
        (PENDING / f"{p['id']}.toml").unlink()
    except OSError:
        pass
    _clear_review(db, p["id"])
    notify.send(p["by"], "files", f"{p['name']} is in the Files list now.", sender=approver,
                page=PAGE)
    log(f"files: {approver} approved {p['name']!r} by {p['by']}")
    return p["name"]


def reject(db, p: dict, approver: str, log=print):
    for f in (p["path"], PENDING / f"{p['id']}.toml"):
        try:
            Path(f).unlink()
        except OSError:
            pass
    _clear_review(db, p["id"])
    notify.send(p["by"], "files", f"{p['name']} wasn't approved.", sender=approver)
    log(f"files: {approver} deleted the upload {p['name']!r} by {p['by']}")


def _clear_review(db, ident):
    """The other moderators' notices about this upload go."""
    for name in approvers(db):
        for n in notify.pending(name):
            if n.key == f"files-review:{ident}":
                notify.clear(name, id=n.id)
