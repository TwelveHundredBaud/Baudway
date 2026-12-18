# Hosting a Baudway site

This guide is for whoever runs the server: installing it, the site settings,
the help screen, the database for app pages, and building the C64 client.

## What you need

- A computer that stays on: Linux (the guide uses Ubuntu) or Windows.
- **Python 3.11 or newer.** The server stops with a message on older versions.
  Ubuntu 24.04 comes with a new enough Python; Ubuntu 22.04's Python 3.10 is
  too old. Check with `python3 --version`.
- No extra Python packages for plain pages. PNG files are decoded by
  `station_gfx.py` itself.
- For accounts and for app pages that keep data (guestbook, mail, chat):
  MariaDB and PyMySQL, see [The database](#the-database).
- A port C64s can reach: 6400 by default. Open it in the firewall, and forward
  it in your router if visitors come from outside your network.

## Files on the server

Keep these together in one folder:

```
station_*.py          (all of them: server, apps, gfx, modules, users, admin,
                       notify, chat, social, pictures, text, doors, transfer,
                       websocket, saver, telnet)
simplenet_*.py        (stand-ins from before the rename to Baudway: pages
                       and services that use the old names keep working)
site.toml             help.txt  help_vic20.txt
database.toml         (for accounts and app pages)
pages/                (one folder per page, see pages.md)
doors/                (for door games)
```

The server doesn't need `client/`, `modules/`, `tools/`, `release/` or
`docs/`; `web/` goes on the web server (see
[WebSockets](#websockets-the-web-client)).

## Running the server

```
python3 station_server.py
python3 station_server.py -n 127.0.0.1 -p 6401
```

| Option | Meaning | Default |
|---|---|---|
| `-n`, `--network ADDRESS` | address to listen on | `site.toml` `[server] host`, `0.0.0.0` (all) |
| `-p`, `--port PORT` | port to listen on | `site.toml` `[server] port`, `6400` |

At start it prints how many pages it found and the address it listens on.
Every connection and request is logged with the visitor's address, for
example `('192.168.1.40', 50122) GET 3`. Problems with a page (a picture that
doesn't fit, a missing file, a module that can't be sent) are logged too, and
the page is shown without the part that failed. Press Ctrl+C to stop.

**Edits show up without a restart.** The site settings and pages are read
again each time a C64 connects, and an app's `app.py` is reloaded when it
changes. Restart only after changing the server's own `.py` files or the
`[server]` section of `site.toml`.

### Keeping it running (Linux, systemd)

To start the server at boot and restart it if it stops, run it as a systemd
user service of the account that owns the Baudway folder. That account
then starts and stops it without sudo.

Once, from an admin account, let that account's services run without anyone
logged in (replace `bob` with the account):

```
sudo loginctl enable-linger bob
```

Then, logged in as that account (directly, e.g. over SSH; `su` and `sudo -u`
won't do for `systemctl --user`), create `~/.config/systemd/user/baudway.service`:

```
[Unit]
Description=Baudway Station

[Service]
WorkingDirectory=%h/Baudway
ExecStart=/usr/bin/python3 -u %h/Baudway/station_server.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true

[Install]
WantedBy=default.target
```

(`%h` is the account's home folder; `-u` sends log lines out straight away.)
Then `systemctl --user daemon-reload` and `systemctl --user enable --now baudway`.

| | |
|---|---|
| `systemctl --user restart baudway` | after changing the server's own `.py` files or `site.toml`'s `[server]` section (pages and apps don't need it) |
| `journalctl --user -u baudway -f` | watch the log |
| `journalctl --user -u baudway --since "15 min ago"` | the last 15 minutes |

### Chasing bugs

- `debug = true` in `site.toml`'s `[server]` section (then restart) adds
  `debug:` lines to the log: what every reply contained (`reply to GET: B
  2203, L 151, T 498`), each notification sent or held back, each POLL, and
  each app handler called. Turn it off again afterwards; it is chatty.
- A crash while answering the C64 is always logged in full (`server error
  while answering ...`), and that visitor is disconnected.
- If the server seems stuck (a visitor's C64 waits and the log shows no reply),
  make it print what every thread is doing right now, without stopping it:
  `systemctl --user kill -s USR1 baudway`, then look at the log.

### Behind a proxy

The server can sit on a machine at home while a small cloud server (a VPS)
takes the public connections and passes them on, over WireGuard say. Passed
on the usual way, every visitor would seem to come from the VPS, and
everything that goes by address (blocking an address from making accounts,
the addresses the Admin page shows) would treat them all as one. The PROXY
protocol fixes that: the proxy starts each connection with a line saying who
the visitor really is, and Station uses that address.

In `site.toml`'s `[server]` section, list the proxy's address as Station
sees it (here the VPS's WireGuard address):

```toml
proxy_from = ["10.0.0.1"]
```

Connections from those addresses must start with the PROXY header (version
1 or 2); one without it is closed and logged. Everyone else connects as
usual, and can't pretend to be someone else: only the listed addresses are
believed. The log shows `connect (via 10.0.0.1)` for visitors who came
through the proxy.

On the VPS, nginx passes the connections on (`sudo apt install nginx
libnginx-mod-stream`), with this at the end of `/etc/nginx/nginx.conf`
(outside the `http` block):

```
stream {
    server {
        listen 6400;
        proxy_pass 10.0.0.2:6400;     # the server machine's WireGuard address
        proxy_protocol on;            # the visitor's address first
        proxy_timeout 1h;             # (default 10 minutes of quiet)
    }
}
```

Then `sudo nginx -t` and `sudo systemctl reload nginx`. (HAProxy works too:
`send-proxy` or `send-proxy-v2` on the server line.)

- Let only the VPS reach the server's port on the home machine (the
  WireGuard address), so nobody goes around the proxy.
- Block an address on the VPS's firewall, where the real addresses arrive:
  `sudo ufw insert 1 deny from 203.0.113.7` (`insert 1` puts it before the
  rule that lets everyone in). To lift it: `sudo ufw delete deny from
  203.0.113.7`, or `sudo ufw status numbered` and `sudo ufw delete N`. Don't
  block addresses on the server machine: every visitor reaches it from
  the proxy's address.
- Released clients get the VPS's public address or name (see
  [Building the client](#building-the-client)).

### WebSockets (the web client)

Browsers can't make plain connections, only WebSockets. With
`websocket_port` set in `[server]` (6401, say; restart the server after
setting it), Station also listens there, and a browser that connects is
served just like a C64. Let only the proxy reach that port, as with 6400.

The proxy takes `wss://` (WebSocket over HTTPS) from browsers and passes it
on. In nginx it goes in an `http` server, next to the website, for example
`/etc/nginx/sites-available/bbs`:

```
server {
    server_name bbs.example.net;
    root /var/www/baudway-web;              # the web client's files
    location /ws {
        proxy_pass http://10.0.0.2:6401;      # the server machine's WireGuard address
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header X-Real-IP $remote_addr;   # the visitor's real address
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
    }
}
```

Copy the web client (the `web/` folder: `index.html`, `commuter.js`,
`font.js`, `sid.js`) into the `root` folder. Link the site into `sites-enabled`,
`sudo nginx -t`, reload, and get its certificate with
`sudo certbot --nginx -d bbs.example.net`. Then open `https://bbs.example.net`
in a browser. (For testing without nginx, open `index.html` with
`?ws=ws://address:6401` after it.) Visitors can press B on its start screen
to pick a modem speed (300 to 38400 baud, or unlimited) and watch pages
arrive the way they would on a real modem; a link can set it too, e.g.
`https://bbs.example.net/?baud=2400`. V there switches between PAL and NTSC
(the colours, and which machine the server tunes sounds for); in a link,
`?video=ntsc`. S turns sound off or on. (Sound needs the page on HTTPS, or
on the same machine: browsers only allow it there.) The same name can
still be dialled on port 6400 by C64s: the web and the modems use different
ports.

Station believes `X-Real-IP` only from the addresses in `proxy_from` (from
anyone else it's ignored), so bans and blocks work for web visitors too. The
log shows them as `connect (web, via 10.0.0.1)`.

## site.toml

Every setting is optional; missing ones use the defaults shown. Colours are
names: `black, white, red, cyan, purple, green, blue, yellow, orange, brown,
light_red, dark_grey, grey, light_green, light_blue, light_grey`. Frame styles:
`none, lines, solid, checker`, or your own (see "Frames" in
[pages.md](pages.md#frames)). `x, y, w, h` are in characters on the 40x25
screen and include the frame.

```toml
[server]
host = "0.0.0.0"
port = 6400
idle_minutes = 30      # disconnect visitors who send nothing this long (0 = never)
debug = false          # true: extra log lines, see "Chasing bugs" above
websocket_port = 0     # e.g. 6401: WebSockets for the web client (0 = off)
# proxy_from = ["10.0.0.1"]   # see "Behind a proxy" above

[screen]
background = "black"
border = "dark_grey"
# background_image = "space.png"   # in pages/_shared: for pages without their own

[box]                  # where page text is shown
x = 1
y = 1
w = 38
h = 15
style = "lines"
frame = "light_blue"
text = "white"

[menu]                 # one page per row
x = 1
y = 17
w = 38
h = 7
style = "solid"
frame = "blue"
text = "light_grey"
highlight = "yellow"
# back = "< Back"      # first entry of every sub-menu
# more = "More"        # last entry when a menu has more pages than fit

[sound]
# music = "demo.sid"   # in pages/_shared/sid: plays on pages without music of their own
# song = 1

[intro]
# pages = ["05-intro", "44-oneliners"]   # screens shown once at connect, before
                       # the menu (see "The intro" below; empty = straight to the menu)

[text]
color_module = ""      # coloured text on every page: see "Coloured text" below

[modules]              # the "Allow?" question: see "Modules" below
# about = "..."        # the lines under it (default: a few words and the Modules page)

[notify]               # notices: see "Notices" below
page = "12-notices"    # the page F4 opens (folder path under pages/)
sprite = 7             # the badge's sprite (games get the others), and
slot = 15              #   its shape slot
x = 0                  # where the badge goes, in screen pixels (top left); a page
y = 0                  #   can have its own ([notify] x/y in its page.toml), and an
                       #   app can move it for a while (ctx.badge_at)
seconds = 4            # how long it stays
repeat_sound = 20      # seconds before the same kind of notice sounds again

[vic20.box]            # the VIC-20 client's layout (22x23): see docs/vic20.md
```

The text box and menu must fit on the screen (at least 3x3 each); the server
won't start if the site's layout doesn't fit, and ignores a page's layout
change that doesn't fit (it logs why). The menu scrolls when there are more
pages than rows.

**The idle timeout.** The C64 sends a keep-alive every two minutes or so while
it sits on a page, so `idle_minutes` only catches lines that went dead
without hanging up.

**The site background.** `[screen] background` is the screen colour and
`border` the border colour, for every page that doesn't set its own.
`background_image` is a 320x200 PNG (in `pages/_shared`, or next to
`site.toml`) shown behind the text box and menu on every page that has no
picture of its own. A page keeps its own picture if it has a `background.png`
or a `background_image` setting, and `background_image = "none"` in a page
turns the site picture off there. A sub-menu can set `[screen]
background_image` in its `page.toml` to give its pages a different one.
The picture is drawn in the screen colour plus one other colour per 8x8
block, so it follows each page's `background` colour. See "Backgrounds" in
[pages.md](pages.md) for how pictures are converted and when they are sent.

## Coloured text

Text can be coloured and highlighted with codes that start with the £ key:
£1 to £8 for the CTRL colours, £ with shift+1 to 8 for the C= colours, £)
back to normal, £9 and £0 for reverse on and off, ££ for a £ (see "Text" in
[pages.md](pages.md)). Visitors can type them anywhere they type: posts,
mail, chat, notes, their profile. They only last to the end of a line.

Reverse needs nothing extra. Colours need a module that colours the
characters the server lists after the client has drawn the text. Out of the
box only the message boards have one: their own module
(`modules/boardedit`, see [Modules](modules.md#the-boards-editor)) shows the
colours in posts and lets visitors write posts on the C64. Build it once:

```
cd modules/boardedit
java -jar KickAss.jar boardedit.asm -o ../../pages/_shared/modules/boardedit.prg
```

For colours on every page, there's the colour module, a 96-byte module
(`modules/colortext`), handy for game text too. Build it once:

```
cd modules/colortext
java -jar KickAss.jar colortext.asm -o ../../pages/_shared/modules/colortext.prg
```

and set `color_module = "colortext.prg"` under `[text]` in site.toml
(it's empty by default). Then the
server sends it with every page that has no module of its own, and it stays
loaded from page to page. It uses the low area, which is free on every page.
The visitor is asked "Allow?" once, as the visit starts; a visitor who says
no sees the text in the box's colour (reverse still works). A page with a
module of its own (the sample player) replaces it there, and the next page
brings it back. Leave `color_module` empty for colours only on pages with a
module that shows them (the boards). If the file isn't
there yet, the log says so once and pages just show without colour.
`color_about` is the line the Modules page shows to explain it ("It shows
the coloured text on this site.").

## Modules

Modules (machine code a page sends to the C64, see
[Writing modules](modules.md)) run only after the visitor allows them. The
client asks once a visit, its own question, as the visit starts: after the
first page, or after the intro's last screen. Under it go a few lines from
site.toml:

```toml
[modules]
about = "They do things like coloured text, the boards' editor and sounds. For the details, read the Modules page in the menu: it can also turn them off again."
```

A visitor who says no gets every page without its module. The Modules page
(`pages/47-modules`, full screen: CRSR scrolls, SPACE goes a screenful on)
lists the site's modules (what each does, who made it, the pages that use
it) and has the switch: M turns them off for the rest of
the visit, or back on, which brings up the client's question again (only
the visitor's Y turns modules on; the server can't). Put a module's
description and author in its page's `[module]` (`about`, `author`) or, for
shared ones, in `pages/_shared/modules/modules.toml`.

Clients from before this change (no `V2` in their `HELLO`) still ask when the
first module of the visit arrives, and can't be asked again in the same
visit.

## The screen saver

After a few minutes in which a visitor sends nothing but keep-alives, the
server shows a screen saver: by default a logo bouncing round a black
screen, changing colour at each edge. The server keeps the time; the client
needs nothing for it.

**The savers** are folders in `pages/_shared/savers`, one each, and members
choose theirs on their profile (F4, Your profile: T for the time, S for the
saver). Two come with Baudway: the Baudway logo (a new colour at each
edge) and the same logo changing colour all the time. A saver's folder has a
`saver.toml` and its logo:

```toml
title = "My BBS logo"        # what members see on their profile
about = "Our logo, a new colour at each edge."
author = "Sysop"
logo = "logo.png"            # any PNG in this folder
colours = "edge"             # a new colour at each edge, or "moving": all the time
# module = "mysaver.prg"     # a saver of your own (see below)
# vic20 = "myvicsaver.prg"   # and the VIC-20's (default saver_vic20.prg)
```

To add one, copy a folder, change the name, put your logo in it and edit
`saver.toml`. The logo's shape is what isn't background (transparent
pixels, or without transparency the corners' colour); if it's bigger than
eight sprites hold (96 x 42, 48 x 84 or 192 x 21 pixels) it's scaled down.
The server makes the sprites from it each time it changes
(`station_saver.py`).

site.toml says what guests (and members who haven't chosen) get:

```toml
[saver]
minutes = 5                  # 0: off (members can still turn theirs on)
default = "baudway"          # a folder in pages/_shared/savers
```

On a C64 a saver is a module (the bouncing logo is
`pages/_shared/modules/saver.prg`, built from `modules/saver`), sent with an
update when it's due and taken away as soon as anything comes from the C64
(any key). So it only comes for visitors who allowed modules, and not while
they're typing an answer, or on a page whose own module is busy (the colour
module is put back afterwards). Notices and other news wait while it shows.
The web client has its own bouncing logo (a saver with a module of its own
shows the default saver's logo there). On a VIC-20 the saver is
`pages/_shared/modules/saver_vic20.prg` (built from
`modules/saver/saver_vic20.asm`): the VIC-20 has no sprites, so the logo
becomes up to 23 characters of its own (the server makes them from the
same PNG, squeezed sideways for the VIC-20's wide pixels) and moves a
character at a time; it keeps a copy of the screen and puts it back.

**A saver module of your own** (`module = "mysaver.prg"`, in the saver's
folder or `pages/_shared/modules`): start from `modules/saver/saver.asm`.
It must be in the vic area ($5000-$57FF), put back everything it changes in
`stop` (VIC registers, sprite pointers, SID), and send `MOD SAVER END` with
`REQUEST` from its key code (the server also takes it away on any other line
from the C64). If the saver has a logo, the module gets it in its data area:
64 bytes of layout (sprites, colour mode, width, height, each sprite's
offset) and then the sprite shapes, 64 bytes each.

The VIC-20's (`vic20 = "myvicsaver.prg"`): start from
`modules/saver/saver_vic20.asm`. It can use any VIC-20 module area; its
data is the logo as characters (width and height in characters, the
colour mode, then 8 bytes for each character, row by row: at most 23).

## The intro

`[intro] pages` in site.toml lists page folders to show once when a visitor
connects, before the menu, one screen after another; guests see them too.
`pages = ["05-intro", "44-oneliners"]` shows a title screen, then the
one-liners. (`page = "05-intro"` still works for a single screen.) Give an
intro page `hidden = true` so it isn't also in the menu, and usually
`fullscreen = true`. It can have everything a page has: a background, music,
a sound, sprites, a picture.

- A **text screen** (`text.txt`) goes on to the next screen with any key.
- An **app screen** (`type = "app"`) decides itself: `ctx.go_back()` goes on,
  e.g. after RETURN or when an animation ends. `ctx.in_intro` tells the app
  it's on the intro (the one-liners then only show the wall).
- **Q** (or <-, or F4) on any screen skips the rest and goes to the menu.
- After the last screen, the menu.

`pages/05-intro` is an example: a box in the middle of the screen with a
welcome and "Any key: next   Q: skip to menu". Leave `pages` empty for no
intro.

## The help screen (help.txt)

F1 shows `help.txt` full screen. Edit it freely:

- lines of up to 38 characters (longer lines are wrapped),
- lines starting with `#` are notes for you and aren't shown,
- leading spaces are kept, so you can line things up,
- £ codes show as text: `££` is a £ sign, colour codes are left out.

Up to 23 lines fit on one screen. Longer help comes a screen at a time: the
last line of each says "F1 more (1/2)  Other keys: back", F1 shows the next
screen, and after the last screen F1 starts again at the first. A line of
just `---` starts a new screen where you want one. (With more than one
screen, a last line "Press any key to go back." is left out: the bottom
line says it.)

A page can have its own `help.txt` in its folder (a game's keys, say); it is
shown instead while the visitor is on that page. Without any `help.txt` the
server has a short built-in list of keys.

## The database

App pages that keep things between visits (the guestbook's entries, the chat
history) use MariaDB through `ctx.db`. Plain pages don't need it.

On Ubuntu:

```
sudo apt install mariadb-server python3-pymysql
sudo mariadb
```

In the MariaDB prompt (choose your own password):

```sql
CREATE DATABASE baudway CHARACTER SET utf8mb4;
CREATE USER 'baudway'@'localhost' IDENTIFIED BY 'choose-a-password';
GRANT ALL PRIVILEGES ON baudway.* TO 'baudway'@'localhost';
FLUSH PRIVILEGES;
EXIT;
```

Then copy `database.toml.example` to `database.toml` next to the server,
put the password in, and keep it private:

```
cp database.toml.example database.toml
chmod 600 database.toml
```

The server checks this when it starts. On Linux it warns in the log if other
users can read `database.toml`, or if it belongs to a different user than
the one running the server, and shows the command that fixes it; the server
starts anyway. (On Windows, where permissions work differently, it only
reminds you.)

```toml
[database]
host = "localhost"
port = 3306
user = "baudway"
password = "choose-a-password"
database = "baudway"
```

Apps make their own tables the first time they run. Each visitor gets their
own connection, opened the first time an app uses it and closed when they
disconnect. If the database is missing, an app page shows its error and the
log says what went wrong; the rest of the site keeps working.

## User accounts

Visitors can make an account on the Login page and log in with it. Guests
can open the pages marked `access = "guest"`; logging in opens the pages for
users (see [Groups and the Admin page](#groups-and-the-admin-page)).

- Accounts are in the MariaDB table `users`, made automatically the first
  time someone registers. So the database must be set up (see
  [The database](#the-database)) for logins to work.
- Passwords are never stored. The table holds a salted scrypt hash (Python's
  built-in `hashlib.scrypt`), which is deliberately slow to compute, so a
  copied table can't be cracked quickly.
- Typed passwords show as `*` on the C64, and the server log shows
  `LINE (hidden)` instead of them.
- Names: 3-16 letters, digits or `- _ .`, starting with a letter. Upper and
  lower case don't count as different (`Bob` and `bob` are the same
  account; it shows as it was registered). Some names are reserved: admin,
  administrator, guest, root, server, baudway, station,
  commuter, simplenet, sysop, system. Passwords:
  6-38 characters, not the same as the name.
- One connection per account: logging in where the account is already
  logged in closes the other connection ("... logged in somewhere else"). The
  newest wins, so a line that dropped without hanging up never locks anyone
  out of their own account.
- After 5 wrong passwords for a name within 10 minutes, that name can't log
  in until the 10 minutes are up. Each wrong password also makes that
  visitor wait a second.
- The rules and limits are at the top of `station_users.py`.

**The line isn't encrypted.** Anything typed on the C64, passwords
included, crosses the network as plain text, the same as telnet and the old
BBSes. The Login page asks visitors not to use a password they use anywhere
else; keep that advice if you change the page.

To remove an account, delete its row in MariaDB:
`DELETE FROM users WHERE name_key = 'bob';` (the name in lower case).
Do it after clearing out its mail (below), which needs the account's `id`.
Usually a ban (below) is the better tool: it keeps the record.

### Groups and the Admin page

There are four groups. Each can do what the ones below it can:

| Group | Who | May |
|---|---|---|
| owner | set on the server machine only | everything, always |
| moderator | users an owner promoted | what owners gave them, one permission at a time |
| user | logged in | open pages for users |
| guest | not logged in | open pages for guests |

**Owners** are made and removed only with a command on the server machine,
never from a C64, so a stolen moderator password can't touch them. In the
Baudway folder, after the account exists (make it on the Login page):

```
python3 station_admin.py role bob owner         # or moderator, or user
python3 station_admin.py roles                  # list owners and moderators
```

A change made this way takes effect the next time that person logs in.
Owner passwords cross the network unencrypted like all the others: use a
long one that isn't used anywhere else.

**The Admin page** (`pages/95-admin`, open to moderators and owners) does the
rest from a C64. It uses the whole screen; everything is chosen with the
cursor keys and RETURN, like the menu, and long lists have "Go back a page"
and "Go to next page" entries. In menu mode (after <-), the
entries are numbered instead and 1-9 chooses (+ and - turn the pages). The
letter shown next to an action works too, and X goes back.

- **Who's online:** everyone connected and the page they're on. Kick
  (disconnect, with a reason they see), ban, or stop new accounts from
  their address.
- **Bans:** bans in force, with who, when, until and why. Unban.
- **Accounts:** every account by name (owners, moderators and banned
  accounts marked), or **Find a name** with part of one; open one to ban or
  unban it or clear its profile (**C**: the picture, "about" and "where", for those with `profiles`). Owners also
  make users moderators (and back) and give or take each moderator's
  permissions.
- **Pages:** who may open each page; this wins over `page.toml` until set
  back (see [Making pages](pages.md#who-may-open-a-page)).
- **Action log:** every kick, ban, unban, role and permission change, page
  setting, block and closed report, with who did it, when and the reason.
- **New accounts:** close or open new accounts for everyone; the addresses
  blocked from making accounts, with reasons.
- **Reports:** reports from visitors about other visitors: who, about whom,
  where, why and what was said. Look up the account (to kick or ban), and
  close the report with what was done. Closed reports stay in a history.

**Permissions** (owners have all of them):

| Permission | Lets a moderator |
|---|---|
| `kick` | disconnect users and guests |
| `ban` | ban and unban accounts |
| `bans.view` | see the bans and their reasons (new moderators start with it) |
| `log.view` | read the action log (new moderators start with it) |
| `ips.view` | see IP addresses; owners only unless given |
| `pages` | change who may open each page |
| `registration` | close new accounts, block an address from making them |
| `reports` | read and close reports about users (new moderators start with it) |
| `profiles` | clear someone's profile picture and text (new moderators start with it) |
| `chat.mod` | moderate every chat room and game chat room |
| `chat.admin` | everything `chat.mod` can, plus making channels official (`/official`) |

Apps can add their own (the notices panel's `notices.all`, for example);
they appear in the same list. Moderators can only act on users and guests, never on
other moderators or owners.

**About bans.** A ban stops that account logging in, for some days or until
lifted, and disconnects it if it's online. The person can still come back
as a guest and see the pages open to guests. When banning you can also stop
new accounts from their address; it's a speed bump, not a wall, because
addresses are often shared or change. To keep an address out completely, use
the firewall: `sudo ufw insert 1 deny from 203.0.113.7` (on the proxy, if
the server is [behind one](#behind-a-proxy)).

**Reports.** Any logged-in visitor can report another: from that person's
profile on the notices panel, or from a note they sent (the note's text goes
with the report). The reported person isn't told.
Staff online who may see it get an admin notice straight away, and staff
who log in later get one for the open reports waiting. Reports about a
moderator or owner go only to owners, and nobody sees reports about
themselves. One person can send 3 reports an hour, and one open report
about the same person.

The tables (made automatically): `user_roles`, `user_permissions`,
`user_ips` (each account's last address), `bans`, `registration_blocks`,
`admin_log`, `page_access`, `admin_settings`, `reports`. Addresses are personal data:
the Admin page shows them only to owners and to moderators given `ips.view`.

### Page the owners

The "Page the owners" page (`pages/16-page-owners`, members only) lets a
member ask the people who run the site to come and talk: P, then a line
saying why (or "Page the owners" in the notices panel, F4, from anywhere).
Every owner gets a "Page" notice with a bell; R in the notices panel answers
with a note, G goes to wherever the member is when the owner presses it (a
game, the boards, the chat; the chat if they're offline). The page shows which owners
are online; one who isn't sees the page if they log in within
`keep_minutes` (60). Settings in its `config.toml`: `also_moderators` (page
the moderators too), `min_gap` (one page per member every 5 minutes) and
`chat_page`. Nobody who has blocked the member (or been blocked by them) is
paged.

### Last callers

The last callers page (`pages/42-callers`) lists who has logged in lately,
newest first: the call number, the name, the "where you are" line from their
profile, and when. Every login is a call, numbered from the server's first;
logging in again within `merge_minutes` (10) isn't a new one. Settings are in
`config.toml` there: how far back the list goes (`show`, 50; CRSR scrolls),
how many calls are kept (`keep`, 500; the numbers carry on) and
`show_location`. Put `"42-callers"` in `[intro] pages` and callers see it
when they connect (any key goes on, Q skips to the menu). Calls are in the
table `callers`, made automatically.

### One-liners

The one-liners page (`pages/44-oneliners`) is a wall of short messages from
the people who call, newest at the bottom, as on the old BBSes. Anyone can
read it; W writes a line (logged in), up to 70 characters. CRSR up/down (or
+ and -) scroll back. Someone looking at the wall sees a new line straight
away. Lines from people you've blocked don't show; X reports a line, and
moderators with `oneliners.mod` delete one with D (it goes in the action
log). Settings are in `config.toml` there: the longest line, the time
between one person's lines (2 minutes), how many lines are kept (200), and
`blocked_words`.

- **On the intro:** put it in `[intro] pages` and callers see the wall when
  they connect (read-only; any key goes on, Q skips to the menu).
- **At login:** the login page asks "Leave a one-liner? Y yes N not now D
  don't ask again" when someone logs in who hasn't left one in `ask_days`
  days (7; 0 never asks). Y opens the wall ready to type. D is remembered;
  A on the wall asks again. The login page's `config.toml` names the page
  (`oneliners_page`; empty turns the question off).

Lines are in the table `oneliners`, and the D answers in `oneliner_prefs`,
made automatically.

### Polls

The polls page (`pages/45-polls`) lists open polls first, then closed ones;
`*` marks polls you haven't voted in. A poll has a question and 2 to 9
answers; you vote by choosing one (one vote per account, guests can only
look), and the results show as bars with percentages (reverse spaces, so no
module is needed).

- **Who makes polls:** owners, and moderators an owner gives `polls.make`.
  With `members_may = true` in its `config.toml`, members can too, at most
  one every `member_wait_days` days (7).
- **The maker decides** how long a poll runs (up to `max_days`, 30; 0 keeps
  it open until it's closed), whether people can change their vote, and
  whether the results show before you vote.
- **C** closes a poll early and **D** deletes it: the maker, or anyone with
  `polls.mod` (that goes in the action log).
- **Notices:** a new poll tells everyone online (`notify_new`), and logging
  in tells you about open polls you haven't voted in (`notify_at_login`).
- **On the intro:** put `"45-polls"` in `[intro] pages` and callers see the
  newest open poll when they connect (read-only; its results only if the
  maker lets them show before voting). Any key goes on, Q skips to the menu.

Polls, answers and votes are in the tables `polls`, `poll_answers` and
`poll_votes`, made automatically.

### Message boards

The message boards page (`pages/30-communication/15-boards`) is a BBS-style board: boards,
threads in each board, posts in each thread. The boards are listed in
`pages/30-communication/15-boards/boards.toml`, each with a short name, a title, a line about
it, the lowest group that may read it and the lowest that may post (guests
can read the example boards; posting needs an account). Settings are in
`config.toml` there: posts of up to 40 typed lines, 30 seconds between one
person's posts, editing for 60 minutes after posting, 3 quoted lines.

- **Reading** is one post per screen. SPACE (or RETURN) reads on: the rest
  of a long post a screenful at a time, then the next post. The server only
  sends the part on screen. N and P go to the next and previous post, CRSR
  up/down scroll, B goes back. A thread opens at the first post you haven't
  read, and threads with unread posts have a `*` in the list.
- **Writing:** N in a board starts a thread (a subject, then the post), R
  replies, Q replies quoting the post, E edits your own post (for an hour),
  D deletes it. With the boards' module (`boardedit.prg`, see
  [Modules](modules.md#the-boards-editor)) the post is written on the C64:
  word wrap as you type, the cursor keys move anywhere, F7 (or CTRL+S)
  sends, RUN/STOP throws it away; `max_chars` (2000) is the longest post.
  Without it (no module, or the visitor said no to "Allow?") it's a line at
  a time: an empty line ends; then S sends, C carries on, U takes back the
  last line, L changes a line, D deletes one, I inserts one, X throws it
  away, and CRSR scrolls the numbered lines. Writing is always in
  full-screen mode. Posts can use the £ colour codes.
- **Notices:** everyone who posted in a thread gets a notice when someone
  replies, and an @name in a post tells that person; "go there" opens the
  post. At login you hear about threads you posted in that have new replies.
- **Blocking** folds away posts by people you've blocked (H shows one), and
  someone who blocked you can't be replied to in their own thread.
- **V** shows the poster's profile; **X** reports the post to the moderators
  with its text.
- **Moderators** with `boards.mod` (and owners) can delete any post, and
  lock (**L**), pin (**T**, kept at the top), move (**M**) or delete (**Z**)
  a thread. These go in the action log.

Threads, posts and who has read what are in the tables `board_threads`,
`board_posts` and `board_reads`, made automatically.

### Mail

The Mail page (`pages/30-communication/10-mail`) lets logged-in visitors send letters to each
other by account name. Guests see a note asking them to log in. Letters are
in the MariaDB table `mail`, made automatically the first time someone opens
the page. They are addressed by the account's `id`, not its name, so if a name
is removed and registered again by someone else, the new owner doesn't see the
old letters.

- A letter is up to 20 typed lines (each up to 120 characters, word-wrapped
  when read), with a subject of up to 30 characters. Writing is always in
  full-screen mode, with the typing under the title and the letter so far
  below it; Mail goes back to menu mode afterwards if that's where you were.
  If <- brings the menu back at the send step, the letter is kept: F
  carries on.
- Someone reading their mail when a letter arrives sees it straight away,
  with a sound. Anyone else who is online gets a notice (the badge), and
  logging in adds a notice for unread letters; the Login page also says how
  many are waiting. Opening Mail clears the mail notices.
- Each side deletes a letter for themselves; once both have, the row is gone.
- Limits are in `pages/30-communication/10-mail/config.toml`: letters per screenful, the
  longest letter, how many letters an inbox holds (200; more are refused
  until some are deleted), and the seconds between one person's letters (10).
- Mail is stored as plain text in the database: whoever runs the server can
  read it. Visitors should know that, the same as on the old BBSes.

To remove an account's mail along with the account, in MariaDB:

```sql
SELECT id FROM users WHERE name_key = 'bob';      -- say it says 7
DELETE FROM mail WHERE recipient_id = 7;            -- letters to them
UPDATE mail SET sender_deleted = TRUE WHERE sender_id = 7;   -- out of their sent list
DELETE FROM users WHERE id = 7;
```

Letters they sent stay in other people's inboxes until those people delete
them.

### Chat

The Chat page (`pages/30-communication/20-chat`) works like IRC: a list of channels, chosen
with the cursor keys and RETURN like the menu ("Go back a page" and "Go to
next page" at the ends of a long list), and commands starting with `/`
(`/help` lists them).

- **Official channels** are always there, listed first, and keep their
  recent history in MariaDB (tables `chat_channels`, `chat_lines`). The
  first time chat runs it makes the ones in `pages/30-communication/20-chat/config.toml`
  (`channels = ["lobby"]`). Owners and moderators with `chat.admin` make
  any channel official with `/official` (and back with `/unofficial`).
- **User channels** are made by anyone with `/join newname` and vanish when
  the last person leaves. Each person can have one open at a time
  (`max_channels` in config.toml). The person who made one moderates it,
  with anyone they `/op`, and can make it invite-only (`/lock`, then
  `/invite name`, which sends a notice).
- **Game chat rooms** belong to games and never appear in the list.
- **Moderating:** `/kick`, `/ban name minutes` (0: for good), `/mute`,
  `/topic`, `/clear`, `/close`. Owners and moderators with `chat.mod`
  moderate every room; a room's own moderators can't act on staff.
- **Closing:** owners close anything; `chat.admin` closes user channels and
  official ones that weren't made official by an owner; `chat.mod` closes
  user channels; a channel's maker closes their own.
- `/msg name text` sends a private message (to someone not in chat, it
  arrives as a note). `/report name reason` reports someone, with the last
  thing they said in the room. `@name` in a message sends a chat notice to
  someone online who isn't in the room.
- Staff actions in official channels go into the action log. Bans, mutes
  and user channels are kept in memory, so a restart clears them.
- The page uses the whole screen with no background, to leave the most
  room for text. Messages can be up to 120 characters: the typing line
  scrolls as you type. RETURN on an empty line stops typing.

The old single-room chat kept its history in `chat_messages`; that table
isn't used any more and can be dropped.

### Blackjack

`pages/35-games/10-blackjack` has tables for three players against the dealer.

- The welcome screen shows this week's and last week's top 5 winners and
  the open tables: join a public table, watch a full one, or start your own,
  public or invite-only (invites go out as notices; "go there" seats you).
- Betting has a 15-second timer (+ / - by 5, A all in, D locks it in), each
  turn 20 seconds (H hit, S stand, D double down; then the player stands).
  Blackjack pays 3:2 rounded down; the dealer stands on 17.
- Everyone starts the week with 100 tokens. Run out and 100 more come after
  4 hours. Sunday at midnight (server time) the week's top 5 (most tokens
  won, refills not counted) become last week's winners and everyone goes
  back to 100. There is no scheduled job: the first game of the new week
  does it.
- Each table has its own chat (C shows it, T talks). The player who opened
  the table moderates it; kicking someone from the chat also takes them off
  the table. Guests can watch public tables; playing needs an account.
- VIC-20 visitors play at the same tables, in text: the dealer and each seat
  with cards as K-S (the VIC-20's character set has no suit symbols), the
  same keys and the same sounds.
- Tokens and winners are kept in MariaDB (`blackjack_players`,
  `blackjack_winners`, `blackjack_meta`); the tables themselves live in
  memory. Settings are in `pages/35-games/10-blackjack/config.toml`.

### Door games

`pages/35-games/15-doors` runs door games: classic BBS games that are separate
programs expecting a terminal. Linux servers only (they need
pseudo-terminals). The server is the terminal: it runs the door, keeps a
copy of its screen, and sends the C64 only the characters that changed, so
typing costs a few bytes and a whole new screen about 1 KB (some seconds at
1200 baud). The C64 client needs nothing new. On the VIC-20 the doors are
reflowed to 22 columns, with line-by-line typing (see
[vic20.md](vic20.md#door-games)).

Visitors find games by **Search** (a name, a short name, or the first
letters; the start of any word in the name counts too), **Alphabetic**
(first letter, then the two-letter folders: La, Le...) or **Genre**. A step
with only one choice is skipped. Picking a game shows its info screen (who
is playing, the visitor's door time left); P plays. While a door runs it
gets the screen and every key, except <- (the menu comes back, the door
keeps running, F returns), F1 and F4. Going to another page or hanging up
ends the door. "People online" in the notices panel shows "in LotRD" next
to someone in a door.

Each door is a file of its own in `pages/35-games/15-doors/doors/`, such as
`hilo.toml` (copy `_template.toml` there, which explains every setting;
files starting with `_` are left out). `[[door]]` entries in the page's
config.toml work too. Only `name` and `command` are needed:

```toml
name = "Hi-Lo"
genre = "Puzzle"                 # or ["RPG", "Strategy"]; left out: Unsorted
about = "Guess the number in seven tries."
folder = "doors/hilo"            # where it runs (under the Baudway folder)
command = ["python3", "hilo.py", "{dropfile}"]
```

- **shortname** (up to 8 characters, for lists and "who's online"): left
  out, it's the name if that's short enough, else its initials with small
  words in lower case (Legend of the Red Dragon: LotRD). Two the same get
  -2, -3 added (and a line in the log).
- **alpha** (the Alphabetic folder): left out, the name's first two letters
  after a leading The, A or An (The Pit: Pi). One that doesn't match the
  name is logged, in case of a typo.
- **mode**: `screen` for doors that are 40 columns wide (Linux doors that
  follow `COLUMNS`), `wrap` for 80-column doors that just print line after
  line, `half` for 80x25 doors that draw whole screens: the C64 shows half
  at a time (F3 the other half, F6 the top or bottom; the view follows the
  cursor after each key). In screen and wrap modes the door gets 22 rows.
- **The wide screen:** with `wide80.prg` built into `pages/_shared/modules` (see
  [modules.md](modules.md#the-wide-screen-80-columns)), members can see
  wrap and half doors 80 columns wide, all 25 rows, with real coloured
  backgrounds. Each member turns it on with **W** on the game's screen (kept
  with their account, `door_prefs` table); **F7** in a game switches between
  it and half view. It's off until they turn it on: 4-pixel characters are
  sharp on a monitor, softer on a TV. The module (3 KB, about half a minute
  at 1200 baud) loads the first time in a visit, if the visitor allowed
  modules (no: the game runs in half view).
- **Scrollback:** **F5** in a game, then CRSR up/down, F5 again to come
  back. The server keeps the last 500 lines that went off the top of the
  door's screen, and the screens a door cleared. On the wide screen it
  scrolls a line at a time (only the new line comes over the modem); in 40
  columns half a screen at a time (a whole screen each step, some seconds
  at 1200 baud).
- The command runs without a shell. `{dropfile}`, `{dorinfo}`, `{dropdir}`,
  `{node}`, `{user}`, `{minutes}`, `{baud}` and `{folder}` are filled in.
  The server writes DOOR.SYS and DORINFO1.DEF for the node in
  `doors/nodes/nodeN`, and also sets `SN_USER`, `SN_NODE`, `SN_MINUTES`,
  `SN_DROPFILE`, `SN_COLUMNS` and `SN_ROWS` for doors written for Baudway Station.
- Doors run as the Baudway account with a cleaned-up environment (no
  database settings). A door and anything it starts are ended together; a
  door writing too fast is slowed down.
- Limits: `nodes` (doors running at once, the whole site), each door's
  `players` and `minutes`, `minutes_per_day` per member (all doors
  together, kept in the `door_time` table) and `idle_minutes`.

**Hi-Lo** (`doors/hilo/hilo.py`) is a small sample door: a 40-column
Python program that reads DOOR.SYS, draws with ANSI colours and box lines,
and reads single keys. Try it first to see the setup works, and copy it to
write your own.

**Each member's own copy:** `copy = true` gives every member their own
copy of the game's folder, made the first time they play, so saved games
don't get mixed up (`doors/copies/<shortname>/u<account>` for Linux doors,
`X:\COPIES\U<account>\<dos_dir>` for DOS ones).

**DOS doors** run under DOSEMU2: `type = "dos"` (the screen is read as
CP437, DEL sends a backspace, the dropfiles say COM1) and the launcher
`doors/dos/run_dos_door.sh`. COM1 is wired to the door's terminal and
DOSEMU2's FOSSIL driver sits on it. Put the doors in `doors/dos/drive_x`
(X: inside DOS); each node's dropfiles are copied to X:\NODES\NODEn.
`doors/dos/README.txt` has the steps. **Ordinary DOS programs** that aren't
doors (a text adventure like Humbug) run too: `console = true` starts
DOSEMU2 in its terminal mode, which turns the program's screen into text
with colours and the keys back into keypresses (no COM port, FOSSIL or
dropfile). The paths that differ between DOSEMU2 versions are at the top of
the launcher.

**Humbug comes with Baudway** as the example of an ordinary DOS program
run as a door: `doors/dos/drive_x/HUMBUG`, with its entry in
`pages/35-games/15-doors/doors/humbug.toml` (`console = true`, and
`copy = true` so each member's saved games are their own). It's a text
adventure by [Graham Cluley](https://grahamcluley.com/), who placed it in
the public domain in 1997. With DOSEMU2 installed it's ready to play.

**Usurper comes with Baudway** too, as the example of a real multiplayer
DOS door: `doors/dos/drive_x/USURPER`, with its entry in
`pages/35-games/15-doors/doors/usurper.toml` (a FOSSIL door; everyone shares
one game, so no `copy`). It's by Jakob Dangarden, released under the GPL
(version 2 or later): its licence and its release archive with the source
are in that folder, and the source is also at
[github.com/rickparrish/Usurper](https://github.com/rickparrish/Usurper).
Before the first game, create its data (once): run its editor, EDITOR.EXE,
and choose RESET GAME (see `doors/dos/README.txt`). Its `USURP.CTL` is
already set up for Baudway (DOOR.SYS and the FOSSIL), and it runs its own
daily maintenance. It has violence, drugs and adult themes; the editor's
configuration can turn the rough parts off.

### Files

Files (`pages/36-files`) lists programs, disk images (.d64), SID tunes,
sampled sounds and pictures, organised like the Doors: Search, Alphabetic
and Category. Each file is a `.toml` in `pages/36-files/files/` with the
file beside it (copy `files/_template.toml`): `name`, `file`, `category`,
`about`, and if you like `disk_name` (its name on the C64's disk),
`type`, `alpha` and `preview` (a WAV clip for a sampled song).

On a file's screen D saves it to the member's drive (they're asked the
drive number once; it's remembered). Pictures are saved as Koala files
and can be looked at first (V); SID tunes the client can play
($1000-$2FFF, PSID) and sampled sounds can be heard first (L: the sample
player holds about four seconds). Disk images can be written to a real
disk (W, which formats it with the image's name and ID and writes only
the used sectors) or saved as a .d64 file (F, which needs a hard drive,
SD2IEC or Ultimate).

Moving files is done by three modules in `pages/36-files`: `download.prg`,
`diskwrite.prg` and `upload.prg` (build them from `modules/files`). They
run only if the visitor allowed modules. While one works it takes the
modem and swaps checked frames with the server (see
[the protocol](protocol.md#transfers)), so a garbled block is sent again;
RUN/STOP stops it.

`config.toml`: `downloads_per_day` (2; 0 means no limit; owners and
`unlimited_role` and above have none), `default_drive`, `uploads` and
`max_upload_kb`.

**Uploads:** a member presses U to ask for upload rights. Owners and the
moderators given **files.approve** get a notice, and A allows or N declines
it in the notices panel. Once allowed, U sends a file from the member's
disk; they give it a name, a category and a line about it, and it waits in
`pending/` until one of the approvers opens R Review on the Files page and
approves it (A) or deletes it (X). The uploader gets a notice either way.
**files.delete** lets a moderator delete listed files (X). Approved
uploads are kept as `files/up-*` (left out of git, like `pending/`).

On a VIC-20 the files can be browsed; moving them needs a C64 for now.

### Pet

Pet (`pages/35-games/20-pet`) is a digital pet each member can adopt: a cat,
a dog or a blob, a double-size sprite on the C64 and PETSCII art on the
VIC-20. Its food, fun and energy go down as time passes (F feeds it, P
plays, S sleeps, T pats); under a quarter it's grumpy, and it never dies.
`config.toml` sets how fast, and how much slower while the member is away
(`away = 0.05`: about three days to get hungry). K keeps it running in the
background: on other pages it sends a notice when it needs feeding, with
"go there" back. It's also the example of a background app for app
authors. site.toml `[background] max_apps` (2) is how many apps a member
can keep running at once; they stop at logout.

### Notices

A notice tells a logged-in visitor about something wherever they are: new
mail, a game invite, a chat mention, a note from someone, a friend (a
request, or a friend coming online), a reply on the message boards, or an
admin notice. For a few seconds a badge shows in the top left corner: an
icon (envelope, die, speech bubble, person, page, !) in the notice's colour and how many are
waiting (9+ for more), with a short sound, a different one for each kind
(`notice-*.sfx` in `pages/_shared/sfx`).

F4 on any page opens the notices panel (`pages/12-notices`, also in the menu
for logged-in visitors), and F4 again goes back to where they were; a game
they were in carries on. The panel uses the whole screen and is worked with
the cursor keys and RETURN (the letters in brackets work too):

- **A notice:** go to the page it is about (**G**, asking first if that means
  leaving a game; the cursor starts on "No"), reply with a note (**R**),
  see the sender's profile (**V**), delete it (**D**), report the person who
  sent a note (**X**). A friend request can be accepted (**A**) or declined
  (**N**) right there.
- **People online (P):** friends first (marked `*`); pick someone to see
  their profile.
- **Send a note (S):** pick someone online (friends first), then type up to
  120 characters. Notes only go to people who are online (for anyone else,
  mail). One every 10 seconds, at most 3 unread from the same sender
  (`pages/12-notices/config.toml`).
- **Friends (F):** requests waiting for you, your friends (online first,
  then when each was last on) and requests you sent; **A** asks someone by
  name, **K** lists the people you've blocked.
- **Your profile (Y)** and **Look someone up (L)**: see Profiles below.
- **C** clears them all, **M** turns notice sounds on or off for this account.
- **A** sends an admin notice to everyone online, for those with the
  `notices.all` permission (owners, and moderators it was given to on the
  Admin page). It goes into the action log.

Notices are kept in the server's memory, so restarting it forgets them;
unread letters and friend requests come back as a notice at the next login. The sound setting is
kept in the table `notice_settings`. The badge settings are under `[notify]`
in site.toml (above). Pages and games that use sprite 7 don't get the badge,
only the sound.

### Profiles, friends and blocking

Every account has a profile (`station_social.py`), seen on the notices
panel: choose someone in People online or Friends, or look anyone up by name
(**L**), online or not. It shows when they joined, whether they're online or
when they were last on, where they are and a few lines about themselves,
their number of friends, and whether you're friends. In full-screen mode
their picture is in the top left corner with the name under it.
**Your profile (Y)** is where you choose your own picture (**P**), change
your "about" (120 characters) and "where" (24), and turn friend online
notices on or off.

**Profile pictures** are built, not drawn, so nothing can show that isn't in
the server's own files (`station_pictures.py`). They're optional. On the
picture screen, CRSR up/down picks a line and CRSR left/right (or RETURN)
changes it, and the picture updates as you go; **S** saves, **X** cancels,
**D** removes your picture.

- **Build your own:** skin tone, head, eyes, eyebrows, mouth, hair, hair
  colour, facial hair, top, clothes colour, hat, glasses, extras (earrings,
  freckles, a scarf, a bow tie...) and background colour.
- **Ready-made:** 30 pictures (a joystick, a disk drive, a cartridge, animals,
  food, a ghost, an alien, a robot...); the background colour can be changed.

The parts are in `pages/_shared/pictures`, one file per group (`head.toml`,
`eyes.toml`, `hat.toml`...), with the ready-made pictures in `ready.toml`.
Each part is 21 rows of 12 characters covering the whole picture: `.`
nothing, `S` skin, `H` hair colour, `C` clothes colour, `B` and `W` the dark
and light colours every picture shares. A part called "None" (all dots)
makes its group optional, and new pictures start with it.

`settings.toml` there has the colours to choose from, the groups in the
order they're drawn (later ones go over earlier ones), and the order of the
lines on the picture screen. **To add a group,** add a `[[group]]` with a
name and label where it should be drawn, add the name to `screen`, and make
`name.toml` with its parts. Change or add parts and groups and they're used
straight away. A part with a mistake is left out (the log says why), and
anyone using a part that was removed gets "None" (or the first part) in its
group. Only the choices are saved, so an improved part improves every
picture that uses it.

On the C64 a picture is four sprites (0-3) in the same place, shown double
size: 48x42 pixels. Multicolour sprite pixels are twice as wide as they are
tall, so draw faces wide. Moderators with `profiles` (and owners) can clear
a profile on the Admin page.

From someone's profile: send a note (**S**, if they're online), send mail
(**M**, opens Mail with the letter addressed; `mail_page` in
`pages/12-notices/config.toml` names the mail page), add them as a friend,
accept or decline their request, or take yours back (**A**/**D**), remove a
friend (**U**), block or unblock (**K**), report (**R**).

- **Friends** are mutual: one asks, the other accepts, and both get a notice.
  When a friend logs in you get a short "is online" notice (at most one
  every 10 minutes per friend). Friends come first when choosing someone: the
  people list, a note, Mail's "Send to" (friends are listed with numbers:
  type the number or a name) and Blackjack's invite (the same).
- **Blocking** someone ends any friendship and requests between you and
  removes the notices they sent you. Neither of you can then send the other
  notes, mail, game or chat invites, friend requests or `/msg`; the sender
  sees "Unblock name first." or "name has blocked you.". Their chat lines are
  hidden from you, and their @mentions don't reach you. Staff actions (admin
  notices, kicks, bans) aren't affected, and blocking doesn't stop anyone
  sitting at the same Blackjack table.

Profiles (with the picture choices), friends, requests and blocks are kept
in the tables `profiles`, `friends`, `friend_requests` and `blocks` (made
automatically).

## Building the client

The client is built with [KickAssembler](https://theweb.dk/KickAssembler/):

```
cd client
java -jar KickAss.jar commuter_c64.asm
```

This makes `client/commuter_c64.prg`. Load it on the Commodore 64 and RUN it.
The modem must be a SwiftLink-style ACIA using the NMI; the client talks to
it at 38400 baud. Its address is chosen when you build, with no file to edit:

```
java -jar KickAss.jar commuter_c64.asm                      $DF80 (the default)
java -jar KickAss.jar commuter_c64.asm -define ACIA_DF00    $DF00
java -jar KickAss.jar commuter_c64.asm -define ACIA_DE00    $DE00
```

Set the modem (on the Ultimate: its ACIA address, interrupt NMI) to match.
$DE00 is where GeoRAM-style RAM expansions put their memory window, so $DF80
is the default. Modules don't care: the client tells them where the modem is,
so one build of each module works with every client. You could offer a client
for each address for people to download.

**For the VICE emulator**, whose ACIA cartridge sits at $DE00, build a
second client with its own name:

```
java -jar KickAss.jar commuter_c64.asm -define ACIA_DE00 -o commuter_c64_VICE.prg
```

In VICE, set the ACIA to SwiftLink mode on the NMI, at 38400 baud. The client
dials with `ATDT host:port` and waits for the modem's `CONNECT`, so put a
modem emulator such as tcpser between VICE's RS232 device and the network
(VICE connecting straight to the server leaves nothing to answer the AT
commands).

Match VICE's RS232 device to the modem emulator. tcpser (`-v port`) speaks
ip232, which sends a $FF as `FF FF` and the carrier line as `FF 00`/`FF 01`:
turn IP232 on for that device (`-rsdev1ip232`, or `RsDevice1ip232=1` in
vicerc). Emulators that use plain TCP, such as TCPSerial, need IP232 off.
Wrong either way and every $FF in a reply arrives doubled or swallowed: the
client hangs after the first reply that has one, usually right after the
"Allow modules?" question. Check vicerc itself too: a VICE settings window
has been seen showing IP232 on while the saved file had it off.

tcpser, and many WiFi modems, call the server as a telnet client: they open
with telnet option requests and treat every $FF byte from the server as a
telnet command. The server notices (the caller's first byte is $FF), answers
in telnet and doubles every $FF it sends, so the client still gets every
byte; the log says "the modem speaks telnet". A caller that starts with
anything else (a plain modem) gets the bytes exactly as they are.

**The address shown at start** is chosen when building too, so visitors only
need to press RETURN:

```
java -jar KickAss.jar commuter_c64.asm :server=bbs.example.com:6400
java -jar KickAss.jar commuter_c64.asm :server=""      (an empty box)
```

Without `:server`, it's `127.0.0.1:6400`. It goes with the modem choice:
`java -jar KickAss.jar commuter_c64.asm -define ACIA_DE00
:server=bbs.example.com:6400 -o commuter_c64_VICE.prg`. Up to 38
characters (KickAssembler says so if it's longer).

**For a release**, `tools/build_clients.bat` (Windows) or
`tools/build_clients.sh` (Linux) builds every client in one go: the C64 for
$DE00 (also the VICE one), $DF00 and $DF80, and the VIC-20 for $9800 and
$9C00, all starting with your server's address (set `SERVER` at the top of
the script; `KICKASS` says where KickAss.jar is). They go in `release/`
(left out of git) with `commuter-c64.d64` and `commuter-vic20.d64` made by
VICE's `c1541`, and a README (`client/release_readme.txt`) saying which to
pick. Attach those files to a GitHub Release.

KickAssembler stops with an error if a part of the client grows too big for
its space (the main code must end below $1000, the second block must end at
$3FFF with the module services in place, the variables must fit in
$C500-$C5FF). With `-showmem` it prints the memory map, and `-symbolfile`
writes the addresses of every label to `commuter_c64.sym`.

## Modules and safety

A page can send a module: machine code the C64 runs. The client asks the
visitor once per visit before running any; the question and the answer are
the client's own, so a server can turn modules off but never on without the
visitor's Y (and remembering the answer between calls, if it ever comes,
belongs on the client's disk too). Module code can do anything a C64
program can, so only put modules on your site that you trust, the same as
with `.sid` music (whose init and play routines are also code from the
server). See [Writing modules](modules.md).

App pages are also trusted code: `app.py` files run inside the server with
its permissions. Only install apps you have read or written yourself.
