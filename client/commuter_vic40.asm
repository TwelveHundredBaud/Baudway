// commuter_vic40.asm - Baudway Commuter for the VIC-20, 40 columns
// Modem: SwiftLink-style 6551 ACIA at $9800 (e.g. through a MasC=uerade
// cartridge converter), interrupt = NMI
// Needs at least 16K of expansion RAM ($2000-$5FFF).
// KickAssembler:  java -jar KickAss.jar commuter_vic40.asm
// Load and run:   LOAD "COMMUTER_VIC40",8   RUN
//
// The 40-column VIC-20 client: commuter_vic20.asm's code on a 40 x 24
// screen. The VIC chip can't show 40 columns of text, so the screen is a
// bitmap: 20 x 12 double-height (8 x 16) characters, each its own, 160 x 192
// pixels, with a 4 x 8 font drawn into it (font_vic40.asm). The client keeps
// the text in a copy of a 40 x 24 screen (the "shadow", in expansion RAM)
// and draws each character into the bitmap as it's written (plot). Colour
// comes per 8 x 16 block (two characters side by side, two rows): a
// character takes its block's colour; spaces leave it alone.
//
// HELLO VIC20 PAL V2 V40: the server sends it the C64's layouts (40
// columns, 24 rows, the VIC-20's colours), no backgrounds, pictures, music
// or sprites, and (for now) no modules.
//
// Keys: as commuter_vic20.asm.
//
// Memory map (VIC-20 with 16K or more of expansion at $2000)
//   $1000-$10EF  the VIC chip's screen: character codes 16-255, in order
//   $1100-$1FFF  those characters: the bitmap (240 x 16 bytes)
//   $1201-       where the program loads: it moves itself to $2000 first
//   $2000-$39FF  the client
//   $3A00-$3CFF  layout ('L')
//   $3D00-$3DFF  modem receive ring buffer
//   $3E00-$3E7F  input request ('I'); $3E80-$3EFF the line being typed
//   $3F00-$3FFF  app settings ('A')
//   $4000-$43FF  help text ('H')
//   $4400-$44FF  sound effect ('X')
//   $4500-$45FF  notification ('N': the badge)
//   $4600-$49BF  the shadow screen (40 x 24 screen codes)
//   $4A00-$4DBF  its colours
//   $4E00-$5FFF  page text ('T')
//   $9400-$94EF  colour RAM (one byte per 8 x 16 block)

.encoding "ascii"               // strings are plain ASCII (sent, or converted)

// The address shown on the "Connect to" screen at start, also chosen when
// building (a KickAssembler command-line variable, no file to edit):
//   java -jar KickAss.jar commuter_vic40.asm :server=bbs.example.com:6400
//   java -jar KickAss.jar commuter_vic40.asm :server=""          (an empty box)
// Without it: 127.0.0.1:6400.
//
// The modem's address, also chosen when building (default $9800, the I/O 2
// block, where a MasC=uerade with a SwiftLink puts it):
//   java -jar KickAss.jar commuter_vic40.asm -define ACIA_9C00     (I/O 3)
// Both work together:  ... -define ACIA_9C00 :server=bbs.example.com:6400
.var DEFAULT_SERVER = "127.0.0.1:6400"
.if (cmdLineVars.containsKey("server")) {
    .eval DEFAULT_SERVER = cmdLineVars.get("server")
}


.label CHROUT       = $ffd2
.label GETIN        = $ffe4
.label KEY_COUNT    = $c6       // characters in the keyboard buffer
.label KEY_BUF      = $0277     // the keyboard buffer
.label HIBASE       = $0288     // the screen's page (the KERNAL's)
.label JIFFY        = $a2       // KERNAL clock, +1 every 1/60 s
.label JIFFY_MID    = $a1       // +1 about every 4 seconds
.label IRQ_VEC      = $0314
.label NMI_VEC      = $0318
.label PAL_TEST     = $ede4     // KERNAL VIC init table: $0c on PAL, $05 on NTSC
.label VIC_COLORS   = $900f     // bits 4-7 background, 3 normal mode, 0-2 border
.label VIC_VOICES   = $900a     // bass, alto, soprano, noise ($900a-$900d)
.label VIC_VOLUME   = $900e     // bits 0-3 volume (4-7: the auxiliary colour)
.label VIA1_IFR     = $911d
.label VIA1_IER     = $911e

#if ACIA_9C00
.label ACIA_BASE    = $9c00     // -define ACIA_9C00: the I/O 3 block
#else
.label ACIA_BASE    = $9800     // the I/O 2 block (the default)
#endif
.label ACIA_DATA    = ACIA_BASE
.label ACIA_STATUS  = ACIA_BASE+1   // read = status, write = programmed reset
.label ACIA_CMD     = ACIA_BASE+2
.label ACIA_CTRL    = ACIA_BASE+3

.label RUN_ADDR     = $2000     // where the client runs (it moves itself there)
.label CODE_END     = $3a00
.label layout_buf   = $3a00     // 'L' payload, up to $3CFF
.label rx_buf       = $3d00     // 256-byte receive ring buffer (page aligned)
.label inp_buf      = $3e00     // 'I' payload
.label line_buf     = $3e80     // the line being typed (LINE_MAX + 1 bytes)
.label app_buf      = $3f00     // 'A' payload
.label help_buf     = $4000     // 'H' payload, up to $43FF
.label sfx_buf      = $4400     // 'X' payload, up to $44FF
.label badge_buf    = $4500     // 'N' payload: 1 = the end of a push; 2, colour,
                                // two screen codes = show the notice badge; 3 = hide it
.label SHADOW       = $4600     // the 40 x 24 screen the client writes (screen codes)
.label SHADOW_COL   = $4a00     // its colours (SHADOW + COL_ADD pages)
.label COL_ADD      = >(SHADOW_COL - SHADOW)
.label text_buf     = $4e00     // 'T' payload, up to $5FFF
.label VSCREEN      = $1000     // the VIC chip's screen: codes 16-255
.label BITMAP       = $1100     // character 16's pixels: the bitmap starts here
.label VCOLOUR      = $9400     // colour RAM, a byte per 8 x 16 block
.label BCOLS        = 20        // the bitmap's characters across, down
.label BROWS        = 12

.label ptr          = $fb       // zero-page source pointer
.label scr          = $fd       // zero-page screen pointer

.label KEY_F1       = $85
.label KEY_F2       = $89
.label KEY_F4       = $8a
.label KEY_DEL      = $14
.label KEY_BACK     = $5f       // <-
.label KEY_RETURN   = $0d
.label KEY_SPACE    = $20
.label KEY_DOWN     = $11
.label KEY_UP       = $91
.label KEY_RIGHT    = $1d
.label KEY_LEFT     = $9d
.label KEY_STOP     = $03

.label COLS         = 40        // the screen (in the bitmap)
.label ROWS         = 24
.label zg           = $50       // zero page for drawing: the glyph,
.label zb           = $52       // the bitmap
.label ADDR_MAX     = 40        // longest address that can be typed (two rows)
.label LINE_MAX     = 120       // longest line an app can ask for (the field scrolls)
.label INPUT_ROW    = 6         // "Connect to" screen rows
.label STATUS_ROW   = 10

.label MSG_LAYOUT   = $4c       // 'L'
.label MSG_TEXT     = $54       // 'T'
.label MSG_APP      = $41       // 'A'
.label MSG_INPUT    = $49       // 'I'
.label MSG_NOTIFY   = $4e       // 'N'
.label MSG_HELP     = $48       // 'H'
.label MSG_SFX      = $58       // 'X'
.label MSG_MODULE   = $43       // 'C'
.label MSG_MODDATA  = $44       // 'D'
.label MSG_MODPART  = $45       // 'E': another part of the module, in another area

.label MOD_AREAS    = 4         // low, main, blk3, blk5 (see area_first)

// Offsets into the layout payload (as in the C64 client)
.label L_BG         = layout_buf+0
.label L_BORDER     = layout_buf+1
.label L_BX         = layout_buf+2
.label L_BY         = layout_buf+3
.label L_BW         = layout_buf+4
.label L_BH         = layout_buf+5
.label L_BDIV1      = layout_buf+6
.label L_BFRAME     = layout_buf+7
.label L_BTEXT      = layout_buf+8
.label L_MX         = layout_buf+9
.label L_MY         = layout_buf+10
.label L_MW         = layout_buf+11
.label L_MH         = layout_buf+12
.label L_BDIV2      = layout_buf+13
.label L_MFRAME     = layout_buf+14
.label L_MTEXT      = layout_buf+15
.label L_MHI        = layout_buf+16
.label L_COUNT      = layout_buf+17
.label L_SEL        = layout_buf+18
.label L_FRAMES     = layout_buf+19
.label L_ITEMS      = layout_buf+35

// The input request ('I')
.label INP_X        = inp_buf + 0
.label INP_Y        = inp_buf + 1
.label INP_W        = inp_buf + 2
.label INP_MAX      = inp_buf + 3
.label INP_COLOR    = inp_buf + 4
.label INP_PX       = inp_buf + 5
.label INP_PY       = inp_buf + 6
.label INP_PLEN     = inp_buf + 7
.label INP_PROMPT   = inp_buf + 8

// ---------------------------------------------------------------
// A BASIC line: 10 SYS4621
// ---------------------------------------------------------------
* = $1201
        .word basic_end, 10
        .byte $9e
        .text "4621"
        .byte 0
basic_end:
        .word 0

start:                          // $120d = 4621: the client up to RUN_ADDR
        lda #<(load_at + (PAGES - 1) * 256)     // (backwards, a page at a time:
        sta ptr                                 // where it goes overlaps where
        lda #>(load_at + (PAGES - 1) * 256)     // it loaded)
        sta ptr+1
        lda #<(RUN_ADDR + (PAGES - 1) * 256)
        sta scr
        lda #>(RUN_ADDR + (PAGES - 1) * 256)
        sta scr+1
        ldx #PAGES
mv_page:
        ldy #$ff
!:      lda (ptr),y
        sta (scr),y
        dey
        cpy #$ff
        bne !-
        dec ptr+1
        dec scr+1
        dex
        bne mv_page
        jmp main_start
load_at:
.pseudopc RUN_ADDR {
run_start:

// Module services (no modules on the 40-column client yet: kept for later)
mod_acia:     .word ACIA_BASE   // MOD_ACIA: where the modem is
mod_covered:  .byte 0           // MOD_COVERED: help or "Allow?" is up
mod_version:  .byte 1           // MOD_VERSION
mod_api:                        // MOD_API
        jmp acia_drain          // +0  ACIA_DRAIN
        jmp api_nmi_on          // +3  NMI_ON
        jmp api_nmi_off         // +6  NMI_OFF
        jmp api_request         // +9  REQUEST
        jmp api_sfx             // +12 SFX
        jmp redraw_all          // +15 REDRAW

main_start:
        lda #$0e                // lower/upper case characters
        jsr CHROUT
        lda #$08                // and keep them (no SHIFT+C= switching)
        jsr CHROUT
        tsx
        stx saved_sp
        jsr screen40            // the bitmap screen
        jsr make_rows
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
        jsr find_ram            // which module areas this VIC-20 has
        jsr hw_init
        jmp connect_screen

// find_ram: area_ok for the module areas whose RAM is fitted (main is
// always there: the client needs 16K)
find_ram:
        ldx #MOD_AREAS-1
!:      lda area_first,x
        sta ptr+1
        lda #0
        sta ptr
        tay
        lda (ptr),y             // (put back afterwards)
        pha
        lda #$55
        sta (ptr),y
        lda (ptr),y
        cmp #$55
        bne fr_no
        lda #$aa
        sta (ptr),y
        lda (ptr),y
        cmp #$aa
        bne fr_no
        lda #1
        .byte $2c
fr_no:  lda #0
        sta area_ok,x
        pla
        sta (ptr),y
        dex
        bpl !-
        rts

// make_rows: row_lo/row_hi for the shadow screen (its colours COL_ADD
// pages on)
make_rows:
        lda #COL_ADD
        sta col_add             // shadow page + col_add = its colours' page
        lda #<SHADOW
        sta scr
        lda #>SHADOW
        sta scr+1
        ldx #0
!:      lda scr
        sta row_lo,x
        lda scr+1
        sta row_hi,x
        lda scr
        clc
        adc #COLS
        sta scr
        bcc !+
        inc scr+1
!:      inx
        cpx #ROWS
        bne !--
        rts

// ---------------------------------------------------------------
// Online mode
// ---------------------------------------------------------------
enter_station:
        jsr rx_flush            // drop the rest of the modem's CONNECT line
        lda #0
        sta sel
        sta menu_top
        ldx #<hello_str         // HELLO VIC20 PAL / NTSC
        ldy #>hello_str
        jsr tx_str
        ldx #<ntsc_str
        ldy #>ntsc_str
        lda PAL_TEST
        cmp #$0c
        bne !+
        ldx #<pal_str
        ldy #>pal_str
!:      jsr tx_str
        ldx #0                  // the module areas it has: " LOW BLK3 BLK5"
hs_area:
        lda area_ok,x           // (main is always there: not said)
        beq hs_next
        cpx #1
        beq hs_next
        lda #$20
        jsr tx_byte
        txa
        asl
        asl
        tay                     // its name: 4 letters at area_names + 4x
!:      lda area_names,y
        beq hs_next
        jsr tx_byte
        iny
        tya
        and #3
        bne !-
hs_next:
        inx
        cpx #MOD_AREAS
        bne hs_area
        lda #10
        jsr tx_byte
        lda #MSG_LAYOUT
        jsr handle_msgs
        jsr fetch_text

ui_loop:
        jsr check_push          // notifications from the server
        jsr GETIN
        beq ui_loop
        cmp #KEY_F1
        bne !+
        lda #1                  // (modules: the page is covered)
        sta mod_covered
        jsr fetch_help          // help, then redraw everything
        lda #0
        sta mod_covered
        jsr redraw_all
        jsr mod_redraw
        jmp ui_loop
!:      cmp #KEY_F2
        bne !+
        jmp connect_screen      // hangs up first
!:      jsr mod_key             // a module gets the other keys first
        bcs ui_loop
        cmp #KEY_F4
        bne !+
        ldx #<notices_str       // the notices panel (the server brings
        ldy #>notices_str       // you back where you were)
        jsr send_line
        jmp ui_loop
!:      ldx L_MW                // menu hidden (full-screen page)?
        bne ui_menu
        cmp #KEY_BACK           // <- brings the menu back
        bne !+
        ldx #<menu_str
        ldy #>menu_str
        jsr send_line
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
!:      ldx app_keys            // anything else goes to the page's app
        beq !+
ui_app:
        jsr send_key
!:      jmp ui_loop

menu_down:
        ldx sel
        inx
        cpx items
        bcs !+
        stx sel
        jmp draw_menu
!:      rts

menu_up:
        ldx sel
        beq !+
        dex
        stx sel
        jmp draw_menu
!:      rts

page_next:
        lda top_line
        clc
        adc box_ih
        bcs !+
        cmp text_lines
        bcs !+
        sta top_line
        jmp draw_page
!:      rts

page_prev:
        lda top_line
        beq !++
        sec
        sbc box_ih
        bcs !+
        lda #0
!:      sta top_line
        jmp draw_page
!:      rts

// ---------------------------------------------------------------
// Talking to the server
// ---------------------------------------------------------------
// fetch_text: "GET <sel>", then the reply
fetch_text:
        ldx #<get_str
        ldy #>get_str
        jsr tx_str
        lda sel
        jsr tx_dec
        jmp send_lf_wait

// send_key: A = PETSCII key for the page's app: "KEY n", then the reply
send_key:
        pha
        ldx #<key_str
        ldy #>key_str
        jsr tx_str
        pla
        jsr tx_dec
        jmp send_lf_wait

// send_line: X/Y = a command ("MENU", "NOTICES"): send it, then the reply
send_line:
        jsr tx_str
        // fall through
send_lf_wait:
        lda #10
        jsr tx_byte
        lda #MSG_TEXT
        // fall through

// ---------------------------------------------------------------
// handle_msgs: receive messages until one of type A arrives, then act
// on them (nothing slow happens while a reply is still arriving)
// ---------------------------------------------------------------
handle_msgs:
        sta want_type
        lda #0
        sta got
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
        bne hm_types
        ldx msg_len             // (with a payload: a push's end, maybe the badge)
        bne !+
        ldx #1
        stx poll_wanted
        bne hm_types
!:      jsr badge_msg
        lda msg_type
hm_types:
        ldx #3                  // remember which types arrived (bit per type)
!:      cmp got_types,x
        beq !+
        dex
        bpl !-
        bmi hm_check
!:      lda got
        ora got_bits,x
        sta got
hm_check:
        lda msg_type
        cmp want_type
        beq hm_act
        cmp #MSG_TEXT           // waiting for a notification: a reply that
        bne hm_loop             // came instead also ends with its text
        lda want_type
        cmp #MSG_NOTIFY
        bne hm_loop
hm_act:
        lsr got                 // bit 0: layout
        bcc !+
        jsr setup_layout
        jsr draw_screen
        jsr draw_menu
!:      lsr got                 // bit 1: a sound effect
        bcc !+
        lda #0
        sta sfx_pos
        lda #1
        sta sfx_on
!:      lsr got                 // bit 2: text
        bcc !+
        lda text_buf            // its first byte: the line count
        sta text_lines
        lda #0
        sta top_line
        jsr draw_page
!:      jsr mod_act             // a module: start it ("Allow?"), data, redraw
        jsr badge_refresh       // (the badge on top again, if it's up)
        lsr got                 // bit 3: input request (types, then waits again)
        bcc !+
        jmp input_mode
!:      rts

// setup_layout: inner sizes, menu items, the item to highlight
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
        lda L_COUNT
        sta items
        lda #0                  // a new menu: shown from its top (draw_menu
        sta menu_top            // scrolls to the highlight; "< Back" stays in view)
        lda L_SEL
        cmp items
        bcc !+
        lda #0
!:      sta sel
        rts

// ---------------------------------------------------------------
// recv_msg: type, 16-bit length, payload into that type's buffer (types
// the VIC-20 has no use for are read and dropped). F2 gives up (rx_wait).
// ---------------------------------------------------------------
recv_msg:
        jsr rx_wait
        sta msg_type
        jsr rx_wait
        sta cnt_lo
        sta msg_len
        jsr rx_wait
        sta cnt_hi
        lda msg_type
        cmp #MSG_SFX            // a new effect: stop the old one first
        bne !+
        jsr sound_off
        lda msg_type
!:      cmp #MSG_MODULE         // module code, parts and data: the loader
        beq rm_mod              // decides where they go
        cmp #MSG_MODDATA
        beq rm_mod
        cmp #MSG_MODPART
        bne !+
rm_mod: jsr mod_recv
        jmp rm_loop
!:      ldx #6
!:      cmp type_tab,x
        beq rm_found
        dex
        bpl !-
        lda #0                  // not for us: drop everything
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
rm_loop:
        lda cnt_lo
        ora cnt_hi
        beq rm_done
        jsr rx_wait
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
        bne !+
        dec cnt_hi
!:      dec cnt_lo
        jmp rm_loop
rm_done:
        rts

// check_push: while idle. A notification that came in: POLL and the
// update. Carry set = the page was redrawn. Text from the modem instead
// ("NO CARRIER") means the call ended. Also the keep-alive PING.
check_push:
        lda JIFFY_MID           // PING about every 2 minutes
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
        jsr send_lf_wait
        sec
        rts

// ---------------------------------------------------------------
// Drawing
// ---------------------------------------------------------------
draw_screen:
        lda L_BG                // VIC: background in bits 4-7, normal
        asl                     // (not inverted) in bit 3, border in 0-2
        asl
        asl
        asl
        ora #$08
        sta tmp
        lda L_BORDER
        and #$07
        ora tmp
        sta VIC_COLORS
        jsr clear_screen
        ldx #5                  // x, y, w, h, (divider), frame colour
!:      lda L_BX,x
        sta fx,x
        dex
        bpl !-
        ldx #0                  // the box's frame characters
        jsr draw_frame
        ldx L_MW                // width 0: no menu on this page
        bne !+
        rts
!:      ldx #5
!:      lda L_MX,x
        sta fx,x
        dex
        bpl !-
        ldx #8                  // the menu's frame characters
        jmp draw_frame

clear_screen:                   // the shadow (spaces, white), the bitmap,
        ldy #0                  // the colours
        sty badge_shown         // (the badge's corner is gone too)
!:      lda #$20
        sta SHADOW,y
        sta SHADOW+$100,y
        sta SHADOW+$200,y
        sta SHADOW+$2c0,y       // (to $49BF: 960 cells)
        lda #1
        sta SHADOW_COL,y
        sta SHADOW_COL+$100,y
        sta SHADOW_COL+$200,y
        sta SHADOW_COL+$2c0,y
        iny
        bne !-
        lda #0                  // the bitmap: 15 pages, $1100-$1FFF
!:
        sta BITMAP+$000,y
        sta BITMAP+$100,y
        sta BITMAP+$200,y
        sta BITMAP+$300,y
        sta BITMAP+$400,y
        sta BITMAP+$500,y
        sta BITMAP+$600,y
        sta BITMAP+$700,y
        sta BITMAP+$800,y
        sta BITMAP+$900,y
        sta BITMAP+$a00,y
        sta BITMAP+$b00,y
        sta BITMAP+$c00,y
        sta BITMAP+$d00,y
        sta BITMAP+$e00,y
        iny
        bne !-
        ldy #BCOLS*BROWS-1
        lda #1
!:      sta VCOLOUR,y
        dey
        cpy #$ff
        bne !-
        rts

// draw_frame: a frame at fx, fy, fw x fh in fcolor; characters from
// L_FRAMES+X (0: the box's, 8: the menu's). The inside is cleared.
draw_frame:
        ldy #0
!:      lda L_FRAMES,x
        sta fc_tl,y
        inx
        iny
        cpy #6
        bne !-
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
!:      inc row
        jsr frame_row
        dec count
        bne !-
df_bottom:
        inc row
        lda fc_bl
        sta lch
        lda fc_hz
        sta mch
        lda fc_br
        sta rch
        // fall through
// frame_row: lch, mch up to lastcol-1, then rch, on screen row 'row'
frame_row:
        ldx row
        lda fx
        jsr set_pos
        ldy #0
        lda lch
        jsr plot
        iny
!:      cpy lastcol
        beq !+
        lda mch
        jsr plot
        iny
        bne !-
!:      lda rch
        jmp plot

// draw_page: box_ih lines from top_line, blanks past the end, then the
// lines across the box and "more"
draw_page:
        lda #<(text_buf+1)
        sta ptr
        lda #>(text_buf+1)
        sta ptr+1
        ldx top_line            // ptr += top_line * box_iw
        beq dp_start
!:      lda ptr
        clc
        adc box_iw
        sta ptr
        bcc dp_nc
        inc ptr+1
dp_nc:  dex
        bne !-
dp_start:
        lda L_BTEXT
        sta cur_color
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
!:      cpy box_iw
        beq dp_advance
        lda (ptr),y
        jsr plot
        iny
        bne !-
dp_advance:
        lda ptr
        clc
        adc box_iw
        sta ptr
        bcc dp_next
        inc ptr+1
        bne dp_next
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
        jsr dividers
        // fall through
// draw_more: "more" in the bottom frame when more text follows
draw_more:
        lda L_BW
        cmp #7
        bcc mo_exit
        lda L_BFRAME
        sta cur_color
        lda L_BY
        clc
        adc L_BH
        tax
        dex                     // the bottom frame row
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
!:      lda more_txt,y
        jsr plot
        dey
        bpl !-
mo_exit:
        rts
mo_none:
        lda L_FRAMES+4          // the frame's own horizontal character
        sta tmp
        ldy #3
!:      lda tmp
        jsr plot
        dey
        bpl !-
        rts

// dividers: the text box's lines across (L_BDIV1, L_BDIV2)
dividers:
        lda L_BDIV1
        jsr divider
        lda L_BDIV2
divider:
        beq !+                  // 0: none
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
        lda L_FRAMES+6
        sta lch
        lda L_FRAMES+4
        sta mch
        lda L_FRAMES+7
        sta rch
        jmp frame_row
!:      rts

// draw_menu: the visible menu items, the selected one reversed; it
// scrolls to keep the selection in view (marks in the frame)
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
        beq dm_fix
        cmp sel
        beq dm_fix
        bcs dm_ok
dm_fix:
        lda sel
        sec
        sbc mrows
        clc
        adc #1
        sta menu_top
dm_ok:
        lda #<L_ITEMS           // ptr = the first visible item
        sta ptr
        lda #>L_ITEMS
        sta ptr+1
        ldx menu_top
        beq dm_start
!:      lda ptr
        clc
        adc menu_iw
        sta ptr
        bcc dm_nc
        inc ptr+1
dm_nc:  dex
        bne !-
dm_start:
        ldx L_MY
        inx
        stx row
        lda menu_top
        sta idx
        lda mrows
        sta count
dm_item:
        lda L_MTEXT
        ldy #$00
        ldx idx
        cpx sel
        bne !+
        lda L_MHI
        ldy #$80                // reverse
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
        bcs dm_blank
!:      cpy menu_iw
        beq dm_next
        lda (ptr),y
        ora revmask
        jsr plot
        iny
        bne !-
dm_next:
        lda ptr
        clc
        adc menu_iw
        sta ptr
        bcc dm_after
        inc ptr+1
        bne dm_after
dm_blank:
        cpy menu_iw
        beq dm_after
        lda #$20
        jsr plot
        iny
        bne dm_blank
dm_after:
        inc row
        inc idx
        dec count
        bne dm_item
        lda L_MFRAME            // scroll marks in the frame
        sta cur_color
        lda L_FRAMES+12
        sta tmp
        ldx L_MY                // top edge
        jsr dm_markpos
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
        jsr dm_markpos
        lda menu_top
        clc
        adc mrows
        bcs !+
        cmp items
        bcs !+
        lda #$16                // "v"
        jmp plot
!:      lda tmp
        jmp plot
dm_markpos:                     // X = row -> scr at the second-last column, Y = 0
        lda L_MX
        clc
        adc L_MW
        sec
        sbc #2
        jsr set_pos
        ldy #0
        rts

redraw_all:
        jsr draw_screen
        jsr draw_menu
        jsr draw_page
        jmp badge_refresh

// ---------------------------------------------------------------
// The notice badge (the VIC-20 has no sprites): two characters in the
// top-left corner, a letter and the count, in the notice's colour. What
// was under them is saved (once per clear screen) and put back on hide.
// ---------------------------------------------------------------
badge_msg:                      // an 'N' with a payload arrived
        lda badge_buf
        cmp #3
        beq badge_hide
        cmp #2
        bne bm_rts
        ldx #2
!:      lda badge_buf+1,x       // colour, letter, count
        sta badge_col,x
        dex
        bpl !-
        lda #1
        sta badge_on
        // fall through
badge_refresh:                  // draw it (if it's up)
        lda badge_on
        beq bm_rts
        lda cur_color
        pha
        ldy #1
        lda badge_shown
        bne bm_draw
!:      jsr bm_ptr              // save what's under it, the first time
        lda (scr),y
        sta badge_save,y
        jsr bm_col
        lda (scr),y
        sta badge_save+2,y
        dey
        bpl !-
        inc badge_shown
bm_draw:
        jsr bm_ptr
        lda badge_col
        sta cur_color
        ldy #0
        lda badge_chr
        jsr plot
        iny
        lda badge_chr+1
        jsr plot
        pla
        sta cur_color
bm_rts: rts

badge_hide:
        lda badge_shown
        beq !++
        lda cur_color
        pha
        ldy #1
!:      jsr bm_ptr              // what was there comes back
        lda badge_save+2,y
        sta cur_color
        lda badge_save,y
        jsr plot
        dey
        bpl !-
        pla
        sta cur_color
!:      lda #0
        sta badge_on
        sta badge_shown
        rts

bm_ptr:                         // scr = the top-left corner
        lda row_lo
        sta scr
        lda row_hi
        sta scr+1
        rts
bm_col:                         // scr -> the colour RAM under it
        lda scr+1
        clc
        adc col_add
        sta scr+1
        rts

// set_pos: X = row, A = column -> scr points at that screen cell
set_pos:
        clc
        adc row_lo,x
        sta scr
        lda row_hi,x
        adc #0
        sta scr+1
        rts

// plot: A = screen code at (scr),Y in cur_color: into the shadow screen,
// then drawn in the bitmap. Keeps X and Y.
plot:
        sta pl_code
        cmp (scr),y             // already there: nothing to draw (a space over
        bne pl_draw             // a space: its colour can't show either)
        cmp #$20
        beq pl_same2            // (a space over a space: its colour never shows)
        lda scr+1               // the same character: and the same colour?
        pha
        clc
        adc col_add
        sta scr+1
        lda (scr),y
        cmp cur_color
        beq pl_same
        pla
        sta scr+1
        lda pl_code
        jmp pl_draw
pl_same:
        pla
        sta scr+1
        lda pl_code
        rts
pl_same2:
        rts
pl_draw:
        pha
        lda (scr),y             // (what was there: see blk_colour)
        sta pl_old
        pla
        sta (scr),y
        stx pl_x
        sty pl_y
        lda scr+1
        pha
        clc
        adc col_add             // shadow page -> its colours' page
        sta scr+1
        lda cur_color
        sta (scr),y
        pla
        sta scr+1
        tya                     // the cell: (scr + Y - SHADOW) = row * 40 + column
        clc
        adc scr
        sta pl_off
        lda scr+1
        adc #0
        sec
        sbc #>SHADOW
        sta pl_off+1
        lda pl_off              // /8 (0-119), then /5 by a table: the row
        lsr pl_off+1
        ror
        lsr pl_off+1
        ror
        lsr pl_off+1
        ror
        tax
        lda div5,x
        sta pl_row
        tax
        lda pl_off              // the column: what's left (under 40)
        sec
        sbc mul40,x
        sta pl_col
        jsr draw_cell
        ldx pl_x
        ldy pl_y
        rts

// draw_cell: pl_code at pl_row, pl_col in the bitmap, in cur_color
draw_cell:
        lda pl_row              // the 8 x 16 character: (row/2) * 20 + col/2
        lsr
        tax
        lda pl_col
        lsr
        tay
        sty pl_bx
        clc                     // its colour RAM byte
        adc brow20,x
        sta pl_ci
        lda bm_lo,x             // its pixels: BITMAP + that * 16, + 8 for
        sta zb                  // an odd row
        lda bm_hi,x
        sta zb+1
        tya
        asl
        asl
        asl
        asl
        bcc !+
        inc zb+1
        clc
!:      adc zb
        sta zb
        bcc !+
        inc zb+1
!:      lda pl_row
        and #1
        beq !+
        lda zb
        clc
        adc #8
        sta zb
        bcc !+
        inc zb+1
!:      lda pl_code             // the glyph: font + (code AND 127) * 8
        and #$7f
        sta zg
        lda #0
        asl zg
        rol
        asl zg
        rol
        asl zg
        rol
        clc
        adc #>font40
        sta zg+1
        lda zg
        clc
        adc #<font40
        sta zg
        bcc !+
        inc zg+1
!:      ldx #$f0                // the left or right half of the byte
        lda pl_col
        and #1
        beq !+
        ldx #$0f
!:      stx pl_mask
        txa
        eor #$ff
        sta pl_keep
        lda #0                  // reversed (codes 128-255): inverted
        bit pl_code
        bpl !+
        lda #$ff
!:      sta pl_inv
        ldy #7
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #6
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #5
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #4
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #3
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #2
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #1
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        ldy #0
        lda (zg),y
        eor pl_inv
        and pl_mask
        sta pl_t
        lda (zb),y
        and pl_keep
        ora pl_t
        sta (zb),y
        // fall through: the block's colour

// blk_colour: the colour of pl_row, pl_col's 8 x 16 block, from its four
// characters in the shadow: a reversed character (the menu's highlighted
// entry) first, then other characters, then reversed spaces (a solid frame,
// the rest of a highlight bar), then spaces; between equals, the one just
// drawn
blk_colour:
        lda pl_old              // no change can come of it: the new character
        jsr rank                // ranks as high as the old, and its colour is
        stx pl_t                // the block's already
        lda pl_code
        jsr rank
        cpx pl_t
        bcc bk_all
        ldx pl_ci
        lda VCOLOUR,x
        eor cur_color
        and #7
        bne bk_all
        rts
bk_all: lda pl_row
        and #$fe
        tax
        lda row_lo,x            // zg: the block's top row in the shadow
        sta zg
        lda row_hi,x
        sta zg+1
        lda #0
        sta pl_best
        lda pl_row              // the cell just drawn: offset (row AND 1) * 40 + col
        and #1
        beq !+
        lda #40
!:      clc
        adc pl_col
        tay
        jsr bc_try
        lda pl_col              // then all four
        and #$fe
        tay
        jsr bc_try
        iny
        jsr bc_try
        tya
        clc
        adc #39
        tay
        jsr bc_try
        iny
        jsr bc_try
        ldx pl_ci
        lda pl_bcol
        and #7
        sta VCOLOUR,x
        rts

bc_try:                         // Y = a cell: its colour if it ranks higher
        lda (zg),y
        jsr rank
        cpx pl_best
        bcc bc_rts
        beq bc_rts
        stx pl_best
        lda zg+1
        pha
        clc
        adc #COL_ADD
        sta zg+1
        lda (zg),y
        sta pl_bcol
        pla
        sta zg+1
bc_rts: rts

// rank: X = how much a screen code A counts for its block's colour: a
// space 1, a reversed space (a solid area) 2, a character 3, a reversed
// one (a highlight) 4. Keeps Y.
rank:
        sta pl_t2
        and #$7f
        ldx #1
        cmp #$20
        beq !+
        cmp #$60
        beq !+
        ldx #3
!:      bit pl_t2
        bpl !+
        inx
!:      rts

// screen40: the VIC chip on the bitmap: 20 x 12 characters of 8 x 16 at
// $1000 (screen) and $1000 (characters: codes 16-255 from $1100), the
// picture moved to stay centred (2 columns fewer, 8 lines more)
screen40:
        ldx #0
!:      txa
        clc
        adc #16
        sta VSCREEN,x
        inx
        cpx #BCOLS*BROWS
        bne !-
        jsr clear_screen
        lda $9000               // 16 pixels narrower: 8 to the right
        clc
        adc #2
        sta $9000
        lda $9001               // 8 lines taller: 4 up
        sec
        sbc #2
        sta $9001
        lda #BCOLS              // (bit 7 = 0: the screen at $1000)
        sta $9002
        lda #BROWS*2+1          // rows, 8 x 16 characters
        sta $9003
        lda #$cc                // the screen at $1000, the characters at $1000
        sta $9005
        rts

// ---------------------------------------------------------------
// Typing: an 'I' message asked for a line. RETURN sends "LINE text",
// RUN/STOP sends "CANCEL"; then the reply as for a page.
// ---------------------------------------------------------------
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
        cmp #KEY_STOP
        beq im_cancel
        cmp #KEY_F2
        bne !+
        jmp connect_screen
!:      cmp #KEY_DEL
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
        jmp send_line

// im_prompt: from INP_PY down, a row of up to the field's width each (a
// long prompt comes word-wrapped onto several rows, padded with spaces)
im_prompt:
        lda INP_COLOR
        and #$07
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

// im_field: the typed text, a block cursor, then spaces to the field width;
// a line longer than the field scrolls (its end stays in view)
im_field:
        ldx INP_Y
        lda INP_X
        jsr set_pos
        lda line_len            // the first character shown: len + 1 - width, or 0
        clc
        adc #1
        sec
        sbc INP_W
        bcs !+
        lda #0
!:      sta tmp
        lda scr                 // Y indexes line_buf and the screen: move the
        sec                     // row start left by the characters scrolled out
        sbc tmp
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
        lda #$2a                // "*" for hidden typing
        bit INP_MAX
        bmi im_star
        lda line_buf,y
        jsr ascii_to_screen
im_star:
        jsr plot
        iny
        bne !-
!:      lda #$a0                // the cursor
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
// Help (F1): the server's help.txt, wrapped to 20 columns for us;
// F1 again asks for its next screen
// ---------------------------------------------------------------
fetch_help:                     // "HELP 0", then HELP 1, 2... for F1 again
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
        lda #0                  // full screen until a key is pressed
        sta row
        jsr clear_screen        // (uses Y: so the address comes after it)
        ldx #<help_buf
        ldy #>help_buf
        jsr print_lines
sh_wait:
        jsr GETIN
        beq sh_wait
        cmp #KEY_F1
        bne !+
        inc help_n
        bne fh_next             // (always)
!:      rts

// print_lines: X/Y = zero-terminated ASCII lines, $FF at the end, printed
// from row "row" in white (stops at the bottom of the screen)
print_lines:
        stx ptr
        sty ptr+1
        lda #1
        sta cur_color
sh_line:
        ldy #0
        lda (ptr),y
        cmp #$ff
        beq pls_done
        lda row
        cmp #ROWS
        bcs pls_done
        ldx ptr
        ldy ptr+1
        jsr print_line
        inc row
        lda ptr                 // the next line: ptr + length + 1
        sec
        adc plen
        sta ptr
        bcc sh_line
        inc ptr+1
        bne sh_line
pls_done:
        rts

// print_line: A = row, X/Y = zero-terminated ASCII, printed from column 1
// in cur_color (up to 21 characters), the rest of the row cleared. Leaves
// ptr at the string and its length in plen.
print_line:
        stx ptr
        sty ptr+1
        tax
        lda #1
        jsr set_pos
        ldy #0
!:      lda (ptr),y
        beq !+
        cpy #COLS-1
        bcs !+
        jsr ascii_to_screen
        jsr plot
        iny
        bne !-
!:      ldx #0                  // (the length, even if it didn't all fit)
!:      lda (ptr),y
        beq !+
        iny
        bne !-
!:      sty plen
        cpy #COLS-1
        bcs pl_done
!:      lda #$20
        jsr plot
        iny
        cpy #COLS-1
        bcc !-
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

// petscii_to_ascii: $41-$5A -> $61-$7A, $C1-$DA -> $41-$5A
petscii_to_ascii:
        cmp #$41
        bcc !++
        cmp #$5b
        bcc !+
        cmp #$c1
        bcc !++
        cmp #$db
        bcs !++
        and #$7f
        rts
!:      ora #$20
!:      rts

// ---------------------------------------------------------------
// The "Connect to" screen. Every disconnect and abort lands here, so
// reset the stack and hang up first.
// ---------------------------------------------------------------
connect_screen:
        ldx saved_sp
        txs
        jsr sound_off
        jsr mod_kill            // a module ends with the visit
        lda #0
        sta mod_allow           // the next visit asks "Allow?" again
        sta app_buf+1           // (and has no explanation from this one)
        sta badge_on            // (nor its notice badge)
        sta app_keys
        sta poll_wanted
        sta KEY_COUNT           // (an F2 that was still waiting)
        lda online
        beq cs_draw
        ldx #<quit_str          // the server closes the line; the modem says
        ldy #>quit_str          // NO CARRIER (QUIT also cancels a dial)
        jsr tx_str
        lda #0
        sta online
        lda #60                 // give it a second, then forget the replies
        jsr wait_jiffies
        jsr rx_flush
cs_draw:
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
        cmp #$20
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
        sta addr_buf,x
        lda #1
        sta cur_color
        lda #STATUS_ROW
        ldx #<dialing_txt
        ldy #>dialing_txt
        jsr print_line
        ldx #<wake_str          // ATH first: the modem is on-hook, and after a
        ldy #>wake_str          // failed call it can drop the first characters
        jsr tx_str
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
        jsr rx_wait             // F2 cancels
        cmp #13
        beq cd_eol
        cmp #10
        beq cd_eol
        cmp #$61                // letters to upper case
        bcc !+
        cmp #$7b
        bcs !+
        and #$df
!:      ldx line_len
        cpx #COLS-2
        bcs cd_char
        sta line_buf,x
        inc line_len
        jmp cd_char
cd_eol:
        ldx line_len
        cpx #4                  // blank and very short lines: ignored
        bcc cd_line
        lda #0
        sta line_buf,x
        lda #STATUS_ROW         // show what the modem said
        ldx #<line_buf
        ldy #>line_buf
        jsr print_line
        lda #0                  // the first 4 characters against the replies
        sta tmp
cd_entry:
        ldy tmp
        ldx #0
!:      lda line_buf,x
        cmp modem_replies,y
        bne cd_next
        iny
        inx
        cpx #4
        bne !-
        lda tmp                 // entry 0 is CONNECT, the rest are failures
        beq cd_ok
        lda #0
        sta online
        jmp cs_key              // the reply stays on screen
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

wait_jiffies:                   // A interrupts (1/60 s each)
        clc
        adc JIFFY
!:      cmp JIFFY
        bne !-
        rts

draw_connect:
        lda #$6e                // blue background, normal, blue border
        sta VIC_COLORS
        jsr clear_screen
        lda #7
        sta cur_color
        lda #1
        ldx #<title_txt
        ldy #>title_txt
        jsr print_line
        lda #1
        sta cur_color
        lda #3
        ldx #<prompt_txt
        ldy #>prompt_txt
        jsr print_line
        lda #4
        ldx #<prompt2_txt
        ldy #>prompt2_txt
        jsr print_line
        lda #3
        sta cur_color
        lda #ROWS-2
        ldx #<keys_txt
        ldy #>keys_txt
        jsr print_line
        lda #ROWS-1
        ldx #<keys2_txt
        ldy #>keys2_txt
        jsr print_line
        // fall through
// draw_input: the address being typed (two rows from column 0), a block cursor
draw_input:
        lda #1
        sta cur_color
        ldx #INPUT_ROW
        lda #0
        jsr set_pos
        ldy #0
!:      cpy addr_len
        beq !+
        lda addr_buf,y
        jsr ascii_to_screen
        jsr plot
        iny
        bne !-
!:      lda #$a0
        jsr plot
        iny
!:      cpy #COLS*2
        bcs !+
        lda #$20
        jsr plot
        iny
        bne !-
!:      rts

// ---------------------------------------------------------------
// The modem: a 6551 ACIA (SwiftLink) at $9800 on the NMI
// ---------------------------------------------------------------
hw_init:
        sei
        lda #0
        sta rx_head
        sta rx_tail
        lda #$7f                // VIA 1's interrupts off: RESTORE (and the
        sta VIA1_IER            // KERNAL's RS-232) mustn't hold the NMI line
        sta VIA1_IFR
        lda IRQ_VEC             // the sound player in front of the KERNAL's IRQ
        sta old_irq
        lda IRQ_VEC+1
        sta old_irq+1
        lda #<irq_hook
        sta IRQ_VEC
        lda #>irq_hook
        sta IRQ_VEC+1
        lda #<nmi_handler
        sta NMI_VEC
        lda #>nmi_handler
        sta NMI_VEC+1
        sta ACIA_STATUS         // programmed reset (the value is ignored)
        lda #$1f                // 8N1, internal baud generator, 38400 (SwiftLink timing)
        sta ACIA_CTRL
        lda #$09                // DTR on, receive IRQ on, transmit IRQ off
        sta ACIA_CMD
        lda ACIA_STATUS         // clear anything pending
        lda ACIA_DATA
        cli
        rts

// irq_hook: one frame of the sound effect per interrupt (60 a second):
// n, then n x (register 0-4 = $900a-$900e, value); $ff ends it
irq_hook:
        bit mod_state           // a running module: its frame code
        bpl !+
        jsr hk_frame
!:      lda sfx_on
        beq ih_done
        ldy sfx_pos
        lda sfx_buf,y           // register writes this frame
        iny
        cmp #$ff
        beq ih_end
        tax
        beq ih_save
ih_write:
        lda sfx_buf,y           // register 0-4
        iny
        cmp #4
        beq ih_vol
        clc
        adc #<VIC_VOICES
        sta ih_reg+1
        lda sfx_buf,y
        iny
ih_reg: sta VIC_VOICES          // (patched: low byte = $0a + register)
        jmp ih_next
ih_vol: lda VIC_VOLUME          // the volume: keep the auxiliary colour
        and #$f0
        ora sfx_buf,y
        iny
        sta VIC_VOLUME
ih_next:
        dex
        bne ih_write
ih_save:
        sty sfx_pos
ih_done:
        jmp (old_irq)
ih_end:
        jsr sound_off
        jmp (old_irq)

// sound_off: the effect stops, the voices go quiet
sound_off:
        lda #0
        sta sfx_on
        sta VIC_VOICES
        sta VIC_VOICES+1
        sta VIC_VOICES+2
        sta VIC_VOICES+3
        rts

// nmi_handler: one status read, one byte per NMI (see the C64 client for
// why: a second status read can swallow the next byte's interrupt)
nmi_handler:
        pha
        txa
        pha
        lda ACIA_STATUS
        and #$08                // receiver data register full?
        beq !+
        ldx rx_head             // take the slot first, then the byte
        inc rx_head
        lda ACIA_DATA
        sta rx_buf,x
!:      pla
        tax
        pla
        rti

// rx_get: carry clear and A = byte if one was waiting, else carry set
rx_get:
        ldx rx_tail
        cpx rx_head
        beq !+
        lda rx_buf,x
        inc rx_tail
        clc
        rts
!:      sec
        rts

// rx_wait: block until a byte arrives (A). Keeps Y. F2 pressed while
// waiting (it's in the keyboard buffer) hangs up.
rx_wait:
        ldx KEY_COUNT
        beq rw_get
!:      lda KEY_BUF-1,x
        cmp #KEY_F2
        bne rw_next
        jmp connect_screen      // resets the stack and hangs up
rw_next:
        dex
        bne !-
rw_get:
        jsr rx_get
        bcs rx_wait
        rts

rx_flush:
        lda rx_head
        sta rx_tail
        rts

// tx_byte: send A (A, X, Y kept), then wait a byte time (~320 cycles; 38400
// baud is ~289 cycles on PAL, ~266 on NTSC) so the next finds it free
tx_byte:
        sta ACIA_DATA
        pha
        txa
        pha
        ldx #64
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
!:      lda (ptr),y
        beq !+
        jsr tx_byte
        iny
        bne !-
!:      rts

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
        ldy #1                  // a hundreds digit was sent: tens follow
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
        beq td_ones
!:      ora #$30
        jsr tx_byte
td_ones:
        lda tmp
        ora #$30
        jmp tx_byte

// ---------------------------------------------------------------
// Tables and text
// ---------------------------------------------------------------
more_txt:
        .byte $0d,$0f,$12,$05   // "more" as screen codes

// Message types with a buffer: type, first page, end page (exclusive)
// ===============================================================
// Modules ("SNV1"): machine code a page sends ('C'), started after the
// visitor says Y to "Allow?" (once per visit), with hooks for every frame,
// keys, data from the server ('D') and redraws. The header at its load
// address, as on the C64 (modules/station_module_vic20.asm):
//   +0 "SNV1"   +4 jmp init    +7 jmp stop    +10 jmp frame
//   +13 jmp key +16 jmp data   +19 jmp redraw +22 data start, end
// ===============================================================
// The areas, in pages: low (3K expansion), main (always), blk3, blk5
area_first: .byte $04, $28, $60, $a0
area_end:   .byte $10, $30, $80, $c0
area_names: .text "LOW"
            .byte 0
            .text "MAINBLK3BLK5"

hk_jmps:                        // the module's entries (mod_patch points them)
hk_init:    jmp mod_rts
hk_stop:    jmp mod_rts
hk_frame:   jmp mod_rts
hk_key:     jmp mod_rts
hk_data:    jmp mod_rts
hk_redraw:  jmp mod_rts

// mod_recv: from recv_msg, A = 'C', 'D' or 'E', cnt = the payload's length.
// Reads the address and decides where the bytes go (end_page 0: nowhere).
// A module can come in parts: 'C' (the header and code), then up to two
// 'E's in the same reply, each in another area; it owns the rest of each
// (mod_first,x up to mod_end,x; x = 0 the module, 1-2 its parts).
mod_recv:
        cmp #MSG_MODDATA
        beq md_recv
        cmp #MSG_MODPART
        beq mp_recv
        jsr mod_kill            // new code (or an empty "remove") replaces it
        ldy #0
        jsr mr_claim
        bcs mr_drop
        jsr mod_patch
        lda #$40                // loaded; mod_act starts it after the reply
        sta mod_state
        lda #0
        sta d_addr+1
        rts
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
        bcc mr_rts
mr_drop:
        lda #0
        sta end_page
mr_rts: rts

// mr_claim: read the address; the bytes must fit in one area that has
// RAM, whose rest the module then owns as Y (0 the module, 1-2 a part).
// Carry set: they don't (nothing claimed).
mr_claim:
        tya
        pha
        jsr mr_addr
        bcs mc_fail
        jsr mr_last             // the area must hold all of it
        sta tmp
        ldx #MOD_AREAS-1
mc_area:
        lda area_ok,x
        beq mc_next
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
        clc
        rts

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
        rts

// mr_addr: the 2-byte address into ptr, cnt -= 2. Carry set (nothing
// read) if the payload is shorter than 3 bytes.
mr_addr:
        lda cnt_hi
        bne !+
        lda cnt_lo
        cmp #3
        bcs !+
        sec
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

// mr_last: A = the page of the last byte, ptr + cnt - 1 ($FF past $FFFF)
mr_last:
        lda ptr
        clc
        adc cnt_lo
        tax
        lda ptr+1
        adc cnt_hi
        bcs !+
        cpx #1                  // low byte 0: the page before
        sbc #0
        rts
!:      lda #$ff
        rts

// mod_patch: hk_init..hk_redraw at the module's entries (ptr = header)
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

// mod_kill: stop and forget the module (if any)
mod_kill:
        lda mod_state
        beq mod_rts
        pha
        ldx #2
        lda #0
!:      sta mod_first,x         // the module and its parts own nothing now
        sta mod_end,x
        dex
        bpl !-
        tax
        pla
        stx d_addr+1
        stx mod_state           // the frame hook off first
        asl                     // carry set: it was running
        bcc mod_rts
        jsr hk_stop             // let it clean up
        jmp api_nmi_off         // (the NMI back to the client)

// mod_act: after a reply. A new module is started (asking "Allow?" the
// first time in a visit); a running one hears about a 'D' block, then
// gets its redraw call.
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
        sta mod_allow
        jsr mod_kill
ma_mod:
        lda mod_state
        cmp #$40
        bne ma_run
        lda mod_allow
        bne !+
        jsr mod_ask
!:      lda mod_allow
        cmp #1
        bne mod_kill            // 2 = no: forget it
        lda #0
        sta d_addr+1            // (its data is already in place)
        jsr hk_init
        lda #$80
        sta mod_state
        jmp hk_redraw
ma_run:
        bit mod_state
        bpl ma_rts
        ldy d_addr+1            // a 'D' block came: X/Y = address, A = length
        beq mod_redraw
        ldx d_addr
        lda #0
        sta d_addr+1
        lda d_len
        jsr hk_data
mod_redraw:
        bit mod_state
        bpl ma_rts
        jmp hk_redraw
ma_rts: rts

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

// mod_ask: "Allow?" (the client's own question, with the server's lines
// about the module from the 'A' message under it). Sends ALLOW Y / N.
mod_ask:
        lda #1
        sta mod_covered
        lda #0
        sta row
        jsr clear_screen
        ldx #<allow_txt
        ldy #>allow_txt
        jsr print_lines
        lda app_buf+1           // the server's explanation, if any
        beq !+
        inc row
        ldx #<(app_buf+1)
        ldy #>(app_buf+1)
        jsr print_lines
!:      inc row
        ldx #<allow_q
        ldy #>allow_q
        jsr print_lines
ma_key: jsr GETIN
        cmp #$59                // Y
        beq !+
        cmp #$4e                // N
        bne ma_key
        lda #2
        .byte $2c
!:      lda #1
        sta mod_allow
        ldx #<allow_str
        ldy #>allow_str
        jsr tx_str
        lda #$59                // "Y"
        ldx mod_allow
        cpx #1
        beq !+
        lda #$4e                // "N"
!:      jsr tx_byte
        lda #10
        jsr tx_byte
        lda #0
        sta mod_covered
        jmp redraw_all

// ---------------------------------------------------------------
// Module services (at mod_api)
// ---------------------------------------------------------------
// REQUEST: X/Y = zero-terminated ASCII: "MOD text" to the server, then its
// reply as for a key. Only from a module's key code.
api_request:                    // X/Y = the module's text: kept on the stack
        txa                     // (tx_str uses ptr)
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
        jmp send_line

// SFX: A/X = an effect (the 'X' format, up to 256 bytes): played from the
// interrupt
api_sfx:
        sta ptr
        stx ptr+1
        jsr sound_off
        ldy #0
!:      lda (ptr),y
        sta sfx_buf,y
        iny
        bne !-
        sty sfx_pos
        lda #1
        sta sfx_on
        rts

// ACIA_DRAIN: a received byte into the client's buffer (for a module's own
// NMI handler). Carry set if there was one. Uses A, X.
acia_drain:
        lda ACIA_STATUS
        and #$08
        beq !+
        ldx rx_head
        inc rx_head
        lda ACIA_DATA
        sta rx_buf,x
        sec
        rts
!:      clc
        rts

// NMI_ON: X/Y = the module's NMI handler; NMI_OFF: back to the client's
api_nmi_on:
        sei
        stx NMI_VEC
        sty NMI_VEC+1
        cli
        rts
api_nmi_off:
        sei
        lda #<nmi_handler
        sta NMI_VEC
        lda #>nmi_handler
        sta NMI_VEC+1
        cli
        rts

allow_txt:    .text "This site may run"
              .byte 0
              .text "programs (modules)"
              .byte 0
              .text "on your VIC-20."
              .byte 0, $ff
allow_q:      .text "Allow them this"
              .byte 0
              .text "visit? (Y/N)"
              .byte 0, $ff
allow_str:    .text "A "
              .byte 0
mod_str:      .text "M "
              .byte 0

type_tab:   .byte MSG_LAYOUT, MSG_TEXT, MSG_INPUT, MSG_APP, MSG_HELP, MSG_SFX, MSG_NOTIFY
start_tab:  .byte >layout_buf, >text_buf, >inp_buf, >app_buf, >help_buf, >sfx_buf, >badge_buf
end_tab:    .byte $3d, $60, $3f, $40, $44, $45, $46

// Types handle_msgs keeps track of, in the order it acts on them
got_types:  .byte MSG_LAYOUT, MSG_SFX, MSG_TEXT, MSG_INPUT
got_bits:   .byte 1, 2, 4, 8

default_addr:                   // shown on the "Connect to" screen at start
        .text DEFAULT_SERVER    // (:server=... when building, see the top)
        .fill ADDR_MAX + 1 - (* - default_addr), 0
.errorif DEFAULT_SERVER.size() > ADDR_MAX, "The :server address is longer than can be typed (40)"
// Commands after HELLO go out as one letter (the server takes the long
// words too): G GET, Q QUIT, K KEY, L LINE, C CANCEL, P POLL, B MENU,
// H HELP, N NOTICES, A ALLOW, M MOD, Z PING (docs/protocol.md)
hello_str:    .text "HELLO VIC20 "
              .byte 0
pal_str:      .text "PAL V2 V40"       // (V2: as the 22-column client; V40: 40 columns,
              .byte 0                  // so the server sends the C64's layouts)
ntsc_str:     .text "NTSC V2 V40"
              .byte 0
get_str:      .text "G "
              .byte 0
quit_str:     .text "Q"
              .byte 10, 0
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
title_txt:    .text "Commuter"
              .byte 0
prompt_txt:   .text "Connect to (address"
              .byte 0
prompt2_txt:  .text "or phone number):"
              .byte 0
keys_txt:     .text "RETURN = Connect"
              .byte 0
keys2_txt:    .text "F2 = Cancel"
              .byte 0
dialing_txt:  .text "Dialing..."
              .byte 0

// The first 4 characters of the modem replies acted on; CONNECT first
modem_replies:
        .text "CONNNO CNO DNO ABUSYERRO"
.label MODEM_REPLIES_LEN = * - modem_replies


// ---------------------------------------------------------------
// Variables
// ---------------------------------------------------------------
saved_sp:   .byte 0
old_irq:    .word 0
sfx_on:     .byte 0
sfx_pos:    .byte 0
col_add:    .byte 0     // screen page + this = colour RAM page
row_lo:     .fill ROWS, 0
row_hi:     .fill ROWS, 0
rx_head:    .byte 0
rx_tail:    .byte 0
online:     .byte 0
addr_len:   .byte 0
addr_buf:   .fill ADDR_MAX + 1, 0
line_len:   .byte 0
inp_max:    .byte 0
im_end:     .byte 0
plen:       .byte 0
msg_type:   .byte 0
want_type:  .byte 0
msg_len:    .byte 0
cnt_lo:     .byte 0
cnt_hi:     .byte 0
end_page:   .byte 0
got:        .byte 0
app_keys:   .byte 0
poll_wanted: .byte 0
ka_last:    .byte 0
box_iw:     .byte 0
box_ih:     .byte 0
menu_iw:    .byte 0
items:      .byte 0
sel:        .byte 0
menu_top:   .byte 0
mrows:      .byte 0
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
fx:         .byte 0     // fx..fcolor in this order (copied from the layout)
fy:         .byte 0
fw:         .byte 0
fh:         .byte 0
fstyle:     .byte 0
fcolor:     .byte 0
fc_tl:      .byte 0     // fc_tl..fc_vt in this order
fc_tr:      .byte 0
fc_bl:      .byte 0
fc_br:      .byte 0
fc_hz:      .byte 0
fc_vt:      .byte 0
badge_on:   .byte 0     // the notice badge is up
badge_shown: .byte 0    // it's on the screen (what's under it saved in badge_save)
badge_col:  .byte 0     // its colour, letter and count (in this order)
badge_chr:  .byte 0, 0
badge_save: .byte 0, 0, 0, 0    // the two characters under it, then their colours
mod_state:  .byte 0     // module: 0 none, $40 loaded (not started), $80 running
mod_first:  .byte 0, 0, 0  // its pages: mod_first,x up to (not including) mod_end,x
mod_end:    .byte 0, 0, 0  //   (x = 0: the module; 1-2: its parts, 'E')
mod_allow:  .byte 0     // this visit's answer to "Allow?": 0 not asked, 1 yes, 2 no
help_n:     .byte 0     // the help page F1 asks for (HELP n)
d_addr:     .word 0     // a 'D' block in this reply (high byte 0: none)
d_len:      .byte 0
area_ok:    .fill MOD_AREAS, 0  // which areas have RAM (find_ram)

pl_code:    .byte 0     // plot / draw_cell
pl_x:       .byte 0
pl_y:       .byte 0
pl_off:     .word 0
pl_row:     .byte 0
pl_col:     .byte 0
pl_bx:      .byte 0
pl_ci:      .byte 0
pl_mask:    .byte 0
pl_keep:    .byte 0
pl_inv:     .byte 0
pl_t:       .byte 0
pl_old:     .byte 0     // what the cell had before
pl_t2:      .byte 0
pl_best:    .byte 0     // blk_colour: the rank so far, its colour
pl_bcol:    .byte 0

div5:                                           // (offset / 8) / 5 = the row
            .byte 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 3
            .byte 3, 3, 3, 3, 4, 4, 4, 4, 4, 5, 5, 5, 5, 5, 6, 6
            .byte 6, 6, 6, 7, 7, 7, 7, 7, 8, 8, 8, 8, 8, 9, 9, 9
            .byte 9, 9, 10, 10, 10, 10, 10, 11, 11, 11, 11, 11, 12, 12, 12, 12
            .byte 12, 13, 13, 13, 13, 13, 14, 14, 14, 14, 14, 15, 15, 15, 15, 15
            .byte 16, 16, 16, 16, 16, 17, 17, 17, 17, 17, 18, 18, 18, 18, 18, 19
            .byte 19, 19, 19, 19, 20, 20, 20, 20, 20, 21, 21, 21, 21, 21, 22, 22
            .byte 22, 22, 22, 23, 23, 23, 23, 23
mul40:                                          // the row's first offset (low byte)
            .byte 0, 40, 80, 120, 160, 200, 240, 24, 64, 104, 144, 184, 224, 8, 48, 88
            .byte 128, 168, 208, 248, 32, 72, 112, 152
brow20:                                         // colour RAM: the block row's first
            .byte 0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200, 220
bm_lo:                                          // the block row's pixels
            .byte 0, 64, 128, 192, 0, 64, 128, 192, 0, 64, 128, 192
bm_hi:
            .byte 17, 18, 19, 20, 22, 23, 24, 25, 27, 28, 29, 30
font40:
#import "font_vic40.asm"

.errorif * > CODE_END, "The client has grown into its buffers at CODE_END"
}                                   // (the end of .pseudopc RUN_ADDR)
.label PAGES = (CODE_END - RUN_ADDR) / 256
