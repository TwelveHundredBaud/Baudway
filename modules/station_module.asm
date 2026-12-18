// station_module.asm - definitions for Baudway modules (KickAssembler)
//
// A module is a piece of machine code that a Baudway page sends to the
// C64 client. Every module has its own folder next to this file and imports
// it with  #import "../station_module.asm". Start by copying template/.
// These addresses must match client/commuter_c64.asm.
//
// ---------------------------------------------------------------------------
// Where a module can live (loan areas)
// ---------------------------------------------------------------------------
// The client lends out memory it only needs on some pages. A module is
// assembled to run at a fixed address inside ONE of these areas, and it
// owns everything from its load address to the end of that area. The server
// refuses to send it to a page that needs the area for something else.
//
//   AREA_LOW         $0400-$07FF   1 KB   always free
//   AREA_HIGH        $8000-$9FFF   8 KB   always free
//   AREA_VIC         $5000-$57FF   2 KB   always free (inside the VIC bank)
//   AREA_PICTURE     $5800-$7FFF  10 KB   not on pages with a full-screen picture
//   AREA_BACKGROUND  $A000-$B7FF   6 KB   not on pages with a background picture,
//                                         and not on app pages (game layer)
//   AREA_MENU        $C200-$C3FF  512 B   only on full-screen pages (menu hidden)
//
// The vic and picture areas are inside the VIC bank ($4000-$7FFF), so a module
// there can also hold sprite shapes (sprite pointer = (address - $4000) / 64).

.label AREA_LOW             = $0400
.label AREA_LOW_END         = $0800
.label AREA_PICTURE         = $5800
.label AREA_PICTURE_END     = $8000
.label AREA_BACKGROUND      = $a000
.label AREA_BACKGROUND_END  = $b800
.label AREA_MENU            = $c200
.label AREA_MENU_END        = $c400
.label AREA_HIGH            = $8000
.label AREA_HIGH_END        = $a000
.label AREA_VIC             = $5000
.label AREA_VIC_END         = $5800

// ---------------------------------------------------------------------------
// The header (the first bytes of every module, at its load address)
// ---------------------------------------------------------------------------
//   +0   .byte $53,$4e,$4d,$31  "SNM1" (the server checks this)
//   +4   jmp init     once, after the visitor said Y to "Allow?". Draw, set up.
//   +7   jmp stop     before the module is removed: stop timers, silence the
//                     SID, undo what you changed (vectors, VIC, colours).
//   +10  jmp frame    every frame (50/60 times a second) from the interrupt.
//                     Keep it short. Registers are free to use.
//   +13  jmp key      A = key (PETSCII, as from GETIN). Return with carry set
//                     if you used it, carry clear to let the client have it.
//                     F1 and F2 never come here.
//   +16  jmp data     the server sent a data block ('D', e.g. from an app):
//                     X/Y = its address (low/high), A = length (low byte).
//                     Called once per reply: when a reply brings several
//                     blocks (an app's and the page's colours), X/Y names
//                     the last one, so tell new data apart by what's in it.
//   +19  jmp redraw   the client has just drawn the page again (new text,
//                     after the help screen, ...): draw your things again.
//   +22  .word data_start, data_end
//                     where the server may put this page's data for you
//                     (page.toml [module.samples] / [[module.data]], and
//                     ctx.module_send() from an app). 0, 0 = no data.
//
// An entry you don't need can be a jump to an rts (key: clc, rts).

// ---------------------------------------------------------------------------
// Rules
// ---------------------------------------------------------------------------
// - Zero page $50-$5F is yours (ZP .. ZP+15); the client and the KERNAL leave
//   it alone. Your frame and nmi code can interrupt your other code, so give
//   each its own locations. Don't use $FB-$FE (the client's).
// - Keep $01 as it is ($36: BASIC ROM off, KERNAL and I/O on). Don't use the
//   RAM under the KERNAL ($E000-$FFFF): the page text lives there. An NMI
//   handler may run while the client has the KERNAL switched off for a
//   moment: don't call the KERNAL from it.
// - Don't touch $DD00 (VIC bank), $0314/$0315 or $0318/$0319, the ACIA at
//   $DF80 (except as described for NMI handlers), or memory outside your
//   area. CIA 2 timers are yours.
// - Screen: text screen at SCREEN ($4400), colours at COLOR_RAM, font at
//   CHARSET. The client redraws the page often; draw again in redraw.
// - While MOD_COVERED is nonzero, the help screen, a picture or the "Allow?"
//   question is showing: don't draw (colour RAM belongs to the picture then).
// - The SID: page music plays from the interrupt and sets the volume every
//   frame. A module that plays sound itself (samples) wants music = "none".

.label ZP           = $50       // $50-$5F

// ---------------------------------------------------------------------------
// Services: jsr to these
// ---------------------------------------------------------------------------
.label MOD_API      = $3fee
.label ACIA_DRAIN   = MOD_API+0  // move received modem bytes into the client's
                                 // buffer. Carry set if there were any. Uses A, X.
                                 // Only needed in your own NMI handler.
.label NMI_ON       = MOD_API+3  // X/Y = your NMI handler: from now on every NMI
                                 // goes there (ending with rti). See "Your own
                                 // NMI handler" below. Call it before you start
                                 // CIA 2 timer interrupts.
.label NMI_OFF      = MOD_API+6  // NMIs back to the client. Stop CIA 2 first.
.label REQUEST      = MOD_API+9  // X/Y = zero-terminated ASCII text. Sends
                                 // "MOD text" to the server (an app page's
                                 // module(ctx, text) handler) and handles the
                                 // reply. Call it only from your key code.
.label SFX          = MOD_API+12 // A/X = a sound effect in the client's format
                                 // (frames of: n, then n x (SID register, value);
                                 // $FF ends), played from the interrupt.
.label REDRAW       = MOD_API+15 // redraw the page (frames, menu, text). Doesn't
                                 // call your redraw entry.
.label MOD_COVERED  = MOD_API-2  // nonzero: the page is covered, don't draw
.label MOD_VERSION  = MOD_API-1  // services version (3)
.label MOD_ACIA     = MOD_API-4  // (version 2) the modem's address, 2 bytes: ACIA_DATA
                                 // there, ACIA_STATUS one above it
.label MOD_TEXTCOL  = MOD_API-5  // (version 3) a module that colours ALL the page
                                 // text (every cell of the box: its text colour, then
                                 // the runs) sets this nonzero in init, and 0 in stop.
                                 // The client then draws the text in the background
                                 // colour and calls redraw after every draw of the
                                 // text (paging too), so colours never show white
                                 // first. See colortext/colortext.asm.

// ---------------------------------------------------------------------------
// Your own NMI handler (for CIA 2 timer interrupts, e.g. sample playback)
// ---------------------------------------------------------------------------
// The modem interrupts through the NMI too, and an NMI is only noticed when
// the line goes from quiet to active: if the timer and the modem both hold it,
// the next event is missed and both go silent for good. So, after NMI_ON:
//   1. save the registers you use
//   2. read $DD0D (this acknowledges CIA 2); bit 0 set: do your timer work
//   3. jsr ACIA_DRAIN: modem bytes into the client's buffer; carry set if
//      there were any: then go back to 2
//   4. restore the registers, rti
// Your handler can be interrupted by its own next timer NMI while it is
// still running; ACIA_DRAIN copes with that. Keep the handler short: it must
// usually finish before the timer runs out again. For speed, sampleplayer/sampleplayer.asm
// does the work of ACIA_DRAIN itself (with its own busy flag, the same way):
// about 80 cycles per sample.
// The modem: the client can be built for $DF80, $DF00 or $DE00, and it says
// which at MOD_ACIA. A module that reads the modem itself (an NMI handler)
// assembles its reads with ACIA_DATA / ACIA_STATUS below, then points them
// at the real address in init (see "Reading the modem" further down):
.label ACIA_DATA    = $df80     // (placeholders: set from MOD_ACIA in init)
.label ACIA_STATUS  = $df81
.label RX_BUF       = $c000     // the client's 256-byte receive buffer
.label RX_HEAD      = $c500     // where the next byte goes in it

// ---------------------------------------------------------------------------
// The client's screen and the page layout (read only)
// ---------------------------------------------------------------------------
.label SCREEN       = $4400
.label COLOR_RAM    = $d800
.label CHARSET      = $4800     // characters 0-255, 8 bytes each
.label SPRITE_PTRS  = $47f8
.label SCREEN_TO_COLOR = COLOR_RAM - SCREEN   // add to a screen address

.label LAYOUT       = $c100
.label L_BG         = LAYOUT+0  // background colour
.label L_BORDER     = LAYOUT+1
.label L_BX         = LAYOUT+2  // text box: x, y, w, h (frame included)
.label L_BY         = LAYOUT+3
.label L_BW         = LAYOUT+4
.label L_BH         = LAYOUT+5
.label L_BDIV1      = LAYOUT+6  // a line across the box: its row from the top of
.label L_BDIV2      = LAYOUT+13 //   the frame (1 = the first row inside), 0 = none
.label L_BTEXT      = LAYOUT+8  // text colour
.label L_MX         = LAYOUT+9  // menu: x, y, w, h (w = 0: menu hidden)
.label L_MY         = LAYOUT+10
.label L_MW         = LAYOUT+11
.label L_MH         = LAYOUT+12

.label PAL_FLAG     = $02a6     // 0 = NTSC, 1 = PAL

// ---------------------------------------------------------------------------
// Reading the modem (only for a module with its own NMI handler)
// ---------------------------------------------------------------------------
// Label each instruction that reads the modem, and in init copy the client's
// address (MOD_ACIA) into them, so one build works with every client:
//
//     init:   lda MOD_ACIA+1          // the high byte: the same for all
//             sta rd_status+2
//             sta rd_data+2
//             lda MOD_ACIA
//             sta rd_data+1
//             ora #1                  // status is one above (the address is even)
//             sta rd_status+1
//             ...
//     rd_status: lda ACIA_STATUS      // (wherever these are in your handler)
//     rd_data:   lda ACIA_DATA
//
// About 4 bytes per instruction. Most modules never need this: ACIA_DRAIN
// moves the modem's bytes for you.

// Keys (PETSCII)
.label KEY_RETURN   = $0d
.label KEY_SPACE    = $20
.label KEY_DOWN     = $11
.label KEY_UP       = $91
.label KEY_RIGHT    = $1d
.label KEY_LEFT     = $9d
.label KEY_DEL      = $14
.label KEY_BACK     = $5f       // <- (on full-screen pages it brings the menu back)
.label KEY_F3       = $86
.label KEY_F5       = $87
.label KEY_F7       = $88
