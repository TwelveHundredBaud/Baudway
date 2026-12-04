// sampleplayer.asm - SimpleNet module: plays sampled sounds (KickAssembler)
//
//     cd modules/sampleplayer
//     java -jar KickAss.jar sampleplayer.asm -o ../../pages/_shared/modules/sampleplayer.prg
// It reads the modem itself; init takes the modem's address from the client
// (MOD_ACIA), so the same build works whatever address the client was built for.
//
// Keys 1-9 play sample 1-9, 0 stops. A level meter shows what is playing.
// The server converts the page's WAV files into a sample bank and puts it in
// this module's data area (page.toml):
//
//     music = "none"                  # page music would fight over the volume
//     [module]
//     file = "sampleplayer.prg"
//     [module.samples]
//     files = ["boom.wav", "hello.wav"]   # keys 1, 2, ...
//     rate = 5000                     # samples per second (4500-8000)
//     meter = { x = 12, y = 16, color = "light_green" }   # 16 cells; leave
//                                     # out for no meter
//
// How it plays: 4-bit samples go into the SID volume register ($D418), one
// per CIA 2 timer interrupt (an NMI). The modem also interrupts through the
// NMI, so while a sound plays this module takes over the NMI (NMI_ON) and
// its handler serves both: it loops until a pass finds no modem byte,
// otherwise the shared line could stay low and go quiet. A timer NMI can
// also arrive while the handler is still busy, so a flag (in_rx) keeps the
// two from both taking the same modem byte. About 80 cycles per sample: at
// 5000 per second that is 40% of the C64's time while a sound plays.
//
// Reading the ACIA's status can swallow the interrupt of a byte arriving at
// that moment (see the client's nmi_handler). While a sound plays, every
// timer NMI looks at the ACIA anyway, so such a byte is taken at the next
// sample: at 4500 or more per second (every 222 us or sooner) that is before
// the next byte can arrive (every 260 us at 38400 baud). When the sound ends
// the timer keeps running (looking at the modem, playing nothing) until the
// next frame, which gives the NMI back to the client (its own handler reads
// the status only right after a byte's interrupt, so it has no such race).
// So between sounds the player costs nothing.
// The bank can use the rest of the picture area, about 9.5 KB: almost
// 4 seconds of sound at 5000 per second (2 samples per byte).
//
// Sample bank (built by the server, see simplenet_modules.py):
//   +0 count, +1 meter x, +2 meter y, +3 meter on (0/1), +4 meter colour,
//   then per sample: start (2), end (2), CIA timer value (2), then the data:
//   two samples per byte, high nibble first.

#import "../simplenet_module.asm"

* = AREA_PICTURE                // $5800: pages with a full-screen picture can't have it

// Zero page (the sample pointer is the operand of nm_byte, for speed)
.label send     = ZP+2          // nmi: end of the sample
.label half     = ZP+4          // nmi: 0 = high nibble next, $80 = low nibble next
.label in_rx    = ZP+5          // nmi: busy moving a modem byte
.label playing  = ZP+6          // nmi/key: 1 while a sample plays
.label held     = ZP+7          // 1 while the NMI is ours (from play to the next frame after)
.label shown    = ZP+8          // frame: meter level on screen (0-16)
.label mptr     = ZP+10         // frame/redraw: meter position on the screen
.label kidx     = ZP+12         // key: sample offset in the bank

.label BANK_COUNT  = bank+0
.label METER_X     = bank+1
.label METER_Y     = bank+2
.label METER_ON    = bank+3
.label METER_COLOR = bank+4
.label BANK_LIST   = bank+5

header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word bank, AREA_PICTURE_END    // data area: the rest of the picture area

// ---------------------------------------------------------------
init:
        lda MOD_ACIA+1          // where the modem is (the client says: $DF80,
        sta nm_st1+2            // $DF00 or $DE00), into the three reads below
        sta nm_st2+2
        sta nm_data+2
        lda MOD_ACIA
        sta nm_data+1
        ora #1                  // (status is one above; the address is even)
        sta nm_st1+1
        sta nm_st2+1
        lda #0
        sta playing
        sta shown
        sta in_rx
        sta held
        jsr timer_off           // (the client keeps the NMI until a sound plays)
        // fall through

// redraw: the meter, all cells off
redraw:
        lda METER_ON
        beq rd_done
        ldx METER_Y             // mptr = SCREEN + y * 40 + x
        lda #0
        sta mptr+1
        txa
        asl
        asl
        adc METER_Y             // y * 5 (y < 25: no carry)
        asl
        rol mptr+1
        asl
        rol mptr+1
        asl
        rol mptr+1              // y * 40
        adc METER_X
        sta mptr
        lda mptr+1
        adc #>SCREEN
        sta mptr+1
        lda MOD_COVERED         // (covered: just remember where)
        bne rd_done
        lda #0
        sta shown
        ldy #15
!:      lda #$2e                // "." = off
        sta (mptr),y
        dey
        bpl !-
        lda mptr+1              // and the colours
        pha
        clc
        adc #>SCREEN_TO_COLOR
        sta mptr+1
        ldy #15
        lda METER_COLOR
!:      sta (mptr),y
        dey
        bpl !-
        pla
        sta mptr+1
rd_done:
        rts

// ---------------------------------------------------------------
// stop: timer and NMI back, SID quiet, meter gone
stop:
        jsr halt                // (gives the NMI back)
        lda METER_ON
        beq !++
        lda MOD_COVERED
        bne !++
        ldy #15
        lda #$20
!:      sta (mptr),y
        dey
        bpl !-
!:      rts

// data: the server sent a new bank
data:
        jsr halt
        jmp redraw

// ---------------------------------------------------------------
// key: 1-9 play, 0 stops
key:
        cmp #$30                // 0
        bne !+
        jsr halt
        sec
        rts
!:      sec
        sbc #$31                // 1 -> 0
        cmp BANK_COUNT
        bcc play
        clc                     // not ours
        rts

play:                           // A = sample number
        sta kidx
        jsr halt
        lda kidx                // offset = number * 6
        asl
        sta kidx
        asl
        adc kidx
        tax
        lda BANK_LIST+0,x
        sta nm_byte+1
        lda BANK_LIST+1,x
        sta nm_byte+2
        lda BANK_LIST+2,x
        sta send
        lda BANK_LIST+3,x
        sta send+1
        lda BANK_LIST+4,x
        sta $dd04               // CIA 2 timer A: one sample per run-out
        lda BANK_LIST+5,x
        sta $dd05
        ldx #14                 // all three voices to a steady level, so the
!:      lda #$00                // volume register is heard on every SID
        sta $d405,x
        lda #$f0
        sta $d406,x
        lda #$49                // pulse + test + gate
        sta $d404,x
        txa
        sec
        sbc #7
        tax
        bpl !-
        lda #0
        sta $d417               // no filter
        sta half
        lda #1
        sta playing
        sta held
        ldx #<nmi               // every NMI comes to us while it plays
        ldy #>nmi
        jsr NMI_ON
        lda #$81                // timer A interrupts on
        sta $dd0d
        lda #$11                // load the value and start, repeating
        sta $dd0e
        sec
        rts

// halt: stop playing, voices off, the NMI back to the client
halt:
        lda #0
        sta playing
        jsr give_back
        lda #0
        ldx #14
!:      sta $d404,x
        dex
        bpl !-
        lda #$0f                // volume back up for the client's sound effects
        sta $d418
        rts

// give_back: timer off (its interrupt acknowledged, so the shared line is
// free), then the NMI back to the client
give_back:
        jsr timer_off
        lda #0
        sta held
        jmp NMI_OFF

timer_off:
        lda #$7f                // CIA 2 interrupts off
        sta $dd0d
        lda #0
        sta $dd0e               // timer A stopped
        lda $dd0d               // clear anything pending
        rts

// ---------------------------------------------------------------
// frame: level meter (from the interrupt)
frame:
        lda playing             // a sound has ended: the NMI back to the client
        bne !+
        lda held
        beq !+
        jsr give_back
!:      lda METER_ON
        beq fr_done
        lda MOD_COVERED
        bne fr_done
        lda playing             // level: the sample playing right now
        beq fr_up               // (A = 0)
        lda nm_byte+1
        sta fr_byte+1
        lda nm_byte+2
        sta fr_byte+2
fr_byte:
        lda $ffff
        lsr
        lsr
        lsr
        lsr                     // 0-15, silence is about 8
        cmp #8
        bcs !+
        eor #$0f                // 0-7 -> 15-8: as loud as the other way
!:      sec
        sbc #8                  // 0-7
fr_up:  asl                     // 0-14
        beq fr_cmp
        adc #2                  // sound: 4-16 cells
fr_cmp: cmp shown               // rise at once, fall one cell per frame
        bcs fr_set
        lda shown
        beq fr_set
        sec
        sbc #1
fr_set: sta shown
        ldy #15
fr_cell:
        lda #$a0                // lit: a solid block
        cpy shown
        bcc !+
        lda #$2e                // off: "."
!:      sta (mptr),y
        dey
        bpl fr_cell
fr_done:
        rts

// ---------------------------------------------------------------
// nmi: one sample per timer event, modem bytes to the client.
// Loops until a pass finds no modem byte, so no interrupt is lost.
nmi:
        pha
nm_pass:
        lda $dd0d               // acknowledge CIA 2; bit 0 = timer A ran out
        lsr
        bcc nm_modem
        lda playing             // ended (the timer runs on until the next
        beq nm_modem            // frame, looking at the modem)
nm_byte:
        lda $ffff               // the sample byte (address set by play)
        bit half
        bmi nm_low
        lsr                     // high nibble first
        lsr
        lsr
        lsr
        sta $d418
        lda #$80
        sta half
        bne nm_modem
nm_low:
        and #$0f
        sta $d418
        lda #0
        sta half
        inc nm_byte+1           // next byte
        bne !+
        inc nm_byte+2
!:      lda nm_byte+1           // at the end?
        cmp send
        lda nm_byte+2
        sbc send+1
        bcc nm_modem
        lda #0
        sta playing             // (the timer runs on: see frame)
nm_modem:
nm_st1: lda ACIA_STATUS         // a byte from the modem? (address set in init)
        and #$08
        beq nm_out              // no (the usual case): done
        lda in_rx               // a handler we interrupted is taking it
        bne nm_out              // (it looks again afterwards)
        inc in_rx
nm_st2: lda ACIA_STATUS         // still there? (a handler interrupting us may have taken it)
        and #$08
        beq nm_rel
        txa
        pha
nm_data: lda ACIA_DATA          // into the client's buffer
        ldx RX_HEAD
        sta RX_BUF,x
        inc RX_HEAD
        pla
        tax
nm_rel: dec in_rx
        jmp nm_pass             // look at everything again
nm_out:
        pla
        rti

// The server's sample bank goes here, up to $7FFF
bank:
.errorif bank > AREA_PICTURE + $0400, "The player has grown: check page sizes"
