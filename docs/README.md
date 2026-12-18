# Baudway

Baudway is a small online world for the Commodore 64, in the spirit of
Gopher and Gemini but made for the C64's screen. A C64 client dials a
Baudway server over its modem and shows pages: text in a framed box, a
menu, character-art backgrounds, sprites, full-screen pictures, SID music and
sound effects. Pages can also be programs on the server (a guestbook, mail
between members, a chat room, a game of blackjack, door games), and a page can send a
small machine-code module for the C64 to run, such as a sample player.

Everything a page shows is decided by the server. The client stays small, so
memory is free for graphics and text.

The server software is **Baudway Station** (Station), the client is
**Baudway Commuter** (Commuter). Baudway was called SimpleNet until December
2026: the `simplenet_*.py` files are stand-ins that keep pages using the old
names working.

## The parts

| File | What it is |
|---|---|
| `client/commuter_c64.asm` | The C64 client (KickAssembler). Runs on a Commodore 64, PAL or NTSC, using a SwiftLink-style ACIA modem at $DF80, $DF00 or $DE00 (chosen when building). |
| `client/commuter_vic20.asm` | The VIC-20 client: text only, 22 columns, 16K+ RAM expansion, a SwiftLink-style ACIA at $9800 or $9C00 (see [The VIC-20 client](vic20.md)). |
| `client/commuter_vic40.asm` | The VIC-20 client in 40 columns (a bitmap with a 4x8 font, `font_vic40.asm`): the C64's layouts, no modules yet (see [40 columns](vic20.md#40-columns-commuter_vic40asm)). |
| `client/release_readme.txt` | The readme that goes with the released clients. |
| `station_server.py` | The server (Python 3.11 or newer). Reads the site settings and the page folders. |
| `station_apps.py` | Support for app pages: programs that run on the server for each visitor. |
| `station_gfx.py` | Turns PNG files into C64 backgrounds, sprites and pictures. |
| `station_modules.py` | Support for modules: machine code a page sends to the C64. |
| `station_users.py` | Accounts: names and password hashes. |
| `station_notify.py` | Notices: the badge in the corner (new mail, game invites, notes) and what the notices panel (F4) shows. |
| `station_chat.py` | The chat engine: IRC-style channels for the Chat page, and chat rooms inside games. |
| `station_social.py` | Profiles, friends and blocking (seen on the notices panel). |
| `station_pictures.py` | Profile pictures, built from the parts in `pages/_shared/pictures`. |
| `station_text.py` | The £ codes for coloured and highlighted text, and PETSCII art. |
| `station_doors.py` | Door games: runs them on a pseudo-terminal, keeps a copy of their screen, writes the dropfiles. |
| `station_transfer.py` | The server's side of file transfers (the Files page). |
| `station_websocket.py` | WebSockets, for the web client (see [Hosting](hosting.md#websockets-the-web-client)). |
| `station_admin.py` | Groups (owner, moderator, user, guest), permissions, bans, the action log, who may open which page. Also the command that makes owners. |
| `site.toml` | Site settings: port, colours, text box and menu layout, site music. |
| `help.txt` | The help screen visitors see when they press F1 (`help_vic20.txt`: the VIC-20's). |
| `database.toml` | Database login for app pages (copy it from `database.toml.example`). |
| `pages/` | One folder per page. |
| `modules/` | Modules, one folder each (`template/`, `sampleplayer/`, `colortext/`, `boardedit/`, `files/`, `wide80/`, `vicdoor/`, `overlays/`), and the definitions they import. |
| `web/` | The web client: a page that visits the site from a browser (`sid.js` is its sound: a 6502 and a SID) (see [Hosting](hosting.md#websockets-the-web-client)). `tools/make_web_font.py` makes its font. |
| `doors/` | Door games: the Hi-Lo sample door, and `dos/` for DOS doors under DOSEMU2. |
| `tools/build_clients.sh`, `.bat` | Build every client for a release (see [Hosting](hosting.md#building-the-client)). |
| `tools/make_samples.py` | Rebuilds the sample player's example sounds from scratch. |

## The guides

- [Hosting a site](hosting.md): installing and running the server, `site.toml`,
  the help screen, the database, building the client.
- [Making pages](pages.md): page folders, text, layout, backgrounds, sprites,
  pictures, music, sound effects, sub-menus, full-screen pages, modules on a page.
- [Writing apps](apps.md): app pages in Python, typing, live updates, the
  database, and games with tiles, sprites and sounds.
- [Writing modules](modules.md): machine-code add-ons for the client in
  KickAssembler, their memory areas, hooks and services.
- [Protocol and client internals](protocol.md): every message, the C64 memory
  map, and how the client works inside.
- [The VIC-20 client](vic20.md): what it needs, building it, and what the
  server does differently for it.

## Using Baudway on the C64

Load and run the client (the released clients come as a `.prg` for each
modem address, and on `.d64` disk images). The "Connect to" screen asks for an address: type
`host:port` (for example `192.168.1.50:6400`) or a phone number and press
RETURN. The client dials, says hello to the server, and shows the first page.
The last address typed stays for next time; the one shown at start is set in
the client source (see [Hosting](hosting.md#building-the-client)).

| Key | What it does |
|---|---|
| CRSR UP / DOWN | choose a page in the menu |
| RETURN | open the chosen page |
| SPACE or CRSR RIGHT | next screenful of text |
| CRSR LEFT | previous screenful |
| F1 | help (the site's own help text, once connected) |
| F2 | hang up and go back to the "Connect to" screen (also while dialling or waiting for the server) |
| F4 | the notices panel (logged in); F4 again goes back to where you were |
| <- | bring the menu back on a full-screen page |
| any key | leave a full-screen picture |
| other keys | go to the page's app, if it has one (and to its module first, if it has one) |
| RUN/STOP | stop typing on an app page |

Sites can have accounts: make one and log in on the Login page. Logged in,
apps know your name (the chat uses it), pages for members open, you can send
letters to other members on the Mail page, and notices (new mail, notes, game
invites, friends) show up in the corner. F4 opens the notices panel, where
you also find profiles (yours and other people's), friends and blocking. Passwords show as `*` while you type.

Some pages run modules (small programs for the C64: coloured text, the
boards' editor, sounds). The client asks once per visit, as it starts: "This
site may run programs (modules) on your C64. Allow modules for this visit?
(Y/N)". N means no module runs; the Modules page lists them all and can turn
them off, or back on (the client asks again). After a few minutes without a
key the site's logo bounces round a black screen (the screen saver: a
module, so only with modules allowed); any key brings the page back. Members
choose the saver and its time (or turn it off) on their profile.

## A quick start

1. Install the server on a Linux (or Windows) machine with Python 3.11 or
   newer and run `python3 station_server.py`. See [Hosting](hosting.md).
2. Build the client with KickAssembler (or `tools/build_clients` for every
   modem address at once), load it on the Commodore 64, and connect to the
   server's address and port.
3. Copy `pages/_template` to a new folder such as `pages/60-my-page`, edit its
   `text.txt`, and connect again: the new page is in the menu.
