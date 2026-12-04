// xfer.asm - shared by the Files page's modules (download, diskwrite, upload)
//
// Don't build this file by itself: download.asm, diskwrite.asm and
// upload.asm each #import it (after simplenet_module.asm, which defines ZP
// and the rest). Build those three into pages/36-files.
//
// While a module moves a file it owns the modem: the client's NMI handler
// is swapped for a bare rti (NMI_ON) and the ACIA is polled here. The C64
// always asks and the server answers (simplenet_transfer.py), so nothing
// arrives while the disk drive is busy.
//
// A frame, both ways: SOH ($01), type, length (2 bytes), payload, check
// (2 bytes: the 16-bit sum of the type and payload bytes).
//
// Memory (each module, high area): code $8000-$87BF, the job $87C0-$87FF,
// the buffer $8800-$9FFF (6 KB: a frame's payload).

.encoding "ascii"               // (the server reads these as ASCII)
.label JOB      = $87c0         // the server's job (the module's data area)
.label BUF      = $8800         // frames in and out
.label BUF_END  = $a000
.label JIFFY    = $a2           // +1 every interrupt
.label STKEY    = $91           // $7F while RUN/STOP is held

// KERNAL
.label READST   = $ffb7
.label SETLFS   = $ffba
.label SETNAM   = $ffbd
.label OPEN     = $ffc0
.label CLOSE    = $ffc3
.label CHKIN    = $ffc6
.label CHKOUT   = $ffc9
.label CLRCHN   = $ffcc
.label CHRIN    = $ffcf
.label CHROUT   = $ffd2

.label zacia = ZP+0             // the ACIA (from MOD_ACIA)
.label zbuf  = ZP+2             // frame data pointer
.label zp    = ZP+4             // general pointer
.label zsum  = ZP+6             // checksum (2)
.label zlen  = ZP+8             // frame length (2)
.label zcnt  = ZP+10            // byte counter (2)
.label zt    = ZP+12
.label ztime = ZP+13            // timeout (2)
.label zlast = ZP+15            // the jiffy last seen

// ---------------------------------------------------------------------------
// Starting and ending: the modem is ours in between
// ---------------------------------------------------------------------------
xf_start:
        lda MOD_ACIA
        sta zacia
        lda MOD_ACIA+1
        sta zacia+1
        lda #0
        sta stopped
        sta tries
        ldx #<nmi_rti
        ldy #>nmi_rti
        jsr NMI_ON
        ldy #1                  // (a byte still waiting in the ACIA: drop it)
        lda (zacia),y
        dey
        lda (zacia),y
        rts

nmi_rti:
        rti

xf_end:
        jmp NMI_OFF

// ---------------------------------------------------------------------------
// Frames
// ---------------------------------------------------------------------------
// send_frame: A = type, zbuf = payload, zlen = its length
send_frame:
        sta ftype
        lda #$01
        jsr tx
        lda ftype
        sta zsum
        lda #0
        sta zsum+1
        lda ftype
        jsr tx
        lda zlen
        jsr tx
        lda zlen+1
        jsr tx
        lda zlen
        sta zcnt
        lda zlen+1
        sta zcnt+1
        ldy #0
sf_loop:
        lda zcnt
        ora zcnt+1
        beq sf_sum
        lda (zbuf),y
        pha
        clc
        adc zsum
        sta zsum
        bcc !+
        inc zsum+1
!:      pla
        jsr tx
        iny
        bne !+
        inc zbuf+1
!:      lda zcnt
        bne !+
        dec zcnt+1
!:      dec zcnt
        jmp sf_loop
sf_sum: lda zsum
        jsr tx
        lda zsum+1
        jmp tx

// tx: A to the modem (waits for the ACIA to take it)
tx:     pha
        sty zt
        ldy #1
!:      lda (zacia),y
        and #$10
        beq !-
        pla
        ldy #0
        sta (zacia),y
        ldy zt
        rts

// recv_frame: a frame from the server into BUF. Carry clear: rtype, zlen
// (and the payload at BUF); carry set: none (timed out, garbled, or
// RUN/STOP: stopped = 1).
rf_fail:
        sec
        rts
recv_frame:
        jsr rx_wait             // wait for SOH (anything else is skipped)
        bcs rf_fail
        cmp #$01
        bne recv_frame
        jsr rx_wait
        bcs rf_fail
        sta rtype
        sta zsum
        lda #0
        sta zsum+1
        jsr rx_wait
        bcs rf_fail
        sta zlen
        jsr rx_wait
        bcs rf_fail
        sta zlen+1
        lda rsmall              // (into reqbuf: 44 bytes at most)
        beq !+
        lda zlen+1
        bne rf_fail
        lda zlen
        cmp #44
        bcs rf_fail
        lda #<reqbuf
        sta zbuf
        lda #>reqbuf
        sta zbuf+1
        jmp rf_go
!:      lda zlen+1
        cmp #>(BUF_END-BUF)
        bcs rf_fail             // (too long for the buffer)
        lda #<BUF
        sta zbuf
        lda #>BUF
        sta zbuf+1
rf_go:
        lda zlen
        sta zcnt
        lda zlen+1
        sta zcnt+1
        jmp rf_loop
rf_fail2:
        sec
        rts
rf_loop:
        lda zcnt
        ora zcnt+1
        beq rf_sum
        jsr rx_wait
        bcs rf_fail2
        ldy #0
        sta (zbuf),y
        clc
        adc zsum
        sta zsum
        bcc !+
        inc zsum+1
!:      inc zbuf
        bne !+
        inc zbuf+1
!:      lda zcnt
        bne !+
        dec zcnt+1
!:      dec zcnt
        jmp rf_loop
rf_sum: jsr rx_wait
        bcs rf_fail2
        cmp zsum
        bne rf_fail2
        jsr rx_wait
        bcs rf_fail2
        cmp zsum+1
        bne rf_fail2
        clc
        rts

// rx_wait: a byte from the modem in A (carry clear), or carry set after
// about 8 seconds with nothing (or RUN/STOP held: stopped = 1)
rx_wait:
        lda #<480
        sta ztime
        lda #>480
        sta ztime+1
        lda JIFFY
        sta zlast
rw_loop:
        ldy #1
        lda (zacia),y
        and #$08
        bne rw_got
        lda JIFFY
        cmp zlast
        beq rw_loop
        sta zlast
        lda STKEY
        cmp #$7f
        bne !+
        lda #1
        sta stopped
        sec
        rts
!:      lda ztime
        bne !+
        dec ztime+1
        bmi rw_out
!:      dec ztime
        jmp rw_loop
rw_out: sec
        rts
rw_got: ldy #0
        lda (zacia),y
        clc
        rts

// ask: send a request (type A, payload reqbuf, length X) until a good
// answer comes (5 tries). Carry clear: rtype etc.; set: gave up.
// ask_pay: the same with the payload at pay, length paylen.
ask:    pha
        lda #<reqbuf
        sta pay
        lda #>reqbuf
        sta pay+1
        stx paylen
        lda #0
        sta paylen+1
        pla
ask_pay:
        sta reqtype
        lda #0
        sta tries
ask_again:
        lda pay
        sta zbuf
        lda pay+1
        sta zbuf+1
        lda paylen
        sta zlen
        lda paylen+1
        sta zlen+1
        lda reqtype
        jsr send_frame
        jsr recv_frame
        bcs ask_bad
        lda rtype
        cmp #$4e                // 'N': they got it garbled: again
        beq ask_bad
        clc
        rts
ask_bad:
        lda stopped
        bne ask_fail
        inc tries
        lda tries
        cmp #5
        bcc ask_again
ask_fail:
        sec
        rts

// send_end: the 'E' frame with the text at zp (zero-terminated), answered
// with 'Y' (tried a few times, then left)
send_end:
        ldy #0
!:      lda (zp),y
        beq !+
        sta reqbuf,y
        iny
        cpy #40
        bne !-
!:      tya
        tax
        lda #$45                // 'E'
        jsr ask
        jmp xf_end

// ---------------------------------------------------------------------------
// The disk drive
// ---------------------------------------------------------------------------
// open_cmd: the command channel (15) of the drive in device. Carry set: no drive.
open_cmd:
        lda #0
        jsr SETNAM
        lda #15
        ldx device
        ldy #15
        jsr SETLFS
        jsr OPEN
        bcs oc_no
        jsr READST
        and #$80                // device not present
        bne oc_no
        clc
        rts
oc_no:  lda #15
        jsr CLOSE
        sec
        rts

// read_status: the drive's status ("00, OK,00,00") into status, zero-
// terminated; A = its first two digits as a number (0-99)
read_status:
        ldx #15
        jsr CHKIN
        ldy #0
!:      jsr CHRIN
        cmp #13
        beq !+
        sta status,y
        iny
        cpy #39
        bcs !+
        jsr READST
        and #$40                // (end of the message)
        beq !-
!:      lda #0
        sta status,y
        jsr CLRCHN
        lda status              // tens * 10 + ones
        and #$0f
        asl
        sta zt
        asl
        asl
        clc
        adc zt
        sta zt
        lda status+1
        and #$0f
        clc
        adc zt
        sta drvcode
        rts

// send_cmd: the zero-terminated command at zp to the drive (channel 15)
send_cmd:
        ldx #15
        jsr CHKOUT
        ldy #0
!:      lda (zp),y
        beq !+
        jsr CHROUT
        iny
        bne !-
!:      lda #13
        jsr CHROUT
        jmp CLRCHN

// open_file: open 2 with the name in fname (length fnlen). Carry set: error
// (status has the drive's message).
open_file:
        lda fnlen
        ldx #<fname
        ldy #>fname
        jsr SETNAM
        lda #2
        ldx device
        ldy #2
        jsr SETLFS
        jsr OPEN
        jsr read_status
        cmp #20                 // 00-19: fine
        bcc !+
        lda #2
        jsr CLOSE
        sec
        rts
!:      clc
        rts

// ---------------------------------------------------------------------------
// The progress bar: bar_w cells at bar_x, bar_y on the client's screen;
// bar_step after each chunk fills bar_w / chunks of it
// ---------------------------------------------------------------------------
bar_init:
        lda #0
        sta bar_n
        sta bar_acc
        sta bar_acc+1
        rts

bar_step:
        lda MOD_COVERED         // (help is up: no drawing)
        bne bs_done
        lda bar_acc             // acc += width; a cell for each "chunks" in it
        clc
        adc bar_w
        sta bar_acc
        bcc bs_more
        inc bar_acc+1
bs_more:
        lda bar_acc+1
        cmp chunks+1
        bcc bs_done
        bne bs_take
        lda bar_acc
        cmp chunks
        bcc bs_done
bs_take:
        lda bar_acc
        sec
        sbc chunks
        sta bar_acc
        lda bar_acc+1
        sbc chunks+1
        sta bar_acc+1
        lda bar_n
        cmp bar_w
        bcs bs_done
        jsr bar_cell
        inc bar_n
        jmp bs_more
bs_done:
        rts

// bar_cell: cell bar_n of the bar filled (a reversed space)
bar_cell:
        lda #<SCREEN
        sta zp
        lda #>SCREEN
        sta zp+1
        ldy bar_y
bc_row: dey
        bmi bc_put
        lda zp
        clc
        adc #40
        sta zp
        bcc bc_row
        inc zp+1
        jmp bc_row
bc_put: lda bar_x
        clc
        adc bar_n
        tay
        lda #$a0
        sta (zp),y
        rts

// ---------------------------------------------------------------------------
// Variables
// ---------------------------------------------------------------------------
device:   .byte 8
stopped:  .byte 0
tries:    .byte 0
ftype:    .byte 0
rtype:    .byte 0
reqtype:  .byte 0
pay:      .word 0
paylen:   .word 0
rsmall:   .byte 0               // 1: answers go into reqbuf (uploads)
reqbuf:   .fill 44, 0
status:   .fill 40, 0
drvcode:  .byte 0               // the drive's last status number (read_status)
fnlen:    .byte 0
fname:    .fill 24, 0
bar_x:    .byte 0
bar_y:    .byte 0
bar_w:    .byte 0
bar_n:    .byte 0
bar_acc:  .word 0
chunks:   .word 1
txt_stop: .text "STOP"
          .byte 0
txt_out:  .text "99,NO ANSWER FROM THE SERVER"
          .byte 0
txt_nodrive: .text "05,NO DRIVE"
          .byte 0
txt_end:  .text "XF END"
          .byte 0
