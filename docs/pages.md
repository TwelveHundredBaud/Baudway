# Making pages

Every page is a folder in `pages/`. To make one, copy `pages/_template` to a
new folder, edit `text.txt`, and set what you like in `page.toml`. Visitors
see the change the next time they connect; nothing needs restarting.

## Page folders

- Folders are listed in the menu **in name order**, so start their names with
  numbers: `10-welcome`, `20-news`, `30-gallery`. Leave gaps so pages can go
  in between later.
- The menu title comes from the folder name without the number:
  `48-examples/25-gallery` becomes "Gallery". Set `title` in `page.toml` for anything else.
- Folders starting with `_` or `.` are not pages. `pages/_shared` holds files
  several pages use, sorted into folders: `modules/` (.prg), `sfx/` (.sfx) and
  `sid/` (.sid); pictures (.png) sit in `_shared` itself. A page that names
  a file looks in its own folder first, then in `_shared` (the folder for
  that kind of file, then `_shared` itself, so older files right in
  `_shared` still work).
  `pages/_template` is the page to copy.

A page folder can contain:

| File | What it does |
|---|---|
| `page.toml` | settings for the page (all optional, see below) |
| `text.txt` | the page text |
| `background.png` | a 320x200 picture behind the text box and menu |
| `picture.png` / `picture.kla` | a full-screen picture shown when the page opens |
| `music.sid` | music for the page (or `music_pal.sid` / `music_ntsc.sid`) |
| `sound.sfx` | a sound effect played when the page opens |
| `help.txt` | the page's own F1 help (see [Hosting](hosting.md#the-help-screen-helptxt)) |
| sprite PNGs | listed in `page.toml` |
| `app.py`, `config.toml` | for app pages (see [Writing apps](apps.md)) |
| a module `.prg` | for pages with a module (see [Modules on a page](#modules-on-a-page)) |
| page folders | make it a sub-menu (see [Sub-menus](#sub-menus)) |

## page.toml at a glance

TOML wants plain `key = value` settings first and `[sections]` after them,
so keep that order. Everything is optional. This is an overview (the
sections are shown empty); each part is explained below, and
`pages/_template/page.toml` has every setting with comments.

```toml
title = "My page"          # menu title
type = "text"              # "text", "app" or "menu"
text = "text.txt"          # the file holding the page text
hidden = true              # leave the page out of the menu
access = "guest"           # who may open it: "guest", "user", "moderator", "owner"
login_text = "..."         # what guests see if they reach a page for users

music = "theme.sid"        # or "none" for silence
song = 2
sound = "click.sfx"
background_image = "space.png"     # or "none"
picture = "photo.png"              # or "none"
picture_background = "blue"
picture_loading = "Image loading..."   # the page's text while the picture arrives
fullscreen = true
sprite_mc1 = "black"
sprite_mc2 = "white"
resume = true              # app pages: keep a game while the visitor is away
vic20 = false              # the page needs a C64: VIC-20 visitors are told so
vic20_text = "..."         #   (in these words)

[screen]                   # layout changes for this page only
[box]
[menu]
[fullscreen_screen]        # layout in full-screen mode (menu hidden)
[fullscreen_box]
[[sprite]]                 # one per sprite, up to 8
[module]                   # a module for the C64
```

Colour and frame style names are listed in [Hosting](hosting.md#sitetoml).

VIC-20 visitors (see [The VIC-20 client](vic20.md)) get text only, in the
site's `[vic20]` layout: a page's own layout, background, picture, sprites
and music don't apply to them, and they get a module only if `[module]`
names a VIC-20 one (`vic20 = "x.prg"`). A `help_vic20.txt` in the page's
folder is their help (20 characters a line).

## Text

`text.txt` is plain text (UTF-8). The server fits it to the text box:

- Long lines are word-wrapped to the box width. A line starting with spaces
  keeps its indent on every wrapped line, so lists and tables stay tidy.
- Blank lines are kept.
- A line with only `---` starts a new screenful.
- Curly quotes, dashes and `…` are turned into plain characters. Characters
  the C64 doesn't have become `?`. `[`, `]`, `^`, `£` and `@` are fine.
- A page can hold up to 200 lines and 8 KB of text after wrapping; anything
  past that is cut off. The visitor pages through with SPACE and CRSR LEFT,
  and the box shows "more" in its bottom frame while more text follows.

**Colour and reverse.** Text can carry codes that start with the £ key, the
same codes visitors type in posts and mail (`station_text.py`):

| Code | Gives | Like on the C64 |
|---|---|---|
| `£1` to `£8` | black, white, red, cyan, purple, green, blue, yellow | CTRL+1 to 8 |
| `£!` `£"` `£#` `£$` `£%` `£&` `£'` `£(` | orange, brown, light red, dark grey, grey, light green, light blue, light grey | C=+1 to 8 (shift+1 to 8) |
| `£)` | back to the box's text colour | |
| `£9` / `£0` | reverse on / off | CTRL+9 / CTRL+0 |
| `££` | a £ sign | |

```
Welcome to £3The Cave£)! Today's special: £9free coffee£0.
```

**Lines across the box.** A line that is just `===` becomes a line across
the text box, joined to the frame on both sides (├───┤), in the frame's
colour: under a title, between parts of a page. The first two on a screen
are joined to the frame; any more (and any on a page too long for the box)
are plain lines in the text colour.

```
Welcome to The Cave
===
News, games and good company.
```

Codes last to the end of their line. Reverse always shows. Colours show on
C64s running a module that shows them: the page's own (`[module]` with
`color = true`, like the message boards'), or the colour module for every
page (site.toml `[text] color_module`, see
[Running a server](hosting.md#coloured-text)). And only on text that fits in
the box (a page the visitor pages through shows in the box's colour).

## Layout

The site's layout is in `site.toml` (`[screen]`, `[box]`, `[menu]`). A page
can change any of those settings for itself:

```toml
[box]
style = "checker"
frame = "green"
text = "light_green"
```

```toml
[screen]
background = "blue"
border = "light_blue"

[menu]
highlight = "light_green"
```

You only list what changes. If the result doesn't fit on the screen, the
server uses the site layout and logs why.

### Frames

`style` picks the frame of the text box or the menu: `"none"`, `"lines"`,
`"solid"` or `"checker"`, or a frame of your own as a list of 8 screen codes:
top-left, top-right, bottom-left, bottom-right, horizontal, vertical, and the
left and right ends of a line across the box (`===`, above):

```toml
[box]
style = [0x70, 0x6E, 0x6D, 0x7D, 0x40, 0x5D, 0x6B, 0x73]   # the same as "lines"
```

**Fixed dividing lines.** For a page whose layout never changes, such as a
fixed header at the top of the box, the lines can be set in `page.toml`
instead of with `===`:

```toml
[box]
dividers = [1]          # a line on row 1 of the box (0 = the first row inside the frame)
```

Up to two rows. The line is drawn on that row, so that row of the text
doesn't show: leave it empty (for a one-line header, put the header on row 0
and the line on row 1). `[fullscreen_box]` takes `dividers` too. They're
used whenever the page's text has no `===` lines; `===` is the better choice
when the text can wrap differently (menu mode and full-screen mode have
different widths) or when an app shows different screens.

Text longer than the box: the C64 pages through it a screenful at a time,
and fixed lines stay where they are. So every screenful starts with the
same rows down to the last fixed line (the header, and the empty row under
it), and the rest of the text follows under them. (`===` lines in text
longer than the box are plain lines, not joined to the frame.)

Screen codes are what the C64 puts in screen memory, not PETSCII: 0x40 ─,
0x5D │, 0x70 ┌, 0x6E ┐, 0x6D └, 0x7D ┘, 0x6B ├, 0x73 ┤, 0xA0 a solid block,
0x66 a checkerboard; add 0x80 to any for its reverse. The client uses the
upper/lower case character set, so 0x41-0x5A are capital letters there, not
graphics. The server sends the characters with the layout and the client
draws the frame with them.

## Full-screen pages

```toml
fullscreen = true
```

hides the menu while the page is shown. The text box then uses
`[fullscreen_box]` (by default the whole screen, 40x25) and the colours
in `[fullscreen_screen]`:

```toml
fullscreen = true

[fullscreen_screen]
background = "green"

[fullscreen_box]       # messages at the bottom
x = 0
y = 19
w = 40
h = 6
style = "lines"
frame = "white"
text = "white"
```

The visitor presses <- to bring the menu back. App pages can also switch with
`ctx.fullscreen(True)` / `ctx.fullscreen(False)`.

The two modes have names used throughout the docs:

- **Menu mode:** the menu is on screen. It has the cursor keys, so lists in
  apps are numbered (1-9) and letter shortcuts work.
- **Full-screen mode:** the menu is hidden (`fullscreen = true`, or after
  `ctx.fullscreen(True)`). The page gets the cursor keys, and lists are
  chosen with CRSR up/down and RETURN.

## Backgrounds

A 320x200 PNG behind the text box and menu: `background.png` in the page
folder, or `background_image = "name.png"` (page folder or `_shared`), or the
site's `[screen] background_image` for pages without their own.
`background_image = "none"` turns it off for one page.

How it is turned into characters:

- The page's background colour (`[screen] background`) is the "empty" colour.
  Each 8x8 block can have **one** other colour (the nearest C64 colour to what
  is in the PNG).
- Parts under the text box and menu aren't sent.
- The block shapes become redefined characters. About 130 different blocks
  fit (the rest of the font is kept for text); a detailed picture is
  simplified by merging similar blocks, and the log says how many tiles it
  used and whether it had to merge.
- Keep backgrounds simple: large shapes, outlines, skylines and starfields
  look best.

Moving to a page with the same background doesn't send the picture again:
the C64 keeps it and just redraws it. "Same" means the same picture, the same
background colour, the text box and menu in the same places, and the same
menu titles. If any of those differ, the picture is sent again.

A page whose module uses the background area (see [modules.md](modules.md))
is shown without a background picture: the module gets that memory. The
next page with a picture sends it again.

## Full-screen pictures

A picture shown in multicolour bitmap mode when the page opens; any key goes
on to the page text. Use `picture.png`, `picture.kla` or `picture.koa` in the
page folder, or `picture = "photo.png"`. `picture = "none"` turns it off.

- A 160x200 PNG, or 320x200 (each pair of pixels is averaged), or a Koala
  file from a C64 paint program (used as it is).
- Each 4x8 block can use the background colour plus 3 others. The
  background colour is the most common one unless you set
  `picture_background = "blue"`. Extra colours in a block become the nearest
  of the ones allowed.
- About 10 KB to send: roughly 3 seconds at 38400 baud. Meanwhile a line
  can show in the middle of the text box: `picture_loading = "Image
  loading..."` in page.toml (or for every picture page, `[screen]
  picture_loading` in site.toml; empty: none). The server sends the page
  with that as its text first, and the picture and the real text a moment
  later (the client asks for them by itself), so every client shows it.
  Then the picture; the page comes back after a key, as before.
- Pictures drawn in another common C64 palette (Pepto, VICE's, CCS64,
  Community Colors) keep their colours: a colour that is exactly one of
  those palettes' is that colour; only other colours are matched to the
  nearest (in the Colodore palette).

A page with a picture can't have a module in the picture memory area
(see [Modules on a page](#modules-on-a-page)).

## Sprites

Up to 8 sprites per page, from PNG files in the page folder or `_shared`.
Put the `[[sprite]]` entries at the end of `page.toml`:

```toml
sprite_mc1 = "black"     # shared colours for multicolour sprites (top of the file)
sprite_mc2 = "white"

[[sprite]]
image = "ufo.png"
x = 100                  # pixels from the left (0-319)
y = 60                   # pixels from the top (0-199)
multicolor = false
expand_x = false         # double width
expand_y = false         # double height
behind = false           # true: text and background characters cover it
color = "cyan"           # optional: overrides the colour found in the PNG
```

- Hi-res sprites are 24x21 pixels in one colour.
- Multicolour sprites are 12x21 (or 24x21 drawn with double-wide pixels):
  their own colour plus `sprite_mc1` and `sprite_mc2`.
- Transparent pixels are see-through. In a PNG without transparency, the
  colour of the top-left pixel is see-through.
- With all 8 sprites, the page uses sprite 7, which the notice badge
  normally borrows for a few seconds. Visitors then hear new notices on that
  page but don't see the badge.

## Music

SID tunes in PSID format, played from the interrupt:

- `music.sid` in the page folder plays on that page.
- Or `music = "theme.sid"` (page folder or `_shared`), with `song = 2` to pick
  a song from the file (default: the file's start song).
- Pages without music play the site music from `site.toml` `[sound]`, or
  nothing. `music = "none"` makes one page silent even with site music.
- A tune that is already playing carries on when the next page wants the
  same one.
- For `theme.sid` the server first looks for `theme_pal.sid` or
  `theme_ntsc.sid` to match the visitor's machine. A tune written for the
  other machine is played at the right speed, but its pitch is slightly off.

Tunes must load and fit in **$1000-$2FFF** (8 KB). The server refuses RSID
files (save them as PSID), Compute! Sidplayer tunes, and tunes without a play
routine, and logs why.

## Sound effects

`sound.sfx` in the page folder plays when the page opens, or
`sound = "click.sfx"` (page folder or `_shared`). A `.sfx` file is text, one
line per frame (1/60 s, or 1/50 s while a PAL tune plays):

```
# A short rising "blip"
ad=$08 sr=$00 pw=2048 freq=880 wave=pulse+gate
freq=1100
freq=1320
wave=pulse
wait 6
```

| Setting | Meaning |
|---|---|
| `freq=Hz` | pitch in Hz (converted for PAL or NTSC, so it sounds the same) |
| `wave=pulse+gate` | `triangle`, `saw`, `pulse`, `noise`; `+gate` starts a note, leave gate off to let it fade; also `+sync`, `+ring` |
| `pw=0-4095` | pulse width (2048 = square) |
| `ad=$09`, `sr=$00` | attack/decay and sustain/release, one hex digit each |
| `volume=0-15` | master volume (only matters when no music plays) |
| `voice=1` / `2` / `3` | which voice the following lines use (default 3; it stays in effect) |
| `r0=` .. `r24=` | any SID register directly, e.g. `r23=$f1` |
| `wait N` | N quiet frames |

Numbers can be decimal, `$hex` or `0xhex`; `#` starts a comment. An effect
can be about 80 frames long (256 bytes once converted). A tune playing at the
same time may use voice 3 too, so keep effects short.

## Sub-menus

A page folder that holds page folders of its own is a sub-menu:

```
pages/48-examples/50-more/
    page.toml        title = "More pages"
    text.txt         shown when the sub-menu opens
    10-hello/
    20-tune/
    30-deeper/
        10-bottom/
```

- Choosing it shows its pages in the menu, with "< Back" first (set the
  wording with `back = "..."` in `site.toml` `[menu]`). Sub-menu entries show
  a ">" after their title. Sub-menus can go as deep as you like.
- `type = "menu"` makes any folder a sub-menu.
- The sub-menu's layout settings and music carry on into the pages inside,
  unless they set their own.
- **A full menu:** the C64 holds 20 entries with a 38-wide menu (a narrower
  menu holds more). If a menu has more pages than fit for a visitor, its
  last row becomes "More >", a sub-menu with the rest (the wording is
  `more = "..."` in `site.toml` `[menu]`). Owners see the most pages, so
  they meet it first. Grouping pages into sub-menus keeps it tidier.

## Who may open a page

```toml
access = "guest"       # everyone
access = "user"        # logged-in visitors (and moderators and owners)
access = "moderator"   # moderators and owners
access = "owner"       # owners only
```

`access` is the lowest group that may open the page; owners may always. A
page someone may not open is left out of their menu. Without `access`, a
page takes its sub-menu's setting, and at the top the one in
`pages/page.toml`, or else `"user"`: **pages are closed to guests unless
they say otherwise.** So a sub-menu with `access = "guest"` opens everything
inside it to guests, unless a page in it sets its own.

Owners and moderators with the "pages" permission can change any page's
setting on the Admin page; that wins over `page.toml` until they set it back.

The old `login = true` still works and means `access = "user"`.
`login_text` is what a guest sees if they reach a page for users anyway (the
default asks them to log in). Visitors log in on the Login page
(`pages/15-login`), which must stay open to guests. The groups are described
in [Hosting](hosting.md#groups-and-the-admin-page).

## App pages

`type = "app"` and an `app.py` in the folder make the page a program on the
server: it decides the page text, can ask the visitor to type, react to keys,
update live and draw games. See [Writing apps](apps.md).

## Modules on a page

A module is a small machine-code program the page sends to the C64, for
things the client can't do by itself (the first one plays sampled sound).
The visitor is asked "Allow?" once per visit, as it starts; after Y the
module runs until they leave the page. Visitors can see every module and
turn them off (or back on) on the Modules page (`pages/47-modules`).

```toml
music = "none"                  # (for the sample player: see below)

[module]
file = "sampleplayer.prg"       # page folder or pages/_shared
keep = false                    # true: stay loaded on the next pages too
about = "It plays the sounds on this page when you press 1-9."
author = "Sysop"                # who made it (the Modules page shows it)
# vic20 = "mymod_vic.prg"       # a VIC-20 module for VIC-20 visitors (see vic20.md)
# clean_font = true             # it reads the font: never a background picture here
```

The web client runs no modules: its visitors see the page as a C64 visitor
who answered N to "Allow?" would. The sample player is the exception: the
web client plays `[module.samples]` itself on keys 1-9.

`about` and `author` are shown on the Modules page, with the pages that use
the module. (A module several pages share can say it once, in
`pages/_shared/modules/modules.toml`; a page's own words come first.) The
"Allow?" question itself asks about all of a site's modules at once, with
site.toml's `[modules] about` under it. (Older clients ask when the first
module of the visit arrives, with that page's `about`.)

An app that loads modules itself (`ctx.load_module`) lists them so the
Modules page knows: `uses_modules = ["wide80.prg"]` at the top of its
page.toml (modules named in app.py as "x.prg" are found anyway).

`clean_font = true`: the module reads the C64's font (`CHARSET`), as Greedy
does to draw its own screen. A background picture is stored in the font's
unused characters, so the page never gets one (the server logs why).

A module that has the whole screen (a bitmap, like `wide80`) can do without
the text box: `style = "hidden"` in `[fullscreen_box]` (or
`ctx.box(hidden=True)` from an app) and the client draws no box and no text
at all. An app can't ask for typing while the box is hidden.

A module that shows the £ colour codes (like `modules/colortext` and the
message boards' `boardedit`) gets `color = true`: the server then sends it
the colours of each page's text, at the start of its data area.
`color_bytes = 512` keeps them to the first 512 bytes, for a module that
uses the rest of its data area for something else.

**Memory areas.** Each module runs in one of the client's spare memory areas,
decided when it was built. The server only sends it to pages that leave that
area free, and logs why when it can't:

| Area | Free on |
|---|---|
| low | every page |
| high | every page |
| vic | every page |
| picture | pages without a full-screen picture |
| background | every page except app pages; the page is shown without its background picture |
| menu | full-screen pages only (it is removed when <- brings the menu back) |

A module can come in **parts** (up to two more files, each in an area of its
own: code in the high area and its sprites in the vic area, say):
`parts = ["mymod_gfx.prg"]`, and `vic20_parts` for a VIC-20 module. The page
then needs all of those areas free.

With `keep = true` the module stays on the following pages as long as they
leave its area free. Otherwise, or when a page needs the area, the server
removes it first. A page with a different module replaces it.

**Data for the module.** A module can have a data area that the server fills
from the page's settings:

```toml
[module.samples]                # a sample bank (the format sampleplayer.prg reads)
files = ["boom.wav", "snare.wav", "zap.wav", "chime.wav"]   # keys 1-9
rate = 5000                     # samples per second
meter = { x = 12, y = 16, color = "light_green" }           # 16 cells wide; leave out for none

[[module.data]]                 # raw bytes, for any module
file = "table.bin"
offset = 0                      # from the start of the module's data area
```

### The sample player

`pages/_shared/modules/sampleplayer.prg` plays sampled sounds: keys 1-9 play the
page's WAV files, 0 stops, and a level meter shows what is playing. See
`pages/48-examples/48-samples`.

- WAV files can be any rate, 8 or 16 bit (also 24/32), mono or stereo. The
  server converts them to 4-bit sound at `rate` (4500-11000, default 5000;
  the player checks the modem once per sample, so it can't go lower),
  turned up to full volume. `volume = 0.8` under `[module.samples]` lowers it.
- About 9.5 KB fits: almost 4 seconds of sound at 5000 per second, more at
  lower rates. The log says how big each sample came out if they don't fit.
- Set `music = "none"` on the page: page music would fight the player over
  the SID volume.
- The player lives in the picture area, so its page can't have a full-screen
  picture.
- Put the meter on a row the text box and menu don't cover (row 16 with the
  default layout).
