// colortext.asm - coloured page text for Baudway (KickAssembler)
//
// The server can colour parts of the page text (the £ codes in
// station_text.py), but the client draws all text in the box's one
// colour. This module colours the characters the server lists: after every
// reply that changes the text, the server sends a list of runs into the
// data area, and the module paints colour RAM whenever the client has drawn
// the page (redraw) or a new list arrives (data).
//
// Build it into pages/_shared/modules:
//     cd modules/colortext
//     java -jar KickAss.jar colortext.asm -o ../../pages/_shared/modules/colortext.prg
// site.toml [text] color_module = "colortext.prg" then sends it with every
// page that has no module of its own (it is kept from page to page).
//
// Data area: a count, then count runs of 4 bytes:
//     offset (2 bytes, 0-999: the screen cell), length (1-40), colour (0-15)
//
// With a client of services version 3 it paints the whole box: the text
// colour first (rows with a line across the box left out), then the runs,
// and sets MOD_TEXTCOL. The client then draws the text in the background
// colour and lets this paint the real colours straight away, so coloured
// text never shows white for a moment.

#import "../station_module.asm"

* = AREA_LOW

// Zero page ($50-$5F is ours; only used outside the interrupt)
.label p        = ZP+0          // the run being read
.label q        = ZP+2          // where it goes in colour RAM
.label cnt      = ZP+4          // runs left
.label rows     = ZP+5          // rows of the box left (painting the text colour)
.label rowno    = ZP+6          // the row being painted, from the top of the frame

// --- header ---
header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word runs, AREA_LOW_END        // data area: the run list

init:
        lda MOD_VERSION         // version 3: the client lets us paint it all
        cmp #3
        bcc redraw
        lda #1
        sta MOD_TEXTCOL
        // fall through

// data and redraw paint the colours
data:
redraw:
        lda MOD_COVERED         // help, a picture or "Allow?" is showing
        bne done
        lda MOD_VERSION
        cmp #3
        bcc !+
        jsr base                // the box's text colour first
!:      lda runs
        beq done
        sta cnt
        lda #<(runs+1)
        sta p
        lda #>(runs+1)
        sta p+1
run:
        ldy #0
        lda (p),y               // offset, low byte
        sta q
        iny
        lda (p),y               // offset, high byte (0-3)
        clc
        adc #>COLOR_RAM
        sta q+1
        iny
        lda (p),y               // length
        tax
        beq next                // (never 0, but never 256 either)
        iny
        lda (p),y               // colour
        ldy #0
fill:
        sta (q),y
        iny
        dex
        bne fill
next:
        lda p
        clc
        adc #4
        sta p
        bcc !+
        inc p+1
!:      dec cnt
        bne run
done:
frame:
        rts

stop:
        lda MOD_VERSION
        cmp #3
        bcc done
        lda #0                  // the client draws the text's colour again
        sta MOD_TEXTCOL
        rts

// base: every cell inside the box in the box's text colour, except the
// rows with a line across them (they keep the frame's colour)
base:
        lda L_BW                // a hidden box: nothing
        beq done
        ldx L_BY                // q: the first cell inside the frame
        inx
        lda #0
        sta q+1
        txa                     // q = row * 40 (via 8 + 32) + x + 1
        asl
        asl
        asl
        sta q
        asl
        rol q+1
        asl
        rol q+1
        clc
        adc q
        sta q
        bcc !+
        inc q+1
!:      lda q
        sec                     // + L_BX + 1
        adc L_BX
        sta q
        lda q+1
        adc #>COLOR_RAM
        sta q+1
        lda L_BH
        sec
        sbc #2
        sta rows
        lda #1
        sta rowno
b_row:  lda rowno
        cmp L_BDIV1
        beq b_next
        cmp L_BDIV2
        beq b_next
        ldy L_BW
        dey
        dey
        dey
        lda L_BTEXT
!:      sta (q),y
        dey
        bpl !-
b_next: lda q
        clc
        adc #40
        sta q
        bcc !+
        inc q+1
!:      inc rowno
        dec rows
        bne b_row
        rts

key:
        clc                     // every key is the client's
        rts

runs:   .byte 0                 // no runs until the server sends some

.errorif * > AREA_LOW_END, "The module does not fit in its area"
