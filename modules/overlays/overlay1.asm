// overlay1.asm - an overlay for the example: the border changes colour.
// See core.asm. Built for the slot; the server puts it there.
#import "../simplenet_module.asm"
#import "overlay.asm"

* = SLOT
        jmp frame
        jmp start
        jmp redraw
        jmp stop

.label ticks = ZP+2

start:
        lda #0
        sta ticks
redraw:
        rts

frame:
        inc ticks
        lda ticks
        and #15                 // every 16 frames
        bne !+
        inc $d020
!:      rts

stop:
        rts

.errorif * > SLOT_END, "The overlay doesn't fit in the slot"
