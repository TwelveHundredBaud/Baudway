# Writing modules

A module is a small machine-code program that a page sends to the C64
client. It runs alongside the client with hooks for every frame, key presses
and data from the server. That way a page can do things the client can't do
by itself, without making the client bigger. The first module is the sample
player (`modules/sampleplayer/`).

Modules are written in KickAssembler, each in its own folder under
`modules/`. Everything a module needs is in `modules/station_module.asm`;
start by copying `modules/template/`.

## The life of a module

1. **The question.** Once a visit the client asks the visitor: "This site may
   run programs (modules) on your C64. Allow modules for this visit? (Y/N)",
   with a few lines from the server under it (site.toml `[modules] about`).
   It asks as the visit starts: after the first page is drawn, or, with an
   intro (site.toml `[intro]`), after its last screen. The question and the
   answer belong to the client: the server can ask for the question, but
   only the visitor's Y lets a module run. The answer goes back to the
   server (`ALLOW Y` / `ALLOW N`).
2. A page's `page.toml` names the module (see [Making pages](pages.md#modules-on-a-page)),
   or its app sends one (`ctx.load_module`).
3. After a Y, the server checks the module (header, size, memory area) and
   that the page leaves its memory area free, then sends it with the page,
   followed by any data for it. (The page the visitor was on when they said
   Y gets its module straight away.) The client stores it, checking it lies
   inside one area.
4. After the whole reply has arrived and the page is drawn, the client calls
   the module's **init**. From then on: **frame** every frame, **key** for
   key presses, **data** when the server sends data, **redraw** whenever the
   client has drawn the page again.
5. The module is stopped (its **stop** is called) when the server removes it
   (the visitor left the page and it isn't kept), when a message would
   overwrite its memory, when another module arrives, when modules are
   turned off, or when the visitor hangs up.

On N nothing runs and the server sends no modules: pages work without their
modules (the boards take posts a line at a time, text shows in one colour,
games are played as text).

**The Modules page** (`pages/47-modules`) lists every module the site's
pages use: what it does, who made it and which pages use it (from each
page's `[module]` `about` and `author`, and `pages/_shared/modules/modules.toml`
for shared ones). Its switch (M) turns modules off for the rest of the visit,
or asks to turn them back on. The rule: **the server may turn modules off**
(the client forgets the visitor's Y and stops the running module), but
**turning them back on always brings up the client's own question again**;
only a Y turns them on.

Not done yet: remembering the answer from one call to the next. If that
ever comes, the client must keep it (fingerprints of the modules the visitor
approved, on the client's own disk), never the server.

A client older than the V2 clients (its `HELLO` doesn't say `V2`)
asks when the first module arrives instead, with the page's `about` line
for that module, as it always did.

## Building and using a module

Copy `modules/template/` to a new folder, e.g. `modules/mymodule/`, and
rename `template.asm` to `mymodule.asm`. Its first line of code imports the
shared definitions one folder up:

```
#import "../station_module.asm"
```

Build it straight into `pages/_shared/modules` (or a page folder) with `-o`:

```
cd modules/mymodule
java -jar KickAss.jar mymodule.asm -o ../../pages/_shared/modules/mymodule.prg
```

Then add it to the page's `page.toml`:

```toml
[module]
file = "mymodule.prg"
# keep = true      # stay loaded on the following pages while they leave its area free
```

The server log says when it sends the module (`module ... at $0400 (low area,
97 bytes with its data)`) or why it can't.

## Memory areas

The client lends out memory it only needs on some pages. A module is
assembled to run at a fixed address inside **one** area (`* = AREA_LOW`, or
any address further inside an area), and owns everything from there to the
end of the area. (One that needs more than one area comes in parts: see
[Modules in parts](#modules-in-parts).)

| Area | Addresses | Size | Free on |
|---|---|---|---|
| `AREA_LOW` | $0400-$07FF | 1 KB | every page |
| `AREA_HIGH` | $8000-$9FFF | 8 KB | every page |
| `AREA_VIC` | $5000-$57FF | 2 KB | every page |
| `AREA_PICTURE` | $5800-$7FFF | 10 KB | pages without a full-screen picture |
| `AREA_BACKGROUND` | $A000-$B7FF | 6 KB | every page except app pages (game layer); the page then shows no background picture |
| `AREA_MENU` | $C200-$C3FF | 512 B | full-screen pages (menu hidden) |

- The vic and picture areas are inside the VIC bank ($4000-$7FFF), so a
  module there can also hold sprite shapes (sprite pointer = (address -
  $4000) / 64) or a character set. The vic area is the only part of the bank
  that is free on every page.
- The high area is the biggest one that is always free: room for a large
  module or a long table of data.
- End your source with a check, as the template does:
  `.errorif * > AREA_LOW_END, "The module does not fit in its area"`.
- If a message for the page would overwrite the module's pages anyway, the
  client stops the module first.
- A module in the background area takes priority over the background
  picture: its page is shown without one, and the next page sends its
  picture again.
- The screen saver (`modules/saver`) is a module in the vic area: when it's
  due, it replaces the colour module (which comes back afterwards), but
  never a page's own module.

## Modules in parts

A module bigger than one area, or one that needs memory of two kinds, can
come in up to three files: the module itself (with its header, as always)
and up to two **parts**, each in an area of its own. Typical uses: code in
the high area with its sprite shapes or character set in the vic area
(where the C64's graphics chip can see them), or on the VIC-20 code in block
5 with its screen data in block 3. A part is a plain .prg (its load address,
then the bytes): no header.

KickAssembler writes the files from one source with segments, so labels in
one part can be used in the others:

```
#import "../station_module.asm"

.segmentdef Code [start=AREA_HIGH]
.segmentdef Gfx  [start=AREA_VIC]
.file [name="mymod.prg",     segments="Code"]
.file [name="mymod_gfx.prg", segments="Gfx"]

.segment Code
header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        ...                             // (as in the template)

.segment Gfx
ship:   .fill 63, 0                     // a sprite shape: pointer (ship - $4000) / 64
```

On the page: `parts = ["mymod_gfx.prg"]` under `[module]` (`vic20_parts` for
a VIC-20 module), or `ctx.load_module("mymod.prg", parts=["mymod_gfx.prg"])`
from an app. The server sends them together (the module, then its parts),
only to pages where every one of their areas is free, and the client stops
the whole module if a page needs any of them. Its data area stays in the
module's own area.

## Swapping code (overlays)

A module doesn't have to hold all its code at once. It can keep a **slot**
in its memory (in its own area or a part's) and have the server swap code
into it as needed: the combat code while the player fights, the map code
while they walk. A 2 KB overlay takes about half a second at 38400 baud.

- The module asks with `REQUEST` from its key code, e.g. `LOAD COMBAT`.
- The page's app answers in `module(ctx, text)` with
  `ctx.module_overlay("combat.prg")`: the .prg goes to its own load address,
  which must lie inside memory the module owns (not over its header).
- The module's data hook is called after the reply with X/Y = the address:
  the overlay is all there now.

**The rule that keeps it safe:** your frame code runs from the interrupt
while the bytes arrive. If it called into the slot then, it would run
half-written code. So the module stops using the slot *before* it asks
(a `ready` flag that frame checks, cleared in the key code), and sets it
again only in the data hook.

Overlays are assembled for the slot's address. Give each one the same few
jumps at its start (frame, start, redraw, stop, say), so the core can call
whichever is loaded. `modules/overlays` is a complete example: a core in
the high area with a slot at $9000, two overlays, and the page that serves
them (`pages/48-examples/49-overlays`). With KickAssembler you can also
build the core and its overlays from one source, with a segment per file
(as in [Modules in parts](#modules-in-parts)), all the overlays' segments
starting at the slot.

## The header

The first bytes of every module, at its load address, in this order:

```
header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init                        // +4
        jmp stop                        // +7
        jmp frame                       // +10
        jmp key                         // +13
        jmp data                        // +16
        jmp redraw                      // +19
        .word data_start, data_end      // +22: or 0, 0 for no data area
```

| Entry | When | Details |
|---|---|---|
| `init` | once, after the visitor allowed the module | Set up and draw. The page is already on screen, and data sent with the module is already in place. |
| `stop` | before the module is removed | Stop timers, silence the SID, put back what you changed (vectors, VIC registers, the screen). |
| `frame` | every frame (50/60 times a second) from the interrupt | Keep it short. A, X, Y are free to use. |
| `key` | a key press | A = the key (PETSCII, as from GETIN). Return with carry set if you used it, carry clear to let the client have it. F1, F2 and F4 never come here. |
| `data` | the server sent a data block | X/Y = its address (low/high), A = its length (low byte). Called once, after the reply has arrived: when a reply brings several blocks (say an app's `ctx.module_send` and the page's colours), X/Y names only the last one, so check your own data for what's new (the boards editor marks its edit block as taken). |
| `redraw` | the client has just drawn the page again | New page text, after the help screen, after an update: draw your things again. |

An entry you don't need can jump to an `rts` (for `key`: `clc`, `rts`).

The data area is where the server may put the page's data for the module:
`[module.samples]` and `[[module.data]]` in `page.toml`, and
`ctx.module_send()` from an app. It must lie inside the module's memory.

## Rules

- **Zero page $50-$5F is yours** (`ZP` .. `ZP+15`). The client and the KERNAL
  leave it alone. Your frame (and NMI) code can interrupt your other code, so
  give each its own locations. Don't use $FB-$FE (the client's).
- Keep $01 as it is ($36: BASIC ROM off, KERNAL and I/O on).
- Don't use the RAM under the KERNAL ($E000-$FFFF): the page text lives
  there, and the RAM vector at $FFFA is the client's.
- Don't touch $DD00 (VIC bank), the vectors at $0314/$0315 and $0318/$0319,
  the ACIA (except as described for NMI handlers), or memory outside
  your area. CIA 2's timers are yours.
- The text screen is at `SCREEN` ($4400), colours at `COLOR_RAM` ($D800), the
  font at `CHARSET` ($4800). The client redraws the page often; draw again in
  `redraw`.
- **Reading the font:** a page's background picture is stored in the
  character codes its text doesn't use, the reversed letters (128 and up)
  included, so on such a page `CHARSET` has bits of the picture in it. A
  module that copies glyphs from `CHARSET` (to draw its own screen, as
  Greedy does) wants `clean_font = true` under the page's `[module]`: the
  server then never gives that page a background picture (and logs why).
- **A screen of your own:** a module that draws the whole screen itself
  (a bitmap, like `wide80`) can hide the client's text box: `style =
  "hidden"` in the page's `[fullscreen_box]`, or `ctx.box(hidden=True)` from
  its app. The client then draws no box and no text at all.
- **While `MOD_COVERED` is nonzero, don't draw.** The help screen, a picture,
  or the "Allow?" question is showing, and colour RAM
  belongs to the picture then.
- Page music plays from the interrupt and sets the SID volume every frame. A
  module that makes sound itself wants `music = "none"` on its page.

## The modem's address

The client can be built for the modem at $DF80, $DF00 or $DE00 (a `-define`
on the KickAssembler command line, see [Running a server](hosting.md)), and it
keeps the address at `MOD_ACIA` ($3FEA, 2 bytes; services version 2 and up). Most
modules never read the modem: `ACIA_DRAIN` moves its bytes for them. A module
with its own NMI handler that does (like the sample player) labels those
reads and copies the address into them in `init`, about 4 bytes each:

```
init:   lda MOD_ACIA+1          // the high byte: the same for all
        sta rd_status+2
        sta rd_data+2
        lda MOD_ACIA
        sta rd_data+1
        ora #1                  // status is one above (the address is even)
        sta rd_status+1
        ...
rd_status: lda ACIA_STATUS
rd_data:   lda ACIA_DATA
```

So one build of a module works with every client.

## Services

Call these with `jsr`. They are at fixed addresses at the end of the client's
$3000 block.

| Service | Address | What it does |
|---|---|---|
| `ACIA_DRAIN` | $3FEE | Moves received modem bytes into the client's buffer. Carry set if there were any. Uses A, X. For your own NMI handler. |
| `NMI_ON` | $3FF1 | X/Y = your NMI handler: from now on every NMI goes there. Call it before starting CIA 2 timer interrupts. |
| `NMI_OFF` | $3FF4 | NMIs back to the client. Stop CIA 2 first. |
| `REQUEST` | $3FF7 | X/Y = zero-terminated ASCII text. Sends `MOD text` to the server (the page app's `module(ctx, text)`) and handles the reply. Only from your key code. |
| `SFX` | $3FFA | A/X = a sound effect in the client's format (frames of: n, then n x (SID register, value); $FF ends), played from the interrupt. |
| `REDRAW` | $3FFD | Redraw the page (frames, menu, text). Doesn't call your `redraw`. |
| `MOD_COVERED` | $3FEC | (a byte) nonzero while the page is covered |
| `MOD_VERSION` | $3FED | (a byte) the services version, 3 |
| `MOD_ACIA` | $3FEA | (2 bytes) the modem's address: `ACIA_DATA` there, `ACIA_STATUS` one above (version 2) |
| `MOD_TEXTCOL` | $3FE9 | (a byte, version 3) a module that colours **all** the page text sets it nonzero in `init` and 0 in `stop`: see below |

**`MOD_TEXTCOL`** (version 3): a module that paints every cell of the text
box itself (the box's text colour, then its own colours on top) sets this.
The client then draws the text in the background colour and calls the
module's `redraw` right after every draw of the text (paging too), so
coloured text never shows in the plain text colour first. The colour module
does this; leave rows with a line across the box (`L_BDIV1`, `L_BDIV2`)
alone, they're in the frame's colour. Check `MOD_VERSION` first: an older
client has no such byte.

`station_module.asm` also names the page layout (`L_BX`, `L_BY`, `L_BW`,
`L_BH`, `L_MW` ... at $C100, read only), `PAL_FLAG`, the key codes, and the
addresses below.

## Your own NMI handler

For timer interrupts faster than once a frame (sample playback), use CIA 2's
timer, which interrupts through the NMI. The modem interrupts through the NMI
too, so your handler has to serve both:

1. Save the registers you use.
2. Read $DD0D (this acknowledges CIA 2). Bit 0 set: do your timer work.
3. `jsr ACIA_DRAIN`. Carry set (there was a modem byte): go back to 2.
4. Restore the registers, `rti`.

Why the loop: an NMI is only noticed when the line goes from quiet to
active. If the timer and the modem both hold it, the next event is missed and
both go silent for good. A pass that finds no modem byte may end the handler
safely.

One catch: reading the ACIA's status (as `ACIA_DRAIN` does) clears the
modem's interrupt, so a byte that arrives at that very moment gets no NMI of
its own. Your timer catches it at its next interrupt, as long as that comes
before the next byte: at 38400 baud a byte arrives every 260 us, so run the
timer at least 4500 times a second (every 222 us) while you hold the NMI.
Hold the NMI only while your timer runs: when it stops, turn it off and call
`NMI_OFF`, so the client's own handler (which reads the status only right
after a byte's interrupt, so it has no such race) takes over again.

Your handler may run while the KERNAL ROM is switched off for a moment (the
client reads the page text from the RAM under it), so it must not call the
KERNAL, and must leave $01 alone. The I/O chips are always in.

Keep the handler short, well under the time between two timer interrupts.
Your handler can be interrupted by its own next timer interrupt;
`ACIA_DRAIN` copes with that. For speed, the sample player does
`ACIA_DRAIN`'s work itself, using `ACIA_STATUS`, `ACIA_DATA`, `RX_BUF` and
`RX_HEAD` with its own busy flag. Copy its `nmi` routine if you need the same.

Order matters:

```
        ldx #<nmi                       // when the timer is needed
        ldy #>nmi
        jsr NMI_ON
        ...                             // later: set up and start CIA 2 timer A
        lda #$81
        sta $dd0d

        lda #$7f                        // when it isn't (and at stop)
        sta $dd0d                       // CIA 2 interrupts off
        lda #0
        sta $dd0e                       // timer stopped
        lda $dd0d                       // anything pending cleared
        jsr NMI_OFF
```

If a module forgets, the client turns CIA 2 interrupts off and takes the NMI
back after calling its `stop`.

## Talking to an app

On an app page, the module and the app can talk (see
[Writing apps](apps.md#apps-and-modules)):

- `REQUEST` (from the key hook) sends text to the app's `module(ctx, text)`.
  The reply is handled as for a key press, and the client calls your
  `redraw` afterwards.
- The app's `ctx.module_send(offset, data)` arrives in your data area, and
  your `data` entry is called.

## The template

`modules/template/template.asm` is a working module in the low area: a pulsing dot in
the top-right corner (frame hook) that changes colour when you press C (key
hook). It shows every entry, the zero page, `MOD_COVERED`, and putting the
screen back in `stop`.

## The colour module

`modules/colortext/colortext.asm` (about 190 bytes, low area) colours the page text.
The server sends a list of runs into its data area with each new text (a
count, then 4 bytes per run: screen offset 0-999, length, colour), and the
module paints colour RAM in `init`, `data` and `redraw`, unless `MOD_COVERED`
is set. With a version 3 client it paints the whole box (the text colour,
then the runs) and sets `MOD_TEXTCOL`, so the colours are there as soon as
the text is. See "Coloured text" in [Running a server](hosting.md#coloured-text).
It is a good example of a module that only uses the data and redraw hooks.

## The boards editor

`modules/boardedit/boardedit.asm` (about 2.9 KB, high area) is the message
boards' module (pages/30-communication/15-boards/page.toml `[module]`). It does two jobs:

- **Colours**, like the colour module: runs at offset 0 of its data area
  (up to 127, so the page has `color = true` and `color_bytes = 512`).
- **Writing** posts on the C64. The boards app sends an edit block to offset
  512 (`ctx.module_send`): command 1, the first row and the number of rows
  of the editing area and the counter's row (rows inside the text box), the
  most characters (2 bytes), the text colour (255: the box's), then the
  text to start with (ASCII, `\` for £, `|` for RETURN, 0 at the end).
  The module turns those rows into an editor: word wrap at spaces as you
  type, the CRSR keys move anywhere (up and down keep the column), DEL and
  INST, HOME to the start, RETURN for a new paragraph, £ codes in colour as
  you type, and a counter like `153/2000`. While it edits, every key is
  its own.
- **F7 or CTRL+S** sends the post with `REQUEST`: `MOD P` and up to 240
  characters while more follows, then `MOD D` and the rest. **RUN/STOP**
  asks "Throw it away? (Y/N)" and sends `MOD X`. The app's
  `module(ctx, text)` collects the parts, and ends the editing with an
  edit block whose command is 0.

The text lives in the module's memory (posts up to 4000 characters fit;
config.toml `max_chars` sets the most, 2000 by default). The app checks
`ctx.module_name` to know the editor is there; without it (no module, or
the visitor said no to "Allow?") posts are typed a line at a time.

## VIC-20 modules

The VIC-20 client runs modules too: header `SNV1`, the definitions in
`modules/station_module_vic20.asm`, areas main ($2800-$2FFF, always),
blk3, blk5 and low (when fitted). See [vic20.md](vic20.md#modules).
`modules/vicdoor/vicdoor.asm` (about 630 bytes, main) is the Doors page's
window for the VIC-20: runs of characters, scrolling and a copy to redraw
from (commands 1 show rows, 2 off, 3 clear colour, 4 run y x n colour codes,
5 cursor x y, 6 scroll dir top bottom; `VicView` in station_doors.py
writes them). Build it into `pages/_shared/modules` (or the Doors page's
folder):

```
cd modules/vicdoor
java -jar KickAss.jar vicdoor.asm -o ../../pages/_shared/modules/vicdoor.prg
```

## The wide screen (80 columns)

`modules/wide80/wide80.asm` (about 3 KB, high area) gives door games an
80 x 25 screen: a hires bitmap with a 4x8 font, 80 characters a row.
The Doors page (pages/35-games/15-doors) sends it with `ctx.load_module` when a
member has the wide screen on; it isn't in page.toml. Build it into
`pages/_shared/modules` (or the Doors page's folder):

```
cd modules/wide80
java -jar KickAss.jar wide80.asm -o ../../pages/_shared/modules/wide80.prg
```

- **Memory:** code and the font at $8000-$8BFF, a second copy of the font
  (made at start) at $8C00, a copy of the screen (80 x 25 codes at $9000,
  40 x 25 colours at $97D0), the data area at $9BB8-$9FFF. The bitmap is in
  the picture area ($6000, its colours at $5C00): free on the Doors page,
  which has no full-screen picture. The module only switches the display to
  the bitmap while the server says so and nothing covers the page (help,
  "Allow?") and the menu is hidden; it copies the sprite pointers so the
  notice badge still shows.
- **Colours:** each 8x8 cell has its own colour and background, so two
  characters share them. The server picks (a space takes its neighbour's).
- **The font** is made by `font4x8.py` (`python3 font4x8.py > font.asm`):
  codes 32-126 are ASCII, 0-31 and 127 lines, blocks, arrows and card suits
  (`WIDE_GRAPHICS` in station_doors.py maps Unicode to them); bit 7
  reverses a character.
- **Commands** in the data area (one block per reply, from offset 0, ended
  by 0): 1 show (redrawn from its own copy), 2 off, 3 clear (colour), 4 run
  (y, x, n, n codes, then a colour for each pair of columns it touches), 5
  cursor (x, y; x = 255 none), 6 line (row 0 or 24, 80 codes, 40 colours:
  scrollback), 7 fill (y, x, n, code, colour). `WideView` in
  station_doors.py writes them.
- **Scrollback:** F5, then CRSR up/down. The module scrolls the bitmap
  itself (about 0.15 seconds a line) and asks for the line coming into view
  with `REQUEST`: `MOD SB n row` (history line n, 1 the newest; the app
  answers with a line command). CRSR down brings live lines back from its
  copy. F5 again, or any other key (which then goes to the door), redraws
  the live screen from the copy (under a second). The border is grey
  while it's scrolled back.

## The sample player

`modules/sampleplayer/sampleplayer.asm` lives in the picture area ($5800) and plays 4-bit
samples through the SID volume register, one per CIA 2 timer interrupt.

- Keys 1-9 play sample 1-9, 0 stops; other keys go to the client.
- It takes the NMI only while a sound plays. When a sound ends, the timer
  keeps looking at the modem until the next frame, which gives the NMI back
  to the client; between sounds the player costs no time at all.
- When a sample starts, it sets all three voices to a steady level so the
  volume register is heard on every SID (6581, 8580, FPGA SIDs), and turns
  the filter off.
- Its handler takes about 80 cycles per sample: at 5000 per second, 40% of
  the C64's time while a sound plays. Modem bytes keep arriving meanwhile;
  the rate is at least 4500, so every byte is checked for in time.
- The frame hook draws a 16-cell level meter, if the page asked for one.

The server builds the sample bank from the page's WAV files into the
player's data area (from just after the player to $7FFF, about 9.5 KB):

```
+0   count of samples (up to 9)
+1   meter x      +2  meter y      +3  meter on (0/1)      +4  meter colour
+5   per sample, 6 bytes: start address, end address, CIA timer value (LE words)
...  the samples: 4 bits each, two per byte, high nibble first, 8 = silence
```

The timer value is worked out for the visitor's machine (PAL or NTSC), so
samples play at the same speed on both. Other modules can use the same format
with `[module.samples]`.

## The file movers

`modules/files` has three high-area modules for the Files page, sharing
`xfer.asm`: `download.asm` (a file to the drive), `diskwrite.asm` (a disk
image onto a disk with B-P/U2, formatting first) and `upload.asm` (a file
from the drive, PRG or SEQ). The app writes a job block at the start of the
data area ($87C0: what to do, the drive, where the progress bar goes, the
file names), then the module takes the NMI, polls the ACIA itself and
swaps frames with the server ([the protocol](protocol.md#transfers)),
using the KERNAL's disk routines between frames. It reports with the
`REQUEST` text `XF END`. Build each into the Files page's folder
(`xfer.asm` is only included, not built on its own):

```
cd modules/files
java -jar KickAss.jar download.asm -o ../../pages/36-files/download.prg
java -jar KickAss.jar diskwrite.asm -o ../../pages/36-files/diskwrite.prg
java -jar KickAss.jar upload.asm -o ../../pages/36-files/upload.prg
```
