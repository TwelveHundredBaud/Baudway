# Protocol and client internals

How the C64 client and the server talk, where everything lives in the C64's
memory, and how the client works inside. The source comments in
`client/commuter_c64.asm` and `station_server.py` go into more detail; this is
the overview.

## The connection

The client dials with the modem's `ATDT host:port` (or a phone number) and
waits for `CONNECT`. Replies starting with `NO C`, `NO D`, `NO A`, `BUSY` or
`ERRO` are shown and end the attempt. After `CONNECT` the line is the server's.

A client in a web browser connects with a WebSocket instead (to the server's
`websocket_port`, see [Hosting](hosting.md#websockets-the-web-client)). The
bytes are the same as on a modem: what the client would send goes in
WebSocket messages (text or binary), and the server's bytes come back as
binary messages. Message boundaries mean nothing; both sides read one
stream. The server never sends modules to the web client. It sends it the
text's colours itself (`K`, below), a sample player page's sounds (`W`), and
the Doors page's 80-column screen (`Y`); files go to and from it with `F`
and `FILE`.

## C64 to server

ASCII lines ending in LF. The C64 and VIC-20 clients send each command after
`HELLO` as the one letter in the Short column, to save room in the client:
the server turns it back into the long word as the line arrives (its log
shows the long words), and takes the long words too, from the web client and
older clients. `HELLO` itself stays whole: it's how the server tells which
client is calling.

| Line | Short | Meaning | Reply |
|---|---|---|---|
| `HELLO PAL` / `HELLO NTSC` | | start of a visit (plain `HELLO` = the first, text-only client; `HELLO VIC20 PAL`/`NTSC` = the VIC-20 client, followed by the module areas it has, `LOW BLK3 BLK5`; see [vic20.md](vic20.md)). `V40` too (`HELLO VIC20 PAL V2 V40`): the 40-column VIC-20 client, which gets the C64's layouts in 40 x 24 and no modules. `V2` after the machine (`HELLO PAL V2`, `HELLO VIC20 PAL V2 LOW`): a client that asks "Allow?" once at the start of a visit when told to, pages help with `HELP n`, takes prompts of several rows and knows hidden boxes (see below) | `L` |
| `GET n` | `G n` | open menu entry n (0-based; in a sub-menu, entry 0 is "< Back") | a page |
| `KEY n` | `K n` | a key for the page's app (PETSCII code) | as for a page |
| `LINE text` | `L text` | the typed answer to an input request | as for a page |
| `CANCEL` | `C` | RUN/STOP instead of typing | as for a page |
| `POLL` | `P` | fetch the update after an `N` notification | as for a page |
| `MENU` | `B` | <- on a full-screen page: bring the menu back | as for a page |
| `HELP n` | `H n` | F1: screen n (from 0) of the page's help; F1 again while it shows asks for n + 1, and after the last screen the first comes again. Plain `HELP` (older clients): the server counts, starting again after any other command | `H` |
| `NOTICES` | `N` | F4: the notices panel (F4 there goes back) | as for a page |
| `MOD text` | `M text` | from a module (`REQUEST` service) | as for a page |
| `ALLOW Y` / `ALLOW N` | `A Y` / `A N` | the visitor's answer to "Allow?" for modules (once a visit, and again whenever the server asks for the question again) | none |
| `FILE name data` | | web client only: a file the visitor picked after an `F` request, name and data in base64 (data `-`: too big to send) | as for a page |
| `PING` | `Z` | keep-alive, every ~2 minutes while idle | none |
| `QUIT` | `Q` | hanging up (F2, also while waiting) | the server closes the line |

A visitor who sends nothing for `idle_minutes` (site.toml, default 30) is
disconnected.

## Server to C64

Messages: type (1 byte), payload length (2 bytes, low first), payload. A reply
to a page request is a series of messages ending with `T`. `N` can arrive on
its own at any time, and so can a small push ending with a one-byte `N`
(see [Pushes](#pushes)).

| Type | Name | Payload |
|---|---|---|
| `L` | layout | see [The layout message](#the-layout-message) |
| `B` | background | flag (0 = none, nothing else follows), 1000 screen codes, 1000 colours, tile count, then (character number, 8 bytes) per tile |
| `P` | picture | colour RAM data (1000), 24 padding, screen colours (1000), 24 padding, bitmap (8000), background colour: it lands exactly in place at $5800 |
| `M` | music | load, init, play (2 bytes each), song (0-based), CIA timer value (2 bytes), then the tune. play = 0: stop the music (nothing follows) |
| `X` | sound effect | frames of: n, then n x (SID register, value); $FF ends. One frame per interrupt |
| `A` | app settings | flags: bit 0 = send unused keys to the server as `KEY n`; bits 1-2 (V2 clients, acted on once after the reply, then cleared) = modules: 1 ($02) ask "Allow?" now if not asked yet this visit, 2 ($04) modules off for the rest of the visit (the client forgets the Y and stops the module), 3 ($06) ask again (the visitor wants them back on: only their Y does that); then, optionally, lines for the "Allow?" screen (zero-terminated ASCII, up to 38 characters each, `$FF` at the end; the client clears them at each new visit) |
| `I` | input request | field x, y, width, max length (up to 120; longer than the field, it scrolls; bit 7: hidden typing, shown as `*`), colour, prompt x, y, prompt length, prompt (screen codes). A prompt longer than the field's width goes on from x on the next rows, a field's width each (V2 clients: the server word-wraps a long prompt onto the rows above the field) |
| `G` | game script | steps, see [Game scripts](#game-scripts); also carries a page's sprites |
| `C` | module | load address (2 bytes), then the module. Empty payload: remove the module |
| `D` | module data | address (2 bytes), then bytes stored there (only inside memory the running module owns: its area, or a part's): data, or code it swaps in |
| `E` | module part | address (2 bytes), then more of the module in another loan area. Only straight after its `C`, in the same reply; up to two |
| `H` | help | zero-terminated ASCII lines, $FF at the end |
| `N` | notification | none: the page has news; the client sends `POLL` when it is ready. With a payload: no `POLL`; it ends a push. The VIC-20 also reads the payload as its notice badge: `2`, colour, two screen codes = show the badge in the top-left corner; `3` = hide it (`1`: nothing) |
| `T` | text | line count, then lines of exactly (box width - 2) screen codes. Always last |
| `F` | a file (web client only) | first byte: 0 = a file starts (size, 4 bytes low first, then its name in UTF-8), 1 = a piece of it (up to 32 KB), 2 = it ends (the browser saves it), 3 = pick a file to send (the most bytes, 4 bytes): the browser's file picker opens on the next RETURN, and the file comes back as `FILE` |
| `W` | sampled sounds (web client only) | first byte: 0 = forget the page's sounds, 1 = a WAV file starts (key 1-9, or 0 for none; play now 0/1; size, 4 bytes), 2 = a piece of it, 3 = it ends. In place of the sample player: keys 1-9 play the page's sounds, 0 stops |
| `Y` | data for a stand-in (web client only) | name length, name, data: for the web client's own versions of modules. `wide80`: the Doors page's 80-column screen, the same commands the wide80 module reads |
| `K` | text colours (web client only) | count, then count runs of: screen offset (2 bytes, 0-999), length, colour. Sent just before every `T`; painted with the text (the C64 gets the same runs through the colour module) |

A picture page with `picture_loading` set comes in two replies: first the
page with that text (say "Image loading...") and an `N` without a payload
just before its `T`, so the client sends `POLL` as soon as it has drawn it;
the answer to that is the `P` and the page's real text. Any client handles
this: it needs nothing new.

The server only sends what changed: no `L` if the layout is the same (apart
from the highlighted entry), no `B` or sprites if they are the same as on the
page before, no `M` if that tune is already playing.

Order within a reply: background and layout, music, sound effect, picture,
module; on app pages then the app settings, the app's sound effect, input
request and module data; then the game script (the page's sprites first,
then an app's drawing, in one `G`); the text last.

### The layout message

| Offset | Meaning |
|---|---|
| 0, 1 | background colour, border colour |
| 2-8 | text box: x, y, w, h, divider 1, frame colour, text colour |
| 9-16 | menu: x, y, w, h, divider 2 (the text box's), frame colour, text colour, highlight colour |
| 17 | number of menu entries |
| 18 | the entry to highlight |
| 19-26 | the text box's frame characters (screen codes): top-left, top-right, bottom-left, bottom-right, horizontal, vertical, divider left end, divider right end |
| 27-34 | the menu's frame characters, the same way |
| 35 ... | the entries, each exactly (menu w - 2) screen codes |

Menu width 0 means no menu (a full-screen page): the cursor keys and RETURN
then go to the page's app. Box width 0 (V2 clients) means no text box at all
(`style = "hidden"`: a module has the screen): no frame, no text. Older
clients get an invisible 3x3 box in a corner instead. A divider is a line across the text box joined
to its frame (├───┤), drawn after the text: its row counted from the top of
the frame (1 = the first row inside), 0 = none. The server sets them from
`===` lines in the text.

### Game scripts

A `G` message is a list of steps, each a step number and its arguments, run
in order and ended by 0.

| Step | Arguments | |
|---|---|---|
| 0 END | | |
| 1 WAIT | frames | 1/60 s each; sprites keep gliding |
| 2 CELLS | x y n colour c1..cn | characters in a row, one colour |
| 3 FILL | x y w h char colour | a rectangle |
| 4 TILE | char b1..b8 | redefine a character |
| 5 SPRITE | i shape xlo xhi y colour flags | flags: 1 multicolour, 2 wide, 4 tall, 8 behind; VIC coordinates |
| 6 HIDE | i | |
| 7 MOVE | i dxlo dxhi dylo dyhi frames | glide; step per frame in 8.8 fixed point, signed |
| 8 SHAPE | slot b1..b63 | sprite shape at $4000 + slot x 64 |
| 9 SNDRESET | | empty the sound bank |
| 10 SOUND | id len b1..blen | store an effect in the bank |
| 11 PLAY | id | |
| 12 MCOLOR | on c1 c2 | multicolour tiles: cells with colour 8-15 use c1/c2 too |
| 13 CLEAR | colour | empty the game layer, redraw the screen |
| 14 COLORS | border background | |
| 15 SPRITES | c1 c2 | all sprites off, glides stopped, multicolour/wide/tall/behind cleared; c1/c2 = the shared sprite colours |

CELLS, FILL and CLEAR draw into the game layer (the background buffer), so
redraws keep the game's picture.

### Pushes

The notice badge (see [Hosting](hosting.md#notices)) reaches the C64 between
replies, without a request: an `X` (the notice's sound) and/or a `G` (SHAPE
into slot 15 if the badge changed, then SPRITE 7 double size; a few seconds
later just HIDE 7), ended by `N` with a one-byte payload. The client acts on
them as they come and sends nothing back, and the page isn't redrawn.

The server only pushes when the C64 is reading: never while it answers a
line, not while help, a picture or "Allow?" is on the screen (until the next
line from the C64, e.g. `PING`), and never more than 200 bytes in two
seconds, so the 256-byte receive ring can't overflow. A reply's own script
also hides a badge whose hide push may have been lost.

**Page sprites** (`[[sprite]]` in `page.toml`) are sent as a script too:
SPRITES with the page's shared colours, then for each sprite n (0-7) a SHAPE
into slot n and a SPRITE n with shape n. A page without sprites after one
with sprites gets just SPRITES, which hides them. Games use shape slots 8-14;
slot 15 and sprite 7 are the notice badge's (a page or game that shows
sprite 7 gets no badge). The server side of this is the `Game` class
in `station_apps.py` (see [Writing apps](apps.md#games)).

## Transfers

While a module moves a file, the line carries frames instead of lines:
`$01`, a type letter, the length (2 bytes, low first), the payload, and a
16-bit sum of the type and payload bytes. The module asks and the server
answers, so nothing arrives while the drive works.

| Module sends | Server answers |
|---|---|
| `G` offset (3 bytes) | `C` offset + up to 6000 bytes of the file, or `Z` past the end |
| `R` batch (2 bytes) | `C` batch + records (track, sector, 256 bytes), or `Z` |
| `U` offset + data | `A` the next offset, or `X` text (refused, e.g. too big) |
| `L` offset + data (the last piece) | `A` or `X` |
| `E` drive status text | `Y`: the transfer is over |

A frame that arrives garbled gets `N`, and the module sends it again.
Pushes (badges, notices) wait until the transfer ends. Afterwards the
module sends the ordinary line `MOD XF END`.

## The C64's memory

| Addresses | What |
|---|---|
| $0400-$07FF | free: module area "low" (the KERNAL's screen, unused) |
| $0801-$0FFF | main client code |
| $1000-$2FFF | music (tunes must load and fit here) |
| $3000-$3FFF | second code block: "Connect to" screen, help, graphics, game scripts, module loader; module services at $3FE9-$3FFF. Stored after the main code in the program file and copied here at start |
| $4000-$43FF | sprite shapes (VIC bank 1 is $4000-$7FFF): page sprites in slots 0-7, game shapes in 8-14, the notice badge in 15 |
| $4400-$47FF | screen, sprite pointers at $47F8 |
| $4800-$4FFF | character set: the ROM font plus background tiles |
| $5000-$57FF | free: module area "vic" |
| $5800-$7F40 | picture (`P`): colour data at $5800, screen at $5C00, bitmap at $6000, background colour at $7F40. Module area "picture" when free |
| $8000-$9FFF | free: module area "high" |
| $A000-$B7FF | background (`B`) and game layer; BASIC ROM is switched off. Module area "background" when free |
| $B800-$BFFF | spare copy of the font, to undo a page's tiles |
| $C000-$C0FF | modem receive ring buffer |
| $C100-$C3FF | layout (`L`); $C200-$C3FF is module area "menu" in full-screen mode |
| $C400-$C4FF | sound effect (`X`) |
| $C500-$C5FF | variables (not in the program file; the module variables are cleared at start) |
| $C600-$C67F | input request (`I`) |
| $C680-$C6F8 | the line being typed |
| $C700-$C7FF | app settings (`A`) |
| $C800-$CBFF | game sound bank (table of 16 at $C800, sounds from $C820) |
| $CC00-$CFFF | game script (`G`); help text (`H`) also lands here |
| $E000-$FEFF | page text (`T`, 7936 bytes), in the RAM under the KERNAL ROM |
| $FFFA-$FFFB | RAM NMI vector (the client's handler), used while the KERNAL is switched off |
| $FB-$FE | the client's zero-page pointers |
| $50-$5F | zero page for modules |

KickAssembler stops with an error if the main code grows past $0FFF, the
second block past its services, or the variables past $C5FF.

## How the client works

**Start.** The program copies its second code block to $3000, copies the ROM
font to RAM, moves the screen to VIC bank 1, switches BASIC ROM off, sets up
the modem (8N1, 38400, receive interrupts on, through the NMI) and hooks its
interrupt routine in front of the KERNAL's. Then it shows the "Connect to"
screen. Every hang-up and abort lands back there: it resets the stack, stops
music and any module, sends `QUIT` if connected, and puts the KERNAL's
interrupt rate back.

**Receiving.** The NMI handler moves every byte from the ACIA into the
256-byte ring buffer at $C000: one status read and one byte per NMI, and
nothing else reads the ACIA's status while bytes may arrive (sending waits a
byte time per byte instead of polling the transmitter). Reading the status
register clears the ACIA's interrupt, so a status read at the moment a byte
arrives can swallow that byte's NMI, and the next byte then overwrites it.
Because the client reads it only right after a byte's own interrupt, that
can't happen. This NMI path is also the cheapest (~65 cycles a byte).

**Timing.** At 38400 baud a byte arrives every ~256 CPU cycles (PAL), and
the screen chip and the KERNAL's interrupt take some of those. The NMI's
path and `recv_msg`'s loop (~70 cycles, reading the ring buffer inline) are
kept short so the client stays ahead during long messages such as a 2-4 KB
background; when they were longer, the ring buffer overflowed during big
replies. Keep code in these two paths lean.

`recv_msg` reads a message's type and length and stores the payload straight into that type's buffer (bytes past the end
of a buffer are dropped). Music goes to its load address; modules and module
data go to their address once the loader has checked it. F2 while waiting
goes back to the "Connect to" screen.

**Acting on a reply.** `handle_msgs` first receives everything up to the
message that ends the reply (usually `T`), so nothing slow happens while bytes
are still arriving. Then it acts in a fixed order: background, layout, music,
sound effect, picture (waits for a key), redraw, text, module (start, data,
redraw), game script (with the page's sprites), input request.

**The page text under the KERNAL.** The text buffer is the RAM at
$E000-$FEFF, under the KERNAL ROM. Received text is stored there directly
(the C64 always writes to RAM, whatever ROM is showing). To read it,
`rd_text` switches the KERNAL off for a few cycles (`$01` from $36 to $35;
the I/O chips stay in) with interrupts held off. An NMI from the modem can
still arrive then; it goes through the RAM vector at $FFFA, which points at
the same handler as the KERNAL's vector at $0318.

**The interrupt.** 50-60 times a second, before the KERNAL's own work: the
module's frame hook, sprite glides, the tune's play routine (with the zero
page it may use saved), and one frame of the sound effect. Each tune gets the
CIA timer value that plays it at its intended speed on this machine.

**Idle.** The main loop reads keys and checks for notifications and pushes.
A byte that isn't a message (the modem's "NO CARRIER") means the line
dropped. About every two minutes it sends `PING`. F4 sends `NOTICES`.

**The screen saver** is a module the server sends (with the logo as data)
after the visitor's saver time without anything but `PING`s, with the reply
to the `POLL` its `N` brings. Its key code sends `MOD SAVER END`; the server
removes it as soon as any line comes (that one, `HELP`, `NOTICES`...) and
holds notifications and pushes while it shows. See `modules/saver`.

**Modules.** The loader sits at the end of the $3000 block:

- `mod_recv` takes `C`, `E` and `D` messages: a module (and each part) must
  lie entirely inside one loan area, and owns the rest of it
  (`mod_first,x`..`mod_end,x`: x = 0 the module, 1-2 its parts); data goes
  only inside the module's own pages. A new module replaces the old one,
  parts and all; an empty `C` removes it.
- `mod_guard` runs before any buffer is filled, and stops a module whose
  pages (or any of its parts') the message would overwrite. Game drawing does the same for the
  background area.
- `mod_act` runs after each reply: it acts on the `A` message's module
  command (ask "Allow?" once a visit, modules off, ask again), asks if a
  module arrived before the question was answered, calls
  init, tells the module about data, and calls its redraw.
- `mod_kill` calls the module's stop, turns CIA 2 interrupts off and gives the
  NMI back to the client.
- The module's entries are reached through jumps the loader points at it
  (`hk_init` ... `hk_redraw`). The frame hook is called from the interrupt
  while the module runs; keys reach it first in the main loop.
- A module can take over the NMI (`NMI_ON`) with a one-byte switch, so
  changing over is safe at any moment. The modem drain has a busy flag, so
  an NMI handler interrupted by its own next timer interrupt never stores
  the same byte twice.

## PAL and NTSC

The client tells the server which machine it is in `HELLO`. The server then
converts sound effect pitches, picks `_pal` / `_ntsc` tunes, works out the
CIA timer for each tune, and the sample timer for modules, so everything
sounds the same on both.
