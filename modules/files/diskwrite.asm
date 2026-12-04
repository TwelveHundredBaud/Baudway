// diskwrite.asm - writes a .d64 disk image to a real disk (SimpleNet module)
//
// The Files page (pages/36-files) sends this with the job: the drive, the
// format command ("N0:NAME,ID": the image's own name and ID, so the copy
// matches it), and where the progress bar is. It formats the disk, then
// asks the server for the image's sectors a batch at a time (each batch
// checked; sectors the image doesn't use are left out) and writes each with
// the drive's block commands: "B-P 2 0", 256 bytes into buffer 2, then
// "U2 2 0 track sector". RUN/STOP stops.
//
//     cd modules/files
//     java -jar KickAss.jar diskwrite.asm -o ../../pages/50-files/diskwrite.prg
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

.label rec = zsum               // a record in the batch (zsum is only used while
                                // a frame moves; records are written between)

// the job (JOB, from the server)
//   +0 2: go   +1 drive   +2 bar x  +3 bar y  +4 bar width
//   +5 batches (2)   +7 format (0/1)   +8 its length, +9 "N0:NAME,ID"

init:
stop:
frame:
redraw:
        rts
key:    clc
        rts

data:
        lda JOB
        cmp #2
        beq !+
        rts
!:      lda #0
        sta JOB
        sta rsmall
        sta batch
        sta batch+1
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
        jsr xf_start
        jsr open_cmd
        bcc !+
        lda #<txt_nodrive
        ldx #>txt_nodrive
        jmp finish
!:      lda JOB+7               // format with the image's name and ID
        beq dw_open
        ldy JOB+8
        lda #0
        sta JOB+9,y
        lda #<(JOB+9)
        sta zp
        lda #>(JOB+9)
        sta zp+1
        jsr send_cmd
        jsr read_status         // (waits until the format is done)
        cmp #20
        bcc dw_open
        jmp dw_drive
dw_open:
        lda #$23                // "#": a buffer in the drive, as file 2
        sta fname
        lda #1
        sta fnlen
        jsr open_file
        bcc !+
        jmp dw_drive_nofile
!:      jsr bar_init

dw_loop:
        lda batch
        sta reqbuf
        lda batch+1
        sta reqbuf+1
        lda #$52                // 'R'
        ldx #2
        jsr ask
        bcc !+
        jmp dw_comm
!:      lda rtype
        cmp #$5a                // 'Z': all written
        bne !+
        jmp dw_done
!:      cmp #$43                // 'C'
        beq !+
        jmp dw_comm
!:      lda BUF                 // (the right batch?)
        cmp batch
        bne dw_loop
        lda BUF+1
        cmp batch+1
        bne dw_loop
        lda zlen                // the records: (length - 2) / 258
        sec
        sbc #2
        sta zcnt
        lda zlen+1
        sbc #0
        sta zcnt+1
        lda #<(BUF+2)
        sta rec
        lda #>(BUF+2)
        sta rec+1
dw_rec: lda zcnt
        ora zcnt+1
        bne !+
        jmp dw_next
!:      lda #<cmd_bp            // "B-P 2 0": write from the buffer's start
        sta zp
        lda #>cmd_bp
        sta zp+1
        jsr send_cmd
        ldx #2                  // the 256 bytes
        jsr CHKOUT
        lda rec
        clc
        adc #2
        sta zbuf
        lda rec+1
        adc #0
        sta zbuf+1
        ldy #0
!:      lda (zbuf),y
        jsr CHROUT
        iny
        bne !-
        jsr CLRCHN
        ldx #7                  // "U2 2 0 t s" (the numbers after "U2 2 0 ")
        ldy #0
        lda (rec),y
        jsr put_num
        lda #$20
        sta cmd_u2,x
        inx
        ldy #1
        lda (rec),y
        jsr put_num
        lda #0
        sta cmd_u2,x
        lda #<cmd_u2
        sta zp
        lda #>cmd_u2
        sta zp+1
        jsr send_cmd
        jsr read_status
        cmp #20
        bcc !+
        jmp dw_drive
!:      lda rec                 // the next record
        clc
        adc #<258
        sta rec
        lda rec+1
        adc #>258
        sta rec+1
        lda zcnt
        sec
        sbc #<258
        sta zcnt
        lda zcnt+1
        sbc #>258
        sta zcnt+1
        bcs !+
        lda #0                  // (a short last record: done with the batch)
        sta zcnt
        sta zcnt+1
!:      lda STKEY
        cmp #$7f
        bne !+
        lda #1
        sta stopped
        jmp dw_comm
!:      jmp dw_rec
dw_next:
        inc batch
        bne !+
        inc batch+1
!:      jsr bar_step
        jmp dw_loop

dw_comm:                        // no answer (or RUN/STOP)
        lda #2
        jsr CLOSE
        lda #<txt_out
        ldx #>txt_out
        ldy stopped
        beq finish
        lda #<txt_stop
        ldx #>txt_stop
        jmp finish
dw_drive:                       // the drive said no (write protected...)
        lda #2
        jsr CLOSE
dw_drive_nofile:
        lda #<status
        ldx #>status
        jmp finish
dw_done:
        lda #2
        jsr CLOSE
        lda #<cmd_i
        sta zp
        lda #>cmd_i
        sta zp+1
        jsr send_cmd            // "I0": the drive reads the new BAM
        jsr read_status
        lda #<status
        ldx #>status

// finish: A/X = the message for the server
finish:
        sta zp
        stx zp+1
        lda #15
        jsr CLOSE
        jsr send_end
        ldx #<txt_end
        ldy #>txt_end
        jmp REQUEST             // "MOD XF END": the page shows how it went

// put_num: A (0-255) as decimal at cmd_u2,x
put_num:
        ldy #0
        cmp #100
        bcc pn_10
!:      cmp #100
        bcc !+
        sbc #100
        iny
        bne !-
!:      pha
        tya
        ora #$30
        sta cmd_u2,x
        inx
        pla
        ldy #0
        jmp pn_t
pn_10:  cmp #10
        bcc pn_1
pn_t:   cmp #10
        bcc !+
        sbc #10
        iny
        bne pn_t
!:      pha
        tya
        ora #$30
        sta cmd_u2,x
        inx
        pla
pn_1:   ora #$30
        sta cmd_u2,x
        inx
        rts

batch:  .word 0
cmd_bp: .text "B-P 2 0"
        .byte 0
cmd_u2: .text "U2 2 0 "
        .fill 10, 0
cmd_i:  .text "I0"
        .byte 0

        .errorif * > JOB, "The code has grown into the job at $87C0"
