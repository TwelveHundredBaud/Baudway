// saver_vic20.asm - the screen saver for the VIC-20, a Baudway module
// (KickAssembler)
//
// The VIC-20 version of saver.asm: the logo moving round a black screen,
// a character at a time (the VIC-20 has no sprites), changing colour at
// each edge (or all the time). The server sends it when a visitor has been
// idle for their screen saver time and takes it away again as soon as
// anything comes from the VIC-20; any key here sends "MOD SAVER END". It
// only runs for visitors who allowed modules.
//
// Build it into pages/_shared/modules:
//     cd modules/saver
//     java -jar KickAss.jar saver_vic20.asm -o ../../pages/_shared/modules/saver_vic20.prg
//
// The logo is up to 23 characters of its own (the server makes them from the
// saver's PNG: station_saver.py vic_data). The VIC chip can only read
// characters from the VIC-20's own RAM, and the screen and the client fill
// most of it, so they go in the cassette buffer (characters $68-$7F at
// $0340-$03FF, $68 blank). The module keeps a copy of everything it changes
// (the screen, its colours, the cassette buffer, $9005 and $900F) and puts
// it back when it stops.
//
// Data area (the server's), at DATA:
//   +0 the logo's width in characters   +1 its height   (0: just black)
//   +2 colour mode (0: a new colour at each edge, 1: all the time)
//   +3 the characters, 8 bytes each, row by row

#import "../station_module_vic20.asm"
.encoding "ascii"               // (REQUEST sends ASCII)

.label DATA     = $2b80         // the server's data (to $2C3F)
.label D_W      = DATA+0
.label D_H      = DATA+1
.label D_MODE   = DATA+2
.label D_CHARS  = DATA+3
.label SAVE_S   = $2c40         // the screen as it was (506 bytes)
.label SAVE_C   = $2e40         // its colours, two to a byte (253 bytes)
.label SAVE_T   = $2f40         // the cassette buffer (192 bytes, to $2FFF)
.const HALF     = 253           // 22 x 23 = 506 cells: two halves
.label CHARS    = $0340         // character $68 (characters from $0000)
.const BLANK    = $68
.const FIRST    = $69           // the logo's first character
.const MAXCELLS = 23
.const STEP     = 8             // frames between moves
.label VIC5     = $9005         // the character set (low nibble)
.label VICF     = $900f         // background, border

.label p        = ZP+0          // screen pointer
.label q        = ZP+2          // colour pointer
.label t        = ZP+4

        * = AREA_MAIN
        .byte $53,$4e,$56,$31   // "SNV1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word DATA, SAVE_S        // data area: the logo

// ---------------------------------------------------------------
init:
        lda #0
        sta on
        lda HIBASE              // the screen's page and colour RAM's
        sta scrpage
        and #$02                // ($1000 -> $9400, $1e00 -> $9600)
        ora #$94
        sta colpage
        jsr point               // keep the screen, its colours, the tape buffer
        ldy #HALF-1
!:      lda (p),y
        sta SAVE_S,y
        dey
        cpy #$ff
        bne !-
        jsr half
        ldy #HALF-1
!:      lda (p),y
        sta SAVE_S+HALF,y
        dey
        cpy #$ff
        bne !-
        ldx #0                  // colours: two cells a byte
!:      ldy #0
        lda (q),y
        and #$0f
        sta t
        iny
        lda (q),y
        asl
        asl
        asl
        asl
        ora t
        sta SAVE_C,x
        jsr next2
        inx
        cpx #HALF
        bne !-
        ldy #$bf
!:      lda CHARS,y
        sta SAVE_T,y
        dey
        cpy #$ff
        bne !-
        lda VIC5
        sta save5
        lda VICF
        sta savef
        lda #1
        sta saved

        lda #0                  // the logo: w x h characters, at most 23
        sta ncells
        ldx D_W
        beq no_logo
        cpx #COLS+1
        bcs no_logo
        ldy D_H
        beq no_logo
        cpy #ROWS+1
        bcs no_logo
        lda #0
!:      clc
        adc D_W
        bcs no_logo
        dey
        bne !-
        cmp #MAXCELLS+1
        bcs no_logo
        sta ncells
        stx cw
        lda D_H
        sta ch
no_logo:
        ldy #7                  // the blank character, then the logo's
        lda #0
!:      sta CHARS,y
        dey
        bpl !-
        lda ncells
        asl
        asl
        asl
        tax
        beq !++
        ldy #0
!:      lda D_CHARS,y
        sta CHARS+8,y
        iny
        dex
        bne !-
!:
        ldx #0                  // where each row starts
        lda #0
        sta t
        lda scrpage
        sta t+1
!:      lda t
        sta rlo,x
        lda t+1
        sta rhi,x
        lda t
        clc
        adc #COLS
        sta t
        bcc *+4
        inc t+1
        inx
        cpx #ROWS
        bne !-
        lda colpage
        sec
        sbc scrpage
        sta coldelta

        lda #COLS               // how far it can go, where it starts
        sec
        sbc cw
        sta maxx
        lsr
        lsr
        sta xpos
        lda #ROWS
        sec
        sbc ch
        sta maxy
        lsr
        lsr
        sta ypos
        ldx #1                  // one cell along each way (0 if it fills that way)
        lda maxx
        bne *+4
        ldx #0
        stx dx
        ldx #1
        lda maxy
        bne *+4
        ldx #0
        stx dy
        lda #0
        sta hue
        sta tick
        lda #STEP
        sta wait
        // fall through: draw it

// redraw: the black screen and the logo (again)
redraw:
        lda saved
        beq rd_rts
        lda MOD_COVERED         // (help or "Allow?" is up: not now)
        bne rd_rts
        lda #0
        sta on                  // (the frame code waits)
        lda #$08                // black background and border
        sta VICF
        lda save5               // characters from $0000
        and #$f0
        ora #$08
        sta VIC5
        jsr point
        ldy #0
        lda #BLANK
!:      sta (p),y
        iny
        bne !-
        inc p+1
!:      sta (p),y
        iny
        bne !-
        lda #1
        jsr paint
        lda #1
        sta on
rd_rts:
data:
        rts

// key: any key wakes the screen: the server takes the module away
key:
        ldx #<wake
        ldy #>wake
        jsr REQUEST
        sec                     // (the key does nothing else)
        rts

// ---------------------------------------------------------------
// frame: every STEP frames one character along each way; at an edge,
// turn round (a new colour)
frame:
        lda on
        beq fr_rts
        lda MOD_COVERED
        bne fr_rts
        lda ncells
        beq fr_rts
        dec wait
        bne fr_rts
        lda #STEP
        sta wait
        lda #0
        jsr paint               // off the old place
        lda dx                  // (0: it fills the width, it stays)
        beq fr_y
        lda xpos
        clc
        adc dx
        sta xpos
        beq fr_xturn
        cmp maxx
        bne fr_y
fr_xturn:
        lda dx
        eor #$fe                // 1 <-> $ff
        sta dx
        jsr bounce
fr_y:   lda dy
        beq fr_hue
        lda ypos
        clc
        adc dy
        sta ypos
        beq fr_yturn
        cmp maxy
        bne fr_hue
fr_yturn:
        lda dy
        eor #$fe
        sta dy
        jsr bounce
fr_hue: lda D_MODE              // mode 1: a new colour every other step
        beq fr_draw
        inc tick
        lda tick
        and #1
        bne fr_draw
        jsr next_hue
fr_draw:
        lda #1
        jmp paint
fr_rts: rts

bounce:
        lda D_MODE              // (mode 1 changes colour anyway)
        bne nh_rts
next_hue:
        ldy hue
        iny
        cpy #colours_end - colours
        bcc *+4
        ldy #0
        sty hue
nh_rts: rts

// paint: A = 1 the logo at xpos, ypos; 0 blank there
paint:
        sta draw
        lda ncells
        beq pt_rts
        lda #FIRST
        sta chr
        ldx ypos
        lda ch
        sta rows
pt_row: lda rlo,x
        clc
        adc xpos
        sta p
        sta q
        lda rhi,x
        adc #0
        sta p+1
        clc
        adc coldelta
        sta q+1
        ldy #0
pt_cell:
        lda draw
        beq pt_blank
        lda chr
        sta (p),y
        inc chr
        sty t
        ldy hue
        lda colours,y
        ldy t
        sta (q),y
        jmp pt_next
pt_blank:
        lda #BLANK
        sta (p),y
pt_next:
        iny
        cpy cw
        bne pt_cell
        inx
        dec rows
        bne pt_row
pt_rts: rts

// point: p at the screen, q at its colours
point:
        lda #0
        sta p
        sta q
        lda scrpage
        sta p+1
        lda colpage
        sta q+1
        rts

// ---------------------------------------------------------------
// stop: everything as it was
stop:
        lda #0
        sta on
        lda saved
        beq st_rts
        lda #0
        sta saved
        lda save5
        sta VIC5
        lda savef
        sta VICF
        ldy #$bf
!:      lda SAVE_T,y
        sta CHARS,y
        dey
        cpy #$ff
        bne !-
        jsr point
        ldy #HALF-1
!:      lda SAVE_S,y
        sta (p),y
        dey
        cpy #$ff
        bne !-
        jsr half
        ldy #HALF-1
!:      lda SAVE_S+HALF,y
        sta (p),y
        dey
        cpy #$ff
        bne !-
        ldx #0
!:      lda SAVE_C,x
        ldy #0
        sta (q),y               // (colour RAM keeps the low four bits)
        lsr
        lsr
        lsr
        lsr
        iny
        sta (q),y
        jsr next2
        inx
        cpx #HALF
        bne !-
st_rts: rts

// half: p on to the screen's second half
half:
        lda p
        clc
        adc #HALF
        sta p
        bcc *+4
        inc p+1
        rts

// next2: q two cells on
next2:
        lda q
        clc
        adc #2
        sta q
        bcc *+4
        inc q+1
        rts

wake:       .text "SAVER END"
            .byte 0
colours:    .byte 1, 3, 7, 5, 4, 2, 6   // white, cyan, yellow, green, purple, red, blue
colours_end:

on:         .byte 0             // drawing (the frame code moves it)
saved:      .byte 0             // the copies are taken (stop puts them back)
scrpage:    .byte $10
colpage:    .byte $94
coldelta:   .byte 0
save5:      .byte 0
savef:      .byte 0
ncells:     .byte 0
cw:         .byte 0
ch:         .byte 0
maxx:       .byte 0
maxy:       .byte 0
xpos:       .byte 0
ypos:       .byte 0
dx:         .byte 0             // 1, $ff or 0
dy:         .byte 0
hue:        .byte 0
tick:       .byte 0
wait:       .byte 0
draw:       .byte 0
chr:        .byte 0
rows:       .byte 0
rlo:        .fill ROWS, 0
rhi:        .fill ROWS, 0

.errorif * > DATA, "The saver's code has grown into its data area"
