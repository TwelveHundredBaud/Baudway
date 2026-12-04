// vicdoor.asm - a text window for door games on the VIC-20 (SimpleNet module)
//
// The Doors page (pages/35-games/15-doors) sends this to VIC-20 visitors. It keeps a
// copy of a 22-column window at the top of the screen and draws what the
// server sends: runs of characters, the cursor, and scrolling, so text
// that scrolls up costs only its new lines over the modem. After help or a
// new page the client calls redraw, and the window comes back from the copy.
//
// Commands in the data area (one block per reply, ended by 0):
//   1 show rows      draw the window (rows 1-23) from the copy and keep it up
//   2 off            stop drawing (the page gets the screen back)
//   3 clear colour   every cell a space in that colour (0-7)
//   4 run y x n colour, n screen codes
//   5 cursor x y     (x = 255: no cursor) shown as a reversed character
//   6 scroll dir top bottom   rows top..bottom move up (dir 0) or down (1)
//                    one row; the row that comes in is blank
// Build:  java -jar KickAss.jar vicdoor.asm -o ../../pages/49-doors/vicdoor.prg
#import "../simplenet_module_vic20.asm"

.label TEXT     = $2b00         // copy: 22 x 22 screen codes (page aligned)
.label COLRS    = $2d00         // copy: their colours (TEXT + $200)
.label DATA     = $2ee4         // the server's commands (to $2FFF: 284 bytes)
.const WMAX     = 22            // the most rows the window can have

.label p_s   = ZP+0             // screen / copy pointer
.label p_c   = ZP+2             // colour pointer
.label p_d   = ZP+4             // reading the commands
.label p_t   = ZP+6             // second pointer (scrolling)
.label zx    = ZP+8
.label zy    = ZP+9
.label zn    = ZP+10
.label zcol  = ZP+11
.label zt    = ZP+12
.label zt2   = ZP+13

        * = AREA_MAIN
        .byte $53,$4e,$56,$31   // "SNV1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word DATA, AREA_MAIN_END

on:      .byte 0
wrows:   .byte 20               // rows in the window
curx:    .byte 255
cury:    .byte 0
scrpage: .byte $10              // the screen's page and colour RAM's (init)
colpage: .byte $94

init:
        lda HIBASE
        sta scrpage
        and #$02                // $1000 -> $9400, $1e00 -> $9600
        ora #$94
        sta colpage
        lda #0
        sta on
        lda #255
        sta curx
        lda #1
        jmp fill_copy

stop:
frame:
        rts

key:
        clc                     // every key goes on to the server
        rts

// visible: carry set if the window is drawn now
visible:
        lda on
        beq !+
        lda MOD_COVERED
        bne !+
        sec
        rts
!:      clc
        rts

redraw:
        jsr visible
        bcc !+
        jsr draw_all
!:      rts

// ---------------------------------------------------------------------------
// data: the commands
// ---------------------------------------------------------------------------
data:
        lda #<DATA
        sta p_d
        lda #>DATA
        sta p_d+1
        jsr cursor_off
d_next: jsr getb
        cmp #1
        bne !+
        jsr getb                // show rows
        cmp #WMAX+1
        bcc d_rows
        lda #WMAX
d_rows: sta wrows
        lda #1
        sta on
        jmp d_next              // (redraw, after the reply, draws it all)
!:      cmp #2
        bne !+
        lda #0
        sta on
        jmp d_next
!:      cmp #3
        bne !+
        jsr getb
        jsr fill_copy
        jmp d_next
!:      cmp #4
        bne !+
        jsr do_run
        jmp d_next
!:      cmp #5
        bne !+
        jsr getb
        sta curx
        jsr getb
        sta cury
        jmp d_next
!:      cmp #6
        bne d_end
        jsr do_scroll
        jmp d_next
d_end:  rts                     // (redraw follows and puts the cursor back)

getb:   ldy #0
        lda (p_d),y
        inc p_d
        bne !+
        inc p_d+1
!:      cmp #0
        rts

// fill_copy: A = colour; the copy all spaces in it
fill_copy:
        ldx #0
!:      sta COLRS,x
        sta COLRS+242,x
        inx
        cpx #242
        bne !-
        lda #$20
        ldx #0
!:      sta TEXT,x
        sta TEXT+242,x
        inx
        cpx #242
        bne !-
        rts

// do_run: y x n colour, then n codes: into the copy
do_run:
        jsr getb
        sta zy
        jsr getb
        sta zx
        jsr getb
        sta zn
        jsr getb
        sta zcol
        ldy zy
        lda off_lo,y
        clc
        adc zx
        sta zt                  // offset of the first cell (0-483)
        lda off_hi,y
        adc #0
        sta zt2
!:      jsr getb
        pha
        lda zt                  // text copy
        sta p_s
        lda zt2
        clc
        adc #>TEXT
        sta p_s+1
        pla
        ldy #0
        sta (p_s),y
        lda zt2                 // colour copy
        clc
        adc #>COLRS
        sta p_s+1
        lda zcol
        sta (p_s),y
        inc zt
        bne dr_n
        inc zt2
dr_n:   dec zn
        bne !-
        rts

// do_scroll: dir top bottom: the copy's rows top..bottom move one row
do_scroll:
        jsr getb
        sta zn                  // 0 up, 1 down
        jsr getb
        sta zy                  // top
        jsr getb
        sta zx                  // bottom
        cmp zy
        bcc ds_done
        lda zn
        bne ds_down
        ldx zy                  // up: row r+1 -> r, for r = top..bottom-1
!:      cpx zx
        bcs ds_blank
        stx zt2                 // (to r)
        inx
        stx zt                  // (from r+1)
        jsr copy_row
        ldx zt
        bne !-
ds_down:
        ldx zx                  // down: row r-1 -> r, for r = bottom..top+1
!:      cpx zy
        beq ds_blank
        stx zt2
        dex
        stx zt
        jsr copy_row
        ldx zt
        bne !-
        beq ds_blank
ds_blank:                       // X = the row that came in: blank
        ldy off_lo,x
        lda off_hi,x
        tax
        lda #<TEXT
        sty p_s
        clc
        adc p_s
        sta p_s                 // (TEXT and COLRS are page aligned)
        txa
        adc #>TEXT
        sta p_s+1
        ldy #COLS-1
        lda #$20
!:      sta (p_s),y
        dey
        bpl !-
ds_done:
        rts

// copy_row: copy row zt to row zt2 (text and colours)
copy_row:
        ldy zt
        lda off_lo,y
        sta p_t
        lda off_hi,y
        sta p_t+1
        ldy zt2
        lda off_lo,y
        sta p_s
        lda off_hi,y
        sta p_s+1
        lda p_t+1
        pha
        lda p_s+1
        pha
        clc                     // text
        lda p_t+1
        adc #>TEXT
        sta p_t+1
        lda p_s+1
        adc #>TEXT
        sta p_s+1
        ldy #COLS-1
!:      lda (p_t),y
        sta (p_s),y
        dey
        bpl !-
        pla                     // colours
        clc
        adc #>COLRS
        sta p_s+1
        pla
        adc #>COLRS
        sta p_t+1
        ldy #COLS-1
!:      lda (p_t),y
        sta (p_s),y
        dey
        bpl !-
        rts

// ---------------------------------------------------------------------------
// Drawing: the window from the copy, then the cursor
// ---------------------------------------------------------------------------
draw_all:
        ldx #0
da_row: stx zy
        lda off_lo,x
        sta p_t                 // copy
        sta p_s                 // screen
        sta p_c                 // colour RAM
        lda off_hi,x
        pha
        clc
        adc #>TEXT
        sta p_t+1
        pla
        pha
        clc
        adc scrpage
        sta p_s+1
        pla
        clc
        adc colpage
        sta p_c+1
        ldy #COLS-1
!:      lda (p_t),y
        sta (p_s),y
        dey
        bpl !-
        lda p_t+1               // the colours: COLRS is TEXT + $200
        clc
        adc #>(COLRS-TEXT)
        sta p_t+1
        ldy #COLS-1
!:      lda (p_t),y
        sta (p_c),y
        dey
        bpl !-
        ldx zy
        inx
        cpx wrows
        bne da_row
        // fall through: the cursor

cursor_on:
cursor_flip:
        lda curx
        cmp #COLS
        bcs cu_done
        ldy cury
        cpy wrows
        bcs cu_done
        lda off_lo,y
        clc
        adc curx
        sta p_s
        lda off_hi,y
        adc scrpage
        sta p_s+1
        ldy #0
        lda (p_s),y
        eor #$80
        sta (p_s),y
cu_done:
        rts

// cursor_off: before the copy changes. (The screen is redrawn from the
// copy afterwards anyway, so nothing to undo on it.)
cursor_off:
        rts

// row offsets: y * 22
off_lo: .byte <(0*22), <(1*22), <(2*22), <(3*22), <(4*22), <(5*22), <(6*22), <(7*22)
        .byte <(8*22), <(9*22), <(10*22), <(11*22), <(12*22), <(13*22), <(14*22)
        .byte <(15*22), <(16*22), <(17*22), <(18*22), <(19*22), <(20*22), <(21*22), <(22*22)
off_hi: .byte >(0*22), >(1*22), >(2*22), >(3*22), >(4*22), >(5*22), >(6*22), >(7*22)
        .byte >(8*22), >(9*22), >(10*22), >(11*22), >(12*22), >(13*22), >(14*22)
        .byte >(15*22), >(16*22), >(17*22), >(18*22), >(19*22), >(20*22), >(21*22), >(22*22)

        .errorif * > TEXT, "The code has grown into the copy at $2B00"
