"""Blackjack: tables for up to three players against the dealer, with chat.

The welcome screen shows this week's and last week's top 5 winners, your
tokens, and the tables: join a public table with a free seat, watch a full
one, or start your own (public, or invite-only: invites go out as notices,
and "go there" seats you at the table).

At the table (full screen: the dealer at the top, three seats at the bottom)
    betting (15 s):  CRSR up/down or + / - changes your bet by 5,
                     A all in, D locks it in (the timer locks it for you)
    your turn (20 s): H hit, S stand, D double down (the timer stands)
    any time:        C chat on/off, T talk, I invite someone, L leave,
                     <- the menu (F back to the table)

Everyone starts with 100 tokens. Run out and you get 100 more after 4 hours.
Sunday at midnight (server time) a new week starts: the week's top 5 become
last week's winners and everyone goes back to 100. Blackjack pays 3:2
(rounded down), the dealer stands on 17. Tokens, winnings and the winners
are kept in MariaDB; tables live in the server's memory.

The table's chat is a game room of the chat engine (simplenet_chat.py): the
player who opened the table moderates it, and so do staff with chat.mod.
Kicking someone from the chat also takes them off the table.
Settings are in config.toml.
"""
import random
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import simplenet_admin as admin
import simplenet_apps as apps
import simplenet_chat as chat
import simplenet_notify as notify
import simplenet_social as social

PAGE = admin.page_key(Path(__file__).parent)
WAKE_ON_NOTICE = True        # (a notice: the message box mentions it)
NOTICE_BADGE = True

RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
SUITS = ["H", "D", "C", "S"]
DECK_X, DECK_Y = 35, 1                   # where the deck sits (characters)
DEALER_X, DEALER_Y = 2, 2                # dealer's cards (rows 2-5), label on row 1
SEAT_X = (1, 14, 27)                     # each seat is 12 columns wide
SEAT_Y = 8                               # seats' cards (rows 8-11), labels on rows 12-15
TABLE_BOX = (0, 17, 40, 8)               # the message box under the table
LOBBY_BOX = (0, 0, 40, 25)
BUDGET = 860                             # stop drawing at this much script (1 KB max)

# 3x5 rank glyphs ('3' = ink); "1" and "0" make up "10"
GLYPHS = {
    "A": [".3.", "3.3", "333", "3.3", "3.3"], "2": ["33.", "..3", ".3.", "3..", "333"],
    "3": ["33.", "..3", ".3.", "..3", "33."], "4": ["3.3", "3.3", "333", "..3", "..3"],
    "5": ["333", "3..", "33.", "..3", "33."], "6": [".33", "3..", "333", "3.3", "333"],
    "7": ["333", "..3", ".3.", ".3.", ".3."], "8": ["333", "3.3", "333", "3.3", "333"],
    "9": ["333", "3.3", "333", "..3", "33."], "J": ["..3", "..3", "..3", "3.3", ".3."],
    "Q": [".3.", "3.3", "3.3", "3.3", ".33"], "K": ["3.3", "3.3", "33.", "3.3", "3.3"],
    "1": [".3.", "33.", ".3.", ".3.", "333"], "0": [".3.", "3.3", "3.3", "3.3", ".3."],
}
SUIT_ART = {
    "H": ["11111111", "11111111", "13311331", "33333333", "33333333", "33333333",
          "33333333", "13333331", "13333331", "11333311", "11333311", "11133111",
          "11133111", "11111111", "11111111", "11111111"],
    "D": ["11111111", "11133111", "11133111", "11333311", "11333311", "13333331",
          "13333331", "33333333", "13333331", "13333331", "11333311", "11333311",
          "11133111", "11133111", "11111111", "11111111"],
    "S": ["11133111", "11133111", "11333311", "11333311", "13333331", "13333331",
          "33333333", "33333333", "33333333", "13311331", "11133111", "11333311",
          "11111111", "11111111", "11111111", "11111111"],
    "C": ["11133111", "11333311", "11333311", "11133111", "13311331", "33333333",
          "33333333", "13311331", "11133111", "11133111", "11333311", "11111111",
          "11111111", "11111111", "11111111", "11111111"],
}
CARD_SPRITE = ["XXXXXXXXXXXXXXXXXXXXXXXX"] * 21
BACK_SPRITE = [("X.X.X.X.X.X.X.X.X.X.X.X." if r % 2 else ".X.X.X.X.X.X.X.X.X.X.X.X")
               if 0 < r < 20 else "........................" for r in range(21)]

TABLES_SQL = [
    """CREATE TABLE IF NOT EXISTS blackjack_players (
        user_id     INT PRIMARY KEY,
        name        VARCHAR(16) NOT NULL,
        balance     INT NOT NULL,
        won         INT NOT NULL DEFAULT 0,
        bankrupt_at DATETIME NULL
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS blackjack_winners (
        week  VARCHAR(10) NOT NULL,
        place INT NOT NULL,
        name  VARCHAR(16) NOT NULL,
        won   INT NOT NULL,
        PRIMARY KEY (week, place)
    ) CHARACTER SET utf8mb4""",
    """CREATE TABLE IF NOT EXISTS blackjack_meta (
        name  VARCHAR(20) PRIMARY KEY,
        value VARCHAR(40) NOT NULL
    ) CHARACTER SET utf8mb4""",
]

_lock = threading.RLock()        # every table and every database use goes under this
_db = apps.Database()            # the game's own connection (the timer thread uses it too)
_tables = {}                     # id -> Table
_next_id = 1
_ticker = None
_stop = threading.Event()        # retire(): this version's timer thread stops
_ready = False
SETTINGS = {"start_tokens": 100, "refill_hours": 4.0, "bet_seconds": 15, "turn_seconds": 20,
            "min_bet": 5, "bet_step": 5, "decks": 6, "max_tables": 10, "pause_seconds": 6}


def _cfg(ctx):
    for k, v in SETTINGS.items():
        SETTINGS[k] = type(v)(ctx.config.get(k, v))


# ---------------------------------------------------------------------------
# Tokens, the week, the winners (MariaDB)
# ---------------------------------------------------------------------------
def _conn():
    global _ready
    db = _db.get()
    if not _ready:
        with db.cursor() as cur:
            for sql in TABLES_SQL:
                cur.execute(sql)
        _ready = True
    return db


def _week_of(d: date) -> str:
    """The Sunday a week starts on."""
    return (d - timedelta(days=(d.weekday() + 1) % 7)).isoformat()


def week_check() -> bool:
    """A new week since the scores were kept: last week's top 5 are stored,
    everyone goes back to the starting tokens. True if that just happened."""
    now_week = _week_of(date.today())
    db = _conn()
    with db.cursor() as cur:
        cur.execute("SELECT value FROM blackjack_meta WHERE name = 'week'")
        row = cur.fetchone()
        if row and row[0] == now_week:
            return False
        if row:
            cur.execute("SELECT name, won FROM blackjack_players WHERE won > 0 "
                        "ORDER BY won DESC, name LIMIT 5")
            for place, (name, won) in enumerate(cur.fetchall(), 1):
                cur.execute("REPLACE INTO blackjack_winners (week, place, name, won) "
                            "VALUES (%s, %s, %s, %s)", (row[0], place, name, won))
            cur.execute("UPDATE blackjack_players SET balance = %s, won = 0, bankrupt_at = NULL",
                        (SETTINGS["start_tokens"],))
        cur.execute("REPLACE INTO blackjack_meta (name, value) VALUES ('week', %s)", (now_week,))
    for t in _tables.values():                       # (balances shown at the tables)
        for s in t.seats:
            if s:
                s.balance = balance_of(s.uid, s.name)
        t.event = "A new week has started! Everyone is back to 100."
    return bool(row)


def balance_of(uid: int, name: str) -> int:
    """This account's tokens (a new player starts with 100; an empty purse
    is refilled once refill_hours have passed)."""
    db = _conn()
    with db.cursor() as cur:
        cur.execute("SELECT balance, bankrupt_at FROM blackjack_players WHERE user_id = %s",
                    (uid,))
        row = cur.fetchone()
        if row is None:
            cur.execute("INSERT INTO blackjack_players (user_id, name, balance) "
                        "VALUES (%s, %s, %s)", (uid, name, SETTINGS["start_tokens"]))
            return SETTINGS["start_tokens"]
        bal, broke = row
        if bal <= 0 and broke and datetime.now() - broke >= timedelta(
                hours=SETTINGS["refill_hours"]):
            cur.execute("UPDATE blackjack_players SET balance = %s, bankrupt_at = NULL "
                        "WHERE user_id = %s", (SETTINGS["start_tokens"], uid))
            return SETTINGS["start_tokens"]
        return bal


def refill_wait(uid: int) -> str:
    with _conn().cursor() as cur:
        cur.execute("SELECT bankrupt_at FROM blackjack_players WHERE user_id = %s", (uid,))
        row = cur.fetchone()
    if not row or not row[0]:
        return ""
    left = row[0] + timedelta(hours=SETTINGS["refill_hours"]) - datetime.now()
    mins = max(1, int(left.total_seconds() // 60))
    return f"{mins // 60}h {mins % 60}m"


def _pay(uid: int, change: int, won: int = 0):
    """Add change to a balance (negative: a bet), and won to the week's winnings."""
    with _conn().cursor() as cur:
        cur.execute("UPDATE blackjack_players SET balance = balance + %s, won = won + %s "
                    "WHERE user_id = %s", (change, won, uid))
        cur.execute("UPDATE blackjack_players SET bankrupt_at = NOW() WHERE user_id = %s "
                    "AND balance <= 0 AND bankrupt_at IS NULL", (uid,))
        cur.execute("UPDATE blackjack_players SET bankrupt_at = NULL WHERE user_id = %s "
                    "AND balance > 0", (uid,))


def leaders():
    """(this week's top 5, last week's top 5) as [(name, won)]."""
    last = (date.fromisoformat(_week_of(date.today())) - timedelta(days=7)).isoformat()
    with _conn().cursor() as cur:
        cur.execute("SELECT name, won FROM blackjack_players WHERE won > 0 "
                    "ORDER BY won DESC, name LIMIT 5")
        this = list(cur.fetchall())
        cur.execute("SELECT name, won FROM blackjack_winners WHERE week = %s ORDER BY place",
                    (last,))
        prev = list(cur.fetchall())
    return this, prev


# ---------------------------------------------------------------------------
# Cards
# ---------------------------------------------------------------------------
def value(hand) -> int:
    total = sum(10 if r in "JQK" else 11 if r == "A" else int(r) for r, _ in hand)
    aces = sum(1 for r, _ in hand if r == "A")
    while total > 21 and aces:
        total, aces = total - 10, aces - 1
    return total


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------
class Seat:
    def __init__(self, ctx, uid, name, balance):
        self.ctx, self.uid, self.name, self.balance = ctx, uid, name, balance
        self.bet = SETTINGS["min_bet"]
        self.locked = False
        self.hand = []
        self.status = "waiting"      # waiting, betting, playing, stood, bust, blackjack, out
        self.result = ""
        self.left = False            # left during a round: goes when it ends


class Table:
    def __init__(self, tid, host, public):
        self.id, self.name = tid, f"Table {tid}"
        self.host = host.lower()
        self.public = public
        self.invited = set()
        self.seats = [None, None, None]
        self.viewers = {}            # ctx -> seat index or None (watching)
        self.phase = "idle"          # idle, betting, playing, done
        self.deadline = 0.0
        self.turn = None
        self.dealer = []
        self.hidden = True
        self.shoe = []
        self.event = ""
        self.room = chat.game_room(f"blackjack:{tid}", f"Blackjack {self.name}", host,
                                   page=PAGE, on_kick=self.kicked)

    # --- who's here ---
    def players(self):
        return [s for s in self.seats if s]

    def seat_of(self, name):
        for i, s in enumerate(self.seats):
            if s and s.name.lower() == name.lower() and not s.left:
                return i
        return None

    def may_watch(self, ctx) -> bool:
        if self.public or ctx.role in ("moderator", "owner"):
            return True
        me = (ctx.user or "").lower()
        return me == self.host or me in self.invited

    def wake_all(self, but=None):
        for c in list(self.viewers):
            if c is not but:
                c.wake()

    # --- the shoe ---
    def draw(self):
        if len(self.shoe) < 15 * SETTINGS["decks"]:     # (about a quarter left: reshuffle)
            self.shoe = [(r, s) for r in RANKS for s in SUITS] * SETTINGS["decks"]
            random.SystemRandom().shuffle(self.shoe)
        return self.shoe.pop()

    # --- a round ---
    def start_betting(self):
        week_check()
        live = 0
        for s in self.players():
            s.balance = balance_of(s.uid, s.name)
            s.hand, s.result, s.locked = [], "", False
            if s.balance <= 0:
                s.status = "out"
                s.result = "No tokens"
            else:
                s.status = "betting"
                s.bet = max(SETTINGS["min_bet"], min(s.bet, s.balance))
                if s.balance < SETTINGS["min_bet"]:
                    s.bet = s.balance
                live += 1
        if not live:
            self.phase = "idle"
            return
        self.dealer, self.hidden, self.turn = [], True, None
        self.phase = "betting"
        self.deadline = time.monotonic() + SETTINGS["bet_seconds"]
        self.event = "Place your bets!"

    def deal(self):
        for s in self.players():
            if s.status == "betting":
                s.locked = True
                s.bet = max(1, min(s.bet, s.balance))
                s.balance -= s.bet
                _pay(s.uid, -s.bet)
                s.status = "playing"
                s.hand = [self.draw()]
        self.dealer = [self.draw()]
        for s in self.players():
            if s.status == "playing":
                s.hand.append(self.draw())
                if value(s.hand) == 21:
                    s.status = "blackjack"
        self.dealer.append(self.draw())
        self.hidden = True
        self.phase = "playing"
        self.event = "Cards are out."
        self.next_turn(start=True)

    def next_turn(self, start=False):
        first = 0 if start or self.turn is None else self.turn + 1
        for i in range(first, 3):
            s = self.seats[i]
            if s and s.status == "playing" and not s.left:
                self.turn = i
                self.deadline = time.monotonic() + SETTINGS["turn_seconds"]
                return
            if s and s.status == "playing" and s.left:
                s.status = "stood"
        self.turn = None
        self.dealer_plays()

    def act(self, i, what) -> str | None:
        s = self.seats[i]
        if self.phase != "playing" or self.turn != i or s is None:
            return None
        if what == "hit":
            s.hand.append(self.draw())
            v = value(s.hand)
            if v > 21:
                s.status, self.event = "bust", f"{s.name} busts!"
                self.next_turn()
            elif v == 21:
                s.status = "stood"
                self.next_turn()
            else:
                self.deadline = time.monotonic() + SETTINGS["turn_seconds"]
        elif what == "stand":
            s.status = "stood"
            self.next_turn()
        elif what == "double":
            if len(s.hand) != 2:
                return "Double down only on your first two cards."
            if s.balance < s.bet:
                return "Not enough tokens to double."
            s.balance -= s.bet
            _pay(s.uid, -s.bet)
            s.bet *= 2
            s.hand.append(self.draw())
            s.status = "bust" if value(s.hand) > 21 else "stood"
            self.event = f"{s.name} doubles down."
            self.next_turn()
        return None

    def dealer_plays(self):
        self.hidden = False
        if any(s.status in ("stood", "blackjack") for s in self.players()):
            while value(self.dealer) < 17:
                self.dealer.append(self.draw())
        d = value(self.dealer)
        dealer_bj = d == 21 and len(self.dealer) == 2
        for s in self.players():
            if s.status not in ("stood", "bust", "blackjack"):
                continue
            p = value(s.hand)
            if s.status == "bust":
                pay, s.result = 0, "Bust"
            elif s.status == "blackjack":
                if dealer_bj:
                    pay, s.result = s.bet, "Push"
                else:
                    pay = s.bet + s.bet * 3 // 2
                    s.result = f"BJ +{pay - s.bet}"
            elif dealer_bj or (d <= 21 and d > p):
                pay, s.result = 0, f"Lose -{s.bet}"
            elif d > 21 or p > d:
                pay, s.result = 2 * s.bet, f"Win +{s.bet}"
            else:
                pay, s.result = s.bet, "Push"
            if pay:
                _pay(s.uid, pay, pay - s.bet)
            else:
                _pay(s.uid, 0, -s.bet)
            s.balance = balance_of(s.uid, s.name)
        self.event = f"Dealer busts with {d}!" if d > 21 else f"Dealer has {d}."
        self.phase = "done"
        self.deadline = time.monotonic() + SETTINGS["pause_seconds"]

    def tidy(self):
        """Between rounds: seats whose players left go; an empty table closes."""
        for i, s in enumerate(self.seats):
            if s and s.left:
                self.seats[i] = None
        if not self.players():
            self.close("The table closed: no players left.")

    def close(self, reason):
        _tables.pop(self.id, None)
        out = list(self.viewers)
        for c in out:
            c.state.update(view="lobby", table=None, seat=None, note=reason)
        self.viewers.clear()
        chat.close(self.room, reason)
        for c in out:
            c.wake()

    def tick(self):
        """Once a second (the timer thread). Returns True if everyone should
        redraw, and pushes the countdown otherwise."""
        now = time.monotonic()
        if self.phase == "idle":
            self.tidy()
            if self.id in _tables and self.players():
                self.start_betting()
                return True
            return False
        if self.phase == "betting":
            live = [s for s in self.players() if s.status == "betting"]
            if not live:
                self.phase = "idle"
                return True
            if now >= self.deadline or all(s.locked for s in live):
                self.deal()
                return True
        elif self.phase == "playing" and self.turn is not None and now >= self.deadline:
            s = self.seats[self.turn]
            self.event = f"{s.name if s else 'Seat'} ran out of time: stands."
            self.act(self.turn, "stand")
            return True
        elif self.phase == "done" and now >= self.deadline:
            self.phase = "idle"
            self.tidy()
            if self.id in _tables and self.players():
                self.start_betting()
            return True
        self.push_clock()
        return False

    def clock(self):
        left = max(0, int(self.deadline - time.monotonic() + 0.99))
        if self.phase == "betting":
            return f"Bets {left:2d}"
        if self.phase == "playing" and self.turn is not None:
            return f"Turn {left:2d}"
        return "       "

    def push_clock(self):
        text = self.clock()
        left = max(0, int(self.deadline - time.monotonic() + 0.99))
        for c in list(self.viewers):
            if c.state.get("view") != "table":
                continue
            if c.computer == "vic20":                # (no game screen: a fresh page
                if text.strip() and left % 5 == 0 and not c.typing:   # every 5 s)
                    c.wake()
            elif c.is_fullscreen:
                c.push_text(32, 0, text, "yellow")

    # --- people ---
    def kicked(self, name, by, reason):
        """Kicked from the table's chat: off the table too."""
        with _lock:
            for c, i in list(self.viewers.items()):
                if (c.user or "").lower() == name.lower():
                    self.remove(c)
                    c.state.update(view="lobby", note=f"{by} put you off {self.name}"
                                   + (f": {reason}" if reason else "."))
                    c.wake()
            self.wake_all()

    def remove(self, ctx):
        i = self.viewers.pop(ctx, None)
        chat.leave(ctx, quiet=False)
        if i is not None and self.seats[i]:
            s = self.seats[i]
            if self.phase in ("playing",) and s.status in ("playing", "stood", "blackjack",
                                                            "bust"):
                s.left = True                         # (their bet plays on; the seat
                if self.turn == i:                    # goes after the round)
                    s.status = "stood"
                    self.next_turn()
            else:
                self.seats[i] = None
            self.event = f"{s.name} left the table."
        if self.host == (ctx.user or "").lower():    # the next player hosts
            nxt = next((s for s in self.players() if not s.left), None)
            if nxt:
                self.host = nxt.name.lower()
                self.room.creator = self.host
        if self.phase in ("idle", "betting", "done") and not self.players():
            self.close("The table closed: no players left.")


def _start_ticker():
    global _ticker
    if _ticker and _ticker.is_alive():
        return

    def run():
        while not _stop.is_set():
            time.sleep(1.0)
            woken = []
            with _lock:
                for t in list(_tables.values()):
                    try:
                        if t.tick():
                            woken += list(t.viewers)
                    except Exception as e:
                        print(f"[blackjack] {t.name}: {type(e).__name__}: {e}")
            for c in woken:
                c.wake()

    _ticker = threading.Thread(target=run, name="blackjack", daemon=True)
    _ticker.start()


# ---------------------------------------------------------------------------
# The reload hook: app.py edited while the server runs. The open tables
# carry on instead of vanishing (simplenet_apps.load_app).
# ---------------------------------------------------------------------------
def retire():
    """This version is being replaced: its timer thread stops."""
    _stop.set()


def reload(old):
    """Take over from the version before: its tables (and the lock that
    guards them, and its connection). The tables keep the old version's Table
    code until they close; new tables get the new code."""
    global _lock, _db, _tables, _next_id
    _lock, _db = old._lock, old._db
    _tables, _next_id = old._tables, old._next_id
    SETTINGS.update(old.SETTINGS)
    if _tables:
        _start_ticker()                              # (the clocks go on)


def _table_of(ctx):
    return _tables.get(ctx.state.get("table"))


def _sit_or_watch(ctx, t, want_seat=True) -> str | None:
    """Put ctx at table t: a seat if they can play and one is free, else
    watching. Returns a note (why they're only watching), or None."""
    if not t.may_watch(ctx):
        return f"{t.name} is invite-only."
    for other in list(_tables.values()):              # (one table at a time)
        if ctx in other.viewers and other is not t:
            other.remove(ctx)
    problem = chat.enter(ctx, t.room)                 # (banned from its chat: not here either)
    if problem:
        return problem
    note = None
    seat = None
    if want_seat and ctx.user:
        acc = admin.account(ctx.db, ctx.user)
        free = [i for i, s in enumerate(t.seats) if s is None]
        busy = any(tt.seat_of(ctx.user) is not None for tt in _tables.values() if tt is not t)
        private_ok = t.public or ctx.user.lower() in t.invited or ctx.user.lower() == t.host
        if acc is None:
            note = "No account: watching."
        elif busy:
            note = "You have a seat at another table: watching."
        elif t.seat_of(ctx.user) is not None:
            seat = t.seat_of(ctx.user)
        elif not free:
            note = "The table is full: watching."
        elif not private_ok:
            note = "Invite-only: watching."
        else:
            bal = balance_of(acc["id"], acc["name"])
            if bal <= 0:
                note = f"Out of tokens (100 more in {refill_wait(acc['id'])}): watching."
            else:
                seat = free[0]
                t.seats[seat] = Seat(ctx, acc["id"], acc["name"], bal)
                if t.phase == "betting":            # (still time to bet this round)
                    s = t.seats[seat]
                    s.status = "betting"
                    s.bet = max(1, min(SETTINGS["min_bet"], bal))
                t.event = f"{acc['name']} sat down."
    elif not ctx.user:
        note = "Guests can watch. Log in to play."
    t.viewers[ctx] = seat
    ctx.state.update(view="table", table=t.id, seat=seat, drawn={}, fresh=True,
                     chat=False)
    t.wake_all(but=ctx)
    return note


def _leave_table(ctx):
    t = _table_of(ctx)
    if t:
        t.remove(ctx)
        t.wake_all()
    ctx.state.update(view="lobby", table=None, seat=None)


# ---------------------------------------------------------------------------
# Drawing the table (each visitor's own screen, a bit at a time)
# ---------------------------------------------------------------------------
def setup(ctx):
    g = ctx.game
    g.tile("body", ["1111"] * 8)
    g.tile("back", ["3131", "1313"] * 4)
    g.tile("edge", [".22."] * 8)
    for name, rows in GLYPHS.items():
        g.tile("r" + name, ["1111"] + [r.replace(".", "1") + "1" for r in rows] + ["1111"] * 2)
    for s, rows in SUIT_ART.items():
        g.tile(s + "TL", [r[:4] for r in rows[:8]])
        g.tile(s + "TR", [r[4:] for r in rows[:8]])
        g.tile(s + "BL", [r[:4] for r in rows[8:]])
        g.tile(s + "BR", [r[4:] for r in rows[8:]])
    g.shape("card", CARD_SPRITE)
    g.shape("back", BACK_SPRITE)
    for name in ("chips", "deal", "flip", "win", "lose"):
        g.sound(name, name + ".sfx")


def _play(ctx, name):
    """A sound: in the game script on the C64, a sound effect on the VIC-20."""
    if ctx.game is not None:
        ctx.game.play(name)
    else:
        ctx.play(name + ".sfx")


def _result_sound(ctx, t):
    """The player's own result, the moment it comes: win (or blackjack), or
    lose (or bust). A push is quiet."""
    st = ctx.state
    i = st.get("seat")
    s = t.seats[i] if i is not None and i < len(t.seats) else None
    res = s.result if s else ""
    if "heard" not in st:                            # (sat down: not an old result)
        st["heard"] = res
    if res == st["heard"]:
        return
    st["heard"] = res
    if res.startswith(("Win", "BJ")):
        _play(ctx, "win")
    elif res.startswith(("Lose", "Bust")):
        _play(ctx, "lose")


def card_text(card) -> str:
    """K-S, 10-H: a card as text (the VIC-20's character set has no suits)."""
    return f"{card[0]}-{card[1]}"


def color_of(card):
    return "red" if card[1] in "HD" else "black"


def card_rows(card):
    rank, suit = card
    top = ["r1", "r0", "body"] if rank == "10" else ["r" + rank, "body", "body"]
    return [top, ["body", suit + "TL", suit + "TR"], ["body", suit + "BL", suit + "BR"],
            ["body"] * 3]


def draw_card(g, x, y, card, face_up=True, cols=3):
    """A card, or only its left cols columns (fanned under the next one)."""
    if face_up:
        for i, row in enumerate(card_rows(card)):
            g.put(x, y + i, row[:cols], color_of(card))
    else:
        g.fill(x, y, cols, 4, "back", "blue")


def _room(g) -> bool:
    return len(g.script) < BUDGET


def _fly(g, x, y):
    """A card flies in from the deck (sprites 0 and 1)."""
    if len(g.script) > BUDGET - 200:
        return
    g.sprite(1, "card", DECK_X * 8, DECK_Y * 8, "white")
    g.sprite(0, "back", DECK_X * 8, DECK_Y * 8, "blue")
    g.play("deal")
    g.move(0, x * 8, y * 8, frames=10)
    g.move(1, x * 8, y * 8, frames=10)
    g.wait(11)
    g.hide(0)
    g.hide(1)


def _draw_hand(g, x0, y, width, hand, hidden_second, old) -> bool:
    """Cards fanned into width columns. old: what was drawn before (new
    cards at the end fly in). False if the script filled up part way."""
    n = len(hand)
    step = 4 if n <= max(1, width // 4) else max(1, (width - 3) // max(1, n - 1))
    extends = old is not None and list(hand[:len(old[0])]) == list(old[0]) and \
        old[1] == hidden_second
    if not extends:
        g.fill(x0, y, width, 4, " ")
        start = 0
    else:
        start = len(old[0])
        if start and step < 4:                       # (the fan got tighter: redraw)
            g.fill(x0, y, width, 4, " ")
            start = 0
    for i in range(start, n):
        if not _room(g):
            return False
        x = x0 + i * step
        cols = 3 if i == n - 1 else min(3, step)
        if extends and i >= len(old[0]):
            _fly(g, x, y)
        draw_card(g, x, y, hand[i], not (hidden_second and i == 1), cols)
    return True


def render(ctx, t) -> bool:
    """Bring this visitor's table up to date, as far as one reply allows;
    if there's more, wake them again for the rest (and return True)."""
    st, g = ctx.state, ctx.game
    if not ctx.is_fullscreen:
        return False
    drawn = st.setdefault("drawn", {})
    if st.pop("fresh", False) or not drawn:
        g.multicolor("white", "black")
        g.clear("white")
        draw_card(g, DECK_X, DECK_Y, None, face_up=False)
        drawn.clear()
        drawn["deck"] = True
    want = {}
    title = f"{t.name}" + ("" if t.public else " (invite)")
    want["title"] = (title, len([c for c, i in t.viewers.items() if i is None]))
    dv = "?" if t.hidden or not t.dealer else str(value(t.dealer))
    want["dlabel"] = f"DEALER {dv:<3}" if t.dealer else "DEALER    "
    want["dealer"] = (tuple(t.dealer), t.hidden)
    for i, s in enumerate(t.seats):
        if s is None:
            want[f"label{i}"] = ("", "", "", "", False)
            want[f"cards{i}"] = ((), False)
            continue
        v = value(s.hand) if s.hand else ""
        line3 = s.result or (f"Has {v}" if s.hand else
                             ("Locked" if s.locked else ("Betting" if s.status == "betting"
                                                         else "Next round")))
        want[f"label{i}"] = (s.name[:11], f"Bet {s.bet}", f"Bal {s.balance}", line3[:12],
                             t.turn == i and t.phase == "playing")
        want[f"cards{i}"] = (tuple(s.hand), False)
    more = False
    for key_ in ["title", "dlabel", "dealer"] + [f"{k}{i}" for i in range(3)
                                                 for k in ("cards", "label")]:
        if drawn.get(key_) == want[key_]:
            continue
        if not _room(g):
            more = True
            break
        ok = True
        if key_ == "title":
            g.fill(0, 0, 32, 1, " ")
            g.text(1, 0, want[key_][0][:20], "white")
            if want[key_][1]:
                g.text(20, 0, f"{want[key_][1]} watching"[:11], "cyan")
        elif key_ == "dlabel":
            g.text(DEALER_X, DEALER_Y - 1, want[key_], "white")
        elif key_ == "dealer":
            old = drawn.get("dealer")
            if old and old[1] and not t.hidden and len(t.dealer) >= 2:
                g.play("flip")                       # (the hole card turns over)
            ok = _draw_hand(g, DEALER_X, DEALER_Y, 32, t.dealer, t.hidden, old)
        elif key_.startswith("cards"):
            i = int(key_[-1])
            ok = _draw_hand(g, SEAT_X[i], SEAT_Y, 12, list(want[key_][0]), False,
                            drawn.get(key_))
        else:
            i = int(key_[-1])
            name, bet, bal, line3, turn = want[key_]
            g.fill(SEAT_X[i], SEAT_Y + 4, 12, 4, " ")
            if name:
                mine = st.get("seat") == i
                g.text(SEAT_X[i], SEAT_Y + 4, (">" if turn else " ") + name,
                       "yellow" if turn else ("cyan" if mine else "white"))
                g.text(SEAT_X[i] + 1, SEAT_Y + 5, bet, "white")
                g.text(SEAT_X[i] + 1, SEAT_Y + 6, bal, "white")
                g.text(SEAT_X[i] + 1, SEAT_Y + 7, line3, "black")
            else:
                g.text(SEAT_X[i] + 1, SEAT_Y + 5, "(empty)", "black")
        if ok:
            drawn[key_] = want[key_]
        else:                                        # (part drawn: finish it next time)
            more = True
            break
    if not more and _room(g):
        g.text(32, 0, t.clock(), "yellow")
    if more:
        ctx.wake()                                   # (the rest in the next reply)
    return more


def _vic_table(ctx, t) -> list[str]:
    """The table as text, for the VIC-20 (20 columns): the dealer, then each
    seat, cards as K-S. The sounds the C64 plays come along too: a deal for
    new cards, a flip when the dealer's hole card turns over."""
    st, w = ctx.state, ctx.width
    out = [(t.name + ("" if t.public else "*")).ljust(w - 8)[:w - 8] + t.clock().strip().rjust(8)]
    dv = "?" if t.hidden or not t.dealer else str(value(t.dealer))
    out.append(f"Dealer  {dv}" if t.dealer else "Dealer")
    if t.dealer:
        cards = [card_text(t.dealer[0])] + ["??" if t.hidden else card_text(c)
                                            for c in t.dealer[1:]]
        out += _card_lines(cards, w)
    out.append("-" * w)
    me = st.get("seat")
    for i, s in enumerate(t.seats):
        if s is None:
            continue
        mark = ">" if (t.turn == i and t.phase == "playing") else ("*" if me == i else " ")
        v = str(value(s.hand)) if s.hand else ""
        right = s.result or (f"{v}" if v else ("bet" if s.status == "betting" and not s.locked
                                                 else ""))
        left = f"{mark}{s.name[:10]}"
        out.append(left + f"{right[:8]:>{w - len(left)}}"[:w - len(left)])
        tail = f"Bet {s.bet}"
        out += _card_lines([card_text(c) for c in s.hand] + [tail], w, indent=1)
    # sounds: new cards dealt, or the hole card turned over
    seen = (sum(len(s.hand) for s in t.seats if s) + len(t.dealer), t.hidden)
    old = st.get("vic_seen")
    if old is not None and ctx.sound is None:        # (a win or lose sound goes first)
        if old[1] and not seen[1] and t.dealer:
            ctx.play("flip.sfx")
        elif seen[0] > old[0]:
            ctx.play("deal.sfx")
    st["vic_seen"] = seen
    return out


def _card_lines(cards, w, indent=0) -> list[str]:
    """Cards in a row, wrapped to w columns."""
    lines, cur = [], " " * indent
    for c in cards:
        if cur.strip() and len(cur) + 1 + len(c) > w:
            lines.append(cur)
            cur = " " * indent + c
        else:
            cur = (cur + " " + c) if cur.strip() else cur + c
    return lines + [cur]


# ---------------------------------------------------------------------------
# The message box
# ---------------------------------------------------------------------------
def _box(ctx, t, head=()):
    """The messages and keys (head: the VIC-20's table above them)."""
    st = ctx.state
    if st.get("asking") == "invite" or st.get("chat"):
        head = ()                                    # (they get the whole box)
    head = list(head)
    w, rows = ctx.width, ctx.height - len(head)
    narrow = w < 30
    note = st.pop("note", None)
    if st.get("asking") == "invite":                 # friends first, then others online
        names = st.get("pick") or []
        lines = [note[:w]] if note else []
        if names:
            lines.append("Type a name, or a number:")
            row = ""
            for part in social.numbered(names).split("  "):
                if row and len(row) + 2 + len(part) > w:
                    lines.append(row)
                    row = part
                else:
                    row = f"{row}  {part}" if row else part
            lines.append(row)
        return ctx.show("\n".join(head + lines[:rows - 2]))
    if st.get("chat"):
        typing = bool(ctx.question) or ctx.typing
        n = rows - (2 if typing else 1)
        lines = chat.view(ctx, t.room, n, w)
        lines = [""] * (n - len(lines)) + lines
        out = lines + ([] if typing else ["T talk C game L leave" if narrow else
                                          "T talk  C game messages  L leave"])
        return ctx.show("\n".join(out[:rows]))
    i = st.get("seat")
    s = t.seats[i] if i is not None else None
    lines = [t.event[:w]] if t.event else []
    if s is None:
        lines.append("You're watching." if ctx.user else "Watching (log in to play).")
    elif t.phase == "betting" and s.status == "betting" and not s.locked:
        lines.append(f"Your bet: {s.bet} (of {s.balance})")
        lines.append("+/- 5 more/less" if narrow else "+/- or CRSR: 5 more/less  A all in")
        lines.append("A all in  D lock in" if narrow else "D lock in your bet")
    elif t.phase == "betting" and s.locked:
        lines.append(f"Bet locked: {s.bet}." if narrow else
                     f"Bet locked: {s.bet}. Waiting for others.")
    elif t.phase == "playing" and t.turn == i:
        lines.append(f"Your turn: {value(s.hand)}." if narrow else
                     f"Your turn: you have {value(s.hand)}.")
        lines.append("H hit  S stand" + ((" D dbl" if narrow else "  D double")
                                          if len(s.hand) == 2 and s.balance >= s.bet else ""))
    elif t.phase == "playing":
        who = t.seats[t.turn].name if t.turn is not None and t.seats[t.turn] else "the dealer"
        lines.append(f"Waiting for {who}.")
    elif s.status == "out":
        lines.append("Out of tokens: watching this round.")
    new = chat.new_lines(ctx, t.room)
    if note:
        lines.append(note[:w])
    elif new:
        lines.append(f"{new} new chat: C" if narrow else
                     f"{new} new chat line{'s' if new > 1 else ''}: C to read")
    elif st.get("notice"):
        lines.append(st["notice"][:w])
    lines = lines[:rows - 1]
    lines += [""] * (rows - 1 - len(lines))
    lines.append("C chat I inv L leave" if narrow else "C chat  I invite  L leave")
    ctx.show("\n".join(head + lines))


# ---------------------------------------------------------------------------
# The welcome screen (the lobby)
# ---------------------------------------------------------------------------
def _lobby(ctx):
    st, w = ctx.state, ctx.width
    if ctx.is_fullscreen:
        ctx.box(*LOBBY_BOX)
    note = st.pop("note", None)
    try:
        with _lock:
            week_check()
            this, prev = leaders()
            mine = ""
            if ctx.user:
                acc = admin.account(ctx.db, ctx.user)
                if acc:
                    bal = balance_of(acc["id"], acc["name"])
                    mine = f"Your tokens: {bal}" + (
                        f" (100 more in {refill_wait(acc['id'])})" if bal <= 0 else "")
    except Exception as e:
        ctx.log(f"blackjack database: {e}")
        return ctx.show("Blackjack needs the database.\n\n" + str(e)[:200])
    narrow = w < 30                              # (the VIC-20: this week only)
    if narrow:
        out = ["BLACKJACK"] + ([mine[:w]] if mine else []) + [apps.RULE, "This week"]
    else:
        out = ["BLACKJACK" + (" " * max(1, w - 9 - len(mine)) + mine if mine else ""),
               apps.RULE, "This week          Last week"]
    for n in range(5):
        a = f"{n + 1} {this[n][0][:10]:<10} {this[n][1]:>4}" if n < len(this) else ""
        b = f"{n + 1} {prev[n][0][:10]:<10} {prev[n][1]:>4}" if n < len(prev) else ""
        if narrow and a:
            out.append(a[:w])
        elif not narrow:
            out.append(f"{a:<19}{b}"[:w])
    out.append("")
    items = []
    with _lock:
        for t in sorted(_tables.values(), key=lambda t: t.id):
            invited = (ctx.user or "").lower() in t.invited
            if not (t.public or invited or ctx.role in ("moderator", "owner")):
                continue
            n = len(t.players())
            what = "public" if t.public else ("invited you" if invited else "invite")
            tail = "full: watch" if n >= 3 else f"{n}/3 playing"
            if narrow:
                tail = "full" if n >= 3 else f"{n}/3"
                items.append((("table", t.id), f"{t.name:<8}{'' if t.public else '*'}"
                                               f"{tail:>{w - 9}}"[:w]))
            else:
                items.append((("table", t.id), f"{t.name:<9}{what:<12}{tail}"))
    if ctx.user:
        items.append((("new", True), "New public table" if narrow else "Start a public table"))
        items.append((("new", False), "New invite-only" if narrow else
                      "Start an invite-only table"))
    if not items:
        out.append("No tables yet. Log in to start one.")
    room = ctx.height - len(out) - 3 - (1 if note else 0)
    out += apps.cursor_list(ctx, "lobby", items, max(3, room))
    out += ["", f"{apps.cursor_hint(ctx)} choose" if narrow else
            f"{apps.cursor_hint(ctx)} choose  <- menu"]
    if note:
        out.append(note[:w])
    ctx.show("\n".join(out))


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------
def enter(ctx):
    _cfg(ctx)
    _start_ticker()
    ctx.state.clear()
    ctx.state.update(view="lobby")
    if ctx.game is not None:                     # (the VIC-20 has text only)
        setup(ctx)
    with _lock:
        if ctx.arrival and isinstance(ctx.arrival, dict) and ctx.arrival.get("table"):
            _arrive(ctx, ctx.arrival)
    show(ctx)


def _arrive(ctx, data):
    """Came by an invite's "go there": that table."""
    t = _tables.get(data.get("table"))
    if t is None:
        ctx.state["note"] = "That table has closed."
        return
    note = _sit_or_watch(ctx, t)
    if note:
        ctx.state["note"] = note


def resume(ctx):
    """Back from the notices panel (F4): the table again from scratch."""
    st = ctx.state
    with _lock:
        if ctx.arrival and isinstance(ctx.arrival, dict) and ctx.arrival.get("table"):
            _arrive(ctx, ctx.arrival)
        st["drawn"], st["fresh"] = {}, True
    show(ctx)


def leave(ctx):
    with _lock:
        t = _table_of(ctx)
        if t:
            t.remove(ctx)
            t.wake_all()
    chat.leave(ctx)


def update(ctx):
    show(ctx)


def menu(ctx):
    """<- pressed: the menu is back. Still seated; F returns to the table."""
    if ctx.game is not None:
        ctx.game.clear("white")
    ctx.state["drawn"], ctx.state["fresh"] = {}, True
    show(ctx)


def key(ctx, key):
    st, k = ctx.state, key.lower()
    if k == "f" and not ctx.is_fullscreen:
        ctx.fullscreen(True)
        st["drawn"], st["fresh"] = {}, True
        return show(ctx)
    with _lock:
        if st.get("view") == "table" and _table_of(ctx):
            _table_key(ctx, k)
        else:
            _lobby_key(ctx, k)
    show(ctx)


def _lobby_key(ctx, k):
    st = ctx.state
    st["view"] = "lobby"
    chosen = apps.cursor_key(ctx, "lobby", k)
    if chosen is None:
        return
    what, arg = chosen
    if what == "table":
        t = _tables.get(arg)
        if t is None:
            st["note"] = "That table has closed."
            return
        note = _sit_or_watch(ctx, t)
        if note:
            st["note"] = note
    elif what == "new":
        global _next_id
        if not ctx.user:
            st["note"] = "Log in to start a table."
            return
        if len(_tables) >= SETTINGS["max_tables"]:
            st["note"] = "All tables are taken. Join one instead."
            return
        if any(t.seat_of(ctx.user) is not None for t in _tables.values()):
            st["note"] = "You already have a seat at a table."
            return
        t = Table(_next_id, ctx.user, public=arg)
        _next_id += 1
        _tables[t.id] = t
        note = _sit_or_watch(ctx, t)
        if note:
            st["note"] = note
        if not arg:
            st["note"] = "Invite-only: press I to invite people."


def _table_key(ctx, k):
    st, t = ctx.state, _table_of(ctx)
    i = st.get("seat")
    s = t.seats[i] if i is not None else None
    if k == "c":
        st["chat"] = not st.get("chat")
        return
    if k == "t" or (k == "return" and st.get("chat")):
        st["chat"] = True
        if ctx.user:
            ctx.ask("", 120)
        else:
            st["note"] = "Log in to talk."
        return
    if k == "l":
        _leave_table(ctx)
        return
    if k == "i":
        if not ctx.user:
            st["note"] = "Log in to invite people."
            return
        st["asking"] = "invite"
        try:
            st["pick"] = [n for n in social.suggestions(ctx.db, ctx.user)
                          if t.seat_of(n) is None][:9]
        except Exception as e:
            ctx.log(f"friends: {e}")
            st["pick"] = []
        ctx.ask("Invite who?", 16)
        return
    if s is None or s.left:
        return
    if t.phase == "betting" and s.status == "betting" and not s.locked:
        step = SETTINGS["bet_step"]
        if k in ("up", "+"):
            s.bet = min(s.balance, s.bet + step)
        elif k in ("down", "-"):
            s.bet = max(min(SETTINGS["min_bet"], s.balance), s.bet - step)
        elif k == "a":
            s.bet = s.balance
        elif k == "d":
            s.locked = True
            t.event = f"{s.name} bets {s.bet}."
            _play(ctx, "chips")
        t.wake_all(but=ctx)
        return
    if t.phase == "playing" and t.turn == i:
        what = {"h": "hit", "s": "stand", "d": "double"}.get(k)
        if what:
            note = t.act(i, what)
            if note:
                st["note"] = note
            t.wake_all(but=ctx)


def line(ctx, text):
    st = ctx.state
    with _lock:
        t = _table_of(ctx)
        if st.pop("asking", None) == "invite":
            return _invite(ctx, t, social.pick(st.pop("pick", []), text))
        if t is None:
            return show(ctx)
        if not text.strip():                         # RETURN on an empty line: stop typing
            return show(ctx)
        note = chat.post(ctx, t.room, text)
        if note == chat.LEFT:                        # (/leave: chat off, still at the table)
            chat.enter(ctx, t.room)
            st["chat"] = False
        elif note:
            st["note"] = note
        if st.get("chat") and ctx.user and note != chat.LEFT:
            ctx.ask("", 120)                         # (keep talking)
    show(ctx)


def cancel(ctx):
    ctx.state.pop("asking", None)
    ctx.state.pop("pick", None)
    show(ctx)


def _invite(ctx, t, name):
    st = ctx.state
    if t is None or not name:
        return show(ctx)
    acc = admin.account(ctx.db, name)
    if acc is None:
        st["note"] = f"No account called {name[:16]}."
    elif acc["name"].lower() == (ctx.user or "").lower():
        st["note"] = "That's you!"
    elif social.may_contact(ctx.db, ctx.user, acc["name"]):
        st["note"] = social.may_contact(ctx.db, ctx.user, acc["name"])[:ctx.width]
    else:
        t.invited.add(acc["name"].lower())
        notify.send(acc["name"], "invite", f"{ctx.user} invites you to Blackjack {t.name}",
                    sender=ctx.user, page=PAGE, data={"table": t.id},
                    key=f"blackjack:{t.id}", expires=300)
        st["note"] = f"Invited {acc['name']}."
    show(ctx)


def show(ctx):
    st = ctx.state
    n = notify.pending(ctx.user)
    st["notice"] = f"Notices: {len(n)} (F4)" if n else None
    with _lock:
        t = _table_of(ctx) if st.get("view") == "table" else None
        if t is None:
            if st.get("view") == "table":
                st.update(view="lobby", table=None, seat=None)
            return _lobby(ctx)
        if ctx not in t.viewers:                    # (put off meanwhile)
            st.update(view="lobby", table=None, seat=None)
            return _lobby(ctx)
        st["seat"] = t.viewers[ctx]
        if ctx.game is None:                         # the VIC-20: the table as text
            _result_sound(ctx, t)                    # (it goes before a deal or flip)
            return _box(ctx, t, head=_vic_table(ctx, t))
        if ctx.is_fullscreen:
            ctx.box(*TABLE_BOX)
            if not render(ctx, t):                   # (the table all drawn: the win or
                _result_sound(ctx, t)                # lose sound last, so the deal and
            _box(ctx, t)                             # flip sounds don't cut it off)
        else:
            _result_sound(ctx, t)
            ctx.show(f"Blackjack {t.name}: you're still at the table.\n\n"
                     "Press F to go back to it.")
