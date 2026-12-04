// wide80.asm - an 80 x 25 screen for door games (SimpleNet module)
//
// The Doors page (pages/35-games/15-doors) loads this when a member turns the wide
// screen on for an 80-column door. It shows a hires bitmap with a 4x8 font:
// 80 characters a row, 25 rows, colours per 8x8 cell (two characters share
// one, the server picks it). The server still does all the terminal work
// and sends only what changed, as commands in the data area (below).
//
// Scrollback: F5, then CRSR up/down. The server keeps the lines; this module
// scrolls the bitmap itself and asks only for the line coming into view.
// F5 again (or any other key, which then goes to the door) is back to the
// live screen, redrawn from the copy kept here.
//
// Memory: code, font and copies in the high area ($8000-$9FFF); the bitmap
// in the picture area ($6000, colours at $5C00), which is free on the Doors
// page (no full-screen picture). Build:
//   java -jar KickAss.jar wide80.asm      -> wide80.prg, copy to pages/35-games/15-doors
//   (font.asm is made by font4x8.py)
#import "../simplenet_module.asm"

.label BITMAP   = $6000
.label MATRIX   = $5c00         // colours: high nybble = pixels, low = background
.label FONT_L   = $8800         // 128 x 8: the character in the high nybble
.label FONT_R   = $8c00         // the same in the low nybble (made by init)
.label TEXT     = $9000         // 80 x 25 copy of the live screen (codes)
.label COLS     = $97d0         // 40 x 25 copy of its colours
.label DATA     = $9bb8         // the server's commands (to $9FFF)

.label p_bm  = ZP+0             // bitmap pointer
.label p_ft  = ZP+2             // font pointer
.label p_d   = ZP+4             // reading the commands
.label p_tx  = ZP+6             // text copy pointer
.label p_cl  = ZP+8             // colour pointer
.label zx    = ZP+10            // character column 0-79
.label zy    = ZP+11            // row 0-24
.label zn    = ZP+12            // count
.label zcode = ZP+13
.label zt    = ZP+14
.label zt2   = ZP+15

.const CMD_END    = 0
.const CMD_SHOW   = 1           // show the screen (redrawn from the copies)
.const CMD_OFF    = 2           // back to the client's text screen
.const CMD_CLEAR  = 3           // colour: every cell a space in that colour
.const CMD_RUN    = 4           // y x n, n codes, then the colours of the pairs it touches
.const CMD_CURSOR = 5           // x y (x = 255: no cursor)
.const CMD_LINE   = 6           // row (0 or 24), 80 codes, 40 colours: scrollback
.const CMD_FILL   = 7           // y x n code colour: n times one code

        * = AREA_HIGH
        .byte $53,$4e,$4d,$31   // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word DATA, AREA_HIGH_END

// ---------------------------------------------------------------------------
// Variables
// ---------------------------------------------------------------------------
on:       .byte 0               // the server wants the screen shown
shown:    .byte 0               // it is shown now
sbmode:   .byte 0               // scrollback is on
sb:       .byte 0               // lines scrolled back
curx:     .byte 255             // the cursor (255: none)
cury:     .byte 0
curdrawn: .byte 0
keep:     .byte 0               // draw_char: the other character's nybble
rev:      .byte 0               // draw_char: reverse mask
srow:     .byte 0               // draw_row: the copy's row
first:    .byte 0               // a run's first column
border:   .byte 0
.encoding "ascii"                // (REQUEST sends ASCII)
req:      .text "SB "
reqnum:   .byte 0,0,0,0,0,0,0,0

// ---------------------------------------------------------------------------
// Hooks
// ---------------------------------------------------------------------------
init:
        lda #<FONT_L            // the right-hand font: each byte >> 4
        sta p_ft
        lda #>FONT_L
        sta p_ft+1
        lda #<FONT_R
        sta p_bm
        lda #>FONT_R
        sta p_bm+1
        ldx #4                  // 1 KB
        ldy #0
!:      lda (p_ft),y
        lsr
        lsr
        lsr
        lsr
        sta (p_bm),y
        iny
        bne !-
        inc p_ft+1
        inc p_bm+1
        dex
        bne !-
        lda #$10                // white on black
        jsr fill_copies
        lda #0
        sta on
        sta shown
        sta sbmode
        sta sb
        sta curdrawn
        lda #255
        sta curx
        rts

stop:
        lda #0
        sta on
        jmp to_text             // (always: whatever "shown" says)

redraw:
        rts                     // (the client's page is under the bitmap)

// frame: show the bitmap while the server wants it and nothing covers the
// page (help, "Allow?") and the menu is hidden. Interrupt: no zero page.
frame:
        lda on
        beq fr_off
        lda MOD_COVERED
        bne fr_off
        lda L_MW
        bne fr_off
        lda #1
        .byte $2c               // (bit abs: skips the next lda)
fr_off: lda #0
        cmp shown
        beq fr_same
        sta shown
        cmp #0                  // (sta sets no flags: test the new value)
        beq to_text
fr_same:
        lda shown
        bne fr_ptrs
        lda MOD_COVERED         // off: if the bitmap is on anyway (and no help or
        bne fr_done             // picture is up, which have the screen), switch it off
        lda $d011
        and #$20
        bne to_text
        rts
fr_ptrs:
        lda $d011               // bitmap mode
        ora #$20
        sta $d011
        lda $d016               // (hires)
        and #$ef
        sta $d016
        lda #$78                // matrix at bank+$1C00, bitmap at bank+$2000
        sta $d018
        ldx #7                  // sprite pointers live in the matrix now (the
!:      lda SPRITE_PTRS,x       // notice badge)
        sta MATRIX+$3f8,x
        dex
        bpl !-
fr_done:
        rts

to_text:
        lda #0
        sta shown
        lda $d011
        and #$df
        sta $d011
        lda #$12                // the client's screen and font
        sta $d018
        rts

// key: F5 starts scrollback; in it CRSR up/down scroll, anything else ends it
key:
        ldx sbmode
        bne k_sb
        cmp #KEY_F5
        bne k_pass
        ldx on
        beq k_pass
        jsr cursor_off
        lda #1
        sta sbmode
        lda #0
        sta sb
        lda $d020
        sta border
        lda #12                 // a grey border while scrolled back
        sta $d020
        sec
        rts
k_pass: clc
        rts
k_sb:   cmp #KEY_UP
        bne k_down
        ldx sb
        inx
        beq k_used              // (255 is as far as it goes)
        txa
        ldy #0                  // "SB n 0": history line n for the top row
        jmp ask_line
k_down: cmp #KEY_DOWN
        bne k_exit
        ldx sb
        beq k_used
        dex                     // sb after this step
        cpx #25
        bcs k_far
        stx sb                  // the bottom row comes from the live copy
        jsr scroll_up
        lda #24
        sec
        sbc sb
        sta srow
        lda #24
        sta zy
        jsr draw_row
k_used: sec
        rts
k_far:  txa                     // the bottom row is history too: "SB n 24"
        sec
        sbc #24
        ldy #24
        jmp ask_line
k_exit: pha
        jsr end_sb
        pla
        cmp #KEY_F5
        beq k_used
        clc                     // the key goes on to the door
        rts

// ask_line: A = history line (1 = the newest), Y = row: ask the server
ask_line:
        sty zt2
        ldx #0
        jsr put_dec
        lda #$20
        sta reqnum,x
        inx
        lda zt2
        jsr put_dec
        lda #0
        sta reqnum,x
        ldx #<req
        ldy #>req
        jsr REQUEST             // (the reply's LINE does the scrolling)
        sec
        rts

// put_dec: A as decimal at reqnum,x (x moves on)
put_dec:
        ldy #0
        cmp #100
        bcc pd_10
!:      cmp #100
        bcc !+
        sbc #100
        iny
        bne !-
!:      pha
        tya
        ora #$30
        sta reqnum,x
        inx
        pla
        ldy #0
        jmp pd_t
pd_10:  cmp #10
        bcc pd_1
pd_t:   cmp #10
        bcc !+
        sbc #10
        iny
        bne pd_t
!:      pha
        tya
        ora #$30
        sta reqnum,x
        inx
        pla
pd_1:   ora #$30
        sta reqnum,x
        inx
        rts

end_sb:
        lda #0
        sta sbmode
        sta sb
        lda border
        sta $d020
        jsr redraw_all
        jmp cursor_on

// ---------------------------------------------------------------------------
// data: the server's commands, from DATA
// ---------------------------------------------------------------------------
data:
        lda #<DATA
        sta p_d
        lda #>DATA
        sta p_d+1
        jsr cursor_off
d_next: jsr getb
        cmp #CMD_SHOW
        bne !+
        lda sbmode
        beq d_redraw
        jsr end_sb
        jmp d_next
d_redraw:
        jsr redraw_all          // (drawn first, then shown)
        lda #1
        sta on
        jmp d_next
!:      cmp #CMD_OFF
        bne !+
        lda #0
        sta on
        lda MOD_COVERED         // off now, not at the next frame
        bne d_off2
        jsr to_text
d_off2: lda #0
        lda sbmode
        beq d_next
        lda #0
        sta sbmode
        sta sb
        lda border
        sta $d020
        jmp d_next
!:      cmp #CMD_CLEAR
        bne !+
        jsr getb
        jsr do_clear
        jmp d_next
!:      cmp #CMD_RUN
        bne !+
        jsr do_run
        jmp d_next
!:      cmp #CMD_CURSOR
        bne !+
        jsr getb
        sta curx
        jsr getb
        sta cury
        jmp d_next
!:      cmp #CMD_LINE
        bne !+
        jsr do_line
        jmp d_next
!:      cmp #CMD_FILL
        bne d_end
        jsr do_fill
        jmp d_next
d_end:  jmp cursor_on           // (0 or anything unknown ends the block)

getb:   ldy #0
        lda (p_d),y
        inc p_d
        bne !+
        inc p_d+1
!:      cmp #0
        rts

// visible: carry set if changes should be drawn now (shown, not scrolled back)
visible:
        lda on
        beq !+
        lda sbmode
        bne !+
        sec
        rts
!:      clc
        rts

// do_clear: A = colour. Copies all spaces; the bitmap cleared if visible.
do_clear:
        pha
        jsr fill_copies
        jsr visible
        pla
        bcc dc_done
        ldx #0                  // matrix: 1000 bytes of the colour
!:      sta MATRIX,x
        sta MATRIX+250,x
        sta MATRIX+500,x
        sta MATRIX+750,x
        inx
        cpx #250
        bne !-
        lda #<BITMAP            // bitmap: 8000 bytes of 0 (32 pages, a little over)
        sta p_bm
        lda #>BITMAP
        sta p_bm+1
        lda #0
        ldx #31
        ldy #0
!:      sta (p_bm),y
        iny
        bne !-
        inc p_bm+1
        dex
        bne !-
!:      sta (p_bm),y            // the last 64 bytes ($7F00-$7F3F)
        iny
        cpy #64
        bne !-
dc_done:
        rts

// fill_copies: text copy all spaces, colour copy all A
fill_copies:
        ldx #0
!:      sta COLS,x
        sta COLS+250,x
        sta COLS+500,x
        sta COLS+750,x
        inx
        cpx #250
        bne !-
        lda #$20
        ldx #0
!:      sta TEXT,x
        sta TEXT+250,x
        sta TEXT+500,x
        sta TEXT+750,x
        sta TEXT+1000,x
        sta TEXT+1250,x
        sta TEXT+1500,x
        sta TEXT+1750,x
        inx
        cpx #250
        bne !-
        rts

// do_run: y x n, then n codes, then a colour for each pair of columns touched
do_run:
        jsr getb
        sta zy
        jsr getb
        sta zx
        sta first               // (the first column, for the colours)
        jsr getb
        sta zn
        jsr text_ptr            // p_tx = TEXT + y*80 + x
!:      jsr getb
        ldy #0
        sta (p_tx),y
        sta zcode
        jsr visible
        bcc dr_skip
        lda zcode
        jsr draw_char
dr_skip:
        inc p_tx
        bne dr_n
        inc p_tx+1
dr_n:   inc zx
        dec zn
        bne !-
        // colours: pairs zt/2 .. (zx-1)/2
        lda first
        lsr
        sta zt
        ldx zx
        dex
        txa
        lsr
        sta zt2                 // the last pair
        jmp pair_colours

// do_fill: y x n code colour
do_fill:
        jsr getb
        sta zy
        jsr getb
        sta zx
        sta first
        jsr getb
        sta zn
        jsr getb
        sta zcode
        jsr text_ptr
!:      ldy #0
        lda zcode
        sta (p_tx),y
        jsr visible
        bcc df_skip
        lda zcode
        jsr draw_char
df_skip:
        inc p_tx
        bne df_n
        inc p_tx+1
df_n:   inc zx
        dec zn
        bne !-
        lda first
        lsr
        sta zt
        ldx zx
        dex
        txa
        lsr
        sta zt2
        jsr getb                // one colour for them all
        sta zcode
        lda #$ff
        sta zn                  // (zn = $ff: repeat zcode)
        jmp pc_go

// pair_colours: colours for pairs zt..zt2 of row zy from the commands
pair_colours:
        lda #0
        sta zn
pc_go:  ldy zy
        lda mx_lo,y
        clc
        adc zt
        sta p_cl
        lda mx_hi,y
        adc #0
        sta p_cl+1              // (an offset: + COLS and + MATRIX below)
!:      lda zn
        bne pc_rep
        jsr getb
        .byte $2c
pc_rep: lda zcode
        pha
        lda p_cl                // the copy
        clc
        adc #<COLS
        sta p_bm
        lda p_cl+1
        adc #>COLS
        sta p_bm+1
        ldy #0
        pla
        sta (p_bm),y
        pha
        jsr visible
        pla
        bcc pc_skip
        pha
        lda p_cl                // the matrix
        clc
        adc #<MATRIX
        sta p_bm
        lda p_cl+1
        adc #>MATRIX
        sta p_bm+1
        pla
        ldy #0
        sta (p_bm),y
pc_skip:
        inc p_cl
        bne pc_n
        inc p_cl+1
pc_n:   lda zt
        cmp zt2
        inc zt
        bcc !-
        rts

// do_line: row, 80 codes, 40 colours: a history line coming into view
do_line:
        jsr getb
        sta zy
        lda sbmode
        bne !+
        lda p_d                 // not scrolled back (any more): skip it
        clc
        adc #120
        sta p_d
        bcc dl_done
        inc p_d+1
dl_done:
        rts
!:      lda zy
        bne dl_down
        jsr scroll_down         // the top row: everything moves down
        inc sb
        jmp dl_draw
dl_down:
        jsr scroll_up           // the bottom row: everything moves up
        dec sb
dl_draw:
        lda #0
        sta zx
!:      jsr getb
        jsr draw_char
        inc zx
        lda zx
        cmp #80
        bne !-
        ldy zy
        lda mx_lo,y
        clc
        adc #<MATRIX
        sta p_cl
        lda mx_hi,y
        adc #>MATRIX
        sta p_cl+1
        ldx #0
!:      jsr getb
        stx zt
        ldy zt
        sta (p_cl),y
        inx
        cpx #40
        bne !-
        rts

// text_ptr: p_tx = TEXT + zy*80 + zx
text_ptr:
        ldy zy
        lda tx_lo,y
        clc
        adc zx
        sta p_tx
        lda tx_hi,y
        adc #>TEXT
        sta p_tx+1
        rts

// ---------------------------------------------------------------------------
// Drawing
// ---------------------------------------------------------------------------
// cell_ptr: p_bm = the bitmap cell of zx, zy (8 bytes)
cell_ptr:
        ldy zy
        lda bm_hi,y
        sta p_bm+1
        lda zx
        and #$fe
        asl
        asl                     // (x / 2) * 8: up to 312
        bcc !+
        inc p_bm+1
        clc
!:      adc bm_lo,y
        sta p_bm
        bcc !+
        inc p_bm+1
!:      rts

// draw_char: A = code (bit 7: reversed) at zx, zy
draw_char:
        sta zcode
        jsr cell_ptr
        lda zcode
        and #$7f
        sta p_ft
        lda #0
        sta p_ft+1
        asl p_ft                // * 8 (a 7-bit code: no carry the first time)
        asl p_ft
        rol p_ft+1
        asl p_ft
        rol p_ft+1
        lda zx
        lsr
        bcs dc_right
        lda p_ft+1              // left: the high nybble
        adc #>FONT_L            // (carry is clear)
        sta p_ft+1
        lda #$0f
        sta keep
        lda #$f0
        bne dc_rev
dc_right:
        lda p_ft+1
        clc
        adc #>FONT_R
        sta p_ft+1
        lda #$f0
        sta keep
        lda #$0f
dc_rev: bit zcode
        bmi !+
        lda #0
!:      sta rev
        ldy #7
!:      lda (p_bm),y
        and keep
        sta zt
        lda (p_ft),y
        eor rev
        ora zt
        sta (p_bm),y
        dey
        bpl !-
        rts

// draw_row: row zy of the bitmap from row srow of the copies
draw_row:
        ldy srow
        lda tx_lo,y
        sta p_tx
        lda tx_hi,y
        clc
        adc #>TEXT
        sta p_tx+1
        lda #0
        sta zx
!:      ldy zx
        lda (p_tx),y
        jsr draw_char
        inc zx
        lda zx
        cmp #80
        bne !-
        ldy srow                // colours
        lda mx_lo,y
        clc
        adc #<COLS
        sta p_cl
        lda mx_hi,y
        adc #>COLS
        sta p_cl+1
        ldy zy
        lda mx_lo,y
        clc
        adc #<MATRIX
        sta p_tx
        lda mx_hi,y
        adc #>MATRIX
        sta p_tx+1
        ldy #39
!:      lda (p_cl),y
        sta (p_tx),y
        dey
        bpl !-
        rts

redraw_all:
        lda #0
        sta zy
!:      lda zy
        sta srow
        jsr draw_row
        inc zy
        lda zy
        cmp #25
        bne !-
        rts

// cursor_on / cursor_off: an underline (exclusive or), only on the live screen
cursor_on:
        lda curdrawn
        bne cu_done
        lda curx
        cmp #80
        bcs cu_done
        jsr visible
        bcc cu_done
        lda #1
        sta curdrawn
        jmp cu_flip
cursor_off:
        lda curdrawn
        beq cu_done
        lda #0
        sta curdrawn
cu_flip:
        lda zx
        pha
        lda zy
        pha
        lda curx
        sta zx
        lda cury
        sta zy
        jsr cell_ptr
        ldy #7
        lda zx
        lsr
        lda #$f0
        bcc !+
        lda #$0f
!:      eor (p_bm),y
        sta (p_bm),y
        pla
        sta zy
        pla
        sta zx
cu_done:
        rts

// scroll_down: bitmap and matrix rows 0-23 move to 1-24 (row 0 then redrawn)
scroll_down:
        ldx #23
!:      stx zt
        inx
        stx zt2
        jsr copy_row
        ldx zt
        dex
        bpl !-
        rts

// scroll_up: rows 1-24 move to 0-23
scroll_up:
        ldx #1
!:      stx zt
        dex
        stx zt2
        jsr copy_row
        ldx zt
        inx
        cpx #25
        bne !-
        rts

// copy_row: bitmap and matrix row zt to row zt2
copy_row:
        ldy zt
        lda bm_lo,y
        sta p_ft
        lda bm_hi,y
        sta p_ft+1
        ldy zt2
        lda bm_lo,y
        sta p_bm
        lda bm_hi,y
        sta p_bm+1
        ldy #0                  // 320 bytes: 256, then 64
!:      lda (p_ft),y
        sta (p_bm),y
        iny
        bne !-
        inc p_ft+1
        inc p_bm+1
!:      lda (p_ft),y
        sta (p_bm),y
        iny
        cpy #64
        bne !-
        ldy zt                  // the matrix row: 40 bytes
        lda mx_lo,y
        clc
        adc #<MATRIX
        sta p_ft
        lda mx_hi,y
        adc #>MATRIX
        sta p_ft+1
        ldy zt2
        lda mx_lo,y
        clc
        adc #<MATRIX
        sta p_bm
        lda mx_hi,y
        adc #>MATRIX
        sta p_bm+1
        ldy #39
!:      lda (p_ft),y
        sta (p_bm),y
        dey
        bpl !-
        rts

// ---------------------------------------------------------------------------
// Tables: per row, the bitmap address, and offsets of 40 and 80 per row
// ---------------------------------------------------------------------------
bm_lo:  .byte <(BITMAP+0*320), <(BITMAP+1*320), <(BITMAP+2*320), <(BITMAP+3*320), <(BITMAP+4*320)
        .byte <(BITMAP+5*320), <(BITMAP+6*320), <(BITMAP+7*320), <(BITMAP+8*320), <(BITMAP+9*320)
        .byte <(BITMAP+10*320), <(BITMAP+11*320), <(BITMAP+12*320), <(BITMAP+13*320), <(BITMAP+14*320)
        .byte <(BITMAP+15*320), <(BITMAP+16*320), <(BITMAP+17*320), <(BITMAP+18*320), <(BITMAP+19*320)
        .byte <(BITMAP+20*320), <(BITMAP+21*320), <(BITMAP+22*320), <(BITMAP+23*320), <(BITMAP+24*320)
bm_hi:  .byte >(BITMAP+0*320), >(BITMAP+1*320), >(BITMAP+2*320), >(BITMAP+3*320), >(BITMAP+4*320)
        .byte >(BITMAP+5*320), >(BITMAP+6*320), >(BITMAP+7*320), >(BITMAP+8*320), >(BITMAP+9*320)
        .byte >(BITMAP+10*320), >(BITMAP+11*320), >(BITMAP+12*320), >(BITMAP+13*320), >(BITMAP+14*320)
        .byte >(BITMAP+15*320), >(BITMAP+16*320), >(BITMAP+17*320), >(BITMAP+18*320), >(BITMAP+19*320)
        .byte >(BITMAP+20*320), >(BITMAP+21*320), >(BITMAP+22*320), >(BITMAP+23*320), >(BITMAP+24*320)
mx_lo:  .byte <(0*40), <(1*40), <(2*40), <(3*40), <(4*40), <(5*40), <(6*40), <(7*40), <(8*40), <(9*40)
        .byte <(10*40), <(11*40), <(12*40), <(13*40), <(14*40), <(15*40), <(16*40), <(17*40), <(18*40)
        .byte <(19*40), <(20*40), <(21*40), <(22*40), <(23*40), <(24*40)
mx_hi:  .byte >(0*40), >(1*40), >(2*40), >(3*40), >(4*40), >(5*40), >(6*40), >(7*40), >(8*40), >(9*40)
        .byte >(10*40), >(11*40), >(12*40), >(13*40), >(14*40), >(15*40), >(16*40), >(17*40), >(18*40)
        .byte >(19*40), >(20*40), >(21*40), >(22*40), >(23*40), >(24*40)
tx_lo:  .byte <(0*80), <(1*80), <(2*80), <(3*80), <(4*80), <(5*80), <(6*80), <(7*80), <(8*80), <(9*80)
        .byte <(10*80), <(11*80), <(12*80), <(13*80), <(14*80), <(15*80), <(16*80), <(17*80), <(18*80)
        .byte <(19*80), <(20*80), <(21*80), <(22*80), <(23*80), <(24*80)
tx_hi:  .byte >(0*80), >(1*80), >(2*80), >(3*80), >(4*80), >(5*80), >(6*80), >(7*80), >(8*80), >(9*80)
        .byte >(10*80), >(11*80), >(12*80), >(13*80), >(14*80), >(15*80), >(16*80), >(17*80), >(18*80)
        .byte >(19*80), >(20*80), >(21*80), >(22*80), >(23*80), >(24*80)

        .errorif * > FONT_L, "The code has grown into the font"

        * = FONT_L
#import "font.asm"
        .errorif * > FONT_R, "The font is too big"
