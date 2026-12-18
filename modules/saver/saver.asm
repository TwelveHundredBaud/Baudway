// saver.asm - the screen saver, a Baudway module (KickAssembler)
//
// A logo bouncing around a black screen, DVD-player style, changing colour
// at each edge (or all the time). The server sends it when a visitor has
// been idle for their profile's screen saver time (site.toml [saver] for
// guests), with the logo as data (it makes the sprites from site.toml's
// [saver] logo, a PNG: station_saver.py), and removes it again as soon as
// anything comes from the C64. Any key here sends "MOD SAVER END".
// It only runs for visitors who allowed modules.
//
// Build it into pages/_shared/modules:
//     cd modules/saver
//     java -jar KickAss.jar saver.asm -o ../../pages/_shared/modules/saver.prg
//
// It leaves the screen and colour memory alone (the page is still there
// under the black: an invalid graphics mode shows black but sprites still
// show), and puts back every VIC register and sprite pointer it changed.
//
// Data area (the server's), at LOGO:
//   +0 sprites (0-8; 0: just black)   +1 colour mode (0 at each edge, 1 always)
//   +2 the logo's width (2 bytes)     +4 its height
//   +5 x offset of each sprite (8)    +13 y offset of each sprite (8)
//   +64 the sprite shapes, 64 bytes each

#import "../station_module.asm"
.encoding "ascii"               // (REQUEST sends ASCII)

* = AREA_VIC                    // the shapes must be where the VIC chip sees them

.label LOGO     = AREA_VIC + $240   // the data area (shapes from LOGO + 64)
.label L_N      = LOGO+0
.label L_MODE   = LOGO+1
.label L_W      = LOGO+2
.label L_H      = LOGO+4
.label L_X      = LOGO+5
.label L_Y      = LOGO+13
.label SHAPES   = LOGO+64
.label VIC      = $d000
.label XMIN     = 24            // the text area's top left, in sprite coordinates
.label YMIN     = 50

header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word LOGO, AREA_VIC_END        // data area: the logo

// ---------------------------------------------------------------
init:
        ldx #$2e                // the VIC's registers and the sprite pointers
!:      lda VIC,x
        sta save_vic,x
        dex
        bpl !-
        ldx #7
!:      lda SPRITE_PTRS,x
        sta save_ptr,x
        dex
        bpl !-
        lda VIC+$11             // ECM and bitmap mode together: an invalid mode,
        ora #$70                // black (sprites still show); the display on
        sta VIC+$11
        lda #0
        sta VIC+$20             // black border
        sta VIC+$15             // no sprites until they're placed
        sta VIC+$17             // not expanded, hires, in front
        sta VIC+$1b
        sta VIC+$1c
        sta VIC+$1d
        sta hue
        sta ticks
        lda #1
        sta dx
        sta dy
        lda #<(XMIN + 320)      // the right and bottom edges: 320 - width,
        sec                     // 200 - height (16 bits for x)
        sbc L_W
        sta xmax
        lda #>(XMIN + 320)
        sbc L_W+1
        sta xmax+1
        lda #YMIN + 200
        sec
        sbc L_H
        sta ymax
        lda #XMIN + 60          // somewhere away from the corners
        sta xpos
        lda #0
        sta xpos+1
        lda #YMIN + 40
        sta ypos
        ldx L_N                 // nothing to show: just black
        beq done
        cpx #9
        bcs done
        lda #0
!:      sec                     // the sprites on, their shapes
        rol
        dex
        bne !-
        sta on
        ldx L_N
        dex
!:      txa
        clc
        adc #(SHAPES - $4000) / 64
        sta SPRITE_PTRS,x
        dex
        bpl !-
        jsr place
        lda on
        sta VIC+$15
done:
data:
redraw:
        rts

// key: any key wakes the screen: the server takes the module away
key:
        ldx #<wake
        ldy #>wake
        jsr REQUEST
        sec                     // (the key does nothing else)
        rts

// ---------------------------------------------------------------
// frame: one pixel along each way; at an edge, turn round (a new colour)
frame:
        lda on
        beq done
        lda dx                  // x: 9 bits
        bmi fx_left
        inc xpos
        bne !+
        inc xpos+1
!:      lda xpos+1
        cmp xmax+1
        bcc fx_y
        lda xpos
        cmp xmax
        bcc fx_y
        lda #$ff
        sta dx
        jsr bounce
        jmp fx_y
fx_left:
        lda xpos
        bne !+
        dec xpos+1
!:      dec xpos
        lda xpos+1
        bne fx_y
        lda xpos
        cmp #XMIN+1
        bcs fx_y
        lda #1
        sta dx
        jsr bounce
fx_y:
        lda dy                  // y: 8 bits
        bmi fy_up
        inc ypos
        lda ypos
        cmp ymax
        bcc fy_done
        lda #$ff
        sta dy
        jsr bounce
        jmp fy_done
fy_up:
        dec ypos
        lda ypos
        cmp #YMIN+1
        bcs fy_done
        lda #1
        sta dy
        jsr bounce
fy_done:
        lda L_MODE              // mode 1: the colour changes all the time
        beq place
        inc ticks
        lda ticks
        and #15
        bne place
        jsr next_hue
        // fall through

// place: the sprites where the logo is, in its colour
place:
        lda #0
        sta msb
        ldx #0
pl_loop:
        txa
        asl
        tay
        lda xpos
        clc
        adc L_X,x
        sta VIC,y
        lda xpos+1
        adc #0
        beq !+
        lda bits,x              // x over 255: the sprite's bit in $D010
        ora msb
        sta msb
!:      lda ypos
        clc
        adc L_Y,x
        sta VIC+1,y
        ldy hue
        lda colours,y
        sta VIC+$27,x
        inx
        cpx L_N
        bne pl_loop
        lda msb
        sta VIC+$10
        rts

bounce:
        lda L_MODE              // (mode 1 changes colour anyway)
        bne nh_done
next_hue:
        ldy hue
        iny
        cpy #colours_end - colours
        bcc !+
        ldy #0
!:      sty hue
nh_done:
        rts

// ---------------------------------------------------------------
// stop: the VIC as it was (not its interrupt or read-only registers)
stop:
        lda #0
        sta on
        ldx #$10                // positions and their 9th bits
!:      lda save_vic,x
        sta VIC,x
        dex
        bpl !-
        ldx #restore_end - restore - 1
!:      ldy restore,x
        lda save_vic,y
        sta VIC,y
        dex
        bpl !-
        ldx #7
!:      lda save_ptr,x
        sta SPRITE_PTRS,x
        dex
        bpl !-
        rts

wake:       .text "SAVER END"
            .byte 0
restore:    .byte $11, $15, $17, $1b, $1c, $1d, $20, $25, $26
            .byte $27, $28, $29, $2a, $2b, $2c, $2d, $2e
restore_end:
bits:       .byte 1, 2, 4, 8, 16, 32, 64, 128
colours:    .byte 1, 7, 3, 13, 14, 10, 4, 5, 8, 15, 2, 12
colours_end:

on:         .byte 0             // the sprites to show (0: none yet, or stopped)
xpos:       .word 0
ypos:       .byte 0
xmax:       .word 0
ymax:       .byte 0
dx:         .byte 0             // +1 or -1 ($ff)
dy:         .byte 0
hue:        .byte 0
ticks:      .byte 0
msb:        .byte 0
save_vic:   .fill $2f, 0
save_ptr:   .fill 8, 0

.errorif * > LOGO, "The saver's code has grown into its data area"
