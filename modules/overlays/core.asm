// core.asm - the overlay example: a module that swaps code in and out
//
// The core stays loaded; its slot ($9000-$9FFF, see overlay.asm) holds one
// overlay at a time. Press 1 or 2 and the core asks the server for that
// overlay (REQUEST "LOAD 1"); the page's app answers with
// ctx.module_overlay("overlay1.prg"); when it has arrived, the data hook
// starts it. This is how a game can be bigger than its memory: the combat
// code in the slot while you fight, the map code while you walk.
//
// The rule that keeps it safe: frame (the interrupt) only calls the slot
// while `ready` is set, and the key code clears it BEFORE asking for new
// code. The new bytes arrive while the old code is no longer used, and
// `ready` is set again only once they're all there.
//
// Build (KickAssembler), into the example page's folder:
//     cd modules/overlays
//     java -jar KickAss.jar core.asm -o ../../pages/48-examples/49-overlays/core.prg
//     java -jar KickAss.jar overlay1.asm -o ../../pages/48-examples/49-overlays/overlay1.prg
//     java -jar KickAss.jar overlay2.asm -o ../../pages/48-examples/49-overlays/overlay2.prg

#import "../simplenet_module.asm"
#import "overlay.asm"

* = AREA_HIGH

.label ready    = ZP+0          // nonzero: the slot holds a whole overlay
.label border   = ZP+1          // the border colour at the start (put back)

header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word SLOT, SLOT_END            // (the data area: the slot)

init:
        lda #0
        sta ready
        lda $d020
        sta border
        rts

frame:
        lda ready
        beq !+
        lda MOD_COVERED         // help or a picture is showing: hands off
        bne !+
        jmp OV_FRAME
!:      rts

redraw:
        lda ready
        beq !-
        jmp OV_REDRAW

key:
        cmp #$31                // 1
        beq !+
        cmp #$32                // 2
        beq !+
        clc                     // not ours
        rts
!:      sta load_txt+5          // "LOAD 1" / "LOAD 2"
        jsr unload              // the slot is no longer used from here on
        ldx #<load_txt
        ldy #>load_txt
        jsr REQUEST             // the reply brings the overlay (a 'D' block)
        sec
        rts

// data: X/Y = where the block went. The overlay is all there now.
data:
        cpx #<SLOT
        bne !+
        cpy #>SLOT
        bne !+
        jsr OV_START
        lda #1
        sta ready
!:      rts

stop:
        jsr unload
        lda border
        sta $d020
        rts

// unload: stop using the slot (the overlay tidies up first)
unload:
        lda ready
        beq !+
        lda #0
        sta ready
        jmp OV_STOP
!:      rts

.encoding "ascii"
load_txt:
        .text "LOAD 1"
        .byte 0

.errorif * > SLOT, "The core has grown into the slot"
