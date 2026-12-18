# Writing apps

An app page is a Python program on the server that decides what a page
shows, for each visitor separately. The guestbook (`pages/40-guestbook`), mail
(`pages/30-communication/10-mail`), last callers (`pages/42-callers`), the one-liners
(`pages/44-oneliners`), the chat
(`pages/30-communication/20-chat`), the polls (`pages/45-polls`), blackjack
(`pages/35-games/10-blackjack`), the Pet (`pages/35-games/20-pet`), the doors
(`pages/35-games/15-doors`) and Files (`pages/36-files`) are apps; read them
alongside this guide.

## Making an app page

```
pages/60-hello-app/
    page.toml     type = "app"
    app.py
    config.toml   (optional: your own settings, read with ctx.config)
```

A minimal `app.py`:

```python
def enter(ctx):
    ctx.state["count"] = 0
    ctx.show("Press any key.")

def key(ctx, key):
    ctx.state["count"] += 1
    ctx.show(f"You pressed {key}.\n\nThat makes {ctx.state['count']} keys.")
```

App code is trusted: it runs inside the server with its permissions. Save the
file and the next request uses the new version (the server reloads `app.py`
when it changes). If a handler raises an error, the visitor sees "Sorry, this
page had a problem" with the error, and the full traceback goes to the log.

## Handlers

Define any of these functions; each gets a context `ctx` for this visitor.

| Handler | When it runs |
|---|---|
| `enter(ctx)` | the visitor opened the page |
| `key(ctx, key)` | a key press (see [Keys](#keys)) |
| `line(ctx, text)` | the visitor typed a line after `ctx.ask(...)` |
| `cancel(ctx)` | the visitor pressed RUN/STOP instead of typing |
| `update(ctx)` | this visitor was woken with `ctx.wake()`: show what is new |
| `menu(ctx)` | the visitor pressed <- on a full-screen page to bring the menu back (without it, `update` runs) |
| `leave(ctx)` | the visitor went to another page or disconnected |
| `pause(ctx)` | resumable apps only: the visitor went to another page |
| `resume(ctx)` | resumable apps only: the visitor came back (without it, `enter` runs); also after F4's notices panel (without it, `update` runs) |
| `module(ctx, text)` | the page's module sent `MOD text` (see [Apps and modules](#apps-and-modules)) |
| `file(ctx, name, data)` | the web client: the file the visitor picked after `ctx.ask_file()` (`data` is `None` if it was too big to send) |

After every handler the server sends the page text you set with
`ctx.show()` (it is kept between events, so you only call it when something
changes), plus any sound, typing request or game drawing you asked for.

Handlers run in a worker thread, so a slow database query doesn't hold up
other visitors. Code shared between visitors (module-level lists and dicts)
must be guarded with a `threading.Lock`; see the Mail app or `station_chat.py`.

## What ctx can do

| | |
|---|---|
| `ctx.show(text)` | set the page text (word-wrapped like `text.txt`; `---` starts a new screenful). A line starting with `apps.REVERSE` shows in reverse, as a bar across the box: a cursor for a list you move with the cursor keys (best on pages without a background). A line that is just `apps.RULE` (`===`) is a line across the box joined to its frame (under a title, say) |
| `ctx.ask(prompt, max_len=38, hidden=False, row=None)` | ask for a line of typing: a field on the text box's bottom row, the prompt on the row above (`row=1`: the prompt on row 1 of the box and the field on row 2, say; leave those rows empty in your text). `hidden=True` for passwords: the C64 shows `*` and the server log shows `LINE (hidden)`. A prompt longer than the box is wide is word-wrapped onto the rows above the field (with `row`, from that row down, the field under it); what doesn't fit is cut, and the server log says so |
| `ctx.play("name.sfx")` | play a sound effect from the page folder or `_shared` |
| `ctx.state` | a dict kept for this visitor while they use the app |
| `ctx.config` | the app's `config.toml` as a dict (empty if there is none) |
| `ctx.db` | a MariaDB connection (PyMySQL, autocommit), one per visitor; see [Hosting](hosting.md#the-database) |
| `ctx.wake()` | tell this visitor's C64 there is news; it fetches an update soon and `update(ctx)` runs. Usually called on other visitors' contexts. Safe to call often, from any thread |
| `ctx.width`, `ctx.height` | the size of the text area in characters (they change when the page goes full screen or back) |
| `ctx.fullscreen(on)` | hide (`True`) or show (`False`) the menu |
| `ctx.is_fullscreen` | `True` in full-screen mode (the menu is hidden) |
| `ctx.box(x, y, w, h)` | on a full-screen page, move or resize the text box (characters, frame included), e.g. a big box for a lobby and a small one under a game table; `frame=`, `text=`, `style=` too. `ctx.box()` puts back page.toml's box. `ctx.width` and `ctx.height` follow. `ctx.box(hidden=True)`: no text box at all (a module draws the whole screen): no frame, no text, `ctx.ask()` refused until a box comes back (older clients get an invisible 3x3 box) |
| `ctx.push_text(x, y, text, color)` | change a few characters of the game screen right away, without a reply or a redraw of the text box: for things that tick, like a countdown. Safe from any thread (your own timer, say). The newest pushes win if several pile up |
| `ctx.arrival` | data another page sent along with `ctx.go(page, data)`, such as a notice's "go there" (which table to sit at); `None` otherwise. Look at it in `enter` (and `resume`) |
| `ctx.typing` | `True` while an `ask()` is on the visitor's screen |
| `ctx.game` | drawing, animation and sound for games, see [Games](#games) |
| `ctx.module_send(offset, data)` | bytes for the page's module, see [Apps and modules](#apps-and-modules) |
| `ctx.module_overlay(name)` | swap a .prg of code into the module's memory, at its own address (see [Swapping code](modules.md#swapping-code-overlays)) |
| `ctx.load_module(name, ...)`, `ctx.unload_module()` | send or remove a module when the app wants it, see [Apps and modules](#apps-and-modules) |
| `ctx.module_allowed` | the visitor's answer to "Allow?": `True`, `False`, or `None` if not asked yet |
| `ctx.modules_state` | this visit's modules: `"on"`, `"off"`, `"unasked"`, or `"none"` (the web client) |
| `ctx.modules_off()`, `ctx.modules_on()` | modules off for the rest of the visit; or have the client ask "Allow?" again (only the visitor's Y turns them on; their answer wakes the app). `None` if done, else why not. See the Modules page, `pages/47-modules` |
| `ctx.badge_at(x, y)` | the notice badge somewhere else on this page (pixels from the text screen's top left), while the app has sprites where it would go; `ctx.badge_at()` puts it back |
| `ctx.computer` | `"c64"`, or `"vic20"` for the VIC-20 client: a 22x23 screen (`ctx.width` 20), text only, `ctx.game` is `None` (see [vic20.md](vic20.md)) |
| `ctx.web` | `True` for the web client (a browser): `ctx.computer` is `"c64"` and it shows everything a C64 does, but runs no modules |
| `ctx.send_file(name, data)` | the web client: its browser saves this file (sent with the reply) |
| `ctx.ask_file(max_bytes)` | the web client: its browser's file picker opens on the visitor's next RETURN; the file comes to `file(ctx, name, data)`, any other key to `key()` |
| `ctx.play_sample(path)` | the web client: play a WAV file in the browser |
| `ctx.web_send(name, data, away)` | the web client: data for one of its own stand-ins for a module (`"wide80"`: the 80-column door screen); `away` is sent to it when the visitor leaves the page |
| `ctx.in_intro` | `True` while the page is one of the intro's screens (site.toml `[intro] pages`): `ctx.go_back()` goes on to the next; Q skips the rest (the server does that) |
| `ctx.module_name` | the file name of the module running on the visitor's C64 (`"boardedit.prg"`), or `None` (no module, or they said no) |
| `ctx.user` | the name the visitor logged in with, or `None` for a guest; see [User names](#user-names) |
| `ctx.login(name, password)` | log in: `None` if it worked, else a message to show |
| `ctx.register(name, password)` | make an account and log in: `None` if it worked, else a message |
| `ctx.logout()` | log out |
| `ctx.role` | `"guest"`, `"user"`, `"moderator"` or `"owner"` |
| `ctx.can(name)` | `True` if the visitor has that permission (owners have all); see [Permissions](#permissions) |
| `ctx.can_register()` | `None`, or why no new account can be made from this visitor's connection now |
| `ctx.folder` | the page folder (a `pathlib.Path`) |
| `ctx.machine` | `"pal"` or `"ntsc"` |
| `ctx.log(text)` | write to the server's log |

## Keys

`key(ctx, key)` gets a name:

- Letters: `"a"`-`"z"` unshifted, `"A"`-`"Z"` shifted.
- Digits and punctuation as themselves: `"1"`, `"?"`, `"+"`.
- `"return"`, `"space"`, `"del"`, `"stop"`, `"home"`, `"up"`, `"down"`,
  `"left"`, `"right"`, `"f3"`, `"f5"`, `"f6"`, `"f7"`, `"f8"`.
- Anything else: `"key"` and its PETSCII code, e.g. `"key92"`.

Which keys reach the app:

- **F1, F2 and F4 never do** (help, hang up, the notices panel).
- In menu mode, the client keeps CRSR UP/DOWN, RETURN, SPACE and
  CRSR LEFT/RIGHT for the menu and paging; the app gets the other keys.
- In full-screen mode the app gets every key except <-, which brings the
  menu back.
- If the page has a module, it sees keys first and may keep some.

## Typing

```python
def key(ctx, key):
    if key == "w":
        ctx.state["step"] = "name"
        ctx.ask("Your name (RUN/STOP to cancel):", 20)

def line(ctx, text):
    if ctx.state.get("step") == "name":
        ctx.state["name"] = text
        ctx.ask(f"Your message, {text}:", 38)
        ctx.state["step"] = "message"

def cancel(ctx):
    ctx.state.clear()
```

The visitor types into a field on the bottom row of the text box (DEL works,
RETURN sends, RUN/STOP cancels). `max_len` can be up to 120: a line longer
than the field scrolls, keeping its end and the cursor in view. Typed text
is plain ASCII. Keep the page text short enough
that its last two rows stay free while typing, or the field covers them.

## User names

Visitors log in on the Login page (`pages/15-login`, an app you can change
like any other). Once they have, every app sees their name as `ctx.user`
until they log out or hang up, so an app can greet them, save things under
their name, or keep guests to reading:

```python
def key(ctx, key):
    if key == "t":
        if not ctx.user:
            return ctx.show("Guests can read along. Log in to talk.")
        ctx.ask(f"Say something, {ctx.user}:", 35)
```

A page that should be closed to guests altogether needs no code:
`access = "user"` in its `page.toml` (see [Making pages](pages.md#who-may-open-a-page)).
Mail and the chat are such pages.

To keep things for an account in your own tables, store the account's `id`
from the `users` table rather than its name (Mail does this):

```python
with ctx.db.cursor() as cur:
    cur.execute("SELECT id FROM users WHERE name_key = %s", (ctx.user.lower(),))
    user_id = cur.fetchone()[0]
```

If an account is removed and someone registers the same name later, they get
a new `id`, so they don't inherit the old account's things.

To build your own login screens, use `ctx.login`, `ctx.register` and
`ctx.logout`, and `ctx.ask(..., hidden=True)` for passwords. The rules
(name length and characters, password length) are in `station_users.py`:
`users.name_problem(name)` and `users.password_problem(password, name)` say
what is wrong before you ask for the next thing, as the Login page does.
Accounts are described in [Hosting](hosting.md#user-accounts). Banned
accounts can't log in (`ctx.login` says why), and `ctx.register` refuses
while new accounts are closed or blocked for the visitor's connection.

## Permissions

Moderators get permissions one by one from owners on the Admin page. An app
can add its own, so owners can hand out moderation of that app: declare
them in `app.py` and check them with `ctx.can`:

```python
PERMISSIONS = {
    "blackjack.tables": "Close any blackjack table",
    "blackjack.limits": "Change the betting limits",
}

def key(ctx, key):
    if key == "c" and ctx.can("blackjack.tables"):
        ...
```

Name them `yourapp.something`, so they don't clash with other apps'. They
show up on the Admin page under each moderator's permissions as soon as the
app is there. Owners have every permission; users and guests have none.
`ctx.role` tells you the group, for things like showing a moderator's name
differently. Write what moderators do to the action log, with a reason, so
other moderators and owners can see it:

```python
import station_admin as admin
admin.log(ctx.db, ctx.user, "close table", name, reason)
```

The server's own permissions and the rest of the groups' rules are in
`station_admin.py`.

**Reports.** To let visitors report someone from your app (a game's chat,
say), pass what they typed to the report system; it checks the limits,
tells the staff and returns a short message for the reporter:

```python
note = admin.report(ctx.db, ctx.user, "bob", reason,
                    context="what bob said", place="Blackjack table 2")
ctx.show(note)
```

## Live updates

To show something to other visitors right away (a chat message), call
`wake()` on their contexts. Keep the contexts of everyone on the page in a
module-level set, guarded by a lock:

```python
import threading
_lock = threading.Lock()
_viewers = set()

def enter(ctx):
    with _lock:
        _viewers.add(ctx)

def leave(ctx):
    with _lock:
        _viewers.discard(ctx)

def line(ctx, text):
    with _lock:
        others = [v for v in _viewers if v is not ctx]
    for v in others:
        v.state["news"] = text
        v.wake()

def update(ctx):
    ctx.show("News: " + ctx.state.get("news", ""))
```

`wake()` sends a tiny notification; the C64 asks for the update when it is
ready (also while its visitor is typing, without losing the typing).

## Coloured text in your app

Whatever you `ctx.show()` can carry the £ colour and reverse codes (see
"Text" in [pages.md](pages.md)), and so can what visitors type. The server
works out the colours and reverse when it sends the text. If you cut or line
up text yourself, use `station_text`, which doesn't count the codes:

```python
import station_text as text
text.length(s)          # characters on screen
text.fit(s, width)      # cut to width (codes kept)
text.wrap(s, width)     # lines; a line that carries on keeps its colour
text.plain(s)           # without the codes (logs, notices, lists)
```

Colours only show on text that fits in the box (an app that shows more than
fits should page through it itself, as the message boards do).

**PETSCII art** in text, on the C64 and the VIC-20 alike:
`text.petscii(line)` turns block characters (`█ ▄ ▀ ▌ ▐ ▖ ▗ ▘ ▝ ▙ ▛ ▜ ▟ ░ ▓`)
and lines (`─ │ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼`) into the C64's, and keeps the line's
spaces where they are (word wrapping leaves it alone). `text.raw(code)` is
one character that shows as that screen code (128 and up reversed): a
reversed letter on a block of art looks like a hole cut in it, which is how
the Pet page draws its pets' eyes on the VIC-20.

## Cursor lists

On a full-screen page the cursor keys and RETURN go to your app, so lists
can work like the menu: a highlighted bar moved with CRSR up/down, RETURN
to choose, and "Go back a page" / "Go to next page" entries when the list is
longer than the room you give it. The Chat, Notices and Admin pages work
this way.

```python
def show(ctx):
    items = [(name, f"#{name}") for name in channels]     # (value, text)
    lines = apps.cursor_list(ctx, "channels", items, ctx.height - 3)
    ctx.show("\n".join(["Channels", ""] + lines))

def key(ctx, key):
    chosen = apps.cursor_key(ctx, "channels", key)        # moves, turns pages
    if chosen is not None:
        ...                                               # RETURN on an entry
    show(ctx)
```

In menu mode (the visitor pressed <-), the menu has the cursor keys,
so the same list comes out numbered instead: 1-9 chooses, and + and - turn
the pages. `cursor_key` handles both; `apps.cursor_keys(ctx)` says which
keys it wants right now, and `apps.cursor_hint(ctx)` gives "RETURN" or
"1-9" for your key hints.

The cursor and page are kept in `ctx.state["channels"]`;
`apps.cursor_reset(ctx, "channels")` starts it at the top again. The bar is
a reversed line (`apps.REVERSE`), so it looks best on a page without a
background.

**Key hints.** `apps.key_lines(ctx, ["R reply", "Q quote", "B back"])` gives
the hints for the bottom of a screen as a list of rows: one row where they
fit ("R reply  Q quote  B back"), more on a narrow screen (the VIC-20's 20
columns), never splitting a hint. Count its rows when you share out the
screen, so nothing gets cut off there.

An item `apps.GAP` is an empty row between groups (the notices panel puts
one between the notices and its menu), and `(None, text)` is a row of text
the cursor can't land on (the polls put a result bar under each answer).
Neither gets a number in menu mode. Start each item's text with a space:
in menu mode its number takes that space.

## Notices

A notice tells someone something wherever they are on the site: new mail,
a game invite, a mention. They get a badge in the top left corner for a few
seconds and a short sound, and read it on the notices panel (F4, or its menu
entry). Send one with `station_notify.py`:

```python
import station_notify as notify

def key(ctx, key):
    if key == "i":
        notify.send("bob", "invite", f"{ctx.user} invites you to Blackjack",
                    sender=ctx.user, page="35-games/10-blackjack", expires=300,
                    data={"table": 3})
```

"Go there" on the notices panel opens the page and hands `data` to its app
as `ctx.arrival`, so Blackjack can seat bob at table 3 straight away.

| | |
|---|---|
| `notify.send(name, kind, text, sender=None, page=None, key=None, expires=None, sound=True, data=None)` | kind: `mail`, `invite`, `chat`, `note`, `friend`, `board`, `poll`, `page`, `files`, `pet` or `admin` (each has its own icon, colour and sound). `page`: the page it is about, as its folder path under `pages/`; the panel offers to go there. `key`: a new notice with the same key replaces the old one. `expires`: seconds (default: the kind's) |
| `notify.pending(name)` | the waiting notices, newest first (`.id`, `.kind`, `.text`, `.sender`, `.page`, `.data`, ...) |
| `notify.clear(name, kind=None, key=None, page=None, id=None)` | remove notices: all, or those that match |

Notices live in the server's memory: a restart forgets them. For something
that must last, keep it in your own table and add the notice again when its
owner logs in, with a function in `app.py`:

```python
def notices_at_login(db, user_id, name):
    ...   # e.g. count unread letters, then notify.send(name, "mail", ..., key="mail-unread")
```

The Mail page does both: a notice for each letter (unless the recipient is
reading their mail), one for unread letters at login, and opening Mail clears
the mail notices.

`on_login(db, user_id, name)` in `app.py` is called the same way, for an app
that just wants to know someone logged in (Last callers counts calls with
it). Both run whether or not the visitor is on your page, so don't use
`ctx` there.

**Your app and notices:**

- `WAKE_ON_NOTICE = True` in `app.py`: `update(ctx)` runs when a notice
  arrives for this visitor, so you can show it your own way (a game in tile
  mode, for example) with `notify.pending(ctx.user)`.
- `NOTICE_BADGE = False`: no badge on your page (the sound still plays).
- The badge uses sprite 7 and shape slot 15 (site.toml `[notify]`). Games get
  sprites 0-6 and 7 shapes; a game that shows sprite 7 anyway gets no badge.
- F4 parks your app: it is neither left nor paused, and F4 again (or B on the
  panel) brings the visitor back. Then `resume(ctx)` runs if you have one,
  else `update(ctx)`; the panel replaced your graphics, so games should
  redraw in `resume`. If the visitor goes elsewhere from the panel, your app
  is left (or paused, if it is resumable) as usual.
- `ctx.go("35-games/10-blackjack", data)` opens another page after your handler (the
  panel uses it for "go there"); that page's app gets `data` as
  `ctx.arrival`. `ctx.go_back()` and `ctx.came_from` are for the panel. On an intro app (site.toml `[intro]`), `ctx.go_back()` goes on to
  the site.

## Friends and blocking in your app

`station_social.py` holds profiles, friends and blocks (see "Profiles,
friends and blocking" in hosting.md). Anything that lets one visitor reach
another (a message, an invite, a challenge) should check blocks first, and
anything that asks the visitor to choose someone should offer friends first:

```python
import station_social as social

problem = social.may_contact(ctx.db, ctx.user, name)    # None, or a short reason
if problem:
    return ctx.show(problem)

names = social.suggestions(ctx.db, ctx.user)    # friends online, then others online
ctx.ask("Invite who? " + social.numbered(names), 16)   # "1 alice  2 bob ..."
...
name = social.pick(names, text)                 # in line(): a number or a name
```

| | |
|---|---|
| `social.may_contact(db, sender, recipient)` | `None` if allowed, else "Unblock name first." or "name has blocked you." |
| `social.suggestions(db, me, online_only=True, others=True, limit=9)` | names to offer: friends online, then (`online_only=False`) friends offline, then (`others`) everyone else online; never me, never anyone blocked either way |
| `social.numbered(names)` / `social.pick(names, text)` | "1 alice  2 bob" for the screen; the name for a typed number (or the text itself) |
| `social.is_friend(db, a, b)`, `social.friend_names(db, name)` | friendship (names in lower case) |
| `social.friends_first(db, me, names)` | the same names, friends first |
| `social.has_blocked(db, a, b)`, `social.between(db, a, b)` | a blocked b; either blocked the other |

Someone's profile picture can be shown in your own full-screen app too
(4 sprites, 48x42 pixels):

```python
import station_pictures as pictures
choices = social.picture(ctx.db, name)          # None: no picture
if choices:
    pictures.draw(ctx.game, pictures.compose(choices), x, y, first=0)  # sprites 0-3
...
pictures.hide(ctx.game, first=0)
```

To open someone's profile from your app: `ctx.go("12-notices", {"profile":
name})`. Mail takes `ctx.go("30-communication/10-mail", {"to": name})` to start a letter.

## Chat in your app

The chat engine (`station_chat.py`) runs the Chat page's channels and can
give a game its own chat room. A game room never appears in the Chat page's
channel list; players and spectators reach it only through the game. The
player who opened the room moderates it (`/kick`, `/mute`, `/ban`...), and
so do owners and moderators with `chat.mod` or `chat.admin`.

```python
import station_chat as chat

def enter(ctx):
    room = chat.game_room(f"blackjack:{table}", f"Blackjack table {table}",
                          host=table_host, page="35-games/10-blackjack", on_kick=kicked)
    chat.enter(ctx, room)                     # returns why not (banned), or None

def line(ctx, text):                          # the visitor typed in the chat strip
    note = chat.post(ctx, chat.current(ctx), text)   # a message or a /command
    if note == chat.LEFT:
        ...                                   # they typed /leave: hide the chat
    elif note:
        ...                                   # show the note somewhere

def update(ctx):                              # woken: something new was said
    room = chat.current(ctx)
    if room:
        for i, text in enumerate(chat.view(ctx, room, 3, 40)):
            ctx.game.text(0, 22 + i, text.ljust(40), "white")

def kicked(name, by, reason):                 # someone was kicked from the room:
    ...                                       # take them out of the game too, if you like

def leave(ctx):
    chat.leave(ctx)
```

| | |
|---|---|
| `chat.game_room(key, title, host, page=None, on_kick=None)` | the room for this game (made once, the same room after that) |
| `chat.enter(ctx, room)` / `chat.leave(ctx)` | in and out (a visitor is in one room at a time) |
| `chat.post(ctx, room, text)` | a message or a `/command`; returns a short note for the visitor, `chat.LEFT` if they left, or `None` |
| `chat.view(ctx, room, rows, width)` | the newest lines this visitor may see, wrapped to `width` |
| `chat.system(room, text)` | a line from the game ("Dealer wins") |
| `chat.take_note(ctx)` | a message for the visitor: kicked, room closed |
| `chat.close(room, reason)` | end the room (when the game ends) |

Whether being kicked from the chat also takes someone out of the game is up
to your game: do it in `on_kick`. Everyone must be logged in to talk.

## Games with several players

Blackjack (`pages/35-games/10-blackjack`) is the worked example: tables for three
players and the dealer, spectators, invites, table chat, timers and a
weekly leaderboard. The pieces it uses:

- **Shared state** in module-level variables (the tables), guarded by one
  `threading.RLock`; every handler takes it.
- **A timer thread** of its own, ticking once a second: it locks bets and
  stands players whose time is up, then wakes everyone at the table
  (`ctx.wake()`), and pushes the countdown with `ctx.push_text()`.
- **Each visitor draws their own screen** from the shared state: the app
  remembers what it last drew for each visitor and draws only what changed,
  stopping before a reply's 1 KB of script fills up and waking the visitor
  for the rest.
- **Its own database connection** (`apps.Database()`), used under the lock,
  because the timer thread can't use a visitor's `ctx.db`.
- **A chat room** (`chat.game_room`) for the table, and `on_kick` to take a
  kicked player off the table.
- **`ctx.box()`** for a big welcome screen and a small message box under the
  table, and **invites** with `data={"table": id}` and `ctx.arrival`.

## Resumable games

A solo game can keep its state while the visitor looks at other pages:
set `RESUME = True` in `app.py` (or `resume = true` in `page.toml`). Leaving
the page then calls `pause(ctx)` and keeps `ctx` (`ctx.state` and all);
coming back calls `resume(ctx)` (or `enter`), which should draw everything
again. Leave it off for games other people depend on (multiplayer): then
leaving calls `leave(ctx)` and their place can go to someone else.
Disconnecting always ends a paused game with `leave(ctx)`.

## Background apps

An app can keep running after its visitor leaves the page, until they log
out or hang up: a pet that needs feeding, a stock ticker, a slow game. Give
`app.py` a `tick(bg)` handler (and `TICK = 60`, the seconds between ticks;
10 at least), and let the visitor choose: `ctx.keep_running()` starts it,
`ctx.keep_running(False)` stops it, `ctx.kept_running` says whether it runs.
`keep_running()` returns `None`, or why not (not logged in, or already
`max_apps` running: site.toml `[background]`, 2 by default). Nothing runs
in the background unless the visitor asked for it.

`tick(bg)` can't draw (the visitor is elsewhere). It gets:

| | |
|---|---|
| `bg.user`, `bg.role` | the member it runs for |
| `bg.db`, `bg.config`, `bg.folder`, `bg.log(text)` | as in `ctx` (one database connection shared by all background ticks) |
| `bg.state` | a dict kept while it runs |
| `bg.page` | its page, for a notice: `notify.send(bg.user, "pet", "Fluffy is hungry!", page=bg.page)` gives the notice a "go there" back |
| `bg.here` | `True` while the visitor is on the app's page (its normal handlers run too): skip the notices then |
| `bg.stop()` | stop running in the background |

An optional `stopped(bg)` runs when it stops. A tick that raises three
times in a row stops it. The notices panel lists the apps a visitor keeps
running, and RETURN on one stops it (`ctx.running_apps()`,
`ctx.stop_running(page)`). The Pet page (`pages/35-games/20-pet`) is the
example.

## Editing app.py while the server runs

The server notices when an app.py changes and loads the new version for
the next visitor. Anything the old version kept in memory (open game
tables, lists of who's on the page) stays with the old one, so by default
the new version starts fresh, and the people already on the page carry on
with the old code until they leave.

To carry on instead, give app.py a **reload hook**:

```python
def reload(old):
    """The new version takes over from the old module."""
    global _lock, _tables
    _lock, _tables = old._lock, old._tables

def retire():
    """The old version, once the new one has taken over: stop threads."""
    _stop.set()
```

Then everyone on the page, paused games and background ticks move to the
new code at their next key or update. If `reload()` raises, it's logged,
the old version carries on for those using it and the new one starts
fresh. Objects the old code made (a `Table`, say) keep the old code's
methods until they're replaced, so share the old lock and the old
collections rather than building new ones beside them. Blackjack and the
Pet have the hook; the chat's rooms live in `station_chat` and survive
anyway.

## Games

`ctx.game` collects drawing, animation and sound steps; they are sent with
the reply and the C64 plays them in order. Coordinates are characters
(x 0-39, y 0-24) for tiles and text, and pixels (x 0-319, y 0-199) for
sprites. Colours are names or 0-15.

```python
g = ctx.game
g.clear()                                   # an empty game screen
g.multicolor("white", "black")              # optional: 4-colour tiles
g.tile("heart", ["........", ".XX..XX.", "XXXXXXXX", "XXXXXXXX",
                 ".XXXXXX.", "..XXXX..", "...XX...", "........"])
g.put(5, 3, ["heart", "heart"], "red")      # tiles (and/or text) in a row
g.text(1, 0, "Dealer", "white")             # text
g.fill(0, 0, 40, 2, " ", "white")           # a rectangle of one tile or character
g.put_codes(0, 5, b"\x08\x09", "white")     # raw screen codes (128-255 reversed)
g.room()                                    # bytes still free in this reply's script
g.shape("chip", rows_or_png)                # a sprite shape
g.sprite(0, "chip", 100, 50, "yellow")      # show sprite 0
g.move(0, 200, 120, frames=20)              # glide it (the C64 does the moving)
g.wait(20)                                  # pause, 1/60 s per frame
g.hide(0)
g.sound("deal", "deal.sfx")                 # into the C64's sound bank
g.play("deal")
```

| Method | What it does |
|---|---|
| `clear(color="white")` | empty game screen (spaces in that colour); redraws the text box and menu over it |
| `colors(border, background)` | screen colours |
| `multicolor(c1, c2)` / `multicolor(False)` | multicolour tiles on/off |
| `tile(name, rows)` | define or redefine a tile: 8 rows of 8 (`X` on, `.` off), or for multicolour 8 rows of 4 (`.` background, `1`/`2` the `multicolor()` colours, `3` the cell's own colour). Returns its character number |
| `put(x, y, items, color)` / `text(...)` | tile names and/or text in a row |
| `fill(x, y, w, h, item, color)` | a rectangle of one tile or character |
| `shape(name, rows=None, png=None, multicolor=False, mc1, mc2, data=None)` | a sprite shape from 21 rows of text (24 wide; multicolour 12 wide with `.123`), a PNG (24x21, or 12x21 multicolour), or its 63 bytes (`data`) |
| `sprite(n, shape, x, y, color, multicolor=False, wide=False, tall=False, behind=False)` | show sprite n (0-7) at pixel x, y (top left) |
| `move(n, x, y, frames=20)` | glide sprite n there in about that many frames |
| `hide(n)` | hide sprite n |
| `sprite_colors(c1, c2)` | the two colours all multicolour sprites share (`1` and `3` in a shape); also turns every sprite off, so call it first |
| `sound(name, "file.sfx")` | put a sound effect into the C64's bank |
| `play(name)` | play it |
| `wait(frames)` | pause the script (sprites keep gliding) |

Good to know:

- **Redefining a tile changes it everywhere it is shown at once.** That is how
  a card turns over in blackjack: redefine the "back" tiles as the face.
- Text and hi-res tiles stay sharp on multicolour pages, but must use
  colours 0-7.
- Game drawing goes into a game layer (the background buffer), so the help
  screen and redraws keep the game's picture. A page's background picture
  stays underneath if the page has one; otherwise the first drawing clears
  the screen.
- Limits per game: sprites 0-6 and 7 sprite shapes (sprite 7 and the last
  shape slot are the notice badge's), 16 sounds, and the characters the text,
  menu and background don't use.
- The C64 takes up to 1 KB of script per reply. On a page with `[[sprite]]`
  entries of its own, the reply that opens the page also carries those,
  about 75 bytes each. Draw a big scene over several steps: one row per key
  press, say, or part in `enter` and the rest after a `wake()`.
- Tiles, shapes and sounds are sent once and remembered; after the visitor
  has been on other pages they are sent again automatically when used.
- Keys pressed during an animation are dropped when it ends.

## Apps and modules

A page can be an app and have a module (see [Writing modules](modules.md)).
They can talk:

- **Module to app:** the module calls its `REQUEST` service with some text;
  the server calls `module(ctx, text)`, and the reply is handled like a key
  press (show, ask, play, draw).
- **App to module:** `ctx.module_send(offset, data)` sends bytes into the
  module's data area at `offset`; the module's data hook is told after the
  reply. The server checks the bytes fit.
- `ctx.module_allowed` says whether the visitor allowed modules this visit,
  so the app can explain what is missing if they said N. (The client asks
  once, as the visit starts; until then it's `None`.)
- **A module only when it's wanted:** `ctx.load_module("x.prg", keep=True,
  about="...", away=b"...")` sends a module from the page folder or
  pages/_shared with this reply, instead of one named in page.toml (the
  Doors page sends wide80 only to members who turn the wide screen on).
  It starts after the reply. Before the visitor has answered "Allow?" it
  waits, and goes with the first reply after their Y (the answer wakes
  the app, so `update(ctx)` runs either way). Modules that apps load
  should be listed in their page.toml, `uses_modules = ["x.prg"]` (or be
  named in app.py as "x.prg"), so the Modules page can say which pages use
  them. Its data hook
  only hears about data from the next reply on: send that from
  `update(ctx)`, once `ctx.module_name` names it. `keep` keeps it loaded on
  the next pages while they leave its memory free (the notices panel);
  `away` is written at the start of its data area on each of those pages
  (to switch itself off there). `parts=["x_gfx.prg"]` sends more of it in
  other areas (see [Writing modules](modules.md#modules-in-parts)).
  `ctx.unload_module()` removes it. On the VIC-20 it must be a VIC-20 module
  (`SNV1`).

**Transfers:** `ctx.start_transfer(t)` hands the line to a module that
moves a file (a `station_transfer` `Download`, `DiskWrite` or `Upload`)
with this reply. Until the module sends `E` the server answers its frames
instead of reading lines; `t.on_end(result, message)` is called then, and
the module's `XF END` request reaches `module(ctx, text)`. The Files page
(`pages/36-files/app.py`) shows the whole flow. The web client has no
modules: there the Files page uses `ctx.send_file()` and `ctx.ask_file()`
instead.

**Pictures and music:** `ctx.picture(path)` shows a Koala or PNG picture
(converted like a page's picture), and `ctx.music(path, song)` plays a
SID tune; `ctx.music(None)` stops it.

Modules in the background area can't go on app pages (games draw there).
