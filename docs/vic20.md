# The VIC-20 client

`client/commuter_vic20.asm` is Commuter for the Commodore VIC-20.
It visits the same servers as the C64 client, but text only: the server
sends a VIC-20 a 22x23 layout and no backgrounds, pictures, music or sprites.
Menus, pages, typing, help, notices, mail, chat, the message boards, the
one-liners, polls, last callers, Blackjack, the Pet, door games and browsing
the Files page all work; sound effects too.
It runs VIC-20 modules (see [Modules](#modules)).

## What it needs

- **A VIC-20 with at least 16K of expansion RAM** at $2000-$5FFF (blocks 1
  and 2). The client is about 4.2 KB from $1201 (the VIC-20's own RAM, into
  block 1); the expansion holds the page text (up to 7.9 KB, as on the
  C64), the menu, the help, the other buffers and the module area. More RAM
  (block 3, block 5, the 3K block) gives modules more room.
- **A SwiftLink-style 6551 ACIA at $9800 on the NMI**, e.g. a SwiftLink
  cartridge through a MasC=uerade cartridge converter, connected to a modem
  (a WiFi modem that dials `host:port`, or a phone line). The client sets the
  ACIA to 38400 baud, as the C64 client does; set the modem to match.
- PAL or NTSC: the client checks the KERNAL and tells the server.

## Building and running

```
cd client
java -jar KickAss.jar commuter_vic20.asm
```

That makes `commuter_vic20.prg` (or use a released one:
`commuter-vic20-9800.prg` or `-9c00.prg`, also on `commuter-vic20.d64`).
Copy it to a disk (or SD card) and on the
VIC-20, with the RAM expansion on:

```
LOAD "COMMUTER_VIC20",8
RUN
```

The address shown at start is chosen when building, as for the C64 client:
`java -jar KickAss.jar commuter_vic20.asm :server=bbs.example.com:6400`
(without it: `127.0.0.1:6400`). So is the modem's address: $9800 (I/O 2,
where a MasC=uerade puts a SwiftLink) unless you add `-define ACIA_9C00`
for I/O 3. Both together:

```
java -jar KickAss.jar commuter_vic20.asm -define ACIA_9C00 :server=bbs.example.com:6400 -o commuter_vic20_9c00.prg
```

## Keys

| Key | What it does |
|---|---|
| CRSR UP / DOWN | choose a page in the menu |
| RETURN | open it |
| SPACE / CRSR RIGHT, CRSR LEFT | next / previous screen of a long page |
| F1 | help (F1 again: the next screen of it) |
| F2 | hang up, back to the "Connect to" screen (also while dialling or waiting) |
| F4 | the notices panel (F4 again: back) |
| <- | bring the menu back on a full-screen page |
| RUN/STOP | stop typing |

Other keys go to the page's app, as on the C64. RESTORE does nothing (the
client switches it off so it can't get in the modem's way).

## On the server

The client says `HELLO VIC20 PAL` (or `NTSC`), and the server answers as for
a C64 with these differences:

- **The layout** comes from `[vic20]` in site.toml, not from `[box]`/`[menu]`
  or the pages' own layouts (those are for 40 columns). The default is a text
  box of 22x16 at the top and a menu of 22x7 under it; full-screen pages get
  the whole 22x23 screen.

  ```toml
  [vic20.screen]
  background = "black"
  border = "blue"
  [vic20.box]
  x = 0
  y = 0
  w = 22
  h = 16
  style = "lines"
  frame = "cyan"
  text = "white"
  [vic20.menu]
  x = 0
  y = 16
  w = 22
  h = 7
  style = "solid"
  frame = "blue"
  text = "white"
  highlight = "yellow"
  ```

  The VIC-20 shows only colours 0-7 for characters and the border (black,
  white, red, cyan, purple, green, blue, yellow); others become the nearest
  of them. Its background colours 8-15 aren't the C64's.
- **Text** is wrapped to 20 columns. £ reverse codes work; colours don't.
- **Pages that need a C64** say so to VIC-20 visitors, with the menu still
  there: pages with `vic20 = false` in page.toml, and picture pages with no
  text. (Blackjack plays on the VIC-20 too, as text: the same tables as the
  C64's, cards as K-S, with its sounds.) `vic20_text = "..."` changes the message.
- **Help:** `help_vic20.txt` (in the site folder, or a page's folder) is the
  VIC-20's help if it's there; otherwise the usual help.txt, wrapped to 20
  columns. Lines of up to 20 characters, 23 lines a screen.
- **Sound effects:** the server turns the same `.sfx` files into VIC-20
  sound: each SID voice plays on one of the VIC's three tone voices (or its
  noise voice for the noise wave), at the nearest pitch the VIC has; a note
  plays while its gate is on. The envelope is lost, so effects sound
  plainer. Notice sounds come too.
- **The notice badge** is two characters in the top-left corner, in the
  notice's colour: a letter for the kind and the count (M2: two waiting, the
  newest mail; + for more than 9). Letters: M mail, C chat, N note, I invite,
  F friend, B board, V poll, A admin, P pet, U files, ! a page for the owners
  (`station_notify.LETTERS`). What was under it comes back when it goes.
- **Apps** see `ctx.computer == "vic20"`, a 20-column `ctx.width`, and no
  `ctx.game`. Most apps lay out with `ctx.width` and just work, if cramped;
  `apps.key_lines()` puts key hints on as many rows as they need. An app
  that needs a game layer (tiles, sprites) should have `vic20 = false` in its
  page.toml. Profile pictures are sprites too: VIC-20 visitors can't make or
  see them.

## Door games

The Doors page works on the VIC-20 too. Doors are 40 or 80 columns wide, so
the server **reflows** them: each line of the door's screen is word-wrapped
to 22 columns (frame edges dropped, lines of just box characters made one
blank line), and the window keeps the line you're typing on in view. Text
adventures and doors that print read like a book; full-screen menus come out
as wrapped text. A door file with `vic20 = false` is left out of the
VIC-20's lists.

- **Typing:** a game starts in line mode: you type a line on the VIC-20 (no
  modem time) and RETURN sends it to the door with a carriage return.
  **RUN/STOP** switches to key mode (each key goes straight through, for
  doors that want single keys), **F7** back to typing.
- **F5** in key mode scrolls back through the door's history (CRSR up and
  down, F5 again to come back).
- **With the vicdoor module** (`pages/_shared/modules/vicdoor.prg`, built from
  `modules/vicdoor`) the window keeps a copy of itself and scrolls: a key
  costs a few bytes, an answer only its new lines. Without it (no file, or N
  to "Allow?") the window is the page text, sent whole each time (about
  400 bytes: a few seconds at 1200 baud).

## Modules

VIC-20 modules work like the C64's ([modules.md](modules.md)): the same
header, hooks, `C`/`D` messages and services, "Allow?" once per visit (as
the visit starts; the Modules page can turn them off, or ask again). They
start with `SNV1` instead of `SNM1` and import
`modules/station_module_vic20.asm`; the server only sends each machine its
own kind. A page names its VIC-20 module with `vic20 = "x.prg"` in its
`[module]` section (`file` is the C64's); an app sends one with
`ctx.load_module` when `ctx.computer == "vic20"`.

| Area | Addresses | There |
|---|---|---|
| main | $2800-$2FFF (2 KB) | always |
| blk3 | $6000-$7FFF (8 KB) | with 24K or more |
| blk5 | $A000-$BFFF (8 KB) | with the full 35K |
| low | $0400-$0FFF (3 KB) | with the 3K expansion |

The client tests which RAM is fitted when it starts and says so in its
hello (`HELLO VIC20 PAL LOW BLK3 BLK5`); a module for an area that VIC-20
doesn't have isn't sent. The services are at fixed addresses after the
client's first jump ($1210-$1225), so they stay put however the client
grows: `MOD_ACIA` ($1210), `MOD_COVERED` ($1212, help or "Allow?" is up),
`MOD_VERSION` ($1213) and the jumps at `MOD_API` ($1214): ACIA_DRAIN,
NMI_ON, NMI_OFF, REQUEST, SFX, REDRAW. `modules/vicdoor/vicdoor.asm` is a
working example (the door window), and `modules/saver/saver_vic20.asm` is
the screen saver (the logo as characters of its own, in the cassette buffer
where the VIC chip can read them).

## 40 columns (commuter_vic40.asm)

A second VIC-20 client shows 40 columns by 24 rows, so pages, menus and
games get the C64's layouts. The VIC chip can't show 40 columns of text,
so the screen is a bitmap: 20 x 12 double-height (8 x 16) characters, each
its own, 160 x 192 pixels, with a 4 x 8 font drawn into it
(`client/font_vic40.asm`, made by `client/font_vic40.py` from the wide80
module's font). It needs the same 16K of expansion RAM as the 22-column
client.

```
java -jar KickAss.jar commuter_vic40.asm :server=bbs.example.com:6400 -o commuter-vic40-9800.prg
java -jar KickAss.jar commuter_vic40.asm -define ACIA_9C00 :server=... -o commuter-vic40-9c00.prg
```

Load it with `,8` and RUN as the other one. It says `V40` in its hello
(`HELLO VIC20 PAL V2 V40`), and the server then sends it the C64's layouts
(page.toml boxes and menus, full-screen pages, `ctx.box`) made to fit: 24
rows (a box or menu reaching row 25 loses its last row) and the VIC-20's
colours. Help comes from `help.txt`, not `help_vic20.txt`. Apps see
`ctx.computer == "vic20"` and a `ctx.width` of up to 38.

How it differs from the 22-column client:

- **Colour comes per 8 x 16 block**, two characters side by side on two
  rows. A block takes the colour of its most important character: a
  reversed letter (the menu's highlighted entry) first, then other
  characters, then reversed spaces (solid frames), then spaces. Two
  neighbouring rows in different colours share their blocks, so a line
  next to the highlight bar can take its colour.
- **Drawing is slower**: each character is drawn into the bitmap
  (opening a page takes about a third of a second, moving in the menu
  under a tenth).
- **No modules yet** (the vicdoor window, the screen saver): the server
  sends it none and doesn't ask "Allow?". The Modules page says so.
- **Page text up to 4.5 KB** (the server cuts longer pages).

Memory: the bitmap is the VIC-20's own RAM ($1000-$1FFF: the screen of
character codes at $1000, their pixels from $1100), so the client moves
itself from $1201, where it loads, to $2000; buffers from $3A00, the page
text at $4E00-$5FFF (see the top of `commuter_vic40.asm`).

## Inside

The VIC-20 client is the C64 client's text part on a smaller screen: the
same protocol, the same receive path (a ring buffer filled by the NMI, one
status read per byte), the same menu, paging and typing code. It reads the
screen's address from the KERNAL ($0288: $1000 with expansion RAM, colour
RAM at $9400) and uses the ROM's lower/upper case characters, so the frames'
PETSCII characters look as on the C64. Messages it has no use for (`B`, `P`,
`M`, `G`) are read and dropped, so it keeps working if a server sends one
anyway.

| Address | What |
|---|---|
| $0400-$0FFF | module area "low" (3K expansion) |
| $1000-$11FF | screen |
| $1201-$27FF | the client (module services at $1210-$1225) |
| $2800-$2FFF | module area "main" |
| $3000-$32FF | layout (`L`) |
| $3300-$33FF | modem receive ring buffer |
| $3400-$34FF | input request (`I`), the line being typed |
| $3500-$35FF | app settings (`A`) |
| $3600-$3DFF | help (`H`) |
| $3E00-$3EFF | sound effect (`X`) |
| $3F00-$3FFF | the notice badge (`N`'s payload, and what was under it) |
| $4000-$5EFF | page text (`T`) |
| $6000-$7FFF | module area "blk3" |
| $900A-$900E | the VIC's voices and volume |
| $9800-$9803 | the ACIA (or $9C00 with `-define ACIA_9C00`) |
| $A000-$BFFF | module area "blk5" |
