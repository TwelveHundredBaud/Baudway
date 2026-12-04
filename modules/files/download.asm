// download.asm - saves a file from the Files page to a disk (SimpleNet module)
//
// The Files page (pages/36-files) sends this with the job: the drive, the
// name to save under (the DOS open string, "0:NAME,P,W"), the size, and
// where the progress bar is. It opens the file, asks the server for the
// file 6 KB at a time (each checked), writes each piece and asks for the
// next; RUN/STOP stops. The drive's last message goes back to the server.
//
//     cd modules/files
//     java -jar KickAss.jar download.asm -o ../../pages/50-files/download.prg
#import "../simplenet_module.asm"

        * = AREA_HIGH
        .byte $53,$4e,$4d,$31   // "SNM1"
        jmp init
        jmp stop
        jmp frame
        jmp key
        jmp data
        jmp redraw
        .word JOB, BUF_END

#import "xfer.asm"

// the job (JOB, from the server)
//   +0 1: go     +1 drive      +2 bar x  +3 bar y  +4 bar width
//   +5 chunks (2)  +7 size (3)  +10 replace (0/1)
//   +11 open string length, +12 the string ("0:NAME,P,W")
//   +36 scratch string length, +37 the string ("S0:NAME")

init:
stop:
frame:
redraw:
        rts
key:    clc
        rts

data:
        lda JOB
        cmp #1
        beq !+
        rts
!:      lda #0
        sta JOB
        lda JOB+1
        sta device
        lda JOB+2
        sta bar_x
        lda JOB+3
        sta bar_y
        lda JOB+4
        sta bar_w
        lda JOB+5
        sta chunks
        lda JOB+6
        sta chunks+1
        lda #0
        sta rsmall
        sta offset
        sta offset+1
        sta offset+2
        jsr xf_start
        jsr open_cmd
        bcc !+
        lda #<txt_nodrive
        ldx #>txt_nodrive
        jmp finish_nofile
!:      lda JOB+10              // replace: scratch the old one first
        beq !+
        ldy JOB+36
        lda #0
        sta JOB+37,y
        lda #<(JOB+37)
        sta zp
        lda #>(JOB+37)
        sta zp+1
        jsr send_cmd
        jsr read_status
!:      ldx JOB+11              // the open string
        stx fnlen
        dex
!:      lda JOB+12,x
        sta fname,x
        dex
        bpl !-
        jsr open_file
        bcc !+
        lda #<status
        ldx #>status
        jmp finish_nofile
!:      jsr bar_init

dl_loop:
        lda offset              // all of it? (offset >= size: carry set)
        cmp JOB+7
        lda offset+1
        sbc JOB+8
        lda offset+2
        sbc JOB+9
        bcc dl_ask
        jmp dl_done
dl_ask: lda offset
        sta reqbuf
        lda offset+1
        sta reqbuf+1
        lda offset+2
        sta reqbuf+2
        lda #$47                // 'G'
        ldx #3
        jsr ask
        bcc !+
        jmp dl_comm
!:      lda rtype
        cmp #$5a                // 'Z': past the end
        bne !+
        jmp dl_done
!:      cmp #$43                // 'C'
        beq !+
        jmp dl_comm
!:
        lda BUF                 // (the right piece?)
        cmp offset
        bne dl_ask
        lda BUF+1
        cmp offset+1
        bne dl_ask
        lda zlen                // n = length - 3
        sec
        sbc #3
        sta zcnt
        lda zlen+1
        sbc #0
        sta zcnt+1
        lda zcnt                // offset += n
        clc
        adc offset
        sta offset
        lda zcnt+1
        adc offset+1
        sta offset+1
        bcc !+
        inc offset+2
!:      ldx #2                  // write it
        jsr CHKOUT
        lda #<(BUF+3)
        sta zbuf
        lda #>(BUF+3)
        sta zbuf+1
        ldy #0
dl_w:   lda zcnt
        ora zcnt+1
        beq dl_wd
        lda (zbuf),y
        jsr CHROUT
        inc zbuf
        bne !+
        inc zbuf+1
!:      lda zcnt
        bne !+
        dec zcnt+1
!:      dec zcnt
        jmp dl_w
dl_wd:  jsr CLRCHN
        jsr read_status
        cmp #20
        bcs dl_drive
        jsr bar_step
        lda STKEY
        cmp #$7f
        beq !+
        jmp dl_loop
!:
        lda #1
        sta stopped

dl_comm:                        // no answer (or RUN/STOP)
        lda #2
        jsr CLOSE
        lda #<txt_out
        ldx #>txt_out
        ldy stopped
        beq finish_nofile
        lda #<txt_stop
        ldx #>txt_stop
        jmp finish_nofile
dl_drive:                       // the drive said no (disk full...)
        lda #2
        jsr CLOSE
        lda #<status
        ldx #>status
        jmp finish_nofile
dl_done:
        lda #2
        jsr CLOSE
        jsr read_status
        lda #<status
        ldx #>status

// finish_nofile: A/X = the message for the server; closes the command
// channel, sends 'E', gives the modem back and tells the page
finish_nofile:
        sta zp
        stx zp+1
        lda #15
        jsr CLOSE
        jsr send_end
        ldx #<txt_end
        ldy #>txt_end
        jmp REQUEST             // "MOD XF END": the page shows how it went

offset:  .byte 0, 0, 0

        .errorif * > JOB, "The code has grown into the job at $87C0"
