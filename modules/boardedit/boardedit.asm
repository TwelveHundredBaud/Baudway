// boardedit.asm - the message boards' module: coloured text and a
// full-screen editor for posts (KickAssembler)
//
// Two jobs:
// 1. Colour: like modules/colortext, it colours the characters the server
//    lists (the £ codes in the page text) whenever the page is drawn.
// 2. Writing: when the boards app sends an edit block, the module turns part
//    of the text box into an editor. Typing happens on the C64, with word
//    wrap at spaces as you type and the cursor keys moving anywhere:
//      letters etc.    insert at the cursor       RETURN  a new paragraph
//      DEL             delete before the cursor   INST    insert a space
//      CRSR keys       move                       HOME    to the start
//      F7 or CTRL+S    send                       RUN/STOP  throw it away (asks)
//    £ codes show in their colour as you type. A counter shows how many
//    characters there are of the most allowed. F7 sends the post to the
//    app in parts ("MOD P..." then "MOD D..."; RETURN goes as "|"), RUN/STOP
//    sends "MOD X" after asking. The app ends the editing with an edit block
//    whose command is 0.
//
// Build it into pages/_shared/modules:
//     cd modules/boardedit
//     java -jar KickAss.jar boardedit.asm -o ../../pages/_shared/modules/boardedit.prg
//
// Data area (the app's ctx.module_send offsets):
//     0     colour runs: a count, then count x (offset lo, hi, length, colour)
//           (up to 127: page.toml [module] color_bytes = 512)
//     512   the edit block: command (1 edit, 0 stop), first row and rows of
//           the editing area (rows inside the text box), the row for the
//           counter, the most characters (2 bytes), the text colour (255:
//           the text box's), then the text to start with (ASCII, "\" for £,
//           "|" for RETURN, 0 at the end)

#import "../station_module.asm"

* = AREA_HIGH

.label CR       = $0d
.label KEY_INST = $94
.label KEY_HOME = $13           // also CTRL+S: CTRL is held for that one
.label KEY_STOP = $03
.label SHFLAG   = $028d         // bit 2: CTRL held
.label BAR      = $7c           // "|": RETURN on the way to the server
.label TAKEN    = $80           // ed_cmd once begin has read the block
.label CHUNK    = 240           // characters per request (with "MOD ": under 255)

// Zero page ($50-$5F; only used outside the interrupt)
.label p        = ZP+0          // scanning the text
.label q        = ZP+2          // screen
.label r        = ZP+4          // colour RAM
.label t        = ZP+6          // arithmetic, the line being drawn
.label u        = ZP+8          // moving text

// --- header ---
header:
        .byte $53, $4e, $4d, $31        // "SNM1"
        jmp init
        jmp stop
        jmp done                        // frame: not used
        jmp key
        jmp data
        jmp redraw
        .word runs, AREA_HIGH_END

// ---------------------------------------------------------------
// Hooks
// ---------------------------------------------------------------
init:
        lda #0
        sta editing
        lda MOD_VERSION         // version 3: the client draws the text in the
        cmp #3                  // background colour and lets us paint all of
        bcc data                // it straight away (no white flash first)
        lda #1
        sta MOD_TEXTCOL
        // fall through
data:                           // (the client names only the last block of a
        lda ed_cmd              // reply, so a new edit block is told apart by
        cmp #TAKEN              // its command: begin marks it taken)
        beq redraw
        jsr begin
        // fall through
redraw:
        jsr paint
        lda editing
        beq done
        jmp show
done:   rts

stop:
        lda MOD_VERSION
        cmp #3
        bcc done
        lda #0                  // the client draws the text's colour again
        sta MOD_TEXTCOL
        rts

// base: every cell inside the box in the box's text colour, except the
// rows with a line across them (they keep the frame's colour). As in
// modules/colortext; r is free here (show sets it again)
base:
        lda L_BW                // a hidden box: nothing
        beq bs_done
        ldx L_BY                // r: the first cell inside the frame
        inx
        lda #0
        sta r+1
        txa                     // r = row * 40 (via 8 + 32) + x + 1
        asl
        asl
        asl
        sta r
        asl
        rol r+1
        asl
        rol r+1
        clc
        adc r
        sta r
        bcc !+
        inc r+1
!:      lda r
        sec                     // + L_BX + 1
        adc L_BX
        sta r
        lda r+1
        adc #>COLOR_RAM
        sta r+1
        lda L_BH
        sec
        sbc #2
        beq bs_done
        sta b_rows
        lda #1
        sta b_rowno
b_row:  lda b_rowno
        cmp L_BDIV1
        beq b_next
        cmp L_BDIV2
        beq b_next
        ldy L_BW
        dey
        dey
        dey
        lda L_BTEXT
!:      sta (r),y
        dey
        bpl !-
b_next: lda r
        clc
        adc #40
        sta r
        bcc !+
        inc r+1
!:      inc b_rowno
        dec b_rows
        bne b_row
bs_done:
        rts

// paint: the colour runs (as modules/colortext)
paint:
        lda MOD_COVERED
        bne pt_done
        lda MOD_VERSION
        cmp #3
        bcc !+
        jsr base                // the box's text colour first
!:      lda runs
        beq pt_done
        sta cnt
        lda #<(runs+1)
        sta p
        lda #>(runs+1)
        sta p+1
pt_run:
        ldy #0
        lda (p),y
        sta q
        iny
        lda (p),y
        clc
        adc #>COLOR_RAM
        sta q+1
        iny
        lda (p),y
        tax
        beq pt_next
        iny
        lda (p),y
        ldy #0
!:      sta (q),y
        iny
        dex
        bne !-
pt_next:
        lda p
        clc
        adc #4
        sta p
        bcc !+
        inc p+1
!:      dec cnt
        bne pt_run
pt_done:
        rts

// begin: an edit block arrived
begin:
        lda ed_cmd
        ldx #TAKEN
        stx ed_cmd
        sta editing
        bne !+
        rts
!:      lda #0
        sta confirm
        sta top
        sta top+1
        ldx L_BX                // the editing area, from the layout
        inx
        stx x0
        ldx L_BW
        dex
        dex
        stx width
        lda L_BY
        sec                     // (+1: the first row inside the frame)
        adc ed_row
        sta y0
        lda L_BY
        sec
        adc ed_stat
        sta srow
        lda ed_rows
        sta rows
        lda ed_col              // (255: the text box's colour)
        cmp #$ff
        bne !+
        lda L_BTEXT
!:      sta tcolor
        lda #<text              // maxp = text + the most characters
        clc
        adc ed_max
        sta maxp
        lda #>text
        adc ed_max+1
        sta maxp+1
        lda #<text              // find the end; "|" -> RETURN
        sta p
        lda #>text
        sta p+1
bg_scan:
        lda p+1
        cmp maxp+1
        bne !+
        lda p
        cmp maxp
        beq bg_end              // (too long: cut)
!:      ldy #0
        lda (p),y
        beq bg_end
        cmp #BAR
        bne !+
        lda #CR
        sta (p),y
!:      inc p
        bne bg_scan
        inc p+1
        bne bg_scan
bg_end:
        lda #0
        tay
        sta (p),y
        lda p
        sta endp
        sta cur
        lda p+1
        sta endp+1
        sta cur+1
bg_done:
        rts

// ---------------------------------------------------------------
// Keys
// ---------------------------------------------------------------
key:
        ldx editing
        bne !+
        clc                     // not writing: the key is the client's
        rts
!:      ldx confirm
        beq ky_edit
        ldx #0                  // "Throw it away? Y/N"
        stx confirm
        and #$7f
        cmp #$59                // Y
        bne ky_back
        ldx #<cancel_str
        ldy #>cancel_str
        jsr REQUEST
        sec
        rts
ky_back:
        jsr REDRAW              // the status line back
        jsr show
        sec
        rts

ky_edit:
        cmp #KEY_F7             // F7 sends
        bne !+
        jmp send
!:      cmp #KEY_HOME
        bne ky_1
        lda SHFLAG
        and #4
        beq !+
        jmp send                // CTRL+S
!:      lda #<text              // HOME: to the start
        sta cur
        lda #>text
        sta cur+1
        jmp ky_show
ky_1:   cmp #KEY_STOP
        bne ky_2
        lda #1
        sta confirm
        jsr ask
        sec
        rts
ky_2:   cmp #CR
        bne ky_3
        jsr insert
        jmp ky_show
ky_3:   cmp #KEY_DEL
        bne ky_4
        jsr delete
        jmp ky_show
ky_4:   cmp #KEY_INST
        bne ky_5
        lda #$20
        jsr insert
        bcs ky_show             // (full)
        jsr left
        jmp ky_show
ky_5:   cmp #KEY_LEFT
        bne ky_6
        jsr left
        jmp ky_show
ky_6:   cmp #KEY_RIGHT
        bne ky_7
        lda cur                 // not past the end
        cmp endp
        bne !+
        lda cur+1
        cmp endp+1
        beq ky_show
!:      inc cur
        bne ky_show
        inc cur+1
        jmp ky_show
ky_7:   cmp #KEY_UP
        bne ky_8
        lda #$ff
        jmp updown
ky_8:   cmp #KEY_DOWN
        bne ky_9
        lda #1
        jmp updown
ky_9:   jsr p2a                 // a character to type?
        cmp #$20
        bcc ky_show
        cmp #$7b
        bcs ky_show
        jsr insert
ky_show:
        jsr show
        sec                     // every key is ours while writing
        rts

left:
        lda cur
        cmp #<text
        bne !+
        lda cur+1
        cmp #>text
        beq lf_done
!:      lda cur
        bne !+
        dec cur+1
!:      dec cur
lf_done:
        rts

// updown: A = -1 or 1: the same column on the line above or below
updown:
        sta seekd
        lda #0
        sta drawing
        sta seeking
        jsr pass                // where the cursor is: crow, ccol
        lda crow
        sta seekrow
        lda crow+1
        sta seekrow+1
        lda seekd
        bmi ud_up
        inc seekrow
        bne ud_seek
        inc seekrow+1
        jmp ud_seek
ud_up:
        lda seekrow
        ora seekrow+1
        bne !+
        lda #<text              // (on the first line: to the start)
        sta cur
        lda #>text
        sta cur+1
        jmp ky_show
!:      lda seekrow
        bne !+
        dec seekrow+1
!:      dec seekrow
ud_seek:
        lda #1
        sta seeking
        lda #0
        sta seekok
        jsr pass
        lda seekok
        bne !+
        lda endp                // (on the last line: to the end)
        sta seekp
        lda endp+1
        sta seekp+1
!:      lda seekp
        sta cur
        lda seekp+1
        sta cur+1
        jmp ky_show

// insert: A at the cursor (carry set: full)
insert:
        tax
        lda endp
        cmp maxp
        bne !+
        lda endp+1
        cmp maxp+1
        bne !+
        sec
        rts
!:      stx tmp
        lda endp                // move cur..end (and the 0) up one
        sta u
        lda endp+1
        sta u+1
in_move:
        ldy #0
        lda (u),y
        iny
        sta (u),y
        lda u
        cmp cur
        bne !+
        lda u+1
        cmp cur+1
        beq in_put
!:      lda u
        bne !+
        dec u+1
!:      dec u
        jmp in_move
in_put:
        lda tmp
        ldy #0
        sta (u),y
        inc cur
        bne !+
        inc cur+1
!:      inc endp
        bne !+
        inc endp+1
!:      clc
        rts

// delete: the character before the cursor
delete:
        lda cur
        cmp #<text
        bne !+
        lda cur+1
        cmp #>text
        beq dl_end              // (at the start: nothing before it)
!:      jsr left
        lda endp                // one less
        bne !+
        dec endp+1
!:      dec endp
        lda cur
        sta u
        lda cur+1
        sta u+1
dl_move:                        // move cur+1..end (and the 0) down one
        ldy #1
        lda (u),y
        dey
        sta (u),y
        lda u
        cmp endp
        bne !+
        lda u+1
        cmp endp+1
        beq dl_end
!:      inc u
        bne dl_move
        inc u+1
        jmp dl_move
dl_end:
        rts

// ---------------------------------------------------------------
// Sending: "P" parts, then "D" with the last part; RETURN as "|"
// ---------------------------------------------------------------
send:
        lda #<text
        sta sendp
        lda #>text
        sta sendp+1
sn_part:
        lda sendp               // (p is used by the hooks while a request
        sta p                   // waits for its reply: keep the place apart)
        lda sendp+1
        sta p+1
        ldx #0
sn_copy:
        lda p
        cmp endp
        bne !+
        lda p+1
        cmp endp+1
        beq sn_last
!:      cpx #CHUNK
        beq sn_more
        ldy #0
        lda (p),y
        cmp #CR
        bne !+
        lda #BAR
!:      sta sbuf+1,x
        inx
        inc p
        bne sn_copy
        inc p+1
        jmp sn_copy
sn_more:
        lda p
        sta sendp
        lda p+1
        sta sendp+1
        lda #$50                // "P": more follows
        jsr sn_go
        jmp sn_part
sn_last:
        lda #$44                // "D": that's all
        jsr sn_go
        sec
        rts
sn_go:
        sta sbuf
        lda #0
        sta sbuf+1,x
        ldx #<sbuf
        ldy #>sbuf
        jmp REQUEST

// ask: "Throw it away? (Y/N)" on the counter's row
ask:
        lda srow
        jsr rowaddr
        ldy #0
!:      lda ask_txt,y
        beq !+
        jsr a2s
        sta (q),y
        lda tcolor
        sta (r),y
        iny
        bne !-
!:      rts

// ---------------------------------------------------------------
// Drawing
// ---------------------------------------------------------------
// show: the editor (keeping the cursor in view) and the counter
show:
        lda MOD_COVERED
        bne sh_done
        lda #0
        sta drawing
        sta seeking
        jsr pass                // where is the cursor?
        lda crow+1              // above the top: it becomes the top
        cmp top+1
        bcc sh_up
        bne !+
        lda crow
        cmp top
        bcc sh_up
!:      lda top                 // below the last row: scroll
        clc
        adc rows
        sta t
        lda top+1
        adc #0
        sta t+1
        lda crow+1
        cmp t+1
        bcc sh_draw
        bne sh_down
        lda crow
        cmp t
        bcc sh_draw
sh_down:
        lda crow                // top = crow - rows + 1
        sec
        sbc rows
        sta top
        lda crow+1
        sbc #0
        sta top+1
        inc top
        bne sh_draw
        inc top+1
        jmp sh_draw
sh_up:
        lda crow
        sta top
        lda crow+1
        sta top+1
sh_draw:
        lda #1
        sta drawing
        jsr pass
        jsr counter
sh_done:
        rts

// pass: every line of the text from the start. Finds the cursor's line
// and column (crow, ccol); draws the lines from top (drawing); finds the
// position at column ccol on line seekrow (seeking).
pass:
        lda #<text
        sta ls
        lda #>text
        sta ls+1
        lda #0
        sta row
        sta row+1
        sta found
        lda #$ff                // (no cursor row yet)
        sta currow
        sta currow+1
        jsr reset
ps_line:
        jsr breakline
        lda found               // the cursor's line?
        bne ps_seek
        lda cur+1
        cmp ln+1
        bcc ps_here
        bne !+
        lda cur
        cmp ln
        bcc ps_here
!:      jsr atend               // (the last line has the end too)
        bne ps_seek
ps_here:
        lda #1
        sta found
        lda row
        sta crow
        lda row+1
        sta crow+1
        lda cur
        sec
        sbc ls
        sta ccol
        lda row                 // (this row: the cursor is drawn here)
        sta currow
        lda row+1
        sta currow+1
        lda ccol                // just past a full row: show it at the
        cmp width               // start of the next one
        bcc ps_seek
        lda #0
        sta ccol
        inc crow
        bne !+
        inc crow+1
!:      inc currow
        bne ps_seek
        inc currow+1
ps_seek:
        lda seeking
        beq ps_draw
        lda row
        cmp seekrow
        bne ps_draw
        lda row+1
        cmp seekrow+1
        bne ps_draw
        lda le                  // the line is this long
        sec
        sbc ls
        cmp ccol
        bcc !+
        lda ccol
!:      clc
        adc ls
        sta seekp
        lda ls+1
        adc #0
        sta seekp+1
        lda #1
        sta seekok
ps_draw:
        jsr drawline            // (also keeps the colour codes' state)
        jsr atend
        beq ps_end
        lda ln                  // next line
        sta ls
        lda ln+1
        sta ls+1
        inc row
        bne !+
        inc row+1
!:      jmp ps_line
ps_end:
        lda drawing             // blank the rows after the text
        beq ps_rts
        lda #1
        sta onscreen
ps_blank:
        inc row
        bne !+
        inc row+1
!:      jsr inview
        bcc ps_rts
        jsr rowstart
        ldy #0
!:      lda #$20
        jsr cursor              // (the cursor may be at the start of one)
        sta (q),y
        lda tcolor
        sta (r),y
        iny
        cpy width
        bne !-
        jmp ps_blank
ps_rts:
        rts

// atend: Z set when this line ends the text (le = ln = end)
atend:
        lda ln
        cmp endp
        bne ae_done
        lda ln+1
        cmp endp+1
        bne ae_done
        lda le
        cmp endp
        bne ae_done
        lda le+1
        cmp endp+1
ae_done:
        rts

// inview: carry set if row is one of the rows on screen (top..top+rows-1)
inview:
        lda row
        sec
        sbc top
        tax
        lda row+1
        sbc top+1
        bne iv_no               // (above the top, or far below)
        cpx rows
        bcs iv_no
        sec                     // on screen
        rts
iv_no:
        clc
        rts

// rowstart: q, r = the start of screen row (row - top) of the area
rowstart:
        lda row
        sec
        sbc top
        clc
        adc y0
        // fall through
// rowaddr: q = SCREEN + A*40 + x0, r = the same in colour RAM
rowaddr:
        sta t
        lda #0
        sta t+1
        asl t
        rol t+1
        asl t
        rol t+1
        asl t
        rol t+1                 // *8
        lda t
        sta q
        lda t+1
        sta q+1
        asl t
        rol t+1
        asl t
        rol t+1                 // *32
        lda q
        clc
        adc t
        sta q
        lda q+1
        adc t+1
        sta q+1
        lda q
        clc
        adc x0
        sta q
        sta r
        lda q+1
        adc #>SCREEN
        sta q+1
        clc
        adc #>(COLOR_RAM - SCREEN)
        sta r+1
        rts

// drawline: the line ls..le (drawn if it is on screen; the colour codes
// are followed either way), then RETURN after it resets them
drawline:
        lda drawing
        beq !+
        jsr inview
        bcs dw_screen
!:      lda #0                  // not on screen: just follow the codes
        sta onscreen
        beq dw_go
dw_screen:
        lda #1
        sta onscreen
        jsr rowstart
dw_go:
        lda ls
        sta t
        lda ls+1
        sta t+1
        lda le
        sec
        sbc ls
        sta len
        ldy #0
dw_char:
        cpy len
        beq dw_pad
        lda (t),y
        jsr code                // A = its screen code, ccolor its colour
        jsr cursor
        ldx onscreen
        beq !+
        sta (q),y
        lda ccolor
        sta (r),y
!:      iny
        bne dw_char
dw_pad:
        lda onscreen
        beq dw_after
!:      cpy width
        bcs dw_after
        lda #$20
        jsr cursor
        sta (q),y
        lda tcolor
        sta (r),y
        iny
        bne !-
dw_after:
        lda le                  // ended by RETURN: the codes start over
        cmp ln
        beq dw_done
        ldy len                 // (t = ls: the RETURN is at le)
        lda (t),y
        cmp #CR
        bne dw_done
        jmp reset
dw_done:
        rts

// cursor: on the cursor's row at its column, reverse A
cursor:
        ldx onscreen
        beq cu_done
        ldx row
        cpx currow
        bne cu_done
        ldx row+1
        cpx currow+1
        bne cu_done
        cpy ccol
        bne cu_done
        eor #$80
cu_done:
        rts

// code: one character of the text (A, ASCII). Follows the £ codes ("\" in
// ASCII): returns A = its screen code (reversed while reverse is on) and
// ccolor = its colour. A code's characters show in the colour before it.
code:
        ldx dcolor
        stx ccolor
        ldx drvs
        stx crvs
        ldx pend
        beq cd_plain
        ldx #0
        stx pend
        pha
        jsr cd_apply            // (for the characters after this one)
        pla
        jmp cd_out
cd_plain:
        cmp #$5c                // "\" (the £ key): a code may follow
        bne cd_out
        inc pend
cd_out:
        jsr a2s
        ora crvs
        rts
cd_apply:                       // A = the character after the £
        cmp #$31                // 1-8: colours 0-7
        bcc cd_misc
        cmp #$39
        bcs cd_misc
        sbc #$30                // (carry clear: - $31)
        sta dcolor
        rts
cd_misc:
        cmp #$21                // ! " # $ % & ' ( : colours 8-15
        bcc cd_done
        cmp #$29
        bcs cd_rest
        adc #8-$21              // (carry clear)
        sta dcolor
        rts
cd_rest:
        bne !+                  // ) the normal colour
        ldx tcolor
        stx dcolor
        rts
!:      cmp #$39                // 9 reverse on
        bne !+
        ldx #$80
        stx drvs
        rts
!:      cmp #$30                // 0 reverse off
        bne cd_done
        ldx #0
        stx drvs
cd_done:
        rts

reset:
        lda tcolor
        sta dcolor
        lda #0
        sta drvs
        sta pend
        rts

// breakline: the line starting at ls: le = where its characters end,
// ln = where the next line starts. Breaks at RETURN, else at the last
// space that fits (the space is dropped), else wherever the row ends.
breakline:
        lda ls
        sta p
        lda ls+1
        sta p+1
        lda #0
        sta cnt
        lda #$ff
        sta lastsp+1            // (no space yet)
bl_loop:
        lda p
        cmp endp
        bne !+
        lda p+1
        cmp endp+1
        beq bl_here             // the end of the text
!:      ldy #0
        lda (p),y
        cmp #CR
        beq bl_skip
        ldx cnt
        cpx width
        bne bl_char
        cmp #$20                // the row is full
        beq bl_skip
        lda lastsp+1
        cmp #$ff
        beq bl_here             // no space: break right here
        lda lastsp
        sta p
        lda lastsp+1
        sta p+1
bl_skip:                        // le = p, ln = p + 1
        lda p
        sta le
        clc
        adc #1
        sta ln
        lda p+1
        sta le+1
        adc #0
        sta ln+1
        rts
bl_here:                        // le = ln = p
        lda p
        sta le
        sta ln
        lda p+1
        sta le+1
        sta ln+1
        rts
bl_char:
        cmp #$20
        bne !+
        lda p
        sta lastsp
        lda p+1
        sta lastsp+1
!:      inc cnt
        inc p
        bne bl_loop
        inc p+1
        jmp bl_loop

// counter: "123/2000" at the right end of the counter's row
counter:
        lda srow
        jsr rowaddr
        lda width
        sec
        sbc #9
        sta outy
        lda endp
        sec
        sbc #<text
        sta t
        lda endp+1
        sbc #>text
        sta t+1
        jsr num
        lda #$2f                // "/"
        jsr put
        lda ed_max
        sta t
        lda ed_max+1
        sta t+1
        // fall through
// num: t (0-9999) as 4 characters, spaces in front, at q+outy
num:
        ldx #0
        stx nz
nm_digit:
        lda #0
        sta dig
nm_sub:
        lda t
        sec
        sbc pow_lo,x
        sta tmp
        lda t+1
        sbc pow_hi,x
        bcc nm_show
        sta t+1
        lda tmp
        sta t
        inc dig
        bne nm_sub
nm_show:
        lda dig
        bne nm_digit1
        lda nz
        bne nm_digit1
        cpx #3                  // (the last digit always shows)
        beq nm_digit1
        lda #$20                // a space in front
        bne nm_put
nm_digit1:
        inc nz
        lda dig
        clc
        adc #$30
nm_put:
        stx tmp
        jsr put
        ldx tmp
        inx
        cpx #4
        bne nm_digit
        rts
pow_lo: .byte <1000, <100, <10, <1
pow_hi: .byte >1000, >100, >10, >1

// put: A (ASCII) to q+outy in the text colour
put:
        ldy outy
        jsr a2s
        sta (q),y
        lda tcolor
        sta (r),y
        iny
        sty outy
        rts

// p2a: PETSCII key -> ASCII (as the client: letters swap case)
p2a:
        cmp #$41
        bcc pa_done
        cmp #$5b
        bcc pa_lower
        cmp #$c1
        bcc pa_done
        cmp #$db
        bcs pa_done
        and #$7f
        rts
pa_lower:
        ora #$20
pa_done:
        rts

// a2s: ASCII -> screen code (as the client)
a2s:
        cmp #$60
        bcc !+
        sbc #$60
        rts
!:      cmp #$40
        bcc as_done
        beq as_at
        cmp #$5b
        bcc as_done
        sbc #$40
as_done:
        rts
as_at:
        lda #0
        rts

cancel_str:
        .text "X"
        .byte 0
ask_txt:
        .text "Throw it away? (Y/N)"
        .byte 0

// ---------------------------------------------------------------
// Variables
// ---------------------------------------------------------------
editing: .byte 0
confirm: .byte 0
x0:      .byte 0                // the editing area on screen
width:   .byte 0
y0:      .byte 0
rows:    .byte 0
srow:    .byte 0                // the counter's row
tcolor:  .byte 0
maxp:    .word 0                // text + the most characters
endp:    .word 0                // the 0 at the end of the text
cur:     .word 0                // the cursor
top:     .word 0                // the line at the top of the area
row:     .word 0
crow:    .word 0                // the cursor's line
currow:  .word 0
ccol:    .byte 0
found:   .byte 0
seekd:   .byte 0
seeking: .byte 0
seekrow: .word 0
seekp:   .word 0
seekok:  .byte 0
drawing: .byte 0
onscreen: .byte 0
ls:      .word 0                // this line: its start, where its characters
le:      .word 0                //   end, where the next one starts
ln:      .word 0
lastsp:  .word 0
len:     .byte 0
cnt:     .byte 0
tmp:     .byte 0
dcolor:  .byte 0                // the colour codes: the colour now,
drvs:    .byte 0                //   reverse now ($80),
pend:    .byte 0                //   a £ was the last character,
ccolor:  .byte 0                //   this character's colour
crvs:    .byte 0                //   and reverse
sendp:   .word 0                // sending: how far
nz:      .byte 0
dig:     .byte 0
outy:    .byte 0
sbuf:    .fill CHUNK + 2, 0
b_rows:  .byte 0                // base: rows left
b_rowno: .byte 0                //   and the row inside the box     // a request: "P" or "D", the part, 0

// ---------------------------------------------------------------
// Data area
// ---------------------------------------------------------------
runs:   .byte 0                 // the colour runs (offset 0): up to 127
        .fill 511, 0
edblk:                          // the edit block (offset 512)
ed_cmd:  .byte TAKEN            // (no edit block yet)
ed_row:  .byte 0
ed_rows: .byte 0
ed_stat: .byte 0
ed_max:  .word 0
ed_col:  .byte 0
text:    .byte 0                // the text being written (up to ed_max)

.errorif text + 4001 > AREA_HIGH_END, "Not enough room for a 4000-character post"
.errorif * > AREA_HIGH_END, "The module does not fit in its area"
