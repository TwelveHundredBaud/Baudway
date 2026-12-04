// template.asm - a SimpleNet module to start from (KickAssembler)
//
// Copy this folder to a new one next to it (modules/mymodule/), rename the
// file, then build it into the page folder (or pages/_shared/modules):
//     cd modules/mymodule
//     java -jar KickAss.jar mymodule.asm -o ../../pages/_shared/modules/mymodule.prg
// A module that reads the modem itself (ACIA_DATA, ACIA_STATUS) takes the
// address from the client in init: see "Reading the modem" in simplenet_module.asm.
// and add to the page's page.toml:
//     [module]
//     file = "mymodule.prg"
//     # keep = true      # stay loaded on the next pages too, while they leave
//     #                  # its area free (the server checks); default: this page only
//
// This example puts a pulsing dot in the top-right corner of the
// screen (frame hook) and changes its colour when you press C (key hook).
// Delete what you don't need, keep the header.

#import "../simplenet_module.asm"

* = AREA_LOW                    // where it runs: pick one of the AREA_ labels
                                // (see simplenet_module.asm), or an address
                                // further inside one

// Zero page ($50-$5F is yours)
.label ticks    = ZP+0          // frame hook only
.label color    = ZP+1

.label SPOT     = SCREEN + 39   // top-right corner

// --- header: keep this exactly in this order ---
header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word 0, 0                      // data area (none here)

// init: once, after the visitor allowed the module
init:
        lda #0
        sta ticks
        lda #1                  // white
        sta color
        // fall through: draw our things

// redraw: the client has drawn the page again
redraw:
        lda color
        sta SPOT + SCREEN_TO_COLOR
        rts

// frame: every frame, from the interrupt
frame:
        lda MOD_COVERED         // help or a picture is showing: hands off
        bne done
        inc ticks
        lda ticks
        lsr
        lsr
        lsr                     // a new character every 8 frames
        and #3
        tax
        lda spin,x
        sta SPOT
done:   rts

// key: A = key. Carry set = used, carry clear = the client gets it.
key:
        cmp #$43                // C
        bne !+
        inc color
        lda color
        and #15
        sta color
        jsr redraw
        sec
        rts
!:      clc
        rts

// stop: before removal. Put back what you changed.
stop:
        lda #$20                // a space where our character was
        sta SPOT
        rts

// data: a 'D' block arrived (X/Y = address, A = length). Not used here.
data:
        rts

spin:   .byte $2e, $0f, $4f, $0f        // . o O o (screen codes)

.errorif * > AREA_LOW_END, "The module does not fit in its area"
