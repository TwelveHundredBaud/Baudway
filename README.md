# Baudway

**A graphical online network for the Commodore 64.** A browser for the C64
(and a text-only one for the VIC-20), a protocol, and a Python server for
hosting your own site with pages, apps, games and mail.

- **Baudway Station** (Station) is the server software: `station_server.py`
  and the `station_*.py` files next to it. Every server running it is a
  station on the Baudway.
- **Baudway Commuter** (Commuter) is the client: for the C64, the VIC-20
  and the web.

(Baudway was called SimpleNet until December 2026.)

The C64 dials a Baudway server over its modem and shows pages made for its
screen: framed text, menus, character-art backgrounds, sprites, full-screen
pictures, SID music and sound effects. Pages can also be programs that run
on the server (a guestbook, mail between members, a chat room, blackjack, door games),
or send small machine-code modules for the C64 to run, such as a sample
player. Think Gopher or Gemini, made for the C64, or a BBS with graphics.

Everything a page shows is decided by the server, so the client stays small
and the C64's memory stays free for graphics.

## What a site can do

- **Pages are folders** of plain files: a `text.txt`, a `page.toml` for
  settings, and optional PNG backgrounds, sprites and pictures (converted
  for the C64 by the server), `.sid` music and sound effects. Sub-menus are
  folders inside folders.
- **Apps** are pages written in Python on the server: they react to keys
  and typing, update live, and draw games with tiles, sprites and sounds.
- **Accounts** with groups (owner, moderator, user, guest), per-page access,
  bans, an action log and an Admin page that works from the C64.
- **Mail and notices**: letters between members, and a badge in the corner
  of the screen for new mail, notes, friends and game invites, with F4 for
  the notices panel on any page.
- **Profiles, friends and blocking**: a profile for every member (with a
  picture built from parts), friends who get a notice when you come online,
  and blocking that stops someone contacting you.
- **Message boards**: BBS-style boards, threads and posts, one post per
  screen, with colour and reverse codes in posts.
- **Door games**: classic BBS doors (Linux programs, or DOS doors under
  DOSEMU2 with a FOSSIL driver), shown in 40 columns, half an 80-column
  screen at a time, or on an optional 80-column screen.
- **Files**: programs, disk images, SID tunes, samples and pictures to
  download straight to the C64's drive (disk images onto a real disk), and
  uploads that a moderator approves.
- **Modules**: machine code a page sends to the C64 for things the client
  can't do itself, such as playing sampled sound. Visitors are asked before
  any module runs.
- **The VIC-20 client**: a text-only client that visits the same sites.
- **The web client**: a page that visits from a browser, with the C64's
  screen, pictures, sprites, sound effects and SID music (and an optional
  modem speed, down to 300 baud).
- An optional **intro screen**, site music, custom layouts and colours.

## Requirements

- **Client:** a Commodore 64 (PAL or NTSC) with a SwiftLink-style ACIA modem
  at $DE00, $DF00 or $DF80 (on the NMI, 38400 baud) that can reach the
  server (`ATDT host:port`): a WiFi modem, a phone line, or an Ultimate's
  modem. Or a VIC-20 with 16K or more of expansion RAM and an ACIA at $9800
  or $9C00. Written in 6502 assembly for
  [KickAssembler](https://theweb.dk/KickAssembler/), which needs Java.
- **Server:** Python 3.11 or newer, on Linux or Windows. Plain pages need
  nothing else; accounts, mail and app pages that keep data use MariaDB with
  PyMySQL.

## Getting started

```
python3 station_server.py                       # start the server (port 6400)
```

Get the clients from the GitHub Releases page (a `.prg` for each modem
address, and `.d64` disk images), or build one yourself:

```
cd client
java -jar KickAss.jar commuter_c64.asm
```

Load and run it on the C64 and connect to the server's `address:port`.

To add a page, copy `pages/_template` to a new folder such as
`pages/60-my-page` and edit its `text.txt`; it appears in the menu the next
time you connect.

**The public server:** coming soon. Its address will be shown here and
built into the released clients, so you can just press RETURN on the
"Connect to" screen.

## Documentation

- [Overview](docs/README.md): the parts, the keys, a quick start
- [Hosting a site](docs/hosting.md): installing and running the server,
  accounts, the database, the Admin page, notices
- [Making pages](docs/pages.md): text, layout, pictures, sprites, music,
  sub-menus
- [Writing apps](docs/apps.md): server-side pages and games in Python
- [Writing modules](docs/modules.md): machine-code add-ons for the client
- [Protocol and client internals](docs/protocol.md)
- [The VIC-20 client](docs/vic20.md): a text-only client for the VIC-20

## About the example content

The example pages' pictures, sprites, music and sounds were made for
Baudway. The sample player's sounds can be rebuilt from scratch with
`python3 tools/make_samples.py`.

**Humbug**, the example DOS game on the Doors page (in
`doors/dos/drive_x/HUMBUG`), is a text adventure by
[Graham Cluley](https://grahamcluley.com/). It was shareware until May
1997, when he placed it in the public domain (see its `HUMBUG.DOC`). It's
included as an example of running an ordinary DOS program as a door game.

**Usurper** 0.20e, the example multiplayer DOS door (in
`doors/dos/drive_x/USURPER`), is by Jakob Dangarden (JAS Software), who
released it under the GNU General Public License, version 2 or later. Its
licence (`COPYING`) and its release archive with the source are in
`doors/dos/drive_x/USURPER` and its `source` folder; the source is also at
[github.com/rickparrish/Usurper](https://github.com/rickparrish/Usurper).
Usurper has violence, drugs and adult themes; its editor can turn the rough
parts off.

## License

MIT: see [LICENSE](LICENSE). Use it, change it, host your own site, build
pages and games for it.
