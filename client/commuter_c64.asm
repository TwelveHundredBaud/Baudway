// commuter_c64.asm - Baudway Commuter, the client for the Commodore 64 (PAL and NTSC)
// Modem: ACIA (SwiftLink-style 6551) at $DF80, interrupt = NMI ($DF00 or
// $DE00 instead: build with -define ACIA_DF00 or ACIA_DE00, see ACIA_BASE)
// KickAssembler:  java -jar KickAss.jar commuter_c64.asm
//
// "Connect to" screen (at start, after F2, after RUN/STOP):
//   type a host:port or a phone number, RETURN dials and goes online,
//   DEL deletes, F2 cancels dialing. The last address stays for next time.
// Online mode:
//   CRSR up / down       = move the menu selection
//   RETURN               = load the selected page
//   SPACE / CRSR right   = next screenful of text, CRSR left = previous
//   F1                   = help (list of keys)
//   F2                   = disconnect, back to the "Connect to" screen
//   F4                   = the notices panel (NOTICES; the server brings
//                          you back to where you were)
//   <-                   = bring back the menu on a full-screen page (MENU)
//   other keys           = sent to the page's app, if it has one (KEY n)
//                          (a module, if the page has one, sees keys first)
//   RUN/STOP             = stop typing (CANCEL)
//   F2 while waiting     = cancel dialling or waiting for data (back to "Connect to")
//
// Memory map
//   $0400-$07FF  free: module loan area "low" (the KERNAL's screen, unused)
//   $0801-$0FFF  main client code (assembly stops with an error if it grows past this)
//   $1000-$2FFF  music (.sid tunes must load and fit here; the server checks)
//   $3000-$3FFF  more client code: "Connect to" screen, help, graphics, module
//                loader. It is stored after the main code in the program file and
//                copied here at start. Ends with the module services at MOD_API.
//   $4000-$43FF  sprite shapes (VIC bank 1 from here to $7FFF): page sprites
//                in slots 0-7, game shapes in slots 8-15 (the server keeps
//                slot 15 and sprite 7 for the notice badge)
//   $4400-$47FF  screen (+ sprite pointers at $47F8)
//   $4800-$4FFF  character set: font copied from ROM + background tiles
//   $5000-$57FF  free: module loan area "vic" (inside the VIC bank)
//   $5800-$5BE7  picture: colour RAM data   } a 'P' message is received
//   $5C00-$5FE7  picture: screen (colours)  } straight into place; the
//   $6000-$7F3F  picture: bitmap            } gaps are padding in the
//   $7F40        picture: background colour } message
//                $5800-$7FFF is module loan area "picture" on pages without one
//   $8000-$9FFF  free: module loan area "high"
//   $A000-$B7FF  background buffer ('B'); BASIC ROM is switched off for this.
//                Module loan area "background" on pages without one (or a game layer)
//   $B800-$BFFF  spare copy of the font, to undo a page's tiles
//   $C000-$C0FF  modem receive ring buffer
//   $C100-$C3FF  layout buffer; $C200-$C3FF is module loan area "menu" while
//                the menu is hidden (full-screen pages)
//   $C400-$C4FF  sound effect buffer
//   $C500-$C5FF  variables
//   $C600-$C67F  app input request ('I'); $C680-$C6F8 the line being typed
//   $C700-$C7FF  app settings ('A')
//   $C800-$CBFF  game sound bank (table of 16 at $C800, sounds from $C820)
//   $CC00-$CFFF  game script ('G')
//   $E000-$FEFF  page text buffer ('T'), in the RAM under the KERNAL ROM:
//                received bytes are written there directly (writes always go
//                to RAM); rd_text switches the KERNAL off for each read
//
// Protocol, C64 -> server: ASCII lines ending in LF:
//   HELLO PAL V2 | HELLO NTSC V2 (V2: this client asks "Allow?" when the
//   server's 'A' says so, pages help with HELP n, knows prompts on several
//   rows and a hidden text box),  GET n,  QUIT
//   KEY n (a key for the page's app, PETSCII code), LINE text, CANCEL
//   (the answer to an input request, or RUN/STOP), POLL (fetch an update
//   after an 'N' notification), MENU (<- on a page without a menu),
//   HELP n (F1: screen n of the help text, from 0; F1 again: n + 1),
//   NOTICES (F4: the notices panel),
//   ALLOW Y | ALLOW N (the visitor's answer to "Allow?" for modules; no reply),
//   MOD text (from a module, through the REQUEST service; reply as for KEY),
//   PING (every ~2 minutes while idle, so the server's idle timeout only
//   catches lines that went dead; no reply)
//   After HELLO, each command goes out as one letter (the server takes the
//   long words too): G GET, Q QUIT, K KEY, L LINE, C CANCEL, P POLL,
//   B MENU, H HELP, N NOTICES, A ALLOW, M MOD, Z PING (docs/protocol.md)
// Protocol, server -> C64: type (1 byte), length (2 bytes LE), payload
//   'L' layout: see the L_* offsets below (frame characters at L_FRAMES,
//               dividers at L_BDIV1/2), then the menu items, each exactly
//               (menu w - 2) screen codes. Can arrive again before any page
//               (a page's own layout, or a sub-menu); it says which item to
//               highlight. Menu width 0 = no menu (full-screen page): the
//               cursor keys and RETURN then go to the page's app.
//   'M' music:  load, init, play (2 bytes each, LE), song (0-based),
//               CIA timer value (2 bytes LE), then the tune data.
//               play = 0 means "stop the music" (no data follows).
//   'B' background: flag (0 = none), 1000 screen codes, 1000 colours,
//               tile count, then (character number, 8 bytes) per tile.
//   'A' app:    flags (bit 0: send unused keys to the server as KEY n; bits
//               1-2, acted on once after the reply: 1 ask "Allow?" if not
//               asked this visit, 2 modules off for the visit, 3 ask again),
//               then optionally lines for the "Allow?" screen (zero-terminated
//               ASCII lines, $FF at the end).
//   'I' input request: field x, y, width, max length, colour, prompt x, y,
//               prompt length, prompt (screen codes; past the field's width
//               it goes on from x on the next row). The visitor types a line;
//               RETURN sends LINE text, RUN/STOP sends CANCEL. Bit 7 of the
//               max length: hidden typing (passwords), shown as "*".
//   'N' notification: no payload. The page has news (e.g. a chat message);
//               the client sends POLL when it is ready and gets an update.
//               These can arrive at any time, so they are kept tiny.
//               With a payload (any 1 byte): no POLL. It ends a small push
//               ('X' and/or 'G', e.g. the notice badge), which is acted on
//               at once without redrawing the page.
//   'G' game script: steps run in order by the client (see run_script for the
//               list): draw tiles/text into a game layer, redefine tiles,
//               sprites (incl. smooth glides), a sound bank, waits, colours.
//   'H' help: the answer to HELP (F1): zero-terminated ASCII lines, $FF at
//               the end; shown full screen (into the game-script buffer).
//   'P' picture: shown full screen until a key is pressed (layout above).
//               (A page's sprites come as a game script: SPRITES, SHAPE, SPRITE.)
//   'X' sound effect: frames of  n, then n x (SID register, value);  $FF ends.
//               One frame is played per interrupt.
//   'T' text:   line count (1 byte), then lines of exactly (box w - 2) screen codes.
//               Always the last message of a reply. (Box width 0 in the
//               layout: no box and no text: a module has the screen.)
//   'C' module: load address (2 bytes LE), then the module (a KickAssembler
//               .prg without its 2-byte load address). It must lie inside one
//               loan area; it owns the rest of that area. Empty payload: remove
//               the module. Started after the reply, once the visitor has said
//               Y to "Allow?" (the client's own question, once per visit; the
//               server can turn modules off, never on). See modules/ for authors.
//   'E' module part: address (2 bytes LE), then more of the module in
//               another loan area (whose rest it owns too). Only straight
//               after its 'C', in the same reply; up to two.
//   'D' module data: address (2 bytes LE), then bytes stored there. Only into
//               the running module's area; its data hook is told after the reply.

.label CHROUT       = $ffd2
.label GETIN        = $ffe4
.label CUR_KEY      = $cb       // the key held now (keyboard matrix code; KERNAL IRQ)
.label SHFLAG       = $028d     // bit 0: SHIFT held
.label JIFFY        = $a2       // low byte of the KERNAL clock, +1 per interrupt
.label JIFFY_MID    = $a1       // next byte: +1 about every 4 seconds
.label PAL_FLAG     = $02a6     // set by the KERNAL at power-on: 0 = NTSC, 1 = PAL
.label IRQ_VEC      = $0314
.label NMI_VEC      = $0318     // KERNAL NMI vector (KERNAL ROM must be mapped in)

// Debug: true = the border shows lost bytes, and stays that colour until
// the C64 is reset: RED = the ACIA lost a byte (overrun: a new one came
// before the last was read), GREEN = the 256-byte ring buffer overflowed.
// false for normal use.
.const DEBUG_RX     = false

// The modem's address, chosen when building (no file to edit):
//   java -jar KickAss.jar <file>.asm                      $DF80 (the default)
//   java -jar KickAss.jar <file>.asm -define ACIA_DF00    $DF00
//   java -jar KickAss.jar <file>.asm -define ACIA_DE00    $DE00
// Set the Ultimate's modem (ACIA) to the same address. ($DE00 is where
// GeoRAM-style RAM expansions put their memory window.)
// The address shown on the "Connect to" screen at start, also chosen when
// building (a KickAssembler command-line variable, no file to edit):
//   java -jar KickAss.jar commuter_c64.asm :server=bbs.example.com:6400
//   java -jar KickAss.jar commuter_c64.asm :server=""          (an empty box)
// Without it: 127.0.0.1:6400.
.var DEFAULT_SERVER = "127.0.0.1:6400"
.if (cmdLineVars.containsKey("server")) {
    .eval DEFAULT_SERVER = cmdLineVars.get("server")
}

#if ACIA_DE00
.label ACIA_BASE    = $de00
#elif ACIA_DF00
.label ACIA_BASE    = $df00
#else
.label ACIA_BASE    = $df80
#endif
.label ACIA_DATA    = ACIA_BASE
.label ACIA_STATUS  = ACIA_BASE + 1   // read = status, write = programmed reset
.label ACIA_CMD     = ACIA_BASE + 2
.label ACIA_CTRL    = ACIA_BASE + 3

.label SCREEN       = $4400
.label CHARSET      = $4800
.label FONT_COPY    = $b800     // (not in the VIC bank: only the CPU reads it)
.label SPRITE_DATA  = $4000
.label VIC_SPR_ENA  = $d015
.label VIC_MEM      = $d018
.label CIA2_PRA     = $dd00     // bits 0-1 select the VIC bank
.label BORDER_COLOR = $d020
.label BG_COLOR     = $d021
.label SID          = $d400
.label SID_VOLUME   = $d418
.label CIA1_TA_LO   = $dc04     // CIA 1 timer A: drives the KERNAL interrupt
.label CIA1_TA_HI   = $dc05

.label MUSIC_START  = $1000
.label RELOC_START  = $3000     // where the second code block runs
.label MUSIC_END_PAGE = $30     // music must end below $3000
.label text_buf     = $e000     // 'T' payload, up to $FEFF (RAM under the KERNAL: read with rd_text)
.label rx_buf       = $c000     // 256-byte receive ring buffer (page aligned)
.label layout_buf   = $c100     // 'L' payload, up to $C3FF
.label sfx_buf      = $c400     // 'X' payload, up to $C4FF
.label bg_buf       = $a000     // 'B' payload, up to $B7FF
.label BG_END       = $b800
.label pic_buf      = $5800     // 'P' payload, up to $7FFF
.label inp_buf      = $c600     // 'I' payload (well under 128 bytes)
.label line_buf     = $c680     // the line being typed (LINE_MAX + 1 bytes)
.label app_buf      = $c700     // 'A' payload
.label snd_bank     = $c800     // game sounds: 16 addresses, then the sounds
.label gs_buf       = $cc00     // 'G' payload, up to $CFFF
.label PIC_SCREEN   = $5c00
.label PIC_BG       = $7f40

.label ptr          = $fb       // zero-page source pointer
.label scr          = $fd       // zero-page screen pointer

.label KEY_F1       = $85
.label KEY_F2       = $89
.label KEY_F4       = $8a
.label KEY_DEL      = $14
.label KEY_BACK     = $5f       // the <- key, top left
.label KEY_RETURN   = $0d
.label KEY_SPACE    = $20
.label KEY_DOWN     = $11
.label KEY_UP       = $91
.label KEY_RIGHT    = $1d
.label KEY_LEFT     = $9d

.label ADDR_MAX     = 38        // longest address that can be typed
.label LINE_MAX     = 120       // longest line an app can ask for (the field scrolls)
.label INPUT_ROW    = 6         // "Connect to" screen rows
.label STATUS_ROW   = 9

.label MSG_LAYOUT   = $4c       // 'L'
.label MSG_MUSIC    = $4d       // 'M'
.label MSG_TEXT     = $54       // 'T'
.label MSG_SFX      = $58       // 'X'
.label MSG_BG       = $42       // 'B'
.label MSG_PICTURE  = $50       // 'P'
.label MSG_APP      = $41       // 'A'
.label MSG_INPUT    = $49       // 'I'
.label MSG_NOTIFY   = $4e       // 'N'
.label MSG_GAME     = $47       // 'G'
.label MSG_HELP     = $48       // 'H'
.label MSG_MODULE   = $43       // 'C'
.label MSG_MODDATA  = $44       // 'D'
.label MSG_MODPART  = $45       // 'E': another part of the module, in another area

// Modules (see modules/station_module.asm, which must match these)
.label MOD_API      = $3FEE     // module services: 6 jumps, ending at $3FFF
.label MOD_COVERED  = MOD_API-2 // nonzero while help, a picture or "Allow?" covers the page
.label MOD_ACIA     = MOD_API-4 // the modem's address (ACIA_BASE), for modules that read it
.label MOD_TEXTCOL  = MOD_API-5 // a colour module sets this (version 3): it paints all the
                                // text's colours, so the client draws text in the background colour
.label MOD_AREAS    = 6         // loan areas, see area_first

// Offsets into the layout payload
.label L_BG         = layout_buf+0      // background colour
.label L_BORDER     = layout_buf+1      // screen border colour
.label L_BX         = layout_buf+2      // text box: x, y, w, h, divider, frame colour
.label L_BY         = layout_buf+3
.label L_BW         = layout_buf+4
.label L_BH         = layout_buf+5
.label L_BDIV1      = layout_buf+6      // a line across the box: its row from the top
.label L_BFRAME     = layout_buf+7      //   of the frame (0 = none)
.label L_BTEXT      = layout_buf+8      // text box text colour
.label L_MX         = layout_buf+9      // menu: x, y, w, h, (box divider 2), frame colour
.label L_MY         = layout_buf+10
.label L_MW         = layout_buf+11
.label L_MH         = layout_buf+12
.label L_BDIV2      = layout_buf+13     // the box's second dividing line (0 = none)
.label L_MFRAME     = layout_buf+14
.label L_MTEXT      = layout_buf+15     // menu text colour
.label L_MHI        = layout_buf+16     // selected item colour
.label L_COUNT      = layout_buf+17     // number of menu items
.label L_SEL        = layout_buf+18     // menu item to highlight
.label L_FRAMES     = layout_buf+19     // frame characters: box 0-7, menu 8-15 (top-left,
                                        // top-right, bottom-left, bottom-right,
                                        // horizontal, vertical, divider ends left, right)
.label L_ITEMS      = layout_buf+35

// ---------------------------------------------------------------
:BasicUpstart2(start)

start:
        lda #<reloc_src         // copy the second code block to $3000
        sta ptr
        lda #>reloc_src
        sta ptr+1
        lda #<RELOC_START
        sta scr
        lda #>RELOC_START
        sta scr+1
        ldx #>(reloc_src_end - reloc_src + 255) // whole pages
        ldy #0
!:      lda (ptr),y
        sta (scr),y
        iny
        bne !-
        inc ptr+1
        inc scr+1
        dex
        bne !-

        ldx #ADDR_MAX           // start with the default address
!:      lda default_addr,x
        sta addr_buf,x
        dex
        bpl !-
        ldx #0
!:      lda addr_buf,x
        beq !+
        inx
        bne !-
!:      stx addr_len
        lda #0
        sta online
        lda #$0e                // lower/upper case character set
        jsr CHROUT
        lda #$08                // lock it (disable SHIFT+C= switching)
        jsr CHROUT
        tsx
        stx saved_sp
        jsr hw_init             // (first: the NMI handler is in place before
        jsr gfx_init            // font_from_rom switches the modem's IRQ on)
        jmp connect_screen

// ---------------------------------------------------------------
// Online mode
// ---------------------------------------------------------------
enter_station:
        jsr rx_flush            // drop the rest of the modem's CONNECT line
        lda #0
        sta sel
        ldx #<hello_str
        ldy #>hello_str
        jsr tx_str
        ldx #<ntsc_str          // tell the server PAL or NTSC
        ldy #>ntsc_str
        lda PAL_FLAG
        beq es_send
        ldx #<pal_str
        ldy #>pal_str
es_send:
        jsr tx_str
        lda #MSG_LAYOUT
        jsr handle_msgs
        jsr fetch_text

ui_loop:
        jsr check_push          // notifications from the server
        jsr GETIN
        beq ui_loop
        cmp #KEY_F1
        bne !+
        jsr fetch_help           // help, then redraw everything
        jsr redraw_all
        jmp ui_loop
!:      cmp #KEY_F2
        bne !+
        jmp connect_screen      // hangs up first (see there)
!:      cmp #KEY_F4
        bne !+
        jsr send_notices        // the notices panel (the server remembers
        jmp ui_loop             // where you were)
!:      jsr mod_key             // a module gets the other keys first
        bcs ui_loop
        ldx L_MW                // menu hidden (full-screen page)?
        bne ui_menu
        cmp #KEY_BACK           // <- always brings the menu back
        bne !+
        jsr send_menu
        jmp ui_loop
!:      ldx app_keys            // an app gets all other keys
        bne ui_app
ui_menu:
        cmp #KEY_DOWN
        bne !+
        jsr menu_down
        jmp ui_loop
!:      cmp #KEY_UP
        bne !+
        jsr menu_up
        jmp ui_loop
!:      cmp #KEY_RETURN
        bne !+
        jsr fetch_text
        jmp ui_loop
!:      cmp #KEY_SPACE
        beq ui_next
        cmp #KEY_RIGHT
        bne !+
ui_next:
        jsr page_next
        jmp ui_loop
!:      cmp #KEY_LEFT
        bne !+
        jsr page_prev
        jmp ui_loop
!:      ldx app_keys            // anything else goes to the page's app, if any
        beq !+
ui_app:
        jsr send_key
!:      jmp ui_loop

menu_down:
        ldx sel
        inx
        cpx items
        bcs md_done
        stx sel
        jmp draw_menu
md_done:
        rts

menu_up:
        ldx sel
        beq mu_done
        dex
        stx sel
        jmp draw_menu
mu_done:
        rts

page_next:
        lda top_line
        clc
        adc box_ih
        bcs pn_done
        cmp text_lines
        bcs pn_done
        sta top_line
        jmp draw_page
pn_done:
        rts

page_prev:
        lda top_line
        beq pp_done
        sec
        sbc box_ih
        bcs pp_set
        lda #0
pp_set:
        sta top_line
        jmp draw_page
pp_done:
        rts

// ---------------------------------------------------------------
// fetch_text: send "GET <sel>" and handle the reply up to the text
// ---------------------------------------------------------------
fetch_text:
        jsr mc_off              // a game's multicolour tiles end with its page
        ldx #<get_str
        ldy #>get_str
        jsr tx_str
        lda sel                 // as decimal
        jsr tx_dec
        lda #10
        jsr tx_byte
        lda #MSG_TEXT
        // fall through

// ---------------------------------------------------------------
// handle_msgs: receive messages until one of type A arrives, then act
// on them. Nothing slow (drawing, starting a tune) happens until the
// whole reply is in, because the 256-byte receive buffer would overflow
// while the rest of the reply keeps arriving.
// ---------------------------------------------------------------
handle_msgs:
        sta want_type
        lda #0
        sta got
        sta got_game
hm_loop:
        jsr recv_msg
        lda msg_type
        cmp #MSG_APP            // app settings: remember bit 0 (keys to the app);
        bne !+                  // bits 1-2 are for mod_act (modules on/off)
        lda app_buf
        and #1
        sta app_keys
        lda msg_type
!:      cmp #MSG_NOTIFY         // notification: poll when idle
        bne !+
        ldx msg_len             // (with a payload: it only ends a pushed
        bne !+                  // badge or sound, nothing to poll for)
        ldx #1
        stx poll_wanted
!:      cmp #MSG_GAME           // game script: run it after the text
        bne !+
        ldx #1
        stx got_game
!:      ldx #6                  // remember which types arrived (bit per type)
hm_find:
        cmp got_types,x
        beq hm_mark
        dex
        bpl hm_find
        bmi hm_check
hm_mark:
        lda got
        ora got_bits,x
        sta got
hm_check:
        lda msg_type
        cmp want_type
        beq hm_act
        cmp #MSG_TEXT           // waiting for a notification: a reply that
        bne hm_loop             // arrived instead also ends with its text
        lda want_type
        cmp #MSG_NOTIFY
        bne hm_loop
hm_act:

        lda got                 // background, layout or picture: redraw the screen
        and #$13
        sta need_draw
        lsr got                 // bit 0: background
        bcc !+
        jsr apply_bg
!:      lsr got                 // bit 1: layout
        bcc !+
        jsr apply_layout
!:      lsr got                 // bit 2: music
        bcc !+
        jsr music_start
!:      lsr got                 // bit 3: sound effect
        bcc !+
        jsr sfx_start
!:      lsr got                 // bit 4: picture (waits for a key)
        bcc !+
        jsr show_picture
!:      lda need_draw
        beq !+
        jsr draw_screen
        jsr draw_menu
!:      lsr got                 // bit 5: text
        bcc !+
        lda #<text_buf          // its first byte: the line count
        sta ptr
        lda #>text_buf
        sta ptr+1
        ldy #0
        jsr rd_text
        sta text_lines
        lda #0
        sta top_line
        jsr draw_page
!:      jsr mod_act             // module: start it ("Allow?"), data, redraw
        lda got_game            // game script
        beq !+
        jsr run_script
!:      lsr got                 // bit 6: input request (types, then waits again)
        bcc !+
        jmp input_mode
!:      rts

apply_layout:
        jsr mc_off
        jsr setup_layout
        lda #0                  // a new menu: shown from its top (draw_menu
        sta menu_top            // scrolls to the highlight; "< Back" stays in view)
        lda L_SEL               // the server says which item to highlight
        cmp items
        bcc !+
        lda #0
!:      sta sel
        rts

// ---------------------------------------------------------------
// recv_msg: read type + 16-bit length + payload into the buffer for
// that type. Bytes that don't fit are dropped. Blocks until complete;
// F2 gives up and goes back to "Connect to" (see rx_wait).
// ---------------------------------------------------------------
recv_msg:
        jsr rx_wait
        sta msg_type
        jsr rx_wait
        sta cnt_lo
        sta msg_len             // (an 'N' with a payload asks for no POLL)
        jsr rx_wait
        sta cnt_hi
        lda msg_type
        cmp #MSG_MUSIC
        bne rm_other

        jsr music_stop          // never overwrite a tune that is playing
        ldy #0                  // 9-byte header (rx_wait keeps Y)
rm_hdr:
        jsr rx_wait
        sta m_load,y
        iny
        cpy #9
        bne rm_hdr
        lda cnt_lo
        sec
        sbc #9
        sta cnt_lo
        bcs !+
        dec cnt_hi
!:      lda m_load
        sta ptr
        lda m_load+1
        sta ptr+1
        lda #MUSIC_END_PAGE
        sta end_page
        jmp rm_loop

// mod_in_bg: carry set if the module (or a part) has borrowed the
// background buffer. Keeps A and X; uses Y. (In the main block: the
// $3000 block is full.)
mod_in_bg:
        pha
        ldy #2
!:      lda mod_first,y
        cmp #>bg_buf
        bcc mb_next
        cmp #>BG_END
        bcc mb_yes
mb_next:
        dey
        bpl !-
        clc
        .byte $24               // (bit zp: skips the sec)
mb_yes: sec
        pla
        rts

rm_other:
        cmp #MSG_MODULE         // module code, parts and data: the loader
        beq rm_mod              // checks where they go
        cmp #MSG_MODDATA
        beq rm_mod
        cmp #MSG_MODPART
        bne !+
rm_mod: jmp mod_recv            // (returns through rm_loop)
!:      cmp #MSG_SFX
        bne !+
        ldx #0
        stx sfx_on              // stop the old effect before overwriting it
!:      ldx #8
rm_find:
        cmp type_tab,x
        beq rm_found
        dex
        bpl rm_find
        lda #0                  // unknown type: drop everything
        sta ptr
        sta ptr+1
        sta end_page
        beq rm_loop
rm_found:
        lda #0
        sta ptr
        lda start_tab,x
        sta ptr+1
        lda end_tab,x
        sta end_page
        jsr mod_guard           // a module in the way is stopped first

rm_loop:                        // (per byte: kept short, see nmi_handler)
        lda cnt_lo
        ora cnt_hi
        beq rm_done
        ldx rx_tail             // the next byte straight from the ring buffer
        cpx rx_head
        beq rm_empty
        lda rx_buf,x
        inc rx_tail
rm_store:
        ldy ptr+1
        cpy end_page            // past the end of this buffer: drop the byte
        bcs rm_count
        ldy #0
        sta (ptr),y
        inc ptr
        bne rm_count
        inc ptr+1
rm_count:
        lda cnt_lo
        bne rm_dec
        dec cnt_hi
rm_dec:
        dec cnt_lo
        jmp rm_loop
rm_empty:
        jsr rx_wait             // nothing there yet: wait (F2, ACIA check)
        jmp rm_store
rm_done:
        rts

// ---------------------------------------------------------------
// Music and sound effects
// ---------------------------------------------------------------
music_start:                    // header is in m_load.. (tune already loaded)
        lda m_timer
        sta CIA1_TA_LO
        lda m_timer+1
        sta CIA1_TA_HI
        lda m_play
        ora m_play+1
        beq ms_done             // play = 0: stop only
        lda m_init
        sta ms_init+1
        lda m_init+1
        sta ms_init+2
        lda m_play
        sta mi_play+1
        lda m_play+1
        sta mi_play+2
        lda m_song
ms_init:
        jsr $0000               // patched: the tune's init routine
        lda #1
        sta music_on
ms_done:
        rts

music_stop:                     // stop music and effects, silence the SID
        lda #0
        sta music_on
        sta sfx_on
        ldx #$18
!:      sta SID,x
        dex
        bpl !-
        rts

sfx_start:                      // 'X' message: play sfx_buf
        lda #<sfx_buf
        ldx #>sfx_buf
sfx_play:                       // A/X = address of an effect
        jsr set_sfx_src         // (stops the effect playing now)
        lda music_on            // no tune setting the volume: do it ourselves
        bne !+
        lda #$0f
        sta SID_VOLUME
!:      lda #0
        sta sfx_pos
        lda #1
        sta sfx_on
        rts

// Interrupt hook, called 50-60 times a second through the KERNAL
irq_hook:
.if (DEBUG_RX) {
        lda dbg_rx              // debug: bytes were lost; keep the border
        beq !+                  // that colour, through redraws and the
        sta $d020               // "Connect to" screen
!:
}
        bit mod_state           // a running module: its frame code
        bpl !+
        jsr hk_frame
!:      lda glide_on            // sprites gliding (game scripts)
        beq !+
        jsr glide_tick
!:      lda music_on
        beq ih_sfx
        lda ptr                 // tunes often use $fb-$fe too
        pha
        lda ptr+1
        pha
        lda scr
        pha
        lda scr+1
        pha
mi_play:
        jsr $0000               // patched: the tune's play routine
        pla
        sta scr+1
        pla
        sta scr
        pla
        sta ptr+1
        pla
        sta ptr
ih_sfx:
        lda sfx_on
        beq ih_done
        ldy sfx_pos
ih_src1:
        lda sfx_buf,y           // number of register writes this frame (patched)
        iny
        cmp #$ff
        beq ih_end
        tax
        beq ih_save
ih_write:
ih_src2:
        lda sfx_buf,y           // SID register (patched)
        iny
        sta ih_reg+1
ih_src3:
        lda sfx_buf,y           // value (patched)
        iny
ih_reg:
        sta SID                 // patched: low byte = register
        dex
        bne ih_write
ih_save:
        sty sfx_pos
ih_done:
        jmp (old_irq)
ih_end:
        lda #0
        sta sfx_on
        jmp (old_irq)

// ---------------------------------------------------------------
// setup_layout: derive inner sizes and the visible item count
// ---------------------------------------------------------------
setup_layout:
        ldx L_BW
        dex
        dex
        stx box_iw
        ldx L_BH
        dex
        dex
        stx box_ih
        ldx L_MW
        dex
        dex
        stx menu_iw
        lda L_COUNT             // all menu items (the menu scrolls)
        sta items
        rts

// ---------------------------------------------------------------
// draw_screen: colours, clear, both frames
// ---------------------------------------------------------------
draw_screen:
        lda L_BORDER
        sta BORDER_COLOR
        lda L_BG
        sta BG_COLOR
        lda has_bg
        beq !+
        jsr draw_bg             // the page's background picture
        jmp ds_frames
!:      jsr clear_screen
ds_frames:
        ldx L_BW                // width 0: the text box is hidden (a module
        beq ds_nobox            // has the screen)
        ldx #5                  // x, y, w, h, style, frame colour
ds_box:
        lda L_BX,x
        sta fx,x
        dex
        bpl ds_box
        ldx #0                  // the box's frame characters
        jsr draw_frame
ds_nobox:
        ldx L_MW                // width 0: no menu on this page
        bne !+
        rts
!:      ldx #5
ds_menu:
        lda L_MX,x
        sta fx,x
        dex
        bpl ds_menu
        ldx #8                  // the menu's frame characters
        jmp draw_frame

clear_screen:
        lda #$20
        ldx #0
!:      sta SCREEN,x
        sta SCREEN+250,x
        sta SCREEN+500,x
        sta SCREEN+750,x
        inx
        cpx #250
        bne !-
        rts

// ---------------------------------------------------------------
// draw_frame: frame at fx,fy size fw x fh, colour fcolor, characters
// L_FRAMES+X (the server's: X = 0 box, 8 menu). The inside is cleared.
// ---------------------------------------------------------------
draw_frame:
        ldy #0
df_copy:
        lda L_FRAMES,x
        sta fc_tl,y
        inx
        iny
        cpy #6
        bne df_copy

        lda fcolor
        sta cur_color
        ldx fw
        dex
        stx lastcol

        lda fy                  // top row
        sta row
        lda fc_tl
        sta lch
        lda fc_hz
        sta mch
        lda fc_tr
        sta rch
        jsr frame_row

        lda fc_vt               // middle rows
        sta lch
        sta rch
        lda #$20
        sta mch
        lda fh
        sec
        sbc #2
        sta count
        beq df_bottom
df_mid:
        inc row
        jsr frame_row
        dec count
        bne df_mid
df_bottom:
        inc row
        lda fc_bl
        sta lch
        lda fc_hz
        sta mch
        lda fc_br
        sta rch
        // fall through

// frame_row: lch, then mch up to lastcol-1, then rch, on screen row 'row'
frame_row:
        ldx row
        lda fx
        jsr set_pos
        ldy #0
        lda lch
        jsr plot
        iny
fr_loop:
        cpy lastcol
        beq fr_end
        lda mch
        jsr plot
        iny
        bne fr_loop
fr_end:
        lda rch
        jmp plot


// draw_menu lives in the $3000 block

// ---------------------------------------------------------------
// draw_page: box_ih lines starting at top_line, blanks past the end
// ---------------------------------------------------------------
draw_page:
        lda L_BW                // a hidden box: no text
        bne !+
        rts
!:      lda #<(text_buf+1)
        sta ptr
        lda #>(text_buf+1)
        sta ptr+1
        ldx top_line            // ptr += top_line * box_iw
        beq dp_start
dp_mul:
        lda ptr
        clc
        adc box_iw
        sta ptr
        bcc !+
        inc ptr+1
!:      dex
        bne dp_mul
dp_start:
        lda L_BTEXT
        ldx MOD_TEXTCOL         // a colour module paints the text's colours
        beq !+                  // itself (all of them): draw it in the background
        lda L_BG                // colour, so it never shows white first
!:      sta cur_color
        ldx L_BY
        inx
        stx row
        lda top_line
        sta cur_line
        lda box_ih
        sta count
dp_row:
        ldx row
        lda L_BX
        clc
        adc #1
        jsr set_pos
        ldy #0
        lda cur_line
        cmp text_lines
        bcs dp_blank
dp_copy:
        cpy box_iw
        beq dp_advance
        jsr rd_text
        jsr plot
        iny
        bne dp_copy
dp_advance:
        lda ptr
        clc
        adc box_iw
        sta ptr
        bcc dp_next
        inc ptr+1
        jmp dp_next
dp_blank:
        cpy box_iw
        beq dp_next
        lda #$20
        jsr plot
        iny
        bne dp_blank
dp_next:
        inc cur_line
        inc row
        dec count
        bne dp_row
        jsr dividers            // lines across the box go over the text
        // fall through

// draw_more: "more" in the bottom frame when more text follows
draw_more:
        lda L_BW
        cmp #7
        bcc mo_exit             // box too narrow for the marker
        lda L_BFRAME
        sta cur_color
        lda L_BY
        clc
        adc L_BH
        tax
        dex                     // bottom frame row
        lda L_BX
        clc
        adc L_BW
        sec
        sbc #6
        jsr set_pos
        lda top_line
        clc
        adc box_ih
        bcs mo_none
        cmp text_lines
        bcs mo_none
        ldy #3
mo_text:
        lda more_txt,y
        jsr plot
        dey
        bpl mo_text
mo_exit:
        rts
mo_none:
        lda L_FRAMES+4          // restore the frame's horizontal character
        sta tmp
        ldy #3
mo_hz:
        lda tmp
        jsr plot
        dey
        bpl mo_hz
        rts

// rd_text: A = (ptr),y from the page text, which lives in the RAM under the
// KERNAL ROM. The KERNAL is switched off for these few cycles ($01: $36 ->
// $35; the I/O chips stay in, so the modem keeps working, and an NMI goes
// through the RAM vector at $FFFA that hw_init set). Interrupts are held
// off meanwhile (and left as they were, so modules may call REDRAW from
// their frame hook). Keeps X and Y; the flags are not kept.
rd_text:
        php
        sei
        dec $01
        lda (ptr),y
        inc $01
        plp
        rts

// ---------------------------------------------------------------
// Screen helpers
// set_pos: X = row, A = column -> scr points at that screen cell
// plot:    A = screen code at (scr),Y in cur_color. Keeps X and Y.
// ---------------------------------------------------------------
set_pos:
        clc
        adc row_lo,x
        sta scr
        lda row_hi,x
        adc #0
        sta scr+1
        rts

plot:
        sta (scr),y
        lda scr+1
        pha
        clc
        adc #>($d800 - SCREEN)  // screen page -> colour RAM page
        sta scr+1
        lda cur_color
        sta (scr),y
        pla
        sta scr+1
        rts

// ---------------------------------------------------------------
// hw_init: modem (NMI) and the music/effects interrupt hook
// ---------------------------------------------------------------
hw_init:
        sei
        lda #0
        sta rx_head
        sta rx_tail
        sta music_on
        sta sfx_on
        ldx #help_n - mod_state // module variables, the modem drain's flag...:
!:      sta mod_state,x         // RAM here holds leftovers at power-up
        dex
        bpl !-

        lda IRQ_VEC             // chain our hook in front of the KERNAL IRQ
        sta old_irq
        lda IRQ_VEC+1
        sta old_irq+1
        lda #<irq_hook
        sta IRQ_VEC
        lda #>irq_hook
        sta IRQ_VEC+1

        lda #<nmi_handler
        sta NMI_VEC
        sta $fffa               // the same, for while rd_text has the KERNAL
        lda #>nmi_handler       // switched off (writes land in the RAM under it)
        sta NMI_VEC+1
        sta $fffb

        sta ACIA_STATUS         // programmed reset (value written is ignored)
        lda #$1f                // 8N1, internal baud generator, 38400 (SwiftLink timing)
        sta ACIA_CTRL
        lda #$09                // DTR on, receive IRQ enabled, transmit IRQ off
        sta ACIA_CMD
        lda ACIA_STATUS         // clear anything pending
        lda ACIA_DATA
        cli
        rts

// ---------------------------------------------------------------
// NMI handler: drain every pending byte from the ACIA into the ring
// buffer (reading the status register acknowledges the interrupt).
//
// The NMI reacts to the ACIA's IRQ line going low, and reading the status
// register clears that IRQ. A byte that arrives just as the status is being
// read can lose its IRQ to that read: no NMI comes for it, and the next byte
// overwrites it (an overrun). So, like the classic terminal programs, the
// status is read only here, once per NMI, right after a byte's IRQ: then the
// next byte can't be arriving (it comes ~256 cycles later at 38400 baud). One
// byte per NMI, no second look; nothing else reads the status while bytes
// may come (tx_byte waits a byte time instead of polling it). This is also
// the cheapest path (~65 cycles a byte). (An earlier drain loop with extra
// status reads, plus main code polling the ACIA, lost a byte now and then:
// the client hung, or later went back to the "Connect to" screen.)
// A module that needs timer NMIs (sample players) takes over the NMI
// with the NMI_ON service and drains the ACIA itself.
// ---------------------------------------------------------------
nmi_handler:
        bit mod_nmi             // (one byte, so switching is safe at any time)
        bpl !+
nmi_mod: jmp $0000              // patched by NMI_ON: the module's handler
!:      pha
        txa
        pha
        lda rx_busy             // a module is in acia_drain: it takes the
        bne nh_done             // bytes (and reads the status itself)
        lda ACIA_STATUS         // ONE look, ONE byte per NMI (see above)
.if (DEBUG_RX) {
        tax
        and #$04                // overrun: the ACIA lost a byte
        beq !+
        lda #2                  // debug: the border turns RED
        sta dbg_rx
!:      txa
}
        and #$08                // receiver data register full?
        beq nh_done
        ldx rx_head             // take the slot first, then the byte: if
        inc rx_head             // another NMI comes in between, it gets the next
.if (DEBUG_RX) {
        lda rx_head             // caught up with the reader: the ring buffer
        cmp rx_tail             // overflowed
        bne !+
        lda #5                  // debug: the border turns GREEN
        sta dbg_rx
!:
}
        lda ACIA_DATA
        sta rx_buf,x
nh_done:
        pla
        tax
        pla
        rti

// acia_drain: received bytes into rx_buf, for a module's NMI handler
// (ACIA_DRAIN, when it owns the NMIs). The client's own NMI has its short
// path above. Carry set if there were any. Uses A, X.
// A module's NMI handler can be interrupted by its own next NMI (timer), so
// rx_busy keeps a second drain from storing the byte the first one is taking.
acia_drain:
        clc
ad_loop:
        lda ACIA_STATUS
        and #$08                // receiver data register full?
        beq ad_done
        lda rx_busy             // the drain we interrupted is taking it (and
        bne ad_done             // looks again afterwards)
        inc rx_busy
        lda ACIA_STATUS         // still there? (a drain interrupting us may have taken it)
.if (DEBUG_RX) {
        tax
        and #$04                // overrun: the ACIA lost a byte (a new one came
        beq !+                  // before the last was read)
        lda #2                  // debug: the border turns RED
        sta dbg_rx
!:      txa
}
        and #$08
        beq ad_rel
        lda ACIA_DATA
        ldx rx_head
        sta rx_buf,x
        inc rx_head             // 8-bit index wraps at 256 by itself
.if (DEBUG_RX) {
        ldx rx_head             // caught up with the reader: the ring buffer
        cpx rx_tail             // overflowed (256 unread bytes lost)
        bne !+
        lda #5                  // debug: the border turns GREEN
        sta dbg_rx
!:
}
        sec
ad_rel: dec rx_busy
        jmp ad_loop
ad_done:
        rts

// mod_key: from ui_loop, A = key. Carry set if the module used it (A kept).
mod_key:
        bit mod_state
        bmi !+
        clc
        rts
!:      pha
        jsr hk_key
        pla
        rts

// rx_get: carry clear and A = byte if data was waiting, else carry set
rx_get:
        ldx rx_tail
        cpx rx_head
        beq rx_empty
        lda rx_buf,x
        inc rx_tail
        clc
        rts
rx_empty:
        sec
        rts

// rx_wait: block until a byte arrives (A). Keeps Y. F2 (SHIFT+F1) held
// while waiting -> hang up, as F2 does everywhere else.
rx_wait:
        lda CUR_KEY
        cmp #4                  // the F1/F2 key
        bne rw_get
        lda SHFLAG
        lsr                     // bit 0: SHIFT
        bcc rw_get
        jmp connect_screen      // resets the stack and hangs up
rw_get:
        jsr rx_get
        bcs rx_wait
        rts

// rx_flush: throw away everything received so far
rx_flush:
        lda rx_head
        sta rx_tail
        rts

// tx_byte: send A (A, X, Y kept). It doesn't poll the transmitter through
// the status register: a status read could swallow the IRQ of a byte
// arriving then (see nmi_handler). Instead it waits one byte time after
// each byte (~320 cycles: 38400 baud is ~257 on PAL, ~267 on NTSC), so the
// next one finds the transmitter free.
tx_byte:
        sta ACIA_DATA
        pha
        txa
        pha
        ldx #64                 // 64 x 5 cycles
!:      dex
        bne !-
        pla
        tax
        pla
        rts

// tx_str: send the zero-terminated string at X (low) / Y (high)
tx_str:
        stx ptr
        sty ptr+1
        ldy #0
tx_str_loop:
        lda (ptr),y
        beq tx_str_done
        jsr tx_byte
        iny
        bne tx_str_loop
tx_str_done:
        rts

// petscii_to_ascii: $41-$5A -> $61-$7A, $C1-$DA -> $41-$5A
petscii_to_ascii:
        cmp #$41
        bcc p2a_done
        cmp #$5b
        bcc p2a_lower
        cmp #$c1
        bcc p2a_done
        cmp #$db
        bcs p2a_done
        and #$7f
        rts
p2a_lower:
        ora #$20
p2a_done:
        rts

// ---------------------------------------------------------------
// Tables
// ---------------------------------------------------------------
row_lo: .fill 25, <(SCREEN + i*40)
row_hi: .fill 25, >(SCREEN + i*40)

more_txt:
        .byte $0d,$0f,$12,$05              // "more" as screen codes

// Message types with a fixed buffer: type, first page, end page (exclusive)
type_tab:   .byte MSG_LAYOUT, MSG_TEXT, MSG_SFX, MSG_BG, MSG_PICTURE, MSG_INPUT, MSG_APP, MSG_GAME, MSG_HELP
start_tab:  .byte >layout_buf, >text_buf, >sfx_buf, >bg_buf, >pic_buf, >inp_buf, >app_buf, >gs_buf, >gs_buf
end_tab:    .byte $c4, $ff, $c5, >BG_END, $80, $c7, $c8, $d0, $d0

// Message types handle_msgs keeps track of, in the order it acts on them
got_types:  .byte MSG_BG, MSG_LAYOUT, MSG_MUSIC, MSG_SFX, MSG_PICTURE, MSG_TEXT, MSG_INPUT
got_bits:   .byte 1, 2, 4, 8, 16, 32, 64

// The KERNAL's own CIA timer values (NTSC, PAL), restored when disconnected
kernal_timer_lo: .byte $95, $25
kernal_timer_hi: .byte $42, $40

// Strings sent to the modem/server are plain ASCII
.encoding "ascii"
default_addr:                               // shown on the "Connect to" screen at start
        .text DEFAULT_SERVER                // (:server=... when building, see the top)
        .fill ADDR_MAX + 1 - (* - default_addr), 0
.errorif DEFAULT_SERVER.size() > ADDR_MAX, "The :server address is longer than can be typed (38)"
hello_str:
        .text "HELLO "
        .byte 0
pal_str:                                    // (V2: this client asks "Allow?" once at
        .text "PAL V2"                      // the start of a visit, HELP n... see the
        .byte 10, 0                         // top of this file)
ntsc_str:
        .text "NTSC V2"
        .byte 10, 0
get_str:
        .text "G "
        .byte 0
quit_str:
        .text "Q"
        .byte 10, 0

.errorif * > MUSIC_START, "Main client code has grown into the music area at $1000"

// ===============================================================
// Second code block. Stored here in the program file, copied to
// $3000 at start, and run from there (music loads over this spot).
// Main code calls its routines by name, at their $3000-block addresses.
// ===============================================================
reloc_src:
.pseudopc RELOC_START {

// ---------------------------------------------------------------
// connect_screen: the "Connect to" screen. Every disconnect and
// abort lands here, so reset the stack and hang up first.
// ---------------------------------------------------------------
connect_screen:
        ldx saved_sp
        txs
        jsr music_stop
        jsr mc_off
        jsr mod_kill            // a module ends with the visit
        lda #0                  // no sprites, background or app here
        sta mod_allow           // next visit asks "Allow?" again
        sta VIC_SPR_ENA
        sta glide_on
        sta has_bg
        sta app_keys
        sta poll_wanted
        sta app_buf+1           // no module explanation from the last visit
        ldx PAL_FLAG            // put the KERNAL's own interrupt rate back
        lda kernal_timer_lo,x
        sta CIA1_TA_LO
        lda kernal_timer_hi,x
        sta CIA1_TA_HI
        lda online
        beq cs_draw
        ldx #<quit_str          // server closes the line; the modem says
        ldy #>quit_str          // NO CARRIER (QUIT also cancels a dial)
        jsr tx_str
        lda #0
        sta online
        lda #60                 // give it a second, then forget the replies
        jsr wait_jiffies
        jsr rx_flush
cs_draw:
        jsr font_from_rom       // a clean font for the prompt and the next visit
        jsr draw_connect
cs_key:
        jsr GETIN
        beq cs_key
        cmp #KEY_RETURN
        beq cs_dial
        cmp #KEY_DEL
        bne !+
        ldx addr_len
        beq cs_key
        dec addr_len
        jsr draw_input
        jmp cs_key
!:      jsr petscii_to_ascii
        cmp #$20                // only printable characters
        bcc cs_key
        cmp #$7b
        bcs cs_key
        ldx addr_len
        cpx #ADDR_MAX
        bcs cs_key
        sta addr_buf,x
        inc addr_len
        jsr draw_input
        jmp cs_key

// cs_dial: ATDT <address>, then read the modem's reply lines
cs_dial:
        ldx addr_len
        beq cs_key
        lda #0
        sta addr_buf,x          // zero-terminate for tx_str
        lda #STATUS_ROW
        ldx #<dialing_txt
        ldy #>dialing_txt
        jsr print_line
        ldx #<wake_str          // ATH first: makes sure the modem is on-hook, and
        ldy #>wake_str          // after a failed call it drops the first characters
        jsr tx_str              // it gets, so these are the ones it can lose
        lda #30
        jsr wait_jiffies
        jsr rx_flush
        ldx #<atdt_str
        ldy #>atdt_str
        jsr tx_str
        ldx #<addr_buf
        ldy #>addr_buf
        jsr tx_str
        lda #13
        jsr tx_byte
        lda #1                  // from now on, leaving means hanging up
        sta online

cd_line:
        lda #0
        sta line_len
cd_char:
        jsr rx_wait             // F2 cancels (back to connect_screen)
        cmp #13
        beq cd_eol
        cmp #10
        beq cd_eol
        cmp #$61                // make letters upper case
        bcc !+
        cmp #$7b
        bcs !+
        and #$df
!:      ldx line_len
        cpx #ADDR_MAX
        bcs cd_char
        sta line_buf,x
        inc line_len
        jmp cd_char
cd_eol:
        ldx line_len
        cpx #4                  // ignore blank and very short lines
        bcc cd_line
        lda #0
        sta line_buf,x
        lda #STATUS_ROW         // show what the modem said
        ldx #<line_buf
        ldy #>line_buf
        jsr print_line
        lda #0                  // compare the first 4 characters with the replies
        sta tmp
cd_entry:
        ldy tmp
        ldx #0
cd_cmp:
        lda line_buf,x
        cmp modem_replies,y
        bne cd_next
        iny
        inx
        cpx #4
        bne cd_cmp
        lda tmp                 // entry 0 is CONNECT, the rest are failures
        beq cd_ok
        lda #0
        sta online
        jmp cs_key              // the reply stays on screen; edit or try again
cd_ok:
        jmp enter_station
cd_next:
        lda tmp
        clc
        adc #4
        sta tmp
        cmp #MODEM_REPLIES_LEN
        bne cd_entry
        jmp cd_line             // something else (e.g. the echoed command)

// wait_jiffies: wait A interrupts (1/60 s each)
wait_jiffies:
        clc
        adc JIFFY
!:      cmp JIFFY
        bne !-
        rts

// draw_connect: the whole "Connect to" screen
draw_connect:
        lda #14
        sta BORDER_COLOR
        lda #6
        sta BG_COLOR
        jsr clear_screen
        lda #7
        sta cur_color
        lda #1
        ldx #<title_txt
        ldy #>title_txt
        jsr print_line
        lda #1
        sta cur_color
        lda #4
        ldx #<prompt_txt
        ldy #>prompt_txt
        jsr print_line
        lda #14
        sta cur_color
        lda #23
        ldx #<keys_txt
        ldy #>keys_txt
        jsr print_line
        // fall through

// draw_input: the address being typed, with a block cursor after it
draw_input:
        lda #3
        sta cur_color
        ldx addr_len
        lda #0
        sta addr_buf,x
        lda #INPUT_ROW
        ldx #<addr_buf
        ldy #>addr_buf
        jsr print_line
        ldy addr_len
        lda #$a0                // reverse space
        jmp plot

// ---------------------------------------------------------------
// print_line: A = screen row, X/Y = zero-terminated ASCII string.
// Printed from column 1 in cur_color, rest of the row cleared.
// Leaves ptr at the string and its length in plen.
// ---------------------------------------------------------------
print_line:
        stx ptr
        sty ptr+1
        tax
        lda #1
        jsr set_pos
        ldy #0
pl_char:
        lda (ptr),y
        beq pl_end
        jsr ascii_to_screen
        jsr plot
        iny
        bne pl_char
pl_end:
        sty plen
pl_pad:
        cpy #39
        bcs pl_done
        lda #$20
        jsr plot
        iny
        bne pl_pad
pl_done:
        rts

// ascii_to_screen: ASCII in A -> screen code (lower/upper case set)
ascii_to_screen:
        cmp #$60
        bcc !+
        sbc #$60                // a-z -> 1-26 (carry is set)
        rts
!:      cmp #$40
        bcc a2s_done            // space, digits, punctuation: unchanged
        beq a2s_at
        cmp #$5b
        bcc a2s_done            // A-Z: unchanged
        sbc #$40                // [ \ ] ^ _ (carry is set)
a2s_done:
        rts
a2s_at:
        lda #0
        rts

// ---------------------------------------------------------------
// show_help: full-screen list of keys, waits for a key
// ---------------------------------------------------------------
// fetch_help: F1 while connected. The server sends the help text (its
// help.txt, or the page's own) as an 'H' message into the game-script
// buffer, which is free by now (scripts run as soon as they arrive).
// F1 again asks for the next page: "HELP 0" for the first, then HELP 1,
// 2...; the server wraps round after the last one.
fetch_help:
        lda #0
        sta help_n
fh_next:
        ldx #<help_str
        ldy #>help_str
        jsr tx_str
        lda help_n
        jsr tx_dec
        lda #10
        jsr tx_byte
        lda #MSG_HELP
        jsr handle_msgs
        ldx #<gs_buf
        ldy #>gs_buf
        jsr show_help_at
        cpx #KEY_F1
        bne !+
        inc help_n
        bne fh_next             // (always)
!:      rts

// show_help_at: X/Y = help text (zero-terminated ASCII lines, $FF at the
// end), shown full screen until a key is pressed (X = the key)
show_help_at:
        jsr text_screen
!:      jsr GETIN
        beq !-
        tax
        // fall through

// text_done: a full-screen text is finished: sprites back, page uncovered
text_done:
        lda spr_save
        sta VIC_SPR_ENA
        lda #0
        sta MOD_COVERED
        rts

// text_screen: X/Y = lines as for show_help_at: hide the sprites, mark the
// page covered (for modules), clear the screen and print the lines
text_screen:
        stx tmp
        lda VIC_SPR_ENA         // hide sprites while the text is up
        sta spr_save
        lda #0
        sta VIC_SPR_ENA
        lda #1
        sta MOD_COVERED
        tya
        pha
        jsr clear_screen
        pla
        tay
        ldx tmp
        lda #1
        sta cur_color
        sta row
sh_line:
        lda row
        jsr print_line
        inc row
        ldy plen                // next string: ptr + length + 1
        iny
        lda (ptr),y
        cmp #$ff                // end of the help text
        beq sh_end
        tya
        clc
        adc ptr
        tax
        lda ptr+1
        adc #0
        tay
        bne sh_line             // (always: the text isn't in page 0)
sh_end: rts

// ---------------------------------------------------------------
// gfx_init: copy the ROM font to RAM, move the screen to VIC bank 1.
// Runs once at start, before the modem interrupt is switched on
// (the I/O chips are hidden while the character ROM is read).
// ---------------------------------------------------------------
gfx_init:
        jsr font_from_rom
        lda #0
        sta has_bg
        sta VIC_SPR_ENA
        jsr clear_screen
        lda CIA2_PRA            // VIC bank 1 ($4000-$7FFF)
        and #$fc
        ora #$02
        sta CIA2_PRA
        lda #$12                // screen at bank+$0400, characters at bank+$0800
        sta VIC_MEM
        rts

// font_from_rom: the ROM font into the character set and into the spare
// copy (used to undo a page's tiles). At start, and on every "Connect to"
// screen, so a visit starts from a known-good font even if the last one
// ended with a page's tiles loaded (or the spare copy was damaged). While
// the character ROM is in, the I/O chips are out of sight: interrupts are
// held off, and the modem's receive interrupt is switched off (an NMI then
// would read ROM instead of the ACIA).
font_from_rom:
        sei
        lda #$0b                // modem: receive IRQ off (DTR stays on)
        sta ACIA_CMD
        lda $01
        and #$fa                // BASIC ROM off (bit 0), character ROM in (bit 2)
        sta $01
        lda #$d8                // the lower/upper case font
        ldx #>CHARSET
        jsr copy8
        lda $01
        ora #$04                // I/O back in
        sta $01
        lda #$09                // receive IRQ back on (as hw_init set it)
        sta ACIA_CMD
        cli
        lda #>CHARSET           // the spare copy
        ldx #>FONT_COPY
        jmp copy8

// copy8: copy 8 pages (2 KB) from page A to page X
copy8:
        sta ptr+1
        stx scr+1
        ldy #0
        sty ptr
        sty scr
        ldx #8
!:      lda (ptr),y
        sta (scr),y
        iny
        bne !-
        inc ptr+1
        inc scr+1
        dex
        bne !-
        rts

// ---------------------------------------------------------------
// apply_bg: a 'B' message has arrived. Put the font back, then copy
// this page's tiles into their character slots.
// ---------------------------------------------------------------
.label BG_SCREEN = bg_buf + 1
.label BG_COLORS = bg_buf + 1001
.label BG_TILES  = bg_buf + 2001

apply_bg:
        lda #>FONT_COPY
        ldx #>CHARSET
        jsr copy8
        lda bg_buf              // 0 = no background on this page
        jsr mod_in_bg           // (a module or part has borrowed the buffer)
        bcc !+
        lda #0
!:      sta has_bg
        cmp #0                  // (STA sets no flags: without this the BEQ tested
        beq ab_done             // the CPX above, and a page without a background
                                // got the last background's tiles copied back in)
        ldx BG_TILES
        beq ab_done
        lda #<(BG_TILES + 1)
        sta ptr
        lda #>(BG_TILES + 1)
        sta ptr+1
ab_tile:
        ldy #0
        lda (ptr),y             // character number -> scr = CHARSET + n * 8
        sta scr
        tya
        asl scr
        rol
        asl scr
        rol
        asl scr
        rol
        clc
        adc #>CHARSET
        sta scr+1
        ldy #8                  // copy the 8 bytes after the number
!:      lda (ptr),y
        dey
        sta (scr),y
        bne !-
        lda ptr
        clc
        adc #9
        sta ptr
        bcc !+
        inc ptr+1
!:      dex
        bne ab_tile
ab_done:
        rts

// draw_bg: background screen codes and colours onto the screen
draw_bg:
        ldx #0
!:      lda BG_SCREEN,x
        sta SCREEN,x
        lda BG_SCREEN+250,x
        sta SCREEN+250,x
        lda BG_SCREEN+500,x
        sta SCREEN+500,x
        lda BG_SCREEN+750,x
        sta SCREEN+750,x
        lda BG_COLORS,x
        sta $d800,x
        lda BG_COLORS+250,x
        sta $d800+250,x
        lda BG_COLORS+500,x
        sta $d800+500,x
        lda BG_COLORS+750,x
        sta $d800+750,x
        inx
        cpx #250
        bne !-
        rts

bit_mask:   .byte 1, 2, 4, 8, 16, 32, 64, 128

// ---------------------------------------------------------------
// Game scripts. A 'G' message is a list of steps, each a step number
// and its arguments; the client runs them in order:
//   0 END
//   1 WAIT frames               (1/60 s each; sprites keep gliding)
//   2 CELLS x y n colour c1..cn (characters in a row, one colour)
//   3 FILL x y w h char colour  (a rectangle)
//   4 TILE char b1..b8          (redefine a character's 8 bytes)
//   5 SPRITE i shape xlo xhi y colour flags  (flags: 1 multicolour,
//                                2 wide, 4 tall, 8 behind; VIC coordinates)
//   6 HIDE i
//   7 MOVE i dxlo dxhi dylo dyhi frames  (glide; step per frame in
//                                8.8 fixed point, signed)
//   8 SHAPE slot b1..b63        (sprite shape at $4000 + slot*64)
//   9 SNDRESET                  (empty the sound bank)
//  10 SOUND id len b1..blen     (store an effect in the bank)
//  11 PLAY id
//  12 MCOLOR on c1 c2           (multicolour tiles: cells with colour 8-15
//                                use c1/c2 too; text stays crisp in 0-7)
//  13 CLEAR colour              (empty the game layer, redraw the screen)
//  14 COLORS border background
//  15 SPRITES mc1 mc2           (all sprites off, glides stopped, expand/
//                                multicolour/behind cleared; the shared
//                                sprite colours. A page's own sprites are
//                                sent as SPRITES, then SHAPE + SPRITE each)
// CELLS/FILL draw into the game layer (the background buffer), so the
// help screen and other redraws keep the game's picture.
// ---------------------------------------------------------------
.label GS_STEPS = 16

run_script:
        lda #<gs_buf
        sta ptr
        lda #>gs_buf
        sta ptr+1
gs_loop:
        jsr gnext
        cmp #GS_STEPS
        bcs gs_end              // END (0 is in the table) or unknown: stop
        asl
        tax
        lda gs_table+1,x        // jump through the table (rts trick)
        pha
        lda gs_table,x
        pha
        rts
gs_end:
        lda #0                  // drop keys pressed during the animation
        sta $c6
        rts

gs_table:
        .word gs_end-1, gs_wait-1, gs_cells-1, gs_fill-1, gs_tile-1
        .word gs_sprite-1, gs_hide-1, gs_move-1, gs_shape-1, gs_sndreset-1
        .word gs_sound-1, gs_play-1, gs_mcolor-1, gs_clear-1, gs_colors-1
        .word gs_sprites-1

// gnext: next script byte in A (Y = 0)
gnext:
        ldy #0
        lda (ptr),y
        inc ptr
        bne !+
        inc ptr+1
!:      rts

gs_wait:
        jsr gnext
        jsr wait_jiffies
        jmp gs_loop

gs_cells:
        jsr gnext
        sta gx
        jsr gnext
        sta gy
        jsr gnext
        sta gn
        jsr gnext
        sta cur_color
        ldx gy
        lda gx
        jsr gl_setup
        lda #0
        sta gi
!:      lda gi
        cmp gn
        beq !+
        jsr gnext
        ldy gi
        jsr plot_layer
        inc gi
        jmp !-
!:      jmp gs_loop

gs_fill:
        jsr gnext
        sta gx
        jsr gnext
        sta gy
        jsr gnext
        sta gw
        jsr gnext
        sta gh
        jsr gnext
        sta gc
        jsr gnext
        sta cur_color
        lda gh
        beq gf_done
gf_row:
        ldx gy
        lda gx
        jsr gl_setup
        ldy #0
!:      cpy gw
        beq !+
        lda gc
        jsr plot_layer
        iny
        bne !-
!:      inc gy
        dec gh
        bne gf_row
gf_done:
        jmp gs_loop

// gl_setup: X = row, A = column: scr -> screen, gl_scr/gl_col -> game layer
gl_setup:
        jsr mod_guard_bg
        jsr set_pos
        lda scr
        clc
        adc #<(BG_SCREEN - SCREEN)
        sta gl_scr+1
        lda scr+1
        adc #>(BG_SCREEN - SCREEN)
        sta gl_scr+2
        lda scr
        clc
        adc #<(BG_COLORS - SCREEN)
        sta gl_col+1
        lda scr+1
        adc #>(BG_COLORS - SCREEN)
        sta gl_col+2
        lda #1
        sta has_bg
        rts

// plot_layer: A = character at (scr),Y and in the game layer, in cur_color
plot_layer:
        pha
        jsr plot
        pla
gl_scr: sta $ffff,y             // patched by gl_setup
        lda cur_color
gl_col: sta $ffff,y
        rts

gs_tile:
        jsr gnext               // character -> scr = CHARSET + n * 8
        sta scr
        lda #0
        asl scr
        rol
        asl scr
        rol
        asl scr
        rol
        clc
        adc #>CHARSET
        sta scr+1
        lda #0
        sta gi
!:      jsr gnext
        ldy gi
        sta (scr),y
        inc gi
        lda gi
        cmp #8
        bne !-
        jmp gs_loop

gs_shape:
        jsr gnext               // slot -> scr = SPRITE_DATA + slot * 64
        tax
        lsr
        lsr
        clc
        adc #>SPRITE_DATA
        sta scr+1
        txa
        asl
        asl
        asl
        asl
        asl
        asl
        sta scr
        lda #0
        sta gi
!:      jsr gnext
        ldy gi
        sta (scr),y
        inc gi
        lda gi
        cmp #63
        bne !-
        jmp gs_loop

gs_sprite:
        jsr gnext
        sta gi                  // sprite number
        jsr gnext
        ldx gi
        sta SCREEN+$3f8,x       // its shape
        lda #0
        sta gl_frames,x         // (no glide)
        lda #$80                // start fractions at one half, for rounding
        sta sxf,x
        sta syf,x
        jsr gnext
        ldx gi
        sta sx_lo,x
        jsr gnext
        ldx gi
        and #1
        sta sx_hi,x
        jsr gnext
        ldx gi
        sta sy,x
        jsr gnext
        ldx gi
        sta $d027,x             // colour
        jsr spr_place
        jsr gnext
        sta tmp                 // flags
        ldx gi
        lda bit_mask,x
        eor #$ff
        sta gmaskn
        lda $d01c               // multicolour
        and gmaskn
        lsr tmp
        bcc !+
        ora bit_mask,x
!:      sta $d01c
        lda $d01d               // wide
        and gmaskn
        lsr tmp
        bcc !+
        ora bit_mask,x
!:      sta $d01d
        lda $d017               // tall
        and gmaskn
        lsr tmp
        bcc !+
        ora bit_mask,x
!:      sta $d017
        lda $d01b               // behind the characters
        and gmaskn
        lsr tmp
        bcc !+
        ora bit_mask,x
!:      sta $d01b
        lda VIC_SPR_ENA
        ora bit_mask,x
        sta VIC_SPR_ENA
        jmp gs_loop

// spr_place: X = sprite: position registers from sx_lo/sx_hi/sy (keeps X)
spr_place:
        txa
        asl
        tay
        lda sx_lo,x
        sta $d000,y
        lda sy,x
        sta $d001,y
        lda sx_hi,x
        beq !+
        lda $d010
        ora bit_mask,x
        bne sp_hi
!:      lda bit_mask,x
        eor #$ff
        and $d010
sp_hi:  sta $d010
        rts

gs_hide:
        jsr gnext
        tax
        lda #0
        sta gl_frames,x
        lda bit_mask,x
        eor #$ff
        and VIC_SPR_ENA
        sta VIC_SPR_ENA
        jmp gs_loop

gs_move:
        jsr gnext
        sta gi
        jsr gnext
        ldx gi
        sta gdx_l,x
        jsr gnext
        ldx gi
        sta gdx_h,x
        jsr gnext
        ldx gi
        sta gdy_l,x
        jsr gnext
        ldx gi
        sta gdy_h,x
        jsr gnext
        ldx gi
        sta gl_frames,x         // (the interrupt starts moving it now)
        lda #1
        sta glide_on
        jmp gs_loop

// glide_tick: from the interrupt. One step for every gliding sprite.
glide_tick:
        lda #0
        sta glide_any
        ldx #7
gt_one:
        lda gl_frames,x
        beq gt_next
        dec gl_frames,x
        clc                     // x += dx (8.8, 9-bit whole part)
        lda sxf,x
        adc gdx_l,x
        sta sxf,x
        lda sx_lo,x
        adc gdx_h,x
        sta sx_lo,x
        lda gdx_h,x             // sign of dx (carry is kept)
        and #$80
        beq !+
        lda #$ff
!:      adc sx_hi,x
        and #1
        sta sx_hi,x
        clc                     // y += dy
        lda syf,x
        adc gdy_l,x
        sta syf,x
        lda sy,x
        adc gdy_h,x
        sta sy,x
        jsr spr_place
        inc glide_any
gt_next:
        dex
        bpl gt_one
        lda glide_any
        sta glide_on            // none left: stop calling this
        rts

gs_sndreset:
        lda #0                  // forget all 16 sounds
        ldx #31
!:      sta snd_bank,x
        dex
        bpl !-
        lda #<(snd_bank+32)
        sta snd_next
        lda #>(snd_bank+32)
        sta snd_next+1
        jmp gs_loop

gs_sound:
        jsr gnext
        asl
        sta gi                  // id * 2
        jsr gnext
        sta gn                  // length
        lda snd_next            // room for it before the script buffer?
        clc
        adc gn
        lda snd_next+1
        adc #0
        cmp #>gs_buf
        bcc !+
        lda gn                  // no: skip its bytes
        clc
        adc ptr
        sta ptr
        bcc gs_snd_done
        inc ptr+1
        bne gs_snd_done
!:      ldx gi                  // yes: remember where, then copy
        lda snd_next
        sta snd_bank,x
        sta scr
        lda snd_next+1
        sta snd_bank+1,x
        sta scr+1
        lda #0
        sta gi
!:      lda gi
        cmp gn
        beq !+
        jsr gnext
        ldy gi
        sta (scr),y
        inc gi
        jmp !-
!:      lda snd_next
        clc
        adc gn
        sta snd_next
        bcc gs_snd_done
        inc snd_next+1
gs_snd_done:
        jmp gs_loop

gs_play:
        jsr gnext
        asl
        tax
        lda snd_bank+1,x
        beq !+                  // (not defined)
        pha
        lda snd_bank,x
        tay
        pla
        tax
        tya
        jsr sfx_play            // A/X = the effect
!:      jmp gs_loop

gs_mcolor:
        jsr gnext
        sta gi
        jsr gnext
        sta $d022
        jsr gnext
        sta $d023
        lda gi
        beq !+
        lda $d016
        ora #$10
        sta $d016
        jmp gs_loop
!:      jsr mc_off
        jmp gs_loop

gs_clear:
        jsr mod_guard_bg
        jsr gnext
        sta gc
        ldx #0
!:      lda #$20
        sta BG_SCREEN,x
        sta BG_SCREEN+250,x
        sta BG_SCREEN+500,x
        sta BG_SCREEN+750,x
        lda gc
        sta BG_COLORS,x
        sta BG_COLORS+250,x
        sta BG_COLORS+500,x
        sta BG_COLORS+750,x
        inx
        cpx #250
        bne !-
        lda #1
        sta has_bg
        lda ptr                 // (the redraw uses ptr)
        pha
        lda ptr+1
        pha
        jsr draw_screen
        jsr draw_menu
        jsr draw_page
        pla
        sta ptr+1
        pla
        sta ptr
        jmp gs_loop

gs_colors:
        jsr gnext
        sta BORDER_COLOR
        sta L_BORDER            // (so redraws keep it)
        jsr gnext
        sta BG_COLOR
        sta L_BG
        jmp gs_loop

gs_sprites:
        lda #0
        sta glide_on
        sta VIC_SPR_ENA
        sta $d010               // x high bits
        sta $d01c               // multicolour
        sta $d01d               // double width
        sta $d017               // double height
        sta $d01b               // behind text
        ldx #7
!:      sta gl_frames,x
        dex
        bpl !-
        jsr gnext
        sta $d025               // shared multicolour 1
        jsr gnext
        sta $d026               // shared multicolour 2
        jmp gs_loop

// set_sfx_src: A/X = effect address for the interrupt's effect player
set_sfx_src:
        ldy #0
        sty sfx_on              // stop the current effect first
        sta ih_src1+1
        sta ih_src2+1
        sta ih_src3+1
        stx ih_src1+2
        stx ih_src2+2
        stx ih_src3+2
        rts

mc_off:
        lda $d016               // multicolour tiles off
        and #$ef
        sta $d016
        rts

// ---------------------------------------------------------------
// draw_menu: the menu's visible rows, scrolled so the selection
// shows; the selected item reversed in L_MHI. An up arrow / "v" on the
// frame's right edge means more items above / below.
// ---------------------------------------------------------------
draw_menu:
        lda L_MW                // width 0: no menu on this page
        bne !+
        rts
!:      lda L_MH
        sec
        sbc #2
        sta mrows
        lda sel                 // selection above the window: scroll up
        cmp menu_top
        bcs !+
        sta menu_top
!:      lda menu_top            // selection below the window: scroll down
        clc
        adc mrows
        beq dmr_fix
        cmp sel
        beq dmr_fix
        bcs dmr_ok
dmr_fix:
        lda sel
        sec
        sbc mrows
        clc
        adc #1
        sta menu_top
dmr_ok:
        lda #<L_ITEMS           // ptr = first visible item
        sta ptr
        lda #>L_ITEMS
        sta ptr+1
        ldx menu_top
        beq dmr_start
!:      lda ptr
        clc
        adc menu_iw
        sta ptr
        bcc dmr_nc
        inc ptr+1
dmr_nc: dex
        bne !-
dmr_start:
        ldx L_MY
        inx
        stx row
        lda menu_top
        sta idx
        lda mrows
        sta count
dmr_item:
        lda L_MTEXT
        ldy #$00
        ldx idx
        cpx sel
        bne !+
        lda L_MHI
        ldy #$80                // reverse video
!:      sta cur_color
        sty revmask
        ldx row
        lda L_MX
        clc
        adc #1
        jsr set_pos
        ldy #0
        lda idx
        cmp items
        bcs dmr_blank
dmr_char:
        cpy menu_iw
        beq dmr_next
        lda (ptr),y
        ora revmask
        jsr plot
        iny
        bne dmr_char
dmr_next:
        lda ptr
        clc
        adc menu_iw
        sta ptr
        bcc dmr_after
        inc ptr+1
        bne dmr_after
dmr_blank:
        cpy menu_iw
        beq dmr_after
        lda #$20
        jsr plot
        iny
        bne dmr_blank
dmr_after:
        inc row
        inc idx
        dec count
        bne dmr_item

        lda L_MFRAME            // scroll marks
        sta cur_color
        lda L_FRAMES+12         // the menu frame's own horizontal character
        sta tmp
        ldx L_MY                // top edge
        jsr dmr_markpos
        lda tmp
        ldx menu_top
        beq !+
        lda #$1e                // up arrow
!:      jsr plot
        lda L_MY                // bottom edge
        clc
        adc L_MH
        tax
        dex
        jsr dmr_markpos
        lda menu_top
        clc
        adc mrows
        bcs !+                  // (can't be more)
        cmp items
        bcs !+
        lda #$16                // "v"
        bne dmr_plot
!:      lda tmp
dmr_plot:
        jmp plot

dmr_markpos:                    // X = row -> scr at the frame's second-last column, Y = 0
        lda L_MX
        clc
        adc L_MW
        sec
        sbc #2
        jsr set_pos
        ldy #0
        rts

// ---------------------------------------------------------------
// send_menu: <- on a full-screen page: ask for the menu back
// ---------------------------------------------------------------
send_menu:
        ldx #<menu_str
        ldy #>menu_str
        jsr tx_str
        jmp send_lf_wait

// send_notices: F4: open the notices panel (the server answers like a page)
send_notices:
        ldx #<notices_str
        ldy #>notices_str
        jsr tx_str
        jmp send_lf_wait

// ---------------------------------------------------------------
// send_key: A = PETSCII key for the page's app. Sends "KEY n" and
// handles the reply like a page request.
// ---------------------------------------------------------------
send_key:
        pha
        ldx #<key_str
        ldy #>key_str
        jsr tx_str
        pla
        jsr tx_dec
        // fall through

// send_lf_wait: end the line, then handle the reply up to its text
send_lf_wait:
        lda #10
        jsr tx_byte
        lda #MSG_TEXT
        jmp handle_msgs

// tx_dec: send A (0-255) as decimal digits
tx_dec:
        ldx #0                  // hundreds
!:      cmp #100
        bcc !+
        sbc #100
        inx
        bne !-
!:      sta tmp
        txa
        beq td_tens             // no leading zero
        ora #$30
        jsr tx_byte
        ldy #1                  // a hundreds digit was sent: tens always follow
        bne td_t
td_tens:
        ldy #0
td_t:   lda tmp
        ldx #0
!:      cmp #10
        bcc !+
        sbc #10
        inx
        bne !-
!:      sta tmp
        txa
        bne !+
        cpy #0
        beq td_ones             // no leading zero
!:      ora #$30
        jsr tx_byte
td_ones:
        lda tmp
        ora #$30
        jmp tx_byte

// ---------------------------------------------------------------
// input_mode: an 'I' message asked the visitor to type a line.
// RETURN sends "LINE text", RUN/STOP sends "CANCEL"; then the reply
// is handled like a page request.
// ---------------------------------------------------------------
.label INP_X     = inp_buf + 0
.label INP_Y     = inp_buf + 1
.label INP_W     = inp_buf + 2
.label INP_MAX   = inp_buf + 3
.label INP_COLOR = inp_buf + 4
.label INP_PX    = inp_buf + 5
.label INP_PY    = inp_buf + 6
.label INP_PLEN  = inp_buf + 7
.label INP_PROMPT = inp_buf + 8

input_mode:
        jsr im_prompt
        lda #0
        sta line_len
        lda INP_MAX             // never more than the line buffer holds
        and #$7f                // (bit 7: hidden typing)
        cmp #LINE_MAX
        bcc !+
        lda #LINE_MAX
!:      sta inp_max
im_draw:
        jsr im_field
im_key:
        jsr check_push          // news while typing: the page is redrawn,
        bcc !+                  // so put the prompt and the typing back
        jsr im_prompt
        jsr im_field
!:      jsr GETIN
        beq im_key
        cmp #KEY_RETURN
        beq im_send
        cmp #3                  // RUN/STOP
        beq im_cancel
        cmp #KEY_DEL
        bne !+
        ldx line_len
        beq im_key
        dec line_len
        jmp im_draw
!:      jsr petscii_to_ascii
        cmp #$20                // only printable characters
        bcc im_key
        cmp #$7b
        bcs im_key
        ldx line_len
        cpx inp_max
        bcs im_key
        sta line_buf,x
        inc line_len
        jmp im_draw

im_send:
        ldx line_len
        lda #0
        sta line_buf,x
        ldx #<line_str
        ldy #>line_str
        jsr tx_str
        ldx #<line_buf
        ldy #>line_buf
        jsr tx_str
        jmp send_lf_wait

im_cancel:
        ldx #<cancel_str
        ldy #>cancel_str
        jsr tx_str
        jmp send_lf_wait

// im_prompt: the input request's prompt, from INP_PY down: a row of up to
// the field's width each (a long prompt comes word-wrapped onto several
// rows, padded with spaces)
im_prompt:
        lda INP_COLOR
        sta cur_color
        lda INP_PY
        sta row
        ldx #0
ip_row: stx idx
        ldx row
        lda INP_PX
        jsr set_pos
        ldx idx
        ldy #0
!:      cpx INP_PLEN
        beq !+
        cpy INP_W
        beq ip_next
        lda INP_PROMPT,x
        jsr plot
        inx
        iny
        bne !-
ip_next:
        inc row
        bne ip_row              // (always)
!:      rts

// ---------------------------------------------------------------
// check_push: called while idle. Reads a notification if one came in,
// then sends POLL and handles the update. Carry set = page redrawn.
// Text from the modem instead of a message ("NO CARRIER") means the
// line dropped: back to the "Connect to" screen.
// ---------------------------------------------------------------
check_push:
        lda JIFFY_MID           // keep-alive: PING about every 2 minutes
        sec
        sbc ka_last
        cmp #28
        bcc !+
        lda JIFFY_MID
        sta ka_last
        ldx #<ping_str
        ldy #>ping_str
        jsr tx_str
        lda #10
        jsr tx_byte
!:      ldx rx_tail
        cpx rx_head
        beq cp_poll
        lda rx_buf,x            // peek at the first byte
        cmp #$20
        bcs !+
        jmp connect_screen      // CR/LF: the modem is talking, the call ended
!:      lda #MSG_NOTIFY
        jsr handle_msgs
cp_poll:
        lda poll_wanted
        bne !+
        clc
        rts
!:      lda #0
        sta poll_wanted
        ldx #<poll_str
        ldy #>poll_str
        jsr tx_str
        lda #10
        jsr tx_byte
        lda #MSG_TEXT
        jsr handle_msgs
        sec
        rts

// im_field: the typed text, a block cursor, then spaces to the field width.
// A line longer than the field scrolls: its end (and the cursor) stay in view.
im_field:
        ldx INP_Y
        lda INP_X
        jsr set_pos
        lda line_len            // first character shown: len + 1 - width, or 0
        clc
        adc #1
        sec
        sbc INP_W
        bcs !+
        lda #0
!:      sta tmp
        lda scr                 // plot uses Y as the column as well as the
        sec                     // index into line_buf: move the row start
        sbc tmp                 // left by the characters scrolled out
        sta scr
        bcs !+
        dec scr+1
!:      lda tmp
        tay
        clc
        adc INP_W
        sta im_end
!:      cpy line_len
        beq !+
        lda #$2a                // "*" for hidden typing (passwords)
        bit INP_MAX
        bmi im_star
        lda line_buf,y
        jsr ascii_to_screen
im_star:
        jsr plot
        iny
        bne !-
!:      lda #$a0
        jsr plot
        iny
!:      cpy im_end
        bcs !+
        lda #$20
        jsr plot
        iny
        bne !-
!:      rts

// ---------------------------------------------------------------
// show_picture: a 'P' message has arrived (already in place at
// $5800-$7F40). Show it as a multicolour bitmap until a key is
// pressed, then go back to text mode. The caller redraws the page.
// ---------------------------------------------------------------
show_picture:
        lda #1                  // (modules: the page is covered)
        sta MOD_COVERED
        lda VIC_SPR_ENA         // no sprites over the picture
        pha
        lda #0
        sta VIC_SPR_ENA
        lda $d011               // blank the display while switching
        and #$ef
        sta $d011
        lda PIC_BG
        sta BG_COLOR
        sta BORDER_COLOR
        ldx #0                  // colour RAM data
!:      lda pic_buf,x
        sta $d800,x
        lda pic_buf+250,x
        sta $d800+250,x
        lda pic_buf+500,x
        sta $d800+500,x
        lda pic_buf+750,x
        sta $d800+750,x
        inx
        cpx #250
        bne !-
        lda #$78                // screen at bank+$1C00, bitmap at bank+$2000
        sta VIC_MEM
        lda $d016               // multicolour on
        ora #$10
        sta $d016
        lda $d011               // bitmap mode on, display back on
        ora #$30
        sta $d011
!:      jsr GETIN               // any key leaves the picture
        beq !-
        lda $d011               // blank, bitmap mode off
        and #$cf
        sta $d011
        lda $d016               // multicolour off
        and #$ef
        sta $d016
        lda #$12                // text screen and character set again
        sta VIC_MEM
        jsr clear_screen
        lda $d011               // display back on
        ora #$10
        sta $d011
        pla
        sta VIC_SPR_ENA
        lda #0
        sta MOD_COVERED
        rts

// ---------------------------------------------------------------
// Data for this block (ASCII)
// ---------------------------------------------------------------
wake_str:     .byte 13
              .text "ATH"
              .byte 13, 0
atdt_str:     .text "ATDT "
              .byte 0
key_str:      .text "K "
              .byte 0
line_str:     .text "L "
              .byte 0
cancel_str:   .text "C"
              .byte 0
poll_str:     .text "P"
              .byte 0
help_str:     .text "H "
              .byte 0
menu_str:     .text "B"
              .byte 0
notices_str:  .text "N"
              .byte 0
ping_str:     .text "Z"
              .byte 0
allow_str:    .text "A "
              .byte 0
mod_str:      .text "M "
              .byte 0
title_txt:    .text "Commuter"
              .byte 0
prompt_txt:   .text "Connect to (address or phone number):"
              .byte 0
keys_txt:     .text "RETURN = Connect   F2 = Cancel"
              .byte 0
dialing_txt:  .text "Dialing..."
              .byte 0

// First 4 characters of the modem replies we act on; CONNECT must be first
modem_replies:
        .text "CONNNO CNO DNO ABUSYERRO"
.label MODEM_REPLIES_LEN = * - modem_replies


// ===============================================================
// Module loader. A module is machine code sent by the server ('C')
// into one of the loan areas below, started after the visitor says Y
// to "Allow?" (asked once per visit), and stopped when the server
// removes it, a message needs its memory, or the visit ends.
// Header at its load address (see modules/station_module.asm):
//   +0 "SNM1"   +4 jmp init    +7 jmp stop    +10 jmp frame
//   +13 jmp key +16 jmp data   +19 jmp redraw +22 data start, end
// ===============================================================

// Loan areas, in pages: low, picture, background, menu (while hidden),
// high, vic. (Background must stay third: mod_recv checks for X = 2.)
area_first: .byte $04, $58, $a0, $c2, $80, $50
area_end:   .byte $08, $80, $b8, $c4, $a0, $58

// The module's entry points; mod_patch points these jumps at it
hk_jmps:
hk_init:    jmp mod_rts
hk_stop:    jmp mod_rts
hk_frame:   jmp mod_rts
hk_key:     jmp mod_rts
hk_data:    jmp mod_rts
hk_redraw:  jmp mod_rts

// ---------------------------------------------------------------
// mod_recv: from recv_msg, A = 'C', 'D' or 'E', cnt = payload length.
// Reads the address, decides where the bytes may go, then lets
// rm_loop store them (end_page 0 = drop them all). A module can come
// in parts: 'C' (the header and code), then up to two 'E's in the same
// reply, each in another loan area; it owns the rest of each area
// (mod_first,x .. mod_end,x - 1; x = 0 the module, 1-2 its parts).
// ---------------------------------------------------------------
mod_recv:
        cmp #MSG_MODDATA
        beq md_recv
        cmp #MSG_MODPART
        beq mp_recv
        jsr mod_kill            // new code (or an empty "remove") replaces the module
        ldy #0
        jsr mr_claim
        bcs mr_drop
        jsr mod_patch
        lda #$40                // loaded; mod_act starts it after the reply
        sta mod_state
        lda #0
        sta d_addr+1
        jmp rm_loop
mp_recv:                        // 'E': only while its module waits to start
        lda mod_state
        cmp #$40
        bne mr_drop
        ldy #1                  // the first free part
        lda mod_end+1
        beq !+
        iny
        lda mod_end+2
        bne mr_drop
!:      jsr mr_claim
        bcc mr_go
mr_drop:
        lda #0
        sta end_page
mr_go:  jmp rm_loop

md_recv:                        // 'D': only into the module's own pages, or
        jsr mr_addr             // its parts' (data, or code it swaps in)
        bcs mr_drop
        lda mod_state
        beq mr_drop
        jsr mr_last
        sta tmp
        ldx #2
md_find:                        // the whole block inside one of them
        lda ptr+1
        cmp mod_first,x
        bcc md_next
        lda tmp
        cmp mod_end,x
        bcc md_ok
md_next:
        dex
        bpl md_find
        bmi mr_drop
md_ok:
        lda ptr
        sta d_addr
        lda ptr+1
        sta d_addr+1
        lda cnt_lo
        sta d_len
        lda mod_end,x
        sta end_page
        jmp rm_loop

// mr_claim: read the address; the bytes must fit in one loan area, whose
// rest the module then owns as Y (0 the module, 1-2 a part). Carry set:
// they don't (nothing claimed).
mr_claim:
        tya
        pha
        jsr mr_addr
        bcs mc_fail
        jsr mr_last             // the area must hold all of it
        sta tmp
        ldx #MOD_AREAS-1
mc_area:
        lda ptr+1
        cmp area_first,x
        bcc mc_next
        lda tmp
        cmp area_end,x
        bcc mc_ok
mc_next:
        dex
        bpl mc_area
mc_fail:
        pla
        sec
        rts
mc_ok:
        pla
        tay
        lda ptr+1               // it owns the rest of the area
        sta mod_first,y
        lda area_end,x
        sta mod_end,y
        sta end_page
        cpx #2                  // in the background buffer: no background now
        bne !+
        lda #0
        sta has_bg
!:      lda #1                  // no KERNAL cursor blinking into $0400
        sta $cc
        clc
        rts

// mr_addr: read the 2-byte address into ptr, cnt -= 2. Carry set (and
// nothing read) if the message is shorter than 3 bytes.
mr_addr:
        lda cnt_hi
        bne !+
        lda cnt_lo
        cmp #3
        bcs !+
        sec                     // too short
        rts
!:      jsr rx_wait
        sta ptr
        jsr rx_wait
        sta ptr+1
        lda cnt_lo
        sec
        sbc #2
        sta cnt_lo
        bcs !+
        dec cnt_hi
!:      clc
        rts

// mr_last: A = page of the last byte, ptr + cnt - 1 ($FF if past $FFFF). Uses X.
mr_last:
        lda ptr
        clc
        adc cnt_lo
        tax
        lda ptr+1
        adc cnt_hi
        bcs !+
        cpx #1                  // low byte 0: borrow one page
        sbc #0
        rts
!:      lda #$ff
        rts

// mod_patch: point hk_init..hk_nmi at the module's entries (ptr = header)
mod_patch:
        lda ptr
        clc
        adc #4
        tay
        lda ptr+1
        adc #0
        ldx #0
!:      sta hk_jmps+2,x
        pha
        tya
        sta hk_jmps+1,x
        clc
        adc #3
        tay
        pla
        adc #0
        inx
        inx
        inx
        cpx #6*3
        bne !-
mod_rts:
        rts

// ---------------------------------------------------------------
// mod_guard: from recv_msg, before a buffer is filled (ptr = its first
// page, cnt bytes, end_page): stop a module whose pages would be hit.
// ---------------------------------------------------------------
mod_guard:
        lda mod_state
        beq mg_done
        lda cnt_lo
        ora cnt_hi
        beq mg_done
        jsr mr_last
        cmp end_page            // (bytes past the buffer are dropped)
        bcc !+
        lda end_page
        sbc #1                  // (carry is set)
!:      sta tmp                 // the last page hit
        ldx #2                  // the module and its parts
mg_loop:
        lda ptr+1
        cmp mod_end,x
        bcs mg_next             // starts after it (or nothing there: end 0)
        lda tmp
        cmp mod_first,x
        bcs mg_kill             // and doesn't end before it
mg_next:
        dex
        bpl mg_loop
mg_done:
        rts
mg_kill:
        jmp mod_kill

// mod_guard_bg: a game script is about to draw into the background buffer.
// Keeps A and X (gl_setup's column and row); uses Y.
mod_guard_bg:
        jsr mod_in_bg
        bcc mg_done
        pha
        txa
        pha
        jsr mod_kill
        pla
        tax
        pla
        rts

// ---------------------------------------------------------------
// mod_kill: stop and forget the module (if any)
// ---------------------------------------------------------------
mod_kill:
        lda mod_state
        beq mg_done
        pha
        ldx #2
        lda #0
!:      sta mod_first,x         // the module and its parts own nothing now
        sta mod_end,x
        dex
        bpl !-
        tax
        stx d_addr+1
        stx mod_state           // frame hook off first
        stx MOD_TEXTCOL         // (the client draws the text's colour again)
        pla
        asl                     // carry set: it was running
        bcc mg_done
        jsr hk_stop             // let it clean up
        lda #$7f                // CIA 2 interrupts off, in case it left them on,
        sta $dd0d               // then the NMI back to the client
        lda $dd0d
        lda #0
        sta mod_nmi
        rts

// ---------------------------------------------------------------
// mod_act: after a reply has been handled. A new module is started
// (asking "Allow?" the first time), a running one hears about a 'D'
// block and then gets its redraw call.
// ---------------------------------------------------------------
mod_act:
        lda app_buf             // bits 1-2 of the 'A' flags: the server about
        and #6                  // modules (once: cleared here)
        beq ma_mod
        tax
        eor app_buf
        sta app_buf
        cpx #4
        beq ma_off
        bcc !+
        lda #0                  // 6: ask again (to turn them back on: only
        sta mod_allow           // the visitor's Y does that)
!:      lda mod_allow           // 2: ask, if not asked yet this visit
        bne ma_mod
        jsr mod_ask
        jmp ma_mod
ma_off: lda #2                  // 4: off for the rest of the visit
        sta mod_allow           // (the server may do that; a Y is needed again)
        jsr mod_kill
ma_mod:
        lda mod_state
        cmp #$40
        bne ma_run
        lda mod_allow
        bne !+
        jsr mod_ask
!:      lda mod_allow
        lsr                     // 1 = yes
        bcc mod_kill            // 2 = no: forget it
        lda #0
        sta d_addr+1            // its data is already in place
        jsr hk_init
        lda #$80
        sta mod_state
        rts
ma_run:
        bit mod_state
        bpl ma_done
        ldy d_addr+1            // a 'D' block came: X/Y = address, A = length
        beq !+
        ldx d_addr
        lda #0
        sta d_addr+1
        lda d_len
        jsr hk_data
!:      jmp hk_redraw
ma_done:
        rts

// mod_ask: "Allow?" full screen; the answer goes to the server too.
// The server can explain what the module does: lines after the 'A' flags
// byte (app_buf+1: zero-terminated lines, $FF at the end).
mod_ask:
        ldx #<ask_txt
        ldy #>ask_txt
        jsr text_screen
        lda app_buf+1
        beq !+
        ldx #<(app_buf+1)
        ldy #>(app_buf+1)
        jsr sh_line
!:      ldx #<allow_txt
        ldy #>allow_txt
        jsr sh_line
!:      jsr GETIN
        and #$7f                // shifted or not
        cmp #$4e                // N
        beq !+
        cmp #$59                // Y
        bne !-
        lda #1
        .byte $2c               // (bit abs: skips the lda #2)
!:      lda #2
        sta mod_allow
        ldx #<allow_str
        ldy #>allow_str
        jsr tx_str
        lda mod_allow
        lsr
        lda #$59                // "Y"
        bcs !+
        lda #$4e                // "N"
!:      jsr tx_byte
        lda #10
        jsr tx_byte
        jsr text_done
        // fall through

// redraw_page: frames, menu and text (the REDRAW service)
redraw_page:
        jsr draw_screen
        jsr draw_menu
        jmp draw_page

// redraw_all: redraw_page, then the module's own redraw
redraw_all:
        jsr redraw_page
        bit mod_state
        bpl ma_done
        jmp hk_redraw

// Services (see MOD_API)
api_nmi_on:                     // X/Y = the module's NMI handler
        stx nmi_mod+1           // (safe: not used until mod_nmi says so)
        sty nmi_mod+2
        lda #$80
        .byte $2c               // (bit abs: skips the lda #0)
api_nmi_off:
        lda #0
        sta mod_nmi
        rts

api_request:                    // X/Y = text: "MOD text", then the reply
        txa
        pha
        tya
        pha
        ldx #<mod_str
        ldy #>mod_str
        jsr tx_str
        pla
        tay
        pla
        tax
        jsr tx_str
        jmp send_lf_wait

// dividers: the text box's lines across (L_BDIV1, L_BDIV2), drawn after
// its text (dividers, from draw_page)
dividers:
        jsr textcol
        lda L_BDIV1
        jsr divider
        lda L_BDIV2
divider:
        beq dv_done             // 0: none
        clc
        adc L_BY
        sta row
        lda L_BX
        sta fx
        ldx L_BW
        dex
        stx lastcol
        lda L_BFRAME
        sta cur_color
        lda L_FRAMES+6          // the left end
        sta lch
        lda L_FRAMES+4          // horizontal
        sta mch
        lda L_FRAMES+7          // the right end
        sta rch
        jmp frame_row
dv_done:
        rts

// textcol: after draw_page (from dividers): a colour module that paints all
// the text's colours does so now (paging included)
textcol:
        lda MOD_TEXTCOL
        beq dv_done
        bit mod_state
        bpl dv_done
        lda MOD_COVERED
        bne dv_done
        jmp hk_redraw

ask_txt:
        .text "This site may run programs (modules)"
        .byte 0
        .text "on your C64."
        .byte 0, 0, $ff
allow_txt:
        .text "Allow modules for this visit? (Y/N)"
        .byte 0, $ff

// ---------------------------------------------------------------
// Module services at fixed addresses (modules/station_module.asm)
// ---------------------------------------------------------------
.errorif * > MOD_TEXTCOL, "The $3000 block has grown into the module services"
        .fill MOD_TEXTCOL - *, 0
        .byte 0                 // MOD_TEXTCOL: a colour module paints all the text's colours
        .word ACIA_BASE         // MOD_ACIA: where the modem is ($DF80, $DF00 or $DE00)
mod_covered_byte:
        .byte 0                 // MOD_COVERED
        .byte 3                 // MOD_API-1: services version (2: MOD_ACIA, 3: MOD_TEXTCOL)
        jmp acia_drain          // MOD_API+0  ACIA_DRAIN
        jmp api_nmi_on          // MOD_API+3  NMI_ON
        jmp api_nmi_off         // MOD_API+6  NMI_OFF
        jmp api_request         // MOD_API+9  REQUEST
        jmp sfx_play            // MOD_API+12 SFX
        jmp redraw_page         // MOD_API+15 REDRAW
}
reloc_src_end:
.errorif RELOC_START + (reloc_src_end - reloc_src) != $4000, "Second code block must end exactly at $3FFF (module services)"


// ---------------------------------------------------------------
// Variables ($C500, not saved in the program file)
// ---------------------------------------------------------------
* = $c500 "Variables" virtual
rx_head:    .byte 0
rx_tail:    .byte 0
saved_sp:   .byte 0
old_irq:    .word 0
msg_type:   .byte 0
want_type:  .byte 0
msg_len:    .byte 0     // low byte of the last message's length
online:     .byte 0     // 1 while the modem may be connected
addr_len:   .byte 0
addr_buf:   .fill ADDR_MAX + 1, 0
line_len:   .byte 0
im_end:     .byte 0     // input_mode: the field's right edge, as a line_buf index
plen:       .byte 0
got:        .byte 0
need_draw:  .byte 0
has_bg:     .byte 0     // 1 while bg_buf holds this page's background
app_keys:   .byte 0     // 1: the page's app wants key presses
inp_off:    .byte 0
inp_max:    .byte 0
poll_wanted: .byte 0    // an 'N' came in: send POLL when idle
menu_top:   .byte 0     // first menu item shown
got_game:   .byte 0     // a 'G' script came with this reply
ka_last:    .byte 0     // JIFFY_MID when the last PING went out
glide_on:   .byte 0     // sprites are gliding
glide_any:  .byte 0
snd_next:   .word 0     // where the next bank sound goes
gx:         .byte 0     // script step arguments
gy:         .byte 0
gw:         .byte 0
gh:         .byte 0
gc:         .byte 0
gi:         .byte 0
gn:         .byte 0
gmaskn:     .byte 0
gl_frames:  .fill 8, 0  // per sprite: glide frames left,
gdx_l:      .fill 8, 0  //   step per frame (8.8 fixed point, signed)
gdx_h:      .fill 8, 0
gdy_l:      .fill 8, 0
gdy_h:      .fill 8, 0
sxf:        .fill 8, 0  //   position: x fraction, x low, x high (0/1),
sx_lo:      .fill 8, 0
sx_hi:      .fill 8, 0
syf:        .fill 8, 0  //   y fraction, y
sy:         .fill 8, 0
mrows:      .byte 0     // menu rows
cnt_lo:     .byte 0
cnt_hi:     .byte 0
end_page:   .byte 0
m_load:     .word 0     // m_load..m_timer: the 9-byte music header, keep in order
m_init:     .word 0
m_play:     .word 0
m_song:     .byte 0
m_timer:    .word 0
music_on:   .byte 0
sfx_on:     .byte 0
sfx_pos:    .byte 0
box_iw:     .byte 0
box_ih:     .byte 0
menu_iw:    .byte 0
items:      .byte 0
sel:        .byte 0
top_line:   .byte 0
text_lines: .byte 0
cur_line:   .byte 0
row:        .byte 0
count:      .byte 0
idx:        .byte 0
cur_color:  .byte 0
revmask:    .byte 0
lastcol:    .byte 0
tmp:        .byte 0
lch:        .byte 0
mch:        .byte 0
rch:        .byte 0
fx:         .byte 0     // fx..fcolor must stay in this order (copied from the layout)
fy:         .byte 0
fw:         .byte 0
fh:         .byte 0
fstyle:     .byte 0
fcolor:     .byte 0
fc_tl:      .byte 0     // fc_tl..fc_vt must stay in this order
fc_tr:      .byte 0
fc_bl:      .byte 0
fc_br:      .byte 0
fc_hz:      .byte 0
fc_vt:      .byte 0
spr_save:   .byte 0     // sprites switched off for a full-screen text
mod_state:  .byte 0     // module: 0 none, $40 loaded (not started), $80 running
mod_allow:  .byte 0     // "Allow?" this visit: 0 not asked, 1 yes, 2 no
mod_nmi:    .byte 0     // bit 7: NMIs go to the module (NMI_ON service)
mod_first:  .byte 0, 0, 0  // pages the module owns: mod_first,x .. mod_end,x - 1
mod_end:    .byte 0, 0, 0  //   (x = 0: the module; 1-2: its parts, 'E')
d_addr:     .word 0     // last 'D' block (high byte 0: none)
d_len:      .byte 0
dbg_rx:     .byte 0     // DEBUG_RX: the border colour to keep showing (0: none)
rx_busy:    .byte 0     // acia_drain is taking a byte (see there)
help_n:     .byte 0     // the help page F1 asks for (HELP n)
                        // (mod_state..help_n are cleared by hw_init: keep them together)
.errorif * > $c600, "Variables have grown past $C5FF"
.errorif rx_head != $c500 || rx_buf != $c000, "Modules expect rx_head at $C500, rx_buf at $C000"
