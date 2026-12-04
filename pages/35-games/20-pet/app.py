"""Pet: a digital pet that lives on the server, and the example background app.

Adopt a cat, a dog or a blob and give it a name. It gets hungry, bored and
tired as time goes by: F feeds it, P plays with it, S puts it to sleep (or
wakes it), T gives it a pat. It never dies; neglected, it just gets grumpy
and sad, and cheers up when you come back. It's saved in the database, so
it's there every time you call; while you're away it changes slowly
(config.toml).

K keeps it running in the background (ctx.keep_running): while you're on
other pages, tick() below looks after the numbers and sends you a notice
when it needs you, with "go there" back to this page. That stops when you
log out or hang up (or from the notices panel).

The C64 sees it as a double-size multicolour sprite; the VIC-20 as PETSCII
block art (simplenet_text.petscii), both drawn below.
"""
import math
import threading
import time
from datetime import datetime
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_notify as notify
import simplenet_text as text

FOLDER = Path(__file__).parent
PAGE = admin.page_key(FOLDER)
TICK = 60                        # seconds between background ticks

TABLE = """CREATE TABLE IF NOT EXISTS pets (
    user_id  INT PRIMARY KEY,
    name     VARCHAR(16) NOT NULL,
    kind     VARCHAR(8) NOT NULL,
    food     FLOAT NOT NULL DEFAULT 80,
    fun      FLOAT NOT NULL DEFAULT 80,
    energy   FLOAT NOT NULL DEFAULT 80,
    asleep   TINYINT NOT NULL DEFAULT 0,
    born     VARCHAR(19) NOT NULL DEFAULT '',
    updated  DOUBLE NOT NULL DEFAULT 0,
    warned   VARCHAR(32) NOT NULL DEFAULT ''
)"""
STATS = ("food", "fun", "energy")
KINDS = {"cat": "orange", "dog": "brown", "blob": "light_green"}
MOODS = ("sit", "blink", "happy", "sad", "sleep", "eat")
SLOT = {m: f"p{i}" for i, m in enumerate(MOODS)}   # sprite shape slots (7 per game)
LOW, OK = 25, 50                 # a stat under LOW: a notice (once, until it's back over OK)
WORDS = {"food": "hungry", "fun": "bored", "energy": "tired"}

_lock = threading.Lock()
_ready = False
_viewers = set()                 # contexts on the page (the idle animation wakes them)
_ticker = None
_stop = threading.Event()        # retire(): this version's idle thread stops


# ---------------------------------------------------------------------------
# The pictures. C64: 12x21 multicolour sprites ('1' black, '3' white, '2' the
# pet's colour); the face rows (F) come from each mood.
# ---------------------------------------------------------------------------
CAT_BODY = [
    "............",
    ".1........1.",
    ".21......12.",
    ".221....122.",
    ".2221111222.",
    "122222222221",
    "122222222221",
    "1FFFFFFFFFF1",   # 7-10: face rows (F = from the mood)
    "1FFFFFFFFFF1",
    "1FFFFFFFFFF1",
    ".FFFFFFFFFF.",
    "..12222221..",
    ".1222222221.",
    "122223322221",
    "122233332221",
    "122233332221",
    "122233332221",
    "122223322221",
    "122212212221",
    "1221.11.1221",
    ".11......11.",
]
CAT_FACES = {
    "sit":   ["2312222132", "2112222112", "2222112222", "1222332221"],
    "blink": ["2222222222", "2112222112", "2222112222", "1222332221"],
    "happy": ["2212222122", "2121221212", "2222112222", "1223113221"],
    "sad":   ["2222222222", "2112222112", "2222112222", "1221331221"],
    "sleep": ["2222222222", "2111221112", "2222112222", "1222332221"],
    "eat":   ["2312222132", "2112222112", "2222112222", "1223113221"],
}
DOG_BODY = [
    "............",
    "...111111...",
    "..12222221..",
    ".1122222211.",
    "111222222111",
    "11FFFFFFFF11",
    "11FFFFFFFF11",
    "11FFFFFFFF11",
    ".1FFFFFFFF1.",
    "..FFFFFFFF..",
    "..12222221..",
    "...122221...",
    "..12222221..",
    ".1222332221.",
    ".1223333221.",
    ".1223333221.",
    ".1222332221.",
    ".1222222221.",
    ".1221221221.",
    ".1221.11221.",
    "..11....11..",
]
DOG_FACES = {
    "sit":   ["23122132", "21122112", "22233222", "22311322", "12233221"],
    "blink": ["22222222", "21122112", "22233222", "22311322", "12233221"],
    "happy": ["21222212", "12122121", "22233222", "22311322", "12311321"],
    "sad":   ["22222222", "21122112", "22233222", "22311322", "12133121"],
    "sleep": ["22222222", "21112112", "22233222", "22311322", "12233221"],
    "eat":   ["23122132", "21122112", "22233222", "22311322", "12311321"],
}
BLOB_BODY = [
    "............",
    "............",
    "............",
    "............",
    ".....11.....",
    "....1221....",
    "...122221...",
    "..12222221..",
    ".1222222221.",
    ".1FFFFFFFF1.",
    "1FFFFFFFFFF1",
    "1FFFFFFFFFF1",
    "1FFFFFFFFFF1",
    "1FFFFFFFFFF1",
    "122222222221",
    "122222222221",
    "122222222221",
    ".1222222221.",
    "..11111111..",
    "............",
    "............",
]
BLOB_FACES = {
    "sit":   ["22222222", "2233223322", "2231223122", "2122222212", "2211111122"],
    "blink": ["22222222", "2222222222", "2211221122", "2122222212", "2211111122"],
    "happy": ["22222222", "2212222122", "2121221212", "2211111122", "2221111222"],
    "sad":   ["22222222", "2211221122", "2231223122", "2221111222", "2122222212"],
    "sleep": ["22222222", "2222222222", "2111221112", "2222222222", "2222112222"],
    "eat":   ["22222222", "2233223322", "2231223122", "2221111222", "2221111222"],
}


def _frames(body, faces):
    out = {}
    for mood, face in faces.items():
        rows, fi = [], 0
        for r in body:
            if "F" in r:
                a, b = r.index("F"), r.rindex("F") + 1
                f = face[fi] if fi < len(face) else ""
                fi += 1
                r = r[:a] + (f if len(f) == b - a else f.center(b - a, "2")[:b - a]) + r[b:]
            rows.append(r)
        out[mood] = rows
    return out


SPRITES = {"cat": _frames(CAT_BODY, CAT_FACES), "dog": _frames(DOG_BODY, DOG_FACES),
           "blob": _frames(BLOB_BODY, BLOB_FACES)}
BALL = ["..XXXX.................."[:24], ".XXXXXX.................", "XXXXXXXX................",
        "XXXXXXXX................", "XXXXXXXX................", "XXXXXXXX................",
        ".XXXXXX.................", "..XXXX.................."] + ["." * 24] * 13

# VIC-20: PETSCII. E = the eyes, M = the mouth (reversed letters on the body)
VIC_ART = {
    "cat":  ["▐▖    ▗▌", "▐█▄▄▄▄█▌", "▐E████E▌", "▐██MM██▌", " ▀████▀ ", " ▐████▌ ", " ▐█▌▐█▌ "],
    "dog":  [" ▗████▖ ", "▟█E██E█▙", "▛██▀▀██▜", " ▀█MM█▀ ", " ▐████▌ ", " ▐█▌▐█▌ ", "        "],
    "blob": ["        ", "  ▗██▖  ", " ▗████▖ ", "▐█E██E█▌", "▐██MM██▌", "▐██████▌", " ▀▀▀▀▀▀ "],
}
VIC_FACE = {"sit": ("o", "w"), "blink": ("-", "w"), "happy": ("n", "u"), "sad": ("o", "n"),
            "sleep": ("-", "-"), "eat": ("o", "O")}


def vic_art(kind: str, mood: str) -> list[str]:
    eye, mouth = VIC_FACE.get(mood, VIC_FACE["sit"])
    out = []
    for i, row in enumerate(VIC_ART.get(kind, VIC_ART["cat"])):
        line = "".join(text.raw(text.screen_code(eye) | 0x80) if ch == "E" else
                       text.raw(text.screen_code(mouth) | 0x80) if ch == "M" else
                       text.petscii(ch) for ch in row)
        if mood == "sleep" and i < 2:
            line += text.petscii(" " * (2 - i)) + ("z" if i == 0 else "Z")
        out.append(line)
    return out


# ---------------------------------------------------------------------------
# The pet's numbers
# ---------------------------------------------------------------------------
def _setting(cfg, name, default):
    try:
        return float(cfg.get(name, default))
    except (TypeError, ValueError):
        return default


def _ensure(db):
    global _ready
    if not _ready:
        with _lock, db.cursor() as cur:
            cur.execute(TABLE)
            _ready = True


def load(db, user) -> dict | None:
    acc = admin.account(db, user) if user else None
    if acc is None:
        return None
    _ensure(db)
    with db.cursor() as cur:
        cur.execute("SELECT name, kind, food, fun, energy, asleep, born, updated, warned "
                    "FROM pets WHERE user_id = %s", (acc["id"],))
        row = cur.fetchone()
    if not row:
        return {"user_id": acc["id"], "none": True}
    keys = ("name", "kind", "food", "fun", "energy", "asleep", "born", "updated", "warned")
    p = dict(zip(keys, row))
    p.update(user_id=acc["id"], asleep=bool(p["asleep"]),
             warned=set(filter(None, str(p["warned"]).split(","))))
    return p


def save(db, p):
    with db.cursor() as cur:
        cur.execute("REPLACE INTO pets (user_id, name, kind, food, fun, energy, asleep, born, "
                    "updated, warned) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (p["user_id"], p["name"], p["kind"], p["food"], p["fun"], p["energy"],
                     int(p["asleep"]), p["born"], p["updated"], ",".join(sorted(p["warned"]))))


def decay(p, cfg, now=None):
    """Bring the numbers up to now. Gaps over ten minutes count as time away
    (the member wasn't here): everything slows down to the `away` share."""
    now = now or time.time()
    gap = now - (p["updated"] or now)
    p["updated"] = now
    if gap <= 0:
        return
    hours = gap / 3600
    away = gap > 600
    share = _setting(cfg, "away", 0.05) if away else 1.0
    food = _setting(cfg, "food_per_hour", 30) * hours * share
    fun = _setting(cfg, "fun_per_hour", 24) * hours * share
    if p["asleep"]:
        p["food"] -= food / 2
        p["energy"] += _setting(cfg, "sleep_per_hour", 90) * hours
    else:
        p["food"] -= food
        p["fun"] -= fun
        p["energy"] += 4 * hours if away else -_setting(cfg, "energy_per_hour", 18) * hours
    for s in STATS:
        p[s] = max(0.0, min(100.0, p[s]))
    if p["asleep"] and p["energy"] >= 100:
        p["asleep"] = False                          # (it wakes up by itself)


def mood(p) -> str:
    if p["asleep"]:
        return "sleep"
    low = min(p[s] for s in STATS)
    if low < LOW:
        return "sad"
    if sum(p[s] for s in STATS) / 3 >= 70:
        return "happy"
    return "sit"


def feeling(p) -> str:
    """A sentence about how it is."""
    n = p["name"]
    if p["asleep"]:
        return f"{n} is fast asleep."
    wants = [WORDS[s] for s in STATS if p[s] < LOW]
    if wants:
        return f"{n} is grumpy: {' and '.join(wants)}."
    m = mood(p)
    if m == "happy":
        return f"{n} is happy to see you!"
    meh = [WORDS[s] for s in STATS if p[s] < OK]
    return f"{n} is a bit {' and '.join(meh)}." if meh else f"{n} is doing fine."


def age(p) -> str:
    try:
        days = (datetime.now() - datetime.fromisoformat(p["born"])).days
    except ValueError:
        days = 0
    return "born today" if days == 0 else f"{days} day{'s' * (days != 1)} old"


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def enter(ctx):
    ctx.state.clear()
    ctx.state["drawn"] = False
    try:
        _ensure(ctx.db)
    except Exception as e:
        ctx.log(f"pets table: {e}")
    with _lock:
        _viewers.add(ctx)
    _start_ticker()
    show(ctx)


def leave(ctx):
    with _lock:
        _viewers.discard(ctx)
    p = ctx.state.get("pet")
    if p and not p.get("none"):
        try:
            decay(p, ctx.config)
            save(ctx.db, p)
        except Exception as e:
            ctx.log(f"saving the pet: {e}")


def update(ctx):
    show(ctx, idle=ctx.state.pop("idle", False))


def key(ctx, k):
    st = ctx.state
    k = k.lower()
    if k == "v" and ctx.game is not None and not ctx.is_fullscreen:
        ctx.fullscreen(True)                         # back to the room
        st["drawn"] = st["adopt_drawn"] = False
        return show(ctx)
    p = _pet(ctx)
    if p is None:
        return show(ctx)
    if p.get("none"):                                # adopting
        kind = {"c": "cat", "d": "dog", "b": "blob"}.get(k)
        if kind:
            st["kind"] = kind
            st["step"] = "name"
            ctx.ask(f"A name for your {kind}:", 12)
        return show(ctx)
    note, anim = None, None
    if k == "f":
        if p["asleep"]:
            note = f"{p['name']} is asleep."
        elif p["food"] > 90:
            p["fun"] = max(0, p["fun"] - 3)
            note = f"{p['name']} isn't hungry."
        else:
            p["food"] = min(100, p["food"] + 35)
            note, anim = f"Yum! {p['name']} ate it all.", "eat"
    elif k == "p":
        if p["asleep"]:
            note = f"{p['name']} is asleep."
        elif p["energy"] < 15:
            note = f"{p['name']} is too tired to play."
        else:
            p["fun"] = min(100, p["fun"] + 30)
            p["energy"] = max(0, p["energy"] - 12)
            p["food"] = max(0, p["food"] - 6)
            note, anim = f"{p['name']} chases the ball!", "play"
    elif k == "s":
        p["asleep"] = not p["asleep"]
        note = f"Night night, {p['name']}." if p["asleep"] else f"{p['name']} wakes up."
    elif k == "t":
        if p["asleep"]:
            note = f"{p['name']} purrs in its sleep." if p["kind"] == "cat" else \
                f"{p['name']} smiles in its sleep."
        elif time.monotonic() - st.get("patted", 0) > 8:
            st["patted"] = time.monotonic()
            p["fun"] = min(100, p["fun"] + 6)
            note, anim = f"{p['name']} loves that.", "pat"
        else:
            note = f"{p['name']} has had enough pats for now."
    elif k == "r":
        st["step"] = "rename"
        ctx.ask(f"A new name for {p['name']}:", 12)
    elif k == "k":
        if ctx.kept_running:
            ctx.keep_running(False)
            note = "It stops when you leave this page now."
        else:
            problem = ctx.keep_running(True)
            note = problem or f"{p['name']} will send a notice when it needs you."
    for s in STATS:                                  # (out of trouble: it can warn again)
        if p[s] > OK:
            p["warned"].discard(s)
    try:
        save(ctx.db, p)
    except Exception as e:
        ctx.log(f"saving the pet: {e}")
    show(ctx, note, anim=anim)


def line(ctx, typed):
    st = ctx.state
    step = st.pop("step", None)
    name = " ".join(typed.split())[:12]
    p = _pet(ctx)
    if p is None or not name:
        return show(ctx)
    if step == "name" and p.get("none"):
        p = {"user_id": p["user_id"], "name": name, "kind": st.pop("kind", "cat"), "food": 80.0,
             "fun": 80.0, "energy": 80.0, "asleep": False, "warned": set(),
             "born": datetime.now().isoformat(" ", "seconds"), "updated": time.time()}
        save(ctx.db, p)
        st["pet"] = p
        st["drawn"] = False
        ctx.log(f"{ctx.user} adopted {name} the {p['kind']}")
        return show(ctx, f"Say hello to {name}!", anim="pat")
    if step == "rename" and not p.get("none"):
        p["name"] = name
        save(ctx.db, p)
        return show(ctx, f"Now it's {name}.")
    show(ctx)


def cancel(ctx):
    ctx.state.pop("step", None)
    show(ctx)


def menu(ctx):
    """<- pressed: the menu is back, so the room goes (its sprites too) and
    the pet shows as text in the box; V brings the room back."""
    if ctx.game is not None:
        ctx.game.clear("white")
        ctx.game.sprite_colors("black", "white")     # (turns every sprite off)
    ctx.state["drawn"] = ctx.state["adopt_drawn"] = False
    show(ctx)


def _pet(ctx):
    """This visitor's pet (brought up to now), {"none": True} if they have
    none yet, or None for a guest."""
    if not ctx.user:
        return None
    p = ctx.state.get("pet")
    if p is None:
        try:
            p = load(ctx.db, ctx.user)
        except Exception as e:
            ctx.log(f"loading the pet: {e}")
            return None
        ctx.state["pet"] = p
    if p and not p.get("none"):
        decay(p, ctx.config)
    return p


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------
PET_X, PET_Y = 200, 62               # the C64 sprite (double size: 48x42), on the floor
FLOOR = 13                           # floor rows 13-14


def _bar(v: float, cells: int) -> str:
    half = round(v / 100 * cells * 2)
    return "█" * (half // 2) + "▌" * (half % 2) + "." * (cells - half // 2 - half % 2)


def _bar_codes(v: float, cells: int) -> bytes:
    half = round(v / 100 * cells * 2)
    return bytes([0xA0] * (half // 2) + [0x61] * (half % 2) +
                 [0x2E] * (cells - half // 2 - half % 2))


def _level_color(v):
    return "light_green" if v >= OK else "yellow" if v >= LOW else "light_red"


def show(ctx, note=None, anim=None, idle=False):
    st = ctx.state
    if not ctx.user:
        return ctx.show("PET\n\nLog in to adopt a pet. It lives here, and waits for you "
                        "between calls.")
    p = _pet(ctx)
    if p is None:
        return ctx.show("PET\n\nSorry, the pets can't be reached just now.")
    if p.get("none"):
        return _show_adopt(ctx, note)
    if ctx.computer == "vic20" or ctx.game is None:
        return _show_vic(ctx, p, note)
    if not ctx.is_fullscreen:                        # (menu mode: no room, the pet as text)
        return _show_text(ctx, p, note)
    _draw_c64(ctx, p, anim, idle)
    keep = "on" if ctx.kept_running else "off"
    lines = [feeling(p), "", "F feed   P play   S " + ("wake" if p["asleep"] else "sleep")
             + "   T pat", f"R rename   K keep running: {keep}"]
    if not ctx.kept_running and not note:
        note = "K: it can send you notices on other pages."
    lines += ["", note or ""]
    ctx.show("\n".join(lines))


def _show_adopt(ctx, note):
    g = ctx.game
    if g is not None and ctx.computer != "vic20" and ctx.is_fullscreen:
        if not ctx.state.get("adopt_drawn"):
            ctx.state["adopt_drawn"] = True
            g.clear("white")
            g.sprite_colors("black", "white")
            for i, kind in enumerate(KINDS):
                g.shape(f"p{i}", SPRITES[kind]["sit"], multicolor=True)
                g.sprite(i, f"p{i}", 40 + i * 104, 40, KINDS[kind], multicolor=True,
                         wide=True, tall=True)
                g.text(5 + i * 13, 12, ["C cat", "D dog", "B blob"][i], "white")
        ctx.show("Adopt a pet! Which one?\n\nC  the cat\nD  the dog\nB  the blob\n\n"
                 + (note or "It lives here, and waits for you between calls."))
        return
    ctx.show("ADOPT A PET\n\nC  a cat\nD  a dog\nB  a blob\n\n"
             + (note or "It waits for you between calls."))


def _draw_c64(ctx, p, anim, idle):
    st, g = ctx.state, ctx.game
    m = mood(p)
    color = KINDS.get(p["kind"], "white")
    if not st.get("drawn") or st.get("shapes") != p["kind"]:
        st["drawn"], st["adopt_drawn"] = True, False
        g.clear("white")
        g.sprite_colors("black", "white")
        if st.get("shapes") != p["kind"]:
            for mo in MOODS:
                g.shape(SLOT[mo], SPRITES[p["kind"]][mo], multicolor=True)
            g.shape("ball", BALL)
            st["shapes"] = p["kind"]
        g.put_codes(0, FLOOR, bytes([0xA0] * 40), "brown")
        g.put_codes(0, FLOOR + 1, bytes([0xA0] * 40), "brown")
        for i, s in enumerate(("FOOD", "FUN", "ENERGY")):
            g.text(1, 2 + i * 3, s, "white")
        st["shown_mood"] = None
    g.text(1, 0, f"{p['name']} the {p['kind']}".ljust(26)[:26], "yellow")
    g.text(27, 0, age(p).rjust(12)[:12], "light_grey")
    for i, s in enumerate(STATS):
        g.put_codes(1, 3 + i * 3, _bar_codes(p[s], 14), _level_color(p[s]))
    g.text(PET_X // 8 + 6, PET_Y // 8 - 1, "z" if p["asleep"] else " ", "white")
    g.text(PET_X // 8 + 7, PET_Y // 8 - 2, "Z" if p["asleep"] else " ", "white")

    def pet(shape):
        g.sprite(0, SLOT[shape], PET_X, PET_Y, color, multicolor=True, wide=True, tall=True)
    if anim == "eat":
        g.text(PET_X // 8 - 3, FLOOR - 1, "(_)", "white")
        for _ in range(3):
            pet("eat"); g.wait(10); pet("sit"); g.wait(10)
        g.text(PET_X // 8 - 3, FLOOR - 1, "   ", "white")
        pet(mood(p))
    elif anim == "play":
        g.sprite(1, "ball", PET_X - 90, PET_Y + 20, "white")
        pet("happy")
        g.move(1, PET_X - 10, PET_Y - 10, frames=14); g.wait(14)
        g.move(1, PET_X - 60, PET_Y + 26, frames=14); g.move(0, PET_X, PET_Y - 12, frames=7)
        g.wait(7); g.move(0, PET_X, PET_Y, frames=7); g.wait(8)
        g.hide(1)
        pet(mood(p))
    elif anim == "pat":
        pet("happy")
        g.move(0, PET_X, PET_Y - 8, frames=6); g.wait(6)
        g.move(0, PET_X, PET_Y, frames=6); g.wait(20)
        pet(mood(p))
    elif idle and m in ("sit", "happy", "sad"):
        pet("blink"); g.wait(6); pet(m)
    elif st.get("shown_mood") != m or 0 not in g.sprites:
        pet(m)
    st["shown_mood"] = m


def _show_text(ctx, p, note):
    """The C64 in menu mode: the PETSCII pet with its bars beside it."""
    w = ctx.width
    right = w - 11
    side = ["", f"{'Food':<7}{_bar(p['food'], right - 7)}", f"{'Fun':<7}{_bar(p['fun'], right - 7)}",
            f"{'Energy':<7}{_bar(p['energy'], right - 7)}", "", "", ""]
    lines = [f"{p['name']} the {p['kind']}, {age(p)}"[:w]]
    for art, extra in zip(vic_art(p["kind"], mood(p)), side):
        art = art + text.petscii(" " * max(0, 11 - text.length(art)))
        lines.append(art + text.petscii(extra))
    lines += [feeling(p), "F feed  P play  S " + ("wake" if p["asleep"] else "sleep")
              + "  T pat", f"R rename  K keep: {'on' if ctx.kept_running else 'off'}  V the room"]
    if note:
        lines.append(note)
    ctx.show("\n".join(lines))


def _show_vic(ctx, p, note):
    w = ctx.width
    pad = text.petscii(" " * max(0, (w - 10) // 2))
    lines = [f"{p['name']} the {p['kind']}"[:w], ""]
    lines += [pad + row for row in vic_art(p["kind"], mood(p))]
    lines.append("")
    for s, label in zip(STATS, ("Food  ", "Fun   ", "Energy")):
        lines.append(text.petscii(f"{label}{_bar(p[s], w - 7)}"))
    lines += ["", feeling(p), "",
              "F feed  P play", "S " + ("wake" if p["asleep"] else "sleep") + "  T pat",
              f"R rename  K keep:{'on' if ctx.kept_running else 'off'}"]
    if note:
        lines += ["", note]
    ctx.show("\n".join(lines))


# ---------------------------------------------------------------------------
# The idle animation: every few seconds each visitor on the page gets a wake,
# and update() lets the pet blink (and the numbers move).
# ---------------------------------------------------------------------------
def _start_ticker():
    global _ticker
    with _lock:
        if _ticker is not None:
            return
        _ticker = threading.Thread(target=_idle_loop, daemon=True, name="pet idle")
    _ticker.start()


def _idle_loop():
    while not _stop.is_set():
        time.sleep(6)
        with _lock:
            viewers = list(_viewers)
        for v in viewers:
            if not v.typing:
                v.state["idle"] = True
                v.wake()


# ---------------------------------------------------------------------------
# The reload hook: app.py edited while the server runs. The visitors on the
# page keep their idle animation (the pets themselves are in the database,
# so they never go anywhere; pets kept running move over by themselves).
# ---------------------------------------------------------------------------
def retire():
    _stop.set()


def reload(old):
    global _lock, _viewers, _ready
    _lock, _viewers, _ready = old._lock, old._viewers, old._ready
    if _viewers:
        _start_ticker()


# ---------------------------------------------------------------------------
# In the background (ctx.keep_running): keeps the numbers, sends notices
# ---------------------------------------------------------------------------
def tick(bg):
    p = load(bg.db, bg.user)
    if not p or p.get("none"):
        return
    decay(p, bg.config)
    for s in STATS:
        if p[s] > OK:
            p["warned"].discard(s)
    if not bg.here:                                  # (on its page they can see it)
        gap = _setting(bg.config, "notice_gap_minutes", 10) * 60
        if time.monotonic() - bg.state.get("last", -1e9) >= gap:
            for s in STATS:
                if p[s] < LOW and s not in p["warned"] and not (s == "energy" and p["asleep"]):
                    notify.send(bg.user, "pet", f"{p['name']} is {WORDS[s]}!", page=bg.page,
                                key=f"pet-{s}", expires=3600)
                    p["warned"].add(s)
                    bg.state["last"] = time.monotonic()
                    break
    save(bg.db, p)
