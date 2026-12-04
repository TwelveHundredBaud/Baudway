// colortext.asm - coloured page text for SimpleNet (KickAssembler)
//
// The server can colour parts of the page text (the £ codes in
// simplenet_text.py), but the client draws all text in the box's one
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

#import "../simplenet_module.asm"

* = AREA_LOW

// Zero page ($50-$5F is ours; only used outside the interrupt)
.label p        = ZP+0          // the run being read
.label q        = ZP+2          // where it goes in colour RAM
.label cnt      = ZP+4          // runs left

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

// init, data and redraw all paint the runs
init:
data:
redraw:
        lda MOD_COVERED         // help, a picture or "Allow?" is showing
        bne done
        lda runs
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
stop:
frame:
        rts

key:
        clc                     // every key is the client's
        rts

runs:   .byte 0                 // no runs until the server sends some

.errorif * > AREA_LOW_END, "The module does not fit in its area"
