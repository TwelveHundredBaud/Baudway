// upload.asm - sends a file from a disk to the Files page (SimpleNet module)
//
// The Files page (pages/36-files) sends this with the job: the drive and
// the file's name (as a program, "0:NAME,P,R"; if the drive says it isn't
// one, as a sequential file, "0:NAME,S,R"). It reads the file 6 KB at a
// time and sends each piece (checked; the server answers with how much it
// has), the last one marked. RUN/STOP stops. The file waits for a
// moderator's approval before it shows in the Files list.
//
//     cd modules/files
//     java -jar KickAss.jar upload.asm -o ../../pages/50-files/upload.prg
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

.const PIECE = 6000             // bytes per frame

// the job (JOB, from the server)
//   +0 3: go   +1 drive   +2 bar x  +3 bar y  +4 bar width   +5 chunks (2)
//   +7 length, +8 "0:NAME,P,R"   +32 length, +33 "0:NAME,S,R"

init:
stop:
frame:
redraw:
        rts
key:    clc
        rts

data:
        lda JOB
        cmp #3
        beq !+
        rts
!:      lda #0
        sta JOB
        sta offset
        sta offset+1
        sta offset+2
        sta last
        lda #1
        sta rsmall              // (answers into reqbuf: BUF holds the piece)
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
!:      ldx #JOB+7-JOB          // as a program first
        jsr name_from
        jsr open_file
        bcc up_open
        lda drvcode
        cmp #64                 // "file type mismatch": a sequential file
        bne up_nofile
        ldx #JOB+32-JOB
        jsr name_from
        jsr open_file
        bcc up_open
up_nofile:
        lda #<status
        ldx #>status
        jmp finish
up_open:
        jsr bar_init

up_loop:
        lda offset              // the piece's header: its offset
        sta BUF
        lda offset+1
        sta BUF+1
        lda offset+2
        sta BUF+2
        lda #0
        sta zcnt
        sta zcnt+1
        lda #<(BUF+3)
        sta zbuf
        lda #>(BUF+3)
        sta zbuf+1
        ldx #2
        jsr CHKIN
up_read:
        jsr CHRIN
        ldy #0
        sta (zbuf),y
        inc zbuf
        bne !+
        inc zbuf+1
!:      inc zcnt
        bne !+
        inc zcnt+1
!:      jsr READST
        and #$ff                // (the flags from A itself)
        beq !+
        lda #1                  // (end of the file, or a read error: the last piece)
        sta last
        jmp up_got
!:      lda zcnt
        cmp #<PIECE
        bne up_read
        lda zcnt+1
        cmp #>PIECE
        bne up_read
up_got: jsr CLRCHN
        lda #<BUF               // send it: U, or L for the last
        sta pay
        lda #>BUF
        sta pay+1
        lda zcnt
        clc
        adc #3
        sta paylen
        lda zcnt+1
        adc #0
        sta paylen+1
        lda zcnt                // (the offset after it)
        clc
        adc offset
        sta offset
        lda zcnt+1
        adc offset+1
        sta offset+1
        bcc !+
        inc offset+2
!:      lda #$55                // 'U'
        ldy last
        beq !+
        lda #$4c                // 'L'
!:      jsr ask_pay
        bcc !+
        jmp up_comm
!:      lda rtype
        cmp #$58                // 'X': refused (too big)
        bne !+
        ldy zlen                // their reason, after "99,"
        lda #0
        sta reqbuf,y
        lda #<txt_big
        ldx #>txt_big
        jmp up_close
!:      cmp #$41                // 'A'
        beq !+
        jmp up_comm
!:      jsr bar_step
        lda last
        bne up_done
        lda STKEY
        cmp #$7f
        bne !+
        lda #1
        sta stopped
        jmp up_comm
!:      jmp up_loop

up_comm:
        lda #<txt_out
        ldx #>txt_out
        ldy stopped
        beq up_close
        lda #<txt_stop
        ldx #>txt_stop
        jmp up_close
up_done:
        lda #2
        jsr CLOSE
        jsr read_status
        lda #<status
        ldx #>status
        jmp finish
up_close:
        pha
        lda #2
        jsr CLOSE
        pla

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

// name_from: the open string at JOB+X (its length first) into fname
name_from:
        lda JOB,x
        sta fnlen
        ldy #0
!:      lda JOB+1,x
        sta fname,y
        inx
        iny
        cpy fnlen
        bne !-
        rts

offset: .byte 0, 0, 0
last:   .byte 0
txt_big: .text "99,TOO BIG FOR THIS SITE"
        .byte 0

        .errorif * > JOB, "The code has grown into the job at $87C0"
