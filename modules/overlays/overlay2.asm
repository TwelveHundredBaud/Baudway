// overlay2.asm - another overlay for the example: a spinning character in
// the top-right corner of the screen. See core.asm.
#import "../simplenet_module.asm"
#import "overlay.asm"

* = SLOT
        jmp frame
        jmp start
        jmp redraw
        jmp stop

.label ticks = ZP+2
.label SPOT  = SCREEN + 39

start:
        lda #0
        sta ticks
redraw:
        lda #1                  // white
        sta SPOT + SCREEN_TO_COLOR
        rts

frame:
        inc ticks
        lda ticks
        lsr
        lsr
        lsr                     // a new character every 8 frames
        and #3
        tax
        lda spin,x
        sta SPOT
        rts

stop:
        lda #$20                // a space where it was
        sta SPOT
        rts

spin:   .byte $2e, $0f, $4f, $0f        // . o O o (screen codes)

.errorif * > SLOT_END, "The overlay doesn't fit in the slot"
